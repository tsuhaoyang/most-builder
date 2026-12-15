# 領域索引：nlp-compiler — NL→MOST 編譯器與 planner（外部 AI 入站防腐）

## 一句話
自然語言 → MOST cycle 的編譯（數量政策對 TMU 中性）＋受限 LLM planner；LLM 不是規則權威。

## 權威文件
- [ADR-037](../decisions/ADR-037-ai-service-integration.md)（2026-11-14 accepted：LLM 改接外部 ai_service，修訂 ADR-033 D2。**S1 已完成**：MOST 內的 LLM planner 已移除，nl-draft 一律走 `rule_based`；S2 已完成 `src/ddm_v2/ai_integration/`（port、client、mapper、fake，**尚無路由使用**）；接上 nl-draft（S3 起）**規劃中**）
- [ADR-033](../decisions/ADR-033-llm-planner-scope-narrowing.md)（LLM planner 範圍收斂；被 ADR-037 部分修訂）
- ⚠️ `most_compiler`（policies/compile）有 ADR-033；但 **`nlp/**` 的 lexicon／linking／routing／rule_based 無單一權威規格，現況以程式為準**（見 `docs/BACKLOG.md` **BL-DOC-2**）。

## 翻譯 client（ADR-040 V5 第一刀，2026-12-12）
`src/ddm_v2/ai_integration/translate.py` 的 `TranslateClient`（單筆走同步 flow `translate_text_sync` 附規則回報，路徑 A 單筆保留為 `translate_plain`；批次）接 ai_service 的 bundle `most-text-translate-poc001`。譯文是機器翻譯待覆核、不進 TMU；ai_service 輸出當不可信輸入；批次同時只送一個，`idempotency_key` 帶 UTC 日期（ai_service 已於 2026-12-14 修正超過 24 小時同 key 回 500 的問題；日期保留，不依賴對方窗口行為，代價是跨午夜重送多跑一次；並發同 key 的 409 歸 `request_rejected`、該次降級、使用者再按一次即可；2026-12-15，依審查建議，Howard 授權）；單筆同步 flow 無 idempotency_key，5xx 重送可能重複計費；該筆 `status=failed` 視為該筆失敗、不降級整次（2026-12-14，依審查建議，Howard 授權）。第二刀（2026-12-13）已接線詞彙名稱 `name_en` 翻譯：`vocab_translation_service`、`POST /vocab/translate-names`（analyst）、側表 `i18n_review_state` 狀態、候選物件面板按鈕；外送須同時開 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED`，額度 `TranslateGuard`；工具詞彙不翻。第三刀（2026-12-15，依審查建議，Howard 授權）加背景 worker `vocab_auto_translate`，自動翻候選物件（非工具、`name_en` 為空）的英文名：每 30 秒一輪、每輪 ≤ 20 筆，退避 10 分鐘、滿 3 次不再自動翻，每日額度留一半給人工；`DDM_AI_TRANSLATE_AUTO`（預設開）只管 worker 啟動，外送仍須兩個開關都開；只寫「機器翻譯、待覆核」的文字，覆核仍是人。第四刀（2026-12-15，依審查建議，Howard 授權）同一個 worker 每輪再翻工時表 WI 文字（`wi_group`、`sub_activity`）：`wi_text_translation_service` 把草稿與已核准工時表列上含漢字的句子登記進翻譯記憶表 `wi_text_translations`（最多每 5 分鐘一次、每次 ≤ 500 句；編輯區草稿不登記），每輪批次翻 20 句，退避與次數上限同候選物件，額度與候選物件共用（每日留一半給人工）；譯文清理比詞彙多拒 `-` 開頭與長度比。外送範圍與限制見 `domains.yaml` 的 `nlp-compiler` invariants、[ADR-040](../decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) 的「V5 第一刀完成狀態」、「V5 第二刀完成狀態」、「V5 第三刀完成狀態」、「V5 第四刀完成狀態」與「V5 同步單筆與 checkpoints 追記」與 [ADR-037](../decisions/ADR-037-ai-service-integration.md) D7。

## 決策（相關 ADR）
- [ADR-033](../decisions/ADR-033-llm-planner-scope-narrowing.md) — LLM planner 範圍收斂、QuantityPolicyV2（被 ADR-037 部分修訂）
- [ADR-040](../decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) — D4 雙語；V5 翻譯 client 與詞彙名稱翻譯
- [ADR-037](../decisions/ADR-037-ai-service-integration.md) — 外部 ai_service 整合：port／adapter、逐項採用、RBAC 與外送範圍（規劃中）

## 程式入口
- 路徑：`src/ddm_v2/most_compiler/**`（`compile.py`、`policies.py`、`engine_gate.py`、`intermediate.py`）、`src/ddm_v2/nlp/**`（`lexicon.py`、`linking.py`、`routing.py`、`rule_based.py`、`normalization.py`、`quantities.py`、`inbound_guard.py`（入站防腐層）、`plan_request.py`（索取契約）、`contracts.py`…）、`src/ddm_v2/services/v2/{wi_ai_service,ai_review_service,parse_job_service,parse_job_worker,vocab_translation_service,vocab_auto_translate,wi_text_translation_service}.py`、`src/ddm_v2/api/routes/v2/{nl_draft,parse_jobs,ai_review}.py`、`src/ddm_v2/models/v2/ai_ops.py`
- graphify 錨點：`compile`、`resolve_multiplier`、`QuantityPolicyV2`、`inbound_guard`、`rule_based`、`engine_gate`
- `graphify explain "<anchor>"` 展開。

## 吃哪些欄位／狀態
- 編譯輸出：中繼 `PlannedAction` → CycleIn；`QuantityPolicyV2` 回 `(frequency, repeat_count, reasons)`（對 TMU 中性）。
- planner：現況只有 `rule_based.py`（MOST 內 LLM planner 已依 ADR-037 移除）；外部 planner 的回應經 `inbound_guard.py` 剝除與驗證；`engine_gate` 擋不合法序列。
- nlp 內部（**無 spec，以程式為準**）：lexicon 來源、linking、routing（rule_based vs llm）門檻、normalization、quantities 解析。

## 不變量
見 `docs/agent-team/domains.yaml` domain `nlp-compiler` 的 `invariants`（單一權威，本索引不重抄）。

## 測試與已知缺口
- 測試：`tests/unit/test_compile*.py`、`test_engine_path*.py`、`test_rule_plan_language.py`、`test_planner_request_schema.py`、`tests/integration/test_nl_draft*.py`、`test_parse_job*.py`；`scripts/gold_eval` 類。
- **缺口（BL-DOC-2）**：`nlp/**`（lexicon/linking/routing）行為只在程式，AI 路徑無文件。補 spec 需另行排程核准。
