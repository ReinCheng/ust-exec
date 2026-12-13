# Cost anatomy of B1: where its remaining cost sits, and whether any of it can be avoided

Opus (worktree study), 2026-12-13. Development days only (2026-10-29..11-20); tuning and screens on
the first 6 days; no test day read. Benchmark: arrival weighted mid (microprice). Primary world:
calibrated lone-quote fills (`K_`). Scripts: `scripts/cost_anatomy.py` (decomposition of the
reference files, no replay), `scripts/path_regret.py` (diagnostic replay of B1 that logs its state at
arrival and at every re-placement), sets `anatomy`, `anatomy2`, `anatomy_final` in `scripts/replay_b0.py`.

## Verdict

**FAIL. No rule from this angle beats B1, and the anatomy says why.** B1's cost is the drift of
the microprice between arrival and fill. Once an order is resting, completing its remainder at
market costs 0.5-1.1 tick more than the current microprice. B1's continuation costs only 0.01-0.4
tick more. Even with perfect hindsight, completing early after arrival would save at most
0.0002-0.006 tick on ZN (1k-50k DV01). Only the arrival decision has hindsight value, and that is
B0's territory, which earlier studies closed. These conclusions hold in the no-lone-quote-credit
world too (section 2), so they do not hinge on the lone-quote fill rule now under review.

## 1. Decomposition of B1's cost (reference files `K_wide_never`, FIFO roots, ticks per order)

Equal weight over contract x size cells. "Desk mix" re-weights arrivals to the desk's imbalance mix
(far-side share I in 0-0.7, peak 0.3-0.4; `scripts/desk_arrival_mix.py`). Path classes use `n_join`,
which counts every placement: a re-join after a move away AND a re-price inside a spread that opened.

| Path class | share (replay / desk) | mean cost | contribution (replay / desk) |
|---|---|---:|---|
| filled at the first placement | 49% / 34% | -0.39 / -0.56 | -0.193 / -0.188 |
| one re-placement | 45% / 59% | +0.39 / +0.31 | +0.176 / +0.182 |
| two or more | 5.9% / 7.6% | +1.35 / +1.26 | +0.078 / +0.093 |
| stop | 0.11% / 0.08% | +8.1 | +0.008 / +0.004 |
| 30-minute horizon | 0 | — | 0 |
| **total** | | | **0.064 / 0.089** |

- **The horizon never binds.** No order reached 30 minutes (median duration 30-80 s by class).
- **The stop is a thin tail.** 0.01% of orders stop at 1k, 0.12% at 50k; they contribute 0.003-0.011 tick.
- **By size,** the two-or-more class grows from 0.047 (1k) to 0.141 tick (50k, replay mix). The
  first-placement credit shrinks from -0.198 to -0.174.
- **What the re-placements are** (diagnostic replay, ZN+ZF, 6 days). In 33-37% of orders the far touch
  leaves, the spread opens and B1 re-prices one tick inside. Those orders cost +0.44-0.53 tick each,
  0.14-0.20 tick of contribution: **the largest positive piece.** A move away followed by a re-join
  happens in 14% of orders (+0.40 tick each, 0.06 contribution).
- **Regimes change the size of the cost, not its structure.** Cost per order:
  - **Time of day:** 08-09 NY costs 0.11 tick against 0.05-0.06 later (replay mix). Under the desk
    mix all periods cost 0.08-0.10.
  - **Activity** (sum of absolute trade-price changes in the 60 s before arrival, quartiles):
    0.059-0.060 in Q1-Q3, 0.076 in Q4.
  - **60 s trade drift against the order:** 0.058-0.073 within ±1 tick, 0.086-0.114 beyond +1 tick
    (7% of orders).
  - **Arrival I:** 0.08-0.13 for I ≤ 0.5, 0.02-0.04 above.
  - **Paired B1 − B0** (K_ world) is positive in every time-of-day and activity cell up to 10k, and
    negative in every one at 50k. No regime flips the ranking.
- **Avoidable in principle (hindsight).** Taking for each order the cheaper of B1 and a cross at
  arrival (top level only) gives 0.053 (replay) and 0.069 tick (desk) for the two-or-more class,
  and 0.06-0.075 tick in all. That needs foresight of which orders will be chased. The next section
  shows what can be had ex ante.

