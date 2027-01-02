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
  > **追記（2026-12-17，F5 移除舊端點，依審查建議，Howard 授權）**：「確認並寫入」的唯一入口是 `POST /worksheets/{id}/work-rows/confirm`；舊 `drafts/confirm`、`drafts/commit` 已移除（見〈F5 追記：移除舊端點〉）。確認與寫入在同一個交易裡完成；沒有部分確認、整組確認，也沒有「先留著晚點再寫」：一列草稿只會是被擋下、被刪除或被寫入。
- **TMU 只在距離算完後顯示**。手填時選的物件已歸區就當場算；還沒歸區的顯示「距離待歸區」，不先給會變的值。
- **步驟 4 冒出新物件**（使用者手填加的）：表上方顯示「有 N 個物件未歸區」，可就地批量歸區，不必回步驟 3。
- **步驟 4 是同一張表**：未確認的草稿與已寫入的工時表列一起顯示，新的標「未確認」。原 ADR-039 的步驟 2「動作與距離」拿掉。
- **補輸入**：回步驟 2 輸入，新內容照 2→3→4 再走一次，接在表尾。
- **步驟可自由切換**（ADR-039 的原則不變），步驟列標示每步是否完成。

### ADR-037 D4 的修訂（✔ Howard 2026-12-12）

原文「採用一律逐項，不提供批次接受」（Howard 2026-11-14）改為：**AI 與匯入的內容逐列顯示、可逐列修改，最後一次確認全部**；
有擋下檢查的列一定要人處理過才能確認。審核畫面仍標「AI 建議」與「AI 推定」；（「AI 推定」已由 ADR-043 D4 移除，2026-12-20，依審查建議，Howard 授權）`wi_ai_auto_enabled` 仍硬關（不經人看過不寫入）。

## 2. 畫面（✔ Howard 2026-12-12）

可點選的試用原型在 `docs/prototypes/adr-041-flow.html`（假資料，只示範流程與版面；A、B、TMU 是假算法）。

### 2.1 共用的版面

```
┌ 工時表標頭：產品 / SKU · 線別 · 版本 · 狀態 · 未存檔提示 ────────────────────────┐
│ ① 工作站 ✓  ② 輸入  ③ 物件歸區 (3)  ④ 草稿與工時表 (12 待處理)  ⑤ 工序關係  ⑥ 審核發布 │
└──────────────────────────────────────────────────────────────────────────────┘
```
步驟名後的數字＝這一步還有幾件事要人處理。每一步上方另有「現在要做」提示條，見〈F6 追記〉。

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

- **2026-12-12，SKU 設置版本制，Howard 授權 追記**：步驟 1 的「只有從 DSX 同步」已被版本制取代，見 §3.5〈修訂：SKU 設置版本制〉。步驟 1 改為：內嵌 DSX 調整畫面（`embed_url`）、按「擷取目前設置」存成新版本、可看歷史版本（唯讀）；步驟 3 的歸區按工時表釘住的版本。人的位置、座標原點與按 SKU 的規則不變。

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

步驟 4 分成四個可收合的區段（①確認草稿、②距離、③已寫入的工時表、④作業分組大綱），見〈F6 追記〉。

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
| human_edit | 人改內容；也記「已核對代碼」（`changes={reviewed_ai_unknown_code:[false,true]}`，不改內容，見〈F5 追記二〉） | done | changes 記前後值 |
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
| `parse_incomplete` | 擋下 | 解析不完整且格位沒被人補過（使用者看到的是 409 `ROWS_BLOCKED` 帶此代碼；`DRAFT_INCOMPLETE` 只剩 `commit_drafts` 的第二道防線，見〈F5 追記：移除舊端點〉） |
| `distance_missing` | 擋下 | A 有格位算不出，且距離狀態為空 |
| `compute_stale` | 系統自動重算 | `row_stages.compute.fingerprint` ≠ 現在的輸入指紋 |
| `ai_inferred` | 提示 | 位置是 AI 推定（不擋） |

> `ai_inferred` 已由 ADR-043 D4 移除（2026-12-20，依審查建議，Howard 授權）；檢查改為五條。步驟 3 的「AI 推定」篩選與標示、本節畫面草圖與篩選列中的「AI 推定」同步移除，原文保留。

最後確認：跑全部規則，有「擋下」就不准確認，回 409 並列出列與代碼。

> **追記（2026-12-15，F2，依審查建議，Howard 授權）**：上表以程式（`row_checks.py`）為準，與原文的差異如下。原表條件保留不刪。
>
> | 代碼 | 嚴重度 | 現行條件 |
> |---|---|---|
> | `object_not_zoned` | 擋下 | 目標物／從哪裡／到哪裡在**釘住的設置版本**沒有歸區；工時表未釘版時看最新版且不寫入；距離狀態為「此動作無距離」（`not_applicable`）不擋 |
> | `parse_incomplete` | 擋下 | 同上表 |
> | `ai_unknown_code` | 擋下（新增） | AI 回了 MOST 不認得的代碼（已丟掉），且這列還沒有「距離狀態以外」的 `human_edit` 紀錄（`row_checks.substantive_edits`：看 `row_events` 完整歷史，`changes` 有距離狀態以外的鍵才算；只改距離狀態，例如批量標「此動作無距離」，不算人處理過；2026-12-16，F4b，依審查建議，Howard 授權；2026-12-17 起「已核對」事件〔`changes` 含 `reviewed_ai_unknown_code`〕同樣算人處理過，見〈F5 追記二〉）。依 nlp-compiler 不變量「無人確認的採用捷徑必須排除帶此旗標的列」；一次確認是批次確認，所以加這條 |
> | `distance_missing` | 擋下 | 沒有未歸區的物件、計算也不待重算，但距離狀態為空。實際會擋下的是「沒有位置的動作」與「算了但有格位算不出」，要人標「手動」或「此動作無距離」。比原文「A 有格位算不出」寬 |
> | `compute_stale` | 自動重算 | 待確認草稿有位置但從沒算過，或輸入指紋不同；標「此動作無距離」的不算 |
> | `ai_inferred` | 提示 | 同上表 |
>
> `ai_inferred` 已由 ADR-043 D4 移除（2026-12-20，依審查建議，Howard 授權）。另：`distance_missing` 在 GM 有位置但沒有到哪裡時帶 `field=to_vocab_id`、`detail.reason=to_missing`，畫面顯示「待補：到哪裡」。
>
> 已寫入的工時表列：`object_not_zoned`、`distance_missing` 只在 `distance_check_required` 時檢查；其餘只看草稿。

### 3.5 工作站與區域（✔ Howard 2026-12-12；DSX 欄位待真 DSX 確認）

> **已由 [ADR-043](ADR-043-object-categories-and-roles.md) 修訂（2026-12-20，區域類型，依審查建議，Howard 授權）**：區域類型由五種改為新擷取四種（`pick`／`tool`／`fixture`／`trash`，DSX 回 `assembly` 整份拒絕）、讀取五種（既有版本的 `assembly` 保留可讀）。本節下列原文（含 §2.3 與下表的「固定五種」）保留。

> **2026-12-12，SKU 設置版本制，Howard 授權**：下表「同步時由 DSX 建立／更新」、「DSX 已無」與 `sku_placement_snapshots` 加作業員位置的做法，已被下方〈修訂：SKU 設置版本制〉取代（原文保留）。

區域從「使用者建、綁 DSX 物件」改成「從 DSX 同步」：

