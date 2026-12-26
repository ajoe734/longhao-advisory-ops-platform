# UX5-OPS-DEV-28 驗證與交付證據（UC-21-G 跨程序持久化與 G17 副作用守恆）

- **Task ID**: `UX5-OPS-DEV-28`（母卡：`UX5-OPS`）
- **Owner / Reviewer**: `Antigravity2` / `Codex2`
- **Branch / Base**: `antigravity2/ux5-ops-dev-28`，以 `origin/dev` (`cee8d164daae97ce22281425637b6d55ffc498a4`) 為基準。
- **母卡接回位置與參考比對**:
  - 僅接回並補強演練持久化獨立增量，**未搬入** `codex2/ux5-ops` (`bc5864775d31b2204734fa6bf515e1c309d45c33`) 其他未合併改動，**未修改**母卡 `UX5-OPS` 或其候選。
  - 參考草稿 `.artifacts/ux5-support-20261227/UX5-OPS.patch`（對應 bundle HEAD `c01f6fb4306442da74c1cdd2c47553148af5170f`），在本次 `origin/dev` 基礎上補齊：
    1. 未編號 SQL 提案新增不可變表 `recovery.drill_attempt` 與 `recovery.drill_report`（除原草稿擴充 `recovery.governance_revision` 外）。
    2. 新增單一權威 repository `PostgresDrillRepository`（同時實作 `CommandBus` store 與 `DrillAttemptStore`）。
    3. 移除 `SyntheticDrills._reports` 記憶體權威狀態，全面委派給 `attempt_store`。
    4. 新增 G17 四軸副作用計數（`signing`、`payout`、`delivery`、`entitlement`）與任一軸增加即失敗的驗證。
    5. 實跑隔離 **PostgreSQL 16.2**（`server_version_num = 160002`）跨程序重啟、中斷防重、交易失敗/延遲提交回滾恢復、競爭連線與升降級測試，零略過。
- **未核定政策與外部邊界**:
  - OPS-01（RTO/RPO 恢復目標）保持 `targets = None`（`target_result = "target_not_approved"`，不標達標）。
  - OPS-02（保存期限與正式刪除政策）保持停用。
  - 僅使用合成身分、隔離 PG16 與 fake providers，不接正式資料或外部供應商。

## 一、基準缺陷重現（未修改 `origin/dev` `cee8d164`）

| 缺陷 | 觸發條件 | 基準 `cee8d164` 實際輸出 | 結果 |
| --- | --- | --- | --- |
| 1a. 中斷後同鍵重試重跑演練 | `request → approve → run` 於 `_totals` 拋出 `409 DRILL_REPORT_MISSING`，再以同鍵重送 `run` | `DEFECT1 first_run=409:DRILL_REPORT_MISSING retry_same_key=200:verifying` | 缺陷重現（誤重跑並成功） |
| 1b. 中斷後新鍵重試重跑演練 | 同上，再以新 `Idempotency-Key` 重送 `run` | `DEFECT1_NEWKEY first_run=409:DRILL_REPORT_MISSING retry_new_key=200:verifying` | 缺陷重現（誤重跑並成功） |
| 2. 非合成與竄改摘要來源被接受 | 直接傳入 `synthetic=False` 或竄改 `batch_sha256="0"*64` | `DEFECT2 non_synthetic_report_created=True tampered_hash_report_created=True` | 缺陷重現（誤產生報告） |
| 3. 缺跨程序持久化 | 程序 1 `request` 回 200 v1；fresh subprocess `GET` | `DEFECT3 process1_request=200 version=1 has_reports_attr=True` / `DEFECT3 process2_get=404:DRILL_NOT_FOUND` | 缺陷重現（跨程序遺失） |

## 二、§0.7 逐項驗收對應表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 正式演練入口在中斷與重啟後保存原嘗試及未知結果 | `apps/api/src/modules/recovery/drill_ports.py` (`AttemptRecord`, `DrillAttemptStore`)、`drill_repository.py` (`InMemoryDrillAttemptStore`)、`drill_postgres_repository.py` (`claim_attempt`, `save_report`, `get_attempt`)、`synthetic_drill.py`（移除 `_reports`） | 基準 `cee8d164`：`process2_get=404` 且 `has_reports_attr=True` → 修正版：先於獨立交易提交 `recovery.drill_attempt`，無報告時跨程序維持 `outcome_known=False`、`status="approved"` | `test_ux5_synthetic_drill_attempt.py` (8 passed, exit 0)；`test_ux5_drill_postgres_recovery.py` (5 passed, exit 0, PG `160002`) | 本機為 `pgserver` 16.2；hosted CI `database-runtime-and-isolation` 待 PR 觸發與 CI steward 納入 `TARGETS` |
| 同鍵及新鍵重試均不重複執行未知中的演練 | `apps/api/src/modules/recovery/synthetic_drill.py` (`run` 先 `claim_attempt` 再解碼)、`drill.py` (`_has_prior_receipt` + `_scope`)、`drill_postgres_repository.py` (`has_receipt`) | 基準 `cee8d164`：同鍵與新鍵皆回 `200 verifying` → 修正版：同鍵與新鍵皆回 `409 DRILL_REPORT_MISSING`，程序 2 `_totals` 呼叫次數 = `0` | `test_ux5_synthetic_drill_attempt.py::test_an_interrupted_restore_is_never_launched_again`；`test_ux5_drill_postgres_recovery.py::test_cross_process_interruption_blocks_same_and_new_key_retries` (exit 0) | 無 |
| 跨租戶與非合成來源及變更後計畫均被拒絕 | `drill_repository.py` (`validate_attempt_key`, `validate_recovery_point`, `report_to_json`, `report_from_json`)、`synthetic_drill.py`、`drill_postgres_repository.py`（7 表 `FORCE RLS` + 3 表 `tenant_isolation`） | 基準 `cee8d164`：`non_synthetic_report_created=True`、`tampered_hash_report_created=True` → 修正版：拒絶異租戶、`synthetic=False`、錯 `point_id`、竄改 `batch_sha256`、`bool/<=0` 次數與核定後計畫變更（`412`/`404`），不佔用嘗試 | `test_ux5_synthetic_drill_attempt.py::test_only_the_original_synthetic_point_can_claim_an_attempt`；`test_ux5_drill_postgres_recovery.py::test_security_boundaries_plan_changes_and_fail_closed` (exit 0) | 無 |
| 隔離 PG16 實跑跨程序重啟與交易失敗及恢復案例 | `drill_postgres_repository.py` (`PostgresDrillRepository`)、`drill.py` (`_scope`) | 基準 `cee8d164`：無 PG 演練 repository → 修正版：實跑 PG `160002` `spawn` 跨程序重啟重放（`xmin` 四表一致）、`audit/outbox/idempotency/governance_revision/deferred COMMIT` 五類故障回滾後原報告保留且不重跑（`calls=1`, `p2_calls=0`）、兩連線競爭（同鍵 `200 false/true`，異鍵 `200/412`）與 fail-closed (`503`) | `test_ux5_drill_postgres_recovery.py`：5 passed, 0 failed, 0 skipped, exit 0 (178.21s, PG `160002`) | 尚未併入核心 migration 編號；hosted CI `database-runtime-and-isolation` 待 steward 納入 |
| SQL up 與 down 及必要歷史保留均有實際驗證 | `database/proposals/ux-v5/ops/drill-persistence.up.sql`、`drill-persistence.down.sql`、`drill-persistence.md` | 基準 `cee8d164`：無提案 SQL → 修正版：`pglast` AST/PLpgSQL 比對 `0010` 通過；D/E/F 案件與回執升降級前後完全不變且 `GOVERNANCE_SCHEMA_SQL` 皆過；7 項漂移與重複升級拒絕；`drill_attempt`/`drill_report` 禁 `UPDATE`/`DELETE`（`longhao_m14` `InsufficientPrivilege`、superuser trigger `CheckViolation`）；僅有中斷認領紀錄時亦拒絕降級 | `test_ux5_drill_migration_proposal.py`：5 passed, 0 failed, 0 skipped, exit 0 (18.49s, PG `160002`) | 未編號提案，待 DB steward 審查、編列編號與正式套用 |
| 還原後簽署與出款與交付與開通的副作用計數不增加 | `synthetic_drill.py` (`side_effect_counts` 覆蓋 `signing`, `payout`, `delivery`, `entitlement` 四軸並寫入 `checks` + `external_effects`) | 新增完整 seeded world G17 驗證：四軸初始皆 `> 0`，演練前後與重試後皆無增量（`external_effects = 0`）；反向注入任一軸 `+1` 立即導致 `status = "failed"`、`no_external_effect` 失敗 | `test_ux5_synthetic_drill_attempt.py::test_g17_seeded_world_conserves_all_four_side_effect_axes` 及 4 參數反向測試；`test_ux5_drill_postgres_recovery.py::test_cross_process_restart_replay_and_g17_side_effect_conservation` (exit 0) | 僅涵蓋隔離合成世界與 fake providers；G3/G18 外部真實整合仍由其他卡與母卡驗收 |
| 未核定政策不啟用且不接正式資料或外部動作 | `synthetic_drill.py`、`drill_postgres_repository.py`（`CHECK (synthetic IS TRUE)`） | 全程 `targets = None`（`target_result = "target_not_approved"`）、OPS-02 未啟用、未修改 `database/migrations/` 與 `.github/workflows/ci.yml` | `qa/test_ux_v5_ops.py` (23 passed, 0 skipped, exit 0)；`test_ux5_synthetic_drill_attempt.py` & `test_ux5_drill_postgres_recovery.py` | OPS-01 與 OPS-02 仍待具名治理核定 |
| 候選僅含本次獨立增量並取得同版 CI 與獨立審查 | 本次 `write_scopes` 13 檔（見下節） | 無任何 `codex2/ux5-ops` 整包搬入或母卡異動；未改 `composition.py` / `postgres_repository.py` / `api/openapi.yaml` | 靜態驗證：`validate_docs.py` (0)、`validate_contracts.py` (0)、`validate_sql.py` (0)、`git diff --check` (0)；`check_public_repository.py` (1，僅既有未追蹤 worktree symlink `apps/admin/node_modules`) | PR 同版 hosted CI 與 `Codex2` 獨立審查待交接後執行 |

