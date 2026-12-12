"""数据透明第二步：详情按模块披露来源/抓取时间/数据截至。

抓取时间只来自真实登记（上游成功入缓存 / 快照生成时间 / 名录 as_of），
缺失为 None；并发替换后旧数据的登记不得张冠李戴；无数据模块不声称来源。
"""

import time
from unittest.mock import Mock, patch

import pandas as pd
import pytest

from models.fund import FundSummary, TopHolding
from services import fund_service as fs

CODE = "000001"


@pytest.fixture(autouse=True)
def _clean_provenance():
    fs._PROVENANCE.clear()
    for key in list(fs._CACHE):
        if key.startswith((f"nav:{CODE}", f"basic:{CODE}", f"holdings:{CODE}",
                           f"sectors:{CODE}")):
            del fs._CACHE[key]
    yield
    fs._PROVENANCE.clear()


def _nav_frame():
    return pd.DataFrame({
        "净值日期": pd.to_datetime(["2026-12-09", "2026-12-10", "2026-12-11"]),
        "单位净值": [1.0, 1.1, 1.2],
        "累计净值": [1.0, 1.1, 1.2],
        "日增长率": [0.0, 10.0, 9.09],
    })


def _summary():
    return FundSummary(code=CODE, name="测试基金", company="测试", type="股票型",
                       size="-")


def test_get_by_code_provenance_per_module():
    nav = _nav_frame()
    holdings = [TopHolding(name="甲", code="600000", weight=5.0)]
    basic = {"基金规模": "10亿", "成立日期": "2020-01-01", "基金经理": "张三"}

    def fetch_nav(code):
        fs._set_cache(f"nav:{code}", nav, ttl=3600)
        fs._record_provenance(f"nav:{code}", fs._NAV_SOURCE,
                              fetched_at="2026-12-12T06:30:00+00:00")
        return nav

    def fetch_holdings(code):
        fs._cache_nonempty_report(
            f"holdings:{code}", holdings, "2026年2季度股票投资明细",
            fs._HOLDINGS_AS_OF, code, source=fs._HOLDINGS_SOURCE,
        )
        return holdings

    def fetch_basic(code):
        fs._record_provenance(f"basic:{code}", fs._BASIC_SOURCE_EM,
                              fetched_at="2026-12-12T06:31:00+00:00")
        return fs._cache_mapping_result(f"basic:{code}", basic)

    roster = fs.FundRoster([_summary()], source="live", as_of=time.time())
    with patch.object(fs, "_load_fund_list", return_value=roster), \
            patch.object(fs, "_is_etf_code", return_value=False), \
            patch.object(fs, "_fetch_nav_history", side_effect=fetch_nav), \
            patch.object(fs, "_fetch_real_holdings", side_effect=fetch_holdings), \
            patch.object(fs, "_fetch_real_sectors", return_value=None), \
            patch.object(fs, "_fetch_basic_info", side_effect=fetch_basic):
        detail = fs.get_by_code(CODE)

    by_module = {item.module: item for item in detail.data_provenance}
    assert [item.module for item in detail.data_provenance] == [
        "roster", "basic", "nav", "holdings", "sectors",
    ]
    assert "fund_name_em" in by_module["roster"].source
    assert by_module["roster"].fetched_at is not None
    assert "fund_individual_info_em" in by_module["basic"].source
    assert by_module["basic"].fetched_at == "2026-12-12T06:31:00+00:00"
    assert "fund_open_fund_info_em" in by_module["nav"].source
    assert by_module["nav"].fetched_at == "2026-12-12T06:30:00+00:00"
    # 数据截至是净值观测日，与抓取时间是两个时点。
    assert by_module["nav"].as_of == "2026-12-11"
    assert "fund_portfolio_hold_em" in by_module["holdings"].source
    assert by_module["holdings"].fetched_at is not None
    assert by_module["holdings"].as_of == "2026年2季度股票投资明细"
    # 无数据模块：不声称来源/抓取时间。
    assert by_module["sectors"].source is None
    assert by_module["sectors"].fetched_at is None
    assert "暂未取到" in by_module["sectors"].note
    # 序列化别名与前端对齐。
    dumped = detail.model_dump(by_alias=True)["dataProvenance"]
    assert dumped[2]["fetchedAt"] == "2026-12-12T06:30:00+00:00"
    assert dumped[2]["asOf"] == "2026-12-11"


def test_provenance_identity_guard_drops_replaced_data_record():
    old = [TopHolding(name="旧", weight=1.0)]
    new = [TopHolding(name="新", weight=2.0)]
    fs._set_cache(f"holdings:{CODE}", new, ttl=3600)
    fs._record_provenance(f"holdings:{CODE}", fs._HOLDINGS_SOURCE,
                          fetched_at="2026-12-12T06:30:00+00:00")
    item = fs._provenance_item(
        "holdings", "前十大持仓", cache_key=f"holdings:{CODE}", items=old,
        default_source=fs._HOLDINGS_SOURCE,
    )
    # 旧数据配不上新登记的抓取时间；确定性来源仍可披露。
    assert item.fetched_at is None
    assert item.source == fs._HOLDINGS_SOURCE


