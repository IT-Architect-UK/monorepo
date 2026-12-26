#!/usr/bin/python
"""Remove Red Hat registrations of servers that no longer exist."""

from __future__ import annotations

DOCUMENTATION = r"""
module: lab_redhat_systems
short_description: Remove Red Hat registrations of servers that no longer exist
description:
  - A server that is deleted without unregistering stays in the Red Hat account,
    and a rebuilt one registers as a new system under the same name. So a name
    never says which registration is in use; only its ID does.
  - Removes the registrations whose name is in O(names), or is in O(domain),
    except those protected by O(keep_ids) and O(keep_names).
  - Never looks at any other system in the account. Check mode only reports.
options:
  offline_token:
    description: Red Hat API token of the account.
    type: str
    required: true
  names:
    description: Full names to look for, in any case.
    type: list
    elements: str
    default: []
  domain:
    description: Look for every name in this DNS domain as well.
    type: str
    default: ""
  keep_ids:
    description: Registration IDs that are in use.
    type: list
    elements: str
    default: []
  keep_names:
    description: Full names to leave alone, because which registration is in use is not known.
    type: list
    elements: str
    default: []
"""

RETURN = r"""
removed:
  description: The registrations removed, or that would be in check mode (name, id, last_seen).
  type: list
  returned: always
kept:
  description: The matching registrations left alone.
  type: list
  returned: always
"""

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.lab_redhat_api import RedHat, RedHatError


def split(systems, names, domain, keep_ids, keep_names):
    """The registrations that are unused, and the matching ones to keep."""
    names, keep_ids, keep_names = ({text.strip().lower() for text in texts} for texts in (names, keep_ids, keep_names))
    unused, kept = [], []
    for system in systems:
        name, uuid = (system.get("name") or "").lower(), (system.get("uuid") or "").lower()
        if not uuid or not (name in names or (domain and name.endswith("." + domain.lower()))):
            continue
        entry = {"name": name, "id": uuid, "last_seen": system.get("lastCheckin") or "unknown"}
        (kept if uuid in keep_ids or name in keep_names else unused).append(entry)
    return unused, kept


def main():
    texts = {"type": "list", "elements": "str", "default": []}
    module = AnsibleModule(
        argument_spec={
            "offline_token": {"type": "str", "required": True, "no_log": True},
            "names": texts, "keep_ids": texts, "keep_names": texts,
            "domain": {"type": "str", "default": ""},
        },
        required_one_of=[("names", "domain")],
        supports_check_mode=True)
    wanted = {name: module.params[name] for name in ("names", "domain", "keep_ids", "keep_names")}
    removed, kept = [], []
    try:
        red_hat = RedHat(module.params["offline_token"])
        unused, kept = split(red_hat.list("/systems"), **wanted)
        for entry in unused:
            if not module.check_mode:
                try:
                    red_hat.call("DELETE", f"/systems/{entry['id']}")
                except RedHatError as error:
                    if error.status not in (404, 410):  # already gone is what we want
                        raise
            removed.append(entry)
    except RedHatError as error:
        module.fail_json(msg=str(error), changed=bool(removed), removed=removed, kept=kept)
    module.exit_json(changed=bool(removed), removed=removed, kept=kept)


if __name__ == "__main__":
    main()
