# ADR-048：簡易員工編號登入（無密碼）與開通

## 狀態

🟢 **已實作**（Howard 2026-12-28 核可；2026-12-28 合併，PR #117，分支 `feat/adr-048-simple-login`；ADR-047 步驟 5 的前半 5a）。

- **新增**：`DDM_AUTH_MODE=simple`。**不設此值時 gateway／verify 行為完全不變**（加法）。
- **補追記**：[ADR-019](ADR-019-worksheet-access-control.md)、[rbac-spec](../architecture/rbac-spec.md)（認證來源多了一種；角色與權限矩陣不變）。

## 背景

ADR-047 要讓每位使用者有自己的工作區與可見範圍，需要先分得出「現在是誰」。現況只有兩種身分來源：gateway 信任入站 `X-Username`（任何能連到 port 的人都能冒名），或 verify 模式打 LB（需要平台）。測試與正式環境目前都沒有平台可接。之後整合平台（LB／DES）會做完整 RBAC／ABAC。

Howard 的決定：現階段只要把每位使用者的工作區與權限分開，所以用最簡單的登入，不設密碼。

## 決定

**D1 登入方式**：輸入員工編號，不設密碼。測試與正式環境同一種。

**D2 開通**：員編必須已由 admin 在「使用者管理」建立（含角色）且啟用。未開通一律拒絕。`POST /api/v2/admin/users` 本來就是 admin 限定的 upsert，這次補：角色接受 `viewer`（存成空角色集合）、員編去前後空白、空員編 422、admin 不能把自己降成非 admin（沿用 PATCH 的 409 規則）、增修寫入 `ddm_v2.audit.app_user` 結構化日誌（actor、員編、角色前後；不寫 `workflow_audit_log`，因為那要 migration，見已知限制）。補充：降權／停用後必須仍有 ≥1 位啟用中的 admin（否則 409 `last_admin`；用 PG advisory xact lock 序列化並發請求）；POST 已存在的員編＝重新開通（`is_active` 設為 true），回應帶 `created`／`reactivated`；`site_ids` 必須是存在的廠區；`LoginIn.employee_no` 必填。

**D3 API**（前綴 `/api/v2/auth`）：

| 端點 | 行為 |
|---|---|
| `POST /login` `{employee_no}` | 驗 Origin（見 D6）。trim 後必須存在於 `app_users` 且 `is_active`；否則 401「尚未開通或已停用，請聯絡管理者」（不存在、停用、空字串同一訊息）。成功回 `{employee_no, roles, display_name, session_login:true}` 並設 cookie。非 simple 模式回 409。 |
| `POST /logout` | 驗 D6 CSRF；清 cookie。只是用戶端登出，沒有伺服器端失效（見已知限制 6）。 |
| `GET /me` | 目前身分；未登入、未開通、已停用一律 401。所有模式都可用（dev／gateway 回 `session_login:false`）。 |

**D4 Cookie**：名稱 `ddm_session`，值＝`base64url(payload).base64url(HMAC-SHA256)`，payload＝`{e: 員編, exp: 到期秒}`。`HttpOnly`、`SameSite=Lax`、`Path=/`，`Max-Age` 預設 8 小時（`DDM_SESSION_TTL_HOURS`）。`Secure`：production 預設開，其他環境預設關；`DDM_SESSION_COOKIE_SECURE=true|false` 明確覆寫（內網純 http 的 production 要設 false）。密鑰 `DDM_SESSION_SECRET` 至少 32 bytes，不足一律 RuntimeError；production 未設則**拒絕啟動**；非 production 未設時用進程內隨機密鑰並警告（重啟後 cookie 失效）。驗簽用 bytes 常數時間比較；token 上限 512 字元；格式、簽章、過期、非 ASCII、`exp` 非數字（含 bool）等任何異常都當未登入（回 None，不會 500）。cookie 只存員編；角色、啟用狀態每次請求都查 `app_users`，所以停用與改角色立即生效。

