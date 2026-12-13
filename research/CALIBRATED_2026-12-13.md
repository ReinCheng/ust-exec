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

## 4. Reading (corrected the same day, see section 6)

- The first version of this note said the result up to 10k DV01 was "no longer sensitive to the
  lone-quote assumption". That was too strong: it compared the calibrated rule with full credit
  only. With no credit for passive adds (section 6) B1 leads clearly only up to 5k.
- At 25k the calibrated edge is small; at 50k B1 is worse than B0 under the calibrated rule and
  no simple variant beats B0 there: neither rule is built for size.

## 5. Limits

- I is the only state variable. At equal share, levels with few lots clear less often than levels
  with many (ZN, share 10-15%: 0.57 for five lots or fewer, 0.88 above 80), and single-order levels
  with a large share are rare in the data (ZN: 26 observations at 50-55%), so the curve is an
  extrapolation for an order that dominates the top of book.
- The rule changes how often lone quotes fill, not the price path after our order holds a level;
  market impact beyond that is still not modelled.
- ZT's 60/40 allocation is still unverified against CME documents.

## 6. Independent review and the revised worlds

A hostile review by Codex (GPT-6.3 Astra, high effort; `runs/calib_review/codex_astra.md`, not
committed) found the first rule unfit to rank the two rules for large orders. The points acted on:

1. **Aggressor residuals are not uncertain.** When the order that arrives at our price is the
   unfilled remainder of an aggressor that traded in the same exchange event (the feed's trade
   record carries the aggressor's order id), it was sent as marketable down to our price; under
   unchanged instructions it trades with us. The first rule rejected these at random.
   `Policy.resid_sure` now credits them in full.
2. **The draw could be gamed** by showing little size or by cancelling and re-joining. With
   `resid_sure` the draw is made once per parent and price, with
   I = remaining parent size / (remaining + nearest far size beyond our price).
3. **Double use of liquidity.** A crossing offer that filled us stayed available for a later sweep
   by the same parent. It is now debited in the per-order ledger (`Sim._take_order`).
4. **ZT, small prints.** The FIFO part of a print was rounded up to the whole print for one-lot
   prints while the pro-rata part accumulated on top; it is now carried in fractions and the credit
   is capped at the print. ZT costs rise by 0.3 (B0) and 0.7 (B1) thousandths of a bp.

Not acted on, and stated as limits: the curve remains an observational proxy (the reviewer's
"wrong counterfactual"), fitted on the same 17 days it is used on; clearing events are labelled
executed when any fill occurs in the event; samples are weighted by book activity.

Worlds from now on (`replay_b0.WORLDS`; references in `runs/base2`):

| world | lone-quote fills credited | role |
|---|---|---|
| R0 | aggressor residuals only | lower bound for resting |
| RK | residuals, plus passive adds by the curve (one draw per parent and price) | central |
| full | everything | upper bound for resting |

B1 against B0, percentage cut, development days, FIFO contracts (ratio of mean costs):

| world | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| R0 (lower bound) | 26.3 | 17.5 | 8.2 | -1.9 | -12.0 | -21.9 |
| RK (central) | 30.6 | 25.6 | 20.1 | 13.9 | 7.3 | -4.5 |
| full (upper bound) | 30.9 | 26.2 | 21.9 | 18.4 | 15.8 | 11.2 |

ZT (60% pro rata, corrected small prints): R0 50.4 / 31.9 / 14.7 / -4.9 / -21.3 / -32.4;
RK 60.9 / 52.5 / 41.1 / 24.0 / 6.6 / -2.3; full 63.2 / 55.1 / 48.3 / 39.3 / 25.4 / 20.6.

By contract, R0: ZN 39.8 / 29.3 / 17.6 / 5.3 / -7.6 / -16.7; ZF 19.0 / 5.7 / -3.4 / -9.5 / -18.8 /
-27.3; ZB 32.0 / 26.9 / 17.7 / 3.7 / -8.4 / -19.4; UB 21.1 / 16.0 / 9.4 / 0.1 / -7.3 / -19.4.

What this settles and what it does not:

- **Up to 5k DV01 B1 beats B0 in every world** (ZF: up to 2.5k). This does not depend on how
  passive adds are treated.
- **Aggressor residuals are a small part of lone-quote fills**: 6% of B1's filled lots at 1k and 3%
  at 50k, against 20% and 70% from passive adds (full credit). So the directly observable part does
  not narrow the bracket much; the lower bound is close to the old no-credit world.
- **From 10k up the sign depends on passive adds**: sellers who, in history, posted an offer at our
  price after the level had cleared. Whether they would have hit our bid had it still been there is
  a behavioural response that order-book history cannot show, least of all for an order that would
  dominate the top of book. The central estimate says B1 up to 25k and B0 at 50k.

## 7. Later the same day: the follow step and real lone orders

`research/FOLLOW_2026-12-13.md`: the lower bound (R0) equals an adverse-only fill world for a rule
that stays; real orders alone at the best price are resolved within a millisecond; and a step that
re-joins the real touch after 200 ms alone passed a pre-registered test on both B0 and B1. On the
test days B1 beats B0 in every world only up to 2.5k (5k is break-even in the lower bound).
