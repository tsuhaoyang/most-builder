# ADR-045 實作計畫：可分給多人的 wcub（對齊 LB ADR-058）

**文件類型：** Roadmap／執行分期（非規則權威；規則見 [ADR-045](../decisions/ADR-045-splittable-atomic-groups.md)）
**建立日期：** 2026-12-21
**狀態：** ⏳ 草稿，未排程。**ADR-045 為 proposed**，其〈待 LB／Howard 決定〉Q1–Q17 未決前**不得開工**（其中標「Q3 決定後才做」的項目更晚；2026-12-21 依審查意見修訂一次）；本計畫只做規劃，沒有改程式、沒有跑 migration。
**程式基準：** 分支 `docs/adr-045-splittable-wcub-draft`（自 `202603-rc1`，HEAD `62d6dda`，含 ADR-044 v1.3 實作）。行號會隨實作位移。

**大小定義（沿用 LB 變更清單）：** S ≈ 半天到 1 天；M ≈ 2–4 天；L ≈ 1 週以上。**全部是讀碼推論**，沒有開分支試做。
**相依標記：** 「←」後面是要先完成的項目。

## 0. 前置（擋住開工的決定）

| # | 項目 | 大小 | 相依 |
|---|---|---|---|
| P0.1 | LB 新版 `TASK_CSV_COLUMN_DEFS` 定稿（欄、欄序、`freeze_worker_count` 去留；ADR-045 Q8）與拒收句（LB L1.1、L1.5） | — | LB |
| P0.2 | Howard／LB 決定 Q2（f 與 `frequency`）、Q3（F>1 且 N>1 守恆：Q3a 不同套、Q3b 併成一次處理）、Q1（共用 `source_wi_row_id`）、Q14（MOST 自訂規則）、Q15（`once_per_person` 的 `frequency` 空白或 1）、Q16（凍結版本匯出） | — | Howard、LB |
| P0.3 | 量測：現有工時表有多少 motion 帶 slot `repeat_count`；其中 mixed／noncontiguous／nonlinear／override 各幾個（決定 `E_REPEAT_*` 的使用者面衝擊）。唯讀 SQL 或 `scripts/` 一次性腳本，不寫 DB | S | 可用的 DB |
| P0.4 | 量測：現有工時表 `frequency>1` 且不在 wcub 的列數（自動包的衝擊面）、`level_entries.segment` 非空列數（Q10） | S | 同上 |

## 1. 資料模型（**L**）

依賴：P0.2（Q2 決定 `frequency` 的存法）。

### 1.1 新增與變更

| 物件 | 內容 | 備註 |
|---|---|---|
| 新表 `most_wcubs` | `id` uuid pk、`worksheet_id` fk→`most_worksheets`（CASCADE）、`label` text（`wcubN`）、`atomic_split` bool 預設 false、時間戳；唯一 `(worksheet_id, label)` | 每個出現在 `level_entries.worker_cub` 的標籤一筆；沒標可分的也建（`atomic_split=false`），讓 wcub 有實體 |
| 新表 `most_wcub_sets` | `id`、`wcub_id` fk（CASCADE）、`set_kind` text、`quantity` int（≥1）；唯一 `(wcub_id, set_kind)` | 套別層級的 Q 放這裡，「同套別 Q 相同」結構上不會不一致（ADR-045 D1） |
| `level_entries` 加欄 | `set_kind` text null、`member_kind` text null（CHECK ∈ `per_unit`／`once_per_person`）、`repeat_splittable` bool 預設 false、`repeat_split_mode` text null（CHECK ∈ `per_set`／`merged`） | 沿用 ADR-035 D7「LB 標記欄放 `level_entries`」，位置在 `models/v2/worksheet.py:211-219` 旁 |
| `level_entries.segment` | **保留**（ADR-011 加法演進）：畫面不顯示、存檔不寫新值、匯出不輸出；匯出前只讀它來發 `W_SEGMENT_IGNORED`（ADR-045 D6） | 後續 migration 才刪 |
| `wi_rows.frequency` | 不改欄位；語意依 Q2：建議存「總次數＝Q×f」 | 若 Q2 選 A／C 要改 `compute_table` 與守恆，範圍變大，屆時重估 |

### 1.2 migration 草案（**不跑**；編號以實作當時最新為準，目前最新是 `migrations/versions_v2/v2_0063_vocab_object_categories.py`）

