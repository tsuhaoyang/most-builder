# ADR-045：可分給多人的 wcub——套別、套數、每套次數（對齊 LB ADR-058）

## 狀態

🟡 **proposed**（2026-12-21 草稿，待 LB 與 Howard 決定；**只寫文件，未改任何程式、未跑 migration**）。2026-12-21 依審查意見修訂一次（守恆算式、D5／D9 定位、MOST 自訂規則與 ADR-058 原文分開標示、旗標雙版細節、新增 Q14–Q17）。

- **對齊的 LB 決策**：LB ADR-058〈可分給多人的 atomic group：套別、套數與每套次數〉（LB 狀態 Accepted，Howard 2026-12-21 [H]；LB 程式尚未落地）。
  - LB repo：`tsuhaoyang/line-balance_stream-weaver_v2`，分支 `docs/adr/splittable-atomic-sets`，commit `45bfff66ffd37eda71701a2e4b7c5ed9f42bdf21`。
  - 本 ADR 引用的是該 ADR〈MOST 需要改什麼〉節的原文匯出（2026-12-21，含 D10、D15 補充）。**那一節是本 ADR 的權威輸入**；本 ADR 不改它的規則。
  - 補充（ADR-058 D10、D15）：「每位參與者做完自己那一份、中間不插組外作業」不要求沒有空檔，參與者在自己那一份之內可以空等。
  - **標示規則**：本 ADR 的規則分兩類。**ADR-058 原文**（第 1–9 點）寫「ADR-058 第 N 點」。**MOST 自己的規則或建議**（ADR-058 沒寫、或與它字面不同）一律標「MOST 自訂」或「MOST 建議」，並在〈待 LB／Howard 決定〉有對應的 Q。
- **關聯與預期修訂範圍**（本 ADR 被核可後才生效）：
  - [ADR-044](ADR-044-lb-csv-v1-3-no-tool-split.md)：決策 1 的「`source_wi_row_id` 在檔內唯一」、決策 5 的「`segment`／`qty_scope`／`duration_basis` 不變」會被取代；其餘（20 欄對齊 LB、前置圖檢查、一個 motion 一列的預設）保留。
  - [ADR-035](ADR-035-lb-projection-layer-and-motion-decomposition.md)：D10 的 `wi_group`、wcub、`segment` 標記欄；`segment` 欄退場。
  - [ADR-036](ADR-036-lb-writeback-consumption.md)：D6「件數」的聚合與比對基準（`units` 變成套數）。
  - [ADR-043](ADR-043-object-categories-and-roles.md) §4：「已凍結版本的 LB 匯出不變」會被本 ADR 的升版打破（見 X14、Q16）。
  - [MOST_LB_DATA_CONTRACT_SPEC.md](../lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md)：§2、§3、§6、§7、§8.1、§10。
- **實作計畫**：[adr-045-implementation-plan.md](../roadmap/adr-045-implementation-plan.md)。
- **本檔依據的程式基準**：分支 `docs/adr-045-splittable-wcub-draft`（自 `202603-rc1`，HEAD `62d6dda`，已含 ADR-044 的 v1.3 實作）。下文「檔案:行號」都是這個基準，實作時行號會變。

## 背景

LB 在 2026-12-21 定了新的數量模型：

- wcub（同一個人做完的一組動作）可以標「可分給多人」。可分的 wcub 有**套別**（set_kind）、每個套別一個整數**套數** Q、成員分「每套做 f 次」（`per_unit`）與「每位參與者做一次」（`once_per_person`）。
- `quantity>1` 只能出現在 wcub 裡。不可分的 wcub 也可以帶 `quantity>1`（一個人做完，工時＝`duration × quantity`）。
- `segment`、`qty_scope`、`duration_basis` 退役，`duration` 一律是「做一次的工時」。
- LB 新版**拒收** MOST v1.3 現行輸出裡「`quantity>1` 又不在任何 wcub」的列（MOST 現在用自動開 lot＝合成 `group` 9000+列序的做法產生），所以兩邊必須同版上線。

MOST 現況（已讀程式確認）：

- wcub 只是 `level_entries.worker_cub` 這個文字標籤（`models/v2/worksheet.py:211`），沒有 wcub 實體；前端 `workerCubMeta` 只存序號（`level-system/store.ts:11,123-130`）。要掛「可分」「套別」「套數」，沒有地方放。
- 一個 motion 一列（ADR-044）。`frequency>1` → `quantity=F`、`qty_scope=cyclic`（`lb_projection/quantity.py:35-50`）；無 cub 時合成 `group=9000+seq_no`（`mappers.py:34,47-56`）。
- slot 的 `repeat_count`（手不放的重複）已算進 `total_tmu`，匯出不拆（`quantity.py` 模組說明、`calculate.py:50-57`）。舊的 decompose 與 `E_REPEAT_*` 在 ADR-044 已刪，只剩 git 歷史（刪除前的版本：`312a311:src/ddm_v2/lb_projection/tmu.py`、`tools.py`；`312a311` 是刪除 commit `612c458` 的 parent）。
- 現行規則反向：wcub 成員 `quantity>1` 會被擋（`validator.py:189-195` 的 `E_ATOMIC_QUANTITY`；前端 `level-system/logic.ts:44-46` 的 `canAssignWcub` 擋 `freq>1`）。

## 逐條對照：ADR-058〈MOST 需要改什麼〉第 1–9 點

圖例：✅ 做得到（無衝突）／🔧 做得到但要改（列出檔案）／⚠️ 有衝突或不確定（對應〈待決定〉Q 編號）。

