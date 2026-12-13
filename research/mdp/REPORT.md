# Data-driven optimal policy by dynamic programming (ZN and ZF, small orders)

Claude (Opus 5.5) research agent, 2026-12-12. Development days only (2026-10-29..11-20, 17
sessions); no test day was read or replayed. Saved by the orchestrator, because the agent could not
write Markdown files.

## Set-up

- **Orders.** One clip that fits the touch: USD 1k, 2.5k, 5k and 10k DV01. Sells mirror buys.
- **Cost.** Implementation shortfall, plus a tiny time charge so that every order finishes.
- **State** (`src/ustexec/mdp.py`): 18,144 causal cells. The variables are:
  - size;
  - spread (1 tick, or 2 ticks and more);
  - imbalance (6 buckets);
  - far depth;
  - status: no order, at the touch (three queue-position buckets), alone inside the spread, or behind
    the touch (two buckets);
  - volatility (mid changes in the last 5 s);
  - drift (2 s);
  - the other contract's adverse move over (t − 6 ms, t − 1 ms]: ZF for ZN, ZN for ZF;
  - the number of adverse moves since arrival.
- **Actions:**
  - touch;
  - inside (when the spread is wide);
  - behind;
  - cross (a FAK at the far touch);
  - wait.

  A table of all-B1 actions reproduces `wide_never` order for order.
- **Data** (`scripts/mdp_collect.py`). About 7.3 million transitions per contract, from two logging
  policies: pure B1, and B1 with one random deviation per order. A shadow cross (a FAK scored 1 ms
  later, without changing the order) was sent at every decision epoch.
- **Fitting.** Cross-fitted by day: odd and even positions in the sorted day list.
- **Solvers** (`scripts/mdp_fit.py`):
  - value iteration on the empirical transition model (`mdp`);
  - one policy-improvement step from B1 with realized returns (`mdppi`);
  - the same step on aggregated states (`mdppic`).

  An action replaces B1's only with at least 300 samples and 3 cluster-robust standard errors.

## Findings

**Advantage over B1** (ticks per lot; positive is better):

| Action and state | ZN | ZF |
|---|---|---|
| Cross, at the touch | −0.43 to −0.67 | −0.42 to −0.61 |
| Cross, at arrival | −0.48 | −0.46 |
| Cross, imbalance 0.9-0.95 and no adverse move | −0.050 | −0.031 |
| Cross, imbalance ≥ 0.95 and no adverse move | −0.082 | −0.039 |
| Wait or behind | within ±0.02 | within ±0.02 |

**Fitted tables.**
- They change only 0-13 of 18,144 states.
- The `mdppi` changes are almost all "cross" in a crossed simulator state. There, crossing adds have
  partly filled our virtual order and the remainder sits at the real ask price. This is a simulator
  matching edge case, not a market signal.

**Backtest** (17 days, seed 2, jitter 300 s, 1 ms; pooled equal weight over ZN and ZF × 4 sizes):

| Policy | Cut vs B0 | Cut vs B1 |
|---|---|---|
| B1 | 21.9% (t 3.0) | — |
| `mdp` | 20.4% | −1.9% (t −2.3) |
| `mdppi` | 21.3% | −0.8% (t −1.4) |
| `mdppic` (ZF only) | 16.2% | −0.2% (t −0.3) |

- **Stress `cancel_advances=False`:** every variant is within ±2.3 points of B1.
- **Stress `crossadd_credit=0.5`:** `mdppic` gains on ZF at 5k and 10k, but only through crosses in
  the crossed simulator state.

**Why value iteration over-promises.** It is state aliasing. The no-order cell is visited mostly at
fresh, quiet arrivals, so the model "teleports" the order into a cheaper state. The model's own value
of B1 matches the backtest.

## Verdict

- **In this state and action space, B1 is the dynamic-programming optimum** for small ZN and ZF
  orders, within the noise of 17 days.
- **Crossing never pays,** even at imbalance ≥ 0.95 and with the 1-5 ms cross-contract lead.
- **The 50% target is out of reach here.** The remaining cost is the arrival race, which no
  observable state moves enough to change a decision.

**Files.**
- Code: `src/ustexec/mdp.py`, the table policy in `src/ustexec/sim.py`, `tests/test_mdp.py`.
- Scripts: `scripts/mdp_collect.py`, `mdp_fit.py`, `mdp_summary.py`, `mdp_advantage.py`, and
  `replay_b0.py --set mdp`.
- Outputs: `research/mdp/*.csv` and `research/mdp/backtest/summary_micro.csv`.
