import json
from datetime import datetime, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from models.fund import FundSummary
from models.market import MarketIndex
from services import data_status_service, fund_service, market_service
from services.fund_service import FundRoster


NOW = 1_800_000_000
EARLIER = "2026-12-10T08:00:00+00:00"
LATER = "2026-12-11T09:30:00+00:00"

MODULE_ORDER = [
    "fund_list",
    "rankings",
    "market_indices",
    "nav",
    "holdings",
]

MODULE_FIELDS = {
    "module",
    "label",
    "status",
    "is_snapshot",
    "item_count",
    "last_success_at",
    "latest_observation_date",
    "cache_expires_at",
    "source",
    "note",
}


@pytest.fixture(autouse=True)
def isolated_state(monkeypatch):
    # 隔离进程中的真实缓存和最近一次取数结局，避免测试顺序影响结果。
    monkeypatch.setattr(fund_service, "_CACHE", {})
    monkeypatch.setattr(fund_service, "_PROVENANCE", {})
    monkeypatch.setattr(fund_service, "_HOLDINGS_AS_OF", {})
    monkeypatch.setattr(fund_service, "_SECTORS_AS_OF", {})
    monkeypatch.setattr(
        fund_service,
        "last_nav_fetch_status",
        lambda: {"code": None, "status": "unknown", "reason": None},
    )
    monkeypatch.delenv("SNAPSHOT_DATABASE_URL", raising=False)


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(
        timespec="seconds"
    )


def _fund(code="110022", nav_date=None, snapshot_at=None):
    return FundSummary(
        code=code,
        name=f"测试基金{code}",
        company="测试公司",
        type="股票型",
        size="-",
        nav_date=nav_date,
        snapshot_at=snapshot_at,
    )


def _market_index():
    return MarketIndex(
        code="000001",
        name="上证指数",
        value="3500.00",
        change="0.52",
        up=True,
    )


def _nav_frame(dates):
    count = len(dates)
    return pd.DataFrame(
        {
            "净值日期": pd.to_datetime(dates),
            "单位净值": [1.23] * count,
            "累计净值": [1.56] * count,
            "日增长率": [0.12] * count,
        }
    )


def _module(name):
    result = data_status_service.data_status(now=NOW)
    return next(item for item in result["modules"] if item["module"] == name)


def test_empty_cache():
    result = data_status_service.data_status(now=NOW)

    assert result["generated_at"] == (
        datetime.fromtimestamp(NOW).astimezone().isoformat(timespec="seconds")
    )
    assert [item["module"] for item in result["modules"]] == MODULE_ORDER
    assert [item["label"] for item in result["modules"]] == [
        "基金列表",
        "排行榜",
        "市场指数",
        "基金净值",
        "基金持仓",
    ]

    for item in result["modules"]:
        assert set(item) == MODULE_FIELDS
        assert item["status"] == "unavailable"
        assert item["is_snapshot"] is False
        assert item["last_success_at"] is None
        assert item["latest_observation_date"] is None
        assert item["cache_expires_at"] is None
        assert item["source"] is None
        assert item["note"]

    modules = {item["module"]: item for item in result["modules"]}
    assert modules["fund_list"]["item_count"] is None
    assert modules["rankings"]["item_count"] is None
    assert modules["market_indices"]["item_count"] is None
    assert modules["nav"]["item_count"] == 0
    assert modules["holdings"]["item_count"] == 0

    assert result["snapshot_store"] == {
        "configured": False,
        "note": "未配置持久化快照库，重启后仅靠进程内缓存重新抓取",
    }

    definitions = "".join(result["definitions"])
    assert "不触发上游抓取" in definitions
    assert "last_success_at" in definitions
    assert "latest_observation_date" in definitions
    assert "stale" in definitions
    assert "null" in definitions


