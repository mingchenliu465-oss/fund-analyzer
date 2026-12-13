"""组合实验室的手算样本、共同观测口径与请求校验。"""
from datetime import date
from math import sqrt
from types import SimpleNamespace

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from main import app
from services import comparison_service, fund_service
from services.portfolio_lab_service import simulate_cleaned

URL = "/api/portfolio-lab/simulate"
ITEMS = [{"code": "110022", "weight": 0.6}, {"code": "161725", "weight": 0.4}]


@pytest.fixture(autouse=True)
def _fixed_calendar(monkeypatch):
    monkeypatch.setattr(fund_service, "_CACHE", {})


def _entry(code, values, dates=None, **metadata):
    if dates is None:
        dates = pd.date_range("2024-01-01", periods=len(values))
    return {
        "code": code,
        "frame": pd.DataFrame({"净值日期": pd.to_datetime(dates), "总收益指数": values}),
        "duplicates_removed": 0,
        "invalid_rows_removed": 0,
        **metadata,
    }


def _run(entries, weights, rebalance="none", amount=100000):
    return simulate_cleaned(entries, weights, "ALL", date(2024, 12, 31), rebalance, amount, min_common=2)


def test_single_fund_matches_total_return_even_with_two_observations():
    result = _run([_entry("A", [200, 160])], [1.0])
    fund, = result["funds"]
    metrics = result["metrics"]
    assert result["status"] == "ok" and "generated_at" not in result
    assert metrics["total_return"] == fund["contribution"] == fund["standalone_total_return"] == -0.2
    assert metrics["volatility_sample_count"] == 1 and metrics["annualized_volatility"] is None
    assert metrics["max_drawdown"] == -0.2
    assert metrics["max_drawdown_peak_date"] == "2024-01-01"
    assert metrics["max_drawdown_trough_date"] == "2024-01-02"
    assert _run([_entry("A", [1, 10])], [1])["metrics"]["annualized_return"] is None


def test_shares_drift_and_contributions_without_rebalancing():
    result = _run([_entry("A", [100, 110, 121]), _entry("B", [100, 90, 99])], [0.5, 0.5])
    assert [p["value"] for p in result["series"]] == [100000, 100000, 110000]
    assert [p["normalized"] for p in result["series"]] == [100, 100, 110]
    assert result["rebalance_dates"] == []
    metrics = result["metrics"]
    assert (metrics["start_value"], metrics["end_value"]) == (100000, 110000)
    assert metrics["total_return"] == 0.1
    assert metrics["annualized_volatility"] == pytest.approx(sqrt(0.005 * 252))
    assert metrics["max_drawdown"] == 0 and metrics["max_drawdown_peak_date"] is None
    a, b = result["funds"]
    assert [a["contribution"], b["contribution"]] == [0.105, -0.005]
    assert [a["standalone_total_return"], b["standalone_total_return"]] == [0.21, -0.01]
    assert a["target_weight"] == a["start_weight"] == 0.5
    assert a["end_weight"] == 60500 / 110000 and a["end_value"] == 60500
    assert result["correlation"]["matrix"] == [[None, None], [None, None]]


def test_monthly_rebalance_uses_close_then_starts_new_segment():
    days = ["2024-01-31", "2024-02-02", "2024-02-05"]
    entries = [_entry("A", [100, 140, 154], days), _entry("B", [100, 80, 72], days)]
    result = _run(entries, [0.5, 0.5], "monthly")
    assert result["rebalance_dates"] == ["2024-02-02"]
    # 调仓前 70000 + 40000，调仓后各 55000，下一步两只分别涨跌 10%。
    assert [p["value"] for p in result["series"]] == [100000, 110000, 110000]
    assert _run(entries, [0.5, 0.5])["metrics"]["end_value"] == 113000
    assert [p["date"] for p in result["weight_snapshots"]] == days
    assert result["weight_snapshots"][1]["weights"]["A"] == pytest.approx(7 / 11)
    assert result["weight_snapshots"][2]["weights"] == {"A": 0.55, "B": 0.45}
    contributions = [fund["contribution"] for fund in result["funds"]]
    assert contributions == [0.255, -0.155]
    assert sum(contributions) == pytest.approx(result["metrics"]["total_return"], abs=1e-6)


