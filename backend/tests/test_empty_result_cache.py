"""空结果退避、真实快照兜底与返回边界的新鲜度回归测试。"""

import time
from datetime import date
from functools import partial
from unittest.mock import Mock, patch

import pandas as pd
import pytest

from models.fund import FundSummary
from services import fund_service as fs

CODE = "000001"
OLD_DATE = "2026-09-18"


@pytest.fixture(autouse=True)
def upstream(monkeypatch, tmp_path):
    call = Mock()
    monkeypatch.setattr(fs, "_call_akshare", call)
    monkeypatch.setattr(fs, "_CACHE", {})
    monkeypatch.setattr(fs, "_HOLDINGS_AS_OF", {})
    monkeypatch.setattr(fs, "_SECTORS_AS_OF", {})
    monkeypatch.setattr(fs, "_persist_snapshot", Mock())
    monkeypatch.setattr(fs, "_FUND_LIST_DISK_CACHE_PATH", tmp_path / "fund_list.json")
    monkeypatch.setattr(fs, "_build_enrichment_lookup", lambda: {})
    monkeypatch.setattr(fs, "_etf_registry", lambda: {})
    with patch.dict(fs._last_nav_fetch):
        yield call


@pytest.fixture
def nav_status(monkeypatch):
    days = [d.date() for d in pd.bdate_range("2026-01-01", "2026-12-31")]
    monkeypatch.setattr(fs, "_trade_calendar", Mock(return_value=days))
    status = Mock(wraps=partial(fs.nav_data_status, today=date(2026, 12, 11)))
    monkeypatch.setattr(fs, "nav_data_status", status)
    return status


def _fund():
    return FundSummary(
        code=CODE, name="华夏成长混合", company="华夏", type="混合型",
        nav=1.2345, nav_date=OLD_DATE, nav_status="fresh",
        change_pct=0.5, one_year_return=0.1, risk_level=None, size="-", heat=None,
    )


def _assert_short(key):
    assert 0 < fs._CACHE[key][1] - time.time() <= 61


@pytest.mark.parametrize(("kind", "bad"), [
    ("holdings", pd.DataFrame()),
    ("holdings", pd.DataFrame([{"季度": "2026年3季度", "占净值比例": 5.0}])),
    ("holdings", pd.DataFrame([{"季度": "2026年3季度", "股票名称": "甲", "占净值比例": None}])),
    ("sectors", pd.DataFrame([{"行业类别": "制造业", "截止时间": "2026-09-30"}])),
    ("sectors", pd.DataFrame([{"行业类别": "制造业", "占净值比例": 5.0}])),
    ("sectors", pd.DataFrame([{"行业类别": "制造业", "占净值比例": 5.0, "截止时间": "未知"}])),
    ("sectors", pd.DataFrame([{"行业类别": "制造业", "占净值比例": 0, "截止时间": "2026-09-30"}])),
])
def test_unusable_report_keeps_last_good_and_retries_after_backoff(kind, bad, upstream):
    if kind == "holdings":
        fetch, as_of = fs._fetch_real_holdings, fs._HOLDINGS_AS_OF
        good = pd.DataFrame([{
            "股票名称": "中际旭创", "股票代码": "300308",
            "季度": "2026年2季度", "占净值比例": 6.45,
        }])
    else:
        fetch, as_of = fs._fetch_real_sectors, fs._SECTORS_AS_OF
        good = pd.DataFrame([{
            "行业类别": "制造业", "截止时间": "2026-06-30", "占净值比例": 50.0,
        }])

    key = f"{kind}:{CODE}"
    marker = f"{key}:empty_backoff"
    upstream.side_effect = [good, bad, good]
    previous = fetch(CODE)
    assert previous
    original_period = as_of[CODE]
    del fs._CACHE[key]

    assert fetch(CODE) is previous
    assert as_of[CODE] == original_period
    assert key not in fs._CACHE
    _assert_short(marker)
    assert fetch(CODE) is previous
    assert upstream.call_count == 2
    assert fs._persist_snapshot.call_count == 1

    fs._CACHE[marker] = (True, time.time() - 1)
    recovered = fetch(CODE)
    assert recovered and recovered is not previous
    assert upstream.call_count == 3
    assert fs._get_last_good(key) is recovered
    assert fs._CACHE[key][1] - time.time() > 86300
    assert marker not in fs._CACHE
    assert fs._persist_snapshot.call_count == 2


@pytest.mark.parametrize(("kind", "fetch"), [
    ("holdings", fs._fetch_real_holdings),
    ("sectors", fs._fetch_real_sectors),
])
def test_report_exception_retries_but_empty_frame_backs_off_without_snapshot(kind, fetch, upstream):
    key = f"{kind}:{CODE}"
    upstream.side_effect = [RuntimeError("offline"), pd.DataFrame()]
    assert fetch(CODE) is None
    assert key not in fs._CACHE
    assert f"{key}:empty_backoff" not in fs._CACHE
    assert fetch(CODE) is None
    assert upstream.call_count == 2
    assert key not in fs._CACHE
    _assert_short(f"{key}:empty_backoff")
    assert fetch(CODE) is None
    assert upstream.call_count == 2


