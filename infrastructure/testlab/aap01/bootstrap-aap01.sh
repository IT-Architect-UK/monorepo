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
# vCenter foundation playbook, which proves the token and vCenter login work.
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

# Value of a flat "key: value" line in local.yml (the repo copy once it is in
# place, else the one from the install disc), quotes removed. Prints nothing
# if the key is missing.
seed_value() {
  local file="$SEED_DIR/local.yml"
  [[ -f "$LOCAL_YML" ]] && file="$LOCAL_YML"
  sed -nE "s/^$1:[[:space:]]*[\"']?([^\"'#]*[^\"'#[:space:]])[\"']?[[:space:]]*(#.*)?$/\1/p" \
    "$file" 2>/dev/null | head -n 1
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
export PYTHONWARNINGS="ignore:DSA is deprecated"
[[ -d "$VENV_DIR" ]] || python3.12 -m venv "$VENV_DIR"
# shellcheck source=/dev/null
source "$VENV_DIR/bin/activate"
pip install --quiet --upgrade pip
pip install --quiet -r "$REPO_DIR/infrastructure/testlab/control-node-requirements.txt"
ansible-galaxy collection install --upgrade --no-deps -r "$REPO_DIR/automation/ansible/requirements.yml" >/dev/null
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
# Load the virtual environment, the token and the CA bundle in every new
# shell. RHEL's default ~/.bashrc sources every file in ~/.bashrc.d/.
install -d -m 0700 "$HOME/.bashrc.d"
cat > "$HOME/.bashrc.d/testlab.sh" <<PROFILE
# Written by bootstrap-aap01.sh: the lab's Ansible environment.
# RHEL's Python 3.12 venv prompt renders as "((testlab) )", so the prompt
# prefix is set here instead, once.
VIRTUAL_ENV_DISABLE_PROMPT=1 source "$VENV_DIR/bin/activate"
case "\$PS1" in "(testlab) "*) ;; *) PS1="(testlab) \$PS1" ;; esac
[ -f "$TOKEN_FILE" ] && export BWS_ACCESS_TOKEN="\$(cat "$TOKEN_FILE")"
export REQUESTS_CA_BUNDLE=/etc/pki/tls/certs/ca-bundle.crt
# ansible-core imports cryptography's DSA support, which warns on every run.
export PYTHONWARNINGS="ignore:DSA is deprecated"
PROFILE
# Earlier versions of this script appended these lines to ~/.bashrc instead.
sed -i -e '\#^source .*/venvs/testlab/bin/activate$#d' \
       -e '\#^\[ -f ~/.config/testlab/bws-token \] && export BWS_ACCESS_TOKEN=#d' \
       -e '\#^export REQUESTS_CA_BUNDLE=/etc/pki/tls/certs/ca-bundle.crt$#d' "$HOME/.bashrc"
# shellcheck disable=SC2016  # written literally, expanded by .bashrc
grep -q 'bashrc.d' "$HOME/.bashrc" || echo 'for f in ~/.bashrc.d/*; do [ -r "$f" ] && . "$f"; done' >> "$HOME/.bashrc"
ok "ansible-playbook is on PATH in every new shell (~/.bashrc.d/testlab.sh)"
BWS_ACCESS_TOKEN="$(cat "$TOKEN_FILE")"
export BWS_ACCESS_TOKEN

# ── 7. Trust vCenter's certificate authority ─────────────────────────────────
# vCenter publishes its root CA certificates at /certs/download.zip. They are
# fetched once without verification (trust on first use; the fingerprints are
# printed so you can compare them with the vSphere Client's Certificate
# Management page) and added to the system trust store, which Python's ssl
# module uses. requests, used by some VMware modules, ships its own CA list,
# so it is pointed at the system bundle too.
step "vCenter certificate authority"
vcenter="$(seed_value lab_vcenter_server)"
if [[ -z "$vcenter" ]]; then
  echo "   lab_vcenter_server is not set in local.yml." >&2
  exit 1
fi
if curl -fsS -o /dev/null "https://$vcenter/" 2>/dev/null; then
  ok "$vcenter is already trusted"
else
  ca_zip="$(mktemp)"
  curl -fsSk -o "$ca_zip" "https://$vcenter/certs/download.zip"
  # Linux-format roots are certs/lin/<hash>.<n>; .r<n> files are CRLs.
  python3 - "$ca_zip" <<'PY'
import re, subprocess, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    for n in z.namelist():
        if re.fullmatch(r"certs/lin/[0-9a-f]{8}\.\d+", n):
            pem = z.read(n)
            dest = "/etc/pki/ca-trust/source/anchors/testlab-vcenter-" + n.split("/")[-1].replace(".", "-") + ".crt"
            subprocess.run(["sudo", "install", "-m", "0644", "/dev/stdin", dest], input=pem, check=True)
            info = subprocess.run(["openssl", "x509", "-noout", "-subject", "-fingerprint", "-sha256"],
                                  input=pem, capture_output=True).stdout.decode()
            print("   " + info.strip().replace("\n", "\n   "))
PY
  rm -f "$ca_zip"
  sudo update-ca-trust
  curl -fsS -o /dev/null "https://$vcenter/"
  ok "$vcenter is trusted"
fi
export REQUESTS_CA_BUNDLE=/etc/pki/tls/certs/ca-bundle.crt

# ── 8. First lab run ─────────────────────────────────────────────────────────
step "First lab run"
cd "$REPO_DIR/automation/ansible"
# Proves the whole chain: Bitwarden token, vCenter login, local.yml values.
# The ISO library check (check-sources.yml) runs later, with the template step.
ansible-playbook -i inventory/testlab playbooks/testlab/testlab-foundation.yml

step "$(hostname -s) is ready as the lab control node"
