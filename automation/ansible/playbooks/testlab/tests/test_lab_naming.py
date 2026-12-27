"""Tests for the lab's naming standard. They need neither Ansible nor a lab."""

import csv
import sys
from pathlib import Path

import pytest
import yaml

PLAYBOOKS = Path(__file__).resolve().parents[1]
REPO = PLAYBOOKS.parents[3]
sys.path.insert(0, str(PLAYBOOKS / "filter_plugins"))

from lab_naming import NamingError, address, server_names  # noqa: E402

LAB_YML = REPO / "automation/ansible/inventory/testlab/group_vars/all/lab.yml"
SETTINGS = {name: value for name, value in yaml.safe_load(LAB_YML.read_text(encoding="utf-8")).items()
            if name.startswith("lab_naming_")}
FIRST = "192.0.2.10"


def row(**changes):
    return {"role": "domain_controller", "number": "1", "environment": "", "name": "",
            "address": "1", "os": "Windows Server 2025", **changes}


def name(changes=None, **settings):
    changed = {f"lab_naming_{key}": value for key, value in settings.items()}
    return server_names([row(**(changes or {}))], {**SETTINGS, **changed}, FIRST)[0]["hostname"]


def test_the_labs_own_servers():
    with (REPO / "infrastructure/testlab/data/resource-servers.csv").open(encoding="utf-8", newline="") as rows:
        named = server_names(list(csv.DictReader(rows)), SETTINGS, "192.168.8.190")
    assert [server["hostname"] for server in named] == [
        "ITAMWNDC01", "ITAMWNDC02", "ITALXNAAP01", "ITALXNGITLAB01",
        "ITALXNRUNNER01", "ITAMWNWSUS01", "ITALXNFILE01", "ITAMWNCA01", "ITALXNZABBIX01"]
    assert [server["ip_address"] for server in named] == [f"192.168.8.{last}" for last in range(190, 199)]


@pytest.mark.parametrize("given, expected", [("1", "192.0.2.10"), ("10", "192.0.2.19"), ("192.0.2.12", "192.0.2.12")])
def test_an_address_is_a_place_in_the_range_or_exact(given, expected):
    assert server_names([row(address=given)], SETTINGS, FIRST)[0]["ip_address"] == expected
    assert address(FIRST, 10) == "192.0.2.19"


def test_each_part_can_be_changed():
    assert name({"environment": "Production"}) == "ITAMWPDC01"
    assert name({"os": "VMware appliance", "role": "vcenter"}) == "ITAVANVC01"
    assert name(prefix="ACME", number_digits=3) == "ACMEMWNDC001"
    assert name(prefix="acme") == "ACMEMWNDC01"
    assert name(pattern="{role}-{prefix}-{number}") == "DC-ITA-01"
    assert name(environment="production", type_windows="W") == "ITAWPDC01"


def test_a_new_role_needs_only_its_code():
    assert name({"role": "Print server"}, role_print_server="PRT") == "ITAMWNPRT01"


def test_an_exact_name_wins():
    assert name({"name": "POSVAPVC01", "role": "anything", "number": ""}) == "POSVAPVC01"


@pytest.mark.parametrize("changes, settings, message", [
    ({}, {"prefix": "TOOLONGPREFIX"}, "has 20 characters"),
    ({}, {"prefix": "IT_A"}, "letters, digits and hyphens"),
    ({}, {"pattern": "{role}{number}-"}, "start and end"),
    ({}, {"pattern": "{number}"}, "all digits"),
    ({}, {"pattern": "{site}{number}"}, "unknown parts: site"),
    ({}, {"pattern": "{role"}, "cannot be read"),
    ({"role": "mail"}, {}, "add lab_naming_role_mail"),
    ({"environment": "Test"}, {}, "add lab_naming_environment_test"),
    ({"os": "Solaris"}, {}, "not Windows, Linux or an appliance"),
    ({"number": "one"}, {}, "is not a number"),
    ({"address": "0"}, {}, "neither a place from 1 to 10"),
    ({"address": "192.0.2.20"}, {}, "nor an address from 192.0.2.10 to 192.0.2.19"),
    ({"address": ""}, {}, "neither a place"),
])
def test_what_is_refused(changes, settings, message):
    with pytest.raises(NamingError, match=message):
        name(changes, **settings)


def test_every_fault_is_listed_at_once():
    rows = [row(), row(), row(role="mail", address="2")]
    with pytest.raises(NamingError) as error:
        server_names(rows, SETTINGS, FIRST)
    for part in ("line 3 (domain_controller): itamwndc01 is already used on line 2", "192.0.2.10 is already used", "line 4 (mail)"):
        assert part in str(error.value)
