#!/bin/zsh
# Weekly $0 data top-up (owner approved weekly pulls on 2026-12-14, research/DATA_QUOTE_2026-12-14.md).
# Runs ust-alpha's own download script, which quotes every request right before sending it and
# refuses anything above $0; ust-exec itself never writes the data folder. Order: the order book
# (wave D, MBO front + second contract, last 32 days), then L1 (wave B), then ust-alpha's
# normalised layer and 1-minute flow (as the earlier session-only top-up did), then a read-only
# status of the 17 registered fresh sessions (12-14 is a look day). Log: ust-alpha/data/databento/topup_<UTC date>.log.
set -u
ALPHA=$HOME/Desktop/ust-alpha
EXEC=$HOME/Desktop/ust-exec
LOG=$ALPHA/data/databento/topup_$(date -u +%Y-%m-%d).log
step() {
  echo "=== $(date -u +%FT%TZ) START $*" >>$LOG
  "$@" >>$LOG 2>&1
  local rc=$?
  echo "=== $(date -u +%FT%TZ) EXIT $rc $*" >>$LOG
  return $rc
}
cd $ALPHA || exit 2
fail=0
step uv run --locked python scripts/databento_download.py --wave D --workers 2 --newest-first || fail=1
step uv run --locked python scripts/databento_download.py --wave B --workers 2 --newest-first || fail=1
step uv run --locked python scripts/data_build.py norm || fail=1
step uv run --locked python scripts/data_build.py flow || fail=1
cd $EXEC || exit 2
step uv run --locked python scripts/fresh_status.py || fail=1
echo "=== CHAIN DONE fail=$fail" >>$LOG
echo "log: $LOG"
tail -8 $LOG
exit $fail
