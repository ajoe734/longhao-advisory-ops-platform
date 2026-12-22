# UX5-AML｜AML 例外比對、EDD 與受限申報

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有受限 AML 案件、調查、EDD 與隔離控制；S17.3申報決策／提交／原回執工作模式仍缺，四條流程需完整驗收。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Claude / Codex2（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-17-A、UC-17-B、UC-17-C、UC-17-D |
| 畫面模式 | S17.1、S17.2、S17.3 |
| 端到端鏈 | E2E-01、E2E-06、E2E-07 |
| 缺口索引 | UXG-11、UXG-14、UXG-16 |

### 既有實作與重用入口

- [apps/admin/src/features/aml_cft/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/)
- [apps/api/src/modules/aml_cft/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/aml_cft/)
- [qa/test_ux_v4_aml.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_aml.py)
- [apps/admin/src/features/aml_cft/Screens.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/Screens.tsx)
- [apps/admin/src/features/aml_cft/AmlWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/AmlWorkbench.tsx)
- [apps/admin/src/features/aml_cft/CheckStatusPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/CheckStatusPanel.tsx)
- [apps/admin/src/features/aml_cft/api.ts](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/aml_cft/api.ts)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| observed_gap | 可操作的 case form 只有 record_investigation/request_edd/escalate 與 approve/deny/request_information；record_filing_reference 僅歷史標籤，未見 S17.3 申報判斷／準備／提交／原申報回執恢復模式。 |
| verification_gap | 申報、限制與解除須各自記精確範圍／有效日及外部／下游生效結果；一般工作台零受限細節須用真角色入口核驗。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-AML-W01 | 正常自動檢核不另造每戶人工管理工作；命中、補查或申報需要授權人判斷才進受限佇列。 |
| UX5-AML-W02 | 比對依據、名單版、同名排除與EDD證據只限專責角色；業務／客服僅收到中性服務限制及聯絡責任。 |
| UX5-AML-W03 | 核決依據及必要覆核綁案件版；查無、供應商失聯與真正命中分開，不把未知改通過。 |
| UX5-AML-W04 | 申報草稿、核定、送出、原筆回執及保存隔離；通知文案、客戶360、全域搜尋與匯出均不帶申報內容。 |
| UX5-AML-W05 | 限制解除需專責判定與當下有效條件，不因技術重試成功自動解除全部契約限制。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S17.1 保留正常自動留結果、只將命中／未知／週期例外送專責；S17.2 可指定證據缺項與期限回同案。
- S17.3 建是否申報的決策與依據、核決、受控提交/人工證據、原申報回執；unknown不當成功也不重申報。
- 限制／解除以明確客戶服務／款項範圍呈現，異人核定後查下游實際生效，保留原限制歷史。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S17.1 AML例外與命中比對工作頁 | 只有需要人工判斷的例外進工作區，辨識誤判及需加強審查事項。 | 提出排除／升級建議；要求釐清；查原檢核 |
| S17.2 EDD調查與關係處置 | 蒐集必要加強審查證據，決定可否承接、維持或限制特定關係。 | 送主管核決；退回補證；執行核定處置 |
| S17.3 受限申報、留存與後續覆核 | 分離可疑判斷、核決、外部申報與後續追蹤，保護申報機密。 | 送申報核決；提交核准版本；查原申報／回存回執；完成受限結案 |


既有可查路由：`/aml/cases`、`/aml/cases/:id`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-17-A｜建立關係與週期／名單更新的自動檢核及例外

**來源：** [UC-17 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-17_Design.md)。**觸發：** 客戶註冊資料驗證、業務關係建立、必要資料變更或核定複核週期／名單版本更新。

```mermaid
flowchart TD
  a["S17.1 接收關係或週期檢核事件"]
  b{"S17.1 必要資料與provider可用？"}
  c["S17.1 補資料或查原檢核"]
  d{"S17.1 是否存在命中或矛盾？"}
  e["S17.1 自動保存正常結果"]
  f["S17.1 專責比對並提出建議"]
  g["S17.2 主管核決或轉EDD"]
  h["S17.1 回傳中性業務狀態"]
  a --> b
  b -->|"否"| c
  c -->|"補足"| b
  b -->|"是"| d
  d -->|"無"| e
  d -->|"有"| f
  f --> g
  g -->|"退回補證"| f
  g -->|"核定"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S17.1 | 系統 | 對核定必要資料執行適用檢核 | 無異常自動留存，後台無人工通過站 |
| 2 | S17.1 | AML承辦 | 只接收命中、矛盾或無法完成的例外 | 查看真實差異與規則版本 |
| 3 | S17.1 | AML承辦 | 提出排除誤判或進EDD建議 | 需要主管覆核者送核；不能以未找到資料當已排除 |
| 4 | S17.2 | 主管 | 核定業務中性狀態 | UC-04接收承接必要狀態，不取得命中內容 |


**正常完成與交接：** 正常自動留存，例外有專責處理，業務只見必要中性結果。 UC-04承接；UC-17-B EDD；UC-21 provider事故。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-17-A-E01 | provider失敗或資料缺失 | 未完成檢核，不能顯示通過 | 查原檢核／要求客戶在前台補正／轉同步事故 | 補足後用當時有效版本重檢，原失敗歷程保留 |
| UX5-UC-17-A-E02 | 週期檢核發現新風險 | 與原核定結果並排 | 轉EDD並依核定政策處理受影響範圍 | 新核決決定維持或變更，不回改歷史檢核 |


**原件證據：** 觸發來源、輸入版本、名單版本、結果及人工核決。

**效益／品質：** 自動完成率＝無人工介入且完成必要檢核事件／全部應檢核事件；服務中斷不可算無命中。；命中誤判率與例外處理工時分開，不以少申報當績效。

正常案例 ID：`UX5-UC-17-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-17-B｜第三人付款／異常退款的EDD與分層處置

**來源：** [UC-17 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-17_Design.md)。**觸發：** 財會原交易出現核定應調查的付款人、退款路徑或其他異常。

```mermaid
flowchart TD
  a["S17.1 原財務異常連到受限案"]
  b{"S17.2 必要關係與來源可核實？"}
  c["S17.2 對客提出中性補證要求"]
  d["S17.2 比對新增證據及原款"]
  e{"S17.2 主管決定維持或分層限制"}
  f["S17.2 設定限制範圍與解除條件"]
  g["S17.3 必要申報另由專責處理"]
  h["S17.2 回傳核定中性處置"]
  a --> b
  b -->|"否"| c
  c -->|"補件到達"| d
  d --> b
  b -->|"是／無法完成已呈核"| e
  e -->|"需限制"| f
  e -->|"可維持"| h
  f -->|"需申報判斷"| g
  f -->|"處置生效"| h
  g -->|"不洩漏申報"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S17.1 | AML承辦 | 從原付款進受限案件，檢視實際異常 | 仍使用同一客戶、契約與原款 |
| 2 | S17.2 | AML承辦 | 列必要問題及對客中性補證請求 | 客戶經網站提供；不在客服訊息寫可疑申報 |
| 3 | S17.2 | AML承辦 | 核對付款關係及來源，建議特定限制或維持 | 不能因單一規則命中直接下結論 |
| 4 | S17.2 | 主管 | 核決是否可承接／收退款或需其他處置 | 只對適用範圍發中性狀態，必要時連申報流程 |


**正常完成與交接：** 財務異常得到適當調查及限縮處置，正常其他服務不被任意牽連。 UC-16按核准路徑退款；UC-17-C必要受限申報；UC-04只收中性結論。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-17-B-E01 | 客戶未補證／前後矛盾 | 缺口逐項呈現，待辦保留 | 退回具體項目，由主管依政策決定無法完成審查之後續 | 取得可信證據再核決；業務不能解除限制 |
| UX5-UC-17-B-E02 | 退款要求轉第三人帳戶 | 受款方式鎖待驗證 | 原退款案保持不重建，依政策驗證合法替代路徑 | 核准後回原S16.2，不增加第二筆退款 |


**原件證據：** 原款、補證請求、新舊證據、風險理由、核決與解除條件。

**效益／品質：** EDD處理時間及逾期原因；補證等待與內部工時分開。；同一事件重複派案率及錯誤擴大限制件數。

正常案例 ID：`UX5-UC-17-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-17-C｜可疑事項判斷、核決、外部申報及補正

**來源：** [UC-17 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-17_Design.md)。**觸發：** 調查出現需要專責判斷的事實；不因業務收入高低改變適用標準。

