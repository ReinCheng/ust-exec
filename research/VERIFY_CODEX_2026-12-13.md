# Independent verification of the conclusions (2026-12-13)

The owner asked for `CONCLUSIONS_2026-12-13.md` (commit `2ce4e82`) to be checked by Codex, then by
Grok and Antigravity as well, each at its highest effort, and said that "do not cross on imbalance"
looks too simple to be the best execution plan. This file is the result: what the three reviewers
found, what Claude re-ran to check them, and what changes. The conclusions file has been revised to
match.

## Short answer

- **The arithmetic holds.** Every table was recomputed from the per-order results by code that
  shares nothing with ours; the largest difference is 0.05 percentage point. 2,258 simulated fills
  were traced back to the raw exchange records and all reconcile.
- **The reading was too strong.** "Do not cross" is not the best execution plan and the replay
  never showed that it is. What it shows is narrow: for a small order that can wait two minutes or
  more and carries no information, crossing on imbalance makes almost no difference. B0 and B1 end
  with exactly the same cost on 95% of such orders. Averaged over all orders B1 is ahead by about
  0.01 tick, and B0 finishes 4-5 seconds sooner.
- **With a deadline the ranking reverses.** If the order must be done within 30 seconds, B0 is
  cheaper than B1 (section 4.2). The crossover is near one minute.
- **Three statements were wrong** and are withdrawn: the explanation of why crossing does not pay
  (C1), "B0 + follow is never worse than B0" (C5, C6), and "nothing we tried beats B1" (C8).
- **The owner's doubt is right about the direction of the work.** The rule the data points to is
  "cross according to the time left", which lies between B0 and B1 and has not been built. A first
  look is in section 6.

## 1. Who checked what

| Reviewer | Model and effort (from the run log) | Access | Time |
|---|---|---|---|
| Codex CLI 0.177.4 | `gpt-6.3-astra`, reasoning effort `xhigh` | read the repository and the development-day cache, ran its own Python in a separate folder | about 20 min |
| Grok CLI 1.0.112 | `grok-4.7`, effort `xhigh` | read the repository; web search | 6.5 min |
| Antigravity (agy) | `gemini-4-neon-xhigh` | read the repository (no shell) | 12.5 min |

None of them was given the private parameter file, and none replayed a test day (stored test-day
results were re-aggregated). Their reports are kept outside the repository because they quote local paths.
Every finding used below was re-run or re-derived by Claude unless it is marked "not repeated".
Claude's own numbers come from `scripts/deadline_check.py` (`run` and `table` for the replays of
sections 4.2, 4.6 and 6; `stored` for sections 4.1 and 4.4).

## 2. Verdicts

CONF = confirmed, QUAL = confirmed with qualification, NOT = not supported.

| | Codex | Grok | Antigravity | After Claude's checks |
|---|---|---|---|---|
| C1 imbalance predicts, crossing does not pay | QUAL | CONF | QUAL | result stands for patient orders; the explanation was wrong (4.3) |
| C2 B1 cheaper up to 2.5k | CONF | QUAL | QUAL | stands on average for patient orders; reverses under a deadline (4.1, 4.2) |
| C3 5k between break-even and 20% | QUAL | QUAL | QUAL | stands as "undetermined" |
| C4 from 10k the replay cannot rank | QUAL | CONF | QUAL | stands |
| C5 follow step passed its test | QUAL | QUAL | NOT | passed as registered (pooled over sizes); the wording was wrong (4.4) |
| C6 recommendation | NOT | QUAL | NOT | withdrawn and rewritten (section 5) |
| C7 needs a patient, uninformed order | QUAL | QUAL | QUAL | stands; figures recomputed (4.7) |
| C8 nothing tried beats B1 at small sizes | NOT | QUAL | QUAL | too strong; reworded (4.4, section 6) |
| C9 ZT | QUAL | QUAL | QUAL | stands; match rate is 95.4%, not 96% |

## 3. What was confirmed

