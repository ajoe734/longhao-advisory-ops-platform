# UX5-COMPLIANCE-DEV-13｜UC-18 正式資料表與跨程序查原

本次交付接回 [UX5-COMPLIANCE](../../../project/ux-v5-workpackets/UX5-COMPLIANCE.md) W01 素材修訂與審查、W02 使用證據、W03 撤回與制度沿革、W04 政策看板。只變更資料庫、驗證與文件。S18.1–S18.3 的畫面、母卡候選、E2E-06/07 和公司／外部驗收保持原責任。

## 版本與舊版重現

- 分支 `codex/ux5-compliance-dev-13`，從當時的 origin/dev `f4abbcfe0a6ec16bf567a10ad92a8a85f4220e69` 開始，含 [DEV-12 #397](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/397) 合併 `10725fb29aa88c2498246b12cb83c1f170e32ee8`。當時未見 0006 或本卡 PR、候選與退修。後續 fetch 的 `562dfe35b553d5d7b2696754a527e67bd256e4e9` 與 `299c3674fa3d369df67d612580a862ca90c00475` 分別改 M13 與 M04，未動正式 migration 或本卡檔案，保留已推歷史。
- [DEV-12 原證據](ux5-postgres-recovery.md)最後一輪 [hosted 模組結果](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50805476091/job/156790007464) 對應 head `cebbbe16b4ee02c5c9afb79b29db55f65da0fe1d`，checkout `b4a4a1dff94fcc7730b59bbb1731d51abb4413f2`。法遵 48 過、0 敗、0 略過，其中五項 PostgreSQL 18.7 另載提案並補權。此結果只說明先前環境。
- 探針 `1eea5fcb6e8bf3f075b1bfda99756836a3f519cc` 只改原測試的載入、授權與命名。A 在私有臨時庫套用 0001–0005，於正式 repository 所需的 regclass 解析失敗，`relation "compliance.command_revision" does not exist`。1 敗、0 過、0 略過，exit 1。
- 0006 修正 `34b39f2986247fcb9c3e47d526f4d438d39230ae`，A 同節點 1 過、0 敗、0 略過，exit 0。SQL SHA-256 為 `736915d69ec44c629a71cf8deada593137e7347dab55e1a00673e1fc032a1ae9`。程式與測試定版 `a6dd4d684ba9ef6d22c022a5a0b546d0e25c1a5a`。文件完成後的完整候選以同卡 handoff、遠端及 PR head 三者一致的 SHA 為準。

## 逐項驗證

以下節點分見[遷移測試](test_ux5_compliance_migration.py)和[查原測試](test_ux5_postgres_recovery.py)。H 為一般 server 必跑的 hosted 驗證，與離線結果分列。

| 觸發或驗收 | 正式實作與變更 | 可核對結果與限制 |
| --- | --- | --- |
| 正式初始化缺表和權限 | [0006](../../../database/migrations/0006_compliance.sql) 及 [驗證器](../../../database/tools/verify_database.py) 的 numbered_migrations、COMPLIANCE_SCHEMA_SQL | A、B 驗 FORCE RLS 旗標、policy、四個 FK、三個唯一約束、不可變 trigger 及模組授權。一般服務的 row_security_active 與 H 的普通登入讀寫另驗。 |
| 0005 含資料升級、舊提案、重複執行 | [操作程序](../../../database/migration-operations.md#8-uc-18-0006) 明確拒絕既有 schema。刪除被取代的法遵 SQL，測試未額外授權 | C 的 test_offline_seeded_upgrade_and_catalog 核對升級前後合成 outbox 全列、新表空白、型別、必填及 identity。test_offline_existing_schema_refused 驗拒絕與原標記保留。H 的 test_postgres_upgrade_preserves_receipt_and_rejects_unauthorized_writes 保留兩租戶人物，新增命令後再次套用須 55000，查原仍一致。 |
| catalog、字典、引用與相容性 | [build_schema.py](../../../database/tools/build_schema.py) 的 apply_compliance_catalog 讀取正式 SQL，產出 [catalog](../../../database/catalog.json) 和[字典](../../../database/data-dictionary.md) 1.2.0。更新 [README](../../../database/README.md) 和[儲存契約](../../../database/proposals/ux-v5/compliance/persistence-contract.md) | D 核對可重建、0001–0005 不變、已無法遵舊 SQL 引用。HTTP、RBAC、事件、共用宿主與 CI 未變。 |
| 七命令與原請求 | [http.py](../../../apps/api/src/modules/compliance/http.py) 的 mutate、lookup_receipt，[service.py](../../../apps/api/src/modules/compliance/service.py) 的 lookup_command_receipt 及 [PostgresRepository](../../../apps/api/src/modules/compliance/postgres_repository.py) 的 scope、_prior、execute | E 的 test_seven_command_http_sequence_on_synthetic_fixture 走 CREATE、REVISE、SUBMIT、DECIDE、USE、PROPOSE、POLICY_DECIDE。H 的 test_postgres_cross_process_original_receipts 等寫入程序退出，再以第二程序查原、重播。以實際送出的 JSON、鍵及 If-Match 核對本人、租戶、正規化指紋、事件、回應、ETag、200/201 及四表 xmin。查原清空 allowed_actions，異文 409，查原 unknown。 |
| 異租戶、錯模組、撤權及獨立核決 | 同一 scope 內核對 core.actor 與 People，_connection 要求 longhao_m14 及五表實際 RLS | H 的升級案例以另一租戶寫入原列須遭 RLS 拒絕，M10 直接讀寫皆拒絕。test_postgres_current_authority_and_isolation 驗撤權、停用、自核、他人、跨租戶、超級使用者、錯模組與解除 FORCE。test_postgres_expired_incomplete_and_missing_evidence 驗過期、缺證、更新／刪除保護及無法從最新版補寫。 |
| 競爭與原子性 | _lock、_audit、_outbox、execute 及 psycopg 交易結束 | H 的 test_postgres_competing_connections 驗同鍵一筆重播、異鍵同版 200/412。test_postgres_rollback_at_every_write_and_commit 在 audit、outbox、receipt、revision、延遲 COMMIT 注入失敗，各次 503、零成功副作用、原鍵 unknown，解除後只提交一筆。 |
| 指定審查、CI、合併與接回 | Antigravity 獨審同一候選，GitHub bus 依 head 記錄 CI、review 與 merge | H 要逐項核對 job、實際 checkout SHA、六個 PG 節點及 pass／fail／skip，結果附同候選 PR 及 handoff。獨審、合併及母卡驗收另行追蹤。 |

## 可重跑命令

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9、離線 PostgreSQL 16.2。A–E 有重疊，不加總。

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
T=tests/modules/compliance/test_ux5_postgres_recovery.py
M=tests/modules/compliance/test_ux5_compliance_migration.py
check_cases() { python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
# A
check_cases "$T::test_offline_migrations"
# B
python3 -B database/tools/verify_database.py --standalone
# C
check_cases "$M" -k offline
# D
python3 -B database/tools/build_schema.py
git diff --exit-code -- database
git diff --exit-code f4abbcfe -- 'database/migrations/000[1-5]*'
git diff --check f4abbcfe
! git grep -n -E 'ux-v5/compliance/persistence[.]sql|compliance.*persistence[.]sql'
! git grep -n 'GRANT ' -- 'tests/modules/compliance/*.py'
python3 -B scripts/validate_sql.py
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
# E
check_cases "$T::test_seven_command_http_sequence_on_synthetic_fixture"
check_cases tests/modules/compliance qa/test_ux_v4_compliance.py -k 'not test_postgres_'
```

## 本機結果

| 組別 | 實跑、失敗與略過 | 版本及退出碼 |
| --- | --- | --- |
| A | 舊版 1 敗，修正後 1 過，兩次皆 0 略過 | 上述兩個探針版本。共用 metadata 核對加入後於 398cb7ea 再過 1，exit 0。 |
| B | 六份 migration、合成 seed、52 項 SQL 斷言、UC-18 結構與 outbox schema／摘要通過。0 敗。一般 server 的兩份 SQL 測試未執行 | `db9ec00d754623c7c8894853ecfd206a46ecc725`，exit 0。standalone 無 RLS 行為、競爭或跨程序證明力。 |
| C | 2 過、0 敗、0 略過。另 1 項 hosted 未選入 | `87867de9a3a27585ef1bfab4188eb3fb24c703a1`，exit 0。 |
| D | 102 表、1390 欄，重建無差異。SQL 10 檔 2728 敘述。契約 240 操作、407 schemas、64 事件、447 正例、475 反例。文件 224 案、182 追溯列。公開倉庫 2049 檔。無舊載入引用，測試 Python 無補權。 | fe7df720 至 db9ec00d，檢查 exit 0。最初搜尋 GRANT 時包含本文指令自身，已限定 Python 執行檔並確認零命中。 |
| E | 七命令合成 HTTP 1 過。完整本機選集 58 過、0 敗、0 略過，另 6 項 PostgreSQL 一般服務測試未選入，287.08 秒。Starlette 有 httpx 棄用提示。 | a6dd4d68，兩次 exit 0。 |

## Hosted 核對

H 由[既有 CI](../../../.github/workflows/ci.yml)執行。database-runtime-and-isolation 以 PostgreSQL 16 執行 `python database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL`。contracts-and-documentation 逐模組執行 `python -m pytest -q -p no:cacheprovider tests/modules/compliance/`，各 PG 案例建獨立私有 Unix socket 叢集，不啟用 TCP。測試使用合成身分、附件、稽核鏈前筆摘要與故障 trigger。無 PostgreSQL 16+ 時 hosted 案例失敗，不能用本機單使用者模式抵充。

## 接管限制

查原依原請求正規化指紋與歷史回應判定，呼叫端必須保有原請求。資料庫沒有保存原始 HTTP 位元組。正式連線、People 與附件權威、加密、稽核鏈、保存期限、實際派送及公司核定仍需接管。本卡未執行部署、真實通路操作或瀏覽器驗收，未賦予合成政策正式效力。
