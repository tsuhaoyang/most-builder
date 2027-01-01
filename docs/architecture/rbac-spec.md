# RBAC 規格（v2：聯邦認證 + 本地授權）

**文件類型：** 安全 / 權限規格
**版本：** 1.0 — 已確認設計（待動工）
**建立日期：** 2026-06-18
**關聯：** [system-architecture-v2-spec.md](./system-architecture-v2-spec.md)、[data-model-and-storage-spec.md](./data-model-and-storage-spec.md)
**LB 參考（唯讀，勿改）：** `LB/auth_service/`、`LB/traefik/dynamic.yaml`

---

## 1. 背景與約束

- 系統為**微服務**架構，與 Line Balance（LB）共用同一個 **Traefik gateway**。
- LB 已有 **auth_service**：OAuth2 授權碼流程 + **Redis session（cookie `session_id`）** + Bearer token，作為 **Traefik ForwardAuth**。
- 登入後對 MOST 有意義的身分＝**員工編號**。

### LB 機制（自 `LB/` 程式碼確認）

- `LB/traefik/dynamic.yaml`：`auth-verify` middleware = `forwardAuth → http://auth_service:8000/auth/verify`，`authResponseHeaders` 注入下游：**`X-User-Id`、`X-User-Role`、`X-Plant-Code`、`X-Username`**。
- `LB/auth_service/.../auth_routes.py` `/auth/verify`：先驗 session cookie，否則驗 Bearer token；成功回 200 + 上述 header；失敗 401（`X-Auth-Error`）；Redis 故障 503（fail-closed）。
- 身分內容：`X-User-Id`＝auth 服務穩定 user id（UUID）、`X-Username`＝員工編號、`X-Plant-Code`＝廠區、`X-User-Role`＝**LB 自己的角色**（與 MOST 角色語意不同）。
- OAuth / session / Redis 全在 auth_service；**下游服務不碰 token**。

---

## 2. 決策：認證與授權分離

| 面向 | 由誰負責 | 說明 |
|------|----------|------|
| **認證 Authentication（你是誰）** | **委派 Traefik ForwardAuth（auth_service）** | MOST 不做 OAuth / token 驗證、不存密碼。Gateway 已驗證並注入身分 header |
| **授權 Authorization（你能做什麼）** | **MOST 本地** | MOST 自管角色（analyst/approver/admin），不沿用 LB 的 `X-User-Role` |

理由：token 只帶身分、無 MOST 角色；微服務下**每個服務自管授權**（最懂自己的資源）。

```
請求 → Traefik(ForwardAuth → auth_service /auth/verify) → 注入 X-User-Id/X-Username/X-Plant-Code → MOST
                                                                                                    │
MOST：① 讀 header 取身分(員工編號)  ② 查本地 app_users 取 MOST 角色  ③ require_role 守門
```

---

## 3. 身分與鍵

- **穩定鍵＝員工編號（`X-Username`）**：業務身分，跨 IdP/auth 實作穩定（呼應「只有員工編號」）；不綁 auth_service 的內部 UUID。
- `external_user_id`（`X-User-Id`）存著當**輔助**（對帳/將來升級用）。
- `X-Plant-Code` → 預設廠區（site）來源。
- **不採信** `X-User-Role`（LB 角色）作 MOST 授權。

---

## 4. 角色與權限矩陣

角色：**admin > approver > analyst > viewer**（viewer＝已登入但未授予 MOST 角色）。

