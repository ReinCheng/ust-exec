# Web verification: does "B1 (passive re-peg) beats B0 (cross on imbalance)" contradict literature and practice?

Date: 2026-12-12. Scope: published papers, vendor documents and practitioner slides found on the open web. Every source has a URL. "Opened" means I read the full text (PDFs were downloaded and text-extracted). "Unverified" means I saw only a search-engine summary or an abstract.

---

## 1. Verdict

- **The result is consistent with theory and does not contradict practice.** It does contradict one reading of practice, the one where "imbalance is standard, so crossing on it must pay".
- **The desk head is right about the first half.** Agency futures algos do watch imbalance and microprice, and some cross on it. QB's arrival-price algo Bolt crosses "when the difference [between a weighted mid and the far-side price] is below a calibrated threshold" (QB whitepaper, May 2026). CQG PayUp has an "Imbalance" pay-up mode.
- **But in execution, imbalance is used mostly to stay patient or pull back, and to time crosses that a schedule, deadline or risk limit already demands.** Every vendor document I found ties crossing to schedule pressure or "unless price will move away". None ties it to a must-complete order with no urgency (Almgren/QB slides; QB FX overview; CQG PayUp).
- **Large-tick theory predicts B1's result.** When the uncertainty-zone parameter η is well below 1/2, a market order costs α(1/2 − η) against the efficient price (Dayri-Rosenbaum). Almgren's η estimates for Treasury futures are ZT 0.11, ZN 0.14, ZF 0.22, ZB 0.25 and UB 0.39. That puts crossing at about 0.39, 0.36, 0.28, 0.25 and 0.11 tick per trade. In optimal-placement models (Cont-Kukanov), market orders become optimal only when the penalty for falling behind (urgency or adverse drift) is large. A simple break-even calculation gives a break-even first-move probability of 0.92-0.94 when 91-94% of ticks reverse, close to what the replay found.
- **No published study shows, with numbers, that imbalance-triggered crossing beats passive re-pegging for an uninformed must-complete order in large-tick futures.** The best-known positive number (Stoikov-Waeber, about 1/3 of a spread saved at 1 ms on cash 5y UST) is measured against always-cross TWAP market orders, not against a passive peg. The authors say adding limit orders "will definitely improve" the result.
- **Five specific caveats could weaken or flip the replay:**
  1. Unlimited patience: there is no deadline or opportunity-cost charge.
  2. No market impact. Huang-Lehalle-Rosenbaum find pegging creates more impact, and "fire-and-forget" slightly wins against an arrival-price benchmark.
  3. The 91-94% reversal rate is higher than Almgren's η implies (56-82% immediate alternation).
  4. ZT trades under partial pro-rata matching, not FIFO.
  5. Random uninformed parents are not the desk's real flow.

---

## 2. Findings by question

### Q1. How is order book imbalance used in practice?

**(a) Market making and quoting: imbalance protects passive orders from adverse selection.**

- **Lehalle & Mounjid, "Limit order strategic placement with adverse selection risk and the role of latency"** (arXiv 1610.00261, v4 2018). https://arxiv.org/abs/1610.00261 (opened)
  - Market: NASDAQ-OMX labelled data, AstraZeneca, Jan-Sep 2013.
  - Average imbalance at the moment a participant's *limit* order is filled:
    - Institutional brokers: buy −0.52, sell 0.57.
    - High-frequency participants: buy −0.33, sell 0.32.
    - Global banks: buy −0.38, sell 0.35.
  - So slow or urgent institutions get filled into adverse imbalance. HFT prop traders are the most selective.
  - The model's controls are only "stay" or "cancel and re-insert later". A market order is sent only at the deadline T_f. Imbalance is used to *step out* of the queue before an adverse fill, never to cross early.
- **Cartea, Donnelly & Jaimungal, "Enhancing trading strategies with order book signals"** (Applied Math. Finance 25(1), 2018). https://ora.ox.ac.uk/objects/uuid:006addde-3a03-4d75-89c1-04b59026e1c0/files/me4008e0ecca779b45d59231ebca3e69c (opened)
  - Market: 11 Nasdaq stocks; calibrated Jan-Jun 2014, tested Jul-Dec 2014.
  - The strategy uses only limit orders. In the authors' words, imbalance "reduces adverse selection costs and positions LOs in the book". This is the quoting use, not crossing.
