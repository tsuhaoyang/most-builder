"""ADR-047 D7 回填的分組邏輯（migration v2_0066 的純函式 plan_backfill）：無 DB。"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest

pytestmark = pytest.mark.unit


def _load():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0066_layout_per_worksheet_version.py"
    spec = importlib.util.spec_from_file_location("_v2_0066_unit", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


M = _load()
T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _ws(sku, version, minutes, pv=None, status="draft"):
    return M.PinRow(worksheet_id=uuid.uuid4(), process_version_id=pv or uuid.uuid4(), sku_id=sku,
                    layout_version_id=version.id, created_at=T0 + timedelta(minutes=minutes), status=status)


def test_single_pin_owns_the_version_and_nothing_is_copied():
    sku = uuid.uuid4()
    v = M.VersionRow(uuid.uuid4(), sku, 1)
    p = _ws(sku, v, 0)
    plan = M.plan_backfill([v], [p])
    assert plan.owners == {v.id: p.process_version_id} and plan.copies == []


def test_earliest_worksheet_keeps_original_others_get_copies_with_the_same_version_no():
    sku = uuid.uuid4()
    v1, v2 = M.VersionRow(uuid.uuid4(), sku, 1), M.VersionRow(uuid.uuid4(), sku, 2)
    late, early, mid = _ws(sku, v1, 30), _ws(sku, v1, 0), _ws(sku, v1, 10)
    plan = M.plan_backfill([v1, v2], [late, early, mid])
    assert plan.owners == {v1.id: early.process_version_id}
    assert [(c.worksheet_id, c.new_version_no) for c in plan.copies] == [
        (mid.worksheet_id, 1), (late.worksheet_id, 1)]          # ADR-047 D7：同號
    assert all(c.source_version_id == v1.id and c.sku_id == sku for c in plan.copies)
    assert len({c.new_version_id for c in plan.copies}) == 2


def test_frozen_worksheet_gets_the_original_even_if_created_later():
    sku = uuid.uuid4()
    v = M.VersionRow(uuid.uuid4(), sku, 1)
    early_draft, late_approved, mid_retired = (_ws(sku, v, 0), _ws(sku, v, 50, status="approved"),
                                               _ws(sku, v, 20, status="retired"))
    plan = M.plan_backfill([v], [early_draft, late_approved, mid_retired])
    assert plan.owners == {v.id: mid_retired.process_version_id}      # 凍結者中最早的
    assert {c.worksheet_id for c in plan.copies} == {early_draft.worksheet_id, late_approved.worksheet_id}


def test_rewrite_endpoints_maps_zone_and_layout_version_ids():
    src, new = uuid.uuid4(), uuid.uuid4()
    z_old, z_new = str(uuid.uuid4()), str(uuid.uuid4())
    ep = {"from": {"zone_id": z_old, "layout_version_id": str(src), "point": [1, 2, 3]},
          "to": {"zone_id": None, "layout_version_id": None, "role": "to"}}
    out = M.rewrite_endpoints(ep, {z_old: z_new}, src, new)
    assert out["from"] == {"zone_id": z_new, "layout_version_id": str(new), "point": [1, 2, 3]}
    assert out["to"] == ep["to"] and ep["from"]["zone_id"] == z_old      # 不改動輸入
    assert M.rewrite_endpoints({}, {z_old: z_new}, src, new) == {}


def test_unpinned_versions_are_left_alone_and_copies_keep_source_numbers():
    a, b = uuid.uuid4(), uuid.uuid4()
    va, vb, orphan = M.VersionRow(uuid.uuid4(), a, 1), M.VersionRow(uuid.uuid4(), b, 5), M.VersionRow(uuid.uuid4(), a, 2)
    plan = M.plan_backfill([va, vb, orphan], [_ws(a, va, 0), _ws(a, va, 1), _ws(b, vb, 0), _ws(b, vb, 1)])
    assert orphan.id not in plan.owners
    by_sku = {c.sku_id: c.new_version_no for c in plan.copies}
    assert by_sku == {a: 1, b: 5}


def test_result_does_not_depend_on_input_order():
    sku = uuid.uuid4()
    v = M.VersionRow(uuid.uuid4(), sku, 1)
    pins = [_ws(sku, v, i) for i in range(4)]
    one = M.plan_backfill([v], pins)
    two = M.plan_backfill([v], list(reversed(pins)))
    assert one.owners == two.owners
    assert [(c.worksheet_id, c.new_version_no) for c in one.copies] == [(c.worksheet_id, c.new_version_no) for c in two.copies]


def test_equal_created_at_breaks_tie_by_worksheet_id():
    sku = uuid.uuid4()
    v = M.VersionRow(uuid.uuid4(), sku, 1)
    a, b = _ws(sku, v, 0), _ws(sku, v, 0)
    first = min(a, b, key=lambda p: str(p.worksheet_id))
    assert M.plan_backfill([v], [a, b]).owners == {v.id: first.process_version_id}


def test_pin_to_another_skus_version_or_unknown_version_fails_fast():
    s1, s2 = uuid.uuid4(), uuid.uuid4()
    v = M.VersionRow(uuid.uuid4(), s1, 1)
    with pytest.raises(ValueError, match="another sku"):
        M.plan_backfill([v], [_ws(s2, v, 0)])
    ghost = M.VersionRow(uuid.uuid4(), s1, 1)
    with pytest.raises(ValueError, match="unknown layout version"):
        M.plan_backfill([v], [_ws(s1, ghost, 0)])