## 2. The path piece: would completing earlier have helped? (`scripts/path_regret.py`)

At every logged state, regret = B1's average price for the remaining lots minus the price of a
sweep of the remainder through the displayed far side at that instant. Positive means completing
then was cheaper. The sweep ignores latency, so this is **optimistic for completing early.**
Reproduces the reference costs exactly (max |diff| 0). ZN+ZF, 6 days, 1k/10k/50k DV01.

| State | n (1k/10k/50k) | B1 continuation vs micro (tick) | sweep vs micro | mean regret | share of states with regret > 0 |
|---|---|---|---|---|---|
| arrival | 2016 each | 0.03 / 0.06 / 0.18 | 0.50 / 0.53 / 0.69 | -0.47 / -0.47 / -0.51 | 4% / 6% / 12% |
| after a move away (re-join) | 334 / 351 / 463 | 0.05 / 0.08 / 0.19 | 0.97 | -0.93 / -0.89 / -0.78 | 1-4% |
| after the far touch left (re-price) | 747 / 821 / 1100 | 0.20 / 0.24 / 0.41 | 1.12-1.17 | -0.92 / -0.88 / -0.76 | 1-6% |
| second event | 75 / 116 / 288 | 0.22 / 0.27 / 0.40 | 1.10-1.15 | -0.89 / -0.85 / -0.74 | 2-6% |
| third or later | ≤ 101 | 0.11-0.57 | 1.08-1.27 | -0.69 to -1.0 | 0-9% |

- **Cut by what drove the move.** Trades against the far touch in the last ~100 ms, as a share of
  what is left there: above 0.5 ("heavy trading" rather than a level being pulled), regret is still
  -0.70 (re-join) and -0.81 (re-price).
- **Cut by the adverse drift so far** (0 to more than 2 ticks) **and by time since arrival** (under
  1 s to over 300 s): regret is -0.42 to -1.0 everywhere.
- **Hindsight ceiling.** Best single "complete now" per order with perfect foresight, ZN:

  | | 1k | 10k | 50k |
  |---|---:|---:|---:|
  | Arrival included | 0.026 | 0.038 | 0.058 tick |
  | **After arrival only** | **0.0002** | **0.0024** | **0.0061 tick** |
  | B1's own cost | 0.020 | 0.035 | 0.077 tick |

- **No-lone-quote-credit world** (`STRESS_noxadd_`, same diagnostic on ZN):
  - continuation costs rise at 50k (0.14-0.34 tick);
  - regret stays -0.80 to -0.96 after arrival;
  - the after-arrival hindsight ceiling is 0.0002 / 0.0040 / 0.0133 tick.
- **Conclusion.** Path-dependent urgency ("after the second move", "after a trade-driven move",
  "late in the order") has no room to work.

## 3. Rules tested (every variant replayed; screen = ZN+ZF, first 6 days, 1k/10k/50k)

Saving vs B1 in mbp (positive = cheaper than B1). The scorecard's reference check was exact (0.000000)
in every run.

| Variant | Mechanism | K_ (primary) [95% CI] | full | no credit | no-advance | Result |
|---|---|---|---|---|---|---|
| `arrtake20` | at arrival only, if far share ≤ 0.2 and the far touch covers the order, FAK at the far price | -0.873 [-1.658, -0.004] | -0.982 | -0.666 | -0.950 | worse |
| `arrband` | same, far share in [0.1, 0.2] (the only arrival bin with regret ≈ 0) | -0.332 [-1.292, +0.702] | -0.441 | -0.138 | -0.409 | worse |
| `trail` | trailing stop: adverse move from the best microprice since arrival (tighter than the stop) | -0.008 [-0.032, +0.020] | +0.009 | -0.081 | +0.009 | neutral |
| `iw2` | resting at our best when the spread opens: wait 2 ms before re-pricing inside | -0.248 [-0.444, -0.004] | -0.197 | -0.369 | -0.253 | worse |
| `iw20` | same, 20 ms | -0.246 [-0.434, +0.016] | -0.207 | -0.370 | -0.263 | worse |
| `iwnever` | never re-price a resting order into an opened spread | -0.246 [-0.435, +0.016] | -0.207 | -0.374 | -0.263 | worse |

