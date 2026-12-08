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

### 1.2 Service account and role

Create a dedicated account, for example `svc-testlab@vsphere.local`, and a role
named `TestLab Automation` with these privileges:

| Area | Privileges | Needed for |
|------|-----------|-----------|
| Folder | Create folder, Delete folder | Lab VM folders |
| vSphere Tagging | Create, Edit and Delete vSphere Tag and Tag Category; Assign or Unassign vSphere Tag | The `testlab` tag |
| Datastore | Browse datastore, Low level file operations, Allocate space | ISOs, build media, VM disks |
| Network | Assign network | Connecting VMs to the lab port groups |
| Resource | Assign virtual machine to resource pool | Creating VMs |
| Virtual machine › Inventory | Create new, Create from existing, Remove | Template builds and deployments |
| Virtual machine › Configuration | All | Hardware, disks, CD drives, notes |
| Virtual machine › Interaction | Power on, Power off, Reset, Console interaction, Configure CD media, Connect devices, Guest operating system management by VIX API | Boot keystrokes, media, power |
| Virtual machine › Provisioning | Clone virtual machine, Clone template, Deploy template, Mark as template, Customize guest, Read customization specifications | Templates and deployments |
| Virtual machine › Guest operations | All | Guest checks during builds |

Then grant it:

- [ ] The role on the **datacenter**, with **Propagate to children** ticked.
- [ ] The role as a **Global Permission** (Administration › Access Control ›
      Global Permissions). Tag categories are global objects, so tag creation
      needs this.

The playbooks only ever touch objects in the `TestLab` folder and the lab
datastore folders. Once the lab has been created, you can narrow the
datacenter grant to the `TestLab` folder, the lab datastore, the two port
groups and the cluster.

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
