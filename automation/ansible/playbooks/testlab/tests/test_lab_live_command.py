"""What lab_live_command says about a command that failed."""

import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).parent.parent / "action_plugins" / "lab_live_command.py"
spec = importlib.util.spec_from_file_location("lab_live_command", PLUGIN)
live = importlib.util.module_from_spec(spec)
spec.loader.exec_module(live)

OUTPUT = """TASK [Ensure the proxy is ready]
fatal: [aap]: FAILED! => {"msg": "Connection refused"}

PLAY RECAP
aap : ok=719 failed=1"""


def test_the_error_is_shown_with_its_task_and_not_only_the_last_line():
    told = live.what_went_wrong(OUTPUT, "^(fatal|failed): |ERROR")
    assert "Ensure the proxy is ready" in told and "Connection refused" in told


def test_without_a_matching_line_the_last_one_is_shown():
    assert live.what_went_wrong(OUTPUT) == "aap : ok=719 failed=1"
    assert live.what_went_wrong(OUTPUT, "^never") == "aap : ok=719 failed=1"
