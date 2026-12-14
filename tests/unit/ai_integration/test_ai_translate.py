"""ai_integration.translate：單筆與批次翻譯（契約 §10；ADR-040 D4）。以 MockTransport 模擬 ai_service。"""
from __future__ import annotations

import json

import httpx
import pytest

from ddm_v2.ai_integration.client import CircuitBreaker
from ddm_v2.ai_integration.config import MIN_KEY_LENGTH, load_config
from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind
from ddm_v2.ai_integration.translate import (
    DEFAULT_TRANSLATE_BUNDLE,
    REPORT_FIELDS,
    GlossaryEntry,
    TranslateClient,
    TranslateInputError,
    TranslateItem,
    clean_text,
    translate_config,
    validate_glossary,
    validate_items,
    validate_translate_bundle,
)

pytestmark = pytest.mark.unit

HOST = "ai-service.internal"
BUNDLE = DEFAULT_TRANSLATE_BUNDLE


def _cfg(**over: str):
    env = {
        "DDM_AI_SERVICE_ENABLED": "1", "DDM_AI_SERVICE_BASE_URL": f"https://{HOST}",
        "DDM_AI_SERVICE_ALLOWED_HOSTS": HOST, "DDM_AI_SERVICE_KEY": "k" * MIN_KEY_LENGTH,
        "DDM_AI_SERVICE_TIMEOUT_S": "5", "DDM_AI_SERVICE_MAX_RETRIES": "1",
    }
    env.update(over)
    return translate_config(load_config(env))


async def _no_sleep(_s: float) -> None:
    return None


