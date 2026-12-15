# UX5-DELIVERY｜逐會員交付工作台與更正撤回

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P0**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有發布、逐人交付與回執；共用研究的存取條件須與個別建議交付分離，並完成更正／撤回及歷史深連結驗收。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION、UX5-RESEARCH |
| 業務子流程 | UC-08-A、UC-08-B、UC-08-C、UC-08-D |
| 畫面模式 | S08.1、S08.2 |
| 端到端鏈 | E2E-02、E2E-04、E2E-07 |
| 缺口索引 | UXG-06、UXG-13 |

### 既有實作與重用入口

- [apps/admin/src/features/legendflow_delivery/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/legendflow_delivery/)
- [apps/admin/src/features/publication/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/publication/)
- [apps/admin/src/screens/research.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/research.tsx)
- [apps/api/src/modules/publication/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/publication/)
- [apps/api/src/modules/legendflow_delivery/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/legendflow_delivery/)
- [apps/admin/src/features/legendflow_delivery/DeliveryMonitor.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/legendflow_delivery/DeliveryMonitor.tsx)
- [apps/admin/src/features/legendflow_delivery/RedriveReconciliation.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/legendflow_delivery/RedriveReconciliation.tsx)
- [apps/admin/src/features/publication/CorrectionWorkspace.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/publication/CorrectionWorkspace.tsx)
- [apps/api/src/modules/legendflow_delivery/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/legendflow_delivery/service.py)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| observed_gap | M09 request_member_report_access 以該會員未過期 delivery 為 eligibility；get_member_feed 同樣由 delivery 搜尋。這不是 UC08-D 要求的全體合格會員共用研究庫，研究取用不該必須收到該訊號。 |
| observed_gap | CorrectionWorkspace 目前靠填已存在 replacement publication/report ID 連結；v5 需要從原發布件發起、更正回原研究形成新版、簽後回原受影響交付。 |
| verification_gap | 內部可預覽公開／私密範圍並連確切可讀報告，對外會員頁交 LegendFlow，不自行新增閱讀器。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-DELIVERY-W01 | 驗共用正式研究：合資格會員不因會員價格等級或未收到某一則私人建議而無法閱讀；個別配置／持倉資料仍依本人權限。 |
| UX5-DELIVERY-W02 | S08.1 按會員／通路分出送出、送達、未知、失敗、停止與已讀；不能以整份發布綠勾取代逐受眾結果。 |
| UX5-DELIVERY-W03 | 交付前檢查確切 report-version 連結可讀及當下權益；未可讀不得先發訊號。未知先查原筆，明確可重試只選失敗對象。 |
| UX5-DELIVERY-W04 | 更正建立新版回研究簽署，撤回保留原版與影響人；原 URL 的歷史版、更新提示、私密隔離及通知部分恢復都要驗。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S08.1 分清共用研究可讀資格與個別建議受眾；以正式 report_version 分類公開範圍，建立本 repo provider 契約與 adapter。
- S08.1 每收件人顯示送出／受理／送達／已讀，不把閱讀等於成交；只重送確定失敗且仍適用者。
- S08.2 發起更正／撤回列影響清單，帶原報告回 RESEARCH，簽後自動關聯更正鏈並追各通路撤回回執。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S08.1 發布詳情與逐會員交付工作台 | 找出哪些應收到的會員尚未得到正確建議，以及缺在什麼階段。 | 查原交付；重試已確認失敗項；發起更正／撤回 |
| S08.2 更正／撤回與研究連結查核模式 | 修正真實問題、通知受影響會員，同時保留原本發生的事實。 | 停止待送並建立修訂；核准撤回；查核連結 |


既有可查路由：`/deliveries`、`/publications/:id`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-08-A｜共用研究發布後，依不同權益交付建議

**來源：** [UC-08 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-08_Design.md)。**觸發：** 已簽研究版本可讀；模型訂閱者或唯一專屬會員的建議已確認。

