# 從 PR #123 出發的開發進度評估

## 評估結論

目前平台已具備可重用的十四模組後端、內部工作台、角色／版本／冪等控制，以及大量正式API與領域測試。UX v5目前進入「沿用UX4補足操作閉環」的階段。重要的商業、財會與合規工作仍有確定缺口；尚無同一產品SHA完整跑完89條子流程、60種畫面與7條端到端鏈的驗收證據，因此不提供沒有可信分母的整體完成百分比。

本次程式固定核讀 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另逐份核對 #127/#128/#129 增量至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`，#130按其候選盤點。精確截止狀態見 evidence-snapshot.json 與 README。這種分法避免把不同候選／不同測試環境拼成「最新dev全部通過」。

## 1. PR #123 在本次評估中的角色

[#123](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/123) 保存原始Full Spec、21UC、結構化資料與流程圖；固定候選 `e6860703a5c3fa1743d0031928b95c8d03653df6`，它是設計來源，沒有產品實作。[#121](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/121) 已將另一份Claude Design匯出及23任務合併到dev；[#122](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/122) 已完成共用框架。不能把原稿歸檔、任務清單或frame標籤當作已做好產品頁面。

原稿包含89條具名子流程、199段例外／恢復、60種畫面模式、460欄位、204個動作與7條跨部門總覽。本次全部重新映射到task及驗收案例。原稿與匯出的差異已另寫 design-reconciliation.md：恢復UC11C一個實質遺漏，保留次要CTA的完整後置條件，歷史匯出本身不改寫。

## 2. 已能確認的開發成果

- 原十四模組不是空殼：存在正式handler、領域服務、mock/provider ports、管理頁及module/QA測試。v5不重做已合格的部分；每個packet先要求逐步差異表，列出可重用assertion。
- #122合併13項工作導覽、角色工作清單與11種共用狀態；這是實際框架進展，但S13等frame被放進導航不等於已實作其工作模式。
- #127合併客戶收件／版本比較／同頁待查修正；其traceability明列核對結論、收件佇列、跨工作階段更正與原通知GET等仍未做。
- #128合併研究外部編修的基底保存、差異比較及原請求回執；範圍是UC06B局部，未涵蓋原稿直接採用、完整UC07及Windows操作驗收。
- #129匹配局部修正在盤點期間已合併；#130決策局部候選仍開啟。均須接回父卡剩餘工作，不以標題含UX5就關卡。
- #124保存既有Windows焦點取證工具，#125提供具證據的開發依賴機制；前者不是全v5瀏覽器通過，後者不是現場Supervisor必然已更新。

## 3. 仍需優先完成的商業與合規閉環

### 3.1 客戶進來後，後台必須真正完成核對

網站完成必填檢查後，後台要把收到的具體版本轉成可供適合度／承接引用的正式核對結論。現有PR127補了不少讀取及保守提示，但缺核對命令、原答案、技術子工作、通知權威回執。這些不能用「完成」按鈕直接切前端狀態解決。責任是UX5-PROFILE，契約consumer是MATCH/SUBSCRIPTION；網站會員區仍由LegendFlow處理。

### 3.2 研究中央來源必須走得通「原稿採用→本人責任→自動發布」

目前研究工作頁首版仍偏向UploadForm，缺明確的原稿不改採用路徑；PR128只修可選編修。簽署畫面另以輸入credential ID作資格提示，且確認時取最新hash送出，應改成權威資格及本人已閱版的明確確認。後端仍有資格/授權檢查，這裡的結論是UI責任與版本呈現不完整，不是宣稱可繞過後端。來源：[apps/admin/src/features/research/ResearchWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/research/ResearchWorkbench.tsx)、[apps/admin/src/screens/research.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/research.tsx)。

共通正式研究目前仍受個別delivery可讀門檻綁定。要把共用研究取用與私人建議受眾分開，讓合資格會員都能讀共通完整報告；私人配置、持倉與投資公司pool來源保留正確隔離。報告可讀才交付，會員看全文走LegendFlow連結。本庫完成authority/adapter，不重建會員前台。來源：[apps/api/src/modules/legendflow_delivery/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/legendflow_delivery/service.py)。

### 3.3 業務成效要從需求到收入，不能把履約當成交

目前S06年度回顧依來源規則會建立renewal Opportunity；舊測試甚至把它與S05續約當同目標商機去重。這與原稿的履約分流不同，需一起改邏輯及測試。服務到期回顧先進UC14；另有真新增需求、合格續約或報價事件，才建可考核商機。來源：[apps/api/src/modules/crm/source_policy.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/crm/source_policy.py)、[apps/api/src/modules/crm/ux_sources.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/crm/ux_sources.py)、[qa/test_ux_v4_crm.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_crm.py)。

S13方案核定、內部價值評估與固定報價三種模式尚未完整掛載；既有固定方案推薦與Checkout不能替代。實作需串實際需求、可信且用途合適的客戶實績、服務成本、核定固定價格、客戶接受／拒絕、契約與未稅認列，最後才衡量升級率與貢獻。未聯絡、拒絕、失敗、原價留存及退款保留在成熟cohort，認領不等於促成或獎金。來源：[apps/admin/src/shell/workbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/shell/workbench.tsx)、[apps/admin/src/features/crm/SourceCasePanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/crm/SourceCasePanel.tsx)。

### 3.4 財會還要涵蓋真正的支出與成本

現有收款對帳、收入、退款與獎金有實作可重用；但應付支出的請購／憑證／驗收／核准／出款／銀行回執，以及預算、資產、保證金、成本歸集與分攤，不應由退款功能冒充完成。analytics已明列CostStatement正式提供端不足，缺值不估金額。UX5-LEDGER須提供可追來源；KPI才能判斷多收的顧問費是否帶來實現貢獻，而非只顯示收款。來源：[apps/admin/src/screens/finance.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/finance.tsx)、[apps/api/src/modules/analytics/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/analytics/README.md)。

### 3.5 AML、人員與系統治理需補可操作的模式

AML有受限調查/EDD/核決，但S17.3申報判斷、受控提交／人工申報證據與原回執恢復未完整呈現。存取UI目前偏分析師簽署用途，需補全平台角色／資源／目的／期限及實際生效。OPS目前主要是簽署、交付、退款恢復，尚不能覆蓋資安事件、個資請求、供應商退出及備份復原。這些都已列入原對應packet，沒有新增一套重複工作台。來源：[apps/admin/src/features/aml_cft/AmlWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/AmlWorkbench.tsx)、[apps/admin/src/features/people/PeopleWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/people/PeopleWorkbench.tsx)、[apps/admin/src/features/recovery/RecoveryWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/recovery/RecoveryWorkbench.tsx)。

## 4. 測試證據應如何評價

PR125 CI實際執行1,019次pytest頂層案例，PR128為1,022次，另有77subtests與PostgreSQL64項assertions；這是可重用工程基礎，不能說沒有測試。但主CI未執行Node UI與完整產品瀏覽器流程；歷史Chrome三案只限舊audit目標。現有共用workbench測試涵蓋Chrome1280/1440局部，不能推成Windows Edge、1600或全60模式。詳細run URL、真正checkout SHA與限制在 ci-evidence.json／e2e-acceptance-plan.md。

本次沒有重跑產品測試；只核讀程式、PR與實際CI logs，另驗本次文件與派工資料。新增ledger的NOT_RUN_AT_ACCEPTANCE_SHA指尚未附完整v5受驗版本結果，並非否認現有API測試或宣稱所有產品未做。

## 5. 交付與排程決策

原23項保留，加一項可立即準備的UX5-UAT-PREP，合計24項。117個W工作項目只屬各task內的切分，不另外產生117張重複卡。89條flow都有唯一實作owner，60畫面也有唯一owner；UAT引用全範圍做整合，不搶領域責任。

PREP沒有前置完成依賴，先準備同輪fixtures、瀏覽器runner、CI與證據validator；其他領域依既定契約與替身平行補差異。UAT最終仍需原22功能／框架任務與PREP全部完成。共享20個path scope由steward協調，特別是CRM兩張、SUBSCRIPTION/PRICING、財會三張與研究發布鏈，不能每worker各改整個共享檔。

現有seed不讀v5清單；本次提供原生CLI的argv/env參數包，並用現有parser離線驗證。實際接回前先讀live和archive，保持active/review/acceptance卡與既有候選。runtime不可見，因此此次狀態是NOT_IMPORTED/NOT_OBSERVED，不假裝已經啟動supervisor或worker。

## 6. 驗收完成的判斷

每張task需有實際入口、操作與後置條件證據，正常流程及原稿每個例外的阻擋、責任人退回、恢復及終態都對得上原件。候選、review、CI實際checkout、merge與operational acceptance各自記完整SHA。完整範圍中有FAIL／BLOCKED／未跑，不能靠已有報告URL結案。

本平台合成provider E2E、持久化復原、真外部provider對接、公司政策核定及正式上線是不同證據面。本庫可持續完成程式與合成測試；未核定的顧問費、成本分攤、適合度、簽署方法、獎金、AML及期限不能替公司定案，也不因此停止所有工程。真對接只列本庫契約與adapter缺口，不修改外部專案。