| # | ADR-058 要求 | 判定 | MOST 要改什麼（檔案:行號） | 做不到或衝突 |
|---|---|---|---|---|
| 1 | wcub 加「可分給多人」，匯出每列 `atomic_split=1`；不可分的 wcub 成員可 `quantity>1`（一人做完，工時＝`duration×quantity`）；可分 wcub 須在同一個 cub、無 machine／General、`offline` 一致 | 🔧 | ①**新增 wcub 實體**（`atomic_split` 旗標＋套別）：現在只有標籤（`worksheet.py:211`），要新表＋API＋存檔（`schemas/v2/worksheet.py:24-26`、`worksheet_service.py:326,479,553,773`、`worksheet_revision.py:75-100` 的 `content_hash`、`clone_worksheet` `worksheet_service.py:702`）。②移除「wcub 成員不得 Q>1」：`validator.py:189-195`（`E_ATOMIC_QUANTITY`）、前端 `logic.ts:44-46`、`store.ts:133-137`、`jobsActions.ts:104-115`、`JobDrawer.tsx:71-80` 的 `personBlocked`。③「同一 cub」：`E_ATOMIC_CROSS_GROUP` 已有（`validator.py:201-205`）但**成員都沒 cub 時 `{None}` 長度 1 會放行**；可分 wcub 要求有 cub（Q6）。④「無 machine」：`E_MACHINE_IN_ATOMIC` 已有（`validator.py:196-200`，`role_type` 判定在 `mappers.py:69-77`）；現行對**所有** wcub 生效，ADR-058 只要求可分 wcub，擴到不可分是 MOST 自訂（Q14）。⑤「無 General」：`E_GENERAL_IN_GROUP` 已涵蓋（`validator.py:296-297`，General 不得帶 cub／wcub）。⑥`offline` 一致：`validator.py:206-207` 已有（wcub 內）。 | 不可分 wcub 內成員 Q 不同時 LB 的規則不明（Q5）。**ADR-058 第 1 點說不可分 wcub 的成員 `quantity>1`「LB 不擋」**，所以 MOST 的 `E_ATOMIC_PLAIN_QUANTITY_MISMATCH`、「`machine` 不得進任何 wcub（含不可分）」是 **MOST 自訂規則，不是 ADR-058 的**（Q14）。ADR-058 第 1 點只禁止「可分」wcub 內有 machine／General。 |
| 2 | 可分 wcub 內有一或多個套別，各一個整數 Q；成員選套別與種類（`per_unit`＋`frequency=f`／`once_per_person`）；匯出 `set_kind`、`quantity`（＝該套別 Q）、`member_kind`、`frequency`；「一批只做一次」的動作不放進可分 wcub | 🔧⚠️ | 新資料：套別表（wcub × `set_kind` × Q）；`level_entries` 加 `set_kind`、`member_kind`（`worksheet.py:211-219` 旁）；`models.py:47-58` 的 `ProjectionTags` 加欄；`adapter.py:94-103,118-123` 兩條路徑同步；匯出 `emit.py:26-75,111-136`。成員 `frequency` 的來源要決定（Q2）。 | **`wi_rows.frequency`（motion 整體乘數 F，`worksheet.py:132`）與 LB 的「每套次數 f」是兩個東西**：同時有 Q 與 F 時總次數＝Q×f，WI 工時表的合計（`compute_table`，ADR-020）只乘 F。這是核心設計決定（Q2）。 |
| 3 | 一個 motion 內的重複 N 要分給多人：切成前段、重複段、後段三列，放進一個可分 wcub（單一套別、Q＝N）；前後段 `once_per_person`、重複段 `per_unit` `frequency=1`；三列共用同一個 `source_wi_row_id`；F>1 且 N>1 時 IE 選「不同套」（Q＝F、重複段 `frequency=N`）或「併成一次處理」（Q＝F·N、`frequency=1`） | 🔧⚠️ | 重建 decompose（`lb_projection/tmu.py` 新檔，依 `312a311` 版改寫，見下 c）；`project.py:62-94` 一個 motion 展開成最多三個節點（`precedence.py:127-145` 的節點與 Kahn 編號 `:174-196` 要吃展開後的節點）；`models.py` `ProjectionRow` 加「重複可分」與模式欄。 | ①與 ADR-044「`source_wi_row_id` 檔內唯一」衝突（見下 a）。②F>1 且 N>1 的 TMU 守恆不成立（見下 c、Q3、X5）。③**D9 暫行守衛（Q3 未決前 F>1 且 N>1 一律擋）覆蓋 ADR-058 第 3 點**「IE 要選一種」：Q3 決定前，兩種模式都匯不出去。④三列共用 `seq_no`，`_kahn_number` 要加 part 次序鍵（見 f）。 |
| 4 | `frequency>1` 又不在任何 wcub 的 motion：自動包成單成員可分 wcub（`atomic_split=1`、`quantity=F`、`frequency=1`、`per_unit`），放在原本的 cub；無 cub 時照現行合成 cub；非整數 `frequency` 照現行併進 `duration`、`quantity=1` | 🔧 | `mappers.py:34-56`（`group_id`）、`quantity.py:35-50`（`plan_quantity`）、`project.py:72-94`、`errors.py:51`（`W_AUTO_GROUP_FOR_LOT`）。合成 wcub 的編號見下 b。 | 前提：不是 machine／General（ADR-058 第 1 點：可分 wcub 內不能有兩者，自動包的產物就是可分 wcub）。ADR-058 第 4 點**沒有交代** F>1 的 machine／General 怎麼辦；`E_MACHINE_QUANTITY`（`validator.py:213-217`）、`E_GENERAL_QUANTITY`（`:300-304`）保留、F>1 的 machine／General 仍擋匯出，是 **MOST 自訂**（Q14）。 |
| 5 | 新增 `atomic_split`、`set_kind`、`member_kind`、`frequency`；刪 `qty_scope`、`duration_basis`、`segment`（LB 不讀，帶了記警告）；`duration` 一律做一次的工時；`freeze_worker_count` 不必送；順序不限，建議照 LB `TASK_CSV_COLUMN_DEFS` | 🔧⚠️ | `emit.py:19`（`CONTRACT_VERSION`）、`:26-47`（`COLUMNS`）、`:52-75`（`LbTask`）、`:111-136`（`to_row`）；`tests/contract/lb/lb_task_csv_columns.json` 重抄 LB 新版；`quantity.py:53-89`（`normalize_group_quantities`）整支刪；`validator.py:258-287`（`_check_group_output_consistency`）、`:158-187` 的 segment 檢查刪；`errors.py` 的 `E_SEGMENT_CROSS_GROUP`、`W_SEGMENT_SPLIT_BY_QUANTITY` 刪；前端 `notices.ts:12,16`、`AdvancedView.tsx:18`、`jobs.ts:112,122`、`JobDrawer.tsx:307`、`JobsFlow.tsx:229` 的 segment 顯示。`duration` 現況已是做一次的工時（`quantity.py:48`），只有「非整數 F 併進 duration」是例外（ADR-058 明確保留）。 | LB 新版 `TASK_CSV_COLUMN_DEFS` 尚未給：`freeze_worker_count` 是否留在欄位定義、最終欄序、欄數都要等 LB（Q8）。CSV 的 `frequency` 與 MOST `wi_rows.frequency` 同名不同義，文件與程式都要分開講。 |
| 6 | 可分 wcub 成員依做的順序列出；組內前置邊由前面的列指向後面的列，否則 LB 拒收 | ✅ | 列序＝`task_id` 序（`project.py:95`），前置 id 必小於自己已由 `validator.py:114-115`（`E_TASK_GRAPH_INVALID`，`predecessor_not_smaller`）擋，所以「組內邊順著列序」是現有檢查的子集。三列展開時 chain 內 `pre→rep→post` 必須是 `task_id` 遞增（展開節點時給 `seq_no` 小數序或展開後再編號）。 | 無。（「組外作業不插進組內」是 LB solver 的語意，MOST 不輸出額外資訊。） |
| 7 | 匯出前檢查八條 | 🔧 | 逐條 E 碼草案見實作計畫〈檢查〉。多數是 `validator.py` 加函式；`E_ATOMIC_QUANTITY` 移除。 | 「同一 wcub、同一套別 `quantity` 相同」在不可分 wcub（套別為空）的解讀不明（Q5）。第 7 點「`once_per_person` 的 `frequency` 是 1」與第 2 點例子（該列 `frequency` 空白）不一致（Q15） |
| 8 | 回寫 `lb-most-writeback-v2`：`units`＝每人分到的套數，次數＝套數×`frequency`；同 motion 三列依 `source_wi_row_id` 聚合，取 `per_unit` 那列的 `units` | 🔧⚠️ | `lb_writeback_service.py:239`（`_parse_qty_scope`）、`:90-99`（`RowPlacement`）、`:389-405`（`_motion_units`：現靠 `qty_scope`／各列取最大值）、`:352-386`（`aggregate`：已依 `source_wi_row_id` 聚合，**不依賴唯一**）、`:456-478`（件數比對）、`export_service.py:151-165`（`projected_quantities`）；`models/v2/lb_writeback.py` 的快照欄。MOST 目前不用回寫，可延後。 | 回寫 payload 是否帶 `member_kind`、`set_kind`、`frequency`（沒有就無法「取 `per_unit` 那列」，只能退回推算）、`once_per_person` 列的 `units` 內容，ADR-058 沒寫（Q9）。 |
| 9 | 例子：套別 A 做 4 套，每套鎖 2 顆＋貼 1 張標籤，每人拿放起子各一次 | ✅ | 4 個 wi_row 各一個 motion、同屬一個可分 wcub；成員 `frequency` 的寫法見 Q2。匯出須能逐字產出該 CSV（列出為驗收 fixture，見計畫〈測試〉）。 | 例子的 `frequency` 欄在 `once_per_person` 列為空白、`per_unit` 列為整數；`to_row` 的空值處理要支援（`emit.py:95-96` 已有 `_opt_int_text`）。**這與第 7 點「是 1」字面不同，驗收 fixture 用哪個要等 Q15。** |

## 特別回答