| 表 | 現況（ADR-038 D5） | 改為 |
|---|---|---|
| `zone_categories` | 可自訂；內建 作業區／來料區／放料區／工具區／治具區／其他 | 固定五種：`pick` 拿料區、`assembly` 組裝區、`tool` 工具區、`trash` 垃圾桶、`fixture` 治具區（內建、不可自訂） |
| `sku_zones` | 使用者建；`name` 自填、`dsx_object_id` 選填綁定 | 同步時由 DSX 建立／更新：`dsx_zone_code`（DSX 編號，必填，同 SKU 唯一）、類型、中心座標、`name` 取 DSX 顯示名稱；不提供手動新增 |
| `sku_placement_snapshots` | 存 DSX 物件擺放 | 加作業員位置（身體中心座標與 DSX 編號） |

- 同步時 DSX 少了某個區域：該區域標「DSX 已無」，仍有物件歸在它底下時不刪（沿用 ZONE_IN_USE 的保護），提示人重新歸區。
- 開發階段資料可移除（§3.2 D6）：migration 直接重建這三張表的相關欄位，不轉換舊資料。
- 假 DSX（`scripts/dsx_dummy_server.py`）跟著改成回區域與作業員。

### 3.5 修訂：SKU 設置版本制（✔ Howard 2026-12-12，三點同意）

SKU 的 DSX 工作站設置改成**版本制**，**取代**上節的「同步覆寫」（`POST /skus/{id}/zones/sync`、`dsx_missing_at`、`sku_placement_snapshots`）。上節的五種固定類別、區域由 DSX 定義、不由使用者建立或綁物件，維持不變。DSX 端契約正本見 [dsx-station-layout-contract.md](../architecture/dsx-station-layout-contract.md)。

**已鎖定決策**

- **D1 流程**：SKU 還沒有設置時，MOST 請 DSX 開「原始工作站」；IE 在 DSX 調整；調整完 MOST 把區域、座標、作業員位置拉回來，存成該 SKU 的新版本。
- **D2 版本不可變**：版本存了不可修改。要改只能以最新版為底存成下一版。
- **D3 歷史唯讀**：看歷史設置時，MOST 把該版存的 `scene` 送給 DSX 還原，`mode=view`，不能存成新版本。
- **D4 `scene` 原樣**：`scene` 是 DSX 自己的完整場景資料，MOST 原樣保存、原樣送回，**不解讀**；單份序列化後 ≤ 1 MB；DSX 須保證舊版 scene 永遠讀得回來（待 DSX 確認）。
- **D5 版本號**：由 MOST 發，每 SKU 從 1 遞增。DSX 自己的 revision 只當參考，不影響 MOST。
- **D6 工時表釘版**：工時表第一次需要設置時（第一次算距離或看物件歸區），固定釘在當時的最新版；之後 SKU 出新版，舊工時表不自動變。使用者可按「改用新版並重算」（只限草稿版本）。
- **D7 擷取由 MOST 觸發**：「存成新版本」由步驟 1 的「擷取目前設置」按鈕觸發，DSX 不做存檔流程。
- **D8 沿用**：設置按 SKU（不同廠區的同一 SKU 編號是不同的 SKU）；座標原點＝作業員站位；人的位置用該版本的作業員身體中心，沒有才退回建模政策人端偏移。
- **D9 物件清單盡力而為**：區域內 `objects` 選填。DSX 沒有所有物件的 3D 模型，沒模型的物件不會出現，仍由使用者在 MOST 手動歸區。清單只用於「建議歸區」，不能當完整名單。
- **D10 舊端點不再使用**：DSX 的 `GET /api/v1/placements`（MOST 原本用來同步）、`GET /api/v1/objects`、`POST /api/v1/distance`（單筆距離）不再被新流程使用，契約不保留。

**資料（migration `v2_0060`；開發期資料清除，D6；downgrade 有資料時拒絕）**

| 表 | 改動 |
|---|---|
| `sku_layout_versions`（新） | `id`、`sku_id`（FK skus，CASCADE）、`version_no`（同 SKU 唯一）、`base_version_id`（NULL＝以原始工作站為底）、`operator`（jsonb，`{code,x,y,z}` 或 NULL）、`scene`（jsonb，必填）、`scene_hash`、`scene_bytes`、`zone_count`、`created_by`、`created_at`。**不可變**：DB trigger 擋 UPDATE，DELETE 只放行 SKU 刪除的 CASCADE（同 `row_events` 作法），並擋 TRUNCATE（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權） |
| `sku_zones` | 改屬於版本：`layout_version_id`（FK，CASCADE）取代 `sku_id`；`dsx_zone_code`（同版本唯一）、`name`、`category_id`（固定五種）、`center_x/y/z`（必填）、`dsx_objects`（jsonb，選填清單）。拿掉 `dsx_missing_at`、`center_snapshot_id`。同樣不可變、擋 TRUNCATE；另外只能在建立版本的同一個交易裡新增（INSERT trigger 比對版本 `created_at` 與交易時間，所以 `created_at` 一律用資料庫 `NOW()`）（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權） |
| `sku_object_zones` | 改屬於版本：主鍵 (`layout_version_id`, `vocab_item_id`)，`zone_id` 須是同一版本的區域（複合 FK）。這是 MOST 使用者資料，**可編輯** |
| `sku_placement_snapshots` | 拿掉 |
| `wi_row_distance_suggestions` | `snapshot_id` 改名 `layout_version_id`（FK `sku_layout_versions`，SET NULL） |
| `most_worksheets` | 新增 `layout_version_id`（可 NULL，FK SET NULL）：釘住的版本；服務層驗證與工時表同 SKU |
| `layout_sessions`（新）（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權） | `session_id`（PK）、`sku_id`（FK skus，CASCADE）、`mode`（`edit`／`view`）、`base_version_id`、`created_by`、`created_at`（DB `NOW()`）。MOST 開 session 時記錄；擷取與關閉必須對得上，也用來限制每人開的數量。記錄保留 24 小時後清 |

**規則**

