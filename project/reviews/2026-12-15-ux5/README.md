# 龍好 UX v5｜目前開發評估與 Supervisor 執行入口

> **最新狀態提醒（2026-12-16）：** 本文件保留 12/15 固定 SHA 的歷史盤點，不代表目前 dev 最新狀態。請先看 [2026-12-16 最新進度與方向驗證](../2026-12-16-ux5/README.md)，再依本文件的原始任務包及 Supervisor 手冊接回工作；不得沿用 12/15 的 PR／SHA 狀態作最新判斷。

評估日期：2026-12-15（Asia/Taipei）。從PR #123原稿重新盤點，目前程式已有可重用基礎，仍有明確的業務／財會／合規操作缺口；尚無同一產品版本完整通過89條流程及7條跨部門鏈的證據。

本次交付：**24份任務包、117個具體工作項目、89條子流程、199個例外／恢復案例群、60畫面模式、460欄位與204個動作契約**。原23項任務保留，新增1項E2E準備；沒有開發產品程式、匯入現場task board或啟動worker。

## 先看這四份

1. [目前開發評估](development-assessment.md)：目前做到了哪裡、哪些已合併只屬部分交付、缺哪些工作及其商業影響。
2. [缺口清單](gap-register.md)：18項跨任務優先缺口；[完整UI程式核讀](ui-code-review.md)另列23任務的55項分類發現。
3. [Supervisor／Auto Worker執行手冊](supervisor-runbook.md)：核對live卡、保留既有DEV工作、精確匯入參數、相依與同SHA驗收。
4. [E2E驗收計畫](e2e-acceptance-plan.md)：7條跨部門鏈、同輪測資、具體操作、反例、退回／恢復與帳務副作用核對。

## 固定來源與當前進度

| 項目 | 精確版本／狀態 | 判讀 |
|---|---|---|
| PR #123原始設計 | `e6860703a5c3fa1743d0031928b95c8d03653df6`，歸檔PR仍開啟 | 起點是完整原稿，非產品完成證據 |
| 全面核讀程式基線 | `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a` | PR121剛合併的dev，含既有UX4及Foundation |
| 另外核對的已合併增量 | #127→#128→#129，dev `e30995121f12a34a587e9f1f2928d035939f2f3d` | 客戶核對、研究編修與匹配的局部交付，父任務仍有缺口 |
| 候選觀察 | #130 DECISION | 按各自精確head判讀，最後狀態見snapshot |
| Runtime | NOT_OBSERVED／NOT_IMPORTED | 沒有以GitHub PR推定現場worker或任務done |

交付前另出現會員恢復候選 #131，接回方式及待核語義見 [交付前增量](post-cutoff-update.md)。

詳細時間、PR head／merge、CI與最後刷新：[evidence-snapshot.json](evidence-snapshot.json)。動態開發會繼續前進；接回時Supervisor按手冊讀最新head，將後續差異加到原task，不改寫這次固定證據。

## 任務清單與實作優先順序

唯一版本化清單：[project/ux-v5-tasks.json](../../ux-v5-tasks.json)。已支援的原生參數：[dispatch-payloads.json](dispatch-payloads.json)。此參數包須由Supervisor逐張確認缺席後呼叫既有CLI，不是可直接覆寫live board的檔案。

