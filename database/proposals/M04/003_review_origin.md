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
3. **寫入隔離層級限制與併發序列化鎖（修正 Codex2 PR #639 Finding #1）**：
   - 前版 `614b5b69` 僅加 `pg_advisory_xact_lock`，**無法**刷新 `REPEATABLE READ` 已固定的快照，也不足以阻擋混合 `SERIALIZABLE`／`READ COMMITTED` 的併發反向邊（PostgreSQL SSI 不追蹤 `READ COMMITTED` 寫入）。
   - 本版在 `aml.check_review_origin()` 進入時強制檢查 `pg_catalog.lower(pg_catalog.current_setting('transaction_isolation')) = 'read committed'`，否則立即拋出 `SQLSTATE '25000'`（`aml.case_review_origin writes require READ COMMITTED isolation`），與正式實作 `apps/api/src/modules/aml_cft/postgres_repository.py:73` 的 `SET TRANSACTION ISOLATION LEVEL READ COMMITTED` 一致。`SELECT` 讀取仍允許於任何隔離層級執行（見 `RO-27a`、`RO-27d`）。
   - 在 `READ COMMITTED` 前提下，同 `(tenant_id, application_id)` 寫入前取得 `pg_advisory_xact_lock(hashtextextended('aml.case_review_origin:' || tenant_id || ':' || application_id, 17))`；等待鎖釋放後的後續敘述必取得最新 MVCC 快照執行遞迴祖先檢查，從而避免同層級與混層級的併發成環並保留正常併發鏈。該命名空間與 M04 既有的租戶鎖（seed `4`）及 M11 的客戶鎖分離。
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

> 範圍聲明（回應 Codex2 PR #639 Finding #2）：`RO-23`～`RO-26` 在 SQL 測試檔中以手寫 `core.audit_event` 列進行交易回滾／重送模擬，且整段 Phase 3 最終執行 `ROLLBACK`，因此**僅屬 SQL 層模擬**；正式 repository `_audit_failure` 獨立交易稽核與跨程序重啟驗證仍留待 `#636` 與 `UX5-REFUND` 原卡完成。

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

# 4. 實跑提案契約測試（53 項 ASSERT-PASS：涵蓋來源、循環、跨租戶/申辦/客戶、權限、不可變、回滾與拒絕稽核模擬、隔離層級拒絕）
psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 -f database/proposals/M04/003_review_origin_test.sql

# 5. 全新連線（第二個 psql 程序）以 longhao_m04 核對兩筆付款各自的父鏈、根、未知歷史與租戶隔離
#    （僅查總數無法識別兩鏈互換；此處比對精確邊集合與遞迴根案並於不符時 RAISE EXCEPTION）
psql "$LONGHAO_TEST_DATABASE_URL" -v ON_ERROR_STOP=1 <<'SQL'
BEGIN ISOLATION LEVEL READ COMMITTED;
SET LOCAL ROLE longhao_m04;
SELECT set_config('app.tenant_id', 'a2d788c2-2287-5f87-a543-e0ad843ccea7', true);

DO $$
DECLARE
  t1 constant uuid := 'a2d788c2-2287-5f87-a543-e0ad843ccea7';
  app1 constant uuid := '04030000-0000-5000-8000-000000000001';
  pay_a constant uuid := '04030000-0000-5000-8000-000000000011';
  pay_b constant uuid := '04030000-0000-5000-8000-000000000012';
  case_a constant uuid := '04030000-0000-5000-8000-000000000101';
  case_a1 constant uuid := '04030000-0000-5000-8000-000000000102';
  case_a2 constant uuid := '04030000-0000-5000-8000-000000000103';
  case_a3 constant uuid := '04030000-0000-5000-8000-000000000104';
  case_b constant uuid := '04030000-0000-5000-8000-000000000201';
  case_b1 constant uuid := '04030000-0000-5000-8000-000000000202';
  legacy_seed constant uuid := 'f7d4331c-ea80-550d-bc01-3c075521f48b';
  ref_a uuid;
  ref_b uuid;
  root_a uuid;
  depth_a integer;
  root_b uuid;
  depth_b integer;
  edge_mismatches bigint;
