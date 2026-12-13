# The optimal execution policy as a control problem: model, solution, estimation, ceiling

Claude (Fable 5.2), 2026-12-12. Answer to `private/briefs/optimal_control_2026-12-12.md`.

**What I used.** The brief, `src/ustexec/sim.py`, `scripts/replay_b0.py`, the saved development-day replays
(`ust-exec-wt/runs/final_check`, `runs/large_hyb`), and new read-only analyses on the 17 development days
(2026-10-29..11-20). No test day was read or replayed. No repository file was edited. Scripts are in
`runs/math/fable_scripts/`, small outputs in `runs/math/fable_data/` (section 8).

**How to read the claims.**
- **Proved** = follows from the stated model assumptions.
- **Measured** = computed on the development days, in this simulator (1 ms latency, no impact). In-sample unless it
  says "out-of-fold" (four folds of whole days).
- **Estimated** = my judgement from the two above.
- Costs are ticks per order against the arrival mid, before fees. Buy orders are described; sells are the mirror.
  `I` is our side's share of the touch (for a buy, bid / (bid + ask)), so a high `I` means the far side is thin.
  B0's θ and S are never stated.
- The owner's primary benchmark since 2026-12-12 is the arrival weighted mid. A buy and a sell arrive together in
  every replay, so every mean and every percentage cut in this note is identical against either benchmark (checked on
  the saved rows). Only the dispersion and the by-state tables differ; where it matters the text says which is used.

---

## 0. Bottom line

1. **Cost is a fill premium, and nothing else (proved, then measured).** For any policy, expected shortfall against
   the arrival mid equals the expected premium of the fill price over the efficient price just after the fill, plus a
   term that depends only on the arrival state. Measured: B1 in ZN costs 0.0146 tick; its premium against the mid
   60 s after each fill is 0.0164. The "51% at −0.5, 47% at +0.5, 2-3% at +1.5" picture is noise around that premium.
   Even the +1.5 tail has a premium of about zero in ZN: those orders were unlucky, not badly executed.
2. **The right unit of account is η, the uncertainty-zone parameter, 0.03-0.05 tick here (measured).** Only 6-9% of
   level changes continue; 91-94% reverse. That gives η = 0.032 (ZN, ZB), 0.041-0.043 (UB, ZT, TN), 0.052 (ZF). A
   passive fill taken at the moment its level clears costs exactly +η in the model, and the measured premium of B1's
   arrival-level fills is 0.023, 0.050, 0.040 and 0.037 tick in ZN, ZF, ZT and UB. The other half-tick is a rent that
   goes to queue priority, which a newly arrived order does not have.
3. **In these units: B0 pays 0.8-1.7 η and B1 pays 0.45-0.9 η at 1k DV01.** B1 already sits at the price every
   available fill has for a late joiner. That is why a rule this simple captures what it does: it removes the one
   action with a higher premium (crossing) and keeps the rest.
4. **The optimal policy has six switches, and every one that could be tested sits where B1 already has it
   (measured).** I ran the first sweep of policy iteration on the main switches, with paired replays of 42,432 orders
   per contract:
   - **Cross at arrival:** worse than B1 in every imbalance bucket in ZN, ZF, ZT and UB. The best bucket (far side
     5-10% of the touch) loses 0.04-0.15 tick. A fitted rule with 30 features, cross-instrument included, crosses
     0.0-0.2% of orders and gains 0.0000 out-of-fold.
   - **Hold instead of chase after an adverse move:** worse on average for 10 ms, 100 ms, 1 s and 5 s holds, and the
     advantage is not predictable (out-of-fold correlation −0.03 to +0.01). Every fitted hold rule loses.
   - **Cross the deep part of a large order, keeping queue priority:** worse than never crossing at 1k, 10k and 50k in
     ZF and ZT, monotonically in the threshold.
   - **B1's premium by arrival state:** not predictable (out-of-fold correlation −0.02 to +0.04 in four contracts). No
     arrival state is a predictably bad time to join.
5. **So the true optimum of the problem this simulator can represent is B1 plus thin corrections.** My estimate
   of the optimum against B0, on the pre-registered statistic (four FIFO contracts, equal weight): **about 26%
   (range 23-30%) where B1 has 22.6% on development days**, and 45-48% in ZT where B1 has 45%. Against B1 itself
   the optimum is worth 0-0.003 tick per order, which 17 days cannot distinguish from zero.
6. **A 50% cut across the board is not available to any policy under the stated constraints (estimated; the argument
   is in section 5).** It needs something the brief rules out or the simulator cannot show: queue priority before
   the order arrives, netting of opposite parent orders inside the desk, speed of tens of microseconds, or (for large
   orders only) gains from controlling the shown size.
7. **For large orders the simulator's optimum is not evidence about the real one.** A first event study says the
   market prices roughly 15-50% of a large displayed add as if it were ordinary depth. For an 800-lot ZN order that is
   a drift of 0.02-0.06 tick against us, as large as the order's whole simulated cost. B0 and B1 both show everything,
   so their ratio is unaffected, but the optimal display size is.

---

## 1. The model

### 1.1 Objects and units

- Tick = 1. Best bid `b`, best ask `a`, spread `s = a − b`, mid `m`.
- Queue sizes at levels 1-2: `Qb1, Qb2, Qa1, Qa2`. Our side's share `I = Qb1 / (Qb1 + Qa1)`.
- Parent order: buy `R0` contracts, arriving at `t = 0`. Remaining `R`, elapsed time `e`.
- Latency `ℓ` (0.5-1 ms): an action decided at `t` acts on the book at `t + ℓ`.
- Efficient price `X_t`: unobserved, a martingale for the filtration that includes all trades (ours too).

### 1.2 State

`x = (M, Z, Y)`.

| Block | Variables | Meaning |
|---|---|---|
| Market `M` | `s`, `Qb1`, `Qb2`, `Qa1`, `Qa2` | Spread and queue sizes at levels 1-2, both sides |
| Regime `Z` | `v` | Volatility state: level changes in the last 60 s |
| | `g` | Drift or flow state: decayed (trade + cancel − add) at the far touch minus the same at ours |
| | `u`, `d` | Time since the last level change, and its direction relative to us |
| | `c` | Cross-instrument signal: signed move of the other contracts' weighted mids over the last 50 ms and 1 s, as of `t − ℓ` |
| Private `Y` | `R`, `e` | Remaining quantity and elapsed time |
| | `(k_j, r_j, n_j)` per resting child | Level offset from our touch, shown size, lots ahead (FIFO). ZT adds the pro-rata share `r_j / (Q + r_j)` |
| | pending | Actions in flight during the latency |

The arrival mid is not a state variable: cost is translation invariant, so the value function is written against the
current mid (section 2.1).

### 1.3 Actions

Decisions are taken at exchange events, as in `sim.py`.

| Action | Parameters | Notes |
|---|---|---|
| REST | level `k` ∈ {+1 inside the spread (only if `s ≥ 2`), 0 touch, −1, −2}; size `r ≤ R` | Joins the back of that level after `ℓ` |
| CANCEL | which child | Gives up its queue position |
| TAKE | size `x`; limit price; FAK or rest the residual | Residual resting at the far price is first in the queue that forms there |
| WAIT | none | Includes "do not re-peg yet" after the touch has moved away (HOLD) |

B0 is: REST(0, R); TAKE(R, a, FAK) when `I ≥ θ` with own size counted; CANCEL and REST(0) when the bid moves away;
sweep at the stop. B1 removes the TAKE and adds REST(+1) when `s ≥ 2`.

### 1.4 Dynamics

**(a) Efficient price and quotes: uncertainty zones.** Following Robert and Rosenbaum [RR11] and Dayri and
Rosenbaum [DR15], the quote state is an integer `k` (bid `k`, ask `k + 1`) and it changes only when `X` leaves a zone
wider than the tick:

- `k → k + 1` when `X` reaches `k + 1 + η` (the ask is cleared when the efficient price is η above it);
- `k → k − 1` when `X` reaches `k − η`.

`η ∈ (0, ½]` is the one parameter. A small η means a large-tick contract: quotes flicker between two states while `X`
sits near a tick.

**(b) Queues: queue-reactive intensities.** Following Huang, Lehalle and Rosenbaum [HLR15], limit orders, cancels and
market orders at each queue are point processes with intensities that depend on the state:
`λL_i(M, Z)`, `λC_i(M, Z)`, `λM_i(M, Z)`, with mark (size) distributions. The intensities are the bridge between (a)
and what we see: the far queue drains as `X` approaches its exit.

**(c) Level changes: an empirical kernel, not regeneration.** Cont and de Larrard [CdL13] redraw both queues from a
stationary law after a depletion. Here that is wrong in an important way (section 6, D2). In 29-42% of level
changes the new touch appears in the same exchange event as the clearing, so it is the remainder of the aggressive
order that cleared the old level; in the others it appears after a median 38-108 microseconds. So the kernel
`K(M' | M, Z, clearing event)` is estimated as it is: a small fresh queue on one side, the old second level on the
other.

**(d) Our orders.**
- FIFO (ZF, ZN, TN, ZB, UB): `n_j` falls by trades at our price and by cancels of orders ahead; we fill when `n_j = 0`
  and more sell volume arrives, or on any trade through our price.
