# Test lab: Windows Server 2025 build platform

A personal home lab that builds and runs a small enterprise-style Windows
server platform on VMware vSphere, end to end, with Ansible:

- an Active Directory forest, `testlab.private` unless you choose another domain
- Red Hat Ansible Automation Platform, GitLab CE, WSUS, a binary repository
  and the lab's own certificate authority
- Zabbix, which watches all of them and shows what is up on one page
- Windows Server 2025 golden templates built from the ISO
- servers deployed from a CSV file and layered with domain join, CIS-based
  GPO hardening, branding, updates, packages and build verification tests

The whole lab can be **created and destroyed with one command each**. Every
name, address and file location is a variable, and nothing licensed or private
is ever stored in this repository.

## What you need, and what this does not support

This builds one kind of lab. It does not try to fit every hypervisor, firewall
or network. Check this list before you start: if a line under "Fixed" does not
match what you have, the lab will not work without changing the code. How to set
each item up, step by step: [docs/phase-0-prerequisites.md](docs/phase-0-prerequisites.md).

### Fixed

| Part | What the lab needs |
|------|--------------------|
| Hypervisor | VMware vCenter managing the ESXi host. All the VMs run on one host |
| vCenter account | One that may make folders, tags and VMs anywhere in the datacenter. Only the Administrator role has been tested |
| Capacity | 24 virtual CPUs, 76 GB of memory and 1,380 GB of disk for the nine servers. The disks are thin, so they start much smaller: a new lab needs 500 GB free on one datastore. The phases still marked as planned below will add to this |
| Firewall | OPNsense, as the router of both networks, with the firewall API of version 26. The lab adds rules of its own, all named `LAB_`, and never touches yours |
| Networks | Two IPv4 networks, each with its own VLAN and port group. Each is a /24, /16 or /8, and they do not overlap |
| Addresses | Ten free in a row on each network, outside any DHCP range. Every server has a fixed address |
| Time | The router answers NTP on the shared servers' network, as OPNsense does unless you turn it off |
| Domain | A new Active Directory domain. It never joins or changes one that you have |
| Passwords | Bitwarden Secrets Manager (the free plan is enough) |
| Linux | The RHEL 9 DVD, and a Red Hat subscription with an activation key for five servers. The subscription must include Ansible Automation Platform |
| Windows | Windows Server 2025 volume licence media. Without a key of your own, Windows runs unactivated |
| Seed store | A file server outside the lab, such as a NAS, that the lab may read |
| Internet | The lab reaches Red Hat, GitHub, GitLab, PyPI, Docker Hub, Zabbix, Bitwarden and Microsoft Update directly, with no proxy |
| Your computer | Windows, Linux or macOS, able to reach the internet, vCenter on port 443 and the control node on port 22 |

One thing is done by hand, and only if you want to open the lab's servers by name
from the rest of your network: forward the lab's domain to its DCs on your DNS server
([docs/identity.md](docs/identity.md)).

### Yours to choose

The first run asks for these: company prefix, domain, vCenter names, port groups, both
networks and their addresses, ISO files, DNS servers, how the seed store is read (SFTP,
SMB or HTTPS), and the networks you manage the lab from.

Everything else in `lab.yml` can be changed in `local.yml`: server sizes, the parts of a
server name, language and time zone, the Windows edition and product key.

### Not supported

- Any other hypervisor: Hyper-V, Proxmox, VMware Workstation, or ESXi without vCenter
- Any other firewall or router, or a network with no router of its own
- One network for everything, IPv6 (it is turned off on every server), or servers with DHCP addresses
- An internet connection through a proxy, or none
- A different Linux for the lab's servers, or an existing domain, WSUS or GitLab

### What has been tested

One lab, the author's: vCenter and ESXi 8, one host, standard switches, OPNsense 26.7,
/24 networks, volume licence media and a Synology NAS over SFTP. The code allows for these
too, but nobody has run them:

- another version of vSphere or OPNsense, distributed switches, several hosts
- /16 and /8 networks
- a seed store over SMB or HTTPS
- starting the build from Linux or macOS (only from Windows)
- the Windows evaluation ISO. It names its editions differently, so it also needs
  `lab_ad_dc_image_name` and `lab_windows_product_key` in `local.yml`

### What is checked for you

`testlab.ps1 check` or `testlab.sh check` changes nothing, and lists everything it finds
missing at once.

| Checked before anything is built | Only found out later |
|----------------------------------|----------------------|
| vCenter sign-in, ESXi host, port groups, free disk space | That each port group's VLAN reaches the router |
| Both ISO files are there | That the ISO files hold the right edition |
| Every Bitwarden secret can be read | That the Red Hat activation key and API token work |
| No VM in vCenter uses the addresses you give | Other machines on those addresses |
| OPNsense's API user and rule settings, if your computer can reach it | The seed store's sign-in, before the first server that uses it |
| A note if vSphere is a version nobody has tested, or the host is short of memory | Internet access from the lab |

