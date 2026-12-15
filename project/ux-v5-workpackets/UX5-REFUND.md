# UX5-REFUND｜終止退費、退款外部結果與拒付

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P0**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有退款核決與原筆查詢；需驗指定契約終止、退款、拒付與收入／佣金追調各自時間線。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Codex（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION、UX5-LEDGER、UX5-SUBSCRIPTION |
| 業務子流程 | UC-16-A、UC-16-B、UC-16-C |
| 畫面模式 | S16.1、S16.2、S16.3 |
| 端到端鏈 | E2E-04、E2E-05、E2E-07 |
| 缺口索引 | UXG-10、UXG-13 |

### 既有實作與重用入口

- [apps/admin/src/features/finance/RefundDraft.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/finance/RefundDraft.tsx)
- [apps/admin/src/screens/finance.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/finance.tsx)
- [apps/api/src/modules/finance_control/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/finance_control/)
- [apps/api/src/modules/contracts_entitlements/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/contracts_entitlements/)
- [apps/admin/src/screens/onboarding.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/onboarding.tsx)
- [apps/admin/src/features/recovery/RecoveryWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/recovery/RecoveryWorkbench.tsx)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | 須把目前分散契約終止／退款出款呈現在 S16 的同案兩軸，實際拒付／退款互斥與多契約保留需要 browser→API→ledger 逐項證據。 |
| verification_gap | 未核定退費公式、部分退款、替代路徑、結果未知／確定失敗的恢復要各自有實際可操作模式。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-REFUND-W01 | 退款申請帶指定契約／原付款／原因／計算依據及已退款額；送出影響確認，異人核決後才發起外部請求。 |
| UX5-REFUND-W02 | 終止生效日與退款現金完成日分開；退款爭議不無期限保留已終止權益，也不能把等待退款變成全戶停權。 |
| UX5-REFUND-W03 | 未知先 GET原退款回執，核對原鍵與金額；明確可重試才重送原意圖，跨工作階段與重啟後仍不得重複付款。 |
| UX5-REFUND-W04 | 重複扣款退還不終止原有效服務；拒付另存外部證據／爭議／結果，不以退款按鈕取代。 |
| UX5-REFUND-W05 | 原認列／預收／稅／佣金及KPI按來源事件調整；多次回調無雙重沖回，另一契約持續有效。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S16.1 原申請時間、終止有效日、服務停止、退費金額與其他服務影響分欄，終止依契約成立不等款退成功。
- S16.2 製核異人，原收款及可退款餘額同頁；退回改新版而非回滾已生效終止。
- S16.3 原筆支付回執→銀行對帳→收入／獎金調整；拒付與退款重疊先查避免雙重付款。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S16.1 契約終止與退費試算 | 先確定客戶要求與生效日，再計算應退；不等待出款才停止不應繼續的履約。 | 查看／確認終止生效；送核退費金額；退回釐清；查看其他有效服務 |
| S16.2 退款核准與外部結果 | 確保同一應退款只出款一次。 | 核准退款；查原退款；依原案安全重送；退回製單 |
| S16.3 重複收款、拒付與退款後勾稽 | 把非終止退款及拒付爭議還原到原款，避免誤停服務。 | 確認處置類型；提交拒付證據；核對結清 |


既有可查路由：`/finance/refunds`、`/finance/refunds/:id`、`/contracts/:id`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-16-A｜終止生效、退費核准與款項分開追蹤

**來源：** [UC-16 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-16_Design.md)。**觸發：** 客戶經LegendFlow或原客服案件提出終止。

