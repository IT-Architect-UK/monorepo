"""A small client for Red Hat's subscription API, for every lab module that needs it.

It signs in with an offline token (https://access.redhat.com/management/api),
which acts as the person who made it. The token is only ever sent to Red Hat's
sign-in service, which answers with an access token that lasts 15 minutes; that
one goes to redhat.com and nowhere else.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from ansible.module_utils.urls import open_url

SIGN_IN = "https://sso.redhat.com/auth/realms/redhat-external/protocol/openid-connect/token"
API = "https://api.access.redhat.com/management/v1"
TOKEN_PAGE = "https://access.redhat.com/management/api"

# The product that automation controller looks for in a manifest.
AAP_PRODUCT = "480"


class RedHatError(Exception):
    """A request Red Hat refused, or that never reached it."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class RedHat:
    """Calls the subscription API as the owner of one offline token."""

    def __init__(self, offline_token):
        if not offline_token:
            raise RedHatError(
                f"there is no Red Hat token. Make one at {TOKEN_PAGE} and save it "
                "in Bitwarden as redhat-offline-token")
        body = urlencode({"grant_type": "refresh_token", "client_id": "rhsm-api", "refresh_token": offline_token})
        try:
            answer = open_url(SIGN_IN, method="POST", data=body, timeout=60,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
            self.token = json.loads(answer.read())["access_token"]
        except HTTPError as error:
            if error.code in (400, 401):
                raise RedHatError(
                    "Red Hat no longer accepts the token (it lapses after 30 days without use). Make a new one at "
                    f"{TOKEN_PAGE} and replace the value of redhat-offline-token in Bitwarden", error.code) from error
            raise RedHatError(f"Red Hat's sign-in service answered HTTP {error.code}", error.code) from error
        except (URLError, OSError) as error:
            raise RedHatError(f"Red Hat's sign-in service: {error}") from error

    def request(self, method, address, **query):
        """Send one request. Returns the status, the headers and the body, unread redirects included."""
        address = address if address.startswith("https://") else API + address
        if not re.match(r"https://([a-z0-9-]+\.)*redhat\.com/", address):
            raise RedHatError(f"refused to send the access token to {address}")
        if query:
            address += "?" + urlencode(query)
        try:
            answer = open_url(address, method=method, timeout=120, follow_redirects="none",
                              headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"})
            return answer.status, answer.headers, answer.read()
        except HTTPError as error:
            body = error.read()
            if 300 <= error.code < 400:
                return error.code, error.headers, body
            raise RedHatError(f"{method} {address.partition('?')[0]}: HTTP {error.code} "
                              f"{body.decode('utf-8', 'replace')[:300]}", error.code) from error
        except (URLError, OSError) as error:
            raise RedHatError(f"{method} {address.partition('?')[0]}: {error}") from error

    def call(self, method, address, **query):
        """Send one request and return the body of its answer, decoded."""
        text = self.request(method, address, **query)[2]
        return json.loads(text).get("body") if text else None

    def list(self, address, page=50):
        """GET every page of a list."""
        items = []
        while True:
            batch = self.call("GET", address, limit=page, offset=len(items)) or []
            items += batch
            if len(batch) < page:
                return items

    def file_address(self, sha256):
        """File name and temporary download address of the file with this checksum."""
        _, headers, text = self.request("GET", f"/images/{sha256}/download")
        try:
            body = json.loads(text)["body"]
            return body.get("filename", ""), body["href"]
        except (ValueError, KeyError, TypeError):
            if headers.get("Location"):
                return "", headers["Location"]
            raise RedHatError("Red Hat gave no download address for the file") from None


# ── Subscription manifests ───────────────────────────────────────────────────

def _date(text):
    """A date as the manifest writes it: 2027-01-31T04:59:59+0000 or ...Z."""
    text = re.sub(r"\.\d+", "", text).replace("Z", "+0000").replace("UTC", "+0000")
    return datetime.strptime(re.sub(r"([+-]\d\d):(\d\d)$", r"\1\2", text), "%Y-%m-%dT%H:%M:%S%z")


def read_manifest(data, spare_days=0):
    """The subscription in a manifest that Ansible Automation Platform accepts.

    The same test as automation controller makes: a subscription that includes
    product 480, has started and has not ended. spare_days asks for that much
    time left. Returns { name, ends, nodes }; raises ValueError with the reason.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as outer:
            inner = outer.read("consumer_export.zip")
        with zipfile.ZipFile(io.BytesIO(inner)) as export:
            found = [json.loads(export.read(name)) for name in export.namelist()
                     if name.startswith("export/entitlements/") and name.endswith(".json")]
    except (zipfile.BadZipFile, KeyError, ValueError) as error:
        raise ValueError(f"it is not a subscription manifest ({error})") from None
    now, others = datetime.now(timezone.utc), []
    for item in found:
        pool = item["pool"]
        name, ends = pool.get("productName", "unknown"), _date(item["endDate"])
        if not any(product.get("productId") == AAP_PRODUCT for product in pool.get("providedProducts") or []):
            others.append(f"{name} does not include Ansible Automation Platform")
        elif _date(item["startDate"]) > now or pool.get("activeSubscription") is False:
            others.append(f"{name} is not active")
        elif ends < now + timedelta(days=spare_days):
            others.append(f"{name} ends on {ends:%Y-%m-%d}")
        else:
            return {"name": name, "ends": f"{ends:%Y-%m-%d}", "nodes": item.get("quantity", 0)}
    raise ValueError("; ".join(others) or "it holds no subscriptions")
