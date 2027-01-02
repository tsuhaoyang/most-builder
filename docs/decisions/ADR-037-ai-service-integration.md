# ADR-037：WI AI Parser 改接外部 ai_service——MOST 只保留確定性管線與審核

## 狀態

🟢 **accepted**（2026-11-14，Howard 核可：merge PR #4 後指示繼續）。取捨由 Howard 於 2026-11-14 逐項裁決（見 §7）。
§6 的既有文件回寫隨本次核可一併進行。實作依 [實作計畫](../roadmap/ai-service-integration-plan.md) 分階段推進。

- **追記（2026-12-12，ADR-041，Howard 核可）**：D4 改為 AI 與匯入內容逐列顯示、可逐列修改，最後一次確認全部；有擋下檢查的列一定要人處理過才能確認；`wi_ai_auto_enabled` 仍硬關。見 [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md)。
- **加註（2027-01-01，ADR-049）**：「逐列修改」有一個例外：按「採用：這一句做 N 次」時，同一句同一物件的列一起改成 `frequency`＝N（一起改是 Howard 2026-12-31 裁決）。限同一次解析、只改 `frequency`、只有條件全部成立才給（白名單）、按之前列出會改哪幾列、不解除 `ai_unknown_code` 的擋下（這些限制是實作決定）。
- **關聯**：[ADR-015](ADR-015-nl-parsing-in-scope.md)（NL 解析在範圍內）、
  [ADR-020](ADR-020-simo-contribution-semantics.md)（SIMO 貢獻語意）、
  [ADR-025](ADR-025-import-template-matching-p2.md)（逐列採用）、
  [ADR-026](ADR-026-wi-ai-parser-pipeline-boundary.md)（AI bounded context；§3 批次不得繞過逐列採用）、
  [ADR-027](ADR-027-domain-evolution-versioning-and-ai-readiness.md)（§2 revision 樂觀鎖、§5 review event＋outbox、§7 物理拆分條件）、
  [ADR-030](ADR-030-in-process-parse-worker-topology.md)（parse worker 拓撲，proposed）、
  [ADR-031](ADR-031-spatial-layout-and-distance-acquisition.md)（D4 數值出處）、
  [ADR-033](ADR-033-llm-planner-scope-narrowing.md)（LLM 職責收窄；本 ADR 修訂其 D2，見 D3）、
  [ADR-034](ADR-034-language-aware-error-contract.md)（錯誤信封）、[ADR-032](ADR-032-bilingual-ui-and-data-label-layer.md)（i18n 對稱）、
  [ADR-035](ADR-035-lb-projection-layer-and-motion-decomposition.md)（D4 QuantityPolicyV2）。
- **對應 ai_service 端**：`~/workspace/ai_service` 的 ADR-001（服務邊界；D1(e) 要求本 ADR 宣告 ADR-027 §7 觸發成立）、
  ADR-004（身分）、ADR-007（jobs）、ADR-011（flow step 與非同步 flow run，draft）、`docs/specs/e2e-wi-motion-poc.md`（WI→motion 抽取 schema）。
  接口以其 `docs/api/openapi.json` 為權威，本 ADR 不重述欄位。
- **實作計畫**：[roadmap/ai-service-integration-plan.md](../roadmap/ai-service-integration-plan.md)。

---

## 1. 脈絡

MOST 內有一套 in-process 的 LLM planner（`nlp/llm_client.py`、`nlp/prompts/*`、`nlp/llm_planner.py`），
由 `DDM_WI_AI_ENABLED` 控制，正式環境預設關閉。LLM 抽取已另起 repo `ai_service` 實作
（`POST /v1/llm/structured-completion`、bundle registry、provenance、lane 准入），MOST 不應再維護第二套 prompt 與 provider。

ai_service 對一句 WI 回傳 `motions[]`，每個 motion 含 `hand`、`seq_kind`、`sub_activity`、`object`、`slots`。
slot 值是 rule-set 的 **slot code**（例 `g_pick_sel`、`p_hold`），A 位置回語意量 `{kind, magnitude_cm|deg}`。
**不回 index、不回 TMU、不收也不回數量**（ai_service ADR-001 D6／D11；Excel 的 Qty 不在其白名單）。
這與 ADR-033 D2「LLM 只回角色片語，slot 由 MOST 的 `SlotLinker` 對映」不同（見 D3）。

ai_service 仍在開發：批量 flow（`wi_motion_parse`、202＋job）只存在於其 draft ADR-011；bundle 皆為 experimental；
code 清單是 bundle 內的 rule-set 複本，MOST 改 rule-set 不會自動同步；身分模型（ForwardAuth）尚未落地。

## 2. 決策

### D1 宣告 ADR-027 §7 物理拆分條件成立；LLM 歸 ai_service

ADR-027 §7「達條件再物理拆分」的條件已成立：GPU 與大型依賴、release cadence 與 MOST 不同。
ai_service 即 ADR-026 所稱的 `wi-ai-api`。責任切分如下：

| 能力 | 歸屬 |
|---|---|
| prompt、provider、model、bundle 治理、LLM 層 eval | ai_service |
| 把 WI 語句拆成 motion 草稿並給 code 與語意量 | ai_service（**只是建議**） |
| Excel／CSV 解析、批次切分、只送語句 | MOST |
| code 合法性、數量（QuantityPolicyV2）、距離、TMU、index、link／compile／engine_gate／routing | MOST（單一權威引擎） |
| 審核、人工修改、落盤、RBAC、稽核 | MOST |

MOST 內的 LLM 專屬程式移除：`llm_client`、`prompts/*`、`LLMClientPort`／`LLMRawResponse`、`LLMPlannerAdapter`。
確定性元件全部保留，並搬到不依賴 LLM 的位置：`most_compiler/*`、`policies.resolve_multiplier`、`engine_gate`、
`nlp/{linking,lexicon,quantities,normalization,routing,rule_based,rule_plan_adapter,gold_eval,contracts}`、
`llm_planner._parse_sanitize_validate` 與 `_sequence_orders_contiguous`（改作入站防腐層）、`PlannerError`、
`plan_v2_schema.PlannerRequest`（索取契約）、`planner_eval` 的脫敏函式。
舊 `ai_parse_runs`（`kind='llm'`）列必須仍可讀取與重播；凍結列舉不得收窄。逐項清單見實作計畫 §2。

### D2 Port＋adapter 隔離；ai_service 不可用時降級

- MOST 定義 `WiParserPort`：輸入 `{item_id, wi_statement, source_lang, context}`，輸出
  `{item_id, status, motions[], error, provenance}`。第一個 adapter 逐句呼叫 `structured-completion`；
  ai_service 的批量 flow 落地後只換 adapter，port 與下游不動。
- bundle code、`json_schema` 複本、lane 放設定，不寫死在業務邏輯；`json_schema` 複本記 hash 以偵測漂移。
  - 追記（2026-11-27，poc004 切換準備，依審查建議，Howard 授權）：複本現為 bundle code→複本表（`schema.py` 的 `SCHEMAS`，`poc003` 與 `poc004` 各一份，各記 sha256 與來源 commit）；沒有複本或 hash 不符時啟用即擋（`bundle_schema_missing`／`bundle_schema_hash_mismatch`）。切換程序見 `docs/roadmap/ai-service-integration-plan.md` 落差第 8 項。
  - 追記（2026-12-04，poc005 切換，依審查建議，Howard 授權）：`poc005` 與 `poc004` 只差模型，共用 `poc004` 的約束版複本（`SCHEMAS` 表兩個 key 指向同一份；上游分岔時拆成獨立複本）。
  - 追記（2026-12-11，poc006 切換，依審查建議，Howard 授權）：`poc006` 有獨立複本 `wi-motion-parse-v2.constrained.schema.json`（sha256 `738bfc9e…`，ai_service main `658d5d4`），登記在 `SCHEMAS`；欄位用途見 ADR-040 V6。
  - 追記（2026-12-17，poc007 切換，依審查建議，Howard 授權）：`poc007` 有獨立複本 `wi-motion-parse-v3.constrained.schema.json`（sha256 `e6b328bb…`，ai_service `6ee900d`），`SCHEMAS` 條目帶 `derive_inferred=True`：輸出沒有 `from_inferred`／`to_inferred`，「推定」由 MOST 的 mapper 拿 from／to 與實際送出的原句比對後自行判斷，不信模型自報（細節與限制見 ADR-040「V6 追記」）。
