"""AAP01 over SSH: wait for it, run commands on it, save and restore its files."""

import codecs
import hashlib
import io
import logging
import re
import shlex
import socket
import sys
import tarfile
import time
from datetime import datetime
from pathlib import Path

import paramiko
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import console
from settings import GROUP_VARS, REPO_DIR, Settings

# Waiting for a machine means many failed connections. They are handled here, so
# paramiko need not print a traceback for each.
logging.getLogger("paramiko").setLevel(logging.CRITICAL + 1)

# Where things are on AAP01, relative to the admin user's home.
LAB_SH = "monorepo/infrastructure/testlab/lab.sh"
LOCAL_YML = "monorepo/" + (GROUP_VARS / "local.yml").relative_to(REPO_DIR).as_posix()
TOKEN_FILE = ".config/testlab/bws-token"
RUN_FILE = ".cache/testlab/current-run"  # there once lab.sh has run
RESUME_FILE = ".cache/testlab/resume-at"  # there while a "lab.sh all" has a phase left to pass
KEPT = ["testlab-backups", "testlab-logs"]
# Made by the bootstrap, so there is nothing of yours in them to keep.
REBUILT = ["monorepo", "venvs", "testlab-seed"]


class NoAnswer(Exception):
    """Nothing is listening on the SSH port."""


class NotAllowed(Exception):
    """AAP01 answered, but does not accept this computer's key."""


def own_key(home: Path) -> tuple[Path, str]:
    """This computer's key for signing in to AAP01, made on first use.

    Returns the private key's file, which never leaves this computer, and the
    public key as one line of text.
    """
    private, public = home / "id_ed25519", home / "id_ed25519.pub"
    if not private.is_file():
        key = Ed25519PrivateKey.generate()
        private.touch(mode=0o600)
        private.write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()))
        text = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        public.write_text(f"{text.decode()} testlab-launcher@{socket.gethostname()}\n", encoding="utf-8")
    return private, public.read_text(encoding="utf-8").strip()


