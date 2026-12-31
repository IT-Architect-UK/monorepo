"""Unit tests for the comparison with stock Windows. No server needed."""

import importlib.util
import pathlib

import pytest
import yaml

ROLE = pathlib.Path(__file__).resolve().parents[1]

spec = importlib.util.spec_from_file_location(
    "lab_windows_state", ROLE / "filter_plugins" / "lab_windows_state.py")
lab_windows_state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab_windows_state)
diff = lab_windows_state.lab_windows_state_diff

EXPECTED = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text())["lab_template_expected_differences"]

STOCK = {
    "security: System Access\\LockoutBadCount": "10",
    "audit: Logon {0CCE9215-69AE-11D9-BED3-505054503030}": "Success and Failure",
    "firewall: WINRM-HTTP-In-TCP": "v2.33|Action=Allow|Active=TRUE|",
    "firewall: CoreNet-DHCP-In": "v2.33|Action=Allow|Active=TRUE|",
    "service: W32Time": "Manual | NT AUTHORITY\\LocalService | svchost.exe",
    "feature: FileAndStorage-Services": "Installed",
}


def state(changes=None, without=()):
    items = {**STOCK, **(changes or {})}
    return {"MachineSid": "S-1-5-21-1-2-3", "Items": {k: v for k, v in items.items() if k not in without}}


def test_same_windows_has_no_differences():
    assert diff(state(), state(), EXPECTED) == []


def test_what_the_template_adds_is_expected():
    now = state({
        "service: VMTools": "Auto | LocalSystem | vmtoolsd.exe",
        "service: VGAuthService": "Auto | LocalSystem | VGAuthService.exe",
        "service: VM3DService": "Auto | LocalSystem | vm3dservice.exe",
        "firewall: Lab-WinRM-HTTPS-In": "v2.33|Action=Allow|",
    })
    found = diff(state(), now, EXPECTED)
    assert len(found) == 4
    assert all(d["why"] for d in found)


@pytest.mark.parametrize("changes, without, line", [
    ({"policy: HKEY_LOCAL_MACHINE\\SOFTWARE\\Policies\\X\\Y": "DWord 1"}, (), "added    policy: "),
    ({"service: W32Time": "Disabled | x | y"}, (), "changed  service: W32Time = Disabled | x | y (was Manual"),
    ({}, ("firewall: WINRM-HTTP-In-TCP",), "removed  firewall: WINRM-HTTP-In-TCP (was v2.33"),
])
def test_anything_else_is_not(changes, without, line):
    (one,) = diff(state(), state(changes, without), EXPECTED)
    assert one["line"].startswith(line)
    assert one["why"] == ""


def test_an_expected_name_must_match_as_a_whole():
    (one,) = diff(state(), state({"service: VMToolsUpdater": "Auto"}), EXPECTED)
    assert one["why"] == ""


BITS = "service: BITS"
SVCHOST = " | LocalSystem | C:\\WINDOWS\\System32\\svchost.exe -k netsvcs -p"


@pytest.mark.parametrize("before, after, expected", [
    ("Manual" + SVCHOST, "Auto (delayed)" + SVCHOST, True),
    ("Auto (delayed)" + SVCHOST, "Manual" + SVCHOST, True),
    ("Manual" + SVCHOST, "Disabled" + SVCHOST, False),
    ("Manual" + SVCHOST, "Auto" + SVCHOST, False),
    ("Manual" + SVCHOST, "Manual | LocalSystem | C:\\Temp\\other.exe", False),
])
def test_only_the_switch_that_windows_makes_itself_is_expected(before, after, expected):
    (one,) = diff(state({BITS: before}), state({BITS: after}), EXPECTED)
    assert bool(one["why"]) == expected


def test_an_item_with_values_may_not_come_or_go():
    (added,) = diff(state(), state({BITS: "Manual" + SVCHOST}), EXPECTED)
    (removed,) = diff(state({BITS: "Manual" + SVCHOST}), state(), EXPECTED)
    assert added["why"] == removed["why"] == ""


def test_a_list_that_was_not_read_is_an_error():
    empty = {"MachineSid": "S-1-5-21-1-2-3", "Items": {}}
    with pytest.raises(ValueError, match="stock list has no"):
        diff(empty, state(), EXPECTED)
    with pytest.raises(ValueError, match="now list has no"):
        diff(state(), empty, EXPECTED)


def test_long_values_are_cut():
    (one,) = diff(state(), state({"firewall: Long": "x" * 5000}), EXPECTED)
    assert len(one["line"]) < 300
