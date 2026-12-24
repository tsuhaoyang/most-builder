# MOST ↔ Line Balance 資料契約 Spec（`most-lb-csv-v1.3`）

> **文件類型**：整合資料契約（Data Contract Spec）——**MOST→LB 整合的最高原則**。
> **版本**：v1.3（2026-12-21，[ADR-044](../decisions/ADR-044-lb-csv-v1-3-no-tool-split.md)：一個 motion 一列、拿掉 LB 已退役的 `adjustable`／`tool_id`／`tool_action`／`divisible`，剩 20 欄；cub 內混數量的寫法與匯出前檢查見 §3.4、§6、§8.1。2026-12-21，v1.2 → v1.3，依審查建議，Howard 授權）；v1.2（2026-12-17；v1.0 → v1.1：新增第 24 欄 `general_role`，見 §5.7／§6／§10；v1.1 → v1.2：表頭逐字逐序對齊 LB 的上傳格式，`p2` 更名為 `freeze_worker_count`、`general_role` 與 `role_type` 對調位置，值不變，見 §6／§10／[ADR-035](../decisions/ADR-035-lb-projection-layer-and-motion-decomposition.md) 追記，2026-12-17，依審查建議，Howard 授權）
> **修訂（2026-09-12，WP6 裁決）**：`action_type` 的來源改為「IE 選填標籤優先、附錄 A 推導為 fallback」（~~§4.4／~~§6／附錄 A）；`lb_tags` 新增 `action_type`。契約版本不變。
> **修訂（2026-09-12，WP3 裁決；~~已由 ADR-044 移除~~，2026-12-21，分桶與工具拆列，依審查建議，Howard 授權）**：§3.2／§3.3 新增「分桶」規則（use 段部分格 repeat 合法、須連續）、新碼 `E_REPEAT_NONCONTIGUOUS`；§4.3 修正 2 列 Pattern B 在 N>1 時 slot 6 的歸屬。契約版本不變（語意精確化，不改欄位）。
> **狀態**：✅ 依 2026-09-11 User 裁決撰寫；由 [ADR-035](../decisions/ADR-035-lb-projection-layer-and-motion-decomposition.md) 鎖定邊界。
> **權威順序**（衝突時）：本 Spec ＞ ADR-035 ＞ `MOST_LB_CONTRACT.md`（討論紀錄）＞ 既有 export／compiler 程式碼。
> 與 LB 端的關係：LB 的輸入契約 `TASK_CSV_INPUT_CONTRACT.md`（LB 程式碼為準）定義 **LB 讀什麼**；本 Spec 定義 **MOST 產什麼**。兩者不得矛盾；LB 端修正（Phase 2）以本 Spec §11 的保留欄位為對接面。
> **黃金 fixture**：[`fixtures/server_node_worksheet.json`](fixtures/server_node_worksheet.json) → [`fixtures/server_node_tasks.expected.csv`](fixtures/server_node_tasks.expected.csv)（v1.3：24 列，一個 motion 一列；v1.2 為 34 列，已實跑 LB reader／validators／merge detector 通過）。實作必須逐格重現。

---

## 0. 一句話

**MOST 給「工序關聯＋屬性＋單次工時」，LB 做「站／worker／排程／並行／合併」的決定。**
投影層（`lb_projection`）是確定性翻譯：同一份 worksheet ＋ 同一 rule-set → 逐位元相同的 CSV。**不猜、不塌縮、不算 LB 的事。**

---

## 1. 名詞

| 名詞 | 定義 | 落點 |
|---|---|---|
| **WI** | 一句作業描述，底下多個 motion | `wi_rows.sub_activity`（worksheet 情境的 WI 分組）；motion_module（範本情境） |
| **motion** | 一條七格 GM／CM cycle；TMU 最小粒度 | `wi_rows` ⟷ `most_cycles`（1:1） |
| **task** | LB 的一列 | 投影輸出 |
| ~~**episode**~~ | ~~一個工具的 acquire → use… → release 區間~~ 已由 ADR-044 移除（2026-12-21，工具生命週期，依審查建議，Howard 授權） | — |
| **lot** | LB 的 quantity>1 批量（`units[s,w]` 分攤） | 投影輸出 `quantity/qty_scope/segment/duration_basis` |
| **layer** | Level System 主序 level 值形成的執行層 | `level_entries.level` |
| **chain** | 一個 sub／cub 群組內依 `order` 形成的執行序列；standalone motion 自成一 chain | `level_entries.countersignature/order_in_group` |
| ~~**tool-held motion**~~ | ~~`wi_rows.tool_vocab_id` 指向 `kind='tool'` 詞彙、或 `object_vocab_id` 為 `kind='tool'` 的 motion~~ 已由 ADR-044 移除：拿工具的 motion 和一般 motion 投影相同（2026-12-21，工具生命週期，依審查建議，Howard 授權） | — |

---

## 2. 粒度：motion → task

**一個 motion 一列**（ADR-044，2026-12-21，一個 motion 一列，依審查建議，Howard 授權）。`source_wi_row_id` 在檔內唯一。

| 情況 | 產出 | 依據 |
|---|---|---|
| 一般 motion（含拿工具的 motion） | **1 列** | D1、ADR-044 |
| `is_general=true` | **1 列**，不帶 cub／wcub、`part_id=General`、`general_role` 明填、無邊 | §5.7 |
| SIMO 從屬列（`simo_group_id` 非空） | **0 列**（時間已在主列；LB 尚無 SIMO 欄） | ~~過渡方案 D15~~ **定案（LB ADR-023 D10 暫緩）** |

~~tool-held motion 依 §3.3 分桶拆 2–3 列（acquire／use／release）；Pattern A 的取、用、放各 1 列。~~ **已由 ADR-044 移除**：LB 在 2026-11-22～24（B112 B-4／B-5、B113-3）移除了工具閉包、合併與拆分，`tool_id`、`tool_action`、`adjustable`、`divisible` 退役；MOST 不再拆工具動作。拿工具的 motion 的整段時間（含 slot `repeat_count`）算進同一列的 `duration`。

SIMO 從屬列不輸出，所以 `task` 數 ＝ 非 SIMO 的 motion 數。

---

## 3. 兩個乘數

### 3.1 定義（引擎為準）

| 乘數 | 位置 | 引擎行為 | 物理語意 |
|---|---|---|---|
| `frequency` | `wi_rows.frequency`（Numeric，>0，可為分數） | `compute_table`：`eff_tmu = total_tmu × freq`（`most_engine/calculate.py:319`） | **整個 motion** 重複 N 次（每次都伸手、抓、放、回） |
| `repeat_count` | `slot_inputs.{g2,p5,m3,x4,i5}.repeat_count`（1..99） | `_repeat`（`calculate.py:50`）：G/P/X/I 整格 ×N；M 僅乘動詞分量再 max；**A/B 禁止**（`_no_repeat`） | **手不放、動作重複 N 次**（拿一次電批鎖 8 顆） |

~~MiniMOST V2 的「A/B 不准 repeat」本身就是 LB 的 setup/cyclic 分界：伸手／身體動作每個 episode 一次，可重複的格才是 cyclic。~~ 已由 ADR-044 移除（2026-12-21，工具拆列，依審查建議，Howard 授權）：`repeat_count` 不再拆列，一律算進 `duration`，只有 `frequency` 變成 `quantity`。

### 3.2 投影矩陣（唯一權威）

