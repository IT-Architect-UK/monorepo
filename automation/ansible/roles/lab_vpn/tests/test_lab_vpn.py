"""Tests for the VPN logic, against a stand-in firewall."""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "module_utils")]

import lab_vpn_core as core  # noqa: E402
from stand_in_firewall import CONFIG, Firewall as StandIn  # noqa: E402

KEY, NEW_KEY = "A" * 43 + "=", "B" * 43 + "="
SETTINGS = {"network": "10.99.8.0/24", "port": 51820, "mtu": 1280, "public_address": "",
            "reach": ["192.168.2.0/24", "192.168.8.0/24"], "device": "LAPTOP", "public_key": KEY}


def run(there, preview=False, config=None, **changed):
    firewall = core.Firewall(there.call, preview)
    core.check_access(there.call)
    return firewall, core.set_up(firewall, core.Configuration(config or there.config), dict(SETTINGS, **changed))


@pytest.fixture
def there():
    return StandIn()


def rules(there):
    return {r["description"]: r for r in there.objects["rule"].values()}


def test_a_new_vpn(there):
    firewall, connection = run(there)
    assert connection == {
        "address": "10.99.8.2", "dns": "10.99.8.1", "mtu": "1280", "endpoint": "8.8.4.2:51820",
        "server_key": "S" * 43 + "=", "devices": ["LAPTOP"],
        "allowed": ["10.99.8.0/25", "10.99.8.128/25", "192.168.2.0/25", "192.168.2.128/25",
                    "192.168.8.0/25", "192.168.8.128/25"]}
    assert core.is_running(firewall, "LAPTOP")
    # One port, on one address, is all that the internet gets.
    outside = [r for r in rules(there).values() if r["interface"] == "wan"]
    assert [(r["protocol"], r["destination_net"], r["destination_port"]) for r in outside] == [("UDP", "8.8.4.2", "51820")]
    assert {r["source_net"] for r in rules(there).values() if r["interface"] == "wireguard"} == {"10.99.8.0/24"}


def test_a_second_run_changes_nothing(there):
    run(there)
    there.writes.clear()
    firewall, _ = run(there)
    assert (firewall.changes, there.writes) == ([], [])


def test_a_preview_changes_nothing(there):
    firewall, _ = run(there, preview=True)
    assert len(firewall.changes) == 7 and there.writes == []


def test_a_new_key_keeps_the_address_and_the_other_devices(there):
    run(there)
    assert run(there, device="DESKTOP", public_key=NEW_KEY)[1]["address"] == "10.99.8.3"
    firewall, connection = run(there, public_key="C" * 43 + "=")
    assert firewall.changes == ["change peer LAPTOP (pubkey)"]
    assert (connection["address"], connection["devices"]) == ("10.99.8.2", ["DESKTOP", "LAPTOP"])
    assert core.is_running(firewall, "LAPTOP") and core.is_running(firewall, "DESKTOP")


def test_a_later_port_forward_does_not_move_the_vpn(there):
    run(there)
    config = CONFIG.replace("<network>8.8.4.1</network>", "<network>8.8.4.2</network>")
    assert run(there, config=config)[1]["endpoint"] == "8.8.4.2:51820"


@pytest.mark.parametrize("broken", [
    "wireguard/server/addServer", "wireguard/client/addClient", "wireguard/general/set", "wireguard/service/reconfigure",
    "firewall/alias/addItem", "firewall/filter/addRule", ])
def test_a_first_run_that_fails_leaves_the_firewall_as_it_was(there, broken):
    before, there.refuse = there.state(), {broken}
    original = there.call

    def once(method, path, body=None):
        answer = original(method, path, body)
        if method == "POST" and path.startswith(broken):
            there.refuse = set()  # the undoing works again
        return answer
    there.call = once
    with pytest.raises(core.VpnError, match="undone|Nothing was changed"):
        run(there)
    assert there.state() == before