```mermaid
flowchart TD
  a["S17.3 整理事實及適用申報依據"]
  b{"S17.3 主管是否核定精確版本？"}
  c["S17.3 退回補足事實並重核"]
  d["S17.3 依核定通路提交申報"]
  e{"S17.3 回執明確且無待補正？"}
  f["S17.3 查原提交或製作補正版本"]
  g["S17.3 設定後續處置與保存"]
  h["S17.3 受限結案並保護案情"]
  a --> b
  b -->|"否"| c
  c -->|"新版"| b
  b -->|"是"| d
  d --> e
  e -->|"否"| f
  f -->|"回執／補正完成"| e
  e -->|"是"| g
  g --> h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S17.3 | AML專責 | 整理事實、適用依據與附件，提出建議 | 引用原證據並顯示適用申報時限來源 |
| 2 | S17.3 | AML主管 | 核決申報或其他處置 | 退回時指出缺漏，不抹去原判斷 |
| 3 | S17.3 | 授權申報人 | 在核定通路提交精確核准版本 | 有直連才取API回執；人工申報則回存受控收件證明 |
| 4 | S17.3 | AML專責 | 處理補正及後續監測安排 | 回執、關係處置、保存與後續工作皆確定才結案 |


**正常完成與交接：** 申報與處置可追、機密不外洩、未知結果有責任人。 必要後續監測留受限工作區；一般CRM不新增申報標籤。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-17-C-E01 | 核決退回 | 標出缺漏事實與矛盾 | 承辦補充新版本再送主管 | 保留原版，不自動延長適用法定時限 |
| UX5-UC-17-C-E02 | 外部申報未取得回執／要求補正 | 顯示待查或補正，不能寫成功結案 | 查原提交；按指定欄位補正並重新核准 | 取得接收證明及後續處置後完成，保密不變 |


**原件證據：** 核決版本、提交識別、外部回執、補正鏈、後續計畫。

**效益／品質：** 依適用期限完成且有回執之申報／應申報案件；不以申報件數多寡獎懲。；重工來自資料錯誤與外部補正要求分列。

正常案例 ID：`UX5-UC-17-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-17-D｜新證據複核、解除限制與證據留存

**來源：** [UC-17 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-17_Design.md)。**觸發：** 後續新資料、核定複核日或風險事件到達；結案不代表刪除原證據。

```mermaid
flowchart TD
  a["S17.1 原案建立新證據複核"]
  b{"S17.2 是否滿足原解除條件？"}
  c["S17.2 退回補證並維持必要限制"]
  d["S17.2 主管核定新處置範圍"]
  e{"S17.2 中性處置同步成功？"}
  f["S21.2 查原核決事件並恢復同步"]
  g["S17.3 保存原歷史與後續週期"]
  h["S17.2 生效結果可核對"]
  a --> b
  b -->|"否"| c
  c -->|"新證據"| b
  b -->|"是"| d
  d --> e
  e -->|"否"| f
  f -->|"原事件恢復"| e
  e -->|"是"| g
  g --> h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S17.1 | 系統／專責 | 在原受限案下建立關聯複核 | 帶入原限制範圍、理由與解除條件 |
| 2 | S17.2 | AML專責 | 比對新證據是否滿足解除條件 | 不能只因客戶催促或續約價值高而解除 |
| 3 | S17.2 | 主管 | 核定維持、限縮或解除特定限制 | 產生新生效事件，不改原歷史 |
| 4 | S17.3 | 專責 | 更新下一次檢核與保存狀態 | 法定保存或調查保全未滿時不能因一般刪除請求直接清除 |


**正常完成與交接：** 限制與解除都有依據、適當範圍與生效結果。 UC-04或UC-16接中性變更；UC-21處理同步失敗。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-17-D-E01 | 資料仍過期或不足 | 顯示原解除條件未滿足 | 退回具體補證，維持原核定範圍 | 新證據到達重核，不讓業務覆寫 |
| UX5-UC-17-D-E02 | 解除事件同步失敗 | AML已核決與業務尚未更新分開 | 連UC-21查原事件與重播同一核決 | 同一版本同步後核對受影響權益，原限制歷史保留 |


**原件證據：** 原核決、新證據、解除核決、同步回執及保存理由。

**效益／品質：** 到期複核完成率；錯誤解除與超範圍限制分列。；受限資料未授權曝光件數與調閱完整率。

正常案例 ID：`UX5-UC-17-D-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_aml.py`
- `tests/modules/aml_cft/test_uat.py`
- `apps/admin/tests/aml-status-export.test.mjs`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_aml.py tests/modules/aml_cft/test_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-AML/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-AML/`。本次沒有建立假 PASS 收據。

特別驗收：

- 一般業務、客服、維運在搜尋、通知與匯出均不能看到命中／申報內容。
- provider無回覆顯unknown非clear；查明後回原案，對客更正通知不洩漏申報。
- 財務異常保留原款項，不無故停掉其他正常服務。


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
