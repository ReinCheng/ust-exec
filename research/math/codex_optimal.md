# Optimal execution of Treasury futures using order-book dynamics

## Executive conclusion

The appropriate mathematical model is a **finite-horizon stochastic impulse-control problem with delayed interventions, queue priority and compulsory liquidation**.

My recommendation is to build a policy that estimates the **incremental cost of each available action relative to continuing with B1**. The main prediction target should be the eventual execution cost of the remaining parent under each action.

The existing next-move and queue-depletion models predict intermediate market outcomes. Even near-perfect prediction of those outcomes can produce a poor execution policy.

My principal conclusions are:

- **B1 is a strong approximation to the optimal policy** in ordinary one-tick markets, particularly for small orders.
- The most promising improvement is identifying situations where waiting will cause a **second adverse price move before the remaining quantity can be recovered**.
- For large orders, the optimal decision concerns the **marginal cost of executing another contract**, including the value of retaining existing priority.
- Cross-instrument information is potentially valuable because it can provide advance warning of persistent adverse moves before the local queue disappears.
- **A 50% improvement is mathematically possible under the replay assumptions, but the existing evidence does not establish that it is attainable causally.** I would regard 30–40% across the FIFO contracts as an ambitious research target, with 50% a stretch objective.

I inspected the simulator, policy definitions and research plan, and independently analysed the saved development replays. I did not fit or replay a new policy, modify files, access the private desk cost table or read test-day data.

---

# 1. What the existing data says about the opportunity

Before constructing the control problem, it is worth establishing where the remaining potential savings lie.

I used the existing `runs/final_check/dev_*.parquet` files, verifying the 17 permitted days, six size buckets and paired observations. There are 2,856 paired parent orders per contract-size cell.

I used the preregistered statistic:

\[
\mathrm{Saving}(\pi)=
\frac{1}{24}\sum_{j=1}^{24}
\left(1-\frac{\bar C_{\pi,j}}{\bar C_{B0,j}}\right).
\]

ZT is reported separately, consistent with [`research/PREREG_FINAL_2026-12-12.md`](research/PREREG_FINAL_2026-12-12.md).

## 1.1 Decomposing B1's gain

| DV01 | Never cross, join touch | B1 | Extra gain from improving wide spreads | B1 without crossing-add credit |
|---|---:|---:|---:|---:|
| 1k | 25.64% | 32.23% | 6.59 pp | 26.98% |
| 2.5k | 22.49% | 27.58% | 5.09 pp | 17.92% |
| 5k | 19.51% | 23.22% | 3.71 pp | 7.34% |
| 10k | 17.36% | 20.37% | 3.01 pp | −0.97% |
| 25k | 16.10% | 17.61% | 1.52 pp | −10.27% |
| 50k | 13.41% | 14.36% | 0.96 pp | −16.67% |
| **FIFO average** | **19.08%** | **22.56%** | **3.48 pp** | **4.06%** |
| ZT | 45.36% | 45.32% | −0.04 pp | 10.21% |

The stress comparison uses B0 under the same stress.

Three observations matter for the model.

1. Removing imbalance crosses generates most of the improvement.
2. Wide-spread improvement changes the realised cost of only **1.11% of FIFO orders**, yet contributes 3.48 percentage points. Rare decisions matter enormously.
3. Large-order performance depends materially on the counterfactual fill model. This should influence model selection from the beginning.

The wide-spread contribution is particularly striking for ZN 1k. The total improvement is 41.97%, of which 12.16 percentage points come from improving the spread.

## 1.2 How much tail avoidance would be needed to reach 50%?

Define the excess cost of an existing B1 outcome above the arrival ask for a buy, or arrival bid for a sell, in a one-tick market:

\[
E_i=(C_{B1,i}-0.5)^+.
\]

This is an accounting diagnostic. It measures the potential improvement if an expensive execution could somehow have been completed at the original opposite touch, leaving every other outcome unchanged.

| DV01 | B1 cost above +0.5 tick | B1 cost at least +1.5 ticks | Improvement needed beyond B1 | Fraction of excess cost that must be eliminated |
|---|---:|---:|---:|---:|
| 1k | 3.39% | 2.92% | 17.77 pp | 19.2% |
| 2.5k | 3.81% | 2.95% | 22.42 pp | 24.2% |
| 5k | 4.25% | 3.03% | 26.78 pp | 29.2% |
| 10k | 4.76% | 3.06% | 29.63 pp | 33.7% |
| 25k | 6.07% | 3.24% | 32.39 pp | 41.1% |
| 50k | 7.52% | 3.52% | 35.64 pp | 48.3% |
| **FIFO average** | **4.96%** | **3.12%** | **27.44 pp** | **31.8%** |

Across the FIFO cells, the total excess cost represents 86.32 percentage points of B0's normalised cost.

Consequently, reaching 50% requires eliminating approximately **31.8% of that excess**, assuming no detrimental changes elsewhere.

This estimate ranges from 30.2% to 33.4% when omitting one development day at a time.

The harder diagnostic is to assume we can save exactly one tick on each successfully identified parent whose B1 cost would have reached at least +1.5 ticks.

- Across FIFO contracts, this requires capturing approximately **47%** of that opportunity with no false-positive cost.
- At 50k DV01, it requires approximately **97%**.

These are optimistic accounting scenarios, not attainable performance bounds. They nevertheless indicate where the difficulty lies.

**A single early-cross classifier is unlikely to halve large-order costs.** Large orders also need improvements in partial execution, depth selection and continuation after partial fills.

---

# 2. The stochastic control model

## 2.1 Coordinate system

Express every price in instrument ticks.

Let:

- \(s=+1\) for a buy and \(s=-1\) for a sell.
- \(Q\) be the original number of contracts.
- \(q_t\) be the quantity remaining.
- \(m_0\) be the arrival midpoint.
- \(m_t\) be the current midpoint.
- \(p_i,v_i\) be the price and size of fill \(i\).
- \(T\) be the compulsory completion deadline.

Define signed adverse price movement:

\[
x_t=s(m_t-m_0).
\]

Thus positive \(x_t\) is adverse regardless of direction.

The realised implementation shortfall is

\[
\boxed{
C_T=\frac1Q\sum_i v_i s(p_i-m_0)
}
\]

with

\[
\sum_i v_i=Q.
\]

For conversion to yield basis points,

