# /// script
# requires-python = ">=3.11,<3.15"
# dependencies = [
#     "bitwarden-sdk>=2.0",
#     "cryptography>=43",
#     "paramiko>=4.0",
#     "pycdlib>=1.14",
#     "pyvmomi>=8.0.3.0.1",
#     "pyyaml>=6.0",
# ]
# ///
"""Build the whole test lab from an empty vCenter, or remove every part of it.

Started by testlab.ps1 (Windows) or testlab.sh (Linux, macOS), which only fetch
what this program needs. All the work is here, so both behave the same.

    build     ask for any missing setting, check what the lab needs, build the control
              node, set it up, then run "lab.sh all" on it. Safe to run again: it
              carries on from wherever the last run got to.
    build PHASE
              run only that phase of a lab that is already there, such as aap. Without
              one, a lab that is already there carries on with a build that did not
              finish, or else asks which phase to run. "build all" goes over every
              phase again
    check     only the settings and the checks. Changes nothing in vCenter.
    watch     show the lab run that is going on, or the last one's summary
    vpn       let this computer into the lab from outside: run at home, it sets up a VPN
              on the firewall and on this computer (Windows only)
    vpn check from outside, with the VPN on: is everything in reach?
    destroy   run "lab.sh destroy all", copy what only the control node has to
              this computer and to the datastore, then delete it as well
"""

import argparse
import os
import re
import socket
import sys
import time
import urllib.parse
from functools import partial
from pathlib import Path

from paramiko import SSHException
from pyVmomi import vim, vmodl

import console
import disc
import firewall
import vpn
from bitwarden import Bitwarden, fill_secret_ids, names_seen, sign_in
from choices import Choices, accounts
from node import LAB_SH, LOCAL_YML, RESUME_FILE, RUN_FILE, TOKEN_FILE, Node, NotAllowed, repositories_saved, saved_date, settings_in
from settings import Question, Settings, to_yaml
from vcenter import INSTALLING, READY, Unreachable, VCenter

# The phases, in build order, from the one place that lists them.
PHASES = re.search(r'^PHASES="([^"]+)"', (Path(__file__).parent.parent / "lab.sh").read_text(encoding="utf-8"),
                   re.MULTILINE)[1].split()
NEEDS_FULL_SIZE = {"aap"}  # the phases that cannot run on an AAP01 of an earlier, smaller size
SMALLEST_ISO = 1024 ** 3  # a smaller "DVD" is an upload that has not finished
INSTALL_MINUTES = 60
TESTED_VSPHERE = "8."  # the start of its version number
# The section of the README with the same heading has the whole of it.
LIMITS = """This builds one kind of lab, and has been proved in one place. It needs:
  - vCenter and ESXi 8, with a port group on each of two VLANs
  - OPNsense 26 as the router of both. No other firewall works
  - an ISO of RHEL 9 and one of Windows Server 2025, and a Red Hat subscription
  - Bitwarden Secrets Manager for the passwords, and a NAS or other file server
  - about {memory} GB of memory, {cpu} virtual CPUs and {disk} GB of disk
Everything, and what is not supported: infrastructure/testlab/README.md, "What you need"."""


