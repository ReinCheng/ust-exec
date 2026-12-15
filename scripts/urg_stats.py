"""urg: tables of the urgency replays (``urg_sim.py``), thresholds chosen out of sample.

For each cell (size, time allowed, arrival sampling, fill world, latency) and each forecast family
(tag and mode, e.g. ``lgb-now``), the threshold c is chosen out of sample in two ways:

- ``lodo``: on the other days of the run (lowest mean cost), applied to the held-out day;
- ``fwd``: on the days before the held-out day, leaving out the day just before it (expanding
  window, one-day purge); a day with fewer than two such days has no choice and is left out of
  the ``fwd`` statistic (its n is shown).

"<tag>*" also chooses the mode (imb / now) the same way. Differences are per order, paired on the
same orders; 95% intervals resample whole days (``playbook.boot``); "days<0" counts the days on
which the rule was cheaper. The base of a conserved (v) rule is B2v. ``chg`` is the share of
orders whose cost differs from the base (a rule that never differs is not a rule).

Usage: urg_stats.py table <parquet> [<parquet> ...]       (writes <first>.table.csv)
       urg_stats.py fixed <parquet> <rule> [<rule> ...]  (fixed rules, every cell, by contract)
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import boot

KEY = ["root", "day", "t_arr", "is_buy"]
CELL = ["size", "allowed_s", "arr", "world", "lat_us", "coalesce"]
U_RE = re.compile(r"^U-(?P<src>[A-Za-z0-9.]+)-(?P<mode>imb|now)-(?P<c>[0-9.]+)(?P<v>v?)$")


def choose(w: pd.DataFrame, cols: list[str], how: str) -> pd.Series:
    """Per order, the cost of the column chosen out of sample (see the module docstring)."""
    g = w[cols].groupby(level="day")
    tot, cnt = g.sum(), g.count().iloc[:, 0]
    days = sorted(tot.index)
    out = pd.Series(np.nan, index=w.index)
    pick: dict[str, str] = {}
    for i, d in enumerate(days):
        if how == "lodo":
            train = [x for x in days if x != d]
        else:
            train = days[: max(0, i - 1)]
            if len(train) < 2:
                continue
        best = (tot.loc[train].sum() / cnt.loc[train].sum()).idxmin()
        pick[d] = str(best)
        sel = w.index.get_level_values("day") == d
        out[sel] = w.loc[sel, best].to_numpy()
    out.attrs["pick"] = pick
    return out


def fmt(x: pd.Series) -> str:
    x = x.dropna()
    if x.empty:
        return "n/a"
    lo, hi = boot(x)
    days = x.groupby(level="day").mean()
    return f"{x.mean():+.4f} [{lo:+.4f}, {hi:+.4f}] {int((days < 0).sum())}/{len(days)}"


def wide(df: pd.DataFrame) -> pd.DataFrame:
    w = df.pivot_table(index=KEY, columns="rule", values="cost_ticks", aggfunc="first")
    n0 = len(w)
    w = w.dropna()
    if len(w) < 0.99 * n0:
        print(f"warning: {n0 - len(w)} of {n0} orders incomplete, dropped", file=sys.stderr)
    return w


def families(rules: list[str]) -> dict[tuple[str, str, str], list[str]]:
    fams: dict[tuple[str, str, str], list[str]] = {}
    for r in rules:
        m = U_RE.match(r)
        if m:
            fams.setdefault((m["src"], m["mode"], m["v"]), []).append(r)
    return fams


def table(paths: list[str]) -> pd.DataFrame:
    df = pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)
    for c, v in (("lat_us", 1000), ("coalesce", False)):
        if c not in df:
            df[c] = v
    rows = []
    for cell, g in df.groupby(CELL, observed=True):
        w = wide(g)
        rec: dict[str, object] = {
            **dict(zip(CELL, cell, strict=True)),
            "n": len(w),
            "days": w.index.get_level_values("day").nunique(),
        }
        for b in ("B0", "B1", "B2", "B2v"):
            if b in w:
                rec[f"cost_{b}"] = round(float(w[b].mean()), 4)
        if "B0" in w:
            rec["B2-B0"] = fmt(w["B2"] - w["B0"])
        by_src: dict[tuple[str, str], list[str]] = {}
        for (src, mode, v), cols in sorted(families(list(w.columns)).items()):
            ref = "B2v" if v else "B2"
            tag = f"{src}-{mode}{v}"
            for c in cols:
                rec[f"{c} mean"] = round(float(w[c].mean()), 4)
                rec[f"{c} chg"] = round(float((w[c] - w[ref]).abs().gt(1e-9).mean()), 4)
            for how in ("lodo", "fwd"):
                u = choose(w, cols, how)
                rec[f"{tag} {how}-{ref}"] = fmt(u - w[ref])
                if "B0" in w:
                    rec[f"{tag} {how}-B0"] = fmt(u - w["B0"])
                if how == "lodo":
                    rec[f"{tag} picks"] = ",".join(sorted(set(u.attrs["pick"].values())))
            by_src.setdefault((src, v), []).extend(cols)
        for (src, v), cols in by_src.items():
            ref = "B2v" if v else "B2"
            for how in ("lodo", "fwd"):
                u = choose(w, cols, how)
                rec[f"{src}*{v} {how}-{ref}"] = fmt(u - w[ref])
                if "B0" in w:
                    rec[f"{src}*{v} {how}-B0"] = fmt(u - w["B0"])
        rows.append(rec)
    return pd.DataFrame(rows)


def fixed(path: str, rules: list[str]) -> None:
    """Fixed rules (no choice) against B2 / B2v and B0, every cell, pooled and by contract, with
    the share of orders that end 2 ticks or more worse than the arrival weighted mid."""
    df = pd.read_parquet(path)
    for c, v in (("lat_us", 1000), ("coalesce", False)):
        if c not in df:
            df[c] = v
    for cell, g in df.groupby(CELL, observed=True):
        w = wide(g)
        print("-" * 90)
        print(dict(zip(CELL, cell, strict=True)), len(w), "orders")
        for r in rules:
            if r not in w:
                continue
            ref = "B2v" if r.endswith("v") and "B2v" in w else "B2"
            line = f"  {r:26s} cost {w[r].mean():.4f}  -{ref} {fmt(w[r] - w[ref])}"
            if "B0" in w:
                line += f"  -B0 {fmt(w[r] - w['B0'])}"
            line += f"  >=2t {(w[r] >= 2).mean():.2%} ({ref} {(w[ref] >= 2).mean():.2%})"
            print(line)
            per = []
            for root, x in (w[r] - w[ref]).groupby(level="root"):
                per.append(f"{root} {x.mean():+.4f}")
            print("      by contract:", ", ".join(per))


def main(argv: list[str]) -> None:
    if argv[0] == "table":
        t = table(argv[1:])
        out = Path(argv[1]).with_suffix(".table.csv")
        t.to_csv(out, index=False)
        keep = [c for c in t.columns if not c.endswith((" mean", " chg"))]
        for _, r in t.iterrows():
            print("-" * 100)
            for c in keep:
                if pd.notna(r[c]):
                    print(f"  {c:30s} {r[c]}")
        print("written", out)
    elif argv[0] == "fixed":
        fixed(argv[1], argv[2:])


if __name__ == "__main__":
    main(sys.argv[1:])
