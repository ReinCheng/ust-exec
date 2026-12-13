# Research plan: next-tick prediction and minimum-cost execution in CME Treasury futures

Claude, 2026-12-11. Status: draft for the owner. Nothing has been run yet.

## 1. The question

A parent order arrives: side, size (USD DV01), contract, deadline. How should it be worked so that
the all-in cost is as low as possible? Cost is **implementation shortfall against the arrival mid**:
side x (average fill price - mid at the decision time), in ticks and in yield bp. Unfilled quantity is
charged at the price where it is finally completed.

Two layers:

1. **Short-horizon prediction (the "next tick").** From the order book now, forecast what happens
   next at the touch: which way the mid moves next, how long until it moves, and whether a
   resting order at a given queue position fills before the price moves away.
2. **The execution policy.** Use those forecasts to choose, at every event, between crossing now,
   joining the queue, improving, waiting and cancelling, and how to slice an order larger than the
   touch.

## 2. What we already know (from ust-alpha, 2025-12..2026-11)

- **Crossing cost.** In ZN at USD 3k DV01 (about 45 contracts), crossing costs about 0.11 bp an
  order (EXEC-1, EXEC-2). The book is one tick wide almost all day, and 3k DV01 fits the touch on
  77-100% of orders.
- **Resting orders are adversely selected.** A resting order that fills sees the mid move against
  it by about three quarters of a tick within 60 seconds. "Rest 30 s, then cross" saves only
  0.005-0.011 bp.
- **Queue imbalance predicts the next move.** In the MICRO-PILOT, the information coefficient of
  top-of-book queue imbalance was 0.25-0.31 at 10-60 s. Gating on it (EXEC-1, policy P2) saved
  about a quarter of the crossing cost in a replay. About half of that saving was timing, and the
  replay's fill rule was optimistic.
- **The desk already does better than every policy we have replayed.** Its realised cost (private
  table) is far below both P0 and P2. Beating the desk, not beating "cross now", is the real bar.
  A first job is therefore to understand *why* the desk is cheaper (internal matching? patience?
  better queue position? size?).
- **Matching rules differ by contract.** ZN, ZF, Z3N, TN, TWE, ZB and UB match first in, first out
  (FIFO). ZT (and ZQ) use CME's configurable allocation, part pro-rata. Queue position matters most
  in the FIFO contracts. Tick sizes, from the definitions:
  - ZT, Z3N: 1/256 point;
  - ZF: 1/128;
  - ZN, TN: 1/64;
  - TWE, ZB, UB: 1/32.

## 3. Data

| Data | Range | Use |
|---|---|---|
| Full order-by-order (MBO), 8 roots, front and second contract | 2026-10-29..12-04, 32 files, 17 GB, about 29 million events a day | queue positions, book rebuild, fill simulation, next-tick models |
| Top of book every second (bbo-1s) and trades with the book (tbbo) | 2025-11-30..2026-12-04 | longer-sample L1 models, regimes, out-of-sample checks |
| Desk cost table (private) | - | the benchmark to beat; never printed or committed |

All of it stays read-only in the ust-alpha data folder (`USTEXEC_DATA_ROOT`, `configs/data.toml`). Five weeks of MBO data
is short: it covers the December roll and no FOMC decision day. More MBO
history needs a Databento quote and the owner's approval.

**Sample split (fixed before any model is fitted).**
- MBO development: 2026-10-29..11-21 (about 17 sessions).
- MBO test: 2026-11-23..12-04 (about 9 sessions), read once per pre-registered model.
  (Note added 2026-12-13: data to 12-11 arrived on 12-12 and the five new sessions were added to the
  test set before the first registered read; the reads used 13 sessions. See
  `VERIFY_CODEX_2026-12-13.md`, section 4.7.)
- L1 models: develop on 2025-12..2026-08 and test on 2026-09..12. The MBO test days lie inside that
  L1 test window.

## 4. Work packages

### WP0. Book rebuild and fill simulator (foundation; nothing else is trusted without it)
- Rebuild the L3 book from MBO per contract, then L2 and L1. Check it against bbo-1s and tbbo; the
  pass mark is 99.9% agreement of best bid and best ask at 1-second marks.
- Queue-position simulator for our own child orders, under FIFO (ZN, ZF, ...) and under the
  allocation rule (ZT):
  - **Join.** Our order enters at the back of the queue.
  - **Advance.** It moves up on fills and on cancellations of orders that MBO shows were ahead of it.
  - **Fill.** It fills only when trades consume the queue down to it. No trade-through
    shortcut.
