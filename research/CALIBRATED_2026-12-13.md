# A calibrated lone-quote fill rule, and B0 against B1 under it (2026-12-13)

The owner cannot share desk fills, so the answer has to come from the replay. The replay could not
rank B0 and B1 from 10k DV01 up because the sign depended on one assumption: what happens to our
order when it rests alone at a price after history's level cleared and an opposite order arrives
there (`research/VERIFY_2026-12-13.md`). Until now that was all (full credit) or nothing. This note
replaces the assumption with a rule measured on real orders in the same public order-by-order data.

## 1. Measurement (no simulator)

`scripts/depletion_curve.py`, 17 development days, New York 08:00-15:00, one-tick spreads, every
fifth top-of-book change, both sides. For each state: the near side's share of the top of book,
I = near / (near + far), and whether the near level then cleared before the far level with its last
lots executed (not cancelled). Output: `research/verify/depletion_curve.csv`.

P(near level is executed through first), by the near side's share:

| share I | ZT | ZF | ZN | ZB | UB |
|---|---:|---:|---:|---:|---:|
| 0-5% | 0.86 | 0.89 | 0.93 | 0.90 | 0.89 |
| 10-15% | 0.74 | 0.82 | 0.88 | 0.87 | 0.85 |
| 20-25% | 0.65 | 0.76 | 0.83 | 0.81 | 0.80 |
| 30-35% | 0.58 | 0.67 | 0.73 | 0.72 | 0.71 |
| 45-50% | 0.51 | 0.52 | 0.53 | 0.53 | 0.53 |
| 60-65% | 0.44 | 0.37 | 0.32 | 0.34 | 0.33 |
| 75-80% | 0.34 | 0.23 | 0.16 | 0.17 | 0.18 |
| 95-100% | 0.10 | 0.09 | 0.05 | 0.05 | 0.06 |

When a level clears, its last lots are almost always traded (cleared-and-executed is within 0.01 of
cleared, except at the smallest shares). ZT is flatter, as expected for a deep, partly pro-rata book.

## 2. The rule in the replay

`Policy.lone_kappa` (20 bins of I, per contract). When our order is alone at its price and an
opposite order arrives there, the replay draws once per rest (same price, same join): with
probability kappa(I), I = our shown size / (our shown size + far-touch size), the level "breaks"
and lone-quote fills are credited as before; otherwise it "holds" and none are credited while the
order rests there. The draw is a hash of the order and its rest, so twin rules in the same state
get the same draw. Fills from prints at our price and from trade-throughs are unchanged.

Reading: a small order in a normal book is filled about as often as under full credit (0.86-0.93);
an order as large as the far touch is filled about half the time; an order that dominates the top
of book almost never. This is the size effect the earlier all-or-nothing rules could not express.

## 3. Development days, calibrated world

Percentage cut of cost against B0 (both under the calibrated rule; cost against the arrival
weighted mid; 17 days, 2,856 orders per contract and size).

B1 (`wide_never`) by contract:

| | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| ZN | 41.5 | 35.1 | 27.8 | 21.7 | 10.1 | 0.8 |
| ZF | 23.5 | 14.3 | 10.7 | 4.3 | -4.4 | -11.9 |
| ZB | 36.6 | 33.2 | 29.5 | 22.6 | 11.9 | -1.3 |
| UB | 24.9 | 22.2 | 18.1 | 14.0 | 12.0 | -2.9 |
| ZT (60% pro rata) | 64.1 | 55.5 | 43.4 | 27.7 | 6.5 | -9.2 |

FIFO contracts together (ratio of mean costs), B1 and the simple variants:

| rule | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| B1 (`wide_never`) | 30.2 | 24.6 | 19.9 | 13.7 | 5.1 | -5.8 |
| never cross, no improve | 24.2 | 19.8 | 15.5 | 10.5 | 4.1 | -6.2 |
| B1, then B0 after 60 s | 27.9 | 22.2 | 17.4 | 11.5 | 2.8 | -6.4 |
| B0 threshold + 0.05, improve when wide | 18.1 | 14.3 | 11.6 | 7.3 | 4.3 | -1.9 |
| B0 threshold + 0.05 | 12.5 | 9.4 | 7.3 | 3.9 | 3.3 | -2.1 |
| B0 + improve when wide | 5.0 | 3.9 | 3.3 | 2.5 | 1.5 | 0.2 |

For comparison, B1 under full credit on the same days: 30.9 / 26.2 / 21.9 / 18.4 / 15.8 / 11.2.

## 4. Reading

- Up to about 10k DV01 the calibrated rule agrees with full credit: B1 is clearly cheaper than B0
  in every contract. This is no longer sensitive to the lone-quote assumption.
- At 25k the edge is small (5%; ZF negative). At 50k B1 is worse than B0 (-6%), and no simple
  variant beats B0 there: neither rule is built for size.
- So the open question is now specific: a size-aware rule for 25k-50k. Five studies started today
  against a common scorecard (`scripts/beat_b1.py`): cross-market signals, large orders,
  order-level signals, cost anatomy and endgame, ZT's matching rule.

## 5. Limits

- The curve is unconditional. In the replay we know history's level did clear, which is evidence
  of pressure, so the true chance is probably higher than kappa: the rule leans against patience.
- I is the only state variable. At equal share, levels with few lots clear less often than levels
  with many (ZN, share 10-15%: 0.57 for five lots or fewer, 0.88 above 80), so the table averages
  over book depth.
- The rule changes how often lone quotes fill, not the price path after our order holds a level;
  market impact beyond that is still not modelled.
- ZT's 60/40 allocation is still unverified against CME documents (one of the five studies).