- 測試以 fake ai_service server 為主（依 openapi.json 快照與真服務錄製的 golden 回應），CI 不連真服務。
- ai_service 不可用（逾時、5xx、429、契約不符、bundle 不可跑、熔斷開啟）時，`nl-draft` 照舊回 200 並走 `rule_based`，
  人工建表完全不受影響。`nl-draft` 維持同步，不改成 202。降級訊息不帶內部 URL 與錯誤細節。
- ai_service 的錯誤依 `error.code` 映射到 MOST 錯誤碼，走 ADR-034 信封，zh-TW／en 訊息對稱（ADR-032）。
- 外部失敗降級時（2026-11-22 追記，Howard 核可），回應的 `ai_error` 是粗粒度版：維運類分類（`misconfigured`、`auth`、`deployment`、`request_rejected`、`contract_mismatch`、`internal_error`、`bundle_not_runnable`）不帶 `upstream_code`；完整版只在 `ai_parse_runs.error` 與 log。
- **NO_MOTION 分類與降級原因欄位（2026-11-24，真實量測後，Howard 核可；加法）**：
  - ai_service 回 200 且 `motions` 是空陣列（schema 允許）時，mapper 拋 `AiServiceErrorKind.NO_MOTION`（`upstream_code="NO_MOTION"`），取代舊的 `contract_mismatch`／`motions_empty`。不重試、不計入熔斷失敗次數，降級到 `rule_based`。它不是維運類，所以回應看得到 `upstream_code`（上一條的維運類清單不含它）。降級結果不進快取，同一句重送會再外送。
  - `POST /worksheets/{id}/drafts/from-sentence` 的回應 `ai.reason`（`error_kind`、`upstream_code`；維運類不帶 code）說明降級原因。前端依 `error_kind` 顯示 zh-TW／en 對稱文案，不認得的值（含維運類）顯示通用說明。`ai.reason` 是成功回應內的欄位，不走 ADR-034 錯誤信封碼；`QUOTA_EXCEEDED` 有對應文案。
- 新開關命名為 `DDM_AI_SERVICE_ENABLED`，不沿用 `DDM_WI_AI_ENABLED`，避免舊環境的 `true` 在新路徑完成前意外啟用。
- **D8 守門新增的 port 欄位與錯誤分類（2026-11-20 追記，Howard 核可；加法）**：
  - `WiParseRequest` 新增 `actor`（觸發者）與 `scope`（single-flight 隔離範圍，例：site id）兩欄，只給 MOST 端的配額與合併使用，**絕不外送**（有測試鎖定外送 body 的 keys；與 D7「不送員工編號」一致）。
  - 內部錯誤分類新增 `QUOTA_EXCEEDED`（並行等不到許可、每人每分鐘、每日預算）。不列入可重試，也不計入熔斷失敗次數。
  - `actor`／`scope` 缺漏、`context` 含白名單外的鍵，是呼叫端 bug，守門層拋 `ValueError`（不能讓「沒有身分」變成「不受配額限制」）。
  - mapper 對不預期的回應形狀拋任何例外（`AiServiceError` 以外），adapter 轉成該筆 `failed`，`error_kind=CONTRACT_MISMATCH`、`upstream_code=MAPPER_REJECTED`，不讓例外穿出 port；同時記一筆 WARNING log，讓 mapper bug 對維運可見。log 訊息只帶例外類別名稱，不寫入語句與回應內容。
  - `QUOTA_EXCEEDED` 目前只是 MOST 內部分類。S3 接到路由而需要對外報錯時，必須登記 ADR-034 信封碼並補 zh-TW／en 對稱文案（ADR-032）；目前前端沒有這組文案。
  - **持久快取鍵加版本（2026-11-24，真實量測後，Howard 核可）**：外部 run 的 `ai_parse_runs.input_hash` 另含 ai_service 最近一次外送成功的 run 所回報的 `prompt_version`、`model_served`。實際回應的版本與最近一次不同時，以實際版本記這筆，之後的查詢就對到新版本。不設 TTL。已知限制：版本變更要等任一新句子外送後才發現；上線當次舊快取一次性 miss；多版本交替（canary）時快取會抖動，且可能以 `raced` 重播舊結果；`ai_parse_runs` 日後可加 `(bundle_id, created_at)` 索引。

### D3 ai_service 選的 slot code 只當候選（修訂 ADR-033 D2）

（Howard 2026-11-14 裁決選 (a)）

**入站形狀**
- mapper 對回應做欄位 allow-list，未知欄位丟棄不透傳；每句 motion 數與自由文字欄位（`object`、`sub_activity`）長度設上限。
- slot code 進 plan 時放在**新增的候選欄位**（帶來源＝`ai_service`），不直接填 `SlotCandidateSet.chosen`，不繞過 linker。
- MOST 仍以確定性 linker 對該句產生自己的候選。兩者一致 → 採用；不一致或 linker 無結果 → 以 ai_service 的 code 為候選，
  新增 routing reason 標審核，**不得自動採用**。未知 code（不在目標 rule-set）一律拒收並標審核。
  - **linker 比對第一版延後到 S4**（2026-11-22，Howard 核可）：ai_service 的 motion 切法不一定對得上 MOST 的 action 切法，
    第一版不比對，所有 AI motion 一律標 `ai_source_no_evidence`，一律人工審核（reason 名稱見 D4）。
- ai_service 的回應沒有 evidence span，ADR-033 D3 的字面子字串不變式在此路徑不適用；因此此路徑的 motion 一律經人工採用（D4），
  不存在自動落盤。
- `return` 型 A 位置在 compile 尚無對應分支：mapper 保留語意並標審核，不臆測格位。

**驗證**
- 候選 code 必須通過：存在於**目標 worksheet 的 rule-set**（`default_rule_set_id`，不是「當前 active」）→ compile → engine_gate。
- **可接受的 motion**：plan 完整（`complete=True`）、`compute_cycle` 通過、engine_gate 無 high 級問題。其餘只能人工補齊並重驗後才可接受。
  - **預覽不是依據**（2026-11-22 澄清，不修訂本條）：S3 的預覽 draft 是用 ai_service 候選的複本算的（`chosen` 恆為 None，`preview_drafts`），
    其 `complete` 與引擎結果**不得**作為「可接受的 motion」的依據。人工採用（實作計畫 S4）必須由人寫入 `chosen`，再重跑 compile 與引擎（含 engine_gate），不得沿用預覽。
  > **2026-11-24，W3，依審查建議，Howard 授權（W3 追記，ADR-038 D3）**：在工作區，「人按確認」就是這裡的人工採用（取代「人寫入 `chosen`」的機制；`ai_candidates` 的 `chosen` 仍為 null，只供顯示）。寫入時 `compute_rows_for_save` 以目標工時表規則版本重算，等價 engine_gate（其唯一拒絕條件是 `compute_cycle` 丟 `SequenceError`）。`parse_snapshot.complete` 只是提示：不完整且 cycle 未被人改 → 409 `DRAFT_INCOMPLETE`。預覽 draft 仍不是依據。同一規則也套用在 `rule_based` 草稿。細節見 [ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md) D3 的 W3 追記。

**不採信的欄位**
- `hand`、`seq_kind` 不採信。手別來源依序為 Excel 欄、使用者輸入、MOST 確定性解析；ai_service 的值只作提示，不一致時標審核。
  > **2027-01-02 加註**：先前單句輸入一律送編輯器預設的「右手」，第三順位從未生效。現在沒有主動選就送空值；後端 `nlp/hands.py` 依句子判斷（以下是實作決定）：
  > - 只認「手」後面緊接動作詞、明確的連接（「左手把…」），或句尾、標點。位置與零件名稱（右手旁、右手區、左手件、左手手套、left hand side）不是手別。
  > - 寫了手別的子句只管它對應的那一列，不套用到整句：「左手扶住機殼，鎖附 4 顆螺絲」只有扶的那列填左手。單列、或只有一個子句時照填；後面的子句只是把同一個物件放下、而且由同一列表示時也照填（「左手拿起蓋板，放到治具上」）。
  > - 看不懂就整句留空並提醒（`hand_unclear`）：手是交接的起點或終點（放到左手、交給右手）、「左、右手」、有「各」的雙手句、「一手…」、「不可用左手」，以及動作詞後三個字內是區、台、位、件、盒，可能是名稱的（左手取料區、右手操作台、左手安裝件）。「拿零件」「放到工位」仍算清楚。
  > - Excel 或使用者選的和句子不同時，用選的並提醒（`hand_differs`）。這兩種提醒算待處理、不擋確認、可以略過。
  > - 句子沒寫、也沒選：手別空著，草稿上標「手別未填」（`hand_missing`，不算待處理），可以在抽屜補。空手別可以寫入，敘述不寫手，TMU 不受影響。雙手的判斷看句子與手別欄，空手別不算雙手。