| 動作 | 需要角色 |
|------|----------|
| 讀（檢視 WI/Level/Rule-set/匯出預覽）；**編輯區除外**，見下表 | viewer+（任何已登入者） |
| 編輯（worksheet save、level 標註、vocab CRUD、rule-set 草稿編輯） | **analyst+** |
| 發布（worksheet publish、rule-set publish） | **approver+** |
| 另存新檔（worksheet clone，`POST /worksheets/{id}/clone`；2026-12-29，與路由 `require_role("analyst")` 一致，依審查建議，Howard 授權） | **analyst+** |
| 使用者角色管理（授予/停用） | **admin** |
| Rule-set 建立草稿(clone) | analyst+（可調） |
| `POST /vocab/translate-names`（詞彙名稱機器翻譯，ADR-040 V5 第二刀，2026-12-13，依審查建議，Howard 授權）；外送另需 `DDM_AI_TRANSLATE_ENABLED` | **analyst+**（viewer 403） |
| **工時表可見範圍**（ADR-047 D4，2026-12-28，依審查建議，Howard 授權）：所有路徑帶工時表 id 的端點（含 `wi_row_id`、`draft_id`、`import_id`、`run_id` 間接存取）先過 `worksheet_access` 守門，再套各端點原本的角色門檻 | **approver／admin**：全部；**analyst**：自己擁有的草稿＋所有已核准／已退役版本；**viewer**：同 analyst，只有自己擁有的草稿（實際上沒有）＋已核准／已退役（2026-12-29，Q2 改判，依審查建議，Howard 授權）；擁有者 NULL 的草稿只有 approver／admin；無權一律 **404**（與不存在同形，不是 403） |
| `GET /worksheets/{id}/text-translations`（工時表列上作業名稱、子動作的英文與狀態，只讀；ADR-040 V5 第四刀，2026-12-15，依審查建議，Howard 授權） | **viewer+**（任何已登入者，同 `GET /worksheets/{id}`） |

**`/api/v2/wi-ai/*`（外部 ai_service 整合；單句與 status 已實作，審核佇列、批量外送、啟用／停用仍規劃中）**——權威在 [ADR-037](../decisions/ADR-037-ai-service-integration.md) D7，下表只列最低角色，不重抄規則；與 D7 不一致時以 D7 為準：

| 動作 | 最低角色 |
|------|----------|
| 觸發 AI 解析：單句（已實作，既有 `POST /worksheets/nl-draft`） | **依角色分流**：analyst 以上走外部 AI（整合可用時）；viewer 仍得 200＋`rule_based`，不外送 |
| 觸發 AI 解析：批量（規劃中） | **拒絕**：analyst 以上（`require_role("analyst")`），viewer 得 403 |
| 看審核佇列與項目（含原文） | analyst（viewer 只看彙總計數；依 `site_ids` 與 owner 過濾） |
| 逐項接受、人工修改 | analyst（落盤另受既有 service 的守衛） |
| 重設他人已決項目 | approver（須填理由） |
| 啟用／停用整合 | admin |
| `GET /wi-ai/status`（已實作） | 登入即可（只回 `enabled`／`available`） |

**工作區編輯區（ADR-038 D2／D3，W1 已實作）**（2026-11-23，W1，Howard 核可）：

| 端點 | 最低角色 |
|------|----------|
| `GET /worksheets/{id}/drafts`（列出） | **analyst**（viewer 得 403） |
| `POST /worksheets/{id}/drafts`（新增） | analyst |
| `PATCH`／`DELETE /worksheet-drafts/{id}` | analyst |
| `POST /worksheets/{id}/drafts/from-sentence`（單句解析，W3） | analyst（viewer 得 403） |
| `POST /worksheets/{id}/drafts/blank-from-import`（沒有草稿的 Excel 列建空白草稿，W5） | analyst（viewer 得 403） |
| `GET /worksheets/{id}/drafts/objects`（未寫入草稿用到的物件，ADR-040 V3） | analyst（viewer 得 403） |
| `POST /worksheets/{id}/drafts/compute-distances`（草稿 A、B 計算，ADR-040 V3；凍結版本 409） | analyst（viewer 得 403） |
| `GET /worksheets/{id}/work-rows`（工作列與檢查，ADR-041 F2） | **analyst**（viewer 得 403） |
| `POST /worksheets/{id}/work-rows/confirm`（一次確認並寫入；有擋下檢查 409 `ROWS_BLOCKED`） | analyst |
| `GET /worksheets/{id}/rows/{row_id}/events`（一列的處理紀錄；列不屬於該工時表 404） | **analyst**（viewer 得 403） |
| `POST /worksheets/{id}/rows/{row_id}/review`（草稿「已核對」`ai_unknown_code`，ADR-041〈F5 追記二〉；回 `{row_id, recorded}`；列不存在或屬於別張工時表 404；非草稿、無需核對的列、凍結版本 409 `CONFLICT`） | **analyst**（viewer 得 403） |
| `POST /worksheets/{id}/rows/{row_id}/dismiss-hint`（「略過」提示：`repeat_suggestion`、`object_count`、`multi_pickup`，ADR-049 A4 與 2026-12-31、2027-01-01 追記；回 `{row_id, recorded}`；看不到工時表或列不存在 404；這一列沒有該提示、已寫入、凍結版本 409 `CONFLICT`；其他代碼 422） | **analyst**（看得到工時表的 viewer 得 403；看不到的人一律 404） |
| `POST /worksheets/{id}/rows/{row_id}/adopt-object-count`（採用「這一句做 N 次」，同一句同一物件的草稿列一起改，單一交易；ADR-049 2026-12-31、2027-01-01 追記；body `{expected_row_ids}`；回改了哪些列、哪些不改與原因；看不到工時表或列不存在 404；沒有提示、不能採用、列剛有變動、已寫入、凍結版本 409 `CONFLICT`） | **analyst**（看得到工時表的 viewer 得 403；看不到的人一律 404） |
| `GET /imports/{id}/parse-jobs/{job_id}/items`（parse job 逐列結果，W5） | analyst（viewer 得 403） |

