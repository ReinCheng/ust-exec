# B0's cost by size, and what every AI thinks can cut it by half

Claude, 2026-12-12. Simulation and research synthesis; nothing new has been tested on data.

## 1. B0's cost by order size (replay)

- **Replay set-up.**
  - Data: CME order-by-order data for 32 sessions (2026-10-29 to 12-11).
  - Orders: at a random second in every 5-minute window from 08:00 to 15:00 New York, a buy and a
    sell each time.
  - Fills and timing: conservative FIFO, 1 ms latency.
  - Cost: measured against the mid at arrival, **before exchange fees**.
- **Sizing.** Each DV01 size is converted to contracts with front-contract DV01 per contract from
  ust-alpha's cheapest-to-deliver pipeline: ZT USD 36.2, ZF 41.0, ZN 61.6, ZB 127.7 and UB 162.2.
  UB's DV01 is uncertain (one outside estimate is USD 195-235).
- **Files.** Table: `research/b0_cost_curve_2026-12-12.csv`. Figure:
  `research/figures/b0_cost_curve_2026-12-12.png`.

| DV01 per order | ZT (TU) | ZF (FV) | ZN (TY) | ZB (US) | UB (WN) |
|---|---|---|---|---|---|
| 1k | 0.024 bp, USD 25 | 0.010 bp, USD 10 | 0.008 bp, USD 8 | 0.009 bp, USD 9 | 0.011 bp, USD 10 |
| 2.5k | 0.027 bp, USD 66 | 0.012 bp, USD 29 | 0.009 bp, USD 23 | 0.011 bp, USD 28 | 0.013 bp, USD 31 |
| 5k | 0.029 bp, USD 146 | 0.015 bp, USD 73 | 0.010 bp, USD 50 | 0.013 bp, USD 63 | 0.016 bp, USD 79 |
| 10k | 0.034 bp, USD 341 | 0.019 bp, USD 189 | 0.012 bp, USD 122 | 0.016 bp, USD 158 | 0.019 bp, USD 195 |
| 25k | 0.048 bp, USD 1,187 | 0.028 bp, USD 690 | 0.019 bp, USD 466 | 0.025 bp, USD 614 | 0.029 bp, USD 713 |
| 50k | 0.092 bp, USD 4,611 | 0.040 bp, USD 2,005 | 0.026 bp, USD 1,300 | 0.034 bp, USD 1,676 | 0.043 bp, USD 2,155 |

**References.**
- Crossing at once costs 0.10-0.17 bp.
- The next-move look-ahead bound costs, from 1k to 50k DV01:

  | | ZT | ZF | ZN | ZB | UB |
  |---|---|---|---|---|---|
  | Look-ahead bound (bp) | 0.008-0.085 | 0.002-0.036 | 0.001-0.018 | 0.001-0.027 | 0.001-0.034 |

**What the curve says.**
- **Cost rises with size, sharply above 25k DV01.** At 50k, a 1,381-lot ZT order or an 812-lot ZN
  order is larger than the touch.
- **Room left at large sizes is small.** There, the look-ahead bound is close to B0: ZN 0.018
  against 0.026, and ZT 0.085 against 0.092.
- **ZT is the most expensive.** Its FIFO simulation is also only approximate, because ZT matching is
  partly pro-rata.
- **Fees are not included, and they are of the same order as these costs.** One dollar per side is
  0.064 tick in ZN, 0.128 in ZT and ZF, and 0.032 in ZB and UB. A target stated on the desk's
  all-in cost needs a larger cut in slippage.

## 2. What each AI concluded (same brief, all given the replay results)

| AI | Model | Verdict on a 50% cut | Notes |
|---|---|---|---|
| Codex | GPT-6.3 Astra, high, web search | Base case 20-35%, strong case 35-45%, 50% only in some contract and size buckets | 20 ideas; first step: an attribution of where the cost comes from |
| ChatGPT Deep Research | GPT-6.3 Astra, Extra High | A stretch target; its own illustrative combination gives 50%, or 25% if the effects are halved | 22 rules, each about 0.002-0.009 tick a order (unverified) |
| Gemini Deep Research | Gemini 4 Neon High | Most optimistic: 51-60% with a five-layer stack; about 42% for small orders | Modeled, not measured; some claims unverified |
| Fable 5.2 | extra-high effort, read our replay results | 20-30% for ZF, ZN, ZB and UB; 30-45% for ZT; probability of 50% everywhere under 5% | Measured where B0's cost comes from (below) |
| Grok 4.7 | extra-high | 50% only for large FIFO orders, with structural changes; 20-30% for small orders | One arithmetic slip (it called 0.018 "almost the oracle" for ZN, which is 0.007) |
| Antigravity | Gemini 4 Neon High | Quota exhausted; retry scheduled after the reset | |
| Claude | | Agrees with the middle view: about 25-35% is a realistic first target. 50% is plausible for ZT and for large orders, not across the board | |

