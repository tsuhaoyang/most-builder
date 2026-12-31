# ADR-049：次數與數量的定義（三分法）、Excel 數量預填方向、「無距離」定義

## 狀態

🟢 **accepted**（Howard 2026-12-29 核可定義與預填規則方向）。**實作待排程**：本 ADR 只定義與列改動位置，尚未改任何程式；下文標「待實作」的規則在實作前不是現況。

- **補充**：[ADR-037](ADR-037-ai-service-integration.md) D6（Excel 數量歸屬規則 2 的範圍）、[ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md) D6（「此動作無距離」的定義）。原文不改，影響寫在本 ADR。
- **不改**：[ADR-044](ADR-044-lb-csv-v1-3-no-tool-split.md)（投影：frequency→quantity、slot repeat 算進 `duration`）、[ADR-045](ADR-045-splittable-atomic-groups.md)（只在〈與 ADR-045 的關係〉說明 Q2／Q3 用本 ADR 的詞怎麼重述）。

## 背景

「次數」「數量」「重複」在畫面、規格與 LB 契約裡指的不是同一件事，Excel 的「數量」欄又被預填成其中一種，導致：

1. 同一個詞（「次數」「頻率」「動作次數」）在不同畫面指不同量，IE 無從判斷填哪裡。
2. Excel 數量的預填只套 `process`、`move_place`（ADR-037 D6 規則 2），抓取、受控移動等類型留空，IE 要逐列補。
3. LB ADR-058 新增「套數 Q／每套次數 f／一個 motion 裡的重複 N」，MOST 這邊要先說清楚這三個各對應 MOST 的哪一個量。
4. 「標此動作無距離」的語意被讀成「不需要距離資料」，GM 缺「到哪裡」時也能標，讓距離為 0 的列當成正式工時（違反 ADR-031 I5 的精神）。

## 現況（2026-12-29 實讀）

| 項目 | 現況 | 位置 |
|---|---|---|
| frame frequency | `wi_rows.frequency`，整個 motion 的 TMU 乘數；工時表合計 `Σ(cycle_total_tmu × frequency)`，SIMO 標記列貢獻 0 | 規格 §6；`worksheet.py:132`；ADR-020 |
| slot repeat | slot 的 `repeat_count`（1..99）；G／P／X／I 整格乘；M **只乘動詞分量**再取 max（手度、腳步不乘）；A、B 帶 repeat 回 422 `REPEAT_INVALID` | 規格 E4；`most_engine/calculate.py` `_repeat`、`_no_repeat` |
| 物件數量 | **沒有欄位**。只有 `nlp/quantities.py` 的抽取（`extract_counts`、`extract_item_counts`），結果進證據判讀與 Excel 數量歸屬，不存成 motion 屬性 | `nlp/quantities.py` |
| 投影到 LB | `frequency`＝整 motion 乘數 → `quantity`（非工具列）；slot repeat 算進該列 `duration`（v1.3 不拆工具列） | ADR-044 決策 2 |
| Excel 數量預填 | `apply_excel_quantity`：規則 1（句中數量詞對得上物件）、規則 2（無數量詞→整句重複，**只預填 `QUANTITY_PREFILL_TYPES = {process, move_place}`**，其他類型標審核）、規則 3（AI 已展開成 N 個 motion）、規則 4（不猜）。一律寫 `content.frequency`，不寫 `repeat_count` | `wi_draft_service.py:860,899` |
| 編輯器文案（zh-TW） | motion 整句乘數：摘要列標籤 `workbench.summary.frequency`＝「頻率」（`FlowRow.tsx:124`）；另有 `freqLabel` 兩處（約 712 行「次數」、約 1117 行「頻率」）；slot repeat：`workbench.slot.repeatCount`＝「動作次數」、`repeatHint`＝「此動作重複次數（不影響其他欄位）」、`gRepeatAria`／`pRepeatAria`＝「G／P 動作次數」；LB 檢查文案又叫「重複次數」「次數」（`E_ATOMIC_QUANTITY` 等） | `shared/i18n/resources/zh-TW.ts`（約 316、712、776、829、907–912、1117、2164–2306 行） |
| 無距離 | 草稿 `content.distance_status='not_applicable'`；批量鈕 `batchNoDistance` 對勾選的草稿一律寫入，**不檢查動作類型或有無「到哪裡」**；`row_checks.DistanceMissing` 只看 `distance_status` 是否為空；`ObjectNotZoned`、`ComputeStale` 遇到 `not_applicable` 直接略過 | `WorkTable.tsx:145,190–196`；`row_checks.py:42,141,174,195` |

## 決定

### D1 三種量的定義

> **依據與限制**：~~公開資料沒有寫 MOST 的 frequency 完整定義（完整定義在授權資料卡）。~~ 本 D1 以**專案規格**（`minimost-sequence-model-core-logic-spec.md` §6、E4）與現行引擎行為為依據。~~**待 IE 對照授權資料卡確認**；對照結果與本 ADR 不同時，以資料卡為準並修訂本 ADR。~~（T0 已回答，對照教科書的結果與專案差異見 2026-12-31 追記）

