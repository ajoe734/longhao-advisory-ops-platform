# UX v5｜E2E、正式串接與發布關卡

## 1. 目前 E2E 證據

### 設計覆蓋
- 89 條具名子流程。
- 199 個原始例外／退回／恢復案例群。
- 60 個畫面／操作模式。
- 460 個欄位定義。
- 204 個主要／次要動作定義。
- 7 條跨部門 E2E 鏈。

這些數字描述設計覆蓋範圍，不是執行結果。

### 驗收登錄
- flow-acceptance.json 有 89 條流程，沒有逐列 status 欄位。
- screen-acceptance.json 有 60 個模式，沒有逐列 status 欄位。
- tests/e2e/ux5_uat/README.md 明確標示 coverage=PARTIAL、acceptance=NOT_RUN。
- 目前 runner 只登錄 S00.1 客服工作清單讀取與篩選。
- runner 的示例缺項收據為 5 BLOCKED、350 NOT_RUN、0 PASS；這是缺項檢查示例，不是全部 355 項產品測試的實際跑測結果。
- Chrome 正／負例只證明 S00.1 工作清單探測：正例讀到 12 筆，負例故意期待 13 筆並正確失敗。它沒有操作 89 條業務流程。
- Windows Edge、完整 60 畫面與 7 條 E2E 尚未取得同版完成證據。

### CI 解讀
- PR #174–#182 的一般 specification/database verification workflow 通過；它只證明該 workflow 覆蓋的規格／資料庫檢查，不等於各 PR 所有 UI 行為或外部服務通過。
- #181 另有 W03 專項 runner 證據，範圍仍限 S00.1。
- #182 的局部 M09 研究取用測試有 123 Python、17 Node、10 Node、46 跨模組案例等本機記錄；這些是候選分支證據，不是同一 dev merge SHA 的正式 E2E。
- dev HEAD c80cd53d85c7afd5c504877590446c9b415e410b 未查到獨立 push workflow runs；應以 PR 的候選 SHA、實際 CI checkout SHA、merge SHA 與 merge 後驗收分別記錄。

## 2. 必須完成的七條 E2E

| E2E | 操作旅程 | 必須核對的權威結果 | 主要負向／恢復 |
|---|---|---|---|
| E2E-01 | LegendFlow 網站註冊 → 後台資料核對 → Profile／Matching → 公司承接 → 契約 → 收款條件 → 權益啟用 | 原始網站事件、問卷／文件版本、匹配規則、承接決定、契約與權益回執 | 缺資料回網站更正；無匹配不承接；付款未知查原筆；既有其他契約不受影響 |
| E2E-02 | Pantheon Decision → 研究原稿直接採用或外部修訂 → 分析師覆核簽署 → 自動發布 → 共用報告／私人建議分流 | Decision Event、報告內容 hash、簽署資格與證據、publication、報告讀權、private feed、逐人 delivery | 來源衝突、版本競爭、簽署 unknown、撤權、報告不可讀、不同會員方案讀共用報告但不能讀他人私訊 |
| E2E-03 | S01–S07 來源 → 入選／排除 → 分派 → 需求確認 → 固定報價 → 客戶接受 → 契約 → 收入／成本／獎金 | 原來源事件、聯絡依據、規則版、成熟分母、成交歸因、核准報價、契約、財會收入與成本 | S06 年度回顧不直接造商機；只有額外需求才進銷售；無需求升級結束但原服務不變；未接通／拒絕留分母 |
| E2E-04 | 標準／親帶顧問服務與客服同案處理 → 完成／重開 → 工時與成本 | 契約義務、需求來源、同案交接、內部／對客摘要、完成證據、實際工時 | 原服務問題不轉成升級銷售；未完成必要義務不能結案；未知回覆保留 |
| E2E-05 | 應收／收款／銀行 → 收入認列 → 支出／應付 → 退款／拒付 → 獎金追調 | 原契約、交易 ID、銀行流水、會計分錄、憑證、核決及原獎金批次 | 付款／退款 unknown 查原筆；終止日不等待退款；退款與收入沖減及佣金調整不重複扣 |
| E2E-06 | AML 例外 → EDD → 主管決定／申報 → 權限隔離 → 稽核取證 | 名單來源版本、命中證據、調查、EDD、核決、申報回執、audit evidence | 一般業務不得看到敏感調查；誤判需補證；申報未知查原送件，不重複提交 |
| E2E-07 | 權限／資料撤回／外部未知結果 → 查原命令 → 恢復／隔離 → 稽核與經營分析 | 原命令 ID、idempotency key、權限版本、provider receipt、audit/outbox、資料持久化 | 失聯重掛載、跨角色、撤權、412、provider timeout、重啟後不得重複簽署／出款／交付 |

