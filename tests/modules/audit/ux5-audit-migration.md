# UX5-AUDIT-DEV-17 稽核正式結構與恢復驗證

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 W01 抽樣、W02 原件與底稿、W03 改善及複查、W04 授權與保全。母卡候選、W05 畫面、完整 UC-20、外部來源與營運驗收均保留。未修改宿主、API、事件、RBAC、法遵測試或 CI。

## DEV-17 交審核對

本輪接手 `d91ef370c04c5f1f03997ecc97d602d209f0cd58`，先在原版實跑 D。以 merge 提交 `6517651552ef2c2040d72a34f33c1afba0099ca4` 納入 `origin/dev` 基準 `74193271ac02e968a9fdd27d3146c83d98e98bd5`。原生寫入範圍已補足八檔，28 個變更路徑均在 43 項內。正式 SQL 的 SHA-256 與下文初版相同。程式與測試 head 為 `3f9cbac45fcf974a232ab7175d9f574393232e3e`，其後只修文件。最終候選完整 SHA 對照本卡 handoff、遠端及 PR head。以下命令代號沿用下文，各組有重疊。

| 觸發與接回 | 正式依據與修正 | 本輪結果及限制 |
| --- | --- | --- |
| 重複建立 internal_audit | [execute](verify_population_schema.py)、[test_numbered_audit_tables_and_tenant_keys](test_ux5_population_schema.py) 和 [cluster](test_ux5_persistence_recovery.py) 都呼叫 [numbered_migrations](../../../database/tools/verify_database.py)。刪除兩份提案 SQL 及測試額外授權。解析八表及租戶複合鍵，保留合成登入、稽核鏈及故障注入。 | D 在 d91ef370 報 `schema "internal_audit" already exists`，1 敗，exit 1。修正版 `ec48812b0d79ba0e9b1bbdf79a09daca87673c2b` 執行 R 為 3 過、1 略，exit 0。3f9cbac4 加入原件版本與摘要核對後重跑 D 為 1 過，exit 0。 |
| 空庫、0006 升級及已有命名空間 | [0007](../../../database/migrations/0007_audit.sql)、[test_seeded_upgrade_and_catalog、test_unsafe_baseline_is_preserved](test_ux5_audit_migration.py) | 3f9cbac4 重跑 C、E 均 exit 0。空庫及帶合成歷史的升級通過，保留既有物件與 outbox，八表欄位和 catalog 一致。缺 0006 或已有 schema 均拒絕。52 項斷言、事件格式和摘要通過。重建 110 表 1473 欄無差異，SQL 11 檔 2765 敘述。 |
| W01、W02、W04 選樣、原件及不可變性 | [cases、readback、mutation_checks](test_ux5_population_schema.py) 以 M14 取樣、鎖樣、推進計畫到第 6 版，再核對選樣版 3、按序擷取版 3 和 4、原件物件版本、摘要及鎖樣版 5。 | S 於文件版 `3b2dbe3fab23b5b46244078d7c058f23404bb8e4` 退出 0。109 項通過，含 98 項預期拒絕，23503 有 19 項、23505 有 6 項、23514 有 52 項、42501 有 21 項。七張歷史表的 UPDATE、DELETE、TRUNCATE 在 M14 各拒 42501，另以 postgres 各拒 23514 且訊息須對應不可變證據。跨租戶 FK 與離線權限有實跑，正常登入的 FORCE RLS 另驗。 |
| W01–W04 回歸 | [授權與交易](test_ux5_persistence_recovery.py)、[提交與原件](test_ux5_audit_migration.py)、[DEV-16 收據](ux5-persistence-receipt.md) | 3f9cbac4 的 E 為 **39 過、0 敗、4 略**，收據 targeted / observed。三項稽核及一項法遵 hosted 案略過。K 為 10 過、L 為 189 過，均無失敗或略過，exit 0。Python 有一項 Starlette TestClient 棄用警告。Q 於 3b2dbe3f 收集 232 項，exit 0，含兩個原鍵及新增重啟案。 |
| 契約與載入入口 | F 的三個 scripts 及下列 T，於 3b2dbe3f 加本頁更新後執行 | 文件 224 例、14 模組契約 240 操作、407 schema、64 事件、447 正例、475 反例及公開庫 2069 檔檢查均 exit 0。0001–0006 未改。兩份舊檔名及載入常數全庫零引用。初次搜尋所有 glob 時命中 PG 執行檔探索，縮小到 SQL 後無其他載入入口。 |
| 同候選 CI、獨審及接回 | PR 的 contracts-and-documentation、database-runtime-and-isolation、ux5-uat 及 Antigravity 獨審 | 交接後由原生流程記錄 run、attempt、實際 checkout、REVIEWED_SHA 及最終合併 SHA。須依 DEV-16 回讀唯一 hosted 目錄收據，兩案六階段全 passed，另核對新增重啟案。跨程序原件、同鍵重播、異鍵競爭、撤權、自複查拒絕、HTTP 提交故障回滾及一般角色 RLS 未計入本機 PG 通過。母卡 W01–W04 只接回已證實部分。 |

