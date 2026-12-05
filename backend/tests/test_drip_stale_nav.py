from contextlib import closing

import pandas as pd

import database
from models.portfolio import DripCreate
from services import fund_service, portfolio_service


def test_auto_drip_skips_stale_nav(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "portfolio.db")
    database.init_db()
    monkeypatch.setattr(fund_service, "_load_fund_list", lambda: [])
    monkeypatch.setattr(portfolio_service, "_record_snapshot_after_write", lambda: None)
    nav_history = pd.DataFrame({
        "净值日期": pd.to_datetime(["2026-01-05"]),
        "单位净值": [2.0],
    })
    monkeypatch.setattr(fund_service, "_fetch_nav_history", lambda _: nav_history)

    result = portfolio_service.auto_drip(DripCreate(
        fund_code="000001",
        fund_name="测试基金",
        amount=100,
        frequency="daily",
        start_date="2026-03-02",
        end_date="2026-03-02",
    ))

    with closing(database.get_connection()) as conn:
        holdings = [tuple(row) for row in conn.execute(
            "SELECT buy_date, buy_nav, shares FROM holdings"
        )]
    assert holdings == []
    assert result["created"] == 0
    assert result["items"] == []
    skipped, = result["skipped"]
    assert skipped["date"] == "2026-03-02"
    assert "2026-01-05" in skipped["reason"]
    assert "56 天" in skipped["reason"]
