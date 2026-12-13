# Large orders: follow the market when the order is left alone above it

Study 2 of the beat-B1 round, 2026-12-13. Development days only (17 days, 2026-10-29 to 11-20);
screens used 6 early days and the last 6 days were not read until the rule was frozen. Code:
`Policy.follow_ms`, `follow_alone` (`src/ustexec/sim.py`), set `large_final` (`scripts/replay_b0.py`),
five unit tests. The references are reproduced exactly.

**Verdict: PASS** for the final rule (`follow_t`): primary saving against B1 **+4.16 mbp, 95% interval
[+3.73, +4.59]**, positive in every fill-rule world and in all 24 cells of the primary world. The size
of the gain depends on the fill rule (+0.5 mbp under full credit, +4.2 calibrated); only the sign is
robust. My first choice (`follow`, with an extra share trigger) **FAILS** the tail criterion in one cell.

## 1. Mechanism
B1 never crosses on purpose, but a large order ends up paying the offer by accident. When the queue
at its price b is used up, the rest of the bid side stands one tick lower and offers appear at b.
Neither B0 nor B1 ever moves down, so the order stays alone at b and is filled only by sellers who
post at b (lone-quote fills: bought at what is now the offer, just after a down tick) and by trades
that print below b (a stale price). B1, ZN, 3 early days, 50k; markout = mid 10 s after the fill
minus the fill price:
- queue fills at the real touch: about 0; B0's crossing fills: -0.21 tick;
- lone-quote fills: -0.10 tick, worse as their share J = lots / (lots + queue one tick below) grows
  (-0.04 for J < 0.02, -0.17 for J 0.2-0.3); 96% of these lots arrive within 200 ms of the order
  being left alone; those after 0.5 s have markouts of -0.4 to -0.8 tick;
- stale fills: -0.9 tick. On 17 days at 50k (calibrated) they are 2.4% of B1's lots in ZN, 5.5% ZB,
  6.2% UB, 13.9% ZF; the rule cuts them to 0.2-0.9%.

A small order is rarely alone for long; a large one is, and the longer it stands the worse its fills.

## 2. What the calibrated curve implies (done before any search)
kappa(I) = probability that a quote alone at its price is taken, I = own size / (own + opposite
touch Q). Expected lone fill of d lots = d x kappa(d/(d+Q)) (`research/verify/depletion_curve.csv`):

| d/Q | 0.1 | 0.25 | 0.5 | 1 | 2 | 4 |
|---|---|---|---|---|---|---|
| kappa, ZN | 0.90 | 0.83 | 0.73 | 0.46 | 0.26 | 0.13 |
| expected fill / Q, ZN | 0.09 | 0.21 | 0.37 | 0.46 | 0.52 | 0.53 |
| same, ZF / ZB / UB | .09/.09/.09 | .19/.20/.20 | .33/.36/.36 | .47/.46/.46 | .64/.54/.53 | .79/.55/.60 |

1. It rises with d everywhere: there is no best displayed size. Showing less can gain only through
   repeated draws (small clips, cancel and re-join), which is gaming the fill model. I therefore
   replayed no display cap, iceberg or hold-back.
2. It flattens near half a touch queue (later in ZF): a whole extra queue of lots from d = Q to 2Q
   adds only 0.06-0.17 Q. So the curve says where the remainder should wait, not how much to show:
   in the real queue one tick lower.

## 3. The final rule (buy order; mirror for a sell)
1. Everything in B1 stays: rest the whole order, fully shown, at the best bid; never cross on
   imbalance; rest one tick inside a spread of 2 ticks or more; re-join at the back when the best
   bid moves up; the same stop (sweep) and 30-minute horizon.
2. After every book update compare my price with the best bid of all *other* orders. If mine is
   higher I am **alone**. Start a clock then; reset it when another bid joins or betters my price.
3. After **200 ms** alone without a break, modify the remainder down to the best other bid (back of
   that queue). Fills that arrive before the exchange confirms are kept.
4. After such a step do not step back inside the spread until the best other bid or the best offer
   changes. Then continue from 1.

One parameter, the same for every contract and size; limit and cancel/modify only; no hidden size, so
the absorb stress equals the base worlds (it acts on hidden lots only). It is continuous in size
because small orders almost never stay in the trigger state: at 1k the cost is within 0.4 mbp of
B1's (calibrated; 0.03 full credit). At 50k it steps down 0.3 (ZN) to 2.2 (ZF) times per order.