### a) 第 3 點：三列共用 `source_wi_row_id` 與 ADR-044「檔內唯一」

**結論：MOST 技術上可以接受共用，不必加欄；這是 MOST 建議，不是 ADR-058 的規定**（ADR-058 第 3 點只說「三列共用同一個 `source_wi_row_id`」，沒有說 LB 回寫怎麼辦）。是否採用待 LB／Howard 決定（Q1）。

實讀各處是否依賴唯一：

| 位置 | 是否依賴唯一 | 處理 |
|---|---|---|
| ADR-036 回寫聚合 `lb_writeback_service.py:352-386` | **不依賴**：本來就依 `source_wi_row_id` 聚合（General 每站插一份、共用同 id，`:360-366`；ADR-036 D6）。ADR-044「後果」說的「回寫的多列處理可簡化」**不成立，要保留**。 | 保留；改 `_motion_units`（第 8 點） |
| `export_service.projected_quantities` `:151-165` | 用 `out[t.source_wi_row_id] = t.quantity`，同 id 後者蓋前者。三列的 `quantity` 在 ADR-058 例子裡**都等於該套別 Q**（例子四列都是 4），所以結果相同。 | 不改行為，加斷言：同 id 各列 Q 必須相同 |
| `report.py:27` `task_by_wi = {t.source_wi_row_id: t …}` | **依賴唯一**：後者蓋前者，`rows[].task_ids` 只會有一個 id、`duration_ms_total` 只算一列。 | 改成 `dict[str, list[LbTask]]`；`task_ids` 本來就是 list（`:34`），是加法相容（ADR-011） |
| `validator.py:292` `_check_general` 的 `task_by_row` | 依賴，但 General 永不展開（General 不進可分 wcub），安全。 | 不改，加註解 |
| `validator.py:72-89` TMU 守恆 | 以列為單位加總，不依賴唯一，但乘數公式要改（見 c） | 改公式 |
| `validator.py:55,169,339-350`（`row_by_id.get(...)`） | 以 `wi_row_id` 查來源 motion，多列共用只是多次查同一列。 | 不改 |
| 契約文件 | Spec §2（`MOST_LB_DATA_CONTRACT_SPEC.md:38`）、§6（`:182`）、ADR-044 決策 1、`MOST_LB_CSV_V1_3_FOR_LB.md` 明寫唯一。 | 改文件 |
| LB 端 | 已查證：`LB_REPLY_MOST_LB_CSV_V1_3.md` Q2 寫「LB 只是把它照存下來，回寫時當對應鍵」「回寫契約要求消費端依 `source_wi_row_id` 聚合」。**那是對 v1.3 拆工具列的回覆，早於 ADR-058，不是針對三列共用的新確認**，所以只當佐證，仍待 Q1。 | 待 LB 確認（Q1） |

**替代做法（不建議）**：另加 `source_part`（`pre`／`rep`／`post`）欄，讓 `(source_wi_row_id, source_part)` 唯一。**這與 ADR-058 第 5 點「新增 `atomic_split`、`set_kind`、`member_kind`、`frequency` 四欄」衝突**（多出第五個新欄，ADR-058 沒寫 LB 怎麼讀），採用要先改 ADR-058。代價：LB 要多讀一欄、改回寫、改契約；好處只有回寫時不用靠 `member_kind` 辨認哪列是重複段。若 LB 的回寫 v2 有帶 `member_kind`（Q9），這個好處就沒有了。**MOST 建議：不加欄，共用 `source_wi_row_id`**（待 Q1）。這需要 LB 確認回寫 v2 對同 id 多列的輸出方式（Q1、Q9）。

### b) 第 4 點：自動開 lot 怎麼改；合成 wcub 的編號

現況（`mappers.py:47-56`、`quantity.py:35-50`、`project.py:72-94`）：`F>1`（整數）→ `quantity=F`、`qty_scope=cyclic`、`duration_basis=once`；無 cub → `group=9000+seq_no`＋`W_AUTO_GROUP_FOR_LOT`；cub 內混 Q 再由 `normalize_group_quantities` 改寫 `segment`／`duration_basis`。

建議改法：

1. `plan_quantity` 回傳形狀改為「次數 F、處理方式」：整數 `F>1` 且該列**未在任何 wcub**、**不是 machine／General** → `auto_wrap`（單成員可分 wcub：`atomic_split=1`、`set_kind` 固定一個預設名、`quantity=F`、`frequency=1`、`member_kind=per_unit`）；整數 `F>1` 且在**不可分 wcub** → `quantity=F`、其餘欄空白（第 1 點）；非整數 F → 併進 `duration`、`quantity=1`、`W_FRACTIONAL_FREQUENCY_BAKED`（不變）。
2. `mappers.group_id`：刪掉「`quantity>1` 就合成 group」那個分支，改成「所屬的 wcub 是合成的（`auto_wrap`）或可分 wcub 成員都沒 cub 時，合成 `group`」（Q6）。合成值沿用 `9000+seq_no`（單成員取該列 `seq_no`；多成員的 IE 可分 wcub 取成員最小 `seq_no`）。`SYNTHETIC_GROUP_BASE` 與 `E_GROUP_ID_RESERVED`（`validator.py:144-155`）不變。
3. `W_AUTO_GROUP_FOR_LOT`（`errors.py:51`）改名為 `W_AUTO_WCUB_FOR_QUANTITY`（訊息說「這個動作做 F 次，已自動包成可分給多人的一組」，以及是否同時合成了 cub）。前端 `notices.ts:12`、i18n 的對應字串（`zh-TW.ts:1956`、`en.ts`）同步（ADR-032 雙語對稱）。
4. 刪 `normalize_group_quantities`（`quantity.py:53-89`）、`W_SEGMENT_SPLIT_BY_QUANTITY`：cub 內不同 wcub／不同套別的 Q 不同不再需要分 segment（但 LB 是否容許同一 cub 內 Q 不同的列共存，ADR-058 沒明講，Q5 一併確認）。

**合成 wcub 的編號（`atomic_group`）**：

- IE 自己建的 wcub 編號是前端 `createWcub` 取最小未用的正整數（`store.ts:123-130`，`wcub1…`），匯出取標籤裡的數字（`mappers.py:59-66`）。
- 建議合成編號用 **`9000 + seq_no`（取該 motion 的 `seq_no`）**，與合成 `group` 同一個保留區，並新增 `E_ATOMIC_ID_RESERVED`：IE 的 wcub 編號 ≥ 9000 擋匯出（與 `E_GROUP_ID_RESERVED` 對稱，`validator.py:144-155`）。`seq_no` 在同一工時表內唯一（`uq_wi_rows_worksheet_id_seq_no`，`worksheet.py:164`），所以合成編號不會互撞；`group` 與 `atomic_group` 是兩個欄位，各自編號空間（已查證 `LB_REPLY_MOST_LB_CSV_V1_3.md` Q3：「LB 不會自己產生 `group` 編號，也不按範圍或大小解讀 `group` 值」，它只講 `group`、沒講 `atomic_group`，後者是否同理是推論，請 LB 確認，Q7）。
- 取捨：另一種是「IE 最大 wcub 編號 +1 起連號」。好處是編號小，缺點是 IE 新增 wcub 時合成編號會跟著位移，前後兩次匯出的差異變大（版本比較困難）。`9000+seq_no` 的缺點是插入列會讓 `seq_no` 位移，這跟現行合成 `group` 一樣，可接受。**建議 `9000+seq_no`，待 LB／Howard 決定（Q7）**。
- 「重複可分」的 motion（第 3 點）三列同屬一個合成 wcub，編號同樣用該 motion 的 `9000+seq_no`。

### c) decompose 擴到所有 motion：`E_REPEAT_*`、TMU 守恆

