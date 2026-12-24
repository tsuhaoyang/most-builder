"""ADR-046 整合測試共用：從 demo 工時表 clone 出隔離草稿、組列、打前置圖 API。"""
from __future__ import annotations

import uuid

import pytest

WS = "55555555-5555-5555-5555-555555555555"
OBJ = "66666666-6666-6666-6666-666666666666"


def _gm(seq: int, level: dict | None = None, rid: str | None = None) -> dict:
    return {
        "id": rid or str(uuid.uuid4()), "seq_no": seq, "hand": "RH", "object_vocab_id": OBJ, "frequency": 1,
        "narrative": f"步驟 {seq}", "wi_group": "裝配",
        "cycle": {"seq": "GM", "rule_set_code": "MINIMOST_FACTORY_V1", "a0": {"reach_cm": 20},
                  "g2": {"g_code": "g_grasp"}, "a3": {"reach_cm": 25}, "p5": {"p_base_code": "p_place_none"}},
        "level": level if level is not None else {"ascription": "main", "level": str(seq)},
    }


async def _new_ws(client, rows: list[dict]) -> str:
    if (await client.get(f"/api/v2/worksheets/{WS}")).status_code != 200:
        pytest.skip("demo worksheet 未種")
    ws = (await client.post(f"/api/v2/worksheets/{WS}/clone")).json()["new_worksheet_id"]
    r = await client.put(f"/api/v2/worksheets/{ws}", json={"rows": rows})
    assert r.status_code == 200, r.text
    return ws


async def _get(client, ws: str) -> dict:
    r = await client.get(f"/api/v2/worksheets/{ws}/precedence")
    assert r.status_code == 200, r.text
    return r.json()


def _put_body(g: dict, **over) -> dict:
    body = {"expected_revision_no": g["revision_no"], "edges": g["edges"], "groups": g["groups"], "atomics": g["atomics"]}
    body.update(over)
    return body


async def _put(client, ws: str, body: dict, **kw):
    return await client.put(f"/api/v2/worksheets/{ws}/precedence", json=body, **kw)


def _edge(a: str, b: str) -> dict:
    return {"wi_row_id": a, "pred_wi_row_id": b}


def _four_level_rows() -> list[dict]:
    """1 → (cub5: 2 → 3，3 在 wcub3) → 4：由排推導出 1→2→3→4。"""
    return [
        _gm(1),
        _gm(2, {"ascription": "main", "level": "2", "countersignature": "cub5", "order": 1}),
        _gm(3, {"countersignature": "cub5", "order": 2, "worker_cub": "wcub3"}),
        _gm(4, {"ascription": "main", "level": "3"}),
    ]