Not replayed, because section 2 rules them out with an optimistic bound:
- cross after the n-th move;
- cross after a trade-driven move;
- staged completion before the stop;
- an earlier horizon. The horizon never binds, and completing earlier costs 0.5-1.1 tick more than B1's continuation.

A regime switch to B0 was not replayed either: B1 − B0 has the same sign in every regime cell (section 1).

**Why the re-price wait fails.** The re-price is a priority race. When the far touch leaves, the
first order one tick inside gets the next opposite order. Waiting even 2 ms hands that place to
someone else. The order is then moved away and re-joins at the back of the same price. That 2 ms,
20 ms and "never" give the same result says the race is decided within 2 ms. The loss also appears
with no lone-quote credit, so it is not an artefact of that fill rule.

## 4. Scorecard for the final rule on all 17 days (`trail`, all five contracts, six sizes)

The least bad candidate, run in full as required. Desk rule: B1, with the stop measured from the
most favourable microprice since arrival instead of from the arrival microprice. This is tighter
than or equal to the existing stop.

```
reference check K_wide_never: max |diff| = 0.000000 mbp on 85680 orders
[K_]            FIFO B0 14.50  B1 13.21  cand 13.22 | cut vs B0: B1 8.9%  cand 8.8% | saving -0.016  ZT +0.125
[full]          FIFO B0 12.42  B1 10.11  cand 10.12 | cut vs B0: B1 18.6% cand 18.5% | saving -0.017  ZT +0.090
[STRESS_noxadd_] FIFO B0 20.93 B1 22.66  cand 22.73 | cut vs B0: B1 -8.3% cand -8.6% | saving -0.067  ZT +0.142
[STRESS_noadv_] FIFO B0 14.71  B1 12.92  cand 12.94 | cut vs B0: B1 12.2% cand 12.1% | saving -0.017  ZT +0.089
PRIMARY saving vs B1: -0.016 mbp  95% CI [-0.041, +0.001]   earlier days -0.005, later days -0.025
saving by cell: zero at 1k-10k in all four contracts; 25k: ZB -0.039, ZF +0.002; 50k: UB -0.022,
ZB -0.189, ZF -0.124, ZN -0.009 (day-clustered t -0.8 to -1.8)
VERDICT: FAIL - negative in world full (-0.017); negative in world STRESS_noxadd_ (-0.067);
negative in world STRESS_noadv_ (-0.017); primary interval not above 0; a half of the days is not positive
```

- **Cut against B0 by size:** identical to B1's (8.8% against 8.9% overall). The rule changes
  nothing below 25k because the stop almost never binds there.
- **Tail test passed:** p95 cost and stop rate are not worse than B1's.
- **ZT is slightly positive** (+0.09 to +0.14 mbp in every world). This was not tuned and is
  probably noise; it is not claimed.

## 5. What would falsify this, and limits

- **Falsifier.** A causal state after arrival where completing early beats B1's continuation on
  average. Section 2 bounds this from above (no latency, displayed size only): at most 0.006 tick
  on ZN at 50k with hindsight. A rule that shows more than this in replay is suspect.
- **Uninformed arrivals and no market impact.**
  - With informed parents (drift after arrival), continuation costs rise and the arithmetic of
    section 2 can change. The desk reports no clear drift.
  - Without impact, large resting orders look cheaper than they are.
- **Fill-source split.** `src_crossadd` in the K_ files mixes aggressor residuals and passive lone
  adds (lead's note of 2026-12-13). Nothing here depends on that split.
  - The path verdict holds with no lone-quote credit at all.
  - The re-price race is lost in all four worlds.
  - The decomposition by path class uses costs only.
- **Sample.** The path diagnostic covers ZN and ZF, 6 days and three sizes. The 17-day decomposition
  covers all contracts.
- **Simulator note (not a defect).** A wake-up timer is acted on at the next exchange event, as
  every decision is. In quiet markets a timed wait therefore lasts longer than its nominal value.
