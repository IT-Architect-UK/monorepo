"""This computer's end of the VPN into the lab (WireGuard).

The firewall's end is lab.sh vpn, on AAP01. The private key is made here and goes
nowhere else: AAP01 and the firewall only ever get the public one.
"""

import base64
import ipaddress
import json
import os
import re
import shlex
import socket
import subprocess
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

import console

TUNNEL = "home-lab"  # its name in the WireGuard app
CLIENT_FILE = ".config/testlab/vpn/{}.conf"  # lab_vpn_client_file, on AAP01
KEY_HERE = "@PRIVATE_KEY@"  # where that file wants the private key
INSTALLER = Path(__file__).with_name("install-vpn.ps1")


class Keys:
    """A new pair of WireGuard keys."""

    def __init__(self):
        key, raw = X25519PrivateKey.generate(), serialization.Encoding.Raw
        self.private = base64.b64encode(key.private_bytes(
            raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())).decode()
        self.public = base64.b64encode(key.public_key().public_bytes(raw, serialization.PublicFormat.Raw)).decode()


def only_on_windows() -> None:
    if os.name != "nt":
        raise console.Stop("This sets up a Windows computer only: run testlab.ps1 vpn there.")


def device_name() -> str:
    """This computer's name, as the firewall accepts it."""
    return re.sub(r"[^0-9A-Za-z._-]", "-", socket.gethostname().split(".")[0])[:64]


def options(name: str, public_key: str) -> str:
    """What lab.sh vpn has to be told, ready for a command line."""
    return "-e " + shlex.quote(json.dumps({"lab_vpn_device": name, "lab_vpn_public_key": public_key}))


def fill(template: str, keys: Keys) -> str:
    if template.count(KEY_HERE) != 1:
        raise console.Stop("The VPN settings on the control node are not what this expects. Nothing was installed here.")
    return template.replace(KEY_HERE, keys.private) + "\n"


def is_inside(settings: object, address: str) -> bool:
    """Is this an address of the VPN's own?"""
    return ipaddress.ip_address(address) in ipaddress.ip_network(str(settings.get("lab_vpn_network")))


def install(tunnel: str, home: Path) -> None:
    """Install the WireGuard app if it is missing, and give it the tunnel. Windows asks for approval once."""
    config, log = home / f"{TUNNEL}.conf", home / "vpn-install.log"
    log.unlink(missing_ok=True)
    config.touch(mode=0o600)
    config.write_text(tunnel, encoding="ascii")
    console.note("Windows now asks for approval, to install the WireGuard app and the tunnel.")
    try:
        # An administrator's window is a program of its own, so its result comes back in a file.
        arguments = f'-NoProfile -ExecutionPolicy Bypass -File "{INSTALLER}" -Config "{config}" -Log "{log}"'
        quoted = arguments.replace("'", "''")
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Start-Process powershell -Verb RunAs -Wait -ArgumentList '{quoted}'"], check=False)
    finally:
        config.unlink(missing_ok=True)  # it holds the private key
    said = log.read_text(encoding="utf-8-sig").strip() if log.is_file() else "it was not approved"
    if not said.endswith("DONE"):
        raise console.Stop(f"The tunnel was not installed on this computer: {said}\n"
                           "The firewall is ready. Run the same command to try again; it makes a new key.")


def problems(settings: object, node: object) -> list[str]:
    """What is not in reach through the VPN. Says what is."""
    found, vcenter = [], str(settings.get("lab_vcenter_server"))
    for what, host, port in ((node.name, node.address, 22), ("vCenter", vcenter, 443)):
        try:
            with socket.create_connection((host, port), timeout=10) as connection:
                own = connection.getsockname()[0]
        except OSError as error:
            found.append(f"{what} does not answer on port {port} ({error})")
            continue
        if is_inside(settings, own):
            console.ok(f"{what} answers, through the VPN")
        else:
            found.append(f"{what} answers, but not through the VPN. Is it switched on in the WireGuard app, "
                         "and is this computer away from home?")
    name = f"{node.name}.{settings.get('lab_domain')}"
    try:
        address = socket.gethostbyname(name)
    except OSError:
        address = ""
    if address == node.address:
        console.ok(f"lab names work ({name.lower()})")
    else:
        found.append(f"{name.lower()} is not found. Lab names need a lab domain controller that is running")
    return found
