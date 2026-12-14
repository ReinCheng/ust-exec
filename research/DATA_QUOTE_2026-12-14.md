# Quote for the fresh order-book sessions (2026-12-14)

Asked by the owner on 2026-12-14 ("get a quote"). Nothing was downloaded: the figures come from
Databento's free metadata calls (`get_cost`, `get_billable_size`, `get_record_count`), run with
`scripts/quote_fresh_mbo.py` in ust-alpha's environment. Raw rows:
`research/data_quotes/mbo_fresh_20261214.csv`.

## What the registered tests need

Both open registrations (`PREREG_STRATEGY_2026-12-14.md` for B2 on large orders,
`PREREG_TIME_LEFT_2026-12-13.md` for small orders) read the same 18 sessions: every full session
from 2026-12-14 to 2027-01-15, without 2026-12-24 to 2027-01-01. The replay reads only the
order-by-order data (MBO, `src/ustexec/mbo.py`), for the set already held: eight Treasury roots
(ZT, Z3N, ZF, ZN, TN, TWE, ZB, UB), front and second contract, one file per UTC day, dataset
`GLBX.MDP3`.

## The quote

| Day (UTC) | What it is | Quoted cost | Billable size |
|---|---|---|---|
| 2026-12-12 | Saturday (almost empty) | USD 0 | 0.005 GB |
| 2026-12-13 | Sunday evening open | USD 0 | 0.024 GB |
| 2026-12-14 | first registered session, data so far (to 14:18 UTC) | USD 0 | 1.44 GB |
| 2026-12-07 to 12-11 | five held sessions, for scale | USD 0 each | 1.38 to 2.35 GB (mean 1.83) |
| 2026-11-11 to 11-16 | 28 to 33 days back | USD 0 | as usual |
| 2026-11-09 | 35 days back | USD 2.42 | 1.44 GB |
| 2026-11-10 | 34 days back | USD 3.25 | 1.94 GB |

- **Inside the plan's free depth window the data costs nothing.** On 2026-12-14 that window
  reached back to 2026-11-11, 33 days; older days are charged.
- **A session that falls out of the window costs about USD 1.68 per billable GB**, about USD 2.30
  to 3.90 a session, about USD 55 if all 18 were charged. The project's rule (ust-alpha,
  `research/data_quotes/STANDARD_FREE.md`) is $0 data only, so the plan is to pull each session
  while it is free.
- **Disk:** the held files are 0.48 to 0.81 GB a session compressed, so about 11 GB for the 18
  sessions; 255 GiB are free.

## How the pull would run (after the owner's approval)

ust-alpha's `scripts/databento_download.py --wave D` takes the last 32 days, quotes each daily
file immediately before sending it and refuses anything above USD 0 (`CostGuardError`); files land
in ust-alpha's data folder, which ust-exec reads but never writes. The first session (2026-12-14)
stays free until about 2027-01-15, so two pulls are enough: one after 2026-12-23 (sessions 12-14
to 12-23) and one on 2027-01-16 (sessions 01-02 to 01-15). A weekly pull leaves more margin.
After each pull the new days are listed in `runs/fresh_days.txt`; the registered replays run only
once all 18 sessions are in (fewer than 10 means no read).

## Not checked

- Prices and the free window are as quoted today; Databento may change them. Days that do not
  exist yet cannot be quoted.
- The licence terms recorded in ust-alpha's `STANDARD_FREE.md` (personal use, no commercial use)
  were not re-checked against how the results will be used.
