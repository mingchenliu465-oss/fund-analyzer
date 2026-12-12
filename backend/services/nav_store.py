"""净值最小落库：存储「基金代码 + 日期 + 累计净值」及抓取元数据。

回测需要反复读取单只基金的完整历史累计净值，每次都现拉 akshare 既慢又受
上游抖动影响（实测同一代码会出现空错误失败、重试才成功）。这里提供一个
与持仓库（portfolio.db）完全隔离的独立 SQLite 文件，只做缓存性质的落盘：

- 只存累计净值，绝不用单位净值替代（口径纪律与 fund_service.total_return_series
  一致：除息日单位净值会被扣掉分红，用它算收益等于把分红误算成亏损）。
- 累计净值缺失的行直接丢弃，不回退、不插值、不编造。
- 今日净值未到且距上次抓取超过一小时才刷新，合并新增净值与历史修订。
- 刷新失败或返回空帧时保留旧数据，记录尝试时间，按同一间隔退避重试。
- 路径可用环境变量 FUND_ANALYZER_NAV_DB_PATH 覆盖（与 conftest 隔离
  FUND_ANALYZER_DB_PATH 的做法同构），测试可传显式路径。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

import pandas as pd

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "database" / "nav_history.db"
_REFRESH_INTERVAL_SECONDS = 3600

# 落库 / 读取统一使用的列名（与 fund_service 的净值帧保持一致）
DATE_COL = "净值日期"
CUM_COL = "累计净值"


def default_db_path() -> Path:
    return Path(os.environ.get("FUND_ANALYZER_NAV_DB_PATH", str(_DEFAULT_DB_PATH)))


def _connect(db_path: Path | None) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS nav_history (
            code TEXT NOT NULL,
            date TEXT NOT NULL,
            cumulative_nav REAL NOT NULL,
            PRIMARY KEY (code, date)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS nav_fetch_meta (
            code TEXT PRIMARY KEY,
            fetched_at TEXT NOT NULL,
            latest_date TEXT
        )
        """
    )
    return conn


def _normalize(frame: pd.DataFrame) -> pd.DataFrame:
    """把任意来源的净值帧收敛为 [净值日期(datetime), 累计净值(float)]，按日升序。

    累计净值缺失/非数值的行直接丢弃；同一天多行保留最后一行（与
    fund_service._fetch_nav_history 的 drop_duplicates(keep="last") 一致）。
    """
    if frame is None:
        return pd.DataFrame(columns=[DATE_COL, CUM_COL])
    if DATE_COL not in frame.columns or CUM_COL not in frame.columns:
        raise ValueError(f"净值帧必须包含 {DATE_COL} 与 {CUM_COL} 两列")
    if frame.empty:
        return pd.DataFrame(columns=[DATE_COL, CUM_COL])
    out = pd.DataFrame(
        {
            DATE_COL: pd.to_datetime(frame[DATE_COL], errors="coerce"),
            CUM_COL: pd.to_numeric(frame[CUM_COL], errors="coerce"),
        }
    )
    out = out.dropna(subset=[DATE_COL, CUM_COL])
    out = out.drop_duplicates(subset=[DATE_COL], keep="last")
    return out.sort_values(DATE_COL).reset_index(drop=True)


def _record_fetch(conn: sqlite3.Connection, code: str, now: datetime) -> None:
    """记录本次抓取尝试；最新观测日只认不晚于今日的真实观测。

    未来日期是脏数据，不能当作"已取得今日净值"长期阻断刷新；
    fetched_at 只进不退，较早的并发抓取不得覆盖较新的记录。
    """
    today = now.date().isoformat()
    conn.execute(
        """
        INSERT INTO nav_fetch_meta (code, fetched_at, latest_date)
        VALUES (?, ?, (SELECT MAX(date) FROM nav_history WHERE code = ? AND date <= ?))
        ON CONFLICT(code) DO UPDATE SET
            fetched_at = excluded.fetched_at,
            latest_date = excluded.latest_date
        WHERE excluded.fetched_at >= nav_fetch_meta.fetched_at
        """,
        (code, now.isoformat(timespec="seconds"), code, today),
    )


def _needs_refresh(code: str, db_path: Path | None, now: datetime) -> bool:
    with closing(_connect(db_path)) as conn:
        meta = conn.execute(
            "SELECT fetched_at, latest_date FROM nav_fetch_meta WHERE code = ?",
            (code,),
        ).fetchone()
    if meta is None:
        return True  # 旧库已有净值但没有抓取记录，首次读取时刷新
    fetched_at, latest_date = meta
    if latest_date is not None and latest_date == now.date().isoformat():
        return False
    try:
        elapsed = (now - datetime.fromisoformat(fetched_at)).total_seconds()
    except (TypeError, ValueError):
        return True  # 元数据损坏时按需要刷新处理，不让读路径抛错
    return elapsed > _REFRESH_INTERVAL_SECONDS


