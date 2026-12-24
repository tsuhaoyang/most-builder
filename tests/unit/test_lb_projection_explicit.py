"""ADR-046：explicit 模式的 LB 投影（直接用每列的前置線）。

涵蓋：Kahn 編號保證 前置 < 自己、不做傳遞縮減、SIMO 從屬列與 General 被跨過去、有環時回 E_TASK_GRAPH_INVALID、
level 模式不受影響，以及等價性（golden fixture 轉成 explicit 後 CSV 逐位元相同）。
"""
from __future__ import annotations

import pathlib

import pytest

from ddm_v2.lb_projection.adapter import load_fixture, rows_from_worksheet
from ddm_v2.lb_projection.errors import (
    E_ATOMIC_CROSS_GROUP,
    E_GENERAL_IN_GROUP,
    E_TASK_GRAPH_INVALID,
    W_PRECEDENCE_ON_SKIPPED_ROW,
)
from ddm_v2.lb_projection.models import ProjectionRow
from ddm_v2.lb_projection.precedence import project_explicit_precedence, project_precedence
from ddm_v2.lb_projection.project import project_rows

pytestmark = pytest.mark.unit

_FX = pathlib.Path(__file__).resolve().parents[2] / "docs" / "lb-integration" / "fixtures"


def _id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _row(n: int, preds: tuple[int, ...] = (), **kw) -> ProjectionRow:
    return ProjectionRow.model_validate({
        "wi_row_id": _id(n), "seq_no": n, "key_parts": "P", "sub_activity": "S", "frequency": 1,
        "simo_group_id": kw.pop("simo", None),
        "cycle": {"seq_kind": "GM", "total_tmu": 22, "narrative_en": f"do {n}"},
        "level": kw.pop("level", {}),
        "lb_tags": kw.pop("lb_tags", {}),
        "precedence_mode": "explicit", "preds": [_id(p) for p in preds],
    })


def _preds(rows, edges, task_id):
    out: dict[int, set[int]] = {}
    for a, b in edges:
        out.setdefault(task_id[b], set()).add(task_id[a])
    return {task_id[r.wi_row_id]: out.get(task_id[r.wi_row_id], set()) for r in rows if r.wi_row_id in task_id}


def test_diamond_and_multi_branch() -> None:
    """多分支、跨列：4 等 2、3；2、3 等 1。"""
    rows = [_row(1), _row(2, (1,)), _row(3, (1,)), _row(4, (2, 3))]
    task_id, edges = project_explicit_precedence(rows)
    assert _preds(rows, edges, task_id) == {1: set(), 2: {1}, 3: {1}, 4: {2, 3}}


def test_kahn_numbering_puts_predecessors_first_even_when_seq_disagrees() -> None:
    """seq_no 小的列可以等 seq_no 大的列：task_id 仍然 前置 < 自己；就緒者以 seq_no 小的優先。"""
    rows = [_row(1, (3,)), _row(2), _row(3)]
    task_id, edges = project_explicit_precedence(rows)
    assert task_id == {_id(2): 1, _id(3): 2, _id(1): 3}
    assert all(task_id[a] < task_id[b] for a, b in edges)


def test_no_transitive_reduction() -> None:
    """使用者拉什麼就是什麼：1→2→3 又拉 1→3，三條線都保留。"""
    rows = [_row(1), _row(2, (1,)), _row(3, (1, 2))]
    _tid, edges = project_explicit_precedence(rows)
    assert sorted(edges) == sorted([(_id(1), _id(2)), (_id(1), _id(3)), (_id(2), _id(3))])


def test_simo_subordinate_is_skipped_and_bridged() -> None:
    """SIMO 從屬列不輸出：它的前置接到它的後繼；不留指向它的線。"""
    rows = [_row(1), _row(2, (1,), simo="SIMO-1"), _row(3, (2,))]
    task_id, edges = project_explicit_precedence(rows)
    assert _id(2) not in task_id
    assert edges == [(_id(1), _id(3))]


def test_simo_self_loop_removed() -> None:
    """從屬列被跨過去後若讓某列等自己，去掉自環。"""
    rows = [_row(1, (2,)), _row(2, (1,), simo="SIMO-1")]
    task_id, edges = project_explicit_precedence(rows)
    assert edges == [] and task_id == {_id(1): 1}


def test_general_gets_no_edges_and_is_bridged() -> None:
    """General 不帶前置、也不當別人的前置；它前後的動作被接起來。"""
    g = {"is_general": True, "general_role": "take_unit"}
    rows = [_row(1), _row(2, (1,), lb_tags=g), _row(3, (2,))]
    task_id, edges = project_explicit_precedence(rows)
    assert edges == [(_id(1), _id(3))]
    assert set(task_id) == {_id(1), _id(2), _id(3)}  # General 仍輸出（無邊）


