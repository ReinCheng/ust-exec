# Pre-registration: the follow step on the test days (written before the read, 2026-12-13)

One read of the 13 test days (`runs/test_days.txt`, 2026-11-23 to 12-11) for one model family: the
**follow step** of the large-order study (`research/beat_b1/large_orders.md`), frozen there on 6
development days before its 17-day run. Nothing is tuned after this read.

## Rules (code at the commit of this file)
- **B1 + follow** (`follow_t`): B1, and when the order has stood 200 ms at a price better than
  every other order on its side, it re-joins the real touch at the back
  (`follow_ms=200, follow_alone=True`; set `follow` in `scripts/replay_b0.py`).
- **B0 + follow** (`B0_follow`): the desk's rule with the same step. Same parameter.
- References: B0 and B1 (`wide_never`), set `base`, re-run on the test days in the same worlds.

Run arguments as on the development days: `--seed 2 --jitter-s 300 --dv01-k 1 2.5 5 10 25 50`,
1 ms latency; ZT with `--prorata --match kc`. Worlds: full credit (``), no advance
(`STRESS_noadv_`), central (`RK_`), residuals only (`R0_`), and the adverse-only stress (`ADV_`,
look-ahead in the fill model, set `adverse`). Statistic: saving in mbp against the arrival weighted
mid, paired by order, equal weight over contract x size cells of ZN, ZF, ZB, UB; 95% interval from
2,000 day-bootstrap draws (`scripts/world_table.py`, seed 0). ZT is reported apart.

## Development-day values (17 days)
| Saving, mbp | full | no advance | central | residuals only | adverse-only |
|---|---|---|---|---|---|
| B0 + follow against B0 | +0.13 [+0.09, +0.19] | +0.19 [+0.13, +0.25] | +2.06 [+1.79, +2.38] | +9.06 [+8.13, +10.18] | +3.71 [+3.17, +4.26] |
| B1 + follow against B1 | +0.50 [+0.38, +0.62] | +0.54 [+0.41, +0.66] | +3.87 [+3.48, +4.29] | +16.2 [+15.0, +17.6] | -0.24 [-0.60, +0.09] |

Known on development days and not part of the pass conditions: B1 + follow FAILS the scorecard's
tail criterion (95th percentile cost worse than B1's by more than 5% in 5 of 24 cells; spread of
cost up 0-10%; completion time up 16-25% at 50k), and it is worse than B1 at 1k-25k in the
adverse-only world.

## Hypotheses and pass conditions
- **H1 (the step never hurts the desk's rule).** B0 + follow against B0, all sizes: point estimate
  above 0 in all five worlds, interval above 0 in the central, residuals-only and adverse-only
  worlds; at 25k and at 50k the point estimate is above 0 in every world.
- **H2 (the step improves B1 where fills are not adversely selected).** B1 + follow against B1,
  all sizes: interval above 0 in the full-credit, no-advance and central worlds.
- **H3 (reported, expected to hold).** In the adverse-only world B1 + follow is worse than B1 at
  1k-25k. If instead it is better there, the development-day reading of that world was noise.

Secondary, reported without a verdict: cost of B0, B1, B1 + follow and B0 + follow by size in
every world (B1 against B0 in the R0, RK and ADV worlds has not been read on test days before);
spread of cost, completion time, stop rate; ZT.

## What each outcome means
- H1 passes: the step is recommended on top of whichever rule the desk runs for 10k DV01 and above.
- H2 passes: B1 + follow is the best estimate for large orders unless lone-quote fills are strongly
  adversely selected; the choice between it and B0 + follow at 10k+ stays open (it turns on the
  adverse-only world, which no backtest can rule in or out).
- A failed hypothesis is reported as failed; the rule is not changed and the days are not re-read.

Multiple testing: third look at these days (B1 on 2026-12-12, its erratum, this). Five studies
produced one candidate family; the step's parameter was chosen from a grid of five on 6 days.
