# ADR-040：先歸區再審核的解析流程、候選物件與雙語資料

## 狀態

🟢 **accepted**（2026-12-10，Howard 核可；§5 兩點確認：預設值身體中心 95 cm、彎腰 50 cm、伸高 150 cm；交付順序 V1–V6）。

- **追記（2026-12-12，ADR-041，Howard 核可）**：D1 的處理順序與計算規則不變；子步驟畫面由 [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md) 的六步取代（計算改為系統自動，不需人按）；區域改由 DSX 同步、類型固定五種（拿料區、組裝區、工具區、垃圾桶、治具區），使用者不再建區域或綁 DSX 物件。
- **關聯**：[ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md)（編輯區、距離；**本 ADR 修訂 D5 的時機與 D7 的量測基準**）、
  [ADR-039](ADR-039-worksheet-centered-flow.md)（工時表頁步驟；**本 ADR 修訂步驟 1、2 的內容**）、
  [ADR-037](ADR-037-ai-service-integration.md)（外部 AI；估計值不進 TMU 的原則不變）、
  [ADR-032](ADR-032-bilingual-ui-and-data-label-layer.md)（雙語；機器翻譯未覆核不進 TMU 的原則不變）。
- **起因**：2026-12-10 整體驗收與 Howard 試用（BL-ENG-27、BL-ENG-23）。AI 與匯入寫入的列沒有物件，距離算不出、A 全為 0；
  審核時看不到完整模型；英文敘事混中文。

## 1. 決策（Howard 2026-12-10 核可；✔ 為討論中逐項同意的部分）

### D1 步驟 1 改成五個子步驟（✔）

> **追記（2026-12-15，F4a，依審查建議，Howard 授權）**：本節與 V3 的「步驟 1 五個子步驟」「步驟 2 動作與距離」已由 [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md) 的六步取代（工作站、輸入、物件歸區、草稿與工時表、工序關係、審核發布）。原文保留；處理順序與計算規則不變。

步驟 1「輸入與審核」內依序：

1. **輸入**：手填、單句、整份上傳（CSV／Excel）。
2. **解析（階段一，AI）**：每個動作抽出「從哪裡／物件（含元件）／放到哪裡」的**文字**，以及 G、P、M 等語意代碼。距離與 B 不採用 AI 的估計（ADR-037 D3 不變）。
3. **物件歸區**：把這份輸入用到的物件整理成清單（同名合併、標出現列數），使用者**複選**後一次歸到區域；
   清單先自動比對既有詞彙、同義詞與已歸區紀錄，只剩新的需要人處理。沒有物件的動作（例：目視確認）直接標「此動作無距離」。
4. **計算（階段二，MOST，✔ 不再呼叫 AI）**：用區域中心座標算 A 的距離，用物件高度與門檻建議 B，填進草稿，組出完整語句。
5. **審核**：編輯區看到完整模型（含 A、B 與來源），確認後寫入工時表。

- 單句：解析出新物件時就地請使用者選區域，再算、再進編輯區。
- 手填：使用者選物件即帶出區域，即時算。
- 同一 SKU 再次輸入：已歸區的物件自動帶入（歸區按 SKU 記住，ADR-038 D5 不變）。
- 步驟 2「動作與距離」只剩檢視與修改工時表（含逐列距離狀態）；區域與 DSX 同步移到步驟 1 子步驟 3 的頂部（按 SKU，只需設一次）。

### D1 追記：推定的 from／to（2026-12-11，ADR-040，Howard 2026-12-10 決定）

> **已被 ADR-043 D4 取代（2026-12-20，依審查建議，Howard 授權）**：AI 推定的從哪裡／到哪裡不再採用，改為留空由使用者補。以下原文保留。

ai_service 新 bundle（poc006）在句子沒寫 from／to 時可以推定（例：工具從工具架、料件從料盒），推定的欄位帶 `from_inferred`／`to_inferred` = true；component 沒寫就是 null。MOST 端的對應：

- 推定的 from／to 在編輯區與子步驟 3 的物件歸區清單都標「AI 推定」，與句子明寫的區分；仍是候選，要人確認。
- 由推定位置算出的距離建議，端點來源記「推定」，審核畫面顯示；套用規則不變（仍要人確認，ADR-038 D5.6）。
- 只由推定產生的候選物件，核准時的升格規則與其他候選相同（核准前人已確認過），但保留「來源：推定」的紀錄。
- ADR-037 D3「估計值不進 TMU」不變：推定的是位置名稱（語意），距離仍由 MOST 依區域座標計算。

### D2 候選物件（✔ 核准時才進主數據，✔ 比對同義詞）

> **已由 [ADR-043](ADR-043-object-categories-and-roles.md) 修訂（2026-12-20，依審查建議，Howard 授權）**：「元件不歸區，沿用目標物的區域」改為元件成為零件（`part`）、仍不參與距離；候選比對由「同類」改為跨類別（零件、地點、工具一組，手一組）；候選合併規則改為零件↔地點可互併、工具只併工具、手只併手。原文保留。

- 解析出的物件文字若對不到既有詞彙，建立**候選物件**：只屬於這個 SKU、狀態「候選」，可以歸區、算距離、出現在語句裡。
- **核准工時表時**才把該版用到的候選物件升格成主數據；升格前先比對既有詞彙與同義詞，相近的提示合併。
- 沒被任何已核准版本用到的候選物件不進主數據（可定期清除）。
- 候選物件也有中英文名稱（見 D4）。

### D3 量測基準與 B 的門檻（✔ 身體中心，✔ 放建模政策並在 MOST 字典頁加入口）

建模政策新增欄位（admin 可調、只影響之後新建的工時表，同 ADR-038 D7 的距離設定）：

| 設定 | 預設 | 用途 |
|---|---|---|
| 身高 | 170 cm | 參考值 |
| 人端量測高度（身體中心） | 95 cm | A0／A6 從站位＋此高度量起（**取代 ADR-038 D7 的肩高 140**） |
| 伸手／走動門檻 | 70 cm | 已有 |
| 彎腰門檻 | 物件中心低於 50 cm | 建議 B＝彎腰 |
| 伸高門檻 | 物件中心高於 150 cm | 標「需 IE 裁決」 |

> 2026-12-12，人端量測位置，依審查建議，Howard 授權：最新 DSX 快照有作業員身體中心時，A0／A6 的「人」改用它（`source=dsx_operator`），沒有才用上表的人端量測高度。~~暫行，待 Howard 與真 DSX 確認座標原點~~ 已確認（2026-12-12，人的位置與座標原點，Howard 授權）：座標原點＝作業員站位，該 SKU 最近一次同步有作業員身體中心就用它；真 DSX 是否照此提供仍待 DSX 確認，MOST 的設計與計算不變（見 ADR-041 §6〈F1 第二部分完成狀態〉）。

- 現在只有物件（區域）的中心點，高度以中心點的 z 判斷。
- B 只是建議，跟距離建議一樣要人確認才寫入（ADR-038 D5 套用規則不變）。

### D4 雙語資料（✔ 全面中英可用）

所有使用者看得到的資料欄位都要有中英文兩份；使用者輸入哪一種語言，另一種由翻譯產生並標「機器翻譯、待覆核」：

| 資料 | 現況 | 本 ADR |
|---|---|---|
| 選項標籤（G／P／M…） | 有中英，英文待覆核 | 不變；補齊英文覆核 |
| 物件／詞彙（含候選） | 只有中文名 | 建立時翻譯補另一語 |
| WI 句子、分項描述（sub_activity） | 只存輸入的語言 | 寫入時翻譯補另一語 |
| 作業名稱（wi_group）、區域名稱 | 只存輸入的語言 | 同上 |
| 產品／SKU 名稱 | 欄位有、多半空 | 建立時翻譯補另一語 |
| MOST 敘事 | 由代碼＋詞彙組句 | 不變；有了英文詞彙就不再混中文 |

- 翻譯不進 TMU；覆核走 ADR-032 既有的英文覆核分頁。
- 翻譯來源是 ai_service（新能力，見 §3）。ai_service 不可用時先存單一語言，標「待翻譯」，之後補。

### D4 追記：翻譯服務的約定（2026-12-11，回覆 ai_service ADR-013，Howard 核可）

