# MOST ↔ DSX 工作站設置契約（v3.2）

**狀態：** 📤 正式版，待 DSX 團隊確認（文末〈待 DSX 回覆〉）。v3.1（2026-12-17）只補寫 MOST 接收端本來就會檢查的細節（見〈v3.1 補充〉），欄位與流程沒變。v3.2（2026-12-20）區域類型由五種改為四種，拿掉組裝區（見〈v3.2〉）。**交付包：** [dsx-handoff/](dsx-handoff/README.md)（給 DSX 團隊的說明、範例檔、自我檢查腳本）
**文件類型：** 跨專案契約（MOST 對 DSX 的需求與格式；DSX 照此開發。由 Howard 轉交 DSX repo）
**建立日期：** 2026-12-12（2026-12-12，SKU 設置版本制，Howard 授權）
**依據：** [ADR-041](../decisions/ADR-041-six-step-flow-and-row-lifecycle.md) §3.5〈修訂：SKU 設置版本制〉、
[ADR-038](../decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5
**取代：** 舊的 `GET /api/v1/placements`、`GET /api/v1/objects`、`POST /api/v1/distance` 不再被 MOST 的新流程使用，本契約不保留它們
（歷史原文見 [dsx-integration-api-contract-draft.md](dsx-integration-api-contract-draft.md)、[dsx-changes-for-adr-038.md](dsx-changes-for-adr-038.md)）。

## 1. 概念與流程

MOST 為每個~~ SKU~~（已由 ADR-047 取代：工時表版本，見 §10）保存「工作站設置」的**版本**。一個版本包含區域（編號、名稱、類型、中心座標）、作業員身體中心，以及 DSX 自己的完整場景資料 `scene`。
MOST 是版本的正本；DSX 只負責讓 IE 在 3D 畫面調整場景，並在 MOST 要求時回報目前場景。

1. SKU 還沒有任何設置：MOST 呼叫 `POST /api/v1/sessions`（`mode=edit`、`base.type=original`），請 DSX 開「原始工作站」，MOST 把回傳的 `embed_url` 嵌進步驟 1 的畫面。
2. IE 在 DSX 畫面調整（移動、新增、刪除區域，調整作業員位置）。
3. 調整完，IE 在 MOST 按「擷取目前設置」。MOST 呼叫 `GET /api/v1/sessions/{session_id}/layout`，取回區域、作業員位置與 `scene`，存成該 SKU 的新版本。**存檔流程由 MOST 觸發，DSX 不做存檔。**
4. 版本存了不可修改。要改只能以最新版為底：MOST 呼叫 `POST /api/v1/sessions`（`mode=edit`、`base.type=scene`，`scene` 是最新版存的內容），IE 調整後再擷取，存成下一版。
5. 看歷史設置：MOST 以該版存的 `scene` 呼叫 `POST /api/v1/sessions`（`mode=view`、`base.type=scene`）。DSX 場景必須唯讀；這種 session 不能被存成新版本。
6. 用完 MOST 呼叫 `DELETE /api/v1/sessions/{session_id}` 關閉；MOST 沒關也沒關係，session 逾時（建議 1 小時）DSX 自動關閉。

重點規則：

- **版本號由 MOST 發**（~~每個 SKU 從 1 遞增~~已由 ADR-047 取代：每個工時表版本從 1 遞增）。DSX 自己的 revision 若有，只當參考，不影響 MOST。
- **`scene` 是 DSX 自己的完整場景資料，MOST 原樣保存、原樣送回，不解讀。** 「原樣」指語意相同：MOST 經 JSONB 保存，鍵順序與數字格式可能改變、內容不變，DSX 不得依賴位元組相同（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。單份序列化後上限 1 MB。**DSX 要保證舊版 scene 永遠讀得回來**（見〈待 DSX 回覆〉）。
- ~~設置按 SKU~~（已由 ADR-047 取代：按工時表版本，見 §10）（MOST 端；不同廠區的同一個 SKU 編號是不同的 SKU）。DSX 不需要保存設置，`site_code`、`sku_code` 只供 DSX 顯示與稽核。
- DSX 沒有認證，只在內網；MOST 是呼叫方，瀏覽器不直連 DSX 的 API（只有 iframe 載入 `embed_url`）。
- 區域內的 `objects` 清單**選填、盡力而為**：DSX 沒有所有物件的 3D 模型，沒模型的物件不會出現，仍由使用者在 MOST 手動歸區。MOST 只用這份清單做「建議歸區」，不當完整名單。

## 2. 座標系

- 單位：公分。
- 原點＝**作業員站位**（不是工作站原點）。區域中心與作業員身體中心都是以此為原點的站內局部座標。
- +X＝作業員右手邊，+Y＝正前方，+Z＝向上。
- MOST 只算兩點間的直線距離，再依建模政策門檻決定伸手或走動；不使用 DSX 的路徑或距離。

## 3. 端點

三支端點都在 DSX 的 `/api/v1` 下。MOST 的 DSX 位址由設定（`DDM_DSX_API_BASE_URL`）決定。

### 3.1 `POST /api/v1/sessions`

建立編輯或唯讀的 session。

請求：

```json
{
  "site_code": "TW-HQ",
  "sku_code": "SKU-0001",
  "mode": "edit",
  "base": {"type": "original"}
}
```

`base` 為下列之一：

- `{"type": "original"}`：開 DSX 的原始工作站。
- `{"type": "scene", "scene": <MOST 保存的 scene，原樣>}`：還原該場景。

欄位：

| 欄位 | 說明 |
|---|---|
| `site_code` | MOST 的廠區 `external_code`；只供 DSX 顯示與稽核 |
| `sku_code` | SKU 編號；只供 DSX 顯示與稽核 |
| `mode` | `edit` 或 `view`。`view` 時 DSX 場景唯讀 |
| `base` | 見上 |

回應 200：

```json
{"session_id": "b7f3c1d2-5e0a-4a1e-9d0c-3f2a6c9e1a11", "embed_url": "http://dsx.internal:8000/embed/b7f3c1d2-5e0a-4a1e-9d0c-3f2a6c9e1a11"}
```

- `session_id`：必須 `fullmatch` 正規式 `[A-Za-z0-9][A-Za-z0-9._~-]{0,199}`（長度 1–200，第一個字元必須是英數，擋 `.`、`..`；用 fullmatch，因為 `$` 會放行結尾換行）。不合就整份拒絕。MOST 把它放進 URL 路徑前還會再做 URL 編碼（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- `embed_url`：MOST 把它放進 iframe。必須是 http(s)，且主機與連接埠和 MOST 設定的 DSX 位址相同，否則 MOST 拒絕（視同 `DSX_UNREACHABLE`）。
- session 逾時（建議 1 小時）自動關閉。

### 3.2 `GET /api/v1/sessions/{session_id}/layout`

回報該 session 目前的場景。

回應 200：

```json
{
  "mode": "edit",
  "ready": true,
  "operator": {"code": "OP-1", "body_center_cm": {"x": 0, "y": 0, "z": 95}},
  "zones": [
    {
      "code": "PICK-01",
      "name": "左側拿料區",
      "type": "pick",
      "center_cm": {"x": -45.5, "y": 30, "z": 80},
      "objects": [{"code": "SCREW-M3", "label_zh": "M3 螺絲"}]
    },
    {"code": "FIX-01", "name": "治具區", "type": "fixture", "center_cm": {"x": 0, "y": 40, "z": 85}}
  ],
  "scene": {"…": "DSX 自己的完整場景資料，MOST 不解讀"}
}
```

- `ready=false`（3D 場景還沒載入完）要明說，不能回空的 `zones`；也可改回 HTTP 409。兩者 MOST 都視為「未就緒」。`ready=false` 時其他欄位可省略。
- `operator` 可省略或為 `null`，視同沒給。
- `objects` 可省略。
- session 不存在或已逾時：HTTP 404。

### 3.3 `DELETE /api/v1/sessions/{session_id}`

關閉 session。**DSX 端必須冪等**：已關閉或不存在也回成功（200 或 204）。MOST 端不再保證冪等：MOST 自己記錄開過的 session，對已關閉或不認得的 session 的 DELETE 會回 409，不會呼叫 DSX（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。

## 4. 欄位規則與 MOST 的拒絕條件

以下任一不符，MOST **整份拒絕、不收一半、不截斷**，視同 `DSX_UNREACHABLE`（502）：

- 回應不是 JSON 物件，或必填欄位缺漏、型別不符。
- `mode` 不是 `edit` 或 `view`（`GET layout` 的 `mode` 也要是這兩者之一）。
- `zones` 缺漏（沒有區域要回 `[]`）。
- `type` 不在 `pick`（拿料區）／`tool`（工具區）／`trash`（垃圾桶）／`fixture`（治具區）。v3.2 起 `assembly`（組裝區）也拒絕。
- `code` 為空、超過 200 字，或在同一場景重複。
- `name`（區域名稱）或物件 `label_zh` 等標籤給了但超過 200 字（只有沒給或全空白才退回編號）。
- 任何字串（含 `scene` 內的值與鍵）含 NUL（`\u0000`），因為 MOST 的資料庫不收（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。
- 座標不是有限數，或任一軸絕對值 > 1000。缺 `center_cm` 也拒絕。
- `zones` 超過 200 個，或單一區域的 `objects` 超過 200 個。
- `scene` 缺漏、不是 JSON 物件，或序列化後超過 1 MB。
- `embed_url` 不是 http(s)，或主機與連接埠和 MOST 設定的 DSX 位址不同。

## 5. 錯誤對應

| DSX 回應或情況 | MOST 回給使用者 |
|---|---|
| 連不到、逾時、格式不符 | `DSX_UNREACHABLE` 502 |
| DSX 未開（MOST 設定未啟用） | `DSX_DISABLED` 503 |
| `ready=false` 或 HTTP 409 | `DSX_NOT_READY` 409 |
| `GET layout` 404（session 不存在或已逾時） | `LAYOUT_SESSION_EXPIRED` 409 |
| 擷取時 `mode≠edit` | `LAYOUT_SESSION_READ_ONLY` 409 |

## 6. 範例：建立唯讀 session 還原歷史版本

```json
POST /api/v1/sessions
{
  "site_code": "TW-HQ",
  "sku_code": "SKU-0001",
  "mode": "view",
  "base": {"type": "scene", "scene": {"…": "MOST 先前從 GET layout 取得並原樣保存的 scene"}}
}
```

```json
200
{"session_id": "c1d2e3f4-0000-4000-8000-000000000002", "embed_url": "http://dsx.internal:8000/embed/c1d2e3f4-0000-4000-8000-000000000002"}
```

## 7. 待 DSX 回覆

1. 欄位名稱與結構是否照本文。
2. 座標原點是否照「作業員站位」提供區域中心與作業員身體中心。
3. 原始工作站如何由 `site_code`／`sku_code` 決定：是否所有 SKU 共用同一個預設場景。
4. `scene` 的版本相容承諾：舊版 scene 是否永遠能被還原（DSX 升級後仍可讀）。
5. `embed_url` 在 iframe 的行為：sandbox 限制、是否能用 `postMessage` 通知 MOST「調整完成」（可選；沒有也可，使用者按 MOST 的「擷取目前設置」即可）。

## 8. v3.1 補充（2026-12-17，DSX 交付準備，依審查建議，Howard 授權）

下面都是 MOST 接收端**本來就會檢查**、v3 沒寫清楚的細節；沒有新增或改變欄位。自我檢查腳本（[dsx-handoff/check_dsx_contract.py](dsx-handoff/check_dsx_contract.py)）與 MOST 的接收端對同一批範例判斷一致（MOST 端有測試保證「欄位規則」與 session 回應格式；逾時、大小上限等由檢查腳本對真實服務量測）。

1. **`ready` 必填且必須是布林值。** `GET layout` 回 200 時缺 `ready` 或型別不是布林，MOST 整份拒絕（視同 `DSX_UNREACHABLE`）。`ready=true` 才讀其他欄位。
2. **`operator` 給了就要完整**：`operator.code` 必填（非空、≤200 字）、`body_center_cm` 的 x、y、z 必填。不確定就整個省略或給 `null`。
3. **區域**：`code`、`type`、`center_cm` 必填；`name` 選填（沒給用 `code`）。**物件**：`code` 必填；`label_zh` 選填（沒給用 `code`）。座標 x、y、z 缺任一軸都拒絕。
4. **`POST /api/v1/sessions` 的非 200 回應**：HTTP 409 視為「場景未就緒」（`DSX_NOT_READY`）；其他非 200 一律視同 `DSX_UNREACHABLE`。**只認 HTTP 200**：201、204 等其他 2xx 也算非預期（`DSX_UNREACHABLE`）。200 的回應必須有合格的 `session_id` 與同源的 `embed_url`。`GET layout` 同樣只認 200；409 視為「未就緒」，404 視為 session 不存在。
5. **時間與大小上限**：MOST 對 DSX 每次呼叫的總時限預設 **5 秒**（`DDM_DSX_TIMEOUT_S`；含連線與讀完本文）；回應本文超過 **2 MB** 即中止（`scene` 另限 1 MB）。`GET layout` 要在時限內回；3D 場景載入需要較久時回 `ready=false`，不要讓請求卡住。
6. **session_id 不存在**：`GET layout` 回 404；`DELETE` 請回 200 或 204（冪等；MOST 收到 404 也當成功，但請照契約回 200／204）。`session_id` 不必是 UUID，符合 §3.1 的正規式即可。
7. **iframe**（回答〈待 DSX 回覆〉第 5 題的 MOST 端事實）：MOST 以 `<iframe src=embed_url sandbox="allow-scripts allow-same-origin" allow="autoplay; fullscreen" referrerpolicy="no-referrer">` 嵌入，放在全螢幕對話框內。DSX 的 `embed_url` 回應**不得**帶 `X-Frame-Options`，也不得用 `frame-ancestors` 擋掉 MOST 的網域。MOST **不使用** `postMessage`：使用者調整完在 MOST 按「擷取目前設置」，MOST 才呼叫 `GET layout`。sandbox **沒有**開放 `allow-forms`、`allow-popups`、`allow-modals`、`allow-pointer-lock`、`allow-downloads`：嵌入頁不能送表單、開彈窗、用 `alert` 或鎖定滑鼠指標；若 DSX 的 3D 互動需要其中任何一項，請現在提出。**部署前提**：DSX 與 MOST 的對外網址不得同源（`allow-same-origin` 只在不同源時安全，ADR-041 §3.5），且 MOST 若是 https，`embed_url` 也必須是 https（否則瀏覽器擋混合內容）。
8. **關閉 session**：使用者按關閉鈕，或擷取成功後，MOST 盡力呼叫 `DELETE`；失敗不重試；直接關分頁或重新整理不會呼叫。所以 DSX 的 session 必須在閒置約 1 小時（§1）後自行逾時釋放。
9. **MOST 端的數量限制**：同一人 1 小時內「尚未關閉」的 session 最多 10 個（成功呼叫 `DELETE` 後不再計入；`DELETE` 失敗的會佔到 1 小時後），超過 MOST 直接回 429，不會打到 DSX。MOST 只對自己開過、且屬於該~~ SKU~~（已由 ADR-047 取代：工時表版本、由同一人開的）的 session 發 `GET layout` 與 `DELETE`。

## 9. v3.2（2026-12-20，ADR-043 D3，Howard 核可）

- **區域類型改四種：`pick`（拿料區）、`tool`（工具區）、`fixture`（治具區）、`trash`（垃圾桶）。** 拿掉 `assembly`（組裝區）：
  組裝在產品上進行，產品放在治具上，所以零件被組裝時 MOST 用治具區的座標，不需要另一個區。回應裡出現 `assembly` → MOST 整份拒絕（`DSX_UNREACHABLE`）。
- **建議每個工作站至少一個治具區**：沒有治具區時，「裝到某零件上」這類動作 MOST 算不出距離。一個站有多個治具區時，MOST 的使用者會在工時表指定預設治具。
- 其他欄位、流程、上限都不變。交付包（[dsx-handoff/](dsx-handoff/README.md)）已同步：`fixtures/valid/full_four_zone_types.json`、`fixtures/invalid/zone_type_assembly_removed.json`、檢查腳本。

## 10. MOST 端說明：設置以工時表版本為範圍（2026-12-27，ADR-047 步驟 3b，依審查建議，Howard 授權）

**契約本身（§3 端點、欄位、錯誤）不變**，DSX 不需要知道工時表；MOST 仍只傳 `site_code`、`sku_code`、`mode`、`base`。以下只說明 MOST 端怎麼決定要送什麼，以及 §1、§4 提到「SKU」「最新版」的地方在 MOST 端的實際意思：

- **範圍**：設置版本屬於一個工時表版本（不是整個 SKU）。MOST 用 `session_id` 對回工時表版本，版本號在工時表版本內從 1 遞增。同一個 SKU 的兩份工時表各有自己的設置，互不影響。
- **預設起點**：工時表還沒有釘版時，`mode=edit` 一律送 `base.type=original`（DSX 的原始工作站），不會以同 SKU 其他工時表或 SKU 最新版的 `scene` 為底。工時表自己釘了版本時，才送該版存的 `scene`（`base.type=scene`）。§1 第 1、4 點的「SKU 還沒有任何設置」「最新版」依此理解。
- **看歷史**：`mode=view` 只能還原這份工時表自己名下的版本。
- **擷取後**：MOST 把新版自動設為該工時表使用的設置；DSX 端沒有任何差異。
- **MOST 端的核對**：session 要屬於這份工時表版本、且是開它的人才能擷取或關閉，否則 MOST 回 409 `LAYOUT_SESSION_EXPIRED`，不會呼叫 DSX（§4 第 9 點的每人上限不變）。凍結（已核准）的工時表版本不開 edit、不擷取。
- MOST 端路徑：`POST /api/v2/worksheets/{id}/layout-sessions`、`DELETE …/layout-sessions/{sid}`、`POST …/layouts/capture`；舊的 `/skus/{id}/…` 路徑回 410 `LAYOUT_MOVED`。

> **追記（2026-12-29，dsx-station-layout-contract，依審查建議，Howard 授權）**：§1、§2、§4 中「按 SKU」「該 SKU」的敘述已加刪除線並指向 §10；§3 端點、欄位、錯誤、DSX 需做的事沒有變。ADR-047 全部步驟已實作，MOST 端的範圍、session 核對與舊路徑 410 以 §10 為準。
