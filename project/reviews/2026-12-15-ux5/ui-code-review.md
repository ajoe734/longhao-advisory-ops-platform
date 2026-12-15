# UX v5 前端實作核讀與派工補強

固定程式基準：`3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`。PR123原稿：`e6860703a5c3fa1743d0031928b95c8d03653df6`。本表以靜態來源與PR增量判斷；不代替瀏覽器或E2E通過紀錄。

## 先處理的實質缺口

- S13 固定報價、內部價值／留存成本情境目前只有導航frame標籤，缺操作工作頁。
- S15.3 應付支出、預算／資產／保證金／成本歸集並未由退款／獎金畫面涵蓋。
- UC21 的資安／個資／供應商／備份復原沒有對應操作模式；現有恢復中心只有簽署／交付／退款三類。
- 共用研究取用目前受特定 delivery 限制，未達所有合格會員共讀共通研究。
- 研究首版需要原稿直接採用；簽署畫面資格與意思確認必須綁本人及已閱確切版本。
- PROFILE增量明列原始答案／人工核對／收件佇列／原通知回執等仍缺；不因增量合併關父任務。

## 設計原稿與渲染副本差異

已對21UC逐步、例外、結果、交接、證據與指標做文字片段比對。PR121的UC11-C省略PR123「只有費用潛力、無新增服務需求」例外：應結束S04，沒有獨立合格下期報價／續約事件、資料用途與聯絡依據時不可自動建立調價案。各screen渲染檔常只保留第一個動作的送出後說明，次要動作請回PR123原JSON。比對片段是否出現不能當完成度百分比。

## 23項既有任務

|任務|觀察狀態|既有可重用功能|下一個最重要工作|
|---|---|---|---|
|UX5-FOUNDATION|MERGED_IMPLEMENTATION_ACCEPTANCE_UNVERIFIED|13 項主導覽、依角色決定入口、11 種共用狀態、我的工作與返回上下文已合併於 #122。；保留既有 UI-01～UI-34 及 UX4 深連結；導航可標記 v5 frame。|保留 #122 外框，為所有 60 frame 建立真實 route/mode/入口對照；無實作 frame 記 missing，不給可點假入口。|
|UX5-PROFILE|PARTIAL_INCREMENT_MERGED_PARENT_OPEN|既有 Customer 360、註冊收件、疑似重複覆核及申辦連結。；#127 補共用狀態、新舊收件摘要、來源不可讀阻擋更正、同工作階段未知結果鎖定與身分切換防護。|S01.1 待核對收件清單→Customer 360 固定 Profile 版本→逐題／原件唯讀核對→必要獨立覆核→寫入可供 UC03/04 引用的結論。|
|UX5-CATALOG|INHERITED_IMPLEMENTATION_V5_GAPS|已顯示來源法人、Pool/Agent、風險／績效時點、來源 hash、上架與快照版本；依 allowed_actions 作產品／研究／法遵審查及暫停。|沿用 Catalog 列表，以選中版本開 S02.1 來源／揭露／核定工作頁，說明修訂建立新版本不覆蓋。|
|UX5-MATCH|PARTIAL_INCREMENT_PR_OPEN|已有 eligible/needs_review/excluded/no_match、可選組合及各自風險／方案版、歷次評估與固定 cohort 指標。；#129 專注評估回應遺失、原操作恢復、412 新舊版本比較；PR 未合併時不可算 dev 功能。|承接 #129，從客戶／申辦帶入客戶與評估版本；清楚顯示可訂閱組合、排除原因、資料期限及規則版本。|
|UX5-SUBSCRIPTION|INHERITED_IMPLEMENTATION_V5_GAPS|現有進度分列客簽、KYC、適合度、公司承接、契約、付款、權益與 LegendFlow 同步；已有承接／終止基本操作。|S04.1 條件矩陣直接連版本化簽署、Profile、匹配與原款項，僅缺項派工作。|
|UX5-DECISION|INHERITED_IMPLEMENTATION_V5_RECONCILIATION|已有具體決策收件／詳情、重複與內容衝突提示、來源／法人／會員邊界及研究關聯；沿用已合併 UX4 決策與後續補研修復。|S05.1 讓每筆列顯示為何待處理、分析師與下一步；從來源查看直接進既有研究工作頁。|
|UX5-RESEARCH|PARTIAL_INCREMENT_MERGED_PARENT_OPEN|已有原研究下載、預覽、上傳新版本、差異、版本覆核、freeze 及簽署；#128 改正外部編修的基底保留、比較與原請求恢復。|S06.1 主動作採用未變原稿；只在分析師選擇時進 S06.2 下載→外部處理→上傳差異，避免所有人重傳原檔。|
|UX5-DELIVERY|INHERITED_IMPLEMENTATION_V5_GAPS|已有通路逐筆狀態、原筆核對重送、更正連結、撤回及報告版本入口；已有訂正／停止／回執基礎。|S08.1 分清共用研究可讀資格與個別建議受眾；以正式 report_version 分類公開範圍，建立本 repo provider 契約與 adapter。|
|UX5-MEMBER|INHERITED_IMPLEMENTATION_V5_GAPS|已有契約別專屬 Portfolio 工作區、用途授權、來源／Agent 關聯、時點／效期、專屬決策與採納／自行回報執行歷史。|S09.1 由客戶與有效契約帶入，選可用授權來源及合格顧問；S09.2 原參照申請／回執狀態，避免重新建立 Agent。|
|UX5-OPPORTUNITY|INHERITED_IMPLEMENTATION_V5_GAPS|已有 S01～S07 來源分頁、規則草案／模擬／核准、入選及排除、原來源商機、聯絡結果與固定方案推薦。|S11.1 提供「為何入選／排除／等待資料」逐條證據及規則版，去重到同人同目標週期。|
|UX5-ATTRIBUTION|INHERITED_IMPLEMENTATION_V5_GAPS|已有分派／下一步、活動證據、轉換提出與主管裁定、來源績效、公司名單及歸屬時間線／策略試算。|S12.1 由候選預覽指派，固定批次與未分派原因；逾時／轉派保留原分母與原責任歷史。|
|UX5-PRICING|MAJOR_OBSERVED_UI_GAP|已有核定固定方案推薦及 subscription 固定價格查詢，可作報價引用；沒有理由重做會員購買前台。|S13.1 服務內容、頻率、成本、容量、固定價格、授權帶、版本與生效日的方案草案／核准／停新售模式。|
|UX5-SERVICE|INHERITED_IMPLEMENTATION_V5_GAPS|已有履約／行政客服來源選擇、同案跨通路、專業轉交、實際分鐘與成果、回覆草稿覆核交付、結案／重開。|S14.1 契約列有義務才產生預定工作，事件有明確服務原因；安排／改期／拒絕／候補與逾期處理保留原承諾。|
|UX5-LEDGER|MAJOR_OBSERVED_UI_GAP_WITH_EXISTING_FINANCE_CORE|已有 PSP/銀行差異、原付款核對、收入認列批次、預收關聯、月結就緒、會計匯出回執與退款來源下鑽。|S15.1 應收→原款項→支付商結算→銀行差額一鏈，第三人付款交受限 AML 中性處理，unknown 查原筆。|
|UX5-BONUS|INHERITED_IMPLEMENTATION_V5_GAPS|已有政策試算與核定、正式計算批次、明細、退款調整、製核分離及薪酬輸出批次。|S15.4 從正式歸因交易帶財會確認 E、未稅已賺收入、退款扣回與政策版本，不手填任意 run 當完成。|
|UX5-REFUND|INHERITED_IMPLEMENTATION_V5_RECONCILIATION|已有原款退款草稿、公式／政策引用、獨立核決、原退款查詢、現金與收入／獎金調整追溯；終止操作另在契約。|S16.1 原申請時間、終止有效日、服務停止、退費金額與其他服務影響分欄，終止依契約成立不等款退成功。|
|UX5-AML|INHERITED_IMPLEMENTATION_WITH_FILING_GAP|已有受限佇列、名單／政策版本、第三人付款來源、調查證據、EDD、異人核決／退回、中性准入顯示。|S17.1 保留正常自動留結果、只將命中／未知／週期例外送專責；S17.2 可指定證據缺項與期限回同案。|
|UX5-COMPLIANCE|INHERITED_IMPLEMENTATION_V5_RECONCILIATION|已有素材版本／核定／退回、通路使用、制度修訂與文件／訓練／申報證據，區分公司正式政策 TBD 與合成核准。|素材工作頁固定版本比對內容、績效與風險揭露，核准的是指定通路、受眾、期間。|
|UX5-PEOPLE|INHERITED_IMPLEMENTATION_V5_SCOPE_GAP|已有任職、資格、訓練、個人交易／衝突、職務異動、獨立覆核、到期／撤回與研究改派／迴避。|S19.1～3 把資格、訓練與利益衝突連到受影響待辦；不靠手填憑證ID判資格，有效證據由權威來源帶入。|
|UX5-AUDIT|INHERITED_IMPLEMENTATION_V5_RECONCILIATION|已有計畫期間／範圍／獨立複查人、來源事件選樣、證據封存hash、取證工時、底稿、缺失、改善補件與獨立退回／結案。|S20.1 計畫核定後依授權範圍查可用母體，缺來源列查核限制，鎖樣保留規則與時點。|
|UX5-OPS|MAJOR_OBSERVED_SCOPE_GAP|已有 signature/delivery/refund 三類原筆恢復中心、correlation／provider篩選、回執、待查／失敗／成功、精確返回焦點；事件與背景工作 telemetry。|沿用原筆恢復元件，擴充相關業務 authority adapter，所有查詢／重送都回原工作物件與現行資格。|
|UX5-KPI|INHERITED_IMPLEMENTATION_WITH_SOURCE_COMPLETENESS_GAP|已有期間／來源模式、三服務線收入成本、分子分母、觀測與待結果、資料gap、來源下鑽及 mock_reconciliation 標示。|S21.4 分收入／現金／預收／成本與預期貢獻，統一期間、服務線、授權可見性與來源品質。|
|UX5-UAT|FULL_V5_ACCEPTANCE_NOT_ESTABLISHED|沿用 UX4 真App/browser入口、Windows receipt/coverage驗證、各模組負向與同世界測試；不另造只點首頁的假E2E。|為89子流程逐項生成入口、fixture引用、角色、預期狀態、必要正反操作與證據路徑，指出使用PR123原始例外。|

