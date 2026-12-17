# UX5-KPI-DEV-2 每戶服務成本的必要類別

本卡只修 `mock_reconciliation`。獨審、必要 CI 與合併後，將結果接回
`UX5-KPI` 的 [UC-21-H 步驟 02、03 與例外 2](../../../docs/ux-v5/text/UC_21.txt)
及 [S21.4 成本或實績不完整](../../../docs/ux-v5/text/S21_4.txt)，入口為 `/crm/funnel`。
母卡、前次候選及其驗收紀錄均未變更。

## 版本與定位

- 分支 `codex/ux5-kpi-dev-2`。開工 `git fetch origin` 後 HEAD 與 `origin/dev`
  同為 `c80cd53d85c7afd5c504877590446c9b415e410b`。
- 前卡 `UX5-KPI-DEV` 由 Claude2 獨審 `d0ccf7280821383735a2d93886d3294947b8d6f0`，
  [PR #165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)
  合併為 `32222c6cafe688ce9671512ecdc673d97cfb2193`。
  `git merge-base --is-ancestor 32222c6cafe688ce9671512ecdc673d97cfb2193 origin/dev` 退出 0。
  [前次證據](ux5-snapshot-evidence.md)保留缺人工時的原始行為及 UI 防護。
  開工時核對 in_progress 寫入範圍與各工作樹四檔，無其他活躍寫入者。舊 PR #148
  仍開啟，涵蓋舊快照測試，前卡已由 #165 合併，本卡未操作舊分支。
- `1aae2036526160c68a1e4deaa76326cdec5bc274` 修正 adapter 與原反例。
  `26225b5e9e74f76dd6399680514147524c93ba75` 納入下列完整測試。之後只新增本文件。
  最終候選 SHA 由本卡 handoff 和 PR head 記錄，審查及 CI 必須核對該 SHA。

`apps/api/src/longhao_platform/http.py::create_app` 依合成世界的租戶裝配兩個來源。
`apps/api/src/modules/analytics/http.py::analytics_router` 由登入身分讀取摘要、下鑽及財務表。
`service.py::AnalyticsService._read` 讓摘要與下鑽共用 `Dataset` 的版本及缺口。
原本 `mock_facts.py::MockFacts.metric` 在 `period_costs` 去重後直接分攤剩餘項目。
現在先檢查同一期間內的類別是否涵蓋 `service.py::CATEGORIES`，缺項就回傳帶原版本及
「五類必要成本尚未完整歸集。」的空資料集。這與 `economics` 的必要類別規則一致。
金額明記為零仍有來源，單一服務鏈也可合法不分攤人工。沿用原 `allocate`、分母及收入來源。

## 逐項驗證

下表的 S、C、F 分別是下節的舊反例所在檔、新測試及既有 Node 互動套件。
新測試使用合成財會經辦，台北半開期間 `[2026-12-01, 2027-01-01)`，
截止 `2026-12-12T10:20:00.123456Z`。`LocalCosts` 只替換個別實例的成本輸入。

| 觸發或驗收 | 程式依據與證據 | 基準重現 → 修後結果 | 限制 |
| --- | --- | --- | --- |
| 缺任一必要類別 | C 的 `test_missing_category_*` 依序移除 shared_research（含重送）、ai、data、labor、fulfilment。另測人工晚一微秒 | 原六例皆為 segmented。修後均為 unavailable，值、分子與分母為 null，沒有分組或剩餘小計 | 只涵蓋合成清冊 |
| 只能看摘要的客服 | S 的 `test_missing_labor_cost_category_makes_service_cost_per_customer_unavailable`，沿用 `domain.py::DEFINITIONS` 權限 | 原財務拒算而每戶三組 complete。修後客服無財務及明細權限，摘要自行揭示同一缺口 | 未擴權 |
| 摘要、下鑽與恢復 | C 的 `snapshot`、`assert_unavailable`，`AnalyticsService.view/records` | 原無缺口。修後期間、模式、計量版本、清冊版本與 gaps 一致。未指定分組的下鑽回空頁，舊 guided_member 分組依契約回 404。逐類補回後同一快照三份結果與原完整結果相等 | `AnalyticsRecordResult` 以 gaps 和 records 表示缺口，無頂層 state |
| 五類完整及明記零人工 | C 的 `test_complete_statement_*`，比對三組分子、分母與 observed 明細 | 兩版均通過。人工 170 時合計 800.01、親帶每戶 156.665。人工 0 時合計 630.01、親帶 114.165、標準 153.33，均保留人工來源。線上皆為 124.175 | 固定合成金額 |
| 收入保留 | C 逐類缺漏與 S 的 `test_missing_one_cost_category_*`，`AnalyticsService.economics` | 財務既有行為維持。缺成本時總成本及貢獻留空，三鏈已認列 600、1800、3400，合計 5800 | 未新增收入推算 |
| 模組來源對照 | C 的 `test_module_facts_*` 透過本機 M14 的 `CostStatement` 進入 `ModuleFacts.metric/_unit_cost` | 兩版皆在核對服務戶前以「期間成本來源不完整或相互衝突。」拒算，摘要及下鑽保留 local-m14-v1。QA 的三鏈入帳案例另驗完整清冊 | 缺人工對照沒有建立發票或服務戶，核對特定成本缺口，非真實供應商 |
| UI 跨回應防護 | F 掛載 App。沿用 `AnalyticsWorkbench.tsx` 的 `checkCosts`、`costConflict`、`metricState`、`useDrill` | 既有跨回應金額、單據版本、期間錯配、未授權、重試及恢復回歸均通過 | jsdom 模擬 HTTP，未改 UI |
| 獨立審查與 CI | 本卡候選流程，作者 Codex，指定 Claude | 交審前核對範圍、Git 作者與角色資格。待額度恢復後獨審、同 SHA 必要 CI 及正常合併 | 未試跑 Claude，未代行審查或合併 |

## 可重跑命令與實跑結果

Python 3.12.3、pytest 9.2.0、Node v22.23.5。從倉庫根目錄執行。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
S=tests/modules/analytics/test_ux5_snapshot_consistency.py
C=tests/modules/analytics/test_ux5_cost_completeness.py
F=tests/modules/analytics/ux5-snapshot-consistency.test.mjs
BASE=c80cd53d85c7afd5c504877590446c9b415e410b
TESTS=26225b5e9e74f76dd6399680514147524c93ba75
old=$(mktemp -d)
git archive "$BASE" | tar -x -C "$old"
(cd "$old" && python3 -m pytest -q -p no:cacheprovider "$S"::test_missing_labor_cost_category_is_invisible_to_the_service_cost_per_customer_groups)
git archive "$TESTS" "$S" "$C" | tar -x -C "$old"
(cd "$old" && python3 -m pytest -q -p no:cacheprovider "$C" "$S"::test_missing_labor_cost_category_makes_service_cost_per_customer_unavailable --tb=short -rs)
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/ qa/test_ux_v4_analytics.py --tb=short -rs
node --test "$F"
ANALYTICS_TODAY=2027-01-15 node --test "$F"
git diff --check origin/dev...HEAD
```

- 基準原測試 1 過，退出 0，證實錯誤存在。只換 S 的新斷言 1 敗，退出 1，
  修後 1 過，退出 0。隔離基準套用 S、C 後 7 敗、3 過，退出 1。
  七例皆收到 `segmented` 而預期 `unavailable`，兩個完整清冊案例及模組拒算對照通過。
- 修後 analytics 14 過、QA 22 過。於 TESTS 合跑 36 過、0 敗、0 略過，退出 0，
  120.22 秒，有一則 Starlette TestClient 的 httpx 棄用警告。
  另以 `qa.test_ux_v4_analytics.response_contract` 對五種缺項、零人工與完整輸入逐一驗
  `AnalyticsOverview`、`AnalyticsRecordResult`、`AnalyticsEconomics`，21 份通過，退出 0。
- TESTS 的 Node 當月及跨月各 75 過、0 敗、0 略過，皆退出 0。差異空白檢查退出 0。

本卡無 API、事件、資料型別、migration、資料庫寫入、正式設定或外部儲存庫變更。
沿用原授權及版本，無新增命令或重試入口。VM 未啟站，未跑實機 1440×900、PG 或外部驗收。
正式成本來源、分攤制度與完整經營分析驗收仍由母卡處理，保留其
`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 要求。