class Node:
    def __init__(self, settings: Settings, home: Path):
        self.settings = settings
        # What vCenter says of the VM, once it is found. A computer without
        # settings has nothing else to go by, and a VM built before the naming
        # settings changed keeps its old name.
        self.vm_name = self.vm_address = ""
        self.user = str(settings.get("lab_rhel_admin_user"))
        self.home = home
        self.key_file, self.public_key = own_key(home)
        self.known_hosts = home / "known_hosts"
        self.client: paramiko.SSHClient | None = None

    @property
    def name(self) -> str:
        # Looked up each time: the answer to the prefix question changes it.
        return self.vm_name or (self.settings.node()["hostname"] if self.settings.saved else "the control node")

    @property
    def address(self) -> str:
        """Empty if it is not known: a computer without settings never guesses one."""
        return self.vm_address or (self.settings.node()["ip_address"] if self.settings.saved else "")

    @property
    def local_address(self) -> str:
        """This computer's own address on the connection to it."""
        return self.client.get_transport().sock.getsockname()[0]

    # ── Connecting ──────────────────────────────────────────────────────────

    def answers(self) -> bool:
        if not self.address:
            return False
        try:
            socket.create_connection((self.address, 22), timeout=5).close()
            return True
        except OSError:
            return False

    def connect(self) -> None:
        self.close()
        if not self.address:
            raise NoAnswer
        client = paramiko.SSHClient()
        self.known_hosts.touch(mode=0o600)
        client.load_host_keys(str(self.known_hosts))
        # A new AAP01 is trusted on first contact; a changed key is refused.
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            client.connect(self.address, username=self.user, key_filename=str(self.key_file),
                           allow_agent=False, look_for_keys=False, timeout=10, banner_timeout=30)
        except paramiko.BadHostKeyException:
            raise console.Stop(
                f"The machine at {self.address} is not the {self.name} this computer last signed in to. If you "
                f"rebuilt it another way, delete {self.known_hosts} and run this again.") from None
        except paramiko.AuthenticationException:
            raise NotAllowed from None
        except (OSError, paramiko.SSHException):
            raise NoAnswer from None
        client.get_transport().set_keepalive(15)
        self.client = client

    def connect_or_explain(self) -> None:
        """Connect to an AAP01 that should be up. If it needs this computer's key, say how to add it."""
        while True:
            try:
                return self.connect()
            except NoAnswer:
                raise console.Stop(f"{self.name} does not answer on {self.address} port 22.") from None
            except NotAllowed:
                console.note(f"{self.name} does not know this computer yet. Sign in to it the way you normally do,")
                console.note("paste this line there, then come back:")
                print(f"\n{self.authorise_line()}\n")
                console.ask("Press Enter when that is done")

    def authorise_line(self) -> str:
        # Starts on a new line, in case the last one in the file has no line end.
        return f"printf '\\n%s\\n' '{self.public_key}' >> ~/.ssh/authorized_keys"

    def wait(self, minutes: int) -> None:
        """Wait for a new AAP01 to finish installing, showing that it is still waited for."""
        started = time.monotonic()
        while (waited := (time.monotonic() - started) / 60) < minutes:
            try:
                self.connect()
                print()
                return
            except (NoAnswer, NotAllowed):
                print(f"\r   waiting for {self.name}: {waited:.0f} of at most {minutes} minutes ", end="", flush=True)
                time.sleep(15)
        print()
        raise console.Stop(
            f"{self.name} did not answer within {minutes} minutes. Its screen in the vSphere Client shows how far "
            "the install got. Run the same command to wait again, or destroy to start over.")

    def forget_host_key(self) -> None:
        self.known_hosts.unlink(missing_ok=True)

    def close(self) -> None:
        if self.client:
            self.client.close()
            self.client = None

    # ── Running commands ────────────────────────────────────────────────────

    def run(self, command: str, send: bytes = b"", show: bool = False) -> tuple[int, str]:
        """Run a command in the admin user's home. Returns its exit code and output.

        show prints the output as it arrives, instead of returning it.
        """
        channel = self.client.get_transport().open_session()
        channel.set_combine_stderr(True)
        channel.exec_command(command)
        if send:
            channel.sendall(send)
        channel.shutdown_write()
        decoder, output = codecs.getincrementaldecoder("utf-8")("replace"), []
        while data := channel.recv(32768):
            text = decoder.decode(data)
            if show:
                sys.stdout.write(text)
                sys.stdout.flush()
            else:
                output.append(text)
        # -1: the connection went away before the command said how it ended.
        return channel.recv_exit_status(), "".join(output).strip()

    def need(self, command: str, what: str, send: bytes = b"") -> str:
        """Run a command that has to work."""
        code, output = self.run(command, send)
        if code != 0:
            raise console.Stop(f"Could not {what} on {self.name}: {output or f'exit code {code}'}")
        return output

    def write(self, path: str, data: bytes) -> None:
        """Write a private file. The content goes through the connection, never on a command line."""
        folder, target = shlex.quote(str(Path(path).parent.as_posix())), shlex.quote(path)
        self.need(f"umask 077 && mkdir -p {folder} && cat > {target}.partial && mv {target}.partial {target}",
                  f"write {path}", data)

    def saved_repositories(self) -> int:
        """How many team repositories the newest set saved on AAP01 holds."""
        _, found = self.run("find testlab-backups/gitlab -name '*.bundle'")
        return repositories_in(found.splitlines())

    # ── What only AAP01 has ─────────────────────────────────────────────────

    def not_kept(self) -> list[str]:
        """Anything in the admin user's home that save() leaves out and the bootstrap does not remake."""
        listed = self.need("ls -1", "list the home folder").splitlines()
        extra = [name for name in listed if name not in KEPT + REBUILT]
        _, changed = self.run("git -C monorepo status --porcelain; git -C monorepo log --oneline '@{u}..'")
        if changed:
            extra.append("your own changes in monorepo")
        code, _ = self.run(f"test -e {shlex.quote(str(Path(LOCAL_YML).with_name('vault.yml').as_posix()))}")
        if code == 0:
            extra.append("vault.yml")
        return extra

    def allow(self, keys: list[str]) -> list[str]:
        """Let these public keys sign in too. Returns the ones that could not before."""
        known = self.need("cat ~/.ssh/authorized_keys", "read its SSH keys")
        new = [key for key in keys if key.split()[1] not in known]
        if new:
            # Starts on a new line, in case the last one in the file has no line end.
            self.need("cat >> ~/.ssh/authorized_keys", "add SSH keys", ("\n" + "\n".join(new) + "\n").encode())
        return new

    def save(self, settings: bytes) -> tuple[Path, int]:
        """Copy what only AAP01 has to this computer, and prove the copy is whole.

        settings is the local.yml to keep in it: AAP01's own does not say which
        SSH keys it lets in. Returns the archive and how many team repositories are in it.
        """
        self.write("testlab-backups/local.yml", settings)
        remote = self.need(
            f"umask 077 && mkdir -p {' '.join(KEPT)} && f=$(mktemp) "
            f"&& tar -czf $f {' '.join(KEPT)} && echo $f", "pack the saved files").splitlines()[-1]
        expected = self.need(f"sha256sum {remote}", "check the packed files").split()[0]
        folder = self.home / "saved"
        folder.mkdir(mode=0o700, exist_ok=True)
        archive = folder / f"{self.name.lower()}-{datetime.now():%Y%m%d-%H%M%S}.tar.gz"
        partial = archive.with_suffix(".partial")
        partial.touch(mode=0o600)
        with self.client.open_sftp() as sftp:
            sftp.get(remote, str(partial))
        self.run(f"rm -f {remote}")
        if hashlib.sha256(partial.read_bytes()).hexdigest() != expected:
            raise console.Stop(f"The copy of {self.name}'s files arrived damaged. Nothing was deleted; run this again.")
        with tarfile.open(partial) as tar:  # reads it all, so a broken archive fails here
            names = tar.getnames()
        if "testlab-backups/local.yml" not in names:
            raise console.Stop(f"The copy of {self.name}'s files is incomplete. Nothing was deleted.")
        partial.rename(archive)
        return archive, repositories_in(names)

    def restore(self, archive: bytes) -> None:
        """Put saved files back, leaving anything AAP01 already has as it is."""
        self.need("tar -xzf - --skip-old-files", "restore the saved files", archive)


def saved_date(archive: str) -> str:
    """The date and time in a saved archive's name, or "" if it is something else.

    The part before it is the name AAP01 had, which may since have changed.
    """
    found = re.fullmatch(r".+-(\d{8}-\d{6})\.tar\.gz", archive)
    return found.group(1) if found else ""


def repositories_saved(archive: bytes) -> int:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return repositories_in(tar.getnames())


def settings_in(archive: bytes) -> str:
    """The settings file that save() put in an archive."""
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return tar.extractfile("testlab-backups/local.yml").read().decode("utf-8")


def repositories_in(names: list[str]) -> int:
    """How many team repositories the newest saved set in an archive holds."""
    bundles = [n for n in names if n.startswith("testlab-backups/gitlab/") and n.endswith(".bundle")]
    if not bundles:
        return 0
    newest = max(n.split("/")[2] for n in bundles)
    return sum(n.split("/")[2] == newest for n in bundles)
