# Order-level (L3) signals against B1

Claude (Opus), 2026-12-13. Angle: what the order-by-order feed shows that top-of-book aggregates
do not (who is in the queue, how a level went, aggressor remainders). Development days only;
tuning on the first six of the eleven early days. Branch `worktree-agent-a5defe0e5a7df5534`.

## Verdict

**FAIL. No L3 rule beats B1.** On all four places B1 makes a choice (cross, hold after a move
away, improve in a wide spread, where to re-join), L3 information either adds almost nothing to
the prediction or acts on a decision that is worth almost nothing. Perfect-foresight bounds (below)
show why no better L3 model can change this. Nothing here depends on lone-quote fills except the
hold bound, whose value is almost entirely lone-quote fills (see 3).

## 1. What was measured, without the simulator

`scripts/l3_dataset.py` rebuilds the book with per-order priority times and adds, at sampled
one-tick top-of-book changes (both sides, 08:00-15:00 New York): far- and own-touch composition
(orders, largest share, HHI, size-weighted age, share younger than 10/100 ms, older than 5 s, old
size at the front), replenishment (refills within 2 ms of a full fill at that price, refills/traded),
cancels by age (fresh < 100 ms, old >= 1 s; since the level became best and decayed 200 ms),
aggressor events (last aggressor's side, size relative to the level, levels swept, same-side run,
1 s aggressive volume, multi-level sweeps) and aggressor remainders (a `T` record's order id that
is then added or modified in the same exchange event). Labels: `against` (the far side clears
first) and `perm5` (against, and the far price is not the best far price again within 5 s).
`scripts/l3_analyze.py`: logistic and gradient-boosted trees, out of fold by day (leave one day
out), 40k rows a day, 6 days. Full table: `l3_predictive.csv`.

| ZN / ZF | AUC `against` | share with p >= 0.95; its precision | AUC `perm5` | `perm5` precision, top 0.1% |
|---|---|---|---|---|
| imbalance only | 0.851 / 0.811 | 0 / 0 | 0.676 / 0.666 | 0.07 / 0.09 |
| 16 top-of-book features (earlier models) | 0.852 / 0.815 | 1.7%; 0.95 / 0.41%; 0.94 | 0.692 / 0.687 | 0.27 / 0.32 |
| 16 + 43 L3 features, logistic | 0.853 / 0.815 | 1.9%; 0.95 / 0.45%; 0.94 | 0.695 / 0.689 | 0.25 / 0.34 |
| 16 + L3, boosted trees | 0.850 / 0.814 | 1.4%; 0.96 / 0.28%; 0.97 | 0.680 / 0.680 | 0.19 / 0.23 |

