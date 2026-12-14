# Improving US Treasury futures execution

**Research handoff for Claude · 14 December 2026 · Offline simulations only**

This document combines the earlier entry and execution notes, a new literature review, and fresh development experiments. The objective is a **50% or greater reduction in average implementation shortfall versus simulated B0**, with acceptable completion time and loss tails, separately for small and large parents. No strategy has cleared that bar on independent days.

## 1. What I would do next

| Decision | Best evidence so far | Next experiment |
|---|---|---|
| Patient, weakly informed small orders | Keep B1 as the research benchmark. The prior registered 1k comparison reports about 20% lower mean cost than B0. | Compare B1, Fresh, Balanced and a two-action logistic model. Predict the value of waiting for a new queue and the time available to do so. |
| Small orders with short deadlines or directional information | B0 finishes faster and has fewer large losses. The patient-order ranking can reverse. | Model the quantity at risk at the deadline. Test the existing time-left rule under its own registration. |
| Large orders | A 10k display cap on a 50k parent is the most useful simple control. The apparent saving is sensitive to how later passive fills are priced. | Repair child accounting in a separate replay version. Obtain a matched B0 control. Predict passive capacity and the cost of missing schedule before learning a dynamic cap. |
| More complex models | The small attention network improved the 10-second forecast. Boosted trees produced the lowest mean small-order cost among the learned policies but used a previously failed hold rule heavily. | Focus neural models on **when and how much will fill, and what happens if we wait**. Require a paired execution gain after inference latency and stress tests. |

**The numbers to carry forward.** In the last 12 development days, boosted forecasts cut 1k cost **34.8% versus B0** but more than doubled the frequency of losses of two ticks or worse relative to B1. Restricting the actions to B1 and Fresh surfaced a logistic model with a **30.7% cut versus B0** and only about two additional such losses per 10,000 parents. At 50k, ridge regression showed **49.8% versus full passive display**. That advantage reversed under stressed pricing, and matched large-order B0 costs are missing.

**The key finding.** For 19,968 arrival times, the richer models helped most with recognizing whether the market would end ten seconds away from its starting mid. Their incremental ability to rank the direction of the next one, three or five price changes was negligible. That makes volatility and flow useful candidates for deciding **how much time to spend in a queue**. The case for using them to cross the spread is weaker.

**Scope.** Here 1k means USD 1,000 of DV01. The number of contracts depends on the instrument. Results pool ZN, ZF, ZB and UB equally in ticks during regular hours. Buy and sell parents are paired at the same times. ZT has a different allocation rule and needs a separate study. Quantities use the project's fixed DV01 conversions. No live order records or confidential cost table were used. All percentages below identify their comparison population.

## 2. What the earlier research established

### Policies and economics

- **B0** joins its own touch, then cancels and replaces to take the opposite side when the imbalance trigger fires. A miss can put the residual at the back of the queue. Parameters remain private.
- **B1** removes that trigger, follows a retreating market to the new same-side touch and improves one tick inside spreads of at least two ticks. It retains the configured stop and deadline handling in the main small-order replay. Orders can become marketable in flight. Aggressive volume was 3.41% for B1 and 29.96% for B0 in the 17-day development cell.
- **Fresh** waits for the opposite touch to retreat and open an improvable gap, or for the same-side touch to reach the price just vacated. It then follows B1. Maximum wait is 300 seconds, with the original deadline and stop taking precedence.
- **H1** starts like B1. When the opposite touch is exactly two ticks from our resting price, retain priority for up to 180 seconds while lots ahead are at most 25% of mean touch depth observed so far that day. Revert to B1 as soon as the condition breaks. **H2** grants an unconditional 50 ms grace period first.
- At arrival, let `s = own best depth / (bid depth + ask depth)`, excluding our order. **Balanced** uses Fresh for `1/3 ≤ s ≤ 2/3` and B1 elsewhere. **Split** replaces the `s < 1/3` branch with H1. Both make one choice for the entire parent. Split is a routing rule, with no subdivision of quantity.

**Why B1 is hard to beat.** Imagine buying when the ask is about to clear. If the old ask becomes the new bid, a patient buyer may still pay that exact price. Across 22,693 historical trigger decisions on the corrected clock, the price moved exactly one adverse tick before the waiting order finished in 85.9% of cases. Crossing saved about −0.002 tick in that group. No move occurred in 7.7% and crossing saved −0.83. A run of at least two ticks occurred in 6.4% and crossing saved +0.66. A model needs to distinguish paths with **different final execution costs**. Across all development parents B1 tied B0 on approximately 95.54%, won on 2.82% and lost on 1.64%. See [Beyond B1, §§3 and 9](BEYOND_B1_2026-12-14.md).

**Replay clock.** Joining on receipt time used to place the simulated order ahead of orders already accepted at the exchange. Correcting queue order raised development B1 cost from 0.0246 to about 0.0361 tick and B0 from 0.0364 to 0.0461. Use only data received by the decision timestamp. Use engine time to sequence matching and apply explicit outbound latency. Prefer the corrected estimates throughout.

### Prior registered read

The [hold registration](PREREG_HOLD_2026-12-14.md) and [reported results, §10](BEYOND_B1_2026-12-14.md) cover 13 sessions, 43,264 matched 1k parents, a 30-minute allowance, the exchange clock and 1 ms latency. These are quoted historical results. This study did not reopen the test data. At review time the report was untracked and its stated `EXEC-BEYOND-*` trial entries were absent. Reconcile the audit trail from existing records before treating it as independently reproduced.

