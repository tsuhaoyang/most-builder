"""開發用 DSX 假服務（scripts/dsx_dummy_server.py）要能被正式的 dsx_client 讀懂。"""
from __future__ import annotations

import importlib.util
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from ddm_v2.services.v2 import dsx_client

pytestmark = pytest.mark.unit

_spec = importlib.util.spec_from_file_location(
    "dsx_dummy_server", Path(__file__).resolve().parents[2] / "scripts" / "dsx_dummy_server.py"
)
dummy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dummy)  # type: ignore[union-attr]


@pytest.fixture
def base_url():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dummy.make_handler("ST-T", 3))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


async def test_placements_parse(base_url: str):
    data = await dsx_client.get_placements(base_url=base_url, timeout_s=5)
    assert (data.station_id, data.placement_revision, len(data.placements)) == ("ST-T", 3, len(dummy.OBJECTS))
    assert all(p.point_source == "station_local" for p in data.placements)
    # ADR-041 §3.5：區域與作業員（暫行格式）
    assert {z.code for z in data.zones} == {z["code"] for z in dummy.ZONES}
    assert {z.type for z in data.zones} <= {"pick", "assembly", "tool", "trash", "fixture"}
    assert data.operator is not None and (data.operator.code, data.operator.z) == ("OP-1", 95.0)


async def test_drop_zone_option():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dummy.make_handler("ST-T", 1, frozenset({"Z-TOOL-1"})))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        data = await dsx_client.get_placements(base_url=f"http://127.0.0.1:{srv.server_address[1]}", timeout_s=5)
        assert "Z-TOOL-1" not in {z.code for z in data.zones}
    finally:
        srv.shutdown()
        srv.server_close()


async def test_distance_and_unknown_object(base_url: str):
    r = await dsx_client.query_distance(base_url=base_url, from_id="bin-screw", to_id="board", timeout_s=5)
    assert r.distance_cm > 0 and r.provisional is True
    with pytest.raises(dsx_client.DsxObjectNotFound):
        await dsx_client.query_distance(base_url=base_url, from_id="nope", to_id="board", timeout_s=5)
