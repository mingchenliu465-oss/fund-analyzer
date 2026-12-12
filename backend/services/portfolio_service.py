"""持仓管理服务：CRUD + 实时净值计算。

净值获取策略：
- 批量查询（list_holdings / portfolio_summary）：优先从已缓存的基金列表
  （_load_fund_list, TTL 1 小时, 启动预热）获取 NAV，避免 N+1 次 akshare 调用。
- 单条查询（add_holding / get_holding / mark_sold / update_holding）：调用
  fund_service.get_by_code() 获取实时净值（含 akshare 调用，3-8 秒）。
"""

from __future__ import annotations

import functools
import json
import logging
import math
import statistics
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import pandas as pd

from database import get_connection
from models.portfolio import DripCreate, HoldingCreate, HoldingItem, PortfolioSummary, SellRequest
from services import fund_service

logger = logging.getLogger(__name__)

# 写操作提交与快照刷新之间存在窗口：新交易配旧快照会让区间收益
# 混读且成本对账可能仍通过。同一把锁串行化「写+快照刷新」与
# 洞察的快照/现金流读取（单进程部署内有效）。
_WRITE_SNAPSHOT_LOCK = threading.RLock()


def _serialized_write(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with _WRITE_SNAPSHOT_LOCK:
            return func(*args, **kwargs)

    return wrapper


def _row_to_dict(row: Any) -> dict:
    return dict(row) if row else {}


# ---------------------------------------------------------------------------
# 交易变更审计日志
# ---------------------------------------------------------------------------
# 持仓表是可变状态：删除是硬删除、修改是覆盖、卖出是改字段。只看现存
# 记录时，"区间内买入又删掉"与"从未买过"长得一模一样，组合收益对账
# 只能靠快照成本差间接猜测，且同日增删/金额相抵时猜不出来。审计日志
# 把每次变更的 before/after 全行快照与变更本身写进同一事务：要么
# 变更与留痕一起提交，要么一起回滚，不存在改了没留痕的窗口。
# 审计写入失败必须让整个写操作失败——宁可这次改不了，也不能产生
# 一笔无痕变更（快照刷新失败可容忍，审计失败不可容忍，语义不同）。

_AUDIT_ACTIONS = ("create", "drip_create", "update", "delete", "sell")

# 影响现金流/成本对账的关键字段：这些字段被改，历史区间收益口径就变了。
# fund_name/fund_type/notes 不在内——改备注不该让区间收益判不可用。
_AUDIT_KEY_FIELDS = (
    "fund_code", "buy_date", "buy_amount", "buy_nav", "shares", "fee",
    "is_sold", "sell_date", "sell_amount", "sell_amount_auto", "sell_nav",
)


def _record_audit(
    conn: Any,
    action: str,
    before: dict | None,
    after: dict | None,
) -> None:
    """在调用方的事务内写一条审计行。before/after 为 holdings 全行 dict。"""
    if action not in _AUDIT_ACTIONS:
        raise ValueError(f"unknown audit action: {action}")
    holding_id = (after or before or {}).get("id")
    if holding_id is None:
        raise ValueError("audit log requires a holding id")
    conn.execute(
        "INSERT INTO holding_audit_log (holding_id, action, before_json, after_json) "
        "VALUES (?, ?, ?, ?)",
        [
            int(holding_id),
            action,
            json.dumps(before, ensure_ascii=False, sort_keys=True) if before else None,
            json.dumps(after, ensure_ascii=False, sort_keys=True) if after else None,
        ],
    )


def list_holding_audit_log(
    holding_id: int | None = None, limit: int = 100
) -> list[dict]:
    """读取审计日志（最新在前）。before/after 还原为 dict 或 None。"""
    limit = max(1, min(int(limit), 500))
    conn = get_connection()
    try:
        if holding_id is None:
            rows = conn.execute(
                "SELECT id, holding_id, action, before_json, after_json, recorded_at "
                "FROM holding_audit_log ORDER BY id DESC LIMIT ?",
                [limit],
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, holding_id, action, before_json, after_json, recorded_at "
                "FROM holding_audit_log WHERE holding_id = ? ORDER BY id DESC LIMIT ?",
                [holding_id, limit],
            ).fetchall()
    finally:
        conn.close()
    result = []
    for row in rows:
        entry = _row_to_dict(row)
        for key in ("before_json", "after_json"):
            raw = entry.pop(key)
            entry[key.removesuffix("_json")] = json.loads(raw) if raw else None
        result.append(entry)
    return result


def _calc_auto_sell_amount(shares: float, sell_nav: float) -> float:
    """按 份额 × 卖出净值 计算自动卖出金额，精确到分（ROUND_HALF_UP）。"""
    raw = Decimal(str(shares)) * Decimal(str(sell_nav))
    return float(raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _sell_fields(row: dict) -> dict[str, Any]:
    """从数据库行提取卖出相关字段与手动改额留痕标记。"""
    is_sold = bool(row.get("is_sold", 0))
    sell_amount = float(row["sell_amount"]) if row.get("sell_amount") is not None else None
    sell_amount_auto = (
        float(row["sell_amount_auto"]) if row.get("sell_amount_auto") is not None else None
    )
    sell_nav = float(row["sell_nav"]) if row.get("sell_nav") is not None else None
    sell_amount_adjusted = bool(
        is_sold
        and sell_amount_auto is not None
        and sell_amount is not None
        and abs(sell_amount - sell_amount_auto) > 0.005
    )
    return {
        "is_sold": is_sold,
        "sell_date": row.get("sell_date"),
        "sell_amount": sell_amount,
        "sell_amount_auto": sell_amount_auto,
        "sell_amount_adjusted": sell_amount_adjusted,
        "sell_nav": sell_nav,
    }


def _looks_mojibake(s: str) -> bool:
    """粗略判断字符串是否编码损坏（含多处问号或替换符）。"""
    if not s:
        return True
    if "\ufffd" in s:
        return True
    if s.count("?") >= 3:
        return True
    return False


def _resolve_fund_name(code: str, fallback: str) -> str:
    """解析基金权威名称，优先后端缓存列表，缺失/乱码时回退前端值。

    根治前端中文名编码损坏（?????）导致的脏数据：后端以 fund_code 为准，
    从已缓存基金列表取正确名称，即使前端传了乱码也会被覆盖。
    """
    code = str(code or "").strip()
    try:
        funds = fund_service._load_fund_list()
        for f in funds:
            if f.code == code and f.name and not _looks_mojibake(f.name):
                return f.name
    except Exception as exc:
        logger.warning("resolve fund name from list failed for %s: %s", code, exc)

    # 列表拿不到权威名且 fallback 是乱码/空时，尝试单只接口
    if not fallback or _looks_mojibake(fallback):
        try:
            detail = fund_service.get_by_code(code)
            if detail.name and not _looks_mojibake(detail.name):
                return detail.name
        except Exception:
            pass

    return fallback or code


# ---------------------------------------------------------------------------
# NAV 批量查询（基于缓存基金列表，无 akshare 调用）
# ---------------------------------------------------------------------------

def _build_nav_map() -> dict[str, tuple[float, str | None]]:
    """从已缓存的基金列表构建 code → (净值, 该净值的观测日) 映射。

    数据来源：fund_service._load_fund_list()，TTL 1 小时，启动时后台预热。
    该列表的 nav 字段来自 akshare 公募基金排行榜（fund_open_fund_rank_em），
    并携带榜单自带的 `日期` 作为观测日 —— 没有观测日就无法判断这份快照是否
    已经过期，也就无法避免把旧值当成"当前净值"。

    注意：排行榜只覆盖热门基金，非热门持仓基金的净值需单独用 get_by_code
    补齐（见 _get_holding_nav）。此映射仅用于组合总览的快速展示。
    """
    nav_map: dict[str, tuple[float, str | None]] = {}
    try:
        funds = fund_service._load_fund_list()
        for f in funds:
            if f.nav is not None and f.nav > 0:
                nav_map[f.code] = (f.nav, f.nav_date)
    except Exception as exc:
        logger.warning("Failed to build NAV map from fund list: %s", exc)
    return nav_map


# 持仓基金单独净值缓存（TTL 30 分钟），避免对非热门持仓重复调用 akshare
_HOLDING_NAV_TTL = 1800


def _set_holding_nav_cache(code: str, nav: float, nav_date: str | None) -> None:
    """写入持仓基金净值缓存（含**真实观测日**与写入时间）。

    `nav_date` 必须来自数据源，**绝不能用 date.today()**：那会把一份旧净值
    盖上今天的日期，正是"过期数据被伪装成当前数据"的典型形态，而且会让
    后续的新鲜度判断永远得到 fresh。
    """
    fund_service._set_cache(
        f"holding_nav:{code}",
        {
            "fund_code": code,
            "nav": float(nav),
            "nav_date": nav_date,
            "updated_at": datetime.now().isoformat(),
        },
        ttl=_HOLDING_NAV_TTL,
    )


def _usable_current_nav(nav: float | None, nav_date: str | None) -> bool:
    """该净值能否当作"当前净值"使用。

    两个条件缺一不可：数值本身有效（非 None、> 0），且经**真实交易日历**判定
    为 fresh。过期数据（含已退市/长期停牌）即便数值有效也不算当前净值。
    """
    if nav is None or nav <= 0:
        return False
    return fund_service.is_current_nav(nav_date)


def _get_holding_nav(code: str) -> tuple[float, str | None] | None:
    """获取单只持仓基金的净值及其观测日；拿不到返回 None。

    候选顺序：持仓净值缓存 → 基金列表（榜单）→ 单只接口。**过期候选不能
    截断查找**：缓存/榜单里的净值若已过期（交易日历判定非 fresh），必须
    继续查单只接口，单只接口可能已有更新的净值；只有单只接口也拿不到
    更新值时才返回过期候选（供调用方披露最后观测日，并由
    _getportfolio_nav_fallback 拒绝把它当当前净值）。同理，过期榜单值
    不得写入缓存覆盖可能更新的缓存值。

    返回的净值与观测日**只来自数据源**：绝不用买入净值、上次已知值、0 或
    固定值兜底。
    """
    # (nav, nav_date, 来源)；缓存命中不得重新写缓存续期，否则频繁访问会
    # 让一份 T-1 净值无限存活、挡住更新净值。
    candidates: list[tuple[float, str | None, str]] = []
    cached = fund_service._get_cache(f"holding_nav:{code}")
    if cached is not None and cached.get("nav", 0) > 0:
        candidates.append((cached["nav"], cached.get("nav_date"), "cache"))

    try:
        funds = fund_service._load_fund_list()
        summary = next((f for f in funds if f.code == code), None)
        if summary is not None and summary.nav is not None and summary.nav > 0:
            candidates.append((summary.nav, summary.nav_date, "ranking"))
    except Exception as exc:
        logger.warning("nav lookup from list failed for %s: %s", code, exc)

    for nav, nav_date, source in candidates:
        if fund_service.is_current_nav(nav_date):
            if source != "cache":
                _set_holding_nav_cache(code, nav, nav_date)
            return nav, nav_date

    # 候选全部过期或缺失：查单只接口，它可能已有更新净值。
    try:
        detail = fund_service.get_by_code(code)
    except Exception as exc:
        logger.warning("get_by_code nav failed for %s: %s", code, exc)
        detail = None

    if detail is not None and detail.nav is not None and detail.nav > 0:
        candidates.append((detail.nav, detail.nav_date, "detail"))
        if fund_service.is_current_nav(detail.nav_date):
            _set_holding_nav_cache(code, detail.nav, detail.nav_date)
            return detail.nav, detail.nav_date

    if not candidates:
        return None
    # 无 fresh 值：返回观测日最新的一份过期候选（仅供披露最后观测日）。
    def _obs(candidate: tuple[float, str | None, str]) -> date:
        return fund_service._to_date(candidate[1]) or date.min

    best = max(candidates, key=_obs)
    return best[0], best[1]


def _getportfolio_nav_fallback(code: str) -> tuple[float | None, str | None, bool]:
    """返回 (可作当前净值的值, 观测日, 是否 stale)。

    只有经**真实交易日历**判定为 fresh 的净值才算"当前净值"。数据源不可用、
    或数据已过期（含已退市 / 长期停牌）时一律返回 None —— 绝不使用买入价、
    上次已知值、0 或固定值兜底。

    过期时仍返回观测日：用于说明"最后一次已知数据是哪天"，而不是声称它是
    今天的净值。
    """
    entry = _get_holding_nav(code)
    if entry is None:
        return None, None, True

    nav, nav_date = entry
    if nav is None or nav <= 0:
        return None, nav_date, True
    if not fund_service.is_current_nav(nav_date):
        return None, nav_date, True
    return nav, nav_date, False


def _valuation_fields(row: dict, current_nav: float | None) -> dict[str, Any]:
    """持仓估值字段，严格区分浮动与已实现口径。

    已卖记录不再持有份额：current_nav/current_value/profit 一律为 None，
    不得用原份额乘当前净值展示随市场变化的「市值/浮盈」；已实现收益
    单独以 realized_profit = 卖出金额 − 成本（含买入费用）展示，
    卖出金额缺失时为 None，不推算。
    """
    shares = float(row["shares"])
    cost = float(row["buy_amount"]) + float(row.get("fee", 0))
    if row.get("is_sold"):
        sell_amount = row.get("sell_amount")
        realized = (
            round(float(sell_amount) - cost, 2) if sell_amount is not None else None
        )
        return {
            "current_nav": None,
            "current_value": None,
            "cost": cost,
            "profit": None,
            "profit_pct": None,
            "realized_profit": realized,
            "realized_profit_pct": (
                round(realized / cost * 100, 2)
                if realized is not None and cost > 0 else None
            ),
        }
    current_value = round(shares * current_nav, 2) if current_nav else None
    profit = round(current_value - cost, 2) if current_value is not None else None
    return {
        "current_nav": current_nav,
        "current_value": current_value,
        "cost": cost,
        "profit": profit,
        "profit_pct": round(profit / cost * 100, 2) if profit is not None and cost > 0 else None,
        "realized_profit": None,
        "realized_profit_pct": None,
    }


def _enrich_holding_from_map(row: dict, nav_map: dict[str, float]) -> HoldingItem:
    """使用预构建的 NAV 映射表构造 HoldingItem（无 akshare 调用）。

    与 _enrich_holding() 的区别：
    - _enrich_holding()：调用 fund_service.get_by_code() 获取实时净值（含 akshare）
    - _enrich_holding_from_map()：从预构建的 dict 取净值，O(1) 查找，无网络调用

    用于 list_holdings / portfolio_summary 等批量查询场景。
    """
    code = row["fund_code"]
    current_nav = nav_map.get(code)

    shares = float(row["shares"])
    buy_amount = float(row["buy_amount"])

    return HoldingItem(
        id=row["id"],
        fund_code=code,
        fund_name=row["fund_name"],
        fund_type=row.get("fund_type", ""),
        buy_date=row["buy_date"],
        buy_amount=buy_amount,
        buy_nav=float(row["buy_nav"]),
        shares=shares,
        fee=float(row.get("fee", 0)),
        notes=row.get("notes", ""),
        **_sell_fields(row),
        **_valuation_fields(row, current_nav),
    )


def _holding_no_nav(row: dict) -> HoldingItem:
    """为一条持仓记录构造 HoldingItem，但不做任何远程净值查询。

    用于 add_holding / update_holding / mark_sold 等写路径：写库后立即返回，
    净值与盈亏字段置空（由后续 list_holdings / portfolio_summary 走缓存 NAV
    映射表补齐展示），避免 akshare 慢查询阻塞写入或拖慢接口响应。
    """
    shares = float(row["shares"])
    buy_amount = float(row["buy_amount"])

    return HoldingItem(
        id=row["id"],
        fund_code=row["fund_code"],
        fund_name=row["fund_name"],
        fund_type=row.get("fund_type", ""),
        buy_date=row["buy_date"],
        buy_amount=buy_amount,
        buy_nav=float(row["buy_nav"]),
        shares=shares,
        fee=float(row.get("fee", 0)),
        notes=row.get("notes", ""),
        **_sell_fields(row),
        **_valuation_fields(row, None),
    )


# ---------------------------------------------------------------------------
# 单条实时查询（保留原有逻辑，用于 get_holding 等需要精确净值的场景）
# ---------------------------------------------------------------------------

def _enrich_holding(row: dict) -> HoldingItem:
    """为一条持仓记录补充当前净值、市值、盈亏。

    数据来源：fund_service.get_by_code()，调用 akshare 获取真实净值
    （约 3-8 秒）。用于单条持仓的精确净值查询。

    `get_by_code()` 对已终止/长期停牌的基金返回 nav=None，因此这里的
    current_nav 自然为 None，不会被旧净值填充；同时把观测日带出去。

    批量场景请使用 list_holdings() 的批量路径以避免 N+1 问题。
    """
    code = row["fund_code"]
    current_nav = None
    nav_date: str | None = None
    if row.get("is_sold"):
        # 已卖记录不做当前估值，也不必为它查净值。
        detail = None
    else:
        try:
            detail = fund_service.get_by_code(code)
        except Exception as exc:
            logger.warning("get_by_code failed for %s: %s", code, exc)
            detail = None

    if detail is not None:
        nav_date = detail.nav_date
        if _usable_current_nav(detail.nav, nav_date):
            current_nav = detail.nav

    shares = float(row["shares"])
    buy_amount = float(row["buy_amount"])

    return HoldingItem(
        id=row["id"],
        fund_code=code,
        fund_name=row["fund_name"],
        fund_type=row.get("fund_type", ""),
        buy_date=row["buy_date"],
        buy_amount=buy_amount,
        buy_nav=float(row["buy_nav"]),
        shares=shares,
        fee=float(row.get("fee", 0)),
        notes=row.get("notes", ""),
        **_sell_fields(row),
        **_valuation_fields(row, current_nav),
        nav_stale=current_nav is None and not row.get("is_sold"),
        nav_date=nav_date,
    )


# ── CRUD ────────────────────────────────────────────────────────────────────


@_serialized_write
def add_holding(data: HoldingCreate) -> HoldingItem:
    fund_name = _resolve_fund_name(data.fund_code, data.fund_name)
    with closing(get_connection()) as conn, conn:
        cur = conn.execute(
            """INSERT INTO holdings (fund_code, fund_name, fund_type, buy_date, buy_amount, buy_nav, shares, fee, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [data.fund_code, fund_name, data.fund_type, data.buy_date,
             data.buy_amount, data.buy_nav, data.shares, data.fee, data.notes],
        )
        row = conn.execute(
            "SELECT * FROM holdings WHERE id = ?", [cur.lastrowid]
        ).fetchone()
        _record_audit(conn, "create", None, _row_to_dict(row))
    _record_snapshot_after_write()
    return _holding_no_nav(_row_to_dict(row))


@_serialized_write
def mark_sold(holding_id: int, data: SellRequest) -> HoldingItem | None:
    with closing(get_connection()) as conn, conn:
        # 在读取份额和买入日期前取得写锁，避免并发修改导致卖出留痕失真。
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM holdings WHERE id = ?", [holding_id]
        ).fetchone()
        if existing is None:
            return None
        if existing["is_sold"]:
            raise ValueError("Holding already sold")

        sell_date = date.fromisoformat(data.sell_date)
        try:
            buy_date = date.fromisoformat(existing["buy_date"])
        except (TypeError, ValueError):
            buy_date = None  # 历史买入日期异常时仍允许卖出。
        if buy_date is not None and sell_date < buy_date:
            raise ValueError("卖出日期不能早于买入日期")

        auto_amount = _calc_auto_sell_amount(float(existing["shares"]), data.sell_nav)
        sell_amount = (
            float(data.sell_amount) if data.sell_amount is not None else auto_amount
        )

        updated = conn.execute(
            """UPDATE holdings
               SET is_sold = 1, sell_date = ?, sell_amount = ?, sell_amount_auto = ?, sell_nav = ?
               WHERE id = ? AND COALESCE(is_sold, 0) = 0""",
            [data.sell_date, sell_amount, auto_amount, data.sell_nav, holding_id],
        ).rowcount
        row = conn.execute("SELECT * FROM holdings WHERE id = ?", [holding_id]).fetchone()
        if row is None:
            return None
        if updated == 0:
            raise ValueError("Holding already sold")
        _record_audit(
            conn, "sell", _row_to_dict(existing), _row_to_dict(row)
        )
    _record_snapshot_after_write()
    return _holding_no_nav(_row_to_dict(row))


@_serialized_write
def delete_holding(holding_id: int) -> bool:
    with closing(get_connection()) as conn, conn:
        # 先在写锁内读出全行再删：审计的 before 必须是被删那一刻的
        # 真实状态，删完再读就什么都读不到了。
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute(
            "SELECT * FROM holdings WHERE id = ?", [holding_id]
        ).fetchone()
        if existing is None:
            return False
        conn.execute("DELETE FROM holdings WHERE id = ?", [holding_id])
        _record_audit(conn, "delete", _row_to_dict(existing), None)
    _record_snapshot_after_write()
    return True


@_serialized_write
def update_holding(holding_id: int, data: HoldingCreate) -> HoldingItem | None:
    with closing(get_connection()) as conn, conn:
        def read_holding():
            return conn.execute(
                "SELECT * FROM holdings WHERE id = ?", [holding_id]
            ).fetchone()

        existing = read_holding()
        if existing is None:
            return None
        before = _row_to_dict(existing)

        fund_name = None
        if not existing["is_sold"]:
            fund_name = _resolve_fund_name(data.fund_code, data.fund_name)
            updated = conn.execute(
                """UPDATE holdings SET fund_code=?, fund_name=?, fund_type=?, buy_date=?,
                   buy_amount=?, buy_nav=?, shares=?, fee=?, notes=?
                   WHERE id=? AND COALESCE(is_sold, 0) = 0""",
                [data.fund_code, fund_name, data.fund_type, data.buy_date,
                 data.buy_amount, data.buy_nav, data.shares, data.fee, data.notes, holding_id],
            ).rowcount
            if updated == 0:
                # 名称解析期间可能已被删除或卖出。
                existing = read_holding()
                if existing is None:
                    return None
                # 本次实际修改的 before 是重读到的状态，不是最初那行。
                before = _row_to_dict(existing)

        if existing["is_sold"]:
            if (
                data.fund_code.strip() != (existing["fund_code"] or "").strip()
                or data.buy_date.strip() != (existing["buy_date"] or "").strip()
                or any(
                    not math.isclose(
                        getattr(data, field),
                        existing[field] if existing[field] is not None else 0,
                        rel_tol=1e-9, abs_tol=1e-9,
                    )
                    for field in ("buy_amount", "buy_nav", "shares", "fee")
                )
            ):
                raise ValueError(
                    "已卖出持仓不可修改交易关键字段，如需更正请删除重建或走更正流程"
                )
            if fund_name is None:
                fund_name = _resolve_fund_name(data.fund_code, data.fund_name)
            conn.execute(
                "UPDATE holdings SET fund_name=?, fund_type=?, notes=? WHERE id=?",
                [fund_name, data.fund_type, data.notes, holding_id],
            )

        row = read_holding()
        if row is None:
            return None
        _record_audit(conn, "update", before, _row_to_dict(row))
    _record_snapshot_after_write()
    return _holding_no_nav(_row_to_dict(row))


# ── 查询 ────────────────────────────────────────────────────────────────────


def get_holding(holding_id: int) -> HoldingItem | None:
    conn = get_connection()
    row = conn.execute("SELECT * FROM holdings WHERE id = ?", [holding_id]).fetchone()
    conn.close()
    if not row:
        return None
    return _enrich_holding(_row_to_dict(row))


def list_holdings(include_sold: bool = False) -> list[HoldingItem]:
    """列出持仓记录，支持非热门基金的净值补齐。

    数据来源：
    - 持仓记录：SQLite
    - 当前净值：优先基金列表缓存（热门），非热门持仓用 get_by_code 补齐并缓存，
      确保任何用户持仓基金都能正确计算市值与盈亏，不因榜单缺失而变为 0。
    """
    conn = get_connection()
    if include_sold:
        rows = conn.execute("SELECT * FROM holdings ORDER BY buy_date DESC").fetchall()
    else:
        rows = conn.execute("SELECT * FROM holdings WHERE is_sold = 0 ORDER BY buy_date DESC").fetchall()
    conn.close()

    dict_rows = [_row_to_dict(r) for r in rows]
    if not dict_rows:
        return []
    nav_map = _build_nav_map()
    result: list[HoldingItem] = []
    for r in dict_rows:
        code = r["fund_code"]
        if r.get("is_sold"):
            result.append(_enrich_holding_from_map_r(r, code, None, False, None))
            continue
        entry = nav_map.get(code)
        if (
            entry is not None
            and entry[0] is not None
            and entry[0] > 0
            and fund_service.is_current_nav(entry[1])
        ):
            nav, nav_date, stale = entry[0], entry[1], False
        else:
            # 榜单缺失，或榜单快照本身已过期：单只补齐并重新判定新鲜度。
            nav, nav_date, stale = _getportfolio_nav_fallback(code)
            if nav is None and nav_date is None and entry is not None:
                # 保留榜单里的观测日，用来说明"最后已知数据是哪天"。
                nav_date = entry[1]
        result.append(_enrich_holding_from_map_r(r, code, nav, stale, nav_date))

    return result


def _enrich_holding_from_map_r(
    row: dict,
    code: str,
    current_nav: float | None,
    stale: bool = False,
    nav_date: str | None = None,
) -> HoldingItem:
    """基于单个持仓代码与净值构造 HoldingItem（供 list_holdings 使用）。"""
    shares = float(row["shares"])
    buy_amount = float(row["buy_amount"])

    return HoldingItem(
        id=row["id"],
        fund_code=code,
        fund_name=row["fund_name"],
        fund_type=row.get("fund_type", ""),
        buy_date=row["buy_date"],
        buy_amount=buy_amount,
        buy_nav=float(row["buy_nav"]),
        shares=shares,
        fee=float(row.get("fee", 0)),
        notes=row.get("notes", ""),
        **_sell_fields(row),
        **_valuation_fields(row, current_nav),
        nav_stale=stale and not row.get("is_sold"),
        nav_date=nav_date,
    )


def portfolio_summary() -> PortfolioSummary:
    """组合总览：当前持仓汇总。

    任何一笔当前净值不可用时，组合当前价值和盈亏保持 None，避免把
    部分估值误报为完整组合事实。
    """
    holdings = list_holdings(include_sold=False)
    total_cost = 0.0
    total_value = 0.0
    has_stale = False
    for h in holdings:
        total_cost += h.cost or 0
        if h.current_value is None:
            has_stale = True
        else:
            total_value += h.current_value
        if h.nav_stale:
            has_stale = True
    reported_value = None if has_stale and holdings else round(total_value, 2)
    reported_profit = (
        round(reported_value - total_cost, 2)
        if reported_value is not None and total_cost > 0
        else (0.0 if not holdings else None)
    )
    reported_profit_pct = (
        round(reported_profit / total_cost * 100, 2)
        if reported_profit is not None and total_cost > 0
        else (0.0 if not holdings else None)
    )

    # 纯读取：本函数由 GET /api/portfolio 调用，绝不能产生写操作。
    # 快照写入只由显式写路径在写操作成功后调用 _record_snapshot_after_write()
    # -> _upsert_snapshot（见下方），不得挂在 GET 上：
    # ① 读接口带副作用会破坏 HTTP 语义与缓存；
    # ② 历史曲线若只由"用户恰好打开过页面的日子"构成，数据严重有偏。

    return PortfolioSummary(
        total_cost=round(total_cost, 2),
        total_value=reported_value,
        total_profit=reported_profit,
        total_profit_pct=reported_profit_pct,
        holding_count=len(holdings),
        holdings=holdings,
        has_stale_nav=has_stale,
    )


# ---------------------------------------------------------------------------
# 资产历史快照
# ---------------------------------------------------------------------------

def _upsert_snapshot(
    total_value: float,
    total_cost: float,
    profit: float,
    profit_rate: float,
) -> None:
    """把当日组合快照写入 portfolio_snapshots（幂等 upsert）。

    ⚠️ 只能由显式的写路径调用（专用写接口 / 定时任务）。
    绝不可从 GET /api/portfolio 之类的只读路径调用。
    """
    today = date.today().isoformat()
    conn = get_connection()
    try:
        # 快照估值反映的持仓状态 = 当前审计日志最大 id 处的状
        # 态。写路径全程持 _WRITE_SNAPSHOT_LOCK，估值计算与此
        # 读取之间不会插入新的持仓变更。审计表不存在（极旧库
        # 未迁移）时留 NULL，对账退回自然日规则，不猜。
        try:
            row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS m FROM holding_audit_log"
            ).fetchone()
            audit_max_id = int(row["m"])
        except Exception:
            audit_max_id = None
        conn.execute(
            """INSERT INTO portfolio_snapshots
                   (date, total_value, total_cost, profit, profit_rate, audit_max_id)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(date) DO UPDATE SET
                   total_value = excluded.total_value,
                   total_cost  = excluded.total_cost,
                   profit      = excluded.profit,
                   profit_rate = excluded.profit_rate,
                   audit_max_id = excluded.audit_max_id""",
            [
                today,
                round(float(total_value), 2),
                round(float(total_cost), 2),
                round(float(profit), 2),
                round(float(profit_rate), 2),
                audit_max_id,
            ],
        )
        conn.commit()
    finally:
        conn.close()


def _record_snapshot_after_write() -> None:
    """持仓写操作成功后，把当日组合快照记一笔。

    这是 _upsert_snapshot 唯一的调用路径：只挂在显式写操作
    （add/update/delete/sell/auto_drip）成功之后，绝不挂在 GET 上。
    _upsert_snapshot 按日期幂等，同一天多次写只更新同一行。

    估值不完整（total_value/profit/profit_pct 为 None）时不写，
    避免把部分估值记成完整的历史事实；写快照本身失败只记日志，
    不能让已经成功的持仓写操作因此报错。
    """
    try:
        summary = portfolio_summary()
        if (
            summary.total_value is None
            or summary.total_profit is None
            or summary.total_profit_pct is None
        ):
            logger.info("snapshot skipped: portfolio valuation incomplete")
            return
        _upsert_snapshot(
            summary.total_value,
            summary.total_cost,
            summary.total_profit,
            summary.total_profit_pct,
        )
    except Exception as exc:  # noqa: BLE001 - 快照失败不得影响写操作
        logger.warning("snapshot after write failed: %s", exc)


def portfolio_history(period: str = "1M") -> list[dict]:
    """读取资产历史快照，按 period 过滤日期范围。

    period: 1W / 1M / 3M / 1Y / ALL
    返回日粒度数据（未聚合），供前端画资产/收益率曲线。
    """
    days_map = {"1W": 7, "1M": 30, "3M": 90, "1Y": 365}
    days = days_map.get(period)
    cutoff = None
    if days is not None:
        cutoff = (datetime.now() - timedelta(days=days)).date().isoformat()

    conn = get_connection()
    if cutoff:
        rows = conn.execute(
            "SELECT date, total_value, total_cost, profit, profit_rate "
            "FROM portfolio_snapshots WHERE date >= ? ORDER BY date ASC",
            [cutoff],
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT date, total_value, total_cost, profit, profit_rate "
            "FROM portfolio_snapshots ORDER BY date ASC"
        ).fetchall()
    conn.close()

    return [
        {
            "date": row["date"],
            "total_value": row["total_value"],
            "total_cost": row["total_cost"],
            "profit": row["profit"],
            "profit_rate": row["profit_rate"],
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# 收益归因（区间收益来自哪里）
# ---------------------------------------------------------------------------

# 净值区间最大自然日跨度：超过视为停牌/数据断档后恢复，涨跌不是「今日收益」。
_MAX_NAV_INTERVAL_DAYS = 15
# 已卖批次纳入归因候选的回望窗口（须覆盖净值区间 + T-1 滞后）。
_SOLD_LOT_LOOKBACK_DAYS = 45


def _nav_change_detail_ex(code: str) -> tuple[dict[str, Any] | None, str]:
    """_nav_change_detail + 不可用原因：missing（取不到）/ stale / gap。

    榜单兜底只允许 missing：已确认最新观测过期或区间断档时，再用榜单
    涨幅会绕过断档保护、把跨期涨跌冒充今日收益。
    """
    detail, reason = _nav_change_detail_impl(code)
    return detail, reason


def _nav_change_detail(code: str) -> dict[str, Any] | None:
    return _nav_change_detail_impl(code)[0]


def _nav_change_detail_impl(code: str) -> tuple[dict[str, Any] | None, str]:
    """最近两次净值观测的完整口径，拿不到/不可用返回 None。

    返回 dict：unit_nav / prev_unit_nav（**单位净值**，唯一可乘份额估值
    的口径）、change_pct（**累计净值**比值的总回报涨幅%，除息日不把分红
    记成亏损）、nav_date / prev_nav_date（真实观测日，界定归因区间）、
    series（近 30 条 (date, 单位净值, 累计净值)，供区间内买卖批次定位
    买入/卖出日的累计净值）。

    累计净值水平绝不乘份额：它含历史分红累积，尺度不等于可赎回单位净值。
    新鲜度闸门：最新观测非 fresh、或与上一观测间隔超过
    _MAX_NAV_INTERVAL_DAYS（停牌恢复的跨期涨跌）时返回 None。
    """
    try:
        df = fund_service._fetch_nav_history(code)
        if df is None or df.empty or len(df) < 2:
            return None, "missing"
        # 这里需要累计净值**水平值**本身（加法口径 Δ累计/上一单位、
        # ETF 比值口径分别处理），不能用 total_return_series 的
        # 总收益指数替代——指数已连乘分红再投资，水平含义不同。
        if "累计净值" not in df.columns:
            return None, "missing"
        basis = pd.to_numeric(df["累计净值"], errors="coerce")
        rows: list[tuple[date, float, float, float | None]] = []
        for (_, row), cum in zip(df.iterrows(), basis):
            obs = fund_service._to_date(row.get("净值日期"))
            try:
                unit = float(row.get("单位净值"))
                cum_value = float(cum)
            except (TypeError, ValueError):
                continue
            if obs is None or not (
                math.isfinite(unit) and unit > 0
                and math.isfinite(cum_value) and cum_value > 0
            ):
                continue
            try:
                growth = float(row.get("日增长率"))
                if not math.isfinite(growth):
                    growth = None
            except (TypeError, ValueError):
                growth = None
            rows.append((obs, unit, cum_value, growth))
        if len(rows) < 2:
            return None, "missing"
        rows.sort(key=lambda item: item[0])
        # 同日重复观测保留最后一条。
        deduped: list[tuple[date, float, float, float | None]] = []
        for item in rows:
            if deduped and deduped[-1][0] == item[0]:
                deduped[-1] = item
            else:
                deduped.append(item)
        if len(deduped) < 2:
            return None, "missing"
        nav_date, unit_nav, cum_nav, growth = deduped[-1]
        prev_date, prev_unit_nav, prev_cum_nav, _ = deduped[-2]
        if prev_date >= nav_date:
            return None, "missing"
        if not fund_service.is_current_nav(nav_date):
            logger.warning(
                "nav change %s: last observation %s is not current; refusing to "
                "report it as today's move", code, nav_date,
            )
            return None, "stale"
        if (nav_date - prev_date).days > _MAX_NAV_INTERVAL_DAYS:
            logger.warning(
                "nav change %s: interval %s..%s spans %d days; not a daily move",
                code, prev_date, nav_date, (nav_date - prev_date).days,
            )
            return None, "gap"
        is_etf = fund_service._is_etf_code(code)
        # 涨幅口径（实测 2026-12-11）：场外基金累计净值是加法口径
        # （单位净值+累计分红），真实日收益 = 累计净值增量/上一单位净值，
        # 与官方日增长率一致（161725：-0.0065/0.635=-1.02%）；累计比值
        # 会把贡献金额压到无法与市值变化对账。ETF 累计净值经份额折算
        # 调整、尺度与单位净值脱钩，只能用累计比值。官方日增长率可用
        # 且与累计增量方向一致时优先用它。
        additive_pct = (cum_nav - prev_cum_nav) / prev_unit_nav * 100
        ratio_pct = (cum_nav / prev_cum_nav - 1) * 100
        computed_pct = ratio_pct if is_etf else additive_pct
        # 官方日增长率优先，但须与累计净值推出的涨幅在舍入误差
        # 内一致：方向对、量级错的脏增长率不得直接放大贡献金
        # 额。容差按舍入来源推导而非固定 0.1 个百分点——固定
        # 容差会放过小涨幅下 10 倍的量级错误（推算 0.01%、
        # 官方 0.10%）。累计净值 4 位小数，两端各 ±0.00005，
        # 增量误差 ≤0.0001，除以分母换算成百分点；日增长率
        # 2 位小数，舍入 ±0.005。
        def _within_rounding(candidate: float, denominator: float) -> bool:
            return (
                growth is not None
                and growth != 0
                and (cum_nav - prev_cum_nav) * growth > 0
                and abs(growth - candidate) <= 0.005 + 0.01 / denominator
            )

        if is_etf is None:
            # 身份未知：官方增长率本身与类型无关，但仍须能被
            # 加法或比值任一口径在舍入内复现；两者都对不上
            # 说明数据自相矛盾，判不可用，不猜口径硬算。
            if growth is not None and growth != 0:
                if _within_rounding(additive_pct, prev_unit_nav) or _within_rounding(
                    ratio_pct, prev_cum_nav
                ):
                    change_pct = growth
                else:
                    return None, "missing"
            else:
                change_pct = additive_pct
        elif _within_rounding(
            computed_pct, prev_cum_nav if is_etf else prev_unit_nav
        ):
            change_pct = growth
        else:
            change_pct = computed_pct
        return {
            "unit_nav": unit_nav,
            "prev_unit_nav": prev_unit_nav,
            "change_pct": change_pct,
            "nav_date": nav_date,
            "prev_nav_date": prev_date,
            "series": [(d, u, c) for d, u, c, _g in deduped[-30:]],
            "is_etf": is_etf,
        }, "ok"
    except Exception:
        return None, "missing"


def _etf_nav_change(code: str) -> tuple[float, float, float]:
    """场内 ETF 最近两条**基金净值** (今日单位净值, 上一单位净值, 累计净值涨幅%)。

    必须用净值而不是二级市场收盘价：ETF 会相对净值折溢价，拿市场价当
    净值会让「今日收益」混进折溢价变动。净值路径与场外基金一致。
    不可用返回 (0.0, 0.0, 0.0)。
    """
    return _open_fund_nav_change(code)


def _open_fund_nav_change(code: str) -> tuple[float, float, float]:
    """最近两条净值 (今日单位净值, 上一单位净值, 累计净值涨幅%)。

    单位净值供乘份额估值；涨幅走累计净值（除息日单位净值下跌是分红
    到账，不是亏损）。不可用返回 (0.0, 0.0, 0.0)，绝不把过期观测的
    涨跌当成今日收益。
    """
    detail = _nav_change_detail(code)
    if detail is None:
        return 0.0, 0.0, 0.0
    return detail["unit_nav"], detail["prev_unit_nav"], detail["change_pct"]


def _series_at(series: list[tuple[date, float, float]], target: date):
    """series 中 target 当日或此前最近一条 (date, 单位净值, 累计净值)，无则 None。"""
    found = None
    for item in series:
        if item[0] <= target:
            found = item
        else:
            break
    return found


def _lot_attribution(lot: Any, detail: dict[str, Any]) -> dict[str, Any] | None:
    """单个批次在净值区间 (prev_nav_date, nav_date] 内的归因。

    返回 {contribution, base_value, current_value, held_shares}，或 None
    表示该批次在区间开始前已卖出、与本区间无关。口径：
    - 全程持有：贡献 = 份额 × 上一单位净值 × 累计净值涨幅（分红不记亏损，
      市值 = 份额 × 今日单位净值）；
    - 区间内买入：只计买入后涨幅，贡献 = 份额 × 买入净值 ×
      (累计净值_今日/累计净值_买入日 − 1)，买入日无观测时退化为
      份额 × (今日单位净值 − 买入净值)；base 为买入资本；
    - 区间内卖出：贡献 = 卖出金额 − 区间初市值（或买入资本），不含区间
      内现金分红（无到账记录，不推算），current_value = 0（已不持有）；
    - 买入日晚于最新净值日：尚未进入净值区间，贡献 0，市值按买入净值计；
    - 卖出日晚于最新净值日：区间内仍持有，按全程/区间买入口径计。
    批次日期/金额不可解析时抛 ValueError，由调用方记为不可用。
    """
    shares = float(lot.shares)
    buy_nav = float(lot.buy_nav)
    if not (math.isfinite(shares) and shares > 0 and math.isfinite(buy_nav) and buy_nav > 0):
        raise ValueError("invalid lot shares/buy_nav")
    nav_date: date = detail["nav_date"]
    prev_date: date = detail["prev_nav_date"]
    unit_nav: float = detail["unit_nav"]
    prev_unit_nav: float = detail["prev_unit_nav"]
    series = detail["series"]

    buy_raw = getattr(lot, "buy_date", None)
    buy_date = fund_service._to_date(buy_raw) if buy_raw else None
    if buy_raw is not None and buy_date is None:
        # 空字符串/不可解析的买入日不能当作长期持有。
        raise ValueError("invalid buy_date")
    is_sold = bool(getattr(lot, "is_sold", False))
    sell_date = None
    sell_amount = None
    if is_sold:
        sell_date = fund_service._to_date(getattr(lot, "sell_date", None))
        if sell_date is None:
            raise ValueError("sold lot without valid sell_date")
        if sell_date <= prev_date:
            return None  # 区间开始前已卖出，与本区间收益无关
        raw_amount = getattr(lot, "sell_amount", None)
        sell_amount = float(raw_amount) if raw_amount is not None else None
        if sell_date <= nav_date and not (
            sell_amount is not None and math.isfinite(sell_amount) and sell_amount > 0
        ):
            raise ValueError("sold lot without valid sell_amount")

    bought_in_interval = buy_date is not None and prev_date < buy_date <= nav_date
    if buy_date is not None and buy_date > nav_date:
        if is_sold:
            return None  # 买入卖出都在净值区间之后，与本区间无关
        return {
            "contribution": 0.0,
            "base_value": 0.0,
            "current_value": shares * buy_nav,
            "held_shares": shares,
            "not_yet_valued": True,
        }
    fee = float(getattr(lot, "fee", 0) or 0)
    if not math.isfinite(fee) or fee < 0:
        raise ValueError("invalid fee")

    if bought_in_interval:
        # base 含买入费用，与已实现收益（卖出金额−含费成本）同一口径。
        base_value = shares * buy_nav + fee
        start_obs = _series_at(series, buy_date)
        start_cum = start_obs[2] if start_obs is not None and start_obs[0] == buy_date else None
    else:
        base_value = shares * prev_unit_nav
        start_cum = series[-2][2] if len(series) >= 2 else None

    if is_sold and sell_date is not None and sell_date <= nav_date:
        # 限定口径：卖出贡献不含区间内现金分红——系统无分红到账记录，
        # 用累计/单位净值差估算会与全程持有的累计比值口径不一致，不推算。
        return {
            "contribution": sell_amount - base_value,
            "base_value": base_value,
            "current_value": 0.0,
            "held_shares": 0.0,
            "not_yet_valued": False,
        }

    if bought_in_interval:
        if start_cum and series:
            if detail.get("is_etf"):
                contribution = shares * buy_nav * (series[-1][2] / start_cum - 1)
            else:
                # 场外累计净值加法口径：买入后每份收益 = 累计净值增量。
                contribution = shares * (series[-1][2] - start_cum)
        else:
            contribution = shares * (unit_nav - buy_nav)
        contribution -= fee
    else:
        contribution = base_value * detail["change_pct"] / 100
    return {
        "contribution": contribution,
        "base_value": base_value,
        "current_value": shares * unit_nav,
        "held_shares": shares,
        "not_yet_valued": False,
    }


def attribution() -> dict:
    """收益归因：回答「最近一个净值区间我的组合为什么涨跌」。

    口径（严格）：
    - 区间由每只基金最近两次真实净值观测日界定 (prev_nav_date, nav_date]；
    - 市值一律份额 × **单位净值**，累计净值水平绝不乘份额；涨幅优先官方
      日增长率，场外基金退化为累计净值增量/上一单位净值（加法口径，
      除息不记亏损且贡献可与市值变化对账），ETF 用累计净值比值；
    - 按批次处理区间内交易：区间内买入只计买入后涨幅，区间内卖出计
      卖出金额相对区间初市值的已实现贡献，区间前已卖批次不计；
    - 净值不可用/批次数据不可解析的持仓不进入收益，summary 标
      partial/unavailable 并给出 unavailable_count，绝不以 0 冒充；
    - 榜单 change_pct 仅在该基金无区间内交易歧义（买入/卖出均早于净值日
      前 15 天）时使用，此时 prev_nav_date 为 None、nav_source="ranking"；
      历史净值已确认过期/断档时不许榜单绕过。
    """
    lots = list_holdings(include_sold=True)
    today = date.today()
    active_lots = [lot for lot in lots if not getattr(lot, "is_sold", False)]
    sold_candidates = []
    for lot in lots:
        if not getattr(lot, "is_sold", False):
            continue
        sell_day = fund_service._to_date(getattr(lot, "sell_date", None))
        # 卖出日不可解析的已卖记录不能静默过滤：纳入并记为不可用。
        if sell_day is None or sell_day >= today - timedelta(days=_SOLD_LOT_LOOKBACK_DAYS):
            sold_candidates.append(lot)
    relevant_lots = active_lots + sold_candidates

    empty_summary = {
        "status": "empty",
        "total_assets": 0.0,
        "today_return": 0.0,
        "today_return_pct": 0.0,
        "holding_count": 0,
        "unavailable_count": 0,
        "unavailable_fund_count": 0,
        "excluded_count": 0,
        "not_yet_valued_count": 0,
        "sold_only": False,
        "has_stale_nav": False,
        "gainers_count": 0,
        "losers_count": 0,
        "top_gainer_name": None,
        "top_loser_name": None,
        "note": "收益归因按最近两次真实净值观测区间、逐批次计入区间内买卖；市值用单位净值，涨幅用官方日增长率/累计净值增量",
    }
    if not active_lots and not sold_candidates:
        return {
            "today_return": 0.0,
            "today_return_pct": 0.0,
            "yesterday_value": 0.0,
            # 全部卖出超过回望窗口也仍是纯已卖组合，不是空组合。
            "summary": {**empty_summary,
                        "sold_only": any(getattr(lot, "is_sold", False) for lot in lots)},
            "contributions": [],
            "top_gainer": None,
            "top_loser": None,
        }

    ranking: dict[str, dict[str, Any]] = {}
    try:
        for f in fund_service._load_fund_list():
            ranking[f.code] = {
                "nav": f.nav,
                "change_pct": f.change_pct,
                "nav_date": fund_service._to_date(f.nav_date),
                "current": fund_service.is_current_nav(f.nav_date),
            }
    except Exception:
        pass

    lots_by_code: dict[str, list[Any]] = {}
    for lot in relevant_lots:
        lots_by_code.setdefault(lot.fund_code, []).append(lot)

    def ranking_detail(code: str, code_lots: list[Any]) -> dict[str, Any] | None:
        """榜单口径 detail：无真实 prev_nav_date，只允许无区间交易歧义时用。

        歧义 = 买入日不可解析、或买入在净值日前 15 天内（可能落在真实
        区间内）、或卖出在净值日前 15 天后（可能落在区间内）。
        更早的卖出在任何 ≤15 天区间下都已排除，不构成歧义。
        """
        info = ranking.get(code)
        if not (
            info and info["current"] and info["nav_date"] is not None
            and info["nav"] is not None and info["nav"] > 0
            and info["change_pct"] is not None
            and math.isfinite(float(info["change_pct"]))
            and float(info["change_pct"]) > -100
        ):
            return None
        boundary = info["nav_date"] - timedelta(days=_MAX_NAV_INTERVAL_DAYS)
        for lot in code_lots:
            buy_day = fund_service._to_date(getattr(lot, "buy_date", None))
            if getattr(lot, "buy_date", None) is not None and buy_day is None:
                return None
            if buy_day is not None and buy_day > boundary:
                return None
            if getattr(lot, "is_sold", False):
                sell_day = fund_service._to_date(getattr(lot, "sell_date", None))
                if sell_day is None or sell_day > boundary:
                    return None
        nav = float(info["nav"])
        change_pct = float(info["change_pct"])
        return {
            "unit_nav": nav,
            "prev_unit_nav": nav / (1 + change_pct / 100),
            "change_pct": change_pct,
            "nav_date": info["nav_date"],
            # 内部界定用：真实 prev 在 [boundary, nav_date) 内，取
            # boundary 为下界——买入/卖出恰在 boundary 时都落在真实
            # 区间开始之前（sell<=prev 排除、buy<=prev 非区间内买入），
            # 与歧义判定一致；取 boundary-1 会把 boundary 当日卖出
            # 误计为区间内已实现贡献。对外 prev_nav_date 仍为 None。
            "prev_nav_date": boundary,
            "series": [],
            "is_etf": fund_service._is_etf_code(code),
        }

    def resolve(code: str) -> tuple[dict[str, Any] | None, str]:
        code_lots = lots_by_code[code]
        ranked = ranking_detail(code, code_lots)
        if ranked is not None:
            return ranked, "ranking"
        detail, reason = _nav_change_detail_ex(code)
        if detail is not None:
            return detail, "nav_history"
        # 历史已确认过期/断档时不许榜单绕过；仅取不到时榜单兜底
        # （此时 ranked 已因歧义为 None，实际不会命中，保留作防御）。
        if reason == "missing" and ranked is not None:
            return ranked, "ranking"
        return None, "unavailable"

    # 历史净值抓取并行化，避免冷缓存串行超时。
    with ThreadPoolExecutor(max_workers=min(4, len(lots_by_code))) as executor:
        resolved = dict(zip(lots_by_code, executor.map(resolve, lots_by_code)))

    contributions: list[dict] = []
    total_base_value = 0.0
    total_today_value = 0.0
    unavailable_count = 0
    unavailable_codes: set[str] = set()
    excluded_count = 0
    not_yet_valued_count = 0

    for code, code_lots in lots_by_code.items():
        detail, nav_source = resolved[code]
        if detail is None:
            unavailable_count += len(code_lots)
            unavailable_codes.add(code)
            continue

        grouped: dict[str, Any] | None = None
        for lot in code_lots:
            try:
                result = _lot_attribution(lot, detail)
            except (TypeError, ValueError):
                unavailable_count += 1
                unavailable_codes.add(code)
                continue
            if result is None:
                excluded_count += 1
                continue
            if grouped is None:
                grouped = {
                    "fund_code": code,
                    "fund_name": lot.fund_name,
                    "fund_type": getattr(lot, "fund_type", ""),
                    "current_value": 0.0,
                    "nav_stale": False,
                    "shares": 0.0,
                    "nav": round(detail["unit_nav"], 4),
                    "prev_nav": round(detail["prev_unit_nav"], 4),
                    "change_pct": round(detail["change_pct"], 2),
                    "contribution": 0.0,
                    "nav_date": detail["nav_date"].isoformat(),
                    "prev_nav_date": (
                        detail["prev_nav_date"].isoformat()
                        if nav_source == "nav_history" else None
                    ),
                    "nav_source": nav_source,
                    "not_yet_valued_count": 0,
                }
            grouped["contribution"] += result["contribution"]
            grouped["current_value"] += result["current_value"]
            grouped["shares"] += result["held_shares"]
            if result.get("not_yet_valued"):
                grouped["not_yet_valued_count"] += 1
                not_yet_valued_count += 1
            total_base_value += result["base_value"]
            total_today_value += result["current_value"]
        if grouped is not None:
            grouped["shares"] = round(grouped["shares"], 2)
            contributions.append(grouped)

    if not contributions:
        if unavailable_count == 0:
            # 全部批次都在区间前已卖出：本区间无持仓收益，非数据不可用。
            return {
                "today_return": 0.0,
                "today_return_pct": 0.0,
                "yesterday_value": 0.0,
                "summary": {**empty_summary, "excluded_count": excluded_count,
                            "sold_only": not active_lots and any(getattr(lot, "is_sold", False) for lot in lots)},
                "contributions": [],
                "top_gainer": None,
                "top_loser": None,
            }
        return {
            "today_return": None,
            "today_return_pct": None,
            "yesterday_value": None,
            "summary": {
                **empty_summary,
                "status": "unavailable",
                "holding_count": len(lots_by_code),
                "unavailable_count": unavailable_count,
                "unavailable_fund_count": len(unavailable_codes),
                "excluded_count": excluded_count,
                "has_stale_nav": True,
                "sold_only": not active_lots and any(getattr(lot, "is_sold", False) for lot in lots),
                "total_assets": None,
                "today_return": None,
                "today_return_pct": None,
                "note": "持仓净值不可用，未计算组合区间收益",
            },
            "contributions": [],
            "top_gainer": None,
            "top_loser": None,
        }

    for c in contributions:
        c["contribution"] = round(c["contribution"], 2)
        c["current_value"] = round(c["current_value"], 2)
    today_return = round(sum(c["contribution"] for c in contributions), 2)
    total_abs = sum(abs(c["contribution"]) for c in contributions)
    for c in contributions:
        c["contribution_rate"] = (
            round(c["contribution"] / total_abs, 4) if total_abs > 0 else 0.0
        )
    contributions.sort(key=lambda c: c["contribution"], reverse=True)
    today_return_pct = (
        round(today_return / total_base_value * 100, 2) if total_base_value > 0 else None
    )
    gainers = [c for c in contributions if c["contribution"] > 0]
    losers = [c for c in contributions if c["contribution"] < 0]
    summary = {
        "status": "partial" if unavailable_count else "complete",
        "total_assets": round(total_today_value, 2),
        "today_return": today_return,
        "today_return_pct": today_return_pct,
        "holding_count": len(contributions) + len(unavailable_codes - {c["fund_code"] for c in contributions}),
        "unavailable_count": unavailable_count,
        "unavailable_fund_count": len(unavailable_codes),
        "excluded_count": excluded_count,
        "not_yet_valued_count": not_yet_valued_count,
        "gainers_count": len(gainers),
        "losers_count": len(losers),
        "top_gainer_name": gainers[0]["fund_name"] if gainers else None,
        "top_loser_name": losers[-1]["fund_name"] if losers else None,
        "has_stale_nav": unavailable_count > 0,
        "sold_only": not active_lots and any(getattr(lot, "is_sold", False) for lot in lots),
        "note": empty_summary["note"]
        + ("；不可用持仓未计入" if unavailable_count else "")
        + ("；最新净值日后买入的批次尚未进入净值区间，市值按买入净值计" if not_yet_valued_count else ""),
    }
    return {
        "today_return": today_return,
        "today_return_pct": today_return_pct,
        "yesterday_value": round(total_base_value, 2),
        "summary": summary,
        "contributions": contributions,
        "top_gainer": gainers[0] if gainers else None,
        "top_loser": losers[-1] if losers else None,
    }


# ---------------------------------------------------------------------------
# 自动定投（定投计划 → 自动生成日期/取净值/算份额 → 批量入库）
# ---------------------------------------------------------------------------

# 基金通常每个交易日公布净值。14 个自然日覆盖周末和春节等长假，
# 并留出余量（如 2026 年春节连同前一周六连续休市 10 天）。
_DRIP_MAX_NAV_AGE_DAYS = 14


def _generate_drip_dates(start_date: str, end_date: str, frequency: str, schedule_day: int) -> list[str]:
    """生成定投日期序列（yyyy-mm-dd 升序）。

    frequency: daily → 每个自然日；monthly → 每月的 day_of_month 号；
               weekly → 每周 schedule_day（1=周一、7=周日）。
    end_date 按自然日边界：生成的日期 <= end_date 才纳入。
    """
    start = datetime.strptime(start_date, "%Y-%m-%d").date()
    end = datetime.strptime(end_date, "%Y-%m-%d").date()
    dates: list[str] = []
    cursor = start

    while cursor <= end:
        if frequency == "daily":
            target = cursor
        elif frequency == "weekly":
            # Python weekday(): 周一=0；接口语义：周一=1。取 cursor 当日或之后
            # 最近的目标星期，避免起始日在目标星期之后时漏掉下一周。
            offset = ((schedule_day - 1) - cursor.weekday()) % 7
            target = cursor + timedelta(days=offset)
        else:  # monthly
            last_day = 28
            try:
                # 找本月最后一天
                if cursor.month == 12:
                    next_month_first = cursor.replace(year=cursor.year + 1, month=1, day=1)
                else:
                    next_month_first = cursor.replace(month=cursor.month + 1, day=1)
                last_day = (next_month_first - timedelta(days=1)).day
            except ValueError:
                last_day = 28
            day = min(schedule_day, last_day)
            target = cursor.replace(day=day)

        if start <= target <= end:
            dates.append(target.isoformat())

        # 前进
        if frequency == "weekly":
            cursor += timedelta(days=7)
        elif frequency == "daily":
            cursor += timedelta(days=1)
        else:
            if cursor.month == 12:
                cursor = cursor.replace(year=cursor.year + 1, month=1, day=1)
            else:
                cursor = cursor.replace(month=cursor.month + 1, day=1)

    return dates


def _lookup_nav_on(df, target_iso: str) -> tuple[float, date] | None:
    """找定投日或之前最近一个交易日的单位净值及净值日期。

    df 需含"净值日期"(datetime) 与"单位净值"列，且已按日期升序。
    """
    import pandas as pd

    if df is None or df.empty:
        return None
    target = pd.Timestamp(target_iso)
    mask = df["净值日期"] <= target
    if not mask.any():
        return None
    row = df.loc[mask].iloc[-1]
    return float(row["单位净值"]), row["净值日期"].date()


def auto_drip(data: DripCreate) -> dict:
    """自动定投：生成日期序列 → 取历史净值 → 计算份额 → 批量入库。

    返回：{"created": count, "items": [HoldingItem...], "skipped": [{date, reason}]}
    """
    from services import fund_service

    upper = data.fund_code.strip().upper()
    dt = datetime.strptime(data.start_date, "%Y-%m-%d").date()

    # 1) 生成定投日期
    day = data.day_of_week if data.day_of_week else 1
    dates = _generate_drip_dates(data.start_date, data.end_date, data.frequency, day)
    if not dates:
        return {"created": 0, "items": [], "skipped": [{"date": data.start_date, "reason": "定投日期为空，请检查开始/结束日期"}]}

    # 1.5) 权威基金名（避免前端编码损坏写入乱码）
    fund_name = _resolve_fund_name(data.fund_code, data.fund_name)

    # 2) 取历史**净值**（一次性）。ETF 也用净值：定投买入的是基金份额，
    #    成交依据是净值，不是二级市场收盘价（两者会相对折溢价）。
    nav_df = None
    try:
        nav_df = fund_service._fetch_nav_history(upper)
    except Exception as exc:
        logger.warning("auto_drip nav fetch failed for %s: %s", upper, exc)
        nav_df = None

    # 3) 在写事务外逐期匹配净值、校验时效并计算份额。
    orders: dict[str, tuple[float, float]] = {}
    skip_reasons: dict[str, str] = {}
    for d in dates:
        quote = _lookup_nav_on(nav_df, d)
        if quote is None or quote[0] <= 0:
            skip_reasons[d] = f"定投日 {d} 无可用净值（可能是非交易日或数据缺失）"
            continue
        nav, nav_date = quote
        nav_age = (date.fromisoformat(d) - nav_date).days
        if nav_age > _DRIP_MAX_NAV_AGE_DAYS:
            skip_reasons[d] = f"最近净值日期为 {nav_date}，距定投日 {nav_age} 天，净值已过期"
            continue
        orders[d] = (nav, round(data.amount / nav, 2))

    # 入库到快照刷新与洞察读取串行化（取净值阶段不持锁）。
    with _WRITE_SNAPSHOT_LOCK:
        # 4) 批量查重并入库
        conn = get_connection()
        created: list[HoldingItem] = []
        skipped: list[dict] = []
        try:
            # 首次查重前取得写锁，确保并发请求能看到前一批已提交的持仓。
            conn.execute("BEGIN IMMEDIATE")
            for d in dates:
                notes = data.notes or f"自动定投 {d}"
                # 幂等键在生成时落库、之后不可变：用户编辑备注/金额后
                # 重放原请求仍能命中，不会重复生成。无键的旧记录/手动
                # 持仓回退到自然键（代码+日期+金额+备注）查重。
                drip_key = f"{upper}|{d}|{data.amount:.10g}|{notes}"
                existing = conn.execute(
                    """SELECT 1 FROM holdings
                       WHERE drip_key = ?
                          OR (drip_key IS NULL AND upper(fund_code) = upper(?)
                              AND buy_date = ? AND buy_amount = ? AND notes = ?)
                       LIMIT 1""",
                    [drip_key, data.fund_code, d, data.amount, notes],
                ).fetchone()
                # 已卖出持仓同样参与查重，重复原因优先于本次净值异常。
                if existing is not None:
                    skip_reasons[d] = "该定投日已存在相同持仓（重复提交已跳过，未重复生成）"
                if d in skip_reasons:
                    skipped.append({"date": d, "reason": skip_reasons[d]})
                    continue
                nav, shares = orders[d]
                cur = conn.execute(
                    """INSERT INTO holdings (fund_code, fund_name, fund_type, buy_date, buy_amount, buy_nav, shares, fee, notes, drip_key)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    [data.fund_code, fund_name, data.fund_type, d,
                     data.amount, nav, shares, data.fee, notes, drip_key],
                )
                row = conn.execute("SELECT * FROM holdings WHERE id = ?", [cur.lastrowid]).fetchone()
                _record_audit(conn, "drip_create", None, _row_to_dict(row))
                created.append(_holding_no_nav(_row_to_dict(row)))
            conn.commit()
        except Exception as exc:
            logger.exception("auto_drip batch insert failed")
            conn.rollback()
            raise
        finally:
            conn.close()

        if created:
            _record_snapshot_after_write()
        return {"created": len(created), "items": created, "skipped": skipped}


# ---------------------------------------------------------------------------
# Portfolio Insights（组合洞察）
# ---------------------------------------------------------------------------

_INSIGHT_INDEXES = (
    ("sh000300", "沪深300"),
    ("sh000905", "中证500"),
    ("sz399006", "创业板指"),
    ("H11001", "中证全债"),
)


def _insight_date(value: object) -> datetime | None:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d")
    except ValueError:
        return None


def _finite_number(value: object) -> float | None:
    if isinstance(value, bool):
        return None

    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _build_history_insight(points: list[dict]) -> dict:
    """将现有日快照转换成趋势和异常波动提示。

    快照无法识别期间申购/赎回，因此字段名称明确使用 day_change，避免把
    资产变化误称为精确的账户收益。
    """
    rows: list[dict] = []
    changes: list[float] = []
    for index, point in enumerate(points):
        value = _finite_number(point.get("total_value"))
        if value is None:
            # 原始快照仍参与区间校验，不能用相邻快照替换无效的区间端点。
            continue
        change = None
        change_pct = None
        previous = _finite_number(points[index - 1].get("total_value")) if index else None
        if previous is not None:
            change = _finite_number(round(value - previous, 2))
            if previous > 0 and change is not None:
                change_pct = _finite_number(round(change / previous * 100, 2))
                if change_pct is not None:
                    changes.append(change_pct)
        rows.append({
            "date": str(point.get("date", "")),
            "total_value": round(value, 2),
            "profit": (lambda v: round(v, 2) if v is not None else None)(_finite_number(point.get("profit"))),
            "day_change": change,
            "day_change_pct": change_pct,
            "is_anomaly": False,
        })

    anomaly_date = None
    anomaly_reason = None
    # 用当前点之前的变化估计范围，避免异常值把自己的阈值抬高。
    if len(changes) >= 5:
        valid_rows = (row for row in rows if row["day_change_pct"] is not None)
        for row_index, row in enumerate(valid_rows):
            value = row.get("day_change_pct")
            prior = changes[:row_index]
            if value is None or len(prior) < 4:
                continue
            mean = statistics.mean(prior)
            stdev = statistics.pstdev(prior)
            threshold = max(2.0, abs(mean) + 2 * stdev)
            if abs(value) >= threshold:
                row["is_anomaly"] = True
                anomaly_date = row["date"]
                anomaly_reason = f"该日资产快照变化 {value:+.2f}%，明显偏离近期波动范围。"
                break

    if len(rows) < 2:
        trend = "暂无"
    elif rows[-1]["total_value"] > rows[0]["total_value"]:
        trend = "上升"
    elif rows[-1]["total_value"] < rows[0]["total_value"]:
        trend = "下降"
    else:
        trend = "基本持平"

    return {
        "points": rows,
        "trend": trend,
        "anomaly_detected": anomaly_date is not None,
        "anomaly_date": anomaly_date,
        "anomaly_reason": anomaly_reason,
        "data_sufficiency": "ready" if len(rows) >= 2 else "insufficient",
        "note": "历史趋势及相邻快照的资产变化（day_change）未扣除申购、赎回现金流。",
    }


def _load_cash_flow_records() -> list[dict]:
    """卖出后仍需保留该批次的买入成本和实际到账金额。"""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT buy_date, buy_amount, fee, is_sold, sell_date, sell_amount, created_at "
            "FROM holdings"
        ).fetchall()
        return [_row_to_dict(row) for row in rows]
    finally:
        conn.close()


def _load_history_and_cash_flows(
    period: str,
) -> tuple[list[dict], list[dict] | None, list[dict]]:
    """同一连接同一读事务内取快照、交易记录与审计日志，避免并发写造成混读。

    快照与现金流必须来自同一时点状态：分开读时，并发卖出+买入可能让
    旧快照配上新交易记录，成本对账仍通过但收益被算错。审计日志同理：
    它是对账检删改的证据，必须与被核对的记录来自同一时点。
    """
    with _WRITE_SNAPSHOT_LOCK:
        return _load_history_and_cash_flows_locked(period)


def _load_history_and_cash_flows_locked(
    period: str,
) -> tuple[list[dict], list[dict] | None, list[dict]]:
    days = {"1W": 7, "1M": 30, "3M": 90, "1Y": 365}.get(period.upper())
    cutoff = (datetime.now() - timedelta(days=days)).date().isoformat() if days else None
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        # audit_max_id 列由 init_db 迁移保证；极旧库未迁移时
        # 退回不读该列（对账走自然日规则），不让整条洞察挂掉。
        snapshot_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(portfolio_snapshots)")
        }
        audit_col = ", audit_max_id" if "audit_max_id" in snapshot_columns else ""
        if cutoff:
            rows = conn.execute(
                "SELECT date, total_value, total_cost, profit, profit_rate"
                f"{audit_col} "
                "FROM portfolio_snapshots WHERE date >= ? ORDER BY date ASC",
                [cutoff],
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT date, total_value, total_cost, profit, profit_rate"
                f"{audit_col} "
                "FROM portfolio_snapshots ORDER BY date ASC"
            ).fetchall()
        points = [
            {
                "date": row["date"],
                "total_value": row["total_value"],
                "total_cost": row["total_cost"],
                "profit": row["profit"],
                "profit_rate": row["profit_rate"],
                "audit_max_id": row["audit_max_id"] if audit_col else None,
            }
            for row in rows
        ]
        audit_events: list[dict] = []
        try:
            records = [
                _row_to_dict(row)
                for row in conn.execute(
                    "SELECT buy_date, buy_amount, fee, is_sold, sell_date, sell_amount, created_at "
                    "FROM holdings"
                ).fetchall()
            ]
            # 审计日志读不出来 = 无法核实删改，现金流一并判不可用，
            # 不能退回"只看现存记录"的旧口径假装核对过。
            # 只读首快照日及之后的审计事件：更早的变更必然已
            # 被首快照反映，与区间对账无关。旧实现每次查询在
            # 写锁内全量读取并解析全部历史审计（含完整持仓快
            # 照 JSON），短周期查询也随历史总量变慢。无快照
            # 时区间收益本就不可用，不必读审计。
            if points:
                for row in conn.execute(
                    "SELECT id, holding_id, action, before_json, after_json, "
                    "recorded_at FROM holding_audit_log "
                    "WHERE recorded_at >= ? ORDER BY id ASC",
                    [points[0]["date"]],
                ):
                    audit_events.append({
                        "id": row["id"],
                        "holding_id": row["holding_id"],
                        "action": row["action"],
                        "before": json.loads(row["before_json"]) if row["before_json"] else None,
                        "after": json.loads(row["after_json"]) if row["after_json"] else None,
                        "recorded_at": row["recorded_at"],
                    })
        except Exception:
            # 快照已成功读出：保留历史趋势，只把现金流标记为不可用，
            # 不能误报成快照不足、也不能丢弃可用历史。
            logger.exception("portfolio insight cash flow lookup failed")
            records = None
            audit_events = []
        conn.execute("COMMIT")
        return points, records, audit_events
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _audit_conflict(
    audit_events: list[dict],
    start: datetime,
    end: datetime,
    start_audit_id: int | None = None,
    end_audit_id: int | None = None,
) -> str | None:
    """审计日志是否证明区间 [start, end] 的快照与现存记录口径不一致。

    快照是写操作当时状态的估值，现金流却按现存记录的交易日期重算。
    以下变更会让两者对不上，且成本对账可能因金额相抵而漏检，故直接
    依据审计留痕拦截（返回原因）而不是猜：

    - 删除：发生在首快照之后、且被删批次与区间相关（买入不晚于
      末快照、且不是首快照前已全部卖出的批次）。现存记录里它已
      消失，现金流会把它当成从未发生，但区间内快照曾经包含它。
    - 修改关键字段（代码/日期/金额/份额/费用/卖出信息）：同上，
      快照按旧值估值、现金流按新值计算。
    - 卖出日与录入时刻跨越区间边界：卖出日在区间内却在末快照
      之后才录入（补录/倒签），或卖出日晚于末快照却在末快照前
      已录入（提前录入未来卖出），或卖出日不晚于首快照却在首
      快照之后录入。末快照之后正常卖出并录入（卖出日与录入都
      在末快照后）不拦截——末快照的未卖状态本来就正确。
    - 区间内补录期初前买入、或末快照后补录区间内买入。
    正常情形不拦截：区间内录入且卖出日在区间内的卖出、只改
    名称/类型/备注的修改、首快照之前已完成的变更（快照已反映
    新状态）。

    「发生在快照之前/之后」优先按快照记录的 audit_max_id 与事件
    id 精确判断（同日快照后改仓、快照刷新失败也能检出）；旧快
    照无 audit_max_id 或事件无 id 时退回自然日规则——该情形下同
    日变更无法区分先后，按已反映处理，这是已知边界。审计日志
    部署前发生的删改不在覆盖内——那部分仍靠成本对账兜底，披露
    文案必须保留这一边界，不得宣称"全部可检"。

    结构损坏的审计记录（必要 before/after 缺失、关键日期无效）
    判记录无效：无法判断相关性时不能当成无关放行。
    """

    def state_valid(state: object) -> bool:
        if not isinstance(state, dict):
            return False
        if _insight_date(state.get("buy_date")) is None:
            return False
        if state.get("is_sold"):
            return _insight_date(state.get("sell_date")) is not None
        return True

    def state_relevant(state: dict) -> bool:
        buy = _insight_date(state.get("buy_date"))
        if buy is None or buy > end:
            return False
        if state.get("is_sold"):
            sell = _insight_date(state.get("sell_date"))
            if sell is not None and sell <= start:
                return False  # 首快照前已全部卖出，不跨越区间
        return True

    invalid = "组合交易审计日志记录无效，无法核实删改。"
    for event in audit_events:
        if not isinstance(event, dict):
            return invalid
        recorded = _insight_date(str(event.get("recorded_at") or "")[:10])
        if recorded is None:
            return "组合交易审计日志时间无效，无法核实删改。"
        event_id = event.get("id")
        event_id = event_id if isinstance(event_id, int) else None
        after_start = (
            event_id > start_audit_id
            if event_id is not None and isinstance(start_audit_id, int)
            else recorded > start
        )
        if not after_start:
            continue  # 首快照已反映该变更后的状态
        after_end = (
            event_id > end_audit_id
            if event_id is not None and isinstance(end_audit_id, int)
            else recorded > end
        )
        action = event.get("action")
        before, after = event.get("before"), event.get("after")
        if action == "delete":
            if not state_valid(before):
                return invalid
            if state_relevant(before):
                return (
                    "组合审计日志显示区间内有交易被删除"
                    f"（持仓 #{event.get('holding_id')}，{recorded.date()} 删除），"
                    "快照曾包含该交易而现存记录已无此笔，区间收益不可靠。"
                )
        elif action == "update":
            if not state_valid(before) or not state_valid(after):
                return invalid
            if not (state_relevant(before) or state_relevant(after)):
                continue
            changed = [
                field for field in _AUDIT_KEY_FIELDS
                if before.get(field) != after.get(field)
            ]
            if changed:
                return (
                    "组合审计日志显示区间内有交易关键字段被修改"
                    f"（持仓 #{event.get('holding_id')}，{recorded.date()} 修改"
                    f" {'/'.join(changed)}），快照按旧值估值而现金流按新值计算，"
                    "区间收益不可靠。"
                )
        elif action == "sell":
            if not state_valid(before) or not state_valid(after):
                return invalid
            # 相关性看卖出前状态：倒签卖出的 after 已是"首快照前
            # 卖出"，只看 after 会把恰恰要拦截的倒签过滤掉。末
            # 快照后正常卖出的 before 相关，但下方边界判断放行。
            if not (state_relevant(before) or state_relevant(after)):
                continue
            sell = _insight_date(after.get("sell_date"))
            if sell is None:
                return invalid
            if sell <= start or (sell > end) != after_end:
                return (
                    "组合审计日志显示有卖出录入时刻与卖出日跨越区间边界"
                    f"（持仓 #{event.get('holding_id')}，卖出日 {sell.date()}、"
                    f"{recorded.date()} 录入），快照与现金流口径不一致，"
                    "区间收益不可靠。"
                )
        elif action in ("create", "drip_create"):
            if not state_valid(after):
                return invalid
            buy = _insight_date(after.get("buy_date"))
            if buy is None:
                return invalid
            completed_before_start = bool(
                after.get("is_sold")
                and (sell_day := _insight_date(after.get("sell_date"))) is not None
                and sell_day <= start
            )
            if after_end and buy <= end and not completed_before_start:
                return (
                    "组合审计日志显示末快照之后补录了区间内买入"
                    f"（持仓 #{event.get('holding_id')}，{recorded.date()} 录入），"
                    "末快照未包含该现金流，区间收益不可靠。"
                )
            if not after_end and buy <= start and not completed_before_start:
                return (
                    "组合审计日志显示区间内补录了期初前买入"
                    f"（持仓 #{event.get('holding_id')}，{recorded.date()} 录入），"
                    "首快照未包含该持仓，区间收益不可靠。"
                )
        else:
            return invalid
    return None