def test_empty_fund_list_uses_disk_and_recomputes_status_on_cache_hits(upstream, nav_status):
    fs._write_fund_list_disk_cache([_fund()])
    upstream.return_value = pd.DataFrame(columns=["基金代码", "基金简称", "基金类型"])
    loaded = fs._load_fund_list()
    assert loaded[0].nav_date == OLD_DATE
    assert loaded[0].nav_status == "stale"
    assert fs._load_fund_list()[0].nav_status == "stale"
    upstream.assert_called_once()
    raw, expiry = fs._CACHE["fund_list"]
    assert raw[0].nav_status == "fresh"
    assert expiry - time.time() > 500
    assert fs._read_fund_list_disk_cache()[0].nav_status == "fresh"


@pytest.mark.parametrize("error", [False, True])
def test_fund_list_without_disk_cache_backs_off_on_empty_or_exception(error, upstream):
    if error:
        upstream.side_effect = RuntimeError("offline")
    else:
        upstream.return_value = pd.DataFrame(columns=["基金代码", "基金简称", "基金类型"])
    assert fs._load_fund_list() == []
    _assert_short("fund_list")
    assert fs._load_fund_list() == []
    upstream.assert_called_once()
    assert not fs._FUND_LIST_DISK_CACHE_PATH.exists()


def test_live_fund_list_recomputes_status_without_modifying_saved_items(upstream, nav_status, monkeypatch):
    upstream.return_value = pd.DataFrame([{
        "基金代码": CODE, "基金简称": "华夏成长混合", "基金类型": "混合型-偏股",
    }])
    monkeypatch.setattr(fs, "_is_etf_code", lambda code: False)
    monkeypatch.setattr(fs, "_build_enrichment_lookup", lambda: {
        CODE: {"nav": 1.2345, "nav_date": OLD_DATE, "nav_status": "fresh"},
    })
    assert fs._load_fund_list()[0].nav_status == "stale"
    assert fs._CACHE["fund_list"][0][0].nav_status == "fresh"
    assert fs._read_fund_list_disk_cache()[0].nav_status == "fresh"


@pytest.mark.parametrize("expected", ["empty", "failed"])
def test_empty_nav_history_has_short_ttl_and_preserves_fetch_status(expected, upstream):
    if expected == "failed":
        upstream.side_effect = RuntimeError("offline")
    else:
        # 两侧均有真实行，但日期不重合，合并过滤后为空。
        upstream.side_effect = [
            pd.DataFrame([{"净值日期": OLD_DATE, "单位净值": 1.2, "日增长率": 0.0}]),
            pd.DataFrame([{"净值日期": "2026-09-17", "累计净值": 1.5}]),
        ]
    first = fs._fetch_nav_history(CODE)
    assert first.empty and list(first.columns) == list(fs._NAV_COLUMNS)
    _assert_short(f"nav:{CODE}")
    assert fs._last_nav_fetch["status"] == expected
    outcome = fs.last_nav_fetch_status()
    reason = fs._last_nav_fetch["reason"]
    if expected == "failed":
        assert "offline" in reason

    fs._record_nav_fetch("000002", "ok")
    assert fs._fetch_nav_history(CODE).empty
    assert fs._last_nav_fetch["status"] == expected
    assert fs._last_nav_fetch["reason"] == reason
    assert fs.last_nav_fetch_status() == outcome
    assert upstream.call_count == (1 if expected == "failed" else 2)


def test_expired_rankings_recompute_status_without_starting_refresh(nav_status, monkeypatch):
    raw = _fund()
    fs._CACHE["rankings"] = ([raw], time.time() - 1)
    monkeypatch.setattr(fs, "_RANKINGS_RETRY_AT", time.monotonic() + 600)
    result = fs.rankings(limit=1)
    assert result[0].nav_date == OLD_DATE
    assert result[0].nav_status == "stale"
    assert raw.nav_status == "fresh"


def test_recompute_groups_dates_and_only_copies_changed_items(nav_status):
    old = _fund()
    correct = old.model_copy(update={"nav_status": "stale"})
    missing = old.model_copy(update={"nav_date": None})
    items = [old, correct, missing]
    result = fs._recompute_nav_status(items)
    assert [f.nav_status for f in result] == ["stale", "stale", "unknown"]
    assert nav_status.call_count == 1  # 同观测日只算一次，无日期不算
    assert result[1] is correct
    assert old.nav_status == missing.nav_status == "fresh"
    assert fs._recompute_nav_status(result) is result


