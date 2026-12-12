"""固定历史的共同观测日、指标口径、回撤事件与比较接口。"""
from datetime import date, datetime, timedelta
from math import sqrt

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from main import app
from models.fund import FundSummary
from services import comparison_service, fund_service, overview_service
from services.comparison_service import compare_cleaned, drawdown_episodes

START = date(2024, 1, 1)


def _dates(count, start=START):
    return [start + timedelta(days=i) for i in range(count)]


def _frame(points):
    # 无分红时三列一致，可直接手算期望，无需调用清洗或收益函数生成样本。
    return pd.DataFrame(
        [(pd.Timestamp(day), value, value, value) for day, value in points],
        columns=["净值日期", "单位净值", "累计净值", "总收益指数"],
    )


def _flat(dates, value=50.0):
    return _frame([(day, value) for day in dates])


def _entry(code, frame, **overrides):
    return {
        "code": code,
        "name": None,
        "frame": frame,
        "unavailable_reason": None,
        "duplicates_removed": 0,
        "invalid_rows_removed": 0,
        "is_etf": False,
        "nav_status": None,
        **overrides,
    }


def test_drawdown_matches_episode_when_intersection_excludes_dividend_day():
    days = pd.bdate_range(START, periods=21).date.tolist()
    # 第 20 天每份分红 0.25，除息后单位净值为 1.0，次日下跌 18%。
    # 分红日被交集剔除时，在切片上重算总收益指数会把回撤算成
    # -0.144（Δ累计/除息前单位净值），与事件表 -0.18 不一致。
    raw = pd.DataFrame({
        "净值日期": days,
        "单位净值": [1.25] * 19 + [1.0, 0.82],
        "累计净值": [1.25] * 20 + [1.07],
    })
    frame, _, _ = overview_service.clean_nav(raw, is_etf=False)
    other = _flat(days[:19] + days[20:])
    entries = [_entry("000001", frame), _entry("000002", other)]

    fund = compare_cleaned(entries, "ALL", days[-1])["funds"][0]
    metrics = fund["metrics"]
    episode = fund["drawdown_episodes"][0]
    assert fund["dropped_by_intersection"] == 1
    assert metrics["max_drawdown"] == episode["max_drawdown"] == -0.18
    assert metrics["max_drawdown_peak_date"] == episode["peak_date"] == days[18].isoformat()
    assert metrics["max_drawdown_trough_date"] == episode["trough_date"] == days[20].isoformat()


def test_intersection_excludes_missing_dates_inside_interval():
    dates = _dates(30)
    a = _flat(dates)
    b = _flat([day for day in dates[2:] if day.day not in (5, 6)])
    result = compare_cleaned([_entry("A", a), _entry("B", b)], "ALL", dates[-1])
    assert result["status"] == "ok" and result["reason"] is None
    assert "generated_at" not in result
    assert result["common_start_date"] == "2024-01-03"
    assert result["common_end_date"] == "2024-01-30"
    assert result["common_observations"] == 26
    first, second = result["funds"]
    assert [first["observations_in_range"], second["observations_in_range"]] == [30, 26]
    assert [first["dropped_by_intersection"], second["dropped_by_intersection"]] == [4, 0]
    assert first["observations_common"] == second["observations_common"] == 26
    assert first["series"] == second["series"]
    assert first["series"][2]["date"] == "2024-01-07"


def test_geometric_return_and_flat_series():
    dates = _dates(25)
    a = _frame([(day, 100 * 1.01**i) for i, day in enumerate(dates)])
    entries = [_entry("A", a), _entry("B", _flat(dates))]
    first, second = compare_cleaned(entries, "ALL", dates[-1])["funds"]
    # 25 个点只有 24 步。年化用首尾自然日差，不能拿点数当分母。
    assert first["metrics"]["total_return"] == round(1.01**24 - 1, 4)
    assert first["metrics"]["annualized_return"] == round((1.01**24) ** (365.25 / 24) - 1, 4)
    assert second["metrics"]["total_return"] == 0.0
    assert second["metrics"]["annualized_volatility"] == 0.0
    assert second["metrics"]["max_drawdown"] == 0.0
    assert first["series"][0]["value"] == 100.0
    assert first["series"][-1]["value"] == round(1.01**24 * 100, 4)
    assert first["drawdown_episodes"] == []


