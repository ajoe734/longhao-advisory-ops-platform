# UX5-DECISION-DEV-3 決策快照與交易恢復

[UX5-DECISION](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的 UC-05-A～D 共用這條讀取路徑。接回 S05.1 收件清單、S05.2 來源詳情，以及 W02～W04 的重播、來源恢復與共用研究查核。範圍限本機 SQLite adapter、[專測](test_ux5_snapshot_consistency.py) 與本文件。

## 版本與修正位置

| 版本 | 核對依據 |
| --- | --- |
| `origin/dev` 分支起點 | `5cc4b626b8eb2e3b822e94531dbe2daa2a390409`，包含 DEV-2 合併 `c44a74a8701ef60a3271608b1cba25d7db6c3bfe` |
| 首次重現 | `d3e3300e094a75b3d92777259fca3eee8fb9f66a`，只有重現測試，repository 與起點相同 |
| 實作與回歸 | `f1db6e722503d1196517adf0fb5511ae8ae9c938`，修正讀取並加入最初五項專測 |
| 程式與專測 head | `fb43f7978c791abef8286da490e544d9708d930e`，僅再補兩項交易邊界專測 |
| 審查候選 | `codex/ux5-decision-dev-3` 最後一筆只加入本文件。完整候選 SHA 在 PR 與同版 handoff，從候選 checkout 執行 `git rev-parse HEAD` 可核對。 |

[SQLiteDecisionRepository.read](../../../apps/api/src/modules/decision/repository.py) 原先用連線自己的 `RLock` 保護 `_load`。連線的 `isolation_level=None` 讓六次 SELECT 各自結束，另一連線可在兩表之間提交。現在最外層讀取執行一次延遲 `BEGIN`，從第一個 SELECT 到 callback 與結果深拷貝共用快照。SQLite 連線的 context manager 成功時提交、例外時回滾。已在交易內則沿用該交易，由呼叫者決定何時結束。每次 `read` 只呼叫一次 `_load`。

`snapshot` 和 `has_event` 沿用 `read`。同連線在讀取 callback 內再啟動 `atomic` 會被 SQLite 拒絕，寫入應在讀取結束後進行。第二條 WAL 連線可在讀取中提交。WAL 只在暫存測試庫啟用。既有 `atomic`、`BEGIN IMMEDIATE`、`_write`、資料表、OpenAPI、事件及權限皆未改動。

## 觸發情境與驗收

| 觸發情境 | 位置與驗證 | 實測結果與限制 |
| --- | --- | --- |
| 另一連線在 audit 與 outbox 之間提交 | A、B 的 `test_snapshot_keeps_one_version_across_concurrent_commit` 以兩個正式 repository 共用暫存 WAL 庫。讀者 trace 到 outbox SELECT 時，audit 已讀完。寫者透過 `atomic` 同時加入合成 audit 和既有 `decision.case_changed.v1.json` 範例。掛鉤外再確認提交順序，避免 SQLite 忽略掛鉤例外造成假通過。 | 原版同次讀到 `(0, 1)`。修後同次 `(0, 0)`，下一次 `(1, 1)` 且完整快照等於寫者。無 sleep、無重試。此配對只用於該筆合成提交。 |
| callback 變更記憶體資料後拋錯，或載入最後一表失敗 | B 的 `test_callback_failure_releases_transaction_and_discards_changes`、`test_load_failure_releases_transaction_before_next_write`。用 SQLite authorizer 拒絕真實 outbox 讀取。 | 原例外傳出，連線已退出交易。重讀仍空，同連線再經 `atomic` 寫入能讀回完整一對。 |
| 借用交易、巢狀讀取或寫入 | B 的 `test_load_failure_preserves_pending_rows_until_caller_rollback`、`test_reentrant_reads_keep_outer_snapshot_until_callback_returns`、`test_nested_reads_leave_commit_to_atomic`、`test_same_connection_write_cannot_take_over_read_transaction`。 | 外層未提交資料經成功及失敗讀取仍在，呼叫者回滾才消失。重入讀取維持外層版本。外層寫入可正常提交。巢狀寫入失敗後讀寫恢復。 |
| 寫入回滾、來源查核及重送 | C、D 走 `decision/http.py` 的 `/api/v1/decision-events`、`/api/v1/decision-cases`、詳情與 actions，對應 `DecisionInbox.ingest/list_cases/get_case/act`。 | 覆蓋來源未知、衝突與恢復、共用研究範圍及連結時重驗、版本與權限拒絕、outbox 寫入失敗回滾、重啟後重播。 |
| 下游入口與畫面 | D、E 涵蓋 `ModuleFacts.metric`、`SyntheticDecisionReadPort.get_case_for_review`、`resolve_signed_audience` 及收件回執。F 使用 DecisionApi、DecisionInbox、DecisionDetails。 | 合成身分、FastAPI TestClient 及 jsdom 驗證授權、綁定、拒絕、過期版本與重試。外部來源與供應商為替身。 |
| 同版審查、CI、合併 | 交 Antigravity 核對 PR head，後續由 GitHub bus 記錄同版 CI 與獨立的 merge SHA。 | 待候選流程。FOUNDATION、Windows、母卡 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均保留。 |

## 可重跑命令

在本任務工作樹執行，Python 3.12.3、SQLite 3.45.1、pytest 9.2.0、Node v22.23.5。

A 在首次重現版執行 B 的命令，1 failed，退出碼 1。再以同一份最終專測搭配起點原始碼，隔離重跑仍為 1 failed，退出碼 1，斷言為 `(0, 1) == (0, 0)`。

```bash
python3 - <<'PY'
from subprocess import check_output, run
from tempfile import TemporaryDirectory
with TemporaryDirectory() as old:
    def unpack(*args):
        run(["tar", "-xf", "-", "-C", old], input=check_output(["git", "archive", *args]), check=True)
    unpack("5cc4b626b8eb2e3b822e94531dbe2daa2a390409", "apps/api/src", "events/examples/decision.case_changed.v1.json")
    unpack("fb43f7978c791abef8286da490e544d9708d930e", "tests/modules/decision/test_ux5_snapshot_consistency.py")
    raise SystemExit(run(["bash", "-c", "PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/decision/test_ux5_snapshot_consistency.py::test_snapshot_keeps_one_version_across_concurrent_commit --tb=short"], cwd=old).returncode)
PY
```

B～F 共 153 項 Python 測試與 18 項 Node 測試通過，失敗與跳過各 0。相同專測重跑只計一次。C～E 各有一則 Starlette TestClient 使用 httpx 的棄用警告。

| 命令 | 版本與結果 | 退出碼 |
| --- | --- | --- |
| B | 實作版 5 passed，補齊後的程式與專測 head 7 passed | 0 |
| C | 實作版 73 passed，來源恢復 20、來源權威 10、共用研究 43 | 0 |
| D | 實作版 39 passed，決策 21、M05 合成 UAT 16、工作台權限及分析指標各 1 | 0 |
| E | 實作版 34 passed，研究 5、會員研究 5、交付 2、復原 16、決策回執 2、綁定回執 4 | 0 |
| F | 實作版 18 passed，API 與 jsdom 元件 | 0 |
| G | 程式與專測 head 契約檢查通過，240 operations、407 schemas、64 event contracts、447 正例、475 反例 | 0 |

```bash
# B
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/decision/test_ux5_snapshot_consistency.py --tb=short
# C
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/decision/test_ux5_source_recovery.py tests/modules/decision/test_ux5_source_authority.py tests/modules/decision/test_ux5_shared_research_support.py --tb=short
# D
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_decision.py tests/modules/pantheon_intake/test_uat.py qa/test_ux_v5_foundation.py::test_decision_and_pool_workbench_read_boundaries qa/test_ux_v4_analytics.py::test_decision_kpis_require_signed_publication --tb=short
# E
PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v4_research.py qa/test_ux_v4_member_research.py qa/test_ux_v4_delivery.py qa/test_ux_v4_recovery.py tests/e2e/ux4_uat/test_decision_receipts.py tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
# F
node --test tests/modules/decision/ux5-source-recovery.test.mjs
# G
python3 scripts/validate_contracts.py
```

程式與專測 head 相對實作版只變更專測。可在候選 checkout 比對實作與測試內容。

```bash
git diff --exit-code f1db6e722503d1196517adf0fb5511ae8ae9c938 HEAD -- apps/api/src
git diff --exit-code fb43f7978c791abef8286da490e544d9708d930e HEAD -- tests/modules/decision/test_ux5_snapshot_consistency.py
git diff --check 5cc4b626b8eb2e3b822e94531dbe2daa2a390409...HEAD
```

未執行 PostgreSQL migration、實體瀏覽器、Windows 或外部驗收。正式資料庫仍依 [M05 提案](../../../database/proposals/M05/002_decision_inbox.sql) 等待 migration 編號、RLS、授權與交易驗證。未變更正式設定、外部專案或母卡候選。
