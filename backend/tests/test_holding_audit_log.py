"""V4 第五批 1：交易变更审计日志。

持仓增/删/改/卖出（含定投生成）逐笔留痕，与变更同事务；组合收益
对账依据审计日志检出删改，而不是只靠快照成本差间接猜测。
"""

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from api import portfolio as portfolio_api
from models.portfolio import DripCreate, HoldingCreate, SellRequest
from services import portfolio_service as service


@pytest.fixture
def db(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "portfolio.db")
    database.init_db()
    monkeypatch.setattr(service, "_resolve_fund_name", lambda code, name: name)
    # 快照刷新与审计无关，隔离掉避免净值查询。
    monkeypatch.setattr(service, "_record_snapshot_after_write", lambda: None)
    return database


def _payload(**overrides):
    data = dict(
        fund_code="000001", fund_name="测试基金", fund_type="股票型",
        buy_date="2026-08-01", buy_amount=100, buy_nav=1, shares=100, fee=1,
    )
    data.update(overrides)
    return HoldingCreate(**data)


def _actions():
    return [e["action"] for e in reversed(service.list_holding_audit_log())]


def test_full_lifecycle_is_audited(db):
    created = service.add_holding(_payload())
    service.update_holding(created.id, _payload(buy_amount=120, notes="改过"))
    service.mark_sold(
        created.id, SellRequest(sell_date="2026-09-01", sell_nav=2)
    )
    assert service.delete_holding(created.id) is True

    assert _actions() == ["create", "update", "sell", "delete"]
    events = list(reversed(service.list_holding_audit_log(holding_id=created.id)))
    assert events[0]["before"] is None
    assert events[0]["after"]["buy_amount"] == 100
    assert events[1]["before"]["buy_amount"] == 100
    assert events[1]["after"]["buy_amount"] == 120
    assert events[1]["after"]["notes"] == "改过"
    assert events[2]["before"]["is_sold"] == 0
    assert events[2]["after"]["is_sold"] == 1
    assert events[2]["after"]["sell_amount"] == 200  # 份额×卖出净值自动算
    # 删除后持仓不存在，但审计保留被删全行。
    assert events[3]["before"]["sell_amount"] == 200
    assert events[3]["after"] is None
    assert service.get_holding(created.id) is None
    assert all(e["recorded_at"] for e in events)


def test_failed_operations_leave_no_audit(db):
    created = service.add_holding(_payload())
    service.mark_sold(created.id, SellRequest(sell_date="2026-09-01", sell_nav=2))
    with pytest.raises(ValueError):
        service.mark_sold(
            created.id, SellRequest(sell_date="2026-09-02", sell_nav=2)
        )
    assert service.delete_holding(99999) is False
    assert service.update_holding(99999, _payload()) is None
    assert _actions() == ["create", "sell"]


def test_audit_failure_rolls_back_the_mutation(db, monkeypatch):
    """审计写不进去时变更必须一起回滚，不许产生无痕变更。"""
    created = service.add_holding(_payload())

    def boom(*args, **kwargs):
        raise RuntimeError("audit store down")

    original = service._record_audit
    monkeypatch.setattr(service, "_record_audit", boom)
    with pytest.raises(RuntimeError):
        service.delete_holding(created.id)
    monkeypatch.setattr(service, "_record_audit", original)
    # 持仓还在，且没有 delete 审计行（事务整体回滚）。
    conn = database.get_connection()
    try:
        assert conn.execute(
            "SELECT COUNT(*) AS c FROM holdings WHERE id = ?", [created.id]
        ).fetchone()["c"] == 1
    finally:
        conn.close()
    assert _actions() == ["create"]


def test_drip_creation_is_audited_per_lot(db, monkeypatch):
    monkeypatch.setattr(
        service.fund_service, "_fetch_nav_history",
        lambda code: pd.DataFrame({
            "净值日期": pd.to_datetime(["2026-08-10", "2026-08-17"]),
            "单位净值": [2, 4],
        }),
    )
    result = service.auto_drip(DripCreate(
        fund_code="000001", fund_name="测试基金", amount=100,
        frequency="weekly", start_date="2026-08-05", end_date="2026-08-18",
        day_of_week=1,
    ))
    assert result["created"] == 2
    assert _actions() == ["drip_create", "drip_create"]
    # 重放幂等跳过的不产生新审计行。
    again = service.auto_drip(DripCreate(
        fund_code="000001", fund_name="测试基金", amount=100,
        frequency="weekly", start_date="2026-08-05", end_date="2026-08-18",
        day_of_week=1,
    ))
    assert again["created"] == 0
    assert _actions() == ["drip_create", "drip_create"]


def test_audit_log_api(db):
    created = service.add_holding(_payload())
    service.delete_holding(created.id)
    app = FastAPI()
    app.include_router(portfolio_api.router, prefix="/api")
    with TestClient(app) as client:
        items = client.get("/api/portfolio/audit-log").json()["items"]
        assert [i["action"] for i in items] == ["delete", "create"]
        filtered = client.get(
            f"/api/portfolio/audit-log?holding_id={created.id}&limit=1"
        ).json()["items"]
        assert len(filtered) == 1 and filtered[0]["action"] == "delete"
        assert client.get("/api/portfolio/audit-log?holding_id=99999").json()["items"] == []


