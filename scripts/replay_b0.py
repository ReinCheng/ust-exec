"""Replay B0 and variants on MBO days. Output: one row per virtual order (runs/, not committed)."""

from __future__ import annotations

import argparse
import os
import random
import time
import tomllib
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from ustexec.features import FEATURES
from ustexec.mbo import REPO, load_day
from ustexec.sim import Policy, mid_series, next_mid_dir, run

NY = ZoneInfo("America/New_York")
TICK = {
    "ZT": 3_906_250,
    "ZF": 7_812_500,
    "ZN": 15_625_000,
    "TN": 15_625_000,
    "ZB": 31_250_000,
    "UB": 31_250_000,
}
# Front-contract futures DV01, USD per contract per bp (CTD / conversion factor, median 2026-10-29..12-11,
# from ust-alpha's basis pipeline). Used to turn DV01 targets into contracts.
DV01_USD = {"ZT": 36.2, "ZF": 41.0, "ZN": 61.6, "TN": 82.7, "ZB": 127.7, "UB": 162.2}
TICK_USD = {"ZT": 7.8125, "ZF": 7.8125, "ZN": 15.625, "TN": 15.625, "ZB": 31.25, "UB": 31.25}
SIZES = {
    "ZT": [5, 50, 250],
    "ZF": [10, 100, 500],
    "ZN": [10, 100, 500],
    "TN": [10, 100, 500],
    "ZB": [10, 50, 200],
    "UB": [10, 50, 200],
}

# B0's parameters are the desk's and stay private (private/desk_algo.toml, git-ignored).
# USTEXEC_DESK_ALGO points at the file from another checkout (a worktree has no private/ folder).
_B0 = tomllib.loads(
    Path(os.environ.get("USTEXEC_DESK_ALGO") or REPO / "private" / "desk_algo.toml").read_text()
)["b0"]
TH, STOP = float(_B0["imbalance_threshold"]), float(_B0["stop_ticks"])

POLICIES = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("B0_exclown", theta=TH, stop_ticks=STOP, include_own=False),
    Policy("th-0.10", theta=TH - 0.10, stop_ticks=STOP),
    Policy("th-0.05", theta=TH - 0.05, stop_ticks=STOP),
    Policy("th+0.05", theta=TH + 0.05, stop_ticks=STOP),
    Policy("keep_on_miss", theta=TH, stop_ticks=STOP, keep_on_miss=True),
    Policy("size_k1.5", theta=TH, stop_ticks=STOP, size_k=1.5),
    Policy("stop2", theta=TH, stop_ticks=2.0),
    Policy("stop3", theta=TH, stop_ticks=3.0),
    Policy("cross_now", theta=0.0, stop_ticks=STOP),
    Policy("ORACLE_next_move", theta=TH, stop_ticks=STOP, oracle=True),  # look-ahead upper bound
]

