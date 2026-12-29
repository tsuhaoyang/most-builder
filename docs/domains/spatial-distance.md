# 領域索引：spatial-distance — SKU 設置版本、區域、物件歸區與自動算距離

## 一句話
~~按 SKU~~（已由 ADR-047 取代：按工時表版本）保存 DSX 工作站設置的**版本**（區域編號、名稱、類型、中心座標、作業員身體中心，加 DSX 的完整場景 `scene`）。MOST 請 DSX 開 session、IE 調整後由 MOST「擷取」存成不可變的新版本；工時表釘住一個版本，把 WI 用到的物件歸區，再依該版本的區域座標算距離建議（ADR-038 D5；ADR-041 §3.5〈修訂：SKU 設置版本制〉，2026-12-12，SKU 設置版本制，Howard 授權）。~~按「同步」從 DSX 取得區域並存快照~~ 已被版本制取代。

## 權威文件
- [ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5.1–D5.6、D6（含 2026-11-23 修訂與 W7a、W7b 追記）
- [ADR-041](../decisions/ADR-041-six-step-flow-and-row-lifecycle.md) §3.5〈修訂：SKU 設置版本制〉（現行）、§6〈F1 第二部分完成狀態〉（F1b 同步覆寫，已被取代，歷史）
- [dsx-station-layout-contract.md](../architecture/dsx-station-layout-contract.md)（MOST 對 DSX 的 sessions 契約 v3，DSX 照此開發）
- [ADR-031](../decisions/ADR-031-spatial-layout-and-distance-acquisition.md)（proposed；採用其距離治理規則，不採用工位模型）
- 交付與驗收：[roadmap/adr-038-delivery-plan.md](../roadmap/adr-038-delivery-plan.md)〈W7a〉〈W7b〉〈W8〉

## 決策（相關 ADR）
- [ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) — 距離兩段式；MOST 是距離資料與計算的權威，DSX 是操作介面
- [ADR-031](../decisions/ADR-031-spatial-layout-and-distance-acquisition.md) — I1／I4／I5（引擎唯一時間權威、建議帶出處、不得靜默夾擠）

## 程式入口
- 路徑：`src/ddm_v2/services/v2/{zone_service,dsx_client}.py`、`src/ddm_v2/api/routes/v2/zone.py`、`src/ddm_v2/schemas/v2/zone.py`、`src/ddm_v2/models/v2/zone.py`、`migrations/versions_v2/v2_0054_sku_zones.py`、`migrations/versions_v2/v2_0059_dsx_zones.py`
- F1c（SKU 設置版本制；已落地，路徑登記在 `domains.yaml` 的 `spatial-distance` paths）：migration v2_0060、`layout_service`（services/v2）、`layout`（api/routes/v2、models/v2、schemas/v2）
- W7b：`src/ddm_v2/services/v2/{distance_service,policy_service}.py`、`src/ddm_v2/api/routes/v2/distance.py`（檔頭列出 5 個端點）、`src/ddm_v2/schemas/v2/distance.py`、`src/ddm_v2/models/v2/distance.py`、`migrations/versions_v2/v2_0055_distance_suggestions.py`
- graphify 錨點：`zone_service`、`capture_layout`、`layout_service`、`set_object_zones`、`worksheet_objects`、`dsx_client`

## 吃哪些欄位／狀態
- `zone_categories`（固定五種：pick／assembly／tool／trash／fixture）、`sku_layout_versions`（不可變；`version_no` 由 MOST 發、`operator`、`scene` 原樣保存）、`sku_zones`（屬於版本；`dsx_zone_code` 同版本唯一；不可變）、`sku_object_zones`（(版本, work_vocab_item) → 區域；可編輯）、`most_worksheets.layout_version_id`（工時表釘住的版本）（2026-12-12，SKU 設置版本制，Howard 授權）。~~`sku_placement_snapshots`、區域按 SKU、`dsx_missing_at`~~ 已被取代。
- 列上的 `object_vocab_id`／`from_vocab_id`／`to_vocab_id`／`tool_vocab_id`（「這份 WI 用到的物件」）。
- W7b：`wi_row_distance_suggestions`（一列一格 a0／a3／m3／a6）、`modeling_policy_defaults`（新建工時表的建模政策版本）、`modeling_policy_versions.policy_json["distance"]`（門檻、人端偏移；沒有時用凍結的 `DEFAULT_DISTANCE_SETTINGS`）、`wi_rows.distance_status`（W2；套用後 `confirmed`，存檔時距離內容變了會退回）。

## 不變量
見 `docs/agent-team/domains.yaml` domain `spatial-distance` 的 `invariants`（單一權威，本索引不重抄）。

## SKU 設置版本制（F1c，2026-12-12，SKU 設置版本制，Howard 授權）
- 流程：SKU 沒有設置時，MOST 請 DSX 開「原始工作站」（`POST /api/v1/sessions`，`mode=edit`、`base.type=original`）；IE 在 DSX 調整；MOST 按「擷取目前設置」取回區域、作業員、`scene`，存成新版本。要改只能以最新版為底存成下一版；歷史版本用 `mode=view` 唯讀還原，不能存成新版本。
- 版本不可變（DB trigger 擋 UPDATE 與 TRUNCATE；`sku_zones` 只能在建立版本的同一交易新增，`created_at` 用資料庫 `NOW()`）。`version_no` 由 MOST 發，~~每 SKU 從 1 遞增~~（已由 ADR-047 取代：在該工時表版本內從 1 遞增）；DSX 的 revision 只當參考。
- `scene` 是 DSX 的完整場景，MOST 原樣保存、原樣送回，不解讀；單份 ≤ 1 MB；「原樣」指語意相同（經 JSONB，鍵順序與數字格式可能改變）。
- session 由 MOST 記錄（`layout_sessions`）：擷取與關閉須對得上~~該 SKU~~（已由 ADR-047 取代：該工時表版本且 `created_by` 為呼叫者），對不上 409 `LAYOUT_SESSION_EXPIRED` 且不呼叫 DSX；擷取 API 不收 `base_version_id`（用記下的底）；MOST 對已關閉的 session 的 DELETE 回 409（DSX 端仍須冪等）；每人 1 小時最多開 10 個，超過 429 `RATE_LIMITED`（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- 擷取：內容與最新版（已由 ADR-047 取代：該工時表自己的最新版；以存版本時算好的 `scene_hash` 比對）完全相同就不建新版（unchanged）；物件自己的座標只在區域中心沒變時帶；物件歸區依區域編號從前一版帶到新版，區域已不存在的不帶並回報筆數；不是最新版為底時回 `based_on_latest=false`。
- ~~工時表第一次算距離或看物件歸區時釘在最新版（只限草稿版本）；SKU 出新版後舊工時表不自動變~~（已由 ADR-047 取代：不再自動釘版，擷取成功後自動釘到新版）；使用者可用 `POST /worksheets/{id}/layout-version` 改用新版（草稿限定，補帶歸區、刪除已存的距離建議）。
- ~~讀取端點（layout／object-zones／objects）在草稿版本且未釘版時第一次呼叫也會釘版；另存新檔沿用同一版；~~（已由 ADR-047 取代：GET 不釘版；另存新檔改為 carry 複製一份或 fresh 不帶）改用另一版會讓草稿判 `compute_stale`；鎖順序先工時表再 SKU（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- 物件歸區按版本且可編輯、只有草稿版本能改（凍結版本 409；~~同版本工時表共用，其他草稿已存的距離建議需重算~~（已由 ADR-047 取代：一個版本只屬於一份工時表）；，端點改為 `GET／PUT /worksheets/{id}/object-zones`；歸進不屬於釘住版本的區域回 422 `ZONE_NOT_IN_LAYOUT`。
- DSX 回應輸入驗證補強：`session_id` fullmatch `[A-Za-z0-9][A-Za-z0-9._~-]{0,199}`、名稱或標籤超過 200 字整份拒絕、任何字串含 NUL 整份拒絕（契約 §3.1、§4）。
- 區域內 `objects` 清單選填、盡力而為，只用於「建議歸區」，沒模型的物件仍由使用者手動歸區。
- 人的位置（沿用）：釘住版本的作業員身體中心優先（`source=dsx_operator`），沒有才用建模政策人端偏移（`person_offset`）；區域中心 `point_source=dsx_zone`。座標原點＝作業員站位（公分，+X 右手邊、+Y 正前方、+Z 向上）；待 DSX 確認會照此提供。
- ~~DSX 設置按 SKU，不跨 SKU、不跨廠區~~（已由 ADR-047 取代：按工時表版本，不跨工時表；不跨廠區不變，同一 SKU 編號在不同廠區是不同的 SKU）。
- 新端點、角色與錯誤碼見 ADR-041 §3.5〈修訂：SKU 設置版本制〉與 `rbac-spec.md`；已移除 `POST /skus/{id}/zones/sync`、`GET /skus/{id}/zones`、`GET／PUT /skus/{id}/object-zones`。
- DSX 舊端點 `GET /api/v1/placements`、`GET /api/v1/objects`、`POST /api/v1/distance` 不再被新流程使用。
- 不變量見 `docs/agent-team/domains.yaml` domain `spatial-distance`。

### ~~區域由 DSX 同步（F1 第二部分，2026-12-12）~~ 已被版本制取代
~~區域只由 `POST /skus/{id}/zones/sync` 建立與更新；DSX 已無的區域有物件就標 `dsx_missing_at`；歸進 DSX 已無的區域回 422 `ZONE_NOT_IN_DSX`；人的位置取該 SKU 最近一次同步快照的作業員身體中心。~~ 已移除手動新增、改名、刪除、綁 DSX 物件與 `GET /dsx/objects`（這部分仍有效），其餘同步覆寫規則歷史見 ADR-041 §6。

## 追記：設置改按工時表版本（ADR-047，2026-12-29，spatial-distance，依審查建議，Howard 授權）
- 設置版本屬於一個工時表版本（`sku_layout_versions.process_version_id`），每份工時表從 DSX 原始工作站開始，擷取後自動釘到自己的新版；`version_no` 在該工時表版本內遞增；找設置只有一條路（工時表 → 釘版），沒有「SKU 最新版」回退。
- session 開、擷取、關閉走 `/worksheets/{id}/layout-sessions`、`/worksheets/{id}/layouts/capture`；舊 `/skus/{id}/…` 路徑回 410 `LAYOUT_MOVED`；擷取與關閉核對 `process_version_id` 與 `created_by`。
- 另存新版 `layout_mode`：`carry`（預設，複製一份自己的設置）、`fresh`（不帶設置與歸區；只把 `confirmed` 改回未算，`manual`、`not_applicable` 保留，cycle 槽位的距離數值殘留需重算）。
- 可見範圍：草稿只有擁有者、approver、admin 看得到，已核准／已退役人人可讀（見 auth-rbac）。候選詞彙仍按 SKU 共用（Q7 已知限制）。
- 上文被取代的句子已加刪除線；其餘（版本不可變、`scene` 原樣、座標原點、人的位置規則）不變。

## 距離設定（V1，2026-12-10，ADR-040 V1，依審查建議，Howard 授權）
- `v2_0056` 發布 `MODELING_FACTORY` 下一版並設為預設：伸手／走動門檻沿用底版（預設 70），`person_offset_cm` `[0,0,95]`（身體中心；底版若是 admin 自訂偏移則保留），`body_height_cm` 170、`bend_below_cm` 50、`overhead_above_cm` 150。既有工時表沿用自己的版本。
- 凍結 `DEFAULT_DISTANCE_SETTINGS`（70、`[0,0,140]`）不變；舊版本沒有 B 鍵時用 `DEFAULT_BODY_SETTINGS`（170／50／150）。
- `GET`／`POST /modeling-policy/distance-settings` 加三個欄位；POST 省略的 B 門檻沿用目前版本，彎腰門檻須低於伸高門檻，否則 422。
- `DistanceSettingsPanel` 在工時表頁與 MOST 字典頁都有（admin 可發布）。B 的建議計算留到 V3（ADR-040 §4）。

## 前端（W8）
- 位置：`src/frontend/src/features/wi-workbench/distance/{api.ts,DistancePanel.tsx}`，掛在 WiWorkbench；e2e 為 `src/frontend/e2e/workspace-distance.spec.ts`。核准失敗時 CasesPage 列出缺距離狀態的 #seq_no。
- 面板在工時表 `distance_check_required=true` 時預設展開，否則收起；標頭顯示未標列數。
- 只有整列每格都是 `suggested` 的列可勾選套用。逐列可標「此動作無距離」或「手動值」，按儲存才寫回；沒有「清除標示」按鈕。
- ~~重新同步後 DSX `placement_revision` 變了，會提示「已確認的距離不會自動改，請重新算距離比對」；不逐列比對已確認值與新座標。~~ 版本制取代（2026-12-12，SKU 設置版本制，Howard 授權）：工時表釘住版本，SKU 出新版不影響舊工時表；改用新版走「改用新版並重算」，已 `confirmed` 的列不自動退回。
- 前端不變量：整份存檔只對使用者在畫面上改過距離狀態的列帶 `distance_status`（store 的 `distanceStatusChanged`），其餘列不帶；每列都帶會繞過 W7b 的「改了距離輸入就退回」。（2026-11-24，W8，依審查建議，Howard 授權）

## 測試與已知缺口
- 測試：`tests/integration/test_zones.py`、`tests/unit/test_dsx_client_w7.py`、`tests/integration/test_distance_suggestions.py`、`tests/unit/test_distance_suggest.py`。
- 缺口：
  - 真 DSX 的 sessions 契約尚待確認：欄位、原點＝作業員站位、原始工作站如何由 `site_code`／`sku_code` 決定、`scene` 舊版相容、`embed_url` 在 iframe 的行為（契約〈待 DSX 回覆〉、ADR-041 §5）；「人」位置優先用該版本的作業員身體中心已定案（2026-12-12，Howard 授權）。
  - ~~畫面（W8）尚未實作。~~ 已實作（2026-11-24，W8，依審查建議，Howard 授權）；快照回復（交付計畫〈W8〉第 8 項）未做。
  - 距離設定沒有「指回舊版」的路徑、沒有獨立稽核表、既有工時表不能改用新版本。
  - 重新同步 DSX 後，已 `confirmed` 的列不自動退回，畫面只提示「請重新算距離比對」，沒有逐列比對（W8 第 10 項部分完成）。
  - DSX 方需確認的事項見 [dsx-station-layout-contract.md](../architecture/dsx-station-layout-contract.md)〈待 DSX 回覆〉。~~[dsx-changes-for-adr-038.md](../architecture/dsx-changes-for-adr-038.md)（`anchor_cm` 是否已含旋轉與人端偏移）~~ 已由 v3 契約取代。
  - a6 的 DSX 實測風險（終點幾何中心造成全落 A24）改用區域中心後預期改善，但**未實測**。

## 開發用假 DSX（2026-12-05；2026-12-12，SKU 設置版本制，Howard 授權 改版）

DSX 開不起來時，用 `scripts/dsx_dummy_server.py` 代替。F1c 起它實作契約的三支 sessions 端點（`POST /api/v1/sessions`、`GET /api/v1/sessions/{id}/layout`、`DELETE /api/v1/sessions/{id}`），並提供一個 embed 頁，讓人能調整場景（移動、新增、刪除區域），供驗收。正式程式不改，只把 `DDM_DSX_API_BASE_URL` 指過去。座標是虛構的，只能驗證流程，不能當工時依據；整體驗收要改回真 DSX。

~~舊版假 DSX 照 `/api/v1/placements`、`/api/v1/distance` 回固定的虛構工作站，並有 `--revision`、`--station`、`--drop-zone CODE` 參數模擬重新同步。~~ 已由 sessions 版取代；`tests/unit/test_dsx_dummy_server.py` 確認正式 client 讀得懂它的回應。
