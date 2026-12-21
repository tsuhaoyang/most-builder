# ADR-043：物件分三類、角色與物件分開、AI 不補位置

## 狀態

🟢 **accepted**（2026-12-20，Howard 核可全文與 §8 五項建議）。2026-12-18 起草；方向由 Howard 2026-12-18 驗收時逐項決定（§7）；
經 spatial-distance、nlp-compiler 領域審查一輪並修訂。上線前實作，分三段上線：D4 → D1–D3（含搬移）→ D5。

- **關聯與修訂範圍**（對既有不變量的逐條影響見 §6）：
  - [ADR-040](ADR-040-zone-first-parse-candidate-objects-bilingual.md)：**取代 D1 追記〈推定的 from／to〉**（D4）；
    **修訂 D2**「元件不歸區，沿用目標物的區域」（元件成為零件，見 D1）；D1「同一 SKU 再次輸入，已歸區的物件自動帶入」**擴充**為 D5；D3、D4 不變。
  - [ADR-041](ADR-041-six-step-flow-and-row-lifecycle.md) §3.5：區域類型由五種改為**新擷取四種、讀取五種**（D3）；版本制不變。
  - [ADR-038](ADR-038-unified-wi-workspace-and-two-stage-distance.md) D5.2：**修訂端點規則**（D2）；人端位置、門檻、只算公分、建議需人確認不變。
  - [ADR-037](ADR-037-ai-service-integration.md) D3「AI 估計值不進 TMU」不變；本 ADR 再收緊為「AI 推定的位置不進資料」。
  - [ADR-011](ADR-011-schema-evolution-and-contract-stability.md)：詞彙種類改值是**破壞性變更的例外**，處理見 §5 第 5 項。
- **起因**：2026-12-18 Howard 驗收步驟 3「物件歸區」（同 SKU v2 已核准、v3 新版，93 個物件）：
  1. 同一個東西出現多次：詞彙按「目標物／元件／從哪裡／到哪裡」分種類，`slide rail` 當目標物 3 列、當到哪裡 7 列，
     就是兩個詞彙、要歸兩次區（同例：foam box、K2X bracket、chassis）。
  2. 出現 Excel 裡沒有的詞：poc007 規定 GM 的 `to` 必填，句子沒寫時模型自己編（「手」28 列、「料架」15 列、
     「工具架」14 列、floor、shelf、wall mount…；93 個物件中 32 個是推定）。
  3. 看不出哪些是沿用上一版、哪些要處理（實際 93 個全部已從 v2 帶入歸區）。

## 1. 原則

**歸區只是為了讓物件有座標。** 一個物件是工作站上的一個東西，只有一個位置；它在某一列扮演什麼角色
（從哪裡、目標物、元件、到哪裡），是那一列的事，不是物件的種類。

## 2. 決策

### D1 物件分三類

| 類別 `kind` | 是什麼 | 例 | 可歸的區域類型 |
|---|---|---|---|
| `part` 零件 | 會被拿取、被組裝的東西（含原本的元件） | slide rail、螺絲、K2X、標籤 | 只能拿料區 |
| `tool` 工具 | 拿來操作的器具 | 電動起子、掃描槍 | 只能工具區 |
| `place` 地點 | 放東西或作業的位置、設備、容器 | 料盒、托盤、料架（拿料區）；治具（治具區）；垃圾桶（垃圾區） | 任何區 |

- `hand`（手）保留：不歸區、不是座標（見 D2「到手上」）。
- 舊種類 `object`、`component`、`from`、`to` 不再寫入（搬移見 §5）。
- 一個物件在步驟 3 只出現一次、只歸一次區；清單顯示它在這份工時表裡當過哪些角色（含元件）與各幾列。
- **歸區檢查**：`PUT /worksheets/{id}/object-zones` 只對**這次有變動的項目**檢查類別與區域類型，不符回 422 `ZONE_KIND_MISMATCH`（錯誤信封＋中英訊息）；
  既有的不符歸區（搬移留下的）不擋存檔，只在清單標「需重新歸區」。
