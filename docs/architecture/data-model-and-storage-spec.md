# 資料模型與儲存設計規格（Data Model & Storage）

**文件類型：** 資料模型 / 儲存設計規格
**版本：** 0.1 — 草案
**建立日期：** 2026-06-17
**關聯：** [system-architecture-v2-spec.md](./system-architecture-v2-spec.md)（§3 單一引擎、§4 資料模型總綱）、[level-system-core-logic-spec.md](../core-logic/level-system-core-logic-spec.md)、[minimost-sequence-model-core-logic-spec.md](../core-logic/minimost-sequence-model-core-logic-spec.md)
**演進補充：** [Domain Evolution 與 AI Readiness](domain-evolution-and-ai-readiness-spec.md)（worksheet revision、policy manifests、method context、AI/batch operational schema）
**範圍：** 本地 PostgreSQL 儲存模型；設計時即預留「日後改由外部系統界接」與「BOM 自動產生草稿」「匯出真實 WI/Level」。

---

## 0. 名詞：「本地儲存模型」

指**資料在自家 PostgreSQL 裡的表/欄位設計**（相對於即時向 ERP/MES/PLM 界接取得）。現階段全部存本地；但**對外的讀取一律經 Provider 介面**（見 §6），日後換成外部來源＝換 adapter，領域邏輯不動。

> 本文件描述 v2 聚合與現行 schema 的基礎模型。核心仍會演進時所需的 revision、Modeling/Level
> policy、Level validation evidence、正式 method context、AI operational store 與 durable batch row
> 採加法補充，詳見上列 Domain Evolution 規格；該文件未 accepted 的 proposed schema 不代表已落地。

---

## 1. 階層總覽（你的理解）

```
site 廠區
 └─ product 產品
     └─ sku  (機種/料號，如 HDL5X_AVERY05)
         └─ process_version  版本（draft/published，輕量 SOP 版本化）
             └─ most_worksheet  MOST 工序單 (WI)
                 ├─ wi_row (方法步, 穩定 id) ── most_cycle (GM/CM 七格填值)
                 └─ level_entry (層級系統標註, FK→wi_row)
```

旁掛（跨多處共用）：
```
work_vocab_item  詞彙庫主數據（~~object/component/tool/from/to/hand~~ 現為 part/tool/place/hand，ADR-043）—— 內部 UUID + external_code
rule_set (+ A/B/G/P/M/X/I 子表)  版本化 MOST 規則（計算引擎讀這個）
code_prefix_registry / external_code  對外編碼治理
bom_import / bom_item  BOM 暫存與料表（Q3 預留）
audit_log  稽核
```

```mermaid
erDiagram
  SITES ||--o{ PRODUCTS : has
  PRODUCTS ||--o{ SKUS : has
  SKUS ||--o{ PROCESS_VERSIONS : has
  PROCESS_VERSIONS ||--|| MOST_WORKSHEETS : contains
  MOST_WORKSHEETS ||--o{ WI_ROWS : has
  WI_ROWS ||--|| MOST_CYCLES : detail
  WI_ROWS ||--o| LEVEL_ENTRIES : annotated_by
  WORK_VOCAB_ITEMS ||--o{ WI_ROWS : referenced_by
  RULE_SETS ||--o{ MOST_CYCLES : snapshotted_by
  SKUS ||--o{ BOM_ITEMS : has
  WORK_VOCAB_ITEMS ||--o{ BOM_ITEMS : component
```

> **三個設計支柱貫穿全表**：(1) 內部 `id` UUID + 對外 `external_code`（§5）；(2) `most_cycle` 快照 `rule_set_version_id`，可回放；(3) `wi_row` 穩定 id，讓改 MOST 不清空 Level。

---

## 1.5 ★ 儲存策略決策：JSONB vs 結構化（混合，單一真相源）

**決策（2026-06-17）：採「關聯式骨幹 + JSONB 葉子」混合，單一真相源，DB 自動投影 + 可重生快取。不採對稱雙軌。**

### 框定
問題不是「JSONB 或正規化二選一」，而是「**哪些事實需要關聯式的力量（FK／跨列查詢／聚合／約束），哪些只是被『擷取存檔』**」。`most_cycle.slot_inputs`（七格輸入）特性：小、有界、強型別、**變體**（GM≠CM、M 為可變陣列）。

### 取捨摘要
| | JSONB | 完全正規化 |
|---|---|---|
| 變體結構/整筆存取(=DTO=前端=LLM) | ✅ | ❌ 多表 join、變體難表 |
| schema 演進 | ✅ 免 migration | ❌ 每次 migration |
| FK 完整性 / 跨筆查詢聚合 | ❌ JSONB 內 id 不受 FK 約束、查詢較鈍 | ✅ |

### 判斷準則（逐欄套用）
> 欄位若被 **引用(FK)／跨列查詢／聚合／DB 約束** → **升成 column**；只是被 **擷取存檔** → **留 JSONB**。

依此：
- **升成 column**：`seq_kind`（要篩）、`rule_set_version_id`（FK，回放）、`total_tmu`/`total_seconds`（要聚合）。
- **vocab 引用走 `wi_rows` FK 欄**（object/from/to/tool）——不放 slot_inputs，確保引用完整性與「哪些列用了 DIMM」這類查詢。
- **留 JSONB**：純方法細節（距離、選項 id、修飾、M 分量陣列、精度旗標）= `slot_inputs`；入口由 Pydantic 驗證形狀。

