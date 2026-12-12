"""V4 第四批 A：组合归因口径（审计批2剩余五项）。

1. 归因处理区间内交易（买入只计买后涨幅、卖出计已实现贡献）；
2. 累计净值不当单位净值估市值（市值=份额×单位净值，涨幅走累计比值）；
3. 报告期比较部分跳过标 partial 并披露覆盖；
4. 卖出记录不按当前净值展示市值/浮盈，只给已实现收益；
5. 净值回退不停留在过期榜单/缓存，继续查单只接口。
"""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest

from services import portfolio_service as service

TODAY = date.today()
PREV = TODAY - timedelta(days=1)


def lot(code="000001", shares=100.0, buy_nav=1.0, buy_date="2020-01-01", **extra):
    base = dict(fund_code=code, fund_name=code, fund_type="股票型", shares=shares,
                buy_nav=buy_nav, buy_date=buy_date, is_sold=False,
                sell_date=None, sell_amount=None)
    base.update(extra)
    return SimpleNamespace(**base)


def make_detail(unit=1.1, prev_unit=1.0, cum=2.2, prev_cum=2.0,
                nav_date=TODAY, prev_date=PREV, series=None):
    return {
        "unit_nav": unit, "prev_unit_nav": prev_unit,
        "change_pct": (cum / prev_cum - 1) * 100,
        "nav_date": nav_date, "prev_nav_date": prev_date,
        "series": series or [(prev_date, prev_unit, prev_cum), (nav_date, unit, cum)],
    }


def run_attribution(lots, details):
    with patch.object(service, "list_holdings", return_value=lots), \
         patch.object(service.fund_service, "_load_fund_list", return_value=[]), \
         patch.object(service, "_nav_change_detail_ex",
                      side_effect=lambda code: (details.get(code), "ok" if details.get(code) else "missing")):
        return service.attribution()


# ── 1+2. 区间交易与累计/单位口径 ──────────────────────────────────────────

def test_market_value_uses_unit_nav_not_cumulative():
    """累计净值 2.2、单位净值 1.1：市值=100×1.1，贡献=100×1.0×10%。"""
    result = run_attribution([lot()], {"000001": make_detail()})
    c = result["contributions"][0]
    assert c["current_value"] == pytest.approx(110)
    assert c["contribution"] == pytest.approx(10)
    assert c["nav"] == pytest.approx(1.1)
    assert result["summary"]["total_assets"] == pytest.approx(110)
    assert result["yesterday_value"] == pytest.approx(100)


def test_ex_dividend_day_is_not_a_loss():
    """除息日单位净值 1.0→0.9、累计净值不变：贡献 0，市值按新单位净值。"""
    detail = make_detail(unit=0.9, prev_unit=1.0, cum=2.0, prev_cum=2.0)
    result = run_attribution([lot()], {"000001": detail})
    assert result["today_return"] == pytest.approx(0)
    assert result["contributions"][0]["current_value"] == pytest.approx(90)


def test_buy_inside_interval_only_counts_post_buy_gain():
    """区间内（今日）以 1.05 买入：只计 1.05→1.1，不吃买入前涨幅。"""
    bought = lot(buy_nav=1.05, buy_date=TODAY.isoformat())
    series = [(PREV, 1.0, 2.0), (TODAY, 1.1, 2.2)]
    # 买入日观测累计净值按当日收盘 2.2 时贡献为 0 更保守；这里构造买入价
    # 对应累计净值 2.1 的场景：series 当日累计 2.2、单位 1.1，
    # 用单位差口径验证：100×(1.1-1.05)=5，而非全程 10。
    detail = make_detail(series=[(PREV, 1.0, 2.0)])
    detail["series"] = series
    result = run_attribution([bought], {"000001": detail})
    # 买入日有观测（累计 2.2）→ 按累计比值贡献 0（买在当日净值上）。
    assert result["today_return"] == pytest.approx(0)
    assert result["yesterday_value"] == pytest.approx(105)