| | (a) 這一句做幾次 | (b) 同一次拿住，動作重複幾次 | (c) 一次處理幾個物件 |
|---|---|---|---|
| 程式名稱 | frame frequency（`wi_rows.frequency`） | slot repeat（`repeat_count`） | 物件數量（**目前沒有欄位**） |
| 乘什麼 | 整句（整個 motion 的 TMU） | 只乘該動作那一格 | **不乘工時** |
| 適用 | 所有 motion | G／P／X／I 整格；M 只乘動詞分量；**A、B 禁用** | G／P 的選擇（難度） |
| 進單次 duration？ | 否：`duration` 是做一次，次數另帶 | **是**：算進單次 `duration`（ADR-044） | 否：影響選哪個 G／P 代碼，不是乘數 |
| 匯出 LB | `quantity` | 併進 `duration`（v1.3） | 不匯出（已反映在代碼與 TMU） |
| 判斷方式 | 這句整個重來（手可以放開、再拿） | 手不放，同一個動作連續做 | 一次動作碰到幾個物件 |

**例子：鎖螺絲 8 顆**

| 情境 | 該用 | 說明 |
|---|---|---|
| 每顆都重新拿起、對位、鎖，一共 8 顆；Excel 寫 8 | (a)＝8 | 整句做 8 次。現場 IE 人工判斷即如此 |
| 拿一次電動起子，連續鎖 8 顆，起子沒放下 | 拿取 (a)＝1；鎖附那一格 (b)＝8 | 起子只拿一次；鎖附在同一次拿住下重複 8 次 |
| 句子寫「用起子鎖 8 顆」，Excel 寫 8，有拿工具 | 建議 (b)，**標需確認** | 句子沒說手有沒有放，系統不替 IE 決定 |
| ~~一次從料盒抓 8 顆螺絲放進手裡~~ | ~~(c)＝8~~ | ~~抓一次，不乘工時；8 顆同時抓影響 G 的選擇（例如 G3 含同時拿多個）~~（已作廢：所有零件一次只能拿一個，見 2026-12-31 追記） |
| ~~8 顆分 2 批、每批一次抓 4 顆~~ | ~~(a)＝2 且 (c)＝4~~ | ~~整句做 2 次；每次一次處理 4 個~~（已作廢：所有零件一次只能拿一個，見 2026-12-31 追記） |

**欄位的白話名稱（待實作；zh-TW，英文對應另定並維持 ADR-032 對稱）**：

- (a)：「這一句做幾次」
- (b)：「同一次拿住，動作重複幾次」
- (c)：「一次處理幾個物件」——是否新增欄位，見〈待決項〉T1。（標準 WI 中已不是合法情況，見 2026-12-31 追記第 7 點）

「頻率」「次數」「動作次數」「重複次數」不再單獨使用，避免同一詞指不同量（LB 檢查文案中的「重複次數」指 (a)，改字時一併處理）。

### D2 與 LB 的對應

- **現行（v1.3，ADR-044）**：(a) frequency → `quantity`；(b) slot repeat 併進 `duration`；(c) 不匯出。
- **LB ADR-058（Accepted，尚未落地；原文見匯出檔 `ADR-058_MOST_SECTION.md`）**：

| ADR-058 的量 | 對應 | 說明 |
|---|---|---|
| 每套次數 f（`per_unit`，`frequency=f`） | (a) | 一套之內，這個 motion 做幾次 |
| 套數 Q（套別的 `quantity`） | **新的第四種「整批做幾套」，不在三分法內** | Q 是 LB 的批次維度（可分給多人的單位），MOST 沒有同名欄位；ADR-045 建議把 `frequency` 存成 Q×f，等於把 (a) 拆成 Q×f，等於把 (a) 拆成 Q×f |
| 一個 motion 裡的重複 N（手不放） | (b) | 同一次拿住重複 N 次；LB 要可分給多人時，MOST 用 decompose 切成前段、重複段、後段，重複段 `per_unit`、`frequency=1`、Q＝N |
| `once_per_person` | (a)＝1 的語意 | 每位參與者做一次，與 MOST 的 `frequency` 無對應欄 |

- **(c) 不進 LB**。ADR-058 沒有對應量，也不需要。

### D3 與 ADR-045 待決項 Q2、Q3 的關係（ADR-045 原文不改）

用三分法重新陳述：

- **Q2（成員 f 怎麼對應 `wi_rows.frequency`）**：問題是「ADR-058 的 Q×f 兩個量，要怎麼存進 MOST 只有一個的 (a)」。三分法讓選項更清楚：選項 B（`frequency`＝Q×f，畫面顯示 f）是把 (a) 的定義改成「整批總次數」，與 D1 的「這一句做幾次」仍一致（整批 Q 套，每套 f 次，這一句總共做 Q×f 次）；選項 A、C 則讓 (a) 的合計與 LB 的總次數不同。**本 ADR 不選**，但要求：無論選哪個，畫面上 (a) 的白話名稱與意義不變，Q 與 f 另外標示，不借用「這一句做幾次」。
- **Q3（F>1 且 N>1 的 TMU 守恆）**：F＝(a)，N＝(b)。「不同套」＝Q 取 (a) 的次數、重複段 `frequency=N`；「併成一次處理」＝把 (a)×(b) 合成一個連續動作。守恆差額 `(F−1)(pre+post)` 的來源是「(a) 每次都要重拿重放，(b) 只在同一次拿住內重複」，兩個量物理語意不同。本 ADR 不決定 Q3，只要求兩個選項在畫面上用 D1 的白話名稱並列，避免 IE 把 (b) 誤填成 (a)。
- ADR-045 的 D9 暫行守衛（F>1 且 N>1 一律擋匯出）不受本 ADR 影響。

