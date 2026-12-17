"""DSX 交付包（docs/architecture/dsx-handoff）：範例檔、獨立檢查腳本與 MOST 的接收端對同一批資料判斷一致。

DSX 團隊拿到的是一份不依賴 MOST 程式的檢查腳本；它的規則是把 MOST 接收端（`dsx_client.get_layout`）重寫一遍，
重寫就會漂移——這裡用同一批範例逼兩邊一致，再對假 DSX 跑一次完整檢查，並確認檢查腳本抓得到壞掉的服務。
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import threading
from http.server import ThreadingHTTPServer

import pytest

from ddm_v2.services.v2 import dsx_client

pytestmark = pytest.mark.unit

ROOT = pathlib.Path(__file__).resolve().parents[2]
HANDOFF = ROOT / "docs" / "architecture" / "dsx-handoff"


def _load(path: pathlib.Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


checker = _load(HANDOFF / "check_dsx_contract.py", "_dsx_checker")
dummy = _load(ROOT / "scripts" / "dsx_dummy_server.py", "_dsx_dummy")


def _fixtures(kind: str):
    return sorted((HANDOFF / "fixtures" / kind).glob("*.json"))


async def _most_accepts(data, monkeypatch, *, allow_not_ready: bool = False) -> bool:
    async def fake_request(method, base_url, path, timeout_s, *, body=None):
        return 200, json.dumps(data, ensure_ascii=False).encode()

    monkeypatch.setattr(dsx_client, "_request", fake_request)
    try:
        await dsx_client.get_layout(base_url="http://dsx.test", timeout_s=1, session_id="s1")
        return True
    except dsx_client.DsxNotReady:
        return allow_not_ready  # 「未就緒」是 DSX 的正常回報，但只有標明 not_ready 的範例該走到這裡
    except dsx_client.DsxUnreachable:
        return False


def _standalone_accepts(data) -> bool:
    try:
        checker.validate_layout(data)
        return True
    except checker.Reject:
        return False


def test_fixture_folders_are_not_empty():
    assert len(_fixtures("valid")) >= 5 and len(_fixtures("invalid")) >= 20


@pytest.mark.parametrize("path", _fixtures("valid"), ids=lambda p: p.stem)
async def test_valid_examples_are_accepted_by_most_and_the_checker(path, monkeypatch):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert await _most_accepts(data, monkeypatch, allow_not_ready=path.stem == "not_ready"), "MOST 的接收端拒絕了標為 valid 的範例"
    assert _standalone_accepts(data), "檢查腳本拒絕了標為 valid 的範例"


@pytest.mark.parametrize("path", _fixtures("invalid"), ids=lambda p: p.stem)
async def test_invalid_examples_are_rejected_by_most_and_the_checker(path, monkeypatch):
    data = json.loads(path.read_text(encoding="utf-8"))
    assert not await _most_accepts(data, monkeypatch), "MOST 的接收端收下了標為 invalid 的範例"
    assert not _standalone_accepts(data), "檢查腳本收下了標為 invalid 的範例"


def test_every_zone_type_in_the_contract_is_known_to_most():
    from ddm_v2.models.v2.zone import ZONE_TYPES

    assert tuple(ZONE_TYPES) == checker.ZONE_TYPES


def test_limits_in_the_checker_equal_the_limits_in_most():
    assert checker.MAX_TEXT == dsx_client.MAX_DSX_TEXT
    assert checker.MAX_ZONES == dsx_client.MAX_ZONES
    assert checker.MAX_OBJECTS == dsx_client.MAX_OBJECTS_PER_ZONE
    assert checker.MAX_COORD == dsx_client.MAX_ABS_COORD_CM
    assert checker.MAX_SCENE_BYTES == dsx_client.MAX_SCENE_BYTES
    assert checker.MAX_BODY_BYTES == dsx_client.MAX_DSX_BODY_BYTES
    assert checker.SESSION_ID_RE.pattern == dsx_client.SESSION_ID_PATTERN


def _full() -> dict:
    return json.loads((HANDOFF / "fixtures" / "valid" / "full_five_zone_types.json").read_text(encoding="utf-8"))


def _mutations():
    """檔案放不下或不宜提交的壞資料（超大、過多）改用程式產生。"""
    def zones_201(d):
        d["zones"] = [{"code": f"Z{i}", "type": "pick", "center_cm": {"x": 0, "y": 0, "z": 0}} for i in range(201)]

    def objects_201(d):
        d["zones"][0]["objects"] = [{"code": f"O{i}"} for i in range(201)]

    def scene_over_1mb(d):
        d["scene"] = {"blob": "x" * (1024 * 1024)}

    return {
        "zones_201": zones_201, "objects_201": objects_201, "scene_over_1mb": scene_over_1mb,
        "operator_not_object": lambda d: d.__setitem__("operator", "OP-1"),
        "object_code_blank": lambda d: d["zones"][0]["objects"][0].__setitem__("code", "   "),
        "zone_name_has_nul": lambda d: d["zones"][0].__setitem__("name", "a\x00b"),
        "zone_entry_not_object": lambda d: d["zones"].__setitem__(0, "PICK-01"),
        "object_entry_not_object": lambda d: d["zones"][0]["objects"].__setitem__(0, "SCREW"),
        "objects_not_list": lambda d: d["zones"][0].__setitem__("objects", "SCREW"),
        "scene_key_has_nul": lambda d: d.__setitem__("scene", {"k\x00": 1}),
    }


@pytest.mark.parametrize("name", sorted(_mutations()))
async def test_generated_invalid_cases_are_rejected_by_most_and_the_checker(name, monkeypatch):
    data = _full()
    _mutations()[name](data)
    assert not await _most_accepts(data, monkeypatch), "MOST 的接收端收下了壞資料"
    assert not _standalone_accepts(data), "檢查腳本收下了壞資料"


def test_scene_with_nan_is_a_clean_rejection_in_the_checker_not_a_crash():
    data = _full()
    data["scene"] = {"v": float("nan")}
    assert not _standalone_accepts(data)


def test_boundary_values_are_accepted_by_both(monkeypatch):
    import asyncio

    data = _full()
    data["zones"][0]["code"] = "Z" * 200
    data["zones"][0]["center_cm"] = {"x": 1000, "y": -1000, "z": 0}
    data["zones"] = data["zones"][:1]
    assert _standalone_accepts(data)
    assert asyncio.run(_most_accepts(data, monkeypatch))


_BASE = "http://dsx.internal:8000"
_OK = {"session_id": "b7f3c1d2-5e0a", "embed_url": f"{_BASE}/embed/b7f3c1d2-5e0a"}
_SESSION_CASES = {
    "ok": ({}, True),
    "id_dot_chars": ({"session_id": "a.b~c-d"}, True),
    "id_200_chars": ({"session_id": "a" * 200}, True),
    "embed_default_port": ({"embed_url": "http://dsx.internal:8000/embed/x?t=1"}, True),
    "id_dotdot": ({"session_id": ".."}, False),
    "id_slash": ({"session_id": "a/b"}, False),
    "id_201_chars": ({"session_id": "x" * 201}, False),
    "id_trailing_newline": ({"session_id": "ok\n"}, False),
    "id_not_string": ({"session_id": 5}, False),
    "embed_other_host": ({"embed_url": "http://other:8000/embed/x"}, False),
    "embed_other_port": ({"embed_url": "http://dsx.internal:9000/embed/x"}, False),
    "embed_ftp": ({"embed_url": "ftp://dsx.internal:8000/x"}, False),
    "embed_userinfo": ({"embed_url": "http://u:p@dsx.internal:8000/x"}, False),
    "embed_bad_port": ({"embed_url": "http://dsx.internal:abc/x"}, False),
    "embed_missing": ({"embed_url": None}, False),
}


@pytest.mark.parametrize("name", sorted(_SESSION_CASES))
async def test_session_response_rules_match_most(name, monkeypatch):
    patch, expected = _SESSION_CASES[name]
    data = {**_OK, **patch}

    async def fake_request(method, base_url, path, timeout_s, *, body=None):
        return 200, json.dumps(data).encode()

    monkeypatch.setattr(dsx_client, "_request", fake_request)
    try:
        await dsx_client.create_session(base_url=_BASE, timeout_s=1, site_code="S", sku_code="K", mode="edit", scene=None)
        most = True
    except dsx_client.DsxUnreachable:
        most = False
    try:
        checker.validate_session_response(data, _BASE)
        standalone = True
    except checker.Reject:
        standalone = False
    assert (most, standalone) == (expected, expected)


@pytest.mark.parametrize(("status", "exc"), [(404, dsx_client.DsxSessionNotFound), (409, dsx_client.DsxNotReady),
                                             (201, dsx_client.DsxUnreachable), (500, dsx_client.DsxUnreachable)])
async def test_layout_http_status_handling_stated_in_the_contract(status, exc, monkeypatch):
    async def fake_request(method, base_url, path, timeout_s, *, body=None):
        return status, b"{}"

    monkeypatch.setattr(dsx_client, "_request", fake_request)
    with pytest.raises(exc):
        await dsx_client.get_layout(base_url=_BASE, timeout_s=1, session_id="s1")


class _Server:
    def __init__(self, handler) -> None:
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.t.start()
        return self.url

    def __exit__(self, *a) -> None:
        self.srv.shutdown()
        self.srv.server_close()


def test_checker_passes_against_the_reference_dummy_server():
    with _Server(dummy.make_handler()) as url:
        rep = checker.run(url, "TW-HQ", "SKU-0001", 5.0)
    assert rep.failed == 0, [r for r in rep.rows if r[0] == "FAIL"]
    assert len(rep.rows) >= 15


def test_checker_reports_not_ready_as_a_failure_of_the_layout_rules():
    with _Server(dummy.make_handler(not_ready=True)) as url:
        rep = checker.run(url, "TW-HQ", "SKU-0001", 5.0)
    assert any(r[0] == "FAIL" and r[1].startswith("2 ") for r in rep.rows)  # 未就緒的原始工作站不能驗收


def _broken(**changes):
    """假 DSX 的壞版本：在回應送出前改掉某些欄位。"""
    base = dummy.make_handler()

    class H(base):  # type: ignore[misc, valid-type]
        def _send(self, status, body=None, **kw):
            if body is not None and "zones" in body and "scene" in body:
                body = {**body, **{k: v for k, v in changes.items() if k != "_delete"}}
                for k in changes.get("_delete", ()):
                    body.pop(k, None)
            if changes.get("_second_delete_500") and self.command == "DELETE" and getattr(self.server, "_deleted", False):
                status = 500
            if self.command == "DELETE":
                self.server._deleted = True  # noqa: SLF001
            super()._send(status, body, **kw)
    return H


@pytest.mark.parametrize("changes", [
    {"_delete": ("ready",)},
    {"zones": [{"code": "A", "type": "storage", "center_cm": {"x": 0, "y": 0, "z": 0}}]},
    {"zones": [{"code": "A", "type": "pick", "center_cm": {"x": 5000, "y": 0, "z": 0}}]},
    {"scene": "not an object"},
    {"mode": "preview"},
], ids=["ready_missing", "bad_zone_type", "coord_too_large", "scene_not_object", "bad_mode"])
def test_checker_catches_a_service_that_breaks_the_contract(changes):
    with _Server(_broken(**changes)) as url:
        rep = checker.run(url, "TW-HQ", "SKU-0001", 5.0)
    assert any(r[0] == "FAIL" and r[1].startswith("2 ") for r in rep.rows), rep.rows


def test_checker_catches_a_non_idempotent_delete():
    with _Server(_broken(_second_delete_500=True)) as url:
        rep = checker.run(url, "TW-HQ", "SKU-0001", 5.0)
    assert any(r[0] == "FAIL" and "DELETE" in r[1] for r in rep.rows)


def test_checker_reports_an_unreachable_service():
    rep = checker.run("http://127.0.0.1:9", "TW-HQ", "SKU-0001", 1.0)
    assert [r[1] for r in rep.rows if r[0] == "FAIL"] == ["連線"]