每個 motion 都是 1 列（ADR-044；2026-12-21，刪除工具列，依審查建議，Howard 授權）：

| `frequency` | slot `repeat_count` | 產出 | 註 |
|---|---|---|---|
| 1 | 任意 | Q=1，`qty_scope`／`duration_basis` 空；repeat 已燙進 `duration`（`round(total_tmu × 36)`） | fixture WI-O（I×12）、WI-I（電動起子 M/X/I×8，6 840 ms） |
| 整數 F>1 | 任意 | `quantity=F`、`qty_scope=cyclic`、`duration_basis=once`、`duration`＝單次（含 repeat）；需 group（§6 `group`） | fixture WI-G/H（DIMM ×8） |
| 非整數 | 任意 | Q=1，`duration = round(total_tmu × F × 36)` | `W_FRACTIONAL_FREQUENCY_BAKED` |

~~tool-held 列（Pattern B 3／2 列、F>1 全 cyclic、`E_TOOL_FREQ_AND_REPEAT`、`E_TOOL_FRACTIONAL_FREQUENCY`、`E_TOOL_ACQUIRE_REPEAT`、`E_REPEAT_MIXED`、`E_REPEAT_NONCONTIGUOUS`、`E_REPEAT_NONLINEAR`、`W_TOOL_FREQ_ALL_CYCLIC`）~~ 已由 ADR-044 移除，原因同 §2：拿工具的 motion 與一般 motion 相同。

### 3.3 單次工時的取得

~~分桶規則（`setup_pre`／`use_once`／`setup_post`、`E_TMU_DECOMPOSITION`）~~ 已由 ADR-044 移除（2026-12-21，TMU 分解，依審查建議，Howard 授權）：沒有拆列就沒有分桶。`duration` 只用 `most_cycles.total_tmu`（引擎算好，含 slot repeat）：`round_half_up(tmu × 36)` ms；投影層不做 TMU 算術。TMU 守恆改在匯出前驗證（§7.1）。

### 3.4 cub 內混數量的寫法（LB 回覆 §7 第 1 點；Howard 2026-12-21 裁決）

LB 在求解（以及存版本）時規定：**同一個 `(group, segment)` 的 `quantity` 必須相同；整個 `group` 的 `duration_basis` 必須一致**（空白與 `once` 算不同值；LB ADR-029 D2／D4）。MOST 的 cub 很容易同時有 `frequency=1` 和 `frequency>1` 的列，所以投影後處理（`quantity.normalize_group_quantities`）：

1. **`duration_basis`**：某 group 有任一列 `quantity>1` → 該 group **所有列**（含 Q=1）填 `duration_basis=once`。Q=1 的列 `qty_scope` 仍空，不影響工時。
2. **`segment`**：同一個 `(group, segment)`（IE 沒標 segment 視為空字串）內 `quantity` 不只一種 → 該組**每一列**（含 Q=1）改寫 `segment`：`(IE segment + '-' 若有) + 'q{Q}'`，例 `dimm-q8`、`q1`、`q3`。同一組內 Q 都相同則不動。
3. 每個被分 segment 的 group 在報告記一筆 `W_SEGMENT_SPLIT_BY_QUANTITY`（`params`：`group`、`quantities`、`task_ids`、`wi_row_ids`）。
4. `E_SEGMENT_CROSS_GROUP` 只看 IE 原標的 segment；MOST 合成的 `q{Q}` 各 group 自成一組，不算跨 group。

沒有 group 的列（Q=1 且無 cub）不動；Q>1 必有 group（合成 `9000+seq_no`，§6）。

---

## 4. ~~工具生命週期狀態機（ToolLifecycleResolver）~~ 已由 ADR-044 移除

2026-12-21，工具生命週期，依審查建議，Howard 授權：原 §4（IMPLICIT_ACQUIRE／ACQUIRE／USE／RELEASE 事件、`held` 集合、chain 結束檢查、Pattern B 的 release 落點、`tool_id`／`tool_action`／`adjustable` 欄位規則，以及 `E_TOOL_NOT_RELEASED`、`E_TOOL_CROSS_CHAIN`、`E_TOOL_TWO_TOOLS`、取放等長）整節刪除。

原因：LB 在 2026-11-22～24（LB B112 B-4／B-5、B113-3）已移除工具閉包、合併與拆分，這些規則保護的 LB 功能不存在了；2026-12-21 驗收時，v3 工時表被 9 個工具錯誤（`E_TOOL_CROSS_CHAIN` 6、`E_TOOL_NOT_RELEASED` 3）擋住。

現在：

- 拿工具的 motion 和一般 motion 一樣 1 列，不看詞彙的 `kind`（工具類別仍保留，用在物件歸區，見 ADR-043 §4；不影響匯出）。
- 跨 motion 的「拿工具 → 用 → 放下」由同一人做，LB 不再保證。需要這個保證的話，IE 自己標 wcub（LB 回覆 §7 第 10 點）。
- 詞彙欄（`object_vocab`／`tool_vocab`）不再進投影層。

---

## 5. 分層 DAG 投影（PrecedenceProjector）

### 5.1 前提
先跑 `most_engine.level.validate()`；任何 R1–R9／格式 issue → `E_LEVEL_INVALID`（帶原 code）。投影層**不重寫** Level 規則。

### 5.2 排除
`is_general=true` 的 motion 與 SIMO 從屬列不進 DAG。

### 5.3 群組與 chain
- 群組 = `countersignature`（`sub\d+`／`cub\d+`），`parent_countersignature` 為巢狀（僅 sub ⊃ cub）。
- **chain**：群組直接成員依 `order_in_group` 排序；巢狀 cub 視為一個**區塊**，插入位置＝其成員最小 `seq_no` 相對於直接成員 `seq_no` 的位置（worksheet 列序＝執行序，T3 同一 tie-break）。區塊內依 `order` 排序。
- standalone main motion 自成 chain。
- chain 內相鄰項連邊（ADR-044 起一個 motion 一列，項的 **source**／**sink** 就是 chain 的第一個／最後一個 motion）。

### 5.4 層範圍
- **頂層項**（standalone main，或無 parent 的群組）：由其 head 的 `level` 解析為集合 S：`k` → {k}；`a~b` → {a..b}。`lo=min(S)`、`hi=max(S)`。
- 群組成員與巢狀 cub 區塊**繼承所屬頂層項的 [lo,hi]**（巢狀 cub head 自帶的 level 只用於 R1 合法性，不另成層）。
- `a/b`（離散跳號）→ `E_LEVEL_DISCRETE_UNSUPPORTED`（User 裁決不設計，D8）。

### 5.5 層間邊
定義偏序 `Y ≺ X ⟺ hi_Y < lo_X`（頂層項之間）。取其**傳遞縮減**（transitive reduction）為層間邊；每條層間邊由 **Y 的 sink** 連到 **X 的 source**。
- 整數 level：第 k 層所有項 → 第 k+1 層所有項的 source ✅（D8）。
- `1~2`：與第 1、2 層無邊（平行），第 3 層以它為前置 ✅（有界平行）。
- 同一層的頂層項之間無邊 ＝ LB P1 平行。

### 5.6 offline
`offline=true` 的 motion 照常進 DAG（LB 橋接）。

