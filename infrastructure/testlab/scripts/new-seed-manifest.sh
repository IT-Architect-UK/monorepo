#!/usr/bin/env bash
# =============================================================================
# new-seed-manifest.sh — write checksums.sha256 for the test lab seed store
# =============================================================================
# Linux equivalent of New-SeedManifest.ps1. Run it on a machine that can WRITE
# to the seed store, for example with the NAS folder mounted:
#
#   ./new-seed-manifest.sh /mnt/testlab-seed
#
# NAS housekeeping folders (Synology @eaDir and #recycle) and desktop clutter
# (Thumbs.db, .DS_Store) are skipped.
#
# Output format matches sha256sum: "<hash>  <relative/path>", one per line.
# Run it again every time you add or replace a file in the seed store.
# =============================================================================
set -euo pipefail

root="${1:?Usage: $0 <seed-store-root>}"
cd "$root"

find . \( -type d \( -name '@*' -o -name '#recycle' \) -prune \) -o \
     -type f ! -name 'checksums.sha256*' ! -name 'Thumbs.db' ! -name '.DS_Store' -print0 \
  | sort -z \
  | xargs -0 --no-run-if-empty sha256sum \
  | sed 's|  \./|  |' > checksums.sha256.tmp

mv checksums.sha256.tmp checksums.sha256
echo "Wrote $(wc -l < checksums.sha256) entries to $root/checksums.sha256"
