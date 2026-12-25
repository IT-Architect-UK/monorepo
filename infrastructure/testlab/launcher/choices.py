"""What each setting can be, looked up, so that nobody has to type a name vCenter knows."""

import ipaddress
import re
import socket
from dataclasses import dataclass

from pyVmomi import vim, vmodl

import console
from settings import Settings
from vcenter import VCenter

GB = 1024 ** 3
NOT_UPLOADED = "None of these: it is not uploaded yet"


@dataclass(frozen=True)
class Offer:
    """What the person can choose from, or a suggested answer to a question that stays open."""

    values: tuple[str, ...] = ()
    labels: tuple[str, ...] = ()  # the same values, with what helps to tell them apart
    suggested: object = None
    take_only: bool = True  # a single value is taken without asking
    none_fits: str = ""  # an extra last choice, which keeps the setting as it is


class Choices:
    """Called with a setting's name, gives an Offer, or None if it can only be typed."""

    def __init__(self, vcenter: VCenter, settings: Settings):
        self.vcenter = vcenter
        self.settings = settings

    def __call__(self, name: str) -> Offer | None:
        find = {
            "lab_vcenter_datacenter": self.datacenters,
            "lab_vcenter_cluster": self.clusters,
            "lab_vcenter_esxi_host": self.hosts,
            "lab_vcenter_datastore": self.datastores,
            "lab_iso_datastore": self.datastores,
            "lab_resource_portgroup": lambda: self.networks("lab_resource_vlan_id"),
            "lab_servers_portgroup": lambda: self.networks("lab_servers_vlan_id"),
            "lab_iso_folder": self.iso_folders,
            "lab_iso_rhel_9": lambda: self.isos(r"rhel-9.*dvd"),
            "lab_iso_windows_server_2025": lambda: self.isos(r"win.*2025"),
            "lab_upstream_dns": self.dns_servers,
            "lab_admin_cidrs": self.own_network,
            "lab_seed_protocol": lambda: Offer(("sftp", "smb", "https"), ("sftp", "smb", "https")),
            "lab_seed_auth": self.seed_sign_in,
        }.get(name)
        return find() if find else None

    # ── From vCenter ────────────────────────────────────────────────────────

    def datacenters(self) -> Offer:
        return plain(item.name for item in self.vcenter.all(vim.Datacenter))

    def clusters(self) -> Offer:
        # A host outside any cluster is a compute resource of its own.
        return plain(item.name for item in self.vcenter.all_here(vim.ComputeResource))

    def hosts(self) -> Offer:
        """The hosts of the chosen cluster."""
        cluster = self.settings.get("lab_vcenter_cluster")
        return plain(host.name for item in self.vcenter.all_here(vim.ComputeResource)
                     if item.name == cluster for host in item.host)

    def datastores(self) -> Offer:
        """Every datastore in use, the one with the most free space first."""
        found = sorted((item.summary for item in self.vcenter.all_here(vim.Datastore) if item.summary.accessible),
                       key=lambda summary: -summary.freeSpace)
        return Offer(tuple(s.name for s in found),
                     tuple(f"{s.name}  ({s.freeSpace // GB} GB free)" for s in found))

    def networks(self, vlan_setting: str) -> Offer:
        """Every port group, suggesting the only one on the VLAN that this setting names."""
        vlans = self.vcenter.port_groups()
        wanted = self.settings.get(vlan_setting)
        matching = [name for name, vlan in vlans.items() if vlan == wanted]
        names = tuple(sorted(vlans, key=str.lower))
        return Offer(names, tuple(name if vlans[name] is None else f"{name}  (VLAN {vlans[name]})" for name in names),
                     suggested=matching[0] if len(matching) == 1 else None)

    def iso_folders(self) -> Offer | None:
        """Every folder with ISO files on the ISO datastore, leaving out the lab's own install discs."""
        datastore = self.vcenter.datastore(self.settings.get("lab_iso_datastore"))
        folder = str(self.settings.get("lab_iso_folder"))
        if not datastore:
            return None
        # Searching a whole datastore takes a while, so not if the folder is known to be right.
        if self.settings.saved and self.vcenter.files(datastore, folder):
            return Offer((folder,), (folder,))
        console.note(f"Looking for ISO files on {datastore.name}...")
        try:
            counts = self.vcenter.iso_folders(datastore)
        except (vim.fault.VimFault, vmodl.RuntimeFault) as fault:
            console.warn(f"Could not search {datastore.name}: {fault.msg or type(fault).__name__}")
            return None
        own = f"{self.settings.get('lab_name')}/"
        names = tuple(name for name in sorted(counts) if not f"{name}/".startswith(own))
        return Offer(names, tuple(f"{name or '(top of the datastore)'}  ({counts[name]} ISO files)" for name in names),
                     none_fits=NOT_UPLOADED)

    def isos(self, usual_name: str) -> Offer | None:
        """The ISO files in the ISO folder, suggesting the only one with the usual kind of name."""
        datastore = self.vcenter.datastore(self.settings.get("lab_iso_datastore"))
        files = self.vcenter.files(datastore, str(self.settings.get("lab_iso_folder"))) if datastore else {}
        names = tuple(sorted((name for name in files if name.lower().endswith(".iso")), key=str.lower))
        likely = [name for name in names if re.search(usual_name, name, re.IGNORECASE)]
        # A single file may well be the other one of the two, so it is always a question.
        return Offer(names, tuple(f"{name}  ({files[name] / GB:.1f} GB)" for name in names),
                     suggested=likely[0] if len(likely) == 1 else None,
                     take_only=False, none_fits=NOT_UPLOADED)

    def dns_servers(self) -> Offer:
        """The DNS servers the ESXi host itself uses."""
        return Offer(suggested=self.vcenter.dns_servers() or None)

    # ── From this computer ──────────────────────────────────────────────────

    def own_network(self) -> Offer:
        """The network this computer reaches vCenter from, taken to be a /24."""
        host, _, port = self.vcenter.server.partition(":")
        try:
            with socket.create_connection((host, int(port or 443)), timeout=5) as connection:
                network = ipaddress.ip_network(f"{connection.getsockname()[0]}/24", strict=False)
        except (OSError, ValueError):
            return Offer()
        return Offer(suggested=[str(network)] if network.version == 4 else None)

    def seed_sign_in(self) -> Offer:
        ways = ("password", "ssh_key") if self.settings.get("lab_seed_protocol") == "sftp" else ("password",)
        return Offer(ways, ways)


def plain(names: object) -> Offer:
    """An offer of names that need no explanation."""
    names = tuple(sorted(set(names), key=str.lower))
    return Offer(names, names)


def accounts(secret_names: object) -> Offer | None:
    """vCenter accounts, from Bitwarden: a secret is named after its account, as user@domain."""
    found = plain(name for name in secret_names if re.fullmatch(r"[^@\s]+@[^@\s]+", name))
    return found if found.values else None
