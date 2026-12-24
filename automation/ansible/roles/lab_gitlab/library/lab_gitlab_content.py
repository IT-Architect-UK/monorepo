#!/usr/bin/python
"""Ansible module: groups, projects, branch rules and schedules on a GitLab server."""

from __future__ import annotations

DOCUMENTATION = r"""
module: lab_gitlab_content
short_description: Make a GitLab server's groups and projects match a description
description:
  - Creates what is missing and corrects what differs. Never deletes a group or a project.
  - Every section is optional, so one call can set up projects and a later one their branch rules.
options:
  url: {description: Base URL of the GitLab server., type: str, required: true}
  token: {description: Access token of an administrator (scope api)., type: str, required: true}
  settings: {description: Instance settings, by their API names., type: dict, default: {}}
  groups:
    description: Groups, each with path, name and description.
    type: list
    elements: dict
    default: []
  projects:
    description: Projects, each with path (group/project), description and settings (by API name).
    type: list
    elements: dict
    default: []
  files:
    description:
      - Files to commit, each with project, path, content and message.
      - With starter true the file is only written to a project that has no commits yet.
      - With correct (pattern and text) as well, a file that is already there has every match replaced.
    type: list
    elements: dict
    default: []
  branch_rules:
    description: Protected branches, each with project, push and merge access levels and allow_force_push.
    type: list
    elements: dict
    default: []
  variables:
    description: CI/CD variables, each with project, key and value. Always masked and protected.
    type: list
    elements: dict
    default: []
  schedules:
    description: Pipeline schedules, each with project, description and cron.
    type: list
    elements: dict
    default: []
  branch: {description: Default branch of every project., type: str, default: main}
"""

RETURN = r"""
changes: {description: What was created or corrected., type: list, returned: always}
empty_projects: {description: Listed projects that have no commits yet., type: list, returned: always}
"""

import base64
import re

from ansible.module_utils.basic import AnsibleModule

try:
    from ansible.module_utils.lab_gitlab_api import GitLab, GitLabError, differences, ref
except ImportError:  # running under pytest, outside Ansible
    from lab_gitlab_api import GitLab, GitLabError, differences, ref


