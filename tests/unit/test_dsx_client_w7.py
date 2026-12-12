"""dsx_client 的工作站設置 session（ADR-041 §3.5 修訂；契約 dsx-station-layout-contract.md）：
DSX 沒有認證，回應當不可信輸入——任一欄位不符就整份拒絕（不截斷、不略過）。
"""
from __future__ import annotations

import json

import httpx
import pytest

from ddm_v2.services.v2 import dsx_client

pytestmark = pytest.mark.unit

BASE = "http://dsx.test:8000"


def _install(monkeypatch, handler):
    monkeypatch.setattr(
        dsx_client, "_make_client",
        lambda timeout_s: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout_s),
    )


def _zone(**kw):
    return {"code": "Z1", "name": "區", "type": "pick", "center_cm": {"x": 1, "y": 2, "z": 3}, **kw}


def _layout(**kw):
    return {"mode": "edit", "ready": True, "operator": {"code": "OP-1", "body_center_cm": {"x": 0, "y": 0, "z": 95}},
            "zones": [_zone()], "scene": {"any": "thing"}, **kw}


async def _get(monkeypatch, body, status=200):
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    _install(monkeypatch, lambda req: httpx.Response(status, content=content))
    return await dsx_client.get_layout(base_url=BASE, timeout_s=1, session_id="s-1")


# ═════════ GET layout ═════════

async def test_layout_parsed(monkeypatch):
    got = await _get(monkeypatch, _layout(zones=[
        _zone(objects=[{"code": "o1", "label_zh": "螺絲"}, {"code": "o2"}]),
        {"code": "Z2", "type": "trash", "center_cm": {"x": 4, "y": 5, "z": 6}},
    ]))
    assert got.mode == "edit" and got.operator == dsx_client.DsxOperator("OP-1", 0, 0, 95)
    assert [(z.code, z.name, z.type, z.z) for z in got.zones] == [("Z1", "區", "pick", 3), ("Z2", "Z2", "trash", 6)]
    assert got.zones[0].objects == [{"code": "o1", "label_zh": "螺絲"}, {"code": "o2", "label_zh": "o2"}]
    assert got.scene == {"any": "thing"} and got.scene_bytes == len(json.dumps({"any": "thing"}, separators=(",", ":")))


async def test_blank_name_falls_back_to_the_code_but_oversized_is_rejected(monkeypatch):
    got = await _get(monkeypatch, _layout(zones=[_zone(name="   ")]))
    assert got.zones[0].name == "Z1"


async def test_operator_is_optional_but_zones_are_not(monkeypatch):
    got = await _get(monkeypatch, _layout(operator=None))
    assert got.operator is None
    body = _layout()
    del body["operator"]
    assert (await _get(monkeypatch, body)).operator is None
    assert (await _get(monkeypatch, _layout(zones=[]))).zones == []


