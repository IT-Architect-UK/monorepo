# Test lab: Windows Server 2025 build platform

A personal home lab that builds and runs a small enterprise-style Windows
server platform on VMware vSphere, end to end, with Ansible:

- an Active Directory forest, **testlab.private**
- Red Hat Ansible Automation Platform, GitLab CE, WSUS and a binary repository
- Windows Server 2025 golden templates built from the ISO
- servers deployed from a CSV file and layered with domain join, CIS-based
  GPO hardening, branding, updates, packages and build verification tests

The whole lab can be **created and destroyed with one command each**. Every
name, address and file location is a variable, and nothing licensed or private
is ever stored in this repository.

## How it fits together

| Piece | Where |
|-------|-------|
| Lab settings (one file) | `automation/ansible/inventory/testlab/group_vars/all/lab.yml` |
| Your real values | `local.yml` next to it (git ignores it) |
| Passwords | Bitwarden Secrets Manager, read at run time: [docs/secrets.md](docs/secrets.md) |
| Playbooks | `automation/ansible/playbooks/testlab/` |
| Roles | `automation/ansible/roles/lab_*` |
| Shared server names and addresses | `infrastructure/testlab/data/resource-servers.csv` |
| Firewall policy (service, server and rule groups) | `infrastructure/testlab/data/firewall-policy.yml`: [docs/network.md](docs/network.md) |
| Source files (ISOs, GPOs, installers) | The ISO library and the seed store, outside the lab: [docs/source-files.md](docs/source-files.md) |
| One-time setup | [docs/phase-0-prerequisites.md](docs/phase-0-prerequisites.md) |
| Control node (AAP01, built first) | [aap01/README.md](aap01/README.md) |

## Network

| VLAN | Subnet | Lab range | Holds |
|------|--------|-----------|-------|
| 8, resource | 192.168.8.0/24 | .190 to .199 | DC01, DC02, AAP01, GITLAB01, RUNNER01, WSUS01, FILE01 |
| 9, servers | 192.168.9.0/24 | .190 to .199 | Servers deployed from templates, template builds |

## Create

```bash
cd automation/ansible
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-create.yml
```

Phases run in order and are tagged, so `--tags <phase>` runs one on its own.
Every phase is idempotent: after a failure, fix the cause and run the same
command again.

| Phase | Tag | What it does | Status |
|-------|-----|--------------|--------|
| Foundation | `foundation` | vCenter folders, the `testlab` tag, the build media folder | Built |
| Sources | `sources` | Checks the ISO library has every ISO the lab needs | Built |
| Templates | `templates` | Windows Server 2025 golden templates (build layers 1 to 3) | Next |
| Identity | `identity` | testlab.private forest, OUs, groups, service accounts | Planned |
| Network | `network` | `LAB_` rule groups on the OPNsense firewall: [docs/network.md](docs/network.md) | Built |
| Services | `services` | WSUS, the binary repository, GitLab, AAP | Planned |
| Server builds | `servers` | CSV deployment with build layers 4 to 10 | Planned |

## Destroy

```bash
# Preview: lists what would be deleted and changes nothing
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-destroy.yml \
  -e confirm_destroy=testlab.private --check

# Destroy
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-destroy.yml \
  -e confirm_destroy=testlab.private
```

Destroy deletes only VMs and templates that are both inside the `TestLab`
VM folder **and** tagged `testlab`, then the empty folders and the tag.
Anything else in that folder is reported
and left alone. It then removes every `LAB_` object from the firewall. The ISO library, the seed store and AAP01 (the control
node, kept outside the folder) are never touched. A
rebuild is simply destroy, then create.
