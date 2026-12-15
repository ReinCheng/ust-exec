"""urg: checks of the urgency replay (``urg_sim.py``) on one development day and contract.

1. B0, B1, B2 replayed through the subclass equal the same rules replayed by ``ustexec.sim``
   itself, order by order (the subclass changes nothing for them).
2. A U rule that can never be urgent (c = 99 ticks) equals B2, order by order.
3. Timing of one job.
Usage: urg_check.py [day] [root] [pred_dir]
"""

from __future__ import annotations

import dataclasses
import os
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import urg_sim as U
from replay_b0 import arrivals

import ustexec.sim as S
from ustexec.lifetime import lots_for
from ustexec.mbo import load_day, load_event_ts
from ustexec.rules import TICK, b2, rule


def costs(orders: list[S.VOrder]) -> dict[tuple[str, int, bool, int], float]:
    return {
        (o.policy.name, o.t_arr, o.is_buy, o.total): (1.0 if o.is_buy else -1.0)
        * (o.cash / o.total - o.micro0)
        for o in orders
        if o.started and o.rem <= 0
    }


def main(argv: list[str]) -> None:
    day = argv[0] if argv else "20261029"
    root = argv[1] if len(argv) > 1 else "ZN"
    if len(argv) > 2:
        os.environ["URG_PRED_DIR"] = argv[2]
    recs = load_day(day, f"{root}.v.0").recs
    tse = load_event_ts(day, f"{root}.v.0")
    lots = lots_for(root, 1.0)
    arrs = arrivals(day, root, 2, 2, [lots], 120.0)
    base = [
        dataclasses.replace(rule("B0", root), name="B0", timer=True, horizon_s=300.0),
        dataclasses.replace(rule("B1", root), name="B1", timer=True, horizon_s=300.0),
        dataclasses.replace(b2(root, lots, 300), name="B2"),
    ]
    kw = {"latency_ns": 1_000_000, "ts_event": tse, "wake_exact": True, "skip_aggr_fills": True}
    t0 = time.time()
    ref = costs(S.run(recs, TICK[root], arrs, base, **kw))  # type: ignore[arg-type]
    t_ref = time.time() - t0
    U.load_ctx(day, root)
    U.SPECS.clear()
    U.LOTS.clear()
    never = dataclasses.replace(b2(root, lots, 300), name="Unever")
    U.SPECS["Unever"] = U.Spec("lgb", "now", 99.0, lots=lots)
    urg_imb = dataclasses.replace(b2(root, lots, 300), name="Uimb")
    U.SPECS["Uimb"] = U.Spec("lgb", "imb", 0.25, lots=lots)
    urg_ora = dataclasses.replace(b2(root, lots, 300), name="Uora")
    U.SPECS["Uora"] = U.Spec("ora", "now", 1.0, lots=lots)
    sim_cls = S.Sim
    S.Sim = U.UrgSim
    t0 = time.time()
    got = costs(S.run(recs, TICK[root], arrs, [*base, never, urg_imb, urg_ora], **kw))  # type: ignore[arg-type]
    t_urg = time.time() - t0
    S.Sim = sim_cls
    for name in ("B0", "B1", "B2"):
        a = np.array([v for k, v in sorted(ref.items()) if k[0] == name])
        b = np.array([v for k, v in sorted(got.items()) if k[0] == name])
        print(name, len(a), "orders, max |diff| =", float(np.abs(a - b).max()), "mean", a.mean())
    b2c = np.array([v for k, v in sorted(got.items()) if k[0] == "B2"])
    for name in ("Unever", "Uimb", "Uora"):
        u = np.array([v for k, v in sorted(got.items()) if k[0] == name])
        print(
            name,
            "mean",
            u.mean(),
            "minus B2",
            (u - b2c).mean(),
            "orders changed",
            int((np.abs(u - b2c) > 1e-12).sum()),
        )
    print(f"time: plain {t_ref:.0f} s, subclass with 3 more rules {t_urg:.0f} s")


if __name__ == "__main__":
    main(sys.argv[1:])
