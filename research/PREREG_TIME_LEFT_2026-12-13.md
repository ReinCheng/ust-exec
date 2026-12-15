# Pre-registration: crossing by time left, on sessions after 2026-12-11

Written 2026-12-13, before any session after 2026-12-11 exists in the data folder (the newest
order-book file there is 2026-12-11). One read, one rule, nothing tuned afterwards. The rule and
how it was chosen: `research/TIME_LEFT_2026-12-13.md`.

## Rules (code at the commit of this file)

- **Candidate** (`c20_45`): B1, and the order crosses when the own-side share reaches B0's
  threshold once 45 s or less are left to its deadline, and B0's threshold minus 0.1 once 20 s or
  less are left. `Policy.cross_stages`, `timer=True`.
- **Variant** (`c20_45_5`): the candidate plus B0's threshold minus 0.2 in the last 5 s.
  Reported, no verdict.
- **References**: B0 and B1 (`wide_never`) with `timer=True`, under the same deadlines.

All four come from `policies5` in `scripts/time_left.py`. Every rule sweeps what is left at its
deadline.

## Sample

Every full session from 2026-12-14 to 2027-01-15, without 2026-12-24 to 2027-01-01 (holiday
trading and an early close; if those days are pulled they are reported apart): 18 sessions.

- The 13 test days (2026-11-23 to 12-11) are not used; `prereg-run` refuses them.
- The data is not in the folder. A pull needs the owner's approval after a quote (`AGENTS.md`
  rule 2); none has been requested.
- If the owner approves a shorter window, its list of days is written into this file before the
  first replay and no day is dropped afterwards. With fewer than 10 sessions the read is not made.

## Replay and statistic

```bash
uv run --locked python scripts/time_left.py prereg-run runs/time_left/prereg_new.parquet <days file>
uv run --locked python scripts/time_left.py prereg-table runs/time_left/prereg_new.parquet
```

- As on the development days: orders every 5 minutes from 08:00 to 14:56 New York with up to
  300 s of jitter (seed 2), a buy and a sell, 1k, 2.5k and 5k DV01, 1 ms latency; ZN, ZF, ZB, UB.
- Time allowed: 30 s, 60 s, 2, 5, 10 and 30 minutes.
- Fill worlds: central (RK) is the one the verdicts use; lower bound (R0) as stated below.
- Cost: average fill price against the weighted mid at arrival, in ticks, signed so that
  positive is worse. Mean by day with equal weight across the four contracts and the three sizes.
- Interval: 95%, 2,000 draws that resample days, seed 0 (`interval` in the script).

## Hypotheses and pass conditions

Development-day values (17 days) are from the same commands with `dev` as the days file.

- **H1. With two minutes or more, the candidate is cheaper than B0.** Saving against B0, mean of
  2, 5, 10 and 30 minutes. Pass: interval above zero in the central world, each of the four
  point estimates above zero there, and the mean above zero in the lower-bound world.
  Development days: central +0.0096 [+0.0051, +0.0144] (+0.0079, +0.0098, +0.0103, +0.0104);
  lower bound +0.0071 [+0.0029, +0.0115].
- **H2. With five minutes or more, the stages cost nothing against B1.** Candidate's cost minus
  B1's, mean of 5, 10 and 30 minutes. Pass: the upper end of the interval is below +0.0010 tick
  in both worlds. Development days: -0.0000 [-0.0001, +0.0000] in both.
- **H3. With a minute or less, the candidate is cheaper than both fixed rules.** Saving, mean of
  30 s and 60 s, central world. Pass: interval above zero against B0 and against B1, and all four
  point estimates above zero. Development days: against B0 +0.0056 [+0.0036, +0.0075] (+0.0045,
  +0.0067); against B1 +0.0113 [+0.0071, +0.0158] (+0.0151, +0.0075).

Reported without a verdict: the variant against the candidate at 30 s and 60 s (development
days +0.0011 [+0.0005, +0.0018] and +0.0005 [+0.0001, +0.0011]); every cell by size and world;
time to finish, share swept at the deadline, share that crossed; the order-by-order breakdown
(`regime`).

## What each outcome means

