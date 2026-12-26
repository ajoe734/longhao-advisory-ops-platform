# M04 複核來源資料庫提案說明（`003_review_origin`）

## 1. 基準、來源與範圍

- **基準（base）**：`origin/dev` `11b71a98245df5eada29bdf0d4fb805ab79a22a2`
- **工作分支**：`antigravity2/ux5-m04-review-origin-proposal-20261227`
- **Task ID**：`UX5-M04-REVIEW-ORIGIN-PROPOSAL-20261227`
- **審查者**：`Codex2`
- **參考原案**：`.artifacts/ux5-verification-1227-08/refund/README.md` 與 `m04-proposal.patch`（原 blob `85c0aab36bd6b66d30592b4bfac2607306924d26`）
- **相關交付線（本卡未套用、未修改、未推定完成）**：
  - `#636`（`UX5-AML-REFUND-PAYMENT-ELIGIBILITY-20261227`，PR head `77b13f284ddddefc37471f939a3c2b35f1663595`）
  - `UX5-REFUND`（M14 退款核准／執行線）
- **本卡寫入範圍（僅 3 檔）**：
  - [`003_review_origin.sql`](003_review_origin.sql)
  - [`003_review_origin_test.sql`](003_review_origin_test.sql)
  - [`003_review_origin.md`](003_review_origin.md)
- **未變更項目**：未修改 `database/migrations/*`、`database/catalog.json`、`database/data-dictionary.md`、`database/tools/*`、`apps/api/*`、`tests/*` 或 `.github/workflows/*`；未套用 `m04-joint.patch`、`m04-scope.patch` 或 `m04-projection.patch`；未執行任何真實付款或外部整合。

> 本檔案位於 `database/proposals/M04/`，屬於**資料契約提案**，**不是**已編號的正式 migration，**不得**代替正式交付。

## 2. 資料契約語義與 ODay 循環缺陷修正

### 2.1 三態來源語義（禁止以時間或申辦最新核定推定）

`aml.case_review_origin(tenant_id, case_id, parent_case_id)` 與 `m04-projection.patch` 保持 100% 欄位與表名相容，並嚴格區分三種狀態：

| 狀態 | 資料庫表現 | 語義 | 退款／放行解讀 |
| --- | --- | --- | --- |
| 明示根案 | 存在資料列且 `parent_case_id IS NULL` | 新建之獨立案件（例如某筆付款的原始轉介案） | 僅此案自身（或其明確複核子鏈）的核決可涵蓋該付款 |
| 明示複核子案 | 存在資料列且 `parent_case_id IS NOT NULL` | 明確承接同租戶、同申辦、同客戶之既有父案 | 沿 `parent_case_id` 向上唯一追溯原案，支援多層複核 |
| 未知歷史來源 | **無**對應資料列（含升級前既有案件） | 歷史關聯未知，**不等於**明示根案 | 不可沿用其他案件核准；無法確認時維持未核定（`pending`／`indeterminate`） |

`parent_case_id` 的外鍵刻意指向 `aml.case_file (tenant_id, id)`，而**不**指向 `aml.case_review_origin`：如此升級後針對舊案件（無 `case_review_origin` 列）建立的明確新複核，仍可合法記錄 `parent_case_id = legacy_case_id`，且不會為舊案件偽造任何歷史來源列（見測試 `RO-05`）。

### 2.2 修正 ODay 雙案循環缺陷

原提案 blob `85c0aab36b` 僅有 `CHECK (parent_case_id IS DISTINCT FROM case_id)`（擋 1 節點自指）與 `BEFORE INSERT` 同租戶／申辦／客戶檢查。ODay 在 PG 16.15 實證：同一租戶與申辦的兩個已建案件可先後寫入 `A -> B` 與 `B -> A`，兩筆皆成功。

本候選 [`003_review_origin.sql`](003_review_origin.sql) 進行以下加固：

1. **改為 `AFTER INSERT` 觸發器 `aml.check_review_origin()`**（`SET search_path = pg_catalog`，invoker rights）：
   - 保留 PostgreSQL 標準約束錯誤優先序：RLS `WITH CHECK`（`42501`）→ `CHECK` 自指（`23514`）→ `PRIMARY KEY` 重複（`23505`）→ 複合 `FOREIGN KEY` 跨租戶（`23503`）→ 業務與無環驗證（`23514`）。
   - 因 `AFTER INSERT` 可見同一多列 `INSERT` 陳述句寫入的全部新列，單句 `(A->B), (B->A)` 也會被整句擋下並回滾（見 `RO-10a`/`RO-10b`）。