## 3. Where B0's cost actually comes from (Fable, measured on our replay)

These figures are for the smallest size, on the 17 development days.
- **Small orders end at one of three prices.** About 43-49% are bought at the arrival bid (−0.5
  tick), 49-55% at +0.5, and 1-2% at +1.5 or worse. That 1-2% tail is **44-54% of the cost** in ZF,
  ZN, ZB and UB.
- **Unnecessary crosses** (B0 pays +0.5 where waiting would have given −0.5) are the largest part of
  the gap to the look-ahead bound. They are 1.7% of small ZN orders and 7.0% of small ZT orders.
  About 40-45% of them happen within one second of arrival.
- **Misses are cheap.** After a miss, the re-joined order still fills at the old ask 83-93% of the
  time, so a miss costs 0.07-0.17 tick. A wrong cross costs 1 tick.
- **B0's cross is close to break-even.** It should fire only when the probability of losing the far
  side is above about 0.86-0.93. Its net value over never crossing is about 0 in ZT and 0.004-0.011
  tick elsewhere.
- **The size premium is not a prediction problem.** From the smallest to the largest size, the
  look-ahead bound rises as much as B0 does.
- **Latency.** One millisecond of extra latency costs about 0.006 tick in ZN.
- **Time of day.** 08:00-09:00 New York costs about twice the rest of the day.
- **Release minutes.** 08:30-08:34 and 10:00-10:04 are expensive but hold only 2.4% of orders.

## 4. Ideas, by how many AIs proposed them and by evidence

| Priority | Idea | Who proposed it | Expected saving vs B0 (ticks per order, unverified) |
|---|---|---|---|
| 1 | A threshold map per contract and size, plus an absolute "last few lots" cross rule (cross on the far queue in contracts, not only on the ratio) | all five | ZT 0.03-0.045, ZF 0.015-0.022, ZN/ZB/UB 0.004-0.012 |
| 2 | Cross from fitted probabilities: will the far side clear before we fill, and will a miss be rescued? Inputs: absolute queue sizes, order counts, add, cancel and trade rates (separating trades from cancels), our queue position, our size, our latency | all five | a further 0.003-0.010 |
| 3 | For large orders, keep the resting part's queue priority when crossing part of the order; use a marketable limit that rests its residual, instead of an IOC loop; price the whole walk when the order exceeds the touch | Codex, ChatGPT, Grok, Fable, Gemini | 0.003-0.010 on the largest sizes |
| 4 | Cross-contract confirmation (ZN against ZF, ZB and UB; front against back month), if the lead survives 1 ms | all five | 0.001-0.005 |
| 5 | Multi-level depth and order-flow imbalance; a learned microprice; iceberg and refill detection | all five | 0.002-0.008 each, overlapping |
| 6 | Event-minute and time-of-day rules | all five | 0.002-0.004 on average |
| 7 | Lower latency (0.5 ms instead of 1 ms) | Fable, Gemini | about 0.003 in ZN |
| 8 | Earlier or multi-level placement, resting one tick back, choosing the start time, roll calendars and intercommodity spreads | Codex, ChatGPT, Gemini | Small or negative in this replay; they need the desk's authority to delay or substitute |

## 5. What to do next (in order)

1. **Runs that need no new code.**
   - "Never cross on imbalance", to measure what the cross is worth.
   - A threshold grid by contract and size.
   - Latency of 0.25, 0.5 and 2 ms.
2. **Fix the simulator before measuring the larger ideas.**
   - Large orders loop through many IOCs.
   - Re-join on the book event rather than after the IOC reply.
   - Model ZT's pro-rata allocation.
   - Check queue order against CME's order-priority field.
   - Consider randomized latency.
3. **An attribution report** of B0's cost, by contract and size.
4. **Build ideas 1-3 on the development days.** Pre-register one rule per contract, then read the
   test days (11-23 to 12-04, plus 12-07 to 12-11) once.

## 6. Questions for the owner

- **Does the desk's measured cost include exchange fees?** It matters for what a 50% cut means.
- **What does the desk do when it crosses while an order rests?**
  - Does it cancel and replace, or send a separate IOC?
  - Does it re-join on the IOC reply or on the book update?
- **Large orders.** Are they sent as one order, or sliced?
- **How much discretion does the desk have?**
  - May an order be delayed by seconds or minutes?
  - May the roll month or the contract be substituted?
- **Fills.** Can the desk's real fills be shared to check the replay?
- **More data.** May more MBO history be bought (quote first)? Six weeks is thin for the rare,
  expensive tail.

Full answers (not published; they quote the desk's parameters): `runs/brainstorm/` (Codex, Fable and
Claude's reading notes of the two Deep Research reports) and `runs/*brainstorm-b0*/grok.md`.
