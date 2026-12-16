# UX v5｜Supervisor下一工作與完成條件

本次12項行動是既有24任務/117工作項的接續指引，不是新增12個產品任務或第二套runtime。先核對live/archive及候選，再附回下列原W；已在進行的工作維持owner、reviewer與候選。

## 分派原則

商業正常路徑、合規/財會、正式內部接線及驗收工具並行。優先序表示風險及營運影響，不新增所有工作等待前一工作完成的串行關卡。外部sandbox缺少時，繼續本庫契約、adapter、畫面及合成驗證。每次交付須說明「業務動作完成什麼結果」，保留必要可靠性修正。

| 行動 | 優先序 | 接回任務 | 下一個可驗收結果 |
|---|---|---|---|
| ACT-01 年度回顧回到履約，商機與考核保留真正來源 | P0 | UX5-OPPORTUNITY、UX5-SERVICE、UX5-ATTRIBUTION、UX5-KPI | 僅年度回顧到期：1筆有效履約義務、0商機、0成交、0獎金。 |
| ACT-02 共同研究閱讀資格與模型訊號/私人內容權益分開 | P0 | UX5-DELIVERY、UX5-RESEARCH、UX5-SUBSCRIPTION、UX5-MEMBER | 不同核定會員方案、無該model訂閱且無原delivery者可讀共同正式報告。 |
| ACT-03 完成原稿直接採用與本人已閱版本簽署 | P0 | UX5-RESEARCH、UX5-DECISION、UX5-PEOPLE、UX5-DELIVERY | 不下載/不上傳也能原稿→實質覆核→簽署→可讀發布。 |
| ACT-04 網站收件到有效Profile及訂閱承接 | P0 | UX5-PROFILE、UX5-MATCH、UX5-SUBSCRIPTION、UX5-CATALOG | 本庫驗證完整性契約、來源版本與收件狀態；完整收件後台才核對，不新增代客上傳。LegendFlow前台必填阻擋須外部provider契約/操作證據驗收，未接通記未驗，不另建會員註冊頁。 |
| ACT-05 內部價值評估到核准固定報價與實際轉換 | P0 | UX5-PRICING、UX5-OPPORTUNITY、UX5-SUBSCRIPTION、UX5-MEMBER、UX5-ATTRIBUTION | 接受確切報價版只建立或連結UC04申辦；依客簽、公司承接及適用生效條件形成對應契約/權益。報價過期/拒絕/撤回不直接建立有效服務或獎金；已成立契約另走正式變更/終止及適用退款流程。 |
| ACT-06 正式支出成本接回收入、獎金與退款同鏈 | P0 | UX5-LEDGER、UX5-BONUS、UX5-REFUND、UX5-SERVICE、UX5-KPI | 每筆成本分攤合計等於來源額、同來源不重複歸集，缺失成本不補0。 |
| ACT-07 AML申報核心接成受限的正式操作流程 | P1 | UX5-AML、UX5-COMPLIANCE、UX5-AUDIT | 核決和送件固定同版，補正另版；重試不重複申報。 |
| ACT-08 跨職務權限的正式契約與消費端對齊 | P0 | UX5-PEOPLE、UX5-COMPLIANCE | 新舊正式request/response fixtures均通過canonical schema；不得把作者提案schema成功當現行契約成功。 |
| ACT-09 治理候選接到可結案的正式工作頁與原件 | P1 | UX5-OPS、UX5-AUDIT、UX5-COMPLIANCE、UX5-ATTRIBUTION | 沒有原件/適用版/必要後續工作不能用通用成功按鈕結案。 |
| ACT-10 本平台正式持久化與內部權威資料連接 | P0 | UX5-OPS、UX5-LEDGER、UX5-BONUS、UX5-REFUND、UX5-AML、UX5-RESEARCH、UX5-DELIVERY、UX5-UAT | 用正式schema及production repository路徑執行本平台合成外部provider E2E；服務重啟後原命令/回執/帳務仍一致。 |
| ACT-11 接回候選CI並擴充真正業務寫入E2E | P0 | UX5-UAT-PREP、UX5-UAT | 每個PASS有實測testID、原件讀回、授權及副作用/帳務斷言。 |
| ACT-12 現場任務與已承接PR收斂，避免重做 | P1 | UX5-MEMBER、UX5-KPI、UX5-MATCH、UX5-UAT | 不覆寫活躍卡、既有角色、候選及驗收；已合併局部對應W可沿用、父任務剩餘範圍仍完整。 |

