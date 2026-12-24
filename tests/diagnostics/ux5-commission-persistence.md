# UX5-BONUS-DEV-6：M12 獎金結算 PostgreSQL 資料契約與約束實測證據

- **母卡與接回位置**：[UX5-BONUS](../../project/ux-v5-workpackets/UX5-BONUS.md)。母卡保留 S15.4、S15.5 差異表、畫面證據與全部外部驗收；本任務未修改母卡或其候選。後續 `apps/api/src/modules/commissions/postgres_repository.py` 與正式接線，待 `UX5-ATTRIBUTION` 寫入範圍協調後另行續派。
- **任務分支與開工基準**：分支 `antigravity2/ux5-bonus-dev-6`，開工基準 `origin/dev` = `822d89c35e8338517661291a4705f24c54c10397`。
- **交付檔案**（僅限 `write_scopes` 四檔，未修改 `apps/api/src/modules/commissions/`、`database/migrations/`、`database/proposals/M12/` 或 `.github/workflows/ci.yml`）：
  - [commission-persistence.sql](../../database/proposals/ux-v5/bonus/commission-persistence.sql)
  - [commission-persistence-contract.md](../../database/proposals/ux-v5/bonus/commission-persistence-contract.md)
  - [test_ux5_commission_persistence.py](test_ux5_commission_persistence.py)
  - 本文件（`tests/diagnostics/ux5-commission-persistence.md`）
- **重複交付與 DEV-5 核對**：`origin/dev`（`822d89c3`）無同範圍 PostgreSQL 持久化提案；`UX5-BONUS-DEV-5`（`1e18ee78fd9fb03200f274a88034561766178d8d`，PR #394）僅交付前端 `PayoutPanel.tsx` 補丁 [payout-batch-host.patch](../../project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch) 與診斷紀錄 [ux5-payout-batch-host-patch.md](ux5-payout-batch-host-patch.md)，無重疊。
- **執行環境版本**：Python `3.12.3`、pytest `9.2.0`、psycopg `3.3.9`、pgserver `0.1.4`（內附一次性 PostgreSQL `16.2`）、pglast `8.9`。只用合成身分與合成資料，未啟動產品伺服器、瀏覽器或 Docker Compose，未讀取外部 DSN。

## 1. 實測發現的真實缺陷（唯讀 `M12/001_commissions.sql`）

在一次性 PostgreSQL 16.2 依序套用 `database/migrations/0001..0010` 與唯讀 [M12/001_commissions.sql](../../database/proposals/M12/001_commissions.sql) 後，重現到一項真實缺陷：

- **位置**：[M12/001_commissions.sql](../../database/proposals/M12/001_commissions.sql) L234-239。
- **觸發原因**：`M12/001` 以無括號精確字串比對 `pg_get_constraintdef(oid) = 'CHECK (beneficiary_type <> ''sales''::text OR beneficiary_actor_id IS NOT NULL)'` 尋找並刪除 unnamed baseline CHECK。但在 PostgreSQL 16.2，`pg_get_constraintdef(oid)` 實際回傳含額外括號的：
  ```
  CHECK (((beneficiary_type <> 'sales'::text) OR (beneficiary_actor_id IS NOT NULL)))
  ```
- **舊版重現**：套用 `M12/001` 後，`commission.entry` 同時存在 `entry_check` 與 `m12_entry_sales_actor_or_zero_ck`，導致 `test_entry_zero_award_organic_sales_allowed_nonzero_without_actor_rejected` 初次實跑失敗（`CheckViolation: new row for relation "entry" violates check constraint "entry_check"`，整套首次結果為 8 passed / 2 failed）。
- **修正邊界**：不修改唯讀的 `M12/001_commissions.sql`；在 [commission-persistence.sql](../../database/proposals/ux-v5/bonus/commission-persistence.sql) 內先確認 `m12_entry_sales_actor_or_zero_ck` 存在，再補刪完全符合 PG16 括號定義的殘留 `entry_check`。`commission.adjustment` 的 ENG-COM-01 約束（`prepared_by <> approved_by` 與 `approved_at NOT NULL`）完全未動。
- **修正後結果**：[test_ux5_commission_persistence.py](test_ux5_commission_persistence.py) 的 `test_sql_syntax_and_prerequisite_guard` 同時斷言套用前 `entry_check` 與 `m12_entry_sales_actor_or_zero_ck` 並存、套用後僅留 `m12_entry_sales_actor_or_zero_ck`；全套 **10 passed, 0 failed, 0 skipped**。建議資料 steward 正式編號 `M12/001_commissions.sql` 時一併修正該查詢。