- **Moallemi & Yuan, "A model for queue position valuation in a limit order book"** (2016/2017). https://business.columbia.edu/sites/default/files-efs/pubfiles/25461/queue-value-2016.pdf (opened)
  - Market: 9 large-tick US stocks, Aug 2013.
  - Value of a back-of-queue order:
    - −0.04 to 0.15 tick (BAC 0.14, CSCO 0.07, PBR −0.04).
    - Adverse selection cost: 0.53-0.89 tick.
    - Fill probability: 0.53-0.65.
  - Value of a front-of-queue order: up to 0.36 tick (BAC 0.31-0.36).
  - Caveat: the "spread premium" includes an exchange rebate (δ0 = 0.8 tick for BAC). CME futures pay no rebate, so passive value there would be lower.

**(b) Agency and hedging execution algos that must complete.**

- **Quantitative Brokers, "Performance evaluation of extended microprice signal"** (J. Zhou, May 8, 2026). https://www.quantitativebrokers.com/wp-content/uploads/2026/10/Extended_Microprice_Performance_WebReadyLinked.pdf (opened; only the 2-page public part, results gated)
  - The baseline "Standard Microprice" compares a size-weighted mid with the far-side price and crosses when the difference is below a calibrated threshold.
  - The extended signal "is designed to improve liquidity taking, i.e., aggressive child orders", especially in Bolt (arrival price).
  - Evaluation: a before/after comparison (not an A/B test) on equity, energy, agricultural and metal futures. Rates are not listed. No passive baseline; numbers are not public.
  - **This confirms that a major futures agency vendor crosses on microprice.**
- **Almgren (QB), "Price Signals in Trade Execution"** (SwissQuote, Nov 2019). https://www.smallake.kr/wp-content/uploads/2020/11/Slides-Robert-Almgren.pdf (opened)
  - Key slide lines:
    - "Passive fills: buy at bid, sell at ask; be patient, unless price will move away"
    - "many futures products are large-tick"
    - "aggress or pull back based on price forecast"
    - "Bar is lower for execution signals than for alpha trading … no round-trip trading, so small signals add value"
    - "Latency is important: not to get signals extremely rapidly but to not fall behind."
  - Treasury examples are fully passive:
    - $7MM CT10 (cash 10y), Bolt: 7 passive and 0 aggressive fills, −0.61/32 versus arrival.
    - 573-lot GEZ8 (Eurodollar future, not a Treasury): all passive, "wait 32 minutes until limit orders fill", −0.50 tick.
  - For Treasury futures, QB's signals include cross-product cointegration ("6 Treasury futures across 20 previous days", principal components).
- **Traders Magazine, "QB offers futures and fixed income algos"** (May 30, 2018, quoting QB CEO Ralf Roth). https://www.tradersmagazine.com/departments/brokerage/algo-update-qb-offers-futures-and-fixed-income-algos/ (opened)
  - Bolt "operates in passive fashion by posting into the order book" and "reacts to … an order imbalance".
  - "Bolt isnt just crossing the spread to get something done"; "requires time and patience".
- **QB FX overview** (Feb 2025). https://static1.squarespace.com/static/5df018ec4c9d61288094246c/t/67a3d958d2e8064e98caee17/1738791257754/QB_FX_Overview_FEB2025.pdf (opened)
  - Passive child orders are priced "relative to fair value by balancing … liquidity/pricing conditions against the time remaining until falling behind schedule would force an aggressive cross".
  - "Opportunistic crosses" are based on fair value, volatility and spread size.
  - **Crossing is tied to schedule pressure.**
- **CQG PayUp help page.** https://help.cqg.com/cqgic/25/Documents/payup.htm (opened)
  - Purpose: "save implicit trading costs by buying at the bid or selling at the offer".
  - Modes:
    - Never: pays up only when a parent scheduler forces it.
    - Simple: pays up when the opposite size is ≤ 1.5× own size.
    - Imbalance: pays up if P(market moves in our favour) < Success Probability, default 0.6.
    - Fair-Queue / Theo-Queue: pay up if P(no adverse move) < 0.6. They join a new level only if P(revert to prior level) < Join Threshold, default 0.5.
  - **Fair-Queue's join rule is B1's logic: do not chase a level that is likely to revert.** The defaults are vendor defaults, not evidence of optimality.
