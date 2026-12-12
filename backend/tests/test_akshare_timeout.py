"""回归测试：`_call_akshare` 超时信息保留 + 全量净值超时放宽。

条目 2 数据可靠性审计（2026-10-26）发现：超时抛出的 TimeoutError 本身
无消息，日志里失败原因为空，无法定位是超时还是上游报错；且默认 3 秒
对“成立来”全量净值偏紧。2026-10-31 用户批准全部修后落地：
超时异常带调用名与 `timeout after Xs`；上游异常原样透传（与超时可
区分）；只有 `_fetch_nav_history` 的两路全量调用放宽到 15 秒。
"""

import os
import time
from threading import BoundedSemaphore, Event
from unittest.mock import patch

import pandas as pd
import pytest

from services import fund_service


@pytest.fixture(autouse=True)
def _enable_subprocess(monkeypatch):
    """本文件验证子进程隔离本身，覆盖 conftest 的默认关闭。"""
    monkeypatch.setenv("FUND_ANALYZER_AKSHARE_SUBPROCESS", "1")


def _slow_callable():
    time.sleep(2)
    return "never"


def _boom_callable():
    raise RuntimeError("upstream exploded")


def test_timeout_error_carries_call_name_and_seconds():
    with pytest.raises(TimeoutError) as excinfo:
        fund_service._call_akshare(_slow_callable, timeout=1)
    message = str(excinfo.value)
    assert "_slow_callable" in message
    assert "timeout after 1s" in message


def test_upstream_exception_propagates_unchanged_not_as_timeout():
    with pytest.raises(RuntimeError, match="upstream exploded"):
        fund_service._call_akshare(_boom_callable, timeout=5)


def test_success_within_timeout_returns_value():
    assert fund_service._call_akshare(lambda: 42, timeout=5) == 42


def test_timed_out_worker_killed_and_slot_released():
    """子进程隔离：超时杀掉 worker，名额立即归还，不留失控线程。"""
    slots = BoundedSemaphore(1)
    with patch.object(fund_service, "_AKSHARE_SLOTS", slots):
        with pytest.raises(TimeoutError, match="timeout after 0s"):
            fund_service._call_akshare(_slow_callable, timeout=0)
        # 名额已归还：下一次调用可立即执行。
        assert fund_service._call_akshare(lambda: 42, timeout=5) == 42


def test_rejected_when_all_slots_in_flight():
    slots = BoundedSemaphore(1)
    assert slots.acquire(blocking=False)
    try:
        with patch.object(fund_service, "_AKSHARE_SLOTS", slots):
            start = time.monotonic()
            with pytest.raises(TimeoutError, match="rejected: too many in-flight calls"):
                fund_service._call_akshare(lambda: 42, timeout=5)
            assert time.monotonic() - start < 1
    finally:
        slots.release()


def test_worker_start_failure_releases_slot(monkeypatch):
    import multiprocessing

    real_get_context = multiprocessing.get_context

    class _BrokenProcess:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("cannot start worker")

    class _Ctx:
        Pipe = staticmethod(real_get_context("fork").Pipe)
        Process = _BrokenProcess

    monkeypatch.setattr(fund_service.multiprocessing, "get_context", lambda method: _Ctx())
    with patch.object(fund_service, "_AKSHARE_SLOTS", BoundedSemaphore(1)):
        with pytest.raises(RuntimeError, match="cannot start worker"):
            fund_service._call_akshare(lambda: 42, timeout=5)
    monkeypatch.undo()
    assert fund_service._call_akshare(lambda: 42, timeout=5) == 42


def test_nav_history_calls_use_widened_timeout_only_there():
    recorded: list[int | None] = []

    def _recorder(func, *args, **kwargs):
        recorded.append(kwargs.get("timeout"))
        if kwargs.get("indicator") == "累计净值走势":
            return pd.DataFrame(
                [("2026-01-02", 1.10), ("2026-01-05", 1.11)],
                columns=["净值日期", "累计净值"],
            )
        return pd.DataFrame(
            [("2026-01-02", 1.00, 0.10), ("2026-01-05", 1.01, 0.20)],
            columns=["净值日期", "单位净值", "日增长率"],
        )

    with patch.dict(fund_service._CACHE, {}, clear=True), patch.object(
        fund_service, "_call_akshare", side_effect=_recorder
    ):
        frame = fund_service._fetch_nav_history("000001")

    assert len(frame) == 2
    assert recorded == [fund_service._NAV_HISTORY_TIMEOUT] * 2
    assert fund_service._NAV_HISTORY_TIMEOUT > fund_service._AKSHARE_TIMEOUT
