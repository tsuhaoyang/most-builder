# 決策紀錄索引

此目錄保存目前適用於 DDM v2 的架構決策。早期 OQ 討論稿與已被取代的 ADR 已自工作文件移除；其歷史仍可由 Git 查閱。

## 目的

- 保存「為什麼這樣做」而不只是「做了什麼」
- 記錄曾評估過的方案、取捨理由與否決原因
- 為後續開發者與 AI agent 提供可追溯的上下文

## 文件索引

| 文件 | 主題 | 狀態 |
|------|------|------|
| [ADR-011-schema-evolution-and-contract-stability.md](ADR-011-schema-evolution-and-contract-stability.md) | v2 實作期變更政策：契約穩定 + schema 加法演進（避免整合問題） | 🟢 已定案 |
| [ADR-012-3d-rendering-architecture.md](ADR-012-3d-rendering-architecture.md) | 3D 模擬渲染架構：Web 3D 資產管線(A) 為基礎 + Pixel Streaming(B) 未來可選；workbench 新分頁 | 🟢 已定案 |
| [ADR-013-excel-import-architecture.md](ADR-013-excel-import-architecture.md) | Excel 匯入：資料驅動(profile)+staging 暫存+預覽；增量 2a(ingest)→2b(enrich/commit) | 🟢 已定案 |
| [ADR-014-v3-dictionary-as-value-authority.md](ADR-014-v3-dictionary-as-value-authority.md) | v3 IE 認證字典為值權威；rule-set `MINIMOST_FACTORY_V2`＋黃金重錨 | 🟢 accepted |
| [ADR-015-nl-parsing-in-scope.md](ADR-015-nl-parsing-in-scope.md) | NL 解析納入 scope（DraftParserPort、建議層隔離） | 🟢 accepted |
| [ADR-016-search-infrastructure.md](ADR-016-search-infrastructure.md) | 檢索架構：pg_trgm＋pgvector 混合、search_documents 投影、EmbeddingProvider port | 🟡 proposed |
| [ADR-017-motion-modules-library.md](ADR-017-motion-modules-library.md) | 組件庫 motion_modules：合併範本與 v3 MI 語句概念（registry＋實體化快照） | 🟡 proposed |
| [ADR-018-workflow-and-role-convergence.md](ADR-018-workflow-and-role-convergence.md) | 審核工作流與角色收斂（viewer/analyst/approver/admin） | 🟢 accepted |
| [ADR-019-worksheet-access-control.md](ADR-019-worksheet-access-control.md) | Worksheet 讀取端點存取控制：維持已登入 viewer+ | 🟢 accepted |
| [ADR-020-simo-contribution-semantics.md](ADR-020-simo-contribution-semantics.md) | SIMO 標記列貢獻 0，時間由未標記主列吸收 | 🟢 accepted |
| [ADR-021-ia-restructure-v3-parity.md](ADR-021-ia-restructure-v3-parity.md) | 前端資訊架構以 v3 驗證畫面為母版 | 🟢 accepted |
| [ADR-022-workbench-two-layer-correction.md](ADR-022-workbench-two-layer-correction.md) | 工作台動作/WI 兩層模型、WI 大綱與 row inspector | 🟢 accepted；**UI 部分由 ADR-038 取代**（2026-11-23，D4；資料模型保留） |
| [ADR-023-dictionary-governance-unification.md](ADR-023-dictionary-governance-unification.md) | MOST 字典 active、clone-on-write、認證血緣與回放 | 🟢 accepted |
| [ADR-024-master-data-vs-dictionary-boundary.md](ADR-024-master-data-vs-dictionary-boundary.md) | 主數據、MOST 字典與業務產出的責任分界 | 🟢 accepted |
| [ADR-025-import-template-matching-p2.md](ADR-025-import-template-matching-p2.md) | 匯入預覽接 template match，IE 核對後以 active rule-set 重算 | 🟢 accepted |
| [ADR-026-wi-ai-parser-pipeline-boundary.md](ADR-026-wi-ai-parser-pipeline-boundary.md) | WI AI Parser 獨立 bounded context、DDM deterministic compiler 與 MOST 權威邊界 | 🟢 accepted |
| [ADR-027-domain-evolution-versioning-and-ai-readiness.md](ADR-027-domain-evolution-versioning-and-ai-readiness.md) | Worksheet revision、Modeling/Level policy、outbox、row-level batch 與 AI readiness | 🟢 accepted |
| [ADR-028-most-engine-boundary-validation-and-single-authority.md](ADR-028-most-engine-boundary-validation-and-single-authority.md) | most_engine 邊界驗證加嚴（三層權威、無 strict 旗標）與刪除重複計算實作 | 🟡 proposed |
| [ADR-029-python-dependency-locking-and-audit-gate.md](ADR-029-python-dependency-locking-and-audit-gate.md) | Python 依賴鎖版（hash-pinned 雙鎖檔、pip 格式）＋阻斷式 pip-audit＋nightly 上游漂移偵測 | 🟡 proposed |
| [ADR-030-in-process-parse-worker-topology.md](ADR-030-in-process-parse-worker-topology.md) | ai_parse_jobs 背景 worker 部署拓撲：in-process 預設開啟＝過渡；per-process 迴圈語意與 dedicated worker 觸發條件 | 🟡 proposed |
| [ADR-031-spatial-layout-and-distance-acquisition.md](ADR-031-spatial-layout-and-distance-acquisition.md) | 空間佈局與距離取得（2026-08-17 修訂：空間單位＝**工位（站）**，原「佈局跟產線走」作廢）：`stations` 主數據＋站內局部座標擺放表（與詞彙身分分離）＋列級工位綁定 `wi_rows.station_id` → 產生帶出處的 `reach_cm`／`foot_cm`／`distance_cm` 建議；引擎仍是唯一換算權威。**2026-11-23 ADR-038 追記**：工位模型在 MOST 不採用，改按 SKU 的標準工作站＋區域層、MOST 快照為計算正本；距離治理規則照常適用 | 🟡 proposed |
| [ADR-032-bilingual-ui-and-data-label-layer.md](ADR-032-bilingual-ui-and-data-label-layer.md) | 雙語（中／英）UI 外殼與資料標籤層：機器翻譯先全灌＋人工後修、使用者個人 `locale`、API 回應語言中立、`i18n_review_state` 側表與待審清單；**修訂 ADR-023 規則 1 矩陣**（`_en` 於 published/active 可後補）；英文敘事為平行樣板系統；AI parser 英文化（第三層）明確不做 | ✅ accepted（2026-08-18） |
| [ADR-033-llm-planner-scope-narrowing.md](ADR-033-llm-planner-scope-narrowing.md) | LLM planner 範圍收窄（`quantity`／距離不再由模型產出） | 🟢 accepted；**D2 由 ADR-037 部分修訂**（2026-11-14） |
| [ADR-034-language-aware-error-contract.md](ADR-034-language-aware-error-contract.md) | 語言感知錯誤契約：RFC 9457 對齊、穩定 code＋結構化 detail、前端 catalog 組句 | 🟢 accepted |
| [ADR-035-lb-projection-layer-and-motion-decomposition.md](ADR-035-lb-projection-layer-and-motion-decomposition.md) | **LB 投影層**：持工具 motion 確定性拆 acquire/use/release、`repeat_count` 為 cyclic 乘數、compiler `resolve_multiplier`、分層 DAG 傳遞縮減、`level_entries` 六個 LB 標記欄、匯出前 E/W 碼；最高原則＝`lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md` | 🟢 accepted（2026-09-12，Howard 核可） |
| [ADR-036-lb-writeback-consumption.md](ADR-036-lb-writeback-consumption.md) | **LB 回寫消費**（反方向）：唯讀快照＋逐列放置、屬性回流只有 `offline` 且走 MOST 正門（組內傳染＋R1–R9）、結構欄不回流、一 motion 對多 task 的聚合、驗證與失敗處理；契約欄位權威在 LB `MOST_INTEGRATION_INPUT_SPEC.md` §8 | 🟢 accepted（2026-09-18，Howard 核可；D6「件數」一條待整合架構師修訂） |
| [ADR-037-ai-service-integration.md](ADR-037-ai-service-integration.md) | **WI AI Parser 改接外部 ai_service**：宣告 ADR-027 §7 拆分成立；LLM 歸 ai_service，MOST 保留確定性管線、審核與落盤；slot code 只當候選（修訂 ADR-033 D2）；逐項採用、首輪只落盤到 worksheet（既有儲存路徑＋revision CAS）；Excel 數量歸屬規則；RBAC、服務間認證與外送 | 🟢 accepted（2026-11-14，Howard 核可） |
| [ADR-038-unified-wi-workspace-and-two-stage-distance.md](ADR-038-unified-wi-workspace-and-two-stage-distance.md) | **統一 WI 工作區與距離兩段式**：每份 WI（SKU 工序版本）一個工作區，分編輯區與工時表；人工／單句 AI／整份上傳共用編輯區、逐列與整組確認後一次寫入；移除 MOST 工作台與 WI 專案頁畫面（資料保留、不做跨 SKU 重用）；距離＝先設區域（按 SKU 的標準工作站，不採用 ADR-031 工位模型）、編輯後物件歸區、MOST 拉 DSX 座標存快照後計算（DSX 為操作介面）；完成檢查與 AI 額度 1 萬；12 月範圍切分 | 🟢 accepted（2026-11-23，Howard 核可） |
| [ADR-039-worksheet-centered-flow.md](ADR-039-worksheet-centered-flow.md) | **以「一份工時表」為主軸的畫面流程**：側欄改為首頁、工時表、主數據管理、使用者管理、MOST 字典；一份工時表的輸入、距離、Level、核准、匯出收進同一頁的步驟分頁；取代 ADR-021 的側欄與分析案件情境畫面（ADR-038 規則不變） | 🟢 accepted（2026-12-08，Howard 核可） |
| [ADR-040-zone-first-parse-candidate-objects-bilingual.md](ADR-040-zone-first-parse-candidate-objects-bilingual.md) | **先歸區再審核的解析流程、候選物件與雙語資料**：步驟 1 分五個子步驟（輸入、AI 解析、物件歸區、MOST 算距離與 B、審核）；候選物件核准時才升格主數據；人端量測高度改身體中心 95 cm；使用者可見資料欄位全面中英；修訂 ADR-038 D5／D7 與 ADR-039 步驟 1、2 | 🟢 accepted（2026-12-10，Howard 核可） |
| [ADR-041-six-step-flow-and-row-lifecycle.md](ADR-041-six-step-flow-and-row-lifecycle.md) | **六步流程、右側抽屜與每列的處理紀錄**：工作站→輸入→物件歸區→草稿與工時表（只確認一次）→工序關係→審核發布；編輯一律用右側抽屜；每列以終身 id 記處理紀錄（`row_stages`、`row_events`），檢查讀取時算；取代 ADR-039 步驟結構與 ADR-040 子步驟畫面，修訂 ADR-037 D4 | 🟢 accepted（2026-12-12，Howard） |
| [ADR-042-multilingual-data-layer.md](ADR-042-multilingual-data-layer.md) | **資料面多語系**：原文留原表、譯文集中兩張表（有身分的欄位／自由文字）、覆核狀態併入；後端依使用者語系解析，退回 要求→英文→原文；繁簡用 OpenCC 轉換不存譯文；上線後不再新增語言欄位；上線後分批搬移 | 🟡 proposed（2026-12-18，待 Howard） |
| [ADR-043-object-categories-and-roles.md](ADR-043-object-categories-and-roles.md) | **物件分三類、角色與物件分開**：零件／工具／地點，一個物件只歸一次區；零件當從哪裡或到哪裡用治具區座標；區域改四種（拿掉組裝區）；AI 推定的位置不採用、留空；同 SKU 新版本只處理新物件 | 🟢 accepted（2026-12-20） |
| [ADR-044-lb-csv-v1-3-no-tool-split.md](ADR-044-lb-csv-v1-3-no-tool-split.md) | **LB CSV v1.3**：不再拆工具動作（一個 motion 一列）、拿掉 LB 已退役的 4 欄（20 欄）、匯出前檢查前置圖；數量欄等 LB C 批 | 🟢 accepted（2026-12-21） |
| [ADR-045-splittable-atomic-groups.md](ADR-045-splittable-atomic-groups.md) | **可分給多人的 wcub**（對齊 LB ADR-058）：wcub 加「可分」旗標與套別／套數／每套次數、成員分「每套做」與「每人一次」、重複 N 可切三列、`frequency>1` 自動包成單成員可分 wcub 取代自動開 lot；取代 ADR-044 的 `source_wi_row_id` 唯一與 `segment`／`qty_scope`／`duration_basis`；契約升 `most-lb-csv-v2.0` | 🟡 proposed（2026-12-21，待 LB 與 Howard） |
| [ADR-046-explicit-precedence-graph.md](ADR-046-explicit-precedence-graph.md) | **明確前置圖**：工序關係不再由排（level）推導，改成每個動作（wi_row）直接存要先做完哪些動作（`wi_row_predecessors`），group＝cub、atomic＝wcub；只擋環與 atomic 跨 group；匯出直接用線（不做傳遞縮減）；`precedence_mode` level／explicit 並存，附轉換腳本（逐份比對匯出等價） | 🟢 已實作（前後端；核可 2026-12-22，實作 2026-12-24） |
| [ADR-047-layout-per-worksheet-version.md](ADR-047-layout-per-worksheet-version.md) | **工作站設置改掛在工時表版本**：每個工時表版本各有自己的設置、從 DSX 原始工作站開始；另存新版選 A 重做或 B 複製上一版；依擁有者過濾（一般使用者只看自己的，approver／admin 看全部）；修訂 ADR-041 §3.5、ADR-043、ADR-038 D5.1、ADR-019 | 🟢 已實作（2026-12-29；Q1–Q8 已確認；PR #113–#116、#118、#119） |
| [ADR-048-simple-employee-login.md](ADR-048-simple-employee-login.md) | **簡易員工編號登入**：只輸入員編、不設密碼，員編須已由管理者開通；簽章 HttpOnly cookie、登入暴力限制、CSRF 自訂 header＋Origin、simple 模式關閉 JIT；已知限制＝身分自己宣告、只適合內網，平台整合後由完整 RBAC/ABAC 取代；補追記 ADR-019、rbac-spec | 🟢 已實作（2026-12-28 Howard；PR #117） |
| [ADR-049-quantity-and-frequency-definitions.md](ADR-049-quantity-and-frequency-definitions.md) | **次數與數量的定義**：三分法（(a) 這一句做幾次＝frame frequency、(b) 同一次拿住動作重複幾次＝slot repeat、(c) 一次處理幾個物件＝物件數量，目前無欄位）；對應 LB ADR-058 的 Q／f／N；Excel 數量預填方向（所有動作類型、「一次拿 N 個」提示標準 WI 一次只能拿一個並建議做 N 次〔2026-12-31〕、「用 X 鎖 N 顆」建議動作重複需確認）；「標此動作無距離」＝真實 A0，GM 缺目的地不得標；補充 ADR-037 D6、ADR-038 D6，不改 ADR-045 原文 | 🟢 accepted（2026-12-29 Howard；實作待排程） |