| 任務 | 範圍 | 優先序 | 工作項目 | 本次評估 |
|---|---|---|---|---|
| [UX5-FOUNDATION](../../ux-v5-workpackets/UX5-FOUNDATION.md) | 共用外框、13 項主導覽、我的工作與 11 種共用狀態 | P1 | 4 | 共用框架 PR #122 已合併；尚不能由此推定 60 個業務模式全部接妥或同版瀏覽器驗收完成。 |
| [UX5-PROFILE](../../ux-v5-workpackets/UX5-PROFILE.md) | 網站資料核對、更正與客戶 360 | P0 | 5 | PR #127 已合併，完成收件摘要、版本比較及同頁待查控制；PR 自列的核對結論、收件佇列、原通知回執與跨工作階段流程仍由本任務承接。 |
| [UX5-CATALOG](../../ux-v5-workpackets/UX5-CATALOG.md) | 模型目錄來源核對與上架審查 | P1 | 4 | 已有 UX4 Catalog 工作台、來源查核及上架邏輯；須完成 v5 三條流程的逐步差異與操作證據。 |
| [UX5-MATCH](../../ux-v5-workpackets/UX5-MATCH.md) | 適合度匹配、釐清與重大變動重評 | P1 | 5 | 已有適合度匹配與 No Match；PR #129 的回應遺失及版本衝突局部修正已於本次盤點期間合併，完整 UC03 與桌面驗收仍保留。 |
| [UX5-SUBSCRIPTION](../../ux-v5-workpackets/UX5-SUBSCRIPTION.md) | 申辦條件總覽、公司承接與契約變更 | P0 | 5 | 已有 M02 與 subscriptions 的固定方案、承接及權益邏輯；v5 六種事實的分欄、並行契約與恢復仍需逐條驗收。 |
| [UX5-DECISION](../../ux-v5-workpackets/UX5-DECISION.md) | 決策收件、來源衝突與修復 | P1 | 4 | 已有決策收件與研究關聯；PR #130 是 UC-05-B/C 的局部來源衝突修正，觀察時未合併。 |
| [UX5-RESEARCH](../../ux-v5-workpackets/UX5-RESEARCH.md) | 研究檢視、外部編修差異與簽署 | P0 | 6 | PR #128 已合併 UC-06-B 上傳／比較／恢復部分；原稿直接採用、確切版意思確認、UC-07 及完整瀏覽器驗收保留。 |
| [UX5-DELIVERY](../../ux-v5-workpackets/UX5-DELIVERY.md) | 逐會員交付工作台與更正撤回 | P0 | 4 | 已有發布、逐人交付與回執；共用研究的存取條件須與個別建議交付分離，並完成更正／撤回及歷史深連結驗收。 |
| [UX5-MEMBER](../../ux-v5-workpackets/UX5-MEMBER.md) | 會員專屬組合、授權與執行結果 | P1 | 5 | 專屬會員資料、決策、交付已有 UX4 與同一合成世界測試；不代表 v5 私人授權、實際損益與使用者流程全部完成。 |
| [UX5-OPPORTUNITY](../../ux-v5-workpackets/UX5-OPPORTUNITY.md) | 業務機會來源、聯絡結果與入選規則 | P0 | 5 | 已有 S01–S07 規則／來源／分派；S06 現仍映成 renewal Opportunity。PR123 升級例外有一段未被 PR121 文字匯出保留，需恢復。 |
| [UX5-ATTRIBUTION](../../ux-v5-workpackets/UX5-ATTRIBUTION.md) | 分派、成交歸屬、來源績效與公司名單 | P1 | 5 | 已有來源 cohort、活動證據、轉換歸因及公司 Pool；須用成熟名單與多契約時間線驗 v5 六條流程。 |
| [UX5-PRICING](../../ux-v5-workpackets/UX5-PRICING.md) | 服務方案容量、內部價值評估與固定報價 | P0 | 5 | 已有固定訂閱方案及申辦價格；沒有足以證明 S13.1–S13.3 內部價值／固定報價完整閉環的實作證據，需具體補齊。 |
| [UX5-SERVICE](../../ux-v5-workpackets/UX5-SERVICE.md) | 履約日程、同案服務客服與結案成本 | P1 | 5 | 已有顧問履約與客服同案脈絡；需補來源分流、交接與成本品質證據，不能以填表量考核。 |
| [UX5-LEDGER](../../ux-v5-workpackets/UX5-LEDGER.md) | 收款對帳、收入認列、支出應付與月結 | P0 | 5 | 已有收款對帳、認列及控制例外；正式成本來源／應付／支出／月結與 KPI 的完整輸入仍有缺口。 |
| [UX5-BONUS](../../ux-v5-workpackets/UX5-BONUS.md) | 獎金結算追調與政策試算核定 | P1 | 5 | 已有獎金策略試算、明細、調整與付款元件；需接最新已認列收入、轉換歸因及退款追調的同鏈證據。 |
| [UX5-REFUND](../../ux-v5-workpackets/UX5-REFUND.md) | 終止退費、退款外部結果與拒付 | P0 | 5 | 已有退款核決與原筆查詢；需驗指定契約終止、退款、拒付與收入／佣金追調各自時間線。 |
| [UX5-AML](../../ux-v5-workpackets/UX5-AML.md) | AML 例外比對、EDD 與受限申報 | P1 | 5 | 已有受限 AML 案件、調查、EDD 與隔離控制；S17.3申報決策／提交／原回執工作模式仍缺，四條流程需完整驗收。 |
| [UX5-COMPLIANCE](../../ux-v5-workpackets/UX5-COMPLIANCE.md) | 素材審查、實際使用證據與制度改版 | P1 | 4 | 已有素材／政策版治理及測試；需把 v5 各版本的實際使用證據、退回與受影響內容拉回同案。 |
| [UX5-PEOPLE](../../ux-v5-workpackets/UX5-PEOPLE.md) | 人員資格、訓練、利益衝突與存取權限 | P0 | 5 | 已有資格、訓練、個人交易、存取元件；須證明真正限制分析師責任及離職交接，不只是人事表單。 |
| [UX5-AUDIT](../../ux-v5-workpackets/UX5-AUDIT.md) | 稽核計畫抽樣、查核底稿與缺失改善 | P1 | 5 | 稽核是少數有歷史 Chrome 瀏覽器證據的領域，但舊固定 SHA 只證明當時部分案例；目前 v5 仍須精確版本重驗。 |
| [UX5-OPS](../../ux-v5-workpackets/UX5-OPS.md) | 整合事故、資安個資、供應商與備援恢復 | P0 | 5 | 已有簽署／交付／退款原筆恢復與整合工作台；跨工作階段與持久化保證、資安個資及DR全鏈尚不能由現有局部測試推定。 |
| [UX5-KPI](../../ux-v5-workpackets/UX5-KPI.md) | 經營分析與可追溯成效 | P0 | 6 | 已有來源化營運分析與三鏈合成對帳；目前正式成本提供端不足，成熟轉換與固定報價閉環需連真正來源，不能只做新儀表板。 |
| [UX5-UAT-PREP](../../ux-v5-workpackets/UX5-UAT-PREP.md) | UX v5 E2E 測試準備：同輪測資、瀏覽器 runner、證據與 CI | P0 | 5 | 本次新增的測試準備工作；可立即對已發布契約與合成fixtures準備，不代表已派工或已驗收。 |
| [UX5-UAT](../../ux-v5-workpackets/UX5-UAT.md) | 89 條子流程與 7 條端到端流程整合驗收 | P0 | 5 | 完整 v5 89條流程、60畫面、7跨部門鏈尚無同一產品SHA全部通過的證據；保留原任務作最終整合驗收。 |


