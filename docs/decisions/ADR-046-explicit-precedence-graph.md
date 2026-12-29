# ADR-046：明確前置圖——工序關係改成使用者拉線，不再由「排（level）」推導

## 狀態

🟢 **已實作（前後端）**（Howard 2026-12-22 核可；後端、前端與文件 2026-12-24 實作於分支 `feat/precedence-graph`；2026-12-24 審查修正見各節追記）。

- **關聯**：
  - [ADR-035](ADR-035-lb-projection-layer-and-motion-decomposition.md)：D10 的 `wi_group`、cub／wcub 標記欄沿用；D7 的 LB 標記層不變。
  - [ADR-044](ADR-044-lb-csv-v1-3-no-tool-split.md)：一個 motion 一列、`E_TASK_GRAPH_INVALID` 等前置圖檢查**保留**，是 explicit 模式匯出的最後一道關。
  - [ADR-045](ADR-045-splittable-atomic-groups.md)（proposed）：wcub 的「可分」屬性。本 ADR 的 atomic group 沿用 `worker_cub` 標籤，與 ADR-045 的資料模型（wcub 實體）不衝突，但 ADR-045 若核可，wcub 實體要同時掛在 explicit 模式的 atomic 上。
  - [MOST_LB_DATA_CONTRACT_SPEC.md](../lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md) §5（新增 §5.11 explicit 模式）、[level-system-core-logic-spec.md](../core-logic/level-system-core-logic-spec.md)（加註記）。
- **契約版本不變**：`most-lb-csv-v1.3` 的 20 欄、欄序與每欄語意都沒動，只有 `predecessors` 的來源從「排」換成「使用者拉的線」。

## 背景

現行的前置關係由 `level_entries` 的「排」推導：`level`（第幾排）、`countersignature`（sub／cub）、`parent_countersignature`、`order_in_group`，加上 R1–R9 驗證，再由投影層建 chain、取層間偏序的傳遞縮減（Spec §5）。

使用者要表達的其實是三件事：**哪些動作在同一站**（cub）、**哪些動作要同一個人一口氣做完**（wcub）、**哪個動作要先做完才能做這個動作**。用「排」表達第三件事有三個問題：

1. 只能表達「第 k 排全部做完才能做第 k+1 排」的分層，多分支、跨 group 的相依要靠硬塞排號與 `~`、`/` 才勉強寫得出來，`a/b` 離散跳號還不支援。
2. sub／nb／order／number 等欄位的規則（R1–R9）對使用者是額外要學的一層；改一列的排會牽動整片偵錯。
3. 使用者自己的想法是一張圖（試用版 `prototypes/precedence_v2.html`：先建 group → 在 group 裡建 atomic group → 在圖上拉線），MOST 卻要他翻成排。

## 決定

### D1 模型：group、atomic group、線，系統只擋兩件事

- **group**＝cub（同站）。**atomic group**＝wcub（同一個人一口氣做完），屬於某個 group，成員必須都在該 group 裡。
- **線**：每個動作（`wi_row`）直接存「要先做完哪些動作」。DAG，多分支，可跨 group。
- 系統**只擋兩件事**：
  1. **環**（互相等待）。
  2. **atomic group 的成員不在同一個 group**。
- 另外有資料完整性檢查（不是規則限制）：線、group、atomic 指到的列必須屬於這份工時表；key 格式；同一列不能同時在兩個 group 或兩個 atomic。
- **不做**：自動連線、建議連線、清除多餘的線、傳遞縮減。使用者拉什麼就存什麼、匯出什麼。

### D2 資料（加法，migration `v2_0065`）