**舊 decompose 做什麼**（`312a311:tmu.py`、`tools.py`）：只對「持工具的 motion」跑，把七格切三桶：`setup_pre`（slot 0–2＋重複區塊 R 之前的非零 use 格）、`use_once`（R 內每格的單次工時）、`setup_post`（R 之後的非零 use 格＋slot 6）；斷言 `setup_pre + N×use_once + setup_post == total_tmu`。R 是 use 段（slot 3–5）內「有 `repeat_count≠1` 的非零格」的連續區塊，單次工時用 `compute_cycle(strip_repeats(...))` 重算（權威）。ADR-044 已整批刪除。

**三個 E 碼什麼情況會發生**（依舊邏輯，並對照現行引擎 `calculate.py`）：

| 碼 | 觸發條件 | 現實會不會發生 | 要不要復活 |
|---|---|---|---|
| `E_REPEAT_MIXED` | R 內各格 `repeat_count` 不同（例：G×3、P×2） | 引擎允許每格獨立設 repeat（`calculate.py:50-57`：G/P/M/X/I 各自 `_repeat`），所以資料層會出現 | **復活**，只對 IE 標了「重複可分」的 motion 報。沒標的 motion 照現行併進 `duration`，不受影響 |
| `E_REPEAT_NONCONTIGUOUS` | 重複格之間夾著一個非零、沒重複的格（例：GM 的 G×3、A 非零、P×3；只看非零格，零格不算斷開） | GM 的 slot 3、4（A、B）不能 repeat（`_no_repeat`，定義 `calculate.py:60-63`，呼叫在 `:67`、`:83`、`:96`），所以 G 與 P 同時重複又夾著 A／B 時會發生 | **復活**，同上 |
| `E_REPEAT_NONLINEAR` | M 格在 R 內且含伴隨維度（手度／腳步）：M＝`max(動詞×N, 手度, 腳步)`，手度／腳步**不乘** repeat（`calculate.py:152,172-183` 附近），不能線性拆 | CM 的 M 格同時選動詞與手度／腳步時會發生 | **復活，但判斷要重寫**：舊判斷看 `comp.hand_cm／foot_cm` 鍵（`tmu.py:178-181`），現行 slot 資料是 `verb_code`＋規則集的 `kind in M_COMPANION_KINDS`（`calculate.py:164`）、`angle_deg`、`distance_cm`。改用規則集判斷 |

**還有三個舊 decompose 沒處理、擴到所有 motion 會碰到的情況**（我的新增建議，非 ADR-058 內容）：

1. **R 可在 slot 2（G）**：舊版把 slot 0–2 一律當 acquire，G 有 repeat 就報 `E_TOOL_ACQUIRE_REPEAT`（`tmu.py:71-75`）。對一般 motion，G 重複是正常的（例：連抓 N 顆）。新版 R 的候選格改為引擎允許 repeat 的格：GM＝{2, 5}、CM＝{2, 3, 4, 5}；slot 0、1、6（A、B、返回 A）不可 repeat（引擎已擋）。連續性仍只看非零格。
2. **`manual_override`**：人工覆寫值取代該格的**整格**工時（`calculate.py:293-301`），repeat 不再乘。覆寫格落在 R 內時，單次值不能用 `strip_repeats` 重算得出。建議新碼 `E_REPEAT_OVERRIDE` 擋下（或改用 override÷N 並記警告；建議擋，因為是人工值、不猜）。
3. **規則集 `multiplier`**：`total_tmu = round(Σ格 × rs.multiplier, 3)`（`calculate.py:304`），而舊版斷言拿**未乘 multiplier** 的格加總比 `total_tmu`（`tmu.py:106-107,121-123`），只有 multiplier＝1 才成立。新版三桶都要乘 multiplier，容差改為 `round(…,3)` 的 0.001 TMU 等級。

**只在 IE 標「重複可分」的 motion 上跑**：沒標的 motion 不拆、不跑 decompose、不報 `E_REPEAT_*`（維持 ADR-044 的行為：repeat 已併進 `total_tmu`）。標了之後才需要 slot 結構合格，否則擋匯出並指到該列。

**decompose 需要規則集，投影層是純函式**（`adapter.py` 只吃 dict，實作書 §1）：建議由 `export_service._project`（`:120-132`，有 session）依 `most_cycles.rule_set_id` 取 `RuleSetData`、用 `compute_cycle` 算出每個標記列的 `RepeatPlan`（`pre_tmu`、`once_tmu`、`post_tmu`、`n`、`error`），放進 `ProjectionRow`（新欄，`extra="forbid"` 需加欄），投影層不 import 引擎。dry-run 路徑 `rows_from_save_payload`（`adapter.py:107-139`）已有 `compute_cycle` 的 `res.slot_tmus` 可用。

**TMU 守恆怎麼寫**：現行 `validator._check_tmu_conservation`（`:72-89`）：`Σ_motions(total_tmu×freq×36)` ＝ `Σ_tasks(duration × (quantity if cyclic else 1))`。`qty_scope` 退役後改成每列乘數 `mult(t)`：

| 列種類 | `mult` |
|---|---|
| 一般列（無 wcub、Q＝1） | 1 |
| 不可分 wcub 成員，`quantity=Q` | Q |
| 可分 wcub，`per_unit` | Q × f |
| 可分 wcub，`once_per_person` | 1（假設只有一人參與；實際人數 LB 才知道，MOST 以一人為基準） |

左式的來源 motion 展開也要跟著。記號：F＝`wi_rows` 的 motion 乘數（整數），N＝slot 重複次數，`pre`／`rep`／`post`＝前段／單次重複段／後段的 TMU，WI 表的總工時＝`F×(pre + N·rep + post)`。

- **F＝1、N>1（單套重複）**：Q＝N，`pre + N×rep + post == total_tmu`（單人基準守恆，精確）。
- **F>1、N>1，兩種模式都有同一個差額 `(F−1)(pre+post)`**（ADR-058 第 3 點的寫法與 MOST 工時守恆的衝突，不是 MOST 自己加的規則）：

| 模式（ADR-058 第 3 點） | 前段 | 重複段 | 後段 | 匯出總和 | 與 WI 表的差 |
|---|---|---|---|---|---|
| 不同套：Q＝F | `once_per_person`（乘數 1） | `per_unit`，`frequency=N`（乘數 F·N） | `once_per_person`（乘數 1） | `pre + F·N·rep + post` | `(F−1)(pre+post)` |
| 併成一次處理：Q＝F·N | `once_per_person`（乘數 1） | `per_unit`，`frequency=1`（乘數 F·N） | `once_per_person`（乘數 1） | `pre + F·N·rep + post` | `(F−1)(pre+post)` |

- **選項 A（前後段改 `per_unit`、`frequency=1`）只修得了「不同套」**：不同套的前後段乘數變成 Q＝F，總和＝`F·pre + F·N·rep + F·post`，與 WI 表相等。**修不了「併成一次處理」**：那個模式 Q＝F·N，前後段若改 `per_unit` 乘數會變成 F·N，變成多算；而且 ADR-058 的語意是「F·N 次連續做、手不放」，前後段本來就只做一次，**這個差額是 ADR-058 刻意的物理語意，不是 bug**。所以併成一次處理只有兩條路：**接受差額並顯示警告**（`W_SPLIT_TMU_DELTA`），或**不可匯出**（`E_SPLIT_F_AND_N` 只對這個模式）。這個選擇是 Howard 的決定，寫在 Q3。
- 選項（待決定，Q3）：
  - 「不同套」：(A) 前後段改 `per_unit`、`frequency=1`，守恆精確，但偏離 ADR-058 第 3 點「前後段是 `once_per_person`」的字面，要 LB 同意；(B) 照 ADR-058 字面，守恆允許差額＋警告；(C) 不支援，擋匯出。
  - 「併成一次處理」：(B) 接受差額＋警告；(C) 不可匯出。A 不適用。
