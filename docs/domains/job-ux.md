# 領域索引：job-ux — 工序關係畫面（ADR-046）

## 一句話
使用者在畫面上建 group（cub，同站）→ 建 atomic group（wcub，同一個人一口氣做完）→ 拉線（做完才能做）；另有匯出、產線視角、LB 回寫、通知。舊的「作業版／進階檢視」（排編輯）已於 ADR-046 移除。

## 權威文件
- [ADR-046](../decisions/ADR-046-explicit-precedence-graph.md)（明確前置圖：模型、API、轉換腳本、前端行為）
- [MOST_LB_DATA_CONTRACT_SPEC.md](../lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md) §5.11、§8.1（explicit 模式的匯出語意與錯誤碼）
- [ADR-035 D10](../decisions/ADR-035-lb-projection-layer-and-motion-decomposition.md)（通知與白話句的來源）

## 程式入口
- 路徑：`src/frontend/src/features/level-system/**`（`LevelSystem.tsx` 外殼、`PrecedencePage.tsx` 主畫面、`PrecedenceCanvas.tsx`、`PrecedenceLeft.tsx`、`PrecedencePanel.tsx`、`RowAttrs.tsx`、`precedenceLogic.ts`（純函式）、`precedenceStore.ts`、`ExportPanel.tsx`、`LineView.tsx`、`WritebackPanel.tsx`、`Notices.tsx`、`notices.ts`、`store.ts`（動作設定 levelMap）、`logic.ts`、`api.ts`）
- graphify 錨點：`PrecedencePage`、`precedenceLogic`、`precedenceStore`、`ExportPanel`
- `graphify explain "<anchor>"` 展開。

## 吃哪些欄位／狀態
- `usePrecedenceStore`：模型（`edges`、`groupOf`、`atomicOf`）、位置（`layout`）、復原堆疊、`droppedAtomics`／`autoGroups`（讀舊資料時的處理計數）。
- 後端：`GET／PUT /worksheets/{id}/precedence`、`PUT …/precedence/layout`；動作的設定（離線、固定站、通用動作、機台）在 `useLevelStore.levelMap`，隨整份存檔。
- 預覽：`POST …/export/lb-report/preview`（dry-run）；報告與 CSV 走 `ExportPanel`。

## 不變量
見 `docs/agent-team/domains.yaml` domain `job-ux` 的 `invariants`（單一權威，本索引不重抄）。

## 測試與已知缺口
- 測試：e2e `precedence-logic.spec.ts`（純邏輯）、`precedence-ui.spec.ts`（畫面）、`level-jobs-golden.spec.ts`（黃金複本經畫面存成 explicit 後匯出等於 expected）、`level-jobs-f7.spec.ts`、`level-jobs-plaindiag.spec.ts`、`level-hydrate-tags.spec.ts`、`writeback-line-view.spec.ts`（回寫區塊顯示＋套用離線）。後端見 `tests/unit/test_precedence_graph.py`、`tests/unit/test_lb_projection_explicit.py`、`tests/integration/test_precedence_api.py`、`tests/integration/test_convert_precedence_script.py`。
- 缺口：~~無（剛落地，文件齊備）。~~ 回寫區塊（ADR-036 F2）：UI 尚未顯示件數不符／無法比對的警告，且 `GET latest` 的任何讀取錯誤都顯示「尚無結果」引導文案 → [BL-ENG-3](../BACKLOG.md)（把異常講成正常，三處同一類）；清單與細節見 [LB 回寫消費實作書](../lb-integration/LB_WRITEBACK_CONSUMPTION_IMPLEMENTATION_SPEC.md) §7。
