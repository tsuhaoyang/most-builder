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

## 實作追記（2026-12-21，依審查建議，Howard 授權）

實作在分支 `feat/adr-044-lb-csv-v1-3`。LB 回覆（`LB_REPLY_MOST_LB_CSV_V1_3.md`，對照 LB `1b68aecc`）確認 20 欄、不拆工具都沒有問題，並要求補下列兩項；決策 1–6 不變。

### 第 3 點：cub 內混數量改寫（LB 回覆 §7 第 1 點；Howard 2026-12-21 裁決「MOST 改寫法，LB 不放寬 ADR-029 D4」）

LB 求解時規定同一個 `(group, segment)` 的 `quantity` 必須相同、整個 `group` 的 `duration_basis` 必須一致。投影後處理（`quantity.normalize_group_quantities`）：

- group 內任一列 `quantity>1` → 該 group 所有列（含 Q=1）`duration_basis='once'`；Q=1 列 `qty_scope` 仍空。
- 同一 `(group, segment)` 內 `quantity` 不只一種 → 該組每一列（含 Q=1）`segment = (IE segment + '-' 若有) + 'q{Q}'`。
- 每個被分的 group 記一筆 `W_SEGMENT_SPLIT_BY_QUANTITY`；`E_SEGMENT_CROSS_GROUP` 只看 IE 原標的 segment。
- 這一點讓決策 5 的「數量欄不變」多了一個例外；`quantity`／`qty_scope` 的產生規則本身沒變，C 批前不再動。

### 第 4 點：匯出前檢查（LB 回覆 §8；新增 E 碼，擋匯出，訊息中文、`params` 帶 id）

| 碼 | 條件 |
|---|---|
| `E_TASK_GRAPH_INVALID` | 決策 4 的全部：`task_id` 重複、前置不在本檔、前置 id 不小於自己、前置有環、`duration<0`、`quantity<1`（同一碼，`params.reason` 區分，不另立 `E_TASK_VALUE_INVALID`） |
| `E_MACHINE_QUANTITY` | `role_type=machine` 且 `quantity>1` |
| `E_MACHINE_IN_ATOMIC` | `role_type=machine` 在 wcub |
| `E_ATOMIC_QUANTITY` | wcub 成員 `quantity>1`（既有，保留：LB v1.3 求解才擋，B397 於 v1.4 放寬前不動） |
| `E_OFFLINE_PINNED` | `offline_flag=1` 又有 `fixed_station` |
| `E_GROUP_ID_RESERVED` | cub 編號 ≥ 9000（與合成的 `9000+seq_no` 撞號） |
| `E_GENERAL_ROLE_ACTION_MISMATCH` | 沿用碼名，改規則：以 LB 的 General 動作字典（複本 `lb_general_action_dictionary.json`，LB `354ab287`）分類 `action`（空白時 `action_type`），結果必須等於 `general_role`（`take_unit`→首站一次、`scanner`→進站、`transport`→出站） |
| `E_TMU_CONSERVATION` | 取代 `E_TMU_DECOMPOSITION`：沒有拆列後，TMU 守恆改在 ms 域用實際輸出的 task 驗 |

整數欄一律以 int 寫出（`to_row` 嚴格轉換）。字典複本由 `tests/contract/lb` 與 LB 檔案比對（LB 目錄不存在則 skip）。

### 其他實作決定

