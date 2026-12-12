"""持仓管理 REST API。"""

from fastapi import APIRouter, HTTPException, Query

from models.portfolio import DripCreate, HoldingCreate, HoldingItem, PortfolioSummary, SellRequest
from models.portfolio_insights import PortfolioInsights
from services import portfolio_service

router = APIRouter(prefix="/portfolio", tags=["portfolio"])


@router.get("", response_model=PortfolioSummary)
def get_portfolio():
    return portfolio_service.portfolio_summary()


@router.get("/history")
def get_portfolio_history(period: str = "1M"):
    """资产历史快照。period: 1W / 1M / 3M / 1Y / ALL。"""
    points = portfolio_service.portfolio_history(period)
    return {"points": points}


@router.get("/attribution")
def get_portfolio_attribution():
    """收益归因：今日组合收益 + 每只基金贡献（含 summary 供 AI 复盘）。"""
    return portfolio_service.attribution()


@router.get("/insights", response_model=PortfolioInsights)
def get_portfolio_insights(period: str = "1M"):
    """组合洞察：收益解释、集中度、指数对比与历史变化。"""
    return portfolio_service.insights(period)


@router.get("/audit-log")
def get_audit_log(
    # holding_id 超出 SQLite 有符号 64 位整数范围时，绑定参数会
    # 抛 OverflowError 变 500；在请求校验阶段以 422 拒绝。
    holding_id: int | None = Query(default=None, ge=1, le=2**63 - 1),
    limit: int = 100,
):
    """交易变更审计日志（最新在前）：增/删/改/卖出逐笔 before/after 留痕。

    删除的持仓在 holdings 里已不存在，但审计行保留，可按 holding_id 查回
    被删交易的完整状态。limit 上限 500。
    """
    return {"items": portfolio_service.list_holding_audit_log(holding_id, limit)}


@router.get("/holdings", response_model=list[HoldingItem])
def list_holdings(include_sold: bool = False):
    return portfolio_service.list_holdings(include_sold=include_sold)


@router.get("/holdings/{holding_id}", response_model=HoldingItem)
def get_holding(holding_id: int):
    h = portfolio_service.get_holding(holding_id)
    if not h:
        raise HTTPException(status_code=404, detail="Holding not found")
    return h


@router.post("/holdings", response_model=HoldingItem, status_code=201)
def create_holding(data: HoldingCreate):
    return portfolio_service.add_holding(data)


@router.post("/auto-drip", status_code=201)
def auto_drip(data: DripCreate):
    """自动定投：按计划参数自动生成持仓记录。

    返回 {"created": 数量, "items": [HoldingItem], "skipped": [{date, reason}]}
    """
    return portfolio_service.auto_drip(data)


@router.put("/holdings/{holding_id}", response_model=HoldingItem)
def update_holding(holding_id: int, data: HoldingCreate):
    try:
        h = portfolio_service.update_holding(holding_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not h:
        raise HTTPException(status_code=404, detail="Holding not found")
    return h


@router.delete("/holdings/{holding_id}")
def delete_holding(holding_id: int):
    if not portfolio_service.delete_holding(holding_id):
        raise HTTPException(status_code=404, detail="Holding not found")
    return {"ok": True}


@router.post("/holdings/{holding_id}/sell", response_model=HoldingItem)
def sell_holding(holding_id: int, data: SellRequest):
    try:
        h = portfolio_service.mark_sold(holding_id, data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not h:
        raise HTTPException(status_code=404, detail="Holding not found")
    return h