- **MOST 建議**：不同套選 A（要 LB 同意）；併成一次處理由 Howard 定。理由：「匯出的工時＝工時表的工時」是單一權威引擎的要求（ADR-035 D10 守恆），(B) 會讓兩邊總工時不同，除非 Howard 明確接受。**在 Q3 決定前，D9 的暫行守衛一律擋 F>1 且 N>1。**
- **容差**：毫秒取整讓每列 `duration` 有 ≤ 0.5 ms 的誤差，該誤差會乘上這一列的乘數。一般式：`tol = Σ_列 0.5 × mult(列)`（與現行 `validator.py:84` 的 `tol += 0.5 * mult` 同型，只是 `mult` 改用上面的新乘數表）。例：F＝1、N 重複的三列是 `0.5×(1 + N + 1)`；F>1 且 N>1 的「不同套」（字面）重複段乘數是 F·N，所以 `0.5×(1 + F·N + 1)`；選項 A 的前後段乘數各是 F，所以 `0.5×(F + F·N + F)`；「併成一次處理」重複段乘數是 F·N。per_set 重複段的乘數＝套數 F × 每套次數 N，不是 N。

### d) IE 在 Level System 設定套別、套數、成員種類（畫面草案）

現有畫面：Level System 的「作業版」（`JobsShell`／`JobsFlow`／`JobDrawer`）。每個作業的右側抽屜 `JobDrawer.tsx` 有幾個是非題：同一工站（cub）、同一個人（wcub，`:120-127`）、離線、固定站。進階版 `AdvancedView.tsx:159-227` 有 wcub 清單（指派／移除）。草案放在「同一個人」那題底下展開，不另開頁：

```
┌ 作業：鎖螺絲並貼標籤（作業名稱可改）─────────────────────────┐
│ 範圍：整個作業（4 步）                                         │
│ ☑ 同一工站                                                     │
│ ☑ 同一個人做完                         [wcub7]                 │
│    └ ☑ 可以分給多人做                                          │
│        ⓘ 分給多人時，每個人做完自己那一份再換下一位；            │
│          組內不能放機台動作或通用動作，必須在同一個工站內。       │
│                                                                │
│        套別                                                    │
│        ┌──────┬──────────────┬──────────────────┐              │
│        │ 名稱 │ 套數（整數） │                  │              │
│        │ [A ] │ [ 4 ]        │ [刪除套別]        │              │
│        └──────┴──────────────┴──────────────────┘              │
│        [＋ 新增套別]                                            │
│                                                                │
│        成員（依做的順序）                                        │
│        步驟               套別    種類               每套次數    │
│        11 拿起電動起子    [A ▾]  ( )每套做 (•)每人一次   —       │
│        12 鎖螺絲          [A ▾]  (•)每套做 ( )每人一次   [ 2 ]   │
│        13 貼標籤          [A ▾]  (•)每套做 ( )每人一次   [ 1 ]   │
│        14 放下電動起子    [A ▾]  ( )每套做 (•)每人一次   —       │
│                                                                │
│        ⚠ 每個套別至少要有一個「每套做」的步驟。                    │
│        ⚠ 「一批只做一次」的步驟請移出這一組。                      │
└────────────────────────────────────────────────────────────────┘
```

- 勾「可以分給多人做」前：行為與現在的「同一個人」完全相同（含現在被擋的 `freq>1`：改為允許，`quantity＝F`，第 1 點）。
- 「每套次數」欄（`f`）的儲存方式見 Q2（建議：畫面顯示 f，存檔時寫成 `wi_rows.frequency = Q×f`）。**副作用**：`frequency` 變成 Q×f，Q 同時存在套別表與每個成員的 `frequency` 兩處；改 Q 若不同步重算每個成員的 `frequency`，會靜默改掉工時表合計、`content_hash`（`worksheet_revision.py`）與距離狀態（頻率變了會被視為列改動）。所以改 Q 必須在同一次存檔內重算所有 `per_unit` 成員的 `frequency`，並提示 IE。
- 「重複可分」放在**單一步驟**的細節（`JobDrawer` 的步驟標籤列，`:305-307` 一帶；`StepTag` 在 `jobsModel.ts:19-29`）：

```
步驟 12 鎖螺絲 ─ 這一步在動作表裡有「重複 8 次（手不放）」
  ( ) 併進工時（預設，現行做法）
  ( ) 可以分給多人做      ← 選了就自成一組可分的作業，不能同時屬於上面的 wcub
        └ 這一步每次還要做 F＝2 遍時，請選：
            ( ) 不同套：2 套，每套重複 8 次
            ( ) 併成一次處理：16 次連續做
          （沒選不能存檔；兩種的工時差異見說明）
```

  這個「F>1 且 N>1 兩選項」的畫面**等 Q3 決定後才做**；Q3 決定前，F>1 且 N>1 的重複可分只顯示「目前不能匯出，請改併進工時或把 F 併進作業」（D9）。

- 上述欄位對應：`atomic_split`＋套別表（wcub 層）、`set_kind`／`member_kind`／成員 `f`（`level_entries`，成員層）、`repeat_split`／`repeat_split_mode`（`level_entries`，motion 層）。資料模型見計畫〈資料模型〉。
- 檢查即時提示走現有的 notices 機制（`notices.ts`、`AdvancedView.tsx:18` 的 E 碼清單），文案走雙語（ADR-032）。

### e) F>1 且 N>1：「不同套／併成一次」的資料欄位與選項

不自定規則，只列選項：

- **欄位**：`level_entries.repeat_split_mode`，型別文字，允許值 `NULL`｜`per_set`（不同套）｜`merged`（併成一次處理）；另有 `level_entries.repeat_splittable`（布林，motion 是否標「重複可分」）。兩欄可合併成一欄（`NULL`＝不可分，`per_set`／`merged`＝可分並選了模式），但 F＝1 時模式不適用，單獨一個布林較好讀。
- **預設值**：
  - 不可分（`repeat_splittable=false`）：預設，現行做法（併進 `duration`）。
  - 可分且 F＝1（或 N＝1 已不需要拆）：`repeat_split_mode` 不適用，留 `NULL`。
  - **可分且 F>1 且 N>1：沒有預設**。ADR-058 說「LB 不猜」，MOST 也不猜：模式為 `NULL` 時存檔允許（草稿），**匯出擋下**。**Q3 決定前**，F>1 且 N>1 無論有沒有選模式都擋（D9 暫行守衛 `E_SPLIT_F_AND_N`）；Q3 決定後才啟用 `E_SPLIT_MODE_REQUIRED` 與畫面上並列兩個選項、都不預選。
- **兩個選項的結果**（照 ADR-058 第 3 點）：

| 模式 | `quantity`（Q） | 重複段 `frequency` | 前後段 | 守恆（見 c） |
|---|---|---|---|---|
| `per_set` 不同套 | F | N | `once_per_person` | 差 (F−1)(pre+post)；選 c 的 (A) 前後段改 `per_unit`、`frequency=1` 可修 |
| `merged` 併成一次處理 | F·N | 1 | `once_per_person` | 差 (F−1)(pre+post)；選項 A 修不了，是 ADR-058 的物理語意，由 Howard 定接受差額或不可匯出（Q3） |

- 非整數 F 與可分重複併用：套數必須是整數，擋匯出 `E_SPLIT_FRACTIONAL_FREQUENCY`（等同舊 `E_TOOL_FRACTIONAL_FREQUENCY`）；Q 必須 ≥ 1（Q8 之外的邊界見 Q11）。

### f) 其他情境：SIMO、自動包與重複可分的交互、編號、畫面規則

以下是 ADR-058 沒有寫的情況，規則都是 **MOST 建議**，不是 ADR-058 的。