## 2. §0.7 逐項驗收證據表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 契約文件逐項對應 `StoreState` 各集合與資料表並標明分類 | [repository.py](../../apps/api/src/modules/commissions/repository.py) L25-41 → [commission-persistence-contract.md](../../database/proposals/ux-v5/bonus/commission-persistence-contract.md) §2 | 文件核對不適用；全部 16 個欄位皆逐列對應並標註「沿用既有表／M12 提案／本次補充／待核定」 | `scripts/validate_docs.py` 退出 0（PASS documentation） | 屬提案契約，未編號為正式 migration |
| 2. 一次性 PG16 依序套用正式 migration、M12 提案與本次補充 SQL 全部成功 | `database/migrations/0001..0010` → `M12/001_commissions.sql` → `commission-persistence.sql`（`test_sql_syntax_and_prerequisite_guard`） | 初跑因 autocommit 下 `55000` 觸發後未 `ROLLBACK` 報 `InFailedSqlTransaction` → 補 `ROLLBACK` 後通過；缺 `M12/001` 正確回 `55000`，依序套用成功且 `001_synthetic.sql` 相容 | `pytest -v -p no:cacheprovider tests/diagnostics/test_ux5_commission_persistence.py` 退出 0（10 passed / 0 failed / 0 skipped，PG 16.2） | 未於 hosted `database-runtime-and-isolation` 執行（該 job 僅套用正式 migrations） |
| 3. 政策核准時可定案池率與生效日，核准後再改兩欄遭拒 | `commission.guard_policy_version_terms()`（`M12/001`）；`test_policy_approval_finalizes_rate_and_effective_date_then_locks_both` | 通過：draft 不可改 `notes`（`23514`）、maker 不可自核（`23514`）、checker 核准時可寫 `base_pool_rate`/`effective_from`（`version=2`），核准後改任一欄或退回 draft 皆遭 `23514` 拒絕 | 同上，PG 16.2 / `fixture_m12` 非特權角色 | 尚未接上 `CommissionService` 的 `postgres_repository.py` |
| 4. 零元自然續約業務列可缺受款人，非零業務獎金缺受款人遭拒 | `M12/001` L234-239＋`commission-persistence.sql` 補刪殘留 `entry_check`；`test_entry_zero_award_organic_sales_allowed_nonzero_without_actor_rejected` | 舊版（僅 `M12/001`）因殘留 `entry_check` 報 `CheckViolation` → 套用 `commission-persistence.sql` 後，0 元業務列成功、非零缺受款人以 `m12_entry_sales_actor_or_zero_ck`（`23514`）拒絕、有受款人成功 | 同上，PG 16.2；另有套用前後 `pg_constraint` 斷言 | 需 data steward 於正式編號 `M12/001` 時同步修正 |
| 5. 同一付款回執事件重送只留一筆，部分成功付款列重建連線後狀態不變 | `commission.payout_batch_ack`、`commission.guard_payout_line_terms()`；`test_payout_ack_dedupe_and_partial_acceptance_survives_reconnect` | 通過：直插重複 `event_id` 回 `23505`、`ON CONFLICT DO NOTHING` 留 1 筆；`accepted` 寫入後翻轉或改金額遭 `23514` 拒絕；關連線重連後 `batch=paid`、`line_a=True`、`line_b=False`、ack=1 筆 | 同上，PG 16.2 | 僅測 DB 層契約，未測外部薪酬系統回執 |
| 6. 兩獨立連線以同一去重鍵建立 run 或追調僅一筆成功 | `commission.calculation_run(run_key)`、`commission.adjustment(dedupe_key)`、`commission.pending_adjustment_draft(dedupe_key)`；`test_concurrent_two_connections_same_run_key_and_adjustment_dedupe_key` | 通過：`ThreadPoolExecutor(2)` + `Barrier(2)` 雙獨立連線，三項子情境皆為 1 成功 + 1 `UniqueViolation(23505)`，查詢各留 1 筆 | 同上，PG 16.2 | 未測多程序壓測或高併發延遲 |
| 7. 交易中途失敗時業務資料與去重紀錄全部回滾 | `test_mid_transaction_failure_rolls_back_business_and_dedupe_records` | 通過：寫入 `idempotency_record`/`command_response`/`calculation_run`/`calculation_run_recognition`/`job`/`outbox`/`audit_event` 後觸發 `23514`，全部 0 筆；以原鍵重送成功建 1 筆 | 同上，PG 16.2（含 `fixture_audit` 查 `core.audit_event`） | 未測網路中斷／commit ACK 遺失復原 |
| 8. 新增資料表均強制 RLS，跨租戶讀寫與缺租戶設定均遭拒 | `commission-persistence.sql` 六張提案表；`test_forced_rls_cross_tenant_and_missing_tenant_rejection` | 通過：catalog 驗證 `relrowsecurity=true`、`relforcerowsecurity=true` 且無 `DELETE`；缺 `app.tenant_id`（unset／空字串）與跨租戶 `TENANT_B` 皆讀 0 筆、寫 `42501`；`longhao_m01` 讀私表遭 `42501` | 同上，PG 16.2 / `fixture_m12`、`fixture_other_module` | 未測真實 SSO／gateway tenant 注入 |
| 9. 目標 PG 案例實跑零略過，並記錄 CI 是否選入 | `.github/workflows/ci.yml` 核對（見第 3 節） | 10/10 實際執行通過、0 skipped；已記明 CI 未選入 `tests/diagnostics/` | 見第 3 節可重現命令 | `ci.yml` 依任務要求未修改，需本機或另行授權 runner 重跑 |
| 10. 不修改 commissions 模組、共用 migration 或既有 M12 提案；保留 ENG-COM-01 未決項 | `test_adjustment_preserves_eng_com_01_maker_checker_and_draft_flow`；`git diff --name-only origin/dev` | 通過：僅新增本卡 4 檔；`prepared_by == approved_by` 遭 `23514`、`approved_at = NULL` 遭 `23502`、`SERVICE_ACTOR_ID` 草稿配人工覆核成功 | `tests/modules/commissions` 回歸 36 passed，退出 0 | ENG-COM-01、`refund_id` 語意、`approved_at` 仍待 steward 核定 |

