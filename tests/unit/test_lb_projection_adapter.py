"""WP2 關卡：fixture 24 列全數 validate；read_worksheet dict → ProjectionRow 對齊。

出處：Spec §1、§2；實作書 WP2。
"""
from __future__ import annotations

import pathlib

import pytest

from ddm_v2.lb_projection.adapter import load_fixture, rows_from_worksheet
from ddm_v2.lb_projection.models import ProjectionRow

pytestmark = pytest.mark.unit

_REPO = pathlib.Path(__file__).resolve().parents[2]
_GOLDEN_JSON = _REPO / "docs" / "lb-integration" / "fixtures" / "server_node_worksheet.json"


def test_fixture_24_rows_validate() -> None:
    rows, meta = load_fixture(_GOLDEN_JSON)
    assert len(rows) == 24
    assert all(isinstance(r, ProjectionRow) for r in rows)
    assert meta["contract_version"] == "most-lb-csv-v1.3"


def test_fixture_row_shapes() -> None:
    rows, _ = load_fixture(_GOLDEN_JSON)
    by_seq = {r.seq_no: r for r in rows}
    # general row (A)：is_general + take_unit
    r1 = by_seq[1]
    assert r1.lb_tags.is_general is True
    assert r1.lb_tags.general_role == "take_unit"
    assert r1.cycle.seq_kind == "GM"
    # WI-I（電動起子，slot repeat ×8 已算進 total_tmu）：一個 motion 一列
    r9 = by_seq[9]
    assert r9.cycle.total_tmu == 190
    assert r9.level.countersignature == "cub40"


def test_rows_from_worksheet_mapping() -> None:
    """read_worksheet() 形狀（slot_inputs + level LB 欄）→ ProjectionRow。"""
    data = {
        "rows": [
            {
                "wi_row_id": "00000000-0000-4000-8000-0000000000aa",
                "seq_no": 1,
                "sub_activity": "sub act",
                "key_parts": "KP",
                "hand": "RH",
                "object_vocab_id": "scanner",  # ADR-044 起投影層不讀詞彙欄，帶了也無妨
                "frequency": 2,
                "simo_group_id": None,
                "cycle": {
                    "seq_kind": "CM",
                    "total_tmu": 190,
                    "tech_line": "A16 B0 G6 M24 X48 I80 A16",
                    "narrative": "fasten screw",
                    "narrative_en": "fasten screw",
                    "slot_inputs": {"x4": {"x_seconds": 0.216}},
                },
                "level": {
                    "ascription": "main", "level": "2", "countersignature": "cub40",
                    "parent_countersignature": None, "order": 1, "number": None, "number_count": None,
                    "offline": False, "is_general": False, "segment": "screw",
                },
            }
        ]
    }
    rows = rows_from_worksheet(data)
    assert len(rows) == 1
    r = rows[0]
    assert r.wi_row_id == "00000000-0000-4000-8000-0000000000aa"
    assert r.frequency == 2
    assert r.cycle.total_tmu == 190
    assert r.cycle.x_seconds == pytest.approx(0.216)
    assert r.cycle.narrative_en == "fasten screw"
    assert r.level.countersignature == "cub40"
    assert r.lb_tags.segment == "screw"
