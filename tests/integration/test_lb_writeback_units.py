"""LB 回寫件數語意（Howard 2026-09-18 裁：C＋退路）。需 DB。

- 件數取 qty_scope=="cyclic" 那列；payload 沒有 qty_scope（舊快照／LB 尚未加欄）→ 各列取最大值、標為推算。
  setup 列的 units 是 used（經手次數）不是件數，不可跨列加總（LB ADR-008 D3）。
- 比對基準是 MOST 自己投影出的 quantity Q（契約 §3.2），不是 frequency／slot repeat：ADR-044 起一個 motion
  一列，frequency F>1 → Q=F、cyclic；slot repeat 算進 duration、Q=1，LB 不帶件數也不該被報。
  v1.2 以前的舊快照（拿工具的 motion 三列、同一 source_wi_row_id）仍可能存在 DB，聚合邏輯要讀得回來。

worksheet 用隨機 id（wi_rows.id 是全域主鍵，測試不佔固定 id）；整段在外層 transaction 內，結束 rollback。
"""
from __future__ import annotations

import os
import uuid

import pytest

if not os.getenv("DATABASE_URL"):
    pytest.skip("需要 DATABASE_URL", allow_module_level=True)

pytestmark = pytest.mark.integration

WS = "55555555-5555-5555-5555-555555555555"
OBJ = "66666666-6666-6666-6666-666666666666"
RS = "MINIMOST_FACTORY_V2"
GM = {"seq": "GM", "rule_set_code": RS, "a0": {"reach_cm": 20}, "g2": {"g_code": "g_tap"},
      "a3": {"reach_cm": 20}, "p5": {"p_base_code": "p_place_none"}, "a6": {"reach_cm": 20}}
CM = {"seq": "CM", "rule_set_code": RS, "a0": {"reach_cm": 16}, "g2": {"g_code": "g_tap"},
      "m3": {"m_components": [{"verb_code": "m_screw"}]}, "x4": {"x_code": "x_none"},
      "i5": {"i_code": "i_check"}, "a6": {"reach_cm": 16}}


def _cm_repeat(n: int) -> dict:
    """「拿一次做 n 次」：M／X／I 三格同步 repeat n（ADR-044：算進 duration，投影 Q 仍是 frequency）。"""
    return {**CM, "m3": {**CM["m3"], "repeat_count": n}, "x4": {**CM["x4"], "repeat_count": n},
            "i5": {**CM["i5"], "repeat_count": n}}


async def _worksheet(client, *, freq: float = 3, cycle: dict | None = None, a_level: dict | None = None) -> tuple[str, str, str]:
    """CM（預設 frequency 3）＋ GM（frequency 8）。回 (worksheet_id, a_row_id, lot_row_id)。"""
    if (await client.get(f"/api/v2/worksheets/{WS}")).status_code != 200:
        pytest.skip("demo worksheet 未種")
    ws = (await client.post(f"/api/v2/worksheets/{WS}/clone")).json()["new_worksheet_id"]
    a_row, lot_row = str(uuid.uuid4()), str(uuid.uuid4())
    rows = [
        {"id": a_row, "seq_no": 1, "hand": "RH", "object_vocab_id": OBJ,
         "frequency": freq, "cycle": cycle or CM, "level": a_level or {"ascription": "main", "level": "1"}},
        {"id": lot_row, "seq_no": 2, "hand": "RH", "object_vocab_id": OBJ, "frequency": 8,
         "cycle": GM, "level": {"ascription": "main", "level": "2"}},
    ]
    r = await client.put(f"/api/v2/worksheets/{ws}", json={"rows": rows})
    assert r.status_code == 200, r.text
    return ws, a_row, lot_row


async def _projected(client, ws: str) -> dict[str, list[tuple[int, str | None]]]:
    rep = (await client.get(f"/api/v2/worksheets/{ws}/export/lb-report", params={"include_tasks": "true"})).json()
    out: dict[str, list[tuple[int, str | None]]] = {}
    for t in rep["tasks"]:  # lb-report 的 tasks 為 CSV 字串值
        out.setdefault(t["source_wi_row_id"], []).append((int(t["quantity"]), t["qty_scope"] or None))
    return out