# 在 autouse fixture 替换函数前保留真实实现。
_real_build_enrichment_lookup = fs._build_enrichment_lookup
_real_etf_registry = fs._etf_registry


def _assert_mapping_backoff(fetch, key, upstream, calls, previous=None):
    for _ in range(2):
        result = fetch()
        if previous is None:
            assert result == {}
        else:
            assert result is previous
        assert fs._get_last_good(key) is previous
        assert key not in fs._CACHE
        _assert_short(f"{key}:empty_backoff")
        assert upstream.call_count == calls


def _retry_after_backoff(fetch, key, ttl):
    marker = f"{key}:empty_backoff"
    fs._CACHE[marker] = (True, time.time() - 1)
    recovered = fetch()
    assert recovered
    assert fs._get_last_good(key) is recovered
    assert marker not in fs._CACHE
    assert ttl - 5 < fs._CACHE[key][1] - time.time() <= ttl
    assert fetch() is recovered
    return recovered


@pytest.mark.parametrize("bad", [
    None,
    RuntimeError("offline"),
    pd.DataFrame(),
    pd.DataFrame([{"单位净值": 1.2345}]),
    pd.DataFrame({"基金代码": [" ", None, pd.NA]}),
])
def test_enrichment_lookup_backs_off_and_recovers(bad, upstream, nav_status):
    key = "enrichment_lookup"
    fetch = _real_build_enrichment_lookup
    good = pd.DataFrame([{
        "基金代码": CODE, "单位净值": 1.2345, "日增长率": 0.5, "近1年": 10.0, "日期": OLD_DATE,
    }])
    upstream.side_effect = [bad, good, RuntimeError("offline")]

    _assert_mapping_backoff(fetch, key, upstream, 1)
    recovered = _retry_after_backoff(fetch, key, 3600)
    assert recovered[CODE]["nav"] == pytest.approx(1.2345)
    assert upstream.call_count == 2

    del fs._CACHE[key]
    _assert_mapping_backoff(fetch, key, upstream, 3, recovered)


@pytest.mark.parametrize("bad", [
    RuntimeError("offline"),
    pd.DataFrame(),
    pd.DataFrame([{"基金代码": "510300"}]),
    pd.DataFrame([{"基金代码": None, f"{OLD_DATE}-单位净值": "4.5793"}]),
])
def test_etf_registry_backs_off_and_recovers(bad, upstream, monkeypatch):
    monkeypatch.setattr(fs, "_etf_registry", _real_etf_registry)
    key = "etf_registry"
    fetch = fs._etf_registry
    good = pd.DataFrame([{"基金代码": "510300", f"{OLD_DATE}-单位净值": "4.5793"}])
    upstream.side_effect = [bad, good, RuntimeError("offline")]

    _assert_mapping_backoff(fetch, key, upstream, 1)
    assert fs._is_etf_code("510300") is None
    assert upstream.call_count == 1
    recovered = _retry_after_backoff(fetch, key, fs._ETF_REGISTRY_TTL)
    assert fs._is_etf_code("510300") is True
    assert fs._is_etf_code(CODE) is False
    assert upstream.call_count == 2

    del fs._CACHE[key]
    _assert_mapping_backoff(fetch, key, upstream, 3, recovered)
    assert fs._is_etf_code("510300") is True
    assert upstream.call_count == 3


@pytest.mark.parametrize("failures", [
    [RuntimeError("offline"), RuntimeError("offline")],
    [pd.DataFrame(), pd.DataFrame()],
    [pd.DataFrame([{"item": " ", "value": "甲"}]), pd.DataFrame([{"item": None, "value": "乙"}])],
])
@pytest.mark.parametrize("use_backup", [False, True])
def test_basic_info_backs_off_and_recovers(failures, use_backup, upstream, monkeypatch):
    monkeypatch.setattr(fs.ak, "fund_individual_info_em", Mock(), raising=False)
    monkeypatch.setattr(fs.ak, "fund_individual_basic_info_xq", Mock(), raising=False)
    key = f"basic:{CODE}"
    fetch = partial(fs._fetch_basic_info, CODE)
    good = pd.DataFrame([
        {"item": " ", "value": "忽略"},
        {"item": "基金经理", "value": "张三"},
    ])
    retry = [pd.DataFrame(), good] if use_backup else [good]
    upstream.side_effect = [*failures, *retry, *failures]

    _assert_mapping_backoff(fetch, key, upstream, 2)
    assert upstream.call_args_list[0].args[0] is fs.ak.fund_individual_info_em
    assert upstream.call_args_list[1].args[0] is fs.ak.fund_individual_basic_info_xq
    recovered = _retry_after_backoff(fetch, key, fs._DEFAULT_TTL_SECONDS)
    assert recovered == {"基金经理": "张三"}
    assert upstream.call_count == 2 + len(retry)

    del fs._CACHE[key]
    _assert_mapping_backoff(fetch, key, upstream, 4 + len(retry), recovered)