**D5 暴力嘗試限制**：失敗計數分兩種 key，門檻分開：同員編 300 秒內 5 次（`DDM_LOGIN_MAX_FAILS`）、同 IP 300 秒內 30 次（`DDM_LOGIN_MAX_FAILS_IP`），視窗 `DDM_LOGIN_FAIL_WINDOW_SECONDS`；達門檻 → 429。key 數上限 10,000，超量以 LRU 淘汰最久沒失敗的 key（不整批清空）。記憶體計數：多進程各自計數（實際上限約 N 倍）、重啟歸零。**不自己解析 `X-Forwarded-For`**：在反向代理後，必須用 `uvicorn --proxy-headers --forwarded-allow-ips=<代理 IP>` 啟動，否則 `request.client.host` 是代理的 IP，IP 門檻會變成全站共用（30 次失敗就鎖住全站登入）。因為沒有密碼，「失敗」只會發生在猜未開通的員編，真正的防線是 D2 的開通名單。

**D6 CSRF**：cookie 認證讓瀏覽器自動帶身分。`SameSite=Lax` 擋掉跨站的 POST／PATCH／DELETE，但擋不了「同站不同 port」的頁面。公用函式 `auth.session.check_csrf()`：狀態改變請求（POST／PUT／PATCH／DELETE）的 `Origin`（若有）必須同源，且（`require_header=True` 時）須帶 `X-Requested-With: ddm`（跨源 fetch 帶自訂 header 要先 preflight，本服務不放行 CORS），否則 403 `CSRF_REJECTED`。套用處：cookie 認證的一般請求（`current_user`）、`/auth/logout`（Origin＋header）、`/auth/login`（只驗 Origin：沒有既有 session 可濫用）。同源判斷：設了 `DDM_ALLOWED_ORIGINS`（逗號分隔，例 `https://most.example.com`）就只認白名單；沒設則比對 `Origin` 的 host 與請求的 `Host`，**反向代理必須保留原始 `Host`**（`proxy_set_header Host $host` / Traefik 預設），否則會誤判成跨源。GET 不檢查。dev 身分與 gateway／verify 身分不走 cookie，不檢查。

**D7 身分解析順序（simple 模式）**：`AUTH_DEV_USER`（非 production；e2e 相容）→ 簽章 cookie → 都沒有 401。**不讀 client 的 `X-Username`**。

**D8 關閉 JIT**：simple 模式下，簽章合法但員編不在 `app_users`（例如登入後被刪）→ 403「尚未開通或已停用」，不自動建 viewer。gateway／verify 模式預設仍 JIT 建 viewer；新增 `DDM_AUTH_JIT=off` 可關閉（預設行為不變）。

**D8b 錯誤信封**：simple 模式 401（`UNAUTHORIZED`）、CSRF 403（`CSRF_REJECTED`）、未開通 403（`USER_NOT_PROVISIONED`）都用 DomainError 家族（ADR-034 信封）；ErrorCode 與前端 `errorCodes.ts`、i18n 兩語同步新增。其他模式的裸 `HTTPException` 不動。

**D9 前端**：`AuthGate` 先打 `/auth/me`，401 顯示登入頁（員編輸入框、「登入」、說明、失敗訊息「尚未開通或已停用，請聯絡管理者」）。頁首常駐員編與角色，cookie 登入時多一個「登出」（清 cookie、清 query cache、整頁重載以清掉記憶體中的工時表情境）。已進入 App 後任何 API 回 401（session 過期）或 403 `USER_NOT_PROVISIONED`（登入後被移除開通；`/api/v2/auth/*` 自己的回應除外，以 URL pathname 判斷）→ 登入頁蓋在原畫面上，App 狀態（工時表與步驟）保留，重新登入後 query 重抓即回到原處。`AUTH_DEV_USER` 有值時 `/auth/me` 回 200，不會出現登入頁。

**D10 啟動警告**：`startup_checks.warn_if_identity_config_insecure()` 在 simple 模式發 WARNING（無密碼、身分自己宣告、只適合內網）；以下在同一處拒絕啟動（RuntimeError）：production 缺 `DDM_SESSION_SECRET`、密鑰不足 32 bytes、`AUTH_DEV_USER` 有值而 `ENV` 不是明確的 `development`（否則等於免登入後門）。所有入口本來就必須呼叫它（`test_startup_security.py` 掃描）。

