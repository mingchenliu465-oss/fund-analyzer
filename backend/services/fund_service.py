"""基金数据服务。

使用 akshare 从东方财富、天天基金、雪球等公开接口获取国内基金数据，
并通过内存 TTL 缓存降低调用频率。数据缺失时保留缺失语义，不使用默认数值
伪装成真实金融事实。
"""

from __future__ import annotations

import bisect
import builtins
from collections import OrderedDict
import json
import logging
import math
import multiprocessing
import os
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as _FutureTimeoutError
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from threading import BoundedSemaphore, Lock, RLock, Thread, Timer
from typing import Any, Callable, TypeVar

import akshare as ak
import pandas as pd

from models.fund import (
    DataProvenanceItem,
    FundDetail,
    FundMetrics,
    FundReturns,
    FundSummary,
    Sector,
    TopHolding,
)

logger = logging.getLogger(__name__)


class FundListUnavailableError(RuntimeError):
    """基金列表不可用，无法判断基金是否存在。"""


class FundNotFoundError(ValueError):
    """已确认基金不存在：仅当名录足够新且未命中时才允许抛出。

    继承 ValueError 是为兼容既有按 ValueError 捕获的调用方；API 层
    必须先于 ValueError 捕获本类并映射 404，其余 ValueError（净值
    不足/无效等数据问题）一律 503，不得再靠消息文本猜 404。
    """


class FundRoster(list):
    """基金名录列表，携带出处与抓取时间（epoch 秒）。

    source: "live"（本次上游拉取）/ "disk"（落盘旧快照）/ "empty"。
    出处随列表本身传递，不用模块级全局量，避免并发/测试间串味。
    """

    def __init__(self, items=(), source: str = "empty", as_of: float | None = None):
        super().__init__(items)
        self.source = source
        self.as_of = as_of


def roster_miss_proves_not_found(
    roster: list[FundSummary], now: float | None = None
) -> bool:
    """名录未命中能否证明基金不存在。

    旧名录（落盘快照保存已久、或 live 名录已超过列表 TTL）缺少后来
    新增的基金，未命中只能说明"旧名录里没有"，不能断言不存在。
    出处未知（普通列表，含切片/复制时丢失标记的旧名录）、年龄未知
    或时间戳在未来（时钟回拨/缓存异常）一律 fail-closed：不能证明。
    """
    if not roster or not isinstance(roster, FundRoster):
        return False
    if roster.source not in ("live", "disk") or roster.as_of is None:
        return False
    age = (time.time() if now is None else now) - roster.as_of
    return 0 <= age <= _LIST_TTL_SECONDS


def _optional_float(value: Any) -> float | None:
    """Convert a source value without turning missing data into zero."""
    from math import isfinite

    if value is None or pd.isna(value):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if isfinite(parsed) else None


def _optional_nav(value: Any) -> float | None:
    """净值专用解析：非正值不是真实净值，按缺失（None）处理。

    基金净值不可能是 0 或负数，这类值只能是上游脏数据。榜单/名录侧此前
    经 `_optional_float` 原样收纳负净值，列表页可能展示负净值（条目 2
    审计发现）。涨跌幅、近一年收益、折价率等可正可负的字段不走这里，
    仍用 `_optional_float` / `_optional_percent`。
    """
    parsed = _optional_float(value)
    return parsed if parsed is not None and parsed > 0 else None

# -----------------------------------------------------------------------------
# Cache
# -----------------------------------------------------------------------------

_CACHE: dict[str, tuple[Any, float]] = {}
_DEFAULT_TTL_SECONDS = 1800  # 30 分钟（基金净值数据日内不更新）
_LIST_TTL_SECONDS = 3600  # 1 小时（基金列表与排行榜每天更新一次）
_EMPTY_RESULT_TTL = 60  # 空结果短暂退避，避免反复请求慢源


def _get_cache(key: str) -> Any | None:
    entry = _CACHE.get(key)
    if entry is None:
        return None
    value, expiry = entry
    if time.time() > expiry:
        _CACHE.pop(key, None)
        return None
    return value


def _set_cache(key: str, value: Any, ttl: int = _DEFAULT_TTL_SECONDS) -> None:
    _CACHE[key] = (value, time.time() + ttl)


# ---------------------------------------------------------------------------
# last-good 快照：与普通缓存同字典、独立 key、超长 TTL，本质是"上一次成功
# 抓到的真实数据"。抓取失败时用它兜底（哪怕已过期），而不是把空结果当
# 成功缓存下来——冷启动/上游抖动时页面宁可显示上次的真数据，也不显示空。
# 放在同一个 _CACHE 字典里，测试与运维清缓存时一并清掉，不会串味。
# ---------------------------------------------------------------------------

_LAST_GOOD_TTL_SECONDS = 10 * 365 * 86400  # 进程生命周期内不过期（服务重启即清空）


def _set_last_good(key: str, value: Any) -> None:
    _CACHE[f"{key}:last_good"] = (value, time.time() + _LAST_GOOD_TTL_SECONDS)


def _get_last_good(key: str) -> Any | None:
    entry = _CACHE.get(f"{key}:last_good")
    return entry[0] if entry else None


# ---------------------------------------------------------------------------
# 数据来源披露（数据透明第二步）：按缓存 key 记录每个模块的真实来源与
# 抓取成功时刻，供详情页按模块展示。只在上游成功返回并入缓存时登记；
# 缓存命中不刷新时间（那不是一次新抓取），失败/空结果不登记。
# 恢复的持久化快照以快照生成时间登记。记录缺失时 fetched_at 为 None，
# 前端显示「未知」，绝不用当前时间或净值观测日冒充抓取时间。
# ---------------------------------------------------------------------------

_PROVENANCE: dict[str, dict[str, str | None]] = {}
# 来源登记与数据发布必须同一临界区：发布方在持锁期间同时写入
# 缓存与登记，读取方在持锁期间同时读登记并核对数据身份。否则
# 并发刷新交错时，旧数据会配上新来源/新抓取时间（或反之）。
# 用 RLock 是因为发布方持锁后仍调用 _record_provenance。
_PROVENANCE_LOCK = RLock()

_NAV_SOURCE = "东方财富（AKShare fund_open_fund_info_em，单位净值+累计净值）"
_BASIC_SOURCE_EM = "东方财富（AKShare fund_individual_info_em）"
_BASIC_SOURCE_XQ = "雪球（AKShare fund_individual_basic_info_xq，东方财富不可用时回退）"
_HOLDINGS_SOURCE = "东方财富/天天基金定期披露（AKShare fund_portfolio_hold_em）"
_SECTORS_SOURCE = "东方财富/天天基金定期披露（AKShare fund_portfolio_industry_allocation_em）"


def _record_provenance(
    key: str, source: str, fetched_at: datetime | str | None = None
) -> None:
    if isinstance(fetched_at, datetime):
        fetched = fetched_at.astimezone(timezone.utc).isoformat(timespec="seconds")
    elif fetched_at:
        fetched = str(fetched_at)
    else:
        fetched = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with _PROVENANCE_LOCK:
        _PROVENANCE[key] = {"source": source, "fetched_at": fetched}


def _provenance_item(
    module: str,
    label: str,
    *,
    cache_key: str | None = None,
    items: Any = None,
    default_source: str | None = None,
    as_of: str | None = None,
    note: str | None = None,
    unavailable: bool = False,
) -> DataProvenanceItem:
    """组装一个模块的来源披露。

    身份守卫：传入 items 时，只有它仍是缓存/last-good 中当前发布的那份
    数据，才把登记的抓取时间配给它；并发刷新已替换数据时旧 items 的
    抓取时间无法确认，宁可报未知也不张冠李戴（与 _report_as_of 同理）。
    unavailable（本模块无数据）时来源与抓取时间一律为空，不声称取到过。
    """
    if unavailable:
        return DataProvenanceItem(
            module=module, label=label, source=None, fetched_at=None,
            as_of=as_of, note=note,
        )
    record = None
    fetched_at = None
    if cache_key is not None:
        # 读登记与核对身份在同一临界区内完成，与发布方互斥：
        # 要么看到发布前的旧数据+旧登记，要么发布后的新+新，
        # 不存在跨版本配对的窗口。
        with _PROVENANCE_LOCK:
            record = dict(_PROVENANCE.get(cache_key) or {}) or None
            fetched_at = record.get("fetched_at") if record else None
            if items is not None:
                if _get_cache(cache_key) is not items and _get_last_good(cache_key) is not items:
                    # 数据已被并发刷新替换：登记的来源/时间属于另
                    # 一份数据，一并作废，只保留确定性来源。
                    record = None
                    fetched_at = None
    source = (record or {}).get("source") or default_source
    return DataProvenanceItem(
        module=module, label=label, source=source, fetched_at=fetched_at,
        as_of=as_of, note=note,
    )


def _clean_lookup_key(value: Any) -> str:
    return str(value).strip() if pd.notna(value) else ""


def _get_cached_mapping(key: str) -> dict[str, Any] | None:
    """None 表示可以请求上游，空字典表示退避中且没有可用快照。"""
    cached = _get_cache(key)
    if cached:
        return cached
    if _get_cache(f"{key}:empty_backoff") is not None:
        return _get_last_good(key) or {}
    return None


def _cache_mapping_result(
    key: str, result: dict[str, Any], ttl: int = _DEFAULT_TTL_SECONDS,
) -> dict[str, Any]:
    marker = f"{key}:empty_backoff"
    if not result:
        _set_cache(marker, True, ttl=_EMPTY_RESULT_TTL)
        return _get_last_good(key) or {}
    _set_cache(key, result, ttl=ttl)
    _set_last_good(key, result)
    _CACHE.pop(marker, None)
    return result


# ---------------------------------------------------------------------------
# 持久化快照（可选层，见 services/snapshot_store.py）：成功抓到的数据在
# 后台线程里再存一份到外部 Postgres，进程重启后由 restore 灌回 last-good。
# 交互请求路径绝不同步写库；快照层未配置/不可达时全部静默降级。
# ---------------------------------------------------------------------------


def _persist_snapshot(
    key: str, payload: Any, captured_at: datetime | None = None
) -> None:
    # 采集时刻在起线程前定格（缺省为现在）：后台写入乱序时，库端
    # 靠它判断新旧，旧数据后落库不会覆盖新快照。
    captured = captured_at or datetime.now(timezone.utc)
    try:
        from services import snapshot_store

        Thread(
            target=snapshot_store.save,
            args=(key, payload, captured),
            daemon=True,
            name="snapshot-save",
        ).start()
    except Exception as exc:
        logger.warning("snapshot persist spawn failed for %s: %s", key, exc)


def _snapshot_items_and_as_of(payload: Any) -> tuple[list, str | None]:
    """拆快照 payload：新格式信封 {"items": [...], "as_of": 报告期}，
    旧格式是裸列表（无报告期，as_of 为 None，调用方用生成时间兜底披露）。"""
    if isinstance(payload, dict):
        return payload.get("items") or [], payload.get("as_of")
    return payload or [], None


def restore_persisted_snapshots() -> None:
    """启动预热时调用：把持久层快照灌进内存 last-good（仅三类 key）。

    恢复的是**上次成功数据**，新鲜度必须如实降级（2026-12-11 审计）：
    榜单条目保存时的 nav_status=fresh 不得原样恢复——降为 stale 并带
    snapshot_at（快照生成时间）；持仓/行业的报告期 as_of 一并恢复，
    旧格式快照没有报告期时用「快照生成于 <日期>」披露，不冒充报告期。
    """
    try:
        from services import snapshot_store

        data = snapshot_store.load_all()
    except Exception as exc:
        logger.warning("snapshot restore failed: %s", exc)
        return
    for key, entry in data.items():
        try:
            # load_all 新契约 {payload, updated_at}；容忍旧契约裸 payload，
            # 避免任何一处调用方/测试替身没跟上就整批恢复失败。
            if isinstance(entry, dict) and "payload" in entry:
                payload, updated_at = entry["payload"], entry.get("updated_at")
            else:
                payload, updated_at = entry, None
            raw_items, as_of = _snapshot_items_and_as_of(payload)
            if key == "rankings":
                items = []
                for d in raw_items:
                    item = FundSummary.model_validate(d)
                    items.append(
                        item.model_copy(
                            update={
                                "nav_status": (
                                    NAV_STATUS_STALE
                                    if item.nav_status == NAV_STATUS_FRESH
                                    else item.nav_status
                                ),
                                "snapshot_at": updated_at,
                            }
                        )
                    )
                if items:
                    _set_last_good("rankings", items)
            elif key.startswith(("holdings:", "sectors:")):
                is_holdings = key.startswith("holdings:")
                cls = TopHolding if is_holdings else Sector
                items = [cls.model_validate(d) for d in raw_items]
                if items:
                    with _PROVENANCE_LOCK:
                        _set_last_good(key, items)
                        # 抓取时间以快照采集时刻为准（load_all 的
                        # updated_at 即 captured_at 优先）；旧契约
                        # 无时间时不登记，前端显示未知，不用恢复
                        # 时刻冒充抓取时刻。
                        if updated_at:
                            _record_provenance(
                                key,
                                _HOLDINGS_SOURCE if is_holdings else _SECTORS_SOURCE,
                                fetched_at=str(updated_at),
                            )
                    code = key.split(":", 1)[1]
                    label = as_of or (
                        f"快照生成于 {str(updated_at)[:10]}" if updated_at else None
                    )
                    if label:
                        (_HOLDINGS_AS_OF if is_holdings else _SECTORS_AS_OF)[code] = label
        except Exception as exc:
            logger.warning("snapshot restore failed for %s: %s", key, exc)


