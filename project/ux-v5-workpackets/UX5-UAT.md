# UX5-UAT｜89 條子流程與 7 條端到端流程整合驗收

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P0**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

完整 v5 89條流程、60畫面、7跨部門鏈尚無同一產品SHA全部通過的證據；保留原任務作最終整合驗收。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION、UX5-PROFILE、UX5-CATALOG、UX5-MATCH、UX5-SUBSCRIPTION、UX5-DECISION、UX5-RESEARCH、UX5-DELIVERY、UX5-MEMBER、UX5-OPPORTUNITY、UX5-ATTRIBUTION、UX5-PRICING、UX5-SERVICE、UX5-LEDGER、UX5-BONUS、UX5-REFUND、UX5-AML、UX5-COMPLIANCE、UX5-PEOPLE、UX5-AUDIT、UX5-OPS、UX5-KPI、UX5-UAT-PREP |
| 業務子流程 | 全部89條為驗收責任，不重複取得實作owner |
| 畫面模式 | E2E |
| 端到端鏈 | E2E-01、E2E-02、E2E-03、E2E-04、E2E-05、E2E-06、E2E-07 |
| 缺口索引 | UXG-11、UXG-12、UXG-13、UXG-14、UXG-15 |

### 既有實作與重用入口

- [qa/ux4-uat.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/ux4-uat.md)
- [tests/e2e/ux4_uat/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tests/e2e/ux4_uat/)
- [project/ux-v5-tasks.json](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/project/ux-v5-tasks.json)
- [tests/e2e/ux4_uat/windows/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/tests/e2e/ux4_uat/windows/)
- [apps/admin/tests/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/tests/)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | 沒有在本次靜態盤點證明 89/89 子流程、60/60模式與所有199個原始例外已在同一合併SHA下完整通過。CI總pass不可換算功能完成度。 |
| design_source_gap | PR121 渲染副本遺漏至少 UC11-C 原始例外與多個次要動作送出後敘述，驗收矩陣應以PR123結構稿完整產生，並保留畫面layout參照。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-UAT-W01 | 沿用23原任務，加測試準備PREP後收斂到同一整合產品SHA；先盤每條既有測試assertion可對應哪些步驟，不能從測試檔名或數量推PASS。 |
| UX5-UAT-W02 | 跑7條跨部門鏈的正常、例外、退回與恢復，核對UI、API、帳務、outbox/inbox及實際副作用計數。 |
| UX5-UAT-W03 | 驗89流程與199原稿例外的逐條結果，60畫面在必要寬度／角色／狀態下的有效入口與操作；N/A必有原設計理由及獨立審查。 |
| UX5-UAT-W04 | 全部原22功能／框架任務加PREP完成才可最終acceptance；不把development dependency當UAT通過或省略最後依賴。 |
| UX5-UAT-W05 | 提交實際mergeSHA報告；分出本平台合成provider驗收、真外部provider對接、政策核定及正式上線readiness，不冒稱全已上線。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- 為89子流程逐項生成入口、fixture引用、角色、預期狀態、必要正反操作與證據路徑，指出使用PR123原始例外。
- 七跨部門鏈同tenant/customer/contract/decision/report/transaction串起，正常產品入口操作，UI確認之外還查權威狀態與唯一副作用。
- 各父任務保留合併驗收與Windows證據，UAT綁最後整合SHA；受阻區分產品缺口、環境、外部NOT_CONNECTED、公司政策待核定。


## 3. 畫面／模式落點

本任務不另外做產品首頁；使用現有工作台、共同元件或測試工具。

## 4. 逐條操作與驗收

逐條測試責任見 [E2E 驗收計畫](../reviews/2026-12-15-ux5/e2e-acceptance-plan.md) 與原始狀態／畫面契約。

### E2E-01｜註冊到可用服務：只處理需要人的工作

完整註冊在網站完成；後台檢核資料與必要審查，建立正確契約及權益，例外回到真正責任人。

```mermaid
flowchart TD
  a["外部：LegendFlow 完整註冊"]
  b{"UC-01 收到完整提交？"}
  c["資訊修復原同步事件"]
  d["UC-01／03 核對資料與適配"]
  e{"符合必要承接條件？"}
  f["客戶更正／專責例外處理"]
  g["UC-04 契約、承接與付款"]
  h{"生效與開通條件均成立？"}
  i["保留各狀態，處理阻塞"]
  j["啟用該契約權益並回執"]
  a --> b
  b -->|"網站有資料但未到"| c
  c -->|"重取原事件"| b
  b -->|"完整"| d
  d --> e
  e -->|"需釐清"| f
  f -->|"補回"| d
  e -->|"符合"| g
  g --> h
  h -->|"未成立"| i
  i -->|"修復原原因"| h
  h -->|"成立"| j
```

