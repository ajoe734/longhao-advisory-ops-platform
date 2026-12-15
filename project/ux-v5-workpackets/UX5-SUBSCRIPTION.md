# UX5-SUBSCRIPTION｜申辦條件總覽、公司承接與契約變更

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P0**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有 M02 與 subscriptions 的固定方案、承接及權益邏輯；v5 六種事實的分欄、並行契約與恢復仍需逐條驗收。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-04-A、UC-04-B、UC-04-C、UC-04-D |
| 畫面模式 | S04.1、S04.2、S04.3 |
| 端到端鏈 | E2E-01、E2E-03、E2E-05、E2E-07 |
| 缺口索引 | UXG-07、UXG-11 |

### 既有實作與重用入口

- [apps/admin/src/features/subscriptions/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/subscriptions/)
- [apps/admin/src/features/contracts_entitlements/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/contracts_entitlements/)
- [apps/api/src/modules/subscriptions/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/subscriptions/)
- [apps/api/src/modules/contracts_entitlements/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/contracts_entitlements/)
- [apps/admin/src/features/subscriptions/ProgressPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/subscriptions/ProgressPanel.tsx)
- [apps/admin/src/screens/subscriptions.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/subscriptions.tsx)
- [apps/admin/src/screens/onboarding.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/onboarding.tsx)
- [apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/contracts_entitlements/AcceptanceWorkbench.tsx)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| observed_gap | ProgressPanel 主要只讀分欄＋重新查詢；v5 需要每個阻塞項直接交正確原案、公司承接退回與生效日／多契約關係可操作模式。 |
| verification_gap | 需驗付款條件為契約政策而非一律法定生效門檻，並行／取代／下期切換及未知技術回執不重複建服務。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-SUBSCRIPTION-W01 | S04.1 分開客戶簽署、必要審查、公司承接、契約生效、收款、權益與前台回執；每項顯示時間、依據、責任及下一步。 |
| UX5-SUBSCRIPTION-W02 | 承接、補正及不承接在同案抽屜完成；已付款但不承接需帶原款項去處，不能只把申辦標失敗。 |
| UX5-SUBSCRIPTION-W03 | 前台同步失敗只重查／修復原權益同步，不新建契約或付款；按目前有效範圍重查，不恢復失效權益。 |
| UX5-SUBSCRIPTION-W04 | 增購、續約、調整下一期固定費與終止須保留指定契約、期間與客戶同意版；升級失敗原服務仍有效。 |
| UX5-SUBSCRIPTION-W05 | 與 PRICING 協定 offer/quote acceptance 到 application 的交接，避免兩個任務同時改 subscriptions 聚合；外部網站僅 adapter。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S04.1 條件矩陣直接連版本化簽署、Profile、匹配與原款項，僅缺項派工作。
- S04.2 承接核決列所看版本與未解事項，退回指明責任人；不承接須追已收款處理。
- S04.3 多契約時間軸列新舊服務、同意證據、開始／終止／取代日期與費用影響；網站簽署與會員 UI 僅 adapter，不重做。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S04.1 申辦案件：條件與狀態總覽 | 一次判讀真正阻塞條件，避免八個人工站逐一點通過。 | 處理阻塞項目；檢視契約；查詢原簽署／開通結果 |
| S04.2 公司承接／退回／不承接決定抽屜 | 在具體需要人工決定時，給出可追溯的服務承諾。 | 確認承接；退回補正；不承接 |
| S04.3 契約變更、續期與終止影響抽屜 | 處理指定契約的效力與權益變化，保持財務出款獨立。 | 確認變更；登記終止生效；請客戶確認新版 |


既有可查路由：`/applications`、`/applications/:id`、`/contracts/:id`、`/entitlements`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-04-A｜新申辦成立並於約定日期啟用

**來源：** [UC-04 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-04_Design.md)。**觸發：** 網站已完成必要事前資料／適合度及契約說明流程，客戶提交確切服務選擇與簽署。

