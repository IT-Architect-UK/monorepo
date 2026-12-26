#!/usr/bin/python
"""Ansible module: a Red Hat subscription manifest for Ansible Automation Platform."""

from __future__ import annotations

DOCUMENTATION = r"""
module: lab_redhat_manifest
short_description: Make sure there is a manifest that Ansible Automation Platform accepts
description:
  - Does nothing when dest holds a manifest with an active subscription for it, so then no token is needed.
  - Otherwise finds or makes a manifest called name in the Red Hat account, adds a subscription that includes
    Ansible Automation Platform, and downloads it. Nothing in the account is ever deleted or taken away.
options:
  dest: {description: Where the manifest (a .zip file) goes., type: path, required: true}
  name: {description: Name of the manifest in the Red Hat account., type: str, required: true}
  subscription: {description: Exact name of the subscription to use. Empty picks one., type: str, default: ""}
  nodes: {description: How many managed machines to ask for., type: int, default: 16}
  spare_days: {description: Get a new manifest when the subscription ends within this many days., type: int, default: 14}
  offline_token: {description: Red Hat API token. May be empty if the manifest is good., type: str}
"""

RETURN = r"""
subscription: {description: Name of the subscription in the manifest., type: str, returned: always}
ends: {description: The day it ends., type: str, returned: always}
nodes: {description: How many managed machines it covers., type: int, returned: always}
"""

import json
import os
import re
import time

from ansible.module_utils.basic import AnsibleModule

try:
    from ansible.module_utils.lab_redhat_api import RedHat, RedHatError, read_manifest
except ImportError:  # running under pytest, outside Ansible
    from lab_redhat_api import RedHat, RedHatError, read_manifest

EXPORT_TRIES, EXPORT_SECONDS = 60, 5


def find_or_make(api, name):
    """The ID of the manifest with this name in the account."""
    for one in api.list("/allocations", page=100):
        if one["name"] == name:
            return one["uuid"]
    versions = [one["value"] for one in api.call("GET", "/allocations/versions")]
    newest = max(versions, key=lambda value: [int(part) for part in re.findall(r"\d+", value)])
    return api.call("POST", "/allocations", name=name, version=newest)["uuid"]


def candidates(pools, wanted):
    """The subscriptions to try, the most likely first."""
    if wanted:
        return [pool for pool in pools if pool["subscriptionName"] == wanted]
    likely = ("ansible automation platform", "developer subscription", "ansible")
    ranked = [(next((rank for rank, words in enumerate(likely) if words in pool["subscriptionName"].lower()), None), pool)
              for pool in pools]
    return [pool for rank, pool in sorted((one for one in ranked if one[0] is not None), key=lambda one: one[0])]


def attach(api, manifest, pool, nodes):
    """Add a subscription. Some are only handed out one at a time."""
    free = pool.get("entitlementsAvailable", -1)
    amount = nodes if free < 0 else min(nodes, free)
    if amount < 1:
        raise RedHatError("none are left", 409)
    try:
        api.call("POST", f"/allocations/{manifest}/entitlements", pool=pool["id"], quantity=amount)
    except RedHatError as error:
        if amount == 1 or not 400 <= error.status < 500:
            raise
        api.call("POST", f"/allocations/{manifest}/entitlements", pool=pool["id"], quantity=1)


def export(api, manifest):
    """Have Red Hat pack the manifest, and return it."""
    job = api.call("GET", f"/allocations/{manifest}/export")["exportJobID"]
    for _ in range(EXPORT_TRIES):
        status, _, text = api.request("GET", f"/allocations/{manifest}/exportJob/{job}")
        if status == 200:
            return api.request("GET", json.loads(text)["body"]["href"])[2]
        time.sleep(EXPORT_SECONDS)
    raise RedHatError("Red Hat did not finish packing the manifest")


def fetch(api, name, subscription, nodes, spare_days):
    """The bytes of a good manifest, and the subscription in it."""
    manifest, tried = find_or_make(api, name), []
    # The one from an earlier run may still be good.
    current = api.call("GET", f"/allocations/{manifest}", include="entitlements") or {}
    if (current.get("entitlementsAttached") or {}).get("value"):
        data = export(api, manifest)
        try:
            return data, read_manifest(data, spare_days)
        except ValueError as reason:
            tried.append(str(reason))
    pools = api.list(f"/allocations/{manifest}/pools")
    for pool in candidates(pools, subscription):
        try:
            attach(api, manifest, pool, nodes)
        except RedHatError as error:
            if not 400 <= error.status < 500:
                raise
            tried.append(f"{pool['subscriptionName']} could not be added ({error})")
            continue
        data = export(api, manifest)
        try:
            return data, read_manifest(data, spare_days)
        except ValueError as reason:
            tried.append(str(reason))
    names = sorted({pool["subscriptionName"] for pool in pools})
    raise RedHatError("no subscription in the Red Hat account can be used. "
                      + (f"Tried: {'; '.join(tried)}. " if tried else "")
                      + f"The account has: {', '.join(names) or 'none'}", 404)


def main():
    module = AnsibleModule(
        argument_spec={
            "dest": {"type": "path", "required": True},
            "name": {"type": "str", "required": True},
            "subscription": {"type": "str", "default": ""},
            "nodes": {"type": "int", "default": 16},
            "spare_days": {"type": "int", "default": 14},
            "offline_token": {"type": "str", "no_log": True},
        },
        supports_check_mode=True,
    )
    want = module.params
    fault = "there is none"
    if os.path.isfile(want["dest"]):
        with open(want["dest"], "rb") as file:
            data = file.read()
        # Without a token there is nothing better to be had while it still works.
        try:
            found = read_manifest(data, want["spare_days"] if want["offline_token"] else 0)
            module.exit_json(changed=False, subscription=found["name"], ends=found["ends"], nodes=found["nodes"])
        except ValueError as reason:
            fault = str(reason)
    if module.check_mode:
        module.exit_json(changed=True, subscription="", ends="", nodes=0)
    try:
        api = RedHat(want["offline_token"])
        data, found = fetch(api, want["name"], want["subscription"], want["nodes"], want["spare_days"])
    except RedHatError as error:
        module.fail_json(msg=f"A new subscription manifest is needed ({fault}), but {error}.",
                         retry=not 400 <= error.status < 500 and bool(want["offline_token"]))
    partial = f"{want['dest']}.partial"
    with open(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
        file.write(data)
    os.replace(partial, want["dest"])
    module.exit_json(changed=True, subscription=found["name"], ends=found["ends"], nodes=found["nodes"])


if __name__ == "__main__":
    main()
