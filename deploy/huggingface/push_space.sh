#!/usr/bin/env bash
# Deploy ChefNova to a Hugging Face Space (Docker SDK).
#
#   hf auth login                                   # once, with a token that can write
#   deploy/huggingface/push_space.sh <owner>/<space>
#
# Uploads only the files the app needs at run time, from the commit you have checked out,
# and removes anything else from the Space. Never uploads app/.env or .streamlit/secrets.toml.
set -euo pipefail

SPACE="${1:?usage: deploy/huggingface/push_space.sh <owner>/<space>}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cd "$ROOT"

FILES="ChefNova_app_UI.py app .streamlit/config.toml validation/extraction/inputs/r01_photo.jpg Dockerfile deploy/start.sh"
# shellcheck disable=SC2086
if ! git diff --quiet HEAD -- $FILES; then
  echo "Commit or stash your changes to the app first: the Space gets the checked-out commit." >&2
  exit 1
fi

# Tracked files only, so ignored secrets and caches can never be copied.
# shellcheck disable=SC2086
git ls-files $FILES |
  while IFS= read -r file; do
    mkdir -p "$STAGE/$(dirname "$file")"
    cp "$file" "$STAGE/$file"
  done
cp deploy/huggingface/README.md "$STAGE/README.md"  # the Space card: sdk docker, app_port 8501

hf repos create "$SPACE" --repo-type space --space-sdk docker --public --exist-ok >/dev/null
hf upload "$SPACE" "$STAGE" . --repo-type space --delete "*" \
  --commit-message "Deploy ChefNova $(git rev-parse --short HEAD) from $(git rev-parse --abbrev-ref HEAD)"

owner="${SPACE%%/*}"; name="${SPACE#*/}"
echo "Space: https://huggingface.co/spaces/$SPACE"
echo "App:   https://$(echo "$owner-$name" | tr '[:upper:]_.' '[:lower:]--').hf.space"
