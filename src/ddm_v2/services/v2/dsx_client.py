"""DSX data-service client——a3 距離查詢（DSX 整合 API 契約 v2 §3.1；ADR-031 I1／I4／I5）。

呼叫 `POST {base_url}/api/v1/distance {from_id, to_id}`（DSX 物件 id，非 vocab UUID）。
**不用** `/sentence/resolve`——那支連 a0/a6 一起算，MVP 只做 a3（見契約 §0.2）。

I1：本模組不得計算 TMU／band index，也不得為了顯示方便先幫忙分帶或四捨五入——
`DsxDistanceResult.raw` 原樣保留 DSX 回應，供上層原封不動存進 `wi_row_dsx_suggestions.dsx_response`。

I5：連線失敗／逾時（`DsxUnreachable`）與「查無此物件」（`DsxObjectNotFound`）是兩種不同的
異常型別，呼叫端不得把兩者混在一起回報，否則使用者無法分辨是服務連不上還是這個物件組合
真的沒有 3D 資料。

⚠️ 總時限：`httpx.AsyncClient(timeout=timeout_s)` 的 `timeout_s` 是**單次操作**逾時
（connect/read/write/pool 各自計時，不是總時限）——伺服器只要在每個時間窗內送一點資料，
理論上可以讓單一請求無限期佔住呼叫端的 DB session（`dsx_service.get_a3_distance` 呼叫本函式
時 session 仍 checkout 著）。外面再包一層 `asyncio.timeout(timeout_s)` 當總時限硬上限，
逾時一律視同連線失敗（`DsxUnreachable`），不管 httpx 內部是卡在哪個階段。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from ddm_v2.models.v2.zone import ZONE_TYPES

logger = logging.getLogger(__name__)


def _make_client(timeout_s: float) -> httpx.AsyncClient:
    """建立 httpx client。測試替換成接假 DSX（ASGI app）的 client；正式路徑不帶 transport。"""
    return httpx.AsyncClient(timeout=timeout_s)


class DsxUnreachable(Exception):
    """DSX data-service 連線失敗、逾時，或回報非預期的服務錯誤（非 404/409）。"""


class DsxObjectNotFound(Exception):
    """DSX 回報查無此物件座標。

    涵蓋兩種 DSX 端狀態，本模組刻意合併為同一個例外（詳見模組內 `query_distance`
    docstring 的 ⚠ 說明）：
    - HTTP 404：`from_id`／`to_id` 任一在該場景沒有已知座標。
    - HTTP 409：場景座標尚未就緒（3D Kit 還沒回報 placements）。
    """


@dataclass(frozen=True)
class DsxDistanceResult:
    """對應 DSX `DistanceResult`（schema.py）。`raw` 是 DSX 回應原樣，未經任何轉換。

    `horizontal_cm`／`vertical_cm`：DSX 回應本來就有的水平／垂直分量（ASlot 架構上
    `reach_cm`／`foot_cm` 可同時有值，見 `_a_tmu` 取 max 而非互斥）。本模組只原樣多傳
    一份，**不**在這裡判斷該填哪個欄位——那是 ADR-031 P1 未定案的範圍。DSX 若未提供
    （舊版 DSX 或這組物件沒有分量資料）則為 `None`，不得假設一定存在。
    """

    distance_cm: float
    provisional: bool
    measure_from_mode: str
    warnings: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    horizontal_cm: float | None = None
    vertical_cm: float | None = None


async def query_distance(
    *, base_url: str, from_id: str, to_id: str, timeout_s: float
) -> DsxDistanceResult:
    """查詢 DSX 兩物件間的直線距離。

    ⚠️ 契約落差（2026-08-24 對照 DSX 原始碼 `app.py::distance` 發現，DSX 整合 API 契約
    草案 v2 §3.1 的 `reason` 枚舉只有三種，未涵蓋這個狀態）：DSX 對「場景座標尚未就緒」
    回 HTTP 409（`STORE.placements_ready()` 為 false），語意上不是「查無此物件」而是
    「服務還沒準備好」。契約沒有第四種 reason 可用，這裡先併入 `DsxObjectNotFound`
    （對 IE 而言效果相近：這個組合現在算不出建議值），但用 WARNING log 保留原始
    status code，不在伺服器端也靜默混淆——這是本函式能做到的最大誠實度，是否要在
    契約加第四個 reason（例如 `dsx_not_ready`）留給下一輪決定。
    """
    url = f"{base_url.rstrip('/')}/api/v1/distance"
    try:
        async with asyncio.timeout(timeout_s):
            async with _make_client(timeout_s) as client:
                resp = await client.post(url, json={"from_id": from_id, "to_id": to_id})
    except httpx.TransportError as exc:
        # TransportError 涵蓋連線失敗（ConnectError/NetworkError）與逾時（TimeoutException
        # 是 TransportError 的子類）——兩者對呼叫端的意義相同：問不到、不是「查無此物件」。
        raise DsxUnreachable(f"DSX data-service 連線失敗或逾時：{exc}") from exc
    except TimeoutError as exc:
        # asyncio.timeout 的總時限——httpx 逐段計時都沒超標，但總耗時超過 timeout_s
        # （例如伺服器分段慢速回應，每段都小於單次操作逾時）。
        raise DsxUnreachable(f"DSX data-service 總時限逾時（{timeout_s}s）：{exc}") from exc

    if resp.status_code == 404:
        raise DsxObjectNotFound(f"DSX 查無此物件座標（HTTP 404）：{resp.text}")
    if resp.status_code == 409:
        logger.warning(
            "DSX 場景座標尚未就緒（HTTP 409，from_id=%s to_id=%s）：%s", from_id, to_id, resp.text
        )
        raise DsxObjectNotFound(f"DSX 場景座標尚未就緒（HTTP 409）：{resp.text}")
    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise DsxUnreachable(
            f"DSX data-service 回報非預期錯誤（HTTP {resp.status_code}）：{resp.text}"
        ) from exc

    data = resp.json()
    return DsxDistanceResult(
        distance_cm=float(data["distance_cm"]),
        provisional=bool(data.get("provisional", True)),
        measure_from_mode=str(data.get("measure_from_mode", "")),
        warnings=list(data.get("warnings") or []),
        raw=data,
        horizontal_cm=_safe_component_float(data.get("horizontal_cm"), field="horizontal_cm"),
        vertical_cm=_safe_component_float(data.get("vertical_cm"), field="vertical_cm"),
    )


def _safe_component_float(value: Any, *, field: str) -> float | None:
    """`horizontal_cm`／`vertical_cm` 是附屬參考欄位，不是查詢成功與否的判準。

    `distance_cm` 轉換失敗要嚴格拋錯（見上方 `float(data["distance_cm"])`）——那是必要
    欄位。這兩個分量欄位若格式異常（非數字字串、None 以外的怪值），不該讓整筆原本能
    成功的查詢被 `dsx_service` 的 except 區塊接住、誤判為 `dsx_unreachable`。轉不動就當
    沒給，記一行 WARNING 供除錯，不往外拋。
    """
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        logger.warning("DSX 回應的 %s 無法轉換為數字，視同未提供：%r", field, value)
        return None


# ════════ ADR-041 §3.5 修訂：工作站設置 session（契約：docs/architecture/dsx-station-layout-contract.md）════════
#
# MOST 請 DSX 開一個編輯或唯讀的 session（`POST /api/v1/sessions`），使用者在嵌入的 DSX 畫面調整，MOST 再用
# `GET /api/v1/sessions/{id}/layout` 把區域、作業員位置與 DSX 自己的完整場景 `scene` 拉回來存成版本。
# DSX 沒有認證，回應當不可信輸入：本文位元組、筆數、字串長度、座標範圍都有上限；任一欄位不符就整份拒絕（不截斷、
# 不略過）——略過的區域會被誤判成「新版本沒有這個區域」。`scene` 原樣保存，不解讀。

class DsxNotReady(Exception):
    """DSX 場景還沒就緒（3D 場景還沒載入）。與「連不到」分開回報。"""


class DsxSessionNotFound(Exception):
    """DSX 回報 session 不存在或已逾時（HTTP 404）。"""


MAX_DSX_BODY_BYTES = 2 * 1024 * 1024
MAX_DSX_TEXT = 200
MAX_ZONES = 200
MAX_OBJECTS_PER_ZONE = 200
# 站內座標的合理範圍（公分）：一個工作站不會超過 ±10 公尺；也遠在 Numeric(10,2) 之內
MAX_ABS_COORD_CM = 1000.0
# scene 序列化後的上限（與 DB CHECK、契約 §4 一致）
MAX_SCENE_BYTES = 1024 * 1024
# session_id 會拼進 URL 路徑：第一個字元必須是英數（擋 `.`／`..`），全串 fullmatch（`$` 會放行結尾換行）
SESSION_ID_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._~-]{0,199}"
SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)


def valid_session_id(v: object) -> bool:
    return isinstance(v, str) and SESSION_ID_RE.fullmatch(v) is not None

_PARSE_ERRORS = (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError)


@dataclass(frozen=True)
class DsxZone:
    """DSX 的一個區域。座標：公分，原點＝作業員站位。"""

    code: str
    name: str
    type: str  # pick｜assembly｜tool｜trash｜fixture
    x: float
    y: float
    z: float
    # DSX 列出的、放在這個區域的物件（盡力而為；沒 3D 模型的物件不會出現）
    objects: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class DsxOperator:
    """作業員：DSX 編號與身體中心座標。"""

    code: str
    x: float
    y: float
    z: float


@dataclass(frozen=True)
class DsxSession:
    session_id: str
    embed_url: str


@dataclass(frozen=True)
class DsxLayout:
    mode: str  # edit｜view
    operator: DsxOperator | None
    zones: list[DsxZone]
    scene: dict[str, Any]
    scene_bytes: int


async def _request(method: str, base_url: str, path: str, timeout_s: float, *, body: Any = None) -> tuple[int, bytes]:
    """送出請求並讀本文，超過 `MAX_DSX_BODY_BYTES` 就中止（不整個讀進記憶體）。"""
    url = f"{base_url.rstrip('/')}{path}"
    try:
        async with asyncio.timeout(timeout_s):
            async with _make_client(timeout_s) as client:
                async with client.stream(method, url, json=body) as resp:
                    chunks: list[bytes] = []
                    size = 0
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > MAX_DSX_BODY_BYTES:
                            raise DsxUnreachable(f"DSX 回應超過 {MAX_DSX_BODY_BYTES} bytes")
                        chunks.append(chunk)
                    return resp.status_code, b"".join(chunks)
    except httpx.TransportError as exc:
        raise DsxUnreachable(f"DSX data-service 連線失敗或逾時：{type(exc).__name__}") from exc
    except TimeoutError as exc:
        raise DsxUnreachable(f"DSX data-service 總時限逾時（{timeout_s}s）") from exc


def _text(v: Any) -> str | None:
    """選填字串：沒給或全空白視同沒給；給了但過長、含 NUL（資料庫不收）→ 整份拒絕（不默默改成別的值）。"""
    if v is None:
        return None
    s = str(v).strip()
    if "\x00" in s:
        raise ValueError("NUL in text")
    if len(s) > MAX_DSX_TEXT:
        raise ValueError("oversized text")
    return s or None


def _req_text(v: Any) -> str:
    s = _text(v)
    if s is None:
        raise ValueError("missing text")
    return s


def _has_nul(v: Any) -> bool:
    """scene 整份要存進 jsonb：任何字串（含鍵）有 NUL 資料庫都會拒收，所以先擋。"""
    if isinstance(v, str):
        return "\x00" in v
    if isinstance(v, dict):
        return any(_has_nul(k) or _has_nul(x) for k, x in v.items())
    if isinstance(v, list):
        return any(_has_nul(x) for x in v)
    return False


def _coord(v: Any) -> float:
    f = float(v)
    if f != f or abs(f) > MAX_ABS_COORD_CM:
        raise ValueError("coordinate out of range")
    return f


def _point(v: Any) -> tuple[float, float, float]:
    return _coord(v["x"]), _coord(v["y"]), _coord(v["z"])


def _list(v: Any, cap: int) -> list:
    if not isinstance(v, list):
        raise TypeError("expected a list")
    if len(v) > cap:
        raise ValueError(f"more than {cap} items")
    return v


def _zone(z: Any) -> DsxZone:
    t = _req_text(z.get("type"))
    if t not in ZONE_TYPES:
        raise ValueError("unknown zone type")
    code = _req_text(z.get("code"))
    x, y, zz = _point(z["center_cm"])
    objs = [{"code": _req_text(o.get("code")), "label_zh": _text(o.get("label_zh")) or _req_text(o.get("code"))}
            for o in _list(z.get("objects") or [], MAX_OBJECTS_PER_ZONE)]
    return DsxZone(code=code, name=_text(z.get("name")) or code, type=t, x=x, y=y, z=zz, objects=objs)


def scene_size(scene: Any) -> int:
    """scene 序列化後的位元組數（緊湊 JSON，UTF-8）。"""
    return len(json.dumps(scene, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode())


def _same_origin(url: str, base_url: str) -> bool:
    u, b = urlsplit(url), urlsplit(base_url)
    if u.scheme not in ("http", "https") or u.username or u.password:
        return False
    default = {"http": 80, "https": 443}
    return (u.scheme, (u.hostname or "").lower(), u.port or default[u.scheme]) == (
        b.scheme, (b.hostname or "").lower(), b.port or default.get(b.scheme, 0))


def _json_object(body: bytes) -> dict[str, Any]:
    data = json.loads(body)
    if not isinstance(data, dict):
        raise TypeError("expected a JSON object")
    return data


async def create_session(
    *, base_url: str, timeout_s: float, site_code: str, sku_code: str, mode: str, scene: dict[str, Any] | None,
) -> DsxSession:
    """`POST /api/v1/sessions`。`scene=None`＝開 DSX 的原始工作站；否則還原 MOST 保存的場景。"""
    body = {"site_code": site_code, "sku_code": sku_code, "mode": mode,
            "base": {"type": "scene", "scene": scene} if scene is not None else {"type": "original"}}
    status, raw = await _request("POST", base_url, "/api/v1/sessions", timeout_s, body=body)
    if status == 409:
        raise DsxNotReady("DSX 場景尚未就緒")
    if status != 200:
        raise DsxUnreachable(f"DSX data-service 回報非預期錯誤（HTTP {status}）")
    try:
        data = _json_object(raw)
        sid = data.get("session_id")
        if not valid_session_id(sid):
            raise ValueError("bad session_id")
        assert isinstance(sid, str)
        url = _req_text(data.get("embed_url"))
        if not _same_origin(url, base_url):
            raise ValueError("embed_url is not on the DSX host")
        return DsxSession(session_id=sid, embed_url=url)
    except _PARSE_ERRORS as exc:
        raise DsxUnreachable(f"DSX session 回應格式不符：{type(exc).__name__}") from exc


async def get_layout(*, base_url: str, timeout_s: float, session_id: str) -> DsxLayout:
    """`GET /api/v1/sessions/{id}/layout`。`ready=false` 或 HTTP 409 → `DsxNotReady`；404 → `DsxSessionNotFound`。"""
    if not valid_session_id(session_id):
        raise ValueError("bad session_id")
    status, raw = await _request("GET", base_url, f"/api/v1/sessions/{quote(session_id, safe='')}/layout", timeout_s)
    if status == 404:
        raise DsxSessionNotFound(session_id)
    if status == 409:
        raise DsxNotReady("DSX 場景尚未就緒")
    if status != 200:
        raise DsxUnreachable(f"DSX data-service 回報非預期錯誤（HTTP {status}）")
    try:
        data = _json_object(raw)
        ready = data.get("ready")
        if not isinstance(ready, bool):
            raise TypeError("ready must be a boolean")
        if not ready:
            raise DsxNotReady("DSX 場景尚未就緒")
        mode = data.get("mode")
        if mode not in ("edit", "view"):
            raise ValueError("bad mode")
        zones = [_zone(z) for z in _list(data["zones"], MAX_ZONES)]
        if len({z.code for z in zones}) != len(zones):
            raise ValueError("duplicate zone code")
        op = data.get("operator")
        operator = None
        if op is not None:
            x, y, z = _point(op["body_center_cm"])
            operator = DsxOperator(code=_req_text(op.get("code")), x=x, y=y, z=z)
        scene = data["scene"]
        if not isinstance(scene, dict):
            raise TypeError("scene must be an object")
        if _has_nul(scene):
            raise ValueError("NUL in scene")
        size = scene_size(scene)
        if size > MAX_SCENE_BYTES:
            raise ValueError("scene too large")
        return DsxLayout(mode=mode, operator=operator, zones=zones, scene=scene, scene_bytes=size)
    except DsxNotReady:
        raise
    except _PARSE_ERRORS as exc:
        raise DsxUnreachable(f"DSX 設置格式不符：{type(exc).__name__}") from exc


async def close_session(*, base_url: str, timeout_s: float, session_id: str) -> None:
    """`DELETE /api/v1/sessions/{id}`。冪等：已關閉或不存在也當成功。"""
    if not valid_session_id(session_id):
        raise ValueError("bad session_id")
    status, _ = await _request("DELETE", base_url, f"/api/v1/sessions/{quote(session_id, safe='')}", timeout_s)
    if status not in (200, 204, 404):
        raise DsxUnreachable(f"DSX data-service 回報非預期錯誤（HTTP {status}）")
