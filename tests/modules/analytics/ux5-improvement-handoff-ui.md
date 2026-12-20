# UX5-KPI-DEV-19｜S21.4 改善提案

接回 [UX5-KPI 工作包](../../../project/ux-v5-workpackets/UX5-KPI.md) 的 UC-21-H 第 4 步。此卡從授權分層紀錄開啟提案。正式環境尚未建立工作。母卡與外部驗收不變。

## 基線與範圍

- 起始 `ba51d3cbede0720fa703d7b687f9a04ad7ebfc43`。fetch 後快轉至 `476be57c5fba9fd23e0b05ad5089ed38ca6738f8`。本地與遠端 `codex2/ux5-kpi-dev-18` 均為 `ea06235bf7ae44a4071c8978f52bf927500bedc3`。PR #342 的 head 和 merge 分別對應此候選與本卡基線。單親 squash 已在 origin/dev，原候選非祖先，四檔逐檔 diff 無差異。
- [AnalyticsWorkbench.tsx](../../../apps/admin/src/features/analytics/AnalyticsWorkbench.tsx) 的 Results 只在分析期掛一個 [AnalyticsImprovementHandoff.tsx](../../../apps/admin/src/features/analytics/AnalyticsImprovementHandoff.tsx)。operations.tsx 的營運入口與 finance.tsx 的營收入口沿用同一 Workbench，均未注入 port。沿用 analytics-controls、原有標籤與狀態提示。比較期保留讀取。
- [DEV-18 adapter](../../../apps/api/src/modules/analytics/improvement_handoff.py) 與[契約提案](../../../database/proposals/ux-v5/analytics/improvement-handoff-contract.json) 的 transport、M10 與 M13 command 仍空缺。核對 api/openapi.yaml、crm 與 service_cases 後，現有商機行動、規則變更、客服受理及內控改善均不能承接此來源與觀察期。沒有變更 API、事件、資料表、中央路由、角色或外部模組。無 migration，回退限本卡前端與測試文件。

## 操作與驗證

[具名測試](ux5-improvement-handoff-ui.test.mjs) 用 Vite 記憶體編譯及 jsdom 掛載正式 AnalyticsWorkbench。測試替換 GET 與選用的 ImprovementPort，未模擬表單、下鑽、驗證或重播邏輯。原功能缺口於 `19d79c067d6941d582717231782209bff380a227`（只有測試）跑專測，授權紀錄已顯示但找不到「提出改善」，0 通過、1 失敗、0 略過，exit 1。首輪退修與新驗證見文末。

| 情境 | 核對位置及修正版行為 |
| --- | --- |
| 分層下鑽與未接通 | usePeriod、useDrill、bind 沿用同一 module_data 摘要及當頁明細。須可下鑽、群組完整、無缺口、筆數吻合、觀測列有依據。選擇紀錄後顯示 metric、group、record_id、台北 start/end、原 as_of、metric_version、source_version、rule_versions、value、unit、numerator、denominator。正式預設明示未接通及尚未建立，只保留當前畫面草稿，無送出或新增 HTTP 請求。 |
| 責任與目標 | bind 將同來源升級、規則轉換、續約限定為 M10，逐筆核對 source_generation 版本。服務成本限 M13，須財務核對完整、鏈別及 M14 active_contract_service 版本吻合。M13 案用合成 Facts 經正式 AnalyticsService 與 ImprovementHandoff.preview 取得資料，驗證 TWD 120.55。validate 檢查非零小寫 UUID、問題及措施非空各至多千字、非負 18.6 十進位字串、比例上限 1、台北快照日後且分析期外的非空半開觀察期。 |
| 來源與權限變更 | matches 核對預覽、來源版本、規則、數值及 evidence 的 module/resource/id/version/at。換紀錄、重讀、篩選、日期編輯、撤權使舊畫面失效，延遲預覽不能自行送出。群組跨頁完整性、租戶及 actor 綁定由 adapter 在 preview 與 submit 重新驗證。 |
| 合成成功與拒絕 | Proposal.act 只送 selection、伺服器 fingerprint、module、owner_id、problem、measure、target、observe_from、observe_until、承接端 expected_version 與 idempotency_key。未傳數值、導覽連結或身分。連點僅一次。403、409 保留唯讀參考並要求重查。 |
| 未知與恢復 | unknown、斷線及無有效 work_id 都不報成功或自動重送。明示續辦用同一完整 Request，版本改變阻擋重播。只有合成 port 可執行。實際 lookup、原子去重、寫入、稽核及 outbox 待目標模組驗收。關閉或切換來源清除草稿，未做跨會話持久化。 |

## 可重跑檢查

Node 22.23.5、Python 3.12，共用 venv。程式及測試版 `82ec9846dbf6c36f9f8485b08ca371c64d3603e1`，後續只補本文。Python 套件在基線啟動，期間無 Python 或契約變更。

```sh
export PATH="$PWD/../../../../.venv/bin:$PATH" PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
python -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
export LONGHAO_DECISION_SQLITE_PATH=:memory:
node --test tests/modules/analytics/ux5-improvement-handoff-ui.test.mjs
node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
npm --prefix apps/admin run typecheck
git diff --check origin/dev...HEAD
```