```python
# migrations/versions_v2/v2_0064_splittable_wcub.py   （草案）
def upgrade():
    op.create_table(
        "most_wcubs",
        sa.Column("id", PG_UUID, primary_key=True),
        sa.Column("worksheet_id", PG_UUID, sa.ForeignKey("most_worksheets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("label", sa.Text, nullable=False),                       # 'wcub7'
        sa.Column("atomic_split", sa.Boolean, nullable=False, server_default=sa.text("false")),
        # created_at / updated_at：沿用 TimestampMixin 的欄
        sa.UniqueConstraint("worksheet_id", "label", name="uq_most_wcubs_worksheet_id_label"),
    )
    op.create_table(
        "most_wcub_sets",
        sa.Column("id", PG_UUID, primary_key=True),
        sa.Column("wcub_id", PG_UUID, sa.ForeignKey("most_wcubs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("set_kind", sa.Text, nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.CheckConstraint("quantity >= 1", name="quantity_pos"),
        sa.UniqueConstraint("wcub_id", "set_kind", name="uq_most_wcub_sets_wcub_id_set_kind"),
    )
    op.add_column("level_entries", sa.Column("set_kind", sa.Text))
    op.add_column("level_entries", sa.Column("member_kind", sa.Text))
    op.add_column("level_entries", sa.Column("repeat_splittable", sa.Boolean, nullable=False, server_default=sa.text("false")))
    op.add_column("level_entries", sa.Column("repeat_split_mode", sa.Text))
    op.create_check_constraint("member_kind", "level_entries", "member_kind IS NULL OR member_kind IN ('per_unit','once_per_person')")
    op.create_check_constraint("repeat_split_mode", "level_entries", "repeat_split_mode IS NULL OR repeat_split_mode IN ('per_set','merged')")
    # backfill：既有 worker_cub 標籤各建一筆 most_wcubs（atomic_split=false）
    op.execute("""
        INSERT INTO most_wcubs (id, worksheet_id, label, atomic_split, created_at, updated_at)
        SELECT gen_random_uuid(), worksheet_id, worker_cub, false, now(), now()
        FROM level_entries WHERE worker_cub IS NOT NULL AND btrim(worker_cub) <> ''
        GROUP BY worksheet_id, worker_cub
    """)

def downgrade():
    # 先 drop 兩個 CHECK 與四個欄，再 drop most_wcub_sets、most_wcubs（資料遺失：套別與可分旗標）
    ...
```

要點：CHECK 約束短名依 `naming_convention`（見 `worksheet.py` 的註解，避免 v2_0001 的雙前綴問題）；downgrade 會遺失套別，需在 PR 說明；不自動把既有 `segment` 轉成 wcub（Q10）。

### 1.3 連帶改動（資料一致性，容易漏）

| 位置 | 改什麼 |
|---|---|
| `worksheet_revision.py:75-100`（`content_hash_from_read`） | 雜湊要含 wcub 實體與套別、`level` 新欄；**只在有值時進雜湊**（同 `component_vocab_id` 的作法，ADR-040 V2），避免既有工時表的 hash 無故改變 |
| `worksheet_service.clone_worksheet`（`:702`）與另存新檔／SOP 版本 draft→published 凍結 | 複製 `most_wcubs`、`most_wcub_sets` |
| `worksheet_service.py:326`（`_LEVEL_COLS`）、`:479,553,773`（level 欄複製／輸出） | 加新欄 |
| `distance_service.py:517-518` | 同樣有 level 欄複製，加新欄 |
| 處理紀錄比對（ADR-041 §3，`_LEVEL_COLS`） | 新欄列入比對 |

## 2. API 與存檔（**M**）

依賴：1。

- `schemas/v2/worksheet.py`（`LevelFieldsIn`，`:24-26` 一帶）加 `set_kind`、`member_kind`、`repeat_splittable`、`repeat_split_mode`；`WorksheetSaveIn` 加 `wcubs: list[{label, atomic_split, sets:[{set_kind, quantity}]}]`（加法，舊 client 不帶則維持現狀；ADR-011）。
- `read_worksheet`（`worksheet_service.py:512`）輸出 `wcubs`、`lb_tags` 新欄。
- 存檔驗證（欄位層級，非匯出檢查）：`member_kind` 與 `set_kind` 只在可分 wcub 成員上有值；套別 Q 為整數 ≥1；`repeat_split_mode` 只在 `repeat_splittable` 時有值。錯誤走 ADR-034 的錯誤信封與語言感知契約（`src/ddm_v2/errors/registry.py`）。
- 前端 `level-system/api.ts` 型別同步（TypeScript strict，不用 `any`）。

## 3. 畫面（**L**）

依賴：2；文案與 Q2（f 的存法）。草案線框見 ADR-045 §d。

