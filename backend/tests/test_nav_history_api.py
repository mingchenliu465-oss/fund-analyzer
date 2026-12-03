"""净值历史接口的日期契约测试。

详情页净值折线图（lightweight-charts）按真实日期定位，NavPoint.date
必须是完整 ISO 日期。此前 1Y/3Y 用 %Y-%m、其余周期用 %m-%d 作标签：
同一月的多个净值点会撞成同一个时间点，曲线画不出来（场外基金详情页
走势图恒空的另一半根因——前端只查 K 线、后端日期又不可绘图）。
"""

from __future__ import annotations

import re
from unittest.mock import patch

import pandas as pd
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import fund as fund_api
from services import fund_service


def _nav_frame() -> pd.DataFrame:
    # 同一个月内的三个净值日：旧 %Y-%m 标签下三者会撞成一个点。
    return pd.DataFrame(
        {
            "净值日期": pd.to_datetime(["2026-11-02", "2026-11-16", "2026-11-30"]),
            "单位净值": [1.1000, 1.2100, 1.1550],
            "累计净值": [1.1000, 1.2100, 1.1550],
        }
    )


def test_nav_history_returns_full_iso_dates() -> None:
    app = FastAPI()
    app.include_router(fund_api.router, prefix="/api")
    with patch.object(fund_service, "nav_history", return_value=_nav_frame()):
        with TestClient(app) as client:
            resp = client.get("/api/funds/110022/nav-history?period=1Y")
    assert resp.status_code == 200
    points = resp.json()
    assert [p["date"] for p in points] == ["2026-11-02", "2026-11-16", "2026-11-30"]
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", p["date"]) for p in points)
    # nav 是单位净值原值，不被 normalized 顶替
    assert [p["nav"] for p in points] == [1.1, 1.21, 1.155]
