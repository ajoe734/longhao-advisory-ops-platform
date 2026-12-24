# UX5-RESEARCH-DEV-11 驗證與接回紀錄

原卡：[UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)，接回 W05 與 UC-07 的原筆恢復。原卡的交付、相依與外部驗收不變。欄位對照、錯誤碼與限制見[儲存契約](../../../database/proposals/ux-v5/research/report-signature-persistence-contract.md)。

- 基準：`origin/dev@ce66a284514d8e95d59e5084e64d71901b612ec5`。開工時已核對遠端分支、開啟中的 PR 與全部歷史，沒有同功能實作或其他寫入者。
- 程式與測試版本：`726f9dd4be0217821fe628d3be19666600a15c93`。其後只加本文件與契約文件；候選 SHA 以 PR head 與 handoff 為準。
- 新增檔案共五個，未改任何既有檔案。

## 驗收對照

案例都在 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)，實作在 [postgres_repository.py](../../../apps/api/src/modules/report_signature/postgres_repository.py)。

| 驗收項 | 案例 | 結果 |
| --- | --- | --- |
| 完整實作 atomic 與 read，`is_fake` 為 False | `test_repository_is_real_*`、`test_every_state_collection_reads_back_exactly_*`、`test_state_that_cannot_be_stored_exactly_is_refused`（15 組） | 每次命令後以新連線讀回，與服務產生的狀態逐欄相同，涵蓋 11 個集合。`audit_events` 只讀回原簽署請求那一筆，原因見契約。無法無損保存的狀態一律拒絕，資料不變。 |
| 重啟後讀回報告、覆核、簽署請求、簽署與撤銷 | `test_unknown_signature_is_recovered_across_processes_*` | 三個獨立程序依序執行，由第四個程序核對。含一筆已解除的退修，順序保留。 |
| 結果未知時查回原請求，不產生第二筆簽署 | 同上，另有 `test_lost_commit_acknowledgement_*`、`test_expiry_reconciliation_survives_restart`、`test_process_local_control_*` | 原鍵回原請求，關聯 ID 與 provider 編號相同，重啟後未再開 session。換鍵被拒。回呼兩次只有一筆簽章。對照組：記憶體版重啟後找不到原請求。 |
| 同鍵並行只有一筆，凍結版本不可改寫 | `test_concurrent_*`（4 案）、`test_frozen_signed_and_original_request_rows_*` | 以 Barrier 同步獨立連線，簽署請求、凍結與回呼各只成立一筆。直接下 SQL 改 11 個凍結欄位與 4 個原請求欄位均被拒。 |
| 交易失敗全部回復，跨租戶遭拒 | `test_commit_failure_rolls_back_*`（凍結、回呼、撤銷）、`test_callback_exception_*`、`test_database_signature_gate_*`、`test_tenants_are_isolated_*` | 在 COMMIT 階段注入失敗，以 sequence 證明確實到達。業務列、成功稽核、收據與 outbox 筆數不變，原鍵重試成功。隔離另以不帶租戶條件的 SQL 驗證 RLS。 |
| 實跑零略過，既有回歸通過 | 下表 | 通過。 |

## 命令與結果

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 的暫存 PostgreSQL 16 叢集（僅 Unix socket，不讀外部 DSN）。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -ra --tb=short tests/modules/report_signature
```

| 項目 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| 開工前 `tests/modules/report_signature` | 71 | 0 | 0 |
| 本版同目錄 | 111 | 0 | 0 |
| 其中新增的 PostgreSQL 案例 | 40 | 0 | 0 |

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` 均退出 0。`validate_sql.py` 不含提案目錄，兩份提案另由上述測試實際套用。

逐一破壞實作以確認案例有效，每次都還原：

| 破壞 | 失敗案例 |
| --- | --- |
| 移除提交前的讀回比對 | 12 |
| 移除租戶鎖的效果 | 4 個並行案例全部 |
| 讀取改為 READ COMMITTED | 1（跨表快照） |
| 覆核不依寫入順序載入 | 1（跨程序恢復） |
| 原請求關聯 ID 存錯 | 1（跨程序恢復） |

## 模擬範圍與未驗項