| 子項 | 檔案 | 大小 |
|---|---|---|
| 3.1 store：wcub 實體（`workerCubMeta` 由 `{seq}` 擴為 `{seq, atomicSplit, sets[]}`）、套別 CRUD、`createWcub` 不變 | `level-system/store.ts:11,123-130,168-169`、`logic.ts` | M |
| 3.2 hydrate／存檔轉換：由 `read_worksheet` 的 `wcubs` 還原，存檔寫回 | `LevelSystem.tsx`、`api.ts`、`store.ts` | M |
| 3.3 JobDrawer：「同一個人」下展開「可以分給多人」＋套別表＋成員種類選擇＋即時檢查 | `JobDrawer.tsx:71-80,120-127` 一帶、`jobsActions.ts:104-115` | L |
| 3.4 移除「freq>1 不可入同人組」**與「tool-held 擋 wcub」**：ADR-044 起投影層不讀詞彙類別、工具不影響匯出（`domains.yaml` `lb-projection`），tool-held 擋 wcub 已無匯出面的理由，`canAssignWcub` 整個不再擋這兩項（machine 另有檢查，見第 5 段）；`personBlocked` 文案、`store.ts:13,132` 的 `wcubError` 註解與 `logic.ts:36` 的 tool-held 偵測一併處理；若 Howard 要保留 tool-held 擋，須另寫理由（ADR-045 f 第 4 點） | `logic.ts:36,44-46`、`store.ts:13,132-137`、`JobDrawer.tsx:71-80` | S |
| 3.5 步驟層「重複可分」。**F>1 且 N>1 的兩選項（不預選）UI 標「Q3 決定後才做」**；Q3 決定前只做 F＝1 的重複可分，F>1 且 N>1 顯示「目前不能匯出」（ADR-045 D9）。SIMO 主列標重複可分的處理見 Q17 | `JobDrawer.tsx:305-307` 步驟標籤、`jobsModel.ts:19-29`（`StepTag`）、`jobs.ts:105-123` | M |
| 3.6 刪 `segment` 顯示與輸入；notice 對應更新 | `jobs.ts:112,122`、`JobDrawer.tsx:307`、`JobsFlow.tsx:229`、`notices.ts:12,16`、`AdvancedView.tsx:18` | S |
| 3.7 進階版 wcub 清單顯示可分旗標與套別摘要 | `AdvancedView.tsx:159-227` | S |
| 3.8 i18n 中英對稱（ADR-032）：新增字串與新 E／W 碼的使用者語言模板 | `shared/i18n/resources/zh-TW.ts`、`en.ts` | M |
| 3.9 e2e（Playwright）：標可分→設套別→存檔→匯出報告無錯；F>1 且 N>1：Q3 決定前＝一律被擋（`E_SPLIT_F_AND_N`）；「未選模式被擋」「兩選項匯出」**Q3 決定後才做** | `src/frontend/e2e/` | M |

3 總計 **L**（約 7–9 天，3.3、3.5 是主體）。

## 4. 匯出（投影層）（**L**）

依賴：1、2、P0.1、P0.2。

### 4.1 欄位增刪

| 欄 | 動作 | 位置 |
|---|---|---|
| `atomic_split`、`set_kind`、`member_kind`、`frequency` | 新增 | `emit.py:26-47`（`COLUMNS`）、`:52-75`（`LbTask`）、`:111-136`（`to_row`） |
| `qty_scope`、`duration_basis`、`segment` | 刪 | 同上；`models.py:47-58` 的 `ProjectionTags.segment` 保留於輸入但不輸出 |
| `freeze_worker_count` | 依 LB 定義（Q8） | 同上 |
| `CONTRACT_VERSION` | `most-lb-csv-v2.0`；旗標切換時兩版並存（見下「旗標雙版」） | `emit.py:19` |
| 欄位 JSON | 兩份並存：`lb_task_csv_columns.json`（v1.3，20 欄，凍結不動）＋新增 `lb_task_csv_columns.v2.json`（重抄 LB 新版，含 LB 來源 commit） | `tests/contract/lb/`、`test_lb_projection_contract_freeze.py` |

**旗標雙版（ADR-045 D8）**。現有 invariant：版本字串的唯一權威是 Spec 標題，`emit.CONTRACT_VERSION`、匯出報告、fixture `contract_version`、freeze test 四處必須與之相等（Spec §10）。做法：

1. `emit.py` 保留 v1.3 與 v2.0 兩組 `COLUMNS`、`CONTRACT_VERSION`，依旗標（環境變數，預設 v1.3）選用；不以單一匯入時變數決定。
2. freeze test 參數化：`(version, columns_json)` 兩組各跑一次，逐字比對 `COLUMNS`、`CONTRACT_VERSION`、報告 `contract_version`；`test_contract_version_is_v1_3` 保留為 v1.3 那組。
3. Spec 標題只有一個：旗標未切換時標題仍是 v1.3，v2.0 內容放在附節；切換 PR 才把標題、預設旗標改為 v2.0，v1.3 測試改為旗標回退路徑。切換前旗標設 v2.0 的匯出，報告版本與標題不等：只限測試與真機驗證，正式環境不得打開（以測試固定）。
4. fixture：v1.3 黃金檔不動（旗標預設的回歸）；v2.0 另放新黃金檔（見 7.1）。
5. 凍結版本切換後出哪一版：Q16。

**M（S 為欄位本身，M 為兩版並存的旗標與測試）。**

### 4.2 數量與自動包（**M**）

