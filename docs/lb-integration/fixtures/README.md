# LB 投影黃金 fixture

| 檔 | 用途 |
|---|---|
| `server_node_worksheet.json` | 投影層**輸入**：一份 server node 組裝 worksheet 的 24 個 motion（`total_tmu`、frequency、Level System 標註、LB 標記）。形狀＝`ProjectionRow`（實作書 WP2）。v1.3（ADR-044）起不帶 `vocab`、`object_vocab`、`tool_vocab`、`slot_tmus`、`repeat_counts`、`lb_tags.merge_lock`／`splittable`（投影層不再讀它們）。 |
| `server_node_tasks.expected.csv` | 投影層**期望輸出**：24 列 × 20 欄，`\n` 換行、UTF-8 無 BOM。實作必須逐位元相同。v1.3（2026-12-21，ADR-044）：一個 motion 一列（原 5 個拿工具的 motion 各拆 3 列，34 → 24 列），拿掉 `adjustable`／`tool_id`／`tool_action`／`divisible` 4 欄（24 → 20 欄）；Σ 2 603.445 TMU ＝ 93 724 ms 不變。v1.2（2026-12-17）起表頭欄序對齊 LB 上傳格式（`p2`→`freeze_worker_count`、`general_role` 在 `role_type` 前）。 |
| `server_node_hints.expected.json` | 黃金 hints 快照（ADR-035 D10 B4）：`build_report` 對本 golden 產出的 `hints[]`（確定性提示，§7.2）。首次由 agent 產出經 User 過目後鎖定；v1.3 起為空 `[]`（`H_TOOL_DECOMPOSED` 已隨工具拆列移除）。machine 三列（L2/N2/P2）已回答，故無 `H_MACHINE_TIME`（只在未答時問）。 |
| `writeback_sample.json` | LB 回寫消費（ADR-036）**輸入 fixture**：`lb-most-writeback-v1` payload，34 列（24 個 `source_wi_row_id`；**v1.2 時代的快照**，同一個工具 motion 三列。ADR-044 後 MOST 一個 motion 一列，但 DB 裡的舊快照仍是這個形狀，所以這份 fixture 與聚合邏輯照留，不重產），**34 列都有 `qty_scope` 這個 key**（Q=1 的列值為顯式 `null`）。**由 LB 端實跑產生，逐位元複製、不得編輯**（來源 repo `line-balance_stream-weaver_v2`、commit `106bf14`、原路徑 `test/backend/integration/fixtures/most_integration/writeback_sample.json`）。sha256 `c38b03dfb6577ed9c4177a72c5ac95a9f543ebb83dba66d691d65a97f0c0c9b3`、ortools `9.14.6206`。 |

## writeback_sample.json 的產法與 sha256（LB `106bf14` 起已決定性化）

**產法**：LB `scripts/gen_writeback_sample.py`，以黃金複本結果呼叫 writeback 端點。LB 於 `106bf14` 把產生器
決定性化——固定 seed、`SOLVER_NUM_SEARCH_WORKERS=1`（且設在任何 src 模組載入前，config 在 import 期讀 env）、
固定 time limit、凍結 `generated_at`；五次重生一致。

**比對 sha256 時的三個坑（都來自 LB 端的檔頭說明，照抄以免重踩）**：

0. **有一支測試會驗這個 sha**（`tests/unit/test_lb_writeback_service.py::test_vendored_fixture_is_the_pinned_lb_artifact`，
   連同 34 列與 3／2／29 的 `qty_scope` 分布）。它紅了代表有人動過這份檔案——**正確的反應是刻意更新
   README 與該測試的常數，不是重跑產生器把它弄綠**。
1. **檔尾沒有換行**。sha256 是對「寫進檔案的位元組」算的（`write_bytes`，不經 newline 轉譯）——任何
   end-of-file-fixer 補一個 `\n` 就會對不上。本 repo 目前無 pre-commit hook（2026-09-21 確認）。
2. **對不上時頭號嫌疑是 ortools 版本**（LB `requirements.txt` 只寫 `ortools>=9.7.0`）。換一個 CP-SAT build，
   即使單 worker 也可能回一個不同的等價最優解，故產生器會一併印出版本；本版為 `9.14.6206`。
