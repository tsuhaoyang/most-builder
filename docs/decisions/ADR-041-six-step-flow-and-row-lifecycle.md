# ADR-041：六步流程、右側抽屜與每列的處理紀錄

## 狀態

🟢 **accepted**（2026-12-12，Howard 核可；§1 流程、§2 畫面（依試用原型 `docs/prototypes/adr-041-flow.html`）、§3 資料模型、§4 交付切法全部同意）。

- **關聯**：
  [ADR-039](ADR-039-worksheet-centered-flow.md)（四步分頁；**本 ADR 取代其步驟結構**）、
  [ADR-040](ADR-040-zone-first-parse-candidate-objects-bilingual.md)（步驟 1 五個子步驟；**本 ADR 取代其子步驟畫面，D1 的處理順序與計算規則不變**）、
  [ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md)（編輯區、距離；I2「草稿不出現在工時表讀取」不變）、
  [ADR-037](ADR-037-ai-service-integration.md)（**修訂 D4**：AI 內容改為逐列檢視、最後一次確認）。
- **起因**：2026-12-12 Howard 在驗收環境試用。
  1. 編輯區按「編輯」會把內容帶到頁面最上方的編輯器，列數一多（例 500 列）就要一直捲動。
  2. 子步驟要人自己切、「計算」要人記得按，草稿先顯示 TMU、算完距離又變。
  3. 歸區在步驟 1、2 各有一份；步驟 2 的不能批量。
  4. 工序關係的屬性面板在頁首，選第 400 列要捲回最上方。
  結論：畫面是照資料結構拼出來的，不是照使用者的工作順序。

## 1. 流程：六步（✔ Howard 2026-12-12）

| 步驟 | 使用者做什麼 | 系統自動做什麼 |
|---|---|---|
| 1 工作站 | 在 DSX 擺好工作站後，按「從 DSX 同步」 | 區域與作業員位置都從 DSX 帶入（唯讀）；這個 SKU 已同步過就標「已完成」 |
| 2 輸入 | 手填／單句／整份上傳 | 單句、整份送 AI 解析（手填不送）；解析完連到詞彙（既有或候選） |
| 3 物件歸區 | 這批輸入用到的物件，複選後一次歸區 | 已歸區的物件自動帶入；歸區後自動算 A、B，組回語句與 TMU |
| 4 草稿與工時表 | 新增、刪除、修改（右側抽屜）；最後按一次「確認」 | 確認時寫入工時表 |
| 5 工序關係 | 列表＋固定的右側屬性面板 | |
| 6 審核／發布 | 核准、匯出 | |

- **只確認一次**：不再分「確認」與「寫入」。使用者在步驟 4 逐列看過、可修改，最後一次確認全部。
  確認時有「擋下」的檢查就不准確認，列出那些列，點一下打開抽屜處理（見 §3.4）。
- **TMU 只在距離算完後顯示**。手填時選的物件已歸區就當場算；還沒歸區的顯示「距離待歸區」，不先給會變的值。
- **步驟 4 冒出新物件**（使用者手填加的）：表上方顯示「有 N 個物件未歸區」，可就地批量歸區，不必回步驟 3。
- **步驟 4 是同一張表**：未確認的草稿與已寫入的工時表列一起顯示，新的標「未確認」。原 ADR-039 的步驟 2「動作與距離」拿掉。
- **補輸入**：回步驟 2 輸入，新內容照 2→3→4 再走一次，接在表尾。
- **步驟可自由切換**（ADR-039 的原則不變），步驟列標示每步是否完成。

### ADR-037 D4 的修訂（✔ Howard 2026-12-12）

原文「採用一律逐項，不提供批次接受」（Howard 2026-11-14）改為：**AI 與匯入的內容逐列顯示、可逐列修改，最後一次確認全部**；
有擋下檢查的列一定要人處理過才能確認。審核畫面仍標「AI 建議」與「AI 推定」；`wi_ai_auto_enabled` 仍硬關（不經人看過不寫入）。

## 2. 畫面（✔ Howard 2026-12-12）

可點選的試用原型在 `docs/prototypes/adr-041-flow.html`（假資料，只示範流程與版面；A、B、TMU 是假算法）。

### 2.1 共用的版面

```
┌ 工時表標頭：產品 / SKU · 線別 · 版本 · 狀態 · 未存檔提示 ────────────────────────┐
│ ① 工作站 ✓  ② 輸入  ③ 物件歸區 (3)  ④ 草稿與工時表 (12 待處理)  ⑤ 工序關係  ⑥ 審核發布 │
└──────────────────────────────────────────────────────────────────────────────┘
```
步驟名後的數字＝這一步還有幾件事要人處理。