## 3. CI 選入狀態與可重現命令

核對 [.github/workflows/ci.yml](../../.github/workflows/ci.yml)（未修改）：

- **未選入（`tests/diagnostics/` 不在 CI 執行範圍）**：
  - `contracts-and-documentation` 僅逐目錄執行 `tests/modules/*/`、`mocks/test_server.py`、`tests/e2e/ux4_uat`、`qa`；不會執行 `tests/diagnostics/test_ux5_commission_persistence.py`。
  - `database-runtime-and-isolation` 僅執行 `python database/tools/verify_database.py --dsn-env LONGHAO_TEST_DATABASE_URL`，涵蓋正式 `database/migrations/`，不會套用 `database/proposals/M12/` 或 `database/proposals/ux-v5/bonus/`。
  - `scripts/validate_sql.py` 僅剖析 `database/migrations/*.sql`、`database/seeds/*.sql`、`database/tests/*.sql`，不包含 `database/proposals/`（本案補充 SQL 由測試內 `pglast.parse_sql` 驗證）。
  - `ux5-uat` 僅執行 `tests/e2e/ux5_uat`、admin 與 `tests/modules/*/ux5-*.test.mjs`。
- **會覆蓋本案的 CI 檢查**：`scripts/validate_docs.py`、`scripts/check_public_repository.py`、`git show --format= --check HEAD`。
- **可重現命令**（以 repo `.venv/bin/python` 執行，內含 `pgserver 0.1.4`、`psycopg 3.3.9`、`pglast 8.9`）：

