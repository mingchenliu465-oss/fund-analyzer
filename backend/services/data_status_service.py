"""只读进程内缓存与登记元数据，避免状态查询触发上游抓取或数据库访问。"""

import math
import os
import time
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from services import fund_service


def _epoch_iso(ts: float | None) -> str | None:
    """缓存使用 epoch 秒，统一转换为与抓取登记一致的 UTC 时间。"""
    if ts is None:
        return None

    try:
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            return None
        if not math.isfinite(ts):
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(
            timespec="seconds"
        )
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _cache_entry(entry: Any) -> tuple[Any, float] | None:
    """跳过结构损坏的条目，避免把无效过期时刻误判为有效缓存。"""
    if not isinstance(entry, tuple) or len(entry) != 2:
        return None

    value, expiry = entry
    if isinstance(expiry, bool) or not isinstance(expiry, (int, float)):
        return None

    try:
        if not math.isfinite(expiry):
            return None
    except (TypeError, ValueError, OverflowError):
        return None

    return value, expiry


def _list_entry(
    cache: dict, key: str
) -> tuple[list, float] | None:
    """保留空列表与无条目的区别，方便报告失败短缓存。"""
    entry = _cache_entry(cache.get(key))
    if entry is None or not isinstance(entry[0], list):
        return None
    return entry


def _max_text_attr(items: list, attr: str) -> str | None:
    """日期与快照时间已有统一字符串格式，忽略缺失或异常的条目。"""
    latest = None

    for item in items:
        try:
            value = getattr(item, attr, None)
            if isinstance(value, str) and value:
                if latest is None or value > latest:
                    latest = value
        except Exception:
            # 单只基金的异常字段不应影响其他基金的日期统计。
            continue

    return latest


