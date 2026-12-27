# lab_zabbix_agent

Zabbix agent 2 on Windows and RHEL. It sends its results to the monitoring server over an
encrypted connection, with a key of its own for each server. It opens no port, and runs no
commands for anyone.

| Entry point | Runs on | What it does |
|-------------|---------|--------------|
| `windows_download` | control node | Gets the Windows installer |
| `windows` | Windows server | The agent, its key, and the check script of the server's role (`lab_zabbix_agent_role`) |
| `linux` | RHEL server, as root | The agent and its key |
| `windows_remove`, `linux_remove` | either | The way back |

RHEL uses the `zabbix.zabbix` collection. That has no Windows agent, so the lab installs it
with steps of its own.

## Check scripts

| File | Role | What it asks |
|------|------|--------------|
| `domain-controller.ps1` | `domain_controller` | Replication, DNS and SYSVOL |
| `certificate-authority.ps1` | `certificate_authority` | When the CA certificate and the revocation list end |
| `wsus.ps1` | `wsus` | Last synchronisation, and the servers that use it |

Each prints one line of JSON, changes nothing, and says in `message` what it could not find
out. The templates in [lab_zabbix](../lab_zabbix/README.md) read it. They are kept in a folder that only
administrators can open.

## Settings

The server, its version and the keys are `lab_zabbix_*` in
`inventory/testlab/group_vars/all/lab.yml`. The Windows agent is one exact release,
`lab_zabbix_agent_version`, because Zabbix has no address for "the newest".