```mermaid
flowchart TD
  a["S08.1 正式報告已可讀"]
  b["取得明確受眾與建議"]
  c{"當前權益及建議時效有效？"}
  d["停止該筆，顯示原因"]
  e["修權益後再驗時效"]
  f["交付建議＋確切報告連結"]
  g{"回執確定送達？"}
  h["送達，已讀另計"]
  i["UC-08-B 查原delivery"]
  a --> b
  b --> c
  c -->|"否"| d
  d -->|"可修正"| e
  e --> c
  c -->|"是"| f
  f --> g
  g -->|"是"| h
  g -->|"待查／失敗"| i
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S08.1 | 系統 | 取得已確認受眾範圍 | 模型依訂閱快照；專屬只取唯一會員 |
| 2 | S08.1 | 系統 | 送前核對權益與內容時效 | 重驗契約權益、本人映射、適用資料目的、已知重大Profile變更與時效；失效／撤回只停受影響項，其他合法項持續 |
| 3 | S08.1 | 系統 | 交付建議與確切報告連結 | 共用報告可由各有效會員閱讀；私密附註不進共用庫 |
| 4 | S08.1 | 營運 | 處理真實失敗或待查 | 正常成功不用逐筆點通過 |
| 5 | S00.2 | 客服／業務 | 在客戶上下文查詢交付 | 受理、送達、已讀及會員自報採納分別呈現 |


**正常完成與交接：** 每個有效應收對象取得正確建議與研究版本，其他會員不暴露私密資料。 交付成功無人工新案；實際問題才進 UC-14 或 UC-21。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-08-A-E01 | 一位會員已終止權益 | 停止該筆並留原因 | 若狀態錯誤先修 UC-04 原權益 | 恢復後重驗內容時效；不直接補過期買賣訊號 |
| UX5-UC-08-A-E02 | 私人待發建議依據的資料用途已撤回或Profile重大變更 | 停止該私人項，保留已簽歷史，不把新資料補進舊版 | 回S09.2核對授權範圍、S10.1重新評估適用性 | 形成有效新判斷後才新確認並交付；共同研究權益與無關契約不自動終止 |


**原件證據：** 確切報告、建議、受眾政策、權益時點、逐筆回執及版本。

**效益／品質：** 有效交付率＝期限內送達的有效應收筆數／送前確認應交付筆數；停止筆數另列，不能刪分母掩蓋漏送。

正常案例 ID：`UX5-UC-08-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-08-B｜部分交付失敗或未知，查原筆後恢復

**來源：** [UC-08 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-08_Design.md)。**觸發：** 同一發布件有人成功、有人確定失敗、有人結果未知。

```mermaid
flowchart TD
  a["S08.1 篩選未知與失敗"]
  b["查詢原delivery"]
  c{"原筆確定結果？"}
  d["已送，補回原回執"]
  e["未知，繼續待查"]
  f{"明確失敗：權益時效仍有效？"}
  g["安全重試原交付"]
  h["過期停止，轉新建議評估"]
  a --> b
  b --> c
  c -->|"已送"| d
  c -->|"未知"| e
  e --> b
  c -->|"未送"| f
  f -->|"有效"| g
  g -->|"取得回執"| b
  f -->|"無效"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S08.1 | 營運 | 篩選待查項 | 成功項不再加入恢復批次 |
| 2 | S08.1 | 營運／系統 | 查詢原delivery | 查明已送則補回執，未明仍等待 |
| 3 | S08.1 | 營運 | 選明確失敗項安全重試 | 重驗當前權益、契約、私人會員映射／資料目的／Profile及時效；任何已撤回限制不因重試而繞過 |
| 4 | S08.1 | 系統 | 顯示恢復結果 | 原delivery lineage 保存，回到原篩選條件 |


**正常完成與交接：** 同件可部分恢復，不重複推送成功或不明結果。 時效問題交 UC-06，整合故障交 UC-21，結果補回原交付。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-08-B-E01 | 已確定失敗但建議已過期 | 顯示過期，不啟用重送 | 分析師決定是否需要新的當前建議 | 新建議重新審查；原漏送仍保留缺失紀錄 |
| UX5-UC-08-B-E02 | 會員未讀但已送達 | 不得列為技術失敗 | 需要關懷依核定服務規則另評估 | 不為提高已讀率無限重送 |


**原件證據：** 原delivery、查詢與重試回執、時效驗證及排除原因。

**效益／品質：** 首次送達時間、unknown停留時間、恢復後重複通知率；重試成功不覆寫原失敗時點。

正常案例 ID：`UX5-UC-08-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-08-C｜已發布內容更正、撤回與受影響通知

**來源：** [UC-08 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-08_Design.md)。**觸發：** 分析師或來源事件指出已發報告／建議的重大錯誤或失效。