@pytest.mark.parametrize(
    ("database_url", "configured"),
    [
        ("", False),
        ("postgresql://test_user:private_password@localhost/test_db", True),
    ],
)
def test_snapshot_store_configuration(monkeypatch, database_url, configured):
    monkeypatch.setenv("SNAPSHOT_DATABASE_URL", database_url)

    result = data_status_service.data_status(now=NOW)

    assert result["snapshot_store"]["configured"] is configured
    assert all(
        item["status"] == "unavailable" for item in result["modules"]
    )

    if configured:
        assert "不连库探活" in result["snapshot_store"]["note"]
        response_text = json.dumps(result, ensure_ascii=False)
        assert database_url not in response_text
        assert "private_password" not in response_text
    else:
        assert "未配置持久化快照库" in result["snapshot_store"]["note"]


def test_fund_list_live():
    roster = FundRoster(
        [
            _fund("110022", "2026-12-10"),
            _fund("000001", None),
            _fund("000002", "2026-12-11"),
        ],
        source="live",
        as_of=NOW - 300,
    )
    fund_service._CACHE["fund_list"] = (roster, NOW + 600)

    item = _module("fund_list")

    assert item["status"] == "available"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 3
    assert item["last_success_at"] == _iso(NOW - 300)
    assert item["latest_observation_date"] == "2026-12-11"
    assert item["cache_expires_at"] == _iso(NOW + 600)
    assert item["source"] == "东方财富基金名录（AKShare fund_name_em）"
    assert item["note"] is None


def test_fund_list_disk():
    roster = FundRoster(
        [_fund("110022", "2026-12-10")],
        source="disk",
        as_of=NOW - 86400,
    )
    fund_service._CACHE["fund_list"] = (roster, NOW + 600)

    item = _module("fund_list")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert item["item_count"] == 1
    assert item["last_success_at"] == _iso(NOW - 86400)
    assert item["source"] == "本地落盘快照（上次成功拉取的基金列表）"
    assert "落盘" in item["note"]


@pytest.mark.parametrize("expiry", [NOW - 1, NOW])
def test_fund_list_expired_live(expiry):
    roster = FundRoster(
        [_fund()],
        source="live",
        as_of=NOW - 3600,
    )
    fund_service._CACHE["fund_list"] = (roster, expiry)

    item = _module("fund_list")

    assert item["status"] == "stale"
    # 列表的快照标记取决于来源，过期不会改变原始抓取来源。
    assert item["is_snapshot"] is False
    assert item["latest_observation_date"] is None
    assert item["cache_expires_at"] == _iso(expiry)
    assert "缓存已过期" in item["note"]


def test_fund_list_empty():
    roster = FundRoster([], source="empty", as_of=None)
    fund_service._CACHE["fund_list"] = (roster, NOW + 60)

    item = _module("fund_list")

    assert item["status"] == "unavailable"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 0
    assert item["last_success_at"] is None
    assert item["cache_expires_at"] == _iso(NOW + 60)
    assert item["note"] == "基金列表缓存为空（上游拉取失败且无落盘快照）"


def test_fund_list_plain_list_has_no_recorded_source():
    fund_service._CACHE["fund_list"] = ([_fund()], NOW + 100)

    item = _module("fund_list")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert item["source"] is None
    assert item["last_success_at"] is None
    assert "列表保存时刻未知" in item["note"]


def test_fund_list_disk_expired_without_saved_time():
    roster = FundRoster([_fund()], source="disk", as_of=None)
    fund_service._CACHE["fund_list"] = (roster, NOW - 1)

    item = _module("fund_list")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert "落盘旧列表" in item["note"]
    assert "缓存已过期" in item["note"]
    assert "列表保存时刻未知" in item["note"]


def test_rankings_live_without_provenance():
    fund_service._CACHE["rankings"] = (
        [
            _fund("110022", "2026-12-10"),
            _fund("000001", "2026-12-11"),
            _fund("000002", None),
        ],
        NOW + 3600,
    )

    item = _module("rankings")

    assert item["status"] == "available"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 3
    assert item["latest_observation_date"] == "2026-12-11"
    assert item["last_success_at"] is None
    assert item["cache_expires_at"] == _iso(NOW + 3600)
    assert item["source"] == "东方财富基金排行榜（AKShare）"
    assert "未登记抓取时刻" in item["note"]


