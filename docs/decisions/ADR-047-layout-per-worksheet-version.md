# ADR-047：工作站設置改掛在工時表版本，每位使用者有自己的工作空間

## 狀態

🟢 **已實作**（2026-12-29 收尾；Howard 2026-12-27 核可方向，Q1–Q8 已於 2026-12-27 至 12-29 確認）。實作 PR：#113、#114、#115、#116、#118、#119（另有 ADR-048 的 #117、網址路由 #120），各步驟與和原決定的差異見文末〈實作結果總結〉。分期計畫見 [adr-047-implementation-plan.md](../roadmap/adr-047-implementation-plan.md)。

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

## 實作追記（2026-12-27，步驟 3a，依審查建議，Howard 授權）

步驟 3 的前半「找設置的方式」已實作；擷取與開 DSX session（3b）未動。

- **找法**：`layout_service` 新增 `list_versions_of_worksheet`、`latest_version_of_worksheet`（依 `process_version_id`）；`worksheet_layout` 的 `latest_version_id`／`is_latest` 改為該工時表版本自己的最新版（未釘版但有自己的版本時 `is_latest=false`，沒有任何版本時 `true`）。新端點 `GET /worksheets/{id}/layouts`（viewer 以上，比照 `GET /skus/{id}/layouts`）；後者保留，仍列整個 SKU。
- **不再釘版**：`ensure_pinned` 與 `row_checks.build_context` 拿掉「釘（或讀）SKU 最新版」的回退；GET 不寫 DB。未釘版（含已凍結）＝還沒有設置，距離為 `not_assigned`、歸區清單空、寫歸區回 409 `NO_LAYOUT`。已釘版的工時表不受影響。
- **`repin`**：驗證版本的 `process_version_id` 與該工時表相同；別份工時表的、別 SKU 的、`NULL` 的都回 404 `LAYOUT_NOT_FOUND`，`detail.reason`＝`other_worksheet_version`／`no_worksheet_version`（新例外 `LayoutNotInWorksheet`，是 `LayoutNotFound` 的子類）。`_version_of_sku` 仍給 `capture`／`open_session` 用（3b 才改）。
- **以 `sku_id` 掃設置版本的地方**（`zone_service`、`vocab_candidate_service.merge_into`／`split_for_kind`、`vocab.py` 改類別清區域）：實讀確認 `sku_object_zones` 主鍵含 `layout_version_id`，這些路徑都按設置版本逐筆處理，不跨版本加總，同物件在多版本有歸區不會重複計算或誤判衝突，**未改程式**，只改了 `zone_service` 的註解。`frozen_layouts` 只收凍結工時表釘住的版本，未釘版的凍結工時表不佔用任何版本。
- **已知的過渡狀態（3b 會解）**：`capture` 仍是 SKU 範圍，擷取出的版本 `process_version_id` 為 `NULL`、不自動釘，所以步驟 3a 到 3b 之間，在 UI 擷取後該工時表仍看不到設置。3a 與 3b 要一起上線。
- **前端**：步驟 1 的版本清單與「步驟 1 已完成」判斷改讀 `GET /worksheets/{id}/layouts`（原讀 SKU 清單）；「還沒有工作站設置」文案本來就有，`layout: null` 的形狀沒變。
- **測試**：改動的既有斷言與新增測試見本步驟提交；核心邏輯黃金值不受影響。

## 實作追記（2026-12-27，步驟 3b，依審查建議，Howard 授權）

步驟 3 的後半「擷取與開 DSX session」已實作（D1、D2、D5）；3a 與 3b 要一起上線。