### 5.7 general
無邊；`part_id=General`；`general_role` 明填三值之一：`take_unit`（首站站頭一次，例：把機箱上線）／`scanner`（每站站頭，例：掃工單）／`transport`（每站站尾，例：推到下一站）。~~**LB 現況**仍靠 `action` 關鍵字分類（`general_task/processor.py::classify_category`：含 transport/transfer → TRANSPORT；含 scan/scanner → SCANNER；其餘 → TAKE_UNIT），因此 `take_unit` 的 `action` 不得含 transport／transfer／scan；`transport` 必含 transport；`scanner` 必含 scan。LB Phase 2 改讀 `general_role` 欄後，此關鍵字相容規則降為 W。~~ 2026-12-21，General 分類，依審查建議，Howard 授權（LB 回覆 Q7、ADR-051 D1／D2／D9）：LB **不讀** `general_role`（只供參考；填了但和字典結果不同時，LB 只在上傳回應警告，分類照字典），而是把 General 列的 `action`（空白時用 `action_type`）拿去比對字典 `general_action_dictionary.json`，分成三類；比不到任何片語整份上傳 400。MOST 的 narrative_en 是引擎組的句子，幾乎比不到字典，所以 **General 列的 `action` 一律＝依 `general_role` 的固定前綴＋narrative_en**（`take_unit`→`Take the unit from the cart: `、`scanner`→`Scan: `、`transport`→`Transfer to the next station: `；narrative 空白時只剩前綴去掉冒號）。MOST 在匯出前用同一份字典模擬分類加了前綴的 `action`，結果必須等於 `general_role`，否則 `E_GENERAL_ROLE_ACTION_MISMATCH`（前綴不能掩蓋 narrative 內更高優先序的片語，例如 scanner 列的 narrative 含 `on the conveyor` 仍擋）。此為主 context 依 LB 回覆 Q7 建議的決定，可由 Howard 改為請 LB 改讀 `general_role`（ADR-044 實作追記）：

| MOST `general_role` | LB 類別 | 字典現值（`action` 必須命中其中一個片語） |
|---|---|---|
| `take_unit` | `first_station_once`（首站站頭一次） | `from cart`、`from the cart`、`onto conveyor`、`on conveyor`、`onto the conveyor`、`on the conveyor` |
| `transport` | `outbound`（每站站尾） | `transport`、`transporte`、`transported`、`transfer`、`transferred`、`next station`、`next workstation` |
| `scanner` | `inbound`（每站站頭） | `take`、`grab`、`grasp`、`pick up`、`pickup`、`scan`、`scanner`、`release`、`put down` |

比對規則（照該 JSON 的 `_description`）：不分大小寫；文字與片語都以字母數字切詞（其餘字元當分隔）；片語的詞在文字中**連續**出現才算（`put` 不命中 `input`）；同時命中多類時 `first_station_once` ＞ `outbound` ＞ `inbound`。字典以 LB 檔案為準，MOST 的複本 `src/ddm_v2/lb_projection/lb_general_action_dictionary.json`（LB commit `354ab287`）由 `tests/contract/lb/test_general_action_dictionary_copy.py` 在 LB 目錄存在時逐項比對；LB 加詞時重抄複本。上表只是現值的摘要，以 JSON 為準。

> **為什麼要檢查（2026-09-11、2026-12-21 實跑發現）**：fixture v1.0 把「把機箱上線」寫成 `transport chassis onto conveyor`，LB 歸為出站，於是在**每一站站尾**各插一份 2 160 ms（6 站 ＝ 12 960 ms 假負載）。一次性的上線動作是首站一次，只該出現在首站站頭。LB 實跑（`1b68aecc`）：`part_id=General`、`general_role=take_unit`、`action="RH: grasp the chassis reaching ~40 cm"` 上傳成功但被分到進站（每站站頭插一份），`general_role` 不起作用；`action="RH: move the unit to fixture"` 比不到任何片語，整份 400。

### 5.8 nb（不可同站）
LB 無對應欄 → **不匯出**，`W_NB_UNSUPPORTED`（列入 §11 保留）。

### 5.9 編號（T3）
Kahn 拓撲排序，就緒集合以 `seq_no` 最小者優先（~~`(seq_no, part_index)`，part_index：acquire=0、use=1、release=2~~ 已由 ADR-044 移除拆列）。`task_id` 自 1 連號；保證 `pred_id < task_id`。同資料同輸出。

### 5.10 浮動偵測
非 general、無前置、無後繼 → `W_FLOATING_TASK`。

### 5.11 explicit 模式（明確前置圖；ADR-046，2026-12-24，依審查建議，Howard 授權）

工時表的 `precedence_mode='explicit'` 時，前置不再由排（level）推導，§5.1、§5.3–§5.5 不適用；**§5.2、§5.6–§5.10 照舊**。

- **輸入**：每個 motion 的 `preds`（要先做完的 motion，來自 `wi_row_predecessors`）。DAG，多分支，可跨 cub。`cub`＝`countersignature`、`wcub`＝`worker_cub`，編號 1..8999，輸出的 `group`／`atomic_group` 欄照 §6。
- **不跑 level gate**（沒有 `E_LEVEL_INVALID`、`E_LEVEL_DISCRETE_UNSUPPORTED`）、**不建 chain**、**不做傳遞縮減**：使用者拉什麼線，`predecessors` 就是什麼。
- **不輸出的節點被跨過去**：SIMO 從屬列不輸出（§2），General 不帶前置、也不當別人的前置（§5.7）。經過它們的線改接：`A → G → B`（G 是 General 或 SIMO 從屬列）輸出 `A → B`；跨過去後出現的自環去掉。SIMO 配對的主列不落盤，所以不是「重導到主列」而是「跨過去」。
- **被跨過去的列要讓使用者知道**：SIMO 從屬列或 General 列若有進線或出線，報 `W_PRECEDENCE_ON_SKIPPED_ROW`（警告、不擋；`params.wi_row_id`、`reason`＝`simo`／`general`，§8.1）。
- **編號**：§5.9 的 Kahn 不變，`task_id` 保證前置小於自己；資料有環時回 `E_TASK_GRAPH_INVALID`（`reason=cycle`）。`PUT` 已擋環，這是資料被繞過 API 修改時的最後一道。
- **匯出前檢查**（§7、§8.1）全部照跑，其中 `E_ATOMIC_CROSS_GROUP`、`E_GENERAL_IN_GROUP`、`E_TASK_GRAPH_INVALID` 對 explicit 仍有效。
- **報告**：沒有 chain，`H_LOT_RUN_SEGMENT` 提示不產生。
- level 模式與 explicit 模式對**同一份資料**的匯出必須逐位元相同（轉換前的投影邊就是轉換後存的線）；黃金 fixture 兩種模式都釘住。

---

## 6. 欄位契約（輸出 20 欄，順序凍結）

**順序**：`task_id, action, part_id, group, atomic_group, duration, predecessors, station_name, action_type, complexity_level, fixed_station, offline_flag, freeze_worker_count, quantity, segment, qty_scope, duration_basis, source_wi_row_id, general_role, role_type`
（**v1.3 起 20 欄全部 = LB `TASK_CSV_COLUMN_DEFS`（LB repo `src/shared/domain/task_csv_columns.py`，LB master commit `354ab287`）的名稱與順序**；MOST 端以 `tests/contract/lb/lb_task_csv_columns.json` 保留一份複本，由 `test_columns_equal_the_lb_upload_format_copy` 比對。LB 改欄時須手動重抄該複本、再升版。~~v1.2 的 24 欄多了 `adjustable`／`tool_id`／`tool_action`／`divisible`~~ 這 4 欄 LB 已退役（v1.3.0 讀到只記一則 WARN、直接忽略；LB B112 B-4／B-5、B113-3），MOST 不再輸出（2026-12-21，ADR-044 決策 3，依審查建議，Howard 授權）。`eligible_worker_types`、`duration_robot_ms` 是 LB 內部欄，MOST 不送。**整數欄一律以整數文字寫出**（`3`，不是 `3.0`）：`to_row` 對 `task_id`／`group`／`atomic_group`／`duration`／`quantity`／`fixed_station`／`offline_flag`／`freeze_worker_count` 與 `predecessors` 各值嚴格轉換，布林、非整數值、`task_id`／前置 id 小於 1 → 丟 `ValueError`（投影層自己的 bug，不是使用者資料問題）。）