## UX5-FOUNDATION · 共用外框、13 項主導覽、我的工作與 11 種共用狀態

畫面：Index、States、S00.1；入口：/work。

### 證據與重用

- `apps/admin/src/App.tsx`
- `apps/admin/src/shell/workbench.tsx`
- `apps/admin/src/shell/states.tsx`
- `apps/admin/src/shell/drafts.ts`
- `apps/admin/src/registry.json`

- 13 項主導覽、依角色決定入口、11 種共用狀態、我的工作與返回上下文已合併於 #122。
- 保留既有 UI-01～UI-34 及 UX4 深連結；導航可標記 v5 frame。

### 待補及待驗

- **verification_gap**：WORKSPACE_NAVIGATION 的 frames 為導航標籤；把 S13.1～S13.3 標在 CRM 入口不代表已有三種報價模式。需由各領域補真實入口及畫面模式。
- **verification_gap**：共用狀態測試通過不能替代各領域載入、未知結果、退回、恢復的接線驗收；父任務的 merge SHA 操作驗收待查。

### 實作拆分

1. 保留 #122 外框，為所有 60 frame 建立真實 route/mode/入口對照；無實作 frame 記 missing，不給可點假入口。
2. 以原操作角色從我的工作開案例、返回，驗篩選、排序、捲動、焦點與草稿；共用 API 變更交 UI steward。
3. 把需要的 11 狀態應用到各領域真實狀態機，明示不適用狀態及理由。

### 可觀察驗收

- 1280/1440/1600 檢查導航、主欄、上下文抽屜、長表格與鍵盤；不存在資料與讀取錯誤分離。
- 更換角色後原敏感草稿與內容不沿用；返回已刪除／不可見列時焦點落在可見工作清單。

沿用測試入口：`qa/test_ux_v5_foundation.py`、`apps/admin/tests/foundation.test.mjs`、`apps/admin/tests/workbench-return-focus.mjs`。

## UX5-PROFILE · 網站資料核對、更正與客戶 360

畫面：S00.2、S01.1、S01.2；入口：/customers、/customers/:id、/applications。

### 證據與重用

- `apps/admin/src/screens/onboarding.tsx`
- `apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx`
- `apps/admin/src/features/customer_identity_application/api.ts`
- `tests/modules/customer_identity_application/traceability.md`

- 既有 Customer 360、註冊收件、疑似重複覆核及申辦連結。
- #127 補共用狀態、新舊收件摘要、來源不可讀阻擋更正、同工作階段未知結果鎖定與身分切換防護。

### 待補及待驗

- **observed_gap**：#127 接回表逐步明列：沒有待核對收件佇列 API、原始答案與原件取用、必要人工核對命令及有效 Profile 結論投影。
- **observed_gap**：更正通知沒有 GET 原通知回執、跨登入／跨分頁未結要求；只重讀收件不能證明通知成功或可重送。
- **observed_gap**：同步調查子工作、源檔損壞與本地同步錯誤權威區別、單筆申辦取消關聯、合併影響表與本人驗證仍缺。

### 實作拆分

1. S01.1 待核對收件清單→Customer 360 固定 Profile 版本→逐題／原件唯讀核對→必要獨立覆核→寫入可供 UC03/04 引用的結論。
2. S01.2 更正選項從原版本欄位產生，版本化通知預覽＋原要求 GET 查詢；未結要求由伺服器去重，重新登入仍能恢復原案。
3. 同頁分流同步調查至 UC21，恢復後返回原核對；身分合併列契約、款項、權益與授權影響，衝突未明不放行。

