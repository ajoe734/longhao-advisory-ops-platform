# UX5-DECISION｜決策收件、來源衝突與修復

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有決策收件與研究關聯；PR #130 是 UC-05-B/C 的局部來源衝突修正，觀察時未合併。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Claude / Claude2（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION |
| 業務子流程 | UC-05-A、UC-05-B、UC-05-C、UC-05-D |
| 畫面模式 | S05.1、S05.2 |
| 端到端鏈 | E2E-02、E2E-07 |
| 缺口索引 | UXG-11 |

### 既有實作與重用入口

- [apps/admin/src/features/decision/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/decision/)
- [apps/api/src/modules/decision/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/decision/)
- [apps/api/src/modules/pantheon_intake/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/pantheon_intake/)
- [qa/test_ux_v4_decision.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_decision.py)
- [apps/admin/src/features/decision/DecisionInbox.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/decision/DecisionInbox.tsx)
- [apps/admin/src/features/decision/DecisionDetails.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/decision/DecisionDetails.tsx)
- [apps/admin/src/screens/research.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/research.tsx)
- [apps/api/src/modules/decision/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/decision/service.py)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | 須以 UC05-A～D 逐步核對：原事件同內容／異內容、缺來源補回、來源撤銷／過期及共用報告適用性，不能以同標的就重用。 |
| verification_gap | 需從正常 inbox 完成接手、補來源、恢復到同研究案，不依腳本塞 draft 後直接跳至簽署。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-DECISION-W01 | 先接回 PR #130 差異，不重寫來源衝突處理；補 A/D 與 B/C 尚未覆蓋的具體步驟。 |
| UX5-DECISION-W02 | 來源 event ID + payload digest + 來源時點共同識別；相同重送不新建研究或推播，不同內容隔離並由有權人核驗。 |
| UX5-DECISION-W03 | 顯示投資公司 agent/pool、決策方向與適用條件、正式報告連結及缺證；維運只修同步 metadata，不擔任分析師核定。 |
| UX5-DECISION-W04 | 來源撤銷或過期阻擋受影響建議；恢復重驗有效性而不補發過時訊號。共通報告可重用，但須逐次驗支持範圍，不用同標的當全部依據。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S05.1 讓每筆列顯示為何待處理、分析師與下一步；從來源查看直接進既有研究工作頁。
- S05.2 來源衝突／補件以原 event、source version、checksum 建同案處理；補回後重驗適用時間。
- 共用研究引用須核對方向、假設、時點、風險與受眾；必要時補研，來源撤銷停止相依未交付。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S05.1 決策收件與事件工作頁 | 決定這筆事件能否交給分析師、是否已有同一研究工作。 | 接手並檢視研究；要求來源補齊；查看原案 |
| S05.2 來源衝突、缺件與修復詳情 | 釐清原事件而不讓人手改原始事實。 | 查詢原事件；接受經核驗新版；維持隔離 |


既有可查路由：`/research/candidates?view=decisions`、`/reviews/:id`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-05-A｜新模型決策進入分析師待辦

**來源：** [UC-05 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-05_Design.md)。**觸發：** 已上架模型組合有新事件；投資公司已成交亦不代表龍好已對客建議。

```mermaid
flowchart TD
  a["S05.1 接收新模型事件"]
  b{"來源與欄位可核驗？"}
  c["S05.2 隔離來源缺項"]
  d["來源權責人修正並重驗"]
  e["S05.1 關聯報告與負責人"]
  f["S06.1 分析師實質檢視"]
  a --> b
  b -->|"是"| e
  b -->|"否"| c
  c --> d
  d --> b
  e --> f
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S05.1 | 系統 | 接收並比對事件 | 驗證來源、法人、時點與欄位後去重 |
| 2 | S05.1 | 研究營運 | 檢視需分派事件 | 可自動依核定規則分派；僅未分派件人工接手 |
| 3 | S05.1 | 分析師 | 開啟決策及候選報告 | 看方向、假設、風險與來源時點，不只是標的名稱 |
| 4 | S06.1 | 分析師 | 開始實質檢視 | 延續同一研究工作，採用或退回皆有明確結果 |


**正常完成與交接：** 事件與研究工作唯一連結，處理責任人明確。 UC-06 分析師取得事件、候選研究、來源與時點。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-05-A-E01 | 來源尚未上架或法人不符 | 顯示來源不可用；阻擋簽署 | 產品／來源權責人修正 UC-02 | 重驗來源後進原事件，不重複建立研究工作 |


**原件證據：** 來源原文、來源及收件時間、版本、分派與校驗結果自動保留。

**效益／品質：** 來源至待辦延遲＝合格待辦建立時間−事件發生時間；人工處理時間另列，不把傳輸等待算分析師工時。

正常案例 ID：`UX5-UC-05-A-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-05-B｜重送事件與相同編號內容衝突

**來源：** [UC-05 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-05_Design.md)。**觸發：** 同一來源事件再次抵達。

