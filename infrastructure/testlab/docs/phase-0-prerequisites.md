# Phase 0: prerequisites

One-time setup before the first `testlab-create.yml`. Everything here lives
outside the lab, so a destroy and rebuild never repeats it.

What the lab needs, what it does not support and what has been tested are in the
[README](../README.md#what-you-need-and-what-this-does-not-support). Read that first. This
page is how to set each part up.

Tick each item off in order. `testlab.ps1 check` or `testlab.sh check`
([launcher](../launcher/README.md)) then looks for what is still missing.

## 1. vCenter

### 1.1 Port groups

The lab uses two VLANs (the `lab_resource_*` and `lab_servers_*` settings). These are
the defaults; the launcher asks for your own:

| Purpose | VLAN | Subnet | Lab range |
|---------|------|--------|-----------|
| Shared resources (DCs, AAP, GitLab, runner, WSUS, binary repository, monitoring) | 8 | 192.168.8.0/24 | .190 to .199 |
| Deployed servers | 9 | 192.168.9.0/24 | .190 to .199 |

- [ ] A port group exists for each VLAN on the host's virtual switch, and the
      physical uplink carries both VLANs.
- [ ] The port group names are set in `local.yml` (`lab_resource_portgroup`, `lab_servers_portgroup`).

### 1.2 Service account

- [ ] Administration › Single Sign On › Users and Groups › Users, your SSO
      domain › **Add** `vc-testlab-svc`, with a long random password stored
      in Bitwarden under the account's full name, e.g.
      `vc-testlab-svc@vsphere.local` ([secrets.md](secrets.md)).
- [ ] Administration › Access Control › Global Permissions › **Add**:
      `vc-testlab-svc`, role **Administrator**, propagate.
- [ ] `lab_vcenter_username` in `local.yml` matches, if your SSO domain is
      not `vsphere.local`.

A separate account keeps lab activity easy to spot in vCenter's events and
easy to revoke. The playbooks still only touch objects inside the `TestLab`
folder that carry the `testlab` tag, and destroy needs a typed confirmation.
A least-privilege role scoped to the lab objects is possible later if you
want it; nothing in the code depends on the account being an administrator.

SSO passwords expire under the SSO password policy (90 days by default).
Rotate the password in vCenter and Bitwarden before then; the secret ID does
not change, so nothing else needs editing.

### 1.3 vCenter certificate

- [ ] The control node trusts vCenter's certificate. On AAP01 the bootstrap
      does this. Elsewhere, take the files in `certs/lin/` of
      `https://<vcenter>/certs/download.zip`, copy them into
      `/etc/pki/ca-trust/source/anchors/` as `.crt` files and run
      `sudo update-ca-trust` (RHEL), and set
      `REQUESTS_CA_BUNDLE=/etc/pki/tls/certs/ca-bundle.crt`. Until then you can set
      `lab_vcenter_validate_certs: false` in `local.yml`, but only on the lab
      network.

## 2. Source files

- [ ] The Windows Server 2025 and RHEL 9 DVD ISOs are in the ISO folder on
      the datastore ([source-files.md](source-files.md#1-the-iso-library)).
- [ ] The seed folder and its read-only SFTP account exist on the NAS
      ([source-files.md](source-files.md#2-the-seed-store)). It can stay empty
      until the binary repository step.

- [ ] The Red Hat API token is in Bitwarden ([aap.md](aap.md#before-the-first-run)).
- [ ] The OPNsense API user exists, and its key and secret are in Bitwarden
      ([network.md](network.md#one-time-setup-the-api-user)).

## 3. Ansible control node

The lab's control node is **AAP01**. The [launcher](../launcher/README.md)
builds it and does everything in this section for you. To use another Linux
machine instead, do these by hand:

- [ ] Python virtual environment and packages:

  ```bash
  python3 -m venv ~/venvs/testlab && . ~/venvs/testlab/bin/activate
  pip install -r infrastructure/testlab/control-node-requirements.txt
  cd automation/ansible
  ansible-galaxy collection install --no-deps -r requirements.yml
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