# ---------------------------------------------------------------------------
# 基金列表落盘缓存：内存缓存之外的最后一层真实数据快照。
# 拉取成功时落盘，拉取失败且内存无缓存时读回这份旧列表。
# 读写时原样保留 nav_date/nav_status，返回给调用方时按观测日重算新鲜度。
# 与 rankings 保留过期快照的模式一致，始终保留真实观测值。
# 文件在 backend/database/ 下，已被 .gitignore 覆盖，不进 git。
# ---------------------------------------------------------------------------

_FUND_LIST_DISK_CACHE_PATH = (
    Path(__file__).resolve().parent.parent / "database" / "fund_list_cache.json"
)
_DISK_CACHE_TTL_SECONDS = 600  # 落盘兜底读回后在内存里保留 10 分钟，避免每次请求都重试慢源


def _write_fund_list_disk_cache(funds: list[FundSummary]) -> None:
    """把一次真实拉取成功的基金列表落盘。失败只记日志，不影响本次返回。"""
    try:
        payload = {
            "saved_at": datetime.now().isoformat(timespec="seconds"),
            "funds": [f.model_dump(by_alias=True) for f in funds],
        }
        _FUND_LIST_DISK_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        _FUND_LIST_DISK_CACHE_PATH.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
    except Exception as exc:  # noqa: BLE001 - 落盘失败不得让成功的拉取变失败
        logger.warning("Failed to write fund list disk cache: %s", exc)


def _read_fund_list_disk_cache() -> FundRoster:
    """读回落盘的旧基金列表；文件不存在/损坏/为空时返回空名录。

    返回值带 source="disk" 与 saved_at：调用方据此判断这份旧名录
    还能不能证明"某基金不存在"（见 roster_miss_proves_not_found）。
    saved_at 缺失/不可解析时 as_of=None，即年龄未知、不可证明。
    """
    try:
        raw = _FUND_LIST_DISK_CACHE_PATH.read_text(encoding="utf-8")
        payload = json.loads(raw)
        items = payload.get("funds") or []
        funds = [FundSummary(**item) for item in items]
    except Exception as exc:  # noqa: BLE001 - 读不回就当没有这层缓存
        logger.warning("Failed to read fund list disk cache: %s", exc)
        return FundRoster()
    if not funds:
        return FundRoster()
    saved_at = payload.get("saved_at")
    logger.warning(
        "Using fund list DISK cache saved at %s (%d funds): live source unavailable",
        saved_at,
        len(funds),
    )
    try:
        as_of = datetime.fromisoformat(str(saved_at)).timestamp()
    except (TypeError, ValueError):
        as_of = None
    return FundRoster(funds, source="disk", as_of=as_of)


# -----------------------------------------------------------------------------
# Timeout wrapper for akshare calls (prevents VPN/proxy hangs)
# -----------------------------------------------------------------------------

_AKSHARE_TIMEOUT = 3  # 交互请求快速失败并回退缓存，避免页面长时间无响应
# 全量净值历史（period="成立来"）是本服务最大的单次拉取，单位+累计两路
# 串行，默认 3 秒偏紧（条目 2 审计：抖动时首拉失败、错误信息又为空）。
# 只给这两路放宽到 15 秒；其余交互类调用继续用默认快速失败，不全局放大。
_NAV_HISTORY_TIMEOUT = 15
# 持仓/行业配置是全量披露表（所有季度一次返回），东方财富冷启动时
# 常超过默认 3 秒；只给这两路放宽到 20 秒，其余调用不放大。
_PORTFOLIO_TIMEOUT = 20

# 限制进程内实际在途的调用数，包括调用方已超时但上游仍未返回的线程。
_AKSHARE_SLOTS = BoundedSemaphore(8)

_AkExecute = TypeVar("_AkExecute")


def _call_akshare_thread(func: Callable[..., _AkExecute], *args: Any, timeout: int = _AKSHARE_TIMEOUT, **kwargs: Any) -> _AkExecute:
    """在独立线程中调用 akshare 函数并设置超时（子进程不可用时的回退）。

    超时时抛出**带明确文字**的 TimeoutError（调用名 + `timeout after Xs`），
    调用方应捕获并回退到缓存/默认数据。此前 `future.result(timeout)` 抛出的
    TimeoutError 本身没有消息，日志里失败原因是空的，无法区分是超时还是
    上游报错（条目 2 审计发现，2026-10-25 夜取数抖动的空错误与此同源）。
    上游自身的异常原样透传（类型与消息不变），与超时可区分。
    这样可以避免 VPN 或代理导致的无限挂起。
    """
    future: Future[_AkExecute] = Future()
    slots = _AKSHARE_SLOTS
    released = False
    release_lock = Lock()

    def _release_slot() -> None:
        nonlocal released
        with release_lock:
            if released:
                return
            released = True
        slots.release()

    def _runner() -> None:
        try:
            try:
                result = func(*args, **kwargs)
            finally:
                _release_slot()
            if not future.done():
                future.set_result(result)
        except Exception as exc:
            if not future.done():
                future.set_exception(exc)

    if not slots.acquire(blocking=False):
        name = getattr(func, "__name__", repr(func))
        raise TimeoutError(f"akshare call {name} rejected: too many in-flight calls")
    # 名额租约：调用方超时无法终止线程，正常情况下等上游真正结束才
    # 归还；但若上游永久阻塞，8 个名额会被永久占满、进程再也访问
    # 不了上游。租约到期后强制归还（线程仍为 daemon 自行消亡），
    # 以极少数失控线程为代价换取服务不被永久砖化。
    lease = Timer(max(60.0, timeout * 6), _release_slot)
    lease.daemon = True
    lease.start()
    try:
        thread = Thread(target=_runner, daemon=True)
        thread.start()
    except BaseException:
        lease.cancel()
        _release_slot()
        raise
    try:
        return future.result(timeout=timeout)
    except _FutureTimeoutError:
        # 超时：取消 future（线程会自行结束，daemon），并把原因写进异常文字。
        if not future.done():
            future.cancel()
        name = getattr(func, "__name__", repr(func))
        raise TimeoutError(f"akshare call {name} timeout after {timeout}s") from None
    except Exception:
        # akshare 内部异常：取消 future，但原样透传，不吞消息。
        if not future.done():
            future.cancel()
        raise


