"""中↔英短文字翻譯（ai_service `text-translate`；契約 consumer-contract-most.md §10；ADR-040 D4）。

兩條路：

- **單筆（即時）**：`POST /v1/llm/structured-completion`，`prompt_variant` ＝ `zh2en`｜`en2zh`。沒有規則回報欄位。
- **批次（50–200 筆）**：flow `translate_text`（`text-translate-v1`）：`POST /v1/flows/translate_text/runs`（202）→
  輪詢 `GET /v1/jobs/{job_id}` → `GET /v1/flows/runs/{run_id}`。每筆附七個規則回報欄位（只回報，不阻擋）。

**譯文永遠是「機器翻譯、待覆核」**（`translation_semantics = machine_unreviewed`）：只供顯示，不進 TMU，
MOST 的權威語言是 zh-TW。回報欄位是空的不代表譯文正確。小模型不一定遵守規則（例如「3 秒」譯成 3 seconds），
批次的回報欄位會標出一部分；單筆看不到。

這個模組做的事：

- **輸入先在 MOST 端驗**（和 ai_service 同一套上限）：違反的是 MOST 的 bug 或不合規的資料，不要送出去才收 422。
  `text` 的控制字元剔除（Excel 偶有 NUL）；`item_id`、術語表含控制字元整筆拒絕（不剔除，避免悄悄改變 id 或固定譯名）。
- **輸出當不可信輸入**：譯文型別、長度、控制字元；批次逐筆對得上輸入（同序、同 id、計數一致）、
  `translation_semantics` 必須是 `machine_unreviewed`、回報欄位型別與筆數有上限。對不上就是契約不符，整批拒絕。
- 批次**同時只送一個**（契約 §10.11；程序內鎖），每個批次帶 `idempotency_key`（重送不會重複執行）。
- 重試、熔斷、總時限、位址檢查沿用 `AiServiceClient`（同一套安全邊界）。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from ddm_v2.ai_integration.client import (
    AiServiceClient,
    CompletionProvenance,
    _error_from_response,
    _safe_text,
)
from ddm_v2.ai_integration.config import AiServiceConfig
from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind
from ddm_v2.ai_integration.schema import SCHEMAS, TEXT_TRANSLATE, bundle_kind, bundle_schema, schema_sha256

DEFAULT_TRANSLATE_BUNDLE = "most-text-translate-poc001"
FLOW_NAME = "translate_text"
BATCH_CONTRACT_VERSION = "text-translate-v1"
SYNC_CONTRACT_VERSION = "text-translate-sync-v1"
RUN_CONTRACT_VERSION = "ai-flow-run-v1"
JOB_PATH = "/v1/jobs/{job_id}"
# 批次結果不帶 checkpoints（內容與 output 重複）：回應約小一半；失敗前已完成步驟的部分結果我們用不到
RUN_PATH = "/v1/flows/runs/{run_id}?include_checkpoints=false"
SUBMIT_PATH = "/v1/flows/translate_text/runs"
SYNC_PATH = "/v1/flows/translate_text_sync/runs"
CANCEL_PATH = "/v1/jobs/{job_id}/cancel"

Lang = Literal["zh", "en"]
VARIANTS: dict[tuple[str, str], str] = {("zh", "en"): "zh2en", ("en", "zh"): "en2zh"}
SEMANTICS = "machine_unreviewed"

# 與 ai_service 契約 §10.4、§10.5 同一套上限
MAX_ITEMS = 200
MAX_ITEM_ID = 128
MAX_TEXT = 2000
MAX_GLOSSARY = 100
MAX_TERM_CHARS = 48
MAX_ALIASES = 5
MAX_TRANSLATION_CHARS = 8000
# 批次結果以 `include_checkpoints=false` 讀（不含重複的 checkpoints），典型 200 筆仍可能超過解析端點的 256 KB 上限。
# 最壞情況（200 筆×2000 字、譯文數倍長）會更大，所以另限一批的原文總字數（`MAX_BATCH_CHARS`），呼叫端自行分批。
MAX_RUN_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_BATCH_CHARS = 100_000
MAX_SYNC_RESPONSE_BYTES = 256 * 1024
# 等批次鎖的上限：契約 §10.11 要求同時只送一個，其餘排隊，但不無限排
MAX_LOCK_WAIT_S = 120.0
MIN_POLL_INTERVAL_S, MAX_POLL_INTERVAL_S = 0.2, 30.0
MAX_WAIT_CEILING_S = 3600.0
# 回報欄位的防呆上限（ai_service 的欄位是 list[str]；超過就是異常輸出，不進 MOST）
MAX_REPORT_ENTRIES = 50
MAX_REPORT_CHARS = 200

REPORT_FIELDS = (
    "glossary_missing", "preserve_missing", "unit_mapping_missing", "quantifier_literal",
    "quantifier_not_allowed", "punctuation_violations", "simplified_chars",
)
_JOB_TERMINAL = frozenset({"done", "failed", "cancelled"})
_JOB_RUNNING = frozenset({"queued", "running"})
# C0 控制字元（保留 \t \n \r）與 lone surrogate
_CTRL_KEEP_WS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|[\ud800-\udfff]")
_CTRL_ANY = re.compile("[\x00-\x1f\x7f]|[\ud800-\udfff]")
# ai_service 回來的內容（譯文、回報欄位）再多剔除 C1、行／段分隔、bidi 控制與零寬字元：
# 防止顯示欺騙與終端機跳脫序列（原文不動，避免悄悄改變使用者的輸入）
_OUT_STRIP = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069\ufeff]|[\ud800-\udfff]")
_ITEM_ID_RE = re.compile(r"^[^\x00-\x1f\x7f\ud800-\udfff]{1,128}$")
_KEY_PREFIX_RE = re.compile(r"^[A-Za-z0-9._\-]{1,64}$")
# run_id／job_id／request_id 會進 URL 或 header：必須以英數開頭（擋 `.`、`..` 路徑正規化）
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\-]{0,127}$")


class TranslateInputError(ValueError):
    """送出前就發現的輸入問題（MOST 端的 bug 或不合規的資料）。不會送到 ai_service。"""


@dataclass(frozen=True)
class GlossaryEntry:
    en: str
    zh: str
    zh_aliases: tuple[str, ...] = ()

    def as_json(self) -> dict[str, Any]:
        d: dict[str, Any] = {"en": self.en, "zh": self.zh}
        if self.zh_aliases:
            d["zh_aliases"] = list(self.zh_aliases)
        return d


@dataclass(frozen=True)
class TranslateItem:
    item_id: str
    text: str
    source_lang: Lang
    target_lang: Lang


@dataclass(frozen=True)
class Translation:
    text: str
    prompt_variant: str
    prompt_version: str | None
    model_served: str
    run_id: str
    # 七個規則回報欄位（同步單筆 flow 才有；路徑 A 單筆為 None）。只回報，空清單不代表譯文正確
    reports: dict[str, list[str]] | None = None
    # 譯文永遠是機器翻譯、未覆核（ADR-040 D4、契約 §10.1）；寫入資料時必須帶著這個標記
    semantics: str = SEMANTICS


@dataclass(frozen=True)
class BatchItemResult:
    item_id: str
    status: Literal["ok", "failed"]
    translation: str | None
    error_code: str | None
    prompt_variant: str
    prompt_version: str | None
    model_served: str | None
    provenance_id: str | None
    # 七個規則回報欄位（只回報；空清單不代表譯文正確）
    reports: dict[str, list[str]] = field(default_factory=dict)
    semantics: str = SEMANTICS

    @property
    def has_report(self) -> bool:
        return any(self.reports.values())


@dataclass(frozen=True)
class BatchResult:
    run_id: str
    job_id: str
    items: list[BatchItemResult]
    ok_count: int
    failed_count: int
    latency_ms: float
    polls: int


# ── 輸入驗證 ────────────────────────────────────────────────────────────────

def clean_text(text: str) -> str:
    """剔除控制字元（保留 \\t \\n \\r）與 lone surrogate，再驗長度與非空白。"""
    if not isinstance(text, str):
        raise TranslateInputError("text must be a string")
    t = _CTRL_KEEP_WS.sub("", text)
    if not t.strip():
        raise TranslateInputError("text is empty after cleaning")
    if len(t) > MAX_TEXT:
        raise TranslateInputError(f"text longer than {MAX_TEXT}")
    return t


def variant_for(source: str, target: str) -> str:
    try:
        return VARIANTS[(source, target)]
    except KeyError:
        raise TranslateInputError("direction must be zh→en or en→zh") from None


def validate_glossary(glossary: Sequence[GlossaryEntry]) -> list[dict[str, Any]]:
    """術語表驗證（契約 §10.5）：上限、控制字元、衝突。回傳送出用的 JSON。"""
    if len(glossary) > MAX_GLOSSARY:
        raise TranslateInputError(f"glossary longer than {MAX_GLOSSARY}")
    seen_en: set[str] = set()
    seen_zh: set[str] = set()
    out: list[dict[str, Any]] = []
    for g in glossary:
        if not isinstance(g.zh_aliases, tuple | list):
            raise TranslateInputError("zh_aliases must be a tuple or list")
        terms = [g.en, g.zh, *g.zh_aliases]
        for t in terms:
            if not isinstance(t, str) or not t.strip() or len(t) > MAX_TERM_CHARS or _CTRL_ANY.search(t):
                raise TranslateInputError("bad glossary term")
        if len(g.zh_aliases) > MAX_ALIASES:
            raise TranslateInputError("too many aliases")
        if g.zh in g.zh_aliases or len(set(g.zh_aliases)) != len(g.zh_aliases):
            raise TranslateInputError("alias repeats the zh name or another alias")
        en = g.en.casefold()
        if en in seen_en:
            raise TranslateInputError("duplicate en term")
        seen_en.add(en)
        for z in (g.zh, *g.zh_aliases):
            if z in seen_zh:
                raise TranslateInputError("a zh term appears in two entries")
            seen_zh.add(z)
        out.append(g.as_json())
    return out


def validate_items(items: Sequence[TranslateItem]) -> list[dict[str, Any]]:
    if not 1 <= len(items) <= MAX_ITEMS:
        raise TranslateInputError(f"items must be 1–{MAX_ITEMS}")
    ids: set[str] = set()
    out: list[dict[str, Any]] = []
    total = 0
    for it in items:
        if not isinstance(it.item_id, str) or not _ITEM_ID_RE.fullmatch(it.item_id):
            raise TranslateInputError("bad item_id")
        if it.item_id in ids:
            raise TranslateInputError("duplicate item_id")
        ids.add(it.item_id)
        variant_for(it.source_lang, it.target_lang)
        text = clean_text(it.text)
        total += len(text)
        out.append({"item_id": it.item_id, "text": text, "source_lang": it.source_lang, "target_lang": it.target_lang})
    if total > MAX_BATCH_CHARS:  # 回應大小有上限；呼叫端分批
        raise TranslateInputError(f"batch text longer than {MAX_BATCH_CHARS} chars in total")
    return out


# ── 輸出解析 ────────────────────────────────────────────────────────────────

def _mismatch(code: str) -> AiServiceError:
    return AiServiceError(AiServiceErrorKind.CONTRACT_MISMATCH, upstream_code=code)


def _clean_translation(v: object) -> str:
    """譯文：必須是非空字串、不超過上限；控制字元剔除（ai_service 已剔除，這裡再守一次）。"""
    if not isinstance(v, str):
        raise ValueError("translation type")
    t = _OUT_STRIP.sub("", v)
    if not t.strip() or len(t) > MAX_TRANSLATION_CHARS:
        raise ValueError("translation size")
    return t


def parse_single(content: dict[str, Any], prov: CompletionProvenance, *, variant: str) -> Translation:
    if set(content) != {"translation"}:
        raise _mismatch("TRANSLATION_SHAPE")
    try:
        text = _clean_translation(content["translation"])
    except ValueError as exc:
        raise _mismatch("TRANSLATION_INVALID") from exc
    if prov.prompt_variant not in (None, variant):
        raise _mismatch("VARIANT_MISMATCH")
    return Translation(text=text, prompt_variant=variant, prompt_version=prov.prompt_version,
                       model_served=prov.model_served, run_id=prov.run_id)


def _reports(raw: dict[str, Any]) -> dict[str, list[str]]:
    """七個規則回報欄位（ok 筆一定都有，缺一個就是契約不符）。型別錯整批拒絕；過長只截斷這一筆
    （多值的文字可能列出很多缺漏，不能讓一筆的回報作廢其他筆已完成的譯文）。"""
    out: dict[str, list[str]] = {}
    for f in REPORT_FIELDS:
        v = raw[f]
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise ValueError("report field")
        out[f] = [_OUT_STRIP.sub("", x)[:MAX_REPORT_CHARS] for x in v[:MAX_REPORT_ENTRIES]]
    return out


def _parse_item(sent: dict[str, Any], got: object) -> BatchItemResult:
    """一筆結果（批次 `items[]` 或同步單筆的 `output`）對照送出的那筆；對不上丟 ValueError。"""
    if not isinstance(got, dict) or got.get("item_id") != sent["item_id"]:
        raise ValueError("item order")
    variant = variant_for(sent["source_lang"], sent["target_lang"])
    if got.get("prompt_variant") != variant:
        raise ValueError("variant")
    status = got.get("status")
    if status == "ok":
        translation = _clean_translation(got.get("translation"))
        if got.get("error") is not None:
            raise ValueError("ok with error")
        err = None
    elif status == "failed":
        translation = None
        e = got.get("error")
        if not isinstance(e, dict):
            raise ValueError("error")
        err = _safe_text(e.get("code"), required=True)
        if got.get("translation") is not None:
            raise ValueError("failed with translation")
    else:
        raise ValueError("status")
    return BatchItemResult(
        item_id=sent["item_id"], status=status, translation=translation, error_code=err,
        prompt_variant=variant,
        prompt_version=_safe_text(got.get("prompt_version"), required=False),
        model_served=_safe_text(got.get("model_served"), required=False),
        provenance_id=_safe_text(got.get("provenance_id"), required=False),
        reports=_reports(got) if status == "ok" else {f: [] for f in REPORT_FIELDS},
    )


def parse_run_output(output: object, items: Sequence[dict[str, Any]]) -> tuple[list[BatchItemResult], int, int]:
    """批次輸出 → 逐筆結果。和送出的 items 逐筆對得上（同序、同 id、同方向）、計數一致，否則整批當契約不符。"""
    try:
        if not isinstance(output, dict) or output.get("translation_semantics") != SEMANTICS:
            raise ValueError("semantics")
        raw_items = output["items"]
        if not isinstance(raw_items, list) or len(raw_items) != len(items):
            raise ValueError("items")
        results = [_parse_item(sent, got) for sent, got in zip(items, raw_items, strict=True)]
        ok = sum(1 for r in results if r.status == "ok")
        if output.get("ok_count") != ok or output.get("failed_count") != len(results) - ok:
            raise ValueError("counts")
        return results, ok, len(results) - ok
    except (ValueError, KeyError, TypeError, TranslateInputError) as exc:
        raise _mismatch("BATCH_OUTPUT_MISMATCH") from exc


def parse_sync_output(data: dict[str, Any], sent: dict[str, Any]) -> tuple[BatchItemResult, str]:
    """同步單筆的 200 回應 → (結果, run_id)。信封與 output 都要對得上，否則當契約不符。"""
    try:
        run_id = data.get("run_id")
        out = data.get("output")
        if (data.get("contract_version") != SYNC_CONTRACT_VERSION or data.get("status") != "done"
                or not (isinstance(run_id, str) and _ID_RE.fullmatch(run_id))
                or not isinstance(out, dict) or out.get("translation_semantics") != SEMANTICS):
            raise ValueError("envelope")
        return _parse_item(sent, out), run_id
    except (ValueError, KeyError, TypeError, TranslateInputError) as exc:
        raise _mismatch("SYNC_OUTPUT_MISMATCH") from exc


# ── client ──────────────────────────────────────────────────────────────────

def translate_config(cfg: AiServiceConfig, bundle_code: str = DEFAULT_TRANSLATE_BUNDLE) -> AiServiceConfig:
    """同一份連線設定（位址、金鑰、身分、限額），換成翻譯 bundle。"""
    return replace(cfg, bundle_code=bundle_code)


def batch_idempotency_key(namespace: str, bundle_code: str, items: list[dict[str, Any]],
                          glossary: list[dict[str, Any]], *, day: str | None = None) -> str:
    """批次的 idempotency_key ＝ 命名空間 ＋ 內容雜湊。

    key 綁住內容（bundle、逐筆原文與方向、術語表）：同一份內容重送會命中同一個 job（不重複執行、不重複計費），
    內容不同一定是不同 key。不能讓呼叫端自選 key：同 key 命中既有 run 時，輸出只對得上 `item_id`，對不上原文，
    舊 run 的譯文可能被配到新原文。同內容在 24 小時窗口內再送會拿到同一個 run（要重新翻譯就改命名空間）。"""
    if not _KEY_PREFIX_RE.fullmatch(namespace):
        raise TranslateInputError("bad idempotency namespace")
    # key 帶 UTC 日期：ai_service 2026-12-14 實測，同一個 key 超過 24 小時窗口再送會回 500
    # （UniqueViolation uq_ai_jobs_idempotency_scope；契約寫「窗口外視為新 job」）。帶日期讓隔天一定是新 key；
    # 同一天內重送仍命中同一個 run。跨午夜的重送會變成新的 job（多跑一次，不會出錯）。
    d = day or time.strftime("%Y%m%d", time.gmtime())
    if not re.fullmatch(r"\d{8}", d):
        raise TranslateInputError("bad day")
    canon = json.dumps([bundle_code, items, glossary], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{namespace}-{d}-{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:48]}"


def _request_id(v: str | None) -> str:
    rid = uuid.uuid4().hex if v is None else v
    if not _ID_RE.fullmatch(rid):  # 進 X-Request-Id header 與 log
        raise TranslateInputError("bad request_id")
    return rid


class TranslateClient(AiServiceClient):
    """翻譯用 client。連線設定與 `AiServiceClient` 相同，bundle 是翻譯 bundle（`translate_config`）。

    **一個程序只放一個實例**（runtime 單例）：批次鎖（契約 §10.11 同時只送一個）只在實例內有效；
    每次呼叫都新建 client 會讓鎖失效，也不會和 `wi_motion_parse` 的批次協調。"""

    def __init__(self, config: AiServiceConfig, **kw: Any) -> None:
        validate_translate_bundle(config.bundle_code)  # Fail-Fast：解析 bundle 不能拿來翻譯
        super().__init__(config, **kw)
        self._batch_lock = asyncio.Lock()

    async def translate(
        self, text: str, *, source: Lang, target: Lang, glossary: Sequence[GlossaryEntry] = (),
        request_id: str | None = None,
    ) -> Translation:
        """單筆即時翻譯：同步 flow `translate_text_sync`（契約 §10.4.1），附七個規則回報欄位。

        只有輸出格式不合規時對方回 200 且 `status=failed`：這裡丟 `AiServiceError(MODEL_OUTPUT_INVALID)`。
        同步 flow 沒有 idempotency_key：5xx 重送可能重複計費（和路徑 A 單筆相同）。"""
        variant_for(source, target)
        sent = {"item_id": uuid.uuid4().hex, "text": clean_text(text), "source_lang": source, "target_lang": target}
        body = {"contract_version": SYNC_CONTRACT_VERSION, "bundle_code": self.bundle_code,
                "input": {**sent, "glossary": validate_glossary(glossary)}}
        rid = _request_id(request_id)
        if not self._breaker.allow():
            raise AiServiceError(AiServiceErrorKind.CIRCUIT_OPEN)
        try:
            _status, data = await self._call("POST", SYNC_PATH, body, rid, max_bytes=MAX_SYNC_RESPONSE_BYTES)
            item, run_id = parse_sync_output(data, sent)
        except BaseException:
            self._breaker.record_neutral()  # 子請求自己記了成敗；這裡只收「沒有結論」的結尾（取消、契約不符）
            raise
        if item.status != "ok" or item.translation is None:
            raise AiServiceError(AiServiceErrorKind.MODEL_OUTPUT_INVALID, upstream_code=item.error_code)
        return Translation(text=item.translation, prompt_variant=item.prompt_variant,
                           prompt_version=item.prompt_version, model_served=item.model_served or "",
                           run_id=run_id, reports=item.reports)

    async def translate_plain(
        self, text: str, *, source: Lang, target: Lang, glossary: Sequence[GlossaryEntry] = (),
        lane: str = "interactive", request_id: str | None = None,
    ) -> Translation:
        """路徑 A 單筆（`structured-completion`）：**沒有規則回報欄位**（看不出「3 秒」被譯成 3 seconds、也看不出簡體字）。
        保留給不需要回報的呼叫；一般請用 `translate`。"""
        variant = variant_for(source, target)
        variables = {"text": clean_text(text), "glossary": validate_glossary(glossary)}
        res = await self.structured_completion(
            variables=variables, json_schema=bundle_schema(self.bundle_code), prompt_variant=variant,
            lane=lane, request_id=_request_id(request_id))
        return parse_single(res.content, res.provenance, variant=variant)

    # ── 批次 ──
    async def translate_batch(
        self, items: Sequence[TranslateItem], *, glossary: Sequence[GlossaryEntry] = (),
        key_namespace: str = "most", poll_interval_s: float = 2.0, max_wait_s: float = 900.0,
        lock_wait_s: float = MAX_LOCK_WAIT_S, request_id: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> BatchResult:
        """批次翻譯：送出、輪詢、讀結果。同一個 client 同時只跑一個批次（其餘排隊，最多等 `lock_wait_s`）。

        idempotency_key 由內容決定（`batch_idempotency_key`）。等太久（`max_wait_s`，輪詢之間檢查，實際最長約再加
        一次呼叫的時限）會嘗試取消 job 並丟 `TIMEOUT`；呼叫端被取消時也會盡力取消 job。job 失敗（沒有原因欄位，
        原因只在 ai_service 的 log）丟 `UPSTREAM`。"""
        sent = validate_items(items)
        gl = validate_glossary(glossary)
        if not (math.isfinite(poll_interval_s) and MIN_POLL_INTERVAL_S <= poll_interval_s <= MAX_POLL_INTERVAL_S):
            raise TranslateInputError("poll_interval_s out of range")
        if not (math.isfinite(max_wait_s) and 0 < max_wait_s <= MAX_WAIT_CEILING_S):
            raise TranslateInputError("max_wait_s out of range")
        key = batch_idempotency_key(key_namespace, self.bundle_code, sent, gl)
        rid = _request_id(request_id)
        try:
            await asyncio.wait_for(self._batch_lock.acquire(), lock_wait_s)
        except TimeoutError as exc:
            raise AiServiceError(AiServiceErrorKind.QUOTA_EXCEEDED, upstream_code="BATCH_QUEUE_TIMEOUT") from exc
        try:
            if not self._breaker.allow():
                raise AiServiceError(AiServiceErrorKind.CIRCUIT_OPEN)
            t0 = clock()
            job_id: str | None = None
            try:
                run_id, job_id = await self._submit(sent, gl, key, rid)
                polls = await self._wait(job_id, rid, poll_interval_s, max_wait_s, t0, clock)
                output = await self._read_run(run_id, rid)
                results, ok, failed = parse_run_output(output, sent)
            except BaseException as exc:
                # 子請求（`_call`）自己記了成敗；這裡處理「沒有結論」的結尾（取消、job 失敗、輸出不符契約），
                # 避免 half-open 的試探旗標卡住
                self._breaker.record_neutral()
                if isinstance(exc, asyncio.CancelledError) and job_id is not None:
                    # 呼叫端離開了（斷線、外層逾時）：不讓 ai_service 白跑
                    await asyncio.shield(self._cancel_quietly(job_id, rid))
                raise
            return BatchResult(run_id=run_id, job_id=job_id, items=results, ok_count=ok, failed_count=failed,
                               latency_ms=round((clock() - t0) * 1000, 2), polls=polls)
        finally:
            self._batch_lock.release()

    async def _call(
        self, method: str, path: str, body: dict[str, Any] | None, rid: str, *, max_bytes: int,
        ok_statuses: tuple[int, ...] = (200,),
    ) -> tuple[int, dict[str, Any]]:
        """一次有重試與熔斷記錄的呼叫；回傳 (HTTP 狀態, 已解析的 JSON 物件)。只接受 `ok_statuses`。"""
        async def attempt(remaining: float) -> tuple[int, dict[str, Any]]:
            status, raw, headers = await self._send(method, path, body, rid, remaining, max_bytes=max_bytes)
            if status not in ok_statuses:
                raise _error_from_response(status, raw, headers)
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeDecodeError, RecursionError):
                raise _mismatch("UNPARSABLE_RESPONSE") from None  # 不帶 cause：JSONDecodeError 內含完整 upstream 本文
            if not isinstance(data, dict):
                raise _mismatch("RESPONSE_SHAPE")
            return status, data

        (status, data), _attempts, _ms = await self._retrying(attempt, rid, self._config.timeout_s)
        return status, data

    async def _submit(
        self, items: list[dict[str, Any]], glossary: list[dict[str, Any]], key: str, rid: str,
    ) -> tuple[str, str]:
        body = {"contract_version": BATCH_CONTRACT_VERSION, "bundle_code": self.bundle_code,
                "input": {"items": items, "glossary": glossary}, "idempotency_key": key}
        status, data = await self._call("POST", SUBMIT_PATH, body, rid, max_bytes=64 * 1024, ok_statuses=(202,))
        run_id, job_id = data.get("run_id"), data.get("job_id")
        if not (isinstance(run_id, str) and _ID_RE.fullmatch(run_id)
                                 and isinstance(job_id, str) and _ID_RE.fullmatch(job_id)):
            raise _mismatch("SUBMIT_RESPONSE")
        return run_id, job_id

    async def _wait(self, job_id: str, rid: str, interval_s: float, max_wait_s: float, t0: float,
                    clock: Callable[[], float]) -> int:
        polls = 0
        path = JOB_PATH.format(job_id=job_id)
        while True:
            polls += 1
            _status, data = await self._call("GET", path, None, rid, max_bytes=64 * 1024, ok_statuses=(200, 202))
            state = data.get("status")
            if not isinstance(state, str):
                raise _mismatch("JOB_STATE")
            if state == "done":
                return polls
            if state in _JOB_TERMINAL:  # failed／cancelled：沒有原因欄位，原因只在 ai_service 的 log
                raise AiServiceError(AiServiceErrorKind.UPSTREAM, upstream_code=f"JOB_{str(state).upper()}")
            if state not in _JOB_RUNNING:
                raise _mismatch("JOB_STATE")
            if clock() - t0 + interval_s > max_wait_s:
                await self._cancel_quietly(job_id, rid)
                raise AiServiceError(AiServiceErrorKind.TIMEOUT, upstream_code="BATCH_WAIT_EXCEEDED")
            await self._sleep(interval_s)

    async def _cancel_quietly(self, job_id: str, rid: str) -> None:
        try:
            await self._call("POST", CANCEL_PATH.format(job_id=job_id), None, rid, max_bytes=64 * 1024,
                             ok_statuses=(200, 202))
        except AiServiceError:
            pass  # 盡力而為：取消失敗不改變「等太久」這個結果

    async def _read_run(self, run_id: str, rid: str) -> Any:
        _status, data = await self._call("GET", RUN_PATH.format(run_id=run_id), None, rid,
                                         max_bytes=MAX_RUN_RESPONSE_BYTES)
        if (data.get("contract_version") != RUN_CONTRACT_VERSION or data.get("run_id") != run_id
                or data.get("flow_name") != FLOW_NAME or data.get("bundle_code") != self.bundle_code):
            raise _mismatch("RUN_IDENTITY")
        if data.get("status") != "done":
            raise AiServiceError(AiServiceErrorKind.UPSTREAM, upstream_code="RUN_NOT_DONE")
        return data.get("output")


def validate_translate_bundle(bundle_code: str) -> None:
    """設定時檢查：翻譯 bundle 要有 schema 複本、用途是翻譯、hash 對得上。不通過丟 `AiServiceError(MISCONFIGURED)`。"""
    if bundle_code not in SCHEMAS:
        raise AiServiceError(AiServiceErrorKind.MISCONFIGURED, upstream_code="bundle_schema_missing")
    if bundle_kind(bundle_code) != TEXT_TRANSLATE:
        raise AiServiceError(AiServiceErrorKind.MISCONFIGURED, upstream_code="bundle_kind_mismatch")
    if schema_sha256(bundle_code) != SCHEMAS[bundle_code].sha256:
        raise AiServiceError(AiServiceErrorKind.MISCONFIGURED, upstream_code="bundle_schema_hash_mismatch")
