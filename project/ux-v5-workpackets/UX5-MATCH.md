# UX5-MATCH｜適合度匹配、釐清與重大變動重評

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有適合度匹配與 No Match；PR #129 的回應遺失及版本衝突局部修正已於本次盤點期間合併，完整 UC03 與桌面驗收仍保留。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-03-A、UC-03-B、UC-03-C |
| 畫面模式 | S03.1、S03.2 |
| 端到端鏈 | E2E-01、E2E-02、E2E-07 |
| 缺口索引 | UXG-05、UXG-13 |

### 既有實作與重用入口

- [apps/admin/src/features/matching/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/matching/)
- [apps/api/src/modules/matching/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/matching/)
- [apps/api/src/modules/kyc_suitability/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/kyc_suitability/)
- [qa/test_ux_v4_matching.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_matching.py)
- [apps/admin/src/features/matching/MatchingScreen.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/matching/MatchingScreen.tsx)
- [apps/admin/src/screens/suitabilityMatching.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/suitabilityMatching.tsx)
- [apps/api/src/modules/matching/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/matching/service.py)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| observed_gap | 基準畫面需手輸客戶 ID，僅 evaluate/request_clarification；S03.2 逐項釐清責任與解除條件、與 Customer 360 原案及適用契約影響仍需整合。 |
| verification_gap | #129 只解評估寫入恢復，不涵蓋 UC03 全部重評觸發、依賴資料時點與受影響服務處置。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-MATCH-W01 | 接回 PR #129 的同一原請求查詢、版本差異及明確再評估規則；不可另做第二套恢復狀態機。 |
| UX5-MATCH-W02 | 列出每個可選／排除組合的資料版、規則版、原因與有效時間；來源不可得不等同沒有合適組合。 |
| UX5-MATCH-W03 | 資料事實錯誤回網站更正，真正不適合保留 No Match；業務偏好或業績目標不能改適合度結果。 |
| UX5-MATCH-W04 | 重大變更重評要顯示受影響契約／模型與不受影響服務；新版判定不改寫歷史建議當時依據。 |
| UX5-MATCH-W05 | 補整頁重新載入、跨角色及持久化原請求證據的測試；查到目前資料沒有變更，不足以單獨證明原命令未執行。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- 承接 #129，從客戶／申辦帶入客戶與評估版本；清楚顯示可訂閱組合、排除原因、資料期限及規則版本。
- S03.2 釐清項目連回原 Profile／Catalog 更正責任，解除後生成新評估；禁止手改 eligible。
- 資料或風險變更只重評受影響組合與契約，結果交 SUBSCRIPTION 並保留舊結論。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S03.1 投資屬性與模型匹配結果 | 解釋每個既有模型可否提供，以及限制來自資料、風險還是偏好。 | 檢視需釐清事項；重新評估；查看可申辦服務 |
| S03.2 適合度釐清與重大變動處理抽屜 | 由合資格人員解決具體矛盾，分辨可補事實與真正不適合。 | 完成釐清並重評；請客戶更正；確認無可提供方案 |


既有可查路由：`/suitability/assessments/:id`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-03-A｜有效資料匹配可訂閱既有組合

**來源：** [UC-03 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-03_Design.md)。**觸發：** 客戶資料有效且公司有生效的模型目錄及評估規則。

```mermaid
flowchart TD
  a["S03.1 載入有效 Profile 與模型目錄"]
  b{"必要資料及規則是否齊備有效？"}
  c["S03.1 套硬條件並排序合資格組合"]
  d{"網站選擇時結果是否仍有效？"}
  e["S03.1 交 UC-04 處理會員選定組合"]
  f["S03.2 釐清缺漏或回原資料更正"]
  g["S03.1 以最新目錄重新評估"]
  a --> b
  b -->|"是"| c
  b -->|"否"| f
  f -->|"有效資料到達"| a
  c -->|"會員選擇"| d
  d -->|"有效"| e
  d -->|"過期／停售"| g
  g -->|"重新產生候選"| c
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S03.1 | 系統 | 先套用知識、風險、期限、限制等必要條件 | 硬性不合適者排除；資料欠缺標需釐清 |
| 2 | S03.1 | 系統 | 對合資格集合按偏好排序 | 顯示每個候選的理由及版本，不產生客戶專屬策略 |
| 3 | S03.1 | 授權人員 | 必要時檢視 Needs Review 的項目 | 無需人工判斷的正常項目不再逐筆按通過 |
| 4 | S03.1 | 系統 | 把有效候選結果交 LegendFlow 供會員選擇 | 網站選擇時再確認結果未過期 |
| 5 | S03.1 | 業務 | 查看客戶選擇及可用服務 | 只能說明合資格服務，不能解除排除 |


**正常完成與交接：** 會員取得附理由的既有可訂閱組合清單；最終選擇仍由會員決定。 會員於網站選定後交 UC-04；沒有選擇不創造已成交。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-03-A-E01 | 評估期間目錄暫停新訂閱 | 候選行改為目前不可訂閱 | 重取目錄再匹配 | 其餘有效候選保留；不憑快取承接 |
| UX5-UC-03-A-E02 | 必要資料缺少 | 結果標待釐清，不給正式推薦 | S03.2 判斷補資料或技術修復 | 取得有效資料後重新計算 |


**原件證據：** Profile、規則、目錄版本與逐候選合資格理由、會員選擇事件。

**效益／品質：** 合資格匹配率＝至少有一個合資格組合的已完成有效評估會員／完成有效評估會員；推薦接受率按成熟推薦批次計，不把未完成資料放分母。

正常案例 ID：`UX5-UC-03-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-03-B｜沒有合適組合與事實錯誤更正