- **讀取例外**：工時表正本的讀取範圍見下方〈worksheet 讀取範圍〉（ADR-047 D4，已不是全開）。編輯區含未確認的 AI 草稿與匯入原文，讀取也需 analyst（與上表「看審核佇列含原文 analyst」一致）。
- **單句解析寫進編輯區**（2026-11-24，W3，依審查建議，Howard 授權）：`POST /worksheets/{id}/drafts/from-sentence` 最低角色 **analyst**（viewer 得 403）。與 `nl-draft` 不同：它不「依角色分流」，viewer 不能用。外部 AI 分流沿用 `wi_ai_service.external_for`（analyst 以上且整合可用才外送）。
- **整份上傳進編輯區**（2026-11-24，W5，依審查建議，Howard 授權）：`GET /imports/{id}/parse-jobs/{job_id}/items` 回匯入描述前 200 字，與編輯區讀取同理需 **analyst**；`POST /worksheets/{id}/drafts/blank-from-import` 只接受綁這份工時表的匯入列，否則 404。建 job 時綁了工時表的匯入另有 404／409／422 檢查（ADR-038 D3 W5 追記）；角色不變。
- 確認並寫入（`POST /worksheets/{id}/work-rows/confirm`，同一交易）可回 409：`ROWS_BLOCKED`（含解析不完整 `parse_incomplete`）、`REVISION_CONFLICT`，以及寫入當下的 `DRAFT_INCOMPLETE`（第二道防線）、`DRAFT_STALE`（只適用舊流程留下的已確認列）（ADR-038 D3 W3 追記、2026-12-17 追記；ADR-041 〈F5 追記：移除舊端點〉）；角色 analyst，viewer 得 403。~~`drafts/confirm`、`drafts/commit`~~ 兩個舊端點已於 2026-12-17 移除（依審查建議，Howard 授權）。
- 編輯區的可見範圍跟工時表擁有者走（ADR-047 5b；原 ADR-038「不做 ownership」已被取代）：未確認草稿只有工時表擁有者與 approver／admin 讀得到、改得動，其他 analyst 對這份工時表的草稿相關端點（`drafts`、`drafts/objects`、`work-rows`、`rows/{id}/events`、`rows/{id}/dismiss-hint`、`rows/{id}/adopt-object-count`、`candidate-vocab`、`worksheet-drafts/{id}`）看不到草稿（清單回空或 404），核准或退役後也一樣；例外：`rows/{id}/review`、`dismiss-hint`、`adopt-object-count` 在核准或退役後對所有 analyst 一律回 409（先判斷凍結，不透露草稿存不存在）。仍不做站點限制（BL-ENG-19）。已寫入（`committed`）的草稿不可改刪。草稿確認並寫入（`work-rows/confirm`）限於看得到這份工時表的人。
- 刪除尚未寫入的草稿不寫稽核表，只留伺服器 log；寫入工時表經 worksheet revision 留 actor。

