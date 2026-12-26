"""Everything the launcher does in vCenter: look, build AAP01, delete AAP01."""

import contextlib
import hashlib
import io
import ipaddress
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from pathlib import Path

from pyVim.connect import Disconnect, SmartConnect
from pyVmomi import vim

import console
from settings import Settings

# Written into the VM's own configuration when this tool creates it, and moved
# from INSTALLING to READY once the bootstrap has finished.
MARK = "testlab.control-node"
INSTALLING, READY = "installing", "ready"
SHUTDOWN_SECONDS = 300
# Next to it, the address the VM was given, for a computer that has no settings.
ADDRESS = "testlab.control-node.address"


class Unreachable(console.Stop):
    """Nothing at the vCenter address answers."""


def trusted_connection(server: str, home: Path, verify: bool) -> ssl.SSLContext:
    """TLS settings that trust this vCenter, asking once if its CA is unknown.

    A new vCenter signs its own certificates. It publishes its root certificate
    at /certs/download.zip; after you agree, a copy is kept and used from then on.
    """
    if not verify:
        console.warn(f"The certificate of {server} is not checked (lab_vcenter_validate_certs is false).")
        return ssl._create_unverified_context()
    context, saved = ssl.create_default_context(), home / "vcenter-ca.pem"
    if saved.is_file():
        context.load_verify_locations(saved)
    try:
        urllib.request.urlopen(f"https://{server}/", context=context, timeout=30).close()
        return context
    except urllib.error.HTTPError:
        return context  # it answered, so the certificate is fine
    except urllib.error.URLError as error:
        if not isinstance(error.reason, ssl.SSLCertVerificationError):
            raise Unreachable(f"Cannot reach vCenter {server}: {error.reason}") from None
        if "ostname mismatch" in str(error.reason) or "IP address mismatch" in str(error.reason):
            raise console.Stop(f"{error.reason.verify_message} Set lab_vcenter_server to that name.") from None

    unverified = ssl._create_unverified_context()
    with urllib.request.urlopen(f"https://{server}/certs/download.zip", context=unverified, timeout=30) as reply:
        archive = zipfile.ZipFile(io.BytesIO(reply.read()))
    # Linux-format roots are certs/lin/<hash>.<n>; .r<n> files are revocation lists.
    roots = [archive.read(n).decode() for n in archive.namelist() if re.fullmatch(r"certs/lin/[0-9a-f]{8}\.\d+", n)]
    console.note(f"This computer does not know the certificate authority of {server}. Its SHA-256 fingerprint:")
    for root in roots:
        digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(root)).hexdigest().upper()
        console.note("  " + ":".join(digest[i:i + 2] for i in range(0, 64, 2)))
    if console.ask("Trust it from now on? Type yes").lower() != "yes":
        raise console.Stop("Not trusted, so nothing was sent to it.")
    saved.write_text("\n".join(roots), encoding="utf-8")
    context.load_verify_locations(saved)
    return context


