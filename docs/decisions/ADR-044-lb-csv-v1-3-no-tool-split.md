# ADR-044：LB CSV v1.3——不再拆工具動作、拿掉 LB 已退役的 4 欄

## 狀態

🟢 **accepted**（2026-12-21，Howard 選 B）。

- **關聯與修訂範圍**：
  - [ADR-035](ADR-035-lb-projection-layer-and-motion-decomposition.md)：**取代 D2 的工具拆列**（Pattern A／B 的 acquire／use／release、工具生命週期狀態機）；
    一般 motion 的投影、數量矩陣的非工具列、分層 DAG 不變。
  - [MOST_LB_DATA_CONTRACT_SPEC.md](../lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md)：§2、§3.2 工具列、§4（工具生命週期）、§6 的 4 欄、§7 第 3、5、6、7 項改寫；升 `most-lb-csv-v1.3`。
  - [ADR-043](ADR-043-object-categories-and-roles.md) §4：工具類別仍保留（物件歸區用），但不再影響 LB 匯出。
- **起因**：
  - LB 在 2026-11-22～24（LB B112 B-4／B-5、B113-3）已移除工具閉包、合併與拆分，`tool_id`、`tool_action`、`adjustable`、`divisible`
    四欄退役：v1.3.0 讀到只記一則 WARN、直接忽略，欄位定義剩 20 欄。
  - MOST 仍把拿工具的 motion 拆成 2–3 個 task，並檢查工具取放成對；不成對就擋匯出。2026-12-21 驗收把起子改成工具後，
    v3 工時表被 9 個工具錯誤（`E_TOOL_CROSS_CHAIN` 6、`E_TOOL_NOT_RELEASED` 3）擋住，而這些規則保護的 LB 功能已不存在。
  - LB B112 C 批（未定案）的方向是「一個 MOST motion＝一個 LB 任務」。

## 決策

1. **一個 motion 一列**：拿工具的 motion 和一般 motion 一樣投影成 1 列；SIMO 從屬列 0 列、General 1 列（不變）。
   `source_wi_row_id` 在檔內唯一。
2. **數量**：拿工具的 motion 改用非工具列的規則（`frequency` 整數 F>1 → `quantity=F`、`cyclic`、`once`；slot repeat 算進 `duration`）。
   原工具專屬的數量錯誤（`E_TOOL_FREQ_AND_REPEAT`、`E_TOOL_FRACTIONAL_FREQUENCY`、`E_TOOL_ACQUIRE_REPEAT`、`E_REPEAT_MIXED`、
   `E_REPEAT_NONCONTIGUOUS`、`E_REPEAT_NONLINEAR`、`W_TOOL_FREQ_ALL_CYCLIC`）與工具生命週期錯誤（`E_TOOL_*`、`E_ATOMIC_ON_TOOL_MOTION`、
   `E_TOOL_ID_SHARED_ACROSS_LOT`、取放等長）全部移除。
3. **20 欄**：輸出 LB `TASK_CSV_COLUMN_DEFS` 的 20 欄，名稱與順序逐字相同；`tests/contract/lb/lb_task_csv_columns.json` 重抄 LB v1.3 的版本。
   `contract_version` 升為 `most-lb-csv-v1.3`。
4. **匯出前檢查前置圖**：`task_id` 不重複、每個前置都在本檔且 id 小於自己、無環、`duration ≥ 0`、`quantity ≥ 1`、所有整數欄是整數；
   不符 → 擋匯出（新錯誤碼 `E_TASK_GRAPH_INVALID`）。不再只靠建構方式保證。
5. **不變的**：分層 DAG（Level System）、`group`（cub）、`atomic_group`（wcub）、`segment`、`offline`、General、`role_type`、`action`（英文敘事）、
   數量欄（`quantity`／`qty_scope`／`duration_basis`，等 LB C 批再改）。
6. **給 LB 的說明**：[MOST_LB_CSV_V1_3_FOR_LB.md](../lb-integration/MOST_LB_CSV_V1_3_FOR_LB.md)，列出每欄的來源與 10 個待 LB 確認的問題。

## 後果

- 拿工具的 motion 不再有「取、放」的獨立 task，LB 無法把取工具和用工具排到不同人；LB 本來就已不處理工具，這是對齊現況。
- task 數變少：原本工具 motion 的 2–3 列變 1 列。已核准版本重新匯出時結果會不同（v1.2 → v1.3 本來就是升版）。
- LB 回寫（`source_wi_row_id`）變成一對一，回寫消費端的「同一 motion 多列」處理可以簡化（本 ADR 先不改回寫，另行確認）。
- 工具詞彙類別仍保留：物件歸區（工具只能歸工具區）、距離與 MOST 敘事照用。