- 刪除的碼：`E_TOOL_*`、`E_REPEAT_*`、`E_TMU_DECOMPOSITION`、`E_SPLITTABLE_CONFLICT`、`E_ATOMIC_ON_TOOL_MOTION`、`W_TOOL_*`、`W_GENERAL_WITH_TOOL`；前端 `H_TOOL_EPISODE_SAME_STATION`、`H_TOOL_DECOMPOSED` 與對應 i18n 一併移除。
- 刪除的程式：`lb_projection/tools.py`、`tmu.py`、詞彙查表（`ProjectionVocab`、`_load_vocab`）、`MotionPlan`／`TaskNode`／`MotionUnit`（一個 motion 一列後沒有消費者）。報告形狀保留：`tool_episodes` 恆 `[]`，`rows[]` 的 `tool_id`／`repeat_n` 恆 null、`parts` 恆 `["single"]`（ADR-011 加法演進）。
- SIMO 從屬列依 Spec §2 輸出 0 列（舊實作會多輸出並在 TMU 守恆失敗）。
- `LbExportBlocked` 的 `detail.errors[]`／`warnings[]` 加 `params`（加法）。
- 驗證：LB 的 `CSVService.process_uploaded_file`（LB v1.3.0 程式，`/tmp/lb-v13`）讀 ddm_accept 的兩份工時表（v2、v3）匯出的 CSV，各 99 列全收，沒有 `ignored retired column` 警告。`scripts/lb_projection_check.py` 拿掉已不存在的 merge 檢查。

### General 列 `action` 加角色前綴（2026-12-21，主 context 決定）

LB 以 `action` 文字比字典分類（優先序 first_station_once > outbound > inbound；LB ADR-051 D1／D2／D9，`general_role` 只供參考），但 MOST 的 `narrative_en` 是引擎組的句子，幾乎比不到片語。

- General 列輸出的 `action`＝依 `general_role` 的固定前綴＋原 `narrative_en`：`take_unit`→`Take the unit from the cart: `、`scanner`→`Scan: `、`transport`→`Transfer to the next station: `（常數 `GENERAL_ACTION_PREFIX` 與 `general_action()` 在 `lb_projection/general_dictionary.py`，`project.py` 套用）。narrative 空白時只剩前綴（去掉冒號）。
- `E_GENERAL_ROLE_ACTION_MISMATCH` 照跑，檢查的是加了前綴的 `action`：前綴不能掩蓋 narrative 內更高優先序的片語（例：scanner 列的 narrative 含 `on the conveyor` → 分到首站一次 → 擋）。
- 這是**主 context 依 LB 回覆 Q7 建議決定**的做法，**可由 Howard 改為請 LB 改讀 `general_role`**；若 LB 改讀，前綴與此檢查都可移除。
- 黃金 fixture `server_node_tasks.expected.csv` 的 General 列（task 1）已改成 `Take the unit from the cart: take chassis from cart onto conveyor`。

### 審查修正（2026-12-21，審查修正十一點，依審查建議，Howard 授權）

- 新增 `E_GENERAL_QUANTITY`（General 列 `quantity>1`）與 `E_GENERAL_MACHINE`（General 列 `role_type=machine`）：LB 回覆 §7 第 8 點，這兩種 General 列 LB 上傳整份 400。採兩個碼（修法不同），不用 `params.reason`。
- 輸出面重驗：同 `(group, segment)` 混 `quantity`、同 `group` 混 `duration_basis`（空值算一種）→ `E_TASK_GRAPH_INVALID`（`reason=group_mixed_quantity`／`group_mixed_duration_basis`）；抓合成 `q{Q}` segment 與 IE 既有 segment 同名。
- `E_GENERAL_ROLE_ACTION_MISMATCH` 的 `params` 加 `matched_phrase`、`classified_as`（`general_dictionary.match_general_action`）。
- 前端：`E_TASK_GRAPH_INVALID` 文案依 `params.reason` 取 `levelSystem.graphReason.<reason>`，不再帶後端 message；MISMATCH 文案帶片語與類別（`levelSystem.generalCategory.*`），沒有片語時另一句；`W_FRACTIONAL_FREQUENCY_BAKED` 讀 `params.frequency`（原讀 `freq`，永遠是空）。
- `project_rows`：Kahn 因環剝不完時回 `E_TASK_GRAPH_INVALID(reason=cycle)`（原會 KeyError）；有任何 E 碼時 `csv_text=''`（不寫 CSV，避免違規值讓 `write_csv` 丟 `ValueError`；有 E 碼本來就不匯出）。因此 `lb_writeback_service._projection_raises` 不必加 `ValueError`。
- 清理：`DevGrid` 欄位表改 20 欄；`JobsFlow`／`JobDrawer` 的工具、拆件、repeatN chip 與 i18n key 刪除；`api.ts` 的 `tool_id`／`repeat_n`／`parts` 註明恒值；General 字典複本測試的 LB 路徑讀 `LB_REPO_DIR`，預設依序試 `/home/howard/workspace/lb_wt_e2e`、`/home/howard/workspace/line-balance_stream-weaver_v2`；加 `GeneralRole`、`ROLE_CATEGORY`、`GENERAL_ACTION_PREFIX` 三者鍵集合相等的單元測試。


