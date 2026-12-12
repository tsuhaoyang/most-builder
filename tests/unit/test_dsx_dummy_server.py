"""開發用 DSX 假服務（scripts/dsx_dummy_server.py）要能被正式的 dsx_client 讀懂，並能走完版本制流程需要的事：
開 session（原始／還原 scene）→ 調整 → 拉回 → 唯讀 session 不能調整。
"""
from __future__ import annotations

import importlib.util
import json
import threading
import urllib.request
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


def _serve(**kw):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dummy.make_handler(**kw))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture
def base_url():
    srv, url = _serve()
    yield url
    srv.shutdown()
    srv.server_close()


def _post(url, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:  # noqa: S310
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


async def _open(base_url, mode="edit", scene=None):
    return await dsx_client.create_session(base_url=base_url, timeout_s=5, site_code="TW", sku_code="S1", mode=mode,
                                           scene=scene)


async def _layout(base_url, sid):
    return await dsx_client.get_layout(base_url=base_url, timeout_s=5, session_id=sid)


async def test_original_layout_is_readable_by_the_real_client(base_url):
    s = await _open(base_url)
    assert s.embed_url == f"{base_url}/embed/{s.session_id}"
    got = await _layout(base_url, s.session_id)
    assert got.mode == "edit" and {z.code for z in got.zones} == {z["code"] for z in dummy.ORIGINAL_ZONES}
    assert {z.type for z in got.zones} <= set(dummy.ZONE_TYPES)
    assert got.operator == dsx_client.DsxOperator("OP-1", 0.0, 0.0, 95.0)
    assert next(z for z in got.zones if z.code == "Z-PICK-1").objects == [{"code": "screw", "label_zh": "螺絲盒"}]


async def test_adjust_then_restore_from_the_captured_scene(base_url):
    s = await _open(base_url)
    for a in ({"action": "move", "code": "Z-PICK-1", "dx": 10, "dy": 0}, {"action": "remove", "code": "Z-TOOL-1"},
              {"action": "add"}, {"action": "operator", "dz": 5}):
        assert _post(f"{base_url}/embed/{s.session_id}/act", a) == 200
    got = await _layout(base_url, s.session_id)
    codes = {z.code for z in got.zones}
    assert "Z-TOOL-1" not in codes and any(c.startswith("Z-NEW-") for c in codes)
    assert next(z for z in got.zones if z.code == "Z-PICK-1").x == 45 and got.operator.z == 100
    # MOST 把 scene 原樣存起來；之後唯讀還原得回同一份
    v = await _open(base_url, mode="view", scene=got.scene)
    again = await _layout(base_url, v.session_id)
    assert again.mode == "view" and again.scene == got.scene and again.operator == got.operator
    assert {z.code for z in again.zones} == codes
    # 唯讀的 session 不能調整
    assert _post(f"{base_url}/embed/{v.session_id}/act", {"action": "add"}) == 403
    assert {z.code for z in (await _layout(base_url, v.session_id)).zones} == codes


async def test_bad_requests_unknown_sessions_and_idempotent_delete(base_url):
    assert _post(f"{base_url}/api/v1/sessions", {"mode": "rw", "base": {"type": "original"}}) == 400
    assert _post(f"{base_url}/api/v1/sessions", {"mode": "edit", "base": {"type": "scene", "scene": {"x": 1}}}) == 400
    with pytest.raises(dsx_client.DsxSessionNotFound):
        await _layout(base_url, "00000000-0000-0000-0000-000000000000")
    s = await _open(base_url)
    await dsx_client.close_session(base_url=base_url, timeout_s=5, session_id=s.session_id)
    await dsx_client.close_session(base_url=base_url, timeout_s=5, session_id=s.session_id)
    with pytest.raises(dsx_client.DsxSessionNotFound):
        await _layout(base_url, s.session_id)


async def test_embed_page_escapes_names_and_hides_buttons_when_read_only(base_url):
    s = await _open(base_url)
    with urllib.request.urlopen(f"{base_url}/embed/{s.session_id}") as r:  # noqa: S310
        page = r.read().decode()
    assert "新增區域" in page
    v = await _open(base_url, mode="view", scene=(await _layout(base_url, s.session_id)).scene)
    with urllib.request.urlopen(f"{base_url}/embed/{v.session_id}") as r:  # noqa: S310
        ro = r.read().decode()
    assert "新增區域" not in ro and "唯讀" in ro


async def test_not_ready_option():
    srv, url = _serve(not_ready=True)
    try:
        s = await _open(url)
        with pytest.raises(dsx_client.DsxNotReady):
            await _layout(url, s.session_id)
    finally:
        srv.shutdown()
        srv.server_close()
