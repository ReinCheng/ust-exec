# Adversarial audit — B0 versus B1

## Executive verdict

**I would accept the reported 20.4% as a result of this replay. I would challenge its interpretation as a 20.4% advantage over the live desk.**

I found two implementation defects that can disadvantage B0, a consequential inconsistency in passive-fill accounting, and an arrival design that removes an important economic reason to cross.

The strongest evidence comes from the existing test results themselves.

| Replay assumption | B1 saving versus B0 |
|---|---:|
| Standard simulation | **20.4%** |
| No queue advancement from cancellations | 11.7% |
| Half passive print credit | 14.7% |
| Half crossing-add credit | 16.7% |
| No crossing-add credit | **−0.2%** |
| DV01-weighted standard simulation | 15.0% |

Source: `research/TEST_RESULT_2026-12-12.md:12–35`.

The four optimality studies share the underlying execution assumptions. Their agreement establishes considerable evidence about the simulated problem, but provides little independent validation of those assumptions.

## 1. B0's cross path

### What actually happens

For a buy, with sells mirrored:

1. At an eligible decision event, B0 computes imbalance and identifies the best available ask.
2. If imbalance reaches θ, it schedules an IOC with its limit fixed at **that decision-time ask**, due in 1 ms.
3. Its existing bid remains live during the latency and can receive passive fills.
4. At execution, B0 cancels the bid and attempts to buy its entire **then-remaining** quantity.
5. It takes displayed asks at or below the fixed limit, best first.
6. Any residual, including after a partial fill, schedules a new bid at the then-current best bid, with another 1 ms latency. Only a zero-fill IOC increments `n_miss`.

`src/ustexec/sim.py:512–530,540–555,594–595,817–822,861–862,258–276`.

This is a price-limited FAK. It does not chase a disappearing ask or sweep worse prices. It can consume multiple levels if prices improve sufficiently before execution.

### Finding A — the taken-liquidity ledger can suppress genuine replenishment

**A concrete defect favouring B1.**

`_avail` subtracts cumulative quantity previously taken from the current aggregate level quantity, provided the same Python `Level` object survives.

`src/ustexec/sim.py:173–175,222–243`; `src/ustexec/book.py:55–90`.

Consider a synthetic example:

| Event | Historical ask quantity | Available to B0 |
|---|---:|---:|
| Initial ask | 10 | 10 |
| B0 virtually takes all 10 | 10 | 0 |
| Another seller adds 10 | 20 | 10 |
| Original seller cancels 10 | 10 | **0** |

The remaining ten contracts are entirely new liquidity. B0 cannot take them because the original debit survives.

The ledger tracks aggregate quantity by level identity, not the individual liquidity consumed. It resets when the level disappears completely.

Consequences include suppressed subsequent fills, distorted imbalance, and `_far_touch` potentially selecting a more expensive price. The bias principally affects orders requiring multiple aggressive attempts.

The purported ledger test exercises a single sweep and independent virtual orders. It does not test replenishment after consumption (`tests/test_sim.py:96–107`).

Other missing liquidity includes hidden or otherwise executable liquidity absent from displayed MBO depth. The latter is an intentional conservative assumption. Whether the live desk's FAK permits additional price levels also needs verification.

### Finding B — one latency for the IOC, two for recovery, and sometimes extra delay

**The IOC itself is not double-delayed.** The second latency belongs to the replacement passive order.

There is, however, a scheduler defect.

`exec_due(ts)` executes an overdue IOC immediately before the next exchange event, using that event's timestamp. `_execute_pending` then schedules the replacement from `ts`, rather than from the IOC's original due time.

`src/ustexec/sim.py:529–530,873–884,970–973`.

For example:

- Decision at 0 ms.
- IOC due at 1 ms.
- First subsequent eligible event at 4 ms.
- Replacement scheduled for 5 ms instead of 2 ms.

The IOC generally sees the correct intervening book because no event occurred during the gap. The replacement can nevertheless lose three milliseconds of priority and miss the event at 4 ms.

Moreover, while a replacement is pending, B0 cannot reconsider its price or trigger (`sim.py:910–918`).

