# 領域索引：spatial-distance — 區域、DSX 座標快照、物件歸區與自動算距離

## 一句話
按 SKU 的標準工作站，按「同步」從 DSX 取得區域（編號、名稱、類型、中心座標）與作業員身體中心並存快照，把 WI 用到的物件歸區，再依區域座標算距離建議（ADR-038 D5；2026-12-12 起區域不再由使用者建立或綁物件，見 ADR-041 §3.5、§6）。

## 權威文件
- [ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5.1–D5.6、D6（含 2026-11-23 修訂與 W7a、W7b 追記）
- [ADR-041](../decisions/ADR-041-six-step-flow-and-row-lifecycle.md) §3.5、§6〈F1 第二部分完成狀態〉（區域改由 DSX 同步，暫行 DSX 格式）
- [ADR-031](../decisions/ADR-031-spatial-layout-and-distance-acquisition.md)（proposed；採用其距離治理規則，不採用工位模型）
- 交付與驗收：[roadmap/adr-038-delivery-plan.md](../roadmap/adr-038-delivery-plan.md)〈W7a〉〈W7b〉〈W8〉

## 決策（相關 ADR）
- [ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) — 距離兩段式；MOST 是距離資料與計算的權威，DSX 是操作介面
- [ADR-031](../decisions/ADR-031-spatial-layout-and-distance-acquisition.md) — I1／I4／I5（引擎唯一時間權威、建議帶出處、不得靜默夾擠）

## 程式入口
- 路徑：`src/ddm_v2/services/v2/{zone_service,dsx_client}.py`、`src/ddm_v2/api/routes/v2/zone.py`、`src/ddm_v2/schemas/v2/zone.py`、`src/ddm_v2/models/v2/zone.py`、`migrations/versions_v2/v2_0054_sku_zones.py`、`migrations/versions_v2/v2_0059_dsx_zones.py`
- W7b：`src/ddm_v2/services/v2/{distance_service,policy_service}.py`、`src/ddm_v2/api/routes/v2/distance.py`（檔頭列出 5 個端點）、`src/ddm_v2/schemas/v2/distance.py`、`src/ddm_v2/models/v2/distance.py`、`migrations/versions_v2/v2_0055_distance_suggestions.py`
- graphify 錨點：`zone_service`、`sync_from_dsx`、`set_object_zones`、`worksheet_objects`、`dsx_client`

## 吃哪些欄位／狀態
- `zone_categories`（固定五種：pick／assembly／tool／trash／fixture）、`sku_zones`（只由同步建立；`dsx_zone_code` 同 SKU 唯一、`dsx_missing_at`、中心座標只由同步寫入）、`sku_placement_snapshots`（每 SKU 留 20 份；含 `zones`、`operator`）、`sku_object_zones`（(SKU, work_vocab_item) → 區域）。
- 列上的 `object_vocab_id`／`from_vocab_id`／`to_vocab_id`／`tool_vocab_id`（「這份 WI 用到的物件」）。
- W7b：`wi_row_distance_suggestions`（一列一格 a0／a3／m3／a6）、`modeling_policy_defaults`（新建工時表的建模政策版本）、`modeling_policy_versions.policy_json["distance"]`（門檻、人端偏移；沒有時用凍結的 `DEFAULT_DISTANCE_SETTINGS`）、`wi_rows.distance_status`（W2；套用後 `confirmed`，存檔時距離內容變了會退回）。

## 不變量
見 `docs/agent-team/domains.yaml` domain `spatial-distance` 的 `invariants`（單一權威，本索引不重抄）。

## 區域由 DSX 同步（F1 第二部分，2026-12-12，依審查建議，Howard 授權）
- 區域只由 `POST /skus/{id}/zones/sync` 建立與更新；已移除手動新增、改名、刪除、綁 DSX 物件與 `GET /dsx/objects`。格式為暫行，待真 DSX 確認。
- DSX 已無的區域：沒有物件就刪，有物件就標 `dsx_missing_at`、清中心，DSX 回來時恢復。同步後總數上限 200。新歸進 DSX 已無的區域回 422 `ZONE_NOT_IN_DSX`（重送現值放行）。
- 人的位置（已確認，2026-12-12，Howard 授權）：該 SKU 最近一次同步的快照有作業員身體中心就用它（`source=dsx_operator`），沒有才用建模政策人端偏移（`person_offset`）；區域中心 `point_source=dsx_zone`。
- 座標原點＝作業員站位：區域與作業員身體中心都是以作業員站位為原點的站內局部座標（公分，Z 朝上）；待 DSX 確認會照此提供（2026-12-12，Howard 授權）。
- DSX 設置（區域、中心座標、作業員位置、物件歸區）按 SKU，不跨 SKU、不跨廠區（同一 SKU 編號在不同廠區是不同的 SKU）。
- 細節與完整規則見 ADR-041 §6 與 `domains.yaml` 的 `spatial-distance` 不變量。

## 距離設定（V1，2026-12-10，ADR-040 V1，依審查建議，Howard 授權）
- `v2_0056` 發布 `MODELING_FACTORY` 下一版並設為預設：伸手／走動門檻沿用底版（預設 70），`person_offset_cm` `[0,0,95]`（身體中心；底版若是 admin 自訂偏移則保留），`body_height_cm` 170、`bend_below_cm` 50、`overhead_above_cm` 150。既有工時表沿用自己的版本。
- 凍結 `DEFAULT_DISTANCE_SETTINGS`（70、`[0,0,140]`）不變；舊版本沒有 B 鍵時用 `DEFAULT_BODY_SETTINGS`（170／50／150）。
- `GET`／`POST /modeling-policy/distance-settings` 加三個欄位；POST 省略的 B 門檻沿用目前版本，彎腰門檻須低於伸高門檻，否則 422。
- `DistanceSettingsPanel` 在工時表頁與 MOST 字典頁都有（admin 可發布）。B 的建議計算留到 V3（ADR-040 §4）。

## 前端（W8）
- 位置：`src/frontend/src/features/wi-workbench/distance/{api.ts,DistancePanel.tsx}`，掛在 WiWorkbench；e2e 為 `src/frontend/e2e/workspace-distance.spec.ts`。核准失敗時 CasesPage 列出缺距離狀態的 #seq_no。
- 面板在工時表 `distance_check_required=true` 時預設展開，否則收起；標頭顯示未標列數。
- 只有整列每格都是 `suggested` 的列可勾選套用。逐列可標「此動作無距離」或「手動值」，按儲存才寫回；沒有「清除標示」按鈕。
- 重新同步後 DSX `placement_revision` 變了，會提示「已確認的距離不會自動改，請重新算距離比對」；不逐列比對已確認值與新座標。
- 前端不變量：整份存檔只對使用者在畫面上改過距離狀態的列帶 `distance_status`（store 的 `distanceStatusChanged`），其餘列不帶；每列都帶會繞過 W7b 的「改了距離輸入就退回」。（2026-11-24，W8，依審查建議，Howard 授權）

## 測試與已知缺口
- 測試：`tests/integration/test_zones.py`、`tests/unit/test_dsx_client_w7.py`、`tests/integration/test_distance_suggestions.py`、`tests/unit/test_distance_suggest.py`。
- 缺口：
  - 真 DSX 的區域／作業員欄位格式尚未確認，也待確認會照「原點＝作業員站位」提供（ADR-041 §5 第 1–3 點）；「人」位置優先用 DSX 作業員身體中心已定案（2026-12-12，Howard 授權）。
  - ~~畫面（W8）尚未實作。~~ 已實作（2026-11-24，W8，依審查建議，Howard 授權）；快照回復（交付計畫〈W8〉第 8 項）未做。
  - 距離設定沒有「指回舊版」的路徑、沒有獨立稽核表、既有工時表不能改用新版本。
  - 重新同步 DSX 後，已 `confirmed` 的列不自動退回，畫面只提示「請重新算距離比對」，沒有逐列比對（W8 第 10 項部分完成）。
  - DSX 方需確認的事項見 [dsx-changes-for-adr-038.md](../architecture/dsx-changes-for-adr-038.md)（待 DSX 回覆，特別是 `anchor_cm` 是否已含旋轉與人端偏移）。
  - a6 的 DSX 實測風險（終點幾何中心造成全落 A24）改用區域中心後預期改善，但**未實測**。

## 開發用假 DSX（2026-12-05）

DSX 開不起來時，用 `scripts/dsx_dummy_server.py` 代替：它照 `dsx_client` 用到的兩支端點（`/api/v1/placements`、`/api/v1/distance`）回一個虛構標準工作站的固定物件與站內座標（公分，原點＝作業員站位，Z 朝上）。`/api/v1/placements` 另回 `zones`（區域編號、名稱、類型、中心）與 `operator`（作業員編號、身體中心）。~~`/api/v1/objects`~~ 已隨 `GET /dsx/objects` 移除（2026-12-12，依審查建議，Howard 授權）。正式程式不改，只把 `DDM_DSX_API_BASE_URL` 指過去；`--revision`、`--station` 可模擬重新同步後的變化，`--drop-zone CODE`（可重複）讓某區域這次不出現，用來測「DSX 已無」。座標是虛構的，只能驗證流程，不能當工時依據；整體驗收要改回真 DSX。`tests/unit/test_dsx_dummy_server.py` 確認正式 client 讀得懂它的回應。
