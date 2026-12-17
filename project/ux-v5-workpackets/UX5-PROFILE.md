# UX5-PROFILE｜網站資料核對、更正與客戶 360

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P0**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

PR #127 已合併，完成收件摘要、版本比較及同頁待查控制；PR 自列的核對結論、收件佇列、原通知回執與跨工作階段流程仍由本任務承接。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex / Claude2（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-01-A、UC-01-B、UC-01-C、UC-01-D |
| 畫面模式 | S00.2、S01.1、S01.2 |
| 端到端鏈 | E2E-01、E2E-06、E2E-07 |
| 缺口索引 | UXG-02、UXG-13 |

### 既有實作與重用入口

- [apps/admin/src/features/customer_identity_application/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/customer_identity_application/)
- [apps/api/src/modules/customer_identity_application/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/customer_identity_application/)
- [apps/api/src/modules/kyc_suitability/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/kyc_suitability/)
- [tests/modules/customer_identity_application/traceability.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tests/modules/customer_identity_application/traceability.md)
- [apps/admin/src/screens/onboarding.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/onboarding.tsx)
- [apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx)
- [apps/admin/src/features/customer_identity_application/api.ts](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/customer_identity_application/api.ts)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| observed_gap | #127 接回表逐步明列：沒有待核對收件佇列 API、原始答案與原件取用、必要人工核對命令及有效 Profile 結論投影。 |
| observed_gap | 更正通知沒有 GET 原通知回執、跨登入／跨分頁未結要求；只重讀收件不能證明通知成功或可重送。 |
| observed_gap | 同步調查子工作、源檔損壞與本地同步錯誤權威區別、單筆申辦取消關聯、合併影響表與本人驗證仍缺。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-PROFILE-W01 | 補權威待核對收件清單、逐題原答案、文件可讀來源與制度所需審查項；從我的工作進同一客戶 360，不能要求營運手輸來源 ID 才能工作。 |
| UX5-PROFILE-W02 | 補對固定 Profile 版的人工核對／必要獨立覆核命令及結案讀回，讓 UC-03/04 使用正式結果；新版本令舊待送結論失效。 |
| UX5-PROFILE-W03 | 同步缺漏建立 UC-21 技術子工作，驗原 event/file/hash 後回原核對位置；確認源檔損壞才送網站更正，後台不代客上傳。 |
| UX5-PROFILE-W04 | 更正要求支援跨工作階段查原案、待結要求去重、通知原筆 GET；不能從 Profile 有更新推定通知已送達或允許再送。 |
| UX5-PROFILE-W05 | 疑似重複身分需本人證據、契約／款項影響表及異人覆核；同電話或 email 不合併，取消只影響指定申辦。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S01.1 待核對收件清單→Customer 360 固定 Profile 版本→逐題／原件唯讀核對→必要獨立覆核→寫入可供 UC03/04 引用的結論。
- S01.2 更正選項從原版本欄位產生，版本化通知預覽＋原要求 GET 查詢；未結要求由伺服器去重，重新登入仍能恢復原案。
- 同頁分流同步調查至 UC21，恢復後返回原核對；身分合併列契約、款項、權益與授權影響，衝突未明不放行。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S00.2 客戶 360：同一客戶的工作上下文 | 把契約、會員權益、研究交付、服務、商機與款項關聯回同一個人；不再維護分離CRM主檔。 | 開啟關聯案件；查看契約與權益；建立具體需求 |
| S01.1 客戶 360：資料核對模式 | 判斷收到的是可用資料、內容問題，或技術缺漏。 | 完成本次核對；提出更正要求；轉同步調查 |
| S01.2 資料更正要求與重複身分判定抽屜 | 把待處理事項一次說清楚，避免來回補件或錯誤合併。 | 送出更正要求；送出身分判定；儲存草稿 |


既有可查路由：`/customers`、`/customers/:id`、`/applications`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-01-A｜完整註冊資料到達與必要核對

**來源：** [UC-01 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-01_Design.md)。**觸發：** 網站已完成必填驗證並產生完成事件；後台收到同一版本。

