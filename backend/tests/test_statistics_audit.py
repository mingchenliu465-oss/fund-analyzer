"""统计诊断必须保留累计净值口径，且只能标记异常数据。"""

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from models.market import NavPeriod
from services import analysis_service, fund_service


@pytest.fixture(autouse=True)
def _no_cached_trade_calendar():
    """缺口判定会读缓存交易日历；合成工作日序列与真实假期不对齐，
    测试须与缓存状态无关（日历路径由 test_total_return_caliber 覆盖）。"""
    fund_service._CACHE.pop("trade_calendar", None)
    yield
    fund_service._CACHE.pop("trade_calendar", None)


def _nav_frame(cumulative: list[float], unit: list[float] | None = None) -> pd.DataFrame:
    dates = pd.date_range(end=pd.Timestamp.now().normalize(), periods=len(cumulative), freq="B")
    return pd.DataFrame({
        "净值日期": dates,
        "单位净值": unit if unit is not None else cumulative,
        "累计净值": cumulative,
        "日增长率": [0.0] * len(cumulative),
    })


def test_audit_uses_cumulative_nav_and_only_flags_outliers():
    cumulative = list(np.linspace(1.0, 1.05, 30)) + [1.30] + list(np.linspace(1.31, 1.36, 20))
    # 单位净值模拟除息跳变；若错误使用它，会产生额外的假异常。
    unit = cumulative.copy()
    unit[20] = 0.5
    with patch.object(analysis_service.fund_service, "nav_history", return_value=_nav_frame(cumulative, unit)):
        result = analysis_service.statistics_audit("000001", NavPeriod.ONE_YEAR)

    assert result.observations == len(cumulative)
    assert result.valid_returns == len(cumulative) - 1
    assert result.outliers
    assert all(item.date != _nav_frame(cumulative, unit).iloc[20]["净值日期"].strftime("%Y-%m-%d") for item in result.outliers)
    assert result.volatility_ci is not None


def test_audit_excludes_returns_across_large_nav_gaps():
    # 缺口两侧净值大幅跳变，排除跨期收益后仅剩 19 个有效日收益。
    cumulative = list(np.linspace(1.0, 1.09, 10)) + list(np.linspace(2.20, 2.40, 11))
    frame = _nav_frame(cumulative)
    frame.loc[:9, "净值日期"] -= pd.Timedelta(days=14)
    with patch.object(analysis_service.fund_service, "nav_history", return_value=frame):
        result = analysis_service.statistics_audit("000001")

    assert result.observations == 21
    assert result.valid_returns == 19
    assert not result.outliers
    assert result.volatility_ci is None
    assert any("排除 1 个跨缺口收益" in note for note in result.notes)


def test_audit_keeps_weekend_return_but_excludes_long_gap_return():
    # 周五->周一（3 天）是正常单日收益；10 天间隔是多日累计收益，
    # 无论长假还是数据缺失都不能当单日收益计入波动率。
    frame = _nav_frame([1.0, 1.01, 1.02])
    monday = pd.Timestamp.now().normalize() - pd.offsets.Week(weekday=0)
    friday = monday - pd.Timedelta(days=3)
    frame["净值日期"] = [friday - pd.Timedelta(days=10), friday, monday]
    with patch.object(analysis_service.fund_service, "nav_history", return_value=frame):
        result = analysis_service.statistics_audit("000001")

    assert result.valid_returns == 1
    assert any("排除 1 个跨缺口收益" in note for note in result.notes)


def test_audit_weekly_nav_does_not_annualize_as_daily():
    # 周频净值：20 个周收益不能按 sqrt(252) 当日收益年化。
    cumulative = list(1.0 + 0.01 * np.arange(21))
    frame = _nav_frame(cumulative)
    frame["净值日期"] = pd.date_range(
        end=pd.Timestamp.now().normalize(), periods=21, freq="7D"
    )
    with patch.object(analysis_service.fund_service, "nav_history", return_value=frame):
        result = analysis_service.statistics_audit("000001")

    assert result.volatility_ci is None
    assert any("非日频" in note for note in result.notes)


def test_audit_is_reproducible_and_reports_insufficient_history():
    frame = _nav_frame(list(np.linspace(1.0, 1.10, 25)))
    with patch.object(analysis_service.fund_service, "nav_history", return_value=frame):
        first = analysis_service.statistics_audit("000001")
        second = analysis_service.statistics_audit("000001")

    assert first.volatility_ci == second.volatility_ci

    with patch.object(analysis_service.fund_service, "nav_history", return_value=_nav_frame([1.0, 1.01, 1.02])):
        short = analysis_service.statistics_audit("000001")

    assert short.status == "available"
    assert short.volatility_ci is None
    assert any("少于 20" in note for note in short.notes)


def test_audit_excludes_future_and_non_finite_nav():
    """未来日与 inf 累计净值不得进入观测/收益样本，状态须标 review。"""
    cumulative = list(np.linspace(1.0, 1.29, 30))
    cumulative[15] = float("inf")
    frame = _nav_frame(cumulative)
    future = frame.iloc[[-1]].copy()
    future["净值日期"] = pd.Timestamp.now().normalize() + pd.Timedelta(days=5)
    future["累计净值"] = 9.99
    frame = pd.concat([frame, future], ignore_index=True)
    with patch.object(analysis_service.fund_service, "nav_history", return_value=frame):
        result = analysis_service.statistics_audit("000001")
    assert result.observations == 30
    assert result.data_end <= pd.Timestamp.now().strftime("%Y-%m-%d")
    assert result.non_positive_navs == 1
    assert result.status == "review"
    # inf 行剔除后其两侧收益不计：29 个相邻收益中跨 inf 的 2 个不成立，
    # 剔除后相邻两行间隔为 2 个工作日仍计 1 个，故 28。
    assert result.valid_returns == 28