def test_chain_of_skipped_rows_is_bridged_through() -> None:
    g = {"is_general": True, "general_role": "scanner"}
    rows = [_row(1), _row(2, (1,), lb_tags=g), _row(3, (2,), simo="SIMO-1"), _row(4, (3,))]
    _tid, edges = project_explicit_precedence(rows)
    assert edges == [(_id(1), _id(4))]


def test_unknown_pred_ids_are_ignored() -> None:
    """預覽時列可能已被刪掉：指到不在列集合內的前置略過，不拋例外。"""
    rows = [_row(1, (99,)), _row(2, (1,))]
    _tid, edges = project_explicit_precedence(rows)
    assert edges == [(_id(1), _id(2))]


def test_cycle_reports_task_graph_invalid_instead_of_crashing() -> None:
    """PUT 擋環；若資料裡仍有環，project_rows 回 E_TASK_GRAPH_INVALID（reason=cycle），不 KeyError。"""
    result = project_rows([_row(1, (2,)), _row(2, (1,)), _row(3)])
    assert [e.code for e in result.errors] == [E_TASK_GRAPH_INVALID]
    assert result.errors[0].params["reason"] == "cycle"
    assert result.csv_text == ""


def test_explicit_skips_level_gate() -> None:
    """explicit 模式的 level 欄位被忽略：離散 level、重複 order 這類 level 模式會擋的內容不產生 E 碼。"""
    rows = [_row(1, level={"level": "1/3", "ascription": "main"}), _row(2, (1,), level={"level": "x"})]
    result = project_rows(rows)
    assert result.errors == []
    assert [t.predecessors for t in result.tasks] == [[], [1]]


def test_explicit_group_and_atomic_numbers_come_from_countersignature_and_worker_cub() -> None:
    rows = [
        _row(1, level={"countersignature": "cub3"}, lb_tags={"worker_cub": "wcub2"}),
        _row(2, (1,), level={"countersignature": "cub3"}, lb_tags={"worker_cub": "wcub2"}),
    ]
    result = project_rows(rows)
    assert result.errors == []
    assert [(t.group, t.atomic_group) for t in result.tasks] == [(3, 2), (3, 2)]
    assert result.chains == []


def test_level_mode_unchanged_for_rows_without_mode() -> None:
    """預設 precedence_mode＝level：同一組列走 level 投影（由排推導），preds 不被採用。"""
    base = {"cycle": {"seq_kind": "GM", "total_tmu": 22, "narrative_en": "x"}, "key_parts": "P", "sub_activity": "S"}
    rows = [
        ProjectionRow.model_validate({**base, "wi_row_id": _id(1), "seq_no": 1, "level": {"ascription": "main", "level": "1"}}),
        ProjectionRow.model_validate({**base, "wi_row_id": _id(2), "seq_no": 2, "level": {"ascription": "main", "level": "2"},
                                      "preds": [_id(9)]}),
    ]
    assert project_rows(rows).tasks[1].predecessors == [1]


# ── 等價性：level 投影的邊 = 轉換存下的線 → explicit 匯出逐位元相同 ──

def _to_explicit(rows: list[ProjectionRow]) -> list[ProjectionRow]:
    """與轉換腳本相同的轉法：邊取 level 投影、group（cub）與 atomic（wcub）保留、sub 與排清掉。"""
    _ids, edges = project_precedence(rows)
    preds: dict[str, list[str]] = {}
    for a, b in edges:
        preds.setdefault(b, []).append(a)
    out = []
    for r in rows:
        c = r.model_copy(deep=True)
        cs = (c.level.countersignature or "")
        c.level.countersignature = cs if cs.startswith("cub") else None
        c.level.level = c.level.ascription = c.level.parent_countersignature = None
        c.level.order = c.level.number = c.level.number_count = None
        c.precedence_mode, c.preds = "explicit", sorted(preds.get(c.wi_row_id, []))
        out.append(c)
    return out


def test_golden_equivalence_level_vs_explicit() -> None:
    rows, _meta = load_fixture(_FX / "server_node_worksheet.json")
    expected = (_FX / "server_node_tasks.expected.csv").read_text()
    assert project_rows(rows).csv_text == expected
    explicit = project_rows(_to_explicit(rows))
    assert explicit.errors == []
    assert explicit.csv_text == expected


def test_adapter_carries_mode_and_edges() -> None:
    data = {
        "precedence_mode": "explicit",
        "precedence_edges": [{"wi_row_id": _id(2), "pred_wi_row_id": _id(1)}],
        "rows": [
            {"wi_row_id": _id(1), "seq_no": 1, "cycle": {"seq_kind": "GM", "total_tmu": 1}, "level": {}, "lb_tags": {}},
            {"wi_row_id": _id(2), "seq_no": 2, "cycle": {"seq_kind": "GM", "total_tmu": 1}, "level": {}, "lb_tags": {}},
        ],
    }
    rows = rows_from_worksheet(data)
    assert [r.precedence_mode for r in rows] == ["explicit", "explicit"]
    assert [r.preds for r in rows] == [[], [_id(1)]]
    del data["precedence_mode"]
    assert all(r.precedence_mode == "level" for r in rows_from_worksheet(data))


