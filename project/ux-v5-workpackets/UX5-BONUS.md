# UX5-BONUS｜獎金結算追調與政策試算核定

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有獎金策略試算、明細、調整與付款元件；需接最新已認列收入、轉換歸因及退款追調的同鏈證據。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION、UX5-ATTRIBUTION、UX5-LEDGER |
| 業務子流程 | UC-15-D、UC-15-G |
| 畫面模式 | S15.4、S15.5 |
| 端到端鏈 | E2E-03、E2E-05 |
| 缺口索引 | UXG-09、UXG-10 |

### 既有實作與重用入口

- [apps/api/src/modules/commissions/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/commissions/)
- [apps/admin/src/features/commissions/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/commissions/)
- [tests/modules/commissions/test_uat.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tests/modules/commissions/test_uat.py)
- [apps/admin/src/features/commissions/PolicyPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/commissions/PolicyPanel.tsx)
- [apps/admin/src/features/commissions/RunPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/commissions/RunPanel.tsx)
- [apps/admin/src/features/commissions/PayoutPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/commissions/PayoutPanel.tsx)
- [apps/admin/src/features/commissions/AdjustmentPanel.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/commissions/AdjustmentPanel.tsx)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| observed_gap | PayoutPanel 主要填 run IDs 與薪酬 mapping 及顯示 raw state/control totals，尚需 S15.4 原成交／認列基礎／負調整／實際支付狀態的同一明細及安全原筆查詢。 |
| verification_gap | 新 v5 獎金制度編輯／驗證與既有已定方向需逐項保留，不能把所有值重設 TBD；真實出款連接另列 readiness。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-BONUS-W01 | E 僅讀財會確認已賺取未稅收入及可歸屬調整；收現／預收不直接計獎，未核定政策只試算。 |
| UX5-BONUS-W02 | 逐筆明細連來源、實際促成、維護歸屬、契約、收入及政策版；不同責任不可混成單一業務欄位。 |
| UX5-BONUS-W03 | 試算、異人核定、結算與付款分開；不因 assignment 即產生應付獎金。 |
| UX5-BONUS-W04 | 退款或拒付重算原受領項及政策版，收入更正與佣金沖回各有目的；同一調整不可在 E 重扣兩次、事件重播不可再沖回。 |
| UX5-BONUS-W05 | 制度改版保留生效日與試算對照，舊期重算依適用版；逾期／離職結算規則仍待核定者明標。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S15.4 從正式歸因交易帶財會確認 E、未稅已賺收入、退款扣回與政策版本，不手填任意 run 當完成。
- S15.5 既定方向／待核定率分開，模擬→獨立核准→生效；未有效政策不支付。
- 支付批次及薪酬回執查原筆，已核准未成功仍未付應付；退款沖回與已付追還可追。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S15.4 獎金結算與追調工作頁 | 把實際促成的有效契約依核定政策結算，避免認領即拿獎金。 | 送核獎金批次；退回歸屬；建立追調；查原發放 |
| S15.5 獎金政策試算與核定模式 | 把已記錄方向和未決成本影響攤開，先核定完整政策才允許正式結算。 | 執行A/B試算；送核政策；核定政策；退回政策補正 |


既有可查路由：`/commissions`、`/commissions/:id`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-15-D｜獎金試算、獨立核准、發放及追調

**來源：** [UC-15 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-15_Design.md)。**觸發：** 成交歸屬確定、核定結算期到達，或既有成交出現退款／更正。

```mermaid
flowchart TD
  a["S15.4 取得成熟成交與歸屬"]
  b{"政策與歸屬是否具備？"}
  c["S12.2 歸屬爭議裁定"]
  p["S15.5 補政策核定，僅可試算"]
  d["S15.4 試算並由他人核准"]
  e{"原獎金支付結果？"}
  f["查原發放，不再次出款"]
  l["明確失敗：修正後必要重核"]
  g["保存成功發放與結算證據"]
  h["後續退款／更正另建原批次追調"]
  r["S15.2 核實原收入與調整"]
  a --> b
  b -->|"歸屬缺"| c
  c -->|"裁定完成"| b
  b -->|"政策缺"| p
  p -->|"核定完成"| b
  b -->|"均具備"| d
  d -->|"送原出款"| e
  e -->|"未知"| f
  f -->|"查原回執"| e
  e -->|"明確失敗"| l
  l -->|"有效條件重核"| d
  e -->|"成功"| g
  g -->|"日後有調整事件"| h
  b -->|"收入基礎缺"| r
  r -->|"財會核實"| b
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S15.4 | 系統 | 帶入核准歸屬、有效契約與財會確認計算基礎 | 沒有成交成立或只有認領者不列可結算 |
| 2 | S15.4 | 財會 | 選核定獎金政策，檢視逐契約試算及品質條件 | 歸屬缺至S12.2裁定，政策rate／mode未核定至S15.5；不可自行選受領人或正式出款 |
| 3 | S15.4 | 主管 | 核准可結算列及金額 | 製單人不得自核；外部成功才標已發放，明確失敗修正後必要重核，未知查原筆 |
| 4 | S15.4 | 財會 | 退款後建立引用原批次的追調 | 按政策在適用期處理扣回或差額，不改歷史已發值 |


**正常完成與交接：** 每筆獎金可追到實際促成者、契約與有效政策，退款調整可追溯。未取得支付成功證據仍為未付應付，不結清。 薪獎出款及主管業績視圖；不向客戶披露內部獎金。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-15-D-E01 | 歸屬裁定未完成 | 爭議列不可核准 | 退UC-12有權人裁定並保留證據 | 裁定版本到達後重算該列，不影響原無爭議列 |
| UX5-UC-15-D-E02 | 發放結果未知或退款資訊遲到 | 分別顯示待查、待追調 | 查原支付；退款確認後依原政策新增追調 | 原批次不變，產生新回執或追調鏈 |
| UX5-UC-15-D-E03 | 政策缺rate／mode或發放明確失敗 | 政策缺只試算；失敗列未發放，不可標已付 | 政策交S15.5核定；明確失敗修正受領方式後依原批次必要重核 | 有效政策與付款條件確認後回原結算，不重發已成功或未知列 |


**原件證據：** 歸屬裁定、政策版本、試算基礎、品質條件、核准與發放／追調回執。

**效益／品質：** 獎金正確率＝無後續資料或規則錯算的已結算列／已結算列；合法退款追調另列。；獎金費用與淨服務貢獻分列，避免只追成交不看退款。

正常案例 ID：`UX5-UC-15-D-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-15-G｜獎金政策A/B成本試算、補正與獨立核定

