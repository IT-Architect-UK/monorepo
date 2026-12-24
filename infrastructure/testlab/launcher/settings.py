"""The lab's settings, as the computer that builds the lab sees them.

There is one settings file, local.yml, the same one Ansible reads. This keeps
your copy of it outside the repository, in ~/.testlab, and asks for whatever is
missing. The questions are not written here: they are the settings and comments
in local.yml.example, so a setting added there is asked for here too.
"""

import csv
import json
import os
import re
import sys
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
        """Save a setting: replace its line, or add it at the end."""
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

    def missing(self) -> list[Question]:
        """Settings that still need an answer.

        A new file is asked about in full. In a file that has been used, a
        setting it lacks keeps its default, unless the default is a placeholder.
        """
        questions = read_questions(GROUP_VARS / "local.yml.example")
        return [q for q in questions if q.name not in self.local or not self.usable(q, self.local[q.name])]

    @staticmethod
    def usable(question: Question, value: object) -> bool:
        if question.optional:
            return True
        return value not in ("", None, [], UNSET_ID) and not PLACEHOLDER.search(str(value))

    def ask_missing(self, building: bool = True) -> None:
        """Ask for everything missing except secret IDs, which Bitwarden answers.

        The company prefix is only asked for when there is something to name.
        """
        first_time = not self.saved
        questions = [q for q in self.missing() if not q.is_secret_id and (building or q.name != COMPANY_PREFIX)]
        if first_time:
            console.note(f"Your answers are saved in {self.path}. None of them is a password.")
        for question in questions:
            default = self.get(question.name)
            has_default = self.usable(question, default)
            # The prefix has a default, but it names every server, so a file from
            # an earlier lab without one is worth a question.
            if first_time or not has_default or question.name in self.local or question.name == COMPANY_PREFIX:
                default = self.ask_one(question, default if has_default else None)
            # Later questions may use this answer as their default.
            self.local[question.name] = default
        # Saved together, so a first run that is cut short asks everything again.
        answers = {q: self.local[q.name] for q in questions}
        if first_time:
            self.replace_file(
                "---\n# Your lab's settings, as in local.yml.example. No passwords: those stay in Bitwarden.\n")
        for question, answer in answers.items():
            self.set(question.name, answer, question.comment)

    def ask_one(self, question: Question, default: object) -> object:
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
            else:
                return value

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
        """The rows of resource-servers.csv, each with its hostname. changes tries out other settings."""
        naming = {name: self.get(name) for name in {**self.defaults, **self.local}
                  if name.startswith(lab_naming.PREFIX) and name != "lab_naming_keys"}
        with SERVERS_CSV.open(encoding="utf-8", newline="") as rows:
            try:
                return lab_naming.server_names(list(csv.DictReader(rows)), naming | changes)
            except lab_naming.NamingError as error:
                raise console.Stop(str(error)) from None

    def node(self) -> dict:
        """The control node's row in resource-servers.csv, plus its full name."""
        row = next(server for server in self.servers() if server["role"] == "aap")
        return row | {"fqdn": f"{row['hostname'].lower()}.{self.get('lab_domain')}"}