本專案目前沒有站點層級的存取控制，見 [BL-ENG-19](../BACKLOG.md#bl-eng-19--worksheet-路由沒有站點層級的存取控制延後)。

JIT：第一次出現的員工編號 → 自動建一筆 **viewer**（無 MOST 角色），由 admin 授予。

> **worksheet 讀取範圍**（ADR-047 D4 起，取代原本的「讀取全開」）：已核准、已退役的版本人人可讀；草稿只有擁有者
> （`process_versions.owner_employee_no`）與 approver／admin 看得到，其他人一律 404。規則的正本是 `services/v2/access_rules.py`。
> 禁止以 `created_by` 作為讀取授權鍵——那是 audit 欄位，不是 ownership 軸。
> 若需跨廠區隔離，請走 ADR-019 Option C（site_ids 階層）。

---

**SKU 設置版本、區域與物件歸區（ADR-041 §3.5〈修訂：SKU 設置版本制〉；2026-12-12，SKU 設置版本制，Howard 授權）**：

| 端點 | 最低角色 |
|------|----------|
| `GET /zone-categories` | viewer（`current_user`） |
| `GET /skus/{id}/layouts`（版本清單，不含 scene） | viewer |
| `GET /layouts/{id}`（版本明細：區域、作業員） | viewer |
| `GET /worksheets/{id}/layout`（釘住的版本、`is_latest`；草稿版本且未釘版時第一次呼叫會釘版，viewer 也會觸發） | viewer |
| `GET /worksheets/{id}/object-zones`（同上，首次釘版） | viewer |
| `GET /worksheets/{id}/objects`（這份 WI 用到的物件與歸區；同上，首次釘版） | viewer |
| `POST /skus/{id}/layout-sessions`，`mode=view` | viewer（必須給 `layout_version_id`；計入每人 session 上限） |
| `POST /skus/{id}/layout-sessions`，`mode=edit` | analyst |
| `POST /skus/{id}/layouts/capture`（body 只有 `session_id`，帶 `base_version_id` 回 422；唯讀或對不上 MOST 記的 session 回 409） | analyst |
| `DELETE /skus/{id}/layout-sessions/{session_id}`（已關閉或不認得的 session 回 409，MOST 端不冪等） | analyst |
| `PUT /worksheets/{id}/object-zones`（只限草稿版本，凍結版本 409） | analyst |
| `POST /worksheets/{id}/layout-version`（改用新版，草稿限定） | analyst |

- `/worksheets/{id}/…` 的讀取跟著工時表的可見範圍（見上方〈worksheet 讀取範圍〉，ADR-047 D4），其他讀取端點 viewer 就能讀，但有兩個例外也看所屬工時表：`GET /skus/{id}/layouts` 只列看得到的版本，`GET /layouts/{id}` 看不到時回 404（沒綁工時表版本的設置人人可讀）；寫入 analyst；沒有 admin 才能呼叫的區域端點。
- 新錯誤碼：`LAYOUT_SESSION_EXPIRED` 409、`LAYOUT_SESSION_READ_ONLY` 409、`LAYOUT_NOT_FOUND` 404、`ZONE_NOT_IN_LAYOUT` 422（取代 `ZONE_NOT_IN_DSX`）、`NO_LAYOUT` 409（SKU 沒有任何版本而需要版本）。每人 1 小時內開 session 超過 10 個回 `RATE_LIMITED` 429（沿用既有碼），且不呼叫 DSX（2026-12-12，F1c 審查對齊，依審查建議，Howard 授權）。DSX 失敗仍為 `DSX_DISABLED` 503、`DSX_UNREACHABLE` 502、`DSX_NOT_READY` 409。
- ~~`POST /skus/{sku_id}/zones/sync`、`GET /skus/{sku_id}/zones`、`GET`／`PUT /skus/{sku_id}/object-zones`~~ 已移除（2026-12-12，SKU 設置版本制，Howard 授權）。

**（歷史）區域、DSX 座標同步與物件歸區（ADR-038 D5，W7a；2026-12-12 起已被上方版本制取代，下表保留原文）**（2026-11-24，W7a，依審查建議，Howard 授權）：

| 端點 | 最低角色 |
|------|----------|
| `GET /zone-categories` | viewer（`current_user`） |
| ~~`GET /skus/{sku_id}/zones`（區域與最近一次同步）~~ | ~~viewer~~ |
| ~~`POST /skus/{sku_id}/zones/sync`（從 DSX 同步，存快照）~~ | ~~analyst~~ |
| ~~`GET /skus/{sku_id}/object-zones`~~ | ~~viewer~~ |
| ~~`PUT /skus/{sku_id}/object-zones`~~ | ~~analyst~~ |
| `GET /worksheets/{worksheet_id}/objects`（這份 WI 用到的物件與歸區） | viewer |

- 共 6 個端點（2026-12-12 起）。`/worksheets/{id}/…` 的讀取跟著工時表的可見範圍（見上方〈worksheet 讀取範圍〉，ADR-047 D4），其他讀取端點 viewer 就能讀；寫入 analyst；已沒有 admin 才能呼叫的區域端點。
- ~~`POST /zone-categories`（admin）、`POST /skus/{id}/zones`、`PATCH`／`DELETE /zones/{id}`、`GET /dsx/objects`（analyst）~~ 已移除（2026-12-12，依審查建議，Howard 授權；ADR-041 §3.5／§6）。區域只由同步建立，類別固定五種。
- ~~同步的 DSX 失敗：`DSX_DISABLED` 503、`DSX_UNREACHABLE` 502（含 DSX 回應缺 `zones` 等整份拒絕）、`DSX_NOT_READY` 409；同步後區域總數超過 200 回 422。歸進 DSX 已無的區域：`ZONE_NOT_IN_DSX` 422；刪除還有歸區的區域：`ZONE_IN_USE` 409（無來源，碼留在登記表）。~~ 同步端點已移除（2026-12-12，SKU 設置版本制，Howard 授權），DSX 失敗碼見上方。
- 區域不做 ownership 與站點限制：任一 analyst 可改別人建的區域。

**距離建議與距離設定（ADR-038 D5.6，W7b 已實作）**（2026-11-24，W7b，依審查建議，Howard 授權）：

| 端點 | 最低角色 |
|------|----------|
| `GET /worksheets/{worksheet_id}/distance-suggestions` | viewer |
| `POST /worksheets/{worksheet_id}/distance-suggestions/compute` | analyst（工時表須是草稿版本） |
| `POST /worksheets/{worksheet_id}/distance-suggestions/apply` | analyst（工時表須是草稿版本） |
| `GET /modeling-policy/distance-settings` | viewer |
| `POST /modeling-policy/distance-settings`（發布新的距離設定） | **admin** |

- 共 5 個端點。`/worksheets/{id}/…` 的讀取跟著工時表的可見範圍（見上方〈worksheet 讀取範圍〉，ADR-047 D4），其他讀取端點 viewer 就能讀；算與套用是寫入，需 analyst；改距離設定影響之後新建的所有工時表，只給 admin。
- `apply` 的 409：`DISTANCE_NOT_APPLICABLE`、`DISTANCE_SUGGESTION_CHANGED`、`WORKSHEET_REVISION_CONFLICT`。

## 5. 資料模型：`app_users`（MOST 本地授權）

| 欄位 | 型別 | 說明 |
|------|------|------|
| `id` | UUID PK | 內部主鍵 |
| `employee_no` | text UNIQUE | **穩定鍵**（= X-Username） |
| `external_user_id` | text | 輔助（= X-User-Id），可空 |
| `display_name` | text | 顯示名（= X-Username 或 X-User-Id 衍生） |
| `roles` | text[]（或多列關聯） | `admin`/`approver`/`analyst`（空＝viewer） |
| `site_ids` | uuid[] | 可存取廠區（空＝預設由 X-Plant-Code） |
| `is_active` | bool | 停用 |
| `created_at`/`updated_at` | timestamptz | |

**`*_by` 欄位改存員工編號（text）**：`process_versions.created_by/published_by`、`rule_sets.published_by`、`bom_imports.imported_by`、`audit_log.actor_id` 由 UUID → **text(employee_no)**（migration）。

---

## 6. 後端實作

- **`current_user` 依賴**：讀 `X-Username`(員工編號)/`X-User-Id`/`X-Plant-Code`；查 `app_users`（JIT 建 viewer）；回 `CurrentUser{employee_no, roles, site_ids}`。
  - **Dev override**（設定 `AUTH_DEV_USER=員工編號:role`，僅非 production）：本地無 gateway 也能測。
- **`require_role(min_role)` 守門**：掛上 publish/edit 端點（§4 矩陣）。
- **使用者管理 API**（admin）：`GET/POST/PATCH /api/v2/admin/users`（list / 授予角色 / 停用）。
- **`AuthIdentityProvider` port**：`GatewayHeaderProvider`（prod，讀 header）/ `DevProvider`（本地）→ 換來源＝換 adapter。

---

## 7. 安全模型：閘道信任（gateway-trust）

- 設計信任 gateway 注入的 `X-User-*` header。**前提（必做）**：
  1. **MOST 只在 Traefik 後、不對外直連**（否則可偽造 header 冒充）。
  2. gateway 清掉 client 自帶的 `X-User-*`（Traefik forwardAuth 以 auth 回應覆蓋）。
  3. **建議雙保險**：gateway↔MOST 共享密鑰 header（MOST 驗 `X-Gateway-Secret`）。
- **非零信任**：更嚴格版本是 gateway 下發**簽章 JWT**、MOST 自驗章。LB 目前為 opaque session + 注入 header，故採閘道信任；零信任為日後升級項。
- Dev override 必須 **production 關閉**（config-gated）。

---

## 8. 前端

- SPA 掛在同一 gateway 後：未登入 → gateway 導向 LB 登入頁；登入後請求自帶 session cookie。
- 頂部顯示登入者（員工編號/廠區）。
- 依角色顯示/禁用：viewer 隱藏編輯/發布鈕；admin 才見「使用者管理」tab。
- **前端權限只是 UX**；真正守門在後端 `require_role`。

---

## 9. 微服務符合性（評估）

✅ 符合：bounded context（authn 在 auth_service、authz 在 MOST）、去中心化授權與資料（不共用 DB）、gateway 邊緣認證、鬆耦合（只依賴 header 契約）、runtime 不互打（本地角色表）。
⚠️ 取捨：安全模型為**閘道信任**（非零信任）；受控內網合理，硬化見 §7。

---

## 10. 待確認 / Bootstrap

| # | 項目 | 預設/建議 |
|---|------|----------|
| 1 | 初始 admin 的**員工編號**（bootstrap 第一管理員） | 待 User 提供；seed 一筆 admin |
| 2 | gateway↔MOST **共享密鑰**（雙保險用） | 待定（env） |
| 3 | 員工編號確切來自哪個 header（`X-Username` 確認） | 採 `X-Username` |
| 4 | `roles` 用 text[] 還是關聯表 | 先 text[]（簡單；多角色少） |

---

*本規格為動工依據；先建「本地授權 + GatewayHeaderProvider/DevProvider + 守門」骨架（dev override 可離線測），部署到 Traefik 後即生效。*

---

## 追記（2026-12-28，工時表擁有者與可見範圍，依審查建議，Howard 授權）

- §4 的「讀＝viewer+（任何已登入者）」對工時表資料改為：**草稿只有擁有者與 approver／admin**（viewer 同 analyst，讀不到別人的草稿；2026-12-29 改判），**已核准、已退役人人可讀**；實作與規則表見 [ADR-047](../decisions/ADR-047-layout-per-worksheet-version.md) 〈實作追記（步驟 5b）〉、`auth/worksheet_access.py`。
- 守門先於角色門檻：非擁有者的 analyst 對任何工時表端點（含 approver 專用的發布）都得 **404**，不是 403；viewer 對可見的工時表做寫入仍是 403。清單（`GET /skus/{id}/worksheets`、`GET /cases`）過濾、不報錯；回應加法欄位 `owner_employee_no`。
- 仍共用：廠區、產品、SKU、詞彙、規則集、設置版本清單（`GET /skus/{id}/layouts`、`GET /layouts/{id}`）。
- 擁有者 NULL 的舊資料由 `scripts/assign_worksheet_owner.py`（admin，預設 dry-run）指派；不做使用者轉讓。

## 追記（2026-12-28，簡易登入，依審查建議，Howard 授權）

- 認證來源新增 **simple** 模式（`DDM_AUTH_MODE=simple`，[ADR-048](../decisions/ADR-048-simple-employee-login.md)）：員編登入、無密碼、簽章 HttpOnly cookie；員編須已由 admin 開通（`POST /api/v2/admin/users`，角色含 `viewer`），不 JIT。身分解析順序 `AUTH_DEV_USER` → cookie，**不讀 `X-Username`**。
- `DDM_AUTH_JIT=off` 可在 gateway／verify 模式關閉 JIT（預設行為不變）。
- 新端點：`POST /api/v2/auth/login`、`POST /api/v2/auth/logout`、`GET /api/v2/auth/me`（登入與 logout 不需角色；`me` 未登入 401）。
- 角色階層、權限矩陣、`app_users` 模型不變。已知限制：無密碼＝身分自己宣告，只適合內網。
