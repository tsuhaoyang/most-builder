#!/usr/bin/env python3
"""MOST ↔ DSX 工作站設置契約（v3.1）的自我檢查——DSX 團隊對著自己的服務跑，全部通過就代表 MOST 接得起來。

只用 Python 標準函式庫（MOST 在 3.11 測過）。不會改 DSX 的資料（只開關自己建的 session）。

    python3 check_dsx_contract.py --base http://dsx.internal:8000
    python3 check_dsx_contract.py --base http://dsx.internal:8000 --site TW-HQ --sku SKU-0001 --timeout 5

做的事（對應契約章節）：
  1. 開編輯 session（base=original），回應格式與 embed_url（§3.1）
  2. 取 layout，逐條驗欄位規則（§3.2、§4）、回應時間不超過 MOST 的逾時（預設 5 秒）
  3. 嵌入頁可載入（§1；也檢查會不會因 X-Frame-Options／frame-ancestors 擋住 iframe）
  4. 把取回的 scene 原樣送回開新 session，場景要還原一致（§1 重點規則、〈待 DSX 回覆〉第 4 題）
  5. 鍵順序打亂的 scene 也要能還原（MOST 經 JSONB 保存，不保證位元組相同）
  6. 唯讀 session：mode=view，且 layout 回報 mode=view（§1 第 5 點）
  7. 不存在的 session：GET layout 回 404；DELETE 冪等（§3.2、§3.3）
  8. 刪除後再取 layout 回 404

退出碼：全部通過 0，有失敗 1。
"""
from __future__ import annotations

import argparse
import copy
import http.client
import json
import math
import re
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

ZONE_TYPES = ("pick", "tool", "trash", "fixture")  # 契約 v3.2：沒有組裝區
MAX_TEXT = 200
MAX_ZONES = 200
MAX_OBJECTS = 200
MAX_COORD = 1000.0
MAX_SCENE_BYTES = 1024 * 1024
MAX_BODY_BYTES = 2 * 1024 * 1024
SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,199}")


# ── 契約規則（與 MOST 的接收端一致；MOST 端有測試保證兩邊對同一批範例判斷相同）──────────────────────

class Reject(Exception):
    """這份回應 MOST 會整份拒絕。"""


def _text(v, *, required: bool = False, what: str = "text"):
    if v is None:
        if required:
            raise Reject(f"{what} 必填")
        return None
    s = str(v).strip()
    if "\x00" in s:
        raise Reject(f"{what} 含 NUL")
    if len(s) > MAX_TEXT:
        raise Reject(f"{what} 超過 {MAX_TEXT} 字")
    if not s and required:
        raise Reject(f"{what} 不可為空")
    return s or None


def _coord(v, what: str) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise Reject(f"{what} 不是數字") from None
    if math.isnan(f) or abs(f) > MAX_COORD:
        raise Reject(f"{what} 不是有限數或絕對值超過 {MAX_COORD:g}")
    return f


def _point(v, what: str):
    if not isinstance(v, dict):
        raise Reject(f"{what} 缺漏或不是物件")
    return tuple(_coord(v.get(k), f"{what}.{k}") for k in ("x", "y", "z"))


def _has_nul(v) -> bool:
    if isinstance(v, str):
        return "\x00" in v
    if isinstance(v, dict):
        return any(_has_nul(k) or _has_nul(x) for k, x in v.items())
    if isinstance(v, list):
        return any(_has_nul(x) for x in v)
    return False