- **Tables.** Codex rebuilt the B1 against B0 table (60 cells) and the follow-step tables from the
  per-order files with its own code: largest difference 0.054 percentage point and 0.017 mbp. No
  order is unpaired, duplicated or missing; no order times out.
- **Fills.** Codex drew 24 parent orders at random (four contracts, six sizes), traced both rules
  and rebuilt every queue, cancel, modify and fill from the raw records with its own book: 146
  actions, 107 rests and 2,258 fill records reconcile. Of those, 1,470 are trades at our price, 37
  are takes of displayed size, 18 are remainders of an aggressor and **733 are passive arrivals at
  a price where our order is alone** (1,121 lots for B0, 2,063 for B1). The last group is the
  lone-quote assumption; nothing on the tape can prove or refute it. (Not repeated by Claude.)
- **C2 on new arrival times.** Codex drew new arrival times and replayed: B1 saves 0.0126 tick
  [0.0083, 0.0170] at 1k and 0.0116 [0.0074, 0.0157] at 2.5k in the central world, 0.0116 and
  0.0091 in the lower-bound world. With the side chosen so that the book leans against the order
  at arrival: 0.0155 and 0.0118. (Not repeated; Claude's stored figures are 0.0115 and 0.0105.)
- **Latency, own size.** At 0.25 / 1 / 3 ms the 1k saving is 0.0143 / 0.0151 / 0.0120 tick (three
  days). Leaving our own size out of B0's imbalance changes nothing.

## 4. What was wrong or too strong

### 4.1 The saving comes from a few orders and is paid for in time

Recomputed by Claude from the stored per-order results, central world, four FIFO contracts.

| | Dev 1k | Dev 2.5k | Test 1k | Test 2.5k |
|---|---:|---:|---:|---:|
| Orders where B0 and B1 cost exactly the same | 95.4% | 94.9% | 95.6% | 95.1% |
| B1 cheaper / B1 dearer | 3.0% / 1.6% | 3.2% / 1.9% | 2.7% / 1.7% | 2.8% / 2.0% |
| Mean saving, ticks [95% by day] | 0.0115 [0.0068, 0.0163] | 0.0105 [0.0061, 0.0151] | 0.0087 [0.0048, 0.0126] | 0.0075 [0.0034, 0.0112] |
| Median saving, ticks | 0 | 0 | 0 | 0 |
| Completion time, mean, B0 / B1 | 26.9 / 31.0 s | 27.4 / 31.8 s | 32.1 / 36.9 s | 32.6 / 37.7 s |
| Completion time, median, B0 / B1 | 11.2 / 14.9 s | 11.6 / 15.3 s | 13.9 / 17.6 s | 14.2 / 18.1 s |
| 95th percentile cost, ticks, B0 / B1 | 0.70 / 0.74 | 0.71 / 0.76 | 0.68 / 0.72 | 0.68 / 0.74 |

- B0 sends a cross in 42% of small orders, yet the two rules end at the same cost 19 times in 20.
- In the lower-bound world on test days the 2.5k saving is 0.0042 tick [-0.0001, 0.0080]: positive,
  but the interval reaches zero (in mbp it stays above zero).
- By contract on test days only ZB is significant alone. 1k, central world, ticks: ZN 0.0050
  [-0.0052, 0.0149], ZF 0.0102 [-0.0030, 0.0213], ZB 0.0140 [0.0076, 0.0202], UB 0.0057 [-0.0024,
  0.0130]. The pooled interval above excludes zero.
- 0.01 tick is about USD 3 on a 16-lot ZN order. Any difference in fees or rebates between a
  passive and an aggressive lot larger than that would outweigh it.

### 4.2 With a deadline the ranking reverses

Codex's finding: with 10 seconds to finish, B1 loses to B0. Claude repeated it on the stored
arrival times and added the deadlines in between. Development days, four FIFO contracts, 11,424
orders per size and deadline. B0 cost minus B1 cost in ticks an order; positive means B1 is cheaper.

| Time allowed | 1k | 2.5k | 5k | Swept at the deadline, B0 / B1 (1k) |
|---|---:|---:|---:|---:|
| 10 s | -0.0192 [-0.0228, -0.0156] | -0.0206 [-0.0242, -0.0172] | -0.0224 [-0.0260, -0.0187] | 53% / 60% |
| 30 s | -0.0084 [-0.0131, -0.0039] | -0.0105 [-0.0150, -0.0061] | -0.0127 [-0.0167, -0.0085] | 26% / 30% |
| 60 s | +0.0011 [-0.0049, +0.0070] | -0.0006 [-0.0066, +0.0053] | -0.0027 [-0.0086, +0.0034] | 12% / 15% |
| 120 s | +0.0081 [+0.0031, +0.0131] | +0.0068 [+0.0017, +0.0119] | +0.0054 [+0.0005, +0.0106] | 4% / 5% |
| 300 s | +0.0108 [+0.0060, +0.0159] | +0.0098 [+0.0049, +0.0146] | +0.0085 [+0.0039, +0.0132] | 0.3% / 0.4% |
| 30 min | +0.0115 [+0.0068, +0.0163] | +0.0105 [+0.0061, +0.0151] | +0.0092 [+0.0051, +0.0138] | 0 / 0 |

- Central world. In the lower-bound world the signs are the same and the crossover comes later:
  at 2.5k the 120 s figure is +0.0044 [-0.0005, +0.0092], at 5k it is +0.0004.
- At 1k, B1 loses in each of the four contracts at 10 s and 30 s and wins in each from 120 s.
- The 30-minute row equals the stored results to the last digit (34,272 orders compared).
- Codex's own run on new arrival times gives -0.0153 at 1k and -0.0175 at 2.5k for 10 s, and
  -0.035 and -0.040 when the book leans against the order at arrival.
- The deadline matters far more than the rule: with 10 s both rules cost about 0.30 tick, because
  half of the orders are swept at the deadline; with 30 minutes they cost 0.03-0.04.

Consequence: C2 holds only for orders that can wait about two minutes or more. The replay's
30-minute deadline is never reached, so the original result said nothing about urgent orders.

### 4.3 The explanation in C1 was wrong

C1 said a cross pays only when the price "leaves and does not come back" with a probability that
no signal we tested comes near. Codex and Antigravity both pointed out that this compares two
different events. The break-even formula in `VERIFY_2026-12-13.md` is for the chance that the
*first* move goes against the order; the "does not come back" figure in the L3 study is the chance
of a move that is still there five seconds later. At B0's trigger the first figure is 0.89-0.92,
just under the 0.92-0.94 that the same formula gives as break-even, not far below it.

That agrees with what the replay shows: B0's cross is close to break-even for a patient order
(same cost in 95% of orders, 0.01 tick dearer on average) and pays once time is short. The AUC of
"0.87" could not be traced; measured values are 0.81-0.87 by contract and sample (Codex, five
days: ZN 0.862, ZF 0.820, ZB 0.865, UB 0.852).

### 4.4 The follow step

Recomputed by Claude from the stored test-day results. Saving of B0 + follow against B0, mbp,
positive means the step helps:

| World | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| Full credit | +0.02 | +0.02 | -0.01 | -0.05 | +0.16 | +0.60 |
| No advance | +0.02 | +0.01 | -0.02 | -0.05 | +0.21 | +0.78 |
| Central (RK) | +0.13 | +0.28 | +0.36 | +0.81 | +2.85 | +6.82 |
| Residuals only (R0) | +1.86 | +2.81 | +4.30 | +7.30 | +14.07 | +22.76 |
| Adverse-only (ADV) | +0.21 | +0.51 | +1.12 | +2.55 | +6.59 | +12.99 |

- **"Never worse" is false by size.** The registered test (H1) pooled all sizes and passed as
  registered. By size, the step is slightly worse than B0 at 5k and 10k under full credit and no
  advance (intervals include zero). C5 and C6 said "not worse in any world" and "never worse".
- **The large gains are produced by the fill model.** They appear only in the worlds that refuse
  to fill a lone order. There the order sits at a price where history shows the other side
  arriving, the world refuses the fill, the step moves the order one tick away, and B0 may then
  cross at the price it has just left (`sim.py`, the `stranded` branch and `_cross_now`). The same
  counterparty order is refused passively and taken aggressively. Antigravity found this; Claude
  read the code and agrees.
- Real orders are almost never alone at the best price for 200 ms (0.00-0.05% of FIFO episodes,
  0.3% in ZT), so live the step would rarely act.
- **C8 was too strong.** B1 + follow beats B1 at 1k and 2.5k in the central world on test days
  (+0.25 [0.10, 0.41] and +0.67 [0.31, 1.20] mbp) and loses in the adverse-only world (-0.58 and
  -0.88). So one tested rule does beat B1 at small sizes in some worlds.

Consequence: the follow step repairs a state the replay creates. It is not evidence of a live gain
and is no longer recommended as a change to the desk's rule.

### 4.5 Simulator details that work against B0, with their size

Antigravity listed several places where the replay handicaps B0. Codex measured most of them on 12
contract-days (not repeated by Claude except where noted).

| Detail | Checked in code by Claude | Effect on B0 against B1 at 1k-2.5k |
|---|---|---|
| A cross due inside a multi-record exchange event acts after the event: 3.6% of B0's crosses (16% on one ZN day); they miss 40% of the time, the others 9% | yes; Claude's count on one ZN day agrees (8%, 35% against 13%) | B0 cheaper by 0.0010 tick if those crosses see the earlier book; B1's edge shrinks by 0.0007 if every due action does |
| One more millisecond before B0 re-joins after a cross | yes, and re-run (4.6) | 0.0011 tick on 17 days (Codex: 0.0005 on three) |
| An order starts at the end of the first exchange event after its arrival time (median 91 ms later) | yes | below 0.000001 tick; +0.0015 at 50k |
| After a partial cross the next cross can reach the next price level | yes (`_far_touch`) | none at small sizes; large orders only |
| In the full-credit and no-advance worlds a lot credited to a lone order is not removed from the book, so B0 can cross against it later | yes | favours B0: 0.00003 tick, nothing up to 10k |
| B1's one-tick improvement in a wide spread: 39% of what it fills there is lone-quote credit | no | without the improvement B1's saving falls by 0.0035 tick |

The handicaps that could be sized add up to about 0.002 tick at 1k against a saving of 0.011. They
do not explain C2. The lone-quote assumption and the absence of market impact remain the large
unknowns, as before.

### 4.6 A repaired B0

Antigravity: before removing B0's cross, repair it (cross with a limit that rests at the far
price, re-join without the extra delay, keep the resting order while the cross is out). Those
options exist in the simulator and gave 4-7% at 1k in the first wave, before two simulator fixes;
they had not been re-run. Claude re-ran them on the development days.