- **擷取（capture）**：鎖 SKU；內容（區域、作業員、`scene_hash`）與最新版完全相同就不建新版、回 unchanged（比對用存版本時算好的 `scene_hash`，以 DSX 回的原物件計算，不經 JSONB 往返）；否則 `version_no`＝最大值＋1。物件歸區從「擷取前的最新版」依區域編號帶到新版；區域已不存在的歸區不帶，回報掉了幾筆；物件自己的座標（D5.5 預留）只在區域中心沒變時帶，搬了就不帶（改用新區域的中心）。擷取以 MOST 記下的 session 底（`layout_sessions.base_version_id`）為準，**API 不收 `base_version_id`**（帶了回 422）；底不是最新版時仍可存並回報 `based_on_latest=false`（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。擷取時 session `mode≠edit` → 409 `LAYOUT_SESSION_READ_ONLY`。
- **工時表釘版**：第一次需要時（算距離、看或改物件歸區）釘最新版，只在草稿版本寫入；已凍結版本不寫入。SKU 還沒有任何版本時不釘，距離回 `not_assigned`／`zone_not_synced`。讀取端點（`GET /worksheets/{id}/layout`、`/object-zones`、`/objects`）在草稿版本且未釘版時第一次呼叫也會釘版（viewer 也會觸發）；凍結版本不寫入、每次讀最新版。另存新檔（clone）複製 `layout_version_id`，沿用同一版設置（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。改用新版（`POST /worksheets/{id}/layout-version`，草稿限定）：把舊版有歸區、新版沒有歸區且區域編號仍存在的物件補帶過去，並刪除該工時表已存的距離建議。
- **人的位置**：釘住版本的 `operator` 有身體中心 → `source=dsx_operator`；沒有才用建模政策人端偏移（`person_offset`）。草稿計算的輸入指紋含 `operator` 與釘住的版本 id；改用另一版（即使座標相同）會讓草稿判 `compute_stale`（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- **DSX 回應**：當不可信輸入，欄位規則與拒絕條件見契約 §4；`embed_url` 主機與連接埠須與 `DDM_DSX_API_BASE_URL` 相同；`session_id` 須 `fullmatch` `[A-Za-z0-9][A-Za-z0-9._~-]{0,199}`；任何字串含 NUL 整份拒絕（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- **session 由 MOST 記錄**（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）：擷取與關閉必須對得上該 SKU 的 `layout_sessions`，對不上回 409 `LAYOUT_SESSION_EXPIRED` 且不呼叫 DSX；唯讀 session 擷取回 409 `LAYOUT_SESSION_READ_ONLY`（以 MOST 記的 `mode` 判斷）；MOST 對已關閉或不認得的 session 的 DELETE 回 409（DSX 端的 DELETE 仍須冪等）。每人 1 小時內最多開 10 個（`MAX_SESSIONS_PER_USER`、`SESSION_TTL`），超過回 429 `RATE_LIMITED` 且不再呼叫 DSX。
- **鎖順序**（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）：先工時表（`worksheet_context(lock=True)`）、再 SKU（`FOR NO KEY UPDATE`，不擋對該 SKU 的子表新增）；歸區 PUT、改用新版照此順序；擷取只鎖 SKU。
- **歸區只有草稿版本能改**（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）：凍結版本 PUT 回 409。歸區是版本層級、同版本的工時表共用的資料，讀不受限。

**端點（讀 viewer、改 analyst）**

| 端點 | 角色 | 說明 |
|---|---|---|
| `GET /api/v2/skus/{id}/layouts` | viewer | 版本清單（不含 `scene`） |
| `GET /api/v2/layouts/{id}` | viewer | 版本明細（區域、作業員，不含 `scene`） |
| `POST /api/v2/skus/{id}/layout-sessions` | `edit` analyst；`view` viewer | body `{mode, layout_version_id?}`。`edit` 預設以最新版（沒有版本則原始工作站）為底；`view` 必須給 `layout_version_id`。回 `{session_id, embed_url, mode, base_version_id}` |
| `POST /api/v2/skus/{id}/layouts/capture` | analyst | body 只有 `{session_id}`（帶 `base_version_id` 回 422）；`session_id` 須對得上 MOST 記的 session，底用記下的 `base_version_id` |
| `DELETE /api/v2/skus/{id}/layout-sessions/{session_id}` | analyst | 關閉 session；已關閉或不認得的回 409 `LAYOUT_SESSION_EXPIRED`（MOST 端不冪等） |
| `GET /api/v2/worksheets/{id}/layout` | viewer | 釘住的版本明細＋`is_latest`＋`latest_version_id` |
| `GET／PUT /api/v2/worksheets/{id}/object-zones` | GET viewer；PUT analyst | 取代 `/skus/{id}/object-zones`；PUT 不能把物件歸進不屬於釘住版本的區域（422 `ZONE_NOT_IN_LAYOUT`），且只限草稿版本（凍結版本 409）；GET 首次呼叫在草稿且未釘版時會釘版 |
| `POST /api/v2/worksheets/{id}/layout-version` | analyst | body `{layout_version_id}`，草稿限定 |

- **移除**：`POST /skus/{id}/zones/sync`、`GET /skus/{id}/zones`、`GET／PUT /skus/{id}/object-zones`。
- **新錯誤碼**：`LAYOUT_SESSION_EXPIRED`（409）、`LAYOUT_SESSION_READ_ONLY`（409）、`LAYOUT_NOT_FOUND`（404）、`ZONE_NOT_IN_LAYOUT`（422，取代 `ZONE_NOT_IN_DSX`，歸區 PUT 的區域不在釘住版本）、`NO_LAYOUT`（409，SKU 沒有任何版本而需要版本）、`RATE_LIMITED`（429，每人 session 超過上限；沿用既有碼）（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- **假 DSX**（`scripts/dsx_dummy_server.py`）改為實作三支 sessions 端點，並加一個 embed 頁讓人能調整場景（移動、新增、刪除區域），供驗收。

**後果**

- 距離與歸區的正本由「SKU 最新快照」改為「工時表釘住的版本」：SKU 出新版不會悄悄改動舊工時表的距離。
- 代價：版本只增不減，`scene` 最大 1 MB／版；使用者要用新版須主動按「改用新版並重算」。
- DSX 要多做三支 sessions 端點，並保證舊 scene 可還原（待 DSX 確認，見 §5）。

**被否決**：維持「同步覆寫」（F1b）：覆寫後既有工時表的距離依據消失，無法回看當時設置。

### F1c 完成狀態（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）

**落地內容**：migration `v2_0060`（版本表、區域屬版本、歸區按版本、`layout_sessions`、不可變與 INSERT／TRUNCATE trigger）、版本／擷取／釘版服務與端點、`layout_sessions` 記錄與每人上限、假 DSX 的 sessions 端點與 embed 頁、步驟 1 內嵌 DSX 與擷取、步驟 3 歸區按釘住版本。審查後程式比上文原決策更嚴格處（session 由 MOST 記錄、capture 不收 `base_version_id`、鎖順序、歸區限草稿、DSX 輸入驗證補強）已寫進上方規則與 `domains.yaml` `spatial-distance`。驗證：單元與契約測試、乾淨庫整合測試、e2e 皆通過（數字以 CI 為準）。

**已知取捨**
- (a) 歸區是版本層級的共用資料：同一版本的工時表共用，只有草稿版本能改；同版本其他草稿已存的距離建議不會自動失效，需重算。
- (b) 改用新版（repin）不退回已確認（`confirmed`）的列，只清距離建議並提示重算。
- (c) migration `v2_0060` 無條件清除區域、歸區、快照與距離建議，僅限尚無正式資料時使用（D6）；downgrade 有資料時拒絕。
- (d) DSX 與 MOST 的對外網址不得同源：iframe 的 `allow-same-origin` 只在不同源時安全，部署時要確認。
- (e) 假 DSX 的 session 只存記憶體、不做逾時。

> **追記（2026-12-27，步驟 3a，依審查建議，Howard 授權；ADR-047 D1、D6）**：本節〈修訂：SKU 設置版本制〉的下列句子被取代，原文保留。~~D6「工時表第一次需要設置時釘當時的最新版（只在草稿版本寫入；已凍結版本不寫、用最新版讀）」~~ 改為：`ensure_pinned` 只讀釘住的值，GET 不釘版、不寫 DB，也不回退 SKU 最新版；未釘版（含已凍結）＝還沒有設置，使用者要自己擷取。~~「SKU 之後出新版，舊工時表不自動變」~~ 對已釘版者仍成立。改用新版（`repin`）只接受同一工時表版本的設置版本（`process_version_id` 相等），否則 404 `LAYOUT_NOT_FOUND`。設置版本的清單與「最新版」改依工時表版本（`GET /worksheets/{id}/layouts`；`worksheet_layout` 的 `latest_version_id`／`is_latest` 同）；`GET /skus/{id}/layouts` 暫保留。~~F1c 已知取捨 (a)「歸區是版本層級的共用資料，同一版本的工時表共用」~~ 由 ADR-047 D1 改為一個設置版本屬於一個工時表版本（步驟 4 另存新版複製）。~~擷取仍是 SKU 範圍，待步驟 3b。~~ 3b 已完成（擷取與開 session 改以工時表版本為範圍，見 ADR-047 實作追記）。