- **端點**：`POST /worksheets/{id}/layout-sessions`、`DELETE /worksheets/{id}/layout-sessions/{sid}`、`POST /worksheets/{id}/layouts/capture`（analyst；view 只要 viewer）。舊的 `/skus/{id}/layout-sessions…`、`/skus/{id}/layouts/capture` 依 D5 走 ADR-011 廢止：標 deprecated、回 410 `LAYOUT_MOVED`（新增 `GoneError`、`ErrorCode.LAYOUT_MOVED`，`detail.use` 指向新路徑），保留一個 release。前端 `useLayoutMutations(ws)` 已改用新路徑，`LayoutBlock` 不再需要 `sku`。
- **底**：edit 的底＝該工時表自己釘的版本（或指定的、屬於這份工時表的版本）；沒釘版一律 DSX 原始工作站（`base.type=original`），不再以 SKU 最新版為底（D2）。edit 與擷取限草稿版本（凍結 409 `CONFLICT`，不呼叫 DSX；擷取在等 DSX 之後會再核對一次狀態）；view 需指定自己名下的版本。
- **session 核對（D5）**：`layout_sessions` 寫 `process_version_id` 與 `created_by`；擷取與關閉都要 `process_version_id` 相符且 `created_by` 等於呼叫者，否則 409 `LAYOUT_SESSION_EXPIRED`，不呼叫 DSX。3b 之前開的 session（`process_version_id` 為 NULL）同樣不被接受。**approver／admin 以他人身分開或操作 session 的例外沒有實作**（D4 的擁有者欄位與 `worksheet_access` 在步驟 5；現在一律只認開的人，是較安全的最小版本）。
- **擷取**：新版 `process_version_id`＝該工時表版本，`version_no` 在該工時表版本內遞增（partial unique `uq_sku_layout_versions_pv_version`）；只鎖工時表；底用 session 記的 `base_version_id`；與「該工時表自己的最新版」比對決定 `unchanged`（內容沒變時仍改釘到該最新版）；成功後自動釘到新版，抽出 `_pin`，`repin` 與擷取共用（補帶歸區只補新版沒有的、清距離建議、預設治具依區域編號）。~~`carried_assignments`／`dropped_assignments` 在釘的就是最新版時不重複計數。~~ 改為不相加（見下方追記）。~~`based_on_latest` 恆為真。~~ 已於審查修正恢復（見下方追記）。
- **前端**：擷取成功訊息改為「已存成第 N 版（…），這份工時表已改用這一版」；移除 `notLatestBase`、`newer`、`useLatest` 三個文案與「改用最新版並重新計算」提示（手動改釘自己名下版本的清單保留）。
- **測試**：`tests/integration/test_layouts.py` 全部改走工時表路徑；新增兩份工時表各自擷取、自動釘版、原始工作站／自己 scene 為底、session 核對（別份工時表、別人、舊 session）、凍結拒絕、410 舊路徑等；`workspace-distance.spec.ts` 的 fake 後端改走新路徑並在擷取時自動釘版。

## 實作追記（2026-12-28，步驟 3a／3b 審查修正，依審查建議，Howard 授權）

- **核准競態（資安）**：`worksheet_context(lock=True)` 鎖住工時表後以 `populate_existing` 重讀 `ProcessVersion`（`expire_on_commit=False` 下 identity map 會留舊物件）。擷取等 DSX 期間若工時表被核准，鎖內重驗得 409 `CONFLICT`，不建版、不改釘、不清距離建議。edit session 開啟在 DSX 回來後也在鎖內重驗草稿，凍結的關掉剛開的 DSX session 並回 409。
- **clone 現況**：另存新檔的草稿工時表在步驟 4 前仍沿用來源工時表版本釘的設置版本（其 `process_version_id` 是來源的）。因此工時表「自己釘的版本」一律用 `get_version` 讀（開 session 的預設底、view 還原、`repin` 到已釘的同一版），不驗 `process_version_id`；只有使用者指定的別版（含 `repin` 改釘）才驗屬於本工時表版本。擷取的新版仍落在本工時表版本，成功後釘到自己的新版。已釘版但該版 `process_version_id` 為 NULL 的工時表，預設底同樣可用（migration 0066 對已釘版者必回填，ddm_accept 驗證為 0 個 NULL）。
- **`based_on_latest` 恢復**：所用底版本（session 記的 `base_version_id`）是否等於該工時表自己的最新版；`unchanged` 分支也帶。
- **計數與 `repinned`**：`carried`／`dropped` 有最新版時只報第一次從最新版帶入的，沒有最新版（例如 clone 沿用來源釘版）時報釘版補帶的，不相加。`CaptureOut.repinned`（bool，加法）＝內容沒變但改釘到該版，前端訊息區分「內容沒變，已改用這一版」。
- **錯誤形狀**：`LayoutNotInWorksheet` 對外與不存在同一回應（404 `LAYOUT_NOT_FOUND`，固定訊息，不帶 reason 與版本 id），原因只寫 log。擷取先核對 session（`LAYOUT_SESSION_EXPIRED`）再檢查草稿。
- **410 舊路徑**：三個舊 SKU 路徑不收 body、路徑參數不驗格式，只查 `require_role("analyst")`，之後一律 410；`GoneError` handler 沒給 code 時用 `LAYOUT_MOVED`。
- **後續清理項**：`ensure_pinned(session, ws, pv)` 的 `session` 參數已不使用（呼叫端空傳），步驟 4 或之後一併移除。