| Rule | Cost minus B1 in ticks, 95% day interval | Cost ≥2 ticks | Median completion | Historical verdict |
|---|---:|---:|---:|---|
| B0 | +0.0087 [0.0063, 0.0110] | 0.22% | 14.1 s | More expensive on 13/13 days |
| B1 | 0 | 0.36% | 18.0 s | Reference |
| H1 | −0.0023 [−0.0049, +0.0008] | 1.30% | 18.7 s | Failed |
| H2 | −0.0020 [−0.0057, +0.0020] | 1.75% | 22.0 s | Failed |

Reported rounded means were 0.0422 for B0 and 0.0336 for B1. The half-cost target was 0.0211. H1 saved 0.0104 tick in ZF but cost an extra 0.0078 in UB. The two days around the same FOMC decision also reversed its sign. Fresh saved 0.0069 tick versus B1 in a descriptive comparison only. The hold rule had been selected from a broad development search. Reusing the 13 days to promote another variant would overstate the evidence.

### Earlier entry study on all 17 development days

Each size had 56,576 matched parents, one buy and sell per minute per root at 416 times per session. RK is the central replay with calibrated additional fill credit at isolated quotes. Treat it as model-dependent. The stricter prints-only variant appears below. All time columns here are means.

| 1k, 30 minutes | Mean ticks | Cut vs B0 | Cost ≥2 ticks | Mean seconds |
|---|---:|---:|---:|---:|
| B0 | 0.04614 | — | 0.226% | 28.0 |
| B1 | 0.03616 | 21.6% | 0.419% | 31.9 |
| Fresh | 0.03149 | 31.8% | 0.445% | 41.7 |
| Balanced | 0.03208 | 30.5% | 0.431% | 37.6 |
| Split | 0.02945 | 36.2% | 0.509% | 38.8 |
| Hold with 50 ms grace and 40% front threshold | 0.02327 | 49.6% | 2.091% | 44.8 |

That **49.6%** result carried five times B1's two-tick loss frequency. The historical test report implies roughly 25% versus B0 for this descriptive variant. It was never a confirmed half-cost strategy.

- Balanced saved 0.00408 tick per parent [0.00137, 0.00678] versus B1, about USD 0.91 using simulated contract counts. Split saved 0.00671 [0.00422, 0.00918], about USD 1.48. Split added about nine two-tick losses per 10,000 orders. Its incremental saving versus Fresh was 0.00204 [−0.00076, +0.00473].
- For Balanced and Split respectively, savings versus B1 were 0.00346 and 0.00608 at 2.5k, then 0.00258 and 0.00518 at 5k. The 5k Balanced interval included zero. Replaying with shifted arrivals, no stop and prints-only passive fills gave 0.00242 and 0.00443 at five minutes, then 0.00440 and 0.00718 at 30 minutes. Several assumptions changed together.
- With loss defined as mean plus 0.05 times mean cost in the worst 5%, minimum savings over six scenarios were +0.00082 for Balanced and −0.00232 for Split. At weight 0.10 both lost. Under the project’s zero-fee assumption, Balanced's development saving would disappear at a waiting cost of 0.00072 tick per extra second, or separately at an incremental aggressive fee of about USD 1.99 per contract.
- A sensitivity exercise gave more weight to orders aligned with the next minute's nonzero mid move. At 60% alignment, Balanced and Split saved −0.00107 and +0.00093 versus B1. This is an ex-post scenario. The future move cannot be a feature.
- Exact minimization over up to three contiguous imbalance bands selecting B0, B1, Fresh or H1 gave 41.2% in sample at 1k, or 44.5% with contract-specific cutoffs. Refitting daily using earlier days only gave 32.1% and 28.1% on the last 12 days. For 2.5k and 5k the common-cutoff figures fell to 26.4% and 24.4%. Further tuning of those two boundaries has low priority.

The rules were designed after examining the development days. All intervals in this document describe sampling variation for the displayed comparison. They do not remove model selection bias.

### Prior negative results worth retaining

| Earlier work | Implication for a new design |
|---|---|
| [L3 features](beat_b1/l3_signals.md) on six early days | ZN/ZF next-clearance AUC was 0.851/0.811 using imbalance, 0.853/0.815 with 16 touch features plus 43 L3 features in logistic regression, and 0.850/0.814 with boosted trees. Even the richer logistic model reached only 0.695/0.689 for adverse clearance without reversion for five seconds. These are different labels and sampling times from §3. |
| [Cross-contract study](math/conditioning.md) and [cross-market execution](beat_b1/cross_market.md) | After own-book history, cross-market signals added roughly 0.010–0.015 AUC to an actionable near-term clearance label in high-imbalance states. Incremental execution value remained uncertain. |
| [Selective crossing](BEYOND_B1_2026-12-14.md) | The queue-aware fitted rule saved −0.0001 [−0.0004, +0.0002] versus B1 despite a hindsight ceiling of +0.0173. [The historical script](../scripts/select_cross.py) uses whole-session depth medians. Replace these with past-only estimates and audit equal engine timestamps against feed receipt before reusing it. |
| [Dynamic programming](mdp/REPORT.md) and [aggregation](BRAINSTORM_2026-12-12.md) | On the older clock the 18,144-state ZN/ZF study cut cost 20.4% for value iteration and 21.3% for one policy-improvement step, versus 21.9% for B1. The cross-validated aggregate ultimately chose B1. |
| [Time left](TIME_LEFT_2026-12-13.md) | At a 30-second allowance, 1k and 2.5k pooled, B0/B1/staged crossing cost 0.1680/0.1775/0.1638 tick on the old clock. The existing [time-left registration](PREREG_TIME_LEFT_2026-12-13.md) governs its own future read. Keep the 45- and 20-second schedule unchanged there. |

## 3. New experiments with trees, neural networks and volatility

### Design