BEGIN
  SELECT r.case_id INTO STRICT ref_a
    FROM aml.case_payment_referral AS r
   WHERE r.tenant_id = t1 AND r.application_id = app1 AND r.original_payment_id = pay_a;
  SELECT r.case_id INTO STRICT ref_b
    FROM aml.case_payment_referral AS r
   WHERE r.tenant_id = t1 AND r.application_id = app1 AND r.original_payment_id = pay_b;
  IF ref_a <> case_a OR ref_b <> case_b THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: payment referrals mismatch (pay_a->%, pay_b->%)', ref_a, ref_b;
  END IF;

  WITH RECURSIVE lineage(node_id, parent_id, depth) AS (
    SELECT o.case_id, o.parent_case_id, 0
      FROM aml.case_review_origin AS o
     WHERE o.tenant_id = t1 AND o.case_id = case_a3
    UNION ALL
    SELECT o.case_id, o.parent_case_id, lineage.depth + 1
      FROM lineage
      JOIN aml.case_review_origin AS o
        ON o.tenant_id = t1 AND o.case_id = lineage.parent_id
  )
  SELECT node_id, depth INTO STRICT root_a, depth_a
    FROM lineage WHERE parent_id IS NULL;
  IF root_a <> case_a OR depth_a <> 3 THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: pay_a lineage mismatch (root=%, depth=%)', root_a, depth_a;
  END IF;

  WITH RECURSIVE lineage(node_id, parent_id, depth) AS (
    SELECT o.case_id, o.parent_case_id, 0
      FROM aml.case_review_origin AS o
     WHERE o.tenant_id = t1 AND o.case_id = case_b1
    UNION ALL
    SELECT o.case_id, o.parent_case_id, lineage.depth + 1
      FROM lineage
      JOIN aml.case_review_origin AS o
        ON o.tenant_id = t1 AND o.case_id = lineage.parent_id
  )
  SELECT node_id, depth INTO STRICT root_b, depth_b
    FROM lineage WHERE parent_id IS NULL;
  IF root_b <> case_b OR depth_b <> 1 THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: pay_b lineage mismatch (root=%, depth=%)', root_b, depth_b;
  END IF;

  WITH expected(case_id, parent_case_id) AS (
    VALUES
      (case_a,  NULL::uuid),
      (case_a1, case_a),
      (case_a2, case_a1),
      (case_a3, case_a2),
      (case_b,  NULL::uuid),
      (case_b1, case_b)
  ), actual AS (
    SELECT o.case_id, o.parent_case_id
      FROM aml.case_review_origin AS o
      JOIN aml.case_file AS cf ON cf.tenant_id = o.tenant_id AND cf.id = o.case_id
     WHERE o.tenant_id = t1 AND cf.application_id = app1
  )
  SELECT count(*) INTO edge_mismatches
    FROM (
      (SELECT * FROM expected EXCEPT ALL SELECT * FROM actual)
      UNION ALL
      (SELECT * FROM actual EXCEPT ALL SELECT * FROM expected)
    ) AS diff;
  IF edge_mismatches <> 0 THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: app_ro_1 edge set mismatch count=%', edge_mismatches;
  END IF;

  IF NOT EXISTS (SELECT 1 FROM aml.case_file WHERE tenant_id = t1 AND id = legacy_seed)
     OR EXISTS (SELECT 1 FROM aml.case_review_origin WHERE tenant_id = t1 AND case_id = legacy_seed) THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: legacy seed case must exist without review origin row';
  END IF;

  PERFORM set_config('app.tenant_id', 'b439fa49-31bd-5745-a6ae-1a867e5f1495', true);
  IF (SELECT count(*) FROM aml.case_review_origin) <> 0 THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: T2 tenant isolation leaked rows';
  END IF;

  PERFORM set_config('app.tenant_id', '', true);
  IF (SELECT count(*) FROM aml.case_review_origin) <> 0 THEN
    RAISE EXCEPTION 'FRESH-CHECK-FAIL: empty tenant context leaked rows';
  END IF;

  RAISE NOTICE 'FRESH-CHECK-PASS: pay_a(depth=3->case_a), pay_b(depth=1->case_b), exact 6 edges, legacy unknown, T2/empty isolated';