```bash
export PYTHONPATH=.:apps/api/src
# R
python3 -m pytest -q -p no:cacheprovider -rs --tb=short -s tests/modules/audit/test_ux5_population_schema.py
# S
python3 -m tests.modules.audit.verify_population_schema --standalone
# T
python3 -m pyflakes database/tools/verify_database.py tests/modules/audit/{test_ux5_audit_migration,test_ux5_persistence_recovery,test_ux5_population_schema,verify_population_schema}.py
git diff --check origin/dev
git diff --exit-code origin/dev -- database/migrations/000{1,2,3,4,5,6}_*.sql
git diff --exit-code 3f9cbac4 -- ':!*.md'
git grep -l 'CREATE SCHEMA internal_audit' -- '*.sql'  # 僅 0007
git grep -nEi 'GRANT[[:space:]]|proposals/|\.glob\(.*sql' -- 'tests/modules/audit/*.py'  # 無命中，exit 1
```

## 歷次重現與驗證命令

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

## 最初的驗收對照

| 觸發或驗收項 | 原始碼與驗證 | 結果與限制 |
| --- | --- | --- |
| 空庫、含資料的 0006 升級、既有提案 | [migration 測試](test_ux5_audit_migration.py)、[操作程序](../../../database/migration-operations.md#9-uc-20-0007) | A 如上。B 以兩個程序比對合成 object_asset 及 outbox 全列、八表空白及 catalog 欄位。缺 0006 或已有空 namespace 均拒絕並保留原狀。首次 B 的兩個程序分別以 UTC 和本地時區輸出時間，4 過、1 敗，exit 1。兩邊固定 UTC 後 5 過、0 敗、0 略，exit 0。測試提交 b5493260cd229c8340a39d13c9e15bf12c562f6a。 |
| M14 最小權限與不可變證據 | [驗證器](../../../database/tools/verify_database.py) 的 AUDIT_SCHEMA_SQL、[字典產生器](../../../database/tools/build_schema.py) 的 apply_audit_catalog | C 通過。52 項既有斷言、outbox schema 和摘要、UC-18 與 UC-20 權限及約束中繼資料。B 撤銷鎖樣 INSERT 後驗證器確實拒絕。catalog 1.3.0 可重建，110 表、1473 欄。SQL 11 檔、2765 敘述。離線無法證明一般角色隔離。 |
| 移除重複載入與測試授權 | [載入器](verify_population_schema.py)、[母體驗證](test_ux5_population_schema.py)、[交易恢復](test_ux5_persistence_recovery.py) | D 在 659fa8c7 為 1 敗、0 略，exit 1。編號檔案後又載入舊 SQL，出現 schema "internal_audit" already exists。此次失敗已在本頁開頭列出修復結果。 |
| 跨程序、收據、抽樣與原件、撤權、自複查、競爭、回滾及 FORCE RLS | [DEV-15](ux5-persistence-recovery.md) 的 test_postgres_restart_and_transactions 及 test_hosted_forced_rls，依 [DEV-16](ux5-persistence-receipt.md) 核對 | 尚未在本候選的授權 runner 執行。必須從 contracts-and-documentation 的模組目錄命令核對唯一 AUDIT_PG_RECEIPT、兩案六階段全 passed、checkout、candidate_sha、run_id、attempt。略過或僅 observed 均不計入。 |
| 獨審、必要 CI、合併 | Antigravity、GitHub bus | 當時僅有工作提交，未鎖候選。候選完整 SHA、遠端、PR head 與 REVIEWED_SHA 須一致，CI checkout 和最終 merge SHA 另記。 |

測試僅用合成身分、來源、物件與稽核鏈。正式來源完整性、保存期限、加密物件、共用稽核鏈、目錄與公司抽樣政策仍依[儲存契約](../../../database/proposals/ux-v5/audit/runtime-storage-contract.md)接回。未變更畫面，未做瀏覽器或實際外部驗收。

## 入口衝突與回歸紀錄

程式及測試版本 `4fb54d9e1a1e53b082ac784c539e4da2755aa710`。新增的 `test_reinstall_refused_with_committed_receipt_and_originals` 重用 DEV-15 的 cluster 及寫入程序，核對八表讀寫、缺租戶、M14 禁止刪改、已提交後重套拒絕、依原鍵重播第 5 版封包、來源更新後兩件原件內容及十二表前後一致。該案不在 DEV-16 的兩個收據鍵內，須另核對執行結果。該版尚未實跑一般 PostgreSQL，當時仍有額外載入及授權。

```bash
export PYTHONPATH=.:apps/api/src
# E
python3 -m pytest -q -p no:cacheprovider -rs --tb=short \
  tests/modules/audit/test_ux5_audit_migration.py \
  tests/modules/audit/test_ux5_persistence_{receipt,recovery}.py \
  tests/modules/audit/test_ux5_population_schema.py \
  tests/modules/compliance/test_ux5_compliance_migration.py \
  tests/modules/compliance/test_ux5_postgres_recovery.py::test_offline_migrations
# F
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check 999f4673 HEAD
git diff --exit-code 999f4673 HEAD -- database/migrations/000{1,2,3,4,5,6}_*.sql
python3 -m pyflakes database/tools/verify_database.py tests/modules/audit/test_ux5_audit_migration.py
```

- C 和 F 均 exit 0。既有六份 SQL 未改，契約涵蓋 14 模組、240 操作、407 schemas、64 事件、447 正例與 475 反例。文件 224 項驗收對照，公開庫檢查 2063 檔。初次 pyflakes 提示 pytest fixture 直接匯入與參數同名，改由 recovery 模組提供並重驗通過。
- E 為 **29 過、1 敗、4 略**，exit 1。唯一失敗為 D 的重複載入。稽核三項 hosted 案及法遵一項 hosted 案略過。收據 targeted / observed，兩個必要 call 均未通過。另有 Starlette TestClient 的 httpx 棄用警告。未跑完整模組、Node 或瀏覽器。

### 僅限 4fb54d9e 的離線定位

在記憶體中取既有 `cases` 產生的合成 SQL。先只去除七條測試授權，並用正式編號清單執行，exit 1。M14 的 population 更新先被權限拒絕 42501，未抵達預期的不可變觸發器 23514。以下定位再限定只有觸發器反例以資料庫擁有者執行，其餘保留既有角色。結果 77 項通過，含 68 項預期拒絕，exit 0。這個探針只驗 0007 的約束，未修復 D，亦無一般角色 RLS 或多連線結論。

歷史定位命令保留於 `git show d91ef370:tests/modules/audit/ux5-audit-migration.md`。現行驗證直接使用 R 和 S。

## 觸發器與提交失敗的追加驗證

本輪從 `7e3a4ab4f3edfe581d2a0ef8ed4619e3ae0784cd` 接續。基準仍為 `999f4673c4aa79466354d2403329f5d7c20df850`。fetch 後 `origin/dev` 到 `c5543a84e146e324fe97fda395a912142ec126a3`，增量只有退款診斷及定價宿主與測試，無 0007 或稽核檔。未改寫已發布歷史。下列 I–L 的程式與測試提交為 `c00e767275662986a76b5947ea4e79d83a2b871f`，本機與遠端一致，後續只補說明。Python 3.12.3、pytest 9.2.0、PostgreSQL 16.2、Node 22.23.5。

| 觸發情境 | 修正與驗證位置 | 實測結果與限制 |
| --- | --- | --- |
| 停用選樣完整性、原件順序或封包綁定仍通過驗證 | [test_verifier_detects_disabled_binding](test_ux5_audit_migration.py) 在三個獨立合成庫分別停用 initial_selection、verified_capture、bound_seal。[AUDIT_SCHEMA_SQL](../../../database/tools/verify_database.py) 補驗六處綁定的表、函式、啟用狀態、AFTER INSERT 及延遲時機，亦核對 M14 欄位層 REFERENCES 權限 | 僅加反例的 `6782b158a0e1b68afc49c54b8b0a9b4f7729b2cb` 跑 G 為 3 敗，exit 1。舊檢查均未報錯。修正後 `146467da603b0461e206b9cfff453bd729ca5e01` 跑 H 為 4 過，exit 0，含正式空庫正例。 |
| 封包缺鎖樣，提交前可見新版本 | [test_unbound_seal_rolls_back_at_commit](test_ux5_audit_migration.py) 僅載入正式編號 SQL 和既有 seed。以 M14 寫入不完整的 seal，核對 COMMIT 前確有第 2 版與封包，再以新程序查庫 | I 為 1 過，exit 0。0007 的 require_sample_lock 在 COMMIT 拒絕 unbound seal。重讀為第 1 版 fieldwork，record 無殘留。僅證明 SQL 交易回滾。 |
| 正式 HTTP 提交失敗後原鍵重送 | [test_reinstall_refused_with_committed_receipt_and_originals](test_ux5_audit_migration.py) 用 DEV-15 的合成延遲故障，503 後逐列比較十二表，移除該隔離叢集的故障觸發器後以原鍵重試，要求只前進到第 8 版一次，再重播原回應 | J 中略過，須在授權 hosted runner 核對。只比對 SQL 引用，外部物件本體不參與 SQL 回滾。未更動 DEV-16 收據鍵或觀測規則。 |
| 舊驗證入口仍會附加提案 | [舊版載入器](verify_population_schema.py)、[test_offline_constraints](test_ux5_population_schema.py) | D 在 7e3a4ab4 再現 1 敗，exit 1。J 重跑 E 為 **33 過、1 敗、4 略**，exit 1。唯一失敗仍是重複建立 internal_audit。三個稽核及一個法遵 hosted 案略過，收據 targeted / observed。 |
| 既有授權與操作回歸 | K 走行程內 HTTP 與合成來源，核對撤權、原件更新、重播、責任人與主查複查拒絕、異人複查和報告。L 走既有 Node 測試 | K 為 10 過，L 為 189 過，均無失敗或略過，exit 0。這兩組沒有使用 PostgreSQL 持久化或真實瀏覽器。 |

```bash
export PYTHONPATH=.:apps/api/src
# G
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_audit_migration.py::test_verifier_detects_disabled_binding
# H
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_audit_migration.py::{test_numbered_install_supports_repository,test_verifier_detects_disabled_binding}
# I
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/test_ux5_audit_migration.py::test_unbound_seal_rolls_back_at_commit
# J 重跑上列 E 及 C。C 各項 exit 0，52 項斷言、outbox、結構、catalog 重建及 SQL 語法均通過。
# K
python3 -m pytest -q -p no:cacheprovider -rs --tb=short qa/test_ux_v4_audit.py \
  tests/modules/audit/test_ux5_population_lock.py::test_reproducible_lock_preserves_originals_and_one_atomic_receipt \
  tests/modules/audit/test_ux5_snapshot_access.py::test_http_revoked_reader_blocks_previously_readable_sample \
  tests/modules/audit/test_ux5_snapshot_access.py::test_http_current_reader_and_trace_get_only_the_original_version
# L
node --test --test-concurrency=2 tests/modules/audit/*.test.mjs
```

## 租戶政策、最小授權與重啟後的原件

本輪接續 `9a920e0fe269c9650e567c7f7c449902ca09ee84`，共用基準 `999f4673c4aa79466354d2403329f5d7c20df850`。fetch 後 dev 到 `74193271ac02e968a9fdd27d3146c83d98e98bd5`，沒有稽核或資料庫差異。0007 的 checksum 未變。下列測試使用 Python 3.12.3、pytest 9.2.0 和單使用者 PostgreSQL 16.2。最後的程式及測試提交為 `06ca968bb1f867d6208edc8d27acaf61404a6623`，其後只補本頁。各命令包含重複案例，數量不相加。

| 觸發情境與依據 | 前後結果與命令 | 驗證邊界 |
| --- | --- | --- |
| [AUDIT_SCHEMA_SQL](../../../database/tools/verify_database.py) 原只核對政策名稱和非空條件，無法識別 USING、WITH CHECK、適用角色或額外政策造成的異常 | [test_verifier_detects_tenant_policy_drift](test_ux5_audit_migration.py) 在正式結構改動 sample 的單一條件。僅加反例的 `a0db75d69661dc97e76dc07325495dcf8fcd7918` 跑 M 為 4 敗，exit 1。修正後 `74d627adfc63fbe3144eecb31bd4234a84f14dea` 跑 N 含空庫正例 5 過，exit 0 | 對八表逐一檢查 FORCE、唯一政策、全部命令與角色，以及讀寫均按 core.current_tenant_id() 篩選。比對的是 PostgreSQL 還原的政策運算式，實際跨租戶讀寫另驗。 |
| 正式授權下 M14 無權改刪歷史，非 M14 不得取用計畫 | 06ca968b 跑 O 為 2 過，exit 0。test_numbered_grants_reject_unauthorized_statements 只載入編號檔，重用 pg_temp.reject 逐案要求 42501。M14 對八表 DELETE、TRUNCATE 和七表 UPDATE 均拒絕，M10、一般稽核及 AML 稽核角色對 plan 的讀寫均拒絕，共 29 項 | 單使用者引擎 SET ROLE 下的語句授權。未補 GRANT，未以 42501 充當 owner 的 23514 不可變觸發器證據，亦不計為一般登入的 RLS 通過。 |
| 只看 HTTP 內嵌快照無法核對各原件物件 | `e465074836fda8779e92c17428c4f4b7d1b32cb3` 的 [check_archived_originals](test_ux5_audit_migration.py) 以 [PostgresRepository.transaction](../../../apps/api/src/modules/audit/postgres_repository.py) 連結擷取、排名、樣本與物件，依序核對計畫第 3、4 版、事件與物件版本、長度、摘要、原件內容及調閱回應。P 在此版 exit 0 | P 只在空庫驗 SQL、權限及 search_path。兩筆原件與同鍵重播仍待 test_reinstall_refused_with_committed_receipt_and_originals 在授權 runner 執行。 |
| 舊入口與收據 | D 於 9a920e0f 仍 1 敗，exit 1。E 於 e4650748 為 37 過、1 敗、4 略，exit 1。06ca968b 重跑 E 為 **38 過、1 敗、4 略**，exit 1。唯一失敗仍為 test_offline_constraints 重複建立 internal_audit，稽核三項與法遵一項 hosted 案略過，收據 targeted / observed。 | Q 於 06ca968b 收集 232 項，exit 0，含兩個 DEV-16 鍵及新增重啟案。收集不計通過。 |
| 其他回歸 | e4650748 重跑 C、F 全部 exit 0。離線資料庫 52 項斷言、outbox、UC-18、UC-20 中繼資料、110 表 1473 欄重建無差異、SQL 11 檔、文件、契約與公開庫檢查通過 | 06ca968b 再驗 pyflakes、git diff --check 及 0001–0006 無變更，exit 0。API、事件、UI 與外部提供者未改，本輪未重跑 K、L 或瀏覽器。 |

```bash
export PYTHONPATH=.:apps/api/src
# M
python3 -m pytest -q -p no:cacheprovider -rs --tb=short tests/modules/audit/test_ux5_audit_migration.py::test_verifier_detects_tenant_policy_drift
# N
python3 -m pytest -q -p no:cacheprovider -rs --tb=short tests/modules/audit/test_ux5_audit_migration.py::{test_numbered_install_supports_repository,test_verifier_detects_tenant_policy_drift}
# O
python3 -m pytest -q -p no:cacheprovider -rs --tb=short tests/modules/audit/test_ux5_audit_migration.py::{test_numbered_install_supports_repository,test_numbered_grants_reject_unauthorized_statements}
# P
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from database.tools.verify_database import AUDIT_SCHEMA_SQL, numbered_migrations
from tests.modules.audit.test_ux5_audit_migration import offline, check_archived_originals
query, = (s for s in check_archived_originals.__code__.co_consts
          if isinstance(s, str) and "FROM internal_audit.sample_capture" in s)
query = query.replace("%s", "$1", 1).replace("%s", "$2", 1)
with TemporaryDirectory() as tmp:
    run = offline.__wrapped__(Path(tmp))
    run(*(p.read_text() for p in numbered_migrations()),
        "SET search_path = pg_catalog, core;", AUDIT_SCHEMA_SQL,
        "SET ROLE longhao_m14; SET search_path = pg_catalog;",
        "PREPARE originals(uuid, uuid) AS " + query + ";",
        "EXECUTE originals(gen_random_uuid(), gen_random_uuid());")
    print("PASS policy metadata with core on path, M14 archive query on empty 0007")
PY
# Q
python3 -m pytest -q -p no:cacheprovider --collect-only tests/modules/audit/
```
