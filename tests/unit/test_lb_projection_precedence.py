"""WP5 關卡：PrecedenceProjector（Spec §5）對照 golden。

驗證：general A 拿 task_id 1（提醒#1）；L1 兩根 B/C 無 pred；L2 六入口 source pred={B,C}（提醒#2）；
巢狀 cub30⊂sub2 → 鏈 E→F→G→H（提醒#3）；O pred=六鏈 sink（提醒#4）；P1 pred={O}；a/b 拒收。
"""
from __future__ import annotations

import pathlib

import pytest

from ddm_v2.lb_projection.adapter import load_fixture
from ddm_v2.lb_projection.errors import E_LEVEL_DISCRETE_UNSUPPORTED
from ddm_v2.lb_projection.precedence import PrecedenceError, build_chains, project_precedence

pytestmark = pytest.mark.unit

_REPO = pathlib.Path(__file__).resolve().parents[2]
_GOLDEN_JSON = _REPO / "docs" / "lb-integration" / "fixtures" / "server_node_worksheet.json"


def _project():
    rows, _ = load_fixture(_GOLDEN_JSON)
    task_id, edges = project_precedence(rows)
    return rows, task_id, edges


def test_general_a_gets_task_id_1() -> None:
    """general A（seq1）無邊但參與 Kahn，tie-break seq_no=1 → task_id 1（提醒#1）。"""
    _rows, task_id, _edges = _project()
    assert task_id["00000000-0000-4000-8000-000000000001"] == 1


def test_chains_and_layers() -> None:
    """chain 構建：sub2 展開 E→F→G→H（巢狀 cub30 以 min seq_no=7 排 F 後，提醒#3）。"""
    rows, _task_id, _edges = _project()
    chains = build_chains(rows)
    sub2 = next(c for c in chains if c.key == "sub2")
    # E(seq5) F(seq6) G(seq7) H(seq8) 依序
    seqs = [int(rid[-12:]) for rid in sub2.ordered_row_ids]
    assert seqs == [5, 6, 7, 8]
    assert (sub2.lo, sub2.hi) == (2, 2)


def test_ab_discrete_level_rejected() -> None:
    """level 含 '/' → E_LEVEL_DISCRETE_UNSUPPORTED。"""
    rows, _t, _e = _project()
    rows2 = [r.model_copy(deep=True) for r in rows]
    standalone = next(r for r in rows2 if not r.level.countersignature and not r.lb_tags.is_general)
    standalone.level.level = "1/3"
    with pytest.raises(PrecedenceError) as ei:
        project_precedence(rows2)
    assert ei.value.err.code == E_LEVEL_DISCRETE_UNSUPPORTED


def test_golden_predecessors_match() -> None:
    """完整投影後 24/24 task 的 predecessors 與 task_id 逐一等於 golden；總邊數 28（拿掉工具內部鏈 14 條後）。

    task 21 = {4,8,9,13,17,20}（sub2 單一 chain E→F→G→H，sink=8；傳遞冗餘邊已由 §5.5 縮減）。
    """
    import csv
    from collections import defaultdict

    _rows, task_id, edges = _project()
    preds: dict = defaultdict(set)
    for a, b in edges:
        preds[task_id[b]].add(task_id[a])

    golden = {
        int(r["task_id"]): (set(map(int, r["predecessors"].split(","))) if r["predecessors"] else set())
        for r in csv.DictReader(open(_GOLDEN_JSON.parent / "server_node_tasks.expected.csv"))
    }
    assert len({(a, b) for a, b in edges}) == sum(len(v) for v in golden.values())
    for t in range(1, 25):
        assert preds.get(t, set()) == golden[t], f"task {t}: mine={sorted(preds.get(t, set()))} golden={sorted(golden[t])}"
    assert preds.keys() <= golden.keys()