END $$;
ROLLBACK;
SQL

# 6. 雙連線併發回歸（C1..C4）：使用獨立合成申辦 app_ro_conc，不更動 app_ro_1 與 seed
python3 - <<'PY'
import os
import threading
import time
import psycopg

DSN = os.environ["LONGHAO_TEST_DATABASE_URL"]
T1 = "a2d788c2-2287-5f87-a543-e0ad843ccea7"
CUST1 = "37c81365-3290-5667-8091-8e32df231885"
PKG = "80b26ee1-e765-51fa-8021-3c70645d7fb3"
ACTOR_AML = "b44e574a-39b0-5d78-98f0-a91477cab96b"
APP_CONC = "04030000-0000-5000-8000-000000000002"

C1_A = "04030000-0000-5000-8000-000000001101"
C1_B = "04030000-0000-5000-8000-000000001102"
C2_A = "04030000-0000-5000-8000-000000001201"
C2_B = "04030000-0000-5000-8000-000000001202"
C3_R = "04030000-0000-5000-8000-000000001301"
C3_X = "04030000-0000-5000-8000-000000001302"
C3_Y = "04030000-0000-5000-8000-000000001303"
C4_A = "04030000-0000-5000-8000-000000001401"
C4_B = "04030000-0000-5000-8000-000000001402"

def setup_fixture():
    with psycopg.connect(DSN, autocommit=False) as db:
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
        db.execute(
            """
            INSERT INTO customer.application (
              tenant_id, id, customer_id, service_code, status, package_version_id, service_selections, intent
            ) VALUES (
              %s, %s, %s, 'RESEARCH_ACCESS', 'accepted', %s,
              '[{"service_code":"RESEARCH_ACCESS","quote_version":"SYNTHETIC","currency":"TWD"}]'::jsonb, 'new'
            )
            """,
            (T1, APP_CONC, CUST1, PKG),
        )
        db.execute("SET LOCAL ROLE longhao_m04")
        for cid in (C1_A, C1_B, C2_A, C2_B, C3_R, C3_X, C3_Y, C4_A, C4_B):
            db.execute(
                """
                INSERT INTO aml.case_file (
                  tenant_id, id, customer_id, application_id, screening_id, status, owner_actor_id, risk_level
                ) VALUES (%s, %s, %s, %s, NULL, 'open', %s, 'standard')
                """,
                (T1, cid, CUST1, APP_CONC, ACTOR_AML),
            )
        db.execute(
            "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, NULL)",
            (T1, C3_R),
        )
        db.commit()

def wait_for_advisory_waiter(monitor_pid):
    deadline = time.monotonic() + 10.0
    with psycopg.connect(DSN, autocommit=True) as obs:
        while time.monotonic() < deadline:
            row = obs.execute(
                "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND NOT granted AND pid = %s",
                (monitor_pid,),
            ).fetchone()
            if row:
                return
            time.sleep(0.05)
    raise AssertionError(f"timed out waiting for pid={monitor_pid} on advisory lock")

def fetch_edges(case_ids):
    with psycopg.connect(DSN, autocommit=False) as db:
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
        db.execute("SET LOCAL ROLE longhao_m04")
        rows = db.execute(
            "SELECT case_id::text, parent_case_id::text FROM aml.case_review_origin WHERE tenant_id = %s AND case_id = ANY(%s::uuid[]) ORDER BY case_id",
            (T1, list(case_ids)),
        ).fetchall()
        db.rollback()
        return rows

setup_fixture()

