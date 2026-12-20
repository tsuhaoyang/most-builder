# DSX 交付包：MOST 需要 DSX 提供的「工作站設置」介面

**給：** DSX 團隊　**來自：** MOST（Howard）　**契約版本：** v3.2（2026-12-20；區域類型改四種，拿掉組裝區，見契約 §9）

MOST 要讓 IE 在 DSX 的 3D 畫面調整某個 SKU 的工作站（區域、作業員位置），再把結果取回來存成版本，用來算動作距離。DSX 要做三支 HTTP 端點和一個可嵌入的頁面。DSX 不保存設置，也不做存檔，存檔由 MOST 觸發。

## 閱讀順序

1. [dsx-station-layout-contract.md](../dsx-station-layout-contract.md)：契約本文。先讀 §1（流程）、§2（座標）、§3（三支端點）、§4（MOST 拒絕收下的條件）。§8 是 v3.1 補充，§9 是 v3.2（拿掉組裝區）。
2. `fixtures/valid/`、`fixtures/invalid/`：`GET layout` 回應的範例。檔名就是原因，例如 `invalid/zone_code_duplicate.json`。`invalid/` 內每一份 MOST 都會整份拒絕。
3. `check_dsx_contract.py`：自我檢查腳本，只用 Python 標準函式庫（建議 3.10 以上；腳本沒用新語法，但 MOST 只在 3.11 測過）。
4. `dsx_dummy_server.py`：MOST 開發用的假 DSX（約 250 行、只用標準函式庫），可當實作參考；它通過上面的檢查。（zip 內才有這個檔；repo 內在 `scripts/`。）

## 要做的三支端點（摘要，細節以契約為準）

| 端點 | 用途 |
|---|---|
| `POST /api/v1/sessions` | 開編輯或唯讀 session。`base.type=original` 開原始工作站；`scene` 還原 MOST 存的場景。回 `session_id`、`embed_url`（和 DSX 位址同主機同連接埠） |
| `GET /api/v1/sessions/{id}/layout` | 回目前的區域、作業員身體中心、完整 `scene`。場景還沒載入完回 `ready=false` |
| `DELETE /api/v1/sessions/{id}` | 關閉 session，冪等（不存在也回 200 或 204） |

座標單位是公分，原點是作業員站位，+X 右、+Y 前、+Z 上。

## 怎麼自測

DSX 服務跑起來後：

```bash
python3 check_dsx_contract.py --base http://<DSX 位址> --site <某個廠區代碼> --sku <某個 SKU 代碼>
```

全部 `PASS` 退出碼為 0。`WARN` 不算失敗，但請看一眼。`--base` 要填和 MOST 設定的 `DDM_DSX_API_BASE_URL` 一樣的位址，因為 `embed_url` 必須和它同源。

腳本會檢查：開 session 的回應格式、`layout` 每個欄位規則、回應時間（MOST 逾時 5 秒）、嵌入頁能載入且沒擋 iframe、用取回的 `scene` 開新 session 能還原、鍵順序打亂的 `scene` 也能還原、唯讀 session、不存在的 session 回 404、`DELETE` 冪等。它只開關自己建的 session。

通過後，還需要人工在瀏覽器確認：MOST 的畫面能載入 `embed_url`、使用者調整後按「擷取目前設置」拿到的是調整後的場景。

## MOST 對〈待 DSX 回覆〉五題的建議答案

DSX 若同意就回「照建議」；不同意請說明，MOST 會改契約或改接收端。

1. **欄位名稱與結構**：照契約。MOST 不接受別名；如要改名，請 DSX 提出完整對照，MOST 一次改接收端。
2. **座標原點**：作業員站位。區域中心與作業員身體中心都以它為原點。
3. **原始工作站**：建議由 `site_code`、`sku_code` 決定；沒有專屬場景的 SKU 回該廠區的預設場景。若所有 SKU 共用一個預設場景也可以，請告知。
4. **`scene` 相容承諾**：建議 DSX 承諾「舊版 `scene` 永遠讀得回來」。做法由 DSX 決定，例如 `scene` 內帶 `schema_version`，DSX 升級時保留舊版轉換。MOST 把 `scene` 當不透明資料保存，不解讀。
5. **iframe 行為**：MOST 的 iframe 為 `sandbox="allow-scripts allow-same-origin"`，`allow="autoplay; fullscreen"`，`referrerpolicy="no-referrer"`。MOST 不用 `postMessage`；使用者按 MOST 的「擷取目前設置」才取回。`embed_url` 回應不要帶會擋掉 MOST 網域的 `X-Frame-Options` 或 `frame-ancestors`。

## 還需要 DSX 告知

- 內網位址與連接埠（MOST 會設成 `DDM_DSX_API_BASE_URL`）。
- 一個可用的 `site_code`、`sku_code` 範例，供雙方驗收。
- 3D 場景載入通常要多久。超過 5 秒請在 `GET layout` 回 `ready=false`，MOST 會提示使用者稍候。
- session 閒置逾時時間（契約建議約 1 小時）。MOST 關閉對話框時只盡力 `DELETE`，失敗不重試。
