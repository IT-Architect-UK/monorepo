# Test lab: Windows Server 2025 build platform

A personal home lab that builds and runs a small enterprise-style Windows
server platform on VMware vSphere, end to end, with Ansible:

- an Active Directory forest, `testlab.private` unless you choose another domain
- Red Hat Ansible Automation Platform, GitLab CE, WSUS, a binary repository
  and the lab's own certificate authority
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

The documentation and the comments in the code use the short names, and the default
addresses and domain, because the real ones are yours to choose. `lab.sh names` shows them. How to change any part:
[docs/server-names.md](docs/server-names.md).

## Network

Two networks, each on its own VLAN. The first run asks for both, and for the first
of ten free addresses on each. Every server's address follows from that and its
place in `resource-servers.csv`. With the default answers:

| VLAN | Subnet | Lab range | Holds |
|------|--------|-----------|-------|
| 8, resource | 192.168.8.0/24 | .190 to .199 | DC01, DC02, AAP01, GITLAB01, RUNNER01, WSUS01, FILE01, CA01 |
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
~/monorepo/infrastructure/testlab/lab.sh all     # about three hours
```

It runs every phase in the order below, stops at the first that fails, and ends
with one summary: each phase's result and time, then its own test results.

Each phase is a tag of `playbooks/testlab/testlab-create.yml`, and is
idempotent: after a failure, fix the cause and run the same command again.

| Phase | Tag | What it does | Status |
|-------|-----|--------------|--------|
| Foundation | `foundation` | vCenter folders, the `testlab` tag, the build media folder | Built |
| Sources | `sources` | Checks the ISO library has every ISO the lab needs | Built |
| Network | `network` | `LAB_` rule groups on the OPNsense firewall: [docs/network.md](docs/network.md) | Built |
| Identity | `identity` | testlab.private forest: DC01 and DC02, DNS, OUs, groups, service accounts: [docs/identity.md](docs/identity.md) | Built |
| Repositories | `repositories` | CA01 (lab certificate authority, LDAPS), WSUS01 and FILE01 (binary repository): [docs/repositories.md](docs/repositories.md) | Built |
| GitLab | `gitlab` | GITLAB01 and RUNNER01: a copy of this repository, the team script repositories, and their sync to FILE01: [docs/gitlab.md](docs/gitlab.md) | Built |
| Automation platform | `aap` | Ansible Automation Platform on AAP01 | Planned |
| Templates | `templates` | Windows Server 2025 golden templates (build layers 1 to 3) | Planned |
| Server builds | `servers` | CSV deployment with build layers 4 to 10 | Planned |

## Destroy

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy all
```

It asks for the lab's domain name first. To see what it would delete without
changing anything, add `--check`.

To undo one phase and keep the rest, for example to rebuild step 4 without
touching the DCs: `lab.sh destroy repositories` or `lab.sh destroy gitlab`.

The team script repositories exist only in the lab's GitLab, so a destroy first
saves them to `~/testlab-backups/gitlab` on the control node, and stops if it
cannot. The next GitLab starts from that copy.

Destroy deletes only VMs and templates that are both inside the `TestLab`
VM folder **and** tagged `testlab`, then the empty folders and the tag.
Anything else in that folder is reported and left alone. The Linux servers give
their Red Hat registrations back first, and every `LAB_` object is removed from
the firewall last. The ISO library, the seed store and AAP01 (the control node,
kept outside the folder) are never touched. A rebuild is `lab.sh destroy all`,
then `lab.sh all`.

To remove AAP01 as well, run `testlab.ps1 destroy` or `testlab.sh destroy` on your
own computer instead. It does all of the above, then saves what only AAP01 has
before deleting it.