- ZT (the brief's 40% FIFO, 60% pro rata): each trade of size `T` at our price gives us about
  `0.6 · T · r / (Q + r)` at once and sends the rest through the FIFO queue. The split and CME's rounding rules must
  be checked against the current CME notice before any ZT number is trusted (section 4.2, item 7).
- A resting child that becomes alone at its price trades with the next opposite order priced there (the simulator's
  `crossadd`).

**(e) Latency.** In the `ℓ` after a decision the state moves on. Two probabilities carry everything:
`π_ℓ(x)` = P(the far touch is gone before a TAKE arrives), and the size of a fresh level when a REST arrives.

### 1.5 Objective

Minimise, over non-anticipating policies that complete by `T`:

`J(x0) = E[ Σ_k q_k (P_k − m_0) ] / R0  +  φ · E[τ]  +  κ · (tail term)`

- `(P_k, q_k)` are the fills, `τ` the completion time.
- `φ` is a time penalty and `κ` a tail penalty (for example on the 95th percentile). The owner's primary metric is the
  mean, so the base case is `φ = κ = 0` with the hard stop `S` and horizon `T` kept as constraints.
- Against the owner's weighted-mid benchmark, subtract `μ_0 − m_0 = (I_0 − ½)·s_0` for a buy. That term does not
  depend on the policy, and it cancels between the buy and the sell that arrive together.

### 1.6 Assumptions

| # | Assumption | Shared by the simulator? | Where it bites |
|---|---|---|---|
| A1 | No market impact: our orders change nobody's behaviour | Yes | Large orders (section 2.8). False in reality |
| A2 | `X` is a martingale; quotes follow it through zones of half-width η | Not assumed; the data agree (section 6) | Makes cost a premium |
| A3 | State-dependent Markov intensities for adds, cancels, trades | Not needed by the replay | Needed only for the model-based solver |
| A4 | We join the back of the queue; cancels ahead advance us | Yes (`cancel_advances` stress turns it off) | Queue position |
| A5 | Displayed depth is all there is; no hidden size | Yes | TAKE |
| A6 | A lone resting child trades with the next opposite order at its price | Yes (`crossadd_credit` stress) | Large orders: 50-75% of their fills |
| A7 | Fixed latency `ℓ` for every message | Yes | Fresh-level races |
| A8 | The order must complete; no pre-positioning before arrival | Yes | The ceiling (section 5) |

---

## 2. The Bellman equation and the structure of the optimal policy

### 2.1 Bellman equation

Let `t_n` be the event times and `W(x)` the minimal expected remaining cost, in ticks × contracts, measured against
the current mid. With `F_n` the quantity filled in `(t_n, t_{n+1}]`:

```
W(x) = min over a in A(x) of
       E[  sum over fills in (t_n, t_{n+1}]  q (P − m_n)          cash paid against the current mid
         + (R − F_n) (m_{n+1} − m_n)                               the unfilled part re-marked to the new mid
         + phi R (t_{n+1} − t_n)                                   optional time penalty
         + W(x_{n+1})                                   | x_n = x, a ]
W(x) = 0                      if R = 0
W(x) = sweep cost(x)          if e >= T or the stop is hit
```

Expected shortfall is `W(x0) / R0`. In continuous time this is a quasi-variational inequality, because REST, CANCEL
and TAKE are impulses with no running cost:

```
min{  L W(x) + phi R ,   min over impulses a of [ c(x, a) + W(G_a x) ] − W(x)  } = 0
```

`L` is the generator of the market and of our resting orders left alone. It has three kinds of jump: a queue event; a
fill of ours, which pays `−s/2` per lot at the touch; and a level change, which re-marks `R` by ±1 tick. `G_a x` is
the state after impulse `a`, and `c(x, a)` its immediate cash cost against the mid (`+s/2` per lot taken).

For a small order that fills at once, write `w(x) = W(x)/R`:

```
w(x)      = min{ w_take, w_rest, w_improve, w_behind, w_hold }
w_take    = (1 − pi_l)(s/2) + pi_l (cost after a miss)
w_rest    = E[ 1{fill before the next event}(−s/2) + 1{no fill}( dm + w(x') ) ]
```

### 2.2 Proposition 1: cost is a fill premium (proved under A2)

For any admissible policy with fills `(τ_k, P_k, q_k)`:

`E[ Σ q_k (P_k − m_0) ] / R0  =  E[X_0 − m_0 | x_0]  +  E[ Σ q_k (P_k − X_{τ_k}) ] / R0`

Proof: add and subtract `X_{τ_k}` and `X_0`; `E[X_{τ_k} − X_0] = 0` by optional stopping (fills are stopping times and
the horizon is bounded).

- **First term: benchmark bias, policy-independent.** Measured slope of the 60 s signed mid drift on `(I_0 − ½)`:
  1.18 in ZN and UB, 1.09 in ZF, 0.73 in ZT. So the weighted mid under-adjusts by 9-18% in the FIFO contracts and
  over-adjusts by 27% in ZT. Trend, volatility and cross-instrument features add nothing to this forecast at a random
  time (out-of-fold correlation in ZN 0.219 with imbalance alone and 0.218 with everything; in ZF 0.173 and 0.180).
  The fitted `m + g(I)` is the micro-price of Stoikov [S18]; it is the right arrival benchmark.
- **Second term: the premium `ψ = P − X_τ`.** It is the only thing a policy controls. `X` is the fair price of
  Avellaneda and Stoikov [AS08]; the difference from market making is that our inventory is one-sided and must reach
  zero.

**Measured check** (1k DV01, arrivals every 20 s, 42,432 orders per contract; `X_τ` proxied by the mid 60 s after
completion). These means differ from the 5-minute-arrival runs within sampling error (s.e. 0.010 per cell there).

| | ZN | ZF | ZT | UB |
|---|---:|---:|---:|---:|
| B1 cost against the arrival mid | 0.0146 | 0.0302 | 0.0286 | 0.0294 |
| B1 premium against the mid 60 s after the fill | 0.0164 | 0.0308 | 0.0304 | 0.0327 |
| B0 cost | 0.0240 | 0.0436 | 0.0767 | 0.0410 |
| B0 premium (60 s) | 0.0281 | 0.0455 | 0.0796 | 0.0418 |

Consequences:
1. A fill at the arrival bid (−0.5) is not a win and a fill one level up (+0.5) is not a loss. Both are priced close to
   the efficient price at the time (table in 2.3).
2. A policy can only gain by choosing fills with a lower premium. Waiting, timing and patience are worth nothing by
   themselves. Measured: fixed limit orders with a 1.5-3 tick stop cost 0.09-0.33 tick in ZN (t = 5-25 against B1).
3. The noise in cost (standard deviation 0.55 tick per order) is the martingale term. Policies should be compared on
   paired orders, never on separate samples.

### 2.3 Proposition 2: η is the unit of account (proved under A2 and 1.4(a))

Let `X` be a continuous martingale.

1. **Flicker.** After an up-move `X = k + 1 + η`. A reversal needs a fall of `2η`, a continuation a rise of 1. So
   P(continuation) = `2η / (1 + 2η)`, and `η̂ = N_c / (2 N_a)` (continuations over twice the alternations), which is
   the estimator of [RR11].
2. **A fill at the clearing costs +η.** Level `b` clears when `X = b − η`. A passive buyer who is filled only then pays
   `ψ = b − X = +η`. A buyer filled earlier, while `X > b`, has `ψ < 0`: that is the rent of queue priority. Dayri and
   Rosenbaum put the average market-maker profit per trade at `½ − σ/√M ≈ ½ − η` ticks, and the ex-post cost of a
   market order at `½ − η` [DR15].
3. **The cheapest possible take costs −η,** an instant before the far level clears (`X = a + η`). A take at a random
   time costs ½.
4. **Rescue.** After an adverse move our re-joined bid at the old ask is cleared, and we are filled, before the next
   up-move with probability at least `1 / (1 + 2η)`. So the miss cost is `ε = (1 − r)·L ≈ 2η·L`, a few η.

**Measured.**

| | ZT | ZF | ZN | TN | ZB | UB |
|---|---:|---:|---:|---:|---:|---:|
| Level changes per day, 08:00-15:00 NY | 6,954 | 7,674 | 6,626 | 7,352 | 5,102 | 5,117 |
| P(continuation) | 0.077 | 0.094 | 0.060 | 0.080 | 0.060 | 0.076 |
| **η̂** (ticks) | 0.042 | 0.052 | 0.032 | 0.043 | 0.032 | 0.041 |
| Share of level changes within 10 ms of the previous one | 31% | 31% | 35% | 28% | 31% | 31% |
| B1 premium, fills at the arrival level (60 s; s.e. 0.008-0.010) | 0.040 | 0.050 | 0.023 | | | 0.037 |
| B1 premium, fills one level up after a chase | 0.030 | 0.009 | 0.010 | | | 0.030 |
| B1 cost at 1k, in units of η̂ (sparse arrivals, 2,856 orders) | 0.58 | 0.72 | 0.45 | | 0.57 | 0.92 |
| B0 cost at 1k, in units of η̂ | 1.71 | 0.96 | 0.78 | | 0.90 | 1.23 |
| B1 cost at 50k, in units of η̂ | 3.9 | 2.9 | 1.5 | | 1.9 | 2.0 |

- The arrival-level fills cost η almost exactly in ZF, ZT and UB, and 0.7 η in ZN. Point 2 is what the data show.
- B1's total is below η because a share of its fills come before the clearing, as cancels ahead move it up the queue.
- Everything B0 and B1 differ by is a fraction of η. That is the scale of the whole problem: 0.03-0.05 tick.

### 2.4 Proposition 3: the crossing boundary (proved for a unit order)

Let `f(x)` = P(we fill at our price before the far side clears), `p = 1 − f`, `r` = rescue probability after an
adverse move, `L` = extra cost when not rescued, `ε = (1 − r)·L`, and `π_ℓ` = P(the far touch is gone when our TAKE
arrives). Then

```
w_rest = 1/2 − f + (1 − f) eps            w_take = 1/2 + pi_l eps

TAKE is optimal  iff   p > p* = (1 + pi_l eps) / (1 + eps)
gain of a TAKE         G = (p − pi_l) eps − (1 − p)   <=  eps
```

With `π_ℓ = 0` this is the known `p* = 1/(1 + ε)`: 0.855 (ZT), 0.891 (ZF), 0.931 (ZN), 0.901 (ZB), 0.886 (UB), from
the average rescue rates in `runs/brainstorm/fable.md`.

**Comparative statics.**

| Moves | Effect on the boundary | Why |
|---|---|---|
| Rescue probability `r` down (trend against us, burst of volatility, other contracts moving the same way) | `p*` down: cross earlier | `∂p*/∂ε = −(1 − π_ℓ)/(1 + ε)² < 0` |
| Latency or event rate up | `p*` up: cross later or never | `∂p*/∂π_ℓ = ε/(1 + ε) > 0`. Volatility therefore pulls both ways. Lehalle and Mounjid [LM17] find the same in their model: latency removes the value of imbalance signals |
| Fewer lots ahead of us | `p` down: never cross near the front | `f` rises as `n` falls (Lemma, 2.7) |
| Remaining size `R` up | `p*` down for the deep units | Their `f` is small and a large remainder is rescued less often (2.8) |
| Deadline near (`e → T`) or time penalty `φ > 0` | `p*` falls to 0 at `T` | Forced completion, as in Cartea and Jaimungal [CJ15] |
| Spread `s ≥ 2` | TAKE is dominated by REST(+1) unless `ϑ` is very low | 2.6 |

**In imbalance terms.** In the diffusion limit of Cont and de Larrard [CdL12], with correlation `ρ` between bid and
ask queue changes and `c = sqrt((1 + ρ)/(1 − ρ))`:

```
p_up(I) = 1/2 + arctan( c (2I − 1) ) / ( 2 arctan c )
theta*  = 1/2 + tan( (2 p* − 1) arctan c ) / (2 c)
```

For `ρ = 0`: `p* = 0.93 → θ* = 0.90`, and `p* = 0.86 → θ* = 0.82`. This is a guide only; the measured map is used.

**Why the region is empty here (measured, 1k DV01, new arrivals, 1 ms).** TAKE at arrival and then B1, against B1.
The TAKE is a limit one tick through the far touch, so it always fills; when the touch has gone it pays the next
level.

| Our share of the touch at arrival | ZN | ZF | ZT | UB |
|---|---:|---:|---:|---:|
| 0.5-0.6 | −0.41 | −0.43 | −0.46 | −0.41 |
| 0.8-0.9 | −0.094 | −0.128 | −0.244 | −0.101 |
| **0.9-0.95** (far side 5-10% of the touch) | **−0.041** | **−0.075** | **−0.150** | **−0.082** |
| 0.95-1.0 | −0.086 | −0.211 | −0.188 | −0.175 |
| Standard error in the last two rows | 0.015-0.018 | 0.013-0.017 | 0.008-0.009 | 0.016-0.022 |
| `f` = P(fill at the arrival price) under B1, 0.9-0.95 | 0.084 | 0.127 | 0.203 | 0.102 |
| `f`, 0.95-1.0 | 0.059 | 0.090 | 0.126 | 0.059 |
| `π_ℓ` = P(far touch gone within 1 ms), 0.9-0.95 | 1.6% | 2.0% | 0.5% | 3.0% |
| `π_ℓ`, 0.95-1.0 | 9% | 29% | 17% | 21% |
| ε implied by the 0.9-0.95 row and the formula | 0.05 | 0.06 | 0.07 | 0.02 |
| Fitted rule, out-of-fold: orders crossed; gain | 0.05%; −0.0002 | 0.01%; 0.0000 | 0.2%; −0.0001 | 0.0%; 0.0000 |

(negative = crossing is worse, in ticks)

- **`p` never clears the bar.** Even at the most extreme book `p = 1 − f` reaches only 0.87-0.94, which is about the
  average `p*`.
- **The bar is higher exactly there.** Solving the formula for ε in the 0.9-0.95 row gives 0.02-0.07, below the
  averages of 0.07-0.17. The move that follows a thin far side is usually the flicker of 2.3, and it is reversed. So
  `p*` is 0.94-0.98 in the states where `p` is 0.80-0.92.
- **Latency takes the rest.** In the last row the far side is gone within 1 ms 9-29% of the time. With ZN's average
  ε the formula gives `G = (0.94 − 0.09) × 0.074 − 0.06 = +0.004` at best; with the implied ε it is −0.02. The
  measured −0.09 to −0.21 in that row is larger because this TAKE pays the next level on a miss; a FAK at the touch
  would lose about 0.02-0.08 by the formula.
- By the Lemma in 2.7, a region that is empty for a new arrival is empty for an order that has been waiting.
- So "never cross on a book signal" is not a heuristic. It is the solution of the stopping problem at this latency.
  What remains of TAKE is the backstop: the stop, the horizon, and whatever urgency `φ` the desk adds.

### 2.5 Proposition 4: chase or hold after an adverse move

After the ask clears, the book is `(b + 1, b + 2)` and our order is still at `b`.

- CHASE (B1): `w_chase = ½ + ε` against the old mid.
- HOLD for `H`, then chase if the level has not come back: with `P_rev(x)` the probability that it comes back within
  `H`, `G_h` the saving when it does, and `Λ_h` the extra cost of a late chase (worse place in a queue that has
  formed, or a second tick):

```
HOLD is optimal  iff   P_rev(x) G_h(x) > (1 − P_rev(x)) Lambda_h(x)
```

**Under 1.4(a) the two sides balance (proved for fills at the clearing).** A level that "comes back" does so because `X` fell by `2η`,
not because nothing happened. In the state `(b, b + 1)` that returns, `X` is at `b + 1 − η`, a full tick above our
bid. The order at `b` then fills only if `X` falls another tick, and a chaser at `b + 1` would have been filled at
`X + η`. Holding earns nothing in expectation, and only predictability of `P_rev` beyond the model could open the
region. Guo, de Larrard and Ruan [GLR17] get threshold rules between the touch and the level behind from a
mean-reverting walk of the best quotes; the mean reversion they need is this flicker, and it is not information.

**Measured (ZN, 1k DV01, 21,213 adverse first moves).**
- After a random arrival the first level change comes after a median 13 s. The next change reverses it 92% of the
  time: 28% within 10 ms, 48% within 100 ms, 64% within 1 s, 82% within 10 s.
- Reversal within 1 s is somewhat predictable (out-of-fold AUC 0.63 at the move, 0.68 after 10 ms). Continuation is
  barely predictable (AUC 0.58; top decile 15% against a base rate of 7.8%).
- **Holding is worse:** −0.015, −0.012, −0.015 and −0.009 tick per episode for 10 ms, 100 ms, 1 s and 5 s (t by day
  −3.2, −1.7, −1.5, −0.9), with 4-10% of orders ending at +1.5 or worse instead of 2.6%.
- **The advantage of holding is not predictable:** out-of-fold correlation −0.03 to +0.01; every fitted rule ("hold
  iff predicted advantage > 0, 0.02, 0.05") loses 0.0002-0.006 tick per order.

So the hold region is empty as well. Being able to predict the reversal does not help, because the reversal is not
the event that pays.

### 2.6 Proposition 5: wide markets

When the far side clears and nothing has re-formed, `s = 2`. Let `ϑ(x)` = P(our side follows, so the level shifts)
and `1 − ϑ` = P(the far side refills at its old price).

- IMPROVE (rest at `b + 1`): if the level shifts we are first in the new queue (premium about `−(X − b − 1) < 0`). If
  the far side refills instead, the refilling order trades with us at `b + 1`, where staying at `b` would have kept
  us in the old state.
- So `IMPROVE iff ϑ(x) G_s > (1 − ϑ(x)) Λ_r`, with `G_s` the value of being first instead of late in the new queue,
  and `Λ_r` the premium paid at `b + 1` on a refill.
- For `s ≥ 3` the same comparison is made level by level; that state has a time share of 0.00% in every contract.

**Measured.**

| | ZT | ZF | ZN | TN | ZB | UB |
|---|---:|---:|---:|---:|---:|---:|
| Time with `s ≥ 2` | 0.99% | 0.20% | 0.02% | 0.99% | 0.12% | 0.22% |
| Level changes with no wide state at all (same exchange event) | 29% | 35% | 42% | 34% | 37% | 34% |
| Median life of a wide state, when there is one (microseconds) | 82 | 65 | 38 | 108 | 48 | 59 |
| Wide states lasting ≥ 1 ms, per day | 1,152 | 475 | 127 | 1,436 | 267 | 434 |
| ϑ: our side follows, given ≥ 1 ms | 0.55 | 0.61 | 0.73 | 0.51 | 0.64 | 0.63 |
| ϑ given ≥ 10 ms | 0.51 | 0.52 | 0.53 | 0.47 | 0.54 | 0.52 |
| Gain of B1's wide rule at 1k (tick) | −0.0003 | 0.0021 | 0.0030 | | 0.0015 | 0.0025 |

- **Most level changes never show a wide state we could use.** In 29-42% of them there is no wide state at all: the
  order that clears the level posts its remainder as the new touch in the same event. Where there is one, its median
  life is 38-108 microseconds. Being first in a new queue is a race at a speed we do not have.
- **Where wide states last, ϑ falls towards a coin flip.** That is why always improving helps in ZN (ϑ = 0.73) and
  does nothing in ZT (ϑ = 0.55). A rule that improves only when `ϑ(x)` is high is the one refinement with a clear
  mechanism. Its size is bounded by the row above: about 0.001-0.003 tick.

### 2.7 Queue position, and ZT's pro rata

**Lemma (proved, FIFO).** `w_rest(x; n)` is non-decreasing in the lots ahead `n`. Proof by coupling: on every path an
order with fewer lots ahead fills no later than one with more, and it can copy the other's actions. Consequences:
1. If TAKE is not optimal at the back of the queue, it is not optimal anywhere in it. Testing new arrivals is enough.
2. CANCEL is never optimal when the next action is REST at the same price.

**The value of position** in the sense of Moallemi and Yuan [MY17] is, in the units of 2.3, the difference between a
fill before the clearing (`ψ < 0`) and at it (`ψ = +η`). A late joiner gets the second. This is the Glosten-Sandås
zero-profit condition for the marginal order [G94, S01]: the queue grows until its last place is worth nothing.

**ZT.** Under partial pro rata a share of every trade goes to resting orders by shown size, not by time. A large
order gets rent-earning fills at once: `0.6 · T · r/(Q + r)` per trade. Two consequences, both visible in the replay:
- Never crossing is worth far more in ZT (42-66% from 1k to 10k), because a cross throws away an allocation that
  FIFO would not have given a late joiner in the first place.
- Shown size is itself a control: showing less than the whole order gives up allocation at once, so "show
  everything" is optimal there even before impact (not tested separately here).

### 2.8 Large orders: what the theory says and what the simulator can say

**Marginal units.** Number our lots by depth `u`. Unit `u` fills at this level if the outflow `ξ` (trades plus cancels
ahead) before the far side clears exceeds `n + u`. Unit by unit, Proposition 3 says: rest unit `u` iff
`P(ξ > n + u) ≥ f* = ε/(1 + ε)`. This is exactly the single-venue rule of Cont and Kukanov [CK17],
`L* = F⁻¹( (2h + f + r)/(λ_u + h + r + θ) ) − Q`, with half-spread `h = ½`, no fees, and an underfill cost of
`λ_u = ½ + ε`: then `L* = F_ξ⁻¹(1/(1 + ε)) − Q`. Since `ε` is 0.07-0.17, only units with less than a 7-15% chance of
filling at this level should be crossed: the deepest part of orders several times the queue.

**Measured: even that is not worth it at 1 ms.** TAKE whatever is left at the far touch when `I ≥ θ'`, keeping the
resting order and its priority (cost in ticks; B1 = never):

| | ZF 1k | ZF 10k | ZF 50k | ZT 1k | ZT 10k | ZT 50k |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 0.0373 | 0.0734 | 0.1525 | 0.0243 | 0.0590 | 0.1625 |
| θ' = 0.98 | 0.0388 | 0.0755 | 0.1531 | 0.0326 | 0.0657 | 0.1632 |
| θ' = 0.95 | 0.0407 | 0.0764 | 0.1538 | 0.0407 | 0.0728 | 0.1709 |
| θ' = 0.90 | 0.0480 | 0.0817 | 0.1613 | 0.0724 | 0.0960 | 0.1936 |
| B0 | 0.0497 | 0.0847 | 0.1733 | 0.0720 | 0.1020 | 0.2148 |

Monotone: less crossing is better at every size. The deep units cost 0.06 (ZN) to 0.2 (ZF, ZT) tick each under B1,
but taking the far side at high imbalance costs at least as much.

**Time and inventory.** With no impact and no urgency the mean-optimal schedule is "as fast as passive fills allow".
With risk aversion `λ` and temporary impact `η_AC` the Almgren-Chriss trajectory is
`R(t) = R0 sinh(κ(T − t))/sinh(κT)`, `κ = sqrt(λσ²/η_AC)` [AC00]. With limit and market orders together the solution
is a boundary in (time, inventory): cross one unit when the remainder is above it [CJ15, GLF12]. With a resilient
book it is a block, a continuous stream and a final block [OW13]. All three need an impact model.

**What the simulator cannot say.** Under A1 and A6, showing everything at once costs nothing and a lone resting order
is filled by the next opposite order. So "show all, never cross" wins by construction; slicing loses priority and gains
nothing. Reality has a display effect: adds at the touch move prices much as trades do [CKS14]. A first measurement on other traders' large adds (ZN, queue before the add at
least 700 lots; "priced" = share of the change in imbalance that shows up in the 60 s drift of the mid):

| Add size (lots) | Events | Change in `I` | Priced at 10 s | Priced at 60 s |
|---|---:|---:|---:|---:|
| 101-200 | 303,843 | 0.022 | 0.28 | 0.14 |
| 201-400 | 37,932 | 0.040 | 0.32 | 0.33 |
| over 400 | 1,546 | 0.067 | (noisy) | 0.47 ± 0.34 |

- If 15-50% is priced, an 800-lot ZN buy joining a 1,500-lot bid (`ΔI ≈ 0.10`) moves the expected mid 0.02-0.06 tick
  against itself. Its whole simulated cost is 0.050-0.057.
- These adds are endogenous, so this is an upper bound on a causal effect, and the largest bucket is too small.
- With such a term the optimal shown size is interior: each extra shown lot buys priority for itself and moves the
  price for every lot still unfilled. That is the control problem for large orders. It cannot be posed in the present
  simulator, and it does not change B1 against B0, because both show everything.

### 2.9 Cross-instrument signals

Model: `X^(i) = β_i F + idiosyncratic part`, so another contract's move is news about `F` that our book may not show
yet. The signal enters through `p` and `ε` in 2.4.

**Measured.**
- **There is a lead beyond 1 ms.** After a level change in one contract that follows at least 1 s of quiet, the
  weighted mid of every other contract moves a further 0.03-0.09 of its own tick between +1 ms and +1 s, in the same
  direction (t above 13 by day for every pair of front contracts). ZN's back month follows the front by 0.155 tick
  within 10 ms. No contract is a one-way leader: every pair shows it in both directions, and the follower has already
  moved 0.09-0.32 tick in the second before.
- **It does not change a decision.** At a random time it adds nothing to the 60 s forecast of the mid. It adds 0.004
  to the AUC for continuation and 0.026 for reversal within 1 s. It finds no state where crossing or holding pays.
- Reason: the signal is worth one to two η for a second, and the decisions are already one to four η away from their
  boundaries (table in 2.4).

### 2.10 The optimal policy in one table

| Region | Rule | Status at 0.5-1 ms |
|---|---|---|
| REST at the touch, at once, showing all | default | Covers almost the whole state space |
| CHASE at once when the touch moves away | `P_rev G_h < (1 − P_rev) Λ_h` | Always (2.5) |
| TAKE | `p > (1 + π_ℓ ε)/(1 + ε)`; by unit depth for large orders | Empty at arrival and for deep units (2.4, 2.8). Backstop only |
| IMPROVE in a wide market | `ϑ G_s > (1 − ϑ) Λ_r` | Always in ZN, ZB, UB, ZF; state-dependent in ZT and TN-like markets (2.6) |
| REST behind, or PULL before an adverse fill | Premium of the fill avoided against the queue place lost | No arrival state has a predictably high premium (section 6, D8) |
| Shown size below `R` | Priority bought against drift caused | Cannot be posed without impact (2.8) |

---

## 3. Estimation from MBO data, and the algorithm

### 3.1 What to estimate

| Object | Definition | Estimator | Data need | Have it? |
|---|---|---|---|---|
| η | Half-width of the uncertainty zone | `N_c / (2 N_a)` on level changes between one-tick states | 5,000-7,700 changes a day; one day gives ±0.002 | Yes (2.3) |
| `g(I)` | `E[X − m | I]`, the benchmark bias | Mean signed 60 s drift in 20 buckets of `I`, sampled every 250 ms | 17 days are ample | Yes: slopes 1.18 (ZN), 1.09 (ZF), 0.73 (ZT), 1.18 (UB) |
| `p(x)`, `π_ℓ(x)` | P(far side clears before we fill); P(it clears within `ℓ`) | Paired replays from new arrivals; logistic on `(I, Qa1, drain, u)` | About 3 million top-of-book changes a day | Yes by `I`; finer grid to do |
| `r(x)`, `L` | Rescue after an adverse move; extra cost if not | Replay outcomes after the first adverse move | About 3,300 adverse moves per side per day; 7-17% unrescued, so 4,000-10,000 events in 17 days: 10-20 cells | Averages only |
| `ϑ(x)` | P(level shifts) in a wide state | Frequency by cell: which side cleared, by trade or cancel, sizes at level 2, age of the state | ZT, TN: 20,000 or more states of ≥ 1 ms in 17 days (20-40 cells). ZN: 2,150 (2-4 cells) | Averages only |
| `P_rev`, `G_h`, `Λ_h` | Chase or hold | Paired replays, chase against hold | 21,000 episodes per contract | Done for ZN: region empty |
| Intensities `λL, λC, λM` | Rates by `(q_own, q_far, Z)` | Events over time in state | Every cell of a 6 × 6 grid has at least 14,000 events in 17 days (ZN) | Yes, 6 × 6 (section 6, D9) |
| Cancel-position law | P(a cancel is ahead of position `n`) | Order ids in MBO | Millions of cancels | To do |
| Level-change kernel `K` | Law of the new touch sizes | Histogram at each level change | 100,000 changes | To do |
| Cross-instrument response | Follower's drift after a leader's move, by lag | Event study at `t − ℓ` | Have 17 days × 7 contracts | Yes (2.9) |
| Display effect `κ` | Share of our shown size that the market prices | Event study on large adds; then the desk's own fills | Over 400 lots into a normal queue: 1,546 events in 17 days. Not enough | First cut only (2.8) |

### 3.2 The state grid (exact)

Sizes are in units of the contract's median touch size `q̄` for the day so far (ZN: 1,330-2,030 lots).

| Variable | Buckets | Count |
|---|---|---:|
| Spread `s` | 1; 2; ≥ 3 | 3 |
| `q_own`, `q_far` (touch sizes / `q̄`) | 0-0.02; 0.02-0.05; 0.05-0.1; 0.1-0.25; 0.25-0.5; 0.5-1; 1-2; over 2 | 8 each |
| `q_far2` (level behind the far touch / `q̄`) | under 0.5; 0.5-1.5; over 1.5 | 3 |
| Our position `n / q_own` | not resting; 0; (0, ¼]; (¼, ½]; (½, ¾]; (¾, 1] | 6 |
| Remaining `R / q̄` | ≤ 0.02; 0.02-0.1; 0.1-0.3; 0.3-1; over 1 | 5 |
| Elapsed `e` | under 2 s; 2-10; 10-30; 30-120; over 120 s | 5 |
| Last level change: age `u` × direction `d` | under 10 ms; 10 ms-1 s; 1-10 s; over 10 s × toward us; away | 8 |
| Volatility `v` | terciles of level changes in the last 60 s | 3 |
| Flow `g` | far side draining faster; neutral; ours draining faster | 3 |
| Cross-instrument `c` | a neighbour's weighted mid moved over ¼ of its tick in the last 50 ms, against us; none; with us | 3 |

- The full product is 18.7 million states. It is used only by the model-based solver (3.4), where the transition
  model factorises into a few thousand parameters.
- The lookup table a `Policy` carries is a projection:
  `(s, I in 12 buckets, q_far in 4, R in 5, e in 5, u × d in 8, v in 3, c in 3)` = 259,200 cells. All but a few
  hundred hold the default action.

### 3.3 Algorithm A (primary): advantage learning by paired replay

The market path does not depend on our actions (A1). So at any decision point every action can be replayed on the
true path, and the difference in realised cost is an unbiased sample of the advantage. This is policy iteration with
rollouts, with the regression step of Longstaff and Schwartz [LS01].

```
pi_0 = B1
for sweep in 1..3:
  for decision type D in [TAKE, HOLD, IMPROVE, BEHIND, PULL, SHOWN SIZE]:
     1. Arrivals: both sides, every 20 s, 08:00-15:00, every size class  (42,432 orders per contract and size).
     2. For each order replay two branches on the same path:
          branch 0: pi_k throughout
          branch 1: the alternative action at the order's FIRST epoch of type D, then pi_k
        Record the state at that epoch and both realised costs.
     3. Label: A_D = cost(branch 0) − cost(branch 1), in ticks. Paired, so the martingale noise cancels.
     4. Fit A_D(x) on the features of 3.2 with a small gradient-boosted model, cross-fitted over four folds of
        whole days.
     5. Improve: take the alternative iff the out-of-fold prediction exceeds a margin m_D, set so that the
        day-clustered lower 95% bound of the realised gain is above zero. If no margin qualifies, leave pi_k alone.
  stop when a sweep changes nothing
freeze pi as a table (3.2), pre-register it, read the test days once
```

- **Why the first epoch only.** It keeps the two branches identical up to the decision. Later epochs are covered by
  the next sweep, where the continuation policy already contains the improvement.
- **Sample size.** To see an advantage `δ` in a cell at two standard errors needs `n ≥ (2σ_A/δ)²` independent
  episodes. `σ_A` is 0.55 for TAKE against REST and 0.28-0.77 for HOLD. For `δ = 0.02` that is 800-6,000 episodes per
  cell, so 17 days support about 10-30 cells per decision type and contract.
- **Sweep 1 is done for TAKE (ZN, ZF, ZT, UB), HOLD (ZN) and TAKE by depth (ZF, ZT).** In every case step 5 leaves
  `π_0` alone. With the existing fields, TAKE at arrival is `dead_s=1e-9` on top of B1 (a limit one tick through the far touch),
  HOLD is `away_hold_ms`, and TAKE by depth is `partial_keep` with `include_own=False`.

### 3.4 Algorithm B (cross-check): queue-reactive MDP and value iteration

1. Fit the intensities of 1.4(b) by cell (events over time in state), the cancel-position law, the kernel `K`, and
   η. Fit by day fold.
2. Build the controlled chain on the grid of 3.2. Our order's position evolves by the fitted cancel-position law;
   latency is one extra transition of length `ℓ`.
3. Solve `W` by value iteration (the model is sparse: each state has a few dozen successors).
4. Use it for three things the replay cannot do:
   - comparative statics (latency 0.1-2 ms; the ZT split; η);
   - synthetic days for stress tests;
   - a check on signs: where A and B disagree about an action, believe neither until the cause is found.

Do not use B to choose the policy. It inherits A3, and the replay shows the margins are a fraction of η, smaller than
any fitted model's error.

### 3.5 Guardrails

- Compare only paired orders; cluster by day.
- Report the premium against the mid 60 s after the fill beside the cost. They must agree; a gap means a bug or a
  drifting sample.
- Report cost against a fitted arrival fair value `m_0 + g(I_0)`, not only against the mid or the weighted mid. It
  removes the benchmark bias of 2.2.
- A cell enters the table only with a mechanism from section 2 and the lower bound of step 5.

---

## 4. Implementation in `src/ustexec/sim.py`

### 4.1 The policy as a lookup table

Today every rule is a branch of `Sim._decide` (`sim.py:498-615`) switched by a field of `Policy` (`sim.py:29-100`).
The optimal policy plugs in as one table.

```python
@dataclass(frozen=True, slots=True)
class Table:
    edges: tuple[
        tuple[float, ...], ...
    ]  # bucket edges, one tuple per state variable, in the order of 3.2
    action: np.ndarray  # int8, one axis per variable
    first_only: int = -1  # branch 1 of Algorithm A: deviate only at the first epoch of this type


# Policy gains:  table: Table | None = None
```

In `_decide`, after the stop and horizon checks (`sim.py:520-525`) and before the rule chain:

```python
if p.table is not None:
    act = p.table.action[self._state_key(o, ts, p.table)]
    if act == TAKE:        o.pend_kind, o.pend_t, o.pend_px = "ioc", ts + self.latency_ns, far_px   # keeps the resting child
    elif act == TAKE_REST: ...same, with the residual resting at far_px (today's limit_far)
    elif act == HOLD:      return                                   # do not re-peg at this event
    elif act == IMPROVE:   self._schedule_join(o, ts, self.latency_ns, at=bb + self.tick)           # sim.py:325
    elif act == STAY:      return                                   # wide market: keep the old order
    elif act == BEHIND:    ...rest k ticks behind (today's behind_ticks)
    elif act == PULL:      o.pend_kind, o.pend_t = "pull", ts + self.latency_ns
    # DEFAULT falls through to the B1 chain
```

`_state_key` reads the book (`bb, ba, bq, aq` and level 2), `o.rest_px`, `o.ahead_qty`, `o.rem`, `ts − o.t_arr`,
`self.last_move_ts`, the flow counters in `self.flow`, and two things that do not exist yet: the direction of the
last level change and a decayed count of level changes. The cross-instrument bucket comes from a precomputed
per-event array passed to `run()`, exactly as `race_prob` is today (`sim.py:739, 805-806`).

### 4.2 Simulator features that are missing

1. **A decision hook.** The table above. Without it each new rule needs a new field and a new branch.
2. **A per-order decision log.** State key, action and time at each decision epoch, written with the order's row.
   Today only the arrival features `x0_*` are saved (`sim.py:469`), which is why advantages can be fitted at arrival
   and nowhere else without recomputing features outside the simulator.
3. **Branching at an epoch.** `first_only` above, or a clone of a live virtual order with one different action.
4. **Cross-instrument inputs.** A feature stream built from the other contracts' books, aligned on `ts_recv` with
   the latency applied.
5. **TAKE with a size.** The IOC takes all it can (`_sweep`, `sim.py:219`). Unit-depth rules need `x < min(R, far)`.
6. **Several resting children per order.** Needed for ladders and for touch-plus-behind. Today `rest_px` is a single
   price.
7. **ZT matching.** The exact CME rule for the split: the percentages in force, the rounding of pro-rata
   allocations, the minimum allocation, and FIFO for the residual. The simulator carries fractional pro-rata credit
   between prints (`acc_pr`, `sim.py:390-399`), which is right on average and wrong for small orders. I could not
   open the CME notice; one published in September 2021 appears to give other percentages [CME21]. Check before any
   ZT number is published.
8. **Impact.** At least a display term: the drift `κ · g'(I) · ΔI(shown)` charged while a child is shown, with `κ`
   as a stress parameter (0, 0.25, 0.5). Also: liquidity we take is gone for the real orders behind it; a haircut on
   `crossadd` exists already. No large-order result should be believed without this.
9. **Latency as a distribution.** Random between 0.5 and 1 ms; separate values for new orders and cancels.
10. **Urgency and risk in the objective.** `φ` and a tail report by policy, so the frontier of mean against the 95th
    percentile and completion time can be drawn.

---

## 5. The theoretical ceiling

### 5.1 Why B1 already captures what it does

By Proposition 1 a policy is a choice among fills, and by Proposition 2 the fills on offer to a late joiner are:

| Fill | Premium | Who uses it |
|---|---|---|
| Passive, at the arrival level, at or near its clearing | about +η (measured 0.7-1.0 η) | B0, B1 |
| Passive, one level up after a chase | about 0.2-0.7 η (measured 0.009-0.030 tick) | B0, B1 |
| Passive, first in a new level | below 0 | Needs tens of microseconds |
| TAKE at high imbalance | passive premium + 0.04 to 0.15 tick, more after a miss | B0 only |
| Passive, ahead in a mature queue | about −(½ − η) | Needs to have been there before the order arrived |

- B0 = B1 plus the fourth row, applied to 32-50% of the volume. B0 − B1 = 0.010 (ZN) to 0.048 (ZT) tick, which is that
  share times that excess premium.
- B1 uses only the first two rows and the wide rule. Nothing cheaper is on offer at 1 ms.
- The two cheap rows are closed by speed and by the rule against pre-positioning.

### 5.2 How far the optimum can go

**Against B1 (estimated).** The corrections that have a mechanism and are not yet ruled out:

| Correction | Mechanism | Bound on the gain (tick per order) |
|---|---|---|
| IMPROVE only when `ϑ(x)` is high | 2.6 | 0.001-0.003 in ZT, ZF, UB; about 0 in ZN, ZB |
| A separate table for release minutes (08:30, 10:00), where ε may be large enough to open TAKE | 2.4 | 0-0.001: 2.4% of orders; 17 days cannot measure it |
| Cross-instrument tilt of `ϑ` and of the wide rule | 2.9 | 0-0.001 |
| TAKE, HOLD, BEHIND, PULL by state | 2.4, 2.5, D8 | 0 (measured) |
| Lower latency, 1 ms → 0.5 ms | `π_ℓ` | About 0: the earlier latency runs found B1 unchanged from 0.5 to 2 ms |

Total: **0 to 0.003 tick per order**, most of it at small sizes.

**Against B0, development-day scale.** Measured for B1; estimated for the optimum.

| DV01 | 1k | 2.5k | 5k | 10k | 25k | 50k | Equal weight |
|---|---:|---:|---:|---:|---:|---:|---:|
| B1, four FIFO contracts (measured) | 32% | 28% | 23% | 20% | 18% | 14% | 22.6% |
| Optimum (estimated) | 34-40% | 29-34% | 24-28% | 20-24% | 18-20% | 14-16% | **23-30%, centre 26%** |
| B1, ZT (measured) | 66% | 58% | 51% | 42% | 29% | 24% | 45% |
| Optimum, ZT (estimated) | 66-70% | 58-62% | 51-54% | 42-45% | 29-31% | 24-25% | **45-48%** |

- The pre-registered test read gave B1 20.4% (95% CI 9.1-29.4) on the FIFO contracts and 49.7% in ZT. On that scale
  the optimum is about 21-28%, and about 50-53% in ZT.
- Probability that any policy in this problem reaches 50% on the FIFO statistic: under 5%.
- The largest cells are the least certain, in both directions, because of 2.8.

### 5.3 The floor, and what 50% would take

- **The zero-premium line.** A policy that paid no premium at all would cut B0 by 100%. No late joiner can be there:
  the passive fills on offer cost about +η by Proposition 2, and TAKE costs more.
- **B1's distance to it** is 0.45-0.9 η at 1k and 1.5-3.9 η at 50k. A 50% cut against B0 means reaching 0.4-0.85 η at
  1k. ZT and ZN are there or close; ZF, ZB and UB would need a quarter to a third of B1's remaining premium removed,
  and no measured switch removes any of it.
- **What would move the ceiling.** Each is outside the brief or outside the simulator.

  | Change | Effect | Size |
  |---|---|---|
  | Net opposite parent orders inside the desk before they reach the market | Netted lots pay nothing | Netting a share `m` gives a cut of `m + (1 − m) × 23%`; 35% netted gives 50% |
  | Rest before the parent order exists (standing interest at several levels) | Access to the rent `½ − η` per fill | 6-19 times B0's cost at 1k, per lot filled that way |
  | Speed of tens of microseconds | First place in new levels | Not a desk at 0.5-1 ms |
  | Shown-size control for orders above about a quarter of the touch | Less self-inflicted drift | Unknown: 0.02-0.06 tick may be at stake for an 800-lot ZN order |

---

## 6. The quickest checks of the model's assumptions

### Done on the development days

| # | Assumption | Check | Result |
|---|---|---|---|
| D1 | Cost = premium (Prop. 1) | Mean cost against mean premium at 10, 60, 300 s after the fill; four contracts, B0 and B1 | Agree within 0.002-0.005 tick |
| D2 | Uncertainty zones; small η | Continuation share of level changes; what a wide state looks like | 6-9% continue; a third of changes come within 10 ms of the last; 29-42% of changes show no wide state, and the others a median 38-108 µs |
| D3 | A clearing fill costs η (Prop. 2) | Premium of arrival-level fills against η̂ | 0.050 / 0.052 (ZF), 0.040 / 0.042 (ZT), 0.037 / 0.041 (UB), 0.023 / 0.032 (ZN) |
| D4 | TAKE region (Prop. 3) | Paired TAKE-at-arrival against B1; fitted advantage out-of-fold | Negative in every bucket; no positive region; four contracts |
| D5 | HOLD region (Prop. 4) | Paired holds of 10 ms to 5 s; fitted advantage | Negative on average; not predictable; ZN |
| D6 | Patience earns nothing | Fixed limit orders with stops; holds of 1-20 s | Worse or equal, with 3-10 times the tail |
| D7 | TAKE by depth (2.8) | Take the far touch at `I ≥ 0.85-0.98` keeping priority; three sizes; ZF and ZT | Monotonically worse than never |
| D8 | No bad arrival states | B1's premium regressed on 30 arrival features | Out-of-fold correlation −0.02 to +0.04; four contracts |
| D9 | Queue-reactive intensities | Rates on a 6 × 6 grid of queue sizes (ZN) | Strongly state-dependent. In a balanced book: adds 75-130, cancels 90-145, trades 4-7 lots/s. With our side under a tenth of normal: 1,700, 890 and 300 lots/s |
| D10 | Cross-instrument lead | Event study on level changes after a quiet second | 0.03-0.09 tick of drift after 1 ms; no decision value |
| D11 | Trigger against latency | How long `I ≥ θ'` held before the far side cleared | At 0.90, 64-72% of adverse clears were preceded by at least 1 ms above the level; at 0.95, 45-64%. On first reaching 0.90 the far side clears 43-49% of the time, and a quarter of triggers are dead within 1 ms |
| D12 | Display effect | Drift after other traders' large adds | 15-50% priced; too few very large events |

### To do, quickest first

| # | Check | Effort | What would refute the model |
|---|---|---|---|
| C1 | D5 on ZF, ZT, UB | 15 minutes with the existing scripts | A hold advantage that is predictable out-of-fold |
| C2 | `ϑ(x)` by cell in ZT and TN, then "improve iff ϑ high" through the hook | One day after 4.2, items 1-3 | Gain outside 0-0.003 tick |
| C3 | D3 by queue position: premium against lots ahead at fill | Needs the decision log | Premium not rising to +η at the back |
| C4 | Stability of η̂ and of `g(I)` by hour and around 08:30 and 10:00 | One hour | η doubling in the first hour would make that hour its own regime, with its own table |
| C5 | Re-run D4 at 0.1 and 0.25 ms | One hour | A crossing region that opens only below 0.25 ms confirms `π_ℓ` as the binding term |
| C6 | Display stress `κ ∈ {0.25, 0.5}` on B0, B1 and slicing at 25k-50k | One day after item 8 | If slicing wins for `κ ≥ 0.25`, the large-order rule depends on a number only real fills can give |
| C7 | The desk's own fills: premium by fill type against D3 | Needs the owner's data | Any fill type with a premium far from the table in 5.1 |
| C8 | CME's ZT rule (item 7), then re-run ZT | Half a day | A different split or rounding changes every ZT number |

---

## 7. References

- [AC00] Almgren, Chriss. Optimal execution of portfolio transactions. Journal of Risk 3 (2000/2001), 5-39.
  https://www.doi.org/10.21314/JOR.2001.041
- [AS08] Avellaneda, Stoikov. High-frequency trading in a limit order book. Quantitative Finance 8(3) (2008),
  217-224. https://math.nyu.edu/~avellane/HighFrequencyTrading.pdf
- [CdL13] Cont, de Larrard. Price dynamics in a Markovian limit order market. SIAM J. Financial Mathematics 4(1)
  (2013), 1-25. https://arxiv.org/abs/1104.4596
- [CdL12] Cont, de Larrard. Order book dynamics in liquid markets: limit theorems and diffusion approximations
  (2012). https://arxiv.org/abs/1202.6412 (Theorem 3 and Remark 3: probability of an up-move with correlated queues)
- [CJ15] Cartea, Jaimungal. Optimal execution with limit and market orders. Quantitative Finance 15(8) (2015),
  1279-1291. https://ideas.repec.org/a/taf/quantf/v15y2015i8p1279-1291.html . Book treatment: Cartea, Jaimungal,
  Penalva, Algorithmic and High-Frequency Trading, Cambridge University Press (2015).
  https://assets.cambridge.org/97811070/91146/frontmatter/9781107091146_frontmatter.pdf
- [CK17] Cont, Kukanov. Optimal order placement in limit order markets. https://arxiv.org/abs/1210.1625
  (Proposition 3: the single-exchange split)
- [CKS14] Cont, Kukanov, Stoikov. The price impact of order book events. Journal of Financial Econometrics 12(1),
  47-88. https://arxiv.org/abs/1011.6402
- [CME21] CME Group, Special Executive Report 8867 (September 2021), matching algorithms for Treasury futures.
  https://www.cmegroup.com/notices/ser/2021/09/SER-8867.pdf (not opened; to be checked). Background:
  https://databento.com/blog/cme-matching-algorithms-explained
- [DR15] Dayri, Rosenbaum. Large tick assets: implicit spread and optimal tick size.
  https://arxiv.org/abs/1207.6325
- [G94] Glosten. Is the electronic open limit order book inevitable? Journal of Finance 49(4) (1994), 1127-1161.
  https://ideas.repec.org/a/bla/jfinan/v49y1994i4p1127-61.html
- [GLF12] Guéant, Lehalle, Fernandez-Tapia. Optimal portfolio liquidation with limit orders. SIAM J. Financial
  Mathematics 3(1) (2012), 740-764. https://arxiv.org/abs/1106.3279
- [GLR17] Guo, de Larrard, Ruan. Optimal placement in a limit order book: an analytical approach. Mathematics and
  Financial Economics 11(2) (2017), 189-213.
  https://ieor.berkeley.edu/publication/optimal-placement-in-a-limit-order-book-an-analytical-approach/
- [HLR15] Huang, Lehalle, Rosenbaum. Simulating and analyzing order book data: the queue-reactive model. Journal of
  the American Statistical Association 110(509) (2015), 107-122. https://arxiv.org/abs/1312.0563
- [LM17] Lehalle, Mounjid. Limit order strategic placement with adverse selection risk and the role of latency.
  https://arxiv.org/abs/1610.00261
- [LS01] Longstaff, Schwartz. Valuing American options by simulation: a simple least-squares approach. Review of
  Financial Studies 14(1) (2001), 113-147. https://ideas.repec.org/a/oup/rfinst/v14y2001i1p113-47.html
- [MY17] Moallemi, Yuan. A model for queue position valuation in a limit order book. SSRN 2996221.
  https://www.econbiz.de/Record/a-model-for-queue-position-valuation-in-a-limit-order-book/10012953025
- [OW13] Obizhaeva, Wang. Optimal trading strategy and supply/demand dynamics. Journal of Financial Markets 16(1)
  (2013), 1-32. https://www.nber.org/papers/w11444
- [RR11] Robert, Rosenbaum. A new approach for the dynamics of ultra-high-frequency data: the model with uncertainty
  zones. Journal of Financial Econometrics 9(2) (2011), 344-366.
  https://ideas.repec.org/a/oup/jfinec/v9y2011i2p344-366.html
- [S01] Sandås. Adverse selection and competitive market making: empirical evidence from a limit order market.
  Review of Financial Studies 14(3) (2001), 705-734. https://ideas.repec.org/a/oup/rfinst/v14y2001i3p705-34.html
- [S18] Stoikov. The micro-price: a high-frequency estimator of future prices. Quantitative Finance 18(12) (2018),
  1959-1966. https://ideas.repec.org/a/taf/quantf/v18y2018i12p1959-1966.html

Formulas quoted from a source were read in it: [CK17] Proposition 3; [CdL12] equation 34 (rewritten in `I`);
[DR15] the estimator of η, the market-order cost `α/2 − ηα` and the market-maker profit `α/2 − σ/√M`. The
continuation probability `2η/(1 + 2η)`, the +η clearing premium, Propositions 1 and 3-5 and the Lemma are my own
derivations from the stated assumptions.

---

## 8. What was run

All on the 17 development days; at most four processes; nothing written inside the repository except this folder.

| Script (`runs/math/fable_scripts/`) | What it does | Output |
|---|---|---|
| `extract_tob.py`, `tobu.py` | One pass per day: top-of-book change series for ZT, ZF, ZN, TN, ZB, UB and ZN's back month, with cumulative add, cancel and trade counters | Scratch arrays (33 GB, deleted; 10 minutes to rebuild) |
| `e1.py`, `e5.py` | Level-change structure, η̂, trigger lead times, wide states | Tables in 2.3, 2.6, D11 |
| `e3.py`, `e3b.py` | First adverse move after a random arrival; predictability of reversal and continuation | 2.5 |
| `e4.py` | Cross-instrument event study; queue-reactive intensities | 2.9, D9 |
| `arrq.py`, `arrq_an.py` | Paired replay: TAKE at arrival then B1, against B1; fitted advantage | 2.4; `fable_data/arrq_*_1k.parquet` |
| `holdq.py`, `e10.py` | Paired replay: holds of 10 ms to 5 s against immediate chase; fitted advantage | 2.5; `fable_data/holdq_ZN_1k.parquet` |
| `stay.py`, `lg_an.py` | Fixed limits with stops; long holds; TAKE by depth with kept priority | D6, 2.8; `fable_data/stay1_ZN.parquet`, `large1_Z?.parquet` |
| `e8.py`, `e8b.py`, `e9.py` | Premium against later mids, by fill type; predictability of the premium; benchmark slopes | 2.2, 2.3, D8 |
| `e11.py` | Drift after other traders' large adds | 2.8 |

The replays use only existing `Policy` fields (`dead_s`, `away_hold_ms`, `keep_on_miss`, `partial_keep`,
`include_own`, `limit_far`, `improve_wide`) and reproduce the saved B0, `touch_never` and `wide_never` rows of
`final_check` exactly on the same arrivals. The scripts point at a scratch folder; change `DIR` in `tobu.py` and the
output paths before re-running.