- **Lipton, Pesavento & Sotiropoulos (BofAML), "Trade arrival dynamics and quote imbalance in a limit order book"** (arXiv 1312.0514, 2013). https://arxiv.org/pdf/1312.0514 (opened)
  - Market: VOD.L, Q1 2012.
  - Probability of an unfavourable move for a near-side pegger reaches "almost 90%" at high imbalance. A broker could therefore "cross the spread in a highly imbalanced book", but "deriving such optimal spread crossing policies is left for future work".
  - Even at extreme imbalance the expected mid move to the next tick is "well below the bid-ask spread" (up to about 1/3 of the spread).
  - In their calibration, queue-depletion effects cost a passive fill about 60% of its theoretical spread capture.
- **BestEx Research.** I found no public document on imbalance or microprice crossing.
  - A FOW article (2022) says long-queue futures force algos to cross "to remain on its planned trading schedule": https://www.fow.com/insights/3699212-the-dangers-of-cut-and-paste-in-futures-algorithms (unverified, search snippet only).
- **Broker "pay-up" tickers in general:** no public specification found beyond CQG.

**Summary for Q1:** imbalance and microprice are standard inputs. In the agency algos documented publicly, they decide *when* to take liquidity, and taking is driven by schedule or urgency, or by a forecast that the price "will move away" for good. The documents never say "cross whenever the next tick is predicted against you". CQG's join-threshold logic explicitly waits for reversion.

### Q2. Published evidence with numbers: does imbalance-triggered crossing lower implementation shortfall versus passive re-pegging?

**I found no study that makes this exact comparison** (must-complete order, crossing on imbalance versus passive peg, large-tick futures). Closest evidence on each side:

**Toward crossing / imbalance-timed taking**

- **Stoikov & Waeber, "Reducing transaction costs with low-latency trading algorithms"** (Quant. Finance 16(9), 2016; SSRN 2661618). https://smallake.kr/wp-content/uploads/2015/09/SSRN-id2661618.pdf (opened)
  - Market: on-the-run **5y cash US Treasury on eSpeed**, first 10 days of July 2010, Level-I data, 10:30-15:00, spread almost always 1 tick (1/128).
  - A sell-one-lot optimal-stopping policy using only *market orders*, timed by imbalance deciles.
  - Savings versus a TWAP of market orders, in fractions of the spread:

    | Trade horizon T | L = 1 ms | 100 ms | 1 s | 5 s |
    |---|---|---|---|---|
    | 10 s | 0.20 | 0.17 | 0.11 | 0.05 |
    | 1 min | 0.32 | 0.26 | 0.17 | 0.07 |
    | 5 min | 0.33 | 0.35 | 0.18 | 0.07 |

  - **Benchmark is always-cross TWAP, not passive.** The authors list "including the possibility of trading with limit orders" as future work that "will definitely improve the performance".
  - The policy uses imbalance to *delay* a cross until the book favours it. That is closer to B1's patience than to B0's chase.
- **QB Extended Microprice** (above): claims "consistent improvements". No public numbers and no passive baseline.
- **Lipton et al.** (above): P(unfavourable) about 90% at extreme imbalance. No implementation-shortfall test.

**Toward passive / pegging, or mixed**

- **Huang, Lehalle & Rosenbaum, "Simulating and analyzing order book data: the queue-reactive model"** (JASA 2015; arXiv 1312.0563). https://arxiv.org/pdf/1312.0563 (opened)
  - Market: France Telecom, a large-tick stock on Euronext.
  - Tactics compared, almost B0 versus B1:
    - T1 "fire and forget": cross when the mid changes.
    - T2 "pegging to the best": re-post at the new best.
  - Results:
    - Linear schedule, VWAP benchmark: pegging (T2) is better.
    - Exponential schedule, arrival-price benchmark: T1 "slightly outperforms" T2. The reason is that T2 "creates a larger impact … since the order stays longer in the queues".
    - T2 "seems suitable when dealing with small orders"; "if one needs to trade larger orders, T1 becomes probably more relevant".
  - Results are shown as slippage densities in bp; no table.
  - The authors also criticise market replayers because "market impact … is often neglected". **The B0/B1 replay assumes no impact.**
