"""B4（ADR-035 D10）：hints.py 每規則正／反例（合成 fixture）。純函式、只看結構。

黃金 hints 快照（server_node_hints.expected.json）首次由 agent 產出、經 User 過目後才鎖 assert；
本檔只鎖規則行為（正例出、反例不出）。
"""
from __future__ import annotations

import pytest

from ddm_v2.lb_projection.hints import hints
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.project import project_rows

pytestmark = pytest.mark.unit


def _cm(seq, *, freq=1, x_seconds=0.0, segment=None, cs="", x_code=None, head=True, machine_unattended=None):
    slots = {"4": {"x_seconds": x_seconds}} if x_seconds else {}
    if x_code:
        slots.setdefault("4", {})["x_code"] = x_code
    # 群組列：head 帶 ascription=main+level，其餘 None（對齊 derive/hydrate）
    lvl = {"countersignature": cs, "order": seq}
    if head:
        lvl["ascription"] = "main"
        lvl["level"] = "1"
    else:
        lvl["ascription"] = None
        lvl["level"] = None
    return ProjectionRow.model_validate({
        "wi_row_id": f"00000000-0000-4000-8000-{seq:012d}", "seq_no": seq,
        "frequency": freq,
        "cycle": {"seq_kind": "CM",
                  "x_seconds": x_seconds, "total_tmu": 30,
                  "narrative_en": f"row {seq}", "slot_inputs": {"seq": "CM", "slots": slots}},
        "level": lvl,
        "lb_tags": {"segment": segment, "machine_unattended": machine_unattended},
    })


def _hints_of(rows):
    res = project_rows(rows)
    return {h.kind for h in hints(res, rows)}, hints(res, rows)


def test_machine_time_positive_and_negative():
    kinds, _ = _hints_of([_cm(1, x_seconds=3.0), _cm(2, x_seconds=0.0)])
    assert "H_MACHINE_TIME" in kinds  # x_seconds>=1 且 machine_unattended 未回答（None）
    # 反例：x_seconds<1 不出
    kinds2, hs = _hints_of([_cm(1, x_seconds=0.2)])
    assert "H_MACHINE_TIME" not in kinds2


def test_machine_time_not_asked_once_answered():
    """B7：machine_unattended 已回答（True/False）→ H_MACHINE_TIME 不再問。"""
    kinds_t, _ = _hints_of([_cm(1, x_seconds=3.0, machine_unattended=True)])
    assert "H_MACHINE_TIME" not in kinds_t
    kinds_f, _ = _hints_of([_cm(1, x_seconds=3.0, machine_unattended=False)])
    assert "H_MACHINE_TIME" not in kinds_f
    # params 帶 x_seconds（未回答時）
    _k, hs = _hints_of([_cm(1, x_seconds=3.0)])
    h = next(h for h in hs if h.kind == "H_MACHINE_TIME")
    assert h.params == {"x_seconds": 3.0}


def test_lot_run_segment_positive_and_negative():
    # 正例：同 chain(sub7) 連續兩列 freq=8、無 segment
    rows = [_cm(1, freq=8, cs="sub7", head=True), _cm(2, freq=8, cs="sub7", head=False)]
    kinds, hs = _hints_of(rows)
    assert "H_LOT_RUN_SEGMENT" in kinds
    h = next(h for h in hs if h.kind == "H_LOT_RUN_SEGMENT")
    assert h.params == {"frequency": 8}
    # 反例：已帶 segment → 不出
    rows2 = [_cm(1, freq=8, cs="sub7", segment="batch1", head=True), _cm(2, freq=8, cs="sub7", segment="batch1", head=False)]
    kinds2, _ = _hints_of(rows2)
    assert "H_LOT_RUN_SEGMENT" not in kinds2
    # 反例：freq=1 → 不出
    kinds3, _ = _hints_of([_cm(1, freq=1, cs="sub7", head=True), _cm(2, freq=1, cs="sub7", head=False)])
    assert "H_LOT_RUN_SEGMENT" not in kinds3


def test_hints_pure_and_deterministic():
    rows = [_cm(1, x_seconds=3.0), _cm(2, freq=8, cs="sub7", head=True), _cm(3, freq=8, cs="sub7", head=False)]
    res = project_rows(rows)
    a = [h.as_dict() for h in hints(res, rows)]
    b = [h.as_dict() for h in hints(res, rows)]
    assert a == b  # 相同輸入相同輸出


# ── 黃金快照鎖定（B4b；架構師核准 6 條）──
import json as _json  # noqa: E402
import pathlib as _pathlib  # noqa: E402

_SNAP = _pathlib.Path(__file__).resolve().parents[2] / "docs" / "lb-integration" / "fixtures" / "server_node_hints.expected.json"
_FX = _pathlib.Path(__file__).resolve().parents[2] / "docs" / "lb-integration" / "fixtures" / "server_node_worksheet.json"


def test_golden_hints_snapshot():
    from ddm_v2.lb_projection.adapter import load_fixture

    rows, _ = load_fixture(_FX)
    res = project_rows(rows)
    got = [h.to_dict() for h in hints(res, rows)]
    expected = _json.loads(_SNAP.read_text())
    assert got == expected  # list of dict，含順序，逐項相等
    assert got == []  # ADR-044：H_TOOL_DECOMPOSED 移除；machine 三列已回答、無 lot run 缺 segment
