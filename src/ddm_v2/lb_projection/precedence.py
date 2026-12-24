"""PrecedenceProjector：分層 DAG 投影（Spec §5）。

不得沿用 level.build_output().precedence_edges（實作書 §6#4）。層間邊＝ hi_Y < lo_X 偏序的傳遞縮減，
由 Y 的最後一個 motion 連 X 的第一個 motion；chain 內相鄰項連邊。ADR-044 起一個 motion 一列，
沒有拆列的內部鏈。巢狀 cub 區塊插入位置＝成員最小 seq_no（Spec §5.3）。`a/b` → E_LEVEL_DISCRETE_UNSUPPORTED。
編號：Kahn，就緒集合以 seq_no 最小優先（Spec §5.9）。
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass

from ddm_v2.lb_projection.errors import (
    E_LEVEL_DISCRETE_UNSUPPORTED,
    E_LEVEL_INVALID,
    ProjectionError,
)
from ddm_v2.lb_projection.models import ProjectionRow


class PrecedenceError(Exception):
    def __init__(self, err: ProjectionError) -> None:
        super().__init__(err.message)
        self.err = err


def _parse_level_set(level: str, wi_row_id: str | None) -> set[int]:
    """'k'→{k}；'a~b'→{a..b}；'a/b'（離散）→ E_LEVEL_DISCRETE_UNSUPPORTED（Spec §5.4）。"""
    s = str(level).strip()
    if "/" in s:
        raise PrecedenceError(ProjectionError(E_LEVEL_DISCRETE_UNSUPPORTED, wi_row_id, f"level 離散跳號不支援：{s}"))
    if "~" in s:
        a, b = s.split("~", 1)
        return set(range(int(a), int(b) + 1))
    return {int(s)}


@dataclass
class Chain:
    """一個執行序列：standalone motion 自成一 chain，或群組（含巢狀區塊）依 order 展開。"""

    key: str  # countersignature 或 wi_row_id（standalone）
    ordered_row_ids: list[str]  # 依執行序（含巢狀展開）
    lo: int
    hi: int

    @property
    def source(self) -> str:
        return self.ordered_row_ids[0]

    @property
    def sink(self) -> str:
        return self.ordered_row_ids[-1]


def build_chains(rows: list[ProjectionRow]) -> list[Chain]:
    """把非 general／非 SIMO-從屬 的 motion 組成頂層 chain（Spec §5.3/§5.4）。"""
    active = [r for r in rows if not r.lb_tags.is_general and not r.simo_group_id]

    # 依 countersignature 分組
    groups: dict[str, list[ProjectionRow]] = {}
    standalones: list[ProjectionRow] = []
    for r in active:
        cs = (r.level.countersignature or "").strip()
        if cs:
            groups.setdefault(cs, []).append(r)
        else:
            standalones.append(r)

    # 頂層項 = standalone main + 無 parent 的群組（巢狀 cub 併入其 parent sub）
    chains: list[Chain] = []

    # standalone：每個自成 chain，層範圍由自身 level
    for r in standalones:
        s = _parse_level_set(r.level.level or "1", r.wi_row_id)
        chains.append(Chain(key=r.wi_row_id, ordered_row_ids=[r.wi_row_id], lo=min(s), hi=max(s)))

    # 群組：只處理無 parent 的（頂層）；巢狀 cub 由其 parent 展開時併入
    top_groups = {cs: mem for cs, mem in groups.items() if not any((m.level.parent_countersignature or "").strip() for m in mem)}
    for cs, members in top_groups.items():
        ordered = _expand_group(cs, members, groups)
        head = next((m for m in members if (m.level.order or 0) == 1), members[0])
        s = _parse_level_set(head.level.level or "1", head.wi_row_id)
        chains.append(Chain(key=cs, ordered_row_ids=ordered, lo=min(s), hi=max(s)))

    return chains


def _expand_group(cs: str, members: list[ProjectionRow], all_groups: dict[str, list[ProjectionRow]]) -> list[str]:
    """群組直接成員依 order 排序；巢狀 cub 區塊以成員最小 seq_no 插入（Spec §5.3）。"""
    direct = sorted(members, key=lambda m: m.level.order or 0)
    # 找巢狀在本 cs 底下的 cub 群組
    nested = {c: mem for c, mem in all_groups.items() if any((m.level.parent_countersignature or "").strip() == cs for m in mem)}
    # 以 (排序鍵 seq_no) 交錯：直接成員用自身 seq_no；巢狀區塊用其成員最小 seq_no
    items: list[tuple[int, list[str]]] = []
    for m in direct:
        items.append((m.seq_no, [m.wi_row_id]))
    for c, mem in nested.items():
        block_ids = [x.wi_row_id for x in sorted(mem, key=lambda z: z.level.order or 0)]
        items.append((min(x.seq_no for x in mem), block_ids))
    items.sort(key=lambda t: t[0])
    out: list[str] = []
    for _seq, ids in items:
        out.extend(ids)
    return out


def _transitive_reduction(chains: list[Chain]) -> list[tuple[int, int]]:
    """頂層項偏序 Y≺X ⟺ hi_Y < lo_X 的傳遞縮減（Spec §5.5），回 (Y_idx, X_idx) list。"""
    n = len(chains)
    rel = [[False] * n for _ in range(n)]
    for y in range(n):
        for x in range(n):
            if y != x and chains[y].hi < chains[x].lo:
                rel[y][x] = True
    # 傳遞縮減：移除可由中間點推得的邊
    red = [[rel[y][x] for x in range(n)] for y in range(n)]
    for y in range(n):
        for k in range(n):
            if rel[y][k]:
                for x in range(n):
                    if rel[k][x]:
                        red[y][x] = False
    return [(y, x) for y in range(n) for x in range(n) if red[y][x]]


def project_precedence(rows: list[ProjectionRow]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    """回 ({wi_row_id: task_id}, edges)。edges＝(前置 wi_row_id, 後繼 wi_row_id)，已含 chain 內與層間邊。

    先跑 level.validate gate；再構 chains、層邊、chain 內邊，Kahn 編號。SIMO 從屬列不輸出（Spec §2）。
    """
    _level_gate(rows)

    chains = build_chains(rows)
    edges: list[tuple[str, str]] = []
    # chain 內相鄰項連邊
    for ch in chains:
        edges.extend(zip(ch.ordered_row_ids, ch.ordered_row_ids[1:]))
    # 層間邊：Y.sink → X.source（傳遞縮減）
    for y, x in _transitive_reduction(chains):
        edges.append((chains[y].sink, chains[x].source))

    # 節點＝所有輸出的 motion（含 general：無邊，Spec §5.7；SIMO 從屬列除外）
    nodes = [r for r in rows if not r.simo_group_id]
    return _kahn_number(nodes, edges), edges


def project_explicit_precedence(rows: list[ProjectionRow]) -> tuple[dict[str, int], list[tuple[str, str]]]:
    """明確前置圖（ADR-046）：直接用每列的 `preds`，不跑 level gate、不建 chain、不做傳遞縮減。

    輸出節點＝非 SIMO 從屬列（General 也輸出，但不帶前置、也不當別人的前置，同 level 模式 Spec §5.7）。
    不輸出的節點（SIMO 從屬列、General）被「跨過去」：把它的前置接到它的後繼，線不會因此斷掉。
    被跨過的 SIMO 從屬列：資料裡沒存它配的主列（`simo_with_row_id` 不落盤），無法把線重導到主列，所以改用跨過。
    回 ({wi_row_id: task_id}, edges)；Kahn 編號保證 前置 < 自己。有環時 task_id 缺節點，由 project_rows 報 E_TASK_GRAPH_INVALID。
    """
    row_ids = {r.wi_row_id for r in rows}
    direct = {r.wi_row_id: [p for p in r.preds if p in row_ids] for r in rows}
    skipped = {r.wi_row_id for r in rows if r.simo_group_id or r.lb_tags.is_general}
    edges: list[tuple[str, str]] = []
    for r in rows:
        if r.wi_row_id in skipped:
            continue
        seen: set[str] = set()
        stack = list(direct[r.wi_row_id])
        while stack:
            p = stack.pop()
            if p in seen:
                continue
            seen.add(p)
            if p in skipped:
                stack.extend(direct[p])
        edges.extend((p, r.wi_row_id) for p in sorted(seen - skipped - {r.wi_row_id}))
    nodes = [r for r in rows if not r.simo_group_id]
    return _kahn_number(nodes, edges), edges


def _level_gate(rows: list[ProjectionRow]) -> None:
    """跑 most_engine.level.validate；任何 issue → E_LEVEL_INVALID（Spec §5.1）。"""
    from ddm_v2.most_engine import level as level_engine

    lrows = [
        level_engine.LevelRow(
            content=r.cycle.narrative_en or r.sub_activity or f"row{r.seq_no}",
            raw_seconds=1.0,
            coefficient=1.0,
            number=r.level.number,
            number_count=r.level.number_count,
            ascription=r.level.ascription,
            level=r.level.level,
            countersignature=r.level.countersignature,
            parent_countersignature=r.level.parent_countersignature,
            order=r.level.order,
        )
        for r in rows
        if not r.lb_tags.is_general and not r.simo_group_id
    ]
    issues = level_engine.validate(lrows)
    if issues:
        codes = ", ".join(f"{i.code}@row{i.row_index}" for i in issues)
        raise PrecedenceError(ProjectionError(E_LEVEL_INVALID, None, f"Level 驗證未過：{codes}"))


def _kahn_number(nodes: list[ProjectionRow], edges: list[tuple[str, str]]) -> dict[str, int]:
    """Kahn 拓撲排序，就緒集合以 (seq_no, wi_row_id) 最小優先（Spec §5.9）。回 {wi_row_id → task_id}。"""
    seq_by_id = {r.wi_row_id: r.seq_no for r in nodes}
    succ: dict[str, list[str]] = {}
    indeg: dict[str, int] = {rid: 0 for rid in seq_by_id}
    for a, b in edges:
        succ.setdefault(a, []).append(b)
        indeg[b] += 1

    heap: list[tuple[int, str]] = [(seq, rid) for rid, seq in seq_by_id.items() if indeg[rid] == 0]
    heapq.heapify(heap)

    order: dict[str, int] = {}
    tid = 1
    while heap:
        _seq, rid = heapq.heappop(heap)
        order[rid] = tid
        tid += 1
        for nb in succ.get(rid, []):
            indeg[nb] -= 1
            if indeg[nb] == 0:
                heapq.heappush(heap, (seq_by_id[nb], nb))
    return order


__all__ = ["project_precedence", "project_explicit_precedence", "build_chains", "Chain", "PrecedenceError"]
