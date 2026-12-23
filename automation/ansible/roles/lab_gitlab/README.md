# lab_gitlab

GitLab CE for the lab: sign-in with AD accounts, a copy of the lab code from
GitHub, and script repositories for each team. What it builds and how to use it
is in [docs/gitlab.md](../../../../infrastructure/testlab/docs/gitlab.md).

Run the entry points with `include_role` and `tasks_from`, in this order.
`playbooks/testlab/testlab-gitlab.yml` does exactly this.

| Entry point | Runs on | What it does |
|-------------|---------|--------------|
| `install` | GITLAB01 | `gitlab.rb`, the package, `gitlab-ctl reconfigure` when anything changed |
| `access` | GITLAB01 | Names the administrator and sets its password; makes a token for this run (`lab_gitlab_token`) |
| `save_scripts` | control node | Saves every team repository to `lab_gitlab_backup_dir` |
| `content` | control node | Groups, projects, saved scripts back into empty projects, branch rules, the copy job and its token |
| `members` | GITLAB01 | The timer that gives AD group members their access |
| `runner_token`, `script_tokens` | control node | Credentials for RUNNER01 and FILE01, only when theirs no longer work |
| `test_*` | control node, first DC | The end-to-end tests |
| `access_end` | control node | Revokes the run's token |

Entry points on the control node need `lab_gitlab_api_token`.

## Files worth knowing

| File | Purpose |
|------|---------|
| `library/lab_gitlab_content.py` | Module: groups, projects, files, branch rules, variables and schedules. Changes only what differs, never deletes a group or project |
| `library/lab_gitlab_credential.py` | Module: makes a deploy token, project token or runner, then revokes the older one of the same name |
| `files/testlab-gitlab-access.rb` | Administrator account and a one-day token, through `gitlab-rails` |
| `files/testlab-gitlab-members.rb` | Keeps group members in step with AD, using GitLab's own AD connection |
| `files/team-scripts.sh` | Saves and restores the team repositories as Git bundles |

No administrator token is stored anywhere: each run makes one that lasts a day,
and revokes it at the end.

## Settings

Everything a lab would change is `lab_gitlab_*` in
`inventory/testlab/group_vars/all/lab.yml`; teams are rows in
`infrastructure/testlab/data/gitlab-teams.csv`.

## Tests

`pytest automation/ansible/roles/lab_gitlab` needs neither Ansible nor a GitLab
server.