def _calculate_portfolio_return(
    points: list[dict],
    records: list[dict] | None,
    audit_events: list[dict] | None = None,
) -> dict:
    """以写操作后的首末快照为界，按自然日计算 Modified Dietz 收益率。

    audit_events 为 None 表示调用方没有审计信息（旧调用/单元构造），
    退回仅靠成本对账的旧口径；传入列表（含空列表）表示已核对审计
    日志，删改按 _audit_conflict 的规则拦截。
    """
    from decimal import Decimal

    def amount(value: object) -> Decimal | None:
        number = _finite_number(value)
        return Decimal(str(number)) if number is not None else None

    start = _insight_date(points[0].get("date")) if points else None
    end = _insight_date(points[-1].get("date")) if points else None
    result = {
        "portfolio_start_date": start.date().isoformat() if start else None,
        "portfolio_end_date": end.date().isoformat() if end else None,
        "portfolio_return_pct": None,
        "return_method": None,
        "net_cash_flow": None,
        "cash_flow_count": None,
        "reason": None,
    }

    def unavailable(reason: str) -> dict:
        return {**result, "reason": reason}

    if records is None:
        return unavailable("无法读取组合交易记录，无法核实申赎现金流。")
    if len(points) < 2:
        return unavailable("组合区间内不足两条估值快照。")
    if start is None or end is None or start >= end:
        return unavailable("组合首末快照日期无效或未跨日。")
    if audit_events is not None:
        conflict = _audit_conflict(
            audit_events, start, end,
            start_audit_id=points[0].get("audit_max_id"),
            end_audit_id=points[-1].get("audit_max_id"),
        )
        if conflict is not None:
            return unavailable(conflict)

    net = weighted_days = cost_delta = gross_buys = gross_proceeds = Decimal(0)
    count = 0
    cost_events: list[tuple[datetime, Decimal]] = []
    for record in records:
        # 所有批次均须校验，不能把无法定位的现金流当成零。
        buy = _insight_date(record.get("buy_date"))
        principal = amount(record.get("buy_amount"))
        fee = amount(record.get("fee"))
        if buy is None:
            return unavailable("组合持仓的买入日期缺失或无效。")
        if principal is None or fee is None or principal < 0 or fee < 0:
            return unavailable("组合持仓的买入金额或手续费无效。")
        cost = principal + fee
        is_sold = record.get("is_sold")
        if is_sold not in (0, 1, True, False):
            return unavailable("组合持仓的卖出状态无效。")
        if not is_sold and (record.get("sell_date") is not None or record.get("sell_amount") is not None):
            return unavailable("组合未卖持仓带有卖出信息，记录不一致。")
        # 回填拦截：录入日晚于末快照日、但交易日在区间内，说明末快照
        # 未包含这笔交易；录入日在区间内而买入日在首日之前，说明首快照
        # 未包含它。两种情况快照与现金流都不在同一口径，判不可用。
        # created_at 缺失（旧记录/测试构造）时不做此校验，靠成本对账兜底。
        created_raw = record.get("created_at")
        if created_raw is not None:
            created = _insight_date(str(created_raw)[:10])
            if created is None:
                return unavailable("组合持仓的录入时间无效。")
            sell_day = _insight_date(record.get("sell_date")) if is_sold else None
            if created > end and (start < buy <= end or (sell_day and start < sell_day <= end)):
                return unavailable("组合有末快照日之后补录的区间内交易，快照未包含该现金流。")
            # 期初前已全部卖出的补录批次不跨越期初、无区间内现金流，不拦截。
            completed_before_start = bool(is_sold and sell_day is not None and sell_day <= start)
            if start < created <= end and buy <= start and not completed_before_start:
                return unavailable("组合有区间内补录的期初前买入，首快照未包含该持仓。")
        # 首日交易已反映在期初估值中。末日交易计入净额，权重为零。
        if start < buy <= end:
            cost_events.append((buy, cost))
            net += cost
            weighted_days += cost * (end - buy).days
            cost_delta += cost
            gross_buys += cost
            count += 1

        if is_sold:
            sell = _insight_date(record.get("sell_date"))
            proceeds = amount(record.get("sell_amount"))
            if sell is None or sell < buy:
                return unavailable("组合已卖出持仓的卖出日期缺失或无效。")
            if proceeds is None or proceeds < 0:
                return unavailable("组合已卖出持仓的实际到账金额缺失或无效。")
            if start < sell <= end:
                cost_events.append((sell, -cost))
                gross_proceeds += proceeds
                net -= proceeds
                weighted_days -= proceeds * (end - sell).days
                cost_delta -= cost
                count += 1

    net_value = _finite_number(net)
    if net_value is None:
        return unavailable("组合净现金流超出可表示范围。")
    v0, v1 = amount(points[0].get("total_value")), amount(points[-1].get("total_value"))
    if v0 is None or v1 is None or v0 < 0 or v1 < 0:
        return unavailable("组合首末快照的资产估值缺失或无效。")
    c0, c1 = amount(points[0].get("total_cost")), amount(points[-1].get("total_cost"))
    if c0 is None or c1 is None or c0 < 0 or c1 < 0:
        return unavailable("组合首末快照的持仓成本缺失或无效。")
    # 核对成本增量：首末对账之外，相邻快照逐段也要对得上。只看首末时，
    # 区间内买入又卖出后删除记录会成本相抵、假装无申赎；中间快照的
    # 成本变化能证明有交易缺失。任一段对不上，现金流统计一并不可信，
    # 保持 None，避免被误读为"确认无申赎"；全部对账通过后才发布。
    tolerance = Decimal("0.05") + Decimal("0.000000001")
    if abs(c1 - c0 - cost_delta) > tolerance:
        return unavailable("组合持仓成本与快照对账失败，可能存在删除、回填或修改交易的情况。")
    for prev_point, curr_point in zip(points, points[1:]):
        prev_day = _insight_date(prev_point.get("date"))
        curr_day = _insight_date(curr_point.get("date"))
        prev_cost = amount(prev_point.get("total_cost"))
        curr_cost = amount(curr_point.get("total_cost"))
        if prev_day is None or curr_day is None or prev_day >= curr_day:
            return unavailable("组合中间快照日期无效或未按日递增，无法逐段核对成本。")
        if prev_cost is None or curr_cost is None or prev_cost < 0 or curr_cost < 0:
            return unavailable("组合中间快照的持仓成本缺失或无效，无法逐段核对。")
        segment_delta = sum(
            (delta for day, delta in cost_events if prev_day < day <= curr_day),
            Decimal(0),
        )
        if abs(curr_cost - prev_cost - segment_delta) > tolerance:
            return unavailable("组合持仓成本与中间快照对账失败，可能存在删除、回填或修改交易的情况。")
    result.update(net_cash_flow=round(net_value, 2), cash_flow_count=count)

    days = (end - start).days
    # 分子和分母同乘区间天数，避免逐笔舍入权重。
    capital_days = v0 * days + weighted_days
    if capital_days <= 0:
        return unavailable("组合区间加权本金不大于零，无法计算收益率。")
    # 提前清仓后末快照仍在很久之后时，加权本金趋近于零，Dietz 收益率
    # 会被放大到失真（如 D1 清仓、D10 零资产快照）。平均占用本金不足
    # 期初市值+区间买入的 5% 时判不可用，不输出放大后的数字。
    gross_capital = v0 + gross_buys
    # 期末大额申购（权重近零）也会拉低该比例，但分母由期初本金主导、
    # Dietz 结果并不失真，不能误判为清仓。只有赎回抽走本金、或期初
    # 本金相对总投入可忽略（资金几乎全程不在场）时才拦截。
    if (
        gross_capital > 0
        and capital_days < gross_capital * days * Decimal("0.05")
        and (gross_proceeds > 0 or v0 * days * 2 < capital_days)
    ):
        return unavailable("组合区间加权本金过小（资金在区间内停留过短），区间收益率不可靠。")
    pct = _finite_number((v1 - v0 - net) * days * 100 / capital_days)
    if pct is None:
        return unavailable("组合区间收益率超出可表示范围。")
    return {**result, "portfolio_return_pct": round(pct, 2), "portfolio_return_raw": pct, "return_method": "modified_dietz"}