Losing FIFO priority after cancellation is legitimate and explicitly required by the owner (`research/IMPROVEMENT_TESTS.md:6–10`). The additional event-dependent delay is artificial.

There is also a countervailing advantage for B0. Cancellation and crossing happen atomically, with perfect adjustment for intervening passive fills and no acknowledgement delay or overfill risk.

## 2. B0's trigger

The actual trigger is

\[
I=\frac{Q_{\rm own}+q_{\rm shown}}
        {Q_{\rm own}+q_{\rm shown}+Q_{\rm far,available}}.
\]

Own size is included only when resting at the historical own-side best. Both headline policies show the whole remainder.

`sim.py:37,334–349,540–555`.

Three concerns:

- **Self-triggering.** A large join can push imbalance above θ without any change in external demand. B0 then abandons priority and crosses on information it created itself.
- **Inconsistent counterfactual book.** Its own size enters imbalance, but does not affect historical prices, other traders' behaviour or the stop microprice. Its previous aggressive consumption affects the far queue through a separate ledger.
- **Immediate crossing on arrival.** `_decide` checks the trigger before scheduling the initial join. B0 can therefore cross without ever resting, whereas the written desk description starts with resting (`research/BEAT_OBI_2026-12-11.md:14–21`; `sim.py:594–595,627–632`).

Counting own size is consistent with the documented desk description (`research/B0_REPLAY_2026-12-12.md:29–35`). Earlier development experiments found little benefit from excluding it, so I rank this relatively low (`:52–59`).

### Staleness and causality

Ordinary decisions occur after `F_LAST`, on completed exchange events. I found no mid-event imbalance trigger or oracle leakage into B0/B1.

However:

- Pending actions suppress reconsideration.
- The IOC uses a deliberately stale, fixed decision-time limit.
- Executions due exactly at an event timestamp receive priority over that event.
- Arrival decisions use the first completed event **after** the requested arrival time.

`sim.py:897–918,964–979,1008–1034`.

The last point violates a strict as-of-arrival benchmark. It is shared by both policies, although it can change their subsequent decisions.

## 3. Passive fills for B1

| Fill source | Implemented rule | Assessment |
|---|---|---|
| `same` | A real fill hits an order behind ours after recorded ahead quantity reaches zero. | Reasonable FIFO under unchanged order flow. |
| `through` | A real fill occurs at a worse price than ours. Credit up to its printed quantity at our resting price. | Defensible under price priority, but optimistic if the recorded queue is inconsistent. No front-of-queue requirement by default. |
| `crossadd` | An opposite add or price-changing modification crosses our resting limit. | Economically plausible first fill, substantially more questionable continuation accounting. |
| `prorata` | Fractional pro-rata allocation plus FIFO. | Separate ZT approximation, excluded from the FIFO headline. |

`sim.py:411–480`; `scripts/replay_b0.py:563,617`; `scripts/test_report.py:19–20`.

### Finding C — crossing-add credit is the dominant vulnerability

For every active resting buy at price \(p\), `on_cross_add` fires when:

- an ask is added at \(a\le p\), or
- an existing ask changes price to \(a\le p\).

The sell rule is symmetric. Same-price size changes do not invoke it.

Default credited quantity is

\[
\min(q_{\rm remaining},q_{\rm incoming})
\]

for the unsliced headline policies. Stress credit multiplies incoming size by the configured fraction and rounds down.

There is **no requirement** for an actual print, zero quantity ahead, a unique incoming order, an uncrossed reconstructed book, or confirmation that the virtual order is genuinely alone.

`sim.py:469–480,980–986,995–1005`.

**Would a lone passive buyer really be hit?** Yes, if an otherwise identical executable sell limit arrives at or below its price, the bid is still active, and normal price priority applies. Must-complete status gives the buyer no additional matching entitlement.

The questionable assumption is that the seller would submit the same order after seeing our displayed bid.

More importantly, the simulator:

- credits the passive fill;
- leaves the incoming seller in the historical book;
- does not debit that liquidity from the parent's `taken` ledger;
- can leave a partially filled virtual bid resting against a historical ask at the same price.

Consequently, the same opposing liquidity can potentially be credited again following a reprice or subsequent aggressive sweep. The simulated residual can inhabit an impossible crossed state.