### 釘站與 duration 單位（2026-12-21，LB 回覆 §7 第 5、6 點，依審查建議，Howard 授權）

- **`E_GROUP_PINNED_CONFLICT`**（擋匯出）：同一個 group（cub）的成員 `fixed_station` 不同（只釘一個成員不算）。`params`：`group`、`stations`、`task_ids`。
- **`W_FIXED_STATION_NEEDS_FIXED_COUNT`**（報告提醒、不擋）：有任一列 `fixed_station` 就記一筆（`wi_row_id` 空；`params`：`stations`、`task_ids`、`wi_row_ids`）。LB 只在求解請求把每線站數定死（最少＝最多）時才照辦，站數是範圍就忽略，站號超過站數求解失敗。
- `E_OFFLINE_PINNED`（offline＋`fixed_station`）原本就有，單元測試確認會擋、單獨 offline 或單獨釘站不擋。
- **duration 單位**：MOST 不在 CSV 上傳單位。`build_report` 加固定欄 `duration_unit: "ms"`（`emit.DURATION_UNIT`，加法，ADR-011），Spec §6／§8.2／附錄 B 與 `MOST_LB_CSV_V1_3_FOR_LB.md` 寫明：LB 部署的 `CSV_INPUT_TIME_UNIT` 必須是 `ms`，設成 `sec` 會把值再乘 1000。
- 前端：`levelSystem.plain`（`E_GROUP_PINNED_CONFLICT`、`W_FIXED_STATION_NEEDS_FIXED_COUNT`，後者是顯示給使用者的警告，不在 `HIDDEN_W`）、`levelSystem.exportErr`（兩碼）兩語系對稱；`AdvancedView.EXPORT_ERR_CODES` 加 `E_GROUP_PINNED_CONFLICT`；`plainDiag` 的插值多一個 `stations`（取 `params.stations`，以 `listSeparator` 連接）。
- 測試：每個 v1.3 檢查碼都有「擋＋不擋」成對測試，集中在 `tests/unit/test_lb_projection_validator_pairs.py`（`E_TASK_GRAPH_INVALID` 八個 reason 各一組、`E_MACHINE_QUANTITY`、`E_MACHINE_IN_ATOMIC`、`E_ATOMIC_QUANTITY`、`E_ATOMIC_CROSS_GROUP`、`E_OFFLINE_INCONSISTENT`、`E_OFFLINE_PINNED`、`E_GROUP_ID_RESERVED`（8999／9000 邊界）、`E_TMU_CONSERVATION`、四個 General 碼、`E_NARRATIVE_EN_MISSING`、`W_SEGMENT_SPLIT_BY_QUANTITY`、cub 全 Q=1／全同 Q>1／混 Q）。

### 驗收：用 LB master 實跑（2026-12-21）

對象：LB master `/home/howard/workspace/lb_wt_e2e`（commit `354ab287`）。腳本 `scripts/lb_v13_probe.py`（同一份也放在 `/tmp/lb_master_probe.py`，不是 CI 關卡，跨 repo；MOST 與 LB 各用自己的 venv，所以分兩階段）。

