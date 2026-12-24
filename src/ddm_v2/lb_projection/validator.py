"""CsvContractValidator：Spec §7 跨列不變量 ＋ 匯出前檢查（單一權威）。

擁有範圍：
- §7.1 TMU 守恆（ms 域，用實際輸出的 tasks）→ E_TMU_CONSERVATION
- §7.2 前置圖與數值：task_id 唯一、前置在本檔、前置 id < 自己、無環、duration ≥ 0、quantity ≥ 1 → E_TASK_GRAPH_INVALID
- §7.4/§7.5 組內傳染與互斥：E_SEGMENT_CROSS_GROUP、E_ATOMIC_*、E_OFFLINE_INCONSISTENT、E_OFFLINE_PINNED、
  E_MACHINE_QUANTITY、E_MACHINE_IN_ATOMIC、E_GROUP_ID_RESERVED、E_GROUP_PINNED_CONFLICT
- fixed_station：W_FIXED_STATION_NEEDS_FIXED_COUNT（只在 LB 求解時每線站數定死才生效，提醒、不擋）
- general：E_GENERAL_IN_GROUP、E_GENERAL_ROLE_MISSING、E_GENERAL_ROLE_ACTION_MISMATCH（模擬 LB 字典）
- E_NARRATIVE_EN_MISSING、W_FLOATING_TASK、W_NB_UNSUPPORTED、W_SIMO_COLLAPSED
- explicit 模式：W_PRECEDENCE_ON_SKIPPED_ROW（SIMO 從屬列／General 列帶線，匯出時被跨過去）

收齊再擋：一次回傳全部 E 與 W（不拋第一個就停）；每筆帶 wi_row_id 或 params 內的 id（Spec §8）。
"""
from __future__ import annotations

from collections import defaultdict

from ddm_v2.lb_projection.emit import LbTask
from ddm_v2.lb_projection.errors import (
    E_ATOMIC_CROSS_GROUP,
    E_ATOMIC_QUANTITY,
    E_GENERAL_IN_GROUP,
    E_GENERAL_MACHINE,
    E_GENERAL_QUANTITY,
    E_GENERAL_ROLE_ACTION_MISMATCH,
    E_GENERAL_ROLE_MISSING,
    E_GROUP_ID_RESERVED,
    E_GROUP_PINNED_CONFLICT,
    E_MACHINE_IN_ATOMIC,
    E_MACHINE_QUANTITY,
    E_NARRATIVE_EN_MISSING,
    E_OFFLINE_INCONSISTENT,
    E_OFFLINE_PINNED,
    E_SEGMENT_CROSS_GROUP,
    E_TASK_GRAPH_INVALID,
    E_TMU_CONSERVATION,
    W_FIXED_STATION_NEEDS_FIXED_COUNT,
    W_FLOATING_TASK,
    W_NB_UNSUPPORTED,
    W_PRECEDENCE_ON_SKIPPED_ROW,
    W_SIMO_COLLAPSED,
    ProjectionError,
)
from ddm_v2.lb_projection.general_dictionary import ROLE_CATEGORY, general_action_text, match_general_action
from ddm_v2.lb_projection.mappers import SYNTHETIC_GROUP_BASE, cub_number
from ddm_v2.lb_projection.models import ProjectionRow


def validate(
    tasks: list[LbTask],
    rows: list[ProjectionRow],
) -> tuple[list[ProjectionError], list[ProjectionError]]:
    """回 (errors, warnings)。收齊全部，不早停。"""
    errors: list[ProjectionError] = []
    warnings: list[ProjectionError] = []
    row_by_id = {r.wi_row_id: r for r in rows}

    _check_tmu_conservation(rows, tasks, errors)
    _check_task_graph(tasks, errors)
    _check_group_id_reserved(rows, errors)
    _check_segment_atomic_offline(tasks, row_by_id, errors)
    _check_machine_and_pin(tasks, errors)
    _check_fixed_station(tasks, errors, warnings)
    _check_group_output_consistency(tasks, errors)
    _check_general(rows, tasks, errors)
    _check_narrative(rows, errors)
    _check_floating(tasks, row_by_id, warnings)
    _check_nb_simo(rows, warnings)
    _check_precedence_on_skipped(rows, warnings)

    return errors, warnings