@pytest.mark.parametrize("has_empty_current", [False, True])
def test_rankings_last_good(has_empty_current):
    if has_empty_current:
        fund_service._CACHE["rankings"] = ([], NOW + 60)

    fund_service._CACHE["rankings:last_good"] = (
        [_fund("110022", "2026-12-09")],
        NOW + 86400,
    )

    item = _module("rankings")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert item["item_count"] == 1
    assert item["last_success_at"] is None
    assert item["latest_observation_date"] == "2026-12-09"
    assert item["cache_expires_at"] == _iso(NOW + 86400)
    assert "上次成功" in item["note"]


def test_rankings_persistent_snapshot():
    fund_service._CACHE["rankings"] = (
        [
            _fund("110022", "2026-12-10", EARLIER),
            _fund("000001", "2026-12-11", LATER),
            _fund("000002", None),
        ],
        NOW + 3600,
    )

    item = _module("rankings")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert item["last_success_at"] == LATER
    assert item["latest_observation_date"] == "2026-12-11"
    assert "未登记抓取时刻" not in (item["note"] or "")


def test_rankings_expired_current_takes_priority():
    fund_service._CACHE["rankings"] = (
        [_fund("110022", "2026-12-11")],
        NOW - 1,
    )
    fund_service._CACHE["rankings:last_good"] = (
        [_fund("000001", "2026-12-09")],
        NOW + 86400,
    )

    item = _module("rankings")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert item["latest_observation_date"] == "2026-12-11"
    assert item["cache_expires_at"] == _iso(NOW - 1)


def test_market_indices_available():
    fund_service._CACHE["market_indices"] = (
        [_market_index()],
        NOW + 120,
    )

    item = _module("market_indices")

    assert item["status"] == "available"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 1
    assert item["latest_observation_date"] is None
    assert item["last_success_at"] is None
    assert item["cache_expires_at"] == _iso(NOW + 120)
    assert item["source"] == "新浪/东方财富指数行情（AKShare）"
    assert "指数条目不带观测日期" in item["note"]
    assert "市场指数未登记抓取时刻" in item["note"]


def test_market_indices_expired():
    fund_service._CACHE["market_indices"] = (
        [_market_index()],
        NOW - 1,
    )

    item = _module("market_indices")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True
    assert item["item_count"] == 1
    assert item["cache_expires_at"] == _iso(NOW - 1)
    assert item["last_success_at"] is None
    assert item["latest_observation_date"] is None


def test_market_indices_empty():
    fund_service._CACHE["market_indices"] = ([], NOW + 30)

    item = _module("market_indices")

    assert item["status"] == "unavailable"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 0
    assert item["cache_expires_at"] == _iso(NOW + 30)
    assert item["note"] == "进程内尚无市场指数缓存"


def test_nav_aggregates_frames_and_provenance(monkeypatch):
    fund_service._CACHE.update(
        {
            "nav:110022": (
                _nav_frame(["2026-12-08", "2026-12-10"]),
                NOW + 600,
            ),
            "nav:000001": (
                _nav_frame(["2026-12-11", "2026-12-09"]),
                NOW - 1,
            ),
            "nav:000002": (pd.DataFrame(), NOW + 30),
            "nav:000003:last_good": (
                _nav_frame(["2026-12-12"]),
                NOW + 3600,
            ),
        }
    )
    fund_service._PROVENANCE.update(
        {
            "nav:110022": {
                "source": "净值来源甲",
                "fetched_at": EARLIER,
            },
            "nav:000001": {
                "source": "净值来源乙",
                "fetched_at": LATER,
            },
            "holdings:110022": {
                "source": "持仓来源",
                "fetched_at": "2026-12-12T09:30:00+00:00",
            },
        }
    )
    monkeypatch.setattr(
        fund_service,
        "last_nav_fetch_status",
        lambda: {"code": "110022", "status": "ok", "reason": None},
    )

    item = _module("nav")

    assert item["status"] == "available"
    assert item["is_snapshot"] is False
    # nav:000001 缓存已过期，不计入可用数与观测日期。
    assert item["item_count"] == 1
    assert item["latest_observation_date"] == "2026-12-10"
    assert "另有 1 只基金净值缓存已过期" in item["note"]
    assert item["last_success_at"] == LATER
    assert item["source"] == "净值来源乙"
    assert item["cache_expires_at"] is None
    assert "另有 1 只基金最近取数失败或无数据（空结果短缓存）" in item["note"]
    assert "最近一次净值取数：110022 ok" in item["note"]