## How it fits together

| Piece | Where |
|-------|-------|
| Lab settings (one file) | `automation/ansible/inventory/testlab/group_vars/all/lab.yml` |
| Your real values | `local.yml` next to it (git ignores it) |
| Passwords | Bitwarden Secrets Manager, read at run time: [docs/secrets.md](docs/secrets.md) |
| Playbooks | `automation/ansible/playbooks/testlab/` |
| Roles | `automation/ansible/roles/lab_*` |
| Shared servers: role, number, place in the address range, size | `infrastructure/testlab/data/resource-servers.csv` |
| Server names, from a standard you can change | `lab_naming_*` in `lab.yml`: [docs/server-names.md](docs/server-names.md) |
| Firewall policy (service, server and rule groups) | `infrastructure/testlab/data/firewall-policy.yml`: [docs/network.md](docs/network.md) |
| Source files (ISOs, GPOs, installers) | The ISO library and the seed store, outside the lab: [docs/source-files.md](docs/source-files.md) |
| One-time setup | [docs/phase-0-prerequisites.md](docs/phase-0-prerequisites.md) |
| Launcher (builds or removes everything from your own computer) | [launcher/README.md](launcher/README.md) |
| Control node (AAP01, built first) | [aap01/README.md](aap01/README.md) |

## Server names

Every name is worked out from a standard: company prefix, server type,
environment, role and number. The first run asks for your prefix:

| Short name in these pages | Real name with the default prefix |
|---------------------------|-----------------------------------|
| DC01, DC02 | ITAMWNDC01, ITAMWNDC02 |
| AAP01 | ITALXNAAP01 |
| GITLAB01, RUNNER01 | ITALXNGITLAB01, ITALXNRUNNER01 |
| WSUS01, FILE01, CA01 | ITAMWNWSUS01, ITALXNFILE01, ITAMWNCA01 |
| ZABBIX01 | ITALXNZABBIX01 |

The documentation and the comments in the code use the short names, and the default
addresses and domain, because the real ones are yours to choose. `lab.sh names` shows them. How to change any part:
[docs/server-names.md](docs/server-names.md).

## Network

Two networks, each on its own VLAN. The first run asks for both, and for the first
of ten free addresses on each. Every server's address follows from that and its
place in `resource-servers.csv`. With the default answers:

| VLAN | Subnet | Lab range | Holds |
|------|--------|-----------|-------|
| 8, resource | 192.168.8.0/24 | .190 to .199 | DC01, DC02, AAP01, GITLAB01, RUNNER01, WSUS01, FILE01, CA01, ZABBIX01 |
| 9, servers | 192.168.9.0/24 | .190 to .199 | Servers deployed from templates, template builds |

## Create

From nothing but vCenter and the [prerequisites](docs/phase-0-prerequisites.md),
with one command on your own computer:

```powershell
powershell -ExecutionPolicy Bypass -File .\infrastructure\testlab\testlab.ps1 build   # Windows
```

```bash
./infrastructure/testlab/testlab.sh build                                            # Linux, macOS
```

It asks for your settings once, checks that everything the lab needs is there,
builds the control node (AAP01) and has it build the rest. How it works, and what
it keeps where: [launcher/README.md](launcher/README.md).

The rest of this page is about [`lab.sh`](lab.sh), which runs on the control node.

One phase at a time, with one command on the control node:

```bash
~/monorepo/infrastructure/testlab/lab.sh <phase>      # e.g. identity
```

[`lab.sh`](lab.sh) pulls the latest code, updates the control node's Python
packages and Ansible collections when their lists change, asks for your
company prefix and any Bitwarden secret ID the phase needs that `local.yml` lacks
(and saves them),
runs the phase with a full log in `~/testlab-logs/`, and ends with a short
summary to read or share. Extra options go to `ansible-playbook`, e.g.
`lab.sh network --check`.

Long steps show that they are still working. Package updates and installs name
the package and how many are done, and every other step says once a minute
which servers it is waiting for:

```
    GITLAB01    3m 20s  Upgrading : glibc-common-2.34-270.el9.x86_64 120/490
    ... still running after 4m: DC02
```

A package update that shows nothing new for 20 minutes is stopped, and the run
fails with the last thing it said (`lab_progress_stall_minutes` in `lab.yml`).

A run does not depend on your connection. Closing the window or Ctrl+C only
stops showing it. Signed in to the control node from any computer:

```bash
~/monorepo/infrastructure/testlab/lab.sh watch   # the current run, or the last one's summary
~/monorepo/infrastructure/testlab/lab.sh stop    # end the current run
```

Only one run at a time can be started.

Or every phase:

```bash
~/monorepo/infrastructure/testlab/lab.sh all     # about five and a half hours
```

It runs every phase in the order below, stops at the first that fails, and ends
with one summary: each phase's result and time, then its own test results. The groups,
accounts and DNS records are gone over once, in the identity phase; a phase run on its
own brings them up to date first.

