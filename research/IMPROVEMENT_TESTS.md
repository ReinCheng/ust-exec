# Every AI's proposed improvement, and how each is tested

Claude, 2026-12-12. Sources: Codex (GPT-6.3 Astra), ChatGPT Deep Research, Gemini Deep Research,
Fable 5.2 and Grok 4.7 (`research/BRAINSTORM_2026-12-12.md`).

**Owner's constraints (2026-12-12).**
- Costs are before fees, and the desk pays no fees.
- When B0 crosses, it cancels and replaces. After a miss it goes to the back of the new queue.
- Large orders are sent at once and fully passive. Slicing or delaying by seconds or minutes would be
  allowed.
- No new data.
- **Target: at least 50% lower average cost than B0.**

**Method.**
- Every rule is replayed on the same arrivals as B0: 17 development days, 5 contracts, and order
  sizes of USD 1k, 2.5k, 5k, 10k, 25k and 50k DV01.
- Costs are paired against B0 order by order.
- Outputs: `research/<wave>/improvements.csv` and the curve figure.
- The test days (11-23..12-11) are read once, for the final combined rule only.

**Simulator change for wave 1.** When an order has already taken a far level, its far touch is now
the next level with liquidity left. Previously it looped on the empty level, which Fable flagged.
B0 is re-run under the same simulator.

## Wave 1: rules that need no fitted model

| Test name | Idea | Proposed by |
|---|---|---|
| `never_cross` | Never cross on imbalance (measures what B0's cross is worth) | Fable |
| `th+0.03`, `th+0.05`, `th+0.08` | Stricter threshold | all |
| `last5`, `last20` | B0, plus cross when the far queue is at most N lots | Codex, ChatGPT 01, Gemini A1, Grok 1, Fable R1 |
| `lastonly10`, `lastonly30` | Cross only on the absolute far size | as above |
| `race20`, `raceonly20`, `raceonly50` | Cross when the far queue ≤ k × the expected traded volume in one latency (depletion race) | Codex 3, ChatGPT 02/04, Gemini A3, Grok 2, Fable R2 (simple form) |
| `hold20`, `hold100` | Do not cross while 20 / 100 lots or fewer are ahead of us (protect a near-front order) | ChatGPT 06, Codex 7, Gemini A4, Grok 3 |
| `partial_keep` | Keep the resting order and its priority while the IOC is out | Codex 4, ChatGPT 11, Fable R6, Grok 4 |
| `limit_far` | Cross with a limit at the far price; the residual rests there, first in the new queue | Fable R5, Grok 4, Gemini B6 |
| `slice10`, `slice25` | Show only 10% / 25% of the touch and refill from the back of the queue | Codex 14, ChatGPT 14, Gemini B5, Grok 5 |
| `fast_rejoin` | Re-join without waiting for the IOC reply | Fable R5 |
| `exclown` | Leave our own size out of the imbalance | ChatGPT, Gemini |
| `combo_lf_pk_th5` | Stricter threshold, plus `limit_far` and `partial_keep` | aggregation trial |
| References | `cross_now`, and `ORACLE_next_move` (look-ahead bound, not a rule) | |

## Wave 2: needs fitted models or a larger simulator (next)

| Idea | What is needed | Proposed by |
|---|---|---|
| Threshold map by contract × size × time of day × volatility | Fit on development days, using the wave 1 grid | all |
| Probability of the far side clearing (flip) and of a miss being rescued, from queue sizes, counts, add/cancel/trade rates and queue position | Labeled events from MBO; a logistic or small tree model; a hook in the simulator | Fable R2, Codex 2, ChatGPT 02/10, Gemini A8 |
| Order-flow imbalance, multi-level depth, learned microprice | Features in the same model | Codex 5/9/15, ChatGPT 05/07, Gemini A5/A7 |
| Iceberg and refill detection | Order-ID refresh flags | Codex 8, ChatGPT 19, Gemini |
| Cross-contract lead (ZN against ZF, ZB and UB; front against back month) | A replay of several instruments at once | all |
| Event windows and 08:00-09:00 rules | Event calendar; a delayed start | all |
| Start-time choice (delay by seconds or minutes) | A delayed-start policy; the owner allows it | Codex 10, ChatGPT 17, Gemini |
| Latency of 0.25, 0.5 and 2 ms | Re-runs only | Fable R8 |
| ZT pro-rata allocation | A new fill model for ZT | Codex 11, Grok 12, Fable R10 |
| Ladders, resting one tick behind, roll calendars and intercommodity spreads | Two-order support; spread books | Codex 12/16/18/19, ChatGPT 15/16/22, Gemini B |
