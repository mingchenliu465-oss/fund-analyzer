from fastapi import APIRouter, HTTPException, Query

from models.fund import FundDetail, FundSummary
from models.market import NavPeriod, NavPoint, period_to_days
from services import fund_service, portfolio_service

router = APIRouter(prefix="/funds", tags=["funds"])


@router.get("/search", response_model=list[FundSummary])
def search_funds(q: str = Query(..., min_length=1, description="基金代码或名称")):
    return fund_service.search(q)


@router.get("", response_model=list[FundSummary])
def list_funds(
    q: str | None = Query(default=None, description="可选搜索关键词"),
    limit: int = Query(default=1000, ge=1, le=5000, description="返回数量上限"),
):
    """返回基金列表。提供 q 时按代码/名称搜索，否则返回前 limit 条。"""
    if q:
        return fund_service.search(q)[:limit]
    return fund_service.list_all()[:limit]


@router.get("/rankings", response_model=list[FundSummary])
def fund_rankings(limit: int = Query(default=10, ge=1, le=50)):
    """近一年收益排行榜。"""
    return fund_service.rankings(limit)


@router.get("/popular", response_model=list[FundSummary])
def popular_funds(limit: int = Query(default=6, ge=1, le=20)):
    """热门基金。"""
    return fund_service.popular(limit)


@router.get("/recently-watched", response_model=list[FundSummary])
def recently_watched():
    """从持仓记录提取最近关注的基金（最多 6 只），返回 FundSummary。

    数据流：
    1. 读取 portfolio 活跃持仓 → 提取基金代码（去重，最多 6 个）
    2. 从已缓存的基金列表 (_load_fund_list, TTL 1h) 匹配 FundSummary
    3. 一次性返回，无 akshare 远程调用

    不修改已有的 portfolio API。
    """
    # 从 portfolio 获取活跃持仓的基金代码（去重，最多 6 个）
    try:
        holdings = portfolio_service.list_holdings(include_sold=False)
    except Exception:
        holdings = []

    seen: set[str] = set()
    codes: list[str] = []
    for h in holdings:
        if h.fund_code not in seen:
            seen.add(h.fund_code)
            codes.append(h.fund_code)
            if len(codes) >= 6:
                break

    if not codes:
        return []

    # 从缓存基金列表匹配 FundSummary（已在启动时预热，TTL 1 小时）
    try:
        all_funds = fund_service._load_fund_list()
    except Exception:
        return []

    code_set = set(codes)
    results = [f for f in all_funds if f.code in code_set]

    # 保持与持仓顺序一致
    results.sort(key=lambda f: codes.index(f.code) if f.code in codes else 999)

    return results


@router.get("/{code}", response_model=FundDetail)
def get_fund(code: str):
    try:
        return fund_service.get_by_code(code)
    except fund_service.FundNotFoundError as exc:
        # 只有服务层已确认不存在（新名录未命中）才 404，不再靠
        # 消息文本猜测；FundNotFoundError 是 ValueError 子类，须先捕获。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (
        fund_service.FundListUnavailableError,
        TimeoutError,
        ValueError,
    ) as exc:
        # 名录不可用/旧名录无法确认、超时、净值不足或无效等数据
        # 问题一律 503，不得误报为基金不存在。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/{code}/nav-history", response_model=list[NavPoint])
def get_fund_nav_history(
    code: str,
    period: NavPeriod = Query(default=NavPeriod.ONE_YEAR, description="周期"),
):
    """获取基金净值历史（用于折线图）。"""
    df = fund_service.nav_history(code)
    if df.empty:
        return []

    from datetime import datetime, timedelta

    # 复用 models.market.period_to_days 的唯一实现（覆盖全部 NavPeriod 取值）。
    # 原实现在此处内联了一份只有 5 个键的字典且无默认值，传入 5D/10D/20D/
    # 日K/周K/月K/年K 等合法周期会抛 KeyError 变成 500。
    cutoff = datetime.now() - timedelta(days=period_to_days(period))
    df = df[df["净值日期"] >= cutoff].copy()
    df = df.sort_values("净值日期").reset_index(drop=True)

    if df.empty:
        return []

    if len(df) < 2:
        # 周期内只剩 1 个点时无法构成收益基准（total_return_series 要求
        # >= 2 点）：与空帧路径一致返回 []，不要让 ValueError 冒成 500
        # （条目 3 的 Bug B：短周期内仅 1 个观测日的基金可达此路径）。
        return []

    # nav 按单位净值展示（用户理解的"净值"就是它）；normalized 是业绩曲线，
    # 必须用累计净值，否则每次分红都会在曲线上画出一段不存在的下跌。
    basis = fund_service.total_return_series(df).astype(float).values
    base = float(basis[0]) if basis[0] != 0 else 1.0
    points: list[NavPoint] = []
    for index, (_, row) in enumerate(df.iterrows()):
        dt = row["净值日期"]
        nav = float(row["单位净值"])
        # 日期必须是完整 ISO 日期：这个接口的消费方是详情页净值折线图
        # （lightweight-charts 按真实日期定位），旧的 %Y-%m / %m-%d 标签会让
        # 同月/同日的多个净值点撞成一个时间点，曲线根本画不出来。
        label = dt.strftime("%Y-%m-%d")
        points.append(
            NavPoint(
                date=label,
                nav=round(nav, 4),
                normalized=round(float(basis[index]) / base, 4),
            )
        )
    return points
