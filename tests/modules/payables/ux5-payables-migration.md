# UX5-LEDGER-DEV-8｜應付正式 migration 與提案移除

本次交付接回 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03、W05，對應 UC-15-C 步驟 1、2。只做可獨立驗證的開發：把 [DEV-3 契約](../../../database/proposals/ux-v5/ledger/payables-contract.md)、[DEV-4 提案](payables-postgres-proposal.md)及 [DEV-7 PostgreSQL 接線](ux5-persistent-composition.md)當時引用的 `database/proposals/ux-v5/ledger/payables.sql` 轉為正式編號 migration，刪除該提案 SQL 並修正有效載入入口與文件引用。正式來源接線、支付批次、月結控制總額、S15.3 畫面與母卡外部驗收保留原卡與其候選，未代行。

## 版本與基準

- 分支 `claude/ux5-ledger-dev-8`，從 `origin/dev@2d306238a288d1205f9ba73dde90157732c6de44`（含 [DEV-7 合併 #399](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/399) `f1c3309c121a8160853d391460c9de262ace6016`）開始，`git merge-base --is-ancestor f1c3309c121a8160853d391460c9de262ace6016 HEAD` 退出 0。開工時 `0008_matching.sql` 不在本分支（由 MATCH-DEV-13 另案持有），`0009` 尚未被任何候選占用。
- 工作中途 `origin/dev` 前進一筆 `aef7042f57fffab179fadfde22ffa5efb4d0a870`（UX5-PRICING-DEV-12，僅改 `tests/modules/pricing/*`，與資料庫或本卡檔案無重疊），已 `git fetch origin` 並 `git merge origin/dev`（fast-forward，無衝突）同步，未鎖定候選前完成，不影響本卡任何既有判斷。
- 沒有發現同範圍交付：`git grep` 確認 `database/migrations/0009_payables.sql` 開工前不存在，`finance.payable`／`finance.payable_history` 未出現在 `database/catalog.json`。
- 首輪候選 base `aef7042f57fffab179fadfde22ffa5efb4d0a870` → head `5af762306dfecafb82df42f32cd5fee46fb96e11`（PR #413）經 Codex 獨審退修四項 finding，見下「退修（第二輪）」。本輪修正在同一分支續做，未重置或 force-push 既有歷史。完整候選 SHA、PR head 與同版 hosted CI 結果以本卡 handoff 與 PR 本文為準。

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
| [verify_database.py](../../../database/tools/verify_database.py) | `PAYABLES_SCHEMA_SQL`：核對兩表 FORCE RLS 與 `tenant_isolation` policy（第二輪起改為 `pg_get_expr(polqual,polrelid)`／`pg_get_expr(polwithcheck,polrelid)` 逐字比對 `tenant_filter` 運算式，而非只測 `IS NOT NULL`；第三輪起另加每表恰 1 條 policy、`polcmd='*' AND polpermissive AND polroles=ARRAY['longhao_m14'::regrole]::oid[]`，避免 policy 被 `ALTER POLICY ... TO <其他角色>` 重新綁定後仍因運算式不變而放行）、FK 數量（head 3／hist 3）、UNIQUE 數量（head 1／hist 0）、四個既有觸發器 `fixed_original`／`guard_row`／`guard_row`／`check_revision` 的 `tgfoid`；`longhao_m14` 的欄位級 INSERT／UPDATE 改為對 `pg_attribute` 逐欄計數再比對具名欄位集合（head INSERT 恰 6 欄、UPDATE 恰 1 欄 `updated_at`；hist INSERT 恰 9 欄），而非第一輪的 `has_any_column_privilege`「至少一欄」判斷；第三輪起另對 `longhao_m14` 加 `has_any_column_privilege(...,'REFERENCES')`（head／hist）與 `has_any_column_privilege(hist,'UPDATE')` 的欄位級負面檢查，並對「其他模組」角色的 `EXISTS` 子句由單純 `has_table_privilege` 擴充為同時含 `has_any_column_privilege(...,'SELECT,INSERT,UPDATE,REFERENCES')`，避免欄位級單一授權（`has_table_privilege` 恆為 `false`）被漏判；其他 13 個模組角色無任何權限的檢查不變。`--standalone`／一般 server 兩條路徑均執行；一般 server 另在 `SET LOCAL ROLE longhao_m14` 下核對 `row_security_active`。 |
| [build_schema.py](../../../database/tools/build_schema.py) | `apply_payables_catalog`：沿用既有 `append_m14_tables` 從 0009 原始碼讀欄位、CHECK、UNIQUE、FK、INDEX，另手動解析 `ALTER TABLE ... ADD CONSTRAINT payable_current_revision` 併入 `finance.payable` 的 constraints。`append_m14_tables` 第二輪起額外偵測 `GENERATED ALWAYS AS (...) STORED` 規則並併入欄位說明（比照既有 `GENERATED ALWAYS AS IDENTITY` 的處理方式），不再只輸出一般欄位；8 個生成欄位（`voucher_version`／`supplier_version`／`acceptance_id`／`acceptance_version`／`currency`／`gross_amount`／`untaxed_amount`／`tax_amount`）的 catalog／字典說明現含完整運算式。catalog/字典版本 1.3.0→1.4.0 不變。 |
| [README.md](../../../database/README.md)、[migration-operations.md](../../../database/migration-operations.md) | 比照既有 0006／0007 小節格式新增檔案表列與「M14 應付與異人核准」「10. UX5-LEDGER 0009」段落：乾淨 0007 升級步驟、鎖等待與維護窗、放行前查詢、還原程序。README.md 原已敘述「GENERATED STORED 投影」納入 catalog／字典，第二輪前此敘述與 `build_schema.py` 實際輸出不符，本輪修正後兩者一致，文件本身未再改字。 |
| [payables-contract.md](../../../database/proposals/ux-v5/ledger/payables-contract.md) | 「持久化與原卡接回」第 1、2 點改為引用已完成的 0009 與本驗證紀錄，不再是「建議」語氣；標題行補一句指向正式 migration 與本文件。 |
| [postgres_repository.py](../../../apps/api/src/modules/payables/postgres_repository.py) | 僅改模組 docstring，指向 0009 而非提案；`finance.payable`／`finance.payable_history` 表名、`SET LOCAL ROLE longhao_m14`、六表 FORCE RLS 探測等既有邏輯一行未改。 |
| [test_postgres_proposal.py](test_postgres_proposal.py)、[test_persistent_composition.py](test_persistent_composition.py)、[test_postgres_recovery.py](test_postgres_recovery.py) | 第一輪的 `SCHEMA` 仍各自 `sorted((...).glob("*.sql"))`，與 `verify_database.py` 的正式編號清單規則不同，未編號 SQL 也會被載入；第二輪起三者改為直接 `from database.tools.verify_database import numbered_migrations` 並 `SCHEMA = numbered_migrations()`，與正式驗證器共用同一清單規則，移除對 `database/proposals/ux-v5/ledger/payables.sql` 的追加載入；這三個檔案本身未新增任何補 GRANT 的測試程式碼（`git grep -n 'GRANT ' -- tests/modules/payables/test_postgres_proposal.py tests/modules/payables/test_persistent_composition.py tests/modules/payables/test_postgres_recovery.py` 零命中）。合成測試身分（`payable_user`／`unrelated_user`／`SyntheticChain`／`core.synthetic_fault`）與故障注入維持既有界線，不在測試裡改動正式授權。 |
| [test_payables_migration.py](test_payables_migration.py) | 本卡新增，第二輪另增一個結構層回歸測試並重寫一個案例，第三輪再擴寫該測試加入 4 個負例與 1 個乾淨正例：見下「逐項驗證」「退修（第二輪）」與「退修（第三輪）」。本檔含 `GRANT SELECT (purpose) ON finance.payable TO longhao_m12`／`GRANT UPDATE (status) ON finance.payable_history TO longhao_m14` 兩行——這是 Codex 指定的漂移負例，於獨立 `BEGIN`/`ROLLBACK` 交易內對拋棄式測試庫執行後立即回滾，驗證完即撤銷，不是對正式路徑或任何真實連線的補權，見「退修（第三輪）」finding (2 續)。 |

## 逐項驗證

以下節點分見[遷移測試](test_payables_migration.py)、[既有 proposal 測試](test_postgres_proposal.py)和[既有恢復測試](test_postgres_recovery.py)。所有節點均在本機以非特權使用者、私有 Unix socket 實跑，未使用 GITHUB_ACTIONS 門檻（與既有三個入口一致，不需額外 hosted-only gate）。

| 觸發或驗收 | 正式實作與變更 | 可核對結果與限制 |
| --- | --- | --- |
| 正式 numbered_migrations 可建立應付結構且不再追加載入提案 SQL | [0009](../../../database/migrations/0009_payables.sql)；三個既有入口的 `SCHEMA` 第二輪起直接 `import numbered_migrations()`，與 `verify_database.py` 共用同一清單規則（非第一輪的獨立 `glob("*.sql")`） | `test_postgres_proposal.py`／`test_persistent_composition.py`／`test_postgres_recovery.py` 全量重跑（見下「可重跑命令」B 組），對正式 0001–0007、0009 建表、六版歷程、雙連線競爭、跨租戶隔離、各寫入點故障回滾全部通過，無需提案檔案存在。 |
| 空庫與既有正式基準升級均驗證原件歷史及精確金額 | `test_payables_migration.py::test_offline_clean_upgrade_preserves_unrelated_evidence_and_leaves_payables_empty`；`test_postgres_upgrade_preserves_evidence_rejects_reinstall_and_wrong_access` 第二輪起改走 `compose_payables`／正式 `PostgresRepository` | 離線單使用者引擎核對升級前後 `core.actor` 合成筆數不變、新表空白、未從既存紀錄推定歷史。一般 server 案例從乾淨 0007 基準升級後，以 `payable_user`／`longhao_m14` 連線經 HTTP 真正跑建單、核對、送核、補件（voucher/acceptance/policy 變更）、重送核、核准六步，逐版讀回 `finance.payable_history` 核對 voucher／acceptance／policy JSON 原件、`submitted_by`／`approved_by` 角色、`gross_amount`／`untaxed_amount`／`tax_amount`（`numeric(20,6)`）與 `currency` 精確值，見下「退修（第二輪）」finding 1。 |
| 正式角色權限與 FORCE RLS 拒絕跨租戶及越權操作 | `PAYABLES_SCHEMA_SQL` 的授權/RLS 中繼資料核對（第二輪起逐欄比對具名欄位集合與 policy 運算式；第三輪起另加 policy 角色/命令/permissive 與雙邊欄位級授權檢查，而非僅測「存在」或僅測表級）；`test_payables_migration.py` 同一測試內的 RLS WITH CHECK 與跨模組角色拒絕案例 | 同租戶 `tenant_id` 不符 `app.tenant_id` 的真實 INSERT 觸發 `InsufficientPrivilege`（row-level security），非 `longhao_m14` 成員（`longhao_m12` 角色）SELECT 直接拒絕，不回退記憶體。`test_postgres_proposal.py` 既有案例另覆蓋超級使用者、停用／撤權及自核。驗證器本身的誤報修正見下「退修（第二輪）」finding 2 與「退修（第三輪）」finding (2 續)。 |
| 跨程序恢復與原鍵重播不重讀來源或增加業務副作用 | 未改動 `postgres_repository.py` 的交易與查原邏輯；`test_postgres_recovery.py` 全量重跑 | `test_two_process_reconstruction_replays_without_resource_rereads`、`test_two_process_reconstruction_reads_current_and_history` 在 `SCHEMA` 改為純 `numbered_migrations()` 後一字未改即全綠，`ProcessPoolExecutor(spawn)` 跨程序查原、來源斷線後仍成功重播。 |
| 競爭及各寫入點失敗完整回滾 | 未改動 `_connection`／`execute`／`_write_revision`；`test_persistent_composition.py` 全量重跑 | `test_dual_connection_cas_on_approval`、`test_dual_connection_same_key_competition`、`test_write_failure_at_each_point_rolls_back_and_allows_retry`、`test_update_failure_on_existing_revision_rolls_back_and_allows_retry`、`test_commit_time_fault_rolls_back_and_allows_retry` 在改用正式 migration 後全部通過。 |
| 刪除被取代的提案 SQL 並修正有效載入入口與文件引用 | `git rm database/proposals/ux-v5/ledger/payables.sql`；三個 PG 入口 `SCHEMA`；[payables-contract.md](../../../database/proposals/ux-v5/ledger/payables-contract.md)、[payables-postgres-proposal.md](payables-postgres-proposal.md)、[ux5-payable-workbench.md](ux5-payable-workbench.md)、[ux5-persistent-composition.md](ux5-persistent-composition.md) 補歷史標示與取代位置連結，原版實跑數字與事實保留不改；第二輪另修正 [ux5-persistent-composition.md](ux5-persistent-composition.md) 一句「已移至正式 0009、仍未晉升」的過時敘述（見下「退修（第二輪）」finding 4） | `test_payables_migration.py::test_offline_missing_baseline_or_existing_overlay_refused` 另驗：(a) 缺 0007 基準時 0009 以 55000 拒絕；(b) 已有同名 `finance.payable` overlay（含模擬舊版提案殘留）時以 55000 拒絕且 overlay 內容原樣保留。`git grep -n "proposals/ux-v5/ledger/payables.sql"` 僅餘寫入範圍外的 `tests/diagnostics/ux5-payables-contracts-patch.md`，列入下方「未驗項」。 |
| 同候選取得獨審及必要 CI 並分列實跑與略過結果 | 本文件；[候選生命週期](../../../tools/development-orchestrator/skills/candidate-lifecycle.md) | 見下「可重跑命令」與「本機結果」；Reviewer `Codex` 獨審同一候選 SHA（先前一次 dispatch 的 Antigravity worker 於到達終態前即退出，未完成審查，不構成獨審紀錄），GitHub bus 另記 CI 與 merge。本卡不代填母卡 `operational_acceptance_sha`。 |

## 退修（第二輪）

Reviewer Codex 於候選 `5af762306dfecafb82df42f32cd5fee46fb96e11`（PR #413，base `aef7042f57fffab179fadfde22ffa5efb4d0a870`）退修四項 finding；逐項對照如下，沿用 §0.7 表格格式。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據位置 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| (1) 帶資料升級缺正式行為與精確金額證據 | `test_payables_migration.py::test_postgres_upgrade_preserves_evidence_rejects_reinstall_and_wrong_access` | 舊版：對乾淨 0007 基準套用 0009 後，改用 `test_postgres_proposal.py` 的記憶體 `revisions` fixture 與手寫 `head()`/`cas()`/`revision()` SQL 直接 `stage()` 寫入，完全未經 `compose_payables`／`PostgresRepository`，重裝拒絕前後只斷言 `count(*)=6`，未讀回金額或原件內容。修正版：改經 `compose_payables` 與正式 `PostgresRepository`（`payable_user`／`longhao_m14` 連線）跑建單、核對、送核、補件（voucher.version 7→8、acceptance 重新驗收）、重送核、核准六步 HTTP 命令；逐版讀回 `finance.payable_history` 核對 `status`、`voucher`／`acceptance`／`policy` 原件 JSON（含補件前後兩組快照）、`submitted_by`／`approved_by` 角色、以及 `gross_amount`／`untaxed_amount`／`tax_amount`（`numeric(20,6)`）與 `currency`＝`Decimal("1050")`/`Decimal("1000")`/`Decimal("50")`/`"TWD"`；重裝拒絕後逐欄比對（含 JSON／金額／角色）與拒絕前完全相同，而非僅比對 row count；原始 create 收據以同一 idempotency key 重播，核對 `idempotency-replayed=="true"` 且回應與原收據逐欄相同 | `pytest tests/modules/payables/test_payables_migration.py`，Python 3.12.3、pytest 9.2.0，退出 0，4 passed（本測試另見「本機結果」A 組） | 本測試仍對超級使用者／`unrelated_user` 的裸 SQL 檢查保留直接 SQL（測試資料庫層 RLS/授權本身，非應用層重複覆蓋，`test_persistent_composition.py` 另有 HTTP 層的跨租戶與錯誤角色案例） |
| (2) `verify_database.py` 的 `PAYABLES_SCHEMA_SQL` 漏判 | `database/tools/verify_database.py::PAYABLES_SCHEMA_SQL` | 舊版：`REVOKE INSERT (purpose) ON finance.payable FROM longhao_m14` 後其餘 5 個 INSERT 欄位仍在，`has_any_column_privilege(...,'INSERT')` 仍為真，PAYABLES_SCHEMA_SQL 無錯放行；`ALTER POLICY tenant_isolation ON finance.payable_history WITH CHECK (false)` 後 `polwithcheck IS NOT NULL` 仍為真（`false` 不是 NULL），亦無錯放行——兩者皆為驗證器誤報，非 0009 本身跨戶，已於本機單獨重現並確認舊版 `PAYABLES_SCHEMA_SQL` 對兩案例皆「SILENTLY PASSED」。修正版：policy 改比對 `pg_get_expr(polqual,polrelid)`／`pg_get_expr(polwithcheck,polrelid)` 逐字等於 `tenant_filter`（比照既有 `AUDIT_SCHEMA_SQL` 的作法）；欄位級授權改為對 `pg_attribute` 計數並逐一比對具名欄位集合（head INSERT 恰 6 欄、UPDATE 恰 1 欄；hist INSERT 恰 9 欄），兩案例重新執行後皆正確拋出例外 | 新增 `test_payables_migration.py::test_schema_metadata_detects_revoked_insert_column_and_tampered_policy`，以 `offline_sql()` 對 0001–0007＋0009 套用後，各在獨立 `BEGIN`/`ROLLBACK` 交易內先執行兩種漂移 SQL 再執行 `PAYABLES_SCHEMA_SQL`，斷言恰 2 個 ERROR 且訊息分別為 `unexpected payable module grants`／`missing payable tenant isolation`；舊版（`git show HEAD:database/tools/verify_database.py` 抽出的 `PAYABLES_SCHEMA_SQL`）對同一腳本兩案例皆列印 `SILENTLY PASSED (the bug)`，確認舊候選因此缺陷失敗。`pytest tests/modules/payables/test_payables_migration.py`，退出 0 | 僅涵蓋 review 指出的兩種漂移（欄位撤權／policy 竄改）；未窮舉其他可能的授權漂移組合 |
| (3) 三個既有 PostgreSQL 測試入口仍用 `glob("*.sql")` | `test_postgres_proposal.py:25`、`test_persistent_composition.py:39`、`test_postgres_recovery.py:36` | 舊版：各自 `sorted((...).glob("*.sql"))`，與 `verify_database.py` 的 `numbered_migrations()`（僅接受 `[0-9][0-9][0-9][0-9]_*.sql` 命名）規則不同，未編號 SQL 也會被載入；本文件第一輪稱其為「等效寫法」但實際程式碼未共用。修正版：三者改為 `from database.tools.verify_database import numbered_migrations` 並 `SCHEMA = numbered_migrations()`，與正式驗證器共用同一函式與規則；本文件移除「等效寫法」敘述，改述為直接共用 | `pytest tests/modules/payables/test_postgres_proposal.py`（43 passed）、`test_persistent_composition.py`（19 passed）、`test_postgres_recovery.py`（3 passed），共 65，退出 0，與改動前行為一致 | 無 |
| (4) 8 個 `GENERATED ALWAYS AS ... STORED` 欄位的產生式遺失 | `database/tools/build_schema.py::append_m14_tables`（0009 經 `apply_payables_catalog` 共用此函式） | 舊版：`append_m14_tables` 只處理 `GENERATED ALWAYS AS IDENTITY`，`finance.payable_history` 的 8 個 `GENERATED ALWAYS AS (...) STORED` 欄位（`voucher_version`／`supplier_version`／`acceptance_id`／`acceptance_version`／`currency`／`gross_amount`／`untaxed_amount`／`tax_amount`）在 catalog／字典中只留一般欄位說明，產生式本身遺失，與 `database/README.md` 既有「GENERATED STORED 投影」敘述不符；`ux5-persistent-composition.md` 同時仍寫「已由 DEV-8 移至正式 0009，仍未晉升中央 migration」，與 0009 已是正式 migration 的現況矛盾。修正版：`append_m14_tables` 比照既有 identity 處理方式，偵測 `GENERATED ALWAYS AS (...) STORED` 規則並併入欄位說明；`ux5-persistent-composition.md` 改為區分 DEV-7 當時歷史事實與 DEV-8 現況，不回溯竄改歷史敘述 | `python3 -B database/tools/build_schema.py` 後 `git diff -- database/catalog.json database/data-dictionary.md` 顯示 8 欄位說明新增對應 `GENERATED ALWAYS AS (...) STORED` 運算式（例：`gross_amount` 增補 `GENERATED ALWAYS AS (CAST(voucher #>> '{gross,amount}' AS numeric)) STORED`）；再次重跑 `build_schema.py` 後 `git diff --exit-code` 對兩檔零差異（確認可重建）。退出 0 | 無 |

### 新增測試（對應 finding 1、2）

| 驗收缺口 | 新增或改寫測試 | 結果 |
| --- | --- | --- |
| 帶資料升級後缺乏經正式 repository 的逐版原件、金額、角色核對 | `test_postgres_upgrade_preserves_evidence_rejects_reinstall_and_wrong_access`（改寫，不再是新增） | 六版歷程逐版比對 voucher／acceptance／policy JSON、角色、`numeric(20,6)` 金額與幣別；重裝拒絕後同一組欄位逐值比對不變；原始收據重播比對逐欄相同 |
| `PAYABLES_SCHEMA_SQL` 的欄位撤權／policy 竄改漏判 | `test_schema_metadata_detects_revoked_insert_column_and_tampered_policy`（新增） | 兩種漂移皆由修正版正確攔截；以抽出的舊版 `PAYABLES_SCHEMA_SQL` 字串重放同一腳本，確認舊候選對兩案例皆靜默通過（重現缺陷） |

## 退修（第三輪）

Reviewer Codex 於候選 `a3721af137c58ecc9b66a8f78ff24c6fdfe2e23b`（PR #413，base `5af762306dfecafb82df42f32cd5fee46fb96e11`）判定第二輪 finding (2) 仍未完整消除，退修一項；對照如下，沿用 §0.7 表格格式。

| Finding | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據位置 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| (2 續) `PAYABLES_SCHEMA_SQL` 仍只核對「policy 運算式」與「對方模組的表級權限」，漏判 policy 綁錯角色與任一方的欄位級授權漂移 | `database/tools/verify_database.py::PAYABLES_SCHEMA_SQL`（第 134–189 行，`polroles`／`has_any_column_privilege` 檢查） | 舊版（候選 `a3721af1...`）：(a) `pg_policy` 比對只核對 `polname`／`pg_get_expr(polqual/polwithcheck)`，未核對 `polcmd`／`polpermissive`／`polroles`，也未核對每表恰一條 policy；對 `finance.payable` 或 `finance.payable_history` 單獨執行 `ALTER POLICY tenant_isolation ... TO longhao_m12` 後 `polroles::regrole[]` 變為 `{longhao_m12}`，兩張表運算式都未變，PAYABLES_SCHEMA_SQL 無錯放行。(b) 其他模組與 M14 自身的欄位級漂移只用 `has_table_privilege`；`GRANT SELECT (purpose) ON finance.payable TO longhao_m12` 與 `GRANT UPDATE (status) ON finance.payable_history TO longhao_m14` 都只設定欄位級 ACL，`has_table_privilege` 對兩者皆回傳 `false`，PAYABLES_SCHEMA_SQL 同樣無錯放行。四案本機重放舊版 SQL（抽取 `git show HEAD~1^{tree}:database/tools/verify_database.py` 對應候選那版 `PAYABLES_SCHEMA_SQL` 常數字串）全數 0 個 ERROR，與 Codex 回報「四案皆無 ERROR，六個負例只攔兩個」一致——同為驗證器誤報，未見 0009 本身跨戶，正式 `PostgresRepository._connection` 走向 `longhao_m14`，不受此誤報影響。修正版：policy 檢查改為每表 `(SELECT count(*) FROM pg_policy WHERE polrelid=head/hist) <> 1` 加 `polcmd='*' AND polpermissive AND polroles=ARRAY['longhao_m14'::regrole]::oid[]`；欄位級檢查新增 `has_any_column_privilege('longhao_m14',head,'REFERENCES')`、`has_any_column_privilege('longhao_m14',hist,'UPDATE')`、`has_any_column_privilege('longhao_m14',hist,'REFERENCES')`，以及對「其他模組」角色的 `EXISTS` 子句加入 `has_any_column_privilege(oid,head/hist,'SELECT,INSERT,UPDATE,REFERENCES')`。四案重跑後皆正確拋出例外（兩案 `missing payable tenant isolation`、兩案 `unexpected payable module grants`）。未更動 `0009_payables.sql`、`0008_matching.sql`，未對正式路徑補權或擴權 | 擴寫 `test_payables_migration.py::test_schema_metadata_detects_revoked_insert_column_and_tampered_policy`：在既有 2 個負例前加入 1 個乾淨正例（`BEGIN; PAYABLES_SCHEMA_SQL; ROLLBACK;` 不改動任何東西），之後新增 4 個負例（兩表各自 `ALTER POLICY ... TO longhao_m12`、`GRANT SELECT (purpose) ... TO longhao_m12`、`GRANT UPDATE (status) ... TO longhao_m14`），斷言恰 6 個 ERROR 且訊息依序符合預期；另以一次性腳本（非提交測試碼）從 `git show HEAD:database/tools/verify_database.py` 以正則抽出候選 `a3721af1...` 的 `PAYABLES_SCHEMA_SQL` 字串，對同一組 4 個新負例重放，確認該舊版對全部 4 案仍是 0 個 ERROR（重現 Codex 回報的缺陷，而非假設性描述）。`pytest tests/modules/payables/test_payables_migration.py`，Python 3.12.3、pytest 9.2.0，4 passed，退出 0（命令行數與第二輪相同，本輪為改寫同一測試函式，非新增測試，故總數仍 119，見下「本機結果」C 組更正） | 僅涵蓋 Codex 明列的四種負例（policy 角色×2 表、欄位級 SELECT／UPDATE 各一）；未窮舉其他排列（例如對 `payable_history` 做欄位級 SELECT，或 `payable` 做欄位級 UPDATE 超出 `updated_at`），因 Codex 回報的最小重現已限定這四案 |

本輪另修正本文件先前對 Antigravity／118 的過時敘述：先前一次 dispatch 的 Antigravity worker 於到達終態前即退出（見 `.orchestrator/evidence/antigravity-20261221T193059Z-ef25d180.json`），未完成任何審查動作，不構成獨審紀錄；本候選（及上一候選 `a3721af1...`）實際獨審者均為 Codex。`tests/modules/payables/` 全量本機於第二輪起已是 119（含第二輪新增的 `test_schema_metadata_detects_revoked_insert_column_and_tampered_policy`），本文件「本機結果」C 組先前仍誤留 118，本輪已更正為 119 並重新實跑確認（見下）。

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
# 三個「只改入口」的檔案不應新增補 GRANT 測試碼；test_payables_migration.py 本身
# 含 Codex 指定的 GRANT 漂移負例（見「退修（第三輪）」），故排除在此檢查外。
! git grep -n 'GRANT ' -- tests/modules/payables/test_postgres_proposal.py tests/modules/payables/test_persistent_composition.py tests/modules/payables/test_postgres_recovery.py
```

## 本機結果

| 組別 | 通過 | 失敗 | 略過 | 結果 |
| --- | ---: | ---: | ---: | --- |
| A | 4 | 0 | 0 | 退出 0（2 離線 DDL + 1 離線漂移 probe + 1 一般 server；第二輪新增 1 項、改寫 1 項；第三輪擴寫漂移 probe 由 2 案增至「1 乾淨正例＋6 負例」，仍是同一測試函式，總數不變） |
| B | 43 + 19 + 3 = 65 | 0 | 0 | 退出 0；三入口改用 `numbered_migrations()` 後行為與改動前一致，全部改讀正式 0009 |
| C | 119 | 0 | 0 | 退出 0（含 A/B 之外的 test_commands.py、test_http.py 及既有 proposal/recovery/composition 全量），175.27 秒；本文件先前誤留第一輪數字 118，第二輪新增 `test_schema_metadata_detects_revoked_insert_column_and_tampered_policy` 後即為 119，本輪重新實跑確認並更正 |
| D | 53 + 27 | 0 | 0 | 退出 0 |
| E | — | 0 | 0 | 兩模式均 `status:"passed"`；standalone 52 項斷言，ephemeral 另加 22 項（`tests/002_rls_roles.sql`、`tests/003_aml_cft.sql`）共 74 項，`payables_schema_metadata`／`payables_m14_rls_active` 均 `passed`；`PAYABLES_SCHEMA_SQL` 本身對第二輪兩種漂移與第三輪新增四種漂移（policy 角色×2 表、欄位級 SELECT／UPDATE 各一）均另以獨立腳本重現並確認攔截（見「退修（第二輪）」「退修（第三輪）」） |
| F | — | — | — | `build_schema.py` 重跑後與基準零差異（本輪未改 0009/catalog/字典）；0001–0007 相對基準 SHA 零差異；SQL 12 檔 2791 陳述；契約 14 模組、240 操作、407 schemas、64 事件，正例 447、負例 475；公開倉庫定向檢查 2074 檔；`validate_docs.py` 零斷鏈；三個入口檔無 `GRANT ` 補權字串（`test_payables_migration.py` 的 GRANT 行為 Codex 指定漂移負例，單獨列出） |

`python3 -m pyflakes apps/api/src/modules/payables/*.py tests/modules/payables/test_payables_migration.py tests/modules/payables/test_postgres_proposal.py tests/modules/payables/test_persistent_composition.py tests/modules/payables/test_postgres_recovery.py database/tools/verify_database.py database/tools/build_schema.py` 除既有的 `case`／`revisions` 當作 pytest fixture 間接匯入（與 `test_postgres_proposal.py` 原有同型態警告一致，非本卡新增問題）外無其他輸出。

## Hosted 核對

H 由[既有 CI](../../../.github/workflows/ci.yml) 的 `database-runtime-and-isolation`（`python database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL`）與 `contracts-and-documentation` → `Module test suites` 對 `tests/modules/payables/` 的既有迴圈執行，交審時由 PR 本文與 handoff 附最終 SHA、實際 run 連結，Reviewer `Codex` 獨審與 GitHub bus 收錄的同版 CI、merge 分別核對（先前一次 dispatch 的 Antigravity worker 未完成即退出，不構成獨審紀錄，見「退修（第三輪）」）。本機所有案例（含 A/B 的雙連線、CAS、跨程序測試）在本沙箱內即可完整執行，不受「VM 限制禁止啟動一般服務」條款限制，因為沙箱內只啟動私有 Unix socket 的測試用 PostgreSQL（`pg_ctl`／`pgserver`），不是產品服務、預覽伺服器或 Docker Compose。本輪（候選 `a3721af1...` → 本候選）的 hosted CI 尚未觸發，待 handoff 後由 GitHub bus 記錄，列為「待執行」而非略過。

## 未驗項與具體限制

- `tests/diagnostics/ux5-payables-contracts-patch.md` 仍保留對已刪除 `database/proposals/ux-v5/ledger/payables.sql` 的歷史引用；該檔不在本卡 `write_scopes`，未修改，留供後續卡或 Supervisor 核對後處理。
- 正式來源接線（`finance_control/plugin.py` 的單一組裝點）、S15.3 畫面、付款批次、異人放行、銀行對帳、會計過帳、公司核決政策（[BIZ-FIN-01](../../../docs/18-decision-register.md)）及母卡外部驗收仍交回 [UX5-LEDGER](../../../project/ux-v5-workpackets/UX5-LEDGER.md) W03/W05 與母卡流程，本卡不代填。
- 本卡未啟動一般後端、產品服務、瀏覽器或 Docker Compose；hosted CI 的實際 run 連結、job 名稱與 checkout SHA 待候選交審時由 handoff 補齊。
