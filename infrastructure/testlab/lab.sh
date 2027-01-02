#!/usr/bin/env bash
# =============================================================================
# lab.sh — build or destroy the test lab, or one phase of it, with one command
# =============================================================================
# Run on the control node (AAP01) as the lab admin user:
#
#   ~/monorepo/infrastructure/testlab/lab.sh <phase> [extra ansible-playbook options]
#
#   ~/monorepo/infrastructure/testlab/lab.sh identity           # build it
#   ~/monorepo/infrastructure/testlab/lab.sh network --check    # preview only
#   ~/monorepo/infrastructure/testlab/lab.sh destroy repositories   # undo one phase
#
#   ~/monorepo/infrastructure/testlab/lab.sh destroy registrations   # remove
#                              # servers that no longer exist from Red Hat
#
#   ~/monorepo/infrastructure/testlab/lab.sh ipv6           # turn IPv6 off, or back
#                              # on, on the servers that exist (lab_disable_ipv6)
#
#   ~/monorepo/infrastructure/testlab/lab.sh vpn            # the VPN into the lab.
#                              # testlab.ps1 vpn, on the laptop, runs this for you
#
#   ~/monorepo/infrastructure/testlab/lab.sh destroy all   # remove the whole lab
#   ~/monorepo/infrastructure/testlab/lab.sh all           # build every phase, in order
#   ~/monorepo/infrastructure/testlab/lab.sh all --full    # and never leave any out
#
# The run does not depend on your connection. Closing the window, losing the
# network or Ctrl+C only stops showing it. From any computer signed in here:
#
#   ~/monorepo/infrastructure/testlab/lab.sh watch    # show the current run, or
#                                                     # the last one's summary
#   ~/monorepo/infrastructure/testlab/lab.sh names    # show the server names
#   ~/monorepo/infrastructure/testlab/lab.sh stop     # end the current run
#
# What it does, in order:
#   1. pulls the latest code from GitHub (fast-forward only)
#   2. updates Python packages and Ansible collections if their lists changed
#   3. asks for any Bitwarden secret ID the phase needs that local.yml lacks,
#      and saves your answer there (IDs are not secrets; the passwords stay
#      in Bitwarden). The first run also asks for your company prefix, which
#      starts every server name
#   4. runs the phase, showing everything and saving a full log in
#      ~/testlab-logs/<phase>-<date>-<time>.log
#   5. prints a short summary: the phase's own results, the play recap and,
#      if something failed, the failure. That summary is what to share.
#
# Phases are the tags in automation/ansible/playbooks/testlab/testlab-create.yml.
# "destroy <phase>" runs playbooks/testlab/testlab-destroy-<phase>.yml instead,
# for the phases that have one (DESTROYABLE), after you type the lab domain.
#
# "all" runs each phase as its own playbook run, exactly as on its own, stops at
# the first that fails and ends with one summary of them all. After a failure or a
# "stop", the next "all" starts at the phase that did not finish; "all --full" goes
# over every phase whatever happened before. "destroy all" runs
# playbooks/testlab/testlab-destroy.yml: everything except this control node.
# =============================================================================
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ANSIBLE_DIR="$REPO_DIR/automation/ansible"
LOCAL_YML="$ANSIBLE_DIR/inventory/testlab/group_vars/all/local.yml"
LAB_YML="$ANSIBLE_DIR/inventory/testlab/group_vars/all/lab.yml"
VENV_DIR="${VENV_DIR:-$HOME/venvs/testlab}"
TOKEN_FILE="$HOME/.config/testlab/bws-token"
LOG_DIR="$HOME/testlab-logs"
STATE_DIR="$HOME/.cache/testlab"
RUN_FILE="$STATE_DIR/current-run"
RESUME_FILE="$STATE_DIR/resume-at"   # the phase an unfinished "all" has still to pass
UNSET_ID="00000000-0000-0000-0000-000000000000"
PHASES="foundation sources network identity repositories gitlab aap monitoring templates"   # in build order
CHANGES="ipv6 vpn"   # changes to a lab that exists; never part of "all"
DESTROYABLE="repositories gitlab aap monitoring templates registrations vpn"   # registrations: unused ones at Red Hat, not a phase
PHASE_MARK="######## Phase"   # starts each phase in the log of "all"

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
die()  { printf '\n\033[1;31mSTOPPED: %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
  echo "Usage: $(basename "$0") <phase> [ansible-playbook options]"
  echo "       $(basename "$0") destroy <phase>"
  echo "       $(basename "$0") all [--full] | destroy all"
  echo "       $(basename "$0") watch | stop | names"
  echo "Phases: $PHASES"
  echo "Changes to a lab that exists: $CHANGES"
  echo "Can be destroyed on their own: $DESTROYABLE"
  exit 2
}