class Launcher:
    def __init__(self, home: Path):
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.home = home
        self.settings = Settings(home)
        self.node = Node(self.settings, home)
        self.bitwarden: Bitwarden | None = None
        self.vcenter: VCenter | None = None
        self.showing_run = False
        self.unmarked: object = None  # a VM the person said is the control node, or False for none
        self.saved_copy: tuple[str, bytes] | None = None

    def close(self) -> None:
        self.node.close()
        if self.vcenter:
            self.vcenter.close()

    @property
    def datastore_folder(self) -> str:
        """Where the launcher keeps its own files on the lab datastore."""
        return f"{self.settings.get('lab_name')}/control-node"

    # ── Settings and sign-in ────────────────────────────────────────────────

    def gather(self, command: str) -> None:
        """Sign in to Bitwarden and vCenter, then settle every setting: what all commands but watch start with.

        The settings come from the first of these that has them: this computer,
        AAP01, the copy saved from the last AAP01, and only then the person.
        """
        console.step("Settings")
        if self.settings.saved:
            console.note(f"Using the settings on this computer, {self.settings.path}.")
        else:
            if command in ("build", "check"):
                for line in LIMITS.format(**self.settings.size()).splitlines():
                    console.note(line)
                print()
            console.note("There are no settings on this computer yet. Signing in to vCenter, to see if it has a lab.")
        known = self.sign_in()
        if command == "destroy":
            return  # AAP01 has the rest
        if not self.settings.saved:
            self.find_settings(command)
        if command == "watch":
            if not self.settings.saved:
                raise console.Stop("vCenter has no lab that this tool built, so there is no run to show.")
            return
        if not self.settings.saved:
            console.note("This is a new lab. Your answers are kept on this computer. None of them is a password.")

        offers = Choices(self.vcenter, self.settings)
        self.settings.ask_missing(offers)
        self.pick_host(offers)
        self.note_vlans()
        fill_secret_ids(self.settings, known)
        if not self.settings.saved:
            self.settings.save_first()
        console.ok(f"settings are complete ({self.settings.path})")

    def sign_in(self) -> dict[str, str]:
        """Bitwarden first, because it has the vCenter password. Returns the IDs of its secrets by name."""
        settings, password_id = self.settings, "lab_bws_vcenter_password_id"
        self.bitwarden = sign_in(settings)
        known = names_seen(self.bitwarden) if settings.missing() else {}
        account = "lab_vcenter_username"
        settings.ask_if_needed(account, None if account in settings.local else accounts(known))
        fill_secret_ids(settings, known, only=password_id)
        password = self.bitwarden.read(str(settings.get(password_id)))
        while not self.vcenter:
            typed = settings.ask_if_needed("lab_vcenter_server")
            try:
                self.vcenter = VCenter(settings, password, self.home)
            except Unreachable as problem:
                if not typed:
                    raise
                console.note(str(problem))
                del settings.local["lab_vcenter_server"]
        console.ok(f"signed in to vCenter {settings.get('lab_vcenter_server')}")
        self.pick_datacenter()
        return known

    def pick_datacenter(self) -> None:
        name = "lab_vcenter_datacenter"
        offer = Choices(self.vcenter, self.settings)(name)
        if not offer.values:
            raise console.Stop(f"{self.settings.get('lab_vcenter_username')} sees no datacenter in vCenter.")
        self.settings.ask_if_needed(name, offer)
        self.vcenter.use_datacenter(self.settings.get(name))

    def pick_host(self, offers: Choices) -> None:
        """With several ESXi hosts, the lab has to be told which one to build on."""
        name = "lab_vcenter_esxi_host"
        hosts = self.vcenter.all_here(vim.HostSystem)
        if len(hosts) > 1 and self.settings.get(name) not in [host.name for host in hosts]:
            question = Question(name, "ESXi host the lab VMs run on.", "")
            self.settings.pick_one(question, offers(name), self.settings.get(name), missing=False)

    def note_vlans(self) -> None:
        """The VLAN IDs, read from the port groups. A port group without a single one leaves them as they are."""
        vlans = self.vcenter.port_groups()
        for kind in ("resource", "servers"):
            name, vlan = f"lab_{kind}_vlan_id", vlans.get(self.settings.get(f"lab_{kind}_portgroup"))
            if vlan and vlan != self.settings.get(name):
                self.settings.set(name, vlan, f"VLAN ID of the port group in lab_{kind}_portgroup.")

    def find_settings(self, command: str) -> None:
        """Settings the lab already has, when this computer has none."""
        vm = self.find_node()
        if vm and self.vcenter.mark(vm) == INSTALLING and not self.has_run_lab():
            raise console.Stop(f"{vm.name} is still being set up from another computer. Finish it there, "
                               "or use the destroy command to remove it and start again.")
        if vm:
            console.note(f"vCenter has {vm.name}, the control node of a lab: using its settings.")
            if command in ("check", "watch") and vm.runtime.powerState != "poweredOn":
                raise console.Stop(f"{vm.name} has the lab's settings, but it is switched off. "
                                   "The build and destroy commands start it.")
            self.start(vm)
            self.prove_identity(vm)
            self.fetch_settings()
        elif saved := self.newest_saved():
            name, data = saved
            self.settings.replace_file(settings_in(data))
            console.ok(f"using the settings saved from the last control node ({name})")
        else:
            return
        self.pick_datacenter()

    def start(self, vm: object) -> None:
        """Switch AAP01 on if it is off, and sign in to it."""
        was_on = vm.runtime.powerState == "poweredOn"
        self.vcenter.power_on(vm)
        if not self.settings.saved:
            # One that did not note its address has to run before VMware Tools reports it.
            give_up = time.monotonic() + (0 if was_on else 300)
            while not (address := self.vcenter.address(vm)):
                if time.monotonic() > give_up:
                    raise console.Stop(f"vCenter does not know the address of {vm.name}. "
                                       "Run this again once VMware Tools is running in it.")
                time.sleep(5)
            self.node.vm_address = address
        if not self.node.answers():
            if was_on:
                raise console.Stop(
                    f"{vm.name} is running, but does not answer this computer at {self.node.address} port 22. Nothing "
                    "was changed. Check that the firewall lets this computer's network reach it. If it has only just "
                    "started, run this again in a minute.")
            self.node.wait(10)
        self.node.connect_or_explain()

    def fetch_settings(self) -> None:
        """Take AAP01's local.yml, and the keys it lets in, as this computer's settings.

        An answer that only this computer has, such as a new company prefix, stays.
        """
        before = self.settings.local
        self.settings.replace_file(self.node.need(f"cat {LOCAL_YML}", "read local.yml") + "\n")
        for name, value in before.items():
            if name not in self.settings.local:
                self.settings.set(name, value)
        keys = self.node.need("cat ~/.ssh/authorized_keys", "read its SSH keys").splitlines()
        self.settings.set("lab_control_node_ssh_public_keys",
                          [key.strip() for key in keys if key.startswith(("ssh-", "ecdsa-", "sk-"))],
                          "SSH public keys that may sign in to the control node.")

    def find_node(self) -> object | None:
        """The control node's VM, if there is one. From then on every message calls it what vCenter does."""
        vm = self.vcenter.control_node() or self.ask_unmarked()
        self.node.vm_name = vm.name if vm else ""
        self.node.vm_address = self.vcenter.address(vm) if vm and not self.settings.saved else ""
        return vm

    def ask_unmarked(self) -> object | None:
        """The control node among VMs that only look like one. Asked once, and never guessed."""
        if self.unmarked is None:
            found = self.vcenter.lookalikes()
            if found:
                console.note("vCenter has no VM with this tool's mark. Is one of these the lab's control node?")
                state = {"poweredOn": "running", "poweredOff": "switched off"}
                labels = [f"{vm.name}  ({state.get(vm.runtime.powerState, vm.runtime.powerState)})" for vm in found]
                picked = console.choose([*labels, "None of these"])
                self.unmarked = found[picked] if picked < len(found) else False
        return self.unmarked or None

    # ── What has to exist first ─────────────────────────────────────────────

    def check(self) -> None:
        """Look at everything the lab needs, then list all that is missing at once."""
        console.step("What the lab needs")
        get, problems = self.settings.get, []

        def expect(good: object, what: str, fix: str) -> None:
            if good:
                console.ok(what)
            else:
                problems.append(f"{what}: {fix}")

        vm = self.find_node()
        try:
            host = self.vcenter.host()
            console.ok(f"ESXi host {host.name}")
            self.note_untested(host)
        except console.Stop as stop:
            problems.append(str(stop))

        for name in ("lab_resource_portgroup", "lab_servers_portgroup"):
            expect(self.vcenter.network(get(name)), f"port group {get(name)}", f"not in vCenter ({name})")

        datastore = self.vcenter.datastore(get("lab_vcenter_datastore"))
        # Half of a lab that exists is already on the datastore, and each phase checks for itself.
        needed = int(get("lab_gitlab_min_free_gb" if vm else "lab_min_free_gb"))
        free = datastore.summary.freeSpace // 1024 ** 3 if datastore else 0
        expect(free >= needed, f"datastore {get('lab_vcenter_datastore')}, {free} GB free",
               f"needs at least {needed} GB free" if datastore else "not in vCenter (lab_vcenter_datastore)")

        library = self.vcenter.datastore(get("lab_iso_datastore"))
        folder = f"[{get('lab_iso_datastore')}] {get('lab_iso_folder')}"
        isos = self.vcenter.files(library, str(get("lab_iso_folder"))) if library else {}
        for name in ("lab_iso_rhel_9", "lab_iso_windows_server_2025"):
            expect(isos.get(get(name), 0) >= SMALLEST_ISO, str(get(name)),
                   f"missing, or not fully uploaded, in {folder} (docs/source-files.md, or set {name})")

        secrets = [q for q in self.settings.questions() if q.is_secret_id and not q.optional]
        unreadable = [q.name for q in secrets if not self.has_value(q.name)]
        expect(not unreadable, f"{len(secrets)} Bitwarden secrets",
               f"could not be read, or are empty: {', '.join(unreadable)}")

        if not vm:
            expect(not self.node.answers(), f"address {self.node.address} for {self.node.name}",
                   f"another machine already uses it, and vCenter has no {self.node.name}")
            self.tell_saved()

        # The lab reaches these two itself, and this computer may not be allowed
        # to, so no answer here is worth a mention but proves nothing.
        router = urllib.parse.urlsplit(str(get("lab_opnsense_url")))
        seed_port = {"sftp": 22, "smb": 445, "https": 443}[str(get("lab_seed_protocol"))]
        for what, host, port in (("firewall", router.hostname, router.port or 443),
                                 ("seed store", get("lab_seed_host"), seed_port)):
            if reachable(host, port):
                console.ok(f"{what} {host} answers")
                if what == "firewall" and not unreadable:
                    problems += self.firewall_faults()
            else:
                console.warn(f"The {what}, {host} port {port}, does not answer this computer. "
                             "That is fine if only the lab network may reach it.")

        if problems:
            raise console.Stop("The lab cannot be built yet:\n" + "\n".join(f"  - {p}" for p in problems))

    def note_untested(self, host: object) -> None:
        """Say where this vCenter and host differ from what the lab has been proved on. Neither stops a build."""
        product = host.config.product if host.config else None
        for name, version in (("vCenter", self.vcenter.content.about.version),
                              (host.name, product.version if product else "")):
            if version and not version.startswith(TESTED_VSPHERE):
                console.warn(f"{name} is version {version}. The lab has only been tested on {TESTED_VSPHERE}x.")
        memory, needed = host.summary.hardware.memorySize // 1024 ** 3, self.settings.size()["memory"]
        if memory < needed:
            console.warn(f"{host.name} has {memory} GB of memory, and the lab's servers have {needed} GB between them. "
                         "They may be slow, or not all start.")

    def firewall_faults(self) -> list[str]:
        """Can the lab use the firewall? Reads from it only. Nothing to say if this computer cannot ask."""
        get, read = self.settings.get, self.bitwarden.read
        try:
            found = firewall.faults(str(get("lab_opnsense_url")), read(str(get("lab_bws_opnsense_api_key_id"))),
                                    read(str(get("lab_bws_opnsense_api_secret_id"))),
                                    bool(get("lab_opnsense_validate_certs")))
        except firewall.NotAsked as reason:
            console.warn(f"This computer could not check the firewall's API ({reason}). "
                         "The network phase does, before it changes anything.")
            return []
        if not found:
            console.ok("OPNsense accepts the lab's API user, and has every rule setting the lab uses")
        return [f"firewall {get('lab_opnsense_url')}: {fault} (docs/network.md)" for fault in found]

    def has_value(self, setting: str) -> bool:
        """Does the secret with this setting's ID exist, and hold something?"""
        try:
            return bool(self.bitwarden.read(str(self.settings.get(setting))))
        except console.Stop:
            return False

    # ── build ───────────────────────────────────────────────────────────────

    def build(self, ask_nothing: bool = False) -> None:
        self.gather("build")
        vm = self.find_node()
        there = bool(vm) and self.vcenter.mark(vm) != INSTALLING
        if there and not ask_nothing:
            console.step("What to run")
            if phase := self.unfinished(vm):
                console.note(f"The last build did not get past the {phase} phase, so it carries on from there. "
                             "To go over every phase instead: build all")
                self.run_phase("all")
                return
            console.note("The lab is already there. Adding or changing one part needs only its own phase.")
            picked = console.choose([*PHASES, "all of them (goes over every server again)"])
            if picked < len(PHASES):
                self.run_phase(PHASES[picked])
                return
        self.check()

        console.step("The control node")
        vm = self.find_node()
        if vm:
            console.ok(f"{self.node.name} already exists, so it is not built again")
            wanted = self.settings.node()["hostname"]
            if vm.name.lower() != wanted.lower():
                console.note(f"It keeps that name. To have it called {wanted}, run destroy first and then build.")
            self.vcenter.power_on(vm)
        else:
            if not self.newest_saved() and console.ask(
                    "This starts an empty lab. If you had one before, its files would be lost. "
                    "Type new to go on") != "new":
                raise console.Stop("Nothing was built.")
            vm = self.create()
        if self.vcenter.mark(vm) == INSTALLING:
            self.node.wait(INSTALL_MINUTES)
        else:
            self.node.connect_or_explain()
        self.prove_identity(vm)
        self.grow_if_needed(vm)
        self.allow_keys()

        if self.vcenter.mark(vm) == INSTALLING:
            self.restore_saved()
        console.step(f"Setting up {self.node.name}")
        # Sent over SSH, straight into the file the bootstrap and lab.sh read.
        self.node.write(TOKEN_FILE, self.bitwarden.token.encode() + b"\n")
        code, _ = self.node.run("testlab-seed/bootstrap-aap01.sh", show=True)
        if code != 0:
            raise console.Stop(f"Setting up {self.node.name} did not finish. "
                               "Put right what it says above, then run the same command to carry on.")
        self.vcenter.set_mark(vm, READY)
        self.pass_on_new_settings()

        self.follow("all --full" if there else "all")
        console.step("The whole lab is built")
        console.note(f"Sign in to {self.node.name}: ssh -i \"{self.node.key_file}\" {self.node.user}@{self.node.address}")

    def build_phase(self, phase: str) -> None:
        """Run one phase of a lab whose control node is set up. The phase checks what it needs by itself."""
        self.gather("build")
        self.run_phase(phase)

    def unfinished(self, vm: object) -> str:
        """The phase that the last build of the whole lab has still to pass, if it did not finish."""
        self.start(vm)
        self.prove_identity(vm)
        code, phase = self.node.run(f"cat {RESUME_FILE}")
        return phase.strip() if code == 0 and phase.strip() in PHASES else ""

    def run_phase(self, phase: str) -> None:
        """Run one phase, or with "all" the rest of a build that did not finish."""
        console.step("The rest of the build" if phase == "all" else f"Only the {phase} phase")
        vm = self.find_node()
        if not vm or self.vcenter.mark(vm) == INSTALLING:
            raise console.Stop("The lab has no control node that is ready yet. Run build without a phase first.")
        self.start(vm)
        self.prove_identity(vm)
        if phase in {*NEEDS_FULL_SIZE, "all"}:
            self.grow_if_needed(vm)
        self.allow_keys()
        self.pass_on_new_settings()
        self.follow(phase)

    def allow_keys(self) -> None:
        """Let the SSH keys in the settings sign in to AAP01."""
        if added := self.node.allow(self.ssh_keys()):
            console.ok(f"SSH keys added from the settings: {len(added)}")

    def grow_if_needed(self, vm: object) -> None:
        """Give an AAP01 built when the lab needed less what lab.yml says now. It restarts once."""
        cpu, memory_mb = (int(self.settings.get(f"lab_control_node_{part}")) for part in ("cpu", "memory_mb"))
        if not self.vcenter.too_small(vm, cpu, memory_mb):
            return
        if self.is_running_lab():
            raise console.Stop(f"{self.node.name} needs more memory, which takes a restart, but it is running a lab "
                               "phase now. Use the watch command to see it, and run this again when it has finished.")
        console.note(f"Giving {self.node.name} {cpu} virtual CPUs and {memory_mb // 1024} GB of memory. It restarts once.")
        self.node.close()
        self.vcenter.grow(vm, cpu, memory_mb)
        self.node.wait(10)
        console.ok(f"{self.node.name} has {cpu} virtual CPUs and {memory_mb // 1024} GB of memory")

    def is_running_lab(self) -> bool:
        """Is a lab.sh run going on there? The same test as lab.sh's own (run_active)."""
        code, _ = self.node.run(
            f"{{ read -r pid; read -r _; read -r log; }} < {RUN_FILE} && test ! -f \"$log.rc\" "
            "&& grep -qF \"$log\" \"/proc/$pid/cmdline\"")
        return code == 0

    def pass_on_new_settings(self) -> None:
        """Give an AAP01 set up before a question was added the answer given here."""
        there = self.node.need(f"cat {LOCAL_YML}", "read local.yml")
        for question in self.settings.questions():
            if question.name in self.settings.local and not re.search(rf"^{question.name}:", there, re.MULTILINE):
                line = f"{question.name}: {to_yaml(self.settings.local[question.name])}"
                self.node.need(f"cat >> {LOCAL_YML}", f"save {question.name}",
                               f"\n# {question.comment}\n{line}\n".encode())

    def create(self) -> object:
        keys = self.ssh_keys()
        if any('"' in key or "\n" in key for key in keys):
            raise console.Stop("lab_control_node_ssh_public_keys must be plain OpenSSH public keys, without quotes.")
        path = f"{self.datastore_folder}/{self.node.name.lower()}-oemdrv.iso"
        self.vcenter.upload(str(self.settings.get("lab_vcenter_datastore")), path,
                            disc.build_disc(self.settings, keys))
        console.ok("install disc uploaded")
        vm = self.vcenter.create_control_node(path)
        self.node.forget_host_key()
        self.vcenter.power_on(vm)
        console.ok(f"{self.node.name} created and started: Red Hat Enterprise Linux installs by itself, "
                   "in about 15 minutes")
        return vm

    def ssh_keys(self) -> list[str]:
        """Every key that may sign in to AAP01: this computer's, and those in the settings. Each once."""
        keys = [self.node.public_key, *(self.settings.get("lab_control_node_ssh_public_keys") or [])]
        return list({key.split()[1]: key for key in keys}.values())

    def prove_identity(self, vm: object) -> None:
        """Stop unless the machine signed in to is this VM, and is a lab control node."""
        hardware_id = self.node.need("sudo cat /sys/class/dmi/id/product_uuid", "read the hardware ID")
        if not self.vcenter.is_machine(vm, hardware_id):
            raise console.Stop(f"The machine at {self.node.address} is not the VM called {vm.name} in vCenter. "
                               "Nothing was changed.")
        self.node.need("test -f testlab-seed/bootstrap-aap01.sh", "find the lab's install files")

    def restore_saved(self) -> None:
        """Give a new AAP01 what the last one had."""
        saved = self.newest_saved()
        if not saved:
            console.note("There are no saved files from an earlier lab to put back.")
            return
        name, data = saved
        self.node.restore(data)
        console.ok(f"put back the files saved from the last control node ({name})")

    def newest_saved(self) -> tuple[str, bytes] | None:
        """The newest copy that destroy saved, from this computer or any datastore."""
        if self.saved_copy:
            return self.saved_copy
        found = {p.name: p.read_bytes for p in (self.home / "saved").glob("*.tar.gz") if saved_date(p.name)}
        folder = f"{self.datastore_folder}/saved"
        for datastore in self.vcenter.all_here(vim.Datastore):
            try:
                names = self.vcenter.files(datastore, folder) if datastore.summary.accessible else {}
            except (vim.fault.VimFault, vmodl.RuntimeFault):
                if datastore.name == self.settings.get("lab_vcenter_datastore"):
                    raise  # the lab's own: a saved copy there must not be missed
                console.warn(f"Could not look for saved files on {datastore.name}.")
                continue
            for name in names:
                if saved_date(name):
                    found.setdefault(name, partial(self.vcenter.download, datastore.name, f"{folder}/{name}"))
        if not found:
            return None
        newest = max(found, key=saved_date)
        self.saved_copy = newest, found[newest]()
        return self.saved_copy

    def tell_saved(self) -> None:
        """Say what is left of the last lab once its control node is gone."""
        if saved := self.newest_saved():
            console.ok(f"saved from the last control node: {saved[0]}, "
                       f"with {repositories_saved(saved[1])} team repositories")
        else:
            console.warn("There is no saved copy of an earlier lab, on this computer or on any datastore.")

    def follow(self, what: str, confirm: str = "", options: str = "") -> None:
        """Run lab.sh on AAP01 and show it. The run goes on there if this computer goes away."""
        console.step(f"lab.sh {what} on {self.node.name}")
        console.note("It goes on if you close this window. To see it again, use the watch command.")
        self.showing_run = True
        code, _ = self.node.run(f"{f'LAB_CONFIRM={confirm} ' if confirm else ''}{LAB_SH} {what} {options}".rstrip(), show=True)
        self.showing_run = code == -1
        if code == -1:
            raise console.Disconnected
        if code != 0:
            raise console.Stop(f"lab.sh {what} did not finish. Its summary is above.")

    # ── watch ───────────────────────────────────────────────────────────────

    def watch(self) -> None:
        if not self.settings.saved:
            self.gather("watch")
        self.node.connect_or_explain()
        self.showing_run = True
        code, _ = self.node.run(f"{LAB_SH} watch", show=True)
        self.showing_run = code == -1
        if code == -1:
            raise console.Disconnected
        if code != 0:
            raise console.Stop("The run did not finish successfully. Its summary is above.")

    # ── vpn ─────────────────────────────────────────────────────────────────

    def vpn(self) -> None:
        """Make this computer a device of the VPN. Run again, it gets a new key."""
        vpn.only_on_windows()
        if not self.settings.saved:
            self.gather("watch")
        self.node.connect_or_explain()
        if vpn.is_inside(self.settings, self.node.local_address):
            raise console.Stop("This computer is using the VPN now, and setting it up again would cut it off. "
                               "Switch the VPN off and run this on your home network.")
        name, keys = vpn.device_name(), vpn.Keys()
        self.follow("vpn", options=vpn.options(name, keys.public))
        console.step("This computer")
        filled = vpn.fill(self.node.need(f"cat {vpn.CLIENT_FILE.format(name)}", "read this computer's VPN settings"), keys)
        vpn.install(filled, self.home)
        console.ok(f"the WireGuard app has the tunnel {vpn.TUNNEL}")
        console.note("Leave it off at home. To try it: connect this computer to your phone's hotspot, switch it on")
        console.note("in the WireGuard app (by the clock), and run this command again with the word check after vpn.")

    def vpn_check(self) -> None:
        """Is the lab in reach through the VPN? Changes nothing, and signs in to nothing."""
        if not self.settings.saved:
            raise console.Stop("This computer has no lab settings. Run the vpn command at home first.")
        console.step("The lab, through the VPN")
        if problems := vpn.problems(self.settings, self.node):
            raise console.Stop("The VPN does not work yet:\n" + "\n".join(f"  - {p}" for p in problems))
        console.step("The VPN works")

    # ── destroy ─────────────────────────────────────────────────────────────

    def destroy(self) -> None:
        self.gather("destroy")
        console.step("The control node")
        vm = self.find_node()
        if not vm:
            console.ok("vCenter has no control node of this lab: there is nothing to delete")
            self.tell_saved()
            return
        never_used = self.vcenter.mark(vm) == INSTALLING and not self.has_run_lab()
        if never_used:
            console.note(f"{self.node.name} never finished being set up, so it has built nothing and holds nothing.")
        else:
            self.start(vm)
            self.prove_identity(vm)
            console.ok(f"signed in to {self.node.name}, and it is the VM {vm.name} in vCenter")
            if not self.settings.saved:
                self.fetch_settings()
            console.note(f"It holds {self.node.saved_repositories()} saved team repositories. "
                         "Any GitLab that is running is saved again first.")
            console.note("First the whole lab is removed. Then the saved team scripts, firewall backups, logs and")
            console.note(f"settings are copied to {self.home} and to the lab datastore.")
            if left_out := self.node.not_kept():
                console.warn("NOT copied, and lost for good: " + ", ".join(left_out))
        full_name = f"{vm.name.lower()}.{self.settings.get('lab_domain')}"
        if console.ask(f"This deletes the whole lab AND {self.node.name}. Type {full_name} to go on") != full_name:
            raise console.Stop("Not confirmed. Nothing was changed.")

        if not never_used:
            self.follow("destroy all", confirm=str(self.settings.get("lab_domain")))
            self.save()
        self.unregister()
        console.step(f"Deleting {self.node.name}")
        self.node.close()
        self.vcenter.delete_control_node(vm)
        self.node.forget_host_key()
        console.ok(f"{self.node.name} is deleted. The build command starts again from nothing.")

    def has_run_lab(self) -> bool:
        """Has lab.sh ever run on an AAP01 whose set-up never finished? Then it holds something."""
        try:
            self.node.connect()
        except NotAllowed:  # installed, from another computer
            self.node.connect_or_explain()
        except Exception:  # still installing, or the install failed
            return False
        code, _ = self.node.run(f"test -e {RUN_FILE}")
        return code == 0

    def save(self) -> None:
        """Two verified copies of what only AAP01 has. Anything less stops the destroy."""
        console.step(f"Saving what only {self.node.name} has")
        self.fetch_settings()
        archive, repositories = self.node.save(self.settings.path.read_bytes())
        console.ok(f"{archive} ({repositories} team repositories)")
        store, folder = str(self.settings.get("lab_vcenter_datastore")), f"{self.datastore_folder}/saved"
        self.vcenter.upload(store, f"{folder}/{archive.name}", archive.read_bytes())
        stored = self.vcenter.files(self.vcenter.datastore(store), folder).get(archive.name)
        if stored != archive.stat().st_size:
            raise console.Stop(f"The copy on the datastore is not complete. {self.node.name} was not deleted.")
        console.ok(f"[{store}] {folder}/{archive.name}")

    def unregister(self) -> None:
        """Give the Red Hat registration back. Not reaching it must not stop the clean-up."""
        try:
            if not self.node.client:
                self.node.connect()
            code, _ = self.node.run("sudo subscription-manager unregister")
        except Exception:  # half installed, or switched off
            code = 1
        if code == 0:
            console.ok("Red Hat registration given back")
        else:
            console.warn(f"{self.node.name} could not give its Red Hat registration back. The next lab removes it "
                         "with its first destroy, or at once with: lab.sh destroy registrations")