def _fetch_index_return(code: str, start_date: str, end_date: str) -> dict | None:
    """两端仅可向前查找不超过十个自然日的有效收盘价。"""
    start, end = _insight_date(start_date), _insight_date(end_date)
    if start is None or end is None or start >= end:
        return None
    try:
        from models.market import NavPeriod
        from services import market_service

        points = market_service.index_kline(code, NavPeriod.DAILY)
        closes = {}
        for point in points or ():
            day = _insight_date(point.date)
            price = _finite_number(point.close)
            # 同日重复保留最后一条有效收盘价；无效记录不覆盖有效值。
            if day is not None and day <= end and price is not None and price > 0:
                closes[day] = price
        days = sorted(closes)
        first = next((day for day in reversed(days) if day <= start), None)
        if first is None or not days:
            return None
        last = days[-1]
        if last < first:
            return None
        # 区间内没有任何指数观测时，首末会映射到区间前的同一/相邻交易日，
        # 算出的收益不属于本区间（行情源停更与周末休市无法区分时宁可
        # 不可用）。仅短区间（如周六~周日）映射到同一交易日、收益为 0
        # 是合法结果；长假期同理会判不可用，不冒充 0%。
        if last < start and not (first == last and (end - start).days <= 3):
            return None
        if first == last and (end - start).days > 3:
            return None
        if (start - first).days > 10 or (end - last).days > 10:
            return None
        pct = _finite_number((closes[last] / closes[first] - 1) * 100)
        if pct is None:
            return None
        return {
            "return_pct": round(pct, 2),
            "raw_return_pct": pct,
            "start_date": first.date().isoformat(),
            "end_date": last.date().isoformat(),
        }
    except Exception as exc:
        logger.warning("portfolio insight index return failed for %s: %s", code, exc)
        return None


