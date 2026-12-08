"""Unit tests for the lab_ad filter plugin and the AD data files. No domain needed."""

import csv
import importlib.util
import pathlib

import pytest

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[4]
DATA = REPO / "infrastructure/testlab/data"

spec = importlib.util.spec_from_file_location("lab_ad", HERE.parent / "filter_plugins" / "lab_ad.py")
lab_ad = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab_ad)


def read_csv(name):
    with open(DATA / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


@pytest.mark.parametrize("network, zone", [
    ("192.168.8.0/24", "8.168.192.in-addr.arpa"),
    ("192.168.9.0/24", "9.168.192.in-addr.arpa"),
    ("10.20.0.0/16", "20.10.in-addr.arpa"),
    ("10.0.0.0/8", "10.in-addr.arpa"),
    ("192.168.8.77/24", "8.168.192.in-addr.arpa"),
])
def test_reverse_zone(network, zone):
    assert lab_ad.lab_ad_reverse_zone(network) == zone


@pytest.mark.parametrize("network", ["192.168.8.0/25", "not-a-network", "2001:db8::/64"])
def test_reverse_zone_rejects(network):
    with pytest.raises(Exception):
        lab_ad.lab_ad_reverse_zone(network)


def test_domain_dn():
    assert lab_ad.lab_ad_domain_dn("testlab.private") == "DC=testlab,DC=private"
    assert lab_ad.lab_ad_domain_dn("a.b.c.") == "DC=a,DC=b,DC=c"


def test_ous_come_after_their_parents():
    """Each OU's parent must be created earlier in the file."""
    created = set()
    for row in read_csv("ad-ous.csv"):
        if row["path"]:
            assert row["path"] in created, f"{row['name']}: parent {row['path']} not created first"
        created.add(f"OU={row['name']}" + (f",{row['path']}" if row["path"] else ""))
        assert row["block_inheritance"] in ("yes", "no")


def test_groups_and_users_live_in_known_ous():
    ous = {f"OU={r['name']}" + (f",{r['path']}" if r["path"] else "") for r in read_csv("ad-ous.csv")}
    groups = read_csv("ad-groups.csv")
    for row in groups:
        assert row["path"] in ous, f"group {row['name']}: unknown OU {row['path']}"
        assert row["scope"] in ("domainlocal", "global", "universal")
    names = {row["name"] for row in groups}
    for row in read_csv("ad-users.csv"):
        assert row["path"] in ous, f"user {row['sam_account_name']}: unknown OU {row['path']}"
        assert row["password_var"].startswith("vault_lab_")
        for group in filter(None, row["groups"].split(";")):
            assert group in names, f"user {row['sam_account_name']}: unknown group {group}"


def test_named_admin_ou_and_computers_ou_exist():
    """lab.yml points at OUs that the CSV must create."""
    ous = {f"OU={r['name']}" + (f",{r['path']}" if r["path"] else "") for r in read_csv("ad-ous.csv")}
    assert "OU=Privileged Users,OU=Domain Users" in ous
    assert "OU=Staging,OU=Domain Servers" in ous
