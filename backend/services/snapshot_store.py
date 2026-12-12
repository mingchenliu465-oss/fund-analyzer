"""持久化快照层（可选）：榜单/持仓/行业的上次成功数据存入外部 Postgres。

进程内存里的 last-good 快照在服务重启后就没了（Render 免费层频繁回收），
冷启动仍然从零开始。本模块把三类快照（rankings / holdings:{code} /
sectors:{code}）落到一张 fa_snapshots 表里，启动预热时再灌回内存。

降级原则（硬性）：环境变量 SNAPSHOT_DATABASE_URL 未设置、psycopg 未安装、
或数据库不可达/已到期时，全部函数静默 no-op / 返回空，绝不让快照层
故障影响主流程。连接串只从环境变量读，不写进代码。
"""

import hashlib
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)

_TABLE_DDL = (
    "CREATE TABLE IF NOT EXISTS fa_snapshots ("
    "key TEXT PRIMARY KEY, payload JSONB, updated_at TIMESTAMPTZ DEFAULT now(), "
    "captured_at TIMESTAMPTZ)"
)
# 旧表补列：captured_at 是数据采集时刻（版本），防乱序写入的比较基准。
_CAPTURED_AT_DDL = (
    "ALTER TABLE fa_snapshots ADD COLUMN IF NOT EXISTS captured_at TIMESTAMPTZ"
)


# schema 已确保的库集合，按连接串哈希记账（不保存连接串原文）。
# 旧实现是进程级单个布尔标志：快照库轮换（Neon 到期换新库、连接串
# 在进程存活期间被更新）后，新库可能是旧 schema（无 captured_at 列）
# 甚至空库，但标志仍为 True，补列被跳过，此后每次读写都因缺列/缺表
# 静默失败，直到进程重启。按库记账后，轮换到新连接串会重新确保；
# 同一连接串背后的库被重建时，读写失败会把该库标记失效（见
# load_all/save 的 except），下一次调用重新补列，自愈而非永久坏死。
# 就绪标记带版本令牌：失效时只许清除自己使用的那一版。旧实现
# 是无版本 set，两个并发请求同因缺表失败时，先失败者清除标记、
# 第三方重新确保成功，后失败者的延迟 discard 会把新标记也清
# 掉，导致重复 DDL 抢表锁。
_SCHEMA_READY_KEYS: dict[str, object] = {}
# 按库分锁：一个库补列等表锁时，不阻塞其他已就绪库的读写。
# 全局锁只保护两张映射表本身，临界区内不做任何 IO。
_SCHEMA_LOCKS: dict[str, threading.Lock] = {}
_SCHEMA_LOCK = threading.Lock()


def _database_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _schema_lock_for(database_key: str) -> threading.Lock:
    with _SCHEMA_LOCK:
        return _SCHEMA_LOCKS.setdefault(database_key, threading.Lock())


def _ensure_schema(cur, conn, database_key: str) -> object:
    """确保该库 schema 就绪，返回本次使用的就绪版本令牌。

    ALTER 即使列已存在也要拿表锁，故每个库在进程内只确保一次；
    但确保动作本身幂等（IF NOT EXISTS），标记失效后可安全重跑。
    调用方失败时把令牌交给 _invalidate_schema，只失效自己那版。
    """
    with _SCHEMA_LOCK:
        token = _SCHEMA_READY_KEYS.get(database_key)
    if token is not None:
        return token
    with _schema_lock_for(database_key):
        with _SCHEMA_LOCK:
            token = _SCHEMA_READY_KEYS.get(database_key)
        if token is not None:
            return token
        cur.execute(_TABLE_DDL)
        cur.execute(_CAPTURED_AT_DDL)
        # DDL 必须先提交再标记就绪：Postgres DDL 在事务内，旧实现
        # load_all 路径从不 commit、关连接即回滚建表/补列，却已把
        # 进程标志置 True，后续 save 跳过确保直接写不存在的表。
        conn.commit()
        token = object()
        with _SCHEMA_LOCK:
            _SCHEMA_READY_KEYS[database_key] = token
        return token


