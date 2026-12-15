# UX5-AUDIT｜稽核計畫抽樣、查核底稿與缺失改善

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

稽核是少數有歷史 Chrome 瀏覽器證據的領域，但舊固定 SHA 只證明當時部分案例；目前 v5 仍須精確版本重驗。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Claude2（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-20-A、UC-20-B、UC-20-C |
| 畫面模式 | S20.1、S20.2、S20.3 |
| 端到端鏈 | E2E-06、E2E-07 |
| 缺口索引 | UXG-12、UXG-14 |

### 既有實作與重用入口

- [apps/admin/src/features/audit/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/audit/)
- [apps/api/src/modules/audit/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/audit/)
- [qa/test_ux_v4_audit.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_audit.py)
- [tests/e2e/ux4_audit/audit-browser.spec.mjs](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tests/e2e/ux4_audit/audit-browser.spec.mjs)
- [apps/admin/src/features/audit/Workbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/audit/Workbench.tsx)
- [apps/admin/src/features/audit/Plan.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/audit/Plan.tsx)
- [apps/admin/src/features/audit/api.ts](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/audit/api.ts)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | 既有 UX4 audit browser 測試是可重用證據，不可當目前 UX5 全流程已驗收；v5 母體不足、鎖樣、證據版本更新／缺失與法定保存須逐條核驗。 |
| observed_gap | 新增計畫要填 source aggregate UUID；應提供授權母體查詢／可選來源，保留精確範圍與抽樣依據，不以員工記得 UUID 為正常操作前提。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-AUDIT-W01 | 稽核計畫、範圍與抽樣版綁完整證據清單，不用空證據包表示完成。 |
| UX5-AUDIT-W02 | 底稿沿真實原件串決策／報告／簽署／交付／契約／帳務與事件；產包異常可查原請求，保留封包版。 |
| UX5-AUDIT-W03 | 缺失交責任單位改善，獨立稽核複驗才結案；責任人不得自關缺失。 |
| UX5-AUDIT-W04 | 保全、法定留存及受限資料匯出依角色與範圍，證據可核查但不公開真客戶內容。 |
| UX5-AUDIT-W05 | 重跑目前 merge SHA 的焦點、返回、抽屜、權限與例外恢復；不可更新舊截圖標籤冒充新版驗收。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S20.1 計畫核定後依授權範圍查可用母體，缺來源列查核限制，鎖樣保留規則與時點。
- S20.2 證據鏈連確切報告、簽署、交付、收入／獎金版本，取證失敗可回原需求；形成底稿引用不可變證據。
- S20.3 責任人補改善→獨立稽核重測→退回或結案，逾期／重複缺失上報但不自動假結案。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S20.1 年度稽核計畫與抽樣 | 按核定範圍獨立選樣，避免只查已成功案例。 | 送核稽核計畫；鎖定樣本；要求補足母體 |
| S20.2 查核底稿與證據索引 | 以原始版本查證控制是否發生，減少人工找資料。 | 要求原證據；形成查核結論；提出缺失 |
| S20.3 缺失改善、獨立複查與報告 | 改善責任單位提交，內稽獨立驗證再結案。 | 提交改善證據；複查通過並結案；退回再改善；提交正式報告 |


既有可查路由：`/audit/evidence`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-20-A｜核定計畫、完整母體與獨立抽樣

**來源：** [UC-20 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-20_Design.md)。**觸發：** 年度計畫或經核定的專案查核。

```mermaid
flowchart TD
  a["S20.1 擬定風險導向稽核計畫"]
  b{"S20.1 計畫是否完成適用核定？"}
  c["S20.1 修正範圍或資源後重送"]
  d["S20.1 取得全部狀態母體"]
  e{"S20.1 母體是否完整可追？"}
  f["S20.1 要求補足來源缺口"]
  g["S20.1 鎖定抽樣與樣本快照"]
  h["S20.2 依樣本展開原證據查核"]
  a --> b
  b -->|"否"| c
  c --> b
  b -->|"是"| d
  d --> e
  e -->|"否"| f
  f -->|"補足"| d
  e -->|"是"| g
  g --> h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S20.1 | 內稽 | 依風險及控制範圍擬計畫 | 選研究、會員、收退款、AML、權限等實際流程 |
| 2 | S20.1 | 核決機關 | 核定適用年度計畫與資源 | 被查單位不代決稽核範圍 |
| 3 | S20.1 | 內稽 | 讀取含成功與失敗的完整母體 | 先核對筆數、期間及缺資料 |
| 4 | S20.1 | 內稽 | 鎖定抽樣依據與樣本 | 連到S20.2逐項取原證據 |


**正常完成與交接：** 抽樣可重現，受查範圍與限制清楚。 內稽底稿工作；資料單位只供來源不替內稽挑樣。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-20-A-E01 | 母體只含已完成案件 | 樣本鎖定停用，指出漏掉類型 | 資料責任人補全部狀態，內稽再核 | 保留最初缺口與新快照，不靜默改母體 |
| UX5-UC-20-A-E02 | 計畫變更／緊急專案 | 顯示新範圍與資源影響 | 依適用核定變更 | 新版本執行，原完成查核保留 |


**原件證據：** 計畫、核定、完整母體、選樣方法與鎖定快照。

**效益／品質：** 按核定計畫完成覆蓋率；風險範圍與抽樣限制同時呈現。；母體取得工時及缺資料次數。

正常案例 ID：`UX5-UC-20-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-20-B｜原證據取用、缺口與查核結論

