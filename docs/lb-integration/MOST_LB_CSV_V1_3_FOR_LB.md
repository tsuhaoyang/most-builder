# MOST → LB 任務 CSV：v1.3 對齊說明（給 LB 團隊）

**來自：** MOST（Howard）　**日期：** 2026-12-21　**MOST 契約版本：** `most-lb-csv-v1.3`（已實作於分支 `feat/adr-044-lb-csv-v1-3`，待合併）
**對照的 LB 版本：** v1.3.0 上傳契約（LB commit `f19eb0e5`；`1b68aecc`〈上傳契約 MOST 節〉）

本文件說明 MOST 匯出的 CSV 每一欄是怎麼來的、代表什麼，以及要請 LB 確認的地方。MOST 端的完整規格在
[MOST_LB_DATA_CONTRACT_SPEC.md](MOST_LB_DATA_CONTRACT_SPEC.md)；本文件只寫 LB 需要知道的部分，可以單獨讀。

---

## 1. 現況與這次的改變

**已確認（2026-12-21 實跑）**：MOST 現行匯出（v1.2，24 欄）丟進 LB v1.3.0 的 `CSVService.process_uploaded_file`，
99 列全部收下；只有一則 WARN：`ignored retired column(s) adjustable, tool_id, tool_action, divisible`。
LB v1.3.0〈MOST 需要改什麼〉的三點，MOST 現況已符合：
1. `task_id`、`predecessors` 一律半形整數；`predecessors` 多值時整格加引號（`"1,2"`），無前置留空。
2. `duration`、`group`、`atomic_group`、`quantity` 一律半形整數；`duration ≥ 0`、`quantity ≥ 1`；`duration_robot_ms` MOST 不輸出。
3. MOST 不呼叫 LB 上傳、也不解析 LB 的錯誤訊息，行號格式的改變對 MOST 沒有影響。

**這次 MOST 要改的（Howard 2026-12-21 決定）**：
- **不再輸出 LB 已退役的 4 欄**：`adjustable`、`tool_id`、`tool_action`、`divisible`（LB B112 B-4／B-5、B113-3）。
  輸出改為 LB `TASK_CSV_COLUMN_DEFS` 的 20 欄，名稱與順序逐字相同。
- **不再拆工具動作**：以前「拿工具做事」的一個 motion 會拆成取（acquire）、用（use）、放（release）2–3 個 task；
  改為和一般 motion 一樣，**一個 motion 一列**。這和 LB B112 C 批的方向「一個 MOST motion＝一個 LB 任務」一致。
- **數量欄的基本規則不動**：`quantity`、`qty_scope`、`duration_basis` 仍照現行規則（§3），等 LB B112 C 批的 ADR 定案再一起改。
  **只改一處**（Howard 2026-12-21 裁決，LB 回覆 §7 第 1 點）：cub 內有不同數量時，MOST 改寫 `duration_basis` 與 `segment`（§3 末）。
- MOST 在匯出前自己檢查：`task_id` 不重複、前置都在本檔、前置圖無環、`duration ≥ 0`、`quantity ≥ 1`；
  另加 LB 回覆 §8 建議的檢查（§4 末）。不符就擋匯出，不讓有問題的檔到 LB 才被拒。

---

## 2. 粒度：一列是什麼

- **一列 ＝ 一個 MOST motion**（一條 GM／CM 七格 cycle，MOST 工時的最小單位）。一句 WI（作業描述）底下通常有多個 motion，
  所以一句 WI 會變成 LB 的多列；同一句 WI 的列 `station_name` 相同（§4）。
- **例外**：
  - SIMO 從屬的 motion（和另一隻手同時做、時間已算在主 motion）**不輸出**。
  - Level System 標 `nb`（不可同站）的關係 **不輸出**（LB 沒有對應欄）。
- `source_wi_row_id` 是 MOST 那一列 motion 的 UUID，**一個 motion 只會有一列**（v1.3 起；v1.2 工具拆列時同一個 id 會出現 2–3 列）。
  LB 回寫結果給 MOST 時用它對回。

---

## 3. 數量（`quantity`／`qty_scope`／`duration_basis`）

MOST 有兩種「重複」：
- **`frequency`**（整個 motion 做 N 次：每次都伸手、拿、放、回）。
- **slot 的 `repeat_count`**（手不放，同一個動作連做 N 次，例：拿一次電批鎖 8 顆）。

