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
on the lab's own objects. Nothing it can change lies outside the `TestLab`
folder, the lab datastore and the two lab port groups.

**Account.** Administration › Single Sign On › Users and Groups › Users,
your SSO domain (`vsphere.local` unless you chose another) › **Add**:

- [ ] Username `vc-testlab-svc`, with a long random password stored in
      Bitwarden under the account's full name, for example
      `vc-testlab-svc@vsphere.local` ([secrets.md](secrets.md)).
- [ ] `lab_vcenter_username` in `local.yml` matches, if your SSO domain is
      not `vsphere.local`.

SSO passwords expire under the SSO password policy (90 days by
default). Rotate the password in vCenter and Bitwarden before then; the
secret ID does not change, so nothing else needs editing.

**Roles.** Administration › Access Control › Roles › **New**:

| Role | Privileges |
|------|-----------|
| `TestLab Automation` | **Datastore:** Allocate space, Browse datastore, Low level file operations. **Folder:** Create folder, Delete folder. **Network:** Assign network. **vSphere Tagging:** Assign or Unassign vSphere Tag, Assign or Unassign vSphere Tag on Object. **Virtual machine:** all of Change Configuration, Edit Inventory and Guest operations; Interaction › Power on, Power off, Reset, Console interaction, Configure CD media, Connect devices, Guest operating system management by VIX API; Provisioning › Clone virtual machine, Clone template, Deploy template, Mark as template, Mark as virtual machine, Customize guest. |
| `TestLab Tags` | **vSphere Tagging:** Create, Edit and Delete vSphere Tag; Create, Edit and Delete vSphere Tag Category. |
| `TestLab Resource` | **Resource:** Assign virtual machine to resource pool. |

**Folder.** VMs and Templates view, right-click the datacenter › New Folder ›
New VM and Template Folder:

- [ ] Create `TestLab` (the value of `lab_vcenter_folder`). The automation
      creates the subfolders inside it, and destroy never removes it.

**Permissions.** Select each object › Permissions › **Add**, user
`vc-testlab-svc` from your SSO domain:

| Object | Role | Propagate to children | Why |
|--------|------|-----------------------|-----|
| The datacenter | Read-only | No | Find the datacenter and browse its datastores by path |
| The `TestLab` VM folder | `TestLab Automation` | **Yes** | Everything the lab creates lives here |
| The lab datastore | `TestLab Automation` | No | VM disks, build media, reading the ISO folder |
| The VLAN 8 and VLAN 9 port groups | `TestLab Automation` | No | Connect lab VMs to the lab networks |
| The cluster (or standalone host) | `TestLab Resource` | Yes | Place new VMs on the host. This role holds nothing else, so propagating it changes nothing for your other VMs |
| **Global permission** (Administration › Access Control › Global Permissions) | `TestLab Tags` | Yes | Tag categories and tags are global objects. This role holds tag privileges only |

- [ ] All six permissions are in place.

If a playbook later reports that it cannot find the datacenter, add
**Read-only** on the vCenter itself (top of the tree), again without
propagation. Template deployment may need **Read customization
specifications** at the vCenter level if the deploy step uses a saved
customization spec; that step's README will say so.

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
