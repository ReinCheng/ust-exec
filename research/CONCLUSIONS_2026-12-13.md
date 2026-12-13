# Conclusions and backtest assumptions, as sent for independent verification (2026-12-13)

Claude wrote this file so that someone who has seen none of the work can check it. Part A is what
the project currently claims. Part B is every assumption the replay makes. Part C is where the
author thinks the claims are weakest. The verification itself is in
`research/VERIFY_CODEX_2026-12-13.md`.

Words used throughout:

- **B0**: the desk's rule. Rest the whole remainder at the best price on our side. When our side's
  share of the top of book reaches a threshold (the book leans against the order), cancel and cross
  with a fill-and-kill order at the far price; after a miss, join again. If the weighted mid moves a
  set number of ticks against the order from its entry, sweep the rest at market. The threshold and
  the stop are the desk's and are not in this repository.
- **B1**: B0 without the imbalance cross. It never crosses on imbalance; when the spread is two
  ticks or more it rests one tick inside it; same stop.
- **Follow step**: after 200 ms at a price better than every other order on its side, move the
  remainder to the best price of the other orders. It can be added to B0 or B1.
- **Cost**: signed difference between the average fill price and the weighted mid at arrival,
  (bid x ask size + ask x bid size) / (bid size + ask size). **Cut**: 1 - mean cost of the rule /
  mean cost of B0, on the same orders.
- **Order size** is in thousand USD of DV01 (1k is 16 ZN lots, 50k is 812).

## A. Conclusions

Figures are for the four FIFO contracts (ZN, ZF, ZB, UB) together unless ZT is named. "Dev" is
the 17 development days, "test" the 13 test days. The fill worlds are defined in B11.

**Cut of B1 against B0, %, by order size:**

| Sample | World | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---|---:|---:|---:|---:|---:|---:|
| Dev | Full credit | 30.9 | 26.3 | 21.9 | 18.5 | 15.8 | 11.2 |
| Dev | No advance | 17.2 | 15.1 | 13.3 | 12.2 | 11.4 | 8.4 |
| Dev | Central (RK) | 30.6 | 25.6 | 20.1 | 13.9 | 7.3 | -4.5 |
| Dev | Residuals only (R0) | 26.3 | 17.5 | 8.2 | -1.9 | -12.0 | -21.9 |
| Dev | Adverse-only (ADV) | 26.3 | 17.5 | 8.3 | -1.5 | -12.1 | -21.0 |
| Test | Full credit | 32.0 | 26.4 | 19.8 | 17.5 | 13.9 | 12.2 |
| Test | No advance | 15.3 | 13.4 | 10.7 | 11.0 | 9.9 | 9.9 |
| Test | Central (RK) | 29.4 | 23.1 | 17.1 | 12.4 | 4.3 | -4.9 |
| Test | Residuals only (R0) | 23.1 | 11.6 | 0.6 | -6.7 | -15.3 | -24.9 |
| Test | Adverse-only (ADV) | 23.1 | 11.6 | 0.6 | -6.7 | -15.0 | -24.0 |

- **C1. Imbalance predicts the next tick, but crossing on it does not pay for a patient order.**
  The top-of-book imbalance predicts the direction of the next mid change (AUC about 0.87). A cross
  costs a full tick against resting, and after a one-tick move the next move is a reversal 89-93%
  of the time (levels that last at least 1 ms) and 80-86% (at least 100 ms). Break-even for the
  cross is a probability of about 0.9 that the price leaves and does not come back; no signal we
  tested exceeds about 0.5.
- **C2. Up to 2.5k DV01, B1 is cheaper than B0 in every fill world, on both samples.** The cut is
  12-32%. In ticks the saving is about 0.011 at 1k under uniform arrivals.
- **C3. At 5k the result is between break-even and 20%.** The lower-bound world gives 8% on dev
  days and 1% on test days.
- **C4. From 10k up the replay cannot rank B0 and B1.** The sign turns on one assumption: whether
  an order of ours that is alone at a price is filled by a passive order that history shows
  arriving at that price (B11). B1 gets 20% of its fills this way at 1k and 70% at 50k.
- **C5. The follow step passed its pre-registered test, with a caveat.** On test days B0 + follow
  was not worse than B0 in any of five worlds, and B1 + follow beat B1 in the full, no-advance and
  central worlds. In the adverse-only world B1 + follow is worse than B1 at 1k-10k. Real orders are
  almost never alone at the best price for 200 ms (0.0-0.3% of cases), so live the step would
  seldom act; in the replay it mostly removes a state that real markets do not produce.
- **C6. What we recommend.** Up to 2.5k: B1. At 5k: B1 is at worst break-even. From 10k: keep the
  running rule and add the follow step; B0 + follow is the choice that is never worse than today's
  rule in any world, B1 + follow is the best central estimate and is not confirmed.
- **C7. The result needs a patient, uninformed order.** If the order's side agrees with the next
  minute's move about 75-80% of the time, B1's edge is gone. When orders arrive with the book
  leaning against them, as the desk says its orders do, both rules cost about twice as much; B1's
  saving in ticks is no smaller (0.016 at 1k), its cut is 23 / 20 / 17 / 15 / 13 / 10% under full
  credit and 20 / 12 / 4 / -6 / -19 / -33% with no credit for passive adds.
- **C8. Nothing we tried beats B1 at small sizes.** Four studies (finishing early, a ZT-specific
  rule, 43 order-level features, signals from the other contracts) returned negatives with evidence.
  A stricter threshold for B0 lies between B0 and B1.