def _akshare_child(func, args, kwargs, conn) -> None:
    """子进程入口：只跑上游调用并回传结果，随后硬退出。

    os._exit 避免 atexit/缓冲刷新与父进程重复执行；子进程不触碰
    父进程的缓存与锁（fork 继承的锁状态因此无关紧要）。
    """
    try:
        try:
            result = func(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - 回传给父进程重建
            conn.send(("err", type(exc).__name__, str(exc)))
        else:
            conn.send(("ok", result))
    except Exception:
        pass  # 管道已断（父进程超时杀进程），无处可报
    finally:
        os._exit(0)


def _call_akshare_subprocess(func, args, kwargs, timeout):
    """fork 子进程隔离上游调用：超时直接杀进程，不留失控线程。

    线程版超时后上游线程继续跑（占名额、耗连接、可能写坏共享
    状态），租约强制归还只是止血。子进程版超时 SIGTERM/SIGKILL
    后名额立即归还。结果经管道 pickle 回传（DataFrame 可 pickle）；
    异常按类型名+消息在父进程重建（内置类型保真，其余降为
    RuntimeError 并保留原类型名）。
    """
    name = getattr(func, "__name__", repr(func))
    slots = _AKSHARE_SLOTS
    if not slots.acquire(blocking=False):
        raise TimeoutError(f"akshare call {name} rejected: too many in-flight calls")
    try:
        ctx = multiprocessing.get_context("fork")
        parent_conn, child_conn = ctx.Pipe(duplex=False)
        proc = ctx.Process(
            target=_akshare_child, args=(func, args, kwargs, child_conn), daemon=True
        )
        try:
            proc.start()
        except BaseException:
            parent_conn.close()
            child_conn.close()
            raise
        child_conn.close()
        try:
            if not parent_conn.poll(timeout):
                proc.terminate()
                proc.join(2)
                if proc.is_alive():
                    proc.kill()
                    proc.join(2)
                raise TimeoutError(f"akshare call {name} timeout after {timeout}s")
            try:
                payload = parent_conn.recv()
            except EOFError:
                proc.join(2)
                raise RuntimeError(
                    f"akshare call {name} worker exited without result "
                    f"(exitcode={proc.exitcode})"
                ) from None
        finally:
            parent_conn.close()
            if proc.is_alive():
                proc.join(2)
                if proc.is_alive():
                    proc.terminate()
                    proc.join(2)
        if payload[0] == "ok":
            return payload[1]
        _, type_name, message = payload
        exc_type = getattr(builtins, type_name, None)
        if isinstance(exc_type, type) and issubclass(exc_type, Exception):
            raise exc_type(message)
        raise RuntimeError(f"{type_name}: {message}")
    finally:
        slots.release()


def _call_akshare(func: Callable[..., _AkExecute], *args: Any, timeout: int = _AKSHARE_TIMEOUT, **kwargs: Any) -> _AkExecute:
    """调用 akshare 函数并设置超时（子进程隔离优先）。

    超时抛带明确文字的 TimeoutError（调用名 + `timeout after Xs`），
    调用方应捕获并回退缓存/默认数据。上游异常透传（内置类型保真）。
    环境变量 FUND_ANALYZER_AKSHARE_SUBPROCESS=0 或平台无 fork 时
    回退线程版（超时线程无法终止，仅作兼容）。
    """
    if os.environ.get("FUND_ANALYZER_AKSHARE_SUBPROCESS", "1") != "0" and "fork" in multiprocessing.get_all_start_methods():
        return _call_akshare_subprocess(func, args, kwargs, timeout)
    return _call_akshare_thread(func, *args, timeout=timeout, **kwargs)


# -----------------------------------------------------------------------------
# 数据新鲜度（freshness）：过期数据不得冒充当前数据
# -----------------------------------------------------------------------------

_TRADE_CALENDAR_TTL = 86400  # 交易日历一年变一次，缓存一天足够
_TRADE_CALENDAR_EMPTY_TTL = 600  # 取不到时短缓存，避免每次请求打穿数据源

NAV_STATUS_FRESH = "fresh"
NAV_STATUS_STALE = "stale"
NAV_STATUS_INACTIVE = "inactive"
NAV_STATUS_UNAVAILABLE = "unavailable"
NAV_STATUS_UNKNOWN = "unknown"

# 场外基金净值按 T-1 披露属于正常（当日净值要收盘后才计算、次日公告），
# 因此容忍 1 个交易日的滞后；超过就算 stale。
_NAV_STALE_TOLERANCE_TRADING_DAYS = 1
# 超过约 1 年没有任何净值，基本可判定该基金已终止/合并。
# **这是基于"最后观察日 + 交易日历"的启发式判定，不是退市日期声明** ——
# 数据源不提供可靠的退市日期，因此绝不凭空声称具体终止日。
_NAV_INACTIVE_TRADING_DAYS = 250


def _trade_calendar() -> list["date"]:
    """真实交易日历（含周末与法定节假日），升序去重。

    来源 `ak.tool_trade_date_hist_sina()`（实测 8,797 条，覆盖到 2026-12-31）。
    取不到时返回空列表 —— 调用方必须把"无法判定"当成 unknown，不得当成 fresh。
    """
    cache_key = "trade_calendar"
    cached = _get_cache(cache_key)
    if cached is not None:
        return cached

    try:
        df = _call_akshare(ak.tool_trade_date_hist_sina, timeout=20)
        if df is None or df.empty or "trade_date" not in df.columns:
            raise ValueError("empty trade calendar")
        days = sorted({pd.Timestamp(value).date() for value in df["trade_date"] if pd.notna(value)})
        if not days:
            raise ValueError("no usable trade dates")
        _set_cache(cache_key, days, _TRADE_CALENDAR_TTL)
        logger.info("Trade calendar loaded: %d days, last=%s", len(days), days[-1])
        return days
    except Exception as exc:
        logger.warning("Trade calendar unavailable: %s", exc)
        _set_cache(cache_key, [], _TRADE_CALENDAR_EMPTY_TTL)
        return []


def latest_trading_day(today: "date | None" = None) -> "date | None":
    """最近一个**已发生**的有效交易日；日历不可用时返回 None（不猜）。

    用二分查找而不是线性扫描：本函数会被**逐行**调用（基金列表 2.7 万行、
    排行榜 2 万行），而日历有近 9000 天。线性扫描会让冷启动多花几十秒。
    """
    days = _trade_calendar()
    if not days:
        return None
    reference = today or datetime.now().date()
    index = bisect.bisect_right(days, reference)
    return days[index - 1] if index > 0 else None


def is_trading_day(day: "date | None" = None) -> bool | None:
    """某日是否为交易日，三态：True / False / None（无法确认）。

    None 的情形：日历不可用，或该日落在日历覆盖范围之外——尤其是
    **覆盖已过期**（日历最后一天早于该日）。日历源按年发布、覆盖到
    年末，跨年后若源未更新，覆盖外的每个日子都查不到；此时
    ``latest_trading_day() != today`` 只能证明"日历里没有今天"，
    不能证明"今天是非交易日"。把覆盖过期误报成非交易日，会让真实
    交易日的盘中状态整天显示"休市·非交易日"。调用方必须把 None
    当作"无法确认"，不得当作 False。
    """
    days = _trade_calendar()
    if not days:
        return None
    reference = day or datetime.now().date()
    if reference < days[0] or reference > days[-1]:
        return None
    index = bisect.bisect_left(days, reference)
    return index < len(days) and days[index] == reference


def _to_date(value: Any) -> "date | None":
    """把净值日期/日期字符串统一成 date；无法解析返回 None。"""
    if value is None:
        return None
    try:
        parsed = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(parsed):
        return None
    return parsed.date()


def _trading_days_behind(observed: "date", today: "date | None" = None) -> int | None:
    """观测日之后到最近交易日之间的交易日数量（0 表示就是最近交易日）。

    返回 None 表示交易日历不可用、无法判定 —— 调用方不得当成 0（fresh）。

    同样用二分查找：等价于统计 (observed, latest] 区间内的交易日个数。
    """
    latest = latest_trading_day(today)
    if latest is None:
        return None
    if observed >= latest:
        return 0
    days = _trade_calendar()
    return bisect.bisect_right(days, latest) - bisect.bisect_right(days, observed)


def nav_data_status(observation: Any, today: "date | None" = None) -> str:
    """判断一份净值观测值的新鲜度。

    状态模型（互斥，绝不混成一个 0）：
        fresh       观测日就是最近交易日，或滞后在容差内（场外基金 T-1 属正常）
        stale       数据存在，但明显早于最近交易日
        inactive    长期没有新净值（>= 250 个交易日），判定为已终止候选
        unavailable 没有任何可靠观测值
        unknown     有观测值，但交易日历不可用/覆盖已过期，无法判定
                    —— 不得当作 fresh
    """
    observed = _to_date(observation)
    if observed is None:
        return NAV_STATUS_UNAVAILABLE

    behind = _trading_days_behind(observed, today)
    if behind is None:
        return NAV_STATUS_UNKNOWN
    if behind <= _NAV_STALE_TOLERANCE_TRADING_DAYS:
        # 日历覆盖过期（最后一天早于今天）时，behind 只是相对日历
        # 末尾的下界：观测日贴着日历末尾也可能已是数周前的旧净值，
        # 不能证明 fresh。stale/inactive 是下界判定，不受影响。
        # 日历源只给交易日列表、无覆盖截止元数据，无法区分"覆盖到
        # 年末周日、最后交易日是周五"与"已过期两天"——年末周末短暂
        # unknown 是诚实降级，好过把旧净值冒充 fresh。
        # 未来日期的观测同样不能当作当前净值。
        reference = today or datetime.now().date()
        if observed > reference:
            return NAV_STATUS_UNKNOWN
        if observed == reference:
            # 观测日就是今天本身即证明是当前净值，不依赖日历覆盖。
            return NAV_STATUS_FRESH
        days = _trade_calendar()
        if not days or days[-1] < reference:
            return NAV_STATUS_UNKNOWN
        return NAV_STATUS_FRESH
    if behind >= _NAV_INACTIVE_TRADING_DAYS:
        return NAV_STATUS_INACTIVE
    return NAV_STATUS_STALE


def _recompute_nav_status(items: list[FundSummary]) -> list[FundSummary]:
    """按观测日重算新鲜度，保留原始缓存条目，状态未变时复用整个列表。

    无观测日的条目不改写既有状态约定（榜单源无日期时 nav_status=None），
    只有一个例外：没有观测日却标 fresh 是无法证明的新鲜，降级为 unknown。
    """
    statuses: dict[str, str] = {}
    result = items
    for index, item in enumerate(items):
        observed = item.nav_date
        if observed is None:
            if item.nav_status != NAV_STATUS_FRESH:
                continue
            status = NAV_STATUS_UNKNOWN
        else:
            if observed not in statuses:
                statuses[observed] = nav_data_status(observed)
            status = statuses[observed]
        if item.nav_status != status:
            if result is items:
                # 拷贝时保留名录出处，否则旧名录会被误当权威名录。
                result = (
                    FundRoster(items, source=items.source, as_of=items.as_of)
                    if isinstance(items, FundRoster)
                    else items.copy()
                )
            result[index] = item.model_copy(update={"nav_status": status})
    return result


def is_current_nav(observation: Any, today: "date | None" = None) -> bool:
    """该观测值能否当作"当前净值"使用。只有 fresh 才算。"""
    return nav_data_status(observation, today) == NAV_STATUS_FRESH


# -----------------------------------------------------------------------------
# Fund list
# -----------------------------------------------------------------------------

_FUND_LIST_SNAPSHOT: list[FundSummary] | None = None

# 基金列表加载锁：warmup 与并发请求同时触发时会重复调用慢接口（fund_name_em
# 实测 16s+），导致双双超时回退默认快照。用锁实现单飞（single-flight），
# 并发调用排队等待，第一个加载完成后其余直接命中缓存。
_FUND_LIST_LOCK = Lock()


def _build_enrichment_lookup() -> dict[str, dict[str, float | None]]:
    """从 akshare 排行榜获取真实净值/收益率数据，构建 code → 数据的查找表。
    缓存 60 分钟，因为排行榜数据每天只更新一次。
    """
    cache_key = "enrichment_lookup"
    cached = _get_cached_mapping(cache_key)
    if cached is not None:
        return cached

    lookup: dict[str, dict[str, Any]] = {}
    try:
        df = _call_akshare(_open_rank_frame, timeout=30)
        if df is None or df.empty or "基金代码" not in df.columns:
            raise ValueError("open rank frame returned no usable rows")
        for _, row in df.iterrows():
            code = _clean_lookup_key(row.get("基金代码", ""))
            if not code:
                continue
            nav = _optional_nav(row.get("单位净值"))
            change = _optional_float(row.get("日增长率"))
            raw_ret = _optional_float(row.get("近1年"))
            ret_1y = raw_ret / 100 if raw_ret is not None else None
            # 排行榜自带 `日期` 列（实测格式 2026-09-18）。必须保留它：没有
            # 观测日，nav 就会被当成"当前净值"，而榜单快照本身可能是旧的。
            observed = _to_date(row.get("日期"))
            lookup[code] = {
                "nav": nav,
                "change_pct": change,
                "one_year_return": ret_1y,
                "nav_date": observed.isoformat() if observed else None,
                "nav_status": nav_data_status(observed),
            }
        if not lookup:
            raise ValueError("open rank frame returned no usable fund codes")
        logger.info("Enrichment lookup built: %d funds", len(lookup))
    except Exception as exc:
        logger.warning("Failed to build enrichment lookup: %s", exc)
        lookup = {}
    return _cache_mapping_result(cache_key, lookup, ttl=3600)


def _load_fund_list() -> list[FundSummary]:
    """从 akshare 拉取全部基金列表，用排行榜数据丰富后缓存。

    失败时先回退落盘缓存（上次真实拉取成功的旧列表），没有落盘才
    返回空列表：绝不返回硬编码的替代基金池（那会让用户看到
    真实代码 + 伪造净值的基金）。
    """
    # 所有来源共用返回边界，重算在名录加载锁和抓取异常处理之外执行。
    return _recompute_nav_status(_load_raw_fund_list())


def _load_raw_fund_list() -> list[FundSummary]:
    cached = _get_cache("fund_list")
    if cached is not None:
        return cached

    with _FUND_LIST_LOCK:
        # 双重检查：排队等待期间可能已被其他线程（含启动预热）加载完成
        cached = _get_cache("fund_list")
        if cached is not None:
            return cached

        try:
            # fund_name_em 全市场列表较大（实测 12-24s），默认 12s 超时会被误掐断
            # 导致只能回退默认快照；这里单独放宽到 45s。
            #
            # ETF 名录**不能**和这两个大请求并发取：三者都是东方财富上游，
            # 同时发起会互相拖慢（实测 fund_etf_fund_daily_em 单独 1.55s、
            # 并发时 20.58s，被拖慢 13 倍），而它的超时是 30s —— 于是每次冷启动
            # 都稳定超时（实测 3/3 在 30.04s 被掐断），并被缓存成**空名录** 600 秒。
            # 空名录的后果是真实 ETF 被判为非 ETF：K 线返回空、类型被标成"股票型"。
            #
            # 实测串行与并发的总耗时几乎相同（21.5s vs 20.6s），并发没有收益，
            # 因此把名录挪到这两个请求之后再取，不再与它们争抢上游。
            with ThreadPoolExecutor(max_workers=2) as _ex:
                _f_list = _ex.submit(_call_akshare, ak.fund_name_em, timeout=45)
                _f_enrich = _ex.submit(_build_enrichment_lookup)
                df = _f_list.result()
                enrichment = _f_enrich.result()
            if df.empty:
                raise ValueError("fund_name_em returned an empty frame")
            # 名录在这里预取：`_is_etf_code()` 依赖它，若等到下面的逐行循环里
            # 首次调用，会在持 _FUND_LIST_LOCK 的情况下串行等一次网络。
            _etf_registry()

            df = df.drop_duplicates(subset=["基金代码"], keep="first")

            funds: list[FundSummary] = []
            for _, row in df.iterrows():
                code = str(row["基金代码"]).strip()
                name = str(row["基金简称"]).strip()
                raw_ftype = str(row["基金类型"]).strip()
                enriched = enrichment.get(code, {})
                # 场内 ETF 用真实名录覆盖类型，避免数据源把 ETF 与 LOF 都标成
                # "指数型-股票"而无法区分（实测 159915/161725/160632 三者同标签）。
                ftype = "ETF" if _is_etf_code(code) else _simplify_type(raw_ftype)

                funds.append(
                    FundSummary(
                        code=code,
                        name=name,
                        company=_extract_company(name),
                        type=ftype,
                        nav=(round(enriched["nav"], 4) if enriched.get("nav") is not None else None),
                        nav_date=enriched.get("nav_date"),
                        nav_status=enriched.get("nav_status"),
                        change_pct=(round(enriched["change_pct"], 2) if enriched.get("change_pct") is not None else None),
                        one_year_return=(round(enriched["one_year_return"], 4) if enriched.get("one_year_return") is not None else None),
                        # 列表级没有真实波动率可用于推导等级：返回 None，而不是
                        # 按基金类型查表猜一个等级。
                        risk_level=None,
                        size="-",
                        heat=None,
                    )
                )
            if not funds:
                raise ValueError("fund_name_em yielded no funds after parsing")
            funds = FundRoster(funds, source="live", as_of=time.time())
            _set_cache("fund_list", funds, _LIST_TTL_SECONDS)
            _write_fund_list_disk_cache(funds)
            enriched_count = sum(1 for f in funds if f.nav is not None and f.nav > 0)
            logger.info("Fund list loaded: %d total, %d enriched with real data", len(funds), enriched_count)
            return funds
        except Exception as exc:
            logger.warning("akshare fund_name_em failed: %s", exc)
            # 有真实快照时沿用落盘兜底 TTL，完全无数据时仅短暂退避。
            disk_funds = _read_fund_list_disk_cache()
            if not disk_funds:
                logger.warning("No fund list disk cache available; returning empty list")
            ttl = _DISK_CACHE_TTL_SECONDS if disk_funds else _EMPTY_RESULT_TTL
            _set_cache("fund_list", disk_funds, ttl)
            return disk_funds


def _simplify_type(raw: str) -> str:
    """把 akshare 的基金类型归一化为前端展示类型。
    检查顺序很重要：ETF联接必须在ETF之前检查，否则会被误判为ETF。
    """
    if "货币" in raw:
        return "货币型"
    if "债券" in raw:
        return "债券型"
    if "ETF联接" in raw or "ETF 联接" in raw:
        return "ETF联接"
    if "联接" in raw or "LOF" in raw:
        return "ETF联接"
    if "ETF" in raw:
        return "ETF"
    if "混合" in raw:
        return "混合型"
    if "股票" in raw:
        return "股票型"
    # Preserve an unrecognised source type instead of silently relabelling it
    # as a different fund category.
    return raw or "未知"


# -----------------------------------------------------------------------------
# ETF registry：场内 ETF 的权威名录（身份 + 真实净值 + 市价 + 折价率）
# -----------------------------------------------------------------------------

_ETF_REGISTRY_TTL = 86400  # 场内 ETF 名录一天变一次
_ETF_NAV_COLUMN_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-(单位净值|累计净值)$")


def _optional_percent(value: Any) -> float | None:
    """解析带 `%` 的字符串字段（如 '-0.06%'），返回百分数（-0.06）。

    本项目约定 `*_pct` 字段本身就是百分数（前端 formatPercentValue 直接追加
    `%`），所以这里剥掉符号后原样返回，不再除以 100。

    必须单独处理：`fund_etf_fund_daily_em()` 的所有列都是字符串，
    `折价率` 形如 '-0.06%'，直接 float() 会失败并被静默丢成 None。
    """
    if value is None:
        return None
    text = str(value).strip().replace("%", "").replace(",", "")
    if not text or text in ("nan", "<NA>", "None", "-", "--"):
        return None
    return _optional_float(text)


def _etf_registry() -> dict[str, dict[str, Any]]:
    """场内 ETF 权威名录：code -> 真实净值 / 市价 / 折价率。

    来源 `ak.fund_etf_fund_daily_em()`（实测 1,660 只，类型全部为"指数型-*"）。
    净值列名带日期前缀，形如 `2026-09-18-单位净值`，取最新一天。

    这是"某只基金是不是场内 ETF"的唯一真源。两种看起来可行的替代方案都实测失败：
      1. 代码前缀：519066（汇添富蓝筹稳健，场外混合型）以 51 开头，
         162411/160632/161725（LOF）以 16 开头，全部被误判成 ETF。
      2. `基金类型` 字段：159915（真 ETF）与 161725/160632（LOF）在
         fund_name_em 里都是"指数型-股票"，无法区分。

    `市价` 与 `折价率` 单独存放，不与净值混用：ETF 二级市场价格会相对净值
    折溢价（510300 实测 市价 4.5820 / 单位净值 4.5793 / 折价率 -0.06%）。
    """
    cache_key = "etf_registry"
    cached = _get_cached_mapping(cache_key)
    if cached is not None:
        return cached

    registry: dict[str, dict[str, Any]] = {}
    try:
        df = _call_akshare(ak.fund_etf_fund_daily_em, timeout=30)
        if df is None or df.empty or "基金代码" not in df.columns:
            raise ValueError("fund_etf_fund_daily_em returned no usable rows")

        dated: dict[str, dict[str, str]] = {}
        for column in df.columns:
            match = _ETF_NAV_COLUMN_RE.match(str(column))
            if match:
                dated.setdefault(match.group(1), {})[match.group(2)] = str(column)
        if not dated:
            raise ValueError("no date-prefixed NAV columns in fund_etf_fund_daily_em")
        latest_date = max(dated)
        unit_col = dated[latest_date].get("单位净值")
        cumulative_col = dated[latest_date].get("累计净值")

        for _, row in df.iterrows():
            code = _clean_lookup_key(row.get("基金代码", ""))
            if not code:
                continue
            registry[code] = {
                "name": str(row.get("基金简称", "")).strip(),
                "type": str(row.get("类型", "")).strip(),
                "nav_date": latest_date,
                "unit_nav": _optional_nav(row.get(unit_col)) if unit_col else None,
                "cumulative_nav": _optional_nav(row.get(cumulative_col)) if cumulative_col else None,
                "market_price": _optional_float(row.get("市价")),
                # 折价率源数据是 '-0.06%' 这样的字符串，必须按百分数解析；
                # 用 _optional_float 会静默变成 None，把真实的折溢价信息丢掉。
                "discount_rate": _optional_percent(row.get("折价率")),
            }
        if not registry:
            raise ValueError("fund_etf_fund_daily_em returned no usable fund codes")
        logger.info("ETF registry loaded: %d funds @ %s", len(registry), latest_date)
    except Exception as exc:
        logger.warning("ETF registry unavailable: %s", exc)
        registry = {}
    return _cache_mapping_result(cache_key, registry, ttl=_ETF_REGISTRY_TTL)


def _is_etf_code(code: str) -> bool | None:
    """按**真实场内 ETF 名录**判定，不用代码前缀猜测。

    名录（含上次成功快照）非空时，命中返回 True，未命中返回 False。
    名录不可用且没有成功快照时返回 None，表示身份未知。None 在布尔上下文
    中为假，调用方可走场外净值等保守降级路径，但不得据此断言该基金不是 ETF。
    """
    registry = _etf_registry()
    return str(code).strip() in registry if registry else None


# 年化波动率 → 风险等级。
# **这是项目内部口径，不是监管评级、也不是综合评分**：唯一输入是真实计算出
# 来的年化波动率（`returns.std() * sqrt(252)`，收益序列为累计净值口径）。
# 不做基金类型查表，不产出 0-100 分数，缺失波动率时返回 None。
_VOLATILITY_LEVEL_BANDS: tuple[tuple[float, str], ...] = (
    (0.05, "低"),
    (0.12, "中低"),
    (0.18, "中"),
    (0.25, "中高"),
)


def risk_level_from_volatility(volatility: float | None) -> str | None:
    """由**真实年化波动率**推导风险等级；波动率不可用时返回 None（不猜）。

    说明：分档阈值是本项目自行约定的口径，必须与波动率一同展示，供使用者
    自行判断；它不代表任何监管或第三方评级。
    """
    if volatility is None or not math.isfinite(volatility):
        # nan/inf 不是“极高波动”：全部比较为 False 时旧实现会落到默认“高”，
        # 把算不出来的波动率伪装成最高风险等级。不可用就返 None（不猜）。
        return None
    for upper, level in _VOLATILITY_LEVEL_BANDS:
        if volatility < upper:
            return level
    return "高"


# -----------------------------------------------------------------------------
# Net value history
# -----------------------------------------------------------------------------


_NAV_COLUMNS = ["净值日期", "单位净值", "累计净值", "日增长率"]

# ---------------------------------------------------------------------------
# 最近一次净值取数的结局：让“无数据”与“瞬时失败”在服务层可区分
# ---------------------------------------------------------------------------
# `_fetch_nav_history` 对外保持旧契约（失败返空帧，不改任何接口行为），
# 但调用方此前分不清“该基金无数据”与“上游瞬时失败、值得重试”——
# 2026-10-25 夜的取数抖动（首拉失败、重试成功）就被这个盲区吞掉了。
# 这里以模块级单值记录最近一次取数的结局，服务层可据此诊断/决定重试：
#   ok     —— 取到可用净值行；
#   empty  —— 上游正常返回，但无可用行（无数据/全为脏行被丢弃）；
#   failed —— 异常（超时/网络/列名变化），reason 带异常类型与消息。
_last_nav_fetch: dict[str, Any] = {"code": None, "status": "unknown", "reason": None}
# 按代码分别记账：并发取多只基金时，单值记录会被后完成者覆盖，
# 先完成者的调用方再查状态只能得到 unknown（或误读他人的结局）。
# 有界保留最近 512 只，防无界增长；_last_nav_fetch 保留为
# "最近一次"兼容视图，与按代码记录同锁更新。
_nav_fetch_by_code: OrderedDict[str, dict[str, Any]] = OrderedDict()
_NAV_FETCH_LOCK = Lock()
_NAV_FETCH_MAX_CODES = 512


def last_nav_fetch_status(code: str | None = None) -> dict[str, Any]:
    """`_fetch_nav_history` 的结局（ok/empty/failed/unknown）。

    传入 code 时返回该基金最近一次取数的状态（并发取其他基金
    不会串扰）；从未取过返回 unknown，不把别的基金的失败安到
    这只头上。不传 code 时返回全局最近一次。
    """
    with _NAV_FETCH_LOCK:
        if code is None:
            return dict(_last_nav_fetch)
        entry = _nav_fetch_by_code.get(code)
        if entry is None:
            return {"code": code, "status": "unknown", "reason": None}
        return dict(entry)


def _record_nav_fetch(code: str, status: str, reason: str | None = None) -> None:
    entry = {"code": code, "status": status, "reason": reason}
    with _NAV_FETCH_LOCK:
        _last_nav_fetch.update(entry)
        _nav_fetch_by_code[code] = entry
        _nav_fetch_by_code.move_to_end(code)
        while len(_nav_fetch_by_code) > _NAV_FETCH_MAX_CODES:
            _nav_fetch_by_code.popitem(last=False)


_NAV_PUBLISH_LOCK = Lock()


def _cache_empty_nav(
    code: str, cache_key: str, empty: pd.DataFrame, status: str, reason: str | None
) -> pd.DataFrame:
    """空/失败结果短缓存，但不得覆盖并发请求刚取得的有效净值。

    检查与写入必须与成功发布共用同一把锁：无锁时空结果线程可能
    先检查（无缓存）、成功线程随后写入、空结果再写入覆盖成功。
    """
    with _NAV_PUBLISH_LOCK:
        cached = _get_cache(cache_key)
        if cached is not None and not cached.empty:
            _record_nav_fetch(code, "ok")
            return cached
        _record_nav_fetch(code, status, reason)
        _set_cache(cache_key, empty, ttl=_EMPTY_RESULT_TTL)
        return empty


def _fetch_nav_history(code: str) -> pd.DataFrame:
    """获取场外基金历史净值 DataFrame，列：净值日期、单位净值、累计净值、日增长率。

    **必须同时取到累计净值**：单位净值在除息日被扣减分红，用它计算收益会把
    "分红"误算成"亏损"。实测 161725 用单位净值算出的累计收益是 -47%，
    用累计净值是 +124%（最大回撤 -69.88% vs -36.01%）。000001 差 257pp、
    519066 差 133pp —— 且 110022/000961 差 0，抽查时看不出问题。

    累计净值缺失的行直接丢弃并记录条数：不做任何替代，也不静默回退到单位净值。
    净值 <= 0 的行同样丢弃并记录条数：基金净值不可能是零或负数，这类行只能是
    上游脏数据；放行会让下游除法产生 inf/无意义收益（此前只有回测引擎在消费端
    单独过滤非正值，详情页的风险指标计算完全没有这道防线，属于入口与消费端
    防御不一致）。取不到时返回空的同结构 DataFrame —— 不生成任何替代净值序列。

    返回值本身不区分“无数据”与“瞬时失败”（旧契约），但每次取数的结局会
    记入 `last_nav_fetch_status()`：ok / empty / failed（带原因），供调用方
    在服务层区分这两种空——该区分方式的理由见该函数的定义处注释。
    """
    cache_key = f"nav:{code}"
    cached = _get_cache(cache_key)
    if cached is not None:
        # 其他基金的抓取可能已经覆盖最近一次状态，命中缓存时同步恢复。
        if cached.empty:
            reason = cached.attrs.get("_nav_fetch_error")
            _record_nav_fetch(code, "failed" if reason is not None else "empty", reason)
        else:
            _record_nav_fetch(code, "ok")
        return cached

    try:
        unit = _call_akshare(
            ak.fund_open_fund_info_em, symbol=code, indicator="单位净值走势", period="成立来",
            timeout=_NAV_HISTORY_TIMEOUT,
        )
        unit = unit.dropna(subset=["净值日期", "单位净值"])
        unit["净值日期"] = pd.to_datetime(unit["净值日期"])
        unit["单位净值"] = pd.to_numeric(unit["单位净值"], errors="coerce")
        unit = unit.dropna(subset=["单位净值"])
        nonpositive_unit = int((~(unit["单位净值"] > 0) | ~unit["单位净值"].map(math.isfinite)).sum())
        if nonpositive_unit:
            logger.warning(
                "nav history %s: dropping %d rows with non-positive/non-finite unit NAV",
                code, nonpositive_unit,
            )
            unit = unit[(unit["单位净值"] > 0) & unit["单位净值"].map(math.isfinite)]
        # 与累计净值侧对齐：单位净值侧也按日期去重（保留最后一行）。
        # 此前只有累计侧去重，上游若在单位侧返回重复日期，merge 会把
        # 同一天放大成多行，两侧去重口径必须一致。
        unit = unit.drop_duplicates(subset=["净值日期"], keep="last")

        cumulative = _call_akshare(
            ak.fund_open_fund_info_em, symbol=code, indicator="累计净值走势", period="成立来",
            timeout=_NAV_HISTORY_TIMEOUT,
        )
        cumulative = cumulative.dropna(subset=["净值日期", "累计净值"])
        cumulative["净值日期"] = pd.to_datetime(cumulative["净值日期"])
        cumulative["累计净值"] = pd.to_numeric(cumulative["累计净值"], errors="coerce")
        cumulative = cumulative.dropna(subset=["累计净值"])
        nonpositive_cum = int((~(cumulative["累计净值"] > 0) | ~cumulative["累计净值"].map(math.isfinite)).sum())
        if nonpositive_cum:
            logger.warning(
                "nav history %s: dropping %d rows with non-positive/non-finite cumulative NAV",
                code, nonpositive_cum,
            )
            cumulative = cumulative[(cumulative["累计净值"] > 0) & cumulative["累计净值"].map(math.isfinite)]
        cumulative = cumulative.drop_duplicates(subset=["净值日期"], keep="last")

        df = unit.merge(cumulative[["净值日期", "累计净值"]], on="净值日期", how="left")
        missing = int(df["累计净值"].isna().sum())
        if missing:
            logger.warning(
                "nav history %s: dropping %d/%d rows without cumulative NAV",
                code, missing, len(df),
            )
        df = df.dropna(subset=["累计净值"])
        df = df.sort_values("净值日期").reset_index(drop=True)
        df = df[_NAV_COLUMNS]
        if df.empty:
            return _cache_empty_nav(code, cache_key, df, "empty", None)
        with _NAV_PUBLISH_LOCK, _PROVENANCE_LOCK:
            _record_nav_fetch(code, "ok")
            _set_cache(cache_key, df, ttl=3600)
            _record_provenance(cache_key, _NAV_SOURCE)
        return df
    except Exception as exc:
        logger.warning("nav history fetch failed for %s: %s", code, exc)
        reason = f"{type(exc).__name__}: {exc}"
        df = pd.DataFrame(columns=_NAV_COLUMNS)
        df.attrs["_nav_fetch_error"] = reason
        return _cache_empty_nav(code, cache_key, df, "failed", reason)


# 相邻有效净值间隔超过此自然日数，收益是多日累计而非单日：
# 周末 3 天、短假 4 天；更长（长假或数据缺失）不计入日收益
# 样本年化。代价是春节长假后首个收益也被排除——宁可少一个
# 观测，不混口径（与 analysis_service.statistics_audit 一致）。
MAX_DAILY_GAP_DAYS = 4


def _is_additive_cum_nav(unit: pd.Series, cum: pd.Series) -> bool:
    """累计净值是否为加法口径（单位净值 + 累计每份分红）。

    东财两种口径并存（2026-12-12 实测）：
    - 场外/LOF（161725、000001）：累计净值 = 单位净值 + 累计分红，
      差值 D = 累计-单位 >= 0 且单调不减（只在分红日跳升）；
      日收益 = Δ累计 / 上一单位，与官方日增长率逐日吻合
      （中位误差约 0），累计比值中位误差 0.33-0.39 个百分点。
    - ETF（510300）：累计净值是份额折算调整后的复权尺度
      （累计 1.834 < 单位 4.064，D 为负且随净值涨跌），
      日收益 = 累计比值 - 1，加法公式完全对不上。
    调用方能确定 ETF 身份时应显式传 is_etf；本判定只作身份
    未知时的兜底，依据是 D 的可观测结构，不是代码前缀猜测。
    """
    valid = unit.notna() & cum.notna() & (unit > 0) & (cum > 0)
    if valid.sum() < 2:
        return False
    diff = (cum - unit)[valid]
    # 净值 4 位小数舍入使 D 日差最多约 ±0.0001，容差取 0.001。
    return bool((diff >= -0.001).all() and (diff.diff().dropna() >= -0.001).all())


def total_return_series(
    df: pd.DataFrame, is_etf: bool | None = None
) -> pd.Series:
    """返回一切收益/风险计算必须使用的「总收益指数」序列。

    口径（证监会《证券投资基金信息披露编报规则》第 1 号第八条）：
    净值增长率按分红分段连乘——等价于日收益
    r_t = (单位净值_t + 当日每份分红) / 单位净值_{t-1} - 1 逐日
    复利，即分红再投资的总回报。直接用累计净值比值是错的：
    场外累计净值是加法口径（单位 + 累计分红），比值把历史分红
    塞进分母，收益系统性向零压缩。实测 000001 成立来累计比值
    +261%，分红再投资口径 +577%；161725 比值 +134%、再投资
    +154%（2026-12-12 东财数据）。样本：期初单位 1.0/累计 2.0、
    期末单位 1.1/累计 2.1，真实 +10%，比值只给 +5%。

    实现分两路，指数锚定首个有效累计净值（保持量级、比值即收益）：
    - 加法口径（场外/LOF）：r_t = Δ累计净值_t / 单位净值_{t-1}
      （Δ累计 = 单位变化 + 当日分红），逐日连乘成指数。
    - 复权口径（ETF，累计已含折算调整）：累计净值本身即指数，
      原样返回。510300 份额折算日单位净值跳空、累计比值与官方
      日增长率一致，加法公式在该尺度下无意义。
    is_etf 由调用方按真实名录传入；None 时按累计-单位差值的
    结构判定（见 _is_additive_cum_nav）。无单位净值列时无法做
    加法修正，只能返回累计净值本身（旧帧/合成帧兼容）。

    **不接受市价帧**（含 close 但没有累计净值）：二级市场成交价
    不是基金净值，两者会相对折溢价。让它们互相顶替，就是把
    "市场价"包装成"基金收益"。

    返回 Series 与 df 同索引；按净值日期升序连乘后映射回原序。
    无效行（累计/单位缺失或非正）指数为 NaN，下一个有效行与
    上一个有效行衔接（跨缺口收益由 daily_returns 负责剔除）。
    """
    if df is None or df.empty:
        raise ValueError("净值数据为空，无法确定收益基准")
    if "累计净值" not in df.columns:
        raise ValueError(
            "缺少累计净值列，无法计算总收益"
            "（不能用单位净值或二级市场市价替代：除息日/份额折算会被误算为盈亏）"
        )
    cum = pd.to_numeric(df["累计净值"], errors="coerce")
    if cum.notna().sum() < 2:
        raise ValueError("累计净值数据不足，无法计算总收益")
    if "单位净值" not in df.columns:
        return cum
    unit = pd.to_numeric(df["单位净值"], errors="coerce")
    additive = (not is_etf) if is_etf is not None else _is_additive_cum_nav(unit, cum)
    if not additive:
        return cum

    work = pd.DataFrame({"cum": cum, "unit": unit}, index=df.index)
    if "净值日期" in df.columns:
        dates = pd.to_datetime(df["净值日期"], errors="coerce")
        order = dates.sort_values(kind="stable").index
        work = work.loc[order]
    index_values: list[float] = []
    last_cum: float | None = None
    last_unit: float | None = None
    level: float | None = None
    for cum_value, unit_value in work.itertuples(index=False):
        valid = (
            math.isfinite(cum_value) and cum_value > 0
            and math.isfinite(unit_value) and unit_value > 0
        )
        if not valid:
            index_values.append(float("nan"))
            continue
        if level is None:
            level = float(cum_value)
        else:
            # r = Δ累计 / 上一单位净值；1+r <= 0 说明数据自相
            # 矛盾，指数如实变非正，下游守卫会拒绝出指标。
            level = level * (1.0 + (cum_value - last_cum) / last_unit)
        index_values.append(level)
        last_cum, last_unit = float(cum_value), float(unit_value)
    result = pd.Series(index_values, index=work.index, dtype=float)
    return result.reindex(df.index)


def multi_day_gap_mask(dates: pd.Series) -> pd.Series:
    """相邻观测之间是否存在缺失的交易日（多日收益标记）。

    优先用已加载的交易日历精确判断：长假期（如春节 11 天）后
    首个收益是合法的单交易日步进，应保留；周五到下周二若周一
    是交易日却缺净值，间隔只有 4 天也是多日收益，应剔除。
    只用缓存中的日历（不为此触发取数）；日历未加载或日期落在
    覆盖外时退回自然日间隔 > MAX_DAILY_GAP_DAYS 的保守规则。
    """
    parsed = pd.to_datetime(dates, errors="coerce")
    gaps = parsed.diff().dt.days
    mask = gaps > MAX_DAILY_GAP_DAYS
    calendar = _get_cache("trade_calendar") or []
    if not calendar or len(parsed) < 2:
        return mask.fillna(False)
    ordinals = [day.toordinal() for day in calendar]
    result = mask.copy()
    values = list(parsed)
    for position in range(1, len(values)):
        previous, current = values[position - 1], values[position]
        if pd.isna(previous) or pd.isna(current):
            continue
        previous_day, current_day = previous.date(), current.date()
        if previous_day < calendar[0] or current_day > calendar[-1]:
            continue  # 覆盖外：保留自然日保守规则
        # (previous, current) 之间缺失的交易日个数。
        missing = (
            bisect.bisect_left(ordinals, current_day.toordinal())
            - bisect.bisect_right(ordinals, previous_day.toordinal())
        )
        result.iloc[position] = missing > 0
    return result.fillna(False)


def daily_returns(
    basis: pd.Series, dates: pd.Series | pd.DatetimeIndex | None = None
) -> pd.Series:
    """总收益指数的单日收益样本，跨缺口的多日收益剔除。

    累计净值缺失行在入口被删除后，相邻行可能是相隔多日的观测：
    其收益是多日累计，当单日样本按 √252 年化会虚增波动率。
    样本：每日恒 +1%、中间缺 5 个交易日合并为一步 +5.1%，
    不剔除时年化波动率算出 19.5%（真实为 0）。
    缺口判定见 multi_day_gap_mask（交易日历区分长假期与缺失）；
    无日期信息时无法判断缺口，按相邻观测处理。
    """
    values = pd.to_numeric(basis, errors="coerce").astype(float)
    returns = values.pct_change(fill_method=None)
    if dates is not None:
        parsed = pd.Series(list(dates), index=values.index)
        returns = returns.mask(multi_day_gap_mask(parsed))
    return returns.dropna()


def _etf_sina_symbol(code: str) -> str:
    """510300 → sh510300, 159915 → sz159915

    这里用前缀只是为了拼交易所前缀（新浪接口需要 sh/sz），**不用于判定
    "是不是 ETF"** —— 那个判断由 `_is_etf_code()` 查真实名录完成。拼错前缀
    最多导致该数据源取不到数据，不会让别的品种冒充 ETF。
    """
    code = code.strip()
    if code.startswith(("51", "56", "58")):
        return f"sh{code}"
    if code.startswith(("15", "16")):
        return f"sz{code}"
    return f"sh{code}"  # 默认上海


# 场内 ETF 的**二级市场行情**列表：只有成交价与成交量，没有任何净值字段。
_ETF_PRICE_COLUMNS = ["净值日期", "open", "high", "low", "close", "volume", "turnover"]


def _fetch_etf_price_history(code: str, days: int = 730) -> pd.DataFrame:
    """获取场内 ETF 的**二级市场行情**（OHLCV）。

    这里返回的是市场成交价，**不是基金净值**。两者是不同的东西：ETF 会相对
    净值折溢价（510300 实测 市价 4.5820 / 单位净值 4.5793 / 折价率 -0.06%）。
    因此本函数**绝不写入 `单位净值` 列**：一旦写入，下游就会把市场价当成基金
    净值去算收益、波动率、最大回撤。

    基金净值一律由 `_fetch_nav_history()` 提供（实测它对 ETF 同样返回真实净值）。

    复权口径：新浪源返回不复权行情，因此东方财富备用源固定用 `adjust=""`
    （不复权）。原实现备用源用 `qfq`（前复权），会让主备源切换时同一天的
    收盘价含义不同、序列基准跳变；而且前复权用到未来分红信息，本身也不该
    出现在"历史成交价"里。

    取不到时返回空的同结构 DataFrame —— 不生成任何替代行情。
    """
    cache_key = f"etfprice:{code}:{days}"
    cached = _get_cache(cache_key)
    if cached is not None:
        return cached

    empty_df = pd.DataFrame(columns=_ETF_PRICE_COLUMNS)

    # ── 方案1: 新浪数据源（稳定，返回 date/open/high/low/close/volume/amount）──
    try:
        sina_sym = _etf_sina_symbol(code)
        df = _call_akshare(ak.fund_etf_hist_sina, symbol=sina_sym)
        if not df.empty and "date" in df.columns:
            df = df.rename(columns={
                "date": "净值日期",
                "amount": "turnover",
            })
            for column in ("open", "high", "low", "close", "volume", "turnover"):
                if column in df.columns:
                    df[column] = pd.to_numeric(df[column], errors="coerce")
            df["净值日期"] = pd.to_datetime(df["净值日期"])
            df = df.dropna(subset=["净值日期", "open", "high", "low", "close"])
            df = df[df["净值日期"] >= datetime.now() - timedelta(days=days)]
            df = df.sort_values("净值日期").reset_index(drop=True)
            if not df.empty:
                df = df[[c for c in _ETF_PRICE_COLUMNS if c in df.columns]]
                _set_cache(cache_key, df, ttl=7200)  # 2 小时
                return df
    except Exception as exc:
        logger.warning("sina etf price history failed for %s: %s", code, exc)

    # ── 方案2: 东方财富数据源（备用，同样不复权）──
    try:
        end = datetime.now()
        start = end - timedelta(days=days)
        df = _call_akshare(
            ak.fund_etf_hist_em,
            symbol=code,
            period="daily",
            start_date=start.strftime("%Y%m%d"),
            end_date=end.strftime("%Y%m%d"),
            adjust="",  # 不复权：与新浪源口径一致，且不使用未来分红信息
        )
        if df is None or df.empty:
            return empty_df
        df = df.rename(columns={
            "日期": "净值日期",
            "开盘": "open",
            "收盘": "close",
            "最高": "high",
            "最低": "low",
            "成交量": "volume",
            "成交额": "turnover",
        })
        for column in ("open", "high", "low", "close", "volume", "turnover"):
            if column in df.columns:
                df[column] = pd.to_numeric(df[column], errors="coerce")
        df["净值日期"] = pd.to_datetime(df["净值日期"])
        df = df.dropna(subset=["净值日期", "open", "high", "low", "close"])
        df = df.sort_values("净值日期").reset_index(drop=True)
        df = df[[c for c in _ETF_PRICE_COLUMNS if c in df.columns]]
        _set_cache(cache_key, df, ttl=7200)  # 2 小时
        return df
    except Exception as exc:
        logger.warning("eastmoney etf price history failed for %s: %s", code, exc)
        return empty_df


# -----------------------------------------------------------------------------
# Detail enrichment
# -----------------------------------------------------------------------------

# 常见基金公司简称 → 全称映射（从基金名称前缀提取公司名）
_FUND_COMPANY_PREFIXES: list[tuple[str, str]] = [
    ("易方达", "易方达基金"),
    ("华夏", "华夏基金"),
    ("南方", "南方基金"),
    ("嘉实", "嘉实基金"),
    ("博时", "博时基金"),
    ("广发", "广发基金"),
    ("富国", "富国基金"),
    ("招商", "招商基金"),
    ("天弘", "天弘基金"),
    ("工银瑞信", "工银瑞信基金"),
    ("华安", "华安基金"),
    ("华泰柏瑞", "华泰柏瑞基金"),
    ("国泰", "国泰基金"),
    ("中欧", "中欧基金"),
    ("景顺长城", "景顺长城基金"),
    ("鹏华", "鹏华基金"),
    ("汇添富", "汇添富基金"),
    ("兴证全球", "兴证全球基金"),
    ("交银施罗德", "交银施罗德基金"),
    ("银华", "银华基金"),
    ("万家", "万家基金"),
    ("前海开源", "前海开源基金"),
    ("建信", "建信基金"),
    ("农银汇理", "农银汇理基金"),
    ("民生加银", "民生加银基金"),
    ("长城", "长城基金"),
    ("国投瑞银", "国投瑞银基金"),
    ("中信保诚", "中信保诚基金"),
    ("申万菱信", "申万菱信基金"),
    ("信达澳亚", "信达澳亚基金"),
    ("中银", "中银基金"),
    ("中海", "中海基金"),
    ("上投摩根", "上投摩根基金"),
]


def _extract_company(name: str) -> str:
    """从基金名称中尝试提取基金公司。"""
    for prefix, full_name in _FUND_COMPANY_PREFIXES:
        if name.startswith(prefix):
            return full_name
    return "-"


def _fetch_basic_info(code: str) -> dict[str, str]:
    """从 akshare 获取基金基本信息（规模、成立日期、基金经理等）。

    优先使用东方财富 fund_individual_info_em（更稳定），
    失败时回退到雪球 fund_individual_basic_info_xq。
    """
    cache_key = f"basic:{code}"
    cached = _get_cached_mapping(cache_key)
    if cached is not None:
        return cached

    info: dict[str, str] = {}

    # 方案1: 东方财富数据源（列名更规范，无中文编码问题）
    try:
        df = _call_akshare(ak.fund_individual_info_em, symbol=code, timeout=5)
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                key = _clean_lookup_key(row.get("item", row.iloc[0]))
                if key:
                    info[key] = str(row.get("value", row.iloc[1])).strip()
    except Exception:
        info = {}
    if info:
        with _PROVENANCE_LOCK:
            _record_provenance(cache_key, _BASIC_SOURCE_EM)
            return _cache_mapping_result(cache_key, info)

    # 方案2: 雪球数据源（备用）
    try:
        df = _call_akshare(ak.fund_individual_basic_info_xq, symbol=code, timeout=5)
        if df is not None:
            for _, row in df.iterrows():
                key = _clean_lookup_key(row.get("item", ""))
                if key:
                    info[key] = str(row.get("value", "")).strip()
    except Exception:
        info = {}

    if info:
        with _PROVENANCE_LOCK:
            _record_provenance(cache_key, _BASIC_SOURCE_XQ)
            return _cache_mapping_result(cache_key, info)
    return _cache_mapping_result(cache_key, info)


def _parse_size(size_str: str) -> str:
    if not size_str or size_str in ("nan", "<NA>", "None"):
        return "-"
    return size_str


def _parse_date(date_str: str) -> str:
    if not date_str or date_str in ("nan", "<NA>", "None"):
        return ""
    return date_str[:10]


def _returns_from_nav(
    nav_df: pd.DataFrame, is_etf: bool | None = None
) -> FundReturns:
    """基于净值序列计算日/周/月/年收益。

    收益一律以 **总收益指数** 为基准（见 `total_return_series`）：
    单位净值在除息日下跌，用它计算会把分红记成亏损；累计净值
    比值又把历史分红塞进分母系统性压缩收益。

    净值点不足 2 个时没有可比较的前值，拒绝计算 —— 不返回 0 冒充收益。
    """
    if len(nav_df) < 2:
        raise ValueError("净值数据不足，无法计算收益")

    basis = total_return_series(nav_df, is_etf=is_etf)
    dates = nav_df["净值日期"]
    latest = float(basis.iloc[-1])

    def _pct_for_days(days: int) -> tuple[float | None, Any]:
        """区间收益与起点观测的原始日期值（供计算依据披露实际起止日）。

        全程按位置取值：索引标签可能重复，按标签回查日期会取到多行。
        """
        target = dates.iloc[-1] - timedelta(days=days)
        positions = [
            index for index, keep in enumerate((dates <= target).tolist()) if keep
        ]
        if not positions:
            return None, None
        position = positions[-1]
        past_nav = _optional_float(basis.iloc[position])
        if not past_nav or past_nav <= 0:
            return None, None
        return (latest - past_nav) / past_nav, dates.iloc[position]

    previous = _optional_float(basis.iloc[-2])
    if (
        previous is None or previous <= 0
        or not math.isfinite(latest) or latest <= 0
    ):
        raise ValueError("净值数据包含无效值，无法计算收益")
    daily = (latest - previous) / previous
    weekly, _ = _pct_for_days(7)
    monthly, _ = _pct_for_days(30)
    yearly, yearly_start = _pct_for_days(365)
    # 起止观测日只在 yearly 真算出来时披露；日期无法解析则为 None（未知），
    # 不用目标日（最新日 - 365 天）冒充实际观测日。
    yearly_start_date = _to_date(yearly_start) if yearly is not None else None
    yearly_end_date = _to_date(dates.iloc[-1]) if yearly is not None else None

    return FundReturns(
        daily=daily,
        weekly=weekly,
        monthly=monthly,
        yearly=yearly,
        yearly_start_date=yearly_start_date.isoformat() if yearly_start_date else None,
        yearly_end_date=yearly_end_date.isoformat() if yearly_end_date else None,
    )


def _evidence_date(dates: Any, index: int | None) -> str | None:
    """计算依据用的观测日：无日期列/下标为空/无法解析一律 None（未知）。"""
    if dates is None or index is None:
        return None
    try:
        parsed = _to_date(dates.iloc[index])
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    return parsed.isoformat() if parsed else None


def _metrics_from_nav(
    nav_df: pd.DataFrame,
    ftype: str,
    is_etf: bool | None = None,
    *,
    use_precomputed_index: bool = False,
    extra_gap_positions: set[int] | None = None,
) -> FundMetrics:
    """基于净值序列计算风险指标。

    波动率/回撤/夏普同样以 **总收益指数** 为基准（见
    `total_return_series`）：单位净值的除息跳水会同时虚增波动率
    和最大回撤，累计净值比值则系统性压缩日收益。日收益样本
    剔除跨缺口的多日收益（见 `daily_returns`），不把缺失净值
    合并出的多日涨跌当单日样本年化；回撤仍看完整指数路径。

    净值点少于 3 个（即不足 2 个收益率样本）时统计量无定义，直接报错 ——
    绝不返回凭空设定的 volatility=0.02 / beta=0.5 / max_drawdown=0.0。

    累计净值必须全部有限且 > 0：脏序列（0/负值/NaN/inf）会产出最大回撤
    -2.0（回撤不可能低于 -100%）、波动率 nan 却标“高”等假指标。入口过滤
    （`_fetch_nav_history`）是第一道防线，本函数自己再设一道——任何绕过
    入口的调用都不得把脏数据算成看似正常的指标（条目 3 的 Bug A）。
    """
    if len(nav_df) < 3:
        raise ValueError("净值数据不足，无法计算风险指标")

    # use_precomputed_index：调用方已在完整历史上连乘好总收益指数
    # （如共同区间交集样本）。在切片上重算会因分红日被剔除而与
    # 预计算序列分叉，风险指标必须与收益/回撤事件用同一序列。
    basis = (
        nav_df["总收益指数"]
        if use_precomputed_index
        else total_return_series(nav_df, is_etf=is_etf)
    ).astype(float)
    nav = basis.values
    if not all(math.isfinite(value) and value > 0 for value in nav):
        raise ValueError("累计净值包含非正或非有限值，无法计算风险指标")
    dates = nav_df["净值日期"] if "净值日期" in nav_df.columns else None
    returns_series = daily_returns(basis, dates)
    if extra_gap_positions:
        # 调用方确知某些步进跨越了被剔除的观测日（如共同区间交集
        # 剔除分红日）：即使交易日历不可用，这步也是多日收益，
        # 不能当单日样本。下标为 nav_df 中的行位置。
        positions = [nav_df.index[i] for i in sorted(extra_gap_positions)
                     if 0 <= i < len(nav_df)]
        returns_series = returns_series.drop(index=positions, errors="ignore")
    returns = returns_series.values
    # 单日样本不足 2 个（净值稀疏或跨缺口剔除后）：波动率/夏普
    # 无定义，返回 None 而不是拿多日收益凑样本；回撤仍可计算。
    volatility = (
        float(returns.std() * (252**0.5)) if len(returns) >= 2 else None
    )
    if volatility is not None and not math.isfinite(volatility):
        volatility = None  # 极端指数比值溢出时如实不可用，不输出 inf

    # 最大回撤（同时记峰谷下标，供计算依据披露峰谷日期）。取舍与
    # comparison_service.drawdown_episodes 一致：触及前高即修复、峰顶
    # 平台取最后一天（>= 更新峰日），谷底并列保留首次（> 更新谷日）。
    peak = nav[0]
    peak_index = 0
    max_dd = 0.0
    max_dd_peak_index: int | None = None
    max_dd_trough_index: int | None = None
    for index, v in enumerate(nav):
        # 连乘浮点微差内触及前高即视为修复（与 drawdown_episodes
        # 同一 1e-9 相对容差），否则真实修复会被标成长期未修复。
        if v >= peak * (1 - 1e-9):
            peak = max(peak, v)
            peak_index = index
        dd = (peak - v) / peak
        if dd > max_dd:
            max_dd = dd
            max_dd_peak_index = peak_index
            max_dd_trough_index = index
    # 连乘浮点微差（与回撤事件同一 1e-9 容差）不算回撤：不披露峰谷日期，
    # 避免 max_drawdown 显示 -0.00% 却挂着一对峰谷日。
    if max_dd <= 1e-9:
        max_dd_peak_index = None
        max_dd_trough_index = None

    # 夏普：无风险利率按 2% 年化。
    # 注意 excess.std() == 0 时夏普无定义（分母为 0），必须返回 None ——
    # 之前返回 0.0 是"缺数据变成 0"，会把"算不出来"伪装成"风险调整后收益为 0"。
    risk_free_daily = 0.02 / 252
    excess = returns - risk_free_daily
    sharpe = (
        round(float(excess.mean() / excess.std() * (252**0.5)), 2)
        if len(returns) >= 2 and excess.std() > 0
        else None
    )

    return FundMetrics(
        max_drawdown=-max_dd,
        volatility=volatility,
        sharpe=sharpe,
        # 风险等级只由真实年化波动率推导（见 risk_level_from_volatility）。
        risk_level=risk_level_from_volatility(volatility),
        # risk_score 不存在可复现的数学定义（输入指标、权重、阈值均无依据），
        # 因此一律不可用。绝不为保留字段而编一个 0-100 的分数。
        # 真实风险信息由 volatility / max_drawdown / sharpe 承载。
        risk_score=None,
        alpha=None,
        beta=None,
        sortino=None,
        information_ratio=None,
        # 计算依据：与上面指标同一样本、同一次计算。无日期列或日期
        # 无法解析时为 None（前端显示未知），不用行号/当前日期补齐；
        # 无回撤时峰谷下标为 None，日期随之为 None。
        observations=len(nav_df),
        daily_return_samples=len(returns),
        data_start=_evidence_date(dates, 0),
        data_end=_evidence_date(dates, len(nav_df) - 1),
        max_drawdown_peak_date=_evidence_date(dates, max_dd_peak_index),
        max_drawdown_trough_date=_evidence_date(dates, max_dd_trough_index),
    )


# -----------------------------------------------------------------------------
# Real holdings & sectors (from quarterly reports)
# -----------------------------------------------------------------------------

_HOLDINGS_CACHE_TTL = 86400  # 24 小时（季报数据不常变）
_HOLDINGS_FAILURE_TTL = _EMPTY_RESULT_TTL  # 兼容旧测试，异常路径仍直接重试
_HOLDINGS_AS_OF: dict[str, str | None] = {}
_SECTORS_AS_OF: dict[str, str | None] = {}

# 天天基金返回的季度标签形如 "2026年2季度股票投资明细"；行业配置的截止时间是
# 日期字符串 "2026-06-30"。两种都要能解析成可比较的报告期。
_QUARTER_LABEL_RE = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*季度|(\d{4})\s*[Qq]\s*(\d)")


def _report_period_sort_key(label: Any) -> tuple[int, int]:
    """把报告期标签解析成可排序的 (年, 季)；无法解析时返回 (0, 0)。

    报告期是"这个数字属于哪个时点"的唯一依据。用 DataFrame 的行序当"最新"
    是错的：上游把多个季度放在同一个 frame 里，行序并不保证最新在前。
    """
    text = "" if label is None else str(label).strip()
    if not text:
        return (0, 0)

    match = _QUARTER_LABEL_RE.search(text)
    if match:
        year, quarter = (
            (match.group(1), match.group(2))
            if match.group(1) is not None
            else (match.group(3), match.group(4))
        )
        try:
            return (int(year), int(quarter))
        except (TypeError, ValueError):
            return (0, 0)

    parsed = pd.to_datetime(text, errors="coerce")
    if pd.notna(parsed):
        return (int(parsed.year), (int(parsed.month) - 1) // 3 + 1)
    return (0, 0)


def _latest_report_period(labels: "pd.Series", code: str, what: str) -> Any | None:
    """从一组报告期标签里取最新的一期；无法判定时返回 None（不猜）。"""
    candidates = [value for value in labels.dropna().unique().tolist() if str(value).strip()]
    if not candidates:
        return None
    latest = max(candidates, key=lambda value: (_report_period_sort_key(value), str(value)))
    if _report_period_sort_key(latest) == (0, 0):
        logger.warning(
            "%s %s: unparsable report periods %s; refusing to guess the newest one",
            what, code, candidates[:5],
        )
        return None
    return latest


_REPORT_PUBLISH_LOCK = Lock()


def _backoff_empty_report(cache_key: str) -> list[Any] | None:
    # 与发布共用同一把锁：回退取到的旧数据与报告期字典在同一时点
    # 对应，不会取到旧持仓却配上刚发布的新报告期。
    with _REPORT_PUBLISH_LOCK:
        _set_cache(f"{cache_key}:empty_backoff", True, _EMPTY_RESULT_TTL)
        return _get_last_good(cache_key) or None


def _report_as_of(
    cache_key: str, items: list[Any] | None, as_of_map: dict[str, str | None], code: str
) -> str | None:
    """仅当 items 仍是当前发布的那份数据时才返回其报告期。

    并发发布已替换数据时，旧 items 与字典里的新报告期不配对，
    宁可返回 None（报告期未知）也不张冠李戴。
    """
    if not items:
        return None
    with _REPORT_PUBLISH_LOCK:
        if _get_cache(cache_key) is items or _get_last_good(cache_key) is items:
            return as_of_map.get(code)
    return None


def _cache_nonempty_report(
    cache_key: str,
    items: list[TopHolding] | list[Sector],
    as_of: str,
    as_of_map: dict[str, str | None] | None = None,
    code: str | None = None,
    captured_at: datetime | None = None,
    source: str | None = None,
) -> None:
    with _REPORT_PUBLISH_LOCK, _PROVENANCE_LOCK:
        _set_last_good(cache_key, items)
        _set_cache(cache_key, items, _HOLDINGS_CACHE_TTL)
        _CACHE.pop(f"{cache_key}:empty_backoff", None)
        if as_of_map is not None and code is not None:
            as_of_map[code] = as_of
        if source:
            # 抓取时间与快照 captured_at 同一时刻（抓取开始）：
            # 实时登记与重启恢复后登记口径一致，不一个用开始、
            # 一个用结束冒充同一概念。
            _record_provenance(cache_key, source, fetched_at=captured_at)
    # 快照同时保存报告期，重启恢复后仍能披露数据所属时点。
    _persist_snapshot(
        cache_key,
        {
            "items": [item.model_dump(mode="json", by_alias=True) for item in items],
            "as_of": as_of,
        },
        captured_at=captured_at,
    )


def _fetch_real_holdings(code: str) -> list[TopHolding] | None:
    """获取基金最新报告期的前十大持仓，失败时回退上次成功快照或 None。

    上游 `fund_portfolio_hold_em(date="")` 会一次性返回最新年度内的**所有季度**，
    且行序不保证最新在前（实测 000001 的 frame 第一组是 "2026年1季度"，而
    "2026年2季度" 才是最新）。因此必须按报告期解析排序，不能取 iloc[0] ——
    否则页面展示的是过期一个季度的持仓（中际旭创 4.31% vs 实际 6.45%），
    并把 as_of 也标成旧季度。
    """
    cache_key = f"holdings:{code}"
    if _get_cache(f"{cache_key}:empty_backoff"):
        return _get_last_good(cache_key) or None
    cached = _get_cache(cache_key)
    if cached:
        return cached

    captured_at = datetime.now(timezone.utc)
    try:
        # 空日期让上游返回最新可用披露期；固定年份会把过期季报冒充当前持仓。
        df = _call_akshare(ak.fund_portfolio_hold_em, symbol=code, date="", timeout=_PORTFOLIO_TIMEOUT)
        if df.empty or not {"季度", "股票名称", "占净值比例"}.issubset(df.columns):
            return _backoff_empty_report(cache_key)

        latest_quarter = _latest_report_period(df["季度"], code, "holdings")
        if latest_quarter is None:
            return _backoff_empty_report(cache_key)

        qtr_df = df[df["季度"] == latest_quarter].head(10)

        holdings: list[TopHolding] = []
        for _, row in qtr_df.iterrows():
            name = str(row["股票名称"]).strip()
            if pd.isna(row["股票名称"]) or not name or name == "nan":
                continue
            raw_weight = _optional_float(row.get("占净值比例"))
            if raw_weight is None:
                # 缺失的权重不能变成 0：0% 权重等于"没有这只持仓"，
                # 会把一条真实持仓伪装成不存在。
                logger.warning(
                    "holdings %s %s: skipping %s with missing weight",
                    code, latest_quarter, row.get("股票名称"),
                )
                continue
            holdings.append(
                TopHolding(
                    name=name,
                    code=str(row.get("股票代码", "")).strip() if pd.notna(row.get("股票代码")) else None,
                    weight=raw_weight,
                    change_pct=None,  # 季报不含当日涨跌
                )
            )
        if not holdings:
            return _backoff_empty_report(cache_key)
        as_of = str(latest_quarter)
        _cache_nonempty_report(cache_key, holdings, as_of, _HOLDINGS_AS_OF, code, captured_at, source=_HOLDINGS_SOURCE)
        return holdings
    except Exception as exc:
        logger.warning("Real holdings fetch failed for %s: %s", code, exc)
        # 失败不再缓存空结果：有上次成功快照就先顶着（哪怕已过期），
        # 没有才如实返回空；下一次请求会直接重试上游。
        last_good = _get_last_good(cache_key)
        return last_good if last_good else None


def _fetch_real_sectors(code: str) -> list[Sector] | None:
    """获取基金最新报告期的行业配置，失败时回退上次成功快照或 None。

    上游 `fund_portfolio_industry_allocation_em(date="")` 同时返回多个报告期
    （实测 000001 返回 2026-06-30 与 2026-03-31 两期）。原实现遍历所有行并按
    行业名相加，等于把两个季度的权重叠加成一个从未存在过的配置：制造业
    72.78 + 61.14 = 133.92，再被整体缩放回 100% → 展示 87.8%。

    这里改为：先锁定最新报告期，只保留该期；权重原样输出，不猜测单位、
    不归一化。合计不足 100% 是真实的（未披露部分），必须如实呈现。
    """
    cache_key = f"sectors:{code}"
    if _get_cache(f"{cache_key}:empty_backoff"):
        return _get_last_good(cache_key) or None
    cached = _get_cache(cache_key)
    if cached:
        return cached

    captured_at = datetime.now(timezone.utc)
    try:
        df = _call_akshare(ak.fund_portfolio_industry_allocation_em, symbol=code, date="", timeout=_PORTFOLIO_TIMEOUT)
        if df.empty:
            return _backoff_empty_report(cache_key)

        # 列名检测：akshare 返回 序号/行业类别/占净值比例/市值/截止时间
        name_col = None
        for candidate in ("行业名称", "行业", "名称", "行业类别"):
            if candidate in df.columns:
                name_col = candidate
                break

        weight_col = None
        for candidate in ("占净值比例", "比例", "占比", "比例(%)"):
            if candidate in df.columns:
                weight_col = candidate
                break

        if name_col is None or weight_col is None:
            logger.warning("Sector columns not found for %s, available: %s", code, list(df.columns))
            return _backoff_empty_report(cache_key)

        as_of_col = next((c for c in ("截止时间", "季度", "报告期", "截止日期") if c in df.columns), None)
        if as_of_col is None:
            # 没有报告期就无法证明这些权重属于同一时点，不能拼成一张配置图。
            logger.warning("Sectors %s: no report-period column, available: %s", code, list(df.columns))
            return _backoff_empty_report(cache_key)

        latest_period = _latest_report_period(df[as_of_col], code, "sectors")
        if latest_period is None:
            return _backoff_empty_report(cache_key)

        period_df = df[df[as_of_col] == latest_period]

        colors = ["#171717", "#0071e3", "#6e6e73", "#00a550", "#ff9500",
                   "#ff3b30", "#af52de", "#34c759", "#5856d6", "#d1d1d6"]

        rows: list[tuple[str, float]] = []
        for _, row in period_df.iterrows():
            name = str(row[name_col]).strip()
            if pd.isna(row[name_col]) or not name or name == "nan":
                continue
            weight = _optional_float(row[weight_col])
            if weight is None:
                # 缺失权重不能当作 0%：那会让一个真实存在的行业从图上消失。
                logger.warning(
                    "sectors %s %s: skipping %s with missing weight",
                    code, latest_period, name,
                )
                continue
            if weight <= 0:
                continue
            rows.append((name, weight))

        # 同一报告期内若出现同名行业（层级重复），只保留权重最高的那条并记录，
        # 不做相加 —— 相加会造出一个数据源从未披露过的数字。
        rows.sort(key=lambda item: item[1], reverse=True)
        deduped: list[tuple[str, float]] = []
        seen: set[str] = set()
        for name, weight in rows:
            if name in seen:
                logger.warning(
                    "sectors %s %s: dropping duplicate sector %s", code, latest_period, name
                )
                continue
            seen.add(name)
            deduped.append((name, weight))

        sectors = [
            Sector(name=name, weight=round(weight, 2), color=colors[i % len(colors)])
            for i, (name, weight) in enumerate(deduped[:10])
        ]
        if not sectors:
            return _backoff_empty_report(cache_key)
        as_of = str(latest_period)
        _cache_nonempty_report(cache_key, sectors, as_of, _SECTORS_AS_OF, code, captured_at, source=_SECTORS_SOURCE)
        return sectors
    except Exception as exc:
        logger.warning("Real sectors fetch failed for %s: %s", code, exc)
        # 同持仓：失败不缓存空结果，优先返回上次成功快照。
        last_good = _get_last_good(cache_key)
        return last_good if last_good else None


def _tags_for(name: str, ftype: str) -> list[str]:
    # Keep only the source category. Name-keyword labels are inferences, not
    # disclosed fund classifications.
    return [ftype] if ftype else []


# -----------------------------------------------------------------------------
# Public API
# -----------------------------------------------------------------------------


def list_all() -> list[FundSummary]:
    return _load_fund_list()


def _type_from_name_list(code: str) -> str:
    """从基金名称列表中查询某只基金的类型。"""
    funds = _load_fund_list()
    f = next((f for f in funds if f.code == code), None)
    return f.type if f else ""


_RANKINGS_LOCK = Lock()
_RANKINGS_RETRY_AT = 0.0
_OPEN_RANK_LOCK = Lock()


def _open_rank_frame() -> pd.DataFrame:
    # Share the slow source with startup enrichment. Keep the lock until the
    # actual request finishes: a timed-out wrapper cannot cancel its worker.
    with _OPEN_RANK_LOCK:
        cached = _get_cache("open_rank_frame")
        if cached is not None:
            return cached
        frame = ak.fund_open_fund_rank_em()
        if not frame.empty:
            _set_cache("open_rank_frame", frame, _LIST_TTL_SECONDS)
        return frame


def rankings(limit: int = 10) -> list[FundSummary]:
    """Serve a shared snapshot immediately while one worker refreshes it."""
    global _RANKINGS_RETRY_AT
    entry = _CACHE.get("rankings")  # Retain expired successful snapshots.
    # 没有任何真实快照时返回空列表，而不是硬编码的替代榜单。
    snapshot = entry[0] if entry else (_get_last_good("rankings") or [])
    if (entry is None or time.time() >= entry[1]) and time.monotonic() >= _RANKINGS_RETRY_AT:
        if _RANKINGS_LOCK.acquire(blocking=False):
            # Recheck after acquiring: another worker may have just finished.
            entry = _CACHE.get("rankings")
            if (entry is None or time.time() >= entry[1]) and time.monotonic() >= _RANKINGS_RETRY_AT:
                try:
                    Thread(target=_refresh_rankings, name="fund-rankings-refresh", daemon=True).start()
                except Exception:
                    _RANKINGS_LOCK.release()
                    raise
            else:
                _RANKINGS_LOCK.release()
    return _recompute_nav_status(snapshot[:limit])


def _refresh_rankings() -> None:
    global _RANKINGS_RETRY_AT
    captured_at = datetime.now(timezone.utc)
    try:
        fresh = _fetch_rankings()
        if fresh:
            _set_cache("rankings", fresh, _LIST_TTL_SECONDS)
            _set_last_good("rankings", fresh)
            _persist_snapshot(
                "rankings",
                {"items": [f.model_dump(mode="json", by_alias=True) for f in fresh]},
                captured_at=captured_at,
            )
    except Exception:
        logger.warning("Rankings refresh failed; retaining snapshot", exc_info=True)
    finally:
        _RANKINGS_RETRY_AT = time.monotonic() + 60
        _RANKINGS_LOCK.release()


def _fetch_rankings() -> list[FundSummary]:
    # Run on the single daemon worker, without orphaned timeout threads.
    frames = []
    for fetch in (_open_rank_frame, ak.fund_exchange_rank_em):
        try:
            frames.append(fetch())
        except Exception as exc:
            logger.warning("Rankings source failed: %s", exc)
    open_df, etf_df = (frames + [pd.DataFrame(), pd.DataFrame()])[:2]
    results: list[FundSummary] = []
    for df in (open_df, etf_df):
        if df.empty:
            continue
        for _, row in df.iterrows():
            code = str(row.get("基金代码", "")).strip()
            name = str(row.get("基金简称", "")).strip()
            raw_type = str(row.get("类型", "")).strip() if "类型" in df.columns else ""
            ftype = _simplify_type(raw_type) if raw_type else ("ETF" if _is_etf_code(code) else "未知")
            nav = _optional_nav(row.get("单位净值")) if "单位净值" in df.columns else None
            change_pct = _optional_float(row.get("日增长率")) if "日增长率" in df.columns else None
            raw_one_year = _optional_float(row.get("近1年")) if "近1年" in df.columns else None
            one_year = raw_one_year / 100 if raw_one_year is not None else None
            # 榜单自带日期（场内榜单列为 `日期`）。保留观测日，避免把一份旧的
            # 榜单快照当成"当前净值"展示。
            observed = _to_date(row.get("日期")) if "日期" in df.columns else None

            results.append(
                FundSummary(
                    code=code,
                    name=name,
                    company="-",
                    type=ftype,
                    nav=round(nav, 4) if nav is not None else None,
                    nav_date=observed.isoformat() if observed else None,
                    nav_status=nav_data_status(observed) if observed else None,
                    change_pct=round(change_pct, 2) if change_pct is not None else None,
                    one_year_return=round(one_year, 4) if one_year is not None else None,
                    # 榜单没有真实波动率：不按类型猜风险等级。
                    risk_level=None,
                    size="-",
                    heat=None,
                )
            )

    # 去重并按近一年收益排序
    seen: set[str] = set()
    unique: list[FundSummary] = []
    for f in results:
        if f.code not in seen:
            seen.add(f.code)
            unique.append(f)
    unique.sort(key=lambda f: f.one_year_return if f.one_year_return is not None else float("-inf"), reverse=True)

    # 前 10 条补真实风险等级：榜单源没有波动率、不能按类型猜，改用各自的
    # 真实净值历史现算。本函数只在后台刷新线程里跑，逐只计算可接受；
    # 算不出（历史不足/上游异常）就保持 None，前端如实显示"—"，不中断榜单。
    for i, f in enumerate(unique[:10]):
        level = _ranking_risk_level(f)
        if level is not None:
            unique[i] = f.model_copy(update={"risk_level": level})
    return unique


def _ranking_risk_level(f: FundSummary) -> str | None:
    """由真实净值历史推导风险等级；结果缓存 24 小时，失败返回 None 不猜。"""
    cache_key = f"risk:{f.code}"
    cached = _get_cache(cache_key)
    if cached is not None:
        return cached
    try:
        nav_df = _fetch_nav_history(f.code)
        if len(nav_df) < 3:
            return None
        level = _metrics_from_nav(nav_df, f.type, is_etf=_is_etf_code(f.code)).risk_level
    except Exception as exc:
        logger.warning("Rankings risk level failed for %s: %s", f.code, exc)
        return None
    if level is not None:
        _set_cache(cache_key, level, 86400)
    return level


def popular(limit: int = 6) -> list[FundSummary]:
    """返回热门基金（默认用排行榜前 N 条）。"""
    return rankings(limit)


def rankings_snapshot() -> list[FundSummary]:
    """当前内存中的榜单快照（可为过期快照/last-good）；不触发任何抓取。

    供 analysis_service 复用同一份榜单数据，避免两处各拉一遍相同的
    上游排行榜表。没有任何快照时返回空列表。
    """
    entry = _CACHE.get("rankings")
    if entry and entry[0]:
        return entry[0]
    return _get_last_good("rankings") or []


def search(query: str) -> list[FundSummary]:
    q = query.strip().lower()
    if not q:
        return []
    funds = _load_fund_list()
    if not funds:
        # 名录为空是上游故障（且无落盘兜底），不是"搜不到"：
        # 抛错让 API 报 503，不得用空结果冒充无匹配。
        raise FundListUnavailableError("基金列表数据暂时不可用，请稍后重试")
    return [f for f in funds if q in f.code.lower() or q in f.name.lower()][:20]


def get_by_code(code: str) -> FundDetail:
    upper = code.strip().upper()

    # 1. 从基金列表获取基金名称和类型。
    #    只有拿到非空列表后，才能判断代码是否存在。
    funds = _load_fund_list()
    if not funds:
        raise FundListUnavailableError("基金数据暂时不可用，请稍后重试")
    summary = next((f for f in funds if f.code == upper), None)

    if summary is None:
        # 绝不编造名称/类型/公司/净值来凑出一个详情页。旧名录未命中
        # 不证明不存在（可能只是名录之后新增的基金），只能报不可用。
        if roster_miss_proves_not_found(funds):
            raise FundNotFoundError(f"未找到基金 {upper}")
        raise FundListUnavailableError(
            f"基金名录为旧快照，无法确认基金 {upper} 是否存在，请稍后重试"
        )

    name = summary.name
    ftype = summary.type
    company = _extract_company(name)

    # 2. 判断是否场内 ETF（查真实名录，不用代码前缀猜）。
    if _is_etf_code(upper):
        ftype = "ETF"  # 覆盖类型，确保前端能进入 K 线逻辑

    # 3. 获取净值历史、真实持仓、行业分布、基本信息（四者并行）。
    #    **所有基金类型统一走净值接口**：ETF 与 LOF 也用净值，不用二级市场价。
    #    实测 fund_open_fund_info_em 对 ETF（510300）返回的净值序列与
    #    fund_etf_fund_info_em 逐行一致，因此这里不需要按类型分叉。
    with ThreadPoolExecutor(max_workers=4) as _ex:
        _f_nav = _ex.submit(_fetch_nav_history, upper)
        _f_sectors = _ex.submit(_fetch_real_sectors, upper)
        _f_holdings = _ex.submit(_fetch_real_holdings, upper)
        _f_basic = _ex.submit(_fetch_basic_info, upper)
        nav_df = _f_nav.result()
        sectors_raw = _f_sectors.result()
        holdings_raw = _f_holdings.result()
        basic_info = _f_basic.result()

    # 4. 计算"当前净值"与涨跌幅。
    #    全部风险指标（收益率 / 波动率 / 回撤 / 夏普）都由净值序列推导：
    #    净值不足 3 条时统计量无定义，因此直接报错，由前端展示
    #    "数据暂时不可用"。绝不填充 0、估算值或生成的替代序列。
    if len(nav_df) < 3:
        raise ValueError(
            f"基金 {upper} 的真实净值数据不足（{len(nav_df)} 条），无法计算风险指标"
        )

    # 4.1 新鲜度：序列最后一条只是"最近一次观测值"，不能想当然当成"当前净值"。
    #     已退市 / 长期停牌的基金仍有完整历史序列，其最后一条绝不是当前净值。
    #     判断依据是**真实交易日历**，不是本地时钟。
    nav_as_of_date = _to_date(nav_df["净值日期"].iloc[-1])
    nav_as_of = nav_as_of_date.isoformat() if nav_as_of_date else None
    nav_status = nav_data_status(nav_as_of_date)

    # 展示净值用单位净值（用户看到的"净值"就是它）；但涨跌幅必须用
    # 总收益指数：除息日单位净值下跌是分红，不是亏损；累计净值
    # 比值又会把日涨幅系统性压小（见 total_return_series）。
    latest_nav = float(nav_df["单位净值"].iloc[-1])
    is_etf = _is_etf_code(upper)
    basis = total_return_series(nav_df, is_etf=is_etf)
    basis_latest = float(basis.iloc[-1])
    basis_prev = float(basis.iloc[-2])
    if basis_prev <= 0 or basis_latest <= 0:
        raise ValueError(f"基金 {upper} 的累计净值包含无效值，无法计算涨跌幅")
    change_pct = (basis_latest - basis_prev) / basis_prev * 100

    returns = _returns_from_nav(nav_df, is_etf=is_etf)
    metrics = _metrics_from_nav(nav_df, ftype, is_etf=is_etf)

    if nav_status == NAV_STATUS_INACTIVE:
        # 该基金长期没有任何新净值（>= 250 个交易日）：判定为已终止/停牌候选。
        # **不声称具体退市日期**（数据源没有可靠字段，不猜）。
        # 最后一条净值是历史事实而不是当前净值，因此绝不把它作为 nav 返回，
        # 也不给出"当日涨跌幅"和"近一年收益"—— 那些都属于当前状态口径。
        # 历史序列本身不受影响，仍可通过净值历史接口查询。
        logger.warning(
            "fund %s: no NAV since %s (%d trading days behind) -> inactive, "
            "refusing to report the last observation as current",
            upper, nav_as_of, _trading_days_behind(nav_as_of_date) or 0,
        )
        latest_nav = None
        change_pct = None
        one_year_return = None
    else:
        one_year_return = round(returns.yearly, 4) if returns.yearly is not None else None

    # 5. 真实持仓与行业分布（季报数据）。取不到就留空 —— 不填充任何默认持仓/行业。
    sectors = sectors_raw or []
    top_holdings = holdings_raw or []
    fund_size = basic_info.get("基金规模", basic_info.get("规模", basic_info.get("资产规模", "-")))
    if fund_size in ("", "nan", "<NA>", "None"):
        fund_size = "-"
    inception = basic_info.get("成立日期", basic_info.get("成立时间", basic_info.get("成 立 日", "暂无数据")))
    if inception in ("", "nan", "<NA>", "None"):
        inception = "暂无数据"
    else:
        inception = inception[:10] if len(inception) >= 10 else inception
    manager = basic_info.get("基金经理", basic_info.get("基金经理人", basic_info.get("现任基金经理", "暂无数据")))
    if manager in ("", "nan", "<NA>", "None"):
        manager = "暂无数据"
    # 数据源不提供基金经理任职起始日：不估算，返回 None（前端显示"暂无"），
    # 绝不用基金成立日冒充经理任职天数。
    manager_days = None
    # 基金评级（如果数据源提供）
    rating_str = basic_info.get("评级", basic_info.get("基金评级", ""))
    try:
        rating = int(float(rating_str)) if rating_str and rating_str not in ("nan", "<NA>") else None
        if rating is not None:
            rating = max(1, min(5, rating))
    except (ValueError, TypeError):
        rating = None

    holdings_as_of = _report_as_of(
        f"holdings:{upper}", holdings_raw, _HOLDINGS_AS_OF, upper
    )
    sectors_as_of = _report_as_of(
        f"sectors:{upper}", sectors_raw, _SECTORS_AS_OF, upper
    )
    # 数据透明第二步：按模块披露来源/抓取时间/数据截至。名录出处随
    # FundRoster 本身传递；其余模块读抓取成功时登记的记录（身份守卫
    # 见 _provenance_item）。无数据的模块如实标不可用，不声称来源。
    roster_source = None
    roster_fetched_at = None
    roster_note = None
    if isinstance(funds, FundRoster) and funds.source in ("live", "disk"):
        roster_source = (
            "东方财富基金名录（AKShare fund_name_em）"
            if funds.source == "live"
            else "落盘名录快照（上次成功拉取的东方财富 fund_name_em）"
        )
        if funds.as_of is not None:
            roster_fetched_at = datetime.fromtimestamp(
                funds.as_of, tz=timezone.utc
            ).isoformat(timespec="seconds")
        if funds.source == "disk":
            roster_note = "实时名录不可用时使用的旧快照，名称/类型可能不是最新。"
    data_provenance = [
        DataProvenanceItem(
            module="roster",
            label="基金名录（名称/类型）",
            source=roster_source,
            fetched_at=roster_fetched_at,
            note=roster_note,
        ),
        _provenance_item(
            "basic",
            "基本信息（规模/成立/经理）",
            cache_key=f"basic:{upper}",
            items=basic_info or None,
            unavailable=not basic_info,
            note=None if basic_info else "基本信息暂未取到，规模/成立/经理显示为暂无。",
        ),
        _provenance_item(
            "nav",
            "净值与收益/风险指标",
            cache_key=f"nav:{upper}",
            items=nav_df,
            default_source=_NAV_SOURCE,
            as_of=nav_as_of,
            note="收益、回撤与波动率按分红再投资的总收益指数计算；数据截至为净值观测日，不是抓取时间。",
        ),
        _provenance_item(
            "holdings",
            "前十大持仓",
            cache_key=f"holdings:{upper}",
            items=holdings_raw or None,
            default_source=_HOLDINGS_SOURCE,
            as_of=holdings_as_of,
            unavailable=not holdings_raw,
            note=(
                "定期披露的前十大持仓，不代表当前持仓。"
                if holdings_raw
                else "持仓数据暂未取到。"
            ),
        ),
        _provenance_item(
            "sectors",
            "行业分布",
            cache_key=f"sectors:{upper}",
            items=sectors_raw or None,
            default_source=_SECTORS_SOURCE,
            as_of=sectors_as_of,
            unavailable=not sectors_raw,
            note=(
                "定期披露的行业配置，不代表当前配置。"
                if sectors_raw
                else "行业分布数据暂未取到。"
            ),
        ),
    ]

    return FundDetail(
        code=upper,
        name=name,
        company=company,
        type=ftype,
        nav=round(latest_nav, 4) if latest_nav is not None else None,
        nav_date=nav_as_of,
        nav_status=nav_status,
        change_pct=round(change_pct, 2) if change_pct is not None else None,
        one_year_return=one_year_return,
        risk_level=metrics.risk_level,
        size=fund_size,
        heat=None,
        inception_date=inception,
        returns=returns,
        metrics=metrics,
        sectors=sectors,
        tags=_tags_for(name, ftype),
        description=f"{name}是一只{ftype}基金。",
        manager=manager,
        manager_days=manager_days,
        rating=rating,
        top_holdings=top_holdings,
        # 投资风格需要真实持仓风格 / RBSA 等数据才能判定。当前不可得：
        # 一律 None，绝不由基金类型猜一个标签（原文案来自 _style_for_type）。
        investment_style=None,
        holdings_as_of=holdings_as_of,
        sectors_as_of=sectors_as_of,
        data_provenance=data_provenance,
    )


def nav_history(code: str) -> pd.DataFrame:
    """返回该基金的**历史净值** DataFrame（单位净值 + 累计净值）。

    所有品种统一走净值接口，包括 ETF 与 LOF：二级市场行情由
    `_fetch_etf_price_history()` 单独提供，两条数据流不交叉。绝不把市场
    成交价当作净值返回 —— 那会让收益、波动率、最大回撤全部失真。
    """
    return _fetch_nav_history(code.strip().upper())