def _parse_fetched_at(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    # 无时区登记按 UTC 处理，避免与带时区登记比较时抛错/误判。
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _latest_provenance(
    prefix: str, records: dict | None = None
) -> tuple[str | None, str | None, str | None]:
    """从同一条最新成功登记中取基金代码、来源和时间，避免跨记录拼接。

    按解析后的时刻比较，不按 ISO 字符串字典序（跨时区会选错）。
    """
    latest_code = None
    latest_source = None
    latest_at = None
    latest_moment = None

    if records is None:
        records = fund_service._PROVENANCE.copy()
    for key, record in records.items():
        if not isinstance(key, str) or not key.startswith(prefix):
            continue
        if not isinstance(record, dict):
            continue

        try:
            fetched_at = record.get("fetched_at")
            if not isinstance(fetched_at, str) or not fetched_at:
                continue
            moment = _parse_fetched_at(fetched_at)
            if moment is None:
                continue

            if latest_moment is None or moment > latest_moment:
                source = record.get("source")
                latest_code = key[len(prefix):]
                latest_source = source if isinstance(source, str) else None
                latest_at = fetched_at
                latest_moment = moment
        except Exception:
            # 损坏的登记不应覆盖其他有效的成功记录。
            continue

    return latest_code, latest_source, latest_at


def _fund_list_status(cache: dict, now: float) -> dict:
    entry = _list_entry(cache, "fund_list")
    if entry is None:
        return {
            "note": "进程内尚无基金列表缓存（冷启动后首次请求或预热时加载）",
        }

    roster, expiry = entry
    expires_at = _epoch_iso(expiry)

    if not roster:
        return {
            "item_count": 0,
            "cache_expires_at": expires_at,
            "note": "基金列表缓存为空（上游拉取失败且无落盘快照）",
        }

    roster_source = getattr(roster, "source", None)
    as_of = _epoch_iso(getattr(roster, "as_of", None))
    expired = expiry <= now
    is_snapshot = roster_source != "live"

    source = None
    notes = []

    if roster_source == "live":
        source = "东方财富基金名录（AKShare fund_name_em）"
    elif roster_source == "disk":
        source = "本地落盘快照（上次成功拉取的基金列表）"
        notes.append("上游拉取失败，正在使用落盘旧列表")
    else:
        # 普通列表没有来源标记，不能将其认定为本次实时抓取。
        notes.append("基金列表来源未登记")

    if expired:
        notes.append("缓存已过期，下次请求将重新拉取")
    if as_of is None:
        notes.append("列表保存时刻未知")

    return {
        "status": "available" if not expired and not is_snapshot else "stale",
        "is_snapshot": is_snapshot,
        "item_count": len(roster),
        "last_success_at": as_of,
        "latest_observation_date": _max_text_attr(roster, "nav_date"),
        "cache_expires_at": expires_at,
        "source": source,
        "note": "；".join(notes) or None,
    }


def _rankings_status(cache: dict, now: float) -> dict:
    entry = _list_entry(cache, "rankings")
    from_last_good = False

    if entry is None or not entry[0]:
        # 当前榜单为空时，仍可能有可供页面展示的上次成功快照。
        entry = _list_entry(cache, "rankings:last_good")
        from_last_good = True

    if entry is None or not entry[0]:
        return {
            "note": "进程内尚无排行榜数据（冷启动预热或首次请求后生成）",
        }

    items, expiry = entry
    snapshot_at = _max_text_attr(items, "snapshot_at")
    expired = expiry <= now
    is_snapshot = from_last_good or snapshot_at is not None or expired

    notes = []
    if from_last_good:
        notes.append("正在使用上次成功的排行榜快照")
    if snapshot_at is not None:
        notes.append("排行榜来自持久化快照，最近成功时间为快照生成时刻")
    else:
        # 过期时刻受缓存策略影响，不能减去 TTL 冒充实际抓取时间。
        notes.append("排行榜未登记抓取时刻，无法报告最近成功时间")
    if expired:
        notes.append("缓存已过期，正在展示旧数据")

    return {
        "status": "stale" if is_snapshot else "available",
        "is_snapshot": is_snapshot,
        "item_count": len(items),
        "last_success_at": snapshot_at,
        "latest_observation_date": _max_text_attr(items, "nav_date"),
        "cache_expires_at": _epoch_iso(expiry),
        "source": "东方财富基金排行榜（AKShare）",
        "note": "；".join(notes) or None,
    }


def _market_indices_status(cache: dict, now: float) -> dict:
    entry = _list_entry(cache, "market_indices")
    if entry is None:
        return {
            "note": "进程内尚无市场指数缓存",
        }

    items, expiry = entry
    if not items:
        return {
            "item_count": 0,
            "cache_expires_at": _epoch_iso(expiry),
            "note": "进程内尚无市场指数缓存",
        }

    expired = expiry <= now
    notes = [
        "指数条目不带观测日期，无法报告数据日期",
        "市场指数未登记抓取时刻",
    ]

    if expired:
        # 页面仍会展示过期行情，状态页应保留这部分数据的可见性。
        notes.append("缓存已过期，正在展示上次行情快照")

    return {
        "status": "stale" if expired else "available",
        "is_snapshot": expired,
        "item_count": len(items),
        "last_success_at": None,
        "latest_observation_date": None,
        "cache_expires_at": _epoch_iso(expiry),
        "source": "新浪/东方财富指数行情（AKShare）",
        "note": "；".join(notes),
    }


def _nav_status(cache: dict, now: float, provenance: dict | None = None) -> dict:
    item_count = 0
    expired_count = 0
    empty_count = 0
    latest_date = None

    for key, raw_entry in cache.items():
        if not isinstance(key, str) or not key.startswith("nav:"):
            continue
        if key.endswith(":last_good"):
            continue

        try:
            entry = _cache_entry(raw_entry)
            if entry is None:
                continue

            frame, expiry = entry
            if not isinstance(frame, pd.DataFrame):
                continue

            if frame.empty:
                empty_count += 1
                continue
            if expiry <= now:
                # 已过期缓存实际读取无法命中，不能报 available。
                expired_count += 1
                continue

            if "净值日期" not in frame.columns:
                continue

            # 净值帧可能乱序，直接取末行无法保证得到最近观测日。
            dates = pd.to_datetime(frame["净值日期"], errors="coerce")
            max_date = dates.max()
            observation_date = None

            if pd.notna(max_date):
                observation_date = max_date.date().isoformat()

            item_count += 1
            if observation_date is not None:
                if latest_date is None or observation_date > latest_date:
                    latest_date = observation_date
        except Exception:
            # 单只基金的异常帧不应影响其余基金的统计。
            continue

    _, source, last_success_at = _latest_provenance("nav:", provenance)
    notes = []

    if expired_count:
        notes.append(f"另有 {expired_count} 只基金净值缓存已过期，下次请求将重新抓取")
    if item_count == 0:
        notes.append("尚无可用净值缓存，详情或比较请求时按需抓取")
    else:
        notes.append("净值缓存按基金分别过期，不汇总过期时刻")
        if latest_date is None:
            notes.append("净值缓存中没有可用的观测日期")
        if last_success_at is None:
            notes.append("净值未登记最近成功抓取时刻")

    if empty_count:
        notes.append(
            f"另有 {empty_count} 只基金最近取数失败或无数据（空结果短缓存）"
        )

    # 全局最近一次尝试可能失败，与最近一次成功登记分别展示。
    last_fetch = fund_service.last_nav_fetch_status()
    if isinstance(last_fetch, dict):
        code = last_fetch.get("code")
        status = last_fetch.get("status")
        if (
            isinstance(code, str)
            and code
            and isinstance(status, str)
            and status
            and status != "unknown"
        ):
            notes.append(f"最近一次净值取数：{code} {status}")

    return {
        "status": "available" if item_count > 0 else ("stale" if expired_count else "unavailable"),
        "is_snapshot": item_count == 0 and expired_count > 0,
        "item_count": item_count,
        "last_success_at": last_success_at,
        "latest_observation_date": latest_date,
        "cache_expires_at": None,
        "source": source,
        "note": "；".join(notes) or None,
    }


def _holdings_status(cache: dict, now: float, provenance: dict | None = None, holdings_as_of: dict | None = None) -> dict:
    item_count = 0
    expired_count = 0
    last_good_count = 0
    sectors_count = 0

    for key, raw_entry in cache.items():
        if not isinstance(key, str):
            continue
        if not key.startswith(("holdings:", "sectors:")):
            continue
        if key.endswith(":empty_backoff"):
            # 空结果退避标记只控制重试，不能当作有效基金数据。
            continue

        try:
            entry = _cache_entry(raw_entry)
            if entry is None:
                continue

            items, expiry = entry
            if not isinstance(items, list) or not items:
                continue
            if expiry <= now and not key.endswith(":last_good"):
                expired_count += 1
                continue

            if key.startswith("holdings:"):
                if key.endswith(":last_good"):
                    last_good_count += 1
                else:
                    item_count += 1
            elif not key.endswith(":last_good"):
                sectors_count += 1
        except Exception:
            # 按基金隔离损坏的缓存，保留其他基金的可用状态。
            continue

    code, source, last_success_at = _latest_provenance("holdings:", provenance)
    notes = []

    if item_count > 0:
        status = "available"
        notes.append(
            "重启后持仓可能来自持久化快照恢复，抓取时刻以快照采集时刻登记"
        )
        if last_success_at is None:
            notes.append("持仓未登记最近成功抓取时刻")
    elif last_good_count > 0:
        status = "stale"
        notes.append(f"仅有上次成功快照，涉及 {last_good_count} 只基金")
    elif expired_count > 0:
        status = "stale"
        notes.append(f"{expired_count} 只基金持仓缓存已过期，下次请求将重新抓取")
    else:
        status = "unavailable"
        notes.append("进程内尚无持仓缓存，基金详情请求时按需抓取")

    if code:
        # 报告期必须对应最近成功登记的基金，不能从其他基金借用。
        report_period = (holdings_as_of if holdings_as_of is not None else fund_service._HOLDINGS_AS_OF).get(code)
        if isinstance(report_period, str) and report_period:
            notes.append(f"最近抓取基金的报告期：{report_period}")

    notes.append("持仓为定期披露数据，报告期见各基金详情，此处不汇总为观测日期")

    if item_count > 0 or last_good_count > 0:
        notes.append("持仓缓存按基金分别过期，不汇总过期时刻")

    if sectors_count > 0:
        notes.append(f"行业配置缓存 {sectors_count} 只基金")

    only_snapshot = item_count == 0 and last_good_count > 0
    return {
        "status": status,
        # 仅有 last_good 时确知是快照；有普通缓存时登记无法区分
        # 实时抓取和重启恢复，不能据此推断快照来源。
        "is_snapshot": only_snapshot,
        "item_count": last_good_count if only_snapshot else item_count,
        "last_success_at": last_success_at,
        "latest_observation_date": None,
        "cache_expires_at": None,
        "source": source,
        "note": "；".join(notes),
    }


_MODULES = (
    ("fund_list", "基金列表", _fund_list_status),
    ("rankings", "排行榜", _rankings_status),
    ("market_indices", "市场指数", _market_indices_status),
    ("nav", "基金净值", _nav_status),
    ("holdings", "基金持仓", _holdings_status),
)


def _unavailable_module(module: str, label: str) -> dict:
    """统一无数据和读取失败时的字段，保持接口结构稳定。"""
    return {
        "module": module,
        "label": label,
        "status": "unavailable",
        "is_snapshot": False,
        "item_count": None,
        "last_success_at": None,
        "latest_observation_date": None,
        "cache_expires_at": None,
        "source": None,
        "note": None,
    }


def data_status(now: float | None = None) -> dict:
    """只读取现有缓存与登记元数据，不预热、不刷新、不连接快照库。"""
    if now is None:
        now = time.time()

    generated_at = datetime.fromtimestamp(now).astimezone().isoformat(
        timespec="seconds"
    )

    # 仅复制映射，避免遍历期间缓存增删引发异常，也避免复制大型净值帧。
    cache = fund_service._CACHE.copy()
    # 登记与报告期同一次快照，避免并发刷新拼出不同版本。
    provenance = fund_service._PROVENANCE.copy()
    holdings_as_of = fund_service._HOLDINGS_AS_OF.copy()
    modules = []

    for module, label, builder in _MODULES:
        result = _unavailable_module(module, label)
        try:
            if module == "nav":
                result.update(builder(cache, now, provenance))
            elif module == "holdings":
                result.update(builder(cache, now, provenance, holdings_as_of))
            else:
                result.update(builder(cache, now))
        except Exception as exc:
            # 单个模块异常不能拖垮整表，也不能暴露异常消息中的敏感信息。
            result = _unavailable_module(module, label)
            result["note"] = f"状态读取失败：{type(exc).__name__}"
        modules.append(result)

    # 只判断是否配置，不读取快照内容，也不将连接串写入响应。
    configured = bool(os.environ.get("SNAPSHOT_DATABASE_URL"))
    snapshot_note = (
        "已配置持久化快照库（榜单/持仓/行业重启后可恢复）；"
        "本接口不连库探活，快照内容以各模块状态为准"
        if configured
        else "未配置持久化快照库，重启后仅靠进程内缓存重新抓取"
    )

    return {
        "generated_at": generated_at,
        "modules": modules,
        "snapshot_store": {
            "configured": configured,
            "note": snapshot_note,
        },
        "definitions": [
            "本接口只读进程内缓存与登记元数据，不触发上游抓取。",
            "last_success_at 是成功抓取或保存时刻，"
            "latest_observation_date 是数据本身的观测日，两者不同。",
            "available 表示有可用数据，unavailable 表示尚无可用数据。",
            "stale 表示正在展示上次成功数据而非当前数据。",
            "字段为 null 表示该信息未被记录或无法统一汇总，不代表数据不存在。",
            "净值和持仓按基金分别缓存，item_count 统计有非空缓存的基金数，"
            "不统一判断各基金的过期时刻。",
            "持仓无法区分实时抓取与持久化快照恢复，"
            "is_snapshot 为 false 时仍可能包含恢复的数据。",
        ],
    }