### D4 Excel 數量預填規則（方向；待實作）

修訂 ADR-037 D6 規則 2 的範圍，規則 1、3、4 的判斷順序與語意不變：

1. **預設**：Excel 數量＝(a)「這一句做幾次」（現場 IE 人工判斷即如此）。
2. **句子明確寫「一次拿 N 個」** → (c) 物件數量，**不乘工時**，不寫 `frequency`。（整條與 2026-12-31 追記第 7 點衝突，已裁決、程式待改，另開 PR）
3. **句子寫「用 X 鎖 N 顆」且有拿工具** → 建議 (b)「動作重複」，**標「需確認」，不直接套用**；IE 確認後才寫 `repeat_count`（只能寫在 G／P／X／I／M，A、B 不可）。
4. **所有動作類型都納入預填**（含 `controlled_move`、抓取），取代目前只套 `process`、`move_place`。
5. **不確定就留空交 IE**（規則 4 不變：不猜）。
6. 每項結果仍顯示套用依據，預填仍逐項審核，不存在自動落盤（ADR-037 D6 不變）。

### D5 「無距離」的定義

**「標此動作無距離」＝真實的 A0（手不移動），不是「不需要距離資料」。**

- 公開資料的 A 檔：A0＝約兩吋以下，A1＝手臂可及範圍內。**專案現行的 reach 門檻是 A0≤2.5 cm、A1≤5 cm**（規格 §4.1 `A_REACH_BANDS`；ADR-038 D6 也寫「A0（2.5 公分以內）」），兩者數字不同，見〈待決項〉T3。
- 專案規格（§8.4）已明定：1128 表的 `A0 B0 G0…` 全 0 是「尚未填值」的占位，**不得把模板占位 A0 當真實 A0**。標「無距離」要有人負責說「這個動作手真的沒移動」。
- **限制（Howard 核可）**：
  - 有「到哪裡」欄位的動作（GM 的放置）：**缺目的地時不能標無距離**。必須補目的地，或明確選「放在原位」。
  - **原地動作**才可標無距離：CM 且沒有目的地、手已拿住、原地操作（例：純目視檢查、在原位按壓）。
  - 動作類型與「到哪裡」判斷依據同 `row_checks.DistanceMissing` 現行用的 `seq`、`has_location()`、`to_vocab_id`。

### D6 AI 拆解緩解（與 ai_service 回報的關係）

2026-12-27 驗收庫 `ddm_accept` 觀察到 `most-wi-motion-parse-poc007`（`qwen2.5:7b`，shadow）把「Tighten screws」等鎖附句的 M 選成 `m_teartape`（撕除），同樣影響本 ADR 的數量判斷（鎖附 N 顆是 (a) 還是 (b) 取決於拆成幾個 motion）。

- **給 ai_service 的回報**：`/tmp/ai_service_issue_wi_motion_parse_poc007_20261227.md`（草稿，**待 Howard 核可後轉交**；內容為代碼語意錯誤的樣本、MOST 端只做白名單檢查、system prompt 沒有 M／X 語意說明）。本 ADR 不複製其內容。
- **MOST 端緩解範圍（待實作，與 ai_service 修不修無關）**：
  1. 句中沒有 `tear`／`peel`／`撕`／`剝` 卻選 `m_teartape` → 標審核，不放行；
  2. 相鄰重複 motion（同物件、同動作、同代碼）標記，提示 IE 是否為 AI 重複展開（與 ADR-037 D6 規則 3 同一類提示）；
  3. 保存 ai_service 的 raw response（現在 `llm_raw_response` 為 null，無法事後重現）。
- 範圍以外：不改 ai_service 模型、prompt 或 bundle；不改 MOST 的白名單機制。

> **2026-12-29，AI 緩解，依審查建議，Howard 授權（上方三項已實作；原文保留）**：
> 1. **語意守門**：`ai_integration/semantic_guard.py` 是純函式與常數規則表（code → 原句需要的中英關鍵字），初始只有 `m_teartape`（tear／peel／remove／strip／pull off／take off／撕／剝／去除／移除等）。選了表內 code、原句沒有任何關鍵字 → mapper 記 `semantic_mismatch:<code>`。只做這個方向，不做「句中有鎖、screw 卻沒選對應 code」（會過度標記）。只標記：不丟棄、不改值。
> 2. **相鄰重複**：同一句相鄰兩個 motion，物件、手、位置、各 slot code（含 A 位置的估計值）完全相同，後一個標 `ai_possible_duplicate`；`sub_activity` 措辭、`index`、`issues` 不比。全空的 motion 不算重複。不刪，也不動 `apply_excel_quantity`（ADR-037 D6 規則 3 的 `ai_expanded`）的數量歸屬。兩者可同時出現：「鎖 3 顆」展開成 3 個相同 motion 時，數量規則不動，這裡只多一個提示。
> 3. **raw response**：外部 ai_service 的 run 把通過 schema 的 `motions` 原文與 `bundle_code` 存進 `ai_parse_runs.llm_raw_response`（上限 64KB，超過存標記不存內容）。依據與界線見 ADR-037 的 2026-12-29 追記。
> - **審核提示**：旗標進 `parse_snapshot.issues`，`row_checks` 新增兩條 `severity=hint` 的檢查（`ai_semantic_mismatch`、`ai_possible_duplicate`），人改過內容就不再顯示。hint 不擋確認、~~不算「待處理」~~（2026-12-30 起算入，見文末追記）；畫面有獨立的「AI 拆解需要確認」篩選。
> - **`human_edited` 的行為**：它是整列一個旗標，人改了任何欄位，`ai_semantic_mismatch` 與 `ai_possible_duplicate` 兩個提示會**一併消失**（不分改的是哪一欄）。
> - **已知限制（2026-12-29 審查補記）**：
>   1. 連續的合法重複動作（例：確實要連續鎖兩顆、兩個 motion 內容完全相同）也會被標「疑似重複」；只是提示，IE 確認後略過即可，沒有「已確認不是重複」的記號。
>   2. raw response 的保留期限仍待 ADR-037 後續決定（`llm_raw_response` 目前沒有清除排程）。存放上限 64KB 是估算值，不是資料庫硬上限；單一字串欄位上限 500 字（超過截斷並記 `truncated_fields`）、motions 超過 200 個、巢狀深度超過 8、或 dict key 清理後碰撞，一律不存內容，只存 `truncated: true` 與 `motion_count`。
>   3. 語意守門只擋「句中完全沒有該 code 需要的任何關鍵字」。句中有關鍵字但 AI 選錯（例：句中有 remove，AI 卻選撕除去拆螺絲）、或規則表以外的 code，都不會被標。
> - **仍待 ai_service 端處理**：根因在 system prompt 沒有 M／X 語意說明（回報草稿見上方）。本緩解不根治，語意錯但句中剛好有關鍵字的情況（例：句中有 remove 而 AI 選了撕除去拆螺絲）不會被標。

