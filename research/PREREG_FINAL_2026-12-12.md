# Pre-registration: the final execution candidate against B0 on the untouched test days

Claude, 2026-12-12. This file is written, committed and pushed **before** any candidate is run on a
test day.

## Candidate B1 (`wide_never`)

The same mechanics as B0 except for two changes. For a buy (a sell is the mirror):

1. **Never cross on imbalance.** Rest on our own side; never send the FAK that B0 sends when the
   touch imbalance passes θ.
2. **Form the new touch in a wide spread.** When the spread is two ticks or more, rest one tick
   inside it (best bid + 1 tick for a buy), first in the queue that forms there.

Everything else is B0's:
- after the best price moves away from our order, cancel and re-join at the back of the new best;
- the adverse microprice stop of S ticks sweeps the remainder;
- a 30-minute horizon sweeps any remainder.

Policy definition: `scripts/replay_b0.py` (`FINAL_CHECK`, name `wide_never`), simulator commit given
in the run log.

## Why this candidate (development evidence only, 2026-10-29..11-20)

On the development days (uniform arrivals, seed 2, 1 ms latency), B1 cut B0's cost by:

| | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---|---|---|---|---|---|
| Average over contracts | 32% | 28% | 23% | 20% | 18% | 14% |

| | UB | ZB | ZF | ZN | ZT (pro-rata model) |
|---|---|---|---|---|---|
| Cut | 20% | 28% | 15% | 26% | 45% |
| Day-clustered t | 3.2 | 3.1 | 2.4 | 2.4 | 6.1 |

- **Stress tests.** B1 stays ahead of B0 when cancels ahead of us do not advance us (8-18%), and
  when passive credit is halved (10-28%). It is about the same at 0.5 ms and 2 ms latency.
- **Weak point.** With crossing-add fills removed, large orders turn negative (−10% to −17% at
  25k-50k DV01). These are fills where a new opposite order priced at our lone resting price trades
  with us. With half that credit, B1 still wins at every size (38% at 1k down to 8% at 50k).
- **Development primary statistic,** computed by the test script below: 22.6% (95% CI 14.8-30.3)
  over the FIFO contracts, and ZT 45.3%.
- **Rejected on development data:**
  - slicing (fails the absorb stress; fat tails);
  - resting behind, and a learned placement (not robust across day folds);
  - holds and rescue crosses (no gain);
  - next-move models (no information beyond imbalance).

## Test design (fixed now)

- **Days.** 2026-11-23, 11-24, 11-25, 11-30, 12-01, 12-02, 12-03, 12-04, 12-07, 12-08, 12-09, 12-10
  and 12-11: 13 sessions.
  - 11-26 (Thanksgiving) and 11-27 (early close) are excluded.
  - The roll (11-23..11-25) is included.
- **Contracts and matching.** ZN, ZF, ZB and UB, plus ZT with the 60% pro-rata model; ZT is reported
  separately.
- **Arrivals and sizes.** One buy and one sell at a uniform random time in every 5-minute window,
  08:00-15:00 New York, seed 3. Sizes are USD 1k, 2.5k, 5k, 10k, 25k and 50k DV01.
- **Policies, all on the same arrivals and read in one pass** (set `TEST_MAIN` in
  `scripts/replay_b0.py`):
  - B0;
  - B1 (`wide_never`);
  - `touch_never`;
  - stress twins: no-advance-on-cancel, no crossing-add credit, half crossing-add credit, half fill
    credit.
- **Latency.** 1 ms is primary. 0.5 ms and 2 ms are read for B0 and B1.

## Statistics (fixed now)

- **Primary.** The equal-weight mean over the 4 FIFO contracts × 6 sizes of the percentage cut
  against B0. Its uncertainty is found by resampling whole days (block bootstrap over the 13
  sessions, 2,000 draws).
- **Also reported:**
  - every cell;
  - the DV01-weighted cut;
  - ZT separately;
  - p95 and p99 cost;
  - median and p90 fill time;
  - stop rate;
  - each stress twin against B0 under the same stress.
- **Claims:**
  - **"B1 beats B0"** if the primary cut is above 0 and the lower 95% bootstrap bound is above 0.
  - **"B1 halves B0's cost"** only if the primary point estimate is at least 50%.
  - **"At least 50% is demonstrated"** only if the lower 95% bound is at least 50%.
- **No changes after the read.** No parameter, contract, size or day is changed after the test read,
  and the result is published whatever it is.

## How the read is made

- **Replay.** `scripts/replay_b0.py --set test_main --seed 3 --jitter-s 300 --dv01-k 1 2.5 5 10 25 50`
  on the 13 days, with `--prorata` for ZT. The output goes to `runs/test/`.
- **Latency runs.** The same command with `--policies B0 wide_never --latency-us 500` and `2000`.
- **Report.** `scripts/test_report.py test`, saved to `research/TEST_RESULT_2026-12-12.md`.
