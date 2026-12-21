# MOST → LB 任務 CSV：v1.3 對齊說明（給 LB 團隊）

**來自：** MOST（Howard）　**日期：** 2026-12-21　**MOST 契約版本：** `most-lb-csv-v1.3`（實作中）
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
- **數量欄不動**：`quantity`、`qty_scope`、`duration_basis` 仍照現行規則（§3），等 LB B112 C 批的 ADR 定案再一起改。
- MOST 在匯出前自己檢查：`task_id` 不重複、前置都在本檔、前置圖無環、`duration ≥ 0`、`quantity ≥ 1`。不符就擋匯出，
  不讓有問題的檔到 LB 才被拒。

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

---

## 4. 逐欄說明（20 欄，順序＝LB `TASK_CSV_COLUMN_DEFS`）

| 欄 | 值 | 怎麼來的 | 空值 |
|---|---|---|---|
| `task_id` | 正整數，1 起連號 | 依前置關係拓撲排序後編號（就緒時 MOST 列序小者優先）；保證每個前置的 id 比自己小 | 必填 |
| `action` | 英文句子 | 該 motion 的英文敘事（MOST 引擎依七格與物件組出，例 `RH: grasp the chassis, reaching ~40 cm. …`）；缺英文時 MOST 擋匯出 | 必填 |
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
| `segment` | 字串 | IE 在 Level System 標的段別；同一 segment 必在同一個 cub | 可空 |
| `qty_scope` | `cyclic` | 見 §3；MOST 不輸出 `auto`；v1.3 起也不再輸出 `setup`（那是工具取放列的） | `quantity = 1` 時空 |
| `duration_basis` | `once` | `quantity > 1` 時恆 `once` | `quantity = 1` 時空 |
| `source_wi_row_id` | UUID | MOST motion 的 id（§2） | 必填 |
| `general_role` | `take_unit`／`scanner`／`transport` | IE 在 Level System 標的 General 角色；只有 General 列有值 | 非 General 空 |
| `role_type` | `human`／`machine` | `machine` ⇔ CM 動作的 X 格（機台製程）≥ 1 秒，**且** IE 明確標「人不用顧」；其餘 `human` | 必填 |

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
5. MOST 匯出前驗證：前置都在本檔、無環、每個前置 id < 自己。

---

## 6. 請 LB 確認或回覆

1. **20 欄**：MOST 改輸出 LB `TASK_CSV_COLUMN_DEFS` 的 20 欄（不含已退役的 4 欄），順序逐字相同。LB 是否同意，或希望 MOST 繼續帶退役欄？
2. **工具**：MOST 不再拆取／用／放、不再輸出工具欄。LB 端是否還有任何地方依賴「同一個 `source_wi_row_id` 有 2–3 列」或 `action_type` 的 `pick`／`put`、`qty_scope` 的 `setup`？
3. **`group`**：MOST 的 `group` 就是 Level System 的 cub（同一 cub 的列一起分站）。`quantity > 1` 沒有 cub 時合成 `9000+列序`。LB 對 `group` 的語意與這個用法是否一致？合成的 9000 段是否會和 LB 自己的編號衝突？
4. **`atomic_group`**：MOST 的 wcub＝同一人連續做完，成員 `quantity ≤ 1`。LB v1.3 是否仍是這個語意與限制？
5. **`predecessors`**：§5 的分層 DAG（同層平行、範圍層有界平行）是否符合 LB 求解器的預期？LB 有沒有額外限制（例：前置數上限、跨 group 的邊）？
6. **數量（B112 C 批）**：C 批定案後，`qty_scope`、`duration_basis` 會移除。屆時 MOST 該怎麼表達 `frequency` 與 slot `repeat_count`（例：直接帶 `frequency`、`repeat_count`、每格 TMU）？請在 ADR 草稿（LB ADR-048）有進度時告知，MOST 再升版。
7. **`general_role`**：LB 現在是否已改讀 `general_role` 欄？若是，MOST 的「`action` 文字必須和角色相容」（take_unit 不得含 transport／scan 等）檢查可以降為警告。
8. **`role_type=machine`**：仍沿用 LB ADR-023 D9（machine 佔站不佔人、`unattended_machine_policy`）？
9. **`station_name`**：MOST 帶的是 WI 作業名稱，不是站別。LB 是否只當顯示用、不拿來綁站？
10. **文件**：LB `docs/TASK_CSV_AUTHORING_GUIDE.md` 與其範例檔還在用舊欄名 `p2` 與舊欄位順序，請更新為 v1.3 的 20 欄。

---

## 7. 變更紀錄

| 版本 | 日期 | 內容 |
|---|---|---|
| `most-lb-csv-v1.2` | 2026-12-17 | 表頭逐字對齊 LB `TASK_CSV_COLUMN_DEFS`（24 欄）；`p2` 改名 `freeze_worker_count` |
| `most-lb-csv-v1.3` | 2026-12-21（實作中） | 20 欄（拿掉退役的 4 欄）；不再拆工具動作；匯出前檢查前置圖 |