## 要改的位置與工作量（待實作；每步可獨立 PR）

### A. 次數與數量

| 步驟 | 位置 | 工作量 |
|---|---|---|
| A1 文案：統一白話名稱（zh-TW／en 對稱，ADR-032） | `zh-TW.ts`／`en.ts` 的 `workbench.summary.frequency`、`slot.freqLabel`（兩處）、`slot.repeatCount`／`repeatHint`／`gRepeatAria`／`pRepeatAria`、LB 檢查文案中的「重複次數」；`FlowRow.tsx:124` 欄位標籤；草稿編輯器欄位 | S |
| A2 預填範圍：移除 `QUANTITY_PREFILL_TYPES` 限制，改所有動作類型 | `wi_draft_service.py:860,972`；`apply_excel_quantity` 規則 2 的 `no_process_or_move_place` 原因碼與審核文案 | S |
| A3 規則：句中「一次拿 N 個」→ 物件數量、不寫 `frequency`；「用 X 鎖 N 顆」＋有工具→建議 (b) 並標需確認 | `apply_excel_quantity`；`nlp/quantities.py` 判斷「一次」「同時」語；`parse_snapshot["quantity"]` 加建議欄（`suggest: "repeat"`、`needs_confirm`） | M |
| A4 畫面：審核處顯示「建議：同一次拿住重複 N 次，需確認」並提供一鍵採用（寫 `repeat_count`，A／B 格不可選） | 草稿編輯器與審核列；`repeat_count` 的 slot 選擇 | M |
| A5 測試：ADR-037 D6 既有案例（規則 1–4）更新預期；新增「controlled_move 預填」「一次拿 N 個」「用 X 鎖 N 顆」 | `tests/unit`（`apply_excel_quantity` 純函式）、審核列前端測試 | S |
| A6 物件數量 (c) 欄位 | 見 T1；若新增欄位需 migration、schema、引擎是否讀（見 T1） | L（決定前不排） |

### B. 無距離

| 步驟 | 位置 | 工作量 |
|---|---|---|
| B1 後端規則：`not_applicable` 的合法性檢查——GM 有「到哪裡」欄位且 `to_vocab_id` 為空、也沒有「放在原位」標記 → 422（或回 `distance_missing`，見 T4） | `row_checks.py`（`NO_DISTANCE` 判斷處 141、195）；草稿 PATCH 與整份存檔對 `distance_status` 的驗證 | M |
| B2 「放在原位」的表示方式 | 見 T2；若需要新值或旗標，會影響 `ck_wi_rows_distance_status` CHECK 與 migration | M（決定前不排） |
| B3 批量鈕只標符合條件的列，其餘跳過並列出原因 | `WorkTable.tsx` `batchNoDistance`（190–196）；文案 `batchNoDistance`、`batchNoDistanceHelp`、`noObjectDrafts`、`distance_missing` 提示（`zh-TW.ts` 約 224、305、351–365、599、636–650、1756、1870） | S |
| B4 抽屜（距離建議）與草稿編輯的「此動作無距離」入口同一規則 | `zh-TW.ts` 約 599、645–650 對應的元件 | S |
| B5 文案改為「手不移動（真實 A0）」並說明限制；ADR-038 D6 追記 | 同 B3；文件追記（本 ADR 已寫，原文不動） | S |
| B6 測試 | `row_checks` 單元測試、草稿 PATCH 整合測試、批量鈕前端測試 | S |

建議順序：A1 → A2＋A5 → B1（先決 T2）＋B3 → A3＋A4；T1 決定後再排 A6。

## 待決項

