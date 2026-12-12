from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from services import portfolio_service


@pytest.mark.parametrize(
    ("codes", "status", "unavailable_count"),
    [
        ([], "empty", 0),
        (["A"], "complete", 0),
        (["A", "B"], "partial", 1),
        (["B", "C"], "unavailable", 2),
    ],
)
def test_attribution_counts_unavailable_holdings(monkeypatch, codes, status, unavailable_count):
    holdings = [
        SimpleNamespace(fund_code=code, fund_name=f"基金 {code}", fund_type="股票型",
                        shares=100.0, buy_nav=1.0, buy_date="2020-01-01",
                        is_sold=False, sell_date=None, sell_amount=None)
        for code in codes
    ]
    today = date.today()
    monkeypatch.setattr(portfolio_service, "list_holdings", lambda include_sold: holdings)
    monkeypatch.setattr(portfolio_service.fund_service, "_load_fund_list", lambda: [])
    monkeypatch.setattr(
        portfolio_service, "_nav_change_detail_ex",
        lambda code: (
            ({"unit_nav": 1.01, "prev_unit_nav": 1.0, "change_pct": 1.0,
              "nav_date": today, "prev_nav_date": today - timedelta(days=1),
              "series": [(today - timedelta(days=1), 1.0, 1.0), (today, 1.01, 1.01)]}, "ok")
            if code == "A" else (None, "missing")
        ),
    )

    summary = portfolio_service.attribution()["summary"]

    assert summary["status"] == status
    assert summary["unavailable_count"] == unavailable_count


def test_insights_explains_return_and_marks_missing_market_data(monkeypatch):
    monkeypatch.setattr(portfolio_service, "portfolio_summary", lambda: object())
    monkeypatch.setattr(
        portfolio_service,
        "attribution",
        lambda: {
            "today_return": 12.5,
            "today_return_pct": 0.42,
            "contributions": [
                {
                    "fund_code": "A",
                    "fund_name": "基金 A",
                    "fund_type": "股票型",
                    "current_value": 1000.0,
                    "change_pct": 1.2,
                    "contribution": 12.5,
                    "contribution_rate": 1.0,
                    "nav_stale": False,
                }
            ],
        },
    )
    monkeypatch.setattr(
        portfolio_service,
        "_load_history_and_cash_flows",
        lambda period: (
            [
                {"date": "2026-09-11", "total_value": 990, "total_cost": 1000, "profit": -10},
                {"date": "2026-09-12", "total_value": 1000, "total_cost": 1000, "profit": 0},
            ],
            [],
        ),
    )
    monkeypatch.setattr(portfolio_service, "_build_overlap_pairs", lambda values: ("unavailable", [], {}))
    monkeypatch.setattr(portfolio_service, "_fetch_index_return", lambda code, start_date, end_date: None)

    result = portfolio_service.insights("1M")

    assert result["headline"]["today_return"] == 12.5
    assert result["headline"]["data_status"] == "partial"
    assert result["return_explanation"]["top_gainers"][0]["fund_code"] == "A"
    assert result["risk"]["concentration_level"] == "高"
    assert result["risk"]["overlap_status"] == "unavailable"
    assert len(result["market_comparison"]) == 4
    assert all(not item["available"] for item in result["market_comparison"])
    assert all(item["portfolio_return_pct"] == 1.01 for item in result["market_comparison"])
    assert all(item["return_method"] == "modified_dietz" for item in result["market_comparison"])
    assert all("指数" in item["reason"] for item in result["market_comparison"])
    assert result["history"]["trend"] == "上升"


def _insights_with_attribution(monkeypatch, attribution_result, *, index_return=None):
    monkeypatch.setattr(portfolio_service, "portfolio_summary", lambda: object())
    monkeypatch.setattr(portfolio_service, "attribution", lambda: attribution_result)
    points = [
        {"date": f"2026-09-{day:02d}", "total_value": 1000 + day, "total_cost": 1000, "profit": day}
        for day in range(1, 7)
    ]
    monkeypatch.setattr(portfolio_service, "_load_history_and_cash_flows", lambda period: (points, []))
    monkeypatch.setattr(portfolio_service, "_build_overlap_pairs", lambda values: ("unavailable", [], {}))

    def fetch_index_return(code, start_date, end_date):
        if index_return is None:
            return None
        return {"start_date": start_date, "end_date": end_date, "return_pct": index_return}

    monkeypatch.setattr(portfolio_service, "_fetch_index_return", fetch_index_return)
    return portfolio_service.insights("1M")


def test_insights_all_nav_unavailable(monkeypatch):
    result = _insights_with_attribution(
        monkeypatch,
        {
            "today_return": None,
            "today_return_pct": None,
            "contributions": [],
            "summary": {"status": "unavailable", "unavailable_count": 2},
        },
    )

    headline = result["headline"]
    assert result["data_status"] == headline["data_status"] == "unavailable"
    assert headline["today_return"] is None
    assert headline["today_return_pct"] is None
    assert "暂无持仓" not in headline["sentence"]
    assert "净值不可用" in headline["sentence"]
    assert "未计算今日收益" in headline["sentence"]
    assert result["return_explanation"]["stale_count"] == 2
    assert result["risk"]["concentration_level"] == "不可用"
    assert any("净值不可用" in note and "配置" in note and "集中度" in note for note in result["risk"]["notes"])
    facts = {item["key"]: item["value"] for item in result["review_context"]}
    assert facts["today_return"] == facts["today_return_pct"] == "不可用"


