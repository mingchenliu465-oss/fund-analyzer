"""用户指定权重的假设组合，只读历史净值。"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from services import comparison_service, portfolio_lab_service


class SimulationItem(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    code: str = Field(pattern=r"^[0-9]{6}$")
    weight: float = Field(gt=0)


class SimulationRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", allow_inf_nan=False)

    items: list[SimulationItem] = Field(min_length=2, max_length=6)
    range: str = Field(default="3Y", json_schema_extra={"enum": list(comparison_service.RANGE_DAYS)})
    rebalance: str = Field(default="none", json_schema_extra={"enum": list(portfolio_lab_service.REBALANCE)})
    hypothetical_amount: float = Field(default=100000, ge=0.01, le=1e9, description="假设金额")


def _validation_message(error: dict) -> str:
    if error["type"] == "json_invalid":
        return "请求体不是有效的 JSON"
    field = error["loc"][-1]
    if error["type"] == "extra_forbidden":
        return f"不支持的参数：{field}"
    if isinstance(field, int):
        return f"第 {field + 1} 只基金须提供代码和权重"
    return {
        "items": "items 须包含 2-6 只基金",
        "code": "基金代码必须为 6 位数字字符串",
        "weight": "权重必须为大于 0 的有限数值",
        "range": "模拟区间必须为字符串",
        "rebalance": "再平衡方式必须为字符串",
        "hypothetical_amount": "假设金额必须为 0.01 至 10 亿元的有限数值",
    }.get(field, "请提供包含基金列表 items 的 JSON 对象")


class _LabRoute(APIRoute):
    """只为本接口翻译请求校验错误，避免回显非有限数值导致 JSON 序列化失败。"""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(422, _validation_message(exc.errors()[0])) from exc

        return handle


router = APIRouter(prefix="/portfolio-lab", tags=["portfolio-lab"], route_class=_LabRoute)


@router.post("/simulate")
def simulate(body: SimulationRequest):
    """按用户输入的权重和假设金额模拟历史表现，不涉及真实持仓。"""
    try:
        return portfolio_lab_service.simulate(
            codes=[item.code for item in body.items],
            weights=[item.weight for item in body.items],
            range_key=body.range,
            rebalance=body.rebalance,
            amount=body.hypothetical_amount,
        )
    except portfolio_lab_service.InvalidSimulationInput as exc:
        # 只把参数校验错误映射为 422；数据源/内部 ValueError 交统一异常处理，
        # 不误报成用户参数问题，也不回显底层异常原文。
        raise HTTPException(422, str(exc)) from exc