- **需要歸區的物件**依角色與類別決定（`row_checks.object_not_zoned` 同步改）：地點、工具在任何角色都要；零件只在它的座標取自拿料區時才要（D2）。
- **改類別**：
  - 候選物件（只屬於這個 SKU）：analyst 在步驟 3 可改。改後與新類別不符的歸區要使用者確認才清，畫面列出會受影響的草稿工時表。
  - 正式詞彙（跨 SKU 共用）：只在主數據詞彙頁、approver 以上可改，留稽核；改到或改離 `tool` 會改變 LB 匯出的 tool-held 判定，畫面要先提示。
  - 已凍結版本的距離與 LB 匯出不因改類別而重算（它們只在存檔、匯出時讀當下類別；凍結版本不再存檔；LB 匯出見 §4）。

### D2 角色與物件分開，距離依角色找座標

每列仍有五格：從哪裡、目標物、元件、到哪裡、工具（`wi_rows` 的 `from_vocab_id`、`object_vocab_id`、
`component_vocab_id`、`to_vocab_id`、`tool_vocab_id` 不變）。各格可選的類別：

| 格 | 可選 |
|---|---|
| 目標物 | 零件、工具（例「拿電動起子」） |
| 元件 | 零件 |
| 從哪裡 | 零件、地點、工具 |
| 到哪裡 | 零件、地點、工具、手 |
| 工具 | 工具 |

端點（A1／A0＝人→起點、A3（GM）／M3（CM）＝起點→終點、A6＝終點→人，不變）：

- 起點＝從哪裡；從哪裡空著時用目標物（不變）。終點＝到哪裡（不變）。
- 座標依「物件類別＋所在格＋GM／CM」：

| 物件 | 用哪裡的座標 | 端點 `source` |
|---|---|---|
| 地點、工具（任何格） | 它自己的歸區（物件座標，否則區域中心；不變） | `object_coordinate`／`zone_center` |
| 零件，GM 的目標物（去拿它） | 它自己的歸區（拿料區） | 同上 |
| 零件，其他情況（GM 的從哪裡、到哪裡；CM 的目標物、從哪裡、到哪裡） | **治具區**：零件此時已在產品上，產品在治具上 | `fixture_for_part` |
| 手（到哪裡） | 不是座標，見下 | — |

- **治具區怎麼選**（`fixture_for_part`）：
  - 釘住的設置版本只有一個治具區 → 用它。
  - 有兩個以上 → 用該工時表指定的預設治具（`most_worksheets.default_fixture_zone_id`，可空，須是釘住版本的治具區；步驟 3 在有多個治具區時顯示一個選單）。
    沒指定 → `needs_ie`（`reason=fixture_ambiguous`）。
  - 沒有治具區 → `unavailable`（`reason=no_fixture_zone`）；擷取設置時若沒有治具區，畫面警告。
- **起點與終點都是 `fixture_for_part`**（例「從機殼取下螺絲放到 slide rail 上」）：不算 0，標 `needs_ie`（`reason=same_fixture_endpoints`），不寫值。
- **到手上**（到哪裡＝手，例「把螺絲交到左手」）：A3／M3 與 A6 標 `needs_ie`（`reason=to_hand`），由 IE 填；不寫 0（§8 第 2 項）。
- `needs_ie` 的新理由在 `suggest_slot` 處理：端點沒有座標但有理由碼時回 `needs_ie`，其餘沒有座標仍回 `unavailable`（現行只有 a6／m3 門檻會 `needs_ie`）。
- 草稿距離指紋（`compute_fingerprint`）加入每個端點的類別、`source` 與選用的治具區 id，改類別或改預設治具會讓草稿判 `compute_stale`。
- 元件不參與距離（不變）。

### D3 區域類型：新擷取四種，讀取五種

- 組裝在產品上進行，產品在治具上，所以不需要組裝區；零件被組裝時的位置由 D2 決定。
- `ZONE_TYPES` 拆成兩組：寫入（DSX 回應、新擷取）只接受 `pick`／`tool`／`fixture`／`trash`，收到 `assembly` 整份拒絕
  （`DSX_UNREACHABLE`，同其他格式錯誤）；讀取（既有版本）接受五種。`ck_zone_categories_fixed_codes` 保留 `assembly`，只為既有版本。
- 既有設置版本不可變，已存的 `assembly` 區域保留可讀。以舊版為底擷取新版時，歸在組裝區的物件會依現行規則落入 `dropped`，這是預期的；步驟 3 把它們列成「需重新歸區」。
- DSX 契約升為 v3.2；DSX 尚未開發，直接改。同步：`docs/architecture/dsx-station-layout-contract.md`、`docs/architecture/dsx-handoff/**`（README、fixtures、`check_dsx_contract.py`）、
  `scripts/dsx_dummy_server.py`、`scripts/build_dsx_handoff.py`、`tests/unit/test_dsx_handoff.py`。

