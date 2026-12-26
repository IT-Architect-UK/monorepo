#!/usr/bin/python
"""Ansible module: download one file from Red Hat's customer portal by its checksum."""

from __future__ import annotations

DOCUMENTATION = r"""
module: lab_redhat_bundle
short_description: Download a file from Red Hat's customer portal
description:
  - Does nothing when the file is already there with the right checksum, so then no token is needed.
  - Downloads to a temporary name next to it, and gives it its own name only once the checksum is right.
options:
  dest: {description: Where the file goes., type: path, required: true}
  sha256: {description: SHA-256 of the file. Red Hat's download pages show it., type: str, required: true}
  offline_token: {description: Red Hat API token. May be empty if the file is there., type: str}
"""

RETURN = r"""
size: {description: Size of the file in bytes., type: int, returned: always}
"""

import hashlib
import os
from urllib.error import URLError

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.urls import open_url

try:
    from ansible.module_utils.lab_redhat_api import RedHat, RedHatError
except ImportError:  # running under pytest, outside Ansible
    from lab_redhat_api import RedHat, RedHatError

PIECE = 4 * 1024 ** 2


def checksum(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while piece := file.read(PIECE):
            digest.update(piece)
    return digest.hexdigest()


def download(address, dest, sha256):
    """Fetch the address, which holds its own temporary permission, to dest."""
    partial, digest = f"{dest}.partial", hashlib.sha256()
    try:
        with open_url(address, timeout=300) as answer, open(partial, "wb") as file:
            while piece := answer.read(PIECE):
                digest.update(piece)
                file.write(piece)
        if digest.hexdigest() != sha256:
            raise RedHatError(f"the download is damaged or incomplete: SHA-256 {digest.hexdigest()}, expected {sha256}")
        os.replace(partial, dest)
    except (URLError, OSError) as error:
        raise RedHatError(f"the download stopped: {error}") from error
    finally:
        if os.path.exists(partial):
            os.unlink(partial)


def main():
    module = AnsibleModule(
        argument_spec={
            "dest": {"type": "path", "required": True},
            "sha256": {"type": "str", "required": True, "no_log": False},
            "offline_token": {"type": "str", "no_log": True},
        },
        supports_check_mode=True,
    )
    dest, sha256 = module.params["dest"], module.params["sha256"].lower()
    if os.path.isfile(dest) and checksum(dest) == sha256:
        module.exit_json(changed=False, size=os.path.getsize(dest))
    if module.check_mode:
        module.exit_json(changed=True, size=0)
    try:
        address = RedHat(module.params["offline_token"]).file_address(sha256)[1]
        download(address, dest, sha256)
    except RedHatError as error:
        # A refusal stays a refusal; anything else may be a short outage.
        module.fail_json(msg=f"Could not get {os.path.basename(dest)}: {error}.",
                         retry=not 400 <= error.status < 500 and bool(module.params["offline_token"]))
    module.exit_json(changed=True, size=os.path.getsize(dest))


if __name__ == "__main__":
    main()
