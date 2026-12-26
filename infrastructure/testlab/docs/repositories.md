# Repositories: certificate authority, WSUS and the binary repository

The repositories phase builds the three shared servers every later build
depends on: the lab's own **certificate authority**, **WSUS** for Windows
updates and the **binary repository** that holds GPO backups, branding,
installers and build scripts.

```bash
~/monorepo/infrastructure/testlab/lab.sh repositories
```

It needs the identity phase (DC01 and DC02) first. A full run takes about
an hour, most of it Windows Setup and the first WSUS category sync. It is
idempotent: after a failure, fix the cause and run the same command again.
VMs that already exist are never rebuilt.

## What you get

| Server | Default address | OS | Role |
|--------|---------|----|------|
| CA01 | 192.168.8.197 | Windows Server 2025 | Enterprise root CA `TestLab-Root-CA` |
| WSUS01 | 192.168.8.195 | Windows Server 2025 | WSUS, content on D: (150 GB) |
| FILE01 | 192.168.8.196 | RHEL 9 | Binary repository (SFTPGo), content on a 200 GB disk |

All three come from `infrastructure/testlab/data/resource-servers.csv` (size
columns `cpu`, `memory_mb` and `data_disk_gb`), sit in the
`TestLab/Resources` VM folder and carry the lab tag, so `testlab-destroy.yml`
removes them.

### Certificate authority (CA01)

- Enterprise root CA, stored in Active Directory, so every domain member
  trusts it automatically. RSA 4096, SHA-256, valid 10 years.
- Certificates it issues point to `http://<CA01's full name>/CertEnroll/`
  for the CA certificate and revocation list, so Linux servers can check
  revocation too. A weekly revocation list, no delta lists.
- The domain controllers enrol automatically, which turns on **LDAPS** (636).
  The run checks LDAPS on every DC with a certificate chain check.
- The control node (AAP01) trusts the CA, so Ansible checks every lab HTTPS
  certificate. `testlab-destroy.yml` removes that trust again.
- Certificates come from the lab's own templates, each a copy of a built-in
  one (the built-ins are left untouched), all RSA 3072 or more with keys
  that cannot be exported:

  | Template | Copy of | For | Who gets one |
  |----------|---------|-----|--------------|
  | TestLab Web Server | Web Server | HTTPS (names in the request), 2 years | `GG-PKI-Web-Servers` (each Windows web server adds itself) and admins, on request |
  | TestLab Domain Controller | Kerberos Authentication | Kerberos, LDAPS, smart card logon, 1 year | Domain controllers, automatically |
  | TestLab Computer | Computer | Client and Server Authentication, 1 year | Every domain computer, automatically |
  | TestLab User | User | Client Authentication, Secure Email, EFS, 1 year | Every domain user, automatically |

  The last three replace (supersede) the built-in DC, Computer and User
  templates. The GPO `LAB - PKI Autoenrolment`, linked at the top of the
  domain, turns on autoenrolment. All of it is `lab_pki_templates` in
  `lab.yml`.

### WSUS (WSUS01)

| Setting | Value | Variable |
|---------|-------|----------|
| Database | Windows Internal Database | |
| Content | `D:\WSUS` | `lab_wsus_content_dir` |
| Clients connect on | HTTPS 8531, certificate from the lab CA | `lab_wsus_https_port` |
| Products | Windows Server 2025 (`Microsoft Server operating system-24H2`) and `Microsoft Defender Antivirus` definitions | `lab_wsus_products` |
| Classifications | Critical, Security and Definition updates (files downloaded only once approved) | `lab_wsus_classifications` |
| Automatic approval | Rule "TestLab automatic approval": Critical, Security and Definition updates, for all computers | `lab_wsus_auto_approve_classifications`, `lab_wsus_auto_approve_rule_name` |
| Computer groups | Templates, Test, Production (chosen by GPO) | `lab_wsus_computer_groups` |
| Sync | Daily at 02:00 UTC from Microsoft Update | `lab_wsus_sync_hour_utc` |
| Clean-up | Weekly scheduled task, Sunday 04:00 | |

The GPO **LAB - WSUS Client** points servers at WSUS, puts them in the
`Production` group, and downloads updates and notifies (it never installs or
restarts by itself). It is linked to `OU=Domain Servers` and
`OU=Domain Controllers`. The run proves it with a real update scan from DC01.

The first full sync starts at the end of the run and continues in the
background; it can take a few hours. The summary shows its state.

### Binary repository (FILE01)