def _check_tmu_conservation(rows, tasks, errors) -> None:
    """§7.1（ms 域）：Σ_motions(total_tmu×freq×36) ≈ Σ_tasks(duration × (quantity if cyclic else 1))。

    LHS 用 motion 的 `total_tmu × frequency`，RHS 用實際輸出的 task；SIMO 從屬列不輸出，兩邊都不算。
    每列 `duration` 捨入 ≤0.5 ms，cyclic 列再乘 quantity，所以容許誤差＝Σ 0.5×乘數。
    """
    lhs = sum(r.cycle.total_tmu * (r.frequency or 1.0) * 36 for r in rows if not r.simo_group_id)
    rhs = 0.0
    tol = 1e-6
    for t in tasks:
        mult = t.quantity if t.qty_scope == "cyclic" else 1
        rhs += t.duration * mult
        tol += 0.5 * mult
    if abs(lhs - rhs) > tol:
        errors.append(ProjectionError(
            E_TMU_CONSERVATION, None, f"TMU 守恆失敗（ms 域）：motions {lhs:.1f} != tasks {rhs:.1f}",
            params={"motions_ms": round(lhs, 3), "tasks_ms": rhs},
        ))


def _graph_error(task: LbTask, reason: str, detail: str, **extra) -> ProjectionError:
    return ProjectionError(
        E_TASK_GRAPH_INVALID, task.source_wi_row_id,
        f"task {task.task_id} 不合格（{reason}）：{detail}",
        params={"task_id": task.task_id, "reason": reason, **extra},
    )


def _check_task_graph(tasks: list[LbTask], errors) -> None:
    """task_id 唯一、前置在本檔且 id 小於自己、無環、duration ≥ 0、quantity ≥ 1（ADR-044 決策 4）。"""
    ids: dict[int, int] = defaultdict(int)
    for t in tasks:
        ids[t.task_id] += 1
    for tid, n in sorted(ids.items()):
        if n > 1:
            task = next(t for t in tasks if t.task_id == tid)
            errors.append(_graph_error(task, "duplicate_id", f"task_id {tid} 出現 {n} 次", count=n))

    for t in tasks:
        for p in t.predecessors:
            if p not in ids:
                errors.append(_graph_error(t, "missing_predecessor", f"前置 {p} 不在本檔", predecessor=p))
            elif p >= t.task_id:
                errors.append(_graph_error(t, "predecessor_not_smaller", f"前置 {p} 不小於自己", predecessor=p))
        if t.duration < 0:
            errors.append(_graph_error(t, "negative_duration", f"duration {t.duration} 小於 0"))
        if t.quantity < 1:
            errors.append(_graph_error(t, "quantity_below_one", f"quantity {t.quantity} 小於 1"))

    # 有環：Kahn 剝不完。前置 id 小於自己已擋掉絕大多數環，這裡抓漏網（例如重複 id）。
    succ: dict[int, list[int]] = defaultdict(list)
    indeg: dict[int, int] = {tid: 0 for tid in ids}
    for t in tasks:
        for p in set(t.predecessors):
            if p in ids:
                succ[p].append(t.task_id)
                indeg[t.task_id] += 1
    ready = [tid for tid, d in indeg.items() if d == 0]
    seen = 0
    while ready:
        cur = ready.pop()
        seen += 1
        for nb in succ[cur]:
            indeg[nb] -= 1
            if indeg[nb] == 0:
                ready.append(nb)
    if seen < len(ids):
        stuck = sorted(tid for tid, d in indeg.items() if d > 0)
        task = next(t for t in tasks if t.task_id == stuck[0])
        errors.append(_graph_error(task, "cycle", f"前置關係有環，涉及 task {stuck}", task_ids=stuck))


def _check_group_id_reserved(rows, errors) -> None:
    """cub 編號 ≥ 9000 會和合成 group（9000+seq_no）撞號（LB 回覆 §8 第 6 點）。"""
    for r in rows:
        if r.simo_group_id:
            continue
        n = cub_number(r)
        if n is not None and n >= SYNTHETIC_GROUP_BASE:
            errors.append(ProjectionError(
                E_GROUP_ID_RESERVED, r.wi_row_id,
                f"cub 編號 {n} ≥ {SYNTHETIC_GROUP_BASE}，與系統合成的 group 編號重疊",
                params={"group": n, "limit": SYNTHETIC_GROUP_BASE},
            ))