- **Moallemi & Yuan** (above): passive back-of-queue orders have small positive value (0.03-0.15 tick) in large-tick stocks, including rebate.
- **Lehalle & Mounjid** (above): institutions that fill passively into adverse imbalance lose. Their fix is to cancel and wait, not to cross.
- **Markov (Liquidnet), "On the design of sell-side limit and market order tactics"** (J. Trading 2012; arXiv 1409.1442). https://arxiv.org/pdf/1409.1442 (opened)
  - Theory only.
  - Defines a pegging tactic: cancel and re-post at the new bid when the quote moves, then cross after N quote changes.
  - With a risk penalty λR, where R(N) = N for pegging, there is an optimal N.
  - Pegging has the lowest cost when the fill probability q is above a crossover. Results come from numerical examples only.

**Bottom line for Q2:** there is no published, numbers-backed evidence that imbalance crossing beats passive re-pegging for uninformed must-complete flow. The evidence that imbalance "saves money" is against always-cross baselines, or comes from vendor before/after studies.

### Q3. What does theory say for large-tick assets?

- **Dayri & Rosenbaum, "Large tick assets: implicit spread and optimal tick size"** (arXiv 1207.6325; Market Microstructure & Liquidity 2015). https://arxiv.org/pdf/1207.6325 (opened)
  - In the uncertainty-zone model, a price-changing market order costs **α(1/2 − η)** ex post against the efficient price. The next price change alternates with probability **1/(1+2η)**. When η < 1/2, "market takers are ready to lose α/2 − ηα in order to obtain liquidity". Aggregate limit-order holders earn that amount.
  - Futures data (2010-era):
    - BUS5 (CBOT 5y T-note futures): η = 0.233, spread = 1 tick 94.9% of the time.
    - Bund: η = 0.138.
    - Schatz: η = 0.122.
    - Bobl: η = 0.142-0.268.
    - ES-like SP: η = 0.035.
  - **Yes: with η small, market orders are expensive relative to limit orders.** Caveat: this holds on average for the limit-order side as a whole. Individual limit orders face queue position and adverse selection (see Moallemi-Yuan).
- **Robert & Rosenbaum, "A new approach for the dynamics of ultra high frequency data: the model with uncertainty zones"** (J. Fin. Econometrics 2011; arXiv 0909.2224). https://arxiv.org/pdf/0909.2224 (opened, via the excerpt reproduced in the Almgren 2020 slides)
  - Estimator: η̂ = N_continuations / (2 N_alternations).
  - Meaning: η < 1/2 says the tick looks too large to participants. 1/2 is the "ideal" value.
- **Huang, Lehalle & Rosenbaum (queue-reactive model)** (above)
  - Queue intensities depend on queue sizes. The price is strongly mean-reverting because "the often reversed bid-ask imbalance immediately after a change" of reference price.
  - Pure book dynamics give η = 0.08 against an empirical 0.39 (France Telecom). Exogenous information (θ_reinit = 0.85) is needed.
  - Application (above): pegging versus fire-and-forget depends on benchmark and size because of impact.
- **Lehalle & Mounjid** (above): with imbalance, the optimal single-limit-order control cancels when adverse selection is high and re-inserts later. It crosses only when forced at T_f. Latency erodes the value.
- **Moallemi & Yuan** (above): order value = fill probability × (spread premium − adverse selection). Adverse selection rises with queue position. Queue value can be of the order of the spread in large-tick stocks.
- **Cartea, Donnelly & Jaimungal** (above): an imbalance-aware strategy using limit orders only improves P&L by cutting adverse selection.
- **Stoikov, "The micro-price: a high frequency estimator of future prices"** (Quant. Finance 18(12), 2018). Paper not opened: https://ideas.repec.org/a/taf/quantf/v18y2018i12p1959-1966.html. Slides opened: https://www.ma.imperial.ac.uk/~ajacquie/Gatheral60/Slides/Gatheral60%20-%20Stoikov.pdf
  - The microprice is the expected mid **in the distant future** given (mid, imbalance, spread). It is built as a martingale, horizon-free, and "seems to live between the bid and the ask". Data: BAC (large tick) and CVX, March 2011.
  - Toy model: if at extreme imbalance the mid jumps or bounces back with probability 0.5 each, then microprice = mid + I − 1/2.
  - **Implication (my inference):** because the microprice already nets out reversals, a long-horizon microprice can sit well inside the ask even when the *next* tick is very likely up. AUC 0.87 for the next tick and 91-94% reversal are both consistent with a microprice that rarely justifies paying the ask. A microprice-threshold rule like QB's would fire rarely in such a market if calibrated on the long-horizon microprice, not the next-tick probability.
