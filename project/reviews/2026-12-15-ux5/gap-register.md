# 現況缺口與修正責任

這18項是跨任務的優先缺口索引；完整23個原任務核讀另有55項分類發現，見 ui-code-review.json。OBSERVED是核讀到的具體差異，VERIFICATION／INTEGRATION表示尚缺驗收證據，FORMAL_READINESS不等於產品功能未寫。

| 缺口 | 優先序／分類 | 發現與影響 | 負責任務 | 完成條件 |
|---|---|---|---|---|
| UXG-01 | P0 / DESIGN_TRANSCRIPTION_GAP | PR123升級例外在PR121匯出遺漏：UC-11-C 只有費用潛力、無新增服務需求；原199例外在匯出剩198。 | UX5-OPPORTUNITY、UX5-PRICING | S04結束、原約不變、沒有新報價；另外合格事件才建獨立報價。 |
| UXG-02 | P0 / OBSERVED_GAP | 客戶核對父流程仍缺命令與權威回執：PR127自列缺待核對佇列、逐題原件、核對結論、跨session更正、原通知GET及技術子工作。 | UX5-PROFILE | 完成核對真正產生版本化結論；更正查原通知；跨登入不重送；技術問題不對客索檔。 |
| UXG-03 | P0 / OBSERVED_UI_GAP | 畫面資格與已閱版本意思確認不完整：SignScreen以credentialId非空顯示qualified；送出時重新GET最新hash/ETag。後端仍有資格與權限控制。 | UX5-RESEARCH、UX5-PEOPLE | 輸入任意ID不能顯示已驗有效；預覽後改版阻擋送出；有效本人簽驗後自動發布。 |
| UXG-04 | P0 / OBSERVED_GAP | 原稿直接採用的首版正常入口缺失：ResearchWorkbench無M07版本時顯UploadForm；ReviewForm依賴已有版本，另一路ReportVersions只處理既有版。 | UX5-RESEARCH | 未下載未上傳也能檢閱原稿→簽署；具體內容/來源可追溯且沒有跳過人員確認。 |
| UXG-05 | P1 / PARTIAL_DELIVERY | 匹配未知／412恢復只是局部PR：PR129只修改MatchingScreen與專屬回歸；未涵蓋所有UC03及桌面E2E。 | UX5-MATCH | 查原筆不新增POST；未變的GET不能推定未執行；舊判斷不能自套新版。 |
| UXG-06 | P0 / OBSERVED_GAP | 共用研究資格被個別delivery綁住：request_member_report_access以未過期delivery判斷可讀；feed由delivery建立。 | UX5-DELIVERY | 兩級合資格會員都能取同版共用報告，未收到特定訊號亦可；私人持倉及內部pool原件不可看。 |
| UXG-07 | P0 / OBSERVED_GAP | 內部價值到固定報價三模式尚未形成：S13.1/.2/.3只在導航metadata；既有固定方案推薦/Checkout不足以代替方案核定、內部評估、報價接受鏈。 | UX5-PRICING、UX5-MEMBER、UX5-KPI | 原需求→核准固定報價版→客戶同意→契約生效→收入成本；拒絕留原約且進完整cohort。 |
| UXG-08 | P0 / OBSERVED_BUSINESS_DEFECT | 年度回顧仍被建為續約商機：S06在source_policy為renewal；ux_sources對eligible呼叫_assign建立Opportunity；舊測試亦期待與S05商機去重。 | UX5-OPPORTUNITY、UX5-SERVICE、UX5-ATTRIBUTION | 僅回顧到期不建Opportunity、不給轉換或獎金；新需求另有來源才建一筆。 |
| UXG-09 | P0 / OBSERVED_DATA_AND_UI_GAP | 支出／成本來源不足以支撐效益核算：S15.3未有完整應付請購驗收出款；analytics正式CostStatement供應端未接，預設缺值。 | UX5-LEDGER、UX5-SERVICE、UX5-KPI | 同費用只入一次；分攤和等於來源額；缺來源不補0；實現貢獻可回溯帳務。 |
| UXG-10 | P0 / INTEGRATION_EVIDENCE_GAP | 完整成熟名單與財會沖回鏈未同輪驗完：已有三服務合成對帳；未提供全v5成熟cohort／完整成本及固定報價同鏈驗收。 | UX5-KPI、UX5-LEDGER、UX5-BONUS、UX5-REFUND、UX5-ATTRIBUTION | 終止日期獨立退款日期；重複扣款不終止服務；收入調整和佣金沖回各自一次，分母不挑成功。 |
| UXG-11 | P1 / VERIFICATION_GAP | 畫面標籤與流程完整性尚未逐條證實：60個frame及89流程的任務分派不是實作證據；部分mounted畫面仍要求輸入ID或僅摘要。 | UX5-FOUNDATION、UX5-UAT | 每flow有唯一owner、每模式有正式入口；所有原稿條件有實測或明確缺口。 |
| UXG-12 | P0 / OBSERVED_TEST_GATE_GAP | 主CI未跑全產品瀏覽器與NodeUI：ci.yml跑Python/DB/build；歷史audit-browser釘舊SHA；test:workbench只是局部Chrome1280/1440。 | UX5-UAT-PREP、UX5-UAT、UX5-FOUNDATION | 候選實際checkout及merge後SHA明確；60模式/89流程/7鏈驗收不拿舊截圖或fixture充全通過。 |
| UXG-13 | P0 / RECOVERY_AND_PERSISTENCE_GAP | 部分恢復只在App記憶體或缺權威原筆查詢：PR127無通知GET；PR128明列不保整頁重整與跨程序回執；既有PG assertions非完整應用重啟。 | UX5-PROFILE、UX5-MATCH、UX5-RESEARCH、UX5-OPS、UX5-REFUND | 恢復前後原物件、鍵、版本及副作用數一致；撤權後讀取仍拒絕；應用重啟後仍能查原筆。 |
| UXG-14 | P1 / FORMAL_READINESS_SEPARATE | 政策核定與真供應商證據須獨立保留：目前合成provider與draft參數不構成真對接、公司核定或上線批准。 | UX5-AML、UX5-COMPLIANCE、UX5-OPS、UX5-AUDIT | 每結果明標fake/real、policy版本、persistence模式；缺證據標NOT_CONNECTED/TBD，不能標上線。 |
| UXG-15 | P0 / OBSERVED_DISPATCH_GAP | 現有seed不讀UX5且會漏驗收門檻：seed固定config/project-tasks；manifest沒有task_class；assign非create-only；runtime被gitignore不可見。 | UX5-UAT-PREP、UX5-UAT | 24payload經實際parser離線驗證；active卡保持SHA/owner/門檻；未匯入不能聲稱workers已開工。 |
| UXG-16 | P1 / OBSERVED_UI_GAP | AML申報決策／提交／回執模式未完整：AmlWorkbench主要是investigation/EDD/escalate及決定；filing reference歷史標籤非S17.3操作。 | UX5-AML | 不能重複申報；非專責角色查不到申報內容；限制與解除的實際範圍可核對。 |
| UXG-17 | P1 / OBSERVED_UI_GAP | 系統治理仍不只三類recovery：RecoveryWorkbench只signature/delivery/refund；資安、個資請求、供應商退出、備份復原無相應工作模式。 | UX5-OPS | 四治理流程正常／退回／恢復可操作；不以通用成功按鈕結案；具範圍核准及實際證據。 |
| UXG-18 | P1 / OBSERVED_UI_SCOPE_GAP | 存取管理仍偏分析師簽署用途：PeopleWorkbench grant/delegate硬綁analyst_signer/analyst_report/research_confidential。 | UX5-PEOPLE | 非研究角色的必要授權流程可操作；離職即撤權不等交接，API/下載/舊session一起失效。 |

