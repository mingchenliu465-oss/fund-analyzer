"""研究概览：区间累计净值指标与真实交易日基准对齐。

本模块只组合现有净值、指标和对齐实现，不另写一套波动率或 Sharpe 算法。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import logging

import pandas as pd

from models.analysis import ResearchPeriod
from services import alignment, fund_service, market_data, market_service

# market_service 保留为现有测试与 AkShare Adapter 的兼容接缝；实际选择由 market_data 负责。

logger = logging.getLogger(__name__)

PERIOD_DAYS = {
    ResearchPeriod.ONE_MONTH: 30,
    ResearchPeriod.THREE_MONTH: 90,
    ResearchPeriod.SIX_MONTH: 180,
    ResearchPeriod.ONE_YEAR: 365,
    ResearchPeriod.THREE_YEAR: 1095,
}
REFERENCE_BENCHMARK = "sh000300"
REFERENCE_BENCHMARK_NAME = "沪深300"
FUND_SOURCE = "东方财富基金历史净值（经 akshare 获取）"
BENCHMARK_SOURCE = "指数历史行情（经 akshare 获取）"


def clean_nav(
    raw: pd.DataFrame, is_etf: bool | None = None
) -> tuple[pd.DataFrame, int, int]:
    """清洗研究用净值并生成总收益指数列。

    保留单位净值（加法口径累计净值修正需要它，见
    fund_service.total_return_series）；拒绝用单位净值或 ETF
    市价替代累计净值。返回列：净值日期/单位净值(若有)/累计净值/
    总收益指数。收益与风险一律用总收益指数，不用累计净值比值。
    """
    if raw is None or raw.empty or "累计净值" not in raw.columns:
        return pd.DataFrame(columns=["净值日期", "累计净值", "总收益指数"]), 0, 0

    frame = raw.copy()
    dates = pd.to_datetime(frame["净值日期"], errors="coerce")
    # 纯日期和带时刻的字符串混排时，按首行推断的格式可能漏掉有效观测。
    if dates.isna().any():
        dates = dates.fillna(pd.to_datetime(frame["净值日期"], format="mixed", errors="coerce"))
    frame["净值日期"] = dates
    frame["累计净值"] = pd.to_numeric(frame["累计净值"], errors="coerce").replace(
        [float("inf"), float("-inf")], float("nan")
    )
    invalid = int(
        (frame["净值日期"].isna() | frame["累计净值"].isna() | (frame["累计净值"] <= 0)).sum()
    )
    frame = frame.dropna(subset=["净值日期", "累计净值"])
    frame = frame[frame["累计净值"] > 0]
    duplicates = int(frame.duplicated(subset=["净值日期"], keep="last").sum())
    frame = (
        frame.drop_duplicates(subset=["净值日期"], keep="last")
        .sort_values("净值日期")
        .reset_index(drop=True)
    )
    columns = ["净值日期"]
    if "单位净值" in frame.columns:
        frame["单位净值"] = pd.to_numeric(frame["单位净值"], errors="coerce")
        columns.append("单位净值")
    columns.append("累计净值")
    frame = frame[columns]
    # 总收益指数在完整清洗历史上连乘（不是区间切片上）：区间
    # 内任意两点的指数比值即该段分红再投资收益，切片不丢口径。
    frame["总收益指数"] = (
        fund_service.total_return_series(frame, is_etf=is_etf).astype(float)
        if len(frame) >= 2
        else frame["累计净值"].astype(float)
    )
    return frame, duplicates, invalid


def _empty_metrics() -> dict:
    return {
        "period_return": None,
        "volatility": None,
        "max_drawdown": None,
        "sharpe": None,
    }


def _metric_status(sample_count: int) -> str:
    if sample_count >= 3:
        return "available"
    if sample_count == 2:
        return "partial"
    return "insufficient"


def overview(code: str, period: ResearchPeriod, as_of: date | None = None) -> dict:
    code = code.strip().upper()
    today = as_of or datetime.now().date()
    raw = fund_service.nav_history(code)
    is_etf = fund_service._is_etf_code(code)
    cleaned, duplicate_dates, invalid_records = clean_nav(raw, is_etf=is_etf)
    cleaned = cleaned[cleaned["净值日期"] < pd.Timestamp(today + timedelta(days=1))]

    cutoff = None
    if period != ResearchPeriod.ALL:
        cutoff = pd.Timestamp(today - timedelta(days=PERIOD_DAYS[period]))
    selected = cleaned if cutoff is None else cleaned[cleaned["净值日期"] >= cutoff]
    selected = selected.reset_index(drop=True)
    sample_count = len(selected)

    metrics = _empty_metrics()
    # 基金自身区间收益使用 data_start 至 data_end，不受基准覆盖范围影响。
    if sample_count >= 2:
        nav = selected["总收益指数"].astype(float)
        metrics["period_return"] = round(float(nav.iloc[-1] / nav.iloc[0] - 1), 4)
    if sample_count >= 3:
        # 唯一的波动率、最大回撤、Sharpe 实现；本服务不重复定义金融公式。
        calculated = fund_service._metrics_from_nav(selected, "", is_etf=is_etf)
        metrics.update(
            volatility=calculated.volatility,
            max_drawdown=calculated.max_drawdown,
            sharpe=calculated.sharpe,
        )

    quality_notes: list[str] = []
    if duplicate_dates:
        quality_notes.append(f"发现 {duplicate_dates} 条重复日期记录，保留最后一条。")
    if invalid_records:
        quality_notes.append(f"剔除 {invalid_records} 条日期缺失或累计净值非有限/非正/缺失的记录。")
    data_as_of = selected["净值日期"].iloc[-1].date() if sample_count else None
    stale = bool(data_as_of and (today - data_as_of).days > 10)
    if stale:
        quality_notes.append("最新净值距研究日期超过 10 个自然日，请留意数据时效。")
    if not sample_count:
        quality_notes.append("所选区间没有有效累计净值，指标不可计算。")
    elif sample_count < 3:
        quality_notes.append("有效样本不足：至少需要 3 个累计净值点计算风险指标。")

    if not sample_count:
        quality_status = "missing"
    elif duplicate_dates or invalid_records:
        quality_status = "warning"
    elif stale:
        quality_status = "stale"
    else:
        quality_status = "normal"

    benchmark = {
        "code": REFERENCE_BENCHMARK,
        "name": REFERENCE_BENCHMARK_NAME,
        "status": "unavailable",
        "source": BENCHMARK_SOURCE,
        "period_return": None,
        "fund_return": None,
        "excess_return": None,
        "common_start_date": None,
        "common_end_date": None,
        "matched_samples": 0,
        "fund_only_dates": 0,
        "benchmark_only_dates": 0,
        "note": "沪深300仅作统一参考基准，不代表该基金合同约定的业绩比较基准。",
    }
    curve: list[dict] = []
    benchmark_frame = pd.DataFrame(columns=["净值日期", "close"])
    try:
        benchmark_history = market_data.history_with_fallback(
            "000300.SH",
            cutoff.date() if cutoff is not None else date(1990, 1, 1),
            today,
        )
        benchmark_frame = benchmark_history.frame
        benchmark["source"] = benchmark_history.source
        if benchmark_history.fallback_from:
            # 降级原因与实际来源同时进入响应，不能继续声称使用了 iFinD。
            quality_notes.append(benchmark_history.note)
            benchmark["note"] += f" {benchmark_history.note}"
    except Exception as exc:  # 基准失败不应抹掉已经真实可得的基金指标
        logger.warning("Overview benchmark unavailable for %s: %s", code, type(exc).__name__)

    if sample_count and not benchmark_frame.empty:
        fund_series = pd.Series(
            selected["总收益指数"].to_numpy(), index=pd.to_datetime(selected["净值日期"])
        )
        benchmark_series = pd.Series(
            benchmark_frame["close"].to_numpy(),
            index=pd.to_datetime(benchmark_frame["净值日期"]),
        )
        counts = alignment.count_unmatched(fund_series, benchmark_series)
        aligned = alignment.align_fund_benchmark(selected, benchmark_frame, "close")
        benchmark.update(
            matched_samples=len(aligned),
            fund_only_dates=counts["left_only"],
            benchmark_only_dates=counts["right_only"],
        )
        if len(aligned) >= 2:
            fund_base = float(aligned["fund"].iloc[0])
            benchmark_base = float(aligned["benchmark"].iloc[0])
            curve = [
                {
                    "date": idx.date().isoformat(),
                    "fund": round(float(row.fund / fund_base), 6),
                    "benchmark": round(float(row.benchmark / benchmark_base), 6),
                }
                for idx, row in aligned.iterrows()
            ]
            # 两端均使用共同交易日，超额收益在相减后统一舍入。
            fund_return = float(aligned["fund"].iloc[-1] / fund_base - 1)
            benchmark_return = float(aligned["benchmark"].iloc[-1] / benchmark_base - 1)
            benchmark.update(
                status="available",
                fund_return=round(fund_return, 4),
                period_return=round(benchmark_return, 4),
                excess_return=round(fund_return - benchmark_return, 4),
                common_start_date=aligned.index[0].date().isoformat(),
                common_end_date=aligned.index[-1].date().isoformat(),
            )
        else:
            benchmark["status"] = "insufficient"
            benchmark["note"] += " 所选区间共同交易日不足，未计算基准收益。"

    # 基准不可用时仍展示基金真实曲线，但不补造任何基准点。
    if sample_count >= 2 and not curve:
        base = float(selected["总收益指数"].iloc[0])
        curve = [
            {
                "date": row["净值日期"].date().isoformat(),
                "fund": round(float(row["总收益指数"] / base), 6),
                "benchmark": None,
            }
            for _, row in selected.iterrows()
        ]

    fund_name = code
    try:
        fund_name = next(
            (item.name for item in fund_service.list_all() if item.code == code), code
        )
    except Exception:
        # _ensure_exists 已在路由层校验；名称不可得时保留代码，不阻塞指标。
        pass

    return {
        "code": code,
        "name": fund_name,
        "period": period.value,
        "data_start": selected["净值日期"].iloc[0].date().isoformat() if sample_count else None,
        "data_end": data_as_of.isoformat() if data_as_of else None,
        "sample_count": sample_count,
        "metric_status": _metric_status(sample_count),
        "metrics": metrics,
        "curve": curve,
        "benchmark": benchmark,
        "quality_status": quality_status,
        "quality_notes": quality_notes,
        "duplicate_dates": duplicate_dates,
        "invalid_nav_records": invalid_records,
        "source": FUND_SOURCE,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }