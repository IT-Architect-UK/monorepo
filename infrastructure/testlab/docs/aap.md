# Ansible Automation Platform: web page, teams and jobs

The aap phase installs Red Hat's **Ansible Automation Platform** (AAP) on AAP01, the
control node, and sets it up as code: sign-in with lab accounts, teams from AD groups,
the lab code from GitLab, and the first two jobs.

```bash
~/monorepo/infrastructure/testlab/lab.sh aap
```

It needs the identity, repositories and gitlab phases first. Allow about an hour and a
half for the first run, most of it Red Hat's installer. It is idempotent: after a
failure, fix the cause and run the same command again. When nothing has changed, the
installer is skipped.

```
  Red Hat ──► setup bundle + subscription ──► seed store ──► FILE01
              (only when FILE01 lacks them)                    │
                                                               ▼
  you, signed in with a lab account ──── HTTPS ────────────► AAP01
                                                               │ AAP, in containers
                 DC01, DC02 ◄── who is this? (LDAPS) ──────────┤
                 GITLAB01   ◄── lab code, before every job ────┤
                 FILE01 ... ◄── jobs ──────────────────────────┘
```

## What you get

AAP is at `https://aap.testlab.private`, with a certificate from the lab CA. `aap` is a
DNS alias (`lab_aap_alias`), so links keep working when AAP01 gets another name.

It shares AAP01 with the command line lab, but is kept apart from it:

| What | Where |
|------|-------|
| Linux account | `aap`: no password, no key, and sudo only while the installer runs. It cannot read the admin account's Bitwarden token |
| Files | A disk of its own (150 GB, thin), mounted at `/srv/aap` |
| Passwords the lab made up | `~/.config/testlab/aap` of the admin account |

AAP01 needs 20 GB of memory for this. One built by an earlier version has 16 GB:
[the launcher's `build`](../launcher/README.md) shuts it down, adds the rest and carries on.

From this phase on, AAP01 asks the domain controllers for names, and the DNS server
outside the lab only when they do not answer. Some DNS servers add an IPv6 address of
their own to every name (DNS64). AAP's gateway proxy would use it, and never get further.

### Who can sign in, and what they may do

Everyone signs in with their lab user name and password. Their AD groups are read at
every sign-in, so a change counts from the next one:

| AD group | Team in AAP | May |
|----------|-------------|-----|
| `GG-AAP-Admins` | | Do everything |
| `GG-AAP-Developers` | Build Developers | Change and run everything in the *Server Build* organization |
| `GG-AAP-Viewers` | Build Viewers | See everything in it, run nothing |
| `GG-SME-Wintel` | Wintel Experts | Run the job templates that name the team, and see nothing else |
| `GG-SME-Linux` | Linux Experts | The same |
| `GG-SME-Apps` | Application Experts | The same |

AAP does not let a team hold the role of organization administrator, so each developer
gets it personally at sign-in, and loses it at the next sign-in after leaving the group.

Anyone else is refused. Your personal admin account from the identity phase is in
`GG-AAP-Admins`.

`aap-admin` is the local administrator, for emergencies. Its
password is on AAP01: `cat ~/.config/testlab/aap/admin`.

### Jobs

| Job template | What it does | When | Who may run it |
|--------------|--------------|------|----------------|
| Lab health check | Tries every server and web page, and lists what is down | Every day at 06:00 | Administrators, developers |
| Sync team scripts now | Copies the team scripts from GitLab to FILE01 without waiting for the timer | On demand | The three expert teams too |

A job runs a playbook from `automation/ansible/playbooks/testlab/jobs` as it is in the
lab's GitLab at that moment, so a change on GitHub counts once GitLab has copied it.

**Add a job**: put its playbook in that folder, add it to `lab_aap_job_templates` in
`lab.yml`, and run the phase again. **Add a team**: add its AD group to
`data/ad-groups.csv` and a line to `lab_aap_teams`.

Teams and permissions come from `lab.yml`, so change them there. Whatever you add in
the web page yourself is left alone, but a rebuild does not bring it back.

## Before the first run

A Red Hat account with a subscription that includes AAP. The free
[Developer Subscription for Individuals](https://developers.redhat.com/products/ansible/overview)
should do, but has not been tried yet. Then one secret:

1. Open [access.redhat.com/management/api](https://access.redhat.com/management/api) and
   choose **Generate token**.
2. Save it in Bitwarden (project `testlab`) as `redhat-offline-token`. `lab.sh` asks for
   its ID; the launcher finds it by name.

The token acts as you in Red Hat's subscription service, so it stays on the control node
and AAP never gets it. It lapses after 30 days without use. A lapsed one matters only when
the lab needs it, and the run then says so.

### The two files

| File | What it is |
|------|------------|
| `ansible-automation-platform-containerized-setup-bundle-...tar.gz` | The installer with every container image (3.7 GB), checked against the SHA-256 in `lab.yml` |
| `testlab-aap-manifest.zip` | The subscription. The lab makes a manifest of that name in your Red Hat account, puts the subscription in it and exports it |

They are kept in `packages/redhat/aap` on the seed store, so a rebuild does not download
them again. That needs a seed account that may write. With a read-only one the phase
still works, but every rebuild downloads them, unless you put them there yourself and
[update the manifest](source-files.md#the-checksum-manifest).

A subscription manifest that ends within 14 days is replaced by the next run.

## What the run tests

Each run makes four temporary AD accounts and deletes them again. The summary shows:

- the web page answers with the lab's certificate, and the subscription is valid
- AAP has the same commit of the lab code as GitLab
- the health check job succeeds
- AAP accepted the role of every team; it lists all it refused, with its reasons
- an expert sees only their own template and can run it; a viewer sees all and is refused
  when running one; a developer can change all of them; an account in none of the groups
  cannot sign in

## Start again from clean

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy aap
~/monorepo/infrastructure/testlab/lab.sh aap
```

The destroy runs Red Hat's uninstaller, then deletes the `aap` account, its disk, its
passwords and what it had elsewhere in the lab. AAP01 itself stays. **Job history goes
too**: it is only in AAP. `lab.sh destroy all` does the same.

## Updates

`lab_aap_bundle` and `lab_aap_bundle_sha256` in `lab.yml` hold the release. Change both,
from [Red Hat's download page](https://access.redhat.com/downloads/content/480), and run
the phase again. A restart of AAP01 needs nothing: AAP starts with it.

## When something fails

| Look at | For |
|---------|-----|
| `~/testlab-logs/` | The run, and its summary |
| `sudo less /srv/aap/aap/installer.log` | Everything Red Hat's installer did |
| **Automation Execution > Jobs** in AAP | The output of each job |
