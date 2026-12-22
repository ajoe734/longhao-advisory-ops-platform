# UX5-OPS-DEV-24｜UC-21 治理資料遷移與原請求恢復

接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) W02、W04、W05。UC-21-D/E/F 對應 S21.3 資安與個資、S21.2 供應商，UC-21-G 接回隔離還原。這次交付後端與資料驗證，畫面、原卡及其候選不變。

## 基準與審查範圍

- 分支 `codex/ux5-ops-dev-24` 從 `origin/dev` 的 `b1da78b6b9685927d9222b9fde21c2630b4f6554` 開始。兩次 `git merge-base --is-ancestor` 均退出 0，已包含 [DEV-22 #395](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/395) 的 `7bafa35ee6af793308ed72f621426c6fdcfd80ba` 和 [DEV-23 #408](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/408) 的 `74193271ac02e968a9fdd27d3146c83d98e98bd5`。從 DEV-23 到基準，治理 repository、舊 SQL、持久化及還原工具與測試無差異。
- 正式編號到 0009。開工時查過任務狀態、兩個並行工作範圍與開放 PR 的檔案，無其他 0010 或共用產生器、驗證器、catalog、字典寫入者。本卡首次交審，作者 Codex，指定 Claude 獨審。無前輪退修。
- 程式、測試、SQL 和生成資料定版 `d9e4e93e0d1743aef925928242cc85788f7bf1d8`。其後只改文件。完整候選以此卡 handoff、遠端分支與 PR head 三者相同的 SHA 為準。請核對全部提交及完整差異，包含舊 SQL 刪除。CI 的測試合併提交、候選、獨審與最終 merge 分列。

## 驗收與缺陷追蹤

| 觸發／驗收 | 實作依據與測試 | 重現、修正及證據 | 邊界 |
|---|---|---|---|
| 正式清單缺治理表 | [0010](../../../database/migrations/0010_recovery_governance.sql)、[持久化測試](test_ux5_governance_persistence.py) 的 test_offline_numbered_install | A 在 `0c282c15ceaf47d13fdff96e93c5fbd1a605a2c7` 只套 0001–0009，退出 1，PG 報 `relation "recovery.governance_revision" does not exist`。加入 0010 後在 `3c64fc0ef82bfe77bde16fe6f4a63369f4dd5d7c` 同案通過，退出 0。最終版另以 M14 讀取 repository 所需欄位。 | 離線引擎可查結構，不能證明一般登入 RLS。 |
| 空庫與有資料升級 | [遷移測試](test_ux5_governance_migration.py) 的 test_clean_install、test_upgrade_preserves_every_key_and_column。[生成器](../../../database/tools/build_schema.py) 讀 0010，產出 [catalog](../../../database/catalog.json) 與[字典](../../../database/data-dictionary.md) | B 比對空庫、升級後十欄的順序、欄名、型別、必填及預設值，無治理回填。以正式 seed 加合成回執、稽核，依實際 PK 對照 114 表 107 列全部欄位，含複合鍵、金額精度與 infinity。最初兩個單程序的時區不同，窄測 4 過 1 敗。固定兩次快照的 UTC 輸出後單案及 B 皆過。 | 只驗合成量，實際負載、備份與維護窗按[升級程序](../../../database/migration-operations.md#11-uc-21-0010)另驗。 |
| 缺少基準、既有命名空間或重跑 | 0010 前置條件、test_refuses_missing_baseline_and_occupied_namespace、test_hosted_permissions_immutability_and_repeat_install | B 先在缺 0009 時拒絕，再拒絕空 schema 和保有原件的 schema。H 於真命令提交後要求 55000、OID 不變、可重播、四表原件不變。 | 無舊提案自動轉換。 |
| FORCE RLS、政策適用角色、讀寫與不可變原件 | [驗證器](../../../database/tools/verify_database.py) 的 GOVERNANCE_SCHEMA_SQL、[repository](../../../apps/api/src/modules/recovery/postgres_repository.py) 的 _connection、test_verifier_rejects_policy_trigger_and_acl_drift | B 兩次乾淨檢查間攔下 19 個獨立故障，含錯誤角色、額外政策、兩個 predicate、停用觸發器、表級或單欄授權漂移。只在回滾的故障交易中注入錯誤授權。H 核對兩租戶同案、無租戶、跨租戶寫入與外鍵、M10、M14、owner 三種身分，包含禁止 UPDATE、DELETE、TRUNCATE。政策錯誤時 GET 與原鍵 POST 均須 503。 | M14 可讀八欄、寫九欄，audit_id 只寫，created_at 由 DB 設定，不能讀 core.audit_event。 |
| 跨程序重播與回滾 | [組裝](../../../apps/api/src/modules/recovery/composition.py) 的 configure_trusted_governance、PostgresRepository.execute、test_postgres_restart_and_authority、test_competing_connections、test_failure_at_each_write_and_commit | H 由新程序取回三案。個資 v2 再另開程序，以 v1 原鍵及原文取得首筆回應，GET 維持 v2。比對版本、回執、全體稽核和事件原列。另驗撤權、同鍵異文 409、舊版 412、並行競爭、逐一注入四處寫入及延後提交故障、缺事件回滾。 | B 實跑無連線 503、記憶體重啟對照。授權拒絕仍可有獨立 denied audit。 |
| 單一安裝路徑與隔離還原 | [DEV-22](ux5-governance-persistence.md) 的 SCHEMA 與 [DEV-23 helper](../../../scripts/recovery_governance_drill.py) 的 _prepare_source 均呼叫 numbered_migrations。[還原測試](test_ux5_governance_restore_drill.py) | D 確認移除舊檔及兩端補權，目標只由 pg_restore 還原。H 在來源和還原庫執行同一驗證器，核對六表、四份歷史回執、三種 GET、跨戶拒絕和七項損毀／缺件／碰撞反例。 | [原入口](../../../scripts/recovery_drill.py) 只分流至 helper，其 usage 中的 proposal-only 仍適用於暫存事件。兩處額外 CREATE SCHEMA recovery 僅用於故障測試。 |
| 同一候選獨審與 CI | [既有 CI](../../../.github/workflows/ci.yml) 的 database-runtime-and-isolation、contracts-and-documentation、ux5-uat | H 的 run、job、checkout、實跑與略過數列在同候選 PR 本文及 handoff。請 Claude 核對下列完整差異和日誌，勿以先前 SHA 或單一 job 代替。 | 獨審及 CI 結論由既有候選流程記錄，無自行核准。 |

## 指令

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
T=tests/modules/recovery
# A 在上述兩筆提交各跑一次
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$T/test_ux5_governance_persistence.py::test_offline_numbered_install"
# B
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$T"/test_ux5_governance_{migration,persistence,restore_drill}.py
# C
python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/recovery qa/test_ux_v4_recovery.py qa/test_module_integration.py qa/test_synthetic_identities.py qa/test_event_ordering.py qa/test_platform_runtime.py
# D
python3 -B database/tools/build_schema.py
git diff --exit-code -- database/catalog.json database/data-dictionary.md
python3 -B database/tools/verify_database.py --standalone
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check b1da78b6b9685927d9222b9fde21c2630b4f6554 HEAD
git diff --exit-code d9e4e93e0d1743aef925928242cc85788f7bf1d8 HEAD -- '*.py' '*.sql' database/catalog.json database/data-dictionary.md
git diff --no-renames b1da78b6b9685927d9222b9fde21c2630b4f6554...HEAD
git grep -nE 'CREATE TABLE recovery[.]governance_revision|CREATE SCHEMA recovery' -- '*.sql' '*.py'
git grep -nE 'numbered_migrations|GRANT |[.]glob[(]' -- scripts/recovery_governance_drill.py "$T"/test_ux5_governance_{persistence,restore_drill}.py
# H 僅在 GitHub hosted 模組 job
python -m pytest -q -p no:cacheprovider tests/modules/recovery/
```

## 結果及保留項目

本機 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9、PostgreSQL 16.2 單程序。B、C 的程式與資料版本均為上述 d9e4e93e，範圍重疊。D 在 86c0badd 執行，文件完成後另檢查連結、公開倉庫及完整差異。

| 組別 | 通過 | 失敗 | 略過 | 退出與限制 |
|---|---:|---:|---:|---|
| B 治理專項 | 26 | 0 | 18 | 0，52.09 秒。三個檔案均有收案 |
| C recovery 與五份 QA | 805 | 0 | 18 | 0，348.92 秒。兩組皆有 Starlette TestClient 棄用提醒 |
| D 產生及驗證 | 產生 113 表 1512 欄，重跑無差異。52 個離線斷言、持久化事件及治理 metadata 通過。SQL 14 檔 2819 條。契約 14 模組、240 操作、407 schema、64 事件、447 正例及 475 反例。文件 224 案、182 追溯列。公開倉庫及差異檢查通過 | 0 | 一般 RLS 與並行 | 各退出 0。0008 已套用，其字典未收錄為基準既有缺口 |
| H 一般 PostgreSQL 與還原 | 僅計同候選日誌 | 見同候選 PR | 見同候選 PR | B、C 各略過遷移 1、持久化 9、還原 8。需查 OPS-22、OPS-23、OPS-24 及 pytest 結論，另核對正式 DB job 的 governance_schema_metadata、governance_m14_rls_active |

未啟動本機一般 PG、產品、預覽、瀏覽器或 Compose。沿用合成身分、原件、逐案權威、稽核鏈替身與測試目錄的三項事件。未修改 API、事件登錄、CI、正式設定或任何外部專案。正式來源與稽核鏈、事件晉升、政策核准、正式資料回填、跨登入、外部服務、跨模組 inbox 重播、金流及交付對帳、RPO/RTO、完整災復和母卡驗收均保留。
