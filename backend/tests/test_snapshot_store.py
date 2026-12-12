"""持久化快照层测试：未配置时静默降级；序列化往返一致。不连真库。"""

from unittest.mock import patch

import pytest

from models.fund import FundSummary, Sector, TopHolding
from services import fund_service, snapshot_store


def test_snapshot_store_is_noop_without_env(monkeypatch):
    monkeypatch.delenv("SNAPSHOT_DATABASE_URL", raising=False)
    assert snapshot_store.load_all() == {}
    snapshot_store.save("rankings", [{"code": "000001"}])  # 不抛即通过


def test_snapshot_store_is_noop_with_unreachable_db(monkeypatch):
    # 连接串是假的且本测试环境未装/装了 psycopg 都应优雅降级，不抛。
    monkeypatch.setenv(
        "SNAPSHOT_DATABASE_URL", "postgresql://invalid:invalid@127.0.0.1:1/invalid"
    )
    assert snapshot_store.load_all() == {}
    snapshot_store.save("rankings", [])


def test_serialization_round_trip():
    summary = FundSummary(
        code="161725", name="招商中证白酒指数(LOF)A", company="招商基金",
        type="股票型", nav=0.6054, nav_date="2026-12-04", nav_status="fresh",
        change_pct=0.65, one_year_return=-0.0561, risk_level="中高", size="-",
    )
    holding = TopHolding(name="贵州茅台", code="600519", weight=18.54)
    sector = Sector(name="制造业", weight=94.47, color="#171717")

    for obj, cls in [(summary, FundSummary), (holding, TopHolding), (sector, Sector)]:
        payload = obj.model_dump(mode="json", by_alias=True)
        restored = cls.model_validate(payload)
        assert restored == obj


def test_restore_persisted_snapshots_fills_last_good():
    # 保存时是 fresh：恢复后必须降级 stale 并带生成时间，不得冒充当前数据。
    summary = FundSummary(
        code="161725", name="招商中证白酒指数(LOF)A", company="招商基金",
        type="股票型", nav=0.6054, nav_date="2026-12-04", nav_status="fresh",
        risk_level="中高", size="-",
    )
    holding = TopHolding(name="贵州茅台", code="600519", weight=18.54)
    sector = Sector(name="制造业", weight=94.47, color="#171717")
    updated_at = "2026-12-09T20:01:00+08:00"
    fake_db = {
        "rankings": {
            "payload": {"items": [summary.model_dump(mode="json", by_alias=True)]},
            "updated_at": updated_at,
        },
        "holdings:161725": {
            "payload": {
                "items": [holding.model_dump(mode="json", by_alias=True)],
                "as_of": "2026年2季度",
            },
            "updated_at": updated_at,
        },
        "sectors:161725": {
            "payload": {
                "items": [sector.model_dump(mode="json", by_alias=True)],
                "as_of": "2026-06-30",
            },
            "updated_at": updated_at,
        },
        "unrelated:key": {"payload": [{"whatever": 1}], "updated_at": updated_at},
    }
    with patch.dict(fund_service._CACHE, {}, clear=True), patch.dict(
        fund_service._HOLDINGS_AS_OF, {}, clear=True
    ), patch.dict(fund_service._SECTORS_AS_OF, {}, clear=True), patch.object(
        snapshot_store, "load_all", return_value=fake_db
    ):
        fund_service.restore_persisted_snapshots()
        restored = fund_service._get_last_good("rankings")
        assert len(restored) == 1
        assert restored[0].nav_status == "stale"
        assert restored[0].snapshot_at == updated_at
        assert restored[0].nav == summary.nav
        assert fund_service._get_last_good("holdings:161725") == [holding]
        assert fund_service._get_last_good("sectors:161725") == [sector]
        assert fund_service._HOLDINGS_AS_OF["161725"] == "2026年2季度"
        assert fund_service._SECTORS_AS_OF["161725"] == "2026-06-30"
        assert fund_service.rankings_snapshot() == restored


