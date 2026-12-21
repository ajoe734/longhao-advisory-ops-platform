# UX5-AUDIT-DEV-17 稽核正式結構與恢復驗證

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 W01 抽樣、W02 原件與底稿、W03 改善及複查、W04 授權與保全。母卡候選、W05 畫面、完整 UC-20、外部來源與營運驗收均保留。未修改宿主、API、事件、RBAC、法遵測試或 CI。

## 版本與重現

- 分支 `codex/ux5-audit-dev-17`，基準 `999f4673c4aa79466354d2403329f5d7c20df850`。接續已推送的 `659fa8c7ff41a6ec715eb9b4d47b9daa2882e03f`。fetch 後 dev `7056fa442409d97452e4a1cdf753a698b40c4117` 只新增退款診斷，沒有占用 0007。核對原生 worker、任務角色及其他執行中卡的寫入範圍，未見共寫。無先前候選退修。
- [PostgresRepository.transaction](../../../apps/api/src/modules/audit/postgres_repository.py) 檢查八張表的 regclass 與 FORCE RLS。僅加重現測試的 `acf142cab128dd868af886cccbbbb470ee2231ad` 只有正式 0001–0006。下列 A 在該版 git archive 的 database 及 tests/modules/audit 目錄執行，1 敗、0 略，exit 1，找不到 internal_audit.plan。首次 archive 指定了不存在的 tests/__init__.py，未啟動測試，排除該次。加入 [0007](../../../database/migrations/0007_audit.sql) 的提交為 `1f62fba8b14cd709e4dddd144bee43899c924ed8`，SQL SHA-256 為 `9d833b4a2f14cbc36b7b13e339a141ad724156abcc9e05b417b5095235862f1c`。A 於 659fa8c7 重跑 1 過、0 略，exit 0。
- Python 3.12.3、pytest 9.2.0、PostgreSQL 16.2。離線使用臨時 initdb 與單使用者程序，不監聽網路。測試子集、重跑與內層 SQL 斷言不相加。

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_audit_migration.py::test_numbered_install_supports_repository
# B
python3 -m pytest -q -p no:cacheprovider -rs --tb=short tests/modules/audit/test_ux5_audit_migration.py
# C
python3 database/tools/verify_database.py --standalone
python3 database/tools/build_schema.py
git diff --exit-code -- database/catalog.json database/data-dictionary.md
python3 scripts/validate_sql.py
# D
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_population_schema.py::test_offline_constraints
```

## 驗收對照

| 觸發或驗收項 | 原始碼與驗證 | 結果與限制 |
| --- | --- | --- |
| 空庫、含資料的 0006 升級、既有提案 | [migration 測試](test_ux5_audit_migration.py)、[操作程序](../../../database/migration-operations.md#9-uc-20-0007) | A 如上。B 以兩個程序比對合成 object_asset 及 outbox 全列、八表空白及 catalog 欄位。缺 0006 或已有空 namespace 均拒絕並保留原狀。首次 B 的兩個程序分別以 UTC 和本地時區輸出時間，4 過、1 敗，exit 1。兩邊固定 UTC 後 5 過、0 敗、0 略，exit 0。測試提交 b5493260cd229c8340a39d13c9e15bf12c562f6a。 |
| M14 最小權限與不可變證據 | [驗證器](../../../database/tools/verify_database.py) 的 AUDIT_SCHEMA_SQL、[字典產生器](../../../database/tools/build_schema.py) 的 apply_audit_catalog | C 通過。52 項既有斷言、outbox schema 和摘要、UC-18 與 UC-20 權限及約束中繼資料。B 撤銷鎖樣 INSERT 後驗證器確實拒絕。catalog 1.3.0 可重建，110 表、1473 欄。SQL 11 檔、2765 敘述。離線無法證明一般角色隔離。 |
| 移除重複載入與測試授權 | [SCHEMA](verify_population_schema.py)、[母體驗證](test_ux5_population_schema.py)、[交易恢復](test_ux5_persistence_recovery.py) | D 在 659fa8c7 為 1 敗、0 略，exit 1。編號檔案後又載入舊 SQL，出現 schema "internal_audit" already exists。三個入口及相關舊文件待 Supervisor 補列寫入範圍，未刪除仍被載入的提案。 |
| 跨程序、收據、抽樣與原件、撤權、自複查、競爭、回滾及 FORCE RLS | [DEV-15](ux5-persistence-recovery.md) 的 test_postgres_restart_and_transactions 及 test_hosted_forced_rls，依 [DEV-16](ux5-persistence-receipt.md) 核對 | 尚未在本候選的授權 runner 執行。必須從 contracts-and-documentation 的模組目錄命令核對唯一 AUDIT_PG_RECEIPT、兩案六階段全 passed、checkout、candidate_sha、run_id、attempt。略過或僅 observed 均不計入。 |
| 獨審、必要 CI、合併 | Antigravity、GitHub bus | 目前僅有工作提交，未鎖候選。候選完整 SHA、遠端、PR head 與 REVIEWED_SHA 須一致，CI checkout 和最終 merge SHA 另記。 |

測試僅用合成身分、來源、物件與稽核鏈。正式來源完整性、保存期限、加密物件、共用稽核鏈、目錄與公司抽樣政策仍依[儲存契約](../../../database/proposals/ux-v5/audit/runtime-storage-contract.md)接回。未變更畫面，未做瀏覽器或實際外部驗收。