優先處理研究責任／共用報告、客戶核對閉環、年度履約誤建商機、固定報價、財會成本與原筆恢復；測試準備同步開工。這是風險與效果的排序，不縮減十四模組，也不要求其餘領域停工等待。

## 工作包怎麼用

每份工作包都有目前程式及PR證據、具體W工作項目、真實候選入口、原稿Mermaid流程圖、每步畫面／角色／動作／應有結果、每個例外的阻擋／退回／恢復、所需原件及業務成效口徑，最後附既有測試入口與新增驗收責任。現有模組先做差異，不照新文件整包重寫。

| 驗收與輔助文件 | 內容 |
|---|---|
| [flow-acceptance.json](flow-acceptance.json)／[CSV](flow-acceptance.csv) | 89正常案例群＋199例外群，全部步驟、owner、結果與交接；目前為未附受驗SHA結果 |
| [screen-acceptance.json](screen-acceptance.json)／[CSV](screen-acceptance.csv) | 60模式、460欄位、204主要／次要CTA及啟用／後置條件、各模式狀態、寬度與角色驗收 |
| [原稿與匯出對照](design-reconciliation.md) | 補回UC11C「只有費用潛力、無新增需求」例外；保存歷史匯出 |
| [平行與共享表面](shared-surface-plan.md) | 同時工作分組、資料owner、共享20範圍與steward patch責任 |
| [UI核讀JSON](ui-code-review.json)／[關鍵程式依據](ui-key-evidence.json) | 23原任務55項差異及精確path/symbol |
| [CI證據](ci-evidence.json) | 實際run、checkout與測試範圍；不把Python數量當UI完成率 |
| [派工契約核讀](orchestrator-contract-review.json) | 原生CLI欄位、seed限制、實際依賴及驗收語義 |
| [驗證報告](validation-report.json) | 僅本次文件／圖表／覆蓋／native payload驗證；產品測試未重跑 |

## 完成門檻

Worker的局部PR合併不是父任務done。各task保留`operational_acceptance_sha`及`ux_v5_acceptance_report`；最後報告需能查到受驗merge SHA及所有必要案例原件，不能用空報告URL通過。最終UX5-UAT依賴原22張功能／框架卡與UX5-UAT-PREP全部完成，交7鏈同輪結果；真provider、政策及正式上線另列，不能與fake測試混稱已完成。
