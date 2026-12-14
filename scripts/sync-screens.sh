#!/usr/bin/env bash
# Copy the daily bot's committed screens from origin/main into data/reports/.
# Only dated screens (screen_20*.json) are copied: those are gitignored, so no
# tracked file changes. Other screen_*.json (cited cases etc.) are skipped.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
git fetch origin main

listing="$(git ls-tree -r --name-only origin/main -- data/sample)" || {
  echo "sync-screens: 'git ls-tree origin/main -- data/sample' failed" >&2
  exit 1
}
if [ -z "$listing" ]; then
  echo "sync-screens: no files under data/sample on origin/main" >&2
  exit 1
fi

mkdir -p data/reports
count=0
while IFS= read -r path; do
  name="$(basename "$path")"
  tmp="$(mktemp "data/reports/.${name}.XXXXXX")"
  if ! git show "origin/main:$path" > "$tmp"; then
    rm -f "$tmp"
    echo "sync-screens: failed to read $path from origin/main" >&2
    exit 1
  fi
  mv "$tmp" "data/reports/$name"
  count=$((count + 1))
done < <(printf '%s\n' "$listing" | grep -E '^data/sample/screen_20[^/]*\.json$' || true)

echo "copied $count screen(s) to data/reports/"
