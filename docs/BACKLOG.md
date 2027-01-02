# docs BACKLOG — 缺口票

> **兩類票**（2026-09-21 起）：
> - **`BL-DOC-n` 文件缺口票**（WP-D1 盤點 → WP-D2 開票）：有程式、缺單一權威規格的區域。**不得現場編規格**
>   （只開票、領域索引誠實標「現況以程式為準」）；補 spec 需另行排程並經核准。
>   每票：領域、現況、影響、建議補的 spec 範圍。
> - **`BL-ENG-n` 工程票**：程式／UI 的已知缺陷或待統一項，開票是為了讓「另案」有編號可追。
>   每票：領域、現況、影響、建議做法、對應文件。
>
> 優先序由 Howard 裁定（2026-09-17）。

## BL-DOC-1（最高）— rule-set 生命週期規格
- 領域：`rule-set`
- 現況：`rule_set_service.py`（clone→改→發布→retired）、`synonym_service.py`（同義詞治理）、per-cycle `rule_set_id` 回放**只存在於程式與對話**；ADR-023 偏「詞彙治理」，無單一「rule-set 生命週期」spec。
- 影響：**「回放鐵則」（舊 worksheet 以釘版 rule_set_id 維持原值）沒有 spec＝那條鐵則只在程式與對話裡**；改到版本狀態機、synonym 唯一性、published 凍結時無權威可比對。
- 建議 spec 範圍：版本狀態機（draft/published/certified/retired）、clone provenance、`version_no` 配號序列化（advisory lock）、回放語義、synonym 正規化與唯一性（EN_LABEL_NOT_UNIQUE）、retired 閘門。

## BL-DOC-2（次之）— nlp/ lexicon／linking／routing 行為規格
- 領域：`nlp-compiler`（`nlp/**` 部分）
- 現況：`most_compiler`（policies/compile）有 ADR-033；但 `nlp/**` 20 檔（`lexicon.py`、`linking.py`、`routing.py`、`rule_based.py`、`normalization.py`、`quantities.py`…）**只有程式可讀**，AI 路徑行為無文件。
- 影響：AI 解析路徑（詞彙比對、連結、路由、規則式 planner）的行為與邊界只在程式，難審語意漂移。
- 建議 spec 範圍：lexicon 來源與正規化、linking 決策、routing（rule_based vs llm）門檻、quantities 解析與 QuantityPolicy 對接、與 engine_gate 的關係。

## BL-DOC-3（第三級）— motion-module／wi-set 規格
- 領域：`motion-module`
- 現況：`motion_module_service.py`（WI 大綱、實體化 from-module、reorder、range）、`wi_set_service.py`、`wi_context_service.py` **無專屬權威文件**（ADR-025 只談範本比對）。
- 影響：WI 兩層結構（WI⊃motion）在 worksheet 情境的實體化與版本語義無 spec。
- 建議 spec 範圍：module category（wi-template/action）、實體化與 wi_group 帶入、reorder/delete 的 SIMO 約束、版本與 TMU drift。

## BL-DOC-4（第三級）— auth-rbac 的 outbox／search 規格
- 領域：`auth-rbac`
- 現況：RBAC 有 `rbac-spec.md`＋ADR-019；但 `outbox_service.py`（R3b 事件與 review／save 同交易）、`search/**`（bge-m3 向量檢索）**無專屬文件**。
- 影響：outbox event 契約（claim/publish、payload schema version）與 search provider 邊界只在程式。
- 建議 spec 範圍：outbox event 型別與交易保證、claim_pending/mark_published 可見性、search port/adapter 契約與正規化。

## BL-DOC-5（第三級）— excel-import 流程細節規格
- 領域：`excel-import`
- 現況：ADR-013 僅骨架（2KB）；staging→submit、column_map、TARGET_FIELDS、profile 重用的細節散在 `import_service.py`。
- 影響：匯入兩階段流程與欄位對應規則無完整 spec。
- 建議 spec 範圍：staging schema、column_map 驗證（缺 description 擋）、TARGET_FIELDS（含 wi_group）、rule-set 缺庫時 fallback 的報告義務、profile 重用。

---

# 工程票（BL-ENG）

## BL-ENG-1 — offline 組內傳染兩份實作，統一為共用函式
- 領域：`lb-projection`（回寫 apply-offline）、`job-ux`（作業版 store）
- 現況：同一條「同 `countersignature` cub 或同 `worker_cub` wcub 一起翻 offline」的規則有兩份實作——後端
  `src/ddm_v2/services/v2/lb_writeback_service.py` 的 `_group_members()`（權威），前端
  `src/frontend/src/features/level-system/store.ts` 的 `toggleOffline()`（UX 即時回饋）。後端註解自述「規則與前端一致」，
  但一致性只靠人維護，沒有任何測試或守衛把兩邊綁在一起。
- 影響：任一側改了傳染規則（例如日後把 `segment` 或 `station_pin` 納入同組），另一側會靜默不同步：前端顯示的
  連動範圍與後端實際寫入的不一致，IE 勾選後看到的結果和畫面預期不同。
- 建議做法：把傳染規則抽成單一來源（後端純函式 ＋ 前端以相同輸入呼叫，或前端改為送出後以後端回應的 `propagated`
  為準、不自行預測），並補一條「兩側對同一組輸入得到相同傳染集合」的測試。
- 一併處理（2026-09-21 審查發現）：兩份實作的**比對判準本身**也不一致——後端 `_group_members()` 以原始字串比對
  `countersignature`／`worker_cub`，前端 store 走 `mappers.group_id` 的數值判準。即使規則文字一致，前後空白或
  `"01"` vs `1` 這類寫法差異就會讓兩邊算出不同的組。統一時要連判準一起定死（以哪一側為準需在票內裁定）。
- 對應文件：實作書 `LB_WRITEBACK_CONSUMPTION_IMPLEMENTATION_SPEC.md` §2 B6-2 與 §7 (f) 指向本票。

## BL-ENG-2 — 投影層「拋出例外」而非「收集 E 碼」
- 領域：`lb-projection`
- 現況：`src/ddm_v2/lb_projection/` 對部分 E 碼是直接 `raise`（`QuantityError`／`ToolResolveError`／
  `TmuDecompositionError`／`PrecedenceError`），不像其餘 E 碼收進 `ProjectionResult.errors`。`project_rows()` 只捕捉
  `PrecedenceError`。凡是呼叫投影的路徑都要各自防守：回寫件數基準已降級（`_units_baseline` 標
  `units_baseline=unavailable`）、apply-offline 的投影報告已降級（`report.status=unavailable`），但
  `GET /export/lb-report`、`GET /export/lb-csv` 對同一批 worksheet 仍會落成無信封 500。
- 影響：使用者存得進去的 worksheet 狀態（例如持工具列同時設 frequency>1 與 repeat>1、非整數 frequency）會讓
  匯出端點 500；每個呼叫端都要重複寫一次 try/except，漏一個就是 500。`export.py` 對 lb-report 宣稱的「永遠回報告」
  也因此不成立。
- 建議做法：把這幾類例外在投影層收成 E 碼（`ProjectionResult.errors`），讓「E 碼擋、不拋例外」成為單一規則
  （`QuantityError`／`ToolResolveError`／`TmuDecompositionError` 是真的會逃出去的三類；`PrecedenceError` 已在
  `project_rows` 內被接住轉成收集型 E，收斂時順手把那段 try/except 也收掉）；
  之後移除各呼叫端的防守性 try/except。**動到投影層必跑黃金驗收**（`tests/unit/test_lb_projection_golden.py`
  逐位元 34 列、`scripts/core_logic/run_all.py` 不受影響）。
- **完成條件要先裁決一件事（2026-09-21，lb-projection reviewer 提案，待 Howard 裁）**：實際逃得到降級路徑的是**三類**
  （`QuantityError`／`ToolResolveError`／`TmuDecompositionError`；`PrecedenceError` 在 `project.py` 內就被接住
  轉成收集型 E，服務端仍列著它只是縱深），而這三類**都攜帶確定的 E 碼**，所以 apply-offline 目前的降級
  等於「閘門跑不起來時放行」（fail-open）。reviewer 主張把 E 碼餵進
  `proj_errors`（約三行）即可整批 rollback ＋ 422 `LB_EXPORT_BLOCKED`（fail-closed）；Howard 在 2026-09-21 指定
  本輪維持降級 200。本票收斂時會**翻轉這個行為**，屬於使用者可見的變更，不得當成重構順手做掉——
  需 Howard 明示採 fail-open 或 fail-closed，並同步實作書 §7 (g) 與 UI 文案。
- **降級跳過的那一關，正好包含這個操作自己可能製造出來的 E**（2026-09-21 查證）：`E_OFFLINE_INCONSISTENT`
  是收集型，由 validator 在 `project_rows` 最尾端產生；三類拋出型例外全在它之前拋出，投影一拋例外
  validator 根本沒跑。而傳染與投影的分組判準不等價——傳染用 `countersignature` 原字串相等、投影的 group
  用 `cub\d+` 取出的數字，`"cub1"` 與 `"cub01"` 不互相傳染卻落進同一個 group。正常情況這一關會擋，
  降級時不會。機率低但路徑真實。（分組判準本身見 BL-ENG-1。）
- **收斂時必須守住的三件事（2026-09-21 lb-projection reviewer）**：
  (1) 不得改用 `report_status`／`report_errors` 這兩個 key 表達別的意思——既有歷史列會被誤讀；
  (2) 收斂後 `detail.projection_errors` 別再只留裸 code，否則新路徑保留的資訊反而比現在少；
  (3) `lb_writeback_service` 目前是**手抄**一份 `lb_projection/report.py` 的 `_err_dict`；那邊哪天加第 5 欄，
      這份持久化的複本會無聲落後、落差烙進歷史列。收斂時把 `_err_dict` 匯出共用。
- 對應文件：ADR-035（投影層 E/W 碼）、實作書 §7 (g) 與本票。