| MOST motion | 輸出 |
|---|---|
| `frequency = 1` | `quantity=1`、`qty_scope`／`duration_basis` 空；slot 的 repeat 已算進 `duration` |
| `frequency` 是整數 F > 1 | `quantity=F`、`qty_scope=cyclic`、`duration_basis=once`、`duration`＝做一次的時間（含 repeat） |
| `frequency` 不是整數 | `quantity=1`，`duration`＝總時間（`round(TMU × F × 36)`），報告記 `W_FRACTIONAL_FREQUENCY_BAKED` |

- `duration` 單位 ms：`round_half_up(TMU × 36)`（1 TMU = 36 ms）。
- v1.2 以前，拿工具的 motion 若有 repeat，會把 repeat 拆成 use 列的 `quantity=N`；**v1.3 起不再這樣**，
  repeat 一律算進 `duration`、`quantity=1`（和一般 motion 相同）。

### cub 內有不同數量時（Howard 2026-12-21 裁決；LB 回覆 §7 第 1 點）

LB 求解時規定：同一個 `(group, segment)` 的 `quantity` 必須相同；整個 `group` 的 `duration_basis` 必須一致（空白和 `once` 算不同值）。
MOST 的 cub 常同時有 `frequency=1` 和 `frequency>1` 的 motion，所以 MOST 輸出前改寫：

- **`duration_basis`**：cub 內只要有一列 `quantity > 1`，**整個 cub 的所有列**（包含 `quantity = 1` 的）都填 `once`。`quantity = 1` 的列 `qty_scope` 仍空，工時不受影響。
- **`segment`**：同一個 `(group, segment)` 內 `quantity` 不只一種時，**該組每一列**（包含 `quantity = 1` 的）改成 `(IE 標的 segment + '-' 若有) + 'q' + quantity`，
  例：沒標 segment → `q1`、`q8`；IE 標 `dimm` → `dimm-q1`、`dimm-q8`。同一組內數量都相同就不動。
- 每個被這樣分開的 cub，MOST 報告記一筆警告 `W_SEGMENT_SPLIT_BY_QUANTITY`（列出 group、數量、task_id）。
- 取捨：不同 `segment` 的 Q>1 列在 LB 是各自分配件數（LB 回覆 Q3 第 2 點）；MOST 不替 IE 判斷哪些列「該同一批人做」，所以照數量分。IE 想自己控制就在 Level System 明標 `segment`。

---

## 4. 逐欄說明（20 欄，順序＝LB `TASK_CSV_COLUMN_DEFS`）

