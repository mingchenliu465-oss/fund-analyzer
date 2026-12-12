"""产品红线防回归：commentary 只陈述历史事实，不做行动建议。

红线：不给买卖/仓位/配置/定投/观望建议，不判断适合哪类投资者。
字段名 suitable_for / suggestion 为接口兼容保留，内容必须中性。
"""

from unittest.mock import patch

import pytest

from services import analysis_service, fund_service
from tests.test_commentary import build_detail

BANNED = (
    "建议加仓", "建议减仓", "调整仓位", "控制仓位", "坚持定投", "定投方式参与",
    "观望", "底仓", "流动性缓冲", "少量配置", "配置建议", "优化建议",
    "适合风险", "积极型投资者", "稳健型投资者", "保守型投资者",
    "生活费的仓位", "单笔重仓",
)


def _all_text(result) -> str:
    return " ".join(
        [result.performance, result.risk_warning, result.suitable_for, result.suggestion]
    )


@pytest.mark.parametrize("risk_level", ["高", "中高", "中", "中低", "低", None])
@pytest.mark.parametrize("sharpe", [0.9, 0.2, -0.5, None])
@pytest.mark.parametrize("ret_1y", [0.30, 0.02, -0.30, None])
def test_commentary_never_gives_action_advice(risk_level, sharpe, ret_1y):
    detail = build_detail(one_year_return=ret_1y, sharpe=sharpe, risk_level=risk_level)
    with patch.object(fund_service, "get_by_code", return_value=detail):
        result = analysis_service.commentary(detail.code)
    text = _all_text(result)
    for phrase in BANNED:
        assert phrase not in text, f"红线文案复现: {phrase} in {text}"
    # 字段兼容：始终有中性内容，不留空、不留占位符
    assert result.suitable_for
    assert result.suggestion
    assert "{" not in text and "undefined" not in text and "NaN" not in text


@pytest.mark.parametrize("ftype", ["货币型", "债券型"])
def test_commentary_money_and_bond_types_are_neutral(ftype):
    detail = build_detail(one_year_return=0.02)
    detail.type = ftype
    with patch.object(fund_service, "get_by_code", return_value=detail):
        result = analysis_service.commentary(detail.code)
    text = _all_text(result)
    for phrase in BANNED:
        assert phrase not in text
    assert ftype in result.suggestion
