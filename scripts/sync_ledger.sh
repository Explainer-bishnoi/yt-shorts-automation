#!/usr/bin/env bash
set -euo pipefail

# Safely rebuild, commit, push, and verify ONLY campaign ledger & upload log files.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

MSG="${1:-chore: record comic short upload}"
FILES=(
  config/weekly_campaign.json
  config/comics_history.json
  config/upload_ledger.json
  config/UPLOAD_LOG.md
)

# Ensure git identity exists on fresh cloud VMs so commits never fail silently.
if ! git config user.name >/dev/null 2>&1; then
  git config user.name "Antigravity Bot"
fi
if ! git config user.email >/dev/null 2>&1; then
  git config user.email "noreply@github.com"
fi

# Refresh uploaded + upcoming tracker before committing.
python3 scripts/duplicate_guard.py --sync >/dev/null 2>&1 || true

git add -- "${FILES[@]}"
if git diff --cached --quiet -- "${FILES[@]}"; then
  echo "No ledger changes to commit."
  exit 0
fi

git commit -m "$MSG"

attempt=1
max_attempts=4
while [ "$attempt" -le "$max_attempts" ]; do
  if git push origin main; then
    git fetch origin main --quiet
    local_sha="$(git rev-parse HEAD)"
    remote_sha="$(git rev-parse origin/main)"
    if [ "$local_sha" = "$remote_sha" ]; then
      echo "Ledger pushed and verified on origin/main (${local_sha:0:7})."
      exit 0
    fi
    echo "WARN: origin/main (${remote_sha:0:7}) != HEAD (${local_sha:0:7}); retrying..." >&2
  fi
  echo "WARN: Push attempt ${attempt}/${max_attempts} failed; rebasing onto origin/main..." >&2
  git pull --rebase --autostash origin main || {
    git rebase --abort 2>/dev/null || true
    echo "ERROR: Rebase conflict while syncing ledgers." >&2
    exit 1
  }
  sleep $((attempt * 2))
  attempt=$((attempt + 1))
done

echo "ERROR: Failed to push and verify ledger updates after ${max_attempts} attempts." >&2
exit 1