| # | 問題 | 選項／建議 | 決定者 |
|---|---|---|---|
| T0 | 三分法與 MOST frequency 定義對照授權資料卡 | ~~資料卡與本 ADR 不同時修訂本 ADR~~ 已結（2026-12-31，見該日追記） | ~~IE~~ Howard |
| T1 | 是否新增「一次處理幾個物件」(c) 欄位 | A 不新增：只記在 `parse_snapshot`（句子寫了 N 個，審核看得到），不進 `content`；B 新增 `object_count`（要 migration、引擎是否讀它選 G／P 都要另定）。建議先 A，等 IE 實際遇到再升級 | Howard／IE |
| T2 | 「放在原位」怎麼表示 | 選項：用現有 `to_vocab_id` 指向「原位」詞彙；或新旗標。建議先查 ADR-043 的 GM 目的地詞彙能否直接表達 | Howard |
| T3 | A0 門檻：公開資料「約兩吋以下」vs 專案 `A_REACH_BANDS`＝≤2.5 cm（約 1 吋） | 屬 rule-set 資料，不在本 ADR 改；請 IE 對照授權資料卡，不一致時走 rule-set 版本流程 | IE |
| T4 | GM 缺目的地又標無距離時，後端是擋存檔（422）還是只在核准／發布時擋（沿用 ADR-038 D6「草稿可以存檔」） | 建議後者：存檔放行、`distance_missing` 照舊擋核准與發布；不讓草稿因此存不了 | Howard |
| T5 | ADR-045 Q2、Q3 | 本 ADR 只重述，不決定 | Howard（與 LB） |
| T6 | 給 ai_service 的回報何時轉交 | ~~草稿已備，待 Howard 核可~~ 已轉交，ai_service 已回覆（見 2026-12-30 追記） | Howard |

## 後果

- 現況不變：在實作前，Excel 數量仍是 ADR-037 D6 現行規則（只預填 `process`、`move_place`），`distance_status` 仍可對任何列標 `not_applicable`。
- 實作後，IE 看到的是三個白話名稱，預填更完整，但「動作重複」需 IE 確認，審核量不會減少，只是不用逐列補。
- 「無距離」變嚴：GM 缺目的地的列要補目的地或選原位；既有已標 `not_applicable` 的列不回溯修改（要不要重檢是實作時的決定，未定）。

## 追記

> **2026-12-29，ADR-049 建立（次數與數量三分法、Excel 數量預填方向、無距離定義），依審查建議，Howard 授權**：核可定義與預填規則方向；實作待排程。已登記 DOC_REGISTRY、decisions/README、domains.yaml（wi-workbench、lb-projection、spatial-distance 的 invariant 標「待實作」）。ADR-037 D6、ADR-038 D6、ADR-045 原文未動。

## 追記（2026-12-29，待決項定案，依審查建議，Howard 授權）

- **T1**：「一次處理幾個物件」先不新增欄位，只記在 `parse_snapshot`（供判斷與顯示）。是否新增欄位待之後決定。
- **T2**：不另做「放在原位」旗標。原地放置時，使用者把「到哪裡」選成與「從哪裡」相同的位置。
- **T3**：不是不一致。公開資料描述的是 BasicMOST（A0＝兩吋以下），專案採 MiniMOST 自己的距離帶（A0≤2.5 cm）。維持現狀。
- **T4**：缺目的地的一般移動（GM）標「無距離」時，**儲存不擋**；該列在「確認寫入」與核准時視為缺距離而被擋下。批量「標此動作無距離」只標符合條件的列（原地動作，或已有目的地者），其餘列保持勾選並說明原因。
- **~~T0（IE 對照授權資料卡）、~~（T0 已於 2026-12-31 回答，見該日追記）T5（ADR-045 Q2／Q3，與 LB 決定）、T6（ai_service 回報何時轉交）仍待 Howard。**
- 實作順序：A1 文案統一 → A2 預填涵蓋所有動作類型（A5 測試）→ B1＋B3＋B4＋B5 無距離限制 → AI 緩解 → A3＋A4（規則與審核畫面）。A6 與 B2 不排。

## 追記（2026-12-29，A1、A2 已實作，依審查建議，Howard 授權）

- **A1 已實作**：三種量的白話名稱統一（zh-TW／en 對稱，key 名不動）。整句乘數 `frequency` 一律叫「這一句做幾次」（en：Times this sentence is done），包含欄位標題、輸入框、aria、成功／失敗訊息、Excel 預填說明、LB 檢查與匯出錯誤文案；slot 重複 `repeat_count` 叫「同一次拿住，動作重複幾次」（en：Repeats within one grasp），提示為「例如拿一次起子，鎖 8 顆；只乘這個動作，不乘拿取與放回」。Excel 匯入欄位對應裡的「次數」是 Excel 欄名，不改。
- **A2 已實作**：`QUANTITY_PREFILL_TYPES` 移除，規則 2 對所有動作類型預填 `frequency`。見 ADR-037 D6 追記。
- **A5 部分完成**：`tests/unit/test_excel_quantity.py` 與前端 e2e 已更新（controlled_move 預填、不確定仍留空）；「一次拿 N 個」「用 X 鎖 N 顆」屬 A3，未做。

## 追記（2026-12-29，B1、B3、B4、B5、B6 已實作，依審查建議，Howard 授權）