- AI 不產生 SIMO：mapper 一律輸出 `simo_group_id`、`simo_with_row_id` 為 null（ADR-020）；SIMO 只能由人標。

**數值與出處**
- `magnitude_cm|deg` 只作提示，**不得寫入 `role.value`**。人工確認或填寫的距離、數量，以**獨立的出處欄位**進入：
  值、來源（人工／DSX／AI 估計經人確認）、確認者、時間。優先序：人工 > DSX > AI 估計。
- 出處欄位以加法放在 plan 契約（`nlp/contracts`），不改 `tests/unit/_contract_freeze_v1.py` 的既有凍結值；舊 `ai_parse_runs` 重播與 `plan_metrics_n` 釘值不受影響。
- compile **不再讀 `role.value`** 作距離或秒數。句面抽取（`_evidence_distance_cm`）仍在，可能把全句的距離掛到別的 motion，
  由 `distance_unevidenced_review` 擋下，且此路徑本來就一律人工採用。
- 這依賴 ADR-033 P3 的前兩項（刪 `compile.py` 的 `_role_distance_cm` 與 `x_seconds` 讀值），**是單句階段的硬前置**，須過 `run_all.py`（GM=28／CM=29）。
  ADR-033 P3 的第三項（補 `a6`／CM `a0`）不在前置內：首輪 `return` 型 A 位置一律標審核，且不得宣稱 ADR-033 P3 已全部完成。
- 帶出處的人工數值不觸發 `distance_unevidenced_review`／`quantity_unevidenced_review`；AI 估計值未經人確認前不進引擎（ADR-031 D4）。
- ADR-033 D1（LLM 不產數值）、D6（逐項降級）、D7（距離單一來源）維持，改為**入站不變量**。

### D4 單一管線，逐項採用，不設批次接受

四種流程（單句、批量、審核、人工修改）共用同一條管線：

```
Suggest(ai_service) → Map(mapper) → Validate(link/compile/engine_gate/routing) → ReviewItem → Decision → Commit
```

- 差別只在觸發者與同步／非同步。
- 採用一律**逐項**（ADR-025、ADR-026 §3；唯一例外見檔頭〈加註（2027-01-01，ADR-049）〉：採用「這一句做 N 次」時同一句同一物件的列一起改）。不提供「批次接受」（Howard 2026-11-14 裁決移除）；`wi_ai_auto_enabled` 維持硬關。
  審核畫面可一次顯示多項，但每項各自決定。審核畫面顯示原文，並標示「AI 建議，語意未經驗證」。
- 風險判斷沿用既有 `ROUTING_REASONS` 與 `confidence_band`；新增 reason（AI 來源無 evidence、code 與 linker 分歧、hand 分歧、未知 code、
  `return` 型 A 位置、AI 已展開成 N 個 motion、數量待指定）
  須同步 `test_contract_enum_freeze` 與 `routing._eligible_auto` 的 blocked 清單。`risk_level` 只作衍生顯示。
  - **已定案的六個 reason 名稱**（2026-11-22，S3 PR-A；皆在 `routing.ROUTING_REASONS` 與 `_eligible_auto` blocked）：
    `ai_source_no_evidence`（AI 來源無 evidence）、`ai_unknown_code`（未知 code）、`ai_return_a_position`（`return` 型 A 位置）、
    `ai_hand_hint_mismatch`（hand 分歧）、`ai_addon_truncated`（compile 一次只能掛一個 P addon，預覽只用第一個）、
    `ai_candidate_preview`（該 draft 是用候選算的預覽，`chosen` 仍空；經 draft.issues 進 routing reasons）。
  - **一次確認對 `ai_unknown_code` 的處理（2026-12-15，ADR-041 F2，依審查建議，Howard 授權）**：新工作區的「一次確認」是批次確認，所以 `POST /worksheets/{id}/work-rows/confirm` 以檢查 `ai_unknown_code`（擋下）擋掉帶此旗標、且該列還沒有 `human_edit` 紀錄的草稿，人先逐列改過才放行（2026-12-17 起，人也可在抽屜按「已核對」，記一筆 `human_edit` 的 `reviewed_ai_unknown_code` 事件，同樣視為人處理過；逐列手動、不批次、不自動，不改內容與 TMU；2026-12-17，依審查建議，Howard 授權）；逐項人工採用原則不變。見 [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md) §3.4 與〈F2 完成狀態〉。
  - **延後到 S4**：「code 與 linker 分歧」「AI 已展開成 N 個 motion」「數量待指定」三個 reason，與 D3 的 linker 比對同時做，第一版不新增。
  - **審核落點（2026-11-23，ADR-038 追記）**：審核佇列的落點是 [ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md) 的工作區編輯區（D3）；不再提供「採用到編輯器」捷徑。
  - **legacy slots 待決事項已關閉（2026-11-23，ADR-038 追記）**：實作計畫「路由開放前置條件」中 legacy slots 在首次與重播不一致的待決事項，由 ADR-038 D3 關閉（AI 結果不使用 legacy 相容欄位）。
  - **`ai_candidate_preview` 保留為 routing reason**（Howard 2026-11-22 裁決）：`CycleDraft` 沒有可放旗標的欄位，另加欄位會改到既有 rule 路徑的輸出，所以用 reason 表達「這份是預覽、不是決定」。
- 人工修改在 plan 層操作，改完由 MOST 重跑 link → compile → engine_gate，**不重新呼叫 ai_service**。
  首輪只做最小編輯：`set_slot`、`set_distance`、`set_quantity`（後兩者寫 D3 的出處欄位）。
  `set_slot` 的值不合 rule-set 或引擎範圍時，該項不可接受。拆分、合併等其他編輯延後。

### D5 首輪只落盤到 worksheet；走既有儲存路徑

（Howard 2026-11-14 裁決：採用後帶回編輯器；首輪只做 worksheet）

- **目標**：首輪只支援 worksheet（`wi_rows`／`most_cycles`）。motion_module 沒有 revision 欄位、建新版不比對基準版本，
  樂觀鎖與 stale 判定不成立，延後另開 ADR（屆時以 `current_version` 定義 CAS）。
  因此 MOST 工作台（workbench-v3，建在 motion_module 上）的 AI 單句也延後；首輪的單句入口在工時表編輯情境。
- **採用流程**：
  1. 審核服務在採用當下比對審核項的 `source_revision` 與 worksheet 目前 revision，以及審核項引用的列是否被改動或刪除；
     有變動即轉 `stale`，不允許直接採用。
  2. 前端把 N 個 motion 以 N 列**追加到表尾**（首輪不支援插入中間，避免打斷 level 鏈），level 欄留空，由人事後標註。
  3. 走既有 `save_worksheet` 落盤，帶 `base_revision` 做 compare-and-increment（ADR-027 §2）。
     409 時先重跑下列 stale 條件：成立才轉 `stale`，由人看差異後重新確認；不成立則前端重新載入 worksheet、以新的 `base_revision` 重送，
     審核項維持 pending。**不自動 rebase**。
  4. 審核項的 `accepted` 狀態與 `committed_wi_row_ids` 在 save 成功的**同一交易**內設定；追加後未存檔就離開，審核項維持 pending。
