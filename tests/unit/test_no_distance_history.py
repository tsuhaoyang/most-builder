"""標「無距離」清掉的原值：只說明現在仍是 0 的格位。"""
import pytest

from ddm_v2.services.v2.no_distance_history import still_cleared

ZERO = {"reach_cm": 0, "foot_cm": 0}


def _m(*cm: float) -> dict:
    return {"m_components": [{"verb_code": "m_push", "distance_cm": x} for x in cm]}


@pytest.mark.parametrize(("was", "cycle", "want"), [
    ({"a0": [30, 0], "a6": [0, 10]}, {"a0": ZERO, "a6": ZERO}, {"a0": [30, 0], "a6": [0, 10]}),
    ({"a0": [30, 0]}, {"a0": {"reach_cm": 5, "foot_cm": 0}}, {}),  # 人又填了
    ({"a0": [0, 0]}, {"a0": ZERO}, {}),  # 本來就是 0
    ({"a3": [30, 0]}, {"a3": None}, {}),  # 換成沒有這一格的序列
    ({"m3": [30, 12]}, {"m3": _m(0, 0)}, {"m3": [30, 12]}),
    ({"m3": [30, 12]}, {"m3": _m(0)}, {}),  # 段數不同，對不回去
    ({"m3": [30, 12]}, {"m3": _m(0, 12)}, {}),
    ({}, {"a0": ZERO}, {}),
])
def test_still_cleared(was, cycle, want):
    assert still_cleared(was, cycle) == want
