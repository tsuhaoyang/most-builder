"""簡易登入（ADR-048）的 session cookie：HMAC 簽章 token、密鑰、登入失敗限流。

**身分是自己宣告的**：登入只比對員編是否已由管理者開通，沒有密碼。簽章只保證
「這個 cookie 是本服務在登入成功時發的、沒被竄改、沒過期」，不證明持有者就是那位員工。
只適合內網；平台整合後由完整 RBAC/ABAC 取代（ADR-048 已知限制）。

token 格式：`<b64url(payload json)>.<b64url(HMAC-SHA256)>`，payload＝`{"e": 員編, "exp": 到期 epoch 秒}`。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from collections import OrderedDict, deque
from urllib.parse import urlsplit

from fastapi import Request

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.exceptions import ForbiddenError

logger = logging.getLogger(__name__)

SESSION_COOKIE = "ddm_session"
SECRET_ENV = "DDM_SESSION_SECRET"
TTL_ENV = "DDM_SESSION_TTL_HOURS"
DEFAULT_TTL_HOURS = 8.0
MIN_SECRET_BYTES = 32
MAX_TOKEN_LEN = 512
SECURE_ENV = "DDM_SESSION_COOKIE_SECURE"
ALLOWED_ORIGINS_ENV = "DDM_ALLOWED_ORIGINS"
# 狀態改變請求（cookie 認證）必須帶的自訂 header（CSRF 防護，ADR-048 D6）。
CSRF_HEADER = "X-Requested-With"
CSRF_HEADER_VALUE = "ddm"

_process_secret: bytes | None = None


def is_production() -> bool:
    return os.getenv("ENV", "development").lower() in {"production", "prod"}


def auth_mode() -> str:
    return os.getenv("DDM_AUTH_MODE", "gateway").lower()


def is_simple_mode() -> bool:
    return auth_mode() == "simple"


def jit_enabled() -> bool:
    """JIT（未知員編自動建 viewer）：simple 模式一律關；其他模式預設開，`DDM_AUTH_JIT=off` 可關。"""
    if is_simple_mode():
        return False
    return os.getenv("DDM_AUTH_JIT", "on").strip().lower() not in {"off", "0", "false", "no"}


def get_secret() -> bytes:
    """密鑰：環境變數優先；production 沒設就 RuntimeError；非 production 用進程內隨機密鑰（重啟後 cookie 全失效）。"""
    global _process_secret
    env = os.getenv(SECRET_ENV, "")
    if env:
        if len(env.encode()) < MIN_SECRET_BYTES:
            raise RuntimeError(f"{SECRET_ENV} 太短：至少 {MIN_SECRET_BYTES} bytes")
        return env.encode()
    if is_production():
        raise RuntimeError(f"{SECRET_ENV} 未設定：DDM_AUTH_MODE=simple 在 production 必須提供 session 簽章密鑰")
    if _process_secret is None:
        _process_secret = secrets.token_bytes(32)
        logger.warning("%s 未設定：使用進程內隨機密鑰，服務重啟或多進程之間 session 不通用。", SECRET_ENV)
    return _process_secret


def cookie_secure() -> bool:
    """Secure 旗標：明確設定優先；沒設則 production 預設開、其他關（內網純 http 要關可設 false）。"""
    raw = os.getenv(SECURE_ENV, "").strip().lower()
    if raw:
        return raw in {"1", "true", "on", "yes"}
    return is_production()


def session_ttl_seconds() -> int:
    raw = os.getenv(TTL_ENV, "")
    try:
        hours = float(raw) if raw else DEFAULT_TTL_HOURS
    except ValueError:
        hours = DEFAULT_TTL_HOURS
    return max(1, int(hours * 3600))


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _mac(payload_b64: str, secret: bytes) -> str:
    return _b64(hmac.new(secret, payload_b64.encode(), hashlib.sha256).digest())


def sign_session(employee_no: str, *, secret: bytes | None = None, ttl_seconds: int | None = None,
                 now: float | None = None) -> str:
    key = secret if secret is not None else get_secret()
    t = time.time() if now is None else now
    ttl = session_ttl_seconds() if ttl_seconds is None else ttl_seconds
    payload = _b64(json.dumps({"e": employee_no, "exp": int(t + ttl)}, separators=(",", ":")).encode())
    return f"{payload}.{_mac(payload, key)}"


def verify_session(token: str | None, *, secret: bytes | None = None, now: float | None = None) -> str | None:
    """驗簽＋驗期限；任何不合法（格式、簽章、過期、非 ASCII、過長）一律回 None（fail-closed，不吐原因）。"""
    try:
        if not token or len(token) > MAX_TOKEN_LEN or token.count(".") != 1:
            return None
        key = secret if secret is not None else get_secret()
        payload_b64, mac = token.split(".")
        if not hmac.compare_digest(mac.encode(), _mac(payload_b64, key).encode()):
            return None
        data = json.loads(_unb64(payload_b64))
        emp, exp = data["e"], data["exp"]
        if not isinstance(emp, str) or not emp or isinstance(exp, bool) or not isinstance(exp, int | float):
            return None
        if (time.time() if now is None else now) >= exp:
            return None
        return emp
    except Exception:  # noqa: BLE001 - 驗簽路徑不可因任何輸入變 500
        return None


# ---- CSRF（ADR-048 D6）----

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _origin_allowed(request: Request, origin: str) -> bool:
    raw = os.getenv(ALLOWED_ORIGINS_ENV, "")
    allowed = {o.strip().rstrip("/") for o in raw.split(",") if o.strip()}
    if allowed:
        return origin.rstrip("/") in allowed
    return urlsplit(origin).netloc == request.headers.get("host", "")


def check_csrf(request: Request, *, require_header: bool = True) -> None:
    """狀態改變請求：Origin（若有）須同源（或在 DDM_ALLOWED_ORIGINS 白名單）；`require_header` 時另須帶自訂 header。

    login 沒有既有 session 可濫用，只驗 Origin（require_header=False）。
    """
    if request.method not in _UNSAFE_METHODS:
        return
    origin = request.headers.get("origin")
    bad_header = require_header and request.headers.get(CSRF_HEADER) != CSRF_HEADER_VALUE
    if bad_header or (origin and not _origin_allowed(request, origin)):
        raise ForbiddenError("CSRF 檢查未通過：缺少 X-Requested-With 或 Origin 不同源",
                             detail={"code": ErrorCode.CSRF_REJECTED})


# ---- 登入失敗限流（記憶體；多進程各自計數，實際上限約為 N×上限，ADR-048 D5）----

MAX_FAILS_ENV = "DDM_LOGIN_MAX_FAILS"  # 每員編門檻（預設 5）
MAX_FAILS_IP_ENV = "DDM_LOGIN_MAX_FAILS_IP"  # 每 IP 門檻（預設 30；反向代理後須 uvicorn --proxy-headers，見 ADR-048 D5）
WINDOW_ENV = "DDM_LOGIN_FAIL_WINDOW_SECONDS"
_MAX_KEYS = 10_000


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, str(default))))
    except ValueError:
        return default


class LoginThrottle:
    """同員編（`emp:`）或同 IP（`ip:`）在視窗內失敗達各自門檻 → 視窗內拒絕。成功登入只清該員編的計數。"""

    def __init__(self) -> None:
        self._fails: OrderedDict[str, deque[float]] = OrderedDict()  # LRU：最近有失敗的在尾端

    @staticmethod
    def _window() -> float:
        try:
            return max(1.0, float(os.getenv(WINDOW_ENV, "300")))
        except ValueError:
            return 300.0

    @staticmethod
    def _limit(key: str) -> int:
        return _env_int(MAX_FAILS_IP_ENV, 30) if key.startswith("ip:") else _env_int(MAX_FAILS_ENV, 5)

    def _recent(self, key: str, now: float, window: float) -> deque[float]:
        q = self._fails.get(key)
        if q is None:
            return deque()
        while q and now - q[0] >= window:
            q.popleft()
        if not q:
            self._fails.pop(key, None)
        return q

    def blocked(self, keys: list[str], now: float | None = None) -> bool:
        win = self._window()
        t = time.time() if now is None else now
        return any(len(self._recent(k, t, win)) >= self._limit(k) for k in keys)

    def record_failure(self, keys: list[str], now: float | None = None) -> None:
        t = time.time() if now is None else now
        for k in keys:
            self._fails.setdefault(k, deque()).append(t)
            self._fails.move_to_end(k)
        while len(self._fails) > _MAX_KEYS:  # 超量：淘汰最久沒失敗的 key
            self._fails.popitem(last=False)

    def clear(self, key: str) -> None:
        self._fails.pop(key, None)

    def reset(self) -> None:
        self._fails.clear()


login_throttle = LoginThrottle()