### 「雙軌與同步」——不要真雙軌
真雙軌（同一資料兩份可寫副本）＝同步地獄、會漂移（資料層版的「三套定義」病）。改用：

1. **同一事實只存一處**：升上來的 column 是獨立事實(FK)或衍生值，不是 JSONB 的副本。
2. **要查 JSONB 內欄位又不重複存 → 用 DB 自維投影**（DB 負責同步、零同步程式）：
   - **GENERATED 欄位**：`seq_kind text GENERATED ALWAYS AS (slot_inputs->>'seq_kind') STORED`（值只活在 JSONB，欄位是 DB 自動投影）。
   - **表達式 GIN 索引**：直接索引 `slot_inputs` 路徑。
   - **物化視圖**：跨筆分析用，DB 刷新。
3. **衍生值（`computed`/`narrative_zh`/total）＝可重生快取**，真相＝`slot_inputs + rule_set_version`；**對帳＝重算覆寫**，無雙向同步。

> 一句話：**寫入只有一個真相源（slot_inputs）；其餘要嘛是 DB 自動投影、要嘛是可重生快取，都不需手寫同步邏輯。**

### LLM/Agent 未來（加分而非衝突）
- Agent 吐 cycle DTO(JSON) → **走與 UI 相同的 validate+compute 路徑**（SequenceError / R1–R9 即 agent 輸出護欄，不開後門）。
- 查詢/推理用第 2 點的關聯式投影；語意搜尋未來加 embedding 存放（靠 external_code/穩定 id 指涉，不靠中文名）。
- 分工：**JSONB 擷取讀寫 ｜ 關聯式投影查詢聚合 ｜ embedding(未來) 語意**，三者單一真相、非雙軌。

### 何時才正規化某格
**可延後**——等真的開始頻繁查它再做（加 GENERATED 欄或 trigger/物化視圖維護的投影表），仍不必把寫入改雙軌。

---

## 2. 階層表（廠區 → … → level）

### 2.1 `sites`（廠區）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | 內部主鍵 |
| `external_code` | text UNIQUE | 對外碼，如 `SITE001`（§5） |
| `name_zh` / `name_en` | text | 中/英名（i18n，見 §8） |
| `is_active` | bool | 軟停用 |
| `created_at`/`updated_at` | timestamptz | 稽核時戳 |

### 2.2 `products`（產品）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | |
| `site_id` | UUID FK→sites | 所屬廠區 |
| `external_code` | text UNIQUE | 如 `PRD0001` |
| `name_zh`/`name_en` | text | 產品名 |
| `description` | text | 說明 |
| `is_active` | bool | |

### 2.3 `skus`（SKU / 機種）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | |
| `product_id` | UUID FK→products | |
| `sku_code` | text | SKU 本身的對外碼（常即外部碼，如 `HDL5X_AVERY05`）；建議同時當 `external_code` |
| `name_zh`/`name_en` | text | |
| `attributes` | JSONB | 外部屬性預留（規格、料號群） |
| `is_active` | bool | |

### 2.4 `process_versions`（版本 / 輕量 SOP）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | |
| `sku_id` | UUID FK→skus | |
| `version_no` | text | 版本號（v1、v2…） |
| `status` | text | `draft` / `published` / `retired`（決策：輕量版本快照） |
| `effective_from`/`effective_to` | timestamptz | 生效期間 |
| `created_by` | UUID FK→users | 建立者（IE） |
| `published_by` | UUID FK→users | 發布者（manager+，呼應 rule-set 治理） |
| `published_at` | timestamptz | |
| `notes` | text | |

> **嚴格 1:1**（2026-06-17 決議）：一個 version ＝一份 WI 工序單。詳見 §2.9 生命週期/另存新檔。**發布即凍結**：published 後不可改，要改→另存新檔開新 version。