# ── Settings in local.yml ────────────────────────────────────────────────────

# Current value of a top-level setting in local.yml ("" if absent).
local_value() {
  sed -n -E "s/^$1:[[:space:]]*\"?([^\"#]*)\"?.*$/\1/p" "$LOCAL_YML" | tail -n 1 | xargs
}

# Set a top-level setting in local.yml: replace its line, or add it at the end.
set_local_value() {
  local name="$1" value="$2" comment="$3"
  if grep -q -E "^$name:" "$LOCAL_YML"; then
    sed -i -E "s|^$name:.*$|$name: $value|" "$LOCAL_YML"
  else
    printf '\n# %s\n%s: %s\n' "$comment" "$name" "$value" >> "$LOCAL_YML"
  fi
}

# Ask for a Bitwarden secret ID unless local.yml already has a real one.
#   need_secret_id <setting> <secret name in Bitwarden> <what it is> [optional]
need_secret_id() {
  local name="$1" secret="$2" what="$3" optional="${4:-}" current answer
  current="$(local_value "$name")"
  if [[ -n "$current" && "$current" != "$UNSET_ID" ]]; then return; fi
  # An optional ID already answered with "skip" stays skipped.
  if [[ -n "$optional" && "$current" == "$UNSET_ID" ]]; then return; fi
  [[ -t 0 ]] || die "$name is not set in local.yml, and there is no terminal to ask on."
  echo
  echo "Bitwarden secret '$secret' ($what)."
  while true; do
    if [[ -n "$optional" ]]; then
      read -r -p "Paste its ID, or press Enter to skip: " answer
      [[ -z "$answer" ]] && answer="$UNSET_ID" && break
    else
      read -r -p "Paste its ID: " answer
    fi
    [[ "$answer" =~ ^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$ ]] && break
    echo "That is not a secret ID (it looks like 8-4-4-4-12 hex digits). Try again."
  done
  set_local_value "$name" "$answer" "Bitwarden secret ID: $secret ($what)."
  echo "Saved $name in local.yml."
}

# Ask for a plain setting (not a secret) unless local.yml already sets it.
#   need_setting <setting> <question>
need_setting() {
  local name="$1" question="$2" answer
  [[ -n "$(local_value "$name")" ]] && return
  [[ -t 0 ]] || die "$name is not set in local.yml, and there is no terminal to ask on."
  echo
  while [[ -z "${answer:-}" ]]; do read -r -p "$question: " answer; done
  set_local_value "$name" "\"$answer\"" "$question"
  echo "Saved $name in local.yml."
}

# Work out the server names into file $1, or everything wrong with them. Any
# more arguments go to ansible-playbook.
work_out_names() {
  local file="$1" output
  shift
  : > "$file"
  output="$(cd "$ANSIBLE_DIR" && ansible-playbook -i inventory/testlab playbooks/testlab/testlab-names.yml \
    -e "lab_names_file=$file" "$@" 2>&1)" && return
  # Not even the reason was written: something else is wrong.
  [[ -s "$file" ]] || die "Could not work out the server names: $output"
  return 1
}