# Wave 1 (2026-12-12): every rule-based idea from the AI brainstorm (research/BRAINSTORM_2026-12-12.md).
_HI = min(TH + 0.08, 0.995)
WAVE1 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("cross_now", theta=0.0, stop_ticks=STOP),
    Policy("ORACLE_next_move", theta=TH, stop_ticks=STOP, oracle=True),
    Policy("never_cross", theta=1.01, stop_ticks=STOP),
    Policy("th+0.03", theta=TH + 0.03, stop_ticks=STOP),
    Policy("th+0.05", theta=TH + 0.05, stop_ticks=STOP),
    Policy("th+0.08", theta=_HI, stop_ticks=STOP),
    Policy("last5", theta=TH, stop_ticks=STOP, last_lots=5),
    Policy("last20", theta=TH, stop_ticks=STOP, last_lots=20),
    Policy("lastonly10", theta=1.01, stop_ticks=STOP, last_lots=10),
    Policy("lastonly30", theta=1.01, stop_ticks=STOP, last_lots=30),
    Policy("race2", theta=TH, stop_ticks=STOP, race_k=2.0),
    Policy("race20", theta=TH, stop_ticks=STOP, race_k=20.0),
    Policy("raceonly20", theta=1.01, stop_ticks=STOP, race_k=20.0),
    Policy("raceonly50", theta=1.01, stop_ticks=STOP, race_k=50.0),
    Policy("hold20", theta=TH, stop_ticks=STOP, hold_front=20),
    Policy("hold100", theta=TH, stop_ticks=STOP, hold_front=100),
    Policy("partial_keep", theta=TH, stop_ticks=STOP, partial_keep=True),
    Policy("limit_far", theta=TH, stop_ticks=STOP, limit_far=True),
    Policy("slice10", theta=TH, stop_ticks=STOP, slice_frac=0.10),
    Policy("slice25", theta=TH, stop_ticks=STOP, slice_frac=0.25),
    Policy("fast_rejoin", theta=TH, stop_ticks=STOP, fast_rejoin=True),
    Policy("exclown", theta=TH, stop_ticks=STOP, include_own=False),
    Policy("combo_lf_pk_th5", theta=TH + 0.05, stop_ticks=STOP, limit_far=True, partial_keep=True),
]
# Wave 1b: combinations suggested by wave 1 (small orders: stricter or no imbalance cross; large: slicing).
WAVE1B = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("ORACLE_next_move", theta=TH, stop_ticks=STOP, oracle=True),
    Policy("never_cross", theta=1.01, stop_ticks=STOP),
    Policy("never_fast", theta=1.01, stop_ticks=STOP, fast_rejoin=True),
    Policy("th+0.03_fast", theta=TH + 0.03, stop_ticks=STOP, fast_rejoin=True),
    Policy("slice05", theta=TH, stop_ticks=STOP, slice_frac=0.05),
    Policy("slice10", theta=TH, stop_ticks=STOP, slice_frac=0.10),
    Policy("slice15", theta=TH, stop_ticks=STOP, slice_frac=0.15),
    Policy("slice10_th3", theta=TH + 0.03, stop_ticks=STOP, slice_frac=0.10),
    Policy("slice10_fast", theta=TH, stop_ticks=STOP, slice_frac=0.10, fast_rejoin=True),
    Policy("slice10_never", theta=1.01, stop_ticks=STOP, slice_frac=0.10),
    Policy("slice10_lf", theta=TH, stop_ticks=STOP, slice_frac=0.10, limit_far=True),
    Policy("slice05_th3_fast", theta=TH + 0.03, stop_ticks=STOP, slice_frac=0.05, fast_rejoin=True),
]
# Wave 3: rest one tick behind when our side of the touch is thin (ChatGPT 15, Codex 16, Gemini B).
WAVE3 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("slice10_never", theta=1.01, stop_ticks=STOP, slice_frac=0.10),
    *[
        Policy(f"behind{int(b * 100):02d}", theta=TH, stop_ticks=STOP, behind_imb=b)
        for b in (0.1, 0.2, 0.3)
    ],
    *[
        Policy(f"behind{int(b * 100):02d}_never", theta=1.01, stop_ticks=STOP, behind_imb=b)
        for b in (0.1, 0.2)
    ],
    *[
        Policy(
            f"behind{int(b * 100):02d}_slice10_never",
            theta=1.01,
            stop_ticks=STOP,
            behind_imb=b,
            slice_frac=0.10,
        )
        for b in (0.1, 0.2)
    ],
]
# Wave 4 (after review round 1 and the slice / race / join-timing fixes).
_S10N = {"theta": 1.01, "stop_ticks": STOP, "slice_frac": 0.10}
WAVE4 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", theta=1.01, stop_ticks=STOP),
    Policy("slice10_never", **_S10N),
    Policy("slice05_never", theta=1.01, stop_ticks=STOP, slice_frac=0.05),
    Policy("adapt_never", theta=1.01, stop_ticks=STOP, adaptive_display=True),
    Policy("adapt_th3", theta=TH + 0.03, stop_ticks=STOP, adaptive_display=True),
    Policy("early1_th5", theta=TH, stop_ticks=STOP, early_s=1.0, early_theta=TH + 0.05),
    Policy("early1_never", theta=TH, stop_ticks=STOP, early_s=1.0, early_theta=1.01),
    Policy("early5_never", theta=TH, stop_ticks=STOP, early_s=5.0, early_theta=1.01),
    Policy("confirm2", theta=TH, stop_ticks=STOP, confirm_ms=2.0),
    Policy("confirm5", theta=TH, stop_ticks=STOP, confirm_ms=5.0),
    Policy("slice10_never_sw60", **_S10N, switch_s=60.0, switch_theta=TH),
    Policy("slice10_never_sw120", **_S10N, switch_s=120.0, switch_theta=TH),
    Policy("slice10_never_sw300", **_S10N, switch_s=300.0, switch_theta=TH),
    Policy(
        "adapt_never_sw120",
        theta=1.01,
        stop_ticks=STOP,
        adaptive_display=True,
        switch_s=120.0,
        switch_theta=TH,
    ),
    # stress twins (pessimistic fills), each paired with B0 under the same stress
    Policy("STRESS_h50_B0", theta=TH, stop_ticks=STOP, fill_haircut=0.5),
    Policy("STRESS_h50_slice10_never", **_S10N, fill_haircut=0.5),
    Policy("STRESS_ttf_B0", theta=TH, stop_ticks=STOP, tt_needs_front=True),
    Policy("STRESS_ttf_slice10_never", **_S10N, tt_needs_front=True),
]
# Wave 5 (review round 1, Grok and Codex): fixed-lot display, pulling, clocks, and pessimistic stresses.
_N = {"theta": 1.01, "stop_ticks": STOP}
WAVE5 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", **_N),
    Policy("slice10_never", **_N, slice_frac=0.10),
    Policy("lots1_never", **_N, slice_lots=1),
    Policy("lots2_never", **_N, slice_lots=2),
    Policy("lots5_never", **_N, slice_lots=5),
    Policy("never_pull2", **_N, pull_k=2.0),
    Policy("lots2_never_pull2", **_N, slice_lots=2, pull_k=2.0),
    Policy("never_dead15", **_N, dead_s=15.0),
    Policy("slice10_never_dead30", **_N, slice_frac=0.10, dead_s=30.0),
    Policy(
        "slice10_never_swtake120",
        **_N,
        slice_frac=0.10,
        switch_s=120.0,
        switch_theta=TH,
        switch_take=True,
    ),
    Policy("slice10_never_sw120", **_N, slice_frac=0.10, switch_s=120.0, switch_theta=TH),
    # pessimistic twins
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_never_cross", **_N, cancel_advances=False),
    Policy("STRESS_noadv_slice10_never", **_N, slice_frac=0.10, cancel_advances=False),
    Policy("STRESS_noadv_lots2_never", **_N, slice_lots=2, cancel_advances=False),
    Policy("STRESS_absorb_slice10_never", **_N, slice_frac=0.10, absorb=True),
    Policy("STRESS_absorb_lots2_never", **_N, slice_lots=2, absorb=True),
    Policy("STRESS_ttf_B0", theta=TH, stop_ticks=STOP, tt_needs_front=True),
    Policy("STRESS_ttf_slice10_never", **_N, slice_frac=0.10, tt_needs_front=True),
]
# Wave 6 (final simulator): small-order rules on 1k-10k, large-order rules on 10k-50k, with stress twins.
SMALL6 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", **_N),
    Policy("early5_never", theta=TH, stop_ticks=STOP, early_s=5.0, early_theta=1.01),
    Policy("slice10_never", **_N, slice_frac=0.10),
    Policy("lots1_never", **_N, slice_lots=1),
    Policy("lots2_never", **_N, slice_lots=2),
    Policy("never_pull2", **_N, pull_k=2.0),
    Policy("lots2_never_pull2", **_N, slice_lots=2, pull_k=2.0),
    Policy("never_dead15", **_N, dead_s=15.0),
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_never_cross", **_N, cancel_advances=False),
    Policy("STRESS_h50_B0", theta=TH, stop_ticks=STOP, fill_haircut=0.5),
    Policy("STRESS_h50_never_cross", **_N, fill_haircut=0.5),
]
LARGE6 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", **_N),
    Policy("slice10_never", **_N, slice_frac=0.10),
    Policy("slice05_never", **_N, slice_frac=0.05),
    Policy("adapt_never", **_N, adaptive_display=True),
    Policy("slice10_never_sw120", **_N, slice_frac=0.10, switch_s=120.0, switch_theta=TH),
    Policy(
        "slice10_never_swtake120",
        **_N,
        slice_frac=0.10,
        switch_s=120.0,
        switch_theta=TH,
        switch_take=True,
    ),
    Policy("slice10_never_dead30", **_N, slice_frac=0.10, dead_s=30.0),
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_slice10_never", **_N, slice_frac=0.10, cancel_advances=False),
    Policy("STRESS_absorb_slice10_never", **_N, slice_frac=0.10, absorb=True),
    Policy("STRESS_absorb_slice05_never", **_N, slice_frac=0.05, absorb=True),
    Policy("STRESS_h50_B0", theta=TH, stop_ticks=STOP, fill_haircut=0.5),
    Policy("STRESS_h50_slice10_never", **_N, slice_frac=0.10, fill_haircut=0.5),
]
SMALL7 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", **_N),
    *[Policy(f"never_mv{k}", **_N, switch_moves=k, switch_theta=TH) for k in (1, 2, 3)],
    *[Policy(f"never_mv{k}_take", **_N, switch_moves=k, switch_theta=0.0) for k in (1, 2)],
]
SMALL8 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", **_N),
    Policy("behind20_never", **_N, behind_imb=0.2),
    Policy("behind40_never_up30", **_N, behind_imb=0.4, behind_max_s=30.0),
    Policy("behindall_never_up30", **_N, behind_imb=1.0, behind_max_s=30.0),
    Policy("behindall_never_up10", **_N, behind_imb=1.0, behind_max_s=10.0),
    Policy("shortq3_never", **_N, short_q_mult=3.0),
    Policy("shortq10_never", **_N, short_q_mult=10.0),
    Policy("behind20", theta=TH, stop_ticks=STOP, behind_imb=0.2),
]
# Final development round (simulator 5094350, uniform arrivals over each 5-minute window, seed 2).
FINAL_DEV = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("th+0.02", theta=TH + 0.02, stop_ticks=STOP),
    Policy("th+0.03", theta=TH + 0.03, stop_ticks=STOP),
    Policy("th+0.05", theta=TH + 0.05, stop_ticks=STOP),
    Policy("never_cross", **_N),
    Policy("slice10_never", **_N, slice_frac=0.10),
    Policy("slice05_never", **_N, slice_frac=0.05),
    Policy("adapt_never", **_N, adaptive_display=True),
    Policy("adapt_th3", theta=TH + 0.03, stop_ticks=STOP, adaptive_display=True),
    Policy("slice10_th3", theta=TH + 0.03, stop_ticks=STOP, slice_frac=0.10),
    Policy("slice10_never_sw120", **_N, slice_frac=0.10, switch_s=120.0, switch_theta=TH),
    Policy("slice10_never_sw300", **_N, slice_frac=0.10, switch_s=300.0, switch_theta=TH),
    Policy("behind20", theta=TH, stop_ticks=STOP, behind_imb=0.2),
    Policy("shortq3_th3", theta=TH + 0.03, stop_ticks=STOP, short_q_mult=3.0),
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_th+0.03", theta=TH + 0.03, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_slice10_never", **_N, slice_frac=0.10, cancel_advances=False),
    Policy("STRESS_noadv_adapt_never", **_N, adaptive_display=True, cancel_advances=False),
    Policy("STRESS_absorb_slice10_never", **_N, slice_frac=0.10, absorb=True),
    Policy("STRESS_absorb_adapt_never", **_N, adaptive_display=True, absorb=True),
]
FINAL_DEV2 = [  # supplementary small-order rules, same arrivals and seed as FINAL_DEV
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("behind20_never", **_N, behind_imb=0.2),
    Policy("behind40_never_up30", **_N, behind_imb=0.4, behind_max_s=30.0),
    Policy("behind20_th3", theta=TH + 0.03, stop_ticks=STOP, behind_imb=0.2),
    Policy(
        "behind40_th3_up30", theta=TH + 0.03, stop_ticks=STOP, behind_imb=0.4, behind_max_s=30.0
    ),
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy(
        "STRESS_noadv_behind40_never_up30",
        **_N,
        behind_imb=0.4,
        behind_max_s=30.0,
        cancel_advances=False,
    ),
]
# Order placement study: where to rest (touch, 1 or 2 ticks behind), when to step up, how much to show.
# Run at half sizes too, so two-level ladders can be scored as two independent half-size children.
PLACEMENT = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("touch_never", **_N),
    Policy("touch_th3", theta=TH + 0.03, stop_ticks=STOP),
    Policy("b1_never_up10", **_N, behind_imb=1.0, behind_max_s=10.0),
    Policy("b1_never_up30", **_N, behind_imb=1.0, behind_max_s=30.0),
    Policy("b1_never_up120", **_N, behind_imb=1.0, behind_max_s=120.0),
    Policy("b2_never_up30", **_N, behind_imb=1.0, behind_ticks=2, behind_max_s=30.0),
    Policy("b1_th3_up30", theta=TH + 0.03, stop_ticks=STOP, behind_imb=1.0, behind_max_s=30.0),
    Policy("thin20_never", **_N, behind_imb=0.2),
    Policy("thin40_never_up30", **_N, behind_imb=0.4, behind_max_s=30.0),
    Policy("slice10_never", **_N, slice_frac=0.10),
    Policy("adapt_never", **_N, adaptive_display=True),
]
# Placement round 2 (Codex placement review): forming the new touch, short holds, rescue crosses.
PLACEMENT2 = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("touch_never", **_N),
    Policy("wide_never", **_N, improve_wide=True),
    Policy("hold20_never", **_N, away_hold_ms=20.0),
    Policy("hold100_never", **_N, away_hold_ms=100.0),
    Policy("protect100_never", **_N, protect_ms=100.0),
    Policy("rescue2_never", **_N, chase_moves=2, chase_theta=min(TH + 0.05, 0.995)),
    Policy("rescue1_never", **_N, chase_moves=1, chase_theta=min(TH + 0.05, 0.995)),
    Policy(
        "wide_hold20_rescue2",
        **_N,
        improve_wide=True,
        away_hold_ms=20.0,
        chase_moves=2,
        chase_theta=min(TH + 0.05, 0.995),
    ),
    Policy("touch_th5", theta=TH + 0.05, stop_ticks=STOP),
    Policy("wide_th5", theta=TH + 0.05, stop_ticks=STOP, improve_wide=True),
]
# Final check (development days): the candidate against B0 with stress twins; latency runs separately.
FINAL_CHECK = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("touch_never", **_N),
    Policy("wide_never", **_N, improve_wide=True),
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_wide_never", **_N, improve_wide=True, cancel_advances=False),
    Policy("STRESS_noxadd_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.0),
    Policy("STRESS_noxadd_wide_never", **_N, improve_wide=True, crossadd_credit=0.0),
    Policy("STRESS_h50_B0", theta=TH, stop_ticks=STOP, fill_haircut=0.5),
    Policy("STRESS_h50_wide_never", **_N, improve_wide=True, fill_haircut=0.5),
]
RACE2 = [  # wide_never plus a model-filtered cross (B0 trigger AND P(far clears within 10 ms) >= q)
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("wide_never", **_N, improve_wide=True),
    *[
        Policy(
            f"wide_and{int(q * 100)}",
            theta=TH,
            stop_ticks=STOP,
            improve_wide=True,
            race_q=q,
            race_mode="and",
        )
        for q in (0.2, 0.35, 0.5, 0.65)
    ],
]
_W = {**_N, "improve_wide": True}
LARGE_HYB = [  # large orders: wide_never, then hand over to B0 after a while; each with a no-crossing-add twin
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("wide_never", **_W),
    Policy("wide_sw60", **_W, switch_s=60.0, switch_theta=TH),
    Policy("wide_sw120", **_W, switch_s=120.0, switch_theta=TH),
    Policy("wide_th5", theta=TH + 0.05, stop_ticks=STOP, improve_wide=True),
    Policy("STRESS_noxadd_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.0),
    Policy("STRESS_noxadd_wide_never", **_W, crossadd_credit=0.0),
    Policy("STRESS_noxadd_wide_sw60", **_W, switch_s=60.0, switch_theta=TH, crossadd_credit=0.0),
    Policy("STRESS_noxadd_wide_sw120", **_W, switch_s=120.0, switch_theta=TH, crossadd_credit=0.0),
    Policy(
        "STRESS_noxadd_wide_th5",
        theta=TH + 0.05,
        stop_ticks=STOP,
        improve_wide=True,
        crossadd_credit=0.0,
    ),
]
LARGE_XA50 = [  # half crossing-add credit for everyone (B0 included)
    Policy("XA50_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.5),
    Policy("XA50_wide_never", **_W, crossadd_credit=0.5),
    Policy(
        "XA50_wide_th5", theta=TH + 0.05, stop_ticks=STOP, improve_wide=True, crossadd_credit=0.5
    ),
    Policy(
        "XA50_wide_th3", theta=TH + 0.03, stop_ticks=STOP, improve_wide=True, crossadd_credit=0.5
    ),
    Policy("XA50_touch_th5", theta=TH + 0.05, stop_ticks=STOP, crossadd_credit=0.5),
]
# Pre-registered test read (research/PREREG_FINAL_2026-12-12.md): B0, B1 = wide_never, and stress twins.
TEST_MAIN = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("wide_never", **_W),
    Policy("touch_never", **_N),
    Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
    Policy("STRESS_noadv_wide_never", **_W, cancel_advances=False),
    Policy("STRESS_noxadd_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.0),
    Policy("STRESS_noxadd_wide_never", **_W, crossadd_credit=0.0),
    Policy("STRESS_h50_B0", theta=TH, stop_ticks=STOP, fill_haircut=0.5),
    Policy("STRESS_h50_wide_never", **_W, fill_haircut=0.5),
    Policy("XA50_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.5),
    Policy("XA50_wide_never", **_W, crossadd_credit=0.5),
]


# Back-off study (owner, 2026-12-12): step one tick behind when our side of the touch thins.
def _bk(phi: float, **kw: object) -> dict[str, object]:
    return {**_W, "backoff_imb": phi, "backoff_up": phi + 0.2, **kw}


BACKOFF = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("wide_never", **_W),
    Policy("bk10", **_bk(0.1)),  # B1 + back-off; the B1 inside rule stays active
    Policy("bk20", **_bk(0.2)),
    Policy("bk30", **_bk(0.3)),
    Policy("bk10_stay", **_bk(0.1, backoff_stay=True)),  # hold the lower price for up to 1 s
    Policy("bk20_stay", **_bk(0.2, backoff_stay=True)),
    Policy("bk30_stay", **_bk(0.3, backoff_stay=True)),
    Policy("bk20_stay_100ms", **_bk(0.2, backoff_stay=True, backoff_max_ms=100.0)),
    Policy(
        "B0_bk20_stay",
        theta=TH,
        stop_ticks=STOP,
        backoff_imb=0.2,
        backoff_up=0.4,
        backoff_stay=True,
    ),
    Policy("STRESS_noxadd_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.0),
    Policy("STRESS_noxadd_wide_never", **_W, crossadd_credit=0.0),
    Policy("STRESS_noxadd_bk20_stay", **_bk(0.2, backoff_stay=True), crossadd_credit=0.0),
]


def kappa_table(root: str) -> tuple[float, ...]:
    """Calibrated chance that a lone level breaks, by bin of our share I (scripts/depletion_curve.py):
    the share of real one-tick states in which the near level cleared first with its last lots executed."""
    r = pd.read_csv(REPO / "research" / "verify" / "depletion_curve.csv")
    r = r[r["root"] == root]
    g = r.assign(w=r["p_exec"].fillna(0) * r["n"]).groupby("bin")[["w", "n"]].sum()
    return tuple((g["w"] / g["n"]).tolist())


def calib_policies(root: str) -> list[Policy]:
    """B0, B1 and candidates under the calibrated lone-quote rule (prefix K_)."""
    k = kappa_table(root)
    return [
        Policy("B0", theta=TH, stop_ticks=STOP),
        Policy("wide_never", **_W),
        Policy("K_B0", theta=TH, stop_ticks=STOP, lone_kappa=k),
        Policy("K_wide_never", **_W, lone_kappa=k),
        Policy("K_touch_never", **_N, lone_kappa=k),
        Policy("K_th+0.03", theta=TH + 0.03, stop_ticks=STOP, lone_kappa=k),
        Policy("K_th+0.05", theta=TH + 0.05, stop_ticks=STOP, lone_kappa=k),
        Policy("K_wide_th5", theta=TH + 0.05, stop_ticks=STOP, improve_wide=True, lone_kappa=k),
        Policy("K_wide_B0", theta=TH, stop_ticks=STOP, improve_wide=True, lone_kappa=k),
        Policy("K_wide_sw60", **_W, switch_s=60.0, switch_theta=TH, lone_kappa=k),
    ]


# Fill-rule worlds; every candidate is judged against B1 inside the same world. A lone-quote fill is
# either the remainder of an aggressor that traded in the same exchange event ("residual": it was
# sent as marketable, so it is credited in every R world) or a passive add at our price (uncertain).
WORLDS = {
    "RK_": "aggressor residuals certain, passive adds by the calibrated curve (central)",
    "R0_": "aggressor residuals only, no credit for passive adds (lower bound for resting)",
    "": "full lone-quote credit (upper bound for resting)",
    "STRESS_noadv_": "cancels ahead of us do not move us up",
    "K_": "first calibrated rule: every lone-quote fill by the curve (superseded, for comparison)",
    "STRESS_noxadd_": "no lone-quote credit at all, residuals included (extreme)",
}
REQUIRED = ("R0_", "", "STRESS_noadv_")  # worlds in which a candidate must not be worse than B1


def worlds(root: str, name: str, **kw: Any) -> list[Policy]:
    """One rule in every fill-rule world (see WORLDS); the names differ only by the prefix."""
    return [
        Policy(f"RK_{name}", **kw, lone_kappa=kappa_table(root), resid_sure=True),
        Policy(f"R0_{name}", **kw, crossadd_credit=0.0, resid_sure=True),
        Policy(f"K_{name}", **kw, lone_kappa=kappa_table(root)),
        Policy(name, **kw),
        Policy(f"STRESS_noxadd_{name}", **kw, crossadd_credit=0.0),
        Policy(f"STRESS_noadv_{name}", **kw, cancel_advances=False),
    ]


def base_policies(root: str) -> list[Policy]:
    """The two references, B0 and B1 (wide_never), in every world. Run once; candidates pair to it."""
    return worlds(root, "B0", theta=TH, stop_ticks=STOP) + worlds(root, "wide_never", **_W)


def zt_screen(root: str) -> list[Policy]:
    """research/beat_b1/zt_prorata.md: B0, B1 and ZT candidates in the four worlds (run with
    --match split or --match k; the references are in the same file)."""
    return [
        *base_policies(root),
        *worlds(root, "zt_bo10", **_W, backoff_imb=0.1),
        *worlds(root, "zt_bo20h", **_W, backoff_imb=0.2, backoff_stay=True),
        *worlds(root, "zt_rb1s", **_W, behind_move_ms=1000.0, behind_max_s=30.0),
    ]


def zt_screen2(root: str) -> list[Policy]:
    """Round 2 of research/beat_b1/zt_prorata.md: variants of resting behind after a recent move."""
    rb = {**_W, "behind_max_s": 30.0}
    return [
        *base_policies(root),
        *worlds(root, "zt_rba1s", **rb, behind_move_ms=1000.0, behind_move_adverse=True),
        *worlds(root, "zt_rb03", **rb, behind_move_ms=300.0),
        *worlds(root, "zt_rb1s10", **{**rb, "behind_max_s": 10.0}, behind_move_ms=1000.0),
    ]


def zt_final(root: str) -> list[Policy]:
    """research/beat_b1/zt_prorata.md final rule: B1, but at arrival rest one tick behind when the
    mid moved against us less than 1 s ago (step up after 30 s or when the touch moves away)."""
    return [
        *base_policies(root),
        *worlds(
            root,
            "zt_rba1s",
            **_W,
            behind_max_s=30.0,
            behind_move_ms=1000.0,
            behind_move_adverse=True,
        ),
    ]


# Large-order study (research/beat_b1/large_orders.md): B1, and when our order is alone at a price
# better than every other order on its side, re-join the real touch after 200 ms. `follow` adds a
# share trigger (withdrawn: it failed the tail test); the timer variants and B0 with the same step
# are the study's screens.
FOLLOW: dict[str, Any] = {**_W, "follow_ms": 200.0, "follow_alone": True}


def adverse_policies(root: str) -> list[Policy]:
    """ADV_ world (STRESS, look-ahead in the fill model): aggressor residuals certain; a passive
    order at our lone price trades with us only when the next mid change is against us."""
    adv: dict[str, Any] = {"resid_sure": True, "lone_adverse": True}
    return [
        Policy("ADV_B0", theta=TH, stop_ticks=STOP, **adv),
        Policy("ADV_wide_never", **_W, **adv),
        Policy("ADV_follow_t", **FOLLOW, **adv),
        Policy("ADV_follow_50", **{**FOLLOW, "follow_ms": 50.0}, **adv),
        Policy("ADV_follow_1000", **{**FOLLOW, "follow_ms": 1000.0}, **adv),
        Policy(
            "ADV_B0_follow", theta=TH, stop_ticks=STOP, follow_ms=200.0, follow_alone=True, **adv
        ),
    ]


def follow_policies(root: str) -> list[Policy]:
    return [
        *worlds(root, "follow_t", **FOLLOW),
        *worlds(root, "follow", **FOLLOW, follow_share=0.10),
        *worlds(root, "follow_50", **{**FOLLOW, "follow_ms": 50.0}),
        *worlds(root, "follow_1000", **{**FOLLOW, "follow_ms": 1000.0}),
        *worlds(root, "B0_follow", theta=TH, stop_ticks=STOP, follow_ms=200.0, follow_alone=True),
    ]


# Policy sets that depend on the contract: name -> function of the root. Research agents add theirs here.
ROOT_SETS: dict[str, Callable[[str], list[Policy]]] = {
    "calib": calib_policies,
    "base": base_policies,
    "zt_screen": zt_screen,
    "zt_screen2": zt_screen2,
    "zt_final": zt_final,
    "follow": follow_policies,
    "adverse": adverse_policies,
}

SETS = {
    **{k: [] for k in ROOT_SETS},
    "backoff": BACKOFF,
    "test_main": TEST_MAIN,
    "large_xa50": LARGE_XA50,
    "large_hyb": LARGE_HYB,
    "race2": RACE2,
    "final_check": FINAL_CHECK,
    "placement2": PLACEMENT2,
    "placement": PLACEMENT,
    "final_dev": FINAL_DEV,
    "final_dev2": FINAL_DEV2,
    "small8": SMALL8,
    "small7": SMALL7,
    "small6": SMALL6,
    "large6": LARGE6,
    "wave5": WAVE5,
    "b0": POLICIES,
    "wave1": WAVE1,
    "wave1b": WAVE1B,
    "wave2": [],
    "race": [],
    "mdp": [],
    "wave3": WAVE3,
    "wave4": WAVE4,
}

RACE = [
    Policy("B0", theta=TH, stop_ticks=STOP),
    Policy("never_cross", theta=1.01, stop_ticks=STOP),
    Policy("slice10_never", theta=1.01, stop_ticks=STOP, slice_frac=0.10),
    *[
        Policy(f"and{int(q * 100):02d}", theta=TH, stop_ticks=STOP, race_q=q, race_mode="and")
        for q in (0.05, 0.1, 0.2, 0.35)
    ],
    *[
        Policy(f"or{int(q * 100):02d}", theta=TH, stop_ticks=STOP, race_q=q, race_mode="or")
        for q in (0.7, 0.85)
    ],
    *[Policy(f"only{int(q * 100):02d}", theta=TH, stop_ticks=STOP, race_q=q) for q in (0.8, 0.9)],
    *[
        Policy(
            f"and{int(q * 100):02d}_slice10",
            theta=TH,
            stop_ticks=STOP,
            race_q=q,
            race_mode="and",
            slice_frac=0.10,
        )
        for q in (0.1, 0.2)
    ],
]


def race_probs(day: str, root: str, recs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Cross-fitted race probabilities per event (model trained on the other fold of days)."""
    import pickle

    from ustexec.race import event_features

    obj = pickle.loads((REPO / "runs" / "flip" / f"race_{root}.pkl").read_bytes())
    # train_race fits models[f] on days NOT in fold f, so a day in fold f is scored by models[f].
    assert day in obj["folds"], "race model is only for development days"
    m = obj["models"][obj["folds"][day]]
    xb, xa = event_features(recs, TICK[root])
    return m.predict_proba(xb)[:, 1], m.predict_proba(xa)[:, 1]


def wave2_policies(root: str) -> list[Policy]:
    """Wave 2: the fitted flip model (runs/flip/model_<root>.json, development days only)."""
    import json

    m = json.loads((REPO / "runs" / "flip" / f"model_{root}.json").read_text())
    fm = (tuple(m["mean"]), tuple(m["scale"]), tuple(m["coef"]), float(m["intercept"]))
    out = [
        Policy("B0", theta=TH, stop_ticks=STOP),
        Policy("ORACLE_next_move", theta=TH, stop_ticks=STOP, oracle=True),
        Policy("never_cross", theta=1.01, stop_ticks=STOP),
    ]
    for pstar in (0.75, 0.85, 0.9, 0.95):
        out.append(
            Policy(
                f"flip{int(pstar * 100)}", theta=TH, stop_ticks=STOP, flip_model=fm, flip_p=pstar
            )
        )
    for pstar in (0.85, 0.9):
        out.append(
            Policy(
                f"flip{int(pstar * 100)}_slice10",
                theta=TH,
                stop_ticks=STOP,
                flip_model=fm,
                flip_p=pstar,
                slice_frac=0.10,
            )
        )
    return out


# Data-driven optimal policy (ustexec.mdp, research/mdp): state parameters per contract, the tables
# fitted by scripts/mdp_fit.py (runs/mdp/tables, cross-fitted: a day is replayed with the table
# fitted on the other half of the development days).
MDP_OTHER = {"ZN": "ZF", "ZF": "ZN"}  # cross-contract input to the state
MDP_DEPTH = {"ZN": 1000, "ZF": 500}  # far touch lots: about the 40th percentile of the far queue


def mdp_kw(root: str) -> dict[str, int]:
    """State parameters: small = up to about 3.5k DV01, depth threshold, volatility cut."""
    return {
        "mdp_split": round(3.5 * 1000 / DV01_USD[root]),
        "mdp_depth": MDP_DEPTH[root],
        "mdp_vol": 2,
    }


def mdp_policies(root: str, day: str) -> list[Policy]:
    import json

    tdir = REPO / "runs" / "mdp" / "tables"
    folds = json.loads((tdir / "folds.json").read_text())
    assert day in folds, "mdp tables exist for development days only"
    kw = mdp_kw(root)
    out = [
        Policy("B0", theta=TH, stop_ticks=STOP),
        Policy("wide_never", **_W),
        Policy("STRESS_noadv_B0", theta=TH, stop_ticks=STOP, cancel_advances=False),
        Policy("STRESS_noadv_wide_never", **_W, cancel_advances=False),
        Policy("XA50_B0", theta=TH, stop_ticks=STOP, crossadd_credit=0.5),
        Policy("XA50_wide_never", **_W, crossadd_credit=0.5),
    ]
    for var in ("mdp", "mdppi", "mdppic"):
        path = tdir / f"{var}_{root}_fold{folds[day]}.npy"
        tab = tuple(int(x) for x in np.load(path))
        out += [
            Policy(var, **_N, table=tab, **kw),
            Policy(f"STRESS_noadv_{var}", **_N, table=tab, cancel_advances=False, **kw),
            Policy(f"XA50_{var}", **_N, table=tab, crossadd_credit=0.5, **kw),
        ]
    return out


# CME: ZT outrights match with the K algorithm, 40% FIFO / 60% pro rata. The default replay uses the
# split approximation below; --match k uses CME's documented K steps (TOP, FIFO, pro rata with a
# 2-lot minimum, leveling, residual FIFO), checked against real ZT fills (scripts/zt_alloc_check.py).
PRORATA = {"ZT": 0.6}


def arrivals(
    day: str,
    root: str,
    every_min: int,
    seed: int,
    sizes: list[int] | None = None,
    jitter_s: float = 60.0,
) -> list[tuple[int, bool, int]]:
    d = datetime.strptime(day, "%Y%m%d").replace(tzinfo=NY)
    rng = random.Random(f"{seed}-{day}-{root}")
    out = []
    t = d.replace(hour=8)
    end = d.replace(hour=14, minute=56)
    while t < end:
        jitter = timedelta(seconds=rng.uniform(0, jitter_s))  # avoid exact clock marks
        ns = int((t + jitter).timestamp() * 1e9)
        for size in sizes or SIZES[root]:
            out.append((ns, True, size))
            out.append((ns, False, size))
        t += timedelta(minutes=every_min)
    return out


def one_day(
    args: tuple[str, str, int, int, int, list[int] | None, list[str] | None, str, float, bool, str],
) -> pd.DataFrame:
    day, symbol, every, seed, lat_us, sizes, names, policy_set, jitter_s, use_prorata, match = args
    root = symbol.split(".")[0]
    t0 = time.time()
    d = load_day(day, symbol)
    arr = arrivals(day, root, every, seed, sizes, jitter_s)
    pool = {
        "wave2": lambda: wave2_policies(root),
        "race": lambda: RACE,
        "race2": lambda: RACE2,
        "mdp": lambda: mdp_policies(root, day),
        **{k: (lambda f=f: f(root)) for k, f in ROOT_SETS.items()},
    }.get(policy_set, lambda: SETS[policy_set])()
    pols = [p for p in pool if names is None or p.name in names]
    cross = None
    if any(p.table is not None or p.log_states for p in pols) and root in MDP_OTHER:
        cross = mid_series(load_day(day, f"{MDP_OTHER[root]}.v.0").recs)
    nd = next_mid_dir(d.recs)
    rp = race_probs(day, root, d.recs) if policy_set in ("race", "race2") else None
    orders = run(
        d.recs,
        TICK[root],
        arr,
        pols,
        latency_ns=lat_us * 1000,
        next_dir=nd,
        race_prob=rp,
        prorata=PRORATA.get(root, 0.0) if use_prorata else 0.0,
        cross=cross,
        kalgo=match in ("k", "kc") and root in PRORATA,
        k_conserve=match == "kc",
        pr_fix=match == "fix",
    )
    rows = []
    for o in orders:
        if not o.started or o.rem > 0:
            continue
        avg = o.cash / o.total
        sign = 1.0 if o.is_buy else -1.0
        rows.append(
            {
                "day": day,
                "symbol": symbol,
                "t_arr": o.t_arr,
                "is_buy": o.is_buy,
                "size": o.total,
                "policy": o.policy.name,
                "cost_ticks": sign * (avg - o.mid0),
                "cost_vs_micro_ticks": sign * (avg - o.micro0),
                "passive_share": o.passive_qty / o.total,
                "n_ioc": o.n_ioc,
                "n_miss": o.n_miss,
                "n_join": o.n_join,
                "stopped": o.stopped,
                "timed_out": o.timed_out,
                "dur_s": (o.t_done - o.t_arr) / 1e9,
                "n_back": o.n_back,
                "n_follow": o.n_follow,
                **{f"x0_{n}": v for n, v in zip(FEATURES, o.x0, strict=False)},
                **{
                    f"src_{k}": o.src.get(k, 0) / o.total
                    for k in ("same", "through", "crossadd", "resid", "prorata", "aggr", "bookout")
                },
            }
        )
    print(f"{day} {symbol}: {len(rows)} orders in {time.time() - t0:.0f}s", flush=True)
    return pd.DataFrame(rows)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="ZN.v.0")
    ap.add_argument("--days", nargs="+", required=True)
    ap.add_argument("--every", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--latency-us", type=int, default=1000)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out", required=True)
    ap.add_argument("--dv01-k", type=float, nargs="+", help="order sizes in USD thousands of DV01")
    ap.add_argument("--policies", nargs="+", help="only these policy names")
    ap.add_argument("--set", default="b0", choices=sorted(SETS), help="policy set")
    ap.add_argument("--jitter-s", type=float, default=60.0, help="arrival jitter window (s)")
    ap.add_argument("--prorata", action="store_true", help="model ZT's partly pro-rata matching")
    ap.add_argument(
        "--match",
        choices=["split", "fix", "k", "kc"],
        default="split",
        help="ZT matching: split approximation (default, the references), split with the "
        "conservation fix, CME's K steps, or K with conservation for the orders ahead",
    )
    a = ap.parse_args()
    root = a.symbol.split(".")[0]
    sizes = [max(1, round(k * 1000 / DV01_USD[root])) for k in a.dv01_k] if a.dv01_k else None
    jobs = [
        (
            d,
            a.symbol,
            a.every,
            a.seed,
            a.latency_us,
            sizes,
            a.policies,
            a.set,
            a.jitter_s,
            a.prorata,
            a.match,
        )
        for d in a.days
    ]
    with ProcessPoolExecutor(a.workers) as ex:
        df = pd.concat(list(ex.map(one_day, jobs)), ignore_index=True)
    out = REPO / "runs" / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(out)
    print("wrote", out.relative_to(REPO), len(df))


if __name__ == "__main__":
    main()