- L3 adds at most 0.001-0.003 AUC (boosted trees, which could use interactions, do no better).
  In the B0 tail (imbalance at or above the desk's threshold: `against` 0.92 ZN, 0.89 ZF),
  no L3 feature moves `against` by more than 0.05 between terciles, and `perm5` (0.15-0.17) moves by
  at most 0.08 (sweeps); the best tercile of any feature has `perm5` <= 0.21.
- A move that does not come back is the event that pays for a cross. Its probability never
  exceeds about 0.4 even in the top 0.1% of any model: the 0.9 bar is out of reach.
- A multi-level sweep against us in the last second LOWERS `perm5` (0.105 vs 0.154 ZN, 0.087
  vs 0.170 ZF): sweeps over-shoot and come back.

**Cross trigger in the replay** (`scripts/l3_take.py`, `l3_take_ZN.csv`): a new order arrives at
the event itself, crosses at once (fill-and-kill one tick through) and then works as B1, against
B1 from the same state (calibrated world, ZN, 3 days, 750 states per group and size).

| group (one-tick market) | P(against) | P(perm5) | crossing gain, ticks: 1k / 10k DV01 |
|---|---:|---:|---|
| any state | 0.51 | 0.08 | -0.47 / -0.50 |
| imbalance at or above B0's trigger | 0.91 | 0.16 | -0.11 / -0.34 |
| imbalance >= 0.95 | 0.94 | 0.14 | -0.14 / -0.51 |
| far touch 1-2 orders, imb >= 0.8 | 0.95 | 0.11 | -0.42 / -0.68 |
| far touch >= 50% younger than 100 ms, imb >= 0.8 | 0.91 | 0.18 | -0.10 / -0.26 |
| old orders cancelling at the far touch (top 10%), imb >= 0.8 | 0.89 | 0.16 | -0.12 / -0.21 |
| run of >= 3 adverse aggressor events, imb >= 0.8 | 0.91 | 0.18 | -0.13 / -0.22 |
| adverse multi-level sweep in the last 1 s, imb >= 0.8 | 0.86 | 0.06 | -0.27 / -0.46 |

Standard errors 0.016-0.021. Crossing loses in every group. A far touch of one or two orders
clears 95% of the time but the move comes back, so crossing there is among the worst.

## 2. Improving inside a spread that has just opened (B1's `improve_wide`)

When the far side's level goes and the spread opens to two ticks, B1 rests one tick inside, at the
price that just cleared. If the far side then comes back (`far_back`, 21% ZN, 25% ZF) B1's order is
hit at the price a cross would have paid. L3 predicts this best of all four decisions
(`scripts/l3_events.py`, `l3_events.csv`): AUC 0.735 → 0.771 (ZN), 0.741 → 0.780 (ZF); top decile
`far_back` 0.45 → 0.55 (ZN), 0.49 → 0.66 (ZF). The level went by cancellation, not by a fill: 56%
(ZN) and 70% (ZF) `far_back` within 1 ms of the previous move, against 35-41% when it traded.

**Rule tested (L3 wide veto):** in such an opening on the far side, do not improve during that
wide episode if the far level went without a fill at its price in the clearing exchange event
(`veto_cancel`), or if the opening came within `veto_ms` of the previous mid change.

**Why it cannot pay:** on a ZN day with 1k orders every 5 minutes (168 orders), B1 orders met an
adverse opening while resting at the touch 62 times, but only 3 of these openings were fast (the
order is usually still re-joining after the move just before), and our own side fills the gap
before the far side returns in 79% of openings, so the improve rarely changes a fill.
Vetoing EVERY adverse opening changes 1-2% of orders and costs 0.24 mbp; a perfect-foresight veto
(skip exactly when the far side comes back) gains only +0.09 mbp [-0.07, +0.33].

## 3. Holding after a move away, and where to re-join

After our side's best improves by a tick, the old price is best again within 5 s 87% (ZN) and 86%
(ZF) of the time. L3 (new level made of an aggressor remainder, aggressor in the event) lifts the
AUC from 0.59 to 0.60 (ZN) and 0.57 to 0.59 (ZF); top decile 0.92-0.94. A perfect-foresight hold
(keep the old order exactly while the next mid change is back toward it) gains +0.43 mbp
[-0.39, +1.40] in the calibrated world but only +0.017 in the no-credit world: its value is
lone-quote fills at the old price. A real signal with AUC 0.6 recovers a small part of a bound
that is itself not significant and that vanishes without lone-quote fills. Not replayed as a rule.

## 4. Scorecard: final rule `l3_vc` (B1 + veto on cancel-cleared openings), 17 days, 6 sizes

The rule (chosen before the full run as the most L3-specific variant, not for its screen result): B1, except that when the spread has just opened from one to two ticks because the far
side's best level was removed without any fill at that price in the same exchange event, stay at
the touch (do not improve) until the spread changes. Full output: `l3_final_scorecard.txt`.

| world | saving vs B1, mbp (FIFO contracts) |
|---|---|
| calibrated (primary) | +0.004, 95% CI [-0.006, +0.018]; earlier days +0.009, later days -0.001 |
| full lone-quote credit | +0.006 |
| no lone-quote credit | -0.004 |
| no advance on cancels | +0.002 |

| cut vs B0, primary world (%) | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 30.2 | 24.6 | 19.9 | 13.7 | 5.1 | -5.8 |
| `l3_vc` | 30.2 | 24.6 | 19.9 | 13.8 | 5.2 | -5.8 |

`VERDICT: FAIL - negative in world STRESS_noxadd_ (-0.004); primary interval not above 0; a half of
the days is not positive; tail worse: [('UB', 5.0)]`. The rule changes no order at 1k-5k and only
a few at 10k-50k (UB +0.03 to +0.06 mbp, ZB and ZF -0.003 to -0.010, all |t| <= 1.5). Its gain
is within noise in every world, so whether it depends on lone-quote fills cannot be told; its
sign flips with the no-credit world.

## 5. Every variant replayed

| variant | data | primary saving vs B1, mbp [95% CI] | full / no-credit / no-advance | verdict |
|---|---|---|---|---|
| `l3_vc` veto_cancel | ZN, ZF; 6 early days; 1, 10, 50k | -0.001 [-0.002, +0.000] | -0.000 / -0.005 / +0.000 | FAIL |
| `l3_vm1` veto_ms = 1 | same | +0.000 [0.000, 0.000] (no order changed) | 0 / 0 / 0 | FAIL |
| `l3_vm5` veto_ms = 5 (top-of-book control) | same | +0.000 (no order changed) | 0 / 0 / 0 | FAIL |
| `l3_vcm1` veto_cancel + veto_ms = 1 | same | -0.001 [-0.002, +0.000] | -0.000 / -0.005 / +0.000 | FAIL |
| `ORACLE_veto` (look-ahead bound) | same | +0.089 [-0.069, +0.330] | +0.087 / +0.041 / +0.078 | bound |
| `ORACLE_hold` (look-ahead bound) | same | +0.434 [-0.389, +1.400] | +0.414 / +0.017 / +0.194 | bound |
| `ORACLE_vetoall` (never improve after an adverse opening) | same | -0.242 [-0.442, +0.037] | -0.210 / -0.393 / -0.266 | FAIL |
| `l3_vc` final | 4 FIFO contracts, 17 days, 6 sizes | see 4 | see 4 | FAIL |
| cross at signal (8 groups, 2 sizes) | ZN, 3 days, targeted arrivals | -0.10 to -0.68 tick | not run | crossing loses |

Reference check: `K_wide_never` reproduces the base run exactly (max |diff| 0.000000 mbp).

## 6. What would falsify this, and limits

- A feature family not built here (queue position of specific participants across levels, order
  ids that persist over modifies at several prices, implied liquidity that this feed does not
  carry) that pushes P(move that does not come back) above 0.9 in some state. The bounds in 2 and
  3 do not cover crossing; section 1 does, for the signals listed.
- Latency: at 1 ms the far touch is often gone before a cross arrives; at much lower latency the
  cross test should be redone.
- The hold bound depends on the lone-quote fill rule; under the reviewer's new R0_/RK_ worlds its
  value should shrink further (no-credit: +0.017 mbp).
- 6 tuning days for the predictive work, ZN and ZF for the screens (UB dataset partial, not used);
  the take test is 3 ZN days. Effects are measured against a scale of 10-20 mbp per order.
- Simulator note: the wide decision is nearly inert in the replay because real orders fill the
  gap within the 1 ms latency; this is a property of the market at this latency, not a defect.
