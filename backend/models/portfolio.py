"""持仓与交易 Pydantic 模型。"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def _validate_trade_date(value: str, label: str) -> str:
    format_error = f"{label}必须为有效的 yyyy-mm-dd 日期"
    try:
        trade_date = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(format_error) from exc
    if trade_date.isoformat() != value:
        raise ValueError(format_error)
    if trade_date > date.today():
        raise ValueError(f"{label}不能晚于今天")
    return value


class HoldingCreate(BaseModel):
    """新增持仓请求。"""
    fund_code: str
    fund_name: str
    fund_type: str = ""
    buy_date: str  # yyyy-mm-dd
    buy_amount: float = Field(gt=0, description="买入金额，必须大于 0")
    buy_nav: float = Field(gt=0, description="买入净值，必须大于 0")
    shares: float = Field(gt=0, description="买入份额，必须大于 0")
    fee: float = Field(default=0, ge=0)
    notes: str = ""

    @field_validator("buy_date")
    @classmethod
    def validate_buy_date(cls, value: str) -> str:
        return _validate_trade_date(value, "买入日期")


class SellRequest(BaseModel):
    """卖出请求。"""
    sell_date: str
    sell_amount: float | None = Field(
        default=None,
        gt=0,
        description="卖出金额，不传或为 null 时由后端按份额×卖出净值自动计算，传值时必须大于 0",
    )
    sell_nav: float = Field(gt=0, description="卖出净值，必须大于 0")

    @field_validator("sell_date")
    @classmethod
    def validate_sell_date(cls, value: str) -> str:
        return _validate_trade_date(value, "卖出日期")


class DripCreate(BaseModel):
    """自动定投计划请求。

    后端根据定投参数自动生成日期序列，从历史净值取每个定投日的净值，
    计算份额并批量创建持仓记录。
    """
    fund_code: str
    fund_name: str
    fund_type: str = ""
    amount: float = Field(gt=0, description="每次定投金额，必须大于 0")
    frequency: Literal["daily", "weekly", "monthly"] = Field(
        default="monthly", description="定投频率：daily / weekly / monthly"
    )
    start_date: str  # yyyy-mm-dd，定投起始日
    end_date: str  # yyyy-mm-dd，定投截止日
    day_of_week: int | None = Field(
        default=None,
        ge=1,
        le=31,
        description="周频为星期（1=周一、7=周日）；月频为日期（1..31）",
    )
    fee: float = Field(default=0, ge=0)
    notes: str = ""

    @model_validator(mode="after")
    def validate_schedule(self):
        try:
            start = date.fromisoformat(self.start_date)
            end = date.fromisoformat(self.end_date)
        except ValueError as exc:
            raise ValueError("start_date 和 end_date 必须为有效的 yyyy-mm-dd 日期") from exc
        if start > end:
            raise ValueError("start_date 不能晚于 end_date")
        if self.frequency == "weekly" and self.day_of_week not in range(1, 8):
            raise ValueError("weekly 的 day_of_week 必须为 1..7（1=周一、7=周日）")
        if self.frequency == "monthly" and self.day_of_week is not None and not 1 <= self.day_of_week <= 31:
            raise ValueError("monthly 的 day_of_week 必须为 1..31")
        return self


class HoldingItem(BaseModel):
    """持仓记录。"""
    id: int
    fund_code: str
    fund_name: str
    fund_type: str
    buy_date: str
    buy_amount: float
    buy_nav: float
    shares: float
    fee: float
    notes: str
    is_sold: bool
    sell_date: str | None = None
    sell_amount: float | None = None
    sell_amount_auto: float | None = None
    sell_amount_adjusted: bool = False
    sell_nav: float | None = None
    # 实时计算字段
    current_nav: float | None = None
    current_value: float | None = None
    cost: float | None = None
    profit: float | None = None
    profit_pct: float | None = None
    # 已卖记录的已实现收益（卖出金额 − 含费成本）；未卖为 None。
    # 已卖记录 current_nav/current_value/profit 恒为 None，不按当前净值估值。
    realized_profit: float | None = None
    realized_profit_pct: float | None = None
    # 净值状态：True 表示当前净值不可用（数据源取不到，或数据已过期）。
    # 无论哪种原因，都不得用买入净值 / 上次已知值 / 0 兜底成"当前净值"。
    nav_stale: bool = False
    # current_nav 的真实观测日（净值日期）。nav_stale=True 时仍可保留它，
    # 用于说明"最后一次已知数据是哪天"，而不是声称那是今天的净值。
    nav_date: str | None = None


class PortfolioSummary(BaseModel):
    """组合概览。"""
    total_cost: float = 0
    total_value: float | None = None
    total_profit: float | None = None
    total_profit_pct: float | None = None
    holding_count: int = 0
    holdings: list[HoldingItem] = []
    # 组合中至少一只持仓使用了过期/买入净值估值。
    has_stale_nav: bool = False