# Ask once for the company prefix at the start of every server name.
need_naming_prefix() {
  local names answer default
  [[ -n "$(local_value lab_naming_prefix)" ]] && return
  default="$(sed -n -E 's/^lab_naming_prefix:[[:space:]]*"?([^"#]*)"?.*$/\1/p' "$LAB_YML" | xargs)"
  # Nobody to ask: the default stands, and the question waits for next time.
  [[ -t 0 ]] || { echo "Server names start with $default (lab_naming_prefix)."; return; }
  names="$(mktemp)"
  echo
  while true; do
    read -r -p "Company prefix at the start of every server name, or Enter for $default: " answer
    answer="${answer:-$default}"
    # Checked here because it goes into local.yml; the length depends on the whole name.
    if [[ ! "$answer" =~ ^[A-Za-z0-9]+$ ]]; then
      echo "Use only letters and digits."
    elif work_out_names "$names" -e "lab_naming_prefix='$answer'"; then
      break
    else
      cat "$names"; echo
    fi
  done
  set_local_value lab_naming_prefix "\"$answer\"" "Company prefix at the start of every server name."
  echo "Saved lab_naming_prefix in local.yml. The servers will be called:"
  cat "$names"; echo
  rm -f "$names"
}

# Settings each phase needs before it can run.
phase_settings() {
  local phase
  case "$1" in
    all)
      for phase in $PHASES; do phase_settings "$phase"; done
      ;;
    identity)
      need_setting lab_resource_portgroup \
        "vSphere port group for VLAN $(sed -n -E 's/^lab_resource_vlan_id:[[:space:]]*//p' "$LAB_YML") (the resource servers)"
      need_secret_id lab_bws_template_admin_password_id testlab-admin-password \
        "build Administrator, and the lab domain Administrator"
      need_secret_id lab_bws_dsrm_password_id testlab-dsrm-password \
        "Directory Services Restore Mode password"
      # Your own admin account: asked once; an empty answer means none.
      if ! grep -q -E '^lab_ad_named_admin_username:' "$LOCAL_YML"; then
        [[ -t 0 ]] || die "lab_ad_named_admin_username is not set in local.yml."
        echo
        local admin
        read -r -p "Name for your personal lab admin account (e.g. adm-yourname), or Enter for none: " admin
        set_local_value lab_ad_named_admin_username "\"$admin\"" \
          "Your personal admin account in the lab domain (empty for none)."
        if [[ -n "$admin" ]]; then
          need_secret_id lab_bws_named_admin_password_id testlab-named-admin-password \
            "password for $admin; skip and it is created disabled" optional
        fi
      fi
      ;;
    repositories)
      need_setting lab_seed_host "Host name or IP of the NAS that holds the seed store"
      # One secret, named after the seed account: its password, or its
      # private key when lab_seed_auth is ssh_key.
      local seed_user seed_auth
      seed_user="$(local_value lab_seed_username)"; seed_user="${seed_user:-svc-testlab-seed}"
      seed_auth="$(local_value lab_seed_auth)"
      if [[ "$seed_auth" == ssh_key ]]; then
        need_secret_id lab_bws_seed_password_id "$seed_user" \
          "private key of the read-only seed store account $seed_user"
      else
        need_secret_id lab_bws_seed_password_id "$seed_user" \
          "password of the read-only seed store account $seed_user"
      fi
      need_secret_id lab_bws_binary_repo_password_id svc-ansible \
        "password of svc-ansible, which downloads from the binary repository"
      need_secret_id lab_bws_binary_repo_admin_password_id repo-admin \
        "password of repo-admin, the binary repository's local administrator"
      ;;
    gitlab)
      need_secret_id lab_bws_gitlab_admin_password_id gitlab-admin \
        "password of gitlab-admin, GitLab's local administrator"
      need_secret_id lab_bws_gitlab_ldap_password_id svc-gitlab \
        "password of svc-gitlab, which GitLab looks people up in the lab domain with"
      ;;
    templates)
      need_setting lab_servers_portgroup \
        "vSphere port group for VLAN $(sed -n -E 's/^lab_servers_vlan_id:[[:space:]]*//p' "$LAB_YML") (the servers made from the template)"
      ;;
    aap)
      need_secret_id lab_bws_redhat_token_id redhat-offline-token \
        "Red Hat API token from access.redhat.com/management/api, which downloads Ansible Automation Platform"
      ;;
  esac
}

