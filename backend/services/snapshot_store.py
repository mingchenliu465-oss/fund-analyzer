"""持久化快照层（可选）：榜单/持仓/行业的上次成功数据存入外部 Postgres。

进程内存里的 last-good 快照在服务重启后就没了（Render 免费层频繁回收），
冷启动仍然从零开始。本模块把三类快照（rankings / holdings:{code} /
sectors:{code}）落到一张 fa_snapshots 表里，启动预热时再灌回内存。

降级原则（硬性）：环境变量 SNAPSHOT_DATABASE_URL 未设置、psycopg 未安装、
或数据库不可达/已到期时，全部函数静默 no-op / 返回空，绝不让快照层
故障影响主流程。连接串只从环境变量读，不写进代码。
"""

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


_SCHEMA_READY = False
_SCHEMA_LOCK = threading.Lock()


def _ensure_schema(cur, conn) -> None:
    # ALTER 即使列已存在也要拿表锁，只在进程内首次读写时执行一次；
    # 服务重启（或快照库轮换后新进程）会重新确保。DDL 必须先提交
    # 再标记就绪：load_all 若只执行不提交，关连接时 ALTER 会被
    # 回滚，而就绪标记已置位，后续 save 跳过补列、INSERT 引用
    # 不存在的 captured_at 将永久失败。锁保证并发首次读写只有一个
    # 线程执行 DDL，其余线程等它提交后再继续。
    global _SCHEMA_READY
    if _SCHEMA_READY:
        return
    with _SCHEMA_LOCK:
        if _SCHEMA_READY:
            return
        cur.execute(_TABLE_DDL)
        cur.execute(_CAPTURED_AT_DDL)
        conn.commit()
        _SCHEMA_READY = True


def _connect():
    """返回一个短超时连接；未配置或驱动不可用时返回 None。"""
    url = os.environ.get("SNAPSHOT_DATABASE_URL")
    if not url:
        return None
    try:
        import psycopg
    except ImportError:
        logger.warning("snapshot store disabled: psycopg not installed")
        return None
    return psycopg.connect(url, connect_timeout=5)


def load_all() -> dict[str, dict[str, Any]]:
    """读取全部快照 {key: {"payload": ..., "updated_at": iso|None}}。

    updated_at 是快照的**生成时间**，必须一并传给调用方：恢复出来的
    是上次成功数据，调用方要据此标 stale 并向用户披露生成时间，不能
    让旧快照继续冒充 fresh（2026-12-11 审计发现）。任何失败返回空 dict。
    """
    conn = None
    try:
        conn = _connect()
        if conn is None:
            return {}
        with conn.cursor() as cur:
            _ensure_schema(cur, conn)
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
    try:
        conn = _connect()
        if conn is None:
            return
        from psycopg.types.json import Jsonb

        with conn.cursor() as cur:
            _ensure_schema(cur, conn)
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
        logger.warning("snapshot save failed for %s: %s", key, exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