```mermaid
flowchart TD
  a["S04.1 接收確切方案與客戶簽署證據"]
  b{"必要承接條件是否具備？"}
  c["S04.2 處理具體人工待決條件"]
  d{"契約與收款條件、服務期間是否滿足？"}
  e["S04.1 建立指定契約權益並同步網站"]
  f{"網站可用結果是否已確認？"}
  g["S04.1 顯示服務已可用並開始交付"]
  h["S04.1 等待條件／起始日期，不提前開通"]
  i["S04.1 查原同步結果並保留內部權益"]
  a --> b
  b -->|"具備"| d
  b -->|"需人工"| c
  c -->|"決定完成"| b
  d -->|"滿足"| e
  d -->|"未滿足"| h
  h -->|"條件更新"| d
  e --> f
  f -->|"已確認"| g
  f -->|"失敗／待查"| i
  i -->|"查明或安全恢復"| f
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S04.1 | 系統 | 驗證客戶簽署證據、方案、評估與申辦版本 | 客戶簽署不等同公司承接或服務已啟用 |
| 2 | S04.1 | 系統／授權承接人 | 依核定政策確認承接條件 | 正常條件自動彙總；必須人工的決定才開 S04.2 |
| 3 | S04.1 | 財會／系統 | 取得 UC-15 款項確認及契約生效狀態 | 收款條件依契約，不硬寫所有契約一律付款才成立 |
| 4 | S04.1 | 系統 | 在有效服務期間及必需條件滿足時建立權益 | 每份契約建立可追溯權益，並行不互相覆蓋 |
| 5 | S04.1 | 系統 | 同步 LegendFlow 並取得可用回執 | 回執成功才顯示前台已可使用；交付可用性仍可監控 |


**正常完成與交接：** 指定契約在正確期間授予正確權益，且知道網站是否實際可用。 權益可用交 UC-08 後續交付；會計依 UC-15 履約期間處理。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-04-A-E01 | 客戶簽署證據缺失／版本錯誤 | 簽署狀態待查，不能顯示已成立 | 先查原簽署；確需重簽才請網站提交正確版本 | 新證據核驗後回條件判斷，原事件保留 |
| UX5-UC-04-A-E02 | 服務起始日期未到 | 顯示已完成前置條件、等待起始 | 無需員工手動按開通 | 到期自動重新驗有效條件，才啟用 |


**原件證據：** 已簽契約、事前評估、承接、收款來源、權益期間與前台回執。

**效益／品質：** 如期開通率＝服務約定起始前／時達可用條件案件／該期應開通案件；另列客戶因素與內部技術阻塞，不修改約定日期美化。

正常案例 ID：`UX5-UC-04-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-04-B｜不承接、補正與已付款處理

**來源：** [UC-04 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-04_Design.md)。**觸發：** 申辦存在真正的資料／適合度／容量或核定承接問題。

