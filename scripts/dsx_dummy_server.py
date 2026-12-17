"""DSX 假服務（只供開發與流程整理用；DSX 開不起來時代替它）。

照 `docs/architecture/dsx-station-layout-contract.md`（v3）的三支 session 端點回資料，並提供一個簡單的嵌入頁，
讓人能在畫面上「調整」場景（移動、新增、刪除區域，移動作業員），驗收版本制流程：

- `POST   /api/v1/sessions`                 開 session（`base` 是 original 或 MOST 存的 scene；mode=view 時唯讀）
- `GET    /api/v1/sessions/{id}/layout`     回目前的區域、作業員、scene
- `DELETE /api/v1/sessions/{id}`            關閉（冪等）
- `GET    /embed/{id}`                      嵌入頁（MOST 的 iframe 載入它，sandbox="allow-scripts allow-same-origin"；這頁只用 fetch、不用 form）

座標是公分，原點＝作業員站位。座標是虛構的，結果只能驗證流程，不能當工時依據；只准綁 127.0.0.1 或 172.17.0.1。
scene 在這裡就是 `{"dummy_scene": 1, "zones": [...], "operator": {...}}`（MOST 原樣保存、原樣送回，所以還原得回來）。
session 只存在記憶體，重啟就沒了；不做逾時。只用標準函式庫，不需要安裝套件。

    python3 scripts/dsx_dummy_server.py --host 172.17.0.1 --port 8023
    DDM_DSX_INTEGRATION_ENABLED=true
    DDM_DSX_API_BASE_URL=http://172.17.0.1:8023

`--not-ready` 讓 `GET layout` 回 `ready=false`（測「DSX 場景未就緒」）。
"""
from __future__ import annotations

import argparse
import copy
import html
import json
import re
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

# DSX 的「原始工作站」：作業員站在原點，桌面高約 90 cm。類型固定五種 pick／assembly／tool／trash／fixture
ORIGINAL_ZONES: list[dict] = [
    {"code": "Z-PICK-1", "name": "拿料區（右）", "type": "pick", "center_cm": {"x": 35, "y": 25, "z": 92}},
    {"code": "Z-PICK-2", "name": "拿料區（左）", "type": "pick", "center_cm": {"x": -40, "y": 30, "z": 92}},
    {"code": "Z-ASSY-1", "name": "組裝區", "type": "assembly", "center_cm": {"x": 0, "y": 40, "z": 93}},
    {"code": "Z-TOOL-1", "name": "工具區", "type": "tool", "center_cm": {"x": 45, "y": 10, "z": 100}},
    {"code": "Z-TRASH-1", "name": "垃圾桶", "type": "trash", "center_cm": {"x": -60, "y": -10, "z": 40}},
    {"code": "Z-FIX-1", "name": "治具區", "type": "fixture", "center_cm": {"x": 0, "y": 45, "z": 95}},
]
# 區域裡放的物件（盡力而為：DSX 沒有所有物件的 3D 模型）
ORIGINAL_OBJECTS: dict[str, list[dict]] = {
    "Z-PICK-1": [{"code": "screw", "label_zh": "螺絲盒"}],
    "Z-TOOL-1": [{"code": "driver", "label_zh": "電動起子"}],
}
ORIGINAL_OPERATOR = {"code": "OP-1", "body_center_cm": {"x": 0, "y": 0, "z": 95}}
ZONE_TYPES = ("pick", "assembly", "tool", "trash", "fixture")
MAX_BODY = 2 * 1024 * 1024
MAX_SESSIONS = 100
# 契約的 session_id 規則（§3.1）；不存在的 id 也要照契約回應（GET 404、DELETE 冪等成功）
SID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,199}")


def original_scene() -> dict:
    zones = copy.deepcopy(ORIGINAL_ZONES)
    for z in zones:
        z["objects"] = copy.deepcopy(ORIGINAL_OBJECTS.get(z["code"], []))
    return {"dummy_scene": 1, "zones": zones, "operator": copy.deepcopy(ORIGINAL_OPERATOR)}


