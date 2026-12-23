#!/bin/zsh
# Daily incremental update of every ingestion source (local only; no hosting).
# Each source resumes from its newest stored day minus a safety overlap.
set -u
REPO="${0:A:h:h}"
cd "$REPO" || exit 1
mkdir -p outputs/logs
LOG="outputs/logs/update_$(date -u +%Y%m%dT%H%M%SZ).log"
PYTHONUNBUFFERED=1 PYTHONPATH=src .venv/bin/python -m estuary_intelligence.ingest update --source all >"$LOG" 2>&1
status=$?
echo "exit=$status" >>"$LOG"
# Rebuild the dashboard from whatever is in the store, even if a source failed.
PYTHONPATH=src .venv/bin/python -m estuary_intelligence.ingest dashboard >>"$LOG" 2>&1 || echo "dashboard build failed" >>"$LOG"
exit $status