@pytest.mark.parametrize("mode,expected", [
    ("monthly", ["2023-11-06", "2024-01-05", "2024-04-03"]),
    ("quarterly", ["2024-01-05", "2024-04-03"]),
    ("yearly", ["2024-01-05"]),
])
def test_period_boundaries_and_last_day_rebalancing(mode, expected):
    dates = ["2023-10-30", "2023-11-06", "2024-01-05", "2024-01-09", "2024-04-03"]
    entries = [_entry("A", [80, 95, 120, 99, 105], dates), _entry("B", [50, 42, 39, 46, 47], dates)]
    result = _run(entries, [0.6, 0.4], mode)
    assert result["rebalance_dates"] == expected
    a, b = result["funds"]
    assert a["contribution"] + b["contribution"] == pytest.approx(result["metrics"]["total_return"], abs=1e-6)
    if expected[-1] == dates[-1]:
        assert result["weight_snapshots"][-1]["weights"]["A"] != 0.6
        assert [a["end_weight"], b["end_weight"]] == [0.6, 0.4]
        assert a["end_value"] == pytest.approx(result["metrics"]["end_value"] * 0.6, abs=0.01)


def test_identical_histories_do_not_create_diversification_return():
    entries = [_entry(code, [100, 105, 98, 118]) for code in ("A", "B")]
    result = _run(entries, [0.3, 0.7])
    assert result["metrics"]["total_return"] == 0.18
    assert result["correlation"] == {
        "codes": ["A", "B"],
        "matrix": [[1.0, 1.0], [1.0, 1.0]],
        "sample_counts": [[3, 3], [3, 3]],
    }


def test_constant_index_has_zero_contribution_and_undefined_correlation():
    result = _run([_entry("A", [100] * 4), _entry("B", [80, 100, 90, 110])], [0.2, 0.8])
    assert result["correlation"]["matrix"] == [[None, None], [None, 1.0]]
    assert result["correlation"]["sample_counts"] == [[3, 3], [3, 3]]
    assert result["funds"][0]["contribution"] == 0


def test_constant_daily_growth_is_not_correlated_roundoff_noise():
    a = _entry("A", [100, 110, 121, 133.1])
    b = _entry("B", [100, 105, 100, 105])
    corr = _run([a, b], [0.5, 0.5])["correlation"]
    assert corr["sample_counts"] == [[3, 3], [3, 3]]
    assert corr["matrix"] == [[None, None], [None, 1.0]]


def test_extreme_ratios_do_not_produce_infinite_json_or_spurious_zero_correlation():
    a = _entry("A", [1e-300, 1, 1, 1])
    b = _entry("B", [1, 2, 2, 2])
    result = _run([a, b], [0.5, 0.5])
    assert result["metrics"]["annualized_return"] is None
    # 缩放后中间平方不溢出：可表示的极大波动率如实返回，不误报为空。
    assert result["metrics"]["annualized_volatility"] == pytest.approx(5e299 * sqrt(84), rel=1e-6)
    assert result["correlation"]["matrix"] == [[1, 1], [1, 1]]
    large = _entry("A", [1e-300, 1e7, 1e7, 1e7])
    overflow = _run([large, b], [0.5, 0.5], amount=0.01)
    assert overflow["status"] == "not_comparable" and "溢出" in overflow["reason"]
    assert overflow["series"] == [] and overflow["metrics"] is None