To add or change one part of a lab that is already there, run only its phase. It checks
that the servers it depends on are up, and leaves the other phases alone. `all` is for
building from nothing, or for a full check.

After a failure, fix the cause and run `lab.sh all` again: it starts at the phase that
failed and leaves the ones that passed alone. A phase destroyed since then is built again
too. If a fix also changes a phase that had passed, run that phase, or go over everything
with `lab.sh all --full`.

Each phase is a tag of `playbooks/testlab/testlab-create.yml`, and is
idempotent: running it again changes only what is not yet as it should be.

| Phase | Tag | What it does | Status |
|-------|-----|--------------|--------|
| Foundation | `foundation` | vCenter folders, the `testlab` tag, the build media folder | Built |
| Sources | `sources` | Checks the ISO library has every ISO the lab needs | Built |
| Network | `network` | `LAB_` rule groups on the OPNsense firewall: [docs/network.md](docs/network.md) | Built |
| Identity | `identity` | testlab.private forest: DC01 and DC02, DNS, OUs, groups, service accounts: [docs/identity.md](docs/identity.md) | Built |
| Repositories | `repositories` | CA01 (lab certificate authority, LDAPS), WSUS01 and FILE01 (binary repository): [docs/repositories.md](docs/repositories.md) | Built |
| GitLab | `gitlab` | GITLAB01 and RUNNER01: a copy of this repository, the team script repositories, and their sync to FILE01: [docs/gitlab.md](docs/gitlab.md) | Built |
| Automation platform | `aap` | Ansible Automation Platform on AAP01: web page, sign-in with lab accounts, teams and the first jobs: [docs/aap.md](docs/aap.md) | Built |
| Monitoring | `monitoring` | ZABBIX01: Zabbix, an agent on every server, sign-in with lab accounts and one dashboard: [docs/monitoring.md](docs/monitoring.md) | Built |
| Golden template | `templates` | A near-stock Windows Server 2025 template (build layers 1 to 3), tested on a clone before it is released: [docs/templates.md](docs/templates.md) | Built |
| Server builds | `servers` | CSV deployment with build layers 4 to 10 | Planned |

## IPv6

Every server is built with IPv6 off, set by `lab_disable_ipv6` in `lab.yml`. Servers
built before that, or after you change the setting in `local.yml`, get it with:

```bash
~/monorepo/infrastructure/testlab/lab.sh ipv6     # add --check to only preview
```

It touches nothing else. The Linux servers are not interrupted. Windows reads the
setting only when it starts, so the Windows servers that need it are restarted, one
at a time, the DCs last. After each DC the Active Directory health checks run. A DC
that fails them gets IPv6 back, and the run stops before the next DC. To undo it everywhere,
set `lab_disable_ipv6: false` in `local.yml` and run it again.

Microsoft [advises against](https://learn.microsoft.com/troubleshoot/windows-server/networking/configure-ipv6-in-windows)
turning IPv6 off on Windows, because some components may need it. This lab does it
anyway, checks what it relies on, and can go back.

## Remote access

An optional WireGuard VPN on the OPNsense firewall reaches the lab from anywhere:
`testlab.ps1 vpn` on a Windows laptop sets it up. See
[docs/remote-access.md](docs/remote-access.md).

## Destroy

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy all
```

It asks for the lab's domain name first. To see what it would delete without
changing anything, add `--check`.

To undo one phase and keep the rest, for example to rebuild step 4 without
touching the DCs: `lab.sh destroy repositories`, `lab.sh destroy gitlab`,
`lab.sh destroy aap`, `lab.sh destroy monitoring` or `lab.sh destroy templates`. A server that was built again
needs a new monitoring agent: run `lab.sh monitoring` after its own phase.

Each destroy also removes its servers from your Red Hat account. To clear older
leftovers, list them with `lab.sh destroy registrations --check`, then run it without
`--check`. It keeps the registration of every current server, and never touches systems
outside the lab's domain.

The team script repositories exist only in the lab's GitLab, so a destroy first
saves them to `~/testlab-backups/gitlab` on the control node, and stops if it
cannot. The next GitLab starts from that copy.

Destroy deletes only VMs and templates that are both inside the `TestLab`
VM folder **and** tagged `testlab`, then the empty folders and the tag.
Anything else in that folder is reported and left alone. The Linux servers give
their Red Hat registrations back first (any that cannot are removed through Red Hat's
API, if you saved its token), and every `LAB_` object is removed from
the firewall last. The ISO library and the seed store are never touched. AAP01 (the
control node, kept outside the folder) stays, and only loses its monitoring agent and
Ansible Automation Platform with its disk. A rebuild is `lab.sh destroy all`,
then `lab.sh all`.

To remove AAP01 as well, run `testlab.ps1 destroy` or `testlab.sh destroy` on your
own computer instead. It does all of the above, then saves what only AAP01 has
before deleting it.
