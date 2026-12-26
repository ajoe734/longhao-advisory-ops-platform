# UC-21-G 演練紀錄持久化提案（未編號）

> 狀態：未編號提案，待 DB steward 審查、編列正式 migration 編號及併入核心清單。未套用至正式資料庫，亦未修改 `database/migrations/`。

## 範圍與邊界

- 基準：`origin/dev` (`cee8d164daae97ce22281425637b6d55ffc498a4`)。
- 現行 `0010_recovery_governance.sql` 僅允許 `security_incident`、`privacy_request`、`vendor_engagement`（D/E/F）。
- 本提案（[drill-persistence.up.sql](drill-persistence.up.sql)、[drill-persistence.down.sql](drill-persistence.down.sql)）同時涵蓋：
  1. 擴充 `recovery.governance_revision` 的 `aggregate_type` 約束納入 `recovery_drill`，新增 `recovery_drill_attempt_check` 與部分唯一索引 `recovery_drill_run_once`。
  2. 新增不可變元資料表 `recovery.drill_batch`（將合成批次的 `tenant_id`、`point_id`、`batch_sha256`、`stored_sha256`、`taken_at`、`synthetic` 與完整 8 項 `expected_checks` 核對基準不可變綁定；嚴禁存放 pickle、備份二進位內容、個資或憑證）。
  3. 新增不可變表 `recovery.drill_attempt`（演練嘗試認領紀錄；複合外鍵綁定 `recovery.drill_batch (tenant_id, point_id, batch_sha256)`，執行前先獨立提交，若無對應報告即代表結果未知，跨程序與重試皆不得重複執行）。
  4. 新增不可變表 `recovery.drill_report`（原始演練報告；複合外鍵綁定 `(tenant_id, drill_id, attempt, point_id, batch_sha256)`，與命令匯流排交易解耦，確保 audit/outbox/receipt/revision 任一步回滾後仍保留原始報告）。
- 嚴禁將 pickle、備份二進位內容、個資或憑證寫入任何資料表或事件。
- OPS-01（恢復目標）與 OPS-02（保存與刪除政策）皆未核定，保持停用；不接正式資料或真實外部供應商。

## 安全性與升降級保護

- **升級前置檢查**：鎖定 `recovery.governance_revision`（`ACCESS EXCLUSIVE`，`lock_timeout = '5s'`、`statement_timeout = '120s'`、`search_path = pg_catalog`、`row_security = off`），逐項核對 `0010` 原三類 CHECK 表達式、三張新表尚未存在、強制 RLS 與 `tenant_isolation` 政策（僅限 `longhao_m14`）、PK/UNIQUE/FK 及兩項不可變 trigger。任一漂移或重複套用皆以 `ERRCODE = '55000'` 中止。
- **新表權限與隔離**：`recovery.drill_batch`、`recovery.drill_attempt` 與 `recovery.drill_report` 皆啟用 `ENABLE/FORCE ROW LEVEL SECURITY`、`tenant_isolation` 政策限定 `longhao_m14`、`guard_batch`/`guard_attempt`/`guard_report` + `no_truncate` 呼叫 `core.reject_evidence_mutation()`、`REVOKE ALL FROM PUBLIC`，並僅授與欄位級 `SELECT` 與 `INSERT`（無 `UPDATE`、`DELETE`、`TRUNCATE`）。三表皆以 `CHECK (synthetic IS TRUE)` 阻擋非合成來源，`drill_batch.expected_checks` 以純 JSONB 約束鎖死精確 8 個字串鍵。
- **既有 ACL 保留**：不異動 `recovery` schema 或 `recovery.governance_revision` 既有權限，確保升級後與降級後皆通過 `GOVERNANCE_SCHEMA_SQL`。
- **降級保護**：先凍結演練寫入並驗證 schema 與 `recovery_drill_run_once`；若 `recovery.governance_revision`（`aggregate_type = 'recovery_drill'`）、`recovery.drill_batch`、`recovery.drill_attempt` 或 `recovery.drill_report` 任一表仍有紀錄（含僅有批次或中斷認領紀錄的情況），一律以 `ERRCODE = '55000'` 拒絕降級，須保留歷史並向前修復。

## 單一權威路徑

- `apps/api/src/modules/recovery/drill_postgres_repository.py` 的 `PostgresDrillRepository` 為跨程序持久化時唯一權威 repository：同時實作 `CommandBus` store 介面（`scope`、`committed_version`、`aggregate`、`cases`、`has_receipt`、`actor_active`、`record_denial`、`execute`）與 `DrillAttemptStore`（`save_batch`、`list_batches`、`get_batch`、`claim_attempt`、`save_report`、`get_attempt`、`get_report`）。
- `PersistentDrillAccess` 在每次授權檢查時同時核對職務矩陣與權威 `core.actor`（`actor_type='human'`、`enabled`、`departed_at IS NULL`）；`PostgresDrillRepository.execute` 在重放回執與呼叫 handler 前亦再次強制執行 `actor_active`。
- `DrillPersistenceConfig` 與 `build_persistent_drill_components` 提供正式隔離組裝輔助，待 `composition.py`／`synthetic.py` 納入 `write_scopes` 後接回正式入口。
- `apps/api/src/modules/recovery/synthetic_drill.py` 的 `SyntheticDrills` 已移除 `_reports`、`export_batch`、`load_batch` 與 `pickle`，改採 canonical JSON 批次檔與 `DrillAttemptStore` 綁定 8 項核對基準。
- 連線設定、權限或 RLS/政策異常（含 8 表 / 4 政策核對）時一律回 `503 GOVERNANCE_PERSISTENCE_UNAVAILABLE`（fail-closed），不退回記憶體或雙寫。

## 驗證與 CI 交接

本地隔離 PostgreSQL 16.2（`pgserver` Unix socket cluster）可直接執行，無略過：

```bash
export PYTHONUSERBASE=/home/hsinping_hung_cctech_support_com/.local
export PYTHONDONTWRITEBYTECODE=1
export LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTHONPATH=.:apps/api/src

python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_migration_proposal.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery/test_ux5_drill_postgres_recovery.py
```

CI 交接：本卡不修改 `.github/workflows/ci.yml`。合併後請 CI steward 將下列兩檔加入 `database-runtime-and-isolation` job 的 `TARGETS` 清單（兩檔皆在 PG16 下驗證 `server_version // 10000 == 16`）：
- `tests/modules/recovery/test_ux5_drill_migration_proposal.py`
- `tests/modules/recovery/test_ux5_drill_postgres_recovery.py`

## 與母卡 UX5-OPS 的關係

- 本提案與 `PostgresDrillRepository` 供母卡 `UX5-OPS` 合併後正常同步接回。
- 正式 migration 編號、G3 發布同步恢復契約（`UX5-CATALOG`）、OPS-01/OPS-02 核定、Windows 瀏覽器案例與母卡 `operational_acceptance_sha` / `ux_v5_acceptance_report` 均不在本子卡結案。