def test_insights_partial_nav_with_ready_history_and_market(monkeypatch):
    result = _insights_with_attribution(
        monkeypatch,
        {
            "today_return": 12.5,
            "today_return_pct": 0.42,
            "contributions": [
                {
                    "fund_code": "A",
                    "fund_name": "基金 A",
                    "fund_type": "股票型",
                    "current_value": 1000.0,
                    "contribution": 12.5,
                    "nav_stale": False,
                }
            ],
            "summary": {"status": "partial", "unavailable_count": 1},
        },
        index_return=0.5,
    )

    assert result["history"]["data_sufficiency"] == "ready"
    assert any(item["available"] for item in result["market_comparison"])
    headline = result["headline"]
    assert result["data_status"] == headline["data_status"] == "partial"
    assert result["return_explanation"]["stale_count"] == 1
    assert headline["today_return"] == 12.5
    assert headline["today_return_pct"] == 0.42
    assert "上涨" in headline["sentence"]
    assert "部分持仓净值不可用" in headline["sentence"]
    assert "未计入" in headline["sentence"]
    assert any("仅覆盖净值可用" in note for note in result["risk"]["notes"])


def test_insights_empty_portfolio(monkeypatch):
    result = _insights_with_attribution(
        monkeypatch,
        {
            "today_return": 0.0,
            "today_return_pct": 0.0,
            "contributions": [],
            "summary": {"status": "empty", "unavailable_count": 0},
        },
    )

    headline = result["headline"]
    assert result["data_status"] == headline["data_status"] == "empty"
    assert "暂无持仓" in headline["sentence"]
    assert headline["today_return"] == headline["today_return_pct"] == 0.0
    assert result["return_explanation"]["stale_count"] == 0


def test_insights_preserves_missing_returns_without_summary(monkeypatch):
    result = _insights_with_attribution(
        monkeypatch,
        {"today_return": None, "today_return_pct": None, "contributions": []},
    )

    assert result["data_status"] == "empty"
    assert result["headline"]["today_return"] is None
    assert result["headline"]["today_return_pct"] is None


def test_history_marks_large_change_after_enough_snapshots():
    points = [
        {"date": f"2026-09-{day:02d}", "total_value": value, "profit": 0}
        for day, value in ((1, 1000), (2, 1002), (3, 1001), (4, 1003), (5, 1002), (6, 1500))
    ]

    result = portfolio_service._build_history_insight(points)

    assert result["data_sufficiency"] == "ready"
    assert result["anomaly_detected"] is True
    assert result["anomaly_date"] == "2026-09-06"


def test_insights_sold_only_portfolio_copy(monkeypatch):
    """纯已卖组合不是空组合：不得误报"还没有组合数据，去录入"。"""
    result = _insights_with_attribution(
        monkeypatch,
        {
            "today_return": 0.0,
            "today_return_pct": 0.0,
            "contributions": [],
            "summary": {"status": "empty", "unavailable_count": 0,
                        "excluded_count": 1, "sold_only": True},
        },
    )
    assert result["data_status"] == "sold_only"
    assert "无持有仓位" in result["headline"]["sentence"]
    assert "暂无持仓" not in result["headline"]["sentence"]
    assert result["risk"]["concentration_level"] == "无持仓"
    assert any("不计算资产配置" in note for note in result["risk"]["notes"])
    assert not any("季报" in note for note in result["risk"]["notes"])


def test_insights_sold_only_realized_return(monkeypatch):
    result = _insights_with_attribution(
        monkeypatch,
        {
            "today_return": 35.0,
            "today_return_pct": 3.5,
            "contributions": [
                {"fund_code": "A", "fund_name": "基金 A", "fund_type": "股票型",
                 "current_value": 0.0, "contribution": 35.0, "nav_stale": False}
            ],
            "summary": {"status": "complete", "unavailable_count": 0,
                        "sold_only": True},
        },
    )
    assert result["data_status"] == "sold_only"
    assert "已实现收益" in result["headline"]["sentence"]
    assert "+35.00" in result["headline"]["sentence"]


def test_attribution_sold_only_long_ago(monkeypatch):
    """全部卖出超过 45 天回望窗口，仍标记 sold_only 而非空组合。"""
    holding = SimpleNamespace(
        fund_code="A", fund_name="基金 A", fund_type="股票型", shares=100.0,
        buy_nav=1.0, buy_date="2020-01-01", is_sold=True,
        sell_date=(date.today() - timedelta(days=90)).isoformat(),
        sell_amount=110.0,
    )
    monkeypatch.setattr(portfolio_service, "list_holdings", lambda include_sold: [holding])
    summary = portfolio_service.attribution()["summary"]
    assert summary["status"] == "empty"
    assert summary["sold_only"] is True