def test_volatility_excludes_ten_day_jump():
    dates = _dates(15) + _dates(15, date(2024, 1, 25))
    values = [100.0]
    for step in range(1, 30):
        factor = 1.20 if step == 15 else (1.01 if step % 2 else 0.99)
        values.append(values[-1] * factor)
    entries = [_entry("A", _frame(zip(dates, values))), _entry("B", _flat(dates))]
    metrics = compare_cleaned(entries, "ALL", dates[-1])["funds"][0]["metrics"]
    # 跨 10 天的 +20% 剔除后，+1% 和 -1% 各 14 次，总体标准差恰为 1%。
    assert metrics["volatility_sample_count"] == 28
    assert metrics["annualized_volatility"] == round(0.01 * sqrt(252), 4)


def test_sparse_observations_do_not_imply_zero_volatility():
    dates = [START + timedelta(days=14 * i) for i in range(20)]
    entries = [_entry(code, _flat(dates)) for code in ("A", "B")]
    result = compare_cleaned(entries, "ALL", dates[-1])
    assert result["status"] == "ok"
    metrics = result["funds"][0]["metrics"]
    assert metrics["volatility_sample_count"] == 0
    assert metrics["annualized_volatility"] is None
    assert metrics["max_drawdown"] == 0.0


def test_unavailable_fund_does_not_block_others():
    dates = _dates(25)
    entries = [_entry(code, _flat(dates)) for code in ("A", "B")]
    entries.append(_entry("C", None, unavailable_reason="净值数据获取失败：Timeout"))
    result = compare_cleaned(entries, "ALL", dates[-1])
    assert result["status"] == "ok"
    a, b, c = result["funds"]
    assert a["metrics"] is not None and b["metrics"] is not None
    assert c["status"] == "unavailable"
    assert c["unavailable_reason"] == "净值数据获取失败：Timeout"
    assert c["metrics"] is None and c["series"] == [] and c["drawdown_episodes"] == []
    assert c["observations_common"] == c["dropped_by_intersection"] == 0


def test_one_available_fund_has_no_common_dates():
    dates = _dates(25)
    entries = [_entry("A", _flat(dates)), _entry("B", _flat(dates[:1]), nav_status="stale")]
    result = compare_cleaned(entries, "ALL", dates[-1])
    assert result["status"] == "not_comparable"
    assert "B" in result["reason"] and "有效净值观测不足" in result["reason"]
    assert result["common_observations"] == 0
    assert result["common_start_date"] is None and result["common_end_date"] is None
    a, b = result["funds"]
    assert a["observations_common"] == 0 and a["dropped_by_intersection"] == 25
    assert b["nav_status"] == "stale" and b["observations_total"] == 1  # 不可用也如实报真实观测数
    assert all(f["metrics"] is None for f in result["funds"])


def test_short_intersection_preserves_actual_coverage():
    dates = _dates(50)
    entries = [_entry("A", _flat(dates[:30])), _entry("B", _flat(dates[20:]))]
    result = compare_cleaned(entries, "ALL", dates[-1])
    assert result["status"] == "not_comparable"
    assert result["common_observations"] == 10
    assert "10" in result["reason"] and "20" in result["reason"]
    assert result["common_start_date"] == "2024-01-21"
    assert result["common_end_date"] == "2024-01-30"
    for fund in result["funds"]:
        assert fund["observations_common"] == 10
        assert fund["dropped_by_intersection"] == 20
        assert fund["series"] == [] and fund["metrics"] is None


def test_range_uses_calendar_days_and_preserves_full_history():
    frame = _flat(pd.date_range("2023-01-01", "2024-12-31"))
    entries = [_entry(code, frame) for code in ("A", "B")]
    end = date(2024, 12, 31)
    year = compare_cleaned(entries, "1Y", end)
    assert year["requested_start_date"] == year["common_start_date"] == "2024-01-01"
    assert year["common_observations"] == 366
    assert year["funds"][0]["data_start"] == "2023-01-01"
    assert year["funds"][0]["observations_total"] == 731
    history = compare_cleaned(entries, "ALL", end)
    assert history["requested_start_date"] is None
    assert history["common_start_date"] == "2023-01-01"
    earlier = compare_cleaned(entries, "ALL", date(2024, 1, 31))
    assert earlier["common_end_date"] == "2024-01-31"
    assert earlier["funds"][0]["data_end"] == "2024-12-31"
    with pytest.raises(ValueError):
        compare_cleaned(entries, "2Y", end)