### D1–D3 實作追記（2026-12-20，實作 PR，依審查建議，Howard 授權）

- **跨類別比對提前到這一段**：解析連詞彙與手動新增候選（`resolve`）已不分類別找同名物件（零件、地點、工具一組；手一組），
  否則新版唯一索引下會再出現同名的零件與地點。比到的類別不是那一格可選的（例：目標物格對到地點）→ 不連、不另建，
  記在草稿 `parse_snapshot.kind_mismatch`；畫面提示留到 D5。
- **每格可選的類別只在畫面上限制**（選單只列可選類別、「＋ 新增」用該格的預設類別）；存檔不另外擋，因為既有列可能有舊資料（例：從哪裡是手）。
- **預設治具在這一段就做**（§8 第 3 項）：`PUT /worksheets/{id}/default-fixture`（analyst、草稿限定、須是釘住版本的治具區，
  否則 422 `FIXTURE_ZONE_INVALID`）；改用新版設置時依區域編號帶過去，另存新檔沿用。
- **改類別**：`PATCH /vocab/{id}` 帶 `kind`；歸區不符 → 409 `VOCAB_KIND_ZONES_CONFLICT`（列出筆數與設置版本），帶 `clear_conflicting_zones` 才清；
  正式詞彙 analyst → 403。
- **合併**：零件、地點、工具之間可以合併（`VOCAB_MERGE_INVALID` 只擋手與其他類別互併）。
- **migration v2_0063**：舊 CHECK 名稱在早期被命名慣例套了兩次（`ck_work_vocab_items_ck_work_vocab_items_kind`），兩種名稱都清。
  改到 `wi_rows` 的草稿工時表 `content_hash` 設為 NULL（下次存檔重算）。在 Howard 驗收資料的複本上試跑：合併 11 筆（例：`to「slide rail」→ part「slide rail」`、
  `to/from「chassis」→ part「chassis」`）、2 筆歸區衝突、22 筆需重新歸區（多數是零件歸在工具區或舊組裝區）。
- 草稿計算指紋改為含端點類別、出處、區域與理由：上線後既有待確認草稿都會判「計算過期」，確認時自動重算一次。

### D1–D3 審查修正（2026-12-20，實作 PR 審查，依審查建議，Howard 授權）

- **工具不與零件、地點合併**（修訂 §5 第 3 項「與工具同名的零件或地點 → 併入工具」）：LB 匯出的工具持有判定看 `kind == 'tool'`，
  跨工具合併會改變匯出。v2_0063、候選合併、升格比對都只在零件↔地點之間合併；工具只併工具、手只併手。
- **改類別不准改變已凍結版本的匯出**：詞彙被已核准、已退役版本的列用到時，不能改到或改離工具（409 `VOCAB_KIND_USED_BY_FROZEN`）；
  草稿裡用到它的格放不下新類別 → 409 `VOCAB_KIND_FIELD_CONFLICT`；已凍結工時表釘住的設置版本裡的不符歸區不清（標「需重新歸區」）。
- **候選合併**：目標類別要能放進草稿裡用到候選的每一格；目標類別不能歸的區域不帶過去（回報 `zones_dropped`）。
- **從哪裡也可以是手**（「從右手交到左手」，D4 保留這類明寫）：距離理由 `from_hand`，需 IE 裁決。
- **同一個治具中心不算 0**：起點與終點在同一區、且至少一端是產品上的零件（例：從機殼拆螺絲放到治具上）→ `same_fixture_endpoints`。
- **零件只在座標取自拿料區時才要歸區**：GM 目標物而且沒寫從哪裡（寫了從哪裡，起點是從哪裡）。
- **存檔帶被合併掉的 id**（畫面還沒更新）→ 改指保留者（候選合併與 v2_0063 都適用，沿鏈走到底）。
- **改預設治具**：刪掉該工時表已存的距離建議、記稽核。
- **解析時類別不符**：草稿列上說明「解析出『料盒』，但它是地點，不能當目標物」（D5 之前的最小提示）。
- **v2_0063**：保留者先比啟用、再比正式；兩筆都有外部碼且不同的不併（報告）；報告預設寫到 `data/migration-reports/`（0600、不覆蓋）。
- **DSX 收到 `assembly` 整份拒絕**是收緊輸入：DSX 尚未開發、契約先改（Howard 2026-12-18），不設過渡期。

