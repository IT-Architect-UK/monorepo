"""A role's defaults exist only inside that role.

Ansible looks a variable up when a task runs, so a role or playbook that reads
another role's default passes every syntax check and lint, then stops a run
half-way with "is undefined". A setting that more than one role needs belongs
in the inventory (lab.yml).
"""

import re
from pathlib import Path

ANSIBLE = Path(__file__).resolve().parents[3]
PLAYBOOKS = ANSIBLE / "playbooks" / "testlab"
INVENTORY = ANSIBLE / "inventory" / "testlab" / "group_vars" / "all"

NAME = re.compile(r"\blab_[a-z0-9_]+")
TOP_LEVEL_KEY = re.compile(r"^(lab_\w+):", re.MULTILINE)
# vars:, set_fact: and register: give a name a value of its own.
ANY_KEY = re.compile(r"^\s*(?:- )?(lab_\w+):|register:\s*(lab_\w+)", re.MULTILINE)
COMMENT = re.compile(r"(^|\s)#.*$", re.MULTILINE)


def text_of(*folders):
    """The YAML files and templates in these folders, without comments."""
    files = (f for folder in folders for f in sorted(folder.rglob("*")) if f.suffix in {".yml", ".j2"})
    return "\n".join(COMMENT.sub("", f.read_text(encoding="utf-8")) for f in files)


def keys(pattern, text):
    return {name for match in pattern.findall(text) for name in ([match] if isinstance(match, str) else match) if name}


def test_no_one_reads_another_roles_defaults():
    roles = {d.name: d for d in (ANSIBLE / "roles").iterdir() if d.name.startswith("lab_")}
    defaults = {name: keys(TOP_LEVEL_KEY, text_of(d / "defaults")) for name, d in roles.items() if (d / "defaults").is_dir()}
    inventory = keys(TOP_LEVEL_KEY, text_of(INVENTORY))
    assert defaults and inventory

    readers = {name: text_of(d) for name, d in roles.items()} | {"the playbooks": text_of(PLAYBOOKS)}
    wrong = [
        f"{reader} reads {name}, a default of {owner}"
        for reader, text in readers.items()
        for owner, names in defaults.items()
        if owner != reader
        for name in sorted((names & set(NAME.findall(text))) - keys(ANY_KEY, text) - inventory)
    ]
    assert not wrong, "Move these to lab.yml: " + "; ".join(wrong)
