# UX5-SUBSCRIPTION-DEV-5 申辦綁定與開通同步 PostgreSQL 儲存驗證證據

> **現行版本請看 [§6](#6-查詢排程升級補登與重送)**（母卡 `UX5-SUBSCRIPTION`，2026-12-25）。§1 至 §5 是 DEV-5 當時（#431）的紀錄，摘要、案例數與四表敘述都以當時版本為準。

本報告記錄 [UX5-SUBSCRIPTION](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 之獨立開發子卡 `UX5-SUBSCRIPTION-DEV-5` 的交付內容、實跑命令、結果與剩餘邊界。本案**只驗證 PostgreSQL 儲存結構提案與約束行為**，不宣稱現行 `Subscriptions` 服務已能重啟復原，亦不代行母卡之外部驗收。

## 1. 交付範圍與版本

- **父卡／子卡**：`UX5-SUBSCRIPTION` → `UX5-SUBSCRIPTION-DEV-5`
- **分支與基準**：`claude/ux5-subscription-dev-5`，由前手 `antigravity2/ux5-subscription-dev-5` 的 `faaebb75da7cc783998586b4119edb16a8c5d1ff` 直接接續，保留 `29f1fdb9`、`faaebb75` 兩筆原提交與作者；base `origin/dev` = `04403a03e66f0245b3989ed0c706c8be9bfa3b4d`
- **唯一新增之 4 個檔案**（未修改 `apps/api/src/modules/subscriptions/`、`PRICING` 檔案、共用畫面、正式 migration 或契約產生檔）：
  - [subscription-persistence.sql](../../database/proposals/ux-v5/subscriptions/subscription-persistence.sql)（SHA-256：`3c284a83c4d64752ddf84d7172061a23db8b4e09f1d6655a0365351564e33b4e`）
  - [subscription-persistence-contract.md](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md)（SHA-256：`29291527b66fa6ba71a4fdf7392b1f70621c7977f7ca156ef91ee4af11c4fc03`）
  - [test_ux5_subscription_persistence.py](test_ux5_subscription_persistence.py)（SHA-256：`d30e3a24bd8eb23bf5e2d99b88f7075b24c901bd1bc91b9f5c2a704b901528e2`）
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
| `tests/diagnostics/test_ux5_subscription_persistence.py` | 0 | `12 passed / 0 failed / 0 skipped`（Claude 實跑，9.86s） | 套用正式 `0001..0010` + 本提案；另於獨立庫驗證 `0001..0010` + `pricing/quote-lifecycle.sql` + 本提案並存無衝突 |
| `qa/test_ux_v4_subscriptions.py` + `tests/modules/contracts_entitlements/test_uat.py` | 0 | `30 passed / 0 failed / 0 skipped`（Claude 實跑，32.29s） | 含既有 FastAPI/Starlette 棄用警告 2 則 |
| `scripts/validate_contracts.py` | 0 | `passed`（14 modules / 240 ops / 407 schemas / 64 events） | 契約靜態驗證 |
| `scripts/validate_sql.py` | 0 | `PASS`（14 files / 2819 top-level statements） | 既有正式 SQL 語法檢查 |
| `scripts/check_public_repository.py` | 0 | `PASS`（2126 files） | 公開倉庫敏感資訊與檔型檢查 |
| `scripts/validate_docs.py` | 0 | `PASS`（14 parallel modules / 240 API ops / 224 acceptance cases / 182 trace rows） | 全倉庫連結與追溯檢查通過 |
| `git diff --check` / `git show --format= --check HEAD` | 0 | `PASS` | 無空白／格式錯誤 |

## 3. §0.7 逐項驗收對照表

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
|---|---|---|---|---|
| 結構涵蓋 `records`、`requests`、`handoffs`、`sync` 四類狀態並逐欄對照現行程式 | [service.py](../../apps/api/src/modules/subscriptions/service.py) `Selection` (L55–70)、`__init__` (L107–110)、`create` (L183–228)、`progress` (L286–336)、`sync_active` (L370–395)；[subscription-persistence.sql](../../database/proposals/ux-v5/subscriptions/subscription-persistence.sql) 四表；[契約 §1](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md) | 不適用（新增提案）→ 4 表建立且與既有 `customer.application` / `core.idempotency_record` / `contract.*` 參照對齊，未複製第二份事實 | `test_sql_syntax_rls_grants_and_pricing_proposal_compatibility`、`test_four_states_roundtrip_across_reconnect_and_schema_guards`、`test_production_matching_handoff_persists_and_incomplete_rows_are_rejected`、`test_terms_digest_exposes_application_change_after_binding`；退出碼 0；PG 16.2 / `pass` | `Subscriptions` 服務本身仍使用記憶體字典，替換由 `UX5-SUBSCRIPTION` 接回 |
| 同一租戶的同一交接並行寫入時只綁定一筆申辦 | `contract.subscription_application` 部分唯一索引 `uq_subscription_application_handoff` + `contract.subscription_handoff` `PRIMARY KEY (tenant_id, handoff_id)` | 不適用 → 2 條獨立連線經 `Barrier(2)` 同時綁定相同 `(tenant_id, handoff_id)` 至不同 `application_id`：恰 1 筆成功提交、1 筆獲 `UniqueViolation (23505)` 回滾；第 3 條獨立連線查得僅 1 筆綁定 | `test_concurrent_same_tenant_handoff_binds_only_one_application`；退出碼 0；PG 16.2 / `pass` | 僅驗證資料庫並行約束；應用層重試與 UX 錯誤呈現待母卡整合 |
| 相同請求鍵與相同內容讀回原申辦而內容不同時遭拒 | `contract.subscription_request` PK/UNIQUE + `guard_subscription_request_insert()` 核對 `core.idempotency_record` | 不適用 → 重連後同鍵同 `request_sha256` 讀回原 `application_id`；同鍵異內容遭 `UniqueViolation` 拒絕；收據指紋不一致遭 `CheckViolation` 拒絕；同 actor 跨 customer 重用同鍵遭 `UniqueViolation` 拒絕，以完整鍵讀取則查無請求列；另一客戶以新鍵、新收據指向既有交接的申辦遭 `CheckViolation (23514)` 拒絕；同交接異鍵可指向同 `application_id`；`UPDATE`/`DELETE` 遭拒（`42501`/`23514`） | `test_same_request_key_same_content_replays_different_content_rejected`；退出碼 0；PG 16.2 / `pass` | 幂等收據保留期限（TBD）待公司政策核定 |
| 結果未知的開通同步在重新連線後保留原鍵且不產生第二筆送出 | `contract.subscription_activation_sync`（`sync_idempotency_key` 唯一不可變、`submission_count IN (0,1)`、`guard_subscription_activation_sync_update()`、欄位級 `UPDATE` 授權） | 不適用 → 以 `SyntheticLegendFlow(mode="unknown")` 寫入 `unknown` 並送出 1 次後重連：讀回原鍵且 `submission_count=1`；重複 `INSERT` 獲 `23505`；修改鍵或 `submission_count` 遭 `42501`/`23514`；`lookup()` 僅遞增 `lookup_count`（`len(submissions)==1`）；補齊回執轉 `acknowledged` 後不可再修改；非生效契約／未啟用權益／回執不符皆遭拒 | `test_unknown_activation_sync_preserves_key_across_reconnect_without_second_submission`、`test_two_workers_reserve_and_submit_activation_only_once`、`test_activation_sync_scope_and_receipt_must_match_the_binding`；退出碼 0；PG 16.2 / `pass` | 使用合成 `SyntheticLegendFlow`；外部真實 LegendFlow 端點與契約測試屬母卡範圍 |
| 交易失敗時不留下部分綁定 | `contract.subscription_application` 對 `subscription_handoff` 之 `DEFERRABLE INITIALLY DEFERRED` FK + 單交易寫入 | 不適用 → 中途 `subscription_request` 指紋不符拋出 `CheckViolation` 時，`core.idempotency_record` / `subscription_application` / `subscription_handoff` 全數回滾為 0 列；`model_signal` 缺少交接列於 `COMMIT` 觸發 `ForeignKeyViolation (23503)` 且重連後 0 列 | `test_transaction_abort_and_deferred_fk_leave_zero_partial_bindings`、`test_connection_lost_before_commit_leaves_no_binding_and_original_key_can_retry`（提交前終止後端連線，四表 0 列，原鍵可重試）；退出碼 0；PG 16.2 / `pass` | 跨外部服務呼叫（M01/M02/LegendFlow）之分散式交易界線待母卡整合 |
| 跨租戶讀寫遭資料庫拒絕 | 四表皆啟用 `ENABLE` + `FORCE ROW LEVEL SECURITY`（`tenant_id = core.current_tenant_id()`）；四支 `BEFORE INSERT` 觸發器前置核對 `NEW.tenant_id IS DISTINCT FROM core.current_tenant_id()` 以 `42501` 快速拒絕，避免探測跨租戶資源是否存在 | 不適用 → 初跑時未前置檢查導致跨租戶插入先觸發 `23503`（見 §4）；補齊後，在 `TENANT_B` 與未設 `app.tenant_id` 下：`SELECT` 全數 0 列、`UPDATE` 影響 0 列、宣稱 `TENANT_A` 之 `INSERT` 全數獲 `42501`；偽造 `TENANT_B` 配 `TENANT_A` 之 `application_id` 獲 `23503` | `test_cross_tenant_read_and_write_denied_by_rls`；退出碼 0；PG 16.2 / `pass` | 僅以非特權 `subscription_worker` 驗證；部署端須確保連線池不具 `SUPERUSER`/`BYPASSRLS` |
| 拋棄式 PostgreSQL 實跑案例零略過 | [test_ux5_subscription_persistence.py](test_ux5_subscription_persistence.py)（缺 PG16+ 或 root 身分直接 `pytest.fail`，不允許 skip） | 初跑 `3 failed, 4 passed`（1 筆未濾 `relkind='r'`、1 筆假 receipt UUID 先觸發 trigger、1 筆觸發器與 RLS 順序）→ 前手修正後 7 通過 → Claude 補正後 `12 passed, 0 failed, 0 skipped`（見 §5） | 上述 pytest 命令；退出碼 0；PG 16.2 | Hosted CI 不會執行 `tests/diagnostics/`，需併同本機證據審查 |
| 契約文件列明 `UX5-PRICING` 報價接受與申辦的交接欄位及後續寫入順序 | [subscription-persistence-contract.md §3](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md)、[quote-lifecycle.sql](../../database/proposals/ux-v5/pricing/quote-lifecycle.sql)、[quote-transactions.md](../../database/proposals/ux-v5/pricing/quote-transactions.md)、[quotes.py](../../apps/api/src/modules/pricing/quotes.py) | 不適用（新增契約）→ 逐欄列明 `AcceptedQuote`/`QuoteVersion`/`FixedTerms`/`VerifiedReview`/`VerifiedReceipt` 交接欄位、暫不宣告未合併表 FK 之原因、`contract.subscription_quote_handoff` 擴充建議與三階段寫入順序 | `scripts/validate_docs.py` 與人工核讀；並於 `sub_pricing_compat` 庫實證兩份 SQL 並存套用 | `subscription_quote_handoff` 與報價消費命令尚未實作，待 steward 編號後接回 |

## 4. 前手修正紀錄與後續接回

- **初跑發現與修正**（均在本卡 4 檔範圍內）：
  1. `test_sql_syntax_rls_grants_and_pricing_proposal_compatibility` 查詢 `pg_class` 補上 `c.relkind = 'r'`，排除索引物件。
  2. `test_same_request_key_same_content_replays_different_content_rejected` 跨客戶重用鍵測試改傳入既有合法 `receipt_1`，使測試真正穿過 trigger 並觸發 `UNIQUE (tenant_id, actor_id, idempotency_key)`（`23505`）。
  3. 針對 PostgreSQL `BEFORE INSERT` 觸發器先於 RLS `WITH CHECK` 執行之特性，於四支 `BEFORE INSERT` 觸發器開頭補上 `NEW.tenant_id IS DISTINCT FROM core.current_tenant_id()` → `RAISE ... ERRCODE = '42501'`，消除跨租戶錯誤碼探測差異並確保 Fail-Closed。
- **推送環境**：前手環境沒有 GitHub 憑證，只留下本地提交；接手後改由 Claude 以自己的既有權限推送。
- **接回方式與待辦**：待 Claude2 獨審與同版 CI 通過並合併後，由 [UX5-SUBSCRIPTION](../../project/ux-v5-workpackets/UX5-SUBSCRIPTION.md) 依本契約與 `UX5-PRICING` 排定 `apps/api/src/modules/subscriptions/` 寫入順序，再實作 `PostgresSubscriptionRepository` 替換四個字典並補齊服務重啟復原測試。

## 5. Claude 接手核對與補正

前手版本 `faaebb75` 的 7 個案例重跑為 7 通過、0 略過。逐條對照現行程式時另發現下列缺口，都在這 4 個檔案內補正。

| 觸發情境 | `faaebb75` 實際結果 | 補正與回歸案例 |
|---|---|---|
| 綁定正式匹配交接輸出。`Listing.listing_version` 是 `int`，SQL 卻只收字串，前手測試也用字串假資料 | 拒絕：`portfolio entry missing non-empty text field: listing_version`，所有 `model_signal` 都無法綁定 | 改收正整數；測試改由正式 `Handoff.to_subscription_input()` 產生資料。`test_production_matching_handoff_persists_and_incomplete_rows_are_rejected` |
| 組合缺少 `listing_version` 等欄位（缺鍵比較得 `NULL`，`IF` 不成立） | 寫入成功 | 改用 `IS DISTINCT FROM`；同上案例逐欄刪除 |
| 以空物件 `{}` 或缺鍵回執轉為 `acknowledged`（`CHECK` 得 `NULL` 即通過） | 寫入成功，且終態不可再更正 | `COALESCE(..., false)`；`test_activation_sync_scope_and_receipt_must_match_the_binding` |
| `receipt_received_at` 與回執 `received_at` 不同 | 寫入成功 | 新增回執觸發器；同上案例 |
| 兩項服務只送一項權益，或送出未選擇的組合 | 寫入成功，且送出內容不可再更正 | 插入觸發器核對權益筆數與組合範圍；同上案例 |
| 綁定後 `customer.application` 條件改變 | 結構沒有欄位可發現，`guard_terms` 的比對會恆為真 | 新增 `terms_sha256`；`test_terms_digest_exposes_application_change_after_binding` |

- **重現方式**：缺鍵、空回執、時間不符、部分權益及非所選組合，以 5 個臨時探針對 `faaebb75` 的 SQL 實跑，全部 `DID NOT RAISE CheckViolation`；補正後 5 個都遭拒。另把 `25df62d1` 的測試檔指向 `faaebb75` 的 SQL，結果 `11 failed, 1 passed`，其中 10 個失敗來自整數 `listing_version` 遭拒，1 個來自尚無 `terms_sha256` 欄位。
- **新增的兩個並行與中斷案例**：兩個 worker 同時保留送出權，只有一個送出；提交前終止資料庫連線，四表皆無殘留，且原鍵可重試。這兩項補足驗收證據，並非前手 SQL 的缺陷。
- **契約文件補充**：`sync` 與回執逐欄對照、M01 取回既有草稿時的分支、並行落敗者重讀、保留後未送出即中斷的處置、現行 port 的查詢鍵，以及報價交接漏列的欄位。
- **審查者注意**：CI 不執行本檔案例，Claude2 須在同一候選 SHA 以 §2 第 1 條命令獨立重跑，確認 12 通過、0 略過。

### 5.1 `25df62d1` 退修處理

審查來源：Claude2 對 `25df62d10bf5660f98ccf899a72492ff738b895b` 的退修。SQL 未修改，SHA-256 與該版相同。

| 觸發情境 | `25df62d1` 的契約敘述 | 修正與驗證 |
|---|---|---|
| 同 actor、同鍵、同條件，改以另一客戶執行 | §2.1 步驟 1 寫「摘要相同則直接讀回」。摘要不含 `customer_id`，依此實作會讀到他人申辦（Claude2 於 PG 16.2 實測） | 改以 `(tenant_id, actor_id, customer_id, idempotency_key)` 讀回；有收據但該客戶無請求列時回 `409 idempotency_conflict`，並註明比現行程式嚴格。案例確認另一客戶查得相同摘要的收據，但沒有請求列 |
| 帶入他人的 `handoff_id` | §2.1 步驟 2 只比對方案與前約，條件不同時回 `match_handoff_already_used`，透露交接已被使用 | 先比對 `subscription_handoff.customer_id`，不符即回 `409 match_handoff_unavailable`。資料庫最後防線另有案例，見下 |
| `longhao_m02` 直接查發票 | §1.4 稱 `0004_database_roles.sql` 已授予 `finance.invoice`、`finance.invoice_line` 唯讀，與實際不符 | 移出已授權清單，寫明 `matches_payment` 經 M14 repository 讀取；不新增授權。案例確認 `finance.payment` 可讀、兩張發票表不可讀 |

- **新增檢查**：都加在既有兩個案例內，總數仍為 12。授權檢查在 `test_sql_syntax_rls_grants_and_pricing_proposal_compatibility`，其餘在 `test_same_request_key_same_content_replays_different_content_rejected`。
- **跨客戶請求觸發器**：另一客戶以新鍵、新收據指向既有交接的申辦，得 `23514`，且收據一併回滾。把 SQL 臨時副本中的客戶核對改為 `IF false` 後，此案例以 `DID NOT RAISE CheckViolation` 失敗，證明它確實覆蓋該檢查。
- **未驗範圍**：兩個 `409` 回覆碼是契約對 repository 的要求，本卡沒有 repository 可跑；由母卡 `UX5-SUBSCRIPTION` 實作時以服務層案例驗證。
- **提交身分**：`25df62d1` 的 git 作者因共用設定顯示為 Claude2，實際由 Claude 提交，歷史不改寫；本次起以 Claude 身分提交。

## 6. 查詢排程、升級、補登與重送

DEV-5 合併後，`Subscriptions` 增加了查詢排程、升級、補登與人員重送，提案沒有跟上。本節補齊這些狀態。SQL 仍是提案，沒有修改正式 migration，服務也仍使用記憶體。

### 6.1 版本與檔案

- **分支**：`claude/ux5-subscription`。基準為合併 `origin/dev@a52606bf` 後的 `d9f058cf`。
- **環境**：Linux、Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、`pgserver` 隨附 PostgreSQL 16.2。私有 Unix socket 暫存叢集，無 TCP、無 Docker。
- **檔案 SHA-256**：

| 檔案 | SHA-256 |
|---|---|
| [subscription-persistence.sql](../../database/proposals/ux-v5/subscriptions/subscription-persistence.sql) | `6e3e406c6f7e3b178e6b1dc5db3b02279c24da753e815193e766c1ffbe141c50` |
| [subscription-persistence-contract.md](../../database/proposals/ux-v5/subscriptions/subscription-persistence-contract.md) | `e60205144f72907775a63ff935805229e78cc55cd43ea2658e01d1bcd13b270a` |
| [test_ux5_subscription_persistence.py](test_ux5_subscription_persistence.py) | `75830bfe393b7b3edd7eab259607437f3640d8a78afc08bbf6e815728cf490b3` |

### 6.2 命令與結果

**以下都是本機實跑，不是 CI 結果。** `ci.yml` 不執行 `tests/diagnostics/`，請 Claude2 在同一 SHA 獨立重跑第 1 條命令，確認 22 通過、0 失敗、0 略過。

```bash
VENV_PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 \
  "$VENV_PY" -m pytest -v -rs -p no:cacheprovider --tb=short \
  tests/diagnostics/test_ux5_subscription_persistence.py
```

| 步驟 | 退出碼 | 結果 |
|---|---:|---|
| 合併後、修改前，原 12 案 | 0 | 12 passed |
| 新測試配舊 SQL | 1 | 16 failed、6 passed。失敗原因是舊提案沒有新欄位與重送表 |
| 新測試配新 SQL | 0 | 22 passed、0 failed、0 skipped（39.80s） |
| `validate_docs.py`、`validate_contracts.py`、`validate_sql.py` | 0 | 通過 |

`test_sql_syntax_rls_grants_and_pricing_proposal_compatibility` 在另一個資料庫依序套用 `0001..0010`、`pricing/quote-lifecycle.sql` 與本提案，八張表並存，沒有名稱衝突。

### 6.3 逐項對照

| 要求 | 儲存方式 | 案例 |
|---|---|---|
| 重新連線後排程與升級狀態不變 | `next_check_at` 必填，只有到期查詢或重送可往後移；`escalation_required_at` 寫入後不可改 | `test_lookup_schedule_and_escalation_survive_reconnect_and_cannot_be_rewritten`：未到期查詢、到期升級、來源中斷各存一次，每次都以新連線讀回並與服務狀態逐欄相等 |
| 同一重送並行時只成立一筆 | 收據唯一鍵；同一份未執行證據唯一；插入時鎖住同步列 | `test_concurrent_resend_is_recorded_and_sent_once`（同鍵、異鍵同證據兩種）、`test_resend_waits_for_a_receipt_being_saved_and_is_then_refused` |
| 補登不可改寫 | `backfilled_at` 只能隨回執寫入，終態不可更新 | `test_backfilled_receipt_is_kept_apart_from_one_returned_by_the_submission`、`test_retry_that_finds_the_receipt_is_stored_as_backfill_without_resend_evidence` |
| 重送證據不可改寫 | 新表 `contract.subscription_activation_retry` 只能新增，每次重送一列 | `test_resend_history_survives_reconnect_and_cannot_be_rewritten`：一般角色與管理者的更新、刪除都遭拒，第二次重送後第一次證據仍在 |
| 沒有證據、契約或權益已失效時不得重送 | 插入觸發器核對 | `test_resend_requires_evidence_an_open_activation_and_services_in_force` |
| 跨租戶讀寫遭拒 | 新表啟用並強制 RLS | `test_cross_tenant_schedule_and_resend_access_is_denied`，以及既有跨租戶案例（已納入新表） |
| 交易中斷不留部分資料 | 單一交易；延遲觸發器拒絕沒有重排查詢的重送 | `test_interrupted_resend_leaves_no_partial_state_and_the_key_can_retry`：提交時遭拒與連線中斷兩種，收據、重送列、同步列都維持原狀，原鍵可重試 |

- **預期狀態的來源**：排程、補登與重送案例直接執行現行 `Subscriptions.sync_active()`、`_confirm()` 與 `retry_activation()`，再把結果存入資料庫比對。只固定了 M01/M02 的讀取（契約與有效權益）、稽核寫入與時鐘；LegendFlow 使用既有合成來源。
- **既有 12 案**：斷言沒有放寬。同步列的 `INSERT` 補上兩個必填時間；提案資料表數由 4 改 5，並存物件數由 7 改 8。
- **取代的舊約束**：`unknown` 必須已送出的 `CHECK` 已移除，因為先查到不符回執時從未送出；待查索引改依 `next_check_at` 排序。

### 6.4 變異測試

在臨時副本逐一移除 21 道新增防線，再執行新增案例。每一道移除後都至少有一個案例失敗。首輪有 6 道存活：其中「升級須同時更動下次查詢時間」與 `CHECK (escalation_required_at < next_check_at)` 重複，已刪除這項條件，只留 `CHECK`；其餘補上案例後都能攔下。

### 6.5 與前次差異表的不同

前次建議把 `retried_at`、`not_executed_ref` 加在同步列上。現行服務允許多次重送，加在同步列會覆蓋前一次證據，因此改為每次一列的重送表，同時作為防重紀錄。對外的 `retried_at` 取最近一筆 `resent`。

### 6.6 未驗與待定

- 服務尚未接上資料庫，本節不證明服務重啟後可復原。
- 資料庫無法分辨「已送出、事後查回」卻漏填 `backfilled_at` 的情形，由 repository 負責。
- 同一申辦的每份未執行證據須有不同編號，正式 LegendFlow 是否提供仍待外部契約確認（TBD）。
- 查詢間隔、升級處理期限、收據與證據保存期限均為 TBD。
- 原案改版與重簽（G4）已於第 7 節處理。

## 7. 原案改版

公司退回後，會員可在同一申辦改選方案或模型。`customer.application` 只保留目前條件，因此新增 `contract.subscription_revision` 保存每次改版，並以檢視 `contract.subscription_terms` 讀取所有版本。第 6 節的檔案雜湊屬當時版本，本節為目前版本。

| 檔案 | SHA-256 |
|---|---|
| `subscription-persistence.sql` | `68ec7dd2043f07de7b6857a4952cc589447a1af2f2eca5fdbde2e13dcb3d203d` |
| `subscription-persistence-contract.md` | `a3199762c35bbed0d00a5de62d675cf06e0a3a41fa2aa41edfadc81aa4b44e7b` |
| `test_ux5_subscription_persistence.py` | `61328d529b00e5ab8656b3f78ecd7afc15819813b4e3a152b2a49fc45b64a3bf` |

命令與 6.2 相同。本機 PostgreSQL 16.2 實跑：退出碼 0，23 passed、0 failed、0 skipped。**這不是 CI 結果**，`ci.yml` 不執行本檔，請 Claude2 在同一 SHA 重跑。

新增案例 `test_revised_terms_keep_every_version_and_only_the_latest_is_sent` 驗證：

- 重新連線後讀回兩版條件、兩份交接，以及第一版當時的服務內容。
- 已重新簽署、版本跳號、前版內容不符、模型數與服務數不符、缺少交接，以及跨租戶寫入都遭拒。
- 改版列不可更新或刪除，一般角色與管理者都一樣。
- 開通同步只接受目前版本的模型，送前一版遭拒。

既有案例只更動資料表數量（5 改 6、並存 8 改 9）。同一申辦可有多份交接，因此移除交接表以申辦唯一的限制；同一交接仍只屬於一件申辦。

## 8. 每期開通事件與恢復隔離

Claude2 對 [PR #592](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/592) 的 R1 退修指出，一件申辦只有一列同步狀態，首期的不可變回執會阻止續期記錄新事件。上一版 `f8351572fbb2d40ab29b1da894830aae6611d1ee` 的 HTTP 重現及新版分欄行為見[原驗收文件 §9](../modules/ux5_subscription/ux5-subflow-behavior.md#9-pr-592-退修與新候選核對)。

| 位置 | 修正及回歸 |
| --- | --- |
| `contract.subscription_activation_sync` | 申辦加外送鍵辨識同步列，同一申辦的完整權益集合仍唯一，拒絕重排、大小寫變體、重複或過期權益。回執及首次送出時間仍不可改。 |
| `contract.subscription_activation_retry` | 外鍵與鎖定、補登、查詢排程的觸發器都指向同一期的外送鍵。舊期已確認不會阻塞新期，舊期重送也不能替代新期的證據。 |
| `test_period_receipts_and_retries_are_isolated_across_reconnect` | 在正式表建立接續的兩期服務，執行 `Subscriptions.sync_active`、`retry_activation`。重新連線讀回兩列，核對新權益與重送證據只屬新一期，舊期回執逐欄不變。 |
| `test_sql_syntax_rls_grants_and_pricing_proposal_compatibility` 與既有案例 | 保留先前的隔離、併發、回滾、版本與報價提案並存測試。 |

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/diagnostics/test_ux5_subscription_persistence.py --tb=short
```

首次 `cf2ba1e9b01ed40af0efd82f00ebf0947d3739de` 退出碼 1，23 passed、1 failed。診斷輔助函式 `_store` 讀取直接回執時假定必有 `backfilled_at`。改為依合約讀取可省略值，`d0142fe7` 的檔案內容重跑 24 passed。產品版 `e26a5a035237349b7d982ab6f3b91984a459cc59` 再跑退出碼 0，24 passed、0 skipped。

| 檔案 | SHA-256 |
| --- | --- |
| `subscription-persistence.sql` | `77b02a41d2a10ec6c747b82927cec1935ada75e449617c8b002e8b635af932b6` |
| `subscription-persistence-contract.md` | `f7c5a05423b453279839c49081f4bab1c776158f5895cb92306625abc35f6e88` |
| `test_ux5_subscription_persistence.py` | `aeb011d35cbfcc973bd443dde33c298afc4f6b2b0afbc373516d2dc1f6ebd147` |

此為一次性 Unix socket PostgreSQL 16 診斷，使用正式 migration 加本案 SQL 提案。合成來源與 M02 權益讀取的替身範圍同 §6.3。服務尚未接上 PostgreSQL repository，診斷不涵蓋正式服務重啟與外部網站驗收。這份診斷未納入既有 CI，請 reviewer 在候選 SHA 另跑上述命令。