### D4 AI 不補位置（取代 ADR-040 D1 追記〈推定的 from／to〉）

- **原則**：句子沒寫的從哪裡、到哪裡**留空**，由使用者補；判不準時寧可丟（使用者補一格），不要留下編出來的位置。
- **判斷**（所有 bundle 一律用原句判斷，不再採用模型自報的 `*_inferred` 旗標）：
  - 以 `mapper.is_inferred`（正規化後的子字串比對，ai_service 契約 §3.5.6）判斷值是否出自原句；不出自原句就丟。
  - 值是「手」類詞（手、左手、右手、雙手、hand、left hand、right hand、both hands）時，只有原句含「到／交到／放到＋該詞」或 `to … hand` 才保留為 `hand`，否則丟；
    這是為了擋「右手抓握…」這種句子裡本來就有「手」字造成的誤判。
  - 模型把原句用字改寫（例原句「起子」、輸出「電動起子」）會被判為推定而丟掉，這是刻意的偏向。
- **丟掉的值**：記在草稿 `parse_snapshot.dropped_inferred`（`{from?: text, to?: text}`，稽核用），不建候選、不顯示、不進任何格。
  `ai_parse_runs.provenance` 仍原樣保存模型輸出（ADR-037 D1 稽核，刻意保留）。
- **留空的結果**：
  - 從哪裡空 → 起點用目標物（D2 既有規則，不是補值）。
  - GM 到哪裡空 → A3、A6 `endpoint_missing`，該列沿用既有檢查 `distance_missing`（擋確認），檢查結果帶 `field=to_vocab_id`，畫面顯示「待補：到哪裡」。
    使用者在編輯器選既有物件、選「手」、「＋ 新增」自訂詞，或標「此動作無距離」。
- **驗收**：上線前用 Howard 這份 v3 的 99 列重跑解析，列出保留與丟掉的值各幾個、抽查誤丟與誤留，結果附在實作 PR。
- **既有資料清理**（一次性，只動 pending 草稿）：
  - 只清「`parse_snapshot.objects[f].inferred=true` 且目前該格的 vocab id 與 snapshot 記的相同、且該列沒有人改過該格」的從哪裡、到哪裡。
  - 清理經 `row_records.record()` 記 `system` 事件，之後重算距離與 `cycle_hash`。
  - 只被推定產生的候選物件：**全域沒有任何引用**（任何草稿、任何版本的 `wi_rows`、歸區、距離建議、DSX 建議、BOM）才軟刪；有引用的保留，`candidate_source` 不改。
  - 已寫入工時表（含已核准版本）的列不動。
- D4 之後 `draft_distance_service.inferred_of` 與步驟 3 的「AI 推定」標示不再有來源，一併移除。

### D4 追記（2026-12-20，實作 PR 審查，依審查建議，Howard 授權）

- 「手」類詞的明寫條件：到哪裡＝原句有「到／交到／放到／交給＋該詞」，或英文 `to／into／onto [the] <該詞>`；
  從哪裡＝「從／由／自＋該詞」，或英文 `from [the] <該詞>`。左右手要對得上（`right hand` 對 `to the left hand` 算推定）；
  英文 `in <hand>` 是持握處，不算；「到手套」「到手臂」等（手字後接套、臂、指、腕…）不算。
- 每列檢查由六條減為五條（`ai_inferred` 移除）；§6 wi-workbench 一列「不增加檢查」改讀為「少一條 `ai_inferred`，不新增」。
- 回應欄位 `DraftObjectOut.inferred`、`DraftEndpointOut.inferred` 與檢查代碼 `ai_inferred` 直接移除，不走 ADR-011 的廢止流程：
  唯一消費者是同版部署的 MOST 前端。`candidate_source='ai_inferred'`、provenance 的 `*_inferred` 鍵保留（舊資料讀得回，ADR-037 D1）。
- 一次性清理（`scripts/drop_inferred_locations.py`）：推定的判斷＝舊快照標了 `inferred`，**或**拿該列的原句以現行規則判斷為推定；
  只重算被清的草稿；版本已凍結的工時表整份略過；歸區也算引用（有歸區的候選不刪）；已確認的草稿不清，只列出帶推定位置的列數。