- **H1 passes:** resting without the imbalance cross is cheaper than B0 for a patient small order
  on a third sample (development days, the 13 test days, these days). It supports the live test
  in `research/LIVE_AB_PLAN_2026-12-13.md`; it does not replace it.
- **H2 passes:** the stages can stand in for a fixed timeout at no measurable cost.
- **H3 passes:** for an order that does have a deadline of a minute or less, the candidate is the
  rule to use in place of either fixed rule.
- A failed hypothesis is reported as failed. The rule is not changed and the days are not read
  again for this family.

## What weakens the read, stated beforehand

- **H1 repeats a known result.** B1 against B0 with a 30-minute cap was read on the 13 test days
  (conclusion C2 of `research/CONCLUSIONS_2026-12-13.md`). With several minutes allowed the
  candidate is B1 to 0.0001 tick, so H1 is a replication, not a first test.
- **H3's development values are optimistic.** The candidate is the simplest of the cheapest among
  64 schedules and six neighbours compared on these 17 days.
- **Same fill model.** A new sample does not test whether a lone resting order is filled as the
  replay assumes; only the live test does.

## Amendment 1 (2026-12-14 evening, before any session after 2026-12-13 was replayed)

Two changes at the owner's request, the same as Amendment 1 of `PREREG_STRATEGY_2026-12-14.md`.
Nothing else changes: rules, the clock read and its code path (checked: a development day
replays identically before and after the change), statistics, pass conditions.

1. **2026-12-14 leaves the sample** and is a look day, replayed and reported on its own. The
   registered sample is every full session from **2026-12-15 to 2027-01-15**, without 2026-12-24
   to 2027-01-01: **17 sessions**. `prereg-run` refuses a days file that mixes a look day with
   other days.
2. **A second read with arrivals on ticks**, on the same sessions:
   `time_left.py prereg-run runs/time_left/prereg_new_move.parquet <days file> move`. Every
   exchange event that changes the mid, stamped at its last record, is equally likely; each is
   kept with one probability per contract so that the contract gets as many arrival instants as
   the clock's five-minute slots; the three sizes arrive at each instant, a buy and a sell, 1 ns
   after it (`scripts/ticks.py`). This read, like the clock read, runs on the receive clock as
   registered.
   - **H1m, H2m, H3m**: H1 to H3 above on the tick read, same pass conditions.
   - **Reading**: a hypothesis is called confirmed on fresh sessions only if it passes in both
     reads; a pass in one read only is reported as depending on how parents arrive.
   - The development values of the tick read (`prereg-run runs/time_left/prereg_dev_move.parquet
     dev move`, then `prereg-table`) are appended below before any registered session is
     replayed. Appending them changes no hypothesis or condition.

## Amendment 2 (2026-12-14 night, before any session after 2026-12-13 was replayed)

**Development values of the tick read** (`prereg-run runs/time_left/prereg_dev_move.parquet dev
move`, then `prereg-table`; 17 days, 11,264 orders a cell; no hypothesis or condition changes):

- **H1m** saving against B0, mean of 2, 5, 10 and 30 minutes: central +0.0123 [+0.0086, +0.0165]
  (point estimates +0.0117, +0.0125, +0.0125, +0.0125); lower bound (R0) +0.0057 [+0.0017,
  +0.0102]. Would pass.
- **H2m** candidate minus B1, mean of 5, 10 and 30 minutes: +0.0000 [+0.0000, +0.0000] in both
  worlds. Would pass.
- **H3m** saving with 30 s and 60 s: against B0 +0.0037 [+0.0013, +0.0060] (+0.0012, +0.0062);
  against B1 +0.0025 [-0.0013, +0.0072] (+0.0045, +0.0005). **Would fail**: the interval against
  B1 reaches below zero. Disclosed here before the read: on mid-change ticks an order given a
  minute or less is filled passively so often that the stages have little left to do.

**A third read, reported with no verdict**: mid-change ticks plus a uniform 0-10 s delay
(`prereg-run runs/time_left/prereg_new_move10.parquet <days file> move10`). Its development values
are appended below when its development run ends.

