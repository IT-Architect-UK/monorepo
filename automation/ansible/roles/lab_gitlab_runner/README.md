# lab_gitlab_runner

Installs GitLab Runner on a RHEL 9 server and registers it for one project.

| Entry point | What it does |
|-------------|--------------|
| `install` | The package (release `lab_gitlab_version`), and a check whether GitLab still knows this runner: `lab_gitlab_runner_needs_token` |
| `register` | Registers with `lab_gitlab_runner_token`. An empty token keeps the current registration |

Between the two, the control node makes the token with `lab_gitlab`
`tasks_from: runner_token`, only when one is needed.

Jobs run directly on the server as the `gitlab-runner` user (shell executor).
That is safe here because the runner is locked to the project that copies the
lab code from GitHub, and only administrators can change that project.