- **provenance**：`WiRowSaveIn` 以加法新增可選的 `review_item_id`。伺服器驗證該審核項屬於此 worksheet 與此使用者後，
  由伺服器設 provenance 為 `ai_external`；前端不得直接傳 provenance。`wi_rows.provenance` 的 CHECK 以加法 migration 擴充，downgrade 處理已有新值的列。
  審核項記錄每個落盤列的內容雜湊；之後的存檔中，`wi_row_id` 在 `committed_wi_row_ids` 內且雜湊未變的列，由伺服器維持 `ai_external`。
  （存檔是整份取代，不能靠 `updated_at` 判斷；同一雜湊也用於下列「引用列被改動」的判定。）
  > **2026-11-23，W1，Howard 核可（W1 追記，ADR-038）**：
  > - **整份存檔保留既有列來源的規則改為列 id 比對**：存檔時列 id 沿用的列，保留原 `provenance`、`source_import_id`、`source_module_id`、`source_module_version`；新 id 的列為 `manual`。**不再以「內容雜湊未變」判斷是否維持 `ai_external`**（上一段後半的雜湊條件由本條取代）。
  >   列是否被人改過（供 stale 判定「引用列被改動」）由 W3 另記內容雜湊處理，不靠 provenance。
  >   後果：人改過內容的 AI 列仍標 `ai_external`（過度標示，方向安全）。
  > - **「採用流程」的落盤入口由 ADR-038 的 `POST /worksheets/{id}/drafts/commit` 取代**（上面第 2、3 步的前端追加＋`save_worksheet`）。~~該端點~~ 2026-12-17 起該端點已移除，唯一入口是 `POST /worksheets/{id}/work-rows/confirm`（確認與寫入同一交易，ADR-041 §1、〈F5 追記：移除舊端點〉；依審查建議，Howard 授權）。落盤仍共用 save 的元件：revision CAS、`compute_rows_for_save`、`persist_computed_rows`、`finalize_content_change`，沒有第二套計算或寫入。
  > - **外部 AI 草稿（`source='ai_service'`）在 W3 補上 engine_gate 檢查前，寫入時 Fail-Fast 拒絕**（409，`field=source`）。
  > **2026-11-24，W3，依審查建議，Howard 授權（W3 追記，ADR-038 D3）**：
  > - **W1 追記的「外部 AI 草稿在 W3 補上 engine_gate 檢查前 Fail-Fast 拒絕」已移除**，由上列 D3 的 W3 追記取代。
  > - **stale 條件在草稿層實作兩個**：工時表 `default_rule_set_id` 改變（`rule_set_changed`）、來源 Excel 列 `input_hash` 改變或被刪（`import_row_changed`）→ 409 `DRAFT_STALE`，整筆寫入作廢，草稿退回 pending 並記 `stale_reason`。（2026-12-17，依審查建議，Howard 授權：`work-rows/confirm` 會在同一交易內重設 `pending` 草稿的比對基準，故 `DRAFT_STALE` 只適用舊流程留下的 `confirmed` 列；確認前的「來源已變」提示檢查列為後續 PR，尚未做。）「引用列被改動」不適用（草稿追加表尾）。
  > - **provenance**：`ai_service` → `ai_external`；來自 Excel 列的 `rule_based` 草稿 → `imported`（帶 `source_import_id`）；其餘照 W1。
  > - Excel 批量的外部 AI 與 D6 的 Excel 數量權威延後到 W3b（見 [交付計畫](../roadmap/adr-038-delivery-plan.md)）。
- 一句 N 個 motion → N 列 WiRow＋N 個 cycle（`most_cycle.wi_row_id` 1:1 不變）。審核項的落盤參照存 `wi_row_id` 陣列（cycle id 每次存檔重建，不可作參照）。
- **TMU**：審核預覽與落盤都用 `compute_rows_for_save` 與目標 worksheet 的 rule-set；審核畫面的值標為預覽，以落盤結果為準。
- **stale 條件**：目標 worksheet 的 `default_rule_set_id` 改變；process_version 非 draft；目標被刪除；
  `source_input_hash` 改變；審核項引用的列被改動（內容雜湊不同）或刪除。一般的存檔（revision 遞增但未動到引用列）不觸發 stale。clone 不搬移審核項。
- **wi_group**：同一句拆出的 N 列共用同一 wi_group。來源依序為 Excel 欄、使用者輸入、該句原文；
  超過 `WiRowSaveIn.wi_group` 上限（200 字）時截斷並標示，與現行 `AiDraftPanel` 的預設規則統一。
  > 2026-11-24，W4，依審查建議，Howard 授權：`AiDraftPanel` 已於 W4 移除；截斷規則由後端 `from-sentence` 實作（`parse_snapshot.wi_group_truncated`），見 ADR-038 D3 W3／W4 追記。

### D6 Excel 批量：只送語句；數量歸屬規則

- MOST 解析 Excel，只把 `description` 欄送出；超過 `MAX_PARSE_TEXT_CHARS` 的列不外送（沿用現行標 review 規則）。
  批量與既有 `/imports/{id}/parse-jobs` 合併為同一張 job 表；超過單批上限時自動切批，單次匯入另有總列數上限。
- 時間一律由 MOST 引擎由 TMU 換算（TMU × 0.036）。Excel 的觀測工時只留在整句層級作參考（例：「引擎合計 3.2 秒，觀測 3.5 秒」），
  不分配到 motion（現行存檔本來就以引擎秒數覆蓋 `raw_seconds`，`worksheet_service.py`）。