The MDP researchers independently encountered this exact state (`research/mdp/REPORT.md:54–57`).

The unit tests establish that crossing adds receive credit. They do not establish counterfactual conservation of liquidity (`tests/test_sim.py:283–295,316–327`).

The zero-credit stress eliminates the headline advantage. That is powerful sensitivity evidence, although zero credit is itself unrealistically pessimistic and creates additional crossed-state inconsistencies.

## 4. Is B1's rescue too easy?

**There is no automatic front-of-queue assignment.** `_schedule_join` fixes a price, and `_rest_at` copies every real order present there when the replacement reaches the book.

`sim.py:351–370,390–408,642–661`.

An order already queued at the new bid is ahead of B1. A genuinely empty level gives B1 first priority.

The optimism enters elsewhere.

| Situation | Replay effect |
|---|---|
| A new level forms | B1 can establish priority immediately inside a wide spread, before historical bidders arrive. |
| Orders ahead cancel | B1 advances by their cancelled quantity. Correct FIFO conditional on unchanged cancellations. |
| Entire historical bid disappears | B1 can remain alone at its old price even though the recorded market has moved through it. |
| Opposite orders subsequently arrive | Crossing-add and trade-through rules may rescue B1 at the old price. |
| Large B1 bid remains displayed | No feedback into selling behaviour, queue replenishment, price dynamics or cancellation decisions. |

`sim.py:482–499,596–608,642–661`; `tests/test_sim.py:212–226`.

A cancellation alone does **not** fill B1. The dangerous inference in the theoretical rescue argument is treating a historical level reversal as evidence that our additional quantity would necessarily have traded.

The derivation effectively assumes that clearance delivers execution (`research/math/fable_optimal.md:244–257`). A level cleared by cancellation does not establish that.

Also, B1 changes two policy dimensions. On development days, removing the imbalance cross alone saved 19.08%, and wide-spread improvement added 3.48 percentage points (`research/math/codex_optimal.md:39–58`). The headline is not a pure cross-versus-rest comparison.

## 5. Arrival design — the largest economic mismatch

The test generates one jittered time per five-minute window, with both directions and every size at that time. The pre-registration specifies 300 seconds of jitter, overriding the script's 60-second default.

`scripts/replay_b0.py:566–586,655–668`; `research/PREREG_FINAL_2026-12-12.md:57–59,88–92`.

These parents have no directional information associated with their side. They also have no urgency beyond the common stop and 30-minute horizon.

For an informed parent, suppose the expected signed price drift after arrival is adverse at rate \(\mu(t)\). The approximate additional waiting cost of B1 relative to B0 is

\[
\int_0^H \mu(t)
\frac{R_1(t)-R_0(t)}{Q}\,dt,
\]

where \(R_i(t)\) is remaining inventory.

When B0 obtains liquidity earlier, positive adverse drift penalizes B1. Persistent directional flow also reduces rescue probabilities and raises the cost of chasing subsequent levels. A shorter compulsory deadline removes opportunities to wait for reversals.

The published median completion time increases by 3–10 seconds. That is economically relevant if the desk trades on short-lived information (`TEST_RESULT_2026-12-12.md:31–35`).

### Test using saved development outputs

Pair B0 and B1 by `day`, `symbol`, `t_arr`, `is_buy`, `size`.

- Measure paired savings using `cost_ticks` and `cost_vs_micro_ticks`.
- Stratify by `x0_imb`, `x0_log_far`, `x0_far_drain`, `x0_log_trade_far`, `x0_spread_ticks` and `x0_log_ms_since_move`.
- Attribute differences using `src_same`, `src_through`, `src_crossadd`, `src_aggr`, `n_ioc`, `n_miss`, `dur_s`, `stopped` and `timed_out`.
- Reweight arrivals toward the desk's actual directional and urgency distribution, if available.

`scripts/replay_b0.py:620–649`; `src/ustexec/features.py:20–37`.

**Limitation:** those saved columns cannot directly identify realized short-horizon drift or inventory exposure through time. That requires separately constructed forward markouts and fill trajectories on development days. Conditioning on realized future drift is a diagnostic, never a causal trading feature.

## 6. Cost accounting