2. **遞迴祖先檢查（`WITH RECURSIVE ancestry`）**：
   - 從 `NEW.parent_case_id` 向上走訪（含 `visited` 防護），若遇到 `NEW.case_id` 即拋出 `SQLSTATE '23514'`（`cyclic review origin`），完整阻斷：
     - 1 節點自指（`RO-06`）
     - 2 節點循環 `A->B, B->A`（ODay 回歸，`RO-08`）
     - 3 節點／N 節點循環 `P->Q, Q->R, R->P`（`RO-09`）
     - 單句多列循環（`RO-10a`/`RO-10b`）
     - 歷史舊案反向成環 `legacy_child->legacy` 後再插入 `legacy->legacy_child`（`RO-11`）
3. **併發序列化鎖**：
   - 同 `(tenant_id, application_id)` 寫入前取得 `pg_advisory_xact_lock(hashtextextended('aml.case_review_origin:' || tenant_id || ':' || application_id, 17))`，避免兩條並行交易同時插入 `A->B` 與 `B->A` 形成 race。該命名空間與 M04 既有的租戶鎖（seed `4`）及 M11 的客戶鎖分離。
4. **子案須已綁定申辦**：
   - 檢查 `child.application_id IS NOT NULL`；未綁定申辦的舊案件不可寫入明示根案或子案列（`RO-15a`/`RO-15b`）。
5. **同客戶防禦性檢查**：
   - 雖然 `0005` 的 `aml.bind_application()` 已保證同 `(tenant_id, application_id)` 對應同 `customer_id`，`check_review_origin()` 仍保留 `parent_customer_id IS DISTINCT FROM child_customer_id` 檢查作為縱深防禦（`RO-13`）。
6. **補齊基線檢查、部分索引與截斷保護**：
   - 前置 `DO $$` 檢查 `aml.case_payment_referral`、`aml.audit_link` 存在且 `aml.case_review_origin` 不存在，否則拋出 `SQLSTATE '55000'`，防止誤套於未升級或已含提案／正式表的資料庫。
   - 新增部分 FK 索引 `ix_aml_case_review_origin_parent_case_id`。
   - 除 `BEFORE UPDATE OR DELETE` 觸發器 `guard_row` 外，補齊 `BEFORE TRUNCATE` 語句級觸發器 `no_truncate`（均呼叫 `core.reject_evidence_mutation()`）。
   - 最小權限：`REVOKE ALL ... FROM PUBLIC`，僅授予 `longhao_m04` 資料表 `SELECT, INSERT` 與函式 `EXECUTE`；`FORCE ROW LEVEL SECURITY` 且唯一政策 `tenant_isolation` 嚴格限定 `TO longhao_m04`。

### 2.3 歷史資料處理與回滾原則

- **不自動回填**：升級前案件維持「無 `aml.case_review_origin` 列」（未知來源），嚴禁依建立時間、`case_action` 時間戳或申辦層級最新 `aml.business_clearance` 自動推導或回填父子關聯。
- **切換前核對**：正式切換前，由授權 AML 人員逐筆盤點既有未結退款與待決複核鏈。若可依原始憑證佐證且經核准補證，須另走受控稽核程序；若無法證明來源，須對原案取得明確的新核決（`RO-05` 示範針對舊案建立明確新複核子案而不偽造舊案來源列）。
- **回滾限制**：優先 forward-fix。禁止因異常就切回僅看申辦最新核准的舊版判定邏輯，也不得以 `DROP TABLE` 抹除已產生的來源證據；若混版期間缺寫入權限或缺表，未證實之關聯複核維持攔截／未核定。

## 3. 已移除的舊草稿錯誤測試假設

原案 `.artifacts/ux5-verification-1227-08/refund/README.md` 記錄：舊版草稿測試曾錯誤假設「寫入 `aml.case_review_origin` 失敗時，所有資料表（含 `core.audit_event`）筆數完全不變」。

正式 M04 行為（`service.py` `_audit_failure`）是在原業務交易失敗回滾後，**另行記錄一筆獨立的拒絕稽核**。本候選 [`003_review_origin_test.sql`](003_review_origin_test.sql) 已移除該錯誤假設，保留正式語義（`RO-23`～`RO-26`）：

