from contextlib import closing
from datetime import date, timedelta

import pytest
from pydantic import ValidationError

import database
from models.portfolio import HoldingCreate, SellRequest
from services import portfolio_service


BUY = dict(
    fund_code="000001", fund_name="测试基金", buy_amount=100, buy_nav=1, shares=100,
)
SELL = dict(sell_amount=200, sell_nav=2)
TRADE_REQUESTS = [
    pytest.param(HoldingCreate, "buy_date", BUY, "买入日期", id="buy"),
    pytest.param(SellRequest, "sell_date", SELL, "卖出日期", id="sell"),
]


@pytest.mark.parametrize(("model", "field", "payload", "label"), TRADE_REQUESTS)
@pytest.mark.parametrize(
    "invalid_date",
    ["2026-13-40", "not-a-date", "20240901", "2024-W35-7"],
)
def test_invalid_trade_date_rejected(model, field, payload, label, invalid_date):
    with pytest.raises(ValidationError, match=f"{label}必须为有效的 yyyy-mm-dd 日期") as error:
        model(**payload, **{field: invalid_date})
    assert error.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize(("model", "field", "payload", "label"), TRADE_REQUESTS)
def test_future_trade_date_rejected(model, field, payload, label):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    with pytest.raises(ValidationError, match=f"{label}不能晚于今天") as error:
        model(**payload, **{field: tomorrow})
    assert error.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize("days_ago", [1, 0], ids=["past", "today"])
def test_valid_trade_dates_are_stored(monkeypatch, tmp_path, days_ago):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "portfolio.db")
    database.init_db()
    monkeypatch.setattr(portfolio_service, "_resolve_fund_name", lambda code, name: name)
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", lambda: None)
    trade_date = (date.today() - timedelta(days=days_ago)).isoformat()

    created = portfolio_service.add_holding(HoldingCreate(**BUY, buy_date=trade_date))
    sold = portfolio_service.mark_sold(created.id, SellRequest(**SELL, sell_date=trade_date))

    assert created.buy_date == trade_date
    assert sold.sell_date == trade_date
    assert sold.is_sold is True
    with closing(database.get_connection()) as conn:
        stored = conn.execute(
            "SELECT buy_date, sell_date, is_sold FROM holdings WHERE id = ?", (created.id,),
        ).fetchone()
    assert tuple(stored) == (trade_date, trade_date, 1)
