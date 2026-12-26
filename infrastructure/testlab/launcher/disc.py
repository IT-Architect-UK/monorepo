"""The small disc that installs the control node, AAP01, with no keyboard input.

The RHEL installer automatically reads ks.cfg from any disc labelled OEMDRV.
The disc holds:

    ks.cfg               the unattended install
    bootstrap-aap01.sh   copied to the admin user's home by the kickstart
    local.yml            your lab settings, copied alongside it

Nothing secret goes on it: sign-in is by SSH public key, and the Bitwarden token
is sent to AAP01 over SSH later.
"""

import io
import ipaddress
import string

import pycdlib

from settings import TESTLAB_DIR, Settings

AAP01_DIR = TESTLAB_DIR / "aap01"


def render_kickstart(settings: Settings, public_keys: list[str]) -> str:
    """ks.cfg.template with this lab's values. Fails on any placeholder left over."""
    node = settings.node()
    user = settings.get("lab_rhel_admin_user")
    address = ipaddress.ip_interface(f"{node['ip_address']}/{str(settings.get('lab_resource_network')).split('/')[1]}")
    return string.Template((AAP01_DIR / "ks.cfg.template").read_text(encoding="utf-8")).substitute({
        "LANG": settings.get("lab_rhel_lang"),
        "KEYBOARD": settings.get("lab_rhel_keyboard"),
        "TIMEZONE": settings.get("lab_rhel_timezone"),
        "IP": address.ip,
        "NETMASK": address.netmask,
        "GATEWAY": ipaddress.ip_address(settings.get("lab_resource_gateway")),
        "DNS": ",".join(str(ipaddress.ip_address(server)) for server in settings.get("lab_upstream_dns")),
        "HOSTNAME": node["fqdn"],
        "IPV6_METHOD": "disabled" if settings.get("lab_disable_ipv6") else "auto",
        "ADMIN_USER": user,
        "SSH_KEYS": "\n".join(f'sshkey --username={user} "{key}"' for key in public_keys),
    })


def build_disc(settings: Settings, public_keys: list[str]) -> bytes:
    files = {
        "ks.cfg": render_kickstart(settings, public_keys).encode(),
        # A Windows checkout may have CRLF line ends, which bash refuses.
        "bootstrap-aap01.sh": (AAP01_DIR / "bootstrap-aap01.sh").read_bytes().replace(b"\r\n", b"\n"),
        "local.yml": settings.path.read_bytes(),
    }
    iso, image = pycdlib.PyCdlib(), io.BytesIO()
    # Rock Ridge and Joliet keep the long, lower-case file names intact.
    iso.new(interchange_level=3, joliet=3, rock_ridge="1.09", vol_ident="OEMDRV")
    for name, data in files.items():
        # Plain ISO 9660 name too (upper case, "-" becomes "_"), for readers
        # that ignore the extensions.
        iso.add_fp(io.BytesIO(data), len(data), f"/{name.upper().replace('-', '_')};1",
                   rr_name=name, joliet_path=f"/{name}")
    iso.write_fp(image)
    iso.close()
    return image.getvalue()