- **目標語系**：en→zh 一律翻成繁體 zh-TW（MOST 只支援 zh-TW 與 en）。
- **標點**：跟著目標語言轉（中文全形「，。；：」，英文半形「, . ; :」）。數字與單位（2.5 cm、16 條）、代碼與型號（DIMM、M3、HDD、g_grasp）、括號內料號原樣保留，不轉換也不翻譯。
- **命名**：flow `translate_text`、契約 `text-translate-v1`、bundle `most-text-translate-poc001`。
- **術語表**：每次只送該段文字用到的詞彙（預估 20 條以內）。開發種子約 44 條正式詞彙，中文名最長 15 字、英文名最長 16 字（MOST 上限 200）。中文名裡會夾英文縮寫（DIMM、HDD、M3）。一個詞彙可有多個中文同義詞（`attributes.aliases`），但只對應一個英文正式譯名，所以術語表格式為「正式譯名＋可選同義詞」。
- **品質與審核**：
  - 正式使用時，機器翻譯的內容標「待覆核」，由使用者在 MOST 畫面確認或修改，不進 TMU。
  - 使用者改過的物件譯名回存成 MOST 術語，之後翻譯時帶進術語表。這是品質改善的主要機制。
  - 上線前只做小規模抽樣（約 30 句），由 MOST 方 IE 檢視，不另備參考譯文。抽樣只用來判斷該 bundle 能不能用；要改進就換模型或 prompt，並使用新的 bundle code。
- **數量的翻譯**（BL-ENG-29，已回覆 ai_service）：
  - 數字一律原樣保留。
  - 純量詞（條、個、顆、支、片、根、台、枚、張、塊）英文不另譯，改用名詞複數：「16 條 DIMM」→「16 DIMMs」，不譯成「16 lines」。
  - 量詞後沒有名詞時用「pcs」。
  - 真正的單位譯成標準寫法：cm、mm 不變，秒→s，次→times。
  - 翻譯只供顯示，不影響 MOST 的數量判斷與 TMU；MOST 依原文與 Excel 判斷（ADR-037 D6）。
- **英翻中的數量**（BL-ENG-29，2026-12-11，Howard 核可）：
  - 數字一律原樣保留。數字加複數名詞時補量詞，量詞由模型從 MOST 認得的清單選：顆、件、個、條、支、片、根、組、套、台、只、枚、粒、張、塊、盒、包、對、雙。
  - 「16 DIMMs」→「16 條 DIMM」（慣用說法）；「16 pcs」→「16 個」（pcs 後沒有名詞時一律用「個」）；「3 times」→「3 次」。拿不準用哪個量詞時用「個」。
  - 理由：翻出來的中文與 IE 平常寫法一致。量詞限制在 MOST 認得的清單內（BL-ENG-29 的 `extract_item_counts`），這份中文日後被系統讀時數量不會被認錯。
  - 量詞選錯不影響數量與 TMU：翻譯結果標「待覆核」、可修改，改過的譯名回存成術語。
  - 不加量詞的「16 DIMM」可接受但不建議：該句中文不會被 MOST 的數量規則認出。
- **部署與資料**：MOST 與 ai_service 都部署在正式環境的 A server。ai_service 以團隊提供的 API key 呼叫另一台 server 上的地端模型。資料流為 MOST → ai_service（A server）→ 團隊地端模型 server，全程在公司內部。目前測試用 Howard 本機的地端模型，正式環境改用團隊 API。

### D4 追記二：英文名稱反向翻成中文（2026-12-17，Howard 選 A，依審查建議，Howard 授權）

修訂 D4 與 ADR-032 的「zh-TW 為權威、只做 zh→en」：**對詞彙名稱與 WI 文字（`wi_group`、`sub_activity`）**放寬為雙向。只有規則選項標籤維持 zh→en。WI 文字部分 2026-12-17 完成（見下方「WI 文字的雙向翻譯」與 V5 追記）。

- **判定**：名稱沒有漢字、且有拉丁字母，視為英文名稱。只有數字的名稱跳過（`no_text`）。
- **寫入**：
  - 原文原樣移到 `name_en`（經 `clean_name`；不是機器翻譯，不寫覆核側表列；開頭 `=` `+` `@` 拒，記 `invalid`）。
  - `attributes.name_origin_lang='en'` 永久記錄。
  - 機器產生的 zh-TW 寫進 `name_zh`，並記 `attributes.name_zh_machine={from_en, by, note}`，`note` 為 `Chinese: machine translation, pending review`。
  - 模型輸出沒有中文（如型號）時，只填 `name_en`，`name_zh` 不動。
  - 中文輸出不合格（過長、空白、公式開頭）記 `invalid` 跳過。
  - 候選的中文名在同 SKU、同 `kind` 內撞名（先查，再以 savepoint 擋唯一索引）記 `zh_conflict`。
  - 跳過原因 `no_cjk` 保留為相容值（ADR-011，不收窄）。
- **機器中文標記**：只有人改了 `name_zh`（值不同），或明確確認（`PATCH /vocab/{id}` 帶 `{confirm_name_zh: true}`）才清除。只改英文名稱不清除。確認與修改都留稽核（`name_zh_confirm`／`name_zh_edit`）。
- **身分比對**：`vocab_candidate_service.identity_names`＝`names_of` 扣掉未確認的機器中文，用於候選對候選的解析與升格比對。機器中文不用來合併，也不記成同義詞（`merge_into` 記英文原文）。
- **術語表**：未確認的機器中文不進術語表；英文術語比對為整詞。
- **狀態**：`name_en_state` 加法新增 `original`（英文原名）。英文原名不進英文覆核分頁（`i18n_service` 的候選 SQL 排除）；機器中文標記不是 `i18n_review_state` 列。
- **工具**：中文名稱的工具仍不翻英文。英文名稱的工具可由按鈕翻成中文（`name_en` 是原文，LB 的 tool_id 來自原文）；改後第一次匯出，tool_id 可能由 `tool_<key>` 變成原文的 snake_case。自動 worker 仍跳過工具。
- **WI 文字的雙向翻譯**（2026-12-17，WI 文字英→中，依審查建議，Howard 授權；Howard 選 A，詞彙名稱以外的部分）：
  - **資料**：migration `v2_0062` 把 `wi_text_translations` 的語言 CHECK 放寬為 zh↔en，且 `source_lang <> target_lang`；downgrade 在有任何 en→zh 列時拒絕。
  - **登記依內容判斷方向**：含漢字的句子登記為 zh→en；沒有漢字、且有 3 個以上連續拉丁字母的單字，登記為 en→zh。`OK`、`M3` 這類代碼不登記。同一句原文只會有一個方向。
  - **英文原文不改寫**：英文句子留在 `wi_rows`，不動；中文譯文是機器翻譯，待覆核。
  - **中文譯文清理**（`clean_human_zh`）：NFC 正規化（保留全形標點）；必須含漢字；不得含假名或諺文；開頭不得為 `=` `+` `-` `@`；長度 ≤ 4000 字；不超過原文長度的 6 倍加 40 字。
  - **原文回聲**：模型輸出與原文相同（縮寫、型號）時，存成與原文相同的值，意思是「不需要中文」，畫面隱藏它。人工也可以把原文填回去，表示同樣意思。
  - **覆核**：在英文覆核分頁的「工時表文字」區段，以「英文原文 → 中文譯文」徽章區分方向。覆核側表列沿用 `i18n_review_state` 的 `locale='en'`，意思是「覆核流程」，不代表譯文語言；方向看翻譯記憶列（`target_lang_of` 與登記 SQL 用同一條漢字判準）。
  - **API（ADR-011 加法）**：`I18nReviewItemOut.target_lang`、`WiTextTranslationOut.target_lang` 新增，預設 `en`；欄位名 `source_zh`／`target_en` 保留不改，即使方向相反也沿用。
  - **畫面**：工時表頁只顯示與介面語言一致的譯文：中文介面顯示英文句的中文，英文介面顯示中文句的英文。
  - **範圍**：譯文不進 TMU、`content_hash`、存檔、另存新檔、LB 匯出。英文 WI 文字現在也外送 ai_service（ADR-037 D7 翻譯外送範圍）。
- **機器中文轉台灣繁體、去句尾標點**（2026-12-18，依審查建議，Howard 授權；Howard 選「只去句尾」）：
  - **轉換**：`nlp/normalization.to_zh_tw` 以 OpenCC `s2tw` 只轉字形，不用 `s2twp`（會改寫用詞，例如 設備→裝置）；轉完後在同一位置保留原本的 `托`／`台`（`s2tw` 會把 托盤 轉成 託盤），`臺` 一律寫成 `台`（MOST 慣例）。只套用在機器輸出：詞彙機器中文名稱（`_clean_zh`）與 WI 文字英→中機器譯文。人在覆核分頁填的中文不轉換。
  - **句尾標點**：去掉結尾的 `. 。 ． , ， 、 ; ； : ： ! ！ ? ？` 與空白，句中的逗號與括號保留。機器譯文與人填中文（覆核分頁）都去；英文 WI 句子一律去句尾標點；詞彙名稱只有原文本來就有句點時才保留句尾句點。
  - **既有資料**：一次性腳本 `scripts/fix_machine_translations.py`（預設 dry-run，`--apply` 才寫；只改機器列；可重跑；詞彙改名撞名則跳過），驗收庫修正 53 筆。
  - **已知限制**：除轉換外沒有完整的簡體檢查；獨立的 zh-CN 語系屬規劃中的多語資料設計，尚未開始。
