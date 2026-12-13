# Conditioning variables for the optimal policy: cross-instrument lead-lag, regimes, wide markets

Development days only (2026-10-29..11-20, 17 sessions; nothing from 11-23 on was read). New York
08:00-15:00. Scripts: `runs/analysis/` (not committed). Costs: implementation shortfall against the
arrival mid (every policy difference is identical against the arrival microprice; see 2); **mbp = 1e-3 bp of DV01** (ticks converted with each contract's tick value / DV01),
or ticks where stated. "B1" = `wide_never`. Day-clustered = statistic computed per day, then mean and
SE across the 17 days. Arrival design of the replay files: one arrival every 5 minutes (jittered),
a buy and a sell at each of 6 sizes (1, 2.5, 5, 10, 25, 50k DV01), 17,136 orders per contract; B0 is
identical across `final_dev`, `final_check`, `placement`, `placement2` (checked), so their policies
were joined order by order (85,680 orders, 32 non-stress policies).

## Summary of rules (estimated cut against B0, development days)

| # | Rule | Effect behind it | Extra cut over B1 |
|---|---|---|---|
| R1 | No cross-instrument trigger or filter. Cross-asset state at most re-scores P(far side clears in 10 ms); it never lifts it to the ~0.9 a cross needs | +0.004 AUC at 1 ms latency (+0.010-0.014 for the actionable label), gone by 5 ms | 0 |
| R2a | Keep B1 in every volatility, trend, spread and time-of-day regime for ZF/ZN/ZB/UB | B1's saving grows with volatility and after favourable moves; no regime prefers another action out of sample | 0 |
| R2b | ZT candidate: if the last mid move was < 1 s before arrival, rest one tick behind for up to 30 s, else B1 | held-out +7 pp on ZT (t = −2.2, 12/17 days), found by search | about +7 pp of B0 on ZT; needs pre-registration |
| R3a | When the spread is ≥ 2 ticks at decision time, post the whole quantity one tick inside, whatever the predicted direction; never cross, never join the old touch | inside ≈ 0.01-0.05 tick against 0.5 (touch) and 1.0 (cross) per opportunity | already in B1 (ZN small 7-12% of B0, others 0-5%) |
| R3b | No direction-conditional wide action | gap-fill direction AUC 0.62-0.70 changes no decision | 0 |

**Bottom line:**
- None of the three conditioning variables moves the policy from B1 toward the 50% target for
  ZF/ZN/ZB/UB.
- The cross-instrument signal is real, robust across days and mostly gone after 1-5 ms. It is far too
  weak to create cross states: P ≥ 0.9 occurs in under 0.01% of high-imbalance states, with or
  without it.
- Regimes change how much B1 saves, not what to do.
- Wide markets are already handled optimally by B1's inside rule; direction prediction adds nothing.
- The only lead is a ZT-specific rest-behind-after-a-move rule.

## 1. Cross-instrument lead-lag and covariance at execution horizons

Data: synchronized top-of-book streams for ZT, ZF, ZN, TN, ZB and UB (`.v.0`) and their second
contracts (`.v.1`), rebuilt from MBO with an order-level book (`build_tob.py`; one row per exchange
event that changes the touch, receive time `ts_recv`, plus aggressor-side trades). Scripts:
`leadlag_response.py`, `leadlag_model.py`, `model_summary.py`, `trigger_rate.py`.

### 1.1 Who leads whom, and how fast the response decays (event study)

For every X "move start" (X mid changes from a ≤ 1-tick spread), measure the change of Y's mid
from just before the event to the event time + τ, signed by X's move (Y ticks). X moves preceded by
a Y move in the previous 5 ms are excluded where stated (X-originated).

- **Size.** The response is small. After 1 s, Y has moved 0.02-0.05 Y ticks in X's direction per
  X move start; front → back month is larger (0.05-0.17). Most X move starts are half-tick events
  (the touch clears), many of them reverting.
- **Speed (share of the 1 s response done by τ).**

| X → Y | 0.1 ms | 0.5 ms | 1 ms | 2 ms | 5 ms | 10 ms | 100 ms |
|---|---|---|---|---|---|---|---|
| ZN → ZF | 0.13 | 0.23 | 0.35 | 0.54 | 0.78 | 0.83 | 0.93 |
| ZF → ZN | 0.12 | 0.19 | 0.28 | 0.44 | 0.73 | 0.83 | 0.91 |
| ZN → ZB | 0.10 | 0.19 | 0.31 | 0.51 | 0.72 | 0.80 | 0.91 |
| ZB → UB | 0.12 | 0.34 | 0.53 | 0.74 | 0.89 | 0.91 | 0.95 |
| ZF → ZT | 0.17 | 0.29 | 0.42 | 0.60 | 0.75 | 0.80 | 0.89 |
| ZT → ZF | 0.24 | 0.39 | 0.56 | 0.76 | 0.92 | 0.95 | 0.99 |
| ZN → TN | 0.13 | 0.25 | 0.37 | 0.53 | 0.74 | 0.78 | 0.90 |
| ZN.0 → ZN.1 | 0.01 | 0.05 | 0.10 | 0.26 | 0.61 | 0.75 | 0.88 |

  Between a quarter and a half of the response has happened within 1 ms. About 75-90% is done by
  5-10 ms, and essentially all by 100 ms. **What remains after a 1 ms latency is the 1-10 ms part,
  about half of a small number.**
- **Actionable hazard.** Take the cases where Y has not moved by +1 ms after an X-originated move
  start. Y's next move is in X's direction within (1, 10] ms with probability 2.2-3.9%, and against
  it with 0.5-1.5%. The base rate for a given direction is about 0.1%. That is a 20-30× hazard lift,
  but on a tiny base: a 1-tick move in ZN raises the chance that ZF's far side clears in the next
  10 ms from about 0.1% to about 3.9%.
- **Lead index.** Net(X→Y) − net(Y→X), where net = same − opposite within 10 ms, in percentage
  points; days on which the leader leads are in brackets. The order is
  **UB ≳ ZB ≳ ZN > ZF > ZT, with TN last.**
  - ZN leads ZF (+0.93 [17/17]), ZT (+0.85 [17/17]) and TN (+0.74 [15/17]);
  - ZB leads ZN weakly (+0.27 [15/17]); UB and ZN are level (ZN +0.04, ahead on 8/17);
  - UB leads ZB (+0.25 [12/17]), ZF (+0.34 [14/17]), ZT (+0.44 [15/17]) and TN (+0.82 [16/17]);
  - ZB leads ZF (+0.37 [11/17]), ZT (+0.43 [14/17]) and TN (+0.71 [17/17]);
  - ZF leads ZT (+0.52 [13/17]); ZT, ZF and TN are level with each other;
  - **the front month leads the back month in every root** (+7 to +25 pp, on 14-16 of 14-17 days).
    The back month never leads: its response is zero or negative.
  All the front-month asymmetries are under 1 pp: the curve moves almost together, with the
  long end slightly ahead.

### 1.2 Predictive gain over the contract's own state (cross-fitted by day)

Rows: the wave-2 flip dataset (`runs/flip`), 60,000 sampled per day per contract, 1-tick spread,
both sides, 1.02 M rows per target. Labels:
- next_dir: the next mid move is against the resting side;
- clear10: the far side clears within 10 ms (as in the race model);
- clear10_act: no move in (t, t+1 ms], and the far side clears in (t+1, t+11] ms. This is what an
  order decided at t and landing at t + 1 ms can use.

Models: gradient boosting, 4 day folds (train on 3, score the 4th), metrics per held-out day.
Baselines:
- own imbalance;
- own 16 MBO features + own price/flow history: mid and microprice changes over 2 ms-1 s, signed
  trade flow over 10 ms-1 s, decayed last move (`own16+hist`).

Cross block: the same 15 history features for each of the 5 other fronts and the own back month,
taken at t − L.

**Gain over own imbalance alone** (what the brief asked for), cross features at L = 1 ms:

| target, subset | ZT | ZF | ZN | ZB | UB |
|---|---|---|---|---|---|
| next_dir, all: AUC 0.80-0.86 → | +0.0014 | +0.0016 | +0.0007 | +0.0009 | +0.0001 |
| next_dir, imbalance ≥ 0.7 | +0.0006 | −0.0048 | −0.0077 | −0.0093 | −0.0076 |
| clear10, all: AUC 0.92-0.93 → | +0.021 | +0.020 | +0.014 | +0.014 | +0.013 |
| clear10, imbalance ≥ 0.7: AUC 0.76-0.82 → | +0.055 | +0.067 | +0.053 | +0.050 | +0.041 |

These "over imbalance" gains are mostly a proxy for the contract's own activity. The own 16 MBO
features + own history alone add +0.09 to +0.11 AUC in the same subset. The right yardstick is
therefore the gain over own16+hist:

| over own16+hist (AUC gain; log-loss gain %; days better of 17) | L = 0 | L = 1 ms | L = 5 ms | L = 20 ms |
|---|---|---|---|---|
| next_dir, all (own AUC 0.80-0.86) | −0.0002..+0.0005; −0.06..+0.16% | −0.0005..+0.0004; −0.11..+0.16% | ≤ +0.0001 | – |
| next_dir, imbalance ≥ 0.7 (own 0.62-0.67) | – | −0.0008..−0.0025 (worse) | – | – |
| clear10, all (own 0.953-0.961) | +0.0018..+0.0039; 1.4-2.8%; 16-17 | +0.0004..+0.0018; 0.2-1.2%; 8-16 | ≈ 0; <0 | <0 |
| clear10, imbalance ≥ 0.7 (own 0.874-0.914) | +0.0075..+0.0103; 2.2-3.2%; 17 | +0.0023..+0.0043; 0.7-1.5%; 14-17 | +0.0002..+0.0007; ≈ 0; 7-9 | – |
| clear10_act, imbalance ≥ 0.7 (own 0.835-0.883; all info at t, outcome after t + 1 ms) | +0.0096..+0.0145; 2.1-3.4%; 17 | – | – | – |

- **Next-move direction: no cross-instrument gain at any latency.** It is negative in the
  high-imbalance states where B0 decides. This matches the brief's AUC 0.871 vs 0.868 finding: the
  direction is almost fully in the own queue.
- **Far side clears within 10 ms: a real, day-robust but small gain.** Information known at t
  improves the forecast of a clear after the order lands (t + 1 ms) by +0.010-0.015 AUC and
  2-3.4% log-loss, on 17/17 days for every contract. It **survives 1 ms only in this sense**.
  Delaying the cross-asset data by 1 ms relative to the own book halves the gain, and at 5 ms it
  is gone. Decay half-life ≈ 1 ms; zero by 5 ms.
- **Leaders** (one leader at a time, clear10, imbalance ≥ 0.7, L = 1 ms, AUC gain):
  - ZN is the most useful leader for ZF (+0.0031), ZB (+0.0016) and UB (+0.0018);
  - ZF is the most useful leader for ZN (+0.0017) and ZT (+0.0031);
  - TN and UB add about +0.001 to ZT;
  - the own back month adds 0 everywhere (−0.0002..+0.0002).
- **Economic value: none.** Crossing pays only when P(adverse) > about 0.9. Among high-imbalance
  states (clear10_act label, ZN), the own-feature model reaches p ≥ 0.8 in 0.047% of states (hit
  0.81) and p ≥ 0.9 in 0.004%. Adding cross features gives 0.072% (hit 0.84) and 0.005% (hit 0.86).
  ZT: p ≥ 0.8 in 0.000% → 0.007% (hit 0.65). ZF: 0.003% → 0.009% (hit 0.72). The trigger region
  the cross needs barely exists with or without other contracts. The brief also found that the
  10 ms race model fails as a cross trigger and adds little as a filter, so a +0.004-0.014 AUC
  refinement of it cannot be worth a measurable cut.

**Rule implied (R1): do not condition the cross decision on other contracts.**
- Exact form if one insisted: cross only when the own B0 trigger fires AND
  P_clear10(own16+hist + ZN/ZF state at t) ≥ 0.9.
- It would fire in < 0.01% of high-imbalance states.
- Estimated cut against B0: 0 beyond B1 (below simulation noise).
- Cross-asset state is at most a feature for a future 1-5 ms hazard model. A 1 ms latency keeps
  about half of a gain that is already small.


## 2. Volatility and trend regimes

Data: the joined replay table plus arrival-state features measured directly on the MBO top of book
at `t_arr` (receive time, causal): realised mid path length over 1/10/60 s (`rv`, ticks), signed mid
change over 1/10/60 s relative to the order side (`tr`, + = price ran away from the order), signed
aggressor flow, spread, time in the current spread state, time of day. Look-ahead diagnostics
(next mid move, mid at +10 s) only describe the regimes. Scripts: `regime_build.py`,
`regime_tables.py`, `regime_reg.py`, `regime_rules.py`. Tables: `runs/analysis/out/regime_tables.csv`,
`regime_rules.csv`.

**Benchmark.** The owner's primary benchmark is the arrival microprice. Every policy-versus-policy
difference below (savings, best action, rule gains) is the same under the mid and the microprice,
because the reference cancels. Pooled cuts are also identical, because each arrival has a buy and a
sell. Only cut ratios inside side-oriented bins (trend, flow) depend on the benchmark; both are given
where it matters.

Baseline in this table (equal weight per order, bp): B1 cuts B0 by 14.0% (ZF), 23.3% (ZN), 25.9% (ZB),
19.7% (UB), 19.7% pooled over those four, 39.3% (ZT).

### 2.1 Short-horizon volatility: B1's saving grows with it; the best action does not change

B1 saving (B0 − B1, mbp) by realised mid path over the last 10 s, ZF/ZN/ZB/UB pooled:

| rv10 (ticks) | share | 1-5k saving | cut | 10-50k saving | cut |
|---|---|---|---|---|---|
| 0 | 56% | 1.72 ± 0.56 | 22% | 1.99 ± 0.61 | 14% |
| 0.5-2 | 15% | 2.96 ± 1.30 | 30% | 1.91 ± 1.21 | 12% |
| 2.5-6 | 15% | 1.91 ± 1.17 | 20% | 3.60 ± 1.14 | 18% |
| > 6 | 14% | 4.47 ± 1.71 | 42% | 4.79 ± 1.39 | 23% |

- Regression with contract × size fixed effects, day-clustered: +0.96 mbp (1-5k, t = 2.2) and
  +1.15 mbp (10-50k, t = 2.1) per unit of log(1 + rv10). rv60 is weaker (t ≈ 1.6).
- Fold stability (4 day folds, sizes pooled): the > 6 bin saves 2.8-5.6 mbp in every fold, the
  quiet bin 1.5-2.2 mbp.
- ZT: no volatility gradient (t = 0.3 for rv10, 1.4 for rv60); B1 saves about 10 mbp everywhere.
- Mechanism: B0's imbalance cross fires more often when the book is active, and every needless cross
  costs about a tick.
- Best action per bin: B1 or a statistically identical variant in every bin (no alternative beats
  B1 by more than 1 SE with a majority of days).

**Rule implied: none beyond B1.** Volatility scales B1's advantage; it does not call for a different
action. Estimated cut against B0: B1's (no extra).

### 2.2 Recent trend: mean reversion is strong, but crossing never pays

- Direct MBO measurement at the arrivals: after the mid moved ≥ 1 tick **toward** the order in the
  last 1 s (for a buy: price fell), the next mid move is adverse 72-88% of the time (ZF 0.72,
  ZN 0.85, ZB 0.84, UB 0.88). After it moved ≥ 1 tick away, the next move is adverse only 12-26%.
  About 2.5% of arrivals (1 s window) and 25% (10 s window) are in a trend state.
- Even at P(next adverse) ≈ 0.85, crossing at arrival is worse than B1 for small orders:
  cross − B1 = +14 to +42 mbp (ZB 13.7 ± 12.7, UB 15.7 ± 8.1, ZN 22.7 ± 11.6, ZF 42.2 ± 10.4).
  B1 there costs 0.30-0.42 tick against 0.50 for the cross; the 0.9 break-even of the brief holds.
- B1's saving is concentrated after a move toward the order. 10 s window, ZF/ZN/ZB/UB: saving
  6.5-7.0 mbp (cut 9-12%) after a ≥ 1-tick favourable move, 1.8-2.3 mbp with no move, 0.9 mbp (cut
  −2 to −3%: no saving) after a ≥ 1-tick adverse move. Regression: |trend| ≥ 1 tick +4.2/+5.3 mbp
  (t 2.7/3.1), adverse sign −5.6/−6.2 mbp (t −3.0/−2.9). Favourable > adverse in all 4 folds.
  Reading: after a favourable move B0's imbalance trigger fires into the reversion and pays the
  spread; after an adverse move both policies just wait for the reversion.
  Under the **microprice** benchmark the trend bins look much less extreme, because the microprice
  already prices most of the reversion. ZF/ZN/ZB/UB, 10 s window:
  - favourable move: B1 cut 34% (1-5k) and 23% (10-50k);
  - no move: 23% and 15%;
  - adverse move: 54% and 10% (B0 costs only 1.6 and 9.0 mbp there).

  Savings in mbp are unchanged.
- 60 s trend: same sign, weaker (−0.85 mbp per tick of adverse trend, t ≈ −1.8/−2.3).
- Best action: B1 or noise-level alternatives in every ZF/ZN/ZB/UB trend bin; after an adverse 10 s
  move `touch_never` ties (−0.05 to −0.07 mbp).

**Rule implied: none for ZF/ZN/ZB/UB** (cross now is never better; waiting = B1).

### 2.3 Spread state and time of day

- Arrivals in a wide market are rare (0.4% of ZF/ZN/ZB/UB arrivals, 1.3% of ZT); no significant
  difference in B1's saving (t < 2), so section 3 treats wide markets directly.
- Time in the current spread state (a proxy for "a tick just completed"): no effect for ZF/ZN/ZB/UB.
- Time of day: no effect for ZF/ZN/ZB/UB (08:00-08:30, 08:30-09:00, after 14:00 all |t| < 1). ZT's
  saving is smaller after 14:00 (−7 to −8 mbp, t ≈ −1.9 to −2.0).

### 2.4 Cross-fitted regime-switching rules (the decisive test)

Leave-one-day-out: on 16 days pick, for each (contract group, order size, regime bin), the policy
with the lowest mean cost (pools: all 13 candidates incl. "cross now"; a "robust" pool without
rest-behind; a "cross or wait" pool), optionally only if it beats B1 with t > 2 on the training days;
apply to the held-out day. 10 regime variables × 3 pools × 2 shrinkage levels = 60 rules + a no-regime
control.

- **ZF/ZN/ZB/UB: no rule beats B1 out of sample.** Held-out change against B1 ranges from −0.05 to
  +2.5 mbp (worse); the best (`fl10`, robust pool) is −0.05 mbp, t = −0.24. With the t > 2 shrinkage
  the rules almost never switch (< 0.4% of orders) and equal B1.
- **ZT: one family helps, and it is the rest-behind family the brief rejected unconditionally.**
  Conditional on a recent price change it may be real:
  - rule "rest 1 tick behind for up to 30 s, then B1, when the last mid move was < 1 s ago (11% of
    arrivals); otherwise B1": ZT cut 39.3% → 46.6% (−1.83 mbp, t = −2.15, better on 12/17 days);
  - threshold neighbours are weaker (300 ms: t = −1.0; 3 s: t = −0.5);
  - the LODO selector on "time in spread state" bins gives 49.9% (t = −2.7, 11/17 days).
  - **This was found by search over about 75 variants: treat it as a candidate for
    pre-registration, not a result.** Same rule on ZF/ZN/ZB/UB: −0.3 to +0.1 mbp (nothing).

