# UX5-DECISION-DEV-5 驗證與接回紀錄

本卡只交付 UC-05 的 PostgreSQL 儲存、可信宿主裝配及驗證。[UX5-DECISION 工作包](../../../project/ux-v5-workpackets/UX5-DECISION.md) 的 S05.1 收件、S05.2 來源衝突與同案恢復可沿原路由接回。原卡的 `operational_acceptance_sha`、`ux_v5_acceptance_report` 與外部驗收全部保留。

## 版本與核對

| 節點 | 完整版本與範圍 |
| --- | --- |
| 已整合前四份成果 | #130 來源衝突與失效 `b1a94b154fa67aa2bdc74ad70acda5262a18c45b`、#262 共用研究 `c44a74a8701ef60a3271608b1cba25d7db6c3bfe`、[#340 一致快照](ux5-snapshot-consistency.md) `cd6fea21680abf318520b35476a6aa12de33be08`、[#385 命令防重](ux5-command-slot-reentry.md) `593d15abe76e1d1dad681184af57789ed136bd7f`。逐一以 `git merge-base --is-ancestor` 核對。 |
| 原實作與交接 | Claude2 原提交 `ff48432ec5f98de4b5e46520818ff877ec0b3734` 合入 `44e2f7212a1e37fa69c30656f146ee640ffcc0c9` 後為 `fe7b5280645bcea231f1cb59f6e312f1bd7e21df`。Codex 工作樹從該 dev 起點快轉至交接提交，核對七檔並普通推送原分支 `claude2/ux5-decision-dev-5`，遠端與交接 SHA 相同。無既有審查退修。 |
| 回歸重現 | `b2475badf3ec1b7acba3ce91bceb51992eaf5ea5` 僅加案例，產品碼仍是交接版。下表五項為接手後自測發現。 |
| 修正與加測 | `084c1a7f3963dbe9c9a480c82b8d1171c02fdf84` 快照、逐次核權與宿主，`38b63e71954769673752dd8eb3dad51d8d99ed4b` 私有回應與斷線 fixture，`b9d916cc9e645bf1019be1769bff72291421c3b3` 跨程序、提交故障、RLS，`528ddc081b4933bf3a4b04a87b55314f2d59b80e` 會員解除隔離與首次並行收件。 |
| 測試基線與交審 | `codex/ux5-decision-dev-5` 合入 `origin/dev@f1c3309c121a8160853d391460c9de262ace6016` 後為 `aa88087be8d9c5ab13092791d9226932b541637a`。#399 只改 payables。最後一筆只更新本文件，候選完整 SHA 由 PR head、`git rev-parse HEAD` 與 handoff 共同核對。Codex 交 Antigravity 獨審。 |

## 逐項重現與驗收

H 為 [test_ux5_persistent_composition.py](test_ux5_persistent_composition.py)，P 為 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)。實作為 [composition.py](../../../apps/api/src/modules/decision/composition.py) 和 [postgres_repository.py](../../../apps/api/src/modules/decision/postgres_repository.py)。[SQL](../../../database/proposals/ux-v5/decision/persistence.sql) 與[接線契約](../../../database/proposals/ux-v5/decision/persistence-contract.md) 列出角色、保留期間、欄位及正式接回條件。

