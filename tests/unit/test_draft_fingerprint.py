"""草稿計算的輸入指紋（ADR-041 §3.4／§3.5 修訂）：釘住的設置版本、作業員、各端點座標、政策、格位任一改變，指紋就變。"""
from __future__ import annotations

import uuid

import pytest

from ddm_v2.services.v2 import distance_service as dist
from ddm_v2.services.v2.draft_distance_service import compute_fingerprint

pytestmark = pytest.mark.unit

CONTENT = {"cycle": {"seq": "GM", "a0": {"reach_cm": 5}}}


def _loc(version=None, operator=None):
    return dist.Locator({}, {}, operator, version)


def testcompute_fingerprint_is_stable_and_sensitive_to_version_operator_policy_and_cycle():
    v1, v2, pol = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    base = compute_fingerprint(CONTENT, _loc(v1, (0.0, 0.0, 95.0)), pol)
    assert base == compute_fingerprint(CONTENT, _loc(v1, (0.0, 0.0, 95.0)), pol)
    assert base != compute_fingerprint(CONTENT, _loc(v2, (0.0, 0.0, 95.0)), pol), "改用另一版（座標相同也算）要重算"
    assert base != compute_fingerprint(CONTENT, _loc(v1, (0.0, 0.0, 100.0)), pol)
    assert base != compute_fingerprint(CONTENT, _loc(v1, None), pol)
    assert base != compute_fingerprint(CONTENT, _loc(v1, (0.0, 0.0, 95.0)), uuid.uuid4())
    assert base != compute_fingerprint({"cycle": {"seq": "GM", "a0": {"reach_cm": 6}}}, _loc(v1, (0.0, 0.0, 95.0)), pol)
    # rule_set_code 不算輸入
    same = {"cycle": {"seq": "GM", "a0": {"reach_cm": 5}, "rule_set_code": "X"}}
    assert base == compute_fingerprint(same, _loc(v1, (0.0, 0.0, 95.0)), pol)
