"""The discretized state, the Bellman solver and the table policy (ustexec.mdp)."""

from __future__ import annotations

import numpy as np

from tests.test_sim import BASE, T, recs
from ustexec import mdp
from ustexec.sim import Policy, Sim, VOrder, run

DFLT = tuple([mdp.DEFAULT] * mdp.N_STATES)


def table_all(action: int) -> tuple[int, ...]:
    return tuple([action] * mdp.N_STATES)


def test_encode_decode_round_trip() -> None:
    rng = np.random.default_rng(0)
    for i in rng.integers(0, mdp.N_STATES, 200):
        assert mdp.encode(mdp.decode(int(i))) == int(i)
    assert mdp.imb_bucket(0, 10) == 0
    assert mdp.imb_bucket(5, 5) == 2
    assert mdp.imb_bucket(96, 4) == len(mdp.IMB_EDGES)


def test_default_table_matches_wide_never() -> None:
    # Spread opens to 2 ticks: both rest inside at 1100 and trade with a seller posting there.
    rows = [
        ("A", "B", 1, 1000, 10),
        ("A", "A", 3, 1200, 50),
        ("N", "N", 0, 0, 0),
        ("N", "N", 0, 0, 0),
        ("A", "A", 7, 1100, 5),
    ]
    b1 = Policy("w", theta=1.01, stop_ticks=1e9, improve_wide=True, horizon_s=1e9)
    tab = Policy("t", theta=1.01, stop_ticks=1e9, horizon_s=1e9, table=DFLT)
    o1, o2 = run(recs(rows), T, [(2_000_000, True, 2)], [b1, tab], 500_000)
    assert o1.cash == o2.cash == 2 * 11.0 and o2.src.get("crossadd") == 2


def test_cross_table_lifts_the_ask_at_once() -> None:
    rows = [*BASE, ("N", "N", 0, 0, 0), ("N", "N", 0, 0, 0)]
    pol = Policy("x", theta=1.01, stop_ticks=1e9, horizon_s=1e9, table=table_all(mdp.A_CROSS))
    o = run(recs(rows), T, [(3_000_000, True, 4)], [pol], 500_000)[0]
    assert o.rem == 0 and o.passive_qty == 0 and o.cash == 4 * 11.0


def test_wait_table_never_rests() -> None:
    # A seller hits the whole bid: a resting buy would fill, a waiting one does not.
    rows = [*BASE, ("N", "N", 0, 0, 0), ("F", "B", 1, 1000, 10), ("F", "B", 2, 1000, 5)]
    wait = Policy("w", theta=1.01, stop_ticks=1e9, horizon_s=1e9, table=table_all(mdp.A_WAIT))
    o = run(recs(rows), T, [(3_000_000, True, 4)], [wait], 500_000)[0]
    assert o.rem == 4 and o.rest_px == 0


def test_behind_table_rests_one_tick_behind() -> None:
    rows = [*BASE, ("N", "N", 0, 0, 0), ("N", "N", 0, 0, 0)]
    pol = Policy("b", theta=1.01, stop_ticks=1e9, horizon_s=1e9, table=table_all(mdp.A_BEHIND))
    o = run(recs(rows), T, [(3_000_000, True, 4)], [pol], 500_000)[0]
    assert o.rest_px == 900


def test_logging_records_epochs_and_shadow_crosses() -> None:
    rows = [*BASE, ("N", "N", 0, 0, 0), ("A", "B", 4, 1000, 20)]  # order 4 joins behind us
    rows += [("F", "B", 1, 1000, 10), ("F", "B", 2, 1000, 5), ("F", "B", 4, 1000, 4)]
    log = Policy("l", theta=1.01, stop_ticks=1e9, horizon_s=1e9, log_states=True)
    o = run(recs(rows), T, [(3_000_000, True, 4)], [log], 500_000)[0]
    assert o.rem == 0 and len(o.log) >= 2
    assert o.log[0][2] == mdp.A_TOUCH and mdp.decode(o.log[0][1])["status"] == mdp.NONE
    # every epoch gets a shadow cross; the first one would have lifted the 50-lot ask at 1100
    assert len(o.shadow) == len(o.log)
    idx, got, cash, *_ = o.shadow[0]
    assert idx == 0 and got == 4 and cash == 4 * 11.0


def test_cross_input_is_causal() -> None:
    """The cross digit sees the other contract only up to t - 1 ms (CROSS_LAG_NS)."""
    sim = Sim(tick=T, latency_ns=500_000)
    for oid, is_bid, px, q in ((1, True, 1000, 10), (3, False, 1100, 10)):
        sim.book.add(oid, is_bid, px, q)
    o = VOrder(policy=Policy("t", theta=1.01, stop_ticks=1e9), is_buy=True, total=1, t_arr=0)
    o.own0 = 1000
    t = 100_000_000
    # the other contract's mid rose 0.5 ms ago: not yet usable
    sim.cross_ts = np.array([0, t - 500_000], dtype=np.int64)
    sim.cross_v = np.array([10, 11], dtype=np.int64)
    assert mdp.decode(sim.mdp_state(o, t))["cross"] == 1
    # ... 2 ms ago: usable, and adverse for a buy
    sim.cross_ts = np.array([0, t - 2_000_000], dtype=np.int64)
    assert mdp.decode(sim.mdp_state(o, t))["cross"] == 2
    # ... 7 ms ago: outside the 5 ms window
    sim.cross_ts = np.array([0, t - 7_000_000], dtype=np.int64)
    assert mdp.decode(sim.mdp_state(o, t))["cross"] == 1


