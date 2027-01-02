"""Tests for the launcher that need no vCenter, Bitwarden or AAP01."""

import http.server
import io
import ipaddress
import json
import os
import re
import shlex
import subprocess
import sys
import threading
import types
import uuid
from pathlib import Path

import pycdlib
import pytest
import yaml
from pyVmomi import vim

LAUNCHER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LAUNCHER))

import bitwarden  # noqa: E402
import console  # noqa: E402
import disc  # noqa: E402
import firewall  # noqa: E402
import node  # noqa: E402
import testlab  # noqa: E402
import vpn  # noqa: E402
from choices import Choices, Offer, accounts  # noqa: E402
from settings import GROUP_VARS, UNSET_ID, Settings, read_questions, to_yaml  # noqa: E402
from vcenter import MARK, VCenter  # noqa: E402

ANSWERS = {
    "lab_vcenter_server": "vcenter.lab.test", "lab_upstream_dns": "192.168.4.1, 192.168.4.2",
    "lab_rhsm_org_id": "998877", "lab_rhsm_activation_key": "my key", "lab_seed_host": "nas.lab.test",
    "lab_admin_cidrs": "192.168.3.0/24",
}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Settings answered as on a first run: Enter wherever there is a default."""
    monkeypatch.setattr(console, "ask", lambda question: ANSWERS.get(question.split(" (")[0], ""))
    made = Settings(tmp_path)
    made.ask_missing()
    made.save_first()
    return made


def test_first_run_answers_everything_but_the_secret_ids(settings):
    assert {q.is_secret_id for q in settings.missing()} == {True}
    saved = yaml.safe_load(settings.path.read_text())
    assert saved["lab_upstream_dns"] == ["192.168.4.1", "192.168.4.2"]
    assert saved["lab_rhsm_org_id"] == "998877"
    assert saved["lab_iso_datastore"] == saved["lab_vcenter_datastore"]
    # lab.sh stops to ask when this line is absent, even if it is empty.
    assert saved["lab_ad_named_admin_username"] == ""


def test_a_first_run_that_is_cut_short_asks_everything_again(tmp_path, monkeypatch):
    def give_up(_):
        raise KeyboardInterrupt
    monkeypatch.setattr(console, "ask", give_up)
    cut_short = Settings(tmp_path)
    with pytest.raises(KeyboardInterrupt):
        cut_short.ask_missing()
    assert not cut_short.saved


def test_a_used_file_is_asked_only_what_has_no_default(settings, monkeypatch):
    settings.replace_file("lab_vcenter_server: vcenter.lab.test\nlab_rhsm_org_id: \"1234567\"\n")
    asked = []
    monkeypatch.setattr(console, "ask", lambda q: asked.append(q.split(" (")[0]) or ANSWERS.get(asked[-1], ""))
    settings.ask_missing()
    assert asked == [q.name for q in read_questions(GROUP_VARS / "local.yml.example")
                     if q.name in (*ANSWERS, "lab_naming_prefix") and q.name != "lab_vcenter_server"]


def test_secret_ids_are_found_by_name(settings):
    names = ["vc-testlab-svc@vsphere.local", "svc-testlab-seed", "testlab-admin-password", "svc-ansible", "repo-admin",
             "testlab-dsrm-password", "gitlab-admin", "svc-gitlab", "redhat-offline-token", "opnsense-api-key", "opnsense-api-secret"]
    ids = {name: str(uuid.uuid4()) for name in names}
    bitwarden.fill_secret_ids(settings, ids)
    assert settings.get("lab_bws_vcenter_password_id") == ids["vc-testlab-svc@vsphere.local"]
    assert settings.get("lab_bws_named_admin_password_id") == UNSET_ID  # optional, and not in Bitwarden
    assert settings.missing() == []


def test_every_secret_has_a_name_to_look_for():
    secrets = [q for q in read_questions(GROUP_VARS / "local.yml.example") if q.is_secret_id]
    assert secrets and all(q.secret_name for q in secrets)


@pytest.mark.parametrize("value", ["plain", "my key", "998877", "a: b", 'say "hi"', "", True, 4, ["10.0.0.0/8", "x y"]])
def test_values_survive_being_written(value):
    text = to_yaml(value)
    assert yaml.safe_load(f"key: {text}") == {"key": value}
    assert "\n" not in text and not text.startswith("'")


def test_the_disc_holds_the_install_and_nothing_secret(settings):
    keys = ["ssh-ed25519 AAAA one", "ssh-ed25519 BBBB two"]
    iso = pycdlib.PyCdlib()
    iso.open_fp(io.BytesIO(disc.build_disc(settings, keys)))
    assert iso.pvd.volume_identifier.strip() == b"OEMDRV"
    files = {}
    for name in ("ks.cfg", "bootstrap-aap01.sh", "local.yml"):
        content = io.BytesIO()
        iso.get_file_from_iso_fp(content, rr_path=f"/{name}")
        files[name] = content.getvalue().decode()
    kickstart = files["ks.cfg"]
    assert "--ip=192.168.8.192 --netmask=255.255.255.0 --gateway=192.168.8.1" in kickstart
    assert "--nameserver=192.168.4.1,192.168.4.2 --hostname=italxnaap01.testlab.private" in kickstart
    assert [line for line in kickstart.splitlines() if line.startswith("sshkey")] == [
        f'sshkey --username=labadmin "{key}"' for key in keys]
    assert "s/^method=.*/method=disabled/" in kickstart  # IPv6 off
    assert "\r" not in files["bootstrap-aap01.sh"]
    assert files["local.yml"] == settings.path.read_text()


def test_a_machine_is_recognised_in_either_byte_order_and_no_other():
    machine = uuid.uuid4()
    vm = types.SimpleNamespace(config=types.SimpleNamespace(uuid=str(machine)))
    assert VCenter.is_machine(vm, str(machine))
    assert VCenter.is_machine(vm, str(uuid.UUID(bytes_le=machine.bytes)))
    assert not VCenter.is_machine(vm, str(uuid.uuid4()))
    assert not VCenter.is_machine(vm, "")


def machine(name, mark="", address=None):
    options = [types.SimpleNamespace(key=MARK, value=mark)] if mark else []
    return types.SimpleNamespace(name=name, config=types.SimpleNamespace(extraConfig=options),
                                 guest=types.SimpleNamespace(net=[], ipAddress=address))


@pytest.mark.parametrize("vm", [machine("AAP01", mark="installing"), machine("AAP01", address="192.168.8.192"),
                                machine("italxnaap01")])
def test_the_control_node_is_found_by_mark_address_or_name(settings, vm):
    vcenter = VCenter.__new__(VCenter)
    vcenter.settings, vcenter.datacenter = settings, None
    vcenter.all = lambda *_: [machine("other", address="192.168.8.50"), machine("off"), vm]
    assert vcenter.control_node() is vm
    vcenter.all = lambda *_: [machine("other", address="192.168.8.50")]
    assert vcenter.control_node() is None


def test_two_possible_control_nodes_stop_everything(settings):
    vcenter = VCenter.__new__(VCenter)
    vcenter.settings, vcenter.datacenter = settings, None
    vcenter.all = lambda *_: [machine("ITALXNAAP01", mark="ready"), machine("AAP01", address="192.168.8.192")]
    with pytest.raises(console.Stop, match="AAP01, ITALXNAAP01"):
        vcenter.control_node()


def test_a_used_file_without_a_prefix_is_asked_for_one_until_it_fits(settings, monkeypatch):
    kept = "\n".join(line for line in settings.path.read_text().splitlines() if not line.startswith("lab_naming_prefix"))
    settings.replace_file(kept)
    answers = iter(["TOOLONG", "A_B", "ACME"])
    monkeypatch.setattr(console, "ask", lambda _: next(answers))
    settings.ask_missing()
    assert settings.node()["fqdn"] == "acmelxnaap01.testlab.private"
    settings.ask_missing()  # nothing left to ask, so no answer is taken


def test_saved_files_are_found_under_any_earlier_name():
    names = ["italxnaap01-20260102-000000.tar.gz", "aap01-20260103-000000.tar.gz", "notes.tar.gz"]
    assert max(filter(node.saved_date, names), key=node.saved_date) == "aap01-20260103-000000.tar.gz"


def test_only_the_newest_saved_set_is_counted():
    top = "testlab-backups/gitlab/"
    assert node.repositories_in([f"{top}20260101-000000/a.bundle", f"{top}20260102-000000/a.bundle",
                                 f"{top}20260102-000000/b.bundle", f"{top}20260102-000000/refs.txt"]) == 2
    assert node.repositories_in(["testlab-logs/x.log"]) == 0


def stand_in(tmp_path, monkeypatch, mark, answer="aap01.testlab.private", save=lambda: None):
    """A launcher whose vCenter and AAP01 only write down what is asked of them."""
    launcher, done = testlab.Launcher(tmp_path), []
    launcher.vcenter = types.SimpleNamespace(
        address=lambda _: "192.0.2.10", control_node=lambda: types.SimpleNamespace(
            name="AAP01", runtime=types.SimpleNamespace(powerState="poweredOn")), mark=lambda vm: mark, power_on=lambda vm: None,
        delete_control_node=lambda vm: done.append("delete"), close=lambda: None)
    monkeypatch.setattr(console, "ask", lambda _: answer)
    monkeypatch.setattr(node.Node, "answers", lambda _: True)
    monkeypatch.setattr(node.Node, "connect_or_explain", lambda _: None)
    monkeypatch.setattr(node.Node, "not_kept", lambda _: [])
    monkeypatch.setattr(node.Node, "saved_repositories", lambda _: 9)
    for name, step in {"gather": lambda command: None, "prove_identity": lambda vm: done.append("prove"),
                       "has_run_lab": lambda: False, "fetch_settings": lambda: done.append("settings"), "save": lambda: done.append("save") or save(),
                       "follow": lambda what, confirm: done.append(f"{what} {confirm}"),
                       "unregister": lambda: done.append("unregister")}.items():
        monkeypatch.setattr(launcher, name, step)
    return launcher, done


def test_destroy_saves_before_it_deletes(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "ready")
    launcher.destroy()
    assert done == ["prove", "settings", "destroy all testlab.private", "save", "unregister", "delete"]


def test_an_aap01_built_by_hand_is_treated_as_used(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "")
    launcher.destroy()
    assert "prove" in done and "save" in done


def test_destroy_deletes_nothing_without_the_full_name(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "ready", answer="testlab.private")
    with pytest.raises(console.Stop):
        launcher.destroy()
    assert done == ["prove", "settings"]


def test_destroy_keeps_aap01_when_saving_fails(tmp_path, monkeypatch):
    def fail():
        raise console.Stop("no room")
    launcher, done = stand_in(tmp_path, monkeypatch, "ready", save=fail)
    with pytest.raises(console.Stop):
        launcher.destroy()
    assert "delete" not in done


def test_an_unfinished_install_is_deleted_without_saving(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "installing")
    launcher.destroy()
    assert done == ["unregister", "delete"]


def answers(monkeypatch, *given):
    """Give these answers in turn. One question too many fails the test."""
    left = iter(given)
    monkeypatch.setattr(console, "ask", lambda _: next(left))
    return left


THREE = Offer(("one", "two", "three"), ("one", "two", "three"))


@pytest.mark.parametrize("typed, picked", [(["2"], "two"), (["9", "two", "3"], "three"), ([""], "three")])
def test_a_list_takes_only_a_number_on_it(tmp_path, monkeypatch, typed, picked):
    fresh = Settings(tmp_path)
    answers(monkeypatch, *typed)
    offer = Offer(THREE.values, THREE.labels, suggested="three")
    assert fresh.ask_if_needed("lab_vcenter_datastore", offer)
    assert fresh.get("lab_vcenter_datastore") == picked


def test_a_list_of_one_is_not_a_question(tmp_path, monkeypatch):
    fresh = Settings(tmp_path)
    answers(monkeypatch)
    assert not fresh.ask_if_needed("lab_vcenter_datacenter", Offer(("Home",), ("Home",)))
    assert fresh.get("lab_vcenter_datacenter") == "Home"


def test_a_saved_name_is_asked_about_only_once_it_is_gone(settings, monkeypatch):
    settings.set("lab_vcenter_datastore", "two")
    answers(monkeypatch, "1")
    assert not settings.ask_if_needed("lab_vcenter_datastore", THREE)
    settings.set("lab_vcenter_datastore", "four")
    assert settings.ask_if_needed("lab_vcenter_datastore", THREE)
    assert yaml.safe_load(settings.path.read_text())["lab_vcenter_datastore"] == "one"


def test_an_iso_that_is_not_uploaded_keeps_its_usual_name(tmp_path, monkeypatch):
    fresh = Settings(tmp_path)
    usual = fresh.get("lab_iso_rhel_9")
    answers(monkeypatch, "2")
    fresh.ask_if_needed("lab_iso_rhel_9", Offer(("win.iso",), ("win.iso",), take_only=False, none_fits="None"))
    assert fresh.get("lab_iso_rhel_9") == usual


@pytest.mark.parametrize("name, wrong, right", [
    ("lab_upstream_dns", "192.168.4", "192.168.4.1"), ("lab_admin_cidrs", "192.168.3.7/24", "192.168.3.0/24"),
    ("lab_rhsm_org_id", "my org", "998877"), ("lab_vcenter_server", "https://vc.lab.test/ui", "vc.lab.test"),
    ("lab_vcenter_username", "administrator", "administrator@lab.test")])
def test_an_answer_that_cannot_be_right_is_asked_again(tmp_path, monkeypatch, name, wrong, right):
    left = answers(monkeypatch, wrong, right)
    Settings(tmp_path).ask_if_needed(name)
    assert not list(left)


def test_port_groups_are_suggested_by_vlan(settings):
    vcenter = types.SimpleNamespace(port_groups=lambda: {"Management": 0, "VLAN-8": 8, "VLAN-9": 9, "Trunk": None})
    offer = Choices(vcenter, settings)("lab_resource_portgroup")
    assert offer.suggested == "VLAN-8"
    assert offer.labels == ("Management  (VLAN 0)", "Trunk", "VLAN-8  (VLAN 8)", "VLAN-9  (VLAN 9)")


def test_vcenter_accounts_are_found_among_the_secrets():
    assert accounts(["repo-admin", "svc@lab.test"]).values == ("svc@lab.test",)
    assert accounts(["repo-admin"]) is None


def test_settings_from_aap01_keep_what_only_this_computer_has(tmp_path, monkeypatch, settings):
    launcher = testlab.Launcher(tmp_path)
    launcher.settings.set("lab_naming_prefix", "ACME")
    monkeypatch.setattr(launcher.node, "need", lambda command, what:
                        "lab_vcenter_datacenter: Theirs" if "local.yml" in command else "ssh-ed25519 AAAA me")
    launcher.fetch_settings()
    assert launcher.settings.get("lab_vcenter_datacenter") == "Theirs"
    assert launcher.settings.get("lab_naming_prefix") == "ACME"


@pytest.mark.parametrize("command, power, message", [
    ("destroy", "poweredOn", "does not answer this computer"), ("build", "poweredOn", "does not answer this computer"),
    ("check", "poweredOff", "switched off")])
def test_an_aap01_out_of_reach_is_said_not_asked_around(tmp_path, monkeypatch, command, power, message):
    launcher = testlab.Launcher(tmp_path)
    vm = types.SimpleNamespace(name="AAP01", runtime=types.SimpleNamespace(powerState=power))
    launcher.vcenter = types.SimpleNamespace(
        control_node=lambda: vm, mark=lambda _: "ready", power_on=lambda _: None, address=lambda _: "192.0.2.10",
        close=lambda: None)
    monkeypatch.setattr(node.Node, "answers", lambda _: False)
    answers(monkeypatch)
    with pytest.raises(console.Stop, match=message):
        launcher.find_settings(command)


def test_an_unfinished_aap01_that_refuses_this_computer_is_not_taken_for_unused(tmp_path, monkeypatch):
    def refuse(_):
        raise node.NotAllowed
    monkeypatch.setattr(node.Node, "connect", refuse)
    monkeypatch.setattr(node.Node, "connect_or_explain", lambda _: None)
    monkeypatch.setattr(node.Node, "run", lambda *_: (0, ""))
    assert testlab.Launcher(tmp_path).has_run_lab()


def suggestions(settings, vms=(), seen=None):
    """Choices for a vCenter whose VMs have these addresses."""
    return Choices(types.SimpleNamespace(addresses_in_use=lambda: dict(vms), network_of=lambda _: seen), settings)


def test_addresses_follow_the_network_that_was_given(tmp_path):
    fresh = Settings(tmp_path)
    fresh.set("lab_resource_network", "10.20.30.0/24")
    offers = suggestions(fresh)
    assert offers("lab_resource_gateway").suggested == "10.20.30.1"
    fresh.set("lab_resource_gateway", "10.20.30.1")
    assert offers("lab_resource_range_start").suggested == "10.20.30.190"
    fresh.set("lab_resource_range_start", "10.20.30.50")
    assert [server["ip_address"] for server in fresh.servers()][:3] == ["10.20.30.50", "10.20.30.51", "10.20.30.52"]


def test_addresses_in_use_are_neither_suggested_nor_taken(tmp_path):
    fresh = Settings(tmp_path)
    offer = suggestions(fresh, {"192.168.8.195": "printer", "192.168.8.241": "nas"})("lab_resource_range_start")
    assert offer.suggested == "192.168.8.230"
    assert "192.168.8.195 (printer)" in offer.fault("192.168.8.190")


def test_the_network_comes_from_vms_already_on_the_port_group(settings):
    seen = (ipaddress.ip_network("10.1.0.0/24"), "10.1.0.254")
    settings.set("lab_servers_network", "10.1.0.0/24")
    offers = suggestions(settings, seen=seen)
    assert offers("lab_servers_network").suggested == "10.1.0.0/24"
    assert offers("lab_servers_gateway").suggested == "10.1.0.254"


@pytest.mark.parametrize("name, wrong", [
    ("lab_resource_network", "192.168.8.0/25"), ("lab_resource_network", "192.168.8.1/24"),
    ("lab_servers_network", "192.168.8.0/24"), ("lab_resource_gateway", "192.168.7.1"),
    ("lab_resource_range_start", "192.168.8.246"), ("lab_resource_range_start", "192.168.8.1"),
    ("lab_domain", "testlab"), ("lab_domain", "averylonglabname1.private")])
def test_a_network_that_cannot_work_is_refused(tmp_path, name, wrong):
    fresh = Settings(tmp_path)
    assert fresh.fault(name, wrong)
    assert not fresh.fault(name, fresh.get(name))


def test_without_settings_only_the_mark_counts(tmp_path):
    vcenter = VCenter.__new__(VCenter)
    vcenter.settings, vcenter.datacenter = Settings(tmp_path), None
    lookalike, marked = machine("ITALXNAAP01", address="192.168.8.192"), machine("whatever", mark="ready")
    vcenter.all = lambda *_: [lookalike]
    assert vcenter.control_node() is None
    vcenter.all = lambda *_: [lookalike, marked]
    assert vcenter.control_node() is marked


def test_without_settings_no_name_or_address_is_assumed(tmp_path):
    launcher = testlab.Launcher(tmp_path)
    assert (launcher.node.name, launcher.node.address) == ("the control node", "")
    assert not launcher.node.answers()
    with pytest.raises(node.NoAnswer):
        launcher.node.connect()


def test_an_unmarked_control_node_is_asked_about_even_if_switched_off(tmp_path, monkeypatch):
    launcher = testlab.Launcher(tmp_path)
    old = types.SimpleNamespace(name="AAP01", runtime=types.SimpleNamespace(powerState="poweredOff"))
    launcher.vcenter = types.SimpleNamespace(
        control_node=lambda: None, lookalikes=lambda: [old], address=lambda _: "", close=lambda: None)
    answers(monkeypatch, "1")
    assert launcher.find_node() is old
    assert launcher.find_node() is old  # not asked twice
    assert launcher.node.name == "AAP01"


def test_a_control_node_is_recognised_by_role_or_install_disc(settings):
    def vm(name, disc=""):
        made = machine(name)
        backing = vim.vm.device.VirtualCdrom.IsoBackingInfo(fileName=disc)
        made.config.hardware = types.SimpleNamespace(device=[types.SimpleNamespace(backing=backing)])
        return made
    vcenter = VCenter.__new__(VCenter)
    vcenter.settings, vcenter.datacenter = settings, None
    vcenter.all = lambda *_: [vm("aap01"), vm("ACMELXPAAP02"), vm("AAPL-WEB"), vm("control", "[ds] x/aap01-oemdrv.iso")]
    assert [found.name for found in vcenter.lookalikes()] == ["aap01", "ACMELXPAAP02", "control"]


# ── What the lab needs ──────────────────────────────────────────────────────

def test_the_readme_gives_the_size_the_servers_add_up_to(settings):
    size, readme = settings.size(), (LAUNCHER.parent / "README.md").read_text(encoding="utf-8")
    assert f"{size['cpu']} virtual CPUs, {size['memory']} GB of memory and {size['disk']:,} GB of disk" in readme
    assert f"needs {settings.get('lab_min_free_gb')} GB free" in readme


@pytest.fixture
def opnsense():
    """A firewall that answers as each test tells it to: path to (status, body)."""
    replies = {"firewall/filter/getRule": (200, {"rule": dict.fromkeys(firewall.RULE_FIELDS, "")})}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = replies.get(self.path.removeprefix("/api/").split("?")[0], (200, {}))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield replies, lambda: firewall.faults(f"http://127.0.0.1:{server.server_port}/", "key", "secret", True)
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize("path, status, body, said", [
    ("", 200, {}, ""),
    ("firewall/alias/searchItem", 401, {}, "refused the API key"),
    ("firewall/category/searchItem", 403, {}, "Firewall: Categories"),
    ("firewall/filter/getRule", 404, {}, "Firewall: Rules [new]"),
    ("firewall/filter/getRule", 200, {"rule": {"interface": ""}}, "destination_net"),
    ("firewall/alias/searchItem", 200, b"<html>", "not the OPNsense API"),
])
def test_a_firewall_the_lab_cannot_use_is_named(opnsense, path, status, body, said):
    replies, ask = opnsense
    if path:
        replies[path] = status, body
    found = ask()
    assert said in found[0] if said else found == []


def test_a_firewall_this_computer_cannot_reach_is_not_a_fault(opnsense):
    replies, ask = opnsense
    replies["firewall/alias/searchItem"] = 500, {}
    with pytest.raises(firewall.NotAsked):
        ask()
    with pytest.raises(firewall.NotAsked):
        firewall.faults("https://127.0.0.1:1", "key", "secret", True)


@pytest.mark.parametrize("version, memory, notes", [("8.0.3", 128, 0), ("7.0.3", 128, 2), ("9.0.0", 32, 3)])
def test_an_untested_vsphere_or_a_small_host_is_said(tmp_path, monkeypatch, version, memory, notes):
    launcher, said = testlab.Launcher(tmp_path), []
    monkeypatch.setattr(console, "warn", said.append)
    launcher.vcenter = types.SimpleNamespace(
        content=types.SimpleNamespace(about=types.SimpleNamespace(version=version)), close=lambda: None)
    launcher.note_untested(types.SimpleNamespace(
        name="esxi", config=types.SimpleNamespace(product=types.SimpleNamespace(version=version)),
        summary=types.SimpleNamespace(hardware=types.SimpleNamespace(memorySize=memory * 1024 ** 3))))
    assert len(said) == notes


# ── Who may sign in to AAP01 ────────────────────────────────────────────────

def test_every_key_aap01_accepts_is_kept_for_the_next_one(tmp_path, monkeypatch, settings):
    launcher = testlab.Launcher(tmp_path)
    own, mine = launcher.node.public_key, "ssh-ed25519 AAAAmine my key"
    monkeypatch.setattr(launcher.node, "need", lambda command, what:
                        "lab_domain: lab.test" if "local.yml" in command else f"# a comment\n{mine}\n\n{own}\n")
    launcher.fetch_settings()
    saved = yaml.safe_load(launcher.settings.path.read_text())
    assert saved["lab_control_node_ssh_public_keys"] == [mine, own]
    assert sorted(launcher.ssh_keys()) == sorted([own, mine])


def test_only_missing_keys_are_added_to_aap01(tmp_path, monkeypatch, settings):
    aap01, sent = testlab.Launcher(tmp_path).node, []
    monkeypatch.setattr(aap01, "need", lambda command, what, send=b"":
                        sent.append(send) if ">>" in command else "ssh-ed25519 AAAAold laptop")
    assert aap01.allow(["ssh-ed25519 AAAAold renamed", "ssh-ed25519 AAAAnew"]) == ["ssh-ed25519 AAAAnew"]
    assert sent == [b"\nssh-ed25519 AAAAnew\n"]
    assert aap01.allow(["ssh-ed25519 AAAAold"]) == [] and len(sent) == 1


# ── An AAP01 built by an earlier version ────────────────────────────────────

class SmallVM:
    """A running VM that keeps what is done to it."""

    def __init__(self, cpu, memory_mb, stubborn=False):
        self.name, self.done, self.stubborn = "AAP01", [], stubborn
        self.config = types.SimpleNamespace(hardware=types.SimpleNamespace(numCPU=cpu, memoryMB=memory_mb))
        self.runtime = types.SimpleNamespace(powerState="poweredOn")

    def ShutdownGuest(self):
        self.done.append("shut down")
        if not self.stubborn:
            self.runtime.powerState = "poweredOff"

    def ReconfigVM_Task(self, spec):
        self.done.append((spec.numCPUs, spec.memoryMB))
        return types.SimpleNamespace(info=types.SimpleNamespace(state="success", result=None))

    def PowerOnVM_Task(self):
        self.done.append("power on")
        return types.SimpleNamespace(info=types.SimpleNamespace(state="success", result=None))


def growing(tmp_path, monkeypatch, running=False):
    launcher = testlab.Launcher(tmp_path)
    launcher.vcenter = VCenter.__new__(VCenter)
    monkeypatch.setattr(launcher, "is_running_lab", lambda: running)
    monkeypatch.setattr(launcher.node, "wait", lambda _: None)
    return launcher


def test_a_small_aap01_grows_and_a_big_one_is_left_alone(tmp_path, monkeypatch, settings):
    launcher = growing(tmp_path, monkeypatch)
    small, mixed, big = SmallVM(4, 16384), SmallVM(8, 16384), SmallVM(4, 32768)
    for vm in (small, mixed, big):
        launcher.grow_if_needed(vm)
    assert small.done == ["shut down", (4, 20480), "power on"]
    assert mixed.done == ["shut down", (8, 20480), "power on"]  # what it has more of, it keeps
    assert big.done == []


def test_an_aap01_that_is_busy_or_will_not_shut_down_is_not_changed(tmp_path, monkeypatch, settings):
    vm = SmallVM(4, 16384)
    with pytest.raises(console.Stop, match="running a lab phase"):
        growing(tmp_path, monkeypatch, running=True).grow_if_needed(vm)
    assert vm.done == []
    monkeypatch.setattr("vcenter.SHUTDOWN_SECONDS", -1)
    vm = SmallVM(4, 16384, stubborn=True)
    with pytest.raises(console.Stop, match="did not shut down"):
        growing(tmp_path, monkeypatch).grow_if_needed(vm)
    assert vm.done == ["shut down"]


@pytest.mark.skipif(not Path("/proc/self/cmdline").exists(), reason="reads /proc, as AAP01 does")
def test_a_run_on_aap01_is_recognised_until_it_ends(tmp_path, monkeypatch, settings):
    launcher, home, log = testlab.Launcher(tmp_path), tmp_path / "home", tmp_path / "gitlab-1.log"
    monkeypatch.setattr(launcher.node, "run", lambda command: (
        subprocess.run(["bash", "-c", command], cwd=home, capture_output=True, check=False).returncode, ""))
    run_file = home / node.RUN_FILE
    run_file.parent.mkdir(parents=True)
    assert not launcher.is_running_lab()  # nothing was ever run
    run_file.write_text(f"{os.getpid()}\ngitlab\n{log}\n12:00\n")
    assert not launcher.is_running_lab()  # its number is another program's now
    with subprocess.Popen(["bash", "-c", "sleep 60; :", str(log)]) as run:
        run_file.write_text(f"{run.pid}\ngitlab\n{log}\n12:00\n")
        assert launcher.is_running_lab()
        Path(f"{log}.rc").write_text("0")
        assert not launcher.is_running_lab()
        run.kill()


def test_aap01_gets_the_settings_that_came_after_it(tmp_path, monkeypatch, settings):
    launcher, sent = testlab.Launcher(tmp_path), []
    launcher.settings.set("lab_bws_redhat_token_id", str(uuid.UUID(int=7)))
    there = "\n".join(line for line in launcher.settings.path.read_text().splitlines() if "redhat_token" not in line)
    monkeypatch.setattr(launcher.node, "need", lambda command, what, send=b"": sent.append(send) if ">>" in command else there)
    launcher.pass_on_new_settings()
    assert len(sent) == 1 and f"\nlab_bws_redhat_token_id: {uuid.UUID(int=7)}\n".encode() in sent[0]


@pytest.mark.parametrize("phase, grows", [("aap", True), ("gitlab", False)])
def test_one_phase_runs_nothing_else(tmp_path, monkeypatch, settings, phase, grows):
    launcher, done = testlab.Launcher(tmp_path), []
    launcher.vcenter = types.SimpleNamespace(mark=lambda _: testlab.READY)
    monkeypatch.setattr(launcher, "find_node", lambda: "AAP01")
    for step in ("gather", "check", "create", "start", "prove_identity", "grow_if_needed", "allow_keys", "pass_on_new_settings", "follow"):
        monkeypatch.setattr(launcher, step, lambda *given, step=step: done.append((step, *given)))
    launcher.build_phase(phase)
    assert done == [("gather", "build"), ("start", "AAP01"), ("prove_identity", "AAP01"),
                    *([("grow_if_needed", "AAP01")] if grows else []), ("allow_keys",), ("pass_on_new_settings",), ("follow", phase)]


def test_one_phase_needs_a_control_node_that_is_ready(tmp_path, monkeypatch, settings):
    launcher = testlab.Launcher(tmp_path)
    launcher.vcenter = types.SimpleNamespace(mark=lambda _: testlab.INSTALLING)
    monkeypatch.setattr(launcher, "gather", lambda _: None)
    for vm in (None, "AAP01"):
        monkeypatch.setattr(launcher, "find_node", lambda vm=vm: vm)
        with pytest.raises(console.Stop, match="without a phase first"):
            launcher.build_phase("aap")


@pytest.mark.parametrize("typed, ran", [(["build"], "asks"), (["build", "all"], "all"), (["build", "aap"], "aap"),
                                        (["build", "nonsense"], None), (["check", "aap"], None),
                                        (["vpn"], "vpn"), (["vpn", "check"], "vpn check"), (["vpn", "aap"], None),
                                        (["build", "check"], None)])
def test_what_is_typed_decides_what_runs(tmp_path, monkeypatch, typed, ran):
    done = []
    monkeypatch.setenv("TESTLAB_HOME", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["testlab", *typed])
    monkeypatch.setattr(testlab.Launcher, "build", lambda _, ask_nothing=False: done.append("all" if ask_nothing else "asks"))
    monkeypatch.setattr(testlab.Launcher, "build_phase", lambda _, phase: done.append(phase))
    monkeypatch.setattr(testlab.Launcher, "vpn", lambda _: done.append("vpn"))
    monkeypatch.setattr(testlab.Launcher, "vpn_check", lambda _: done.append("vpn check"))
    if ran:
        assert testlab.main() == 0
        assert done == [ran]
    else:
        with pytest.raises(SystemExit):
            testlab.main()
        assert not done


@pytest.mark.parametrize("picked, ask_nothing, ran", [
    (testlab.PHASES.index("aap"), False, ["phase aap"]),
    (len(testlab.PHASES), False, ["asked", "check"]),
    (None, True, ["check"])])
def test_a_lab_that_is_there_is_asked_which_phase(tmp_path, monkeypatch, settings, picked, ask_nothing, ran):
    launcher, done = testlab.Launcher(tmp_path), []
    launcher.vcenter = types.SimpleNamespace(mark=lambda _: testlab.READY)
    monkeypatch.setattr(launcher, "unfinished", lambda _: "")

    def check():
        done.append("check")
        raise console.Stop("far enough")

    def choose(labels):
        assert len(labels) == len(testlab.PHASES) + 1
        if picked == len(testlab.PHASES):
            done.append("asked")
        return picked

    monkeypatch.setattr(launcher, "gather", lambda _: None)
    monkeypatch.setattr(launcher, "find_node", lambda: "AAP01")
    monkeypatch.setattr(launcher, "check", check)
    monkeypatch.setattr(launcher, "run_phase", lambda phase: done.append(f"phase {phase}"))
    monkeypatch.setattr(console, "choose", choose)
    try:
        launcher.build(ask_nothing)
    except console.Stop:
        pass
    assert done == ran


@pytest.mark.parametrize("answer, phase", [((0, "gitlab\n"), "gitlab"), ((1, "No such file"), ""), ((0, "nonsense"), "")])
def test_a_build_that_did_not_finish_carries_on(tmp_path, monkeypatch, settings, answer, phase):
    launcher, done = testlab.Launcher(tmp_path), []
    launcher.vcenter = types.SimpleNamespace(mark=lambda _: testlab.READY)
    launcher.node = types.SimpleNamespace(name="AAP01", run=lambda _: answer)
    monkeypatch.setattr(launcher, "gather", lambda _: None)
    monkeypatch.setattr(launcher, "find_node", lambda: "AAP01")
    monkeypatch.setattr(console, "choose", lambda _: testlab.PHASES.index("aap"))
    for step in ("start", "prove_identity", "allow_keys", "pass_on_new_settings"):
        monkeypatch.setattr(launcher, step, lambda *_: None)
    for step in ("grow_if_needed", "follow"):
        monkeypatch.setattr(launcher, step, lambda given, step=step: done.append((step, given)))
    launcher.build()
    assert done == [("grow_if_needed", "AAP01"), ("follow", "all" if phase else "aap")]


@pytest.mark.parametrize("command", ["watch", "follow"])
@pytest.mark.parametrize("ends", [-1, OSError("reset"), KeyboardInterrupt()])
def test_a_lost_connection_does_not_look_like_a_failed_run(tmp_path, monkeypatch, settings, capsys, command, ends):
    def run(*_, **__):
        if isinstance(ends, BaseException):
            raise ends
        return ends, ""
    monkeypatch.setenv("TESTLAB_HOME", str(tmp_path))
    monkeypatch.setenv("TESTLAB_WATCH", "the exact command")
    monkeypatch.setattr(sys, "argv", ["testlab", "watch"])
    monkeypatch.setattr(testlab.Launcher, "gather", lambda *_: None)
    monkeypatch.setattr(node.Node, "name", "AAP01", raising=False)
    monkeypatch.setattr(node.Node, "connect_or_explain", lambda _: None)
    monkeypatch.setattr(node.Node, "run", run)
    if command == "follow":
        monkeypatch.setattr(testlab.Launcher, "watch", lambda self: self.follow("aap"))
    assert testlab.main() != 0
    shown = capsys.readouterr().err
    assert "STILL RUNNING" in shown and "AAP01" in shown and "the exact command" in shown and "STOPPED" not in shown


# ── VPN ─────────────────────────────────────────────────────────────────────

class OneAnswer:
    """An AAP01 that lab.sh vpn has run on."""

    name, address = "ITALXNAAP01", "192.168.8.192"
    local_address = "192.168.3.7"

    def connect_or_explain(self):
        pass

    def need(self, command, what):
        self.asked = command
        return f"[Interface]\nPrivateKey = {vpn.KEY_HERE}"

    def close(self):
        pass


def with_vpn(tmp_path, monkeypatch, settings):
    launcher = testlab.Launcher(tmp_path)
    launcher.node, ran = OneAnswer(), {}
    monkeypatch.setattr(vpn, "only_on_windows", lambda: None)
    monkeypatch.setattr(vpn.socket, "gethostname", lambda: "My_LAPTOP 7.home")
    monkeypatch.setattr(launcher, "follow", lambda what, options="": ran.update(what=what, options=options))
    monkeypatch.setattr(vpn, "install", lambda tunnel, home: ran.update(tunnel=tunnel))
    return launcher, ran


def test_the_private_key_stays_on_this_computer(tmp_path, monkeypatch, settings):
    launcher, ran = with_vpn(tmp_path, monkeypatch, settings)
    launcher.vpn()
    private = re.search(r"PrivateKey = (\S{43}=)\n", ran["tunnel"])[1]
    sent = json.loads(shlex.split(ran["options"])[1])
    assert ran["what"] == "vpn" and sent["lab_vpn_device"] == "My_LAPTOP-7"
    assert launcher.node.asked == "cat .config/testlab/vpn/My_LAPTOP-7.conf"
    assert private not in ran["options"] and sent["lab_vpn_public_key"] != private


def test_the_vpn_is_not_set_up_again_through_itself(tmp_path, monkeypatch, settings):
    launcher, ran = with_vpn(tmp_path, monkeypatch, settings)
    launcher.node.local_address = "10.99.8.2"
    with pytest.raises(console.Stop, match="would cut it off"):
        launcher.vpn()
    assert not ran


@pytest.mark.parametrize("own, finds, said", [
    ("10.99.8.2", "192.168.8.192", []),
    ("192.168.3.7", "192.168.8.192", ["ITALXNAAP01 answers, but not through", "vCenter answers, but not through"]),
    ("10.99.8.2", "192.168.8.1", ["italxnaap01.testlab.private is not found"]),
    (None, "192.168.8.192", ["ITALXNAAP01 does not answer", "vCenter does not answer"]),
])
def test_the_check_tells_the_vpn_from_being_at_home(monkeypatch, settings, own, finds, said):
    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def getsockname(self):
            return own, 50000

    def connect(*_, **__):
        if own is None:
            raise TimeoutError("timed out")
        return Connection()
    monkeypatch.setattr(vpn.socket, "create_connection", connect)
    monkeypatch.setattr(vpn.socket, "gethostbyname", lambda name: finds)
    found = vpn.problems(settings, OneAnswer())
    assert len(found) == len(said) and all(text.startswith(start) for text, start in zip(found, said))


@pytest.mark.parametrize("result, fault", [("DONE", None), ("winget could not install it.", "winget could not"),
                                           (None, "it was not approved")])
def test_the_tunnel_file_is_gone_whatever_the_installer_says(tmp_path, monkeypatch, result, fault):
    def elevated(*_, **__):
        assert (tmp_path / "home-lab.conf").read_text() == "the tunnel"
        if result:
            (tmp_path / "vpn-install.log").write_text(result + "\n", encoding="utf-8-sig")
    monkeypatch.setattr(vpn.subprocess, "run", elevated)
    if fault:
        with pytest.raises(console.Stop, match=fault):
            vpn.install("the tunnel", tmp_path)
    else:
        vpn.install("the tunnel", tmp_path)
    assert not (tmp_path / "home-lab.conf").exists()