## 原始程式依據

- **UXG-01**：[docs/ux-v5/text/UC_11.txt](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/docs/ux-v5/text/UC_11.txt)。修正：先補回需求，不許把升級失敗自動轉調價；只有另有合格下期事件／用途／聯絡依據才進S13.2。
- **UXG-02**：[tests/modules/customer_identity_application/traceability.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/eb4062f9aeca304e01199a277afc9aab3661203e/tests/modules/customer_identity_application/traceability.md)。修正：接回PR127逐步差異，補正式讀寫與工作流，不能再只補前端提示。
- **UXG-03**：[apps/admin/src/screens/research.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/research.tsx)。修正：讀權威資格，凍結本人已閱bundle；新版必比較再確認，掛載簽署證據模式。
- **UXG-04**：[apps/admin/src/features/research/ResearchWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/research/ResearchWorkbench.tsx)。修正：新增採原稿形成正式審閱版本的路徑；外部編修保留為選項。
- **UXG-05**：[apps/admin/src/features/matching/MatchingScreen.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/matching/MatchingScreen.tsx)。修正：先接回既有候選，補重評受影響服務與跨session原請求證據。
- **UXG-06**：[apps/api/src/modules/legendflow_delivery/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/legendflow_delivery/service.py)。修正：建立獨立共用研究可讀資格與adapter，私密建議及來源原件另隔離；不做會員閱讀前台。
- **UXG-07**：[apps/admin/src/shell/workbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/shell/workbench.tsx)。修正：補方案版本容量、可信實績用途與成本、固定報價核定／對客預覽／接受拒絕／契約交接；實績缺值保持未知。
- **UXG-08**：[apps/api/src/modules/crm/source_policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/crm/source_policy.py)。修正：年度回顧先建UC14履約，另有商業事件才轉商機；同步修正舊測試期待及KPI分母。
- **UXG-09**：[apps/api/src/modules/analytics/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/analytics/README.md)。修正：補憑證、期間、用途、驗收、異人核決、對帳、成本動因／分攤；預算、資產及保證金走原稿範圍。
- **UXG-10**：[qa/ux4-uat.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/ux4-uat.md)。修正：建立同一run同tenant的成熟名單，含未聯絡、拒絕、失敗、退款；比對E、貢獻及追調。
- **UXG-11**：[apps/admin/src/screens/index.ts](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/index.ts)。修正：各任務填逐步差異表與真實route/mode，逐CTA／欄位／狀態驗；不從v4檔名推未做。
- **UXG-12**：[.github/workflows/ci.yml](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/.github/workflows/ci.yml)。修正：先建新v5runner、同輪fixtures、CI及Windows入口，保留歷史證據。
- **UXG-13**：[apps/admin/src/features/research/ResearchForms.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/research/ResearchForms.tsx)。修正：補原請求authority、持久化、session/restart/並行與重播驗收；未知不自動重送。
- **UXG-14**：[docs/18-decision-register.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/docs/18-decision-register.md)。修正：本庫契約/adapter/fake先做完；真provider和公司決策另列具體阻塞，不停所有工程。
- **UXG-15**：[tools/development-orchestrator/config/seed_tasks.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tools/development-orchestrator/config/seed_tasks.py)。修正：本次補native argv/env、24packets、task_class、required_acceptance與接回手冊；先核live/archive再新增。
- **UXG-16**：[apps/admin/src/features/aml_cft/AmlWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/AmlWorkbench.tsx)。修正：補是否申報的依據、核決、受控提交或人工申報證據、原回執及未知恢復。
- **UXG-17**：[apps/admin/src/features/recovery/RecoveryWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/recovery/RecoveryWorkbench.tsx)。修正：按UC21-D/E/F/G補分模式及受控處置、通知、保存、還原對帳，與業務原案連結。
- **UXG-18**：[apps/admin/src/features/people/PeopleWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/people/PeopleWorkbench.tsx)。修正：補S21.1全平台角色／資源／目的／期限及異人核決、實際授撤權查證。