def save_nav(
    code: str,
    frame: pd.DataFrame,
    db_path: Path | None = None,
    now: datetime | None = None,
) -> int:
    """把净值帧中的累计净值落库（按 code+date 覆盖写）。返回实际写入行数。"""
    now = now or datetime.now()
    normalized = _normalize(frame)
    # 未来日期的净值不可能是真实观测，丢弃而不是落库污染刷新判断。
    normalized = normalized[normalized[DATE_COL] <= pd.Timestamp(now.date())]
    if normalized.empty:
        return 0
    rows = [
        (code, d.strftime("%Y-%m-%d"), float(v))
        for d, v in zip(normalized[DATE_COL], normalized[CUM_COL])
    ]
    conn = _connect(db_path)
    try:
        conn.executemany(
            "INSERT OR REPLACE INTO nav_history (code, date, cumulative_nav) VALUES (?, ?, ?)",
            rows,
        )
        _record_fetch(conn, code, now)
        conn.commit()
    finally:
        conn.close()
    return len(rows)


def load_nav(code: str, db_path: Path | None = None) -> pd.DataFrame:
    """读出某基金的全部落库累计净值，列 [净值日期, 累计净值]，按日升序。

    库中没有该代码时返回同结构的空帧，不生成任何替代数据。
    """
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT date, cumulative_nav FROM nav_history "
            "WHERE code = ? AND date <= date('now', 'localtime') ORDER BY date ASC",
            (code,),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        return pd.DataFrame(columns=[DATE_COL, CUM_COL])
    return pd.DataFrame(
        {
            DATE_COL: pd.to_datetime([r[0] for r in rows]),
            CUM_COL: [float(r[1]) for r in rows],
        }
    )


def get_nav_history(
    code: str,
    fetcher: Callable[[str], pd.DataFrame | None] | None = None,
    db_path: Path | None = None,
    now: datetime | None = None,
) -> pd.DataFrame:
    """缓存优先地取得某基金的完整累计净值帧，按需刷新。

    库中无数据时直接抓取，异常上抛，取不到数据则返回空帧。旧库缺少抓取
    记录时立即刷新；已有记录时，今日净值未到且距上次尝试超过一小时才刷新。
    刷新成功后合并新增净值与历史修订，返回完整历史；刷新异常或无有效数据
    时保留并返回旧数据，记录本次尝试时间以退避重试。
    """
    now = (now or datetime.now()).replace(microsecond=0)
    # 同一基金的刷新串行化：并发抓取后写者可能拿的是较旧修订，
    # 无条件覆盖会把新净值改回去且当天不再刷新。
    with _code_lock(code, db_path):
        return _get_nav_history_locked(code, fetcher, db_path, now)


_LOCKS: dict[tuple[str, str], threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _code_lock(code: str, db_path: Path | None) -> threading.Lock:
    key = (str(db_path) if db_path is not None else "", code)
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.Lock())


def _get_nav_history_locked(
    code: str,
    fetcher: Callable[[str], pd.DataFrame | None] | None,
    db_path: Path | None,
    now: datetime,
) -> pd.DataFrame:
    stored = load_nav(code, db_path=db_path)
    if not stored.empty and not _needs_refresh(code, db_path, now):
        return stored
    if fetcher is None:
        from services import fund_service

        fetcher = fund_service.nav_history
    try:
        fetched = fetcher(code)
    except Exception:
        if stored.empty:
            raise
        fetched = None

    if fetched is not None and not fetched.empty:
        try:
            if save_nav(code, fetched, db_path=db_path, now=now):
                return load_nav(code, db_path=db_path)
        except sqlite3.Error:
            # 库不可写（锁超时等）不能让已有真实数据也读不出来；
            # 无存量时直接返回本次抓到的真实帧，不因落库失败丢数据。
            logger.exception("nav_store save failed for %s; serving fetched/stored data", code)
            if stored.empty:
                normalized = _normalize(fetched)
                return normalized[normalized[DATE_COL] <= pd.Timestamp(now.date())]
            return stored

    if not stored.empty:
        # 刷新失败也记录尝试时间，避免上游故障时每次读取都重新抓取；
        # 记录本身写失败时仍返回旧数据，退避失效好过读路径报错。
        try:
            with closing(_connect(db_path)) as conn:
                _record_fetch(conn, code, now)
                conn.commit()
        except sqlite3.Error:
            logger.exception("nav_store backoff record failed for %s", code)
    return stored