- 新表 `wi_row_predecessors(worksheet_id, wi_row_id, pred_wi_row_id)`：PK `(wi_row_id, pred_wi_row_id)`；兩端 FK 都 `ON DELETE CASCADE` 到 `wi_rows`，`worksheet_id` FK CASCADE；`CHECK (wi_row_id <> pred_wi_row_id)`；`worksheet_id` 與 `pred_wi_row_id` 各有索引（2026-12-24，審查修正，依審查建議，Howard 授權：PK 前綴只涵蓋 `wi_row_id`，刪列時 `pred_wi_row_id` 端的 CASCADE 反查沒有索引會掃全表；直接改 v2_0065，尚未合併）。
- `most_worksheets.precedence_mode`：`'level'`（預設）｜`'explicit'`。既有資料全是 `level`，行為不變。
- `most_worksheets.precedence_layout`：JSONB 可空，畫面位置 `{"cards": {key: {x, y}}}`。卡片 key：`cubN`、`wcubN`、`row:<wi_row_id>`（沒有 group 的單一動作）。**不進 `content_hash`，改它不 bump revision。**
- **group／atomic 沿用既有欄位**：`level_entries.countersignature`（`cubN`）與 `level_entries.worker_cub`（`wcubN`）。不另建表，LB 匯出的 mappers 照舊讀。key 的編號限 1..8999（9000 起是匯出合成 group 的保留區，validator 的 `E_GROUP_ID_RESERVED`）。

### D3 API（`/api/v2/worksheets/{id}/…`）

- `GET precedence`（viewer+）→ `{mode, edges:[{wi_row_id, pred_wi_row_id}], groups:[{key, members}], atomics:[{key, group, members}], layout, revision_no, derive_issue}`。
  `mode='level'` 時 `edges` 是**由 level 推導出的等價線**（用現有投影，以 `wi_row_id` 表示），`groups` 只認 `cub*`（sub 在新模型不存在），讓前端可以直接編輯再存。level 有錯、投影推不出來時 `edges=[]` 並在 `derive_issue` 帶 LB 投影錯誤碼。
- `PUT precedence`（analyst）：`{expected_revision_no, edges, groups, atomics}`，**整份取代**。只有草稿版本可改（凍結 → 409 `CONFLICT`，同整份存檔）；revision 不符 → 409 `WORKSHEET_REVISION_CONFLICT`。寫入後 bump revision、`mode='explicit'`、寫 `countersignature`／`worker_cub`、清掉 level／parent／order／number 等「排」欄位（`offline`、`station_pin`、`is_general`、`machine_unattended` 等屬性不動）、寫稽核（`workflow_audit_log`，action `precedence_replace`）與每列處理紀錄（stage `level`）、重算 `content_hash`、補一筆 level 驗證紀錄。
- `PUT precedence/layout`（analyst）：只存位置。草稿限定，不 bump revision。
- **2026-12-24，PUT 順序與輸入上限，依審查建議，Howard 授權**：順序改為 存在 → 草稿 → **revision CAS（先取鎖，409）** → 鎖後再確認草稿 → `validate_graph`（422）→ 寫入。版本找不到或狀態不是 draft 一律擋（fail-closed，`PUT precedence` 與 `PUT layout` 兩處）。凍結回 409 `CONFLICT`，訊息固定，版本狀態放 `detail.status`。請求上限：`edges` ≤ 50000、`groups`／`atomics` ≤ 9000、每個 `members` ≤ 5000、key ≤ 12 字、`expected_revision_no` ≤ 2147483647（超過回 422，不是資料庫層 500）。key 一律 `fullmatch`：`cub[0-9]{1,4}`／`wcub[0-9]{1,4}`，編號仍限 1..8999。畫面位置的卡片 key 只收 `cubN`、`wcubN`、`row:<uuid>`。`PUT layout` 寫稽核（`precedence_layout_save`，payload 帶 `cards` 數量）。
- **2026-12-24，GET 的讀取容錯，依審查建議，Howard 授權**：資料庫裡的 `precedence_layout` 不合 schema 時 GET 回 `layout=null`（記 log），另存新檔略過解析不了的 `row:` key，都不回 500。`atomics[].mixed_groups`（只讀提示）：成員分散在不同 cub 或只有部分在 cub 時為 true。
- 新錯誤碼（422，`DomainError` 家族，已入 `ErrorCode` 與前端 i18n 兩語）：`PRECEDENCE_CYCLE`（`detail.wi_row_ids`＝環上的列）、`ATOMIC_CROSS_GROUP`、`PRECEDENCE_ROW_UNKNOWN`、`PRECEDENCE_GROUP_INVALID`（`detail.reason`：`key_format`／`duplicate_key`／`two_groups`／`two_atomics`）。

### D4 存檔、另存新檔、content_hash

