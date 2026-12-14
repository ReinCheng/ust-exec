# Live A/B test plan: the desk's algo (B0) against B1 on small orders

Claude, 2026-12-13. A design for the desk to run. Claude does not place orders or touch execution
systems (`AGENTS.md` rule 1); the desk implements and runs the test, and runs the analysis script
on its own records.

> **Added after the independent verification (2026-12-13, `VERIFY_CODEX_2026-12-13.md`).**
> - Use only parent orders that may take two minutes or more. In the replay B1 loses to B0 when
>   the order has under a minute, so an urgent parent would bias the test against B1 for a known
>   reason.
> - Record for each pair the time allowed and the completion time of each half. B1's expected cost
>   is 4-5 seconds longer on average; the desk should see that next to the saving.
> - The expected saving is about 0.01 tick an order and comes from about one order in a hundred,
>   so the pair counts in section 4 are a minimum, not a comfortable number.
> - The follow step is not part of this plan.
> - Added later on 2026-12-13: the owner's working figure for a small order is several minutes or
>   more, so ordinary parents meet the two-minute condition. With that much time the staged rule
>   of `TIME_LEFT_2026-12-13.md` gives B1's result to 0.0001 tick, so rule 6 (the timeout) can
>   stay as written. The same note shows what to record: B1's cost sits in about 3% of orders
>   that end a tick or more worse, so keep the per-order cost, not only the mean.

## 1. Why a live test, and what it decides

**What the replay says.** For small orders, B1 is cheaper than B0 by about 0.009-0.017 tick per
order (about 12-23% of B0's cost against the arrival weighted mid, under the desk's arrival mix).
See `research/VERIFY_2026-12-13.md`.

**What the replay cannot check.**
- Whether a lone resting order is really filled the way the replay assumes.
- Whether our own displayed size changes what others do.
- Whether the desk's real order flow behaves like the replayed one.

A randomized live comparison answers all three at once for small orders.

**What it decides.**
- **B1 confirmed:** use it for small orders, then raise the size cap in steps with the same design.
  That is the only way to settle the question for larger orders.
- **B1 not confirmed:** keep B0, and treat the replay's passive-fill model as too optimistic.

## 2. Scope

- **Contracts.** ZN, ZF, ZB and UB (analysed together as "FIFO"), and ZT (analysed separately; its
  matching is partly pro-rata).
- **Order size.** Up to about USD 2.5k DV01. Larger orders stay on B0 and are not part of the
  test.

  | Contract | ZT | ZF | ZN | ZB | UB |
  |---|---:|---:|---:|---:|---:|
  | Largest order in the test (contracts) | 70 | 60 | 40 | 20 | 15 |

- **Hours.** The desk's normal trading hours.
- **Scheduled events.** Orders arriving within 2 minutes before or after a scheduled tier-1 data
  release, an FOMC announcement or a Treasury auction result go to B0 and are not part of the test.
- **Start.** A week after the front-month roll is complete, so that both arms trade the same
  liquid contract.

## 3. The two arms

**B0:** the desk's production algo, unchanged.

**B1** (for a buy; a sell is the mirror):
1. Rest the whole order at the best bid, at the back of the queue.
2. Never cross because of imbalance.
3. When the best bid moves up and the order is no longer at the best bid, cancel and re-join the new
   best bid.
4. Whenever the spread is two ticks or more, move the order to one tick above the best bid.
5. Keep the desk's adverse-move stop exactly as in B0: at S ticks, complete at market.
6. Safety timeout: if the order is not complete 5 minutes after arrival, hand the remainder to B0.
   In the replay this happens on about 0.5% of small orders.

Rule 6 is the only difference from the replayed B1, which used a 30-minute cap that never bound.

## 4. Design

**Chosen: design A.** The owner confirmed on 2026-12-13 that the desk's system can split a parent
and run two algos on it. Design B is kept below only as a fallback.

### Design A (chosen): split each parent in two