```bash
# 1) 產 CSV（MOST venv）。ddm_accept 唯讀：只 SELECT，session 結束一律 rollback
PYTHONPATH=src .venv/bin/python scripts/lb_v13_probe.py emit /tmp/lbprobe_out \
  --db-url 'postgresql+asyncpg://<user>:<pass>@127.0.0.1:55432/ddm_accept' \
  --worksheet 0b671f5e-c75a-4451-bb47-8ab2ef5b1bed --worksheet 46b623c2-1d05-40ff-aad8-f7e66563f551
# 2) 餵 LB master（LB venv；LB_REPO_DIR 沒設就印提示退出）
LB_REPO_DIR=/home/howard/workspace/lb_wt_e2e /tmp/lb-v13/.venv/bin/python scripts/lb_v13_probe.py check /tmp/lbprobe_out/*.csv
```

每份 CSV 跑：(a) `CSVService.process_uploaded_file`；(b) `read_problem_from_csv`（建 `TaskDetail`，含 machine 規則）→ `validate_quantity_contract(MULTI_LINE)` → `GroupValidator.validate`／`validate_atomic_groups` → `extract_general_tasks`；(c) 同 group 站號一致（LB 沒這檢查，複驗 MOST 的 `E_GROUP_PINNED_CONFLICT`）。對象：黃金 fixture、ddm_accept 兩份工時表、自建 `synthetic.csv`（cub7 混 Q＝1／3／3／8、cub9 帶 IE segment 且混 Q、三種 General 角色、機台、wcub、釘站、離線）。結果：**4 份全收、拒收 0**。

```text
=== golden.csv（24 列）
  (a) CSVService.process_uploaded_file: OK，收 24 列
  (b) read_problem_from_csv: OK（TaskDetail 含 machine 規則）24 tasks，group 4、atomic 2
      validate_quantity_contract(MULTI_LINE): OK
      GroupValidator.validate / validate_atomic_groups: OK
      extract_general_tasks: OK（General 列 1）GeneralProcessingResult
  (c) 同 group 站號一致: OK（有釘站的 task：[22, 23, 24]）
  → ACCEPT

=== synthetic.csv（14 列）
  (a) CSVService.process_uploaded_file: OK，收 14 列
  (b) read_problem_from_csv: OK（TaskDetail 含 machine 規則）14 tasks，group 2、atomic 1
      validate_quantity_contract(MULTI_LINE): OK
      GroupValidator.validate / validate_atomic_groups: OK
      extract_general_tasks: OK（General 列 3）GeneralProcessingResult
  (c) 同 group 站號一致: OK（有釘站的 task：[13]）
  → ACCEPT

=== ws-0b671f5e-c75a-4451-bb47-8ab2ef5b1bed.csv（99 列）
  (a) CSVService.process_uploaded_file: OK，收 99 列
  (b) read_problem_from_csv: OK（TaskDetail 含 machine 規則）99 tasks，group 24、atomic 0
      validate_quantity_contract(MULTI_LINE): OK
      GroupValidator.validate / validate_atomic_groups: OK
      extract_general_tasks: OK（General 列 0）GeneralProcessingResult
  (c) 同 group 站號一致: OK（有釘站的 task：[]）
  → ACCEPT

=== ws-46b623c2-1d05-40ff-aad8-f7e66563f551.csv（99 列）
  (a) CSVService.process_uploaded_file: OK，收 99 列
  (b) read_problem_from_csv: OK（TaskDetail 含 machine 規則）99 tasks，group 24、atomic 0
      validate_quantity_contract(MULTI_LINE): OK
      GroupValidator.validate / validate_atomic_groups: OK
      extract_general_tasks: OK（General 列 0）GeneralProcessingResult
  (c) 同 group 站號一致: OK（有釘站的 task：[]）
  → ACCEPT

結果：4/4 份通過，拒收 0
```

反證（確認探針會拒）：把 `synthetic.csv` 的合成 segment（`q1`／`q3`／`q8`）清空，LB 回 `QuantityValidationError: Group 7 segment '' has mixed quantity values: {4: 1, 5: 3, 6: 3, 7: 8}`，探針判 REJECT。

腳本內容：