### 2.2 右側抽屜（步驟 2 手填、步驟 4、步驟 5 共用）

點列上的「編輯」從右側滑出，列表不動，關掉回到原位（參考舊 8877「動作模組詳情」）。

```
┌ 列表（不動）──────────────────────────┐┌ 抽屜：第 37 列 ─────────────── ✕ ┐
│ ☐ 37  右手從料盒拿取螺絲…  58 TMU  ⚠  ││ MI 語句（預覽）                    │
│ ☐ 38  …                              ││ 動作語句（原文）                    │
│ …                                    ││ 同動於（SIMO）                      │
│                                      ││ 使用手｜頻率                        │
│                                      ││ 交錯句型列（格位、物件、元件、位置） │
│                                      ││ 基礎 TMU｜有效 TMU｜CT              │
│                                      ││ [內容] [處理紀錄]                   │
│                                      ││             [取消] [套用]           │
└──────────────────────────────────────┘└────────────────────────────────────┘
```
- 「處理紀錄」分頁列出這一列的歷史（§3.3 `row_events`）。
- 抽屜裡上一列／下一列可直接切換，不必關掉。

### 2.3 步驟 1 工作站（✔ Howard 2026-12-12）
只有「從 DSX 同步」，畫面唯讀：作業員（身體中心座標）＋區域表（類型、DSX 編號、中心座標、已歸區的物件數）。
不讓使用者取名或綁定 DSX 物件——區域本來就由 DSX 定義。沒有同步過時，步驟 3 提示先完成這一步。

- **區域類型固定五種**：拿料區、組裝區、工具區、垃圾桶、治具區。例：人工組裝「從拿料區拿零件、裝到組裝區的主板（輸送帶上）」。
- **同類型可能有多個**（例：左右各一個拿料區），以 DSX 的編號區分，畫面顯示「拿料區 PICK-01」。
- **DSX 不知道零件放在哪個位置**，所以步驟 3 要人歸區。
- **人的位置**：身體中心座標由 DSX 提供（作業員位置）；DSX 沒提供時才退回建模政策的人端偏移（ADR-040 D3 的 95 cm）。
  座標原點＝作業員站位：DSX 區域與作業員身體中心都是以作業員站位為原點的站內局部座標（公分，Z 朝上）（2026-12-12，座標原點與人的位置，Howard 授權）。真 DSX 是否照此提供仍待 DSX 確認（§5 第 3 點），MOST 的設計與計算不因此改變。
- **DSX 設置按 SKU**：區域、中心座標、作業員位置、物件歸區都跟著該 SKU。不同廠區的同一個 SKU 編號是不同的 SKU（skus 掛在廠區→產品底下），各自有自己的設置，不共用（2026-12-12，DSX 設置按 SKU，Howard 授權）。

### 2.4 步驟 2 輸入
三個分頁：手填（交錯句型列，按「加入」進草稿）、單句、整份上傳。下方只顯示「這次輸入產生了幾列、幾列解析不完整」，不顯示整張表。

### 2.5 步驟 3 物件歸區
```
篩選：[全部] [未歸區 (3)] [AI 推定 (5)]                    已選 2 個 → [區域 ▼] [歸區] [取消歸區]
☐ 料盒（候選）     從哪裡 · 6 列   AI 推定   未歸區
☐ 螺絲             目標物 · 4 列             螺絲盒區
…
2 列沒有物件（例：目視確認），在步驟 4 標「此動作無距離」。
```
歸區或取消後自動重算受影響的列。

### 2.6 步驟 4 草稿與工時表
```
篩選：[全部] [待處理 (12)] [未確認 (19)] [AI 推定] [人改過] [計算過期]      [確認全部未確認的列]
☐ #  狀態    處理紀錄           動作（MI 語句）                     TMU    問題
☐ 1  已寫入  ● ● ● ○ ●          右手從料盒拿取「螺絲」…              58
☐ 16 未確認  ● ● ● ● ○          雙手從［自］抓握「主板」…           —      未歸區：料架　[編輯]
☐ 17 未確認  ● ✕ ○ ○ ○          …                                   —      解析不完整（缺 G）[編輯]
```
- 「處理紀錄」五格：解析、連詞彙、計算、人工修改、確認。綠＝完成、灰＝不需要、黃＝過期、紅＝失敗；滑過去看時間與人。
- 勾選後可批量：刪除、標「此動作無距離」。
- 「確認全部未確認的列」：有擋下的列時不執行，改成篩出那些列。

