# UX5-COMPLIANCE｜素材審查、實際使用證據與制度改版

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有素材／政策版治理及測試；需把 v5 各版本的實際使用證據、退回與受影響內容拉回同案。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-18-A、UC-18-B、UC-18-C |
| 畫面模式 | S18.1、S18.2、S18.3 |
| 端到端鏈 | E2E-06、E2E-07 |
| 缺口索引 | UXG-11、UXG-14 |

### 既有實作與重用入口

- [apps/admin/src/features/compliance/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/compliance/)
- [apps/api/src/modules/compliance/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/compliance/)
- [qa/test_ux_v4_compliance.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_compliance.py)
- [apps/admin/src/features/compliance/Materials.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/compliance/Materials.tsx)
- [apps/admin/src/features/compliance/Policies.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/compliance/Policies.tsx)
- [apps/admin/src/screens/compliance.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/compliance.tsx)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | 需對 S18.1～3 驗新版本／核准通路受眾有效期、已用素材止用回執、制度到契約／UI／訓練同版生效；有編輯表單不代表所有交接已完成。 |
| observed_gap | 現有政策表單以合成文件／訓練／送件文字證據為主，正式原文件取用及實際外部使用回執不可由這些成功回應冒稱。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-COMPLIANCE-W01 | 素材審查顯示完整對客版本、依據與通路；必要核定成功才可使用，退回保留原因及對應版本。 |
| UX5-COMPLIANCE-W02 | 實際上線內容、時間與核准版比對；不符開缺失與受影響清單，不只保存一個核准綠勾。 |
| UX5-COMPLIANCE-W03 | 撤回或制度改版形成新版本，舊同意／歷史使用證據不覆寫；連到受影響流程與訓練。 |
| UX5-COMPLIANCE-W04 | 政策草稿／核定／生效分開，法遵未決條件僅阻擋對應正式動作；其他工程及合成驗證照常。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- 素材工作頁固定版本比對內容、績效與風險揭露，核准的是指定通路、受眾、期間。
- 實際使用列表可追對應核准；超範圍／過期發止用工作並查各通路回執。
- 制度新版列產品、契約、程序、訓練與技術影響，未齊阻正式生效，舊契約依適用版留存。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S18.1 素材版本與事前審查 | 確定哪個素材版本能在何時、對誰、在哪個通路使用。 | 送審本版本；核准指定範圍；退回修訂；比較版本 |
| S18.2 實際使用、活動證據與撤回 | 核對實際上線版本與核准一致，發現偏離可迅速止用。 | 確認實際使用；發起止用；查原撤回結果 |
| S18.3 制度、契約及政策改版影響頁 | 讓產品新流程與公司文件、訓練及實際生效同步。 | 送核生效方案；核定生效；退回影響評估 |


既有可查路由：`/compliance`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-18-A｜素材送審、退修與核准版本使用

**來源：** [UC-18 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-18_Design.md)。**觸發：** 製作者完成廣告、活動簡報或公開宣傳稿，擬於指定通路使用。

```mermaid
flowchart TD
  a["S18.1 提交素材與用途範圍"]
  b{"S18.1 宣稱來源與內容可核？"}
  c["S18.1 定位問題並退回修訂"]
  d["S18.1 上傳新版並比較差異"]
  e["S18.1 核准版本及有效期"]
  f{"S18.2 實際使用超出範圍？"}
  g["S18.1 變更範圍重新送審"]
  h["S18.2 使用核准版本並留證"]
  a --> b
  b -->|"否"| c
  c --> d
  d -->|"新版重審"| b
  b -->|"是"| e
  e --> f
  f -->|"是"| g
  g --> b
  f -->|"否"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S18.1 | 製作者 | 選用途、受眾、通路、期間，提交確切檔案版本 | 附宣稱、績效及研究引用 |
| 2 | S18.1 | 法遵 | 比對數字、來源、必要揭露與允許範圍 | 不實或無依據退修，不只勾警語 |
| 3 | S18.1 | 製作者 | 針對意見提交修訂版並看差異 | 舊版本仍保存，不可在已核准檔直接改字 |
| 4 | S18.1 | 法遵 | 核准精確版本與使用範圍 | 授權行銷才能取用，正式使用由S18.2回存證據 |


**正常完成與交接：** 每次對外使用有確切合法核准範圍及版本。 行銷／活動執行取得核准素材；必要申報依S18.2。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-18-A-E01 | 研究／績效來源不足 | 核准停用並指出具體宣稱 | 退製作者補可信來源或刪除無依據宣稱 | 新版重審；pool績效不可改名客戶績效 |
| UX5-UC-18-A-E02 | 有效期到或通路改變 | 原核准不涵蓋新使用 | 建立延用／變更申請 | 適用性確認後新核准，不複製舊通過標籤 |


**原件證據：** 內容hash、引用、審查意見、版本差異、核定範圍。

**效益／品質：** 事前審查覆蓋率＝使用前已有有效核准之素材版本／實際使用版本；含違規漏審件。；審查重工時間依缺證、內容錯誤、政策變更新分類。

正常案例 ID：`UX5-UC-18-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-18-B｜活動／通路使用證據、申報與撤回

