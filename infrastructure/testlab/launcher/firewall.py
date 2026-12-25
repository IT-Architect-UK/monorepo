"""Asks OPNsense, without changing anything, whether the lab will be able to use it.

The same questions as roles/lab_firewall/tasks/check.yml, asked before anything
is built instead of an hour later.
"""

import base64
import json
import ssl
import urllib.error
import urllib.request

# What the lab calls, and the privilege its API user needs for each.
CALLS = {
    "firewall/alias/searchItem?current=1&rowCount=1": "Firewall: Alias: Edit",
    "firewall/category/searchItem?current=1&rowCount=1": "Firewall: Categories",
    "firewall/filter/searchRule?current=1&rowCount=1": "Firewall: Rules [new]",
    "core/backup/backups/this": "Diagnostics: Configuration History",
    "firewall/filter/getRule": "Firewall: Rules [new]",
}
# Rule settings the lab writes that older OPNsense versions do not have.
RULE_FIELDS = {"interface", "direction", "quick", "sequence", "source_net", "destination_net", "destination_port",
               "categories", "log"}


class NotAsked(Exception):
    """This computer cannot tell, which says nothing about the firewall."""


def faults(url: str, key: str, secret: str, verify: bool) -> list[str]:
    """What would stop the lab from using this firewall. Empty if nothing would."""
    context = ssl.create_default_context() if verify else ssl._create_unverified_context()
    sign_in = base64.b64encode(f"{key}:{secret}".encode()).decode()
    missing, reply = [], {}
    for path, privilege in CALLS.items():
        request = urllib.request.Request(f"{url.rstrip('/')}/api/{path}", headers={"Authorization": f"Basic {sign_in}"})
        try:
            with urllib.request.urlopen(request, context=context, timeout=15) as answer:
                reply = json.load(answer)
        except urllib.error.HTTPError as error:
            if error.code == 401:
                return ["it refused the API key and secret in Bitwarden"]
            if error.code not in (403, 404):
                raise NotAsked(f"it answered with HTTP {error.code}") from None
            if privilege not in missing:
                missing.append(privilege)
        except ValueError:
            return ["what answers there is not the OPNsense API"]
        except OSError as error:  # no route, or a certificate only the control node trusts
            raise NotAsked(str(getattr(error, "reason", error))) from None
    if missing:
        return [f"its API user lacks a privilege, or its version has no such API: {', '.join(missing)}"]
    rule = reply.get("rule") if isinstance(reply, dict) else None
    absent = sorted(RULE_FIELDS - set(rule or {}))
    return [f"its version has no rule setting {', '.join(absent)}, so it is too old or too new for the lab"] if absent else []