- **B1 後端**：`row_checks.DistanceMissing` 對「`distance_status=not_applicable`、GM（沒寫類型當 GM）、沒有 `to_vocab_id`」的列回 `distance_missing`（`field=to_vocab_id`、`reason=to_missing`，與「待補：到哪裡」同形）。CM 與已有目的地的 GM 照舊可標。草稿存檔不擋；確認寫入（`work-rows/confirm`）回 409 `ROWS_BLOCKED`。已寫入的列只在 `distance_check_required` 時檢查。
- **核准 gate**：原本 `assert_distance_complete` 只看 `distance_status IS NULL`，已補上同規則。判斷集中在 `row_checks.no_distance_invalid`（Python）與 `distance_unmarked_clause`（SQL，核准 gate 與案件清單的 `unmarked_count` 共用），整合測試逐種組合比對兩者一致。
- **B3＋B4 前端**：判斷集中在 `drafts/logic.ts` 的 `canMarkNoDistance`。批量鈕只標符合的列，其餘保持勾選並顯示「有 N 列還沒有『到哪裡』，沒辦法標無距離…」；兩個抽屜的選項與步驟 4 距離表的鈕不符合時停用並說明。批量鈕強調色（缺距離）只看能標的列。
- **B5 文案**：zh-TW／en 對稱；「無距離」的 title 為「這個動作手不移動（原地操作），不需要算距離」。
- **B6 測試**：`tests/unit/test_row_checks.py`、`tests/integration/test_distance_status.py`（缺目的地 GM 確認 409、補目的地通過、CM 通過、已寫入列、核准 gate、SQL 與 Python 一致）；e2e `work-table-logic`（`canMarkNoDistance`）、`workspace-drafts`（批量只標符合的列、抽屜入口停用）、`workspace-distance`（距離表鈕停用）。
- **既有資料不回溯**：已標 `not_applicable` 且缺目的地的 GM 列，在開了距離檢查的工時表會被核准擋下（視為未標），需補目的地；沒開檢查的舊工時表不受影響。這回答了前述「要不要重檢」：核准時重檢，存檔不動它。
- 尚未做：AI 緩解、A3＋A4；A6 與 B2 不排。

## 追記（2026-12-29，審查修正，Howard 授權）

- **前端計數與後端 gate 一致**：`drafts/logic.ts` 新增 `isDistanceUnmarked(row)`＝沒有距離狀態，或標了 `not_applicable` 但 `canMarkNoDistance` 為否。步驟 4 計數（`Step4Panel`、`WorksheetPage`）、核准 blockers（`ids` 含這些列，點原因會跳到該列）、距離表（`DistancePanel`）、工作台（`WiWorkbench`）都用它。距離表對這種列顯示「待補目的地」並照舊可勾選建議。抽屜已選「此動作無距離」後 `to` 被清掉時，顯示「這一列缺『到哪裡』，無距離無效」。
- **SQL 版**：`distance_unmarked_clause` 對沒有 cycle 的列用 `coalesce(seq_kind, 'GM') = 'GM'`，與 Python「沒寫類型當 GM」一致；整合測試補上沒有 cycle 的列。
- **「到手」維持現狀**：`to` 是 hand 類詞彙（動作結束在手上）仍算有目的地，可標無距離。「到手」與 `same_fixture_endpoints` 都是 IE 明確聲明，系統只看 `to_vocab_id` 有沒有值，不驗證詞彙類別。單元測試（`test_no_distance_to_hand_vocab_counts_as_destination`）與 e2e（`work-table-logic`）鎖定此行為。

- **既有資料盤點（2026-12-29）**：驗收庫（ddm_accept）中「GM、已標無距離、沒有到哪裡」的列為 0，不受影響。

## 追記（2026-12-29，A3、A4 已實作，依審查建議，Howard 授權）

- **A3 規則（只記建議，不自動套用）**：`nlp/quantities.detect_object_count`、`detect_repeat_screws` 辨識句型；`wi_draft_service.apply_quantity_suggestions` 把結果記進 `parse_snapshot`（單句、手填之外的解析都會記，不必有 Excel）。
  - `object_count = {n, evidence}`：「一次拿 N 個」＝物件數量。句型只認句子明確寫「一次」的標記：`N … at once／at a time／in one go`、`N … simultaneously`（同句要有拿取動詞）、「一次／同時＋拿／取／抓／夾＋N＋量詞」、「N 量詞一次／同時拿」。單純的「Pick up 6 labels」不算。N 後面是 `cm`、`seconds`、`steps`、`times` 等單位或次數的不算（所有句型都套用，例：「2 cm at once」）。N 為 2–99。記在第一個「拿取」動作那一列；拆解結果沒有明確的拿取動作時不記（見已知限制 7）。（整條與 2026-12-31 追記第 7 點衝突，已裁決、程式待改，另開 PR）
  - `repeat_suggestion = {n, slot, evidence, tool}`：句中有鎖附動詞（`tighten／fasten／secure／screw／lock／drive／torque`、「鎖／鎖附／鎖緊／旋緊」）＋ N 顆螺絲（或 `screws x N`），**且**有工具詞（`screwdriver`、`electric／power driver`、`drill`、起子、電批、螺絲刀、鉆子、鑽子）或拆解結果有動作帶工具角色。N 為 2–99。
  - **選哪一格（slot＝`x4`，鎖附 `x_screw_fix`）**：實讀規則集（`rule_set_seed_v2`）：「鎖附」只存在於 X 格（`x_screw_fix`「並鎖附固定」，固定 0.216 秒＝6 TMU，repeat 整格乘）；M 格的 `m_screw` 是「滑出螺絲」不是鎖附，`m_rotate` 是旋轉動詞，AI 與規則解析都用 X 表示鎖附（`nlp/linking.py`、`rule_based.py` 的 D3-021：「鎖附→x_screw_fix」）。X 允許 repeat（A、B 禁用），所以建議寫 `cycle.x4.repeat_count`。拆解結果**剛好有一個**動作選了 `x_screw_fix` 才給建議；0 個（例如 AI 把鎖附選成 `m_rotate`）或多個（例如 AI 已展開成 N 個）都算不確定，不給建議。
  - **Excel 數量**：`object_count.n` 或 `repeat_suggestion.n` 等於 Excel 數量時，不預填 `frequency`，走新的規則 5（原因碼 `object_count_not_frequency`、`repeat_suggested`）留空交 IE。兩者與 Excel 不一致時都不走規則 5，維持 A2 預填或規則 4（`sentence_quantity_differs`）。沒有這兩種句型的列照 A2 預填。Excel 沒填時只記建議。