**來源：** [UC-20 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-20_Design.md)。**觸發：** 已鎖樣本進入控制有效性查核。

```mermaid
flowchart TD
  a["S20.2 開啟鎖定樣本時間線"]
  b{"S20.2 有權取得必要原證據？"}
  c["S20.2 申請限目的調閱權限"]
  d{"S20.2 當時控制證據完整？"}
  e["S20.2 要求原紀錄並保留缺口"]
  f["S20.2 形成有證據之查核結論"]
  g["S20.3 建立缺失與改善要求"]
  h["S20.2 底稿完成並保留限制"]
  a --> b
  b -->|"否"| c
  c -->|"核准"| b
  b -->|"是"| d
  d -->|"否"| e
  e -->|"確認來源或缺失"| f
  d -->|"是"| f
  f -->|"需改善"| g
  f -->|"通過"| h
  g --> h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S20.2 | 內稽 | 開樣本並查看當時文件與事件時間線 | 研究簽署、發布、交付及收款各自可追 |
| 2 | S20.2 | 內稽 | 檢查必要控制是否在行為之前成立 | 後補研究不證明過去推薦當時有依據 |
| 3 | S20.2 | 責任單位 | 依缺口提供原紀錄或明示不存在 | 只能加說明，不能改原事件時間 |
| 4 | S20.2 | 內稽 | 形成有證據或明示限制的結論 | 需改善者送S20.3，不以部門說已改善直接結案 |


**正常完成與交接：** 可證明的控制結論或清楚的查核限制。 缺失改善；重大事項按核定治理路徑報告。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-20-B-E01 | 原研究／簽署／交付證據缺失 | 顯示缺少的當時版本 | 要求來源或記錄不存在，保留缺失事實 | 後補可降低未來風險，但不能消除原先缺失 |
| UX5-UC-20-B-E02 | 敏感證據尚無調閱授權 | 畫面不載入內容 | 向有權者申請限定目的／範圍權限 | 授權後取證，調閱與匯出留痕 |


**原件證據：** 原證據索引、查核步驟、部門說明、內稽獨立結論。

**效益／品質：** 每樣本取證工時；完整可追證據樣本／應查樣本。；缺證類型及控制失效發生期間，不能只列缺失件數。

正常案例 ID：`UX5-UC-20-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-20-C｜改善提交、獨立複查、展延與再發

**來源：** [UC-20 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-20_Design.md)。**觸發：** 已確認缺失分派責任人與改善期限。

```mermaid
flowchart TD
  a["S20.3 責任單位提出根因措施"]
  b["S20.3 提交實施與運作證據"]
  c{"S20.3 內稽獨立複查有效？"}
  d["S20.3 退回再改善保留原期限"]
  e["S20.3 必要展延另行核定"]
  f["S20.3 內稽結案並彙整報告"]
  g{"S20.3 後續是否再發同類缺失？"}
  h["S20.3 建立關聯新缺失保留歷史"]
  i["S20.3 維持結案與計畫追蹤"]
  a --> b
  b --> c
  c -->|"否"| d
  d -->|"需展延"| e
  e -->|"新證據"| b
  d -->|"原期內改善"| b
  c -->|"是"| f
  f --> g
  g -->|"再發"| h
  g -->|"未再發"| i
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S20.3 | 責任單位 | 填根因與可檢驗措施 | 措施和原控制失效一一對應 |
| 2 | S20.3 | 責任人 | 提交改善及新控制運作證據 | 提交只變待複查，不能自己結案 |
| 3 | S20.3 | 內稽 | 用新樣本獨立驗證 | 有效才結案，無效退回具體項目 |
| 4 | S20.3 | 內稽 | 彙整董事會／適用申報及回執 | 再發另立關聯缺失，保留原結案依據 |


**正常完成與交接：** 缺失由獨立者確認改善有效，治理單位看得到未解風險。 董事會報告與適用申報；必要制度改版連UC-18-C。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-20-C-E01 | 措施只是宣導、缺少運作證明 | 複查未通過，列未滿足條件 | 退責任單位實施並補新樣本證據 | 回內稽重新複查；期限不自動歸零 |
| UX5-UC-20-C-E02 | 改善逾期需展延 | 顯示原期限與殘餘風險 | 責任人提出理由及暫時控制，依權限核定 | 新期限附原歷程；逾期事實保留 |


**原件證據：** 根因、措施、新樣本、複查結論、展延核准及正式報告回執。

**效益／品質：** 按期有效改善率＝期限內獨立複查通過缺失／當期到期缺失；展延及逾期另列。；再發率及殘餘高風險缺失數；不以快速結案量取代效果。

正常案例 ID：`UX5-UC-20-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_audit.py`
- `tests/e2e/ux4_audit/audit-browser.spec.mjs`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_audit.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-AUDIT/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-AUDIT/`。本次沒有建立假 PASS 收據。

特別驗收：

- 受查單位不能自關缺失；缺樣本不刪分母；原證據更新不悄悄改封存包。
- 證據取用撤權後不再顯敏感來源；法律保留與個資刪除請求分別處理。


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