def _build_overlap_pairs(
    value_by_code: dict[str, float],
) -> tuple[str, list[dict], dict[str, Any]]:
    """基于真实季报十大持仓计算基金之间的底层重叠。

    返回 (status, pairs, coverage)。coverage 如实披露比较范围：
    considered_codes（实际纳入，至多 8 只）、truncated_codes（超出上限
    未纳入）、unavailable_codes（季报持仓取不到）、compared_pair_count、
    skipped_pairs（每对被跳过的原因：holdings_unavailable /
    missing_period / period_mismatch）。只要有任何跳过/截断/不可用，
    status 至多为 "partial"，绝不把部分覆盖标成完整 "available"；
    无任何可比较对时，报告期不一致标 "period_mismatch"，其余
    "unavailable"。

    两只基金必须处于**同一报告期**才能比较：跨期求交集会把正常调仓
    误算成「重叠」。_fetch_real_holdings 返回 None 表示数据源不可用；
    绝不调用 get_by_code() 的默认持仓冒充真实风险结论。
    """
    ranked = [code for code, _ in sorted(
        value_by_code.items(), key=lambda item: item[1], reverse=True
    )]
    codes = ranked[:8]
    coverage: dict[str, Any] = {
        "total_codes": len(ranked),
        "considered_codes": codes,
        "truncated_codes": ranked[8:],
        "unavailable_codes": [],
        "compared_pair_count": 0,
        "significant_pair_count": 0,
        "skipped_pairs": [],
    }
    if len(codes) < 2:
        return "unavailable", [], coverage

    from services import fund_service

    with ThreadPoolExecutor(max_workers=min(4, len(codes))) as executor:
        futures = {code: executor.submit(fund_service._fetch_real_holdings, code) for code in codes}
        holdings_map = {code: future.result() for code, future in futures.items()}

    coverage["unavailable_codes"] = [code for code in codes if not holdings_map.get(code)]
    as_of_map = {
        code: fund_service._report_as_of(
            f"holdings:{code}", holdings_map[code], fund_service._HOLDINGS_AS_OF, code
        )
        for code in codes if holdings_map.get(code)
    }

    pairs: list[dict] = []
    for index, code_a in enumerate(codes):
        for code_b in codes[index + 1:]:
            def skip(reason: str) -> None:
                coverage["skipped_pairs"].append(
                    {"fund_a": code_a, "fund_b": code_b, "reason": reason}
                )

            if not holdings_map.get(code_a) or not holdings_map.get(code_b):
                skip("holdings_unavailable")
                continue
            as_of_a, as_of_b = as_of_map.get(code_a), as_of_map.get(code_b)
            if not as_of_a or not as_of_b:
                skip("missing_period")
                continue
            if as_of_a != as_of_b:
                skip("period_mismatch")
                logger.warning(
                    "overlap skipped %s(%s) vs %s(%s): holdings report periods differ",
                    code_a, as_of_a, code_b, as_of_b,
                )
                continue
            rows_a = {str(row.code): (str(row.name), float(row.weight)) for row in holdings_map[code_a] if row.code}
            rows_b = {str(row.code): (str(row.name), float(row.weight)) for row in holdings_map[code_b] if row.code}
            if not rows_a or not rows_b:
                # 季报持仓无股票代码则无法求交集，不能计为已比较。
                skip("missing_holdings_code")
                continue
            coverage["compared_pair_count"] += 1
            shared = sorted(set(rows_a) & set(rows_b))
            if not shared:
                continue
            overlap = sum(min(rows_a[code][1], rows_b[code][1]) for code in shared)
            if overlap >= 10:
                pairs.append({
                    "fund_a": code_a,
                    "fund_b": code_b,
                    "shared_holdings": [rows_a[code][0] for code in shared],
                    "overlap_pct": round(overlap, 2),
                    "data_as_of": as_of_a,
                })
    pairs.sort(key=lambda item: item["overlap_pct"], reverse=True)
    coverage["significant_pair_count"] = len(pairs)
    incomplete = bool(
        coverage["skipped_pairs"]
        or coverage["truncated_codes"]
        or coverage["unavailable_codes"]
    )
    if coverage["compared_pair_count"] == 0:
        reasons = {item["reason"] for item in coverage["skipped_pairs"]}
        # 只有确证报告期不同才标 period_mismatch；报告期缺失只是无法确认。
        if reasons == {"period_mismatch"}:
            return "period_mismatch", [], coverage
        return "unavailable", [], coverage
    return ("partial" if incomplete else "available"), pairs[:5], coverage


