"""Which registrations count as unused. The rest of the module only calls Red Hat."""

import sys
import types
from pathlib import Path

ROLE = Path(__file__).resolve().parents[1]

# The module imports two Ansible helpers and the shared client. This test needs none of them.
for name, contents in {"ansible": [], "ansible.module_utils": [], "ansible.module_utils.basic": ["AnsibleModule"],
                       "ansible.module_utils.lab_redhat_api": ["RedHat", "RedHatError"]}.items():
    stub = sys.modules.setdefault(name, types.ModuleType(name))
    for content in contents:
        if not hasattr(stub, content):
            setattr(stub, content, Exception)
sys.path.insert(0, str(ROLE / "library"))

from lab_redhat_systems import split  # noqa: E402

SYSTEMS = [
    {"name": "itafile01.lab.test", "uuid": "NEW"},   # the current server
    {"name": "itafile01.lab.test", "uuid": "old"},   # an earlier build of it
    {"name": "FILE01.lab.test", "uuid": "older"},    # from before the servers were renamed
    {"name": "file01.other-lab.test", "uuid": "x1"},
    {"name": "notlab.test", "uuid": "x2"},
    {"name": "file01", "uuid": "x3"},
    {"name": None, "uuid": "x4"},
    {"name": "itafile01.lab.test"},                  # no ID: cannot be told apart
]


def ids(names=(), domain="", keep_ids=(), keep_names=()):
    return tuple([entry["id"] for entry in part] for part in split(SYSTEMS, names, domain, keep_ids, keep_names))


def test_the_current_server_is_kept_among_others_of_its_name():
    assert ids(names=["ITAFILE01.lab.test"], keep_ids=["new"]) == (["old"], ["new"])


def test_a_domain_covers_old_names_but_not_other_domains():
    assert ids(domain="lab.test", keep_ids=["new"]) == (["old", "older"], ["new"])


def test_everything_is_kept_under_a_name_whose_server_did_not_answer():
    assert ids(domain="lab.test", keep_names=["itafile01.lab.test"]) == (["older"], ["new", "old"])


def test_nothing_matches_without_a_name_or_domain():
    assert ids() == ([], [])
