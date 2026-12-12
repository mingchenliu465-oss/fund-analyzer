"""计算口径两条（2026-12-12 审计第 5 项）：

1. 累计净值比值算总收益系统性偏：场外累计净值是加法口径
   （单位净值 + 累计每份分红），比值把历史分红塞进分母。
   正确口径是分红再投资连乘（证监会编报规则第 1 号第八条
   分段连乘）：日收益 = Δ累计净值 / 上一单位净值。
   ETF 累计净值是折算调整后的复权尺度，用比值。
2. 缺失净值行被删后多日收益被当单日样本年化：日收益样本
   剔除相邻观测间隔超过 4 个自然日的收益。
"""

import pandas as pd
import pytest

from services import fund_service as fs
from services import overview_service, research_service
from services.backtest_service import _clean_nav


def _frame(dates, unit, cum):
    return pd.DataFrame({
        "净值日期": pd.to_datetime(dates),
        "单位净值": unit,
        "累计净值": cum,
        "日增长率": [0.0] * len(dates),
    })


def test_additive_cum_nav_daily_return_not_compressed():
    # 期初单位 1.0/累计 2.0（历史分红 1.0），期末单位 1.1/累计 2.1：
    # 真实日收益 +10%，累计比值只给 +5%。
    df = _frame(["2026-01-05", "2026-01-06"], [1.0, 1.1], [2.0, 2.1])
    assert fs._returns_from_nav(df, is_etf=False).daily == pytest.approx(0.10)
    # 身份未知时按差值结构判定为加法口径，结果一致。
    assert fs._returns_from_nav(df).daily == pytest.approx(0.10)


def test_dividend_day_and_reinvestment_compounding():
    # 除息日：单位 1.5 -> 1.35（分红 0.15），累计 2.5 -> 2.5，真实 0%；
    # 次日单位涨 10% 到 1.485，累计 2.635。两日总收益 +10%，
    # 累计比值只有 +5.4%。
    df = _frame(
        ["2026-01-05", "2026-01-06", "2026-01-07"],
        [1.5, 1.35, 1.485],
        [2.5, 2.5, 2.635],
    )
    basis = fs.total_return_series(df, is_etf=False)
    assert basis.iloc[1] / basis.iloc[0] - 1 == pytest.approx(0.0)
    assert basis.iloc[-1] / basis.iloc[0] - 1 == pytest.approx(0.10)


def test_etf_adjusted_cum_nav_uses_ratio():
    # ETF 复权尺度：累计 < 单位、差值为负。日收益走累计比值。
    df = _frame(["2026-01-05", "2026-01-06"], [4.0, 4.4], [1.8, 1.98])
    assert fs._returns_from_nav(df, is_etf=True).daily == pytest.approx(0.10)
    # 身份未知时差值结构判定为非加法，同样走比值。
    assert fs._returns_from_nav(df).daily == pytest.approx(0.10)


def test_no_unit_column_falls_back_to_cum_nav():
    df = pd.DataFrame({
        "净值日期": pd.to_datetime(["2026-01-05", "2026-01-06"]),
        "累计净值": [2.0, 2.1],
    })
    basis = fs.total_return_series(df, is_etf=False)
    assert list(basis) == [2.0, 2.1]


def test_gap_return_excluded_from_volatility():
    # 每日恒 +1%，中间缺 5 个交易日合并为一步 +5.1%（间隔 7 天）：
    # 真实日波动为 0；不剔除跨缺口收益时年化波动率算出约 19.5%。
    dates = (
        pd.bdate_range("2026-01-05", periods=6).tolist()
        + pd.bdate_range("2026-01-19", periods=5).tolist()
    )
    values = [1.0]
    for i in range(1, 11):
        values.append(values[-1] * (1.051 if i == 6 else 1.01))
    df = _frame(dates, values, values)
    metrics = fs._metrics_from_nav(df, "股票型", is_etf=False)
    assert metrics.volatility == pytest.approx(0.0, abs=1e-9)
    # 回撤仍看完整路径（单调上涨，无回撤）。
    assert metrics.max_drawdown == pytest.approx(0.0)