## 狀態說明

| 符號 | 意義 |
|------|------|
| 🔴 尚未定案 | 問題已提出，但尚未形成可執行決策 |
| 🟡 討論中 | 已有初步方向，仍需補充規則或確認邊界 |
| 🟢 已定案 | 已形成可落地的決策，可據此實作 |
| ⚫ 已取消 | 議題不再適用或已被其他方案取代 |

## 已產出規格文件

以下規格文件已從決策討論中衍生，可直接作為實作依據：

| 文件 | 說明 | 依賴決策 |
|------|------|----------|
| [`docs/architecture/system-architecture-v2-spec.md`](../architecture/system-architecture-v2-spec.md) | 目標系統架構 v2（定點重建） | — |
| [`docs/architecture/wi-ai-parser-system-spec.md`](../architecture/wi-ai-parser-system-spec.md) | v2 WI AI Parser：互動/批次、action planning、MOST compiler 邊界、feedback learning | ADR-015、ADR-026 |
| [`docs/architecture/domain-evolution-and-ai-readiness-spec.md`](../architecture/domain-evolution-and-ai-readiness-spec.md) | 核心持續演進下的 revision、policy version、method context、AI/batch 資料地基 | ADR-011、ADR-027 |
| [`docs/core-logic/minimost-sequence-model-core-logic-spec.md`](../core-logic/minimost-sequence-model-core-logic-spec.md) | MiniMOST Sequence Model 核心邏輯 | ADR-014、ADR-020 |
| [`docs/core-logic/level-system-core-logic-spec.md`](../core-logic/level-system-core-logic-spec.md) | Level System 核心邏輯（含對 LB 輸出合約） | — |
| [`docs/lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md`](../lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md) | MOST→LB 資料契約 `most-lb-csv-v1.2`（最高原則） | ADR-035 |
| [`docs/CI_GATES.md`](../CI_GATES.md)〈依賴鎖版與安全稽核〉 | 鎖檔形狀、更新時機、pip-audit 豁免政策與 nightly | ADR-029 |

---

## 使用方式

當某個議題有新結論時，請在對應文件中更新：

1. `Status`
2. `Discussion Notes`
3. `Open Questions`
4. `Resolution`

若某項結論已可直接影響實作，請在 commit message、PR 描述或程式註解中引用對應編號。

示例：`implements ADR-020: SIMO 標記列不計入總工時`