- **數量**：Excel 數量欄為權威，以 `quantity_source=excel` 的出處進入（D3），不觸發 `quantity_unevidenced_review`。
  MOST 依序判斷歸屬並**預填**（仍逐項審核，不存在自動落盤），結果經 QuantityPolicyV2（持工具→`repeat_count`，否則→`frequency`）：
  1. 句中有數量詞且數字與 Excel 一致 → 套到 `object` 對得上被修飾物件的 motion，其餘 motion 為 1。
  2. 句中無數量詞 → 視為整句重複：~~預填到 `process`、`move_place` 類 motion；其他類型（如抓取）不預填，標審核由 IE 指定，
     審核畫面顯示「其餘 motion 未套用」。~~
     ~~（`resolve_frequency` 只對這兩類套用整數 N；Howard 2026-11-14 裁決。）~~
     （已由下方 2026-12-29 追記取代：所有動作類型都預填。）
  3. AI 已把數量展開成同物件的多個 motion（個數＝Excel 數量）→ 不自動放行，標審核並註明「AI 已展開成 N 個 motion」，
     由 IE 選擇保留展開或合併成一個 motion 加數量。（兩者 TMU 相同，但 LB task 數不同；Howard 2026-11-14 裁決。）
  4. 其他（對不到、多個候選、句中數字與 Excel 不一致）→ 不猜，標審核，由 IE 指定。

  每項結果都顯示套用依據（例「Excel 數量 2 → motion 2，依據：規則 1」），IE 可改。

  > **2026-11-24，W3b，依審查建議，Howard 授權（D6 數量落地，ADR-038 W3b）**：
  > - 落在草稿層 `apply_excel_quantity`：預填草稿的 `frequency`，`parse_snapshot.quantity` 記 `excel`（Excel 值）、`rule`（1–4）、`applied`、`reason`；草稿仍為 pending，畫面顯示依據，IE 可改。出處記在 `parse_snapshot`，不用 `quantity_source` 欄。
  > - 規則判斷順序與細節：規則 3（同物件且同動作類型的 motion 剛好 N 個）排在規則 1 之前，否則展開成 N 個 motion 後再各乘 N 會變 N²。規則 1 的被修飾物件＝數量詞後 4 字內、遇標點停；「次」與「x N」是重複次數，不綁物件，走規則 4。~~句中有 `extract_counts` 認不得的「數字＋量詞」（例「三支」「12 pcs」）走規則 4。~~（已由 BL-ENG-29 追記取代，見下）Excel＝1 但句中數字不是 1 走規則 4。Excel 非正整數或 > 10000 走規則 4。
  > - **BL-ENG-29 追記（2026-12-11，Howard 核可）**：句中數量改由 `nlp/quantities.extract_item_counts` 判斷（只給 Excel 數量歸屬用；`extract_counts` 不改，它進編譯器的證據判讀）。辨識範圍：量詞 顆件個次條支片根組套台只枚粒張塊盒包對雙；中文數字 1–99（含「百」的不猜，走規則 4）；英文「16 DIMMs」「12 pcs」「3 times」「x4」（中文緊貼數字也認得）。排除序數（第一台、第十六台、第16台）、「組裝／組合／組件」、距離與重量等單位（cm、kgs、grams…）。「三支」「12 pcs」現在走規則 1。清單外量詞仍由 `_LOOSE_COUNT` 保守偵測，命中交 IE（規則 4）。規則 1–4 本身不變；次／times／xN 仍是重複次數、不綁物件。單句與手填是否也套數量規則，待 Howard 決定（BACKLOG BL-ENG-29）。
  > - **決定：持工具時暫不走 `repeat_count`（QuantityPolicyV2），一律預填 `frequency`**。TMU 中性；LB 投影的形狀差異（`repeat_count` 與 `frequency`）留待後續。上方「持工具→`repeat_count`」的路徑在草稿層暫未啟用。
  > - 與 `import_service.submit` 對無效數量的處理不同：submit 把 ≤0 設 1、接受 2.5；草稿層一律標規則 4 交 IE。W5 讓整份上傳改走編輯區後，兩者自然統一。
  > - **2026-12-29，規則 2 涵蓋所有動作類型，依審查建議，Howard 授權（ADR-049 A2）**：規則 2 改為句中無數量詞時，對所有動作類型（含 `controlled_move`、抓取等）預填「這一句做幾次」（`frequency`），仍不寫 `repeat_count`。原先只套 `process`、`move_place`，是因為 `resolve_frequency` 只對這兩類套用整數 N（Howard 2026-11-14 裁決），並不是 `frequency` 對其他類型有不同的意義：`frequency` 是整句乘數，與動作類型無關。規則 1、3、4 的條件不變；對不準的情況仍留空走規則 4。沒有對應拆解動作的列仍不預填（原因碼 `other_motion_not_applied`）；`no_process_or_move_place` 不再產生，只為舊紀錄保留顯示文字。程式：`wi_draft_service.apply_excel_quantity`，移除 `QUANTITY_PREFILL_TYPES`。
  > - **2026-12-29，規則 5：數量建議不預填，依審查建議，Howard 授權（ADR-049 A3／A4）**：句子明確寫「一次拿 N 個」（物件數量，不乘工時）且 Excel 數量等於 N 時，Excel 數量不預填成 `frequency`；句子寫「用工具鎖 N 顆」且拆解結果有一個動作選了「鎖附」（X 格 `x_screw_fix`），Excel 數量等於 N 時也不預填（建議把鎖附重複 N 次，要 IE 在審核畫面按「採用」才寫 `repeat_count`）。兩者都記 `parse_snapshot.quantity = {rule: "5", applied: false, reason: object_count_not_frequency｜repeat_suggested}`，留空交 IE。判斷順序：規則 5 排在規則 1–3 之前（有這兩種句型才進來）；沒有這兩種句型的列，規則 1–4 與 A2 不變。建議的資料與畫面見 ADR-049 的 A3、A4 追記。程式：`wi_draft_service.apply_quantity_suggestions`、`apply_excel_quantity`。
  >   - **2026-12-31 加註，Howard 裁決（ADR-049 同日追記第 7 點）**：所有零件一次都只拿一個，規則 5 的「一次拿 N 個」（`object_count`）與此衝突，~~已裁決、程式待改（另開 PR）；程式現況仍是上述舊規則~~。**已實作（2026-12-31；「建議這一句做 N 次、可採用或略過」由 Howard 核可，其餘為實作決定）**：不預填、原因碼 `object_count_not_frequency` 與需人確認都不變；意義由「物件數量，不乘工時」改為「標準 WI 一次只能拿一個」，審核畫面建議「這一句做 N 次」，人按「採用」才寫 `frequency`（見 ADR-049 2026-12-31 實作追記）。「用工具鎖 N 顆」的部分不受影響。
  >   - **2027-01-01 加註（ADR-049 同日追記）**：落實 Howard 2026-12-31 的裁決「用起子鎖附時，鎖附列不改這一句做幾次，只乘鎖附那個動作」：規則 1 不再把 Excel 數量預填到**鎖附列**的 `frequency`，改記原因碼 `screw_fix_repeat` 並建議鎖附重複 N 次，待 IE 確認（作法是實作決定）。適用所有鎖附列，不看句子有沒有寫工具：鎖附一律是電動、產線沒有手動鎖附（D3-024，2026-08-17，IE 親答）。規則 5 改為直接看句子有沒有「一次拿 N 個」：AI 沒拆出拿取動作時也適用（之前會落到規則 1–4，可能預填），否定句（「不可一次拿 4 個」）不適用。規則 2、3、4 本身不變。
  >   - **2027-01-01 加註二，Howard 裁決 Q3＝A（ADR-049 同日追記）**：規則 2（句中沒有數量詞）不再預填到**拿取、放下或放回工具的列**（放回的部分是同日裁決 2A；原因碼 `tool_row`，維持 1 次、請人確認）與**鎖附列**（原因碼 `screw_fix_repeat`，維持 1 次並建議鎖附重複 N 次）；其他列照舊預填 N，包含分不出是不是工具的列。

  > **2026-12-12，依審查建議，Howard 授權**：D6 的「只送語句」只適用解析路徑；翻譯路徑的外送範圍例外見 D7「外送範圍」追記。

### D7 RBAC、服務間認證與資料外送

**角色**（以程式為準：`viewer < analyst < approver < admin`，`auth/deps.py`）

| 動作 | 最低角色 |
|---|---|
| 觸發 AI 解析（單句、批量） | analyst（viewer 只走 `rule_based`，不外送）。單句是「依角色分流」（既有 `POST /worksheets/nl-draft`，viewer 得 200＋`rule_based`）；批量是「拒絕」（`require_role("analyst")`，viewer 得 403）（2026-11-22 追記，Howard 核可） |
| 看審核佇列與項目（含原文） | analyst（viewer 只看彙總計數）；列表依 `site_ids` 與 owner 過濾 |
| 逐項接受、人工修改 | analyst；落盤另受既有 service 的守衛 |
| 重設他人已決項目 | approver（須填理由） |
| 啟用／停用整合 | admin |

**服務間認證**
- **服務金鑰是 ai_service 唯一的授權依據**；身分相關 header 只作稽核與範圍標記，ai_service 不得依其授權。
- MOST 不送員工編號（Howard 2026-11-14 裁決）：以服務身分呼叫，使用者歸屬由 MOST 自己的稽核紀錄以 `run_id` 對帳。
- 網路層只允許 MOST 連到 ai_service（防火牆或內部網路），比照 ADR-036 的內網限制。
- `most` 金鑰最小權限（不得轉換 bundle 狀態）是**上線前置條件**。金鑰支援新舊並存以便輪替，輪替事件入稽核。

**base URL 與 SSRF**
- base URL 由部署層環境變數固定，不提供 UI 或 API 修改。
- 啟動時驗證：host 在 allow-list 內；DNS 解析後的 IP 屬預期的私網範圍（擋 link-local 與雲端 metadata 位址）。
  每次連線時再檢查實際連線的 IP（或釘住啟動時解析的 IP），防 DNS 重新綁定。不跟隨 redirect；httpx 設 `trust_env=False`（不吃環境 proxy）。
- 預設要求 TLS；僅限私網位址的明文 http 須在部署設定明確宣告例外。
- 驗證失敗即整合停用並記錄，不影響其他功能。

**金鑰處理**
- 金鑰只放 env／secret，啟動時檢查最小長度，設定物件用遮蔽型別（不出現在 `repr(settings)`）；不入 log、DB、錯誤信封、provenance、`/wi-ai/status`。
- client 統一遮蔽請求 header，並有測試：故意讓請求失敗，斷言錯誤信封與 log 不含金鑰。

**外送範圍**
- 只送 WI 語句與白名單內的 context 欄位。首輪白名單只有 `source_lang`；其他 context（例如可用工具、前一列摘要）要加入須修訂本 ADR。
  fake server 以測試鎖定請求 body 的 keys。不送 Excel 其他欄。
  > **2026-12-12，ADR-040 V5 第一刀，依審查建議，Howard 授權（翻譯路徑的外送範圍例外）**：翻譯能力（`ai_integration/translate.py`，bundle `most-text-translate-poc001`）外送的不是 WI 語句，而是任意短文字（≤ 2000 字）與 MOST 術語表（物件譯名、同義詞），不受上面「只送 WI 語句與白名單 context」限制。本段與 D6 的「只送語句」同樣只管解析路徑。譯文與術語表會進 ai_service 的 provenance 與 job 列，保留期機制尚未提供（ai_service `consumer-contract-most.md` §10.13）。翻譯 client 目前沒有消費者；接上第一個消費者前，須再確認外送欄位與保留期。其餘 D7 規則（服務金鑰、SSRF、金鑰處理、request id 對帳）對翻譯同樣適用。
  > **2026-12-15，ADR-040 V5 第四刀，依審查建議，Howard 授權（翻譯外送範圍擴到工時表 WI 文字）**：翻譯路徑的自動外送在第三刀的候選物件名稱之外，加工時表列上的 WI 文字：`wi_group`（作業名稱，即 WI 語句）與 `sub_activity`（子動作），含漢字者，原文最長 2000 字。來源是草稿與已核准工時表（不含已退役）；編輯區草稿不外送。仍由背景 worker 以 `system:auto-translate` 外送，與候選物件共用 `TranslateGuard` 額度（每日留一半給人工），仍須 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED` 都開。WI 語句與子動作會留在 ai_service 的 provenance 與 job 列，保留期機制仍未提供（契約 §10.13），上線前須確認。D4「逐項人工採用」管 motion 與解析結果，自動翻譯只寫「機器翻譯、待覆核」的顯示文字，不進 TMU。細節見 [ADR-040](ADR-040-zone-first-parse-candidate-objects-bilingual.md) 的「V5 第四刀完成狀態」。
  > **2026-12-15，ADR-040 V5 第三刀，依審查建議，Howard 授權（自動外送候選名稱）**：背景 worker `vocab_auto_translate` 會在沒有使用者操作的情況下，把候選物件名稱（`status='candidate'`、`name_en` 為空、非工具）自動外送翻譯，屬上一則「翻譯外送範圍例外」的一部分：外送內容只有候選名稱（≤ 48 字）與正式詞彙術語表，不含 WI 語句。外送仍須 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED` 同時開（預設都關），`DDM_AI_TRANSLATE_AUTO` 只控制 worker 是否啟動。worker 的 actor 為 `system:auto-translate`（稽核同名）、額度與人工共用同一份每日額度並至少留一半給人工。D4「逐項人工採用」不受影響：它管 motion 與解析結果；自動翻譯只寫標「機器翻譯、待覆核」的顯示文字，不進 TMU，覆核仍是人。
