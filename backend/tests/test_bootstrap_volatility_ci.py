"""循环区块 Bootstrap 波动率置信区间回归测试。"""

import numpy as np
import pytest

from services.analysis_service import _bootstrap_volatility_ci


def test_bootstrap_volatility_ci_does_not_degenerate_at_n30():
    # n=30、区块长度为 3 时，旧等差法两种步长模 30 均为 15，每次重复抽取相同的两个区块。
    returns = np.linspace(0.001, 0.030, 30)
    returns[1::2] *= -1

    ci = _bootstrap_volatility_ci(returns, "000001")

    assert ci is not None
    assert 0 < ci.lower < ci.upper
    assert ci.lower <= np.std(returns, ddof=0) * np.sqrt(252) <= ci.upper


@pytest.mark.parametrize("code", ["000001", "000002"])
def test_bootstrap_volatility_ci_is_reproducible(code):
    returns = np.linspace(-0.025, 0.035, 31)

    first = _bootstrap_volatility_ci(returns, code)
    second = _bootstrap_volatility_ci(returns, code)

    assert first is not None
    assert first == second


def test_bootstrap_volatility_ci_rejects_short_history():
    assert _bootstrap_volatility_ci(np.linspace(-0.01, 0.01, 19), "000001") is None


@pytest.mark.parametrize("value", [np.inf, -np.inf, np.nan])
def test_bootstrap_volatility_ci_rejects_non_finite_returns(value):
    returns = np.linspace(-0.01, 0.01, 30)
    returns[10] = value

    assert _bootstrap_volatility_ci(returns, "000001") is None


def test_bootstrap_volatility_ci_allows_constant_returns():
    ci = _bootstrap_volatility_ci(np.full(20, 0.005), "000001")

    assert ci is not None
    assert ci.lower == ci.upper == 0.0


def test_block_starts_do_not_cross_data_gaps():
    from services.analysis_service import _valid_block_starts

    # n=10, block=3, 断点在下标 5：起点 3(3,4,5)、4(4,5,6) 跨断点被排除，
    # 其余含环绕起点 8(8,9,0)、9(9,0,1) 合法。
    starts = _valid_block_starts(10, 3, {5})
    assert starts.tolist() == [0, 1, 2, 5, 6, 7, 8, 9]
    # 无断点时全部起点合法（纯循环区块）。
    assert _valid_block_starts(10, 3, set()).tolist() == list(range(10))


def test_bootstrap_with_gap_breaks_still_reproducible_and_non_degenerate():
    returns = np.linspace(0.001, 0.030, 30)
    returns[1::2] *= -1
    first = _bootstrap_volatility_ci(returns, "000001", {15})
    second = _bootstrap_volatility_ci(returns, "000001", {15})
    assert first is not None and first == second
    assert 0 < first.lower < first.upper


def test_extreme_segmentation_does_not_return_degenerate_ci():
    # 每段长度 2 < block 3：唯一合法起点是环绕区块，600 次抽样会重复
    # 同一区块给出虚假零宽区间，必须判不可用。
    returns = np.linspace(-0.03, 0.03, 21)
    breaks = set(range(1, 20, 2))
    assert _bootstrap_volatility_ci(returns, "000001", breaks) is None


def test_isolated_segment_observation_blocks_ci():
    # 中间孤立段的极端收益无法进入任何合法区块时，区间会系统性
    # 低估波动率，必须判不可用而不是输出过窄区间。
    returns = np.tile([0.001, -0.001], 10)
    returns[10] = 0.10
    assert _bootstrap_volatility_ci(returns, "000001", {10, 11}) is None
