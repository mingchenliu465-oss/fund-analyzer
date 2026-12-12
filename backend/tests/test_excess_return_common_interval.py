"""基金自身区间与基准共同区间的收益口径回归测试。"""
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from models.analysis import ResearchPeriod
from models.market import KlinePoint
from services import overview_service, research_service

CODE = "161725"
DATES = ("2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08")
AS_OF = date(2026, 1, 8)


def patch_sources(monkeypatch, values, prices):
    nav = pd.DataFrame(
        {
            "净值日期": DATES[: len(values)],
            "单位净值": list(values),  # 无分红：指数=累计
            "累计净值": values,
        }
    )
    points = [
        KlinePoint(date=day, open=v, high=v, low=v, close=v)
        for day, v in prices
    ]
    monkeypatch.setattr(overview_service.fund_service, "nav_history", lambda code: nav.copy())
    monkeypatch.setattr(
        overview_service.fund_service,
        "list_all",
        lambda: [SimpleNamespace(code=CODE, name="测试基金")],
    )
    monkeypatch.setattr(
        overview_service.market_service, "index_kline", lambda code, period: points
    )


def test_missing_benchmark_start(monkeypatch):
    patch_sources(monkeypatch, [100, 110, 121], [(DATES[1], 100), (DATES[2], 110)])
    overview = overview_service.overview(CODE, ResearchPeriod.ALL, AS_OF)
    assert overview["metrics"]["period_return"] == 0.21
    benchmark = overview["benchmark"]
    assert benchmark["fund_return"] == 0.10
    assert benchmark["period_return"] == 0.10
    assert benchmark["excess_return"] == 0.0

    performance = research_service.performance(CODE, ResearchPeriod.ALL, AS_OF)
    metrics = performance["metrics"]
    assert metrics["period_return"] == 0.21
    all_period = next(
        item
        for item in performance["period_comparisons"]
        if item["period"] == ResearchPeriod.ALL.value
    )
    assert all_period["fund_return"] == 0.21
    for item in (metrics, all_period):
        assert item["comparable_fund_return"] == 0.10
        assert item["benchmark_return"] == 0.10
        assert item["excess_return"] == 0.0
    for item in (benchmark, metrics, all_period, performance["coverage"]):
        assert item["common_start_date"] == DATES[1]
        assert item["common_end_date"] == DATES[2]


def test_missing_benchmark_end(monkeypatch):
    patch_sources(
        monkeypatch, [100, 110, 121, 130], list(zip(DATES[:3], [100, 105, 115]))
    )
    overview = overview_service.overview(CODE, ResearchPeriod.ALL, AS_OF)
    assert overview["metrics"]["period_return"] == 0.30
    benchmark = overview["benchmark"]
    assert benchmark["common_start_date"] == DATES[0]
    assert benchmark["common_end_date"] == DATES[2]
    assert benchmark["fund_return"] == 0.21
    assert benchmark["period_return"] == 0.15
    assert benchmark["excess_return"] == 0.06


@pytest.mark.parametrize(
    ("prices", "status"),
    [([(DATES[1], 100)], "insufficient"), ([], "unavailable")],
)
def test_no_common_interval(monkeypatch, prices, status):
    patch_sources(monkeypatch, [100, 110, 121], prices)
    overview = overview_service.overview(CODE, ResearchPeriod.ALL, AS_OF)
    assert overview["metrics"]["period_return"] == 0.21
    benchmark = overview["benchmark"]
    assert benchmark["status"] == status
    assert benchmark["period_return"] is None
    assert benchmark["fund_return"] is None
    performance = research_service.performance(CODE, ResearchPeriod.ALL, AS_OF)
    metrics = performance["metrics"]
    assert metrics["period_return"] == 0.21
    assert metrics["comparable_fund_return"] is None
    assert metrics["benchmark_return"] is None
    assert metrics["excess_return"] is None
    assert benchmark["excess_return"] is None
    for item in (benchmark, metrics, performance["coverage"]):
        assert item["common_start_date"] is None
        assert item["common_end_date"] is None


def test_excess_rounded_after_subtraction(monkeypatch):
    patch_sources(monkeypatch, [100, 110.004], [(DATES[0], 100), (DATES[1], 105.006)])
    benchmark = overview_service.overview(CODE, ResearchPeriod.ALL, AS_OF)["benchmark"]
    assert benchmark["fund_return"] == 0.10
    assert benchmark["period_return"] == 0.0501
    assert benchmark["excess_return"] == 0.05
    performance = research_service.performance(CODE, ResearchPeriod.ALL, AS_OF)
    assert performance["metrics"]["excess_return"] == 0.05


def test_zero_common_days_and_model_serialization(monkeypatch):
    # 基准日期与基金完全错开：零共同日，可比指标全 None，自身收益保留。
    patch_sources(monkeypatch, [100, 110, 121], [("2026-01-09", 100), ("2026-01-12", 110)])
    overview = overview_service.overview(CODE, ResearchPeriod.ALL, AS_OF)
    assert overview["metrics"]["period_return"] == 0.21
    assert overview["benchmark"]["matched_samples"] == 0
    assert overview["benchmark"]["excess_return"] is None
    assert overview["benchmark"]["common_start_date"] is None

    from models.analysis import FundOverview, FundPerformance

    payload = FundOverview(**overview).model_dump(by_alias=True)
    assert payload["benchmark"]["fundReturn"] is None
    assert payload["benchmark"]["commonStartDate"] is None
    performance = research_service.performance(CODE, ResearchPeriod.ALL, AS_OF)
    perf_payload = FundPerformance(**performance).model_dump(by_alias=True)
    assert perf_payload["metrics"]["comparableFundReturn"] is None
    assert perf_payload["coverage"]["commonEndDate"] is None


def test_no_common_days_with_overlapping_ranges(monkeypatch):
    # 双方区间重叠但观测日完全错开（基金 5/7 日、基准 6/8 日，
    # 均在截止日内）：共同交易日为 0，可比收益必须不可用，
    # 不能各取首尾硬算超额。
    nav = pd.DataFrame(
        {
            "净值日期": [DATES[0], DATES[2]],
            "单位净值": [100, 110],
            "累计净值": [100, 121],
        }
    )
    points = [
        KlinePoint(date=day, open=v, high=v, low=v, close=v)
        for day, v in [(DATES[1], 100), (DATES[3], 110)]
    ]
    monkeypatch.setattr(
        overview_service.fund_service, "nav_history", lambda code: nav.copy()
    )
    monkeypatch.setattr(
        overview_service.fund_service,
        "list_all",
        lambda: [SimpleNamespace(code=CODE, name="测试基金")],
    )
    monkeypatch.setattr(
        overview_service.market_service, "index_kline", lambda code, period: points
    )
    overview = overview_service.overview(CODE, ResearchPeriod.ALL, AS_OF)
    benchmark = overview["benchmark"]
    assert benchmark["matched_samples"] == 0
    assert benchmark["fund_return"] is None
    assert benchmark["period_return"] is None
    assert benchmark["excess_return"] is None
    assert benchmark["common_start_date"] is None
    assert benchmark["common_end_date"] is None