- **查詢與畫面**：`GET /vocab?q` 也比對 `name_en`。`VocabNameCell` 同時顯示兩個名稱與狀態，可改名或確認中文，用在步驟 6 的候選面板與主數據管理「詞彙」頁；後者另有「翻譯名稱（N）」按鈕，對啟用中的詞彙執行。
- **不擋流程**：機器中文不擋寫入、升格、核准，標記留在詞彙上。譯文不進 TMU。

### D5 假 DSX

- 歸區用的是**區域**座標，所以假 DSX 只需提供幾個代表區域的錨點（現有 7 個物件即可當錨點），不必為每個物件產生座標。
- 座標仍是虛構，只驗流程。

## 2. 影響

- ADR-038 D5：距離從「寫入工時表後」改為「審核前」；套用、逐列狀態與核准檢查規則不變。D7 的肩高 140 改為身體中心 95（可調）。
- ADR-039 D5：步驟 1 內容改為五個子步驟；步驟 2 移除區域設定。
- 編輯器：步驟 1 的手填改回交錯句型列（`workbench-v3/SlotBuilder` 的版面，W6 移除前的「MOST 工作台」）。
- 資料：草稿與工時表列要能指到候選物件；詞彙加「候選」狀態與 SKU 範圍；各文字欄位補英文欄（加法演進，ADR-011）。
- BL-ENG-27 由本 ADR 處理；BL-ENG-23（b4 被丟）一併評估。

## 3. 需要 ai_service 配合

1. 新 bundle：每個 motion 輸出「from／object／component／to」的文字欄位（目前只有 object）。
2. 翻譯能力：中↔英短文字翻譯（WI 句子、物件名、描述），批次可用。

### §3 追記（2026-12-11，ADR-040，Howard 2026-12-10 決定）

- 第 1 項更新：輸出帶 `from_inferred`／`to_inferred`（見 D1 追記）。bundle 為 poc006（小模型），正式模型另發 code。
- dev 用的中文小模型 Howard 已同意下載（qwen2.5:7b 或 qwen3:8b 擇一）。量測先離線、不進 CI 基準；正式模型申請中。

## 4. 交付（草案，待核可後展開）

| PR | 內容 |
|---|---|
| V1 | 建模政策新欄位（身體中心、彎腰、伸高門檻）與 MOST 字典頁入口；距離改用身體中心 |
| V2 ✅ | 候選物件（資料、比對同義詞、核准時升格）；解析結果寫入物件文字（2026-12-11 完成，見下方「V2 完成狀態」） |
| V3 ✅ | 步驟 1 子步驟：解析 → 物件歸區（複選）→ 計算（A、B 填入草稿）→ 審核；步驟 2 移除區域設定（2026-12-11 完成，見下方「V3 完成狀態」） |
| V4 | 手填改回交錯句型列 |
| V5 | 雙語：各欄位補英文、寫入時翻譯、待翻譯／待覆核標示（需 ai_service 翻譯能力）。第一刀 client 層已完成（2026-12-12，見下方「V5 第一刀完成狀態」）；第二刀詞彙名稱 `name_en` 翻譯已接線（2026-12-13，見「V5 第二刀完成狀態」），其餘未做；2026-12-14 單筆改走同步 flow，見「V5 同步單筆與 checkpoints 追記」；2026-12-15 候選物件英文名自動翻（背景 worker），見「V5 第三刀完成狀態」；2026-12-15 WI 文字（作業名稱 `wi_group`、子動作 `sub_activity`）英文，翻譯記憶表加背景 worker，見「V5 第四刀完成狀態」 |
| V6 ✅ | 接 ai_service 新 bundle（from／to 欄位）（2026-12-11 完成，接 poc006，見下方「V6 完成狀態」；2026-12-17 追加 poc007，見「V6 追記」） |

**V1 完成狀態**（2026-12-10，ADR-040 V1，依審查建議，Howard 授權）：
- migration `v2_0056` 以當時預設建模政策為底，發布 `MODELING_FACTORY` 的下一版（`created_by=migration:v2_0056`），預設指向新版。`distance` 段：伸手／走動門檻沿用底版（預設 70）；`person_offset_cm` 為 `[0,0,95]`（身體中心，底版若是 admin 自訂偏移則保留）；`body_height_cm` 170、`bend_below_cm` 50、`overhead_above_cm` 150。既有工時表記住自己的版本，不受影響。
- downgrade：新版被工時表、距離建議或 `ai_parse_jobs` 引用，或預設已被移走時拒絕。
- 凍結常數 `DEFAULT_DISTANCE_SETTINGS`（70、`[0,0,140]`）不變。新增 `DEFAULT_BODY_SETTINGS`（170／50／150），舊版本沒有 B 鍵時使用。B 建議是新功能，不影響既有結果。
- `GET`／`POST /modeling-policy/distance-settings` 以加法新增三個欄位。POST 省略的 B 門檻沿用目前版本；彎腰門檻須低於伸高門檻，否則 422。
- 前端 `DistanceSettingsPanel` 在工時表頁與 MOST 字典頁都有（admin 可發布）。
- B 的建議計算在 V3 完成（見「V3 完成狀態」）。

**V2 完成狀態**（2026-12-11，V2 候選物件落地，依審查建議，Howard 授權）：

- **資料**（migration `v2_0057`，加法演進，ADR-011）：`work_vocab_items` 加 `status`（`active`｜`candidate`）、`candidate_sku_id`、`candidate_source`（`ai`｜`ai_inferred`｜`rule`｜`manual`｜`import`，升格後保留）、`promoted_at`／`promoted_by`。`wi_rows` 與草稿內容加 `component_vocab_id`。downgrade 遇到候選、升格紀錄或元件時拒絕。
- **比對**：名稱先正規化（NFKC、合併空白、英文不分大小寫；`clean_name` 與比對正規化也去掉零寬、bidi 與控制字元），再比中文名、英文名與同義詞。同義詞存在詞彙的 `attributes.aliases`（上限 50）。名稱相近（包含、或差一字）只提示，不自動合併。
- **可見範圍**：`/vocab` 預設只列正式詞彙；帶 `sku_id` 才加上該 SKU 的候選。在工時表內新增物件會建成該 SKU 的候選（來源 `manual`）。別的 SKU 的候選不能存進列（422 `VOCAB_CANDIDATE_OTHER_SKU`），也不能歸區。規則解析與 AI 的 `object_text` 對不到既有詞彙時會建候選。
- **候選物件面板**：步驟 4，analyst 以上；工時表列與草稿列分開計數。
- **合併**：`POST /vocab/{id}/merge`（analyst）。
  - 只改該 SKU 草稿版本的列與草稿，已核准／退役版本不動。
  - 物件歸區跟著改指；目標已有歸區時保留目標的。
  - 候選的中英文名記成目標的同義詞。
  - 候選軟刪並記 `merged_into`；畫面拿舊 id 存檔時自動改指到目標。
  - 被改的工時表重算 `content_hash`，不動 `revision`。
  - 寫一筆稽核（`entity_type=vocab_item`、`action=merge`）。
  - 鎖順序先工時表、後詞彙。
- **核准升格**：核准只升格工時表列上用到的候選；只在草稿裡的候選要先寫入工時表。升格期間若出現同名正式詞彙，改走合併。核准稽核 payload 記 `{promoted, merged}`。
- **候選維護**：改名與同 SKU 同類候選重名 → 409 `VOCAB_CANDIDATE_NAME_TAKEN`；候選還有列在用不能刪 → 409 `VOCAB_CANDIDATE_IN_USE`。
- **元件**：存檔、讀回、另存新檔、草稿都帶 `component_vocab_id`。敘述寫成「目標物的元件」，英文 "component of the object"（兩邊都有名稱才組，否則用有值的那個）。元件不歸區，沿用目標物的區域。`component_vocab_id` 只在有值時進 `content_hash`（沒有元件的既有工時表 hash 不變）。
- **CM 的「哪裡」**：拿掉，只留從哪裡／到哪裡（Howard 2026-12-11）。這回應 V4 完成狀態中「CM 的哪裡另存或併入 `to`，在 V2 決定」：不另存也不併入。編輯器的「元件（僅預覽）」標示已拿掉；選單上候選標「（候選）」。
- **過渡**：候選的英文名在 V5 前可為空，顯示與英文敘述退回中文名（D4 的中英皆可用在 V5 補齊）。
- ~~**尚未落地**：AI 的 `from_text`／`to_text`／`component_text` 與 `*_inferred` 目前不會進來（provenance 的 `motion_labels` allow-list 只有 `object_text`），等 V6 接 poc006 時一起做。~~ 已由 V6 處理（2026-12-11，見下方「V6 完成狀態」）。

**V3 完成狀態**（2026-12-11，步驟 1 子步驟，依審查建議，Howard 授權）：

