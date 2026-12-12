import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import fund
from models.fund import FundSummary
from services import fund_service


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(fund.router, prefix="/api")
    with TestClient(app) as test_client:
        yield test_client


def test_fund_detail_returns_503_when_fund_list_is_unavailable(client, monkeypatch):
    monkeypatch.setattr(fund_service, "_load_fund_list", lambda: [])

    response = client.get("/api/funds/002910")

    assert response.status_code == 503, response.json()
    assert response.json() == {"detail": "基金数据暂时不可用，请稍后重试"}


def test_fund_detail_returns_404_for_unknown_fund(client, monkeypatch):
    known_fund = FundSummary(
        code="000001", name="测试基金", company="测试基金公司", type="股票型", size="-"
    )
    monkeypatch.setattr(
        fund_service, "_load_fund_list",
        lambda: fund_service.FundRoster([known_fund], "live", time.time()),
    )

    response = client.get("/api/funds/999999")

    assert response.status_code == 404, response.json()
    assert response.json() == {"detail": "未找到基金 999999"}
