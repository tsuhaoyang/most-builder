"""B4（ADR-035 D10）：build_report 黃金形狀 + include_tasks 鍵序 + 既有鍵回歸。"""
from __future__ import annotations

import pathlib

import pytest

from ddm_v2.lb_projection.adapter import load_fixture
from ddm_v2.lb_projection.emit import COLUMNS
from ddm_v2.lb_projection.project import project_rows
from ddm_v2.lb_projection.report import build_report

pytestmark = pytest.mark.unit

_FX = pathlib.Path(__file__).resolve().parents[2] / "docs" / "lb-integration" / "fixtures" / "server_node_worksheet.json"


def _report(include_tasks=False):
    rows, _ = load_fixture(_FX)
    res = project_rows(rows)
    return build_report(res, rows, include_tasks=include_tasks), rows


def test_report_golden_shape():
    rep, rows = _report()
    assert rep["tasks_out"] == 24
    assert len(rep["rows"]) == 24
    # 既有鍵（回歸 lb_export_report 形狀）
    for k in ("contract_version", "groups", "atomic_groups", "tool_episodes", "errors", "warnings"):
        assert k in rep
    assert rep["contract_version"] == "most-lb-csv-v1.3"
    assert rep["tool_episodes"] == []  # ADR-044：恆 []，形狀保留
    # 加法鍵
    assert "rows" in rep and "hints" in rep
    assert rep["duration_unit"] == "ms"  # 固定欄：LB 部署的 CSV_INPUT_TIME_UNIT 須為 ms


def test_report_general_row_flag():
    rep, _rows = _report()
    a = next(r for r in rep["rows"] if r["wi_row_id"].endswith("000000000001"))
    assert a["is_general"] is True
    assert a["general_role"] == "take_unit"


def test_report_electric_driver_row_is_one_task() -> None:
    rep, _rows = _report()
    # seq9 = 電動起子 repeat×8：一個 motion 一列，repeat 算進 duration（ADR-044）
    e = next(r for r in rep["rows"] if r["wi_row_id"].endswith("000000000009"))
    assert e["parts"] == ["single"]
    assert e["task_ids"] == [9]
    assert e["quantity"] == 1
    assert e["duration_ms_total"] == 6840
    assert e["tool_id"] is None and e["repeat_n"] is None


def test_report_include_tasks_key_order():
    rep, _rows = _report(include_tasks=True)
    assert "tasks" in rep
    assert list(rep["tasks"][0].keys()) == list(COLUMNS)


def test_report_lot_row_multiplies_cyclic() -> None:
    rep, _rows = _report()
    g = next(r for r in rep["rows"] if r["wi_row_id"].endswith("000000000007"))  # DIMM frequency=8
    assert (g["quantity"], g["qty_scope"]) == (8, "cyclic")
    assert g["duration_ms_total"] == 2376 * 8