### 2.7 步驟 5 工序關係
列表在左，屬性面板固定在右側（sticky，捲動列表時不動）；選第 400 列面板直接顯示它的屬性。

### 2.8 步驟 6 審核／發布
沿用目前步驟 4（檢查清單、核准、候選物件、匯出、簽核歷程）。

## 3. 資料模型（✔ Howard 2026-12-12，六點）

### 3.1 現況的兩個限制
- **存檔整批重建**：`save_worksheet` 先刪掉這份工時表所有 `wi_rows` 再用原 id 重寫；FK 掛在 `wi_rows` 且 CASCADE 的資料每存一次就被刪。
- **寫入換 id**：草稿寫入時 `wi_rows.id = uuid4()`，同一列有兩個 id。

### 3.2 決策
- **D1 一列一生一個 id**：寫入工時表時 `wi_rows.id` 沿用草稿 id（`committed_wi_row_id` 保留，值等於草稿 id）。
- **D2 兩張表、畫面合成一張**：`wi_draft_rows` 與 `wi_rows` 不合併；匯出、LB、Level、核准、content hash 只讀 `wi_rows`（ADR-038 I2 不變）。
  步驟 4 由新端點把兩邊合併回傳。
- **D3 處理狀態用兩張新表**（不放 JSON 欄位）：`row_stages`（每列每階段的目前狀態）、`row_events`（只追加的歷史）。
  兩張都**不對 `wi_rows`／`wi_draft_rows` 設 FK**（避免存檔重建時被刪），只對 `most_worksheets` 設 FK（CASCADE：跟著工時表走）。
- **D4 檢查結果不存**：讀取時由後端算出回傳（§3.4），前端只顯示。
- **D5 列舉用 CHECK**：新增階段或結果只改 CHECK（加法演進，ADR-011）；凍結測試守住列舉。
- **D6 舊資料不補**：開發階段，既有草稿與工時表列沒有處理紀錄，畫面顯示「—」（Howard：資料可移除）。

### 3.3 DDL 草稿

```sql
-- 每列每階段的目前狀態（會更新；主鍵 row_id + stage）
CREATE TABLE row_stages (
  row_id          uuid        NOT NULL,                 -- 列的終身 id（草稿 id＝工時表列 id）；不設 FK
  worksheet_id    uuid        NOT NULL REFERENCES most_worksheets(id) ON DELETE CASCADE,
  stage           text        NOT NULL,
  outcome         text        NOT NULL,
  actor           text        NOT NULL,                 -- 員工編號；系統做的記 'system'
  occurred_at     timestamptz NOT NULL DEFAULT now(),
  fingerprint     text,                                 -- compute：輸入指紋（物件、區域、座標快照、政策版本、格位）
  ref_id          uuid,                                 -- parse：ai_parse_runs.id；import：import_rows.id
  detail          jsonb       NOT NULL DEFAULT '{}'::jsonb,
  detail_version  smallint    NOT NULL DEFAULT 1,
  PRIMARY KEY (row_id, stage),
  CONSTRAINT ck_row_stages_stage   CHECK (stage IN ('input','parse','link','compute','human_edit','confirm','level','approve')),
  CONSTRAINT ck_row_stages_outcome CHECK (outcome IN ('done','failed','degraded','skipped','stale')),
  CONSTRAINT ck_row_stages_detail_size CHECK (octet_length(detail::text) <= 8192)
);
CREATE INDEX ix_row_stages_ws_stage_outcome ON row_stages (worksheet_id, stage, outcome);

-- 只追加的歷史（不改不刪；跟著工時表走）
CREATE TABLE row_events (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  row_id          uuid        NOT NULL,                 -- 不設 FK
  worksheet_id    uuid        NOT NULL REFERENCES most_worksheets(id) ON DELETE CASCADE,
  stage           text        NOT NULL,
  outcome         text        NOT NULL,
  actor           text        NOT NULL,
  occurred_at     timestamptz NOT NULL DEFAULT now(),
  changes         jsonb,                                -- 前後差異：{欄位: [前, 後]}，只記有改的
  detail          jsonb       NOT NULL DEFAULT '{}'::jsonb,
  detail_version  smallint    NOT NULL DEFAULT 1,
  CONSTRAINT ck_row_events_stage   CHECK (stage IN ('input','parse','link','compute','human_edit','confirm','level','approve','delete')),
  CONSTRAINT ck_row_events_outcome CHECK (outcome IN ('done','failed','degraded','skipped','stale')),
  CONSTRAINT ck_row_events_size    CHECK (octet_length(coalesce(changes::text,'')) + octet_length(detail::text) <= 16384)
);
CREATE INDEX ix_row_events_row ON row_events (row_id, occurred_at);
CREATE INDEX ix_row_events_ws  ON row_events (worksheet_id, occurred_at);
```

