"""Unit tests for the lab firewall filter plugin. No firewall needed."""

import copy
import csv
import importlib.util
import pathlib
import re

import pytest
import yaml

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[4]

spec = importlib.util.spec_from_file_location(
    "lab_firewall", HERE.parent / "filter_plugins" / "lab_firewall.py")
lab_firewall = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab_firewall)

POLICY = yaml.safe_load((REPO / "infrastructure/testlab/data/firewall-policy.yml").read_text())

SERVERS = [
    {"ip_address": "192.168.8.190", "os": "Windows Server 2025", "role": "domain_controller"},
    {"ip_address": "192.168.8.191", "os": "Windows Server 2025", "role": "domain_controller"},
    {"ip_address": "192.168.8.192", "os": "RHEL 9", "role": "aap"},
    {"ip_address": "192.168.8.193", "os": "RHEL 9", "role": "gitlab"},
]

SETTINGS = {
    "prefix": "LAB_",
    "ranges": [["192.168.8.190", "192.168.8.199"], ["192.168.9.190", "192.168.9.199"]],
    "admin_networks": ["192.168.2.0/24", "192.168.3.0/24", "192.168.4.0/24"],
    "upstream_dns": ["192.168.4.100", "192.168.4.101"],
    "vcenter": "vcenter.example.internal",
    "seed_host": "nas.example.internal",
    "sequence_start": 1000,
}


def plan(policy=POLICY, servers=SERVERS, settings=SETTINGS):
    return lab_firewall.lab_firewall_plan(policy, servers, settings)


def alias(result, name):
    return next(a["payload"] for a in result["aliases"] if a["key"] == name)


def test_everything_carries_the_prefix():
    result = plan()
    assert all(c["key"].startswith("LAB_") for c in result["categories"])
    assert all(a["key"].startswith("LAB_") for a in result["aliases"])
    assert all(r["key"].startswith("LAB_") for r in result["rules"])


def test_servers_join_os_and_role_groups():
    result = plan()
    assert alias(result, "LAB_GRP_OS_WINDOWS")["content"] == "192.168.8.190\n192.168.8.191"
    assert alias(result, "LAB_GRP_OS_LINUX")["content"] == "192.168.8.192\n192.168.8.193"
    assert alias(result, "LAB_GRP_ROLE_DOMAIN_CONTROLLER")["content"] == "192.168.8.190\n192.168.8.191"


def test_policy_roles_get_an_alias_before_any_server_has_them():
    assert alias(plan(), "LAB_GRP_ROLE_WSUS")["content"] == ""


def test_lab_ranges_are_expanded_to_twenty_addresses():
    content = alias(plan(), "LAB_NET_LAB")["content"].split("\n")
    assert len(content) == 20
    assert content[0] == "192.168.8.190" and content[-1] == "192.168.9.199"


def test_services_split_into_tcp_and_udp_port_aliases():
    result = plan()
    assert "49152:65535" in alias(result, "LAB_SVC_AD_TCP")["content"].split("\n")
    assert alias(result, "LAB_SVC_AD_UDP")["type"] == "port"
    assert not any(a["key"] == "LAB_SVC_ICMP_TCP" for a in result["aliases"])


def test_internet_means_not_private():
    rule = next(r["payload"] for r in plan()["rules"]
                if "WSUS to Microsoft Update" in r["key"])
    assert rule["destination_net"] == "LAB_NET_PRIVATE"
    assert rule["destination_not"] == "1"


def test_every_rule_is_a_floating_quick_allow():
    for rule in plan()["rules"]:
        p = rule["payload"]
        assert (p["action"], p["quick"], p["interface"], p["direction"]) == ("pass", "1", "", "in")


def test_rule_keys_are_unique():
    keys = [r["key"] for r in plan()["rules"]]
    assert len(keys) == len(set(keys))


def test_same_input_gives_same_fingerprints():
    assert plan() == plan()


