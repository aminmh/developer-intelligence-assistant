#!/usr/bin/env bash
# Publish docs/github-wiki/*.md to the GitHub wiki of aminmh/developer-intelligence-assistant.
# Run it when the code these pages describe is on GitHub.
#
# GitHub creates the wiki's Git repository only after a first page exists. If the clone below fails,
# open https://github.com/aminmh/developer-intelligence-assistant/wiki, click "Create the first page",
# save it with any text, and run this again (Home.md here replaces that page).
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
git clone --quiet https://github.com/aminmh/developer-intelligence-assistant.wiki.git "$work/wiki"
cp "$here"/*.md "$work/wiki/"
cd "$work/wiki"
git add -A
if git diff --cached --quiet; then
  echo 'The wiki is already up to date.'
  exit 0
fi
git commit --quiet -m "Update wiki pages from docs/github-wiki"
git push --quiet
echo 'Published: https://github.com/aminmh/developer-intelligence-assistant/wiki'
