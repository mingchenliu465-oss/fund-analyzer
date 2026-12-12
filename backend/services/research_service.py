"""Performance 与 Risk 的共享研究计算。

所有收益序列来自总收益指数（分红再投资口径，见
fund_service.total_return_series）；风险指标继续复用 overview
中的既有指标实现。日收益样本剔除跨缺口的多日收益。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
import math

import numpy as np
import pandas as pd

from models.analysis import ResearchPeriod
from services import fund_service, overview_service

ALL_PERIODS = [
    ResearchPeriod.ONE_MONTH,
    ResearchPeriod.THREE_MONTH,
    ResearchPeriod.SIX_MONTH,
    ResearchPeriod.ONE_YEAR,
    ResearchPeriod.THREE_YEAR,
    ResearchPeriod.ALL,
]
RISK_FREE_DAILY = 0.02 / 252


def select_nav(
    code: str, period: ResearchPeriod, as_of: date | None = None
) -> tuple[pd.DataFrame, pd.DataFrame, int, int]:
    """返回所选区间、完整清洗历史及质量计数。"""
    raw = fund_service.nav_history(code)
    cleaned, duplicates, invalid = overview_service.clean_nav(
        raw, is_etf=fund_service._is_etf_code(code)
    )
    today = as_of or datetime.now().date()
    cleaned = cleaned[cleaned["净值日期"] < pd.Timestamp(today + timedelta(days=1))]
    if period == ResearchPeriod.ALL:
        return cleaned.copy(), cleaned, duplicates, invalid
    cutoff = pd.Timestamp(today - timedelta(days=overview_service.PERIOD_DAYS[period]))
    return cleaned[cleaned["净值日期"] >= cutoff].reset_index(drop=True), cleaned, duplicates, invalid


def _basis_values(frame: pd.DataFrame) -> pd.Series:
    """总收益指数列；直接传入的旧帧无此列时由单位+累计现算。"""
    if "总收益指数" in frame.columns:
        return pd.to_numeric(frame["总收益指数"], errors="coerce")
    return fund_service.total_return_series(frame)


def annualized_return(frame: pd.DataFrame) -> float | None:
    """按真实首末日期做几何年化；不足两个不同日期时不可计算。"""
    if len(frame) < 2 or frame["净值日期"].isna().any():
        return None
    days = int((frame["净值日期"].iloc[-1] - frame["净值日期"].iloc[0]).days)
    if days <= 0:
        return None
    nav = _basis_values(frame).astype(float).to_numpy()
    if not np.isfinite(nav).all():
        return None
    first, last = float(nav[0]), float(nav[-1])
    if first <= 0 or last <= 0:
        return None
    try:
        result = (last / first) ** (365.25 / days) - 1
    except OverflowError:
        return None
    return round(result, 4) if math.isfinite(result) else None


def _calendar_returns(frame: pd.DataFrame, frequency: str, as_of: date) -> list[dict]:
    if len(frame) < 2:
        return []
    work = frame.copy().reset_index(drop=True)
    work["总收益指数"] = _basis_values(work).to_numpy()
    work["group"] = work["净值日期"].dt.strftime("%Y" if frequency == "year" else "%Y-%m")
    groups = list(work.groupby("group", sort=True))
    results: list[dict] = []
    previous_last: float | None = None
    for label, group in groups:
        first = group.iloc[0]
        last = group.iloc[-1]
        base = previous_last if previous_last is not None else float(first["总收益指数"])
        value = None
        if base > 0 and (previous_last is not None or len(group) >= 2):
            value = round(float(float(last["总收益指数"]) / base - 1), 4)
        is_current = (
            int(label[:4]) == as_of.year
            if frequency == "year"
            else label == as_of.strftime("%Y-%m")
        )
        results.append(
            {
                "label": label,
                "return": value,
                "start_date": first["净值日期"].date().isoformat(),
                "end_date": last["净值日期"].date().isoformat(),
                "observations": len(group),
                "is_partial": previous_last is None or is_current,
            }
        )
        previous_last = float(last["总收益指数"])
    return results


def _comparison_metrics(benchmark: dict) -> dict:
    """共同区间可比指标：基金与基准同起止日，超额已在 overview 内算好。

    绝不能用基金自身区间收益（period_return/fund_return）减基准收益，
    两端日期不同时差值没有同区间含义（审计批3第4条）。
    """
    return {
        "comparable_fund_return": benchmark["fund_return"],
        "benchmark_return": benchmark["period_return"],
        "excess_return": benchmark["excess_return"],
        "common_start_date": benchmark["common_start_date"],
        "common_end_date": benchmark["common_end_date"],
    }


def performance(code: str, period: ResearchPeriod, as_of: date | None = None) -> dict:
    today = as_of or datetime.now().date()
    base = overview_service.overview(code, period, today)
    selected, _, _, _ = select_nav(code, period, today)
    annualized = annualized_return(selected)
    benchmark = base["benchmark"]

    comparisons = []
    for item_period in ALL_PERIODS:
        item = overview_service.overview(code, item_period, today)
        item_selected, _, _, _ = select_nav(code, item_period, today)
        comparisons.append(
            {
                "period": item_period.value,
                "status": item["metric_status"],
                "sample_count": item["sample_count"],
                # fund_return/annualized 是基金自身区间口径，与共同区间分开标注。
                "fund_return": item["metrics"]["period_return"],
                "annualized_return": annualized_return(item_selected),
                **_comparison_metrics(item["benchmark"]),
            }
        )

    return {
        "code": base["code"],
        "name": base["name"],
        "period": period.value,
        "metric_status": base["metric_status"],
        "metrics": {
            "period_return": base["metrics"]["period_return"],
            "annualized_return": annualized,
            **_comparison_metrics(benchmark),
        },
        "curve": base["curve"],
        "annual_returns": _calendar_returns(selected, "year", today),
        "monthly_returns": _calendar_returns(selected, "month", today),
        "period_comparisons": comparisons,
        "coverage": {
            "data_start": base["data_start"],
            "data_end": base["data_end"],
            "sample_count": base["sample_count"],
            "matched_samples": benchmark["matched_samples"],
            "common_start_date": benchmark["common_start_date"],
            "common_end_date": benchmark["common_end_date"],
            "quality_status": base["quality_status"],
        },
        "source": base["source"],
        "benchmark_source": benchmark["source"],
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "definitions": [
            "基金自身区间累计收益 = 所选区间末总收益指数 / 所选区间初总收益指数 - 1（分红再投资口径），起止日为 dataStart 和 dataEnd。",
            "年化收益按基金自身区间首末真实日期做几何年化，365.25 天为一年；短区间年化不代表全年实际收益。",
            "共同区间为基金与沪深300参考基准对齐后的首末共同交易日（commonStartDate 至 commonEndDate），共同交易日不足两日时不计算可比收益。",
            "超额收益 = 共同区间基金收益 - 共同区间沪深300参考基准收益，两者使用完全相同的起止日，相减后舍入，不是基金合同基准超额。",
            "自然年/月首期若没有上一期期末基准，则仅计算所选区间内的收益并标记为不完整。",
        ],
    }


def downside_deviation(
    nav: pd.Series, dates: pd.Series | None = None
) -> float | None:
    """下行偏差：负超额收益对全部单日收益样本取均方，252 日年化。

    跨缺口的多日收益剔除（见 fund_service.daily_returns），
    不把缺失净值合并出的多日跌幅当单日下行样本年化。
    """
    values = pd.to_numeric(nav, errors="coerce").astype(float)
    if len(values) < 3 or not np.isfinite(values).all() or np.any(values <= 0):
        return None
    returns = fund_service.daily_returns(values, dates).to_numpy()
    if len(returns) < 2:
        return None
    downside = np.minimum(returns - RISK_FREE_DAILY, 0)
    return round(float(np.sqrt(np.mean(np.square(downside))) * np.sqrt(252)), 4)


def _drawdown_details(frame: pd.DataFrame) -> dict:
    empty = {
        "peak_date": None,
        "trough_date": None,
        "recovery_date": None,
        "drawdown_days": None,
        "recovery_days": None,
        "underwater_days": None,
        "recovery_status": "unavailable",
    }
    if len(frame) < 2:
        return empty
    dates = pd.to_datetime(frame["净值日期"]).reset_index(drop=True)
    nav = _basis_values(frame).reset_index(drop=True)
    running_peak = nav.cummax()
    drawdown = nav / running_peak - 1
    trough_position = int(drawdown.idxmin())
    if float(drawdown.iloc[trough_position]) >= 0:
        return {**empty, "drawdown_days": 0, "recovery_days": 0, "underwater_days": 0, "recovery_status": "no_drawdown"}
    # 从谷底向前查找，重复前高取离谷底最近的一次。
    peak_position = int(nav.iloc[trough_position::-1].idxmax())
    peak_value = float(nav.iloc[peak_position])
    recovered = nav.iloc[trough_position + 1 :]
    recovered = recovered[recovered >= peak_value]
    recovery_position = int(recovered.index[0]) if len(recovered) else None
    peak_date = dates.iloc[peak_position].date()
    trough_date = dates.iloc[trough_position].date()
    recovery_date = dates.iloc[recovery_position].date() if recovery_position is not None else None
    end_date = recovery_date or dates.iloc[-1].date()
    return {
        "peak_date": peak_date.isoformat(),
        "trough_date": trough_date.isoformat(),
        "recovery_date": recovery_date.isoformat() if recovery_date else None,
        "drawdown_days": (trough_date - peak_date).days,
        "recovery_days": (recovery_date - trough_date).days if recovery_date else None,
        "underwater_days": (end_date - peak_date).days,
        "recovery_status": "recovered" if recovery_date else "unrecovered",
    }


def _drawdown_curve(curve: list[dict]) -> list[dict]:
    if not curve:
        return []
    fund_peak = benchmark_peak = -math.inf
    points = []
    for point in curve:
        fund = float(point["fund"])
        benchmark = point.get("benchmark")
        fund_peak = max(fund_peak, fund)
        benchmark_peak = max(benchmark_peak, float(benchmark)) if benchmark is not None else benchmark_peak
        points.append(
            {
                "date": point["date"],
                "fund": round(fund / fund_peak - 1, 6),
                "benchmark": (
                    round(float(benchmark) / benchmark_peak - 1, 6)
                    if benchmark is not None
                    else None
                ),
            }
        )
    return points


def _series_risk(values: list[float], dates: list[str] | None = None) -> dict:
    array = np.asarray(values, dtype=float)
    if len(array) < 3 or not np.isfinite(array).all() or np.any(array <= 0):
        return {"volatility": None, "max_drawdown": None, "sharpe": None, "downside_deviation": None}
    # 共同交易日对齐后相邻点可能跨缺口（基金缺净值的日子基准
    # 点被剔除），多日收益不计入单日波动样本。
    returns = fund_service.daily_returns(
        pd.Series(array), pd.Series(dates) if dates else None
    ).to_numpy()
    if len(returns) < 2:
        return {"volatility": None, "max_drawdown": None, "sharpe": None, "downside_deviation": None}
    excess = returns - RISK_FREE_DAILY
    drawdown = array / np.maximum.accumulate(array) - 1
    downside = np.minimum(excess, 0)
    return {
        "volatility": round(float(returns.std() * np.sqrt(252)), 4),
        "max_drawdown": round(float(drawdown.min()), 4),
        "sharpe": (
            round(float(excess.mean() / excess.std() * np.sqrt(252)), 2)
            if excess.std() > 0
            else None
        ),
        "downside_deviation": round(float(np.sqrt(np.mean(np.square(downside))) * np.sqrt(252)), 4),
    }


def risk(code: str, period: ResearchPeriod, as_of: date | None = None) -> dict:
    today = as_of or datetime.now().date()
    base = overview_service.overview(code, period, today)
    selected, _, _, _ = select_nav(code, period, today)
    benchmark_points = [
        point for point in base["curve"] if point.get("benchmark") is not None
    ]
    benchmark_metrics = _series_risk(
        [float(point["benchmark"]) for point in benchmark_points],
        [point["date"] for point in benchmark_points],
    )

    changes = []
    for item_period in ALL_PERIODS:
        item = overview_service.overview(code, item_period, today)
        item_selected, _, _, _ = select_nav(code, item_period, today)
        changes.append(
            {
                "period": item_period.value,
                "status": item["metric_status"],
                "sample_count": item["sample_count"],
                "volatility": item["metrics"]["volatility"],
                "max_drawdown": item["metrics"]["max_drawdown"],
                "sharpe": item["metrics"]["sharpe"],
                "downside_deviation": (
                    downside_deviation(item_selected["总收益指数"], item_selected["净值日期"]) if len(item_selected) else None
                ),
            }
        )

    return {
        "code": base["code"],
        "name": base["name"],
        "period": period.value,
        "metric_status": base["metric_status"],
        "metrics": {**base["metrics"], "downside_deviation": downside_deviation(selected["总收益指数"], selected["净值日期"]) if len(selected) else None},
        "benchmark_metrics": benchmark_metrics,
        "drawdown": _drawdown_details(selected),
        "drawdown_curve": _drawdown_curve(base["curve"]),
        "period_comparisons": changes,
        "data_start": base["data_start"],
        "data_end": base["data_end"],
        "sample_count": base["sample_count"],
        "source": base["source"],
        "benchmark_source": base["benchmark"]["source"],
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "definitions": [
            "波动率 = 总收益指数单日收益率总体标准差 × √252；相邻净值间隔超过 4 个自然日的多日收益不计入单日样本。",
            "Sharpe 使用年化 2% 无风险利率，先折算为日利率，再按 252 个交易日年化。",
            "下行风险仅惩罚低于日无风险利率的收益，但对全部收益样本取均方后年化。",
            "最大回撤是净值相对历史峰值的最大跌幅；回撤持续与恢复时间是不同概念。",
            "尚未回到前高时恢复时间为 null，水下天数统计至区间末，不假设未来恢复。",
        ],
    }