# ── 審查修正（2026-12-24）：被跨過去的列要警告；explicit 仍擋 atomic 跨 group／General 帶 group；混用模式丟錯 ──

_GENERAL = {"is_general": True, "general_role": "take_unit"}


def _w(result, code=W_PRECEDENCE_ON_SKIPPED_ROW):
    return [w for w in result.warnings if w.code == code]


def test_warns_when_simo_subordinate_has_incoming_line() -> None:
    result = project_rows([_row(1), _row(2, (1,), simo="SIMO-1"), _row(3)])
    [w] = _w(result)
    assert (w.wi_row_id, w.params) == (_id(2), {"wi_row_id": _id(2), "reason": "simo"})


def test_warns_when_simo_subordinate_has_outgoing_line_only() -> None:
    result = project_rows([_row(1, simo="SIMO-1"), _row(2, (1,))])
    [w] = _w(result)
    assert (w.wi_row_id, w.params["reason"]) == (_id(1), "simo")


def test_warns_for_general_with_incoming_or_outgoing_line() -> None:
    incoming = project_rows([_row(1), _row(2, (1,), lb_tags=_GENERAL)])
    outgoing = project_rows([_row(1, lb_tags=_GENERAL), _row(2, (1,))])
    for r, who in ((incoming, 2), (outgoing, 1)):
        [w] = _w(r)
        assert (w.wi_row_id, w.params["reason"]) == (_id(who), "general")


def test_no_warning_when_skipped_row_has_no_lines() -> None:
    """成對對照：同樣是 SIMO 從屬列／General，沒有任何線就不警告。"""
    result = project_rows([_row(1), _row(2), _row(3, simo="SIMO-1"), _row(4, lb_tags=_GENERAL)])
    assert _w(result) == []


def test_no_warning_for_normal_rows_with_lines() -> None:
    assert _w(project_rows([_row(1), _row(2, (1,))])) == []


def test_level_mode_never_warns_about_skipped_rows() -> None:
    base = {"cycle": {"seq_kind": "GM", "total_tmu": 22, "narrative_en": "x"}, "key_parts": "P", "sub_activity": "S"}
    rows = [
        ProjectionRow.model_validate({**base, "wi_row_id": _id(1), "seq_no": 1, "level": {"ascription": "main", "level": "1"}}),
        ProjectionRow.model_validate({**base, "wi_row_id": _id(2), "seq_no": 2, "simo_group_id": "SIMO-1",
                                      "level": {"ascription": "main", "level": "1"}, "preds": [_id(1)]}),
    ]
    assert _w(project_rows(rows)) == []


def test_explicit_atomic_across_groups_is_blocked() -> None:
    """wcub 的成員在兩個 cub：PUT 擋得到的資料之外（直接改庫），匯出前檢查仍擋。"""
    rows = [
        _row(1, level={"countersignature": "cub1"}, lb_tags={"worker_cub": "wcub1"}),
        _row(2, (1,), level={"countersignature": "cub2"}, lb_tags={"worker_cub": "wcub1"}),
    ]
    result = project_rows(rows)
    assert E_ATOMIC_CROSS_GROUP in [e.code for e in result.errors]
    assert result.csv_text == ""


def test_explicit_atomic_within_one_group_is_not_blocked() -> None:
    rows = [
        _row(1, level={"countersignature": "cub1"}, lb_tags={"worker_cub": "wcub1"}),
        _row(2, (1,), level={"countersignature": "cub1"}, lb_tags={"worker_cub": "wcub1"}),
    ]
    result = project_rows(rows)
    assert E_ATOMIC_CROSS_GROUP not in [e.code for e in result.errors]
    assert result.errors == []


def test_explicit_general_in_group_is_blocked_and_free_general_is_not() -> None:
    blocked = project_rows([_row(1), _row(2, (1,), level={"countersignature": "cub1"}, lb_tags=_GENERAL)])
    assert [(e.code, e.wi_row_id) for e in blocked.errors if e.code == E_GENERAL_IN_GROUP] == [(E_GENERAL_IN_GROUP, _id(2))]
    blocked_wc = project_rows([_row(1), _row(2, (1,), lb_tags={**_GENERAL, "worker_cub": "wcub1"})])
    assert E_GENERAL_IN_GROUP in [e.code for e in blocked_wc.errors]
    free = project_rows([_row(1), _row(2, (1,), lb_tags=_GENERAL)])
    assert E_GENERAL_IN_GROUP not in [e.code for e in free.errors]


def test_mixed_precedence_modes_raise() -> None:
    mixed = [_row(1), _row(2).model_copy(update={"precedence_mode": "level"})]
    with pytest.raises(ValueError, match="precedence_mode"):
        project_rows(mixed)