```sh
PY=.venv/bin/python
# 1. 目標 PostgreSQL 16 實測（本機實跑：10 passed, 0 failed, 0 skipped, 9.05s, exit 0）
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src "$PY" -m pytest -v -p no:cacheprovider tests/diagnostics/test_ux5_commission_persistence.py

# 2. M12 既有模組回歸（本機實跑：36 passed, 0 failed, 3.73s, exit 0）
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider tests/modules/commissions

# 3. 文件連結、SQL 語法與公開庫檢查（本機均 exit 0）
"$PY" scripts/validate_docs.py
"$PY" scripts/validate_sql.py
"$PY" scripts/check_public_repository.py
```

## 4. 推送能力確認與接續說明

- 開工時以非互動方式測試普通推送：`GIT_TERMINAL_PROMPT=0 git push --dry-run origin HEAD:refs/heads/antigravity2/ux5-bonus-dev-6`，退出碼 `128`，錯誤訊息：`fatal: could not read Username for 'https://github.com': terminal prompts disabled`。
- `gh auth status` 亦顯示未登入 GitHub host（`You are not logged into any GitHub hosts.`）。
- 依任務指示不要求他人憑證；本卡完成本機提交後，分支名 `antigravity2/ux5-bonus-dev-6`、最終完整 commit SHA 與推送錯誤將記錄於 `ai-status.json` 的 `UX5-BONUS-DEV-6` 狀態紀錄，交由 Supervisor 安排具推送權限的執行者推送並開啟 PR，再交 `Claude2` 獨審與同版 CI。
- 尚未涵蓋項目：`commissions/postgres_repository.py` 實作與正式接線（待 `UX5-ATTRIBUTION` 協調後另行續派）、`UX5-BONUS` 母卡 S15.4／S15.5 差異表與畫面證據、真實外部金流／薪酬／M10／M11／M14 整合、hosted CI 同版結果。

## 5. 接續紀錄（Claude，2026-12-23）

- **接續來源**：原作者 Antigravity2 的提交 `a3dd685f7ed3d8fc15e59753e5a19dccb1825e86` 原樣保留於分支 `claude/ux5-bonus-dev-6`。接續時本機 `antigravity2/ux5-bonus-dev-6` 仍指向該 SHA，原作者程序已退出，原工作樹已自 `git worktree list` 移除。第 4 節為原作者當時的推送紀錄。
- **同步 dev**：以一般合併納入 `origin/dev` = `fb86910af55b843ac3507e2c6fe2b0bcbe64eff4`，合併提交為 `bf799effcbb9bfd713bf9fbb48cf0c58d786a5fb`，無衝突；新增的 3 個提交（#430、#431、#433）沒有同範圍交付，也未變更 `ci.yml`、正式 migration 或 M12 提案。
- **於 `bf799eff` 重跑**（Python 3.12.3、pytest 9.2.0）：

| 檢查 | 結果 |
| --- | --- |
| `tests/diagnostics/test_ux5_commission_persistence.py` | 10 passed / 0 failed / 0 skipped，退出 0 |
| `tests/modules/commissions` | 36 passed / 0 failed / 0 skipped，退出 0 |
| `scripts/validate_docs.py`、`validate_sql.py`、`validate_contracts.py`、`check_public_repository.py` | 均退出 0；`validate_sql.py` 不涵蓋 `database/proposals/` |
| 逐筆提交 `git show --format= --check` 與 `git diff --check origin/dev...HEAD` | 均退出 0 |

- **回執 trigger 與現行流程核對**：`acknowledge_commission_payout_batch` 只在批次為 `approved` 時寫入 `accepted`，寫入後批次即轉為 `paid` 或 `reversed`，故 `guard_payout_line_terms()` 的不可翻轉規則不阻擋既有合法路徑。此項為讀碼核對，尚無 PostgreSQL repository 可實跑。
- **CI**：仍未選入本檔 10 個案例（見第 3 節）；hosted CI 綠燈不代表這些案例已在 CI 執行。
- 本卡交付不代表 `UX5-BONUS` 驗收通過。
