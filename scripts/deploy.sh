#!/usr/bin/env bash
# Deploy the committed HEAD to Vercel production from a git-free export.
#
# Why an export: Vercel's Hobby plan marks a deployment BLOCKED when the HEAD commit's author
# (here a GitHub merge commit) isn't a member of the Vercel scope. Without git metadata the
# deployment is attributed to the logged-in CLI user instead.
set -euo pipefail

SCOPE="${VERCEL_SCOPE:-vlad-luzias-projects}"
ROOT="$(git rev-parse --show-toplevel)"
LINK="$ROOT/.vercel/project.json"

if [[ ! -f "$LINK" ]]; then
  echo "Cannot deploy: $LINK is missing. Link the repo first: vercel link --scope $SCOPE --project nimbus-intake-demo" >&2
  exit 2
fi
if ! command -v vercel >/dev/null; then
  echo "Cannot deploy: the Vercel CLI is not installed (npm i -g vercel)." >&2
  exit 2
fi
if [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]]; then
  echo "Note: uncommitted changes are NOT deployed; deploying HEAD $(git -C "$ROOT" rev-parse --short HEAD)." >&2
fi

EXPORT="$(mktemp -d)"
trap 'rm -rf "$EXPORT"' EXIT
git -C "$ROOT" archive HEAD | tar -x -C "$EXPORT"
mkdir -p "$EXPORT/.vercel" && cp "$LINK" "$EXPORT/.vercel/"
cd "$EXPORT"
vercel deploy --prod --yes --scope "$SCOPE"
