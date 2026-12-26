# =============================================================================
# lab_live_command: run a long command and show what it is doing
# =============================================================================
# Ansible normally shows nothing until a task has ended, so a package update
# that takes twenty minutes looks the same as one that hangs. This action
# starts the command in the background on the server, reads its output every
# few seconds, and shows the latest line:
#
#     GITLAB01    3m 20s  Upgrading : glibc-common-2.34-270.el9.x86_64 120/490
#
# The command does not depend on the SSH connection staying up: every look is a
# new, short one.
#
#   - name: Apply every available update
#     lab_live_command:
#       argv: [dnf, -y, upgrade]
#     register: updates
#     changed_when: "'Nothing to do.' not in updates.stdout"
#
# Options:
#   argv            the command, as a list (no shell)
#   show            only show lines that match this regular expression, for a
#                   command whose other output is noise or not for the screen
#   errors          a regular expression for the line that says what went wrong,
#                   for a command whose last line does not. The message then has
#                   the last such line and what is around it
#   stall_minutes   stop it when it has shown nothing new for this long, and
#                   fail with stalled=true (default: lab_progress_stall_minutes)
#
# Returns rc, stdout (the last 400 lines, output and errors together), start
# and end like the command module, and stalled.
# =============================================================================

from __future__ import annotations

import re
import shlex
import time

from ansible.errors import AnsibleActionFail, AnsibleConnectionFailure
from ansible.plugins.action import ActionBase
from ansible.utils.display import Display

display = Display()

LOOK_SECONDS = 5       # between two looks at the output
SHOW_SECONDS = 15      # at most one new line on screen per server in this time
QUIET_SECONDS = 60     # with nothing new, say so this often
RETURN_LINES = 400
ERROR_LINES = (4, 12)  # how much to show before and after the line that matches "errors"
ERROR_WIDTH = 1500     # and how much of each line

# Its own session, so it outlives the connection that starts it and can be
# stopped as a whole. The exit code appears in one step, once it has ended.
# Only this folder is private: the command gets the usual umask, because what it
# makes may have to be readable by others.
START = r"""
mask=$(umask)
umask 077
dir=$(mktemp -d /var/tmp/lab-live.XXXXXXXX) || exit 1
: > "$dir/log"
LC_ALL=C.UTF-8 setsid sh -c '
  dir=$1 mask=$2; shift 2
  echo $$ > "$dir/pid"
  umask "$mask"
  "$@" > "$dir/log" 2>&1 < /dev/null
  echo $? > "$dir/rc.new"; mv "$dir/rc.new" "$dir/rc"
' sh "$dir" "$mask" {command} > /dev/null 2>&1 < /dev/null &
echo "DIR=$dir"
"""

# Exit code (if it ended), whether it still runs, size of the output, last part.
LOOK = r"""
dir={dir}
echo "RC=$(cat "$dir/rc" 2>/dev/null)"
if [ ! -s "$dir/pid" ] || kill -0 "$(cat "$dir/pid")" 2>/dev/null; then echo RUNNING=yes; else echo RUNNING=no; fi
echo "SIZE=$(wc -c < "$dir/log")"
echo OUTPUT
tail -c 2000 "$dir/log"
"""

STOP = r"""
pid=$(cat {dir}/pid)
kill -TERM "-$pid" 2>/dev/null
for i in 1 2 3 4 5 6 7 8 9 10; do kill -0 "-$pid" 2>/dev/null || exit 0; sleep 1; done
kill -KILL "-$pid" 2>/dev/null
"""


def last_line(text, show=None):
    """The newest line worth showing, tidied up ('' if there is none)."""
    text = re.sub(r'\x1b\[[0-9;?]*[A-Za-z]', '', text).replace('\r', '\n')
    lines = [' '.join(line.split()) for line in text.split('\n')]
    # Without letters or digits it is a ruler, not news.
    lines = [line for line in lines if re.search(show or r'\w', line)]
    return lines[-1][:150] if lines else ''


