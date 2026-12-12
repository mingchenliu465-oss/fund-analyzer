import time
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from api.fund import get_fund
from models.fund import FundSummary
from services import fund_service


@pytest.mark.parametrize(
    "error, expected_status",
    [
        # 只有专用异常才 404；消息长得像"不存在"的普通 ValueError
        # 也只是数据问题，不得再靠文本猜测映射。
        (fund_service.FundNotFoundError("未找到基金 000001"), 404),
        (ValueError("基金 000001 不存在"), 503),
        (ValueError("未找到基金：000001"), 503),
        (ValueError("Fund not found: 000001"), 503),
        (ValueError("净值数据为空"), 503),
        (ValueError("基金 000001 净值数据不足"), 503),
        (ValueError("未找到基金净值数据"), 503),
        (ValueError("NAV history not found"), 503),
        (fund_service.FundListUnavailableError("基金列表不可用"), 503),
        (TimeoutError("akshare call fetch timeout after 3s"), 503),
    ],
)
def test_get_fund_distinguishes_missing_fund_from_unavailable_data(error, expected_status):
    with patch.object(fund_service, "get_by_code", side_effect=error):
        with pytest.raises(HTTPException) as excinfo:
            get_fund("000001")

    assert excinfo.value.status_code == expected_status
    assert excinfo.value.detail == str(error)


def _known_fund() -> FundSummary:
    return FundSummary(
        code="000001", name="测试基金", company="测试基金公司",
        type="股票型", size="-",
    )


@pytest.mark.parametrize(
    "roster, expected",
    [
        # 新名录（live 或刚落盘）未命中：可确认不存在。
        (fund_service.FundRoster([_known_fund()], "live", time.time()),
         fund_service.FundNotFoundError),
        (fund_service.FundRoster([_known_fund()], "disk", time.time()),
         fund_service.FundNotFoundError),
        # 旧名录未命中不证明不存在：可能只是名录之后新增的基金。
        (fund_service.FundRoster(
            [_known_fund()], "disk", time.time() - fund_service._LIST_TTL_SECONDS - 1),
         fund_service.FundListUnavailableError),
        (fund_service.FundRoster(
            [_known_fund()], "live", time.time() - fund_service._LIST_TTL_SECONDS - 1),
         fund_service.FundListUnavailableError),
        # 年龄未知（saved_at 缺失/损坏）同样不可证明。
        (fund_service.FundRoster([_known_fund()], "disk", None),
         fund_service.FundListUnavailableError),
    ],
)
def test_get_by_code_miss_depends_on_roster_age(roster, expected):
    with patch.object(fund_service, "_load_fund_list", return_value=roster):
        with pytest.raises(expected):
            fund_service.get_by_code("999999")


def test_roster_miss_unknown_provenance_or_future_timestamp_not_proof():
    known = _known_fund()
    # 普通列表（含旧名录切片后丢失出处）不能证明不存在。
    assert fund_service.roster_miss_proves_not_found([known]) is False
    sliced = fund_service.FundRoster([known], "disk", time.time())[:]
    assert fund_service.roster_miss_proves_not_found(sliced) is False
    # 未来时间戳（时钟回拨/缓存异常）不算新名录。
    future = fund_service.FundRoster([known], "live", time.time() + 3600)
    assert fund_service.roster_miss_proves_not_found(future) is False


def test_old_disk_roster_miss_is_503_through_full_chain(tmp_path, monkeypatch):
    """磁盘旧快照 -> _load_fund_list -> 详情 API：未命中 503 不误报 404，
    且出处在 nav_status 重算拷贝后不丢失。"""
    import json
    from datetime import datetime, timedelta

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api import fund as fund_api

    known = _known_fund().model_copy(
        update={"nav": 1.0, "nav_date": "2020-01-02", "nav_status": "fresh"}
    )
    cache_path = tmp_path / "fund_list_cache.json"
    cache_path.write_text(json.dumps({
        "saved_at": (datetime.now() - timedelta(days=30)).isoformat(),
        "funds": [known.model_dump(by_alias=True)],
    }), encoding="utf-8")
    monkeypatch.setattr(fund_service, "_FUND_LIST_DISK_CACHE_PATH", cache_path)
    monkeypatch.setattr(
        fund_service.ak, "fund_name_em",
        lambda: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    with patch.dict(fund_service._CACHE, {}, clear=True):
        roster = fund_service._load_fund_list()
        assert isinstance(roster, fund_service.FundRoster)
        assert roster.source == "disk"
        assert fund_service.roster_miss_proves_not_found(roster) is False
        app = FastAPI()
        app.include_router(fund_api.router, prefix="/api")
        with TestClient(app) as client:
            response = client.get("/api/funds/999999")
    assert response.status_code == 503, response.json()