## BL-ENG-3 — 回寫產線視角把異常講成正常（五處，同一類）
- 領域：`job-ux`（`src/frontend/src/features/level-system/WritebackPanel.tsx`）
- 現況：
  1. `GET …/lb-writeback/latest` 的**任何**失敗（404／5xx／舊快照 422）都落到同一分支，畫面顯示
     「這份工序表還沒有產線平衡的實際結果」——把「讀取失敗」說成「還沒有結果」。
  2. 站別文案只看 `stations.length > 1` 就顯示「每站都有（通用步驟）」，非通用動作被排到多站時，會同時出現
     「每站都有（通用步驟）」與「⚠ 同一步驟被排到不同站」兩句互相矛盾的話。
  3. offline 動作的 `stations` 為空，`(stations[0] ?? 0) + 1` 算出 1，顯示成「排到第 1 站，0 個人做」——
     實際是離線先做、不排站。
  4.（2026-09-21 新增）apply-offline 降級時，`applied_report_reasons`（E 碼）**存了但畫面從不顯示**，
     作業者看得到「那一關沒跑」卻查不到原因。`levelSystem.plain.*` 已有這幾類 E 碼的中英可執行文案，
     缺的是把 code 接上去：但 `reasons` 目前只帶裸 code（`[exc.err.code]`），不帶 `wi_row_id`／params，
     直接餵 `plainDiag` 會渲染出 `{{step}}` 空洞殘句。要指路得先讓 reasons 帶上 `exc.err.wi_row_id`
     （後端已有、目前只寫進 log）。**2026-09-21 更新**：完整診斷已改為存進 `applied_rows.report_errors`
     並由 `latest`／apply 回應帶出（`{code, wi_row_id, message, params}`，形狀與 `plainDiag` 吃的
     `LbReportDiag` 逐欄相同，`stepOf` 直接傳 `WritebackPanel` 既有的 `label`）——**接線本身現在只差 UI**。
     接上去之前要先修一個既存的鍵名不匹配：`notices.ts` 讀 `params.freq`，投影層存的是 `params.frequency`
     （`lb_projection/quantity.py`），`E_TOOL_FRACTIONAL_FREQUENCY` 會渲染成「（目前 ）」。
     建議改 `params.freq ?? params.frequency`（加法、不動投影層、不必重跑黃金驗收）。
     另注意：此時 `GET /export/report` 本身也 500（BL-ENG-2），作業版的「要處理」清單同樣是空的——
     兩票要一起看才有完整的下一步。
  5.（2026-09-21 新增，**嚴重度最高的一處**）`JobsShell.tsx` 的預覽 `onError` **只有 422 會設 `previewError`**，
     其他狀態碼（含投影例外造成的 500）只 `setUpdating(false)`、**不清掉上一次成功的 `report`**。於是
     `ready===true`、`errCount===0` → 頂端顯示綠色 pill「可以交出」，且「儲存並交給產線平衡」按鈕是 enabled，
     按下去導向的 `/export/lb-csv` 對同一份工序表會落成 500。預設子檢視就是這個視角（產線視角要手動切）。
     **修法（job-ux reviewer 2026-09-21 提供，約 8 行、0 個新 i18n key）**：加 `previewUnavailable` state；
     `onSuccess` 清成 false；`onError` 的非-422 分支設 `setReport(null)` ＋ `setPreviewUnavailable(true)`；
     **`{!ready && !previewUnavailable && <preview-updating>}`**（這一行就是「會永遠停在更新中」的解——
     不加這一攔截才會卡住，不是不能修）；pill 加第三態 `pill-preview-unavailable`，可直接用既有但零引用的
     `levelSystem.jobs.preview.failed`（zh/en 都已存在）；匯出按鈕 `disabled` 加 `|| previewUnavailable`。
     reviewer 的評估：正常路徑逐位元不變，既有 e2e（`pill-ok`／`preview-updating`）不受影響。
     **注意**：預覽失敗不只源自 BL-ENG-2（DB 中斷、gateway 逾時、部署中都會），所以這個第三態是常設需求，
     不是 BL-ENG-2 的附屬品——修好根因後仍應保留。
- 影響：四者都讓異常看起來像正常狀態，IE 不會去查。這是同一類錯誤（顯示層沒有分辨資料的語意），分開修會東補西補。
- 建議做法：一次處理顯示語意——讀取失敗與「無快照」分開（沿用 ADR-034 catalog 的訊息）、站別文案改依
  `cross_station`／`is_general`／`offline` 決定、offline 用作業版既有的「離線先做」用語；並補 e2e 斷言三種狀態。
- 對應文件：實作書 §3 F2、§7 (d)(e) 與本票。

## BL-ENG-4 — 回寫五支端點沒有 RBAC 測試
- 領域：`auth-rbac`（`src/ddm_v2/api/routes/v2/lb_writeback.py`）
- 現況：五支端點的權限已依 ADR-019 標好（讀 viewer+、寫 `require_role("analyst")`），但整合測試一律以具權限的
  client 呼叫，沒有任何一支驗證「viewer 打寫入端點得 403」。權限裝飾被誤刪或誤改成 `current_user` 時，測試全綠。
- 影響：回寫是**會改別人工序表**的寫入路徑（apply-offline 直接改 `lb_tags.offline`），權限退化不會被擋住。
- **本輪已補（2026-09-21）**：`tests/integration/test_lb_writeback_endpoints.py` 加了兩組參數化測試——
  `fetch`／`import`／`apply-offline` 以 viewer 身分 → 403，`latest`／`snapshots` → 不得 403。突變驗證：
  把 apply-offline 的 `require_role("analyst")` 降成 `current_user` → 該測試轉紅。
  作法不需要新 fixture（票原本寫「主要成本是 conftest fixture」是錯的）：丟一個從未出現過的員編當
  `X-Username`，`current_user` 就 JIT 出 `roles=[]` 的 viewer（既有 pattern 在
  `tests/integration/test_i18n_review_mutations.py` 的 `_viewer_headers`）。
- **剩餘範圍**：其餘 v2 端點的 RBAC 覆蓋率未盤點；本票縮小為「把同一組 viewer 斷言推廣到其他寫入端點」。
- 對應文件：ADR-019、`docs/architecture/rbac-spec.md`。

## BL-ENG-5 — apply-offline 的留痕會被蓋掉、被刪掉，且「被 E 碼擋下」那條完全不留紀錄
- 領域：`lb-projection`（回寫）、`auth-rbac`（稽核）
- 現況（2026-09-21 lb-projection reviewer 逐行查證）：`applied_rows` 是**整份覆寫**的 JSONB，不是 append-only。
  1. **被蓋**：同一快照可被套用第二次（每次重算 `offline_diffs`，其他仍有差異的列仍在清單內）。
     「投影壞掉時套 A（unavailable）→ 修好後套 B（ok）」會把 `report_status`／`report_errors` 蓋成 ok／空，
     降級那次的紀錄與前端琥珀提示一起消失。
  2. **被刪**：`_enforce_retention` 按 `fetched_at` 刪第 10 筆以後的快照，**不看 `applied_at`**。
     再 fetch 10 次，「沒跑投影就套用」的證據連同 payload 一起刪掉。
  3. **擋下那條不留紀錄**：E 碼存在 → rollback ＋ 422，整件事**完全沒有紀錄**，且 `detail.projection_errors`
     只留裸 code。「jsonb 歷史現在不存、日後救不回」這個理由同樣適用於它。
- 影響：回寫是會改別人工序表的寫入路徑，而本 service **沒有任何 audit 寫入**（grep `audit|log_action|AuditLog`
  無結果），`applied_rows` 是唯一痕跡——而它會被蓋、會被刪。事後要問「這批 offline 是誰在什麼狀態下套的」答不出來。
- 建議做法：改用現成的 append-only 設施 `workflow_audit_log`（`services/v2/audit_service.py`，ADR-018 裁決 3
  「僅追加」）。**不是順手改**：`entity_type` 值域在 DB CHECK 裡，加值要走 migration，屬決策層級。
  `level_validation_runs` 不能代替（同 `input_hash` 直接回既有列，是內容鍵不是動作紀錄）。
- 對應文件：ADR-018（稽核）、ADR-036、ADR-019。

## BL-ENG-6 — 422 信封原樣回吐輸入值，缺 body 大小上限
- 領域：全域（`src/ddm_v2/api/error_handlers.py`）
- 現況（2026-09-21 資安審查實測，fastapi 0.141.1／pydantic 2.13.4）：`VALIDATION_ERROR` 的 detail 直接用
  `jsonable_encoder(exc.errors())`，pydantic 每筆錯誤都帶 `input`（原樣輸入值）。
  回寫 `apply-offline` 加了 `max_length=1000` 之後，1000 筆以內的天花板約 285 KB（最壞比例仍 60×：
  1000 個空字串 4 KB → 247 KB）；超過上限雖只剩一筆 `too_long`，但它的 `input` **是整份 list**——
  4 MB 請求換 3.9 MB 回應（1:1），100 MB 換 100 MB。全專案沒有 body 大小上限（uvicorn 未設，
  只有 `import_excel.py` 自己擋上傳檔 10 MiB），而 ADR-036 §4 的回寫又是不經 gateway 直連。
  同一支路由的 `import` 端點 `payload: dict` 也完全無上限。
- 影響：單一請求即可讓後端讀入整包 body 再序列化一份回吐，放大或等量；這是全端點共通面，不只回寫。
- 建議做法：在 `error_handlers` 截斷（留前 N 筆錯誤、砍過長 `input`）——一改全端點受益。
  **注意**：ADR-034 §D5 明寫 detail「原封不動」，所以這是**契約變更**，要 ADR 追記，不是順手改。
  另可在部署層（uvicorn／Traefik）加 body 上限，但掛 gateway 前不成立。
- 對應文件：ADR-034 §D5、ADR-036 §4。
- **2026-09-22 部分處置與更正**：`707d0c0` 讓 `_parse_int`／`_parse_bool` 的錯誤訊息改為限長（`_brief`），
  但該 commit 訊息寫「rows[] 共用同一 helper 一併受益」**不完全正確**——doc-sync 實測 `qty_scope`、
  `units[].units`、`contract_version` 的錯誤訊息仍原樣帶入輸入值（100 KB 輸入 → 約 100 KB 訊息；
  `contract_version` 的 `got` 還會出現在 detail 裡）。這幾處仍屬本票範圍。

## BL-ENG-7 — level 範圍展開無上界：11 字元的輸入可讓每次讀取吃掉數十 GB
- 領域：`most-engine`／`level-system`（`src/ddm_v2/most_engine/level.py`、`src/ddm_v2/schemas/v2/most.py`）
- 現況（2026-09-21 資安審查實測）：`_parse_level` 對 `a~b` 直接 `set(range(lo, hi + 1))`，**沒有跨距上限**；
  上游 `level` 在 schema 是裸 `str | None`（無 `pattern`、無 `max_length`），DB 是 `Text`。
  於是 `level="1~999999999"`（11 字元）存得進去、存檔不擋，之後**每一次**投影都會展開這個集合——
  實測 `1~5000000` 為 0.39 秒／294 MB，外推 `1~999999999` 約 57 GB／77 秒。
  同類的還有 `level='1/'*200000+'1'`（400 KB）可通過 `_parse_level` 與 R1–R9。