| 欄 | 值域 | MOST 來源／推導 | 空值規則 |
|---|---|---|---|
| `task_id` | 正整數 | §5.9 | 必填 |
| `action` | 英文字串 | `most_cycles.narrative_en`（~~acquire：`pick up {tool name_en}`；release：`put down {tool name_en}`~~ 已由 ADR-044 移除）。General 列的 `action` 同時是 LB 的分類依據，輸出為「角色前綴＋narrative_en」（§5.7） | 缺 `narrative_en` → `E_NARRATIVE_EN_MISSING`（D14：要餵 LB 的列必須先補英文） |
| `part_id` | 字串 | `wi_rows.key_parts`；general → 字面 `General` | 空可 |
| `group` | int | `cub\d+` → 直接取 label 數字（`cub30 → 30`；label 唯一 R8，不會衝突）；Q>1 且無 cub → 合成 `9000+seq_no` ＋ `W_AUTO_GROUP_FOR_LOT`。cub 編號 ≥ 9000 會和合成編號撞號 → `E_GROUP_ID_RESERVED`（LB 不自己產生 `group` 編號，只有 MOST 自己會撞） | Q=1 且無 cub → 空 |
| `atomic_group` | int | `wcub\d+` → 數字 | 空可 |
| `duration` | 非負整數 ms | `round_half_up(tmu × 36)`；tmu 依 §3.2（`total_tmu`，非整數 frequency 乘進去）。**單位是 ms**：CSV 不帶單位，LB 依部署設定 `CSV_INPUT_TIME_UNIT` 解讀（預設 `ms`）；部署設成 `sec` 會把 MOST 的值再乘 1000。MOST 不上傳單位，匯出報告固定欄 `duration_unit: "ms"`（加法）寫明，LB 部署必須是 ms | 必填 |
| `predecessors` | `a,b,c` 逗號 | §5 | 空可 |
| `station_name` | 字串 | `wi_rows.sub_activity`（passthrough，LB 不綁定） | 空可 |
| `action_type` | 短英文碼 | **優先序**：① general 列依 `general_role`（take_unit→`take`、scanner→`scan`、transport→`transport`）；② `lb_tags.action_type`（IE 在 Level System 選填的動作標籤，如 `remove`／`test`／`latch`）；③ 附錄 A 由 slot 選項碼推導；④ `op` ＋ `W_ACTION_TYPE_FALLBACK`。~~acquire 列恆 `pick`、release 列恆 `put`~~ 已由 ADR-044 移除（2026-12-21，工具取放列，依審查建議，Howard 授權）；一般 motion 仍可能有 `pick`（IE 標籤或附錄 A 的 GM P=hold）。LB 不檢查它的值，只在 General 列 `action` 空白時拿來分類，以及求解請求限定某站可做哪些動作時使用（目前沒有作用）。其餘純顯示 | 必填 |
| `complexity_level` | — | **恆空**（LB solver 不消費；Phase 2 擬刪） | 空 |
| `fixed_station` | 正整數（1-based） | `station_pin`。LB 只在求解請求把每條線的站數定死（最少＝最多）時才照做，站數是範圍時忽略，站號超過站數則求解失敗（有任一列填就在報告記 `W_FIXED_STATION_NEEDS_FIXED_COUNT`）；`offline_flag=1` 的列不得同時填（`E_OFFLINE_PINNED`；LB 上傳只警告、求解才拒）；同一個 cub 的成員不得釘在不同站（`E_GROUP_PINNED_CONFLICT`，無解） | 空可 |
| `offline_flag` | 0/1 | `offline` | 必填 |
| `freeze_worker_count` | 整數 ≥ 1 \| 空 | **恆空**（D10：人數交 solver；LB 端可自行填）。v1.2 起欄名由 `p2` 改為此名（LB ADR-032 Stage 1，2026-10-21；LB 不再認得表頭 `p2`）。LB 語意：僅 `quantity > 1` 時生效（LB engine 對 Q≤1 強制為 None）、同一 `(group, segment)` 須一致、`1` ＝該批由一個人整批做完；舊「Q=1 時 `p2 ≥ 2` 的 gang 語意」已退場。MOST 仍不輸出 | 空 |
| `quantity` | 正整數 | §3.2；匯出前檢查 ≥ 1（`E_TASK_GRAPH_INVALID`） | 必填（預設 1） |
| `segment` | 字串 | `lb_tags.segment`（IE 標）；同一個 `(group, segment)` 內 `quantity` 不只一種時改寫成 `(IE segment + '-' 若有) + 'q{Q}'`，每列含 Q=1（§3.4、`W_SEGMENT_SPLIT_BY_QUANTITY`）；IE 標的 segment 必同 cub（`E_SEGMENT_CROSS_GROUP`） | 空可 |
| `qty_scope` | `cyclic` | §3.2；**不輸出 `auto`**，~~也不輸出 `setup`~~（`setup` 是工具取放列的；LB B123 起 Q>1 一律按 `cyclic` 解，ADR-044）；Q=1 的列恆空（含 cub 內為了 `duration_basis` 而填 `once` 的 Q=1 列） | Q=1 空 |
| `duration_basis` | `once` | Q>1 恆 `once`；**group 內任一列 Q>1 時，該 group 所有列（含 Q=1）都填 `once`**（LB ADR-029 D4：整個 group 的 `duration_basis` 必須一致；§3.4；Howard 2026-12-21 裁決） | group 內全為 Q=1 → 空 |
| `source_wi_row_id` | UUID | `wi_rows.id`（D13 對應鍵；v1.3 起**一個 motion 只有一列**，檔內唯一；~~v1.2 工具拆列時同 id 出現 2–3 列~~） | 必填 |
| `general_role` | take_unit/scanner/transport | `lb_tags.general_role`；僅 general 列有值。~~LB Phase 2 已改讀~~ **LB 不讀此欄**（ADR-051 D9，2026-12-21 更正），MOST 以 LB 字典模擬分類，結果必須等於此值（§5.7） | 非 general 空 |
| `role_type` | human/machine | ~~CM 的 X 格 `x_seconds ≥ 1`（機台製程）→ `machine`；其餘 `human`（D17；LB 現況忽略）~~ **修訂（2026-09-12，Howard 裁決）**：`machine` ⇔ CM ∧ `x_seconds ≥ 1` ∧ `lb_tags.machine_unattended == true`（IE 明確斷言「人不用顧」）；其餘一律 `human`（含 `machine_unattended` 為 null／false）。理由：X 格只有秒數，不知道人走不走得開（黃金 N2「握著擋板熱熔」即為看顧中的機台時間）；保守預設避免 LB 人力偏樂觀。LB 端另有求解政策 `unattended_machine_policy`（free／busy，ADR-023 D9 追記）決定 `machine` 是否真的不佔人——**事實在 MOST、政策在 LB**。LB 對 `machine` 的限制（LB 回覆 Q8，求解讀入時才擋、上傳不擋）：不得 `quantity>1`（`E_MACHINE_QUANTITY`）、不得在 `atomic_group` 裡（`E_MACHINE_IN_ATOMIC`）。v1 已知近似：`machine` 列的 A B G M I 人工格（黃金三列 0.11–0.65 s）併入機台時間、不佔人；拆列見 §11。 | 必填 |