- `quantity.py:35-50`（`plan_quantity`）：新回傳形狀（`auto_wrap`｜`plain_quantity`｜`baked`），整數 `F>1` 的分派見 ADR-045 §b。
- 刪 `normalize_group_quantities`（`quantity.py:53-89`）與 `W_SEGMENT_SPLIT_BY_QUANTITY`。
- `mappers.py:47-56`（`group_id`）：移除 `quantity>1` 分支，改依「合成 wcub／可分 wcub 無 cub」合成；新增 `atomic_id` 對合成 wcub 回 `9000+seq_no`（`mappers.py:59-66`）。
- `errors.py:51`：`W_AUTO_GROUP_FOR_LOT` → `W_AUTO_WCUB_FOR_QUANTITY`。

### 4.3 decompose 重建（**M**，新檔 `lb_projection/tmu.py`）

- 參考 `git show 312a311:src/ddm_v2/lb_projection/tmu.py`（`312a311` 是刪除該檔的 commit `612c458` 的 parent）。保留 `repeat_block`（改 R 候選格為引擎可 repeat 的格：GM＝{2,5}、CM＝{2,3,4,5}）、`decompose_engine`（`compute_cycle` 重算單次）。三桶都乘 `rs.multiplier`；容差 0.001 TMU。
- 舊 `NONLINEAR` 判斷鍵過期（`hand_cm／foot_cm`），改用規則集 `kind in M_COMPANION_KINDS`（`calculate.py:164`）。新增 `manual_override` 落在 R 內 → `E_REPEAT_OVERRIDE`。
- 規則集在 `export_service._project`（`:115-132`）依 `most_cycles.rule_set_id` 取，預算 `RepeatPlan` 放進 `ProjectionRow`（新欄；`models.py:61` 起的 `ProjectionRow` 是 `extra="forbid"`）。投影層仍不 import DB。
- 只對 `repeat_splittable=true` 的 motion 跑；其餘維持併進 `duration`。

### 4.4 節點展開與編號（**M**）

- `precedence.py:127-145`、`:174-196`：節點由「一個 motion」改為「一個 motion 的 1–3 個 part」；chain 內 `pre→rep→post` 邊；外部邊接首尾（入邊接 `pre`、出邊接 `post`）。
- `_kahn_number`（`precedence.py:174-196`）：三個 part 共用 `seq_no` 與 `wi_row_id`，節點鍵改為 `(wi_row_id, part)`，優先序由 `(seq_no, wi_row_id)` 改為 `(seq_no, part_order, wi_row_id)`（`pre`＝0、`rep`＝1、`post`＝2），回傳 `{(wi_row_id, part) → task_id}`；`indeg`／`succ`／`order` 同改鍵。否則三個同 id 節點互相覆蓋，且 `pre→rep→post` 的 `task_id` 不保證遞增。
- `project.py:62-94`：逐 part 組 `LbTask`；`source_wi_row_id` 共用（Q1）；`task_id` 仍由 Kahn 保證前置小於自己。
- `report.py:27,34`：`task_by_wi` 改 list；`rows[].task_ids` 填全部。
- `export_service.projected_quantities`（`:151-165`）：同 id 多列取 `per_unit` 列的 Q，加斷言各列 Q 相同。

### 4.5 SIMO 與自動包、重複可分的交互（**S**）

- SIMO 從屬列（`simo_group_id`）：不輸出、不展開、不自動包，維持現況與 `W_SIMO_COLLAPSED`；守恆左右兩邊都不算（`validator.py` 的 `_check_tmu_conservation` 已排除）。
- SIMO 主列：可自動包；標「重複可分」的處理待 Q17（MOST 建議擋 `E_SPLIT_REPEAT_IN_SIMO`）。
- 自動包與重複可分互斥：標了重複可分的 motion 自成合成 wcub、不再自動包；F>1 且 N＝1 等同未標，走自動包（ADR-045 f 第 2 點）。
- 測試：SIMO 從屬＋F>1、SIMO 主列＋F>1、SIMO 主列＋重複可分、重複可分＋F>1 且 N＝1 各一。

### 4.6 合計

4 為 **L**（約 8–10 天）。內部順序：4.1 ← P0.1；4.2 ← 1；4.3 ← 4.2；4.4 ← 4.3；4.5 ← 4.4。

## 5. 檢查（**M**）

位置：`lb_projection/validator.py`、`errors.py`、`src/ddm_v2/errors/registry.py`（ADR-034）；文案走 i18n 雙語（ADR-032）。依賴：1、4。

### 5.1 ADR-058 第 7 點八條 → E 碼草案