- 簽署 provider、資格登錄、案件與候選查詢是合成替身。物件儲存替身會以 `longhao_m07` 身分寫入真實的 `core.object_asset`，讓外鍵生效。
- 到期對帳、事件消費與 outbox 發送使用正式 worker 程式，搭配本地 bus。
- 同版 CI 由 handoff 觸發，結果以 GitHub bus 紀錄為準。CI 沒有 pgserver，會改用 runner 的 PostgreSQL 16+；若找不到會明示略過，審查時請確認略過數為 0。
- 未做容量、災難復原、正式部署或真實 provider 驗證。

## 剩餘工作

1. 提案提升為正式 migration，先處理契約列出的四項前置決定。
2. `InboxReceipt` 補齊 envelope 欄位後，將 `report.consumer_receipt` 併回 `core.inbox`。
3. 部署端提供真實 DSN、租戶、保留期間、外部 provider 與驗證器，建立 `M07Host` 並注入 `runtime.m07_host`。
4. 若 `create_session()` 成功但 `finalize` 提交失敗，provider 端可能存在未取得 `provider_transaction_id` 的 session；本地已阻擋重簽與自動到期對帳，仍須人工查證結案。

---

# UX5-RESEARCH-DEV-13 接續補強與驗證紀錄

接續 UX5-RESEARCH-DEV-11（PR #424，合併 `9c77d902`），母卡：[UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)。母卡的 `SignScreen` 資格修正、`FOUNDATION` 與 `DECISION` 相依及全部外部驗收維持不變，未修改 `apps/admin/src/screens/research.tsx`。

- 開工核對：`claude/ux5-research-dev-13` 指向 `aadb679fb1ff97cd61c20a41799085403602f944`（與 `origin/dev` 差 `0 0`），無遠端分支、無對應 worktree、無 stash，無遺留未提交或未推送修改。
- 基準：`origin/dev@aadb679fb1ff97cd61c20a41799085403602f944`，分支 `antigravity2/ux5-research-dev-13`；候選 SHA 以 PR head 與 handoff 為準。
- 契約與提案：[report-signature-persistence-contract.md](../../../database/proposals/ux-v5/research/report-signature-persistence-contract.md)、[report-signature-persistence.sql](../../../database/proposals/ux-v5/research/report-signature-persistence.sql)。