def test_a_later_run_that_fails_puts_the_old_values_back(there):
    run(there)
    before, there.refuse = there.state(), {"firewall/filter/setRule"}
    with pytest.raises(core.VpnError, match="Every change of this run was undone"):
        run(there, port=51900, public_key=NEW_KEY, reach=["192.168.9.0/24"])
    assert there.state() == before


def test_a_change_the_firewall_made_without_an_answer_is_undone(there):
    before, original = there.state(), there.call

    def cut_off(method, path, body=None):
        answer = original(method, path, body)
        return (504, {}) if path == "firewall/filter/addRule" else answer
    there.call = cut_off
    with pytest.raises(core.VpnError, match="Every change of this run was undone"):
        run(there)
    assert there.state() == before


def test_what_cannot_be_undone_is_said(there):
    there.refuse = {"firewall/filter/addRule", "firewall/alias/delItem"}
    with pytest.raises(core.VpnError, match="Not everything could be undone: remove alias HOME_VPN_NETWORKS"):
        run(there)


def test_removing_leaves_nothing_and_can_be_repeated(there):
    before = there.state()
    run(there)
    run(there, device="DESKTOP", public_key=NEW_KEY)
    core.remove_all(core.Firewall(there.call))
    assert there.state() == before
    again = core.Firewall(there.call)
    core.remove_all(again)
    assert again.changes == []


def test_another_vpn_is_left_alone(there):
    _, answer = there.call("POST", "wireguard/server/addServer", {"server": {
        "name": "other", "enabled": "1", "pubkey": "O" * 43 + "=", "privkey": "O" * 43 + "=", "tunneladdress": "10.1.1.1/24"}})
    there.call("POST", "wireguard/client/addClient", {"client": {
        "name": "phone", "pubkey": "Q" * 43 + "=", "tunneladdress": "10.1.1.2/32", "servers": answer["uuid"]}})
    there.enabled = "1"
    there.call("POST", "wireguard/service/reconfigure")
    before = there.state()
    assert run(there)[1]["devices"] == ["LAPTOP"]
    core.remove_all(core.Firewall(there.call))
    assert there.state() == before


def test_a_lost_device_is_shut_out(there):
    run(there)
    firewall = core.Firewall(there.call)
    with pytest.raises(core.VpnError, match="no device called PHONE"):
        core.remove_device(firewall, "PHONE")
    core.remove_device(firewall, "LAPTOP")
    assert there.objects["client"] == {} and KEY not in str(there.call("GET", "wireguard/service/show"))


@pytest.mark.parametrize("changed, said", [
    ({"network": "192.168.8.0/25"}, "overlaps 192.168.8.0/24 .VLAN8"), ({"network": "172.20.4.0/24"}, "static route"),
    ({"network": "10.50.0.0/16"}, "OpenVPN"), ({"device": "my laptop"}, "not a name"),
    ({"public_key": "short"}, "not a WireGuard key"), ({"public_address": "9.9.9.9"}, "not a fixed public address"),
])
def test_what_cannot_work_is_refused_before_any_change(there, changed, said):
    with pytest.raises(core.VpnError, match=said):
        run(there, **changed)
    assert there.writes == []


def test_a_port_in_use_is_refused(there):
    config = CONFIG.replace("<servers/>", "<servers><server><name>x</name><port>51820</port></server></servers>")
    with pytest.raises(core.VpnError, match="already uses UDP port 51820"):
        run(there, config=config)


def test_an_old_firewall_or_a_missing_right_is_named(there):
    there.old = True
    with pytest.raises(core.VpnError, match="older than 26.7.3"):
        run(there)
    there.old, there.forbidden = False, {"wireguard/"}
    with pytest.raises(core.VpnError, match="VPN: WireGuard: Configuration"):
        run(there)
    assert there.writes == []


def test_without_a_fixed_address_the_setting_decides(there):
    config = CONFIG.replace("<interface>wan</interface>", "<interface>opt1</interface>")
    with pytest.raises(core.VpnError, match="Set lab_vpn_public_address"):
        run(there, config=config)
    assert run(there, config=config, public_address="9.9.9.9")[1]["endpoint"] == "9.9.9.9:51820"