3. **求解從未在 time limit 前跑完**（10／25／60 秒三檔的 wall time 都等於上限）。決定性靠的不是「跑完」，
   而是 incumbent 在前 10 秒內就定下來（三檔同 sha256，安全邊際 ≥6 倍）。真正與機器負載無關的旋鈕是
   CP-SAT 的 `max_deterministic_time`，LB 端目前未接——**這代表決定性是經驗性的，不是結構保證**。

**被取代的版本**：~~sha256 `6a57d0a2…`、來源 commit `aac992f`、分支 `feature/most-integration-phase2`~~
（2026-09-21 取代）。該版尚無 `qty_scope`，且求解未決定性化；其「根因與修正」紀錄留在下一節。

**決定性化的副作用（vendor 時必須一起改測試）**：求解結果本身變了——12 個 task 的 `station_index` 與
`workers` 與舊版不同（黃金三列 task 13/14/15 由 `W-2-0`／station 2 變為 `W-0-0`／station 0）。
`units` 數值未變（1／8／1）。任何釘住 worker id 或站號的斷言都要跟著更新。

## writeback_sample.json 情境覆蓋（34 列，24 個 source_wi_row_id）

- 頂層 `unattended_machine_policy=free`／`_source=persisted`。
- **general 列已回寫**（seq1 take_unit，單站）。**根因與修正（歷史）**：`84f9689` 版（33 列）不含 general 列——
  LB 的 general 為求解後插回、取得新 task id，但 `source_wi_row_id` 在插回鏈遺失，導致回寫略過；
  LB `aac992f`（保留 re-inserted general 的 `source_wi_row_id`，ADR-023 D8/D11）修正後重生。
- **`qty_scope` 覆蓋**（`106bf14` 起）：3 列 `cyclic`、2 列 `setup`、29 列 **顯式 `null`**。
  注意措辭：這份 fixture 是 **34 列都有這個 key**、Q=1 的列值為 `null`——不是「不輸出該欄」。
  MOST 的 parser 對「缺欄」與「顯式 null」一視同仁（都是 `None` → 走推算退路），兩種都要有測試覆蓋。
  黃金三列（task 13/14/15，electric_driver repeat 8）為 `setup`／`cyclic`／`setup`，units 1／8／1
  → 件數取 cyclic 列＝**8**（確定值，`units_source="cyclic"`）。
- **不帶頂層 `export_warnings`**：該欄 LB 於 `bb0d340`（晚於 `106bf14`）才實作，故這份 fixture 沒有。~~MOST 端也尚未消費（已知限制見實作書 §7 (h)）。下次 re-vendor 會開始帶——parser 忽略未知頂層欄位，不會因此壞掉。~~ MOST 自 2026-09-22 起消費此欄（實作書 §2 B4-6）：缺 key＝舊 LB（`present=false`，不是「沒事」），所以這份 fixture 只覆蓋「不知道」那條路徑；「有此欄」的路徑由合成資料（單元／整合測試與 `writeback-line-view.spec.ts` 注入）與真機端到端（三欄在且為空）覆蓋。下次 re-vendor 會開始帶，屆時走 `present=true`。
- 工具 episode 三列（acquire/use/release，同站同 worker）：5 組 `source_wi_row_id` 各 3 列。
- offline 列（`line_index`/`station_index=null`、`workers=[]`）。
- Q>1 `units` 列（`[{worker, units}]`）。
- 本版 general 為 take_unit 型、**單站**；general 多站不標 cross_station（ADR-036 D6）由合成資料測試覆蓋。


## 這份 fixture 證明什麼

