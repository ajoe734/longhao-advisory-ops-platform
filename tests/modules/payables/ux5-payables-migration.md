# UX5-LEDGER-DEV-8｜應付正式 migration 與提案移除

本次交付接回 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03、W05，對應 UC-15-C 步驟 1、2。只做可獨立驗證的開發：把 [DEV-3 契約](../../../database/proposals/ux-v5/ledger/payables-contract.md)、[DEV-4 提案](payables-postgres-proposal.md)及 [DEV-7 PostgreSQL 接線](ux5-persistent-composition.md)當時引用的 `database/proposals/ux-v5/ledger/payables.sql` 轉為正式編號 migration，刪除該提案 SQL 並修正有效載入入口與文件引用。正式來源接線、支付批次、月結控制總額、S15.3 畫面與母卡外部驗收保留原卡與其候選，未代行。

## 版本與基準

- 分支 `claude/ux5-ledger-dev-8`，從 `origin/dev@2d306238a288d1205f9ba73dde90157732c6de44`（含 [DEV-7 合併 #399](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/399) `f1c3309c121a8160853d391460c9de262ace6016`）開始，`git merge-base --is-ancestor f1c3309c121a8160853d391460c9de262ace6016 HEAD` 退出 0。開工時 `0008_matching.sql` 不在本分支（由 MATCH-DEV-13 另案持有），`0009` 尚未被任何候選占用。
- 工作中途 `origin/dev` 前進一筆 `aef7042f57fffab179fadfde22ffa5efb4d0a870`（UX5-PRICING-DEV-12，僅改 `tests/modules/pricing/*`，與資料庫或本卡檔案無重疊），已 `git fetch origin` 並 `git merge origin/dev`（fast-forward，無衝突）同步，未鎖定候選前完成，不影響本卡任何既有判斷。
- 沒有發現同範圍交付：`git grep` 確認 `database/migrations/0009_payables.sql` 開工前不存在，`finance.payable`／`finance.payable_history` 未出現在 `database/catalog.json`。完整候選 SHA、PR head 與同版 hosted CI 結果以本卡 handoff 與 PR 本文為準。

```
git diff --staged --name-only
  apps/api/src/modules/payables/postgres_repository.py
  database/README.md
  database/catalog.json
  database/data-dictionary.md
  database/migration-operations.md
  database/migrations/0009_payables.sql                 (new; replaces proposals/ux-v5/ledger/payables.sql)
  database/proposals/ux-v5/ledger/payables-contract.md
  database/tools/build_schema.py
  database/tools/verify_database.py
  tests/modules/payables/payables-postgres-proposal.md
  tests/modules/payables/test_payables_migration.py       (new)
  tests/modules/payables/test_persistent_composition.py
  tests/modules/payables/test_postgres_proposal.py
  tests/modules/payables/test_postgres_recovery.py
  tests/modules/payables/ux5-payable-workbench.md
  tests/modules/payables/ux5-persistent-composition.md
  tests/modules/payables/ux5-payables-migration.md         (new; this file)
```

未改 `RefundApproval.tsx`、`database/migrations/0008_matching.sql`、共用 screens、`apps/api/src/modules/payables/{domain,ports,service,composition,http}.py`、central event registry 或其他模組。

## 實作定位

| 路徑 | 核對位置與責任 |
| --- | --- |
| [0009_payables.sql](../../../database/migrations/0009_payables.sql) | 逐字遷入原 DEV-4/DEV-6 提案的 `finance.payable`、`finance.payable_history`、兩個驗證函式、`guard_payable_revision` 觸發器及 `longhao_m14` 欄位級 GRANT；只新增一個 `DO $$` 前置檢查：`to_regclass('internal_audit.sample_lock') IS NULL`（未達乾淨 0007 基準）`OR to_regclass('finance.payable') IS NOT NULL`（已有同名物件，含舊版提案殘留）→ `RAISE EXCEPTION ... USING ERRCODE='55000'`，比照 0006／0007 的既有慣例。不依賴 `0008_matching.sql` 是否存在。 |
| [verify_database.py](../../../database/tools/verify_database.py) | 新增 `PAYABLES_SCHEMA_SQL`：核對兩表 FORCE RLS 與 `tenant_isolation` policy、FK 數量（head 3／hist 3）、UNIQUE 數量（head 1／hist 0）、四個既有觸發器 `fixed_original`／`guard_row`／`guard_row`／`check_revision` 的 `tgfoid`，以及 `longhao_m14` 只有 SELECT、欄位級 INSERT、`updated_at` 欄位 UPDATE（`purpose` 不可 UPDATE），且其他 13 個模組角色無任何權限。`--standalone`／一般 server 兩條路徑均執行；一般 server 另在 `SET LOCAL ROLE longhao_m14` 下核對 `row_security_active`。 |
| [build_schema.py](../../../database/tools/build_schema.py) | 新增 `apply_payables_catalog`：沿用既有 `append_m14_tables` 從 0009 原始碼讀欄位、CHECK、UNIQUE、FK、INDEX，另手動解析 `ALTER TABLE ... ADD CONSTRAINT payable_current_revision` 併入 `finance.payable` 的 constraints。catalog/字典版本 1.3.0→1.4.0。 |
| [README.md](../../../database/README.md)、[migration-operations.md](../../../database/migration-operations.md) | 比照既有 0006／0007 小節格式新增檔案表列與「M14 應付與異人核准」「10. UX5-LEDGER 0009」段落：乾淨 0007 升級步驟、鎖等待與維護窗、放行前查詢、還原程序。 |
| [payables-contract.md](../../../database/proposals/ux-v5/ledger/payables-contract.md) | 「持久化與原卡接回」第 1、2 點改為引用已完成的 0009 與本驗證紀錄，不再是「建議」語氣；標題行補一句指向正式 migration 與本文件。 |
| [postgres_repository.py](../../../apps/api/src/modules/payables/postgres_repository.py) | 僅改模組 docstring，指向 0009 而非提案；`finance.payable`／`finance.payable_history` 表名、`SET LOCAL ROLE longhao_m14`、六表 FORCE RLS 探測等既有邏輯一行未改。 |
| [test_postgres_proposal.py](test_postgres_proposal.py)、[test_persistent_composition.py](test_persistent_composition.py)、[test_postgres_recovery.py](test_postgres_recovery.py) | 三個既有 PostgreSQL 測試入口的 `SCHEMA` 改成只讀 `sorted((.../"database/migrations").glob("*.sql"))`，移除對 `database/proposals/ux-v5/ledger/payables.sql` 的追加載入；未新增任何補 GRANT 的測試程式碼（`git grep -n 'GRANT ' -- 'tests/modules/payables/*.py'` 零命中）。合成測試身分（`payable_user`／`unrelated_user`／`SyntheticChain`／`core.synthetic_fault`）與故障注入維持既有界線，不在測試裡改動正式授權。 |
| [test_payables_migration.py](test_payables_migration.py)（新） | 本卡新增：見下「逐項驗證」。 |

## 逐項驗證

以下節點分見[遷移測試](test_payables_migration.py)、[既有 proposal 測試](test_postgres_proposal.py)和[既有恢復測試](test_postgres_recovery.py)。所有節點均在本機以非特權使用者、私有 Unix socket 實跑，未使用 GITHUB_ACTIONS 門檻（與既有三個入口一致，不需額外 hosted-only gate）。

| 觸發或驗收 | 正式實作與變更 | 可核對結果與限制 |
| --- | --- | --- |
| 正式 numbered_migrations 可建立應付結構且不再追加載入提案 SQL | [0009](../../../database/migrations/0009_payables.sql)；三個既有入口的 `SCHEMA` 改用 `numbered_migrations()` 等效寫法 | `test_postgres_proposal.py`／`test_persistent_composition.py`／`test_postgres_recovery.py` 全量重跑（見下「可重跑命令」B 組），對正式 0001–0007、0009 建表、六版歷程、雙連線競爭、跨租戶隔離、各寫入點故障回滾全部通過，無需提案檔案存在。 |
| 空庫與既有正式基準升級均驗證原件歷史及精確金額 | `test_payables_migration.py::test_offline_clean_upgrade_preserves_unrelated_evidence_and_leaves_payables_empty`、`test_postgres_upgrade_preserves_evidence_rejects_reinstall_and_wrong_access` | 離線單使用者引擎核對升級前後 `core.actor` 合成筆數不變、新表空白、未從既存紀錄推定歷史。一般 server 案例從乾淨 0007 基準升級，接 `stage()` 提交真實六版鏈（含金額、voucher/acceptance/policy JSON），`finance.payable_history` 恰 6 筆。 |
| 正式角色權限與 FORCE RLS 拒絕跨租戶及越權操作 | `PAYABLES_SCHEMA_SQL` 的授權/RLS 中繼資料核對；`test_payables_migration.py` 同一測試內的 RLS WITH CHECK 與跨模組角色拒絕案例 | 同租戶 `tenant_id` 不符 `app.tenant_id` 的真實 INSERT 觸發 `InsufficientPrivilege`（row-level security），非 `longhao_m14` 成員（`longhao_m12` 角色）SELECT 直接拒絕，不回退記憶體。`test_postgres_proposal.py` 既有案例另覆蓋超級使用者、停用／撤權及自核。 |
| 跨程序恢復與原鍵重播不重讀來源或增加業務副作用 | 未改動 `postgres_repository.py` 的交易與查原邏輯；`test_postgres_recovery.py` 全量重跑 | `test_two_process_reconstruction_replays_without_resource_rereads`、`test_two_process_reconstruction_reads_current_and_history` 在 `SCHEMA` 改為純 numbered migrations 後一字未改即全綠，`ProcessPoolExecutor(spawn)` 跨程序查原、來源斷線後仍成功重播。 |
| 競爭及各寫入點失敗完整回滾 | 未改動 `_connection`／`execute`／`_write_revision`；`test_persistent_composition.py` 全量重跑 | `test_dual_connection_cas_on_approval`、`test_dual_connection_same_key_competition`、`test_write_failure_at_each_point_rolls_back_and_allows_retry`、`test_update_failure_on_existing_revision_rolls_back_and_allows_retry`、`test_commit_time_fault_rolls_back_and_allows_retry` 在改用正式 migration 後全部通過。 |
| 刪除被取代的提案 SQL 並修正有效載入入口與文件引用 | `git rm database/proposals/ux-v5/ledger/payables.sql`；三個 PG 入口 `SCHEMA`；[payables-contract.md](../../../database/proposals/ux-v5/ledger/payables-contract.md)、[payables-postgres-proposal.md](payables-postgres-proposal.md)、[ux5-payable-workbench.md](ux5-payable-workbench.md)、[ux5-persistent-composition.md](ux5-persistent-composition.md) 補歷史標示與取代位置連結，原版實跑數字與事實保留不改 | `test_payables_migration.py::test_offline_missing_baseline_or_existing_overlay_refused` 另驗：(a) 缺 0007 基準時 0009 以 55000 拒絕；(b) 已有同名 `finance.payable` overlay（含模擬舊版提案殘留）時以 55000 拒絕且 overlay 內容原樣保留。`git grep -n "proposals/ux-v5/ledger/payables.sql"` 僅餘寫入範圍外的 `tests/diagnostics/ux5-payables-contracts-patch.md`，列入下方「未驗項」。 |
| 同候選取得獨審及必要 CI 並分列實跑與略過結果 | 本文件；[候選生命週期](../../../tools/development-orchestrator/skills/candidate-lifecycle.md) | 見下「可重跑命令」與「本機結果」；Antigravity 獨審同一候選 SHA，GitHub bus 另記 CI 與 merge。本卡不代填母卡 `operational_acceptance_sha`。 |

## 可重跑命令

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9、PostgreSQL 16.2（`pgserver` 內附）。在工作樹根目錄執行，未啟動一般後端、產品服務、瀏覽器或 Docker Compose；非特權使用者，各測試各自 `initdb`、私有 Unix socket、無 TCP、清除 `libpq` 環境。A–E 有重疊，不加總。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
check_cases() { python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
# A 本卡新增：遷移專屬（離線 + 一般 server）
check_cases tests/modules/payables/test_payables_migration.py
# B 既有三個 PostgreSQL 入口改用正式 numbered_migrations 後的全量重跑
check_cases tests/modules/payables/test_postgres_proposal.py
check_cases tests/modules/payables/test_persistent_composition.py
check_cases tests/modules/payables/test_postgres_recovery.py
# C 記憶體命令、HTTP 與完整模組回歸（未改動，確認無破壞）
check_cases tests/modules/payables/
# D 受影響 M14 回歸
check_cases tests/modules/finance_control
check_cases qa/test_platform_runtime.py qa/test_synthetic_world.py
# E 離線結構/授權驗證器
python3 -B database/tools/verify_database.py --standalone
python3 -B database/tools/verify_database.py --ephemeral
# F catalog/字典可重建性與中央契約、公開倉庫檢查
python3 -B database/tools/build_schema.py
git diff --exit-code -- database/catalog.json database/data-dictionary.md
git diff --exit-code 2d306238a288d1205f9ba73dde90157732c6de44 -- 'database/migrations/000[1-7]*'
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
! git grep -n 'GRANT ' -- 'tests/modules/payables/*.py'
```

## 本機結果

| 組別 | 通過 | 失敗 | 略過 | 結果 |
| --- | ---: | ---: | ---: | --- |
| A | 3 | 0 | 0 | 退出 0（2 離線 + 1 一般 server） |
| B | 43 + 19 + 3 = 65 | 0 | 0 | 退出 0；與改動前（提案追加）行為一致，全部改讀正式 0009 |
| C | 118 | 0 | 0 | 退出 0（含 A/B 之外的 test_commands.py、test_http.py 及既有 proposal/recovery/composition 全量），89.83 秒 |
| D | 53 + 27 | 0 | 0 | 退出 0 |
| E | — | 0 | 0 | 兩模式均 `status:"passed"`；standalone 52 項斷言，ephemeral 另加 22 項（`tests/002_rls_roles.sql`、`tests/003_aml_cft.sql`）共 74 項，`payables_schema_metadata`／`payables_m14_rls_active` 均 `passed` |
| F | — | — | — | `build_schema.py` 重跑後 `git diff` 對 catalog/字典零差異（確認可重建、無漂移）；0001–0007 相對基準 SHA 零差異；SQL 12 檔 2791 陳述；契約 14 模組、240 操作、407 schemas、64 事件，正例 447、負例 475；公開倉庫定向檢查 2073 檔；`validate_docs.py` 補本文件後零斷鏈；測試 Python 無 `GRANT ` 補權字串 |

`python3 -m pyflakes apps/api/src/modules/payables/*.py tests/modules/payables/test_payables_migration.py tests/modules/payables/test_postgres_proposal.py tests/modules/payables/test_persistent_composition.py tests/modules/payables/test_postgres_recovery.py` 除既有的 `case`／`revisions` 當作 pytest fixture 間接匯入（與 `test_postgres_proposal.py` 原有同型態警告一致，非本卡新增問題）外無其他輸出。

## Hosted 核對

H 由[既有 CI](../../../.github/workflows/ci.yml) 的 `database-runtime-and-isolation`（`python database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL`）與 `contracts-and-documentation` → `Module test suites` 對 `tests/modules/payables/` 的既有迴圈執行，交審時由 PR 本文與 handoff 附最終 SHA、實際 run 連結，Antigravity 獨審與 GitHub bus 收錄的同版 CI、merge 分別核對。本機所有案例（含 A/B 的雙連線、CAS、跨程序測試）在本沙箱內即可完整執行，不受「VM 限制禁止啟動一般服務」條款限制，因為沙箱內只啟動私有 Unix socket 的測試用 PostgreSQL（`pg_ctl`／`pgserver`），不是產品服務、預覽伺服器或 Docker Compose。

## 未驗項與具體限制

- `tests/diagnostics/ux5-payables-contracts-patch.md` 仍保留對已刪除 `database/proposals/ux-v5/ledger/payables.sql` 的歷史引用；該檔不在本卡 `write_scopes`，未修改，留供後續卡或 Supervisor 核對後處理。
- 正式來源接線（`finance_control/plugin.py` 的單一組裝點）、S15.3 畫面、付款批次、異人放行、銀行對帳、會計過帳、公司核決政策（[BIZ-FIN-01](../../../docs/18-decision-register.md)）及母卡外部驗收仍交回 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03/W05 與母卡流程，本卡不代填。
- 本卡未啟動一般後端、產品服務、瀏覽器或 Docker Compose；hosted CI 的實際 run 連結、job 名稱與 checkout SHA 待候選交審時由 handoff 補齊。
