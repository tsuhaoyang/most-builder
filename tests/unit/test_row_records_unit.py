"""處理紀錄的差異與大小上限（ADR-041 §3）：純函式。"""
from __future__ import annotations

import uuid

import pytest

pytestmark = pytest.mark.unit


def test_diff_and_bounds():
    from ddm_v2.services.v2.row_records import _bounded, diff

    assert diff({"a": 1, "b": "x"}, {"a": 1.0, "b": "y", "c": None}) == {"b": ["x", "y"]}
    assert diff({"u": uuid.UUID(int=1)}, {"u": str(uuid.UUID(int=1))}) == {}
    big = _bounded({"k": "x" * 1000}, 8000)
    assert big["k"].endswith("…") and len(big["k"]) == 301
    assert _bounded({f"k{i}": "x" * 299 for i in range(100)}, 8000)["truncated"] is True


def test_diff_does_not_mix_bool_and_numbers():
    from ddm_v2.services.v2.row_records import diff

    assert diff({"offline": 1}, {"offline": True}) == {"offline": [1, True]}
    assert diff({"offline": False}, {"offline": False}) == {}


def test_bounded_makes_values_jsonable_and_drops_nul():
    from ddm_v2.services.v2.row_records import _bounded

    out = _bounded({"u": uuid.UUID(int=2), "s": "a\x00b"}, 6000)
    assert out == {"u": str(uuid.UUID(int=2)), "s": "ab"}
