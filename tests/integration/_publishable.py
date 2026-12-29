"""核准（publish）需要工時表至少有一列（WORKSHEET_EMPTY）：給「clone 後直接 publish」的測試補一列。"""
from __future__ import annotations

import uuid

GM_CYCLE = {"seq": "GM", "rule_set_code": "MINIMOST_FACTORY_V1", "a0": {"reach_cm": 20}, "g2": {"g_code": "g_grasp"},
            "a3": {"reach_cm": 25}, "p5": {"p_base_code": "p_place_none"}}


async def put_one_row(client, worksheet_id, base_revision: int | None = None) -> None:
    body: dict = {"rows": [{"id": str(uuid.uuid4()), "seq_no": 1, "hand": "RH", "frequency": 1, "narrative": "publishable",
                            "cycle": GM_CYCLE, "level": {"ascription": "main", "level": "1"}}]}
    if base_revision is not None:
        body["base_revision"] = base_revision
    r = await client.put(f"/api/v2/worksheets/{worksheet_id}", json=body)
    assert r.status_code == 200, r.text


async def clone_with_row(client, source_worksheet_id) -> str:
    new = (await client.post(f"/api/v2/worksheets/{source_worksheet_id}/clone")).json()["new_worksheet_id"]
    await put_one_row(client, new)
    return new
