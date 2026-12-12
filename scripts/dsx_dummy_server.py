"""DSX 假服務（只供開發與流程整理用；DSX 開不起來時代替它）。

照 MOST 的 `services/v2/dsx_client.py` 用到的兩支端點回固定資料：

- `GET  /api/v1/placements`  這些物件的站內座標（公分，原點＝作業員站位，Z 朝上），另附區域與作業員身體中心
                             （ADR-041 §3.5 的暫行格式，待真 DSX 確認：`zones[{code,name,type,center_cm}]`、
                             `operator{code,body_center_cm}`）
- `POST /api/v1/distance`    兩個物件中心的直線距離（a3 單筆查詢）

不改任何正式程式；MOST 只要把 `DDM_DSX_API_BASE_URL` 指過來：

    python3 scripts/dsx_dummy_server.py --host 127.0.0.1 --port 8023
    # MOST 跑在 docker 裡時，綁 docker0（容器連得到、不對外）：
    python3 scripts/dsx_dummy_server.py --host 172.17.0.1 --port 8023

    DDM_DSX_INTEGRATION_ENABLED=true
    DDM_DSX_API_BASE_URL=http://127.0.0.1:8023   # 或 http://172.17.0.1:8023

`--revision N` 改擺放版本（測「重新同步後版本不同」的提示）；`--station ID` 改站別；
`--drop-zone CODE` 讓某個區域這次不出現（測「DSX 已無」，可重複給）。
座標是虛構的，結果只能驗證流程，不能當工時依據；只准綁 127.0.0.1 或 172.17.0.1。
只回 `station_local_cm`（不測 `anchor_cm` 分支）。只用標準函式庫，不需要安裝套件。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

# 一個標準工作站：作業員站在原點，桌面高約 90 cm
OBJECTS: list[dict] = [
    {"id": "bin-screw", "label_zh": "螺絲盒", "point": (35, 25, 92)},
    {"id": "bin-dimm", "label_zh": "DIMM 材料盒", "point": (-40, 30, 92)},
    {"id": "fixture", "label_zh": "壓合治具", "point": (0, 45, 95)},
    {"id": "board", "label_zh": "主板", "point": (0, 40, 93)},
    {"id": "screwdriver", "label_zh": "電動起子", "point": (45, 10, 100)},
    {"id": "trash", "label_zh": "垃圾桶", "point": (-60, -10, 40)},
    {"id": "rack", "label_zh": "料架", "point": (-120, 60, 110)},
]
# 區域（ADR-041 §3.5）：類型固定五種 pick／assembly／tool／trash／fixture
ZONES: list[dict] = [
    {"code": "Z-PICK-1", "name": "拿料區（右）", "type": "pick", "point": (35, 25, 92)},
    {"code": "Z-PICK-2", "name": "拿料區（左）", "type": "pick", "point": (-40, 30, 92)},
    {"code": "Z-ASSY-1", "name": "組裝區", "type": "assembly", "point": (0, 40, 93)},
    {"code": "Z-TOOL-1", "name": "工具區", "type": "tool", "point": (45, 10, 100)},
    {"code": "Z-TRASH-1", "name": "垃圾桶", "type": "trash", "point": (-60, -10, 40)},
    {"code": "Z-FIX-1", "name": "治具區", "type": "fixture", "point": (0, 45, 95)},
    {"code": "Z-PICK-3", "name": "料架", "type": "pick", "point": (-120, 60, 110)},
]
# 作業員：站位在原點，身體中心離地 95 cm（與建模政策 ADR-040 的預設一致）
OPERATOR = {"code": "OP-1", "point": (0, 0, 95)}
MAX_BODY = 4096


def make_handler(station_id: str, revision: int, drop_zones: frozenset[str] = frozenset()) -> type[BaseHTTPRequestHandler]:
    by_id = {o["id"]: o for o in OBJECTS}

    class Handler(BaseHTTPRequestHandler):
        server_version = "dsx-dummy/1"
        timeout = 10  # 慢速或卡住的連線不佔住執行緒

        def _send(self, status: int, body: dict) -> None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            path = urlsplit(self.path).path
            # 回應都帶 dummy 標記；站別預設 ST-DUMMY-01，畫面上的同步紀錄看得出是假資料
            if path == "/api/v1/placements":
                return self._send(200, {
                    "dummy": True, "ready": True, "station_id": station_id, "placement_revision": revision,
                    "placements": [
                        {"object_id": o["id"], "station_local_cm": dict(zip("xyz", o["point"], strict=True))}
                        for o in OBJECTS
                    ],
                    "zones": [
                        {"code": z["code"], "name": z["name"], "type": z["type"],
                         "center_cm": dict(zip("xyz", z["point"], strict=True))}
                        for z in ZONES if z["code"] not in drop_zones
                    ],
                    "operator": {"code": OPERATOR["code"], "body_center_cm": dict(zip("xyz", OPERATOR["point"], strict=True))},
                })
            return self._send(404, {"detail": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if urlsplit(self.path).path != "/api/v1/distance":
                return self._send(404, {"detail": "not found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self._send(400, {"detail": "bad Content-Length"})
            if not 0 <= length <= MAX_BODY:
                return self._send(413, {"detail": "body too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                a, b = by_id[body["from_id"]]["point"], by_id[body["to_id"]]["point"]
            except (ValueError, KeyError, TypeError):
                return self._send(404, {"detail": "unknown object"})
            horizontal = math.hypot(a[0] - b[0], a[1] - b[1])
            vertical = abs(a[2] - b[2])
            return self._send(200, {
                "distance_cm": round(math.hypot(horizontal, vertical), 1),
                "horizontal_cm": round(horizontal, 1), "vertical_cm": round(vertical, 1),
                "provisional": True, "measure_from_mode": "center", "warnings": ["dsx_dummy"],
            })

        def log_message(self, fmt: str, *args) -> None:  # 安靜：只印一行請求
            print(f"dsx-dummy {self.command} {self.path} -> {args[1] if len(args) > 1 else ''}")

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description="DSX 假服務（開發用）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8023)
    ap.add_argument("--station", default="ST-DUMMY-01")
    ap.add_argument("--revision", type=int, default=1)
    ap.add_argument("--drop-zone", action="append", default=[], help="這次不回這個區域編號（可重複）")
    args = ap.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "172.17.0.1"):
        # 假座標若被別的環境指到會進工時：只綁本機或 docker0
        sys.exit(f"refusing to bind {args.host}: use 127.0.0.1 or 172.17.0.1 (dev only)")
    srv = ThreadingHTTPServer((args.host, args.port), make_handler(args.station, args.revision, frozenset(args.drop_zone)))
    print(f"dsx-dummy listening on http://{args.host}:{args.port} (station {args.station}, revision {args.revision})")
    srv.serve_forever()


if __name__ == "__main__":
    main()