**來源：** [UC-03 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-03_Design.md)。**觸發：** 有效評估結果為 No Match，或客戶對排除原因提出疑問。

```mermaid
flowchart TD
  a["S03.1 顯示有效評估的 No Match"]
  b["S03.2 釐清是否事實錯誤或真不合適"]
  c{"排除是否由可更正的事實錯誤造成？"}
  d["S03.2 請客戶於網站自行更正事實"]
  e["S03.1 依新資料重評，不保證通過"]
  f["S03.2 確認無方案並結束本次推薦"]
  g{"是否取得新的有效事實或產品條件？"}
  h["S03.1 有合資格選項，另接新申辦流程"]
  a --> b
  b --> c
  c -->|"是"| d
  c -->|"否"| f
  d -->|"等待"| g
  g -->|"取得"| e
  g -->|"未取得"| d
  e -->|"仍無匹配"| a
  e -->|"有匹配，另接 UC-04"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S03.1 | 系統 | 顯示無可提供的合適組合與排除類別 | 不列虛構最低風險選項湊成推薦 |
| 2 | S03.2 | 適合度人員 | 區分事實誤填、資料未明與真實不符合 | 有具體錯誤回客戶網站更正，不能教客戶填成通過 |
| 3 | S03.2 | 適合度人員 | 確認無匹配或等待客戶更正 | 無匹配結束本次推薦，可保留客戶自願的後續通知意願 |
| 4 | S03.1 | 系統 | 真實資料／產品條件改變後才重評 | 重新評估可能仍無匹配，不以重跑次數當服務成果 |


**正常完成與交接：** 真正不適合者停止本次推薦；資料錯誤能合法更正並重評。 無匹配不產生成交／獎金；可選的需求回饋交產品，不自動升級推銷。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-03-B-E01 | 業務要求例外強行推銷 | 畫面無「人工通過」；顯示不可提供原因 | 可提出產品／規則檢討需求但不改此客戶結論 | 只有核定規則及適當來源變更後正式重評 |
| UX5-UC-03-B-E02 | 原資料其實是同步失敗 | 改列暫無法評估，不維持 No Match | 交 UC-01 技術調查 | 資料恢復後重新評估，校正報表分母 |


**原件證據：** 排除理由、專業釐清、客戶更正或通知同意與新評估。

**效益／品質：** No Match 原因分布以有效評估為分母；重評後合資格率按事實更正／產品變更分開，不能把硬推成功當績效。

正常案例 ID：`UX5-UC-03-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-03-C｜風險與需求變動後的重評

**來源：** [UC-03 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-03_Design.md)。**觸發：** 客戶重要資料更新、要求升級、核定期限到達或模型風險改版。

```mermaid
flowchart TD
  a["S03.1 新資料或風險變更觸發重評"]
  b["S03.2 比較現有契約與受影響範圍"]
  c{"必要資料是否有效且足以判斷？"}
  d["S03.1 保存新版適合度結論"]
  e{"新結論是否仍支持該項服務？"}
  f["S03.1 續行或恢復仍有效的服務"]
  g["S03.2 等待網站資料，僅限制受影響項"]
  h["S03.2 轉契約調整，不自動下單賣出"]
  a --> b
  b --> c
  c -->|"足夠"| d
  c -->|"不足"| g
  g -->|"客戶更新並核對"| b
  d --> e
  e -->|"支持"| f
  e -->|"不支持"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S03.1 | 系統 | 建立受影響評估案，保留舊結論 | 僅重評受影響契約／建議，不一律凍結所有會員服務 |
| 2 | S03.2 | 適合度人員 | 比較新舊條件及現有服務影響 | 若升級不合適，原方案仍另按其條件判斷 |
| 3 | S03.2 | 授權人員 | 提出續行、限縮新建議或契約調整建議 | 無自動代客交易／賣出；須依契約及核定處理 |
| 4 | S03.1 | 系統 | 保存新版結論並交各項後續工作 | 新申辦用新評估；歷史當時依據保持原版 |
| 5 | S03.1 | 授權人員 | 確認資料釐清後是否滿足恢復條件 | 僅恢復仍有效服務，終止契約不因此復活 |


**正常完成與交接：** 新的適合度結論能影響正確服務範圍，同時保留當時歷史依據。 交 UC-04 處理確有必要的契約變動；交 UC-08 更新對應建議交付條件。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-03-C-E01 | 客戶逾期未更新必要資料 | 顯示「受影響新建議暫停／資料待補」範圍 | 客戶網站更新；對客明確通知仍有何服務 | 完成核對重評後恢復，過時訊號不補發 |
| UX5-UC-03-C-E02 | 新版結論與升級需求不符 | 升級申辦標不合適，原有效服務另列 | 回業務說明結果，不能改原答案 | 有新事實才重評；拒絕本次升級不算原客戶流失 |


**原件證據：** 重評觸發來源、新舊條件、受影響對象、決策與恢復驗證。

**效益／品質：** 到期重評完成率＝期限內取得有效新版結論件數／該到期批次應重評件數；暫停期間與等待客戶時間另列，不能藉刪件改善。

正常案例 ID：`UX5-UC-03-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_matching.py`
- `tests/modules/kyc_suitability/test_uat.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_matching.py tests/modules/kyc_suitability/test_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-MATCH/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-MATCH/`。本次沒有建立假 PASS 收據。

特別驗收：

- 送出逾時→查原評估；禁止用新鍵製造另一評估；412 比較後再按明確新操作。
- 原資料缺失不能當不適合；已確認不適合不能由業務覆蓋；新服務再評估未完成不可報價承接。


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
