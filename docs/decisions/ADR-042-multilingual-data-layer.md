# ADR-042：資料面多語系（原文留原表、譯文集中、依使用者語系解析）

## 狀態

🟡 **proposed**（2026-12-18 起草，已經 i18n 領域審查一輪並修訂；待 Howard 核可）。實作排在上線後
（Howard 2026-12-18 選 C：先完成上線前功能，有時間再調整）。

- **關聯與修訂範圍**：
  - [ADR-032](ADR-032-bilingual-ui-and-data-label-layer.md)：**修訂 D3.3**（API 不再完全語言中立，見 §3）、**取代 D5 的「文字留在原欄 `_en`」**、
    **取代 I6 的欄位後綴對照**（改由 `locale.py` 單一定義語系清單）、**改寫 D6 待審清單的查詢**；D3.1（`app_users.locale`，NULL＝zh-TW）、
    D7（敘事平行樣板）、I3（`_en` 不進 TMU 路徑）、I4（敘事回放用 cycle 自己的規則版本）、I5（英文標籤唯一）**保留**。
  - [ADR-040](ADR-040-zone-first-parse-candidate-objects-bilingual.md) D4 與追記二（雙向翻譯、機器中文轉繁體）：規則保留，儲存位置改到譯文表。
  - [ADR-035](ADR-035-lb-projection-layer-and-motion-decomposition.md)：LB 匯出規則保留（§3.3）。
  - [ADR-011](ADR-011-schema-evolution-and-contract-stability.md)：搬移與 API 欄位移除依加法演進（§5）。
- **起因**：2026-12-18 Howard 驗收時提出「簡體怎麼辦、未來會有更多語系」。現況每加一種語言都要在多張表加欄位，
  且 DB 約束、`locale.py`、前端都寫死 `zh-TW`／`en`。影響面（2026-12-18 實測 `grep -E "_en\b"`，含不搬的 `narrative_en`）：
  後端約 45 檔、前端約 23 檔。確定會加的是**簡體中文**；未來可能有其他語系；**沒有由右至左的語言**。

## 1. 原則

1. **原文留在原表，不搬。** 使用者輸入的權威文字留在原欄位，另記它的語言（`origin_lang`：`zh-TW`｜`en`）。
   英文原名的詞彙（現況原文在 `name_en`、機器中文在 `name_zh`）見 §2.4。
2. **譯文集中。** 「某段文字的某語系版本」是譯文表的一列，含狀態與原文雜湊；**覆核狀態併入譯文表**。
3. **上線後不再為新語言加欄位**（違反即否決）。
4. **後端統一解析語系。** 讀取 API 依使用者語系加回 `display` 等欄位；前端不自己挑欄位顯示資料文字。
5. **繁簡用轉換，不存譯文。** 簡體由繁體以 OpenCC 在讀取時轉出；只有人工修正的用語寫進譯文表當例外（優先於轉換）。
6. **輸入一律正規化成繁體。** 使用者以簡體輸入的中文（詞彙、WI 文字、搜尋字串）寫入或比對前先 `s2tw` 轉成 zh-TW；
   簡體字面不進任何比對路徑（詞彙辨識、同義詞、唯一性、NL 編譯器）。權威語言仍是 zh-TW。
7. **譯文只供顯示**：不進 TMU、不進 content_hash、不改原文（ADR-032 I3 延伸到譯文表的讀取函式，見 §8）。

## 2. 資料

### 2.1 語系

- 語系清單在 `ddm_v2/locale.py` 單一定義：`zh-TW`、`zh-CN`、`en`；前端清單由它產生並以測試比對（取代 ADR-032 I6）。
- **來源方式是每一列的屬性，不是語系的屬性**：一列文字的 `origin_lang` 那個語系＝原文；其他語系＝譯文；
  `zh-CN` 對任何繁體文字（原文或譯文）都是轉換。zh-CN 使用者遇到英文原文、又沒有中文譯文時退回英文。
- DB 的語系 CHECK（`app_users.locale`、譯文表的 `locale`）**每加一種語系由 migration 更新**（不改成應用層驗證，保持 DB 擋得住錯值）。
  `app_users.locale IS NULL`＝系統預設 zh-TW（ADR-032 D3.1）不變。

### 2.2 兩張譯文表

| 表 | 用在 | 鍵 |
|---|---|---|
| `entity_translations` | 有固定身分的欄位：詞彙名稱、範本名稱、規則選項標籤與句面（廠區／產品／SKU 名稱是否需要多語，見 §7） | (`entity_type`, `entity_key` text, `field`, `locale`) |
| `text_translations`（由 `wi_text_translations` 擴充） | 自由文字：WI 語句、子動作；同一句話在所有工時表共用、覆核一次 | (`source_lang`, `source_text`, `locale`) |

