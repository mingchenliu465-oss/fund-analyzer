from types import SimpleNamespace

import pytest

from models.portfolio_insights import MarketComparison
from services import market_service, portfolio_service as service


START = "2026-01-04"  # 周日
MID = "2026-01-09"
END = "2026-01-14"


def _snapshots(v0, v1, c0, c1):
    return [
        {"date": START, "total_value": v0, "total_cost": c0},
        {"date": END, "total_value": v1, "total_cost": c1},
    ]


def _lot(day, amount, fee=0, sold=None, proceeds=None):
    return {
        "buy_date": day, "buy_amount": amount, "fee": fee,
        "is_sold": sold is not None, "sell_date": sold, "sell_amount": proceeds,
    }


@pytest.mark.parametrize(
    "points, records, pct, net, count",
    [
        (_snapshots(100, 200, 100, 200), [_lot(START, 100), _lot(MID, 100)], 0, 100, 1),
        (_snapshots(200, 100, 200, 100), [_lot(START, 100, sold=MID, proceeds=100)], 0, -100, 1),
        (_snapshots(100, 115, 100, 100), [_lot(START, 100)], 15, 0, 0),
        (_snapshots(100, 210, 100, 200), [_lot(END, 100)], 10, 100, 1),
        (_snapshots(100, 0, 100, 0), [_lot(START, 100, sold=END, proceeds=110)], 10, -110, 1),
    ],
)
def test_modified_dietz(points, records, pct, net, count):
    result = service._calculate_portfolio_return(points, records)
    assert result["portfolio_return_pct"] == pct
    assert result["return_method"] == "modified_dietz"
    assert result["net_cash_flow"] == net
    assert result["cash_flow_count"] == count
    assert result["reason"] is None


def test_round_trip_uses_cost_for_reconciliation_and_actual_proceeds_for_return():
    # 10 天内第 2 天买入 98 + 2，第 7 天到账 120。该批次成本净变动为 0。
    # 收益率 = (110 - 100 + 20) / (100 + 100 × 0.8 - 120 × 0.3) = 20.8333…%
    lot = _lot("2026-01-06", 98, 2, "2026-01-11", 120)
    result = service._calculate_portfolio_return(_snapshots(100, 110, 100, 100), [lot])
    assert result["portfolio_return_pct"] == 20.83
    assert result["net_cash_flow"] == -20
    assert result["cash_flow_count"] == 2


def test_deleted_lot_fails_cost_reconciliation():
    result = service._calculate_portfolio_return(_snapshots(100, 200, 100, 200), [])
    assert result["portfolio_return_pct"] is None
    assert result["return_method"] is None
    assert "成本" in result["reason"] and "删除" in result["reason"]


def test_cost_tolerance_includes_exactly_five_cents():
    for cost, expected in [(100.05, 10), (99.95, 10), (100.06, None), (99.94, None)]:
        result = service._calculate_portfolio_return(_snapshots(100, 110, 100, cost), [])
        assert result["portfolio_return_pct"] == expected


@pytest.mark.parametrize("bad_lot", [
    _lot(START, 100, sold=MID),
    _lot(START, 100, sold="2027-01-01", proceeds=float("inf")),
    _lot(START, 100, sold=MID, proceeds=-1),
    dict(_lot(START, 100), is_sold=True, sell_amount=100),
    _lot("invalid", 10),
    _lot("2025-12-01", -1),
    _lot(START, float("nan")),
    _lot(START, 100, -1),
    _lot(START, 100, float("inf")),
])
def test_bad_lot_invalidates_even_apparently_out_of_period_flows(bad_lot):
    result = service._calculate_portfolio_return(_snapshots(100, 100, 100, 100), [bad_lot])
    assert result["portfolio_return_pct"] is None
    assert result["net_cash_flow"] is None
    assert result["reason"]


@pytest.mark.parametrize("points", [
    [], _snapshots(1, 2, 1, 1)[:1], _snapshots(1, 2, 1, 1)[:1] * 2,
    _snapshots(-1, 1, 1, 1), _snapshots(1, float("nan"), 1, 1),
    _snapshots(float("inf"), 1, 1, 1), _snapshots(1, 1, None, 1),
    _snapshots(1, 1, 1, float("inf")),
])
def test_invalid_snapshots(points):
    result = service._calculate_portfolio_return(points, [])
    assert result["portfolio_return_pct"] is None
    assert result["reason"]