- **Cont & Kukanov, "Optimal order placement in limit order markets"** (Quant. Finance 2017; arXiv 1210.1625). https://arxiv.org/pdf/1210.1625 (opened)
  - Single exchange, Proposition 3. Terms: half-spread h, fee f, rebate r, impact θ, shortfall penalty λu, and F(x) = P(queue outflow ≤ x) (probability that a limit order behind queue Q does not fill).
  - All limit orders are optimal if λu ≤ (2h+f+r)/F(Q+S) − (h+r+θ).
  - All market orders are optimal if λu ≥ (2h+f+r)/F(Q) − (h+r+θ).
  - With f = r = θ = 0 this reduces to: cross only if λu ≥ h(1+P_fill)/(1−P_fill).
  - λu is the cost of catching up when unfilled. It encodes adverse drift or urgency. "A trader with a positive forecast of short-term returns … may set λu > λo."
  - **Prediction: an uninformed, patient order has small λu, so it should rarely cross.**

**Answer to Q3:** yes. Every framework above predicts that an uninformed, risk-neutral, patient order in a one-tick-spread, deep-queue, low-η market should mostly rest. Crossing is reserved for deadline, risk or adverse-drift states. In these frameworks imbalance mainly decides when to *leave* a passive queue (cancel or delay), not when to pay the spread. None of the papers studies a cross triggered by "the ask is nearly gone" for an uninformed order. Several limit the control set (Lehalle-Mounjid, CDJ), so they show the *patient* use of imbalance but do not prove crossing is suboptimal.

**Back-of-envelope check of the replay's break-even threshold (my derivation, simplified).**
- At B0's trigger, let p = P(price ticks up before a fill at the bid) and c = P(an up-tick continues instead of reverting).
- If B1 waits:
  - No up-tick (probability 1−p): it fills one tick better than crossing.
  - Up-tick that reverts: it usually ends near the old ask, the same as crossing.
  - Up-tick that continues (probability p·c): it pays at least one tick more.
- So crossing pays roughly when p > 1/(1+c).
  - With the replay's 91-94% reversal (c = 0.06-0.09), the threshold is p > 0.92-0.94. This is close to what the replay found.
  - With η-implied continuation rates (next table) the threshold is lower: ZT 0.85, ZN 0.82, ZF 0.77, ZB 0.75, UB 0.69.
- This ignores queue position, multi-tick paths and timing. Use it only as a consistency check.

### Q4. When does crossing on imbalance become optimal?

- **Adverse drift or alpha in the parent:**
  - Cont-Kukanov: λu rises with a short-term forecast; threshold formula above.
  - Almgren/QB: "be patient, unless price will move away"; "speed up or slow down depending on direction".
  - Lehalle-Mounjid labelled data: institutional brokers fill passively when imbalance is strongly adverse, "because they have to buy fast from risk management reasons".
  - Hedging flow that is correlated with other participants' flow makes the drift adverse, which raises λu.
- **Deadline, urgency, risk aversion:**
  - Cont-Kukanov λu.
  - Guéant, Lehalle & Fernandez-Tapia, "Optimal portfolio liquidation with limit orders" (SIAM J. Fin. Math. 2012): aversion to both price risk and non-execution risk drives aggressiveness. https://arxiv.org/abs/1106.3279 (abstract only, unverified beyond the abstract)
  - Cartea & Jaimungal, "Optimal execution with limit and market orders" (Quant. Finance 15(8), 2015): "limit orders, which earn the spread and market orders, which keep the investor's inventory schedule on target". https://ideas.repec.org/a/taf/quantf/v15y2015i8p1279-1291.html (abstract only)
  - Harris, "Optimal dynamic order submission strategies in some stylized trading problems" (FMII 1998). https://ideas.repec.org/a/wly/finmar/v7y1998i2p1-76.html (abstract only; the deadline result is commonly cited but I did not open the full text)
  - Markov 2012: peg for N quote changes, then cross; N set by a risk penalty.
  - QB FX: cross when "falling behind schedule would force an aggressive cross".
