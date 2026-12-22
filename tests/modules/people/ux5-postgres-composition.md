# UX5-PEOPLE-DEV-11 人員資格正式宿主接線驗證

本開發卡接回 [UX5-PEOPLE](../../../project/ux-v5-workpackets/UX5-PEOPLE.md) 的正式宿主 PostgreSQL 儲存接線部分，建立於 DEV-10（`822d89c35e8338517661291a4705f24c54c10397`）的[人員儲存契約](../../../database/proposals/ux-v5/people/people-persistence-contract.md)之上。母卡的畫面、差異表與 FOUNDATION 相依仍留在 `UX5-PEOPLE` 驗收。

## 開工前確認

1. 讀取 [integration.py](../../../apps/api/src/modules/people/integration.py) 的 `build_people`：基準 `822d89c35e8338517661291a4705f24c54c10397` 第 129–142 行仍固定使用 `SQLitePeopleRepository(Path(storage) if storage else None)` 並讀取 `LONGHAO_SYNTHETIC_PEOPLE_DB`，尚未接上 `PostgresPeopleRepository`。
2. 前手（`antigravity2`）環境的遠端推送確認：`GIT_TERMINAL_PROMPT=0 git push --dry-run origin HEAD:refs/heads/antigravity2/ux5-people-dev-11` 回傳 `fatal: could not read Username for 'https://github.com': terminal prompts disabled`。隔離工作樹沒有 GitHub 推送憑證，未搬移憑證，改以本機提交保留並回報完整 SHA 與工作樹路徑。
3. 接手（`claude`）環境：`git push --dry-run origin HEAD:refs/heads/claude/ux5-people-dev-11` 成功，由本分支推送。

## 接手與同步

- 起點為前手提交 `dfbf511c91e84810e2b63babf49b7da5cf2d0509`，原提交、作者與尾註不變；`antigravity2/ux5-people-dev-11` 保留。
- 以正常合併 `0e40b66df425aa1939a59b8864018556e324d32a` 同步 `origin/dev` `fb86910af55b843ac3507e2c6fe2b0bcbe64eff4`，無衝突；相對 dev 的差異仍只有下列 5 個檔案。
- `df88a470a057dae3d9fefd21d51eb0811534077b` 只補強測試，產品碼與前手提交相同：（一）原「執行中斷線」案例只撤銷 `UPDATE` 權限，現另以 `ALLOW_CONNECTIONS false` 讓 PostgreSQL 真正拒絕新連線，並確認驅動訊息帶有資料庫名稱、HTTP 回應與日誌則沒有；（二）外洩檢查由例外末行改為完整 traceback。

## 變更範圍與共用檔邊界

僅修改下列 5 個 `write_scopes` 檔案；未修改 `app.py`、`http.py`、`contracts.py`、`postgres_repository.py`、`repository.py` 或任何共用契約檔：

- [service.py](../../../apps/api/src/modules/people/service.py)：新增 `@runtime_checkable class PeopleRepository(Protocol)`，`PeopleService.__init__` 的 `repository` 參數改標註為 `PeopleRepository`（移除未使用的 `SQLitePeopleRepository` import，更新 `_command` 註解）。
- [integration.py](../../../apps/api/src/modules/people/integration.py)：新增 `PeoplePostgresConfig(dsn=field(repr=False))` 與 `PeopleConfig(PlatformConfig)`（`synthetic_providers: bool = False`、`people_storage: PeoplePostgresConfig = field(repr=False)`）及 `_repository_for(runtime)`。為避免 `longhao_platform.app` 載入時與 `from modules.people.integration import PeopleConfig` 產生循環匯入，將 `longhao_platform.*` 與模組內部匯入移至 `register_shell_source` 定義之後。
- [README.md](../../../apps/api/src/modules/people/README.md)：補充 `## 儲存組裝界線（UX5-PEOPLE-DEV-11）`，說明 `PeopleConfig` 與合成 SQLite（`scripts/recovery_drill.py` 及既有合成測試）的界線。
- [test_ux5_postgres_composition.py](test_ux5_postgres_composition.py)：拋棄式 PostgreSQL 16+ 宿主組裝、重啟恢復、錯誤拒絕、跨租戶／撤權與 closed-by-default 測試。
- 本文件 `tests/modules/people/ux5-postgres-composition.md`。

