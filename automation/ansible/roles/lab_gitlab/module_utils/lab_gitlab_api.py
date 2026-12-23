"""A small GitLab REST client for the lab_gitlab role's modules.

Only the standard Ansible helpers are used, so the control node needs no extra
Python package. Certificates are always checked: the control node trusts the
lab CA.
"""

from __future__ import annotations

import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode

from ansible.module_utils.urls import open_url


class GitLabError(Exception):
    """A request GitLab refused, or that never reached it."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class GitLab:
    """Calls /api/v4 of one GitLab server with one access token."""

    def __init__(self, url, token):
        self.base = url.rstrip("/") + "/api/v4"
        self.token = token

    def call(self, method, path, body=None):
        """Send one request and return the decoded answer (None if empty)."""
        headers = {"PRIVATE-TOKEN": self.token, "Content-Type": "application/json"}
        data = None if body is None else json.dumps(body)
        try:
            answer = open_url(self.base + path, method=method, data=data, headers=headers, timeout=60)
            text = answer.read()
        except HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:400]
            raise GitLabError(f"{method} {path}: HTTP {error.code} {detail}", error.code) from error
        except (URLError, OSError) as error:
            raise GitLabError(f"{method} {path}: {error}") from error
        return json.loads(text) if text else None

    def find(self, path):
        """GET one object, or None when it does not exist."""
        try:
            return self.call("GET", path)
        except GitLabError as error:
            if error.status == 404:
                return None
            raise

    def list(self, path, **query):
        """GET every page of a list."""
        items, page = [], 1
        while True:
            batch = self.call("GET", f"{path}?{urlencode({**query, 'per_page': 100, 'page': page})}")
            items += batch
            if len(batch) < 100:
                return items
            page += 1


def ref(path):
    """A group or project path as GitLab wants it inside a URL."""
    return quote(path, safe="")


def differences(current, wanted):
    """The wanted settings whose current value is different."""
    return {key: value for key, value in wanted.items() if current.get(key) != value}
