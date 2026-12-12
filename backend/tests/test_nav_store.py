"""净值最小落库（nav_store）的单元测试。

纪律与被测对象一致：只存累计净值、缺失行丢弃、刷新失败保留旧数据，
库中无数据且取不到时返回空帧，绝不生成替代数据。
"""

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from unittest.mock import Mock

import pandas as pd
import pytest

from services import nav_store


def _frame(pairs):
    return pd.DataFrame(
        {
            "净值日期": pd.to_datetime([p[0] for p in pairs]),
            "单位净值": [p[1] for p in pairs],
            "累计净值": [p[2] for p in pairs],
            "日增长率": [0.0] * len(pairs),
        }
    )


def test_save_and_load_roundtrip(tmp_path):
    db = tmp_path / "nav.db"
    frame = _frame([("2024-01-02", 1.0, 1.5), ("2024-01-03", 1.1, 1.65), ("2024-01-04", 1.2, 1.8)])
    assert nav_store.save_nav("000001", frame, db_path=db) == 3
    loaded = nav_store.load_nav("000001", db_path=db)
    assert list(loaded["累计净值"]) == [1.5, 1.65, 1.8]
    assert [d.strftime("%Y-%m-%d") for d in loaded["净值日期"]] == [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
    ]


def test_load_unknown_code_returns_empty_frame(tmp_path):
    loaded = nav_store.load_nav("999999", db_path=tmp_path / "nav.db")
    assert loaded.empty
    assert list(loaded.columns) == ["净值日期", "累计净值"]


def test_rows_without_cumulative_nav_are_dropped_not_substituted(tmp_path):
    db = tmp_path / "nav.db"
    frame = _frame([("2024-01-02", 1.0, 1.5), ("2024-01-03", 1.1, None), ("2024-01-04", 1.2, 1.8)])
    # 单位净值存在、累计净值缺失的那一行必须被丢弃，绝不回退用单位净值顶替
    assert nav_store.save_nav("000001", frame, db_path=db) == 2
    loaded = nav_store.load_nav("000001", db_path=db)
    assert list(loaded["累计净值"]) == [1.5, 1.8]


def test_save_is_upsert_and_sorted(tmp_path):
    db = tmp_path / "nav.db"
    nav_store.save_nav("000001", _frame([("2024-01-03", 1.1, 1.65), ("2024-01-02", 1.0, 1.5)]), db_path=db)
    nav_store.save_nav("000001", _frame([("2024-01-03", 1.1, 1.66)]), db_path=db)
    loaded = nav_store.load_nav("000001", db_path=db)
    assert list(loaded["累计净值"]) == [1.5, 1.66]


def test_codes_are_isolated(tmp_path):
    db = tmp_path / "nav.db"
    nav_store.save_nav("000001", _frame([("2024-01-02", 1.0, 1.5)]), db_path=db)
    nav_store.save_nav("000002", _frame([("2024-01-02", 2.0, 3.5)]), db_path=db)
    assert list(nav_store.load_nav("000002", db_path=db)["累计净值"]) == [3.5]


def test_missing_columns_raise(tmp_path):
    with pytest.raises(ValueError):
        nav_store.save_nav("000001", pd.DataFrame({"净值日期": [], "单位净值": []}), db_path=tmp_path / "n.db")


def test_get_nav_history_uses_store_then_fetcher(tmp_path):
    db = tmp_path / "nav.db"
    calls = []

    def fetcher(code):
        calls.append(code)
        return _frame([("2024-01-02", 1.0, 1.5), ("2024-01-03", 1.1, 1.65)])

    first = nav_store.get_nav_history("000001", fetcher=fetcher, db_path=db)
    assert list(first["累计净值"]) == [1.5, 1.65]
    assert calls == ["000001"]
    # 第二次必须命中落库，不再调用 fetcher
    second = nav_store.get_nav_history("000001", fetcher=fetcher, db_path=db)
    assert list(second["累计净值"]) == [1.5, 1.65]
    assert calls == ["000001"]


def test_get_nav_history_fetch_failure_returns_empty(tmp_path):
    def failing_fetcher(code):
        return pd.DataFrame(columns=["净值日期", "单位净值", "累计净值", "日增长率"])

    result = nav_store.get_nav_history("000001", fetcher=failing_fetcher, db_path=tmp_path / "nav.db")
    assert result.empty


_T0 = datetime(2024, 1, 5, 9, 0, 0)


def test_refresh_merges_revisions_and_new_dates(tmp_path):
    db = tmp_path / "nav.db"
    fetcher = Mock(
        side_effect=[
            _frame([("2024-01-02", 1.0, 1.5), ("2024-01-03", 1.1, 1.65)]),
            _frame([("2024-01-03", 1.1, 1.66), ("2024-01-04", 1.2, 1.8)]),
        ]
    )
    nav_store.get_nav_history("000001", fetcher, db, now=_T0)
    result = nav_store.get_nav_history("000001", fetcher, db, now=_T0 + timedelta(hours=2))

    assert fetcher.call_count == 2
    assert list(result["净值日期"].dt.strftime("%Y-%m-%d")) == [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
    ]
    assert list(result["累计净值"]) == [1.5, 1.66, 1.8]