def _check_segment_atomic_offline(tasks, row_by_id, errors) -> None:
    """§7.4/§7.5：segment 依附 cub、wcub 互斥、offline 組內一致。"""
    # segment 跨 cub：同一個 IE 標的 segment 必同 group。看 IE 原標（lb_tags.segment），
    # 不看輸出值——輸出的 `q{Q}` 是 MOST 依 group 內數量合成的，各 group 自成一組。
    seg_groups: dict[str, set] = defaultdict(set)
    cub_offline: dict[int, set[int]] = defaultdict(set)
    wcub_members: dict[int, list[LbTask]] = defaultdict(list)
    wcub_groups: dict[int, set] = defaultdict(set)
    wcub_offline: dict[int, set[int]] = defaultdict(set)

    for t in tasks:
        row = row_by_id.get(t.source_wi_row_id)
        ie_segment = row.lb_tags.segment if row else None
        if ie_segment:
            seg_groups[ie_segment].add(t.group)
        if t.group is not None:
            cub_offline[t.group].add(t.offline_flag)
        if t.atomic_group is not None:
            wcub_members[t.atomic_group].append(t)
            wcub_groups[t.atomic_group].add(t.group)
            wcub_offline[t.atomic_group].add(t.offline_flag)

    for seg, groups in seg_groups.items():
        if len(groups) > 1:
            errors.append(ProjectionError(
                E_SEGMENT_CROSS_GROUP, None, f"segment {seg} 跨 cub：{sorted(g for g in groups if g is not None)}",
                params={"segment": seg},
            ))
    for g, offs in cub_offline.items():
        if len(offs) > 1:
            errors.append(ProjectionError(E_OFFLINE_INCONSISTENT, None, f"cub {g} 內 offline 不一致", params={"group": g}))
    for wc, members in wcub_members.items():
        for t in members:
            if t.quantity > 1:
                errors.append(ProjectionError(
                    E_ATOMIC_QUANTITY, t.source_wi_row_id, f"wcub {wc} 成員數量 {t.quantity} > 1",
                    params={"task_id": t.task_id, "atomic_group": wc, "quantity": t.quantity},
                ))
            if t.role_type == "machine":
                errors.append(ProjectionError(
                    E_MACHINE_IN_ATOMIC, t.source_wi_row_id, f"機台動作（task {t.task_id}）不能放進 wcub {wc}",
                    params={"task_id": t.task_id, "atomic_group": wc},
                ))
        if len(wcub_groups[wc]) > 1:
            errors.append(ProjectionError(
                E_ATOMIC_CROSS_GROUP, None, f"wcub {wc} 跨多個 cub：{sorted(x for x in wcub_groups[wc] if x is not None)}",
                params={"atomic_group": wc},
            ))
        if len(wcub_offline[wc]) > 1:
            errors.append(ProjectionError(E_OFFLINE_INCONSISTENT, None, f"wcub {wc} 內 offline 不一致", params={"atomic_group": wc}))


def _check_machine_and_pin(tasks, errors) -> None:
    """LB 回覆 §8：machine 不得 quantity>1；offline 列不得填 fixed_station（LB 上傳只警告、求解才拒）。"""
    for t in tasks:
        if t.role_type == "machine" and t.quantity > 1:
            errors.append(ProjectionError(
                E_MACHINE_QUANTITY, t.source_wi_row_id, f"機台動作（task {t.task_id}）數量 {t.quantity} > 1",
                params={"task_id": t.task_id, "quantity": t.quantity},
            ))
        if t.offline_flag == 1 and t.fixed_station is not None:
            errors.append(ProjectionError(
                E_OFFLINE_PINNED, t.source_wi_row_id, f"線外作業（task {t.task_id}）又指定了站號 {t.fixed_station}",
                params={"task_id": t.task_id, "fixed_station": t.fixed_station},
            ))


