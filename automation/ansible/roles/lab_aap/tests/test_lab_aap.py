"""Tests for the lab_aap role's downloads from Red Hat.

They run without Ansible and without Red Hat: a small stand-in answers like
the sign-in service and the subscription API, and hands out real manifests.
"""

import hashlib
import io
import json
import sys
import types
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

ROLE = Path(__file__).resolve().parents[1]
PLAYBOOKS = ROLE.parents[1] / "playbooks/testlab"

# The modules import two Ansible helpers. The tests need neither.
for name in ("ansible", "ansible.module_utils", "ansible.module_utils.basic", "ansible.module_utils.urls"):
    sys.modules.setdefault(name, types.ModuleType(name))
if not hasattr(sys.modules["ansible.module_utils.basic"], "AnsibleModule"):
    sys.modules["ansible.module_utils.basic"].AnsibleModule = object
if not hasattr(sys.modules["ansible.module_utils.urls"], "open_url"):
    sys.modules["ansible.module_utils.urls"].open_url = None
sys.path[:0] = [str(PLAYBOOKS / "module_utils"), str(ROLE / "library")]

import lab_redhat_api as redhat  # noqa: E402
import lab_redhat_bundle as bundle  # noqa: E402
import lab_redhat_manifest as manifest  # noqa: E402

AAP, RHEL = "480", "479"
FILE = b"the setup bundle"


def day(offset):
    return f"{datetime.now(timezone.utc) + timedelta(days=offset):%Y-%m-%dT%H:%M:%S+0000}"


def make_manifest(*subscriptions):
    """A manifest .zip with these subscriptions: (name, product, days left, quantity)."""
    inner, outer = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(inner, "w") as export:
        export.writestr("export/consumer.json", "{}")
        for number, (name, product, left, quantity) in enumerate(subscriptions):
            export.writestr(f"export/entitlements/{number}.json", json.dumps({
                "startDate": day(-30), "endDate": day(left), "quantity": quantity,
                "pool": {"productName": name, "providedProducts": [{"productId": product}]}}))
    with zipfile.ZipFile(outer, "w") as file:
        file.writestr("consumer_export.zip", inner.getvalue())
        file.writestr("signature", "x")
    return outer.getvalue()


class FakeRedHat:
    """Answers open_url like Red Hat. pools: (id, name, product, days left, free)."""

    def __init__(self, pools=(), manifests=()):
        self.pools, self.manifests = list(pools), {name: list(held) for name, held in manifests}
        self.requests, self.waits, self.one_at_a_time = [], 2, False

    def __call__(self, url, method="GET", data=None, headers=None, **_):
        self.requests.append((method, url))
        where, query = urlsplit(url), {key: value[0] for key, value in parse_qs(urlsplit(url).query).items()}
        if where.hostname == "sso.redhat.com":
            if parse_qs(data)["refresh_token"] != ["good"]:
                raise self.error(url, 400)
            return self.answer({"access_token": "short"})
        if where.hostname == "download.example":
            assert "Authorization" not in (headers or {})  # the token is not for others
            return self.answer(FILE)
        assert headers["Authorization"] == "Bearer short"
        path = where.path.removeprefix("/management/v1")
        if path.startswith("/images/"):
            return self.answer({"body": {"filename": "bundle.tar.gz", "href": "https://download.example/f?sig=1"}})
        return self.allocations(url, method, path.split("/")[2:], query)

    def allocations(self, url, method, parts, query):
        if not parts:
            if method == "POST":
                self.manifests[query["name"]] = []
                return self.answer({"body": {"uuid": query["name"]}})
            names = list(self.manifests)[int(query["offset"]):][:int(query["limit"])]
            return self.answer({"body": [{"uuid": name, "name": name} for name in names]})
        if parts == ["versions"]:
            return self.answer({"body": [{"value": "sat-6.9"}, {"value": "sat-6.18"}, {"value": "sat-6.2"}]})
        held = self.manifests[parts[0]]
        if len(parts) == 1:
            return self.answer({"body": {"entitlementsAttached": {"value": held}}})
        if parts[1] == "pools":
            start = int(query["offset"])
            return self.answer({"body": [{"id": one[0], "subscriptionName": one[1], "entitlementsAvailable": one[4]}
                                         for one in self.pools[start:start + int(query["limit"])]]})
        if parts[1] == "entitlements":
            if self.one_at_a_time and query["quantity"] != "1":
                raise self.error(url, 400)
            pool = next(one for one in self.pools if one[0] == query["pool"])
            held.append((*pool[1:4], int(query["quantity"])))
            return self.answer(b"")
        if parts[1] == "export" and len(parts) == 2:
            return self.answer({"body": {"exportJobID": "7"}})
        if parts[1] == "exportJob":
            self.waits -= 1
            if self.waits >= 0:
                return self.answer(b"", 202)
            return self.answer({"body": {"href": f"{redhat.API}/allocations/{parts[0]}/export/9"}})
        return self.answer(make_manifest(*held))

    @staticmethod
    def answer(body, status=200):
        reply = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
        reply.status, reply.headers = status, {}
        return reply

    @staticmethod
    def error(url, code):
        return HTTPError(url, code, "no", {}, io.BytesIO(b"{}"))


