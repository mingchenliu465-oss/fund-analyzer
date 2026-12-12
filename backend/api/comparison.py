import re

from fastapi import APIRouter, HTTPException, Query

from services import comparison_service

# main.py 统一挂载 /api 前缀。
router = APIRouter(prefix="/comparison", tags=["comparison"])


@router.get("")
def get_comparison(
    codes: str = Query(...),
    range_key: str = Query("3Y", alias="range"),
):
    """仅在真实观测日的共同区间内同口径比较基金历史表现，不提供买卖建议。"""
    codes_list = [part.strip().upper() for part in codes.split(",")]
    if "" in codes_list:
        raise HTTPException(status_code=422, detail="codes 含空段")
    if not 2 <= len(codes_list) <= 4:
        raise HTTPException(status_code=422, detail="需提供 2-4 只基金的代码")
    seen = set()
    for code in codes_list:
        if code in seen:
            raise HTTPException(status_code=422, detail=f"基金代码重复：{code}")
        seen.add(code)
    for code in codes_list:
        if not re.fullmatch(r"\d{6}", code):
            raise HTTPException(status_code=422, detail=f"基金代码必须为 6 位数字：{code}")

    range_key = range_key.strip().upper()
    if range_key not in comparison_service.RANGE_DAYS:
        supported = "、".join(comparison_service.RANGE_DAYS)
        raise HTTPException(status_code=422, detail=f"不支持的比较区间，支持值为 {supported}")
    try:
        return comparison_service.compare(codes_list, range_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
