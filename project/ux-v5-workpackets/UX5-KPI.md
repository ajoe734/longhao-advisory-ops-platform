# UX5-KPI｜經營分析與可追溯成效

狀態：工作規格；未啟動派工、未填驗收 PASS。優先序 **P0**。

程式核讀基線 `3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a`；另外核對 PR #127/#128/#129 至整合版 `e30995121f12a34a587e9f1f2928d035939f2f3d`。原始設計固定 `e6860703a5c3fa1743d0031928b95c8d03653df6`。

[總評估與派工手冊](../reviews/2026-12-15-ux5/README.md) · [唯一任務清單](../ux-v5-tasks.json) · [89 流程驗收](../reviews/2026-12-15-ux5/flow-acceptance.json) · [60 畫面完整欄位與 CTA 契約](../reviews/2026-12-15-ux5/screen-acceptance.json)

## 1. 現況與本次要完成什麼

已有來源化營運分析與三鏈合成對帳；目前正式成本提供端不足，成熟轉換與固定報價閉環需連真正來源，不能只做新儀表板。

| 項目 | 定義 |
|---|---|
| 預排 owner / reviewer | Codex2 / Antigravity（現場已有指派以 live 卡為準） |
| 既有依賴 | UX5-FOUNDATION、UX5-ATTRIBUTION、UX5-SERVICE、UX5-LEDGER、UX5-BONUS |
| 業務子流程 | UC-21-H |
| 畫面模式 | S21.4 |
| 端到端鏈 | E2E-02、E2E-03、E2E-04、E2E-05、E2E-07 |
| 缺口索引 | UXG-07、UXG-08、UXG-09、UXG-10 |

### 既有實作與重用入口

- [apps/api/src/modules/analytics/README.md](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/analytics/README.md)
- [apps/api/src/modules/analytics/module_facts.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/analytics/module_facts.py)
- [apps/admin/src/features/analytics/](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/analytics/)
- [qa/test_ux_v4_analytics.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/qa/test_ux_v4_analytics.py)
- [apps/admin/src/features/analytics/AnalyticsWorkbench.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/analytics/AnalyticsWorkbench.tsx)
- [apps/admin/src/features/crm/SourcePerformance.tsx](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/admin/src/features/crm/SourcePerformance.tsx)
- [apps/api/src/modules/analytics/service.py](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/3bdc7986dd28fce5c7deb4242dbb30e64ae6de1a/apps/api/src/modules/analytics/service.py)

### 已核讀的差異與證據界線

| 分類 | 具體發現 |
|---|---|
| verification_gap | 現有分析畫面不能證明 PR123 全名單客戶貢獻／預期vs實現固定報價成效已通；PRICING、正式成本及成熟 cohort來源須同一世界接線。 |
| verification_gap | 需驗資料缺口、未成熟與未知保持NA／暫定，不能把mock數值或模型績效當客戶實績，品質與成本不可被單一轉換率掩蓋。 |


## 2. 可分批交付的實作單元

| 工作單元 | 具體內容 |
|---|---|
| UX5-KPI-W01 | 每指標固定來源事件、期間、as_of、規則／政策版本、分子／分母及可下鑽原件；缺值、未成熟與樣本不足分開。 |
| UX5-KPI-W02 | 升級成效使用完整成熟有效指派 cohort；來源、需求、實際聯絡、接受報價、契約生效與退款調整同鏈，不挑只接通名單。 |
| UX5-KPI-W03 | 評估固定費收入、服務成本與實現貢獻；可靠實績僅作受限用途的內部輸入，模型績效與客戶自述不可冒充已驗證獲利。 |
| UX5-KPI-W04 | 財會確認未稅認列－可歸屬成本／佣金依已核定口徑列示；合成cost provider與正式資料分開，缺正式成本不補0。 |
| UX5-KPI-W05 | 研究合規成本看每件支持完整率、首次可用時間、人工分鐘、補研比例與查核取證時間；節省量必有同口徑基期，不能憑報告數宣稱省錢。 |
| UX5-KPI-W06 | 服務品質看完成義務、一次解決／重開、投入成本與後續留存／貢獻，不把聯絡次數或紀錄篇數直接算業務好壞。 |


上述 W 編號是同一既有 task 的工作項目，並非新增 Supervisor task。若現場已有 -DEV 卡，先把其候選接回相應 W 項；另拆子卡須沿既有 Supervisor 協議且保留父卡完整驗收。

### 程式核讀補充的實作切面

- S21.4 分收入／現金／預收／成本與預期貢獻，統一期間、服務線、授權可見性與來源品質。
- 從完整分派名單算成熟升級／續約／報價接受、失敗／未知／退款與留存，不只成功單。
- 研究依據完整率與合規人工分鐘／同質件量相連，財會權威成本分攤一次，所有指標可下鑽到原證據。


## 3. 畫面／模式落點

| 畫面 | 目的 | 所有動作（完整條件見 screen ledger） |
|---|---|---|
| S21.4 經營分析與可追溯成效 | 看清淨服務貢獻及工作品質，能下鑽解釋差異而非只看銷售。 | 下鑽來源明細；比較同口徑群組；建立改善工作；查資料缺口 |