| 欄 | 值 | 怎麼來的 | 空值 |
|---|---|---|---|
| `task_id` | 正整數，1 起連號 | 依前置關係拓撲排序後編號（就緒時 MOST 列序小者優先）；保證每個前置的 id 比自己小 | 必填 |
| `action` | 英文句子 | 該 motion 的英文敘事（MOST 引擎依七格與物件組出，例 `RH: grasp the chassis, reaching ~40 cm. …`）；缺英文時 MOST 擋匯出。**General 列例外：`action` ＝ 依 `general_role` 的固定前綴（`take_unit`→`Take the unit from the cart: `、`scanner`→`Scan: `、`transport`→`Transfer to the next station: `）＋上述敘事**，讓你們的字典能分到正確類別 | 必填 |
| `part_id` | 字串 | motion 的「料號／關鍵零件」欄；General 列固定 `General` | 可空 |
| `group` | 整數 | Level System 的 `cubN` 群組 → `N`（例 `cub30` → `30`）；`quantity > 1` 但沒有 cub 時，MOST 合成 `9000 + 列序`（報告 `W_AUTO_GROUP_FOR_LOT`） | `quantity = 1` 且沒有 cub 時空 |
| `atomic_group` | 整數 | Level System 的 `wcubN`（同一人連做）→ `N`；成員 `quantity` 必須 ≤ 1、不能跨多個 cub、`offline` 一致 | 可空 |
| `duration` | 非負整數 ms | 見 §3 | 必填 |
| `predecessors` | `"1,2"` | Level System 的分層 DAG，見 §5 | 無前置空 |
| `station_name` | 字串 | 該 motion 所屬 WI 的作業名稱（MOST 原樣帶出，**不是**站別指定；LB 不綁定） | 可空 |
| `action_type` | 短英文碼 | 優先序：General 列依角色（`take`／`scan`／`transport`）；IE 在 Level System 選的動作標籤（例 `remove`、`test`）；由 MOST 動作碼推導（例 `place`、`press`）；都沒有 → `op`。**v1.3 起不再有 `pick`／`put`**（那是工具取放列的） | 必填 |
| `complexity_level` | — | 恆空 | 空 |
| `fixed_station` | 正整數（1 起） | IE 在 Level System 釘的站號 | 可空 |
| `offline_flag` | 0／1 | IE 在 Level System 標的線外作業；同一 cub、同一 wcub 內一致 | 必填 |
| `freeze_worker_count` | — | 恆空（人數交給 LB solver） | 空 |
| `quantity` | 正整數 | 見 §3 | 必填（預設 1） |
| `segment` | 字串 | IE 在 Level System 標的段別；同一 segment 必在同一個 cub。cub 內同一段有不同 `quantity` 時改寫成 `…q{數量}`（§3 末） | 可空 |
| `qty_scope` | `cyclic` | 見 §3；MOST 不輸出 `auto`；v1.3 起也不再輸出 `setup`（那是工具取放列的） | `quantity = 1` 時空 |
| `duration_basis` | `once` | `quantity > 1` 時恆 `once`；cub 內有 `quantity > 1` 的列時，該 cub 所有列（含 `quantity = 1`）都是 `once`（§3 末） | cub 內全是 `quantity = 1`、或沒有 cub 時空 |
| `source_wi_row_id` | UUID | MOST motion 的 id（§2） | 必填 |
| `general_role` | `take_unit`／`scanner`／`transport` | IE 在 Level System 標的 General 角色；只有 General 列有值。LB 不讀這欄（LB 回覆 Q7），MOST 匯出前用 LB 的 General 動作字典對「前綴＋narrative」算一次，`action`（空白時 `action_type`）的分類必須對應這個角色：`take_unit`→首站一次、`scanner`→進站、`transport`→出站 | 非 General 空 |
| `role_type` | `human`／`machine` | `machine` ⇔ CM 動作的 X 格（機台製程）≥ 1 秒，**且** IE 明確標「人不用顧」；其餘 `human` | 必填 |

### 匯出前檢查（新增；LB 回覆 §8）

這些在 LB 是「上傳不擋、Optimize 才失敗」或「上傳整份 400」，MOST 改在匯出前擋（錯誤碼為 MOST 內部碼，擋下就不產 CSV）：

| 檢查 | MOST 錯誤碼 |
|---|---|
| `task_id` 不重複、前置都在本檔、前置 id 小於自己、前置圖無環、`duration ≥ 0`、`quantity ≥ 1` | `E_TASK_GRAPH_INVALID` |
| `role_type=machine` 的列 `quantity = 1` | `E_MACHINE_QUANTITY` |
| `role_type=machine` 的列不在 `atomic_group`（wcub）裡 | `E_MACHINE_IN_ATOMIC` |
| wcub 成員 `quantity ≤ 1`（B397 定案前保留，LB 回覆 Q4） | `E_ATOMIC_QUANTITY` |
| `offline_flag = 1` 的列不填 `fixed_station` | `E_OFFLINE_PINNED` |
| 同一個 cub 的成員 `fixed_station` 相同（只釘一個成員不算衝突） | `E_GROUP_PINNED_CONFLICT` |
| cub 編號 < 9000（不和合成的 `9000 + 列序` 撞號） | `E_GROUP_ID_RESERVED` |
| General 列的 `action`（空白時 `action_type`）用 LB 字典分類，結果等於 `general_role` | `E_GENERAL_ROLE_ACTION_MISMATCH`（`params` 帶命中的片語 `matched_phrase` 與 LB 會歸入的類別 `classified_as`） |
| General 列 `quantity = 1`（LB 回覆 §7 第 8 點，否則上傳整份 400） | `E_GENERAL_QUANTITY` |
| General 列 `role_type = human`（同上） | `E_GENERAL_MACHINE` |
| 同一 `(group, segment)` 只有一種 `quantity`、同一 `group` 只有一種 `duration_basis`（輸出面重驗，改寫後仍混＝合成 segment 與 IE 的 segment 同名） | `E_TASK_GRAPH_INVALID`（`reason=group_mixed_quantity`／`group_mixed_duration_basis`） |
| 匯出後總工時等於工時表（ms 域，容許捨入） | `E_TMU_CONSERVATION` |