def valid_scene(scene: object) -> bool:
    return (isinstance(scene, dict) and scene.get("dummy_scene") == 1 and isinstance(scene.get("zones"), list)
            and isinstance(scene.get("operator"), dict))


PAGE = """<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>DSX 假場景</title>
<style>body{{font:14px sans-serif;margin:12px}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:3px 8px}}
.ro{{color:#a60}}button{{margin:1px}}</style>
<h3>DSX 假場景（{mode_label}）<small>{sid}</small></h3>
<p>作業員身體中心：({ox}, {oy}, {oz}) cm（原點＝作業員站位）　{op_buttons}</p>
<table><tr><th>編號</th><th>名稱</th><th>類型</th><th>中心 (x, y, z) cm</th><th>物件</th><th></th></tr>{rows}</table>
<p>{add_button}</p>
<script>
async function act(a){{
  const r = await fetch('/embed/{sid}/act', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify(a)}});
  if (!r.ok) alert('失敗：' + r.status);
  location.reload();
}}
</script></html>"""


class Store:
    def __init__(self) -> None:
        self.sessions: dict[str, dict] = {}


def make_handler(not_ready: bool = False) -> type[BaseHTTPRequestHandler]:
    store = Store()

    class Handler(BaseHTTPRequestHandler):
        server_version = "dsx-dummy/2"
        timeout = 10  # 慢速或卡住的連線不佔住執行緒

        def _send(self, status: int, body: dict | None = None, *, raw: bytes | None = None,
                  ctype: str = "application/json; charset=utf-8") -> None:
            data = raw if raw is not None else (json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b"")
            self.send_response(status)
            if data:
                self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict | None:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return None
            if not 0 <= length <= MAX_BODY:
                return None
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return None
            return data if isinstance(data, dict) else None

        def _sid(self, path: str, pattern: str) -> str | None:
            m = re.fullmatch(pattern, path)
            return m.group(1) if m and SID_RE.fullmatch(m.group(1)) else None

        # ── 端點 ──
        def do_POST(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            if path == "/api/v1/sessions":
                return self._create()
            sid = self._sid(path, r"/embed/([^/]+)/act")
            if sid:
                return self._act(sid)
            return self._send(404, {"detail": "not found"})

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            sid = self._sid(path, r"/api/v1/sessions/([^/]+)/layout")
            if sid:
                s = store.sessions.get(sid)
                if s is None:
                    return self._send(404, {"detail": "unknown session"})
                if not_ready:
                    return self._send(200, {"mode": s["mode"], "ready": False})
                scene = s["scene"]
                return self._send(200, {"mode": s["mode"], "ready": True, "operator": scene["operator"],
                                        "zones": scene["zones"], "scene": scene})
            sid = self._sid(path, r"/embed/([^/]+)")
            if sid:
                return self._embed(sid)
            return self._send(404, {"detail": "not found"})

        def do_DELETE(self) -> None:  # noqa: N802
            sid = self._sid(urlsplit(self.path).path, r"/api/v1/sessions/([^/]+)")
            if sid is None:
                return self._send(404, {"detail": "not found"})
            store.sessions.pop(sid, None)  # 冪等
            return self._send(204)

        def _create(self) -> None:
            body = self._body()
            if body is None or body.get("mode") not in ("edit", "view") or not isinstance(body.get("base"), dict):
                return self._send(400, {"detail": "bad request"})
            base = body["base"]
            if base.get("type") == "original":
                scene = original_scene()
            elif base.get("type") == "scene" and valid_scene(base.get("scene")):
                scene = copy.deepcopy(base["scene"])
            else:
                return self._send(400, {"detail": "bad base"})
            if len(store.sessions) >= MAX_SESSIONS:
                store.sessions.pop(next(iter(store.sessions)))
            sid = str(uuid.uuid4())
            store.sessions[sid] = {"mode": body["mode"], "scene": scene,
                                   "site_code": str(body.get("site_code")), "sku_code": str(body.get("sku_code"))}
            host = self.headers.get("Host") or f"{self.server.server_address[0]}:{self.server.server_address[1]}"
            return self._send(200, {"session_id": sid, "embed_url": f"http://{host}/embed/{sid}"})

        def _act(self, sid: str) -> None:
            s = store.sessions.get(sid)
            body = self._body()
            if s is None or body is None:
                return self._send(404, {"detail": "unknown session"})
            if s["mode"] != "edit":
                return self._send(403, {"detail": "read-only session"})
            scene, a, code = s["scene"], body.get("action"), str(body.get("code") or "")
            zones = scene["zones"]
            zone = next((z for z in zones if z["code"] == code), None)
            if a == "move" and zone:
                for axis, d in (("x", body.get("dx", 0)), ("y", body.get("dy", 0))):
                    zone["center_cm"][axis] = round(float(zone["center_cm"][axis]) + float(d), 2)
            elif a == "remove" and zone:
                zones.remove(zone)
            elif a == "add":
                n = len(zones) + 1
                while any(z["code"] == f"Z-NEW-{n}" for z in zones):
                    n += 1
                zones.append({"code": f"Z-NEW-{n}", "name": f"新區域 {n}", "type": body.get("type") or "pick",
                              "center_cm": {"x": 10.0 * n, "y": 30.0, "z": 90.0}, "objects": []})
            elif a == "operator":
                c = scene["operator"]["body_center_cm"]
                c["z"] = round(float(c["z"]) + float(body.get("dz", 0)), 2)
            else:
                return self._send(400, {"detail": "bad action"})
            return self._send(200, {"ok": True})

        def _embed(self, sid: str) -> None:
            s = store.sessions.get(sid)
            if s is None:
                return self._send(404, {"detail": "unknown session"})
            edit = s["mode"] == "edit"
            e = html.escape
            rows = []
            for z in s["scene"]["zones"]:
                c = z["center_cm"]
                objs = "、".join(e(o["label_zh"]) for o in z.get("objects") or [])
                btns = ""
                if edit:
                    btns = (f'<button onclick="act({{action:\'move\',code:\'{e(z["code"])}\',dx:10,dy:0}})">+10 x</button>'
                            f'<button onclick="act({{action:\'remove\',code:\'{e(z["code"])}\'}})">刪除</button>')
                rows.append(f"<tr><td>{e(z['code'])}</td><td>{e(z['name'])}</td><td>{e(z['type'])}</td>"
                            f"<td>({c['x']}, {c['y']}, {c['z']})</td><td>{objs}</td><td>{btns}</td></tr>")
            oc = s["scene"]["operator"]["body_center_cm"]
            op_buttons = ('<button onclick="act({action:\'operator\',dz:5})">身體中心 +5 z</button>' if edit else "")
            add_button = '<button onclick="act({action:\'add\'})">新增區域</button>' if edit else ""
            page = PAGE.format(
                mode_label=("調整中" if edit else '<span class="ro">唯讀：檢視歷史設置</span>'), sid=e(sid),
                ox=oc["x"], oy=oc["y"], oz=oc["z"], op_buttons=op_buttons, rows="".join(rows), add_button=add_button)
            return self._send(200, raw=page.encode("utf-8"), ctype="text/html; charset=utf-8")

        def log_message(self, fmt: str, *args) -> None:  # 安靜：只印一行請求
            print(f"dsx-dummy {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description="DSX 假服務（開發用）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8023)
    ap.add_argument("--not-ready", action="store_true", help="GET layout 回 ready=false")
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "172.17.0.1"):
        # 假座標若被別的環境指到會進工時：只綁本機或 docker0
        sys.exit(f"refusing to bind {args.host}: use 127.0.0.1 or 172.17.0.1 (dev only)")
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(args.not_ready))
    print(f"dsx-dummy listening on http://{args.host}:{args.port}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