# C1: REPEATABLE READ vs REPEATABLE READ (Codex2 static repro)
with psycopg.connect(DSN, autocommit=False) as t1, psycopg.connect(DSN, autocommit=False) as t2:
    for db in (t1, t2):
        db.execute("BEGIN ISOLATION LEVEL REPEATABLE READ")
        db.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
        db.execute("SET LOCAL ROLE longhao_m04")
        db.execute("SELECT count(*) FROM aml.case_review_origin").fetchone()
    for label, db, child, parent in (("T1", t1, C1_A, C1_B), ("T2", t2, C1_B, C1_A)):
        try:
            db.execute(
                "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
                (T1, child, parent),
            )
            raise AssertionError(f"C1 {label}: expected SQLSTATE 25000")
        except psycopg.Error as exc:
            assert exc.sqlstate == "25000" and "READ COMMITTED" in str(exc), f"C1 {label}: {exc.sqlstate} {exc}"
        db.rollback()
assert fetch_edges((C1_A, C1_B)) == [], "C1 must leave zero rows"
print("CONC-PASS: C1 REPEATABLE READ reverse edges both rejected (25000)")

# C2: READ COMMITTED concurrent reverse edge A->B vs B->A
t2_result = {}
t2_ready = threading.Event()
def run_c2_t2():
    try:
        with psycopg.connect(DSN, autocommit=False) as t2:
            t2.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            t2.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
            t2.execute("SET LOCAL ROLE longhao_m04")
            t2_result["pid"] = t2.execute("SELECT pg_backend_pid()").fetchone()[0]
            t2_ready.set()
            t2.execute(
                "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
                (T1, C2_B, C2_A),
            )
            t2.commit()
            t2_result["ok"] = True
    except psycopg.Error as exc:
        t2_result["sqlstate"] = exc.sqlstate
        t2_result["message"] = str(exc)

with psycopg.connect(DSN, autocommit=False) as t1:
    t1.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
    t1.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
    t1.execute("SET LOCAL ROLE longhao_m04")
    t1.execute(
        "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
        (T1, C2_A, C2_B),
    )
    th = threading.Thread(target=run_c2_t2)
    th.start()
    assert t2_ready.wait(timeout=5.0)
    wait_for_advisory_waiter(t2_result["pid"])
    t1.commit()
    th.join(timeout=10.0)
    assert not th.is_alive()
assert t2_result.get("sqlstate") == "23514" and "cyclic review origin" in t2_result.get("message", ""), t2_result
assert fetch_edges((C2_A, C2_B)) == [(C2_A, C2_B)], "C2 must retain only C2_A->C2_B"
print("CONC-PASS: C2 READ COMMITTED concurrent reverse edge rejected (23514)")

# C3: READ COMMITTED concurrent normal chain preserved (C3_Y->C3_X->C3_R->NULL)
t2_result = {}
t2_ready = threading.Event()
def run_c3_t2():
    try:
        with psycopg.connect(DSN, autocommit=False) as t2:
            t2.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            t2.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
            t2.execute("SET LOCAL ROLE longhao_m04")
            t2_result["pid"] = t2.execute("SELECT pg_backend_pid()").fetchone()[0]
            t2_ready.set()
            t2.execute(
                "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
                (T1, C3_Y, C3_X),
            )
            t2.commit()
            t2_result["ok"] = True
    except psycopg.Error as exc:
        t2_result["sqlstate"] = exc.sqlstate
        t2_result["message"] = str(exc)

with psycopg.connect(DSN, autocommit=False) as t1:
    t1.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
    t1.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
    t1.execute("SET LOCAL ROLE longhao_m04")
    t1.execute(
        "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
        (T1, C3_X, C3_R),
    )
    th = threading.Thread(target=run_c3_t2)
    th.start()
    assert t2_ready.wait(timeout=5.0)
    wait_for_advisory_waiter(t2_result["pid"])
    t1.commit()
    th.join(timeout=10.0)
    assert not th.is_alive()
assert t2_result.get("ok") is True, t2_result
assert fetch_edges((C3_R, C3_X, C3_Y)) == [(C3_R, None), (C3_X, C3_R), (C3_Y, C3_X)]
print("CONC-PASS: C3 READ COMMITTED concurrent normal chain preserved")

