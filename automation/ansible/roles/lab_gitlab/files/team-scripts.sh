#!/usr/bin/env bash
# =============================================================================
# team-scripts.sh — save the team script repositories, and put them back
# =============================================================================
# Used by the lab automation (roles/lab_gitlab) on the control node:
#
#   team-scripts.sh save <folder>      copy every repository into a new folder
#                                      <folder>/<date-time>/, one git bundle
#                                      each. Skipped when nothing has changed.
#   team-scripts.sh restore <folder>   push the newest saved copy of each
#                                      repository listed in PROJECTS
#
# From the environment: GITLAB_URL, GITLAB_TOKEN, PROJECTS (group/project,
# separated by spaces) and, for save, KEEP (how many copies to keep).
#
# A bundle is a normal git file: "git clone wintel__wintel-prod.bundle" reads it.
# =============================================================================
set -euo pipefail

action="$1" folder="$2"
read -r -a projects <<< "$PROJECTS"

# Sign in with a header that git reads from the environment, so the token is
# never on a command line. The lab CA is in the system trust store.
GIT_CONFIG_VALUE_0="Authorization: Basic $(printf 'token:%s' "$GITLAB_TOKEN" | base64 -w 0)"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=http.extraHeader GIT_CONFIG_VALUE_0 GIT_TERMINAL_PROMPT=0

mkdir -p "$folder"
chmod 700 "$folder"
work="$(mktemp -d "$folder/.work.XXXXXX")"
trap 'rm -rf "$work"' EXIT

# Newest saved copy ("" if there is none): the names are dates, so they sort.
newest() { find "$folder" -mindepth 1 -maxdepth 1 -type d -name '2*' | LC_ALL=C sort | tail -n 1; }

save() {
  local new="$work/new" project name last
  mkdir "$new"
  for project in "${projects[@]}"; do
    name="${project//\//__}"
    git clone --quiet --mirror "$GITLAB_URL/$project.git" "$work/$name.git"
    # Branches and tags only: not GitLab's own merge request and pipeline refs.
    git -C "$work/$name.git" for-each-ref --format="$project %(objectname) %(refname)" \
      refs/heads refs/tags > "$work/refs"
    [[ -s "$work/refs" ]] || continue
    cat "$work/refs" >> "$new/refs.txt"
    git -C "$work/$name.git" bundle create --quiet "$new/$name.bundle" --branches --tags
    git -C "$work/$name.git" bundle verify --quiet "$new/$name.bundle"
  done

  last="$(newest)"
  if [[ ! -f "$new/refs.txt" ]]; then
    echo "Nothing to save: every repository is empty."
  elif [[ -n "$last" ]] && cmp -s "$new/refs.txt" "$last/refs.txt"; then
    echo "Unchanged since $last"
  else
    last="$folder/$(date +%Y%m%d-%H%M%S)"
    mv "$new" "$last"
    echo "Saved ${#projects[@]} repositories to $last"
    find "$folder" -mindepth 1 -maxdepth 1 -type d -name '2*' | LC_ALL=C sort | head -n "-$KEEP" |
      while IFS= read -r old; do rm -rf "$old"; done
  fi
}

restore() {
  local last project name count=0
  last="$(newest)"
  for project in "${projects[@]}"; do
    name="${project//\//__}"
    [[ -n "$last" && -f "$last/$name.bundle" ]] || continue
    git clone --quiet --mirror "$last/$name.bundle" "$work/$name.git"
    # main first: GitLab makes the first branch it receives the default one.
    if git -C "$work/$name.git" show-ref --quiet --verify refs/heads/main; then
      git -C "$work/$name.git" push --quiet "$GITLAB_URL/$project.git" refs/heads/main
    fi
    git -C "$work/$name.git" push --quiet "$GITLAB_URL/$project.git" 'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'
    count=$((count + 1))
  done
  echo "Restored $count of ${#projects[@]} repositories${last:+ from $last}"
}

case "$action" in
  save | restore) "$action" ;;
  *) echo "Usage: $0 save|restore <folder>" >&2; exit 2 ;;
esac