**來源：** [UC-15 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-15_Design.md)。**觸發：** 需要啟用正式獎金制度或改版；已有記錄方向但rate／模式等仍未定。

```mermaid
flowchart TD
  a["S15.5 載入已記錄方向與待決欄"]
  b["S15.5 以同收入案例試算A/B"]
  c{"S15.5 rate模式與邊界全部明確？"}
  d["S15.5 退回補定並保留試算"]
  e["S15.5 獨立核決版本與生效範圍"]
  f{"S15.4 收入歸因與有效政策齊？"}
  g["S15.4 退回核實收入或歸屬"]
  h["S15.4 正式批次獨立核准發放"]
  a --> b
  b --> c
  c -->|"否"| d
  d -->|"補定後"| b
  c -->|"是"| e
  e -->|"生效"| f
  f -->|"否"| g
  g -->|"補正"| f
  f -->|"是"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S15.5 | 財會／制度權責人 | 載入既有方向及同一組收入、年期、介入案例 | 未核定欄保持待核；例rate＝3%只作明示試算 |
| 2 | S15.5 | 財會 | 執行A/B並排試算，檢查跨年、連續auto、業務介入及退款 | 顯示公司池內留存，非另新增一筆服務收入 |
| 3 | S15.5 | 制度權責人 | 補齊rate、模式、cohort邊界、品質保留及追調條款 | 處理收入已減退款不重扣、未履約預收不沖未賺獎金 |
| 4 | S15.5 | 獨立核決者 | 審核成本與公平性後核定精確版本及生效範圍 | 任一必定參數未核定仍只能試算 |
| 5 | S15.4 | 財會 | 正式批次引用有效policy snapshot及真實收入 | 核准、匯出、發放還要走批次本身maker/checker |


**正常完成與交接：** 完整可核定的獎金政策與正式計獎啟用門檻，已記錄方向不被全標TBD抹去。 政策生效後供UC-15-D結算；歸因細則回UC-12；公司庫中斷細則回客戶歸屬流程。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-15-G-E01 | 缺rate或未選衰減模式 | 明示不能正式結算，保留A/B比較 | 退制度權責人與有權核決者定案，不由工程選 | 所有必要項核定後才開放S15.4正式批次 |
| UX5-UC-15-G-E02 | 退款或升級收入被重複扣算 | 來源entry與分錄差異提示 | 退財會核實E及已存在的調整 | 同一原收入只計一次，重跑試算／新批次差額，不覆寫原發放 |
| UX5-UC-15-G-E03 | 改政策想追溯舊年度 | 顯示既有批次成本與受領人差異 | 無明確授權不追溯，另核決差額與異議安排 | 新有效版本只適用核定範圍，原snapshot保留 |


**原件證據：** 方向來源、假設標示、A/B案例、差額、退回理由、核定附件及生效snapshot。

**效益／品質：** 政策試算差額及正式結算可解釋率＝可追原收入、歸因與policy的結算列／全部正式列。；未核定policy正式發放件數應為零；退款重扣／升級雙算列數。

正常案例 ID：`UX5-UC-15-G-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `tests/modules/commissions/test_uat.py`
- `qa/test_ux_v4_finance.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/commissions/test_uat.py qa/test_ux_v4_finance.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-BONUS/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-BONUS/`。本次沒有建立假 PASS 收據。

特別驗收：

- 現金、預收與認領不計獎；正式獎金與試算清楚分離。
- 收入調整與獎金沖回各在應有層記錄，E不重複扣減；同退款事件重送只沖一次。
- 出款 unknown 不結清、不新建批次再次付；自核被拒。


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
