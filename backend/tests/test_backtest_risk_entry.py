"""回测区间入口、重复前高与年度胜负判定的回归测试。"""

import math

import pandas as pd
import pytest

from services.backtest_service import (
    INITIAL_CASH,
    _conclusion,
    _yearly_table,
    run_backtest,
)
from services.research_service import _drawdown_details


def _frame(cumulative):
    return pd.DataFrame(
        {
            "净值日期": pd.bdate_range(end="2025-06-30", periods=len(cumulative)),
            "单位净值": cumulative,
            "累计净值": cumulative,
            "日增长率": [0.0] * len(cumulative),
        }
    )


def test_backtest_risk_includes_first_day_subscription_fee():
    # 评估首日净值从 2 跌至 1，触发买入，此后恒定，持有期内不赎回。
    warmup = 8 * 250
    frame = _frame([2.0] * warmup + [1.0] * 20)
    report = run_backtest(frame, "TEST01", warmup_days=warmup)
    assert report["status"] == "ok"
    combo = report["combos"][0]
    assert combo["max_drawdown"] == pytest.approx(-0.0015)
    assert combo["yearly"][0]["strategy_max_drawdown"] == pytest.approx(-0.0015)
    # 20 个收益中仅首笔为 -0.0015，样本标准差为 0.0015 / sqrt(20)。
    expected = 0.0015 * math.sqrt(252 / 20)
    assert combo["volatility"] == pytest.approx(expected, abs=1e-6)
    assert combo["yearly"][0]["strategy_volatility"] == pytest.approx(expected, abs=1e-6)


def test_yearly_volatility_includes_drop_from_previous_year_end():
    dates = pd.bdate_range("2023-12-29", periods=22)
    equity = pd.Series([INITIAL_CASH] + [0.8 * INITIAL_CASH] * 21, index=dates)
    first, second = _yearly_table(equity, equity)
    assert first["strategy_volatility"] is None
    assert second["year"] == 2024
    assert second["strategy_volatility"] == pytest.approx(0.2 * math.sqrt(252 / 21), abs=1e-6)


@pytest.mark.parametrize("values", [[100, 90, 100, 80, 100], [100, 100, 100, 80, 100]])
def test_drawdown_starts_at_last_peak_before_trough(values):
    frame = pd.DataFrame(
        {"净值日期": pd.date_range("2024-01-01", periods=5), "累计净值": values}
    )
    details = _drawdown_details(frame)
    assert details["peak_date"] == "2024-01-03"
    assert details["trough_date"] == "2024-01-04"
    assert details["recovery_date"] == "2024-01-05"
    assert details["drawdown_days"] == 1
    assert details["underwater_days"] == 2


@pytest.mark.parametrize(
    "last_return, expected",
    [(-0.01, "不成立"), (0.01, "成立"), (1e-9, "成立")],
)
def test_conclusion_requires_strict_majority_before_rounding(last_return, expected):
    dates = pd.to_datetime(["2020-12-31", "2021-12-31", "2022-12-30", "2023-12-29"])
    benchmark = pd.Series(INITIAL_CASH, index=dates, dtype=float)
    # 前三年两胜一负，第四年决定跑赢年份是否过半。
    strategy = benchmark * [1.1, 1.2, 1.15, 1.15 * (1 + last_return)]
    yearly = _yearly_table(strategy, benchmark)
    conclusion, reason = _conclusion(
        eval_span_years=4.0,
        completed_trades=3,
        excess_total=float(strategy.iloc[-1] / INITIAL_CASH - 1),
        yearly=yearly,
    )
    assert conclusion == expected
    if expected == "不成立":
        assert "未过半" in reason


@pytest.mark.parametrize("change, failed", [(-1e-9, False), (1e-9, True)])
def test_report_rounds_yearly_excess_without_internal_fields(change, failed):
    # 评估末年策略一直空仓，基准仅最后一天有微小涨跌。
    frame = _frame([1.0] * (8 * 250 - 1) + [1.0 + change])
    report = run_backtest(frame, "TEST02")
    assert report["status"] == "ok"
    row = report["combos"][0]["yearly"][-1]
    assert row["excess_return"] == 0.0
    assert row["failed"] is failed
    assert set(row) == {
        "year",
        "strategy_return",
        "benchmark_return",
        "excess_return",
        "strategy_max_drawdown",
        "strategy_volatility",
        "failed",
    }
