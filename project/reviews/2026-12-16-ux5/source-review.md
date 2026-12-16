# UX v5｜直接程式核讀與領域證據

以下保留固定SHA、實際路徑、候選與驗收限制，支援本次24任務及18缺口判定。作者自述測試與本輪直接核讀分別標記。

# 2026-12-16 業務與研究方向核驗補充

固定產品基準：`c80cd53d85c7afd5c504877590446c9b415e410b`。對照已合併 PR #132 及既有盤點 PR #184。

本次為直接程式與候選差異核讀，沒有執行產品／瀏覽器測試，也沒有寫入 runtime 或外部專案。以下「已合併」指可見實作進展，尚需母任務完整操作驗收。

## 對 PR #184 最重要的修正

1. S06 已核實走正式商機生成路徑，不能只寫「需追查 worker」。
2. #182 拆除了原交付紀錄門檻，仍保留模型訂閱與服務代碼限制；共同研究未訂閱模型可讀的方向仍未達成。
3. #140 已完成原更正要求／通知回執 GET，不應重複列作完全缺失；#185 新增的是未接 UI/HTTP 的待核對清單 domain service。
4. 個人業務考核分母為成熟有效已分派 cohort；未分派／排除另算規則品質。
5. 固定個別報價依核定授權帶及政策執行，不把「禁止獲利比例收費」擴張成「永遠不能個別固定報價」。

## BUS-01｜網站收件核對：已補原要求與通知回執恢復，仍缺查核結論到有效 Profile

判定：`PARTIAL_MERGED_PLUS_DOMAIN_CANDIDATE`；接回：UX5-PROFILE。

### 已核實內容

- PR140 已合併，收件 GET 的 X-Include-Open-Corrections 路徑會向合格 cms_operator 返回未結更正要求、來源版次、通知工作與回執。不能再宣稱跨登入原要求查詢完全沒有實作。
- PR144、161 已合併，分別保留身分合併覆核理由及更正要求送出中的草稿。這些是局部恢復成果。
- PR185 head 230c149d259bce1953b11852c4d98f751484d828 是待核對收件的 domain service 清單候選；其 PR 明列 HTTP、共用契約、我的工作、Customer360 清單仍待接回，尚不是員工可用的完整工作入口。

### 剩餘工作

- 接回 W01 清單至既有我的工作與客戶360，提供逐題原答案與文件來源。
- 完成 W02 固定收件/Profile版本的人員核對與必要獨立覆核、結果讀回，讓 MATCH/SUBSCRIPTION 消費正式結果。
- W03 區分來源資料有問題與同步失敗；技術失敗回原事件處理，真正內容不符才要求客戶回網站修正。

### 完成條件

- 完整註冊才能進入本流程；後台不能代客修改問卷或上傳客戶原件。
- 來源新版使舊待送結論失效；通知排隊、送達與新資料到達分別記錄。
- 跨登入看原要求不重複通知；查核後下游讀到同一有效 Profile 版本。

### 程式證據