> **追記（2026-12-15，F4a，依審查建議，Howard 授權）**：下列子步驟列與「步驟 2」的描述已由 ADR-041 六步取代：物件歸區與計算併入步驟 3（歸區後自動重算）、解析結果在步驟 2 下方、審核併入步驟 4；原步驟 2 拿掉。

- **畫面**：步驟 1 的子步驟列「輸入／解析／物件歸區／計算／審核」可自由切換。
  - 解析：表列每列抽出的目標物、元件、從哪裡、到哪裡，標「候選」與「AI 推定」。
  - 物件歸區：頂部是區域設定與 DSX 同步（從步驟 2 移來，按 SKU）。下方是未寫入草稿用到的物件（同物件合併，顯示草稿數、歸區、候選、推定），可複選後一次歸區或取消。另列出沒有物件的草稿數（審核時標「此動作無距離」）。
  - 計算：表列出每列 A、B 的結果與原因。
  - 編輯區在「輸入」與「審核」都顯示。步驟 2 拿掉區域設定，改一行指引。
- **端點**（皆 analyst；viewer 含 GET 都 403；工時表為凍結版本 409）：`GET /worksheets/{id}/drafts/objects`、`POST /worksheets/{id}/drafts/compute-distances`。`draft_ids` 不給＝全部，給了至少 1 個、最多 1000 個。
- **計算規則**（只由 MOST 算，不呼叫 AI；先鎖工時表再鎖草稿）：
  - 只算待確認（pending）的草稿，已確認的不動。
  - A 沿用步驟 2 的端點與門檻規則。
  - B 依端點高度（區域或物件中心 z）：b1 看取物處（從哪裡，沒有時看目標物）；b4（GM）看放置處。低於彎腰門檻 → 建議 `b_bend`。高於伸高門檻 → 需 IE 裁決、不改值。介於兩者之間且現值是 `b_bend` → `b_none`（高度不支持彎腰）。其他代碼不動；算不出高度不改。`b_bend` 的標籤含「坐」，此規則依審查建議記錄，若現場坐姿作業常見要再議。
  - B 建議只在草稿計算子步驟；步驟 2 的距離建議表仍只有 A（資料表 slot 限 a0／a3／m3／a6）。
- **覆蓋規則**：只覆蓋「系統給的」格位值。
  - 系統給的＝上次計算填的；沒算過時是解析當下的值（`parse_snapshot.parsed_slots`，新解析的草稿才有，所以 AI 的距離與 B 估計一律被 MOST 的計算取代）；都沒紀錄（手填草稿）時是空值。
  - 其他一律視為人填的，保留並標「保留人填的值」（`kept_manual`）。不看 `updated_by`（改了敘述或手別不代表改了距離）。
  - 上次計算填、這次算不出來（例：取消歸區）的 A 格清回空值。
- **距離狀態**：只在「沒有」或「上次由計算設的」時才改，人設的（例：此動作無距離）不動。
  - A 全部由計算填入 → 已確認。審核子步驟確認草稿＝確認距離。這是草稿路徑對 ADR-038 D5.6「列級、人確認才套用」的例外：草稿內可逐格填入，因為整列仍要人確認才寫入工時表。
  - 有人填的格位、其餘由計算填入 → 手動。
  - 有算不出來的格位 → 不標。
  - B 的「需 IE 裁決」只留在計算結果，不擋距離狀態。
  - **追記（2027-01-01，Howard 裁決，ADR-049 Q4＝A，BL-ENG-32）**：人標的「手動」不再一律不動。重算時只要有一格算不出來、而且值不是人填的（系統清成 0，或還留著解析的估計值；含超過門檻要 IE 決定的格位與 CM 的移動距離），就取消距離狀態，確認會擋下，直到人補歸區（系統重新算並標「已確認」），或自己填距離並重新標「手動」。以下是實作決定：
    - 人自己填的 A 值照舊保留、不清掉；算不出來的格位都是人填的，就不取消。手動新增的草稿沒有解析值，系統也沒算出來過的格位，留空也算人填的。
    - 人看過算不出來的結果之後再標一次「手動」，就是認可那些格位目前的值（含 0），記在 `parse_snapshot.distance.acknowledged`；值沒變就不再取消，不會永遠擋住。認可的是當時看到的值：這次計算要把它清成 0（例：標「無距離」時留著系統值、歸區變成算不出後才改標「手動」），仍取消「手動」並擋下一次。算得出新值的格位照舊隨位置更新，不在此限。之後系統又填了值、再變成算不出來，是新的變動，要再看一次。
    - 「此動作無距離」：狀態不改，B 照舊計算。〔已取代，2027-01-02：~~計算不改任何 A、M 格的值~~，改為距離一律是 0，見下方同日裁決〕取消「無距離」後再計算，照一般規則填。
    - `COMPUTE_RULES_VERSION` 遞增：已算過的待確認草稿會顯示一次「要重算」，確認時自動重算，所以舊版留下的「手動＋系統清成 0」也會被檢查。舊快照分不出人有沒有看過時，會請人再標一次。
    - **哪些值是人填的**（A0、A3、A6、M3、B1、B4 同一套判斷，`compute_draft_distances` 的 `may_write`）：現值等於上次系統填入的（`parse_snapshot.distance.applied`）＝系統的；否則看編輯紀錄（`row_events` 的 `human_edit`），人改過那一格的值＝人的，改回解析值或改成 0 也算。沒改過的解析列＝系統的，照樣重算。手動新增的草稿沒有編輯紀錄，建立時就帶的非空值算人填的。
      - 只改次數、敘述、距離狀態、按「採用」或「略過」，以及同樣的值換個寫法，都不算人填過距離。紀錄太大、只剩欄位名時當成改過。
      - 現值已是人填的格位不再留在 `applied`，所以之後人選了和系統舊值一樣的值，也不會被當成系統的。
    - PR #129 之前的快照沒記哪幾格是系統清的：現值是 0、人沒改過的格位當成系統清的。人有沒有看過那個 0，查處理紀錄：找人最後一次標距離狀態之前最近的一次計算。
      - 那時已經算不出來、現在仍是 0、狀態還在的 A 格＝人看過才標的，視為認可：保留 0，之後算得出來也不換。CM 的移動距離（M）不算，照舊重新填。
      - 那時還算得出來（先標「手動」、後來才被清成 0）＝人沒看過，由系統重新填。
      - 查不到紀錄：還算不出來的照上面的規則取消「手動」一次；已經算得出來、要把 A、M 的現值換成不同的值（0 或其他長度）時，不悄悄寫入，也取消「手動」並擋下一次，請人看過再確認。
    - **裁決（2027-01-02，Howard，BL-ENG-41 結案）**：標「此動作無距離」的列，距離一律視為 0。標記時把 A、M 的距離（含腳步）設為 0 並寫入編輯紀錄，草稿與已寫入的列、單列與批次一致，畫面立刻顯示 0；取消標記後草稿由系統重算；已寫入工時表的舊列不回填，只在再次標記或編輯時套用。以下是實作決定：
      - 只清 `reach_cm`、`foot_cm` 與 M 各分量的 `distance_cm`；手轉角度、動作代碼、重複次數與人工指定值（`manual_override`）不動。A、M 的距離 0 都是 0 TMU（引擎遇 0 回 0）。
      - 草稿在存檔時由後端清（`no_distance.zero_distances`），清了哪幾格記在 `parse_snapshot.no_distance`；清 0 不算「人看過內容」，不解除 `ai_unknown_code` 與解析不完整的把關。裁決前就標著的草稿，在下次計算或寫入時補清。
      - **改標「手動」＝保留畫面上的 0**，算人認可，之後不還原、不重填。有沒有存檔、從抽屜或距離表改、算過沒算過、解析值是不是 0、新增時就標著，都一樣。在草稿抽屜裡標了又改「手動」、一次套用時，前端送 `distances_seen: true` 告訴後端。取消標記、還沒重算就改「手動」也一樣。從沒標過無距離、也沒算過就標「手動」的列不在此列：照原規則由系統填距離。
      - **草稿取消標記**（改成手動以外的狀態）：人填過的距離依編輯紀錄還原，其餘由系統重算；標記之後人又改過的格位以最後填的為準（填 0 就是 0），顯示「要重算」。〔修正，2027-01-02：~~已寫入的列取消後維持 0，以缺距離擋核准~~，見下一點〕
      - **已寫入的列取消標記**（改成未標示，不是改「手動」）：放回標記前的 A、M 距離，工時由後端重算。只放現在仍是 0 的格位；標記之後人改過的格位、換了動作的 M，以及 G、P、次數等其他修改都不動。距離狀態仍是未標示，核准前照舊要標。沒有紀錄的（例如這項紀錄上線前標的列）維持 0，由缺距離檢查擋下。先改「手動」再改未標示也一樣放回（同草稿）。清掉的原值**明確記錄、不推測**：存檔時畫面對標著「無距離」「手動」的列送 `cleared_distance`（選填；A 為 [伸手, 腳步]、M 為各段），後端驗證後記進該筆處理紀錄的 `detail.cleared_distance`；後端自己清 0 時（直接呼叫 API、草稿寫入）記當時的值，另存新版照帶。讀取只採每列最近一筆紀錄（`no_distance_history.py`），讀取工時表時每列帶 `cleared_distance`（不計入 content_hash）。舊用戶端沒送：那一列沒改就沿用上次的紀錄，改過就當成沒有紀錄。放回由畫面做，存檔送的就是看到的值；直接呼叫 API 只清狀態的，後端不代為放回。
      - **抽屜切換距離狀態**（已寫入的列）：選「手動」保留切換當下畫面上的距離；本來就存著「手動、0」的列，選未標示再選回「手動」、中間沒套用，回到 0，不算有修改。只改狀態或距離時，在該列原本的 cycle 上只換 A、M 的距離數值（`withDistancesOnly`）；各段 M、人工指定值、重複次數、P 附加原樣保留。人改了格位才改用編輯器的內容；好幾段 M 時在編輯器改 M 距離也算，因為編輯器只放得下一段。
      - 清掉的值記在 `parse_snapshot.no_distance.was`（計算時補清的也記，並寫進處理紀錄），列上與抽屜顯示「原本 30 cm，標無距離後已清為 0」。已寫入的列存檔、重新載入後也照樣顯示（同上，`cleared_distance`）。
      - 已寫入的列存檔時由後端清；標記有變或那一列有改才清。整份存檔會帶所有的列，原樣再送同一個標記分不出是不是人要改，所以不清：要清裁決前標的舊列，請編輯那一列，或先取消標記再標一次。抽屜套用時等後端試算，這段期間欄位鎖住；離開那一列就不套用，那一列在別處被改過也不套用並說明（距離表相同）。
    - **仍有的缺口**：手動新增的草稿，舊版算過 M 或 B、後來算不出來的，舊快照沒留下是系統填的，會當成人填的保留。人填過的格位沒有「改回系統計算」的操作（BL-ENG-37）。