def _check_fixed_station(tasks, errors, warnings) -> None:
    """LB 回覆 §7 第 5 點。

    - 同一個 group（cub）的成員釘在不同 fixed_station → E_GROUP_PINNED_CONFLICT（同組必同站，無解）。
    - 有任一列 fixed_station → W_FIXED_STATION_NEEDS_FIXED_COUNT：LB 只在求解請求把每條線的站數定死
      （最少＝最多）時才照辦，站數是範圍就忽略，站號超過站數則求解失敗。報告提醒、不擋。
    - offline＋fixed_station 由 _check_machine_and_pin 報 E_OFFLINE_PINNED。
    """
    pinned = [t for t in tasks if t.fixed_station is not None]
    by_group: dict[int, list[LbTask]] = defaultdict(list)
    for t in pinned:
        if t.group is not None:
            by_group[t.group].append(t)
    for g, ts in sorted(by_group.items()):
        stations = sorted({t.fixed_station for t in ts})
        if len(stations) > 1:
            errors.append(ProjectionError(
                E_GROUP_PINNED_CONFLICT, ts[0].source_wi_row_id,
                f"cub {g} 的成員被釘在不同站號 {stations}，同一個 cub 必須在同一站",
                params={"group": g, "stations": stations, "task_ids": [t.task_id for t in ts]},
            ))
    if pinned:
        warnings.append(ProjectionError(
            W_FIXED_STATION_NEEDS_FIXED_COUNT, None,
            "有步驟指定了站號：LB 只在求解時每條線的站數固定（最少＝最多）才照辦，站號超過站數會求解失敗",
            params={
                "stations": sorted({t.fixed_station for t in pinned}),
                "task_ids": [t.task_id for t in pinned],
                "wi_row_ids": [t.source_wi_row_id for t in pinned],
            },
        ))


def _check_group_output_consistency(tasks: list[LbTask], errors) -> None:
    """輸出面重驗（LB 的組內約束）：同 (group, segment) 只能一種 quantity；同 group 的 duration_basis 只能一種（空值算一種）。

    normalize_group_quantities 正常會把混 Q 分開；若合成 segment（`q{Q}`）與 IE 既有 segment 同名，仍會混 Q，由這裡擋下。
    """
    by_gs: dict[tuple[int, str], list[LbTask]] = defaultdict(list)
    by_g: dict[int, list[LbTask]] = defaultdict(list)
    for t in tasks:
        if t.group is None:
            continue
        by_gs[(t.group, t.segment or "")].append(t)
        by_g[t.group].append(t)
    for (g, seg), ts in sorted(by_gs.items()):
        qs = sorted({t.quantity for t in ts})
        if len(qs) > 1:
            errors.append(ProjectionError(
                E_TASK_GRAPH_INVALID, ts[0].source_wi_row_id,
                f"cub {g} 的 segment「{seg}」內數量不一致：{qs}",
                params={"reason": "group_mixed_quantity", "group": g, "segment": seg, "quantities": qs,
                        "task_id": ts[0].task_id},
            ))
    for g, ts in sorted(by_g.items()):
        bases = sorted({t.duration_basis or "" for t in ts})
        if len(bases) > 1:
            errors.append(ProjectionError(
                E_TASK_GRAPH_INVALID, ts[0].source_wi_row_id,
                f"cub {g} 內 duration_basis 不一致：{bases}",
                params={"reason": "group_mixed_duration_basis", "group": g, "duration_bases": bases,
                        "task_id": ts[0].task_id},
            ))