## ACT-01｜年度回顧回到履約，商機與考核保留真正來源

優先序：**P0**。接回：[UX5-OPPORTUNITY](../../ux-v5-workpackets/UX5-OPPORTUNITY.md)、[UX5-SERVICE](../../ux-v5-workpackets/UX5-SERVICE.md)、[UX5-ATTRIBUTION](../../ux-v5-workpackets/UX5-ATTRIBUTION.md)、[UX5-KPI](../../ux-v5-workpackets/UX5-KPI.md)。

原工作項：`UX5-OPPORTUNITY-W01`、`UX5-OPPORTUNITY-W02`、`UX5-OPPORTUNITY-W03`、`UX5-SERVICE-W01`、`UX5-ATTRIBUTION-W03`、`UX5-KPI-W02`。

可沿用：既有原任務實作與本次直接核讀證據。

### 實作與接線

1. S06 annual_review_due產生契約履約義務，保留契約/期間/義務版；不走_assign建立renewal Opportunity。
2. 新增需求另有來源事件、服務適合性及聯絡依據，才建一筆商機；只有支付潛力而無新需求的升級案結束，原約不變。
3. 修既有S06與S05共用商機去重的測試預期，並區分履約完成與銷售轉換。
4. 個人業務採同規則/來源/方案的成熟有效指派分母；規則品質另列入選/排除/未指派與原因。

### 完成條件

- 僅年度回顧到期：1筆有效履約義務、0商機、0成交、0獎金。
- 重播同事件不重複義務；回顧提出新增需求後另有新來源，產生1筆合法商機。
- 未聯絡、未接、拒絕、申辦失敗保留在成熟已指派分母；未指派不算某業務失敗，未成熟標pending。

相關範圍：`apps/api/src/modules/crm/source_policy.py`、`apps/api/src/modules/crm/ux_sources.py`、`apps/api/src/modules/service_cases`、`qa/test_ux_v4_crm.py`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-03、E2E-04。**效果：** 避免偽商機和錯誤考核；把顧問履約成本與業務轉換貢獻分開。

## ACT-02｜共同研究閱讀資格與模型訊號/私人內容權益分開

優先序：**P0**。接回：[UX5-DELIVERY](../../ux-v5-workpackets/UX5-DELIVERY.md)、[UX5-RESEARCH](../../ux-v5-workpackets/UX5-RESEARCH.md)、[UX5-SUBSCRIPTION](../../ux-v5-workpackets/UX5-SUBSCRIPTION.md)、[UX5-MEMBER](../../ux-v5-workpackets/UX5-MEMBER.md)。

原工作項：`UX5-DELIVERY-W01`、`UX5-DELIVERY-W03`、`UX5-DELIVERY-W04`。