- 影響：任何 analyst 存一次，之後**每個 viewer** 呼叫 `lb-writeback/latest`（或任何走投影的端點）都會觸發，
  形同放在資料裡的定時炸彈；不需要重複發請求。ADR-036 §4 的回寫又是不經 gateway 直連。
- 建議做法：**需要 Howard 先裁一件事——合法 level 的上界是多少**（工程上 level 是動作層級，實務值遠小於 100）。
  裁定後兩邊一起收：schema 加 `pattern`／`max_length`（擋掉超長與超大數字），`level.py` 對跨距加明確上限並
  回既有的 `R7_LEVEL_FORMAT`。**動到 level → 必過 `PYTHONPATH=src python scripts/core_logic/run_all.py`
  （黃金 GM=28／CM=29）**，所以不是順手改。
- 一併緩解：同一個 pattern 也會擋掉 BL-ENG-5 提到的「400 KB message 進 jsonb 並每次回吐」（該處已先截到 500 字）。
- 對應文件：`docs/core-logic/`（level 規則）、ADR-036 §4。

## BL-ENG-8 — outbox 整合測試會被共用 dev DB 的既有資料擠掉（**2026-09-22 已修**）
- **結案說明**：Howard 2026-09-22 指示本輪修（「根因不是資料太多，是測試依賴全域狀態——和 fixture 佔固定 id
  是同一個病；不要用清 dev DB 解決」）。做法：測試以自己的 `run_id` 直接找到自己那筆，只把**自己那一列**的
  `created_at` 調到最前面，`claim_pending(limit=1)` 就確定領到它；發布後再領一次確認不會被領回。
  不清 DB 即綠（當時 dev DB 有 284 筆 pending），突變兩條皆紅（不調 created_at／`mark_published` 失效）。
- **留下的缺口（新發現，未處理）**：`tests/integration/test_outbox_api.py` 在 `domain_guard.py map` **零命中**——
  outbox（ADR-027）沒有登記在任何領域的 paths 裡，改它不會觸發任何 logic reviewer。
- 領域：`wi-workbench`／測試基礎建設（`tests/integration/test_outbox_api.py`）
- 現況（2026-09-21 查證）：`test_claim_pending_and_mark_published` 先建一筆事件，再 `claim_pending(db_session, limit=50)`
  然後從結果裡找自己那筆。共用 dev DB 目前有 **272 筆 `published_at IS NULL`** 的 outbox 事件，`limit=50`
  取的是最舊的 50 筆——新建的那筆永遠不在裡面，`assert len(ours) == 1` 得到 0。**現在就是紅的**，
  且與任何程式改動無關（在乾淨工作樹上同樣失敗，2026-09-21 以 `git stash` 驗過）。
- 為什麼會一直惡化：outbox 沒有消費端（publisher 卡在 ADR-027 R0 待裁），所以未發布筆數只增不減。
- 影響：一支與本功能無關的測試長期紅，會把「整合測試全綠」這個訊號廢掉——下一個人看到 1 failed 會習慣性略過。
- 建議做法（二擇一，屬測試設計決策）：(a) 測試改為只 claim 自己那筆（依 `run_id`／`id` 過濾後再 claim，
  或把 `limit` 提高到「保證涵蓋」不可行——資料會繼續長），(b) 測試自備乾淨的 outbox 範圍（例如在交易內先把
  既有 pending 標記為已發布——但本測試走 conftest 外層交易會 rollback，可行性要確認）。
  **不要用「清掉 dev DB 既有資料」解**（那是別人的資料；2026-09-18 已有前例）。
- 對應文件：ADR-027（outbox）。

## BL-ENG-9 — 件數聚合的三個「把不確定講成確定／靜默消失」
- 領域：`lb-projection`（`_motion_units`）、`job-ux`（`WritebackPanel`）
- 現況（2026-09-21 job-ux reviewer 查證，皆無測試覆蓋）：
  1. **多列 cyclic 值不一致時靜默取大**：`_motion_units` 對 `qty_scope=="cyclic"` 的列取 `max`，docstring
     假設「值相同」，但 parse 不檢查。LB 若回兩列 cyclic 且值不同，MOST 取大的那個並標 `units_source="cyclic"`
     ——UI 顯示成**確定值**。這正是「把不確定講成確定」。
  2. **部分標註 → 件數整個消失**：若一部分列有 `qty_scope`、而真正 cyclic 的那列沒有，會走進 cyclic 分支
     得到 `(None, None)`：UI 的件數整行不顯示，`unit_mismatches` 也跳過比對——失敗是靜默的。
  3. **`unit_mismatches` 有型別但沒有畫面**：`api.ts` 宣告了、`WritebackPanel` 不渲染、i18n 無對應 key。
     LB 件數與 MOST 投影 Q 不符時，UI 仍平鋪直敘「共 8 件」。對作業者而言，這比 cyclic／inferred 之分更關鍵
     （與 BL-ENG-3 同一類：顯示層沒有分辨資料的語意）。
- **lb-projection reviewer 的建議解（2026-09-21）：不是 422，是「不可判定」。** 422 的既有判準是「格式／值域錯、
  整份不可解讀」（D7 追記）；多列 cyclic 值不一致是**內容矛盾、不是格式錯**，回 422 會讓 IE 連站別／人／
  offline 差異都看不到——把局部不可信放大成整份不可用，與 D6 的 `units_baseline=unavailable`、D2／D7 的降級
  模式相反。LB 自己也是這個哲學（守恆檢查失敗時輸出 `units: null` ＋ WARN，唯讀端點不因資料缺陷整份失敗）。
  具體做法：件數判為不可判定（`units_total=None`，**不得標 `units_source="cyclic"`**），列入 `units_uncomparable`
  並加新 reason（如 `cyclic_conflict`／`partial_scope`）。**一併要修**：`units_uncomparable` 現在只在 MOST
  投影 Q>1 時才列，Q=1 或投影不可用時完全無聲。
- **另一個同源的不同步（2026-09-21 兩席各自指出）**：`LbRowPlacement` 這張正規化表**沒有 `qty_scope` 欄**。
  目前功能正確（`latest` 重新 parse `snap.payload`），但這張表已與 payload 不同步——日後有人改讀 placements
  算件數會無聲拿到錯答案。收斂時一併補欄或在表上標明「件數不得由此表推導」。
- 3 併入 BL-ENG-3 一起處理顯示語意。
- 對應文件：ADR-036 D6、實作書 §2 B4。

## BL-ENG-10 — LB `export_warnings` 尚未消費：MOST 會把「LB 丟掉的列」講成「沒有結果」（**2026-09-22 已消費**）
- **結案說明**：Howard 2026-09-22 給出消費規則後實作（ADR-036 D7／實作書 §2 B4）。丟列不再講成「未排入」——
  缺口保留原本的歸因、加旗標並補一句「也可能是沒送回來的那幾列之一」，頂端講「至多 N 步」；件數被 LB 降級時
  掛在該步驟上並帶 LB 工作項編號；未知 reason 降級為「原因無法辨識」並照常存快照；真機（LB HEAD）驗過三欄在且為空。
- **仍然存在的已知限制**（實作書 §7）：(a) 清單被截到上限時，第 50 筆之後被降級的步驟只會講成「LB 沒給件數」；
  (b) 丟列若只丟掉**已對上**的步驟的其中一列，該步驟會顯示成沒件數或站數偏少，而且不帶旗標（→ BL-ENG-14）。
- 領域：`lb-projection`（回寫消費）
- 狀態：**本輪不做**（Howard 2026-09-21：「LB 這輪還在做 export_warnings，這一輪不要動它，等 LB 的 §8
  定稿我再給你消費規則」）。開票只為留下已查證的事實，不要在拿到消費規則前自行實作。
- 現況（2026-09-21 主 context 於 LB repo 查證；**票面初稿寫錯，此處為更正版**）：LB 正本
  `MOST_INTEGRATION_INPUT_SPEC.md` 已宣告頂層 `export_warnings`「恆存在」（`units_degraded`／
  `dropped_rows`／`truncated`），**而且已經實作**（LB `bb0d340`，文件 `b90c611`；HEAD `1454b05` 上
  `git grep -c export_warnings -- src` 命中 3 檔，`writeback_use_case.py` 會組出並放進回應）。
  初稿寫「全 repo 零命中、尚未實作」是錯的。
  fixture 不帶這個欄位**仍然對**，但理由是 `106bf14` **早於** `bb0d340`，不是 LB 沒做——
  下次 re-vendor 就會開始帶（MOST parser 忽略未知頂層欄位，不會因此壞掉）。
- 影響：MOST 端**完全沒有解析**這個欄位。LB 若丟掉某些列，MOST 會把它們算進 `missing`，UI 講成
  「這一步沒有產線平衡結果」——真相是「LB 有結果、只是被丟掉了」。**合理但錯誤的故事**，
  屬 BL-ENG-3／BL-ENG-9 同一類。
  至於 `units_degraded`：LB 對違反 ADR-008 D3 的列**把 `units` 降成 `null`** 並登記在該清單
  （`writeback_use_case.py` 的 `_units_if_valid`：「Degrade, do not Fail-Fast」），所以 MOST 這邊
  讀到的是「LB 沒給件數」→ 走 `units_uncomparable`／推算退路，**不會顯示一個錯的件數**。
  初稿寫「會被當成正常值顯示」也是錯的——真正的損失是**不知道為什麼沒有件數**。
- 建議做法：等 LB §8 定稿 → Howard 給消費規則 → 解析並在 UI 分辨「沒有結果」與「被丟掉／被降級」，
  同時在實作書 §7 把這條已知限制撤下。
- 對應文件：LB `MOST_INTEGRATION_INPUT_SPEC.md` §8、實作書 §7、ADR-036 D6。

## BL-ENG-11 — `latest` 只按 `fetched_at` 排序、沒有 tiebreaker
- 領域：`lb-projection`（回寫快照）
- 現況（2026-09-22 寫整合測試時撞到）：`lb_writeback_snapshots.fetched_at` 是 `server_default=now()`——
  PostgreSQL 的 `now()` 是**交易開始時間**。同一個交易內存兩筆快照，兩者時間戳完全相同，
  `latest()`、`list_snapshots()`、`_enforce_retention()` 都只按 `fetched_at` 排序，於是「最新」是任意一筆。