# ---------------------------------------------------------------------------
# 对账检删改：成本对账漏检的情形（金额相抵）审计必须检出
# ---------------------------------------------------------------------------

START, MID, END = "2026-01-04", "2026-01-09", "2026-01-14"
POINTS = [
    {"date": START, "total_value": 100, "total_cost": 100},
    {"date": END, "total_value": 110, "total_cost": 100},
]
LOT = {
    "buy_date": START, "buy_amount": 100, "fee": 0,
    "is_sold": False, "sell_date": None, "sell_amount": None,
}


def _state(**overrides):
    state = {
        "id": 7, "fund_code": "000001", "buy_date": START, "buy_amount": 100,
        "buy_nav": 1, "shares": 100, "fee": 0, "is_sold": 0,
        "sell_date": None, "sell_amount": None, "sell_amount_auto": None,
        "sell_nav": None, "notes": "",
    }
    state.update(overrides)
    return state


def _event(action, before, after, recorded=MID):
    return {
        "holding_id": 7, "action": action, "before": before,
        "after": after, "recorded_at": f"{recorded} 10:00:00",
    }


def test_reconciliation_detects_delete_that_cost_check_would_miss():
    # 快照成本首末相同、现存记录自洽：纯成本对账会放行（收益 10%）。
    baseline = service._calculate_portfolio_return(POINTS, [LOT], audit_events=[])
    assert baseline["portfolio_return_pct"] == 10
    # 审计证明区间内删掉过一笔与区间相关的交易 -> 判不可用并说明。
    result = service._calculate_portfolio_return(
        POINTS, [LOT],
        audit_events=[_event("delete", _state(id=8, buy_date=MID), None)],
    )
    assert result["portfolio_return_pct"] is None
    assert "审计日志" in result["reason"] and "删除" in result["reason"]


def test_reconciliation_detects_key_field_edit_but_not_notes_edit():
    edited = service._calculate_portfolio_return(
        POINTS, [LOT],
        audit_events=[_event("update", _state(), _state(buy_amount=90))],
    )
    assert edited["portfolio_return_pct"] is None
    assert "关键字段被修改" in edited["reason"]

    notes_only = service._calculate_portfolio_return(
        POINTS, [LOT],
        audit_events=[_event("update", _state(), _state(notes="备注"))],
    )
    assert notes_only["portfolio_return_pct"] == 10


def test_reconciliation_allows_normal_sell_and_pre_start_changes():
    sold_lot = dict(LOT, is_sold=True, sell_date=MID, sell_amount=105)
    points = [
        {"date": START, "total_value": 100, "total_cost": 100},
        {"date": END, "total_value": 0, "total_cost": 0},
    ]
    normal = service._calculate_portfolio_return(
        points, [sold_lot],
        audit_events=[_event(
            "sell", _state(),
            _state(is_sold=1, sell_date=MID, sell_amount=105, sell_nav=1.05),
        )],
    )
    # Modified Dietz：卖出在区间中点，(0-100+105)×10/(100×10-105×5)。
    assert normal["portfolio_return_pct"] == pytest.approx(10.53)
    assert normal["reason"] is None

    # 首快照之前已完成的删除/修改已被首快照反映，不拦截。
    pre_start = service._calculate_portfolio_return(
        POINTS, [LOT],
        audit_events=[
            _event("delete", _state(id=8), None, recorded="2026-01-02"),
            _event("update", _state(), _state(buy_amount=90), recorded=START),
        ],
    )
    assert pre_start["portfolio_return_pct"] == 10


def test_reconciliation_detects_backdated_and_late_recorded_sell():
    backdated = service._calculate_portfolio_return(
        POINTS, [LOT],
        audit_events=[_event(
            "sell", _state(),
            _state(is_sold=1, sell_date="2026-01-02", sell_amount=105),
        )],
    )
    assert backdated["portfolio_return_pct"] is None
    assert "卖出" in backdated["reason"]

    late = service._calculate_portfolio_return(
        POINTS, [LOT],
        audit_events=[_event(
            "sell", _state(),
            _state(is_sold=1, sell_date=MID, sell_amount=105),
            recorded="2026-01-20",
        )],
    )
    assert late["portfolio_return_pct"] is None


def test_reconciliation_ignores_irrelevant_completed_lot_delete():
    # 首快照前已全部卖出的批次在区间内被删：不跨越区间，不拦截。
    done = _state(is_sold=1, sell_date="2026-01-02", sell_amount=105)
    result = service._calculate_portfolio_return(
        POINTS, [LOT], audit_events=[_event("delete", done, None)]
    )
    assert result["portfolio_return_pct"] == 10