## 驗收與證據對照

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| `PlatformRuntime.bootstrap` 注入可信設定後只使用 `PostgresPeopleRepository` | `integration.py`: `PeoplePostgresConfig`、`PeopleConfig`、`_repository_for`、`build_people`；`service.py`: `PeopleRepository` | 基準 `build_people` 固定建立 SQLite；修正後 `isinstance(runtime.people.repository, PostgresPeopleRepository)` 且 `is_fake is False`，`SQLitePeopleRepository` 完全未被呼叫，且兩種 import 順序皆成功 | `test_bootstrap_with_people_config_uses_only_postgres_and_ignores_sqlite_env`（pass，0 skip） | hosted CI 於送審後由同候選執行 |
| 正式 HTTP 完成人員異動後關閉並重建 runtime 仍讀回相同投影與原回執 | `integration.py`: `_repository_for`；`test_ux5_postgres_composition.py`: 經 `POST /api/v1/people/staff/{id}/changes` 與 `POST /api/v1/people/changes/{id}/decision` | 舊版重現 `test_baseline_host_restart_loses_people_data` 失敗（exit 1，`AssertionError: assert [] == [{'id': '759c...ion': 2, ...}]`）；修正版 `PeopleConfig` 重啟後 `GET /staff/{id}` 與 `ETag` 完全一致 | `test_unconfigured_synthetic_host_loses_state_and_receipt_on_restart`、`test_http_restart_preserves_projection_receipt_and_adds_no_changes_audit_or_outbox`（pass，0 skip） | 僅用合成身分與資產 |
| 同一冪等鍵重啟後重送只回原回執且不新增異動、稽核或 outbox | `integration.py`、`postgres_repository.py`；重送 `request_change` 與 `decide_change` 原鍵及異內容衝突 | 重啟後重送兩筆命令皆回原 status/body/`ETag` 與 `Idempotency-Replayed: true`；異內容回 `409 PEOPLE_IDEMPOTENCY_CONFLICT`；`people.projection`、`people.command_event`、`core.audit_event`、`core.outbox`、`runtime.store.audits()`、`runtime.store.outbox()` 均無新增 | `test_http_restart_preserves_projection_receipt_and_adds_no_changes_audit_or_outbox`（pass，0 skip） | 無 |
| PG 無法連線或設定無效時明確拒絕且不建立或讀寫 SQLite | `integration.py`: `_repository_for` 檢查型別、`str`、非空白與無 NUL 字元後交由 `PostgresPeopleRepository` | 無效設定回 `500 PEOPLE_PERSISTENCE_INVALID`；不可連線、錯格式、非授權或特權角色回 `503 PEOPLE_PERSISTENCE_UNAVAILABLE`（`retryable=True`）；執行中撤銷 `UPDATE` 權限，或資料庫拒絕新連線後，HTTP 讀寫皆回 `503` 且零新增事件；未建立或修改 `LONGHAO_SYNTHETIC_PEOPLE_DB` | `test_invalid_storage_config_and_unreachable_postgres_refuse_without_sqlite_or_dsn_leak`、`test_post_bootstrap_postgres_outage_fails_closed_without_sqlite_or_dsn_leak`（pass，0 skip） | 無 |
| 連線字串不出現在 `repr`、錯誤回應或日誌 | `PeoplePostgresConfig.dsn` 與 `PeopleConfig.people_storage` 均設 `repr=False`；`PEOPLE_PERSISTENCE_INVALID` 與 `PeoplePersistenceUnavailable` 不帶驅動訊息 | `repr`/`str`、例外與 traceback、HTTP 回應及 `caplog`（DEBUG）皆不含合成帳號、密碼、資料庫名、埠號或角色／表名 | 同上兩測試案例（pass，0 skip） | 無 |
| 跨租戶讀寫遭拒且撤權在重啟後仍然有效 | `integration.py`、`PeopleAuthenticator`、`PostgresPeopleRepository`（RLS + tenant check） | `OtherTenant` 讀列表空、查他租戶人員 `404`、寫入 `403/404`、核准 `404`、偽造 `X-Tenant-Id` 回 `400` 且 `OTHER` 零列；`revoke` 與 `hr-operator` 離職後重建 runtime 仍無法簽署、讀取或重播原鍵（`403`、零新增事件） | `test_cross_tenant_denied_and_revocation_persists_across_restart`（pass，0 skip） | 無 |
| `production` 與未啟用合成 provider 時既有拒絕行為不變 | `integration.py`: `build_people` 保留 `if not runtime.config.synthetic_providers or runtime.config.environment == "production": return None`；`PeopleConfig.synthetic_providers` 預設 `False` | `PlatformConfig`/`PeopleConfig` 在 `synthetic_providers=False` 或 `production` 下 `runtime.people is None`，HTTP 回 `503 PEOPLE_POLICY_NOT_CONFIGURED`，不碰 PG/SQLite；`production` + `synthetic_providers=True` 拋 `SYNTHETIC_PROVIDER_FORBIDDEN`；一般 `PlatformConfig` 合成模式仍用 SQLite | `test_production_and_disabled_synthetic_providers_keep_existing_refusal`（pass，0 skip） | 正式 IdP／證據／研究投影與政策待 `UX5-PEOPLE` 接線 |
| 拋棄式 PG 目標案例實跑零略過，並通過既有 people 與 recovery 回歸 | `tests/modules/people/test_ux5_postgres_composition.py`（使用 `pgserver`，CI 可退回 PostgreSQL 16+ `initdb`/`pg_ctl`） | 目標測試 7/7 通過 0 略過；`tests/modules/people` 136/136 通過 0 略過；`qa/test_ux_v4_people.py` 12/12 通過 0 略過；`tests/modules/recovery` 739 通過 18 略過（皆為既有 governance PG 測試） | 見下方命令與結果表 | 本機 `recovery` 18 skip 為既有限制 |
| 不修改 `app.py`、`http.py`、`contracts.py` 或共用契約檔 | 以模組內匯入順序調整避開循環匯入，未動共用檔 | `git diff --name-only` 僅含 5 個 `write_scopes` 檔案 | 本機 diff 核對 | 無 |

