"""calculator 的边界防护：大指数与大结果必须快速拒绝。"""

import time

import pytest

from app.agent.tools import calculator


def test_basic_arithmetic():
    assert calculator("(3+5)*2") == "16"
    assert calculator("2**10") == "1024"


def test_blocks_huge_exponent_fast():
    started = time.perf_counter()
    with pytest.raises(ValueError):
        calculator("9**9**9")
    # 必须在毫秒级拒绝，而不是开始计算
    assert time.perf_counter() - started < 0.5


def test_blocks_huge_result():
    with pytest.raises(ValueError):
        calculator("999999999999999999999**100")


def test_allows_reasonable_large_number():
    assert calculator("10**50") == str(10**50)