def test_loader_returns_audit_events_in_same_read(db):
    created = service.add_holding(_payload())
    service.delete_holding(created.id)
    # loader 只读首快照日及之后的审计事件，先落一条当日快照。
    from datetime import date as _date
    conn = database.get_connection()
    conn.execute(
        "INSERT INTO portfolio_snapshots (date, total_value, total_cost) "
        "VALUES (?, 100, 100)",
        [_date.today().isoformat()],
    )
    conn.commit()
    conn.close()
    points, records, audit_events = service._load_history_and_cash_flows("ALL")
    assert records == []
    assert [e["action"] for e in audit_events] == ["create", "delete"]
    assert audit_events[1]["before"]["fund_code"] == "000001"


# ---------------------------------------------------------------------------
# 第五批复审修复：审计 id 边界、跨期正常卖出、损坏记录、查询过滤
# ---------------------------------------------------------------------------

def _points_with_audit(start_audit_id, end_audit_id):
    return [
        {"date": START, "total_value": 100, "total_cost": 100,
         "audit_max_id": start_audit_id},
        {"date": END, "total_value": 110, "total_cost": 100,
         "audit_max_id": end_audit_id},
    ]


def test_same_day_edit_after_first_snapshot_detected_by_audit_id():
    """首日快照生成后改份额、快照刷新失败：自然日规则会漏检，
    audit_max_id 精确判断事件在首快照之后，必须拦截。"""
    event = _event(
        "update", _state(), _state(shares=90, buy_nav=100 / 90),
        recorded=START,
    )
    event["id"] = 11
    result = service._calculate_portfolio_return(
        _points_with_audit(10, 20), [LOT], audit_events=[event],
    )
    assert result["portfolio_return_pct"] is None
    assert "关键字段被修改" in result["reason"]

    # 同一事件若已被首快照反映（id 不大于首快照 audit_max_id），放行。
    reflected = service._calculate_portfolio_return(
        _points_with_audit(11, 20), [LOT], audit_events=[event],
    )
    assert reflected["portfolio_return_pct"] == 10


def test_normal_sell_after_end_snapshot_not_blocked():
    """末快照之后正常卖出并当天录入：末快照未卖状态正确，不误判。"""
    event = _event(
        "sell", _state(),
        _state(is_sold=1, sell_date="2026-01-15", sell_amount=105),
        recorded="2026-01-15",
    )
    result = service._calculate_portfolio_return(
        POINTS, [LOT], audit_events=[event],
    )
    assert result["portfolio_return_pct"] == 10

    # 提前录入未来卖出（录入在区间内、卖出日在末快照后）仍拦截。
    early = _event(
        "sell", _state(),
        _state(is_sold=1, sell_date="2026-01-15", sell_amount=105),
        recorded=MID,
    )
    blocked = service._calculate_portfolio_return(
        POINTS, [LOT], audit_events=[early],
    )
    assert blocked["portfolio_return_pct"] is None


def test_corrupt_audit_record_is_not_silently_allowed():
    """结构损坏（before 缺失/关键日期无效）无法判断相关性，
    不能当成无关记录放行。"""
    for event in (
        _event("delete", None, None),
        _event("update", {}, {}),
        _event("delete", _state(buy_date="不是日期"), None),
        _event("sell", _state(), _state(is_sold=1, sell_date=None)),
    ):
        result = service._calculate_portfolio_return(
            POINTS, [LOT], audit_events=[event],
        )
        assert result["portfolio_return_pct"] is None, event
        assert "记录无效" in result["reason"]


def test_audit_log_api_rejects_out_of_range_holding_id(db):
    app = FastAPI()
    app.include_router(portfolio_api.router, prefix="/api")
    with TestClient(app) as client:
        assert client.get(
            f"/api/portfolio/audit-log?holding_id={2**63}"
        ).status_code == 422
        assert client.get(
            "/api/portfolio/audit-log?holding_id=0"
        ).status_code == 422
        assert client.get(
            f"/api/portfolio/audit-log?holding_id={2**63 - 1}"
        ).status_code == 200


def test_loader_filters_audit_events_before_first_snapshot(db):
    created = service.add_holding(_payload())
    service.delete_holding(created.id)
    conn = database.get_connection()
    conn.execute(
        "UPDATE holding_audit_log SET recorded_at = '2020-01-01 10:00:00'"
    )
    conn.execute(
        "INSERT INTO portfolio_snapshots (date, total_value, total_cost) "
        "VALUES ('2026-01-04', 100, 100), ('2026-01-14', 110, 100)"
    )
    conn.commit()
    conn.close()
    points, records, audit_events = service._load_history_and_cash_flows("ALL")
    assert len(points) == 2
    assert audit_events == []  # 首快照日之前的审计与区间无关，不读


def test_snapshot_records_audit_max_id(db, monkeypatch):
    created = service.add_holding(_payload())
    service._upsert_snapshot(100, 100, 0, 0)
    conn = database.get_connection()
    row = conn.execute(
        "SELECT audit_max_id FROM portfolio_snapshots"
    ).fetchone()
    max_id = conn.execute(
        "SELECT MAX(id) AS m FROM holding_audit_log"
    ).fetchone()["m"]
    conn.close()
    assert row["audit_max_id"] == max_id == created.id
