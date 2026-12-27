# UX5-OPS-DEV-28　隔離演練中斷與跨程序復原

## 交付邊界與版本

本次接續 [PR #626](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/626)，由 Codex 修正、Codex2 獨立複審。開發分支 `codex/ux5-ops-dev-28` 與原 PR 頭 `antigravity2/ux5-ops-dev-28` 採普通快轉，同版交接。鎖定 SHA 和 generation 以本卡 handoff 為準。

| 代號 | 完整 SHA | 依據 |
| --- | --- | --- |
| B | `e72cfeef5146d271e76280a784ae54355ba84c32` | F5 開工時 `origin/dev` 為 `11b71a98245df5eada29bdf0d4fb805ab79a22a2`，本卡差異從共同祖先 B 計算 |
| R | `949231a49d3eaa873e62e4fa65b245ad36562bc7` | Codex2 於 2026-12-26 18:13 UTC 首審退回 F1–F4。原基準為 `cee8d164daae97ce22281425637b6d55ffc498a4` |
| W | `d395fbccca9e39790f6ca7ac0a6d0fe290d0a782` | 原 owner 最後錨點，保留原報告、前次測試及未接線情況，舊結果不計入本次 |
| A | `e6d638ffb6653c05bc6682d207ce81a59a65828b` | 以 W 為父的三檔接線草稿，與 626-isolated-drills.patch 的穩定 patch ID 同為 `5a55670c7cba88252ea3df369ed7ef0dd2f90063` |
| N | `592000102fd040fff4e6ea7aaaad70410a9e89cb` | F1–F4 實作、SQL 與測試版本，見 [執行紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51998044235) |
| C | `4f3ee1826437410b333bbaf7657c2489af84d016` | Codex2 於 2026-12-26 22:01 UTC 複審確認 F1–F4 原情境已修正，退回 F5。[當時的 PG16 測試](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52005297368/job/160794747311) 34 項全過，尚未涵蓋單表缺少政策子句 |
| T | `2f60070a087ac07359c04a1a79bff2f3ebfae91a` | C 加入六項 F5 回歸，只改 `test_ux5_ops_subflow_behavior.py` |
| V | `295467726dacaa4dd712f939da4e5be399d41551` | 相對 T 僅修正 `PostgresDrillRepository._connection`。兩次執行的測試檔 Git blob 均為 `8b72ab1d19d2f7465dbf3a139b5da1617ed39878` |

原生租約紀錄 `antigravity2-20261226T181355Z-254b06bb` 的工作目錄為 `auto/antigravity2-ux5-ops-dev-28`。接手時該樹已回收，無原作者在途寫入，原分支、本機紀錄及 #626 同指 W。僅接續 W 和驗證過的 A，未套用 626-ci-targets。母卡 `UX5-OPS` 的 `bc5864775d31b2204734fa6bf515e1c309d45c33` 及附件 `c01f6fb4306442da74c1cdd2c47553148af5170f` 只做比對。附件 patch 和 bundle 差異的穩定 patch ID 均為 `e97fb160fdd9413bef8578e2b61d87e676634757`。

## F5 單表缺少租戶政策子句

依[持久化提案](../../../database/proposals/ux-v5/ops/drill-persistence.md)，隔離失效時應在進入演練前回傳
`503 GOVERNANCE_PERSISTENCE_UNAVAILABLE`。[HTTP 入口](../../../apps/api/src/modules/recovery/drill_http.py)
經 `_StoredDrills.list/view/execute`、`PostgresRepository.scope` 進入
[`PostgresDrillRepository._connection`](../../../apps/api/src/modules/recovery/drill_postgres_repository.py)。
C 中單表的 `polqual` 或 `polwithcheck` 為 NULL 時，政策筆數與表數仍為 3，`bool_and` 會略過該列。
V 先對每列的完整條件做 `IS TRUE` 再聚合，缺任一子句即拒絕。未改角色、資料表、SQL 提案或 HTTP 契約。

[測試檔](test_ux5_ops_subflow_behavior.py) 的 `test_security_boundaries_plan_changes_and_fail_closed`
與 `test_security_boundaries_incomplete_policy_blocks_reads_and_run_until_repaired` 共用
`_approve_security_drill`。各例從編號 migration 至 0010 的獨立副本套用正式提案 up，先經 HTTP 申請、異人核定。
每次僅重建一表的 `tenant_isolation`，保留 FORCE RLS、FOR ALL、`longhao_m14`、另一子句及其餘兩表。
下表依序列出清單 GET、單案 GET、版本 2 的 run POST。結果限隔離合成庫，未觀察跨租戶資料外洩。

| 單表與缺漏 | T 回應 | T 的認領／報告與修訂 | V 回應 | V 補回子句後 |
| --- | --- | --- | --- | --- |
| drill_batch 缺 USING | 503 / 503 / 503 | 0 / 0，修訂 2。舊版此例已拒絕 | 503 / 503 / 503 | 通過 |
| drill_attempt 缺 USING | 200 / 200 / 503 | 0 / 0，修訂 2 | 503 / 503 / 503 | 通過 |
| drill_report 缺 USING | 200 / 200 / 503 | **1 / 0**，修訂 2。命令報錯仍留下認領 | 503 / 503 / 503 | 通過 |
| drill_batch 缺 WITH CHECK | 200 / 200 / 200 | 1 / 1，修訂 3 | 503 / 503 / 503 | 通過 |
| drill_attempt 缺 WITH CHECK | 200 / 200 / 200 | 1 / 1，修訂 3 | 503 / 503 / 503 | 通過 |
| drill_report 缺 WITH CHECK | 200 / 200 / 200 | 1 / 1，修訂 3 | 503 / 503 / 503 | 通過 |

V 六例逐一比對 `_counts`，修訂、批次、認領、報告、回執、成功稽核與 outbox 由核定到拒絕後均為
`(2, 2, 0, 0, 2, 2, 2)`。補回政策後同一服務查無認領，兩種 GET 均回 200，原案仍為 `approved` 版本 2。
以原鍵 `sec-run-0001` 及原版號執行回 200、`verifying` 版本 3、`Idempotency-Replayed: false`，
筆數為 `(3, 2, 1, 1, 3, 3, 3)`。

### F5 執行原件

在 T、V 各推送後執行 `gh workflow run ci.yml --ref codex/ux5-ops-dev-28`。以下為
`database-runtime-and-isolation` 的 `pg16-module-storage` 步驟，均已核對 checkout、壓縮檔 SHA-256、
`version.txt` 和逐例 `recovery.xml`。service 與 initdb 皆為 160016，兩版各執行 40 例，無略過或錯誤。

| 版本及 job | 退出碼與 recovery 結果 | JUnit 原件與 SHA-256 |
| --- | --- | --- |
| [T · 160827641206](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52015550394/job/160827641206) | 1，35 過、5 敗，168.976 秒。五項皆在 HTTP 回應斷言失敗 | [17938483787](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52015550394/artifacts/17938483787) `cf9606450b063d1958dd0589e3e9f68427e0e406c291dc84ee096a995de45491` |
| [V · 160830829136](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52016546771/job/160830829136) | 0，40 過、0 敗，186.085 秒。含下列原 34 例的跨程序防重、G17、身分、故障復原、升降級與歷史保護 | [17939747617](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52016546771/artifacts/17939747617) `a8d5e299c9fba0767c01bab08b3558ef1d73e838985156049a63b8a41f674ad0` |

本機沿用下文的環境變數與 `t`，未啟動 PostgreSQL 或產品服務。V 兩條命令依序為 58 過、20 未選取
（854.24 秒）及 2 過、47 未選取（72.97 秒），均退出 0、無失敗與略過。第一條的 20 項由上述 PG16 job 實跑。

```bash
python3 -m pytest -q --tb=short -p no:cacheprovider -rs "$t/test_ux5_synthetic_drill_attempt.py" qa/test_ux_v5_ops.py "$t/test_ux5_ops_subflow_behavior.py" -k 'not test_g_e02 and not prior_cases_and_receipts and not refuse_baseline_drift and not once_per_attempt and not drill_attempt_and_report_rls and not cross_process and not test_tx_failure and not test_authoritative_actor and not security_boundaries and not concurrent_competing and not claim_and_report_transaction'
python3 -m pytest -p no:cacheprovider -q --tb=short tests/e2e/ux5_uat/test_ci_integration.py -k 'test_database_job_pins_pg16 or test_unregistered_postgres_storage_test_file_is_detected'
```

## F1–F4 逐項退修與驗收

下表的 B、R、W、N 均指上表的完整提交。S 為 [合成演練測試](test_ux5_synthetic_drill_attempt.py)，P 為 [既有 PG16 登記檔](test_ux5_ops_subflow_behavior.py)。命令與退出碼在下節。

| 項目 | 舊版實測或定位 | N 的正式路徑與回歸案例 | 可驗證的結果 |
| --- | --- | --- | --- |
| F1 組裝與持久化 | R 的 `composition.compose_recovery` 只用 runtime.commands，舊 `_mounted` 覆寫私有 services，父程序傳回批次。W 仍覆寫 services。B 無組裝入口。 | `configure_isolated_drills` → `synthetic_ports` → `_StoredDrills` → 同一 `PostgresDrillRepository`。P 的 `test_isolated_drills_*` 和 `test_cross_process_*`。 | 正常 bootstrap 後、create_app 前設定。測試禁止讀寫 runtime.store 的案件、回執和命令。僅傳隔離 DSN、目錄與案號，兩次 spawn 的 PID 必須不同。斷線、錯角色、特權角色或 RLS 漂移回 503。 |
| F1 中斷與同鍵、新鍵 | B 中斷後再次 `source.run` 產生報告，`relaunched True`。原始 HTTP 重現見 W，兩種鍵均從 409 變 200。 | `RecoveryDrills._handle` 只在命令庫完成授權、回執與版本檢查後呼叫 `SyntheticDrills.run`。S 的 `test_an_interrupted_restore_*`，P 的 `test_cross_process_interruption_*`。 | N 同探針 `relaunched False`。獨立認領保留，無報告代表結果未知。HTTP 重試兩次都應回 409，版本仍為 2，無第二次還原。 |
| F2 缺漏、替換、跨租戶及非合成來源 | B 的 `synthetic=False` 仍產生報告。R 將 `export_batch` 的八項基準換成空字典，`load_batch` → `run` → `_report` 實測核對 0 項仍 passed=True。 | `validate_batch_manifest`、`_load_trusted_batch`、`_decode_and_verify_envelope`、`_report`。S 的 `test_only_the_original_*`、`test_untrusted_batch_*`，P 的 `test_cross_process_damaged_*`、`test_security_boundaries_*`。 | N 已移除任意匯入及 pickle。錯來源回 412，不生成報告。實存摘要先於解碼，完整批次必須有八項基準與四軸。缺檔、替換及目標改變在認領前拒絕，原始損毀保留 failed 報告。跨租戶、越權拒絕，衝突鍵及舊版號不認領。 |
| F3 簽署、出款、交付及開通 | R 的 FakeChannelSendPort.send 同鍵兩次都 accepted，計數實測 `[0,1,1]`。原列狀態變動也未反映在列數。 | `_install_provider_probes` 計 M02/M07 create_session、M14 submit、M09 send 每次呼叫，包含拒絕及重送。M02 另計開通決策與 entitlement.changed，四軸各比對列摘要。S 的 `test_g17_*`、P 的 `test_cross_process_restart_*`。 | N 同鍵兩次均 accepted，計數 `[0,1,2]`。以真實替身呼叫、決策寫入與既有列變更觸發失敗，不替換計數結果。重啟程序各自有非零基準，逐程序比較執行、重放與拒絕前後，無跨程序共用計數器。 |
| F4 停用或離職 | R 的 `core.actor` 檢查只存在未被呼叫的 `committed_version`，舊測試只接 Duties。 | `PersistentDrillAccess.allowed`、`actor_active`、`execute` 和 `claim_attempt`。P 的 `test_authoritative_actor_disabled_and_departed_*`。 | principal 仍有效時，兩種身分均須拒絕清單、單案、既有回執、執行及直接庫重放，無認領。恢復在職後同案可查、可重放和執行。 |
| 交易失敗及競爭 | W 的七項 PG 測試在 SQL 最後修改前啟動，沒有覆蓋兩個獨立交易的提交失敗。 | P 的 `test_tx_failure_at_each_write_*`、`test_claim_and_report_transaction_*`、`test_concurrent_competing_*`。 | 認領回滾時還原 0 次，報告回滾後保留未知。audit、outbox、receipt、revision 及 deferred commit 故障後保有同一報告，重啟補交不重做。並行同鍵 200/200 僅一次新寫，新鍵競爭 200/412，成功四表 xmin 相同。 |
| SQL 與歷史 | 0010 僅允許 D/E/F。W 的最終 CHECK 使用 IS TRUE 防止缺鍵 NULL 通過。 | P 的 `test_sql_and_plpgsql_*`、`test_prior_cases_*`、`test_refuse_baseline_*`、`test_once_per_attempt_*`、`test_drill_attempt_and_report_rls_*`。 | 正式編號清單後套 [up/down](../../../database/proposals/ux-v5/ops/drill-persistence.md)。既有三案回執和歷史逐列比對。驗跨租戶、FK、不可變、重複套用及只剩批次、認領或演練修訂時拒絕降級。 |
| CI 原故障 | W 的 [job 160747603490](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51990527912/job/160747603490) 第 20 步報兩檔 unregistered、stale=[]。[job 160747603448](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51990527912/job/160747603448) 第 15 步找不到 PG16 或 pgserver。 | 將 `test_ux5_drill_migration_proposal.py` 和 `test_ux5_drill_postgres_recovery.py` 併入 P，移除舊檔，沿用其既有暫存 PG 啟動器。 | 比對 B 的 P 和 A 的兩檔，原 30 個測試函式均保留，逐函式 assert 與 pytest.raises 數無減少，合計 232 → 253，新增一個獨立交易測試。PG16 job 仍限定主版 16 和零略過，一般模組 job 另跑 PG16 以上。不改工作流。 |

## 複驗方法

B 與 N 的最小探針均從測試 bootstrap 經 `compose_recovery` 取 source。選第二個復原點，讓首次 `_totals` 拋出 `PlatformError(409, "DRILL_REPORT_MISSING")`，撤銷故障後重送同一案號與 attempt=1，檢查 report 是否存在。另取新案號傳入 `replace(point, synthetic=False)`。R 使用 `git archive 949231a4` 的暫存副本，在合成世界取得上述批次，將空字典交給第二個來源，並對同一交付鍵呼叫兩次 send。B、R、N 探針退出碼均為 0，輸出差異在上表。所有 HTTP 請求都經 TestClient，沒有對外監聽。

### PostgreSQL 與跨程序原件

[PG16 job 160771416087](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51998044235/job/160771416087)
在 N 上以原 `pg16-module-storage` 步驟執行 P。service 與 initdb 的 server_version_num 都是 160016。
P 的測試庫印出 `PG 160016 template=0010_recovery_governance.sql`。
退出 0，34 項通過、略過 0、失敗 0、錯誤 0，148.79 秒。已逐一讀取
[pg16-module-storage-51998044235-1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51998044235/artifacts/17932490523)
中的 `recovery.xml`，34 個 testcase 均沒有 skipped、failure 或 error。以下為本輪新增案例，另 16 項為既有 C–G 案例。

| P 的測試函式 | 通過數 | JUnit 耗時（秒） |
| --- | ---: | ---: |
| `test_sql_and_plpgsql_round_trip_the_0010_constraint` | 1 | 0.015 |
| `test_prior_cases_and_receipts_survive_both_directions` | 1 | 1.574 |
| `test_refuse_baseline_drift_and_reinstallation` | 1 | 0.114 |
| `test_once_per_attempt_with_competing_sessions_and_downgrade_refusal` | 1 | 0.131 |
| `test_drill_attempt_and_report_rls_immutability_and_downgrade_protection` | 1 | 0.166 |
| `test_isolated_drills_reject_non_test_or_non_synthetic_runtime` | 3 | 0.005 / 0.002 / 0.006 |
| `test_isolated_drills_require_synthetic_issuer_and_one_explicit_binding` | 1 | 2.818 |
| `test_isolated_drills_missing_store_never_falls_back_to_memory` | 1 | 3.413 |
| `test_cross_process_interruption_blocks_same_and_new_key_retries` | 1 | 9.291 |
| `test_cross_process_restart_replay_and_g17_side_effect_conservation` | 1 | 11.279 |
| `test_cross_process_damaged_batch_fails_integrity_and_tampered_file_refuses_claim` | 1 | 13.357 |
| `test_tx_failure_at_each_write_and_commit_recovers_original_report_without_rerun` | 1 | 10.055 |
| `test_authoritative_actor_disabled_and_departed_rejected_before_read_replay_and_claim` | 1 | 5.029 |
| `test_security_boundaries_plan_changes_and_fail_closed` | 1 | 29.679 |
| `test_concurrent_competing_run_commands` | 1 | 7.552 |
| `test_claim_and_report_transaction_failures_have_distinct_retry_boundaries` | 1 | 6.514 |

已核對下載檔的 SHA-256 和 GitHub metadata。實測 SQL 和壓縮檔指紋如下。

```text
a4c16cbdf7a26b725a1b0f2392b6e31ce502abda2a20eba4e2b1fdb3a2f00a6c  pg16-module-storage-51998044235-1.zip
d1eee2259b09e5714a9fdab7565e5c1ba56e57109e805b52aa803cd3d521f964  drill-persistence.up.sql
ca76c12cd8a720ffdc40b8b4250dd0b3e39674e7f68bdd3fd1e6a5419710a7ac  drill-persistence.down.sql
```

### 本機與其他工作流

在 N 啟動下列本機回歸。其間只提交提案說明。退出 0，58 passed、0 failed、0 skipped、14 deselected，724.47 秒。
S 的 15 項和 `qa/test_ux_v5_ops.py` 的 23 項全跑，P 跑 20 項，其餘 14 項已在上述 PG16 job 實跑，不把兩次的共同案例重複計入。

```bash
export PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src
unset LONGHAO_SYNTHETIC_PEOPLE_DB
t=tests/modules/recovery
python3 -m pytest -q --tb=short -p no:cacheprovider -rs "$t/test_ux5_synthetic_drill_attempt.py" qa/test_ux_v5_ops.py "$t/test_ux5_ops_subflow_behavior.py" -k 'not test_g_e02 and not prior_cases_and_receipts and not refuse_baseline_drift and not once_per_attempt and not drill_attempt_and_report_rls and not cross_process and not test_tx_failure and not test_authoritative_actor and not security_boundaries_plan and not concurrent_competing and not claim_and_report_transaction'
```

- 原 CI 登記和漏登偵測兩項於 `34a0d2ac` 前的移檔檢查通過。完整 `python3 -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py` 本機首輪退出 1，42 過、7 敗。當中一次提交說明文件使 HEAD 改變，產生 wrong tool checkout。固定 `dccd6df8fbc2f121b22b8d5c9f16270926b16a52` 並設 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` 重跑，43 過、6 敗，退出 1。六項都是 `test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 的 stub 子程序超過 60 秒，期間四個共用 pytest 槽位均占用。未改逾時或排程。槽位釋放後在同一 SHA 和環境加 `-k pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 重跑，七個參數情境均通過，42 deselected，退出 0，132.75 秒。隨後在同一 SHA 重跑完整 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -m pytest -q --tb=line -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py`，49 過、0 敗、0 略過，退出 0，212.81 秒。
- N 的 [ux5-uat job 160771415793](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51998044235/job/160771415793) 退出 0。第 20 步 `tests/e2e/ux5_uat` 包含上述測試，1185 過、零略過。第 21 步 Node/DOM 3572 過、零略過。
- N 的文件更新版 `dccd6df8` 執行 `python3 scripts/validate_docs.py`、`python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py` 和 `git diff --check origin/dev...HEAD` 均退出 0。涵蓋 281 個操作、529 個 schemas、74 個事件和 14 份編號 SQL，提案另由 P 解析並實跑。工作樹執行 `python3 scripts/check_public_repository.py` 退出 1，唯一項目為既有未追蹤的 `apps/admin/node_modules` 絕對路徑 symlink。未更動或提交該連結。以同版 `git archive` 搭配該提交的索引重跑，2504 檔通過、退出 0。
- [一般模組 job 160771416009](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51998044235/job/160771416009) 執行 `python scripts/run_module_tests.py qa`，復原模組印出 PG 180007、`recovery exit=0 tests=863 passed=863 xfailed=0 skipped=0 failed=0`。包含先前 W 缺執行環境的 11 項。N 的六個 hosted jobs 皆成功，其他模組仍有既有 xfail，未據此宣告全平台驗收。

## 交接與限制

N 至 C 僅更新本文件和 SQL 提案說明。C 至本次交審版只改本文件、上述測試與 PostgreSQL repository。
V 至交審版僅補本文件，以 `git diff --exit-code 29546772 HEAD -- apps/api/src/modules/recovery 'tests/modules/recovery/*.py' database/proposals/ux-v5/ops` 核對。
交審版的完整 SHA 由 handoff 綁定，CI 及獨立審查分別以 [#626 檢查](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/626/checks) 和該版 review 為準。

相對 B 僅修改下列 13 檔，沿用既有 OpenAPI、事件、RBAC、工作流與編號 migration。

- `apps/api/src/modules/recovery/` 下的 `composition.py`、`synthetic.py`、`drill.py`、`drill_ports.py`、`drill_repository.py`、`drill_postgres_repository.py`、`synthetic_drill.py`。
- `database/proposals/ux-v5/ops/` 下的 `drill-persistence.up.sql`、`drill-persistence.down.sql`、`drill-persistence.md`。
- `tests/modules/recovery/` 下的 `test_ux5_ops_subflow_behavior.py`、`test_ux5_synthetic_drill_attempt.py`、`ux5-drill-persistence-evidence.md`。

母卡 `UX5-OPS` 於合併後正常同步，接回 `composition.configure_isolated_drills` 和 S21.2 既有
`/api/v1/operations/recovery-drills`，無需重套草稿。此次僅驗證合成業務投影和假供應商，
沒有正式備份、真實簽署、出款、開通、傳送或外部整合。未更動畫面，原 API 對應核定、驗證中、
驗證完成、失敗和目標未核定等狀態。未知結果仍保留在核定版，HTTP 回 409，無自動重做。
OPS-01、OPS-02 仍未核准，正式刪除及外部動作保持停用。編號與正式部署留給 DB steward。
G3 由 UX5-CATALOG 處理。母卡的契約 500、S21.2／S21.3 Windows、`operational_acceptance_sha`
和 `ux_v5_acceptance_report` 不在本卡代驗或結案。