## 4. Scorecard, 17 development days: `beat_b1.py final follow_t --extra XR0_ XRK_`
```
reference check K_wide_never: max |diff| = 0.000000 mbp on 85680 orders   (wide_never: the same)
[XR0_] extra stress: saving vs B1 +16.271 mbp      [XRK_] extra stress: saving vs B1 +4.054 mbp
[K_] calibrated (primary), 17 days, 85680 paired orders: saving vs B1 +4.157   ZT +12.499
  FIFO mean cost (mbp): B0 14.50  B1 13.21  candidate 9.05  | cut vs B0: B1 8.9%  candidate 37.6%
[full] full lone-quote credit (optimistic): saving vs B1 +0.498   ZT +3.739
  FIFO mean cost (mbp): B0 12.42  B1 10.11  candidate 9.61  | cut vs B0: B1 18.6%  candidate 22.7%
[STRESS_noxadd_] no lone-quote credit (pessimistic): saving vs B1 +18.163   ZT +36.329
  FIFO mean cost (mbp): B0 20.93  B1 22.66  candidate 4.50  | cut vs B0: B1 -8.3%  candidate 78.5%
[STRESS_noadv_] cancels ahead of us do not move us up: saving vs B1 +0.538   ZT +3.810
  FIFO mean cost (mbp): B0 14.71  B1 12.92  candidate 12.38  | cut vs B0: B1 12.2%  candidate 15.8%
PRIMARY saving vs B1: +4.157 mbp  95% CI [+3.733, +4.587]   earlier days +4.702, later days +3.672
saving by cell (mbp), 1k 2.5k 5k 10k 25k 50k, and day-clustered t:
  UB  0.394 0.724 1.301 1.633  4.027 12.250   t 2.3 4.2 4.6 5.1  7.4  8.3
  ZB  0.332 0.244 0.384 0.982  3.827 11.148   t 2.4 1.4 2.8 3.2  5.1 12.6
  ZF  0.792 0.940 1.688 3.871 13.574 32.186   t 2.4 4.5 5.1 7.4 14.1 17.8
  ZN  0.122 0.227 0.463 0.825  1.943  5.886   t 0.4 2.0 1.9 3.2  4.5  9.4
VERDICT: PASS
```

(Reflowed to save lines; numbers unchanged.) My own split: first 11 days +4.58 mbp calibrated and
+0.59 full credit; last 6 days +3.38 and +0.33 (day t 2.8). ZT is not in the primary statistic.

## 5. By size, four FIFO contracts, 17 days
Each cell: B0 cost in mbp / B1's cut against B0 in % / **the rule's cut against B0 in %**.

| World | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---|---|---|---|---|---|
| Calibrated (primary) | 8.2 / 30.2 / **35.2** | 9.1 / 24.6 / **30.5** | 10.3 / 19.9 / **29.2** | 12.3 / 13.7 / **28.6** | 18.8 / 5.1 / **36.2** | 28.3 / -5.8 / **48.4** |
| Full credit | 8.1 / 30.9 / **31.2** | 8.9 / 26.2 / **27.0** | 9.9 / 21.9 / **23.3** | 11.5 / 18.4 / **20.3** | 15.8 / 15.8 / **19.0** | 20.4 / 11.2 / **21.2** |
| No advance | 10.6 / 17.2 / **17.5** | 11.2 / 15.1 / **15.8** | 12.2 / 13.3 / **14.5** | 13.8 / 12.2 / **13.5** | 18.0 / 11.4 / **14.3** | 22.6 / 8.4 / **18.4** |
| XRK (my copy of RK_) | 8.2 / 30.2 / **34.0** | 9.0 / 25.4 / **32.6** | 10.4 / 19.4 / **30.7** | 12.2 / 14.3 / **27.4** | 18.4 / 5.8 / **35.8** | 28.0 / -5.9 / **47.9** |
| No credit (artefact, section 7) | 9.2 / 25.2 / **60.5** | 10.9 / 15.8 / **66.5** | 13.4 / 5.3 / **69.2** | 17.8 / -3.8 / **75.8** | 29.8 / -13.7 / **82.1** | 44.5 / -23.3 / **86.7** |
| XR0 (my copy of R0_; artefact) | 9.1 / 26.3 / **55.1** | 10.6 / 17.5 / **58.0** | 12.9 / 8.1 / **62.4** | 16.9 / -1.9 / **70.8** | 28.4 / -12.2 / **78.7** | 42.6 / -22.0 / **84.9** |

From 10k to 50k the rule beats both B0 and B1 in every world. The honest range at 50k is a cut of
18-21% (no advance, full credit) to 48% (calibrated) against B0, where B1 has 8-11% and -6%.

## 6. Every variant replayed
Screen: 6 early days, ZN ZF ZB UB, 1/10/25/50k. Saving against B1 in mbp.