def test_restore_legacy_list_payload_uses_snapshot_time_label():
    # 旧格式快照（裸列表、无报告期）：as_of 用生成时间披露，不冒充报告期，
    # 也不能恢复成 None 让页面显示无日期的旧数据。
    holding = TopHolding(name="贵州茅台", code="600519", weight=18.54)
    fake_db = {
        "holdings:161725": {
            "payload": [holding.model_dump(mode="json", by_alias=True)],
            "updated_at": "2026-12-09T20:01:00+08:00",
        },
    }
    with patch.dict(fund_service._CACHE, {}, clear=True), patch.dict(
        fund_service._HOLDINGS_AS_OF, {}, clear=True
    ), patch.object(snapshot_store, "load_all", return_value=fake_db):
        fund_service.restore_persisted_snapshots()
        assert fund_service._get_last_good("holdings:161725") == [holding]
        assert fund_service._HOLDINGS_AS_OF["161725"] == "快照生成于 2026-12-09"


class _FakeCursor:
    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))

    def fetchall(self):
        return self.conn.rows


class _FakeConn:
    def __init__(self, rows=()):
        self.executed = []
        self.rows = list(rows)
        self.committed = False

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.committed = True

    def close(self):
        pass


def test_save_upsert_only_newer_capture_overwrites(monkeypatch):
    """防乱序守卫必须在 SQL 里：旧采集后落库不得覆盖新快照。"""
    from datetime import datetime, timezone

    conn = _FakeConn()
    monkeypatch.setattr(snapshot_store, "_connect", lambda: (conn, "test-db"))
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    captured = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    snapshot_store.save("rankings", {"items": []}, captured_at=captured)

    sql, params = conn.executed[-1]
    assert "ON CONFLICT (key) DO UPDATE" in sql
    # 只有采集时刻严格新于库中现值才覆盖；旧行以 updated_at 为基准。
    assert "EXCLUDED.captured_at > COALESCE(" in sql
    assert "fa_snapshots.captured_at, fa_snapshots.updated_at" in sql
    assert params[0] == "rankings"
    assert params[2] == captured
    assert conn.committed
    # 旧表补列语句先于写入执行。
    assert any("ADD COLUMN IF NOT EXISTS captured_at" in s for s, _ in conn.executed)


def test_load_all_prefers_captured_at_as_generation_time(monkeypatch):
    from datetime import datetime, timezone

    captured = datetime(2026, 12, 11, 9, 0, tzinfo=timezone.utc)
    written = datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)
    conn = _FakeConn(rows=[
        ("rankings", {"items": []}, written, captured),
        ("holdings:000001", {"items": []}, written, None),  # 旧行无 captured_at
    ])
    monkeypatch.setattr(snapshot_store, "_connect", lambda: (conn, "test-db"))
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    data = snapshot_store.load_all()
    assert data["rankings"]["updated_at"] == captured.isoformat()
    assert data["rankings"]["captured_at"] == captured.isoformat()
    assert data["holdings:000001"]["updated_at"] == written.isoformat()
    assert data["holdings:000001"]["captured_at"] is None


def _ddl_count(conn):
    return sum(1 for sql, _ in conn.executed if "ADD COLUMN IF NOT EXISTS" in sql)


def test_schema_ensure_is_per_database_across_rotation(monkeypatch):
    """轮换到新库（新连接串）必须重新建表补列；同一库不重复跑 DDL。

    旧实现进程级单标志：旧库确保过后，新库（旧 schema/空库）的补列
    被跳过，读写因缺列/缺表静默失败直到进程重启。
    """
    old_conn, new_conn = _FakeConn(), _FakeConn()
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    current = {"conn": old_conn, "key": "db-old"}
    monkeypatch.setattr(
        snapshot_store, "_connect", lambda: (current["conn"], current["key"])
    )

    snapshot_store.save("rankings", {"items": []})
    snapshot_store.save("rankings", {"items": []})
    assert _ddl_count(old_conn) == 1  # 同库只确保一次

    # 轮换：连接串变了，新库重新确保。
    current.update(conn=new_conn, key="db-new")
    snapshot_store.save("rankings", {"items": []})
    assert _ddl_count(new_conn) == 1
    assert any("CREATE TABLE IF NOT EXISTS" in s for s, _ in new_conn.executed)


def test_schema_ensure_reruns_after_failure_same_database(monkeypatch):
    """同一连接串背后的库被重建：一次失败后标记失效，下次重新补列自愈。"""
    conn = _FakeConn()
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    monkeypatch.setattr(snapshot_store, "_connect", lambda: (conn, "db-1"))
    snapshot_store.save("rankings", {"items": []})
    assert _ddl_count(conn) == 1

    # 库被重建后 INSERT 因缺表失败一次。
    real_execute = _FakeCursor.execute
    state = {"fail_once": True}

    def flaky_execute(self, sql, params=None):
        if state["fail_once"] and sql.startswith("INSERT INTO fa_snapshots"):
            state["fail_once"] = False
            raise RuntimeError('relation "fa_snapshots" does not exist')
        return real_execute(self, sql, params)

    monkeypatch.setattr(_FakeCursor, "execute", flaky_execute)
    snapshot_store.save("rankings", {"items": []})  # 失败被吞，但标记失效
    snapshot_store.save("rankings", {"items": []})  # 重新确保后成功
    assert _ddl_count(conn) == 2