### 可觀察驗收

- 網站已上傳但本地不可讀，只能查原檔／技術調查；無後台上傳或代改答案。
- 新版在審查中到達，保留意見但重新核對新版；通知逾時重新登入只查原筆，不再發另一要求。
- 不同人共用電話不自動合併；原申辦取消不停止其他有效契約。

沿用測試入口：`tests/modules/customer_identity_application/test_ui_contract.py`、`qa/test_ux_v4_profile.py`、`qa/test_ux_v5_foundation.py`。

## UX5-CATALOG · 模型目錄來源核對與上架審查

畫面：S02.1、S02.2；入口：/catalog。

### 證據與重用

- `apps/admin/src/screens/catalog.tsx`
- `apps/admin/src/features/catalog/CatalogWorkbench.tsx`
- `apps/admin/src/features/catalog/api.ts`

- 已顯示來源法人、Pool/Agent、風險／績效時點、來源 hash、上架與快照版本；依 allowed_actions 作產品／研究／法遵審查及暫停。

### 待補及待驗

- **observed_gap**：現有畫面為展開式型錄表與 review buttons，未呈現 S02.2 要求的新增訂閱／待申辦／既有契約／待交付影響預覽。
- **verification_gap**：需逐項核對說明新版、風險重大變更重評、暫停範圍及恢復原條件；現有 listing 狀態不能代表這些子流程全通。

### 實作拆分

1. 沿用 Catalog 列表，以選中版本開 S02.1 來源／揭露／核定工作頁，說明修訂建立新版本不覆蓋。
2. S02.2 變更前後差異＋受影響契約清單，核定前預覽是限制新售、既有交付或指定標的。
3. 重大風險變更發具體重評引用給 MATCH；單純文案變動不建全員工作，恢復前重查原風險與有效期。

### 可觀察驗收

- 暫停模型 A 不停止模型 B；新售限制與既有服務安排分欄。
- 審查時快照更新使舊決定失效，保留理由；恢復後不補發過時訊號。

沿用測試入口：`qa/test_ux_v4_catalog.py`。

## UX5-MATCH · 適合度匹配、釐清與重大變動重評

畫面：S03.1、S03.2；入口：/suitability/assessments/:id。

### 證據與重用

- `apps/admin/src/features/matching/MatchingScreen.tsx`
- `apps/admin/src/screens/suitabilityMatching.tsx`
- `apps/api/src/modules/matching/service.py`

- 已有 eligible/needs_review/excluded/no_match、可選組合及各自風險／方案版、歷次評估與固定 cohort 指標。
- #129 專注評估回應遺失、原操作恢復、412 新舊版本比較；PR 未合併時不可算 dev 功能。

### 待補及待驗

- **observed_gap**：基準畫面需手輸客戶 ID，僅 evaluate/request_clarification；S03.2 逐項釐清責任與解除條件、與 Customer 360 原案及適用契約影響仍需整合。
- **verification_gap**：#129 只解評估寫入恢復，不涵蓋 UC03 全部重評觸發、依賴資料時點與受影響服務處置。

### 實作拆分

1. 承接 #129，從客戶／申辦帶入客戶與評估版本；清楚顯示可訂閱組合、排除原因、資料期限及規則版本。
2. S03.2 釐清項目連回原 Profile／Catalog 更正責任，解除後生成新評估；禁止手改 eligible。
3. 資料或風險變更只重評受影響組合與契約，結果交 SUBSCRIPTION 並保留舊結論。

### 可觀察驗收

- 送出逾時→查原評估；禁止用新鍵製造另一評估；412 比較後再按明確新操作。
- 原資料缺失不能當不適合；已確認不適合不能由業務覆蓋；新服務再評估未完成不可報價承接。

沿用測試入口：`qa/test_ux_v4_matching.py`、`tests/modules/matching/test_ux5_evaluation_recovery.py`、`tests/modules/matching/ux5-evaluation-recovery.test.mjs`。

## UX5-SUBSCRIPTION · 申辦條件總覽、公司承接與契約變更

畫面：S04.1、S04.2、S04.3；入口：/applications、/applications/:id、/contracts/:id、/entitlements。

### 證據與重用

- `apps/admin/src/features/subscriptions/ProgressPanel.tsx`
- `apps/admin/src/screens/subscriptions.tsx`
- `apps/admin/src/screens/onboarding.tsx`
- `apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx`

- 現有進度分列客簽、KYC、適合度、公司承接、契約、付款、權益與 LegendFlow 同步；已有承接／終止基本操作。

### 待補及待驗

- **observed_gap**：ProgressPanel 主要只讀分欄＋重新查詢；v5 需要每個阻塞項直接交正確原案、公司承接退回與生效日／多契約關係可操作模式。
- **verification_gap**：需驗付款條件為契約政策而非一律法定生效門檻，並行／取代／下期切換及未知技術回執不重複建服務。

### 實作拆分

1. S04.1 條件矩陣直接連版本化簽署、Profile、匹配與原款項，僅缺項派工作。
2. S04.2 承接核決列所看版本與未解事項，退回指明責任人；不承接須追已收款處理。
3. S04.3 多契約時間軸列新舊服務、同意證據、開始／終止／取代日期與費用影響；網站簽署與會員 UI 僅 adapter，不重做。

### 可觀察驗收

- 正常自動續訂無銷售工作；付款未知查原款，既有有效服務不倒退。
- 升級未完成保留原服務；開通回執未知不重建 entitlement；客戶接受舊報價不能接新條件。

沿用測試入口：`qa/test_ux_v4_subscriptions.py`、`apps/admin/tests/subscriptions.mjs`、`tests/modules/contracts_entitlements/test_uat.py`。

## UX5-DECISION · 決策收件、來源衝突與修復

畫面：S05.1、S05.2；入口：/research/candidates?view=decisions、/reviews/:id。

### 證據與重用

- `apps/admin/src/features/decision/DecisionInbox.tsx`
- `apps/admin/src/features/decision/DecisionDetails.tsx`
- `apps/admin/src/screens/research.tsx`
- `apps/api/src/modules/decision/service.py`

- 已有具體決策收件／詳情、重複與內容衝突提示、來源／法人／會員邊界及研究關聯；沿用已合併 UX4 決策與後續補研修復。

### 待補及待驗

- **verification_gap**：須以 UC05-A～D 逐步核對：原事件同內容／異內容、缺來源補回、來源撤銷／過期及共用報告適用性，不能以同標的就重用。
- **verification_gap**：需從正常 inbox 完成接手、補來源、恢復到同研究案，不依腳本塞 draft 後直接跳至簽署。

### 實作拆分

1. S05.1 讓每筆列顯示為何待處理、分析師與下一步；從來源查看直接進既有研究工作頁。
2. S05.2 來源衝突／補件以原 event、source version、checksum 建同案處理；補回後重驗適用時間。
3. 共用研究引用須核對方向、假設、時點、風險與受眾；必要時補研，來源撤銷停止相依未交付。