# C4: Mixed isolation READ COMMITTED vs SERIALIZABLE
with psycopg.connect(DSN, autocommit=False) as t1, psycopg.connect(DSN, autocommit=False) as t2:
    t2.execute("BEGIN ISOLATION LEVEL SERIALIZABLE")
    t2.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
    t2.execute("SET LOCAL ROLE longhao_m04")
    t2.execute("SELECT count(*) FROM aml.case_review_origin").fetchone()

    t1.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
    t1.execute("SELECT set_config('app.tenant_id', %s, true)", (T1,))
    t1.execute("SET LOCAL ROLE longhao_m04")
    t1.execute(
        "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
        (T1, C4_A, C4_B),
    )
    t1.commit()

    try:
        t2.execute(
            "INSERT INTO aml.case_review_origin (tenant_id, case_id, parent_case_id) VALUES (%s, %s, %s)",
            (T1, C4_B, C4_A),
        )
        raise AssertionError("C4 T2: expected SQLSTATE 25000")
    except psycopg.Error as exc:
        assert exc.sqlstate == "25000" and "READ COMMITTED" in str(exc), f"C4 T2: {exc.sqlstate} {exc}"
    t2.rollback()
assert fetch_edges((C4_A, C4_B)) == [(C4_A, C4_B)], "C4 must retain only C4_A->C4_B"
print("CONC-PASS: C4 mixed READ COMMITTED vs SERIALIZABLE reverse edge rejected (25000)")
PY
```

## 6. 交付證據與未驗項（`AI_COLLABORATION_GUIDE.md` §0.7）

### 6.1 本機靜態／離線檔案指紋（含前版 `614b5b69` 與本版對照）

| 版本／候選 SHA | 檔案 | 行數 | `pglast` 頂層敘述數 | SHA-256 |
| --- | --- | ---: | ---: | --- |
| 前版（PR #639 審查退修基準 `614b5b6914671b1ca00d24ac2ad37c0ce12f7798`） | `database/proposals/M04/003_review_origin.sql` | 135 | 23 | `6ee394ba0cbadd2e31fbf39db798c003c9d4e02d7bcb3d68198b6ea12b8d57be` |
| 前版（PR #639 審查退修基準 `614b5b6914671b1ca00d24ac2ad37c0ce12f7798`） | `database/proposals/M04/003_review_origin_test.sql` | 975 | 112（46 assertions） | `2acde991fc0c2a2f27e669b0159fed2e9b777613abec85679114a01fb6a7557c` |
| 本版（修正 Finding #1 後送審前推送 SHA） | `database/proposals/M04/003_review_origin.sql` | 146 | 23 | `5bccb8e828fe453bae25f2f7d0144ebb270d71934344fa55eff21c7c0cd83554` |
| 本版（修正 Finding #1 後送審前推送 SHA） | `database/proposals/M04/003_review_origin_test.sql` | 1068 | 138（53 assertions：`RO-01`～`RO-27g`） | `724c9d1184f3b3f73f97861684ffd096da43108d3207d961d4142e07d10254a2` |

### 6.2 驗收對應表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Codex2 PR #639 Finding #1**：`pg_advisory_xact_lock` 無法刷新 `REPEATABLE READ` 快照，導致併發反向邊 `A->B` 與 `B->A` 可雙提交 | `database/proposals/M04/003_review_origin.sql`（`aml.check_review_origin()` 入口拒絕非 `READ COMMITTED` 寫入，拋出 `SQLSTATE '25000'`，對齊 `apps/api/src/modules/aml_cft/postgres_repository.py:73`）；`003_review_origin_test.sql`（Phase 1–3 明示 `BEGIN ISOLATION LEVEL READ COMMITTED;`、新增 Phase 4 `RO-27a`～`RO-27g`）；本文件 §5 Step 6（雙連線回歸 `C1`～`C4`） | `614b5b69`：靜態重現兩個 `REPEATABLE READ` 連線預固定快照後可雙提交 `A->B`、`B->A`；本版：於提案層強制拒絕 `REPEATABLE READ`／`SERIALIZABLE`／`READ UNCOMMITTED` 寫入（`25000`），保留非 `READ COMMITTED` 的 `SELECT` 讀取，並在 `READ COMMITTED` 下由 `pg_advisory_xact_lock` 序列化後取得最新快照擋環 | 本機離線 `pglast.parse_sql` 通過（exit `0`；23／138 敘述，53 assertions，無行內 `--` 註解）；§5 Step 5 SQL（5 敘述）`pglast.parse_sql` 通過；§5 Step 6 Python 雙連線腳本 `ast.parse` 通過 | **未實跑 PG16**：`RO-27a`～`RO-27g` 與雙連線回歸 `C1`～`C4`（含 `REPEATABLE READ`、`READ COMMITTED` 反向邊、`READ COMMITTED` 正常鏈、混層級 `READ COMMITTED` vs `SERIALIZABLE`）待授權 hosted 拋棄式 PG16 實跑確認 |
| **Codex2 PR #639 Finding #2**：PG16 未實跑；`ci.yml:439` 與 `database/tools/verify_database.py:311` 未執行本提案；新連線需核對每筆付款父鏈而非僅看總數；`RO-23`～`RO-26` 屬 SQL 模擬 | 本文件 §3（明標 `RO-23`～`RO-26` 為 SQL 層模擬，非正式 repository 獨立稽核）；§5 Step 5（以第二個 `psql` 連線逐筆核對 `pay_ro_a`、`pay_ro_b` 父鏈／根、精確 6 條邊集合、舊案未知與 `T2`／空租戶隔離）；§5 Step 6（`C1`～`C4`） | `614b5b69`：§5 Step 5 僅查計數無法辨識兩鏈互換，且全段 PG16 為 `NOT RUN`；本版：已將 Step 5 升級為精確邊集合與遞迴根案比對（不符即 `RAISE EXCEPTION`），並備妥 Step 6 雙連線回歸，但**仍受 VM 禁啟 DB 及 `write_scopes` 不含 `ci.yml`／`verify_database.py` 限制** | 本機離線檢查見 §6.3；**無 hosted PG16 run/log** | **BLOCKER（待 Supervisor／Codex 協調）**：一般 CI 不執行提案且不能代替本項；須於授權 hosted 拋棄式 PG16 依 §5 Steps 1–6 實跑本版推送 SHA 並附命令、退出碼與 run/log 後再交 `Codex2` 審查 |
| ODay 雙案循環缺陷（`A->B`、`B->A` 均成功）與多節點／多列／歷史反指循環 | `database/proposals/M04/003_review_origin.sql`（`AFTER INSERT` + `WITH RECURSIVE`）；`003_review_origin_test.sql`（`RO-06`～`RO-11`） | 原 blob `85c0aab36b` 僅有 1 節點 `CHECK`；`614b5b69` 與本版均補齊遞迴祖先檢查與 `AFTER INSERT` 多列可見性 | `pglast.parse_sql` 通過（exit `0`） | **未實跑 PG16**：須於 hosted PG16 實跑 §5 確認 |
| 明示根案 vs 未知歷史、同票雙付款與多層複核、跨租戶／申辦／客戶、未綁定舊案 | `003_review_origin.sql`（`PRIMARY KEY`、雙複合 FK、NULL vs 缺列）；`003_review_origin_test.sql`（`RO-01`～`RO-05`、`RO-12`～`RO-15`） | 沿用 `m04-proposal.patch` 欄位與三態語義；保留 `child.application_id IS NOT NULL` 與 `parent_customer_id` 防禦檢查 | `pglast.parse_sql` 通過（exit `0`） | **未實跑 PG16**：須於 hosted PG16 實跑與 Step 5 新連線逐鏈核對 |
| 不可變、FORCE RLS、最小權限、SQL 層回滾／重送模擬 | `003_review_origin.sql`（`FORCE RLS`、`guard_row`、`no_truncate`、`REVOKE/GRANT`）；`003_review_origin_test.sql`（`RO-16`～`RO-26`；另補齊 `RO-17a` 前還原 `app.tenant_id` 至 `T1`） | 保留 `no_truncate` 與函式 `REVOKE/GRANT`；修正 `RO-17a` 前租戶 GUC 遺留空字串問題；明確標記 `RO-23`～`RO-26` 為手寫稽核列並最終 `ROLLBACK` 之 SQL 模擬 | `pglast.parse_sql` 通過（exit `0`） | **未實跑 PG16**；正式 repository `_audit_failure` 獨立稽核及跨程序重啟驗證留待 `#636`／`UX5-REFUND` |
| 提案與正式 migration 區別、steward 編號（`0011`）與接回順序 | 本文件 §2–§5 | 文件核對不適用舊版重現 | `scripts/validate_docs.py` 等離線檢查（見 §6.3） | `#636`（`m04-scope`＋`m04-projection`）、`UX5-REFUND`（HTTP 409/200、重啟持久化、併發、真實通路與帳務勾稽）不在本卡範圍，均**未完成／未驗** |