LB 回覆 §8 第 1 點（cub 內 quantity／duration_basis 一致）主要由 §3 末的改寫保證；改寫後仍不一致（合成 segment 與 IE 的 segment 同名）才擋（上表第 3 列新增項）。有任何 E 碼就不產 CSV。（2026-12-21，檢查表補三項，依審查建議，Howard 授權）

---

## 5. 前置關係（`predecessors`）怎麼來的

MOST 不自己猜先後，全部由 IE 在 Level System 標的結構決定：

1. **層（level）**：每個 main motion 有一個 level，例 `1`、`2`、`3`，或範圍 `1~2`（可以在第 1 到 2 層之間任意時間做）。
   - 層 k 的每一項 → 層 k+1 的每一項（相鄰整數層全連）。
   - 範圍 `a~b`：跟 a..b 之間的層平行（無邊），b 之後的層以它為前置。
   - 同一層的項之間**無邊**＝可平行。
   - 只連「必要」的邊（傳遞縮減），不會把間接關係重複寫出。
   - 離散跳號 `a/b` MOST 擋匯出（`E_LEVEL_DISCRETE_UNSUPPORTED`）。
2. **群組（sub／cub）內**：成員依 IE 排的順序（`order`）串成一條鏈，相鄰成員連邊。cub 可以巢在 sub 裡，視為鏈中的一段。
   群組整體屬於它 head 所在的層。
3. **General 列無前置、也不當別人的前置。**
4. **offline 的 motion 照常進前置圖。**
5. MOST 匯出前驗證：前置都在本檔、無環、每個前置 id < 自己（`E_TASK_GRAPH_INVALID`）。

---

## 6. 請 LB 確認或回覆

> LB 已於 2026-12-21 逐題回覆，結論見 §7。以下為當時提出的原題。

1. **20 欄**：MOST 改輸出 LB `TASK_CSV_COLUMN_DEFS` 的 20 欄（不含已退役的 4 欄），順序逐字相同。LB 是否同意，或希望 MOST 繼續帶退役欄？
2. **工具**：MOST 不再拆取／用／放、不再輸出工具欄。LB 端是否還有任何地方依賴「同一個 `source_wi_row_id` 有 2–3 列」或 `action_type` 的 `pick`／`put`、`qty_scope` 的 `setup`？
3. **`group`**：MOST 的 `group` 就是 Level System 的 cub（同一 cub 的列一起分站）。`quantity > 1` 沒有 cub 時合成 `9000+列序`。LB 對 `group` 的語意與這個用法是否一致？合成的 9000 段是否會和 LB 自己的編號衝突？
4. **`atomic_group`**：MOST 的 wcub＝同一人連續做完，成員 `quantity ≤ 1`。LB v1.3 是否仍是這個語意與限制？
5. **`predecessors`**：§5 的分層 DAG（同層平行、範圍層有界平行）是否符合 LB 求解器的預期？LB 有沒有額外限制（例：前置數上限、跨 group 的邊）？
6. **數量（B112 C 批）**：C 批定案後，`qty_scope`、`duration_basis` 會移除。屆時 MOST 該怎麼表達 `frequency` 與 slot `repeat_count`（例：直接帶 `frequency`、`repeat_count`、每格 TMU）？請在 ADR 草稿有進度時告知，MOST 再升版（LB 回覆：「ADR-048」這個編號已被〈驗收先行〉佔用，草稿落地時要重新編號，見 §7）。
7. **`general_role`**：LB 現在是否已改讀 `general_role` 欄？若是，MOST 的「`action` 文字必須和角色相容」（take_unit 不得含 transport／scan 等）檢查可以降為警告。
8. **`role_type=machine`**：仍沿用 LB ADR-023 D9（machine 佔站不佔人、`unattended_machine_policy`）？
9. **`station_name`**：MOST 帶的是 WI 作業名稱，不是站別。LB 是否只當顯示用、不拿來綁站？
10. **文件**：LB `docs/TASK_CSV_AUTHORING_GUIDE.md` 與其範例檔還在用舊欄名 `p2` 與舊欄位順序，請更新為 v1.3 的 20 欄。

---

## 7. LB 回覆摘要

LB 已逐題回覆：`/home/howard/workspace/lb-solver-review/most-handoff/LB_REPLY_MOST_LB_CSV_V1_3.md`（對照 LB `1b68aecc`，2026-12-21）。結論如下，MOST 的對應做法在括號內：

