"""The lab's settings, as the computer that builds the lab sees them.

There is one settings file, local.yml, the same one Ansible reads. This keeps
your copy of it outside the repository, in ~/.testlab, and asks for whatever is
missing. The questions are not written here: they are the settings and comments
in local.yml.example, so a setting added there is asked for here too.
"""

import csv
import ipaddress
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

import console

TESTLAB_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = TESTLAB_DIR.parent.parent
GROUP_VARS = REPO_DIR / "automation/ansible/inventory/testlab/group_vars/all"
SERVERS_CSV = TESTLAB_DIR / "data/resource-servers.csv"

# The playbooks' own naming rules, so both always give a server the same name.
sys.path.insert(0, str(REPO_DIR / "automation/ansible/playbooks/testlab/filter_plugins"))
import lab_naming  # noqa: E402

COMPANY_PREFIX = "lab_naming_prefix"
RANGE_SIZE = lab_naming.RANGE_SIZE
UNSET_ID = "00000000-0000-0000-0000-000000000000"
SECRET_ID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
# Values in the committed files that stand for "yours goes here".
PLACEHOLDER = re.compile(r"\bexample\b|^1234567$|192\.0\.2\.|198\.51\.100\.")


@dataclass(frozen=True, eq=False)
class Question:
    """One setting in local.yml.example."""

    name: str
    comment: str
    example: object

    @property
    def is_secret_id(self) -> bool:
        return self.name.startswith("lab_bws_") and self.name.endswith("_id")

    @property
    def optional(self) -> bool:
        return self.comment.startswith("Optional") or self.example in ("", [])

    @property
    def secret_name(self) -> str:
        """The secret's name in Bitwarden, from "(Bitwarden: name)" in the comment."""
        found = re.search(r"\(Bitwarden: ([^)]+)\)", self.comment)
        return found.group(1) if found else ""


def read_questions(example: Path) -> list[Question]:
    """Every setting in local.yml.example, with the comment above it."""
    questions, comment = [], []
    for line in example.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            comment.append(line[2:].strip())
        elif found := re.match(r"(lab_\w+):", line):
            value = yaml.safe_load(line)[found.group(1)]
            questions.append(Question(found.group(1), " ".join(comment), value))
            comment = []
        else:
            comment = []
    return questions


def to_yaml(value: object) -> str:
    """A value as it is written in local.yml.

    lab.sh and bootstrap-aap01.sh read single lines of this file themselves, so
    text is either bare or in double quotes, and a list stays on one line.
    """
    if isinstance(value, str):
        bare = re.fullmatch(r"[\w./@:-]+", value) and yaml.safe_load(value) == value
        return value if bare else json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(to_yaml(item) for item in value) + "]"
    return json.dumps(value)


def answer_fault(name: str, value: object) -> str:
    """What is wrong with a typed answer, or "". For answers with a form that can be checked."""
    def each(works: Callable, items: list) -> str:
        for item in items:
            try:
                works(item)
            except ValueError:
                return item
        return ""

    if name == "lab_upstream_dns" and (wrong := each(ipaddress.ip_address, value)):
        return f"{wrong} is not an IP address."
    if name == "lab_admin_cidrs" and (wrong := each(ipaddress.ip_network, value)):
        return f"{wrong} is not a network, such as 192.168.2.0/24."
    if re.fullmatch(r"lab_(resource|servers)_network", name):
        if each(ipaddress.IPv4Network, [value]) or ipaddress.ip_network(str(value)).prefixlen not in (8, 16, 24):
            return "Give the whole network as a /24, /16 or /8, such as 192.168.8.0/24."
    if re.fullmatch(r"lab_(resource|servers)_(gateway|range_start)", name) and each(ipaddress.IPv4Address, [value]):
        return f"{value} is not an IP address."
    if name == "lab_domain" and not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,14}(\.[a-z0-9][a-z0-9-]*)+", str(value)):
        return "Use small letters and at least two parts, the first of 15 characters at most, such as testlab.private."
    if name == "lab_rhsm_org_id" and not str(value).isdecimal():
        return "The organisation ID is a number."
    if name == "lab_seed_root" and not str(value).startswith("/"):
        return "Start it with a /."
    if name == "lab_vcenter_username" and "@" not in str(value):
        return "It needs its domain too, as user@sso-domain."
    if name in ("lab_vcenter_server", "lab_seed_host") and not re.fullmatch(r"[\w.-]+(:\d+)?", str(value)):
        return "Only the name or address, without https:// or a path."
    if name == "lab_control_node_ssh_public_keys" and any(
            not re.fullmatch(r"(ssh|ecdsa|sk)-\S+ [A-Za-z0-9+/=]+( .*)?", key) for key in value):
        return "A public key is one line that starts with its type, such as ssh-ed25519."
    return ""