```mermaid
flowchart TD
  a["S01.1 接收網站已完成的資料版本"]
  b{"事件版本與文件來源是否一致？"}
  c["S01.1 自動檢核並集中必要人員核對"]
  d{"核對時資料版本仍為最新版？"}
  e["S01.1 保存可用 Profile 與核對依據"]
  f["S01.1 隔離同事件內容衝突待來源釐清"]
  g["S01.1 保留草稿並重新比較新版本"]
  a --> b
  b -->|"一致"| c
  b -->|"衝突"| f
  f -->|"來源送回可驗證版本"| a
  c --> d
  d -->|"是"| e
  d -->|"否"| g
  g -->|"重做受影響核對"| c
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S01.1 | 系統 | 驗證事件與附件清單，關聯網站帳號 | 相同事件去重；來源與接收時間分開保存 |
| 2 | S01.1 | 系統 | 執行欄位、授權、文件與身分一致性檢查 | 正常機械檢核不新增逐項人工關卡 |
| 3 | S01.1 | 指定審查／覆核人 | 依現行制度檢閱資料及例外；按「完成本次核對」 | 只有制度要求的人工審查集中進此頁；簽名歸屬該版本 |
| 4 | S01.1 | 系統 | 保存有效 Profile 與核對結論 | 更新承接條件摘要；不等同已簽約、已付款或已開通 |


**正常完成與交接：** 產生有來源、版本與必要審查依據的有效客戶資料。 交 UC-03 評估及 UC-04 承接引用；無疑點不另建補件工作。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-01-A-E01 | 同 event ID 帶入不同內容 | 隔離衝突，禁止覆蓋既有資料 | 來源系統及維運確認正確版本 | 取得可驗證新版後重走接收檢核；保留衝突原件 |
| UX5-UC-01-A-E02 | 核對中客戶提交新版 | 「資料已更新，請檢視差異」；送出失效 | 審查人保留草稿後比較新舊 | 對新版重新作結論，不把舊結論自動搬過去 |


**原件證據：** 來源事件、附件清單、檢核規則版本、必要人員核對結論與時間。

**效益／品質：** 首次可用資料時間＝網站完成至有效 Profile 產生；系統傳輸、等待人員各自拆分，不把傳輸失敗算客戶補件。

正常案例 ID：`UX5-UC-01-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-01-B｜網站有檔案但後台未同步

**來源：** [UC-01 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-01_Design.md)。**觸發：** 網站完成事件附文件識別；本地取得失敗或 checksum 不符。

```mermaid
flowchart TD
  a["S01.1 檢視網站提交與本地缺檔差異"]
  b{"網站原文件是否存在且可閱讀？"}
  c["S01.1 轉資訊修復原文件同步"]
  d{"原文件版本與校驗是否相符？"}
  e["S01.1 原案件恢復資料核對"]
  f["S01.2 要求客戶更正損壞源檔"]
  g["S01.1 來源未知保留待查狀態"]
  a --> b
  b -->|"是"| c
  b -->|"確認損壞"| f
  b -->|"尚未知"| g
  g -->|"查明原來源"| b
  c --> d
  d -->|"相符"| e
  d -->|"不相符，禁止放行"| c
  f -->|"網站提交新版"| a
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S01.1 | 契約營運 | 開啟附件狀態，點「查來源證據」 | 顯示網站提交成功、來源版本及本地錯誤 |
| 2 | S01.1 | 契約營運 | 按「轉同步調查」 | 沿原資料案件產生資訊子工作，狀態等待技術修復 |
| 3 | S01.1 | 資訊維運 | 查原事件／原檔並修復傳輸 | 不能以新人工上傳檔取代來源；處理權限限技術 metadata |
| 4 | S01.1 | 系統 | 重新驗證原檔及版本，解除技術阻塞 | 回到原核對位置，不重新要求客戶填整份資料 |


**正常完成與交接：** 同步問題由系統處理，真正內容問題才由客戶更正。 同步修復返回原核對人；僅源檔損壞才交客戶更正流程。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-01-B-E01 | 來源服務暫無回覆 | 「來源待查」，保留既有提交證據 | 維運按核定重試策略查原事件 | 恢復後驗 hash、大小、版本，再恢復核對 |
| UX5-UC-01-B-E02 | 來源確認文件本身無法閱讀 | 改列內容待更正，不再技術重試 | 轉 S01.2 向客戶要求這一項重新提交 | 客戶於網站提交新版本；原損壞檔與技術調查保留 |


**原件證據：** 網站提交證據、原文件 ID、校驗結果、修復前後時間與責任單位。

**效益／品質：** 同步恢復時間＝確認可用至發現技術缺漏；重複索取率＝誤向已提交客戶要求相同文件件數／此類技術案件數。

正常案例 ID：`UX5-UC-01-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-01-C｜資料不一致更正及重審

**來源：** [UC-01 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-01_Design.md)。**觸發：** 原文件可讀，但姓名、日期、問卷答案等具體項目有矛盾。

