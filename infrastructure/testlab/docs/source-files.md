# Source files: where they live and how to stage them

The test lab is built to be destroyed and recreated at will. Anything that has
to survive a rebuild, or that cannot be downloaded at build time, therefore
lives **outside** the lab, in one of two places:

| Files | Master copy | Why there |
|-------|-------------|-----------|
| Installation ISOs | The **ISO library**: an ISO folder on a vCenter datastore | vSphere mounts ISOs straight from a datastore, so no copy is needed |
| GPO backups, branding, installers | The **seed store**: a folder on a NAS, read over SFTP | Survives a destroy, and is easy to update from any machine |

```
  ISO library                               seed store (NAS, outside the lab)
  [datastore] ISO/                          /testlab-seed/
  uploaded once, by hand                    updated by you, read-only to the lab
        │                                          │
        │ mounted by template builds               │ SFTP, read-only account,
        │                                          │ every file checked against
        ▼                                          ▼ checksums.sha256
  Windows template builds                   binary repository (FILE01, inside the lab)
                                            HTTPS only, read-only account for builds
                                                   │
                                                   ▼ HTTPS download + SHA-256 check
                                            servers being built
```

Nothing licensed or private is ever committed to git. The repository holds only
the code, and the variables that say where things are. All of them are in
`automation/ansible/inventory/testlab/group_vars/all/lab.yml`; set your own
values in `local.yml` next to it.

## 1. The ISO library

A folder on a vCenter datastore that holds installation media. The lab only
reads it: neither create nor destroy ever copies or deletes an ISO.

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_iso_datastore` | the lab datastore | Datastore that holds the folder |
| `lab_iso_folder` | `ISO` | Folder on that datastore |
| `lab_iso_windows_server_2025` | `windows-server-2025-eval.iso` | File name of the Windows media |
| `lab_iso_rhel_9` | `rhel-9.9-x86_64-dvd.iso` | File name of the RHEL 9 DVD |
| `lab_iso_vmware_tools_windows` | empty | File name of VMware Tools for the golden template, if you want to supply it yourself. Empty: the templates phase downloads it |

### Getting the files

| File | Where it comes from |
|------|--------------------|
| Windows Server 2025 | Volume licence media, from the Microsoft 365 admin center. The [evaluation](https://www.microsoft.com/en-us/evalcenter/evaluate-windows-server-2025) has not been tested, and needs `lab_ad_dc_image_name` and `lab_windows_product_key` set in `local.yml` |
| RHEL 9 DVD | The binary DVD (not the boot ISO) from the [Red Hat customer portal](https://access.redhat.com/downloads) |
| VMware Tools for Windows (optional) | The VMware Tools ISO of version `lab_vmware_tools_version` from the Broadcom support portal. Only if the control node cannot download it itself |

Either rename each file to the default name, or set its real name in
`local.yml`.

### Uploading

1. Check the download before uploading it. On Windows,
   `Get-FileHash .\<file>.iso -Algorithm SHA256`; on Linux,
   `sha256sum <file>.iso`. Compare the result with the hash on the download
   page.
2. In the vSphere Client, open **Storage**, select the datastore, open
   **Files**, create the folder if needed, and use **Upload Files**.
3. Check it from the control node:

   ```bash
   cd automation/ansible
   ansible-playbook -i inventory/testlab playbooks/testlab/check-sources.yml
   ```

## 2. The seed store

A shared folder on a file service (a NAS by default) that is always on and
is **not** part of the lab. You update it from your own machine; the lab reads
it with a read-only account, over **SFTP**, **SMB** or **HTTPS**. The binary
repository (section 3) pulls from it, checking every file against the
manifest.

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_seed_host` | placeholder | Host name or IP |
| `lab_seed_protocol` | `sftp` | `sftp`, `smb` or `https` |
| `lab_seed_port` | the protocol's own (22, 445, 443) | Port |
| `lab_seed_root` | `/testlab-seed` | sftp: folder path. smb: `/<share>/<folder>`. https: URL path |
| `lab_seed_username` | `svc-testlab-seed` | Read-only account (https: empty for no sign-in) |
| `lab_seed_auth` | `password` | `password`, or `ssh_key` (sftp only) |
| `lab_seed_domain` | empty | smb only: Windows domain of the account |
| `lab_seed_validate_certs` | `true` | https only: check the server certificate |
| `lab_seed_manifest` | `checksums.sha256` | Manifest at the top of the seed folder |

The account's credential is one Bitwarden secret **named after the account**
(`svc-testlab-seed`), ID in `lab_bws_seed_password_id`: its password, or its
OpenSSH private key when `lab_seed_auth` is `ssh_key`.

How FILE01 copies the seed, by protocol:

| Protocol | How | Notes |
|----------|-----|-------|
| `sftp` | Mirrors the folder (lftp) | Host key pinned on the first pull; password or SSH key |
| `smb` | Copies the folder (smbclient, SMB 3) | Copies everything each time; fine for a lab-sized seed |
| `https` | Fetches the manifest, then every file it lists (curl) | HTTPS has no folder listing, so the manifest is required even when empty |

Before anything is built, the repositories phase signs in the same way from
the control node and stops with a plain reason (wrong password, folder
missing, protocol not allowed for the account, not reachable) if it cannot
read the folder.

### Layout

```
testlab-seed/
  gpo/
    cis/                             CIS Level 1 and Level 2 GPO backups (from your CIS membership)
    deviations/                      Approved-deviations GPO backup
  branding/                          Wallpaper, lock screen image, logon banner text
  packages/
    <vendor>/<product>/<version>/    Installers for the package catalogue
    redhat/aap/                      Ansible Automation Platform and its subscription manifest
  checksums.sha256                   One line per file: "<sha256>  <relative/path>"
```

You fill all of it except `redhat/aap`, which the aap phase fills by itself if the seed
account may write ([aap.md](aap.md)).

Team scripts are not part of the seed store: they come from the lab's GitLab
([gitlab.md](gitlab.md)). A `scripts` folder with files in it stops the sync.

The folders are filled in when the steps that use them are built, and the
README for each of those steps says exactly which files go where. CIS terms do
not allow the CIS GPO backups to be published, so they live only here and in
the binary repository, never in git or in chat.

### The checksum manifest

Every file must be listed in `checksums.sha256`, and every copy made from the
seed store is checked against it. A missing, truncated or replaced file stops
the copy with a message naming the file. Regenerate the manifest whenever you
add or replace a file. Both scripts write the same format:

```powershell
# On a Windows machine with the seed folder mapped or reachable
infrastructure\testlab\scripts\New-SeedManifest.ps1 -Path \\<nas>\testlab-seed
```

```bash
# On a Linux machine with the seed folder mounted
infrastructure/testlab/scripts/new-seed-manifest.sh /mnt/testlab-seed
```

### Access

| Who | Access | Why |
|-----|--------|-----|
| You (or a lab admins group) | Read/write | To add and replace files |
| `svc-testlab-seed` | **Read only** is enough, one protocol only | Used by the binary repository to pull files in. With write access, each run also writes and removes one test file ([repositories.md](repositories.md)), and the aap phase keeps its two downloads there |
| Everyone else | None | |

On a Synology NAS with SFTP (the default), for example:

1. **Control Panel › File Services › FTP › SFTP**: enable the SFTP service.
2. **Control Panel › User & Group**: create `svc-testlab-seed` with a long
   random password, and save it in Bitwarden as `svc-testlab-seed`
   ([secrets.md](secrets.md)).
3. On the user's **Permissions** tab, give it **Read only** on the
   `testlab-seed` shared folder and **No access** on every other folder.
4. On the user's **Applications** tab, allow **SFTP** and deny everything else.
5. Test it from any machine: `sftp svc-testlab-seed@<nas>` then
   `ls /testlab-seed`.

For an SSH key instead of a password, add the public key to the account on
the NAS, put the private key in the Bitwarden secret and set
`lab_seed_auth: ssh_key` in `local.yml`.

The network step adds a `LAB_` firewall rule that allows only the seed
store's protocol port (`lab_seed_port`) from the binary repository server to
the seed store. After changing the protocol or port, run the network phase
again, then the repositories phase.

## 3. Working copies inside the lab

These are rebuilt by `testlab-create.yml` every time, so they never need
backing up.

| What | Location | Variables | Filled by |
|------|----------|-----------|-----------|
| Answer-file ISOs | `[<lab datastore>] testlab/build-media/` | `lab_build_media_folder` | The template build step |
| GPO backups, branding, packages | The binary repository, `https://repo.testlab.private` | `lab_binary_repo_url` and the `lab_binary_repo_*_path` folders | The binary repository step, from the seed store |
| Team scripts | The binary repository, `/scripts` | `lab_binary_repo_scripts_path` | FILE01 itself, from GitLab ([gitlab.md](gitlab.md)) |
| Build evidence | The binary repository, `/evidence` | `lab_binary_repo_evidence_path` | Build verification tests |

The **binary repository** is FILE01, a small RHEL 9 server on the resource
VLAN. It serves files over **HTTPS only** (TLS 1.2 or 1.3, with a certificate
from the lab), signs users in against the lab domain and sets permissions per
folder. Builds download from it with the read-only `lab_binary_repo_username`
account and check each file's SHA-256 before using it. The repositories
phase builds it and pulls the seed store into it every hour:
[repositories.md](repositories.md).
