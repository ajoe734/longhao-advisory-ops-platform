# UX5-OPS-DEV-28 驗證與交付證據（UC-21-G 跨程序持久化與 G17 副作用守恆）

- **Task ID**: `UX5-OPS-DEV-28`（母卡：`UX5-OPS`）
- **Owner / Reviewer**: `Antigravity2` / `Codex2`
- **Branch / Base**: `antigravity2/ux5-ops-dev-28`，以 `origin/dev` (`cee8d164daae97ce22281425637b6d55ffc498a4`) 為基準。
- **前一候選 SHA（首審退修來源）**: `949231a49d3eaa873e62e4fa65b245ad36562bc7`（PR #626，`Codex2` 首審 `reopen` 退回 4 項 finding）。
- **目前狀態**: **WIP anchor commit（非 review candidate；等待 Supervisor 擴充 `write_scopes`）**。
  - 現行 13 檔 `write_scopes` 內已完成 **F2、F3、F4 全部實修與驗證**，以及 **F1 全部後端持久化組件**（`recovery.drill_batch`、`DrillPersistenceConfig`、`PersistentDrillAccess`、`build_persistent_drill_components`、移除跨程序傳遞 `batch`）。
  - **尚待 Supervisor 擴充 `write_scopes` 加入以下 2 檔後才可完成 F1 正式入口接線並交審**：
    - `apps/api/src/modules/recovery/composition.py`
    - `apps/api/src/modules/recovery/synthetic.py`
- **母卡接回位置與參考比對**:
  - 僅接回並補強演練持久化獨立增量，**未搬入** `codex2/ux5-ops` (`bc5864775d31b2204734fa6bf515e1c309d45c33`) 其他未合併改動，**未修改**母卡 `UX5-OPS` 或其候選。
  - 參考草稿 `.artifacts/ux5-support-20261227/UX5-OPS.patch`（對應 bundle HEAD `c01f6fb4306442da74c1cdd2c47553148af5170f`）。
- **未核定政策與外部邊界**:
  - OPS-01（RTO/RPO 恢復目標）保持 `targets = None`（`target_result = "target_not_approved"`，不標達標）。
  - OPS-02（保存期限與正式刪除政策）保持停用。
  - 僅使用合成身分、隔離 PG16 與 fake providers，不接正式資料或外部供應商。

## 一、基準缺陷重現（`origin/dev` `cee8d164`）

| 缺陷 | 觸發條件 | 基準 `cee8d164` 實際輸出 | 結果 |
| --- | --- | --- | --- |
| 1a. 中斷後同鍵重試重跑演練 | `request → approve → run` 於 `_totals` 拋出 `409 DRILL_REPORT_MISSING`，再以同鍵重送 `run` | `DEFECT1 first_run=409:DRILL_REPORT_MISSING retry_same_key=200:verifying` | 缺陷重現（誤重跑並成功） |
| 1b. 中斷後新鍵重試重跑演練 | 同上，再以新 `Idempotency-Key` 重送 `run` | `DEFECT1_NEWKEY first_run=409:DRILL_REPORT_MISSING retry_new_key=200:verifying` | 缺陷重現（誤重跑並成功） |
| 2. 非合成與竄改摘要來源被接受 | 直接傳入 `synthetic=False` 或竄改 `batch_sha256="0"*64` | `DEFECT2 non_synthetic_report_created=True tampered_hash_report_created=True` | 缺陷重現（誤產生報告） |
| 3. 缺跨程序持久化 | 程序 1 `request` 回 200 v1；fresh subprocess `GET` | `DEFECT3 process1_request=200 version=1 has_reports_attr=True` / `DEFECT3 process2_get=404:DRILL_NOT_FOUND` | 缺陷重現（跨程序遺失） |