```mermaid
flowchart TD
  a["S01.1 標記原始答案中的具體矛盾"]
  b["S01.2 預覽並送出網站更正要求"]
  c{"客戶回覆是否形成正式資料新版？"}
  d["S01.1 比對新版與受影響結論"]
  e{"內容矛盾是否已經釐清？"}
  f["S01.1 完成新版核對並繼續申辦"]
  g["S01.2 保留原要求補充更正說明"]
  h["S01.2 取消此次申辦，保留其他契約"]
  a --> b
  b --> c
  c -->|"已提交新版"| d
  c -->|"僅訊息"| g
  c -->|"取消"| h
  g -->|"再次回覆"| c
  d --> e
  e -->|"是"| f
  e -->|"否"| g
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S01.1 | 審查人 | 選取矛盾欄位並提出更正 | 帶入原答案，不提供後台修改欄位 |
| 2 | S01.2 | 審查人 | 填原因、可接受修正方式，預覽對客要求 | 合併同案未結要求，避免多個部門各自索取 |
| 3 | S01.2 | 審查人 | 按「送出更正要求」 | 網站出現待更正事項，內部變等待客戶 |
| 4 | S01.1 | 系統／審查人 | 收到客戶網站新版後比對受影響項目 | 無關已核對項目保留；受影響結論需重新核對 |
| 5 | S01.1 | 審查人 | 完成新版核對或說明仍不接受原因 | 關閉已解項目，不以有新附件就自動通過 |


**正常完成與交接：** 原資料及修正版可追溯；只有經核對的最新版本影響後續承接。 完成後續 UC-03；取消僅回 UC-04 結束該申辦。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-01-C-E01 | 客戶只回覆訊息未改網站原資料 | 顯示收到回覆，但原欄位仍有矛盾 | 回原要求補充精確指引，客服不可代客修改 | 正式新版到達才重審；對話保留作背景 |
| UX5-UC-01-C-E02 | 客戶取消本次申辦 | 停止此申辦的更正追蹤 | 記錄取消原因與對客回覆 | 不刪客戶歷史，也不自動終止其他有效契約 |


**原件證據：** 每版項目清單、送出通知、網站更正、核對結論與取消記錄。

**效益／品質：** 更正回合數以同一更正要求的客戶正式提交次數計；技術重送不計一次補件。首次清楚說明率＝一次提交後解決案件／完成內容更正案件。

正常案例 ID：`UX5-UC-01-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-01-D｜疑似重複註冊與主檔關聯

**來源：** [UC-01 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-01_Design.md)。**觸發：** 新網站帳號與既有客戶識別有部分相同；可能為本人重註冊或不同人共用聯絡資料。

```mermaid
flowchart TD
  a["S01.1 收到疑似重複身分提示"]
  b["S01.2 核對本人驗證與既有主檔"]
  c{"可確認為同一個人嗎？"}
  d["S01.2 覆核契約與資料關聯影響"]
  e["S01.1 關聯既有客戶並恢復核對"]
  f["S01.1 建立獨立客戶，不移用資料"]
  g["S01.2 請客戶完成核定身分釐清"]
  h{"影響物件是否已能正確歸屬？"}
  a --> b
  b --> c
  c -->|"同一人"| d
  c -->|"不同人"| f
  c -->|"未確定"| g
  g -->|"補回身分證據"| b
  d --> h
  h -->|"是"| e
  h -->|"否，逐項釐清"| d
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S01.1 | 系統 | 產生疑似重複提示 | 不自動合併，也不讓新帳號取得另一人的資料 |
| 2 | S01.2 | 授權營運 | 開身分比對模式核對驗證證據 | 聯絡欄位相同僅作線索；完整身分資料按權限 |
| 3 | S01.2 | 授權營運 | 選「確認為既有客戶」或「不同客戶」並填依據 | 兩個已存在主檔需合併時另顯契約、款項、授權、權益影響表 |
| 4 | S01.2 | 獨立覆核人 | 審核敏感關聯／合併決定 | 禁止把兩人的授權或 AML 結論搬為同一人 |
| 5 | S01.1 | 系統 | 完成經確認的帳號關聯，回原資料核對 | 歷史 customer ID 與證據引用保留，其他人資料不外露 |


**正常完成與交接：** 相同本人只有一致主檔脈絡，不同人不因共用聯絡資料被錯誤合併。 關聯完成回核對；無疑點者不另生服務／業務工作。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-01-D-E01 | 仍無法確認同一身分 | 「身分待釐清」；停止本次新承接 | 客戶在網站走核定身分驗證流程 | 新證據交原覆核；不以員工勾選取代本人驗證 |
| UX5-UC-01-D-E02 | 兩主檔有相互矛盾契約／資金 | 影響表標紅，禁止一鍵合併 | 交資料責任人及相應財會／法遵處理 | 完成逐項歸屬決定才合併；錯誤合併採受控更正，不刪舊關聯 |


**原件證據：** 比對依據、判定理由、覆核人、受影響物件與前後關聯。

**效益／品質：** 重複主檔率以核實同一自然人且重複主檔數計；錯誤合併件數單列，不能用合併速度獎勵低品質判定。

正常案例 ID：`UX5-UC-01-D-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_profile.py`
- `tests/modules/customer_identity_application/test_uat.py`
- `tests/modules/customer_identity_application/test_ui_contract.py`
- `qa/test_ux_v5_foundation.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_profile.py tests/modules/customer_identity_application/test_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-PROFILE/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-PROFILE/`。本次沒有建立假 PASS 收據。

特別驗收：

- 網站已上傳但本地不可讀，只能查原檔／技術調查；無後台上傳或代改答案。
- 新版在審查中到達，保留意見但重新核對新版；通知逾時重新登入只查原筆，不再發另一要求。
- 不同人共用電話不自動合併；原申辦取消不停止其他有效契約。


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