| 情境 | 正式呼叫與測試 | 舊版觀察 → 本次結果及限制 |
| --- | --- | --- |
| 未宣告驗簽信任、混入合成來源 | H `test_host_rejects_undeclared_webhook_trust`、`test_host_rejects_synthetic_source_authority`，`DecisionHost._validate` | 舊版兩項都未拒絕。修後在建構 inbox 前拒絕。另測 SQLite、記憶體、異租戶、合成會員 lookup、缺失研究協作者。宣告由受控啟動端負責，未驗真實供應商。 |
| 既有 HTTP 入口、權限與斷線 | H `test_mounted_host_serves_real_http_backed_by_postgres`、`test_unauthenticated_webhook_is_rejected_without_mutating_anything`，`DecisionHost.router → create_router → DecisionInbox` | TestClient 收件 202、清單及詳情 200，分析師 take 由 ETag 1 至 2，原鍵重播回原結果。異租戶查詢與重播 404，簽章不符 401。掛載後禁止該測試庫新連線，清單與重播均 503，復原後仍為 2，未建立指定 SQLite 檔。第一次注入由目標庫自身執行遭 PostgreSQL 拒絕，已改用 template1 管理連線重跑通過。 |
| 多表快照不一致 | P `test_snapshot_does_not_mix_commits_between_tables`，`_connection`、`_load` | 在真實案件 SELECT 後以另一 repository 提交 take。舊版同次讀到版本／收據數／outbox 數 (1,1,2)。改用 REPEATABLE READ 後讀到 (1,0,1)，下一次 (2,1,2)。掛鉤只安排時序，SQL 全部執行。 |
| 共用收據暴露完整研究 | P `test_core_receipt_keeps_research_private_and_replays_the_original_version`，`_write`、`_load` | 舊版 `core.idempotency_record.redacted_response` 含事件、時間軸等完整欄位。修後只含案件 ID、版號，原回應存 `research.decision_action_response`。案件到第 3 版後新連線仍重播第 2 版。 |
| 跨程序恢復、衝突及隔離 | P `test_sqlite_recovery_requires_the_same_local_file`、`test_cross_process_read_preserves_case_version_conflict_and_quarantine`、`test_member_binding_recovery_resolves_only_the_original_quarantine`、`test_source_withdrawal_keeps_prior_block_and_original_event` | 兩程序使用不同 SQLite 檔無法互讀，重開原檔有資料。原 PG 案例重用同一 worker 且只查衝突。現以三個不同 spawn PID 收件、送異版、冷讀。保留第 2 版、兩份原文、查核理由與另一筆缺會員綁定的隔離紀錄。另驗補回只更新解除時間，查詢未知後來源撤銷保留歷史與終態。 |
| 交易提交失敗 | P `test_transaction_fault_rolls_back_at_commit_and_allows_same_key_retry`，`atomic` | 舊案例在首表唯一鍵即失敗，未執行後段寫入。現由真實 outbox 的延遲 trigger 在 COMMIT 拒絕，以不回滾的 sequence 驗證兩次都到達。管理連線依序查案件、共用收據、私有回應、audit、outbox。收件故障全 0，重試 (1,1,0,1,1)，操作故障維持此值，原鍵重試及重播 (1,2,1,2,2)。未進行實體災難復原。 |
| 同鍵、異內容、版本競爭 | P 四個 `test_concurrent_*`，`atomic → DecisionInbox.ingest / act` | 兩連線以 Barrier 同步。首次收件一筆 accepted、一筆 duplicate，僅一組資料。操作一次成功一次重播，異內容一方 `DECISION_IDEMPOTENCY_CONFLICT`，異鍵同版一方 `DECISION_VERSION_STALE`。核對實際收據、稽核及事件數。未進行容量壓測。 |
| 既有連線配置失權、非特權 RLS | P `test_revoked_privilege_is_rejected_without_fallback`、`test_revoked_membership_fails_closed_on_live_repository`、`test_nonprivileged_role_sees_only_its_tenant_and_rejects_foreign_write`、`test_wrong_module_and_privileged_logins_are_rejected` | 舊版只在建構時檢查 INSERT，撤權後已建 repository 仍能讀取。現逐次核權，撤銷表權或角色即拒絕，復權後可用。兩租戶同事件及同鍵獨立成案，非特權角色不帶 tenant 篩選只見本戶，跨租戶更新遭拒。錯誤角色、管理登入及錯誤 DSN 拒絕啟動。 |
| 同候選獨審、CI 與 merge | [ci.yml](../../../.github/workflows/ci.yml) 和原 candidate lifecycle | 待 Antigravity 與 GitHub bus 記錄同一 PR head。contracts-and-documentation 逐個 `tests/modules/*/` 執行，須另查 Decision pass／skip。database-runtime-and-isolation 驗正式 migration，未套本提案。ux5-uat 不代表母卡 Windows 驗收。 |

