# ADR-047：工作站設置改掛在工時表版本，每位使用者有自己的工作空間

## 狀態

🟢 **accepted**（Howard 2026-12-27 核可方向；細節預設與待確認項見〈待 Howard 確認〉）。**尚未實作**，分期見 [adr-047-implementation-plan.md](../roadmap/adr-047-implementation-plan.md)。

- **取代／修訂**（變更提案，實作時要補追記；見〈後果與風險〉）：
  - [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md) §3.5〈修訂：SKU 設置版本制〉的 D2、D5、D6、D8 與「另存新檔沿用同一版設置」。
  - [ADR-043](ADR-043-object-categories-and-roles.md) 〈不變的部分〉第一點（歸區按 SKU 設置版本記、同版本草稿共用歸區）。
  - [ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5.1 與 P4（一個 SKU 一個標準工作站、「不按工序版本」）。
  - [ADR-019](ADR-019-worksheet-access-control.md)（讀取對 viewer+ 全開）：改為依擁有者與角色過濾。
- **不變**：DSX 契約（`docs/architecture/dsx-station-layout-contract.md`）的三支 sessions 端點與欄位；單一權威引擎；版本不可變（區域、`scene`）。

## 背景

現況（2026-12-27 實讀程式）：

- 設置掛在 **SKU**：`sku_layout_versions.sku_id`，`version_no` 在 SKU 內遞增（`uq_sku_layout_versions_sku_version`）。同一 SKU 的所有工時表版本與所有使用者看到同一串設置版本。
- 擷取（`POST /skus/{id}/layouts/capture`）鎖的是 SKU，新版本以「SKU 最新版」為底。別人先存了新版，你調整的底就不是最新版（畫面警告 `notLatestBase`）。
- 工時表以 `most_worksheets.layout_version_id` 釘版；**第一次需要時釘「SKU 當時最新版」**（`layout_service.ensure_pinned`，含 GET 端點的第一次呼叫）。另存新檔（`worksheet_service.clone_worksheet`）直接複製這個 id，兩份工時表共用同一版設置與同一份物件歸區（`sku_object_zones` 按設置版本記，可編輯，所以改一份會影響另一份）。
- 使用者看得到同 SKU 全部工時表：`GET /skus/{id}/worksheets` 沒有過濾，worksheet 讀取端點對 viewer+ 全開（ADR-019 Option A）。

Howard 要的是：每個工時表版本有自己的設置，從 DSX 原始工作站開始；另存新版時由使用者選要不要沿用；每位使用者的設置與工時表不被別人影響。

## 實讀發現：設置現在怎麼被找到

| 用途 | 怎麼找設置 | 位置 |
|---|---|---|
| 距離計算（`locator`）、草稿距離 | `ensure_pinned(ws)` → `ws.layout_version_id`；未釘且草稿 → 釘 SKU 最新版；未釘且已凍結 → 讀 SKU 最新版（不寫入） | `layout_service.ensure_pinned`、`distance_service._compute`（434）、`draft_distance_service`（94） |
| 步驟 3 物件歸區（GET／PUT） | `pinned_for(worksheet)` → 釘住版本；PUT 驗區域屬於該版本、只限草稿 | `zone_service`（70–89、197）、`api/routes/v2/zone.py` |
| 每列檢查 `object_not_zoned` | `ws.layout_version_id`，空的時候**回退到 SKU 最新版**（第二處回退） | `row_checks.py`（224–229） |
| 步驟 1 | `GET /worksheets/{id}/layout`（釘住版本＋`is_latest`）、`GET /skus/{id}/layouts`（版本清單）、`POST /skus/{id}/layout-sessions`、`POST /skus/{id}/layouts/capture`、`DELETE /skus/{id}/layout-sessions/{sid}`、`POST /worksheets/{id}/layout-version`（改用新版） | `api/routes/v2/layout.py` |
| DSX session | `layout_sessions.sku_id`；擷取與關閉只比對 SKU，**不比對 `created_by`** | `layout_service._session_of_sku` |
| 改類別、合併候選物件 | 以 `sku_id` 找該 SKU 全部設置版本裡的歸區；已凍結工時表釘住的版本不清 | `api/routes/v2/vocab.py`（203–240）、`vocab_candidate_service`（282–298、630–674） |
| 另存新檔 | 複製 `layout_version_id`、`default_fixture_zone_id` | `worksheet_service.clone_worksheet`（752） |
| 已核准版本的釘版 | 核准時 `layout_version_id` 已釘（草稿第一次需要即釘）；設置版本不可變（DB trigger），所以核准後的距離依據不會變；若核准時從未釘（沒用過設置），凍結後每次讀 SKU 最新版 | `ensure_pinned` |
| 匯出、LB CSV、LB 回寫 | **不依賴設置**：`export` 路由與 `lb_writeback_service` 沒有任何 layout／zone 引用；讀的是列上已存的距離值 | grep 驗證 |

資料表與鍵：

| 表 | 鍵／FK | 備註 |
|---|---|---|
| `sku_layout_versions` | PK `id`；`sku_id`→skus（CASCADE）；UNIQUE(`sku_id`,`version_no`)；UNIQUE(`id`,`sku_id`) | 不可變（trigger 擋 UPDATE，DELETE 只放行 pg_trigger_depth()>1 的 CASCADE，TRUNCATE 全擋） |
| `sku_zones` | `layout_version_id`→版本（CASCADE）；UNIQUE(版本,`dsx_zone_code`) | 不可變；INSERT 只能與版本同交易 |
| `sku_object_zones` | PK(`layout_version_id`,`vocab_item_id`)；複合 FK(`zone_id`,`layout_version_id`)→sku_zones | 可編輯 |
| `layout_sessions` | PK `session_id`；`sku_id`→skus；`base_version_id`；`created_by` | 24 小時清除 |
| `most_worksheets` | `layout_version_id`→版本（SET NULL）；`default_fixture_zone_id` | 釘版；服務層驗同 SKU |
| `wi_row_distance_suggestions` | `layout_version_id`→版本（SET NULL） | |
| `process_versions` | `sku_id`；`version_no`（`v{count+1}`，SKU 內）；`created_by`（員工編號，審計欄位，可 NULL）；與 `most_worksheets` 1:1 | 工時表版本＝`process_version` |

最大的變更點有三個：（1）設置的「歸屬鍵」從 `sku_id` 變成 `process_version_id`，同時拿掉「以 SKU 最新版為底、釘 SKU 最新版」兩條共用路徑；（2）另存新檔從「共用同一版」變成「複製一份或不帶」；（3）worksheet 的讀取與列表從全開變成依擁有者過濾（ADR-019 的決定被改），而且要在約 90 個以 `worksheet_id`／`sku_id` 為路徑參數的端點上一致生效。

## 決定

### D1 設置掛在工時表版本

- `sku_layout_versions` 加 `process_version_id`（FK `process_versions`，CASCADE；以 (`process_version_id`,`sku_id`) 複合 FK 保證與 `sku_id` 一致，需要 `process_versions` 上加 UNIQUE(`id`,`sku_id`)）。**保留 `sku_id`**：表名與既有查詢（改類別、候選合併、SKU 刪除 CASCADE）不用動；表名不改（ADR-011 加法演進，名稱帶 sku 是歷史包袱，記在這裡）。
- `version_no` 改為「同一個工時表版本內從 1 遞增」：UNIQUE(`process_version_id`,`version_no`) 取代 UNIQUE(`sku_id`,`version_no`)。遷移前就存在、沒有任何工時表用到的版本（孤兒）`process_version_id` 為 NULL，另用 partial unique 保 (`sku_id`,`version_no`)。
- `sku_zones`、`sku_object_zones` 的結構不動（本來就按 `layout_version_id`）；歸屬透過版本傳遞。
- `layout_sessions` 加 `process_version_id`（新 session 必填；舊 session 24 小時後自然清除）。
- `most_worksheets.layout_version_id` 保留為釘版，服務層驗證「該版本屬於這份工時表的 `process_version`」（取代「同 SKU」）。**擷取成功後自動釘到新版**（取代 ADR-041 §3.5 D6 的「改用新版並重算」；規則同現行 `repin`：補帶歸區、清距離建議、草稿判 `compute_stale`）。工時表仍可手動改釘自己名下的其他版本。
- 一個設置版本只屬於一份工時表，所以歸區只有一份工時表在改，ADR-043 的「同版本草稿共用歸區」不再需要。

### D2 全新工時表從 DSX 原始工作站開始

- 新建工時表（`POST /skus/{id}/worksheets`）與另存新版選 A，都沒有設置：`layout_version_id` 為 NULL，不自動帶、不自動開 DSX。
- 使用者到步驟 1 開 DSX（base＝NULL＝原始工作站）擺放，再按「擷取目前設置」。這是現行第一版流程，不變。
- 沒有設置時：距離回 `not_assigned`／`zone_not_synced`、檢查 `object_not_zoned`、步驟 3 顯示「先到步驟 1」，同現行 SKU 沒有任何版本時的行為。
- 步驟 1 與步驟 3 的說明文案改成「這份工時表」，並說明先到 DSX 擺放（可獨立於其他步驟先上線）。

### D3 另存新版時讓使用者選 A 或 B

- `POST /worksheets/{id}/clone` 加選填 `layout_mode`：
  - `fresh`（A）：從 DSX 預設重新開始。新工時表不帶設置、不帶物件歸區、不帶預設治具；列的距離狀態回到未算（實作時確認 `distance_status` 該置回的值，CHECK 只允許 `confirmed`／`manual`／`not_applicable` 或 NULL）。
  - `carry`（B，預設）：沿用上一版設置。**複製一份**成新工時表自己的設置版本（`version_no=1`，`base_version_id`＝來源版本；區域、作業員、`scene`、`scene_hash` 原樣複製；物件歸區與預設治具依區域編號一對一帶過去）。不是共用同一個版本，所以兩份工時表之後各改各的。來源工時表沒有設置時，B 等同 A。
  - 沒帶 `layout_mode`：視為 `carry`（對現行呼叫端的結果最接近，ADR-011 加法）。
- 「上一版」＝被另存的那份工時表的釘住版本。使用者選 B 後可再到 DSX 改：DSX session 的底是新工時表自己的版本，擷取成為它的第 2 版。
- 畫面：另存新版（工時表頁與 `NewCaseModal` 的「從最新版複製」）出現兩個選項與一句說明；預設選 B（待確認）。

### D4 擁有者與可見範圍

（依審查建議，Howard 授權，預設可改）

- **擁有者**＝建立該工時表版本的人。新增明確欄位 `process_versions.owner_employee_no`，由 `created_by` 回填；不拿 `created_by` 當存取依據（ADR-019 Option B 被否決的原因之一是挪用審計欄位）。另存新檔的擁有者是執行另存的人。
- **可見**：一般使用者（viewer、analyst）只看到、只能操作自己擁有的工時表版本與其設置；approver、admin 看到全部（核准需要）。寫入仍照現有角色（analyst 以上編輯、approver 核准、admin 退役），再加「必須是自己的」，approver／admin 例外。
- 沒有擁有者（舊資料 `created_by` 為 NULL）的工時表：只有 approver、admin 看得到；admin 可指派擁有者（一次性腳本，不做畫面）。
- **一個 guard 掛全部**（ADR-019 的教訓：只掛半套是假安全）：新增 `worksheet_access` 依賴，輸入使用者與工時表（或 `process_version_id`），套用到所有以 `worksheet_id` 為路徑參數的端點（讀、列、寫、匯出、LB 回寫、距離、歸區、草稿、前置圖，現況 91 處路徑參數出現在 10 個路由模組），以及 `GET /skus/{id}/worksheets`（過濾，不是 403）。無權限一律回 404，不洩漏存在性。加一個測試走訪路由表，任何帶 `{worksheet_id}` 的端點沒有宣告此依賴就失敗。
- **仍共用**：廠區、產品、SKU 清單；物件詞彙（`work_vocab_items`）、規則集、政策。廠區→使用者→產品的層級留到整合成一個平台時，本 ADR 不做。
- 版本號 `v{count+1}` 仍是 SKU 內全域遞增（使用者可能看到 v1、v4，中間是別人的）。

### D5 DSX session 的記錄與核對

- 開 session、擷取、關閉改走工時表路徑：`POST /worksheets/{id}/layout-sessions`、`POST /worksheets/{id}/layouts/capture`、`DELETE /worksheets/{id}/layout-sessions/{sid}`；版本清單 `GET /worksheets/{id}/layouts`。edit 要求工時表是草稿且屬於自己（approver、admin 例外）；view 可看自己可見的任何版本。
- `layout_sessions` 記 `process_version_id` 與 `created_by`。擷取與關閉核對：session 屬於這份工時表、**且 `created_by` 等於呼叫者**（現況沒有核對呼叫者）。對不上回 409 `LAYOUT_SESSION_EXPIRED`，不呼叫 DSX。每人 1 小時 10 個的上限不變。
- DSX 契約不改：MOST 仍只傳 `site_code`、`sku_code`、`mode`、`base`；DSX 不需要知道工時表。MOST 用 `session_id` 對回工時表。
- 擷取只鎖該工時表（`worksheet_context(lock=True)`），不再鎖 SKU。因為底永遠是自己的最新版，`based_on_latest` 恆為真，畫面的「底不是最新版」警告移除。回應欄位保留（ADR-011），值固定。
- 舊的 SKU 路徑（`/skus/{id}/layout-sessions`、`/skus/{id}/layouts/capture`、`DELETE …`）依 ADR-011 走廢止流程：保留一個 release，回 410 `LAYOUT_MOVED` 並指向新路徑（唯一消費者是同版部署的前端）。`GET /skus/{id}/layouts` 保留但只列呼叫者看得到的版本。`POST /worksheets/{id}/layout-version` 保留，只能選自己名下的版本。

### D6 距離計算、檢查與匯出如何找設置

- **唯一路徑**：工時表 → `ws.layout_version_id` → 區域與歸區。拿掉「未釘就用 SKU 最新版」的兩處回退（`ensure_pinned`、`row_checks`）：未釘＝沒有設置。順便讓 `GET` 端點不再有「第一次呼叫會釘版」的寫入副作用。
- 已核准版本：釘版不變（版本不可變）。核准時沒有設置的工時表，之後仍是沒有設置，不會因為別人的新設置而改變。
- 匯出、LB CSV、LB 回寫不依賴設置，不用改；只受 D4 的存取過濾影響。
- 改類別與候選合併仍用 `sku_id` 掃該 SKU 全部設置版本，行為不變；「已凍結工時表釘住的版本」判斷（`vocab.py` 227）不變。

### D7 既有資料遷移

migration（預計 `v2_0066`）；`ddm_accept` 現有 2 份設置、142 筆物件放區域（Howard 提供的數字，**本次未實讀 DB 驗證**，遷移前用唯讀 dry-run 腳本核對）。

1. 加欄位（nullable）；放寬不可變 trigger，只允許 `sku_layout_versions.process_version_id` 由 NULL 設為值一次（其他欄位與其他表照舊不可變），遷移後 trigger 仍擋其他 UPDATE。
2. 每個設置版本 L：找釘住 L 的工時表（`most_worksheets.layout_version_id = L`）。「最早釘住者」**直接取得 L**（`process_version_id` 設為它，id 不變，所以既有距離建議與釘版不動）。排序：凍結狀態（approved／retired）的工時表優先，其次 `created_at`，再次工時表 id，使已核准版本的釘版 id 與距離建議 FK 不變。其餘每份各複製一份 L（新 id，**同 `version_no`**，`base_version_id`＝L，`created_by` 保留原作者），區域、歸區、預設治具（只改指向來源版本區域者）、`wi_row_distance_suggestions.layout_version_id` 改指各自的複本；建議的 `endpoints` JSON 內的 `zone_id`、`layout_version_id` 依區域編號對照改寫成複本的。
   - 步驟 2 到 3 之間程式仍以 sku_id 找「最新版」：排序為 `version_no DESC, created_at ASC, id ASC`，同號時較早建立的原版勝出，遷移前後 `latest_version(sku)` 不變。NULL `process_version_id` 的舊 partial unique（`sku_id`,`version_no`）不受影響。
3. 沒有任何工時表釘住的版本：`process_version_id` 維持 NULL（孤兒），不刪（「能不刪就不刪」），只有 approver、admin 可見，不可選。
4. 未釘版的凍結工時表不回填，遷移報告列出筆數（它們原本讀「SKU 最新版」，之後是沒有設置；列上已存的距離值不變）。
5. `owner_employee_no` 由 `created_by` 回填；NULL 者維持 NULL，報告列出，Howard 指定擁有者後以腳本寫入。
6. 先 `make db-backup`；先在共用 DB 的複本跑完並比對：設置版本數、歸區筆數（總數不得變少）、每份釘版工時表的歸區與修改前一致。**回填後不可降級，請用備份還原**：downgrade 在有複本或 `process_version_id` 資料時拒絕。
7. 已知影響：複本工時表的 pending 草稿，計算輸入指紋（含釘版 id、區域 id）改變，會判 `compute_stale`；這是自動項目，確認時系統自動重算，不擋下。數量由遷移報告腳本（`scripts/adr047_layout_migration_report.py`）列出「預計變 stale 的 pending 草稿數」。
8. `owner_employee_no` 回填用 `NULLIF(btrim(created_by), '')`，空字串視為 NULL。

### D8 不做的事

- 不做廠區→使用者→產品的層級與跨廠區可見規則。
- 不做 SKU 與物件詞彙的使用者隔離（Howard：SKU 與詞彙仍共用）。
- 不改 DSX 契約、不自動開 DSX、不自動擷取。
- 不重新命名資料表、不刪既有設置版本。
- 不做擁有者轉移畫面（只有 admin 腳本）。
- 不處理候選物件（`candidate_sku_id`）按 SKU 共用造成的跨使用者影響（見風險 R3）。

## 待 Howard 確認

| # | 問題 | 本 ADR 暫定 |
|---|---|---|
| Q1 | 另存新版預設選 A 還是 B？ | B（沿用上一版，可再到 DSX 改）：多數新版是小改，重擺全部區域與歸區成本高 |
| Q2 | viewer（唯讀）要不要也只看自己的？viewer 沒有自己的工時表就看到空清單 | 暫依你的規則（一般使用者只看自己）。建議 viewer 改成可讀全部、不能寫，因為唯讀不會影響別人；但這會讓「別人看不到我的草稿」不成立，由你決定 |
| Q3 | 已核准／退役版本要不要對所有人唯讀可見？目前「從最新版複製開新版本」只能複製自己看得到的版本，別人核准的版本一般使用者複製不了 | 建議核准後（已核准、已退役）對所有已登入者唯讀可見並可另存新版，草稿才是私人的；暫依你的規則先不開放 |
| Q4 | 舊資料沒有擁有者（`created_by` 為 NULL）的工時表怎麼歸屬？ | 只有 approver、admin 看得到，請你列出要指派給誰 |
| Q5 | 版本號 `v{count+1}` 在 SKU 內全域遞增，使用者會看到 v1、v4（中間是別人的）。可以嗎？ | 可以：版本號唯一，且是 LB 匯出的版本識別 |
| Q6 | 擷取後自動釘到新版，取代「改用新版並重算」按鈕，可以嗎？ | 可以：設置屬於這份工時表，不會有「別人存了新版」的情形 |
| Q7 | 候選物件（新物件先以候選存在 SKU 下）合併與升格會改到同 SKU 其他人的草稿。這算不算「被其他使用者影響」？本 ADR 不處理 | 先不處理，驗收時看實際會不會碰到；需要時另開 ADR |
| Q8 | 選 A 時是否把列上已存的距離值清掉（回到未算）？ | 清掉，因為距離依據沒了；但保留人填的手動值（`manual`）待實作時確認 |

## 後果與風險

### 變更提案（實作時要補追記的 ADR）

| 被改的 ADR／文件 | 變更內容 | 要追記的程度 |
|---|---|---|
| ADR-041 §3.5〈修訂：SKU 設置版本制〉 | D2「以最新版為底」改為以該工時表自己的最新版；D5 版本號改為工時表內遞增；D6「釘 SKU 最新版」改為不釘、擷取後自動釘；D8「沿用：設置按 SKU」改為按工時表版本（座標原點、人的位置規則不變）；「另存新檔沿用同一版」改為 A／B；端點表；`layout_sessions` 欄位 | 在 §3.5 加一節追記並把被取代句子刪除線標註（比照該節既有做法） |
| ADR-043 〈不變的部分〉、D2 | 「歸區按 SKU 設置版本記、同版本草稿共用歸區」改為「按工時表版本記、每份工時表自己的」；預設治具帶法改為隨設置複製 | 追記一行並標註 |
| ADR-038 D5.1、P4 | 「一個 SKU 一個標準工作站」「不按工序版本」被取代 | 在 D5.1 加追記（ADR-038 自己記錄了當初否決按工序版本，這裡要明說被 ADR-047 推翻） |
| ADR-019 | Option A（讀取全開）改為擁有者過濾；Option B 否決的四點如何處理見下 | 追記 + 狀態改為「部分被 ADR-047 取代」；`rbac-spec.md` §4 同步 |
| `dsx-station-layout-contract.md` | 契約本身不變；只更新說明中「按 SKU」的敘述與 MOST 端的 session 對應 | 文字更新 |
| `docs/domains/spatial-distance.md`、`browser-acceptance-checklist.md`、`ADR-040`、`ADR-031` | 含「設置按 SKU」敘述 | 由 doc-sync 逐一確認 |

### 風險

- **R1 擁有者過濾做成半套（最高）**：ADR-019 否決 Option B 的四點：①軸錯誤→本 ADR 由 Howard 明確授權個人層級隔離並新增 `owner_employee_no`；②legacy NULL→D4 的 NULL 規則與回填；③讀比寫嚴→D4 寫入也要擁有者；④只掛一個端點→D4 單一 guard＋路由表走訪測試。實作要分步，但**過濾上線前不得只開部分端點**（步驟 5 一個 PR 全部掛上）。
- **R2 遷移**：不可變 trigger 要先放寬；複製區域需在同交易（INSERT trigger 比對交易時間）；複製後歸區筆數必須等於來源。dry-run 與複本驗證不可省。
- **R3 候選物件與詞彙的跨使用者耦合**：`vocab_candidate_service.draft_worksheet_ids(sku)` 與合併、升格會重寫同 SKU 所有草稿工時表，包含別人的。目前被 Howard 的「詞彙共用」涵蓋，但與「不被其他使用者影響」有落差（Q7）。
- **R4 B 複製增加資料量**：每份工時表一份區域、`scene`（≤1 MB）。可接受。
- **R5 approver 看全部**：approver 的列表會變長，分頁與篩選（依擁有者）可能需要；本 ADR 不做。
- **R6 路徑廢止**：舊 SKU 路徑回 410，若有 DSX 以外的呼叫者（腳本、e2e）要同步改；e2e `workspace-distance.spec.ts`、`workspace-drafts.spec.ts` 用到。
- **R7 版本號跳號**：見 Q5。

## 驗收

- 兩個使用者各自對同一 SKU 擷取設置，互不出現在對方的版本清單，也不觸發對方工時表的 `compute_stale`。
- 另存新版選 A：新工時表沒有設置與歸區；選 B：複本與來源內容相同（區域、歸區筆數一致），之後改複本不影響來源。
- 一般使用者用別人工時表的 UUID 呼叫任一 `{worksheet_id}` 端點都回 404；approver、admin 可讀。
- 共用 DB 複本遷移後：每份釘版工時表的歸區與遷移前一致；`python3 scripts/core_logic/run_all.py` 黃金值不變（本變更不動引擎）。

## 追記（2026-12-27，Q1–Q8 回覆，依審查建議，Howard 授權）

- Q1、Q2、Q3、Q4、Q5、Q6、Q8：採 ADR 所列建議（另存預設沿用上一版；viewer 可讀全部不能寫；已核准／退役版本對所有人可見可另存；舊工時表暫由核准者與管理者看得到；版本號 SKU 內遞增；擷取後自動釘到新版；選 A 時清掉自動算的距離、保留人工值）。
- Q7：Howard 回覆「算」（候選物件的合併與升格會影響他人草稿）。Howard 建議的做法是「每個 SKU 版本設定完 DSX 後，座標保留在該版本；要編輯時才把資料還原到 DSX」，這與本 ADR D1／D6 一致，不需另改。座標面已解決。
  詞彙面（合併、升格候選）仍是共用資料：**已知限制，本 ADR 不處理**，整合成一個平台、考慮廠區→使用者→產品時再議。