| 階段 | 什麼時候寫 | outcome | detail 範例 |
|---|---|---|---|
| input | 草稿建立 | done | `{"source":"manual｜sentence｜upload"}` |
| parse | 解析完 | done（外部 AI 或規則解析）／degraded（降級）／failed（空白匯入草稿）／skipped（手填） | `{"bundle":"…","model":"…"}`，ref_id＝ai_parse_runs |
| link | 連到詞彙 | done | `{"linked":3,"candidates":1}` |
| compute | 算 A、B | done（一律 done；stale 由讀取時比指紋判斷，不寫入，見 F1 第一部分完成狀態） | `{"policy_version":"…"}`，fingerprint |
| human_edit | 人改內容 | done | changes 記前後值 |
| confirm | 最後確認、寫入工時表 | done | |
| level | 工序關係存檔且這列的 level 有變 | done | |
| approve | 工時表核准 | done | `{"process_version_id":"…"}` |
| delete | 列被刪（只在 row_events） | done | `row_stages` 該列刪除 |

- 寫入一律經同一個服務方法（同交易內 upsert `row_stages`＋insert `row_events`），不在各處直接寫表。
- 刪列：刪 `row_stages`、追加一筆 `delete` 事件；`row_events` 保留到工時表被刪。
- 量級：一列約 5–15 筆事件；500 列約 7,500 筆。

### 3.4 檢查（讀取時算，不存）

每條規則是一個獨立類別（Specification），回傳問題代碼、嚴重度、要在抽屜裡打開的欄位。

| 代碼 | 嚴重度 | 條件 |
|---|---|---|
| `object_not_zoned` | 擋下 | 列上的物件／從哪裡／到哪裡在這個 SKU 沒有歸區，且距離狀態不是「此動作無距離」 |
| `parse_incomplete` | 擋下 | 解析不完整且格位沒被人補過（同現行 DRAFT_INCOMPLETE） |
| `distance_missing` | 擋下 | A 有格位算不出，且距離狀態為空 |
| `compute_stale` | 系統自動重算 | `row_stages.compute.fingerprint` ≠ 現在的輸入指紋 |
| `ai_inferred` | 提示 | 位置是 AI 推定（不擋） |

最後確認：跑全部規則，有「擋下」就不准確認，回 409 並列出列與代碼。

### 3.5 工作站與區域（✔ Howard 2026-12-12；DSX 欄位待真 DSX 確認）

區域從「使用者建、綁 DSX 物件」改成「從 DSX 同步」：

| 表 | 現況（ADR-038 D5） | 改為 |
|---|---|---|
| `zone_categories` | 可自訂；內建 作業區／來料區／放料區／工具區／治具區／其他 | 固定五種：`pick` 拿料區、`assembly` 組裝區、`tool` 工具區、`trash` 垃圾桶、`fixture` 治具區（內建、不可自訂） |
| `sku_zones` | 使用者建；`name` 自填、`dsx_object_id` 選填綁定 | 同步時由 DSX 建立／更新：`dsx_zone_code`（DSX 編號，必填，同 SKU 唯一）、類型、中心座標、`name` 取 DSX 顯示名稱；不提供手動新增 |
| `sku_placement_snapshots` | 存 DSX 物件擺放 | 加作業員位置（身體中心座標與 DSX 編號） |

- 同步時 DSX 少了某個區域：該區域標「DSX 已無」，仍有物件歸在它底下時不刪（沿用 ZONE_IN_USE 的保護），提示人重新歸區。
- 開發階段資料可移除（§3.2 D6）：migration 直接重建這三張表的相關欄位，不轉換舊資料。
- 假 DSX（`scripts/dsx_dummy_server.py`）跟著改成回區域與作業員。

### 3.6 物件模型（後端）