\[
C_{\rm bp}
=
C_{\rm ticks}
\frac{\mathrm{tick\ value}_{\rm USD}}
     {\mathrm{DV01\ per\ contract}_{\rm USD/bp}}.
\]

Optimisation in ticks or bp produces the same decision within a contract-size cell under a purely expected-cost objective.

## 2.2 State

The full state is

\[
X_t=(\tau_t,q_t,c_t,B_t,L_t,P_t,F_t,Z_t,R_t),
\]

where \(\tau_t=T-t\).

| Component | Contents |
|---|---|
| \(q_t\) | Remaining parent quantity, displayed quantity and original size |
| \(c_t\) | Accumulated signed implementation shortfall, in tick-contracts |
| \(B_t\) | External L3 book, including orders and priority at each price |
| \(L_t\) | Our resting price, quantity, queue position and age |
| \(P_t\) | Pending messages, their prices, quantities and remaining latency |
| \(F_t\) | Recent adds, cancels, trades, order sizes, order ages and depletion |
| \(Z_t\) | Drift, volatility, common yield-curve factors and lead-lag signals |
| \(R_t\) | Time of day, liquidity regime, spread regime and stop distance |

In a fully specified Markov model this state determines the conditional law of future events.

In practice, some market variables are latent. The rigorous formulation is a partially observed control problem whose sufficient statistic includes a posterior over those variables. A filtered regime estimate is a practical approximation.

### Important separation of external and internal state

The real book imbalance should be

\[
I^{\rm ext}_t=\frac{D^{\rm own}_t}
 {D^{\rm own}_t+D^{\rm far}_t}.
\]

The imbalance including our displayed order is

\[
I^{\rm incl}_t=
\frac{D^{\rm own}_t+d_t}
 {D^{\rm own}_t+d_t+D^{\rm far}_t}.
\]

Both quantities are useful, for different reasons.

Under the simulator's no-impact assumption, only external market information should enter the exogenous market transition model. Our displayed size affects the allocation of future fills and our own decisions.

Otherwise a large order would mechanically manufacture a prediction of adverse movement merely by being submitted.

## 2.3 Actions

The admissible action set should include:

| Action | Description |
|---|---|
| `KEEP` | Retain the existing resting order and priority |
| `JOIN` | Rest at the existing own touch |
| `IMPROVE(k)` | Rest \(k\) ticks inside a wide spread |
| `CANCEL` | Cancel and temporarily remain uncommitted |
| `REPRICE(k)` | Move the resting order to another permitted price |
| `IOC(u,k)` | Execute up to \(u\) contracts with a specified price limit |
| `LIMIT(u,k)` | Submit a marketable limit whose remainder rests |
| `SWEEP` | Execute the entire remaining quantity against available depth |

The first implementation should use a restricted subset, with B1 explicitly available as the fallback continuation.

Every action must account for outstanding quantity. Simultaneously retaining a full resting order and sending an additional aggressive order for the same quantity requires a credible mechanism for avoiding overfills. The mathematical model should enforce that constraint.

---

# 3. Market and queue dynamics

## 3.1 Event-driven order-book model

Model the external MBO stream as a marked point process.

Write an event as

\[
e=(\text{type},\text{side},\text{price},
   \text{size},\text{order ID}).
\]

Its conditional intensity is

\[
\lambda_e(X_t^{\rm ext}).
\]

An event produces a deterministic state transformation, conditional on its mark:

\[
X_{t+}=\Phi_e(X_{t-}).
\]

This is a queue-reactive model augmented with recent flow, volatility and common market factors.

A practical specification is

\[
\log \lambda_e
=
\alpha_{e,\mathrm{root}}
+f_e(B_t)
+\beta_e^\top F_t
+\gamma_e^\top Z_t
+\eta_e^\top R_t.
\]

Order-size marks require their own conditional distributions. A sequence of small cancellations and a single large aggressive trade can remove the same visible quantity while having very different implications for future execution.