@pytest.mark.parametrize("bad", [
    "no_zones", "zones_null", "unknown_type", "duplicate_code", "no_code", "huge_coord", "no_center", "nan_coord",
    "too_many_zones", "too_many_objects", "no_scene", "scene_not_object", "scene_too_large", "bad_mode", "no_mode",
    "ready_not_bool", "operator_no_center", "operator_huge_coord", "not_an_object", "huge_name", "huge_label",
    "nul_in_name", "nul_in_scene", "nul_in_scene_key", "lone_surrogate_in_scene",
])
async def test_untrusted_layout_is_rejected_whole(monkeypatch, bad):
    body: object = _layout()
    if bad == "no_zones":
        del body["zones"]  # type: ignore[index]
    elif bad == "zones_null":
        body["zones"] = None  # type: ignore[index]
    elif bad == "unknown_type":
        body["zones"] = [_zone(type="shelf")]  # type: ignore[index]
    elif bad == "duplicate_code":
        body["zones"] = [_zone(), _zone()]  # type: ignore[index]
    elif bad == "no_code":
        body["zones"] = [_zone(code=" ")]  # type: ignore[index]
    elif bad == "huge_coord":
        body["zones"] = [_zone(center_cm={"x": 1e9, "y": 0, "z": 0})]  # type: ignore[index]
    elif bad == "no_center":
        z = _zone()
        del z["center_cm"]
        body["zones"] = [z]  # type: ignore[index]
    elif bad == "nan_coord":
        body = json.dumps(_layout()).replace('"x": 1,', '"x": NaN,').encode()
    elif bad == "too_many_zones":
        body["zones"] = [_zone(code=f"Z{i}") for i in range(dsx_client.MAX_ZONES + 1)]  # type: ignore[index]
    elif bad == "too_many_objects":
        body["zones"] = [_zone(objects=[{"code": f"o{i}"} for i in range(dsx_client.MAX_OBJECTS_PER_ZONE + 1)])]  # type: ignore[index]
    elif bad == "no_scene":
        del body["scene"]  # type: ignore[index]
    elif bad == "scene_not_object":
        body["scene"] = ["x"]  # type: ignore[index]
    elif bad == "scene_too_large":
        body["scene"] = {"blob": "x" * (dsx_client.MAX_SCENE_BYTES + 1)}  # type: ignore[index]
    elif bad == "bad_mode":
        body["mode"] = "rw"  # type: ignore[index]
    elif bad == "no_mode":
        del body["mode"]  # type: ignore[index]
    elif bad == "ready_not_bool":
        body["ready"] = "yes"  # type: ignore[index]
    elif bad == "operator_no_center":
        body["operator"] = {"code": "OP"}  # type: ignore[index]
    elif bad == "operator_huge_coord":
        body["operator"] = {"code": "OP", "body_center_cm": {"x": 0, "y": 0, "z": 5000}}  # type: ignore[index]
    elif bad == "not_an_object":
        body = [1, 2]
    elif bad == "huge_name":
        body["zones"] = [_zone(name="x" * 500)]  # type: ignore[index]
    elif bad == "huge_label":
        body["zones"] = [_zone(objects=[{"code": "o", "label_zh": "x" * 500}])]  # type: ignore[index]
    elif bad == "nul_in_name":
        body["zones"] = [_zone(name="a\u0000b")]  # type: ignore[index]
    elif bad == "nul_in_scene":
        body["scene"] = {"a": ["ok", {"deep": "x\u0000y"}]}  # type: ignore[index]
    elif bad == "nul_in_scene_key":
        body["scene"] = {"k\u0000": 1}  # type: ignore[index]
    elif bad == "lone_surrogate_in_scene":
        body = json.dumps(_layout()).replace('{"any": "thing"}', '{"any": "\\ud800"}').encode()
    with pytest.raises(dsx_client.DsxUnreachable):
        await _get(monkeypatch, body)


async def test_not_ready_and_expired_and_server_errors_are_distinct(monkeypatch):
    with pytest.raises(dsx_client.DsxNotReady):
        await _get(monkeypatch, {"mode": "edit", "ready": False})
    with pytest.raises(dsx_client.DsxNotReady):
        await _get(monkeypatch, {"detail": "loading"}, status=409)
    with pytest.raises(dsx_client.DsxSessionNotFound):
        await _get(monkeypatch, {"detail": "gone"}, status=404)
    with pytest.raises(dsx_client.DsxUnreachable):
        await _get(monkeypatch, {"detail": "boom"}, status=500)