### 2.5 `most_worksheets`（MOST 工序單 / WI 表頭）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | |
| `process_version_id` | UUID FK→process_versions **UNIQUE** | 嚴格 1:1（§2.9） |
| `model_label` | text | WI 表頭 MODEL 欄 |
| `analyst` | text | ANALYST 欄 |
| `study_date` | date | DATE 欄 |
| `default_rule_set_version_id` | UUID FK→rule_sets | 此單預設採用的規則版本 |
| `status` | text | 與 version 同步或獨立（草稿/完成） |
| `distance_check_required` | boolean NOT NULL 預設 false | 距離完成檢查開關（[ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D6，migration `v2_0052`）。為 true 時，核准要求每一列都有 `distance_status`，否則 `409 DISTANCE_STATUS_MISSING`。只在 `commit_drafts` 內打開（現只經 `POST /worksheets/{id}/work-rows/confirm`；舊 `drafts/commit` 端點已於 2026-12-17 移除，ADR-041〈F5 追記：移除舊端點〉），之後不關；clone 複製此值；既有工時表為 false、不檢查 |

### 2.6 `wi_rows`（方法步 / 工序列）— **穩定 id 是關鍵**
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | **跨編輯穩定**；Level 與 cycle 都 FK 它，改 MOST 內容不換 id → Level 標註不流失 |
| `worksheet_id` | UUID FK→most_worksheets | |
| `seq_no` | int | 列序（顯示順序，可調不影響 id） |
| `sub_activity` | text | SUB_activities（子活動描述） |
| `key_parts` | text | Key Parts |
| `hand` | text | `LH`/`RH`/`BH` |
| `object_vocab_id` | UUID FK→work_vocab_items | 作業物件/元件（必填） |
| `from_vocab_id` | UUID FK→work_vocab_items | 從哪裡（選填） |
| `to_vocab_id` | UUID FK→work_vocab_items | 到哪裡（選填） |
| `tool_vocab_id` | UUID FK→work_vocab_items | 器具/治具（選填） |
| `frequency` | numeric | 次數（≥1，允許分數） |
| `simo_group_id` | text | 同組＝雙手同時（SIMO；指派 UX 待 C5） |
| `distance_status` | text NULL | 距離狀態（ADR-038 D6，CHECK `ck_wi_rows_distance_status`）：`confirmed`（建議或 DSX 結果經人確認）｜`manual`（人工填）｜`not_applicable`（此動作無距離）；空＝未標示。檢查只看狀態、不看數值（A0 是合法值），也不驗證標示是否正確。整份存檔沒帶此欄＝保留同 id 既有值，帶 null＝清除；clone 複製。**不入 `content_hash`**，下游不得以雜湊相同當作沒變 |
| `source_text` / `source_group_key` / `source_row_no` | text NULL ／ text NULL ／ integer NULL | 原話（上傳或輸入的那一句）、同一句的分組鍵（取自草稿 `group_key`）、上傳檔列號（ADR-038 追記 2026-12-22，migration `v2_0064`）。顯示資訊：**不入 `content_hash`**；整份存檔不能改（既有列保留、新列為空，`WiRowSaveIn` 沒有這三欄）；草稿寫入時帶入、clone 複製；人工新增三欄皆空。既有列由 `scripts/backfill_wi_row_source_text.py` 回填 |
| `provenance` | text | `manual` / `bom_draft`（Q3：BOM 產生的草稿標記）；**規劃中（尚未實作）**：加 `ai_external`（外部 ai_service 建議經人工採用的列），由伺服器依 `review_item_id` 設定、前端不得傳值；採用路徑見 [ADR-037](../decisions/ADR-037-ai-service-integration.md) D5 |
| `created_at`/`updated_at` | timestamptz | |

### 2.6b `wi_draft_rows`（工作區編輯區草稿）

> 欄位全貌以 migration `v2_0051`（W1）、`v2_0053`（W3）與 `models/v2/wi_draft.py` 為準。決策見 [ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D2／D3。下表只列 W3 加的三欄（2026-11-24，W3，依審查建議，Howard 授權）。

| 欄位 | 型別 | 說明 |
|---|---|---|
| `source_rule_set_id` | UUID NULL FK→rule_sets（`ON DELETE SET NULL`） | 草稿建立（或最後一次確認）時，目標工時表的 `default_rule_set_id`。寫入時若與工時表現值不同 → 該草稿過期（`rule_set_changed`）。既有列由 migration 以工時表目前的規則版本回填，不會因升級被判過期 |
| `parse_snapshot` | JSONB NULL | 解析產生的草稿（單句 AI、整份上傳）在建立當下的紀錄：`complete`、`issues`（≤50 筆，每筆 ≤200 字）、`cycle_hash`（建立時 cycle 的雜湊，不含 `rule_set_code`，用來判斷人有沒有補過）、`import_input_hash`（Excel 列的 `input_hash`）、`ai_status`、`action_id`、`routing_status`、`wi_group_truncated`、`candidates_dropped`。人工建的草稿為 NULL。`complete=false` 且 cycle 雜湊未變 → 確認與寫入回 409 `DRAFT_INCOMPLETE`。確認時 `import_input_hash` 更新為 Excel 列現值 |
| `stale_reason` | text NULL | 過期原因，CHECK `ck_wi_draft_rows_stale_reason`：`rule_set_changed`｜`import_row_changed`。寫入偵測到過期時，另開交易把草稿退回 `pending` 並記此欄；再次確認時清除 |

- migration `v2_0053` 的 downgrade：有任何**尚未寫入**的草稿帶 `parse_snapshot` 或 `stale_reason` 就拒絕（丟掉它們會讓不完整的 AI 草稿通過寫入檢查）；已寫入的草稿不計。
- 草稿一律追加到工時表表尾、不引用既有列，所以 stale 只看規則版本與 Excel 列，不看 worksheet revision。

### 2.6c SKU 設置版本、區域與物件歸區（五張表）

> 欄位全貌以 migration `v2_0054`（W7a）與 `models/v2/zone.py` 為準；決策見 [ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5。（2026-11-24，W7a，依審查建議，Howard 授權）

| 表 | 重點 |
|---|---|
| `zone_categories` | 區域類別。`code` 唯一；`name_zh`、`name_en`、`sort_order`、`builtin`。`v2_0059` 起固定五種（**2026-12-20 起新擷取只收四種，不含 `assembly`，讀取仍五種**，見 [ADR-043](../decisions/ADR-043-object-categories-and-roles.md) D3；依審查建議，Howard 授權）：`pick` 拿料區、`assembly` 組裝區、`tool` 工具區、`trash` 垃圾桶、`fixture` 治具區（CHECK `ck_zone_categories_fixed_codes`，不可自訂）。~~migration `v2_0054` 的 6 個內建類別（`work_surface`、`incoming`、`outgoing`、`tool`、`fixture`、`other`）與 admin 新增~~ 已由 `v2_0059` 取代（2026-12-12，依審查建議，Howard 授權；ADR-041 §3.5） |
| `sku_layout_versions` | **SKU 設置版本（不可變）**。`id`、`sku_id`（FK skus，CASCADE）、`version_no`（同 SKU 唯一，由 MOST 發，從 1 遞增）、`base_version_id`（NULL＝以原始工作站為底）、`operator`（JSONB，`{code,x,y,z}` 或 NULL；作業員身體中心，站位原點、公分）、`scene`（JSONB 必填，DSX 完整場景，MOST 原樣保存、不解讀，≤ 1 MB）、`scene_hash`、`scene_bytes`、`zone_count`、`created_by`、`created_at`。DB trigger 擋 UPDATE，DELETE 只放行 SKU 刪除的 CASCADE（同 `row_events`），另有 BEFORE TRUNCATE trigger 擋 TRUNCATE（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）（2026-12-12，SKU 設置版本制，Howard 授權；ADR-041 §3.5〈修訂：SKU 設置版本制〉） |
| `sku_zones` | 屬於版本的區域（`v2_0060` 起）。`layout_version_id` FK→`sku_layout_versions`（CASCADE）取代 `sku_id`；`category_id` FK→`zone_categories`（RESTRICT，固定五種）、`name`、`dsx_zone_code`（同版本唯一）、`center_x/y/z`（必填）、`dsx_objects`（JSONB，選填的區內物件清單，只供建議歸區、不是完整名單）。沒有 `dsx_missing_at`、`center_snapshot_id`。與版本同樣不可變（含擋 TRUNCATE）；另有 BEFORE INSERT trigger：只能在建立版本的同一個交易裡新增（比對版本 `created_at` 與交易時間，所以 `created_at` 一律用資料庫 `NOW()`，不用應用程式時間）（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）（2026-12-12，SKU 設置版本制，Howard 授權） |
| `layout_sessions` | MOST 開過的 DSX session（`v2_0060` 新增）。`session_id`（PK）、`sku_id`（FK skus，CASCADE）、`mode`（CHECK `edit`／`view`）、`base_version_id`（NULL＝原始工作站）、`created_by`、`created_at`（`NOW()`）；索引 (`created_by`, `created_at`)。擷取與關閉必須對得上，也用來限每人 1 小時內最多 10 個；記錄保留 24 小時後清（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權） |
| ~~`sku_zones`（`v2_0054`／`v2_0059` 版）~~ | ~~按 SKU 的區域（`sku_id` FK→skus，CASCADE）。`category_id` FK→`zone_categories`（RESTRICT）、`name`（取 DSX 顯示名稱；`v2_0059` 起不再要求同 SKU 唯一）、`dsx_zone_code`（DSX 編號，同 SKU 唯一，`uq_sku_zones_sku_code`）、`dsx_missing_at`（DSX 同步時已無此區域且仍有物件歸區時標記，DSX 回來時清除）、`center_x/y/z`（numeric(10,2) 公分，三欄須同空或同有；DSX 已無時清空）、`center_snapshot_id` FK→`sku_placement_snapshots`（SET NULL）。區域只由「從 DSX 同步」建立與更新；`(id, sku_id)` 唯一，供歸區的複合 FK 使用。~~`dsx_object_id`~~ 已於 `v2_0059` 移除~~ 已由 `v2_0060` 取代（2026-12-12，SKU 設置版本制，Howard 授權） |
| ~~`sku_placement_snapshots`~~ | ~~每次同步一份。`dsx_station_id`、`placement_revision`（DSX 版本）、`placements`（JSONB，`[{object_id,x,y,z,point_source}]`，站內局部座標、公分、原點為作業員站位；`point_source`＝`anchor`｜`station_local`）、`placement_count`、`synced_by`、`synced_at`。每個 SKU 由服務層保留最近 20 份。`v2_0059` 新增 `zones`（JSONB，`[{code,name,type,center_cm}]`）與 `operator`（JSONB，`{code, body_center_cm}`，DSX 沒給為空）（2026-12-12，依審查建議，Howard 授權；暫行格式，待真 DSX 確認）~~ 已由 `sku_layout_versions` 取代並於 `v2_0060` 移除（2026-12-12，SKU 設置版本制，Howard 授權） |
| `sku_object_zones` | 按版本（`v2_0060` 起）。主鍵 (`layout_version_id`, `vocab_item_id`)；`vocab_item_id` FK→`work_vocab_items`（CASCADE）；`zone_id` 須是同一版本的區域（複合 FK）。這是 MOST 使用者資料，**可編輯**（版本與區域不可變）。讀寫走 `GET／PUT /worksheets/{id}/object-zones`（2026-12-12，SKU 設置版本制，Howard 授權） |
| ~~`sku_object_zones`（按 SKU 版）~~ | ~~(`sku_id`, `vocab_item_id`)→區域，主鍵即這組。`vocab_item_id` FK→`work_vocab_items`（CASCADE）。`(zone_id, sku_id)` 複合 FK→`sku_zones(id, sku_id)`（RESTRICT），保證區域與歸區同屬一個 SKU，且還有歸區時區域不會被同步刪掉（改標 `dsx_missing_at`）。預留 `object_x/y/z`（可空，三欄同空或同有；W7a 不寫入）~~ 已由 `v2_0060` 取代（2026-12-12，SKU 設置版本制，Howard 授權） |

- 版本不可變；之後的距離都用工時表釘住的版本，不即時查 DSX。`most_worksheets.layout_version_id`（可 NULL，FK→`sku_layout_versions`，SET NULL）：第一次算距離或看物件歸區時釘在當時最新版，只在草稿版本寫入；服務層驗證與工時表同 SKU（2026-12-12，SKU 設置版本制，Howard 授權）。~~快照不可變；之後的距離都用快照，不即時查 DSX。~~
- migration `v2_0054` 的 downgrade：有任何區域、快照、歸區或非內建類別就拒絕。
- migration `v2_0060`：開發期資料（區域、歸區、快照、距離建議）一律清除、不轉換（ADR-041 §3.2 D6）；downgrade 有資料時拒絕（2026-12-12，SKU 設置版本制，Howard 授權）。
- 與 `work_vocab_items.external_code` 的 DSX 綁定並存，互不影響（ADR-038 D7）。

### 2.6d 距離建議與建模政策預設（兩張表）

> 欄位全貌以 migration `v2_0055`（W7b）與 `models/v2/distance.py` 為準；決策見 ADR-038 D5.6 的 W7b 追記。（2026-11-24，W7b，依審查建議，Howard 授權）

| 表 | 重點 |
|---|---|
| `wi_row_distance_suggestions` | 一列一格的距離建議。`worksheet_id` FK→`most_worksheets`（CASCADE）；`wi_row_id` **軟參考**（無 FK：整份存檔會刪除重建 `wi_rows`，有 FK 會連帶刪掉建議；列被刪後留下的建議由讀取時過濾、下次計算時清掉）；`slot`（`a0`｜`a3`｜`m3`｜`a6`）；`status`（`suggested`｜`needs_ie`｜`unavailable`）；`field`（`reach_cm`｜`foot_cm`｜`distance_cm`）；`distance_cm`（numeric(8,1)）；`reason`；`endpoints`（JSONB，`{from, to}` 的出處）；~~`snapshot_id` FK→`sku_placement_snapshots`（SET NULL）~~ `layout_version_id` FK→`sku_layout_versions`（SET NULL；`v2_0060` 改名，2026-12-12，SKU 設置版本制，Howard 授權）；`threshold_cm`、`person_offset_cm`、`modeling_policy_version_id`（FK，RESTRICT）；`computed_by/at`、`applied_by/at`。唯一鍵 `(worksheet_id, wi_row_id, slot)`；CHECK：`suggested` 必須有 `field` 與 `distance_cm`。`person_offset_cm` 仍存政策設定值；實際使用的「人」位置看 `endpoints`（`source=dsx_operator`｜`person_offset`，2026-12-12，依審查建議，Howard 授權） |
| `modeling_policy_defaults` | 新建工時表使用哪個建模政策版本。主鍵 `code`；`version_id` FK→`modeling_policy_versions`（RESTRICT）；`set_by`、`set_at`。明確指定，不以 `MAX(version_no)` 隱式選版（R2a）。migration 種入指向 V1 的一列；沒有列時 `policy_service` 退回 V1 |

- 距離設定（門檻、人端偏移）不是獨立表，放在 `modeling_policy_versions.policy_json["distance"]`；沒有這段的版本用程式常數 `DEFAULT_DISTANCE_SETTINGS`（凍結）。
- migration `v2_0055` 的 downgrade：有任何距離建議、或預設不是 V1 就拒絕。同一 migration 修正 `v2_0054` 三個 CHECK 約束名（重複前綴）。

### 2.6e `wi_text_translations`（WI 文字的翻譯記憶，zh↔en）

> 欄位全貌以 migration `v2_0061`、`v2_0062` 與 `models/v2/i18n.py` 為準；決策見 [ADR-040](../decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) V5 第四刀。（2026-12-15，依審查建議，Howard 授權）

| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | 同時是 `i18n_review_state.scope_key`（`entity_type='wi_text'`、`field='text'`） |
| `source_lang`／`target_lang` | text | `zh`／`en`（CHECK `source_lang`、`target_lang`），且兩者不同（`v2_0062` 起；原 `v2_0061` 只允許 zh→en）。含漢字的原文是 zh→en；沒有漢字且有 3 個以上連續拉丁字母單字的是 en→zh |
| `source_text` | text NOT NULL | 原文（中文或英文，依 `source_lang`），1–2000 字（CHECK `source_len`）；與 `source_lang`、`target_lang` 組唯一（`uq_wi_text_translations_source`） |
| `target_text` | text NULL | 譯文（`target_lang` 的語言），1–4000 字（CHECK `target_len`）；空＝待翻譯 |
| `auto_attempts`、`auto_last_at` | int（≥ 0）、timestamptz NULL | 自動翻譯的嘗試次數與最近時間（退避 10 分鐘、滿 3 次停） |
| `created_at`、`updated_at` | timestamptz | |

- 部分索引 `ix_wi_text_translations_pending`（`created_at`，`WHERE target_text IS NULL`）支援認領待翻譯。
- 一句一列、跨工時表共用；`wi_rows`（`wi_group`、`sub_activity`）、`content_hash`、存檔、另存新檔不動，用中文原文對應。表不引用 `wi_rows`，沒有 FK，也不清理孤兒。
- 同一 migration 擴充 CHECK：`i18n_review_state.entity_type` 加 `wi_text`（`ck_i18n_review_state_entity_type`）、`field` 加 `text`（`ck_i18n_review_state_field`）；`workflow_audit_log.entity_type` 加 `wi_text`（`workflow_audit_log_entity_type_check`）。
- downgrade（`v2_0061`）：有任何翻譯記憶、`wi_text` 覆核列或 `wi_text` 稽核列就拒絕。
- `v2_0062`（2026-12-17，WI 文字英→中，依審查建議，Howard 授權）：語言 CHECK 放寬為 zh↔en 且 `source_lang <> target_lang`；downgrade 有任何 en→zh 列就拒絕。英文原文不改寫；中文譯文是機器翻譯待覆核，原文與譯文相同表示不需要中文。決策見 ADR-040 D4 追記二。

### 2.7 `most_cycles`（GM/CM 七格填值）— **快照 + 可回放**
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | |
| `wi_row_id` | UUID FK→wi_rows (1:1) | |
| `seq_kind` | text | `GM` / `CM` |
| `rule_set_version_id` | UUID FK→rule_sets | **快照**：算這筆時用的規則版本 → 可回放 |
| `slot_inputs` | JSONB | **權威原始輸入**（使用者選擇：距離 cm、選項 id、修飾、M 分量…），形狀由 Pydantic 驗證 |
| `computed` | JSONB | **快取**（每格 TMU、合計、tech_line）；可由 slot_inputs+rule_set 重算 |
| `narrative_zh` | text | 快取的中文 METHOD 敘述（後端唯一產生，見架構 §D13） |
| `computed_at` | timestamptz | 最後重算時間 |

> 設計取捨：`slot_inputs` 存**原始輸入**（非算好的 index），配 `rule_set_version_id` → 規則改版仍可回放歷史數值。`computed`/`narrative_zh` 是快取，可重生。**前提：同一 rule-set 版本內，選項 id 不可變**（§5、架構 §B6）。

### 2.8 `level_entries`（層級系統標註）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | |
| `wi_row_id` | UUID FK→wi_rows | 連回方法步（穩定 id）→ MOST 改不清空 |
| `worksheet_id` | UUID FK | 冗餘便查 |
| `raw_seconds` | numeric | 原始秒數（＝對應 cycle 的秒數） |
| `coefficient` | numeric | 系數（難度/寬放，>0） |
| `second` | numeric (generated) | `= raw_seconds × coefficient`（動作時長） |
| `number` | text | 分割限制名稱（`nb1`…） |
| `number_count` | int | 分割限制數量（≥1） |
| `ascription` | text | 歸屬名稱（`main` 或空） |
| `level` | text | 歸屬層級；支援 `1` / `1~2` / `1/3`（變動層級） |
| `countersignature` | text | 從屬名稱（`sub*`/`cub*`） |
| `order_in_group` | int | 群組內順序（1=頭列） |
| `machine_count` | int | 機台數（≥1）｜**純儲存、不匯出（ADR-035 D16）** |
| `manpower` | int | 人力（≥1）｜**純儲存、不匯出（ADR-035 D16）** |
| `worker_cub` | text | LB 標記（ADR-035 D7）：wcub*（同人＋跨站排他）→ LB `atomic_group` |
| `offline` | bool | LB 標記：離線節點（LB 橋接）→ `offline_flag` |
| `segment` | text | LB 標記：Q>1 lot 段標籤（同 segment 必同 cub） |
| `station_pin` | int | LB 標記：固定站（1-based）→ `fixed_station` |
| `is_general` | bool | LB 標記：general motion（`part_id=General`、無邊） |
| `general_role` | text | LB 標記：`take_unit`/`scanner`/`transport`（§5.7；enum check） |
| `merge_lock` | bool | LB 標記：鎖合併 → acquire/release 列 `adjustable=0` |
| `action_type` | text | LB 標記：IE 選填顯示標籤（ruling B；投影 §6 第③級來源） |

> **更新（ADR-035，2026-09-12 已落地，migration v2_0046）**：加上述 8 個 LB 標記欄（加法演進 ADR-011）。`general_role` 帶 CHECK（NULL 或三值）。`LevelFieldsIn`／`read_worksheet`（nested `lb_tags`）／`api.d.ts` 同步。

> 驗證規則 R1–R9 見 level 規格 §8.1，由後端引擎執行。

### 2.9 版本生命週期 · 存檔 · 另存新檔（clone）

**1:1 確定（2026-06-17）**：`process_version ↔ most_worksheet` 嚴格 1:1（`worksheet.process_version_id` UNIQUE）。一個版本＝一份 WI；clone 時把「version + worksheet + 所有 wi_rows/cycles/level_entries」當**一個聚合（aggregate）**整體處理。

**狀態機**：`draft → published → retired`。draft 可改；published 凍結唯讀；retired 封存。

**三種「存」**（實現 level 需求「區分上傳/暫存」）：

| 動作 | 意義 | 影響 | 權限 |
|---|---|---|---|
| **暫存/存檔 (save)** | draft 工作副本就地更新（自動 debounce + 手動） | 現行 draft 的 rows/cycles/level | IE |
| **發布 (publish / 上傳)** | draft → published，凍結快照 | 版本狀態 | manager+ |
| **另存新檔 (save-as / clone)** | 深拷貝整個聚合 → 新 draft 版本 | 新 process_version | IE |

**另存新檔（clone）規則**：

- **新 UUID**：version / worksheet / wi_rows / cycles / level_entries 全給新 id（與來源完全獨立）。
- **照抄不複製**：master data（vocab FK）與 `rule_set_version_id` 指向共用主數據，不拷貝。
- 設 `status=draft`、`version_no=下一號`、清空 `published_*`、`created_by=當前使用者`。
- 記 `source_version_id`（血緣），供日後 diff / 追溯；wi_row 可選記 `source_row_id`。
- **規則版本**：預設**沿用來源** `rule_set_version`（v2 開檔即與 v1 數值一致）；IE 可顯式「升級規則版本」→ 以新版重算 `computed`。

**穩定 id 範圍**：`wi_row.id` 在「同一版本的編輯生命週期內」穩定（改 MOST 內容不丟 Level 標註）；**跨版本＝不同 id**（clone 是新文件），以 `source_row_id` 連血緣（選配）。

**並發**：draft 就地編輯採樂觀鎖（`updated_at` / 版本欄）防多 IE 互蓋（E4）。

> 實作備註：1:1 下亦可將 worksheet 表頭欄位併入 process_version 以省一個 join；本規格保持分表 + UNIQUE FK（lifecycle 與 WI content 概念分離），clone 仍以聚合為單位。此為 #2 migration 時的細節選擇。

---

## 3. 主數據（詞彙庫）與外部界接

### 3.1 `work_vocab_items`（器具/從/到/物件/元件/手勢）
| 欄位 | 型別 | 說明 |
|---|---|---|
| `id` | UUID PK | 內部主鍵 |
| `external_code` | text UNIQUE (nullable) | 對外碼（§5）；發碼前可空 |
| `kind` | text | ~~`object`/`component`/`tool`/`from`/`to`/`hand`~~ 現行為 `part`/`tool`/`place`/`hand`（`v2_0063`；舊值只在輸入時接受並換成新值，見 [ADR-043](../decisions/ADR-043-object-categories-and-roles.md) D1、§5；2026-12-20，依審查建議，Howard 授權） |
| `name_zh`/`name_en` | text | 中/英名（i18n；外部對接常需英文/碼） |
| `site_id` | UUID FK (nullable) | 廠區專屬；空＝全域共用 |
| `source_system` | text | **誰是權威來源**：`local`/`mes`/`erp`/`plm`（守門，外部擁有者唯讀） |
| `attributes` | JSONB | 外部欄位預留（料號、規格…） |
| `is_active` | bool | 軟停用 |
| `deleted_at` | timestamptz (nullable) | 軟刪（被歷史 WI 參照者不可硬刪，見 §8） |

> 既有 `work_vocab_items` 已有 `kind`，**擴充 `tool`/`component` 與 `source_system`/`name_en`**。

---

## 4. BOM 自動產生 sequence model（Q3：可行性與預留）

### 4.1 可行到什麼程度？
**坦白說：BOM 不能直接產出「正確」的 sequence model，但可以產出「草稿骨架」讓 IE 修。**
- BOM 告訴你**有哪些元件、結構/數量**；但 **MOST 需要的是「動作方法」**（伸手幾公分、怎麼抓、怎麼放）——這 BOM **沒有**。
- 所以可行的是 **草稿產生器**：BOM 每個元件 → 自動產生一列 WI（如「取得元件 X → 放置到父件」的預設 GM cycle，距離/抓放給預設值），標 `provenance='bom_draft'`，**IE 再逐列補方法與距離**。
- 全自動、零人工的「BOM→精確工時」**不可行**（缺方法資訊）。其信任邊界與 [WI AI Parser 規格](wi-ai-parser-system-spec.md) 相同：只能產生草稿，須經 IE 確認與權威引擎驗證。

### 4.2 現在要預留什麼（讓日後接得上）
| 預留 | 作法 |
|---|---|
| 元件為一等主數據 | `work_vocab_items.kind='component'` + `external_code` 對應 BOM 料號 |
| WI 列可溯源元件 | `wi_rows.object_vocab_id` 指向 component；`provenance` 標草稿/人工 |
| BOM 暫存與料表 | `bom_imports`（staging）→ `bom_items`(sku_id, parent_item_id, component_vocab_id, qty, level) |
| 產生器輸出對齊引擎 | 草稿產生器輸出**同一個 cycle DTO**（slot_inputs），與手填走同路徑 |
| 信心/狀態 | `provenance` + 未來可加 `confidence`，UI 標示「待 IE 確認」 |

> 結論：**現在不必為 BOM 做複雜結構，只需 (a) 元件主數據化+external_code、(b) wi_row 可指元件+provenance、(c) BOM staging 表**。日後產生器是「讀 BOM → 吐 cycle DTO 草稿」的一個 service，不動核心。

---

## 5. external_code 設計（Q5：確認你的理解 + 細節）

**你的理解正確**：external_code 讓**外部/其他系統方便對接與理解**，且是**非中文、語言中立**的對照鍵。補充其完整定位：

| 性質 | 說明 |
|---|---|
| 人＋機可讀 | 如 `OBJ0001`、`TOL0003`——人看得懂、程式好解析、可掃碼 |
| **跨系統穩定鍵** | 對方系統拿 `OBJ0001` 就能唯一定位這筆主數據，不與別表/別環境的「id=1」混淆 |
| **語言中立** | 不依賴中文；對接英文/他國系統或非中文環境的對照基準（你說的「非中文字對照」） |
| 全系統唯一 | 跨表、跨匯出檔皆唯一（用 `code_prefix_registry` 發碼） |
| 內外分工 | 內部 JOIN 用 UUID；對外/匯出/掃碼用 external_code（雙軌並存最彈性） |

**前綴治理 `code_prefix_registry`**（既有，沿用）：
| prefix | kind | 範例 |
|---|---|---|
| `SITE` | 廠區 | SITE001 |
| `PRD` | 產品 | PRD0001 |
| `OBJ` | 物件 | OBJ0001 |
| `CMP` | 元件 | CMP0001 |
| `TOL` | 器具 | TOL0001 |
| `LOC` | 場景(從/到) | LOC0001 |

- 欄位：`prefix`, `kind`, `description`, `next_seq`, `issuer_role`。發碼權責建議 manager+。
- **重要約束**：external_code 一旦發出且被歷史 WI/匯出引用，**不可重用、不可改語意**（穩定性是它的全部價值）。

---

## 6. Clean Architecture：資料來源可抽換（回顧）

```
Domain（純）   VocabItem/Tool/Location/Component/Bom；MostEngine
Port          MasterDataProvider（get_objects/get_tools/get_locations/get_components）
Adapter       今: LocalDbProvider(PG)   ｜ 日後: MesProvider/ErpBomProvider/PlmProvider
```
- service 只依賴 Port；換外部來源＝換 adapter（DI 設定），領域與 service 不動。
- 外部資料流：外部系統 → `staging` → 驗證/對映 external_code → 正式表；本地 read-through cache 保表單即時。
- `source_system` 守門：外部擁有者唯讀，避免本地覆蓋。

---

## 7. 匯出真實 WI 與對應 Level System（Q4）

`export_service` 由同一份權威資料渲染（單一來源，不另算）：

| 匯出物 | 格式 | 內容/對齊 |
|---|---|---|
| **WI 工序單** | **xlsx**（對齊 1128 欄位：SUB/Key Parts/HAND/METHOD/SEQUENCE A B G…/Freq/SIMO/TMU）、PDF（現場張貼） | 直接套你們現有 Excel 工作流 |
| **Level System 表** | xlsx / JSON | 內容/原始秒數/系數/Second/Number/Number_Count/Ascription/Level/Countersignature/order |
| **對 LB 輸出** | JSON（合約：nodes/precedence/cub/number） | 給線平衡 project |

- 匯出**內嵌 external_code**，讓對方系統可對照。
- 匯出快照當時 rule-set 版本與計算結果（可重現）。

---

## 8. 我認為很重要、你還沒提到的補充

| # | 主題 | 為何重要 / 設計 |
|---|------|----------------|
| E1 | **參照完整性 + 軟刪** | 詞彙/元件被「已發布 WI」引用後**不可硬刪**，只能 `is_active=false`+`deleted_at`；否則歷史工時單會斷鏈、無法回放 |
| E2 | **多語名稱 (i18n)** | 各命名實體用 `name_zh`/`name_en`（呼應你「非中文對照」）；external_code 語言中立、name 多語並存 |
| E3 | **稽核與版本歷史** | `audit_log`（誰、何時、改了什麼）+ process_version 版本鏈；IE 治理與追溯必備 |
| E4 | **並發編輯** | 多 IE 同編一份 WI 需 worksheet revision 樂觀鎖；詳見 [Domain Evolution Spec](domain-evolution-and-ai-readiness-spec.md) §6。 |
| E5 | **rule-set 完整性 gating** | 發布 rule-set 版本前檢查各表齊備；引擎遇缺表**報錯不可回 0** |
| E6 | **單位一致性** | TMU↔秒（×0.036）只在一處換算；難度係數只在 Level 乘一次，勿在 WI 與 Level 重複乘 |

---

## 9. 待確認（含先前 IE 清單）
- 各分類**權威系統**：元件→PLM/ERP？器具→工具主檔？從/到→MES 線體佈局？（決定哪個 adapter 先做）
- external_code **前綴規則與發碼權責**最終版。
- process_version 與 worksheet 是否永遠 1:1（或一版本多線體工序單）。
- 既有 IE 待確認：C1 機台/人力分攤、C2 Level 巢狀>2、C4 B 選用、C5 SIMO 指派（[level §14](../core-logic/level-system-core-logic-spec.md#14--需找人ie確認清單user-尚未回答須對外確認)）。

---

*本規格與架構 v2 同步維護；確認後納入 P0/P1 的 migration 設計。*
