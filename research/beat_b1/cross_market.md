# Can the other four contracts beat B1? (cross-market information, 2026-12-13)

**Verdict: FAIL.** No rule driven by the other contracts beats B1 by a margin the scorecard can
tell from zero. The best mechanism (cross when the others have just been bought hard and our own
book already leans) saves **+0.09 mbp per order, 95% interval [-0.06, +0.26]**, 0.7% of B1's cost
(four FIFO contracts, 17 development days); 0.00 with full lone-quote credit, +0.31 with none. The
curve reprices within about a millisecond: when a move elsewhere is visible, our own book has
either reacted or was not going to. Branch `worktree-agent-a8dd6f923ae47a0d2`.

## 1. Mechanism tested

The five contracts are one yield curve; a leader's records are information B1's earlier studies
(own book only) did not have. Two uses: *urgency* (cross before our touch catches up with a move
elsewhere) and *patience* (do not step inside a gap, or chase, when the others say our move will
come back). The signal (`src/ustexec/xmkt.py`, same code in measurement and replay), over the last
W ms: the *move* = mean change of the other four contracts' weighted mids, in our ticks through the
yield value of a tick, equal weights; the *burst* = their signed aggressor volume in USD DV01. Only
records with `ts_recv` <= the decision time are used; the order still needs 1 ms. The replay now
also decides at the others' records between our own events.

## 2. Measured first, without the simulator (`scripts/xmkt_measure.py`)

08:00-15:00 New York, W = 2 ms, own ticks; ranges over ZN, ZF, ZB, UB; tuning = 11 earlier days,
check = 6 later days. "Cross result" = mid 10 s later minus the far touch, in the order's direction,
for a cross landing 1 ms after the trigger that finds the touch still there. A passive fill earns
-0.03 to -0.04 on that yardstick (level clears: ZN 0.037, ZF 0.044, ZB 0.034, UB 0.044 adverse
ticks), so a cross pays only above about -0.04.

| trigger (our touch unchanged over W, one-tick market) | per day | far touch gone in 10 ms | gone and not back at 10 s | cross result, tuning | check |
|---|---:|---:|---:|---:|---:|
| none; our side's share of the touch >= 0.9 (own book only; every 7th record) | 38k-107k | 0.09-0.12 | 0.05-0.07 | -0.06 to -0.09 | -0.05 to -0.08 |
| others' weighted mid moved >= 0.05 tick; share < 0.7 | 11.6k-20.7k | 0.005-0.008 | 0.003-0.004 | -0.52 to -0.53 | -0.51 to -0.53 |
| the same move; share >= 0.9 | 780-1,780 | 0.19-0.28 | 0.10-0.15 | -0.04 to -0.07 | -0.00 to -0.04 |
| others' burst >= 10k DV01; share 0.7-0.9 | 380-600 | 0.24-0.30 | 0.15-0.17 | -0.06 to -0.08 | -0.06 to -0.10 |
| **others' burst >= 10k DV01; share >= 0.9** | 118-237 | 0.51-0.60 | 0.30-0.33 | **+0.02 to +0.05** (s.e. 0.01-0.03) | -0.05 to +0.05 |
| burst 30k-100k; share >= 0.9 | 10-26 | 0.74-0.86 | 0.46-0.50 | +0.10 to +0.17 (s.e. 0.06-0.09) | -0.05 to +0.21 |
| burst >= 10k; share >= 0.9; order lands after 3 ms | 118-237 | 0.28-0.33 | 0.15-0.18 | -0.06 to +0.01 | -0.10 to +0.02 |

- **Lead-lag.** After the others' weighted mid has moved and ours has not, our far touch goes
  within 10 ms in under 1% of cases unless our own book already leans, and then the cross is worth
  what the lean alone says, to within 0.02 tick (rows 1 and 3).
- **Precision against the break-even.** "Adverse move that does not come back" reaches 0.30-0.33
  at 120-240 events a day and 0.46-0.50 at 10-26 a day; the brief's break-even is about 0.9. On the
  markout yardstick only a *trade burst with a leaning own book* beats the passive alternative, by
  0.06-0.09 tick per cross on tuning days and about 0.03 on check days, and only if the order
  lands within about 1 ms (after 3 ms the touch is gone 56-63% of the time).
- **Patience.** When a touch clears and the spread opens (4.3k-7.1k a day) the gap refills 17-26%
  of the time, but 44-63% when the others moved against the clear by >= 0.03 tick (140-510 a day;
  check days 43-70%) and 11-17% when they moved with it. One-tick moves reverse 90-94% of the time,
  75-81% when the others moved >= 0.1 tick with them. A passive fill at a level clear costs
  0.04-0.05 tick when the others had moved with the clear, 0.03-0.045 otherwise: nothing to cancel.

## 3. The final rule (`xb_w2_b10_i90`, set `x_final` in `scripts/replay_b0.py`)