class Fake:
    """記錄請求、依路徑回應的假 ai_service。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict | None]] = []
        self.job_states = ["queued", "running", "done"]
        self.single_translation: object = "Hello"
        self.run_override: dict | None = None
        self.items_in: list[dict] = []
        self.submit_status = 202
        self.single_status = 200
        self.sync_mutate = None

    def provenance(self) -> dict:
        return {"run_id": "r1", "bundle_code": BUNDLE, "bundle_status": "shadow", "model_requested": "qwen2.5:7b",
                "model_served": "qwen2.5:7b", "prompt_variant": "zh2en", "prompt_version": "zh2en", "retry_count": 0}

    def output(self) -> dict:
        items = []
        for it in self.items_in:
            v = "zh2en" if it["source_lang"] == "zh" else "en2zh"
            items.append({"item_id": it["item_id"], "status": "ok", "translation": "T-" + it["item_id"],
                          "error": None, "prompt_variant": v, "prompt_version": v, "model_served": "qwen2.5:7b",
                          "provenance_id": "p-" + it["item_id"], **{f: [] for f in REPORT_FIELDS}})
        return {"items": items, "ok_count": len(items), "failed_count": 0, "translation_semantics": "machine_unreviewed"}

    def handler(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, req.url.path, body))
        if req.url.path == "/v1/llm/structured-completion":
            if self.single_status != 200:
                return httpx.Response(self.single_status, json={"error": {"code": "X"}})
            return httpx.Response(200, json={"contract_version": "ai-structured-completion-v1",
                                             "content": {"translation": self.single_translation},
                                             "provenance": self.provenance()})
        if req.url.path == "/v1/flows/translate_text_sync/runs":
            inp = body["input"]
            v = "zh2en" if inp["source_lang"] == "zh" else "en2zh"
            item = {"item_id": inp["item_id"], "status": "ok", "translation": self.single_translation, "error": None,
                    "prompt_variant": v, "prompt_version": v, "model_served": "qwen2.5:7b", "provenance_id": "p1",
                    "translation_semantics": "machine_unreviewed", **{f: [] for f in REPORT_FIELDS}}
            if self.sync_mutate:
                self.sync_mutate(item)
            return httpx.Response(self.single_status, json={
                "contract_version": "text-translate-sync-v1", "run_id": "sync1", "status": "done", "output": item})
        if req.url.path == "/v1/flows/translate_text/runs":
            self.items_in = body["input"]["items"]
            return httpx.Response(self.submit_status, json={"contract_version": "text-translate-v1",
                                                            "run_id": "run1", "job_id": "job1", "status": "queued"})
        if req.url.path == "/v1/jobs/job1":
            st = self.job_states.pop(0) if len(self.job_states) > 1 else self.job_states[0]
            return httpx.Response(200 if st in ("done", "failed", "cancelled") else 202, json={"status": st})
        if req.url.path == "/v1/jobs/job1/cancel":
            return httpx.Response(200, json={"status": "cancelled"})
        if req.url.path == "/v1/flows/runs/run1":
            assert req.url.query == b"include_checkpoints=false"  # 批次結果不帶 checkpoints
            run = {"contract_version": "ai-flow-run-v1", "run_id": "run1", "flow_name": "translate_text",
                   "bundle_code": BUNDLE, "status": "done", "output": self.output()}
            return httpx.Response(200, json=self.run_override or run)
        return httpx.Response(404, json={})


def _client(fake: Fake, **kw) -> TranslateClient:
    return TranslateClient(_cfg(), transport=httpx.MockTransport(fake.handler),
                           resolver=lambda h, p: ["10.0.0.9"], sleep=_no_sleep, jitter=lambda: 0.0, **kw)


ITEMS = [TranslateItem("a", "拿起機箱", "zh", "en"), TranslateItem("b", "Take the tray", "en", "zh")]


# ── 輸入驗證 ──
def test_clean_text_strips_controls_and_rejects_blank_or_long():
    assert clean_text("拿\x00起\x07機箱\n") == "拿起機箱\n"
    for bad in ("", "  \n", "\x00\x01", "x" * 2001):
        with pytest.raises(TranslateInputError):
            clean_text(bad)
    with pytest.raises(TranslateInputError):
        clean_text(None)  # type: ignore[arg-type]


@pytest.mark.parametrize("glossary", [
    [GlossaryEntry("a", "甲"), GlossaryEntry("A", "乙")],  # en 重複（不分大小寫）
    [GlossaryEntry("a", "甲"), GlossaryEntry("b", "乙", ("甲",))],  # 同一中文在兩條
    [GlossaryEntry("a", "甲", ("甲",))],  # 別名含 zh 本身
    [GlossaryEntry("a", "甲", ("乙", "乙"))],  # 別名重複
    [GlossaryEntry("a", "甲", tuple(f"別{i}" for i in range(6)))],  # 別名過多
    [GlossaryEntry("a" * 49, "甲")],  # 過長
    [GlossaryEntry("a\x00", "甲")],  # 控制字元
    [GlossaryEntry(f"e{i}", f"中{i}") for i in range(101)],  # 條數過多
])
def test_glossary_rejects_what_ai_service_would_422(glossary):
    with pytest.raises(TranslateInputError):
        validate_glossary(glossary)


def test_items_rules():
    assert validate_items(ITEMS)[0]["text"] == "拿起機箱"
    with pytest.raises(TranslateInputError):
        validate_items([])
    with pytest.raises(TranslateInputError):
        validate_items([ITEMS[0], ITEMS[0]])  # item_id 重複
    with pytest.raises(TranslateInputError):
        validate_items([TranslateItem("a\n", "x", "zh", "en")])  # id 含控制字元
    with pytest.raises(TranslateInputError):
        validate_items([TranslateItem("a", "x", "zh", "zh")])  # 方向相同
    with pytest.raises(TranslateInputError):
        validate_items([TranslateItem(str(i), "x", "zh", "en") for i in range(201)])


def test_translate_bundle_is_pinned():
    validate_translate_bundle(BUNDLE)
    with pytest.raises(AiServiceError):
        validate_translate_bundle("most-wi-motion-parse-poc006")  # 解析 bundle 不能當翻譯 bundle
    with pytest.raises(AiServiceError):
        validate_translate_bundle("nope")


# ── 單筆（同步 flow translate_text_sync，附規則回報）──
async def test_single_uses_the_sync_flow_with_variant_glossary_and_reports():
    fake = Fake()
    fake.sync_mutate = lambda it: it.update(unit_mapping_missing=["3秒"])
    tr = await _client(fake).translate("拿起機箱", source="zh", target="en",
                                       glossary=[GlossaryEntry("chassis", "機箱", ("機殼",))])
    assert tr.text == "Hello" and tr.model_served == "qwen2.5:7b" and tr.run_id == "sync1"
    assert tr.reports and tr.reports["unit_mapping_missing"] == ["3秒"] and tr.semantics == "machine_unreviewed"
    _m, path, body = fake.calls[0]
    assert path == "/v1/flows/translate_text_sync/runs"
    assert body["contract_version"] == "text-translate-sync-v1" and body["bundle_code"] == BUNDLE
    inp = body["input"]
    assert inp["text"] == "拿起機箱" and inp["source_lang"] == "zh" and inp["target_lang"] == "en"
    assert inp["glossary"] == [{"en": "chassis", "zh": "機箱", "zh_aliases": ["機殼"]}] and inp["item_id"]


@pytest.mark.parametrize("bad", ["", "   ", 5, None, "x" * 8001, "\u202e\x9b"])
async def test_single_rejects_invalid_translation(bad):
    fake = Fake()
    fake.single_translation = bad
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate("拿起機箱", source="zh", target="en")
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


@pytest.mark.parametrize("mut", [
    lambda it: it.update(translation_semantics="human"),
    lambda it: it.update(item_id="other"),
    lambda it: it.update(prompt_variant="en2zh"),
    lambda it: it.pop("simplified_chars"),
    lambda it: it.update(glossary_missing="x"),
])
async def test_single_output_that_does_not_match_is_rejected(mut):
    fake = Fake()
    fake.sync_mutate = mut
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate("拿起機箱", source="zh", target="en")
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


async def test_single_failed_item_is_model_output_invalid():
    fake = Fake()
    fake.sync_mutate = lambda it: it.update(status="failed", translation=None, error={"code": "SCHEMA_VALIDATION_FAILED"})
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate("拿起機箱", source="zh", target="en")
    assert e.value.kind is AiServiceErrorKind.MODEL_OUTPUT_INVALID and e.value.upstream_code == "SCHEMA_VALIDATION_FAILED"


async def test_single_strips_control_chars_in_translation():
    fake = Fake()
    fake.single_translation = "Pick\x00 up"
    assert (await _client(fake).translate("拿起", source="zh", target="en")).text == "Pick up"


async def test_single_input_errors_do_not_reach_the_service():
    fake = Fake()
    with pytest.raises(TranslateInputError):
        await _client(fake).translate("x", source="zh", target="zh")  # type: ignore[arg-type]
    with pytest.raises(TranslateInputError):
        await _client(fake).translate("x", source="zh", target="en", request_id="a\nb")
    assert fake.calls == []


async def test_plain_single_path_a_still_works_without_reports():
    fake = Fake()
    tr = await _client(fake).translate_plain("拿起機箱", source="zh", target="en")
    assert fake.calls[0][1] == "/v1/llm/structured-completion" and tr.reports is None


# ── 批次 ──
async def test_batch_happy_path_polls_until_done():
    fake = Fake()
    res = await _client(fake).translate_batch(ITEMS, glossary=[GlossaryEntry("tray", "料盤")], key_namespace="k-1")
    assert [r.translation for r in res.items] == ["T-a", "T-b"] and res.ok_count == 2 and res.failed_count == 0
    assert res.polls == 3
    _m, path, body = fake.calls[0]
    assert path == "/v1/flows/translate_text/runs"
    assert body["contract_version"] == "text-translate-v1" and body["idempotency_key"].startswith("k-1-")
    assert body["bundle_code"] == BUNDLE and body["input"]["glossary"] == [{"en": "tray", "zh": "料盤"}]
    assert [c[1] for c in fake.calls[-1:]] == ["/v1/flows/runs/run1"]


async def test_batch_job_failed_has_no_reason_and_raises_upstream():
    fake = Fake()
    fake.job_states = ["running", "failed"]
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.UPSTREAM and e.value.upstream_code == "JOB_FAILED"


async def test_batch_wait_budget_cancels_job():
    fake = Fake()
    fake.job_states = ["running"]
    ticks = iter(range(0, 10_000, 100))
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS, poll_interval_s=1.0, max_wait_s=250, clock=lambda: next(ticks))
    assert e.value.kind is AiServiceErrorKind.TIMEOUT
    assert any(c[1] == "/v1/jobs/job1/cancel" for c in fake.calls)


async def test_batch_unknown_job_state_is_contract_mismatch():
    fake = Fake()
    fake.job_states = ["weird"]
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


def _mutate(fn):
    def run(fake: Fake):
        orig = fake.output

        def out():
            o = orig()
            fn(o)
            return o
        fake.output = out  # type: ignore[method-assign]
    return run


@pytest.mark.parametrize("mut", [
    lambda o: o.update(translation_semantics="human_reviewed"),
    lambda o: o["items"].reverse(),  # 順序不同
    lambda o: o["items"].pop(),  # 少一筆
    lambda o: o.update(ok_count=5),  # 計數不符
    lambda o: o["items"][0].update(prompt_variant="en2zh"),  # 方向不符
    lambda o: o["items"][0].update(translation=""),
    lambda o: o["items"][0].update(translation=None),
    lambda o: o["items"][0].update(status="maybe"),
    lambda o: o["items"][0].update(glossary_missing="not-a-list"),
    lambda o: o["items"][0].pop("simplified_chars"),  # 缺一個回報欄位
    lambda o: o["items"][0].update(error={"code": "X", "message": "y"}),  # ok 卻帶 error
    lambda o: o["items"][1].update(status="failed", error={"code": "X"}),  # failed 卻帶譯文
])
async def test_batch_output_that_does_not_match_the_request_is_rejected(mut):
    fake = Fake()
    _mutate(mut)(fake)
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


async def test_batch_failed_items_and_reports_are_kept():
    fake = Fake()

    def mut(o):
        o["items"][0].update(status="failed", translation=None, error={"code": "SCHEMA_VALIDATION_FAILED", "message": "x"})
        o["items"][1].update(simplified_chars=["传"])
        o.update(ok_count=1, failed_count=1)
    _mutate(mut)(fake)
    res = await _client(fake).translate_batch(ITEMS)
    a, b = res.items
    assert a.status == "failed" and a.translation is None and a.error_code == "SCHEMA_VALIDATION_FAILED"
    assert b.reports["simplified_chars"] == ["传"] and b.has_report and not a.has_report


async def test_batch_run_identity_is_checked():
    fake = Fake()
    fake.run_override = {"contract_version": "ai-flow-run-v1", "run_id": "other", "flow_name": "translate_text",
                         "bundle_code": BUNDLE, "status": "done", "output": {}}
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


async def test_idempotency_key_is_bound_to_the_content():
    """同內容同 key（重送不重複執行）；原文、方向或術語表不同就一定不同 key（舊 run 的譯文不會配到新原文）。"""
    f1, f2, f3, f4 = Fake(), Fake(), Fake(), Fake()
    await _client(f1).translate_batch(ITEMS)
    await _client(f2).translate_batch(ITEMS)
    await _client(f3).translate_batch([TranslateItem("a", "拿起機殼", "zh", "en"), ITEMS[1]])
    await _client(f4).translate_batch(ITEMS, glossary=[GlossaryEntry("tray", "料盤")])
    keys = [f.calls[0][2]["idempotency_key"] for f in (f1, f2, f3, f4)]
    assert keys[0] == keys[1] and len({keys[0], keys[2], keys[3]}) == 3


async def test_batch_rejects_bad_arguments_before_sending():
    fake = Fake()
    c = _client(fake)
    for kw in ({"key_namespace": "bad key\n"}, {"poll_interval_s": 0}, {"poll_interval_s": float("nan")},
               {"max_wait_s": float("inf")}, {"max_wait_s": 0}, {"request_id": "a\nb"}):
        with pytest.raises(TranslateInputError):
            await c.translate_batch(ITEMS, **kw)
    with pytest.raises(TranslateInputError):  # 一批原文總字數上限（回應大小）
        await c.translate_batch([TranslateItem(str(i), "字" * 2000, "zh", "en") for i in range(51)])
    assert fake.calls == []


@pytest.mark.parametrize("bad", [".", "..", "a/b", "../x", "a b", "", "x" * 129])
async def test_run_and_job_ids_cannot_traverse_paths(bad):
    fake = Fake()
    orig = fake.handler

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/runs") and req.method == "POST":
            return httpx.Response(202, json={"run_id": "run1", "job_id": bad})
        return orig(req)
    c = TranslateClient(_cfg(), transport=httpx.MockTransport(handler), resolver=lambda h, p: ["10.0.0.9"],
                        sleep=_no_sleep, jitter=lambda: 0.0)
    with pytest.raises(AiServiceError) as e:
        await c.translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


@pytest.mark.parametrize("state", [[], {}, 5, None])
async def test_unhashable_or_non_string_job_state_is_contract_mismatch(state):
    fake = Fake()
    fake.job_states = [state]  # type: ignore[list-item]
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


async def test_submit_retry_reuses_the_same_idempotency_key():
    fake = Fake()
    orig = fake.handler
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/runs"):
            seen.append(json.loads(req.content)["idempotency_key"])
            if len(seen) == 1:
                return httpx.Response(503, json={"error": {"code": "UPSTREAM_UNAVAILABLE"}})
        return orig(req)
    c = TranslateClient(_cfg(), transport=httpx.MockTransport(handler), resolver=lambda h, p: ["10.0.0.9"],
                        sleep=_no_sleep, jitter=lambda: 0.0)
    await c.translate_batch(ITEMS)
    assert len(seen) == 2 and seen[0] == seen[1]


async def test_cancel_failure_still_reports_the_wait_timeout():
    fake = Fake()
    fake.job_states = ["running"]
    orig = fake.handler

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/cancel"):
            return httpx.Response(500, json={})
        return orig(req)
    ticks = iter(range(0, 10_000, 100))
    c = TranslateClient(_cfg(), transport=httpx.MockTransport(handler), resolver=lambda h, p: ["10.0.0.9"],
                        sleep=_no_sleep, jitter=lambda: 0.0)
    with pytest.raises(AiServiceError) as e:
        await c.translate_batch(ITEMS, poll_interval_s=1.0, max_wait_s=250, clock=lambda: next(ticks))
    assert e.value.upstream_code == "BATCH_WAIT_EXCEEDED"


async def test_caller_cancellation_cancels_the_remote_job():
    import asyncio

    fake = Fake()
    fake.job_states = ["running"]
    started = asyncio.Event()

    async def slow_sleep(_s: float) -> None:
        started.set()
        await asyncio.sleep(3600)
    c = TranslateClient(_cfg(), transport=httpx.MockTransport(fake.handler), resolver=lambda h, p: ["10.0.0.9"],
                        sleep=slow_sleep, jitter=lambda: 0.0)
    task = asyncio.create_task(c.translate_batch(ITEMS))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert any(x[1] == "/v1/jobs/job1/cancel" for x in fake.calls)
    assert not c._batch_lock.locked()  # 鎖有放掉


async def test_waiting_for_the_batch_lock_is_bounded():
    import asyncio

    fake = Fake()
    c = _client(fake)
    await c._batch_lock.acquire()
    try:
        with pytest.raises(AiServiceError) as e:
            await c.translate_batch(ITEMS, lock_wait_s=0.05)
        assert e.value.kind is AiServiceErrorKind.QUOTA_EXCEEDED and fake.calls == []
    finally:
        c._batch_lock.release()
    await asyncio.sleep(0)


def test_client_refuses_a_parse_bundle():
    with pytest.raises(AiServiceError):
        TranslateClient(translate_config(_cfg(), "most-wi-motion-parse-poc006"))


async def test_every_batch_item_and_translation_carries_the_unreviewed_mark():
    fake = Fake()
    res = await _client(fake).translate_batch(ITEMS)
    assert all(r.semantics == "machine_unreviewed" for r in res.items)
    assert (await _client(Fake()).translate("拿起", source="zh", target="en")).semantics == "machine_unreviewed"
    assert (await _client(Fake()).translate_plain("拿起", source="zh", target="en")).semantics == "machine_unreviewed"


async def test_output_is_stripped_of_display_spoofing_characters():
    fake = Fake()
    _mutate(lambda o: o["items"][0].update(translation="Take\u202e evil\x9b[2J\u200b done",
                                           glossary_missing=["a\u202eb"]))(fake)
    r = (await _client(fake).translate_batch(ITEMS)).items[0]
    assert r.translation == "Take evil[2J done" and r.reports["glossary_missing"] == ["ab"]


async def test_oversized_report_is_truncated_for_that_item_only():
    fake = Fake()
    _mutate(lambda o: o["items"][0].update(preserve_missing=[f"{i}" + "x" * 300 for i in range(80)]))(fake)
    res = await _client(fake).translate_batch(ITEMS)
    rep = res.items[0].reports["preserve_missing"]
    assert len(rep) == 50 and all(len(x) <= 200 for x in rep) and res.items[1].status == "ok"


async def test_batch_response_with_http_200_on_submit_is_rejected():
    fake = Fake()
    fake.submit_status = 200
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.REQUEST_REJECTED  # 只收 202；其他狀態不當成受理


async def test_batch_open_circuit_does_not_call():
    fake = Fake()
    br = CircuitBreaker(threshold=1)
    br.record_failure()
    with pytest.raises(AiServiceError) as e:
        await _client(fake, breaker=br).translate_batch(ITEMS)
    assert e.value.kind is AiServiceErrorKind.CIRCUIT_OPEN and fake.calls == []


async def test_batches_do_not_overlap():
    """契約 §10.11：同一個 client 同時只送一個批次。"""
    import asyncio

    fake = Fake()
    client = _client(fake)
    await asyncio.gather(client.translate_batch(ITEMS), client.translate_batch(ITEMS))
    submits = [i for i, c in enumerate(fake.calls) if c[1].endswith("/runs")]
    reads = [i for i, c in enumerate(fake.calls) if c[1] == "/v1/flows/runs/run1"]
    assert len(submits) == 2 and reads[0] < submits[1]


async def test_batch_unsafe_optional_provenance_text_is_dropped_not_trusted():
    fake = Fake()
    _mutate(lambda o: o["items"][0].update(model_served="bad value!"))(fake)
    res = await _client(fake).translate_batch(ITEMS)
    assert res.items[0].model_served is None


def test_validate_config_blocks_a_bundle_of_the_wrong_kind():
    from ddm_v2.ai_integration.config import validate_config
    from ddm_v2.ai_integration.schema import TEXT_TRANSLATE

    validate_config(_cfg(), kind=TEXT_TRANSLATE, resolver=lambda h, p: ["10.0.0.9"])
    with pytest.raises(AiServiceError) as e:  # 翻譯 bundle 設成解析 bundle
        validate_config(_cfg(), resolver=lambda h, p: ["10.0.0.9"])
    assert e.value.upstream_code == "bundle_kind_mismatch"
    with pytest.raises(AiServiceError) as e2:  # 解析 bundle 當翻譯
        validate_config(translate_config(_cfg(), "most-wi-motion-parse-poc006"), kind=TEXT_TRANSLATE,
                        resolver=lambda h, p: ["10.0.0.9"])
    assert e2.value.upstream_code == "bundle_kind_mismatch"


def test_idempotency_key_changes_with_the_utc_day():
    """ai_service 對超過 24 小時窗口的同 key 回 500（2026-12-14 實測）：隔天必須是新 key。"""
    from ddm_v2.ai_integration.translate import batch_idempotency_key

    items = validate_items(ITEMS)
    k1 = batch_idempotency_key("most", BUNDLE, items, [], day="20261214")
    assert k1 == batch_idempotency_key("most", BUNDLE, items, [], day="20261214")
    assert k1 != batch_idempotency_key("most", BUNDLE, items, [], day="20261215")
    assert k1.startswith("most-20261214-") and len(k1) <= 255


@pytest.mark.parametrize("env", [
    {"contract_version": "text-translate-v1"},
    {"status": "running"},
    {"run_id": ".."},
    {"run_id": None},
    {"output": None},
])
async def test_sync_envelope_that_does_not_match_is_rejected(env):
    fake = Fake()
    orig = fake.handler

    def handler(req: httpx.Request) -> httpx.Response:
        r = orig(req)
        if req.url.path.endswith("translate_text_sync/runs"):
            body = json.loads(r.content)
            body.update(env)
            return httpx.Response(200, json=body)
        return r
    c = TranslateClient(_cfg(), transport=httpx.MockTransport(handler), resolver=lambda h, p: ["10.0.0.9"],
                        sleep=_no_sleep, jitter=lambda: 0.0)
    with pytest.raises(AiServiceError) as e:
        await c.translate("拿起", source="zh", target="en")
    assert e.value.kind is AiServiceErrorKind.CONTRACT_MISMATCH


@pytest.mark.parametrize(("status", "kind"), [(422, AiServiceErrorKind.REQUEST_REJECTED),
                                              (503, AiServiceErrorKind.UPSTREAM)])
async def test_sync_http_errors_are_classified(status, kind):
    fake = Fake()
    fake.single_status = status
    with pytest.raises(AiServiceError) as e:
        await _client(fake).translate("拿起", source="zh", target="en")
    assert e.value.kind is kind


def test_idempotency_day_must_be_eight_digits():
    from ddm_v2.ai_integration.translate import batch_idempotency_key

    with pytest.raises(TranslateInputError):
        batch_idempotency_key("most", BUNDLE, validate_items(ITEMS), [], day="2026-12-14")
