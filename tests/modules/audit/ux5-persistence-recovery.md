# UX5-AUDIT-DEV-15 稽核交易與程序恢復

本卡接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W01 鎖樣、W02 底稿、W03 缺失、W04 原件存取，依 PR #323 交接 `260042368d5d516d5e514089d90e923645e75b72`。W05 畫面、全鏈來源、匯出保全及整合驗收仍在母卡。本卡未改母卡候選、共用儲存、subscriptions、外部系統或正式 migration。

分支 `codex2/ux5-audit-dev-15`。開工 fetch 後 HEAD 與 origin/dev 同為 `a9f945c2d7dd306fbdc261352c1fbd0aab16ba5e`，兩次 git merge-base --is-ancestor 均退出 0，含 `cfeb8845d10fe7d418db947666402e1915a4cf85` 與 `c591b7200addd907c79f5a0cf0e6de8d2a84df65`。原生 start 後 show 為 Codex2 in_progress，指定 Antigravity。執行中清單與工作樹僅本卡寫稽核。最新候選 SHA 以同卡 CANDIDATE_SHA 與 PR head 核對，review、CI checkout、merge SHA 各自留證。

## 反例與恢復邊界

在基線上加 [重現程式](test_ux5_persistence_recovery.py) 的提交 `a58e491aa4953441aff122d1e527d4544d3c99ee`，無產品改動。兩次獨立 interpreter 使用 FastAPI TestClient，未啟動網路服務。明確注入合成 M14 Source、POLICY 和驗證身分。第一個程序 HTTP 建立、核定、反序取兩樣、鎖樣、寫底稿和缺失成功，退出 0。計畫 f43adb41-d1f7-5ba9-929b-2ce533cb86e5 第 7 版，evidence_ready，封包 ba7afd672a3492891277d01db2e1bfb1792cb7997ae47d28624e48bcd2cb0230。第二程序 GET 同計畫得到 404 AUDIT_PLAN_NOT_FOUND，探針退出 0。以下命令限該反例提交。

```bash
export PYTHONPATH=.:apps/api/src
M=tests.modules.audit.test_ux5_persistence_recovery
python3 -m "$M" write > /tmp/ux5audit15.json
python3 -m "$M" read "$(jq -r .id /tmp/ux5audit15.json)"
```

## 逐項驗證位置

| 驗收 | 原始碼與案例 | 核對與未驗邊界 |
| --- | --- | --- |
| HTTP 同一持久化路徑 | [http.register、mutate](../../../apps/api/src/modules/audit/http.py)、[AuditConfig](../../../apps/api/src/modules/audit/repository.py)、[AuditService](../../../apps/api/src/modules/audit/service.py) | bootstrap 注入一個 PostgreSQL repository 與模組 CommandBus，9 POST、工作區與 3 個計畫 GET。test_absent_database_is_not_a_memory_host 要求讀寫均 503。舊 QA 維持合成平台。 |
| 原子提交 | [PostgresRepository.execute、Transaction.advance](../../../apps/api/src/modules/audit/postgres_repository.py) | test_postgres_restart_and_transactions 以收據 deferred trigger 令提交失敗，要求業務、收據、成功軌跡與事件仍為 7，無改善 record。 |
| 新程序讀回 | 同案 process(write/read)、Transaction.version | 讀取程序逐欄比對第 7 版投影，另驗 lock_version 5、selection_version 3、封包摘要與 2 筆 capture。 |
| 重播與版本競爭 | 同案 parallel、submit、close | 並行同鍵改善只有一次新增，異內容 409，異鍵同版複查 200/412，結案後重播仍取原改善投影。發報後四項均為 10。 |
| 權限與獨立複驗 | [evidence.require_source_access](../../../apps/api/src/modules/audit/evidence.py)、check_access、_review | 同案不同租戶無資料且讀寫 404，未指派者 404、責任人與主查不得複查、來源撤權後原件 404，指定複查可結案。 |
| 同 SHA 獨審與 CI | Antigravity、GitHub bus | 等候候選回執。不可用舊版通過補登本版。 |

