# Beat B1 in ZT: the real matching rule, and a rule for a partly pro-rata book (2026-12-13)

Angle: the 2-Year Note future (ZT) only. Development days only; B0's parameters are not shown.

## Part A. Which matching algorithm ZT outrights use

**Documents (public).**
- CME's own security definitions (tag 1142 MatchAlgorithm, in the read-only definition data): ZT
  outrights are `K` (Configurable) on every definition from 2020-01 to 2026-11; Z3N moved from `K` to
  `F` on 2020-07-12; ZF, ZN, ZB, UB are `F`.
- CBOT filing 20-119 (CFTC, 2020-06-09, https://www.cftc.gov/filings/ptc/ptc060920cbotdcm001.pdf):
  Z3N changed "from Type K with 40% First In First Out (FIFO)/60% Pro-Rata to Type F", and
  "all Treasury futures except Short-Term U.S. Treasury Note Futures (2-Year) utilize 100% FIFO".
- CME Globex notice 2008-04-28 (archived copy of
  https://www.cmegroup.com/tools-information/lookups/advisories/electronic-trading/20080428.html):
  K sequence "TOP Order percentage Allocation (with Minimum/Maximum)", LMM, split, "X% FIFO",
  "Pro Rata with Min", "Pro Rata Leveling", "Timestamp Priority (any remainder from Pro Rata)";
  "Only the 2-Year Treasury Note futures have a FIFO allocation at the third step."
- CBOT filing 14-348 (CFTC, 2014-09-18, https://www.cftc.gov/filings/ptc/ptc102314cbotdcm011.pdf):
  for ZT and the other Treasury futures, Top-order maximum set to the maximum order quantity and
  minimum "to one"; "The Top order status is granted to orders that better a market."
- CME client wiki, "CME Globex Matching Algorithm Steps"
  (https://cmegroupclientsite.atlassian.net/wiki/spaces/EPICSANDBOX/pages/457218521): FIFO share
  "rounded up"; pro-rata "Fractional lots received are rounded down"; orders below the PR minimum
  get nothing; Leveling gives "at most one lot" to orders whose pro-rata share was zero, larger
  working quantity first, then time; any remainder goes FIFO.
- SER 8867 (2021) changed the residual step from leveling to FIFO for Treasury **calendar spreads**
  and the 2-Year butterfly only, not for ZT outrights. The product-level parameter sheet (TOP %,
  PR minimum) is not public, and the cmegroup.com pages did not load from here.

**Data check (`scripts/zt_alloc_check.py`).** For 468,958 real ZT matches that only partly
consumed a level with 3+ resting orders (11 development days), we took the MBO queue just before
the match and asked which allocation reproduces every order's real fill exactly:

| Allocation | exact match |
|---|---:|
| K: TOP 100% (lost when bettered), 40% FIFO, pro rata min 2 (or 1), leveling, residual FIFO | **95.4%** |
| same, no TOP | 86.1% |
| same, TOP 50% | 89.7% |
| same, no leveling | 61.3% |
| same, pro rata min 3 | 86.8% |
| same, pro rata on the original (not remaining) sizes | 88.4% |
| 20/80, 0/100, 60/40 splits | 69.0%, 36.5%, 67.3% |
| pure FIFO | 60.5% |
| control: ZF under pure FIFO | 94.1% |

95% is the reconstruction ceiling (ZF, a FIFO contract, reaches 94%). So ZT outrights today use
K = TOP (100%, to the order that bettered the market, until a better price appears), split 40%
FIFO rounded up / 60% pro rata on the remaining sizes, rounded down, minimum 2 lots (1 and 2 are
indistinguishable in the data), leveling of one lot, residual FIFO.

**Differences in the replay's model** (`prorata=0.6` in `Sim.on_fill`):
1. No TOP step: an order that betters the market (B1's improve-when-wide) gets 100% of each match
   under CME; the replay gives it only the FIFO part plus a pro-rata share. And a real TOP order
   ahead of us takes the whole match first; the replay still pays us a pro-rata share.
2. No rounding, minimum or leveling: the replay carries fractions of a lot across prints; CME
   rounds each match down, pays nothing under 2 lots and then levels one lot each to the largest
   zero-allocated orders (which favours a large displayed order).
3. Pro-rata basis is the whole level, not the size left after TOP and FIFO.
4. FIFO part per print (`credit - int(0.6 credit)`): a one-lot print pays us the whole lot as FIFO
   **and** 0.6 x share as pro rata, so we can get more than was printed (lead's review). Fix =
   `--match fix`.
5. A pro-rata fill to us does not reduce what the orders ahead of us get, so the queue ahead
   shrinks too fast. `--match kc` gives the orders ahead only their allocation with us in the queue
   and keeps the rest of their real fill in front of us.

**Option implemented** (`run(..., kalgo=True, k_conserve=True)`, `replay_b0.py --match k|kc|fix`;
default unchanged, references reproduce with max |diff| = 0.000000): each real match (Trade and
its Fills at one level) is re-allocated by `k_alloc` with our order inserted at its queue position
and its displayed size; TOP for our order when it rests at a price better than the real best on its
side, lost when a better price appears; real TOP orders are tracked from the feed. Unit tests in
`tests/test_sim.py` (K steps, TOP, leveling, conservation, the one-lot print).

**How much the B1-versus-B0 comparison in ZT moves** (cut against B0, calibrated world, 6 early days,
sizes 1k / 10k / 50k):

| model | 1k | 10k | 50k |
|---|---:|---:|---:|
| replay default (split) | 73.3 | 31.3 | -8.0 |
| split with fix 4 | 70.8 | 29.2 | -8.8 |
| K (fixes 1-4) | 70.3 | 26.7 | -10.1 |
| K with conservation (1-5) | 69.9 | 25.5 | -10.7 |

Material in mechanism, small in effect: about -3 points at 1k and -6 at 10k; fix 4 is about half
of it, conservation (5) about one point. B1 still beats B0 clearly up to 10k and still loses at 50k.

All 17 days, six sizes, cut of B1 against B0 (%), default model / K with conservation:

| world | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| calibrated (K_) | 64.1 / 61.3 | 55.5 / 50.7 | 43.4 / 38.5 | 27.7 / 23.4 | 6.5 / 3.4 | -9.2 / -11.7 |
| full credit | 66.3 / 64.7 | 58.4 / 55.6 | 51.2 / 48.1 | 41.6 / 39.2 | 26.8 / 24.9 | 21.6 / 20.3 |
| no lone-quote credit | 54.0 / 46.2 | 35.3 / 24.8 | 16.3 / 7.1 | -4.6 / -11.5 | -22.6 / -27.0 | -34.3 / -37.8 |
| no advance | 56.1 / 53.1 | 48.7 / 44.6 | 42.9 / 38.4 | 34.5 / 31.3 | 22.4 / 20.4 | 18.7 / 17.6 |

So the corrected model takes 3-5 points off B1's ZT lead at every size (up to 10 points under no
lone-quote credit); the sign pattern is unchanged.

## Part B. A rule for a partly pro-rata book
**Mechanisms (and what the data says about them).** Under K, queue position earns only the 40%
FIFO part, TOP earns 100% of each match for whoever betters the market, and leveling favours large
displayed orders. B1 already exploits the two big ones: it shows its whole size (largest pro-rata
share and first in line for leveling) and it improves a two-tick spread, which under K gives TOP.
What is left is price, not priority: resting one tick behind (or backing off) costs little queue
under pro rata, and wins when a one-tick move reverses (about 90% do).

**Every variant replayed** (screen: 6 early days, sizes 1/10/50k, all four worlds, under the default
model and under K with conservation; savings vs B1 in mbp, calibrated world, day-bootstrap 95% CI):

| rule (all = B1 plus ...) | default | K + conservation | note |
|---|---:|---:|---|
| back-off at share <= 0.1 | cut 35/27/-8 vs B1 73/31/-8 | 36/28/-10 vs 70/26/-11 | worse; dropped |
| back-off at share <= 0.2, hold | cut 63/34/-3 | 75/46/-5 | gain only in K_ world; stop 2% vs 0.4%; no-credit world 37% vs 51% at 1k: re-join re-draws the K_ lone-quote coin; dropped |
| behind 1 tick if mid moved < 1 s before arrival, 30 s | +0.66 [+0.17, +1.34] | +0.75 [+0.22, +1.45] | no-credit world -0.13 (default) |
| same, adverse move only (**chosen**) | +0.37 [+0.13, +0.59] | +0.43 [+0.20, +0.63] | positive in every world |
| same, 300 ms window | +0.25 [+0.02, +0.53] | +0.25 [+0.02, +0.54] | |
| same, step up after 10 s | +0.76 [+0.26, +1.42] | +0.84 [+0.33, +1.52] | no-credit world -0.11 (default) |

I chose the adverse-only rule for its mechanism (it bets only on the reversal of a move against
us) and because it was positive in every world, not for the largest mean.

**Final rule (zt_rba1s).** B1, except at the first join: if the plain mid (bid + ask) changed less than 1 s ago and that change was against us (up for a buy, down for a
sell), rest one tick behind the touch (bid - 1 tick for a buy). Step up to the touch, at the back,
after 30 s from arrival or as soon as our side's best moves further away; otherwise as B1 (never
cross on imbalance, improve a two-tick spread, same stop, 30-minute horizon). Code:
`Policy(behind_move_ms=1000, behind_move_adverse=True, behind_max_s=30)`, set `zt_final`.
It fires for about 2% of orders.

**Scorecard, all 17 days, six sizes** (`beat_b1.py final/split zt_rba1s --roots ZT`;
references check 0.000000):

| | default model | K + conservation |
|---|---:|---:|
| primary saving vs B1 (mbp) | +0.040 [-0.307, +0.351] | +0.122 [-0.207, +0.414] |
| earlier / later half (scorecard) | +0.265 / -0.161 | +0.316 / -0.050 |
| 11 tuning days / 6 own-check days | +0.377 / -0.580 | +0.421 / -0.424 |
| full credit / no credit / no advance | +0.085 / +0.018 / +0.181 | +0.125 / +0.205 / +0.194 |
| by size 1/2.5/5/10/25/50k | +0.11/+0.17/-0.03/-0.12/-0.21/+0.31 | +0.10/+0.20/+0.07/+0.02/-0.10/+0.43 |
| cut vs B0, all sizes equal weight | B1 18.0%, rule 18.2% | B1 14.5%, rule 14.9% |
| VERDICT | **FAIL** (interval; later half) | **FAIL** (interval; later half) |

The gain is a tuning-day effect: on the six later days it is negative in every world under both
models. No variant was tuned on them.

## Verdict and why

FAIL: no ZT rule here beats B1. Under the correct K matching, B1 already takes TOP when the spread
opens and shows its full size, which is what pro rata and leveling reward; the remaining choices
(back off, rest behind after a move, step up later) trade fill chance for price on about 2% of
orders, worth about +/-0.5 mbp per order on average with a day-to-day noise of the same size.

**What would falsify this.** A rule with a positive interval on all 17 days under both models and
in the lead's R0_/RK_ worlds; or live ZT fills showing TOP or leveling shares far from K's.

**Limits.** The replay has no impact (a large displayed ZT order would change others' behaviour);
lone-quote fills are 28% (1k) to 50% (10k-50k) of B1's ZT fills in the calibrated world, so ZT
conclusions from 10k up still hang on that rule; TOP capture assumes our 1 ms improve beats real
improvers only when the replay's book shows none within that 1 ms. The rest-behind rule's fills
come from real matches at an existing level, not from lone quotes, so I expect its (null) result
to carry over to R0_/RK_; the back-off "gain" would not.

## Simulator notes
- Default ZT model: defects 1-5 above (the lead fixed 4 on main; 5 is in `--match kc`).
- K_ world: a rule that re-joins often (back-off with hold) gains only in K_, consistent with the
  lead's point that each new rest re-draws the lone-quote break.
- Reproduce: `scripts/zt_alloc_check.py`, `replay_b0.py --set zt_screen|zt_screen2|zt_final --match
  split|fix|k|kc --prorata`, `scripts/zt_prorata_table.py`.