def test_zero_denominator_preserves_known_flow():
    result = service._calculate_portfolio_return(_snapshots(0, 100, 0, 100), [_lot(END, 100)])
    assert result["portfolio_return_pct"] is None
    assert result["reason"]
    assert result["net_cash_flow"] == 100
    assert result["cash_flow_count"] == 1


def _index(monkeypatch, quotes, end=END):
    points = [SimpleNamespace(date=day, close=price) for day, price in quotes]
    monkeypatch.setattr(market_service, "index_kline", lambda code, period: points)
    return service._fetch_index_return("sh000300", START, end)


def test_index_uses_last_quote_on_or_before_each_snapshot(monkeypatch):
    result = _index(monkeypatch, [
        ("2026-01-13", 105), ("2026-01-02", 90), ("2026-01-15", 180),
        ("2026-01-02", 100), ("2026-01-05", 101), (END, float("nan")),
        (START, 0), ("2026-01-03", float("inf")),
    ])
    assert result["start_date"] == "2026-01-02" and result["end_date"] == "2026-01-13"
    assert result["return_pct"] == 5 and result["raw_return_pct"] == pytest.approx(5)


def test_index_ten_day_limit(monkeypatch):
    assert _index(monkeypatch, [("2025-12-25", 100), (END, 110)])["return_pct"] == 10
    assert _index(monkeypatch, [("2025-12-24", 100), (END, 110)]) is None
    assert _index(monkeypatch, [(START, 100), (MID, 101)], end="2026-01-20") is None
    assert _index(monkeypatch, [(MID, 100), (END, 110)]) is None
    # 末日后点不参与；10 天区间内只有首日一个指数观测，无法证明期间
    # 无交易（可能是行情停更），不得报 0%。
    assert _index(monkeypatch, [(START, 100), ("2026-01-15", 110)]) is None


def test_insights_compares_actual_snapshot_dates(monkeypatch):
    points = _snapshots(100, 215, 100, 200)
    monkeypatch.setattr(service, "_load_history_and_cash_flows", lambda period: (points, [_lot(MID, 100)]))
    monkeypatch.setattr(service, "portfolio_summary", lambda: {})
    monkeypatch.setattr(service, "attribution", lambda: {})
    monkeypatch.setattr(service, "_build_overlap_pairs", lambda values: ("unavailable", [], {}))

    def fetch(code, start_date, end_date):
        assert (start_date, end_date) == (START, END)
        return {"start_date": "2026-01-02", "end_date": END, "return_pct": 3.25}

    monkeypatch.setattr(service, "_fetch_index_return", fetch)
    result = service.insights("1M")
    item = MarketComparison(**result["market_comparison"][0])
    assert item.available and item.reason is None
    assert (item.portfolio_start_date, item.portfolio_end_date) == (START, END)
    assert (item.index_start_date, item.index_end_date) == ("2026-01-02", END)
    assert item.return_method == "modified_dietz"
    assert (item.net_cash_flow, item.cash_flow_count) == (100, 1)
    assert item.portfolio_return_pct == 10
    assert item.relative_return_pct == 6.75
    assert result["history"]["points"][-1]["day_change"] == 115

    points[-1]["total_cost"] = 100
    unavailable = service.insights("1M")["market_comparison"][0]
    assert not unavailable["available"] and "成本" in unavailable["reason"]
    assert unavailable["relative_return_pct"] is None


def test_early_liquidation_tiny_denominator_is_unavailable():
    # D1 清仓到账 110，末快照在 D10 且资产为 0：Dietz 分母趋近于零，
    # 原实现会给出 1000%，必须判不可用而不是输出放大数字。
    lot = _lot(START, 100, sold="2026-01-05", proceeds=110)
    result = service._calculate_portfolio_return(_snapshots(100, 0, 100, 0), [lot])
    assert result["portfolio_return_pct"] is None
    assert "加权本金" in result["reason"]


def test_backfilled_lot_created_after_end_snapshot_is_unavailable():
    lot = dict(_lot(MID, 100), created_at="2026-01-20 10:00:00")
    result = service._calculate_portfolio_return(_snapshots(100, 200, 100, 200), [lot])
    assert result["portfolio_return_pct"] is None
    assert "补录" in result["reason"]


