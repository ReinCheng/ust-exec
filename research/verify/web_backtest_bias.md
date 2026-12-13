# Web check: can the passive-vs-crossing replay result be biased?

Date: 2026-12-12. Method: web search + reading sources. Every source has a URL.
Tags: **[read]** = page or paper text opened and read; **[abstract]** = only the abstract or index page was opened;
**[unverified]** = seen only in a search-result summary or behind a login/form; content not confirmed.

---

## 1. Verdict

1. **The lone-quote fill is the weakest assumption.** No vendor, paper or simulator I found treats it as a standard. The only one I found that fills in this case is the open-source hftbacktest L3 FIFO model. It fills every virtual bid priced at or above a newly added best ask, and its docs say the whole tool assumes "your order is small enough not to make any market impact". The historical seller posted passively into a 2-tick gap, given a book with no bid at P. Once your virtual bid is shown at P, that same order would be an aggressive hit. Whether that seller would have hit is not identified by the data. Because the large-order advantage disappears when these fills (15-27% of passive fills) are switched off, the **large-order result should be treated as unproven**. It rests entirely on a non-standard rule.
2. **Zero market impact of displayed size is the second bias, and it grows with order size relative to the queue.** Limit-order additions move prices. Cont-Kukanov-Stoikov (OFI includes limit adds; slope ∝ 1/depth), Eisler-Bouchaud-Kockelkoren (for large-tick stocks, limit-order impact is "similar (albeit somewhat smaller)" to market orders) and Hautsch-Huang all show this. Lu-Abergel say ignoring passive impact is realistic only "when the order size is small compared to the typical queue size". This flatters the passive rule for large orders. It also flatters the crossing rule, though: its takes never deplete the replayed book. The net effect on the comparison is ambiguous, but it is not zero.
3. **Random-direction parents flatter patience.** Passive fills in ZN/TY are strongly adverse (DeLise: about 0.45 ticks of drift after a fill; Lalor-Swishchuk: about 89% of ZN fills adverse). The other side of patience is that a passive order is *not* filled when price runs away. That cost is near zero on average when the parent direction is random, and positive when parents follow the move. I found no source that quantifies this exact bias. The direction is clear from Harris-Hasbrouck's precommitted-trader measure and Handa-Schwartz.
4. **Standard and accepted:** MBO-based exact FIFO queue position, joining the back of the queue, same-price fills after the queue ahead is gone, and trade-through fills (hftbacktest, Databento, retail simulators). A latency between decision and order arrival is also standard; it must cover the market-data delay too (Noble-Rosenbaum: without it a simulator "systematically overestimates fill rates").
5. **Size of the bias:** the lone-quote rule alone is enough to explain the whole large-order gap, as the switch-off test shows. The impact and arrival biases are unquantified but point mostly the same way for large orders. For small orders the result survives the switch-off test. It is still exposed to how adverse selection is counted (point 3), but it is the more credible half.
6. **CME-specific gap:** MBO does not carry implied orders ("Implied order book information is not sent in MBOFD format", CME). A level that looks empty in MBO may have held implied liquidity, so some "lone" states may not have been lone.

---

## 2. Findings by question

### Q1. Known biases of simulating passive fills on historical data, even with MBO