### 可觀察驗收

- 同事件重送不多一研究／通知；同 ID 異內容隔離保留兩份證據。
- 分析師採用的研究適用此次具體決策，資料晚到不得回填成當時已有報告。

沿用測試入口：`qa/test_ux_v4_decision.py`、`tests/e2e/ux4_uat/test_decision_receipts.py`。

## UX5-RESEARCH · 研究檢視、外部編修差異與簽署

畫面：S06.1、S06.2、S07.1、S07.2；入口：/reviews/:id、/reports/:id/versions、/report-versions/:id/sign。

### 證據與重用

- `apps/admin/src/features/research/ResearchWorkbench.tsx`
- `apps/admin/src/features/research/ResearchForms.tsx`
- `apps/admin/src/screens/research.tsx`
- `apps/api/src/modules/research/service.py`
- `apps/admin/src/features/report_signature/SignatureConfirmation.tsx`

- 已有原研究下載、預覽、上傳新版本、差異、版本覆核、freeze 及簽署；#128 改正外部編修的基底保留、比較與原請求恢復。

### 待補及待驗

- **observed_gap**：首次只有 source_artifact 而無 M07 report/version 時，ResearchWorkbench 只提供 UploadForm；ReviewForm 必須 selected version。缺明確「原稿不改採用」到本人確認／凍結簽署的操作入口。
- **observed_gap**：SignScreen 以 credentialId 非空即把 UI qualificationStatus 設為 qualified；送出先 GET 最新 hashes/ETag，應改由伺服器真實資格投影且固定已閱版本，版本變化先比較不能靜默代換。後端另驗資格，這不是後端已被繞過的結論。
- **observed_gap**：ReviewWorkspaceScreen 同頁仍掛舊 ReviewCaseWorkspaceView 的 Servant 協作，onRequestRevision 只提示先開對話；使用者已決定外部自主 LLM 編修為選用，不應是必經。
- **verification_gap**：#128 僅 UC06-B 部分操作；UC07 原筆簽署查詢、發布可讀確認與凍結有限批次仍須獨立完整驗收。

### 實作拆分

1. S06.1 主動作採用未變原稿；只在分析師選擇時進 S06.2 下載→外部處理→上傳差異，避免所有人重傳原檔。
2. 以伺服器傳回有效資格／利益衝突／所看版次做 S07.1 簽前確認；更改任何實質內容回覆核。
3. S07.2 分列簽署受理、核驗、正式報告可讀、發布／交付；unknown 查原簽署，成功後自動發布不加人工站。
4. 具體批次列版本 digest、被排除項與人員意思；有限批次不預簽所有未來 AI 輸出。

### 可觀察驗收

- 原稿0編修可正常簽；第二版上傳不替換舊檔；來源變更需重新確認。
- 資格過期或衝突→交合格人；簽送出前版本變動→零錯版簽署；逾時→重查不重簽。
- 簽署成功而存儲／發布失敗保持簽署證據，修復可讀後自動發布一次。

沿用測試入口：`qa/test_ux_v4_research.py`、`tests/modules/research/test_ux5_upload_recovery.py`、`tests/modules/research/ux5-upload-recovery.test.mjs`、`tests/modules/report_signature/test_m07_uat.py`。

## UX5-DELIVERY · 逐會員交付工作台與更正撤回

畫面：S08.1、S08.2；入口：/deliveries、/publications/:id。

### 證據與重用

- `apps/admin/src/screens/research.tsx`
- `apps/admin/src/features/legendflow_delivery/DeliveryMonitor.tsx`
- `apps/admin/src/features/legendflow_delivery/RedriveReconciliation.tsx`
- `apps/admin/src/features/publication/CorrectionWorkspace.tsx`
- `apps/api/src/modules/legendflow_delivery/service.py`

- 已有通路逐筆狀態、原筆核對重送、更正連結、撤回及報告版本入口；已有訂正／停止／回執基礎。

### 待補及待驗

- **observed_gap**：M09 request_member_report_access 以該會員未過期 delivery 為 eligibility；get_member_feed 同樣由 delivery 搜尋。這不是 UC08-D 要求的全體合格會員共用研究庫，研究取用不該必須收到該訊號。
- **observed_gap**：CorrectionWorkspace 目前靠填已存在 replacement publication/report ID 連結；v5 需要從原發布件發起、更正回原研究形成新版、簽後回原受影響交付。
- **verification_gap**：內部可預覽公開／私密範圍並連確切可讀報告，對外會員頁交 LegendFlow，不自行新增閱讀器。

### 實作拆分

1. S08.1 分清共用研究可讀資格與個別建議受眾；以正式 report_version 分類公開範圍，建立本 repo provider 契約與 adapter。
2. S08.1 每收件人顯示送出／受理／送達／已讀，不把閱讀等於成交；只重送確定失敗且仍適用者。
3. S08.2 發起更正／撤回列影響清單，帶原報告回 RESEARCH，簽後自動關聯更正鏈並追各通路撤回回執。

### 可觀察驗收

- 合格會員未收到某訊號仍可讀共通正式報告，不能讀他人私密補充與原始 pool。
- 部分成功＋部分失敗＋unknown，恢復只影響安全可重送列；已過時交易指令不補發。
- 報告URL失效／hash不符先停止相依交付；新報告成功後歷史更正鏈可查。

沿用測試入口：`qa/test_ux_v4_delivery.py`、`qa/test_ux_v4_member_research.py`、`apps/admin/tests/delivery.mjs`、`apps/admin/tests/delivery-monitor-layout.mjs`。

## UX5-MEMBER · 會員專屬組合、授權與執行結果

畫面：S09.1、S09.2、S10.1、S10.2；入口：/entitlements。

### 證據與重用

- `apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx`
- `apps/admin/src/features/member_portfolio/api.ts`
- `apps/api/src/modules/member_portfolio/service.py`

- 已有契約別專屬 Portfolio 工作區、用途授權、來源／Agent 關聯、時點／效期、專屬決策與採納／自行回報執行歷史。

### 待補及待驗

- **observed_gap**：現有 DecisionCard 顯示 report_version_id 字串但沒有確切報告連結；S10 需要共用報告與私密補充可追的對應讀取。
- **observed_gap**：現有 UI 採納／執行回報只有結果與時間，未有 UC10-C 客戶可靠實績來源、期間、現金流／費用／計算口徑及可信度的工作模式。
- **verification_gap**：來源綁定需手輸快照與顧問 ID；還須驗原建立參照 unknown 查詢、舊持倉限制與撤回對所有後續消費者的實效。

### 實作拆分

1. S09.1 由客戶與有效契約帶入，選可用授權來源及合格顧問；S09.2 原參照申請／回執狀態，避免重新建立 Agent。
2. S10.1 個別建議檢視連授權持倉 Profile 時點、專屬決策及適用共用／補充報告，再走同一簽署鏈。
3. S10.2 區隔模型績效、客戶自述、可驗證成交與未知，可靠實績附完整計算來源，目的許可後才送內部價值評估。