- 影響：正式環境每個 HTTP 請求各自一個交易，**目前不會發生**；但整合測試（conftest 外層交易）會，
  而保留策略刪錯一筆就是資料遺失。這是潛在缺陷，不是現在的故障。
- 建議做法：排序加 tiebreaker（例如 `id` 或單調序號），或 `fetched_at` 改由應用端 `clock_timestamp()`／
  `datetime.now()` 給值。三處排序要一起改。
- 本輪處置：整合測試改為每個情境各用一份工序表，繞開而不依賴它。

## BL-ENG-12 — 回寫產線視角把「不屬於這份工序表的 LB 列」畫得跟正常列一樣（標籤 `00000000`）
- 領域：`job-ux`（`WritebackPanel.tsx`）
- 現況（2026-09-22 job-ux reviewer 從截圖發現，**既有行為**、非本輪造成）：`diff.motions` 含 unmatched 的 motion
  （LB 有、MOST 沒有），而步驟標籤查不到時以 id 前 8 碼當標籤——合成 id 就是一整排 `00000000`，旁邊照常顯示
  「排到第 N 站，1 個人做」。不屬於這份工序表的結果看起來跟正常步驟一模一樣。
- 影響：作業者會以為那是這份工序表的步驟；與 BL-ENG-3 同一類（顯示層沒有分辨資料的語意）。
- 建議做法：unmatched 另成一區並講明「產線平衡這份結果裡有 N 個步驟不屬於這份工序表」，或預設收合。

## BL-ENG-13 — 領域守衛的 glob 一寬一漏
- 領域：agent-team（`docs/agent-team/domains.yaml`）
- 現況（2026-09-22 auth-rbac reviewer）：(a) auth-rbac 的 `src/frontend/src/shared/**` 太寬，i18n 資源檔也算進去——
  本輪 auth-rbac 的命中是誤命中；(b) 反過來，`tests/integration/test_outbox_api.py` 等 outbox／RBAC 的整合測試
  **沒有任何 glob 覆蓋**（outbox＝ADR-027 未登記在任何領域），改了它不會觸發任何 logic reviewer。
- 建議做法：auth-rbac 收窄為 `shared/api/**`、`shared/types/**`、`shared/auth/**`；outbox 登記領域並把對應整合測試納入。
  動到 agent 設定，要跑 `check_agent_config.py`。
- 公版票形（2026-10-24 起）：[tickets/BL-ENG-13/ticket.md](../tickets/BL-ENG-13/ticket.md)；狀態以該票 state.yaml 為準，本條目不同步狀態（過渡形）

## BL-ENG-14 — 偵測「已對上的步驟被 LB 丟掉其中一列」
- 領域：`lb-projection`
- 現況（2026-09-22 lb-projection reviewer 的建議解③，本輪未做）：LB 丟掉的列若屬於一個仍有其他列回來的步驟
  （例如工具三列只丟了 cyclic 列），該步驟照樣 matched，只是顯示成「LB 沒給件數」或站數偏少，**而且不帶
  「可能被丟」的旗標**——目前的旗標只加在整步都沒回來的缺口上。
- 建議做法：用 MOST 自己投影出的每步列數（非 general）比對聚合後的 `task_ids` 數，不必用到 LB 的 id（§8 禁止）。
  需要投影提供新資料、diff 新增一類，§8 不要求，屬新能力。