@pytest.fixture
def use(monkeypatch):
    """Put a stand-in in place of Red Hat."""
    def put(fake):
        monkeypatch.setattr(redhat, "open_url", fake)
        monkeypatch.setattr(bundle, "open_url", fake)
        monkeypatch.setattr(manifest.time, "sleep", lambda _: None)
        return fake
    return put


class Ended(Exception):
    pass


def run(module, monkeypatch, check_mode=False, **params):
    """Run a module's main() and return what it reports."""
    class FakeModule:
        def __init__(self, argument_spec, **_):
            self.params = {name: params.get(name, spec.get("default")) for name, spec in argument_spec.items()}
            self.check_mode = check_mode

        def exit_json(self, **result):
            raise Ended(result)

        def fail_json(self, **result):
            raise Ended({"failed": True, **result})

    monkeypatch.setattr(module, "AnsibleModule", FakeModule)
    with pytest.raises(Ended) as ended:
        module.main()
    return ended.value.args[0]


SHA = hashlib.sha256(FILE).hexdigest()


def test_the_bundle_is_downloaded_once(use, monkeypatch, tmp_path):
    fake, dest = use(FakeRedHat()), tmp_path / "bundle.tar.gz"
    first = run(bundle, monkeypatch, dest=str(dest), sha256=SHA, offline_token="good")
    assert first["changed"] and dest.read_bytes() == FILE
    fake.requests.clear()
    # The second time not even a token is needed.
    assert run(bundle, monkeypatch, dest=str(dest), sha256=SHA)["changed"] is False
    assert fake.requests == []


def test_a_damaged_download_is_not_kept(use, monkeypatch, tmp_path):
    use(FakeRedHat())
    result = run(bundle, monkeypatch, dest=str(tmp_path / "b"), sha256="0" * 64, offline_token="good")
    assert result["failed"] and result["retry"] and "damaged" in result["msg"]
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("token, said", [("", "save it in Bitwarden"), ("old", "lapses after 30 days")])
def test_a_token_that_does_not_work_says_what_to_do(use, monkeypatch, tmp_path, token, said):
    use(FakeRedHat())
    result = run(bundle, monkeypatch, dest=str(tmp_path / "b"), sha256=SHA, offline_token=token)
    assert result["failed"] and not result["retry"] and said in result["msg"]


def test_the_access_token_only_goes_to_red_hat(use):
    use(FakeRedHat())
    with pytest.raises(redhat.RedHatError, match="refused"):
        redhat.RedHat("good").request("GET", "https://redhat.com.example/x")


