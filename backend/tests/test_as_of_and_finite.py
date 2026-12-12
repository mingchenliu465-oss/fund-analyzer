"""研究日期上界、回本分位数门槛和非有限值清洗。"""
from datetime import date, datetime
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from models.analysis import ResearchPeriod
from services import fund_service, history_frequency, market_data, overview_service, research_service

AS_OF = date(2026, 3, 1)


@pytest.mark.parametrize("as_of", [AS_OF, None])
@pytest.mark.parametrize(
    ("period", "start_index", "expected_return"),
    [(ResearchPeriod.ONE_MONTH, 1, 0.2), (ResearchPeriod.ALL, 0, 0.5)],
)
def test_nav_as_of_includes_whole_day(monkeypatch, as_of, period, start_index, expected_return):
    raw = pd.DataFrame(
        {
            "净值日期": ["2026-01-01", "2026-01-30", "2026-03-01 23:59:59", "2026-03-02"],
            "累计净值": [1.0, 1.25, 1.5, 9.0],
        }
    )
    if as_of is None:
        clock = SimpleNamespace(now=lambda: datetime(2026, 3, 1, 12))
        monkeypatch.setattr(overview_service, "datetime", clock)
        monkeypatch.setattr(research_service, "datetime", clock)
    monkeypatch.setattr(overview_service.fund_service, "nav_history", lambda code: raw)
    monkeypatch.setattr(
        overview_service.fund_service,
        "list_all",
        lambda: [SimpleNamespace(code="161725", name="招商中证白酒指数")],
    )
    monkeypatch.setattr(
        overview_service.market_data,
        "history_with_fallback",
        lambda ticker, start, end: SimpleNamespace(
            frame=pd.DataFrame(columns=["净值日期", "close"]), source="test", fallback_from=None
        ),
    )

    selected, history, _, _ = research_service.select_nav("161725", period, as_of)
    result = overview_service.overview("161725", period, as_of)

    assert history["累计净值"].tolist() == [1.0, 1.25, 1.5]
    assert history["净值日期"].max() == pd.Timestamp("2026-03-01 23:59:59")
    assert selected["累计净值"].tolist() == [1.0, 1.25, 1.5][start_index:]
    assert selected["净值日期"].max().date() == AS_OF
    assert result["sample_count"] == 3 - start_index
    assert result["data_start"] == raw["净值日期"].iloc[start_index]
    assert result["data_end"] == AS_OF.isoformat()
    assert result["metrics"]["period_return"] == pytest.approx(expected_return)


@pytest.mark.parametrize(("recovered", "days", "evidence"), [(29, None, "不足"), (30, 2, "足")])
def test_payback_threshold_counts_only_recoveries(recovered, days, evidence):
    # 每个 1.0 都在次日跌破 5%，除最后一次外均在第 2 个交易日回本。
    values = [0.9] * 300 + [1.0, 0.9] * (recovered + 1)
    nav = pd.Series(values, index=pd.bdate_range("2020-01-01", periods=len(values)))

    payback = history_frequency.compute_history_frequency(nav)["payback_5pct"]

    assert payback["events"] == recovered + 1
    assert payback["recovered"] == recovered
    assert payback["unrecovered"] == 1
    assert payback["evidence"] == evidence
    assert payback["median_days"] == days
    assert payback["p75_days"] == days
    assert payback["p90_days"] == days


def test_clean_nav_counts_nonfinite_records():
    raw = pd.DataFrame(
        {
            "净值日期": pd.date_range("2026-01-01", periods=7),
            "累计净值": [1.0, np.inf, -np.inf, np.nan, 0.0, -1.0, 1.2],
        }
    )
    cleaned, duplicates, invalid = overview_service.clean_nav(raw)
    assert cleaned["累计净值"].tolist() == [1.0, 1.2]
    assert duplicates == 0
    assert invalid == 5


@pytest.mark.parametrize("column", ["open", "high", "low", "close"])
def test_normalize_price_frame_rejects_nonfinite_prices(column):
    dates = pd.date_range("2026-02-01", periods=4)
    raw = pd.DataFrame(
        {
            "净值日期": dates,
            "open": 1.0,
            "high": 1.1,
            "low": 0.9,
            "close": 1.0,
            "volume": np.inf,
            "turnover": -np.inf,
        }
    )
    raw.loc[:2, column] = [np.inf, -np.inf, np.nan]

    frame = market_data.normalize_price_frame(raw, "000300.SH", dates[0].date(), dates[-1].date())

    assert frame["净值日期"].tolist() == [dates[-1]]
    assert pd.isna(frame["volume"].iloc[0])
    assert pd.isna(frame["turnover"].iloc[0])


def _history(source, closes):
    return SimpleNamespace(
        ticker="000300.SH",
        source=source,
        status="available",
        frame=pd.DataFrame(
            {"净值日期": pd.date_range("2026-02-01", periods=len(closes)), "close": closes}
        ),
    )


@pytest.mark.parametrize(
    ("first", "second"),
    [(np.inf, 1), (1, -np.inf), (np.nan, 1), (1, np.nan), (0, 1), (1, -1), (1e-308, 1e308)],
)
def test_compare_history_no_computable_difference(first, second):
    result = market_data.compare_history(_history("a", [first]), _history("b", [second]))
    assert result["status"] == "abnormal"
    assert result["max_difference_pct"] is None
    assert result["differences"] == []
    json.dumps(result, allow_nan=False, default=str)


def test_compare_history_max_ignores_invalid_days():
    result = market_data.compare_history(
        _history("a", [np.inf, 100, 100]), _history("b", [100, 100.1, 100.2])
    )
    assert result["status"] == "abnormal"
    assert result["max_difference_pct"] == pytest.approx(0.002)
    assert [row["difference_pct"] for row in result["differences"]] == [0.002, 0.001]
    json.dumps(result, allow_nan=False, default=str)


@pytest.mark.parametrize("value", [np.inf, -np.inf, np.nan])
def test_optional_numbers_reject_nonfinite_values(value):
    assert fund_service._optional_float(value) is None
    assert fund_service._optional_percent(f"{value}%") is None


def test_optional_numbers_keep_negative_values():
    assert fund_service._optional_float(-0.06) == -0.06
    assert fund_service._optional_percent("-0.06%") == -0.06


@pytest.mark.parametrize("value", [np.inf, -np.inf, np.nan])
def test_nonfinite_nav_in_middle_invalidates_metrics(value):
    values = [1.0, value, 1.1, 1.2]
    frame = pd.DataFrame(
        {"净值日期": pd.date_range("2026-01-01", periods=len(values)), "累计净值": values}
    )
    assert research_service.annualized_return(frame) is None
    assert research_service.downside_deviation(frame["累计净值"]) is None
    assert research_service._series_risk(values) == {
        "volatility": None,
        "max_drawdown": None,
        "sharpe": None,
        "downside_deviation": None,
    }