## BL-ENG-15 — AI 外送預算的日界線改按廠區時區（延後）
- 領域：`nlp-compiler`
- 狀態：延後（Howard 2026-11-20：使用者少，先讓功能打通，預算規劃之後再做）。
- 2026-11-23，ADR-038 追記：每日預算已決定為 10,000 次（[ADR-038](decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D7；原 2000）。其餘延後事項不變。
- 現況（2026-11-20，ADR-037 D8 守門 `ai_integration/guard.py` 落地時記錄）：每日預算的「日」＝UTC 日，計數在 MOST 單程序記憶體內（重啟歸零）；
  多 worker 時預算會乘上 worker 數（共用計數留 S5）。預算是全域一份，不分廠區。
- 影響：有國外工廠，UTC 日界線對各廠不是當地午夜，各廠「今天」的預算會在當地上班時段中途歸零；若預算全域共用，一個廠區用量大會耗掉其他廠區的額度。
- 建議做法（只列選項與待決問題；已給方向見下，其餘**尚未決定**）：
  - 廠區時區從哪裡取：site／廠區資料新增時區欄、部署設定的對照表，或其他來源？
  - 預算按廠區分開，或維持全域一份、只改日界線？若全域，日界線用哪個時區？
  - 與 S5 多 worker 共用計數的關係：共用計數的儲存（DB、Redis 等）決定後，日界線與廠區維度要一起設計，避免做兩次。
  - 若新增欄位或設定，須走加法演進（ADR-011）。
- 已給的方向（重新啟動時作為起點，不是已實作的決定；Howard 2026-11-20）：
  - 廠區時區：`sites` 表新增 `timezone` 欄（IANA 名稱），走加法演進（ADR-011）。
  - 查不到時區時：拒絕外送並降級為 `rule_based`，建議用獨立 upstream_code（例如 `SITE_TIMEZONE_MISSING`）。
  - 日界線為當地 00:00，不以班別為界。
  - 一人不會屬於多個廠區，請求的廠區取使用者所屬廠區。
  - 仍待決：預算是否按廠區分開、每廠額度。
- 計數儲存（**已知且接受的偏差**，Howard 2026-11-20）：Howard 估計部署為 2 到 4 個 worker，現行「單程序記憶體計數」在正式環境會讓預算變成約 2 到 4 倍，且重啟歸零。因為使用者少，本次先接受這個偏差。建議重新啟動時改用 DB 計數，並與廠區維度一起設計。
- 對應文件：[ADR-037](decisions/ADR-037-ai-service-integration.md) D8、[實作計畫](roadmap/ai-service-integration-plan.md) S5。

## BL-ENG-16 — AI 外送的每日預算沒有每人上限，單一使用者可用光全站額度（延後）
- 領域：`nlp-compiler`
- 狀態：延後（Howard 2026-11-20：使用者少，先讓功能打通，預算規劃之後再做）。
- 2026-11-23，ADR-038 追記：每日預算已決定為 10,000 次（[ADR-038](decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D7；原 2000）。其餘延後事項不變；下方「預設 2000 ÷ 30，約 67 分鐘」為原文，改 10,000 後約 333 分鐘。
- 現況（2026-11-20，ADR-037 D8 守門 `ai_integration/guard.py` 落地時記錄）：每日預算是全域一份，每人只有每分鐘上限。單一已認證使用者以每分鐘上限持續送出，
  約 `daily_budget ÷ per_user_per_minute` 分鐘（預設 2000 ÷ 30，約 67 分鐘）即可用光全站當日額度。
- 影響：跨使用者阻斷，其他人當日的 AI 解析都降級為 `rule_based`。需已認證且持續大量操作才會發生；人工建表不受影響。
- 建議做法（只列選項與待決問題；Howard 2026-11-20 的傾向見下）：
  - 加每人每日上限？數字多少，是否依角色而異？
  - 全域預算保留一部分給未超量的人？保留比例多少？
  - 與 [BL-ENG-15](#bl-eng-15--ai-外送預算的日界線改按廠區時區延後)（日界線與廠區預算拆分）一起決定，避免做兩次。
  - 若新增設定，須走加法演進（ADR-011）。
- Howard 2026-11-20 的傾向：
  - 不做每人每日上限（使用者少、風險低），等真的有人用光全站額度再開。
  - 「保留一部分全域預算給未超量的人」不做（複雜、效果類似）。
- 對應文件：[ADR-037](decisions/ADR-037-ai-service-integration.md) D8。

## BL-ENG-17 — ai_service 的 slot code enum 是 MOST rule-set 的複本
- 領域：`nlp-compiler`
- 性質：**需跟 ai_service 團隊協調**（本票有一半的選項在 ai_service 端）。
- 現況（2026-11-22，S3 PR-A 時記錄）：ai_service 的 `packs/most/schemas/wi-motion-parse.schema.json` 用 enum 釘死 `ruleset_MINIMOST_FACTORY_V2` 的 code 清單
  （見該 schema 註解與 ai_service `docs/specs/e2e-wi-motion-poc.md` §3.2）。bundle 不可變，換 prompt 或 schema 就是新 bundle code。
  ai_service 的 context 白名單只有 `part_id`／`station`／`stage`，MOST 無法在請求時帶「允許的 code」。
  MOST 的契約測試目前只釘 schema 的 sha256，不比對 enum 內容。
- 影響：MOST 改 rule-set 版本時，ai_service 要另發 bundle，否則 AI 會選到已不存在的 code。MOST 端 mapper 會標 `unknown_code` 並置空，所以不會算錯，
  只會變成建議無效、需人工補。ADR-037 §4 已記「rule-set 改版後 bundle 內的 code 清單要另行更新」。
- 建議做法（只列選項與待決問題，尚未決定）：
  - 等 ai_service 支援動態 enum，或允許消費端在請求時帶入允許的 code？（需 ai_service 團隊排程；context 白名單也要跟著改。）
  - MOST 端加契約測試，比對 ai_service schema 的 enum 與目標 rule-set？（只擋漂移，不解決根因；測試要能讀到 ai_service 的 schema，來源與版本怎麼取待決。）
  - rule-set 發布流程是否要加「通知 ai_service 發新 bundle」的檢查點？
- 對應文件：[ADR-037](decisions/ADR-037-ai-service-integration.md) §4。

## BL-ENG-18 — `rule_plan_adapter` 的來源映射對未知來源 fail-open
- 領域：`nlp-compiler`
- 現況（2026-11-22，S3 PR-A 時記錄；既有行為，不在 PR-A 範圍）：`src/ddm_v2/nlp/rule_plan_adapter.py` 約第 122 行
  `_SOURCE_MAP.get(c.source, "synonym_exact")` 對未映射的來源預設成 `synonym_exact`，而 `routing._eligible_auto` 唯一接受的來源就是 `synonym_exact`。
  `_CANDIDATE_SOURCE_TO_LEGACY`（約第 289 行）也沒有 `ai_service`。
- 影響：目前 AI 候選不經過這個 adapter，所以不會發生。若日後有路徑讓 `ai_service` 候選經它，會被當成最高信任來源。
- 建議做法（只列選項與待決問題，尚未決定）：
  - 預設改成 `default`，或對未映射來源丟錯？（丟錯會讓未預期的來源在執行期失敗，需確認既有呼叫端不會觸發。）
  - 補 `ai_service` 的映射測試（斷言它不會變成 `synonym_exact`）？
  - 兩個映射表是否改成「新增 `CandidateSource` 值時測試強制補映射」？
- 對應文件：[ADR-037](decisions/ADR-037-ai-service-integration.md) D3。

## BL-ENG-19 — worksheet 路由沒有站點層級的存取控制（延後）
- 領域：`auth-rbac`
- 狀態：延後（Howard 2026-11-22：權限由未來的統一平台重新設計 RBAC／ABAC，MOST 現階段不發明站點權限模型）。
- 現況（2026-11-22，S3 nl-draft 路由接線時記錄）：MOST 所有 worksheet 路由都沒有站點層級的存取控制。`app_users.site_ids` 只在 admin 管理使用者與稽核查詢過濾時用到；任何登入的 analyst 都能讀改任何廠區的 worksheet。
  `nl-draft` 重播會回 `cached`／`cached_run_id`，理論上可探測別人是否用過某句語句（需先知道 worksheet UUID）。
- 影響：有國外工廠，跨廠區的讀改是否允許是業務決定，尚未做出。
- 建議做法（只列注意事項，不是設計）：
  - 若統一平台來不及而需要暫時做，必須所有 worksheet 路由一起做，不得只在單一路由加，否則權限不一致。
  - 角色判斷只用 `CurrentUser.has`／`require_role`，平台接手時只換這一層。
- 對應文件：[rbac-spec](architecture/rbac-spec.md)、[ADR-037](decisions/ADR-037-ai-service-integration.md) D7。

## BL-ENG-20 — 工作區暫停送 nl-draft review 事件，學習迴圈需改由後端產生
- 領域：`nlp-compiler`、`wi-workbench`
- 現況（2026-11-24，W4 時記錄）：W4 移除 `AiDraftPanel`（「採用到編輯器」）後，前端不再送 `nl-draft` 的 review 事件。原本那是 AI 解析結果被人採用、修改的回饋來源，現在沒有路徑送，學習迴圈暫停。
- 影響：`ai_review` 沒有新的採用／修改紀錄，之後依這些紀錄調整同義詞或候選排序的作法拿不到新資料。不影響 TMU 計算與草稿寫入。
- 建議做法：後端在 `commit_drafts`（草稿寫入工時表）時，以草稿的 `ai_parse_run_id` 與最終 content（人確認、修改後寫入的內容）產生 review 事件；前端不補送。需先確認 review 事件的欄位對得上草稿的 `ai_candidates`／`parse_snapshot`，以及手動與 `rule_based` 草稿是否產生。
- 對應文件：[ADR-038](decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D3（W4 追記）、[ADR-037](decisions/ADR-037-ai-service-integration.md) D4、[交付計畫](roadmap/adr-038-delivery-plan.md)〈決策紀錄〉。

## BL-ENG-21 — 匯入的範本採用（ADR-025 D10）搬進工作區
- 領域：`excel-import`、`wi-workbench`
- 現況（2026-11-24，Howard 選 A）：標頭「匯入 Excel」改為打開工作區的整份上傳，每列解析成草稿、確認後才寫入工時表。舊的「範本採用後直接寫進工時表」流程（`ImportModal` 的 `submit` 模式、`MatchPanel`、`POST /imports/{id}/submit`）沒有畫面入口了；程式與端點保留。對應的 e2e（`d10-import-match.spec.ts`）一併移除。
- 影響：使用者暫時不能在匯入時逐列採用範本建議。解析器的 L0 範本提示（`nlp/linking.py`）仍在用 `motion_templates`，所以範本資料仍有作用（ADR-038 D4）。
- 建議做法：工作區上傳在欄位對應後顯示採用面板；被採用的列由後端用範本 cycle 建草稿（`source=imported`、帶 `import_row_id`、`parse_snapshot.complete=true`、記範本 id），其餘列交給 parse job。parse job 對「已有範本草稿」的列不取代（現有規則：有人動過才保留，範本草稿要明確標記為保留）。恢復 D10 的 e2e。草稿若需新旗標或來源值，走加法演進（ADR-011）。
- 對應文件：[ADR-025](decisions/ADR-025-import-template-matching-p2.md)、[ADR-038](decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D3（W5 追記）、[交付計畫](roadmap/adr-038-delivery-plan.md)。

## BL-ENG-22 — 清理只被已移除畫面使用的 i18n 鍵
- 領域：`i18n`、`motion-module`
- 現況（2026-11-24，W6，依審查建議，Howard 授權）：W6 移除工作台（`workbench-v3`）與 WI 專案畫面後，只被這些畫面使用的 i18n 鍵（`workbench.wiOutline`、`inspector`、`slot`、`nl`、`wiSet` 等）暫留。`workbench.wiEditor` 的插入相關鍵已在 W6 PR 刪除。
- 影響：zh-TW／en 檔有無人引用的鍵，增加維護與翻譯負擔；不影響行為。
- 建議做法：用 grep 掃出前端程式未引用的鍵，zh-TW 與 en 同時刪除，保持 key 集合對稱（ADR-032）；刪前確認沒有動態組鍵的引用。
- 對應文件：[ADR-038](decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D4（W6 追記）、[交付計畫](roadmap/adr-038-delivery-plan.md)。

## BL-ENG-23 — compile 沒有 GM 第二個 B（s4）的位置，AI 的 b4 被丟
- 領域：`nlp-compiler`
- 現況（2026-11-24，ai_service A3 回覆後，依審查建議，Howard 授權）：GM 的 s4（第二個 B）在 MOST compile 沒有位置，只有一個 B 參數（`b1`）。真實量測中 AI 回的 `b4` 被 plan adapter 丟棄 22 次（`plan_adapter._dropped_slots`，`dropped` 中 `a1:b4`）。ai_service 確認代碼清單與 V2 一致，所以不是清單同步問題，原歸因已更正。
- 影響：AI 建議的第二次彎腰（`b4`）不進草稿，人要自己補；不影響 TMU 計算正確性（被丟的值不進計算）。
- 建議做法：評估 compile／plan 加 `b4` 的參數與 plan adapter 對應。會動 `nlp-compiler`，需過黃金 `run_all.py`（GM=28／CM=29）與 compiler 單元測試；契約或 plan JSON 變動走加法演進（ADR-011）。
- **追記（2026-12-10，ADR-040，Howard 核可）**：於 [ADR-040](decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) 一併評估（同批 ai_service 與 compile 變動）。
- 對應文件：[ai-service-integration-plan](roadmap/ai-service-integration-plan.md)〈真實量測〉落差 2、[ADR-037](decisions/ADR-037-ai-service-integration.md) D3。

## BL-ENG-24 — 升級 pytest 9＋pytest-asyncio，移除 PYSEC-2026-1845 豁免

- **現況**：`requirements-dev.lock` 的 pytest 8.4.2 有 PYSEC-2026-1845（`/tmp/pytest-of-{user}` 可預測，同機其他本機使用者可 DoS／提權），修正版 9.0.3 超出 `pyproject.toml` 的 `pytest>=8.3,<9.0`。`.pip-audit-ignore` 具名豁免，2026-12-04 複查後延到 REVIEW-BY 2027-01-31。
- **要做**：放寬到 pytest 9、確認 pytest-asyncio 相容版本，`./scripts/lock_deps.sh --upgrade-package pytest` 重鎖；unit、integration、contract 全跑過；移除豁免。
- **時機**：ADR-038 12 月底上線後，2027-01-31 前。
- **出處**：2026-12-04 CI 依賴稽核因豁免到期變紅（PR #37）。

## BL-ENG-25 — 後端擋「只能在該線別最新版核准」（已完成 2026-12-09）

- **現況（原）**：「只能在該線別最新版核准／退役」只在前端判斷，後端 `publish_worksheet` 只檢查 `status=draft`，直接打 API 可核准舊版。
- **結果（2026-12-09，依審查建議，Howard 授權）**：
  - `POST /worksheets/{id}/publish` 在鎖工時表列之後，檢查該版是否為同 SKU＋同線別（`coalesce(model_label,'')`，NULL 與空字串視為同一線別）的最新版（`created_at desc, id desc`，與工時表清單代表版及前端判斷一致）。不是就回 409 `WORKSHEET_NOT_LATEST`，detail 帶 `latest_worksheet_id`、`latest_version_no`。
  - **退役不限最新版**：審查指出核准新版不會自動退役舊的已核准版，若退役也限最新版，舊的已核准版會永遠退不掉。前端步驟 4 的退役同步改為不限最新版。
  - 測試：`tests/integration/test_publish_latest_only.py`。
- **仍有的已知狀況**：同一線別可先後核准 v1、v2（各自在核准當下是最新版），結果同時有兩個已核准版。是否在核准時自動退役舊的已核准版，已併入 BL-ENG-26 評估，待 Howard 裁決。
- **對應文件**：[ADR-039](decisions/ADR-039-worksheet-centered-flow.md) D5（U4 追記與 BL-ENG-25 追記）。

## BL-ENG-26 — 「送核」狀態，讓首頁「待核准」只列真正送核的工時表

- **現況**：系統沒有「已送核」的概念。首頁「待核准」卡列的是所有草稿（含還在編輯的），approver 以上才看得到、點了開到步驟 4。
- **要做**：若要真正的待核准清單，需新增「送核」動作與狀態。這是狀態機決策，需 Howard 核可，可能要新開 ADR；定案後再改 `GET /api/v2/cases` 與首頁卡的篩選。
- **一併評估（BL-ENG-25 衍生）**：核准時是否自動退役同線別舊的已核准版。現況同一線別可先後核准 v1、v2 而同時有兩個已核准版（退役不限最新版，可手動退）。需 Howard 裁決，同屬狀態機決策。
- **時機**：12 月底上線後評估。
- **對應文件**：[ADR-039](decisions/ADR-039-worksheet-centered-flow.md) D2、§5（U5 追記）。

## BL-ENG-27 — AI／匯入寫入的列沒有物件詞彙，自動算距離用不到（已處理 2026-12-11）

- **處理結果（2026-12-11，ADR-040 V2／V3／V6 落地後驗收，依審查建議，Howard 授權）**：AI 與匯入的列已連到詞彙（候選或既有），可歸區與算距離。剩餘是 AI 沒給位置的列，需人工填距離或標「此動作無距離」。驗收數字見 [delivery-plan](roadmap/adr-038-delivery-plan.md)〈整體驗收〉驗收二。以下為原票內容。

- **現況（2026-12-10，整體驗收，Howard 授權）**：驗收庫 46 列（AI 與 Excel 匯入寫入）的 `object_vocab_id`、from、to 全為空，0 筆有值。步驟 2「這份 WI 用到的物件」因此是空的，算不出任何距離建議，只能逐列標「此動作無距離」。ADR-038 D5 的自動算距離對 AI／匯入的列實際用不到。
- **要做**：二選一，需 Howard 決定。(a) 寫入工時表時，把 AI 的 object／from／to 文字連到詞彙（可用既有 nlp 連結）。(b) 在步驟 2 讓人逐列指定物件。
- **追記（2026-12-10，ADR-040，Howard 核可）**：由 [ADR-040](decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) 處理（V2–V3、V6）：候選物件、步驟 1 物件歸區、ai_service from／to 欄位。
- **時機**：12 月底驗收的主要缺口。
- **對應文件**：[ADR-038](decisions/ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5、[delivery-plan](roadmap/adr-038-delivery-plan.md)〈整體驗收〉。

## BL-ENG-28 — 打開步驟 3 就產生「未存檔」，不改任何東西也得先存才能核准（已處理 2026-12-11）

- **處理結果（2026-12-11，依審查建議，Howard 授權）**：查證後，只有步驟 3 的自動整理（baseline）真的套用時才會產生未存檔；已整理過的工時表打開步驟 3 不會。自動整理的結果要存檔才能通過核准的 level 檢查，所以**不重設 baseline**。改為步驟 4 在「只有工序關係沒存」時指回步驟 3，並換提示文字。以下為原票內容。

- **現況（2026-12-10，整體驗收，Howard 授權）**：只是打開步驟 3（Level 頁）就會把 level 整理過一次，狀態列變「有未存檔的修改」。使用者沒改任何東西，也得在步驟 3 按儲存才能在步驟 4 核准。
- **要做**：開頁的自動整理不算使用者修改（整理後重設 baseline），或步驟 4 直接提示要先存。
- **對應文件**：[ADR-039](decisions/ADR-039-worksheet-centered-flow.md) U3、[delivery-plan](roadmap/adr-038-delivery-plan.md)〈整體驗收〉。

## BL-ENG-29 — 句中數量的辨識太窄（已處理 2026-12-11 的部分＋待決定的部分）

- **現況（2026-12-11，Howard 核可）**：ai_service 翻譯問題（「16 條」）引出：Excel 數量權威（ADR-037 D6）判斷句中數量時，只認 顆／件／個／次／xN、中文數字只到十、不認英文；「16 條 DIMM」配 Excel 16 會落到規則 4 交 IE。
- **已處理（2026-12-11）**：新增 `nlp/quantities.extract_item_counts`（只給 Excel 數量歸屬用）：
  - 量詞：顆件個次條支片根組套台只枚粒張塊盒包對雙。
  - 中文數字 1–99；含「百」的不猜，走規則 4。
  - 英文「16 DIMMs」「12 pcs」「3 times」「x4」（中文緊貼數字也認得）。
  - 排除序數（第一台、第十六台、第16台）、「組裝／組合／組件」、距離與重量等單位（cm、kgs、grams…）。
  - `extract_counts` 刻意不改（它進編譯器的證據判讀，另一票處理）。
  - `_LOOSE_COUNT`（清單外量詞的保守偵測）擴充，命中仍交 IE。
  - 規則 1–4 本身不變；次／times／xN 仍是重複次數、不綁物件。
- **待決定（Howard）**：單句與手填輸入要不要也套數量規則（例「拿 16 條 DIMM」自動把頻率設 16）。目前單句與手填沒有數量規則，頻率預設 1，ai_service 也不收不回數量（ADR-037）。
- **對應文件**：[ADR-037](decisions/ADR-037-ai-service-integration.md) D6 與 W3b 追記。

## BL-ENG-30 — 改草稿與「確認全部」「算距離」同時發生時可能死結

- **領域**：`worksheet`
- **現況**（2027-01-01，審查發現並**實測重現**，既有問題）：`PATCH /worksheet-drafts/{id}`、「略過提示」（`dismiss-hint`）與「已核對」（`reviewed`）先鎖草稿列、再寫處理紀錄（外鍵檢查要鎖工時表）；`work-rows/confirm` 與 `drafts/compute-distances` 先鎖工時表、再鎖草稿。兩邊同時跑會互等，資料庫會中止其中一個。
- **影響**：其中一個請求失敗並整筆回滾，資料不會壞；使用者要再按一次。`adopt-object-count` 用 `FOR NO KEY UPDATE` 鎖工時表，已避開。
- **建議做法**：確認與算距離也改用 `FOR NO KEY UPDATE`，或 PATCH、略過提示、已核對先鎖工時表；加並行測試。
- **對應文件**：[ADR-041](decisions/ADR-041-six-step-flow-and-row-lifecycle.md) §2.6、[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md) 2027-01-01 追記。

## BL-ENG-31 — 草稿 PATCH 整份覆蓋、沒有版本檢查

- **領域**：`worksheet`
- **現況**（2027-01-01，審查發現，既有問題）：PATCH 送整份 `content`，後端不檢查畫面看到的是不是最新版。前端用畫面上的舊內容組出整份再送的有三處：草稿抽屜、步驟 4「用工具鎖 N 顆」的兩個鈕、批次「此動作無距離」。
- **影響**：兩個分頁或兩個人同時改同一列，後送的會蓋掉先送的。例：採用的次數被改回 1；批次標「無距離」蓋掉另一個分頁剛改的距離或格位；另一個分頁重算後，本分頁用舊內容套用，會把舊距離寫回去，這時 A 格的值與重算結果不同，下次重算會被標成人工填的（`manual`）而保留，之後不再自動更新；舊內容裡的「已確認」（`confirmed`）也會蓋回來，已經算不出距離的列就這樣通過確認。建立草稿的 API（`POST /worksheets/{id}/drafts`）也接受 `distance_status=confirmed`，同樣不檢查有沒有真的算過。工時表整份存檔（`PUT /worksheets/{id}`）的新列也接受用戶端自帶的 `confirmed`（2027-01-02 補記）。同一個分頁內已擋住：重算距離時抽屜不能套用；草稿的 PATCH 還沒回來時，那一列的抽屜，以及表上的採用、略過、批次、確認全部都鎖住。沒擋住的是另一個分頁或另一個人。
- **建議做法**：PATCH 帶 `updated_at`（或版本號），不同就回 409 並重讀；批次與單鍵動作改送只含要改欄位的請求。加法演進，舊呼叫端不帶時照舊。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md) 2027-01-01 追記〈已知限制〉。

## BL-ENG-32 — 先標「手動」、後來算不出距離的列，A 被清成 0 仍可寫入（已處理 2027-01-01）

- **處理結果（2027-01-01，Howard 裁決 Q4＝A）**：重算時取消距離狀態並擋下確認，直到人補歸區，或自己填距離並重新標示；人填的值保留，人看過後再標「手動」就不再取消。規則見 [ADR-040](decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) V3 同日追記。以下為原票內容。

- **領域**：`worksheet`
- **現況**（2027-01-01，審查發現，既有問題）：草稿算出距離後，人把狀態標成「手動」；之後改了歸區，變成算不出來，重算會把系統填過的 A 格清成 0，狀態仍是「手動」。
- **影響**：確認全部不會擋，這一列以 A＝0 寫入工時表，工時偏低，畫面上看不出來。
- **建議做法**：由 Howard 選一個：A 收回距離狀態並擋下，要人再看；B 保留原來的距離值。改 `draft_distance_service.compute_draft_distances`。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md) 2027-01-01 追記 Q4。

## BL-ENG-33 — 同一句有大量不同的長名稱時，判讀數量較慢

- **領域**：`worksheet`
- **現況**（2027-01-01，審查發現）：`object_count_plan` 把同一句所有列的名稱組成一個比對樣式，逐字比對句子。名稱種類多、又長時，時間隨「名稱總長 × 句子長度」增加。
- **影響**：只影響極端資料（一句拆出數百列、每列名稱都不同），步驟 4 的清單會變慢；結果不會錯。
- **建議做法**：先用「名稱有沒有出現在句子裡」篩掉不可能的名稱，再組樣式；加時間測試。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md) 2027-01-01 追記。

## BL-ENG-34 — 登入過期後換人登入，前一個人的畫面狀態沒有清掉

- **領域**：`auth-rbac`
- **現況**（2027-01-01，審查發現，既有問題）：畫面狀態存在同一分頁的 store（目前的工時表、步驟、未存檔的列、存檔失敗的通知），Excel 上傳記錄存在同一分頁的 sessionStorage（`ddm.workspace.upload.*`）。登入過期後在同一分頁換另一個人登入，不重新整理就不會清掉；PR #132 複查再次確認仍看得到上一位的工時表與上傳記錄（按「登出」的路徑已會清掉）。
- **影響**：後登入的人可能看到前一個人未存檔的修改或失敗通知，也可能把那些修改存出去。後端仍依登入者檢查權限。
- **建議做法**：登入的員編和上次不同時，清掉工作區相關的 store、查詢快取與上傳記錄（`shared/uploadJobs.ts` 的 `clearUploadJobs`）並重新載入頁面。
- **對應文件**：[ADR-048](decisions/ADR-048-simple-employee-login.md)。

## BL-ENG-35 — 「AI 拆成多列」的次數提醒要逐列按「略過」

- **領域**：`wi-workbench`
- **現況**（2027-01-01，審查發現）：句子寫「一次拿 N 個」而 AI 把同一個動作拆成多列時，提醒一次只出現一列，處理完才換下一列。「一次拿 12 個」拆成 12 列要按 12 次。
- **影響**：不會算錯，但容易讓人不看就一直按。
- **建議做法**：提醒加「這幾列都不用改」，一次略過同一句、同物件、同動作的列。會放寬逐列把關，做之前先問 Howard。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md)。

## BL-ENG-36 — 工具或位置名稱含鎖附字樣時，不再建議「重複 N 次」

- **領域**：`nlp-compiler`
- **現況**（2027-01-01，審查實跑）：「Tighten 8 screws with torque screwdriver」「用鎖附起子鎖 4 顆螺絲」的工具名被當成第二個鎖附動詞，只請人確認，不給建議數字。
- **影響**：提醒還在，不會靜靜算錯，只是少了一鍵採用。
- **建議做法**：數鎖附動詞前先扣掉工具詞；torque、drive 後面不是接數量或螺絲時不算動詞。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md)。

## BL-ENG-37 — 人填過的距離沒有「改回系統計算」的操作

- **領域**：`wi-workbench`
- **現況**（2027-01-01，審查發現）：A、M、B 只要人改過就一直算人填的（ADR-040）。清成 0 會被當成人填 0，改回原值也算人選的，都不會再由系統更新。
- **影響**：誤改之後，物件換區域時那一格不會跟著變，要自己填對的值，或刪掉草稿重新解析。
- **建議做法**：抽屜的距離與 B 格加「改回系統計算」，記成一筆事件，之後的判斷以最後一次為準。
- **對應文件**：[ADR-040](decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md)。

## BL-ENG-38 — 候選詞彙核准時，工具要記得改類別

- **領域**：`wi-workbench`
- **現況**（2027-01-01，審查發現）：候選詞彙的預設類別是零件。核准時沒改，正式詞彙就是零件；規則 2 以正式詞彙的類別為準，拿工具的列會被預填成 N 次。
- **影響**：次數多算，畫面仍會請人確認次數。
- **建議做法**：核准畫面在名稱像工具（`names_a_tool`）而類別是零件時提醒，或把預設類別改成工具。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md)。

## BL-ENG-39 — 「拆成左右手兩句」的按鈕（已裁決，待實作）

- **領域**：`wi-workbench`
- **裁決**（Howard 2027-01-01「1A」）：雙手各拿的提醒加「拆成左右手兩句」按鈕，按下時問「兩手同時做嗎？」。選是，時間較短的那句標 SIMO、貢獻 0；選否，兩句都算。
- **現況**：只有提醒，人自己新增一列、改手別與次數；自己新增的列和原句沒有關聯，提醒要按「略過」才消失。**草稿目前沒有 SIMO 欄位**，要先決定怎麼帶到寫入後的列。
- **建議做法**：另開 PR。兩句要屬於同一句（同一個 `group_key`），次數合計等於句中的數量；SIMO 的貢獻照 ADR-020，由後端決定哪一句較短。由按鈕拆出的兩列視為已處理，不再提醒，藉此減少逐列按「略過」。
- **對應文件**：[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md) 2027-01-01 追記、[ADR-020](decisions/ADR-020-simo-contribution-semantics.md)。

## BL-ENG-40 — `locale-switcher` 的 e2e 測試不穩定

- **領域**：`i18n`
- **現況**（2027-01-01，審查實跑，既有問題）：`src/frontend/e2e/locale-switcher.spec.ts` 在 HEAD 跑 30 次失敗 9 次。可能原因（未證實）：進頁面時送出的 `/me` 比使用者切語言晚回來，把剛切的語言蓋回帳號原本的設定。
- **影響**：CI 偶爾誤報；若原因成立，使用者一進頁面就切語言，也可能被切回去。
- **建議做法**：先確認原因。若成立，使用者切過語言後，忽略較早送出的 `/me` 結果。
- **對應文件**：[ADR-032](decisions/ADR-032-bilingual-ui-and-data-label-layer.md)。

## BL-ENG-41 — 「此動作無距離」的列仍可能帶非 0 的距離寫入（已結案）

- **領域**：`wi-workbench`
- **裁決**（Howard 2027-01-02）：標「此動作無距離」的列，距離一律視為 0。已寫入工時表的舊列不回填，只在再次標記或編輯時套用。
- **對應文件**：[ADR-040](decisions/ADR-040-zone-first-parse-candidate-objects-bilingual.md) 2027-01-02 裁決、[ADR-049](decisions/ADR-049-quantity-and-frequency-definitions.md) D5。

## BL-ENG-42 — 工具拿、放各一列時，部分寫法不提醒確認次數

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02 複查發現；工時與改動前相同，不是退步）
- 現況：「拿 2 支起子，放到治具」「拿 2 支起子，用完插回工具架」，AI 拆成拿、放兩列且動作相同時，系統當成「一支一列」，次數維持 1，沒有「次數請確認」。「放回、歸位、歸還」會提醒；「插回、擺回、放到工具架」不會。
- 影響：實際是拿、放各一列時少算一半。
- 位置：`src/ddm_v2/services/v2/wi_draft_service.py` 的 `_RETURNS`。

## BL-ENG-43 — 取消「無距離」後才標「手動」時，沒有說明原本的距離

- **領域**：`spatial-distance`
- 狀態：待辦（2027-01-02 複查發現；數值依 ADR-040 正確，只缺說明）
- 現況：草稿標「此動作無距離」→ 取消 → 還沒重算就標「手動」，距離維持畫面上的 0，但「原本 … cm」的說明已經不在。
- 建議：取消後、重算前保留原值供顯示。

## BL-ENG-44 — 還有幾個地方不檢查次數範圍

- **領域**：`wi-workbench`、`motion-module`、`excel-import`
- 狀態：待辦（2027-01-02 發現；既有行為）
- 現況：範本列 `ModuleRowIn.frequency` 只收整數（只剩 API 能用）；舊匯入流程遇到 0 或負數改成 1 並附警告，超過 10000 或超過三位小數不擋（`src/ddm_v2/services/v2/import_service.py` 約 342 行直接寫入，多的小數由資料庫四捨五入）；格位重複次數（`x-repeat`）超出 1–99 時直接改成邊界值、沒有說明。
- 建議：改用 `schemas/v2/worksheet.py` 的 `Frequency`；格位重複比照 `FrequencyInput` 顯示原因。

## BL-ENG-45 — 圈數不提醒確認次數

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02；刻意保守）
- 現況：「旋轉 3 圈」不算次數，不提醒。圈數可能是 M 格的內容，也可能是做幾次，從句子分不出來。

## BL-ENG-46 — 步驟 2 打到一半的內容，離開時不問

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02）
- 現況：離開詢問涵蓋表上未存檔與抽屜未套用。手動編輯器、單句輸入框裡還沒按「加入」或解析的內容，離開就不見，不會問。
- 位置：`src/frontend/src/shared/leaveGuard.ts` 的 `useLeaveAsk` 可直接登記。

## BL-ENG-47 — 匯出 Excel 時，以 = 開頭的文字會變成公式

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02 審查發現；既有問題）
- 現況：作業名稱、敘述等使用者文字直接寫進儲存格，openpyxl 把 `=` 開頭的字串當公式。
- 影響：別人打開檔案時會執行那段公式。
- 建議：使用者文字一律以文字型別寫入；分析報表同樣處理。
- 位置：`src/ddm_v2/services/v2/export_service.py` 的 `to_excel_bytes`、`to_report_xlsx_bytes`。

## BL-ENG-48 — 步驟 5 按「整理」後立刻離開，卡片位置沒存也沒問

- **領域**：`level-system`
- 狀態：待辦（2027-01-02 審查發現；既有行為）
- 現況：卡片位置稍後才存，這段時間離開就遺失，離開詢問也不包含它。不影響工時與工序關係。

## BL-ENG-49 — 核准被工序關係的錯誤擋下時，沒有「前往步驟 5」

- **領域**：`wi-workbench`、`level-system`
- 狀態：待辦（2027-01-02 審查發現；既有行為）
- 現況：`PRECEDENCE_CYCLE`、`ATOMIC_CROSS_GROUP` 有說明文字，但沒有前往步驟 5 的按鈕。
- 位置：`src/frontend/src/features/cases/Step4Panel.tsx` 的 `LEVEL_CODES`。

## BL-ENG-50 — 產線視角沒有報表時，改過的列次數會乘兩次

- **領域**：`level-system`
- 狀態：待辦（2027-01-02 審查發現，讀碼確認原因；既有程式，還沒在畫面上重現）
- 現況：沒有 LB 報表時，產線視角用表上的 `seconds × freq` 估時間。從伺服器讀進來的列，`seconds` 是單次秒數，結果正確；在表上改過次數、或在抽屜套用過的列，`seconds` 已經是「單次 × 次數」，會再乘一次。
- 影響：只在沒有 LB 報表，而且改過之後還沒重讀工時表時出現。只影響產線視角顯示的秒數，不影響存檔、匯出與 LB。
- 例：單次 10 秒的列改成 3 次，顯示 90 秒，應為 30 秒。
- 位置：寫入 `src/frontend/src/features/wi-workbench/WiWorkbench.tsx` 約 561 行、`drawer/WorksheetRowDrawer.tsx` 約 134 行、`distance/DistancePanel.tsx` 約 230 行；讀取 `src/frontend/src/features/level-system/LineView.tsx` 約 46、50 行。
- 建議：`seconds` 一律存單次秒數，或產線視角改用小計。

## BL-ENG-51 — 視窗較窄時，右側抽屜蓋住第 5、6 步分頁

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02 測試時發現；既有版面）
- 現況：視窗寬 1280 時，打開的抽屜蓋住步驟列最右邊的「步驟 6」，要先關抽屜才點得到。盲測（PR #132）在寬 1440 時，第 5、6 步分頁都被蓋住。寬 1920 時正常。

## BL-ENG-52 — 草稿內容不合格時，「確認全部」沒說是哪一列

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02 審查發現）
- 現況：以前用 API 建立、次數超過三位小數的草稿，按「確認全部」會被擋下，畫面只顯示「資料驗證失敗」，沒說哪一列、哪一欄；「草稿內容不合格：1 個錯誤」與 `draft_id` 只在 API 回應裡，畫面沒有用。
- 建議：列出第幾列與原因，比照其他寫入前檢查。
- 位置：`src/ddm_v2/services/v2/wi_draft_service.py` 約 682 行的 `DraftContentInvalid`。

## BL-ENG-53 — 「略過」會一併略過同一列的其他數量提醒

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02 審查發現）
- 現況：「略過」記在整列上，不分是哪一個數量。例：「拿 3 個螺絲，按壓 2 次」只有一列時，按一次「略過」，3 個和 2 次的提醒都消失。
- 建議：略過時記下是哪一個數量，其他數量照常提醒。

## BL-ENG-54 — Excel 還在拆解時離開再回來，看不出還沒拆完

- **領域**：`excel-import`、`wi-workbench`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：上傳 Excel 後 AI 還在拆解時離開工時表，再回來沒有「還在拆解」的提示，列數卻仍在增加。
- 影響：可能以為拆完了就確認、核准，漏掉後面的動作。
- 建議：回到工時表時讀取還沒完成的解析工作，顯示「還有 N 句在拆」；核准前也提醒。

## BL-ENG-55 — 草稿寫入前看不到工時，確認前無法核對

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：草稿區在寫入工時表前一直顯示「單次 —／小計 —」（草稿寫入前沒有 TMU，既有契約，見 ADR-049）。
- 影響：按「確認全部」之前，無法核對工時對不對。
- 建議：草稿算完距離後，由後端試算並顯示，標明是試算值；前端不自算。

## BL-ENG-56 — 搬區域後看不出哪幾列要重算；核准前檢查不顯示工序關係

- **領域**：`wi-workbench`、`spatial-distance`、`level-system`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：把物件改歸到別區後，步驟 4 與步驟 6 的核准前檢查都沒說要重算，按「核准」被擋才知道；被擋後，步驟 4 的那幾列也沒有標示。核准前檢查也不顯示工序關係有「要處理」，按「核准」才問。
- 影響：要按了才知道，也要自己對照列號找。
- 建議：核准前檢查先列出這兩項；步驟 4 在要重算的列上標示。

## BL-ENG-57 — 已算好的距離，編輯視窗卻顯示「—」

- **領域**：`wi-workbench`、`spatial-distance`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：距離已由系統算好的列，打開編輯視窗，取得／移動／返回顯示「—」，看起來像沒填。
- 影響：使用者可能重填，把系統算的值變成人填的。
- 建議：顯示目前的公分數，並標明是系統算的。

## BL-ENG-58 — 「鎖附 4 顆」只拆 2 組時，提醒引導按「略過」

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：句子寫「鎖附 4 顆」，AI 只拆 2 組，提醒寫「如果每一列各代表一顆，就不用改，按『略過』即可」。
- 影響：照著按會少算 2 顆。
- 建議：比照 `confirm_rows`，說出「句子 4 顆，目前 2 顆」；合計不對時不引導按「略過」。

## BL-ENG-59 — 「疑似重複」沒有略過，數量拆列時也會問

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：「拿 3 個把手」AI 正確拆成 3 列相同的列，第 2、3 列卻問「跟上一個動作一模一樣，可能重複了，要保留嗎？」，而且沒有「略過」。
- 影響：容易誤刪，提醒也一直在。
- 建議：次數合計剛好等於句中數量時不問；其他情況加「略過」。

## BL-ENG-60 — 「沒有先後關係，確定嗎？」每列各問一次

- **領域**：`level-system`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：步驟 5 對每一個沒有連線的動作各顯示一次「這一步跟其他作業沒有任何先後關係，確定嗎？」，沒有一次處理的方法。
- 影響：列多時提醒太長，重要的問題被蓋過。
- 建議：合併成一則並列出是哪幾步，提供一次確認。

## BL-ENG-61 — 盲測找到的畫面小問題

- **領域**：`wi-workbench`、`excel-import`
- 狀態：待辦（2027-01-02，PR #132 盲測發現）
- 現況：中文畫面出現英文 object、to；存檔後再改，仍顯示「已儲存」；「詳見下方」不知道指哪裡；新增線別時畫面寫 v1，實際是 v2；頁首沒有顯示線別；Excel 的「作業描述」欄不會自動對應。

## BL-ENG-62 — 次數合計剛好是 N，卻可能少算而沒提醒的說法

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02，PR #132 複查發現）
- 現況：句子是否只有一種讀法靠字詞判斷（`object_count_plan._once`），沒列到的說法會當成明確正確。
- 例：
  - 工具收尾的其他說法：「拿 2 支起子，用完掛在架上」（或丟到盒子、擺到架上、收好、交給左手）AI 拆兩列各 1 次，合計 2 就不提醒，實際要拿 2、放 2。
  - 「擦拭機殼正反面 2 次」：兩面各 2 次是 4，一列 2 次不提醒。
  - 同一個代碼、不同動作：AI 把兩種動作回成相同代碼時會算成同一組，合計剛好是 N 就不提醒。
  - 三列中有一列設了格位重複：合計算與不算重複都可以，其中一種剛好是 N 就不提醒。
- 影響：少算工時，而且沒有提醒。
- 建議：先蒐集真實 WI 的說法再決定，不要逐句加例外；可評估「拿了工具卻沒有寫收尾幾次」一律請人確認。

## BL-ENG-63 — 英文句子有 from … and …，拆對了也會多問次數

- **領域**：`wi-workbench`、`nlp-compiler`
- 狀態：待辦（2027-01-02，PR #132 複查發現）
- 現況：「Pick up 2 gaskets from bin and put into tray」拆法正確也會請人確認次數。`object_count_plan` 的 `_JOINED` 本來要排除 and 後面接動詞的情形，但空白可以回溯成不吃，排除沒有生效，於是把 from … and … 當成兩個來源。
- 影響：多問一次，不會少算。
- 建議：修正空白的比對，讓 and 後面接動詞（put、place…）時不算並列的來源；補中英文測試。

## BL-ENG-64 — 「歸位」被拆成接觸、按壓，沒有「動作和句子不符」的提醒

- **領域**：`nlp-compiler`、`wi-workbench`
- 狀態：待辦（2027-01-02，PR #132 盲測重測發現）
- 現況：`ai_integration/semantic_guard.py` 的 `SEMANTIC_RULES` 只有 `m_teartape`（撕除）一條，其他動作選錯都不提醒。
- 例：「拿 2 支起子，用完歸位」，AI 把歸位拆成「接觸起子、按壓」。
- 影響：歸位應該是拿、放，工時算錯，而且看不出來。
- 建議：加「按壓」需要的關鍵字（按、壓、press、push…）；先用真實 WI 量誤報，再決定要不要加其他動作。

## BL-ENG-65 — AI 自己加「對準(精度<4mm)」，草稿上看不出來

- **領域**：`nlp-compiler`、`wi-workbench`
- 狀態：待 Howard 決定（2027-01-02，PR #132 盲測重測發現）
- 現況：
  - 對準是 AI 回的（`slots.s5.addon`），系統照收：`ai_integration/mapper.py` 的 `_p_slot` 只檢查代碼在不在清單。系統沒有這個預設，也沒有 ADR 規定；自己的關鍵字規則（`nlp/linking.py` 的 `_P_ADDON_HINTS`）只有句中寫「對準」才加。
  - `tests/fixtures/real_ai_rows.json` 的真實回應中，有放置的 56 個動作有 34 個帶對準，那 34 個動作的句子都沒寫「對準」。
  - 草稿列、編輯視窗的語句與 P 格只取放置的名稱（`features/wi-workbench/cycle.ts` 的 `shortNarr`、`editor/CycleEditor.tsx` 的 P 格 `abbrev`），不顯示附加；點開 P 格才看得到。寫入後由後端產生的語句才寫「對準放」。
- 例：「拿 3 個墊片放到治具」，P 是 24（16＋8），不是 16；每次多 8 TMU，3 次多 24 TMU。
- 影響：工時偏高，審核的人在寫入前看不出原因。
- 建議：先讓草稿列與 P 格顯示附加；句子沒寫對準時是要提醒、自動拿掉，還是照 AI，由 Howard 決定。

## BL-ENG-66 — 已寫入的物件在步驟 3 不能改區域

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02，PR #132 盲測重測發現）
- 現況：步驟 3 下方「這份工時表用到的物件與區域」寫「要改區域，請在上方處理」，但上方只列草稿的物件。草稿都寫入後上方是空的，沒有地方可以改。頁首仍提示「還有 1 個物件沒指定區域：勾選物件後按…」。
- 影響：漏了歸區的物件寫入後卡住，只能把距離標「手動」，或到別處設定。
- 建議：上方清單一併列出已寫入列的物件；指定後依既有規則提醒重算距離（搬動後沒重算的列擋核准）。

## BL-ENG-67 — 次數改掉又改回原值，仍算未存檔

- **領域**：`wi-workbench`
- 狀態：待辦（2027-01-02，PR #132 盲測重測發現）
- 現況：工時表上任何修改都直接標成未存檔（`features/wi-workbench/store.ts` 的 `dirty`），不和存檔時的內容比較。工序關係與 level 有比較。
- 影響：多問一次，不會遺失資料。
- 建議：改成和讀回時的內容比較，與工序關係一致。

## BL-ENG-68 — 回寫套用後讀回失敗，下次存檔可能蓋掉剛套用的內容

- **領域**：`lb-projection`、`wi-workbench`
- 狀態：待辦（2027-01-02，PR #132 複查發現）
- 現況：套用回寫會改 level 的離線標記，但不增加工時表版號（`services/v2/lb_writeback_service.py` 的 `apply_offline`）。讀回失敗時畫面還是舊的表，頁首會提示「已寫入，但畫面沒有更新。請重新載入」。
- 影響：使用者沒有重新載入就改表並存檔，版號仍相符，後端會接受，剛套用的離線標記被舊內容蓋掉。另一個分頁開著舊表時也一樣。
- 建議：套用回寫也增加版號，這種存檔就會得到 409。

## BL-ENG-69 — 存檔與離線的提示不準（不會遺失資料）

- **領域**：`wi-workbench`、`auth-rbac`
- 狀態：待辦（2027-01-02 審查發現）
- 現況：
  1. 「確認全部」的確認框停留超過 60 秒才按確定，會馬上解鎖並誤說「等了很久沒有回應」。計時從按下按鈕就開始；應該問完才進 `runWrite`。建議優先修。
  2. 存檔逾時後重存成功，舊請求晚到才得到 409，畫面仍顯示「沒有存檔」。應只在這次寫入仍持有鎖時才顯示衝突。
  3. 一列同時引用兩個數量、其中一個是它自己的，也用了「如果這一列不是這個動作，按略過」。應該所有引用都屬於別的物件才用中性說法。
  4. 離線登入失敗顯示英文「Failed to fetch」（`LoginPage.tsx` 沒用 `resolveErrorMessage`）；`CatalogPanel.tsx` 停用／啟用失敗沒有訊息。

## BL-ENG-70 — `level-jobs-f7` 的 e2e 測試過時

- **領域**：`job-ux`
- 狀態：待辦（2027-01-02 審查發現）
- 現況：`src/frontend/e2e/level-jobs-f7.spec.ts:72` 預期中文介面顯示作業的英文譯文，但畫面只顯示目前語言的譯文。CI 用建置版會略過這支測試，所以沒有被發現。