- ai_service 的 `error.message` 不原樣轉給前端，只用映射後的 MOST 錯誤碼與訊息。
- ai_service 轉送的 LLM provider 是否出內網、是否保存請求內容，須由 ai_service 說明（實作計畫 §7）。

**背景 worker 與稽核**
- worker 每次出站前從 DB 重新檢查提交者仍 active 且角色 ≥ analyst，否則該 job 標 cancelled 並記稽核。job 記 acting user id，不快取角色。
  > **2026-11-24，W3b，依審查建議，Howard 授權（D7 批次執行時降權，ADR-038 W3b）**：實作為執行時降級。`tick_job` 判斷是否外送＝整合可用，且 job 建立者目前仍是 active、角色 ≥ analyst；建立者被降權（或停用）後，該 job 剩餘列以 `rule_based` 完成，不外送。建立 job 時角色不足仍是 403。只送 `description`，Excel 手別只用於 MOST 端比對（不外送）。降級原因記在 `item.last_error.ai`（維運類原因不帶 code）。
  > 外部路徑一次只認領一列，所以每列都重新判斷；日後若改成一次認領多列，必須改為逐列判斷。
- 每次外送由 MOST 產生 request id 並隨請求送出，與 ai_service 回傳的 `run_id` 一併記錄，供兩邊對帳。
- **（最終型態；v1 過渡做法見下方「外送稽核的 v1 過渡做法」，2026-11-22 追記）** 稽核事件 append-only（無刪改 API，資料庫角色不授予 UPDATE／DELETE），actor 一律取自 `CurrentUser`：外送（誰、何時、bundle、筆數、request id、`run_id`，不記原文）、
  accept、commit、重設、整合啟用／停用、金鑰輪替。
- **同句合併（D8 single-flight）的稽核（2026-11-20 追記，Howard 核可）**：合併的等待者沒有自己的外送，其 provenance 不帶 `run_id`、`request_id`，改記 `shared_run_id`（指向領頭者那次外送的 `run_id`）。稽核「外送」事件的筆數只計真的外送的請求，等待者不算一次外送。S3 落盤 `ai_parse_runs` 時，必須能處理「無 `run_id`、有 `shared_run_id`」的結果。
- **外送稽核的 v1 過渡做法（2026-11-22 追記，Howard 核可）**：
  - v1 **不做**稽核「外送」事件：不新增 `workflow_audit_log` 事件類型，不加 migration。
  - v1 的外送紀錄就是 `ai_parse_runs`：`created_by`、`created_at`、`provenance` 內的 bundle、`request_id`、`run_id`、`upstream_run_id`。
  - 失敗的外送，MOST 送出的 `request_id` 要寫進該 run 的 `error`（只寫 DB，不回前端），涵蓋兩種情況：ai_service 回 failed；ai_service 已回應但 MOST 端降級（空結果、bundle 不符、plan／provenance 建不起來）。
  - 正式的稽核事件，以及上一條原文的「資料庫角色不授予 UPDATE／DELETE」，留給未來的統一平台（整合 MOST、LB、DES；RBAC／ABAC 將於該平台重新設計）。
  - 已知且接受的後果：(1) `ai_parse_runs` 在 DB 層沒有不可修改保護；(2) 外部呼叫前沒有持久紀錄，程序在呼叫途中崩潰就沒有外送紀錄；(3) 稽核查詢維持 approver 以上（既有 `GET /audit-log`）。
  - 上方「同句合併」那條的「稽核『外送』事件的筆數」，v1 對應為「`ai_parse_runs` 中帶 `run_id` 的 run 數」。
- **provenance 鍵 allow-list（2026-11-22 追記，Howard 核可）**：`ai_parse_runs.provenance` 與回應的 `provenance` 只允許 `ai_integration/provenance.py` 列的鍵（ai_service 出處的 13 個鍵，加 MOST 自己的 `motion_labels`、`dropped`）。每次寫入前都驗證，驗證失敗屬降級（走 rule_based），不寫入。

