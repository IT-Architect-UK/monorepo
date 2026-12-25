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

    build     ask for any missing setting, check what the lab needs, build AAP01,
              set it up, then run "lab.sh all" on it. Safe to run again: it
              carries on from wherever the last run got to.
    check     only the settings and the checks. Changes nothing in vCenter.
    watch     show the lab run that is going on AAP01, or the last one's summary
    destroy   run "lab.sh destroy all", copy what only AAP01 has to this
              computer and to the datastore, then delete AAP01 as well
"""

import argparse
import os
import socket
import sys
import urllib.parse
from functools import partial
from pathlib import Path

from paramiko import SSHException
from pyVmomi import vim, vmodl

import console
import disc
from bitwarden import Bitwarden, fill_secret_ids, names_seen, sign_in
from choices import Choices, accounts
from node import LAB_SH, LOCAL_YML, RUN_FILE, TOKEN_FILE, Node, NotAllowed, saved_date, settings_in
from settings import COMPANY_PREFIX, Question, Settings, to_yaml
from vcenter import INSTALLING, READY, Unreachable, VCenter

SMALLEST_ISO = 1024 ** 3  # a smaller "DVD" is an upload that has not finished
INSTALL_MINUTES = 60


class Launcher:
    def __init__(self, home: Path):
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.home = home
        self.settings = Settings(home)
        self.node = Node(self.settings, home)
        self.bitwarden: Bitwarden | None = None
        self.vcenter: VCenter | None = None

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
        elif self.node.answers():
            console.note(f"There are no settings on this computer yet, but {self.node.name} is running: using its own.")
            self.node.connect_or_explain()
            self.fetch_settings()
        else:
            console.note(f"There are no settings on this computer yet, and {self.node.name} does not answer it at "
                         f"{self.node.address}. Signing in to vCenter to see what is there.")
        known = self.sign_in()
        if command == "destroy":
            return  # AAP01 has the rest
        if not self.settings.saved:
            self.find_settings(command)
        if not self.settings.saved:
            console.note("This is a new lab. Your answers are kept on this computer. None of them is a password.")

        offers = Choices(self.vcenter, self.settings)
        self.settings.ask_missing(offers)
        self.pick_host(offers)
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

    def find_settings(self, command: str) -> None:
        """Settings the lab already has, when this computer has none and AAP01 did not answer."""
        vm = self.find_node()
        if vm and self.vcenter.mark(vm) != INSTALLING:
            if command == "check" and vm.runtime.powerState != "poweredOn":
                raise console.Stop(f"{vm.name} has the lab's settings, but it is switched off. "
                                   "The build and destroy commands start it.")
            self.start(vm)
            self.fetch_settings()
        elif not vm and (saved := self.newest_saved()):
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
        own = self.node.public_key.split()[1]
        others = [k.strip() for k in keys if k.startswith(("ssh-", "ecdsa-", "sk-")) and own not in k]
        self.settings.set("lab_control_node_ssh_public_keys", others,
                          "Your own SSH public keys, allowed to sign in to AAP01.")

    def find_node(self) -> object | None:
        """AAP01's VM, if there is one. From then on every message calls it what vCenter does."""
        vm = self.vcenter.control_node()
        self.node.vm_name = vm.name if vm else ""
        return vm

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

        try:
            console.ok(f"ESXi host {self.vcenter.host().name}")
        except console.Stop as stop:
            problems.append(str(stop))

        for name in ("lab_resource_portgroup", "lab_servers_portgroup"):
            expect(self.vcenter.network(get(name)), f"port group {get(name)}", f"not in vCenter ({name})")

        datastore = self.vcenter.datastore(get("lab_vcenter_datastore"))
        needed = int(get("lab_gitlab_min_free_gb"))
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

        vm = self.find_node()
        if not vm:
            expect(not self.node.answers(), f"address {self.node.address} for {self.node.name}",
                   f"another machine already uses it, and vCenter has no {self.node.name}")

        # The lab reaches these two itself, and this computer may not be allowed
        # to, so no answer here is worth a mention but proves nothing.
        firewall = urllib.parse.urlsplit(str(get("lab_opnsense_url")))
        seed_port = {"sftp": 22, "smb": 445, "https": 443}[str(get("lab_seed_protocol"))]
        for what, host, port in (("firewall", firewall.hostname, firewall.port or 443),
                                 ("seed store", get("lab_seed_host"), seed_port)):
            if reachable(host, port):
                console.ok(f"{what} {host} answers")
            else:
                console.warn(f"The {what}, {host} port {port}, does not answer this computer. "
                             "That is fine if only the lab network may reach it.")

        if problems:
            raise console.Stop("The lab cannot be built yet:\n" + "\n".join(f"  - {p}" for p in problems))

    def has_value(self, setting: str) -> bool:
        """Does the secret with this setting's ID exist, and hold something?"""
        try:
            return bool(self.bitwarden.read(str(self.settings.get(setting))))
        except console.Stop:
            return False

    # ── build ───────────────────────────────────────────────────────────────

    def build(self) -> None:
        self.gather("build")
        self.check()

        console.step(f"{self.node.name}, the control node")
        vm = self.find_node()
        if vm:
            console.ok(f"{self.node.name} already exists, so it is not built again")
            wanted = self.settings.node()["hostname"]
            if vm.name.lower() != wanted.lower():
                console.note(f"It keeps that name. To have it called {wanted}, run destroy first and then build.")
            self.vcenter.power_on(vm)
        else:
            vm = self.create()
        if self.vcenter.mark(vm) == INSTALLING:
            self.node.wait(INSTALL_MINUTES)
        else:
            self.node.connect_or_explain()
        self.prove_identity(vm)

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
        self.pass_on_prefix()

        self.follow("all")
        console.step("The whole lab is built")
        console.note(f"Sign in to {self.node.name}: ssh -i \"{self.node.key_file}\" {self.node.user}@{self.node.address}")

    def pass_on_prefix(self) -> None:
        """Give an AAP01 set up before the company prefix was a question the answer given here."""
        line = f"{COMPANY_PREFIX}: {to_yaml(self.settings.get(COMPANY_PREFIX))}\n"
        code, _ = self.node.run(f"grep -q '^{COMPANY_PREFIX}:' {LOCAL_YML}")
        if code != 0:
            self.node.need(f"cat >> {LOCAL_YML}", "save the company prefix",
                           f"\n# Company prefix at the start of every server name.\n{line}".encode())

    def create(self) -> object:
        keys = [self.node.public_key, *(self.settings.get("lab_control_node_ssh_public_keys") or [])]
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
        return newest, found[newest]()

    def follow(self, what: str, confirm: str = "") -> None:
        """Run lab.sh on AAP01 and show it. The run goes on there if this computer goes away."""
        console.step(f"lab.sh {what} on {self.node.name}")
        console.note("It goes on if you close this window. To see it again, use the watch command.")
        code, _ = self.node.run(f"{f'LAB_CONFIRM={confirm} ' if confirm else ''}{LAB_SH} {what}", show=True)
        if code == -1:
            raise console.Stop(f"Lost the connection to {self.node.name}. The run goes on without it: "
                               "use the watch command to see it.")
        if code != 0:
            raise console.Stop(f"lab.sh {what} did not finish. Its summary is above.")

    # ── watch ───────────────────────────────────────────────────────────────

    def watch(self) -> None:
        self.node.connect_or_explain()
        code, _ = self.node.run(f"{LAB_SH} watch", show=True)
        if code != 0:
            raise console.Stop("The run did not finish successfully, or the connection was lost.")

    # ── destroy ─────────────────────────────────────────────────────────────

    def destroy(self) -> None:
        self.gather("destroy")
        console.step(f"{self.node.name}, the control node")
        vm = self.find_node()
        if not vm:
            console.ok(f"vCenter has no {self.node.name}: there is nothing to delete")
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
        archive, repositories = self.node.save()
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
            console.warn(f"No Red Hat registration was given back. If console.redhat.com > Inventory still lists "
                         f"{self.node.name}, delete it there.")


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
    parser.add_argument("command", choices=["build", "check", "watch", "destroy"])
    command = parser.parse_args().command
    console.prepare()
    launcher = Launcher(Path(os.environ.get("TESTLAB_HOME") or Path.home() / ".testlab"))
    try:
        if command == "check":
            launcher.gather(command)
            launcher.check()
            console.step("Everything the lab needs is there")
        else:
            getattr(launcher, command)()
        return 0
    except console.Stop as stop:
        console.stopped(str(stop))
        return 1
    except (vmodl.MethodFault, vmodl.RuntimeFault) as fault:
        console.stopped(f"vCenter refused a step: {fault.msg or type(fault).__name__}")
        return 1
    except (OSError, SSHException) as error:
        console.stopped(f"a connection failed: {error}. Run the same command to carry on.")
        return 1
    except KeyboardInterrupt:
        print("\nStopped here. A lab run that had started on AAP01 goes on: use the watch command to see it.")
        return 130
    finally:
        launcher.close()


if __name__ == "__main__":
    sys.exit(main())