---

## 7. 不變量（匯出前必驗、測試必鎖）

1. **TMU 守恆**：`Σ_motions(total_tmu × freq) == Σ_tasks(once_tmu × (quantity if cyclic else 1))`。ADR-044 後一個 motion 一列，單列的 `once_tmu` 就是 `total_tmu`（非整數 frequency 時乘進去），golden fixture 仍為 Σ 2 603.445 TMU ＝ 93 724 ms；`validate` 在 ms 域用實際輸出的 task 比，`|Δ| ≤ Σ 0.5 ms × 乘數`（每列 `duration` 捨入 ≤0.5 ms，cyclic 列再乘 `quantity`），否則 `E_TMU_CONSERVATION`。SIMO 從屬列不輸出，兩側都不算。~~TMU 域的分桶守恆（§3.3）與 `E_TMU_DECOMPOSITION`~~ 已由 ADR-044 移除。
2. **拓撲與數值（`E_TASK_GRAPH_INVALID`，ADR-044 決策 4）**：`task_id` 唯一連號（自 1）；每個 predecessor 都在本檔、id 小於自身、無重複；前置圖無環；`duration ≥ 0`；`quantity ≥ 1`；所有整數欄是整數（`to_row` 嚴格轉換，§6）。任一不符即擋匯出，`params.reason` 為 `duplicate_id`／`missing_predecessor`／`predecessor_not_smaller`／`cycle`／`negative_duration`／`quantity_below_one`，`params.task_id` 帶 task id。duration 與 quantity 的數值檢查併入同一個碼（不另立 `E_TASK_VALUE_INVALID`）。
3. ~~**生命週期良構**：每個 acquire 恰一個 clean release；每個 use 被 episode 覆蓋；chain 結束 held 空。~~ 已由 ADR-044 移除（2026-12-21，工具生命週期，依審查建議，Howard 授權）。
4. **組內傳染與 LB 求解前限制**：同 cub 內 `offline` 一致；同 wcub 內 `offline` 一致、成員 Q≤1（`E_ATOMIC_QUANTITY`；LB v1.3 求解才擋，B397 於 v1.4 放寬，細節未定，LB 建議 v1.3 期間保留）、不跨多個 cub；同一個 `(group, segment)` 的 `quantity` 相同、整個 group 的 `duration_basis` 一致（**由 §3.4 的改寫保證**，不是擋匯出）。
5. **互斥**：`machine` ⊥ `quantity>1`（`E_MACHINE_QUANTITY`）；`machine` ⊥ `atomic_group`（`E_MACHINE_IN_ATOMIC`）；Q>1 ⊥ `atomic_group`；`offline_flag=1` ⊥ `fixed_station`（`E_OFFLINE_PINNED`）；同一個 cub 的成員 `fixed_station` 不得不同（`E_GROUP_PINNED_CONFLICT`；只釘一個成員不算衝突）；cub 編號 < 9000（`E_GROUP_ID_RESERVED`）。
   有任一列 `fixed_station` → 報告記一筆 `W_FIXED_STATION_NEEDS_FIXED_COUNT`（提醒、不擋）：LB 只在求解請求把每線站數定死（最少＝最多）時才照做，站數是範圍時全部忽略，站號超過站數求解失敗（LB 回覆 §7 第 5 點）。~~`divisible` ⊥ acquire/release；`atomic_group` 成員無工具欄（`E_ATOMIC_ON_TOOL_MOTION`）~~ 已由 ADR-044 移除（欄位與工具列都沒了）。
6. ~~**取放等長**：同 `tool_id` 所有 acquire 列 `duration` 相等；release 相等。~~ 已由 ADR-044 移除。
7. ~~**過渡期守衛（LB ADR-001 追記缺口）**：同一 `tool_id` 不得同時出現在 Q>1 episode 與 Q=1 episode → `E_TOOL_ID_SHARED_ACROSS_LOT`。~~ 已由 ADR-044 移除（工具閉包與合併已從 LB 刪除，缺口不存在）。
8. **表頭凍結**：20 欄名與順序 ＝ §6；任何變動 ＝ `contract_version` 升版 ＋ LB 契約同步。
9. **表頭須等於 LB 上傳格式**（2026-12-17，Howard：「LB csv 必須長得像 LB 的上傳檔」）：`COLUMNS` 必須與 LB `TASK_CSV_COLUMN_DEFS` 逐字逐序相等；MOST 不得自行增欄、改名或改序。LB 改欄時，先手動重抄 `tests/contract/lb/lb_task_csv_columns.json`，再依 §10 升版。
10. **General 分類（`E_GENERAL_ROLE_ACTION_MISMATCH`）**：以 LB 字典模擬 LB 的分類，結果必須等於 `general_role`（§5.7）。
11. **General ⊥ 數量／機台**（LB 回覆 §7 第 8 點：General 列 `quantity>1` 或 `role_type=machine`，LB 上傳整份 400；2026-12-21，General 數量與機台檢查，依審查建議，Howard 授權）：General 列 `quantity` 必須為 1（`E_GENERAL_QUANTITY`）、`role_type` 必須為 `human`（`E_GENERAL_MACHINE`）。採**兩個碼**（不用一個碼加 `params.reason`），因為修法不同（改重複次數／改機台時間設定）。
12. **輸出面組內重驗**（2026-12-21，輸出面重驗，依審查建議，Howard 授權）：§3.4 的改寫之後，同一 `(group, segment)` 的 `quantity` 只能一種、同一 `group` 的 `duration_basis` 只能一種（空值算一種）；違反 → `E_TASK_GRAPH_INVALID`（`params.reason` ＝ `group_mixed_quantity`／`group_mixed_duration_basis`）。主要抓「合成的 `q{Q}` segment 與 IE 既有 segment 同名」造成的混 Q。

---

## 8. 匯出前驗證與報告（CsvContractValidator）

### 8.1 錯誤碼（E＝擋匯出；W＝放行、進報告）

訊息為中文；`params` 帶 id（`task_id`、`group`、`atomic_group`…），供前端組使用者語言句。有任何 E 碼時 `csv_text` 為空字串（不寫 CSV，因為違規值可能讓 CSV 輸出丟例外；本來就不會被匯出；2026-12-21，有 E 碼不寫 CSV，依審查建議，Howard 授權）。