```mermaid
flowchart TD
  a["S05.1 收到重送事件"]
  b{"內容與已收版本相同？"}
  c["新增回執，連回原案"]
  d["S05.2 隔離不一致版本"]
  e{"查詢原事件得到明確結果？"}
  f["待查，保留原案阻擋"]
  g["分析師確認可採用版本"]
  h["回原研究案或更正案"]
  a --> b
  b -->|"相同"| c
  b -->|"不同"| d
  d --> e
  e -->|"未知"| f
  f -->|"查原筆"| e
  e -->|"查明"| g
  g --> h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S05.1 | 系統 | 比較事件編號、版本與內容摘要 | 完全相同只新增收件回執 |
| 2 | S05.2 | 研究營運 | 開啟衝突差異 | 同編號異內容隔離，禁止覆蓋原稿 |
| 3 | S05.2 | 維運／來源負責人 | 查詢原事件 | 明確比較來源權威版；逾時仍待查 |
| 4 | S05.2 | 授權分析師 | 選擇採用經核驗版本 | 只有內容真實及影響範圍明確後回原研究案 |


**正常完成與交接：** 相同事件不重複研究、不重複推播；內容衝突有核驗結論。 採新版回 UC-06；已發出之受影響建議另進 UC-08 更正。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-05-B-E01 | 查詢外部結果未知 | 顯示本次查詢時間及待查原因 | 維運續查同一原事件 | 查明後原案恢復；已簽資料若受影響進更正而非覆寫 |


**原件證據：** 所有重送版本、差異與採版理由。

**效益／品質：** 重複工作率＝同來源同版本誤建多案的事件數／唯一有效來源事件數；單純重送率另列。

正常案例 ID：`UX5-UC-05-B-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-05-C｜來源缺證、過期或撤銷

**來源：** [UC-05 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-05_Design.md)。**觸發：** 研究依據缺漏、晚到事件或來源撤銷影響待簽案件。

```mermaid
flowchart TD
  a["S05.1 缺證或時點過期"]
  b["S05.2 提出具體補充要求"]
  c["來源補齊或撤銷"]
  d{"目前仍有可採用依據？"}
  e["S06.1 重新檢視"]
  f{"是否曾對客？"}
  g["不採用並結案"]
  h["UC-08 更正／撤回評估"]
  a --> b
  b --> c
  c --> d
  d -->|"是"| e
  d -->|"否"| f
  f -->|"未對客"| g
  f -->|"已對客"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S05.1 | 分析師 | 查看缺證或過期標記 | 顯示缺少哪份資料、來源時間及引用決策 |
| 2 | S05.2 | 分析師 | 要求補齊具體項目 | 原事件／研究保留；對客輸出暫停 |
| 3 | S05.2 | 來源權責人 | 重新提供資料或撤銷事件 | 新資料新增版本，不回填舊時點 |
| 4 | S05.1 | 分析師 | 重驗現在是否仍適用 | 仍有價值則回研究；已失效則不採用，必要時新事件重開 |


**正常完成與交接：** 只把目前仍可支持的決策送覆核；過期和撤銷均有清楚終態。 恢復者交 UC-06；已失效結案不再派工；曾發布者交 UC-08。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-05-C-E01 | 來源已撤銷且曾對客 | 顯示受影響發布件與受眾 | 轉 UC-08 影響評估與更正／撤回 | 不得補一份後寫報告就抹掉原本缺依據狀況 |


**原件證據：** 補件請求、新來源實際取得時間、失效／不採用理由。

**效益／品質：** 缺證補回率與補回時間；另看未有當時依據的對客件數，不允許事後補文倒改為原本合格。

正常案例 ID：`UX5-UC-05-C-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

### UC-05-D｜重用共通研究而不為每位會員重做報告

**來源：** [UC-05 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-05_Design.md)。**觸發：** 系統找到同主題的正式報告候選。

```mermaid
flowchart TD
  a["S05.1 找到共通研究候選"]
  b["S06.1 比對方向及假設"]
  c{"完整支持本次決策？"}
  d["保留既有正式報告引用"]
  e["S06.2 補足新增分析"]
  f["S06.1 重新檢視"]
  g["S07.1 確認本次建議範圍"]
  a --> b
  b --> c
  c -->|"是"| d
  c -->|"否"| e
  e --> f
  f --> c
  d --> g
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S05.1 | 系統 | 列可用報告及適用時間 | 報告版本、方向、假設、風險與目前撤回狀態一併展示 |
| 2 | S06.1 | 分析師 | 逐項比對本次決策 | 確認是否含所需合理分析基礎 |
| 3 | S06.1 | 分析師 | 選擇引用或補充 | 只補不足分析；會員專屬資訊另作受限附註 |
| 4 | S07.1 | 分析師 | 確認明確支持關係 | 既有報告簽署不自動涵蓋未來新決策；本次決策仍確認 |


**正常完成與交接：** 可共用者一次形成研究、多名會員引用；不能把同標的當足夠依據。 UC-06 檢視後 UC-07 確認決策範圍。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-05-D-E01 | 候選報告方向相反或重要假設過期 | 排除原候選並指出不適用原因 | 在 UC-06 要求來源補充或上傳新版 | 新報告／補充經確認後才送本次建議；原報告閱讀資格不改 |


**原件證據：** 候選篩選、選用理由、決策→確切報告版本的引用。

**效益／品質：** 每一有效決策人工研究工時；研究重用率須同時列適用性缺失率，避免追高重用率而濫用舊文。

正常案例 ID：`UX5-UC-05-D-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_decision.py`
- `tests/modules/pantheon_intake/test_uat.py`
- `tests/e2e/ux4_uat/test_decision_receipts.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_decision.py tests/modules/pantheon_intake/test_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-DECISION/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-DECISION/`。本次沒有建立假 PASS 收據。

特別驗收：

- 同事件重送不多一研究／通知；同 ID 異內容隔離保留兩份證據。
- 分析師採用的研究適用此次具體決策，資料晚到不得回填成當時已有報告。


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