### 可觀察驗收

- 撤回資料授權後不再取用／新增判斷，法定證據與其他獨立契約不一併刪除。
- 資料過期停止相依建議，恢復僅新有效建議；不補發舊訊號。
- 無真實客戶交易資料顯示未知，不能用 pool 報酬乘客戶資產補造。

沿用測試入口：`qa/test_ux_v4_member_portfolio.py`、`qa/test_ux_v4_member_research.py`、`apps/admin/tests/member-portfolio-client.test.mjs`。

## UX5-OPPORTUNITY · 業務機會來源、聯絡結果與入選規則

畫面：S11.1、S11.2、S11.3；入口：/crm/worklists、/crm/opportunities/:id。

### 證據與重用

- `apps/admin/src/features/crm/SourceWorkbench.tsx`
- `apps/admin/src/features/crm/SourceCasePanel.tsx`
- `apps/admin/src/features/crm/SourcePerformance.tsx`
- `apps/api/src/modules/crm/ux_sources.py`
- `apps/api/src/modules/crm/source_policy.py`

- 已有 S01～S07 來源分頁、規則草案／模擬／核准、入選及排除、原來源商機、聯絡結果與固定方案推薦。

### 待補及待驗

- **design_source_gap**：PR121 UC11-C 漏 PR123 的「只有費用潛力、無新增服務需求」例外：結束 S04，無另個合格事件不得自動轉調價；必須用 PR123 補回驗收。
- **observed_gap**：已用完整基準碼重核：source_policy.py:21 將 S06 映射 annual_review_due/renewal/service_review；ux_sources.generate_source 對 eligible S06 呼叫 _assign，直接建 Opportunity 並指派業務。qa/test_ux_v4_crm.py:356–384 還期待 S06 與 S05 duplicate_open_opportunity；這是與 UC11-D 衝突的實缺，不能沿用舊測試當正確。
- **observed_gap**：SourceSignal/SourceInputs 未提供服務容量、已持有目標權益及具體需求類型的逐項權威證據；_evaluate 用 condition/signals/current_service/offer 去重，適合度另由 _outreach_exclusion 檢查。需補齊需求與容量條件，不可誤報為完全沒適合度控制。
- **verification_gap**：來源條件必須逐項可見、候選與分派母體固定；閱覽／獲利不能獨立產生升級工作。

### 實作拆分

1. S11.1 提供「為何入選／排除／等待資料」逐條證據及規則版，去重到同人同目標週期。
2. S11.2 聯絡後選需求已被原服務涵蓋／真正新增需求／不適合／拒絕等結果；有需求且再評估及容量許可才連報價。
3. S06 只建立履約義務，需另有明確需求才建商機；自動續訂成功只更新契約付款權益，扣款未知交原款項。

### 可觀察驗收

- 同人兩來源一商機、出席無聯絡同意零銷售案；拒絕聯絡仍保留原服務。
- 標準升親帶具需求＋資料＋適合度＋容量；僅付費潛力結束升級且不自動轉另一商機。
- 年度回顧完成零業績／零獎金；正常自動續訂零不必要業務案。

沿用測試入口：`qa/test_ux_v4_crm.py`、`tests/modules/crm/test_crm_uat.py`。

## UX5-ATTRIBUTION · 分派、成交歸屬、來源績效與公司名單

畫面：S12.1、S12.2、S12.3、S12.4；入口：/crm/worklists、/crm/opportunities/:id、/crm/funnel、/ownership/pool、/ownership/transfers。

### 證據與重用

- `apps/admin/src/features/crm/SalesWorkbench.tsx`
- `apps/admin/src/features/crm/OpportunityDetail.tsx`
- `apps/admin/src/features/crm/SourcePerformance.tsx`
- `apps/admin/src/features/ownership_pool/CompanyPoolWorkbench.tsx`
- `apps/admin/src/features/ownership_pool/MaintenanceTimeline.tsx`
- `apps/admin/src/screens/operations.tsx`

- 已有分派／下一步、活動證據、轉換提出與主管裁定、來源績效、公司名單及歸屬時間線／策略試算。

### 待補及待驗

- **observed_gap**：OpportunityDetail 的轉換認領要手填 application_id、contract_id、finance_transaction_ref、sales_activity_ids 與 actor IDs；v5 應從原商機關聯的正式交易／活動選取可驗證引用。
- **verification_gap**：需用成熟整批名單驗分派／聯絡／有效成交／退款調整，並明確區分 maintenance owner、actual converter、payee；不能用認領或聯絡次數代成交。
- **verification_gap**：公司庫應檢驗多契約有效期間聯集、七日失效政策版本、離職交接與限制抑制，並保留舊歸屬。

### 實作拆分

1. S12.1 由候選預覽指派，固定批次與未分派原因；逾時／轉派保留原分母與原責任歷史。
2. S12.2 建正式成交關聯面板，事前活動證據與真實公司承接／契約／財會狀態帶入，爭議由獨立者裁定。
3. S12.3 展示同來源同規則成熟 cohort、全名單貢獻與品質；S12.4 有效服務聯集時間軸＋按政策認領及離職交接。

### 可觀察驗收

- 分派本身不計獎；沒有因果證據不能認領他人成交；裁定後退款沖回仍可追溯。
- 未接通、拒絕、未成交、退款不得從分母消失；比較規則版本不改寫歷史。
- 一契約到期另一契約仍有效不進流失池；離職即撤權，未完工作有合法承接人。

沿用測試入口：`qa/test_ux_v4_crm.py`、`tests/modules/ownership_pool/test_m11_uat.py`、`tests/modules/crm/test_crm_uat.py`。

## UX5-PRICING · 服務方案容量、內部價值評估與固定報價

畫面：S13.1、S13.2、S13.3；入口：/crm/worklists、/crm/opportunities/:id。

### 證據與重用

- `apps/admin/src/registry.json`
- `apps/admin/src/shell/workbench.tsx`
- `apps/admin/src/features/crm/SourceCasePanel.tsx`
- `apps/admin/src/features/subscriptions/Checkout.tsx`

- 已有核定固定方案推薦及 subscription 固定價格查詢，可作報價引用；沒有理由重做會員購買前台。

### 待補及待驗

- **observed_gap**：S13.1/S13.2/S13.3 目前只在 WORKSPACE_NAVIGATION.frames 宣告；現有前端沒有內部價值評估、留存／成本情境、固定報價核決與客戶接受回執工作頁。搜尋整個 features/screens 也未有報價操作。
- **observed_gap**：固定方案推薦不等於同服務下期報價與真實升級二選一，也沒有「舊價保留／提案／拒絕」完整 cohort 鏈。

### 實作拆分

