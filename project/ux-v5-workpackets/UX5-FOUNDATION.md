# UX5-FOUNDATION｜共用外框、13 項主導覽、我的工作與 11 種共用狀態

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P1**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

共用框架 PR #122 已合併；尚不能由此推定 60 個業務模式全部接妥或同版瀏覽器驗收完成。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Codex（現場已有指派以 live 卡為準） |
| 既有依賴 | 無；可依已發布契約先開始 |
| 業務子流程 | 共用框架／測試準備，不重複取得業務flow owner |
| 畫面模式 | Index、States、S00.1 |
| 端到端鏈 | E2E-01、E2E-02、E2E-03、E2E-04、E2E-05、E2E-06、E2E-07 |
| 缺口索引 | UXG-11、UXG-12 |

### 既有實作與重用入口

- [apps/admin/src/App.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/App.tsx)
- [apps/admin/src/shell/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/shell/)
- [apps/admin/src/screens/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/screens/)
- [qa/test_ux_v5_foundation.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v5_foundation.py)
- [apps/admin/tests/workbench.e2e.mjs](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/tests/workbench.e2e.mjs)
- [apps/admin/src/shell/workbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/shell/workbench.tsx)
- [apps/admin/src/shell/states.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/shell/states.tsx)
- [apps/admin/src/shell/drafts.ts](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/shell/drafts.ts)
- [apps/admin/src/registry.json](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/registry.json)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | WORKSPACE_NAVIGATION 的 frames 為導航標籤；把 S13.1～S13.3 標在 CRM 入口不代表已有三種報價模式。需由各領域補真實入口及畫面模式。 |
| verification_gap | 共用狀態測試通過不能替代各領域載入、未知結果、退回、恢復的接線驗收；父任務的 merge SHA 操作驗收待查。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-FOUNDATION-W01 | 核對 13 個主導覽、60 個設計模式與實際 route/mode 對應；已有深連結保留，缺入口由原功能任務補，不再做另一套首頁。 |
| UX5-FOUNDATION-W02 | 既有 11 種 StatePanel 狀態逐模式套用；清單失敗不能顯示零件、未知不能顯示失敗後可重送。 |
| UX5-FOUNDATION-W03 | 共同返回狀態、草稿提示、唯一主要 CTA、抽屜焦點與影響確認保留；同一角色切客戶後不得帶入前一客戶資料。 |
| UX5-FOUNDATION-W04 | 把 Chrome 1280/1440 的既有局部測試補為應用入口的 1280/1440/1600 覆蓋；Windows Edge 證據另列，不能拿 fixture 截圖當完整業務驗收。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- 保留 #122 外框，為所有 60 frame 建立真實 route/mode/入口對照；無實作 frame 記 missing，不給可點假入口。
- 以原操作角色從我的工作開案例、返回，驗篩選、排序、捲動、焦點與草稿；共用 API 變更交 UI steward。
- 把需要的 11 狀態應用到各領域真實狀態機，明示不適用狀態及理由。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S00.1 我的工作：角色工作清單 | 員工一進來就知道目前真正要做的事、來源、責任與下一步；不以漂亮數字首頁取代工作入口。 | 開啟工作；接手；轉派 |


既有可查路由：`/work`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

逐條測試責任見 [E2E 驗收計畫](../reviews/2026-12-15-ux5/e2e-acceptance-plan.md) 與原始狀態／畫面契約。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v5_foundation.py`
- `qa/test_ui_registry.py`
- `apps/admin/tests/foundation.test.mjs`
- `apps/admin/tests/workbench-return-focus.mjs`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v5_foundation.py qa/test_ui_registry.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-FOUNDATION/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-FOUNDATION/`。本次沒有建立假 PASS 收據。

特別驗收：

- 1280/1440/1600 檢查導航、主欄、上下文抽屜、長表格與鍵盤；不存在資料與讀取錯誤分離。
- 更換角色後原敏感草稿與內容不沿用；返回已刪除／不可見列時焦點落在可見工作清單。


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