Saving against B0 in ticks an order, central world, 11,424 orders per size, 30-minute deadline:

| Variant | 1k | 2.5k | 5k | 10k | 25k | 50k |
|---|---:|---:|---:|---:|---:|---:|
| B0 cost, for scale | 0.0388 | 0.0427 | 0.0482 | 0.0582 | 0.0896 | 0.1334 |
| B1 | +0.0115 | +0.0105 | +0.0092 | +0.0077 | +0.0059 | -0.0068 |
| B0, cross with a limit; what is left rests at the far price | +0.0020 | +0.0022 | +0.0018 | +0.0018 | -0.0006 | -0.0094 |
| B0, re-join after a cross without the extra millisecond | +0.0011 | +0.0012 | +0.0010 | +0.0011 | +0.0008 | +0.0002 |
| B0, keep the resting order while the cross is out | +0.0001 | +0.0001 | 0.0000 | -0.0001 | 0.0000 | -0.0003 |

- The limit cross is worth 5% of B0's cost at 1k (interval 0.0012 to 0.0029 tick) and the faster
  re-join 3% (0.0006 to 0.0016), as in the first wave. Keeping the resting order is worth nothing.
- The lower-bound world gives the same picture: +0.0022 and +0.0013 at 1k, and the limit cross
  loses 0.011 and 0.034 tick at 25k and 50k.