def insights(period: str = "1M") -> dict:
    """生成组合洞察：收益解释、集中度、市场对比与历史变化。"""
    period = period.upper()
    if period not in {"1W", "1M", "3M", "1Y", "ALL"}:
        period = "1M"

    summary = portfolio_summary()
    attribution_result = attribution()
    contributions = attribution_result.get("contributions", [])
    attribution_summary = attribution_result.get("summary") or {}
    attribution_status = attribution_summary.get("status", "complete" if contributions else "empty")
    stale_count = attribution_summary.get("unavailable_count", 0)
    # 纯已卖组合（有历史交易、当前无持有仓位）不是空组合：
    # 文案与状态须区分，否则会误报"还没有组合数据，去录入"。
    sold_only = bool(attribution_summary.get("sold_only"))
    data_status = "ready" if attribution_status == "complete" else attribution_status
    if sold_only and data_status in {"empty", "ready"}:
        data_status = "sold_only"
    # 当前风险（配置/集中度/重叠）只看仍持有的市值：区间内已卖基金的
    # 贡献行 current_value=0，不得混入当前持仓集合。
    active_values = {
        c["fund_code"]: float(c.get("current_value", 0) or 0)
        for c in contributions if float(c.get("current_value", 0) or 0) > 0
    }
    total_value = sum(active_values.values())

    top_gainers = [c for c in contributions if c.get("contribution", 0) > 0][:3]
    top_draggers = [c for c in reversed(contributions) if c.get("contribution", 0) < 0][:3]
    raw_return = attribution_result.get("today_return", 0.0)
    raw_return_pct = attribution_result.get("today_return_pct", 0.0)
    today_return = float(raw_return) if raw_return is not None else None
    today_return_pct = float(raw_return_pct) if raw_return_pct is not None else None
    if sold_only and attribution_status == "empty":
        sentence = "当前无持有仓位，历史交易均已卖出；下方为历史区间收益与市场对比。"
    elif sold_only and today_return:
        source = top_gainers[0]["fund_name"] if today_return > 0 and top_gainers else (
            top_draggers[0]["fund_name"] if top_draggers else None)
        sentence = f"当前无持有仓位；本区间已实现收益 ¥{today_return:+,.2f}" + (
            f"，主要来自 {source}。" if source else "。")
    elif sold_only:
        sentence = "当前无持有仓位，本区间无已实现收益。"
    elif attribution_status == "empty":
        sentence = "暂无持仓，录入真实交易后即可生成组合洞察。"
    elif attribution_status == "unavailable":
        today_return = today_return_pct = None
        sentence = "全部持仓净值不可用，未计算今日收益。"
    elif today_return is None:
        sentence = "今日组合收益不可用。"
    elif today_return > 0:
        sentence = f"今天组合上涨 ¥{today_return:,.2f}，主要由 {top_gainers[0]['fund_name']} 贡献。" if top_gainers else "今天组合小幅上涨。"
    elif today_return < 0:
        sentence = f"今天组合下跌 ¥{abs(today_return):,.2f}，主要拖累来自 {top_draggers[0]['fund_name']}。" if top_draggers else "今天组合小幅下跌。"
    else:
        sentence = "今天组合基本持平，暂无明显的收益来源。"
    if attribution_status == "partial":
        sentence += "部分持仓净值不可用，未计入今日收益。"

    allocation_map: dict[str, dict[str, float]] = {}
    for c in contributions:
        if float(c.get("current_value", 0) or 0) <= 0:
            continue
        category = c.get("fund_type") or "其他"
        bucket = allocation_map.setdefault(category, {"value": 0.0, "holding_count": 0})
        bucket["value"] += float(c.get("current_value", 0) or 0)
        bucket["holding_count"] += 1
    allocation = [
        {
            "category": category,
            "value": round(bucket["value"], 2),
            "weight_pct": round(bucket["value"] / total_value * 100, 2) if total_value else 0.0,
            "holding_count": int(bucket["holding_count"]),
        }
        for category, bucket in allocation_map.items()
    ]
    allocation.sort(key=lambda item: item["weight_pct"], reverse=True)

    sorted_values = sorted(active_values.items(), key=lambda item: item[1], reverse=True)
    max_code, max_value = sorted_values[0] if sorted_values else (None, 0.0)
    max_name = next((c.get("fund_name") for c in contributions if c.get("fund_code") == max_code), None)
    weights = [value / total_value for value in active_values.values()] if total_value else []
    hhi = round(sum(weight * weight for weight in weights) * 10000, 2) if weights else 0.0
    max_weight = max_value / total_value * 100 if total_value else 0.0
    if attribution_status == "unavailable":
        concentration_level = "不可用"
    elif sold_only:
        concentration_level = "无持仓"
    elif not weights:
        concentration_level = "暂无"
    elif hhi >= 2500 or max_weight >= 50:
        concentration_level = "高"
    elif hhi >= 1500 or max_weight >= 30:
        concentration_level = "中"
    else:
        concentration_level = "低"
    overlap_status, overlap_pairs, overlap_coverage = _build_overlap_pairs(active_values)
    risk_notes = []
    if sold_only:
        risk_notes.append("当前无持有仓位，不计算资产配置、集中度与底层重叠。")
    elif attribution_status == "unavailable":
        risk_notes.append("持仓净值不可用，无法判断资产配置和集中度。")
    elif attribution_status == "partial":
        risk_notes.append("资产配置和集中度仅覆盖净值可用的持仓。")
        if max_weight >= 40:
            risk_notes.append(f"在净值可用的持仓中，最大持仓占比 {max_weight:.1f}%。")
    elif max_weight >= 40:
        risk_notes.append(f"最大持仓占比 {max_weight:.1f}%，组合对单只基金依赖较高。")
    if sold_only:
        pass  # 已在上方说明不计算重叠，不再追加"季报不足"类误导文案
    elif overlap_status == "period_mismatch":
        risk_notes.append("持仓基金的最新报告期不一致，无法跨期比较底层重叠（未输出任何推测值）。")
    elif overlap_status == "partial":
        risk_notes.append(
            "底层重叠仅覆盖部分基金对（其余因报告期不一致、季报不可用或超出比较上限被跳过，"
            "详见 overlap_coverage），未覆盖部分不作判断。"
        )
    elif overlap_status != "available":
        risk_notes.append("暂未取得至少两只基金的真实季报十大持仓，无法可靠判断底层重叠。")

    audit_events: list[dict] | None = None
    try:
        loaded = _load_history_and_cash_flows(period)
        history_points, records = loaded[0], loaded[1]
        # 旧测试替身只返回二元组：无审计信息时传 None 走旧口径，
        # 不把"没查审计"冒充成"审计无冲突"（空列表）。
        audit_events = loaded[2] if len(loaded) > 2 else None
    except Exception:
        logger.exception("portfolio insight history/cash flow lookup failed")
        history_points, records = [], None
    history = _build_history_insight(history_points)
    portfolio = _calculate_portfolio_return(history_points, records, audit_events)
    start = portfolio["portfolio_start_date"]
    end = portfolio["portfolio_end_date"]
    portfolio_return = portfolio["portfolio_return_pct"]

    market_results: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(_INSIGHT_INDEXES)) as executor:
        futures = {
            code: executor.submit(_fetch_index_return, code, start, end)
            for code, _ in _INSIGHT_INDEXES
            if start and end and start < end
        }
        for code, name in _INSIGHT_INDEXES:
            index = futures[code].result() if code in futures else None
            index_return = index["return_pct"] if index else None
            available = portfolio_return is not None and index_return is not None
            reason = portfolio["reason"]
            if not reason and index_return is None:
                reason = "指数缺少可与组合起止估值日对齐的有效收盘价。"
            # 相对收益用未舍入值相减后再舍入，避免两次舍入偏差；
            # raw 字段仅内部使用，不进对外 dict。
            relative = None
            if available:
                relative = round(
                    portfolio.get("portfolio_return_raw", portfolio_return)
                    - index.get("raw_return_pct", index_return),
                    2,
                )
            market_results.append({
                **{k: v for k, v in portfolio.items() if k != "portfolio_return_raw"},
                "code": code,
                "name": name,
                "index_start_date": index["start_date"] if index else None,
                "index_end_date": index["end_date"] if index else None,
                "index_return_pct": index_return,
                "relative_return_pct": relative,
                "available": available,
                "reason": reason,
            })

    review_context = [
        {"key": "today_return", "label": "今日组合收益", "value": f"{today_return:+.2f}" if today_return is not None else "不可用", "source": "portfolio.attribution"},
        {"key": "today_return_pct", "label": "今日组合收益率", "value": f"{today_return_pct:+.2f}%" if today_return_pct is not None else "不可用", "source": "portfolio.attribution"},
        {"key": "concentration_level", "label": "集中度等级", "value": concentration_level, "source": "portfolio.holdings"},
        {"key": "history_trend", "label": "快照趋势", "value": history["trend"], "source": "portfolio.snapshots"},
    ]

    if data_status == "ready" and (
        stale_count
        or history["data_sufficiency"] != "ready"
        or not any(item["available"] for item in market_results)
    ):
        data_status = "partial"

    return {
        "period": period,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "data_status": data_status,
        "headline": {
            "today_return": round(today_return, 2) if today_return is not None else None,
            "today_return_pct": round(today_return_pct, 2) if today_return_pct is not None else None,
            "sentence": sentence,
            "data_status": data_status,
        },
        "return_explanation": {
            "contributions": contributions,
            "top_gainers": top_gainers,
            "top_draggers": top_draggers,
            "positive_total": round(sum(c.get("contribution", 0) for c in contributions if c.get("contribution", 0) > 0), 2),
            "negative_total": round(sum(c.get("contribution", 0) for c in contributions if c.get("contribution", 0) < 0), 2),
            "stale_count": stale_count,
        },
        "risk": {
            "allocation": allocation,
            "max_holding": {"fund_code": max_code, "fund_name": max_name, "value": round(max_value, 2), "weight_pct": round(max_weight, 2)},
            "concentration_ratio": round(max_weight, 2),
            "hhi": hhi,
            "concentration_level": concentration_level,
            "overlap_status": overlap_status,
            "overlap_pairs": overlap_pairs,
            "overlap_coverage": overlap_coverage,
            "notes": risk_notes,
        },
        "market_comparison": market_results,
        "history": history,
        "review_context": review_context,
        "notes": [
            "收益归因使用最近两次可用净值。场外基金通常为 T-1 净值。",
            "组合区间收益率采用 Modified Dietz（修正迪茨法），已剔除申购、赎回现金流。",
            "指数按组合实际起止估值日对齐，两端分别取当日或此前最近的有效收盘价，最多回退 10 个自然日。",
            "历史趋势中的 day_change 表示相邻快照的资产变化，未扣除申购、赎回现金流。",
            "区间收益以现存交易记录为准，并与交易变更审计日志核对：审计覆盖期内删除或修改历史交易会被检出并判区间收益不可用；审计上线前已发生的删改不在覆盖内，仍靠成本对账兜底。",
        ],
    }