```
WorkRow（一列；包住 wi_draft_rows 或 wi_rows＋most_cycles，對外同一介面）
  ├ content           內容（格位、物件、位置、手、頻率…）
  ├ stages: StageLog  讀 row_stages；record(stage, outcome, …) 同時寫 row_events
  ├ checks()          跑全部 Specification
  └ state             草稿 → 可確認 → 已寫入（State：只能照規則轉換）
Pipeline             ParseStep → LinkStep → ComputeStep（Chain of Responsibility；每步：要不要跑、執行、寫紀錄）
Specification        ObjectNotZoned、ParseIncomplete、DistanceMissing、ComputeStale、AiInferred
```

## 4. 交付（✔ Howard 2026-12-12）

| 編號 | 內容 |
|---|---|
| F1 | 資料：migration（`row_stages`、`row_events`）、寫入沿用草稿 id、StageLog 服務、各處理點寫紀錄 |
| F2 | 檢查：Specification、統一列表端點（草稿＋工時表列＋處理紀錄＋檢查）、確認時擋下 |
| F3 | 右側抽屜元件（步驟 2 手填、步驟 4、步驟 5 共用） |
| F4 | 六步分頁：工作站、輸入、物件歸區（自動重算）、草稿與工時表（篩選、批量）、工序關係（固定面板）、審核發布 |
| F5 | 拿掉舊的步驟 2 與 ADR-040 子步驟畫面；整體驗收 |

每項各自 checkpoint、CI、合併；migration 驗 upgrade → downgrade → upgrade。

## 5. 已確認

1. §2 的畫面（版面、抽屜內容、步驟 4 的欄位與篩選）：Howard 2026-12-12 看過試用原型，同意。
2. §4 的交付切法與先後：Howard 2026-12-12 同意。

仍待外部（DSX）確認，不影響本 ADR 核可，但影響 F1／F4 的同步實作：

1. 真 DSX 的區域欄位格式（DSX 編號、類型、中心座標如何給）。
2. 作業員身體中心座標的提供方式與個數。
3. ~~座標原點：以工作站原點，還是以作業員為原點。~~ 已定為作業員站位（2026-12-12，座標原點，Howard 授權）；只剩請 DSX 確認會照此提供區域與作業員身體中心座標。

## 6. F1 第一部分完成狀態（2026-12-11 起算；寫 2026-12-12，依審查建議，Howard 授權）

F1 拆成兩部分。第一部分（每列處理紀錄）已落地；~~第二部分（區域改由 DSX 同步）未做。~~ 第二部分已落地（見本節末〈F1 第二部分完成狀態〉）。

**落地**
- `v2_0058`：`row_stages`、`row_events` 兩張表，加 `row_events` 的 append-only trigger（UPDATE、直接 DELETE 都拒絕，只放行刪工時表的 CASCADE）。
- `row_records` 服務（`record()`、`record_deleted()`）：同交易 upsert `row_stages` 並 insert `row_events`。
- 草稿寫入工時表時 `wi_rows.id` ＝草稿 id（D1）。存檔時新列 id 若已屬於別張工時表的紀錄或草稿，回 409 `ROW_ID_TAKEN`；upsert 只更新同工時表的紀錄。此錯誤碼登記在 `errors/registry.py` 與前端 `errorCodes.ts`；docs 內沒有獨立的錯誤碼清單，不另登記。
- 寫紀錄的點：

| 路徑 | 階段與內容 |
|---|---|
| `add_drafts` | `input`；解析過的另記 `parse` 與 `link`；手填 `parse=skipped`；空白匯入草稿 `parse=failed` |
| `patch_draft` | `human_edit` ＋ `changes`（cycle 攤平成 `cycle.xxx`） |
| 刪草稿、重新解析取代 | `delete` |
| 草稿計算 | `compute` ＋ fingerprint；算完就是 `done`，算不出的格位記在 `detail` |
| 寫入工時表 | `confirm`（`wi_rows.id`＝草稿 id） |
| 工時表存檔 | `human_edit`、`level`、新列 `input`（`source=worksheet`）、`delete` |
| 套用距離建議 | `compute`；fingerprint 為空，`compute_stale` 只比有指紋的 |
| 核准 | `approve` |
| 另存新檔 | `input`（`source=clone`，`ref_id`＝原列） |

- 存檔比對不含 `seq_no` 與敘述快取（`narrative_zh`／`en` 是可重生快取）；草稿的 narrative 是使用者輸入，草稿路徑會記它的改動。
- §3.3 outcome 表已對齊：`compute` 一律 `done`（stale 由讀取時判斷）；`parse` 外部 AI 或規則解析為 `done`、降級為 `degraded`、空白匯入為 `failed`、手填為 `skipped`。