def test_nav_without_cache():
    item = _module("nav")

    assert item["status"] == "unavailable"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 0
    assert item["last_success_at"] is None
    assert item["latest_observation_date"] is None
    assert item["source"] is None
    assert "尚无可用净值缓存" in item["note"]
    assert "按需抓取" in item["note"]
    assert "unknown" not in item["note"]


def test_nav_only_empty_frames_preserves_success_record(monkeypatch):
    fund_service._CACHE["nav:110022"] = (pd.DataFrame(), NOW + 30)
    fund_service._PROVENANCE["nav:110022"] = {
        "source": "净值来源",
        "fetched_at": EARLIER,
    }
    monkeypatch.setattr(
        fund_service,
        "last_nav_fetch_status",
        lambda: {
            "code": "110022",
            "status": "failed",
            "reason": "测试失败",
        },
    )

    item = _module("nav")

    assert item["status"] == "unavailable"
    assert item["item_count"] == 0
    assert item["last_success_at"] == EARLIER
    assert item["source"] == "净值来源"
    assert "另有 1 只基金" in item["note"]
    assert "最近一次净值取数：110022 failed" in item["note"]


def test_nav_skips_invalid_frames():
    fund_service._CACHE.update(
        {
            "nav:110022": (
                _nav_frame(["2026-12-10"]),
                NOW + 100,
            ),
            "nav:000001": (object(), NOW + 100),
            "nav:000002": (
                pd.DataFrame({"其他列": ["2026-12-12"]}),
                NOW + 100,
            ),
            "nav:000003": ("损坏的条目",),
            "nav:000004": None,
        }
    )

    item = _module("nav")

    assert item["status"] == "available"
    assert item["item_count"] == 1
    assert item["latest_observation_date"] == "2026-12-10"
    assert item["last_success_at"] is None
    assert item["source"] is None


def test_holdings_with_report_period_and_sectors():
    fund_service._CACHE.update(
        {
            "holdings:110022": ([{"股票名称": "测试股票"}], NOW + 86400),
            "holdings:110022:last_good": (
                [{"股票名称": "测试股票"}],
                NOW + 864000,
            ),
            "holdings:000001:empty_backoff": ([True], NOW + 30),
            "holdings:000002": ([], NOW + 30),
            "sectors:110022": ([{"行业名称": "制造业"}], NOW + 86400),
            "sectors:110022:last_good": (
                [{"行业名称": "制造业"}],
                NOW + 864000,
            ),
            "sectors:000001:empty_backoff": ([True], NOW + 30),
        }
    )
    fund_service._PROVENANCE.update(
        {
            "holdings:000001": {
                "source": "持仓来源甲",
                "fetched_at": EARLIER,
            },
            "holdings:110022": {
                "source": "持仓来源乙",
                "fetched_at": LATER,
            },
            "sectors:110022": {
                "source": "行业来源",
                "fetched_at": "2026-12-12T09:30:00+00:00",
            },
        }
    )
    fund_service._HOLDINGS_AS_OF.update(
        {
            "000001": "2026年1季度股票投资明细",
            "110022": "2026年2季度股票投资明细",
        }
    )
    fund_service._SECTORS_AS_OF["110022"] = "2026年2季度行业配置"

    item = _module("holdings")

    assert item["status"] == "available"
    assert item["is_snapshot"] is False
    assert item["item_count"] == 1
    assert item["last_success_at"] == LATER
    assert item["source"] == "持仓来源乙"
    assert item["latest_observation_date"] is None
    assert item["cache_expires_at"] is None
    assert "最近抓取基金的报告期：2026年2季度股票投资明细" in item["note"]
    assert "2026年1季度股票投资明细" not in item["note"]
    assert "行业配置缓存 1 只基金" in item["note"]
    assert "持仓为定期披露数据" in item["note"]
    assert "重启后持仓可能来自持久化快照恢复" in item["note"]