```python
#!/usr/bin/env python3
"""lb_v13_probe.py — 把 MOST 匯出的 task CSV 餵給 LB master 的真程式（ADR-044 驗收關卡）。

兩階段，因為 MOST 與 LB 各用自己的 venv：

  1) 產 CSV（MOST venv，PYTHONPATH=src）：
       PYTHONPATH=src .venv/bin/python scripts/lb_v13_probe.py emit OUTDIR
         [--db-url postgresql+asyncpg://…/ddm_accept --worksheet UUID ...]
     OUTDIR 會有：
       golden.csv     黃金 fixture 的投影（docs/lb-integration/fixtures/server_node_tasks.expected.csv 的副本）
       synthetic.csv  自建：同一 cub 混 Q（frequency 1 與 3）＋ 三種 General 角色 ＋ 機台 ＋ wcub ＋ 釘站
       ws-<uuid>.csv  --db-url／--worksheet 給的工時表（唯讀：只 SELECT，session 一律 rollback）

  2) 餵 LB（LB venv，環境變數 LB_REPO_DIR 指 LB repo；沒有就印提示退出）：
       LB_REPO_DIR=/home/howard/workspace/lb_wt_e2e /tmp/lb-v13/.venv/bin/python scripts/lb_v13_probe.py check OUTDIR/*.csv
     每份 CSV 跑：
       (a) infrastructure.csv.csv_service.CSVService.process_uploaded_file（上傳解析）
       (b) optimization.io.reader.read_problem_from_csv（TaskDetail 建構，含 machine 規則）
           → quantity.policy.validate_quantity_contract（MULTI_LINE）
           → grouping.group_validator.GroupValidator.validate／validate_atomic_groups
           → general_task.processor.extract_general_tasks（General 字典分類與結構檢查）
       (c) 站號：同一 group 的成員 fixed_station 必須相同（LB 無檢查，這是 MOST 擋的 E_GROUP_PINNED_CONFLICT，這裡複驗）
     任何一項拒收 → 該檔 REJECT、結束碼 1。

不 commit 資料；不寫 DB。
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

DEFAULT_LB_DIRS = ("/home/howard/workspace/lb_wt_e2e",)


# ───────────────────────── emit（MOST 端）─────────────────────────

def _synthetic_rows():
    from ddm_v2.lb_projection.models import ProjectionRow

    def row(n, **kw):
        return ProjectionRow.model_validate({
            "wi_row_id": f"00000000-0000-4000-8000-{n:012d}",
            "seq_no": n,
            "key_parts": kw.pop("key_parts", "P"),
            "sub_activity": kw.pop("sub_activity", f"站{n}"),
            "frequency": kw.pop("frequency", 1),
            "cycle": {
                "seq_kind": kw.pop("seq", "GM"),
                "x_seconds": kw.pop("x_seconds", 0),
                "total_tmu": kw.pop("total", 20 + n),
                "narrative_en": kw.pop("narrative_en", f"do step {n}"),
            },
            "level": {"ascription": "main", "level": "1", **kw.pop("level", {})},
            "lb_tags": kw.pop("lb_tags", {}),
        })

    sub = {"ascription": None, "level": None}
    return [
        # 三種 General 角色（無前置、Q=1、human、無 cub）
        row(1, narrative_en="take chassis from cart onto conveyor",
            lb_tags={"is_general": True, "general_role": "take_unit", "action_type": "take"}),
        row(2, narrative_en="read the barcode label",
            lb_tags={"is_general": True, "general_role": "scanner", "action_type": "scan"}),
        row(3, narrative_en="push the unit",
            lb_tags={"is_general": True, "general_role": "transport", "action_type": "transport"}),
        # cub7：frequency 1、3、3、8 混在同一 cub（→ 依 Q 分 segment、全 once）
        row(4, level={"countersignature": "cub7", "order": 1}, narrative_en="place bracket"),
        row(5, frequency=3, level={"countersignature": "cub7", "order": 2, **sub}, narrative_en="fasten screw"),
        row(6, frequency=3, level={"countersignature": "cub7", "order": 3, **sub}, narrative_en="fasten second screw"),
        row(7, frequency=8, level={"countersignature": "cub7", "order": 4, **sub}, narrative_en="insert module"),
        # cub9：IE 自標 segment、其中一個 Q>1
        row(8, level={"countersignature": "cub9", "order": 1}, lb_tags={"segment": "dimm"}, narrative_en="pick dimm"),
        row(9, frequency=4, level={"countersignature": "cub9", "order": 2, **sub},
            lb_tags={"segment": "dimm"}, narrative_en="seat dimm"),
        # 機台（Q=1、不在 wcub）、wcub 成員（Q=1）、釘站、離線
        row(10, seq="CM", x_seconds=3.0, lb_tags={"machine_unattended": True}, narrative_en="machine cycle"),
        row(11, lb_tags={"worker_cub": "wcub5"}, narrative_en="hold part"),
        row(12, lb_tags={"worker_cub": "wcub5"}, narrative_en="screw part"),
        row(13, lb_tags={"station_pin": 2}, narrative_en="pinned step"),
        row(14, lb_tags={"offline": True}, narrative_en="offline prep"),
    ]


def _emit_one(outdir: Path, name: str, result) -> None:
    errs = [e.code for e in result.errors]
    if errs:
        print(f"  {name}: MOST 自己就擋匯出 {sorted(set(errs))}（不產 CSV）")
        return
    (outdir / name).write_text(result.csv_text, encoding="utf-8", newline="")
    warns = sorted({w.code for w in result.warnings})
    print(f"  {name}: {len(result.tasks)} 列；MOST 警告 {warns}")


async def _emit_worksheets(outdir: Path, db_url: str, ids: list[str]) -> None:
    import uuid

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from ddm_v2.lb_projection.adapter import rows_from_worksheet
    from ddm_v2.lb_projection.project import project_rows
    from ddm_v2.services.v2.worksheet_service import read_worksheet

    engine = create_async_engine(db_url)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        for wid in ids:
            async with maker() as session:
                try:
                    # 唯讀：read_worksheet 只 SELECT；結束一律 rollback，不 commit
                    data = await read_worksheet(session, uuid.UUID(wid))
                    rows = rows_from_worksheet(data)
                    slot = {r.wi_row_id: r.cycle.slot_inputs for r in rows if r.cycle.slot_inputs}
                    result = project_rows(rows, slot_inputs_by_row=slot)
                finally:
                    await session.rollback()
            _emit_one(outdir, f"ws-{wid}.csv", result)
    finally:
        await engine.dispose()


def cmd_emit(args) -> int:
    from ddm_v2.lb_projection.adapter import load_fixture
    from ddm_v2.lb_projection.project import project_rows

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    repo = Path(__file__).resolve().parent.parent if Path(__file__).parent.name == "scripts" else Path.cwd()
    fixture = repo / "docs/lb-integration/fixtures/server_node_worksheet.json"
    golden_csv = repo / "docs/lb-integration/fixtures/server_node_tasks.expected.csv"
    print("emit →", outdir)
    if golden_csv.exists():
        shutil.copyfile(golden_csv, outdir / "golden.csv")
        print(f"  golden.csv: 複製 {golden_csv.name}")
        if fixture.exists():  # 順便確認 fixture 現在投影出的 CSV 與 expected 相同
            rows, _meta = load_fixture(fixture)
            res = project_rows(rows)
            same = res.csv_text == golden_csv.read_text(encoding="utf-8")
            print(f"  （fixture 重新投影 {'與 expected 逐字相同' if same else '與 expected 不同！'}）")
    _emit_one(outdir, "synthetic.csv", project_rows(_synthetic_rows()))
    if args.worksheet:
        if not args.db_url:
            print("--worksheet 需要 --db-url", file=sys.stderr)
            return 2
        asyncio.run(_emit_worksheets(outdir, args.db_url, args.worksheet))
    return 0


# ───────────────────────── check（LB 端）─────────────────────────

def _find_lb() -> Path | None:
    cand = [os.environ.get("LB_REPO_DIR", "")] if os.environ.get("LB_REPO_DIR") else []
    for p in cand:
        if p and (Path(p) / "src").is_dir():
            return Path(p)
    return None


def cmd_check(args) -> int:
    lb = _find_lb()
    if lb is None:
        print("SKIP：請設環境變數 LB_REPO_DIR 指向 LB repo（例：/home/howard/workspace/lb_wt_e2e），"
              "並用裝好 LB 依賴的 python 執行（例：/tmp/lb-v13/.venv/bin/python）。LB repo 不存在，不檢查。")
        return 0
    for sub in ("src", "middle-earth-pkg/src"):
        d = lb / sub
        if d.is_dir():
            sys.path.insert(0, str(d))

    from infrastructure.csv.csv_service import CSVService
    from optimization.features.general_task.classifier import is_general_part
    from optimization.features.general_task.processor import extract_general_tasks
    from optimization.features.grouping.group_validator import GroupValidator
    from optimization.features.quantity.policy import validate_quantity_contract
    from optimization.io.reader import read_problem_from_csv

    failed = 0
    for path in args.csv:
        p = Path(path)
        data = p.read_bytes()
        print(f"\n=== {p.name}（{len(data.splitlines()) - 1} 列）")
        try:
            # (a) 上傳解析
            rows, summary = CSVService().process_uploaded_file(data, p.name)
            print(f"  (a) CSVService.process_uploaded_file: OK，收 {len(rows)} 列")

            # (b) 求解前檢查。reader 會在檔案旁建 backup/，所以複製到暫存目錄讀
            with tempfile.TemporaryDirectory() as tmp:
                tmp_csv = Path(tmp) / "tasks.csv"
                tmp_csv.write_bytes(data)
                problem = read_problem_from_csv(str(tmp_csv), csv_bytes=data)
            tasks, gmap, amap = problem.tasks, problem.group_map, problem.atomic_group_map
            print(f"  (b) read_problem_from_csv: OK（TaskDetail 含 machine 規則）{len(tasks)} tasks，"
                  f"group {len(gmap)}、atomic {len(amap)}")
            validate_quantity_contract(tasks, gmap, mode="MULTI_LINE")
            print("      validate_quantity_contract(MULTI_LINE): OK")
            GroupValidator().validate(gmap, tasks)
            GroupValidator().validate_atomic_groups(amap, gmap, tasks)
            print("      GroupValidator.validate / validate_atomic_groups: OK")
            _pruned, gen = extract_general_tasks(problem)
            n_gen = sum(1 for t in tasks.values() if is_general_part(t.part_id))
            print(f"      extract_general_tasks: OK（General 列 {n_gen}）{type(gen).__name__}")

            # (c) 同 group 站號一致（MOST 的 E_GROUP_PINNED_CONFLICT 複驗）
            bad = {}
            for g, ids in gmap.items():
                pins = {(tasks[i].fixed_station or "").strip() for i in ids} - {""}
                if len(pins) > 1:
                    bad[g] = sorted(pins)
            if bad:
                raise ValueError(f"同一 group 釘在不同站：{bad}")
            pinned = sorted(i for i, t in tasks.items() if (t.fixed_station or "").strip())
            print(f"  (c) 同 group 站號一致: OK（有釘站的 task：{pinned}）")
            print("  → ACCEPT")
        except Exception as exc:  # noqa: BLE001 — 探針：任何例外都算拒收並印出
            failed += 1
            print(f"  → REJECT  {type(exc).__name__}: {str(exc)[:600]}")
    print(f"\n結果：{len(args.csv) - failed}/{len(args.csv)} 份通過，拒收 {failed}")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("emit", help="（MOST venv）產 CSV")
    e.add_argument("outdir")
    e.add_argument("--db-url")
    e.add_argument("--worksheet", action="append", default=[])
    c = sub.add_parser("check", help="（LB venv）餵 LB master 程式")
    c.add_argument("csv", nargs="*")
    args = ap.parse_args()
    return cmd_emit(args) if args.cmd == "emit" else cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
```
