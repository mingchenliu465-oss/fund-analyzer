"""指标计算依据字段：与指标同一次计算产出，缺失如实为 None。

前端「计算依据」展开卡只展示这些字段、不重算；这里锁定：
- 最大回撤峰谷日期与 max_drawdown 同源（并列保留首次谷底）；
- 无回撤时峰谷日期为 None，不编造；
- 观测数/单日样本数/统计起止与实际样本一致；
- 近一年收益披露实际起止观测日（起点不一定恰好相隔 365 天）；
- 共同区间比较透传峰谷日期。
"""

from datetime import date, timedelta

import pandas as pd

from services import fund_service
from services.comparison_service import compare_cleaned, drawdown_episodes


def _frame(points):
    # 无分红时单位/累计一致，总收益指数即该序列，可直接手算期望。
    return pd.DataFrame(
        [(pd.Timestamp(day), value, value) for day, value in points],
        columns=["净值日期", "单位净值", "累计净值"],
    )


def test_max_drawdown_peak_trough_dates_match_metric():
    start = date(2026, 11, 2)  # 周一，连续自然日不触发跨缺口剔除
    values = [1.0, 2.0, 1.0, 1.5, 3.0]
    points = [(start + timedelta(days=i), v) for i, v in enumerate(values)]
    metrics = fund_service._metrics_from_nav(_frame(points), "股票型")
    assert metrics.max_drawdown == -0.5
    assert metrics.max_drawdown_peak_date == "2026-11-03"
    assert metrics.max_drawdown_trough_date == "2026-11-04"
    assert metrics.observations == 5
    assert metrics.daily_return_samples == 4
    assert metrics.data_start == "2026-11-02"
    assert metrics.data_end == "2026-11-06"


def test_no_drawdown_peak_trough_are_none_not_fabricated():
    start = date(2026, 11, 2)
    points = [(start + timedelta(days=i), 1.0 + 0.1 * i) for i in range(4)]
    metrics = fund_service._metrics_from_nav(_frame(points), "股票型")
    assert metrics.max_drawdown == 0.0
    assert metrics.max_drawdown_peak_date is None
    assert metrics.max_drawdown_trough_date is None


def test_evidence_dates_none_without_date_column():
    frame = pd.DataFrame({"单位净值": [1.0, 2.0, 1.0], "累计净值": [1.0, 2.0, 1.0]})
    metrics = fund_service._metrics_from_nav(frame, "股票型")
    assert metrics.max_drawdown == -0.5
    assert metrics.data_start is None
    assert metrics.data_end is None
    assert metrics.max_drawdown_peak_date is None
    assert metrics.max_drawdown_trough_date is None
    assert metrics.observations == 3


def test_yearly_return_discloses_actual_observation_dates():
    points = [
        (date(2024, 1, 2), 1.0),
        (date(2024, 6, 3), 1.1),
        (date(2025, 1, 2), 1.2),
        (date(2025, 1, 3), 1.3),
    ]
    returns = fund_service._returns_from_nav(_frame(points))
    # 目标日 = 2025-01-03 - 365 天 = 2024-01-04，起点取此前最近观测 01-02。
    assert returns.yearly == 1.3 / 1.0 - 1
    assert returns.yearly_start_date == "2024-01-02"
    assert returns.yearly_end_date == "2025-01-03"


def test_yearly_unavailable_keeps_dates_none():
    start = date(2026, 11, 2)
    points = [(start + timedelta(days=i), 1.0 + 0.01 * i) for i in range(10)]
    returns = fund_service._returns_from_nav(_frame(points))
    assert returns.yearly is None
    assert returns.yearly_start_date is None
    assert returns.yearly_end_date is None


def test_comparison_metrics_carry_drawdown_peak_trough():
    start = date(2024, 1, 1)
    days = [start + timedelta(days=i) for i in range(30)]

    def entry(code, values):
        frame = pd.DataFrame(
            [(pd.Timestamp(day), v, v, v) for day, v in zip(days, values)],
            columns=["净值日期", "单位净值", "累计净值", "总收益指数"],
        )
        return {
            "code": code,
            "name": None,
            "frame": frame,
            "unavailable_reason": None,
            "duplicates_removed": 0,
            "invalid_rows_removed": 0,
            "is_etf": False,
            "nav_status": None,
        }

    # A：第 10 天见顶 2.0、第 20 天见底 1.0，其余持平；B 全程持平。
    a_values = [1.0] * 30
    a_values[9] = 2.0
    for i in range(10, 20):
        a_values[i] = 2.0 - (i - 9) * 0.1
    a_values[19] = 1.0
    result = compare_cleaned(
        [entry("A", a_values), entry("B", [1.0] * 30)], "ALL", days[-1]
    )
    assert result["status"] == "ok"
    metrics_a = result["funds"][0]["metrics"]
    assert metrics_a["max_drawdown"] == -0.5
    assert metrics_a["max_drawdown_peak_date"] == days[9].isoformat()
    assert metrics_a["max_drawdown_trough_date"] == days[19].isoformat()
    metrics_b = result["funds"][1]["metrics"]
    assert metrics_b["max_drawdown"] == 0.0
    assert metrics_b["max_drawdown_peak_date"] is None
    assert metrics_b["max_drawdown_trough_date"] is None


def test_peak_date_moves_to_recovery_day_like_episodes():
    # [1, 0.9, 1, 0.8]：第 3 天触及前高即修复，最大回撤的峰日是第 3 天，
    # 不能跨越已修复的回撤事件报第 1 天（与 drawdown_episodes 同取舍）。
    start = date(2026, 11, 2)
    values = [1.0, 0.9, 1.0, 0.8]
    points = [(start + timedelta(days=i), v) for i, v in enumerate(values)]
    metrics = fund_service._metrics_from_nav(_frame(points), "股票型")
    assert metrics.max_drawdown_peak_date == "2026-11-04"
    assert metrics.max_drawdown_trough_date == "2026-11-05"
    episodes = drawdown_episodes([day for day, _ in points], values)
    assert episodes[0]["peak_date"] == metrics.max_drawdown_peak_date
    assert episodes[0]["trough_date"] == metrics.max_drawdown_trough_date


def test_float_noise_drawdown_has_no_peak_trough_dates():
    start = date(2026, 11, 2)
    values = [1.0, 1.0 - 1e-10, 1.0]
    points = [(start + timedelta(days=i), v) for i, v in enumerate(values)]
    metrics = fund_service._metrics_from_nav(_frame(points), "股票型")
    assert metrics.max_drawdown_peak_date is None
    assert metrics.max_drawdown_trough_date is None


def test_yearly_start_date_survives_duplicate_index():
    points = [
        (date(2024, 1, 2), 1.0),
        (date(2024, 6, 3), 1.1),
        (date(2025, 1, 2), 1.2),
        (date(2025, 1, 3), 1.3),
    ]
    frame = _frame(points)
    frame.index = [0, 1, 0, 1]
    # ETF 分支不走加法口径的 reindex，能到达 _pct_for_days 的位置取值。
    returns = fund_service._returns_from_nav(frame, is_etf=True)
    assert returns.yearly_start_date == "2024-01-02"
    assert returns.yearly_end_date == "2025-01-03"
