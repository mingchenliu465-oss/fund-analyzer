from pydantic import BaseModel, ConfigDict, Field


class FundSummary(BaseModel):
    """基金列表项，与前端 FundSummary 对齐。"""

    model_config = ConfigDict(populate_by_name=True)

    code: str
    name: str
    company: str
    type: str
    nav: float | None = None
    # 该 nav 的**真实观测日**（净值日期 / 行情日期）。没有它，nav 就无法被
    # 正确解读为"最近一次披露值"而不是"当前值"。
    nav_date: str | None = Field(default=None, alias="navDate")
    # 新鲜度状态：fresh / stale / inactive / unavailable / unknown。
    # 见 fund_service.nav_data_status 的状态模型。
    nav_status: str | None = Field(default=None, alias="navStatus")
    # 仅当本条来自持久化快照恢复（上次成功数据）时有值：快照生成时间
    # （ISO 字符串）。实时抓取的数据为 None。前端据此披露「上次成功数据」，
    # 恢复时 nav_status 的 fresh 会被降级为 stale，不冒充当前数据。
    snapshot_at: str | None = Field(default=None, alias="snapshotAt")
    change_pct: float | None = Field(default=None, alias="changePct")
    one_year_return: float | None = Field(default=None, alias="oneYearReturn")
    risk_level: str | None = Field(default=None, alias="riskLevel")
    size: str
    heat: int | None = None


class FundReturns(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    daily: float | None = None
    weekly: float | None = None
    monthly: float | None = None
    yearly: float | None = None
    # 近一年收益的实际起止观测日：起点是「约 365 天前」目标日之前最近的
    # 一次真实观测，不一定恰好相隔 365 天。yearly 为 None 时两者为 None；
    # 旧快照/旧接口无此字段时前端须显示未知，不得用净值日期反推起点。
    yearly_start_date: str | None = Field(default=None, alias="yearlyStartDate")
    yearly_end_date: str | None = Field(default=None, alias="yearlyEndDate")


class FundMetrics(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    max_drawdown: float = Field(alias="maxDrawdown")
    # 单日收益样本不足 2 个（净值稀疏/跨缺口剔除后）时波动率
    # 无定义 -> None，不得用多日收益凑样本年化，也不得写 0。
    volatility: float | None = None
    # 分母为 0（收益序列方差为 0）时夏普无定义 -> None，不得写成 0。
    sharpe: float | None = None
    # 风险等级只由**真实年化波动率**推导；波动率不可用时为 None。
    # 绝不再按基金类型查表。
    risk_level: str | None = Field(default=None, alias="riskLevel")
    # 综合风险评分没有可复现的数学定义（无输入指标、无权重、无阈值依据），
    # 因此始终为 None。真实风险信息由 volatility / max_drawdown / sharpe 承载。
    risk_score: int | None = Field(default=None, alias="riskScore")
    # These metrics require a benchmark/downside definition.  Until those
    # inputs are available, null is the only truthful value.
    alpha: float | None = None
    beta: float | None = None
    sortino: float | None = None
    information_ratio: float | None = Field(default=None, alias="informationRatio")
    # ── 计算依据（与指标同一次计算产出，前端展开卡只展示、不重算）──
    # 样本为传入 _metrics_from_nav 的净值序列：详情页是全部可用历史，
    # 共同区间比较是交集样本。日期缺失/无法解析时为 None，前端显示未知；
    # 样本期内无回撤（max_drawdown == 0）时峰谷日期为 None（无从定义）。
    observations: int | None = None
    # 剔除跨缺口多日收益后的单日收益样本数（波动率/夏普的实际样本）。
    daily_return_samples: int | None = Field(
        default=None, alias="dailyReturnSamples"
    )
    data_start: str | None = Field(default=None, alias="dataStart")
    data_end: str | None = Field(default=None, alias="dataEnd")
    max_drawdown_peak_date: str | None = Field(
        default=None, alias="maxDrawdownPeakDate"
    )
    max_drawdown_trough_date: str | None = Field(
        default=None, alias="maxDrawdownTroughDate"
    )


class Sector(BaseModel):
    name: str
    weight: float
    color: str


class TopHolding(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str
    code: str | None = None
    weight: float
    change_pct: float | None = Field(default=None, alias="changePct")
    asset_type: str | None = Field(default=None, alias="assetType")


class DataProvenanceItem(BaseModel):
    """详情页单个数据模块的来源披露。

    source/fetched_at/as_of 只填后端真实记录的值：抓取时间是上游接口
    成功返回并入缓存的时刻（不是净值观测日，也不是页面打开时间）；
    记录缺失（旧快照恢复、并发替换后无法确认配对）时为 None，
    前端须显示「未知」，不得用当前时间补齐。
    """

    model_config = ConfigDict(populate_by_name=True)

    module: str
    label: str
    source: str | None = None
    fetched_at: str | None = Field(default=None, alias="fetchedAt")
    as_of: str | None = Field(default=None, alias="asOf")
    note: str | None = None


class FundDetail(FundSummary):
    """基金详情，继承 FundSummary 并扩展。"""

    inception_date: str = Field(alias="inceptionDate")
    returns: FundReturns
    metrics: FundMetrics
    sectors: list[Sector]
    tags: list[str]
    description: str
    manager: str
    manager_days: int | None = Field(default=None, alias="managerDays")
    rating: int | None = Field(default=None, ge=1, le=5)
    top_holdings: list[TopHolding] = Field(alias="topHoldings")
    investment_style: str | None = Field(default=None, alias="investmentStyle")
    holdings_as_of: str | None = Field(default=None, alias="holdingsAsOf")
    sectors_as_of: str | None = Field(default=None, alias="sectorsAsOf")
    # 按模块细分的数据来源/抓取时间/数据截至（数据透明第二步）。
    data_provenance: list[DataProvenanceItem] = Field(
        default_factory=list, alias="dataProvenance"
    )
