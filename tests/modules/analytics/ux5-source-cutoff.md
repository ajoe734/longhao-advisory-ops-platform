# UX5-KPI-DEV-3 經營分析拒算快照後來源並保留可追溯缺口

本卡只修唯讀分析讀取路徑與合成驗證，不改原卡 `UX5-KPI`、既有候選或其外部驗收紀錄。
完成獨立審查、同 SHA 必要 CI 與正常合併後，將結果接回 `UX5-KPI` 的
[UC-21-H 步驟 01–03 與例外 1–2](../../../docs/ux-v5/text/UC_21.txt) 及
[S21.4 資料可比／未成熟與實績不完整](../../../docs/ux-v5/text/S21_4.txt)，入口為 `/crm/funnel`。
本卡不宣稱完整 KPI 或外部驗收完成；正式來源模組、共享契約、UI 與外部專案均未修改。

## 版本與定位

- 工作樹與分支：`antigravity2/ux5-kpi-dev-3`。
- 基準核對：本輪核讀基準 `1655fc684ba181d263b225b89002ddeeb2c1ed8e`；`git fetch origin` 後快轉對齊 `origin/dev` 為 `8cfff916caca9a332b9e5ccb2a53ab4546bb99fe`（`BASE_SHA`）。
- 前兩次交付已確認為 `HEAD` 祖先：
  - `UX5-KPI-DEV`（[PR #165](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/165)）：`32222c6cafe688ce9671512ecdc673d97cfb2193`
  - `UX5-KPI-DEV-2`（[PR #196](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/196)）：`a4e343f0e6628f6b0badbd5a0cf5ba40dc4f41c0`
- 開工時以 `ai-status.sh list --status in_progress` 與 `review` 確認寫入租約：活躍寫入為 `UX5-SERVICE-DEV-3`、`UX5-OPS-DEV-5`、`UX5-ATTRIBUTION-DEV-4` 及審查中的 `UX5-COMPLIANCE-DEV-4`，無其他 `analytics` 寫入衝突。
- 審查與 CI：新候選最終 SHA 由本卡 `handoff` 與 PR head 記錄，交 `Codex` 按原生資格獨審並跑同版 hosted CI；若原生拒絕資格，保留原候選，不改用作者別名。

## 根因與修改說明

- `apps/api/src/modules/analytics/service.py::AnalyticsService._read` 原本只檢查 `period.contains(row.at)` 與分組欄位是否齊全，未檢查樣本的 `row.evidence` 是否存在且每筆來源皆滿足 `ref.at <= period.as_of`。
- `AnalyticsService.records` 原本在回傳明細時靜默過濾 `[ref.view(principal.roles) for ref in row.evidence if ref.at <= period.as_of]`。當樣本 `at == as_of` 且唯一 `Evidence.at == as_of + 1us` 時，摘要 `view()` 回傳 `complete / "1"`，下鑽 `records()` 回傳 `state="observed"` 且 `sources=[]`。
- 修正方式：
  - 在 `service.py` 新增 `SOURCE_EVIDENCE_GAP = "樣本缺少截止前有效來源證據，待核對。"` 與 `_valid_sample_evidence(sample, period)`（要求 `bool(sample.evidence)` 且所有 `ref.at.tzinfo is not None and ref.at <= period.as_of`）。
  - 將來源截止與存在驗證集中於摘要 `view()` 與下鑽 `records()` 共用的 `AnalyticsService._read`：一旦任一入期樣本缺證或含快照後來源，保留可解釋缺口 `SOURCE_EVIDENCE_GAP`（若同時缺少分組欄位則兩項缺口皆保留並去重），並回傳空列 `rows = []`，使摘要維持 `unavailable`（不降格為僅靠剩餘成功樣本計算 `complete`）、下鑽維持空清單且舊分組回 `404`。
  - 移除 `AnalyticsService.records` 內的靜默後截斷過濾（改為 `[ref.view(principal.roles) for ref in row.evidence]`），避免雙路徑或無證呈現。UI 未新增任何補算。

## 逐項驗證（§0.7 證據表）

下列測試使用合成資料與 `LocalMetricFacts(MockFacts)`，查詢台北半開期間 `[2026-12-01, 2027-01-01)`，快照 `as_of = 2026-12-12T10:20:00Z`（最小晚到為 `+1us` 即 `2026-12-12T10:20:00.000001Z`）。正式 HTTP 測試經 `longhao_platform.http.create_app`、`TestClient` 並以 `qa.test_ux_v4_analytics.response_contract` 驗證 `AnalyticsOverview` 與 `AnalyticsRecordResult` OpenAPI schema。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 最小反例：正式 Service 與 HTTP 重現來源晚 1us 仍計入指標但下鑽缺證 | `service.py::AnalyticsService.view`, `records`, `_read`；`test_ux5_source_cutoff.py::test_minimal_counterexample_post_cutoff_evidence_rejected_in_service_and_http` | `8cfff916` 舊版 probe 與隔離基準：`view` 回 `complete / "1"`、`gaps=[]`；`records` 回 `observed` 且 `sources=[]`（pytest 敗 `complete != unavailable`）。修正版：Service 與 HTTP 雙路徑皆回 `unavailable`、`value/numerator/denominator=None`、`observations=0`、`records=[]`、`gaps=[SOURCE_EVIDENCE_GAP]` | 舊版 probe + `pytest`：`6 failed, 4 passed`（exit 1）；修後 `test_ux5_source_cutoff.py`：`10 passed, 0 failed, 0 skipped`（exit 0，53.65s），Python 3.12.3 / pytest 9.2.0 | 使用本庫 `LocalMetricFacts` 注入合成來源；非外部真實供應商 |
| 摘要與下鑽共用來源截止判斷並保留缺口，移除靜默過濾 | `service.py::_valid_sample_evidence`, `AnalyticsService._read`, `records`；`test_empty_or_partially_post_cutoff_evidence_rejected` | 舊版空證與部分晚到來源（1 筆期前 + 1 筆晚 1us）皆回 `complete`。修正版：`view` 與 `records` 共用 `_read`，皆回 `unavailable` / `records=[]` 且 `gaps=[SOURCE_EVIDENCE_GAP]`；`records` 不再靜默過濾 `sources` | `test_ux5_source_cutoff.py`（含 `empty_evidence`、`mixed_before_and_after_evidence`）通過；舊版隔離基準此 2 例皆敗 | 同上；`economics` 已有 `period_costs` 的 `ref.at > period.as_of` 檢查，未改動 |
| 混合有效成功與無效失敗樣本不得藉丟棄失敗名單抬高比率 | `service.py::_read`；`test_mixed_valid_success_and_invalid_failure_never_inflates_ratio_and_recovers` | 舊版於有效成功（1/1）+ 無效失敗（0/1，證據晚 1us）回 `complete`（或不能靠丟棄失敗樣本回 `1`）。修正版：補證前維持 `unavailable` 與 `[SOURCE_EVIDENCE_GAP]`，絕不回 `1` | `test_ux5_source_cutoff.py` 通過；舊版隔離基準失敗（exit 1） | 僅涵蓋 `LocalMetricFacts` 合成比率樣本 |
| 來源恰等於快照及早於期間的合法歷史證據仍可使用 | `service.py::_valid_sample_evidence`（`ref.at <= period.as_of`）；`test_boundary_exact_cutoff_and_pre_period_historical_evidence_remain_usable` | 舊版與修正版 4 例均通過：UTC 恰等於快照、台北 `+08:00` 恰等於快照、期前歷史證據（`2026-11-15T08:00:00Z`）、另含一筆快照後樣本依 `period.contains` 排除而不污染合法樣本，皆得 `complete / "1"` 與正確 `sources[].at` | `test_ux5_source_cutoff.py` 4 參數用例於舊版與新版皆通過；`tests/modules/analytics/` + `qa/test_ux_v4_analytics.py` 共 `46 passed, 0 failed, 0 skipped` | 無 |
| 分組與非分組、混合樣本、舊分組 404 與補證／推進快照恢復 | `service.py::_read`（並存缺證與缺分組時合併兩項缺口）；`test_grouped_metric_mixed_samples_withholds_all_groups_blocks_stale_drill_and_recovers` | 舊版對分組指標 `same_source_upgrade_rate` 回 `segmented`。修正版：任一分組含快照後來源時全指標 `unavailable`、`groups=[]`、舊分組下鑽回 `404`；缺組與缺證並存時兩項缺口同時揭露；同快照補證後恢復為 `segmented`（S03 `0.5`、S04 `1` 保留期前來源），推進 `as_of` 至 `+1us` 亦完整恢復 | `test_ux5_source_cutoff.py` 通過；`tests/modules/analytics/ux5-snapshot-consistency.test.mjs` 當月及跨月各 `75 passed, 0 failed, 0 skipped`（exit 0） | UI 測試採 jsdom 與真實 Python 服務 fixture；未啟產品瀏覽器 |
| 租戶、角色隔離與唯讀零業務寫入 | `service.py::_context`, `_read`；`test_role_tenant_isolation_and_zero_business_writes_via_http` | `marketing` 只看摘要仍見缺口、下鑽 `403`；`delivery-operator` 無權看財會指標維持 `restricted` 且下鑽 `403`；`member-a` `403`；偽造 `X-Tenant-Id` `400`；異租戶財會不洩漏主租戶樣本或 `SOURCE_EVIDENCE_GAP`；所有讀取後 `runtime.store.audits()`、`outbox()` 及 M14/M10 repository 完全無寫入 | `test_ux5_source_cutoff.py` 與 `qa/test_ux_v4_analytics.py` 通過（合計 `46 passed, 0 failed, 0 skipped`） | VM 採 `TestClient` 記憶體世界，無 PG 實機與外部網站 |
| 獨立審查與同 SHA 必要 CI | `antigravity2/ux5-kpi-dev-3` 候選交 `Codex` 獨審；hosted GitHub CI | 本輪產出單一候選並以 `ai-status.sh handoff` 送審；待 `Codex` 獨審與同 SHA CI 綠燈後正常合併接回 `UX5-KPI` | 見 `ai-status.sh show UX5-KPI-DEV-3` 與 PR 檢查狀態（pending） | 本機未代行審查、CI 或合併；不宣稱完整 KPI 或外部驗收 |

## 可重跑命令與實跑結果

環境：倉庫 `.venv`（Python `3.12.3`、pytest `9.2.0`）、Node `v22.23.5`。從工作樹根目錄執行：

```sh
export PATH="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin:$PATH"
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH=.:apps/api/src

# 1. 隔離基準重現（BASE_SHA=8cfff916caca9a332b9e5ccb2a53ab4546bb99fe）
old=$(mktemp -d)
git archive "$BASE_SHA" | tar -x -C "$old"
cp tests/modules/analytics/test_ux5_source_cutoff.py "$old/tests/modules/analytics/test_ux5_source_cutoff.py"
(cd "$old" && PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/test_ux5_source_cutoff.py --tb=short -rs)
rm -rf "$old"

# 2. 修後新專項與完整分析＋QA 回歸
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/test_ux5_source_cutoff.py --tb=short -rs
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/ qa/test_ux_v4_analytics.py --tb=short -rs

# 3. 既有前端跨回應與快照一致性測試（當月與跨月）
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
ANALYTICS_TODAY=2027-01-15 node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs

# 4. 差異空白檢查
git diff --check origin/dev...HEAD
```

實跑摘要：
- 舊版最小反例 probe（`SERVICE_VIEW`/`HTTP_VIEW` & `SERVICE_RECORDS`/`HTTP_RECORDS`）：皆重現 `state='complete'`, `value='1'`, `gaps=[]`, `records=[{'state': 'observed', 'sources': []}]`。
- 隔離基準 `8cfff916caca9a332b9e5ccb2a53ab4546bb99fe` 套用新測試：`6 failed, 4 passed, 0 skipped`，退出碼 `1`（6 筆缺失／快照後來源用例皆以 `complete`/`segmented != unavailable` 失敗，4 筆合法邊界／期前用例通過）。
- 修後 `tests/modules/analytics/test_ux5_source_cutoff.py`：`10 passed, 0 failed, 0 skipped`，退出碼 `0`（53.65s）。
- 修後 `tests/modules/analytics/` + `qa/test_ux_v4_analytics.py`：`46 passed, 0 failed, 0 skipped`，退出碼 `0`（152.78s / 2m32s；含 FastAPI/Starlette 既有的 `opentelemetry._logs` 與 `httpx` 棄用警告各 1 則）。
- Node `tests/modules/analytics/ux5-snapshot-consistency.test.mjs`：當月 `75 passed, 0 failed, 0 skipped`（退出碼 `0`，20.85s）；`ANALYTICS_TODAY=2027-01-15` 跨月 `75 passed, 0 failed, 0 skipped`（退出碼 `0`，23.89s）。
- `git diff --check origin/dev...HEAD`：退出碼 `0`（無空白／衝突錯誤）。
