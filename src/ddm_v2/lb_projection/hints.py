"""hints：確定性提示（ADR-035 D10 §7.2）。純函式，只看投影結構（frequency／
segment／countersignature／x_seconds），不看敘述文字、不猜語意。看不出來就不提示。

兩種 kind（ADR-044 移除工具相關的 H_TOOL_EPISODE_SAME_STATION、H_TOOL_DECOMPOSED）：
- H_LOT_RUN_SEGMENT（ask）：同 chain 連續、frequency>1 整數且相等、≥2 列、至少一列無 segment → 建議同批人
- H_MACHINE_TIME（ask）：CM 且 x_seconds ≥ 1 且 machine_unattended 未回答
key = f"{kind}:{','.join(sorted(wi_row_ids))}"；同 key 只出一條；順序依第一列 seq_no。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ddm_v2.lb_projection.models import ProjectionRow


@dataclass(frozen=True)
class Hint:
    kind: str
    key: str
    wi_row_ids: list[str]
    params: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "key": self.key, "wi_row_ids": self.wi_row_ids, "params": self.params}

    # 別名（實作書快照測試用 to_dict；report.py 用 as_dict）
    to_dict = as_dict


def _mk(kind: str, ids: list[str], params: dict[str, Any]) -> Hint:
    sid = sorted(ids)
    return Hint(kind=kind, key=f"{kind}:{','.join(sid)}", wi_row_ids=ids, params=params)


def hints(result: Any, rows: list[ProjectionRow]) -> list[Hint]:
    row_by_id = {r.wi_row_id: r for r in rows}
    seq_by_id = {r.wi_row_id: r.seq_no for r in rows}
    # chain 成員（依 chain.ordered_row_ids，chain 順序）
    chains = result.chains

    out: list[Hint] = []
    seen: set[str] = set()

    def _add(h: Hint) -> None:
        if h.key not in seen:
            seen.add(h.key)
            out.append(h)

    # ── H_LOT_RUN_SEGMENT：同 chain 連續、frequency>1 整數相等、≥2 列、至少一列無 segment ──
    for ch in chains:
        ids = list(getattr(ch, "ordered_row_ids", []))
        run: list[str] = []
        run_freq: float | None = None

        def _flush(run_ids: list[str], freq: float | None) -> None:
            if len(run_ids) >= 2 and freq is not None:
                if any(not (row_by_id[i].lb_tags.segment or "").strip() for i in run_ids):
                    _add(_mk("H_LOT_RUN_SEGMENT", run_ids, {"frequency": freq}))

        for rid in ids:
            r = row_by_id.get(rid)
            f = r.frequency if r else 1
            is_lot = f is not None and f > 1 and float(f) == int(f)
            if is_lot and (run_freq is None or f == run_freq):
                run.append(rid)
                run_freq = f
            else:
                _flush(run, run_freq)
                run = [rid] if is_lot else []
                run_freq = f if is_lot else None
        _flush(run, run_freq)

    # ── H_MACHINE_TIME（ask）：CM 且 x_seconds ≥ 1 且 machine_unattended 未回答（None）──
    for r in rows:
        if r.cycle.seq_kind == "CM" and (r.cycle.x_seconds or 0) >= 1 and r.lb_tags.machine_unattended is None:
            _add(_mk("H_MACHINE_TIME", [r.wi_row_id], {"x_seconds": r.cycle.x_seconds}))

    out.sort(key=lambda h: min(seq_by_id.get(i, 1_000_000) for i in h.wi_row_ids))
    return out


__all__ = ["Hint", "hints"]