1. S13.1 服務內容、頻率、成本、容量、固定價格、授權帶、版本與生效日的方案草案／核准／停新售模式。
2. S13.2 由原機會進內部評估，可靠實績與用途、客戶需求、原價／提案留存與成本情境分開；未知不造數，政策未核定只能保存試算。
3. S13.3 本人明確核准固定條件版本→對客預覽→LegendFlow 決定回執→有效同意連原申辦；退回成新版本，過期／拒絕保留舊約。

### 可觀察驗收

- 未核定個別報價政策，不可對客或建應收；業務不能自行突破授權帶。
- 錯版／過期接受與unknown回執不建新契約；有效同意後仍跑承接及啟用條件。
- 內部底價／付費意願分數不進例行報價；客戶看清服務固定費用期間，沒有隱藏調價或獲利分潤。
- 效益以同期間認列收入－服務／獲客成本及整批留存衡量，試算不當業績與獎金。

沿用測試入口：`qa/test_ux_v4_crm.py`、`qa/test_ux_v4_subscriptions.py`、`qa/test_ux_v4_analytics.py`。

## UX5-SERVICE · 履約日程、同案服務客服與結案成本

畫面：S14.1、S14.2、S14.3；入口：/support、/support/:id。

### 證據與重用

- `apps/admin/src/features/service/ServiceFulfillmentWorkbench.tsx`
- `apps/admin/src/features/service/CaseIntake.tsx`
- `apps/admin/src/screens/serviceWorkspace.tsx`
- `apps/admin/src/features/service_cases/ServiceCaseQueue.tsx`

- 已有履約／行政客服來源選擇、同案跨通路、專業轉交、實際分鐘與成果、回覆草稿覆核交付、結案／重開。

### 待補及待驗

- **observed_gap**：現有主要入口是案件清單與手動來源 CaseIntake；S14.1 履約義務到期自動工作、日程／可履行容量與改期保留原約仍需明確 UI。
- **verification_gap**：實際工時可輸入，但需驗自動來源事件、對應契約義務、共同成本分攤及全名單成本鏈；不能只多一筆日誌。
- **verification_gap**：服務活動後跟進同意、申訴補救與真實送達回執、跨角色同案必要資料隔離需完整測。

### 實作拆分

1. S14.1 契約列有義務才產生預定工作，事件有明確服務原因；安排／改期／拒絕／候補與逾期處理保留原承諾。
2. S14.2 用原問題串原交付／款項／報價，行政客服交接專業人員，不另造一套服務資料庫；新增建議回正式研究簽署。
3. S14.3 投訴分類→獨立處理→核准補救→實際執行回執→重開／根因；履約工時與服務成本交 LEDGER/KPI。

### 可觀察驗收

- 正常客服問帳單不建商機；年度回顧履約不自動做續約交易。
- 約定工作過期／客戶爽約不假結案；回覆已受理未送達不可宣稱已解決。
- 新投資建議無適用研究簽署不得由客服直接送出；內部筆記不進對客回覆。

沿用測試入口：`qa/test_ux_v4_service.py`、`tests/modules/service_cases/test_m13_uat.py`。

## UX5-LEDGER · 收款對帳、收入認列、支出應付與月結

畫面：S15.1、S15.2、S15.3；入口：/finance/reconciliation、/finance/revenue、/finance/close。

### 證據與重用

- `apps/admin/src/screens/finance.tsx`
- `apps/admin/src/features/finance_control/FinanceWorkbench.tsx`
- `apps/admin/src/features/finance/TraceDetails.tsx`
- `apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`
- `apps/api/src/modules/finance_control/service.py`

- 已有 PSP/銀行差異、原付款核對、收入認列批次、預收關聯、月結就緒、會計匯出回執與退款來源下鑽。

### 待補及待驗

- **observed_gap**：前端未見 S15.3 應付／請購／驗收／出款的工作模式，也無預算、資產、保證金及成本歸集／分攤管理；退款與獎金出款不能代表所有支出流程。
- **verification_gap**：現有收入／月結畫面多為讀取，需逐條核驗 UC15-B 的提交認列／退回政策、F 關帳重開版本及不可用來源阻擋。

### 實作拆分

1. S15.1 應收→原款項→支付商結算→銀行差額一鏈，第三人付款交受限 AML 中性處理，unknown 查原筆。
2. S15.2 收入排程與期間批次可送核，預收、已賺收入、調整、月結與外部會計回執分欄，舊關帳版本保留。
3. S15.3 新增應付支出工作（依原憑證與驗收建單→異人核准→原付款查詢→銀行對帳），加預算／資產／保證金及成本分攤來源；同成本只入帳一次。

### 可觀察驗收

- 預收年費不一次當已賺收入；退款調整回原期間與收入政策。
- 製單者無法核自己付款；外部結果未知不能建立第二筆支付；核准不等銀行已付。
- 同研究成本合理分攤到服務線加總等於來源總額，不把全額分別重複計入各會員。

沿用測試入口：`qa/test_ux_v4_finance.py`、`tests/modules/finance_control/test_m14_uat.py`、`qa/test_ux_v4_analytics.py`。

## UX5-BONUS · 獎金結算追調與政策試算核定

畫面：S15.4、S15.5；入口：/commissions、/commissions/:id。

### 證據與重用

- `apps/admin/src/features/commissions/PolicyPanel.tsx`
- `apps/admin/src/features/commissions/RunPanel.tsx`
- `apps/admin/src/features/commissions/PayoutPanel.tsx`
- `apps/admin/src/features/commissions/AdjustmentPanel.tsx`

- 已有政策試算與核定、正式計算批次、明細、退款調整、製核分離及薪酬輸出批次。

### 待補及待驗

- **observed_gap**：PayoutPanel 主要填 run IDs 與薪酬 mapping 及顯示 raw state/control totals，尚需 S15.4 原成交／認列基礎／負調整／實際支付狀態的同一明細及安全原筆查詢。
- **verification_gap**：新 v5 獎金制度編輯／驗證與既有已定方向需逐項保留，不能把所有值重設 TBD；真實出款連接另列 readiness。

### 實作拆分

1. S15.4 從正式歸因交易帶財會確認 E、未稅已賺收入、退款扣回與政策版本，不手填任意 run 當完成。
2. S15.5 既定方向／待核定率分開，模擬→獨立核准→生效；未有效政策不支付。
3. 支付批次及薪酬回執查原筆，已核准未成功仍未付應付；退款沖回與已付追還可追。

### 可觀察驗收

- 現金、預收與認領不計獎；正式獎金與試算清楚分離。
- 收入調整與獎金沖回各在應有層記錄，E不重複扣減；同退款事件重送只沖一次。
- 出款 unknown 不結清、不新建批次再次付；自核被拒。

沿用測試入口：`tests/modules/commissions/test_uat.py`、`qa/test_ux_v4_finance.py`。

## UX5-REFUND · 終止退費、退款外部結果與拒付

畫面：S16.1、S16.2、S16.3；入口：/finance/refunds、/finance/refunds/:id、/contracts/:id。

### 證據與重用