> **追記（2026-12-28，步驟 4，依審查建議，Howard 授權；ADR-047 D3）**：另存新檔（clone）不再複製 `layout_version_id` 共用來源的版本；預設（`layout_mode=carry`）複製成新工時表版本自己的一份，`layout_mode=fresh` 則不帶設置。上文「另存新檔（clone）複製 `layout_version_id`，沿用同一版設置」已被取代，原文保留。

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
| F5 | 拿掉舊的步驟 2 與 ADR-040 子步驟畫面；整體驗收（2026-12-16 實際：只拿掉未使用的前端 hook 與空 i18n 鍵，舊表、距離面板保留；~~舊 confirm／commit 端點保留~~ 舊端點已於 2026-12-17 移除；見〈F5 完成狀態〉與〈F5 追記：移除舊端點〉，依審查建議，Howard 授權） |
| F1c | SKU 設置版本制（§3.5〈修訂：SKU 設置版本制〉）：migration `v2_0060`、版本／擷取／釘版服務與端點、假 DSX sessions、步驟 1 內嵌 DSX 與擷取、步驟 3 歸區改按釘住版本 |

每項各自 checkpoint、CI、合併；migration 驗 upgrade → downgrade → upgrade。

## 5. 已確認

1. §2 的畫面（版面、抽屜內容、步驟 4 的欄位與篩選）：Howard 2026-12-12 看過試用原型，同意。
2. §4 的交付切法與先後：Howard 2026-12-12 同意。

仍待外部（DSX）確認，不影響本 ADR 核可，但影響 F1／F4 的同步實作：

1. 真 DSX 的區域欄位格式（DSX 編號、類型、中心座標如何給）。
2. 作業員身體中心座標的提供方式與個數。
3. ~~座標原點：以工作站原點，還是以作業員為原點。~~ 已定為作業員站位（2026-12-12，座標原點，Howard 授權）；只剩請 DSX 確認會照此提供區域與作業員身體中心座標。

上列三點已由契約 [dsx-station-layout-contract.md](../architecture/dsx-station-layout-contract.md) §7 取代（2026-12-12，SKU 設置版本制，Howard 授權）。目前待 DSX 回覆：

1. 欄位名稱與結構是否照契約。
2. 原點是否照作業員站位提供區域中心與作業員身體中心。
3. 原始工作站如何由 `site_code`／`sku_code` 決定（是否所有 SKU 共用同一個預設場景）。
4. `scene` 版本相容承諾（舊版 scene 永遠讀得回來）。
5. `embed_url` 在 iframe 的行為（sandbox、`postMessage` 通知「調整完成」可選）。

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

> F1c 的完成狀態與已知取捨見 §3.5〈F1c 完成狀態〉。（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）

> ~~本節的「同步覆寫」（`POST /skus/{id}/zones/sync`、`dsx_missing_at`、`ZONE_NOT_IN_DSX`、`sku_placement_snapshots` 快照、`GET /api/v1/placements` 暫行格式）~~ 已被 SKU 設置版本制取代（2026-12-12，SKU 設置版本制，Howard 授權；§3.5〈修訂：SKU 設置版本制〉）。下列內容為 F1b 當時狀態，原文保留；固定五種類別、移除手動區域端點、座標原點與按 SKU 的規則仍有效。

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

## F2 完成狀態（2026-12-15，依審查建議，Howard 授權）

**做了什麼**：六條檢查（§3.4 追記）以 Specification 類別實作於 `services/v2/row_checks.py`，讀取時算、不存；工作列的合併與一次確認在 `services/v2/work_rows_service.py`。匯出、LB、Level、核准仍只讀 `wi_rows`。

**端點**（都 analyst，viewer 含 GET 得 403）
- `GET /worksheets/{id}/work-rows`：已寫入列依 `seq`，草稿接在表尾。每列帶 `stages`、`issues`、`stale_reason`。`summary`：`total`、`written`、`unconfirmed`（未寫入草稿）、`pending`、`blocked_rows`（只數草稿）、`review_rows`（只數草稿；2026-12-30 新增，定義見文末追記）、`by_code`。
- `POST /worksheets/{id}/work-rows/confirm`：一次確認並寫入。
- `GET /worksheets/{id}/rows/{row_id}/events`：一列的處理紀錄，新的在前、最多 200 筆；列不屬於這份工時表回 404。
- 新錯誤碼 `ROWS_BLOCKED`（409，中英訊息）。

**一次確認的順序與交易**：先鎖工時表 → 先判斷凍結與 `revision` → 鎖草稿 → 待重算的自動重算 → 跑檢查。有擋下就回 409 `ROWS_BLOCKED`，列出 `{row_id, codes}`（最多 200 筆），整筆回滾。沒有擋下才確認，再寫入；寫入沿用 `commit_drafts`。

**舊端點**：~~`drafts/confirm`、`drafts/commit` 不變，F5 才移除。~~ 兩端點已於 2026-12-17 移除（見〈F5 追記：移除舊端點〉）。`commit_drafts` 的錯誤對應抽成 `_commit_error`，現由 `work-rows/confirm` 共用。

**已知限制**
- 列表沒有分頁：`read_worksheet` 每列 2 次查詢，列數很多時會慢。
- 前端尚未接，畫面在 F4。

## F3 完成狀態（2026-12-15，依審查建議，Howard 授權）

**做了什麼**（純前端，後端與資料不動）
- 格位編輯器抽成受控元件 `editor/CycleEditor.tsx`（交錯句型列、格位視窗、後端即時試算）。步驟 1 手填與抽屜共用同一個元件；TMU 仍只由後端 `POST /minimost/calculate` 算，前端不自算。
- `drawer/RowDrawer.tsx` 通用外殼（§2.2）：右側滑出、上一列／下一列、分頁、Esc 關閉（格位視窗開著時 Esc 只關格位視窗）、非 modal。寬畫面時內容讓出抽屜寬度，列表不被蓋住。
- `drawer/RowHistory.tsx`「處理紀錄」分頁：呼叫 `GET /worksheets/{id}/rows/{row_id}/events`，顯示階段、結果、時間、人、改了哪些欄位（欄位名中英）。
- `drawer/DraftDrawer.tsx`：草稿列在抽屜裡改，欄位為動作語句（原文）、交錯句型列（含 MI 語句預覽、使用手、頻率、TMU）、作業名稱、距離狀態（未標示／手動／此動作無距離）。「已確認」只由計算設定，人不能選。
  - 「套用」＝`PATCH` 草稿，草稿回到待確認。沒動格位就原封保留 cycle（與手填編輯草稿同一路徑，ADR-038 D3 W4 追記）。
  - 有未套用的修改時，切換列或關閉前先問。抽屜開著時該列被刪或已寫入，顯示「已不在」。
- 步驟 1 編輯區的「編輯」改開抽屜；舊的「載入上方編輯器」路徑拿掉，上方編輯器只用來新增。

**對照 §2.2，還沒做（F4 接）**
- 工時表既有列（步驟 4）與工序關係（步驟 5）的抽屜。
- 同動於（SIMO）與有效 TMU｜CT 欄：草稿沒有 SIMO 欄，只有工時表列有，所以草稿抽屜沒有這兩項。

