# Pre-registration: holding the queue place, on the test days (written before the read, 2026-12-14)

One read of the 13 test days (`runs/test_days.txt`, 2026-11-23 to 12-11) for one model family: the
**hold-place** step on top of B1, found on the 17 development days on 2026-12-14
(`research/BEYOND_B1_2026-12-14.md` reports the search). Nothing is tuned after this read, and the
days are not read again for this family.

## Rules (code at the commit of this file; names as in `scripts/patience.py`)

- **B1**: rest at the touch, never cross on the imbalance, step one tick inside a wide spread,
  re-join the touch as soon as the market has moved away.
- **Hold at the front** (`hyst180q25s0`, hypothesis H1): B1, except when the market stands exactly
  one tick away from the resting order (the other side's best price is two ticks from the order's
  price). Then the order stays where it is, with its place in the queue, for as long as the lots
  ahead of it are at most 25% of the day's average touch size so far, and for at most 180 s. It
  gives up and re-joins the touch like B1 as soon as the lots ahead exceed that (checked from the
  first instant), the market moves a second tick away, or the 180 s are over. If the market comes
  back, the order is at the touch again with its old place.
- **Hold at the front after 50 ms** (`hyst180q25`, hypothesis H2): the same, except that for the
  first 50 ms after the move the order stays whatever its place; the queue condition applies from
  50 ms on.
- **B0**: the desk's rule (parameters private).
- Reported without a hypothesis: `hyst005` (stay 50 ms, then re-join whatever the place: the wait
  alone), `hyst180q40s0` and `hyst180q40` (40% instead of 25%), `hyst180` (stay up to 180 s
  whatever the place), `noimp` (B1 without the step inside a wide spread: expected to equal B1),
  `fresh300` (the earlier "fresh level" idea, which the clock correction reduced to a third).

## Replay

`scripts/patience.py prereg runs/prereg_hold_test test` (refuses to run before this file exists
and after a read). Arrivals as on the development days: one buy and one sell per minute and
contract between 08:00 and 14:56 New York, ZN, ZF, ZB, UB, 13 days = 43,264 orders; 30 minutes
allowed; decisions on a timer. **Exchange clock** (`sim.run(ts_event=...)`): an order decided on
an event received at R is queued behind everything the matching engine handled before R + 1 ms.
Timed checks are decided at their own time (`wake_exact`), and a fill record that names the
aggressor of its own event is not a passive fill (`skip_aggr_fills`). Cells:

| cell | world | size | clock | role |
|---|---|---|---|---|
| 1 | RK (central: calibrated lone-quote fills) | 1k DV01 | exchange | **primary** |
| 2 | R0 (aggressor remainders only) | 1k | exchange | secondary |
| 3 | RK | 2.5k | exchange | secondary |
| 4 | RK | 5k | exchange | secondary |
| 5 | RK | 1k | receive (the replay before 2026-12-14) | secondary |

Statistic (`scripts/hold_stats.py prereg`): cost in ticks against the arrival weighted mid, paired
by order, the four contracts pooled; 95% interval from 4,000 day-bootstrap draws (seed 0); exact
sign-flip test of the 13 day-level mean differences (two-sided, t statistic).

## Development-day values (17 days, 56,576 paired orders, cell 1 unless said; event-driven timers)

| | minus B1, ticks [95% by day] | days cheaper | t (16 df) | cost >= 2 ticks | 99th pct | median time |
|---|---|---|---|---|---|---|
| B1 (costs 0.0361) | | | | 0.42% | 1.60 | 14.8 s |
| hold at the front (H1) | -0.0065 [-0.0090, -0.0041] | 16 of 17 | -5.03 | 1.35% | 2.27 | 15.3 s |
| hold at the front after 50 ms (H2) | -0.0114 [-0.0151, -0.0077] | 15 of 17 | -5.82 | 1.87% | 2.40 | 18.8 s |
| B0 (H3) | +0.0100 [+0.0072, +0.0130] | 0 of 17 | +6.50 | 0.23% | 1.54 | 11.7 s |
| the wait alone (`hyst005`) | -0.0055 [-0.0086, -0.0023] | 12 of 17 | -3.27 | 0.85% | 1.79 | 18.2 s |