The experiment uses locally cached data only. The first five development sessions initialize the policy. Three subsequent four-day blocks are scored using models fitted before each block. Training expands from 5 to 9 to 13 days. The second-stage model trains on forward forecasts from earlier blocks, starting with forecasts for days 3–5 made using days 1–2. The 12 scored sessions, November 5–20, contain **39,936 small parents** per arrival schedule and **8,064 large parents**. All remain development data. The replay calibration and earlier rule design used this development period.

- **Information set.** At UTC time `t`, use only records with `ts_recv ≤ t`. Features include own depth share, log depth on each side, spread, age of the last received top, and 60-second realized volatility from one-second mid changes. Add four contract indicators. For each of 250 ms, 2 s, 10 s and 60 s, add prior depth share, side-signed mid change, quote activity, volume, signed trade imbalance and signed aggressive flow relative to depth. These are 34 features. No full-day normalization. The quote and trade caches use receipt times.
- **Labels.** Starting at `t + 1 ms`, collapse identical receipt times to their final quote. For event horizons, use successive changes in the bid observed in a one-tick-wide book, equivalent to mid changes in that state. Predict net adverse direction from the origin after 1, 3 or 5 such changes. Skip wide origins, zero net changes and incomplete horizons after 300 seconds for that label. Coverage was 99.4%, 98.3% and 96.8%. Separately predict a strictly adverse mid change at ten seconds, counting flat as negative. All parents remain in execution scoring. These are received-price forecasts, with separate exchange-clock execution outcomes.
- **Models.** Compare four logistic specifications, histogram gradient boosting, a two-hidden-layer MLP (24 and 12 units), and a small jointly trained attention network. The latter uses the current state to query four overlapping lookback summaries with one trainable head and a masked four-output loss. It is a limited test of attention. Full TLOB, DeepLOB, GRU, Mamba and reinforcement learning remain untested here. Single initializations and fixed training budgets limit model comparisons.

### Forecast results

Higher AUC means better ranking. Lower Brier score means lower mean squared probability error. The imbalance-only logistic classifier here is a forecast baseline separate from the B0 execution algorithm.

| Model | Next change AUC | Third AUC | Fifth AUC | Adverse at 10 s AUC | 10 s Brier |
|---|---:|---:|---:|---:|---:|
| Imbalance alone | .758 | .725 | .703 | .741 | .09650 |
| Imbalance + trailing volatility | .758 | .725 | .703 | .767 | .09498 |
| Six current features + contract | .758 | .725 | .703 | .776 | .09436 |
| Full logistic | .758 | .724 | .702 | .782 | .09373 |
| Boosted trees | .757 | .724 | .702 | .781 | .09371 |
| MLP | .753 | .718 | .696 | .761 | .09614 |
| One-head attention | .758 | .725 | .703 | .783 | .09350 |

**Where the improvement came from.** Of 19,968 paired instants, 4,823 ended with a changed mid at ten seconds. As a diagnostic, sum the two side-specific adverse scores to rank any net change. AUC rose from .616 for imbalance to .677 with volatility alone added, .706 for full logistic and .702 for attention. On the subset that moved, ranking up versus down using the buy score divided by the sum gave .867, .870, .871 and .878 respectively. This subset is unknowable at decision time. The sums are ranking scores and need not be calibrated probabilities.

Attention's ten-second Brier improvement over imbalance was 0.00300 [0.00228, 0.00376]. For one, three and five changes the corresponding improvements were only 0.00010, 0.00027 and 0.00010, with all three intervals crossing zero. Volatility alone recovered about half the ten-second Brier gain. With mirrored buy/sell labels, an additive unsigned volatility term has little ability to distinguish event direction. Interactions and time-to-event models deserve a separate test.

### Did the forecasts improve execution?

For each parent, select one **complete** replay path at arrival. The available actions are B1, Fresh and H1. A direct model estimates the paired final cost difference of each alternative versus B1. A forecast-based model first estimates the four probabilities above. A ridge regression then maps the probabilities and their squared deviations from 0.5 to paired final cost differences. Its training inputs are earlier forward forecasts. Choose the lowest predicted cost, including zero incremental cost for B1. No action can cherry-pick fills from different paths. B0 is a matched benchmark only.

| 1k, 30 minutes, same 12 days | Cost in ticks | Cut vs B0 | Cost ≥2 ticks | Mean seconds | Saving vs B1 in shifted prints-only replay, ticks |
|---|---:|---:|---:|---:|---:|
| B0 | .04495 | — | .220% | 30.3 | unavailable |
| B1 | .03620 | 19.5% | .383% | 34.1 | 0 |
| Fresh | .03202 | 28.8% | .406% | 44.7 | .00623 |
| Balanced | .03305 | 26.5% | .393% | 40.5 | .00382 |
| Split | .03097 | 31.1% | .473% | 41.7 | .00635 |
| Direct ridge | .03005 | 33.1% | .801% | 40.3 | .00653 |
| Direct boosted trees | .03013 | 33.0% | .809% | 40.9 | .00923 |
| Imbalance forecasts → ridge | .03046 | 32.2% | .856% | 40.5 | .00756 |
| Imbalance + volatility → ridge | .03004 | 33.2% | .821% | 40.9 | .00792 |
| Full logistic → ridge | .02954 | 34.3% | .916% | 41.4 | .00857 |
| **Boosted forecasts → ridge** | **.02930** | **34.8%** | **.911%** | 41.2 | .00816 |
| MLP → ridge | .03042 | 32.3% | .866% | 40.7 | .00711 |
| Attention → ridge | .03035 | 32.5% | .906% | 41.5 | .00771 |
| **Full logistic → ridge, B1/Fresh only** | **.03117** | **30.7%** | **.401%** | 42.8 | .00591 |

For learned policies, the final column applies the model trained on earlier RK days to the same development dates with new random arrival times, stops disabled and only printed passive fills. Each saving uses that column's own B1. The prints-only B0 is missing. Results exclude incremental inference delay and fees. The fixed policies in this table had already been studied on the full 17 days. Compare percentages within a table.