### 6.3 本機離線檢查結果

- `pglast.parse_sql` + 行內 `--` 註解檢查（`/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python`）：exit `0` — `003_review_origin.sql` 23 敘述、`003_review_origin_test.sql` 138 敘述（53 assertions：`RO-01`～`RO-27g`、`select_asserts=49` + `perform_asserts=4`），兩檔皆 `inline_comments=0`。
- §5 Step 5 新連線 SQL `pglast.parse_sql`：exit `0` — 5 頂層敘述通過。
- §5 Step 6 雙連線併發 Python 腳本 `ast.parse`：exit `0` — 語法通過。
- `git diff --check`：exit `0`。
- `scripts/validate_docs.py`：exit `0` — `PASS documentation: 14 parallel modules, 295 API operations traced, 244 acceptance cases, 182 trace rows; implementation UAT status remains separately recorded`。
- `scripts/validate_contracts.py`：exit `0` — `status=passed`（14 modules, 295 operations, 555 schemas, 74 event contracts, 537 positive / 553 negative schema cases）。
- `scripts/validate_sql.py`：exit `0` — `PASS SQL syntax: 14 files, 2819 top-level statements; runtime/RLS not implied`（注意：此腳本只掃描 `migrations/`、`seeds/`、`tests/`，**未**涵蓋 `proposals/`）。
- 個別檔案衛生掃描（副檔名與常見私鑰／token pattern）：exit `0` — `PASS scoped hygiene: 3 files clean`（工作樹另存在非本卡之既有未追蹤符號連結 `apps/admin/node_modules`，未更動，故 `scripts/check_public_repository.py` 在 `614b5b69` 曾為該既有 symlink 回報 exit `1`）。
- **Hosted PG16 / CI**：本版尚未送審（`blocker` 等待授權 hosted 拋棄式 PG16 實跑 §5 Steps 1–6）。

