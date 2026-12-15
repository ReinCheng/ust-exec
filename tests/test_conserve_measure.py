"""Paired costs and rates on constructed contract-days."""

import io
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import conserve_measure as measure


def test_paired_day_intervals_and_contract_tails(capsys: pytest.CaptureFixture[str]) -> None:
    # B0 and B2v cost 1 tick everywhere. Only ZF differs. T5v costs -1 there
    # on day a and 2 (3 with fixes) on day b. Only the latter day hits stops.
    data = pd.MultiIndex.from_product(
        [["a", "b"], measure.ROOTS, [False, True], ["B0", "B2v", "T5v"], range(208), [False, True]],
        names=["day", "root", "enabled", "rule", "t_arr", "buy"],
    ).to_frame(index=False)
    data["world"] = "RK"
    data["size_k"] = 50
    data["cost_ticks"] = 1
    changed = (data.root == "ZF") & (data.rule == "T5v")
    data["stop"] = changed & (data.day == "b")
    data.loc[changed & (data.day == "a"), "cost_ticks"] = -1
    data.loc[data.stop, "cost_ticks"] = 2 + data.loc[data.stop, "enabled"].astype(int)
    measure.summarize(data, ["a", "b"])
    report = pd.read_csv(io.StringIO(capsys.readouterr().out))
    t5 = report[report.comparison == "T5v-B2v"].set_index(["root", "metric"])
    gap = t5.loc[("ZF", "delta_ticks")]
    assert gap.pairs == 832
    assert (gap.off_mean, gap.off_lo95, gap.off_hi95) == (-0.5, -2, 1)
    assert (gap.on_days_neg, gap.on_days_zero, gap.on_days_pos) == (1, 0, 1)
    assert (gap.on_minus_off_mean, gap.on_minus_off_days_zero) == (0.5, 1)
    assert t5.loc[("ZF", "T5v_tail_pct"), "off_mean"] == 50
    assert t5.loc[("ZF", "worse_by_2_pct"), "off_mean"] == 0
    assert t5.loc[("ZF", "worse_by_2_pct"), "on_mean"] == 50
    assert t5.loc[("all", "T5v_stop_pct"), "on_mean"] == 12.5
    assert t5.loc[("ZN", "delta_ticks"), "off_days_zero"] == 2

    # A single unpaired row must invalidate the cell.
    with pytest.raises(ValueError, match="incomplete paired cell"):
        measure.summarize(data.iloc[1:], ["a", "b"])
