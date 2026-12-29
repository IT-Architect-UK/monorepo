# Monitoring: Zabbix

The monitoring phase builds ZABBIX01 and lets [Zabbix](https://www.zabbix.com) 8.0 (the
release with long-term support) watch every server in
[`resource-servers.csv`](../data/resource-servers.csv), itself included. Everything in it is
set up as code: servers, checks, sign-in with lab accounts, and one dashboard that shows
what is up and what is not.

```bash
~/monorepo/infrastructure/testlab/lab.sh monitoring
```

It needs every phase before it. Allow about an hour for the first run, most of it the
Linux installation and its updates. It goes over the firewall policy and the directory, builds
ZABBIX01 and puts an agent on each server. No server is restarted. It is idempotent: after a
failure, fix the cause and run the same command again.

```
  DC01 DC02 CA01 WSUS01 ───┐
  FILE01 GITLAB01 RUNNER01 ├── agents, encrypted, port 10051 ──► ZABBIX01 ◄── HTTPS ── you
  AAP01 ───────────────────┘                                        │
                                                                    │
  the lab's web pages ◄── do they answer, when do certificates end ─┤
  DC01, DC02          ◄── who is signing in? (LDAPS) ───────────────┤
  AAP01               ◄── how did the last jobs end? (read only) ───┘
```

## What you get

Zabbix is at `https://zabbix.testlab.private`, with a certificate from the lab CA. It opens
on the **Lab** dashboard: every server as a tile, green when it reports and red when it
stopped, the open problems, the AAP jobs that failed, the busiest processors, memory and disks, and the dates
on which certificates end.

A server that is in the CSV file but does not report is a problem too, so a server that was
never built, or was forgotten, shows up as well.

Use Zabbix to see how the lab is doing, and [AAP](aap.md) to start jobs and read their output.

### Who can sign in, and what they may do

Everyone signs in with their lab user name and password. The AD group decides:

| AD group | May |
|----------|-----|
| `GG-Zabbix-Admins` | Do everything |
| `GG-AAP-Developers`, `GG-AAP-Viewers`, `GG-SME-*` (`lab_zabbix_viewer_groups`) | See every server and problem, change nothing |

Anyone else is refused. Your personal admin account from the identity phase is in
`GG-Zabbix-Admins`.

`zabbix-admin` is the local administrator, for emergencies. Its password is on AAP01:
`cat ~/.config/testlab/zabbix/admin`.

### What is watched

| Server | Checks |
|--------|--------|
| Every server | Reports at all, processor, memory, disks, network, clock, restarts, and the services of its operating system |
| DC01, DC02 | Replication, DNS for the lab and for the internet, SYSVOL, the LDAPS certificate |
| CA01 | The CA's own certificate, and its revocation list: renewed in time, and there to download |
| WSUS01 | Answers, last synchronisation, servers that stopped reporting or could not install an update, its certificate |
| FILE01 | SFTPGo, the seed store copy, the team script copy, its certificate |
| GITLAB01 | GitLab's own health report, its sign-in page, the copy from GitHub, its certificate |
| RUNNER01 | The runner's service |
| AAP01 | The platform answers, the last result of every job, its certificate |
| ZABBIX01 | Zabbix's own health, its database and web page, its certificate |

A certificate becomes a problem 21 days before its end (`lab_zabbix_certificate_days`).

Zabbix's own templates do the operating systems and the certificates. The lab's checks
for what those lack, all named *TestLab*, are in
[`roles/lab_zabbix/files/templates`](../../../automation/ansible/roles/lab_zabbix/files/templates).
Some problems that are normal here, such as a Windows that is not activated, are switched
off (`lab_zabbix_quiet_triggers` in the role's defaults).

## How it is kept apart

- **Agents only call out.** Each sends its results to ZABBIX01, which cannot connect to it, so
  no server opens a port for monitoring. Zabbix cannot run commands on them either.
- **A key for each server.** The lab makes up a key of its own for every agent's encrypted
  connection. They are in `~/.config/testlab/zabbix` on AAP01, with the other passwords the
  phase made up. Nothing goes into Bitwarden.
- **SELinux stays on.** On the Linux servers it limits the agent to what the checks need
  ([which rights, and why](../../../automation/ansible/roles/lab_zabbix_agent/README.md#selinux)).
- **One account that can only read.** `svc-zabbix` looks people up in AD and reads job
  results in AAP.

Problems start no jobs, and nothing leaves the lab.

## Settings

All are `lab_zabbix_*` in `lab.yml`. Change them in `local.yml` and run the phase again.

| Setting | Default | What it does |
|---------|---------|--------------|
| `lab_zabbix_mail_server`, `lab_zabbix_mail_to` | empty | Every problem, and its end, is sent to this address through this mail server. Empty sends none |
| `lab_zabbix_certificate_days` | 21 | When an ending certificate becomes a problem |
| `lab_zabbix_history_days`, `lab_zabbix_trends_days` | 31, 365 | How long measurements, and their hourly averages, are kept |
| `lab_zabbix_viewer_groups` | see above | Who may look |

Servers and checks come from the code, so change them there. What you add in the web page
yourself is left alone, but a rebuild does not bring it back.

## After you rebuild a server

Its agent is gone with the old disk, and Zabbix reports it as down. Run `lab.sh monitoring`
again to give it a new one. `lab.sh all` does so by itself, as its last phase.

A server that a phase destroyed for good stays a problem until its row is taken out of
`resource-servers.csv` and the phase is run again.

## What the run tests

Each run makes three temporary AD accounts and deletes them again. The summary shows:

- the web page answers with the lab's certificate
- every server reports
- every check gives an answer, on every server
- a problem made on purpose shows up, and goes away again
- an administrator gets everything, a viewer sees every server, and an account in none of the
  groups cannot sign in

## Start again from clean

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy monitoring
~/monorepo/infrastructure/testlab/lab.sh monitoring
```

The destroy takes the agent off every server and deletes ZABBIX01, its DNS records,
`svc-zabbix` and the keys. **The measurements go too.** `lab.sh destroy all` does the same.

## Updates

Every run of the phase installs the newest patch of `lab_zabbix_version` on ZABBIX01. The
other Linux agents are updated with the rest of their server. The Windows agent is `lab_zabbix_agent_version`, an exact release that you
change yourself, from [Zabbix's download page](https://www.zabbix.com/download_agents).

## When something fails

| Look at | For |
|---------|-----|
| `~/testlab-logs/` | The run, and its summary |
| **Monitoring > Problems** in Zabbix | What is wrong now |
| `/var/log/zabbix/zabbix_server.log` on ZABBIX01 | The server |
| `/var/log/zabbix/zabbix_agent2.log` on a Linux server | Its agent |
| `C:\ProgramData\TestLab\Zabbix` on a Windows server | Its agent's log, and the check scripts |