```mermaid
flowchart TD
  a["S16.1 確認終止範圍與生效日"]
  b["S04.3 登記終止並按期停相應權益"]
  c["UC-15 按履約截止處理收入與估計"]
  d{"S16.1 退費金額與證據完整？"}
  e["金額爭議另行釐清，終止不回滾"]
  f["S16.2 獨立覆核核准應退額"]
  g{"S16.2 原退款結果？"}
  h["查原退款，不重複出款"]
  i["明確失敗，修正受款或方式"]
  j["S16.3 現金對帳與憑證結清"]
  a -->|"終止軸"| b
  b -->|"依生效日"| c
  a -->|"退費軸"| d
  d -->|"未完整／有爭議"| e
  e -->|"補足"| d
  d -->|"完整"| f
  f -->|"送出核准款"| g
  g -->|"未知"| h
  h -->|"查原筆"| g
  g -->|"明確失敗"| i
  i -->|"必要修正重核"| f
  g -->|"成功"| j
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S16.1 | 契約作業 | 確認終止範圍與有效生效依據 | 不影響其他契約；已確立終止不以金額爭議阻擋 |
| 2 | S04.3 | 契約權責人 | 登記／引用終止生效事件 | 按期停止相應未來權益，財會按已知履約截止處理，與出款各自進行 |
| 3 | S16.1 | 財會 | 依原契約及款項試算退費 | 列公式、已履約／未履約與爭點；金額不足資訊可退回但不撤銷終止 |
| 4 | S16.2 | 獨立覆核 | 核准退費金額及受款方式 | 只有金額及必要證據完備才允許出款 |
| 5 | S16.2 | 出納／系統 | 送出核准退款並查原結果 | 未知先查原筆；成功才結清對應現金，不回滾原終止 |


**正常完成與交接：** 終止與權益依生效日處理，應退款形成可追的未結負債。 UC-04處理受影響權益；UC-15處理認列／憑證／獎金；退款追至明確結果。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-16-A-E01 | 退款尚未成功 | 顯示契約已終止、退款待查兩個狀態 | 財會追原退款，不將契約改回有效 | 取得回執結清現金；原終止與服務停止紀錄保留 |
| UX5-UC-16-A-E02 | 試算被退回或客戶爭議 | 顯示具體計價日數／條款爭點 | 回契約權責人釐清，必要時連申訴 | 以新核定版本重算，原申請時間及歷次試算保留 |
| UX5-UC-16-A-E03 | 終止有效日期已確立，但退費金額仍有爭議 | 終止已生效／退費金額待決兩欄，不綁成同一待核 | 契約權責先保留終止事實；財會另查計價與憑證 | 以核定新試算回退費覆核；收入截止與權益不等金額爭議解決，估計差異按會計政策 |


**原件證據：** 申請、契約條款、試算、覆核、終止事件、外部退款結果。

**效益／品質：** 終止處理時效與退款完成時效各自計；退款待查不得混成終止未處理。；退費試算重作率與爭議率按原因列示。

正常案例 ID：`UX5-UC-16-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-16-B｜重複扣款或溢收退回且保留原服務

**來源：** [UC-16 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-16_Design.md)。**觸發：** 財會對帳或客戶通報疑似多付。

```mermaid
flowchart TD
  a["S16.3 比對同客全部應收款"]
  b{"S16.3 是否真為重複或溢收？"}
  c["S15.1 修正契約配對並結案"]
  d["S16.3 指定保留正常款及權益"]
  e{"S16.2 同原款已有待查退款？"}
  f["S16.2 查既有退款並合併原案"]
  g["S16.2 核准可退餘額後出款"]
  h["S16.3 結清多收額並保留服務"]
  a --> b
  b -->|"否"| c
  b -->|"是"| d
  d --> e
  e -->|"是"| f
  f -->|"查明後"| e
  e -->|"否"| g
  g -->|"結果確認"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S16.3 | 財會 | 比對原應收與全部收款，確認多收範圍 | 排除不同契約、多期款或合法分期 |
| 2 | S16.3 | 財會 | 選重複／溢收並列原正常收款 | 預覽原服務保持有效，不觸發契約終止 |
| 3 | S16.2 | 覆核人 | 核准不超可退餘額的退款 | 待查退款占用額扣除，避免再退 |
| 4 | S16.3 | 財會 | 收到明確結果後核對原款及憑證 | 不誤沖銷正常收入，獎金僅依實際基礎變動 |


**正常完成與交接：** 客戶多收款退回，原正常服務及正確收入保留。 UC-15對帳／憑證；客服以原案件通知核實結果。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-16-B-E01 | 其實為第二份有效契約款項 | 顯示契約用途差異，不允許當重複退款 | 回對帳補正配對；若客要終止另走UC-16-A | 完成配對後原服務仍依各契約有效 |
| UX5-UC-16-B-E02 | 已有同款退款處理中 | 顯示既有退款識別並阻擋新案 | 合併查詢原退款 | 原案取得結果後再計可退餘額 |


**原件證據：** 原應收、全部原款、重複判定、受影響權益預覽、退款核准與回執。

**效益／品質：** 重複扣款率＝確認重複付款筆數／完成付款筆數；另列修正時效。；因多收退款誤停服務件數應為零，不用退款量評估客流失。

正常案例 ID：`UX5-UC-16-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-16-C｜退款結果未知、明確失敗與拒付回覆

**來源：** [UC-16 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-16_Design.md)。**觸發：** 退款提交未獲確定回執，或收到拒付通知。