I found no direct asymmetric fill-price formula.

- Aggressive fills pay actual consumed prices.
- Passive fills receive their resting limit, including trade-throughs.
- Both contribute price times quantity to identical cash accounting.
- Both use signed average execution cost against a common arrival benchmark.

`sim.py:258–309,449–478`; `scripts/replay_b0.py:622–636`.

There are nevertheless four qualifications.

**Benchmark.** The original test commit `57deb82`, `scripts/wave_report.py:28`, used arrival mid. The current version defaults to arrival microprice (`scripts/wave_report.py:29–34`). Paired absolute differences are invariant. With complete symmetric buy/sell pairs, the benchmark adjustments cancel in aggregate too. I see no explanation for the headline here.

**Completion.** Unstarted and unfinished orders are silently omitted, and the report drops unmatched pairs (`replay_b0.py:621–623`; `test_report.py:27–34`). This could hide expensive passive failures. However, the reported 65,520 orders per policy exactly match the expected arrival population, so it apparently did not affect this test (`TEST_RESULT_2026-12-12.md:76`).

**Stops and horizon.** Both policies use the historical microprice, excluding virtual impact. Stops and timeouts schedule a subsequent market sweep. The horizon has no dedicated timer, can be delayed by pending messages or an unavailable far side, and is therefore a soft deadline. Exhausted depth costs four additional ticks (`sim.py:277–285,540–567,897–931`). Reported stops and timeouts are negligible.

**Objective and weighting.** There is no charge for inventory risk, urgency or display impact. Fees are explicitly excluded by the owner. The primary statistic equally weights percentage savings across 24 cells, which gives small orders considerable influence (`scripts/test_report.py:38–51`). The reported DV01-weighted saving is already materially lower.

## 7. Ranked verdict and decisive experiments

All proposed experiments belong on development days or fresh, separately pre-registered data.

| Rank | Issue | Could halve or flip? | Single decisive experiment |
|---:|---|---|---|
| 1 | Crossing-add credit and inconsistent subsequent liquidity | **Yes. Existing stress flips it.** | Reconstruct a parent-specific counterfactual book that consumes crossing adds, conserves order IDs and prevents crossed residual states. Recompute paired savings. |
| 2 | Uninformed arrivals and absent urgency | **Yes, economically plausible.** | Evaluate matched policies on the actual parent arrival, side and deadline distribution using approved historical research records. |
| 3 | Passive display has no market impact | **Yes, especially large orders.** | Calibrate incremental response to comparable displayed orders and apply it to each policy's actual displayed inventory and duration. |
| 4 | Rescue through cancellation-driven level changes | **Nearly halves under existing stress.** | Attribute every post-move rescue to executed volume, cancellations, crossing adds and queue position, then require independently justified executable flow. |
| 5 | IOC recovery scheduled from the next event | Plausible contributor | Replace event-rounded scheduling with an exact chronological message queue, preserving both nominal latencies. |
| 6 | Persistent taken-liquidity debit | Plausible for large and repeated crosses | Replace level-level debits with order-ID consumption tracking and reconcile every subsequent IOC fill. |
| 7 | Live B0 specification, own-size trigger and FAK protection | Unknown, probably smaller | Reconcile simulated B0 decisions against historical desk message semantics, including initial joins, limits, acknowledgement sequencing and own-size inclusion. |
| 8 | Benchmark, completion and reporting | Low for this test | Reconcile every scheduled parent under exact arrival timestamps, compulsory completion and desk-weighted costs. |

### Bottom line

I found **no double latency on the original IOC, no unconditional free FIFO priority for B1, and no direct accounting trick that makes passive fills cheaper**.

I did find a persistent liquidity-debit defect and a post-IOC scheduling defect that can disadvantage B0. Their aggregate magnitude is unknown.

The more serious challenge is that the replay gives B1 extensive counterfactual passive execution while assuming the market does not respond to its presence. Its most important fill assumption is precisely the one whose removal takes the measured saving from **20.4% to −0.2%**.

That is where I would concentrate the audit before accepting any live optimality claim.

*Scope: read-only source, repository history and published research review. No market data, saved replay outputs, private parameters or desk cost tables accessed. No files changed or replays run.*