共同欄位：`text`（可空＝待翻譯）、`status`、`source_sha256`、`target_sha256`、`translated_by`、`translated_at`、
`reviewed_by`、`reviewed_at`、`assigned_to`、`assigned_at`、`note`、`attempts`、`last_attempt_at`。

- **待翻譯＝有一列、`text` 為空**（佔位列），worker 用 `FOR UPDATE SKIP LOCKED` 認領；詞彙現在放在 `attributes.auto_translate` 的嘗試次數搬進這兩欄。
- **狀態**沿用 ADR-032 D5／D6 的值與判準：`source` ∈ `machine`｜`human`（需 `reviewed_by`）｜`legacy_seed`｜`untranslated`，
  `stale` 由 `source_sha256`、`target_sha256` 比對得出；分類仍只有一個函式（`i18n_service.classify`）。舊→新逐欄對照與
  `name_en_state` 六態（含 `original`）的導出規則，在實作切片的第一張卡寫成對照表，經審查後才動 migration。
- 語系碼統一：`wi_text_translations` 的 `zh`／`en` 改成 `zh-TW`／`en`（migration 一次改值與 CHECK）。

### 2.3 規則選項（rule_option）

文字按規則版本分開（V1、V2 的 `label_en` 可以不同；I5 唯一性是同版本同參數內），覆核跨版本共用（ADR-032 D5：英文正確性不隨 TMU 版本變）。
因此：

- 譯文鍵含版本：`entity_key = '{rule_set_id}:{parameter}:{option_code}'`；另存 `review_key = '{parameter}:{option_code}'`，覆核與過期判斷以它共用。
- clone 規則版本時複製譯文列；ADR-032 I4（敘事回放用 cycle 自己的版本）與 D4（retired 不可改）因此不變。
- 寫入閘門搬過去不放寬：必過 `assert_en_editable`（404 → retired 409 → 放行）、欄位白名單、`EN_LABEL_NOT_UNIQUE`、稽核 `option_en_update`。
  通用譯文寫入端點不得成為繞過 `assert_editable` 的旁路。
- 規則版本摘要（`rule_set_diff.snapshot_digest`）與差異：`load_full` 繼續帶出譯文（唯讀投影），摘要值不變；發布前的差異仍看得到英文變更。

### 2.4 英文原名的詞彙

現況：原文在 `name_en`，機器中文在 `name_zh`（NOT NULL、同 SKU 同類唯一）。改為：

- 原文寫入 `name_original`＋`origin_lang='en'`；`name_zh` 欄位保留為「顯示用中文」（機器或人填），唯一性與比對改用 `identity_names`
  （原文、已確認的中文、同義詞；未確認的機器中文不參與，ADR-040 追記二）。
- 這是唯一要動原表欄位的地方，放在搬移第 1 批，先在驗收環境以真實上傳資料驗證。

### 2.5 不進譯文表的

- **引擎敘事**（`most_cycles.narrative_en`）：是 ADR-032 D7 平行樣板的輸出，不是翻譯；保留欄位。簡體敘事在讀取時由 `narrative_zh` 轉換，不存。
  敘事組句用的詞彙英文：維持現行（`name_en or name_zh`，機器譯名會進快照，覆核後重生），本 ADR 不改。
- **內建固定代碼**（`zone_categories` 五類）：改成程式常數與 UI 字串，不進譯文表。
- **UI 字串**：前端資源檔；`zh-CN.ts` 由 `zh-TW.ts` 以腳本產生並 commit，手修的用語放在獨立覆蓋檔、產生時合併（不會被蓋掉），納入 key 對稱檢查。

## 3. 讀取

### 3.1 API

- 讀取 API **加**欄位（ADR-011）：`display`（依使用者語系解析後的字）、`display_state`（`original`｜`converted`｜`machine`｜`human`｜`reviewed`｜`missing`）。
  原有欄位語意不變（修訂 ADR-032 D3.3：回應會依使用者不同而有不同的 `display`，所以回應加 `Vary: Cookie`／不放共享快取）。
- 讀取端點接受 `?lang=` 覆寫（e2e 與匯出用）。
- 退回順序：要求的語系（zh-CN 含轉換）→ 英文 → 原文。

### 3.2 比對路徑

詞彙辨識、候選合併、搜尋以原文、已確認譯文、同義詞為準；每條比對路徑納入哪些譯文，在實作時逐條列表決定（現況 `names_of` 含 `name_en`）。

### 3.3 匯出（嚴格模式）

LB 匯出、Excel 匯出用 `resolve_text(..., fallback=False)`：缺值就是缺值，不退回原文。
工具（`kind=tool`）的英文只接受 `origin_lang=en` 的原文或 `reviewed` 譯文；`W_TOOL_NAME_EN_MISSING`、`E_NARRATIVE_EN_MISSING` 維持原條件。
中文名的工具不產生機器英文譯文列（服務層擋）。