- **整份存檔（PUT worksheet）會「刪光列再以同 id 重建」**，`wi_rows` 的 CASCADE 會連帶刪掉線。explicit 模式在刪列前取出線、重建後寫回（兩端都還在的才寫回；被刪掉的列的線隨之消失）。同時 explicit 模式下 group／atomic 以**資料庫既有值**為準，前端送來的 `countersignature`／`worker_cub` 不採用，「排」欄位一律清空；新列不屬於任何 group，要靠 `PUT precedence` 放進去。
- **另存新檔**複製模式、線（舊→新列 id 對照）、畫面位置（`row:<id>` 的 key 換成新 id）。group／atomic 隨 `level_entries` 逐列複製。
- **content_hash**：`explicit` 模式在雜湊輸入加 `precedence: {mode, edges（排序）}`；`level` 模式**不加鍵**，既有工時表的雜湊輸入與雜湊值不變（單元測試釘住）。`precedence_layout` 不計入。理由：線影響 LB 匯出。

### D5 匯出（`lb_projection`）

- `ProjectionRow` 帶 `precedence_mode` 與 `preds`（要先做完的 `wi_row_id`），由 adapter 從 `read_worksheet()` 帶入。`mode='explicit'` 時 `project_rows` 改走 `project_explicit_precedence`：**不跑 level gate、不建 chain、不做傳遞縮減**，直接用線。`mode='level'` 的程式路徑與輸出完全不變（黃金 fixture 逐位元相同）。
- **不輸出的節點被「跨過去」**：SIMO 從屬列與 General 不會出現在別人的前置裡，它的前置接到它的後繼（`A → G → B` 輸出 `A → B`），去掉自環。General 本來就不帶前置、也不當別人的前置（Spec §5.7），匯出時它前後的動作被接起來，線不會因為經過 General 而斷。
  - **與原設計「SIMO 從屬列的線重導到其主列」不同**：配對的主列**沒有存進資料庫**（`simo_with_row_id` 只在存檔 payload 裡，落盤的只有從屬列的 `simo_group_id`），匯出時無從得知哪一列是主列。改用「跨過去」：結果在「從屬列的前置接到它的後繼」這一點上與重導一致，差別是從屬列的前置不會同時加到主列上。若要精確重導，須另存配對，列為後續。
- Kahn 編號沿用，就緒集合以 `(seq_no, wi_row_id)` 最小優先，保證前置 id 小於自己。有環時 `project_rows` 回 `E_TASK_GRAPH_INVALID`（`reason=cycle`），不當機。
- group＝cub 編號、atomic＝wcub 編號沿用 mappers；`E_ATOMIC_CROSS_GROUP`、`E_GENERAL_IN_GROUP` 等匯出前檢查照舊跑（`PUT` 擋不到的資料，例如 General 放進 group，由它們在匯出時擋）。
- **2026-12-24，被跨過去的列要警告，依審查建議，Howard 授權**：SIMO 從屬列或 General 列只要有進線或出線，explicit 模式報警告 `W_PRECEDENCE_ON_SKIPPED_ROW`（`params`：`wi_row_id`、`reason`＝`simo`／`general`；不擋）。使用者在圖上拉的線被改接到前後動作，必須讓他知道。前端白話句兩語。level 模式不報。`project_rows` 收到混用 `precedence_mode` 的列丟 `ValueError`。explicit 模式的 `E_ATOMIC_CROSS_GROUP`、`E_GENERAL_IN_GROUP` 照舊擋（單元測試成對釘住擋與不擋）。
- explicit 模式沒有 chain，所以報告的提示 `H_LOT_RUN_SEGMENT`（依 chain 連續性判斷）不產生。

### D6 舊 level 的去留

- **level 模式保留**：沒轉換的工時表照舊，R1–R9、`/level/validate`、投影、前端現有畫面都不動。引擎 `most_engine/level.py` 不改。
- **explicit 模式下跳過排相關檢查、不報 level 錯**：
  - `level_validation_service.load_level_rows_for_worksheet` 在 explicit 模式回空清單，所以 `validate_and_persist`（存檔後、`/level/validate`、LB 回寫套用離線設定時的重驗）恆通過，`assert_publishable` 的核准 gate 找得到符合目前內容的紀錄（PUT 與轉換腳本都會補一筆）。
  - LB 投影不跑 level gate（D5）。
  - Excel 工序單的 Level 欄：explicit 模式「主序 Level／巢狀母組／組內序」是空的（已清），「群組」欄仍顯示 cub。工序單不新增前置欄（本次不做）。