- [apps/api/src/modules/customer_identity_application/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/customer_identity_application/service.py#L888-L920)
- [apps/api/src/modules/customer_identity_application/http.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/customer_identity_application/http.py#L159-L170)
- [apps/api/src/modules/customer_identity_application/service.py (230c149d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/230c149d259bce1953b11852c4d98f751484d828/apps/api/src/modules/customer_identity_application/service.py)

## BUS-02｜適合度恢復已接正式入口，依據抽屜仍是局部候選

判定：`PARTIAL_MERGED_PLUS_UI_CANDIDATE`；接回：UX5-MATCH。

### 已核實內容

- PR173 已合併至盤點基準，正式 screens/suitabilityMatching.tsx 傳入與 fetcher 相同的 identity，補齊重載後原命令重新授權路徑。
- PR183 head 9f614dc344052608edcd378f36bab67e59ab42a0 新增 ClarificationDrawer，展示原 Profile、評估與規則版、資料時點及候選理由；未取得的網站更正、專業結論及契約影響逐項標明。其 PR 保留判斷保存與 UC03-C 為母卡剩餘工作。

### 剩餘工作

- 接回 W02/W03 的釐清依據與判斷保存；保留原評估，資料事實錯誤回網站更正。
- 補 W04 重大變更重評與受影響／不受影響契約服務。

### 完成條件

- 歷史與過期結果唯讀；No Match 不被業績目標覆寫。
- 關閉抽屜回原工作點；未知命令先查原結果，不產生第二次評估。

### 程式證據

- [apps/admin/src/screens/suitabilityMatching.tsx (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/screens/suitabilityMatching.tsx)
- [apps/admin/src/features/matching/ClarificationDrawer.tsx (9f614dc3)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/9f614dc344052608edcd378f36bab67e59ab42a0/apps/admin/src/features/matching/ClarificationDrawer.tsx)

## BUS-03｜研究首版仍缺直接採用原稿的正常入口

判定：`OBSERVED_GAP_UNCHANGED`；接回：UX5-RESEARCH。

### 已核實內容

- current ResearchWorkbench 的 ReviewForm 只有 selected report version 存在時才出現。
- ResearchService._report 在沒有 M07 report 時回 None、空版本；_view.allowed_reviews 僅對 current version 開放。
- 目前研究工作頁首版建立路徑為 upload → _create_version，需要 filename/content/title/instrument。下載上傳已強化，但尚未找到原稿直接採用命令與 UI。

### 剩餘工作

- 完成既有 UX5-RESEARCH-W01：分析師檢閱原始全文與來源後，直接形成可覆核正式版本，保留原來源與內容 hash。
- 沿用 W02 的可選下載／外部LLM／新版上傳；不把外部編修變成第一版必經流程。

### 完成條件

- 使用者不下載、不修改、不上傳，也可完成原稿實質檢閱→正式版本→簽章→自動發布。
- 來源變更、缺證據或無權人員被明確阻擋，無正式版本／發布副作用。

### 程式證據

- [apps/admin/src/features/research/ResearchWorkbench.tsx (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/research/ResearchWorkbench.tsx#L113-L125)
- [apps/api/src/modules/research/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/research/service.py#L228-L245)
- [apps/api/src/modules/research/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/research/service.py#L324-L356)
- [apps/api/src/modules/research/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/research/service.py#L437-L525)

## BUS-04｜簽章介面仍未以權威資格及本人已檢閱版本顯示

判定：`OBSERVED_UI_GAP_WITH_BACKEND_GUARDS`；接回：UX5-RESEARCH。

### 已核實內容

- current screens/research.tsx:323-325 仍以 credentialId 非空顯示 qualified。
- current sign handler:327-335 重新 GET 當前版本後用新 hash/ETag 送簽，未比對使用者剛才檢閱的畫面版本。
- 已核 e309→c80 差異，該檔新增改動在交付恢復與 reload 樣式，以上 SignScreen 邏輯未修。
- 後端 request_analyst_signature 仍有版本/hash/denial及 _verify_qualification，這是 UI 資格呈現與檢閱意圖對齊問題，不能描述成已證實授權繞過。

### 剩餘工作

- 接回 W03/W04：資格來自當下伺服器回覆；使用者檢閱的 report/advice/channel/audience digest 固定。
- 版本變更顯示差異並重新確認；W05 查原簽章結果，自動發布保持原設計。

### 完成條件

- 隨意輸入非空憑證字串不會顯示已核資格。
- 畫面檢閱後若內容／受眾變更，不可默默替換 hash 送簽。
- 後端既有資格與版本防護保持；不新增人工發布站。

### 程式證據

- [apps/admin/src/screens/research.tsx (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/screens/research.tsx#L311-L348)
- [apps/api/src/modules/report_signature/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/report_signature/service.py#L559-L585)

## BUS-05｜PR182 拆除原 delivery 門檻，但仍保留模型訂閱／服務代碼閱讀牆

判定：`CANDIDATE_PARTIAL_WITH_DIRECTION_GAP`；接回：UX5-DELIVERY, UX5-RESEARCH, UX5-SUBSCRIPTION。

### 已核實內容

- PR182 head 15df39b71b34648b9e6c36458137ae68f4713997 的新 report_eligibility 由 M01/M05/M07/M08/M02 現況判定，不再要求原 delivery row。
- 候選 plugin.py:180-192 對具有 decision_scope 的 model/member 報告呼叫 resolve_signed_audience，要求會員在目前訂閱／專屬綁定 candidates 中。:194-204 又要求目前 right.feature_code 與報告 service_codes 相符。
- 新增 test_member_joining_after_publication_can_read_shared_report_without_delivery（50-91）只驗同 SERVICE_CODE 的晚加入會員；test_another_signed_service_does_not_match_an_active_right（128-134）明確拒絕另一服務報告。
- 所以不是僅缺跨方案測試：對公開共用的模型研究，現有授權仍不能達到「未訂閱該模型的其他合格會員可看完整研究」的產品方向。個別客戶持倉、配置及私人補充仍應依本人／授權人員限制。

### 剩餘工作

- 接回 DELIVERY-W01：共同正式研究的可分享分類與閱讀權益獨立於模型訊號／私人建議的受眾權益。
- 保留 exact report version、來源授權、正式簽章、撤回、存取稽核及私人資料隔離。不要單純拿掉整個 scope 檢查而擴散客戶專屬報告。
- 訂閱方案正式映射共同研究閱讀權益；私有建議／模型訊號依原個別服務。

### 完成條件

- 低階／標準／親帶合格會員、發布後加入者、未訂閱該模型者都可看同一可共用正式報告。
- 讀共同報告不會新增私人 feed、暴露別人配置／持倉或取得另一模型訊號。
- 簽章撤銷、報告撤回、個資用途撤回與權益異動依各自明確政策生效。

### 程式證據

- [apps/api/src/modules/legendflow_delivery/plugin.py (15df39b7)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/15df39b71b34648b9e6c36458137ae68f4713997/apps/api/src/modules/legendflow_delivery/plugin.py#L180-L229)
- [apps/api/src/modules/legendflow_delivery/service.py (15df39b7)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/15df39b71b34648b9e6c36458137ae68f4713997/apps/api/src/modules/legendflow_delivery/service.py#L224-L307)
- [tests/modules/legendflow_delivery/test_ux5_report_eligibility.py (15df39b7)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/15df39b71b34648b9e6c36458137ae68f4713997/tests/modules/legendflow_delivery/test_ux5_report_eligibility.py#L50-L91)
- [tests/modules/legendflow_delivery/test_ux5_report_eligibility.py (15df39b7)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/15df39b71b34648b9e6c36458137ae68f4713997/tests/modules/legendflow_delivery/test_ux5_report_eligibility.py#L128-L134)

## BUS-06｜S06 年度回顧確實進入續約商機建立路徑

判定：`CONFIRMED_SEMANTIC_MISMATCH`；接回：UX5-OPPORTUNITY, UX5-SERVICE。

### 已核實內容

- SOURCE_CONDITIONS 將 S06 annual_review_due 映成 renewal/service_review。
- 正式 HTTP generate_crm_source → SourceCrmService.generate_source → _assign，在 eligible 時建立 Opportunity(kind=renewal)、SourceAssignment 並 emit opportunity_changed；不是僅標籤錯字或未追查風險。
- 現有 QA test_standard_upgrade_renewal_and_annual_review_apply_separate_source_rules 期待 S06 被 S05 已開機會 duplicate_open_opportunity 擋下，與原稿履約／銷售分流不一致。
- 服務模組已接受 annual_review 為顧問履約來源，可沿用原案與排程，無需新造獨立年度回顧資料庫。

### 剩餘工作

- 接回 OPPORTUNITY-W02 + SERVICE-W01：契約年度回顧到期產生履約工作及約定服務日程。
- 有額外需求才另外記錄有來源與用途依據的商業事件，按同戶同目標去重。
- 同步改目前會把年度回顧視為續約商機的 QA 預期；不直接刪掉年度回顧工作。

### 完成條件

- 只有年度回顧到期：有一筆服務義務，無商機、成交、佣金。
- 已存在續約案：不能抑制原年度回顧履約義務。
- 回顧中另發現新增需求：只建立一筆可追溯的機會，仍不能因分派就拿獎金。

### 程式證據

- [apps/api/src/modules/crm/source_policy.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/source_policy.py#L15-L23)
- [apps/api/src/modules/crm/http.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/http.py#L151-L160)
- [apps/api/src/modules/crm/ux_sources.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/ux_sources.py#L173-L187)
- [apps/api/src/modules/crm/ux_sources.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/ux_sources.py#L536-L547)
- [qa/test_ux_v4_crm.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/qa/test_ux_v4_crm.py#L354-L382)
- [apps/api/src/modules/service_cases/fulfillment.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/service_cases/fulfillment.py#L1-L12)

## BUS-07｜升級來源已有聯絡與適合度防護，新增需求／容量仍需明確證據

判定：`PARTIAL_BUSINESS_POLICY_GAP`；接回：UX5-OPPORTUNITY, UX5-PRICING。

### 已核實內容

- CrmService._outreach_exclusion 已檢查聯絡用途同意、撤回、推銷抑制、客訴／服務限制、eligible 及 S03/S04 適合度。不能宣稱升級沒有適合度控制。
- SourceSignal 目前以 condition/signals/eligible/current_service 等表示來源；_evaluate 以門檻、原服務、核定 offer、去重決定 eligible。未見新增需求明細、原權益是否已涵蓋、實際承接容量的明確判讀證據。

### 剩餘工作

- 接回 W01/W03/W04：升級依實際新增需求與可履行服務；只具費用潛力、原服務已涵蓋需求時結束本次升級且保留原權益。
- 獨立下期報價／續約事件符合資料用途與聯絡依據時才進 S13.2，不把升級結案自動轉成調價案。

### 完成條件

- 有錢但無新增需求：不建升級／調價案。
- 有新增需求但容量不足或不適合：保留原服務，明列原因與可恢復條件。
- 來源排除結果留下規則品質證據，不能算進個人業務已分派績效分母。

### 程式證據

- [apps/api/src/modules/crm/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/service.py#L1177-L1199)
- [apps/api/src/modules/crm/source_policy.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/source_policy.py#L40-L61)
- [apps/api/src/modules/crm/ux_sources.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/ux_sources.py#L495-L523)

## BUS-08｜S13 仍只有導覽模式宣告，固定報價工作鏈需實作

判定：`OBSERVED_MISSING_OPERATIONAL_MODES`；接回：UX5-PRICING, UX5-SUBSCRIPTION。

### 已核實內容

- current workbench.tsx 只在 frames 列 S13.1/S13.2/S13.3，正式 SCREENS 無對應報價操作。
- 固定 Plan/FixedOffer、Checkout 已有基礎，但不等於內部價值評估、留存與成本情境、授權核准、客戶接受同一固定報價版與申辦銜接。
- 已核定工作包允許政策控制下的個別固定報價；PR184 不宜寫死「不讓業務個別議價」。正確限制是不能自行突破核定授權帶，政策未核定只能內部試算，實際固定費用與服務條件須明示。

### 剩餘工作

- 完成既有 PRICING-W01～W05：服務版本／成本容量、可信實績與用途、原價／提案留存情境、固定條件核准、客戶接受／拒絕／到期、連原申辦。
- 內部意願與成本底線留授權工作區；使用的真實客戶績效未知就明示未知，不拿 Pool／模型績效代填。

### 完成條件

- 客戶接受與公司核准必須指同一固定報價版本。
- 拒絕或過期保留原有效契約；內部試算不建應收、不改費、不扣款。
- 接受→生效契約→已賺取收入→實際成本→淨貢獻→歸因及佣金可勾稽。

### 程式證據

- [apps/admin/src/shell/workbench.tsx (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/shell/workbench.tsx#L65-L78)
- [apps/admin/src/screens/index.ts (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/screens/index.ts#L28-L66)
- [apps/api/src/modules/subscriptions/service.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/subscriptions/service.py#L35-L52)
- [project/ux-v5-workpackets/UX5-PRICING.md (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/project/ux-v5-workpackets/UX5-PRICING.md#L45-L58)
- [project/ux-v5-workpackets/UX5-PRICING.md (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/project/ux-v5-workpackets/UX5-PRICING.md#L146-L161)

## BUS-09｜個人業務與規則品質分母必須分開，不能用未分派名單扣個人分

判定：`DOCUMENT_CORRECTION_KEEP_EXISTING_CODE_SEMANTICS`；接回：UX5-OPPORTUNITY, UX5-KPI。

### 已核實內容

- 現有 SourceRule.wire.denominator=mature_valid_assigned；_kpi 僅使用 assigned cohort 中成熟者，並將 immature 分開。source screening 又另算全來源 sample/excluded/reasons。
- PR184 方向表用「全成熟名單分母，保留未分派」容易將個人業務與來源篩選品質混為一個分母，應修正文案，不能因此改壞既有分母。

### 剩餘工作

- 個人業務：同來源、同方案、同規則版、已有效分派、觀察期成熟案件；已分派未接通／拒絕／失敗保留。
- 來源規則：全來源母體的入選／排除／未分派與資料不足另列；跨規則比較需相同成熟窗口與樣本足夠。
- 報價、續約、收入與貢獻各保留自己的 cohort 與定義，不用單一升級率替代。

### 完成條件

- 排除及未分派客戶不進個人業務分母；已分派失敗不得悄悄刪除。
- 觀察期未成熟不得先算失敗；未知結果標完整性，不當成功。

### 程式證據

- [apps/api/src/modules/crm/source_policy.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/source_policy.py#L84-L94)
- [apps/api/src/modules/crm/ux_sources.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/ux_sources.py#L289-L332)
- [apps/api/src/modules/crm/ux_sources.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/crm/ux_sources.py#L357-L380)

## BUS-10｜服務結案候選有進展，履約觸發／容量／成本仍須接回

判定：`PARTIAL_CANDIDATE`；接回：UX5-SERVICE。

### 已核實內容

- PR133 head 85f90563ff11050bb86ae3ec53de3c625de216dd 對同案必要義務與結案證據採唯讀 port，保留重開證據；不是 UC14 全部完成。
- PR本身仍保留成本來源、履約日程與完整瀏覽器驗收於母卡，不能以 closure evidence 的局部成功判父任務完成。
- 現有服務來源支援 contract_service/annual_review/professional_request/consented_event_followup；行政客服與專業履約可以保留原案脈絡。

### 剩餘工作

- 按 SERVICE-W01 契約版本產生義務／日程，不憑員工想到才記錄。
- 按 W05 將投入工時接正式成本來源，回饋方案容量與淨貢獻。
- 必要問題未解不能結案；非必要後續工作可保留承接人及期限，不無限阻擋。

### 完成條件

- 服務完成、滿意度與升級成交分列；完成年度回顧不自動佣金。
- 結案與重開保持同案證據，客服／財會交接不重建重複客戶與案件。

### 程式證據

- [apps/api/src/modules/service_cases/fulfillment.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/service_cases/fulfillment.py#L1-L12)
- [apps/admin/src/features/service/CaseIntake.tsx (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/service/CaseIntake.tsx#L1-L28)
- [tests/modules/service_cases/traceability.md (85f90563)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/85f90563ff11050bb86ae3ec53de3c625de216dd/tests/modules/service_cases/traceability.md)

## BUS-11｜M09 正式供應商仍未接，合成測試不能當正式交付能力

判定：`VERIFIED_PRODUCTION_INTEGRATION_GAP`；接回：UX5-DELIVERY。

### 已核實內容

- current plugin.py 明確聲明沒有 real LINE/SMS/email/entitlement/publication adapter；register 組合 Fake ports 與 InMemoryRepository。production guard 正確拒絕假件並報模組註冊失敗。
- PR182 改用 SyntheticReportEligibility 後仍 Fake providers；不是已接 LegendFlow 真實會員下載。

### 剩餘工作

- 在本repo完成受支持的正式 adapter、設定與合約測試，外部端點不可用則保留明確 adapter gap。
- 對固定外部版本跑供應商 sandbox 契約及下載內容／回執核驗；不修改外部 Pantheon/LegendFlow repo。

### 完成條件

- 同產品 SHA、同 provider 版本的資料、授權、簽署下載、通知及原回執證據。
- 測試只用合成身分／sandbox，不對真客戶發送或支付。

### 程式證據

- [apps/api/src/modules/legendflow_delivery/plugin.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/legendflow_delivery/plugin.py#L1-L8)
- [apps/api/src/modules/legendflow_delivery/plugin.py (c80cd53d)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/legendflow_delivery/plugin.py#L39-L58)
- [apps/api/src/modules/legendflow_delivery/plugin.py (15df39b7)](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/15df39b71b34648b9e6c36458137ae68f4713997/apps/api/src/modules/legendflow_delivery/plugin.py#L236-L256)



---

# 2026-12-16 財會、合規與營運治理進度／方向核讀

產品基準：`c80cd53d85c7afd5c504877590446c9b415e410b`。比較基準：`e30995121f12a34a587e9f1f2928d035939f2f3d`。查核時間：2026-12-16T20:36:51+08:00。

本文件核對實際程式、PR metadata、已提交測試紀錄及指定路徑的 Git 歷史。本輪沒有執行產品／瀏覽器測試、讀取 live task board、修改 repo 或執行外部操作。測試數若來自作者證據，明確保留來源性質。

## 主要結論

財會、獎金、退款有可沿用的既有邏輯；上次盤點後這幾個核心路徑沒有新增合併，正式支出／應付、CostStatement 來源與固定費商業鏈仍未補齊。新的合併主要改善讀取／命令恢復、證據、權限與分析完整性。這些改善有價值，但應與可完成收支及營運工作流程的進度分開呈現。

目前可辨識的整合阻塞是 #174 canonical OpenAPI 未同步、#175 個資核心未註冊公開事件／HTTP、#178 申報核心未掛正式入口與持久化；其中本庫的接線與 repository 工程不能全部歸成等待外部供應商。另一方面，#154/#162 已完成合成 SQLite 隔離備份還原，不能再說備援完全沒有實作。

## 需要更正 PR #184 的部分

- **KPI 狀態：** #165 已合併承接 #148，現行程式已處理跨端點成本完整性與來源時點等舊 finding。#148 留在 GitHub open 是過期候選收斂問題，不能當仍存在的兩個產品缺陷。
- **證據範圍：** #174 的 8 筆新請求／回應對既有 schema 0/8 相容是 PR 作者提供的重現結果，本輪沒有重跑。已獨立靜態核對 canonical PEOPLE_SCOPE enum、缺 policy_version/access_rules/effective_access，足以確認實質契約差異。
- **可操作程度：** #175/#178 是領域核心候選；不能描述為 S21.3／S17.3 已有完整可操作頁面。
- **持久化與復原：** 本庫 M14/M12/M04 plugin 仍使用 InMemory + fake；People、CRM 另有 SQLite 實作與真實檔案還原演練，因此不可概括成所有模組都未持久化。

## 九個原任務的現況

| 原任務 | 可觀察成果 | 判定 | 本輪證據項 |
|---|---|---|---|
| UX5-LEDGER | 既有收款／認列／退款／關帳基礎；本輪無 finance 核心合併增量 | OPEN_FULL_SCOPE | GOV-01、GOV-03、GOV-11 |
| UX5-BONUS | 既有認列基礎、獎金及原受領項調整；本輪無核心合併增量 | OPEN_FULL_SCOPE | GOV-03、GOV-11 |
| UX5-REFUND | 既有試算、核准、執行與原回執；本輪無核心合併增量 | OPEN_FULL_SCOPE | GOV-03、GOV-11 |
| UX5-AML | #159/#171 已合併案件恢復與證據；#178 申報核心待整合 | PARTIAL_WITH_OPEN_CANDIDATE | GOV-03、GOV-06 |
| UX5-COMPLIANCE | #142/#157 已合併命令恢復與素材撤回影響；#176 制度版顯示候選 | PARTIAL_WITH_OPEN_CANDIDATE | GOV-07 |
| UX5-PEOPLE | #145/#155/#169 已合併撤權及恢復；#174 用途授權候選有 canonical API 差異 | PARTIAL_WITH_CONTRACT_BLOCKER | GOV-04、GOV-05 |
| UX5-AUDIT | #139/#152/#167/#172 已合併；#180 母體抽樣核心候選 | PARTIAL_WITH_OPEN_CANDIDATE | GOV-08 |
| UX5-OPS | #146 原筆恢復、#154/#162 真正合成 SQLite 演練已合併；#175 未掛載個資核心 | PARTIAL_WITH_OPEN_CANDIDATE | GOV-09、GOV-10 |
| UX5-KPI | #165 已合併，繼承修正 #148；正式成本及全商業鏈仍缺 | MERGED_PARTIAL | GOV-01、GOV-02、GOV-11 |

## 詳細發現與接回工作

### GOV-01｜支出、應付與正式成本來源仍是商業閉環的主要缺口

**優先序：P0；狀態：OPEN_NO_MERGED_FINANCE_DELTA。** 接回 UX5-LEDGER-W03、UX5-LEDGER-W05、UX5-KPI-W03、UX5-KPI-W04。原缺口 UXG-09。

財會已有收款、收入、退款、對帳、匯出等核心；核讀現役 finance 畫面與 M14 操作未見完整供應商請款→驗收→應付→出款→銀行對帳，以及預算／資產／保證金模式。從上次 dev e3099512 到 c80cd53，指定 finance_control、commissions 及 finance screens 路徑沒有新增提交；唯一相關增量是 analytics 前端 #165。CostStatement 仍由 SyntheticWorld 的 M14 services 注入，正式供應端缺失，不能因 KPI 修好顯示就宣稱已能算真實成本。

**核讀證據**

- [apps/admin/src/screens/finance.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/screens/finance.tsx)，c80cd53d，第 121,261,311,323,345 行。現役畫面為 reconciliation/refund/commission/revenue/close。
- [apps/api/src/modules/analytics/module_facts.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/analytics/module_facts.py)，c80cd53d，第 490-499,585-611 行。
- [apps/api/src/modules/analytics/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/analytics/README.md)，c80cd53d，第 22-23 行。
- [apps/api/src/modules/finance_control/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/finance_control/service.py)，c80cd53d，第 156-2537 行。核讀公開 command/query 範圍及支出功能缺口；不是只依未見 PR 推斷。

**剩餘工作**

- 由原 UX5-LEDGER-W03 接續正式費用／應付來源，保存憑證、驗收、服務期間、用途、成本動因與政策版。
- 將同一成本來源分攤結果供正式 CostStatement，並接 W05 關帳控制數；缺來源保持不可計算。
- S15.3 正常、退回、未知付款回執、重複事件及關帳後調整與同一契約鏈驗收。

**完成條件**

- 可由每戶／每服務鏈成本下鑽至核准來源與實際期間。
- 每筆來源只分攤一次，分攤合計等於來源額；未知成本不補零。
- 成本完整性與關帳狀態可由同一版本數據重算。

**效果：** 讓每戶顧問費與履約、研究、AI、資料及人工費用能比較；成本清冊未齊時不能用漂亮貢獻數字考核業務。

### GOV-02｜KPI #165 已合併接續 #148，舊 finding 不能繼續當現況

**優先序：P0；狀態：MERGED_PARTIAL_OLD_CANDIDATE_SUPERSEDED。** 接回 UX5-KPI-W01、UX5-KPI-W04。原缺口 UXG-09、UXG-10。

#165 在 dev 的合併提交為 32222c6cafe688ce9671512ecdc673d97cfb2193。現行 checkCosts/costConflict/metricState 核對成本類別、來源、分攤守恆與跨回應金額／版次；instantMicros、recordMatchesSnapshot 核對精確時點。PR184 原文以 #148 還有兩個 review finding 作當前阻塞，應修正為『#165 已合併局部；#148 為舊候選待 supervisor 收斂』。這次核讀沒有證實舊兩項缺陷仍存在。

**核讀證據**

- [apps/admin/src/features/analytics/AnalyticsWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/analytics/AnalyticsWorkbench.tsx)，c80cd53d，第 95-175,326-384 行。
- [tests/modules/analytics/ux5-snapshot-evidence.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/analytics/ux5-snapshot-evidence.md)，c80cd53d，第 441-499 行。
- [PR #165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)，候選 d0ccf728。**作者報告**：PR metadata 的第五輪說明不是最新完整進度；合併版本文件已記錄第八輪及當月/跨月各 75 個 Node 案例。測試數為原作者證據，本次未重跑。
- [PR #148](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/148)，候選 d9ff2a39。**作者報告**：仍開啟的舊 ReviewBus 候選，不可取代已合併 #165。

**剩餘工作**

- task-status/direction-validation 更新為已合併的成本顯示與快照核對成果；原 #148 只列待人工核對的過期卡。
- 以原 KPI W02/W03/W04/W05/W06 承接真來源、成熟 cohort、業務改進與效果證據；不重做 #165 修復。

**完成條件**

- 同一產品 SHA 的真實來源／成本與成熟案件到貢獻鏈可下鑽，另有全畫面與 E2E 證據。

**效果：** 已降低讀錯快照或把缺成本當利潤的風險；尚未提供可營運的成本來源。

### GOV-03｜財會、獎金與 AML 的正式持久化／內部資料接線仍是本平台工作

**優先序：P0；狀態：OPEN_LOCAL_INTEGRATION_AND_PERSISTENCE。** 接回 UX5-LEDGER-W05、UX5-BONUS-W01、UX5-BONUS-W04、UX5-REFUND-W03、UX5-AML-W04。原缺口 UXG-13、UXG-14。

當前 M14、M12、M04 plugin 分別直接註冊 InMemoryRepository 及 FakeRefundProvider/FakeRevenueBasis/FakeScreeningProvider 等。production guard 拒絕 fake 是正確保護，但守門拒絕不等於已具可運作的正式 repository。不能把這項全部歸成等外部供應商：本庫 durable repository/UoW、權威跨模組讀取、audit/outbox、原命令恢復仍需實作。

**核讀證據**

- [apps/api/src/modules/finance_control/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/finance_control/plugin.py)，c80cd53d，第 3-6,65-71 行。
- [apps/api/src/modules/commissions/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/commissions/plugin.py)，c80cd53d，第 3-6,65-71 行。
- [apps/api/src/modules/aml_cft/plugin.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/aml_cft/plugin.py)，c80cd53d，第 3-6,63-68 行。
- [apps/api/src/modules/finance_control/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/finance_control/README.md)，c80cd53d，第 17-31 行。
- [apps/api/src/modules/people/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/people/README.md)，c80cd53d，第 9,20 行。People 有合成 SQLite，不能概括全系統只有記憶體。

**剩餘工作**

- 本庫先補正式 repository/transaction、M01/M02/M10/M11/M12/M14 權威資料連接與映射，不修改外部 repo。
- 在可重啟的同一測試環境核對款項、收入、原獎金、退款意圖、回執與 audit/outbox 一致。
- 供應商 sandbox 與公司政策另列外部放行條件；本地工程不因等待正式設定停住。

**完成條件**

- 退出應用程序後，原案件／帳務／回執可從持久化儲存重建，重播不新增款項、獎金或申報。

**效果：** 避免測試通過而重啟即遺失帳務與決策；維持可核對的收入、費用及合規成本。

### GOV-04｜#174 擴大用途授權方向正確，canonical OpenAPI 尚不相容

**優先序：P0；狀態：OPEN_CANDIDATE_CONTRACT_BLOCKER。** 接回 UX5-PEOPLE-W03、UX5-PEOPLE-W05。原缺口 UXG-18。

dev 的 PeopleWorkbench 仍硬寫 analyst_signer/analyst_report/research_confidential。#174 候選已改由伺服器 AccessPolicy 選範圍，區分核准與當下生效，提供 has_scoped_grant；但現行 api/build_contracts.py 的 PEOPLE_SCOPE 仍只允許研究簽署組合，PeopleChangeRequest 也未收 policy_version，PeoplePolicy/StaffDetail 未收 access_rules/effective_access。這是目前可直接核對的契約差異。

**核讀證據**

- [apps/admin/src/features/people/PeopleWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/people/PeopleWorkbench.tsx)，c80cd53d，第 154-158 行。
- [api/build_contracts.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/api/build_contracts.py)，c80cd53d，第 755-787 行。
- [apps/api/src/modules/people/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/f4ba69aab5f0d0ee3bf23334d16c5a27b21c4223/apps/api/src/modules/people/service.py)，f4ba69aa，第 47-58,133-185 行。
- [apps/api/src/modules/people/policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/f4ba69aab5f0d0ee3bf23334d16c5a27b21c4223/apps/api/src/modules/people/policy.py)，f4ba69aa，第 29-84,196 行。
- [apps/admin/src/features/people/PeopleWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/f4ba69aab5f0d0ee3bf23334d16c5a27b21c4223/apps/admin/src/features/people/PeopleWorkbench.tsx)，f4ba69aa，第 119-161,235,304-307 行。
- [PR #174](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/174)，候選 f4ba69aa。**作者報告**：PR 作者報告現行 schema 對 8 筆 grant/delegate request/response 為 0/8、記憶體提案為 8/8。本次未執行這個重現，數字只能標 PR 自述；本次已獨立靜態核對上述 enum 與缺欄位不相容。

**剩餘工作**

- 由 API steward 將最小契約提案收斂到 generator、canonical OpenAPI、fixtures 及 client，相同候選跑實際新請求/回應相容性驗證。
- 將非研究模組的具體操作接 has_scoped_grant，逐物件／用途／期限重新判斷；不是只在 People 畫面顯示授權。
- 正式公司角色政策另核定，合成業務／交付規則不能當所有平台職務已啟用。

**完成條件**

- 新舊有效 client 的請求與回應均通過 canonical schema，目標模組確實套用核准範圍。
- 越權、到期、撤權、代理失效及跨租戶操作被拒絕，原回執查詢亦重驗授權。

**效果：** 讓非分析師工作也能受控分派與交接；避免局部 UI 做完但 API client 無法使用。

### GOV-05｜資格失效、離職撤權與重載恢復已有真實增量

**優先序：P1；狀態：MERGED_PARTIAL。** 接回 UX5-PEOPLE-W01、UX5-PEOPLE-W04、UX5-PEOPLE-W05。原缺口 UXG-13、UXG-18。

#155 將有效職權接入人員狀態及研究簽署／恢復的授權判斷；#169 保留原身分、原操作與整頁重載恢復。現有 People SQLite 同交易保留投影及命令證據，可在配置專用檔案後跨程序保存合成狀態。這些成果應列已合併，不應仍描述成只有隱藏按鈕；正式 IdP／全平台資源與完整 UX 驗收仍未齊。

**核讀證據**

- [apps/api/src/modules/people/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/people/service.py)，c80cd53d，第 40-68,339-404,488-533 行。
- [apps/api/src/modules/people/policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/people/policy.py)，c80cd53d，第 119-129 行。
- [apps/api/src/modules/people/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/people/README.md)，c80cd53d，第 9-20 行。
- [tests/modules/people/ux5-document-reload-recovery.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/people/ux5-document-reload-recovery.md)，c80cd53d，第 1-120 行。

**剩餘工作**

- 延用已合併的撤權和命令證據，補 People W03 的非研究用途與實際各模組採用。
- 驗證直接網址、下載、舊 session、晚到回應、交接後資格與原簽署結果。

**完成條件**

- 離職生效即阻擋受管動作，未完工作能合法交接而不讓新負責人冒簽舊結論。

**效果：** 減少離職、資格到期後的人工作業風險及重複查核。

### GOV-06｜AML 案件證據已補強，#178 申報核心尚未成可操作 S17.3

**優先序：P1；狀態：MERGED_CASE_EVIDENCE_OPEN_FILING_CORE。** 接回 UX5-AML-W02、UX5-AML-W03、UX5-AML-W04、UX5-AML-W05。原缺口 UXG-16。

#171 已合併明確選取受限證據與原文恢復。#178 在 M04 service/domain 增加精確文件、有序證據、異人核決、原提交意圖／回執與補正鏈，與正常案件限制分開。候選只涵蓋領域服務及 InMemoryRepository；HTTP、公開契約、S17.3、正式申報 provider／人工收件證明與 PG 尚未接通。舊 record_filing_reference 仍只作歷史紀錄。

**核讀證據**

- [apps/admin/src/features/aml_cft/AmlWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/aml_cft/AmlWorkbench.tsx)，c80cd53d，第 85-135 行。
- [apps/admin/src/features/aml_cft/EvidenceSelection.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/aml_cft/EvidenceSelection.tsx)，c80cd53d，第 1-100 行。
- [apps/api/src/modules/aml_cft/http.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/aml_cft/http.py)，c80cd53d，第 119-120,163 行。
- [apps/api/src/modules/aml_cft/filing.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c1548be23a0fc2cd7c3f48a0d2f750e3e01475df/apps/api/src/modules/aml_cft/filing.py)，c1548be2，第 56-173 行。
- [tests/modules/aml_cft/ux5-filing-lifecycle.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c1548be23a0fc2cd7c3f48a0d2f750e3e01475df/tests/modules/aml_cft/ux5-filing-lifecycle.md)，c1548be2，第 9-12,64-66 行。
- [database/proposals/ux-v5/aml/filing-lifecycle-contract.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c1548be23a0fc2cd7c3f48a0d2f750e3e01475df/database/proposals/ux-v5/aml/filing-lifecycle-contract.md)，c1548be2，第 3,28-35 行。

**剩餘工作**

- 接回 W04：同一核決版本的正式 query/command 契約、角色授權、S17.3 操作及持久化 intent/receipt。
- 再接受控提交或人工送件證明；未知結果只查原意圖；一般客服／業務只見中性限制。
- 驗證申報結果不隱含解除所有服務限制，補正另版但原報及原回執保留。

**完成條件**

- 專責人員可由正式入口完成草稿、退回、新版、異人核決、送件、查原、補正和留存，敏感內容不出現在一般客戶360或匯出。

**效果：** 減少人工重建證據、重複送件和申報資料外洩；衡量案件處理時間與證據完整性，不能以申報件數多寡當品質。

### GOV-07｜素材撤回影響已有實作，制度現行版顯示在 #176 候選

**優先序：P1；狀態：MERGED_PARTIAL_OPEN_POLICY_DISPLAY。** 接回 UX5-COMPLIANCE-W02、UX5-COMPLIANCE-W03、UX5-COMPLIANCE-W04。原缺口 UXG-14。

#157 已讓撤回前核對指定素材版的使用證據與成本；#176 改 Policies.tsx，收合時同時顯示現行合成適用版與最新待審／退回版，舊版不被待審新版取代。方向符合版本責任。#176 只改顯示和專項測試，不能當公司正式政策生效或外部通路已撤下。

**核讀證據**

- [apps/admin/src/features/compliance/Materials.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/compliance/Materials.tsx)，c80cd53d，第 115-160 行。
- [apps/admin/src/features/compliance/Policies.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/cbe403b2178821302872bc0747bd42caac8e9998/apps/admin/src/features/compliance/Policies.tsx)，cbe403b2，第 1-230 行。
- [PR #176](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/176)，候選 cbe403b2。**作者報告**：作者明列完整 UC18、瀏覽器、正式核定及外部使用/撤下回執仍留母卡；測試數為作者證據，本次未重跑。

**剩餘工作**

- 保留核准版、實際使用版、公司正式生效與撤下回執分欄。
- 將制度改版影響連到契約、服務規則與必要訓練；各來源返回實際原證據。

**完成條件**

- 待審／退回的新版本不取代現行版；正式使用版與通路原件可逐一核對，撤回影響不靠單一綠勾。

**效果：** 避免員工誤用未生效制度，縮短素材撤回與取證時間。

### GOV-08｜稽核時限與恢復已進 dev，完整母體抽樣為 #180 候選

**優先序：P1；狀態：MERGED_WORKSPACE_OPEN_POPULATION_CORE。** 接回 UX5-AUDIT-W01、UX5-AUDIT-W02、UX5-AUDIT-W03、UX5-AUDIT-W05。原缺口 UXG-11、UXG-14。

#139/#152/#167 修正讀取、選樣及命令遲到回應隔離；#172 顯示原期限、逾期及獨立複查狀態。#180 新增完整母體來源證明、核定範圍與抽樣版凍結、可重現取樣、封包前重核，並修改三個 QA 正例明確注入合成母體。候選不是單純 UI 修正，也未完成正式來源組裝與持久化提案。

**核讀證據**

- [apps/admin/src/features/audit/FindingDeadline.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/audit/FindingDeadline.tsx)，c80cd53d，第 1-52 行。
- [apps/admin/src/features/audit/Plan.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/admin/src/features/audit/Plan.tsx)，c80cd53d，第 156-205 行。
- [apps/api/src/modules/audit/population.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/58efe0f0a3607adfa14b5414d7576720a8d69ad7/apps/api/src/modules/audit/population.py)，58efe0f0，第 19-89 行。
- [apps/api/src/modules/audit/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/58efe0f0a3607adfa14b5414d7576720a8d69ad7/apps/api/src/modules/audit/service.py)，58efe0f0，第 1-400 行。
- [tests/modules/audit/ux5-population-lock.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/58efe0f0a3607adfa14b5414d7576720a8d69ad7/tests/modules/audit/ux5-population-lock.md)，58efe0f0，第 137-172 行。

**剩餘工作**

- 接 #180 的母體 adapter 與核定抽樣設定到正式入口，完整包含成功／失敗結果及游標驗證。
- 原證據、樣本版、補樣、新封包、退回與獨立複查保留歷史；正式持久化提案交 data steward。
- 在合併後產品 SHA 驗 S20.1–20.3 的角色、正常／例外與瀏覽器操作。

**完成條件**

- 可重現完整母體與樣本，未配置來源不得靠單筆成功事件封包；責任人不能自行關閉缺失。

**效果：** 降低查核取證人工與抽錯母體風險；追蹤每案取證分鐘、原期限逾期與獨立複查結案率。

### GOV-09｜#175 個資核心未註冊到正式事件與 HTTP，不能算完整個資處理頁

**優先序：P0；狀態：OPEN_CANDIDATE_NOT_REGISTERED。** 接回 UX5-OPS-W01、UX5-OPS-W02、UX5-OPS-W04。原缺口 UXG-17。

候選有原案／本人／範圍驗證、逐類保存與使用限制、異人核定、操作／回覆回執、對客安全摘要；privacy.py 的 operations.privacy_request_changed 明記 proposal。候選未改 app.py、公開 event registry 或 HTTP；專項使用隔離測試 EventCatalog，原公開目錄缺契約時回滾。S21.3 操作與來源、持久化均待接回。

**核讀證據**

- [apps/api/src/modules/recovery/privacy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/ca5a71cebbc75071c68c58b7653fdf26ca32c80f/apps/api/src/modules/recovery/privacy.py)，ca5a71ce，第 18-22 行。
- [apps/api/src/modules/recovery/privacy_ports.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/ca5a71cebbc75071c68c58b7653fdf26ca32c80f/apps/api/src/modules/recovery/privacy_ports.py)，ca5a71ce，第 17-87 行。
- [tests/modules/recovery/ux5-privacy-requests.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/ca5a71cebbc75071c68c58b7653fdf26ca32c80f/tests/modules/recovery/ux5-privacy-requests.md)，ca5a71ce，第 10,24-30,67-72 行。

**剩餘工作**

- 由平台及契約 steward 補事件、HTTP、RBAC、消費者去重與持久化交易；沿現有內部作業入口掛 S21.3。
- 資料權責人 adapter 回原件與保存判斷；查詢、更正、停止利用與刪除試算各有權威回執，未知不補成功。
- 資安事件 UC21-D、供應商治理 UC21-F 仍需各自完整操作模式，不能被此個資核心取代。

**完成條件**

- 正式註冊環境可由受理→補正→核決→原處理→查原回執→客服安全結果，不需測試專用 event registry 才能執行。

**效果：** 讓個資工作真正完成一次、可查原並有責任；不讓大量測試通過掩蓋正式入口不可用。

### GOV-10｜#154/#162 已有真正 SQLite 隔離還原進展，完整 DR 仍未完成

**優先序：P1；狀態：MERGED_SYNTHETIC_DURABLE_DRILLS。** 接回 UX5-OPS-W05。原缺口 UXG-13、UXG-17。

scripts/recovery_drill.py 實際建立、關閉並刪除本輪來源目錄，使用 SQLite 備份還原到獨立目錄，驗證前後資料摘要、原回執、權限及重播副作用。M10 與 People 的恢復不是只有一段計畫書，應記已合併成果。範圍仍是合成單一資料源、LocalEventBus／People SQLite；正式 PG/PITR、跨模組一致時點、物件存放、外部效果對帳、RPO/RTO 及 S21.2 未證明。

**核讀證據**

- [scripts/recovery_drill.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/scripts/recovery_drill.py)，c80cd53d，第 436-478 行。
- [tests/modules/recovery/ux5-restore-drill.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/recovery/ux5-restore-drill.md)，c80cd53d，第 1-120 行。
- [tests/modules/recovery/ux5-people-restore-drill.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/tests/modules/recovery/ux5-people-restore-drill.md)，c80cd53d，第 32-39,54-84 行。

**剩餘工作**

- 重用現有 drill 的還原前後控制數及撤權斷言，擴充正式持久化與跨模組一致復原點。
- 將備份排程、還原核准、實際執行結果與業務對帳接入 S21.2，避免重建另一套恢復工具。

**完成條件**

- 從受驗備份恢復後，帳務、權限、簽署／交付、inbox/outbox 控制數一致，未知外部效果按原件核對且不重發。

**效果：** 降低資料遺失與重複副作用造成的營運中斷；以核定 RPO/RTO 與實際復原對帳衡量。

### GOV-11｜獎金、退款的既有真邏輯可沿用，但完整固定費商業鏈未同版驗收

**優先序：P0；狀態：EXISTING_CORE_INCOMPLETE_V5_ACCEPTANCE。** 接回 UX5-LEDGER-W01、UX5-LEDGER-W04、UX5-BONUS-W01、UX5-BONUS-W02、UX5-BONUS-W04、UX5-REFUND-W02、UX5-REFUND-W04、UX5-REFUND-W05、UX5-KPI-W02。原缺口 UXG-10。

M12 已有財會認列基礎、促成紀錄、原受領人／原政策沖回、批次付款等邏輯；M14 已分開收款、認列與退款配置。上次以來指定核心路徑無新增提交，不能稱從零未做。剩餘重點是核定政策、正式來源、終止日期／現金退款分開、重複扣款保留服務、同一調整不重扣 E，以及與固定報價、成熟 cohort 和真成本的同輪 E2E。

**核讀證據**

- [apps/api/src/modules/commissions/calculation.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/commissions/calculation.py)，c80cd53d，第 55-85 行。
- [apps/api/src/modules/commissions/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/commissions/service.py)，c80cd53d，第 427-475,479-577,860-885 行。
- [apps/api/src/modules/finance_control/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/finance_control/README.md)，c80cd53d，第 7-15 行。
- [apps/api/src/modules/analytics/module_facts.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/c80cd53d85c7afd5c504877590446c9b415e410b/apps/api/src/modules/analytics/module_facts.py)，c80cd53d，第 307-350,354-388 行。

**剩餘工作**

- 既有原卡保留；用同一成熟名單／報價／契約／付款／認列／成本／獎金測資串 E2E03 和 E2E05。
- 納入未接通、拒絕、原價續約、退款及部分失敗；個人升級率用成熟有效指派分母，來源規則品質另計全候選與排除。
- 完成政策 A/B 成本試算、獨立核准、正式結算／付款及追調各步，不讓任務分派自動產生獎金。

**完成條件**

- 收現不等同營收，收入調整與佣金沖回各自按原事實一次；一契約退款不誤停另一契約。
- 同 SHA 的 E2E 證據可核對實際促成人、財會基礎、每次成本及成熟分母。

**效果：** 能以真正收入與成本考核業務帶來的貢獻，而非聯絡紀錄數、指派件數或虛擬 Pool 損益。

## 已執行的核對命令與界線

- `git log --format='%h %s' e3099512..c80cd53 -- apps/api/src/modules/finance_control apps/admin/src/features/finance_control apps/api/src/modules/commissions apps/admin/src/features/commissions apps/admin/src/screens/finance.tsx apps/api/src/modules/analytics apps/admin/src/features/analytics`：僅回傳 `32222c6`（#165 analytics）。
- 對目前 source、workpackets、候選來源及 API generator 執行唯讀 `rg`／逐行檢視；候選以各自 SHA 讀取。
- 未執行 PR 作者提供的 pytest／Node／HTTP 重現命令；本輪不產生新的產品 PASS。
- 各候選的是否合併與 head 以附屬 JSON 的 `pr_snapshots` 為準；不由測試文件中的歷史『待審』字樣推斷當前 GitHub 狀態。

## Supervisor 接續原則

把上述缺口接回原 UX5 工作包 W 項。已合併 #165、#155、#169、#171、#157、#172、#154、#162 等成果保留並重用；新候選審查完成後，必須另追蹤其 canonical 契約、正式入口、持久化及 E2E 承接責任，不能以單一 service 單元測試代替父任務完成。

商業閉環與合規／治理工作應並行。優先讓 UX5-LEDGER-W03、固定報價到收入／成本／獎金同鏈、以及 #174/#175/#178 的平台接線具有明確承接人與完成條件，避免持續累積局部恢復修補而沒有可完成的日常營運工作。