## 4. 寫入與翻譯

- 翻譯 worker 對譯文類語系補譯文；沿用額度、退避、鎖與清理規則。
- **每個語系有一份驗證器**（字元集、公式開頭、長度、倍數上限）；沒有驗證器的語系 worker 不處理。現有：英文（`_clean_en`）、繁中（`clean_human_zh`、`to_zh_tw`、句尾標點）。
- 新增一個譯文類語系＝擴大 ai_service 外送範圍，須重新確認 ADR-037 D7 的保留期與額度（每語系分開計額或共用）。
- 覆核分頁改為「依語系」；zh-CN 的轉換結果不計入覆核分母，只有例外列計入。稽核動作與錯誤碼（`I18N_REVIEW_TARGET_INVALID`、`EN_LABEL_NOT_UNIQUE`）沿用。

## 5. 搬移（上線後，分批）

1. **建表、雙寫**：建兩張表與解析函式；所有寫入路徑同時寫舊欄位與譯文表（舊欄位為主）；把既有 `_en`、`i18n_review_state`、
   `attributes.auto_translate` 複製進譯文表（`INSERT … SELECT`，冪等、可重跑；先 `make db-backup`）。
2. **一致性比對**：逐欄位比對筆數與值，全部一致才進下一步。
3. **切讀**：讀取改走譯文表；新語系（zh-CN）從這一步開始可用。
4. **停寫舊欄位**：寫入只寫譯文表；舊欄位與 API 的 `*_en` 欄位保留一個版本（由譯文表投影、唯讀、標 deprecated；寫入端點仍接受 `*_en` 並轉寫）。
5. **移除舊欄位**：至少隔一個版本後。downgrade 從譯文表還原 `_en`；期間新增的 zh-CN 例外與第三語系列在 downgrade 時會遺失，migration 會先數出筆數並拒絕或要求確認。

資料量上線後會增加；搬移以批次、冪等與上面的雙寫順序為前提。要搬的是譯文（本來就是翻譯），原文除 §2.4 外不動。
工作量估計約 3 週（後端、前端、測試與審查；不含新語系的人工用語修正）。

## 6. 考慮過的選項

| 選項 | 結果 |
|---|---|
| 每語系一組欄位（現況延伸） | 否：每加一種語言改多張表、所有 API 與 DB 約束 |
| 一張表放所有文字（含原文） | 否：原文被索引與比對（詞彙辨識、唯一性、LB 匯出），搬進通用表要改所有寫入與比對 |
| 繁簡各存一份譯文 | 否：繁簡是確定性轉換，存兩份會不同步；只存例外 |
| 規則選項譯文不分版本 | 否：會打破 I4 回放與 retired 不可改 |
| 原文留原表＋譯文表＋規則選項分版本（本 ADR） | 是 |

## 7. 待 Howard 決定

1. 簡體介面上線時程（需要：zh-CN 資源檔、使用者語系選單、讀取時轉換）。
2. 簡體是否要人工覆核流程，或只在發現用語問題時寫例外（本 ADR 預設後者）。
3. 第三種以後的語系用機器翻譯還是人工提供。
4. 廠區／產品／SKU 名稱是否需要多語（現有 `name_en` 欄位，沒有翻譯與覆核流程）。

## 8. 違反即否決

- 新增任何「`<欄位>_<語系>`」欄位。
- 譯文進 TMU、content_hash，或覆寫原文。
- 前端自己決定顯示哪個語系的資料文字（必須用後端 `display`）。
- 匯出路徑使用會退回原文的解析模式。
- `resolve_text` 與譯文表讀取函式被 `nlp/`、`most_compiler/`、`wi_ai_service.py`、`template_matching.py`、`synonym_service.py`、
  `engine_gate` import 或呼叫（ADR-032 I3 延伸；搬移前先把 `tests/unit/test_i18n_en_field_isolation.py` 改為檢查這些符號）。
- 簡體字面進入任何比對路徑。

## 9. 核可後的必辦事項

- ADR-032 狀態標「部分修訂／取代」（D3.3、D5 文字位置、I6、D6 查詢），並在 ADR-023 §3.3 規則 1 加交叉引用。
- `docs/agent-team/domains.yaml` i18n 領域：改寫「API 回應語言中立」「語系碼對照」「`name_en_state`」「`wi_text` 覆核」四條不變量，paths 加入新檔；跑 `check_agent_config.py`。
- `DOC_REGISTRY`、`rbac-spec`（新端點）、`data-model-and-storage-spec`。
- 實作切片第一張卡：舊→新逐欄對照表（§2.2）與比對路徑表（§3.2）。