- Python analytics 與 QA 173 通過、0 失敗、0 略過，exit 0。FastAPI telemetry 及 Starlette TestClient 兩項棄用警告。
- 正式元件專測 12 通過、0 失敗、0 略過，exit 0。已計入全套。型別檢查 exit 0。
- Node 全套首輪預設 heap，1089 通過、1 失敗、0 略過，exit 1。ux5-cost-conservation.test.mjs 達 V8 heap 上限而 SIGABRT。僅調整執行記憶體，以 `NODE_OPTIONS=--max-old-space-size=4096 node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs` 在 `b0f063d8ce890ff2de4a82de39c306792c425a06` 重跑，1155 通過、0 失敗、0 略過、0 取消，252.40 秒，exit 0。git diff --check 通過。

## 送審及未驗

origin/dev 至本分支只有 Codex2 寫入上述兩個 TSX、本測試與本文。Antigravity 未參與實作。既有 #148 是舊卡分支，未沿用或修改。最終 SHA 依本卡 handoff、遠端分支及 PR head 三方核對。原生資格、獨立審查、同版必要 CI 與合併由候選流程記錄。

待母卡補中央接線、權責及目標版本來源、真實承接與原件查回、1440×900 實機與第 5 步成熟後淨貢獻及品質實證。VM 未啟動瀏覽器、服務、PG 或外部系統。

## PR #343 首輪退修與複審

Antigravity 退回 `bea55ae440edf26e2c8c7b69c0087355ea569274`。基線仍為 `476be57c5fba9fd23e0b05ad5089ed38ca6738f8`。重新 fetch 核對 DEV-18 原分支、候選、合併及 adapter 與提案內容一致。沿用上列環境與正式入口，各項先在修改該處前加入測試。下表數字依序為通過／失敗／略過，舊版命令 exit 1，修正後 exit 0。重跑用 `node --test --test-name-pattern='表中模式' tests/modules/analytics/ux5-improvement-handoff-ui.test.mjs`。

| 觸發與模式 | 依據及修復 | 修改前 → 修正後 | 界線 |
| --- | --- | --- | --- |
| 兩期下鑽，`比較雙欄` | AnalyticsWorkbench.Results 將唯一提案元件放進分析期 PeriodDetails 的 DrillRecords 下方，沿用 analytics.css 雙欄 | bea55ae4 有 3 個直接子節點，0／1／0 → `cc9bf6c3d95048f030209bf068c9f8033bce1765` 開關表單均為 2 欄，1／0／0 | jsdom 核對容器與操作，未量測實機寬度 |
| 成本缺有效分母，`不可計算分層` | AnalyticsImprovementHandoff.bind 用 selection 的 ID 與 key 讀取 usePeriod 經 costDisplay 處理的 column.data.metrics | cc9bf6c3 零分母仍能提案，1／1／0 → `ab0deb93ac3c02db7dc42cd333cfa70db4d407e6` 明細可讀、無提案入口，加入 `\|M13` 正例共 3／0／0 | 初探 120.555 未出現明細。costConflict 對完整分層檢查 costCents，已先阻止下鑽，改驗證衝突提示與無入口，舊新版均通過 |
| 送出時 `明確拒收\|412` | Proposal.act 依 DEV-18 submit 的驗證與元件契約區分拒收、衝突及未知。400／422 清除舊請求，可關閉或修正後重核取新鍵。412 同 409，唯讀不可重播 | ab0deb93 三例誤入未知，0／3／0 → `959280e1e782eee59c5e33c649f6a9816544838c` 加入 `\|未知、` 斷線恢復共 4／0／0 | 僅合成 port。真實目標版本、權限、原筆查回仍待接線 |

### 本輪回歸

程式與測試為 `959280e1e782eee59c5e33c649f6a9816544838c`，其後僅補本文。沿用上方環境變數、Python、專測與 typecheck 命令。其餘 Node 測試分兩批覆蓋全部 ux5 檔案。

```bash
node --test --test-concurrency=2 tests/modules/analytics/ux5-{cohort-filter,cost-pagination,data-gaps,identity-readiness,navigation-context,navigation-scroll,period-comparison,query-draft,snapshot-consistency}.test.mjs
NODE_OPTIONS=--max-old-space-size=4096 node --test --test-concurrency=2 tests/modules/analytics/ux5-cost-{conservation,decimal-equivalence,time-equivalence}.test.mjs
```

- 正式入口 18／0／0、相鄰 414／0／0、成本 729／0／0，合計 1161／0／0，取消 0，三批 exit 0。驗收 1–5 的來源、欄位、未接通、換版撤權與失敗恢復詳見上表及具名測試，驗收 6 由正式入口專測覆蓋。
- Python analytics 與 QA 173／0／0，exit 0，387.04 秒。FastAPI telemetry 與 Starlette TestClient 共兩個棄用警告。admin typecheck、`git diff --check origin/dev...HEAD` 均 exit 0。
- 驗收 7 由 PR #343 新候選流程核對原生資格、獨立複審與同版 CI。以 handoff 的完整 SHA 為準。無契約、migration 或正式接線變更，母卡外部驗收與上列未驗項維持待驗。
