"""建模政策的距離與 B 門檻解析（ADR-040 D3，V1）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from ddm_v2.services.v2.policy_service import DEFAULT_BODY_SETTINGS, DEFAULT_DISTANCE_SETTINGS, distance_settings

pytestmark = pytest.mark.unit


def test_frozen_defaults_for_versions_without_settings():
    # 舊版本（含 V1）靠這組值；改它等於悄悄改既有工時表的距離
    assert DEFAULT_DISTANCE_SETTINGS == {"reach_foot_threshold_cm": 70.0, "person_offset_cm": [0.0, 0.0, 140.0]}
    assert DEFAULT_BODY_SETTINGS == {"body_height_cm": 170.0, "bend_below_cm": 50.0, "overhead_above_cm": 150.0}
    s, src = distance_settings(SimpleNamespace(policy_json={}))
    assert src == "default" and s["person_offset_cm"] == [0.0, 0.0, 140.0] and s["bend_below_cm"] == 50.0


def test_policy_without_body_keys_gets_body_defaults():
    old = SimpleNamespace(policy_json={"distance": {"reach_foot_threshold_cm": 60, "person_offset_cm": [0, 0, 130]}})
    s, src = distance_settings(old)
    assert src == "policy"
    assert (s["reach_foot_threshold_cm"], s["person_offset_cm"], s["overhead_above_cm"]) == (60.0, [0.0, 0.0, 130.0], 150.0)


def test_policy_with_body_keys():
    p = SimpleNamespace(policy_json={"distance": {"reach_foot_threshold_cm": 70, "person_offset_cm": [0, 0, 95],
                                                  "body_height_cm": 165, "bend_below_cm": 45, "overhead_above_cm": 155}})
    s, _ = distance_settings(p)
    assert (s["person_offset_cm"][2], s["body_height_cm"], s["bend_below_cm"], s["overhead_above_cm"]) == (95.0, 165.0, 45.0, 155.0)


def test_settings_input_validation():
    from pydantic import ValidationError

    from ddm_v2.schemas.v2.distance import DistanceSettingsIn

    ok = DistanceSettingsIn(reach_foot_threshold_cm=70, person_offset_cm=[0, 0, 95])
    assert ok.bend_below_cm is None  # 省略＝沿用目前版本
    DistanceSettingsIn(reach_foot_threshold_cm=70, person_offset_cm=[0, 0, 95], bend_below_cm=45, overhead_above_cm=160)
    for bad in ({"bend_below_cm": 150, "overhead_above_cm": 150}, {"bend_below_cm": 45.55}, {"body_height_cm": 90},
                {"overhead_above_cm": 0}):
        with pytest.raises(ValidationError):
            DistanceSettingsIn(reach_foot_threshold_cm=70, person_offset_cm=[0, 0, 95], **bad)