- `aml.case_file`、`aml.case_review_origin`、`aml.case_payment_referral`、`core.outbox`、`core.idempotency_record` 筆數增量皆為 `0`（業務與冪等記錄完整回滾）。
- `core.audit_event` 筆數**恰好 `+1`**，且該筆紀錄符合 `action = 'm04.refer_third_party_payment'`、`outcome = 'denied'`、`classification = 'restricted_aml'`、`redacted_changes->>'result' = 'rejected'`。
- 恢復 `INSERT` 權限後重送同一指令僅建立一筆業務資料、保留既有拒絕稽核（合計 `audit_event +2`）；相同冪等鍵重複重送遭 `23505` 拒絕。

## 4. 提案與正式 migration 的區別及 steward 接入順序

### 4.1 區別對照

| 面向 | 本提案（`database/proposals/M04/003_review_origin.sql`） | 正式 migration（待 Data Steward 配置） |
| --- | --- | --- |
| 路徑與編號 | `database/proposals/M04/003_review_origin.sql`（提案序號，非全域序號） | `database/migrations/0011_*.sql`（見下方編號說明） |
| CI 自動執行 | 不在 `database/tools/verify_database.py` 的 `numbered_migrations()` 與 `scripts/validate_sql.py` 清單中 | 納入 `numbered_migrations()`、`validate_sql.py`、`database-runtime-and-isolation`（PG16） |
| 字典與 catalog | 未修改 `database/catalog.json`、`database/data-dictionary.md` | 須同步更新表、欄位、複合 FK、索引、RLS 政策與 `verify_database.py` catalog 稽核 SQL |
| 正式部署權限 | 僅供拋棄式 PG16 測試環境驗證契約 | 由受控 migration principal 取得互斥鎖、比對 checksum、登錄 migration history 後套用一次 |
| 交付意義 | 資料契約提案與合成 SQL 測試 | 正式 schema 基線，完成後才能進入 M04／M14 正式整合驗收 |

### 4.2 Steward 編號與接回順序

目前 `database/migrations/` 最新正式編號為 `0010_recovery_governance.sql`。建議 Data Steward 分配下一個全域序號 **`0011`**（暫擬 `0011_aml_review_origin.sql`，最終檔名與序號以 Data Steward 分配為準），並依以下順序接回：

1. **Data Steward（共用資料基線）**：
   - 將經審核的提案 SQL 升格為正式編號 migration `0011_*.sql`（移除僅限提案的註記，確認未與提案重疊套用）。
   - 更新 `database/catalog.json`、`database/data-dictionary.md`、`database/README.md`、`database/migration-operations.md`、`database/tools/verify_database.py`（加入強制 RLS、唯一政策、3 個觸發器及最小授權核對）及 `database/tests/003_aml_cft.sql`。
   - 確認 `m04-review-origin` 正式 migration 與現有 `0001`–`0010`、`001_synthetic.sql` 及 `001`–`003` 測試在 hosted PG16 一次通過且無 skip。
2. **M04 `#636`（`UX5-AML-REFUND-PAYMENT-ELIGIBILITY-20261227`）**：
   - **尚未完成**：此提案不代表 `#636` 已通過。
   - 在正式 migration 就緒後，由 `#636` 原交付線依原 `write_scopes` 接入 `m04-scope.patch` 與 `m04-projection.patch`（`postgres_repository.py`、`repository.py`、`reviews.py` 與對應測試），並調整受限投影對 `aml.case_review_origin` 的讀寫與重啟驗證。
   - 在 hosted PG16 實跑 `tests/modules/aml_cft/test_ux5_persistence_recovery.py`（含 `stop/reopen` 與雙付款複核鏈）。
3. **M14 `UX5-REFUND`（退款核准與執行）**：
   - **尚未完成**：此提案不代表 `UX5-REFUND` 已通過。
   - 接回 `#636` 正式中性判定介面，於 `approve_refund` 與 `execute_refund` 雙時點重查原付款資格、版本與效期。
   - 完成同發票雙付款 HTTP `409`/`200`、跨程序實際重啟、併發競爭與 UX5 完整驗收。
4. **龍好 Supervisor 協調**：
   - 依同版 CI 與 `Codex2` 獨立審查結果安排合併與接回原兩卡（`#636`、`UX5-REFUND`），不得以提案 PR 合併取代原兩卡正式驗收或持久化重啟驗證。