class Content:
    """Applies each section, noting every change; in check mode only notes it."""

    def __init__(self, api, branch, check_mode):
        self.api = api
        self.branch = branch
        self.check_mode = check_mode
        self.changes = []

    def write(self, note, method, path, body=None):
        self.changes.append(note)
        return None if self.check_mode else self.api.call(method, path, body)

    def is_empty(self, project):
        found = self.api.find(f"/projects/{ref(project)}")
        return found is None or bool(found.get("empty_repo"))

    def settings(self, wanted):
        changed = differences(self.api.call("GET", "/application/settings"), wanted)
        if changed:
            self.write(f"settings: {', '.join(sorted(changed))}", "PUT", "/application/settings", changed)

    def group(self, item):
        wanted = {"name": item["name"], "description": item["description"], "visibility": "private",
                  # Projects come from the automation, not from the people who use them.
                  "project_creation_level": "maintainer"}
        found = self.api.find(f"/groups/{ref(item['path'])}")
        if found is None:
            self.write(f"group {item['path']}", "POST", "/groups", {"path": item["path"], **wanted})
        elif differences(found, wanted):
            self.write(f"group {item['path']} updated", "PUT", f"/groups/{found['id']}", wanted)

    def project(self, item):
        group, name = item["path"].split("/")
        wanted = {"description": item["description"], "visibility": "private", **item.get("settings", {})}
        found = self.api.find(f"/projects/{ref(item['path'])}")
        if found is None:
            self.changes.append(f"project {item['path']}")
            if self.check_mode:
                return
            namespace = self.api.call("GET", f"/groups/{ref(group)}")["id"]
            body = {"name": name, "path": name, "namespace_id": namespace, "default_branch": self.branch}
            found = self.api.call("POST", "/projects", {**body, "visibility": "private"})
            # Not every setting is accepted when a project is created: set them all now.
            self.api.call("PUT", f"/projects/{found['id']}", wanted)
        elif differences(found, wanted):
            self.write(f"project {item['path']} updated", "PUT", f"/projects/{found['id']}", wanted)

    def file(self, item):
        project, path = f"/projects/{ref(item['project'])}", item["path"]
        content, correct = item["content"], item.get("correct")
        empty = self.is_empty(item["project"])
        if item.get("starter") and not empty and not correct:
            return
        current = None if empty else self.api.find(f"{project}/repository/files/{ref(path)}?ref={self.branch}")
        if item.get("starter") and not empty:
            if current is None:  # its team deleted it
                return
            text = base64.b64decode(current["content"]).decode("utf-8", "replace")
            content = re.sub(correct["pattern"], lambda _: correct["text"], text)
        if current is not None:
            if base64.b64decode(current["content"]).decode("utf-8", "replace") == content:
                return
        action = "create" if current is None else "update"
        self.write(
            f"file {item['project']}/{path}", "POST", f"{project}/repository/commits",
            {"branch": self.branch, "commit_message": item["message"],
             "actions": [{"action": action, "file_path": path, "content": content}]})

    def branch_rule(self, item):
        rules = f"/projects/{ref(item['project'])}/protected_branches"
        found = self.api.find(f"{rules}/{ref(self.branch)}")
        force = bool(item.get("allow_force_push", False))
        if found is not None:
            push = [level["access_level"] for level in found["push_access_levels"]]
            merge = [level["access_level"] for level in found["merge_access_levels"]]
            if (push, merge, found["allow_force_push"]) == ([item["push"]], [item["merge"]], force):
                return
        # The free edition cannot edit the levels of a rule, only replace it.
        if found is not None and not self.check_mode:
            self.api.call("DELETE", f"{rules}/{ref(self.branch)}")
        self.write(
            f"branch rule {item['project']}", "POST", rules,
            {"name": self.branch, "push_access_level": item["push"],
             "merge_access_level": item["merge"], "allow_force_push": force})

    def variable(self, item):
        variables = f"/projects/{ref(item['project'])}/variables"
        body = {"key": item["key"], "value": item["value"], "masked": True, "protected": True}
        found = self.api.find(f"{variables}/{item['key']}")
        if found is None:
            self.write(f"variable {item['key']}", "POST", variables, body)
        elif differences(found, body):
            self.write(f"variable {item['key']} updated", "PUT", f"{variables}/{item['key']}", body)

    def schedule(self, item):
        schedules = f"/projects/{ref(item['project'])}/pipeline_schedules"
        wanted = {"description": item["description"], "ref": self.branch, "cron": item["cron"],
                  "cron_timezone": "UTC", "active": True}
        known = [] if self.is_empty(item["project"]) else self.api.list(schedules)
        found = next((one for one in known if one["description"] == item["description"]), None)
        if found is None:
            self.write(f"schedule {item['description']}", "POST", schedules, wanted)
            return
        current = {**found, "ref": found["ref"].removeprefix("refs/heads/")}
        if differences(current, wanted):
            self.write(f"schedule {item['description']} updated", "PUT", f"{schedules}/{found['id']}", wanted)


def main():
    sections = {name: {"type": "list", "elements": "dict", "default": []}
                for name in ("groups", "projects", "files", "branch_rules", "schedules")}
    module = AnsibleModule(
        argument_spec={
            "url": {"type": "str", "required": True},
            "token": {"type": "str", "required": True, "no_log": True},
            "settings": {"type": "dict", "default": {}},
            # Values are secrets; the names of the changes are not.
            "variables": {"type": "list", "elements": "dict", "default": [], "no_log": True},
            "branch": {"type": "str", "default": "main"},
            **sections,
        },
        supports_check_mode=True,
    )
    params = module.params
    content = Content(GitLab(params["url"], params["token"]), params["branch"], module.check_mode)
    try:
        if params["settings"]:
            content.settings(params["settings"])
        for section, apply in (
            ("groups", content.group), ("projects", content.project), ("files", content.file),
            ("branch_rules", content.branch_rule), ("variables", content.variable),
            ("schedules", content.schedule),
        ):
            for item in params[section]:
                apply(item)
        empty = [item["path"] for item in params["projects"] if content.is_empty(item["path"])]
    except GitLabError as error:
        module.fail_json(msg=str(error), changes=content.changes)
    module.exit_json(changed=bool(content.changes), changes=content.changes, empty_projects=empty)


if __name__ == "__main__":
    main()