## 驗收與缺陷對照表（§0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 缺口一：正式模式缺資料庫設定或使用替身時拒絕啟動，不退回記憶體儲存 | `apps/api/src/modules/report_signature/plugin.py`（`M07Host`、`_trusted`、`_synthetic`、`register`、`_context_resolver`）、`service.py`（`__init__` 生產環境檢查） | 舊版：`plugin.M07Host is missing`（7 案失敗；discovery 案例僅因 `service.py` 拋錯才列 broken）→ 修正版：`plugin_only_explicit_synthetic_mode_uses_memory` 等全數通過，缺 host／替身／`SyntheticAuthenticator`／DB 斷線皆拋 `RuntimeError` 且不建立任何 Fake，停用身分回 403 `PRINCIPAL_NOT_ALLOWED`，跨租戶回 403 `TENANT_NOT_SERVED` | Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver PG 16；`pytest tests/modules/report_signature` 單次全跑（124 過／0 失敗／0 略過，exit 0） | 外部 provider、資格目錄、物件儲存、驗證器以 `is_fake=False` 測試替身替代 |
| 缺口二：worker 與 consumer 明確指定租戶，跨租戶拒收 | `workers/tasks/report_signature/consumer.py`（`M07EventConsumer`）、`workers/tasks/report_signature/tasks.py`（`OutboxPublisher`、`SignatureExpiryReconciler`、`_bind_tenant`、`_resolve_run_tenant`） | 舊版：非替身 repo 未給 `tenant_id` 未拋錯、`AttributeError: 'M07EventConsumer' object has no attribute 'tenant_id'`、`TypeError: unexpected keyword argument 'tenant_id'` → 修正版：非替身 repo 缺或錯配 `tenant_id` 建構即拋 `RuntimeError`；跨租戶事件／`run_once`／`redrive` 拋 `ForbiddenError(code='tenant_mismatch')`；共用記憶體儲存亦僅處理指定租戶 | 同上 `test_workers_and_consumer_require_explicit_tenant_and_reject_cross_tenant` 通過，exit 0 | 正式部署的多租戶排程器由宿主建立 |
| 缺口三：簽署結果未知時只查原請求，程序重啟後不再呼叫供應商 | `apps/api/src/modules/report_signature/service.py`（`request_analyst_signature` 兩階段 `reserve`／`finalize`、`_flag_unknown_signature_request`）、`postgres_repository.py`（`_load`、`_write_reports`）、`workers/tasks/report_signature/tasks.py`（`SignatureExpiryReconciler`）、`report-signature-persistence.sql`（`guard_signature_request_origin`） | 舊版：逾時後重啟 `snap.signature_requests` 為 0 筆（`ValueError: not enough values to unpack`）；`finalize` 失敗案例因缺 `tenant_id` 失敗 → 修正版：逾時與 `finalize` 失敗皆保留原預約請求於 PG，重啟後可由 `authorize_signature_recovery` 查回原關聯 ID，重送同鍵 412／新鍵 409 且 `create_calls == 0`、`lookup_calls == 0`；`finalize` 失敗案例由 reconciler 直接標記人工對帳（`manual_review == 1`）不自動過期或呼叫 `lookup` | 同上 `test_provider_timeout_persists_original_request_and_restart_never_calls_provider_again`、`test_finalize_failure_after_provider_call_prevents_second_provider_call_on_restart`、`test_lost_commit_acknowledgement_replays_the_committed_request` 通過，exit 0 | 若 `create_session` 成功但 `finalize` 未提交，provider 端可能留下未取得交易編號的 session，須人工對帳 |
| 缺口四：雙程序同時簽署與重啟復原，只成立一份簽章 | `tests/modules/report_signature/test_ux5_postgres_recovery.py`（`test_two_processes_signing_concurrently_create_one_request_and_one_signature`）與兩階段預約鎖 | 舊版：`assert (412, 'stale_version', 5, 1) == (412, 'stale_version', 5, 0)`（敗方仍呼叫 `create_session` 開啟第二個 session）→ 修正版：雙 `spawn` OS 程序同時送簽，勝方 202（開 1 session）、敗方 412 `stale_version`（開 0 session）；另雙 `spawn` 程序同時回呼得 `["accepted", "duplicate"]` 同 `receipt_id`，PG 僅 1 請求／1 簽章／1 簽章事件；第 5 程序重建後讀回一致且重播無新增簽章／事件／供應商呼叫 | 同上 `test_two_processes_signing_concurrently_create_one_request_and_one_signature` 與既有 `test_unknown_signature_is_recovered_across_processes_without_a_second_signature` 通過，exit 0 | 未做高併發壓測與災難復原演練 |
| 同交易提交與失敗回滾、跨租戶 RLS、凍結版本與已簽內容不可改寫 | 沿用 DEV-11 `postgres_repository.py` 與 `report-signature-persistence.sql`（含新增 `guard_signature_request_origin` 防止回填後改寫） | 既有 40 個 PG16 案例全部持續通過（`_cluster()` 已將缺 PG 改為 `pytest.fail` 禁止靜默略過） | 同上 `tests/modules/report_signature` 既有 111 案全過、0 略過 | 提案尚未升為正式 migration |
| PG16 目標案例零略過、既有 M07 與 research 回歸通過 | 全套 pytest、Node 測試與平台驗證 | 全部通過，0 略過 | 見下表命令與結果 | 同版 hosted CI 待 handoff 觸發 |

## 命令與結果（DEV-13）

Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 暫存 PostgreSQL 16 叢集（Unix socket）。

| 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| 舊版 TDD 重現：`PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -ra --tb=short tests/modules/report_signature/test_ux5_postgres_recovery.py -k "plugin_ or require_explicit_tenant or provider_timeout_persists or finalize_failure_after_provider or two_processes_signing_concurrently"` | 1 | 12 | 0 | 1 |
| 修正後（`c4aa8cdc` 單次全跑）：`PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python -m pytest -q -ra --tb=short tests/modules/report_signature` | 124 | 0 | 0 | 0 |
| `PYTHONPATH=.:apps/api/src /home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python -m pytest -q -ra --tb=short tests/modules/research tests/e2e/ux5_uat/test_research.py tests/modules/people/test_ux5_signing_qualification.py tests/modules/people/test_ux5_effective_authority.py tests/modules/recovery/test_ux5_people_restore_drill.py` | 165 | 0 | 0 | 0 |
| `PATH="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin:$PATH" node --test tests/modules/report_signature/ux5-*.test.mjs tests/modules/research/ux5-*.test.mjs` | 168 | 0 | 0 | 0 |
| `validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py`、`python -m longhao_platform.main --check` | 5/5 | 0 | 0 | 0 |