## 實作追記（2026-12-28，步驟 4，依審查建議，Howard 授權）

另存新版 A／B（D3、D7、Q1、Q8）已實作。

- **API**：`POST /worksheets/{id}/clone` 收選填 body `{"layout_mode": "carry" | "fresh"}`；沒帶 body 或沒帶欄位＝`carry`，其他值 422。回應加法新增 `layout_mode`（實際結果：來源沒有設置時 `carry` 回 `fresh`）。`GET /skus/{id}/worksheets` 每筆加 `has_layout`（bool），前端靠它決定要不要顯示 A／B 單選。
- **carry**：`layout_service.copy_version_for_clone` 把來源釘的版本複製成新工時表版本自己的一份（`process_version_id`＝新版本、`version_no=1`、`base_version_id`＝來源版本；區域、歸區、作業員、`scene`、`scene_hash` 原樣；`created_at` 用 `NOW()`，與版本同交易，同 v2_0066 回填）。預設治具依區域編號（且同類別）帶到複本。距離建議不複製（維持原 clone 行為，由計算重產生）；列的 `distance_status` 全部保留。
- **fresh**：不釘版、不複製設置與歸區、預設治具清空；列的 `distance_status` 只把 `confirmed`（系統算出、人確認）改回未算（NULL），`manual`、`not_applicable`（人填或人判斷，與設置無關）保留（Q8）。列上的距離數值（cycle 槽位）不改。
- **兩種模式共通**：新版本的 `owner_employee_no`＝另存的人（D4）；已核准、已退役的來源都可另存。
- **畫面**：`NewCaseModal` 的「從最新版複製」（目前唯一的另存入口）加兩個單選，預設沿用上一版；來源沒有設置時不顯示單選，只顯示「來源還沒有工作站設置，新版也需要到 DSX 擺放」。
- **對步驟 3 的影響**：clone 後的草稿釘在自己的複本，DSX 底、`layouts` 清單、擷取（接在複本之後成第 2 版）都按「自己的版本」走；步驟 3 測試中「clone 沿用來源釘版」的斷言已改。
- **Q8 追記（審查後）**：fresh 只把列的 `distance_status` 的 `confirmed` 改回 NULL，**cycle 槽位上的距離數值（`a0`／`a3`／`m3` 等 `distance_cm`、`reach_cm`）原樣留著**，這是殘留值：它是舊設置算出來的，新設置下需要重算（算距離後由使用者再確認）。`manual`、`not_applicable` 是人填或人判斷，與設置無關，刻意保留。測試鎖住「數值不變、狀態為 NULL」。
- **審查修正**：`copy_version_for_clone` 收 `new_pv_id`（呼叫前新版本須已 flush），來源版本不存在拋 `LayoutNotFound`（clone 回 404 `LAYOUT_NOT_FOUND`，不回 500）。複製的欄位清單是常數（`_CLONE_*_COLS`），測試比對三張表的欄位，新增欄位漏複製會失敗。`created_by` 沿用來源擷取者，版本擁有者是另存的人。治具區類別對不上的分支在複製時不會發生（類別原樣複製），只有傳入別的版本的區域才得 None，測試以直接呼叫覆蓋。clone 回應有 `WorksheetCloneOut`（加法）。`NewCaseModal` 換 SKU 或產線時單選回到沿用，來源沒有設置時一律送 carry。
- **未做**：「`ensure_pinned` 的 `session` 參數移除」清理項仍留待後續（呼叫端多，與本步驟無關）。

## 實作追記（2026-12-28，步驟 5b，依審查建議，Howard 授權）

擁有者與可見範圍（D4）已實作；規則由 Howard 2026-12-28 確認，與 D4 原文的差異以本節為準。