**來源：** [UC-18 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-18_Design.md)。**觸發：** 已核准素材實際上線或活動舉辦；或發現未核准改稿／過期使用。

```mermaid
flowchart TD
  a["S18.2 取得上線快照與活動資料"]
  b{"S18.2 實際版本與核准一致？"}
  c["S18.2 阻新使用並逐通路止用"]
  d["S18.1 修訂重審指定版本"]
  e{"S18.2 申報與撤回證據齊全？"}
  f["S18.2 查原提交或通路核驗"]
  g["S18.2 歸集成本與有效同意"]
  h["S18.2 歸檔並連來源成效"]
  a --> b
  b -->|"否"| c
  c -->|"需更正"| d
  d -->|"新版本上線"| a
  b -->|"是"| e
  c -->|"止用後"| e
  e -->|"否"| f
  f -->|"取得證據"| e
  e -->|"是"| g
  g --> h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S18.2 | 行銷營運 | 回存實際URL、快照、活動講者與時間 | 連原核准版本與來源碼 |
| 2 | S18.2 | 法遵 | 核對實際內容、適用申報與回執 | 異常新增止用子任務，原使用歷史保留 |
| 3 | S18.2 | 通路權責人 | 按核定範圍逐通路撤回或更正 | 已撤與未知分列；改文須回S18.1重審 |
| 4 | S18.2 | 營運／財會 | 歸集活動實支、明確同意聯絡及後續轉換 | 出席不自動變S02商機，服務收入按原契約歸因 |


**正常完成與交接：** 活動和通路實際使用可查，異常能止用且成本轉換可追。 UC-11只接有有效同意的名單；UC-15成本；UC-21必要事故。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-18-B-E01 | 通路已擅改核准內容 | 差異與影響受眾醒目 | 授權人止用，製作者修訂重審 | 新核准版再上線；舊曝光記錄不能抹除 |
| UX5-UC-18-B-E02 | 撤回回執或必要申報缺失 | 清單保持未完成 | 查原動作／提交，必要時通路人工核驗 | 有可靠證據才結案；不足轉UC-21事故 |


**原件證據：** 核准版、實際快照、講者資格、活動紀錄、申報及撤回回執。

**效益／品質：** 核准版本使用一致率；違規曝光時間從發現至實際止用。；活動獲客成本＝已發生可歸屬成本／有效同意且去重的線索；轉換成熟期另列。

正常案例 ID：`UX5-UC-18-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-18-C｜產品或規範改變引發制度與契約改版

**來源：** [UC-18 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-18_Design.md)。**觸發：** 新服務模式、法規通知、內控缺失或正式產品決策到達。

```mermaid
flowchart TD
  a["S18.3 接收規範或產品變更"]
  b{"S18.3 是否影響現行服務？"}
  c["S18.3 留存不適用理由"]
  d["S18.3 彙整制度契約與過渡"]
  e{"S18.3 影響清單是否完整？"}
  f["S18.3 退回責任人補過渡方案"]
  g["S18.3 核定並完成必要前置"]
  h["S18.3 新版本生效，舊版留存"]
  a --> b
  b -->|"否"| c
  b -->|"是"| d
  d --> e
  e -->|"否"| f
  f -->|"補正"| d
  e -->|"是"| g
  g -->|"前置未完持續待辦"| g
  g -->|"全部前置滿足"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S18.3 | 法遵 | 做適用判斷並連來源 | 新模型／個別建議模式不得宣稱舊營運計畫已核准 |
| 2 | S18.3 | 各責任人 | 填制度、契約、揭露、權限、規則及訓練影響 | 每項連到具體文件及UC |
| 3 | S18.3 | 核決機關／主管 | 核定版本、生效日、過渡與必要申報 | 生效前置與可後續追蹤工作明確分開 |
| 4 | S18.3 | 法遵 | 檢查前置及回執後標正式生效 | 歷史案件仍追當時適用版本；不能整批回寫新政策 |


**正常完成與交接：** 產品、制度、契約及實際作業使用同一適用版本。 UC-19訓練；UC-21權限／規則生效；各UC接指定過渡安排。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-18-C-E01 | 影響評估漏了舊契約或在途案件 | 顯示缺少過渡規則 | 退契約／產品責任人補方案 | 重核同一變更案並保存差異 |
| UX5-UC-18-C-E02 | 訓練、核定或回執未完成 | 標待生效，不能正式套規則 | 責任人補前置證據 | 全部必要前置滿足才生效，未經核准不可例外繞過 |


**原件證據：** 來源、適用評估、影響清單、核定、訓練與申報回執、有效版本。

**效益／品質：** 必要變更按時生效率與未完成前置數；未核定草稿不算完成。；改版後因版本不一致造成的作業錯誤率。

正常案例 ID：`UX5-UC-18-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_compliance.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_compliance.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-COMPLIANCE/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-COMPLIANCE/`。本次沒有建立假 PASS 收據。

特別驗收：

- 核准後改文字需新版重核，不能延用舊核准；停止使用不刪原證據。
- 制度草案的合成通過不開正式服務 gate；待外部申報結果必須可查。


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