**Rules implied (section 2):**
- (R2a) Keep B1 in all regimes for ZF/ZN/ZB/UB. Estimated extra cut: 0.
- (R2b) ZT candidate: if `now − t_last_mid_change < 1000 ms` at arrival, rest one tick behind the
  touch for up to 30 s (B1 logic otherwise, re-join on step-up), else B1. Estimated: about +7 pp of
  B0 on ZT (39% → 46%); needs a pre-registered test.

## 3. Wide markets (spread ≥ 2 ticks)

Data: front-contract top of book rebuilt from MBO (`build_tob.py`, receive time), all wide episodes
starting 08:00-15:00 (`wide.py`, `wide_analysis.py`; `runs/analysis/out/wide_episodes.parquet`).
An episode starts when the spread goes from 1 tick to ≥ 2 and ends at the first event with a 1-tick
spread. "Decision time" = start + 1 ms (our latency).

### 3.1 How often and how long

| | ZT | ZF | ZN | TN | ZB | UB |
|---|---|---|---|---|---|---|
| episodes / day | 6,952 | 6,812 | 4,845 | 6,620 | 3,941 | 4,232 |
| time wide (% of session) | 0.99 | 0.20 | 0.023 | 0.99 | 0.12 | 0.22 |
| worst day (%) | 1.79 | 0.64 | 0.12 | 1.89 | 0.25 | 0.56 |
| median duration (ms) | 0.094 | 0.069 | 0.042 | 0.130 | 0.051 | 0.066 |
| p90 / p99 duration (ms) | 9.6 / 921 | 0.6 / 127 | 0.34 / 2.2 | 32 / 879 | 0.6 / 151 | 1.1 / 324 |
| still wide at +1 ms (%) | 24.7 | 11.3 | 5.1 | 26.5 | 9.2 | 13.6 |
| still wide at +1 ms, per day | 1,720 | 773 | 248 | 1,757 | 362 | 575 |
| still wide at +10 / +100 ms (%) | 9.9 / 4.9 | 3.0 / 1.1 | 0.48 / 0.15 | 14.1 / 6.5 | 3.3 / 1.3 | 5.2 / 2.2 |
| start triggered by a trade (%) | 86 | 92 | 93 | 75 | 91 | 90 |
| spread ≥ 3 ticks (% of episodes) | 0.06 | 0.15 | 0.09 | 0.05 | 0.06 | 0.05 |

