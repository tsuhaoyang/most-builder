"""詞彙翻譯測試共用的假 ai_service client（duck-typed TranslateClient）與 runtime。"""
from __future__ import annotations

import uuid

from ddm_v2.ai_integration.errors import AiServiceError, AiServiceErrorKind
from ddm_v2.ai_integration.translate import BatchItemResult, BatchResult, Translation
from ddm_v2.ai_integration.translate_runtime import TranslateGuard, TranslateRuntime


def _u(s: str) -> str:
    return f"{s}{uuid.uuid4().hex[:6]}"


class FakeClient:
    def __init__(self, mapping: dict[str, str] | None = None, *, error: AiServiceErrorKind | None = None, hook=None) -> None:
        self.mapping = mapping or {}
        self.error = error
        self.hook = hook
        self.calls: list[tuple[str, list[str], list]] = []
        self.single_fails = False
        self.single_reports: dict[str, list[str]] | None = None

    async def translate(self, text, *, source, target, glossary=(), **kw):
        self.calls.append(("single", [text], list(glossary)))
        if self.error:
            raise AiServiceError(self.error)
        if self.hook:
            await self.hook()
        if self.single_fails:
            raise AiServiceError(AiServiceErrorKind.MODEL_OUTPUT_INVALID, upstream_code="SCHEMA_VALIDATION_FAILED")
        return Translation(text=self.mapping.get(text, "Thing"), prompt_variant="zh2en", prompt_version="zh2en",
                           model_served="qwen2.5:7b", run_id="run-1", reports=self.single_reports)

    async def translate_batch(self, items, *, glossary=(), **kw):
        self.calls.append(("batch", [i.text for i in items], list(glossary)))
        if self.error:
            raise AiServiceError(self.error)
        if self.hook:
            await self.hook()
        rs = []
        for i in items:
            t = self.mapping.get(i.text)
            rs.append(BatchItemResult(
                item_id=i.item_id, status="ok" if t is not None else "failed", translation=t,
                error_code=None if t is not None else "SCHEMA_VALIDATION_FAILED", prompt_variant="zh2en",
                prompt_version="zh2en", model_served="qwen2.5:7b", provenance_id=f"p-{i.item_id}",
                reports={"glossary_missing": ["x"]} if t == "Chassis" else {}))
        return BatchResult(run_id="r", job_id="j", items=rs, ok_count=0, failed_count=0, latency_ms=1.0, polls=1)



def _rt(client: FakeClient, *, per_minute: int = 1000, daily: int = 10000) -> TranslateRuntime:
    return TranslateRuntime(client=client, guard=TranslateGuard(per_user_per_minute=per_minute, daily_budget=daily),  # type: ignore[arg-type]
                            enabled=True, available=True, bundle_code="most-text-translate-poc001")