| # | ADR-058 第 7 點 | E 碼（草案） | 狀態 |
|---|---|---|---|
| 1 | `quantity>1` 只出現在 wcub 裡（不在 wcub 的由自動包處理） | `E_QUANTITY_OUTSIDE_WCUB`（護欄，正常路徑不會觸發）；machine／General 且 F>1 沿用 `E_MACHINE_QUANTITY`（`validator.py:213-217`）、`E_GENERAL_QUANTITY`（`:300-304`） | 新＋沿用 |
| 2 | 同一 wcub、同一套別 `quantity` 相同 | `E_SPLIT_SET_QUANTITY_MISMATCH`（護欄；資料模型已讓套別只有一個 Q）。**`E_ATOMIC_PLAIN_QUANTITY_MISMATCH`（不可分 wcub 內 Q 不一致）是 MOST 自訂，不是 ADR-058 的**：ADR-058 第 1 點說不可分 wcub 成員 `quantity>1` LB 不擋；待 Q14／Q5，LB 不拒收就改警告 | 新（`E_SPLIT_SET_…` 為 ADR-058 第 7 點）＋MOST 自訂（待 Q14、Q5） |
| 3 | 每個套別至少一個 `per_unit` 成員 | `E_SPLIT_SET_NO_PER_UNIT` | 新 |
| 4 | `once_per_person` 的 `frequency` 是 1 | `E_SPLIT_ONCE_FREQUENCY`（來源：`wi_rows.frequency≠1`；Q2 選 B 時）。**ADR-058 第 2 點例子該欄空白、第 7 點寫「是 1」，輸出空白或 1 待 Q15** | 新（待 Q15） |
| 5a | 可分 wcub 在單一 cub 內 | 擴充 `E_ATOMIC_CROSS_GROUP`（`validator.py:201-205`）；成員無 cub 的處理待 Q6（合成，則不報；不合成，則 `E_SPLIT_NO_CUB`） | 沿用＋新 |
| 5b | 可分 wcub 沒有 machine | `E_MACHINE_IN_ATOMIC`（`validator.py:196-200`）沿用，訊息要涵蓋可分。**現行對所有 wcub 擋 machine，ADR-058 只要求可分 wcub；擴到不可分是 MOST 自訂（Q14）** | 沿用（MOST 自訂部分待 Q14） |
| 5c | 可分 wcub 沒有 General | `E_GENERAL_IN_GROUP`（`validator.py:296-297`）已涵蓋 | 沿用 |
| 5d | `offline` 一致 | `E_OFFLINE_INCONSISTENT`（`validator.py:206-207`） | 沿用 |
| 6 | 同一 wcub 的 `atomic_split` 一致 | `E_SPLIT_FLAG_MIXED`（護欄；旗標在 wcub 層，結構上一致） | 新（護欄） |
| 7 | 不可分 wcub 的列不帶 `set_kind`／`member_kind`、`frequency` 空白或 1 | `E_ATOMIC_PLAIN_SPLIT_FIELDS`（護欄） | 新（護欄） |
| 8 | 組內前置邊順著列序 | `E_TASK_GRAPH_INVALID`（`reason=predecessor_not_smaller`，`validator.py:114-115`）已涵蓋；加測「組內」例子 | 沿用＋測試 |

### 5.2 MOST 側其他檢查

| 碼（草案） | 觸發 | 來源 |
|---|---|---|
| `E_SPLIT_MEMBER_KIND_MISSING` | 可分 wcub 成員沒選套別或種類，或套別不存在 | 資料模型 |
| `E_SPLIT_SET_Q_INVALID` | 套數非整數或 <1 | Q11 |
| `E_SPLIT_FREQ_NOT_DIVISIBLE` | Q2 選 B 時，`frequency` 不能被 Q 整除 | Q2 |
| `E_SPLIT_FRACTIONAL_FREQUENCY` | 重複可分的 motion 的 F 非整數 | Q4 |
| `E_SPLIT_MODE_REQUIRED` | F>1 且 N>1 的重複可分 motion 沒選模式。**Q3 決定後才啟用** | ADR-045 §e、Q3 |
| `E_SPLIT_F_AND_N` | **D9 暫行守衛**（覆蓋 ADR-058 第 3 點）：Q3 決定前，F>1 且 N>1 一律擋；Q3 決定後撤銷或只留給被決定為「不可匯出」的模式 | D9、Q3 |
| `E_SPLIT_REPEAT_IN_SIMO` | SIMO 主列標重複可分（待 Q17） | Q17 |
| `E_ATOMIC_PLAIN_QUANTITY_MISMATCH` | 不可分 wcub 內成員 Q 不一致（**MOST 自訂**，不是 ADR-058；待 Q14／Q5） | Q14、Q5 |
| `E_SPLIT_REPEAT_IN_WCUB` | 重複可分的 motion 同時屬於 IE 建的 wcub | Q13 |
| `E_REPEAT_MIXED`／`E_REPEAT_NONCONTIGUOUS`／`E_REPEAT_NONLINEAR` | 重複可分 motion 的 slot 結構不能線性拆 | 舊 `tmu.py` 復活 |
| `E_REPEAT_OVERRIDE` | `manual_override` 落在重複區塊內 | 新 |
| `E_TMU_DECOMPOSITION` | 三桶加總與 `total_tmu` 不符（護欄） | 舊碼復活 |
| `E_ATOMIC_ID_RESERVED` | IE wcub 編號 ≥9000 | ADR-045 §b |
| `W_AUTO_WCUB_FOR_QUANTITY` | 自動包成可分 wcub（取代 `W_AUTO_GROUP_FOR_LOT`） | 第 4 點 |
| `W_SEGMENT_IGNORED` | 資料裡有 `segment` 值但不再輸出（匯出前只讀它來發這則警告，不擋、不影響輸出；D6 同） | D6、Q10 |
| `W_SPLIT_TMU_DELTA` | Q3 若選接受差額（不同套字面、或併成一次處理）：守恆有 `(F−1)(pre+post)` 的差額 | Q3 |