- 驗收（Howard v3，同一份工時表 99 列、68 句有模型輸出）：128 個位置值保留 28、丟棄 100。保留的都是原句寫到的
  （例：onto slide rail、into K2X bracket、from chassis、(Tray)）；丟棄的含「hand」25 個、tool rack、rack、floor、wall mount、scanner 等。
  模型改寫用字而被丟的例：句子「Install Sled to Chassis」、模型給 `chassis slot`。清理會清 72 列草稿。

### D5 同 SKU 新版本：沿用上一版、只處理新的（擴充 ADR-040 D1）

- 步驟 3 分兩區：「沿用上一版（N）」預設收起，可展開改區；「這版新出現（M）」需處理。沿用＝釘住的設置版本已有該物件的歸區。
- **比對**：零件、地點、工具三類**跨類別一起比**（只依所在格允許的類別過濾），名稱的任何一種語言或同義詞（`attributes.aliases`）對到就是同一個。
  - 比到的物件類別不是該格允許的（例：目標物格比到地點「料盒」）：不另建同名物件，在草稿標「類別不符」，請使用者改類別或改選。
  - `identity_names` 改為**排除所有未確認的機器譯名**（中文與英文；以 `i18n_review_state.source` 判斷）。現況只排除機器中文（#87），本 ADR 補上英文。
  - 候選唯一索引改為不分零件與地點：`(candidate_sku_id, CASE WHEN kind IN ('part','place') THEN 'spatial' ELSE kind END, lower(name_zh))`。
- **相似提示**：同 SKU 內，正規化後一方以完整詞包含另一方（英文以單字邊界、中文以字），且較短者英文 ≥ 3 個字母或中文 ≥ 2 個字，
  才提示「是不是 ○○？」。例 `K2X card` 與 `K2X` 會提示；「手」「M3」不會。只提示，不自動合併。
  - 選「是」：新的是候選 → 走現有 `merge_into`（候選併入正式詞彙，只改草稿工時表，新名稱記為同義詞；機器譯名不記）。
  - 兩者都是正式詞彙 → 不在步驟 3 合併，只提示到主數據詞彙頁處理（approver）。
  - 選「不是」：記住這一對，同 SKU 不再提示。

### D5 實作追記（2026-12-21，實作 PR，依審查建議，Howard 授權）

- **沿用的定義改為「這個 SKU 已凍結（已核准、已退役）的其他版本工時表用過」**（取代「釘住的設置版本已有歸區」）：原定義下，新物件在這一版歸區後會立刻跑到「沿用」區，
  使用者分不出哪些是這版新出現的。草稿版本不算（另存新檔、並行草稿不會讓新物件變成沿用；審查建議）。被合併掉的詞彙換成保留者再比。
- 「沿用上一版」區預設收起；其中有要處理的（沒歸區或需重新歸區）就展開。
- 相似提示只拿新出現的物件比上一版用過的物件；名稱用 `identities`（不含未覆核的機器譯名）。每個物件最多提示 3 個。
  「是」只在「新的是候選、上一版的是正式詞彙」時可按（走候選合併，類別相容檢查照 D1–D3 審查修正）；其他情況顯示「請到主數據頁合併」。
  「是」還要類別相容（零件↔地點、工具只併工具、草稿格放得下），否則只提示。依名稱長度差排序取前 3 個。
  「不是」記在 `skus.attributes.not_same_objects`（`POST /worksheets/{id}/drafts/objects/not-same`，analyst、草稿版本限定、
  兩個物件須是未刪除的正式詞彙或這個 SKU 的候選、記稽核）；之後其中一個被合併掉，以保留者比對；超過 2000 對丟最舊的並記 log。
- **同 SKU、同組、同中文名的候選一律共用**，即使那個中文是未確認的機器譯名：唯一索引不允許兩筆並存。這是對「機器中文不得用來合併」的例外，
  只在候選對候選、中文名完全相同時；不影響對正式詞彙的比對與升格。
- 機器英文只排除覆核狀態 `machine`（機器翻、沒人看過）；`unverified`（人填或匯入、沒覆核）照常比對。
- **`identity_names` 排除未覆核的機器英文**，套用在文字對正式詞彙（`_active_match`）、候選對候選、升格比對。後果：機器英文還沒覆核前，
  寫成英文的同一個東西會建成新的候選，之後由相似提示或升格前的人工合併處理。
