#!/usr/bin/env bash
# Deploy the committed HEAD to Vercel production from a git-free export.
#
# Why an export: Vercel's Hobby plan marks a deployment BLOCKED when the HEAD commit's author
# (here a GitHub merge commit) isn't a member of the Vercel scope. Without git metadata the
# deployment is attributed to the logged-in CLI user instead.
set -euo pipefail

# The target is the linked project (.vercel/project.json, never committed): its scope comes from
# the link, so a VERCEL_SCOPE in the shell for another team can't redirect the deploy.
ROOT="$(git rev-parse --show-toplevel)"
LINK="$ROOT/.vercel/project.json"

if [[ ! -f "$LINK" ]]; then
  echo "Cannot deploy: $LINK is missing. Link the repo first: vercel link --scope <your-scope> --project nimbus-intake-demo" >&2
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
unset VERCEL_SCOPE VERCEL_ORG_ID VERCEL_PROJECT_ID
vercel deploy --prod --yes
