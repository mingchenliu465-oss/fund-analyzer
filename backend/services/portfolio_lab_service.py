"""按用户给定的权重和假设金额，基于真实共同观测日模拟历史组合。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
import math

import numpy as np
import pandas as pd

from services import comparison_service, fund_service, research_service
from services.comparison_service import MIN_COMMON_OBSERVATIONS, RANGE_DAYS


REBALANCE = {"none": None, "monthly": "M", "quarterly": "Q", "yearly": "Y"}


class InvalidSimulationInput(ValueError):
    """请求参数不合法；与数据源/内部计算的 ValueError 区分，接口只把前者映射为 422。"""

DEFINITIONS = (
    "假设金额只用于历史情景模拟，代表用户设定的初始资金，不涉及真实持仓。",
    "共同区间取全部基金在请求范围内真实观测日的交集，不补零、不向前填充。",
    "使用完整历史上按分红再投资口径连乘的总收益指数，裁剪和对齐后不重新计算指数。",
    "采用份额法，首日按假设金额乘以目标权重、除以首日指数确定份额。份额不变时，权重随指数自然漂移。",
    "权重合计允许与 1 相差至多 0.001，不自动归一化。分配差额作为不计息余额，超出部分记负数。",
    "再平衡假设在新自然月、季或年的首个共同观测日收盘后按当日净值恢复目标权重，首日除外。"
    "不计费用、税费和申赎限制，不承诺真实可成交。",
    "权重快照记录首日、每次再平衡前及末日。若末日也再平衡，当日快照为调仓前权重，end_weight 为调仓后权重。",
    "单只贡献为各段调仓前期末价值与段初价值之差的合计除以假设金额。舍入前各基金贡献之和等于组合总收益率。",
    "年化收益按共同区间首尾自然日差和每年 365.25 天几何折算，日差非正或溢出时为空。",
    "波动率和相关性均剔除跨缺口的多日收益，包括任一基金有中间观测日被交集剔除的步进。"
    "年化波动率为组合单日收益样本标准差（ddof=1）乘以 √252，volatility_sample_count 少于 2 时为空。",
    "相关性为基金单日收益的 Pearson 相关系数，样本数见 sample_counts。少于 3 个样本或零方差（含浮点误差范围内）时为空，历史相关性不代表未来对冲效果。"
    "组合单日收益超出可表示范围时波动率为空，单只基金日收益溢出时涉及该基金的相关性为空，不删除极端样本后继续给出看似有效的指标。",
    "最大回撤和峰谷日期取自同一组合价值序列的最深回撤，最多列出三个回撤事件。",
    "年度起止日期为年内首末共同观测日，base_date 为收益基数日。收益以上年 12 月的末次共同观测价值为基数，"
    "首年用组合首日。上年末次观测不在 12 月、首年只有一个观测或缺上年基数时收益为空，不把跨缺口收益算作年度收益。"
    "1 月或 12 月缺少共同观测的年份标记为 partial。",
    "归一化曲线首日为 100。单项收益率或波动率超出可表示范围时返回空值。",
    "本历史模拟不构成买卖建议，也不预测未来。",
)


def _validate(codes, weights, range_key, rebalance, amount) -> None:
    if not codes or len(codes) != len(weights):
        raise InvalidSimulationInput("每只基金都须指定一个权重")
    if len(set(codes)) != len(codes):
        raise InvalidSimulationInput("基金代码重复")
    if any(not math.isfinite(w) or w <= 0 for w in weights):
        raise InvalidSimulationInput("权重必须为大于 0 的有限数值")
    # 十进制比较，避免把 0.999、1.001 等边界值误判为越界。
    total = sum(Decimal(str(w)) for w in weights)
    if abs(total - 1) > Decimal("0.001"):
        raise InvalidSimulationInput(f"权重合计为 {total}，须在 1 ± 0.001 内，请修改权重")
    if range_key not in RANGE_DAYS:
        raise InvalidSimulationInput("不支持的模拟区间，支持值为 " + "、".join(RANGE_DAYS))
    if rebalance not in REBALANCE:
        raise InvalidSimulationInput("不支持的再平衡方式，支持值为 " + "、".join(REBALANCE))
    if not math.isfinite(amount) or not 0.01 <= amount <= 1e9:
        raise InvalidSimulationInput("假设金额必须为 0.01 至 10 亿元的有限数值")


def _select(entry: dict, weight: float, start: date | None, as_of: date) -> tuple[dict, pd.Series | None]:
    """报告完整清洗历史的覆盖范围，再按观测日裁剪，保留自身日期以识别交集缺口。

    取数失败（frame 为 None）时区间内观测数未知，返回 None 而不是 0；
    未执行交集前 observations_common / dropped_by_intersection 同样为 None。
    """
    frame = entry.get("frame")
    reason = entry.get("unavailable_reason")
    count = len(frame) if frame is not None else None
    dates = None
    selected = None
    in_range = None
    range_start = range_end = None
    if frame is None:
        reason = reason or "净值数据不可用"
    else:
        try:
            dates = pd.DatetimeIndex(frame["净值日期"]).normalize()
            index = pd.Series(frame["总收益指数"].to_numpy(dtype=float), index=dates, name=entry["code"])
        except (KeyError, TypeError, ValueError):
            reason = reason or "净值数据结构异常，无法参与模拟"
            index = None
        if index is not None:
            index = index[~index.index.duplicated(keep="last")].sort_index()
            lower = pd.Timestamp(start) if start else None
            sliced = index.loc[lower:pd.Timestamp(as_of)]
            in_range = len(sliced)
            if in_range:
                range_start = sliced.index[0].date().isoformat()
                range_end = sliced.index[-1].date().isoformat()
            if not count or count < 2:
                reason = reason or "有效净值观测不足，至少需要 2 个观测"
            elif not np.isfinite(index).all() or (index <= 0).any():
                reason = reason or "总收益指数包含非有限或非正值"
            elif not reason:
                selected = sliced
    row = {
        "code": entry["code"],
        "name": entry.get("name"),
        "status": "unavailable" if reason else "available",
        "unavailable_reason": reason,
        "nav_status": entry.get("nav_status"),
        "data_start": dates.min().date().isoformat() if dates is not None and len(dates) else None,
        "data_end": dates.max().date().isoformat() if dates is not None and len(dates) else None,
        "observations_total": count,
        "observations_in_range": in_range,
        "in_range_start": range_start,
        "in_range_end": range_end,
        "observations_common": None,
        "dropped_by_intersection": None,
        "duplicates_removed": entry.get("duplicates_removed", 0),
        "invalid_rows_removed": entry.get("invalid_rows_removed", 0),
        "target_weight": weight,
        "start_weight": None,
        "end_weight": None,
        "end_value": None,
        "contribution": None,
        "standalone_total_return": None,
    }
    return row, selected


def _path(common: pd.DataFrame, weights: list[float], rebalance: str, amount: float) -> dict:
    """各段含结束日。先按旧份额估值和结算贡献，再按收盘价重置下一段份额。"""
    dates = common.index
    levels = common.to_numpy(dtype=float)
    target = np.array(weights, dtype=float)
    changes = set()
    if frequency := REBALANCE[rebalance]:
        periods = dates.to_period(frequency)
        changes = set(np.flatnonzero(periods[1:] != periods[:-1]) + 1)

    values = np.empty(len(common))
    values[0] = amount
    profit_terms: list[list[float]] = [[] for _ in target]
    snapshots = [{"date": dates[0].date().isoformat(), "weights": dict(zip(common.columns, weights))}]
    start = 0
    for end in sorted(changes | {len(common) - 1}):
        initial = target * values[start]
        shares = initial / levels[start]
        min_normal = 2.2250738585072014e-308
        if (initial <= 0).any() or (shares < min_normal).any() or not np.isfinite(shares).all():
            raise ValueError("份额计算下溢或溢出，无法可靠模拟")
        # 不改用户权重。保留分配差额，避免再平衡本身增减组合价值。
        balance = values[start] - math.fsum(initial)
        positions = levels[start + 1:end + 1] * shares
        values[start + 1:end + 1] = positions.sum(axis=1) + balance
        final = positions[-1]
        if (final < min_normal).any():
            # 持仓价值落入次正规数区间时精度已严重损失，继续调仓会算出虚假收益。
            raise ValueError("持仓价值下溢，无法可靠模拟")
        for i in range(len(target)):
            # 不先做 final-initial：极端涨跌后相减会灾难性消减，
            # 保留正负现金项用 fsum 稳定求和，舍入前贡献和才等于总收益。
            profit_terms[i].extend((float(final[i]), -float(initial[i])))
        if values[end] <= 0:
            raise ValueError("组合价值非正，无法继续计算收益")
        snapshots.append({
            "date": dates[end].date().isoformat(),
            "weights": dict(zip(common.columns, (final / values[end]).round(8).tolist())),
        })
        start = end

    if len(common) - 1 in changes:
        final = target * values[-1]
        balance = values[-1] - math.fsum(final)
    if not np.isfinite(values).all() or (values <= 0).any():
        raise ValueError("组合价值包含非正或非有限值，无法计算收益")
    return {
        "values": pd.Series(values, index=dates),
        "normalized": (values / amount * 100).tolist(),
        "end_values": final,
        "end_balance": float(balance),
        "contributions": np.array([math.fsum(terms) for terms in profit_terms]) / amount,
        "rebalance_dates": [dates[i].date().isoformat() for i in sorted(changes)],
        "weight_snapshots": snapshots,
    }


def _daily_samples(
    common: pd.DataFrame, selected: list[pd.Series], values: pd.Series,
) -> tuple[pd.DataFrame, pd.Series, set[int], bool]:
    gaps = fund_service.multi_day_gap_mask(pd.Series(common.index)).to_numpy(copy=True)
    gaps[0] = True  # 首日没有收益样本
    for own in selected:
        # 相邻共同日在原序列中的行号不连续，等价于 _common_results 的 gap_positions。
        gaps[1:] |= np.diff(own.index.get_indexer(common.index)) > 1
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        raw_fund = common.pct_change(fill_method=None)
        raw_portfolio = values.pct_change(fill_method=None)
    # 有效步进的收益溢出为 inf 时不能静默删样本：标记受影响基金与组合，
    # 调用方把对应指标置空。缺口步进不计入，也就不触发。
    overflow_funds = {
        i for i in range(raw_fund.shape[1])
        if np.isinf(raw_fund.iloc[~gaps, i].to_numpy(dtype=float)).any()
    }
    portfolio_overflow = bool(np.isinf(raw_portfolio.to_numpy(dtype=float)[~gaps]).any())
    fund_returns = raw_fund.loc[~gaps]
    portfolio_returns = raw_portfolio.loc[~gaps]
    return (
        fund_returns.where(np.isfinite(fund_returns)),
        portfolio_returns[np.isfinite(portfolio_returns)],
        overflow_funds,
        portfolio_overflow,
    )


def _correlation(returns: pd.DataFrame, overflow_funds: set[int] | None = None) -> dict:
    valid = returns.notna().astype(int)
    # 等比指数的单日涨幅可能只差几个浮点末位。先识别零方差，再按列缩放，
    # 避免极大收益的平方溢出导致 Pearson 系数被误报为零。原始样本数不变。
    scale = returns.abs().max()
    spread = returns.max() - returns.min()
    varying = spread > 2 * np.finfo(float).eps * scale.clip(lower=1)
    coefficients = returns.div(scale.where(varying)).corr(method="pearson", min_periods=3)
    overflow = overflow_funds or set()
    return {
        "codes": list(returns.columns),
        "matrix": [
            [
                None if i in overflow or j in overflow or not math.isfinite(r) else round(r, 6)
                for j, r in enumerate(row)
            ]
            for i, row in enumerate(coefficients.to_numpy().tolist())
        ],
        "sample_counts": (valid.T @ valid).to_numpy().tolist(),
    }


def _period_return(start: float, end: float, digits: int = 12) -> float | None:
    ratio = end / start
    return round(ratio - 1, digits) if math.isfinite(ratio) else None


def _yearly(values: pd.Series) -> list[dict]:
    rows = []
    previous = None
    for year, group in values.groupby(values.index.year):
        first, last = group.index[0], group.index[-1]
        base = base_date = None
        if previous is None and len(group) >= 2:
            base, base_date = float(group.iloc[0]), first
        elif previous is not None and previous.year == year - 1 and previous.month == 12:
            # 上年末次观测不在 12 月时，中间缺口未知，跨缺口收益不能算作本年度收益。
            base, base_date = float(values.loc[previous]), previous
        rows.append({
            "year": int(year),
            "return": _period_return(base, float(group.iloc[-1]), 6) if base is not None else None,
            "base_date": base_date.date().isoformat() if base_date is not None else None,
            "start_date": first.date().isoformat(),
            "end_date": last.date().isoformat(),
            "partial": first.month != 1 or last.month != 12,
        })
        previous = last
    return rows


def simulate_cleaned(
    entries: list[dict],
    weights: list[float] | dict[str, float],
    range_key: str,
    as_of: date,
    rebalance: str,
    amount: float,
    min_common: int = MIN_COMMON_OBSERVATIONS,
) -> dict:
    """固定历史的纯计算入口。单只基金也可复核，接口另行限制为 2-6 只。"""
    codes = [entry["code"] for entry in entries]
    if isinstance(weights, dict):
        if set(weights) != set(codes):
            raise InvalidSimulationInput("基金代码与权重不匹配")
        weights = [weights[code] for code in codes]
    _validate(codes, weights, range_key, rebalance, amount)
    if min_common < 2:
        raise InvalidSimulationInput("至少需要 2 个共同观测")
    days = RANGE_DAYS[range_key]
    start = as_of - timedelta(days=days) if days is not None else None
    funds, selected, failures = [], [], []
    for entry, weight in zip(entries, weights):
        row, index = _select(entry, weight, start, as_of)
        funds.append(row)
        if index is None:
            failures.append(f"{row['code']}：{row['unavailable_reason']}")
        else:
            selected.append(index)

    result = {
        "status": "not_comparable",
        "reason": None,
        "requested_range": range_key,
        "requested_start_date": start.isoformat() if start else None,
        "requested_end_date": as_of.isoformat(),
        "common_start_date": None,
        "common_end_date": None,
        "common_observations": None,
        "min_common_observations": min_common,
        "rebalance": rebalance,
        "rebalance_dates": [],
        "hypothetical_amount": amount,
        "funds": funds,
        "metrics": None,
        "drawdown_episodes": [],
        "yearly": [],
        "series": [],
        "weight_snapshots": [],
        "correlation": None,
        "definitions": list(DEFINITIONS),
    }
    if failures:
        result["reason"] = "无法模拟完整组合。不可用基金：" + "；".join(failures)
        return result

    common = pd.concat(selected, axis=1, join="inner").sort_index()
    dates = common.index.date.tolist()
    if dates:
        result["common_start_date"] = dates[0].isoformat()
        result["common_end_date"] = dates[-1].isoformat()
    result["common_observations"] = len(dates)
    for row in funds:
        row["observations_common"] = len(dates)
        row["dropped_by_intersection"] = row["observations_in_range"] - len(dates)
    if len(dates) < min_common:
        result["reason"] = f"共同观测数为 {len(dates)}，至少需要 {min_common} 个共同观测才能模拟"
        return result

    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            path = _path(common, weights, rebalance, amount)
    except (FloatingPointError, OverflowError):
        result["reason"] = "组合份额、价值或归一化指数计算溢出，无法模拟"
        return result
    except ValueError as exc:
        result["reason"] = str(exc)
        return result

    values = path["values"]
    end = float(values.iloc[-1])
    daily, portfolio_daily, overflow_funds, portfolio_overflow = _daily_samples(common, selected, values)
    volatility = None
    if len(portfolio_daily) >= 2 and not portfolio_overflow:
        # 先按最大绝对收益缩放再算标准差，避免中间平方溢出把可表示的波动率误报为空。
        scale = float(portfolio_daily.abs().max())
        if scale == 0:
            volatility = 0.0
        else:
            with np.errstate(over="ignore", invalid="ignore"):
                vol = float((portfolio_daily / scale).std(ddof=1)) * scale * math.sqrt(252)
            if math.isfinite(vol):
                volatility = round(vol, 6)
    episodes = comparison_service.drawdown_episodes(dates, values.tolist(), top_n=3)
    deepest = episodes[0] if episodes else None
    nav = pd.DataFrame({"净值日期": common.index, "总收益指数": values.to_numpy()})
    for i, row in enumerate(funds):
        end_value = float(path["end_values"][i])
        row.update(
            start_weight=weights[i],
            end_weight=round(end_value / end, 8),
            end_value=round(end_value, 2),
            contribution=round(float(path["contributions"][i]), 6),
            standalone_total_return=_period_return(float(common.iat[0, i]), float(common.iat[-1, i])),
        )
    result.update(
        status="ok",
        rebalance_dates=path["rebalance_dates"],
        weight_snapshots=path["weight_snapshots"],
        metrics={
            "start_value": round(amount, 2),
            "end_value": round(end, 2),
            "start_balance": round(amount - math.fsum(w * amount for w in weights), 2),
            "end_balance": round(path["end_balance"], 2),
            "total_return": _period_return(amount, end),
            "annualized_return": research_service.annualized_return(nav),
            "annualized_volatility": volatility,
            "volatility_sample_count": len(portfolio_daily),
            "max_drawdown": deepest["max_drawdown"] if deepest else 0.0,
            "max_drawdown_peak_date": deepest["peak_date"] if deepest else None,
            "max_drawdown_trough_date": deepest["trough_date"] if deepest else None,
        },
        drawdown_episodes=episodes,
        yearly=_yearly(values),
        correlation=_correlation(daily, overflow_funds),
        series=[
            {"date": day.isoformat(), "value": round(v, 2), "normalized": round(normalized, 4)}
            for day, v, normalized in zip(dates, values, path["normalized"])
        ],
    )
    return result


def simulate(
    codes: list[str], weights: list[float], range_key: str, rebalance: str, amount: float,
    as_of: date | None = None,
) -> dict:
    """先校验再取数。名录不可用时仍按代码查询历史净值，名称保留为空。"""
    _validate(codes, weights, range_key, rebalance, amount)
    today = as_of or datetime.now().date()
    try:
        names = {fund.code: fund.name for fund in fund_service.list_all()}
    except Exception:
        names = {}
    entries = [comparison_service._load_entry(code, names.get(code)) for code in codes]
    result = simulate_cleaned(entries, weights, range_key, today, rebalance, amount)
    result["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    return result