可沿用：[#182](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/182)、[#134](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/134)、[#168](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/168)。

### 實作與接線

1. 保留#182精確簽署/發布/撤權檢查及移除原delivery門檻的成果。
2. 把可共用正式研究的閱讀政策獨立建模；不能再以私人訊號的resolve_signed_audience或模型訂閱binding裁決共同報告閱讀。
3. 合資格會員不同方案及未訂閱該模型，取得同一共用report_version/content hash；私人配置、持倉、會員補充與內部pool原件仍另限本人/授權角色。
4. 個人報告有私密內容時保留私人補充並引用既有共同報告；確有共用需求時，才抽出不含私密資料的內容另行覆核簽署。不得公開私人原件，也不要求每份客製報告複製一份共用版。
5. 本庫交付report access/下載/歷史版/撤回adapter契約；LegendFlow會員UI仍由外部專案處理。

### 完成條件

- 不同核定會員方案、無該model訂閱且無原delivery者可讀共同正式報告。
- 同會員不能讀另一會員配置/持倉/私人補充；不同tenant拒絕。
- 未簽、已撤回、無效閱讀資格、簽章撤銷立即阻擋新取用；私人feed不因共同讀權而擴大。

相關範圍：`apps/api/src/modules/legendflow_delivery/plugin.py`、`apps/api/src/modules/legendflow_delivery/service.py`、`apps/api/src/modules/legendflow_delivery/ports.py`、`tests/modules/legendflow_delivery/test_ux5_report_eligibility.py`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-02。**效果：** 所有適用投資建議可回溯完整報告，同時降低共用研究的重複產製與查核成本。

## ACT-03｜完成原稿直接採用與本人已閱版本簽署

優先序：**P0**。接回：[UX5-RESEARCH](../../ux-v5-workpackets/UX5-RESEARCH.md)、[UX5-DECISION](../../ux-v5-workpackets/UX5-DECISION.md)、[UX5-PEOPLE](../../ux-v5-workpackets/UX5-PEOPLE.md)、[UX5-DELIVERY](../../ux-v5-workpackets/UX5-DELIVERY.md)。

原工作項：`UX5-RESEARCH-W01`、`UX5-RESEARCH-W03`、`UX5-RESEARCH-W04`、`UX5-RESEARCH-W05`。

可沿用：[#128](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/128)、[#130](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/130)。

### 實作與接線

1. 無M07首版時仍可在同一研究工作頁閱讀Pantheon原稿及來源，採用後形成有來源hash的正式待覆核版。
2. 可選下載→自己的LLM→上傳差異；不強制修改、不另做AI編輯首頁。
3. 顯示後端資格/效期/服務範圍；固定本人已閱report/advice/channel/audience bundle與version。
4. 送簽前版本改變先顯示差異並重新確認；有效簽驗成功自動發布，未知查原。

### 完成條件

- 不下載/不上傳也能原稿→實質覆核→簽署→可讀發布。
- 任意非空credential ID不顯示已驗合格；後端資格拒絕仍生效。
- 預覽後更新版本/受眾不可默默替換hash簽署；重試不新增簽章或重發。

相關範圍：`apps/admin/src/features/research`、`apps/admin/src/screens/research.tsx`、`apps/api/src/modules/research`、`apps/api/src/modules/report_signature`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-02、E2E-07。**效果：** 降低分析師處理每個決策的時間，維持簽署責任及每筆建議的研究支撐。

## ACT-04｜網站收件到有效Profile及訂閱承接

優先序：**P0**。接回：[UX5-PROFILE](../../ux-v5-workpackets/UX5-PROFILE.md)、[UX5-MATCH](../../ux-v5-workpackets/UX5-MATCH.md)、[UX5-SUBSCRIPTION](../../ux-v5-workpackets/UX5-SUBSCRIPTION.md)、[UX5-CATALOG](../../ux-v5-workpackets/UX5-CATALOG.md)。

原工作項：`UX5-PROFILE-W01`、`UX5-PROFILE-W02`、`UX5-PROFILE-W03`、`UX5-MATCH-W04`、`UX5-CATALOG-W02`。

可沿用：[#140](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/140)、[#144](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/144)、[#161](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/161)、[#185](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/185)、[#173](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/173)、[#183](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/183)、[#170](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/170)。

### 實作與接線

1. #185待核對領域清單接正式契約/HTTP、我的工作與Customer360；進案就見原問卷/文件來源與版本。
2. 人員對固定Profile版查核，必要覆核後形成有效結果；MATCH及SUBSCRIPTION實際消費同版結論。
3. #183釐清/No Match與重大變更重評接受影響服務清單；#170目錄重大變更的影響跟同一服務結果對上。
4. 更正仍回網站；同步故障回原事件；公司承接、客簽、收款、契約生效及權益各有狀態與回執。

### 完成條件

- 本庫驗證完整性契約、來源版本與收件狀態；完整收件後台才核對，不新增代客上傳。LegendFlow前台必填阻擋須外部provider契約/操作證據驗收，未接通記未驗，不另建會員註冊頁。
- 來源更新使舊待送結論失效；有效結果才能承接適用服務。
- 其他有效契約不受本案拒絕/更正影響；跨登入查原通知不重送。

相關範圍：`apps/api/src/modules/customer_identity_application`、`apps/admin/src/features/customer_identity_application`、`apps/api/src/modules/matching`、`apps/admin/src/features/matching`、`apps/api/src/modules/contracts_entitlements`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-01。**效果：** 讓員工直接處理真正需要核對的案件，避免反覆找資料或訂閱與資格不同步。

## ACT-05｜內部價值評估到核准固定報價與實際轉換

優先序：**P0**。接回：[UX5-PRICING](../../ux-v5-workpackets/UX5-PRICING.md)、[UX5-OPPORTUNITY](../../ux-v5-workpackets/UX5-OPPORTUNITY.md)、[UX5-SUBSCRIPTION](../../ux-v5-workpackets/UX5-SUBSCRIPTION.md)、[UX5-MEMBER](../../ux-v5-workpackets/UX5-MEMBER.md)、[UX5-ATTRIBUTION](../../ux-v5-workpackets/UX5-ATTRIBUTION.md)。

原工作項：`UX5-PRICING-W01`、`UX5-PRICING-W02`、`UX5-PRICING-W03`、`UX5-PRICING-W04`、`UX5-PRICING-W05`、`UX5-ATTRIBUTION-W02`。

可沿用：[#179](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/179)。

### 實作與接線

1. 在既有入口掛載S13.1服務內容/版本/成本/容量，S13.2可信資料及目的下的內部評估，S13.3固定報價/核准/對客條件/接受結果。
2. 會員實際結果帶來源、授權、時點及缺漏；未有資料保持未知，不用投資公司pool或模型績效代替。
3. 原價續約、升級、下期同服務調價各有成立事件；個別固定報價依核定政策/授權帶，未核定只供內部試算。
4. 對外明示實際服務/固定費用並保存接受版本；接受報價交UC04申辦，仍按客簽、公司承接及適用生效條件辦理。內部估值與底價不外傳；拒絕新價維持原約。
5. 成交連quote→effective contract→finance revenue，實際促成及歸屬留事前證據。

### 完成條件

- 接受確切報價版只建立或連結UC04申辦；依客簽、公司承接及適用生效條件形成對應契約/權益。報價過期/拒絕/撤回不直接建立有效服務或獎金；已成立契約另走正式變更/終止及適用退款流程。
- 收費不採會員獲利比例；未知實績不得生成偽獲利數字。
- 員工可從同一案件看提案/核准/客戶結果/轉換來源，無第二套CRM。

相關範圍：`apps/admin/src/screens`、`apps/api/src/modules/subscriptions`、`apps/api/src/modules/crm`、`apps/api/src/modules/member_portfolio`、`api`、`events`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-03。**效果：** 把客戶感受到的投顧價值轉為可同意的固定費收入，並衡量業務實際促成結果。

## ACT-06｜正式支出成本接回收入、獎金與退款同鏈

優先序：**P0**。接回：[UX5-LEDGER](../../ux-v5-workpackets/UX5-LEDGER.md)、[UX5-BONUS](../../ux-v5-workpackets/UX5-BONUS.md)、[UX5-REFUND](../../ux-v5-workpackets/UX5-REFUND.md)、[UX5-SERVICE](../../ux-v5-workpackets/UX5-SERVICE.md)、[UX5-KPI](../../ux-v5-workpackets/UX5-KPI.md)。

原工作項：`UX5-LEDGER-W03`、`UX5-LEDGER-W04`、`UX5-LEDGER-W05`、`UX5-BONUS-W01`、`UX5-BONUS-W04`、`UX5-SERVICE-W05`、`UX5-KPI-W04`。

可沿用：[#165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)。

### 實作與接線

1. 補S15.3請款→憑證/驗收→應付→異人核准→出款/原回執→銀行對帳，並涵蓋預算、資產與押金。
2. 記費用期間/用途/成本動因/分攤版，供正式CostStatement；研究、AI、資料、人工、履約成本可下鑽。
3. 同一財務截止版本對齊收現/預收/未稅已賺取收入、E、退款與佣金追調；沿用#165成本缺值與一致性檢查。
4. 終止生效日獨立退款；重複扣款退還不終止原合法服務；已關帳走有來源調整。

### 完成條件

- 每筆成本分攤合計等於來源額、同來源不重複歸集，缺失成本不補0。
- E可回溯財會確認收入；assignment不直接生獎金。
- 退款事件重播：收入調整、原佣金沖回各只一次，不在E再重扣同筆。
- 同一成熟cohort的報價接受、有效契約、收入、成本及實現貢獻可完整下鑽。

相關範圍：`apps/api/src/modules/finance_control`、`apps/api/src/modules/commissions`、`apps/api/src/modules/analytics`、`apps/admin/src/screens/finance.tsx`、`apps/admin/src/features/finance_control`、`database/proposals`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-03、E2E-04、E2E-05。**效果：** 使提高顧問費、升級與服務投入能以實際收入減成本評估，避免只有營收或工單數。

## ACT-07｜AML申報核心接成受限的正式操作流程

優先序：**P1**。接回：[UX5-AML](../../ux-v5-workpackets/UX5-AML.md)、[UX5-COMPLIANCE](../../ux-v5-workpackets/UX5-COMPLIANCE.md)、[UX5-AUDIT](../../ux-v5-workpackets/UX5-AUDIT.md)。

原工作項：`UX5-AML-W02`、`UX5-AML-W03`、`UX5-AML-W04`、`UX5-AML-W05`。

可沿用：[#159](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/159)、[#171](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/171)、[#178](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/178)。

### 實作與接線

1. #178領域版本核決/原回執/補正鏈接正式HTTP、S17.3、持久化及worker。
2. 是否申報依據、異人核決、受控送件或核准人工送件證明及結果各自留證；申報未知先查原。
3. 正常篩檢不逐戶建人工工作；命中/EDD/矛盾才進受限清單，普通角色只見中性限制。

### 完成條件

- 核決和送件固定同版，補正另版；重試不重複申報。
- 普通業務/客服/搜尋/匯出讀不到受限內容。
- 解除限制需專責有效判定；供應商失聯不可當通過。

相關範圍：`apps/api/src/modules/aml_cft`、`apps/admin/src/features/aml_cft`、`workers/tasks/aml_cft`、`api`、`events`、`database/proposals/M04`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-06、E2E-07。**效果：** 減少正常客戶的人工合規成本，集中處理真正需要專責判斷的例外。

## ACT-08｜跨職務權限的正式契約與消費端對齊

優先序：**P0**。接回：[UX5-PEOPLE](../../ux-v5-workpackets/UX5-PEOPLE.md)、[UX5-COMPLIANCE](../../ux-v5-workpackets/UX5-COMPLIANCE.md)。

原工作項：`UX5-PEOPLE-W01`、`UX5-PEOPLE-W03`、`UX5-PEOPLE-W04`、`UX5-PEOPLE-W05`。

可沿用：[#155](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/155)、[#169](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/169)、[#174](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/174)。

### 實作與接線

1. API steward對齊#174用途/資源/期限與policy_version/access_rules/effective_access，保留已合併API與generator parity。
2. 工作包的全平台角色申請→異人核決→生效→到期撤回必須由實際領域授權檢查消費，不只畫面顯示。
3. 沿用#155/#169離職撤權及原身分恢復，交接不能延後撤權。

### 完成條件

- 新舊正式request/response fixtures均通過canonical schema；不得把作者提案schema成功當現行契約成功。
- 至少涵蓋非研究角色，scope外、過期、撤權session/下載/API都拒絕。
- UI送出的policy version與伺服器核決相同，過期需重讀。

相關範圍：`api/build_contracts.py`、`api/openapi.yaml`、`api/schema-index.json`、`mocks/fixtures.json`、`apps/api/src/modules/people`、`apps/admin/src/features/people`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-06、E2E-07。**效果：** 以可核決的工作範圍支援真實內部職務，避免全員權限或研究專用假通用頁。

## ACT-09｜治理候選接到可結案的正式工作頁與原件

優先序：**P1**。接回：[UX5-OPS](../../ux-v5-workpackets/UX5-OPS.md)、[UX5-AUDIT](../../ux-v5-workpackets/UX5-AUDIT.md)、[UX5-COMPLIANCE](../../ux-v5-workpackets/UX5-COMPLIANCE.md)、[UX5-ATTRIBUTION](../../ux-v5-workpackets/UX5-ATTRIBUTION.md)。

原工作項：`UX5-OPS-W04`、`UX5-OPS-W05`、`UX5-AUDIT-W01`、`UX5-AUDIT-W02`、`UX5-AUDIT-W03`、`UX5-COMPLIANCE-W03`、`UX5-COMPLIANCE-W04`、`UX5-ATTRIBUTION-W05`。

可沿用：[#154](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/154)、[#162](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/162)、[#175](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/175)、[#176](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/176)、[#177](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/177)、[#180](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/180)。

### 實作與接線

1. #175個資請求核心接正式事件/HTTP/畫面與受控資料處置；#177認領核心接正式入口，保留原單與歸屬歷史。
2. #176現行政策版需與正式適用來源一致；#180完整母體/鎖樣接原件、底稿、改善及獨立複查。
3. 補資安事件及供應商變更/退出模式；#154/#162合成SQLite恢復成果沿用，擴充正式DB/物件/事件同時點復原。

### 完成條件

- 沒有原件/適用版/必要後續工作不能用通用成功按鈕結案。
- 缺失由責任人改善、獨立稽核複驗；歷史版本及期限保留。
- 復原後核對金額/資格/回執/事件control totals，重播不重出款/簽署/交付。

相關範圍：`apps/api/src/modules/recovery`、`apps/api/src/modules/audit`、`apps/api/src/modules/compliance`、`apps/api/src/modules/ownership_pool`、`apps/admin/src/features`、`api`、`events`、`database/proposals`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-06、E2E-07。**效果：** 讓法遵、個資與事故工作有實際處置結果及成本，降低後續查核與恢復時間。

## ACT-10｜本平台正式持久化與內部權威資料連接

優先序：**P0**。接回：[UX5-OPS](../../ux-v5-workpackets/UX5-OPS.md)、[UX5-LEDGER](../../ux-v5-workpackets/UX5-LEDGER.md)、[UX5-BONUS](../../ux-v5-workpackets/UX5-BONUS.md)、[UX5-REFUND](../../ux-v5-workpackets/UX5-REFUND.md)、[UX5-AML](../../ux-v5-workpackets/UX5-AML.md)、[UX5-RESEARCH](../../ux-v5-workpackets/UX5-RESEARCH.md)、[UX5-DELIVERY](../../ux-v5-workpackets/UX5-DELIVERY.md)、[UX5-UAT](../../ux-v5-workpackets/UX5-UAT.md)。

原工作項：`UX5-OPS-W02`、`UX5-OPS-W03`、`UX5-OPS-W05`、`UX5-LEDGER-W05`、`UX5-BONUS-W01`、`UX5-AML-W04`、`UX5-DELIVERY-W03`、`UX5-UAT-W05`。

可沿用：[#154](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/154)、[#162](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/162)。

### 實作與接線

1. 按14個模組owner及既有平台/data steward分工，把application path接正式repository/transaction與audit/outbox/inbox。
2. 內部M01/M02/M05/M07/M08/M14權威查詢不再依SyntheticWorld才能串聯；保留fake作測試替身。
3. CRM/People/Decision已有局部SQLite能力保留為演練證據；正式PostgreSQL/RLS及跨程序交易另驗。
4. 供應商未提供的Pantheon/LegendFlow/銀行/訊息/AML等ports標NOT_CONNECTED，完成本庫adapter contract/sandbox準備，不能去改外部repo。

### 完成條件

- 用正式schema及production repository路徑執行本平台合成外部provider E2E；服務重啟後原命令/回執/帳務仍一致。
- 併發CAS、冪等、tenant隔離、outbox原子性、消費重播實測。
- 明確分開本平台內部未實作、外部未接通及公司政策未核定；不把fake guard關掉以通過production啟動。

相關範圍：`apps/api/src/modules/*/plugin.py`、`apps/api/src/modules/*/repository.py`、`apps/api/src/longhao_platform`、`workers/tasks`、`database/proposals`、`database/migrations`、`api/adapter-ports.yaml`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-01、E2E-02、E2E-03、E2E-05、E2E-06、E2E-07。**效果：** 把現在可展示/可測的領域邏輯變成可長期保存與恢復的營運系統。

## ACT-11｜接回候選CI並擴充真正業務寫入E2E

優先序：**P0**。接回：[UX5-UAT-PREP](../../ux-v5-workpackets/UX5-UAT-PREP.md)、[UX5-UAT](../../ux-v5-workpackets/UX5-UAT.md)。

原工作項：`UX5-UAT-PREP-W01`、`UX5-UAT-PREP-W02`、`UX5-UAT-PREP-W03`、`UX5-UAT-PREP-W04`、`UX5-UAT-PREP-W05`、`UX5-UAT-W01`、`UX5-UAT-W02`、`UX5-UAT-W03`。

可沿用：[#149](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/149)、[#181](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/181)。

### 實作與接線

1. #181經同候選獨審接入；保留59runner測試、822Node/DOM、17個M01不再silent skip以及刻意失敗負例。
2. 由各domain owner提供89子流程/199例外/60模式的實際route、actor、正常/退回/恢復與業務記錄斷言；PREP協調框架不包辦所有業務。
3. 目前probe禁止非GET/HEAD，新增隔離合成環境中的寫入業務測試，不能以讀取清單取代簽章、報價、退款。
4. 7條跨部門鏈在同run/tenant/版本跑完；product_sha/tool_sha/candidate/CI checkout/merge/acceptance分欄。

### 完成條件

- 每個PASS有實測testID、原件讀回、授權及副作用/帳務斷言。
- 355設計索引中的1個probe只屬PARTIAL，不換算產品完成率；skip/unknown/blocked不能算pass。
- 同一merge SHA的三寬/必要Windows Edge、資料持久化/重啟/外部sandbox分別收證。

相關範圍：`.github/workflows/ci.yml`、`tests/e2e/ux5_uat`、`apps/admin/tests`、`project/ux-v5-evidence`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-01、E2E-02、E2E-03、E2E-04、E2E-05、E2E-06、E2E-07。**效果：** 讓supervisor依可重現業務結果收工，而不依PR數、綠燈或截圖判定完成。

## ACT-12｜現場任務與已承接PR收斂，避免重做

優先序：**P1**。接回：[UX5-MEMBER](../../ux-v5-workpackets/UX5-MEMBER.md)、[UX5-KPI](../../ux-v5-workpackets/UX5-KPI.md)、[UX5-MATCH](../../ux-v5-workpackets/UX5-MATCH.md)、[UX5-UAT](../../ux-v5-workpackets/UX5-UAT.md)。

原工作項：`UX5-UAT-W01`、`UX5-UAT-W04`、`UX5-UAT-W05`。

可沿用：[#131](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/131)、[#163](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/163)、[#148](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/148)、[#165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)、[#160](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/160)、[#173](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/173)、[#132](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/132)。

### 實作與接線

1. 讀當前live/archive、owner/reviewer/candidate/active release；將本盤點附回原W，不重新匯入24張卡。
2. 重新核對#131→#163、#148→#165、#160→#173的最新head及差異；無新工作才按現有流程標superseded/關舊PR，保留歷史。
3. 12/15 NOT_IMPORTED保留歷史，今天現場未觀察記NOT_OBSERVED；不能據此斷言沒派工，也不能從PR數推現在幾個worker活著。
4. dev/main的98 ahead/5 behind是分支歷史，main獨有4份舊UX4文件及1個舊release commit；保留有效文件並避免舊UX4覆蓋v5，發布由原human promotion流程處理。

### 完成條件

- 不覆寫活躍卡、既有角色、候選及驗收；已合併局部對應W可沿用、父任務剩餘範圍仍完整。
- 三組承接證據包括old→new candidate祖先、candidate/merge改動檔相等、merge可從dev到達；不用old→dev祖先單一檢查。
- 最終UAT仍需原22功能/基礎+PREP，不能因development dependency或module loaded而宣告done。

相關範圍：`既有supervisor live/archive讀取與原任務流程；本文件不直接寫runtime`。共用路由/API/events/schema/CI由既有steward協調；範圍不是互斥鎖。

E2E：E2E-07。**效果：** 把資源用在尚未完成的營運流程，減少重複PR與過期finding造成的返工。

## 每次交付的最小證據

- 原W與實際變更路徑；base/head、受影響契約與共用面。
- 可操作的正常/例外/退回/恢復；正式入口及原命令/版本/結果讀回。
- 實際執行命令、退出碼、testID、provider/persistence模式及未驗內容。
- 同候選獨審與CI；合併SHA另記；最終同SHA operational acceptance與完整報告。
- 新發現先回原任務及既有退修流程，不複製另一個功能首頁、資料庫或任務卡。
