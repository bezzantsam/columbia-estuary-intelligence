#!/bin/zsh
# Daily incremental update of every ingestion source (local only; no hosting).
# Each source resumes from its newest stored day minus a safety overlap.
# Once a week it also copies the store and raw files to a private GitHub repository.
# If anything fails, one macOS notification says what.
set -u
# launchd starts jobs without the Homebrew folder, where gh and zstd are.
export PATH="$PATH:/opt/homebrew/bin"
REPO="${0:A:h:h}"
cd "$REPO" || exit 1
# Keep the Mac from going to sleep for lack of use until this script ($$) ends. This does not
# help with a closed lid, or when the Mac was asleep at the start and only woke briefly for the
# job: macOS ignores the request until somebody wakes it fully.
if command -v caffeinate >/dev/null; then
  caffeinate -i -w $$ </dev/null >/dev/null 2>&1 &
fi
mkdir -p outputs/logs
LOG="outputs/logs/update_$(date -u +%Y%m%dT%H%M%SZ).log"
PYTHONUNBUFFERED=1 PYTHONPATH=src .venv/bin/python -m estuary_intelligence.ingest update --source all >"$LOG" 2>&1
update_exit=$?   # not "status": zsh reserves that name and stops the script
echo "exit=$update_exit" >>"$LOG"
said="All sources updated."
if (( update_exit != 0 )); then
  # The log holds text from other computers, so only plain source names are taken from it.
  day='[0-9]{4}-[0-9]{2}-[0-9]{2}'
  failed=(${(fu)"$(LC_ALL=C sed -nE \
    -e "s/^\[fail\] ([a-z0-9_]{1,40}) $day\.\.$day:.*/\1/p" \
    -e 's/^\[skip\] ([a-z0-9_]{1,40}) has no stored data.*/\1/p' "$LOG")"})
  # A re-read only starts after the same source has stored its new days.
  reread=(${(fu)"$(LC_ALL=C sed -nE "s/^\[fail\] ([a-z0-9_]{1,40}) $day\.\.$day \(weekly re-read\):.*/\1/p" "$LOG")"})
  names() {   # the first three names, and how many more
    print -rn -- "${(j:, :)@[1,3]}"
    (( $# > 3 )) && print -rn -- " and $(( $# - 3 )) more"
  }
  case $#failed in
    0) said="The update stopped with an error." ;;
    1) said="1 source failed: $failed." ;;
    *) said="$#failed sources failed: $(names $failed)." ;;
  esac
  if (( $#reread )); then
    (( $#failed )) && said+=" The" || said="The new data is in, but the"
    said+=" weekly re-read of older days failed for $(names $reread)."
  fi
fi
# Rebuild the dashboard from whatever is in the store, even if a source failed.
if PYTHONPATH=src .venv/bin/python -m estuary_intelligence.ingest dashboard >>"$LOG" 2>&1; then
  said+=" Dashboard rebuilt."
else
  echo "dashboard build failed" >>"$LOG"
  said+=" Dashboard could not be rebuilt."
  (( update_exit == 0 )) && update_exit=1
fi
# Says "not due" on most days. A failure is tried again tomorrow.
if ! PYTHONUNBUFFERED=1 .venv/bin/python scripts/offsite_backup.py >>"$LOG" 2>&1; then
  echo "off-site backup failed" >>"$LOG"
  said+=" Backup failed."
  (( update_exit == 0 )) && update_exit=1
elif [[ "$(tail -n 1 "$LOG")" == "off-site backup not due"* ]]; then
  said+=" Backup not due."
else
  said+=" Backup made."
fi
if (( update_exit != 0 )); then
  said+=" Details are in outputs/logs."
  echo "$said" >>"$LOG"
  if command -v osascript >/dev/null; then
    # The text goes in as an argument, never as part of the script.
    osascript -e 'on run argv' -e 'display notification (item 1 of argv) with title (item 2 of argv)' -e 'end run' \
      "$said" "Columbia estuary daily update failed" </dev/null >/dev/null 2>&1 &
    notifier=$!
    # Give it 10 seconds, then stop it: a stuck notification must not hold up tomorrow's run.
    for try in {1..20}; do
      kill -0 $notifier 2>/dev/null || break
      (( try == 20 )) && kill -9 $notifier 2>/dev/null
      sleep 0.5
    done
  fi
fi
exit $update_exit