class Settings:
    """local.yml on top of the committed defaults in lab.yml."""

    def __init__(self, home: Path):
        self.path = home / "local.yml"
        self.defaults = yaml.safe_load((GROUP_VARS / "lab.yml").read_text(encoding="utf-8"))
        self.defaults |= {"lab_bws_base_url": "https://vault.bitwarden.com"}
        self.local: dict = {}
        self.reload()

    @property
    def saved(self) -> bool:
        return self.path.is_file()

    def reload(self) -> None:
        if self.saved:
            self.local = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}

    def get(self, name: str) -> object:
        """A setting's value, following "{{ other_setting }}" references."""
        value = self.local.get(name, self.defaults.get(name))
        if isinstance(value, str):
            value = re.sub(r"\{\{ (lab_\w+) \}\}", lambda m: str(self.get(m.group(1))), value)
            if "{{" in value:
                raise console.Stop(f"{name} is worked out by Ansible. Set a plain value in {self.path}.")
        return value

    def set(self, name: str, value: object, comment: str = "") -> None:
        """Save a setting: replace its line, or add it at the end.

        Until there is a file, it is only remembered: see save_first.
        """
        if not self.saved:
            self.local[name] = value
            return
        line = f"{name}: {to_yaml(value)}"
        text = self.path.read_text(encoding="utf-8")
        if re.search(rf"^{name}:", text, re.MULTILINE):
            text = re.sub(rf"^{name}:.*$", lambda _: line, text, flags=re.MULTILINE)
        else:
            text += f"\n# {comment or name}\n{line}\n"
        self.replace_file(text)

    def replace_file(self, text: str) -> None:
        # Written next to the file and moved over it, so it is never half written.
        partial = self.path.with_suffix(".partial")
        partial.write_text(text, encoding="utf-8", newline="\n")
        partial.chmod(0o600)
        os.replace(partial, self.path)
        self.reload()

    # ── Asking ──────────────────────────────────────────────────────────────

    @staticmethod
    def questions() -> list[Question]:
        return read_questions(GROUP_VARS / "local.yml.example")

    def missing(self) -> list[Question]:
        """Settings that still need an answer."""
        return [q for q in self.questions() if q.name not in self.local or not self.usable(q, self.local[q.name])]

    @staticmethod
    def usable(question: Question, value: object) -> bool:
        if question.optional:
            return True
        return value not in ("", None, [], UNSET_ID) and not PLACEHOLDER.search(str(value))

    def save_first(self) -> None:
        """Write the first settings file, once every question is answered.

        Not before: a first run that is cut short leaves nothing, so the next
        one does not take half the answers for the whole of them.
        """
        answers, comments = self.local, {q.name: q.comment for q in self.questions()}
        self.replace_file(
            "---\n# Your lab's settings, as in local.yml.example. No passwords: those stay in Bitwarden.\n")
        for name, value in answers.items():
            self.set(name, value, comments.get(name, ""))

    def ask_missing(self, offers: Callable = lambda name: None) -> None:
        """Ask for everything missing except secret IDs, which Bitwarden answers.

        offers says what vCenter has for a setting (choices.py), so those are
        picked from a list, and a saved name that vCenter no longer has is too.
        """
        for question in self.questions():
            if not question.is_secret_id:
                self.ask_if_needed(question.name, offers(question.name))

    def ask_if_needed(self, name: str, offer: object = None) -> bool:
        """Settle one setting, asking only if it has to. Returns whether it asked."""
        question = next(q for q in self.questions() if q.name == name)
        value = self.get(name)
        known = name in self.local and self.usable(question, value)
        listed = not offer or not offer.values or value in offer.values
        if known and listed:
            return False
        # In a used file, a setting it lacks keeps its default. Not the prefix:
        # it names every server, so it is worth a question.
        if self.saved and name not in self.local and name != COMPANY_PREFIX and self.usable(question, value) and listed \
                and not self.fault(name, value):
            self.set(name, value, question.comment)
            return False
        if offer and offer.none_fits and not offer.values:
            self.set(name, value, question.comment)  # nothing to pick from yet: the checks say what to do
            return False
        if offer and offer.values:
            return self.pick_one(question, offer, value, missing=known)
        if offer and offer.suggested is not None and not known:
            value = offer.suggested
        default = value if self.usable(question, value) and not self.fault(name, value) else None
        self.set(name, self.ask_one(question, default, offer.fault if offer else lambda _: ""), question.comment)
        return True

    def pick_one(self, question: Question, offer: object, value: object, missing: bool) -> bool:
        """Let the person pick from a list, or take the only thing on it. Returns whether it asked."""
        if missing:
            console.note(f"There is no {value} any more ({question.name}).")
        if len(offer.values) == 1 and offer.take_only:
            self.set(question.name, offer.values[0], question.comment)
            console.ok(f"{question.comment.rstrip('.')}: {offer.labels[0]}, the only one there is")
            return False
        print()
        console.note(question.comment)
        suggested = offer.suggested if offer.suggested in offer.values else value
        default = offer.values.index(suggested) if suggested in offer.values else None
        picked = console.choose([*offer.labels, *([offer.none_fits] if offer.none_fits else [])], default)
        # The last choice, that none fits, keeps the name: the checks then say what is missing.
        self.set(question.name, offer.values[picked] if picked < len(offer.values) else value, question.comment)
        return True

    def ask_one(self, question: Question, default: object, also: Callable = lambda _: "") -> object:
        """Ask until the answer is usable. Enter takes the default, if there is one."""
        print()
        console.note(question.comment)
        hint = f"for example {to_yaml(question.example)}" if default is None else f"Enter for {to_yaml(default)}"
        while True:
            answer = console.ask(f"{question.name} ({hint})")
            value: object = answer or default
            if answer and isinstance(question.example, list):
                value = [item.strip() for item in answer.strip("[]").split(",") if item.strip()]
            if value is None or (answer and not self.usable(question, value)):
                console.note("That one needs a value of your own.")
            elif question.name == COMPANY_PREFIX and (fault := self.prefix_fault(str(value))):
                console.note(fault)
            elif fault := self.fault(question.name, value) or also(value):
                console.note(fault)
            else:
                return value

    def fault(self, name: str, value: object) -> str:
        """What is wrong with an answer, or "", on its own or next to the answers before it."""
        if fault := answer_fault(name, value):
            return fault
        kind = re.fullmatch(r"lab_(resource|servers)_(network|gateway|range_start)", name)
        if not kind:
            return ""
        if kind[2] == "network":
            other = ipaddress.ip_network(str(self.get("lab_resource_network")), strict=False)
            overlaps = kind[1] == "servers" and other.overlaps(ipaddress.ip_network(str(value)))
            return f"It overlaps the shared servers' network, {other}." if overlaps else ""
        network = ipaddress.ip_network(str(self.get(f"lab_{kind[1]}_network")), strict=False)
        first = ipaddress.ip_address(str(value))
        last = first + (RANGE_SIZE - 1 if kind[2] == "range_start" else 0)
        if first <= network.network_address or last >= network.broadcast_address:
            return f"{first} to {last} is not inside {network}." if last > first else f"{first} is not in {network}."
        if last > first and first <= ipaddress.ip_address(str(self.get(f"lab_{kind[1]}_gateway"))) <= last:
            return f"The gateway is one of the {RANGE_SIZE} addresses from {first}."
        return ""

    def prefix_fault(self, prefix: str) -> str:
        """What is wrong with a company prefix, or "". Shows the names it gives if nothing is."""
        if not re.fullmatch(r"[A-Za-z0-9]+", prefix):
            return "Use only letters and digits."
        try:
            servers = self.servers(**{COMPANY_PREFIX: prefix})
        except console.Stop as stop:
            return str(stop)
        console.note("The servers will be called " + ", ".join(server["hostname"] for server in servers) + ".")
        return ""

    # ── The control node ────────────────────────────────────────────────────

    def servers(self, **changes: object) -> list[dict]:
        """The rows of resource-servers.csv, each with its hostname and address. changes tries out other settings."""
        naming = {name: self.get(name) for name in {**self.defaults, **self.local}
                  if name.startswith(lab_naming.PREFIX) and name != "lab_naming_keys"}
        with SERVERS_CSV.open(encoding="utf-8", newline="") as rows:
            try:
                return lab_naming.server_names(list(csv.DictReader(rows)), naming | changes,
                                               self.get("lab_resource_range_start"))
            except lab_naming.NamingError as error:
                raise console.Stop(str(error)) from None

    def size(self) -> dict[str, int]:
        """What all the servers add up to: virtual CPUs, and GB of memory and disk. The disks are thin."""
        total = {"cpu": 0, "memory": 0, "disk": 0}
        with SERVERS_CSV.open(encoding="utf-8", newline="") as rows:
            for row in csv.DictReader(rows):
                if row["role"] == "aap":
                    kind, data = "lab_control_node", self.get("lab_aap_data_disk_gb")
                    disk = self.get("lab_control_node_disk_gb")
                else:
                    kind = f"lab_{'windows' if lab_naming.server_type(row['os']) == 'windows' else 'rhel'}"
                    data, disk = row["data_disk_gb"] or self.get(f"{kind}_data_disk_gb"), self.get(f"{kind}_os_disk_gb")
                total["cpu"] += int(row["cpu"] or self.get(f"{kind}_cpu"))
                total["memory"] += int(row["memory_mb"] or self.get(f"{kind}_memory_mb")) // 1024
                total["disk"] += int(disk) + int(data)
        return total

    def node(self) -> dict:
        """The control node's row in resource-servers.csv, plus its full name."""
        row = next(server for server in self.servers() if server["role"] == "aap")
        return row | {"fqdn": f"{row['hostname'].lower()}.{self.get('lab_domain')}"}