- **Speed:** see Q5. Value of imbalance timing falls with latency (Stoikov-Waeber table; Lehalle-Mounjid).
- **Size relative to queue, and impact:**
  - Huang-Lehalle-Rosenbaum: pegging creates more impact; fire-and-forget becomes relevant for larger orders under an arrival-price benchmark.
  - Cont-Kukanov: "as the target size S increases, a larger fraction … is executed with a market order" (bounded capacity of limit orders).
- **Tick regime (η):**
  - Dayri-Rosenbaum: market-order cost α(1/2−η) shrinks to 0 as η → 1/2, so crossing stops being "overpriced" when the tick is not binding.
  - Gould & Bonart, "Queue imbalance as a one-tick-ahead price predictor" (arXiv 1512.03492; 10 Nasdaq stocks, 2014): imbalance improves out-of-sample next-move classification over a null model by about 50-60% for large-tick stocks and 10-30% for small-tick stocks. The signal is strongest exactly where crossing is most expensive. https://arxiv.org/pdf/1512.03492 (opened)
- **Better signal (permanent, not transient):**
  - A cross pays only if the forecast is of the *long-horizon* price (Stoikov microprice), not the next tick.
  - QB uses cross-product Treasury cointegration.
  - Dobrev & Schaumburg find price discovery in Treasuries mainly in futures, with cash-futures cross-market activity at ±5 ms offsets. https://libertystreeteconomics.newyorkfed.org/2015/08/high-frequency-cross-market-trading-in-us-treasury-markets.html (summary via search; paper https://www.atlantafed.org/-/media/documents/news/conferences/2018/1018-financial-stability-implications-of-new-technology/papers/dobrev-schaumburg_high-frequency-cross-market-trading.pdf not opened)

### Q5. Does the value of imbalance for taking decay at ~1 ms?

- **Stoikov & Waeber** (above, cash 5y UST 2010)
  - Savings decay monotonically with latency: 0.32 → 0.26 → 0.17 → 0.07 spread for 1 ms → 100 ms → 1 s → 5 s (T = 1 min).
  - At 1 ms the payoff of a delay is "practically zero for all imbalances, since the price after one millisecond is not likely to change".
  - So in 2010 data, 1 ms kept most of the value. Race speeds have since moved to microseconds.
- **Aquilina, Budish & O'Neill, "Quantifying the high-frequency trading arms race"** (QJE 137(1), 2022). https://www.nber.org/papers/w29011 ; https://www.fca.org.uk/publication/occasional-papers/occasional-paper-50.pdf (unverified, abstract or summaries only)
  - Market: LSE FTSE-100 stocks.
  - Races: about 1 per minute per symbol; modal race lasts 5-10 microseconds; average race worth a bit over half a tick; latency-arbitrage "tax" 0.42 bp of volume; top 6 firms win or lose over 80% of races.
  - Relevance: B0's trigger state (last lots on the ask) is a race state. A 0.5-1 ms participant is roughly 100× slower than modal race winners, so it often arrives after the ask is gone and pays the new ask. The replay must model this, using MBO with latency, ideally with a pessimistic fill rule for the last lots.
- **Lehalle & Mounjid** (above)
  - Latency cost rises with the latency factor and with sensitivity to adverse selection.
  - "Being able to predict future liquidity consuming flows is of less use if you can't cancel and reinsert".
  - Latency is in model event units, not milliseconds.
- **Moallemi & Saglam, "The cost of latency in high-frequency trading"** (Operations Research 61(5), 2013). https://business.columbia.edu/sites/default/files-efs/pubfiles/25476/Moallemi_latency.pdf (opened)
  - Model: a pegged limit-order seller.
  - Latency cost as a fraction of the cost of immediacy grows with σ√Δt / spread (closed form as Δt → 0). It matters more for liquid, small-spread or volatile assets.
  - My rough estimate for ZN (daily σ of about 20 ticks): σ√(1 ms) is below 0.01 tick, so Brownian-type latency cost is tiny. The real cost at 1 ms comes from race states (jumps), which this model does not capture.