1. **SIMO 與重複可分**。現況：SIMO 從屬列（`simo_group_id` 有值）不輸出，守恆兩邊都不算（`validator.py:75-76` 的 docstring、`precedence.py:58`），只記 `W_SIMO_COLLAPSED`（`validator.py:354-359`）。建議：
   - 從屬列不展開、不自動包、不做重複可分，維持「不輸出」；它自己的 `frequency`／`repeat_count` 不進匯出（現況就是這樣）。
   - 主列（leader）可以自動包（F>1）。主列標「重複可分」：SIMO 的工時由主列代表，從屬列重複次數與主列不同時展開三列會讓同時動作的語意不明。**建議擋（`E_SPLIT_REPEAT_IN_SIMO`）**，待 Howard（Q17）。
2. **自動包與重複可分的交互**。自動包只處理「F>1、**未標重複可分**、不在任何 wcub」的 motion。標了重複可分的 motion 自成合成 wcub（第 3 點），**不再自動包**：F＝1 時 Q＝N；F>1 且 N>1 走 D9／Q3；F>1 且 N＝1（重複次數 1，沒有可拆的重複段）等同未標，走自動包。已在 IE 建的 wcub 內的 motion 不自動包（第 1 點：不可分 wcub 帶 `quantity=F`；可分 wcub 內是 `per_unit` 的 `frequency`，Q2）。
3. **三個 part 共用 `seq_no`**。重複可分的 motion 展開成最多三個節點，三者 `seq_no` 相同、`wi_row_id` 相同。`_kahn_number`（`precedence.py:174-196`）以 `(seq_no, wi_row_id)` 排優先序，且 `seq_by_id`／`indeg`／`order` 都以 `wi_row_id` 為鍵，直接餵三個同 id 的節點會互相覆蓋。實作時節點鍵要改成 `(wi_row_id, part)`，優先序改成 `(seq_no, part_order, wi_row_id)`，`part_order`：`pre`＝0、`rep`＝1、`post`＝2。這同時保證 chain 內 `pre→rep→post` 的 `task_id` 遞增（第 6 點）。
4. **畫面：移除「tool-held 擋 wcub」**。現行 `canAssignWcub` 擋 `freq>1` 與 tool-held（`logic.ts:36,44-46`、`store.ts:13,132`）。ADR-044 起投影層不讀詞彙類別、工具不影響匯出（domains.yaml `lb-projection` 的 invariants），tool-held 擋 wcub 已沒有匯出面的理由，**建議連同 freq>1 一起移除**；若 Howard 要保留，須另寫理由（ADR-044 之後無依據）。實作計畫 3.4 同步。

## 決定（MOST 側建議；與 ADR-058 不一致或不確定處見〈待 LB／Howard 決定〉）

- **D1**：新增 wcub 實體（表），承載 `atomic_split` 與套別（`set_kind`＋Q）；`level_entries.worker_cub` 標籤保留作為成員歸屬。理由：Q 是套別層級的值，要「同套別 Q 相同」，放在 wcub 層級就沒有不一致的可能（結構上防呆，檢查只當護欄）。
- **D2**：成員層欄位放 `level_entries`：`set_kind`、`member_kind`；motion 層欄位 `repeat_splittable`、`repeat_split_mode`。沿用 ADR-035 D7「LB 標記欄放 `level_entries`」。
- **D3**：自動包成可分 wcub（第 4 點）取代自動開 lot；合成 `atomic_group=9000+seq_no`、合成 `group=9000+seq_no`；新增 `E_ATOMIC_ID_RESERVED`。
- **D4**：decompose 以「IE 標了重複可分」為唯一觸發，不對所有 motion 預設拆；擴大的是「decompose 有能力處理一般 motion」，不是預設拆。
- **D5（MOST 建議，待 Q1）**：`source_wi_row_id` 允許在同一個重複可分 motion 的三列共用；其餘列維持一個 motion 一列、各自唯一。ADR-058 第 3 點寫了共用，但 LB 回寫怎麼消費（Q1、Q9）與是否另加 `source_part` 欄尚未確認；Q1 決定前不寫進契約。
- **D6**：`segment`、`qty_scope`、`duration_basis` 退出匯出。MOST 的 `level_entries.segment` 欄**保留**（ADR-011 加法演進，後續 migration 才刪）：畫面不再顯示、存檔不再寫入新值（既有值原封不動）、匯出不輸出；匯出前**只讀它一次，用來發 `W_SEGMENT_IGNORED`**（資料裡有值但不輸出，只警告、不擋、不影響輸出）。所以「不再讀寫」的準確說法是：不讀來輸出、不寫新值，只讀來警告。
- **D7**：契約版本升 **`most-lb-csv-v2.0`**（欄位與語意不相容，LB 新版拒收 v1.3 的 `quantity>1` 裸列，不屬於 v1.x 的加法演進）。回寫契約對應 LB 的 `lb-most-writeback-v2`。
- **D8**：兩邊同版上線，MOST 以 feature flag（環境變數）在 `most-lb-csv-v1.3` 與 `v2.0` 之間切換匯出，直到 LB 新版就位；版次由 Howard 定（Q12）。旗標雙版的具體做法（現有 invariant：**版本字串的唯一權威是 Spec 標題**，`emit.CONTRACT_VERSION`、匯出報告、fixture `contract_version`、freeze test 四處必須與之相等，Spec §10）：
  - **兩份欄位 JSON**：`tests/contract/lb/lb_task_csv_columns.json`（v1.3，20 欄，凍結不動）與新增 `lb_task_csv_columns.v2.json`（v2.0，LB 新版 `TASK_CSV_COLUMN_DEFS` 的複本，含 LB 來源 commit）。`emit.py` 依旗標選 `COLUMNS`、`CONTRACT_VERSION`；兩組常數並存，不用單一模組變數在匯入時決定。
  - **freeze test 參數化**：`test_lb_projection_contract_freeze.py` 對 `(version, columns_json)` 兩組參數各跑一次，逐字比對 `COLUMNS`、`CONTRACT_VERSION`、報告的 `contract_version`；`test_contract_version_is_v1_3` 改為參數化版本，不得刪掉 v1.3 那組（旗標預設 v1.3 時的回歸）。
  - **Spec 標題與報告版本的對法**：Spec 標題是唯一權威，同一時間只能有一個。旗標未切換（預設 v1.3）時，Spec 標題仍為 `most-lb-csv-v1.3`，v2.0 的內容寫在 Spec 的「v2.0 草案」附節，**不改標題**；切換（LB 新版上線同日）的那個 PR 才把標題改為 `most-lb-csv-v2.0`、預設旗標改 v2.0、v1.3 那組測試改為「旗標回退路徑」。因此在切換前，旗標設為 v2.0 的匯出，其報告 `contract_version`＝`most-lb-csv-v2.0` 會與 Spec 標題不相等：**這種匯出只允許在測試與 `lb_v13_probe` 類真機驗證中使用，正式環境旗標預設 v1.3、切換前不得打開**，並以測試固定（旗標 v2.0 且環境為正式 → 啟動拒絕）。
  - Spec §10 現有規則：major 升版「須新 ADR＋LB 端同步落地後才切換」，旗標做法與這句相容：程式可先合併，**切換**在 LB 落地後。
- **D9（Q3 未決前的暫行守衛；覆蓋 ADR-058 第 3 點）**：ADR-058 第 3 點要 IE 在「不同套」與「併成一次處理」中選一種，兩種都會讓匯出總工時比 WI 表少 `(F−1)(pre+post)`（見 c）。TMU 守恆原則不放寬，所以 Q3 由 LB 與 Howard 決定前，MOST 對 F>1 且 N>1 的重複可分 motion 一律擋匯出（`E_SPLIT_F_AND_N`），而不是匯出一個與工時表不同總工時的檔。**這是對 ADR-058 第 3 點的暫時偏離**：Q3 決定後 D9 即撤銷或改寫（只擋被決定為「不可匯出」的模式）。D9 不影響 F＝1、N>1 的重複可分。

## 待 LB／Howard 決定

