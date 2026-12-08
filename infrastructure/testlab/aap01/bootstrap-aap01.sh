#!/usr/bin/env bash
# =============================================================================
# bootstrap-aap01.sh — turn a fresh AAP01 into the lab's Ansible control node
# =============================================================================
# Run once as the admin user after the unattended install, then again at any
# time: every step checks what is already done.
#
#   ~/testlab-seed/bootstrap-aap01.sh
#
# It registers the Red Hat subscription with the activation key in local.yml
# (lab_rhsm_org_id, lab_rhsm_activation_key), or asks for your Red Hat login
# if those are not set. It asks once for the Bitwarden machine account token
# and saves it only in ~/.config/testlab/bws-token, readable by you alone.
#
# Then it installs Ansible and the lab's collections in a Python virtual
# environment, clones the monorepo, puts local.yml in place and runs the
# first two lab playbooks (vCenter foundation and the ISO library check).
# =============================================================================
set -euo pipefail

REPO_URL="${REPO_URL:-https://github.com/IT-Architect-UK/monorepo.git}"
REPO_DIR="${REPO_DIR:-$HOME/monorepo}"
VENV_DIR="${VENV_DIR:-$HOME/venvs/testlab}"
SEED_DIR="$HOME/testlab-seed"
TOKEN_FILE="$HOME/.config/testlab/bws-token"
LOCAL_YML="$REPO_DIR/automation/ansible/inventory/testlab/group_vars/all/local.yml"

step() { printf '\n\033[1;36m== %s\033[0m\n' "$*"; }
ok()   { printf '   \033[32mOK\033[0m %s\n' "$*"; }

# Value of a flat "key: value" line in the seeded local.yml, quotes removed.
# Prints nothing if the key is missing.
seed_value() {
  sed -nE "s/^$1:[[:space:]]*[\"']?([^\"'#]*[^\"'#[:space:]])[\"']?[[:space:]]*(#.*)?$/\1/p" \
    "$SEED_DIR/local.yml" 2>/dev/null | head -n 1
}

# ── 1. Red Hat subscription ──────────────────────────────────────────────────
step "Red Hat subscription"
if sudo subscription-manager identity >/dev/null 2>&1; then
  :
elif rhsm_org="$(seed_value lab_rhsm_org_id)" && rhsm_key="$(seed_value lab_rhsm_activation_key)" \
     && [[ -n "$rhsm_org" && -n "$rhsm_key" ]]; then
  sudo subscription-manager register --org "$rhsm_org" --activationkey "$rhsm_key"
else
  read -rp "   Red Hat login (developers.redhat.com username): " rh_user
  # subscription-manager asks for the password itself, so it never appears
  # on a command line or in shell history.
  sudo subscription-manager register --username "$rh_user"
fi
sudo subscription-manager identity >/dev/null && ok "registered"

# ── 2. Packages ──────────────────────────────────────────────────────────────
step "Packages"
sudo dnf -y -q install git tar python3.12 python3.12-pip
ok "git, Python 3.12"

# ── 3. Monorepo ──────────────────────────────────────────────────────────────
step "Monorepo"
if [[ -d "$REPO_DIR/.git" ]]; then
  git -C "$REPO_DIR" pull --ff-only --quiet
  ok "updated $REPO_DIR"
else
  git clone --quiet --depth 1 "$REPO_URL" "$REPO_DIR"
  ok "cloned to $REPO_DIR"
fi

# ── 4. Ansible and collections ───────────────────────────────────────────────
step "Ansible"
[[ -d "$VENV_DIR" ]] || python3.12 -m venv "$VENV_DIR"
# shellcheck source=/dev/null
source "$VENV_DIR/bin/activate"
pip install --quiet --upgrade pip
pip install --quiet -r "$REPO_DIR/infrastructure/testlab/control-node-requirements.txt"
ansible-galaxy collection install --upgrade -r "$REPO_DIR/automation/ansible/requirements.yml" >/dev/null
ok "$(ansible --version | head -1)"

# ── 5. Lab settings ──────────────────────────────────────────────────────────
step "Lab settings"
if [[ -f "$LOCAL_YML" ]]; then
  ok "local.yml already in place"
elif [[ -f "$SEED_DIR/local.yml" ]]; then
  install -m 0600 "$SEED_DIR/local.yml" "$LOCAL_YML"
  ok "local.yml copied from the install disc"
else
  echo "   No local.yml found. Copy one to $LOCAL_YML and run this again." >&2
  exit 1
fi

# ── 6. Bitwarden token ───────────────────────────────────────────────────────
step "Bitwarden"
if [[ -s "$TOKEN_FILE" ]]; then
  ok "token already stored"
else
  install -d -m 0700 "$(dirname "$TOKEN_FILE")"
  read -rsp "   Paste the Bitwarden machine account access token: " token; echo
  ( umask 077 && printf '%s\n' "$token" > "$TOKEN_FILE" )
  unset token
  ok "token saved to $TOKEN_FILE"
fi
# Load the token and the virtual environment in every new shell.
# shellcheck disable=SC2016  # written literally to .bashrc, expanded there
profile_line='[ -f ~/.config/testlab/bws-token ] && export BWS_ACCESS_TOKEN="$(cat ~/.config/testlab/bws-token)"'
grep -qxF "$profile_line" "$HOME/.bashrc" || echo "$profile_line" >> "$HOME/.bashrc"
venv_line="source $VENV_DIR/bin/activate"
grep -qxF "$venv_line" "$HOME/.bashrc" || echo "$venv_line" >> "$HOME/.bashrc"
BWS_ACCESS_TOKEN="$(cat "$TOKEN_FILE")"
export BWS_ACCESS_TOKEN

# ── 7. First lab run ─────────────────────────────────────────────────────────
step "First lab run"
cd "$REPO_DIR/automation/ansible"
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-foundation.yml
if ! ansible-playbook -i inventory/testlab playbooks/testlab/check-sources.yml; then
  echo
  echo "   vCenter is set up, but the ISO library is not complete yet (see above)."
  echo "   Upload the missing ISO(s), then run this script again."
  exit 1
fi

step "AAP01 is ready as the lab control node"