**Answer to Q5:** the evidence says imbalance's value for *taking* is concentrated in race states, where 1 ms loses. Value from *patient* use of imbalance (when to rest, step out or re-join) survives at 1 ms. That fits B1 > B0.

### Q6. Treasury-futures specifics

- **η by contract.** Almgren (QB), "Transaction Cost Analysis for Futures Trading" (Oxford, Jan 2020), slide "Tick size spectrum". https://www.maths.ox.ac.uk/system/files/media/Slides%20Oxford-Jan2020.pdf (opened)
  - Sample period is not stated on the slide. Neighbouring slides use QB data from Sep 2018 to Dec 2019.

    | Contract | η | Implied immediate alternation 1/(1+2η) | Market-order cost α(1/2−η), ticks |
    |---|---|---|---|
    | ZT | 0.112 | 0.82 | 0.39 |
    | ZN | 0.139 | 0.78 | 0.36 |
    | ZF | 0.216 | 0.70 | 0.28 |
    | ZB | 0.246 | 0.67 | 0.25 |
    | UB | 0.393 | 0.56 | 0.11 |

  - For comparison on the same slide: ES 0.141, CL 0.221, GE 0.213.
  - Dayri-Rosenbaum: BUS5 (older 5y futures data) η = 0.233.
  - **Check for the replay:** η-implied immediate alternation (56-82%) is below the replay's 91-94% reversal. The replay probably counts "returns to the old level within the order's life" rather than "the next change alternates". If so, its reversal number depends on the horizon. Any recurrent random walk eventually returns, so a patient order with no deadline wins on mean almost by construction.
  - **Product prediction:** if the replay is right, the B1 advantage should be largest in ZT and ZN and smallest in UB.
- **Matching rule.** CFTC Office of the Chief Economist, "Effect of matching algorithm changes" (March 2019). https://www.cftc.gov/sites/default/files/2019-03/Two%20Year%20Analysis_updated%20-%20ada.pdf (opened)
  - "The 2Y Treasury contract is traded using a partial pro-rata matching algorithm". Other Treasury contracts are FIFO. In May 2015 a brief switch of ZT to pure FIFO nearly tripled trade sizes and sharply raised fill ratios for large passive orders.
  - Databento's explainer lists ZN, ZF, ZB under FIFO and ZT under "configurable": https://databento.com/blog/cme-matching-algorithms-explained (opened)
  - Almgren PIMS 2016 slides show the CME mixed FIFO/pro-rata allocation for "2-year Treasury & some Treasury calendar spreads": https://www.math.ualberta.ca/~cfrei/PIMS/Almgren2.pdf (opened)
  - **A pure FIFO queue model is mis-specified for ZT.** Confirm the current split in CME's Globex matching-algorithm list.
- **Depth.** CME "Interest Rate Futures Liquidity Update - 2018" reports ZN best-level book size rising from 1,166 to 2,507 contracts. https://www.cmegroup.com/education/featured-reports/interest-rate-futures-liquidity-update.html (**unverified**: the site did not respond; number from a search snippet with unlabelled periods)
- **Stress.** Federal Reserve FEDS Note (accessible data page, Nov 3, 2025) on 10y futures, April 2025: order-flow imbalance amplified moves, and depth was nearly as low as March 2020 and March 2023. https://www.federalreserve.gov/econres/notes/feds-notes/order-flow-imbalances-and-amplification-of-price-movements-evidence-from-u-s-treasury-markets-accessible-20251103.htm (opened)
  - In such regimes, reversal falls and continuation rises, which favours crossing.
- **Execution studies on Treasuries:**
  - Stoikov-Waeber (cash 5y, eSpeed 2010; above).
  - QB examples (CT10 fully passive).
  - I found no public peer-reviewed execution-cost study on CME Treasury futures comparing passive and aggressive tactics.

---

## 3. Conditions under which "B1 beats B0" could flip

