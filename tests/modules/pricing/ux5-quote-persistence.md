# UX5-PRICING-DEV-6 固定報價持久化與交易驗證

接回 [UX5-PRICING W04、W05](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 S13.3 報價版本與 UC-04 同版同意重查。[PR #347](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/347) 從 `codex/ux5-pricing-dev-6` 交至 `dev`。首輪起始基準 `476be57c5fba9fd23e0b05ad5089ed38ca6738f8`。程式及測試版 `aaf48801e57ab2f429febcd5289a23cce6d28078`，其後合併 origin/dev `8b1965e820192366c618eb5f68f71e8deee07ac9`（#344、#345），合併提交 `553184f5fd0155a3f6d6d06e96a55d10fdb2990f`，本卡實作未變。含紀錄的完整候選由本卡 handoff 的 `candidate_sha`、遠端 branch 和 PR head 對讀。同版 CI、Antigravity 獨審與合併各自留證。

基準已有 DEV-3（#234）、DEV-4（#237）、DEV-5（#271）。修改前以 `git diff --exit-code` 比 DEV-3 遠端 `4826158ded532ac83a8c24517afea4e320ac97bd` 的 commands.py、repository.py 及 DEV-5 遠端 `04adc4e8aa001b1cf8dca4fcb9ee4db405b4827c` 的 assessment.py 均無差異。原 pricing 177 例通過。搜尋 QuoteCommands、SQLiteQuoteRepository 及 pricing.repository 的 Python 呼叫端，正式組裝仍缺，現有 [HTTP router](../../../apps/api/src/modules/pricing/http.py) 由外部注入命令，SQLite 的組裝在 [DEV-3 測試](test_ux5_quote_commands.py)。基準缺 PG adapter 及可執行 DDL，無舊 PG 行為可比較。

## PR #347 第二輪退修｜已保留的同租戶鍵在舊快照查無收據

Antigravity 於 2026-12-20 23:22 UTC 退回 `8b0724811d5b6e9b1ec3d6ddf8eaf4b7cca4cf50`，generation `6074ef70c721490a803a653909ef3ec8`，Finding 1 對應驗收 3。[該版 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50690807051/job/156417428208) 的 pricing 200 過、0 略，未測下述交錯次序。分支基準 `fc17fafbc751ddc89afdda33d33844ee240643b6`。

[HTTP submit](../../../apps/api/src/modules/pricing/http.py) 以認證的 Principal 呼叫 [QuoteCommands.execute](../../../apps/api/src/modules/pricing/commands.py)。每次 apply 依序執行 `load`、`_scope`、`replay`，重播優先於版本拒絕。[PG adapter](../../../apps/api/src/modules/pricing/postgres_repository.py) 的 `_Transaction.replay` 在保留鍵影響零列、查不到同租戶命令時拋出內部 `_StaleSnapshot`。`PostgresQuoteRepository.write` 與 40001、40P01 共用三次嘗試上限。先回滾、關閉連線，再用新交易及原鍵重查歸屬與指紋。其他資料庫錯誤仍直接回 503。

[測試](test_ux5_quote_persistence.py) 的 `test_same_key_committed_after_load` 用正式 0001–0004 與報價提案，先為同租戶加入 4,096 筆合成鍵並 ANALYZE。B 在 load 後進入 scope，此時用另一連線執行 A 至提交才讓 B 繼續。A 在原角色與 RLS 下用相同 SQL 和參數對收據 UPDATE 執行 EXPLAIN，斷言有 Index Scan。兩條路徑都檢查授權參數、前次連線關閉、原結果和事件 ID 或精確錯誤碼，以及六表筆數。

| 情境 | 舊程式加新測試 | 修正後 |
|---|---|---|
| concurrent，無故障注入 | 四例均過，**未重現自然競爭回 503**。 | 同內容重播原結果，換 terms_ref、跨操作修訂均回 409 IDEMPOTENCY_PAYLOAD_CONFLICT，重試前撤權回 404 QUOTE_NOT_FOUND。四例各查兩次 scope。 |
| zero_rows，相同交錯，僅在 B 的首次交易用 BEFORE INSERT 觸發器略過保留鍵，B 仍實際查詢舊快照 | 四例均回 503 QUOTE_PERSISTENCE_UNAVAILABLE。重播失敗位置為舊版 replay 第 145 行。 | 四例均與 concurrent 的預期結果一致。沒有第二份報價異動、稽核或 outbox。 |
| `test_missing_reservation_retry_is_bounded`，每次略過保留鍵且無勝方 | 僅一次即 503，連線數斷言 1 ≠ 3。 | 三次各用新連線，最後 503，六表零寫入。 |
| `test_visible_invalid_receipt_fails_without_retry`，已可見且指紋相同，缺 completed_at 或 aggregate_id 不符 | 兩例均過。 | 維持一次即 503，無額外寫入。 |

[PostgreSQL 16 隔離層級說明](https://www.postgresql.org/docs/16/transaction-iso.html#XACT-READ-COMMITTED) 將不可見衝突直接略過的情形列於 Read Committed。[PG 16 執行器](https://github.com/postgres/postgres/blob/REL_16_STABLE/src/backend/executor/nodeModifyTable.c) 中 DO NOTHING 也會經 ExecCheckTIDVisible 檢查交易快照，對其他交易的不可見列可報序列化失敗。這次沒有採集自然競爭的 SQLSTATE。可確認的修復範圍是零列且查無收據的重試處理，觸發器只在隔離測試庫注入。

### 重現與修正證據

兩個 hosted run 的 dev 父版都是 `94902a37075efab31073bcced7b8c42e54d0339a`。Python 3.12.16、psycopg 3.3.9、一般 PostgreSQL 16+。以下沿用「命令與執行版」的 A–D 及 H。H 的 pricing 分組結果來自 contracts-and-documentation 的 Module test suites。

| PR head 與實際 checkout | H 結果 |
|---|---|
| [僅加測試](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50694464593/job/156428975156) `4ffc915cbd8e1eeb7c0f4b8cf4315f7d9185dcac`，checkout `cd279975cb4bcfd13472346536a75d14f15be9c3` | 退出 1，206 過、5 敗、0 略、2 警告。失敗均列於上表的注入情境。 |
| [修復檢查點](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50694642254/job/156429525522) `01aa20f1e1f43422dbe8151c9d7972f3e2fddfc1`，checkout `f5f13d0c4a309c6a6c68ea9ec7e54836db68f178` | 退出 0，**211 過、0 略**、2 警告。含一般 PG 32 例，涵蓋下列驗收 1–6 的原 21 例、自然競爭 4 例、零列注入 5 例及異常收據 2 例。三個 job 均成功。 |

- `git diff --stat cd279975 f5f13d0c` 只有 postgres_repository.py，兩版測試相同。兩次各以 `git diff --exit-code` 比對 PR head 與 checkout 的 pricing 程式、測試、核心 migration 和報價提案，均退出 0。
- 本機替身探測以 MagicMock 取代 psycopg.connect，兩次角色查詢各回真、load 查無報價、保留鍵零列、查無收據。呼叫正式 execute，斷言三次 scope 和三次關閉。4ffc915c 只嘗試一次，斷言退出 1。01aa20f1 三次後 503，退出 0。可重跑的資料庫故障案例見上表 test_missing_reservation_retry_is_bounded。
- 01aa20f1 的 A 為 2 過、32 略，B 為 179 過、32 略，C 為 5 過。D 的契約 240 操作、407 schema、64 事件，SQL 7 檔、文件 224 案、公開庫 1878 檔及 diff 檢查均退出 0。DEV-5 的 assessment.py 與 04adc4e8 相同。DEV-3 的 SQLite、命令契約、報價 DDL 與退修版相同。本輪只改 PG adapter、回歸測試與本紀錄。
- 本紀錄提交後，最終候選 SHA 和[同版 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/347/checks) 由 UX5-PRICING-DEV-6 的 handoff 記錄。用 `gh run list --commit "$CANDIDATE_SHA" --event pull_request` 核對 head，再由 `gh run view "$RUN_ID" --job "$JOB_ID" --log` 查 H 的 checkout 及 pricing 分組。獨審、合併與原卡外部驗收分開記錄。

## PR #347 首輪 CI 失敗與修復

退回依據為 [原候選 CI 的 pricing 分組](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50684771670/job/156398234925)。原候選 `3c12575ddc677873340b0b196b82d79b69f035bf`，實際 checkout `faa4c43176ef011197648c2ee4b6956840bcb36a`，H 退出 1，197 passed、2 failed、2 teardown errors。原分支正常合併該次 CI 的 dev 基準 `fc17fafbc751ddc89afdda33d33844ee240643b6`，提交 `c932ef1b2aa50a41e494179df826f26444e4751d` 與失敗 checkout 的 `git diff --exit-code` 退出 0。

| 觸發與舊版結果 | 定位及修正 | 修正版實跑與限制 |
|---|---|---|
| 同租戶、同人、同操作的兩條連線同時建報價。相同內容及不同報價 ID 兩例均有一方收到 503 `QUOTE_PERSISTENCE_UNAVAILABLE`。 | `_Transaction.replay` 保留鍵的 INSERT 只指定 `uq_pricing_command_key`，未涵蓋 [0001](../../../database/migrations/0001_domains.sql) 的 tenant、actor、operation、key 唯一約束。離線 PG 16.2 對原 INSERT 執行 EXPLAIN 確認只指定前者，舊 CI 未輸出底層 SQLSTATE。`89d17bb601b3120174f72318bffa59164213935f` 以 `ON CONFLICT DO NOTHING` 涵蓋兩者，保留租戶鍵查詢、指紋比對、查不到結果時拒絕與整筆交易重試。 | H 的 `test_same_key_concurrent_replay` 回原事件，`test_same_key_different_quote_conflicts` 拒絕異內容，各只留一套寫入。新增 `test_same_key_across_operations_conflicts` 讓修訂與另一份新建報價競爭，只撞報價索引，敗方 409，勝方可重播。三例均過。測試遇 5xx 直接報錯並列 SQLSTATE。 |
| 延遲觸發器使 COMMIT 失敗，普通故障與 40001 重試兩例在 DROP DATABASE 各殘留一條連線，出現 `ObjectInUse`。 | psycopg 3.3.9 的 `Connection.__exit__` 在正常離開時先 commit，拋錯即未執行後續 close。`57c5a9f9fe1bfe7bed3e6a03d992fd262a0c4b23` 的 `PostgresQuoteRepository._transaction` 以外層 `closing` 包住 `db.transaction()`，失敗後先關閉再重試或回報。 | H 的 `test_fault_rolls_back_every_step_and_commit` 九例與 `test_serialization_retry_rechecks_permission_and_is_bounded` 均過。合成鏈頭保留實際連線參照，檢查提交失敗後及每次重試前的 closed，原六表回滾、三次上限、撤權重查及正常 DROP 均保留。 |

[修復檢查點 H](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50688072809/job/156408672359) 的 head 為 `57c5a9f9fe1bfe7bed3e6a03d992fd262a0c4b23`，checkout 為 `6117f0d62fa1547fabfa3a9e69f05eea5fb672c6`，其 dev 父版為 `4b53c3bc116ac461697e3e91cfceb185825a53b9`。兩版的 pricing 程式、測試及 database 目錄比對無差異。Python 3.12.16、psycopg 3.3.9，pricing 退出 0，**200 passed、0 skipped**，含一般 PostgreSQL 16+ 的 21 例，兩則棄用警告。三個 job 均成功。此處保留修復檢查點的證據，交審版另依 PR head 核對。

## 首輪修復檢查點逐項驗證

下列 A 至 D 是本機命令。H 是既有 hosted workflow 的模組測試。一般 PostgreSQL 21 例在本機全部 **SKIP**，在修復檢查點 H 全部通過。新測試均在 [test_ux5_quote_persistence.py](test_ux5_quote_persistence.py)。替身僅用於上游原件、授權、平台稽核鏈頭及指定的連線失敗，不替代成功路徑中的 SQL、交易或領域判定。

| 驗收項及觸發情境 | 原始碼與修改 | 舊版與本機結果 | 修復檢查點 H 的一般 PostgreSQL 結果 |
|---|---|---|---|
| 1 命令、HTTP、歷史、預覽與申辦重查 | [commands.py](../../../apps/api/src/modules/pricing/commands.py) 的 execute、_read 只用 [repository.py](../../../apps/api/src/modules/pricing/repository.py) 的 QuoteRepository。寫入 callback 在每次交易重查 _scope，讀取維持政策判定的交易邊界。 | 原先直接依賴 SQLite 的私有交易。87b04d60 上 45 個命令案例通過。B 包含原 177 例，DEV-5 精度及版本案例均過。C 過。 | H 的 restart_history_replay_and_live_scope 重查歸屬與撤權，已授權可重播，撤權拒絕。 |
| 2 DDL、不可變歷史與原件綁定 | [quote-lifecycle.sql](../../../database/proposals/ux-v5/pricing/quote-lifecycle.sql) 與 [postgres_repository.py](../../../apps/api/src/modules/pricing/postgres_repository.py) 的 _advance。沿用 core.touch_version、reject_evidence_mutation、複合 FK、FORCE RLS。head 以延遲 FK 保證提交時有該版原件。 | 原有 [交易提案](../../../database/proposals/ux-v5/pricing/quote-transactions.md) 僅敘述 PG。A 真實 PG 16.2 單使用者套用 0001–0004、提案、合成 seed 成功。 | H 的 immutable_rows_and_bound_result、same_original_duplicate_and_contradiction 驗 UPDATE／DELETE 拒絕、同原件換鍵不增事件、矛盾回執均保留並阻止申辦。 |
| 3 跨租戶、同鍵重播及異內容 | _transaction 由 Principal 設交易內 tenant，拒絕高權連線，切 longhao_m02 並查 RLS 及無 audit SELECT。replay 先保留租戶鍵，指紋含 actor、操作、目標、預期版及引用。 | DEV-3 的 SQLite 隔離和衝突在 B 通過。A 缺注入拒絕，連線失敗讀寫均 503。 | H 的 rls_tenant_keys_and_evidence、same_key_concurrent_replay、same_key_different_quote_conflicts 及 immutable_rows_and_bound_result 驗兩租戶同 ID／鍵／證據、錯 tenant 寫入、跨角色、版本與內容 409。 |
| 4 併發、故障與提交 | write 用 SERIALIZABLE。先授權，再依鍵、報價、證據、稽核鏈順序處理。唯一索引仲裁首次綁定，原件不可變，同摘要允許追加矛盾。只在 40001／40P01 重跑完整 callback，原鍵最多三次。 | 原 SQLite 單寫入者案例 B 通過。無正常 PG 後端的本機結果。 | H 的 race 在兩條連線載入後同步，two_decisions_one_expected_version 只留一筆，另一方 412。first_binding_wins_across_quotes 另一方 409。fault_rolls_back_every_step_and_commit 的 9 個 trigger 分別覆蓋鍵保留、首建、CAS、綁定、歷史、稽核、事件、結果與延遲提交。逐次比對六表、原版本與原鍵重試。serialization_retry_rechecks_permission_and_is_bounded 驗提交失敗後撤權及上限。 |
| 5 重建與重播 | load 以共用 _restore 還原固定小數字串、UTC 時間和政策。save 原子寫入稽核、pending outbox 和原結果。 | B 的 SQLite 重建、查舊版與重播過。 | H 的 restart_history_replay_and_live_scope 重建 repository 和命令後，還原 v1–3 與 v4 修訂，清空上游回執後重播原結果和事件 ID，確認無額外 audit／outbox。audit_and_outbox_are_minimal_and_match_result 檢查遮罩、前雜湊、payload、順序、關聯 ID。 |
| 6 實測界線 | A 的 standalone 與 H 的 cluster 分開。 | A 僅一項 PG 離線實跑、一項注入失敗測試。D 是靜態檢查。 | H 缺 PG 16+ 時 hosted 測試失敗。本輪一般後端 21 例通過，未測正式平台鏈頭與外部服務。 |
| 自查 UUID 讀回不一致 | 95f57df2 的 _advance 直接寫 UUID，load 比對原字串。單使用者 PG 16.2 執行 `SELECT 'D138DACE-2034-5309-87BE-8283FB1684E8'::uuid::text` 得小寫，與原字串不相等。 | aaf48801 在首建前拒絕非標準 UUID，保留原摘要。舊版為型別探測及讀碼定位。 | H 的 noncanonical_reference_cannot_commit_an_unreadable_quote 需回 422、六表零寫入，修正引用後原鍵可用。 |

## 命令與執行版

在本工作樹根目錄，Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 0.1.4 隨附 PostgreSQL 16.2。A 是 B 的子集。pytest 有既有 Starlette TestClient 棄用警告。

```bash
export PYTHONPATH=.:apps/api/src
# A
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing/test_ux5_quote_persistence.py
# B
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing
# C
python3 -m pytest -q -rs --tb=short -p no:cacheprovider qa/test_ux_v4_subscriptions.py
# D
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

- 首輪程式版 A 退出 0，2 passed、20 skipped。B 退出 0，179 passed、20 skipped。C 退出 0，5 passed。D 全部退出 0，240 操作、407 schema、64 事件、SQL 語法 7 檔、文件 224 案、公開庫定向檢查 1870 檔。新提案以 A 的實際套用為準。
- `89d17bb6` 在 B 限定 `test_ux5_quote_commands.py`、`test_ux5_quote_persistence.py` 加 `-k 'same_key or idempotenc or replay'` 退出 0，9 passed、7 skipped、52 deselected。`57c5a9f9` 的 A 退出 0，2 passed、21 skipped。B 退出 0，179 passed、21 skipped。C 退出 0，5 passed。D 全部退出 0，公開庫定向檢查 1878 檔。DEV-5 的 assessment.py 與上述原版相同，DEV-3 的 SQLite 交易及既有命令、HTTP、版本、精度回歸保留。
- H 由 [ci.yml](../../../.github/workflows/ci.yml) 的 contracts-and-documentation → Module test suites 執行 `python -m pytest -q -p no:cacheprovider tests/modules/pricing/`。一般後端限定 hosted 的私有 Unix socket，無 TCP、無現役 DSN。每例複製已套用正式基線與提案的暫存資料庫，僅 fixture owner 準備資料、注入故障及觀察。執行命令用 NOSUPERUSER NOBYPASSRLS 登入。database-runtime-and-isolation 另驗共用基線，不能代替 H。本 VM 依協作規範 §0.7 僅跑離線單使用者，未啟動一般後端、產品服務、瀏覽器或 Compose。

## 接線、相容與回復

- M02 組裝處注入 `QuoteCommands(PostgresQuoteRepository(dsn, audit_chain=chain), authority)`，再交既有 create_quote_router。SQLite 僅供既有合成測試，兩者擇一，無回退、雙讀或雙寫。部署須提供 psycopg、M02 最小權限登入、QuoteAuthority 即時讀取和受控交易內 AuditChain.lock_prior_hash。平台須在同連線序列化租戶鏈頭，遇過時快照中止並重試，確認空鏈才能回 None。SyntheticChain 只提供測試鎖與指定前雜湊，無正式鏈頭服務或稽核讀權。缺介面時不得啟用。提交結果未知僅以原鍵查重試。
- 資料 steward 先查四操作名稱及租戶鍵重複，核定保留期前 expires_at 使用 infinity。提案在核心 0004 之後單次整筆套用，不改歷史 migration。三張新表無舊資料回填，新增 FK、歷史查詢與首次綁定索引。core.idempotency_record 上的部分唯一索引建置會影響寫入，部署前量測鎖時間、WAL 與容量。失敗回滾交易。已使用時停寫停消費、保留歷史與鍵、按版本和事件對帳，未演練正式回復。
- API、RBAC、SDK、事件登錄與產生器未改。pricing.quote_changed 只存待送，仍需 steward 核定。UC-04 消耗前重查當前授權、條件版和同意，未建立申辦、契約、權益或付款。未改原 UX5-PRICING 卡、候選、ProgressPanel、subscriptions/service.py、三份草稿或外部專案。本增量無畫面改動，UC-13、Windows、公司政策、LegendFlow 與外部驗收均保留，待 Antigravity 同版獨審、CI 與合併。