def test_holdings_last_good_only():
    fund_service._CACHE["holdings:110022:last_good"] = (
        [{"股票名称": "测试股票"}],
        NOW + 864000,
    )

    item = _module("holdings")

    assert item["status"] == "stale"
    assert item["is_snapshot"] is True  # 仅有 last_good，确知是快照
    assert item["item_count"] == 1  # 快照涉及的基金数
    assert item["last_success_at"] is None
    assert item["latest_observation_date"] is None
    assert item["cache_expires_at"] is None
    assert item["source"] is None
    assert "仅有上次成功快照" in item["note"]
    assert "重启后持仓可能来自持久化快照恢复" not in item["note"]


def test_holdings_backoff_and_sectors_do_not_count_as_holdings():
    fund_service._CACHE.update(
        {
            "holdings:110022:empty_backoff": ([True], NOW + 30),
            "sectors:110022": ([{"行业名称": "制造业"}], NOW + 86400),
            "sectors:000001:last_good": ([{"行业名称": "金融业"}], NOW + 86400),
        }
    )

    item = _module("holdings")

    assert item["status"] == "unavailable"
    assert item["item_count"] == 0
    assert "行业配置缓存 1 只基金" in item["note"]


def test_holdings_snapshot_description_is_not_observation_date():
    fund_service._CACHE["holdings:110022"] = (
        [{"股票名称": "测试股票"}],
        NOW + 86400,
    )
    fund_service._PROVENANCE["holdings:110022"] = {
        "source": "持仓来源",
        "fetched_at": EARLIER,
    }
    fund_service._HOLDINGS_AS_OF["110022"] = "快照生成于 2026-12-10"

    item = _module("holdings")

    assert item["status"] == "available"
    assert item["is_snapshot"] is False
    assert item["last_success_at"] == EARLIER
    assert item["latest_observation_date"] is None
    assert "最近抓取基金的报告期：快照生成于 2026-12-10" in item["note"]


def test_data_status_does_not_trigger_fetches(monkeypatch):
    calls = []

    def forbidden(*args, **kwargs):
        # 同时记录调用，防止模块级异常隔离吞掉断言后产生误通过。
        calls.append((args, kwargs))
        raise AssertionError("状态接口不得触发上游抓取")

    for name in ("list_all", "rankings", "nav_history", "get_by_code"):
        monkeypatch.setattr(fund_service, name, forbidden)

    monkeypatch.setattr(market_service, "indices", forbidden)

    result = data_status_service.data_status(now=NOW)

    assert calls == []
    assert len(result["modules"]) == 5
    assert all(
        item["status"] == "unavailable" for item in result["modules"]
    )
    assert all(
        "状态读取失败" not in (item["note"] or "")
        for item in result["modules"]
    )


def test_data_status_does_not_modify_cache():
    frame = _nav_frame(["2026-12-11", "2026-12-09"])
    original_frame = frame.copy(deep=True)
    fund_service._CACHE["nav:110022"] = (frame, NOW - 100)
    fund_service._CACHE["rankings"] = ([_fund()], NOW - 100)
    fund_service._PROVENANCE["nav:110022"] = {
        "source": "净值来源",
        "fetched_at": LATER,
    }

    original_cache = fund_service._CACHE.copy()
    original_provenance = {
        key: value.copy()
        for key, value in fund_service._PROVENANCE.items()
    }

    data_status_service.data_status(now=NOW)

    assert fund_service._CACHE.keys() == original_cache.keys()
    for key, entry in original_cache.items():
        assert fund_service._CACHE[key] is entry

    assert fund_service._PROVENANCE == original_provenance
    pd.testing.assert_frame_equal(frame, original_frame)


def test_data_status_api():
    from main import app

    # 路由由应用入口统一注册，避免在测试中临时注册掩盖集成遗漏。
    # 不进入上下文管理器，防止 lifespan 预热触发外部请求。
    client = TestClient(app)
    try:
        response = client.get("/api/data-status")
    finally:
        client.close()

    assert response.status_code == 200

    result = response.json()
    assert set(result) == {
        "generated_at",
        "modules",
        "snapshot_store",
        "definitions",
    }
    assert datetime.fromisoformat(result["generated_at"]).tzinfo is not None
    assert [item["module"] for item in result["modules"]] == MODULE_ORDER

    for item in result["modules"]:
        assert set(item) == MODULE_FIELDS
        assert item["status"] in {"available", "stale", "unavailable"}
        assert isinstance(item["is_snapshot"], bool)

    assert isinstance(result["snapshot_store"]["configured"], bool)
    assert isinstance(result["snapshot_store"]["note"], str)
    assert isinstance(result["definitions"], list)
    assert result["definitions"]