def reachable(host: object, port: int) -> bool:
    try:
        socket.create_connection((str(host), port), timeout=5).close()
        return True
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(
        prog=os.environ.get("TESTLAB_COMMAND", "testlab"), description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["build", "check", "watch", "vpn", "destroy"])
    parser.add_argument("phase", nargs="?", choices=[*PHASES, "all", "check"],
                        help="with build: run only this phase, or all. With vpn: check")
    given = parser.parse_args()
    command = given.command
    if given.phase and (command not in ("build", "vpn") or (command == "vpn") != (given.phase == "check")):
        parser.error("only build takes a phase, and only vpn takes check")
    console.prepare()
    launcher = Launcher(Path(os.environ.get("TESTLAB_HOME") or Path.home() / ".testlab"))
    try:
        if command == "check":
            launcher.gather(command)
            launcher.check()
            console.step("Everything the lab needs is there")
        elif command == "vpn":
            launcher.vpn_check() if given.phase else launcher.vpn()
        elif given.phase == "all":
            launcher.build(ask_nothing=True)
        elif given.phase:
            launcher.build_phase(given.phase)
        else:
            getattr(launcher, command)()
        return 0
    except console.Stop as stop:
        console.stopped(str(stop))
        return 1
    except (vmodl.MethodFault, vmodl.RuntimeFault) as fault:
        console.stopped(f"vCenter refused a step: {fault.msg or type(fault).__name__}")
        return 1
    except (console.Disconnected, OSError, SSHException) as error:
        if launcher.showing_run:
            console.goes_on(f"the lab run on {launcher.node.name}")
            return 1
        console.stopped(f"a connection failed: {error}. Run the same command to carry on.")
        return 1
    except KeyboardInterrupt:
        if launcher.showing_run:
            console.goes_on(f"the lab run on {launcher.node.name}")
        else:
            print("\nStopped here.")
        return 130
    finally:
        launcher.close()


if __name__ == "__main__":
    sys.exit(main())