每項標出誰決定與 MOST 建議。MOST 不自己定這些規則。

| # | 問題 | 選項 | MOST 建議 | 決定者 |
|---|---|---|---|---|
| Q1 | 三列共用 `source_wi_row_id`（ADR-058 第 3 點有寫共用，但回寫與契約的細節沒寫） | A 共用（LB 不改）／B 另加 `source_part` 欄（**與 ADR-058 第 5 點「只新增四欄」衝突**，採用要先改 ADR-058） | A（MOST 建議，D5） | LB＋Howard |
| Q2 | 成員「每套次數 f」與 MOST `wi_rows.frequency`（motion 整體乘數）怎麼對應 | A `frequency` 直接當 f，總次數＝Q×f（WI 表合計少乘 Q，要改 `compute_table`）／B `frequency`＝總次數，匯出時 f＝`frequency`÷Q（須整除，否則擋）／C 另存 f 欄、WI 表合計另算 | B，畫面顯示 f、存檔寫 `Q×f`；理由：不動單一權威引擎的合計。**B 的副作用**：`frequency=Q×f` 讓 Q 存在兩處（套別表與每個成員的 `frequency`），改 Q 若漏重算，會靜默改變工時表合計、`content_hash`、距離狀態；所以改 Q 必須在同一次存檔內重算所有 `per_unit` 成員，並提示 IE | Howard |
| Q3 | F>1 且 N>1 的 TMU 守恆（c、X5）：「不同套」與「併成一次處理」**兩個模式**的差額都是 `(F−1)(pre+post)`（前後段 `once_per_person` 只算一次）。**(Q3a)「不同套」**：A 前後段改 `per_unit`、`frequency=1`（守恆精確，偏離 ADR-058 第 3 點字面，要 LB 同意）／B 照字面、接受差額＋警告／C 不支援。**(Q3b)「併成一次處理」**：選項 A 修不了（Q＝F·N，前後段只做一次是 ADR-058 刻意的物理語意）；只能 B 接受差額（警告 `W_SPLIT_TMU_DELTA`）／C 不可匯出 | Q3a 選 A（問 LB 能不能接受前後段 `per_unit`）；Q3b 由 Howard 定接受差額或不可匯出，MOST 無建議（兩邊都有成本：接受＝匯出總工時與工時表不同；不可匯出＝該物理情境匯不出）。Q3 決定前先擋（D9，覆蓋 ADR-058 第 3 點） | Q3a：LB＋Howard；Q3b：Howard |
| Q4 | 可分重複與非整數 F | 擋匯出／併進 `duration` 不拆 | 擋匯出 `E_SPLIT_FRACTIONAL_FREQUENCY` | Howard |
| Q5 | 不可分 wcub 的列帶 `quantity>1` 時：同一 wcub 的成員 Q 不同行不行；同一 cub 內不同 wcub／Q＝1 的列的 Q 不同行不行（`segment` 退役後） | LB 明示規則 | 先照 ADR-058 字面（同 wcub 同套別 Q 相同，不可分 wcub 視為同一個空套別），MOST 預檢擋「不可分 wcub 內 Q 不一致」；cub 內 Q 混合視為允許，等 LB 確認 | LB |
| Q6 | 可分 wcub（IE 建的、多成員）的成員都沒有 cub：要不要合成 cub | 合成 `group=9000+最小成員 seq_no`／擋匯出要求 IE 先設同一工站 | 合成（與第 4 點「無 cub 照現行合成」一致） | LB 確認 |
| Q7 | 合成 `atomic_group` 編號；LB 的 `atomic_group` 與 `group` 是否各自獨立編號空間 | `9000+seq_no`／IE 最大編號＋1 連號 | `9000+seq_no`＋IE wcub 編號 ≥9000 擋 | LB 確認編號空間；Howard 定 |
| Q8 | LB 新版 `TASK_CSV_COLUMN_DEFS`：`freeze_worker_count` 去留、最終欄序、欄數 | — | MOST 逐字逐序對齊 LB 的定義（現行政策，`emit.py:15-18`），等 LB 給 | LB |
| Q9 | `lb-most-writeback-v2` 的列是否帶 `atomic_split`、`set_kind`、`member_kind`、`frequency`；`once_per_person` 列的 `units` 是什麼（空／每人 1） | — | 請 LB 帶 `member_kind`、`set_kind`、`frequency`；沒有的話 MOST 無法「取 `per_unit` 那列」，只能用「各列取最大」的推算退路（`lb_writeback_service.py:398-402`） | LB |
| Q10 | 既有工時表的 `segment` 值與既有「Q>1 裸列」資料 | MOST 不自動轉成 wcub，只給一次性清單報告，Q>1 裸列由自動包處理 | 如左 | Howard |
| Q11 | 套數 Q 的邊界：Q＝1 的可分 wcub 要不要允許；Q 上限 | — | UI 只在 Q≥2 提供「可分」；Q＝1 當作不可分 | LB |
| Q12 | 上線版次、MOST 與 LB 同版的日期；MOST 是否用旗標同時支援 v1.3 與 v2.0 | — | 旗標切換，LB 新版上線同日切 | Howard |
| Q13 | 重複可分的 motion 可否同時屬於 IE 建的 wcub | ADR-058 第 3 點說三列「放進一個可分 wcub，只有一個套別」 | 不可：一個列只屬一個 wcub，重複可分的 motion 自成合成 wcub，擋 `E_SPLIT_REPEAT_IN_WCUB` | LB 確認 |
| Q14 | **MOST 自訂規則（不是 ADR-058 的）要不要保留**。ADR-058 原文範圍：第 1 點說不可分 wcub 成員 `quantity>1`「LB 不擋」，且只禁止「可分」wcub 內有 machine／General；第 4 點沒交代 F>1 的 machine／General。MOST 目前想加：(a) `E_ATOMIC_PLAIN_QUANTITY_MISMATCH`（不可分 wcub 內成員 Q 不一致就擋）；(b) `machine` 不得進**任何** wcub（含不可分，現行 `E_MACHINE_IN_ATOMIC`）；(c) F>1 的 machine／General 仍擋匯出（現行 `E_MACHINE_QUANTITY`、`E_GENERAL_QUANTITY`；自動包做不到，因為產物是可分 wcub） | 保留（照 MOST 預檢多擋）／放寬到 ADR-058 字面（只擋 LB 會拒收的） | (a) 與 Q5 一起問 LB：LB 若不拒收就放寬為警告；(b)(c) 保留，理由：machine 的 Q>1 與在 wcub 內 v1.3 起已由 MOST 預檢擋（Spec §11；`LB_REPLY_MOST_LB_CSV_V1_3.md` Q8 只確認 machine 不佔人，沒有寫 wcub 規則，所以這是 MOST 側規則），ADR-058 沒說要放開，未放開前維持 | (a)(b) LB 確認 LB 端行為；Howard 定是否多擋 |
| Q15 | ADR-058 第 2 點例子的 `once_per_person` 列 `frequency` 為**空白**，第 7 點寫「`once_per_person` 的 `frequency` 是 1」。兩者字面不同 | 輸出空白／輸出 1（MOST 檢查碼 `E_SPLIT_ONCE_FREQUENCY` 與驗收 fixture 取決於此） | 輸出空白（與 ADR-058 例子逐字相同；MOST 的驗收 fixture 就是該例子），LB 同時接受空白與 1 | LB |
| Q16 | ADR-043 §4「已凍結版本的 LB 匯出不變」（`domains.yaml` `lb-projection` invariants 也寫了）被升版打破：已核准、已退役版本重新匯出，v2.0 的欄與 `quantity`、`atomic_group` 會與 v1.3 不同（X14） | A 升版例外（凍結版本也改出 v2.0，ADR-043 追記例外）／B 凍結版本保留 v1.3 匯出（旗標按版本狀態分流，v1.3 程式碼路徑永久保留，LB 新版不收，等於凍結版本匯不進 LB 新版） | 未定。B 讓兩套路徑長期並存且 LB 新版收不到舊版本；A 打破 ADR-043 的承諾但只影響「重新匯出」。MOST 傾向 A，需 Howard 明說 | Howard |
| Q17 | SIMO 主列標「重複可分」（f 節第 1 點）：SIMO 從屬列不輸出，主列展開三列後，同時動作的語意不明 | 擋（`E_SPLIT_REPEAT_IN_SIMO`）／允許並只展開主列 | 擋；SIMO 從屬列的自動包與重複可分本來就不做 | Howard |