| Source | What it says | Direction |
|---|---|---|
| hftbacktest docs, Order Fill [read] https://hftbacktest.readthedocs.io/en/latest/order_fill.html | Replay cannot change the market: "no market impact is considered". "One of the most important assumptions is that your order is small enough not to make any market impact." A resting buy fills if "your order price >= the best ask price", if your price is above a sell trade, or if you are at the front of the queue when a sell trade prints at your price. Liquidity-taking orders fill at the best price whatever the size, which "may cause unrealistic fill simulations" for large orders. | Optimistic for large orders, on both the passive and the taking side |
| hftbacktest, Level-3 tutorial [read] https://hftbacktest.readthedocs.io/en/latest/tutorials/Level-3%20Backtesting.html | The L3 queue position comes straight from the order data. The CME MBO depth in the example "does not include implied orders". Direct queue information still has to be validated against live trading. | Flags implied orders and the need for live validation |
| hftbacktest, Probability Queue Models [read] https://hftbacktest.readthedocs.io/en/latest/tutorials/Probability%20Queue%20Models.html | You must "find the proper queue position modeling by comparing backtest and real trading results". | Calibrate against live |
| Databento blog, "Getting queue position from L2 and order book data" (2025-02-26) [read] https://databento.com/blog/getting-queue-position-from-l2-and-order-book-data | With MBO, cancels are found to be "mostly pulled from the back of the queue". The author says the L2 "market replay" features of the open-source and commercial platforms they have seen were all overly optimistic and underestimate adverse fills. | Optimistic (L2 platforms); MBO fixes the queue but not adverse selection |
| Danait, Zamora, Boier, "Same Book, Different Fills" (arXiv 2609.13597) [read] https://arxiv.org/html/2609.13597 | Holding L2 paths fixed and changing only where cancels sit (front vs back) changes passive completion by 7-8 pp and implementation shortfall (IS) by 0.4-1.0 bp. The best policy flips in 0.8-14% of comparisons, at a cost of 2.4-17 bp when it does. Their virtual marker "never diverts an execution or changes the background book", and they list market impact and latency as not modelled. | Queue-assumption risk (mostly removed by MBO) |
| Noble, Rosenbaum, Souilmi, "Bridging the Reality Gap in LOB Simulation" (arXiv 2603.24137; Jump/Dauphine/Polytechnique) [read] https://arxiv.org/html/2603.24137 | "A simulator that ignores the user's footprint overstates profits and understates risk." Without a latency-aware clock a simulator "systematically overestimates fill rates". In the queue-reactive model "passive impact notably is well reproduced" (child orders change queue sizes). Large-tick assets. | Optimistic |
| Balch et al., "How to Evaluate Trading Strategies: Single Agent Market Replay or Multiple Agent Interactive Simulation?" (arXiv 1906.12010) [read] https://ar5iv.labs.arxiv.org/html/1906.12010 | In replay, "the simulated market is not responsive to the experimental trading strategy". In replay, impact reverts to baseline; in interactive simulation the price settles at a new level. Tested market orders only. | Replay understates persistent impact |
| Lu & Abergel, "Order-book modelling and market making strategies" (arXiv 1806.05101) [read] https://ar5iv.labs.arxiv.org/html/1806.05101 | Ignoring passive impact is "realistic when the order size is small compared to the typical queue size". In their backtester the queue resets to the data after a virtual fill, so the trade is implicitly enlarged. Fills when a market order clears a whole level can be up to 20% of turnover. | Conditions where the no-impact assumption holds |
| Lo, MacKinlay, Zhang (2002), "Econometric models of limit-order executions", JFE 65 [abstract, via search] https://web.mit.edu/Alo/www/Papers/limit10.html | Hypothetical limit-order executions, built from first-passage times or from trade data, are "very poor proxies" for actual executions. | Counterfactual fills are unreliable |
| DeLise (2024), "The Negative Drift of a Limit Order Fill" (arXiv 2407.16527) [read] https://arxiv.org/html/2407.16527 | **TY futures**, 1-lot at the touch, fills from the TT live simulator. Average drift after a fill is about -0.45 ticks against the order (theory -0.48). P(fill given adverse move) = 0.99, P(fill without one) = 0.018. A third of orders are never filled. | Simulators that treat fills as random are optimistic |
| Lalor & Swishchuk, "Market Simulation under Adverse Selection" (arXiv 2409.12721) [read] https://arxiv.org/html/2409.12721v2 | TT-simulator fills in ES, NQ, CL and **ZN**: 199 of 224 ZN limit fills are adverse (about 89%), versus 66-83% in the others. Benchmark environments that ignore this "over-inflate" performance. They note ZN should have an even lower non-adverse fill probability because its queues are larger. | Optimistic |
| Retail replay simulators (NinjaTrader forum; Sierra Chart support) [unverified, search snippets only] e.g. https://forum.ninjatrader.com/forum/ninjatrader-7/platform-technical-support/26461-simulator-logics ; https://www.sierrachart.com/SupportBoard.php?ThreadID=17431 | NinjaTrader's default fills limits only when price trades through, and puts new orders at the back of a conservative queue. Sierra Chart's simulator reportedly ignores queue position. | Shows that "trade-through only" is a common conservative default |
| QB, "QB Simulator Performance" (2016-11) [unverified: abstract only, results behind a form] https://quantitativebrokers.com/whitepapers/2016-11a ; Almgren talk abstract [read] https://www.talks.cam.ac.uk/talk/index/48897/ | Since Nov 2013 QB sends a copy of each client order to its simulator (CME/Eurex/ICE futures) to check its assumptions against live executions. Almgren's rates-futures simulator covers pro-rata matching and implied liquidity. | Practice: shadow every live order |

