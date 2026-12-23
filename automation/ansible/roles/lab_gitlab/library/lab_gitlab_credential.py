#!/usr/bin/python
"""Ansible module: issue one named GitLab credential, replacing any older one."""

from __future__ import annotations

DOCUMENTATION = r"""
module: lab_gitlab_credential
short_description: Issue a deploy token, project token or runner on a GitLab server
description:
  - GitLab shows a credential once, when it is made, so this module cannot check an old one.
    It always makes a new credential, then revokes every older one of the same name.
  - Call it only when the machine that uses the credential reports that its own no longer works,
    or to renew one that expires.
options:
  url: {description: Base URL of the GitLab server., type: str, required: true}
  token: {description: Access token of an administrator (scope api)., type: str, required: true}
  kind:
    description:
      - deploy_token reads every repository of a group and never expires.
      - project_token may push to one project, and lasts lifetime_days (GitLab allows at most a year).
      - runner is a runner that only serves one project.
    choices: [deploy_token, project_token, runner]
    type: str
    required: true
  target: {description: Group path, or project path for project_token and runner., type: str, required: true}
  name: {description: Name of the credential., type: str, required: true}
  lifetime_days: {description: Days a project_token lasts., type: int, default: 364}
"""

RETURN = r"""
username: {description: User name that goes with the secret (deploy_token only)., type: str, returned: always}
secret: {description: The credential., type: str, returned: always}
"""

from datetime import datetime, timedelta, timezone

from ansible.module_utils.basic import AnsibleModule

try:
    from ansible.module_utils.lab_gitlab_api import GitLab, GitLabError, ref
except ImportError:  # running under pytest, outside Ansible
    from lab_gitlab_api import GitLab, GitLabError, ref

MAINTAINER = 40


def deploy_token(api, params):
    tokens = f"/groups/{ref(params['target'])}/deploy_tokens"
    old = [one["id"] for one in api.list(tokens) if one["name"] == params["name"]]
    new = api.call("POST", tokens, {"name": params["name"], "scopes": ["read_repository"]})
    for number in old:
        api.call("DELETE", f"{tokens}/{number}")
    return new["username"], new["token"]


def project_token(api, params):
    tokens = f"/projects/{ref(params['target'])}/access_tokens"
    old = [one["id"] for one in api.list(tokens, state="active") if one["name"] == params["name"]]
    expires = datetime.now(timezone.utc).date() + timedelta(days=params["lifetime_days"])
    new = api.call("POST", tokens, {"name": params["name"], "scopes": ["write_repository"],
                                    "access_level": MAINTAINER, "expires_at": expires.isoformat()})
    for number in old:
        api.call("DELETE", f"{tokens}/{number}")
    return "", new["token"]


def runner(api, params):
    project = api.call("GET", f"/projects/{ref(params['target'])}")["id"]
    old = [one["id"] for one in api.list(f"/projects/{project}/runners", type="project_type")
           if one["description"] == params["name"]]
    new = api.call("POST", "/user/runners", {"runner_type": "project_type", "project_id": project,
                                             "description": params["name"], "locked": True, "run_untagged": True})
    for number in old:
        api.call("DELETE", f"/runners/{number}")
    return "", new["token"]


KINDS = {"deploy_token": deploy_token, "project_token": project_token, "runner": runner}


def main():
    module = AnsibleModule(
        argument_spec={
            "url": {"type": "str", "required": True},
            "token": {"type": "str", "required": True, "no_log": True},
            "kind": {"type": "str", "required": True, "choices": list(KINDS)},
            "target": {"type": "str", "required": True},
            "name": {"type": "str", "required": True},
            "lifetime_days": {"type": "int", "default": 364},
        },
        supports_check_mode=True,
    )
    if module.check_mode:
        module.exit_json(changed=True, username="", secret="")
    api = GitLab(module.params["url"], module.params["token"])
    try:
        username, secret = KINDS[module.params["kind"]](api, module.params)
    except GitLabError as error:
        module.fail_json(msg=str(error))
    module.exit_json(changed=True, username=username, secret=secret)


if __name__ == "__main__":
    main()