## 二、首審退修逐項重現（`949231a49d3eaa873e62e4fa65b245ad36562bc7`）與修復結果

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `949231a4` 重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **F1** 正式入口未接持久化、重啟靠父程序傳 `batch` | `database/proposals/ux-v5/ops/drill-persistence.{up,down}.sql`（新增 `recovery.drill_batch` 並加複合外鍵）、`drill_ports.py` (`BatchManifest`, `save_batch`/`list_batches`/`get_batch`)、`drill_postgres_repository.py` (`DrillPersistenceConfig`, `PersistentDrillAccess`, `build_persistent_drill_components`, 8 表/4 政策 RLS guard)、`synthetic_drill.py` (`batch_dir` 原子檔案寫讀、移除跨程序傳遞 `batch`) | 舊版 `949231a4`：`grep -rn "PostgresDrillRepository" apps/` 僅見定義行 `drill_postgres_repository.py:59`；`_mounted` 覆寫 `_recovery_services` 且父程序傳回 `batch` → 本輪後端完成：跨程序只傳 `(app_dsn, batch_dir, uid)`，程序 2 自 PG `recovery.drill_batch` + `batch_dir` 取回可信原批次且不回退記憶體；`build_persistent_drill_components` 已就緒 | `test_ux5_drill_migration_proposal.py` (5/5, PG `160002`, exit 0)；`test_ux5_drill_postgres_recovery.py` (7/7, PG `160002`, exit 0) | **Blocker**：`composition.py` 與 `synthetic.py` 不在現行 13 檔 `write_scopes`，`_mounted` 暫仍以 `build_persistent_drill_components` 接上 `runtime._recovery_services`。待 Supervisor 擴充 scope 後移除該覆寫並補正式入口兩程序 HTTP 測試後再交審 |
| **F2** `load_batch`/`run` 接受未綁計畫的 `expected`（空 `{}` 仍 `passed=True`）及 `pickle` 解碼 | `drill_ports.py` (`EXPECTED_CHECK_CODES`, `SIDE_EFFECT_AXES`)、`drill_repository.py` (`validate_expected_checks`, `validate_batch_manifest`)、`drill.py` (`_report` 強制唯一碼、`batch_integrity`、4 軸 `side_effects_*` 且完整性通過時必備全部 8 項業務核對)、`synthetic_drill.py`（移除 `pickle`、`export_batch`、`load_batch`；改 canonical JSON `uc21g-synthetic-batch-v1` + `O_NOFOLLOW` 防 symlink + `stored_sha256` + 解碼前驗信封）、`drill-persistence.up.sql`（純 JSONB `CHECK (...) IS TRUE` 鎖精確 8 字串鍵） | 舊版 `949231a4` 實測輸出：`F2 expected_keys_exported=['deliveries', 'entitlements', 'journal_balance', 'payments_paid', 'record_counts', 'refunds', 'research_versions', 'signature_evidence'] passed=True check_codes=['batch_integrity', 'side_effects_signing', 'side_effects_payout', 'side_effects_delivery', 'side_effects_entitlement', 'approved_batch', 'no_external_effect']` → 修正版：移除 `export_batch`/`load_batch` 與 `pickle`；`drill._report` 缺任一核對即拋 `409 DRILL_REPORT_INVALID`；篡改 `batch_dir` JSON（含空 `expected={}`）於認領前即拋 `412 DRILL_PLAN_CHANGED`（`attempt is None`）；損毀批次跨程序仍保留 `batch_integrity=False` 失敗報告；PG16 `CHECK` 拒絕 `{}`/缺鍵/多鍵/非字串/`synthetic=false` | `test_ux5_synthetic_drill_attempt.py::test_untrusted_batch_backdoors_removed_and_incomplete_report_rejected` (pass)；`test_ux5_drill_postgres_recovery.py::test_cross_process_damaged_batch_fails_integrity_and_tampered_file_refuses_claim` (pass, PG `160002`)；`test_ux5_drill_migration_proposal.py::test_drill_attempt_and_report_rls_immutability_and_downgrade_protection` (pass, PG `160002`, 含 `IS TRUE` 修正後重跑) | 僅涵蓋合成批次與隔離 JSON 儲存；正式外部備份原件契約不在本卡範圍 |
| **F3** G17 計數漏重送、混合列數與呼叫數、測試 mock 計數器 | `synthetic_drill.py`（新增 `_install_provider_probes` 單調包裝 `M07.signature_provider.create_session`、`M02.service.signature_provider.create_session`、`M14.refund_provider.submit`、`M09.channel_send.send`；新增 `AxisSnapshot`、`side_effect_snapshot`、`side_effect_deltas`，分軸獨立追蹤 `provider_calls`、`action_records` 與既有列欄位摘要 `state_fingerprints`） | 舊版 `949231a4` 實測輸出：`F3a delivery_send outcomes=(accepted,accepted) counts=(3,4,4)`、`F3b entitlement_mutate (active->suspended) counts=(2,2)` → 修正版：同鍵兩次 `send` 的 `provider_calls` 與 `delivery` 計數皆嚴格 `+1, +1`；不 mock 計數器下，真實觸發 `signing_m07`/`signing_m02`/`payout`（重複 submit 拋 `already submitted` 仍計數）/`delivery_resend`（重送既有已接受 key）/`entitlement`（寫入新 `EntitlementDecision`）皆使演練 `failed` 且 `no_external_effect=False`；既有列原地變更（列數不變）於四軸皆使演練 `failed`；PG16 跨程序 `replay`/`stale`/`retry` 前後 `side_effect_snapshot()` 完全一致 | `test_ux5_synthetic_drill_attempt.py`（14/15 + `payout` 補種子後 1/1 = 15/15 全過，無任何 mock 計數器）；`test_ux5_drill_postgres_recovery.py`（程序 1/2 皆斷言 `side_effect_snapshot()` 相等，7/7 pass） | 僅涵蓋隔離合成世界與 fake providers；G3/G18 真實外部整合仍由其他卡與母卡驗收 |
| **F4** `core.actor` 啟用/離職檢查未被演練呼叫，持久化路徑僅查合成 roster | `drill_postgres_repository.py`（新增 `actor_active(actor)` 查詢 `core.actor WHERE tenant_id=%s AND id=%s AND actor_type='human' AND enabled AND departed_at IS NULL`；`execute()` 在查回執重放與呼叫 handler **之前**強制執行 `actor_active`；新增 `PersistentDrillAccess` 同時核對職務矩陣與 `actor_active`） | 舊版 `949231a4`：`grep -rn "committed_version" apps/api/src/modules/recovery/drill*.py` 僅見定義行 `drill_postgres_repository.py:142`；`_mounted` 僅用 `Duties` 查合成 roster → 修正版：在 `principal` 仍有效情況下將 `core.actor.enabled=false` 或 `departed_at=now()`，實測 `GET /recovery-drills`、`GET /{uid}`、已提交鍵重放（無 `idempotency-replayed` header）、已核定 `run`（`repo.get_attempt(...) is None` 未認領）及直呼 `repo.execute()` 重放一律回 `403 DRILL_ACCESS_DENIED`；恢復啟用並清空 `departed_at` 後三者皆正常通過 | `test_ux5_drill_postgres_recovery.py::test_authoritative_actor_disabled_and_departed_rejected_before_read_replay_and_claim` (pass, PG `160002`) | 權限矩陣本身仍為合成測試設定，正式權限矩陣待核定 |
| 隔離 PG16 SQL up/down、RLS 與不可變歷史保留 | `drill-persistence.{up,down}.sql`、`drill-persistence.md`、`drill_postgres_repository.py`（8 表/4 政策 guard） | 首輪 PG16 實測攔截 `expected_checks` `CHECK` 三值邏輯漏洞（缺鍵回 `NULL` 被 PG 視為合法），已加 `) IS TRUE` 修正；`drill_batch` / `drill_attempt` / `drill_report` 皆驗證 RLS 跨租戶隔離、`longhao_m14` 禁 `UPDATE`/`DELETE`、superuser trigger 禁刪、`drill_attempt -> drill_batch` FK、`drill_report -> drill_attempt` FK、任一表有資料（含僅有 `drill_batch`）皆拒絕降級；`drill_batch` 與 `drill_attempt` `NO FORCE ROW LEVEL SECURITY` 漂移皆回 `503` | `test_ux5_drill_migration_proposal.py` (5/5, PG `160002`, exit 0, 於 `IS TRUE` 修正後實跑)；`validate_sql.py` (pass, exit 0) | 未編號提案，待 DB steward 審查編列編號；`test_ux5_drill_postgres_recovery.py` 將於擴充 `write_scopes` 完成 F1 正式入口接線後以最終 SQL 全量重跑 |
| 未核定政策停用 & 既有回歸 | `synthetic_drill.py`、`drill_postgres_repository.py` | 全程 `targets=None`（`target_not_approved`）、OPS-02 停用、未改 `database/migrations/` 與 `.github/workflows/ci.yml` | `qa/test_ux_v5_ops.py` (23 passed, 0 skipped) + `test_ux5_governance_persistence.py` (3 passed, 10 skipped hosted-only `cluster` fixture)；合計 26 passed, 10 skipped, 0 failed, exit 0 | OPS-01 與 OPS-02 待具名治理核定；10 項 hosted-only 測試須於 authorized hosted workflow 執行 |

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
| `949231a4` 缺陷重現 probe（F1/F2/F3/F4，唯讀未改檔前） | `0` | - | - | - | `F2 passed=True`、`F3a counts=(3,4,4)`、`F3b counts=(2,2)`、`F1`/`F4` grep 確認未接線 |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_migration_proposal.py`（首輪） | `1` | `4` | `1` | `0` | PG `160002`；攔截 `expected_checks` `CHECK` 缺鍵 `NULL` 三值邏輯問題 |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_migration_proposal.py && python3 scripts/validate_sql.py`（修正 `) IS TRUE` 後） | `0` | `5` | `0` | `0` | `30.14s`；PG `160002`；`validate_sql.py` 14 files, 2819 top-level statements |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_synthetic_drill_attempt.py`（首輪） | `1` | `14` | `1` | `0` | `283.06s`；唯一失敗為新測試 `payout` 案例在空 `submit_calls` 上 `next(iter(...))` 拋 `StopIteration` |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs -k "test_g17_real_provider_calls_and_actions_fail_the_drill_without_mocking_counters and payout" tests/modules/recovery/test_ux5_synthetic_drill_attempt.py`（補 pre-submit seed 後） | `0` | `1` | `0` | `0` | `29.80s`；驗證真實 duplicate submit 拋 `already submitted` 仍觸發 `side_effects_payout` 失敗 |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_postgres_recovery.py` | `0` | `7` | `0` | `0` | `368.23s`；PG `160002`；註：於 `drill-persistence.up.sql` 補 `) IS TRUE` 前啟動（對合法 8 鍵資料等價；最終 SQL 將於 F1 正式入口接線後全量重跑） |
| `python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v5_ops.py tests/modules/recovery/test_ux5_governance_persistence.py` | `0` | `26` | `0` | `10` | `340.93s`；`qa/test_ux_v5_ops.py` 23 passed / 0 skipped；`test_ux5_governance_persistence.py` 3 passed / 10 skipped（限 GitHub Actions hosted job） |
| `python3 scripts/validate_docs.py && python3 scripts/validate_contracts.py && python3 scripts/validate_sql.py && git diff --check` | `0` | - | - | - | `validate_docs` 14 modules / 281 ops / 241 acceptance / 182 trace；`validate_contracts` 529 schemas / 74 event contracts；`validate_sql` 14 files / 2819 statements |

## 四、變更檔案清單（嚴格限於現行 `write_scopes` 13 檔）

1. `apps/api/src/modules/recovery/drill_ports.py`
2. `apps/api/src/modules/recovery/drill_repository.py`
3. `apps/api/src/modules/recovery/drill_postgres_repository.py`
4. `apps/api/src/modules/recovery/synthetic_drill.py`
5. `apps/api/src/modules/recovery/drill.py`
6. `database/proposals/ux-v5/ops/drill-persistence.up.sql`
7. `database/proposals/ux-v5/ops/drill-persistence.down.sql`
8. `database/proposals/ux-v5/ops/drill-persistence.md`
9. `tests/modules/recovery/test_ux5_governance_persistence.py`（相對 `origin/dev` 既有增量，本輪未變）
10. `tests/modules/recovery/test_ux5_drill_migration_proposal.py`
11. `tests/modules/recovery/test_ux5_synthetic_drill_attempt.py`
12. `tests/modules/recovery/test_ux5_drill_postgres_recovery.py`
13. `tests/modules/recovery/ux5-drill-persistence-evidence.md`

## 五、Supervisor Scope 協調請求（解除 F1 最後接線阻擋）

請 Supervisor 協助將以下 2 檔加入 `UX5-OPS-DEV-28` 的 `write_scopes`：
- `apps/api/src/modules/recovery/composition.py`（新增可配置隔離組裝入口，以 `build_persistent_drill_components` 接上同一 `PostgresDrillRepository` 管理版本、回執、批次與嘗試報告；非合成與正式外部仍關閉）
- `apps/api/src/modules/recovery/synthetic.py`（支援傳入持久化 `drill_source`／`drill_access` 或共用 `DRILL_DUTIES`）

擴充後下一輪將：
1. 接回正式組裝入口並移除 `test_ux5_drill_postgres_recovery.py:_mounted` 對 `runtime._recovery_services` 的覆寫。
2. 於最終程式碼與最終 `drill-persistence.up.sql` 重跑全套測試（`test_ux5_drill_migration_proposal.py`、`test_ux5_synthetic_drill_attempt.py`、`test_ux5_drill_postgres_recovery.py`、`qa/test_ux_v5_ops.py`、`test_ux5_governance_persistence.py` 及靜態檢查）。
3. Commit、push 並正式 `handoff` 給 `Codex2` 審查。

## 六、CI Steward 交接與母卡保留項

- **CI 交接（不修改 `.github/workflows/ci.yml`）**：合併後請 CI steward 將下列兩檔加入 `database-runtime-and-isolation` job 的 `TARGETS` 清單（兩檔皆驗證 PG16 `server_version // 10000 == 16`）：
  - `tests/modules/recovery/test_ux5_drill_migration_proposal.py`
  - `tests/modules/recovery/test_ux5_drill_postgres_recovery.py`
- **DB Steward 交接**：審查未編號提案 `database/proposals/ux-v5/ops/drill-persistence.{up.sql,down.sql,md}` 並排定核心 migration 編號。
- **母卡 `UX5-OPS` 保留項（本子卡不代結案）**：G3 發布與 LegendFlow 同步恢復契約（`UX5-CATALOG`）、共用契約 500 修正、S21.2/S21.3 Windows 瀏覽器驗收、OPS-01/OPS-02 核定、母卡 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