| 碼 | 觸發 | 修法提示（給 IE） |
|---|---|---|
| `E_LEVEL_INVALID` | `level.validate()` 有 issue | 先修 Level 表（附原 code） |
| `E_LEVEL_DISCRETE_UNSUPPORTED` | level 含 `/` | 改用連續範圍 `a~b` 或單值 |
| `E_NARRATIVE_EN_MISSING` | 要匯出的 motion 無英文敘事 | 先跑 i18n review（ADR-032） |
| `E_SEGMENT_CROSS_GROUP` | IE 標的同一 segment 跨 cub | segment 依附 cub |
| `E_ATOMIC_QUANTITY` | wcub 成員 Q>1（LB v1.3 求解才擋；B397 於 v1.4 放寬前保留） | 移除 wcub 或 frequency |
| `E_ATOMIC_CROSS_GROUP` | wcub 跨多個 cub | 調整分組 |
| `E_OFFLINE_INCONSISTENT` | cub／wcub 內 offline 不一致 | UI 傳染應已擋；修資料 |
| `E_GENERAL_IN_GROUP` | general motion 帶 cub／wcub | general 不分組 |
| `E_GENERAL_ROLE_MISSING` | `is_general` 但無 `general_role` | 選 take_unit／scanner／transport |
| `E_GENERAL_ROLE_ACTION_MISMATCH` | LB 字典分類 `action`（空白時 `action_type`）的結果不等於 `general_role`，或比不到任何片語（§5.7）。~~原：`action` 關鍵字與 `general_role` 不相容~~ `params` 加 `matched_phrase`（命中的字典片語，比不到時 null）與 `classified_as`（LB 會歸入的類別，比不到時 null）（2026-12-21，E_GENERAL_ROLE_ACTION_MISMATCH 加 params，依審查建議，Howard 授權） | 改 `narrative_en`（或動作類型標籤）使它命中字典的對應類別，或改 role |
| `E_TASK_GRAPH_INVALID`（新，ADR-044） | `task_id` 重複、前置不在本檔、前置 id 不小於自己、前置有環、`duration<0`、`quantity<1`、同 `(group, segment)` 混 `quantity`、同 `group` 混 `duration_basis`（`params.reason` ＝ `duplicate_id`／`missing_predecessor`／`predecessor_not_smaller`／`cycle`／`negative_duration`／`quantity_below_one`／`group_mixed_quantity`／`group_mixed_duration_basis`，§7.2、§7.12；`cycle` 也涵蓋 Kahn 編號時因環剝不完，這時整份不產 CSV） | 系統錯誤，回報開發 |
| `E_MACHINE_QUANTITY`（新） | `role_type=machine` 且 `quantity>1`（LB 求解才擋） | 把機台動作的重複次數改 1，或拆 motion |
| `E_MACHINE_IN_ATOMIC`（新） | `role_type=machine` 在 wcub（LB 求解才擋） | 取消 wcub，或把機台時間改「要顧」 |
| `E_GENERAL_QUANTITY`（新，2026-12-21，General 數量檢查，依審查建議，Howard 授權） | General 列 `quantity>1`（LB 上傳整份 400；LB 回覆 §7 第 8 點）；`params`：`task_id`、`quantity` | General 動作的重複次數改 1，或拆 motion |
| `E_GENERAL_MACHINE`（新，2026-12-21，General 機台檢查，依審查建議，Howard 授權） | General 列 `role_type=machine`（LB 上傳整份 400）；`params`：`task_id` | 把機台時間改「要顧」，或取消 General 標記 |
| `E_OFFLINE_PINNED`（新） | `offline_flag=1` 又有 `fixed_station`（LB 上傳警告、求解拒絕） | 取消離線或取消釘站 |
| `E_GROUP_PINNED_CONFLICT`（新，2026-12-21，釘站檢查，依審查建議，Howard 授權） | 同一個 cub 的成員 `fixed_station` 不同（同組必同站，無解）；`params`：`group`、`stations`、`task_ids` | 改成同一個站號，或取消其中的指定 |
| `E_GROUP_ID_RESERVED`（新） | cub 編號 ≥ 9000（和合成的 `9000+seq_no` 撞號） | 改用較小的 cub 編號 |
| `E_TMU_CONSERVATION`（新，取代 `E_TMU_DECOMPOSITION`） | §7.1 TMU 守恆失敗 | 系統錯誤，回報開發 |
| `W_FRACTIONAL_FREQUENCY_BAKED` | 非整數 frequency 燙進 duration | — |
| `W_AUTO_GROUP_FOR_LOT` | 無 cub 的 Q>1 motion 合成 group | 可明標 cub |
| `W_SEGMENT_SPLIT_BY_QUANTITY`（新） | cub 內同一 `(group, segment)` 的 `quantity` 不只一種，MOST 依數量分 segment（§3.4）；`params`：`group`、`quantities`、`task_ids`、`wi_row_ids` | 確認分法；想自己控制就在 Level System 明標 segment |
| `W_FIXED_STATION_NEEDS_FIXED_COUNT`（新，2026-12-21） | 有列填 `fixed_station`；`params`：`stations`、`task_ids`、`wi_row_ids`。LB 只在求解請求把每線站數定死（最少＝最多）時才照做；站號超過站數求解失敗 | 求解時固定每線站數，或取消釘站 |
| `W_NB_UNSUPPORTED` | nb 標記被丟棄 | 等 LB 支援 |
| `W_FLOATING_TASK` | §5.10 | 確認是否漏標依賴 |
| `W_SIMO_COLLAPSED` | 有 SIMO 從屬列被略過 | ~~過渡方案 D15~~ **定案（LB ADR-023 D10 暫緩）** |
| `W_PRECEDENCE_ON_SKIPPED_ROW`（新，ADR-046，2026-12-24，依審查建議，Howard 授權） | 只在 explicit 模式：SIMO 從屬列或 General 列有「進線」或「出線」。這兩種列匯出時不單獨列出（§5.11），線改接到前後動作；`params`：`wi_row_id`、`reason`（`simo`／`general`） | 確認改接後的前後關係是你要的；不要就把線從該列移開 |
| `W_ACTION_TYPE_FALLBACK` | 無 IE 標籤且附錄 A 推不出（無 slot 選項碼）→ `op` | 在 Level System 補動作標籤 |

~~已移除（ADR-044，2026-12-21，工具生命週期與拆列，依審查建議，Howard 授權）：`E_TOOL_NOT_RELEASED`、`E_TOOL_CROSS_CHAIN`、`E_TOOL_TWO_TOOLS`、`E_TOOL_FREQ_AND_REPEAT`、`E_TOOL_FRACTIONAL_FREQUENCY`、`E_TOOL_ACQUIRE_REPEAT`、`E_REPEAT_MIXED`、`E_REPEAT_NONCONTIGUOUS`、`E_REPEAT_NONLINEAR`、`E_TMU_DECOMPOSITION`、`E_TOOL_ACQUIRE_DURATION_MISMATCH`、`E_TOOL_RELEASE_DURATION_MISMATCH`、`E_TOOL_ID_SHARED_ACROSS_LOT`、`E_SPLITTABLE_CONFLICT`、`E_ATOMIC_ON_TOOL_MOTION`、`W_TOOL_FREQ_ALL_CYCLIC`、`W_TOOL_NAME_EN_MISSING`、`W_GENERAL_WITH_TOOL`。~~

### 8.2 匯出報告（與 CSV 同時產出）

```json
{ "contract_version": "most-lb-csv-v1.3", "worksheet_id": "...", "revision_no": 7, "rule_set_code": "MINIMOST_FACTORY_V2",
  "rows_in": 24, "rows_simo_collapsed": [], "tasks_out": 24,
  "tmu_total_most": 2603.445, "ms_total_lb_one_worker": 93724,
  "groups": {"30": [7,8], "40": [9], "10": [14,15,16,17], "11": [18,19,20]},
  "atomic_groups": {"20": [10,11,12], "21": [18,19,20]},
  "tool_episodes": [],
  "warnings": [{"code":"W_...","wi_row_id":"...","message":"..."}],
  "nb_dropped": [], "columns": ["task_id", "...", "general_role", "role_type"] }
```