### 5.3 移除／改寫

- 移除：`E_ATOMIC_QUANTITY`（`validator.py:189-195`）、`E_SEGMENT_CROSS_GROUP`（`:158-187` 內的 segment 區塊）、`_check_group_output_consistency`（`:258-287`）、`W_SEGMENT_SPLIT_BY_QUANTITY`、`W_AUTO_GROUP_FOR_LOT`。
- 改寫：`_check_tmu_conservation`（`:72-89`）改用每列乘數公式與容差 `Σ 0.5×mult(列)`（ADR-045 §c；per_set 重複段乘數 F·N，Q3 決定前 F>1 且 N>1 已被 D9 擋，所以公式的 F>1 且 N>1 分支先寫成測試、不上線）。
- 前端 `AdvancedView.tsx:18` 的 E 碼清單、`notices.ts`、`zh-TW.ts:1939,1956,1960` 同步。
- 測試規則（沿用 ADR-044 A 段關卡）：每條新檢查有單元測試——會擋的例子＋不會擋的例子。

## 6. 回寫（**M**，可延後）

依賴：LB 回寫 v2 契約（L3.5）；Q9。MOST 目前不依賴回寫運作（ADR-036），所以可晚於匯出上線，但上線前要讓 v2 快照不被誤判為「件數不符」（ADR-045〈上線〉）。

- `lb_writeback_service.py`：`RowPlacement` 加 `member_kind`、`set_kind`、`frequency`（`:90-99`）；`_parse_qty_scope`（`:239`）改為 optional 相容舊快照；`_motion_units`（`:389-405`）改為取 `per_unit` 列的 `units`（無 `member_kind` 時退回推算）；新增 `executions＝套數×frequency` 的顯示值；`diff` 件數比對（`:456-478`）的 `expected_n`＝Q（套數），語意改為「套數」；`units_degraded` 的 `setup_not_one` 理由退役。
- `aggregate`（`:352-386`）本來就依 `source_wi_row_id` 聚合，不改。
- `models/v2/lb_writeback.py`：快照列存新欄（加法；舊快照維持）。
- 前端 `level-system/WritebackPanel.tsx`、`api.ts:118`：顯示「每人幾套」。
- 測試：`tests/unit/test_lb_writeback_service.py` 加 v2 payload fixture（三列同 id、`once_per_person` 列 units 為空或 1 兩種）。

## 7. 測試與驗收（**M**）

依賴：4、5；真機驗收依賴 LB 新版可跑。

### 7.1 單元／契約

| 項目 | 內容 |
|---|---|
| 表頭凍結 | `test_lb_projection_contract_freeze.py` 參數化，對 v1.3 與 v2.0 兩份欄位 JSON 各逐字比對（D8） |
| **既有黃金檔重產** | `docs/lb-integration/fixtures/server_node_tasks.expected.csv` 與 `server_node_hints.expected.json` 要重產：`server_node_worksheet.json` 有 `frequency` 8 的列（兩列），v2.0 會觸發自動包（`atomic_split=1`、`quantity=8`、`frequency=1`、`member_kind=per_unit`、合成 `atomic_group`／`group`），且欄位增刪使每列都變。v1.3 黃金檔保留為旗標回退路徑的回歸；v2.0 另放新黃金檔。重產要逐列人工核對（`test_lb_projection_golden.py`、`test_lb_projection_hints.py`），不得只把輸出貼回去 |
| ADR-058 第 9 點例子 | 把例子 CSV 當 `docs/lb-integration/fixtures/` 的新 fixture，投影結果逐字相同（`golden` 測試） |
| 自動包 | `F>1` 無 cub、有 cub、在不可分 wcub、machine、General、非整數 F 各一；SIMO 從屬／主列各一 |
| 編號 | 三個 part 共用 `seq_no` 時 `pre→rep→post` 的 `task_id` 遞增；`_kahn_number` 新優先序 |
| decompose | `F=1,N>1` 守恆；`E_REPEAT_MIXED`／`NONCONTIGUOUS`／`NONLINEAR`／`OVERRIDE` 各會擋與不會擋；`multiplier≠1` 的規則集守恆；G 格 repeat |
| 守恆 | 每列乘數公式與容差 `Σ 0.5×mult`；F＝1、N>1 精確；F>1 且 N>1 先測 D9 擋下，Q3 決定後再補兩模式 |
| 回歸 | 既有黃金 GM=28／CM=29（`scripts/core_logic/run_all.py`，動到引擎周邊必過）；`tests/unit` 與 `tests/integration` 分開跑（同名 `test_search.py` 會 basename 衝突，AGENTS.md） |
| 檢查碼 | 5.1、5.2 每個碼：擋例＋放行例 |