- **2026-12-24，核准 gate 重驗，依審查建議，Howard 授權**：explicit 工時表核准時（`assert_publishable`）把資料庫裡的線與 group／atomic 再跑一次 `validate_graph`，不合就用既有錯誤碼（`PRECEDENCE_CYCLE`、`ATOMIC_CROSS_GROUP`…）擋核准。存檔路徑各自驗過，但資料可能被腳本或直接改庫弄壞，核准是凍結前最後一道。
- 轉成 explicit 後 level 欄位被清掉，**不可逆**（換回 level 要重標）；轉換腳本與 PUT 都不提供回退。

### D7 轉換腳本 `scripts/convert_precedence_to_explicit.py`

- 對 `precedence_mode='level'` 的工時表，用現有投影算出線（傳遞縮減後的邊）寫入；cub 當 group、worker_cub 當 atomic；sub 視為不存在。預設 dry-run（rollback），`--apply` 才 commit；`--worksheet` 可指定。
- **凍結版本也轉**（匯出等價，所以不必刪、不必另存新版）。腳本**逐份比對轉換前後的匯出**（task 全部欄位＋E／W 碼），不同就整份回復、跳過、列出；level 有錯而投影推不出來的，轉成 explicit、線為空，列出。
- **2026-12-24，轉換的例外情況，依審查建議，Howard 授權**：
  - level 有錯且版本不是草稿 → `SKIPPED`，完全不動（凍結版本不能因轉換丟掉 level 標註）。草稿才轉成 explicit、線為空（`LEVEL_INVALID`）。
  - 舊的排允許 wcub 成員不在同一個 cub，新模型不允許（`ATOMIC_CROSS_GROUP`）。成員**都沒有 cub**：腳本自動為它建一個新 cub（編號取該工時表未用的最小值），輸出列出（`AUTO_CUB`）；匯出會多一個 group，所以這種工時表的前後比對放寬為「除 group 欄外相同」。成員**分散在不同 cub、或只有部分在 cub**：結果列 `NEEDS_REVIEW`，不動，請 IE 先在 level 模式改好。
  - 前端畫面讀 level 模式的資料時用同一套規則：成員都沒有 group 的 atomic 自動建一個 group 並提示；分散的才拆掉並提示重建。
  - 腳本執行前會提醒先備份（轉換不可逆）。
- 凍結版本不 bump revision（比照 `backfill_wi_row_source_text.py`），`content_hash` 會變（D4）。
- Howard 授權「測試階段已核准版本可以刪，但能不刪就不刪」：本方案不刪任何版本。

### D8 新增列的歸屬（從模組實體化、Excel 匯入）

**2026-12-24，依審查建議，Howard 授權**：`from-module`（`POST /worksheets/{id}/rows/from-module`）與 Excel 匯入只**新增**列，不刪既有列，所以 explicit 工時表的線與 group／atomic 不受影響。新增的列沒有 `countersignature`／`worker_cub`，**不屬於任何 group、不在任何線上**，使用者要到工序關係畫面把它放進 group、拉線（沒有線的動作匯出時由 `W_FLOATING_TASK` 提醒）。整合測試：`test_from_module_on_explicit_worksheet_keeps_lines_and_groups`（explicit 工時表實體化模組後線、group、atomic 都在，新列不在其中）。

### 實作追記（2026-12-27，依審查建議，Howard 授權）