- A wide market is almost always the gap left when a touch level is traded out; most close within
  0.1 ms, before a 1 ms order can act. Only the episodes still open at +1 ms are actionable.
- **Race risk.** Of those still open at +1 ms, the share that closes in the next 0.5 ms is 45% (ZN),
  24% (ZF), 20% (ZB), 15% (UB), 11% (ZT) and 9% (TN). So in ZN an inside order sent at +1 ms often
  races other inside orders. The simulator (and section 3.3) assumes we are first when the level is
  still empty at +1 ms, which is optimistic for ZN.

### 3.2 Which side fills the gap, and is it predictable?

Orientation: d = the direction of the vacated side (ask cleared: d = +1). "Continue" = the stay side
steps into the gap (the mid completes a one-tick move in direction d). "Refill" = the vacated side
comes back.

| | ZT | ZF | ZN | TN | ZB | UB |
|---|---|---|---|---|---|---|
| continue, all episodes (%) | 71 | 74 | 79 | 73 | 83 | 81 |
| day range (%) | 67-75 | 68-78 | 73-82 | 67-77 | 79-86 | 78-85 |
| continue, open at +1 ms (%) | 52 | 51 | 58 | 50 | 59 | 58 |
| day range (%) | 48-55 | 45-58 | 49-69 | 45-57 | 54-75 | 54-70 |
| open at +1 ms, trade start / other start (%) | 56 / 41 | 56 / 36 | 63 / 39 | 60 / 43 | 64 / 48 | 61 / 50 |
| AUC of continue (HGB, 4 day folds) | 0.62 | 0.67 | 0.70 | 0.63 | 0.64 | 0.62 |
| worst-day AUC | 0.58 | 0.63 | 0.63 | 0.58 | 0.57 | 0.55 |
| P(continue) when p ≥ 0.8 (share of episodes) | 0.81 (1%) | 0.79 (4%) | 0.85 (12%) | 0.88 (2%) | 0.88 (4%) | 0.87 (4%) |