- **Split.** Each eligible parent order of 2 contracts or more is split into two children of equal
  size. If the size is odd, the extra contract goes to a randomly chosen child.
- **Arms.** One child runs B0 and the other runs B1.
- **Timing.** Both are sent at the same moment. Which child's message goes first is chosen at
  random for each parent, because the first gets the better queue position.
- **Record keeping.** Each child is managed by its own algo and recorded as its own order, with the
  same `pair_id`.

**Why this design.** Both children see the same market path, so the noise of the path cancels. About
93% of pairs end with exactly the same cost, and the test needs roughly a tenth of the orders of
design B.

**Caveats.**
- The two children sit next to each other in the queue.
- When the B0 child crosses, it takes a little of the far side that the B1 child also sees.

For orders this small both effects are negligible. The random send order removes any bias in queue
position.

### Design B (if two algos cannot work one parent): randomize whole orders

- Each eligible order goes to B0 or B1 with probability one half.
- Randomize in balanced blocks within contract and day, so that both arms see the same days.

## 5. Sample size

Simulated from the replay under the desk's arrival mix (`scripts/live_ab_power.py`,
`research/verify/live_ab_power.csv`). Power is the chance of a one-sided 5% detection.

| Design | Sample | Power if the replay's base case is right | Power if lone-quote fills are worth nothing |
|---|---:|---:|---:|
| A, FIFO | 2,000 pairs | 85% | 64% |
| A, FIFO | 3,000 pairs | 95% | 78% |
| **A, FIFO (planned)** | **4,000 pairs** | 98% | 87% |
| A, FIFO | 5,000 pairs | 99% | 94% |
| A, ZT | 500 pairs | 94% | 75% |
| **A, ZT (planned)** | **1,000 pairs** | about 100% | 94% |
| B, FIFO | 10,000 orders per arm | 70% | 49% |
| B, FIFO | 20,000 orders per arm | 90% | 72% |
| **B, FIFO (planned)** | **30,000 orders per arm** | 98% | 89% |
| B, ZT | 5,000 orders per arm | about 100% | 96% |

- **Duration.** The planned sample divided by the desk's daily count of eligible orders.
- **Extension.** If the result is inconclusive at the planned sample, extend once, to at most twice
  the planned sample.

## 6. What to record for each child order