def test_own_drift_and_volatility_use_past_mid_changes_only() -> None:
    sim = Sim(tick=T, latency_ns=500_000)
    sim.book.add(1, True, 1000, 10)
    sim.book.add(3, False, 1100, 10)
    o = VOrder(policy=Policy("t", theta=1.01, stop_ticks=1e9), is_buy=True, total=1, t_arr=0)
    o.own0 = 1000
    t = 10_000_000_000
    sim.mid_ts, sim.mid_v = [t - 3_000_000_000, t - 100], [1900, 2100]
    dg = mdp.decode(sim.mdp_state(o, t))
    assert dg["drift"] == 2 and dg["vol"] == 1  # up 2 ticks since t - 2 s (adverse for a buy)
    sim.mid_ts.append(t + 1)  # a later change must not count
    sim.mid_v.append(2300)
    assert mdp.decode(sim.mdp_state(o, t)) == dg


def _toy_model(n_cross: int, cross_cost: float) -> mdp.Model:
    """One state: resting (default) costs 0.1 on average; crossing costs ``cross_cost``."""
    s0 = 0
    rng = np.random.default_rng(1)
    rest_r = 0.1 + rng.normal(0, 0.5, 5000)
    s = np.r_[np.full(5000, s0), np.full(n_cross, s0)]
    a = np.r_[np.full(5000, mdp.A_TOUCH), np.full(n_cross, mdp.A_CROSS)]
    r = np.r_[rest_r, np.full(n_cross, cross_cost)]
    return mdp.Model(s=s, a=a, r=r, w=np.zeros(len(s)), s2=np.zeros(len(s), dtype=np.int64))


def test_solver_switches_only_with_enough_evidence() -> None:
    sol = mdp.solve(_toy_model(1000, -0.2), min_n=200, t_min=2.0)
    assert sol.policy[0] == mdp.A_CROSS and abs(sol.v[0] + 0.2) < 1e-9
    assert mdp.solve(_toy_model(100, -0.2), min_n=200).policy[0] == mdp.DEFAULT  # too few samples
    assert mdp.solve(_toy_model(1000, 0.095), min_n=200).policy[0] == mdp.DEFAULT  # not significant


def test_value_iteration_chains_states() -> None:
    # s0 -(rest)-> s1 with r = 0.1; s1 terminal cost under rest 1.0, under cross 0.5.
    s1 = 7
    n = 1000
    m = mdp.Model(
        s=np.r_[np.zeros(n), np.full(n, s1), np.full(n, s1)].astype(np.int64),
        a=np.r_[np.full(n, mdp.A_TOUCH), np.full(n, mdp.A_TOUCH), np.full(n, mdp.A_CROSS)],
        r=np.r_[np.full(n, 0.1), np.full(n, 1.0), np.full(n, 0.5)],
        w=np.r_[np.ones(n), np.zeros(2 * n)],
        s2=np.r_[np.full(n, s1), np.zeros(2 * n)].astype(np.int64),
    )
    sol = mdp.solve(m, min_n=100, t_min=2.0)
    assert sol.policy[s1] == mdp.A_CROSS and abs(sol.v[0] - 0.6) < 1e-9
    v_b1 = mdp.evaluate(m, np.full(mdp.N_STATES, mdp.DEFAULT))
    assert abs(v_b1[0] - 1.1) < 1e-9


def test_design_effect_of_duplicated_samples_is_two() -> None:
    rng = np.random.default_rng(2)
    r = np.repeat(rng.normal(0, 1, 500), 2)  # every cluster holds two identical samples
    n = len(r)
    m = mdp.Model(
        s=np.zeros(n, dtype=np.int64),
        a=np.full(n, mdp.A_TOUCH),
        r=r,
        w=np.zeros(n),
        s2=np.zeros(n, dtype=np.int64),
        c=np.repeat(np.arange(500), 2),
    )
    d = mdp.design_effect(m, np.zeros(mdp.N_STATES))
    assert abs(d[0, mdp.A_TOUCH] - 2.0) < 1e-9 and d[0, mdp.A_CROSS] == 1.0


def test_policy_improvement_uses_clustered_evidence() -> None:
    rng = np.random.default_rng(3)
    n = 2000
    s = np.zeros(2 * n, dtype=np.int64)
    a = np.r_[np.full(n, mdp.A_TOUCH), np.full(n, mdp.A_WAIT)]
    y = np.r_[0.10 + rng.normal(0, 0.3, n), 0.05 + rng.normal(0, 0.3, n)]
    independent = mdp.Returns(s=s, a=a, y=y, c=np.arange(2 * n))
    assert mdp.improve(independent, min_n=100, t_min=3.0).policy[0] == mdp.A_WAIT
    # the same gain from only 10 clusters of identical paths is not evidence
    paths = np.repeat(np.arange(10), n // 10)
    yc = np.r_[0.10 + rng.normal(0, 0.3, 10)[paths], 0.05 + rng.normal(0, 0.3, 10)[paths]]
    clustered = mdp.Returns(s=s, a=a, y=yc, c=np.r_[paths, paths])
    assert mdp.improve(clustered, min_n=100, t_min=3.0).policy[0] == mdp.DEFAULT
