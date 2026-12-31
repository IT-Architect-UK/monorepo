"""lab.sh's summary names the failure that stopped a run, not one that a step ignored."""

import re
import subprocess
from pathlib import Path

LAB_SH = Path(__file__).resolve().parents[5] / "infrastructure/testlab/lab.sh"

IGNORED = """TASK [agent : Ask the agent] *****
fatal: [LINUX1]: FAILED! => {"changed": false, "msg": "nobody listens"}
...ignoring
failed: [LINUX2] (item=one) => {"changed": false, "msg": "nobody listens"}
...ignoring

"""
STOPPED = """TASK [agent : Compare the version] *****
[ERROR]: Task failed: no version
fatal: [LINUX1]: FAILED! => {"changed": false, "msg": "no version"}
fatal: [LINUX2 -> localhost]: FAILED! => {"changed": false, "msg": "no version"}

"""
RECOVERED = """TASK [Try the first way] *****
fatal: [WINDOWS1]: FAILED! => {"changed": false, "msg": "the first way is shut"}

"""
LAST = """TASK [Fail the run if any test failed] *****
fatal: [localhost]: FAILED! => {
    "assertion": "failures == 0",
    "result": {
        "seen": 2
    },
    "msg": "2 test(s) failed."
}

"""
RECAP = """PLAY RECAP *****
LINUX1                     : ok=41   changed=15   unreachable=0    failed=1    skipped=31   rescued=0    ignored=1
LINUX2                     : ok=41   changed=15   unreachable=0    failed=1    skipped=31   rescued=0    ignored=1
WINDOWS1                   : ok=14   changed=11   unreachable=0    failed=0    skipped=1    rescued=1    ignored=0
localhost                  : ok=20   changed=3    unreachable=0    failed=1    skipped=8    rescued=0    ignored=0
"""


def failures(log):
    function = re.search(r"^failures\(\) \{.*?^\}$", LAB_SH.read_text(encoding="utf-8"), re.M | re.S).group()
    return subprocess.run(["bash", "-c", function + "\nfailures"], input=log, text=True, check=True, capture_output=True).stdout


def test_shows_what_stopped_the_run_and_what_failed_later():
    assert failures(IGNORED + RECOVERED + STOPPED + LAST + RECAP) == (
        "Line 10: TASK [agent : Compare the version]\n"
        "LINUX1, LINUX2: no version\n"
        "\n"
        "Failed after that:\n"
        "Line 15: TASK [Fail the run if any test failed]: localhost\n"
        "\n"
        "The last one says:\n"
        "2 test(s) failed.\n")


def test_reads_a_result_over_several_lines():
    assert failures(LAST) == "Line 1: TASK [Fail the run if any test failed]\nlocalhost: 2 test(s) failed.\n"


def test_a_server_that_does_not_answer_counts_even_where_failures_are_ignored():
    log = IGNORED.replace("FAILED! => {\"changed\"", "UNREACHABLE! => {\"changed\"", 1)
    assert "LINUX1: nobody listens" in failures(log)


def test_a_playbook_that_does_not_start():
    assert failures("[ERROR]: the playbook could not be found\n") == "Line 1: [ERROR]: the playbook could not be found\n"
