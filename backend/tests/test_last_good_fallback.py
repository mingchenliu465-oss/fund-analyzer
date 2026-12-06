"""缓存优先回归测试：抓取失败时返回上一次成功快照（last-good），不缓存空结果。

冷启动/上游抖动时，持仓、行业、榜单的第一请求经常失败。旧行为把失败的
空结果按短 TTL 缓存、且过期快照被清掉，页面只能显示空。新行为：
成功时同时记一份不过期的 last-good；失败时不写空缓存，有 last-good
就返回它（哪怕已过期），没有才如实返回空。
"""

from unittest.mock import patch

import pandas as pd

from models.fund import FundSummary
from services import analysis_service, fund_service

HOLDINGS_FRAME = pd.DataFrame([{
    "股票代码": "300308", "股票名称": "中际旭创",
    "占净值比例": 6.45, "季度": "2026年2季度股票投资明细",
}])


def test_holdings_failure_returns_last_good_snapshot():
    with patch.dict(fund_service._CACHE, {}, clear=True):
        with patch.object(
            fund_service.ak, "fund_portfolio_hold_em", return_value=HOLDINGS_FRAME
        ):
            first = fund_service._fetch_real_holdings("000001")
        assert first
        # 模拟正常缓存过期/被清：只删活缓存，last-good 还在。
        fund_service._CACHE.pop("holdings:000001", None)
        with patch.object(
            fund_service.ak, "fund_portfolio_hold_em", side_effect=RuntimeError("offline")
        ):
            second = fund_service._fetch_real_holdings("000001")
        assert second == first


def test_holdings_failure_without_last_good_returns_none_and_caches_nothing():
    with patch.dict(fund_service._CACHE, {}, clear=True), patch.object(
        fund_service.ak, "fund_portfolio_hold_em", side_effect=RuntimeError("offline")
    ):
        assert fund_service._fetch_real_holdings("000001") is None
        # 失败不再把空结果写进缓存：下一次请求直接重试上游。
        assert "holdings:000001" not in fund_service._CACHE


def test_rank_df_reuses_fund_service_rankings_snapshot():
    snapshot = [
        FundSummary(
            code="000001", name="测试基金甲", company="-", type="股票型",
            nav=1.5, one_year_return=0.20, size="-",
        ),
        FundSummary(
            code="000002", name="测试基金乙", company="-", type="股票型",
            nav=2.0, one_year_return=None, size="-",
        ),
    ]
    import time

    with patch.dict(
        fund_service._CACHE,
        {"rankings": (snapshot, time.time() + 3600)},
        clear=True,
    ), patch.object(
        analysis_service, "_call_akshare", side_effect=RuntimeError("must not be called")
    ):
        df = analysis_service._load_rank_df()
    # 复用快照、不再重复抓上游；近一年收益由小数换算回百分比口径。
    assert len(df) == 1
    row = df.iloc[0]
    assert row["基金代码"] == "000001"
    assert row["近1年"] == 20.0