## 可重跑命令與結果

工作樹根目錄，Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pglast 8.9、FastAPI 0.165.0。以下 `py` 指向本次使用的 Python。PG 測試使用 pgserver 0.1.4 的 PostgreSQL 16.2 暫存 Unix socket，依序套用正式 migrations 0001–0005 和本提案，合成租戶及 actor 由 fixture 新增。未讀取外部 DSN。缺 pgserver 且無可使用的 PostgreSQL 16+ binaries 時，測試明示 skip。

```bash
export PYTHONPATH="$HOME/.local/lib/python3.12/site-packages:.:apps/api/src"
py=/tmp/v/bin/python3
H=tests/modules/decision/test_ux5_persistent_composition.py
P=tests/modules/decision/test_ux5_postgres_recovery.py
"$py" -m pytest -q -ra --tb=short "$H" "$P"
"$py" -m pytest -q --tb=short "$P" -k 'snapshot_does or revoked_privilege or core_receipt'
"$py" -m pytest -q --tb=short "$H" -k test_host_rejects
"$py" -m pytest -q -ra --tb=short tests/modules/decision --ignore="$H" --ignore="$P" qa/test_ux_v4_decision.py tests/e2e/ux4_uat/test_decision_receipts.py tests/modules/pantheon_intake/test_uat.py
"$py" -m pytest -q --tb=short -ra qa/test_platform_runtime.py qa/test_cross_module_runtime.py qa/test_ui_registry.py mocks/test_server.py qa/test_ux_v5_foundation.py::test_decision_and_pool_workbench_read_boundaries
```

| 版本與命令 | 通過 | 失敗 | 略過 | 退出碼與備註 |
| --- | ---: | ---: | ---: | --- |
| 交接版 H + P | 14 | 0 | 0 | 0，原 H 4、P 10。舊文件聲稱跨程序、隔離與全回滾的證據不足，以上表更新為準。 |
| 交接版加回歸重現，P、H 的兩個 `-k` 命令 | 0 | 3 + 2 | 0 | 均 1，重現結果對應上表五個問題。修正版包含於合併後兩檔重跑。 |
| 交接後啟動，排除 H、P 的既有回歸 | 119 | 0 | 0 | 0，586.51 秒。執行期間新增本卡修改，未改動這批既有測試及其 Decision 路徑。 |
| 合入 #399 後 H + P | 24 | 0 | 0 | 0，81.33 秒。真實 PG fixture 23 項（H 6、P 17，含 2 項錯誤 DSN），PG 略過 0。另有 SQLite 對照 1 項。 |
| 合入 #399 後 platform／跨模組／UI registry／mocks／foundation | 31 | 0 | 0 | 0，43.32 秒。FastAPI TestClient 有一則 httpx 棄用警告。 |

`b9d916cc9e645bf1019be1769bff72291421c3b3` 的 `python3 scripts/validate_contracts.py`（14 模組、240 操作、407 schemas、64 事件）、`python3 scripts/validate_sql.py`（9 檔、2712 敘述）、`python3 scripts/validate_docs.py`、四個 Python 檔的 `py_compile` 及 `git diff --check origin/dev...HEAD` 均退出 0。SQL 腳本未含提案，另以 `pglast.parse_sql` 解析 16 個敘述並由上述 PG fixture 實際套用。候選重跑結果見同 SHA 的 PR 與交接紀錄。

## 接回限制

[既有註冊](../../../apps/api/src/modules/pantheon_intake/plugin.py) 的 `register` 僅在 `world_for(runtime)` 有值時載入 synthetic。正式掛載應在該層選擇 `runtime.include_router(host.router(runtime))`，保留明示合成模式。本卡以 `discover_modules=False` 將真實路由掛入 FastAPI TestClient，未修改共用啟動、現役 migration、API 或事件。測試驗簽器沿用現有假驗簽實作，身分、來源、證據及研究服務皆為合成測試替身。未做正式 M02／Pantheon／Agora 串接、部署、Windows 畫面驗收或營運核定。無 UI 修改或新截圖。