# ── Every phase in one run ───────────────────────────────────────────────────

# The phases from $1 to the last, on one line.
phases_from() {
  local rest=" $PHASES "
  echo "$1 ${rest#* "$1" }"
}

# Phase $1 has passed. If an unfinished "all" was waiting for it, the next one is
# now the place to start, and after the last there is nothing left to finish.
# shellcheck disable=SC2329  # called in the background session below
phase_passed() {
  local rest
  [[ "$(cat "$RESUME_FILE" 2>/dev/null)" == "$1" ]] || return 0
  read -r _ rest <<< "$(phases_from "$1")"
  if [[ -n "$rest" ]]; then echo "${rest%% *}" > "$RESUME_FILE"; else rm -f "$RESUME_FILE"; fi
}

# Phase $1, or "all", is about to be destroyed. An unfinished "all" that was past
# it has to build it again.
phase_destroyed() {
  local resume_at
  resume_at="$(cat "$RESUME_FILE" 2>/dev/null)" || return 0
  if [[ "$1" == all ]]; then
    rm -f "$RESUME_FILE"
  elif [[ " $PHASES " == *" $1 "* && " $(phases_from "$1") " == *" $resume_at "* ]]; then
    echo "$1" > "$RESUME_FILE"
  fi
}

# Run the phases from FIRST_PHASE on, in order, and stop at the first that fails.
#   build_all <log> [ansible-playbook options]
# Runs in the background session, where only exported names exist. The summary
# is rewritten after every phase, so a stopped run has one too.
# shellcheck disable=SC2329  # called in the background session below
build_all() {
  local log="$1" summary="$LOG_DIR/all-summary.txt" rc=0 number=0 phase begun state
  local began results="" details="" done_before=()
  shift
  began="$(date '+%Y-%m-%d %H:%M')"
  for phase in $(phases_from "$FIRST_PHASE"); do rm -f "$LOG_DIR/$phase-summary.txt"; done
  # A run with options of its own, such as --check, does not count as a build.
  if [[ $# -eq 0 ]]; then echo "$FIRST_PHASE" > "$RESUME_FILE"; fi
  for phase in $PHASES; do
    number=$((number + 1))
    if [[ " $(phases_from "$FIRST_PHASE") " != *" $phase "* ]]; then
      results+="$(printf '  %-13s passed in an earlier run' "$phase")"$'\n'
    elif [[ "$rc" -eq 0 ]]; then
      printf '\n%s %s (%s of %s), %s\n' "$PHASE_MARK" "$phase" "$number" "$(wc -w <<< "$PHASES")" "$(date '+%H:%M')"
      begun=$SECONDS state=OK
      ansible-playbook -i inventory/testlab playbooks/testlab/testlab-create.yml --tags "$phase" "${done_before[@]}" "$@" || { rc=$?; state=FAILED; }
      if [[ "$state" == OK && $# -eq 0 ]]; then phase_passed "$phase"; fi
      # Identity, and any phase that starts a run after it, goes over the directory.
      # The rest of the run need not do so again.
      case "$phase" in
        foundation | sources | network) ;;
        *) done_before=(-e lab_directory_up_to_date=true) ;;
      esac
      results+="$(printf '  %-13s %-7s %3s min' "$phase" "$state" "$(((SECONDS - begun + 30) / 60))")"$'\n'
      if [[ -f "$LOG_DIR/$phase-summary.txt" ]]; then
        details+=$'\n'"── $phase ──"$'\n'"$(cat "$LOG_DIR/$phase-summary.txt")"$'\n'
      fi
    else
      results+="$(printf '  %-13s not run' "$phase")"$'\n'
    fi
    printf 'Whole lab build   %s to %s\n%s%s' "$began" "$(date '+%H:%M')" "$results" "$details" > "$summary"
  done
  if [[ "$rc" -eq 0 ]]; then
    printf '\nEvery phase passed.\n' >> "$summary"
  elif [[ $# -eq 0 ]]; then
    printf '\nStopped at the first failure. After the fix, lab.sh all carries on from that phase.\n' >> "$summary"
  else
    printf '\nStopped at the first failure.\n' >> "$summary"
  fi
  echo "$rc" > "$log.rc"
}

# ── The current run ──────────────────────────────────────────────────────────
# RUN_FILE describes the newest run: its process, name, log and start time. The
# exit code appears next to the log, in <log>.rc, when the run has ended.

# Read RUN_FILE into run_pid, run_name, run_log and run_started.
load_run() {
  [[ -r "$RUN_FILE" ]] && { read -r run_pid; read -r run_name; read -r run_log; read -r run_started; } < "$RUN_FILE"
}

# Is it still going? The log's name on its command line rules out another
# process that got the same number later.
run_active() {
  [[ ! -f "$run_log.rc" ]] && grep -qF "$run_log" "/proc/$run_pid/cmdline" 2>/dev/null
}

# Show the run from line $1 of its log until it ends, then its summary.
follow_run() {
  trap 'printf "\n\n%s is still running. To see it again: lab.sh watch. To end it: lab.sh stop\n" "$run_name"; exit 130' INT
  tail -n "$1" -F --pid="$run_pid" "$run_log" 2>/dev/null
  trap - INT
  show_summary
}

# What went wrong in the log on standard input: the first failed step in full,
# later ones on a line each. Leaves out failures that did not stop anything:
# those a step ignores, and those the playbook recovered from. Each result is a
# long line that begins with everything the step was given, so only the reason
# is shown.
failures() {
  python3 -c '
import json, re, sys

steps, recap, broken, block, spread = [], {}, [], None, False
for number, line in enumerate(sys.stdin, 1):
    line = line.rstrip("\n")
    if re.match(r"(TASK|RUNNING HANDLER|PLAY) \[|PLAY RECAP", line):
        block = {"line": number, "name": line.rstrip("* "), "failed": [], "ignored": False}
        steps.append(block)
    elif re.match(r"\[?ERROR\b", line):
        broken.append((number, line))
    result = re.match(r"(?:fatal|failed): \[([^\] ]+)[^\]]*\](.*?) => (.*)", line)
    counts = re.match(r"(\S+)\s+: ok=.*unreachable=(\d+)\s+failed=(\d+)", line)
    if counts:
        recap[counts[1]] = counts[2] != "0" or counts[3] != "0"
    elif result and block:
        block["failed"].append([result[1], result[2], result[3]])
        spread = result[3] == "{"   # over the next lines, up to a lone bracket
    elif line == "...ignoring" and block:
        block["ignored"] = True
    elif spread:
        block["failed"][-1][2] += line
        spread = line != "}"

def reason(text):
    try:
        told = json.loads(text)
    except ValueError:
        return text
    return "\n".join(dict.fromkeys(str(told[key]).strip() for key in ("msg", "stderr") if told.get(key))) or text

found = []
for step in steps:
    left = [(host, reason(text)) for host, state, text in step["failed"]
            if recap.get(host, True) and (not step["ignored"] or "UNREACHABLE" in state)]
    if left:
        found.append((step, left))
if found:
    (step, left), later = found[0], found[1:]
    print("Line {line}: {name}".format(**step))
    said = {}
    for host, why in left:
        said.setdefault(why, []).append(host)
    for why, hosts in list(said.items())[:3]:
        print(", ".join(dict.fromkeys(hosts)) + ": " + why[:700])
    if later:
        print("\nFailed after that:")
    for step, left in later[:5]:
        print("Line {line}: {name}: ".format(**step) + ", ".join(dict.fromkeys(host for host, _ in left)))
    if later:
        # The last one is often the step that explains the first: say it all.
        print("\nThe last one says:\n" + later[-1][1][0][1][:3000])
else:
    for number, line in broken[:3]:
        print(f"Line {number}: {line[:700]}")
'
}

# The short result to share. Exits with the run's own exit code.
show_summary() {
  local rc start summary="$LOG_DIR/$run_name-summary.txt"
  rc="$(cat "$run_log.rc" 2>/dev/null || echo 130)"
  say "5/5  Summary: $run_name, started $run_started, finished $(date -r "$run_log" '+%H:%M')"
  sed -n 's/^Code: /&/p;1q' "$run_log"
  if [[ -f "$summary" ]]; then
    echo
    cat "$summary"
  fi
  echo
  # A run of every phase: only the last one it reached, where any failure is.
  start="$(grep -n "^$PHASE_MARK" "$run_log" | tail -n 1 | cut -d: -f1 || true)"
  start="${start:-1}"
  sed -n "$start,\$p" "$run_log" | sed -n -e "/^$PHASE_MARK/p" -e '/^PLAY RECAP/,/^$/p'
  if [[ "$rc" -eq 130 ]]; then
    echo "STOPPED before it finished."
  elif [[ "$rc" -ne 0 ]]; then
    echo "FAILED (exit code $rc). First failure:"
    # Blank lines in place of earlier phases keep the line numbers right.
    failures < <(sed "1,${start}s/.*//" "$run_log") || true
  fi
  echo
  echo "Full log: $run_log"
  exit "$rc"
}

# ── Main ─────────────────────────────────────────────────────────────────────

[[ $# -ge 1 ]] || usage

if [[ "$1" == watch ]]; then
  load_run || die "Nothing has been run yet."
  if run_active; then
    say "Watching: $run_name, started $run_started (Ctrl+C stops watching, not the run)"
    follow_run 40
  fi
  show_summary
elif [[ "$1" == stop ]]; then
  if ! load_run || ! run_active; then echo "Nothing is running."; exit 0; fi
  read -r -p "End $run_name, started $run_started, before it has finished? Type yes: " answer
  [[ "$answer" == yes ]] || die "Not confirmed. It is still running."
  # The whole session: Ansible and everything it started here.
  kill -TERM "-$run_pid" 2>/dev/null || true
  sleep 3
  kill -KILL "-$run_pid" 2>/dev/null || true
  [[ -f "$run_log.rc" ]] || echo 130 > "$run_log.rc"
  echo "Stopped. Run the same command again to carry on where it was."
  exit 0
fi

if [[ "$1" == names ]]; then
  [[ -f "$LOCAL_YML" ]] || die "No local.yml at $LOCAL_YML."
  # shellcheck disable=SC1091  # created by bootstrap-aap01.sh
  source "$VENV_DIR/bin/activate"
  names="$(mktemp)"
  trap 'rm -f "$names"' EXIT
  work_out_names "$names" || die "$(cat "$names")"
  cat "$names"; echo
  exit 0
fi

# Two runs at once would change the same servers, and the code under each other.
if load_run && run_active; then
  die "$run_name is already running, started $run_started. To see it: lab.sh watch"
fi

# Before the arguments are checked: a phase or word may be newer than this copy.
say "1/5  Latest code"
before="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
git -C "$REPO_DIR" pull --ff-only --quiet || die "git pull failed. Local changes in $REPO_DIR? Check with: git -C $REPO_DIR status"
after="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
if [[ "$before" == "$after" ]]; then echo "Up to date at $after."; else echo "Updated $before -> $after."; fi
git -C "$REPO_DIR" log -1 --format='Latest: %h %s (%cr)'
# The pull may have changed this script; re-run the new copy once.
if [[ "$before" != "$after" && -z "${LAB_SH_REEXEC:-}" ]]; then
  LAB_SH_REEXEC=1 exec "$0" "$@"
fi

ACTION=create
if [[ "$1" == destroy ]]; then
  ACTION=destroy; shift
  [[ $# -ge 1 ]] || usage
  [[ " $DESTROYABLE all " == *" $1 "* ]] || { echo "No destroy for phase: $1"; usage; }
fi
PHASE="$1"; shift
[[ "$ACTION" == destroy || " $PHASES $CHANGES all " == *" $PHASE "* ]] || { echo "Unknown phase: $PHASE"; usage; }
# Where "all" starts: at the phase an earlier one did not finish, if there is one.
FIRST_PHASE="${PHASES%% *}"
if [[ "$ACTION $PHASE" == "create all" ]]; then
  if [[ "${1:-}" == --full ]]; then
    shift
  elif [[ $# -eq 0 && -s "$RESUME_FILE" && " $PHASES " == *" $(cat "$RESUME_FILE") "* ]]; then
    FIRST_PHASE="$(cat "$RESUME_FILE")"
  fi
fi
# Logs and the summary are named after what ran: "identity", "destroy-repositories".
RUN_NAME="$PHASE"; [[ "$ACTION" == create ]] || RUN_NAME="destroy-$PHASE"
[[ -f "$LOCAL_YML" ]] || die "No local.yml at $LOCAL_YML. See infrastructure/testlab/docs/phase-0-prerequisites.md."

say "2/5  Python packages and Ansible collections"
[[ -d "$VENV_DIR" ]] || die "No Python environment at $VENV_DIR. Run infrastructure/testlab/aap01/bootstrap-aap01.sh first."
# shellcheck disable=SC1091  # created by bootstrap-aap01.sh
source "$VENV_DIR/bin/activate"
mkdir -p "$STATE_DIR"
deps_hash="$(cat "$REPO_DIR/infrastructure/testlab/control-node-requirements.txt" "$ANSIBLE_DIR/requirements.yml" | sha256sum | cut -d' ' -f1)"
if [[ "$(cat "$STATE_DIR/deps.sha256" 2>/dev/null)" != "$deps_hash" ]]; then
  echo "The dependency lists changed: updating (a minute or two)."
  pip install --quiet --upgrade -r "$REPO_DIR/infrastructure/testlab/control-node-requirements.txt"
  downloads="$(ansible-galaxy collection install --upgrade --no-deps -r "$ANSIBLE_DIR/requirements.yml" 2>&1)" || {
    echo "$downloads" | tail -5
    die "The Ansible collections could not be downloaded from GitHub. The lab is unchanged; run the same command again later."
  }
  echo "$deps_hash" > "$STATE_DIR/deps.sha256"
  echo "Updated."
else
  echo "Unchanged."
fi
[[ -n "${BWS_ACCESS_TOKEN:-}" ]] || { [[ -r "$TOKEN_FILE" ]] && BWS_ACCESS_TOKEN="$(cat "$TOKEN_FILE")"; } || true
[[ -n "${BWS_ACCESS_TOKEN:-}" ]] || die "No Bitwarden token: $TOKEN_FILE is missing."
export BWS_ACCESS_TOKEN
# Use the system CA bundle, which trusts the vCenter root CA.
export REQUESTS_CA_BUNDLE="${REQUESTS_CA_BUNDLE:-/etc/pki/tls/certs/ca-bundle.crt}"

if [[ "$ACTION" == create ]]; then
  say "3/5  Settings for: $PHASE"
  need_naming_prefix
  phase_settings "$PHASE"
  echo "local.yml has everything this needs."
  if [[ "$PHASE" == all && "$FIRST_PHASE" != "${PHASES%% *}" ]]; then
    echo "Carries on from the $FIRST_PHASE phase, which has not passed yet. The phases before it have,"
    echo "and are left alone. To go over every phase: lab.sh all --full"
  elif [[ "$PHASE" == all ]]; then
    echo "Goes over every phase: ${PHASES// /, }. Servers that exist are checked, not built again."
  else
    echo "Runs only the $PHASE phase. The other phases are left alone."
  fi
  playbook=(playbooks/testlab/testlab-create.yml --tags "$PHASE")
else
  what="what the $PHASE phase built"
  destroy_playbook="playbooks/testlab/testlab-destroy-$PHASE.yml"
  if [[ "$PHASE" == all ]]; then
    what="the WHOLE lab: every server except this one, and its firewall rules (the team scripts are saved first; a VPN stays)"
    destroy_playbook=playbooks/testlab/testlab-destroy.yml
  elif [[ "$PHASE" == registrations ]]; then
    what="unused registrations from your Red Hat account (add --check to only list them)"
    need_secret_id lab_bws_redhat_token_id redhat-offline-token "Red Hat API token"
  elif [[ "$PHASE" == vpn ]]; then
    what="the VPN into the lab, for every device"
  fi
  say "3/5  Confirm: destroy $PHASE"
  domain="$(local_value lab_domain)"
  [[ -n "$domain" ]] || domain="$(sed -n -E 's/^lab_domain:[[:space:]]*"?([^"#]*)"?.*$/\1/p' "$LAB_YML" | xargs)"
  # The launcher (testlab.sh, testlab.ps1) has already asked, and passes the answer on.
  answer="${LAB_CONFIRM:-}"
  if [[ -z "$answer" ]]; then
    [[ -t 0 ]] || die "No terminal to confirm on."
    read -r -p "This deletes $what. Type $domain to go on: " answer
  fi
  [[ "$answer" == "$domain" ]] || die "Not confirmed. Nothing was changed."
  phase_destroyed "$PHASE"
  playbook=("$destroy_playbook" -e "confirm_destroy=$domain")
fi

say "4/5  Running: $RUN_NAME"
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"
log="$LOG_DIR/$RUN_NAME-$(date +%Y%m%d-%H%M%S).log"
summary="$LOG_DIR/$RUN_NAME-summary.txt"
rm -f "$summary"
cd "$ANSIBLE_DIR"
# Show that long steps are still running (callback_plugins/lab_progress.py).
export ANSIBLE_CALLBACK_PLUGINS="$ANSIBLE_DIR/playbooks/testlab/callback_plugins" ANSIBLE_STDOUT_CALLBACK=lab_progress
# Ansible's own SSH options, plus a check that the other side still answers: a
# connection that dies is reported within a minute instead of waiting forever.
export ANSIBLE_SSH_ARGS="-C -o ControlMaster=auto -o ControlPersist=60s -o ServerAliveInterval=15 -o ServerAliveCountMax=3"

# A phase is chosen by its tag, which Ansible passes on to every step in it. That
# would also run the steps a collection marks "never", such as its self-tests.
# Only those in CHANGES have that mark themselves, so that they run when named and
# not with "all".
if [[ " $CHANGES " != *" $PHASE "* ]]; then export ANSIBLE_SKIP_TAGS=never; fi

echo "Code: $(git -C "$REPO_DIR" log -1 --format='%h %s')" > "$log"
# In a session of its own, so it goes on when this window closes.
export PHASES PHASE_MARK LOG_DIR RESUME_FILE FIRST_PHASE
export -f build_all phases_from phase_passed
if [[ "$RUN_NAME" == all ]]; then
  # shellcheck disable=SC2016  # expanded by the inner shell
  setsid bash -c 'build_all "$@" >> "$1" 2>&1' lab-run "$log" "$@" < /dev/null > /dev/null 2>&1 &
else
  passed=""
  if [[ "$ACTION" == create && $# -eq 0 ]]; then passed="$PHASE"; fi
  # shellcheck disable=SC2016  # expanded by the inner shell
  setsid bash -c 'log="$1" passed="$2" rc=0; shift 2; "$@" >> "$log" 2>&1 || rc=$?
    if [[ "$rc" -eq 0 && -n "$passed" ]]; then phase_passed "$passed"; fi
    echo "$rc" > "$log.rc"' lab-run "$log" "$passed" \
    ansible-playbook -i inventory/testlab "${playbook[@]}" "$@" < /dev/null > /dev/null 2>&1 &
fi
printf '%s\n' "$!" "$RUN_NAME" "$log" "$(date '+%H:%M')" > "$RUN_FILE"
load_run
echo "Started $run_started. Full log: $log"
echo "It goes on if you close this window. To see it from anywhere: lab.sh watch"
follow_run +1