**Three conclusions for model selection**

1. The lowest learned mean came from boosted forecasts. They saved 0.00690 tick versus B1 [0.00391, 0.01016], but the improvement over Split was 0.00167 [−0.00059, +0.00359] and over imbalance forecasts was 0.00117 [−0.00085, +0.00335]. The model chose H1 on 57.9% of orders and Fresh on the rest. It added roughly **53 two-tick losses per 10,000 parents** versus B1. H1 already failed its registered read.
2. After seeing this dependence, I removed H1 from every learned small-order policy and refit. **Full logistic → ridge choosing only B1 or Fresh** is the most useful lower-risk follow-up. It picked Fresh 82.2% of the time. It saved 0.00502 tick versus B1 [0.00056, 0.00918] with 8.7 extra seconds on average. Its incremental gain over unconditional Fresh was just 0.00085 [−0.00095, +0.00260]. On shifted prints-only arrivals it lost 0.00032 to Fresh. Treat it as exploratory. Retain the simple comparator.
3. For this restricted logistic policy the saving versus B1 was .00626 below 1.5 ticks of trailing realized volatility and .00376 above or at that threshold. For the unrestricted boosted forecast policy it was .00864 and .00511. The split uses 20,232 and 19,704 orders. It is descriptive and mixes contracts and times of day. Test within-root volatility ranks and an explicit remaining-time interaction before adopting a cutoff.

The 50% line on this slice is **0.02248 tick**. The boosted policy missed by .00682 [.00254, .01147]. The restricted logistic policy missed by .00870 [.00580, .01211]. No small-order model in this screen reached the target.

## 4. Large parents need a different optimization

### What the earlier capacity and slicing work showed

The desk description in [the prior improvement plan](IMPROVEMENT_TESTS.md) says the large parent is displayed passively in full. The owner also wants a comparison to B0. Keep both denominators. The available corrected-clock large replay lacks a matched B0. **Every large-order percentage below uses a same-scenario, full-display passive control.**

| Parent | Median lots / own best depth | Larger than own best | Over 20% of next five minutes' opposite prints | Larger than all such prints |
|---|---:|---:|---:|---:|
| 10k | .15 | 4.6% | 3.6% | 0.4% |
| 25k | .37 | 12.4% | 19.4% | 1.1% |
| 50k | .73 | 33.9% | 50.6% | 3.6% |

The 17-day capacity study has 11,424 parents per size. At 50k, 70.6% of ZF parents exceeded the own-side touch, versus 12.6% in ZN. The corresponding median ratios were 1.32 and .47. The future print measure includes all prices and only identified opposing aggressors. It is an ex-post capacity diagnostic. A passive order normally captures only a fraction of this volume. A fixed dollar size is a poor proxy for urgency or liquidity.

**Accounting issue.** The original [Sim._join](../src/ustexec/sim.py) compares the initial child quantity to the parent's post-fill residual. In a synthetic 20-lot parent with a 10-lot marketable slice, filling the entire slice could immediately rest another 10 at a still-marketable price. For a 30-lot parent with a 10-lot slice and a four-lot fill, the six-lot child residual could disappear from the queue. The [isolated audit](../scripts/large_cap_dev.py) rests only the remaining child quantity and waits for a new decision with latency after a complete child fill. The original engine is unchanged. Full-display results matched order for order. The preliminary 10k and 25k results still need a corrected run. The original 5k cap saved 14.9% and 34.8% respectively against full display, before this repair.

**Audited 50k parents.** Each completed slice rejoins at the back. All arms use B1-style following, no private stop, 1 ms delay and a five-minute timeout. The timeout triggers a final sweep. It does not guarantee completion at exactly five minutes. Both scenarios restrict trade-through credit to the front of the queue and cap it at printed size. RK allows extra modeled isolated-quote fills. The prints-only case can leave the full parent artificially stranded. The stress column removes better subsequent passive prices by repricing those improvements at the first passive fill price, holding the full-display reference unchanged. It is a one-sided sensitivity test, with no estimated probability.

| 17 development days | Cost in ticks | Cut vs full | Mean seconds | Timeout | Cost ≥2 ticks | Cut under price stress |
|---|---:|---:|---:|---:|---:|---:|
| RK full | .14947 | — | 57.7 | 1.83% | 1.44% | — |
| RK 10k cap | .07856 | 47.4% | 108.1 | 6.99% | 2.07% | −42.3% |
| RK 5k cap | .07754 | 48.1% | 147.2 | 14.36% | 2.93% | −80.7% |
| Prints full | .28775 | — | 110.2 | 6.14% | 3.14% | — |
| Prints 10k cap | .11804 | 59.0% | 140.8 | 11.53% | 3.00% | 10.1% |
| Prints 5k cap | .10790 | 62.5% | 175.5 | 20.98% | 3.83% | −2.1% |

The 5k cap saved only .00102 tick [−.00817, +.00819] versus 10k in RK. It took 39 seconds longer and roughly doubled timeouts. The 10k cap saved .15392 tick against full in ZF and .02438 in ZN. To claim a 50% point estimate against B0 with .07856 cost requires a matched B0 mean of at least .15712 tick. The [older results](CONCLUSIONS_2026-12-13.md) and [follow study](FOLLOW_2026-12-13.md) also show reversals across fill assumptions. Do not borrow a denominator from them.

### New learned choice of display cap

The 50k models decide **once at arrival** among full, 10k and 5k. They use the same 34 features as the small-order study. The direct ridge adds squared imbalance. One tree fits an illustrative 50/50 average of RK and stressed costs. All choices are frozen before rescoring in other scenarios. This is a preliminary test of cap selection. A policy adapting to remaining quantity within the parent is still to be built.