- **解析不完整且沒人補過的草稿**：計算填距離時同步更新 `parse_snapshot.cycle_hash`，`DRAFT_INCOMPLETE` 把關不變。
- **留痕**：`parse_snapshot.distance` 記計算時間與人、門檻、人端偏移、政策版本、每格建議與端點來源（含推定）、`applied`、`set_status`。

**V5 第一刀完成狀態**（2026-12-12，ai_service 翻譯 client，依審查建議，Howard 授權）：
- **已做（只有 client 層）**：新增 `ai_integration/translate.py`，`TranslateClient`（單筆 `translate`、批次 `translate_batch`），bundle `most-text-translate-poc001`（shadow，`qwen2.5:7b`）。schema 複本 `schemas/text-translate.constrained.schema.json`，sha256 `a5efa6f1dab1e964f0e5003fd9df6cfd59ed8e1f9c007ad7597d2b0a5654e3ed`，來源 ai_service main `064e88c`。`VendoredSchema.kind` 區分解析與翻譯，`validate_config(kind=)` 擋「翻譯 bundle 設成解析 bundle」。
- **輸入在 MOST 端先驗**（與 ai_service 同一套上限）：200 筆、text 2000 字、術語表 100 條、每詞 48 字、同義詞 5 個、衝突檢查。text 的控制字元剝除；item_id 或術語含控制字元整筆拒絕。一批原文總字數上限 100,000（回應大小）。
- **輸出當不可信輸入**：批次逐筆須對得上送出的 items（同序、同 id、同方向）；`translation_semantics` 必為 `machine_unreviewed`；計數一致；ok 筆的七個規則回報欄位都要有。譯文與回報剝除 C0／C1／bidi／零寬字元，回報過長只截斷該筆。`run_id`／`job_id`／`request_id` 須英數開頭（擋 `.`、`..` 路徑正規化）。結果型別帶固定欄位 `semantics=machine_unreviewed`。譯文不進 TMU，zh-TW 是權威語言。
- **批次**：同時只送一個（client 實例內的鎖，一個程序只放一個實例，排隊上限 120 秒）。~~`idempotency_key` 是命名空間加內容雜湊，不讓呼叫端自選，避免舊 run 的譯文配到新原文。~~（2026-12-18 起改為「命名空間-UTC日期-隨機值」，見末段追記。）輪詢參數有範圍；呼叫端被取消時盡力取消遠端 job；job 失敗與等太久分別分類為 UPSTREAM、TIMEOUT。單筆沒有規則回報欄位（~~已由同步 flow 取代~~：見「V5 同步單筆與 checkpoints 追記」，2026-12-14，依審查建議，Howard 授權）。~~`idempotency_key` 另加 UTC 日期，見同一追記。~~（日期保留，內容雜湊已拿掉，見末段 2026-12-18 追記。）
- **外送範圍變更**：翻譯外送任意短文字（≤ 2000 字）與 MOST 術語表（物件譯名、同義詞），不只是 WI 語句。譯文與術語表會進 ai_service 的 provenance 與 job 列，保留期機制尚未提供（ai_service `consumer-contract-most.md` §10.13）。ADR-037 D7 已追記此例外。
- **實跑**（2026-12-12，常駐 ai_service `172.17.0.1:8610`，`qwen2.5:7b`，`scripts/smoke_translate.py`）：單筆 3 句都成功。批次 8 筆（中→英 5、英→中 3）ok=8、failed=0，輪詢 7 次，約 6.2 秒。批次有 1 筆回報 `simplified_chars`（英→中譯出「传输」），同一句在單筆看不到，因為單筆沒有規則回報。已建議 ai_service 單筆也提供規則回報（ADR-013 N3）。（~~單筆看不到回報~~：ai_service 2026-12-13 已上線同步單筆 flow，MOST 單筆現在附回報，見「V5 同步單筆與 checkpoints 追記」，2026-12-14，依審查建議，Howard 授權。）
- **未做**：沒有消費者、端點、資料庫欄位與前端。後續項目：runtime 單例、翻譯服務、「待翻譯／機器翻譯待覆核／已覆核」狀態欄位（與 ADR-032 英文覆核分頁對齊）、術語表組裝、前端。術語表長度限制：MOST 詞彙名稱上限 200 字、ai_service 術語上限 48 字，超長詞彙不送，處理方式於接線時決定。