class VCenter:
    def __init__(self, settings: Settings, password: str, home: Path):
        self.settings = settings
        self.server = str(settings.get("lab_vcenter_server"))
        self.tls = trusted_connection(self.server, home, bool(settings.get("lab_vcenter_validate_certs")))
        user = settings.get("lab_vcenter_username")
        host, _, port = self.server.partition(":")
        try:
            self.service = SmartConnect(
                host=host, port=int(port or 443), user=user, pwd=password, sslContext=self.tls)
        except vim.fault.InvalidLogin:
            raise console.Stop(f"vCenter refused {user}. Check the password in Bitwarden, "
                               "and that it has not expired.") from None
        self.content = self.service.RetrieveContent()
        self.datacenter = None  # until use_datacenter

    def use_datacenter(self, name: object) -> None:
        """The datacenter that everything below looks in and builds in."""
        self.datacenter = next((item for item in self.all(vim.Datacenter) if item.name == name), None)
        if not self.datacenter:
            raise console.Stop(f"vCenter has no datacenter called {name} (lab_vcenter_datacenter).")

    def close(self) -> None:
        with contextlib.suppress(Exception):
            Disconnect(self.service)

    # ── Looking ─────────────────────────────────────────────────────────────

    def all(self, kind: type, root: object = None) -> list:
        view = self.content.viewManager.CreateContainerView(root or self.content.rootFolder, [kind], True)
        try:
            return list(view.view)
        finally:
            view.Destroy()

    def all_here(self, kind: type) -> list:
        return self.all(kind, self.datacenter)

    def datastore(self, name: object) -> object | None:
        return next((item for item in self.all_here(vim.Datastore) if item.name == name), None)

    def network(self, name: object) -> object | None:
        return next((item for item in self.all_here(vim.Network) if item.name == name), None)

    def port_groups(self) -> dict[str, int | None]:
        """Every port group a VM can use, with its VLAN ID where it has a single one."""
        vlans: dict[str, int | None] = {}
        for host in self.all_here(vim.HostSystem):
            network = host.config.network if host.config else None  # none while a host is disconnected
            vlans |= {group.spec.name: group.spec.vlanId for group in (network.portgroup if network else [])}
        found = {}
        for network in self.all_here(vim.Network):
            if isinstance(network, vim.dvs.DistributedVirtualPortgroup):
                if network.config.uplink:
                    continue  # the switch's own way out, not for VMs
                vlan = getattr(network.config.defaultPortConfig, "vlan", None)
                number = getattr(vlan, "vlanId", None)  # a trunk has a list of ranges instead
                found[network.name] = number if isinstance(number, int) else None
            else:
                found[network.name] = vlans.get(network.name)
        return found

    def network_of(self, port_group: str) -> tuple[object, str | None] | None:
        """The IPv4 network and gateway of a port group, as VMware Tools in a VM on it reports them."""
        for vm in self.all_here(vim.VirtualMachine):
            for card in vm.guest.net or []:
                if card.network != port_group or not card.ipConfig:
                    continue
                for item in card.ipConfig.ipAddress:
                    network = ipaddress.ip_interface(f"{item.ipAddress}/{item.prefixLength}").network
                    if network.version != 4 or network.is_link_local:
                        continue
                    routes = [route for stack in vm.guest.ipStack or [] if stack.ipRouteConfig
                              for route in stack.ipRouteConfig.ipRoute]
                    gateway = next((route.gateway.ipAddress for route in routes
                                    if route.prefixLength == 0 and "." in (route.gateway.ipAddress or "")), None)
                    return network, gateway
        return None

    def addresses_in_use(self) -> dict[str, str]:
        """Every address a VM has, as far as VMware Tools reports them, and the VM's name."""
        return {address: vm.name for vm in self.all_here(vim.VirtualMachine) for address in self.addresses(vm) if address}

    def dns_servers(self) -> list[str]:
        for host in self.all_here(vim.HostSystem):
            if host.config and host.config.network and host.config.network.dnsConfig:
                return list(host.config.network.dnsConfig.address)
        return []

    def host(self) -> object:
        """The ESXi host to build on, chosen as the lab's Ansible roles choose it."""
        wanted = self.settings.get("lab_vcenter_esxi_host")
        hosts = [h for h in self.all_here(vim.HostSystem) if not wanted or h.name == wanted]
        if len(hosts) != 1:
            raise console.Stop(f"Found {len(hosts)} ESXi hosts. Set lab_vcenter_esxi_host in "
                               f"{self.settings.path} to the one the lab should use.")
        return hosts[0]

    def files(self, datastore: object, folder: str) -> dict[str, int]:
        """Names and sizes of the files in a datastore folder. Empty if there is no such folder."""
        spec = vim.host.DatastoreBrowser.SearchSpec(
            matchPattern=["*"], details=vim.host.DatastoreBrowser.FileInfo.Details(
                fileSize=True, fileType=False, modification=False, fileOwner=False))
        try:
            result = self._wait(datastore.browser.SearchDatastore_Task(f"[{datastore.name}] {folder}", spec))
        except vim.fault.FileNotFound:
            return {}
        return {item.path: item.fileSize or 0 for item in result.file}

    def iso_folders(self, datastore: object) -> dict[str, int]:
        """Every folder of a datastore that has ISO files directly in it, and how many."""
        spec = vim.host.DatastoreBrowser.SearchSpec(matchPattern=["*.iso", "*.ISO"])
        found = {}
        for folder in self._wait(datastore.browser.SearchDatastoreSubFolders_Task(f"[{datastore.name}]", spec)):
            path = folder.folderPath.removeprefix(f"[{datastore.name}]").strip(" /")
            # A NAS keeps its recycle bin and thumbnails in folders such as #recycle and @eaDir.
            hidden = any(part[0] in "#@." for part in path.split("/") if part)
            if folder.file and not hidden:
                found[path] = len({item.path for item in folder.file})
        return found

    def control_node(self) -> object | None:
        """The VM that is the control node, wherever it is in the datacenter and whatever it is called.

        It is known by this launcher's mark. Only with settings of your own do
        its name and address count too: without them, those would be a guess.
        The caller proves that it is the right machine before it relies on it.
        """
        vms = [vm for vm in self.all_here(vim.VirtualMachine) if vm.config]
        found = [vm for vm in vms if self.mark(vm)]
        if not self.settings.saved:
            if len(found) > 1:
                raise console.Stop(f"More than one VM in vCenter has the setting {MARK}: "
                                   f"{', '.join(sorted(vm.name for vm in found))}. Only the lab's control node may.")
            return found[0] if found else None
        node = self.settings.node()
        found = [vm for vm in vms if vm in found or vm.name.lower() == node["hostname"].lower()
                 or node["ip_address"] in self.addresses(vm)]
        if len(found) > 1:
            raise console.Stop(
                f"More than one VM in vCenter could be the control node: {', '.join(sorted(vm.name for vm in found))}. "
                f"Only one may have the name {node['hostname']}, the address {node['ip_address']} or the "
                f"setting {MARK}. Nothing was changed.")
        return found[0] if found else None

    def lookalikes(self) -> list:
        """VMs without the mark that may still be a control node: made by hand, or by an earlier tool.

        Named after the role in any naming standard, or with a kickstart disc
        in the drive. Switched off or not, so the person can say which it is.
        """
        role = re.escape(str(self.settings.get("lab_naming_role_aap")))
        discs = vim.vm.device.VirtualCdrom.IsoBackingInfo
        return sorted((vm for vm in self.all_here(vim.VirtualMachine) if vm.config and not self.mark(vm) and (
            re.search(rf"{role}[-_]?\d+$", vm.name, re.IGNORECASE)
            or any(isinstance(device.backing, discs) and (device.backing.fileName or "").endswith("aap01-oemdrv.iso")
                   for device in vm.config.hardware.device))), key=lambda vm: vm.name.lower())

    @staticmethod
    def addresses(vm: object) -> set[str]:
        """Every IP address VMware Tools reports from inside a running VM."""
        guest = vm.guest
        return {address for card in guest.net or [] for address in card.ipAddress or []} | {guest.ipAddress}

    @staticmethod
    def mark(vm: object) -> str:
        return VCenter.note(vm, MARK)

    @staticmethod
    def note(vm: object, key: str) -> str:
        return next((str(o.value) for o in vm.config.extraConfig if o.key == key), "")

    def address(self, vm: object) -> str:
        """The control node's address: as noted when it was made, or as VMware Tools reports it."""
        # Containers inside the VM have networks of their own, which vCenter has no name for.
        reported = [address for card in vm.guest.net or [] if card.network for address in card.ipAddress or []]
        reported.append(vm.guest.ipAddress or "")
        return self.note(vm, ADDRESS) or next((a for a in reported if "." in a and not a.startswith("169.254.")), "")

    @staticmethod
    def is_machine(vm: object, hardware_id: str) -> bool:
        """Is this VM the machine that reported this hardware ID from the inside?

        Depending on the hardware version, Linux shows the first three groups
        of the ID with their bytes in the other order, so both count.
        """
        try:
            inside, outside = uuid.UUID(hardware_id), uuid.UUID(vm.config.uuid)
        except ValueError:
            return False
        return inside.bytes in (outside.bytes, outside.bytes_le)

    # ── Files on the datastore ──────────────────────────────────────────────

    def _file_request(self, datastore: str, path: str, **options: object) -> urllib.request.Request:
        query = urllib.parse.urlencode({"dcPath": self.datacenter.name, "dsName": datastore})
        request = urllib.request.Request(
            f"https://{self.server}/folder/{urllib.parse.quote(path)}?{query}", **options)
        # The session this program is already signed in with.
        request.add_header("Cookie", self.service._stub.cookie.split(";")[0])
        return request

    def upload(self, datastore: str, path: str, data: bytes) -> None:
        with contextlib.suppress(vim.fault.FileAlreadyExists):
            self.content.fileManager.MakeDirectory(
                f"[{datastore}] {path.rpartition('/')[0]}", self.datacenter, createParentDirectories=True)
        request = self._file_request(datastore, path, data=data, method="PUT")
        request.add_header("Content-Type", "application/octet-stream")
        with urllib.request.urlopen(request, context=self.tls, timeout=600):
            pass

    def download(self, datastore: str, path: str) -> bytes:
        with urllib.request.urlopen(self._file_request(datastore, path), context=self.tls, timeout=600) as reply:
            return reply.read()

    # ── Building ────────────────────────────────────────────────────────────

    def create_control_node(self, disc_path: str) -> object:
        """Create AAP01, powered off: UEFI, paravirtual disk and network, two DVD drives."""
        get, host = self.settings.get, self.host()
        datastore = get("lab_vcenter_datastore")
        change = vim.vm.device.VirtualDeviceSpec
        network = self.network(get("lab_resource_portgroup"))
        ethernet = vim.vm.device.VirtualEthernetCard
        if isinstance(network, vim.dvs.DistributedVirtualPortgroup):
            backing = ethernet.DistributedVirtualPortBackingInfo(port=vim.dvs.PortConnection(
                portgroupKey=network.key, switchUuid=network.config.distributedVirtualSwitch.uuid))
        else:
            backing = ethernet.NetworkBackingInfo(deviceName=network.name, network=network)

        def dvd(key: int, unit: int, iso: str) -> object:
            return vim.vm.device.VirtualCdrom(
                key=key, controllerKey=-3, unitNumber=unit,
                backing=vim.vm.device.VirtualCdrom.IsoBackingInfo(fileName=iso),
                connectable=vim.vm.device.VirtualDevice.ConnectInfo(
                    startConnected=True, connected=True, allowGuestControl=True))

        # Negative keys are temporary names that let one device point at another.
        disk = vim.vm.device.VirtualDisk(
            key=-2, controllerKey=-1, unitNumber=0, capacityInKB=int(get("lab_control_node_disk_gb")) * 1024 ** 2,
            backing=vim.vm.device.VirtualDisk.FlatVer2BackingInfo(diskMode="persistent", thinProvisioned=True))
        rhel = f"[{get('lab_iso_datastore')}] {get('lab_iso_folder')}/{get('lab_iso_rhel_9')}"
        devices = [
            change(operation="add", device=vim.vm.device.ParaVirtualSCSIController(
                key=-1, busNumber=0, sharedBus="noSharing")),
            change(operation="add", fileOperation="create", device=disk),
            change(operation="add", device=vim.vm.device.VirtualAHCIController(key=-3, busNumber=0)),
            # The RHEL DVD starts the installer, which finds the kickstart on the second disc.
            change(operation="add", device=dvd(-4, 0, rhel)),
            change(operation="add", device=dvd(-5, 1, f"[{datastore}] {disc_path}")),
            change(operation="add", device=vim.vm.device.VirtualVmxnet3(
                key=-6, backing=backing, connectable=vim.vm.device.VirtualDevice.ConnectInfo(
                    startConnected=True, connected=True, allowGuestControl=True))),
        ]
        spec = vim.vm.ConfigSpec(
            name=self.settings.node()["hostname"],
            annotation="Test lab control node, built by the testlab launcher. It lives outside the TestLab "
                       "folder, so destroying the lab from it never removes it.",
            guestId=get("lab_rhel_guest_id"), firmware="efi",
            numCPUs=int(get("lab_control_node_cpu")), memoryMB=int(get("lab_control_node_memory_mb")),
            files=vim.vm.FileInfo(vmPathName=f"[{datastore}]"), deviceChange=devices,
            extraConfig=[vim.option.OptionValue(key=MARK, value=INSTALLING),
                         vim.option.OptionValue(key=ADDRESS, value=self.settings.node()["ip_address"])])
        vm = self._wait(self.datacenter.vmFolder.CreateVM_Task(spec, host.parent.resourcePool, host))
        # Disk first: it is empty on the first boot, so the RHEL DVD starts instead.
        disks = [d.key for d in vm.config.hardware.device if isinstance(d, vim.vm.device.VirtualDisk)]
        boot = vim.vm.BootOptions
        self._wait(vm.ReconfigVM_Task(vim.vm.ConfigSpec(bootOptions=boot(
            bootOrder=[boot.BootableDiskDevice(deviceKey=disks[0]), boot.BootableCdromDevice()]))))
        return vm

    def set_mark(self, vm: object, value: str) -> None:
        self._wait(vm.ReconfigVM_Task(vim.vm.ConfigSpec(
            extraConfig=[vim.option.OptionValue(key=MARK, value=value)])))

    def power_on(self, vm: object) -> None:
        if vm.runtime.powerState != "poweredOn":
            self._wait(vm.PowerOnVM_Task())

    @staticmethod
    def too_small(vm: object, cpu: int, memory_mb: int) -> bool:
        """Has this VM less than it should? More is fine: someone may have wanted that."""
        return vm.config.hardware.numCPU < cpu or vm.config.hardware.memoryMB < memory_mb

    def grow(self, vm: object, cpu: int, memory_mb: int) -> None:
        """Shut a VM down cleanly, give it at least this much, and start it again."""
        vm.ShutdownGuest()
        give_up = time.monotonic() + SHUTDOWN_SECONDS
        while vm.runtime.powerState != "poweredOff":
            if time.monotonic() > give_up:
                raise console.Stop(f"{vm.name} did not shut down, so its size was not changed. "
                                   "Shut it down in the vSphere Client, then run the same command again.")
            time.sleep(2)
        hardware = vm.config.hardware
        try:
            self._wait(vm.ReconfigVM_Task(vim.vm.ConfigSpec(
                numCPUs=max(cpu, hardware.numCPU), memoryMB=max(memory_mb, hardware.memoryMB))))
        finally:
            self.power_on(vm)

    # ── Deleting ────────────────────────────────────────────────────────────

    def delete_control_node(self, vm: object) -> None:
        """Delete this VM and its kickstart disc. The caller has proved which VM it is."""
        discs = [d.backing.fileName for d in vm.config.hardware.device
                 if isinstance(d, vim.vm.device.VirtualCdrom)
                 and isinstance(d.backing, vim.vm.device.VirtualCdrom.IsoBackingInfo)
                 and d.backing.fileName.endswith("oemdrv.iso")]
        if vm.runtime.powerState != "poweredOff":
            self._wait(vm.PowerOffVM_Task())
        self._wait(vm.Destroy_Task())
        for disc in discs:
            with contextlib.suppress(vim.fault.FileNotFound):
                self._wait(self.content.fileManager.DeleteDatastoreFile_Task(disc, self.datacenter))

    @staticmethod
    def _wait(task: object) -> object:
        while task.info.state in ("queued", "running"):
            time.sleep(0.5)
        if task.info.state == "error":
            raise task.info.error
        return task.info.result