- **C9. ZT (partly pro rata) shows the same pattern with larger numbers.** Test days, B1 against
  B0: 51 / 42 / 35 / 26 / 16 / 16% under full credit, 47 / 36 / 30 / 15 / -3 / -9% in the central
  world, 34 / 17 / 4 / -13 / -33 / -39% in the adverse-only world.

Sources: `VERIFY_2026-12-13.md` (C1, C4, C7), `CALIBRATED_2026-12-13.md` (C3, C4),
`FOLLOW_2026-12-13.md` and `PREREG_FOLLOW_2026-12-13.md` (C2, C3, C5, C6, C8, C9),
`TEST_RESULT_2026-12-12.md` (first test read).

## B. Assumptions of the replay

### Data and sample

- **B1. Data.** CME Globex order-by-order data (Databento MBO) for the most active contract of ZT,
  ZF, ZN, ZB and UB. 30 sessions: 17 development days (2026-10-29 to 11-20) and 13 test days
  (2026-11-23 to 12-11). One regime, seven weeks.
- **B2. Session.** Orders arrive between 08:00 and 14:56 New York. Nothing is tested overnight,
  around the open of the cash market before 08:00, or on roll days as such.
- **B3. Test days were read three times**: the first B1 read, a re-run after two simulator fixes,
  and the follow step. Each read was pre-registered, but the days are no longer unseen.

### Parent orders

- **B4. Arrivals are uniform in time.** One arrival every 5 minutes plus a random offset of up to
  300 s; at each arrival a buy and a sell of each size. 17,136 orders per contract and rule on dev
  days. Every order is an independent experiment: orders never meet each other.
- **B5. Orders carry no information and no urgency.** Side is unrelated to what the market does
  next. The only deadline is 30 minutes, after which the rest is swept; it is almost never reached.
- **B6. The whole remainder is shown.** No slicing or hidden size. At 50k DV01 the order is of the
  same order of size as the top of book.
- **B7. No fees.** Exchange and clearing fees are taken as equal per lot however the lot trades.

### The rules

- **B8. B0 is the desk's rule as the owner described it**, with the desk's two parameters. It has
  not been checked against the desk's own fills: the owner cannot share them.
- **B9. Our own resting size counts in our side's share** when B0 measures the imbalance.

### The simulator

- **B10. Timing.** A rule decides on the book at the end of each exchange event, using the feed's
  receive time. Its action reaches the book 1 ms later (0.5 and 2 ms give about the same B1 result).
  An action that falls due inside a multi-record exchange event is applied after that event: on one
  ZN day 8% of B0's crosses, which miss 35% of the time against 13% for the others.
- **B11. Resting orders.** An order joins the back of the real queue at its price. It moves up when
  orders ahead fill or cancel. It is filled by real trades at its price once everything ahead is
  gone, by at most the size of each trade, and by trades at worse prices. The one disputed case is
  the **lone quote**: history's level at our price is gone, we are alone there, and history shows
  an opposite order arriving at that price. The worlds differ only in that case, except the second:
  - *Full credit*: every such arrival fills us.
  - *No advance*: full credit, but cancels ahead of us do not move us up.
  - *Residuals only (R0)*: only the unfilled remainder of an aggressor that traded in the same
    exchange event fills us.
  - *Central (RK)*: residuals, plus passive arrivals with a probability measured on real orders
    (how often a level of our relative size is traded through), drawn once per parent and price.
    The curve was fitted on the same 17 development days.
  - *Adverse-only (ADV)*: a passive arrival fills us only when the real mid's next change is
    against us. This uses the future in the fill model only, never in the rule.
- **B12. Crossing orders** take displayed size at the far price when they arrive and are cancelled
  if it has gone. An order cannot take the same real liquidity twice.
- **B13. No market impact.** History is unchanged by our orders: nobody reacts to our displayed
  size, joins us, steps ahead of us or fades from us.
- **B14. No hidden or implied liquidity.** The feed has no implied orders; reserve size appears only
  as it is displayed.
- **B15. ZT matching** follows CME's K algorithm (40% FIFO, 60% pro rata, with TOP and levelling),
  which reproduces 96% of real ZT matches exactly.

### Statistics

- **B16. Pairing and weights.** Rules are compared on the same orders (day, arrival, side, size).
  A cut is a ratio of mean costs, equal weight across the four FIFO contracts. Intervals resample
  days.
- **B17. The benchmark matters for percentages, not for ticks.** Against the plain mid the same
  tick saving is a smaller percentage, because the base cost is larger.

## C. Where the author thinks this is weakest

1. **The lone-quote counterfactual (B11) and no impact (B13)** decide everything from 10k up, and
   may also matter at 5k.
2. **B0's fidelity (B8).** If the desk's real rule differs from our B0, for example in what it does
   after a miss or in how it sizes the cross, the comparison is against the wrong baseline.
3. **Uninformed arrivals (B4, B5).** The desk's orders arrive with the book against them. We
   re-weighted the replayed orders to that mix; we did not re-simulate.
4. **The tick saving is small**: about 0.01-0.02 tick an order at small sizes. A modelling error of
   that size in either rule's fills would change the answer.
5. **Timing inside an exchange event (B10)** handicaps crossing slightly. Its size has been
   measured on one day only.
6. **Three looks at the test days (B3)** and one seven-week regime (B1).