**Summary for Q1.** With MBO, the queue-position bias is mostly gone. What remains is one-sided and favours passive: (a) no reaction to the virtual order, (b) adverse selection not fully captured unless markouts are explicit, (c) latency and implied liquidity. On the taking side, the same no-impact assumption flatters large crossing orders.

### Q2. The lone-quote case

- **No standard found.** No paper, vendor note or simulator manual I read discusses this case explicitly. This is a gap in the literature, not a settled convention.
- **One precedent fills.** In hftbacktest's L3 FIFO model, `on_best_ask_update` "Returns the bid backtest orders that are filled by crossing the best ask". It fills every backtest bid priced at or above the new best ask, at the order's own price, as a maker fill. Sources [read]: https://raw.githubusercontent.com/nkaz001/hftbacktest/master/hftbacktest/src/backtest/models/queue.rs and https://raw.githubusercontent.com/nkaz001/hftbacktest/master/hftbacktest/src/backtest/proc/l3_nopartialfillexchange.rs. In real MBO data a sell add at the bid price can only appear when no real bid rests there, so this rule *is* the lone-quote rule. It sits under the tool's stated assumption that the order is small enough to have no impact.
- **Conservative conventions do not fill.** "Fill only on a trade through the price" (NinjaTrader default [unverified]; the conservative options in TradingView and MultiCharts) would not fill on a new passive order arriving at your price, because it is not a trade.
- **Argument against filling (my synthesis; no single source states it):**
  - The historical seller saw a book with no bid at P, usually a 2-tick spread in a 1-tick market. They chose to post passively, inside the spread.
  - In the counterfactual book your bid is displayed at P and the market is 1 tick wide. That same order would be an aggressive sell. A trader who wanted to rest would more likely join the ask at P+1.
  - The lone state itself is information. Every other bidder at P left. Databento finds cancels mostly come from the back of the queue. Lehalle-Mounjid ([abstract] https://arxiv.org/abs/1610.00261) and Cartea et al. show that imbalance drives cancels and market-order direction.
  - Balch et al. and Lo-MacKinlay-Zhang give the general point: replayed participants' actions are conditional on the historical book, and counterfactual fills are poor proxies.
- **Argument for filling:** if the price really is moving down, sellers would hit a lone bid anyway. A fill is then plausible, but it is an adverse fill (DeLise: 99% of adverse moves fill a resting TY order). If the simulator counts these fills at full size and without a markout penalty, they overstate value either way.
- **Reasonable treatment:** report results with these fills (a) off, as a lower bound, and (b) on, as an upper bound, plus (c) a calibrated probability. Calibrate it from real "near-empty best bid" states in the MBO tape: how often, and how fast, sellers hit a 1-5 lot best bid with the ask 1 tick away, and the markout that follows. In every variant, cap the fill at the incoming order's size.

### Q3. Market impact of displayed passive orders

| Source | Finding |
|---|---|
| Cont, Kukanov, Stoikov, "The price impact of order book events" (arXiv 1011.6402; J. Fin. Econometrics 2014) [abstract] https://arxiv.org/abs/1011.6402 | Short-horizon price changes are mainly driven by order flow imbalance at the best quotes, a quantity built from limit orders, market orders and cancels. The relation is linear, with slope "inversely proportional to the market depth". A large virtual add is a large OFI event that the replay ignores. |
| Eisler, Bouchaud, Kockelkoren, "The price impact of order book events: market orders, limit orders and cancellations" (arXiv 0904.0900; Quant. Finance 2012) [read] https://ar5iv.arxiv.org/html/0904.0900 | "We find that the impact of limit orders is similar (albeit somewhat smaller) to that of market orders." In large-tick stocks the instantaneous gaps for limit and market orders are about equal (about 1.0-1.06 ticks). |
| Hautsch & Huang, "The market impact of a limit order", JEDC 36 (2012) [abstract] https://ideas.repec.org/p/zbw/cfswop/200923.html | "Limit orders have significant market impacts and cause a dynamic (and typically asymmetric) rebalancing of the book." The effect depends on aggressiveness, size and book state. |
| Brogaard, Hendershott, Riordan, "Price Discovery without Trading: Evidence from Limit Orders", JF 74(4) 2019 [abstract via search; unverified text] https://ideas.repec.org/a/bla/jfinan/v74y2019i4p1621-1658.html | Most price discovery happens through limit orders, not trades. |
| Noble, Rosenbaum, Souilmi (2026) [read] https://arxiv.org/html/2603.24137 | In the large-tick queue-reactive simulator, passive child orders change queue sizes, and so prices: "Passive impact notably is well reproduced." |
| Lu & Abergel [read] https://ar5iv.labs.arxiv.org/html/1806.05101 | Passive impact can be ignored only when the order is small relative to the queue. |
| Chakrabarty, Hendershott, Nawn, Pascual, "Order Exposure in High-Frequency Markets", JFQA 61(1) 2026 [abstract] https://www.cambridge.org/core/journals/journal-of-financial-and-quantitative-analysis/article/order-exposure-in-highfrequency-markets/A8778663A0CCD6320E5E3F96BD13386F | Agency algorithms hide orders "to conceal information and manage picking-off risk". This is indirect evidence that displayed size is costly. |
| CFTC Release 8260-20 (2020), JPMorgan, USD 920.2m [unverified, search summary] https://cftc.gov/PressRoom/PressReleases/8260-20 | Hundreds of thousands of spoof orders in **U.S. Treasury futures** and metals over at least 8 years. Spoofing pays only because displayed passive size changes other traders' behaviour in these very contracts. |
| Cartea, Jaimungal, Wang, "Spoofing and price manipulation in order-driven markets", AMF 27 (2020) [unverified] https://ideas.repec.org/a/taf/apmtfi/v27y2020i1-2p67-98.html | The model rests on the empirical fact that volume imbalance predicts the sign of the next market order. Adding size to one side shifts imbalance. |

**What this means here.**
- A large virtual bid that is a big share of the touch queue would shift the visible imbalance toward the bid. The literature predicts the price then drifts up (away from a buyer), and that sellers become less willing to hit.
- Both effects mean fewer and later passive fills in reality. The sim does not charge them, and the bias grows with order size divided by queue depth.
- Counter-effect: the crossing rule's takes do not deplete the replayed book either (hftbacktest warns about this explicitly). So the sim also flatters crossing for large orders.
- I found no source that measures the net effect for passive-versus-crossing comparisons.

### Q4. Adverse selection of passive fills for a must-complete order

- **Harris & Hasbrouck (1996), "Market vs. Limit Orders: The SuperDOT Evidence", JFQA 31(2)** [abstract via search; unverified text] https://ideas.repec.org/a/cup/jfinqa/v31y1996i02p213-231_00.html. They propose separate performance measures for *precommitted* traders, who must trade, and for passive traders. Unfilled limit orders get a penalty: the cost of completing them later. This is the right frame for a must-complete parent.
- **Handa & Schwartz (1996), "Limit Order Trading", JF 51(5)** [abstract via search; unverified text] https://ideas.repec.org/a/bla/jfinan/v51y1996i5p1835-61.html. A limit order carries two risks: execution after adverse news, and non-execution after favourable news.
- **Implementation shortfall** (Perold 1988). Overview [read via search summary]: https://en.wikipedia.org/wiki/Implementation_shortfall. Decision/arrival price against final price, *including* the opportunity cost of the unfilled part. For a must-complete parent, the unfilled part is completed at the clean-up price, so arrival-price IS over the whole parent already contains adverse selection.
- **DeLise (TY)** [read] https://arxiv.org/html/2407.16527 and **Lalor-Swishchuk (ZN)** [read] https://arxiv.org/html/2409.12721v2. Per-fill markouts are strongly negative in Treasury futures: about 0.45 ticks, and about 89% of fills adverse.
- **Albers, Cucuringu, Howison, Shestopaloff, "The Market Maker's Dilemma"** (arXiv 2502.18625) [abstract] https://arxiv.org/abs/2502.18625. Fill probability and post-fill returns are negatively correlated, a "fundamental trade-off". Viable maker strategies often counter-trade the imbalance.

**How to measure it here:**
- **Primary metric:** arrival-price IS per parent, in ticks, computed over the *whole* parent including the completion leg. Report the distribution and tails, not only the mean.
- **Diagnostics:**
  - per-fill markouts at +100 ms, 1 s, 10 s and 60 s, split by fill type (same-price, trade-through, lone-quote);
  - the "fill premium": the mid move between order placement and fill;
  - the fill rate conditional on the subsequent move.
- **Red flag:** if lone-quote fills show markouts *better* than same-price fills, the rule is giving free fills. Real lone fills should be among the most adverse.

### Q5. Uninformed random parent arrivals

- **No source found that directly quantifies "random-direction parents overstate the value of patience".** This is an honest gap. The evidence below is indirect.
- **Passive orders fill mainly on adverse moves**, so the benefit of patience comes from the times price does *not* run away. DeLise's TY numbers (P(fill | adverse) = 0.99; P(fill | otherwise) = 0.018) mean a passive order's cost is roughly the adverse markout on fills plus the chase cost on non-fills. With random parent direction the expected chase cost is set by the unconditional drift, which is about zero. With parents that trade *with* short-term moves (momentum, hedging pressure, data-release reactions), the chase leg grows and the fill leg stays adverse.
- **Real metaorders carry a predictable component.** Brokmann, Serie, Kockelkoren, Bouchaud, "Slow decay of impact in equity markets" (arXiv 1407.3390) [abstract] https://arxiv.org/abs/1407.3390 had to "deconvolve market impact from past correlated trades and a predictable return component", i.e. the alpha behind real orders. Maitrier, Loeper, Bouchaud (arXiv 2503.18199) [abstract] https://arxiv.org/abs/2503.18199 show that synthetic metaorders reproduce *impact* stylized facts. They do not show that they reproduce the parent's own drift.
- **Imbalance signal value.** Lehalle & Neuman, "Incorporating signals into optimal trading" (arXiv 1704.00847) [abstract] https://arxiv.org/abs/1704.00847: "orderbook imbalance is a predictor of the future price move". The crossing rule's value comes from this signal, and it does not depend on parent direction. Passive's value is what depends on the parent's drift, so the random-arrival design tilts toward passive.
- **Harris & Hasbrouck / Handa & Schwartz** (above): non-execution is costly exactly when the price moves in the trader's direction, which is the case real flow is enriched in.

### Q6. How practitioners validate before trusting

- **Shadow every live order in the simulator and compare** (QB, since 2013) [unverified results] https://quantitativebrokers.com/whitepapers/2016-11a ; Almgren talk [read] https://www.talks.cam.ac.uk/talk/index/48897/: "comparison with actual trade executions" across futures products.
- **Pick the queue/fill model by matching backtest to live results** (hftbacktest) [read] https://hftbacktest.readthedocs.io/en/latest/tutorials/Probability%20Queue%20Models.html.
- **Randomized production A/B tests.**
  - QB whitepaper "Analyzing A/B Testing: Case Study From Production Experiment" (2022-12). The search summary says it stresses matching order sizes and timing across arms. The page I could open now lists other papers. [unverified] https://www.quantitativebrokers.com/whitepapers/2022-12
  - Algo wheels randomize flow across brokers or algos as a controlled trial [unverified]: https://spotlight.bloomberg.com/story/performance-wheel/page/2
  - Bayesian ranking of broker algos when data per arm is small [abstract via search]: https://arxiv.org/abs/1904.01566
- **Bounds instead of point estimates.** Report front/back (or on/off) sensitivity rather than one assumption (Danait et al.) [read] https://arxiv.org/html/2609.13597.
- **Fill-probability calibration with an adverse-selection split.** Calibrate non-adverse fill probability separately; Lalor-Swishchuk use ρ about 0.2 for CL and expect lower for ZN [read] https://arxiv.org/html/2409.12721v2.
- **Interactive or reactive simulation as a cross-check** for impact (queue-reactive with feedback; ABIDES-style IABS) [read] https://arxiv.org/html/2603.24137 , https://ar5iv.labs.arxiv.org/html/1906.12010.

---

## 3. Validation checklist (ordered by value)

1. **Re-state the large-order result without lone-quote fills as the headline.** Treat "on" as an upper bound. Add a calibrated middle case:
   - Estimate from the real MBO tape, in states where the real best bid is very thin (1 order or 1-5 lots) and the ask is 1 tick away, the hit rate per second and the markout.
   - Apply that rate to lone virtual orders, capped at the incoming order's quantity.
   - If the advantage only appears with the rule fully on, do not trust it.
2. **Markout audit by fill type.** Measure per-fill markouts (+0.1, 1, 10, 60 s) for same-price, trade-through and lone-quote fills.
   - Lone-quote fills should be at least as adverse as trade-through fills. If they are better, the rule is manufacturing value.
   - Also check how much of each lone fill's size exceeded the incoming real order's size.
3. **Check implied liquidity at "lone" moments.** Merge CME's implied book (or Databento's merged top of book) and drop lone states where implied quantity sat at P. Also check whether the trades that filled the virtual order were against implied orders.
4. **Size-dependent impact haircut.** Rerun with a simple reaction model when the virtual order exceeds about X% of the touch queue:
   - shift the mid or OFI by a CKS-type slope ∝ 1/depth, or
   - suppress opposite-side arrivals in proportion to the imbalance the virtual order creates.
   - Show the passive advantage as a function of order size divided by queue depth.
   - Also apply the symmetric fix to the crossing rule: deplete the book it takes from. Then the impact comparison is fair both ways.
