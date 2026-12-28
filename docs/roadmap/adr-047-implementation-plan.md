# ADR-047 實作計畫：工作站設置掛在工時表版本、每位使用者有自己的工作空間

**文件類型：** Roadmap／執行分期（非規則權威；規則見 [ADR-047](../decisions/ADR-047-layout-per-worksheet-version.md)）
**建立日期：** 2026-12-27
**狀態：** ⏳ 草稿，未排程。ADR-047 的方向已核可（Howard 2026-12-27），但〈待 Howard 確認〉Q1–Q8 未回覆前，步驟 4、5 的預設值（A／B 預設、viewer 可見、核准後可見）可能要改；本計畫只做規劃，沒有改程式、沒有跑 migration。
**程式基準：** 分支 `docs/adr-047-layout-per-version`；最新 migration 為 `v2_0065`，新 migration 預計 `v2_0066`。行號會位移。

**大小定義：** S ≈ 半天到 1 天；M ≈ 2–4 天；L ≈ 1 週以上。全部是讀碼推論，沒有開分支試做。
**每步一個 PR。** 相依標記：「←」後面是要先完成的步驟。每個 PR 都要跑 `docs/agent-team/checkpoint.md` 的品質關卡；有 migration 的步驟另加 code-reviewer 與 security 審查。
**測試分開跑：** unit 與 integration 不要同一次執行（同名 `test_search.py`）。

## 順序總覽

| 步驟 | 內容 | 大小 | 相依 |
|---|---|---|---|
| 1 | 步驟 1、3 說明文案 | S | 無（可先上） |
| 2 | 資料與遷移 | M | 無（可與 1 並行） |
| 3 | 設置改以工時表版本找（後端） | L | ← 2 |
| 4 | 另存新版 A／B（API 與畫面） | M | ← 3 |
| 5 | 擁有者與可見範圍 | L | ← 2（與 3、4 可並行；上線順序見下） |
| 6 | DSX 相關（session 記錄者、起始用原始工作站） | M | ← 3 |
| 7 | 測試與驗收 | M | ← 全部 |

合計約 4 週一人（S＝1 天、M＝3 天、L＝6 天：1＋3＋6＋3＋6＋3＋3＝25 個工作天）。上線順序建議 1 → 2 → 3 → 6 → 4 → 5：5 的過濾會讓畫面行為大變，放最後並一次掛完；3 之前不得上 4（沒有「自己的設置」就沒有 A／B）。

## 步驟 1：步驟 1、3 說明文案（S）

- **內容**：步驟 1 的 `workbench.station.hint` 與 `workbench.distance.layout.hint`、`none`、`title`（現為「此 SKU」）改成「這份工時表」；加一句「第一次請先到 DSX 擺放區域與物件，再按『擷取目前設置』」。步驟 3 的 `workbench.station.needLayout`（「這個 SKU 還沒有工作站設置」）改為「這份工時表還沒有工作站設置，先到步驟 1 到 DSX 擺放再擷取」。zh-TW、en 兩份對稱（ADR-032）。
- **相依**：無。文案先說「這份工時表」，在步驟 3 完成前語意仍是 SKU 層級；若要先上，文案只加「先到 DSX 擺放」，不改「此 SKU」。
- **測試**：i18n 對稱檢查（前端 typecheck／既有鍵對稱測試）；e2e 若有斷言文字則更新。
- **風險**：低。文案超前於行為（寫「這份工時表」但仍共用）會誤導，所以順序見相依。

## 步驟 2：資料與遷移（M）

- **內容**（migration `v2_0066`）：
  - `process_versions`：加 `owner_employee_no`（nullable，由 `created_by` 回填）、UNIQUE(`id`,`sku_id`)。
  - `sku_layout_versions`：加 `process_version_id`（nullable，複合 FK）；以 partial unique 取代 UNIQUE(`sku_id`,`version_no`)（有 `process_version_id` 者用 (`process_version_id`,`version_no`)，NULL 者維持 (`sku_id`,`version_no`)）。
  - `layout_sessions`：加 `process_version_id`（nullable）。
  - 放寬 `layout_rows_immutable` trigger：只允許 `sku_layout_versions.process_version_id` NULL→值一次。
  - 回填（ADR-047 D7）：最早釘住的工時表取得原版本，其餘複製（區域、歸區、預設治具、距離建議改指複本）。
  - dry-run 腳本 `scripts/`（唯讀）：列出版本數、每版釘住的工時表數、歸區筆數、未釘版凍結工時表筆數、`created_by` 為 NULL 筆數。
  - 同步更新 `models/v2/layout.py`、`worksheet.py`、`schemas`。