- A repaired B0 closes about a sixth of the gap to B1 at small sizes. Antigravity is right that
  the replay's B0 leaves something on the table; it is 0.001-0.002 tick, not the whole edge.

### 4.7 Record-keeping errors

- **Test window.** `PLAN.md` fixes the test window as 2026-11-23 to 12-04. Data to 12-11 arrived
  on 12-12 and the five new days were added to the test set before the first registered read; the
  plan was not updated. On the eight original days the lower-bound 5k result is -0.22 mbp instead
  of +0.07 (Codex); the small-order results keep their sign in both blocks.
- **The test days were not fully unseen.** B0's own cost and a look-ahead bound had been computed
  on every session, test days included, four hours before B1 was registered. B1 had not been run
  on them. Later analyses (arrival mix, informed orders) re-aggregated the stored test-day results.
- **Formulas.** The first test report used other arrival times (seed 3) and a mean of cell cuts;
  later tables use seed 2 and a ratio of mean costs. Percentages differ by 1-2 points between
  reports. The conclusions file and this file use one formula (`scripts/world_table.py`).
- **C7 used an older set of results**, and its "no credit for passive adds" row also removed
  aggressor remainders. Recomputed on the current results (30 days, book leaning against the order
  at arrival with the desk's mix), cut of B1 against B0, %:

  | World | 1k | 2.5k | 5k | 10k | 25k | 50k |
  |---|---:|---:|---:|---:|---:|---:|
  | Full credit | 23.1 | 19.4 | 15.8 | 14.4 | 13.5 | 10.8 |
  | No advance | 14.3 | 12.2 | 10.0 | 9.7 | 9.9 | 8.3 |
  | Central (RK) | 22.7 | 18.8 | 14.1 | 11.0 | 5.5 | -6.5 |
  | Residuals only (R0) | 19.9 | 12.0 | 3.5 | -5.2 | -16.8 | -30.8 |
  | No add credit at all | 18.5 | 10.2 | 1.0 | -7.7 | -19.2 | -33.1 |

  Claude and Codex computed this table separately and agree to the digit. B0's cost at 1k rises
  from 0.035 to 0.067 tick under that mix; B1's saving is 0.015 tick.
- **Informed orders.** The share of orders whose side must agree with the next minute's move
  before B1's edge is gone is 77-82% at 1k-2.5k in the full and central worlds and 67-69% at 2.5k
  in the no-advance and lower-bound worlds (Codex, current results; not repeated). C7 said 75-80%.
- **Smaller ones.** Arrivals run to 15:00 New York, not 14:56. The ZT matching model reproduces
  95.4% of real matches, not 96%. The earlier models use 16 top-of-book features, not six.
  `OPTIMAL_2026-12-12.md` called B1 "the optimum"; it now carries a notice.

## 5. The corrected reading

1. **Small, patient, uninformed orders (up to 2.5k DV01, two minutes or more to finish).** B1 is a
   candidate. Expected saving about 0.01 tick an order, from about one order in a hundred; cost,
   4-5 seconds more on average. It is small enough that only a split test the desk runs itself
   can confirm it (`LIVE_AB_PLAN_2026-12-13.md`).
2. **Orders with less than about a minute, or with information about the next move.** Keep B0.
3. **5k.** Undetermined.
4. **From 10k.** The replay cannot rank the rules. No change is recommended on this evidence, and
   the follow step is not recommended as a live change.
5. **None of this is "the best execution plan".** It is a comparison of two fixed rules under one
   set of assumptions. The families in section 6 have not been tested.

## 6. Is "do not cross" too simple? What has not been tested

All three reviewers were asked this directly. Their answers agree with each other and with
section 4.2: a real execution algorithm does not choose between "cross on imbalance" and "never
cross". It crosses according to how much time and size are left.

- **What vendors publish.** CQG's PayUp algorithm has a "FairQueue" mode that pays up when the
  chance that the market does not turn against the order falls below a threshold (default 0.6) and
  re-joins after a miss by a second threshold (default 0.5); Claude checked this on CQG's help
  page. Quantitative Brokers' Bolt has passive, normal and aggressive modes, and Almgren's 2017
  slides tie the chance of a passive fill to volatility and the square root of the time left. No
  vendor document found crosses on imbalance alone for an order with no deadline. Grok's other
  vendor notes were read only as search extracts and are not relied on here.

- **A first look at crossing by time left.** The simulator already has an option to work an order
  as B1 and hand it to B0's cross after a set time. Claude ran it on the development days with the
  hand-over at a quarter of the time allowed. Cost in ticks an order, 1k, central world:

  | Time allowed | B0 | B1 | B1, then B0 after a quarter of the time | Mix against the better of B0 and B1 |
  |---|---:|---:|---:|---:|
  | 30 s | 0.1657 | 0.1741 | 0.1658 | -0.0001 [-0.0031, +0.0031] |
  | 60 s | 0.0973 | 0.0963 | 0.0922 | +0.0041 [+0.0009, +0.0081] |
  | 120 s | 0.0585 | 0.0504 | 0.0492 | +0.0011 [-0.0004, +0.0029] |
  | 300 s | 0.0405 | 0.0296 | 0.0299 | -0.0003 [-0.0011, +0.0004] |

  The mix is never worse than the better fixed rule beyond noise, and at 60 s it beats both (B0
  by 0.0051 [0.0010, 0.0092]). The lower-bound world agrees at 1k (+0.0041 at 60 s). At 2.5k the
  60 s gain is 0.0041 [0.0001, 0.0083] against B0; at 5k in the lower-bound world the mix is
  level with B0. This is exploratory: development days only, three hand-over points tried (a
  quarter, half, three quarters; the quarter is shown, the others are worse at 30-60 s), nothing
  registered, no test day read. It is the simplest possible rule of its kind and it already
  matches or beats both rules at every deadline. A proper version would lower the threshold
  continuously as time runs out.

Families that the replay has not tested, in the reviewers' order of promise:

1. **Crossing by time left.** A threshold that falls as the deadline nears and as the remaining
   size grows relative to the queue. Section 4.2 shows the two ends; the middle is unbuilt.
2. **A repaired B0** rather than no cross (section 4.6).
3. **Queue position before the order exists.** Resting ahead of need, or keeping the place of one
   order for the next. The replay can measure the gross value of queue position; it cannot show
   what the market does in response.
4. **Display size and the market's reaction to it.** Slicing lost in a replay where nobody reacts,
   which is the wrong test. An event study of how the book responds to large displayed adds is
   possible on this data; a replay of our own orders is not.
5. **Whether and when to send.** 08:00-09:00 costs about twice the rest of the day; pausing around
   scheduled releases and netting buys against sells were never tested, and netting a third of the
   flow would be worth more than any rule here.
6. **Orders that carry information or urgency**, modelled as such instead of re-weighted.

## 7. Not verified

- Codex's fill-by-fill reconciliation, its packet-timing replays and its new-arrival runs were
  read, not repeated. Its scripts and per-fill evidence are kept with its report.
- B0 has still not been compared with the desk's own orders; the owner cannot share them.
- Nothing here measures market impact, fees, or the lone-quote assumption. Those decide every
  result from 10k up.
- The test days have now been used at least three times for registered reads and several times
  for re-aggregation. Any further claim needs new data.

Sources for section 6: CQG PayUp help page (https://help.cqg.com/cqgic/24/Documents/payup.htm),
Interactive Brokers' page on Quantitative Brokers' Bolt
(https://www.interactivebrokers.com/docs/general/order-types/quantitative-brokers-algorithms/bolt),
Almgren's 2017 slides (https://www.ma.imperial.ac.uk/~ajacquie/Gatheral60/Slides/Gatheral60%20-%20Almgren.pdf).
