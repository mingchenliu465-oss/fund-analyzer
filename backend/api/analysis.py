from fastapi import APIRouter, HTTPException

from models.analysis import (
    AICommentary,
    FundOverview,
    FundPerformance,
    FundRisk,
    FundStatisticsAudit,
    FundFlow,
    HoldStructure,
    PeerComparison,
    PortfolioOverview,
    ResearchPeriod,
    ReturnRanking,
)
from models.market import DrawdownPoint, NavPeriod
from services import analysis_service, fund_service, overview_service, research_service

router = APIRouter(prefix="/analysis", tags=["analysis"])


@router.get("/flow/{code}", response_model=FundFlow)
def fund_flow(code: str):
    _ensure_exists(code)
    return analysis_service.flow(code)


@router.get("/ai/{code}", response_model=AICommentary)
def ai_commentary(code: str):
    _ensure_exists(code)
    return analysis_service.commentary(code)


@router.get("/drawdown/{code}", response_model=list[DrawdownPoint])
def fund_drawdown(code: str, period: NavPeriod = NavPeriod.ONE_YEAR):
    _ensure_exists(code)
    return analysis_service.drawdown(code, period)


@router.get("/statistics/{code}", response_model=FundStatisticsAudit)
def fund_statistics(code: str, period: NavPeriod = NavPeriod.ONE_YEAR):
    """返回净值质量审计与波动率 Bootstrap 区间。"""
    _ensure_exists(code)
    return analysis_service.statistics_audit(code, period)


@router.get("/peers/{code}", response_model=list[PeerComparison])
def fund_peers(code: str):
    _ensure_exists(code)
    return analysis_service.peers(code)


@router.get("/ranking/{code}", response_model=ReturnRanking)
def fund_ranking(code: str):
    _ensure_exists(code)
    return analysis_service.ranking(code)


@router.get("/hold-structure", response_model=HoldStructure)
def get_hold_structure():
    """全市场机构/个人持有比例趋势。"""
    return analysis_service.hold_structure()


@router.get("/portfolio", response_model=PortfolioOverview)
def portfolio_overview():
    return analysis_service.portfolio()


def _ensure_exists(code: str) -> None:
    """校验基金存在。数据源不可用时返回 503，而不是误报 404。

    基金列表为空说明外部数据源失败；此时把"取不到数据"说成"基金不存在"
    会误导用户。两种情况必须区分。
    """
    funds = fund_service.list_all()
    if not funds:
        raise HTTPException(
            status_code=503,
            detail="基金列表数据暂时不可用，请稍后重试",
        )
    if not any(f.code == code for f in funds):
        if not fund_service.roster_miss_proves_not_found(funds):
            # 旧名录未命中不证明不存在（可能为名录之后新增的基金）。
            raise HTTPException(
                status_code=503,
                detail="基金名录为旧快照，无法确认该基金是否存在，请稍后重试",
            )
        raise HTTPException(status_code=404, detail=f"Fund {code} not found")


@router.get("/overview/{code}", response_model=FundOverview)
def fund_overview(code: str, period: ResearchPeriod = ResearchPeriod.ONE_YEAR):
    """区间研究概览；指标与曲线均以真实累计净值为准。"""
    _ensure_exists(code)
    return overview_service.overview(code, period)


@router.get("/performance/{code}", response_model=FundPerformance)
def fund_performance(code: str, period: ResearchPeriod = ResearchPeriod.ONE_YEAR):
    """区间业绩表现、自然年/月收益与多周期对比。"""
    _ensure_exists(code)
    return research_service.performance(code, period)


@router.get("/risk/{code}", response_model=FundRisk)
def fund_risk(code: str, period: ResearchPeriod = ResearchPeriod.ONE_YEAR):
    """区间风险指标、下行偏差与最大回撤细节。"""
    _ensure_exists(code)
    return research_service.risk(code, period)