| # | 題目 | LB 結論 | MOST 做法 |
|---|---|---|---|
| 1 | 20 欄 | 同意，不必帶退役欄 | 輸出 20 欄，表頭複本重抄自 LB master `354ab287` |
| 2 | 工具不拆 | LB 沒有任何地方依賴同 id 多列、`pick`／`put`、`setup` | 一個 motion 一列 |
| 3 | `group`／9000 合成段 | 語意一致；LB 不自己產生 `group` 編號，不會撞號。唯一可能撞的是 MOST 自己（cub ≥ 9000） | 新增 `E_GROUP_ID_RESERVED`。cub 內混 Q 會在求解時被拒 → 見 §3 末的改寫 |
| 4 | `atomic_group` | v1.3：成員 `quantity ≤ 1`（求解才擋）。v1.4（B397）放寬，**細節待定**；LB 建議 v1.3 期間保留這條檢查 | 保留 `E_ATOMIC_QUANTITY`（**wcub Q≤1 保留**） |
| 5 | 分層前置圖 | 符合；沒有前置數上限，不禁止跨 group 的邊，不要求傳遞縮減 | 不變 |
| 6 | 數量欄（C 批） | **未定**：草稿（2026-11-22，在 LB repo 外）不是裁決；LB **「ADR-048」編號已被〈驗收先行〉佔用**，草稿落地時要重新編號；C 批未排進 v1.4.0 | C 批前維持現行規則（`quantity`／`qty_scope`／`duration_basis`）。等 LB 定案再升版。**C 批未定、ADR-048 編號已被佔用** |
| 7 | `general_role` | LB **不讀** `general_role`，靠 `action` 文字比對字典分類（ADR-051 D1／D2／D9）；MOST 的相容檢查不可降為警告，應改用 LB 字典 | `E_GENERAL_ROLE_ACTION_MISMATCH` 改為模擬 LB 字典分類（§4 末） |
| 8 | `role_type=machine` | 仍照 ADR-023 D9；求解時 machine 不得 `quantity>1`、不得在 `atomic_group` | 新增 `E_MACHINE_QUANTITY`、`E_MACHINE_IN_ATOMIC` |
| 9 | `station_name` | 只保存與顯示，不綁站 | 不變 |
| 10 | 文件 | 列出 LB 過時的文件與範例檔（LB 另行修正） | 無 |

LB 回覆 §7 的其他提醒：`fixed_station` 只在求解請求把每條線的站數定死時才生效（IE 要知道）；`offline` 列填 `fixed_station` 上傳警告、求解拒絕（→ `E_OFFLINE_PINNED`）；
`duration` 依 LB 部署的 `CSV_INPUT_TIME_UNIT` 解讀，預設 `ms`（MOST 可先讀 `GET /api/v3/health` 的 `csv_input_time_unit`）。MOST 的 `duration` 一律是 ms，不在 CSV 上傳單位；匯出報告固定欄 `duration_unit: "ms"` 寫明，LB 部署須是 ms，設成 `sec` 會被乘 1000；
有列填 `fixed_station` 時報告記 `W_FIXED_STATION_NEEDS_FIXED_COUNT`（提醒 IE：求解要把每線站數定死才生效，站號不得超過站數）、同一個 cub 釘不同站擋匯出（`E_GROUP_PINNED_CONFLICT`）；
General 回寫只對應每類第一個來源列（LB 已知偏差 B166；MOST 目前不用回寫，Howard 2026-12-18）。**B397**（wcub 允許 `quantity > 1`）仍在架構設計，待定。

**仍待 Howard／LB 決定**（LB 回覆 §9）：C 批草稿是否成立、新 ADR 編號、排進哪一版；草稿 D-3（`atomic_group` 與 Q>1 互斥）和 B397（允許 Q>1）方向相反；草稿 D-8（MOST 拒收非整數 `frequency`）和 MOST 現行做法（乘進工時並警告）不同；B397「成員 Q 不同時怎麼辦」。

---

## 8. 變更紀錄

| 版本 | 日期 | 內容 |
|---|---|---|
| `most-lb-csv-v1.2` | 2026-12-17 | 表頭逐字對齊 LB `TASK_CSV_COLUMN_DEFS`（24 欄）；`p2` 改名 `freeze_worker_count` |
| `most-lb-csv-v1.3` | 2026-12-21 | 20 欄（拿掉退役的 4 欄）；不再拆工具動作；匯出前檢查前置圖與數值；LB 回覆 §8 的檢查（machine、wcub、offline 釘站、cub 編號、General 字典）；cub 內混數量改寫 `duration_basis` 與 `segment` |