**輸出安全**
- 前端以純文字渲染 AI 文字欄位。匯出 Excel／CSV 時，以 `=`、`+`、`-`、`@`、Tab、CR 開頭的字串加以轉義，Excel 儲存格設為文字型別，防 formula injection。
- `GET /wi-ai/status` 只回啟用與可用狀態（viewer 可見），不含金鑰、內部 URL 與 bundle 細節。

  > **2026-12-13，V5 第二刀，依審查建議，Howard 授權（翻譯路徑的開關與額度）**：翻譯有第一個消費者（詞彙名稱 `name_en`，`POST /vocab/translate-names`，analyst）。外送須同時開 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED`（預設關）；bundle 由 `DDM_AI_TRANSLATE_BUNDLE_CODE` 指定。MOST 端額度 `TranslateGuard`：每人每分鐘與每日（UTC）外送筆數，值沿用 `DDM_AI_SERVICE_PER_USER_PER_MINUTE`／`DAILY_BUDGET`，計數與解析各自獨立、只在本程序內（多 worker 各自計），失敗退額度。降級回 HTTP 200 加 `ai_error`。外送欄位為詞彙中文名與術語表；ai_service 契約 §10.13 的保留期機制尚未提供，上線前須確認。
  > **2026-12-17，ai_service 資料保留期協議，依審查建議，Howard 授權（取代上方 2026-12-12、12-13、12-15 三條「保留期機制尚未提供」的現況，三條原文保留）**：ai_service 同意在 MOST 上線前提供保留期機制（ai_service `consumer-contract-most.md` §7 #6c、#9b、§10.13、§8.3 第 5 項）。內容：(1) 保留 90 天（Howard 決定 90 天，不採先前提的 30 天；MOST 沒有需要 30 天的技術理由；公司資料治理是否接受 90 天由 Howard 判斷）。(2) ai_service 內每日清理，只處理已結束的 job（`done`／`failed`／`cancelled`），只清內容欄：`ai_jobs.payload`→`{}`、`ai_step_checkpoints.output`→`{}`、`ai_provenance.attempts`→`[]`（`raw_response` 在 `attempts` 內，一併清掉）、`ai_flow_runs.output`→`null`。狀態、時間、雜湊、`job_id`、`run_id` 保留，不改資料表結構。(3) 清過的紀錄，`GET /v1/jobs/{job_id}`、`GET /v1/flows/runs/{run_id}`、`GET /v1/runs/{run_id}/provenance` 仍回 200、形狀不變（ai_service 以測試保證）。(4) 範圍含路徑 B 的 flow `translate_text` 與 `translate_text_sync`，也就是 MOST 翻譯所用的路徑（ai_service 原先認為 MOST 只用路徑 A，MOST 已更正）。**對 MOST 的影響**：MOST 只在單次呼叫內（數分鐘）輪詢 job／run，不重讀舊 id；`run_id`／`job_id` 只存在 MOST 自己的稽核紀錄；譯文與解析結果存在 MOST 資料庫；~~`idempotency_key` 含 UTC 日期，清過的紀錄不影響。~~（2026-12-18 起改為隨機值，見下方 2026-12-18 追記。）**ai_service 已查的其他資料**：log 只記錯誤類型與 id；`request_hash`／`payload_hash`／`input_hash` 只是雜湊；沒有資料庫備份；`raw_response` 沒有讀取路徑（只有能直接連資料庫的人看得到）。**時程（ai_service，須先經 Howard 核可其 ADR）**：ADR 草稿 12-18、Howard 裁決 12-19、實作 12-23、常駐實例驗證 12-24。**MOST 上線前仍開放**：(a) Howard 在 ai_service 對該 ADR 的裁決；(b) 12-24 驗證通過；(c) 正式 LLM provider（團隊模型 API）是否記錄 prompt 不明，不在 ai_service 控制內；目前本機 Ollama 預設不記請求內容，`OLLAMA_DEBUG` 必須保持關閉。在 (a)(b)(c) 確認前，不得對正式資料開啟 `DDM_AI_SERVICE_ENABLED`／`DDM_AI_TRANSLATE_ENABLED`。
  > **2026-12-18，ai_service 保留期機制已部署，依審查建議，Howard 授權（更新上方 2026-12-17 條的上線前確認項；上方原文保留）**：
  > - **機制已部署，並已在常駐實例驗證**（上線前確認項 (b) 完成，不必等 12-24）。保留 90 天，只處理已結束的 job；每日 UTC 19:00（台北 03:00）執行，服務重啟後 60 秒也跑一次。清過的紀錄：job `payload`→`{}`、run `output`→`null`、checkpoint `output`→`{}`、provenance 的 `request_hash`→`'cleared'`、`usage`→`{}`、`latency_ms`→0。讀取（job、run、provenance）仍回 200、欄位不變；**`status=done` 而 `output=null` 表示已過期**。未結束的 job 有 180 天硬上限，到期標為失敗；MOST 的批次數分鐘內結束，不受影響。
  > - **約束（ai_service 提出）**：`idempotency_key` 與 `result_ref` 不得含內容、不得由內容推導（清理不處理這兩欄）；同一批重送必須沿用同一個 key。
  > - **MOST 的遵守**：翻譯批次的 `idempotency_key` 改為「命名空間-UTC日期-隨機值」（`uuid4`），每批產生一次，該批的重試沿用同一個；不再含內容雜湊。MOST 送出的批次 `item_id` 是批內序號、單筆同步 flow 的 `item_id` 是 `uuid4`、路徑 A 的 `request_id` 是 `uuid4`，沒有由內容推導的識別碼。代價：同樣內容事後再送是新 job（原先同一天會命中同一個 run）；MOST 只在鎖內送尚未翻譯的列，重複送出的機會小，重複時只多一次模型呼叫與額度，不會覆蓋已有的譯文（寫入前鎖列重查）。ADR-040 的批次 key 說明同步追記。
  > - **上線前確認項現況**：(a) Howard 在 ai_service 對該 ADR 的裁決：ai_service 回報機制已啟用、使用預設值，**待 Howard 確認**；(b) 常駐實例驗證：**已完成**；(c) 正式 LLM provider 是否記錄 prompt：**仍未決**，`OLLAMA_DEBUG` 須保持關閉。(a)(c) 確認前，不得對正式資料開啟 `DDM_AI_SERVICE_ENABLED`／`DDM_AI_TRANSLATE_ENABLED`。

### D8 並行、逾時、背壓與成本

- 單句用 ai_service 的 `lane=interactive`，批量用 `lane=batch`，兩者各有並行上限，批量不得卡住單句。
- 呼叫 ai_service 期間不占用 DB session／連線。外部路徑（2026-11-22 追記，Howard 核可）在呼叫前 `session.commit()` 以釋放連線；呼叫端須無未提交寫入（起始時檢查，有就 `RuntimeError`）。已 flush 但未提交的寫入無法偵測，靠呼叫端遵守。
- **持久快取鍵（2026-11-22 追記，Howard 核可）**：外部路徑的 `ai_parse_runs` 快取鍵由佔位 bundle、設定的 ai_service bundle code、`known_hand`、worksheet revision、正規化語句、context、rule-set 組成。命中時不呼叫 ai_service、不扣額度。呼叫後回應的 `bundle_code` 須與設定一致，不一致即降級。下方 single-flight 的在途請求合併語意不變。
  > **2026-11-24，W3b，依審查建議，Howard 授權（D8 快取鍵與批次額度，ADR-038 W3b）**：
  > - 快取鍵加入 `source_kind`：單句（`interactive`）與整份上傳（`import_row`）不共用快取。
  > - 已知限制：批次與單句共用建立者的每分鐘額度（30）與全站每日額度；額度用完的列降級為 `rule_based`，不自動重試。guard 的額度是行程內記憶體，API 與 worker 行程各自計算。取消只在每列開頭檢查（外部呼叫中的那一列會做完）。
  > - 整份上傳走路徑 A（`lane=batch`，逐句呼叫）。路徑 B（flow，批次端點）延後，需求見 [實作計畫](../roadmap/ai-service-integration-plan.md) 「路徑 B（延後）」。
- 相同請求的併發合併為一次（single-flight）。語意（2026-11-20 追記，Howard 核可；實作 `ai_integration/guard.py`）：
  - key＝(bundle、scope、語言、lane、sha256(allow-list、context、語句))。這**不是** `ai_parse_runs.input_hash`；持久快取仍歸 S3 的 `ai_parse_runs`。
  - 只合併在途請求，完成後不快取。
  - 領頭者自己的處境不共用：並行等不到許可、配額被拒、被取消、內層例外。等待者自己重來，可能成為新領頭者並實際外送，屆時扣自己的配額。
  - 領頭者真的外送後的上游失敗（含逾時、5xx）仍共用給等待者，避免對壞掉的上游放大請求。
  - 並行等待上限 `acquire_timeout_s`（預設 10 秒）只約束「等並行許可」的時間：從請求進來起算，等待者重來時用剩餘時間；等不到即 `QUOTA_EXCEEDED`。同一個 key 的重試鏈不會把等許可的時間疊加。
  - 等待者等的是領頭者實際外送的時間，不受 `acquire_timeout_s` 約束。這段時間以領頭者的等許可上限（`acquire_timeout_s`）加 client 總時限為界，所以不會無限等待。
  - 合併的等待者不扣自己 actor 的每人／每日配額，因為沒有新的外送。已超過每分鐘上限的使用者，若語句與同 scope 內在途請求完全相同，仍可拿到結果。結果只含同 scope、同語句、同 allow-list 與 context 的內容（都在 key 內），沒有跨使用者的資料洩漏。
  - 超長語句（> `MAX_PARSE_TEXT_CHARS`）不會外送（D6）：由 MOST 端守門自己回 `failed`（`text_too_long_not_sent`），不佔並行許可、不扣配額，也不依賴內層 parser 自己擋。
  - 等待者的 provenance 與稽核處理見 D7。
- **計數口徑與範圍（2026-11-20 追記，Howard 核可）**：
  - 預算與每人配額以「MOST 送進內層 parser 的請求數」計，不含 client 對 429／5xx 的重試，因此對 ai_service 的實際 HTTP 次數最多約 3 倍（1 次加最多 2 次重試）。合併的等待者不計。
  - v1 的「每日」＝UTC 日；日界線只往後重置，牆上時鐘被往回撥不會重置當日預算。每人每分鐘視窗用單調時鐘，不受校時影響。actor 以 `strip` 加 `casefold` 正規化後計，大小寫或前後空白不同不會各拿一份額度。所有計數在 MOST 單程序記憶體內，重啟歸零。多 worker 時預算會乘上 worker 數，共用計數留 S5。
  - 並行 16、每人每分鐘 600、每日 1,000,000 是設定的實作護欄上限（只防設定打錯），不是本 ADR 的決定數字；超出即視為設定不合法。
  - **待辦（已延後，見 [BL-ENG-15](../BACKLOG.md)；Howard 2026-11-20：使用者少，先讓功能打通）**：日界線改按廠區時區（有國外工廠，不能只用 UTC+8 或 UTC）；預算是否也按廠區分開，一併決定。
  - **待辦（已延後，見 [BL-ENG-16](../BACKLOG.md)；Howard 2026-11-20：使用者少，先讓功能打通）**：每日預算是全域一份，每人只有每分鐘上限，單一已認證使用者持續送出即可用光全站當日額度。
- 保守預設值先行（暫定，量測後調整）：

  | 項目 | 預設 |
  |---|---|
  | 並行（interactive／batch） | 2／1 |
  | 每人每分鐘請求 | 30 |
  | 每日請求預算（超過即停並降級） | 2000（2026-11-23 改為 10,000，ADR-038 D7；程式預設值另以小 PR 更新） |
  | 單次匯入列數 | 沿用現行上限 1000 |
  | 每句 motion 數 | 20 |
  | 自由文字欄位長度 | 200 字 |
  | 回應大小 | 256 KB |
  | 重試 | 最多 2 次，指數退避加抖動；只重試 429／5xx；逾時不重試（ai_service 端已有重試，避免重複計費）；熔斷開啟時不重試 |

### D9 啟用順序與前置條件

- `DDM_AI_SERVICE_ENABLED` 預設 False，需 admin 於部署設定開啟。
- 舊 LLM 路徑在正式環境是死碼（預設關閉），清理先於新路徑進行（Howard 2026-11-14 同意提前）。
- 開放給使用者前須滿足：ADR-033 P3 已落地；已對真 ai_service 量測 30 句延遲分布（需 poc003 bundle 已轉 shadow），並據此定逾時與並行參數；
  `most` 金鑰最小權限已確認；ai_service 確認不依身分 header 授權；ai_service 說明 LLM provider 是否出內網、是否保存請求內容。

## 3. 考慮過的選項

- **要求 ai_service 改回只給角色片語（ADR-033 D2 原樣）**：權威最集中，但要等 ai_service 改 schema 並重做 eval；
  而審核與引擎驗證都在 MOST，接受 code 作候選的風險可控。未採用，留作日後選項。
- **審核佇列直接落盤**：少一步操作，但會出現第二條寫 `wi_rows`／`most_cycles` 的路徑，繞過既有守衛與 revision 鎖。未採用。
- **批次接受低風險項目**：省審核時間，但違反 ADR-026 §3，且風險判斷沒有 eval 基準（poc003 slot code 一致率約 0.81 只是診斷值）。未採用。
- **首輪同時支援 motion_module**：工作台可同步受益，但 motion_module 沒有版本比對，需先補樂觀鎖。未採用，延後另案。
- **砍掉 parse_job／outbox／ai_review 重做**：較乾淨，但現有基礎設施已有 lease、input_hash、稽核事件與測試。未採用，改為重用並改造。

## 4. 後果

- 好處：MOST 不再維護 prompt 與 provider；LLM 換模型或改 prompt 不影響 MOST 發版；TMU 權威不變；注入式輸入最壞只能產生需人工審核的合法建議。
- 代價：
  - MOST 依賴另一個服務的可用性與契約穩定（以 port、fake、降級控制）。
  - rule-set 改版後，ai_service bundle 內的 code 清單要另行更新（需 ai_service 提供同步機制）。
  - ADR-033 P3 成為前置，動到 TMU 路徑。
  - MOST 工作台的 AI 單句延後。

## 5. 不由本 ADR 決定

- parse job 執行模型（呼叫移出鎖、lease 心跳、退避、idempotency）：批量階段另開 ADR，核可或取代 ADR-030。
- motion_module 作為落盤目標（含工作台 AI 單句）：另開 ADR。
- 人工修改資料回傳 ai_service（回饋通道）：等 ai_service 提供接收接口與契約再議；首輪只在 MOST 內落地紀錄。
- `ai_parse_runs` 原文保留期限、`ai_feedback_candidates`／`ai_deployment_bundles` 的去留：另案。

> **2026-12-29，ai_service 回應原文保存，依審查建議，Howard 授權（ADR-049 D6 緩解 3；本 ADR 原文不改）**：
> - **做了什麼**：外部 ai_service 路徑成功時，`ai_parse_runs.llm_raw_response` 存 `{bundle_code, motions, truncated, bytes}`（`ai_integration/raw_response.py`）。`motions` 是通過 schema 驗證（mapper 已能解讀）的原文，`bundle_code` 取自 ai_service 的 provenance。降級（rule_based）的 run 仍是 null。
> - **不違反本 ADR 的理由**：D7 的鍵 allow-list 管的是 `ai_parse_runs.provenance` 與回應的 `provenance`，那兩處不變。`llm_raw_response` 是另一欄，本 ADR 沒有禁止，只在第 5 節留了「`ai_parse_runs` 原文保留期限」另案。外送範圍（D6、D7）不變：不送也不存員工編號、金鑰、request 內容。
> - **不存什麼**：語句（已在 `raw_text`）、actor／scope、金鑰、ai_service 的 `error.message`、provenance 以外的 header、被 schema 擋下的回應。字串去掉 NUL 與孤立 surrogate（JSONB 寫不進）。超過 64KB 不截斷（截斷的 JSON 不能用），存 `motions=null, truncated=true, bytes=N`。
> - **敏感度**：`motions` 的自由文字（`object`、`sub_activity`）出自 WI 語句，沒有比 `raw_text` 更敏感；但它是模型輸出、未經 mapper 清理，所以**前端不顯示、不回任何 API、`_result_from_run` 重播不讀**（外部 run 的出處只讀 `provenance`）。取用只限維運直接查資料庫，用途是向 ai_service 回報時附原文。
> - **保留期限仍未決**：沿用第 5 節的另案。舊 LLM run 的欄位形狀（`content`／`model`／`usage`）不動；外部 run 的新形狀以 `bundle_code`＋`motions` 區分。
> - **同日的審核旗標**：mapper／plan_adapter 的 `semantic_mismatch`、`ai_possible_duplicate` 旗標隨 `provenance.motion_labels[].review_flags` 存放；`validate_provenance` 只收 `ai_` 開頭、字元限於識別字元、最多 8 個的 MOST 自己的代碼，不收外部字串（D7 的「不夾帶外部字串」維持）。

## 6. 對既有文件的影響（本 ADR 核可後由 most-doc-sync 回寫）

| 文件 | 影響 |
|---|---|
| ADR-033 | 檔頭加 Amends：D2「slot 由 SlotLinker 對映」改為本 ADR D3；prompt 與 `llm_planner` 呼叫部分作廢；D1／D6／D7 保留為入站不變量；D3–D5 的索取內容改為對 ai_service 的契約需求；寫明 P3 為前置 |
| ADR-026 | 補註：§1 的 `wi-ai-api` 即 ai_service；§3 維持 |
| ADR-027 | 補註：§7 觸發由本 ADR 宣告成立 |
| ADR-025 | 補 D11：AI 建議的逐項採用發生在 submit 之外，經 D5 的既有儲存路徑；批量 submit 的 `ai_adoptions` |
| ADR-035 D4 | 補註：Excel 數量以 `quantity_source=excel` 出處進入 QuantityPolicyV2 |
| ADR-030 | 批量階段的新 ADR 核可或取代 |
| `docs/agent-team/domains.yaml` | nlp-compiler 的 docs、paths、invariants；wi-workbench 的 provenance 與落盤 invariant；excel-import 的批量 AI invariant；auth-rbac 的角色名改為程式現況 |
| `docs/architecture/rbac-spec.md`、`data-model-and-storage-spec.md` | 權限矩陣加 `/wi-ai/*`；`wi_rows.provenance` 值域與 AI 採用路徑 |

## 7. 裁決紀錄（Howard，2026-11-14）

| 題 | 裁決 |
|---|---|
| slot code 的處理 | (a) 接受作候選，MOST 驗證；`hand`／`seq_kind` 不採信 → D3 |
| ADR 取號 037 並宣告 ADR-027 §7 觸發 | 同意 → D1 |
| 批次接受低風險 | 移除 → D4 |
| 落盤方式 | 帶回編輯器，走既有儲存路徑 → D5 |
| 首輪落盤目標 | 只做 worksheet，motion_module 延後 → D5 |
| AI 外送的最低角色 | analyst；viewer 只走 rule_based → D7 |
| 員工編號是否外送 | 不送，改用服務身分 → D7 |
| 首輪範圍 | 縮小：單句、逐項審核、最小編輯、逐句批量、降級 → D4、實作計畫 |
| 舊 LLM 清理提前 | 同意 → D9 |
| Excel 數量、wi_group、觀測工時 | 數量依 D6 四條規則（~~規則 2 只自動套用 process／move_place~~（2026-12-29 起規則 2 涵蓋所有動作類型）；規則 3 標審核由 IE 選）；wi_group Excel 優先；時間由引擎算 → D5、D6 |
| 先量測真服務延遲 | 同意 → D9 |
| 新開關名稱 | `DDM_AI_SERVICE_ENABLED`，不沿用舊名 → D2 |