def validate_layout(data) -> dict:
    """`GET /api/v1/sessions/{id}/layout` 的回應（已解析的 JSON）。通過回傳摘要；MOST 會拒絕的丟 Reject。
    ready=false 回傳 {"ready": False}（MOST 視為「未就緒」，不是格式錯誤）。"""
    if not isinstance(data, dict):
        raise Reject("回應不是 JSON 物件")
    ready = data.get("ready")
    if not isinstance(ready, bool):
        raise Reject("ready 必填，且必須是布林值（true／false）")
    if not ready:
        return {"ready": False}
    if data.get("mode") not in ("edit", "view"):
        raise Reject("mode 必須是 edit 或 view")
    zones = data.get("zones")
    if not isinstance(zones, list):
        raise Reject("zones 缺漏或不是陣列（沒有區域要回 []）")
    if len(zones) > MAX_ZONES:
        raise Reject(f"zones 超過 {MAX_ZONES} 個")
    codes = []
    for i, z in enumerate(zones):
        if not isinstance(z, dict):
            raise Reject(f"zones[{i}] 不是物件")
        if _text(z.get("type"), required=True, what=f"zones[{i}].type") not in ZONE_TYPES:
            raise Reject(f"zones[{i}].type 必須是 {'／'.join(ZONE_TYPES)}")
        codes.append(_text(z.get("code"), required=True, what=f"zones[{i}].code"))
        _text(z.get("name"), what=f"zones[{i}].name")
        _point(z.get("center_cm"), f"zones[{i}].center_cm")
        objs = z.get("objects") or []
        if not isinstance(objs, list):
            raise Reject(f"zones[{i}].objects 不是陣列")
        if len(objs) > MAX_OBJECTS:
            raise Reject(f"zones[{i}].objects 超過 {MAX_OBJECTS} 個")
        for j, o in enumerate(objs):
            if not isinstance(o, dict):
                raise Reject(f"zones[{i}].objects[{j}] 不是物件")
            _text(o.get("code"), required=True, what=f"zones[{i}].objects[{j}].code")
            _text(o.get("label_zh"), what=f"zones[{i}].objects[{j}].label_zh")
    if len(set(codes)) != len(codes):
        raise Reject("區域 code 在同一場景重複")
    op = data.get("operator")
    if op is not None:
        if not isinstance(op, dict):
            raise Reject("operator 不是物件")
        _point(op.get("body_center_cm"), "operator.body_center_cm")
        _text(op.get("code"), required=True, what="operator.code")
    scene = data.get("scene")
    if not isinstance(scene, dict):
        raise Reject("scene 缺漏或不是 JSON 物件")
    try:
        if _has_nul(scene):
            raise Reject("scene 內有字串含 NUL")
        size = len(json.dumps(scene, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())
    except (ValueError, RecursionError):
        raise Reject("scene 含 NaN／Infinity（JSON 不允許），或巢狀太深") from None
    if size > MAX_SCENE_BYTES:
        raise Reject(f"scene 序列化後 {size} bytes，超過 1 MB")
    return {"ready": True, "mode": data["mode"], "zones": sorted(codes), "has_operator": op is not None, "scene_bytes": size}


def validate_session_response(data, base_url: str) -> str:
    """`POST /api/v1/sessions` 的 200 回應。回傳 session_id。"""
    if not isinstance(data, dict):
        raise Reject("回應不是 JSON 物件")
    sid = data.get("session_id")
    if not isinstance(sid, str) or not SESSION_ID_RE.fullmatch(sid):
        raise Reject("session_id 必須符合 [A-Za-z0-9][A-Za-z0-9._~-]{0,199}（1–200 字，首字英數）")
    url = _text(data.get("embed_url"), required=True, what="embed_url")
    u, b = urlsplit(url), urlsplit(base_url)
    default = {"http": 80, "https": 443}
    if u.scheme not in ("http", "https") or u.username or u.password:
        raise Reject("embed_url 必須是 http(s)，且不含帳密")
    try:
        u_port = u.port
    except ValueError:
        raise Reject("embed_url 的連接埠不是有效數字") from None
    if (u.scheme, (u.hostname or "").lower(), u_port or default[u.scheme]) != (
            b.scheme, (b.hostname or "").lower(), b.port or default.get(b.scheme, 0)):
        raise Reject(f"embed_url 的主機與連接埠必須和 MOST 設定的 DSX 位址相同（{base_url}）")
    return sid


# ── 對真實服務的檢查 ─────────────────────────────────────────────────────────────────────────────────

class Http:
    def __init__(self, base: str, timeout: float) -> None:
        self.base, self.timeout = base.rstrip("/"), timeout

    def call(self, method: str, path: str, body=None):
        """回傳 (狀態碼, 標頭, 本文 bytes, 秒數)。連不到丟 OSError。"""
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
        # 註：urllib 的 timeout 是「每次 socket 操作」，MOST 的是整個呼叫的總時限；總時間由下面量測、由呼叫端比對
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read(MAX_BODY_BYTES + 1)
                return r.status, dict(r.headers), raw, time.monotonic() - t0
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read(MAX_BODY_BYTES + 1), time.monotonic() - t0
        except http.client.HTTPException as e:
            raise OSError(f"HTTP 協定錯誤：{type(e).__name__}") from e


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str]] = []

    def add(self, ok: bool | None, name: str, detail: str = "") -> bool:
        tag = "PASS" if ok else ("WARN" if ok is None else "FAIL")
        self.rows.append((tag, name, detail))
        print(f"[{tag}] {name}{'：' + detail if detail else ''}")
        return bool(ok)

    @property
    def failed(self) -> int:
        return sum(1 for t, *_ in self.rows if t == "FAIL")