## 三、實際執行命令與結果彙總

環境設定：

```bash
export PYTHONUSERBASE=/home/hsinping_hung_cctech_support_com/.local
export PYTHONDONTWRITEBYTECODE=1
export LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTHONPATH=.:apps/api/src
```

| 命令 | 退出碼 | Pass | Fail | Skip | 耗時／備註 |
| --- | --- | --- | --- | --- | --- |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_migration_proposal.py` | `0` | `5` | `0` | `0` | `18.49s`；PG `160002` |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_synthetic_drill_attempt.py` | `0` | `8` | `0` | `0` | `180.06s` |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_postgres_recovery.py` | `0` | `5` | `0` | `0` | `178.21s`；PG `160002` |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v5_ops.py` | `0` | `23` | `0` | `0` | `352.66s` |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_governance_persistence.py` | `0` | `3` | `0` | `10` | `24.57s`；10 項略過皆為既有 `cluster` fixture（限 GitHub Actions hosted job） |
| `python3 scripts/validate_docs.py` | `0` | - | - | - | 14 modules, 281 operations, 241 acceptance cases, 182 trace rows |
| `python3 scripts/validate_contracts.py` | `0` | - | - | - | 14 modules, 281 operations, 529 schemas, 74 event contracts |
| `python3 scripts/validate_sql.py` | `0` | - | - | - | 14 files, 2819 top-level statements |
| `python3 scripts/check_public_repository.py` | `1` | - | - | - | 僅既有未追蹤 worktree symlink `apps/admin/node_modules: symlink target must not be an absolute path`（依規定保留不更動；13 個任務檔無違規） |
| `git diff --check` | `0` | - | - | - | 無空白或衝突標記問題 |

> 註：首輪測試發現兩處測試檔寫法問題並已修正後重跑全過：(1) `test_ux5_drill_migration_proposal.py` 預期 `RaiseException`，實際 `core.reject_evidence_mutation()` 正確拋出 `CheckViolation` (`append-only evidence`)；(2) `test_ux5_drill_postgres_recovery.py` 初始路由取代方式未生效及 spy 遞迴呼叫 `_totals`，已改為注入 `runtime._recovery_services.drills` 走正式 `create_app` 路徑並先暫存 `orig_totals`。

## 四、變更檔案清單（嚴格限於 `write_scopes` 13 檔）

1. `apps/api/src/modules/recovery/drill_ports.py`
2. `apps/api/src/modules/recovery/drill_repository.py`
3. `apps/api/src/modules/recovery/drill_postgres_repository.py`
4. `apps/api/src/modules/recovery/synthetic_drill.py`
5. `apps/api/src/modules/recovery/drill.py`
6. `database/proposals/ux-v5/ops/drill-persistence.up.sql`
7. `database/proposals/ux-v5/ops/drill-persistence.down.sql`
8. `database/proposals/ux-v5/ops/drill-persistence.md`
9. `tests/modules/recovery/test_ux5_governance_persistence.py`
10. `tests/modules/recovery/test_ux5_drill_migration_proposal.py`
11. `tests/modules/recovery/test_ux5_synthetic_drill_attempt.py`
12. `tests/modules/recovery/test_ux5_drill_postgres_recovery.py`
13. `tests/modules/recovery/ux5-drill-persistence-evidence.md`

## 五、CI Steward 交接與母卡保留項

- **CI 交接（不修改 `.github/workflows/ci.yml`）**：合併後請 CI steward 將下列兩檔加入 `database-runtime-and-isolation` job 的 `TARGETS` 清單（兩檔皆驗證 PG16 `server_version // 10000 == 16`）：
  - `tests/modules/recovery/test_ux5_drill_migration_proposal.py`
  - `tests/modules/recovery/test_ux5_drill_postgres_recovery.py`
- **DB Steward 交接**：審查未編號提案 `database/proposals/ux-v5/ops/drill-persistence.{up.sql,down.sql,md}` 並排定核心 migration 編號。
- **母卡 `UX5-OPS` 保留項（本子卡不代結案）**：
  - G3 發布與 LegendFlow 同步恢復契約（`UX5-CATALOG`）、共用契約 500 修正。
  - S21.2 / S21.3 Windows 瀏覽器驗收案例。
  - OPS-01（恢復目標）與 OPS-02（保存／刪除政策）核定。
  - 母卡 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