**V5 第二刀完成狀態**（2026-12-13，詞彙名稱 `name_en` 翻譯串接，依審查建議，Howard 授權）：
- **已做**：
  - 端點 `POST /api/v2/vocab/translate-names`（analyst）。body 三擇一：`ids`（1–200）、`sku_id`（該 SKU 的候選物件）、都不給（正式詞彙）；`ids` 與 `sku_id` 不可同給。一次最多翻 40 筆，`remaining` > 0 再呼叫。只翻 `name_en IS NULL`，寫入前鎖列重查名稱與英文名，不覆蓋。
  - 降級：開關關、設定不合格、ai_service 錯誤、額度用完時 HTTP 仍 200，`ai_error` 帶分類，資料維持待翻譯。外送前先 commit 結束讀取交易。
  - 狀態不新增 DB 欄位，沿用 ADR-032 D5 側表 `i18n_review_state`（`vocab_item`／`name`）：機器翻譯寫 `source='machine'`、`translated_by=ai_service:模型:prompt`，有規則回報時寫 `note`；稽核 `name_en_machine_translate`；覆核走既有英文覆核分頁。`name_en_state`（`VocabItemOut`、`CandidateVocabOut` 的加法欄位）五態：`missing`、`machine`、`unverified`、`stale`、`reviewed`，判準只用 `i18n_service.classify`。
  - 術語表：只取正式詞彙且狀態為 `reviewed` 或 `unverified`（排除 `machine`、`stale`），名稱出現在這批文字裡，每詞 ≤ 48 字、最多 100 條、衝突略過，`zh_aliases` 只送含漢字的同義詞。人在覆核分頁標已覆核後，改過的譯名才進術語表。超長詞彙（> 48 字）略過，第一刀的待決項就此關閉。
  - 譯名驗證（外部回應當不可信）：過長不截斷直接拒、含漢字拒、只收拉丁字母／數字／標點、開頭 `=` `+` `@` 拒、去句尾標點。
  - 額度與開關：`TranslateGuard` 每人每分鐘與每日（UTC）外送筆數，值沿用 `DDM_AI_SERVICE_PER_USER_PER_MINUTE`／`DAILY_BUDGET`、計數獨立、只在本程序內，失敗退額度。須同時開 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED`（預設關）；bundle 由 `DDM_AI_TRANSLATE_BUNDLE_CODE` 指定。
  - 2026-12-17 追記（額度內分批，驗收時發現按鈕一律回 `quota_exceeded`：一次 40 筆超過每人每分鐘預設 30，整批被擋；依審查建議，Howard 授權）：`TranslateGuard.available(actor)` ＝ 每分鐘剩餘與每日剩餘的較小值；`translate_missing_names` 只送這個數量，其餘算進 `remaining`，等分鐘窗口過後再按一次（上方「一次最多 40 筆、`remaining` > 0 再呼叫」以此為準）；候選自動翻譯與 WI 文字 worker 只認領額度送得出去的筆數，未送出的不計嘗試次數。
  - 工具（`kind=tool`）不翻：LB 匯出以 `name_en` 產生 tool_id（`lb_projection/tools.py`），未覆核的機器譯名不能進 LB。前端也排除。待 lb-projection 領域決定「只信已覆核譯名」再放開。
  - 候選合併（`merge_into`）：候選的英文名若是機器譯文且尚未覆核，不記成正式詞彙的同義詞。
  - 前端：候選物件面板「補英文名稱」按鈕。
- **實跑**（2026-12-13，常駐 ai_service，`qwen2.5:7b`，測試庫）：4 個詞彙名稱批次 4/4 成功，術語表帶入人填詞彙。品質不保證：「電動起子頭」譯成 electric screwdriver（漏掉 head），沒有術語表時「機箱」譯成 case。所以一律標待覆核，必須人覆核。
- **未做**：機器譯名在 LB 投影的使用；~~WI 句子、`sub_activity`、`wi_group` 的英文~~（已由第四刀處理，見「V5 第四刀完成狀態」，2026-12-15，依審查建議，Howard 授權）；寫入時自動翻（目前由按鈕觸發；~~未做~~ 候選物件已由第三刀背景 worker 自動翻，見「V5 第三刀完成狀態」，2026-12-15，依審查建議，Howard 授權；正式詞彙仍只走按鈕）；ai_service 契約 §10.13 的保留期機制尚未提供，上線前須確認。
- **已知限制（記錄，不改行為）**：(1) `names_of` 仍把 `name_en` 納入比對，機器譯名在覆核前也能讓之後的文字命中該詞彙（同類、只比正式詞彙）。(2) `ids` 路徑不限 SKU 與狀態，analyst 可翻任意 id，與現有 PATCH 權限一致。(3) 失敗項目沒有負面快取，會被重送。(4) 額度只在程序內計數，多 worker 各自計。

**V5 同步單筆與 checkpoints 追記**（2026-12-14，依審查建議，Howard 授權；取代第一刀「單筆沒有規則回報欄位」）：
- **ai_service 上線**（2026-12-13）：同步單筆 flow `translate_text_sync`（契約 §10.4.1，`contract_version=text-translate-sync-v1`，扁平 input，直接回 200，附七個規則回報），以及批次讀結果參數 `include_checkpoints=false`。
- **單筆改走同步 flow**：`TranslateClient.translate` 呼叫 `translate_text_sync`，結果帶 `reports`（七個規則回報）。路徑 A 原本的單筆保留為 `translate_plain`，沒有規則回報。
- **同步與批次共用逐筆解析**：同步回應與批次結果走同一個逐筆解析（對照 item_id 與方向、`translation_semantics` 必為 `machine_unreviewed`、ok 筆的七個回報欄位必備），信封另驗 `contract_version`、`status`、`run_id`。輸出仍當不可信輸入。
- **該筆失敗**：同步回應 `status=failed`（輸出格式不合規，HTTP 仍 200）→ `AiServiceError(MODEL_OUTPUT_INVALID)`。`vocab_translation_service` 把它視為該筆 failed，不降級整次。
- **重送風險**：同步 flow 沒有 `idempotency_key`，5xx 重送可能重複計費，與路徑 A 相同。
- **批次讀結果**：`GET /v1/flows/runs/{run_id}?include_checkpoints=false`，不含重複的 checkpoints。
- **詞彙單筆翻譯**：規則回報現在也寫進側表 `i18n_review_state.note`（第二刀原只有批次有回報）。
- **批次 `idempotency_key` 改為「命名空間-UTC日期-內容雜湊」**：2026-12-14 實測，ai_service 對超過 24 小時窗口的同一個 key 再送回 500（後端 log：UniqueViolation `uq_ai_jobs_idempotency_scope`），與契約 §3.3.4「窗口外同 key 視為新 job」不符；同 key 同 payload 在窗口內重送正常（202、同 run）。帶日期是 MOST 端的暫時解法，已回報 ai_service；~~代價是跨午夜重送會多跑一次。~~（此代價隨 2026-12-18 改隨機 key 消失。）ai_service 修正後可回收。~~內容雜湊仍使呼叫端不能自選 key。~~（2026-12-18 已不含內容雜湊，見下。）
  - **追記（2026-12-15，依審查建議，Howard 授權）：ai_service 已於 2026-12-14 修正並部署，日期保留，不再是暫時解法。** 修正後行為：同 key 超過 24 小時再送回 202 新 job（符合契約 §3.3.4）；窗口內同 key 同 payload 回同一 job；窗口內同 key 不同 payload 回 409 `IDEMPOTENCY_KEY_CONFLICT`；並發同 key 極少數回同碼 409（「being used by a concurrent request; retry later」），可稍後重送；適用所有帶 key 的 job（並發 409 與適用範圍兩點來源是 ai_service 2026-12-14 的通知，契約 §3.3.4 尚未寫入）。MOST 2026-12-15 以 12-12 用過的舊格式 key（不帶日期）實測：第一次 202 新 job、再送 202 同 job、批次 8 筆 ok。保留日期的理由：不依賴對方窗口行為；~~代價是跨午夜重送多跑一次。~~（隨機 key 後不存在。）同一程序內批次有鎖，並發同 key 只可能來自多個 worker；這種 409 分類為 `request_rejected`（不重試、該次降級、資料維持待翻譯，使用者再按一次即可），不加程式。
  - **追記（2026-12-18，依審查建議，Howard 授權）：批次 `idempotency_key` 改為「命名空間-UTC日期-隨機值」，不再由內容推導。** 原因：ai_service 保留期機制（ADR-037 D7 2026-12-18 追記）要求 `idempotency_key` 與 `result_ref` 不得含內容或由內容推導，且同一批重送必須沿用同一個 key。作法：`TranslateClient.translate_batch` 每批以 `uuid4` 產生一次 key，該批的重試沿用同一個；格式「命名空間-YYYYMMDD-32 位十六進位」，命名空間仍由 MOST 固定（詞彙 `vocab-name`、WI 文字 `wi-text`），呼叫端仍不能自選。取代上方「命名空間加內容雜湊」的設計：內容與 key 脫鉤後，新批次的 key 不會命中舊 run，「舊 run 的譯文配到新原文」不會發生。**後果**：同樣內容事後再送是新 job（原本同一天、同內容命中同一個 run）；手動按鈕連按兩次，會多一次模型呼叫並多扣一次 `TranslateGuard` 額度（只退失敗的），但不會覆蓋譯文（寫入前鎖列重查 `name_en IS NULL`）；自動 worker 以 `FOR UPDATE SKIP LOCKED` 認領，不會兩個 worker 送同一列。單筆同步 flow 本來沒有 key，不受影響。日期保留，理由同 2026-12-15 追記。
  - **追記（2026-12-21，ai_service 2026-12-18 回覆，Howard 授權）：重送語意確認。** ai_service 確認：同一批的 job 與 run 在同一個交易建立；
    已建立後才 5xx 或斷線，同 key、同內容在 24 小時窗口內重送回同一個 job／run（狀態為當下狀態）；交易提交前的 5xx 什麼都沒建立，重送正常建新 job。
    內容（含術語表的順序與內容）不同時同 key 回 409 `IDEMPOTENCY_KEY_CONFLICT`；同 key 併發重送只建一個，極少數競爭回 409「稍後重送」。
    新 key 格式符合其契約 §3.3.4。**MOST 端不需改**：同一批的重試送的是同一份 body（同一個 dict），內容一定相同；批次同時只送一個（程序內鎖），
    不會有同 key 併發；萬一收到 409，歸為 `REQUEST_REJECTED`、不重試，那一批列維持待翻譯，下一輪以新 key 再送。
    ai_service 另告知：其應用日誌已啟用（預設 INFO），保留期每輪結果可在容器日誌看到。
- **實跑**（2026-12-14，常駐 ai_service，`qwen2.5:7b`）：同步單筆 4 句都成功。英→中「用兩手從传输帶取下機箱」回報 `simplified_chars=[传, 输]`（單筆現在看得到）。「拿取16條DIMM插入主板，按壓3秒並確認2次」→「Insert 16 DIMMs into the motherboard, press for 3 s and confirm 2 times.」，這次沒有回報（有照規則譯 3 s）。批次 8 筆全成功，輪詢 8 次、約 7.4 秒，1 筆回報 `simplified_chars`。

**V5 第三刀完成狀態**（2026-12-15，候選物件英文名自動翻譯，實現 D4「寫入時翻譯」，依審查建議，Howard 授權）：
- **做法**：背景 worker `services/v2/vocab_auto_translate.py`，隨 app lifespan 啟停（與 parse worker 同模式，`main.py`）。不在建立候選當下翻：建立發生在使用者的請求交易裡（解析、存檔、手填），外送要數秒到數十秒，存檔不能等翻譯，翻譯失敗也不能影響存檔。
- **範圍**：只挑 `status='candidate'`、`name_en` 為空、未刪除、啟用、不是工具（`kind=tool` 不翻，同第二刀）的候選；解析、手填、匯入建立的都算。正式詞彙不自動翻，仍走「補英文名稱」按鈕。
- **輪詢**：每 `DDM_AI_TRANSLATE_AUTO_INTERVAL_S` 秒（預設 30、下限 5、格式錯回預設）一輪，每輪最多 20 筆；有積壓時不等待直接下一輪。實際翻譯沿用第二刀的 `translate_missing_names`（同樣的譯名驗證、術語表、側表狀態 `machine`，稽核 actor 為 `system:auto-translate`）。
- **認領與退避**：`FOR UPDATE SKIP LOCKED` 認領，以 `jsonb_set` 原子更新 `attributes.auto_translate={attempts,last}`（只改這個鍵，不覆蓋外送期間寫入的 `merged_into`、`aliases`），commit 後才外送，外送期間不持列鎖。退避 10 分鐘。該筆本身失敗保留嘗試次數，滿 3 次不再自動翻，留給人按「補英文名稱」。整次外送失敗（`ai_error`：連不到、額度、熔斷…）退回嘗試次數、只留退避。翻譯 runtime 不可用時整輪跳過、不認領。多個程序同時跑也安全。
- **額度**：worker 的 actor 固定 `system:auto-translate`，額度與人工共用 `TranslateGuard` 的同一份每日額度。每日額度剩餘低於一半時 worker 停到隔天，留一半給人工按鈕；非預期例外或被取消時退額度（`translate_missing_names` 補上）。
- **開關**：`DDM_AI_TRANSLATE_AUTO`（預設開）只決定 worker 是否啟動。實際外送仍須 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED`（預設都關）同時開，所以預設部署不會外送。啟動 log 會說明。測試的 `conftest` 關掉 worker。
- **紀錄**：每批一行摘要 log（筆數、結果分類，不含名稱）。單輪例外只記例外類型、不記訊息（DB 例外可能帶 SQL 參數）。
- **與 ADR-037 D4 的關係**：D4「AI 建議逐項人工採用」管的是 motion 與解析結果。自動翻譯只寫「機器翻譯、待覆核」的顯示文字（`name_en_state=machine`），不進 TMU、不影響 `content_hash`，覆核仍由人在英文覆核分頁完成；機器譯名覆核前不當術語，候選合併時也不記成同義詞（第二刀規則不變）。外送範圍屬 ADR-037 D7 的翻譯外送例外。
- **已知**：(1) 機器譯名寫入後，之後存檔重算的 `narrative_en`（可重生快取）會用未覆核譯名，不影響 TMU 與 `content_hash`。(2) 額度只在程序內計數：多 worker 時上限是倍數，重啟歸零。(3) 第二刀已知限制 (1)(3) 仍在。
- **實跑**（2026-12-15，測試庫，常駐 ai_service，`qwen2.5:7b`）：解析路徑（resolve）建 3 個候選，一輪全部翻好：散熱片→Heat sink、主機板插槽→Motherboard slot、左側料盒→left side tray。「料盒」譯成 tray，品質仍需人覆核。