The natural literature starting point is [Huang, Lehalle and Rosenbaum, *Simulating and Analyzing Order Book Data: The Queue-Reactive Model*](https://arxiv.org/abs/1312.0563).

For this repository, I would estimate transitions initially through historical MBO replay, then use the intensity model as a complementary diagnostic and simulator.

## 3.2 FIFO queue position

Let:

- \(a_t\) be the quantity ahead of us at our resting price.
- \(d_t\) be our displayed quantity.
- \(b_t\) be the external quantity behind us.

At submission, after latency,

\[
a_{t+\delta}=D^{\rm own}_{t+\delta}(p).
\]

The exact state includes the identities and remaining sizes of all orders ahead.

For aggregate eligible executed volume \(v\) at our price, the simplified FIFO dynamics are

\[
f=\min\{d_t,(v-a_t)^+\},
\]

\[
a_{t+}=(a_t-v)^+,
\qquad q_{t+}=q_t-f.
\]

A cancellation of \(c\) contracts ahead gives

\[
a_{t+}=a_t-c.
\]

Cancellations behind have no direct effect on our priority. Price changes and priority-losing modifications of orders ahead remove those orders from our ahead set.

The actual implementation should retain the MBO identity-based logic in [`Sim.on_fill` and `Sim.on_change`](src/ustexec/sim.py#L372). The aggregate equations are useful for estimation and interpretation.

### Queue position has economic value

Define the cost of surrendering priority at the same price:

\[
\mathcal P(X)
=
V(X_{\rm rejoin})-V(X_{\rm keep}).
\]

A front-of-queue order has access to smaller incoming trades that a newly joined order would miss.

That access also creates adverse-selection exposure. Its value therefore depends on conditional order flow and the economic consequences of filling.

This is closely related to [Moallemi and Yuan, *A Model for Queue Position Valuation in a Limit Order Book*](https://moallemi.com/ciamac/papers/queue-value-2016.pdf), which distinguishes the immediate execution value and future optionality associated with queue position.

## 3.3 ZT allocation

CME's published outright matching comparison identifies ZT as 40% FIFO and 60% pro-rata, with the other relevant outright Treasury contracts using FIFO. See [CME Treasury futures product comparison, page 6](https://www.cmegroup.com/content/dam/cmegroup/markets/interest-rates/files/20-year-us-treasury-bond-futures-product-overview.pdf#page=6).

For intuition, let an aggressor execute \(v\) contracts at our level, with external displayed quantity \(D\).

A continuous allocation approximation is

\[
f_{\rm PR}\approx 0.6v\frac{d}{D+d},
\]

\[
f_{\rm FIFO}\approx(0.4v-a)^+,
\]

\[
f\approx\min(d,v,f_{\rm PR}+f_{\rm FIFO}).
\]

This describes the economic incentive, but exact matching also depends on allocation sequencing, integer rounding, special priority and residual rules.

The existing [`prorata` implementation](src/ustexec/sim.py#L390) applies fractional credit to individual recorded fills. It should be treated as an approximation to actual exchange allocation.

The allocation model should ultimately operate on the aggressor's matched quantity at each price, with the applicable exchange allocation sequence validated before claiming exactness.

The important comparative static is

\[
\frac{\partial f_{\rm PR}}{\partial d}
\approx
0.6v\frac{D}{(D+d)^2}>0.
\]

Showing more size increases expected pro-rata allocation, with diminishing returns.

Compared with FIFO:

- Queue age generally has less value.
- Displayed quantity has more direct economic value.
- Small slices can be especially expensive.
- The value of being first at a newly formed price depends on the applicable priority rules.

The measured ZT result is consistent with this distinction. Nearly all its improvement comes from eliminating the imbalance trigger.

---

# 4. Latency, volatility and cross-instrument dynamics

## 4.1 Latency is part of the control problem

A decision at \(t\) is based on

\[
\mathcal F_t
=
\sigma\{e_i:\mathrm{ts\_recv}_i\le t\}.
\]

An instruction selected using this information takes effect at \(t+\delta\), where the primary replay uses \(\delta=1\) ms.

During that interval:

- The existing resting order remains exposed until cancellation takes effect.
- External queues change.
- The intended liquidity can disappear.
- A passive order can become marketable.
- Partial fills can change the remaining parent quantity.

Define the delayed intervention operator

\[
\boxed{
\mathcal M_\delta^a V(X)
=
\mathbb E_X\left[
G_{0:\delta}
+
K_a(X_{\delta-})
+
V\big(\Psi_a(X_{\delta-})\big)
\right].
}
\]

Here:

- \(G_{0:\delta}\) captures fills and running costs during latency.
- \(K_a\) captures immediate execution costs when the message arrives.
- \(\Psi_a\) applies the instruction selected at the original decision time.

The instruction's price and quantity must be fixed using information available when it was sent, subject to the remaining-quantity safety constraint.

The most relevant theoretical reference is [Lehalle and Mounjid, *Limit Order Strategic Placement with Adverse Selection Risk and the Role of Latency*](https://arxiv.org/abs/1610.00261).

## 4.2 Drift and volatility

For each horizon \(h\), estimate

\[
\mu_h(X_t)
=
\mathbb E_t[s(m_{t+h}-m_t)],
\]

\[
\sigma_h^2(X_t)
=
\operatorname{Var}_t[s(m_{t+h}-m_t)].
\]

I would use horizons of

\[
1,\ 5,\ 20,\ 100,\ 500\text{ ms},\quad 2,\ 10\text{ s}.
\]

The particularly valuable predictions are conditional on our own execution outcome:

\[
\mathbb E_t[\Delta m_h\mid \text{passive fill}],
\]

\[
\mathbb E_t[\Delta m_h\mid \text{no fill}],
\]

\[
\mathbb E_t[\Delta m_h\mid \text{far queue depleted}].
\]

These reveal whether a depletion represents:

- A temporary liquidity gap.
- A persistent directional move.
- A liquidity shock likely to refill.
- The beginning of a sequence of adverse moves.

A volatility increase need not always justify crossing. It can also increase passive fill opportunities. The joint fill-price transition distribution determines which effect dominates.

## 4.3 Cross-instrument covariance and lead-lag

Let \(Y_t\) be a vector of consistently scaled price or implied-yield innovations across the available Treasury instruments and maturities.

Use contemporaneously observable measurements of:

- Signed trade flow.
- Touch and multi-level imbalance.
- Queue depletion.
- Microprice changes.
- Realised price innovations.
- Front-versus-second-contract differences.

Estimate a regularised multivariate forecasting model:

\[
Y_{t+h}-Y_t
=
A_hF_t^{\rm local}
+
B_hF_t^{\rm other}
+
\epsilon_{t,h},
\]

with conditional covariance

\[
\Sigma_{t,h}
=
\operatorname{Cov}_t(\epsilon_{t,h}).
\]

A particularly useful feature is the innovation in other contracts unexplained by the local instrument:

\[
z_{i,t}^{\rm lead}
=
\beta_i^\top\Delta Y_{-i,t}
-
\Delta Y_{i,t}.
\]

The coefficients should be estimated using training days only, with shrinkage and consistent units.

A more parsimonious implementation uses level, slope and curvature factors extracted from the Treasury curve. Measure each instrument's deviation from its estimated common-factor move.

### Why this might outperform the local imbalance model

Suppose a ZN buy order sees a moderately adverse local imbalance. Meanwhile ZF and TN have already moved upward, with persistent buying across their queues.

The probability of a second ZN adverse move may have increased substantially even if the local imbalance looks ordinary.

This is the situation where information beyond the local book could change the optimal intervention.

There is empirical precedent for predictive lagged cross-asset order-flow information in [Cont, Cucuringu and Zhang, *Cross-Impact of Order Flow Imbalance in Equity Markets*](https://arxiv.org/abs/2112.13213). Whether that effect survives Treasury futures latency is an empirical question for this dataset.

For a single-instrument parent, cross-instrument covariance informs the conditional distribution of that instrument's future execution costs. There is no need to introduce hypothetical hedging transactions.

**Causality requirement:** cross-instrument features must be constructed using a previous-observation join on `ts_recv`, preserving event ordering, timestamp ties and feed staleness. A future-nearest timestamp join would invalidate the experiment.

---

# 5. Objective function

## 5.1 Primary optimisation problem

The owner's objective is most naturally represented as

\[
\boxed{
\begin{aligned}
\min_{\pi}\quad &\mathbb E[C_T^\pi]\\
\text{subject to}\quad
&q_T=0,\\
&\Pr(C_T^\pi>L_C)\le 0.05,\\
&\Pr(T_{\rm done}^\pi>L_D)\le\alpha_D.
\end{aligned}
}
\]

Here \(L_C,L_D\) represent acceptable cost and completion-time thresholds.

Since numerical tolerances were not specified, I would use B1 as the initial reference for defining the tail and duration constraints, then report a cost versus risk frontier.

The original adverse microprice stop can remain a hard constraint in the first model. Its removal or alteration would constitute a separate research question.

## 5.2 Tractable formulation

A convenient alternative is a risk-adjusted objective:

\[
J^\pi
=
\mathbb E\left[
C_T+
\kappa T_{\rm done}
+
\gamma\int_0^{T_{\rm done}}
\left(\frac{q_t}{Q}\right)^2
\sigma_t^2\,dt
\right]
+
\eta\operatorname{CVaR}_{0.95}(C_T).
\]

The terms penalise:

- Average cost.
- Completion duration.
- Exposure of unexecuted inventory to volatility.
- Expensive execution outcomes.

All coefficients must have consistent units.

For a fixed auxiliary threshold \(z\),

\[
\operatorname{CVaR}_{0.95}(C)
=
\min_z\left[z+20\mathbb E(C-z)^+\right].
\]

This permits a terminal penalty in ordinary dynamic programming when accumulated cost is included in the state. Optimise \(z\) externally on training data.

I would solve several risk-weight choices, including zero risk weights, and retain the cheapest candidate satisfying the prespecified empirical constraints.

---

# 6. Bellman equation and optimal policy

## 6.1 Event-time Bellman equation

Let \(V(X)\) be the minimum expected remaining objective.

At each decision opportunity,

\[
\boxed{
V(X)=
\min_{a\in\mathcal A(X)}
\mathbb E\left[
g(X,a,X')+V(X')
\mid X,a
\right].
}
\]

The state \(X'\) is the next valid decision state following the chosen action and intervening market events.

The holding time is random, making this a semi-Markov decision process.

Define

\[
Q_a(X)
=
\mathbb E[g(X,a,X')+V(X')\mid X,a].
\]

Then

\[
\boxed{\pi^*(X)=\arg\min_a Q_a(X).}
\]

This is the optimal policy for the specified dynamics, admissible actions and objective.

Estimating these action values is the main empirical problem.

## 6.2 Continuous-time QVI

For an instantaneous market event \(e\), let \(g_e\) be its immediate execution cost.

The uncontrolled generator is

\[
\mathcal LV(X)
=
\sum_e\lambda_e(X)
\left[
g_e(X)+V(\Phi_e(X))-V(X)
\right].
\]

Where drift and covariance are represented through continuous state factors, their generator terms are

\[
\mu^\top\nabla V+
\frac12\operatorname{tr}
\left(\Sigma\nabla^2 V\right).
\]

Price movements already represented by the event process should not be counted again in these terms.

Let

\[
\mathcal M_\delta V
=
\min_{a\in\mathcal A_{\rm intervention}}
\mathcal M_\delta^a V.
\]

Using calendar time \(t\), the cost-minimisation QVI is

\[
\boxed{
\min\left\{
\partial_t V+\mathcal LV+r(X),
\quad
\mathcal M_\delta V-V
\right\}=0.
}
\]

Here \(r(X)\) is the running risk and duration penalty.

The optimal policy has a continuation region and multiple intervention regions.

- Continue when waiting minimises expected cost.
- Cancel when retaining the current order has negative continuation value.
- Improve when better priority compensates for the price concession.
- Cross when obtaining available liquidity has greater expected value than waiting.
- Sweep when the compulsory completion boundary is reached.

When a message is pending, the intervention set is restricted according to the simulator's outstanding-message rules.

## 6.3 Terminal condition

Let \(D_j\) be the remaining available aggressive depth at level \(j\), after deducting any previously consumed liquidity.

Define

\[
u_j=
\min\left(D_j,\left[q-\sum_{k<j}u_k\right]^+\right).
\]

The terminal execution cost is

\[
H(q,B)=
\frac1Q
\sum_j u_j s(p_j-m_0)
+
H_{\rm exhausted}.
\]

Thus

\[
V(T,X)=H(q,B)
\]

for the expected remaining-cost formulation, with accumulated-cost-dependent penalties added when applicable.

For a hard execution deadline, the final sweep must be committed sufficiently early to allow its latency. The existing simulator's horizon-trigger semantics should be distinguished from a strict physical completion deadline.

---

# 7. Structure of the optimal policy

## 7.1 The correct crossing threshold

Consider a simplified one-tick market, a small buy order, and an immediately executable ask at price \(A\).

Suppose continuing passively results in:

| Outcome | Probability | Cost relative to crossing at \(A\) |
|---|---:|---:|
| Fill at existing bid | \(p_f\) | −1 tick |
| Recover at old ask | \(p_r\) | 0 |
| Chase beyond old ask | \(p_c\) | \(L\) ticks on average |

Then

\[
Q_{\rm wait}-Q_{\rm cross}
=
-p_f+p_cL.
\]

The optimal decision is

\[
\boxed{\text{Cross iff }p_cL>p_f.}
\]

The probability of the next adverse move does not appear directly.

What matters is the expected loss on orders that cannot be recovered at the old ask, compared with the expected value of passive fills sacrificed.

### Recovering the approximate 90% threshold

Let \(p\) be the probability that the next move goes against us, and \(r\) the probability of recovery at the old ask conditional on that move.

For the simplified case,

\[
p_f=1-p,\qquad p_c=p(1-r).
\]

Cross when

\[
p(1-r)L>1-p.
\]

Therefore

\[
\boxed{
p>p^*=\frac{1}{1+(1-r)L}.
}
\]

For a one-tick chase loss:

| Recovery probability | Required adverse probability |
|---:|---:|
| 83% | 85.5% |
| 90% | 90.9% |
| 93% | 93.5% |
| 97% | 97.1% |

This explains why improving the next-direction AUC from 0.868 to 0.871 has little economic effect.

It is the quality of the conditional predictions near the intervention boundary that matters.

## 7.2 Latency-adjusted crossing

Now let \(Y\) be the quantity obtained by an IOC after latency and \(X'\) the resulting state.

The correct comparison becomes

\[
Q_{\rm IOC}(X)
=
\mathbb E_X
\left[
G_{\rm latency}
+
K_{\rm IOC}(Y)
+
V(X')
\right].
\]

A failed IOC may destroy valuable priority while securing no liquidity.

The crucial joint prediction is therefore:

\[
\Pr(
\text{expensive passive continuation},
\ \text{IOC still executable after latency}
\mid X_t).
\]

A model can predict a highly adverse event accurately, yet provide no improvement because all relevant liquidity disappears before the IOC arrives.

This is likely one reason the 10 ms depletion predictor did not translate into a strong policy.

## 7.3 Wide spreads

Suppose the spread is \(w\ge2\) ticks.

Joining one tick inside:

- Costs one tick more than joining the current own touch.
- Can establish priority at an empty price.
- Still saves \(w-1\) ticks relative to crossing.
- May intercept opposite orders that would otherwise establish the new opposite touch.

Define the continuation cost for improving by \(k\) ticks:

\[
Q_{\rm improve}(k)
=
\mathbb E[
G_\delta+V(X'_{\rm improve,k})
].
\]

The optimum is

\[
k^*=\arg\min_{0\le k<w}Q_{\rm improve}(k).
\]

For a two-tick spread, the relevant choice is usually between retaining the existing price and improving by one tick.

B1 implicitly assumes that a newly formed priority position justifies the concession.

The development results support this assumption on average, especially for smaller FIFO orders. The optimal policy can additionally distinguish a temporary quote withdrawal from a persistent directional gap.

## 7.4 Large orders exceeding the touch

Let \(K_X(u)\) be the cost of aggressively executing \(u\) contracts through the observable available depth.

Ignoring latency momentarily,

\[
V(X)=
\min_{0\le u\le q}
\left\{
K_X(u)+V_{\rm cont}(q-u,X_u)
\right\}.
\]

For a discrete additional contract, define the marginal benefit

\[
MB(u)=
V_{\rm cont}(q-u,X_u)
-
V_{\rm cont}(q-u-1,X_{u+1}).
\]

The marginal cost is

\[
MC(u)=K_X(u+1)-K_X(u).
\]

An additional aggressive contract is attractive when

\[
\boxed{MC(u)<MB(u).}
\]

If marginal costs are increasing and marginal continuation benefits decreasing, this produces a threshold quantity. Without those properties, evaluate the finite action grid directly.

This predicts an intermediate policy:

- Retain passive exposure while priority is valuable.
- Take a limited quantity when current depth is unusually favourable compared with the forecast cost of the residual.
- Avoid crossing deeper levels unless the continuation cost justifies their marginal price.
- Increase urgency when expected fill capacity falls below remaining inventory.

A particularly informative state variable is

\[
\rho_h=
\frac{q_t}
{\mathbb E_t[\text{eligible passive volume over }h]+\epsilon}.
\]

The raw ratio \(q/D_{\rm touch}\) measures immediate relative size. The ratio \(\rho_h\) measures whether the market is likely to supply the required quantity before the relevant risk horizon.

That distinction is central for large parents.

## 7.5 Comparative statics

These are conditional tendencies under otherwise similar states. General monotonicity does not hold for every possible order-book model.

| State change | Expected optimal response |
|---|---|
| Less FIFO quantity ahead | Retain priority more often |
| Greater persistent adverse drift | Increase aggressive execution |
| Greater probability of recovery | Cross less often |
| Higher latency | Reduce interventions reliant on fleeting liquidity |
| Higher volatility with substantial residual exposure | Increase urgency when risk penalties dominate |
| Greater passive trade intensity | Remain passive more often |
| Rapid cancellations ahead | Value the improving queue position |
| Rapid far-side cancellation without executed volume | Distinguish withdrawal from genuine demand |
| Larger remaining quantity relative to expected passive capacity | Increase partial aggressive execution |
| Wider spread with a credible empty inside price | Improve more often |
| Greater correlated adverse flow in leading instruments | Cross earlier if local liquidity is still accessible |
| Less time before compulsory completion | Increase execution urgency |
| Greater pro-rata allocation | Increase the relative value of displayed quantity |

---

# 8. Concrete estimation and solution algorithm

I recommend **approximate policy iteration using paired counterfactual MBO replay**, initially anchored to B1.

This is particularly suitable because the historical external book is assumed to be unaffected by our decisions.

A related early empirical application of dynamic execution learning is [Nevmyvaka, Feng and Kearns, *Reinforcement Learning for Optimized Trade Execution*](https://mlanthology.org/icml/2006/nevmyvaka2006icml-reinforcement/).

## 8.1 Estimate action advantages directly

Define the B1 continuation cost

\[
V^{B1}(X)
=
\mathbb E[C_{\rm remaining}^{B1}\mid X].
\]

For action \(a\), execute that action and thereafter follow B1:

\[
Q^{B1}(X,a)
=
\mathbb E[
g(X,a,X')+V^{B1}(X')
\mid X,a
].
\]

Define the saving from deviating:

\[
\boxed{
A^{B1}(X,a)=V^{B1}(X)-Q^{B1}(X,a).
}
\]

Positive \(A\) means that intervention is expected to improve on B1.

This quantity incorporates:

- Fill probability.
- Execution price.
- Existing priority.
- Latency.
- Partial fills.
- Failed IOC consequences.
- Subsequent chasing.
- Final liquidation cost.

The principal advantage is that we can generate **paired labels on the same future market path**.

For state \(X_i\), replay two virtual continuations:

\[
y_{i,a}
=
C_i^{B1}
-
C_i^{a\rightarrow B1}.
\]

The market's subsequent directional movement is shared by the two paths, which can reduce label variance substantially.

In the exact known-model case, selecting the action minimising \(Q^{B1}\), while retaining B1 as an available action, gives the standard policy-improvement result:

\[
V^{\pi_1}(X)\le V^{B1}(X).
\]

With estimated action values, this guarantee requires qualification. Estimation noise and distribution shift can reverse it. That is why conservative intervention and out-of-fold replay are essential.

## 8.2 State grid

The following is a proposed initial discretisation. It is intentionally small enough to estimate on 17 sessions using pooling and regularisation.

| Variable | Suggested representation |
|---|---|
| Spread | 1, 2, 3+ ticks |
| External imbalance | 10 quantile bins, finer adverse tail |
| Own/far depth | Contract and hour-normalised quintiles |
| Queue ahead / own depth | 0, 0–10%, 10–25%, 25–50%, 50–75%, 75–100% |
| Queue ahead / remaining | 0, <0.25, 0.25–1, 1–4, >4 |
| Remaining / available far depth | <0.1, 0.1–0.25, 0.25–0.5, 0.5–1, 1–2, >2 |
| Fraction of parent remaining | 0–10%, 10–25%, 25–50%, 50–75%, 75–100% |
| Price displacement from arrival | Half-tick increments, clipped outside central range |
| Time since last price move | Logarithmic bins from 1 ms to 10 s+ |
| Time to deadline | Logarithmic bins, finer near expiry |
| Flow | Exponential filters at 5, 20, 100, 500 ms and 2 s |
| Volatility | Contract-specific terciles |
| Local drift | Signed forecast quantiles |
| Cross-instrument innovation | Signed forecast quantiles |
| Remaining stop distance | Relative distance to existing stop |
| Pending action | Kind, price, quantity and remaining latency |

Use these bins for interpretation, back-off estimates and diagnostic tables. Do not construct the full Cartesian product.

Use a regularised tree ensemble, additive model with interactions, or another low-complexity regression model for the action values.

All normalisation and quantile boundaries must be fitted on the training folds.

## 8.3 Initial action grid

```text
KEEP
B1_CONTINUE
JOIN_TOUCH
IMPROVE_ONE_TICK

IOC_AT_CURRENT_FAR:
    25% of remaining
    50% of remaining
    full remaining
    available touch quantity

MARKETABLE_LIMIT_WITH_RESTING_RESIDUAL

SWEEP_AT_MANDATORY_BOUNDARY
```

Round quantities to integer contracts, remove duplicate actions and restrict them to feasible residual quantities.

The earlier rejected slicing experiments are a reason to keep the full passive remainder displayed in the initial FIFO model. Adaptive aggressive quantities can be investigated independently of repeated passive slicing.

## 8.4 Transition estimation

For a tabular baseline, estimate

\[
\widehat P^a_{ij}
=
\frac{N^a_{ij}+\alpha P^a_{0,ij}}
     {N^a_i+\alpha},
\]

where \(P_0\) is a pooled transition distribution for a coarser state.

Estimate the joint empirical distributions of:

- Holding time until the next decision.
- Passive fill quantity.
- Active fill quantity.
- Queue position after the action.
- Signed price movement.
- Remaining depth.
- Spread transition.
- Recovery versus continued adverse movement.

Use short event-path blocks from historical replay to preserve the dependence between these variables.

The finite-horizon recursion is then

\[
V_n(i)=
\min_a
\left[
\widehat g_n(i,a)+
\sum_j\widehat P^a_{ij}V_{n+1}(j)
\right].
\]

For variable holding times, transition to the appropriate later time-to-go bucket.

The primary implementation should use fitted action values because the full state is too large for reliable tabulation.

## 8.5 Fitted policy iteration

```text
π₀ = B1

For iteration k = 0, 1, 2:

    Replay πₖ on training days.

    At selected causal decision states:
        Snapshot the virtual parent and queue state.

        For each feasible action a:
            Apply a after latency.
            Follow πₖ for the remaining parent.
            Record incremental cost relative to πₖ.
            Record duration, tail cost and fill sources.

    Fit conditional action advantages.

    Estimate uncertainty by whole-day resampling.

    Construct πₖ₊₁:
        Use the best supported action
        only when its conservative advantage is positive.
        Otherwise retain πₖ.

    Evaluate the complete policy on held-out development days.
```

The conservative action rule is

\[
\pi_{k+1}(X)
=
\begin{cases}
a^*,&
\widehat A(X,a^*)-
\beta\widehat{\mathrm{SE}}(X,a^*)>\epsilon,\\
\pi_k(X),&\text{otherwise}.
\end{cases}
\]

Here \(\epsilon\) is a minimum economic improvement and \(\beta\) controls estimation conservatism.

First learn the one-step improvement policy. Multiple policy-iteration passes should be attempted only if the first pass survives validation.

## 8.6 Computational implementation

Branching and replaying the whole remaining day independently for every action at every event would be expensive.

Instead:

1. Replay the shared external book once.
2. Instantiate additional virtual orders at selected decision epochs.
3. Copy the parent-specific state, including queue membership and taken-liquidity ledger.
4. Run all alternative virtual continuations against subsequent common MBO events.
5. Retire each branch when completed.

Sample decision states causally at economically important events:

- A move away from the existing resting price.
- A significant change in queue position.
- Far-side depth entering an extreme region.
- A spread opening.
- A large correlated innovation.
- A partial parent fill.
- A change in expected passive capacity.

Include randomly sampled ordinary decision states to measure false positives and avoid selection bias.

Oversampling using future realised outcomes would require explicit sampling corrections and should be avoided initially.

---

# 9. Integration with the current simulator

The existing code provides most of the necessary execution machinery.

| Existing component | Relevant functionality |
|---|---|
| [`Policy`](src/ustexec/sim.py#L30) | Immutable policy specification |
| [`VOrder`](src/ustexec/sim.py#L104) | Parent, queue, pending actions and fill accounting |
| [`Sim._avail`](src/ustexec/sim.py#L183) | Liquidity remaining after own consumption |
| [`Sim._sweep`](src/ustexec/sim.py#L219) | Bounded and multi-level aggressive execution |
| [`Sim._rest_at`](src/ustexec/sim.py#L312) | Queue membership at submission |
| [`Sim._execute_pending`](src/ustexec/sim.py#L472) | Delayed interventions |
| [`Sim._decide`](src/ustexec/sim.py#L498) | Current policy control logic |
| [`features.py`](src/ustexec/features.py#L73) | Existing 16-dimensional feature vector |
| [`run`](src/ustexec/sim.py#L732) | Event-level book replay |

## 9.1 Proposed policy interface

Conceptually, extend `Policy` with an immutable fitted controller:

```python
@dataclass(frozen=True, slots=True)
class ControlAction:
    kind: str
    price: int
    qty: int


class Controller(Protocol):
    def decide(
        self,
        state: ControlState,
    ) -> ControlAction: ...
```

The decision sequence should be:

```python
if compulsory_completion:
    schedule_sweep()
elif controller is not None:
    state = build_causal_control_state(...)
    action = controller.decide(state)
    schedule_action(action, latency_ns)
else:
    existing_policy_logic(...)
```

The controller should have no access to future records, oracle direction, future labels or the full record array.

Keep execution accounting, queue handling and latency in the simulator. The controller supplies an instruction.

## 9.2 Simulator issues to address before trusting the optimum

### A. Decision scheduler

[`Sim.step`](src/ustexec/sim.py#L695) can return immediately when the top of book is unchanged, no order is dirty and no wake-up is due.

A cross-instrument strategy needs additional decision opportunities when a leading instrument changes, even if the local book remains unchanged.

Similarly, significant changes in deeper depth or order composition may deserve a decision despite an unchanged touch quantity.

These triggers must be represented explicitly and applied consistently to policy comparisons.

### B. Exact scheduled action times

[`exec_due`](src/ustexec/sim.py#L673) processes pending messages before the next applicable exchange event.

This preserves much of the intended event ordering, but the recorded execution time and subsequent message scheduling can be displaced to the next observed event.

For latency-sensitive policies I would implement an explicit chronological scheduler merging:

- Completed market events.
- Parent arrivals.
- Pending-message arrivals.
- Decision wake-ups.
- Compulsory completion deadlines.

Specify timestamp ties deterministically.

### C. Arrival midpoint

[`_start`](src/ustexec/sim.py#L463) establishes the benchmark when the parent is first processed at a market event.

A strict arrival benchmark should use the last valid book available at the actual parent arrival timestamp. The first subsequent event can already contain new information.

Preserve the existing benchmark for reproduction, then run a separately labelled sensitivity with exact arrival scheduling.

### D. Crossing-add fills

[`on_cross_add`](src/ustexec/sim.py#L430) credits opposite incoming orders whose prices cross the virtual resting order.

There is a legitimate economic reason these orders could fill us. However, the historical subsequent book path still contains the incoming order that would have been consumed in the counterfactual market.

This problem becomes more significant for large virtual inventory.

I would evaluate every new policy against matched baselines with full, half and zero crossing-add credit, and report the contribution by fill source.

### E. ZT allocation

Validate aggressor-level allocation, rounding and priority behaviour using reconstructed MBO executions before relying on fine distinctions between ZT policies.

### F. Completion accounting

[`scripts/replay_b0.py:543–545`](scripts/replay_b0.py#L543) skips orders that have not started or still have remaining quantity.

A compulsory-execution objective must reconcile the entire arrival population. Incomplete orders cannot silently disappear from the performance statistic.

Either guarantee terminal completion or explicitly mark the replay as failing the completion requirement.

### G. Oracle isolation

The existing replay driver computes `next_mid_dir` even for policy sets that do not require it.

The proposed training and evaluation path should exclude this array entirely, reserving it for clearly segregated diagnostic experiments.

---

# 10. Why B1 works

B1 has three economically sound properties.

### 1. It monetises the asymmetric value of waiting

In a one-tick market, a passive fill saves one tick relative to crossing.

A missed passive fill followed by recovery at the old ask generally costs nothing relative to crossing immediately.

Only the unrecovered miss creates incremental loss.

The difference between the cost of an unnecessary intervention and the benefit of a correctly timed intervention explains the high crossing threshold.

### 2. It preserves valuable queue priority

Every unnecessary cancellation sacrifices a position that may have taken a long time to acquire.

The opportunity cost of cancellation depends on the conditional expected volume that will reach that position before a price move.

B1 preserves that option while the price remains competitive.

### 3. It seeks priority when doing so is relatively inexpensive

A two-tick spread provides a useful intermediate action. Improving by one tick establishes a potentially valuable price without paying the entire spread.

The reanalysis shows that these rare opportunities contribute materially to total savings.

### What the optimal policy adds

The proposed model generalises B1 in four specific ways.

| Situation | B1 | Optimal control |
|---|---|---|
| Ordinary one-tick book | Rest | Usually rest |
| Persistent adverse flow with accessible liquidity | Continue waiting | Cross when expected continuation loss justifies it |
| Wide spread | Improve one tick | Compare priority value with price concession and adverse selection |
| Large residual relative to expected fills | Continue passively until stop | Optimise partial aggressive quantity and residual priority |
| Rapidly approaching completion boundary | Wait for compulsory rule | Anticipate increasing residual liquidation cost |

The most successful learned policy may still look remarkably simple after fitting. A complicated decision model can produce a large region in which the same simple action is optimal.

---

# 11. An honest ceiling

There are three distinct ceilings.

## 11.1 Accounting opportunity

The development replay indicates sufficient expensive outcomes for a 50% reduction to be conceivable.

The analysis in Section 1 establishes the scale of improvement required.

It does not establish whether those outcomes can be distinguished early enough to act.

## 11.2 Perfect-information ceiling

The existing next-mid oracle is informative, but it is not a tight mathematical bound on the optimal execution policy.

A better diagnostic is a perfect-foresight dynamic program on a restricted action set:

\[
C^{\rm PI}(\omega)=
\min_{\{a_t\}\text{ with future path known}}
C(\omega,\{a_t\}).
\]

For the same feasible action set and simulator,

\[
\mathbb E[C^{\rm PI}]
\le
\mathbb E[C^{\pi^*}]
\le
\mathbb E[C^{B1}].
\]

This retains queue constraints, finite liquidity, delayed actions and compulsory completion.

An information-relaxation penalty could tighten the lower bound, following [Brown, Smith and Sun, *Information Relaxations and Duality in Stochastic Dynamic Programs*](https://people.duke.edu/~psun/bio/DP_Dual_7_10_2009.pdf).

Such a diagnostic must remain completely separate from the causal controller. Even perfect foresight cannot create liquidity that is unavailable when the instruction arrives.

## 11.3 Realistic research expectation

My subjective assessment, based on the existing development evidence, is:

| Segment | Existing B1 saving | Ambitious causal research target |
|---|---:|---:|
| FIFO, 1k | 32.2% | 40–55% |
| FIFO, 5k | 23.2% | 30–45% |
| FIFO, 10k | 20.4% | 25–40% |
| FIFO, 50k | 14.4% | 20–30% |
| **FIFO overall** | **22.6%** | **30–40%** |
| ZT | 45.3% | 45–55%, conditional on allocation validity |

These ranges are research judgments, not fitted estimates or confidence intervals.

The case for a broad 50% reduction would become much stronger if a genuinely independent cross-instrument signal were shown to predict expensive continuation while liquidity remains executable.

The largest obstacle is that the states most in need of intervention may also be the states in which intervention has become impossible.

---

# 12. The three highest-value experiments

## Experiment 1 — Estimate the value of an immediate deviation from B1

**Priority: highest.**

### Hypothesis

The conditional cost difference between waiting and crossing predicts profitable interventions more accurately than the next price move or far-side depletion probability.

### Method

At selected causal states encountered under B1, branch into:

1. Continue B1.
2. Send a far-touch IOC, then resume B1.
3. Submit a marketable limit with a resting residual, then resume B1.

Measure the paired difference in final parent cost.

Fit:

\[
\widehat A(X)=
\mathbb E[
C^{B1}-C^{\rm IOC\rightarrow B1}
\mid X].
\]

Start with queue position, remaining quantity, local book shape, recent flow, duration, volatility and signed displacement.

Use whole-day cross-fitting.

### Critical diagnostic

For each predicted advantage bucket, report:

- Mean realised paired saving.
- Fraction of attempted interventions that actually obtain liquidity.
- Cost of incorrect interventions.
- Expensive continuations avoided.
- Priority loss after failed interventions.

### Decision criterion

Continue development only if a positive advantage region survives held-out development days and matched pessimistic fill assumptions.

This experiment directly answers whether sufficient local information exists to improve B1.

---

## Experiment 2 — Predict persistent adverse moves using the Treasury curve

**Priority: highest potential source of new information.**

### Hypothesis

Cross-instrument order flow predicts the expensive continuation states that local imbalance cannot distinguish.

### Method

Extend Experiment 1 with causal innovations from:

- ZT, Z3N and ZF at the short end.
- ZF, ZN and TN around the belly.
- TN, ZB, TWE and UB at the long end.
- Front and second contracts, with appropriate liquidity filters.

Construct lagged features over 1–500 ms, using receive-time ordering and training-fold scaling.

Compare:

\[
\widehat A_{\rm local}(X)
\]

against

\[
\widehat A_{\rm local+curve}(X,Z).
\]

As auxiliary targets, estimate:

\[
\Pr(\text{second adverse move before recovery}\mid X,Z)
\]

and the residual quantity exposed to that event.

### Critical diagnostic

Introduce additional observation delays on the cross-instrument features.

A signal that disappears with a small realistic delay is unlikely to improve the actual execution policy.

Report improvement by market regime and by whether the local instrument has already repriced.

### Decision criterion

Require incremental paired execution savings over the local-only controller at 1 ms latency, with economically credible performance at 0.5 and 2 ms.

---

## Experiment 3 — Optimise aggressive quantity for large parents

**Priority: essential for a broad 50% objective.**

### Hypothesis

When the remaining quantity exceeds the expected passive capacity, selective aggressive execution reduces expensive residual chasing without sacrificing the entire value of passive execution.

### Method

Maintain full passive display initially.

At eligible states, evaluate:

\[
u\in
\left\{
0,\left\lfloor0.25q\right\rfloor,
\left\lfloor0.5q\right\rfloor,
\min(q,D_{\rm far}),q
\right\}.
\]

Compare bounded aggressive execution with the B1 continuation, accounting for realistic cancellation, replacement and latency.

Estimate:

\[
Q(X,u)=
\mathbb E[
K_X(u)+V_{\rm cont}(q-Y,X')
].
\]

Include:

- Available depth through several levels.
- Expected replenishment.
- Estimated passive fill capacity.
- Existing queue priority.
- Remaining stop distance.
- Cross-instrument adverse pressure.

### Critical diagnostic

Compare results under:

- Normal FIFO.
- No advancement on cancellations.
- Half passive-fill credit.
- Half and zero crossing-add credit.
- Strict trade-through eligibility.
- Absorb stress where relevant.
- Larger latency.
- Conservative available-depth assumptions.

### Decision criterion

Require improvement over B1 for 25k and 50k orders, with acceptable cost tails, duration and completion under conservative assumptions.

This experiment has more potential to address the large-order weakness than another variation of a binary imbalance threshold.

---

# 13. Validation protocol

The existing fixed sample split should remain unchanged.

A proposed development-only protocol is:

1. Use the 17 authorised sessions from `runs/wave1/dev_days.txt`.
2. Split into contiguous day blocks of approximately four days each.
3. Use nested training and validation for action-grid selection, regularisation and intervention thresholds.
4. Also conduct expanding-window evaluation to check temporal stability.
5. Fit all features, normalisers and covariance estimates within the training folds.
6. Replay the complete selected policy on held-out development days.
7. Pair observations by contract, day, arrival timestamp, direction and size.
8. Bootstrap whole days jointly across contracts and sizes.
9. Report all attempted variants, including failures, in the research trial log when experiments are executed.
10. Keep the currently protected test sample untouched.

The primary statistic should remain the equal-weight FIFO percentage reduction, with ZT separately reported.

Secondary metrics should include:

- Incremental improvement over B1.
- Every contract-size cell.
- p95, p99 and expected shortfall.
- Median and p90 completion duration.
- Completion rate.
- Stop frequency.
- Passive quantity share by fill source.
- Performance under each matched stress.
- The fraction of decisions that differ from B1.

A p95-only check is insufficient given the observed concentration of losses in approximately 3% of parents.

Any future replay should use the repository's locked Python environment, with at most four workers.

---

# Final recommendation

Build a **B1-based approximate dynamic programming controller**.

Its initial decision rule should be:

\[
\boxed{
\text{Deviate from B1 only when the estimated reduction in}
\atop
\text{remaining parent execution cost exceeds its uncertainty.}
}
\]

For a one-tick market and a small order, this reduces approximately to

\[
\boxed{
\text{Expected unrecovered chase loss}
>
\text{forgone passive savings}
+
\text{intervention costs}.
}
\]

For a large order, apply the same comparison marginally to the quantity that can actually be executed.

The first task is establishing whether the dangerous 3–5% of outcomes can be recognised while useful liquidity remains available. The second is determining how much of that liquidity should be taken.

Those two questions determine whether this research can advance materially beyond B1.

**Status:** The existing development results and descriptive calculations above were verified read-only. The proposed optimal controller and its three experiments remain unimplemented and unbacktested, consistent with the instruction not to edit files. The sandbox prevented `uv` from acquiring its cache lock, and its escalation request failed, so I used read-only in-memory JavaScript calculations on the saved development results. No new model trial was conducted, no protected test data was read, and no files were changed.