- **Latency.** Decisions use `ts_recv` plus an explicit delay (test 0.5, 2 and 10 ms). Our orders
  reach the book after another delay.
- **Our own impact.** Our crosses consume the displayed depth. Reactions of other traders cannot be
  simulated; report that bias.
- **Tests.** Every feature gets a causality test. The simulator gets hand-built books with known
  answers.

### WP1. Next-tick prediction
Targets, per contract, at every book event or on a 100 ms grid:
- the sign of the next mid change, and the time until it happens;
- whether the bid queue or the ask queue empties first;
- the probability that an order at queue position q fills before the mid moves away (this is the
  number the policy needs);
- the markout of a fill: the mid 1 s, 10 s and 60 s after it.

Features, all strictly causal:
- **Queue sizes.** Queue imbalance at the touch and at levels 1-3. Queue sizes against their usual
  size at that hour.
- **Order flow.** Order-flow imbalance (Cont, Kukanov and Stoikov 2014), rates of adds, cancels and
  trades at the touch over 0.1-5 s, and the sizes and aggressor sides of recent trades.
- **MBO-only.** How many orders and how large they are in each queue (one large order behaves
  differently from many small ones), cancel-to-add ratios, and the age of the orders at the front of
  the queue.
- **Other contracts.** Lead and lag across contracts (ZN against ZF and TN, front against second
  contract, cash-hour events).
- **State.** The spread state, time since the last mid change, time of day, and event windows.

Models, from simple to complex. A model is kept only if it beats the simpler one on the development
days by cross-validation by day:
1. imbalance-only logistic (the benchmark);
2. logistic with the full feature set;
3. gradient boosting;
4. queue-reactive models (Huang, Lehalle and Rosenbaum 2015) or Hawkes models for the fill
   probabilities.

Metrics: log loss, AUC, and calibration, by contract, hour and volatility tercile. A forecast is only
useful if it changes a decision, so WP1 is judged finally through WP2.

### WP2. Execution policy
- **Single-clip policy** (order fits the touch). At each event choose cross, join, or wait, or cancel
  and re-join. Benchmarks:
  - P0: cross now;
  - P1: rest T seconds, then cross;
  - P2: the imbalance-gated policy (close to the desk's own description);
  - P3: the WP1 forecast policy, cross when the predicted cost of waiting (fill probability x
    spread saved - adverse markout - risk of the price moving away) is worse than crossing.
- **Parent orders larger than the touch** (10k-50k DV01). Compare TWAP and participation-rate
  slicing with an optimal schedule (Almgren and Chriss 2000, Obizhaeva and Wang 2013), using the
  book's measured resilience.
- **Two kinds of order.**
  - Random-direction orders measure pure execution.
  - Orders that come from a real signal lose part of the saving: the signal may already agree with
    the book, and waiting costs alpha.
- **Outputs.**
  - Cost against size and urgency, per contract.
  - The saving of each policy over P0 and over the desk benchmark, with day-clustered t and the
    simulator-bias bounds.

### WP3. Honest checks
- **One read.** Every policy is pre-registered and read once on the MBO test days.
- **Stress.** Each policy is re-run with pessimistic fills: we join behind all hidden size and get
  no credit for cancels ahead of us. A policy that only wins under optimistic fills is rejected.
- **Hard windows.** The roll period and event minutes (08:30 data, auctions, the 15:00 settlement)
  are reported separately.

## 5. What would make this worth it

- Savings are reported in bp an order and in USD a year at the desk's real volume. The owner supplies
  the volume, or we assume it.
- The honest prior: crossing a one-tick book costs half a tick, and the desk already does better.
  The upside is a fraction of a tick on each order. It matters only if volume is large.
- The most useful thing the desk could share is its own fill records: child orders, times, prices,
  passive or aggressive. With those we can measure the desk's real cost from arrival and test any
  new policy against the desk itself. Without them, the desk table is a single average number.

## 6. Order of work

1. WP0 book rebuild and checks (ZN first, then ZF, ZT, UB).
2. WP1 on ZN: imbalance benchmark, then richer features.
3. WP0 fill simulator and WP2 single-clip policies on ZN.
4. Extend to the other contracts and to parent orders.
5. WP3 test-day reads, then a written report.
