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
from pathlib import Path

from paramiko import SSHException
from pyVmomi import vmodl

import console
import disc
from bitwarden import Bitwarden, fill_secret_ids, sign_in
from node import LAB_SH, LOCAL_YML, RUN_FILE, TOKEN_FILE, Node, saved_date
from settings import COMPANY_PREFIX, GROUP_VARS, Settings, read_questions, to_yaml
from vcenter import INSTALLING, READY, VCenter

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

    def gather(self, building: bool = True) -> None:
        """Settings, the Bitwarden token and vCenter: what every command but watch starts with."""
        console.step("Settings")
        if not self.settings.saved and self.node.answers():
            console.note(f"There are no settings on this computer yet, but {self.node.name} is running: using its own.")
            self.node.connect_or_explain()
            self.fetch_settings()
        self.settings.ask_missing(building)
        self.bitwarden = sign_in(self.settings)
        fill_secret_ids(self.settings, self.bitwarden)
        console.ok(f"settings are complete ({self.settings.path})")
        password = self.bitwarden.read(str(self.settings.get("lab_bws_vcenter_password_id")))
        self.vcenter = VCenter(self.settings, password, self.home)
        console.ok(f"signed in to vCenter {self.settings.get('lab_vcenter_server')}")

    def fetch_settings(self) -> None:
        """Take AAP01's local.yml, and the keys it lets in, as this computer's settings."""
        self.settings.replace_file(self.node.need(f"cat {LOCAL_YML}", "read local.yml") + "\n")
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

        secrets = [q for q in read_questions(GROUP_VARS / "local.yml.example") if q.is_secret_id and not q.optional]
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
        self.gather()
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
        """Give a new AAP01 what the last one had, from this computer or the datastore."""
        here = {p.name: p for p in (self.home / "saved").glob("*.tar.gz") if saved_date(p.name)}
        store = str(self.settings.get("lab_vcenter_datastore"))
        folder = f"{self.datastore_folder}/saved"
        there = [n for n in self.vcenter.files(self.vcenter.datastore(store), folder) if saved_date(n)]
        if not here and not there:
            console.note("There are no saved files from an earlier lab to put back.")
            return
        newest = max([*here, *there], key=saved_date)
        data = here[newest].read_bytes() if newest in here else self.vcenter.download(store, f"{folder}/{newest}")
        self.node.restore(data)
        console.ok(f"put back the files saved from the last control node ({newest})")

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
        self.gather(building=False)
        console.step(f"{self.node.name}, the control node")
        vm = self.find_node()
        if not vm:
            console.ok(f"vCenter has no {self.node.name}: there is nothing to delete")
            return
        never_used = self.vcenter.mark(vm) == INSTALLING and not self.has_run_lab()
        if never_used:
            console.note(f"{self.node.name} never finished being set up, so it has built nothing and holds nothing.")
        else:
            self.vcenter.power_on(vm)
            if not self.node.answers():
                self.node.wait(10)
            self.node.connect_or_explain()
            self.prove_identity(vm)
            console.ok(f"signed in to {self.node.name}, and it is the VM {vm.name} in vCenter")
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
            launcher.gather()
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