- **相依**：無。
- **測試**：integration：遷移前後歸區總數相等、每份釘版工時表的 (區域編號→歸區物件) 與遷移前相同；多份工時表共用一版時各得一份；downgrade 有資料時拒絕；trigger 仍擋其他 UPDATE。unit：回填的分組邏輯（若抽成純函式）。
- **風險**：高。不可變 trigger、INSERT trigger 要求與版本同交易（複製區域時 `created_at` 要用 `NOW()` 且與版本同交易）。上線前：`make db-backup`；先在共用 DB 複本跑。`ddm_accept` 的 2 份設置、142 筆歸區（Howard 提供）要與 dry-run 輸出核對。

## 步驟 3：設置改以工時表版本找（後端）（L）

- **內容**：
  - `layout_service.capture`：參數由 `sku_id` 改為工時表；`version_no` 取該工時表內最大值＋1；只鎖工時表；底用 session 記的 `base_version_id`；成功後自動釘到新版（重用 `repin` 的補帶、清距離建議）；`based_on_latest` 固定為真。
  - `ensure_pinned`：拿掉 SKU 最新版回退與 GET 釘版的寫入；`row_checks.py` 224–229 同。
  - `worksheet_layout`：`latest_version_id`／`is_latest` 改為「該工時表的最新版」。
  - `list_versions`、`latest_version`：依工時表。
  - `repin`、`_version_of_sku`：驗證版本屬於同一工時表。
  - `zone_service`：「同版本草稿共用」的假設移除；PUT 仍只限草稿。
  - 新端點 `GET /worksheets/{id}/layouts`；`GET /skus/{id}/layouts` 暫保留（後續由步驟 5 過濾）。
- **相依**：← 步驟 2。
- **測試**：unit：capture 版本號、自動釘版、未釘時不回退；integration：同 SKU 兩份工時表各自擷取互不出現、距離計算只用自己的設置、凍結且未釘版的工時表距離為「沒有設置」、核准版本的釘版不因他人擷取而變。既有 `test_layout*`、`test_zone*`、`test_distance*` 要改的斷言逐一列出。核心邏輯 `scripts/core_logic/run_all.py` 不應受影響，仍要跑。
- **風險**：中高。行為改變點多（含 GET 不再釘版）；`vocab_candidate_service` 與 `vocab.py` 仍以 `sku_id` 掃設置版本，要確認複本不會讓歸區衝突判斷重複計算（同物件在多個版本都有歸區是正常的）。

## 步驟 4：另存新版 A／B 選擇（M）

- **內容**：
  - `POST /worksheets/{id}/clone` 加 `layout_mode`（`carry` 預設／`fresh`）；`clone_worksheet` 依選擇複製設置版本（`base_version_id`＝來源）或不帶；A 時清列的距離狀態、預設治具（依 Q8）。
  - 前端：`NewCaseModal`（「從最新版複製」）與工時表頁另存新檔的對話框加 A／B 單選與一句說明；`features/catalog/api.ts` 的 `useCloneWorksheet` 帶參數；zh-TW、en。
  - OpenAPI／`api.d.ts` 重新產生。
- **相依**：← 步驟 3。
- **測試**：integration：B 複本的區域、作業員、`scene_hash`、歸區筆數與來源相同，改複本歸區不影響來源；A 沒有設置、沒有歸區；來源無設置時 B＝A；沒帶 `layout_mode` 等同 B。e2e：另存新版兩條路徑。前端 typecheck、build。
- **風險**：中。A 清距離狀態時不得動到人填的值（待 Q8 回覆）；`distance_status` 的 CHECK 值域。預設值（Q1）若 Howard 改為 A，只改預設與文案。

## 步驟 5：擁有者與可見範圍（L）

- **內容**：
  - `worksheet_access` guard（輸入：使用者、工時表或 `process_version_id`）；規則：approver、admin 通過；其餘須 `owner_employee_no` 等於自己；NULL 擁有者只有 approver、admin；無權回 404。
  - 掛到所有以 `worksheet_id` 為路徑參數的端點（distance、export、layout、lb_writeback、motion_module、precedence、vocab、wi_draft、worksheet、zone 共 10 個模組，約 91 處路徑參數出現；實作時以路由表產生清單）與 `POST /skus/{id}/worksheets`、`GET /skus/{id}/worksheets`（過濾）。
  - `create_worksheet`、`clone_worksheet` 寫 `owner_employee_no`。
  - 路由表走訪測試：任何帶 `{worksheet_id}` 的端點沒有此依賴即失敗（白名單需附理由）。
  - 前端：清單、「新案」流程處理 404 與空清單；approver 清單顯示擁有者欄。
  - 補追記 ADR-019、`rbac-spec.md` §4、移除程式碼註解中「worksheet UUID 非機密、讀取刻意全開」並改述。
  - admin 指派擁有者腳本（`scripts/`）。
