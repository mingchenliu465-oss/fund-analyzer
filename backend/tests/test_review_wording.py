from datetime import date
from unittest.mock import patch

import pytest

from services import review_service
from services.review_service import _build_segments


@pytest.mark.parametrize(
    ("equity_pct", "bond_pct", "expected_description"),
    [
        pytest.param(87.4, 9.0, "权益类占比约 87%，为主要持仓类型。", id="equity_over_80"),
        pytest.param(7.4, 89.6, "固收类占比约 90%，为主要持仓类型。", id="bond_over_80"),
        pytest.param(80.0, 15.0, "权益类占比约 80%，固收类占比约 15%。", id="neither_over_80"),
    ],
)
def test_review_allocation_describes_historical_holdings(equity_pct, bond_pct, expected_description):
    context = {
        "attribution": {"contributions": [{"current_value": 1000.0}]},
        "structure": {"equity_pct": equity_pct, "bond_pct": bond_pct},
    }

    segments = _build_segments(context)
    (allocation,) = [segment["text"] for segment in segments if segment["type"] == "配置"]
    disclaimer = "以上为历史持仓结构描述，不构成投资建议。"
    description = allocation.removesuffix(disclaimer)

    for phrase in ("建议", "可适度", "坚持定投", "再平衡"):
        assert phrase not in description
    assert description == expected_description
    assert sum(segment["text"].count(disclaimer) for segment in segments) == 1


def _attribution(*, status, contributions, today_return, today_return_pct=0.0,
                 holding_count=None, unavailable_fund_count=0):
    return {
        "today_return": today_return,
        "today_return_pct": today_return_pct,
        "contributions": contributions,
        "summary": {
            "status": status,
            "holding_count": len(contributions) if holding_count is None else holding_count,
            "unavailable_fund_count": unavailable_fund_count,
            "has_stale_nav": unavailable_fund_count > 0,
            "top_gainer_name": None,
            "top_loser_name": None,
        },
    }


def _contribution(code, nav_date="2026-12-11"):
    return {
        "fund_code": code,
        "fund_name": f"基金{code}",
        "fund_type": "股票型",
        "current_value": 1000.0,
        "nav_date": nav_date,
    }


def _texts(context):
    return [segment["text"] for segment in _build_segments(context)]


def test_review_no_holdings_says_no_holdings():
    attribution = _attribution(status="empty", contributions=[], today_return=0.0)
    texts = _texts({"attribution": attribution, "structure": {}})
    assert any("暂无持仓" in text for text in texts)


def test_review_all_nav_missing_is_not_no_holdings():
    attribution = _attribution(
        status="unavailable",
        contributions=[],
        today_return=None,
        today_return_pct=None,
        holding_count=3,
        unavailable_fund_count=3,
    )
    texts = _texts({"attribution": attribution, "structure": {}})
    joined = "".join(texts)
    assert "暂无持仓" not in joined
    assert "3 只基金净值均不可用" in joined
    assert "暂不能判断组合整体涨跌" in joined


def test_review_partial_nav_does_not_claim_overall_direction():
    attribution = _attribution(
        status="partial",
        contributions=[_contribution("000001")],
        today_return=12.0,
        today_return_pct=1.2,
        holding_count=3,
        unavailable_fund_count=2,
    )
    texts = _texts({"attribution": attribution, "structure": {}})
    joined = "".join(texts)
    assert "3 只基金中仅 1 只净值可用" in joined
    assert "已覆盖部分 +¥12.00" in joined
    assert "暂不能判断组合整体涨跌" in joined
    assert "整体表现上涨" not in joined
    assert "净值日期 2026-12-11" in joined


def test_review_complete_flat_is_flat_not_up():
    attribution = _attribution(
        status="complete",
        contributions=[_contribution("000001"), _contribution("000002")],
        today_return=0.0,
        today_return_pct=0.0,
    )
    texts = _texts({"attribution": attribution, "structure": {}})
    joined = "".join(texts)
    assert "整体表现持平" in joined
    assert "整体表现上涨" not in joined
    assert "整体表现下跌" not in joined


def test_review_separates_nav_date_from_generated_date():
    attribution = _attribution(
        status="partial",
        contributions=[_contribution("000001", nav_date="2026-12-11")],
        today_return=12.0,
        holding_count=3,
        unavailable_fund_count=2,
    )
    with patch.object(
        review_service.portfolio_service, "attribution", return_value=attribution
    ), patch.object(review_service, "_load_recent_snapshots", return_value=[]):
        result = review_service.generate_daily_review("rules")

    assert result["generated_date"] == date.today().isoformat()
    assert result["date"] == result["generated_date"]
    assert result["nav_date"] == "2026-12-11"
    assert result["nav_dates"] == ["2026-12-11"]


def test_review_data_failure_is_not_no_holdings():
    with patch.object(
        review_service.portfolio_service,
        "attribution",
        side_effect=RuntimeError("boom"),
    ), patch.object(review_service, "_load_recent_snapshots", return_value=[]):
        result = review_service.generate_daily_review("rules")

    joined = "".join(segment["text"] for segment in result["segments"])
    assert "持仓数据暂时不可用" in joined
    assert "暂无持仓，今日无收益数据" not in joined
    assert result["nav_date"] is None
    assert result["nav_dates"] == []