**已知限制**
- 計算回應亂序時，較晚送出的結果可能被較早的舊結果蓋掉（既有問題；寫入時後端會重算，不影響落盤值）。
- 草稿 `PATCH` 不會把計算設的 `confirmed` 退回未標示（既有行為，由 `compute_stale` 把關）。

## F4a 完成狀態（2026-12-15，依審查建議，Howard 授權）

**做了什麼**（純前端，後端與資料不動；`features/cases/WorksheetPage.tsx`、`wi-workbench/WiWorkbench.tsx`、`wi-workbench/drafts/Substeps.tsx`、`cases/Step4Panel.tsx`、`App.tsx`）

工時表頁改為六步分頁，取代 ADR-039 D5 的四步與 ADR-040 V3 步驟 1 的子步驟列（輸入／解析／物件歸區／計算／審核）。

| 步驟 | F4a 的內容 |
|---|---|
| 1 工作站 | 內嵌 DSX、擷取設置、歷史版本 |
| 2 輸入 | 手填／單句／整份上傳；下方只顯示解析結果 |
| 3 物件歸區 | 複選歸區。歸區或取消後，自動重算待確認的草稿（只由 MOST 算，人填的格位保留）；重算失敗另外提示，可按「計算」再試；SKU 沒有設置時提示前往步驟 1 |
| 4 草稿與工時表 | 仍是舊編輯區＋距離面板＋舊表（統一表與一次確認在 F4b） |
| 5 工序關係 | 沿用既有 Level 畫面（固定面板在 F4c） |
| 6 審核發布 | 沿用舊步驟 4（`Step4Panel`） |

- **步驟名後的待處理數**：步驟 3＝未歸區物件數；步驟 4＝未寫入草稿＋未標距離列（工時表需距離檢查時才算）。只對 analyst 以上讀（編輯區端點 viewer 403）。
- **完成標示**：1 有設置版本（用 SKU 版本清單判斷，不為了看進度而釘版）；2 有草稿或列；3 有物件且都歸區；4 有列、沒有未寫入草稿、距離完整；5 不標（Level 完整性由核准檢查把關）；6 已核准。標示只是提示，不是核准依據。提示條文字見〈F6 追記〉。
- **核准被擋下時帶去的步驟**：距離→步驟 4；Level→步驟 5；沒有列→步驟 2；待核准卡片→步驟 6。`ddm:switch-tab level` → 步驟 5。
- **未存檔與抽屜**：右側抽屜不隨步驟卸載，切步驟不會丟未套用的修改；手填編輯器一直掛著。

**對照 §1、§2.3–§2.8，還沒做**
- F4b：步驟 4 的統一表（草稿與已寫入列同表）、篩選、批量動作、一次確認（接 F2 的 `work-rows`／`work-rows/confirm`）、工時表既有列的抽屜。
- F4c：步驟 5 的固定屬性面板、步驟 3 的篩選（未歸區／AI 推定）。
- 步驟 3、4 的待處理數目前由前端就草稿、物件與列自行統計；F4b 起改以 `work-rows` 的檢查為準（`summary`），兩者可能暫時不一致。
- §2.3 的版本制細節（內嵌 DSX、擷取、歷史版本）已在步驟 1 呈現，不屬 F4 尚缺項。

## F4b 完成狀態（2026-12-16，依審查建議，Howard 授權）

**做了什麼**（`features/wi-workbench/drafts/WorkTable.tsx`、`drafts/workRowsApi.ts`；後端 `row_checks.py`、`work_rows_service.py`。舊 `DraftArea` 已刪）

步驟 4 的草稿區改為統一表 `WorkTable`，接 F2 的 `work-rows`／`work-rows/confirm`。

- **同一張表**：已寫入列在前、未確認草稿接在表尾。每列顯示狀態、處理紀錄五格（解析、連詞彙、計算、人工修改、確認；綠＝完成、紅＝失敗、黃＝過期、灰＝略過或沒有；滑過去看時間與人）、動作、TMU、問題徽章（後端讀取時算，見 §3.4）。
- **篩選**：全部、待處理（有擋下或自動問題，或草稿被退回過期）、未確認、AI 推定、人改過、計算過期、被擋下。
- **批量動作**：勾選草稿後可批量刪除、批量標「此動作無距離」；只作用在畫面上看得到（符合篩選）的列；中途失敗回報已處理筆數。
- **一次確認**：「確認全部未確認的列」呼叫 `work-rows/confirm`（確認＋寫入）。表上有未存檔修改時擋下並要求先存，不自動存（與舊行為相同）。409 `ROWS_BLOCKED` 或 `DRAFT_STALE` 時，表自動篩出那些列並標紅。
- **拿掉**：逐列確認、整組確認、「寫入工時表」按鈕。~~舊 `drafts/confirm`、`drafts/commit` 端點仍在，F5 才拿掉。~~ 兩端點已於 2026-12-17 移除（見〈F5 追記：移除舊端點〉）。
- 表上方「有 N 個物件未歸區」可前往步驟 3。

**後端修正**：`ai_unknown_code` 的「人處理過」改為看 `row_events` 中 `human_edit` 是否改過距離狀態以外的欄位（`substantive_edits`）。只改距離狀態（例如批量標「此動作無距離」）不算，避免不看格位就放行。

**已知限制**
- ~~人核對後格位確實正確時，仍須改一個欄位才能解除 `ai_unknown_code`；目前沒有「已核對」按鈕，後續可加。~~ 已被取代：2026-12-17 加「已核對」按鈕，不必為解除而改欄位（見〈F5 追記二〉）。
- 已寫入列仍在下方舊表編輯，抽屜在 F4c 接上。
- 步驟列的待處理數仍由前端自行統計；F4c 改以 `work-rows` 的 `summary` 為準（取代 F4a 段「F4b 起改以 `work-rows`」的預告）。

## F4c 完成狀態（2026-12-16，依審查建議，Howard 授權）

**F4（六步分頁）至此全部完成**，純前端（`drawer/WorksheetRowDrawer.tsx`、`WiWorkbench.tsx`、`drafts/WorkTable.tsx`、`drafts/Substeps.tsx`、`features/cases/WorksheetPage.tsx`、`features/level-system/JobsShell.tsx`），後端與 API 不變。

**做了什麼**
- **已寫入列的抽屜**（`WorksheetRowDrawer`，取代 F4b 段「已寫入列仍在下方舊表編輯」）：統一表的已寫入列有「編輯」。抽屜含交錯句型列（MI 語句、使用手、頻率、基礎／有效 TMU、CT）、同動於（SIMO）、作業名稱、距離狀態（未標示／手動／此動作無距離；「已確認」只由計算設定，抽屜不給選）、處理紀錄分頁。
  - 「套用」只改畫面上的表（未存檔），按「儲存」才落盤。只有距離狀態真的改了才標 `distanceStatusChanged`，整份存檔只帶改過的列。
  - 格位、使用手、頻率、物件與位置改了，就清掉該列舊敘述，存檔時後端重建。格位改了要等後端試算回來才能套用；只改作業名稱、SIMO、距離狀態時不必等。