**V5 第四刀完成狀態**（2026-12-15，WI 文字英文：作業名稱 `wi_group`、子動作 `sub_activity`，實現 D4 表中「WI 句子、分項描述」「作業名稱」兩列，依審查建議，Howard 授權）：
- **設計理由**：不在 `wi_rows` 加英文欄，改用翻譯記憶表 `wi_text_translations`（migration `v2_0061`）。同一句話會出現在很多列與多份工時表（另存新檔、複製）；一句一份譯文，跨工時表共用，覆核一次全部適用。`wi_rows`、存檔、另存新檔、`content_hash`、`revision`、TMU、LB 匯出都不動；中文改了就是另一句，舊譯文不會套到新句子上。~~只做 zh→en（zh-TW 是權威語言，英文不回寫中文）。~~ 2026-12-17 起放寬為雙向，見 D4 追記二；英文原文仍不被改寫，zh-TW 仍是權威語言。`wi_group` 是 WI 層（作業名稱＝WI 語句），`sub_activity` 是 motion 層。
- **表**：`wi_text_translations`：`source_text`（中文原文，1–2000 字，與 `source_lang`／`target_lang` 組唯一）、`target_text`（英文，1–4000 字，可空＝待翻譯）、`auto_attempts`、`auto_last_at`。`i18n_review_state` 的 `entity_type` 加 `wi_text`、`field` 加 `text`；`workflow_audit_log.entity_type` 加 `wi_text`。downgrade 在有任何翻譯記憶、`wi_text` 覆核列或稽核列時拒絕。
- **登記**：沿用第三刀的背景 worker（`vocab_auto_translate`），每輪先翻候選物件、再跑 WI 文字（`run_wi_text_once`），兩部分各自隔離，一邊持續失敗不拖垮另一邊。登記最多每 5 分鐘一次、每次 ≤ 500 句；來源是草稿與已核准工時表（不含已退役）列上含漢字的 `wi_group`、`sub_activity`。編輯區草稿不登記，寫入工時表後才算。（2026-12-17，WI 文字英→中，依審查建議，Howard 授權）登記依內容判斷方向：含漢字→zh→en；沒有漢字且有 3 個以上連續拉丁字母的單字→en→zh（`OK`、`M3` 不登記）；同一句只有一個方向。首次上線時既有工時表的句子分數輪登記。
- **翻譯**：每輪 20 句、批次外送；`FOR UPDATE SKIP LOCKED` 認領，退避 10 分鐘、滿 3 次不再自動翻。服務面整次失敗（`AiServiceError`）不算嘗試，只留退避；MOST 端組出不合規輸入（`TranslateInputError`）保留嘗試次數。額度與候選物件共用 `TranslateGuard` 與同一個 actor `system:auto-translate`，每日額度剩餘低於一半時停到隔天（留給人工）。寫入前鎖列重查，仍是待翻譯才寫，人先在覆核分頁填了就不蓋。術語表同詞彙判準（正式詞彙、`reviewed` 或 `unverified`、出現在這批文字裡）。外送另須 `DDM_AI_SERVICE_ENABLED` 與 `DDM_AI_TRANSLATE_ENABLED`。
- **譯文清理**：沿用詞彙的 `_clean_en`（`sentence=True`）：只收拉丁字母、數字、標點，拒含漢字，過長不截斷直接拒，去控制與 bidi 字元、合併空白；句子再加兩條：開頭 `=` `+` `-` `@` 拒（試算表公式注入），長度不超過原文的 6 倍加 40 字。詞彙名稱的開頭規則維持 `=` `+` `@`（保留 `-` 開頭，例：`-5V rail`）。
- **覆核**：沿用 ADR-032 側表，`entity_type=wi_text`、`field=text`（必須成對）、`scope_key`＝翻譯記憶 id，落盤欄 `target_text`；機器翻譯寫 `source='machine'`，覆核走英文覆核分頁新增的「工時表文字（作業名稱、子動作）」類型與進度卡。人工譯文（`mark_reviewed` 帶 `target_en`）對 `field=text` 套用同一套清理，不合格 422 `I18N_REVIEW_TARGET_INVALID`。覆核率分母包含 `wi_text`（D4：所有使用者看得到的欄位都要雙語），首次上線待審清單會變長。細節見 ADR-032 D5／D6 補記。
- **讀取與畫面**：`GET /api/v2/worksheets/{id}/text-translations`（任何登入者，同 `GET /worksheets/{id}`）回這份工時表用到的句子的英文與狀態（`missing`、`machine`、`unverified`、`stale`、`reviewed`）；還沒登記的句子不回。前端 `features/wi-workbench/textTranslations.ts` 每分鐘重讀；作業大綱在中文下方顯示英文與未覆核標示，作業欄輸入框 `title` 顯示英文。
- **與其他 ADR 的關係**：外送範圍屬 ADR-037 D7 的翻譯外送例外（第四刀擴到 WI 語句）；自動翻譯只寫「機器翻譯、待覆核」的顯示文字，不進 TMU，不違反 ADR-037 D4。
- **實跑**（2026-12-15，測試庫，常駐 ai_service，`qwen2.5:7b`）：一輪 20 句全翻好。例：「掃主板序號」→ Scan the motherboard serial number；「電動起子鎖附 CPU 散熱片螺絲 x4」→ Use an electric screwdriver to tighten the CPU heat sink screws x4；「擕除螢幕保護膜」→ Remove the screen protector film。品質仍須人覆核。
- **已知限制（未做）**：(1) `sub_activity` 的英文已登記翻譯，畫面尚未顯示。(2) 英文未接 Excel／LB 匯出；要接之前須決定核准時是否凍結譯文快照，因為共用譯文可被事後改動。(3) 編輯區草稿的語句不翻。(4) 翻譯記憶不清理孤兒（沒有任何工時表列再用的句子）。(5) ~~en→zh 未做。~~ 已於 2026-12-17 完成（v2_0062，見 D4 追記二）。(6) ai_service 契約 §10.13 的保留期機制仍未提供，上線前須確認：WI 語句會留在 ai_service 的 provenance 與 job 列。(7) 額度只在程序內計數，多 worker 各自計（同第三刀）。