async def test_connect_error_is_unreachable(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("refused", request=req)

    _install(monkeypatch, boom)
    with pytest.raises(dsx_client.DsxUnreachable):
        await dsx_client.get_layout(base_url=BASE, timeout_s=1, session_id="s-1")


async def test_oversized_body_is_cut_off(monkeypatch):
    monkeypatch.setattr(dsx_client, "MAX_DSX_BODY_BYTES", 100)
    _install(monkeypatch, lambda req: httpx.Response(200, content=b"[" + b" " * 500 + b"]"))
    with pytest.raises(dsx_client.DsxUnreachable, match="bytes"):
        await dsx_client.get_layout(base_url=BASE, timeout_s=1, session_id="s-1")


@pytest.mark.parametrize("sid", ["", "a/b", "../x", "a b", "x" * 201, "a?b=1", ".", "..", "-", ".hidden", "abc\n", "a\x00b"])
async def test_session_id_is_validated_before_it_reaches_a_url(monkeypatch, sid):
    _install(monkeypatch, lambda req: pytest.fail("must not call DSX"))
    with pytest.raises(ValueError):
        await dsx_client.get_layout(base_url=BASE, timeout_s=1, session_id=sid)
    with pytest.raises(ValueError):
        await dsx_client.close_session(base_url=BASE, timeout_s=1, session_id=sid)


# ═════════ POST sessions ═════════

async def test_create_session_sends_original_or_scene_and_checks_embed_url(monkeypatch):
    seen: list[dict] = []

    def handler(req: httpx.Request):
        seen.append(json.loads(req.content))
        return httpx.Response(200, json={"session_id": "abc-1", "embed_url": f"{BASE}/embed/abc-1"})

    _install(monkeypatch, handler)
    s = await dsx_client.create_session(base_url=BASE, timeout_s=1, site_code="TW", sku_code="S1", mode="edit",
                                        scene=None)
    assert (s.session_id, s.embed_url) == ("abc-1", f"{BASE}/embed/abc-1")
    assert seen[0] == {"site_code": "TW", "sku_code": "S1", "mode": "edit", "base": {"type": "original"}}
    await dsx_client.create_session(base_url=BASE, timeout_s=1, site_code="TW", sku_code="S1", mode="view",
                                    scene={"k": [1, 2]})
    assert seen[1]["mode"] == "view" and seen[1]["base"] == {"type": "scene", "scene": {"k": [1, 2]}}


@pytest.mark.parametrize("bad", [
    {"session_id": "abc", "embed_url": "http://evil.test:8000/embed/abc"},      # 不同主機
    {"session_id": "abc", "embed_url": "http://dsx.test:9999/embed/abc"},       # 不同連接埠
    {"session_id": "abc", "embed_url": "https://dsx.test:8000/embed/abc"},      # 不同 scheme
    {"session_id": "abc", "embed_url": "javascript:alert(1)"},
    {"session_id": "abc", "embed_url": "http://user:pw@dsx.test:8000/embed/abc"},
    {"session_id": "abc"},
    {"session_id": "a/b", "embed_url": f"{BASE}/embed/x"},
    {"session_id": "..", "embed_url": f"{BASE}/embed/x"},
    {"session_id": "abc\n", "embed_url": f"{BASE}/embed/x"},
    {"session_id": "", "embed_url": f"{BASE}/embed/x"},
    ["not", "an", "object"],
])
async def test_create_session_rejects_bad_responses(monkeypatch, bad):
    _install(monkeypatch, lambda req: httpx.Response(200, json=bad))
    with pytest.raises(dsx_client.DsxUnreachable):
        await dsx_client.create_session(base_url=BASE, timeout_s=1, site_code="TW", sku_code="S1", mode="edit",
                                        scene=None)


async def test_create_session_status_mapping(monkeypatch):
    _install(monkeypatch, lambda req: httpx.Response(409, json={}))
    with pytest.raises(dsx_client.DsxNotReady):
        await dsx_client.create_session(base_url=BASE, timeout_s=1, site_code="a", sku_code="b", mode="edit", scene=None)
    _install(monkeypatch, lambda req: httpx.Response(500, json={}))
    with pytest.raises(dsx_client.DsxUnreachable):
        await dsx_client.create_session(base_url=BASE, timeout_s=1, site_code="a", sku_code="b", mode="edit", scene=None)


async def test_default_port_is_compared_by_value(monkeypatch):
    _install(monkeypatch, lambda req: httpx.Response(200, json={"session_id": "a", "embed_url": "http://dsx.test:80/e"}))
    s = await dsx_client.create_session(base_url="http://dsx.test", timeout_s=1, site_code="a", sku_code="b",
                                        mode="edit", scene=None)
    assert s.session_id == "a"


# ═════════ DELETE ═════════

@pytest.mark.parametrize(("status", "ok"), [(200, True), (204, True), (404, True), (500, False)])
async def test_close_session_is_idempotent(monkeypatch, status, ok):
    _install(monkeypatch, lambda req: httpx.Response(status))
    if ok:
        await dsx_client.close_session(base_url=BASE, timeout_s=1, session_id="s-1")
    else:
        with pytest.raises(dsx_client.DsxUnreachable):
            await dsx_client.close_session(base_url=BASE, timeout_s=1, session_id="s-1")