1. **Informed or adverse-drift parents.** This covers hedges that coincide with others' hedging (auctions, data releases, risk-off days), orders triggered after a move, and the desk's real flow if it carries short-term alpha. A positive λu or forecast drift lowers the crossing threshold (Cont-Kukanov; Almgren "unless price will move away"). The uninformed random-time test does not cover this. Re-run on the desk's actual parent orders.
2. **Deadline or risk limits.** If the replay lets B1 wait without bound, its mean cost benefits from the martingale property, and it carries time and variance risk. Impose the desk's real completion window, force a cross at expiry, and compare cost *and* time-to-complete tails (Markov 2012; Guéant et al.; Harris 1998; QB "falling behind schedule").
3. **Lower reversal or higher η.** UB (η ≈ 0.39), stressed or news periods, and roll days. The threshold drops from about 0.92 to about 0.7 (my break-even above), so B0's crosses pay more often.
4. **Market impact and size.** Pegging rests longer and creates more impact. For larger clips relative to the queue, or arrival benchmarks with front-loaded schedules, fire-and-forget can win (Huang-Lehalle-Rosenbaum). The replay has no impact.
5. **Queue position and matching rule.**
   - Back-of-queue orders in deep FIFO queues have low or negative value without rebates (Moallemi-Yuan).
   - ZT is partially pro-rata, so FIFO position modelling misstates fills there.
   - If the replay is optimistic about B1's queue position after each re-join (for example, ignoring that the re-join goes to the back of a deep queue), B1 is flattered.
6. **Much lower latency (microseconds).** Race-state crosses then become winnable and the imbalance-taking value rises (Stoikov-Waeber latency table; Aquilina et al.).
7. **A better crossing signal.** Use a long-horizon microprice or a cross-asset signal (other Treasury futures, BrokerTec cash, ES) that predicts *permanent* moves. QB's Treasury signals are cross-product. A next-tick imbalance predictor with AUC 0.87 is the wrong target when ticks revert.
8. **Small-tick regimes.** When the spread is often wider than one tick, or η is near 1/2, crossing is no longer overpriced (Dayri-Rosenbaum).
9. **Benchmark choice.** Against VWAP or TWAP, or with an explicit opportunity cost for unfilled quantity, rankings can differ (Huang-Lehalle-Rosenbaum: the ranking flipped between the VWAP and arrival-price set-ups).

**Concrete checks for the replay, from the sources:**
- Report per-product results; the gap should shrink from ZT/ZN toward UB.
- Define "reversal" (next change versus return within horizon) and reconcile it with η.
- Add a deadline and report time-to-fill distributions.
- Model ZT matching as partially pro-rata.
- Add a simple impact or queue-reactive stress test.
- Add a B2 that uses imbalance only to step out of the queue before adverse fills (Lehalle-Mounjid, CDJ) and to cross only when the long-horizon microprice is at or above the ask.

---

### Source access log

- **Opened (full text):**
  - Dayri-Rosenbaum 1207.6325; Lehalle-Mounjid 1610.00261; Huang-Lehalle-Rosenbaum 1312.0563; Cont-Kukanov 1210.1625; Gould-Bonart 1512.03492.
  - Stoikov-Waeber (SSRN copy); Moallemi-Yuan; Moallemi-Saglam; Cartea-Donnelly-Jaimungal (ORA); Lipton et al. 1312.0514; Markov 1409.1442.
  - Almgren slides (Oxford 2020, SwissQuote 2019, PIMS 2016); Stoikov microprice slides.
  - QB microprice whitepaper (public 2 pages); QB FX overview; Traders Magazine 2018; CQG PayUp help; CFTC OCE 2019; Databento explainer; FEDS Note data page.
  - Also downloaded and text-extracted, but not used in the analysis above: Lehalle-Neuman 1704.00847 (signals in optimal trading) and Bechler-Ludkovski 1409.2618 (order-flow imbalance in execution).
- **Abstract or summary only (unverified detail):** Stoikov microprice paper (journal version), Cartea-Jaimungal 2015, Guéant-Lehalle-Fernandez-Tapia 2012, Harris 1998, Aquilina-Budish-O'Neill, Dobrev-Schaumburg, FOW/BestEx article, CME liquidity reports (site did not respond).
