# Rules for every agent

1. Research only. Never place orders, never touch credentials, `.env`, broker or execution configs.
2. Order-book data is read-only in the ust-alpha data folder (`USTEXEC_DATA_ROOT`); never write there, never commit data,
   `runs/` or anything with keys. No data downloads or purchases without the owner's approval.
3. The desk cost table is private: read it only through `USTEXEC_DESK_COST_FILE`; never print,
   commit or publish its numbers or fitted size ranges. Reports state ratios and pass/fail only.
4. No look-ahead: a value at time t uses only events with `ts_recv` <= t, plus an explicit latency.
   Every feature has a causality test. UTC timestamps; units in names (`_ticks`, `_bp`, `_usd`).
5. Fill simulation is conservative by default: FIFO queue position from MBO, no trade-through fills
   beyond the printed size, no credit for hidden size. Optimistic variants are labelled as such.
6. The sample split in `research/PLAN.md` section 3 is fixed. Test days are read once per
   pre-registered model; log every trial in `research/trials.csv`, failures included.
7. Python 3.15 with uv (`uv run --locked python`); `ruff`, `mypy --strict` and `pytest` pass before
   any commit. Never use `--no-verify`.
