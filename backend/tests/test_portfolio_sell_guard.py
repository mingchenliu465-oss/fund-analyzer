from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from api import portfolio
from services import portfolio_service


SELL = dict(sell_date="2026-09-01", sell_amount=1000, sell_nav=2)


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "portfolio.db")
    database.init_db()
    monkeypatch.setattr(portfolio_service, "_resolve_fund_name", lambda code, name: name)
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", lambda: None)
    app = FastAPI()
    app.include_router(portfolio.router, prefix="/api")
    with TestClient(app) as test_client:
        yield test_client


def test_repeat_sale_rejected_and_original_sale_preserved(client):
    created = client.post("/api/portfolio/holdings", json=dict(
        fund_code="000001", fund_name="测试基金", buy_date="2026-08-01",
        buy_amount=500, buy_nav=1, shares=500,
    ))
    assert created.status_code == 201
    holding_id = created.json()["id"]
    url = f"/api/portfolio/holdings/{holding_id}/sell"

    first = client.post(url, json=SELL)
    assert first.status_code == 200
    sold = first.json()
    assert sold["is_sold"] is True
    assert {key: sold[key] for key in SELL} == SELL

    second = client.post(url, json=dict(sell_date="2026-09-02", sell_amount=1500, sell_nav=3))
    with closing(database.get_connection()) as conn:
        stored = conn.execute(
            "SELECT sell_date, sell_amount, sell_nav FROM holdings WHERE id = ?", [holding_id],
        ).fetchone()
    assert second.status_code == 400
    assert second.json() == {"detail": "Holding already sold"}
    assert dict(stored) == SELL


def test_sell_missing_holding_returns_404(client):
    response = client.post("/api/portfolio/holdings/999/sell", json=SELL)
    assert response.status_code == 404
    assert response.json() == {"detail": "Holding not found"}
