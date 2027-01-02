# Test lab playbooks

Playbooks that create, check and destroy the personal test lab. The lab's own
README, [infrastructure/testlab/README.md](../../../../infrastructure/testlab/README.md),
explains the design, the phases and the one-time setup.

Run everything from `automation/ansible` with the lab inventory:

```bash
ansible-playbook -i inventory/testlab playbooks/testlab/<playbook>.yml
```

| Playbook | What it does |
|----------|--------------|
| `testlab-create.yml` | Every phase in order (tagged by phase, idempotent). `lab.sh all` runs them one by one and ends with one summary |
| `testlab-destroy.yml` | Removes the whole lab except the control node: saves the team repositories, takes AAP and the monitoring agent off the control node, gives back the Red Hat registrations, then removes lab VMs, templates, build media, folders and tag (never the ISO library) and every `LAB_` firewall object. `lab.sh destroy all` asks for the confirmation it needs; add `--check` to preview |
| `testlab-destroy-repositories.yml` | Undoes only the repositories phase (CA01, WSUS01, FILE01 and their objects in AD and on the DCs), keeping the DCs. Needs `-e confirm_destroy=testlab.private`; `lab.sh destroy repositories` asks for it |
| `testlab-destroy-gitlab.yml` | Undoes only the gitlab phase (GITLAB01, RUNNER01 and their records), after saving the team repositories. `lab.sh destroy gitlab` asks for the confirmation it needs |
| `testlab-destroy-aap.yml` | Undoes only the aap phase: Ansible Automation Platform, its account and its disk, but not the control node. `lab.sh destroy aap` asks for the confirmation it needs |
| `testlab-destroy-monitoring.yml` | Undoes only the monitoring phase: ZABBIX01, its records and the agent on every server. `lab.sh destroy monitoring` asks for the confirmation it needs |
| `testlab-destroy-templates.yml` | Undoes only the templates phase: the golden templates and anything a failed build left behind. `lab.sh destroy templates` asks for the confirmation it needs |
| `testlab-remove-aap.yml` | Takes AAP off the control node; both destroys that touch it run it |
| `testlab-destroy-registrations.yml` | Removes registrations of servers that no longer exist from the Red Hat account, keeping those in use. `lab.sh destroy registrations`; add `--check` to only list them |
| `testlab-save-scripts.yml` | Saves the team repositories to the control node; both destroys that touch GitLab run it first |
| `testlab-names.yml` | Works out every server name and says what is wrong if one cannot be used. Changes nothing; `lab.sh names` shows the result |
| `testlab-foundation.yml` | vCenter folders, the `testlab` tag, the build media folder |
| `check-sources.yml` | Checks every ISO the lab needs is in the ISO library on the datastore |
| `testlab-network.yml` | `LAB_` rule groups on the OPNsense firewall (`--check` to preview) |
| `testlab-identity.yml` | The testlab.private forest: builds DC01 and DC02 from the ISO, then DNS, site, OUs, groups and service accounts, and health checks with a short summary |
| `testlab-repositories.yml` | CA01 (enterprise root CA, LDAPS on the DCs), WSUS01 (WSUS over HTTPS and its client GPO) and FILE01 (RHEL 9 binary repository with the seed sync), then end-to-end tests and a short summary |
| `testlab-gitlab.yml` | GITLAB01 (GitLab CE with AD sign-in, team repositories), RUNNER01 (copies this repository from GitHub) and FILE01's team script sync, then end-to-end tests and a short summary |
| `testlab-aap.yml` | Ansible Automation Platform on AAP01: download, installation, sign-in with AD accounts, teams, permissions and job templates, then end-to-end tests and a short summary |
| `testlab-monitoring.yml` | ZABBIX01 (Zabbix with AD sign-in and a dashboard) and an agent on every server, then end-to-end tests and a short summary |
| `testlab-templates.yml` | The Windows Server 2025 golden template: installed from the ISO, Sysprep, then tested on a server made from it before it is released |
| `testlab-ipv6.yml` | Turns IPv6 off, or back on, on the servers that already exist (`lab_disable_ipv6`), restarting the Windows ones one at a time. Not part of a build: `lab.sh ipv6` |
| `testlab-vpn.yml` | The optional WireGuard VPN on the firewall, and its access to the Linux servers: `testlab.ps1 vpn`, or `lab.sh vpn`. `testlab-destroy-vpn.yml` removes it, and destroying the lab does not |

The playbooks in `jobs/` are not run from here: they are the job templates in Ansible
Automation Platform ([aap.md](../../../../infrastructure/testlab/docs/aap.md)).

Server names come from the naming standard ([server-names.md](../../../../infrastructure/testlab/docs/server-names.md));
this page uses their short names. `filter_plugins/lab_naming.py` works them out, and
`pytest automation/ansible/playbooks/testlab` tests it.

All settings come from `inventory/testlab/group_vars/all/lab.yml`, overridden
by your git-ignored `local.yml`. Passwords come from Bitwarden Secrets Manager
(`infrastructure/testlab/docs/secrets.md`); set `BWS_ACCESS_TOKEN` before
running anything. Each playbook starts with the `lab_preflight` role, which
stops with instructions if something is missing.
