"""Build the per-symbol day caches (runs/cache/mbo or USTEXEC_CACHE_DIR) from the read-only day files."""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor

from ustexec.mbo import build_cache, mbo_days

ROOTS = ["ZT", "ZF", "ZN", "ZB", "UB"]


def one(day: str) -> str:
    build_cache(day, [f"{r}.v.0" for r in ROOTS])
    return day


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", nargs="+")
    ap.add_argument("--workers", type=int, default=2)
    a = ap.parse_args()
    with ProcessPoolExecutor(a.workers) as ex:
        for day in ex.map(one, a.days or mbo_days()):
            print(day, flush=True)


if __name__ == "__main__":
    main()