def _payload(a_row: str, lot_row: str, *, a_units: int | list[int | None] | None, lot_units: int | None,
             a_scopes: list, lot_offline: bool = False, lot_scope: str | None = None) -> dict:
    """a_scopes＝a_row 在 LB 結果裡的列數與各列 qty_scope（v1.3 一列；舊快照三列）。"""
    per_row = a_units if isinstance(a_units, list) else [a_units] * len(a_scopes)

    def _units(worker: str, n: int | None):
        return None if n is None else [{"worker": worker, "units": n}]

    rows = [{"source_wi_row_id": a_row, "task_id": 1 + i, "offline_flag": False, "line_index": 0,
             "station_index": 0, "workers": ["W-0-0"], "units": _units("W-0-0", n),
             **({"qty_scope": s} if s is not None else {})}
            for i, (s, n) in enumerate(zip(a_scopes, per_row))]
    rows.append({"source_wi_row_id": lot_row, "task_id": 4, "offline_flag": lot_offline,
                 "line_index": None if lot_offline else 0, "station_index": None if lot_offline else 1,
                 "workers": [] if lot_offline else ["W-1-0"], "units": None if lot_offline else _units("W-1-0", lot_units),
                 **({"qty_scope": lot_scope} if lot_scope is not None else {})})
    return {"contract_version": "lb-most-writeback-v1", "project_id": "p", "version_id": "original",
            "result_id": "r", "unattended_machine_policy": "free", "unattended_machine_policy_source": "persisted",
            "rows": rows}


async def test_projection_is_the_baseline(client):
    """前提（ADR-044）：一個 motion 一列。F=3 → 單列 cyclic Q=3；F=8 → 單列 cyclic Q=8。"""
    ws, a_row, lot_row = await _worksheet(client)
    proj = await _projected(client, ws)
    assert proj[a_row] == [(3, "cyclic")]
    assert proj[lot_row] == [(8, "cyclic")]


@pytest.mark.parametrize("scopes, source", [
    ([None], "inferred_max"),          # 舊快照／LB 尚未加 qty_scope → 推算
    (["cyclic"], "cyclic"),            # LB 加欄後
])
async def test_frequency_gt1_no_false_mismatch(client, scopes, source):
    ws, a_row, lot_row = await _worksheet(client)
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=3, lot_units=8, a_scopes=scopes))
    assert r.status_code == 200, r.text
    motions = r.json()["diff"]["motions"]
    assert (motions[a_row]["units_total"], motions[a_row]["units_source"]) == (3, source)
    assert r.json()["diff"]["unit_mismatches"] == []
    assert r.json()["summary"]["units_baseline"] == {"status": "ok", "reasons": []}


@pytest.mark.parametrize("scopes, source", [
    ([None] * 3, "inferred_max"),                  # v1.2 以前的舊快照：同一個 motion 三列
    (["cyclic", "cyclic", "cyclic"], "cyclic"),    # 舊快照（持工具 F>1 三列皆 cyclic、值相同）：不加總成 9
])
async def test_old_v12_three_row_snapshot_is_not_summed(client, scopes, source):
    ws, a_row, lot_row = await _worksheet(client)
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=3, lot_units=8, a_scopes=scopes))
    assert r.status_code == 200, r.text
    motions = r.json()["diff"]["motions"]
    assert (motions[a_row]["units_total"], motions[a_row]["units_source"]) == (3, source)  # 不是 9
    assert r.json()["diff"]["unit_mismatches"] == []


@pytest.mark.parametrize("lot_scope, source", [
    (None, "inferred_max"),      # 舊快照／LB 加欄前——DB 裡會存在很久，退路必須一直有覆蓋
    ("cyclic", "cyclic"),        # LB 加欄後（fixture 自 106bf14 起）
])
async def test_mismatch_compares_against_projected_quantity(client, lot_scope, source):
    """LB 件數與投影 Q 不符才報；比對基準是投影 Q（此列 8）。兩種件數來源都要報得出來。"""
    ws, a_row, lot_row = await _worksheet(client)
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=3, lot_units=7, a_scopes=[None], lot_scope=lot_scope))
    assert r.status_code == 200, r.text
    assert r.json()["diff"]["unit_mismatches"] == [
        {"wi_row_id": lot_row, "expected_n": 8, "units_total": 7, "units_source": source}
    ]
    latest = (await client.get(f"/api/v2/worksheets/{ws}/lb-writeback/latest")).json()
    assert latest["diff"]["unit_mismatches"] == r.json()["diff"]["unit_mismatches"]


