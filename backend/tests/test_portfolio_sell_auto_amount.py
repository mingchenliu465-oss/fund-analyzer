from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from api import portfolio
from services import portfolio_service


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


def _create_holding(client, shares: float) -> int:
    created = client.post(
        "/api/portfolio/holdings",
        json=dict(
            fund_code="000001",
            fund_name="测试基金",
            buy_date="2026-11-01",
            buy_amount=shares,
            buy_nav=1.0,
            shares=shares,
        ),
    )
    assert created.status_code == 201
    return created.json()["id"]


def test_sell_without_amount_uses_decimal_half_up_1_share(client):
    holding_id = _create_holding(client, shares=1.0)
    resp = client.post(
        f"/api/portfolio/holdings/{holding_id}/sell",
        json=dict(sell_date="2026-12-01", sell_nav=1.005),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["sell_amount"] == 1.01
    assert data["sell_amount_auto"] == 1.01
    assert data["sell_amount_adjusted"] is False


def test_sell_without_amount_uses_decimal_half_up_fractional_shares(client):
    holding_id = _create_holding(client, shares=333.33)
    resp = client.post(
        f"/api/portfolio/holdings/{holding_id}/sell",
        json=dict(sell_date="2026-12-01", sell_nav=1.005),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["sell_amount"] == 335.00
    assert data["sell_amount_auto"] == 335.00
    assert data["sell_amount_adjusted"] is False


def test_sell_with_manual_amount_marks_adjusted_and_persists(client):
    holding_id = _create_holding(client, shares=1.0)
    resp = client.post(
        f"/api/portfolio/holdings/{holding_id}/sell",
        json=dict(sell_date="2026-12-01", sell_nav=1.005, sell_amount=0.90),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["sell_amount"] == 0.90
    assert data["sell_amount_auto"] == 1.01
    assert data["sell_amount_adjusted"] is True

    with closing(database.get_connection()) as conn:
        stored = conn.execute(
            "SELECT sell_amount, sell_amount_auto FROM holdings WHERE id = ?",
            [holding_id],
        ).fetchone()
    assert dict(stored) == {
        "sell_amount": 0.90,
        "sell_amount_auto": 1.01,
    }


def test_sell_with_amount_equal_to_auto_is_not_adjusted(client):
    holding_id = _create_holding(client, shares=1.0)
    resp = client.post(
        f"/api/portfolio/holdings/{holding_id}/sell",
        json=dict(sell_date="2026-12-01", sell_nav=1.005, sell_amount=1.01),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["sell_amount"] == 1.01
    assert data["sell_amount_auto"] == 1.01
    assert data["sell_amount_adjusted"] is False


def test_sell_without_amount_missing_holding_returns_404(client):
    resp = client.post(
        "/api/portfolio/holdings/999/sell",
        json=dict(sell_date="2026-12-01", sell_nav=1.005),
    )
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Holding not found"}


def test_repeat_sell_without_amount_returns_400_and_preserves_original(client):
    holding_id = _create_holding(client, shares=1.0)
    url = f"/api/portfolio/holdings/{holding_id}/sell"

    first = client.post(url, json=dict(sell_date="2026-12-01", sell_nav=1.005))
    assert first.status_code == 200

    second = client.post(url, json=dict(sell_date="2026-12-02", sell_nav=2.0))
    assert second.status_code == 400
    assert second.json() == {"detail": "Holding already sold"}

    with closing(database.get_connection()) as conn:
        stored = conn.execute(
            "SELECT sell_date, sell_amount, sell_amount_auto, sell_nav FROM holdings WHERE id = ?",
            [holding_id],
        ).fetchone()
    assert dict(stored) == {
        "sell_date": "2026-12-01",
        "sell_amount": 1.01,
        "sell_amount_auto": 1.01,
        "sell_nav": 1.005,
    }