Development values of the delayed read (`move10`, reported with no verdict; 17 days, 11,386
orders a cell): H1 central +0.0145 [+0.0105, +0.0185] (+0.0140, +0.0147, +0.0147, +0.0147), R0
+0.0104 [+0.0066, +0.0141]; H2 +0.0000 [+0.0000, +0.0000]; H3 against B0 +0.0057 [+0.0037,
+0.0076] (+0.0016, +0.0097), against B1 +0.0047 [+0.0011, +0.0095] (+0.0077, +0.0017).

## Amendment 3 (2026-12-14 night, before any session after 2026-12-13 was replayed)

After an independent red-team review (`runs/swarm/`): the tick reads (`move`, `move10`) of this
registration run on the **exchange clock** with exact wake-ups and an aggressor's own fill
records skipped (the frozen configuration of `scripts/playbook.py`), not on the receive clock.
On the receive clock an order that arrives just after a price move is queued ahead of orders the
exchange had already accepted, a head start at exactly the moments tick sampling selects
(`BEYOND_B1_2026-12-14.md` section 2). The clock read stays on the receive clock as registered on
2026-12-13. The development values of Amendment 2 were computed on the receive clock; the
exchange-clock values are appended below and replace them for H1m-H3m.

Development values of the tick reads on the exchange clock (`prereg-run
runs/time_left/prereg_dev_move_exch.parquet dev move` and `..._move10_exch.parquet dev move10`;
17 days; these replace the Amendment 2 values for H1m-H3m):

| | mid-change ticks (`move`, registered) | delayed ticks (`move10`, reported) |
|---|---|---|
| H1 central, mean of 2-30 min | +0.0114 [+0.0069, +0.0162] (+0.0103, +0.0117, +0.0118, +0.0118) | +0.0148 [+0.0110, +0.0184] |
| H1 lower bound (R0) mean | +0.0038 [-0.0005, +0.0089] | +0.0094 [+0.0051, +0.0134] |
| H2 candidate minus B1, 5-30 min | +0.0000 [+0.0000, +0.0000] | +0.0000 [+0.0000, +0.0000] |
| H3 against B0, 30-60 s | +0.0030 [-0.0016, +0.0068] (+0.0004, +0.0056) | +0.0058 [+0.0036, +0.0082] |
| H3 against B1, 30-60 s | +0.0022 [-0.0008, +0.0057] (+0.0042, +0.0002) | +0.0047 [+0.0011, +0.0093] |

On mid-change ticks H1m and H2m would pass and **H3m would fail** on the development days (both
intervals reach below zero), as on the receive clock: the exchange clock is not what made H3m fail.

## Amendment 4 (2026-12-15, after the look day 2026-12-14 was replayed under Amendment 1, before any registered session was replayed)

**Exchange timestamps later than receipt.** The look day showed a few records per contract whose
`ts_event` is later than `ts_recv` (ZN 123, ZF 89, ZB 1, UB 67; ZT, outside the registered FIFO cells,
127; of 2-6 million records each). The exchange-time cache refuses such records by default. For the
registered reads:

- Before replay, count the records with `ts_event > ts_recv` in each registered front contract's
  session file (the whole file, records outside the arrival window included).
- For the exchange clock use `min(ts_event, ts_recv)` on each such record, in feed order
  (`USTEXEC_CAP_TS_EVENT=1`; counts are written beside the cache). `ts_recv`, the source file,
  arrival sampling and latency are unchanged. Reads on the receive clock are unaffected.
- Report, for every session, each symbol's affected count, record count and share, zeros included.
- **Refuse the whole session if any registered symbol has more than 250 affected records or more than
  0.01% of its records affected** (`affected > 250` or `10_000 * affected > total`). Do not shorten the
  list silently, substitute another day or relax the limits after seeing results.

**Enforcement of the session list.** Both registered runners now check the day list in code
(`scripts/fresh_read.py`): every day must be a registered session (`scripts/fresh_status.py`), at least
10 of them, no look day, no day of the holiday gap (2026-12-24 to 2027-01-01, reported apart if pulled),
no duplicates; the read is claimed in `runs/registered_reads/` before any replay, and a second read of
the same registration and arrival mode is refused unless an explicit override is given, which is logged.
The order-weighted sign test of Amendment 3 is now also what `playbook.py verdict()` prints on tick reads.

No change to the hypotheses, rules, fill models, statistics or pass conditions.