def test_a_new_server_changes_only_its_groups():
    before = {a["key"]: a["payload"]["description"] for a in plan()["aliases"]}
    servers = SERVERS + [{"ip_address": "192.168.9.190", "os": "Windows Server 2025", "role": "web"}]
    after = {a["key"]: a["payload"]["description"] for a in plan(servers=servers)["aliases"]}
    changed = {k for k in after if before.get(k) != after[k]}
    assert changed == {"LAB_GRP_OS_WINDOWS", "LAB_GRP_ROLE_WEB"}


def test_unknown_service_or_endpoint_fails_clearly():
    bad = copy.deepcopy(POLICY)
    bad["rule_groups"][0]["rules"][0]["services"] = ["nope"]
    with pytest.raises(ValueError, match="unknown service 'nope'"):
        plan(policy=bad)
    bad = copy.deepcopy(POLICY)
    bad["rule_groups"][0]["rules"][0]["to"] = "role_typo"
    with pytest.raises(ValueError, match="unknown 'to' endpoint 'role_typo'"):
        plan(policy=bad)


# ── Diff ──────────────────────────────────────────────────────────────────────

def test_diff_adds_everything_on_an_empty_firewall():
    rules = plan()["rules"]
    diff = lab_firewall.lab_firewall_diff(rules, [], "description", "LAB_")
    assert len(diff["add"]) == len(rules) and not diff["change"] and not diff["delete"]


def test_diff_is_quiet_when_nothing_changed():
    rules = plan()["rules"]
    existing = [{"uuid": str(i), "description": r["description"]} for i, r in enumerate(rules)]
    diff = lab_firewall.lab_firewall_diff(rules, existing, "description", "LAB_")
    assert len(diff["unchanged"]) == len(rules)
    assert not diff["add"] and not diff["change"] and not diff["delete"]


def test_diff_updates_changed_and_deletes_stale_lab_objects_only():
    aliases = plan()["aliases"]
    existing = [{"uuid": "u%d" % i, "name": a["key"], "description": a["payload"]["description"]}
                for i, a in enumerate(aliases)]
    existing[0]["description"] = "old #00000000"
    existing.append({"uuid": "stale", "name": "LAB_OLD_GROUP", "description": "x"})
    existing.append({"uuid": "mine", "name": "HOME_NAS", "description": "not the lab's"})
    diff = lab_firewall.lab_firewall_diff(aliases, existing, "name", "LAB_")
    assert [u["uuid"] for u in diff["change"]] == ["u0"]
    assert [d["uuid"] for d in diff["delete"]] == ["stale"]


def test_diff_removes_everything_when_nothing_is_desired():
    existing = [{"uuid": "1", "name": "LAB_X"}, {"uuid": "2", "name": "WAN_GW"}]
    diff = lab_firewall.lab_firewall_diff([], existing, "name", "LAB_")
    assert [d["uuid"] for d in diff["delete"]] == ["1"]


def test_categories_are_never_updated_only_added_or_deleted():
    cats = plan()["categories"]
    existing = [{"uuid": "c1", "name": cats[0]["key"]}]
    diff = lab_firewall.lab_firewall_diff(cats, existing, "name", "LAB_")
    assert [u["uuid"] for u in diff["unchanged"]] == ["c1"]
    assert len(diff["add"]) == len(cats) - 1 and not diff["change"]


def test_multi_endpoint_rules_are_labelled_by_policy_names():
    keys = [r["key"] for r in plan()["rules"] if "GitLab and its runner" in r["key"]]
    assert any(k.endswith("(role_gitlab to internet)") for k in keys)


def test_settings_can_set_a_service_port():
    """The seed store's port follows the lab settings (e.g. SMB instead of SFTP)."""
    smb = dict(SETTINGS, services={"seed_store": {"description": "Seed store (smb)", "tcp": [445]}})
    assert alias(plan(), "LAB_SVC_SEED_STORE_TCP")["content"] == "22"
    assert alias(plan(settings=smb), "LAB_SVC_SEED_STORE_TCP")["content"] == "445"
    assert POLICY["services"]["seed_store"]["tcp"] == [22]   # the policy itself is untouched


# ── What OPNsense accepts ─────────────────────────────────────────────────────