```mermaid
flowchart TD
  a["S08.2 影響範圍評估"]
  b["停止受影響未送項"]
  c{"處置是更正或撤回？"}
  d["S06.1 新版研究與簽署"]
  e["撤回核准與原版標記"]
  f["通知原受影響會員"]
  g{"通知確定送達？"}
  h["查原通知／安全重試"]
  i["保存完整歷史與通知結果"]
  a --> b
  b --> c
  c -->|"更正"| d
  c -->|"撤回"| e
  d -->|"新版成功"| f
  e --> f
  f --> g
  g -->|"否"| h
  h --> g
  g -->|"是"| i
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S08.2 | 授權分析師 | 列出影響範圍 | 找原版本、下游建議、已收到者與待送者 |
| 2 | S08.2 | 有權角色 | 停止受影響待送 | 按核定權限緊急停止，不等錯誤繼續發完 |
| 3 | S08.2 | 分析師 | 選擇更正或撤回 | 更正回研究形成新版；撤回需理由、範圍與通知 |
| 4 | S07.1 | 分析師 | 新版本實質檢視及簽署 | 修訂成功自動發布，原件不覆寫 |
| 5 | S08.2 | 營運／系統 | 通知原受影響會員並追蹤 | 依原受影響交付及合法必要通知目的發送，含已終止服務者；不套新建議的現付費門檻，私人內容仍限原本人。通知與原訊號回執分開，無新促銷或新建議。 |


**正常完成與交接：** 所有受影響內容與人可追溯，修訂及撤回不消失原始事實。 UC-06/07 新版；UC-20 可取含缺失當時狀態的證據。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-08-C-E01 | 新版本尚未簽署或通知失敗 | 顯示處理中與未通知清單 | 未簽回研究；通知失敗查原通知再安全恢復 | 不以後補報告把原本無依據的時間倒改正常 |
| UX5-UC-08-C-E02 | 撤回後又認為可用 | 原撤回維持歷史 | 重新形成新決策與研究版本再審查 | 不是按恢復就把原撤回紀錄刪除 |
| UX5-UC-08-C-E03 | 原受影響會員已終止付費服務 | 更正／撤回必要通知仍列原影響名單，不標一般無權益停止 | 以原交付引用與合法通知目的確認聯絡路徑；私人資料仍核本人 | 追蹤更正通知回執，不重開訂閱、不贈送新的交易訊號 |


**原件證據：** 原版、影響評估、停止／更正／撤回決定、各版簽署與通知回執。

**效益／品質：** 錯誤發現至停止傳送時間、受影響會員通知完成率與未達清單；原缺失永久進查核。

正常案例 ID：`UX5-UC-08-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-08-D｜研究下載連結、歷史版本與私密隔離

**來源：** [UC-08 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-08_Design.md)。**觸發：** 會員從 LegendFlow 建議點完整研究；內部需驗證連結與正確版本。

```mermaid
flowchart TD
  a["S08.2 查核建議的報告連結"]
  b{"內容分類與存取權符合？"}
  c["顯示必要權益原因或拒絕私密存取"]
  d{"指向確切版本且可讀？"}
  e["S21.2 修復原版本連結"]
  f{"已更正／撤回版本？"}
  g["顯示歷史標記及新版本關聯"]
  h["完整研究可讀／可下載"]
  a --> b
  b -->|"否"| c
  b -->|"是"| d
  d -->|"否"| e
  e -->|"重驗"| d
  d -->|"是"| f
  f -->|"是"| g
  f -->|"否"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S08.2 | 營運／客服 | 檢視連結查核結果 | 顯示指向哪個正式版本與適用研究權益 |
| 2 | S08.2 | 系統 | 區分共通報告與私密補充 | 不按會員高低級限制共通報告；會員識別資料僅該戶 |
| 3 | S08.2 | 授權人 | 確認連結失效類型 | 技術失效、權益不符、版本撤回分開 |
| 4 | S21.2 | 維運 | 修復技術連結並重驗 | 連回原確切版本，不偷偷替換成最新版 |
| 5 | S08.2 | 營運 | 查看恢復與保留結果 | 可讀、可下載及歷史狀態都保留；實際前台由 LegendFlow 呈現 |


**正常完成與交接：** 公開的是共通正式研究，個別建議有正確深連結；歷史版本可查。 技術錯誤 UC-21；客戶權益疑義 UC-04/14；無問題無新待辦。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-08-D-E01 | 過去會員權益已終止 | 按核定契約／歷史交付保留政策顯示 | 需要證據的查詢由客服與權責人處理 | 不是要求升高會員等級才查原依據 |
| UX5-UC-08-D-E02 | 另一會員試圖取私密附註 | 拒絕取用，不把內容放到一般查核頁 | 記安全事件并調查權限 | 修復後授權隔離重驗，不公開私密內容 |


**原件證據：** 版本、連結目的、權益判斷與失敗修復記錄。

**效益／品質：** 正式建議研究連結可用率＝抽驗可取用正確版本的連結／有權驗證連結；權益拒絕另列，非技術故障。

正常案例 ID：`UX5-UC-08-D-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_delivery.py`
- `tests/modules/publication/test_uat.py`
- `tests/modules/legendflow_delivery/test_uat.py`
- `qa/test_ux_v4_member_research.py`
- `apps/admin/tests/delivery.mjs`
- `apps/admin/tests/delivery-monitor-layout.mjs`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_delivery.py tests/modules/publication/test_uat.py tests/modules/legendflow_delivery/test_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-DELIVERY/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-DELIVERY/`。本次沒有建立假 PASS 收據。

特別驗收：

- 合格會員未收到某訊號仍可讀共通正式報告，不能讀他人私密補充與原始 pool。
- 部分成功＋部分失敗＋unknown，恢復只影響安全可重送列；已過時交易指令不補發。
- 報告URL失效／hash不符先停止相依交付；新報告成功後歷史更正鏈可查。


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
