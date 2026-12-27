# Identity: the lab's Active Directory forest

The identity phase builds the lab's own Active Directory forest,
**testlab.private** (`lab_domain`), with two domain controllers, and fills it with the OUs,
groups and service accounts the rest of the lab uses. It never touches any
other domain.

```bash
~/monorepo/infrastructure/testlab/lab.sh identity
```

A full run takes 45 to 60 minutes, almost all of it Windows Setup. It is
idempotent: after a failure, fix the cause and run the same command again.
VMs that already exist are never rebuilt.

## What you get

| Server | Default address | Role |
|--------|---------|------|
| DC01 | 192.168.8.190 | First DC: creates the forest, PDC emulator, DNS |
| DC02 | 192.168.8.191 | Second DC and DNS, promoted into the forest |

Both come from `infrastructure/testlab/data/resource-servers.csv` (the rows
with role `domain_controller`), sit in the `TestLab/Resources` VM folder, and
carry the lab tag, so `testlab-destroy.yml` removes them.

- **Site**: `TestLab`, holding both lab subnets (resource and servers VLANs)
- **DNS**: AD-integrated, forwarding outside names to `lab_upstream_dns`;
  reverse zones for both lab subnets; A records for the shared Linux servers
  (they do not register their own) and PTR records for every shared server;
  the aliases `gitlab` and `repo` ([server-names.md](server-names.md))
- **Time**: DC01 (PDC emulator) syncs from `lab_ad_ntp_servers`, the lab
  gateway by default; everything else follows the domain
- **Recycle Bin**: on
- **New computer accounts**: land in `OU=Staging,OU=Domain Servers`

## How a DC is built

The DCs come before the golden templates, so they are installed straight from
the ISO by the `lab_windows_iso_install` role:

1. A small ISO is generated on the control node with `autounattend.xml` and
   `firstlogon.ps1`, and uploaded to the build media folder on the datastore.
2. The VM gets the layer 1 baseline hardware (C: 100 GB, D: 20 GB) and three
   DVD drives: the Windows ISO, the answer-file ISO and the VMware Tools ISO
   that every ESXi host carries. Windows Server 2025 includes the VMware
   paravirtual SCSI and VMXNET3 drivers, so no driver disk is needed.
3. Setup runs unattended. At the first logon, `firstlogon.ps1` sets the static
   address, moves the install DVD to Z:, formats D:, installs VMware Tools,
   opens WinRM over HTTPS to the control node only, and shuts down.
4. The control node removes the two build DVDs, deletes the answer-file ISO
   (it holds the Administrator password) and powers the server back on.

If a build stalls, the run saves a screenshot of the console to
`~/testlab-logs/`. Inside the VM, `C:\Windows\Panther\setupact.log` and
`C:\Windows\Temp\lab-firstlogon.log` say what happened.

## OUs, groups and accounts

Three CSV files in `infrastructure/testlab/data/` describe the directory. To
change it, edit the CSV and run the phase again. Rows are added or updated,
never deleted, except the accounts listed in `lab_ad_retired_accounts`.

| File | One row per | Notes |
|------|-------------|-------|
| `ad-ous.csv` | OU | `path` is the parent, relative to the domain; parents come first. `block_inheritance: yes` blocks GPO inheritance |
| `ad-groups.csv` | Security group | Server and AD rights groups (`SVR-*`, `RBAG-*`), AAP and Zabbix roles (`GG-AAP-*`, `GG-Zabbix-Admins`) and build expert teams (`GG-SME-*`) |
| `ad-users.csv` | Service account | `password_var` names the lab password variable that holds its password |

An account whose password is not in Bitwarden yet is created **disabled**
with a random password. Add the secret, run the phase again, and it is enabled
with the real password. The run summary lists any account still waiting.

Your personal admin account is optional. `lab.sh` asks for its name on the
first run and keeps it in your `local.yml`, out of the repository.

## Secrets

| Bitwarden secret | Setting in local.yml | Needed |
|------------------|----------------------|--------|
| `testlab-admin-password` | `lab_bws_template_admin_password_id` | Yes: the built-in Administrator, which becomes the domain Administrator |
| `testlab-dsrm-password` | `lab_bws_dsrm_password_id` | Yes: Directory Services Restore Mode |
| `svc-ansible` | `lab_bws_binary_repo_password_id` | No: `svc-ansible` stays disabled without it |
| `svc-gitlab` | `lab_bws_gitlab_ldap_password_id` | No: `svc-gitlab` stays disabled without it |
| `testlab-named-admin-password` | `lab_bws_named_admin_password_id` | No: your admin account stays disabled without it |

`lab.sh` asks for each required ID it cannot find and saves it in `local.yml`.

## Resolving lab names from outside the lab

To reach lab servers by name from the rest of your network, forward the lab
domain to the DCs on your own DNS resolver. With the default settings, on OPNsense: **Services >
Unbound DNS > Query Forwarding**, domain `testlab.private`, servers
192.168.8.190 and 192.168.8.191. (Reverse lookups need the same for
`8.168.192.in-addr.arpa` and `9.168.192.in-addr.arpa`.)

These entries are made by hand, outside the lab automation:
`testlab-destroy.yml` does **not** remove them. After a destroy they point at
addresses that no longer answer, which is harmless; delete them if the lab is
gone for good.

## Known limits

- **Activation**: the default product key is Microsoft's public KMS client
  key, so the DCs run unactivated. Set `lab_windows_product_key` to a MAK in
  `local.yml` to activate.
- **WinRM certificates**: each server starts with a self-signed certificate
  that Ansible does not check (`lab_windows_winrm_validate_certs: false`).
  The traffic is still encrypted. This goes once the lab has its own
  certificate authority.
- **GPOs**: the CIS hardening, deviations and branding GPOs arrive with the
  binary repository step and are linked at the template and deploy steps.
