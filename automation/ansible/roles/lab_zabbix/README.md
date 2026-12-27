# lab_zabbix

[Zabbix](https://www.zabbix.com) on a RHEL 9 server, set up as code: database, server, web
pages, what is watched, sign-in with AD accounts and one dashboard. What it gives you and
how to use it is in [docs/monitoring.md](../../../../infrastructure/testlab/docs/monitoring.md).

Run the entry points with `include_role` and `tasks_from`, in this order.
`playbooks/testlab/testlab-monitoring.yml` does exactly this.

| Entry point | Runs on | What it does |
|-------------|---------|--------------|
| `service_account` | first DC | The account Zabbix looks people up with, and reads job results in AAP with |
| `install` | monitoring server, as root | PostgreSQL, the Zabbix server and its web pages |
| `configure` | control node | Everything inside Zabbix, through its API: `sign_in`, `templates`, `hosts`, `access`, `settings`, `dashboard` |
| `test_server`, `test_accounts`, `test_people` | control node, first DC | The end-to-end tests, with temporary AD accounts |
| `remove_accounts` | first DC | Deletes the accounts again |

The agents are a role of their own: [lab_zabbix_agent](../lab_zabbix_agent/README.md).

## What is watched

`defaults/main.yml` says which checks each server gets: `lab_zabbix_os_checks` by operating
system, `lab_zabbix_role_checks` by the server's role in `resource-servers.csv`. To watch a
new role, add it there. To watch something new, add a template to `files/templates`, in the
YAML that Zabbix exports.

| Template | Watches |
|----------|---------|
| `services` | The systemd services a Linux server is there for, and any that failed |
| `disks` | The fullest disk, for the dashboard |
| `domain-controller`, `certificate-authority`, `wsus` | The answer of a check script on the server |
| `binary-repository`, `gitlab` | Web page, health, and the age of the last copy |
| `automation-platform` | Web page, and the last result of every AAP job |
| `self-test` | Nothing: the tests use it to make a problem on purpose |

## Two collections, two addresses

`zabbix.zabbix` (certified by Red Hat) manages the servers, and `community.zabbix` the
installation and sign-in. Each brings a connection plugin of its own for Zabbix's API, and
Ansible keeps one open connection for each host name. If both used the same name, the second
would get the first one's connection and fail with *Method not found*. So one uses
`zabbix.testlab.private` and the other the server's real name. `api.yml` makes the calls that neither
collection covers.

## Settings

Everything a lab would change is `lab_zabbix_*` in
`inventory/testlab/group_vars/all/lab.yml`.
