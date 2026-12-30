# lab_firewall

Manages the test lab's rule groups on an OPNsense firewall through its REST
API: service group and server group aliases, one category per rule group, and
floating allow rules. The design, the safeguards and the one-time API user
setup are in
[infrastructure/testlab/docs/network.md](../../../../infrastructure/testlab/docs/network.md).

## What a run does

| Step | File | Changes the firewall? |
|------|------|-----------------------|
| Check API, sign-in, privileges and rule fields | `tasks/check.yml` | No |
| Save `config.xml` to the control node | `tasks/backup.yml` | No |
| Build the wanted objects from the policy and CSVs | `tasks/plan.yml` | No |
| Add, update and delete `LAB_` objects to match, then reload | `tasks/apply.yml`, `tasks/changes.yml` | Yes (not in `--check`) |
| If any change fails: revert to the configuration from before the run | `tasks/rollback.yml` | Yes, only to undo this run |

The planning and comparison logic is Python, in
`filter_plugins/lab_firewall.py`, with unit tests in `tests/`
(`python3 -m pytest automation/ansible/roles/lab_firewall/tests`).

## Variables

| Variable | Default | Meaning |
|----------|---------|---------|
| `lab_firewall_state` | `present` | `absent` deletes every `LAB_` object |
| `lab_firewall_prefix` | `LAB_` | The fence: only objects with this prefix are managed |
| `lab_firewall_policy_file` | `infrastructure/testlab/data/firewall-policy.yml` | Services, server roles and rule groups |
| `lab_firewall_servers` | `lab_resource_servers`, and the address templates are built at | Servers whose `os` and `role` set group membership |
| `lab_firewall_sequence_start` | `1000` | First rule sequence number |
| `lab_firewall_backup` | `true` | Save `config.xml` before changing anything |

Connection settings (`lab_opnsense_*`) come from the lab inventory.

## Use

```yaml
- hosts: localhost
  roles:
    - role: lab_firewall                 # apply the policy

- hosts: localhost
  tasks:
    - ansible.builtin.include_role:
        name: lab_firewall
      vars:
        lab_firewall_state: absent       # remove every LAB_ object
```