- **規則**（真值表在 `auth/worksheet_access.py` 的 `can_access`，unit 測試逐格鎖住）：admin、approver 全部可見；已核准、已退役人人可讀（含擁有者 NULL）、可另存新版；草稿只有擁有者（analyst）看得到（viewer 的 Q2 已於 2026-12-29 改判，見下方追記）；擁有者 NULL 的草稿只有 approver、admin。與 D4 原文不同處：核准後人人可讀（Q3）。
- **擁有者寫入**：`POST /skus/{id}/worksheets` 寫建立者、`clone` 寫執行者（步驟 4 已做）。不做轉讓；`scripts/assign_worksheet_owner.py`（預設 dry-run）給 admin 處理 NULL 擁有者的舊資料。背景工作由使用者請求啟動、直接呼叫服務層，不經 HTTP 守門，不需系統帳號。
- **守門**：`worksheet_access` 依賴（輸入 `CurrentUser` 與路徑參數），放在路由裝飾器的 `dependencies=[...]`，所以先於端點參數與 `require_role` 解析：非擁有者對需要 approver 的端點也是 404（不是 403）。無權與不存在同一個 404（`worksheet 不存在：{id}`、`resource=worksheet`）。
- **掛了幾個端點**（路由表走訪的實數；ADR 原文「91 處」是文字出現次數，不是端點數）：路徑帶 `{worksheet_id}` 共 49 個（wi_draft 11、worksheet 8、export 7、layout 6、lb_writeback 5、zone 4、distance 3、precedence 3、motion_module 1、vocab 1）；其他路徑參數 15 個：`/wi-rows/{wi_row_id}/context` 3、`/worksheet-drafts/{draft_id}` 2、`/imports/{import_id}…` 8（含 5 個 parse-jobs）、`/nl-drafts/{run_id}/reviews` 2。
- **間接存取的處理**：`wi_row_id`、`draft_id` 解到所屬工時表再套規則；匯入批次（含原始 Excel）是個人暫存，只有上傳者與 approver、admin 可用，且綁了工時表時工時表也要看得到；`run_id` 綁工時表者跟工時表、綁匯入者跟匯入、都沒綁的互動式解析只有建立者與 approver、admin（審查修正，見下節）。body／query 帶 id 的在處理函式內檢查：`POST /imports/upload?worksheet_id`、`POST /imports/{id}/submit`（body）、`POST /worksheets/nl-draft`（body，帶了就要看得到，不存在也是 404）、`POST /dsx/a3-distance`（body `wi_row_id`）。
- **清單與衍生資料**：`GET /skus/{id}/worksheets` 與 `GET /cases` 只含看得到的版本（案件的代表版、`version_count`、`versions[]` 都以可見者為準）；`GET /worksheets/{id}/versions` 不列同 SKU 別人的草稿；`GET /skus/{id}/worksheets`、`/cases` 加法欄位 `owner_employee_no`。
- **設置版本明細**：`GET /layouts/{layout_id}` 原先刻意不守（理由：清單共用），審查後改為照所屬工時表過濾，見下節「審查修正」。詞彙、產品、SKU 清單、`/search`（只索引動作模組）照舊。
- **路由表走訪測試**：`tests/unit/test_worksheet_access_routes.py`（帶工時表相關路徑參數卻沒有守門即失敗；守門必須排在 `require_role` 之前；白名單要理由）。整合測試 `tests/integration/test_worksheet_access.py` 由同一份路由表產生：非擁有者 analyst 對每個端點全部 404、錯誤信封一致，且與不存在的 id 回應只差 id。
- **既有測試**：用不同角色操作 admin 建的資料、原本預期 403 的測試，因守門先於角色門檻而改了前置（改成擁有者、改用 approver，或預期 404）：`test_import`（2）、`test_layouts`（3）、`test_lb_writeback_endpoints`、`test_nl_draft_ai_route`（2）、`test_parse_jobs_api`、`test_wi_drafts`（編輯區共用改為「擁有者與 approver／admin」）、`test_wi_drafts_parsed`（2）、`test_worksheet`（2）。測試 builder 直接建的版本預設擁有者＝建立者（`tests/conftest.py`，`owner_backfill` fixture 可關）。
- **前端**：工時表讀取 404 顯示「找不到這份工時表，可能已被移除或你沒有權限」（不分辨不存在與無權）；approver 以上的案件清單加「擁有者」。
- **已知限制**：新案流程的「下一版號」前端以可見清單估算，可能小於後端實際版號（後端為準）；viewer 讀草稿一事已於 2026-12-29 收斂（見追記）。
- **已知限制（Q7，Howard 2026-12-29 決定詞彙維持共用）**：SKU 層候選詞彙共用；候選名稱可能呈現他人草稿用語；合併、改類別會改到同 SKU 他人草稿。不改程式，整合平台、考慮廠區→使用者→產品時再議。