| Last 12 development days, 8,064 parents | RK ticks | Cut vs full | Mean seconds | Timeout | Cost ≥2 ticks | Stressed RK cut vs full | Prints cut vs full |
|---|---:|---:|---:|---:|---:|---:|---:|
| Full | .14349 | — | 60.5 | 2.22% | 1.36% | — | — |
| 10k cap | .07740 | 46.1% | 112.9 | 8.23% | 1.91% | −42.8% | 57.2% |
| 5k cap | .07953 | 44.6% | 152.6 | 16.67% | 2.85% | −82.3% | 59.7% |
| Direct ridge | .07198 | 49.8% | 128.5 | 10.58% | 2.37% | −59.7% | 60.3% |
| Direct boosted trees | .07507 | 47.7% | 132.3 | 11.27% | 2.48% | −63.0% | 60.1% |
| Stress-weighted trees | .09134 | 36.3% | 84.8 | 4.03% | 1.65% | −20.2% | 38.9% |

**The apparent 49.8% is fragile.** Ridge's incremental saving versus the fixed 10k cap was .00542 tick [−.00106, +.01201]. Its loss under the stress was .02420 tick relative to that same cap. Under linear interpolation between the two price scenarios, moving about 18% of the way from RK to the stress scenario erases the incremental ridge advantage (0.00542 / (0.00542 + 0.02420)). This is a break-even sensitivity, with no claim about actual impact. Using the same 1.5-tick trailing volatility split, the 5k cap saved .00985 tick versus 10k in the higher-volatility group and lost .01396 in the lower group. Root, volatility, trade volume and queue length need to be disentangled.

The stress-weighted trees gave up .01394 tick versus the 10k cap in central RK but cut timeouts from 8.23% to 4.03%. **Keep the 10k cap as the fixed control** and test learned progress management against it. There is no evidence here for a universally optimal slice or a verified 50% large-order saving versus B0.

## 5. What the literature suggests testing

I searched for Treasury futures evidence, market-by-order forecasting, queue value, fill-time models, price impact and sequential execution through 14 December 2026. This is a targeted review of public primary sources, including recent preprints. The Treasury studies supply market context. The other markets supply hypotheses and methods. I found no paper establishing a 50% reduction against this B0 with the same exchange clock, compulsory completion, queue accounting and parent mix.

### Ideas with direct Treasury relevance

