"""Portfolio insights response models.

The models intentionally expose data quality and availability fields.  A
missing market/holdings source must be visible to the caller instead of being
silently replaced with illustrative numbers.
"""

from pydantic import BaseModel, Field


class InsightHeadline(BaseModel):
    today_return: float | None = 0.0
    today_return_pct: float | None = 0.0
    sentence: str = "暂无持仓，无法生成组合洞察。"
    data_status: str = "empty"


class InsightContribution(BaseModel):
    fund_code: str
    fund_name: str
    fund_type: str = ""
    current_value: float = 0.0
    change_pct: float = 0.0
    contribution: float = 0.0
    contribution_rate: float = 0.0
    nav_stale: bool = False
    nav_date: str | None = None
    prev_nav_date: str | None = None
    nav_source: str | None = None
    not_yet_valued_count: int = 0


class ReturnExplanation(BaseModel):
    contributions: list[InsightContribution] = Field(default_factory=list)
    top_gainers: list[InsightContribution] = Field(default_factory=list)
    top_draggers: list[InsightContribution] = Field(default_factory=list)
    positive_total: float = 0.0
    negative_total: float = 0.0
    stale_count: int = 0


class AllocationItem(BaseModel):
    category: str
    value: float = 0.0
    weight_pct: float = 0.0
    holding_count: int = 0


class MaxHolding(BaseModel):
    fund_code: str | None = None
    fund_name: str | None = None
    value: float = 0.0
    weight_pct: float = 0.0


class OverlapPair(BaseModel):
    fund_a: str
    fund_b: str
    shared_holdings: list[str] = Field(default_factory=list)
    overlap_pct: float = 0.0
    data_as_of: str | None = None


class OverlapSkippedPair(BaseModel):
    fund_a: str
    fund_b: str
    reason: str  # holdings_unavailable / missing_period / period_mismatch


class OverlapCoverage(BaseModel):
    """底层重叠比较的覆盖范围：部分覆盖必须可见，不得冒充完整。"""
    total_codes: int = 0
    considered_codes: list[str] = Field(default_factory=list)
    truncated_codes: list[str] = Field(default_factory=list)
    unavailable_codes: list[str] = Field(default_factory=list)
    compared_pair_count: int = 0
    significant_pair_count: int = 0
    skipped_pairs: list[OverlapSkippedPair] = Field(default_factory=list)


class RiskInsight(BaseModel):
    allocation: list[AllocationItem] = Field(default_factory=list)
    max_holding: MaxHolding = Field(default_factory=MaxHolding)
    concentration_ratio: float = 0.0
    hhi: float = 0.0
    concentration_level: str = "暂无"
    overlap_status: str = "unavailable"
    overlap_pairs: list[OverlapPair] = Field(default_factory=list)
    overlap_coverage: OverlapCoverage = Field(default_factory=OverlapCoverage)
    notes: list[str] = Field(default_factory=list)


class MarketComparison(BaseModel):
    code: str
    name: str
    portfolio_start_date: str | None = None
    portfolio_end_date: str | None = None
    index_start_date: str | None = None
    index_end_date: str | None = None
    return_method: str | None = None
    net_cash_flow: float | None = None
    cash_flow_count: int | None = None
    portfolio_return_pct: float | None = None
    index_return_pct: float | None = None
    relative_return_pct: float | None = None
    available: bool = False
    reason: str | None = None


class HistoryPoint(BaseModel):
    date: str
    total_value: float
    profit: float | None = None
    day_change: float | None = None
    day_change_pct: float | None = None
    is_anomaly: bool = False


class HistoryInsight(BaseModel):
    points: list[HistoryPoint] = Field(default_factory=list)
    trend: str = "暂无"
    anomaly_detected: bool = False
    anomaly_date: str | None = None
    anomaly_reason: str | None = None
    data_sufficiency: str = "insufficient"
    note: str = "历史趋势及相邻快照的资产变化（day_change）未扣除申购、赎回现金流。"


class ReviewFact(BaseModel):
    key: str
    label: str
    value: str
    source: str


class PortfolioInsights(BaseModel):
    period: str = "1M"
    generated_at: str
    data_status: str = "empty"
    headline: InsightHeadline
    return_explanation: ReturnExplanation
    risk: RiskInsight
    market_comparison: list[MarketComparison] = Field(default_factory=list)
    history: HistoryInsight
    review_context: list[ReviewFact] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