```mermaid
flowchart TD
  a["S16.2 開啟原退款與外部回執"]
  b{"S16.2 是否取得權威確定結果？"}
  c["S21.2 升級事故並繼續查原筆"]
  d{"S16.2 已成功或確認未執行？"}
  e["S16.2 修正後獨立覆核安全重送"]
  f["S16.3 核對拒付與原退款抵扣"]
  g["S16.3 證據不足退回原責任人"]
  h["S16.3 依確定結果結清與回覆"]
  a --> b
  b -->|"否"| c
  c -->|"取得新證據"| b
  b -->|"是"| d
  d -->|"未執行"| e
  e -->|"查回執"| b
  d -->|"已成功／拒付"| f
  f -->|"證據缺"| g
  g -->|"補足"| f
  f -->|"可勾稽"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S16.2 | 財會 | 開原退款識別查看最後狀態 | unknown不等於failed，禁止新建同額退款 |
| 2 | S16.2 | 財會 | 查provider與銀行原交易 | 成功補回執；確定未執行才可評估修正／重送 |
| 3 | S16.3 | 爭議承辦 | 遇拒付，以原申請與履約證據回覆 | 退款與拒付相互扣抵核對，避免雙退 |
| 4 | S16.3 | 會計 | 外部結果明確後核對分錄與剩餘權益 | 重大爭議連原申訴；不能自動把服務回復或終止 |


**正常完成與交接：** 未知查明、失敗有安全恢復依據、拒付與退款不雙重出款。 UC-21外部事故；UC-15帳務差額；UC-14申訴維持原case lineage。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-16-C-E01 | 原退款查不到但也無未執行證明 | 顯示無法確定，不能重送 | 轉UC-21整合事故並請provider查證 | 有權威結果才解除待查占用 |
| UX5-UC-16-C-E02 | 拒付期限將到且證據缺漏 | 顯示通知期限與缺哪些原證據 | 向原責任單位取證或由主管決定回覆 | 補證不改歷史；回覆後保留接收回執 |


**原件證據：** 原指令、查詢、provider證明、拒付通知與回覆、金額勾稽。

**效益／品質：** unknown平均未解時間與待查金額；不把查詢次數當績效。；重複退款／退款與拒付雙付筆數；可恢復失敗結清時間。

正常案例 ID：`UX5-UC-16-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_finance.py`
- `qa/test_ux_v4_recovery.py`
- `tests/modules/finance_control/test_m14_uat.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_finance.py qa/test_ux_v4_recovery.py tests/modules/finance_control/test_m14_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-REFUND/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-REFUND/`。本次沒有建立假 PASS 收據。

特別驗收：

- 只退重複扣款不停止有效服務；終止已生效時出款失敗不恢復服務。
- unknown 查原退款，確定失敗才依核准安全恢復；多服務只停止指定一項。


## 共用交付規則

- 全部操作從本內部系統的正式角色入口進入。同一原物件的檢視、比較、退回、恢復放在同工作上下文；不建 LegendFlow 會員前台。
- 欄位、所有主要／次要按鈕的啟用條件與送出後結果，以 screen-acceptance.json 中本任務 screen_id 的原稿定義為準。導航標籤及按鈕存在不能作完成證據。
- 命令要有伺服器授權、物件版本與冪等依據，資料及稽核／outbox 一致保存。未知先查原件；版本競爭保留可參考草稿、比較再判斷，不能默默採最新版送出。
- 任何正式政策待定都以 draft/TBD 隔離，不替公司核准金額、期限、適合度、簽署方法、獎金或 AML 規則。測試明標合成資料與 fake provider。
- 後台不代客填 KYC、上傳原件或改風險答案；分析師可原稿直接採用、可自行外部編修。本人責任綁具體版本，簽驗成功自動發布。
- 實際操作的角色 ID／API權限由目前 RBAC 及相應 handler 確認；此文件的人類職務名稱不能直接創造新權限。

## 分工邊界與候選交接

`project/ux-v5-tasks.json` 的 write_scopes 表示允許變更的範圍，不是共享檔的獨占鎖。下面的既有領域檔是首選工作區；共用 HTTP、App/screen registry、OpenAPI／產生器、事件、RBAC、資料庫主 migration、fixtures、lockfile 與 CI 先提 steward patch，說清 slice、消費者與相容性。不得讓多個 worker 各自覆寫整檔。跨領域只走 port/事件，不直接改別人的資料庫。

每次開工先讀 live 卡與現有 DEV PR；保留已推送候選、舊測試與正常歷史。局部 PR 只回填其確實覆蓋的步驟，不關整張父卡。可對穩定契約／替身平行開發，最終整合仍核全部相依。

交付至少包含：逐步差異表、變更檔、實際 route/mode、角色／狀態、具體 test ID、原件讀回、副作用數量、原始 logs/畫面、candidate SHA、CI實際checkout SHA、獨審SHA、merge SHA及merge後驗收。採既有 candidate→review→CI→merge→acceptance 協議；worker不自合併。required_acceptance 的兩個既有鍵均保留，不能只填報告URL充全通過。