- `apps/admin/src/features/finance/RefundDraft.tsx`
- `apps/admin/src/screens/finance.tsx`
- `apps/admin/src/screens/onboarding.tsx`
- `apps/admin/src/features/recovery/RecoveryWorkbench.tsx`

- 已有原款退款草稿、公式／政策引用、獨立核決、原退款查詢、現金與收入／獎金調整追溯；終止操作另在契約。

### 待補及待驗

- **verification_gap**：須把目前分散契約終止／退款出款呈現在 S16 的同案兩軸，實際拒付／退款互斥與多契約保留需要 browser→API→ledger 逐項證據。
- **verification_gap**：未核定退費公式、部分退款、替代路徑、結果未知／確定失敗的恢復要各自有實際可操作模式。

### 實作拆分

1. S16.1 原申請時間、終止有效日、服務停止、退費金額與其他服務影響分欄，終止依契約成立不等款退成功。
2. S16.2 製核異人，原收款及可退款餘額同頁；退回改新版而非回滾已生效終止。
3. S16.3 原筆支付回執→銀行對帳→收入／獎金調整；拒付與退款重疊先查避免雙重付款。

### 可觀察驗收

- 只退重複扣款不停止有效服務；終止已生效時出款失敗不恢復服務。
- unknown 查原退款，確定失敗才依核准安全恢復；多服務只停止指定一項。

沿用測試入口：`qa/test_ux_v4_finance.py`、`qa/test_ux_v4_recovery.py`、`tests/modules/finance_control/test_m14_uat.py`。

## UX5-AML · AML 例外比對、EDD 與受限申報

畫面：S17.1、S17.2、S17.3；入口：/aml/cases、/aml/cases/:id。

### 證據與重用

- `apps/admin/src/features/aml_cft/Screens.tsx`
- `apps/admin/src/features/aml_cft/AmlWorkbench.tsx`
- `apps/admin/src/features/aml_cft/CheckStatusPanel.tsx`
- `apps/admin/src/features/aml_cft/api.ts`

- 已有受限佇列、名單／政策版本、第三人付款來源、調查證據、EDD、異人核決／退回、中性准入顯示。

### 待補及待驗

- **observed_gap**：可操作的 case form 只有 record_investigation/request_edd/escalate 與 approve/deny/request_information；record_filing_reference 僅歷史標籤，未見 S17.3 申報判斷／準備／提交／原申報回執恢復模式。
- **verification_gap**：申報、限制與解除須各自記精確範圍／有效日及外部／下游生效結果；一般工作台零受限細節須用真角色入口核驗。

### 實作拆分

1. S17.1 保留正常自動留結果、只將命中／未知／週期例外送專責；S17.2 可指定證據缺項與期限回同案。
2. S17.3 建是否申報的決策與依據、核決、受控提交/人工證據、原申報回執；unknown不當成功也不重申報。
3. 限制／解除以明確客戶服務／款項範圍呈現，異人核定後查下游實際生效，保留原限制歷史。

### 可觀察驗收

- 一般業務、客服、維運在搜尋、通知與匯出均不能看到命中／申報內容。
- provider無回覆顯unknown非clear；查明後回原案，對客更正通知不洩漏申報。
- 財務異常保留原款項，不無故停掉其他正常服務。

沿用測試入口：`qa/test_ux_v4_aml.py`、`tests/modules/aml_cft/test_uat.py`、`apps/admin/tests/aml-status-export.test.mjs`。

## UX5-COMPLIANCE · 素材審查、實際使用證據與制度改版

畫面：S18.1、S18.2、S18.3；入口：/compliance。

### 證據與重用

- `apps/admin/src/features/compliance/Materials.tsx`
- `apps/admin/src/features/compliance/Policies.tsx`
- `apps/admin/src/screens/compliance.tsx`

- 已有素材版本／核定／退回、通路使用、制度修訂與文件／訓練／申報證據，區分公司正式政策 TBD 與合成核准。

### 待補及待驗

- **verification_gap**：需對 S18.1～3 驗新版本／核准通路受眾有效期、已用素材止用回執、制度到契約／UI／訓練同版生效；有編輯表單不代表所有交接已完成。
- **observed_gap**：現有政策表單以合成文件／訓練／送件文字證據為主，正式原文件取用及實際外部使用回執不可由這些成功回應冒稱。

### 實作拆分

1. 素材工作頁固定版本比對內容、績效與風險揭露，核准的是指定通路、受眾、期間。
2. 實際使用列表可追對應核准；超範圍／過期發止用工作並查各通路回執。
3. 制度新版列產品、契約、程序、訓練與技術影響，未齊阻正式生效，舊契約依適用版留存。

### 可觀察驗收

- 核准後改文字需新版重核，不能延用舊核准；停止使用不刪原證據。
- 制度草案的合成通過不開正式服務 gate；待外部申報結果必須可查。

沿用測試入口：`qa/test_ux_v4_compliance.py`。

## UX5-PEOPLE · 人員資格、訓練、利益衝突與存取權限

畫面：S19.1、S19.2、S19.3、S21.1；入口：/admin/access。

### 證據與重用

- `apps/admin/src/features/people/PeopleWorkbench.tsx`
- `apps/admin/src/features/people/api.ts`
- `apps/admin/src/screens/operations.tsx`

- 已有任職、資格、訓練、個人交易／衝突、職務異動、獨立覆核、到期／撤回與研究改派／迴避。

### 待補及待驗

- **observed_gap**：ChangeFields/changeDetails 的 grant/delegate 硬綁 analyst_signer、analyst_report、research_confidential；S21.1 整個平台按資料目的／資源範圍／期限申請、核准與實際生效未被這單一簽署用途涵蓋。
- **verification_gap**：離職／撤權的畫面狀態需查 IdP/session/各模組實效及未完工作交接，不只本地 staff.roles 清空；正式外部 IdP 另列 NOT_CONNECTED。

### 實作拆分

1. S19.1～3 把資格、訓練與利益衝突連到受影響待辦；不靠手填憑證ID判資格，有效證據由權威來源帶入。
2. S21.1 用已核定RBAC/ABAC資料選角色、目的、範圍及到期，異人核准後顯生效回執；未授予之權限不顯自核。
3. 離職時撤會話與權限先執行，交接不拖延撤權；重新指派保留歷史與原責任。

### 可觀察驗收

- 到期資格在實際簽署時再檢核；本人申請不能自核；衝突人不得核自己的限制解除。
- 臨時權限到期後原URL/API都拒絕；離職者舊會話無法讀寫，交接人只見必要範圍。

沿用測試入口：`qa/test_ux_v4_people.py`。

## UX5-AUDIT · 稽核計畫抽樣、查核底稿與缺失改善

畫面：S20.1、S20.2、S20.3；入口：/audit/evidence。

### 證據與重用

- `apps/admin/src/features/audit/Workbench.tsx`
- `apps/admin/src/features/audit/Plan.tsx`
- `apps/admin/src/features/audit/api.ts`

- 已有計畫期間／範圍／獨立複查人、來源事件選樣、證據封存hash、取證工時、底稿、缺失、改善補件與獨立退回／結案。