def _json(raw: bytes):
    try:
        return json.loads(raw)
    except ValueError:
        return None


def run(base: str, site: str, sku: str, timeout: float) -> Report:
    h, rep = Http(base, timeout), Report()
    created: list[str] = []

    def create(mode: str, scene=None):
        body = {"site_code": site, "sku_code": sku, "mode": mode,
                "base": {"type": "scene", "scene": scene} if scene is not None else {"type": "original"}}
        st, hd, raw, _ = h.call("POST", "/api/v1/sessions", body)
        return st, _json(raw), raw

    def get_layout(sid: str):
        try:
            st, hd, raw, dt = h.call("GET", f"/api/v1/sessions/{sid}/layout")
        except OSError as e:  # 含逾時：MOST 會視為連不到
            rep.add(False, f"GET layout 在 {timeout:g} 秒內回應", str(e))
            return 0, None, timeout, b""
        return st, _json(raw), dt, raw

    try:
        # 1. 開編輯 session
        st, data, raw = create("edit")
        if not rep.add(st == 200, "1 POST /api/v1/sessions（edit、original）回 200", f"HTTP {st}"):
            return rep
        try:
            sid = validate_session_response(data, base)
            rep.add(True, "1 session_id 與 embed_url 格式（§3.1）", sid)
        except Reject as e:
            rep.add(False, "1 session_id 與 embed_url 格式（§3.1）", str(e))
            return rep
        created.append(sid)
        embed = data["embed_url"]

        # 2. layout
        st, ly, dt, raw = get_layout(sid)
        rep.add(st == 200, "2 GET layout 回 200", f"HTTP {st}")
        rep.add(len(raw) <= MAX_BODY_BYTES, "2 回應本文不超過 2 MB", f"{len(raw)} bytes")
        rep.add(dt <= timeout, f"2 回應時間不超過 MOST 的逾時（{timeout:g} 秒）", f"{dt:.2f} 秒")
        summary = None
        try:
            summary = validate_layout(ly)
            rep.add(bool(summary.get("ready")), "2 欄位規則（§3.2、§4）全部符合", json.dumps(summary, ensure_ascii=False))
        except Reject as e:
            rep.add(False, "2 欄位規則（§3.2、§4）全部符合", str(e))
        if summary and summary.get("ready"):
            rep.add(ly["mode"] == "edit", "2 編輯 session 的 mode 是 edit", ly["mode"])
            if not ly["zones"]:
                rep.add(None, "2 這個 SKU 沒有任何區域", "MOST 接受空陣列，但步驟 3 沒東西可歸；驗收請用有區域的 SKU")
            if ly.get("operator") is None:
                rep.add(None, "2 沒有 operator", "MOST 會改用建模政策的預設身體中心（95 cm）；有的話請給")

        # 3. 嵌入頁
        try:
            eu = urlsplit(embed)
            st, hd, raw, dt = h.call("GET", (eu.path or "/") + (f"?{eu.query}" if eu.query else ""))
            rep.add(st == 200, "3 embed_url 可載入", f"HTTP {st}")
            xfo = {k.lower(): v for k, v in hd.items()}.get("x-frame-options", "")
            csp = {k.lower(): v for k, v in hd.items()}.get("content-security-policy", "")
            blocked = bool(xfo) or "frame-ancestors" in csp
            rep.add(None if blocked else True, "3 沒有擋住 iframe 嵌入的標頭",
                    f"X-Frame-Options={xfo or '—'}；CSP={'有 frame-ancestors' if 'frame-ancestors' in csp else '—'}"
                    + ("（請確認允許 MOST 的網域；MOST 的 iframe 是 sandbox=allow-scripts allow-same-origin）" if blocked else ""))
        except OSError as e:
            rep.add(False, "3 embed_url 可載入", str(e))

        # 4. 還原一致
        if summary and summary.get("ready"):
            scene = ly["scene"]
            st, d2, _ = create("edit", scene)
            if rep.add(st == 200, "4 以取回的 scene 開新編輯 session（base=scene）", f"HTTP {st}"):
                try:
                    sid2 = validate_session_response(d2, base)
                    created.append(sid2)
                    st2, ly2, _, _ = get_layout(sid2)
                    s2 = validate_layout(ly2) if st2 == 200 else None
                    same = bool(s2 and s2.get("zones") == summary["zones"] and s2.get("has_operator") == summary["has_operator"])
                    rep.add(same, "4 還原後區域與作業員一致", "" if same else f"原 {summary['zones']} → 還原 {s2}")
                    if st2 == 200 and isinstance(ly2, dict) and ly2.get("ready"):
                        centers = {z["code"]: z["center_cm"] for z in ly["zones"]}
                        centers2 = {z["code"]: z["center_cm"] for z in ly2["zones"]}
                        rep.add(centers == centers2, "4 還原後各區域中心座標一致")
                except Reject as e:
                    rep.add(False, "4 還原後的回應格式", str(e))

            # 5. 鍵順序打亂
            def shuffle(v):
                if isinstance(v, dict):
                    return {k: shuffle(v[k]) for k in sorted(v, reverse=True)}
                if isinstance(v, list):
                    return [shuffle(x) for x in v]
                return v
            st, d3, _ = create("edit", shuffle(copy.deepcopy(scene)))
            ok = st == 200
            if ok:
                try:
                    sid3 = validate_session_response(d3, base)
                    created.append(sid3)
                    st3, ly3, _, _ = get_layout(sid3)
                    s3 = validate_layout(ly3) if st3 == 200 else None
                    ok = bool(s3 and s3.get("zones") == summary["zones"])
                except Reject:
                    ok = False
            rep.add(ok, "5 鍵順序不同的 scene 也能還原（MOST 不保證位元組相同）", f"HTTP {st}")

            # 6. 唯讀
            st, d4, _ = create("view", scene)
            if rep.add(st == 200, "6 mode=view、base=scene 開唯讀 session", f"HTTP {st}"):
                try:
                    sid4 = validate_session_response(d4, base)
                    created.append(sid4)
                    st4, ly4, _, _ = get_layout(sid4)
                    rep.add(st4 == 200 and isinstance(ly4, dict) and ly4.get("mode") == "view",
                            "6 唯讀 session 的 layout 回報 mode=view（MOST 據此拒絕把它存成新版本）",
                            str(ly4.get("mode") if isinstance(ly4, dict) else st4))
                except Reject as e:
                    rep.add(False, "6 唯讀 session 回應格式", str(e))

        # 7. 不存在的 session、DELETE 冪等
        st, _, _, _ = h.call("GET", "/api/v1/sessions/no-such-session-0001/layout")
        rep.add(st == 404, "7 不存在的 session：GET layout 回 404", f"HTTP {st}")
        st, _, _, _ = h.call("DELETE", "/api/v1/sessions/no-such-session-0001")
        rep.add(st in (200, 204), "7 DELETE 不存在的 session 回 200 或 204（契約要求冪等；MOST 自己也容忍 404）", f"HTTP {st}")

        # 8. 刪除
        st1, _, _, _ = h.call("DELETE", f"/api/v1/sessions/{sid}")
        st2, _, _, _ = h.call("DELETE", f"/api/v1/sessions/{sid}")
        rep.add(st1 in (200, 204) and st2 in (200, 204), "8 DELETE 兩次都成功（冪等）", f"{st1}、{st2}")
        created.remove(sid)
        st, _, _, _ = h.call("GET", f"/api/v1/sessions/{sid}/layout")
        rep.add(st == 404, "8 刪除後 GET layout 回 404", f"HTTP {st}")
    except OSError as e:
        rep.add(False, "連線", f"連不到 DSX：{e}")
    finally:
        for s in created:  # 收拾自己開的 session
            try:
                h.call("DELETE", f"/api/v1/sessions/{s}")
            except OSError:
                pass
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description="MOST ↔ DSX 工作站設置契約自我檢查")
    ap.add_argument("--base", required=True, help="DSX 位址（和 MOST 設定的 DDM_DSX_API_BASE_URL 一樣），例 http://dsx.internal:8000")
    ap.add_argument("--site", default="TW-HQ")
    ap.add_argument("--sku", default="SKU-0001")
    ap.add_argument("--timeout", type=float, default=5.0, help="MOST 對 DSX 的逾時秒數（預設 5）")
    a = ap.parse_args()
    rep = run(a.base, a.site, a.sku, a.timeout)
    n = len(rep.rows)
    print(f"\n{n - rep.failed}/{n} 通過（WARN 不算失敗，請自行確認）" + ("" if not rep.failed else f"；{rep.failed} 項失敗"))
    return 1 if rep.failed else 0


if __name__ == "__main__":
    sys.exit(main())
