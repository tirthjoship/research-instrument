#!/usr/bin/env bash
# Copy the daily bot's committed screens from origin/main into data/reports/.
# Only dated screens (screen_20*.json) are copied: those are gitignored, so no
# tracked or untracked-visible file changes. Other screen_*.json (cited cases etc.) are skipped.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"
git fetch origin main

mkdir -p data/reports
count=0
while IFS= read -r path; do
  [ -n "$path" ] || continue
  git show "origin/main:$path" > "data/reports/$(basename "$path")"
  count=$((count + 1))
done < <(git ls-tree -r --name-only origin/main -- data/sample | grep -E '^data/sample/screen_20[^/]*\.json$' || true)

echo "copied $count screen(s) to data/reports/"