def test_basic_info_records_actual_source_em_then_xq(monkeypatch):
    monkeypatch.setattr(fs.ak, "fund_individual_info_em", Mock(), raising=False)
    monkeypatch.setattr(fs.ak, "fund_individual_basic_info_xq", Mock(), raising=False)
    good = pd.DataFrame([{"item": "基金经理", "value": "张三"}])

    with patch.object(fs, "_call_akshare", return_value=good):
        assert fs._fetch_basic_info(CODE) == {"基金经理": "张三"}
    assert fs._PROVENANCE[f"basic:{CODE}"]["source"] == fs._BASIC_SOURCE_EM

    del fs._CACHE[f"basic:{CODE}"]
    del fs._CACHE[f"basic:{CODE}:last_good"]
    with patch.object(fs, "_call_akshare",
                      side_effect=[pd.DataFrame(), good]):
        assert fs._fetch_basic_info(CODE) == {"基金经理": "张三"}
    assert fs._PROVENANCE[f"basic:{CODE}"]["source"] == fs._BASIC_SOURCE_XQ


def test_nav_fetch_success_records_provenance_cache_hit_keeps_it(monkeypatch):
    unit = pd.DataFrame({
        "净值日期": ["2026-12-10", "2026-12-11"],
        "单位净值": [1.0, 1.1],
        "日增长率": [0.0, 10.0],
    })
    cumulative = pd.DataFrame({
        "净值日期": ["2026-12-10", "2026-12-11"],
        "累计净值": [1.0, 1.1],
    })
    monkeypatch.setattr(fs.ak, "fund_open_fund_info_em", Mock(), raising=False)
    with patch.object(fs, "_call_akshare", side_effect=[unit, cumulative]):
        frame = fs._fetch_nav_history(CODE)
    assert not frame.empty
    recorded = fs._PROVENANCE[f"nav:{CODE}"]
    assert recorded["source"] == fs._NAV_SOURCE
    assert recorded["fetched_at"]

    # 缓存命中不是新抓取，抓取时间保持不变。
    assert fs._fetch_nav_history(CODE) is frame
    assert fs._PROVENANCE[f"nav:{CODE}"] == recorded


def test_restored_snapshot_provenance_uses_snapshot_time(monkeypatch):
    from services import snapshot_store

    payload = {
        "holdings:000001": {
            "payload": {"items": [{"name": "甲", "weight": 5.0}],
                        "as_of": "2026年2季度股票投资明细"},
            "updated_at": "2026-12-09T20:01:00+08:00",
        },
        "sectors:000001": {
            "payload": {"items": [{"name": "制造业", "weight": 50.0,
                                   "color": "#000"}],
                        "as_of": "2026-06-30"},
            "updated_at": None,
        },
    }
    monkeypatch.setattr(snapshot_store, "load_all", lambda: payload)
    fs.restore_persisted_snapshots()
    assert fs._PROVENANCE[f"holdings:{CODE}"]["fetched_at"] == \
        "2026-12-09T20:01:00+08:00"
    # 无快照时间不登记，宁可未知也不用恢复时刻冒充。
    assert f"sectors:{CODE}" not in fs._PROVENANCE
    # 清理恢复写入的 last-good，避免串到其他测试。
    for key in (f"holdings:{CODE}:last_good", f"sectors:{CODE}:last_good"):
        fs._CACHE.pop(key, None)
    fs._HOLDINGS_AS_OF.pop(CODE, None)
    fs._SECTORS_AS_OF.pop(CODE, None)


def test_disk_roster_provenance_discloses_snapshot():
    roster = fs.FundRoster([_summary()], source="disk",
                           as_of=time.time() - 86400)
    nav = _nav_frame()
    with patch.object(fs, "_load_fund_list", return_value=roster), \
            patch.object(fs, "_is_etf_code", return_value=False), \
            patch.object(fs, "_fetch_nav_history", return_value=nav), \
            patch.object(fs, "_fetch_real_holdings", return_value=None), \
            patch.object(fs, "_fetch_real_sectors", return_value=None), \
            patch.object(fs, "_fetch_basic_info", return_value={}):
        detail = fs.get_by_code(CODE)
    by_module = {item.module: item for item in detail.data_provenance}
    assert "落盘名录快照" in by_module["roster"].source
    assert by_module["roster"].fetched_at is not None
    assert "旧快照" in by_module["roster"].note
    # 基本信息无数据：不声称来源。
    assert by_module["basic"].source is None
    assert by_module["basic"].fetched_at is None
    # 净值 mock 未入缓存：确定性来源可披露，抓取时间未知不编造。
    assert by_module["nav"].source == fs._NAV_SOURCE
    assert by_module["nav"].fetched_at is None
