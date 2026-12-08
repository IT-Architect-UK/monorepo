#!/usr/bin/env python3
"""Build the OEMDRV disc that installs AAP01 with no keyboard input.

The RHEL installer automatically reads ks.cfg from any disc labelled OEMDRV.
This script fills in ks.cfg.template, then writes a small ISO holding:

    ks.cfg               the unattended install
    bootstrap-aap01.sh   copied to the admin user's home by the kickstart
    local.yml            your lab settings, copied alongside it

Nothing secret goes on the disc: sign-in is by SSH public key, and the Red
Hat login and Bitwarden token are asked for later by bootstrap-aap01.sh.

Example:

    python3 make-kickstart-iso.py \\
        --ssh-public-key ~/.ssh/id_ed25519.pub \\
        --local-yml ../../../automation/ansible/inventory/testlab/group_vars/all/local.yml \\
        --output aap01-oemdrv.iso

Needs pycdlib (infrastructure/testlab/control-node-requirements.txt).
"""

import argparse
import io
import ipaddress
import string
import sys
from pathlib import Path

import pycdlib

HERE = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ssh-public-key", required=True, type=Path,
                   help="Public key file (or the key itself) allowed to sign in")
    p.add_argument("--local-yml", required=True, type=Path,
                   help="Your lab local.yml, placed on AAP01 for the bootstrap")
    p.add_argument("--output", required=True, type=Path, help="ISO file to write")
    p.add_argument("--hostname", default="aap01.testlab.private")
    p.add_argument("--ip", default="192.168.8.192/24", help="Address with prefix")
    p.add_argument("--gateway", default="192.168.8.1")
    p.add_argument("--dns", default="192.168.4.100,192.168.4.101",
                   help="Comma-separated DNS servers (until the lab DCs exist)")
    p.add_argument("--admin-user", default="labadmin")
    p.add_argument("--lang", default="en_GB.UTF-8")
    p.add_argument("--keyboard", default="gb")
    p.add_argument("--timezone", default="Europe/London")
    return p.parse_args()


def read_public_key(value: Path) -> str:
    """Accept a path to a .pub file, or the key text itself."""
    text = value.expanduser().read_text() if value.expanduser().is_file() else str(value)
    key = text.strip()
    if not key.startswith(("ssh-ed25519 ", "ssh-rsa ", "ecdsa-sha2-")) or "\n" in key:
        sys.exit("--ssh-public-key must be one OpenSSH public key (ssh-ed25519 ... or ssh-rsa ...)")
    return key


def render_kickstart(args: argparse.Namespace) -> str:
    iface = ipaddress.ip_interface(args.ip)
    values = {
        "LANG": args.lang,
        "KEYBOARD": args.keyboard,
        "TIMEZONE": args.timezone,
        "IP": str(iface.ip),
        "NETMASK": str(iface.netmask),
        "GATEWAY": str(ipaddress.ip_address(args.gateway)),
        "DNS": ",".join(str(ipaddress.ip_address(d.strip())) for d in args.dns.split(",")),
        "HOSTNAME": args.hostname,
        "ADMIN_USER": args.admin_user,
        "SSH_PUBLIC_KEY": read_public_key(args.ssh_public_key),
    }
    template = string.Template((HERE / "ks.cfg.template").read_text())
    # substitute() fails loudly on any placeholder left without a value.
    return template.substitute(values)


def write_iso(output: Path, files: dict[str, bytes]) -> None:
    iso = pycdlib.PyCdlib()
    # Rock Ridge and Joliet keep the long, lower-case file names intact.
    iso.new(interchange_level=3, joliet=3, rock_ridge="1.09", vol_ident="OEMDRV")
    for name, data in files.items():
        # Plain ISO 9660 name too (upper case, "-" becomes "_"), for readers
        # that ignore the extensions.
        iso_name = name.upper().replace("-", "_")
        iso.add_fp(io.BytesIO(data), len(data), f"/{iso_name};1",
                   rr_name=name, joliet_path=f"/{name}")
    iso.write(str(output))
    iso.close()


def main() -> None:
    args = parse_args()
    files = {
        "ks.cfg": render_kickstart(args).encode(),
        "bootstrap-aap01.sh": (HERE / "bootstrap-aap01.sh").read_bytes(),
        "local.yml": args.local_yml.expanduser().read_bytes(),
    }
    write_iso(args.output, files)
    print(f"Wrote {args.output} ({args.output.stat().st_size // 1024} KB, label OEMDRV)")


if __name__ == "__main__":
    main()