async def test_slot_repeat_is_not_a_unit_count(client):
    """slot repeat 4、frequency 1：投影 Q=1（repeat 算進 duration）。LB 不帶件數 → 不比、也不報；
    拿 repeat 當基準的話會誤報。"""
    ws, a_row, lot_row = await _worksheet(client, freq=1, cycle=_cm_repeat(4))
    assert (await _projected(client, ws))[a_row] == [(1, None)]
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=None, lot_units=8, a_scopes=[None]))
    assert r.status_code == 200, r.text
    assert r.json()["diff"]["unit_mismatches"] == []
    assert r.json()["diff"]["units_uncomparable"] == []
    assert r.json()["summary"]["units_baseline"] == {"status": "ok", "reasons": []}


async def test_projection_blocked_marks_baseline_unavailable_not_500(client):
    """MOST 端工序暫時投影不出來（cub 編號 ≥ 9000 → E_GROUP_ID_RESERVED）：import／latest 照常 200，
    件數不比、但 summary.units_baseline 明確標 unavailable＋E 碼（不是靜默當成一致）。"""
    ws, a_row, lot_row = await _worksheet(
        client, a_level={"ascription": "main", "level": "1", "countersignature": "cub9000", "order": 1})
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=3, lot_units=7, a_scopes=[None]))
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["units_baseline"] == {"status": "unavailable", "reasons": ["E_GROUP_ID_RESERVED"]}
    assert r.json()["diff"]["unit_mismatches"] == []
    latest = await client.get(f"/api/v2/worksheets/{ws}/lb-writeback/latest")
    assert latest.status_code == 200, latest.text
    assert latest.json()["summary"]["units_baseline"]["status"] == "unavailable"


async def test_no_units_in_payload_lists_uncomparable(client):
    ws, a_row, lot_row = await _worksheet(client)
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=None, lot_units=None, a_scopes=[None]))
    assert r.status_code == 200, r.text
    # 「不必比」只由 MOST 投影判斷（不從 LB 缺值推論全為 Q=1）：MOST 有 Q>1、LB 整份沒給件數 → 基準 ok，
    # 兩個動作都明列為沒得比，而不是靜默當成一致
    assert r.json()["summary"]["units_baseline"] == {"status": "ok", "reasons": []}
    assert sorted(r.json()["diff"]["units_uncomparable"], key=lambda x: x["expected_n"]) == [
        {"wi_row_id": a_row, "expected_n": 3, "reason": "no_units"},
        {"wi_row_id": lot_row, "expected_n": 8, "reason": "no_units"},
    ]


@pytest.mark.parametrize("scope", ["Cyclic", "auto", ""])
async def test_import_rejects_unknown_qty_scope_422(client, scope):
    ws, a_row, lot_row = await _worksheet(client)
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import",
                          json=_payload(a_row, lot_row, a_units=3, lot_units=8, a_scopes=[scope]))
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_all_q1_worksheet_baseline_not_needed(client):
    """MOST 投影沒有任何 Q>1 → not_needed（由 MOST 端判斷）。"""
    ws, _a_row, _lot_row = await _worksheet(client, freq=1)
    body = {"rows": [
        {"id": str(uuid.uuid4()), "seq_no": 1, "hand": "RH", "object_vocab_id": OBJ, "frequency": 1,
         "cycle": GM, "level": {"ascription": "main", "level": "1"}},
    ]}
    assert (await client.put(f"/api/v2/worksheets/{ws}", json=body)).status_code == 200
    only = body["rows"][0]["id"]
    payload = _payload(only, only, a_units=None, lot_units=None, a_scopes=[None])
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import", json=payload)
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["units_baseline"] == {"status": "not_needed", "reasons": []}