On the receive clock (cell 5): H1 rule -0.0056 [-0.0083, -0.0032] (14 of 17 days), H2 rule -0.0014
[-0.0062, +0.0036], the wait alone +0.0058 [+0.0015, +0.0106], B0 +0.0118 [+0.0093, +0.0144]. So
the H1 rule does not depend on the clock and the 50 ms wait does. The run of the development days
in exactly the configuration above (cells 1 to 5, `patience.py prereg <folder> dev`) is made after
this file is committed, as a check of the pipeline, and is reported next to the result.

## Hypotheses and pass conditions (cell 1)

- **H1.** Hold at the front costs less than B1.
- **H2.** Hold at the front after 50 ms costs less than B1.
  Each PASSES when the 95% day-bootstrap interval of the paired difference lies below zero AND its
  exact sign-flip p, Holm-adjusted over H1 and H2, is below 0.05.
- **H3.** B0 costs more than B1 on the exchange clock (interval above zero and sign-flip p below
  0.05). Not a new claim: B1 against B0 on these days has been read on the receive clock
  (`TEST_RESULT_2026-12-12.md` and its erratum). It confirms or refutes that the result survives
  the clock correction.

Reported without a verdict: cells 2 to 5; every rule's cost, share of orders that end one and two
ticks or more worse, 95th and 99th percentile, mean of the worst 5%, time to finish; the split by
contract; the two FOMC days (12-08, 12-09) against the others.

## Power

Day-level standard deviation of the paired difference on the development days: 0.0053 (H1) and
0.0081 (H2). On 13 days the standard error is 0.0015 and 0.0022. If the true effect equals the
development estimate, the expected t is -4.4 (H1) and -5.1 (H2); at half the estimate, -2.2 and
-2.5, where the read passes about half the time. A failed read therefore does not show that the
effect is zero.

## What each outcome means

- H1 passes: holding at the front is the candidate improvement on B1 for small patient orders, to be
  settled by the desk's own split test (`research/LIVE_AB_PLAN_2026-12-13.md`), with its tail stated.
- H1 fails: not confirmed. B1 stays the reference for small patient orders.
- H2 passes too: the 50 ms wait is a second variant whose value depends on where the desk's
  re-join lands in the new queue, that is, on its true latency; it needs the desk's answer on how
  its latency is measured before it is recommended.
- H2 passes and H1 fails: the gain is the wait, not the queue place; reported as clock-dependent.
- H3 fails: B1 against B0 for small patient orders is reopened.
- A failed hypothesis is reported as failed; no rule is changed and the days are not re-read.

## Disclosures

- Fourth look at these days (B1 on 2026-12-12, its erratum, the follow step on 2026-12-13, this
  one). No hold rule and no exchange-clock replay has been run on them before. They contain the
  FOMC meeting of 12-08/09 and the December roll; the development days contain neither.
- Search on the development days in this study: 64 variants of B1 and B0 compared at once (listed
  in `research/trials.csv`): family-adjusted p (exact sign-flip, maximum |t|) 0.001 for the H2
  rule and 0.004 for the H1 rule. The H2 rule's two numbers (180 s, 25%)
  were read off a grid of 6 hold times x 4 queue fractions; the H1 rule was run for two settings
  only (3 s and 180 s at 25%) before this file. Its neighbours are run after this commit.
- Known costs on the development days, not part of the pass conditions: both rules end two ticks
  or more worse than arrival three to four times as often as B1 (table above); the H2 rule shows no
  gain in the first hour and in fast markets, none that can be told from zero in ZN alone, and
  none when the side of the order agrees with the next minute's move about 70% of the time; the
  H1 rule keeps its sign in all of those.
- No read can settle: orders implied from spread books are not in the data (an order held one tick
  behind the touch may be judged by an understated book); no market impact; arrivals carry no
  information; regular hours only.
