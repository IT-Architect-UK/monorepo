#!/usr/bin/env bash
# =============================================================================
# testlab.sh — build or remove the whole test lab from Linux or macOS
# =============================================================================
#   ./testlab.sh build      build everything, starting from an empty vCenter
#   ./testlab.sh build aap  run only that phase of a lab that is already there
#   ./testlab.sh check      only check that everything the lab needs is there
#   ./testlab.sh watch      show the run that is going on the control node
#   ./testlab.sh vpn check  through a VPN that is on: is the lab in reach?
#   ./testlab.sh destroy    remove everything, the control node included
#
# The Windows twin is testlab.ps1. Both only fetch uv, a small tool that brings
# the right Python and packages, and hand over to launcher/testlab.py, which
# does the work. Everything they fetch or save is in ~/.testlab.
#
# lab.sh is the other half: it runs on the control node, once there is one.
# =============================================================================
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export TESTLAB_HOME="${TESTLAB_HOME:-$HOME/.testlab}"
export TESTLAB_COMMAND="${0##*/}"
export TESTLAB_WATCH="\"$here/${0##*/}\" watch"   # works from any folder

die() { echo "STOPPED: $*" >&2; exit 1; }

# ── Which build of uv this computer needs ────────────────────────────────────
case "$(uname -s)" in
  Linux) system=linux ;;
  Darwin) system=macos ;;
  *) die "This is for Linux and macOS. On Windows, use testlab.ps1." ;;
esac
machine="$(uname -m)"
[[ "$machine" == arm64 ]] && machine=aarch64
read -r _ sha256 url < <(grep "^$system-$machine " "$here/launcher/uv.txt") ||
  die "There is no build of uv for $system-$machine in launcher/uv.txt."

# ── Fetch it once, and check it ──────────────────────────────────────────────
# Named after its checksum, so a new line in uv.txt fetches the new version.
tool="$TESTLAB_HOME/tools/uv-${sha256:0:12}"
if [[ ! -x "$tool/uv" ]]; then
  echo "Fetching uv (about 20 MB, once)..."
  mkdir -p "$TESTLAB_HOME/tools"
  chmod 700 "$TESTLAB_HOME"
  work="$(mktemp -d "$TESTLAB_HOME/tools/.fetch.XXXXXX")"
  trap 'rm -rf "$work"' EXIT
  curl -fsSL --retry 3 -o "$work/uv.zip" "$url" || die "Could not download $url"
  if command -v sha256sum > /dev/null; then sum=(sha256sum); else sum=(shasum -a 256); fi
  [[ "$("${sum[@]}" < "$work/uv.zip")" == "$sha256 "* ]] || die "The download of uv does not match its checksum."
  # A Python package is a zip file. Not every Linux has unzip.
  if command -v unzip > /dev/null; then
    unzip -q "$work/uv.zip" -d "$work"
  elif command -v python3 > /dev/null; then
    python3 -m zipfile -e "$work/uv.zip" "$work"
  else
    die "Install unzip first."
  fi
  mkdir -p "$tool"
  install -m 0755 "$work"/uv-*.data/scripts/uv "$tool/uv"
  rm -rf "$work"
  trap - EXIT
fi

exec "$tool/uv" run --quiet --locked --script "$here/launcher/testlab.py" "$@"
