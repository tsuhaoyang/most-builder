"""「此動作無距離」的列，距離一律視為 0（Howard 2027-01-02 裁決；BL-ENG-41）。純函式。

只清距離（A 格的伸手與腳步、M 格各分量的距離），不動選的動作、手轉角度、重複次數與人工指定值（`manual_override`）；
TMU 由引擎算（A、M 的距離 0 都是 0 TMU）。什麼時候清：標記時、標著的列再被編輯時、計算與寫入草稿時；
已寫入工時表的舊列不回填。
"""
from __future__ import annotations

from typing import Any

A_SLOTS = ("a0", "a3", "a6")
ZERO_SLOTS = (*A_SLOTS, "m3")


def distances(slot: str, v: Any) -> list[float]:
    """一格的距離：A＝[伸手, 腳步]，M＝各分量。"""
    v = v if isinstance(v, dict) else {}
    if slot == "m3":
        return [float(c.get("distance_cm") or 0) for c in v.get("m_components") or []]
    return [float(v.get("reach_cm") or 0), float(v.get("foot_cm") or 0)]


def m_verbs(m3: Any) -> list[Any]:
    return [c.get("verb_code") for c in (m3 if isinstance(m3, dict) else {}).get("m_components") or []]


def zero_distances(cycle: dict[str, Any]) -> dict[str, Any]:
    """A、M 的距離（含腳步）設為 0 的複本；本來就是 0 的格位原樣保留。"""
    out = dict(cycle)
    for slot in A_SLOTS:
        v = out.get(slot)
        if isinstance(v, dict) and (v.get("reach_cm") or v.get("foot_cm")):
            out[slot] = {**v, "reach_cm": 0.0, "foot_cm": 0.0}
    m = out.get("m3")
    comps = m.get("m_components") if isinstance(m, dict) else None
    if isinstance(m, dict) and any(isinstance(c, dict) and c.get("distance_cm") for c in comps or []):
        out["m3"] = {**m, "m_components": [{**c, "distance_cm": 0.0} if isinstance(c, dict) and c.get("distance_cm") else c
                                           for c in comps or []]}
    return out


def put_back(cycle: dict[str, Any], values: dict[str, list[float]]) -> dict[str, Any]:
    """把距離放回去（`values`：格位 → `slot_values` 的值）。M 的分量數不同就不動：已經改成別的動作，舊距離不適用。"""
    out = dict(cycle)
    for slot, v in values.items():
        cur = out.get(slot)
        if not isinstance(cur, dict):
            continue
        if slot != "m3":
            out[slot] = {**cur, "reach_cm": v[0], "foot_cm": v[1]}
        elif len(comps := cur.get("m_components") or []) == len(v):
            out[slot] = {**cur, "m_components": [{**c, "distance_cm": x} if x else c for c, x in zip(comps, v, strict=True)]}
    return out
