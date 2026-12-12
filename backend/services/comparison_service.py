"""基金比较只使用共同观测日。取数与计算分开，便于用固定历史复核口径。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import math

import pandas as pd

from services import fund_service, overview_service

RANGE_DAYS = {"1M": 30, "3M": 90, "6M": 180, "1Y": 365, "3Y": 1095, "5Y": 1825, "ALL": None}
MIN_COMMON_OBSERVATIONS = 20


def drawdown_episodes(
    dates: list[date], values: list[float], top_n: int = 3
) -> list[dict]:
    """按历史前高划分回撤。持续时间按自然日算，缺失的观测日不能当作已修复。"""
    if len(dates) != len(values):
        raise ValueError("日期与总收益指数长度不一致")
    if any(not math.isfinite(v) or v <= 0 for v in values):
        raise ValueError("总收益指数必须为有限正数")
    if any(a >= b for a, b in zip(dates, dates[1:])):
        raise ValueError("净值日期必须严格升序")
    if len(values) < 2 or top_n <= 0:
        return []

    episodes = []
    peak = trough = 0

    def record(recovery: date | None) -> None:
        depth = (values[trough] - values[peak]) / values[peak]
        # 舍入前排除浮点连乘造成的微小偏差。
        if depth >= -1e-9:
            return
        high, low = dates[peak], dates[trough]
        episodes.append({
            "peak_date": high.isoformat(),
            "trough_date": low.isoformat(),
            "recovery_date": recovery.isoformat() if recovery else None,
            "max_drawdown": round(depth, 6),
            "_depth": depth,
            "decline_days": (low - high).days,
            "recovery_days": (recovery - low).days if recovery else None,
            "underwater_days": ((recovery or dates[-1]) - high).days,
            "recovered": recovery is not None,
            "note": None if recovery else f"截至数据结束日（{dates[-1].isoformat()}）尚未恢复至前高",
        })

    for i in range(1, len(values)):
        # 连乘浮点微差内触及前高即修复（与 _metrics_from_nav 同一容差）。
        if values[i] >= values[peak] * (1 - 1e-9):
            if trough != peak:
                record(dates[i])
            # 触及前高即修复。峰顶平台取最后一天，谷底并列则保留首次。
            peak = trough = i
        elif values[i] < values[trough]:
            trough = i
    if trough != peak:
        record(None)

    # 按未舍入深度排序，避免舍入并列时真正的最大回撤落榜。
    episodes.sort(key=lambda event: (event["_depth"], event["peak_date"]))
    for event in episodes:
        del event["_depth"]
    return episodes[:top_n]


def _common_results(sample: pd.DataFrame, is_etf: bool | None, own_dates=None) -> dict:
    # 区间收益沿用完整历史上连乘的指数。直接取累计净值比值会稀释分红后的收益。
    index = sample["总收益指数"].astype(float)
    dates = sample["净值日期"]
    days = dates.dt.date.tolist()
    values = index.tolist()
    ratio = values[-1] / values[0]
    span = (days[-1] - days[0]).days
    annualized = None
    if span > 0:
        try:
            annualized = round(ratio ** (365.25 / span) - 1, 4)
            if not math.isfinite(annualized):
                annualized = None
        except OverflowError:
            annualized = None

    # 交集可能剔除分红日。沿用完整历史连乘的指数，按交集日期剔除跨缺口收益，
    # 与 total_return / drawdown_episodes 同一序列同一口径。
    # 交集剔除了本基金自己的观测日时，跨越被剔除日的步进确知是
    # 多日收益（不依赖交易日历是否加载），必须剔除出单日样本。
    gap_positions = set()
    if own_dates is not None:
        own = sorted(own_dates)
        import bisect as _bisect
        for i in range(1, len(days)):
            j = _bisect.bisect_right(own, days[i - 1])
            if j < len(own) and own[j] < days[i]:
                gap_positions.add(i)
    risk = fund_service._metrics_from_nav(
        sample, "", is_etf=is_etf, use_precomputed_index=True,
        extra_gap_positions=gap_positions,
    )
    return {
        "metrics": {
            "total_return": round(ratio - 1, 4) if math.isfinite(ratio) else None,
            "annualized_return": annualized,
            "annualized_volatility": round(risk.volatility, 4) if risk.volatility is not None else None,
            "max_drawdown": round(risk.max_drawdown, 6),
            # 计算依据：峰谷日期与 max_drawdown 同一次计算（_metrics_from_nav），
            # 无回撤时为 None；前端展开卡只展示，不从回撤事件反推。
            "max_drawdown_peak_date": risk.max_drawdown_peak_date,
            "max_drawdown_trough_date": risk.max_drawdown_trough_date,
            "volatility_sample_count": risk.daily_return_samples,
        },
        "drawdown_episodes": drawdown_episodes(days, values),
        "series": [
            {"date": day.isoformat(), "value": round(value / values[0] * 100, 4)}
            for day, value in zip(days, values)
        ],
    }


def compare_cleaned(entries: list[dict], range_key: str, as_of: date) -> dict:
    """先按完整历史判定可用性，再裁剪并取交集。区间内无观测的基金也参与求交。"""
    if range_key not in RANGE_DAYS:
        raise ValueError(f"不支持的比较区间：{range_key}")
    days = RANGE_DAYS[range_key]
    start = as_of - timedelta(days=days) if days is not None else None
    funds = []
    available = []

    for entry in entries:
        frame = entry["frame"]
        usable = frame is not None and len(frame) >= 2
        row = {
            "code": entry["code"],
            "name": entry.get("name"),
            "status": "available" if usable else "unavailable",
            "unavailable_reason": None,
            "nav_status": entry.get("nav_status"),
            # 不可用也如实报告已取得的观测数与覆盖日期；取数失败
            # （frame 为 None）时数量未知为 None，不补零冒充确认无数据。
            "data_start": frame["净值日期"].iloc[0].date().isoformat() if frame is not None and len(frame) else None,
            "data_end": frame["净值日期"].iloc[-1].date().isoformat() if frame is not None and len(frame) else None,
            "observations_total": len(frame) if frame is not None else None,
            "observations_in_range": 0,
            "in_range_start": None,
            "in_range_end": None,
            "observations_common": 0,
            "dropped_by_intersection": 0,
            "duplicates_removed": entry["duplicates_removed"],
            "invalid_rows_removed": entry["invalid_rows_removed"],
            "metrics": None,
            "drawdown_episodes": [],
            "series": [],
        }
        funds.append(row)
        if not usable:
            row["unavailable_reason"] = entry.get("unavailable_reason") or "有效净值观测不足，无法参与比较"
            continue

        # 按观测日统一：同日不同时刻是同一观测日，结束日非零
        # 时刻不能被排除。同日多条保留最后一条。
        frame = frame.assign(
            **{"净值日期": pd.to_datetime(frame["净值日期"]).dt.normalize()}
        ).drop_duplicates(subset=["净值日期"], keep="last")
        mask = frame["净值日期"] <= pd.Timestamp(as_of)
        if start is not None:
            mask &= frame["净值日期"] >= pd.Timestamp(start)
        selected = frame.loc[mask]
        row["observations_in_range"] = len(selected)
        if len(selected):
            row["in_range_start"] = selected["净值日期"].iloc[0].date().isoformat()
            row["in_range_end"] = selected["净值日期"].iloc[-1].date().isoformat()
        available.append((row, selected, entry.get("is_etf")))

    # 只对齐首尾日期会遗漏区间内部的缺口。单只基金也不能把自身历史当成交集。
    common = []
    reason = None
    if len(available) < 2:
        reason = "可用基金不足 2 只，无法比较"
        failures = [
            f"{row['code']}：{row['unavailable_reason']}"
            for row in funds if row["status"] == "unavailable"
        ]
        if failures:
            reason += "。不可用基金：" + "；".join(failures)
    else:
        date_sets = [set(selected["净值日期"]) for _, selected, _ in available]
        common = sorted(set.intersection(*date_sets))
        if len(common) < MIN_COMMON_OBSERVATIONS:
            reason = f"共同观测数为 {len(common)}，至少需要 {MIN_COMMON_OBSERVATIONS} 个共同观测才能比较"

    for row, selected, is_etf in available:
        # 门槛限制指标的发布，不能抹掉实际覆盖范围和因对齐被排除的记录数。
        row["observations_common"] = len(common)
        row["dropped_by_intersection"] = len(selected) - len(common)
        if reason is None:
            sample = selected.loc[selected["净值日期"].isin(common)].reset_index(drop=True)
            row.update(_common_results(sample, is_etf, own_dates=selected["净值日期"].dt.date.tolist()))

    return {
        "status": "ok" if reason is None else "not_comparable",
        "reason": reason,
        "requested_range": range_key,
        "requested_start_date": start.isoformat() if start else None,
        "requested_end_date": as_of.isoformat(),
        "common_start_date": common[0].date().isoformat() if common else None,
        "common_end_date": common[-1].date().isoformat() if common else None,
        "common_observations": len(common),
        "min_common_observations": MIN_COMMON_OBSERVATIONS,
        "funds": funds,
        "definitions": [
            "共同区间取各可用基金在请求范围内真实观测日期的交集，所有指标只在共同区间按同一口径计算。",
            "总收益采用分红再投资口径，等于期末与期初总收益指数的比值减 1。",
            "年化收益按共同区间首尾自然日差和每年 365.25 天几何折算，日差非正或数值溢出时不计算。",
            "年化波动率剔除跨缺口的多日收益，单日样本数见 volatility_sample_count，少于 2 个时波动率为空。",
            "归一化曲线起点为 100，仅展示同区间的相对走势。",
            "回撤事件按自然日计时，未修复时只统计至最后一个共同观测日，不推导预计恢复日。",
            "duplicates_removed/invalid_rows_removed 只统计比较层清洗移除的行；上游取数阶段已过滤的行不在此计数内。",
            "本比较不构成买卖建议。",
        ],
    }


def _load_entry(code: str, name: str | None) -> dict:
    entry = {
        "code": code,
        "name": name,
        "frame": None,
        "unavailable_reason": None,
        "duplicates_removed": 0,
        "invalid_rows_removed": 0,
        "is_etf": None,
        "nav_status": None,
    }
    try:
        raw = fund_service.nav_history(code)
        entry["is_etf"] = fund_service._is_etf_code(code)
        if raw is None or raw.empty:
            # 按代码查取数结局，避免并发请求把另一只基金的失败原因带进来。
            fetch = fund_service.last_nav_fetch_status(code)
            if fetch["status"] == "failed":
                # reason 含上游异常原文（可能带内部地址/参数），
                # 只回传异常类型，不泄露原文。
                kind = str(fetch["reason"] or "").split(":", 1)[0].strip()
                entry["unavailable_reason"] = (
                    f"净值数据获取失败：{kind}" if kind else "净值数据获取失败"
                )
            elif fetch["status"] == "empty":
                entry["unavailable_reason"] = "数据源无该基金净值数据"
            else:
                entry["unavailable_reason"] = "未取到该基金净值数据"
            return entry

        frame, dup, invalid = overview_service.clean_nav(raw, is_etf=entry["is_etf"])
        entry["duplicates_removed"] = dup
        entry["invalid_rows_removed"] = invalid
        # 一条观测也有时效信息，不能因为算不出收益就丢掉末次披露状态。
        if not frame.empty:
            entry["nav_status"] = fund_service.nav_data_status(frame["净值日期"].iloc[-1].date())
        if len(frame) < 2:
            entry["unavailable_reason"] = "有效净值观测不足（清洗后不足 2 个观测），无法参与比较"
        elif any(not math.isfinite(v) or v <= 0 for v in frame["总收益指数"]):
            # 累计净值有效时，单位净值异常仍可能使分红再投资指数失效。
            entry["unavailable_reason"] = "总收益指数包含非有限或非正值，无法参与比较"
        else:
            entry["frame"] = frame
    except Exception as exc:
        # 上游异常只影响当前基金，不能把取数失败表述成数据源确认无数据。
        entry["unavailable_reason"] = f"净值数据获取或清洗失败：{type(exc).__name__}"
    return entry


def compare(codes: list[str], range_key: str, as_of: date | None = None) -> dict:
    today = as_of or datetime.now().date()
    try:
        names = {fund.code: fund.name for fund in fund_service.list_all()}
    except Exception:
        # 名录缺失不能据此断定净值也不可用。
        names = {}
    entries = [_load_entry(code, names.get(code)) for code in codes]
    result = compare_cleaned(entries, range_key, today)
    result["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return result