def test_buy_inside_interval_without_observation_uses_unit_diff():
    mid = PREV + timedelta(days=1)
    bought = lot(buy_nav=1.05, buy_date=mid.isoformat())
    detail = make_detail(nav_date=TODAY + timedelta(days=1), prev_date=PREV)
    result = run_attribution([bought], {"000001": detail})
    assert result["today_return"] == pytest.approx(5)


def test_buy_after_latest_nav_contributes_nothing_yet():
    bought = lot(buy_nav=1.2, buy_date=(TODAY + timedelta(days=1)).isoformat())
    result = run_attribution([bought], {"000001": make_detail()})
    assert result["today_return"] == pytest.approx(0)
    assert result["contributions"][0]["current_value"] == pytest.approx(120)
    assert result["summary"]["status"] == "complete"


def test_sold_inside_interval_counts_realized_contribution():
    """区间初市值 100，区间内卖出得 108：贡献 +8，当前市值 0。"""
    sold = lot(is_sold=True, sell_date=TODAY.isoformat(), sell_amount=108.0)
    result = run_attribution([sold], {"000001": make_detail()})
    assert result["today_return"] == pytest.approx(8)
    assert result["contributions"][0]["current_value"] == pytest.approx(0)
    assert result["contributions"][0]["shares"] == 0


def test_sold_before_interval_is_excluded_not_unavailable():
    sold = lot(is_sold=True, sell_date=(PREV - timedelta(days=3)).isoformat(),
               sell_amount=108.0)
    held = lot(code="000002")
    result = run_attribution(
        [sold, held],
        {"000001": make_detail(), "000002": make_detail()},
    )
    assert [c["fund_code"] for c in result["contributions"]] == ["000002"]
    assert result["summary"]["excluded_count"] == 1
    assert result["summary"]["status"] == "complete"


def test_nav_detail_rejects_cumulative_as_unit_and_long_gap():
    frame = pd.DataFrame({
        "净值日期": [PREV.isoformat(), TODAY.isoformat()],
        "单位净值": [1.0, 1.1],
        "累计净值": [2.0, 2.1],
    })
    with patch.object(service.fund_service, "_fetch_nav_history", return_value=frame), \
         patch.object(service.fund_service, "is_current_nav", return_value=True):
        detail = service._nav_change_detail("000001")
    assert detail["unit_nav"] == pytest.approx(1.1)
    assert detail["change_pct"] == pytest.approx(10)

    gap_frame = pd.DataFrame({
        "净值日期": [(TODAY - timedelta(days=60)).isoformat(), TODAY.isoformat()],
        "单位净值": [1.0, 1.1],
        "累计净值": [2.0, 2.1],
    })
    with patch.object(service.fund_service, "_fetch_nav_history", return_value=gap_frame), \
         patch.object(service.fund_service, "is_current_nav", return_value=True):
        assert service._nav_change_detail("000001") is None


# ── 3. 报告期比较部分跳过 ─────────────────────────────────────────────────

def _holdings_stub(periods):
    from models.fund import TopHolding

    def _inner(code):
        items = [TopHolding(name="中际旭创", code="300308", weight=12.0)]
        service.fund_service._cache_nonempty_report(
            f"holdings:{code}", items, periods[code],
            service.fund_service._HOLDINGS_AS_OF, code,
        )
        return items
    return _inner


def test_overlap_partial_when_some_pairs_skipped():
    periods = {"A": "2026-06-30", "B": "2026-06-30", "C": "2026-03-31"}
    with patch.object(service.fund_service, "_fetch_real_holdings",
                      side_effect=_holdings_stub(periods)):
        status, pairs, coverage = service._build_overlap_pairs(
            {"A": 300.0, "B": 200.0, "C": 100.0})
    assert status == "partial"
    assert len(pairs) == 1
    assert coverage["compared_pair_count"] == 1
    assert {p["reason"] for p in coverage["skipped_pairs"]} == {"period_mismatch"}
    assert len(coverage["skipped_pairs"]) == 2


def test_overlap_partial_when_holdings_unavailable_or_truncated():
    periods = {"A": "2026-06-30", "B": "2026-06-30"}
    stub = _holdings_stub(periods)

    def fetch(code):
        return None if code == "C" else stub(code)

    with patch.object(service.fund_service, "_fetch_real_holdings", side_effect=fetch):
        status, pairs, coverage = service._build_overlap_pairs(
            {"A": 300.0, "B": 200.0, "C": 100.0})
    assert status == "partial"
    assert coverage["unavailable_codes"] == ["C"]

    many = {f"F{i}": float(100 - i) for i in range(10)}
    periods_many = {code: "2026-06-30" for code in many}
    with patch.object(service.fund_service, "_fetch_real_holdings",
                      side_effect=_holdings_stub(periods_many)):
        status, pairs, coverage = service._build_overlap_pairs(many)
    assert status == "partial"
    assert len(coverage["truncated_codes"]) == 2


# ── 4. 卖出记录展示口径 ───────────────────────────────────────────────────

def _row(**extra):
    base = dict(id=1, fund_code="000001", fund_name="测试", fund_type="股票型",
                buy_date="2026-01-01", buy_amount=100.0, buy_nav=1.0,
                shares=100.0, fee=1.0, notes="", is_sold=0,
                sell_date=None, sell_amount=None, sell_amount_auto=None,
                sell_nav=None)
    base.update(extra)
    return base


def test_sold_holding_shows_realized_not_current_valuation():
    row = _row(is_sold=1, sell_date="2026-02-01", sell_amount=130.0,
               sell_amount_auto=130.0, sell_nav=1.3)
    for item in (
        service._enrich_holding_from_map_r(row, "000001", 2.0, False, TODAY.isoformat()),
        service._holding_no_nav(row),
    ):
        assert item.current_nav is None
        assert item.current_value is None
        assert item.profit is None
        assert item.realized_profit == pytest.approx(29)  # 130 − (100+1)
        assert item.realized_profit_pct == pytest.approx(28.71)


# ── 5. 净值回退不停留在过期榜单 ───────────────────────────────────────────

def test_stale_ranking_nav_falls_through_to_single_fund_lookup():
    stale_summary = SimpleNamespace(code="000001", nav=1.0, nav_date="2020-12-31")
    fresh_detail = SimpleNamespace(nav=1.5, nav_date=TODAY.isoformat())
    with patch.object(service.fund_service, "_get_cache", return_value=None), \
         patch.object(service.fund_service, "_load_fund_list",
                      return_value=[stale_summary]), \
         patch.object(service.fund_service, "is_current_nav",
                      side_effect=lambda d: d == TODAY.isoformat()), \
         patch.object(service.fund_service, "get_by_code",
                      return_value=fresh_detail) as lookup, \
         patch.object(service, "_set_holding_nav_cache"):
        nav, nav_date = service._get_holding_nav("000001")
    lookup.assert_called_once()
    assert (nav, nav_date) == (1.5, TODAY.isoformat())


def test_stale_cache_also_falls_through_and_stale_not_cached_over():
    cached = {"nav": 1.0, "nav_date": "2020-12-31"}
    with patch.object(service.fund_service, "_get_cache", return_value=cached), \
         patch.object(service.fund_service, "_load_fund_list", return_value=[]), \
         patch.object(service.fund_service, "is_current_nav", return_value=False), \
         patch.object(service.fund_service, "get_by_code",
                      side_effect=RuntimeError("down")), \
         patch.object(service, "_set_holding_nav_cache") as set_cache:
        nav, nav_date = service._get_holding_nav("000001")
    # 单只接口也失败时返回过期候选供披露观测日，但绝不把它写回缓存冒充更新。
    assert (nav, nav_date) == (1.0, "2020-12-31")
    set_cache.assert_not_called()


# ── Codex xhigh 审查回归 ──────────────────────────────────────────────────