### 待補及待驗

- **verification_gap**：既有 UX4 audit browser 測試是可重用證據，不可當目前 UX5 全流程已驗收；v5 母體不足、鎖樣、證據版本更新／缺失與法定保存須逐條核驗。
- **observed_gap**：新增計畫要填 source aggregate UUID；應提供授權母體查詢／可選來源，保留精確範圍與抽樣依據，不以員工記得 UUID 為正常操作前提。

### 實作拆分

1. S20.1 計畫核定後依授權範圍查可用母體，缺來源列查核限制，鎖樣保留規則與時點。
2. S20.2 證據鏈連確切報告、簽署、交付、收入／獎金版本，取證失敗可回原需求；形成底稿引用不可變證據。
3. S20.3 責任人補改善→獨立稽核重測→退回或結案，逾期／重複缺失上報但不自動假結案。

### 可觀察驗收

- 受查單位不能自關缺失；缺樣本不刪分母；原證據更新不悄悄改封存包。
- 證據取用撤權後不再顯敏感來源；法律保留與個資刪除請求分別處理。

沿用測試入口：`qa/test_ux_v4_audit.py`、`tests/e2e/ux4_audit/audit-browser.spec.mjs`。

## UX5-OPS · 整合事故、資安個資、供應商與備援恢復

畫面：S21.2、S21.3；入口：/operations/jobs。

### 證據與重用

- `apps/admin/src/features/recovery/RecoveryWorkbench.tsx`
- `apps/admin/src/features/recovery/api.ts`
- `apps/admin/src/screens/operations.tsx`

- 已有 signature/delivery/refund 三類原筆恢復中心、correlation／provider篩選、回執、待查／失敗／成功、精確返回焦點；事件與背景工作 telemetry。

### 待補及待驗

- **observed_gap**：readRoles/Kind 僅 signature、delivery、refund；UC21-D資安事件、E個資請求、F供應商風險與退出、G備份復原皆未有相應工作頁。S21.2/3 在導航標籤不代表具備上述模式。
- **verification_gap**：UC21-C 的恢復還需涵蓋網站收件、開通及授權／報價原回執等新流程；不得用三類恢復成功概括全平台。

### 實作拆分

1. 沿用原筆恢復元件，擴充相關業務 authority adapter，所有查詢／重送都回原工作物件與現行資格。
2. S21.3 分出資安事件與個資請求模式，含分級、範圍、受控措施、對外通知證據、保存限制及恢復；不可通用大按鈕全復原。
3. S21.2 提供供應商核定／合約目的／退出、備份與演練：明確環境／RPO/RTO/核准範圍、隔離恢復、對帳與重放防重證據。

### 可觀察驗收

- 權益已終止時技術重放不可再啟用；簽章成功／付款unknown不能重製另一筆。
- 備份restore到隔離環境，只驗synthetic資料，沒有真客戶出款／通知；重放不重發。
- 個資請求先確認本人／範圍／保留依據；供應商退出後不再新取用資料且必要證據留存。

沿用測試入口：`qa/test_ux_v4_recovery.py`、`apps/admin/tests/recovery-return-focus.mjs`、`apps/admin/tests/recovery-time.mjs`。

## UX5-KPI · 經營分析與可追溯成效

畫面：S21.4；入口：/crm/funnel。

### 證據與重用

- `apps/admin/src/features/analytics/AnalyticsWorkbench.tsx`
- `apps/admin/src/features/crm/SourcePerformance.tsx`
- `apps/api/src/modules/analytics/service.py`

- 已有期間／來源模式、三服務線收入成本、分子分母、觀測與待結果、資料gap、來源下鑽及 mock_reconciliation 標示。

### 待補及待驗

- **verification_gap**：現有分析畫面不能證明 PR123 全名單客戶貢獻／預期vs實現固定報價成效已通；PRICING、正式成本及成熟 cohort來源須同一世界接線。
- **verification_gap**：需驗資料缺口、未成熟與未知保持NA／暫定，不能把mock數值或模型績效當客戶實績，品質與成本不可被單一轉換率掩蓋。

### 實作拆分

1. S21.4 分收入／現金／預收／成本與預期貢獻，統一期間、服務線、授權可見性與來源品質。
2. 從完整分派名單算成熟升級／續約／報價接受、失敗／未知／退款與留存，不只成功單。
3. 研究依據完整率與合規人工分鐘／同質件量相連，財會權威成本分攤一次，所有指標可下鑽到原證據。

### 可觀察驗收

- 同一cohort固定母體，退款／未接通留分母；樣本不足不排名。
- mock_reconciliation只標測試；正式來源缺失不得fallback合成數值；操作恢復後重新算不重複收入成本。
- 預期貢獻只作預測，實際業績與獎金回財會已認列收入與核定歸因。

沿用測試入口：`qa/test_ux_v4_analytics.py`。

## UX5-UAT · 89 條子流程與 7 條端到端流程整合驗收

畫面：E2E；入口：/work、全部領域的正常角色入口。

### 證據與重用

- `tests/e2e/ux4_uat/`
- `tests/e2e/ux4_uat/windows/`
- `apps/admin/tests/`
- `qa/ux4-uat.md`
- `project/ux-v5-tasks.json`

- 沿用 UX4 真App/browser入口、Windows receipt/coverage驗證、各模組負向與同世界測試；不另造只點首頁的假E2E。

### 待補及待驗

- **verification_gap**：沒有在本次靜態盤點證明 89/89 子流程、60/60模式與所有199個原始例外已在同一合併SHA下完整通過。CI總pass不可換算功能完成度。
- **design_source_gap**：PR121 渲染副本遺漏至少 UC11-C 原始例外與多個次要動作送出後敘述，驗收矩陣應以PR123結構稿完整產生，並保留畫面layout參照。

### 實作拆分

1. 為89子流程逐項生成入口、fixture引用、角色、預期狀態、必要正反操作與證據路徑，指出使用PR123原始例外。
2. 七跨部門鏈同tenant/customer/contract/decision/report/transaction串起，正常產品入口操作，UI確認之外還查權威狀態與唯一副作用。
3. 各父任務保留合併驗收與Windows證據，UAT綁最後整合SHA；受阻區分產品缺口、環境、外部NOT_CONNECTED、公司政策待核定。

### 可觀察驗收

- 每UC至少走正常、明確失敗、unknown、退回、修正恢復及無權路徑；某種不適用必填理由，不強造「恢復」按鈕。
- 每mode在1280/1440/1600＋鍵盤檢查；reload/返回保留上下文，多角色各自進同案。
- 七鏈全部對原始design結果驗收，不把腳本預建的最後狀態當使用者已操作成功。

沿用測試入口：`tests/e2e/ux4_uat/windows/README.md`、`tests/e2e/ux4_uat/windows/manual_matrix.json`、`tests/e2e/ux4_uat/windows/inspect_receipt.py`、`apps/admin/tests/workbench.e2e.mjs`。
