from contextlib import closing
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
from api import portfolio
from models.portfolio import SellRequest
from services import portfolio_service


URL = "/api/portfolio/holdings"
HOLDING = dict(
    fund_code="000001", fund_name="测试基金", fund_type="混合型",
    buy_date="2026-08-01", buy_amount=500, buy_nav=1, shares=500,
    fee=0, notes="原始备注",
)
SELL = dict(sell_date="2026-09-01", sell_nav=2)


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


@pytest.fixture
def holding_id(client):
    response = client.post(URL, json=HOLDING)
    assert response.status_code == 201
    return response.json()["id"]


@pytest.fixture
def sold_id(client, holding_id):
    response = client.post(f"{URL}/{holding_id}/sell", json=SELL)
    assert response.status_code == 200
    assert response.json()["is_sold"] is True
    assert _stored(holding_id)["sell_amount_auto"] == 1000
    return holding_id


def _stored(holding_id):
    with closing(database.get_connection()) as conn:
        row = conn.execute(
            "SELECT * FROM holdings WHERE id = ?", [holding_id]
        ).fetchone()
    assert row is not None
    return dict(row)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("shares", 600),
        ("fund_code", "000002"),
        ("buy_date", "2026-08-02"),
        ("buy_amount", 600),
        ("buy_nav", 1.2),
        ("fee", 5),
    ],
)
def test_sold_trade_fields_rejected(client, sold_id, monkeypatch, field, value):
    before = _stored(sold_id)
    resolve = Mock(return_value="新名称")
    snapshot = Mock()
    monkeypatch.setattr(portfolio_service, "_resolve_fund_name", resolve)
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", snapshot)

    response = client.put(
        f"{URL}/{sold_id}", json={**HOLDING, field: value, "notes": "不得写入"}
    )

    assert response.status_code == 400
    assert "已卖出持仓不可修改交易关键字段" in response.json()["detail"]
    stored = _stored(sold_id)
    assert stored["shares"] == 500
    assert stored["sell_amount_auto"] == 1000
    assert stored == before
    resolve.assert_not_called()
    snapshot.assert_not_called()


def test_sold_notes_update_preserves_sale(client, sold_id, monkeypatch):
    snapshot = Mock()
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", snapshot)
    response = client.put(
        f"{URL}/{sold_id}", json={**HOLDING, "notes": "更新备注"}
    )

    assert response.status_code == 200
    assert response.json()["notes"] == "更新备注"
    stored = _stored(sold_id)
    assert stored["notes"] == "更新备注"
    assert stored["shares"] == 500
    assert stored["sell_amount_auto"] == 1000
    assert stored["is_sold"] == 1
    snapshot.assert_called_once_with()


def test_sold_metadata_update_preserves_exact_trade_values(client, sold_id, monkeypatch):
    resolve = Mock(return_value="解析后的基金名称")
    monkeypatch.setattr(portfolio_service, "_resolve_fund_name", resolve)
    payload = {
        **HOLDING,
        "fund_code": " 000001 ",
        "fund_name": "新基金名称",
        "fund_type": "股票型",
        "shares": 500.0000001,
        "fee": 1e-10,
    }
    response = client.put(f"{URL}/{sold_id}", json=payload)

    assert response.status_code == 200
    resolve.assert_called_once()
    stored = _stored(sold_id)
    assert stored["fund_name"] == "解析后的基金名称"
    assert stored["fund_type"] == "股票型"
    assert stored["fund_code"] == "000001"
    assert stored["shares"] == 500
    assert stored["fee"] == 0
    assert stored["sell_amount_auto"] == 1000


def test_unsold_holding_all_fields_updatable(client, holding_id):
    payload = dict(
        fund_code="000002", fund_name="另一只基金", fund_type="股票型",
        buy_date="2026-08-02", buy_amount=1200, buy_nav=2, shares=600,
        fee=3, notes="更正买入信息",
    )
    response = client.put(f"{URL}/{holding_id}", json=payload)

    assert response.status_code == 200
    stored = _stored(holding_id)
    assert {key: stored[key] for key in payload} == payload
    assert not stored["is_sold"]


def test_update_missing_holding_returns_404(client):
    response = client.put(f"{URL}/999", json=HOLDING)
    assert response.status_code == 404
    assert response.json() == {"detail": "Holding not found"}


def test_sell_before_buy_rejected(client, holding_id, monkeypatch):
    before = _stored(holding_id)
    snapshot = Mock()
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", snapshot)
    response = client.post(
        f"{URL}/{holding_id}/sell", json={**SELL, "sell_date": "2026-07-31"}
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "卖出日期不能早于买入日期"
    stored = _stored(holding_id)
    assert not stored["is_sold"]
    assert stored == before
    snapshot.assert_not_called()


def test_sell_on_buy_date_allowed(client, holding_id):
    response = client.post(
        f"{URL}/{holding_id}/sell", json={**SELL, "sell_date": HOLDING["buy_date"]}
    )
    assert response.status_code == 200
    assert response.json()["is_sold"] is True
    stored = _stored(holding_id)
    assert stored["sell_date"] == HOLDING["buy_date"]
    assert stored["sell_amount_auto"] == 1000


def test_invalid_legacy_buy_date_does_not_block_sale(client, holding_id):
    with closing(database.get_connection()) as conn, conn:
        conn.execute(
            "UPDATE holdings SET buy_date = ? WHERE id = ?", ["invalid", holding_id]
        )
    response = client.post(f"{URL}/{holding_id}/sell", json=SELL)
    assert response.status_code == 200
    assert _stored(holding_id)["is_sold"] == 1


@pytest.mark.parametrize(("shares", "status"), [(600, 400), (500, 200)])
def test_sale_during_name_resolution(client, holding_id, monkeypatch, shares, status):
    def resolve_and_sell(code, name):
        portfolio_service.mark_sold(holding_id, SellRequest(**SELL))
        return name

    monkeypatch.setattr(portfolio_service, "_resolve_fund_name", resolve_and_sell)
    response = client.put(
        f"{URL}/{holding_id}", json={**HOLDING, "shares": shares, "notes": "并发更新"}
    )

    assert response.status_code == status
    stored = _stored(holding_id)
    assert stored["is_sold"] == 1
    assert stored["shares"] == 500
    assert stored["sell_amount_auto"] == 1000
    assert stored["notes"] == ("并发更新" if status == 200 else HOLDING["notes"])
