"""列表/搜索/净值历史：上游故障不得表现为空结果。"""

from datetime import datetime, timedelta
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import fund as fund_api
from models.fund import FundSummary
from services import fund_service


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(fund_api.router, prefix="/api")
    return TestClient(app)


def _fund() -> FundSummary:
    return FundSummary(
        code="000001", name="测试基金", company="测试基金公司",
        type="股票型", size="-",
    )


def test_search_raises_when_roster_unavailable():
    with patch.object(fund_service, "_load_fund_list", return_value=[]):
        with pytest.raises(fund_service.FundListUnavailableError):
            fund_service.search("000001")


def test_search_no_match_is_honest_empty():
    with patch.object(fund_service, "_load_fund_list", return_value=[_fund()]):
        assert fund_service.search("不存在的名字") == []
        assert fund_service.search("  ") == []


@pytest.mark.parametrize("path", ["/api/funds", "/api/funds?q=000001",
                                  "/api/funds/search?q=000001"])
def test_list_and_search_api_503_when_roster_unavailable(path):
    with patch.object(fund_service, "_load_fund_list", return_value=[]), \
            patch.object(fund_service, "list_all", return_value=[]):
        with _client() as client:
            response = client.get(path)
    assert response.status_code == 503, response.json()


def test_list_api_ok_when_roster_present():
    with patch.object(fund_service, "list_all", return_value=[_fund()]):
        with _client() as client:
            response = client.get("/api/funds")
    assert response.status_code == 200
    assert [f["code"] for f in response.json()] == ["000001"]


_EMPTY_NAV = pd.DataFrame(columns=["净值日期", "单位净值", "累计净值", "日增长率"])


@pytest.mark.parametrize("status", ["failed", "empty"])
def test_nav_history_api_503_when_upstream_has_no_data(status):
    fetch_status = {"code": "000001", "status": status, "reason": "boom"}
    with patch.object(fund_service, "nav_history", return_value=_EMPTY_NAV), \
            patch.object(fund_service, "last_nav_fetch_status",
                         return_value=fetch_status):
        with _client() as client:
            response = client.get("/api/funds/000001/nav-history?period=1Y")
    assert response.status_code == 503, response.json()


def test_nav_history_api_empty_window_is_honest_empty():
    # 有真实历史、但所选周期内无观测点：真实空结果，仍返回 []。
    old = datetime.now() - timedelta(days=400)
    frame = pd.DataFrame({
        "净值日期": [old, old + timedelta(days=1)],
        "单位净值": [1.0, 1.1],
        "累计净值": [1.0, 1.1],
    })
    with patch.object(fund_service, "nav_history", return_value=frame):
        with _client() as client:
            response = client.get("/api/funds/000001/nav-history?period=5D")
    assert response.status_code == 200
    assert response.json() == []
