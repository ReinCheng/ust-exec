# Pre-registration: the complete rule (B2) for large orders, on fresh sessions

Written 2026-12-14, before any session after 2026-12-11 exists in the data folder (the newest
order-book file there is 2026-12-11). One read, rule and code frozen at the commit of this file,
nothing tuned afterwards. The rule and how it was chosen: `research/STRATEGY_2026-12-14.md`.

## Rules (code at the commit of this file)

- **B2** = `ustexec.rules.b2`: B1 with crossing by time left (B0's threshold from 45 s left,
  minus 0.1 from 20 s, minus 0.2 from 5 s, sweep at the deadline); an order above 7.5k of DV01
  with 5 minutes or more shows 5k clips, the next joining the touch as a new order when the last
  one has filled, with a pace that ends at 80% of the time allowed in 20-second turns; such an
  order with more than 45 s and less than 5 minutes is worked by B0. The desk's stop.
- **References**: B0 (the desk's rule) and B1, both with `timer=True`.
- **Stressed versions**: B2v is B2 replayed with traded volume conserved and the level holding
  (`Policy.conserve = 2`); B2l with the lag form (`conserve = 1`).
- **Reported only**: B2w and B2wv (B2 that decides the next clip 5 ms after the last one
  filled, as replayed and conserved); B0C (B0 with a 10k cap), tested and not recommended.

All come from the `final` family of `scripts/playbook.py`; every rule sweeps what is left at its
deadline.

## Sample

Every full session from 2026-12-14 to 2027-01-15, without 2026-12-24 to 2027-01-01: 18 sessions,
the window of `PREREG_TIME_LEFT_2026-12-13.md` (that registration covers small orders and is read
separately).

- The 13 test days of 2026-11-23 to 2026-12-11 have been read four times and are not used; the
  runner refuses every day up to 2026-12-11 for this read (`LAST_USED_DAY`).
- The data is not in the folder. A pull needs the owner's approval after a quote (`AGENTS.md`
  rule 2); none has been requested.
- If the owner approves a shorter window, its list of days is written into this file before the
  first replay and no day is dropped afterwards. With fewer than 10 sessions the read is not made.

## Replay and statistic

```bash
# the sessions, one per line, written once the data exists and before the replay
cat runs/fresh_days.txt
uv run --locked python scripts/playbook.py prereg runs/prereg_strategy_fresh fresh
uv run --locked python scripts/playbook.py verdict runs/prereg_strategy_fresh
```

- As on the development days: a buy and a sell every two minutes from 08:00 to 14:56 New York
  with up to two minutes of jitter (seed 2); ZN, ZF, ZB, UB; 1 ms latency on the exchange clock;
  timed decisions at the first event at or after their time; exact wake-ups; fill records of an
  aggressor's own order skipped.
- Cells: 50k, 25k and 10k of DV01 in the central fill world (RK); 50k in the harsh (R0), kind
  (full) and prints-only (PR) worlds. Time allowed 30 s, 1, 2, 5, 15 and 30 minutes.
- Cost: side x (average fill price - weighted mid at arrival), ticks a lot, positive = worse.
  Orders pooled with equal weight.
- Interval: 95%, 4,000 resamples of whole days, seed 0 (`boot`). p: exact one-sided sign flip of
  the day means (`sign_p`). Holm's adjustment over H1 to H3.

## Hypotheses and pass conditions

Each is "B2 costs less than B0 on the same orders, with traded volume conserved (level holding),
central fill world, 30 minutes allowed". Pass: the interval entirely below zero, the
Holm-adjusted p below 0.05, and the mean below the minimum meaningful effect (about a third of the
development estimate). Development values (17 days, `playbook.py verdict runs/playbook2`):

| | Cell | Difference | Minimum meaningful effect | Development |
|---|---|---|---:|---:|
| **H1** (primary) | 50k | B2v - B0 | -0.015 | -0.0536 [-0.0591, -0.0485], p 0.00001 |
| H2 | 25k | B2v - B0 | -0.0075 | -0.0228 [-0.0273, -0.0180], p 0.00001 |
| H3 | 10k | B2v - B0 | -0.0025 | -0.0067 [-0.0101, -0.0031], p 0.0019 |

Reported with no verdict: the same differences as replayed and in the lag form; at 5 and 15
minutes; in the R0, full and PR cells; the half-cost gap G = mean(B2 - B0/2) as replayed and
conserved (development, 50k, 30 min: -0.0185 [-0.0235, -0.0141] as replayed, +0.0176 conserved:
the half-cost claim is not expected to hold with volume conserved); B2 - B1; B2w - B2; B0C - B0;
by contract; shares of orders two ticks or worse, the mean of the worst 5%, mean and
90th-percentile seconds. Disclosed in advance: in the harsh world with volume conserved, B2 was
dearer than B0 with 5 minutes on the development days (50k: +0.0162 [+0.0076, +0.0255]).

## What a pass would and would not mean

A pass says that on sessions the rule was not chosen on, the replay ranks it the same way, with
traded volume conserved. It does not say what it saves live: the replay does not model other
traders' reaction to the order, anyone learning the clip pattern, orders implied from spread
books, self-match prevention, message limits or fees, and the fill world is a model. Only the
desk's own split test can measure that (`STRATEGY_2026-12-14.md` section 11).

## Amendment 1 (2026-12-14 evening, before any session after 2026-12-13 was replayed)

Two changes at the owner's request. Nothing else changes: rules, the clock read and its code path,
cells, statistics, minimum meaningful effects.

