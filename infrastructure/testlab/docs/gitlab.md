# GitLab: lab code, team scripts and the runner

The gitlab phase builds the lab's own **GitLab**, a **runner** that copies this
repository into it from GitHub, and the **team script repositories** whose
content the binary repository serves to builds.

```bash
~/monorepo/infrastructure/testlab/lab.sh gitlab
```

It needs the identity and repositories phases first. Allow about an hour for the
first run. It is idempotent: after a failure, fix the cause and run the same
command again. VMs that already exist are never rebuilt.

```
  GitHub (this repository)          SMEs, signed in with their lab account
        │ main, every 15 minutes          │ commit, merge request
        ▼                                 ▼
  RUNNER01 ───────push──────────► GITLAB01
                                  platform/monorepo   wintel-test, -nonprod, -prod ...
                                                          │ main, every 15 minutes
                                                          ▼
                                                      FILE01 /scripts/Wintel/Test/ ...
                                                          │ HTTPS
                                                          ▼
                                                      builds
```

## What you get

| Server | Default address | OS | Role |
|--------|---------|----|------|
| GITLAB01 | 192.168.8.193 | RHEL 9 | GitLab CE, data on a 100 GB disk |
| RUNNER01 | 192.168.8.194 | RHEL 9 | GitLab Runner, for the copy job only |

Both come from `infrastructure/testlab/data/resource-servers.csv`, sit in the
`TestLab/Resources` VM folder and carry the lab tag.

GitLab is at `https://gitlab.testlab.private`, with a certificate from the lab CA.
`gitlab` is a DNS alias (`lab_gitlab_alias`), so links and clones keep working when
a rebuilt server has another name. Git uses the same address (HTTPS only); SSH is for administration.
The server's firewall accepts HTTPS from the admin networks, the control node,
RUNNER01 and FILE01, and SSH from the admin networks and the control node.
Registration, usage reports, update checks and e-mail are off.

### Groups and repositories

| GitLab group | Repositories | AD group | Access |
|--------------|--------------|----------|--------|
| `platform` | `monorepo` (copy of GitHub), `repo-sync` (the copy job) | `GG-AAP-Developers` | Read |
| `wintel` | `wintel-test`, `wintel-nonprod`, `wintel-prod` | `GG-SME-Wintel` | Edit |
| `linux` | `linux-test`, `linux-nonprod`, `linux-prod` | `GG-SME-Linux` | Edit |
| `apps` | `apps-test`, `apps-nonprod`, `apps-prod` | `GG-SME-Apps` | Edit |

The `main` branch of a `-prod` repository changes only through a merge
request. Pipelines are off in the team repositories, so nothing committed
there can run on the runner.

**Add a team**: add its AD group to `data/ad-groups.csv` and one line to
`data/gitlab-teams.csv`, then run the phase again. Taking a line out stops
the copy to FILE01, but never deletes the team's repositories.

### Who can sign in

Direct members of the AD groups above, with their lab user name and password,
checked over LDAPS. The free edition of GitLab does not read AD groups for
access, so `testlab-gitlab-members.timer` on GITLAB01 does it every 15 minutes:

- a new member of an AD group gets an account and access to the GitLab group
- someone taken out of the AD group, or whose AD account is disabled, loses
  that access; with no group left, their GitLab account is blocked
- if AD cannot be read, nothing changes

`gitlab-admin` is the local administrator, for emergencies. Accounts that do
not come from AD are never touched by the timer.

### Copy from GitHub

The schedule **Copy from GitHub** in `platform/repo-sync` runs on RUNNER01
every 15 minutes and makes `main` in `platform/monorepo` exactly the same as on
GitHub, with the same commit IDs. Change the code on GitHub, never here: the
next copy overwrites it. To copy now, open `platform/repo-sync` and use
**Build > Pipeline schedules**, then the play button.

### Team scripts on the binary repository

`testlab-script-sync.timer` on FILE01 copies `main` of every team repository
every 15 minutes:

`https://repo.testlab.private/scripts/<team>/<environment>/`, for example
`/scripts/Wintel/Test/`.

- A repository is fetched completely before anything is replaced. If that
  fails, the last good copy stays.
- `SOURCE.txt` in each folder names the repository, commit and commit date.
- Symbolic links are left out.
- FILE01 has one token per team, which can only read that team's
  repositories.
- The sync from the NAS never touches this folder, and refuses a seed store
  that has files in a `scripts` folder of its own.

Logs: `journalctl -u testlab-script-sync`. Last result:
`/srv/repo/script-sync-status.json`. To copy now:
`sudo systemctl start testlab-script-sync`, or run **Sync team scripts now** in
Ansible Automation Platform ([aap.md](aap.md)).

## Before the first run

1. **Bitwarden** (project `testlab`): one secret per account, named exactly
   like the account, holding a new long random password. `lab.sh` asks for
   their IDs.

   | Secret | Account |
   |--------|---------|
   | `gitlab-admin` | GitLab's local administrator |
   | `svc-gitlab` | Lab domain account GitLab looks people up with (read only) |

2. **FILE01** must already serve a scripts folder. If it was built before this
   phase existed, run `lab.sh repositories` once more (about 15 minutes).

The run checks this, plus free addresses, datastore space, the DCs and CA01,
before it builds anything.

## Start again from clean

```bash
~/monorepo/infrastructure/testlab/lab.sh destroy gitlab
~/monorepo/infrastructure/testlab/lab.sh gitlab
```

**Team scripts are kept.** The team repositories exist only in this GitLab, so
every run of the phase and every destroy (this one and the whole lab's) first
saves all of them, with their history, branches and tags, to
`~/testlab-backups/gitlab` on the control node. If that fails, the destroy
stops. A new GitLab is filled from the newest copy. Issues and merge request
discussions are not saved.

Each saved repository is a normal Git bundle: `git clone <file>.bundle` opens
it anywhere. The newest 20 copies are kept (`lab_gitlab_backup_keep`).

To destroy a GitLab that no longer answers, and lose what changed since the
last saved copy: `lab.sh destroy gitlab -e lab_gitlab_skip_save=true`.

The destroy removes both VMs, their DNS records, SSH host keys and Red Hat
registrations, and FILE01's tokens. FILE01 keeps serving the scripts it
already has.

If FILE01 is rebuilt on its own (`destroy repositories`), run `lab.sh gitlab`
afterwards: it connects the new FILE01 and gives GitLab a certificate from the
new CA.

## Updates

`lab_gitlab_version` holds the release (19.7) for GitLab and the runner. Every
run installs its newest patch, and nothing else moves it. To go to a newer
release, change that one setting and run the phase again, one step at a time
along [GitLab's upgrade path](https://docs.gitlab.com/update/upgrade_paths/).

## Known limits

- **Test commits**: every run adds a small test script to the first team's
  first repository (`wintel-test`) and deletes it again, which leaves two
  commits in its history.
- **The copy job's token** lasts a year at most (GitLab's own limit). Every run
  of the phase renews it, so run it at least once a year.
- **Copying scripts onto servers** belongs to the server builds phase.
