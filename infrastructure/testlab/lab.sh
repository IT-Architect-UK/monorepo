#!/usr/bin/env bash
# =============================================================================
# lab.sh — run one test lab phase, end to end, with one command
# =============================================================================
# Run on the control node (AAP01) as the lab admin user:
#
#   ~/monorepo/infrastructure/testlab/lab.sh <phase> [extra ansible-playbook options]
#
#   ~/monorepo/infrastructure/testlab/lab.sh identity           # build it
#   ~/monorepo/infrastructure/testlab/lab.sh network --check    # preview only
#   ~/monorepo/infrastructure/testlab/lab.sh destroy repositories   # undo one phase
#
# What it does, in order:
#   1. pulls the latest code from GitHub (fast-forward only)
#   2. updates Python packages and Ansible collections if their lists changed
#   3. asks for any Bitwarden secret ID the phase needs that local.yml lacks,
#      and saves your answer there (IDs are not secrets; the passwords stay
#      in Bitwarden)
#   4. runs the phase, showing everything and saving a full log in
#      ~/testlab-logs/<phase>-<date>-<time>.log
#   5. prints a short summary: the phase's own results, the play recap and,
#      if something failed, the failure. That summary is what to share.
#
# Phases are the tags in automation/ansible/playbooks/testlab/testlab-create.yml.
# "destroy <phase>" runs playbooks/testlab/testlab-destroy-<phase>.yml instead,
# for the phases that have one (DESTROYABLE), after you type the lab domain.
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
UNSET_ID="00000000-0000-0000-0000-000000000000"
PHASES="foundation sources network identity repositories gitlab"
DESTROYABLE="repositories gitlab"

say()  { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
die()  { printf '\n\033[1;31mSTOPPED: %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
  echo "Usage: $(basename "$0") <phase> [ansible-playbook options]"
  echo "       $(basename "$0") destroy <phase>"
  echo "Phases: $PHASES"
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

# Settings each phase needs before it can run.
phase_settings() {
  case "$1" in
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
  esac
}

# ── Main ─────────────────────────────────────────────────────────────────────

[[ $# -ge 1 ]] || usage
ACTION=create
if [[ "$1" == destroy ]]; then
  ACTION=destroy; shift
  [[ $# -ge 1 ]] || usage
  [[ " $DESTROYABLE " == *" $1 "* ]] || { echo "No destroy for phase: $1"; usage; }
fi
PHASE="$1"; shift
[[ " $PHASES " == *" $PHASE "* ]] || { echo "Unknown phase: $PHASE"; usage; }
# Logs and the summary are named after what ran: "identity", "destroy-repositories".
RUN_NAME="$PHASE"; [[ "$ACTION" == create ]] || RUN_NAME="destroy-$PHASE"
[[ -f "$LOCAL_YML" ]] || die "No local.yml at $LOCAL_YML. See infrastructure/testlab/docs/phase-0-prerequisites.md."

say "1/5  Latest code"
before="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
git -C "$REPO_DIR" pull --ff-only --quiet || die "git pull failed. Local changes in $REPO_DIR? Check with: git -C $REPO_DIR status"
after="$(git -C "$REPO_DIR" rev-parse --short HEAD)"
if [[ "$before" == "$after" ]]; then echo "Up to date at $after."; else echo "Updated $before -> $after."; fi
git -C "$REPO_DIR" log -1 --format='Latest: %h %s (%cr)'
# The pull may have changed this script; re-run the new copy once.
if [[ "$before" != "$after" && -z "${LAB_SH_REEXEC:-}" ]]; then
  if [[ "$ACTION" == destroy ]]; then LAB_SH_REEXEC=1 exec "$0" destroy "$PHASE" "$@"; fi
  LAB_SH_REEXEC=1 exec "$0" "$PHASE" "$@"
fi

say "2/5  Python packages and Ansible collections"
[[ -d "$VENV_DIR" ]] || die "No Python environment at $VENV_DIR. Run infrastructure/testlab/aap01/bootstrap-aap01.sh first."
# shellcheck disable=SC1091  # created by bootstrap-aap01.sh
source "$VENV_DIR/bin/activate"
mkdir -p "$STATE_DIR"
deps_hash="$(cat "$REPO_DIR/infrastructure/testlab/control-node-requirements.txt" "$ANSIBLE_DIR/requirements.yml" | sha256sum | cut -d' ' -f1)"
if [[ "$(cat "$STATE_DIR/deps.sha256" 2>/dev/null)" != "$deps_hash" ]]; then
  echo "The dependency lists changed: updating (a minute or two)."
  pip install --quiet --upgrade -r "$REPO_DIR/infrastructure/testlab/control-node-requirements.txt"
  ansible-galaxy collection install --upgrade -r "$ANSIBLE_DIR/requirements.yml" >/dev/null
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
  say "3/5  Settings for the $PHASE phase"
  phase_settings "$PHASE"
  echo "local.yml has everything this phase needs."
  playbook=(playbooks/testlab/testlab-create.yml --tags "$PHASE")
else
  say "3/5  Confirm: destroy the $PHASE phase"
  domain="$(local_value lab_domain)"
  [[ -n "$domain" ]] || domain="$(sed -n -E 's/^lab_domain:[[:space:]]*"?([^"#]*)"?.*$/\1/p' "$LAB_YML" | xargs)"
  [[ -t 0 ]] || die "No terminal to confirm on."
  read -r -p "This deletes what the $PHASE phase built. Type $domain to go on: " answer
  [[ "$answer" == "$domain" ]] || die "Not confirmed. Nothing was changed."
  playbook=(playbooks/testlab/testlab-destroy-"$PHASE".yml -e "confirm_destroy=$domain")
fi

say "4/5  Running: $RUN_NAME"
mkdir -p "$LOG_DIR"
chmod 700 "$LOG_DIR"
log="$LOG_DIR/$RUN_NAME-$(date +%Y%m%d-%H%M%S).log"
summary="$LOG_DIR/$RUN_NAME-summary.txt"
rm -f "$summary"
started="$(date '+%H:%M')"
echo "Started $started. Full log: $log"
cd "$ANSIBLE_DIR"
set +e
ansible-playbook -i inventory/testlab "${playbook[@]}" "$@" 2>&1 | tee "$log"
rc="${PIPESTATUS[0]}"
set -e

say "5/5  Summary: $RUN_NAME, started $started, finished $(date '+%H:%M')"
echo "Code: $(git -C "$REPO_DIR" log -1 --format='%h %s')"
if [[ -f "$summary" ]]; then
  echo
  cat "$summary"
fi
echo
sed -n '/^PLAY RECAP/,/^$/p' "$log"
if [[ "$rc" -ne 0 ]]; then
  echo "FAILED (exit code $rc). First failure:"
  # The task name line and the error, without the full dump.
  grep -n -m 1 -B 3 -A 6 -E '^(fatal|failed):|FAILED!|ERROR!' "$log" | cut -c1-400 || true
fi
echo
echo "Full log: $log"
exit "$rc"