- 正常自動檢核不另外派八道人工關卡；制度要求的人員審查集中同頁或具體批次。
- 沒有合適組合可以不承接／不推薦；若已付款由原款項處理，不偽造通過。
- 同一客戶多契約並行；一個契約沒開通，不等於全部客戶服務都沒有。


### E2E-02｜Pantheon 到會員：依據可讀後才交付建議

一次研究可支援多份適用建議；每次人員確認綁定具體內容與範圍，源頭執行紀錄與會員執行紀錄分開。

```mermaid
flowchart TD
  a["Pantheon 決策與研究來源"]
  b["UC-05 來源校驗與關聯研究"]
  c{"UC-06 報告足以支持建議？"}
  d["原案補充／可選外部編修"]
  e["UC-07 本人確認具體範圍"]
  f{"簽署核驗且報告可讀？"}
  g["查原簽署／修原發布"]
  h["UC-08 按有效受眾交付"]
  i["共用完整研究＋私密建議"]
  a --> b
  b --> c
  c -->|"否"| d
  d -->|"重驗"| c
  c -->|"是，原稿亦可"| e
  e --> f
  f -->|"未知／阻塞"| g
  g -->|"查明／修復"| f
  f -->|"是"| h
  h -->|"逐會員回執"| i
```

- 簽署成功自動發布，沒有再次人工點發布；任一實質改版都重新檢視。
- 模型 pool 的交易績效不得當成會員實際績效。
- 共同研究不按會員等級鎖報告；私密建議和持倉按對象隔離。


### E2E-03｜商業機會到實現貢獻

由可說明條件找出值得聯絡的客戶；報價經核准並由客戶接受，再以完整成熟名單衡量業務。

```mermaid
flowchart TD
  a["UC-11 來源事件與可用資料"]
  b{"條件、用途與服務容量符合？"}
  c["不建商機／轉履約或更正"]
  d["UC-12 分派、聯絡與實際需求"]
  e["UC-13 方案或下期固定報價"]
  f{"客戶接受核准條件？"}
  g["拒絕／原價留存／到期未續"]
  h["UC-04 契約成立與服務生效"]
  i["UC-15 收入、成本與可計獎"]
  j["全成熟名單成果與品質比較"]
  a --> b
  b -->|"不符"| c
  b -->|"符合"| d
  d -->|"適合且有意願"| e
  e --> f
  f -->|"未接受"| g
  f -->|"接受"| h
  h --> i
  i --> j
  g -->|"原服務依原約"| j
```

- 客戶投資結果僅在可靠且用途適用時進內部評估；缺資料標未知。
- 內部付費意願／底價不進例行對客訊息，實際費用、服務、期間與條件須清楚。
- 只認領、群發或打未接電話不是實際促成，也不直接發獎金。


### E2E-04｜服務與客服：同一問題一路處理

從契約義務或客戶需求產生工作，跨部門交接保留同案脈絡；服務是否有價值回到結果與成本。

```mermaid
flowchart TD
  a["契約義務到期／客戶來訊"]
  b["UC-14 分類原問題"]
  c{"需要哪一種處理？"}
  d["具資格顧問履約／研究解說"]
  e["財會／資訊／客服子任務"]
  f{"新的個別投資建議？"}
  g["UC-06／07 實質檢視與簽署"]
  h["對客回覆與可核驗解決結果"]
  i["確認結果並歸集必要工時"]
  a --> b
  b --> c
  c -->|"專業"| d
  c -->|"行政／帳務"| e
  d --> f
  f -->|"是"| g
  g --> h
  f -->|"既有研究解說"| h
  e --> h
  h -->|"未解／同問題重開"| b
  h -->|"解決"| i
```

- 年度回顧是履約；發現新需求才另連商機，不拿本來就應提供的服務當加價理由。
- 轉派不把原案件標完成，也不任意重置總等待時間。
- 內部筆記、對客摘要與受限調查資料分開。


### E2E-05｜契約終止與退款：兩條獨立狀態軸