```mermaid
flowchart TD
  a["S04.1 定位申辦的具體承接阻塞"]
  b{"S04.2 條件是否能經補正滿足？"}
  c["S04.2 退回原資料／條款處理人"]
  d{"補正新版是否已完成必要驗證？"}
  e["S04.1 回原申辦重新判斷承接"]
  f["S04.2 決定不承接並預覽對客說明"]
  g{"本申辦是否已有款項入帳？"}
  h["S04.1 結束申辦並關聯退款追蹤"]
  i["S04.1 結束申辦，保留其他有效契約"]
  a --> b
  b -->|"可補正"| c
  b -->|"不承接"| f
  c --> d
  d -->|"完成"| e
  d -->|"未完成"| c
  f --> g
  g -->|"有"| h
  g -->|"無"| i
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S04.1 | 契約營運 | 定位阻塞項並進承接決定 | 一般角色只見中性限制，不呈現 AML 內部細節 |
| 2 | S04.2 | 授權承接人 | 判斷可補正或不承接 | 補正列明修正項；不可補正則不拖成永久等待 |
| 3 | S04.2 | 授權承接人 | 確認對客內容及已收款處理 | 禁止把已收款當作必須承接理由 |
| 4 | S04.1 | 系統 | 補正完成回原案重評，或結束本申辦 | 不承接且已收款連原筆交 UC-16，不建另一筆應收 |
| 5 | S04.1 | 客服 | 回覆此申辦結果與未受影響服務 | 保留原有仍有效契約與閱讀資格 |


**正常完成與交接：** 申辦不會卡在無期限模糊待辦；不承接仍追蹤款項去向。 內容更正交 UC-01、適合度交 UC-03、款項交 UC-16。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-04-B-E01 | 補正期間客戶變更服務選項 | 原版本不可直接核准 | 網站形成新版並重驗適合度及價格 | 原案版本鏈延續，必要條款重新同意 |
| UX5-UC-04-B-E02 | 已付款但不承接 | 顯示「不承接／款項處理中」 | 財會依原收款與契約處理退回 | 現金處理不改不承接結論，原有服務不受影響 |


**原件證據：** 待決原因、承接／不承接結論、對客通知、原款項與退款關聯。

**效益／品質：** 承接決策時效按已具判斷資料至決定計；不承接待款結清數單列，不能把退款未結視作服務仍有效。

正常案例 ID：`UX5-UC-04-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-04-C｜已具權益但網站開通未知或失敗

**來源：** [UC-04 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-04_Design.md)。**觸發：** 內部契約與權益有效，LegendFlow 尚未回可用結果或明確同步失敗。

```mermaid
flowchart TD
  a["S04.1 確認內部權益有效但網站待查"]
  b["S04.1 查詢原開通事件結果"]
  c{"原開通事件現在結果為何？"}
  d["S04.1 回補已完成的原回執"]
  e{"契約與權益現在是否仍有效？"}
  f["S04.1 安全恢復同一開通事件"]
  g["S04.1 核對網站可用後結案"]
  h["S04.1 維持待查，升級來源故障"]
  i["S04.1 停止失效權益的恢復工作"]
  a --> b
  b --> c
  c -->|"已完成"| d
  c -->|"確認未完成"| e
  c -->|"未知"| h
  h -->|"新查詢證據"| b
  d --> g
  e -->|"有效"| f
  e -->|"失效"| i
  f -->|"核對成功"| g
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S04.1 | 契約營運 | 確認內部有效權益與前台狀態兩欄 | 不能重設未付款或重簽來觸發開通 |
| 2 | S04.1 | 資訊維運 | 查詢原開通事件識別與外部結果 | 未知先查，不另建訂閱或再扣款 |
| 3 | S04.1 | 系統 | 外部已完成則回補可用證據 | 保留原完成時點與本地回補時點 |
| 4 | S04.1 | 資訊維運 | 確定未執行且仍有效，依安全條件重試同一業務命令 | 恢復前再驗契約未終止、版本未變 |
| 5 | S04.1 | 客服 | 核對會員可用並說明服務異常處理 | 需要補償的服務中斷交原案，不自動延長所有契約 |


**正常完成與交接：** 技術修復不製造重複契約、付款或錯誤恢復失效權益。 恢復後續 UC-08；若實際服務中斷衍生爭議，沿 UC-14 原案處理。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-04-C-E01 | 查原結果仍未知 | 顯示等待來源確認及下一次查詢計畫 | 維運保留原事件並升級故障 | 查明前禁止另一筆開通或收款 |
| UX5-UC-04-C-E02 | 恢復前契約已終止 | 顯示「不可恢復：權益已失效」 | 停止舊重試工作，按原終止結論處理 | 後續新訂閱必須新申辦，不重啟舊約 |


**原件證據：** 原開通事件、查詢回覆、執行與回補時點、恢復前權益判斷。

**效益／品質：** 開通技術恢復時間＝確認網站恢復可用時間－首次確認故障時間；保留實際故障及回補時點。重複訂閱／扣款另列事故，不以重試次數當產出。

正常案例 ID：`UX5-UC-04-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-04-D｜增購、續約與指定契約終止