def test_load_all_commits_ddl_before_marking_ready(monkeypatch):
    """load 路径建表/补列必须提交：否则关连接回滚 DDL 却已标记就绪。"""
    conn = _FakeConn(rows=[])
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    monkeypatch.setattr(snapshot_store, "_connect", lambda: (conn, "db-load"))
    assert snapshot_store.load_all() == {}
    assert _ddl_count(conn) == 1
    assert conn.committed
    assert "db-load" in snapshot_store._SCHEMA_READY_KEYS


def test_stale_failure_does_not_clear_new_schema_token(monkeypatch):
    """并发失败的延迟失效不得清掉后来重新确保成功的就绪标记。"""
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    conn = _FakeConn()
    cur = conn.cursor()
    old_token = snapshot_store._ensure_schema(cur, conn, "db-x")
    # 请求 A 失败失效旧版，请求 C 重新确保得到新版。
    snapshot_store._invalidate_schema("db-x", old_token)
    new_token = snapshot_store._ensure_schema(cur, conn, "db-x")
    assert new_token is not old_token
    # 请求 B 的延迟失败仍拿着旧版令牌：不得误清新版。
    snapshot_store._invalidate_schema("db-x", old_token)
    assert snapshot_store._SCHEMA_READY_KEYS["db-x"] is new_token


def test_ddl_commit_failure_leaves_no_ready_mark_and_reruns(monkeypatch):
    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})

    class CommitFailConn(_FakeConn):
        def __init__(self):
            super().__init__()
            self.fail_commit = True
            self.ready_during_commit = None

        def commit(self):
            if self.ready_during_commit is None:
                self.ready_during_commit = (
                    "db-y" in snapshot_store._SCHEMA_READY_KEYS
                )
            if self.fail_commit:
                self.fail_commit = False
                raise RuntimeError("commit failed")
            self.committed = True

    conn = CommitFailConn()
    monkeypatch.setattr(snapshot_store, "_connect", lambda: (conn, "db-y"))
    snapshot_store.save("rankings", {"items": []})  # DDL 提交失败被吞
    assert "db-y" not in snapshot_store._SCHEMA_READY_KEYS
    snapshot_store.save("rankings", {"items": []})  # 重跑 DDL 并成功
    assert _ddl_count(conn) == 2
    assert "db-y" in snapshot_store._SCHEMA_READY_KEYS
    # 提交执行期间尚未标记就绪（顺序锁定，不只是最终状态）。
    assert conn.ready_during_commit is False


def test_schema_ensure_one_database_does_not_block_another(monkeypatch):
    """库 A 补列阻塞时，已就绪的库 B 应能立即通过 schema 检查。"""
    import threading

    monkeypatch.setattr(snapshot_store, "_SCHEMA_READY_KEYS", {})
    ready_conn = _FakeConn()
    snapshot_store._ensure_schema(ready_conn.cursor(), ready_conn, "db-ready")

    entered = threading.Event()
    release = threading.Event()

    class BlockingCursor(_FakeCursor):
        def execute(self, sql, params=None):
            if "CREATE TABLE" in sql:
                entered.set()
                release.wait(timeout=5)
            return super().execute(sql, params)

    blocking_conn = _FakeConn()
    blocking_conn.cursor = lambda: BlockingCursor(blocking_conn)
    worker = threading.Thread(
        target=snapshot_store._ensure_schema,
        args=(blocking_conn.cursor(), blocking_conn, "db-slow"),
        daemon=True,
    )
    worker.start()
    assert entered.wait(timeout=5)
    try:
        # 全局锁实现下这一步会被 db-slow 的 DDL 阻塞。
        token = snapshot_store._ensure_schema(
            ready_conn.cursor(), ready_conn, "db-ready"
        )
        assert token is snapshot_store._SCHEMA_READY_KEYS["db-ready"]
    finally:
        release.set()
        worker.join(timeout=5)