def test_daily_samples_exclude_union_of_gaps_even_without_calendar():
    days = pd.date_range("2024-01-01", periods=8)
    # A 独有第 2 日，B 独有第 5 日。剩余三个单日步进均为 +10%、-10%、0%。
    a = _entry("A", [100, 120, 200, 220, 110, 99, 99], days.delete(4))
    b = _entry("B", [100, 100, 110, 120, 220, 198, 198], days.delete(1))
    result = _run([a, b], [0.5, 0.5])
    assert result["common_observations"] == 6
    assert [f["dropped_by_intersection"] for f in result["funds"]] == [1, 1]
    assert result["metrics"]["volatility_sample_count"] == 3
    assert result["metrics"]["annualized_volatility"] == pytest.approx(0.1 * sqrt(252))
    assert result["correlation"]["sample_counts"] == [[3, 3], [3, 3]]
    assert result["correlation"]["matrix"][0][1] == 1.0
    assert result["metrics"]["total_return"] == 0.485


def test_years_link_to_previous_close_and_sparse_values_are_not_daily():
    days = ["2022-10-01", "2022-12-26", "2023-01-06", "2023-12-30", "2024-01-04", "2024-03-30"]
    result = _run([_entry("A", [100, 110, 130, 121, 120, 108.9], days)], [1])
    assert [row["return"] for row in result["yearly"]] == [0.1, 0.1, -0.1]
    assert [row["partial"] for row in result["yearly"]] == [True, False, True]
    assert result["yearly"][1] == {
        "year": 2023, "return": 0.1, "base_date": days[1],
        "start_date": days[2], "end_date": days[3], "partial": False,
    }
    span = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days
    assert result["metrics"]["annualized_return"] == round(1.089 ** (365.25 / span) - 1, 4)
    assert result["metrics"]["volatility_sample_count"] < 2
    assert result["metrics"]["annualized_volatility"] is None
    assert result["correlation"]["matrix"] == [[None]]


def test_drawdown_and_dates_come_from_deepest_episode():
    result = _run([_entry("A", [100, 90, 100, 85, 100, 100, 70, 70, 100, 80])], [1])
    episodes = result["drawdown_episodes"]
    metrics = result["metrics"]
    assert [e["max_drawdown"] for e in episodes] == [-0.3, -0.2, -0.15]
    assert metrics["max_drawdown"] == episodes[0]["max_drawdown"]
    assert metrics["max_drawdown_peak_date"] == episodes[0]["peak_date"] == "2024-01-06"
    assert metrics["max_drawdown_trough_date"] == episodes[0]["trough_date"] == "2024-01-07"


def test_insufficient_intersection_keeps_range_and_cleaning_metadata():
    days = pd.date_range("2024-01-01 15:00", periods=33)
    a = _entry("A", [10] * 33, days, duplicates_removed=3, invalid_rows_removed=2, nav_status="stale")
    b = _entry("B", [20] * 3, days[-3:].normalize())
    result = simulate_cleaned([a, b], [0.5, 0.5], "1M", date(2024, 2, 1), "none", 100000)
    assert result["status"] == "not_comparable" and result["metrics"] is None
    assert result["common_observations"] == 2 and result["min_common_observations"] == 20
    assert "2，至少需要 20" in result["reason"]
    assert result["requested_start_date"] == "2024-01-02"
    assert result["common_start_date"] == "2024-01-31"
    assert result["common_end_date"] == "2024-02-01"
    first = result["funds"][0]
    assert first["data_start"] == "2024-01-01" and first["data_end"] == "2024-02-02"
    assert first["observations_total"] == 33 and first["observations_in_range"] == 31
    assert first["observations_common"] == 2 and first["dropped_by_intersection"] == 29
    assert first["duplicates_removed"] == 3 and first["invalid_rows_removed"] == 2
    assert first["nav_status"] == "stale" and first["contribution"] is None