- 兩個乘數同時存在：WI-G/H 用 `frequency=8`（→ 1 列 Q=8 cyclic），WI-I 用 slot `repeat_count=8`（→ 1 列 Q=1，repeat 已算進 `duration` 6 840 ms）。
- ADR-044：5 個拿工具的 motion（scanner ×2、electric_driver、torque_driver ×2）與一般 motion 一樣一列，沒有工具欄與 `pick`／`put`／`setup`。
- 分層 DAG：L1={B(offline), C}，L2 六個平行入口（D、sub2、cub40、sub3、cub10、cub11），L3={O}，L4=sub5；巢狀 cub30 ⊂ sub2 以 seq_no 定位在 F 之後。
- 標記全覆蓋：general（A，`general_role=take_unit`，`action` 命中 LB 字典 `from cart`／`onto conveyor`）、offline（B）、cub only（10）、wcub only（20）、cub+wcub（11/21）、segment（dimm/screw）、station_pin（6）、role machine（L2/N2/P2）。
- TMU 守恆：Σ MOST eff = 2 603.445 TMU = 93 724 ms = Σ LB（一人做）；`test_golden_tmu_conservation` 鎖住。
- cub 內混 Q 的 segment 改寫（§3.4）不在這份 golden（各 group 的 Q 一致），見單元測試。
- LB 端實跑（v1.3 之前）：2026-09-11，LB @ 8ed7911，reader、`validate_quantity_contract`、`GroupValidator`、`is_general_candidate`（task 1 → TRANSPORT）、`detect_merge_candidates` 通過。**已作廢的部分**：合併候選偵測與 `adjustable`／工具欄已從 LB 移除；v1.3 的驗證改用 LB v1.3.0 的 `CSVService.process_uploaded_file`（見 ADR-044 實作追記）。

## 怎麼用

```python
fx = json.load(open("docs/lb-integration/fixtures/server_node_worksheet.json"))
rows = [ProjectionRow.model_validate(r) for r in fx["rows"]]
result = project_rows(rows)   # ddm_v2.lb_projection.project
csv_text = result.csv_text
assert csv_text == open("docs/lb-integration/fixtures/server_node_tasks.expected.csv", encoding="utf-8").read()
```

~~`slot_tmus` 在 fixture 內為靜態值；WP3 的引擎重算……「靜態路徑」／`test_lb_projection_engine_path.py` 兩路徑相等。~~ 已由 ADR-044 移除：沒有拆列就沒有 TMU 分解，投影只用 `total_tmu`（2026-12-21，依審查建議，Howard 授權）。

## 修改守則

- 改 fixture ＝ 改契約：任何欄值變動需同時更新 Spec §9 的數字，並重跑 LB 端驗證（`scripts/lb_projection_check.py --lb-repo <path>`，見實作書 WP10）。
- 不得為了讓測試變綠而改 expected CSV；先問「Spec 哪一條說應該這樣」。

## 變更紀錄
- 2026-09-12：每個 motion 的 `lb_tags` 新增 `action_type`（IE 標籤；Spec §6 優先序 ③）。expected CSV 不變。由 WP6 實作發現附錄 A 無法從結構碼推出 remove／test 等語意，架構師裁決標籤優先。
- 2026-09-12：修正 task 31 的 `predecessors`（移除傳遞冗餘邊 10→31；sub2 是單一 chain E→F→G→H，sink 為 12，Spec §5.5 要求傳遞縮減）。由 WP5 實作發現，架構師核可。LB 端驗證重跑通過。

- L2（seq 15）／P2（seq 23）`lb_tags.machine_unattended: true`、N2（seq 19）`false`（ADR-035 D10 §3.4；`role_type=machine` 需 CM∧x≥1∧unattended==true）。expected CSV 僅 task 29 role_type=human；hints 快照 = 3 條 H_TOOL_DECOMPOSED（machine 三列已回答）。
- 2026-12-21：ADR-044（`most-lb-csv-v1.3`）。輸入 fixture 拿掉 `vocab`、`object_vocab`、`tool_vocab`、`slot_tmus`、`repeat_counts`、`merge_lock`、`splittable`、`contract_version` 改 v1.3；expected CSV 重產為 24 列 × 20 欄（工具列合併成一列：WI-D／F／K／M 與 WI-I 各 1 列；task_id 重新編號；WI-I 的 `quantity` 由 8 變 1、`duration` 6 840 ms；其餘各列值不變）；hints 快照改 `[]`。`writeback_sample.json` 不動。
- 2026-12-21：General 列 `action` 加角色前綴（ADR-044 追記）；expected CSV 的 task 1 `action` 改為 `Take the unit from the cart: take chassis from cart onto conveyor`，其餘不變。
