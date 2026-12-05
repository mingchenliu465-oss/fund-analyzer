import pytest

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