[DEV-17](ux5-audit-migration.md) 後，正常 PG 案在授權 hosted runner 使用 PostgreSQL 16+、私有 Unix socket 及全新 initdb。cluster 只載入 [numbered_migrations](../../../database/tools/verify_database.py) 回傳的正式編號檔。測試建立非特權登入 audit_test，透過 longhao_m14 成員資格使用 [0007](../../../database/migrations/0007_audit.sql) 已授予的權限，無額外資料表授權。測試只替代外部物件、身分目錄、M14 來源及稽核鏈介面，未替代交易、抽樣、命令或資料庫。正式環境的部署、目錄、共用稽核鏈、保存政策與物件服務仍待 steward 依 [runtime-storage-contract](../../../database/proposals/ux-v5/audit/runtime-storage-contract.md) 接回。HTTP、事件 schema 與 UTC 期間未改。

## DEV-15 本機檢查

Python 使用 `PYTHONPATH=.:apps/api/src python3 -m pytest`。測試集合有重疊，不相加。

- 產品與測試版本 `0f0aece4dcbff59b124c34bf525e2e45729554ed`。下列焦點命令退出 0，13 通過、0 失敗、2 略過，含 PostgreSQL 單程序離線 DDL 與約束。多連線交易恢復及正常角色 RLS 須由 hosted runner 另驗，未計通過。Starlette 提示 TestClient 使用 httpx 的棄用警告。
- `node --test --test-concurrency=2 tests/modules/audit/*.test.mjs` 退出 0，189 通過、0 失敗、0 略過。未執行畫面或瀏覽器驗收。
- `python3 scripts/validate_docs.py` 初次在證據檔建立前因缺少本頁連結退出 1，補齊後通過。`python3 scripts/check_public_repository.py` 及 `git diff --check origin/dev` 通過。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short \
  tests/modules/audit/test_ux5_persistence_recovery.py \
  tests/modules/audit/test_ux5_population_schema.py \
  tests/modules/audit/test_ux5_idempotency_headers.py::test_every_plan_command_accepts_the_original_key_after_rejection \
  tests/modules/audit/test_ux5_population_lock.py::test_http_projection_and_retries_with_explicit_synthetic_source \
  qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned
```

## 完整回歸與交審

早期接線回歸為 223 通過、1 失敗、1 略過。未裝配 provider 時，GET /audit/workspace 先取用空的 audit.workspace，未執行身分及可用性檢查。早期未提交狀態無獨立 SHA。自 `8e615eb17567ba739bd69c4c32dea28621281c45` 起，http.register 的 workspace 先求值 actor(request, AUDITOR | OWNER)。`qa/test_ux_v4_audit.py::test_audit_without_synthetic_provider_is_unavailable` 在上述焦點及下列完整回歸均通過。

在 `4db1ea8423ca819775f0c45b4ec012ff39d00629` 執行，後續交審提交僅補本頁。兩個命令均退出 0。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs --tb=short tests/modules/audit qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py
node --test --test-concurrency=2 tests/modules/audit/*.test.mjs
```

- Python 225 通過、0 失敗、2 略過，861.63 秒。1 項 Starlette TestClient 棄用警告。離線 PostgreSQL 約束通過。
- Node 189 通過、0 失敗、0 略過。
- 略過的 test_postgres_restart_and_transactions 與 test_hosted_forced_rls 需要授權 runner 上的多連線 PostgreSQL。請在同候選 ci.yml 的 contracts-and-documentation 模組測試核對兩案確有執行。若 runner 缺 PostgreSQL 16+，略過時仍須保留恢復、原子回滾、併發與 RLS 驗收缺口。獨審及 CI 結果由本卡候選紀錄接回 UX5-AUDIT W01–W04。
