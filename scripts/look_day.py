"""The look day (2026-12-14): the strategy's cells on the newest session, set against the
development days. Not a test: one session, shown at the owner's request and kept out of the
registered reads (Amendment 1 of both registrations).

For each cell and rule the day's mean difference to B0 (ticks a lot, positive = dearer than B0)
is placed among the 17 development days' own daily differences of the same cell: a day inside
that range says the new session behaves like the development days; one day cannot confirm
anything.

  run      replay every look cell (runs/look/<arrivals>/...): final family, RK at 1k-50k, R0 and
           full at 50k, ZT at 1k/10k/50k, clock and mid-change arrivals; and the registered
           small-order replay (time_left) on the day, both arrivals
  report   the table (also written to runs/look/report.txt)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from playbook import LOOK_DAYS, wide

from ustexec.mbo import REPO

LOOK = REPO / "runs" / "look"
DEV = {"time": REPO / "runs" / "playbook2", "move": REPO / "runs" / "playbook_tick" / "move"}
CELLS = [(s, "RK", "") for s in (1, 5, 10, 25, 50)] + [(50, "R0", ""), (50, "full", "")]
CELLS += [(s, "RK", "ZT") for s in (1, 10, 50)]
ROWS = [("B1", 1800), ("B2", 30), ("B2", 300), ("B2", 1800), ("B2v", 300), ("B2v", 1800)]


def run() -> None:
    py = ["uv", "run", "--locked", "python"]
    for arr in DEV:
        for size, world, roots in CELLS:
            cmd = [*py, "scripts/playbook.py", "look", str(LOOK / arr), str(size), world, arr]
            cmd += [roots] if roots else []
            print(" ".join(cmd[4:]), flush=True)
            subprocess.run(cmd, check=True, cwd=REPO)
    days = LOOK / "days.txt"
    days.write_text("\n".join(LOOK_DAYS) + "\n")
    for arr in DEV:
        out = LOOK / f"time_left_{arr}.parquet"
        cmd = [*py, "scripts/time_left.py", "prereg-run", str(out), str(days), arr]
        print(" ".join(cmd[4:]), flush=True)
        subprocess.run(cmd, check=True, cwd=REPO)


def _daily(w: pd.DataFrame, col: str, base: str) -> pd.Series:
    return (w[col] - w[base]).groupby(level="day").mean()


def report() -> None:
    lines = [
        "Look day 2026-12-14 against the 17 development days (ticks a lot; minus B0 on the same",
        "orders, negative = cheaper than B0). 'dev range' = the lowest and highest development",
        "day; 'rank' = how many development days had a lower (more favourable) difference.",
        "",
    ]
    for arr, dev_folder in DEV.items():
        for size, world, roots in CELLS:
            name = f"final_{world}_{size:g}k" + (f"_{roots}" if roots else "")
            look_p, dev_p = LOOK / arr / f"{name}.parquet", dev_folder / f"{name}.parquet"
            if not (look_p.is_file() and dev_p.is_file()):
                continue
            wl, wd = wide(look_p), wide(dev_p)
            lines.append(
                f"== {name}, arrivals {arr}: {len(wl):,} orders on the look day "
                f"(B0 {wl['B0@1800'].mean():.4f} against {wd['B0@1800'].mean():.4f} on development days, 30 min)"
            )
            for rule, allowed in ROWS:
                col, base = f"{rule}@{allowed}", f"B0@{allowed}"
                if col not in wl or col not in wd:
                    continue
                look = float((wl[col] - wl[base]).mean())
                dev = _daily(wd, col, base)
                cut = 100 * (1 - wl[col].mean() / wl[base].mean())
                dev_cut = 100 * (1 - wd[col].mean() / wd[base].mean())
                lines.append(
                    f"  {col:>9s}  look {look:+.4f} ({cut:+.0f}%)   dev mean {dev.mean():+.4f} ({dev_cut:+.0f}%)"
                    f"  dev range [{dev.min():+.4f}, {dev.max():+.4f}]  rank {int((dev < look).sum())}/{len(dev)}"
                )
            lines.append("")
    text = "\n".join(lines)
    print(text)
    (LOOK / "report.txt").write_text(text + "\n")


def main(argv: list[str]) -> int:
    if argv and argv[0] == "run":
        run()
        return 0
    if argv and argv[0] == "report":
        report()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