async def test_latest_with_stale_snapshot_is_422_not_500(client, db_session):
    """早期寬鬆匯入存下、現行驗證讀不回來的快照（units 為 8.0）：latest 回 422（請重新取得），不是無信封 500。"""
    from datetime import datetime, timezone

    from ddm_v2.models.v2.lb_writeback import LbWritebackSnapshot

    ws, a_row, lot_row = await _worksheet(client)
    payload = _payload(a_row, lot_row, a_units=3, lot_units=8, a_scopes=[None])
    payload["rows"][-1]["units"] = [{"worker": "W-1-0", "units": 8.0}]
    db_session.add(LbWritebackSnapshot(
        id=uuid.uuid4(), worksheet_id=uuid.UUID(ws), contract_version=payload["contract_version"],
        lb_project_id="p", lb_version_id="original", lb_result_id="r", generated_at=datetime.now(timezone.utc),
        unattended_machine_policy="free", unattended_machine_policy_source="persisted",
        source_url=None, payload=payload, created_by="IEC141289",
    ))
    await db_session.flush()
    r = await client.get(f"/api/v2/worksheets/{ws}/lb-writeback/latest")
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "請重新取得" in r.json()["error"]["message"]


async def test_apply_offline_with_projection_failure_is_200_and_marked(client, monkeypatch):
    """apply-offline 的投影報告拋例外（`_projection_raises` 的縱深防線；ADR-044 後 `project_rows` 自己接住
    PrecedenceError，這裡用 monkeypatch 模擬它逃出來）：不 500、不整批取消——離線設定照常套用，
    但 report.status 標 unavailable＋E 碼（E 碼那一關無從判定，不可讀成「投影沒問題」）。R1–R9 仍照常擋。"""
    from ddm_v2.lb_projection.errors import E_LEVEL_INVALID, ProjectionError
    from ddm_v2.lb_projection.precedence import PrecedenceError
    from ddm_v2.services.v2 import export_service

    ws, a_row, lot_row = await _worksheet(client)
    payload = _payload(a_row, lot_row, a_units=3, lot_units=None, a_scopes=[None], lot_offline=True)
    imp = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/import", json=payload)
    assert imp.status_code == 200, imp.text
    body = imp.json()
    assert lot_row in {od["wi_row_id"] for od in body["diff"]["offline_diffs"]}, body["diff"]["offline_diffs"]

    async def _boom(*_a, **_kw):
        raise PrecedenceError(ProjectionError(E_LEVEL_INVALID, a_row, "模擬投影拋出", params={"x": 1}))

    monkeypatch.setattr(export_service, "lb_export_report", _boom)
    r = await client.post(f"/api/v2/worksheets/{ws}/lb-writeback/apply-offline",
                          json={"snapshot_id": body["snapshot_id"], "wi_row_ids": [lot_row]})
    assert r.status_code == 200, r.text
    rep = r.json()["report"]
    assert rep["status"] == "unavailable"
    assert rep["reasons"] == [E_LEVEL_INVALID]
    # errors／warnings 必須是 null：[] 會讓只讀 errors 的消費端讀成「檢查過、沒問題」
    assert rep["errors"] is None and rep["warnings"] is None
    assert lot_row in r.json()["applied"]

    read = (await client.get(f"/api/v2/worksheets/{ws}")).json()
    row = next(x for x in read["rows"] if x["wi_row_id"] == lot_row)
    assert row["lb_tags"]["offline"] is True
    # 降級狀態要留得住：只活在當下回應的話，重整後畫面只剩綠色「已套用」＝把異常講成正常
    latest = (await client.get(f"/api/v2/worksheets/{ws}/lb-writeback/latest")).json()
    assert latest["applied_at"] is not None
    assert latest["applied_report_status"] == "unavailable"
    assert latest["applied_report_reasons"] == [E_LEVEL_INVALID]
    # 完整診斷也要留住：applied_rows 是 jsonb 歷史，現在不存，日後補欄救不回已寫的那些
    det = latest["applied_report_errors"]
    assert len(det) == 1 and det[0]["code"] == E_LEVEL_INVALID
    assert det[0]["wi_row_id"] == a_row and det[0]["message"]
    assert rep["reason_details"] == det
    # 兩份表達同一件事（裸碼是完整診斷的投影）——沒有斷言釘住就會漂移
    assert rep["reasons"] == [d["code"] for d in rep["reason_details"]]
    assert latest["applied_report_reasons"] == [d["code"] for d in det]
