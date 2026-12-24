"""Tests for the launcher that need no vCenter, Bitwarden or AAP01."""

import io
import sys
import types
import uuid
from pathlib import Path

import pycdlib
import pytest
import yaml

LAUNCHER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(LAUNCHER))

import bitwarden  # noqa: E402
import console  # noqa: E402
import disc  # noqa: E402
import node  # noqa: E402
import testlab  # noqa: E402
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
             "testlab-dsrm-password", "gitlab-admin", "svc-gitlab", "opnsense-api-key", "opnsense-api-secret"]
    ids = {name: str(uuid.uuid4()) for name in names}
    bitwarden.fill_secret_ids(settings, types.SimpleNamespace(ids_by_name=lambda: ids))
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
    vcenter._all = lambda *_: [machine("other", address="192.168.8.50"), machine("off"), vm]
    assert vcenter.control_node() is vm
    vcenter._all = lambda *_: [machine("other", address="192.168.8.50")]
    assert vcenter.control_node() is None


def test_two_possible_control_nodes_stop_everything(settings):
    vcenter = VCenter.__new__(VCenter)
    vcenter.settings, vcenter.datacenter = settings, None
    vcenter._all = lambda *_: [machine("ITALXNAAP01", mark="ready"), machine("AAP01", address="192.168.8.192")]
    with pytest.raises(console.Stop, match="AAP01, ITALXNAAP01"):
        vcenter.control_node()


def test_a_used_file_without_a_prefix_is_asked_for_one_until_it_fits(settings, monkeypatch):
    kept = "\n".join(line for line in settings.path.read_text().splitlines() if not line.startswith("lab_naming_prefix"))
    settings.replace_file(kept)
    settings.ask_missing(building=False)  # a destroy names nothing, so it does not ask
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
        control_node=lambda: types.SimpleNamespace(name="AAP01"), mark=lambda vm: mark, power_on=lambda vm: None,
        delete_control_node=lambda vm: done.append("delete"), close=lambda: None)
    monkeypatch.setattr(console, "ask", lambda _: answer)
    monkeypatch.setattr(node.Node, "answers", lambda _: True)
    monkeypatch.setattr(node.Node, "connect_or_explain", lambda _: None)
    monkeypatch.setattr(node.Node, "not_kept", lambda _: [])
    for name, step in {"gather": lambda **_: None, "prove_identity": lambda vm: done.append("prove"),
                       "has_run_lab": lambda: False, "save": lambda: done.append("save") or save(),
                       "follow": lambda what, confirm: done.append(f"{what} {confirm}"),
                       "unregister": lambda: done.append("unregister")}.items():
        monkeypatch.setattr(launcher, name, step)
    return launcher, done


def test_destroy_saves_before_it_deletes(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "ready")
    launcher.destroy()
    assert done == ["prove", "destroy all testlab.private", "save", "unregister", "delete"]


def test_an_aap01_built_by_hand_is_treated_as_used(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "")
    launcher.destroy()
    assert "prove" in done and "save" in done


def test_destroy_deletes_nothing_without_the_full_name(tmp_path, monkeypatch):
    launcher, done = stand_in(tmp_path, monkeypatch, "ready", answer="testlab.private")
    with pytest.raises(console.Stop):
        launcher.destroy()
    assert done == ["prove"]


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