def test_unavailable_funds_block_the_entire_simulation_and_report_each_reason():
    entries = [_entry(code, [100] * 25) for code in ("A", "B")]
    entries.extend([
        {"code": "000003", "frame": None, "unavailable_reason": "净值数据获取失败"},
        _entry("000004", [10]),
    ])
    result = _run(entries, [0.25] * 4)
    assert result["status"] == "not_comparable"
    assert "000003：净值数据获取失败" in result["reason"] and "000004：有效净值观测不足" in result["reason"]
    assert result["metrics"] is result["correlation"] is None
    assert result["series"] == [] and result["common_observations"] is None  # 未执行交集，未计算不是 0
    assert result["funds"][2]["observations_total"] is None
    assert result["funds"][3]["observations_total"] == 1
    # 取数失败时区间内观测数未知（None 不是 0）；单观测基金如实报 1；
    # 未执行交集前共同/剔除数未计算，不能把其他基金报成全部被剔除。
    assert [f["observations_in_range"] for f in result["funds"]] == [25, 25, None, 1]
    assert all(f["observations_common"] is None and f["dropped_by_intersection"] is None
               for f in result["funds"])
    assert all(f["contribution"] is None for f in result["funds"])


def test_no_observations_in_requested_range_does_not_drop_a_fund():
    a = _entry("A", [1, 2], ["2023-01-01", "2023-01-02"])
    b = _entry("B", [1, 2], ["2024-01-01", "2024-01-02"])
    result = simulate_cleaned([a, b], [0.5, 0.5], "1M", date(2024, 1, 3), "none", 100000)
    assert result["status"] == "not_comparable" and "共同观测数为 0" in result["reason"]
    assert result["common_start_date"] is result["common_end_date"] is None
    assert [f["observations_in_range"] for f in result["funds"]] == [0, 2]


@pytest.mark.parametrize("changes,reason", [
    ({"items": ITEMS[:1]}, "2-6"),
    ({"items": ITEMS * 4}, "2-6"),
    ({"items": [ITEMS[0], ITEMS[0]]}, "重复"),
    ({"items": [ITEMS[0], {"code": "12345a", "weight": 0.4}]}, "6 位数字"),
    ({"items": [ITEMS[0], {"code": 123456, "weight": 0.4}]}, "6 位数字"),
    ({"items": [ITEMS[0], {"code": "000002", "weight": 0.3}]}, "合计为 0.9"),
    ({"items": [ITEMS[0], {"code": "000002", "weight": 0.4011}]}, "合计为 1.0011"),
    ({"items": [ITEMS[0], {"code": "000002", "weight": 0}]}, "权重"),
    ({"items": [ITEMS[0], {"code": "000002", "weight": -0.1}]}, "权重"),
    ({"items": [ITEMS[0], {"code": "000002", "weight": True}]}, "权重"),
    ({"hypothetical_amount": 0}, "假设金额"),
    ({"hypothetical_amount": -1}, "假设金额"),
    ({"hypothetical_amount": 1_000_000_001}, "假设金额"),
    ({"hypothetical_amount": None}, "假设金额"),
    ({"range": "2Y"}, "区间"),
    ({"rebalance": "weekly"}, "再平衡"),
    ({"min_common": 2}, "不支持的参数"),
])
def test_api_rejects_invalid_parameters_before_loading(monkeypatch, changes, reason):
    monkeypatch.setattr(fund_service, "list_all", lambda: pytest.fail("校验失败时不应取数"))
    response = TestClient(app).post(URL, json={"items": ITEMS, **changes})
    assert response.status_code == 422
    assert reason in response.json()["detail"]


@pytest.mark.parametrize("raw,reason", [
    ("{", "JSON"),
    ("{}", "items"),
    ('{"items":[{"code":"000001","weight":NaN},{"code":"000002","weight":0.5}]}', "权重"),
    ('{"items":[{"code":"000001","weight":0.5},{"code":"000002","weight":0.5}],'
     '"hypothetical_amount":1e999}', "假设金额"),
])
def test_invalid_json_and_nonfinite_inputs_return_chinese_errors(raw, reason):
    response = TestClient(app).post(URL, content=raw, headers={"content-type": "application/json"})
    assert response.status_code == 422
    assert reason in response.json()["detail"]