**V5 追記：英文名稱反向翻成中文**（2026-12-17，Howard 選 A，依審查建議，Howard 授權）：詞彙名稱英→中已實作，規則見「D4 追記二」。**WI 文字英→中已做（v2_0062）**（2026-12-17，依審查建議，Howard 授權），規則見同處「WI 文字的雙向翻譯」。

**V6 完成狀態**（2026-12-11，接 poc006，依審查建議，Howard 授權）：
- **上線**：ai_service 2026-12-11 通知 `most-wi-motion-parse-poc006` 上線（`qwen2.5:7b`，shadow）。ai_service 只載 `qwen2.5:7b`，`poc005` 不再使用。
- **schema 與切換**：複本 `wi-motion-parse-v2.constrained.schema.json`，sha256 `738bfc9e827906455dd5651bb864bc1f67ae1c9d16aad62e4556c3ae0f9506fc`，來源 ai_service main `658d5d4`，登記在 `ai_integration/schema.py` 的 `SCHEMAS`。切換只改 `DDM_AI_SERVICE_BUNDLE_CODE`；程式預設值仍是 `poc003`，部署時必須明設 `poc006`。
- **mapper**：讀 `from`／`to`／`component`（可空、經文字清理）與 `from_inferred`／`to_inferred`（只在對應文字有值且為 true 時成立；非布林記 `flag_invalid`）。這些是語意文字，只進 provenance `motion_labels` 與候選物件，不進 TMU。
- **推定旗標不可靠**（poc006；poc007 改由 MOST 判斷，見「V6 追記」）：旗標由模型自報（樣本「從料盒拿取」仍被標推定）。只用來在草稿列標「AI 推定（句子沒寫）」與記候選來源 `ai_inferred`；不能把「沒有標推定」當成句子有寫的證據，也不得作為自動採用依據。文字取自規則解析時不採用推定旗標。
- **CM from**：`poc006` 的 CM `from` 一律 null。Howard 已裁示正確規則是「CM 有移動起點時可填，沒有才 null」，下一個 bundle code 實作，時程待定。（2026-12-17 已在 poc007 實作，見「V6 追記」。）
- **適用範圍**：只適用路徑 A（單句）；整份上傳（路徑 B）不用 `poc006` 的新欄位。單句 20 個 motion 上限不變；ai_service 實測加欄後 22 個起會 422 `SCHEMA_VALIDATION_FAILED`，真實句子上限可能低於 21，遇到要回報該句。
- **量測**（2026-12-11，拋棄式庫，正式程式路徑）：smoke 4 句全部 ai_service，p50 5.5 s。30 句 latency 全部 ai_service、0 降級、0 失敗、4 句命中 MOST 快取，p50 4.2 s、p95 7.7 s、max 12.0 s、無超過 15 s。37 個 motion 中 from 5、to 22、component 6 筆有值，from_inferred 5、to_inferred 15。拆分規則依 ai_service 的 MiniMOST 草案 v1，IE 未確認；品質不代表正式。

**V6 追記：接 poc007**（2026-12-17，依審查建議，Howard 授權）：
- **上線與複本**：`most-wi-motion-parse-poc007`（`qwen2.5:7b`，shadow，只適用路徑 A）。複本 `wi-motion-parse-v3.constrained.schema.json`，sha256 `e6b328bb78eace6da376250b725e66352209af93f26e042cf630e61921faa862`，來源 ai_service `6ee900d`（檔案最後修改 `0af29e0`），登記在 `SCHEMAS`，`derive_inferred=True`。程式預設 bundle 仍是 `poc003`；部署須明設 `DDM_AI_SERVICE_BUNDLE_CODE=most-wi-motion-parse-poc007`（部署設定決定，程式未改預設）。`poc003`～`poc006` 行為不變。
- **輸出差異**：沒有 `from_inferred`／`to_inferred`。GM 的 `to` 必填且非 null（句子沒寫目的地時模型自行推定）；CM 的 `from` 在有移動起點時可填（落實上方「CM from」裁示）；中文輸出一律 zh-TW；寫出 from／to 時沿用句子原用詞。簡體中文由 ai_service 驗證器擋，重試一次仍不合回 422 `SCHEMA_VALIDATION_FAILED`，MOST 把該句降級為規則解析（與 `MODEL_OUTPUT_INVALID` 同一路徑，不是新行為）。
- **「推定」由 MOST 判斷**（`mapper.is_inferred`）：拿 from／to 的值和實際送出的原句比對（`wi_statement`；Excel 匯入列為 description 文字，不含手別與數量）。兩邊先正規化：NFKC（全形轉半形）、去除全部空白、不分大小寫；MOST 另去除不可見字元（零寬、bidi、控制、填充字元），這只會讓原本會判推定的變成明寫。值在句子裡找得到＝明寫，找不到＝推定；值為 null 一律不推定；正規化後為空字串視為推定。
- **已知限制**：(1) 短字串可能碰巧出現在句子裡而被判為明寫。(2) 模型改寫或翻譯過的值、英文句配中文輸出，都判為推定（偏安全方向）。(3) GM `to` 必填，沒有目的地的句子一定會有推定的 `to`，`ai_inferred` 候選與歸區、距離檢查會變多；這些仍是要人確認的候選。
- **不變**：旗標只用於顯示（標「AI 推定」、候選來源 `ai_inferred`、`row_checks` 的 `ai_inferred` 提示），不是自動採用依據，不進 TMU；文字取自規則解析時不採用推定旗標。
- **實測**（2026-12-17，真 ai_service，shadow `poc007`）：4 句皆 ok，含 1 句簡體中文句，3–8 s。
- **待辦（跨 repo）**：ai_service 契約 §3.5.6 仍寫「MOST 切換確認尚未收到」；切換確認須由 Howard 送給 ai_service，尚未送出。

**V4 完成狀態**（2026-12-11，ADR-040 V4，依審查建議，Howard 授權）：
- 步驟 1 手填改為交錯句型列。GM：使用手｜從哪裡｜A1｜B1｜G｜目標物｜元件｜A2｜B2｜P｜到哪裡｜A3。CM：…｜M｜到哪裡｜X｜I｜哪裡｜A3。每列下有摘要列：動作類型、使用手、基礎 TMU、頻率、有效 TMU、CT、SIMO、納入總時間、MI 語句。版面同舊「MOST 工作台」。
- 格位內容仍由既有格位視窗編輯，保留 DSX A3 建議。
- **已知缺口**：「元件」與 CM 的「哪裡」只進 MI 預覽語句，不存進草稿或工時表（資料只有 object／from／to／tool 四個詞彙欄）。畫面已標「（僅預覽）」。
- 後續（V2 已處理，見上方「V2 完成狀態」）：V2 以加法演進補 `component`（對應 ai_service 新 bundle 的 component 欄，ADR-011）；CM 的「哪裡」另存或併入 `to`，在 V2 決定。
- 2026-12-17 追記（詞彙欄改搜尋視窗，依審查建議，Howard 授權）：句型列的詞彙欄（從哪裡、目標物、元件、到哪裡）不再用小型下拉，改為點擊開啟搜尋視窗（`shared/ui/PickerDialog.tsx`，`editor/FlowRow.tsx` 使用），因為詞彙量會變大。視窗可用中英文搜尋、最近使用的排前面、支援鍵盤；Esc 只關視窗、不關外層；可就地建立新候選與清除。元件為純呈現，詞彙資料與建立候選仍走原有 API；原 `shared/ui/ComboBox.tsx` 已刪除。

## 5. Howard 確認（2026-12-10，全部同意）

1. 身體中心預設 95 cm、彎腰 50 cm、伸高 150 cm 這三個預設值。
2. §4 的交付順序（V1–V4 不依賴 ai_service，可先做；V5、V6 等 ai_service）。