def test_drawdown_depth_order_duration_and_open_episode():
    values = [100, 110, 99, 88, 99, 110, 121, 90.75, 108.9, 121, 115, 120]
    events = drawdown_episodes(_dates(12), values)
    assert events == [
        {
            "peak_date": "2024-01-07", "trough_date": "2024-01-08",
            "recovery_date": "2024-01-10", "max_drawdown": -0.25,
            "decline_days": 1, "recovery_days": 2, "underwater_days": 3,
            "recovered": True, "note": None,
        },
        {
            "peak_date": "2024-01-02", "trough_date": "2024-01-04",
            "recovery_date": "2024-01-06", "max_drawdown": -0.2,
            "decline_days": 2, "recovery_days": 2, "underwater_days": 4,
            "recovered": True, "note": None,
        },
        {
            "peak_date": "2024-01-10", "trough_date": "2024-01-11",
            "recovery_date": None, "max_drawdown": -0.049587,
            "decline_days": 1, "recovery_days": None, "underwater_days": 2,
            "recovered": False, "note": "截至数据结束日（2024-01-12）尚未恢复至前高",
        },
    ]


def test_drawdown_plateaus_ties_and_limit():
    assert drawdown_episodes(_dates(3), [1, 2, 3]) == []
    assert drawdown_episodes(_dates(3), [1, 1 - 1e-10, 1]) == []
    values = [100, 100, 80, 80, 100, 90, 100, 80, 100, 70, 100]
    events = drawdown_episodes(_dates(11), values, top_n=3)
    assert [e["max_drawdown"] for e in events] == [-0.3, -0.2, -0.2]
    assert [e["peak_date"] for e in events] == ["2024-01-09", "2024-01-02", "2024-01-07"]
    assert events[1]["trough_date"] == "2024-01-03"


@pytest.mark.parametrize("dates,values", [
    (_dates(2), [1]), (_dates(2), [1, 0]), (_dates(2), [-1, 1]),
    (_dates(2), [1, float("nan")]), (_dates(2), [float("inf"), 1]),
    ([START, START], [1, 2]), (_dates(2)[::-1], [1, 2]),
])
def test_drawdown_rejects_invalid_input(dates, values):
    with pytest.raises(ValueError):
        drawdown_episodes(dates, values)


def test_comparison_api_rejects_invalid_params():
    client = TestClient(app)
    bad = [
        "/api/comparison",  # codes 缺失
        "/api/comparison?codes=110022",  # 只有 1 只
        "/api/comparison?codes=110022,161725,000001,510300,159915",  # 5 只
        "/api/comparison?codes=110022,110022",  # 重复
        "/api/comparison?codes=11002,161725",  # 非 6 位数字
        "/api/comparison?codes=110022,,161725",  # 空段
        "/api/comparison?codes=110022,161725&range=2Y",  # 非法区间
    ]
    for url in bad:
        assert client.get(url).status_code == 422, url


def _raw_nav(dates, value=1.0):
    return pd.DataFrame(
        [(pd.Timestamp(day), value, value, 0.0) for day in dates],
        columns=["净值日期", "单位净值", "累计净值", "日增长率"],
    )


def test_comparison_api_full_chain(monkeypatch):
    dates = _dates(25)
    monkeypatch.setattr(fund_service, "nav_history", lambda code: _raw_nav(dates))
    monkeypatch.setattr(
        fund_service, "list_all",
        lambda: [
            FundSummary(code="110022", name="易方达消费行业", company="易方达", type="股票型", size="-"),
            FundSummary(code="161725", name="招商中证白酒", company="招商", type="指数型", size="-"),
        ],
    )
    monkeypatch.setattr(fund_service, "_is_etf_code", lambda code: False)
    monkeypatch.setattr(fund_service, "nav_data_status", lambda day: "fresh")
    client = TestClient(app)
    response = client.get("/api/comparison?codes=110022,161725&range=ALL")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["generated_at"]
    assert [f["name"] for f in body["funds"]] == ["易方达消费行业", "招商中证白酒"]
    assert all(f["nav_status"] == "fresh" for f in body["funds"])
    assert body["common_observations"] == 25