@pytest.mark.parametrize("second,balance", [(0.399, 100), (0.401, -100)])
def test_tolerance_preserves_user_weights_and_no_artificial_rebalance_gain(second, balance):
    entries = [_entry(code, [100] * 3, ["2024-01-31", "2024-02-01", "2024-03-01"]) for code in ("A", "B")]
    result = _run(entries, [0.6, second], "monthly")
    assert result["funds"][1]["target_weight"] == result["funds"][1]["end_weight"] == second
    assert result["metrics"]["start_balance"] == result["metrics"]["end_balance"] == balance
    assert result["metrics"]["total_return"] == 0
    assert [p["value"] for p in result["series"]] == [100000] * 3


def test_api_defaults_and_fixed_minimum(monkeypatch):
    days = pd.bdate_range(end=date.today(), periods=19)
    monkeypatch.setattr(fund_service, "list_all", lambda: [])
    monkeypatch.setattr(comparison_service, "_load_entry", lambda code, name: _entry(code, [100] * 19, days))
    response = TestClient(app).post(URL, json={"items": ITEMS})
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "not_comparable" and result["metrics"] is None
    assert result["requested_range"] == "3Y" and result["rebalance"] == "none"
    assert result["hypothetical_amount"] == 100000 and result["generated_at"]
    assert result["common_observations"] == 19 and result["min_common_observations"] == 20
    assert "19" in result["reason"] and "20" in result["reason"]


def test_one_missing_nav_blocks_api_even_when_other_funds_have_enough_data(monkeypatch):
    def load(code, name):
        if code == "000003":
            return {"code": code, "frame": None, "unavailable_reason": "净值数据获取失败"}
        return _entry(code, [100] * 20)

    monkeypatch.setattr(fund_service, "list_all", lambda: [])
    monkeypatch.setattr(comparison_service, "_load_entry", load)
    items = [{"code": code, "weight": weight} for code, weight in zip(("000001", "000002", "000003"), (0.4, 0.3, 0.3))]
    response = TestClient(app).post(URL, json={"items": items, "range": "ALL"})
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "not_comparable" and "000003：净值数据获取失败" in result["reason"]
    assert result["metrics"] is None and result["series"] == []


def test_api_full_history_index_survives_intersection_excluding_dividend(monkeypatch):
    days = pd.bdate_range("2024-01-01", periods=21)
    # 第 20 天 A 每份分红 0.25，B 当天无观测。A 第 21 天实际跌 18%，合计跌 10.8%。
    raw = pd.DataFrame({
        "净值日期": days,
        "单位净值": [1.25] * 19 + [1, 0.82],
        "累计净值": [1.25] * 20 + [1.07],
    })
    other = pd.DataFrame({"净值日期": days.delete(19), "单位净值": 1.0, "累计净值": 1.0})
    monkeypatch.setattr(fund_service, "list_all", lambda: [SimpleNamespace(code="110022", name="A")])
    monkeypatch.setattr(fund_service, "nav_history", lambda code: raw if code == "110022" else other)
    monkeypatch.setattr(fund_service, "_is_etf_code", lambda code: False)
    monkeypatch.setattr(fund_service, "nav_data_status", lambda day: "stale")
    response = TestClient(app).post(URL, json={"items": ITEMS, "range": "ALL", "hypothetical_amount": 50000})
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "ok" and result["reason"] is None
    assert result["generated_at"] and result["requested_start_date"] is None
    assert result["common_observations"] == 20
    assert result["metrics"]["volatility_sample_count"] == 18
    assert result["metrics"]["annualized_volatility"] == 0
    assert result["metrics"]["total_return"] == result["metrics"]["max_drawdown"] == -0.108
    assert result["series"][-1] == {"date": "2024-01-29", "value": 44600, "normalized": 89.2}
    a, b = result["funds"]
    assert a["name"] == "A" and b["name"] is None
    assert a["nav_status"] == "stale" and a["dropped_by_intersection"] == 1
    assert a["standalone_total_return"] == -0.18 and a["contribution"] == -0.108
    definitions = "".join(result["definitions"])
    for concept in ("分红再投资", "假设金额", "申赎限制", "不构成买卖建议", "不预测未来"):
        assert concept in definitions