註：
- 本次更新僅補齊單次全跑證據；程式提交 `c4aa8cdc117073bb89fb178a32fdcbf7fdd26b9a` 在更新本文件前已完成上述全部單次全跑且零略過。
- `tests/modules/report_signature` 合計 124 案（既有 111 案＋新增 13 案，含 `test_ux5_postgres_recovery.py` 53 案），124/124 通過、0 失敗、0 略過（105.73s）。
- research／people／recovery 回歸合計 165 案，165/165 通過、0 失敗、0 略過（242.95s）。
- `node --test` 以 canonical root `.venv/bin` 加入 `PATH` 單次全跑，168/168 通過、0 失敗、0 略過（22.13s）。
- `validate_sql.py` 不含 `database/proposals/`，兩份提案 SQL 已由上述 PG16 測試實際套用驗證。
- 本機未啟動任何 dev server、browser 或 Docker Compose 服務；同版 hosted CI 由 handoff 後 GitHub bus 紀錄為準。

---

# UX5-RESEARCH-DEV-13 接手複核與修正（Claude）

Antigravity2 因無法推送而交接。以下取代上節作為本候選的驗證結果；上節的 124／165／168 只屬舊提交 `c4aa8cdc`。

- 接手時前任程序已退出，封存的工作樹沒有未提交修改。以 fast-forward 接上 `dc3481569dea80180b3a383f08316f475f51bb73`，再正常合併 `origin/dev@15bf3d69547b0d04b290e814fb66cfdfb431e126`，未改寫前任提交。
- 本輪程式版本：`db21a95eca5d6b4586cef9e0080f9a26cf53f6e8`。其後只加本節；候選 SHA 以 PR head 與 handoff 為準。

## 複核發現與修正

| 觸發情境 | 修改位置 | `dc348156` 的程式 → 修正版 | 回歸案例 |
| --- | --- | --- | --- |
| 供應商已開 session，程序在寫入參考前被終止，之後正版 callback 送達 | `service.py` `receive_analyst_signature` | 原請求被作廢、版本回到 `ready_to_sign`，再送簽回 202，成為 2 筆請求並開出第二個 session → 回可重試的 503，請求與版本不變，再送簽被拒、不呼叫供應商 | `test_callback_after_crash_never_reopens_signing_for_a_second_session` |
| 供應商呼叫仍在進行時，callback 早到且 worker 同時輪詢 | 同上，及 `request_analyst_signature` 的預約期限 | callback 作廢進行中的請求；預約列一寫入就算到期，會被 worker 轉人工 → worker 不處理，以原鍵重送 callback 後成立一份簽章 | `test_callback_and_worker_during_the_provider_call_do_not_lose_the_signature` |
| 已轉人工的請求排在前面 | `tasks.py` `SignatureExpiryReconciler` | 佔滿每輪名額，後面的到期請求處理 0 筆 → 處理 1 筆 | `test_parked_requests_do_not_starve_later_expiries` |

三案在接手版為 3 failed，修正後全部通過。缺參考轉人工的稽核原因也改為 `provider_session_unconfirmed`，原本誤記為供應商回報非等待狀態。

## 命令與結果

Python 3.12.3、pgserver 暫存 PostgreSQL 16，在 `db21a95e` 執行。`$PY` 為共用根目錄的 `.venv/bin/python`。

| 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| `PYTHONPATH=.:apps/api/src $PY -m pytest -q -ra --tb=short tests/modules/report_signature`（含 PostgreSQL 56 案） | 127 | 0 | 0 | 0 |
| `PYTHONPATH=.:apps/api/src $PY -m pytest -q -ra --tb=short tests/modules/research tests/e2e/ux5_uat/test_research.py tests/modules/people/test_ux5_signing_qualification.py tests/modules/people/test_ux5_effective_authority.py tests/modules/recovery/test_ux5_people_restore_drill.py` | 165 | 0 | 0 | 0 |
| `node --test tests/modules/report_signature/ux5-*.test.mjs tests/modules/research/ux5-*.test.mjs` | 168 | 0 | 0 | 0 |
| `validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py`、`longhao_platform.main --check` | 5 | 0 | 0 | 0 |

未驗項：真實供應商、正式部署與容量。供應商、資格、案件與候選查詢仍是替身。同版 hosted CI 待 handoff 後由 GitHub bus 記錄。