## 衝突清單

| # | 衝突 | 出處 | 處理 |
|---|---|---|---|
| X1 | `source_wi_row_id` 檔內唯一 | ADR-044 決策 1、Spec §2/§6、`report.py:27` | 取代；修 `report.py`（Q1） |
| X2 | `segment`／`qty_scope`／`duration_basis` 保留 | ADR-044 決策 5、`emit.py:41-43` | 取代（D6） |
| X3 | wcub 成員不得 `quantity>1` | `validator.py:189-195`、`logic.ts:44-46`、`store.ts:133-137`、`zh-TW.ts:1939` | 移除 |
| X4 | `frequency`（motion 乘數）與每套次數 f 同時存在 | `worksheet.py:132`、`calculate.py compute_table`（ADR-020） | Q2 |
| X5 | F>1 且 N>1 時，「不同套」與「併成一次處理」兩個模式的前後段都只算一次，匯出總工時比工時表少 `(F−1)(pre+post)`，破壞 TMU 守恆 | ADR-058 第 3 點、ADR-035 D10 守恆 | Q3（Q3a 不同套可用選項 A 修；Q3b 併成一次是 ADR-058 物理語意，Howard 定）；D9 暫行擋 |
| X6 | wcub 沒有實體，無處放套別、Q、可分旗標 | `worksheet.py:211`、`store.ts:11` | D1 |
| X7 | ADR-044 後果「回寫多列處理可簡化」 | ADR-044、`lb_writeback_service.py:352-386` | 不簡化，保留聚合 |
| X8 | `E_REPEAT_*` 與 decompose 已刪，舊邏輯有三個不適用於一般 motion 的假設（G 格 repeat、`manual_override`、`multiplier`；NONLINEAR 判斷鍵已過期） | `312a311:tmu.py`、`calculate.py:293-304` | 重寫，見 c |
| X9 | 投影層是純函式、decompose 需規則集 | `adapter.py` 模組說明 | 在 `export_service` 預算 `RepeatPlan` 再傳入 |
| X10 | 回寫消費端依賴 `qty_scope` | `lb_writeback_service.py:239,395-402` | 隨 LB 回寫 v2 改（Q9） |
| X11 | 可分 wcub 無 cub 時 `E_ATOMIC_CROSS_GROUP` 放行 | `validator.py:201-205` | Q6 |
| X12 | MOST 自訂規則比 ADR-058 嚴：不可分 wcub Q 不一致擋、machine 不得進任何 wcub、F>1 的 machine／General 擋 | ADR-058 第 1、4 點、`validator.py:189-217,296-304` | Q14、Q5 |
| X13 | `once_per_person` 的 `frequency`：第 2 點例子空白，第 7 點「是 1」 | ADR-058 第 2、7 點 | Q15 |
| X14 | 「已凍結版本的 LB 匯出不變」被升版打破 | ADR-043 §4、`domains.yaml` `lb-projection` invariants | Q16 |
| X15 | 三個 part 共用 `seq_no`、`wi_row_id`，`_kahn_number` 的鍵與優先序會互相覆蓋 | `precedence.py:174-196` | 節點鍵 `(wi_row_id, part)`、優先序加 part 次序（f 第 3 點） |
| X16 | D9 暫行守衛偏離 ADR-058 第 3 點（兩模式匯不出） | ADR-058 第 3 點 | Q3 決定後撤銷（D9） |
| X17 | SIMO 主列重複可分的語意未定 | `validator.py:354-359`、`precedence.py:58` | Q17 |

## 上線

- **兩邊須同版**。LB 新版拒收 MOST v1.3 裡 `quantity>1` 又不在 wcub 的列；MOST 新版的檔 LB 舊版也不收（LB 的變更清單推論：舊版不認新欄、`quantity>1` 規則不同）。**版次待 Howard 定**（Q12）。
- **契約版本名建議**：`most-lb-csv-v2.0`（不相容變更、非加法）。`emit.CONTRACT_VERSION`、Spec 標題、匯出報告、`lb_task_csv_columns.json` 同步（Spec §10：標題為唯一權威）。
- **切換方式**：匯出走一個設定值（環境變數，預設 `most-lb-csv-v1.3`），LB 新版上線同日切到 `v2.0`；切換期間 v1.3 的程式碼路徑**不刪**直到切換完成後的清理 PR（避免兩邊時間差造成匯出空窗）。這會讓程式暫時兩套並存，成本記在計畫〈匯出〉。兩份欄位 JSON、freeze test 參數化、Spec 標題與報告版本的對法見 D8。凍結版本（已核准、已退役）切換後要出哪一版，見 Q16。
- **回寫 `lb-most-writeback-v2`**：MOST 目前不依賴回寫來運作（ADR-036 唯讀快照＋只回流 offline），所以回寫消費端的改動可以晚於匯出上線，但**不得靜默錯**：LB 回寫改版後，舊的 MOST 回寫消費者讀到 `units`＝套數卻當件數比，會產生假的「件數不符」。對策：`parse` 遇到 `contract` 版本或缺 `qty_scope` 時，已有「推算退路」標記（`UNITS_SOURCE_INFERRED`）；v2 上線前先讓 `diff` 對 v2 快照回「件數不可比」而不是「不符」。
- 真機驗證：用 LB 新版實跑 `scripts/lb_v13_probe.py` 同型流程（`emit` 產 CSV → LB venv `check`），細節見計畫〈測試與驗收〉。

## 後果與風險

- **範圍大**：資料模型（新表＋API＋存檔／複製／雜湊）、畫面（可分、套別、成員種類、重複可分）、投影（decompose 重建）、驗證、回寫。LB 自己估也是 3 個 L（LB 的 `SPLIT_CHANGE_LIST_2026-12-21.md` 推論值）。
- **IE 認知成本**：「套別、套數、每套次數」是新概念；畫面要用 IE 的話講（上面草案用「套」「每人一次」，不出現 `atomic_split` 等欄名）。
- **工時守恆風險**（Q3）：處理不當會讓匯出的總工時悄悄偏離工時表。D9 先擋。
- **資料風險**：既有工時表 `segment` 值與「Q>1 裸列」。自動包處理後匯出的 `quantity`、`atomic_group` 會跟 v1.3 不同；已核准版本重新匯出結果會變（與 ADR-044 同性質，v1.3→v2.0 本來就是升版）。**這同時打破 ADR-043 §4「已凍結版本的 LB 匯出不變」**（ADR-044 當時只改了 task 數，仍可算「升版」；本次連語意都變），須 Howard 決定升版例外或凍結版本保留 v1.3 匯出（Q16）。
- **同版上線依賴**：任何一邊延期就沒有可用的匯出；旗標切換降低但不消除。
- **回寫誤判風險**：見〈上線〉。
- **LB 欄位定義未定**：Q8、Q9 未答前，`emit.py` 欄序與回寫 payload 欄位無法定稿；LB L1.1（欄位定義）定稿是 MOST 匯出實作的前置。
- **未驗證的估計**：實作計畫的 S／M／L 與人天是讀碼估計，沒有開分支試做；重複格 mixed／noncontiguous／nonlinear 在實際資料上出現的頻率沒有量過（計畫列一個 S 的資料量測項）。