> **報告加法欄位（2026-12-21，LB 回覆 §7 第 6 點）：** 頂層固定欄 `duration_unit: "ms"`（CSV `duration` 的單位；LB 部署的 `CSV_INPUT_TIME_UNIT` 須為 ms）。
>
> **報告加法欄位（2026-09-12，實作書 `LEVEL_SYSTEM_JOB_UX`）：** `errors[]`／`warnings[]` 各項可帶 `params`（結構化參數，供前端組使用者語言句；訊息字串不變）；新增 `rows[]`（每列摘要：`wi_row_id`／`task_ids`／`tool_id`／`parts`／`repeat_n`／`frequency`／`quantity`／`qty_scope`／`x_seconds`／`is_general`／`general_role`／`duration_ms_total`；ADR-044 起 `tool_id`、`repeat_n` 恆 null、`parts` 恆 `["single"]`、`tool_episodes` 恆 `[]`，鍵保留以維持報告形狀，ADR-011）、`hints[]`（確定性提示，種類見實作書 §7.2）、`tasks[]`（僅 `include_tasks=true` 時）。皆為加法欄位——**CSV 欄位與 `contract_version` 不變**。LB 匯出被擋（422 `LB_EXPORT_BLOCKED`）時，`detail.errors[]`／`warnings[]` 每筆另帶 `params`（ADR-044 加法）。（§6 `divisible` 列的追記已由架構師加，不重寫。）

---

## 9. 黃金 fixture 與驗收

- 輸入：`fixtures/server_node_worksheet.json`（24 motions；欄位形狀＝`ProjectionRow`，見實作書 WP2；v1.3 起不帶 `vocab`、`object_vocab`、`tool_vocab`、`slot_tmus`、`repeat_counts`、`lb_tags.merge_lock`／`splittable`）。
- 期望：`fixtures/server_node_tasks.expected.csv`（**24 列 × 20 欄**；v1.2 為 34 列 × 24 欄）。**逐位元相等**（含空值、順序、`\n` 換行）。
- 數字：Σ MOST 2 603.445 TMU；Σ LB（一人）93 724 ms（與 v1.2 相同：拆列不改工時，不拆也不改）；`hints` 快照為空 `[]`（`H_TOOL_DECOMPOSED` 已移除；machine 三列已回答）。
- 覆蓋：電動起子 repeat（WI-I，一列 6 840 ms、Q=1）、frequency 批量（G/H）、巢狀 cub（cub30 ⊂ sub2）、cub only（10）、wcub only（20）、cub+wcub（11/21）、station pin（P）、offline（B）、general（A）、role machine（L2/N2/P2）、有界平行（L2 六個入口）、L1 兩根（B、C）。
- 補充 fixture（實作書 WP10）：SIMO 略過、每個 E／W 碼各一反例（單元測試，`tests/unit/test_lb_projection_*.py`）。cub 內混 Q 的 segment 改寫沒有放進 golden（golden 內各 group 的 Q 一致），由 `test_lb_projection_quantity.py`／`test_lb_projection_validator.py` 覆蓋。

---

## 10. 版本規則

- `contract_version` 字串進匯出報告；CSV 本體無 metadata。**版本字串的唯一權威是本檔標題**（現為 `most-lb-csv-v1.3`）；`emit.CONTRACT_VERSION`、§8.2 報告、fixture `contract_version`、freeze test 四處必須與之相等。
- **加欄**（尾端、LB 忽略）＝ minor（v1.x），仍須同步 LB 契約「保留欄位」表。**改名／改序／改語意／刪欄**＝ major（v2），須新 ADR ＋ LB 端同步落地後才切換。
- **v1.2 的升版屬「追上 LB 已落地的格式」（catch-up）**：LB 已在自己的上傳格式把 `p2` 改名為 `freeze_worker_count` 並定了欄序，MOST 為對齊而改名、改序，依上條字面是 major；Howard 2026-12-17 授權記為 minor v1.2，理由是 LB 早已採用此格式（LB 不再認得 `p2` 表頭），MOST 只是補上，沒有任何值或語意由 MOST 單方改動，也沒有「LB 端同步落地後才切換」的先後問題。此為單次例外，依據見 [ADR-035](../decisions/ADR-035-lb-projection-layer-and-motion-decomposition.md) 追記；之後 MOST 單方改名／改序仍照上條走 major。
- **v1.3 的升版（2026-12-21，ADR-044，v1.2 → v1.3，依審查建議，Howard 授權）**：刪欄（`adjustable`／`tool_id`／`tool_action`／`divisible`）＋ 粒度改變（一個 motion 一列），依上條字面是 major；同樣屬「追上 LB 已落地的格式」：LB 在 2026-11-22～24 已退役這 4 欄，v1.3.0 讀到只記一則 WARN 並忽略，MOST 不改任何值的語意，只是不再送 LB 已不處理的欄、不再拆 LB 已不處理的工具列。LB 回覆（`LB_REPLY_MOST_LB_CSV_V1_3.md` Q1、Q2）確認 LB 沒有任何地方依賴被刪的欄或拆列。已核准版本重新匯出時結果會不同（task 數變少）。此為第二次這類例外，之後 MOST 單方刪欄、改名、改序仍照上條走 major。
- **explicit 模式（2026-12-24，ADR-046）不升版**：欄位、欄序、每欄語意都沒動，只有 `predecessors` 的產生來源不同（§5.11）。
- 表頭凍結測試（實作書 WP10）是升版的唯一開關；v1.2 起另有 `test_columns_equal_the_lb_upload_format_copy` 比對 LB 欄位定義複本（v1.3：LB master `354ab287`）。

---

## 11. 保留欄位與未來（LB Phase 2 對接面）