**來源：** [UC-04 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-04_Design.md)。**觸發：** 客戶另選高階服務、下期續約，或提出某份契約終止。

```mermaid
flowchart TD
  a["S04.3 選定契約與並行／續約／終止類型"]
  b{"本次是否為指定契約終止？"}
  c["S04.3 核對新服務價金及客戶同意"]
  d{"客戶是否同意且新條件已具備？"}
  e["S04.1 按生效日新增或更新指定契約"]
  f["S04.1 關閉新申辦，原有效服務不變"]
  g["S04.3 核對終止通知及正式生效日期"]
  h["S04.1 截止指定權益，其他契約續行"]
  i["S04.3 分別交履約調整與原款退款"]
  a --> b
  b -->|"否"| c
  c --> d
  d -->|"同意且具備"| e
  d -->|"拒絕"| f
  d -->|"資料或條款待補"| c
  b -->|"是"| g
  g -->|"終止生效"| h
  h -->|"不等退款回執"| i
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S04.3 | 契約營運 | 選定本次作用契約及關係：並行、替換、續約或終止 | 預設不以會員級別單值覆蓋所有契約 |
| 2 | S04.3 | 契約營運 | 核對新條件及客戶同意／終止通知 | 並行增購建立獨立價金；新約拒絕不影響舊約 |
| 3 | S04.3 | 授權人員 | 確認生效日期及權益影響 | 指定終止依契約生效，不以退款成功當終止日期 |
| 4 | S04.1 | 系統 | 於生效日調整指定契約及重新彙總權益 | 保留其他契約仍授予的研究閱讀與服務 |
| 5 | S04.3 | 系統 | 將履約截止及退款依據交財會 | 預收／收入調整與退款出款獨立追蹤，不能因退款未知繼續認列未履約期間 |


**正常完成與交接：** 多契約可並行，價格與期間由客戶知悉；終止及退款兩條時間線正確。 交 UC-15 履約／收入調整及 UC-16 退款；成功升級歸因交 UC-12／獎金流程。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-04-D-E01 | 客戶不同意新價或升級 | 新申辦顯示拒絕，原有效契約不變 | 業務記錄本次商機結果，不記流失 | 原約到期再依真實續約結果計算留存 |
| UX5-UC-04-D-E02 | 退費執行待查 | 契約顯示已終止、退款待查兩種狀態 | UC-16 查原退款 | 查明款項僅更新財務結果，不改回終止日期 |
| UX5-UC-04-D-E03 | 新約服務期有空窗或重疊 | 顯示日期差異及重複價金影響 | 核對客戶同意與產品規則 | 修正新版條件後再生效，不以後台靜默改日期 |


**原件證據：** 客戶同意或終止通知、契約關係、前後權益、各生效時間及財會引用。

**效益／品質：** 續約率按原到期契約成熟 cohort 計；新約拒絕不算原客戶流失。終止權益落實時間與實際退款時間分開。

正常案例 ID：`UX5-UC-04-D-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_subscriptions.py`
- `tests/modules/contracts_entitlements/test_uat.py`
- `apps/admin/tests/subscriptions.mjs`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_subscriptions.py tests/modules/contracts_entitlements/test_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-SUBSCRIPTION/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-SUBSCRIPTION/`。本次沒有建立假 PASS 收據。

特別驗收：

- 正常自動續訂無銷售工作；付款未知查原款，既有有效服務不倒退。
- 升級未完成保留原服務；開通回執未知不重建 entitlement；客戶接受舊報價不能接新條件。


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