- 驗收資料（Howard v3）：56 個物件都是 v2 用過的，全部歸在「沿用上一版」，沒有相似提示。

### 改類別：已核准版本用到時另建新物件（2026-12-21，Howard 選 B）

- 起因：驗收時電動起子、掃描器被記成零件（AI 放在目標物格，v2_0063 把目標物轉成零件），要改成工具才能歸工具區；
  但 v2 已核准用到它們，原規則（409 `VOCAB_KIND_USED_BY_FROZEN`）擋住。Howard：「工具就是工具」，物件類別要能改，
  歸區本來就按 SKU 設置版本各自記。
- 作法：改到或改離工具、而且已核准／已退役版本的列用到時，**另建一個新類別的同名正式詞彙**（帶名稱、英文、同義詞、英文覆核狀態；
  外部碼留在舊的），所有**草稿版本**的列與未寫入草稿改指新的（重算 `content_hash`）；舊的軟刪並記 `merged_into`，保留自己的類別。
  已凍結版本的列仍指舊的，LB 匯出不變；新類別能歸的舊歸區複製給新的，不能歸的不帶（例：零件的拿料區 → 工具）。稽核 `kind_split`。
- 不涉工具、或沒有已凍結版本用到 → 照舊直接改類別。`VOCAB_KIND_USED_BY_FROZEN` 保留不用（ADR-011 不收窄）。
- 步驟 3 讓 approver 以上也能改正式詞彙的類別（原本只在主數據頁）；改到或改離工具時先確認。

## 3. 不變的部分

- 歸區按 SKU 設置版本記（ADR-041 §3.5）；工時表釘版；只有草稿工時表能改歸區；同版本草稿共用歸區。
- 距離只是建議、MOST 只算公分、TMU 由引擎算；`needs_ie`／`unavailable` 不寫值、不歸零。
- 候選物件只屬於該 SKU，核准工時表時才升格（ADR-040 D2）。
- 已核准、已退役版本的列不改（ADR-040 D2 合併規則）。

## 4. LB 匯出

- 匯出仍以列上詞彙的 `kind == 'tool'` 決定 tool-held、`name_en` → `tool_id`。搬移不把任何詞彙改成或改離 `tool`（§5 的工具同名合併只改指草稿，被併掉的詞彙保留自己的類別），
  所以已核准版本的匯出結果不變；實作 PR 須跑 `tests/contract/lb` 證明。
- 之後人在主數據改正式詞彙的工具類別，會影響之後的匯出（D1，畫面先提示）。
- `lb_projection/models.py` 的 `VocabKind` 同步新值。

## 5. 既有資料搬移（一支 migration，先備份）

1. **順序**（避免撞約束）：DROP `ck_work_vocab_items_kind` 與 `uq_work_vocab_items_candidate_name` → 在舊種類下分組、合併 → UPDATE 種類 → 建新 CHECK
   （只有 `part`、`tool`、`place`、`hand`；所有詞彙都改到新值，含被併掉的）→ 建新唯一索引（D5）。
2. **種類對應**：`object`、`component` → `part`；`tool` → `tool`；`hand` → `hand`；`from`、`to` → 名稱是「手」類詞的 → `hand`，其餘 → `place`。
   每筆原種類存到 `attributes.kind_before_adr043`。
3. **同名合併**（名稱任一語言或同義詞，正規化後相同；機器譯名不算）：
   - 零件與地點之間、同類別之內 → 合併，保留順序：正式詞彙優先於候選，零件優先於地點，再依引用列數多者。
   - 與工具同名的零件或地點 → 併入工具。（**已由〈D1–D3 審查修正〉取代**：工具不與零件、地點合併。2026-12-20，依審查建議，Howard 授權）
   - **不改已凍結版本**：已核准、已退役版本的 `wi_rows` 不改指、`content_hash` 不變。被併掉的詞彙軟刪並記 `attributes.merged_into`，類別保留自己的；
     距離與步驟 3 依 `merged_into` 找到保留者的歸區，顯示用保留者的名稱。
   - **草稿**：草稿工時表的 `wi_rows`、`wi_draft_rows.content`、`parse_snapshot.objects[*].vocab_id` 改指保留者，`wi_rows` 重算 `content_hash`（同 `merge_into`）。
   - **其他引用**：`sku_object_zones` 移到保留者（衝突見 4）；`wi_row_distance_suggestions`、`dsx_suggestion`、`bom_items` 依 `merged_into` 解析，不改寫；
     `row_events` 是 append-only，不改；`i18n_review_state` 中被併詞彙的列保留，被併詞彙不再出現在待審清單。
   - 同義詞合併到保留者的 `attributes.aliases`（機器譯名不記）；每次合併記一筆稽核 `merged_by_migration`。