| Evidence | Concrete experiment for this repo |
|---|---|
| [CFTC staff study of large ten-year futures orders](https://www.cftc.gov/sites/default/files/2020-07/Paper_largeorders_cover_ada.pdf) relates cost and risk to size and inferred urgency using regulatory data. | Estimate separate cost versus completion-time curves by parent-to-depth ratio, remaining time and root. Compare strategies at similar completion rates. Use actual order instructions for urgency when available. |
| [Federal Reserve analysis of Treasury order flow](https://www.federalreserve.gov/econres/notes/feds-notes/order-flow-imbalances-and-amplification-of-price-movements-evidence-from-u-s-treasury-markets-20251103.html) compares April 2025 episodes with similarly poor liquidity and different directional flow. [Fed research on ten-year futures in March 2020](https://www.federalreserve.gov/econres/feds/files/2025038pap.pdf) examines a shift in liquidity provision under stress. | Interact signed prints, low depth and realized volatility. Distinguish fast replenishment from one-sided depletion. Evaluate stressed minutes separately. These studies cannot establish millisecond profit. |
| [CME's MBO documentation](https://www.cmegroup.com/articles/faqs/market-by-order-mbo.html) distinguishes order identity and priority after modifications or refreshes. [CME's roll guide](https://www.cmegroup.com/trading/paceoftheroll/user-guide.html) describes the transfer of Treasury liquidity across expiries. | Verify which fields the normalized feed preserves. Use queue-age features only where priority can be reconstructed. Analyze front/next depth migration, calendar-spread activity where available, roll days and stale quotes. Give no fill credit to unobserved implied orders. |

### Forecasts, trees and sequence models

| Evidence and limitation | Specific model or test |
|---|---|
| [Kolm, Turiel and Westray](https://onlinelibrary.wiley.com/doi/10.1111/mafi.12413) use stationary order-flow information across 115 Nasdaq stocks. [Capponi and Yu](https://www.shihaoyu.org/research/papers/ml-microstructure.pdf) find value in interactions and longer message histories with boosted trees. These are price-forecasting results. | Use flow by level for bids and asks at L1–5, standardized by trailing depth. Separate adds, cancels and executions. Compare 1, 25 and 100 events to fixed-time windows on the **same execution labels**. Try regularized shallow trees before deeper encoders. |
| [Zhang, Lim and Zohren](https://arxiv.org/abs/2102.08811) examine individual messages alongside book snapshots. [DeepLOB](https://arxiv.org/abs/1808.03668) combines spatial convolutions with recurrent history on equities. | Use two inputs. One processes the queue and signed individual messages. A second processes depth and changes across price levels. Combine only after separate scoring and repeat with each input omitted. Test event order by shuffling past messages within windows. |
| [Berti and Kasneci's TLOB](https://arxiv.org/abs/2502.15757) compares attention across time and features with a competitive MLP. [Hedges, 2026 preprint](https://arxiv.org/abs/2606.25986) shows measured inference latency can reorder benchmark models. | Compare a small temporal convolution, GRU, MLP mixer and causal Transformer on identical snapshots and event streams. Use relative price levels, elapsed receipt time, event type and queue rank. Train at equal feature budgets and report batch-one latency. A full event-sequence test remains open. |
| [Briola, Bartolucci and Aste](https://arxiv.org/abs/2403.09267) find that forecasting accuracy and usable trading signals can diverge across equity microstructures. | Measure the fraction of predictions that change an order, actual incremental fills, net completed cost and days won. Evaluate at trigger times, including immediately before a lost queue, rather than relying solely on random arrivals. |

### Fill time and adverse selection

| Evidence and limitation | Specific model or test |
|---|---|
| [Moallemi and Yuan](https://business.columbia.edu/faculty/research/model-queue-position-valuation-limit-order-book) distinguish selection at a fill from the future value of retaining priority. [Wu et al.](https://arxiv.org/abs/1901.08938) model queue size and event history together on Bund and DAX futures. | Estimate the value of retaining the current queue versus joining at the back. Compare empirical hazards with a queue-reactive Hawkes model for trades, additions and cancellations. Validate its waiting times, refill distribution and queue depletion rates by state. |
| [Maglaras, Moallemi and Wang](https://business.columbia.edu/sites/default/files-efs/citation_file_upload/deep-lob-2021.pdf) estimate fill-time distributions with a recurrent network. [Arroyo et al.](https://arxiv.org/abs/2306.05479) use convolutional attention and a monotone survival decoder. | Start with a discrete-time hazard model. Estimate the probability of first fill, 50% fill and completion by horizon, conditional on the child still resting. Compare calibration with a GRU and a monotone survival Transformer. Distinguish censored observation from zero executed volume. |
| [Cheung et al., December 2026 preprint](https://arxiv.org/pdf/2612.12087) compare GRU, Transformer, a hybrid and Mamba for competing fill risks on 12 Nasdaq stocks. Their execution exercise permits a 60% realized fill-rate floor. | Jointly estimate timing and adverse/favorable outcomes. A streaming state-space model such as Mamba is worth benchmarking if state updates fit the latency budget. The policy here must charge every remaining lot at its actual completion price. A good markout on selected fills can coexist with very expensive completion. |

### Large orders, impact and control

| Evidence and limitation | Specific model or test |
|---|---|
| [Barzykin et al., 2026 preprint](https://arxiv.org/abs/2607.28323) model the trade-off between passive impact and fill intensity. [Hafsi, Lillo and Szymanski, 2026 preprint](https://arxiv.org/abs/2610.38442) relate price response to signed and queue-weighted flow. | Estimate the response after an unusually large displayed addition, stratifying by depth, volatility, existing flow and time of day. Compare replenishment, cancellations ahead/behind, price and recovery with matched pre-event states. Use the estimates as scenario ranges because posting is endogenous. |
| [Linna et al., 2026 preprint](https://arxiv.org/abs/2609.16930) perturb books to measure a forecaster's implied impact. [LOB-Impact, 2026 preprint](https://arxiv.org/abs/2610.27100) compares visible and blind injections and reports missing impact relaxation in its tested generators. | Overlay visible versus mechanically matched blind orders in a separate simulator. Test impact size, response speed and decay after completion. These predictions describe scenario sensitivity. Causal identification requires stronger evidence. Reject generators that cannot reproduce relevant recovery behavior. |
| [Cheridito and Weiss](https://arxiv.org/abs/2507.06345) learn market/limit allocation and [Espana et al.](https://arxiv.org/abs/2511.15262) train a Double DQN in a queue-reactive simulator. Their gains are simulation-specific. | Begin with one decision at the first reprice and a short receding-horizon controller for large parents. Only then try limited-action fitted Q iteration or Double DQN, with B1 fallback in sparse states and evaluation in a second simulator. Check whether the policy exploits unrealistic refill or cancellation logic. |

## 6. Implementation backlog for Claude

### P0 · Protect the comparison before fitting more models

1. Create a separate research version of the child accounting fix. Mirror buys and sells. Test partial marketable fills, multiple prints per event, cancel-in-flight, deadline versus pending replacements, depleted depth and child replenishment after a full fill. Conserve parent quantity and cash. A print may be used once per simulated path. A new child must earn a new queue position. Verify unchanged control paths.
2. Store a real as-of arrival snapshot and the first actionable event separately. The existing simulator starts at the first complete event received at or after arrival and uses its weighted mid. That common reference cancels in a same-order cost difference but still affects absolute costs, percentage cuts and tail classifications. Recalculate all arms together when changing it.
3. Split feed, model computation, order transmission and cancellation latency. For a fixed timer, mask all events still in flight. Stress measured batch-one p50/p99 computation on top of outbound delay. Recheck 0.5, 1, 2, 5 and 10 ms. For hard deadlines report residual lots at the exact deadline and late completion cost.
4. Keep conservative FIFO from MBO, no hidden-size credit and no passive trade-through credit beyond eligible printed lots. Show RK separately. Stress cancellations ahead giving no priority improvement. Calibrate any extra fill assumptions on earlier days only. Keep a separate ZT allocation study.
5. Use an authorized, matching B0 output for each cell. If unavailable, mark the cell missing. Do not infer private settings or reuse a different size, clock, stop, latency or time limit. Compare 10k, 25k and 50k first in ZF and ZN, then ZB and UB. Reconcile prior trial IDs from records without rereading the spent days.

### P1 · Small orders and the first reprice

**Experiment A — time available to wait.** Retain Balanced as the initial simple candidate against B1. Use Fresh, Split and the restricted logistic policy as challengers. Include an unconditional wait whose duration distribution comes exclusively from training days, matched by root and time of day. A prior blind-wait placebo cost .0012 extra tick versus B1. Repeat under matched latency. Report queue ahead at actual order arrival, cumulative unfilled lot-seconds, opportunity cost of waiting and fills by source.

**Experiment B — paired continuation costs.** At the first decision where the opposite touch is two ticks from the resting order, clone *the complete current state*, including outstanding cancels, priority, partial fills and remaining time. Replay three alternatives independently under common market events.

1. Immediately follow the best price as B1 would.
2. Retain priority until return, a second adverse move or a fixed time budget, then resume B1.
3. Where authorized by the research specification, simulate a bounded marketable limit on part of the residual and return the rest to the same continuation policy.

Train on `D(a) = final parent cost under action a − final parent cost under B1`. Use only information present at the branch. For each action estimate mean D, the probability of a material loss and a high conditional cost quantile. Include no-change cases. Weight the final result over **all** parents, with zero difference for those that never reach the branch. Change only one decision initially so a model can be judged against a clear baseline.

**Estimate upside before training.** For each triggered parent take the best realized alternative, including B1, as an infeasible upper bound. If the average upper bound cannot close the remaining gap, stop treating this action as a standalone route to 50%. For example, on the 12-day restricted logistic result a gap of .00870 tick requires .435 tick net saved per affected parent at a 2% trigger rate. Use that arithmetic only for a branch actually added to that base policy. Recompute the bound on matched paths before combining changes.

**Experiment C — competing events.** At active queue decisions, estimate the next event from a set of mutually exclusive outcomes such as partial fill, full fill, price return, second adverse move and deadline. Handle simultaneous events using the verified exchange ordering. After partial fills update remaining size and queue state. Fit simple empirical rates, regularized logistic hazards and boosted hazards first. Compare calibration by remaining time, root and queue fraction. Add a separate post-fill markout head and a terminal cost head. For observed cancellations distinguish a policy action from independent censoring.

**Feature groups to test one at a time**

- Fraction ahead, lots ahead divided by recent opposing printed speed, and expected time saved by keeping priority. Include uncertainty when print rate approaches zero.
- Fraction of recent depletion caused by trades versus cancellations, age of the front orders, concentration, refill half-life, and lots added *behind* us. Validate that an event counted as replenishment has genuinely arrived before the decision.
- Signed flow and book pressure over event and clock time, relative depth across L1–5, microprice displacement, quote staleness and recent spread reopening. Compare the same net flow arriving in one burst with many small events.
- Contract-specific trailing volatility percentile, directional volume persistence, liquidity recovery, time left, scheduled event windows known in advance and roll phase. Use only the as-of cross-contract state, with explicit staleness masks.
- Parent size relative to expected attainable volume, remaining risk inventory and an authorized indication of urgency. Do not manufacture a live alpha signal from subsequent prices.

**Sequence model design.** If paired labels show material headroom, begin with a 64-event trailing window and compare 256 events on training folds only. Use two to four small causal blocks, time-since-event inputs, side-relative price and size normalization, and explicit padding masks. Pretrain by predicting the next event type, time and size on earlier development days only. Freeze the encoder for the first cost comparison. Give trees the same information through lagged summaries. Require a gain over the strongest matched simple model at equal end-to-end latency. This design is proposed and untested.

### P2 · Large orders and completion risk

1. At every child completion or progress checkpoint estimate the distribution of **attainable passive quantity before the deadline**, conditional on the candidate display size and priority. Realized future tape volume is a label only. Benchmark with historical quantiles by root, hour and queue fraction, then fit quantile trees. Check empirical coverage of the lower quantile.
2. Define a progress deficit as `max(0, remaining lots − lower predictive quantile of attainable passive lots)`. The quantile is a research risk choice. Compare keeping current priority, replenishing a depth-capped child, and covering part of the deficit with a bounded aggressive order. Re-estimate after actual fills. Avoid automatically canceling the front of a valuable queue.
3. Compare equal time slices, participation scheduling using only observed volume, full display, fixed caps, and the adaptive schedule at 2, 5, 10 and 30 minutes. Separate benefit from simply taking longer. Measure tail cost, timeouts, residual lots, participation and price drift after each child.
4. Fit a simple impact response to matched observed large additions and stress the response up to the break-even point. Use independent scenarios for lost queue priority, competitor response, slower replenishment and no favorable later passive repricing. Report which assumptions reverse the ranking. Do not use the arbitrary 50/50 scenario mix as a calibrated probability.
5. Progress to reinforcement learning only if simulated market responses pass independent checks. Penalize residual inventory, price drift and tail risk, charge every terminal lot, restrict actions to supported states and evaluate under altered queue and reaction models. Compare against a short-horizon optimizer using the same information.

### P3 · Decide what counts as success

Use the zero-fee research convention. For a completed parent let `C = side × (fill VWAP − arrival weighted mid)` in ticks, with buy +1 and sell −1. Include all partial fills and the final residual. Separately report conventional mid shortfall and dollar totals weighted by contracts and dollars per tick. Predefine the order mix before aggregating. Never average per-order percentage cuts or add percentages from different baselines.

- **Mean reduction** is `1 − mean(C_candidate) / mean(C_B0)` on matched parents. For zero, negative or near-zero mean B0, report absolute differences.
- **Half-cost test** uses `G = mean(C_candidate − 0.5 × C_B0)`. Require the upper end of a paired day-level 95% interval below zero on genuinely fresh sessions to claim a reduction over 50%. Report an estimate close to 50% separately from evidence that it clears the hurdle.
- **Suggested small-order constraints** are a positive lower confidence bound on savings versus B1, an upper bound on added two-tick losses no greater than 0.05 percentage point, mean additional time no greater than 10 seconds and positive savings in strict simulation. These thresholds are research proposals and need desk review. Freeze separately appropriate large-order limits for timeout quantity, mean completion time and tail cost.
- Report P99, worst 5% mean cost, two-tick loss frequency, active share, time at risk, cost by root/size/deadline, and shifts by event day and roll. For descriptive intervals above, resample paired whole days 4,000 times with seed 0. Daily clustering matters because sides, instruments and overlapping paths share events. Twelve evaluation days give limited precision. Forecast and route comparisons are exploratory and unadjusted for multiple searches.
- Preserve [PLAN §3](PLAN.md). Development is the 17 sessions in 2026-10-29 through 2026-11-21, last session November 20. The 13 sessions from November 23 through December 11 have already been used. Do not reopen them for this work. Respect the existing [time-left registration](PREREG_TIME_LEFT_2026-12-13.md). Freeze hypotheses, code versions, primary candidates, applicable dates, minimum meaningful effect, risk limits and multiple-testing adjustment before any independent read. Use only approved data. No automatic download or purchase.
- If permitted in the future, anonymized aggregates by root, urgency, actual feed latency, parent information and arrival depth would help weight these estimates. Avoid comparing two simultaneous halves of one same-side order that compete for priority. Any future evaluation involving real orders belongs to the desk. Eligible natural netting must be reported separately from algorithmic savings. Never offset the synthetic mirrored parents in this experiment.

## 7. Reproduction and research boundaries

Run from the repository root with the locked Python 3.15 environment. The new scripts use existing local development caches and paired parent outputs. They do not load trading settings. If an input is missing, report it and stop that experiment. The new scripts do not regenerate any registered test output.

```sh
uv run --locked python scripts/execution_features_dev.py
uv run --locked python scripts/execution_models_dev.py
uv run --locked python -m pytest -q
uv run --locked ruff check
uv run --locked ruff format --check
uv run --locked mypy --strict src scripts/execution_features_dev.py scripts/execution_models_dev.py scripts/window_attention.py tests/test_execution_features_dev.py tests/test_execution_models_dev.py tests/test_window_attention.py
```

- [Feature and outcome construction](../scripts/execution_features_dev.py), [forward fitting and policy evaluation](../scripts/execution_models_dev.py), [attention network](../scripts/window_attention.py). Forecasts use fixed budgets. Trees use histogram boosting with shallow leaves. The MLP has 12 epochs, attention has 10, and each uses seed 42. The cost regressions standardize on earlier training rows. Full settings are in code.
- [Prefix and label tests](../tests/test_execution_features_dev.py), [fold and outcome perturbations](../tests/test_execution_models_dev.py), [attention gradient check](../tests/test_window_attention.py) and [child accounting tests](../tests/test_large_cap_dev.py).
- Model outputs are `runs/model_dev/forecasts.csv`, `decomposition.csv` and `execution.csv`. In the execution output, saving is relative to B1 for 1k and the 10k cap for 50k. Percentage cut and half-cost gap use B0 for main 1k and full display for 50k. Missing B0 stays blank for prints-only 1k. The second and third action percentages refer to Fresh and H1, or cap10 and cap5.
- Earlier code includes [entry rules](../src/ustexec/entry.py), [entry analysis](../scripts/entry_analysis.py), [prints-only replay](../scripts/entry_stress.py), [three-band search](../scripts/half_cost_dev.py) and [capacity, slicing and isolated audit](../scripts/large_cap_dev.py). Earlier outputs live under `runs/entry_dev`, `runs/half_cost_dev.csv` and `runs/large_cap_dev`. The cap script has separate `capacity` and `audit` modes. Version output folders when changing logic to avoid reusing old replay files.
- [Trial ledger](trials.csv) contains `EXEC-ENTRY-*`, `EXEC-HALF-*` and `EXEC-MODEL-*`. All findings here are research results. No orders, broker settings, credentials, private desk cost numbers, new data or production changes are needed for this handoff.

**Decision for the next round.** Keep B1 as the small-order reference, compare the B1/Fresh logistic policy with unconditional Fresh and Balanced, and prioritize the first-reprice paired-cost experiment. For large orders, obtain the corrected matched B0 comparison and learn the attainable passive quantity before the deadline. Spend additional model complexity where it changes a completed parent outcome.

## 8. Gate by Claude (repository owner), 2026-12-14

Sections 1 to 7 are GPT-6.3 Astra's handoff, unchanged. This section records what was checked
before the work was committed.

- **Code.** `src/ustexec/entry.py`, the seven scripts and the six test files were read; `ruff`,
  `mypy --strict src`, `pytest` and the secrets scan pass with them in the tree.
- **Numbers reproduced by re-running the scripts** on the stored development replays: the entry
  table (cells RK1k and prints1800, every row to five decimals), the band search (RK_1k, R0_1k), the
  forecast and execution tables of section 3 and 4 (`runs/model_dev`). No test day is read by any
  of them.
- **The slice-accounting defect (section 4) is real and is now fixed in the engine**
  (`Sim._join`; test `test_marketable_slice_is_one_child_order`). With the fix and no patch, the
  audited replay of `scripts/large_cap_dev.py` is reproduced with 0 differing orders of 1,680 on
  each of two day-contract pairs, and rules that show the whole order (B0, B1, fresh300) are
  unchanged to the last digit on a development day. Every sliced result from before 2026-12-14 is
  superseded.
- **The criticism of `scripts/select_cross.py` is right**: two of its depth features are scaled by
  the whole session's median touch size. Its verdict was a failure (out-of-fold value about zero),
  and a look-ahead can only flatter a model, so the verdict stands; the script supports no
  positive claim.
- **What the handoff does not establish.** No rule reaches the 50% target on forward days. The
  learned and routed policies do not beat always using the fresh-level entry (+0.0009 tick,
  interval through zero). Every policy that routes to "hold at the front" leans on a rule that
  FAILED its registered read of the 13 test days (-0.0023 [-0.0049, +0.0008]; section 11 of
  `BEYOND_B1_2026-12-14.md`), so its development gain cannot be taken at face value. The display
  cap has no B0 control, one deadline (5 minutes) and no stop.
- **Taken up** in `STRATEGY_2026-12-14.md` (`scripts/playbook.py`): B0 and B1 with their stops
  as controls for large orders, deadlines from 10 s to 30 min, what to do when the market moves
  against the order, four fill worlds.
