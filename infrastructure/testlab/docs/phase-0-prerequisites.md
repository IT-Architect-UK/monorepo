# Phase 0: prerequisites

One-time setup before the first `testlab-create.yml`. Everything here lives
outside the lab, so a destroy and rebuild never repeats it.

Tick each item off in order.

## 1. vCenter

### 1.1 Port groups

The lab uses two VLANs (the `lab_resource_*` and `lab_servers_*` settings in `lab.yml`):

| Purpose | VLAN | Subnet | Lab range |
|---------|------|--------|-----------|
| Shared resources (DCs, AAP, GitLab, runner, WSUS, binary repository) | 8 | 192.168.8.0/24 | .190 to .199 |
| Deployed servers | 9 | 192.168.9.0/24 | .190 to .199 |

- [ ] A port group exists for each VLAN on the host's virtual switch, and the
      physical uplink carries both VLANs.
- [ ] The port group names are set in `local.yml` (`lab_resource_portgroup`, `lab_servers_portgroup`).

### 1.2 Service account, roles and permissions

The lab runs as its own vCenter account with only the rights it needs, granted
on the lab's own objects. One script sets all of it up, and is safe to run
again: it changes only what is missing or different.

On a Windows PC with PowerShell 7:

```powershell
Install-Module VCF.PowerCLI, VMware.vSphere.SsoAdmin -Scope CurrentUser
cd infrastructure\testlab\scripts
.\Initialize-TestLabVCenter.ps1 -Server <vcenter> -Datacenter <datacenter> -Datastore <datastore> -SsoDomain <sso domain> -WhatIf
.\Initialize-TestLabVCenter.ps1 -Server <vcenter> -Datacenter <datacenter> -Datastore <datastore> -SsoDomain <sso domain>
```

It asks for a vCenter SSO administrator (used for that run only, never
saved) and, the first time, for the new account's password: generate that in
Bitwarden first ([secrets.md](secrets.md)). Add `-SkipCertificateCheck` if
the PC does not trust vCenter's certificate yet.

- [ ] The script ends with every line `OK` or `Created`.

What it creates:

| Item | Detail |
|------|--------|
| Account | `vc-testlab-svc@<sso domain>` |
| Role `TestLab Automation` | Datastore: allocate space, browse, low level file operations. Folder: create, delete. Network: assign. Tagging: assign tags on objects. Virtual machine: configuration, inventory and guest operations in full; power, reset, console, CD media, device connection and VIX guest management; clone, deploy, mark as template or VM, customize guest |
| Role `TestLab Tags` | Assign or unassign vSphere tag (only) |
| Role `TestLab Resource` | Assign virtual machine to resource pool (only) |
| VM folder `TestLab` | The lab's permission anchor; destroy never removes it |
| Datastore folder `ISO` | The ISO library |
| Tag category `lab-managed`, tag `testlab` | Mark lab objects; created here so the lab account needs no tag-admin rights |

| Permission on | Role | Propagate |
|---------------|------|-----------|
| The datacenter | Read-only | No |
| The `TestLab` folder | `TestLab Automation` | Yes |
| The lab datastore | `TestLab Automation` | No |
| The VLAN 8 and VLAN 9 port groups (found by VLAN ID) | `TestLab Automation` | No |
| The cluster or standalone host | `TestLab Resource` | Yes (the role holds nothing else) |
| Global permissions (tags are global objects) | `TestLab Tags` | Yes (the role holds nothing else) |

SSO passwords expire under the SSO password policy (90 days by default).
Rotate the password in vCenter and Bitwarden before then; the secret ID does
not change, so nothing else needs editing.

### 1.3 vCenter certificate

- [ ] The control node trusts vCenter's certificate. Download the root CA from
      `https://<vcenter>/certs/download.zip` and add it to the control node's
      trust store (`/usr/local/share/ca-certificates/` then
      `sudo update-ca-certificates`). Until then you can set
      `lab_vcenter_validate_certs: false` in `local.yml`, but only on the lab
      network.

## 2. Source files

- [ ] The Windows Server 2025 and VMware Tools ISOs are in the ISO folder on
      the datastore ([source-files.md](source-files.md#1-the-iso-library)).
- [ ] The seed folder and its read-only SFTP account exist on the NAS
      ([source-files.md](source-files.md#2-the-seed-store)). It can stay empty
      until the binary repository step.

## 3. Ansible control node

Any Linux machine that can reach vCenter and both lab VLANs:
WSL on your PC, a small VM, or an existing automation VM. AAP takes over this
role once it is built.

- [ ] Python virtual environment and packages:

  ```bash
  python3 -m venv ~/venvs/testlab && . ~/venvs/testlab/bin/activate
  pip install -r infrastructure/testlab/control-node-requirements.txt
  cd automation/ansible
  ansible-galaxy collection install -r requirements.yml
  ```

- [ ] Lab settings:

  ```bash
  cd automation/ansible/inventory/testlab/group_vars/all
  cp local.yml.example local.yml        # your vCenter, datastores, port groups, DNS, seed store, secret IDs
  ```

- [ ] Secrets in Bitwarden Secrets Manager, and the access token in
      `BWS_ACCESS_TOKEN` ([secrets.md](secrets.md)).

## 4. Check it all works

```bash
cd automation/ansible

# vCenter folders, tag and build media folder
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-foundation.yml

# ISO library check
ansible-playbook -i inventory/testlab playbooks/testlab/check-sources.yml
```

Both are safe to run again. If anything is missing, the playbook stops with a
message saying what to fix.