- Unconditionally the gap is mostly closed by continuation (the price completes the tick: mid
  +0.72 to +0.83 ticks in direction d at the close; +0.53 to +0.54 ticks at 10 s).
- Once the gap survives 1 ms it is close to a coin flip (50-59% continue). A trade-driven start
  continues more often (56-64%) than a cancel-driven one (36-50%).
- Features at +1 ms (queues on both sides now and before the episode, start volume, oriented flow
  over 10/100/1000 ms, 1 s and 10 s trend, realised volatility, the lead contract's 5 and 50 ms move
  and imbalance, time of day) give a day-stable but modest AUC of 0.62-0.70.

### 3.3 What is the best action in a wide market, and what is it worth?

A one-lot buy and sell is decided at +1 ms in every 2-tick episode still open. Costs are in ticks
against the wide mid at decision time:
- CROSS: take the far touch.
- INSIDE: post alone at the middle price; filled by a contra aggressor at or through it or by a
  contra quote at it (the crossing-add fill).
- TOUCH: join the back of the own touch; filled when contra volume at or through the price exceeds
  the displayed queue, with no cancel credit.

An unfilled passive order is completed at horizon T in one of two ways: "x" crosses at the far touch
at T (conservative), "m" fills at the mid at T (optimistic).

| T = 10 s, mark x | cross | inside | touch | ex-post best of the three | inside fill rate |
|---|---|---|---|---|---|
| ZT | 1.00 | 0.032-0.039 | 0.51-0.52 | −0.07 to −0.08 | 97-98% |
| ZF | 1.00 | 0.019-0.028 | 0.50-0.52 | −0.15 to −0.16 | 99% |
| ZN | 1.00 | 0.004-0.011 | 0.37-0.51 | −0.15 to −0.18 | 99.5-99.8% |
| TN | 1.00 | 0.047-0.048 | 0.51-0.52 | −0.05 | 96% |
| ZB | 1.00 | 0.024-0.038 | 0.48-0.49 | −0.05 to −0.07 | 97-98% |
| UB | 1.00 | 0.036-0.047 | 0.48-0.51 | −0.04 to −0.05 | 96-97% |