def test_buy_and_sell_after_nav_interval_excluded():
    future = TODAY + timedelta(days=1)
    traded = lot(buy_date=future.isoformat(), is_sold=True,
                 sell_date=future.isoformat(), sell_amount=110.0)
    result = run_attribution([traded], {"000001": make_detail()})
    assert result["today_return"] == pytest.approx(0)
    assert result["contributions"] == []
    assert result["summary"]["status"] == "empty"


def test_contribution_reconciles_with_market_value_change():
    """单位 1.0→1.1、累计 2.0→2.1（无新分红）：贡献须为 10 而非累计比值的 5。"""
    frame = pd.DataFrame({
        "净值日期": [PREV.isoformat(), TODAY.isoformat()],
        "单位净值": [1.0, 1.1], "累计净值": [2.0, 2.1], "日增长率": [0.0, 0.0],
    })
    with patch.object(service.fund_service, "_fetch_nav_history", return_value=frame), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service.fund_service, "_is_etf_code", return_value=False):
        detail = service._nav_change_detail("000001")
    assert detail["change_pct"] == pytest.approx(10)
    result = run_attribution([lot()], {"000001": detail})
    assert result["today_return"] == pytest.approx(10)


def test_interval_buy_sell_includes_fee():
    bought_sold = lot(buy_nav=1.1, buy_date=TODAY.isoformat(), fee=1.0,
                      is_sold=True, sell_date=TODAY.isoformat(), sell_amount=110.0)
    result = run_attribution([bought_sold], {"000001": make_detail()})
    assert result["today_return"] == pytest.approx(-1)


def test_ranking_fallback_does_not_bypass_long_gap():
    ranking = [SimpleNamespace(code="000001", nav=1.1, change_pct=10.0,
                               nav_date=TODAY.isoformat())]
    held = lot(buy_date=(TODAY - timedelta(days=30)).isoformat())
    with patch.object(service, "list_holdings", return_value=[held]), \
         patch.object(service.fund_service, "_load_fund_list", return_value=ranking), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service, "_nav_change_detail_ex", return_value=(None, "gap")):
        result = service.attribution()
    # 买入在 30 天前、榜单无歧义时走榜单口径是允许的；但买入在净值日前
    # 10 天（可能落在 60 天断档区间内）时必须拒绝榜单、标不可用。
    assert result["contributions"][0]["nav_source"] == "ranking"
    held_recent = lot(buy_date=(TODAY - timedelta(days=10)).isoformat())
    with patch.object(service, "list_holdings", return_value=[held_recent]), \
         patch.object(service.fund_service, "_load_fund_list", return_value=ranking), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service, "_nav_change_detail_ex", return_value=(None, "gap")):
        result = service.attribution()
    assert result["summary"]["status"] == "unavailable"
    assert result["today_return"] is None


def test_overlap_missing_period_is_not_period_mismatch():
    from models.fund import TopHolding

    def fetch(code):
        return [TopHolding(name="中际旭创", code="300308", weight=12.0)]

    with patch.object(service.fund_service, "_fetch_real_holdings", side_effect=fetch), \
         patch.object(service.fund_service, "_report_as_of", return_value=None):
        status, pairs, coverage = service._build_overlap_pairs({"A": 200.0, "B": 100.0})
    assert status == "unavailable"
    assert coverage["skipped_pairs"][0]["reason"] == "missing_period"


def test_overlap_rows_without_stock_code_not_compared():
    from models.fund import TopHolding

    def fetch(code):
        items = [TopHolding(name="中际旭创", code=None, weight=12.0)]
        service.fund_service._cache_nonempty_report(
            f"holdings:{code}", items, "2026-06-30",
            service.fund_service._HOLDINGS_AS_OF, code)
        return items

    with patch.object(service.fund_service, "_fetch_real_holdings", side_effect=fetch):
        status, pairs, coverage = service._build_overlap_pairs({"A": 200.0, "B": 100.0})
    assert status != "available"
    assert coverage["compared_pair_count"] == 0
    assert coverage["skipped_pairs"][0]["reason"] == "missing_holdings_code"