## 3. 同一產品 SHA 驗收規則

每一輪驗收至少要保存：
- product_sha：實際受驗產品 commit，最終 E2E 必須是合併後 SHA。
- tool_sha：UAT runner、fixtures、validator 的版本。
- PR candidate SHA、CI 實際 checkout SHA、merge SHA、merge 後驗收 SHA 分欄。
- run_id、tenant/customer/contract/portfolio/report/payment 的合成識別。
- 實際 route/mode、actor/role、操作步驟、request/result correlation、test ID。
- 前後 authoritative record、outbox/inbox、audit event、交易副作用計數。
- 截圖、瀏覽器 trace、去識別 logs、receipt hash。
- PASS／FAIL／BLOCKED／NOT_RUN／NOT_APPLICABLE_WITH_REASON；N/A 必須有原設計理由及 reviewer。
- provider_mode（fake／sandbox／production）與 persistence_mode（memory／durable DB）分開標示。

**禁止事項：**
- 不把 PR 測試數相加當成需求完成率。
- 不把 JSDOM、TestClient、synthetic provider 標成真瀏覽器或正式供應商。
- 不把工作清單 S00.1 的 Chrome 成功推定為 89 條流程完成。
- 不把同一流程的跨寬度測試重複計成多條業務需求。
- 不把未執行、跳過、未知或環境受阻填成 PASS。
- 不以報告 URL 或設計稿存在取代原始測試證據。

## 4. 正式串接阻斷

### M09 LegendFlow delivery

apps/api/src/modules/legendflow_delivery/plugin.py 的模組說明明確指出：目前沒有真實 LINE/SMS/email、entitlement、publication adapters；production guard 會拒絕 fake adapters，module discovery 回報 MODULE_REGISTRATION_FAILED。

PR #182 增加 ReportEligibilityPort 並改善合成環境的共用研究取用權限，但不等於 production adapter 已存在。正式接線至少還要：
1. 真實 M01 member identity/customer mapping。
2. 真實 M02 contract/entitlement authority。
3. M05 研究來源及可對外散布授權。
4. M07 確切簽署／撤銷版本。
5. M08 publication、受眾快照、更正／撤回。
6. 正式報告檔案存放與短期下載 ticket。
7. LegendFlow feed/channel provider、回執、重試及 idempotency。
8. 正式資料持久化、audit/outbox 與跨重啟恢復。
9. sandbox 測試、授權／密鑰管理、監控與事故回復。

### Member Portfolio 真實結果來源

PR #179 的方向是保留資料來源、授權、時點、缺漏與更正，不以模型 Pool 績效代替會員實績；但仍是合成授權／輸入來源。正式使用前要接會員明確授權的持倉／交易資料來源，分開成交、持倉、現金流、會員自述及模型建議。

### AML／付款／簽署

#178、#176 等候選可補受限證據及政策版本工作；不能推定已有真實 AML 名單 provider、正式申報通道、簽章憑證、銀行或 PSP sandbox。

## 5. 發布關卡

| 關卡 | 放行條件 | 目前狀態 |
|---|---|---|
| G0 產品方向 | UC-08、UC-10、UC-11、UC-13、UC-15 與固定產品決策一致 | 大致一致；S06 分類須修正 |
| G1 功能候選 | 各 UX5 父任務有差異表、候選 PR、獨審、CI | 部分完成；多項 PR 正在 review |
| G2 全量 UI | 60 模式、必要欄位／CTA、11 狀態、1280/1440/1600、鍵盤／角色 | 未完成同版驗收 |
| G3 業務 E2E | 89 正常流程＋199 例外群＋7 條旅程 | NOT_RUN／PARTIAL |
| G4 資料與恢復 | PostgreSQL 持久化、重啟、併發、RLS、原命令恢復與副作用一致 | 局部測試通過；全流程未證明 |
| G5 外部 sandbox | M09、Pantheon、簽署、銀行／PSP、AML provider 真實 sandbox | 多項 NOT_CONNECTED |
| G6 正式上線 | 公司政策核定、正式資料、監控、備份還原、資安及維運交接 | 不具備完整證據 |

**目前結論：dev 是活躍整合／內部驗收開發分支，不是正式營運 release。**