def test_daily_returns_gap_threshold():
    basis = pd.Series([1.0, 1.01, 1.02, 1.10, 1.111])
    dates = pd.Series(pd.to_datetime([
        "2026-01-02",  # 周五
        "2026-01-05",  # 周一，间隔 3 天：单日样本
        "2026-01-06",
        "2026-01-13",  # 间隔 7 天：多日收益剔除
        "2026-01-14",
    ]))
    returns = fs.daily_returns(basis, dates)
    assert len(returns) == 3
    assert returns.max() == pytest.approx(0.01, abs=1e-9)


def test_downside_deviation_excludes_gap():
    # 单日收益恒 -1%，跨缺口一步 -10% 不得计入下行样本。
    dates = (
        pd.bdate_range("2026-01-05", periods=6).tolist()
        + pd.bdate_range("2026-01-19", periods=5).tolist()
    )
    values = [1.0]
    for i in range(1, 11):
        values.append(values[-1] * (0.90 if i == 6 else 0.99))
    nav = pd.Series(values)
    with_gap = research_service.downside_deviation(nav, pd.Series(dates))
    # 只含 -1% 单日样本：下行偏差 = |−1% − 日无风险| × √252。
    expected = abs(-0.01 - research_service.RISK_FREE_DAILY) * (252 ** 0.5)
    assert with_gap == pytest.approx(round(expected, 4), abs=1e-4)


def test_overview_clean_nav_builds_total_return_index():
    raw = _frame(
        ["2026-01-05", "2026-01-06", "2026-01-07"],
        [1.5, 1.35, 1.485],
        [2.5, 2.5, 2.635],
    )
    cleaned, duplicates, invalid = overview_service.clean_nav(raw, is_etf=False)
    assert duplicates == 0 and invalid == 0
    index = cleaned["总收益指数"]
    assert index.iloc[-1] / index.iloc[0] - 1 == pytest.approx(0.10)


def test_backtest_clean_nav_uses_total_return_index():
    raw = _frame(
        ["2026-01-07", "2026-01-05", "2026-01-06"],  # 乱序输入
        [1.485, 1.5, 1.35],
        [2.635, 2.5, 2.5],
    )
    nav, dropped = _clean_nav(raw, is_etf=False)
    assert dropped == 0
    assert nav.iloc[-1] / nav.iloc[0] - 1 == pytest.approx(0.10)


def test_gap_mask_distinguishes_long_holiday_from_missing(monkeypatch):
    """交易日历已加载时：长假期首步保留，缺交易日剔除（哪怕只隔 4 天）。"""
    from datetime import date

    # 交易日：1/30 周五，春节后 2/10 周二（间隔 11 天，无缺失）；
    # 2/13 周五 -> 2/17 周二，但 2/16 周一是交易日且缺净值。
    calendar = [date(2026, 1, 30), date(2026, 2, 10), date(2026, 2, 11),
                date(2026, 2, 12), date(2026, 2, 13), date(2026, 2, 16),
                date(2026, 2, 17)]
    monkeypatch.setattr(
        fs, "_get_cache",
        lambda key: calendar if key == "trade_calendar" else None,
    )
    dates = pd.Series(pd.to_datetime(
        ["2026-01-30", "2026-02-10", "2026-02-11", "2026-02-12",
         "2026-02-13", "2026-02-17"]))
    mask = fs.multi_day_gap_mask(dates)
    assert list(mask) == [False, False, False, False, False, True]
    # 无日历时退回自然日规则：11 天间隔被保守剔除，4 天保留。
    monkeypatch.setattr(fs, "_get_cache", lambda key: None)
    mask = fs.multi_day_gap_mask(dates)
    assert list(mask) == [False, True, False, False, False, False]