(Ranges are over "price moving toward the order" versus "away from it".) With the mid mark (m),
TOUCH falls to about 0.0-0.07 tick, INSIDE stays at 0.00-0.03, and CROSS stays at 1.0.

- **INSIDE dominates in every contract, in both directions and under both marks.** A rule that
  chooses CROSS, INSIDE or TOUCH by contract, direction and the continuation probability (fitted on
  3 day folds, applied to the 4th) picks INSIDE in 99.9% of cases and gains nothing over always
  INSIDE (ZT 0.0355 against 0.0355; ZB 0.0309 against 0.0305 tick). Predicting the direction does
  not change the action: whichever side fills the gap, the order alone at the middle price is
  filled first (by a contra aggressor or a contra quote), or it is first in the new queue.
- **Per opportunity,** INSIDE is worth about 1 tick against crossing and about 0.45-0.5 tick against
  joining the touch (conservative mark; about 0-0.07 tick with the mid mark). The 0.05-0.15 tick gap
  to the ex-post best is the most that any wide-market predictor could add, and it is not
  predictable.
- **Per order (simulator, B1 − `touch_never`; B1 differs from `touch_never` only in wide markets):**
  - ZN: 0.76 ± 0.30 mbp at 1k (12% of B0's cost), 8.9% at 2.5k, 7.0% at 5k, 6.1% at 10k, 2.9% at 25k
    and 2.0% at 50k;
  - ZF, ZB, UB at 1-5k: 2-5% of B0; at 25-50k: 0-3%;
  - ZT: −0.4% to +0.3% (nothing, although ZT is wide most often).
  - By day the sign is unstable for small orders: wide beats touch on only 24-65% of days. The gain
    comes from a few days with many persistent gaps.

**Rules implied (section 3):**
- (R3a) Keep B1's wide action: when the spread is ≥ 2 ticks at decision time (≥ 1 ms after the
  gap opened), post the whole working quantity one tick inside the own touch, whatever the
  predicted direction. Never cross a wide market, and do not join the old touch. Estimated cut: the
  B1 − `touch_never` numbers above (ZN small about 7-12% of B0, others 0-5%), already in B1.
