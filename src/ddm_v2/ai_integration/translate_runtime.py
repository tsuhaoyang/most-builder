"""翻譯能力的行程級單例（V5；ADR-040 D4）。結構與 `runtime.py` 相同，差別在：

- **要另開一個開關**：`DDM_AI_TRANSLATE_ENABLED`（預設關）。翻譯會把詞彙名稱與術語表外送到 ai_service
  （ADR-037 D7 的外送範圍例外），所以除了 `DDM_AI_SERVICE_ENABLED`，營運者要明確開這一個才會外送。
- bundle 來自 `DDM_AI_TRANSLATE_BUNDLE_CODE`（預設 `most-text-translate-poc001`），用途必須是翻譯（`validate_config(kind=)`）。
- 連線設定（位址、金鑰、時限、重試）與解析共用同一組 `DDM_AI_SERVICE_*`。
- 一個程序一個 `TranslateClient`：批次鎖（契約 §10.11：同時只送一個批次）只在 client 實例內有效。
- **MOST 端額度**（`TranslateGuard`）：每人每分鐘與每日（UTC）可外送的「文字筆數」；沿用
  `DDM_AI_SERVICE_PER_USER_PER_MINUTE`／`DAILY_BUDGET` 的值，計數與解析各自獨立。只在本程序內計數（多 worker 時各自計）。
"""
from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ddm_v2.ai_integration.config import _parse_bool
from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind
from ddm_v2.ai_integration.schema import TEXT_TRANSLATE
from ddm_v2.ai_integration.translate import DEFAULT_TRANSLATE_BUNDLE, TranslateClient, translate_config

logger = logging.getLogger(__name__)

RETRY_AFTER_S = 60.0
_TRANSIENT_KINDS = frozenset({AiServiceErrorKind.UNREACHABLE})
# 每人滑動視窗記錄上限（防止惡意大量不同身分撐爆記憶體；身分來自已認證的員工編號，數量有限）
_MAX_TRACKED_USERS = 5000


class TranslateGuard:
    """每人每分鐘與每日（UTC）的外送筆數額度。超過丟 `QUOTA_EXCEEDED`；先檢查再扣，不足額時不扣。"""

    def __init__(self, *, per_user_per_minute: int, daily_budget: int, clock=time.monotonic, now=None) -> None:
        self._per_minute = per_user_per_minute
        self._daily = daily_budget
        self._clock = clock
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._lock = threading.Lock()
        self._window: dict[str, deque[tuple[float, int]]] = defaultdict(deque)
        self._day: str = ""
        self._spent = 0

    @property
    def daily_budget(self) -> int:
        return self._daily

    def daily_remaining(self) -> int:
        with self._lock:
            day = self._now().strftime("%Y-%m-%d")
            return self._daily if day != self._day else max(0, self._daily - self._spent)

    def available(self, actor: str) -> int:
        """這個人現在最多還能送幾筆（每分鐘與每日額度取小）。呼叫端用它決定這一批送幾筆，
        不要送超過額度的整批再被整批擋下（每分鐘 30、一批 40 時整批永遠送不出去）。"""
        with self._lock:
            t = self._clock()
            day = self._now().strftime("%Y-%m-%d")
            spent = 0 if day != self._day else self._spent
            used = sum(c for ts, c in self._window.get(actor, ()) if t - ts < 60.0)
            return max(0, min(self._per_minute - used, self._daily - spent))

    def charge(self, actor: str, n: int) -> tuple[str, float, int]:
        """扣額度並回傳收據（給 `refund` 用）。"""
        if not actor:
            raise ValueError("actor required")  # 沒有身分不能變成不受限
        with self._lock:
            t = self._clock()
            day = self._now().strftime("%Y-%m-%d")
            if day != self._day:
                self._day, self._spent = day, 0
            q = self._window[actor]
            while q and t - q[0][0] >= 60.0:
                q.popleft()
            if len(self._window) > _MAX_TRACKED_USERS:
                for k in [k for k, v in self._window.items() if not v]:
                    del self._window[k]
            if self._spent + n > self._daily or sum(c for _t, c in q) + n > self._per_minute:
                raise AiServiceError(AiServiceErrorKind.QUOTA_EXCEEDED)
            q.append((t, n))
            self._spent += n
            return actor, t, n

    def refund(self, receipt: tuple[str, float, int]) -> None:
        """外送沒有成功（連不到、逾時、契約不符）時退回額度：使用者看到的原因不該被「額度用完」蓋掉。"""
        actor, t, n = receipt
        with self._lock:
            try:
                self._window[actor].remove((t, n))
            except ValueError:
                return  # 視窗已過期：每分鐘額度早就釋出，每日額度不再退（避免重複退）
            self._spent = max(0, self._spent - n)