5. **Informed-arrival stress test.** Replace random parent direction with directions conditioned on the recent move: sign of the last 1/5/30-minute return, sign of the next 1/5-minute return (an "alpha" parent), and a hedging pattern around data releases. Report the passive-vs-crossing gap for each. If it flips with modest drift, the random design is driving the result.
6. **Measure over the whole parent, against arrival.** Use arrival-price IS including the forced completion leg. Report the distribution and the 95th/99th percentiles, not only the mean, because passive strategies hide cost in the tail.
7. **Latency sensitivity.** Rerun at 0.5, 2, 5 and 10 ms, with market-data latency (the decision uses stale data) separate from order latency. The passive edge should degrade gracefully. A sharp drop means it depends on unrealistically fast re-joins.
8. **Shadow-compare the existing live algo.** Feed the desk's real child orders (or a sample) through the simulator. Compare simulated and live fill rates, time-to-fill and markouts by fill type. Calibrate until they match before comparing new rules.
9. **Small randomized live A/B test.** Randomize at parent level between the passive rule and the current crossing rule, with matched size buckets and time-of-day. Pre-register the metric (arrival IS) and the sample size, given the noise per parent.
10. **Report bounds, not a point.** For every headline number, show (lone fills off / calibrated / on) × (impact off / on) × (random / informed arrivals). Claim an advantage only if it holds across the conservative cells.
