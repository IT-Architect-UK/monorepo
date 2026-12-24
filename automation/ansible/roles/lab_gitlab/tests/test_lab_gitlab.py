"""Tests for the lab_gitlab role: its two modules and the save/restore script.

They run without Ansible and without a GitLab server: a small stand-in keeps
groups, projects and tokens in memory and answers like GitLab's REST API.
"""

import base64
import os
import re
import subprocess
import sys
import types
from pathlib import Path
from urllib.parse import unquote

import pytest

ROLE = Path(__file__).resolve().parents[1]
SCRIPT = ROLE / "files" / "team-scripts.sh"

# The modules import two Ansible helpers. The tests need neither.
for name in ("ansible", "ansible.module_utils", "ansible.module_utils.basic", "ansible.module_utils.urls"):
    sys.modules.setdefault(name, types.ModuleType(name))
if not hasattr(sys.modules["ansible.module_utils.basic"], "AnsibleModule"):
    sys.modules["ansible.module_utils.basic"].AnsibleModule = object
if not hasattr(sys.modules["ansible.module_utils.urls"], "open_url"):
    sys.modules["ansible.module_utils.urls"].open_url = None
sys.path[:0] = [str(ROLE / "module_utils"), str(ROLE / "library")]

import lab_gitlab_content as content  # noqa: E402
import lab_gitlab_credential as credential  # noqa: E402
from lab_gitlab_api import GitLab, GitLabError, differences, ref  # noqa: E402


class FakeGitLab(GitLab):
    """Answers GET from a dict and records everything else."""

    def __init__(self, objects=None, answers=None):
        super().__init__("https://gitlab.example", "token")
        self.objects = objects or {}
        self.answers = answers or {}
        self.writes = []

    def call(self, method, path, body=None):
        if method == "GET":
            path, _, query = unquote(path).partition("?")
            if path not in self.objects:
                raise GitLabError("not found", 404)
            found = self.objects[path]
            page = re.search(r"\bpage=(\d+)", query)
            if isinstance(found, list) and page:
                start = (int(page.group(1)) - 1) * 100
                return found[start:start + 100]
            return found
        self.writes.append((method, unquote(path), body))
        return self.answers.get((method, unquote(path)), {"id": 9})


# ── The client ───────────────────────────────────────────────────────────────

def test_paths_are_escaped():
    assert ref("wintel/wintel-prod") == "wintel%2Fwintel-prod"


def test_only_differences_are_sent():
    assert differences({"a": 1, "b": 2}, {"a": 1, "b": 3, "c": 4}) == {"b": 3, "c": 4}


def test_lists_are_read_to_the_last_page():
    api = FakeGitLab({"/things": [{"id": number} for number in range(230)]})
    assert len(api.list("/things")) == 230


def test_only_a_missing_object_counts_as_missing():
    api = FakeGitLab()
    assert api.find("/nothing") is None
    api.call = lambda *_: (_ for _ in ()).throw(GitLabError("down", 502))
    with pytest.raises(GitLabError):
        api.find("/nothing")


# ── Groups, projects and rules ───────────────────────────────────────────────

GROUP = {"path": "wintel", "name": "wintel", "description": "Windows"}
FOUND_GROUP = {"id": 1, "name": "wintel", "description": "Windows", "visibility": "private",
               "project_creation_level": "maintainer"}
RULE = {"project": "wintel/wintel-prod", "push": 0, "merge": 30}
RULE_PATH = "/projects/wintel/wintel-prod/protected_branches"


def test_a_group_is_created_once():
    api = FakeGitLab()
    content.Content(api, "main", False).group(GROUP)
    assert [write[:2] for write in api.writes] == [("POST", "/groups")]

    api = FakeGitLab({"/groups/wintel": FOUND_GROUP})
    content.Content(api, "main", False).group(GROUP)
    assert api.writes == []


def test_check_mode_reports_and_writes_nothing():
    api = FakeGitLab()
    work = content.Content(api, "main", True)
    work.group(GROUP)
    work.project({"path": "wintel/wintel-prod", "description": "x"})
    work.branch_rule(RULE)
    assert len(work.changes) == 3
    assert api.writes == []


def test_a_wrong_project_setting_is_corrected():
    api = FakeGitLab({"/projects/wintel/wintel-prod": {
        "id": 5, "description": "x", "visibility": "private", "builds_access_level": "enabled"}})
    content.Content(api, "main", False).project(
        {"path": "wintel/wintel-prod", "description": "x", "settings": {"builds_access_level": "disabled"}})
    assert [write[:2] for write in api.writes] == [("PUT", "/projects/5")]


def rule_on_server(push, merge):
    return {"push_access_levels": [{"access_level": push}], "merge_access_levels": [{"access_level": merge}],
            "allow_force_push": False}


def test_a_loose_branch_rule_is_replaced():
    api = FakeGitLab({f"{RULE_PATH}/main": rule_on_server(40, 40)})
    content.Content(api, "main", False).branch_rule(RULE)
    assert [write[:2] for write in api.writes] == [("DELETE", f"{RULE_PATH}/main"), ("POST", RULE_PATH)]
    assert api.writes[1][2]["push_access_level"] == 0


def test_a_right_branch_rule_is_left_alone():
    api = FakeGitLab({f"{RULE_PATH}/main": rule_on_server(0, 30)})
    content.Content(api, "main", False).branch_rule(RULE)
    assert api.writes == []


def test_an_extra_person_on_a_branch_rule_is_removed():
    rule = rule_on_server(0, 30)
    rule["push_access_levels"].append({"access_level": 30})
    api = FakeGitLab({f"{RULE_PATH}/main": rule})
    content.Content(api, "main", False).branch_rule(RULE)
    assert len(api.writes) == 2


