# lab_aap

Red Hat Ansible Automation Platform on the lab's control node, set up as code: sign-in
with AD accounts, teams, permissions, the lab code from GitLab and job templates. What it
builds and how to use it is in [docs/aap.md](../../../../infrastructure/testlab/docs/aap.md).

Run the entry points with `include_role` and `tasks_from`, in this order.
`playbooks/testlab/testlab-aap.yml` does exactly this.

| Entry point | Runs on | What it does |
|-------------|---------|--------------|
| `ldap_account` | first DC | The account AAP looks people up with |
| `disk`, `account` | control node, as root | AAP's own disk and Linux account |
| `files` | control node | The setup bundle and the subscription manifest: from the binary repository, or else from Red Hat |
| `sync_key`, `sync_account` | control node, binary repository | The key and the account the script sync job signs in with |
| `install` | control node, as root | Red Hat's installer, only when something it reads has changed |
| `git_token` | control node | Read-only GitLab token for the lab code |
| `configure` | control node | Everything inside AAP, through its API |
| `test_server`, `test_accounts`, `test_people` | control node, first DC | The end-to-end tests, with temporary AD accounts |
| `remove`, `git_token_revoke` | control node | The way back |

The control node appears twice in the run: as `localhost`, the admin user, and as a host
of its own that becomes root and uses the system's Python.

## Files worth knowing

| File | Purpose |
|------|---------|
| `library/lab_redhat_bundle.py` | Module: downloads a file from Red Hat by its SHA-256 |
| `library/lab_redhat_manifest.py` | Module: makes and downloads a subscription manifest, and keeps a good one |
| `templates/inventory.ini.j2` | What Red Hat's installer builds |

Both modules use `playbooks/testlab/module_utils/lab_redhat_api.py`, a small client for
Red Hat's subscription API.

## Settings

Everything a lab would change is `lab_aap_*` in
`inventory/testlab/group_vars/all/lab.yml`. The job templates' playbooks are in
`playbooks/testlab/jobs`.

## Tests

`pytest automation/ansible/roles/lab_aap` needs neither Ansible nor Red Hat.