| 欄／概念 | 狀態 | 對接 |
|---|---|---|
| `source_wi_row_id` | v1 已輸出 | ~~LB 需保留並在回寫（D13）帶回~~ **LB Phase 2 已消費，並經回寫 `rows[].source_wi_row_id` 帶回**（LB `5082aa6`、`adb750b`＋`631e3a5`；於 `feature/most-integration-phase2`，尚未合入 LB master） |
| `role_type` | v1 已輸出；2026-09-12 規則修訂為需 `machine_unattended` 斷言（§6）；v1.3 起匯出前擋 `machine` 的 Q>1 與在 wcub（LB 回覆 Q8） | ~~LB Phase 2 WP-L9 消費：`machine` 不佔 worker、仍進站 makespan；求解政策 `unattended_machine_policy` 可整批降級為 busy（ADR-023 D9 追記）~~ **LB Phase 2 已消費**：`machine` 不佔 worker、進站節拍；求解政策 `unattended_machine_policy`（free／busy）；回寫帶 `unattended_machine_policy` 與 `unattended_machine_policy_source`（`persisted`／`defaulted`）（LB `dee1809..d267e43`、`e4e626c`、`02dba21`） |
| `machine` 列拆成「人工前段（A B G M）／X／人工後段（I A）」 | 未做（v1 近似：整列不佔人） | Phase 3：~~沿工具拆列的分桶機制（§3.3）~~（ADR-044 已移除分桶）需另立設計；黃金 task 數會變 |
| `general_role` | v1.1 已輸出；v1.2 起位置在 `role_type` 之前（對齊 LB）；**LB 不讀此欄**（ADR-051 D9），§5.7 的字典分類才是 LB 的判準 | ~~LB Phase 2 以此取代 `part_id=General` ∧ 無 pred ∧ `action` 關鍵字三欄魔術值~~ **LB Phase 2 已以此取代 `part_id=General`＋關鍵字判定**（舊路徑降為相容路徑並記警告）（LB `2b5b961`） |
| `simo_group` | 未輸出 | ~~LB 加欄＋max 計算後，MOST 從屬列改為輸出（D15）~~ **LB 暫緩、不實作（ADR-023 D10 追記）**：LB 原設計取 max，與 MOST ADR-020「SIMO 標記列貢獻 0」相反。MOST **維持不輸出從屬列，此為定案而非過渡**。重啟前提：MOST 持久化 `simo_with_row_id`、代表＝主列、不取 max（LB `c3ee94a`） |
| `nb`（不可同站） | 丟棄＋W | LB 加 `max_per_station` 類約束 |
| `wi_group` | 未輸出 | 待 WI 層物件在 worksheet 情境有穩定 id |
| `freeze_worker_count`（v1.1 前稱 `p2`） | 恆空 | ~~LB 端規劃者覆蓋~~ **MOST 維持恆空**；~~LB 值域：Q=1 需 `p2 ≥ 2`、Q>1 可 `p2 ≥ 1`（LB `e3fb862`）~~ **LB 現值域（ADR-032 Stage 1，2026-10-21）**：整數 ≥ 1，僅 `quantity > 1` 時生效，同 `(group, segment)` 一致；Q=1 的舊 gang 語意已退場 |
| 「lot 必須同一人一氣完成」 | ~~不可表達~~ **LB 已支援** | ~~LB 允許 `p2=1` 或 atomic 對 Q>1 定義為 Σused=1~~ **LB 已支援 Q>1 的 `freeze_worker_count=1`（該批由恰一人完成；原稱 `p2=1`）**（LB `e3fb862`） |
| `complexity_level` | 恆空 | ~~LB 擬刪~~ **LB 已退出求解路徑，僅顯示**（LB `139c9fe`） |
| **回寫契約 `lb-most-writeback-v1`** | ~~MOST 端消費尚未實作~~ **MOST 端已消費**（[ADR-036](../decisions/ADR-036-lb-writeback-consumption.md)；實作見 [`LB_WRITEBACK_CONSUMPTION_IMPLEMENTATION_SPEC.md`](LB_WRITEBACK_CONSUMPTION_IMPLEMENTATION_SPEC.md)；分支 `feature/lb-writeback`，未合入） | **LB 已提供純讀端點 `GET …/results/{result_id}/writeback`**（扁平 `rows[]`，每 task 一筆；`workers` 為清單；不含結構欄與 SIMO 從屬列）（LB `adb750b`、`631e3a5`、`02dba21`）。~~待 LB 補：`rows[].qty_scope`（補上前 MOST 件數為推算值）~~ **LB 已補**（`64e4abd`，2026-09-21；MOST 件數改走 cyclic 確定值，見 ADR-036 §2「D6 件數修訂」）。~~**待 MOST 消費**：LB 頂層 `export_warnings`（LB `bb0d340`）→ [BL-ENG-10](../BACKLOG.md)~~ **MOST 已消費** LB 頂層 `export_warnings`（LB `bb0d340`；MOST `707d0c0`，2026-09-22）：規則見實作書 §2 B4-6，仍存在的已知限制見實作書 §7 (h) |

---

## 附錄 A：`action_type` 推導（fallback；優先序見 §6）

> **定位（2026-09-12）**：本表只在 `lb_tags.action_type` 缺值時用 slot **選項碼**（`slot_inputs` 的 `g_code`／`p_base_code`／`p_addon_codes`／`m_components[].verb_code`／`x_code`）推導；沒有 `slot_inputs` 的靜態 fixture 路徑不走本表。像 `remove`（從治具取出 vs 放入治具，slot 形狀相同）、`test`（ICT 測試不是 MiniMOST X 字典選項）這類語意，**結構碼推不出來**，只能由 IE 標。黃金 fixture 因此每個 motion 都帶 `lb_tags.action_type`。

| 條件（依序） | 值 |
|---|---|
| general：依 `general_role` → `take`／`scan`／`transport` | — |
| CM 且 X 格 code 屬掃描類（`x_scan*`／刷條碼） | `scan` |
| CM 且 X 格 code 屬鎖附類 | `fasten` |
| CM 且 X 格 code 屬壓合／熱熔／點膠類，或 `x_seconds ≥ 1` | `press` |
| CM 且 X=0、I 非零、M=0 | `inspect` |
| CM 其他 | M 動詞碼字典英文（`push`/`pull`/`rotate`…）；無 → `move` |
| GM 且 P 含 insert 附加 | `insert` |
| GM 且 P 含 snap／pressure 附加 | `latch` |
| GM 且 G 為 collect | `collect` |
| GM 其他 | `place`（P 非 hold）／`pick`（P=hold） |
| 任一為空 | `op`（＋ `W_ACTION_TYPE_FALLBACK`） |

`action_type` 對 LB 幾乎只是顯示標籤（LB 不檢查它的值）；唯一的求解相關用途是 General 列 `action` 空白時拿它分類（§5.7）。~~acquire／release 列恆 `pick`／`put`（LB 分桶鍵）~~ 已由 ADR-044 移除。

## 附錄 B：本契約刻意繞開／揭露的 LB 端缺口（Phase 2 清單）

1. ~~ADR-001 追記：Q>1 release／USE 側未過濾 → §7.7 過渡守衛。~~ 已由 ADR-044 移除（LB 的工具閉包與合併已刪，缺口不存在）。
2. `fixed_station` 僅固定站數模式生效（站數是範圍時忽略，站號超過站數求解失敗）→ MOST 報 `W_FIXED_STATION_NEEDS_FIXED_COUNT`；同 cub 釘不同站無解 → `E_GROUP_PINNED_CONFLICT`。
2a. `duration` 單位由 LB 部署的 `CSV_INPUT_TIME_UNIT` 決定（預設 `ms`，`sec` 會再乘 1000）→ MOST 不上傳單位，報告固定欄 `duration_unit: "ms"`，部署必須是 ms。
3. D8 浮動警示對 general 應豁免（本 Spec 已排除）。
4. ~~`action_type` 作分桶鍵是求解器等長簡化的洩漏 → 本 Spec 以恆值 `pick`/`put` ＋ 等長驗證吸收。~~ 已由 ADR-044 移除（LB 不再以 `action_type` 分桶）。
5. ~~`adjustable` 預設 0 → 本 Spec 主動輸出 1。~~ 已由 ADR-044 移除（欄位退役）。
6. 「Q>1 必須有 group」對單列 lot 是樣板 → 本 Spec 合成 group（`9000+seq_no`；cub 編號 ≥ 9000 會撞號，`E_GROUP_ID_RESERVED`）。
7. 表達力缺口：lot 必須一人完成（§11）。
8. 同一個 `(group, segment)` 的 `quantity` 必須相同、整個 group 的 `duration_basis` 必須一致：LB 上傳不擋、求解才擋 → MOST 在投影後處理改寫（§3.4）。
9. `machine` 的 Q>1、在 wcub，LB 上傳不擋、求解才擋 → MOST 匯出前擋（§7.5）。