## 已知限制（必須讀）

1. **沒有密碼＝身分是自己宣告的。** 知道任何一個已開通員編的人，都能以那個人登入（包含 admin 員編）。開通名單是唯一關卡。**只適合內網**；port 不可對外，也不可放在不受信任的網段。
2. 員編不是祕密（工號常印在識別證與郵件上），所以 admin 員編不應是容易猜的值，且 admin 數量要少。
3. 稽核日誌記的是「宣告的員編」，不是經過驗證的人。
4. 暴力限制是單進程記憶體計數（D5）。
5. 平台整合（LB／DES）後，由完整 RBAC／ABAC 取代本模式；屆時 `simple` 模式與 `/auth/login` 應移除或改為 dev 專用。

6. **logout 只是用戶端登出，沒有伺服器端狀態**（不加 migration）：cookie 外洩時，在有效期內（預設 8 小時）可重放。停用帳號即時生效（`current_user` 每次檢查 `is_active`），這是唯一的伺服器端撤銷手段。
7. **使用者增修的稽核只是結構化 log**（`ddm_v2.audit.app_user`，另有 `simple login ok／rejected／logout` log；失敗只記員編長度與前 2 碼）。寫進 `workflow_audit_log` 需要 migration，本次不做。

## 部署說明（simple 模式）

- 必設：`DDM_AUTH_MODE=simple`、`DDM_SESSION_SECRET`（≥32 bytes 隨機）。production 另需 `ENV=production`；純 http 內網要設 `DDM_SESSION_COOKIE_SECURE=false`。
- 不可同時設 `AUTH_DEV_USER`（除非 `ENV=development`）。
- 反向代理：保留 `Host`；用 `uvicorn --proxy-headers --forwarded-allow-ips=<代理 IP>`；跨網域前端用 `DDM_ALLOWED_ORIGINS`。

## 後果

- 工作區與權限可以依登入者分開（ADR-047 步驟 5b 起依此過濾）。
- 既有 gateway／verify 部署不受影響；`/api/v2/me` 形狀不變。
- 使用者管理頁的新增表單成為開通入口；沒有「新增」之外的開通流程（無自助註冊）。

## 驗證

- `tests/unit/test_session_cookie.py`：簽章、驗簽、竄改、過期、非 ASCII／過長／bool exp、TTL、密鑰（長度、production）、限流（IP／員編門檻分開、LRU）、CSRF 白名單、JIT 開關、啟動警告與拒啟動（production、dev user＋非 development）。
- `tests/integration/test_simple_login.py`：登入成功／未開通／停用／空白／前後空白、cookie 竄改、過期、非 ASCII／過長（401 非 500）、me、logout（文件化：僅用戶端；停用即失效）、暴力限制（員編／IP 分開）、不讀 X-Username、關閉 JIT、dev 優先與 production 忽略、login／logout／一般請求 CSRF、錯誤碼、admin 事先開通與角色規則、最後一位 admin、重新開通、site_ids 驗證。
- `src/frontend/e2e/simple-login.spec.ts`、`users-add.spec.ts`：登入頁流程、登出、401 蓋上登入頁後回原畫面、使用者管理新增（皆 mock）。

> **追記（2027-01-02，登出前先問，PR #132 盲測後修正，實作決定）**：有未存檔或抽屜未套用的修改時，按「登出」先用共用的離開詢問（`shared/leaveGuard.ts` 的 `confirmLeave`）。按取消就不送 `POST /logout`，登入與修改都還在；按確定才登出並重載，瀏覽器不再問第二次。以前是先清掉登入才問，按取消後留在頁面卻已經登出，修改存不回去。登出失敗（後端回錯或斷線）時不重載，顯示「登出失敗，仍是登入狀態，請再試一次」，修改保留；回 401 表示登入早已失效，照登出成功處理。登出成功時一併清掉 sessionStorage 的上傳進度（`shared/uploadJobs.ts`）；上傳工作在後端照常跑完，草稿照樣出現，只是重新登入後不再顯示那一次的進度與失敗列清單。