- **未套用修改的詢問**：抽屜有未套用修改時，從表上點另一列「編輯」（含草稿與工時表列互換）也先問。一次確認成功只關草稿抽屜。
- **步驟 5**：Level 右側屬性面板在寬畫面固定（sticky），捲動左側列表時不動。
- **步驟 3**：物件歸區篩選（全部／未歸區／AI 推定）；歸區與取消只對看得到的勾選物件。
- **步驟列待處理數改用 `work-rows`**（取代 F4a、F4b 段的「前端自行統計」）：步驟 4＝未確認的草稿（待確認＋已確認未寫入）＋已寫入但有「擋下」問題的列；載入不到 `work-rows` 時退回舊算法。此口徑與表上「待處理」篩選（有非提示問題或過期）不同：步驟數字是還要人動手的列，篩選是有問題的列。

**已知限制**
- 抽屜試算用啟用中的規則版本（與步驟 2 手填、草稿抽屜相同）；工時表釘別版本時，存檔後以工時表版本重算。
- 列原為「已確認」、改了距離輸入時，存檔後後端退回未標示（既有 W7b）。
- 抽屜改作業名稱會改變作業視圖的通用列附掛（與表上直接改相同）。

**對照 §2，還剩（F5 拿掉）**
- 步驟 4 下方舊的距離面板與舊表。
- ~~舊 `drafts/confirm`、`drafts/commit` 端點。~~（已於 2026-12-17 移除，見〈F5 追記：移除舊端點〉）
- 空的 ADR-040 子步驟 i18n 鍵。
- 整體驗收。

（F5 實際結果見下段：i18n 鍵已刪、驗收已跑；舊表、距離面板決定保留；~~兩個舊端點決定保留~~ 兩個舊端點後來於 2026-12-17 移除。）

## F5 完成狀態（2026-12-16，依審查建議，Howard 授權）

**做了什麼**
- 前端拿掉不再使用的 `useConfirmDrafts`、`useCommitDrafts`；刪掉空的 ADR-040 子步驟 i18n 鍵（`workbench.substep.input`／`parse`／`zoning`／`compute`／`review`）。子步驟列（SubstepBar）在 F4a 已移除。
- 新增 `scripts/acceptance_adr041.py`（人工驗收腳本，只准對拋棄式資料庫）。

**保留了什麼（取代 F4b、F4c 段「F5 拿掉」的預告）**
- **步驟 4 下方的舊表與距離面板保留。** 舊表仍組織著統一表沒有的功能：拖曳排序、列上直接改頻率／作業名稱、刪除已寫入列、手動 WI 分組大綱、儲存按鈕。距離面板服務舊工時表（`distance_check_required` 為 false）的距離建議套用。拿掉它們是功能取捨，需 Howard 決定；統一表內可排序、可刪除已寫入列之前不移除。
- ~~**後端 `drafts/confirm`、`drafts/commit` 保留，標 `deprecated=True`**（前端不再呼叫；`test_wi_drafts*.py` 等測試仍用）。這兩個端點不跑 `row_checks`：不會回 `ROWS_BLOCKED`，也不擋未經人改的 `ai_unknown_code`（`group_key` 整組確認是批次確認）。距離完整性仍由核准檢查把關。這點與 PUT 整份存檔相同（同樣不跑 `row_checks`）。~~ **已取代**：2026-12-17 這兩個端點已移除（見〈F5 追記：移除舊端點〉）。原文保留作歷史。

**驗收結果**（2026-12-16；真 ai_service qwen2.5:7b（poc006）＋假 DSX＋拋棄式資料庫；座標是假的，只驗流程）：**13/13 通過**。
- 步驟 1：開 DSX session，擷取設置第 1 版（6 個區域）。
- 步驟 2：單句「右手從料盒拿取螺絲，放到治具上，鎖緊兩圈」經 ai_service 解析成 2 列（AI 實際參與）。
- 步驟 3：列出 3 個物件（料盒、治具、螺絲）；歸區前 2 列「未歸區」，歸區後自動算 A、B。
- 步驟 4：統一列表有檢查與處理紀錄；第 2 列沒有位置物件，被 `distance_missing`（距離缺）擋下，標「此動作無距離」後一次確認寫入；工時表 2 列 TMU 為 42 與 47（引擎算出）；處理紀錄含 input、parse、link、compute、human_edit、confirm。
- 步驟 6：核准被 Level 驗證 `R3_ORPHAN` 擋下。API 路徑沒有前端步驟 5 第一次打開時的自動整理，屬預期；要驗核准通過須走畫面。

**已知未驗**：畫面層真機端到端（e2e 都是 mock 或假資料，尚無走真 AI＋真 DSX 的瀏覽器驗收）、核准通過、真 DSX（此次是假 DSX）。

**待 Howard 決定**
- ~~(a) 是否拿掉舊表與距離面板：須先把排序、刪除已寫入列、手動 WI 分組大綱搬進統一表，或確定不要。~~ 已決定（2026-12-17，依審查建議，Howard 授權）：兩者都保留，見〈F5 追記三：保留舊表與距離面板〉。
- ~~(b) 舊 `drafts/confirm`、`drafts/commit` 要移除，還是補上 `row_checks` 擋下。~~ 已決定（2026-12-17，Howard）：移除。
- (c) ~~要不要加「已核對」按鈕（F4b 追記：目前人核對後格位正確，仍須改一個欄位才解除 `ai_unknown_code`）。~~ 已決定：加（2026-12-17，見〈F5 追記二：「已核對」按鈕〉）。
- (d) 真 DSX 與畫面層（真 AI＋真 DSX 的瀏覽器）驗收。

## F5 追記：移除舊端點（2026-12-17，依審查建議，Howard 授權）

**決定**：Howard 2026-12-17：「legacy 務必清乾淨，不要留著造成誤會」。`POST /worksheets/{id}/drafts/confirm` 與 `POST /worksheets/{id}/drafts/commit` 已從後端移除。確認並寫入的唯一入口是 `POST /worksheets/{id}/work-rows/confirm`（§1）。取代上面〈F5 完成狀態〉「後端 `drafts/confirm`、`drafts/commit` 保留」一條與其「待 Howard 決定 (b)」。

**例外於 ADR-011 的「先標廢止、後移除」分階段**：這兩個端點自 F4b 起已標 `deprecated=True`，唯一的呼叫端是前端，其 hook（`useConfirmDrafts`、`useCommitDrafts`）已在 F5 移除；沒有其他消費者。因此直接移除，不再多留一個版本。

**行為**
- **單一交易**：確認與寫入在同一個交易內完成。409 `REVISION_CONFLICT` 或任何失敗都整筆回滾，草稿維持 `pending`（不再有「草稿維持 `confirmed`」的中間狀態）。
- **沒有的功能**：部分確認（`draft_ids`）、整組確認（`group_key`）、「只寫入已確認的列」。「先留著晚點再寫」也沒有了：一列草稿只會是被擋下、被刪除或被寫入。`group_key` 只剩畫面分組顯示的用途。
- **草稿狀態 `confirmed`**：現在只在 `confirm_all` 內短暫出現，加上舊流程留在資料裡的列。舊的 `confirmed` 列照樣容忍，由下一次「確認全部」一起寫入；不做資料遷移。
- **錯誤碼**：解析不完整且沒被人補過，使用者看到的是 409 `ROWS_BLOCKED`（代碼 `parse_incomplete`）。`DRAFT_INCOMPLETE` 只剩 `commit_drafts` 的第二道防線。`DRAFT_STALE` 實際只會發生在舊的 `confirmed` 列：確認時會在同一個交易內重設 `pending` 草稿的比對基準。
- **距離完成檢查**：`distance_check_required` 仍在 `commit_drafts` 內打開，現在只經 `work-rows/confirm` 到達（ADR-038 D6）。
- **`row_checks`**：不再有繞過 `row_checks` 的寫入路徑，〈F5 完成狀態〉所述「這兩個端點不跑 `row_checks`」的情形已不存在。整份存檔（PUT）仍不跑 `row_checks`。

