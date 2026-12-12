import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from unittest.mock import Mock

import pandas as pd
import pytest

import database
from models.portfolio import DripCreate, SellRequest
from services import fund_service, portfolio_service


DATES = ("2026-03-02", "2026-03-03", "2026-03-04")
DUPLICATE_REASON = "该定投日已存在相同持仓（重复提交已跳过，未重复生成）"


def _nav_history(_code):
    return pd.DataFrame({
        "净值日期": pd.to_datetime(list(DATES)),
        "单位净值": [2.0] * len(DATES),
    })


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "portfolio.db")
    database.init_db()
    monkeypatch.setattr(fund_service, "_load_fund_list", lambda: [])
    monkeypatch.setattr(fund_service, "_fetch_nav_history", _nav_history)
    record = Mock(return_value=None)
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", record)
    return record


def _plan(*, end_date=DATES[-1], amount=100, fund_code="000001", notes=""):
    return DripCreate(
        fund_code=fund_code,
        fund_name="测试基金",
        amount=amount,
        frequency="daily",
        start_date=DATES[0],
        end_date=end_date,
        notes=notes,
    )


def _holdings():
    with closing(database.get_connection()) as conn:
        return [tuple(row) for row in conn.execute(
            "SELECT buy_date, buy_amount, is_sold FROM holdings "
            "ORDER BY buy_date, buy_amount, id"
        )]


def _duplicates(dates):
    return [{"date": d, "reason": DUPLICATE_REASON} for d in dates]


def _assert_all_duplicates(result):
    assert result == {"created": 0, "items": [], "skipped": _duplicates(DATES)}


def test_identical_retry_does_not_write(snapshot):
    plan = _plan()
    first = portfolio_service.auto_drip(plan)
    assert first["created"] == len(first["items"]) == len(DATES)
    assert first["skipped"] == []
    before = _holdings()
    assert before == [(d, 100, 0) for d in DATES]

    _assert_all_duplicates(portfolio_service.auto_drip(plan))
    assert _holdings() == before
    snapshot.assert_called_once_with()


def test_extending_plan_only_creates_new_date(snapshot):
    first = portfolio_service.auto_drip(_plan(end_date=DATES[1]))
    assert first["created"] == 2

    result = portfolio_service.auto_drip(_plan())
    assert result["created"] == len(result["items"]) == 1
    assert result["skipped"] == _duplicates(DATES[:2])
    assert _holdings() == [(d, 100, 0) for d in DATES]
    assert snapshot.call_count == 2


def test_different_amount_creates_another_batch(snapshot):
    portfolio_service.auto_drip(_plan())
    result = portfolio_service.auto_drip(_plan(amount=150))

    assert result["created"] == len(result["items"]) == len(DATES)
    assert result["skipped"] == []
    assert _holdings() == [(d, amount, 0) for d in DATES for amount in (100, 150)]
    assert snapshot.call_count == 2


def test_fund_code_ignores_case_and_notes_use_effective_value(snapshot):
    portfolio_service.auto_drip(_plan(fund_code="abc123"))
    # 显式备注只与第一期的默认备注相同。
    result = portfolio_service.auto_drip(_plan(
        fund_code="ABC123", notes=f"自动定投 {DATES[0]}",
    ))

    assert result["created"] == len(result["items"]) == 2
    assert result["skipped"] == _duplicates(DATES[:1])
    assert snapshot.call_count == 2


def test_sold_holding_stays_sold(snapshot):
    plan = _plan()
    portfolio_service.auto_drip(plan)
    with closing(database.get_connection()) as conn:
        holding_id = conn.execute(
            "SELECT id FROM holdings WHERE buy_date = ?", [DATES[0]],
        ).fetchone()["id"]
    portfolio_service.mark_sold(
        holding_id,
        SellRequest(sell_date=DATES[-1], sell_nav=2.0, sell_amount=100.0),
    )
    before = _holdings()
    assert before == [(DATES[0], 100, 1), (DATES[1], 100, 0), (DATES[2], 100, 0)]
    snapshot.reset_mock()

    _assert_all_duplicates(portfolio_service.auto_drip(plan))
    assert _holdings() == before
    snapshot.assert_not_called()


def test_retry_recreates_only_deleted_date(snapshot):
    plan = _plan()
    portfolio_service.auto_drip(plan)
    with closing(database.get_connection()) as conn:
        conn.execute("DELETE FROM holdings WHERE buy_date = ?", [DATES[1]])
        conn.commit()

    result = portfolio_service.auto_drip(plan)
    assert result["created"] == len(result["items"]) == 1
    assert result["skipped"] == _duplicates((DATES[0], DATES[2]))
    assert _holdings() == [(d, 100, 0) for d in DATES]
    assert snapshot.call_count == 2


def test_duplicate_reason_takes_precedence_over_missing_nav(snapshot, monkeypatch):
    plan = _plan()
    portfolio_service.auto_drip(plan)
    monkeypatch.setattr(fund_service, "_fetch_nav_history", lambda _: None)

    _assert_all_duplicates(portfolio_service.auto_drip(plan))
    snapshot.assert_called_once_with()