## 5. 可重現的 Hosted PG16 驗證指令（拋棄式空庫）

> 依 VM 限制，**禁止**在本機啟動 PostgreSQL／`pgserver`／`docker compose`。下列指令須在專案核准的 hosted PostgreSQL 16 環境（如 `database-runtime-and-isolation` 的 `postgres:16` service container）對**空白拋棄式資料庫**執行：

```bash
set -euo pipefail
: "${LONGHAO_TEST_DATABASE_URL:?must point to an EMPTY disposable PostgreSQL 16 database}"

# 1. 套用正式 migrations 0001..0010 與合成種子資料
for f in database/migrations/[0-9][0-9][0-9][0-9]_*.sql; do
  psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"
done
psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f database/seeds/001_synthetic.sql

# 2. 提案前既有基線測試
for t in database/tests/001_invariants.sql database/tests/002_rls_roles.sql database/tests/003_aml_cft.sql; do
  psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f "$t"
done

# 3. 套用提案 SQL 並驗證提案前既有測試仍全部通過
psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f database/proposals/M04/003_review_origin.sql
for t in database/tests/001_invariants.sql database/tests/002_rls_roles.sql database/tests/003_aml_cft.sql; do
  psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f "$t"
done

# 4. 實跑提案契約測試（46 項 ASSERT-PASS：涵蓋來源、循環、跨租戶/申辦/客戶、權限、不可變、回滾與拒絕稽核）
psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f database/proposals/M04/003_review_origin_test.sql

# 5. 全新連線（第二個 psql 程序）以 longhao_m04 重讀 T1 與 T2
psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
SET LOCAL ROLE longhao_m04;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);
SELECT count(*) AS t1_origin_rows,
       count(*) FILTER (WHERE parent_case_id IS NULL) AS t1_explicit_roots
  FROM aml.case_review_origin;
SELECT count(*) AS legacy_seed_origin_rows
  FROM aml.case_review_origin
 WHERE case_id = 'f7d4331c-ea80-550d-bc01-3c075521f48b';
SELECT set_config('app.tenant_id', 'b439fa49-31bd-5745-a6ae-1a867e5f1495', true);
SELECT count(*) AS t2_origin_rows
  FROM aml.case_review_origin;
ROLLBACK;
SQL
# 預期：t1_origin_rows = 6, t1_explicit_roots = 2, legacy_seed_origin_rows = 0, t2_origin_rows = 0
```

## 6. 交付證據與未驗項（`AI_COLLABORATION_GUIDE.md` §0.7）

### 6.1 本機靜態／離線檔案指紋

| 檔案 | 行數 | `pglast` 頂層敘述數 | SHA-256 |
| --- | ---: | ---: | --- |
| `database/proposals/M04/003_review_origin.sql` | 135 | 23 | `6ee394ba0cbadd2e31fbf39db798c003c9d4e02d7bcb3d68198b6ea12b8d57be` |
| `database/proposals/M04/003_review_origin_test.sql` | 975 | 112（46 項 assertion） | `2acde991fc0c2a2f27e669b0159fed2e9b777613abec85679114a01fb6a7557c` |