既有可查路由：`/crm/funnel`。這是候選入口清單；不代表上述每一模式已具備。

## 4. 逐條操作與驗收

### UC-21-H｜同口徑經營分析、來源下鑽與改善驗證

**來源：** [UC-21 原稿](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/e6860703a5c3fa1743d0031928b95c8d03653df6/docs/ux-v5-originals/package/use_cases/UC-21_Design.md)。**觸發：** 主管定期檢視或發現收入、續約、成本、交付／合規品質偏離。

```mermaid
flowchart TD
  a["S21.4 選同來源規則及成熟cohort"]
  b{"S21.4 資料與分母可比較？"}
  c["S21.4 明示不足並查真實資料缺口"]
  d["S21.4 比較收入留存成本與品質"]
  e["S21.4 下鑽案件及來源驗證差異"]
  f{"S21.4 是否找到可驗證改善原因？"}
  g["S21.4 指派既有模組改善與觀察期"]
  h["S21.4 成熟後檢驗淨貢獻與品質"]
  a --> b
  b -->|"否"| c
  c -->|"補足／成熟"| b
  b -->|"是"| d
  d --> e
  e --> f
  f -->|"尚待查證"| e
  f -->|"是"| g
  g -->|"觀察期完成"| h
```

| 步驟 | 畫面／模式 | 誰操作 | UI動作 | 必須觀察的結果 |
|---|---|---|---|---|
| 1 | S21.4 | 主管 | 選來源、服務、規則版本、期間與成熟cohort | 全名單含成功、拒絕、未接觸、原價續約、流失 |
| 2 | S21.4 | 系統 | 分列固定收入、收現、退款、直接成本及共用分攤 | 預測與已實現分開，客戶實績未知不以pool績效代替 |
| 3 | S21.4 | 主管 | 從差異下鑽具體案件及成本 | 檢查名單分配、服務需求、資料缺口，不能直接認定業務能力 |
| 4 | S21.4 | 權責主管 | 建立連既有模組的改善措施與觀察期 | 規則改版、服務容量、研究重用或對帳改善各自有責任人 |
| 5 | S21.4 | 主管 | 成熟後比較同口徑結果與品質 | 不只看多收顧問費，也看留存、客訴、退款及淨貢獻 |


**正常完成與交接：** 管理者能說明效果來自何種工作、成本與品質，改善有可驗證結果。 UC-11/12規則與業務、UC-14服務、UC-15成本、UC-06/08研究交付；非另建無目的紀錄系統。

**例外、退回與恢復：**

| 驗收案例 | 觸發 | 當下阻擋／訊息 | 退回／責任人操作 | 恢復及終態 |
|---|---|---|---|---|
| UX5-UC-21-H-E01 | 分母不成熟／樣本不足 | 提示僅觀察，停用能力排名 | 待成熟或選相同來源／方案／規則分層 | 原cohort及規則保持，不能刪失敗名單 |
| UX5-UC-21-H-E02 | 成本或合法客戶實績不足 | 顯示暫估／不可計算與缺口 | 派資料責任人補真實來源；無授權不蒐集 | 新來源到達更新指標，預測與實績仍分開 |


**原件證據：** 固定cohort、公式／規則版本、帳務來源、成本分攤、資料完整性及改善前後範圍。

**效益／品質：** 淨服務貢獻＝已認列固定顧問收入－直接履約成本－合理共同分攤；退款及追調按適用帳務反映，避免重複扣除。；升級／續約率以同來源成熟有效分母；另列無接觸與拒絕，未達升級不等於原服務流失。；研究依據完整率、取證工時、人工覆核／交付例外成本共同評估合規作業成本。

正常案例 ID：`UX5-UC-21-H-N01`。目前 ledger 為 `NOT_RUN_AT_ACCEPTANCE_SHA`。worker 必須給每個步驟及例外對應實際測試／證據；不得只把本段文字複製成測試名或 PASS。

## 5. 可重用測試與新增驗收責任

以下為目前基線存在的測試入口，需先核對 assertion 能覆蓋哪個 v5 步驟；列出檔案不代表本次已執行。

- `qa/test_ux_v4_analytics.py`
- `qa/test_ux_v4_uat.py`


基線可重用命令（本次規劃未執行產品測試）：

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_analytics.py qa/test_ux_v4_uat.py
```

新增的業務瀏覽器案例可放 `apps/admin/tests/ux5/UX5-KPI/`，由 UX5-UAT-PREP 的 runner 收斂；屬待建位置，不能宣稱已有命令。完整結果與公開去識別證據放 `project/ux-v5-evidence/UX5-KPI/`。本次沒有建立假 PASS 收據。

特別驗收：

- 同一cohort固定母體，退款／未接通留分母；樣本不足不排名。
- mock_reconciliation只標測試；正式來源缺失不得fallback合成數值；操作恢復後重新算不重複收入成本。
- 預期貢獻只作預測，實際業績與獎金回財會已認列收入與核定歸因。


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