def test_yearly_return_not_fabricated_across_missing_year_end():
    days = ["2022-06-01", "2023-01-03", "2023-12-29", "2024-12-30"]
    result = _run([_entry("A", [100, 150, 150, 165], days)], [1])
    # 2022 年末次观测在 6 月：2023 年收益跨约 18 个月缺口，置空不冒充年度收益。
    assert result["yearly"][1]["return"] is None and result["yearly"][1]["base_date"] is None
    assert result["yearly"][1]["partial"] is False
    assert result["yearly"][2]["return"] == 0.1 and result["yearly"][2]["base_date"] == "2023-12-29"


def test_contributions_survive_extreme_round_trip_without_cancellation():
    days = ["2024-01-31", "2024-02-01", "2024-02-02"]
    entries = [_entry(code, [1, 2**60, 2], days) for code in ("A", "B")]
    result = _run(entries, [0.5, 0.5], "monthly", amount=1)
    assert result["metrics"]["total_return"] == 1
    assert [f["contribution"] for f in result["funds"]] == [0.5, 0.5]


def test_daily_return_overflow_nulls_volatility_and_correlation():
    entries = [_entry(code, [1, 1e-310, 1, 1, 1]) for code in ("A", "B")]
    result = _run(entries, [0.5, 0.5])
    assert result["status"] == "ok"
    # 反弹步进收益溢出为 inf：不删样本后给出有限波动率/相关性。
    assert result["metrics"]["annualized_volatility"] is None
    assert result["correlation"]["matrix"] == [[None, None], [None, None]]


def test_tiny_amount_and_share_underflow_are_rejected_honestly():
    entries = [_entry(code, [100, 200]) for code in ("A", "B")]
    with pytest.raises(ValueError, match="0.01"):
        _run(entries, [0.5, 0.5], amount=5e-324)
    assert _run(entries, [0.5, 0.5], amount=0.01)["metrics"]["total_return"] == 1
    # 极小权重对应的份额下溢为 0 时不能把组合算成现金。
    skewed = [_entry("A", [1e30, 2e30]), _entry("B", [100, 100])]
    result = _run(skewed, [1e-300, 1.0])
    assert result["status"] == "not_comparable" and "下溢" in result["reason"]


def test_bad_index_values_report_unavailable_not_crash():
    bad = _entry("A", [100, "bad", 110])
    result = _run([bad, _entry("B", [100, 101, 102])], [0.5, 0.5])
    assert result["status"] == "not_comparable" and "结构异常" in result["reason"]


def test_api_internal_value_error_is_not_mislabeled_as_bad_input(monkeypatch):
    monkeypatch.setattr(fund_service, "list_all", lambda: [])
    def boom(code, name):
        raise ValueError("内部细节不应回显")
    monkeypatch.setattr(comparison_service, "_load_entry", boom)
    response = TestClient(app, raise_server_exceptions=False).post(URL, json={"items": ITEMS})
    assert response.status_code == 500
    assert "内部细节" not in response.text


def test_subnormal_position_value_is_rejected_not_rebalanced_into_fake_return():
    days = ["2024-01-31", "2024-02-01", "2024-03-01"]
    entries = [_entry(code, [1, 1.5e-323, 1], days) for code in ("A", "B")]
    result = _run(entries, [0.5, 0.5], "monthly", amount=1)
    assert result["status"] == "not_comparable" and "下溢" in result["reason"]