## 實作追記（2026-12-29，步驟 5b 三份審查修正，依審查建議，Howard 授權）

- **S1 編輯區草稿不隨核准公開**：工時表核准或退役後，其他 analyst 原本仍讀得到「編輯區未確認草稿」。新規則 `can_see_drafts(user, owner)`＝擁有者或 approver／admin，與工時表狀態無關。`GET /worksheets/{id}/drafts`、`drafts/objects`、`candidate-vocab` 對其他人回空（不是 404，讓唯讀檢視已核准工時表的畫面不壞；前端只對 analyst 以上呼叫這些端點，錯誤或空都已容忍）；`GET /work-rows` 只回已寫入的列（`summary.unconfirmed／pending／blocked_rows` 隨之為 0）；`rows/{row_id}/events` 對草稿列回 404、已寫入的列照舊；`PATCH／DELETE /worksheet-drafts/{id}` 對其他人 404（`draft_access`）；`GET /cases` 的 `open_draft_count` 對其他人為 0。clone、讀工時表、匯出不受影響。
- **S2 設置版本**：`GET /layouts/{layout_id}` 以 `process_version_id` 反查所屬工時表版本，過 `can_access`，無權＝404 `LAYOUT_NOT_FOUND`（與不存在同形）；`GET /skus/{id}/layouts` 用 `visibility_clause` 過濾。`process_version_id` 為 NULL 的孤兒維持公開。前端只用 `/worksheets/{id}/layouts`，不受影響。走訪測試的白名單改寫理由，並把兩個端點列入 `INLINE_GUARDED`。
- **S3 候選詞彙**：維持共用（Q7，已知限制）：SKU 層候選詞彙共用；候選名稱可能呈現他人草稿用語；合併、改類別會改到同 SKU 他人草稿。
- **S4 `/search`**：`VALID_TYPES` 縮成實際有索引的 `{motion_module}`（`vocab` 沒有索引、`wi_row`／`worksheet` 也沒有）；`tests/unit/test_search_valid_types.py` 掃描 `INSERT INTO search_documents` 的 `doc_type` 並與 `VALID_TYPES` 對照。
- **程式品質**：可見範圍規則（`can_access`、`can_see_drafts`、`visibility_clause`、`find_worksheet_access`、`import_visible`、`worksheet_not_found`）移到不依賴 FastAPI 的 `services/v2/access_rules.py`，`auth/worksheet_access.py` 只留 FastAPI 依賴；`cases_service`、`catalog_service`、`worksheet_service.list_versions`、`layout_service.list_versions` 的 `viewer` 改為 keyword-only 必填 `CurrentUser`，不過濾的內部呼叫（核准、退役）走 `_version_info_unfiltered`；`require_role` 內層函式標記 `__role_guard__`，走訪測試改查標記並斷言命中數；走訪測試加掃 query／body 欄位名含 worksheet、wi_row、import 的端點；路由層手寫的工時表 404 一律用 `worksheet_not_found`；`assign_worksheet_owner.py` 拒絕指派給 viewer；沒綁工時表也沒綁匯入的 AI 解析紀錄（`AiParseRun.created_by` 是建立者員編，欄位必填）只有建立者與 approver／admin；`add_blank_import_drafts` 改照 `import_visible`，別人的匯入批次視同不存在。

## 追記（2026-12-29，Q2 改判，依審查建議，Howard 授權）

Q2 改判：**viewer 不再讀別人的草稿**，與 analyst 同規則。草稿工時表：admin／approver 全部；analyst、viewer 只有自己擁有的；擁有者 NULL 只有 approver／admin；已核准／已退役人人可讀。viewer 實際上不會擁有草稿（擁有者至少 analyst），等於只看得到已核准／已退役。別人的草稿對 viewer 所有端點一律 404（同不存在），清單（`/skus/{id}/worksheets`、`/cases`）不含草稿。修改處：`services/v2/access_rules.py` 的 `can_access`、`visibility_clause`。上文「viewer 可讀全部草稿」的敘述以本追記為準。

## 追記（2026-12-29，盲測 UX 修正，依審查建議，Howard 授權）