4. **歸區衝突**（同一設置版本，兩者歸不同區）：保留保留者的歸區；另一筆列入報告。不自動重算任何距離：已凍結版本維持原值，草稿靠 `compute_stale` 重算。
5. **相容與回退**：
   - API：輸入一個版本期間仍接受舊種類值並映射到新值；輸出只給新值；OpenAPI 與前端型別同版更新。MOST 以外沒有讀詞彙種類的消費方（LB 走匯出檔，不讀 API）。
   - downgrade：合併不可逆，downgrade 拒絕執行（ADR-011 的例外，在此登記）；回退一律還原備份。上線檢查表加「跑 migration 前備份」。
6. **報告**：每個合併、衝突、類別不符、組裝區歸區各一行，輸出到 migration log，並寫一份到 `docs/roadmap/` 供驗收對照。

## 6. 對既有不變量的影響（核可後由 most-doc-sync 同步 `docs/agent-team/domains.yaml`）

| 領域 | 不變量 | 影響 |
|---|---|---|
| spatial-distance | 區域類別固定五種、DSX `type` 限五種 | 改為新擷取四種、讀取五種（D3） |
| spatial-distance | 元件不歸區，沿用目標物的區域 | 元件成為零件；仍不參與距離（D1、D2） |
| spatial-distance | 端點：起點 from（無則 object）、終點 to，座標取自身歸區 | 加 `fixture_for_part`、`to_hand`、`same_fixture_endpoints`、預設治具（D2） |
| spatial-distance | 草稿距離指紋 | 加類別、`source`、治具區 id（D2） |
| spatial-distance | 候選歸區只接受同 SKU、合併時歸區跟著改指 | 不變；新增類別與區域類型檢查（D1） |
| nlp-compiler | AI 推定的 from／to 標「AI 推定」、仍是候選；poc006／poc007 推定旗標只用來標示 | 取代：推定值丟棄，只記 `dropped_inferred`；不再讀模型自報旗標（D4） |
| nlp-compiler | 候選比對同類別、`identity_names` 排除機器中文 | 跨類別比對；排除所有未確認機器譯名（D5） |
| wi-workbench | 每列六條檢查 | 不增加檢查；`distance_missing` 帶 `field`，`object_not_zoned` 依角色與類別（D1、D4） |
| wi-workbench | 每列紀錄一律經 `row_records.record()` | 不變；D4 清理也走 `record()` |
| lb-projection | `kind == 'tool'` 決定 tool-held | 不變；搬移不改任何詞彙的工具類別（§4） |
| i18n | 詞彙名稱覆核狀態 | 被併詞彙不再進待審清單（§5 第 3 項） |

## 7. Howard 2026-12-18 的決定

- 物件只歸一次區，角色不是物件的種類；料盒、托盤、料架要歸區（拿料區）。
- 零件當到哪裡（被組裝）用治具區座標（選 A，不給零件第二個座標）。
- 沒有組裝區；DSX 未開發，契約先改。
- 解析沒有的資料不由 AI 補，留空讓使用者補；使用者可在編輯時新增自訂詞。
- 同 SKU 新版本：上一版有的沿用，沒有的才歸區；中英名稱都要能對照。

## 8. 待 Howard 確認（本文已依建議寫入，不同意再改）

1. **零件在「從哪裡」或 CM 的目標物也用治具區**（D2）：例「從機殼拆下螺絲」「鎖緊機殼上的螺絲」。建議同意：這時零件都已在產品上。
2. **到手上**（D2）：建議 A3／M3、A6 交 IE 填，不由系統假設距離。
3. **多個治具區**（D2）：建議上線前就做「工時表指定預設治具」，沒指定才交 IE。
4. **D4 寧可多丟**：原句沒逐字寫到的位置一律丟、由使用者補。
5. **改正式詞彙的類別限 approver 在主數據頁**（D1）。