def _check_general(rows, tasks, errors) -> None:
    """general：不帶 cub/wcub、必有 general_role、LB 字典分類結果等於 general_role（§5.7）。"""
    task_by_row = {t.source_wi_row_id: t for t in tasks}
    for r in rows:
        if not r.lb_tags.is_general or r.simo_group_id:
            continue
        if (r.level.countersignature or "").strip() or (r.lb_tags.worker_cub or "").strip():
            errors.append(ProjectionError(E_GENERAL_IN_GROUP, r.wi_row_id, "general motion 帶 cub／wcub"))
        t = task_by_row.get(r.wi_row_id)
        # LB 回覆 §7 第 8 點：General 列 quantity>1 或 role_type=machine，LB 上傳 400
        if t is not None and t.quantity > 1:
            errors.append(ProjectionError(
                E_GENERAL_QUANTITY, r.wi_row_id, f"通用動作（task {t.task_id}）數量 {t.quantity} > 1",
                params={"task_id": t.task_id, "quantity": t.quantity},
            ))
        if t is not None and t.role_type == "machine":
            errors.append(ProjectionError(
                E_GENERAL_MACHINE, r.wi_row_id, f"通用動作（task {t.task_id}）不能是機台動作",
                params={"task_id": t.task_id},
            ))
        role = r.lb_tags.general_role
        if not role:
            errors.append(ProjectionError(E_GENERAL_ROLE_MISSING, r.wi_row_id, "is_general 但無 general_role"))
            continue
        text = general_action_text(t.action if t else "", t.action_type if t else "")
        expected = ROLE_CATEGORY[role]
        hit = match_general_action(text)
        got = hit[0] if hit else None
        if got != expected:
            errors.append(ProjectionError(
                E_GENERAL_ROLE_ACTION_MISMATCH, r.wi_row_id,
                f"LB 會把這句通用動作「{text}」分到 {got or '（比不到任何字典詞）'}，但角色 {role} 要的是 {expected}",
                params={
                    "general_role": role, "expected": expected, "got": got, "action": text,
                    # 命中的字典片語與 LB 會歸入的類別（比不到時皆為 None），前端據此告訴使用者改哪裡
                    "matched_phrase": hit[1] if hit else None, "classified_as": got,
                },
            ))


def _check_narrative(rows, errors) -> None:
    """§6：要匯出的（非 general、非 SIMO 從屬）motion 缺 narrative_en → E_NARRATIVE_EN_MISSING。"""
    for r in rows:
        if r.lb_tags.is_general or r.simo_group_id:
            continue
        if not r.cycle.narrative_en:
            errors.append(ProjectionError(E_NARRATIVE_EN_MISSING, r.wi_row_id, "要匯出的 motion 無英文敘事"))


def _check_floating(tasks, row_by_id, warnings) -> None:
    """§5.10：非 general、無前置且無後繼 → W_FLOATING_TASK。"""
    has_succ: set[int] = set()
    for t in tasks:
        for p in t.predecessors:
            has_succ.add(p)
    for t in tasks:
        r = row_by_id.get(t.source_wi_row_id)
        if r and r.lb_tags.is_general:
            continue
        if not t.predecessors and t.task_id not in has_succ:
            warnings.append(ProjectionError(W_FLOATING_TASK, t.source_wi_row_id, f"task {t.task_id} 無前後約束"))


def _check_nb_simo(rows, warnings) -> None:
    """nb 標記丟棄 → W_NB_UNSUPPORTED；SIMO 從屬列略過 → W_SIMO_COLLAPSED。"""
    for r in rows:
        if (r.level.ascription or "") == "nb":
            warnings.append(ProjectionError(W_NB_UNSUPPORTED, r.wi_row_id, "nb 標記被丟棄"))
        if r.simo_group_id:
            warnings.append(ProjectionError(W_SIMO_COLLAPSED, r.wi_row_id, "SIMO 從屬列被略過"))


def _check_precedence_on_skipped(rows, warnings) -> None:
    """ADR-046：explicit 模式下，SIMO 從屬列與 General 列不單獨輸出，帶在它們身上的線（進線或出線）會被改接到前後動作。

    這是使用者在圖上明確拉的線被改寫，必須讓他知道（警告、不擋）。level 模式沒有「使用者拉的線」，不適用。
    """
    if not any(r.precedence_mode == "explicit" for r in rows):
        return
    has_out = {p for r in rows for p in r.preds}
    for r in rows:
        reason = "simo" if r.simo_group_id else "general" if r.lb_tags.is_general else None
        if reason is None or not (r.preds or r.wi_row_id in has_out):
            continue
        warnings.append(ProjectionError(
            W_PRECEDENCE_ON_SKIPPED_ROW, r.wi_row_id,
            f"{'SIMO 從屬列' if reason == 'simo' else 'General 列'}帶有前置線，匯出時不單獨列出，線改接到前後動作",
            params={"wi_row_id": r.wi_row_id, "reason": reason},
        ))


__all__ = ["validate"]