POOLS = [("p1", "Red Hat Enterprise Linux", RHEL, 90, 5),
         ("p2", "Red Hat Developer Subscription for Individuals", AAP, 90, 16)]


def get(monkeypatch, path, **params):
    return run(manifest, monkeypatch, **{"dest": str(path), "name": "lab", "offline_token": "good", **params})


def test_a_manifest_is_made_with_a_subscription_that_includes_aap(use, monkeypatch, tmp_path):
    fake, dest = use(FakeRedHat(POOLS)), tmp_path / "m.zip"
    result = get(monkeypatch, dest)
    assert result["subscription"] == POOLS[1][1] and result["nodes"] == 16
    assert dest.stat().st_mode & 0o777 == 0o600
    assert any("version=sat-6.18" in url for _, url in fake.requests)
    assert not any(method == "DELETE" for method, _ in fake.requests)
    fake.requests.clear()
    assert get(monkeypatch, dest)["changed"] is False
    assert fake.requests == []


def test_the_manifest_of_an_earlier_lab_is_used_again(use, monkeypatch, tmp_path):
    others = [(f"other-{number}", []) for number in range(120)]  # it is on the second page
    fake = use(FakeRedHat(POOLS, [*others, ("lab", [(*POOLS[1][1:4], 16)])]))
    assert get(monkeypatch, tmp_path / "m.zip")["changed"]
    assert not any(method == "POST" and "allocations" in url for method, url in fake.requests)


def test_a_manifest_that_is_about_to_end_is_replaced(use, monkeypatch, tmp_path):
    use(FakeRedHat(POOLS))
    dest = tmp_path / "m.zip"
    dest.write_bytes(make_manifest(("Trial", AAP, 5, 100)))
    # Without a token, one that still works is better than none.
    assert get(monkeypatch, dest, offline_token="")["changed"] is False
    assert get(monkeypatch, dest)["subscription"] == POOLS[1][1]


def test_a_subscription_given_one_at_a_time_is_taken_as_it_comes(use, monkeypatch, tmp_path):
    use(FakeRedHat(POOLS)).one_at_a_time = True
    assert get(monkeypatch, tmp_path / "m.zip")["nodes"] == 1


def test_no_fitting_subscription_lists_what_the_account_has(use, monkeypatch, tmp_path):
    use(FakeRedHat([*POOLS[:1], ("p3", "Developer Subscription for Teams", RHEL, 90, -1),
                    ("p4", "Red Hat Ansible Automation Platform", AAP, 90, 0)]))
    result = get(monkeypatch, tmp_path / "m.zip")
    assert result["failed"] and not result["retry"]
    assert "none are left" in result["msg"] and "does not include Ansible" in result["msg"]
    assert "Red Hat Enterprise Linux" in result["msg"]
    assert not (tmp_path / "m.zip").exists()


@pytest.mark.parametrize("data, reason", [
    (b"no zip", "not a subscription manifest"), (make_manifest(), "no subscriptions"),
    (make_manifest(("Old", AAP, -1, 1)), "Old ends on")])
def test_a_manifest_aap_would_refuse_is_refused_here(data, reason):
    with pytest.raises(ValueError, match=reason):
        redhat.read_manifest(data)


def test_dates_are_read_in_every_form_red_hat_writes():
    dates = ["2027-01-31T04:59:59+0000", "2027-01-31T04:59:59Z", "2027-01-31T04:59:59.000+00:00"]
    assert len({redhat._date(text) for text in dates}) == 1



def test_every_job_template_has_its_playbook_and_teams():
    settings = yaml.safe_load((ROLE.parents[1] / "inventory/testlab/group_vars/all/lab.yml").read_text(encoding="utf-8"))
    teams = {team["name"] for team in settings["lab_aap_teams"]}
    for template in settings["lab_aap_job_templates"]:
        assert (PLAYBOOKS / "jobs" / template["playbook"]).is_file()
        assert set(template["run_by"]) <= teams