- **A4 審核畫面**：`row_checks` 新增兩條 hint：`repeat_suggestion`（`detail={n, slot, evidence}`）、`object_count`（`detail={n, evidence}`），不擋確認、~~不算待處理~~（2026-12-30 起算入，見文末追記），納入「AI 拆解需要確認」篩選。草稿列顯示白話說明；`repeat_suggestion` 有三個鈕：「採用：『鎖附』重複 N 次」（PATCH 草稿，`x4.repeat_count=N`，其他不動）、「不採用，改成這一句做 N 次」（PATCH，`frequency=N`；這一句已有不同於 1 和 N 的值 M 時，按鈕文字改為「不採用，將目前的 M 次改成 N 次」，不加確認視窗）、「略過」；`object_count` 一個鈕「知道了」。採用與改成這一句做 N 次是改內容（算人改過），工時由引擎重算：整合測試驗證 `x_screw_fix` 重複 8 次比不重複多 7 × 6 TMU，寫入工時表後 TMU 相同。
- **「略過」怎麼記**：新端點 `POST /worksheets/{id}/rows/{row_id}/dismiss-hint`（analyst；body `{code: repeat_suggestion|object_count}`），把代碼記進 `parse_snapshot.dismissed`，在處理紀錄加一筆只有 `detail.dismissed_hint`、沒有 `changes` 的事件，並設 `updated_by`（重新解析同一列不再整列取代）。該列沒有這個建議時回 409 `NoSuchHint`（`ConflictError` 家族，訊息為「這一列沒有可略過的提示」）。沒有沿用「已核對」端點：已核對寫 `changes`，`substantive_edits` 會把它算成人改過內容，用在這裡會順便放行 `ai_unknown_code`。略過不算改內容。
- **抽屜的「同一次拿住，動作重複幾次」**：實讀發現抽屜本來沒有任何 repeat 輸入（i18n 鍵還在、輸入框已不在），而且 `cycle.ts` 的 `buildPayload` 不帶 X 的 `repeat_count`，採用後再用抽屜存檔會把它悄悄清掉。已補：`CycleState.xRepeat`、X 格旁的輸入（只在選了 X 代碼時顯示，1–99；值為 1 時不送 `repeat_count`，維持原 cycle 內容）。G、P 的 repeat 狀態原本就保留，仍沒有輸入框，不在本次範圍。
- **已知限制**：
  1. 句型只認明確寫法。句中沒有 N（例：「Tighten K2X screws」Excel 12，真實資料的常見情況）、沒有工具詞（工具詞與鎖附片段要在同一子句，以 `. ; ,` 切分），或工具在另一列（例：另一列「Pick up electric screwdriver」）都不會有建議，照 A2 預填 `frequency`。鎖附句型的動詞到數字、數字到 screws 之間各最多 2 個詞。
  2. 物件數量只認明確的「一次」標記（at once／at a time／in one go、一次、同時；simultaneously 要同句有拿取動詞）。「Pick up 6 labels」不命中，Excel 填 6 時照 A2 預填。寧可漏不可誤；IE 回報漏判再補句型。
  3. `human_edited` 仍是整列一個旗標：人改了任何欄位，這一列的 `repeat_suggestion`、`object_count`、`ai_semantic_mismatch`、`ai_possible_duplicate` 一併消失；「略過」只影響被略過的那一個。
  4. 建議只給 X 格的鎖附；M 格選了旋轉類動詞的拆解、`composite_unknown`、AI 展開成多個鎖附動作的情況不給建議。
  5. 物件數量只記在 `parse_snapshot`（T1 選項 A），不進 `content`，也不影響 G／P 的選擇；「採用」之後不會把它帶進任何欄位。
  6. 真實資料驗證（`ddm_accept` 的 237 列匯入列、68 個不重複句子，唯讀）：沒有任何一句命中這兩種句型（句子都沒有「一次拿 N」，鎖附句沒有工具詞或沒有 N）；「Tighten K2X screws」(Excel 12)、「Tighten Plastic cover screws x 6」(無 Excel)、「Loosen 10 thumbscrews」(Excel 10)、「Pick up electric screwdriver」、「Install K2X*6」(Excel 6) 都不誤命中，數量照 A2 預填。
  7. `object_count` 只記在第一個明確的「拿取」列；拆解結果沒有 `acquire` 動作時不記（不猜掛在哪一列），該句照 A2／規則 4 處理。
- A5 測試補齊：`tests/unit/test_quantity_suggestions.py`、`tests/unit/test_row_checks.py`、`tests/integration/test_wi_drafts_parsed.py`（A3／A4 區段）、e2e `workspace-drafts`、`work-table-logic`。
- 尚未做：A6（物件數量欄位）、B2 不排；LB ADR-058 落地後再檢討 repeat 與 `decompose` 的銜接。