- **核准空工時表**：`assert_publishable` 先直接數 `wi_rows`，0 列回 409 `WORKSHEET_EMPTY`，先於所有 Level／前置圖錯誤（空表留著舊的失敗 run 也先回這個碼）；不用 `load_level_rows` 判斷，因 explicit 模式（ADR-046）它恆為空。
- **步驟 6 核准鈕**：停用條件只留後端也會擋的（沒有動作、有列沒標距離、有未存檔修改）；編輯區未寫入的列只顯示提示（ADR-038 I2，草稿不進核准流程，後端不擋）。「沒有動作」以伺服器讀回的列數判斷，資料載入完才判斷。
- **另存新檔權限**：rbac-spec 改為 analyst 以上，與 `clone` 路由一致。另存後前端明確回到新版的步驟 1。

## 實作結果總結（2026-12-29，收尾，依審查建議，Howard 授權）

### 各步驟與 PR

| 步驟 | 內容 | PR（合併日） |
|---|---|---|
| 1 | 步驟 1、3 說明文案（先到 DSX 擺放） | #113（2026-12-27） |
| 2 | 資料與遷移 `v2_0066`（`process_version_id`、`owner_employee_no`、複製回填） | #114（2026-12-27） |
| 3（3a＋3b） | 設置改以工時表版本找；擷取、DSX session 改走工時表路徑並自動釘版 | #115（2026-12-28） |
| 4 | 另存新版 A／B（`layout_mode`） | #116（2026-12-28） |
| 5 | 5a 簡易登入＝ADR-048 #117（2026-12-28）；5b 擁有者與可見範圍 | #118（2026-12-29） |
| 6 | DSX session 記錄者與核對、起始用原始工作站：**已併入步驟 3b**（計畫中的獨立步驟 6 不存在） | #115 |
| 7 | 驗收與文件；盲測第三輪修正（viewer 可見範圍、UX） | #119（2026-12-29）；本收尾文件 |
| 另 | 網址路由（工時表與步驟反映在網址） | #120（2026-12-29） |

### 與原決定的差異

1. **複本同版本號**（D7）：遷移時複製出的設置版本沿用來源的 `version_no`，`base_version_id` 指向來源；「最新版」排序為 `version_no DESC, created_at ASC, id ASC`。
2. **viewer 可見範圍**（D4、Q2）：D4 原文「viewer 與 analyst 只看自己的」，Q2 一度改為「viewer 可讀全部」，最終（2026-12-29，盲測第三輪）改判為 **viewer 只看自己擁有的與已核准／已退役的**；viewer 實際上不擁有草稿，等於只看已核准與已退役。已核准、已退役人人可讀並可另存新版（Q3）。
3. **另存新版 clone 的 carry／fresh**（D3）：預設 `carry`（Q1）；`carry` 複製一份自己的設置，距離建議不複製；`fresh` 只把列的 `distance_status` 的 `confirmed` 改回未算，`manual`、`not_applicable` 保留，**cycle 槽位上的距離數值原樣留著（殘留值，需重算）**（Q8）。
4. **候選詞彙共用為已知限制**（Q7、D8）：詞彙面（候選名稱、合併、改類別）維持 SKU 層共用，可能影響同 SKU 他人草稿；座標面已隔離。整合平台、考慮廠區→使用者→產品時再議。
5. **前端預警**：工時表讀取 404 顯示「找不到這份工時表，可能已被移除或你沒有權限」；擷取成功訊息改為「已存成第 N 版…，這份工時表已改用這一版」；移除 `notLatestBase`、`newer`、`useLatest` 三個文案；`NewCaseModal` 來源沒有設置時不顯示 A／B 單選，只提示需到 DSX 擺放。
6. **步驟 6 已合併到步驟 3b**：D5 的 session 核對（`process_version_id`、`created_by`）與原始工作站為底，在 #115 一起上線；approver／admin 以他人身分操作 session 的例外**沒有實作**（只認開的人）。
7. **其他與原文不同**：擁有者 NULL 與已核准規則以〈步驟 5b〉追記為準；路由表走訪的守門端點為 49 個帶 `{worksheet_id}` 路徑、另有 15 個其他路徑參數（ADR 原文「91 處」是文字出現次數）；舊 SKU 路徑回 410 `LAYOUT_MOVED`，保留一個 release 後可移除（待排）。

### 未做與後續

- `ensure_pinned(session, ws, pv)` 的 `session` 參數清理。
- 410 舊路徑的移除時間。
- 詞彙共用的跨使用者影響（Q7，已知限制）。
- approver 清單的分頁與依擁有者篩選（R5）。