**後續（已記錄，尚未做）**：在確認前，對 `pending` 草稿加「來源已變」的提示檢查（`row_checks`）。原因是確認會重設比對基準，`pending` 草稿的規則版本或 Excel 列變動不再由 `DRAFT_STALE` 提醒。另開 PR，依審查建議。

## F5 追記二：「已核對」按鈕（2026-12-17，已核對按鈕，依審查建議，Howard 授權）

**決定**：Howard 2026-12-17 核可加「已核對」按鈕，解決〈F4b〉的已知限制：人核對後格位本來就正確時，不必為了解除 `ai_unknown_code` 而改一個欄位。

**端點**：`POST /api/v2/worksheets/{worksheet_id}/rows/{row_id}/review`，analyst（viewer 403），回 `{row_id, recorded}`；服務 `work_rows_service.review_ai_unknown_code`。
- 只適用 `parse_snapshot.issues` 含 `ai_unknown_code` 的**草稿**。其他情形 409 `CONFLICT`（「這一列沒有需要核對的代碼」）；已寫入的列 409；已凍結版本 409；列不存在或屬於別張工時表 404。
- 先鎖工時表與草稿列（`FOR UPDATE`，同 `patch_draft`）再判斷。兩人同時核對的並發靠這把列鎖，沒有專屬測試。

**紀錄**：在 `row_events` 追加一筆 `stage=human_edit`、`outcome=done`，`changes={reviewed_ai_unknown_code:[false,true]}`，並帶 `detail.fields`。
- 以 `rr.record(touch_stage=False)` 寫入，**不寫也不覆蓋 `row_stages`**：先前真正修改的人與時間、步驟條的 `human_edit` 圓點都不變。
- 沿用 `human_edit` 階段，不新增階段，避免改 `ck_row_events_stage`／`ck_row_stages_stage` 的 CHECK 而需要 migration（依審查建議）。`reviewed_ai_unknown_code` 是標記鍵，不是內容欄位。
- 歷史分頁以「已核對代碼」顯示。

**對檢查的影響**：`row_checks.substantive_edits` 把 `changes` 含「距離狀態以外的鍵」的 `human_edit` 都算人處理過，所以已核對的列不再被 `ai_unknown_code` 擋下，與改欄位同效。只改距離狀態仍不算。
- **冪等**：該列已有這種事件時回 `recorded=false`，不再寫入。
- 設定草稿的 `updated_by`／`updated_at`，因此 `add_parsed_drafts`（重新解析同一 Excel 列）不再取代已核對的草稿（有人動過）。
- 不改內容、狀態、TMU（AI 推定不進 TMU）。

**限制與邊界**
- 逐列手動，不得做批次或自動核對（ADR-037 D4）。
- 系統無法驗證使用者真的看過：這是問責標記，不是證據。
- 前端：`DraftDrawer` 在 work-rows 回報該列有 `ai_unknown_code` 時顯示琥珀色核對框（按鈕「已核對，沒問題」）；`WorkTable` 的未知代碼提示改取 work-rows 的檢查結果（讀取時算），核對或修改後即消失。

**後續（未做）**：抽屜尚未列出被丟掉的代碼（`parse_snapshot` 沒保存清單），日後可改進。

## F5 追記三：保留舊表與距離面板（2026-12-17，依審查建議，Howard 授權）

**決定**：Howard 2026-12-17 回覆〈F5 完成狀態〉待決定 (a)：「舊的工時表與舊的距離面板都保留，照你的建議」。兩者目前都不拿掉。

**範圍**
- 舊表＝步驟 4 統一表（`WorkTable`）下方的已寫入列表：拖曳排序、列上直接改頻率與作業名稱、刪除已寫入列、手動 WI 分組大綱、儲存按鈕。
- 舊距離面板＝`DistancePanel`：服務 `distance_check_required` 為 false 的舊工時表，提供距離建議與套用。
- 手填入口在步驟 2（`CycleEditor`、`SentenceInput`、`UploadInput`），不受這項決定影響。

**理由**：排序、刪除已寫入列、手動 WI 分組大綱在統一表與抽屜裡都還沒有對應功能。現在移除舊表，使用者就沒有地方做這三件事。

**重新檢討的條件**：排序、刪除已寫入列、手動 WI 分組大綱都能在統一表（或抽屜）完成之後，另開票再決定移除。在那之前不得移除舊表與距離面板。這與〈F5 完成狀態〉「統一表內可排序、可刪除已寫入列之前不移除」一致，這次只是把「待決定」改成「已決定：保留」。

## F6 追記：每一步的「現在要做」與步驟 4 分區（2026-12-17，Howard 驗收提出，依審查建議，Howard 授權）

**緣起**：Howard 2026-12-17 手動驗收時要求：步驟 4 依類別分開並可收合，並說明每一步現在要做什麼、進下一步前必須做什麼。Howard 核可所提設計，包含「只提示、不擋切換」。

**決定一：每步提示條**
- 每一步上方有一條提示，由 `WorksheetPage.nextAction` 算出。狀態三種：`todo`（有事要做）、`done`（這步已完成）、`info`（說明）。
- 只是提示：不擋切換步驟，不是核准依據，與步驟名後的待處理數和完成標示（F4a）各自獨立計算。
- 只讀使用者（無 analyst 權限）看到說明文字（`info`）。檢查資料載入中顯示載入中的 `info`。
- 文字不得承諾系統沒有的行為。

**決定二：各步內容**
- 步驟 3：只承諾「歸區後，未確認草稿的距離會重算」。已寫入的列與算不出距離的動作到步驟 4 處理。沒有物件時說明回步驟 1 或 2（`info`）。
- 步驟 4，依序判斷，先符合者顯示：
  1. 有未存檔修改（表或工序關係）
  2. 草稿有擋下的問題
  3. 已寫入列有擋下的問題且不只是 `distance_missing`（例如 `object_not_zoned`，導向步驟 3）
  4. 有可確認的草稿
  5. 已寫入列有 `distance_missing`
  6. 有列沒有距離狀態（只在 `distance_check_required` 時）
  7. 還沒有已寫入的列（`todo`）
  8. 完成（`distance_check_required` 為 false 時文字不同）
- 步驟 5：只有 `info`，不顯示「完成」（與 F4a「步驟 5 不標」一致）。文字指向實際按鈕「儲存」與「儲存並交給產線平衡」（後者下載 LB CSV）。
- 步驟 6：說明由有核准權限的人核准。沒有「送審」動作。匯出 LB CSV 不以核准為前提。

**決定三：步驟 4 分區**
- 四個區段（元件 `StepSection`）：① 確認草稿（`WorkTable`）、② 距離（`DistancePanel`）、③ 已寫入的工時表（舊表，依〈F5 追記三〉保留）、④ 作業分組大綱。
- 有待處理事項的區段一律展開；否則依使用者在該工時表上最後一次的選擇；都沒有則收合（① 預設展開）。選擇只記在頁面記憶體，按工時表 id 分開，重新整理即清除。
- 收合只是隱藏、不卸載，所以篩選與勾選保留。
- 分區只改畫面，沒有新增任何寫入 `wi_rows` 的路徑。

**不變**：核准的閘門仍是後端（level gate、距離檢查）；提示條與分區都不影響它。

