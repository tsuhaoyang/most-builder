"""WP6 關卡：golden 逐位元。project_rows(fixture) 的 csv_text == expected CSV（bit-exact）。"""
from __future__ import annotations

import pathlib

import pytest

from ddm_v2.lb_projection.adapter import load_fixture
from ddm_v2.lb_projection.project import project_rows

pytestmark = pytest.mark.unit

_REPO = pathlib.Path(__file__).resolve().parents[2]
_FX = _REPO / "docs" / "lb-integration" / "fixtures" / "server_node_worksheet.json"
_EXPECTED = _REPO / "docs" / "lb-integration" / "fixtures" / "server_node_tasks.expected.csv"


def test_golden_bit_exact() -> None:
    rows, _meta = load_fixture(_FX)
    result = project_rows(rows)
    expected = _EXPECTED.read_text()
    assert result.errors == [], f"unexpected errors: {result.errors}"
    # 逐列比對定位第一處差異
    got_lines = result.csv_text.splitlines()
    exp_lines = expected.splitlines()
    assert len(got_lines) == len(exp_lines), f"line count {len(got_lines)} != {len(exp_lines)}"
    for i, (g, e) in enumerate(zip(got_lines, exp_lines)):
        assert g == e, f"line {i} differs:\n  got={g}\n  exp={e}"
    assert result.csv_text == expected


def test_golden_tmu_conservation() -> None:
    """Σ motion(total_tmu × freq) == Σ task(duration_tmu × (quantity if cyclic else 1))；ms 域同為 93 724（ADR-044 前後相同）。"""
    from ddm_v2.lb_projection.quantity import plan_quantity

    rows, _meta = load_fixture(_FX)
    result = project_rows(rows)
    lhs = sum(r.cycle.total_tmu * r.frequency for r in rows)
    rhs = 0.0
    for r in rows:
        q = plan_quantity(r)
        rhs += q.duration_tmu * (q.quantity if q.qty_scope == "cyclic" else 1)
    assert lhs == pytest.approx(2603.445, abs=1e-9)
    assert rhs == pytest.approx(lhs, abs=1e-6)
    assert sum(t.duration * (t.quantity if t.qty_scope == "cyclic" else 1) for t in result.tasks) == 93724


def test_golden_one_task_per_motion() -> None:
    """ADR-044：24 個 motion → 24 列，source_wi_row_id 不重複。"""
    rows, _meta = load_fixture(_FX)
    result = project_rows(rows)
    assert len(result.tasks) == len(rows) == 24
    assert len({t.source_wi_row_id for t in result.tasks}) == 24