終止／履約調整按有效時點處理，退款按原款項安全執行；未知不重複出款。

```mermaid
flowchart TD
  a["UC-16 受理原契約與原款項"]
  b{"是終止退費或重複收款？"}
  c["終止生效、停止相應權益"]
  d["維持原有效服務"]
  e["依履約及會計政策計算調整"]
  f["退費試算與獨立覆核"]
  g["查原退款／外部出款結果"]
  h{"結果確定？"}
  i["未知待查，不能重退"]
  j["對帳、憑證與原獎金追調"]
  a --> b
  b -->|"終止"| c
  b -->|"重複款"| d
  c -->|"按生效日"| e
  c -->|"退費路徑"| f
  d -->|"只退多收"| f
  f -->|"核准"| g
  g --> h
  h -->|"否"| i
  i -->|"查原筆"| g
  h -->|"是"| j
  e -->|"帳務按應屬期"| j
```

- 已終止但退款尚未完成是可存在且必須可見的狀態。
- 正常原收款、重複收款、拒付與其他契約分清；不能一次關掉客戶所有服務。
- 退款負向收入若已進計獎基礎，不再次扣同一退款；未履約預收未賺獎金不憑空追回。


### E2E-06｜控制、例外與獨立查核

正常系統留證，實際風險才分派專責處理；控制效果以是否真解決與成本衡量。

```mermaid
flowchart TD
  a["客戶／交易／來源／人員事件"]
  b["自動檢核與制度要求"]
  c{"有具體風險或例外？"}
  d["正常保留結果，不造多餘待辦"]
  e["AML／法遵／人員／資訊專責"]
  f["處置與影響範圍確認"]
  g{"解除條件已滿足？"}
  h["維持必要限制，指定待辦"]
  i["恢復並保存完整歷史"]
  j["UC-20 獨立抽查與複查"]
  a --> b
  b --> c
  c -->|"否"| d
  c -->|"是"| e
  e --> f
  f --> g
  g -->|"否"| h
  h -->|"補回／新證據"| e
  g -->|"是"| i
  i --> j
```

- AML調查／申報只有授權專責可看；一般工作頁只取得必要中性結論。
- 離職撤權依生效時點立即生效，不等工作交接完。
- 稽核獨立複查，改善單位提交證據不能自己關閉缺失。


### E2E-07｜所有外部未知結果的恢復規則

簽署、收款、退款、交付與外部資料映射都先確認原先的效果，再決定下一動作。

```mermaid
flowchart TD
  a["原動作已送出但回覆不明"]
  b["保留原請求識別與等待狀態"]
  c["查詢原筆結果"]
  d{"外部是否已有確定效果？"}
  e["仍未知，維持阻擋與待查"]
  f["已成功：核驗後補回結果"]
  g["明確未成立／失敗"]
  h{"原條件與權限仍有效？"}
  i["修正後安全恢復原工作"]
  j["停止或重做適當新判斷"]
  a --> b
  b --> c
  c --> d
  d -->|"仍不明"| e
  e -->|"續查"| c
  d -->|"成功"| f
  f --> i
  d -->|"明確未成立"| g
  g --> h
  h -->|"是"| i
  h -->|"否"| j
```

- 技術回覆沒收到，不代表外部事情沒發生。
- 不得將未知改成失敗以開啟重扣、重退、重簽、重發按鈕。
- 恢復之後原本的等待、失敗與修復成本仍可查。


## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_uat.py`
- `tests/e2e/ux4_uat/test_bound_receipts.py`
- `tests/e2e/ux4_uat/test_decision_receipts.py`
- `tests/e2e/ux4_uat/windows/README.md`
- `tests/e2e/ux4_uat/windows/manual_matrix.json`
- `tests/e2e/ux4_uat/windows/inspect_receipt.py`
- `apps/admin/tests/workbench.e2e.mjs`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_uat.py tests/e2e/ux4_uat/test_bound_receipts.py tests/e2e/ux4_uat/test_decision_receipts.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-UAT/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-UAT/`。本次沒有建立假 PASS 收據。

特別驗收：

- 每UC至少走正常、明確失敗、unknown、退回、修正恢復及無權路徑；某種不適用必填理由，不強造「恢復」按鈕。
- 每mode在1280/1440/1600＋鍵盤檢查；reload/返回保留上下文，多角色各自進同案。
- 七鏈全部對原始design結果驗收，不把腳本預建的最後狀態當使用者已操作成功。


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