### 7.2 用 LB 新版實跑（沿用 `scripts/lb_v13_probe.py` 流程）

1. 在 MOST venv 產 CSV：`PYTHONPATH=src .venv/bin/python scripts/lb_v13_probe.py emit OUTDIR [--db-url … --worksheet UUID …]`。**新增 synthetic 案例**：可分 wcub（兩套別）、F>1 自動包（有 cub／無 cub）、重複可分（`F=1,N>1`；F>1 且 N>1 依 Q3）、不可分 wcub＋`quantity>1`、machine／General 並存。腳本擴充後建議改名（例 `lb_probe.py`）或加 `--contract v2`，保留 v1.3 路徑直到切換完成（S）。
2. 在 LB venv 對 **LB 新版 master（含 ADR-058 落地）** 跑 `LB_REPO_DIR=<LB 新版 worktree> <venv>/bin/python scripts/lb_v13_probe.py check OUTDIR/*.csv`：
   - `CSVService.process_uploaded_file`（上傳解析，含新拒收句）
   - `read_problem_from_csv` → `validate_quantity_contract` → `GroupValidator.validate／validate_atomic_groups`（LB 的可分組規則）
   - `extract_general_tasks`
   - 站號檢查（同 `group` 的 `fixed_station`）
   - **新增**：求解前檢查 ＋ 一次小型求解，確認可分 wcub 實際能分給兩人、每人連續。
   零拒收才算過。LB 新版尚未落地前，只能用 LB ADR-058 文字做預檢，**不算驗收**。
3. 真實工時表：`--db-url` 對一份有 `frequency>1`、有 slot repeat 的實際 SKU 版本跑，確認自動包結果與 IE 預期一致（Howard 抽查）。
4. 舊版相容：旗標切回 `v1.3` 時輸出與現在逐字相同（回歸）。

### 7.3 瀏覽器驗收

照 `docs/roadmap/browser-acceptance-checklist.md` 的格式新增條目：標可分→設套別→匯出無錯；F>1 且 N>1 沒選模式被擋；既有 wcub 工時表開啟不變；`segment` 不再顯示。

## 8. 文件（**S–M**）

- `MOST_LB_DATA_CONTRACT_SPEC.md`：旗標切換前，v2.0 內容放附節、標題不動；切換 PR 才把標題升 `most-lb-csv-v2.0`（ADR-045 D8）；§2、§3.2、§3.4（整節改寫）、§6、§7、§8.1、§10；`docs/lb-integration/MOST_LB_CSV_V1_3_FOR_LB.md` 另出 v2.0 對齊說明給 LB。
- ADR-044 追記「被 ADR-045 取代的部分」；ADR-036 追記 D6 件數；ADR-043 §4 追記「已凍結版本匯出不變」的例外（待 Q16）；ADR-045 狀態改 accepted。
- `docs/agent-team/domains.yaml` 的 **`lb-projection` 領域 invariants**（切換 PR 與 ADR-045 核可後逐條改，由 `most-doc-sync` 在 Howard 核可後動）：