| Variant | What | K | Full | No credit | No adv. | XR0 | XRK | Result |
|---|---|---|---|---|---|---|---|---|
| f0 | leave at once when offers appear at my price | 8.50 | 2.91 | 27.4 | 3.41 | 24.6 | 8.18 | below B1 at 1k-10k (full): rejected |
| f50 | leave after 50 ms | 6.92 | 1.33 | 27.8 | 1.33 | 25.0 | 6.73 | works |
| f200 | after 200 ms | 6.77 | 0.81 | 27.7 | 0.81 | 24.9 | 6.27 | works |
| f1000 | after 1 s | 6.15 | 0.43 | 27.3 | 0.48 | 24.6 | 5.86 | works, smaller |
| f5000 | after 5 s | 5.49 | 0.08 | 23.3 | 0.09 | - | - | nothing left under full credit |
| a50 | alone test of section 3, 50 ms | 7.04 | 1.40 | 27.9 | 1.39 | 25.1 | 6.80 | works |
| a200 | alone test, 200 ms (= `follow_t`) | 6.91 | 0.87 | 27.7 | 0.87 | 25.0 | 6.38 | chosen |
| f200s05 | 200 ms, or at once when lone fills reach 5% of (fills + queue below) | 8.37 | 2.75 | 27.7 | 3.04 | 25.0 | 7.93 | below B1 at ZN 10k (full) |
| f200s10 | same, 10% | 7.94 | 2.23 | 27.7 | 2.36 | 25.0 | 7.45 | carried forward |
| f200s20 | same, 20% | 7.13 | 1.35 | 27.7 | 1.40 | 25.0 | 6.75 | works |
| B0_f200 | B0 (crosses on imbalance) + 200 ms | 1.49 | -3.60 | 17.5 | -2.82 | 15.6 | 1.39 | fails |
| `follow`, 17 days | a200 + 10% share trigger | 4.83 | 1.33 | 18.2 | 1.51 | 16.3 | 4.76 | **scorecard FAIL**: p95 of ZB 25k +8.1% |
| `follow_t`, 17 days | a200 | 4.16 | 0.50 | 18.2 | 0.54 | 16.3 | 4.05 | **scorecard PASS** |

Both 17-day rules were frozen before that run. 200 ms rather than 50 ms: it keeps 96% of B1's
lone-quote lots (ZN) and needs no speed; at 5 ms latency the saving is unchanged (ZN +2.94 against
+2.69 at 1 ms, ZF +19.4 against +18.7; calibrated, 6 days, 10k and 50k). Not replayed: display caps
and hold-back (section 2), ladders, a time budget, crossing the excess (nearest test: B0_f200).

## 7. What should survive the lead's re-scoring, and what should not
- **RK_: about the calibrated number (+4 mbp).** The rule always shows the whole remainder and its
  re-joins are at a new price, so one draw per parent and price on the remaining size leaves the
  mechanism untouched. My approximation XRK gives +4.05 against +4.16.
- **Full credit (+0.5 mbp) and no advance (+0.5): small and positive**, almost all at 25-50k. This is
  the demanding world for the rule and my lower bound for the true gain.
- **R0_ will show a very large saving (XR0: +16 mbp). Do not count it.** With no credit the order is
  never hit while it stands alone, so it walks down for free: the rule costs 4.5 mbp there against
  9.6 under full credit, and no rule can truly be cheaper with fewer fills. No credit is a lower
  bound for a rule that stays and an upper bound for one that moves.
- Nothing relies on small display, re-draws or crossing (the ledger defect cannot matter: the rule
  sweeps only at the stop, under 0.5% of orders). The share trigger is withdrawn.

## 8. What would falsify it
1. On main: a saving at or below 0 in RK_ or under full credit, or 25k-50k cuts against B0 not above
   B1's. On test days (never read here): a primary interval that includes 0.
2. Desk fills received after standing alone at the best price for more than 200 ms that are not
   adverse (replay: -0.4 to -0.9 tick at 10 s). If they are near 0 the rule has no edge.
3. Completion much slower than in the replay (below), or more stops: a sign of market impact.

## 9. Limits and simulator notes
- No market impact: history runs on whether or not the order rests. The gain differs eightfold
  between full credit and calibrated; it measures how often the fill model leaves a large order alone.
- Upper tail. The scorecard checks it in the calibrated world only (worst cell +1.8%). Under full
  credit the 95th percentile cost at 50k is worse than B1's in ZB (+20%) and ZN (+14%), and under no
  advance in ZB 25k (+30%) and ZN 50k (+22%): the order sometimes gives up first place and must come
  back. Mean completion time at 50k is unchanged (calibrated) or 5-50% longer (full credit; ZF 51 s
  against 34 s). Stop rates stay within 0.11 pp of B1's in every world.
- 17 days, one period. 200 ms came from a grid of five on 6 days: 50 ms to 1 s keep 89-100% of the
  calibrated saving; under full credit 1 s keeps half of it and 50 ms gives 1.6 times as much.
- **Simulator 1.** A resting order above the re-formed market is a locked book: with no credit, or a
  calibrated "hold", real offers sit at our bid price and nothing trades. This state is most of why
  B1 loses to B0 at 50k, and it inflates B0 too (6-day screen: B0 + follow costs 28% less than B0
  at 50k calibrated, 56% less with no credit, 3% under full credit).
- **Simulator 2.** So no credit (and R0_) is not conservative for a rule that moves its order (7).
- **Simulator 3.** A calibrated "hold" is permanent for a price and join, while a re-join draws
  again. XRK shows my result does not come from that; other candidates' results may.