## 追記（2026-12-30，審核提示算入「待處理」與 T6，Howard 核可）

- **D6 與 A4 的「不算待處理」已被取代**：`ai_semantic_mismatch`、`ai_possible_duplicate`、`repeat_suggestion`、`object_count` 四種提示改為算入步驟 4 的「待處理」計數與篩選。它們仍是 `severity=hint`，不擋確認寫入，也不進「被擋下」；「AI 拆解需要確認」篩選保留。定義與 `summary.review_rows` 見 [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md) 的 2026-12-30 追記。
- **T6 已結**：給 ai_service 的回報已轉交，ai_service 已回覆；回覆內容另存，不在本 ADR 重抄。D6 所列的根因仍待 ai_service 端處理，MOST 端緩解照舊。
- ~~**T0 仍待 Howard 回答**：D1 的定義尚未對照授權資料卡確認。~~（已回答，見 2026-12-31 追記）T5 狀態不變。

## 追記（2026-12-31，T0 已結，Howard 裁決）

T0 狀態：**已結**（剩餘兩點 Howard 同日已回答，見第 6、7 點）。對照依據為教科書 *MOST Work Measurement Systems* 第 4 版（`docs/` 下的 PDF，以下為書頁碼）。本節只記裁決，未改程式。

1. **整句重複＝Frequency（定案）**。Howard：「可以，因為他是長路徑，從哪裡拿，放到哪裡」。(a)「這一句做幾次」即教科書的 Frequency：整個 sequence 重複，總 TMU 乘次數（第 159 頁）。
2. **工具連續鎖 N 顆：只有鎖附時間乘 N（定案，專案決定）**。Howard：「短路徑且有左右手同步的情況，USER基本上只動左手再取螺絲，右手維持不變，所以以鎖的時間去相乘」。
   - 右手只有鎖附那一格乘 N，不另乘右手的移動與對準。現行「採用」寫 `x4.repeat_count=N`，維持不變。
   - **與教科書不同**：第 83–84 頁（BasicMOST）把螺絲之間的移動、工具對準與鎖附一起乘 N。本專案依現場作法不採用，這是刻意的差異。
3. **部分重複設在那一步驟（定案）**。Howard：「若前一個步驟的移動其實沒有去挪動位置，後一個步驟僅有手部運動，針對那一步驟去設重複即可」。沒有挪動位置、只有手部動作時，在那一步驟設 (b)。教科書的 Partial Frequency（第 160–162 頁）也可以重複移動的參數；本專案的 A、B 維持不可設 repeat。
4. **螺絲一次只能拿一個（定案）**。Howard：「不對，不允許一次抓多個螺絲的情況，這樣會導致掉件，所以標準的WI，只能一次一個」。
   - 教科書有一次抓多個的做法（G24 Collect，第 153 頁）；本專案的標準 WI 不允許用在螺絲上，理由是會掉件。
   - D1 例子表中「一次從料盒抓 8 顆螺絲」「8 顆分 2 批、每批一次抓 4 顆」兩例作廢。
   - **程式待改**：D4 第 2 點與 A3 的 `object_count` 規則（一次拿 N 個不乘工時、不預填次數）與本裁決衝突；範圍與程式狀態見第 7 點。
   - 本裁決沒有談到規則集代碼 `g_pick_collect`，該代碼維持不變。
5. **整句次數可用小數（定案）**。Howard：「可以」。(a) 可以是小數，例如每 10 次才做一次的動作（第 161 頁）；(b) 維持整數（教科書允許部分重複用小數，本專案不採用）。

**待確認兩點，Howard 同日已回答**。原話：「左手另寫一列，所有零件都一次一個(所以若像是8顆螺絲那就是拿螺絲*8次, 鎖附*8次, 但是拿螺絲起子*1次 整句*n次是用frequency, G/P的repeat並非frequency)」。

6. **左手取螺絲另寫一列（定案）**。以拿一次起子、連續鎖 8 顆為例：

   | 動作 | 次數 | 記在哪裡 |
   |---|---|---|
   | 拿螺絲起子 | 1 次 | (a) `frequency`＝1 |
   | 拿螺絲（左手，另一列） | 8 次 | 整句重複，(a) `frequency`＝8 |
   | 鎖附 | 8 次 | 只有鎖附那一格重複，(b) slot repeat＝8（第 2 點） |

   - 整句做 n 次用 `frequency`；slot repeat（G／P 等）不是 `frequency`，兩者不可混用。
   - 左右手的 SIMO 標記：**未指定，依 [ADR-020](ADR-020-simo-contribution-semantics.md) 由 IE 標**。被標記的列貢獻 0，所以標或不標會影響總工時。
7. **所有零件一次都只拿一個（定案）**。第 4 點的範圍由螺絲擴大到所有零件。
   - D1 的 (c)「一次處理幾個物件」在標準 WI 中不再是合法情況。
   - **已裁決、程式待改（另開 PR）**：D4 第 2 點與 A3 的 `object_count`（一次拿 N 個＝物件數量、不乘工時、不預填次數）整條與本裁決衝突。改完之前，程式仍照原規則執行。

**提議（Howard 未明確回覆，尚未核可）**：句子寫「一次拿 N 個」時，提示「標準 WI 一次只能拿一個」，建議做 N 次，不擋確認。改程式前要先取得他的確認。