B1, plus: in a one-tick market, if the other four contracts' signed aggressor volume over the last
2 ms is >= 10k USD DV01 against the order (bought, for a buy) and our side's share of the touch is
>= 0.9, cancel and send a fill-and-kill at the far touch; one attempt per 2 ms; a miss re-joins as
B0 does. Checked at our own events and at the others' fills. `Policy`: `x_win_ms=2.0, x_burst=10.0,
x_burst_imb=0.9`; stop and horizon as B1. Three numbers, the same for every contract, taken from
the table above (first grid values where the markout clears the yardstick); the tuning-day screen of
seven variants (section 5) did not contradict them (t = 2.0, 9 of 11 days positive).

## 4. Scorecard, all 17 days (`scripts/beat_b1.py xfinal xb_w2_b10_i90`; cell tables reflowed)

```
reference check K_wide_never: max |diff| = 0.000000 mbp on 85680 orders
[K_] calibrated lone-quote fills (primary): 17 days, 85680 paired orders
  FIFO mean cost (mbp): B0 14.50  B1 13.21  candidate 13.11  | cut vs B0: B1 8.9%  candidate 9.6%
  saving vs B1 (mbp): primary contracts +0.093   ZT +0.295
[full] full lone-quote credit (optimistic)
  FIFO mean cost (mbp): B0 12.42  B1 10.11  candidate 10.11  | cut vs B0: B1 18.6%  candidate 18.6%
  saving vs B1 (mbp): primary contracts -0.000   ZT -0.298
[STRESS_noxadd_] no lone-quote credit (pessimistic)
  FIFO mean cost (mbp): B0 20.93  B1 22.66  candidate 22.35  | cut vs B0: B1 -8.3%  candidate -6.8%
  saving vs B1 (mbp): primary contracts +0.311   ZT +1.948
[STRESS_noadv_] cancels ahead of us do not move us up
  FIFO mean cost (mbp): B0 14.71  B1 12.92  candidate 12.89  | cut vs B0: B1 12.2%  candidate 12.4%
  saving vs B1 (mbp): primary contracts +0.036   ZT -0.109
PRIMARY saving vs B1: +0.093 mbp  95% CI [-0.055, +0.261]   earlier days +0.154, later days +0.039
saving by cell (mbp):        1k     2.5k   5k     10k    25k    50k
  UB                       -0.405 -0.342 -0.215 -0.178 -0.211  0.644
  ZB                        0.289  0.321  0.391  0.268  0.191  0.599
  ZF                        0.284  0.250  0.162  0.040  0.221  0.739
  ZN                       -0.266 -0.275 -0.253 -0.253  0.086  0.147
day-clustered t by cell:  UB -2.1 -1.8 -1.0 -1.0 -1.7 4.1 | ZB 1.1 1.1 1.2 1.0 1.4 1.9
                          ZF 0.8 0.8 0.6 0.2 1.6 1.9      | ZN -1.4 -1.7 -1.7 -1.7 0.5 1.2