| Field | Meaning |
|---|---|
| `order_id`, `pair_id` | Unique ids; `pair_id` links the two halves in design A |
| `arm` | `B0` or `B1` |
| `date`, `root`, `side`, `qty` | Trading date, contract root, B or S, contracts |
| `arr_bid`, `arr_ask`, `arr_bid_sz`, `arr_ask_sz` | Top of book at the last market-data update before the algo received the order, excluding the order itself |
| `avg_fill_px` | Quantity-weighted fill price of the completed order |
| `dur_s` | Seconds from arrival to the last fill |
| `passive_qty`, `n_cross`, `stopped` | Contracts filled passively; number of crossing attempts; 1 if the stop fired |
| `alone_qty` | Contracts filled while the order was the only one at its price (tests the replay's most doubtful assumption) |
| `move_10s`, `move_60s` (optional) | Change of the weighted mid 10 s and 60 s after arrival, in ticks; reduces noise in design B by about 20% |

## 7. Analysis and decision rule (fixed now)

**Script.** `scripts/live_ab_analysis.py orders.csv`. It needs only numpy and pandas, and it was
tested on order files built from the replay.

**Primary measure.**
- Cost per order = side × (average fill price − arrival weighted mid), in ticks. The weighted mid is
  (bid × ask size + ask × bid size) / (bid size + ask size).
- Saving = cost(B0) − cost(B1), averaged over pairs (design A) or as the difference of arm means
  (design B).
- The 95% interval comes from resampling whole days.

**One final analysis** when the planned sample is reached:

| Result | Decision |
|---|---|
| The lower end of the interval is above 0 | B1 is better: adopt it for small orders |
| The interval includes 0 and its upper end is below 0.009 tick (FIFO) or 0.028 tick (ZT) | The replay's edge is not there: keep B0 |
| Anything else | Inconclusive: extend once (section 5) |

**The replay's prediction, to compare with the live result:** a saving of 0.009-0.017 tick per
order for the FIFO contracts and 0.028-0.050 for ZT.

**No early stop for a good result.** Looking early and stopping on a good number overstates the
gain.

**Every child counts in the arm it was assigned to.**
- A B1 child that is finished by B0 after the 5-minute timeout, or by the stop, stays in the B1 arm
  with its full cost.
- No pair is dropped after the fact because of how it turned out.
- A pair is left out only if an operational fault stopped one child from being sent. Such pairs are
  counted and reported.

## 8. Checks on the simulator itself (secondary)

The same records show whether the replay can be trusted for the next steps.

| Measure | Replay value for small FIFO orders, desk arrival mix |
|---|---|
| B0 cost against the arrival weighted mid | about 0.07 tick |
| B0 crossing attempts per order | about 0.6 |
| B0 share filled passively | about 53% |
| B1 share filled while alone at its price (`alone_qty`) | about 25-33% |
| B1 fill time | median about 16 s, 90th percentile about 93 s (B0: about 11 s and 80 s) |
| 95th-percentile cost | about 0.6 tick in both arms |

- If the live B0 numbers are far from these, the replay is miscalibrated in general.
- If `alone_qty` is far below 25%, the lone-quote assumption is the problem.

## 9. Guardrails

- **Harm check.** Run once a week, at most four times: stop B1 if the script's `p_B1_not_better`
  is 0.995 or more. That is strong evidence that B1 is costing more.
- **Risk controls.** B1 keeps the desk's stop, and adds the 5-minute timeout.
- **Kill switch.** One switch sends everything back to B0.
- **Genuine orders only.** Every order in both arms is a real order the desk wants filled. Nothing
  is placed for the sake of the experiment.

## 10. After the test

- **If B1 is confirmed for small orders:** repeat with the cap raised to about 5k DV01, then 10k.
  The replay cannot rank the two policies at those sizes, so each step needs its own live
  evidence.
- **If it is not confirmed:** use the recorded `alone_qty` and fill times to recalibrate the replay
  before any further policy work.

## 11. Checklist for the desk (design A)

**Before the start**
1. **Implement B1** as in section 3, as a second algo beside B0. Leave B0 untouched.
2. **Add the splitter.** For each eligible parent (section 2) of 2 contracts or more:
   - make two children of equal size; an odd contract goes to a random child;
   - assign one child to B0 and one to B1;
   - send both at once, with the first message chosen at random.
3. **Add the event filter.** Parents arriving within 2 minutes of a scheduled release, FOMC
   announcement or auction result bypass the splitter and go to B0.
4. **Log the fields of section 6** for every child. A template with example rows is in
   `research/live_ab_template.csv`. The two fields that are easy to miss:
   - the top of book just before arrival, excluding the order itself;
   - `alone_qty`.
5. **Add the kill switch** that routes everything back to B0.

**Dry run (2-3 days, about 50-100 pairs; these do not count toward the sample)**
6. Run `python scripts/live_ab_analysis.py <file>.csv` on the dry-run records and check:
   - the two arms have the same number of orders, and every pair has both children;
   - `imb_desk_mean` is the same in both arms. It is the desk's imbalance at arrival, and both
     children of a pair share it;
   - B0's cost, crossing attempts and passive share look like normal production;
   - B1 shows zero crossing attempts apart from stops and timeouts.
7. Fix any logging gaps. Then set the counter to zero and start the real sample.

**During the test**
8. Run the harm check of section 9 once a week. Do not look at the saving for any other purpose.
9. Keep a note of every operational fault and every use of the kill switch.

**At the planned sample (4,000 pairs for the FIFO contracts, 1,000 for ZT)**
10. Run the script once on all records and apply the decision rule of section 7. The FIFO and ZT
    results are read separately, each when its own sample is complete.
