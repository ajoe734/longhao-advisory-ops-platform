# 龍好投顧 UX v5｜2026-12-16 進度盤點與方向驗證

**結論：開發有實際進展，仍處於內部整合與流程補齊階段；完整UX v5營運及E2E驗收尚未被證明。下一輪應優先完成業務正常路徑與正式資料接線，並修正已核實的S06及共同研究閱讀規則。**

本次接續PR #123原稿及已合併PR #132，並在既有 [PR #184](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/184) 追加直接程式/CI核讀及接續工作。只修改盤點、方向及任務規格文件。

## 基準與進度

- 程式基準：`dev@c80cd53d85c7afd5c504877590446c9b415e410b`（#173合併版）。日期2026-12-16，Asia/Taipei；各候選head見證據快照。
- 相較前次12/15 10:04盤點，核對範圍新增 **34個合併PR**：28個產品/測試相關、5個orchestrator維運、1個文件PR132。這是交付活動，不能換算產品完成率。
- PROFILE原更正要求/通知GET、MATCH整頁恢復、會員授權、逐人交付、AML證據、People撤權、Audit期限與回應隔離、合成備援，以及KPI快照/缺成本顯示，都有已合併增量。
- #174/#175/#178/#180/#185等候選有新增功能，但部分只是領域核心或存在正式契約差異；畫面可操作與完整父任務驗收仍需分別確認。
- #181已有同候選Chrome三寬正負例及Node/DOM實跑；目前僅S00.1讀取/篩選probe，完整89/199/60/7仍未驗完。
- 本輪未觀察live task board/active release/心跳。12/15 manifest的NOT_IMPORTED是歷史交付註記，不能據此說今日尚未派工。

## 文件入口

| 文件 | 用途 |
|---|---|
| [24任務狀態](task-status.md)／[JSON](task-status.json) | 每個原任務的已合併增量、候選、剩餘交付及證據限制 |
| [18缺口差異](gap-delta.md)／[JSON](gap-delta.json) | 逐項更新PR132既有UXG，保留已完成部分、不重派舊缺口 |
| [方向驗證](direction-validation.md) | 哪些符合營運本質、哪些是已核實偏差，以及如何衡量效果 |
| [12項下一工作](next-actions.md)／[JSON](next-actions.json) | 接回原24任務/117W，列具體修改、範圍、可沿用PR、完成條件及E2E |
| [直接程式核讀](source-review.md)／[JSON](source-review.json) | 22項客戶/研究/財會/治理發現，固定path、line及SHA |
| [CI與派工證據](ci-and-dispatch-evidence.md)／[JSON](ci-and-dispatch-evidence.json) | 5個實際CI job、17skip修正、3組承接PR、現場可見度及6項驗收發現 |
| [E2E與交付判斷](uat-and-release-gates.md) | 七條旅程、同版證據、正式內部/外部/政策界線 |
| [證據快照](evidence-snapshot.json) | branch、PR、版本與判定來源 |
| [文件驗證](validation-report.json) | 任務保留、W映射、來源路徑及獨立複核結果 |

原完整流程、畫面及CTA仍由 [24份工作包](../../ux-v5-workpackets/README.md)、[89流程](../2026-12-15-ux5/flow-acceptance.json)、[60畫面](../2026-12-15-ux5/screen-acceptance.json)及[完整E2E](../2026-12-15-ux5/e2e-acceptance-plan.md)承擔；本次沒有重建第二套設計。

## 需要經營者與supervisor注意的五件事

### 1. 年度回顧實際被建成續約商機

已直接追到HTTP→generate_source→_assign；現行S06建立renewal Opportunity，舊QA也期待與S05商機去重。應改成契約履約義務，新增需求才另立商機，並同步修正測試及考核分母。

### 2. #182尚未完成共同研究的產品要求

它已解除原delivery限制，但對model仍要求訂閱binding、對報告仍要求service_codes符合。不同方案/未訂閱該模型的合格會員讀共同正式報告仍需修改授權模型；私人建議及持倉保持本人限定。不能只補一個跨方案測試就宣稱完成。

### 3. 研究及收費的正常路徑不能留空

原稿直接採用、本人已閱bundle簽署仍缺；S13.1/.2/.3完整服務/成本/容量、內部價值、核准固定報價及客戶接受尚未形成。支出AP與正式CostStatement也缺，現階段不能用缺成本的貢獻數字考核業務。

### 4. 本平台正式持久化是自己的工程責任

13個核心plugin直接memory、CRM可選開發SQLite，People/Decision另有局部SQLite。正式repository、跨模組權威ports與原子audit/outbox/inbox不能全部歸因外部沒接。外部sandbox缺少與本庫未實作須分列；production拒絕fake的防護應保留。

### 5. 舊候選與現場狀態要正確接回

已核對 #131→#163、#148→#165、#160→#173 的承接歷史及改動檔內容一致。前面三張仍open不表示要重做，#148舊finding也不能繼續當現行缺陷。Supervisor先核live及最新head，再按原流程清理superseded PR，父任務剩餘範圍保留。

## 下一輪執行方向

按 [next-actions.md](next-actions.md) 將12項行動附回原W。業務/研究/財會正常路徑、治理正式入口、內部資料接線及E2E並行；每個候選交付都要有實際業務結果。保留有價值的查原/恢復修正，不讓局部可靠性工作取代整條營運流程。

本輪沒有改產品、外部repo、CI、live task、worker或部署；GitHub文件變更可由正常review流程接回。完整產品是否通過，以同一整合SHA的操作、帳務、權限、持久化與外部證據判定。
