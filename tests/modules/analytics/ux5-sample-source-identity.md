# UX5-KPI-DEV-16 一般分析樣本拒用缺少識別或版本的來源證據

在 `/crm/funnel` 檢視一般分析指標（例如 `signal_processing_time`）時，入期樣本的任一來源若缺少有效的 `module`、`resource`、`id` 或 `version`（含空字串、純空白、全形空白、`None`、非 `Evidence` 元素或非法集合），`AnalyticsService.view` 與 `AnalyticsService.records` 共用的 `_read` 路徑現在都會拒算並隱藏該指標明細，回傳 `unavailable`、空 `records` 與既有缺口訊息「樣本缺少截止前有效來源證據，待核對。」；合法的無連結來源與既有截止時間規則均保留。

## 原卡、接回位置與範圍

- **原卡（母卡）**：`UX5-KPI`（保留原交付、原候選、公司政策、Windows 畫面與營運驗收；本卡不代行外部操作、不修改母卡或其候選）
- **接回位置**：[UX5-KPI-W01](../../../project/ux-v5-workpackets/UX5-KPI.md)、[UC-21-H](../../../docs/ux-v5/text/UC_21.txt) 與 [S21.4](../../../docs/ux-v5/text/S21_4.txt)
- **已查基準與分支同步**：
  - `git fetch origin` 後，`origin/dev` 仍為已查基準 `6f257a06e0b0ba25e59b1c59543700344f019de1`（其後無差異）。
  - 開工時確認 `ai-status.sh list --status in_progress` 為空；`review` 為 `UX5-MATCH-DEV-10`、`integrating` 為 `UX5-SERVICE-DEV-11`，無同範圍在途分析工作。
  - Supervisor 僅在 `/tmp` 執行診斷，沒有需取回的產品修改。
- **隔離分支與提交**：
  - 分支：`antigravity/ux5-kpi-dev-16`（base `dev`）
  - 程式與測試提交（`CODE_SHA`）：`7c9465bb0be312332553a7fb83a79dd0e14b1340`
  - 本文件隨後續獨立 doc commit 收錄於同一 PR；最終候選完整 SHA 以遠端分支、PR head 與 `ai-status.sh handoff` 三方一致為準，交由 `Codex` 依新候選獨審。
- **寫入範圍**：僅限以下三檔（未動 API 契約、事件、權限、UI、資料表或 migration；預置未追蹤的 `apps/admin/node_modules` 未納入提交）：
  - `apps/api/src/modules/analytics/service.py`
  - `tests/modules/analytics/test_ux5_sample_source_identity.py`
  - `tests/modules/analytics/ux5-sample-source-identity.md`

## 正式路徑與修改位置

- `longhao_platform/http.py::create_app` 裝配 `modules/analytics/http.py::analytics_router`。
- `GET /api/v1/analytics/metrics` 與 `GET /api/v1/analytics/metrics/{metric_id}/records` 分別進入 `AnalyticsService.view` 與 `AnalyticsService.records`，兩者共同呼叫 `AnalyticsService._read`。
- [service.py](../../../apps/api/src/modules/analytics/service.py) 的 `_valid_sample_evidence` 原僅檢查 `bool(sample.evidence)`、`ref.at.tzinfo is not None` 與 `ref.at <= period.as_of`，導致缺少來源識別或版本（如 `version=""`）仍被採信。
- 修正後重用同檔既有財務／成本驗證 helper：
  - `_source_key(ref)`：確認 `isinstance(ref, Evidence)` 且 `module`、`resource`、`id` 皆為非空非純空白字串。
  - `_valid_revision(ref, period)`：確認 `version` 為非空非純空白字串、`ref.at` 為具時區偏移的 `datetime` 且 `ref.at <= period.as_of`。
  - 額外確認 `isinstance(sample.evidence, (tuple, list)) and bool(sample.evidence)`，避免非集合輸入拋出例外。
  - 不檢查 `link`／`link_roles`，完整保留合法的無連結來源與既有角色遮蔽行為。
  - 無新增旁路或合成回填。

## 逐項驗證（§0.7 對照表）

最小反例條件：`analyst-reviewer`、`mock_reconciliation`、台北半開期間 `[2026-12-01, 2027-01-01)`、固定時鐘 `2027-01-02T00:00:00Z`，僅把 `signal_processing_time` 第一筆樣本的第一個來源版本改為 `""`。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 正式 HTTP 摘要與明細先重現空白來源版本仍被採用的反例 | `service.py::_valid_sample_evidence`、`AnalyticsService.view`／`records`／`_read`；`test_minimal_counterexample_blank_signal_version_rejected_in_http_and_service` | `6f257a06` 診斷 probe 與 pytest 均重現 `complete`、`"32.5"`、分子 `"65"`、分母 `"2"`、`observations=2`、2 筆明細且 `gaps=[]`（exit 1：`AssertionError: assert 'complete' == 'unavailable'`）→ `7c9465bb` HTTP 與直接呼叫 service 結果相等，皆回 `unavailable`、數值 `null`、`observations=0`、`pending=0`、空明細與 `SOURCE_EVIDENCE_GAP`，同角色 `research_basis_completeness` 仍 `complete` | `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/test_ux5_sample_source_identity.py -k test_minimal_counterexample`；基準 exit 1（1 failed, 26 deselected, 10.38s）；修正後 exit 0（1 passed, 26 deselected, 9.47s） | 合成 `MockFacts` 與固定時鐘，非真實營運來源 |
| 來源識別或版本缺漏時摘要不可計算且明細不暴露無效樣本 | `service.py::_source_key`、`_valid_revision`、`_valid_sample_evidence`；`test_blank_whitespace_and_missing_identity_version_or_time_rejected`（19 例）、`test_empty_or_non_evidence_collection_rejected`（4 例）、`test_multi_source_mixed_invalid_and_swapped_input_orders` | 隔離基準 `6f257a06` 套用最終專項檔：**22 failed, 5 passed, 0 skipped**（exit 1）。`module`/`resource`/`id`/`version` 為 `""`、空白、`\t\n`、`\t\u3000` 時仍回 `complete`；為 `None` 時外洩至 OpenAPI 驗證失敗；`at=None` 或來源元素 `None` 拋 `TypeError`/`AttributeError`。`at_naive`、`at_after_cutoff`、`empty_tuple`、`collection_none` 與正向測試共 5 例原已通過。→ `7c9465bb` **27 passed, 0 failed, 0 skipped**（exit 0），涵蓋單一樣本多來源前後位置對調、多樣本順序對調、同 ID 衝突重送對調（同列衝突與缺證兩缺口）、分組指標 `same_source_upgrade_rate` 單筆空 `id` 擋下全組且舊分組下鑽回 404 `ANALYTICS_GROUP_NOT_FOUND` | 隔離 `git archive 6f257a06` 執行最終專項檔：exit 1（22 failed, 5 passed, 0 skipped, 119.40s）；修正版 `7c9465bb`：exit 0（27 passed, 0 failed, 0 skipped, 115.25s） | 採記憶體合成資料，未起產品伺服器或 PG |
| 合法來源恢復後同快照讀取恢復且無業務寫入；保留合法無連結來源、截止邊界、權限與租戶隔離 | `service.py::_read`、`_context`、`Evidence.view`；`test_valid_linkless_sources_and_cutoff_boundaries_preserved`、`test_http_same_snapshot_recovery_permissions_tenant_isolation_and_zero_writes` | 基準與修正版皆保留合法無連結來源（`link=None` 與角色遮蔽後 `link=None`）、UTC／`+08:00` 精確截止、期前歷史來源（`2026-11-15T08:00:00Z`）與排除期外壞樣本。權限與恢復案例在基準因缺證未拒算而失敗 → 修正版同固定快照 `2027-01-02T00:00:00Z` 恢復後與基線逐欄相等（`complete`、`"32.5"`、2 筆明細、`gaps=[]`）；`research-supervisor` 同見 `unavailable`；`finance-operator`/`delivery-operator` 為 `restricted` 且下鑽 403；`marketing` 見缺口且下鑽 403；`member-a` 403、未登入 401、偽造 `X-Tenant-Id` 400；異租戶 `analyst-reviewer` 200（OpenAPI 合法）且無本租戶資料與缺口；`audits`、`outbox`、`M05`/`M07`/`M08`/`M10`/`M14` repository 零寫入 | 已包含於上方 `test_ux5_sample_source_identity.py` 最終結果（27 passed, 0 failed, 0 skipped, exit 0） | 記憶體合成世界；不含跨機房 PG 回復或實機權限系統 |
| 既有來源截止時間與成本證據回歸通過 | `tests/modules/analytics/`（含 `test_ux5_source_cutoff.py`、`test_ux5_ledger_source_cutoff.py`、`test_ux5_cost_source_evidence.py`、`test_ux5_cost_completeness.py`、`test_ux5_snapshot_consistency.py`）、`qa/test_ux_v4_analytics.py`、`ux5-snapshot-consistency.test.mjs` | `tests/modules/analytics/` 初跑 102 例（75 既有 + 27 新增）為 101 passed / 1 failed / 0 skipped（唯一失敗為新檔 `stale.json()["error"]["code"]` 斷言欄位寫錯，應為頂層 `code`；**既有 75 例全數通過**）。修正該一行斷言後（未改動 `service.py`），重跑新檔 27/27 通過；`qa/test_ux_v4_analytics.py` 22/22 通過；`test_ux5_snapshot_consistency.py` CLI 退出 0；`ux5-snapshot-consistency.test.mjs` 75/75 通過 | 見下節完整命令與實跑統計表；全數零 skipped | 僅既有 `StarletteDeprecationWarning`（httpx）；jsdom 為模擬 HTTP，未啟動瀏覽器或 Playwright |
| 新候選取得獨立審查與同版必要 CI | PR 至 `dev`、遠端分支與 `ai-status.sh handoff` | 待 `Codex` 依最終 `CANDIDATE_SHA` 唯讀獨審並由 GitHub bus 收錄同版 CI 與合併結果 | 交接後由原生狀態與 GitHub PR checks 追蹤 | 公司政策核定、Windows 畫面驗收、真實外部來源與母卡 `UX5-KPI` 營運驗收均保留 |

## 可重跑命令與實跑結果

環境：Python `3.12.3`、pytest `9.2.0`、Node `v22.23.5`。

```sh
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:

# 1. 隔離基準（6f257a06）套用最終專項測試檔
python3 - <<'PY'
from pathlib import Path
from shutil import copyfile
from subprocess import PIPE, Popen, run
from tempfile import TemporaryDirectory
import os, sys

base = "6f257a06e0b0ba25e59b1c59543700344f019de1"
test = "tests/modules/analytics/test_ux5_sample_source_identity.py"
with TemporaryDirectory() as folder:
    with Popen(["git", "archive", base], stdout=PIPE) as archive:
        run(["tar", "-x", "-C", folder], stdin=archive.stdout, check=True)
        assert archive.wait() == 0
    copyfile(test, Path(folder) / test)
    env = dict(os.environ, PYTHONPATH=f"{folder}:{folder}/apps/api/src", PYTHONDONTWRITEBYTECODE="1")
    sys.exit(run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test, "--tb=short", "-rs"], cwd=folder, env=env).returncode)
PY

# 2. 修正後最小反例、專項與既有回歸
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/test_ux5_sample_source_identity.py -k test_minimal_counterexample
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/test_ux5_sample_source_identity.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/
python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v4_analytics.py
python3 tests/modules/analytics/test_ux5_snapshot_consistency.py </dev/null >/dev/null
node --test tests/modules/analytics/ux5-snapshot-consistency.test.mjs
git diff --check 6f257a06e0b0ba25e59b1c59543700344f019de1...HEAD
```

| 執行版本與範圍 | 通過 | 失敗 | 略過 | 耗時 | 退出碼 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 基準 `6f257a06` 最小反例 probe（直接 HTTP） | — | 重現 `complete` / `32.5` / 2 筆明細 | — | 10s | 0 |
| 基準 `6f257a06` 專項最小反例（`test_minimal_counterexample`） | 0 | 1 | 0（26 deselected） | 10.38s | 1 |
| 隔離基準 `6f257a06` 套用最終 `test_ux5_sample_source_identity.py` | 5 | 22 | 0 | 119.40s | 1 |
| 修正版 `service.py` 最小反例 | 1 | 0 | 0（26 deselected） | 9.47s | 0 |
| 修正版 `service.py` 初跑 `tests/modules/analytics/`（75 既有 + 27 新檔，改斷言前） | 101 | 1 | 0 | 170.90s | 1 |
| 修正斷言後最終 `test_ux5_sample_source_identity.py`（未改 `service.py`） | 27 | 0 | 0 | 115.25s | 0 |
| 修正版 `service.py` `qa/test_ux_v4_analytics.py` | 22 | 0 | 0 | 111.62s | 0 |
| 修正版 `service.py` `test_ux5_snapshot_consistency.py` CLI 入口 | 通過 | 0 | 0 | — | 0 |
| 修正版 `service.py` `ux5-snapshot-consistency.test.mjs` | 75 | 0 | 0 | 28.21s | 0 |

備註：上述 `tests/modules/analytics/` 初跑之 1 失敗僅為新測試檔 `stale.json()["error"]["code"]`（`KeyError: 'error'`），改為平台錯誤頂層 `stale.json()["code"]` 後重跑該檔 27/27 通過；`service.py` 在初跑、QA、snapshot CLI/jsdom 與最終 27/27 測試間保持完全相同。因此未重複重跑 75 例未受影響的既有測試，該 75 例既有測試在初跑已全數通過（0 失敗、0 略過）。

## 合併與接回說明

- 完成 `Codex` 獨立審查、同版必要 CI 綠燈並合併至 `dev` 後，接回母卡 `UX5-KPI` 的 **`UX5-KPI-W01`**。
- 本卡不修改母卡狀態，不宣稱母卡公司政策、Windows 畫面驗收、真實供應商連線或營運驗收已完成。