def _invalidate_schema(database_key: str | None, token: object | None) -> None:
    """失效就绪标记，但只失效调用方使用的那一版（防延迟失败误清）。"""
    if database_key is None or token is None:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY_KEYS.get(database_key) is token:
            del _SCHEMA_READY_KEYS[database_key]


def _connect():
    """返回 (短超时连接, 库标识)；未配置或驱动不可用时返回 (None, None)。"""
    url = os.environ.get("SNAPSHOT_DATABASE_URL")
    if not url:
        return None, None
    try:
        import psycopg
    except ImportError:
        logger.warning("snapshot store disabled: psycopg not installed")
        return None, None
    return psycopg.connect(url, connect_timeout=5), _database_key(url)


def load_all() -> dict[str, dict[str, Any]]:
    """读取全部快照 {key: {"payload": ..., "updated_at": iso|None}}。

    updated_at 是快照的**生成时间**，必须一并传给调用方：恢复出来的
    是上次成功数据，调用方要据此标 stale 并向用户披露生成时间，不能
    让旧快照继续冒充 fresh（2026-12-11 审计发现）。任何失败返回空 dict。
    """
    conn = None
    database_key = None
    schema_token = None
    try:
        conn, database_key = _connect()
        if conn is None:
            return {}
        with conn.cursor() as cur:
            schema_token = _ensure_schema(cur, conn, database_key)
            cur.execute(
                "SELECT key, payload, updated_at, captured_at FROM fa_snapshots"
            )
            result = {}
            for key, payload, updated_at, captured_at in cur.fetchall():
                # 生成时间以采集时刻为准；旧行无 captured_at 时退回 updated_at。
                generated_at = captured_at or updated_at
                result[key] = {
                    "payload": payload,
                    "updated_at": generated_at.isoformat() if generated_at else None,
                    "captured_at": captured_at.isoformat() if captured_at else None,
                }
            return result
    except Exception as exc:
        # 失败可能是库已被轮换/重建（表或列消失）：失效该库的就绪
        # 标记，下一次调用重新建表补列，而不是永久静默失败。
        _invalidate_schema(database_key, schema_token)
        logger.warning("snapshot load_all failed: %s", exc)
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def save(
    key: str, payload: Any, captured_at: datetime | None = None
) -> None:
    """UPSERT 一条快照；任何失败只打 warning，不抛。

    防乱序：写入在后台线程里异步执行，先采集的数据可能后落库。
    UPSERT 带版本守卫——只有采集时刻严格新于库中现值才允许覆盖，
    旧数据后到会被 SQL 直接丢弃，不会盖掉更新的快照。旧行没有
    captured_at 时以其 updated_at（旧版写入时刻）为比较基准。
    captured_at 应为**抓取开始**时刻：慢的旧抓取后完成时，其采集
    时刻仍早于新抓取，守卫才拦得住。缺省取调用时刻。
    """
    # 默认采集时刻在建连之前定格，连接耗时不进版本比较。
    captured = captured_at or datetime.now(timezone.utc)
    conn = None
    database_key = None
    schema_token = None
    try:
        conn, database_key = _connect()
        if conn is None:
            return
        from psycopg.types.json import Jsonb

        with conn.cursor() as cur:
            schema_token = _ensure_schema(cur, conn, database_key)
            cur.execute(
                # updated_at 保持"实际写入时刻"语义（now()），版本比较
                # 只看 captured_at；严格 > 保证同版本不互覆。
                "INSERT INTO fa_snapshots (key, payload, updated_at, captured_at) "
                "VALUES (%s, %s, now(), %s) "
                "ON CONFLICT (key) DO UPDATE "
                "SET payload = EXCLUDED.payload, "
                "updated_at = now(), "
                "captured_at = EXCLUDED.captured_at "
                "WHERE EXCLUDED.captured_at > COALESCE("
                "fa_snapshots.captured_at, fa_snapshots.updated_at, "
                "'-infinity'::timestamptz)",
                (key, Jsonb(payload), captured),
            )
        conn.commit()
    except Exception as exc:
        _invalidate_schema(database_key, schema_token)
        logger.warning("snapshot save failed for %s: %s", key, exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