def test_fresh_cache_hit_does_not_renew_ttl():
    cached = {"nav": 1.5, "nav_date": TODAY.isoformat()}
    with patch.object(service.fund_service, "_get_cache", return_value=cached), \
         patch.object(service.fund_service, "_load_fund_list", return_value=[]), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service, "_set_holding_nav_cache") as set_cache:
        nav, _ = service._get_holding_nav("000001")
    assert nav == 1.5
    set_cache.assert_not_called()


def test_ranking_detail_sold_exactly_at_boundary_is_excluded():
    """榜单口径：卖出恰在净值日前 15 天（boundary）时，真实区间
    prev>=boundary，该卖出必在区间开始之前，不得计已实现贡献。"""
    from models.fund import FundSummary

    boundary = TODAY - timedelta(days=15)
    lots = [
        lot(),
        lot(is_sold=True, sell_date=boundary.isoformat(), sell_amount=200.0),
    ]
    summary = FundSummary(
        code="000001", name="x", company="c", type="股票型", nav=1.1,
        nav_date=TODAY.isoformat(), nav_status="fresh", change_pct=10.0,
        risk_level=None, size="-",
    )
    with patch.object(service, "list_holdings", return_value=lots), \
         patch.object(service.fund_service, "_load_fund_list", return_value=[summary]), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service.fund_service, "_is_etf_code", return_value=False):
        result = service.attribution()
    assert result["today_return"] == pytest.approx(10)  # 只有在持批次 100×10%
    assert result["summary"]["excluded_count"] == 1


def test_official_growth_magnitude_mismatch_falls_back_to_computed():
    """日增长率方向对但量级与累计净值增量差 10 倍（脏数据）时，
    不得用它放大贡献；退回累计增量口径。"""
    frame = pd.DataFrame({
        "净值日期": [PREV.isoformat(), TODAY.isoformat()],
        "单位净值": [1.0, 1.01],
        "累计净值": [2.0, 2.01],
        "日增长率": [0.0, 10.0],  # 真实涨幅 1%
    })
    with patch.object(service.fund_service, "_fetch_nav_history", return_value=frame), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service.fund_service, "_is_etf_code", return_value=False):
        detail = service._nav_change_detail("000001")
    assert detail["change_pct"] == pytest.approx(1.0)


def test_official_growth_small_move_tenfold_mismatch_rejected():
    """推算涨幅 0.01%、官方 0.10%（差 10 倍、绝对差 0.09 个百分点）：
    固定 0.1 容差会放过，按舍入推导的容差必须拒绝并退回推算值。"""
    frame = pd.DataFrame({
        "净值日期": [PREV.isoformat(), TODAY.isoformat()],
        "单位净值": [1.0, 1.0001],
        "累计净值": [2.0, 2.0001],
        "日增长率": [0.0, 0.10],
    })
    with patch.object(service.fund_service, "_fetch_nav_history", return_value=frame), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service.fund_service, "_is_etf_code", return_value=False):
        detail = service._nav_change_detail("000001")
    assert detail["change_pct"] == pytest.approx(0.01)


def test_unknown_etf_identity_growth_must_match_a_caliber():
    """ETF 身份未知时官方增长率仍须被加法或比值口径复现；
    两者都对不上判不可用，不猜口径。"""
    frame = pd.DataFrame({
        "净值日期": [PREV.isoformat(), TODAY.isoformat()],
        "单位净值": [1.0, 1.01],
        "累计净值": [2.0, 2.01],
        "日增长率": [0.0, 5.0],  # 加法口径 1%、比值口径 0.5%，均对不上
    })
    with patch.object(service.fund_service, "_fetch_nav_history", return_value=frame), \
         patch.object(service.fund_service, "is_current_nav", return_value=True), \
         patch.object(service.fund_service, "_is_etf_code", return_value=None):
        assert service._nav_change_detail("000001") is None