[SFTPGo](https://github.com/drakkan/sftpgo) in a Podman container, managed
by systemd, with its content on its own disk at `/srv/repo`.

| Address | What | Who |
|---------|------|-----|
| `https://repo.testlab.private/` | Downloads (WebDAV over HTTPS) | Lab VLANs, admin networks |
| `https://repo.testlab.private:8443/` | Web pages: browse (`/web/client`) and admin (`/web/admin`) | Admin networks, control node |
| SSH 22 | Administration | Admin networks, control node |

`repo` is a DNS alias (`lab_binary_repo_alias`), so links and settings stay the same
whatever the server is called. Everything else is closed by firewalld. TLS 1.2 or 1.3 only, with a
certificate from the lab CA.

**Sign-in** is with lab domain accounts, checked over LDAPS against the DCs.
The AD group decides what a user gets:

| AD group | Access |
|----------|--------|
| `GG-Repo-Readers` | Download everything (svc-ansible is a member) |
| `GG-Repo-Admins` | Download everything, plus the `/evidence` folder |
| Neither | Refused |

The content is **read only for everyone**. It is a copy of the seed store,
so to change a file, change it on the NAS and update the manifest. The one
exception is `/scripts`, which is copied from the team repositories in GitLab
([gitlab.md](gitlab.md)) and stays empty until the gitlab phase has run.
`repo-admin` is a local break-glass account for the admin pages only.

**Seed sync.** `testlab-seed-sync.timer` pulls the seed store every 60 minutes
(`lab_binary_repo_sync_minutes`) with the seed account, over SFTP,
SMB or HTTPS (`lab_seed_protocol`, see
[source-files.md](source-files.md#2-the-seed-store)):

1. copy the seed folder into a staging folder (for SFTP, the NAS host key is
   pinned on the first pull)
2. check every file against `checksums.sha256`, and refuse any file the
   manifest does not list
3. only then copy it over the served folder; a failed check keeps the last
   good copy

Logs: `journalctl -u testlab-seed-sync`. Last result:
`/srv/repo/seed-sync-status.json`. To pull now:
`sudo systemctl start testlab-seed-sync`.

**Seed self-test.** Every run proves a file from the NAS reaches builds
intact (the `seed file test` line of the summary), with
`testlab-seed-selftest` on FILE01:

- if the seed account may write (SFTP or SMB), it puts
  `_testlab-selftest/seed-test.txt` on the share, adds its line to
  `checksums.sha256` and syncs; the control node downloads it from FILE01 and
  checks the hash. Afterwards, even after a failed download, it removes only
  that file, the folder when empty, and that one line (the manifest is put
  back byte for byte if nobody changed it meanwhile). The hourly sync is
  paused meanwhile. A run that dies midway is tidied up by the next run.
- if it may not, it downloads the smallest file the manifest already lists;
  with an empty share there is nothing to download, which still passes.

**Adding files.** When a later phase downloads something worth keeping, such as
[Ansible Automation Platform](aap.md), it hands it to `testlab-seed-add` on FILE01. That
uploads each file under a temporary name, renames it once it is complete, updates its line
in `checksums.sha256` and syncs. A read-only seed account is no error: the file is then just
not kept.

## Before the first run

Only you can do these. `lab.sh` asks for the three secret IDs and the NAS
name if `local.yml` does not have them yet.

1. **Seed store**: the `testlab-seed` folder and the account
   `svc-testlab-seed` (read only is enough; with write access the run also
   writes and removes a test file, see the seed self-test above), allowed to use the chosen protocol (SFTP by default):
   [source-files.md](source-files.md#access). An empty folder is fine; the
   repository simply starts empty.
2. **Bitwarden** (project `testlab`): one secret per account, named exactly
   like the account, holding its password:

   | Secret | Account |
   |--------|---------|
   | `svc-testlab-seed` | The seed account above: the password you gave it, or its private key for `lab_seed_auth: ssh_key` |
   | `svc-ansible` | Lab domain account that downloads from the repository (new: any long random password) |
   | `repo-admin` | The repository's break-glass admin (new: any long random password) |

3. **ISOs**: the Windows Server 2025 and RHEL 9 ISOs in the ISO library
   (`lab_iso_windows_server_2025`, `lab_iso_rhel_9`). Both are already there
   if AAP01 and the DCs were built.

The run checks all of this, plus free addresses, datastore space and the DCs,
**before** it creates anything, and stops with a clear message if something
is missing. For the seed store it signs in exactly as FILE01 will and lists
the folder; the result is also the `seed store` line of the summary.

## Start again from clean

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy repositories
~/monorepo/infrastructure/testlab/lab.sh repositories
```

The first command removes only what this phase built: the CA01, WSUS01 and
FILE01 VMs and their build discs; FILE01's Red Hat registration; their computer accounts and DNS records;
the lab's certificate templates, `GG-PKI-Web-Servers`, the autoenrolment GPO and the user certificates the CA published in AD; the WSUS GPO; the CA's objects in AD and the certificates it issued to the
DCs; and the control node's trust in the CA and FILE01's old SSH host key.
DC01, DC02 and everything else stay. It asks you to type the lab domain
first, and can be run again safely.

## Known limits

- **FILE01 is not joined to the domain.** It does not need to be: it signs
  users in over LDAPS and takes its time from the DCs.
- **SFTPGo is pinned** (`lab_binary_repo_image`) to the version this phase was
  tested with. To upgrade, change the tag and run the phase again.
- **Evidence folder**: created and offered to `GG-Repo-Admins`, read only
  for now. Writing build evidence comes with the server build step.
- **Activation**: as with the DCs, the Windows servers use the public KMS
  client key unless `lab_windows_product_key` is set.
