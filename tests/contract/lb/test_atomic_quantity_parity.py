"""前端 atomic 次數預警與後端匯出的一致性（ADR-046）。

前端 `precedenceLogic.quantityOf`（預警用）與後端 `lb_projection.plan_quantity`（匯出，權威）規則各寫一份，
這裡用同一份案例表 `atomic_quantity_cases.json` 釘住後端這一邊；前端那一邊在
`src/frontend/e2e/precedence-logic.spec.ts` 讀同一份檔。兩邊任何一邊改規則，案例表或測試就會紅。
"""
from __future__ import annotations

import json
import pathlib

import pytest

from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.project import project_rows
from ddm_v2.lb_projection.quantity import plan_quantity

pytestmark = pytest.mark.contract

_CASES = json.loads((pathlib.Path(__file__).parent / "atomic_quantity_cases.json").read_text(encoding="utf-8"))["cases"]


def _row(n: int, frequency: float | None, simo: bool) -> ProjectionRow:
    return ProjectionRow.model_validate({
        "wi_row_id": f"00000000-0000-4000-8000-{n:012d}", "seq_no": n, "key_parts": "P", "sub_activity": "S",
        "frequency": frequency if frequency is not None else 0,
        "simo_group_id": "SIMO-1" if simo else None,
        "cycle": {"seq_kind": "GM", "total_tmu": 22, "narrative_en": f"do {n}"},
        "level": {}, "lb_tags": {}, "precedence_mode": "explicit", "preds": [],
    })


@pytest.mark.parametrize("case", _CASES, ids=[c["name"] for c in _CASES])
def test_backend_export_matches_shared_case_table(case: dict) -> None:
    row = _row(1, case["frequency"], case["simo"])
    res = project_rows([row])
    got = {t.source_wi_row_id: t.quantity for t in res.tasks}
    want = case["exported_quantity"]
    if want is None:
        assert row.wi_row_id not in got  # SIMO 從屬列不輸出
    else:
        assert got.get(row.wi_row_id) == want
        assert plan_quantity(row).quantity == want