### 6.4 明確列為未驗與阻塞的項目

1. **PG16 實際執行與 Finding #2 阻塞（NOT RUN — BLOCKED）**：本 VM 依 `AI_COLLABORATION_GUIDE.md` 禁止啟動本機資料庫／`pgserver`／`docker compose`；`.github/workflows/ci.yml:439` 與 `database/tools/verify_database.py:311` 不執行 `database/proposals/` 且不在本卡 `write_scopes`，故一般 PR CI 無法代替本項。本卡暫記 `blocker` 等待 `Codex`／Supervisor 協調授權 hosted 拋棄式 PG16 環境，針對本版推送 SHA 實跑 §5 Steps 1–6（含正式遷移、seed、提案前後 `001`–`003`、提案測試 53 assertions、新連線逐付款父鏈／根／未知／隔離核對，以及 `C1`～`C4` 雙連線併發回歸），附完整命令、退出碼、PG16 版本及 run/log 後再送回 `Codex2` 審查。
2. **併發雙連線競爭 `C1`～`C4`（NOT RUN）**：§5 Step 6 已備妥完整腳本並通過 `ast.parse`，待上述 hosted PG16 實跑。
3. **跨程序資料庫重啟、`#636` 投影接線與正式 `_audit_failure` 獨立稽核（NOT RUN）**：屬 `#636` 與 Data Steward 接入正式 `0011` migration 後的驗收範圍。
4. **`UX5-REFUND` HTTP 雙付款、出款防重複、真實通路與帳務勾稽（NOT RUN）**：屬原 `UX5-REFUND` 卡範圍。