@dataclass(frozen=True)
class TranslateRuntime:
    client: TranslateClient | None
    guard: TranslateGuard | None
    enabled: bool
    available: bool
    # 不可用時的原因分類（只放分類，不含 URL 或金鑰）
    reason: AiServiceErrorKind | None = None
    bundle_code: str | None = None
    expires_at: float | None = field(default=None, compare=False)


_lock = threading.Lock()
_runtime: TranslateRuntime | None = None


def _unavailable(kind: AiServiceErrorKind, *, enabled: bool, transient: bool = False) -> TranslateRuntime:
    return TranslateRuntime(
        client=None, guard=None, enabled=enabled, available=False, reason=kind,
        expires_at=time.monotonic() + RETRY_AFTER_S if transient else None)


def _build() -> TranslateRuntime:
    """同步 I/O（DNS、讀金鑰檔）：只能在執行緒裡跑。任何例外都收成「不可用」，不往外拋。"""
    from ddm_v2.ai_integration.config import default_resolver, load_config, validate_config

    try:
        cfg = load_config()
    except AiServiceError as err:
        logger.warning("ai_service translate disabled: %s", err)
        return _unavailable(err.kind, enabled=_parse_bool(os.environ.get("DDM_AI_TRANSLATE_ENABLED")))
    wanted = _parse_bool(os.environ.get("DDM_AI_TRANSLATE_ENABLED"))
    if not (cfg.enabled and wanted):
        return _unavailable(AiServiceErrorKind.DISABLED, enabled=False)
    code = (os.environ.get("DDM_AI_TRANSLATE_BUNDLE_CODE") or DEFAULT_TRANSLATE_BUNDLE).strip()
    try:
        tcfg = translate_config(cfg, code)
        # 解析 bundle 的檢查不適用這裡：以翻譯用途檢查整份設定（位址、金鑰、時限、bundle 用途與 hash）
        validate_config(tcfg, resolver=default_resolver, kind=TEXT_TRANSLATE)
        client = TranslateClient(tcfg, resolver=default_resolver)
        guard = TranslateGuard(per_user_per_minute=cfg.per_user_per_minute, daily_budget=cfg.daily_budget)
    except AiServiceError as err:
        transient = err.kind in _TRANSIENT_KINDS
        logger.warning("ai_service translate enabled but not usable%s: %s",
                       f" (retry in {RETRY_AFTER_S:.0f}s)" if transient else "", err)
        return _unavailable(err.kind, enabled=True, transient=transient)
    except Exception as exc:  # noqa: BLE001  翻譯壞了不能讓詞彙頁變 500
        logger.error("ai_service translate failed to start (%s)", type(exc).__name__)
        return _unavailable(AiServiceErrorKind.MISCONFIGURED, enabled=True, transient=True)
    return TranslateRuntime(client=client, guard=guard, enabled=True, available=True, bundle_code=code)


def _current() -> TranslateRuntime | None:
    rt = _runtime
    if rt is not None and rt.expires_at is not None and time.monotonic() >= rt.expires_at:
        return None
    return rt


def get_runtime() -> TranslateRuntime:
    global _runtime
    rt = _current()
    if rt is not None:
        return rt
    with _lock:
        rt = _current()
        if rt is None:
            rt = _build()
            _runtime = rt
    return rt


async def get_runtime_async() -> TranslateRuntime:
    rt = _current()
    if rt is not None:
        return rt
    return await asyncio.to_thread(get_runtime)


def reset_for_tests(runtime: TranslateRuntime | None = None) -> None:
    global _runtime
    with _lock:
        _runtime = runtime