VERDICT: FAIL - negative in world full (-0.000); primary interval not above 0; cells clearly worse: [('UB', 1.0)]
```

| cut against B0, %, primary world, FIFO | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 30.2 | 24.6 | 19.9 | 13.7 | 5.1 | -5.8 |
| final rule | 30.0 | 24.5 | 20.1 | 13.4 | 5.5 | -3.9 |
| saving vs B1, mbp | -0.02 | -0.01 | +0.02 | -0.03 | +0.07 | +0.53 |

Tuning days +0.063 [-0.07, +0.23], check days +0.149 [-0.19, +0.50]. The rule fires on 6.0% of
orders (3-6% at 1k, 6-13% at 50k), misses 16% of its attempts, moves 2.6% of the volume from
passive to aggressive; only one fired order in six ends with a different cost.

**Why a markout edge of 0.06-0.09 tick per cross becomes nothing.** (i) B1's alternative is not an
average passive fill: when the far touch goes, B1 joins the new touch, the price the cross paid, and
is usually filled there. (ii) All of the saving is at 25k-50k, where B1 is known to be too passive
and where our own resting size inflates "our side's share", so the rule simply crosses more: with
our size left out of the share (`m` variants) the ZF 50k saving falls from +1.24 to +0.15 mbp and
the 11-day saving from +0.19 to +0.08 [-0.04, +0.19]; with the others' feed delayed a full second
(a placebo: the same rule on stale bursts) it still saves +0.14 [-0.13, +0.41], +0.76 at ZF 50k.
(iii) On the check days the markout edge itself is half the tuning value.

**Lone-quote fills.** The rule gets no lone-quote fill that B1 does not get; it replaces passive
fills by aggressive ones. Its saving mirrors how much B1's lone-quote fills are doubted: 0.00 with
full credit, +0.09 calibrated, +0.31 with none (ZT -0.30 / +0.30 / +1.95). A saving that needs the
pessimistic world is not a result about information.

## 5. Every variant replayed (saving against B1 in mbp, primary world; B1 costs 13-19 mbp)

Screens: ZN + ZF, sizes 1k/10k/50k; "fired" = share of orders the switch acted on. All 47 screened
configurations with intervals, halves and firing rates: `cross_market_variants.csv`.

| family (switch) | variants | scope | saving, mbp | fired | reading |
|---|---|---|---|---|---|
| A veto: no inside order while the others moved in our favour >= g over W | W 1/2/5/10 ms x g 0.02/0.03/0.05 (12) | 6 early days | -0.001 to +0.095 (ZN exactly 0; ZF from one day) | 0.05-0.73% | inert |
| A, `xv_w2_g03` | 1 | 17 days, 4 FIFO, six sizes | +0.017 [-0.000, +0.050]; ZT -0.026 | 0.19% | inert |
| B hold: delay the re-join 5/50 ms after a move the others did not confirm | W 2/5 ms x hold 5/50 ms, g 0.03 (4) | 6 early days | 0.000, 0.000, -0.001, -0.001 | 0.08-0.12% | inert |
| C cross on the others' weighted-mid move >= g, no own-book condition | W 2/5 x g 0.1/0.2/0.3 (6) | 6 early days | -37.1, -3.3, -0.2 (2 ms); -54.1, -13.3, -2.3 (5 ms) | 1.5-65% | loses |
| C with our share >= 0.8 | W 2/5 x g 0.1/0.2 (4) | 6 early days | -0.33, +0.10 (2 ms); -0.54, +0.22 (5 ms); t <= 1.8 | 0.8-23% | nil |
| D cross on the others' burst >= b with our share >= i | `w2_b10_i80` +0.41, `w2_b10_i90` +0.19, `w2_b10_i95` +0.08, `w2_b30_i70` -0.17, `w2_b30_i80` +0.13, `w2_b30_i90` +0.14, `w5_b10_i90` +0.30 (7) | 11 tuning days | t between -0.5 and 2.0 | 1.5-13% | weak |
| D final `xb_w2_b10_i90`, four worlds | 1 | 17 days, 4 FIFO (+ZT), six sizes | +0.093 [-0.055, +0.261] | 6.0% | FAIL |
| D `xb_w2_b30_i90` | 1 | same, primary world | +0.081 [+0.001, +0.172]; tuning +0.040, check +0.157; ZT +0.15 | 1.5% | 0.6% of cost |
| D `xb_w5_b10_i90` | 1 | same, primary world | +0.183 [-0.021, +0.402]; ZT +0.25 | 9.2% | not above 0 |
| D, our own size left out of the share (`m`) | `w2_b10_m80` +0.11, `w2_b10_m90` +0.08 [-0.04, +0.19], `w2_b30_m90` +0.09 [-0.01, +0.21], `w5_b10_m90` +0.07 (4) | 11 tuning days | t <= 1.5 | 1.1-10% | nil |
| D placebo: the others' feed delayed 1 s | `w2_b10_i80` -0.07, `w2_b10_i90` +0.14 [-0.13, +0.41], `w2_b10_m90` +0.05, `w2_b30_i90` -0.05, `w2_b30_m90` -0.07 (5) | 11 tuning days | t <= 1.0 | 0.3-7.5% | b10 as good stale as live |
| D, the others' feed delayed 1 ms | `w2_b10_i80` +0.27, `w2_b10_i90` +0.12 [-0.04, +0.24], `w2_b10_m90` -0.04, `w2_b30_i90` +0.07, `w2_b30_m90` +0.03 (5) | 11 tuning days | t <= 1.6 | 1.4-14% | nil |

`xb_w2_b30_i90` is the only variant whose interval excludes zero, by 0.001 mbp, after looking at
three burst variants on all days: it is not a finding (0.6% of B1's cost, 0.25% of orders changed).

## 6. What would falsify this

- A rule of family D with an interval above zero on the test days in BOTH the full-credit and the
  no-credit world at sizes <= 10k; or the row "burst, share >= 0.9" above +0.10 tick at >= 100
  events a day on new days; or a faster line (the edge is gone at 3 ms, should grow at 0.5 ms).
- The small positive at 50k would be information if it survived leaving our own size out of the
  share and vanished on a stale feed. It does neither (section 4, ii).

## 7. Limits and simulator notes

- 17 days, one regime, 08:00-15:00; equal weights over the others; a coarse threshold grid.
- A fill-and-kill takes the historical liquidity at t + 1 ms. After a public trigger that touch is
  contested (it survives 1 ms in 70-77% of cases, 3 ms in 37-44%) and our order would change who
  wins: the replay flatters triggered crosses, and with no impact the 50k cells most.
- "Our side's share" in the replay includes our own displayed size (`include_own`, B0's convention),
  so any share-gated rule fires more for large orders: read such rules by size.
- No simulator defect found. References identical; each new mechanism has a unit test (causality of
  both feeds, each switch, decisions between own events, other policies untouched).

Reproduce: `scripts/build_xfeed.py`; `scripts/xmkt_measure.py --days ...`; `scripts/replay_b0.py
--set x_final`, `scripts/beat_b1.py xfinal xb_w2_b10_i90`; `scripts/xmkt_screen.py <folder>` for the
sets `x_{veto,hold,cross,burst,burst_m}_scr` and `x_burst_lag` (with `USTEXEC_XFEED_LAG_MS`).
