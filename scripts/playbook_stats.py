"""Reading the cells of scripts/playbook.py: rules by market state, a rule chosen from the state
known at arrival, and the room left above the best fixed rule. Development days only.

Every label of an order uses the book up to its arrival only:
- pace: the sum of absolute one-second mid changes over the five minutes before arrival; calm /
  active / fast = below the 60th / to the 90th / above the 90th percentile of that contract's
  orders ON EARLIER DAYS (the first day uses its own);
- trend: the mid moved two ticks or more against the order in those five minutes (a buyer after a
  rise), two or more in its favour, or neither;
- share: the order's side holds less than a third / a third to two thirds / more of the touch;
- spread: one tick or wider; window: within 10 s before to 60 s after 08:30, 10:00, 13:00, 14:00
  New York; hour; contract.

  states    <cell.parquet> <allowed_s> <rule,rule,...> [base=B1]
            paired difference of each rule to the base inside every state, with day-bootstrap
            intervals
  route     <cell.parquet> <allowed_s> <rule,rule,...>
            walk forward: from the sixth day on, each day uses the rule that was cheapest on the
            earlier days, overall and separately inside each state of one label; scored on those
            days against B1, with the hindsight choices beside it (best fixed rule, best rule per
            order)
  after     <cell.parquet> <allowed_s> <rule,rule,...> <base> [horizon_s=300]
            NOT causal: orders grouped by what the mid did over the next 10, 60 or 300 s (in
            favour, unchanged, against, by size); cost of each rule in each group and its
            difference to the base: what each rule pays when the market goes against the order
  informed  <cell.parquet> [rules=B0,B1,TL,TL3,mkt,F300]
            NOT causal, a what-if: the same orders re-weighted so that the side agrees with the
            mid's move over the next 10, 60 or 300 s with probability q (0.5 = the replay as run,
            an order with no information). Cost of every rule and time allowed under each q, and
            the cheapest: how much time an order with information should be given
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from execution_features_dev import features
from playbook import KEY, _is_stop, boot, wide
from regime_table import labels

from ustexec.lifetime import dev_days
from ustexec.mbo import REPO
from ustexec.rules import TICK

WARMUP = 5  # days before the first walk-forward choice
MIN_N = 400  # orders a state needs on the earlier days before it gets its own choice
PARTS = ("pace", "trend", "share", "spread", "contract", "hour4", "pace_root", "share_root")


def state(index: pd.MultiIndex) -> pd.DataFrame:
    """The causal labels of every order of ``index`` (root, day, t_arr, is_buy), same order."""
    k = index.to_frame(index=False)
    if not set(k["day"]) <= set(dev_days()):
        raise ValueError("development days only")
    lab = labels(k)[["root", "day", "t_arr", "pace5", "back5", "hour", "window"]]
    k = k.merge(lab, on=["root", "day", "t_arr"], how="left")
    parts = []
    for (day, root), g in k.groupby(["day", "root"], sort=False):
        with np.load(REPO / f"runs/analysis/tob/{day}.npz") as f:
            q = {
                n: f[f"{root}_v_0_{n}"] for n in ("ts", "bb", "ba", "qb", "qa", "tt", "tsz", "tsd")
            }
            x = features(q, g["t_arr"].to_numpy(), g["is_buy"].to_numpy(), TICK[str(root)])
        x.index = g.index
        parts.append(x[["share", "spread_ticks", "rv60_ticks"]])
    k = k.join(pd.concat(parts))
    side = np.where(k["is_buy"], 1.0, -1.0)
    k["against5"] = side * k["back5"]
    days = sorted(k["day"].unique())
    k["pace"] = ""
    for root, g in k.groupby("root"):
        for i, day in enumerate(days):
            past = g[g["day"] < day] if i else g[g["day"] == day]
            lo, hi = past["pace5"].quantile([0.6, 0.9])
            m = g.index[g["day"] == day]
            v = k.loc[m, "pace5"]
            k.loc[m, "pace"] = np.where(v <= lo, "calm", np.where(v <= hi, "active", "fast"))
    k["trend"] = np.where(
        k["against5"] >= 2,
        "after a move against",
        np.where(k["against5"] <= -2, "after a move in favour", "no move"),
    )
    k["share3"] = np.where(
        k["share"] < 1 / 3, "thin", np.where(k["share"] <= 2 / 3, "balanced", "heavy")
    )
    k["spread"] = np.where(k["spread_ticks"] > 1.5, "wide", "one tick")
    k["hour4"] = pd.cut(
        k["hour"], [7, 8, 10, 12, 15], labels=["08", "09-10", "11-12", "13-14"]
    ).astype(str)
    k["release"] = np.where(k["window"], "a release may be due", "no release due")
    k["pace_root"] = k["pace"] + " " + k["root"]
    k["share_root"] = k["share3"] + " " + k["root"]
    k["contract"] = k["root"]
    k = k.drop(columns=["share", *KEY]).rename(columns={"share3": "share"})
    k.index = index
    return k


def _cols(w: pd.DataFrame, allowed_s: int, names: list[str]) -> list[str]:
    cols = [f"{n}@{allowed_s}" if "@" not in n else n for n in names]
    missing = [c for c in cols if c not in w]
    if missing:
        raise ValueError(f"not in the cell: {missing}")
    return cols


def states(path: Path, allowed_s: int, names: list[str], base: str = "B1") -> None:
    w = wide(path)
    st = state(w.index)
    cols = _cols(w, allowed_s, names)
    b = _cols(w, allowed_s, [base])[0]
    print(f"{path.name}, {allowed_s} s allowed, {len(w):,} orders; differences to {base} in ticks")
    head = f"{'state':28s} {'share':>6s} {base + ' cost':>9s}"
    print(head + "".join(f" {c.split('@')[0]:>27s}" for c in cols))
    for label in ("pace", "trend", "share", "spread", "release", "hour4", "contract"):
        for name, m in st.groupby(label, sort=True).groups.items():
            sub = w.loc[m]
            line = f"{label + ': ' + str(name):28s} {100 * len(sub) / len(w):5.1f}% {sub[b].mean():9.4f}"
            for c in cols:
                d = sub[c] - sub[b]
                lo, hi = boot(d)
                line += f" {d.mean():+8.4f} [{lo:+.4f},{hi:+.4f}]"
            print(line)
        print()


def route(path: Path, allowed_s: int, names: list[str]) -> None:
    w = wide(path)
    st = state(w.index)
    cols = _cols(w, allowed_s, names)
    b1 = _cols(w, allowed_s, ["B1"])[0]
    if b1 not in cols:
        cols = [b1, *cols]
    c = w[cols].to_numpy()
    day = w.index.get_level_values("day").to_numpy()
    days = sorted(set(day))
    fwd = np.isin(day, days[WARMUP:])
    chosen: dict[str, np.ndarray] = {}
    for part in ("none", *PARTS):
        lab = np.zeros(len(w), dtype=object) if part == "none" else st[part].to_numpy()
        pick = np.full(len(w), -1)
        for d in days[WARMUP:]:
            past, now = day < d, day == d
            overall = int(c[past].mean(axis=0).argmin())
            for v in np.unique(lab[now]):
                tr = past & (lab == v)
                pick[now & (lab == v)] = (
                    int(c[tr].mean(axis=0).argmin()) if tr.sum() >= MIN_N else overall
                )
        chosen[part] = pick
    idx = np.arange(len(w))
    base = pd.Series(c[:, cols.index(b1)], index=w.index)[fwd]
    print(
        f"{path.name}, {allowed_s} s allowed; scored on the last {len(days) - WARMUP} days "
        f"({int(fwd.sum()):,} orders); B1 costs {base.mean():.4f}"
    )
    print(f"{'choice':34s} {'cost':>7s} {'minus B1 [95% by day]':>29s} {'days':>6s}  rules used")

    def show(name: str, cost: np.ndarray, used: str = "") -> None:
        s = pd.Series(cost, index=w.index)[fwd]
        d = s - base
        lo, hi = boot(d)
        by = d.groupby(level="day").mean()
        print(
            f"{name:34s} {s.mean():7.4f} {d.mean():+8.4f} [{lo:+.4f}, {hi:+.4f}] "
            f"{int((by < 0).sum()):2d}/{len(by):2d}  {used}"
        )

    for j, col in enumerate(cols):
        show(f"always {col.split('@')[0]}", c[:, j])
    for part, pick in chosen.items():
        ok = np.where(pick >= 0, pick, 0)
        share = pd.Series(pick[fwd]).value_counts(normalize=True)
        used = ", ".join(f"{cols[int(j)].split('@')[0]} {100 * v:.0f}%" for j, v in share.items())
        show("walk forward" + ("" if part == "none" else f" by {part}"), c[idx, ok], used)
    best = int(c[fwd].mean(axis=0).argmin())
    show(f"hindsight: best fixed ({cols[best].split('@')[0]})", c[:, best])
    show("hindsight: best rule per order", c.min(axis=1))


QS = (0.5, 0.55, 0.6, 0.65, 0.7, 0.8)


def informed(path: Path, rules: tuple[str, ...] = ("B0", "B1", "TL", "TL3", "mkt", "F300")) -> None:
    w = wide(path)
    k = w.index.to_frame(index=False)
    lab = labels(k)
    k = k.merge(lab, on=["root", "day", "t_arr"], how="left")
    side = np.where(k["is_buy"], 1.0, -1.0)
    cols = [c for c in w.columns if c.split("@")[0] in rules]
    cols = sorted(cols, key=lambda c: (int(c.split("@")[1]), c))
    cost = w[cols].to_numpy()
    print(f"{path.name}: {len(w):,} orders; cost in ticks per order under each q")
    for h in (10, 60, 300):
        adv = side * k[f"fwd{h}"].to_numpy()  # > 0: the mid then moved against the order
        print(
            f"\nthe side agrees with the mid's move over the next {h} s with probability q "
            f"(as run: against {np.mean(adv > 0):.1%}, with {np.mean(adv < 0):.1%}, flat "
            f"{np.mean(adv == 0):.1%})"
        )
        print(f"{'q':>5s} {'drift':>7s}  " + " ".join(f"{c:>9s}" for c in cols) + "   cheapest")
        for q in QS:
            wt = np.where(adv > 0, q, np.where(adv < 0, 1 - q, 0.5))
            m = (cost * wt[:, None]).sum(axis=0) / wt.sum()
            best = int(m.argmin())
            print(
                f"{q:5.2f} {np.average(adv, weights=wt):+7.3f}  "
                + " ".join(f"{x:9.4f}" for x in m)
                + f"   {cols[best]}"
            )


AFTER = (  # (label, lowest move, highest move) in ticks against the order, both included
    ("2 ticks or more in favour", -np.inf, -2.0),
    ("up to 1.5 in favour", -1.5, -0.5),
    ("unchanged", 0.0, 0.0),
    ("up to 1.5 against", 0.5, 1.5),
    ("2 to 3.5 against", 2.0, 3.5),
    ("4 or more against", 4.0, np.inf),
)


def after(path: Path, allowed_s: int, rules: list[str], base: str, horizon: int = 300) -> None:
    """NOT causal: orders grouped by what the mid did over the ``horizon`` seconds after arrival
    (signed by the order's side). Cost of every rule in each group and its difference to
    ``base``: what each rule pays when the market goes against the order."""
    if any(_is_stop(r) for r in rules) and not base.endswith("Sinf"):
        raise ValueError("stop variants are shown against the same rule with no stop only")
    w = wide(path)
    cols = [f"{r}@{allowed_s}" for r in rules]
    b = f"{base}@{allowed_s}"
    k = w.index.to_frame(index=False)
    k = k.merge(labels(k), on=["root", "day", "t_arr"], how="left")
    adv = np.where(k["is_buy"], 1.0, -1.0) * k[f"fwd{horizon}"].to_numpy()
    print(
        f"{path.name}, {allowed_s} s allowed, {len(w):,} orders, by the mid's move over the "
        f"{horizon} s after arrival (ticks, signed by the order's side; not known at arrival)"
    )
    print(f"{'the market then moved':28s} {'share':>6s}  " + " ".join(f"{r:>8s}" for r in rules))
    masks = []
    for name, lo, hi in AFTER:
        m = (adv >= lo) & (adv <= hi)
        masks.append((name, m))
        if m.sum() == 0:
            continue
        print(
            f"{name:28s} {100 * m.mean():5.1f}%  "
            + " ".join(f"{float(w.loc[m, c].mean()):8.4f}" for c in cols)
        )
    print(f"{'all':28s} {100.0:5.1f}%  " + " ".join(f"{float(w[c].mean()):8.4f}" for c in cols))
    print(f"\ndifference to {base} inside each group [95% by day]:")
    for name, m in masks:
        if m.sum() < 50:
            continue
        line = f"{name:28s}"
        for c in cols:
            if c == b:
                continue
            d = (w[c] - w[b])[m]
            lo_, hi_ = boot(d)
            line += f"  {c.split('@')[0]} {d.mean():+.4f} [{lo_:+.4f},{hi_:+.4f}]"
        print(line)


def main(argv: list[str]) -> int:
    if len(argv) >= 5 and argv[0] == "after":
        after(
            Path(argv[1]),
            int(argv[2]),
            argv[3].split(","),
            argv[4],
            int(argv[5]) if len(argv) > 5 else 300,
        )
        return 0
    if len(argv) >= 4 and argv[0] == "states":
        states(Path(argv[1]), int(argv[2]), argv[3].split(","), argv[4] if len(argv) > 4 else "B1")
        return 0
    if len(argv) == 4 and argv[0] == "route":
        route(Path(argv[1]), int(argv[2]), argv[3].split(","))
        return 0
    if len(argv) == 2 and argv[0] == "informed":
        informed(Path(argv[1]))
        return 0
    if len(argv) == 3 and argv[0] == "informed":
        informed(Path(argv[1]), tuple(argv[2].split(",")))
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