**未接紀錄的寫入路徑**（無畫面入口或後端保留；依 D6 不補）
- `motion_module_service` 的 `rows/from-module`
- `import_service` 舊 submit
- 候選物件合併改指
- LB 回寫 `apply-offline`

**拆分**
- §3.5 區域改由 DSX 同步，移到 F1 第二部分，等真 DSX 欄位確認（見 §5）；先用假 DSX 定暫行介面。~~（未做）~~ 已落地，見下節。

### F1 第二部分完成狀態（2026-12-12，依審查建議，Howard 授權）

§3.5 的區域改由 DSX 同步已落地，DSX 欄位格式是**暫行**，待真 DSX 確認（§5 第 1–3 點）。

**資料（`v2_0059`）**
- `zone_categories` 固定五種：`pick` 拿料區、`assembly` 組裝區、`tool` 工具區、`trash` 垃圾桶、`fixture` 治具區；CHECK `ck_zone_categories_fixed_codes`。
- `sku_zones` 移除 `dsx_object_id` 與「同 SKU 名稱唯一」；新增 `dsx_zone_code`（同 SKU 唯一，`uq_sku_zones_sku_code`）與 `dsx_missing_at`。
- `sku_placement_snapshots` 新增 `zones`、`operator`（jsonb）。
- 開發期資料（區域、歸區、快照、距離建議）一律清除，不轉換（D6）。downgrade 有資料時拒絕。

**暫行 DSX 格式**（`GET /api/v1/placements` 另回）
- `zones: [{code, name, type, center_cm{x,y,z}}]`：必填；真的沒有區域要回 `[]`。
- `operator: {code, body_center_cm{x,y,z}}`：選填。
- 缺 `zones`、未知類型、重複編號、座標超範圍、缺 `center_cm` → 整份拒絕，視同 `DSX_UNREACHABLE` 502。

**同步 `POST /skus/{id}/zones/sync`（analyst）**
- 依 DSX 編號新增或更新區域：名稱取 DSX 顯示名稱，類型與中心座標照 DSX。
- DSX 已無的區域：沒有物件歸在底下就刪；有物件就標 `dsx_missing_at`、清中心（不刪，提示人重新歸區）；DSX 之後又回該編號就恢復。
- 上限 200 區，以**同步後的總數**計（DSX 回的區域加上留著的 DSX 已無區域），超過整份拒絕（422）。
- 回傳 `added_zone_ids`、`missing_zone_ids`、`removed_count`；快照帶 `operator`。

**`ZONE_NOT_IN_DSX`（422）**：不能新歸進 DSX 已無的區域；已經歸在那裡、重送現值的放行。後端與前端（歸區下拉排除 DSX 已無的區域，選項附 DSX 編號以分辨同名）都擋。

**移除**
- 端點：`POST /zone-categories`、`POST /skus/{id}/zones`、`PATCH /zones/{id}`、`DELETE /zones/{id}`、`GET /dsx/objects`。區域不再由使用者建立、改名、刪除或綁 DSX 物件。
- 程式：`dsx_client.list_objects`、`DsxObject`；假 DSX 的 `/api/v1/objects`（現只剩 `placements`、`distance`）。
- `ErrorCode.ZONE_IN_USE` 留在登記表，已無來源。
- 前端區域區塊改為唯讀加「同步」，顯示 DSX 編號、類型、「DSX 已無」標記與作業員位置。

**距離（已確認，2026-12-12，人的位置與座標原點，Howard 授權；真 DSX 是否照此提供仍待確認，§5 第 2、3 點）**
- 座標原點＝作業員站位：區域中心與作業員身體中心都是以作業員站位為原點的站內局部座標（公分，Z 朝上）。假 DSX 照此假設（作業員身體中心 (0,0,95)）。
- DSX 設置（區域、中心座標、作業員位置、物件歸區）按 SKU 保存，不跨 SKU、不跨廠區。
- 人的位置優先用 DSX 作業員身體中心：該 SKU 最近一次同步的快照有 `operator` 時，端點 `source=dsx_operator`；沒有才用建模政策的人端偏移（`source=person_offset`，ADR-040 D3）。區域中心的 `point_source=dsx_zone`。
- 草稿計算的輸入指紋納入 `operator`，部署後已算過的草稿會一次判 `compute_stale`（開發期無害）。
- `wi_row_distance_suggestions.person_offset_cm` 仍存政策設定值；實際用的位置看 `endpoints`。