def test_backfilled_pre_start_buy_created_in_interval_is_unavailable():
    lot = dict(_lot("2026-01-02", 100), created_at="2026-01-09 10:00:00")
    result = service._calculate_portfolio_return(_snapshots(100, 200, 100, 200), [lot])
    assert result["portfolio_return_pct"] is None
    assert "补录" in result["reason"]


def test_negative_snapshot_cost_and_bad_sold_state_are_unavailable():
    assert service._calculate_portfolio_return(_snapshots(100, 110, -100, -100), [])["portfolio_return_pct"] is None
    bad = dict(_lot(START, 100), is_sold="0")
    assert service._calculate_portfolio_return(_snapshots(100, 110, 100, 100), [bad])["portfolio_return_pct"] is None
    inconsistent = dict(_lot(START, 100), sell_date=MID, sell_amount=100)
    assert service._calculate_portfolio_return(_snapshots(100, 110, 100, 100), [inconsistent])["portfolio_return_pct"] is None


def test_reconciliation_failure_nulls_net_cash_flow():
    result = service._calculate_portfolio_return(_snapshots(100, 200, 100, 200), [])
    assert result["portfolio_return_pct"] is None
    assert result["net_cash_flow"] is None
    assert result["cash_flow_count"] is None


def test_index_invalid_duplicate_does_not_overwrite_valid_close(monkeypatch):
    result = _index(monkeypatch, [
        ("2026-01-02", 100), (END, 121), (END, float("nan")),
    ])
    assert result["start_date"] == "2026-01-02" and result["end_date"] == END
    assert result["return_pct"] == 21 and result["raw_return_pct"] == pytest.approx(21)


def test_index_weekend_both_ends_same_trading_day_is_zero(monkeypatch):
    points = [SimpleNamespace(date="2026-01-09", close=100)]
    monkeypatch.setattr(market_service, "index_kline", lambda code, period: points)
    result = service._fetch_index_return("sh000300", "2026-01-10", "2026-01-11")
    assert result == {"start_date": "2026-01-09", "end_date": "2026-01-09", "return_pct": 0, "raw_return_pct": 0.0}


def test_deleted_round_trip_caught_by_intermediate_snapshot():
    # 首末成本相抵，但中间快照成本翻倍证明区间内有买入记录缺失。
    points = [
        {"date": START, "total_value": 100, "total_cost": 100},
        {"date": MID, "total_value": 200, "total_cost": 200},
        {"date": END, "total_value": 100, "total_cost": 100},
    ]
    result = service._calculate_portfolio_return(points, [_lot(START, 100)])
    assert result["portfolio_return_pct"] is None
    assert result["net_cash_flow"] is None
    assert "中间快照" in result["reason"]


def test_missing_end_value_does_not_leak_zero_cash_flow():
    points = _snapshots(100, None, 100, 200)
    result = service._calculate_portfolio_return(points, [_lot(START, 100)])
    assert result["portfolio_return_pct"] is None
    assert result["net_cash_flow"] is None
    assert result["cash_flow_count"] is None


def test_backfilled_completed_before_start_does_not_block():
    lot = dict(
        _lot("2025-10-01", 100, sold="2025-11-01", proceeds=110),
        created_at=f"{MID} 10:00:00",
    )
    result = service._calculate_portfolio_return(
        _snapshots(100, 110, 100, 100), [_lot(START, 100), lot]
    )
    assert result["portfolio_return_pct"] == 10
    assert result["net_cash_flow"] == 0


def test_large_buy_on_last_day_is_not_mistaken_for_liquidation():
    points = [
        {"date": "2026-01-01", "total_value": 100, "total_cost": 100},
        {"date": "2026-01-31", "total_value": 10110, "total_cost": 10100},
    ]
    lots = [_lot("2026-01-01", 100), _lot("2026-01-31", 10000)]
    result = service._calculate_portfolio_return(points, lots)
    assert result["portfolio_return_pct"] == 10
    assert result["reason"] is None


def test_records_unavailable_reason_not_masked_by_snapshot_count():
    result = service._calculate_portfolio_return([], None)
    assert "交易记录" in result["reason"]


def test_index_stale_feed_before_interval_is_unavailable(monkeypatch):
    # 指数只到周五，组合区间为下周一至周五：不得报 0%。
    points = [SimpleNamespace(date="2026-01-09", close=100)]
    monkeypatch.setattr(market_service, "index_kline", lambda code, period: points)
    assert service._fetch_index_return("sh000300", "2026-01-12", "2026-01-16") is None
