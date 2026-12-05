import math

import pandas as pd
import pytest

from services.backtest_service import _max_drawdown, run_backtest


@pytest.mark.parametrize(
    "values",
    [
        pytest.param([0.0, 0.0, 0.0], id="all-zero"),
        pytest.param([0.0, -1.0, 2.0], id="zero-peak"),
        pytest.param([math.nan, math.nan], id="all-nan"),
    ],
)
def test_max_drawdown_falls_back_for_nonfinite_result(values):
    drawdown = _max_drawdown(pd.Series(values, dtype=float))

    assert math.isfinite(drawdown)
    assert drawdown == 0.0


def test_max_drawdown_preserves_finite_calculation():
    assert _max_drawdown(pd.Series([1.0, 2.0, 1.0])) == -0.5


def test_backtest_report_excludes_infinite_nav():
    frame = pd.DataFrame(
        {
            "净值日期": pd.date_range("2020-01-01", periods=5, freq="366D"),
            "累计净值": [1.0, 1.2, 1.0, 1.15, math.inf],
        }
    )

    report = run_backtest(frame, "TEST", warmup_days=0)
    clean_report = run_backtest(frame.iloc[:-1], "TEST", warmup_days=0)

    assert report["status"] == "ok"
    for combo in report["combos"]:
        for field in ("total_return", "benchmark_return", "excess_return", "max_drawdown"):
            assert math.isfinite(combo[field]), field
    assert report["combos"] == clean_report["combos"]