| # | 現行 invariant（`domains.yaml`） | 要改成 |
|---|---|---|
| 1 | 「CSV 20 欄名與順序凍結（`most-lb-csv-v1.3`…）」 | 旗標切換前並列 v1.3（20 欄）與 v2.0（欄數、欄序以 LB 新版 `TASK_CSV_COLUMN_DEFS` 為準，P0.1）；切換後只留 v2.0。新增 `atomic_split`、`set_kind`、`member_kind`、`frequency`，刪 `qty_scope`、`duration_basis`、`segment`；`freeze_worker_count` 去留待 Q8。複本檔改為兩份（`lb_task_csv_columns.json`、`.v2.json`） |
| 2 | 「黃金 fixture 投影後與 server_node_tasks.expected.csv 逐位元相等（tasks_out=24，一個 motion 一列，ADR-044）」 | `tasks_out=24` 是 v1.3 黃金檔的列數。v2.0 的自動包不增列、重複可分才增列（一個 motion 最多三列）：若黃金 fixture 不加重複可分案例，列數仍是 24 但欄與值全變；加了就是新數字。改寫為「v1.3 黃金檔 tasks_out=24（旗標回退路徑）；v2.0 黃金檔 tasks_out=<新值>，一個 motion 一列，重複可分的 motion 為 2–3 列」，並註明兩份黃金檔 |
| 3 | 「回寫件數…該 motion 帶 units 的列有 qty_scope 就取 cyclic 列…比對基準是 MOST 投影 quantity Q（不用 frequency）」 | `qty_scope` 退役後取 `per_unit` 列（無 `member_kind` 時退回各列最大值＋`inferred_max`）；比對基準仍是投影 `quantity` Q，語意改為「套數」；`once_per_person` 列的 `units` 不參與（Q9）；同 `source_wi_row_id` 多列要聚合（X7） |
| 4 | 「匯出前檢查碼（…`E_TASK_GRAPH_INVALID`（`params.reason`：…`group_mixed_quantity`／`group_mixed_duration_basis`）、…）」 | 刪 `group_mixed_quantity`、`group_mixed_duration_basis`（隨 `_check_group_output_consistency` 移除）；刪 `E_ATOMIC_QUANTITY`、`E_SEGMENT_CROSS_GROUP`；新增計畫 5.1、5.2 的碼（含 `E_SPLIT_*`、`E_REPEAT_*`、`E_ATOMIC_ID_RESERVED`，`E_ATOMIC_PLAIN_QUANTITY_MISMATCH` 待 Q14）與 `W_AUTO_WCUB_FOR_QUANTITY`、`W_SEGMENT_IGNORED`、`W_SPLIT_TMU_DELTA`；`E_MACHINE_IN_ATOMIC` 範圍依 Q14；每個新碼有「擋＋不擋」成對測試（`test_lb_projection_validator_pairs.py`） |
| 5 | 「回寫 payload 驗證失敗（…`qty_scope` 值域…）→ 整份 422」與「回寫的聚合／diff 重算…（placements 無 qty_scope）」 | `qty_scope` 值域檢查改為 optional（舊快照仍帶、`lb-most-writeback-v2` 不帶，Q9）；v2 payload 新增 `member_kind`、`set_kind`、`frequency` 的值域檢查（值域待 LB）；聚合與 diff 對快照重新 parse 的原則不變 |
| 6 | 「已凍結版本的 LB 匯出結果不變，由 `tests/contract/lb` 把關」（該條在 tool-held 那一條末） | **被升版打破，待 Howard 決定（Q16）**：(A) 升版例外，凍結版本重新匯出也改 v2.0，條文加例外與日期；(B) 凍結版本保留 v1.3 匯出，條文改為「凍結版本固定出 v1.3，由 `tests/contract/lb` 把關」，並永久保留 v1.3 路徑 |
| 7 | 「`anchors`／`keywords`」含 `normalize_group_quantities`、`qty_scope`、`segment` | 刪過期錨點（`normalize_group_quantities` 隨函式移除），加 `auto_wrap`、`atomic_split`、`set_kind` |

- `DOC_REGISTRY.md`（本計畫已改名為 `docs/roadmap/adr-045-implementation-plan.md`，登錄與 ADR 連結已同步）、`decisions.log`（只由主 context 追加）。
- 跑 `python3 scripts/docs_check.py`；動到 agent 設定才需 `check_agent_config.py`。

## 9. 相依與順序

```
P0.1 LB 欄位定稿 ─────────────┐
P0.2 Q1/Q2/Q3 決定 ──┐        │
P0.3/P0.4 量測 (S)   │        │
                     ▼        ▼
         1 資料模型 (L) ──► 2 API (M) ──► 3 畫面 (L) ─┐
                     └────► 4 匯出 (L) ──► 5 檢查 (M) ─┼─► 7 測試與驗收 (M) ─► 同版上線（Q12）
                                          └─► 6 回寫 (M，可延後)
                                                          8 文件 (S–M，隨各段）
```

- 1 → 2 → 3 是一條線；1 → 4 → 5 另一條；3 與 4 可並行（兩人）。
- 7.2 的真機驗收要 LB 新版可用；LB 批 1（契約）可早於其批 2、3（求解），但「實際分給兩人」要等批 2。
- 上線：兩邊同版（ADR-045〈上線〉）；MOST 以旗標先合併，不阻擋切換前的主線。

## 10. 工作量總估

| 段 | 大小 | 估計人天（推論） |
|---|---|---|
| P0 量測 | S×2 | 1 |
| 1 資料模型 | L | 5–6 |
| 2 API 與存檔 | M | 3 |
| 3 畫面 | L | 7–9 |
| 4 匯出 | L | 8–10 |
| 5 檢查 | M | 3–4 |
| 6 回寫 | M | 3（可延後） |
| 7 測試與驗收 | M | 4–5 |
| 8 文件 | S–M | 2 |
| **合計** | | **約 36–43 人天；不含回寫約 33–40**（單人約 7–9 週；兩人並行約 4–5 週） |

這與 LB 變更清單對 MOST 的估算（3 個 L＋3 個 M＋1 個 S）同量級；本計畫比它多出 decompose 的規則集接入、`content_hash`／複製／處理紀錄的連帶改動、旗標雙版並存，所以人天較高。**這些數字是讀碼推論，沒有試做；Q2、Q3 的決定會讓 1、4、5 的範圍上下浮動各約一成到三成。**