def test_second_insert_failure_rolls_back_batch(snapshot):
    # ABORT 只撤销失败的语句，第一期必须由服务的事务回滚。
    with closing(database.get_connection()) as conn:
        conn.execute("""
            CREATE TRIGGER fail_second_drip BEFORE INSERT ON holdings
            WHEN (SELECT COUNT(*) FROM holdings) = 1
            BEGIN
                SELECT RAISE(ABORT, 'second drip insert failed');
            END;
        """)
        conn.commit()

    with pytest.raises(sqlite3.IntegrityError, match="second drip insert failed"):
        portfolio_service.auto_drip(_plan())

    assert _holdings() == []
    snapshot.assert_not_called()


def test_write_lock_precedes_duplicate_check(snapshot, monkeypatch):
    # 即使两个线程恰好串行执行，也能发现写锁被移除或延后。
    statements = []

    def traced_connection():
        conn = database.get_connection()
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(portfolio_service, "get_connection", traced_connection)
    portfolio_service.auto_drip(_plan())
    sql = [" ".join(stmt.upper().split()) for stmt in statements]
    # 查重与插入必须同处一个 BEGIN IMMEDIATE 事务：锁后、提交前
    # 完成全部 SELECT/INSERT，中途不得出现 COMMIT/ROLLBACK。
    begin = next(i for i, stmt in enumerate(sql) if stmt.startswith("BEGIN IMMEDIATE"))
    commit = next(i for i, stmt in enumerate(sql) if stmt.startswith("COMMIT"))
    assert begin < commit
    inside = sql[begin + 1:commit]
    assert any("FROM HOLDINGS" in stmt for stmt in inside)
    assert any(stmt.startswith("INSERT INTO HOLDINGS") for stmt in inside)
    assert not any(stmt.startswith(("COMMIT", "ROLLBACK")) for stmt in inside)
    snapshot.assert_called_once_with()


def test_concurrent_submissions_create_one_batch(snapshot, monkeypatch):
    ready = Barrier(2, timeout=10)

    def fetch_together(code):
        frame = _nav_history(code)
        ready.wait()
        return frame

    monkeypatch.setattr(fund_service, "_fetch_nav_history", fetch_together)
    plan = _plan()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(portfolio_service.auto_drip, plan) for _ in range(2)]
        results = [future.result(timeout=20) for future in futures]

    assert not ready.broken
    assert sum(result["created"] for result in results) == len(DATES)
    replay, first = sorted(results, key=lambda result: result["created"])
    assert first["created"] == len(first["items"]) == len(DATES)
    assert first["skipped"] == []
    _assert_all_duplicates(replay)
    assert _holdings() == [(d, 100, 0) for d in DATES]
    snapshot.assert_called_once_with()


def test_replay_after_notes_edit_still_deduplicates(snapshot):
    # 备注可编辑，不能作为唯一定投身份：改备注后重放原请求不得重复生成。
    portfolio_service.auto_drip(_plan())
    with closing(database.get_connection()) as conn:
        conn.execute("UPDATE holdings SET notes = '已核对'")
        conn.commit()
    _assert_all_duplicates(portfolio_service.auto_drip(_plan()))
    assert len(_holdings()) == len(DATES)


def test_different_fund_same_terms_is_not_a_duplicate(snapshot):
    portfolio_service.auto_drip(_plan(fund_code="000001"))
    result = portfolio_service.auto_drip(_plan(fund_code="000002"))
    assert result["created"] == len(DATES)
    with closing(database.get_connection()) as conn:
        codes = [row[0] for row in conn.execute(
            "SELECT fund_code FROM holdings ORDER BY fund_code, buy_date"
        )]
    assert codes == ["000001"] * len(DATES) + ["000002"] * len(DATES)


def test_drip_lookup_indexes_exist_and_are_used(tmp_path, monkeypatch):
    """定投查重两条路径（幂等键/自然键回退）都应走索引而非全表扫描。"""
    import database

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "portfolio.db")
    database.init_db()
    conn = database.get_connection()
    try:
        names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        assert "idx_holdings_drip_key" in names
        assert "idx_holdings_drip_natural_key" in names

        conn.execute(
            "INSERT INTO holdings (fund_code, fund_name, buy_date, buy_amount,"
            " notes, drip_key) VALUES ('000001', '测试', '2026-01-05', 100,"
            " '自动定投', '000001|2026-01-05|100|自动定投')"
        )
        conn.execute(
            "INSERT INTO holdings (fund_code, fund_name, buy_date, buy_amount,"
            " notes) VALUES ('000002', '旧记录', '2026-01-05', 100, '自动定投')"
        )
        # 足量填充行 + ANALYZE，避免优化器因表太小选全表扫描误报。
        conn.executemany(
            "INSERT INTO holdings (fund_code, fund_name, buy_date, buy_amount,"
            " notes, drip_key) VALUES (?, '填充', '2025-01-02', 50, 'x', ?)",
            [(f"{i:06d}", f"key-{i}") for i in range(2000)],
        )
        conn.commit()
        conn.execute("ANALYZE")
        plan = " ".join(
            str(row[3])
            for row in conn.execute(
                """EXPLAIN QUERY PLAN SELECT 1 FROM holdings
                   WHERE drip_key = ?
                      OR (drip_key IS NULL AND upper(fund_code) = upper(?)
                          AND buy_date = ? AND buy_amount = ? AND notes = ?)
                   LIMIT 1""",
                ["000001|2026-01-05|100|自动定投", "000002",
                 "2026-01-05", 100, "自动定投"],
            )
        )
        assert "idx_holdings_drip_key" in plan, plan
        assert "idx_holdings_drip_natural_key" in plan, plan
    finally:
        conn.close()
