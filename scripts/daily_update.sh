#!/bin/zsh
# Daily incremental update of every ingestion source (local only; no hosting).
# Each source resumes from its newest stored day minus a safety overlap.
# Once a week it also copies the store and raw files to a private GitHub repository.
set -u
# launchd starts jobs without the Homebrew folder, where gh and zstd are.
export PATH="$PATH:/opt/homebrew/bin"
REPO="${0:A:h:h}"
cd "$REPO" || exit 1
mkdir -p outputs/logs
LOG="outputs/logs/update_$(date -u +%Y%m%dT%H%M%SZ).log"
PYTHONUNBUFFERED=1 PYTHONPATH=src .venv/bin/python -m estuary_intelligence.ingest update --source all >"$LOG" 2>&1
update_exit=$?   # not "status": zsh reserves that name and stops the script
echo "exit=$update_exit" >>"$LOG"
# Rebuild the dashboard from whatever is in the store, even if a source failed.
if ! PYTHONPATH=src .venv/bin/python -m estuary_intelligence.ingest dashboard >>"$LOG" 2>&1; then
  echo "dashboard build failed" >>"$LOG"
  (( update_exit == 0 )) && update_exit=1
fi
# Says "not due" on most days. A failure is tried again tomorrow.
if ! PYTHONUNBUFFERED=1 .venv/bin/python scripts/offsite_backup.py >>"$LOG" 2>&1; then
  echo "off-site backup failed" >>"$LOG"
  (( update_exit == 0 )) && update_exit=1
fi
exit $update_exit