def what_went_wrong(output, errors=None):
    """The part of the output that says why the command failed."""
    lines = output.splitlines()
    found = [number for number, line in enumerate(lines) if errors and re.search(errors, line)]
    if not found:
        return last_line(output)
    before, after = ERROR_LINES
    part = lines[max(0, found[-1] - before):found[-1] + after + 1]
    return '\n' + '\n'.join(line[:ERROR_WIDTH] for line in part).strip()


def duration(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    return f'{minutes}m {seconds:02d}s'


class ActionModule(ActionBase):

    _supports_check_mode = True
    _VALID_ARGS = frozenset(('argv', 'show', 'errors', 'stall_minutes'))

    def _sh(self, script):
        result = self._low_level_execute_command(script, executable='/bin/sh')
        # Over SSH with sudo there is a terminal, which ends lines with CR LF.
        result['stdout'] = result['stdout'].replace('\r\n', '\n')
        return result

    def _look(self, directory):
        """One look at the command, or None if the server did not answer."""
        try:
            result = self._sh(LOOK.replace('{dir}', directory))
        except AnsibleConnectionFailure:
            return None
        head, found, output = result['stdout'].partition('OUTPUT\n')
        if not found:
            return None
        look = dict(re.findall(r'^(RC|RUNNING|SIZE)=(.*)$', head, re.M))
        look['OUTPUT'] = output
        return look

    def _show(self, started, text):
        host = self._task_vars['inventory_hostname']
        display.display(f'    {host:<10} {duration(time.monotonic() - started):>7}  {text}')

    def run(self, tmp=None, task_vars=None):
        result = super().run(tmp, task_vars)
        self._task_vars = task_vars
        argv = self._task.args.get('argv')
        if not isinstance(argv, list) or not argv:
            raise AnsibleActionFail('argv must be a list with the command and its arguments')
        stall = 60 * float(self._task.args.get('stall_minutes', task_vars.get('lab_progress_stall_minutes', 20)))
        if self._task.check_mode:
            return dict(result, changed=False, skipped=True, stdout='', msg='not run in check mode')

        command = ' '.join(shlex.quote(str(word)) for word in argv)
        start = self._sh(START.replace('{command}', command))
        found = re.search(r'^DIR=(/var/tmp/lab-live\.\w+)', start['stdout'], re.M)
        if not found:
            raise AnsibleActionFail(f"could not start it: {start['stderr'] or start['stdout']}")
        directory = found.group(1)

        started = news = shown = time.monotonic()
        size, line, shown_line, rc, stalled = '0', '', '', None, False
        while rc is None:
            time.sleep(LOOK_SECONDS)
            look, now = self._look(directory), time.monotonic()
            if look:
                if look['SIZE'] != size:
                    size, news = look['SIZE'], now
                    line = last_line(look['OUTPUT'], self._task.args.get('show')) or line
                if look['RC']:
                    rc = int(look['RC'])
                    break
                if look['RUNNING'] == 'no':
                    # It may have ended between the two checks: look once more.
                    look = self._look(directory)
                    if look and not look['RC']:
                        rc = -1
                        result['msg'] = 'it was stopped before it finished (was the server restarted?)'
                        break
            if now - news >= stall:
                stalled = True
                if look:
                    self._sh(STOP.replace('{dir}', directory))
                rc = -1
                result['msg'] = (f'nothing new for {duration(now - news)}, so it was stopped. Last output: {line or "none"}'
                                 if look else f'the server has not answered for {duration(now - news)}')
            elif line != shown_line and now - shown >= SHOW_SECONDS:
                self._show(started, line)
                shown, shown_line = now, line
            elif now - shown >= QUIET_SECONDS:
                state = 'nothing new' if look else 'server does not answer'
                self._show(started, f'{state} for {duration(now - news)}, still waiting. Last: {line or "no output yet"}')
                shown = now

        output = ''
        if not stalled or look:
            try:
                output = self._sh(f'tail -n {RETURN_LINES} {directory}/log; rm -rf {directory}')['stdout']
            except AnsibleConnectionFailure:
                pass
        if rc > 0:
            result['msg'] = f'exit code {rc}: {what_went_wrong(output, self._task.args.get("errors"))}'
        return dict(result, cmd=argv, rc=rc, stalled=stalled, failed=rc != 0, changed=True,
                    stdout=output.rstrip('\n'), stdout_lines=output.splitlines())