> **追記（2026-12-27，步驟 4 的「待處理」口徑與確認被擋摘要，依審查建議，Howard 授權）**（「待處理」的定義已由下方 2026-12-30 追記取代）：「待處理」只有一個定義＝有擋下確認的檢查，或草稿因規則／匯入列變動被退回（有 `stale_reason`）；頂端數字、篩選共用同一個函式。確認全部被擋後的原因摘要依重新載入的列重算，已不再擋下的列從摘要移除。從沒算過的 `compute_stale`（`detail.reason=never_computed`）不在列上掛標籤。原文保留。

> **追記（2026-12-30，AI 審核提示併入「待處理」，Howard 核可）**：取代 2026-12-27 追記中「待處理只有擋下與退回」的定義；該追記的其餘內容（被擋摘要重算、`never_computed` 不掛標籤）不變，原文保留。
> - **「待處理」**＝被擋下的列，加上有 AI 審核提示的列。審核提示有四種：`ai_semantic_mismatch`、`ai_possible_duplicate`、`repeat_suggestion`、`object_count`（ADR-049 D6、A3／A4）。同一列兩者都有時只算一列。原因：這些列需要人看過，只放在獨立篩選裡容易漏看。
> - **「被擋下」不變**＝有 `severity=block` 的檢查，或草稿被退回（有 `stale_reason`）。四種提示仍是 `severity=hint`：不擋確認寫入，也不進「被擋下」篩選與被擋摘要。
> - **`work-rows` 的 `summary` 新增 `review_rows`**＝沒有擋下問題、但有上述提示的草稿數。`blocked_rows` 定義不變，兩者互斥；頁首「待處理」＝`blocked_rows + review_rows`。提示被略過，或人改過內容後提示消失，該列就不再計入。
> - **頁首與篩選的範圍差異**：`summary` 的兩個數字只數草稿的檢查結果；「待處理」篩選另外包含只有 `stale_reason` 的草稿，以及有擋下問題的已寫入列。有這兩種列時，篩選的列數會比頁首多。
> - **組標題徽章**：「N 列待處理」的數字與篩選同一個口徑；組內有被擋下的列時是紅色，只有 AI 審核提示時是琥珀色。
> - 步驟列的數字（F4c）與核准閘門不變。

> **追記（2026-12-31，第五種審核提示與篩選改名；提示由 Howard 核可，併入「待處理」與改名為實作決定）**：2026-12-30 追記的口徑不變，提示由四種變五種，新增 `multi_pickup`（草稿的 G 格選了「拿取(收集)」，標準 WI 一次只能拿一個；ADR-049 2026-12-31 實作追記）。
> - 前四種來自 AI 拆解，人改過內容就消失；`multi_pickup` 看目前選的動作，手動新增與人改過的草稿也會出現，改選別的動作或按「略過」才消失。
> - 因此篩選「AI 拆解需要確認」改名為「建議看一下」（en：Worth a look），「待處理」的說明也改成「系統建議你看一下的列」。篩選鍵 `review`、`summary.review_rows` 與常數 `AI_REVIEW_CODES` 的名稱不變。

> **追記（2027-01-01，提示仍是五種，實作決定）**：`object_count` 擴大為「這一列的次數可能不對」，拿、放、鎖附列共用，看目前內容，算入「待處理」、不擋確認；次數對了、人改過次數，或按「略過」才消失。`repeat_suggestion` 也改成只在次數被人動過或略過後消失，改別的欄位不算。見 [ADR-049](ADR-049-quantity-and-frequency-definitions.md) 同日追記。

> **追記（2027-01-01，確認全部要擋下重算後仍缺距離的列，修正既有缺陷，實作決定）**：確認全部遇到 `compute_stale` 的列會先重算（§2.6）。已經算過一次的列，重算後檢查還是用到重算前的指紋，被當成「稍後會重算」而放行 `distance_missing`，結果把缺距離的列寫進工時表。現在重算後在檢查情境標記「已重算」（不必重讀指紋），這時 `distance_missing` 不再因為過期而放行。算得出來、標「此動作無距離」或手動的列不受影響。被擋時整筆復原，清單上那些列只看得到「需要重新計算工時」，所以畫面的被擋摘要在重算前會保留它們；之後人標了「手動」或「此動作無距離」才拿掉（狀態和上次計算標的一樣，不算人標的）。

> **追記（2027-01-01，「手動」的列重算後也可能被擋，Howard 裁決，ADR-049 Q4＝A）**：取代上一則「手動的列不受影響」的部分。確認全部自動重算時，標「手動」的列若有系統清成 0 或算不出來的距離，會取消距離狀態，並以 `distance_missing` 擋下（規則見 [ADR-040](ADR-040-zone-first-parse-candidate-objects-bilingual.md) V3 同日追記）。確認並寫入只有「確認全部」這一個入口，沒有單列確認；核准只看已寫入列的距離狀態，不重算，規則不變。
> - 被擋時整筆復原，草稿仍是重算前的「手動」與舊距離。這時直接再標一次「手動」不算看過結果，確認仍會擋；要先到步驟 3 按「計算」，看過哪一格是空的再處理。
> - 所以畫面的被擋摘要（實作決定）：還等著重算的列標了「手動」也留在摘要裡，只有標「此動作無距離」才先拿掉；重算後不再擋下就消失。自己填完距離、標好「手動」但還沒重算的列也會先留著，再按一次「確認全部」即可。

> **追記（2027-01-02，核准與確認全部，Howard 裁決第 1、5 題＝A；細節為實作決定）**：
> - **核准會擋**：「已確認」的列，用目前釘住的設置版本與歸區重算後和列上的距離不同，就是舊距離，回 409 `DISTANCE_OUTDATED` 並列出是哪幾列。判斷在後端（`distance_service.outdated_rows`），直接打 API 也擋；比對的是距離，不是時間，所以搬回原位就不擋。§4〈已知取捨〉(a)(b) 不變：歸區或改用新版時仍不退回這些列，改在核准時擋下。
> - **人認可的列不擋**：標「手動」或「此動作無距離」的列不受區域搬動影響。沒有設置版本、物件沒歸區、列上沒填端點（從哪裡、到哪裡、目標物）時也不擋（沒有東西可比），只由畫面提醒。
> - **算不出來的會擋**：歸的區域在目前的設置裡不見了、治具不明確、或距離超過門檻要 IE 裁決時，舊距離一樣不可信，所以擋下；看過後標「手動」即可核准。
> - **核准再問一次**：工序關係有「要處理」、查不到工序關係的結果、或還有草稿沒寫入時，合成一個確認框。沒填工作站或物件沒歸區只顯示提醒。這兩種都只在畫面，後端不擋。
> - **確認全部再問一次**：要寫入的列還有 `object_count`／`repeat_suggestion` 沒處理時，先列出是哪幾列，按確定仍寫入。
> - **抽屜有沒套用的修改時，確認全部先擋**並說明是哪一列，不管那一列在不在這次要寫入的範圍。按「核准」也先擋。抽屜自己登記、卸載時自己取消（`useLeaveAsk`），列已刪掉就不問。
> - **離開先問**：側欄、切換分頁、返回清單、瀏覽器上一頁共用 `shared/leaveGuard.ts` 的 `confirmLeave`，涵蓋表上未存檔與抽屜未套用。同一份工時表內切步驟，表上未存檔仍不問。
> - **文字**：已寫入的列距離有值、只是狀態沒標時，改顯示「距離狀態未標示」，不再寫「缺移動距離」。判斷與擋下的規則不變（`distance_missing`，`detail.reason=not_marked`）。