- (R3b) No direction-conditional wide action: the continuation model (AUC 0.62-0.70) changes no
  decision. Estimated extra cut: 0.
- (R3c) A risk note for ZN, not a rule: 45% of ZN gaps that survive 1 ms close within the next
  0.5 ms, so the simulated value of the inside order there is an upper bound.


## Caveats

- Simulator caveats apply to every replay number: virtual orders, no impact, we are first at an
  empty inside level at +1 ms, and crossing-add fills. Section 3.1's race numbers show this last
  assumption is optimistic for ZN.
- The section 3.3 one-lot model is simpler than the simulator: no cancels ahead, and the cleanup
  at horizon T is either a cross (pessimistic) or the mid (optimistic).
- Arrivals are 5-minute samples (about 1,400 arrival times per contract), so regime bins with fewer
  than about 300 orders are noisy. All statistics are day-clustered, and rules were selected
  leave-one-day-out or by 4 day folds.
- 2026-11-11 (Veterans Day, cash market closed) is included as a dev day; it is thin.
- The regime study reuses existing replay outputs only; no new policies were simulated.

## Files

- Report: `runs/math/conditioning.md`.
- Scripts (in `runs/analysis/`):
  - `build_tob.py`, `common.py`;
  - `leadlag_response.py`, `leadlag_model.py`, `model_summary.py`, `trigger_rate.py`;
  - `regime_build.py`, `regime_common.py`, `regime_tables.py`, `regime_reg.py`, `regime_rules.py`;
  - `wide.py`, `wide_analysis.py`.
- Outputs (in `runs/analysis/out/`):
  - `response.parquet`;
  - `model_{ZT,ZF,ZN,ZB,UB}.parquet`, `model_summary.csv`;
  - `orders_wide.parquet`, `regime_tables.csv`, `regime_rules.csv`;
  - `wide_episodes.parquet`.
- Top-of-book streams (8.8 GB): `runs/analysis/tob/`.