@pytest.mark.parametrize("minutes", [30, 60])
def test_no_refresh_within_backoff_interval(tmp_path, minutes):
    db = tmp_path / "nav.db"
    fetcher = Mock(return_value=_frame([("2024-01-02", 1.0, 1.5)]))
    first = nav_store.get_nav_history("000001", fetcher, db, now=_T0)
    second = nav_store.get_nav_history("000001", fetcher, db, now=_T0 + timedelta(minutes=minutes))
    fetcher.assert_called_once_with("000001")
    pd.testing.assert_frame_equal(second, first)


def test_no_refresh_when_today_already_stored(tmp_path):
    db = tmp_path / "nav.db"
    fetcher = Mock(return_value=_frame([("2024-01-05", 1.0, 1.5)]))
    nav_store.get_nav_history("000001", fetcher, db, now=_T0)
    nav_store.get_nav_history("000001", fetcher, db, now=_T0 + timedelta(hours=5))
    fetcher.assert_called_once_with("000001")


@pytest.mark.parametrize(
    "failure", [RuntimeError("上游故障"), None, _frame([])], ids=["error", "none", "empty"]
)
def test_refresh_failure_keeps_stored_data_and_backs_off(tmp_path, failure):
    db = tmp_path / "nav.db"
    fetcher = Mock(side_effect=[_frame([("2024-01-02", 1.0, 1.5)]), failure])
    first = nav_store.get_nav_history("000001", fetcher, db, now=_T0)
    retry_at = _T0 + timedelta(hours=2)

    result = nav_store.get_nav_history("000001", fetcher, db, now=retry_at)
    pd.testing.assert_frame_equal(result, first)
    assert fetcher.call_count == 2
    again = nav_store.get_nav_history(
        "000001", fetcher, db, now=retry_at + timedelta(minutes=10)
    )
    pd.testing.assert_frame_equal(again, first)
    assert fetcher.call_count == 2


def test_missing_fetch_meta_triggers_refresh(tmp_path):
    db = tmp_path / "nav.db"
    nav_store.save_nav("000001", _frame([("2024-01-02", 1.0, 1.5)]), db_path=db, now=_T0)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DELETE FROM nav_fetch_meta WHERE code = ?", ("000001",))
        conn.commit()
    fetcher = Mock(return_value=_frame([("2024-01-03", 1.1, 1.65)]))

    result = nav_store.get_nav_history("000001", fetcher, db, now=_T0)
    fetcher.assert_called_once_with("000001")
    assert list(result["累计净值"]) == [1.5, 1.65]


def test_fetch_meta_uses_latest_date_after_merge(tmp_path):
    db = tmp_path / "nav.db"
    nav_store.save_nav("000001", _frame([("2024-01-05", 1.2, 1.8)]), db_path=db, now=_T0)
    later = _T0 + timedelta(hours=2)
    nav_store.save_nav("000001", _frame([("2024-01-02", 1.0, 1.5)]), db_path=db, now=later)

    with closing(sqlite3.connect(db)) as conn:
        meta = conn.execute(
            "SELECT fetched_at, latest_date FROM nav_fetch_meta WHERE code = ?",
            ("000001",),
        ).fetchone()
    assert meta == (later.isoformat(timespec="seconds"), "2024-01-05")


def test_fetch_exception_propagates_when_store_empty(tmp_path):
    fetcher = Mock(side_effect=RuntimeError("上游故障"))
    with pytest.raises(RuntimeError, match="上游故障"):
        nav_store.get_nav_history("000001", fetcher, tmp_path / "nav.db", now=_T0)


def test_future_nav_date_does_not_block_refresh(tmp_path):
    db = tmp_path / "nav.db"
    t0 = datetime(2026, 12, 12, 18, 0)
    frame = _frame([("2026-12-11", 1.0, 1.5), ("2027-12-11", 9.9, 9.9)])
    assert nav_store.save_nav("000001", frame, db_path=db, now=t0) == 1
    loaded = nav_store.load_nav("000001", db_path=db)
    assert list(loaded["累计净值"]) == [1.5]
    # 两小时后仍应刷新，而不是被未来日期当作已取得今日净值。
    fetcher = Mock(return_value=_frame([("2026-12-12", 1.1, 1.65)]))
    result = nav_store.get_nav_history(
        "000001", fetcher, db, now=t0 + timedelta(hours=2)
    )
    fetcher.assert_called_once()
    assert list(result["累计净值"]) == [1.5, 1.65]
