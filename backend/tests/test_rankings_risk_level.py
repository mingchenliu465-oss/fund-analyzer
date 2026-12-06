"""榜单前列的风险等级必须由真实净值历史现算，不能按类型猜、也不能恒为 None。

榜单源（东方财富排行榜）本身不带波动率。此前实现直接写死 risk_level=None，
前端「风险等级」列永远显示"—"。修复后：_fetch_rankings 在后台刷新线程里
对前 10 条逐只拉真实净值历史、用 _metrics_from_nav 推导等级；算不出时
保持 None（不猜、不中断整个榜单）。
"""

from unittest.mock import patch

import pandas as pd

from services import fund_service


def _nav_df() -> pd.DataFrame:
    # 60 个交易日、带真实波动的累计净值序列，足够算出波动率与风险等级。
    values = [1.0 + 0.001 * i + (0.01 if i % 7 == 0 else -0.004) for i in range(60)]
    return pd.DataFrame(
        {
            "净值日期": pd.date_range("2026-01-01", periods=60, freq="D"),
            "累计净值": values,
        }
    )


def _open_frame() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"基金代码": "000001", "基金简称": "测试基金甲", "类型": "股票型", "单位净值": 1.5, "日增长率": 0.5, "近1年": 20.0},
            {"基金代码": "000002", "基金简称": "测试基金乙", "类型": "股票型", "单位净值": 2.0, "日增长率": 0.3, "近1年": 10.0},
        ]
    )


def test_fetch_rankings_top_entries_carry_real_risk_level():
    with patch.dict(fund_service._CACHE, {}, clear=True), patch.object(
        fund_service, "_open_rank_frame", return_value=_open_frame()
    ), patch.object(
        fund_service.ak, "fund_exchange_rank_em", return_value=pd.DataFrame()
    ), patch.object(
        fund_service, "_fetch_nav_history", return_value=_nav_df()
    ):
        results = fund_service._fetch_rankings()
    assert [f.code for f in results] == ["000001", "000002"]
    assert results[0].risk_level is not None
    assert results[1].risk_level is not None


def test_fetch_rankings_risk_level_stays_none_when_nav_unavailable():
    with patch.dict(fund_service._CACHE, {}, clear=True), patch.object(
        fund_service, "_open_rank_frame", return_value=_open_frame()
    ), patch.object(
        fund_service.ak, "fund_exchange_rank_em", return_value=pd.DataFrame()
    ), patch.object(
        fund_service, "_fetch_nav_history", side_effect=RuntimeError("offline")
    ):
        results = fund_service._fetch_rankings()
    # 榜单本身不受影响，等级算不出就如实为 None。
    assert len(results) == 2
    assert all(f.risk_level is None for f in results)