### 6.2 驗收對應表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| ODay 雙案循環缺陷（`A->B`、`B->A` 均成功）與多節點／多列／歷史反指循環 | `database/proposals/M04/003_review_origin.sql`（`aml.check_review_origin()` `AFTER INSERT` + `WITH RECURSIVE` + `pg_advisory_xact_lock`）；`003_review_origin_test.sql`（`RO-06`～`RO-11`） | 原 blob `85c0aab36b` 僅有 1 節點 `CHECK`，ODay PG 16.15 實證 2 節點循環寫入成功；本版補齊遞迴祖先檢查、併發序列化鎖與 `AFTER INSERT` 多列可見性 | 本機離線 `pglast.parse_sql` 通過（exit `0`；23／112 頂層敘述，46 assertions，無行內 `--` 註解）；`003_review_origin_test.sql` 含 `RO-06`～`RO-11` | **未實跑 PG16**：受 VM 禁止啟動本機 DB 限制，且 `ci.yml`／`verify_database.py` 不在本卡 `write_scopes`，須於 hosted PG16 實跑第 5 節確認 |
| 明示根案 vs 未知歷史、同票雙付款與多層複核、跨租戶／申辦／客戶、未綁定舊案 | `003_review_origin.sql`（`PRIMARY KEY`、雙複合 FK、NULL vs 缺列）；`003_review_origin_test.sql`（`RO-01`～`RO-05`、`RO-12`～`RO-15`） | 沿用 `m04-proposal.patch` 欄位與三態語義；新增 `child.application_id IS NOT NULL` 與 `parent_customer_id` 防禦檢查 | `pglast` 語法解析通過；`RO-01`～`RO-05`、`RO-12`～`RO-15` 已納入測試 SQL | **未實跑 PG16**：須於 hosted PG16 實跑與第二連線重讀 |
| 不可變、FORCE RLS、最小權限、獨立拒絕稽核與回滾重送 | `003_review_origin.sql`（`FORCE RLS`、`guard_row`、`no_truncate`、`REVOKE/GRANT`）；`003_review_origin_test.sql`（`RO-16`～`RO-26`） | 補齊 `no_truncate` 觸發器與函式 `REVOKE/GRANT`；移除舊草稿「失敗後全表筆數不變」錯誤假設，保留業務 `+0`＋單筆 `denied`/`rejected` 稽核之正式語義 | `pglast` 語法解析通過；`RO-16`～`RO-26` 已納入測試 SQL | **未實跑 PG16**；雙連線併發競爭（concurrent cycle race）未執行，須於應用層／PG 整合測試補驗 |
| 提案與正式 migration 區別、steward 編號（`0011`）與接回順序 | 本文件第 2–5 節 | 文件核對不適用舊版重現 | `scripts/validate_docs.py` 等離線檢查（見下方 6.3） | `#636`（`m04-scope`＋`m04-projection`）、`UX5-REFUND`（HTTP 409/200、重啟持久化、併發、真實通路與帳務勾稽）不在本卡範圍，均**未完成／未驗** |

### 6.3 本機離線檢查結果

- `pglast.parse_sql` + 行內 `--` 註解檢查（`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python`）：exit `0` — `003_review_origin.sql` 23 statements、`003_review_origin_test.sql` 112 statements（46 assertions，`RO-01`～`RO-26`）。
- `scripts/validate_docs.py`：exit `0` — `PASS documentation: 14 parallel modules, 295 API operations traced, 244 acceptance cases, 182 trace rows`。
- `scripts/validate_contracts.py`：exit `0` — `status=passed`（14 modules, 295 operations, 555 schemas, 74 event contracts）。
- `scripts/validate_sql.py`：exit `0` — `PASS SQL syntax: 14 files, 2819 top-level statements; runtime/RLS not implied`（注意：此腳本只掃描 `migrations/`、`seeds/`、`tests/`，**未**涵蓋 `proposals/`）。
- `scripts/check_public_repository.py`：exit `1` — 唯一失敗項為工作樹既有未追蹤符號連結 `apps/admin/node_modules: symlink target must not be an absolute path`（非本卡檔案，未更動）；本卡新增 3 檔個別掃描（副檔名、`.env`、私鑰／token pattern）為乾淨通過。
- **Hosted CI**：待 push／開 PR 後由 GitHub 觸發（`pending`）。

### 6.4 明確列為未驗的項目

1. **PG16 實際執行（NOT RUN）**：本 VM 依 `AI_COLLABORATION_GUIDE.md` 禁止啟動本機資料庫／`pgserver`／`docker compose`，且 `.github/workflows/ci.yml` 與 `database/tools/verify_database.py` 不在本卡 `write_scopes`，故本輪未在 PG16 實跑 `003_review_origin.sql`、`003_review_origin_test.sql`、提案前後 `001`–`003` 及全新連線重讀；此處只完成 `pglast` 語法解析與靜態 SQL／PL/pgSQL 審查，**不**宣稱 PG16 執行或 RLS 隔離已通過。
2. **併發雙連線競爭（NOT RUN）**：已加入 `pg_advisory_xact_lock` 設計，但實際雙連線交錯寫入 `A->B` 與 `B->A` 尚未實跑。
3. **跨程序資料庫重啟與 `#636` 投影接線（NOT RUN）**：屬 `#636` 與 Data Steward 接入正式 `0011` migration 後的驗收範圍。
4. **`UX5-REFUND` HTTP 雙付款、出款防重複、真實通路與帳務勾稽（NOT RUN）**：屬原 `UX5-REFUND` 卡範圍。