@pytest.mark.parametrize("empty, written", [(True, 1), (False, 0)])
def test_a_starter_file_only_goes_in_an_empty_project(empty, written):
    api = FakeGitLab({"/projects/wintel/wintel-test": {"empty_repo": empty}})
    content.Content(api, "main", False).file(
        {"project": "wintel/wintel-test", "path": "README.md", "content": "hi", "message": "m", "starter": True})
    assert len(api.writes) == written


@pytest.mark.parametrize("found, written", [
    ("See `https://file01.lab.test/scripts/wintel/`.\n", ["See `https://repo.lab.test/scripts/wintel/`.\n"]),
    ("See `https://repo.lab.test/scripts/wintel/`.\n", []),
    (None, []),
])
def test_a_restored_file_only_has_its_link_corrected(found, written):
    objects = {"/projects/wintel/wintel-test": {"empty_repo": False}}
    if found:
        objects["/projects/wintel/wintel-test/repository/files/README.md"] = {
            "content": base64.b64encode(found.encode()).decode()}
    api = FakeGitLab(objects)
    content.Content(api, "main", False).file(
        {"project": "wintel/wintel-test", "path": "README.md", "content": "new", "message": "m", "starter": True,
         "correct": {"pattern": r"https://[^/\s`]+/scripts/", "text": "https://repo.lab.test/scripts/"}})
    assert [write[2]["actions"][0]["content"] for write in api.writes] == written


# ── Credentials ──────────────────────────────────────────────────────────────

def test_a_new_deploy_token_replaces_the_old_one_of_that_name_only():
    tokens = "/groups/wintel/deploy_tokens"
    api = FakeGitLab({tokens: [{"id": 1, "name": "script-sync"}, {"id": 2, "name": "someone-else"}]},
                     {("POST", tokens): {"username": "u", "token": "t"}})
    assert credential.deploy_token(api, {"target": "wintel", "name": "script-sync"}) == ("u", "t")
    assert api.writes[0][2]["scopes"] == ["read_repository"]
    assert [write[1] for write in api.writes if write[0] == "DELETE"] == [f"{tokens}/1"]


def test_a_runner_is_locked_to_its_project():
    api = FakeGitLab({"/projects/platform/repo-sync": {"id": 2},
                      "/projects/2/runners": [{"id": 7, "description": "RUNNER01"}]},
                     {("POST", "/user/runners"): {"token": "t"}})
    assert credential.runner(api, {"target": "platform/repo-sync", "name": "RUNNER01"}) == ("", "t")
    assert api.writes[0][2]["locked"] is True
    assert api.writes[1][:2] == ("DELETE", "/runners/7")


# ── Saving and restoring team scripts ────────────────────────────────────────

def git(*arguments, cwd=None):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "init.defaultBranch=main"]
    return subprocess.run(["git", *who, *arguments], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture(name="lab")
def fixture_lab(tmp_path):
    """Two servers (old and new), each with the same two projects; one has a script."""
    for server in ("old", "new"):
        for project in ("wintel/wintel-test", "wintel/wintel-prod"):
            (tmp_path / server / project).parent.mkdir(parents=True, exist_ok=True)
            git("init", "--quiet", "--bare", str(tmp_path / server / f"{project}.git"))
    commit(tmp_path, "first")
    return tmp_path


def commit(lab, text):
    work = lab / f"work-{text}"
    git("clone", "--quiet", str(lab / "old/wintel/wintel-test.git"), str(work))
    (work / "a script.ps1").write_text(text)
    git("add", ".", cwd=work)
    git("commit", "--quiet", "-m", text, cwd=work)
    git("push", "--quiet", "origin", "HEAD:main", "HEAD:refs/heads/draft", cwd=work)


def team_scripts(lab, action, server, keep=20):
    environment = {**os.environ, "GITLAB_URL": f"file://{lab / server}", "GITLAB_TOKEN": "t", "KEEP": str(keep),
                   "PROJECTS": "wintel/wintel-test wintel/wintel-prod"}
    return subprocess.run(["bash", str(SCRIPT), action, str(lab / "saved")], env=environment,
                          capture_output=True, text=True, check=False)


def copies(lab):
    return sorted(path for path in (lab / "saved").iterdir() if path.name[0] == "2")


def test_scripts_survive_a_rebuild(lab):
    assert "Saved" in team_scripts(lab, "save", "old").stdout
    assert "Restored 1 of 2" in team_scripts(lab, "restore", "new").stdout
    project = "wintel/wintel-test.git"
    assert git("ls-remote", str(lab / "new" / project), "refs/heads/*") == \
        git("ls-remote", str(lab / "old" / project), "refs/heads/*")


def test_nothing_new_makes_no_new_copy(lab):
    team_scripts(lab, "save", "old")
    assert "Unchanged" in team_scripts(lab, "save", "old").stdout
    assert len(copies(lab)) == 1


def test_a_failed_save_keeps_the_old_copy_and_says_so(lab):
    team_scripts(lab, "save", "old")
    result = team_scripts(lab, "save", "missing")
    assert result.returncode != 0
    assert len(copies(lab)) == 1
    assert not list((lab / "saved").glob(".work*"))


def test_only_the_newest_copies_are_kept(lab):
    team_scripts(lab, "save", "old")
    old = copies(lab)[0]
    old.rename(old.with_name("20200101-000000"))
    commit(lab, "second")
    team_scripts(lab, "save", "old", keep=1)
    assert [path.name == "20200101-000000" for path in copies(lab)] == [False]
