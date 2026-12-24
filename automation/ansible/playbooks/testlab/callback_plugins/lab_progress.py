# =============================================================================
# lab_progress: Ansible's normal screen output, plus signs of life
# =============================================================================
# lab.sh turns this on. It is the default output with two differences:
#
#   - a step that takes longer than a minute says so every minute, with the
#     servers it is still waiting for:
#         ... still running after 4m: DC02
#   - a step that checks something again and again says what it is doing and how
#     long it will go on, instead of "FAILED - RETRYING":
#         ... waiting, 5m so far (check 10 of 120): localhost
#
# Steps run with lab_live_command show their own progress.
# =============================================================================

from __future__ import annotations

import threading
import time

from ansible import constants as C
from ansible.plugins.callback.default import CallbackModule as Default

DOCUMENTATION = """
name: lab_progress
type: stdout
short_description: default output that shows long steps are still running
description:
  - The default output, plus a line every minute while a step is running.
extends_documentation_fragment:
  - default_callback
  - result_format_callback
"""

QUIET_SECONDS = 60


def minutes(seconds):
    return f'{int(seconds // 60)}m' if seconds >= 60 else f'{int(seconds)}s'


class CallbackModule(Default):

    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = 'stdout'
    CALLBACK_NAME = 'lab_progress'

    def __init__(self):
        super().__init__()
        self._guard = threading.Lock()
        self._running = {}       # host => when its current task started
        self._spoke = time.monotonic()
        self._ended = threading.Event()
        threading.Thread(target=self._beat, daemon=True).start()

    # ── Every minute ─────────────────────────────────────────────────────────
    def _beat(self):
        while not self._ended.wait(1):
            now = time.monotonic()
            with self._guard:
                if not self._running or now - max(self._spoke, min(self._running.values())) < QUIET_SECONDS:
                    continue
                longest = now - min(self._running.values())
                hosts = ', '.join(sorted(self._running))
                self._spoke = now
            self._display.display(f'    ... still running after {minutes(longest)}: {hosts}', color=C.COLOR_DEBUG)

    def _start(self, host, task):
        with self._guard:
            if task.action != 'lab_live_command':
                self._running[host.get_name()] = time.monotonic()

    def _stop(self, result):
        host = getattr(result, 'host', None) or result._host
        with self._guard:
            self._running.pop(host.get_name(), None)

    # ── What Ansible reports ─────────────────────────────────────────────────
    def v2_runner_on_start(self, host, task):
        self._start(host, task)
        super().v2_runner_on_start(host, task)

    def v2_runner_on_ok(self, result):
        self._stop(result)
        super().v2_runner_on_ok(result)

    def v2_runner_on_failed(self, result, ignore_errors=False):
        self._stop(result)
        super().v2_runner_on_failed(result, ignore_errors)

    def v2_runner_on_skipped(self, result):
        self._stop(result)
        super().v2_runner_on_skipped(result)

    def v2_runner_on_unreachable(self, result):
        self._stop(result)
        super().v2_runner_on_unreachable(result)

    def v2_runner_retry(self, result):
        data = getattr(result, 'result', None) or result._result
        host = (getattr(result, 'host', None) or result._host).get_name()
        now = time.monotonic()
        with self._guard:
            waited = now - self._running.get(host, now)
            self._spoke = now
        text = f"    ... waiting, {minutes(waited)} so far (check {data['attempts']} of {data['retries']}): {self.host_label(result)}"
        # A check that went wrong, rather than one that says "not yet".
        if data.get('failed') or data.get('rc'):
            reason = data.get('stderr') or data.get('msg') or 'failed'
            text += f". Last answer: {' '.join(str(reason).split())[:200]}"
        self._display.display(text, color=C.COLOR_DEBUG)

    def v2_playbook_on_stats(self, stats):
        self._ended.set()
        super().v2_playbook_on_stats(stats)