- **相依**：← 步驟 2。可與 3、4 並行開發，但**過濾一次全部上線**（不得分批）。
- **進度（2026-12-28）**：5b（擁有者、可見範圍、守門、路由表走訪測試、指派腳本、前端 404 與擁有者欄）已實作，見 ADR-047〈實作追記（步驟 5b）〉；規則依 Howard 2026-12-28 確認（Q2：viewer 可讀全部有擁有者的草稿；Q3：核准後人人可讀）。
- **測試**：integration：一般使用者對別人工時表的每個端點（用路由表產生）都回 404；approver、admin 可讀可核准；viewer 規則依 Q2；NULL 擁有者；另存新檔的擁有者是執行者；列表只含自己的。unit：guard 邏輯表。security reviewer 審查（ADR-019 的假安全教訓）。
- **風險**：高。漏掛一個端點即是洞；`export`／`lb_writeback` 等批次或背景呼叫不帶使用者時要定義（系統帳號通過）。Q2、Q3 回覆會改規則。

## 步驟 6：DSX 相關（M）

- **內容**：
  - `layout_sessions` 寫 `process_version_id`；新端點 `POST /worksheets/{id}/layout-sessions`、`DELETE …`、`POST /worksheets/{id}/layouts/capture`；擷取與關閉核對 session 屬於該工時表且 `created_by` 等於呼叫者。
  - 起始：工時表沒有設置時 edit 以原始工作站（`scene=None`）開；有設置以自己的最新版為底。
  - 舊 SKU 路徑依 ADR-011 回 410 `LAYOUT_MOVED`，一個 release 後移除。
  - 前端 `LayoutBlock`、`distance/api.ts`、`useLayoutMutations` 改用工時表路徑；移除 `notLatestBase`、`newer`、`useLatest` 相關畫面（或保留手動改選自己名下版本）。
  - 假 DSX（`scripts/dsx_dummy_server.py`）不用改（契約不變）；`dsx-station-layout-contract.md` 更新文字。
- **相依**：← 步驟 3。
- **測試**：integration：A 使用者的 session 不能被 B 擷取；session 屬於別份工時表回 409 `LAYOUT_SESSION_EXPIRED` 且不呼叫 DSX（以 mock client 驗證）；每人 10 個上限不變；e2e（假 DSX）：開、擷取、第二版。契約檢查腳本（`check_dsx_contract.py`）仍通過。
- **風險**：中。前端與舊路徑的切換期（同版部署，一個 PR 內改完即可）；approver 以他人身分開 edit 的 session 是否允許（ADR-047 D5 寫允許，實作前確認）。

## 步驟 7：測試與驗收（M）

- **內容**：
  - **共用 DB 複本驗證**：複本跑 migration，核對 ADR-047 D7 的數字（設置版本數、歸區筆數 142、釘版工時表）、dry-run 報告歸檔；複本上跑 `scripts/core_logic/run_all.py` 與 integration 全套。
  - **盲測**：兩位使用者（一般兩人，另加一位 approver）各自在同一 SKU 做完整流程：新建→DSX 擺放→擷取→歸區→算距離；另存新版各選 A、B；驗證互不可見、approver 可核准。驗收劇本寫入 `docs/roadmap/browser-acceptance-checklist.md`。
  - 文件同步：ADR-041 §3.5、ADR-043、ADR-038 D5.1／P4、ADR-019、`rbac-spec.md`、`spatial-distance.md`、契約文件、`DOC_REGISTRY.md`、`decisions/README.md` 狀態改為「已實作」；跑 doc-sync agent（使用者核可後才改權威文件）。
  - 寫決策紀錄 `docs/agent-team/decisions.log`（主 context 追加）。
- **相依**：← 步驟 1–6。
- **測試**：上列全部；前端 `npm run typecheck && npm run build`；Playwright e2e。
- **風險**：複本資料與正式 DB 的差異（以複本日期標註）；盲測需要兩個真實帳號與聯邦認證設定。

## 開工前要先決定

Q1（A／B 預設）、Q2（viewer）、Q3（核准後可見）、Q4（舊資料擁有者）、Q8（A 清距離）；其中 Q2、Q3 影響步驟 5 的規則，其餘影響步驟 4。Q5、Q6、Q7 不擋開工。