# The check in OPNsense's own source, AliasNameField.php.
OPNSENSE_ALIAS_NAME = re.compile(
    r"([a-zA-Z]|(([_a-zA-Z][a-zA-Z0-9]|[a-zA-Z][_a-zA-Z0-9])[_a-zA-Z0-9]{0,29}))")


def lab_servers():
    """The server list the lab ships with. The addresses do not matter here."""
    with (REPO / "infrastructure/testlab/data/resource-servers.csv").open(encoding="utf-8") as rows:
        return [dict(row, ip_address="192.168.8.%d" % line) for line, row in enumerate(csv.DictReader(rows), 1)]


def test_opnsense_accepts_every_name_in_the_shipped_lab():
    for item in plan(servers=lab_servers())["aliases"]:
        assert OPNSENSE_ALIAS_NAME.fullmatch(item["key"]), item["key"]


def test_a_long_role_gets_a_short_alias_that_its_rules_use():
    result = plan(servers=lab_servers())
    short = [a["payload"] for a in result["aliases"] if "certificate_authority" in a["payload"]["description"]]
    assert len(short) == 1 and short[0]["name"].startswith("LAB_GRP_ROLE_CERTIFICATE")
    assert short[0]["content"] == "192.168.8.8"
    used = {r["payload"]["destination_net"] for r in result["rules"] if "certificate authority" in r["key"]}
    assert used == {short[0]["name"]}


def test_every_rule_uses_aliases_that_exist():
    result = plan(servers=lab_servers())
    names = {a["key"] for a in result["aliases"]}
    for rule in result["rules"]:
        payload = rule["payload"]
        assert {payload["source_net"], payload["destination_net"]} <= names
        assert payload["destination_port"] in names | {""}


def test_long_roles_and_services_that_start_alike_stay_apart():
    servers = SERVERS + [
        {"ip_address": "192.168.8.194", "os": "RHEL 9", "role": "customer_relationship_management_web"},
        {"ip_address": "192.168.8.195", "os": "RHEL 9", "role": "customer_relationship_management_database"},
    ]
    policy = copy.deepcopy(POLICY)
    policy["services"]["customer_relationship_management"] = {"tcp": [8080], "udp": [8080]}
    result = plan(policy=policy, servers=servers)
    names = [a["key"] for a in result["aliases"]]
    assert all(OPNSENSE_ALIAS_NAME.fullmatch(name) for name in names)
    assert len([n for n in names if n.startswith("LAB_GRP_ROLE_CUSTOMER")]) == 2
    assert {n[-4:] for n in names if n.startswith("LAB_SVC_CUSTOMER")} == {"_TCP", "_UDP"}
    assert result == plan(policy=policy, servers=servers)


def test_names_that_fit_are_left_as_they_are():
    names = [a["key"] for a in plan()["aliases"]]
    assert "LAB_GRP_ROLE_DOMAIN_CONTROLLER" in names and "LAB_GRP_ROLE_BINARY_REPOSITORY" in names


def test_roles_that_would_share_an_alias_are_refused():
    servers = SERVERS + [{"ip_address": "192.168.8.194", "os": "RHEL 9", "role": role}
                         for role in ("web server", "web-server")]
    with pytest.raises(ValueError, match="would both be the alias LAB_GRP_ROLE_WEB_SERVER"):
        plan(servers=servers)


def test_what_opnsense_would_refuse_is_refused_first_and_all_at_once():
    policy = copy.deepcopy(POLICY)
    policy["services"]["dns"]["description"] = "D" * 300
    policy["rule_groups"].append({"name": "Bootstrap", "rules": []})
    with pytest.raises(ValueError) as error:
        plan(policy=policy)
    for part in ("LAB_SVC_DNS_TCP", "LAB_SVC_DNS_UDP", "more than one rule group 'LAB_BOOTSTRAP'"):
        assert part in str(error.value)
    for prefix in ("9LAB_", "LAB-", "A_VERY_LONG_PREFIX_FOR_THE_LAB_"):
        with pytest.raises(ValueError):
            plan(settings=dict(SETTINGS, prefix=prefix))