## 實跑命令與結果

### 同步後結果（本候選適用）

- 工作樹：`.artifacts/worktrees/auto/claude-ux5-people-dev-11`；受測版本 `df88a470a057dae3d9fefd21d51eb0811534077b`（其後的提交只改本文件）。
- 直譯器：主工作樹 `.venv/bin/python`（Python 3.12），`PYTHONPATH=.:apps/api/src`。

| 命令 | 退出碼 | 通過／失敗／略過 | 備註 |
| --- | --- | --- | --- |
| `pytest -q -rs tests/modules/people/test_ux5_postgres_composition.py` | 0 | 7／0／0 | 42.95s |
| `pytest -q -rs tests/modules/people` | 0 | 136／0／0 | 含上列 7 項（603.46s） |
| `pytest -q -rs qa/test_ux_v4_people.py` | 0 | 12／0／0 | 53.95s |
| `pytest -q -rs tests/modules/recovery` | 0 | 739／0／18 | 18 skip 皆為既有 `test_ux5_governance_{migration,persistence,restore_drill}.py`，須在授權的 hosted workflow 執行，與 People 無關（161.70s） |
| 反證：`git archive` 副本中令 `_repository_for` 忽略 `PeopleConfig`，重跑目標檔 | 1 | 2／5／0 | 使用 PostgreSQL 儲存的 5 個案例全數失敗；通過的 2 項為未設定儲存的對照與既有拒絕行為（35.03s） |
| `python -m longhao_platform.main --check` | 0 | 通過 | |
| `python scripts/validate_docs.py` | 0 | 通過 | |
| `python scripts/check_public_repository.py` | 0 | 通過 | 2142 files |
| 對 `origin/dev..HEAD` 每筆提交執行 `git show --format= --check` | 0 | 通過 | |

### 前手結果（舊基準 `822d89c35e8338517661291a4705f24c54c10397`，僅供追溯）

修改前重現：`pytest -q -rs tests/modules/people/test_ux5_postgres_composition.py` 退出碼 1，`AssertionError: assert [] == [{'id': '759c...ion': 2, ...}]`。修正後曾得 7 passed，不沿用於本候選。

首輪執行 `tests/modules/people/test_ux5_postgres_composition.py` 為 5 通過、2 失敗，原因皆在測試斷言：
1. `test_unconfigured_synthetic_host_loses_state_and_receipt_on_restart`：重啟後的合成 world 不含舊 `evidence_id`，因此重送回 `422`（證明未找到原回執且重新進入 `apply`），修正斷言為 `replay.status_code == 422` 與 `"Idempotency-Replayed" not in replay.headers`。
2. `test_invalid_storage_config_and_unreachable_postgres_refuse_without_sqlite_or_dsn_leak`：`PeopleConfig` 繼承 `PlatformConfig.bind_host='127.0.0.1'`，修正為在 `storage` 檢查 `"127.0.0.1"`，在 `config` 檢查 `"127.0.0.1:1"` 與 `"people_storage"` 以及帳密／庫名 token。

## CI 選入狀態

`.github/workflows/ci.yml` 的 `contracts-and-documentation` job → `Module test suites` 步驟執行：

```bash
for suite in tests/modules/*/; do
  python -m pytest -q -p no:cacheprovider "$suite" || status=1
done
```

`tests/modules/people/test_ux5_postgres_composition.py` 會自動被 `tests/modules/people/` 群組選入；runner 未安裝 `pgserver` 時會沿用 `initdb`/`pg_ctl` 路徑建立拋棄式 PostgreSQL 16+。

## 尚未完成與外部限制

- **同版 CI**：由送審候選觸發 hosted CI，結果以該候選 SHA 的紀錄為準，本文件不預先宣告通過。
- **母卡接回**：本卡僅交付 `PeopleConfig` 宿主儲存組裝與驗證證據；`UX5-PEOPLE` 的畫面、差異表、正式 migration 晉升、正式 IdP／證據／研究投影接線、保留政策核定與 `FOUNDATION` 相依仍留在母卡驗收。
