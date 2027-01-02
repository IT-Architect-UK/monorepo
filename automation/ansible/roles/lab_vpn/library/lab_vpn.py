#!/usr/bin/python
"""lab_vpn - a WireGuard VPN on OPNsense. The logic is in module_utils/lab_vpn_core.py."""

from __future__ import annotations

DOCUMENTATION = r"""
module: lab_vpn
short_description: Set up or remove a WireGuard VPN on OPNsense
description:
  - Checks the firewall, saves its configuration, then adds or changes only the objects of this VPN.
  - If a change fails, every change of the run is undone.
options:
  url: {description: Base URL of the firewall., type: str, required: true}
  key: {description: API key., type: str, required: true}
  secret: {description: API secret., type: str, required: true}
  validate_certs: {description: Check the firewall's certificate., type: bool, default: true}
  timeout: {description: Seconds to wait for each API call., type: int, default: 30}
  backup_dir: {description: Folder the firewall's configuration is saved in., type: path, required: true}
  state: {description: Set the VPN up or remove it all., type: str, choices: [present, absent], default: present}
  network: {description: The VPN's own network. The firewall takes its first address., type: str, required: true}
  port: {description: UDP port the VPN listens on., type: int, default: 51820}
  mtu: {description: Largest packet in the tunnel., type: int, default: 1280}
  reach: {description: Networks that devices on the VPN may reach., type: list, elements: str, default: []}
  public_address: {description: Address to connect to. Empty to choose one., type: str, default: ""}
  device: {description: Device to add, or to give a new key., type: str, default: ""}
  public_key: {description: That device's public key., type: str, default: ""}
  remove_device: {description: Device to shut out., type: str, default: ""}
"""

import json
import os
import time

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.urls import fetch_url
from ansible.module_utils import lab_vpn_core as core

SECONDS_TO_START = 30


def caller(module):
    """The function lab_vpn_core makes its API calls with."""
    given = module.params
    module.params.update(url_username=given["key"], url_password=given["secret"], force_basic_auth=True)

    def call(method, path, body=None):
        answer, info = fetch_url(
            module, "%s/api/%s" % (given["url"].rstrip("/"), path), method=method, timeout=given["timeout"],
            data=json.dumps(body) if method == "POST" else None,
            headers={"Content-Type": "application/json"} if method == "POST" else None)
        if info["status"] == -1:
            raise core.VpnError("Cannot reach %s (%s)" % (given["url"], info["msg"]))
        text = answer.read() if answer else b""
        if path.startswith("core/backup/download/"):
            return info["status"], text
        try:
            return info["status"], json.loads(text or b"{}")
        except ValueError:
            return info["status"], {}

    return call


def save_configuration(call, folder):
    """Save config.xml, readable by this user only. Returns its path and what it says."""
    status, text = call("GET", "core/backup/download/this")
    if status != 200 or not text:
        raise core.VpnError("The firewall's configuration could not be saved first (HTTP %s)" % status)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = os.path.join(folder, time.strftime("opnsense-config-%Y%m%d-%H%M%S.xml"))
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
        file.write(text)
    return path, core.Configuration(text)


def run(module):
    given = module.params
    call = caller(module)
    core.check_access(call)
    backup, configuration = save_configuration(call, given["backup_dir"])
    firewall = core.Firewall(call, preview=module.check_mode)
    result = {"backup": backup}

    if given["state"] == "absent":
        core.remove_all(firewall)
    elif given["remove_device"]:
        core.remove_device(firewall, given["remove_device"])
    else:
        result["connection"] = core.set_up(firewall, configuration, given)
        if not module.check_mode:
            # The firewall starts it in the background.
            give_up = time.monotonic() + SECONDS_TO_START
            while not core.is_running(firewall, given["device"]):
                if time.monotonic() > give_up:
                    raise core.undone(firewall, "WireGuard did not start on the firewall")
                time.sleep(2)
    return dict(result, changed=bool(firewall.changes), changes=firewall.changes)


def main():
    text = {"type": "str", "default": ""}
    module = AnsibleModule(supports_check_mode=True, argument_spec={
        "url": {"type": "str", "required": True},
        "key": {"type": "str", "required": True, "no_log": True},
        "secret": {"type": "str", "required": True, "no_log": True},
        "validate_certs": {"type": "bool", "default": True},
        "timeout": {"type": "int", "default": 30},
        "backup_dir": {"type": "path", "required": True},
        "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
        "network": {"type": "str", "required": True},
        "port": {"type": "int", "default": 51820},
        "mtu": {"type": "int", "default": 1280},
        "reach": {"type": "list", "elements": "str", "default": []},
        "public_address": text, "device": text, "remove_device": text,
        "public_key": dict(text, no_log=False),
    })
    try:
        module.exit_json(**run(module))
    except core.VpnError as error:
        module.fail_json(msg="%s." % str(error).rstrip("."))


if __name__ == "__main__":
    main()
