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
from typing import Any

logger = logging.getLogger(__name__)

_TABLE_DDL = (
    "CREATE TABLE IF NOT EXISTS fa_snapshots ("
    "key TEXT PRIMARY KEY, payload JSONB, updated_at TIMESTAMPTZ DEFAULT now())"
)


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
            cur.execute(_TABLE_DDL)
            cur.execute("SELECT key, payload, updated_at FROM fa_snapshots")
            return {
                key: {
                    "payload": payload,
                    "updated_at": updated_at.isoformat() if updated_at else None,
                }
                for key, payload, updated_at in cur.fetchall()
            }
    except Exception as exc:
        logger.warning("snapshot load_all failed: %s", exc)
        return {}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def save(key: str, payload: Any) -> None:
    """UPSERT 一条快照；任何失败只打 warning，不抛。"""
    conn = None
    try:
        conn = _connect()
        if conn is None:
            return
        from psycopg.types.json import Jsonb

        with conn.cursor() as cur:
            cur.execute(_TABLE_DDL)
            cur.execute(
                "INSERT INTO fa_snapshots (key, payload, updated_at) "
                "VALUES (%s, %s, now()) "
                "ON CONFLICT (key) DO UPDATE "
                "SET payload = EXCLUDED.payload, updated_at = now()",
                (key, Jsonb(payload)),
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