1. **2026-12-14 leaves the sample.** The owner asked to look at the newest session as soon as it
   is in. A session that has been looked at cannot be part of a one-time read, so 2026-12-14 is a
   look day (`LOOK_DAYS` in `scripts/playbook.py`), replayed and reported on its own. The
   registered sample is every full session from **2026-12-15 to 2027-01-15**, without 2026-12-24
   to 2027-01-01: **17 sessions**. The runner refuses a look day in a registered read.
2. **A second read with arrivals on ticks.** The owner's point: desk orders arrive when the
   market moves, not evenly over the clock. On the development days the busiest tenth of minutes
   holds about a third of all trades and mid changes (`research/ARRIVALS_2026-12-14.md`). The
   registered read is therefore made twice on the same sessions:
   - clock, as registered above: `playbook.py prereg runs/prereg_strategy_fresh fresh`;
   - ticks: `playbook.py prereg runs/prereg_strategy_fresh_move fresh move`. Every exchange event
     that changes the mid (best bid plus best ask), stamped at the receive time of its last
     record, is equally likely to be an arrival; each is kept with one probability per contract,
     chosen so that the contract gets as many arrival instants over the sessions as the clock
     gives; a buy and a sell arrive 1 ns after it; seeded by mode, day and contract
     (`scripts/ticks.py`, `arrivals_on_ticks`, `keep_rate`).
   - Mid changes rather than trades were chosen from the owner's words ("when the market
     moves"), before any fresh session was seen. Trade-event arrivals are reported in the
     development note only.
   - **H1m, H2m, H3m**: H1 to H3 above on the tick read, with the same differences, minimum
     meaningful effects and pass conditions; Holm's adjustment over the three of each read.
   - **Reading**: B2's large-order part is called confirmed on fresh sessions only where a
     hypothesis passes in both reads; a pass in one read only is reported as depending on how
     parents arrive.
   - The development values of the tick read are appended below when the development replays
     end, before any registered session is replayed. Appending them changes no hypothesis or
     condition.

## Amendment 2 (2026-12-14 night, before any session after 2026-12-13 was replayed)

**Development values of the tick read** (17 development days, `runs/playbook_tick/move`, the same
`registered` statistics; no hypothesis or condition changes):

| | Cell | Difference | Minimum meaningful effect | Development, mid-change ticks | Development, clock (above) |
|---|---|---|---:|---:|---:|
| H1m | 50k | B2v - B0 | -0.015 | -0.0611 [-0.0733, -0.0477], p 0.00001 | -0.0536 [-0.0591, -0.0485] |
| H2m | 25k | B2v - B0 | -0.0075 | -0.0255 [-0.0323, -0.0187], p 0.00001 | -0.0228 [-0.0273, -0.0180] |
| H3m | 10k | B2v - B0 | -0.0025 | -0.0071 [-0.0113, -0.0031], p 0.00092 | -0.0067 [-0.0101, -0.0031] |

**A third read, reported with no verdict**: the same mid-change ticks plus a uniform 0-10 s delay
(`move10`), for parents that come because the market moved but reach the market seconds later
rather than within a millisecond; arriving exactly at the tick partly credits the order with the
short queue of a level that has just formed (`research/ARRIVALS_2026-12-14.md` section 4).
`playbook.py prereg runs/prereg_strategy_fresh_move10 fresh move10`. Its development values are
appended below when its development cells end.

Development values of the `move10` read (added 2026-12-15 from `research/trials.csv`, ids
`EXEC-ARR-move10-final_RK_*-B2v@1800`; reported, no verdict): B2v minus B0, 30 minutes, central world,
volume conserved: 50k -0.0579 [-0.0696, -0.0458]; 25k -0.0245 [-0.0285, -0.0202]; 10k -0.0068
[-0.0097, -0.0037].

## Amendment 3 (2026-12-14 night, before any session after 2026-12-13 was replayed)

After an independent red-team review (Antigravity, Gemini 4 Neon XHigh; `runs/swarm/`):
- **The sign-flip test of the tick reads is order-weighted** (`playbook.sign_p_weighted`): each
  day's SUM of paired differences is flipped and the statistic is the flipped total over all
  orders, the same estimand as the point estimate and the interval (`boot`), which weight orders.
  On the clock read every day has the same number of orders and the two tests coincide; it stays
  as registered. On tick reads busy days carry more orders, and the day-mean test would answer a
  different question than the interval. The development values of Amendment 2 are unchanged in
  sign and significance under the weighted test (reported below).
- Known replay limits disclosed before the read, not changed: decisions of the time-left stages in
  the first milliseconds after an arrival compare the exchange clock with the arrival's receive
  time, so the stages can be off for those first events (it does not touch the registered
  30-minute hypotheses); a deadline is taken at the first event after it; a re-join after a
  missed cross has no downlink delay (slightly favours B0); the conserved-volume stress charges
  passive clips but not the far side of crosses (slightly favours B0 against B2v).
  Measured for the first of these (`scripts/recv_since_check.py`, 30 s allowed, development days,
  B2 minus B0 with the stages off / on the receive clock): on mid-change ticks 25k +0.0030 ->
  +0.0014, 50k +0.0027 -> +0.0004, 1k -0.0004 -> -0.0004; on the clock unchanged. The option
  `run(recv_since=True)` exists but the registered reads keep the code path as registered.

Development values of the tick read under the weighted test: H1m p 0.00001 (Holm 0.00002), H2m p
0.00001 (Holm 0.00002), H3m p 0.00261 (Holm 0.00261; day-mean test 0.00092); means and intervals
as in Amendment 2. All three would pass.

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