@pytest.mark.parametrize(
    "bad_entry",
    [
        (object(), NOW + 100),
        None,
        (),
        ("错误类型",),
        ([], "无效过期时间"),
        ([], float("nan")),
        ([], float("inf")),
    ],
)
def test_bad_cache_entry_does_not_break_overview(bad_entry):
    fund_service._CACHE["fund_list"] = bad_entry
    fund_service._CACHE["market_indices"] = (
        [_market_index()],
        NOW + 120,
    )

    result = data_status_service.data_status(now=NOW)

    assert len(result["modules"]) == 5
    assert [item["module"] for item in result["modules"]] == MODULE_ORDER

    modules = {item["module"]: item for item in result["modules"]}
    assert set(modules["fund_list"]) == MODULE_FIELDS
    assert modules["fund_list"]["status"] == "unavailable"
    assert modules["market_indices"]["status"] == "available"


def test_module_exception_is_isolated(monkeypatch):
    def broken_nav_status():
        raise RuntimeError("异常详情不应出现在接口响应中")

    monkeypatch.setattr(
        fund_service,
        "last_nav_fetch_status",
        broken_nav_status,
    )
    fund_service._CACHE["nav:110022"] = (
        _nav_frame(["2026-12-11"]),
        NOW + 600,
    )
    fund_service._CACHE["rankings"] = ([_fund()], NOW + 3600)

    result = data_status_service.data_status(now=NOW)

    assert len(result["modules"]) == 5
    modules = {item["module"]: item for item in result["modules"]}

    assert modules["nav"] == {
        "module": "nav",
        "label": "基金净值",
        "status": "unavailable",
        "is_snapshot": False,
        "item_count": None,
        "last_success_at": None,
        "latest_observation_date": None,
        "cache_expires_at": None,
        "source": None,
        "note": "状态读取失败：RuntimeError",
    }
    assert modules["rankings"]["status"] == "available"
    assert "异常详情不应出现在接口响应中" not in json.dumps(
        result, ensure_ascii=False
    )


def _module_by_name(result, name):
    return next(m for m in result["modules"] if m["module"] == name)


def test_expired_nav_and_holdings_cache_not_available():
    frame = pd.DataFrame({"净值日期": pd.to_datetime(["2026-12-11"]), "累计净值": [1.0]})
    fund_service._CACHE["nav:000001"] = (frame, NOW - 1)
    fund_service._CACHE["holdings:000001"] = ([{"code": "x"}], NOW - 1)
    result = data_status_service.data_status(now=NOW)
    nav = _module_by_name(result, "nav")
    assert nav["status"] == "stale" and nav["item_count"] == 0
    assert "已过期" in nav["note"]
    holdings = _module_by_name(result, "holdings")
    assert holdings["status"] == "stale" and holdings["item_count"] == 0


def test_holdings_only_last_good_is_snapshot_with_count():
    fund_service._CACHE["holdings:000001:last_good"] = ([{"code": "x"}], NOW + 3600)
    holdings = _module_by_name(data_status_service.data_status(now=NOW), "holdings")
    assert holdings["status"] == "stale"
    assert holdings["is_snapshot"] is True
    assert holdings["item_count"] == 1


def test_latest_provenance_compares_moments_across_timezones():
    fund_service._PROVENANCE["nav:000001"] = {
        "source": "A", "fetched_at": "2026-11-23T12:00:00+08:00",
    }
    fund_service._PROVENANCE["nav:000002"] = {
        "source": "B", "fetched_at": "2026-11-23T06:00:00+00:00",
    }
    code, source, _ = data_status_service._latest_provenance("nav:")
    assert (code, source) == ("000002", "B")  # B 实际晚 2 小时
