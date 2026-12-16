# 龍好投顧 UX v5｜2026-12-16 開發進度盤點與方向驗證

查核時間：2026-12-16（Asia/Taipei）。本文件以 PR #123 原始 UX v5 設計為產品依據，核對目前 dev、已合併 PR、開啟中的候選 PR、程式碼、工作包及 UAT runner。這是一次唯讀盤點的文件化結果；本次未修改產品程式、未啟動 supervisor／worker，也未變更 live task board。

## 結論

**方向大致正確，實作由模組功能逐步轉向跨頁命令恢復與流程一致性；但仍不能宣稱 UX v5 完成或可正式營運。**

- 活躍整合分支 dev：c80cd53d85c7afd5c504877590446c9b415e410b（PR #173 合併後的基準）。
- 最新 dev 有共用外框、13 項主導覽、11 種共用狀態、會員資料核對、匹配、決策、研究、交付、財會、CRM、AML、稽核等已合併基礎。
- 12/16 新增多個 UX5 專項候選 PR；#181 的真瀏覽器證據只涵蓋 S00.1 工作清單讀取／篩選，#182 正在分離共用正式研究取用與私人訊號 feed。
- 89 條流程、199 個例外案例群、60 個畫面模式、460 欄位、204 個動作是設計覆蓋，不是驗收結果。現有 flow/screen ledger 沒有逐列 PASS 狀態；UX5 runner 明示 PARTIAL／NOT_RUN。
- UX5 任務清單仍是版本化定義，不是 live board。其 execution_review.runtime_import_status 為 NOT_IMPORTED；無法只靠 GitHub task manifest 判定 supervisor／auto worker 現場卡片狀態。
- dev 與 main 已分歧：dev 相對 main ahead 98 / behind 5。不可直接把 dev 快轉 main，須先決定合併策略與發布基準。

## 先讀

1. [Task-by-task 狀態](task-status.md)
2. [方向驗證與原稿差異](direction-validation.md)
3. [E2E、正式串接與發布關卡](uat-and-release-gates.md)
4. [機器可讀證據快照](evidence-snapshot.json)

## 重要 PR 與證據

### 已合併、可沿用但不可等同父任務完成
- [#166 FOUNDATION](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/166)：13 項主導覽、共用外框及 11 種狀態的主要基礎；另有 #151/#156 後續版面／焦點修正。
- [#165 KPI 初始整合](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)：經營分析工作台及同快照一致性基礎；後續 #148 仍在獨立審查。
- [#168 DELIVERY 恢復](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/168)：原交付查詢與恢復的局部能力。
- [#169 PEOPLE](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/169)：人員變更與工作交接的部分恢復。
- [#171 AML](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/171)：受限證據選取及查原恢復。
- [#172 AUDIT](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/172)：稽核到期與覆核進度的局部修正。
- [#173 MATCH](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/173)：匹配頁重載後保留原命令並重新授權；#183 再補 S03.2 依據抽屜。

### 仍開啟的主要候選
- [#130 DECISION](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/130)：決策來源衝突與失效恢復。
- [#131 MEMBER](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/131)：會員授權撤回與未知結果恢復。
- [#133 SERVICE](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/133)：同案服務結案證據。
- [#148 KPI](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/148)：分析快照一致性，仍有兩項獨立審查 finding 待修。
- [#170 CATALOG](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/170)：同來源快照比較與過期比較阻擋。
- [#174 PEOPLE](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/174)、[#175 OPS](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/175)、[#176 COMPLIANCE](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/176)、[#177 ATTRIBUTION](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/177)、[#178 AML](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/178)、[#179 MEMBER](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/179)、[#180 AUDIT](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/180)。
- [#181 UAT-PREP](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/181)：瀏覽器雙例與 runner 證據；目前只探測 S00.1。
- [#182 DELIVERY](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/182)：共用正式研究取用與私人建議 feed 分離。
- [#183 MATCH](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/183)：S03.2 原評估依據及逐項阻擋原因。

PR #174–#182 的一般規格／資料庫 CI 通過，不代表所有產品 UI 或外部供應商驗收通過。#181/#182 尚無已提交的 GitHub review records；#183 是本次刷新時新開候選。

## 方向總評

- **符合原始產品方向：** 低階會員訂閱既有模型組合；高階會員有專屬 Portfolio；分析師對確切研究版本負責；共用研究與私人建議分離；會員自行決定及自行下單；顧問費依固定服務內容收取；業務依來源與成熟 cohort 考核。
- **需立即修正的語意風險：** 目前 CRM SOURCE_CONDITIONS 將 S06 annual_review_due 分類為 renewal/service_review；原始 UC-11 將年度回顧定義為契約履約義務，只有確認額外需求才建立商機。必須追查來源生成 handler，不能讓年度回顧本身變成銷售商機。
- **尚未被證明的核心承諾：** 所有適用會員可讀共用正式研究庫；所有會員等級共用 RESEARCH_ACCESS 權益映射；高階會員的真實授權持倉／交易來源；固定顧問費內部價值評估到客戶同意、收入、成本與獎金；完整 89/199/60/7 同版 E2E。
- **正式營運阻斷：** M09 plugin 明確註記目前沒有真實 LINE/SMS/email/entitlement/publication adapters；production guard 會拒絕 fake adapter，模組註冊回報 MODULE_REGISTRATION_FAILED。這是正式串接缺口，不是單純 UI 待美化。

## 建議執行順序

1. 先審查並整合 #182、#181、#183 及其他已形成候選的工作；不可因局部 PR 合併就關閉父 UX5 任務。
2. 修正 S06 年度回顧履約／商機來源分類，補來源生成與成熟 cohort 反例。
3. 完成 #182 共用報告權益跨會員方案驗收，並明確定義所有會員共同 RESEARCH_ACCESS 的核定映射。
4. 補齊 UX5-PRICING、OPPORTUNITY、SUBSCRIPTION、LEDGER、BONUS、REFUND 的整條商業與財會流程，不再只做局部恢復。
5. 由 UAT-PREP 把 89 條流程、199 個例外、60 個畫面和 7 條 E2E 接入真實產品入口；現有 S00.1 runner 不能替代領域 E2E。
6. 最後固定一個合併 SHA，執行同版 UI、API、權限、資料持久化、重啟恢復及正式 provider sandbox 驗收；再處理 dev/main 分歧與發布。

本文件不宣稱產品已完成，也不修改現場 supervisor board。