def test_comparison_api_unavailable_fund_reason(monkeypatch):
    dates = _dates(25)
    monkeypatch.setattr(
        fund_service, "nav_history",
        lambda code: _raw_nav(dates) if code != "000001" else pd.DataFrame(
            columns=["净值日期", "单位净值", "累计净值", "日增长率"]
        ),
    )
    monkeypatch.setattr(fund_service, "list_all", lambda: [])
    monkeypatch.setattr(fund_service, "_is_etf_code", lambda code: False)
    monkeypatch.setattr(fund_service, "nav_data_status", lambda day: "fresh")
    monkeypatch.setattr(
        fund_service, "last_nav_fetch_status",
        lambda code: {"code": code, "status": "failed", "reason": "TimeoutError: 上游超时"},
    )
    client = TestClient(app)
    response = client.get("/api/comparison?codes=110022,161725,000001&range=ALL")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    failed = body["funds"][2]
    assert failed["status"] == "unavailable"
    assert "TimeoutError" in failed["unavailable_reason"]
    assert failed["name"] is None  # 名录为空时不编造名称


def test_intersection_gap_excluded_from_volatility_without_calendar(monkeypatch):
    # 交易日历未加载时，交集剔除的观测日确知造成多日步进，
    # 不能当单日收益计入波动率（日历可用与否结果必须一致）。
    monkeypatch.setattr(fund_service, "_CACHE", {})
    days = _dates(21)
    values = [1.0, 1.05, 1.1] + [1.1] * 18
    a = _frame(list(zip(days, values)))
    b = _flat([d for i, d in enumerate(days) if i != 1])
    result = compare_cleaned([_entry("A", a), _entry("B", b)], "ALL", days[-1])
    metrics = result["funds"][0]["metrics"]
    assert metrics["annualized_volatility"] == 0.0
    assert metrics["volatility_sample_count"] == 18


def test_drawdown_recovery_within_float_tolerance():
    days = _dates(25)
    raw = pd.DataFrame({
        "净值日期": days,
        "单位净值": [1.0, 0.91, 1.0] + [1.0] * 22,
        "累计净值": [1.0, 0.91, 1.0] + [1.0] * 22,
    })
    frame, _, _ = overview_service.clean_nav(raw, is_etf=False)
    result = compare_cleaned(
        [_entry("A", frame), _entry("B", _flat(days))], "ALL", days[-1]
    )
    episode = result["funds"][0]["drawdown_episodes"][0]
    assert episode["recovered"] is True
    assert episode["recovery_date"] == days[2].isoformat()


def test_intersection_normalizes_timestamps_to_observation_days():
    days = _dates(20)
    a = _flat(days)
    b = _flat(days)
    b["净值日期"] = b["净值日期"] + pd.Timedelta(hours=15)
    result = compare_cleaned([_entry("A", a), _entry("B", b)], "ALL", days[-1])
    assert result["common_observations"] == 20
    assert result["status"] == "ok"


def test_episodes_sorted_by_unrounded_depth():
    days = _dates(25)
    values = [10, 9, 10, 8.9999, 10, 8.9998, 10, 8.9997, 10] + [10] * 16
    episodes = drawdown_episodes(days, [float(v) for v in values])
    assert episodes[0]["trough_date"] == days[7].isoformat()


def test_unavailable_fund_reports_real_observation_count():
    days = _dates(25)
    one = _frame([(days[0], 1.0)])
    result = compare_cleaned(
        [_entry("A", one), _entry("B", _flat(days))], "ALL", days[-1]
    )
    fund = result["funds"][0]
    assert fund["status"] == "unavailable"
    assert fund["observations_total"] == 1
    assert fund["data_start"] == fund["data_end"] == days[0].isoformat()
    missing = compare_cleaned(
        [_entry("A", None), _entry("B", _flat(days))], "ALL", days[-1]
    )["funds"][0]
    assert missing["observations_total"] is None


def test_extreme_index_volatility_unavailable_not_inf():
    days = _dates(20)
    values = [1e-300] + [1.0] * 19
    a = _frame(list(zip(days, values)))
    result = compare_cleaned(
        [_entry("A", a, is_etf=True), _entry("B", _flat(days))], "ALL", days[-1]
    )
    assert result["funds"][0]["metrics"]["annualized_volatility"] is None
