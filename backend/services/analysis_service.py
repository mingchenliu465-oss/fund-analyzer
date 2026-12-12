"""分析数据服务：回撤、同类对比、排名、组合概览、资金流向、AI 解读。"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import akshare as ak
import numpy as np
import pandas as pd

from services.fund_service import _call_akshare

from models.analysis import (
    AICommentary,
    AllocationItem,
    ConfidenceInterval,
    FlowPeriod,
    FundFlow,
    FundStatisticsAudit,
    HoldStructure,
    HoldStructurePoint,
    PeerComparison,
    PortfolioOverview,
    ReturnRanking,
    ReturnOutlier,
)
from models.market import DrawdownPoint, NavPeriod, period_to_days
from services import fund_service

logger = logging.getLogger(__name__)


def _valid_block_starts(sample_size: int, block_size: int, break_before: set[int]) -> np.ndarray:
    """循环区块的合法起点：区块（环绕）不得跨越数据缺口断点。

    break_before 是收益数组中新数据段的起始下标。无断点时全部起点合法
    （纯循环区块）；有断点时，凡区块内部包含断点的起点一律排除，
    避免把缺口两侧不相邻的收益拼成连续区块。
    """
    starts = []
    for start in range(sample_size):
        positions = {(start + offset) % sample_size for offset in range(1, block_size)}
        if positions & break_before:
            continue
        starts.append(start)
    return np.asarray(starts, dtype=np.int64)


def _bootstrap_volatility_ci(
    returns: np.ndarray, code: str, break_before: set[int] | None = None
) -> ConfidenceInterval | None:
    """用循环区块 Bootstrap（固定种子 RNG 独立抽取区块起点）估计年化波动率区间。

    净值收益有时间相关性，因此每次抽样保留短连续区块，越过序列末尾时从头继续。
    固定种子使同一基金、同一份数据的结果可复现。break_before 标记数据缺口
    后的新段起点，区块不跨缺口；合法起点为空时返回 None。
    """
    sample_size = len(returns)
    if sample_size < 20 or not np.isfinite(returns).all():
        return None

    block_size = max(2, round(sample_size ** (1 / 3)))
    # 有缺口断点时，序列首尾同样不相邻：把下标 0 也视为断点，
    # 禁止环绕区块把尾段与首段拼成连续区块。
    breaks = set(break_before or set())
    if breaks:
        breaks.add(0)
    valid_starts = _valid_block_starts(sample_size, block_size, breaks)
    # 任一观测若无法进入任何合法区块（如孤立短段中的极端收益），
    # Bootstrap 样本会系统性漏掉它、严重低估波动区间；合法起点过少
    # 也会退化成重复抽同一区块。两种情况都判不可用，不输出假区间。
    covered = {
        (int(start) + offset) % sample_size
        for start in valid_starts
        for offset in range(block_size)
    }
    if len(valid_starts) < 5 or len(covered) < sample_size:
        return None
    seed = 20_261_005 + sum(ord(char) for char in code)
    estimates = np.empty(600, dtype=float)
    offsets = np.arange(block_size)
    block_count = (sample_size + block_size - 1) // block_size
    rng = np.random.default_rng(seed)
    starts = valid_starts[rng.integers(0, len(valid_starts), size=(len(estimates), block_count))]

    for index, block_starts in enumerate(starts):
        positions = (block_starts[:, None] + offsets).reshape(-1)[:sample_size] % sample_size
        estimates[index] = float(np.std(returns[positions], ddof=0) * np.sqrt(252))

    lower, upper = np.quantile(estimates, [0.025, 0.975])
    return ConfidenceInterval(lower=round(float(lower), 6), upper=round(float(upper), 6))


def statistics_audit(
    code: str, period: NavPeriod = NavPeriod.ONE_YEAR,
) -> FundStatisticsAudit:
    """审计累计净值数据并标记极端收益，不改写或删除任何观测。"""
    upper = code.strip().upper()
    raw = fund_service.nav_history(upper)
    if raw.empty:
        return FundStatisticsAudit(
            code=upper, period=period.value, status="unavailable", observations=0,
            valid_returns=0, duplicate_dates=0, non_positive_navs=0,
            data_start=None, data_end=None, outliers=[], volatility_ci=None,
            notes=["暂无可用累计净值数据，无法进行统计诊断。"],
        )

    frame = raw.copy()
    frame["净值日期"] = pd.to_datetime(frame["净值日期"], errors="coerce")
    frame = frame.dropna(subset=["净值日期"])
    today = pd.Timestamp.now().normalize()
    cutoff = today - pd.Timedelta(days=period_to_days(period))
    # 未来日期不是真实观测（与 overview/research 的 as_of 上界一致），
    # 不得进入 data_end 与收益样本。
    frame = frame[(frame["净值日期"] >= cutoff) & (frame["净值日期"] < today + pd.Timedelta(days=1))].copy()
    if frame.empty:
        return FundStatisticsAudit(
            code=upper, period=period.value, status="unavailable", observations=0,
            valid_returns=0, duplicate_dates=0, non_positive_navs=0,
            data_start=None, data_end=None, outliers=[], volatility_ci=None,
            notes=["选定周期内没有可用累计净值数据。"],
        )

    basis = pd.to_numeric(
        fund_service.total_return_series(frame, is_etf=fund_service._is_etf_code(upper)),
        errors="coerce",
    )
    duplicate_dates = int(frame["净值日期"].duplicated().sum())
    # inf 同样是无效净值：只查 <=0 会让 inf 进入收益样本并把状态报成 available。
    non_positive_navs = int((basis.isna() | (basis <= 0) | ~np.isfinite(basis)).sum())
    usable = frame.assign(_basis=basis)
    usable = usable[usable["_basis"].notna() & (usable["_basis"] > 0) & np.isfinite(usable["_basis"])]
    usable = usable.sort_values("净值日期").drop_duplicates("净值日期", keep="last")
    # 跨缺口收益是多日累计，不能当作单日收益计入波动率，排除并
    # 标记断点。缺口判定用交易日历区分长假期（合法单步，保留）
    # 与数据缺失（剔除），日历不可用时退回间隔 >4 天保守规则。
    max_gap_days = fund_service.MAX_DAILY_GAP_DAYS
    spacings = usable["净值日期"].dt.normalize().diff().dt.days
    across_gap = fund_service.multi_day_gap_mask(usable["净值日期"])
    # 低频披露（如周频净值）时每个收益都是多日收益，按日频 sqrt(252)
    # 年化会系统性高估波动率；中位间隔明显大于 1 天时停算置信区间。
    median_spacing = float(spacings.dropna().median()) if len(spacings.dropna()) else 1.0
    low_frequency = median_spacing > 1.5
    excluded_count = int(across_gap.sum())
    raw_returns = usable["_basis"].pct_change(fill_method=None)
    returns = raw_returns.mask(across_gap).dropna()
    # Bootstrap 区块不得跨数据缺口：记录收益数组中新数据段的起始下标。
    # 与 returns 的构造同步：跨缺口行排除，pct_change 的 NaN 行同样不计数，
    # 保证 break_before 下标与 returns 数组严格对齐。
    break_before: set[int] = set()
    kept = 0
    pending_break = False
    gap_flags = across_gap.fillna(False).to_numpy(dtype=bool)
    raw_values = raw_returns.to_numpy(dtype=float)
    for position in range(1, len(usable)):
        if gap_flags[position]:
            pending_break = True
            continue
        if not np.isfinite(raw_values[position]):
            continue
        if pending_break and kept > 0:
            break_before.add(kept)
        pending_break = False
        kept += 1

    outliers: list[ReturnOutlier] = []
    if len(returns) >= 5:
        median = float(returns.median())
        mad = float((returns - median).abs().median())
        if mad > 0:
            z_scores = 0.6745 * (returns - median) / mad
            flagged = z_scores[z_scores.abs() > 6.0]
            for row_index, score in flagged.iloc[:20].items():
                outliers.append(ReturnOutlier(
                    date=usable.loc[row_index, "净值日期"].strftime("%Y-%m-%d"),
                    return_pct=round(float(returns.loc[row_index]), 6),
                    modified_z_score=round(float(score), 3),
                ))

    returns_array = returns.to_numpy(dtype=float)
    notes = [
        "收益、异常标记和波动率均以分红再投资的总收益指数为基准。",
        "异常点仅提示复核，未被删除或修正。",
        "波动率区间使用循环区块 Bootstrap（固定种子 RNG 独立抽取区块起点），置信水平为 95%，结果可复现。",
    ]
    if excluded_count:
        notes.append(
            f"排除 {excluded_count} 个跨缺口收益，未计入波动率和异常标记"
            "（相邻有效净值之间缺失交易日，或日历不可用时间隔超过 "
            f"{max_gap_days} 个自然日）。"
        )
    volatility_ci = (
        None if low_frequency else _bootstrap_volatility_ci(returns_array, upper, break_before)
    )
    if low_frequency:
        notes.append(
            f"净值披露间隔中位数为 {median_spacing:.0f} 个自然日，非日频序列，"
            "暂不按日频口径计算波动率置信区间。"
        )
    elif len(returns_array) < 20:
        notes.append("有效日收益少于 20 个，暂不计算波动率置信区间。")
    elif volatility_ci is None:
        notes.append("日收益含非有限值或数据缺口后无合法区块，暂不计算波动率置信区间。")

    status = "review" if duplicate_dates or non_positive_navs or outliers else "available"
    if len(returns) < 2:
        status = "insufficient"
        notes.append("有效日收益不足，诊断结果仅供数据完整性参考。")
    return FundStatisticsAudit(
        code=upper,
        period=period.value,
        status=status,
        observations=len(frame),
        valid_returns=len(returns),
        duplicate_dates=duplicate_dates,
        non_positive_navs=non_positive_navs,
        data_start=usable["净值日期"].min().strftime("%Y-%m-%d") if not usable.empty else None,
        data_end=usable["净值日期"].max().strftime("%Y-%m-%d") if not usable.empty else None,
        outliers=outliers,
        volatility_ci=volatility_ci,
        notes=notes,
    )


def drawdown(code: str, period: NavPeriod = NavPeriod.ONE_YEAR) -> list[DrawdownPoint]:
    """基于净值序列计算滚动回撤，并按 period 聚合展示。"""
    upper = code.strip().upper()
    df = fund_service.nav_history(upper)
    if df.empty:
        return []

    cutoff = datetime.now() - timedelta(days=period_to_days(period))
    df = df[df["净值日期"] >= cutoff].copy()
    if df.empty:
        return []
    if len(df) < 2:
        # 周期内只剩 1 个点：回撤无从定义，与空帧路径一致返回 []
        # （条目 3 的 Bug B：total_return_series 要求 >= 2 点，
        # 未捕获的 ValueError 会让接口返 500）。
        return []

    df = df.sort_values("净值日期").reset_index(drop=True)
    df["净值日期"] = pd.to_datetime(df["净值日期"])
    # 回撤必须基于总收益指数：单位净值在除息日跳水是分红，不是
    # 回撤；累计净值比值又会系统性压缩回撤幅度。
    df["收益基准"] = fund_service.total_return_series(
        df, is_etf=fund_service._is_etf_code(upper)
    ).astype(float)

    # 按 period 聚合：取每个桶内的最大回撤（最负值）
    if period in (NavPeriod.ONE_YEAR, NavPeriod.THREE_YEAR, NavPeriod.MONTHLY, NavPeriod.YEARLY):
        df["bucket"] = df["净值日期"].dt.to_period("M")
        date_format = "%Y-%m"
    elif period in (NavPeriod.SIX_MONTH, NavPeriod.THREE_MONTH, NavPeriod.WEEKLY):
        df["bucket"] = df["净值日期"].dt.to_period("W")
        date_format = "%Y-%m-%d"
    else:
        df["bucket"] = df["净值日期"].dt.to_period("D")
        date_format = "%Y-%m-%d"

    points: list[DrawdownPoint] = []
    global_peak = 0.0
    for bucket, group in df.groupby("bucket", sort=True):
        nav_values = group["收益基准"].values
        bucket_max_dd = 0.0
        for v in nav_values:
            if v > global_peak:
                global_peak = v
            if global_peak > 0:
                dd = (v - global_peak) / global_peak
                if dd < bucket_max_dd:
                    bucket_max_dd = dd
        label = bucket.strftime(date_format)
        points.append(DrawdownPoint(date=label, drawdown=round(bucket_max_dd, 4)))
    return points


def _rank_df_from_fund_service() -> pd.DataFrame:
    """复用 fund_service 已抓到的榜单快照换算成 rank_df。

    fund_service 的排行榜与本模块的 rank_df 拉的是同一组上游表
    （fund_open_fund_rank_em + fund_exchange_rank_em），两处各拉一遍
    纯属浪费且多一倍失败概率。快照是 FundSummary 列表：近一年收益是
    小数（0.25 = 25%），换算回 rank_df 的百分比口径（×100）；
    没有近一年收益或收益为 0 的条目与本模块自身的过滤口径一致，如实跳过。
    没有快照时返回空表。
    """
    columns = ["基金代码", "基金简称", "近1年", "source"]
    try:
        snapshot = fund_service.rankings_snapshot()
    except Exception:
        return pd.DataFrame(columns=columns)
    rows = [
        {
            "基金代码": f.code,
            "基金简称": f.name,
            "近1年": f.one_year_return * 100,
            "source": "open",
        }
        for f in snapshot
        if f.one_year_return is not None and f.one_year_return != 0
    ]
    df = pd.DataFrame(rows, columns=columns)
    if df.empty:
        return df
    df = df.drop_duplicates(subset=["基金代码"], keep="first")
    return df.sort_values("近1年", ascending=False).reset_index(drop=True)


def _load_rank_df() -> pd.DataFrame:
    """加载开放式基金与场内 ETF 排名数据。

    优先复用 fund_service 的榜单快照（同一组上游表，避免重复抓取）；
    没有快照时才自己并行调用两个排行榜接口（原串行最坏 20s+）；
    自己抓取也失败时再回退一次快照（可能刚被后台刷新填上），仍为空
    才返回空表，由上游 peers/ranking 返回空结果，前端显示"暂无数据"。
    绝不使用硬编码基金池伪造排名。
    """
    cache_key = "rank_df"
    cached = fund_service._get_cache(cache_key)
    if cached is not None:
        return cached

    reused = _rank_df_from_fund_service()
    if not reused.empty:
        fund_service._set_cache(cache_key, reused, ttl=1800)
        return reused

    with ThreadPoolExecutor(max_workers=2) as _ex:
        _f_open = _ex.submit(_call_akshare, ak.fund_open_fund_rank_em, timeout=25)
        _f_etf = _ex.submit(_call_akshare, ak.fund_exchange_rank_em, timeout=25)
        try:
            open_df = _f_open.result()
            open_df = open_df[["基金代码", "基金简称", "近1年"]].copy()
            open_df["source"] = "open"
        except Exception:
            open_df = pd.DataFrame(columns=["基金代码", "基金简称", "近1年", "source"])

        try:
            etf_df = _f_etf.result()
            etf_df = etf_df[["基金代码", "基金简称", "近1年"]].copy()
            etf_df["source"] = "etf"
        except Exception:
            etf_df = pd.DataFrame(columns=["基金代码", "基金简称", "近1年", "source"])

    df = pd.concat([open_df, etf_df], ignore_index=True)
    df["近1年"] = pd.to_numeric(df["近1年"], errors="coerce")
    # 过滤无效收益数据（NaN、0、极端异常值），确保排名基于有效基金
    df = df[df["近1年"].notna() & (df["近1年"] != 0)]
    df = df.drop_duplicates(subset=["基金代码"], keep="first")
    df = df.sort_values("近1年", ascending=False).reset_index(drop=True)

    if df.empty:
        # 自己抓取失败：回退到 fund_service 榜单快照换算（可能刚刷新出来）。
        reused = _rank_df_from_fund_service()
        if not reused.empty:
            fund_service._set_cache(cache_key, reused, ttl=1800)
            return reused
        # 排行榜数据源不可用：返回空表。不构造任何替代排名数据。
        # 空表不写缓存：启动预热可能抢在榜单快照就绪之前跑到这里，
        # 把空钉住 60 秒会让前端的耐心重试整段窗口都吃到空结果；
        # 不缓存则下一次调用立刻重试（优先复用快照，成本低）。
        return df

    fund_service._set_cache(cache_key, df, ttl=1800)
    return df


def _rank_dict() -> dict[str, float]:
    """把排名 DataFrame 转成 code -> 近1年收益(小数) 的字典。排除无效收益。"""
    df = _load_rank_df()
    return {
        str(row["基金代码"]): float(row["近1年"]) / 100
        for _, row in df.iterrows()
        if pd.notna(row["近1年"]) and float(row["近1年"]) != 0
    }


def peers(code: str) -> list[PeerComparison]:
    """返回与目标基金同类型的几只基金对比。"""
    upper = code.strip().upper()

    funds = fund_service.list_all()
    target = next((f for f in funds if f.code == upper), None)
    if target is None:
        return []

    rank_map = _rank_dict()
    target_return = rank_map.get(upper, target.one_year_return)
    if target_return is None:
        return []

    # 同类候选
    candidates = [
        f
        for f in funds
        if f.code != upper
        and (f.type == target.type or (target.type == "ETF" and "ETF" in f.type))
    ]

    # 选择与目标收益最接近的基金
    # 只保留有真实近一年收益的同类基金。凑不够 4 只就返回更少，
    # 绝不用 0.0 收益填补空位、也不用"热度"补足数量。
    candidates_with_return = [
        (f, rank_map[f.code]) for f in candidates if f.code in rank_map
    ]
    candidates_with_return.sort(key=lambda x: abs(x[1] - target_return))
    selected = [f for f, _ in candidates_with_return[:4]]

    results: list[PeerComparison] = []
    for f in selected:
        one_year = rank_map.get(f.code)
        results.append(
            PeerComparison(
                code=f.code,
                name=f.name,
                type=f.type,
                one_year_return=one_year,
                volatility=None,
                sharpe=None,
                risk_level=f.risk_level,
            )
        )
    return results


def ranking(code: str) -> ReturnRanking:
    """按近一年收益排名。仅统计有效收益的基金。"""
    upper = code.strip().upper()
    df = _load_rank_df()  # 已过滤 NaN 和零值
    total = len(df)
    if total == 0:
        return ReturnRanking(rank=0, total=0, percentile=None)

    # 使用 index 快速定位（DataFrame 按近1年降序排列）
    positions = df.index[df["基金代码"] == upper].tolist()
    if positions:
        rank = int(positions[0]) + 1
        percentile = round(rank / total * 100)
    else:
        # 基金不在排名列表中（可能是冷门基金或数据缺失）
        return ReturnRanking(rank=0, total=total, percentile=None)
    return ReturnRanking(rank=rank, total=total, percentile=percentile)


def portfolio() -> PortfolioOverview:
    """组合概览：由 /api/portfolio 提供真实持仓数据，此接口保留但返回空。"""
    return PortfolioOverview(
        total_assets=None,
        today_return=None,
        today_return_pct=None,
        cumulative_return=None,
        cumulative_return_pct=None,
        allocation=[],
        risk_level=None,
        risk_score=None,
    )


def hold_structure() -> HoldStructure:
    """全市场机构/个人持有比例趋势。

    数据来源：akshare fund_hold_structure_em()，为全市场汇总数据，
    非单只基金数据。用于了解整体市场情绪和机构参与度趋势。
    """
    cache_key = "hold_structure"
    cached = fund_service._get_cache(cache_key)
    if cached is not None:
        return cached

    points: list[HoldStructurePoint] = []
    try:
        df = _call_akshare(ak.fund_hold_structure_em, timeout=15)
        logger.info("hold_structure: got %d rows, columns=%s", len(df), list(df.columns))

        # akshare 列名可能使用 "比列"（列）而非 "比例"（例），做列名映射
        col_map: dict[str, str] = {}
        for col in df.columns:
            if "截止日期" in col or "日期" in col:
                col_map["date"] = col
            elif "基金家数" in col or "家数" in col:
                col_map["funds"] = col
            elif "机构" in col and ("持有" in col or "占比" in col):
                col_map["inst"] = col
            elif "个人" in col and ("持有" in col or "占比" in col):
                col_map["indv"] = col
            elif "内部" in col and ("持有" in col or "占比" in col):
                col_map["intl"] = col
            elif "总份额" in col or "份额" in col:
                col_map["shares"] = col

        # 必须六个字段全部映射成功才产出数据点。
        # 原实现在列名没匹配全时只打一条 warning，然后继续用 col_map.get(k, "")
        # 去取值 —— 取不到就回退 0（`float(... or 0)`），于是"取不到机构持有比例"
        # 被显示成"机构持有 0%"，一个看起来真实但完全错误的持仓结构。
        required_keys = ("date", "funds", "inst", "indv", "intl", "shares")
        missing_keys = [key for key in required_keys if key not in col_map]
        if missing_keys:
            logger.warning(
                "hold_structure: column mapping incomplete (missing %s, found %s); "
                "refusing to emit zero-filled points",
                missing_keys, list(col_map.keys()),
            )
        else:
            for _, row in df.iterrows():
                try:
                    points.append(HoldStructurePoint(
                        date=str(row.get(col_map["date"], ""))[:10],
                        fund_count=int(row.get(col_map["funds"], 0) or 0),
                        institution_pct=float(row.get(col_map["inst"], 0) or 0),
                        individual_pct=float(row.get(col_map["indv"], 0) or 0),
                        internal_pct=float(row.get(col_map["intl"], 0) or 0),
                        total_shares=float(row.get(col_map["shares"], 0) or 0),
                    ))
                except (ValueError, TypeError):
                    continue
    except Exception as exc:
        logger.warning("hold_structure fetch failed: %s", exc)

    result = HoldStructure(
        points=points,
        note="全市场汇总数据（非单只基金），用于了解机构/个人持仓趋势。数据来源：天天基金/东方财富。",
    )
    fund_service._set_cache(cache_key, result, ttl=7200)  # 2 小时缓存
    return result


def flow(code: str) -> FundFlow:
    """资金流向：暂无真实数据源，返回空（后续阶段接入）。"""
    return FundFlow(code=code.strip().upper(), periods=[])


def commentary(code: str) -> AICommentary:
    """基于真实指标的数据分析摘要（非 AI 生成）。

    根据基金的实际收益率、回撤、波动率、Sharpe 比率等指标，
    生成结构化的分析文本。所有数据均来自真实计算。
    """
    upper = code.strip().upper()
    try:
        fund = fund_service.get_by_code(upper)
    except Exception:
        return AICommentary(
            performance=f"未找到基金代码 {upper} 的数据。",
            risk_warning="暂无数据",
            suitable_for="暂无数据",
            suggestion="请确认基金代码是否正确。",
        )

    name = fund.name
    ftype = fund.type
    ret_1y = fund.one_year_return
    m = fund.metrics
    dd_str = f"{m.max_drawdown * 100:.1f}%"
    vol_str = f"{m.volatility * 100:.1f}%" if m.volatility is not None else None
    # 收益序列方差为 0 时夏普无定义（后端返回 None）。不得格式化成 "0.00"，
    # 也不得直接 f-string 格式化（会对 None 抛 TypeError）。
    sharpe_str = f"{m.sharpe:.2f}" if m.sharpe is not None else None

    # ── 收益描述 ──
    # 近一年收益需要 >= 365 天历史。成立不足一年、或已终止的基金没有这个数，
    # 必须如实说明"数据不足"：既不能用 0 顶替，也不能因缺失而崩溃。
    if ret_1y is None:
        perf = f"{name} 历史数据不足一年，暂无可用的近一年收益率。"
    else:
        ret_str = f"{ret_1y * 100:+.2f}%"
        # 只陈述**真实算出来的近一年收益率**本身。
        # 原文案里的"显著跑赢同类平均"/"处于同类中等水平"断言了一个同业基准，
        # 但本函数只调用过 get_by_code()，从未取过任何同类数据 —— 那是编造比较。
        # 需要真实同业对比请走 /api/analysis/peers（那里的对比基于真实榜单）。
        if ret_1y > 0.20:
            perf = f"{name} 近一年收益率 {ret_str}，涨幅明显。"
        elif ret_1y > 0.05:
            perf = f"{name} 近一年收益率 {ret_str}，录得正收益。"
        elif ret_1y > 0:
            perf = f"{name} 近一年收益率 {ret_str}，收益偏保守。"
        elif ret_1y > -0.10:
            perf = f"{name} 近一年收益率 {ret_str}，短期承压。"
        else:
            perf = f"{name} 近一年收益率 {ret_str}，跌幅较大。"

    # ── 风险描述 ──
    risks = []
    if m.max_drawdown < -0.30:
        risks.append(f"最大回撤 {dd_str}，回撤幅度较大")
    elif m.max_drawdown < -0.10:
        risks.append(f"最大回撤 {dd_str}")
    else:
        risks.append(f"最大回撤 {dd_str}")

    if m.volatility is None:
        risks.append("年化波动率数据不足，暂无法计算")
    elif m.volatility > 0.25:
        risks.append(f"年化波动率 {vol_str}，波动较高")
    elif m.volatility > 0.10:
        risks.append(f"年化波动率 {vol_str}，波动适中")
    else:
        risks.append(f"年化波动率 {vol_str}，波动较低")

    risk_warning = "；".join(risks) + "。"

    # ── 历史风险特征（字段名 suitable_for 为接口兼容保留）──
    # 产品红线：不判断适合哪类投资者、不给仓位/定投/观望等行动建议，
    # 只陈述由真实年化波动率推导的风险等级与历史指标事实。
    # 绝不使用 risk_score：它没有可复现定义，已一律不可用。
    if m.risk_level:
        suitable_for = (
            f"风险等级为「{m.risk_level}」（由年化波动率 {vol_str} 推导）；"
            f"样本期内最大回撤 {dd_str}。以上为历史指标描述。"
        )
    else:
        suitable_for = "风险指标数据不足，暂无法描述历史风险特征。"

    # ── 指标说明（字段名 suggestion 为接口兼容保留）──
    if ftype in ("货币型", "债券型"):
        suggestion = f"该基金类型为{ftype}。上述指标基于历史净值计算，统计结果受样本区间及数据完整性影响。"
    elif m.sharpe is None:
        # 夏普无定义时不得套用"风险收益比较低"的判断 —— 那是算不出来的结论。
        suggestion = "夏普比率无定义（收益序列方差为 0），暂无法计算风险调整后收益。"
    elif m.sharpe > 0.5:
        suggestion = f"Sharpe 比率 {sharpe_str}，风险调整后收益尚可（历史区间计算）。"
    elif m.sharpe > 0:
        suggestion = f"Sharpe 比率 {sharpe_str}，风险调整后收益偏低（历史区间计算）。"
    else:
        suggestion = f"Sharpe 比率 {sharpe_str}，风险收益比较低（历史区间计算）。"

    return AICommentary(
        performance=perf,
        risk_warning=risk_warning,
        suitable_for=suitable_for,
        suggestion=suggestion,
    )
