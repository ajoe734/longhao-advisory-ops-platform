# UX5-SUBSCRIPTION-DEV-5 申辦綁定與開通同步 PostgreSQL 儲存驗證證據

本報告記錄 [UX5-SUBSCRIPTION](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 之獨立開發子卡 `UX5-SUBSCRIPTION-DEV-5` 的交付內容、實跑命令、結果與剩餘邊界。本案**只驗證 PostgreSQL 儲存結構提案與約束行為**，不宣稱現行 `Subscriptions` 服務已能重啟復原，亦不代行母卡之外部驗收。

## 1. 交付範圍與版本

- **父卡／子卡**：`UX5-SUBSCRIPTION` → `UX5-SUBSCRIPTION-DEV-5`
- **分支與基準**：`antigravity2/ux5-subscription-dev-5`，base `origin/dev` = `04403a03e66f0245b3989ed0c706c8be9bfa3b4d`
- **唯一新增之 4 個檔案**（未修改 `apps/api/src/modules/subscriptions/`、`PRICING` 檔案、共用畫面、正式 migration 或契約產生檔）：
  - [subscription-persistence.sql](../../database/proposals/ux-v5/subscriptions/subscription-persistence.sql)（SHA-256：`74ee6ae7ebbb57089154a2e408cf9bb1a810109a31d2b77cab486b13a0ac283c`）
  - [subscription-persistence-contract.md](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md)（SHA-256：`dd58c4c5313b547efc97b0e306a5d8a2f5629091353b414e5d83d6337f9496fe`）
  - [test_ux5_subscription_persistence.py](test_ux5_subscription_persistence.py)（SHA-256：`85ccd0aff172277cd3f31cf4fd4a4cfb5e807dd738071e53684e79d0c03d9344`）
  - `tests/diagnostics/ux5-subscription-persistence.md`（本檔）
- **實測環境**：Linux、`Python 3.12.3`、`pytest 9.2.0`、`psycopg 3.3.9`、`pglast v8.9`、`pgserver 0.1.4` 隨附 `PostgreSQL 16.2`（私有 Unix socket 暫存叢集，無 TCP、無 Docker Compose、無產品伺服器、非特權使用者 `subscription_worker`）。

## 2. CI 覆蓋說明與實跑命令

> **注意**：既有 [ci.yml](../../.github/workflows/ci.yml) 不會自動執行 `tests/diagnostics/`。因此不可僅以 CI 綠燈代替本診斷實跑結果；下表列出同一候選的完整命令、退出碼、實跑數與略過數。

```bash
VENV_PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python

# 1. 拋棄式 PostgreSQL 16+ 全量實跑（零略過）
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 \
  "$VENV_PY" -m pytest -v -p no:cacheprovider --tb=short \
  tests/diagnostics/test_ux5_subscription_persistence.py

# 2. 既有訂閱與契約回歸
PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1 \
  "$VENV_PY" -m pytest -q -p no:cacheprovider --tb=short \
  qa/test_ux_v4_subscriptions.py tests/modules/contracts_entitlements/test_uat.py

# 3. 倉庫靜態與契約檢查
"$VENV_PY" scripts/validate_docs.py
"$VENV_PY" scripts/validate_contracts.py
"$VENV_PY" scripts/validate_sql.py
"$VENV_PY" scripts/check_public_repository.py
```

| 檢查項目 | 退出碼 | 實跑數（pass / fail / skip） | 備註 |
|---|---|---|---|
| `tests/diagnostics/test_ux5_subscription_persistence.py` | 0 | `7 passed / 0 failed / 0 skipped`（9.28s） | 套用正式 `0001..0010` + 本提案；另於獨立庫驗證 `0001..0010` + `pricing/quote-lifecycle.sql` + 本提案並存無衝突 |
| `qa/test_ux_v4_subscriptions.py` + `tests/modules/contracts_entitlements/test_uat.py` | 0 | `30 passed / 0 failed / 0 skipped`（32.41s） | 含既有 FastAPI/Starlette 棄用警告 2 則 |
| `scripts/validate_contracts.py` | 0 | `passed`（14 modules / 240 ops / 407 schemas / 64 events） | 契約靜態驗證 |
| `scripts/validate_sql.py` | 0 | `PASS`（14 files / 2819 top-level statements） | 既有正式 SQL 語法檢查 |
| `scripts/check_public_repository.py` | 0 | `PASS`（2126 files） | 公開倉庫敏感資訊與檔型檢查 |
| `scripts/validate_docs.py` | 0 | `PASS`（14 parallel modules / 240 API ops / 224 acceptance cases / 182 trace rows） | 全倉庫連結與追溯檢查通過 |
| `git diff --check` / `git show --format= --check HEAD` | 0 | `PASS` | 無空白／格式錯誤 |

## 3. §0.7 逐項驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
|---|---|---|---|---|
| 結構涵蓋 `records`、`requests`、`handoffs`、`sync` 四類狀態並逐欄對照現行程式 | [service.py](../../apps/api/src/modules/subscriptions/service.py) `Selection` (L55–70)、`__init__` (L107–110)、`create` (L183–228)、`progress` (L286–336)、`sync_active` (L370–395)；[subscription-persistence.sql](../../database/proposals/ux-v5/subscriptions/subscription-persistence.sql) 四表；[契約 §1](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md) | 不適用（新增提案）→ 4 表建立且與既有 `customer.application` / `core.idempotency_record` / `contract.*` 參照對齊，未複製第二份事實 | `test_sql_syntax_rls_grants_and_pricing_proposal_compatibility`、`test_four_states_roundtrip_across_reconnect_and_schema_guards`；退出碼 0；PG 16.2 / `7 passed, 0 skipped` | `Subscriptions` 服務本身仍使用記憶體字典，替換由 `UX5-SUBSCRIPTION` 接回 |
| 同一租戶的同一交接並行寫入時只綁定一筆申辦 | `contract.subscription_application` 部分唯一索引 `uq_subscription_application_handoff` + `contract.subscription_handoff` `PRIMARY KEY (tenant_id, handoff_id)` | 不適用 → 2 條獨立連線經 `Barrier(2)` 同時綁定相同 `(tenant_id, handoff_id)` 至不同 `application_id`：恰 1 筆成功提交、1 筆獲 `UniqueViolation (23505)` 回滾；第 3 條獨立連線查得僅 1 筆綁定 | `test_concurrent_same_tenant_handoff_binds_only_one_application`；退出碼 0；PG 16.2 / `pass` | 僅驗證資料庫並行約束；應用層重試與 UX 錯誤呈現待母卡整合 |
| 相同請求鍵與相同內容讀回原申辦而內容不同時遭拒 | `contract.subscription_request` PK/UNIQUE + `guard_subscription_request_insert()` 核對 `core.idempotency_record` | 不適用 → 重連後同鍵同 `request_sha256` 讀回原 `application_id`；同鍵異內容遭 `UniqueViolation` 拒絕；收據指紋不一致遭 `CheckViolation` 拒絕；同 actor 跨 customer 重用同鍵遭 `UniqueViolation` 拒絕；同交接異鍵可指向同 `application_id`；`UPDATE`/`DELETE` 遭拒（`42501`/`23514`） | `test_same_request_key_same_content_replays_different_content_rejected`；退出碼 0；PG 16.2 / `pass` | 幂等收據保留期限（TBD）待公司政策核定 |
| 結果未知的開通同步在重新連線後保留原鍵且不產生第二筆送出 | `contract.subscription_activation_sync`（`sync_idempotency_key` 唯一不可變、`submission_count IN (0,1)`、`guard_subscription_activation_sync_update()`、欄位級 `UPDATE` 授權） | 不適用 → 以 `SyntheticLegendFlow(mode="unknown")` 寫入 `unknown` 並送出 1 次後重連：讀回原鍵且 `submission_count=1`；重複 `INSERT` 獲 `23505`；修改鍵或 `submission_count` 遭 `42501`/`23514`；`lookup()` 僅遞增 `lookup_count`（`len(submissions)==1`）；補齊回執轉 `acknowledged` 後不可再修改；非生效契約／未啟用權益／回執不符皆遭拒 | `test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`；退出碼 0；PG 16.2 / `pass` | 使用合成 `SyntheticLegendFlow`；外部真實 LegendFlow 端點與契約測試屬母卡範圍 |
| 交易失敗時不留下部分綁定 | `contract.subscription_application` 對 `subscription_handoff` 之 `DEFERRABLE INITIALLY DEFERRED` FK + 單交易寫入 | 不適用 → 中途 `subscription_request` 指紋不符拋出 `CheckViolation` 時，`core.idempotency_record` / `subscription_application` / `subscription_handoff` 全數回滾為 0 列；`model_signal` 缺少交接列於 `COMMIT` 觸發 `ForeignKeyViolation (23503)` 且重連後 0 列 | `test_transaction_abort_and_deferred_fk_leave_zero_partial_bindings`；退出碼 0；PG 16.2 / `pass` | 跨外部服務呼叫（M01/M02/LegendFlow）之分散式交易界線待母卡整合 |
| 跨租戶讀寫遭資料庫拒絕 | 四表皆啟用 `ENABLE` + `FORCE ROW LEVEL SECURITY`（`tenant_id = core.current_tenant_id()`）；四支 `BEFORE INSERT` 觸發器前置核對 `NEW.tenant_id IS DISTINCT FROM core.current_tenant_id()` 以 `42501` 快速拒絕，避免探測跨租戶資源是否存在 | 不適用 → 初跑時未前置檢查導致跨租戶插入先觸發 `23503`（見 §4）；補齊後，在 `TENANT_B` 與未設 `app.tenant_id` 下：`SELECT` 全數 0 列、`UPDATE` 影響 0 列、宣稱 `TENANT_A` 之 `INSERT` 全數獲 `42501`；偽造 `TENANT_B` 配 `TENANT_A` 之 `application_id` 獲 `23503` | `test_cross_tenant_read_and_write_denied_by_rls`；退出碼 0；PG 16.2 / `pass` | 僅以非特權 `subscription_worker` 驗證；部署端須確保連線池不具 `SUPERUSER`/`BYPASSRLS` |
| 拋棄式 PostgreSQL 實跑案例零略過 | [test_ux5_subscription_persistence.py](test_ux5_subscription_persistence.py)（缺 PG16+ 或 root 身分直接 `pytest.fail`，不允許 skip） | 初跑 `3 failed, 4 passed`（1 筆未濾 `relkind='r'`、1 筆假 receipt UUID 先觸發 trigger、1 筆觸發器與 RLS 順序）→ 修正後 `7 passed, 0 failed, 0 skipped` | 上述 pytest 命令；退出碼 0；PG 16.2 | Hosted CI 不會執行 `tests/diagnostics/`，需併同本機證據審查 |
| 契約文件列明 `UX5-PRICING` 報價接受與申辦的交接欄位及後續寫入順序 | [subscription-persistence-contract.md §3](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md)、[quote-lifecycle.sql](../../database/proposals/ux-v5/pricing/quote-lifecycle.sql)、[quote-transactions.md](../../database/proposals/ux-v5/pricing/quote-transactions.md)、[quotes.py](../../apps/api/src/modules/pricing/quotes.py) | 不適用（新增契約）→ 逐欄列明 `AcceptedQuote`/`QuoteVersion`/`FixedTerms`/`VerifiedReview`/`VerifiedReceipt` 交接欄位、暫不宣告未合併表 FK 之原因、`contract.subscription_quote_handoff` 擴充建議與三階段寫入順序 | `scripts/validate_docs.py` 與人工核讀；並於 `sub_pricing_compat` 庫實證兩份 SQL 並存套用 | `subscription_quote_handoff` 與報價消費命令尚未實作，待 steward 編號後接回 |

## 4. 修正紀錄、推送檢查與後續接回

- **初跑發現與修正**（均在本卡 4 檔範圍內）：
  1. `test_sql_syntax_rls_grants_and_pricing_proposal_compatibility` 查詢 `pg_class` 補上 `c.relkind = 'r'`，排除索引物件。
  2. `test_same_request_key_same_content_replays_different_content_rejected` 跨客戶重用鍵測試改傳入既有合法 `receipt_1`，使測試真正穿過 trigger 並觸發 `UNIQUE (tenant_id, actor_id, idempotency_key)`（`23505`）。
  3. 針對 PostgreSQL `BEFORE INSERT` 觸發器先於 RLS `WITH CHECK` 執行之特性，於四支 `BEFORE INSERT` 觸發器開頭補上 `NEW.tenant_id IS DISTINCT FROM core.current_tenant_id()` → `RAISE ... ERRCODE = '42501'`，消除跨租戶錯誤碼探測差異並確保 Fail-Closed。
- **本檔寫入後最終驗證結果**：`validate_docs.py`（退出碼 0，14 modules / 240 API ops / 224 acceptance cases / 182 trace rows）、`check_public_repository.py`（退出碼 0，2126 files）、`git diff --check` / `git show --format= --check HEAD`（退出碼 0）及 `test_ux5_subscription_persistence.py`（退出碼 0，`7 passed / 0 failed / 0 skipped`，9.28s，`pgserver 0.1.4` / `PostgreSQL 16.2`）皆已全數通過。
- **環境推送能力檢查**：開工以 `GIT_TERMINAL_PROMPT=0 git push --dry-run origin HEAD:refs/heads/antigravity2/ux5-subscription-dev-5` 與 `gh auth status` 檢查，結果分別為 `fatal: could not read Username for 'https://github.com': terminal prompts disabled` 與 `You are not logged into any GitHub hosts.`。依任務規定保留本地提交並立即回報，不借用他人憑證。
- **接回方式與待辦**：待分支由具備憑證之流程推送並通過 Claude 獨審與同版 CI 合併後，由 [UX5-SUBSCRIPTION](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 依本契約與 `UX5-PRICING` 排定 `apps/api/src/modules/subscriptions/` 寫入順序，再實作 `PostgresSubscriptionRepository` 替換四個字典並補齊服務重啟復原測試。