- **atomic 次數預警（前端）與匯出（後端）**：前端 `quantityOf`／`atomicQuantityIssues` 是刻意的預警，後端匯出（`plan_quantity`、`E_ATOMIC_QUANTITY`）為權威。SIMO 從屬列後端不輸出，預警不算。兩邊共用案例表 `tests/contract/lb/atomic_quantity_cases.json`（後端 `test_atomic_quantity_parity.py`、前端 `precedence-logic.spec.ts` 同讀）。
- **復原堆疊**：動作設定與線、group 共用；入口都經 `editAttrs`，結果沒變不推，文字／數字輸入一次聚焦最多一筆；存檔成功與 hydrate 清空復原。
- **通用動作移出 group 先確認**：通用動作不得在 group 內（`E_GENERAL_IN_GROUP`），改成通用時若在 group 內，確認後移出，同一筆復原。
- **畫布與位置存檔**：畫布工具列、載入／編輯後推開重疊卡片、`pagehide` 補存（`keepalive`，body > 60000 字元不帶）。`markLayoutSaved(sent)` 只在送出的位置仍是現在位置時清未存，失敗維持未存。
- **layout 存檔的審計節流**：`precedence_layout_save` 距上次同一版本的同名紀錄超過 10 分鐘才寫一筆，只登記大致何時整理過位置。`GET /audit-log` 新增 `exclude_action`（最多 20 個、單項 64 字元；`action`、`entity_type`、`actor` 也有 64 字元上限），歷程畫面用它隱藏 `precedence_layout_save`。

### 實作追記（2026-12-29，新工時表預設 explicit，依審查建議，Howard 授權）

- **新建的工時表一律 `precedence_mode='explicit'`**：`catalog_service.create_worksheet` 明確設定（wi-set 實體化走同一個函式）。第四輪盲測發現新工時表沿用欄位的 `server_default 'level'`，寫入沒有排資料的列後，步驟 5 立刻出現 `E_LEVEL_INVALID`、`R3_ORPHAN`。`server_default` 與既有資料、migration 都不動。
- **另存新檔（clone）仍沿用來源的 mode**：level 來源的 clone 還是 level，轉換由使用者在步驟 5 儲存時進行（D6 不變）。
- **既有 level 模式、換算不出線的工時表**：步驟 5 的說明改成白話（「這份工時表記的舊工序資料無法轉成線，請在下方重新拉線」），不顯示代碼；`derive_issue` 代碼只放在說明的 `title`。
- 測試：`tests/integration/test_new_worksheet_explicit.py`、`e2e/precedence-ui.spec.ts`（新建工時表進步驟 5 沒有警告）。

## 後果

- **使用者**：要自己拉線。轉換後的線是傳遞縮減後的最小集合，與原來匯出的 predecessors 相同。
- **新舊並存**：兩種模式並存到所有工時表都轉換為止；前端依 `mode` 決定畫面（level 模式顯示換算出的線與說明，儲存即改用新方式）。
- **擋什麼、不擋什麼**：多餘的線（`1→2→3` 又拉 `1→3`）、孤立的動作、沒有 group 的動作都合法；匯出時 `W_FLOATING_TASK` 仍會提醒無前後約束的動作。
- **已核准版本的 `content_hash` 在轉換後改變**。目前沒有依 hash 比對已核准內容的消費端（`workflow` outbox 只帶它當參考）；若之後有，轉換前先確認。
- **SIMO 主列沒存**（D5），重導精度受限；若 IE 要求從屬列的線精確落在主列上，需先把配對落盤。
- **ADR-045**：若核可，wcub 實體要同時支援 explicit 的 atomic（本 ADR 的 `atomics[].key` 就是實體的自然鍵）。
- **回退**：`downgrade` 只刪新增的表與欄；explicit 模式的資料（線、清掉的 level）無法由 downgrade 還原，回退前須從備份還原。

## 實作位置

`migrations/versions_v2/v2_0065_explicit_precedence.py`、`models/v2/worksheet.py`（`WiRowPredecessor`、兩個新欄）、`services/v2/precedence_service.py`、`api/routes/v2/precedence.py`、`schemas/v2/precedence.py`、`lb_projection/precedence.py`（`project_explicit_precedence`）、`lb_projection/{models,adapter,project}.py`、`services/v2/{worksheet_service,worksheet_revision,level_validation_service,export_service}.py`、`scripts/convert_precedence_to_explicit.py`；前端 `src/frontend/src/features/level-system/{PrecedencePage,PrecedenceCanvas,PrecedenceLeft,PrecedencePanel,RowAttrs,ExportPanel}.tsx`、`precedenceLogic.ts`、`precedenceStore.ts`。測試：`tests/unit/test_lb_projection_explicit.py`、`tests/unit/test_precedence_graph.py`、`tests/integration/test_precedence_api.py`、`tests/integration/test_convert_precedence_script.py`。
