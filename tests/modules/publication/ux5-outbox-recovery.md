# UX5-DELIVERY-DEV-19｜M08 發布事件防重送、接手查原與還原後恢復驗證紀錄

- 任務：`UX5-DELIVERY-DEV-19`（Owner：`Codex2`，原作者：`Antigravity2`，Reviewer：`Claude`）
- 母卡與接回位置：`UX5-DELIVERY`（[工作包](../../../project/ux-v5-workpackets/UX5-DELIVERY.md)）；本卡僅處理 M08 `OutboxPublisher` 與還原範圍外 `SendJournal` 之可獨立驗證開發，**未修改母卡狀態／候選／相依**，**未登錄**母卡 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`，亦不代表 M09 G18 還原或外部 LegendFlow 通路已通過。
- 基準：`origin/dev@432dddca`（本地修正前重現 anchor：`5aff278867200740fb1cfe1f772a6558d08967fa`，合併最新 `origin/dev`：`f093672945fc38af9d6cf91b35f4a4d46b46cf05`）。
- 隔離測試範圍：全程僅使用本機合成 provider、`LocalEventBus`、SQLite 實體檔（`tmp_path`）、`spawn` 跨程序與 `pgserver` PostgreSQL 16.2；未對外發送訊息、未修改外部 repo、未改共用契約／CI／共享畫面／已套用 migration。

## 草稿來源與獨審獨立性核對

| 來源 | 基準 / 隔離提交 | 核對結果 | 採用方式 |
| --- | --- | --- | --- |
| 主機 `.artifacts/ux5-integration-1227-11/publication/publication.patch` | `8da16ff8` → `a87387cd`（已含 `3b77233d` / `f6d8e985`） | 檔案無 Claude 署名；為獨立副本離線提案（未修改本分支工作樹） | 參考其還原外登記、業務槽位與缺表停送設計，改寫為 `send_journal.py`（符合 `write_scopes`），補齊三態 lookup、實體檔鎖定、跨程序與 PG16 測試。 |
| 主機 `.artifacts/ux5-handoff-1227-13/worker/m08-increment.patch` | `#644` + `c00cfdb3` → `d3838170`（`codex/m08-check-1227-14`） | 無 Claude 署名 | 採用其跨租戶／異版本信封核對、`local_bus_timeout` 保留占用、`rejected` 保留 `publisher_not_accepted` 分類。 |

上述兩份草稿均無與獨立審查者 `Claude` 衝突之作者紀錄。

## 修正前反例重現（正式 worker 入口）

在 `f0936729`（含最新 `origin/dev@432dddca`，產品碼未修改）對正式入口 `OutboxPublisher.run_once` 執行 anchor 測試 [test_ux5_outbox_recovery.py](test_ux5_outbox_recovery.py)（當時版本為 5 條最小反例）：

```bash
VENV_PY="/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python"
PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v tests/modules/publication/test_ux5_outbox_recovery.py
```

- 退出碼：`1`（**5 failed, 0 passed, 0 skipped**，1.13s）
- 失敗明細：
  1. `test_outbox_takeover_while_publish_in_flight_only_looks_up_original`：`AssertionError: assert 2 == 1`（`bus.publish.call_count` 被過期租約接手者重送第 2 次）
  2. `test_outbox_timeout_retry_only_looks_up_original_without_blind_resend[local_bus_timeout]`：`AssertionError`（逾時後直接排重試再送，未先查原）
  3. `test_outbox_timeout_retry_only_looks_up_original_without_blind_resend[timeout_error]`：`TimeoutError` 未攔截／未先查原
  4. `test_outbox_restore_before_attempt_queries_without_republishing`：`AssertionError`（DB 還原至送出前，lookup 0 次、publish 2 次）
  5. `test_outbox_rebuilt_for_same_recommendation_cannot_republish_or_adopt_old_receipt`：`AssertionError: assert (2, 0, 1) == (1, 1, 0)`（重建新 `event_id` 後累計送 2 次）

修正前既有 M08 非 PG 基準測試（50 passed, 2 warnings in 8.50s）與 PG16 `test_outbox_lease_retry_and_publish_state_survive_restart`（1 passed in 16.80s）均正常運作，證明問題為真實產品缺陷而非缺套件／fixture 錯誤。

## 驗收項對照表（AI_COLLABORATION_GUIDE §0.7）

| 驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 修正前在最新 dev 從正式 worker 入口重現反例並保存命令與輸出 | `tests/modules/publication/test_ux5_outbox_recovery.py`（anchor `5aff2788` / `f0936729`） | `f0936729`：5 failed → 修正後：59 passed（含全部 5 條原反例無放寬） | 上節命令退出 `1`（5 failed）；修正後 `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/publication/test_ux5_outbox_recovery.py` 退出 `0`（59 passed, 0 failed, 0 skipped, 10.31s） | 無 |
| 2. 發出前以原子操作核對租約並留下待查標記且接手者與結果未知者一律先查原件 | `workers/tasks/publication/tasks.py::OutboxPublisher._deliver`、`apps/api/src/modules/publication/send_journal.py::SendJournal.claim` | 接手／逾時 `publish=2` → 原子寫入 `last_error_code=publisher_unknown` 並 `claim`，接手／逾時／中斷／異常回執一律 `lookup_only`、`publish=1` | `test_ux5_outbox_recovery.py`（59 passed）；PG16 `test_pg16_outbox_takeover_and_timeout_lookup_first_and_confirmed_resend` & `test_lost_outbox_lease_does_not_stop_or_repeat_the_other_events` 退出 `0` | 外部真實 broker 尚無實作（`NOT_CONNECTED`） |
| 3. 只有權威回覆確認未送才可再送且查無確證或查詢不可用時停止重送並轉人工處理 | `apps/api/src/modules/publication/ports.py`（`LOOKUP_*`、`EventLookupResult`、`LookupUnavailableError`）、`workers/tasks/publication/tasks.py::_classify_lookup` / `_deliver`、`send_journal.py::reclaim_for_confirmed_resend` | 舊版未分類 lookup → `confirmed_not_sent` 單次再送；`not_found`/`unconfirmed`/逾時/例外/格式錯誤不重送直到 `dead_letter`；`lookup_unavailable`/缺方法/信封不符/broker 矛盾立即 `dead_letter` | `test_ux5_outbox_recovery.py`（`test_lookup_confirmed_not_sent_*`、`test_lookup_unavailable_*`、`test_missing_lookup_method_*`、`test_another_envelope_*`、`test_ambiguous_attempts_*`、`test_explicit_rejection_*`）；PG16 全通過 | 若外部 adapter 僅提供 `lookup(event_id)` 而未附不可變信封，無法在外部邊界獨立證明跨租戶歸屬 |
| 4. 發送登記位於資料庫還原範圍之外且重建事件 ID 後同一業務版本累計只送一次 | `apps/api/src/modules/publication/send_journal.py`（`action_slot = hash([tenant_id, recommendation_version_id, aggregate_version])`）、`service.py::_emit`、`postgres_repository.py`（`send_journal_path`） | 還原前／送出中／重建事件 ID `publish=2` → 登記於 PG 還原範圍外，`publish=1`，重建事件 ID 觸發 `send_journal_action_conflict` 轉 `dead_letter`；更正後回退再撤回亦阻擋 | `test_ux5_outbox_recovery.py`、`test_pg16_outbox_restore_outside_journal_and_rebuilt_event_id_send_once`（真實 `CREATE DATABASE ... TEMPLATE` 備份還原，退出 `0`） | 雙重倒退（DB 與 `SendJournal` 同時回退）無法自動偵測，已寫入 [RUNBOOK.md](../../../workers/tasks/publication/RUNBOOK.md) |
| 5. 登記缺表或遺失或與資料庫矛盾時停止自動發送並留下可查原因 | `send_journal.py::_transaction` / `_verify_envelope_row`、`plugin.py::M08Host.validate`、`postgres_repository.py` | 無自動建表／補表；缺檔 `send_journal_missing`、空檔／缺表 `send_journal_table_missing`、損毀／錯版 `send_journal_corrupted`、鎖定 `send_journal_locked`、空白新檔 `send_journal_unreserved`、信封不符 `send_journal_envelope_mismatch`、未配置 `send_journal_not_configured`、DB/broker 矛盾停送並寫明確錯誤碼；緊急撤回仍可寫入 DB | `test_physical_send_journal_failures_halt_sending_without_repair`（7 子案例）、`test_cross_process_locked_journal_stops_send_with_inspectable_error`、`test_outbox_journal_outage_does_not_veto_withdrawal_or_allow_untracked_send`、`test_pg16_outbox_missing_corrupt_or_unconfigured_journal_stops_sending_without_blocking_withdrawal` 全通過 | 正式部署需由維運執行一次 `SendJournal.provision()` 並確保磁碟獨立於 DB 備份 |
| 6. 以實體檔與跨程序併發及 PostgreSQL 16 驗證上述行為且目標案例零略過 | `test_ux5_outbox_recovery.py`、`test_ux5_postgres_recovery.py`、`test_ux5_postgres_composition.py`、`test_ux5_publication_host.py` | 全數實跑實體 SQLite WAL 檔、`multiprocessing.get_context("spawn")` 跨程序併發／鎖定競爭與 `pgserver` PG 16.2 | `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/publication` 退出 `0`：**171 passed, 0 failed, 0 skipped, 2 warnings**（359.35s） | 本機使用 `pgserver` PG 16.2；正式 PR CI 仍會依流程再跑 |
| 7. 保留既有發布與撤回及更正和簽章撤銷測試且不放寬斷言 | `test_contract_worker_http.py`、`test_uat.py`、`test_regressions_f1_f7.py`、`test_ui_contract.py`、`test_ux5_remaining_correction_flows.py`、`test_ux5_postgres_recovery.py` | 僅在原本預期「逾時後第二次重送」之 2 個測試補上遲到回執以驗證不重送（更嚴格）；其餘斷言完全保留 | 同上 171 passed；跨模組 `test_m07_contract_worker_http.py`（17 passed, 13.40s）與 `qa/test_ux_v4_delivery.py`（2 passed, 31.85s）均退出 `0` | 無 |
| 8. 舊的直接重送路徑已移除且搜尋不到殘留呼叫端 | `workers/tasks/publication/tasks.py` | 舊的 `except RetryableTaskError: return self._fail(...)` 放開重送／`journal.unsent` 路徑已完全移除，無開關或雙路徑 | `git grep -n "journal\.unsent\|def _deliver" workers/tasks/publication/ apps/api/src/modules/publication/` 僅命中 `workers/tasks/publication/tasks.py:161: def _deliver` | 其餘 13 個模組同名 `OutboxPublisher` 詳下節（未修改） |
| 9. 同版必要 CI 通過並由未參與實作者獨立審查 | 本分支 `antigravity2/ux5-delivery-dev-19` | 待推送、開 PR、快速檢查通過後 handoff 給 `Claude`；完整 CI 於獨審核准後由 GitHub bus 啟動 | 待 PR 建立後於 handoff 與 PR 記錄完整 SHA 與檢查結果 | 尚未審查／合併 |
| 10. 母卡相依與正式驗收及 M09 還原義務均保留 | 未修改 `UX5-DELIVERY`、`UX5-OPS`、M09、`database/migrations/`、`api/`、`events/`、`config/`、`.github/` | 完整保留母卡 `depends_on`、`required_acceptance` 與 M09 G18 還原義務 | `git diff --name-only origin/dev...HEAD` 均落在本卡 `write_scopes` 內 | M09 G18 與外部驗收仍由對應卡處理 |

## 驗證命令與結果彙總

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/publication/test_ux5_outbox_recovery.py` | `0` | 59 passed, 0 failed, 0 skipped (10.31s) |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/publication` | `0` | 171 passed, 0 failed, 0 skipped, 2 warnings (359.35s) |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q -p no:cacheprovider -ra tests/modules/report_signature/test_m07_contract_worker_http.py` | `0` | 17 passed, 0 failed, 0 skipped (13.40s) |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q -p no:cacheprovider -ra qa/test_ux_v4_delivery.py` | `0` | 2 passed, 0 failed, 0 skipped, 2 warnings (31.85s) |
| `"$VENV_PY" scripts/validate_docs.py` | `0` | PASS（14 modules, 319 API ops, 252 acceptance cases, 182 trace rows） |
| `"$VENV_PY" scripts/validate_contracts.py` | `0` | PASS（14 modules, 319 ops, 623 schemas, 75 event contracts） |
| `"$VENV_PY" scripts/validate_sql.py` | `0` | PASS（14 files, 2819 top-level statements） |
| `"$VENV_PY" scripts/check_public_repository.py` | `1` | 僅報既有無追蹤 symlink `apps/admin/node_modules: symlink target must not be an absolute path`（非本卡變更，未 stage） |

註：`tests/modules/report_signature/test_m07_contract_worker_http.py` 與 `qa/test_ux_v4_delivery.py` 若在同一 pytest 指令收集會觸發 `conftest.py` 同名衝突，已分開各別執行通過。2 項 warnings 為上游 `fastapi` / `starlette` 既有的 `DeprecationWarning`（`opentelemetry._logs` 與 `httpx`）。

## 其他模組同名 `OutboxPublisher` 盤點（本卡未修改）

依任務指示靜態盤點 `workers/tasks/*/tasks.py` 中其餘 `OutboxPublisher`（`workers/tasks/decision/tasks.py` 無此類別）。所有 13 個模組均**未**具備還原範圍外 `SendJournal` 且均回收過期 `leased` 列；本卡嚴守範圍**不修改**任何他模組檔案：

| 模組檔案 | 類別行號 | 回收過期租約 | 呼叫 `lookup` | 寫 `publisher_unknown` | 還原外登記 | `RetryableTaskError` 直接重試 |
| --- | ---: | :---: | :---: | :---: | :---: | :---: |
| `workers/tasks/agora_review/tasks.py` | 138 | 是 | **否** | **否** | **否** | 是 |
| `workers/tasks/aml_cft/tasks.py` | 78 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/commissions/tasks.py` | 60 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/contracts_entitlements/tasks.py` | 66 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/crm/tasks.py` | 60 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/customer_identity_application/tasks.py` | 198 | 是 | 是 | 是 | **否** | 否 |
| `workers/tasks/finance_control/tasks.py` | 60 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/kyc_suitability/tasks.py` | 63 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/legendflow_delivery/tasks.py` | 65 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/ownership_pool/tasks.py` | 69 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/pantheon_intake/tasks.py` | 97 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/report_signature/tasks.py` | 89 | 是 | 是 | 是 | **否** | 是 |
| `workers/tasks/service_cases/tasks.py` | 93 | 是 | 是 | 是 | **否** | 是 |

## 契約與剩餘限制

- **未變更既有 schema / migration / 共用契約**：本卡沒有修改 `core.outbox`、OpenAPI、事件 schema 或已套用 SQL。若後續需要將 `action_slot`、`journal_id` 或查原結果投影進資料庫供營運畫面查詢，須另由 API/Data steward 核定提案。
- **外部依賴**：真實 broker/LegendFlow/M07/M02/M09 均維持 `NOT_CONNECTED`；本證據不可替代外部契約測試或母卡驗收。
- **雙重倒退邊界**：若 PG16 與 `SendJournal` 同步回退至表面一致的較早時點，須依 [RUNBOOK.md](../../../workers/tasks/publication/RUNBOOK.md) 停送並人工以獨立 broker 紀錄對帳。

## 退修修復紀錄（針對 `292bfb02` 之 Claude 獨審 F1–F5）

- 退修來源：`claude-20261227T042242Z-a2c2e269`（候選 `292bfb02`）。
- 探針重跑：`PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -s -p no:cacheprovider /tmp/rev19/test_probe.py tests/modules/recovery/probe_ux5_open_gaps.py -k "not test_g18 and not test_g3_an_unknown_result_has_a_recovery_list"`（修正前 **8 failed, 3 passed, 3 deselected**；修正後 `/tmp/rev19/test_probe.py` **10 passed, 0 failed in 3.04s**）。
- CI 備註：工作區停用 `gh`，run `52054571303` / job `160953231486` 仍待派工器以唯讀入口補查回交。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `292bfb02` 重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| F1 阻擋（驗收 3）：`lookup`／`publish` 未列舉例外中止整批且永不轉人工 | `workers/tasks/publication/tasks.py::_deliver`（`except Exception` 收斂至 `unconfirmed`／保留待查標記並繼續批次；`BaseException` 仍中斷）；`tests/modules/publication/test_ux5_outbox_recovery.py`（interruption 改用 `_ProcessInterrupted(BaseException)`）；`tests/modules/publication/test_ux5_postgres_composition.py`（`test_other_errors_still_stop_the_batch` 改 patch `outbox._deliver`，與 `PublicationWorker` 對稱） | `292bfb02`：`URLError`/`gaierror`/`ValueError`/`RuntimeError` 12 輪全拋出、事件停在 `leased`、`attempt_count=0`、擋住 `publication.withdrawn` → 修正後：全部在 5 輪收斂 `dead_letter/publisher_unknown`、`raised=0`、`pub=1`、`lookup=5`，`publication.withdrawn` 正常 `published`；`publish` 泛型例外亦不中止批次且不盲重送 | `/tmp/rev19/test_probe.py` 退出 `0`（10 passed, 3.04s）；`test_ux5_outbox_recovery.py` 退出 `0`（80 passed, 21.54s）；`test_pg16_f1_lookup_generic_exception_converges_without_blocking_withdrawal` PASSED | 無 |
| F2 阻擋（驗收 3、4）：過時 `confirmed_not_sent` 授權第二次送出 | `apps/api/src/modules/publication/send_journal.py`（`DispatchClaim.ticket: str`、新增 `verify_send_ticket`、`reclaim_for_confirmed_resend` 先核對 `ticket` 再核對 `confirmed` 並以 `ticket=? AND confirmed=0` 做 CAS）；`workers/tasks/publication/tasks.py`（`_require_lease` 比對 `expected_lease_until`、`OutboxPublisher` 於首次送出與重送前均核對租約與 `verify_send_ticket`） | `292bfb02`：雙還原共用登記與同 DB 同 `worker_id` 接手均 `BROKER ['B', 'A']`（`publish=2`）→ 修正後：皆 `BROKER ['B']`（`publish=1`）；落敗者取得 `send_journal_claim_stale`（重試查原）或 `lease_lost`；首次送出票據過時亦擋送；跨程序 `spawn` 雙程序同時取得 `confirmed_not_sent` 後 `pub_calls=1` 且雙方收斂 `published` | `/tmp/rev19/test_probe.py` 退出 `0`；`test_ux5_outbox_recovery.py` 退出 `0`（含 `test_stale_confirmed_not_sent_*`、`test_first_send_verifies_ticket_still_valid_before_publish`、`test_cross_process_stale_confirmed_not_sent_resends_once`）；PG16 `test_pg16_f2_*` 2 項全 PASSED | 無 |
| F3 阻擋（驗收 5）：DB 已嘗試但 `m08_started` 缺失時自行補列續送 | `send_journal.py::claim(..., require_existing_claim=...)`；`tasks.py::_deliver`（非 `claim` 前暫時性鎖定／不可用之 `previous_attempts > 0` 一律要求既有 `m08_started`，且 `*_after_claim` 保留矛盾偵測） | `292bfb02`：刪除 `m08_started` 後補列再送（`publish=2`）→ 修正後：停送轉 `dead_letter/send_journal_db_contradiction`，無新增 `publish`/`lookup`，`m08_started` 維持 `[(0, None)]`；區分 `prepare` 後 `claim` 前合法中斷（維持 `lookup_only`）與 `claim` 後鎖定；補明舊資料 `test_outbox_preexisting_unrecognized_reply_*` 兩情境 | `/tmp/rev19/test_probe.py` 退出 `0`；`test_ux5_outbox_recovery.py` 退出 `0`（80 passed）；PG16 `test_pg16_f3_deleted_started_claim_halts_as_contradiction` PASSED | 無 |
| F4 阻擋（同步所有呼叫端與測試替身）：`tests/modules/recovery/probe_ux5_open_gaps.py::test_g3_the_publication_outbox_already_keeps_an_unknown_result` | `tests/modules/recovery/probe_ux5_open_gaps.py`（已加入 `write_scopes`，新增私有 helper `_create_formal_publication_outbox_event` 透過 `PublicationService`、`M08EventConsumer`、`PublicationWorker` 正式建立 `Publication` 與登記；保留原 `retry/publisher_unknown`、`bus.lookup(event.event_id) == "not_found"` 並加嚴 `publish==1`/`lookup==1`） | 同步 `origin/dev@5be3f5a4`（OPS #644，合併提交 `d72ba9e0`）後修正前：`WorkerResult(processed=0, retried=0, dead_lettered=1, lease_lost=0)` 退出 `1` → 修正後：`test_g3_the_publication_outbox_already_keeps_an_unknown_result` **1 passed**（4.80s），整份 `probe_ux5_open_gaps.py` **7 passed, 0 failed, 0 skipped**（80.71s） | `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/recovery/probe_ux5_open_gaps.py -k test_g3_the_publication_outbox_already_keeps_an_unknown_result`（修前 exit `1`；修後 exit `0`）；整份 probe exit `0` | **範圍外阻擋**：OPS #644（`5be3f5a4`）另合入 2 支直接呼叫 `OutboxPublisher` 的 CI 測試檔不在 `write_scopes`，詳見下方「跨模組呼叫端補列」 |
| F5 需修（RUNBOOK 與實際不符）：暫時鎖定恢復語義與首次上線盤點 | `tasks.py::_PRE_CLAIM_RETRY_ERRORS` 與 `_journal_error_code`；`workers/tasks/publication/RUNBOOK.md`、`apps/api/src/modules/publication/README.md`、`database/proposals/ux-v5/delivery/publication-persistence-contract.md` | `292bfb02`：首次 `claim` 前短暫鎖定解鎖後仍 `lookup_only` 並轉 `dead_letter`（`publish=0`）→ 修正後：`claim` 前鎖定解鎖可恢復首次送出（`LOCK-CLAIM published 1 None pub 1 lookup 0`）；命令寫入時鎖定明確維持 `send_journal_unreserved` 且不自動恢復並附人工處置；新增既有 DB 首次啟用 `SendJournal` 上線盤點步驟 | `/tmp/rev19/test_probe.py` 退出 `0`；`test_ux5_outbox_recovery.py` 退出 `0`（含 `test_transient_lock_*`、`test_precutover_unreserved_pending_event_dead_letters`）；PG16 `test_pg16_f5_transient_lock_before_first_claim_recovers` PASSED | 無 |

### 同步 `origin/dev`（含 OPS #644 `5be3f5a4`）後完整驗證命令與結果彙總

合併提交：`d72ba9e0fba958978cb04a3b3cdb2f078619e31a`（`git merge-base --is-ancestor 5be3f5a444ff74f5df0a9fc0d9a275f8443db629 HEAD` 通過，零衝突；原 F1/F2/F3/F5 修正完整保留）。

| 命令 | 退出碼 | 結果 |
| --- | ---: | --- |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/recovery/probe_ux5_open_gaps.py -k test_g3_the_publication_outbox_already_keeps_an_unknown_result`（修正前於 `d72ba9e0`） | `1` | 1 failed, 6 deselected, 2 warnings（6.49s；`dead_lettered=1, retried=0` 重現 F4） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/recovery/probe_ux5_open_gaps.py -k test_g3_the_publication_outbox_already_keeps_an_unknown_result`（修正後） | `0` | 1 passed, 6 deselected, 2 warnings（4.80s） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/recovery/probe_ux5_open_gaps.py`（修正後整份） | `0` | 7 passed, 0 failed, 0 skipped, 2 warnings（80.71s） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra /tmp/rev19/test_probe.py` | `0` | 10 passed, 0 failed, 0 skipped（5.24s） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/publication`（**單次完整執行**，含跨程序 `spawn` 與 PG 16） | `0` | **197 passed, 0 failed, 0 skipped, 2 warnings**（562.39s / 0:09:22） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q -p no:cacheprovider -ra tests/modules/report_signature/test_m07_contract_worker_http.py` | `0` | 17 passed, 0 failed, 0 skipped（28.63s） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q -p no:cacheprovider -ra qa/test_ux_v4_delivery.py` | `0` | 2 passed, 0 failed, 0 skipped, 2 warnings（90.97s） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -q -p no:cacheprovider -ra tests/modules/recovery/test_ux5_ops_subflow_behavior.py qa/test_ux_v4_recovery.py qa/test_ux_v5_ops.py` | `0` | 80 passed, 0 failed, 0 skipped, 2 warnings（1329.69s / 0:22:09） |
| `PYTHONPATH=.:apps/api/src "$VENV_PY" -m pytest -v -p no:cacheprovider -ra tests/modules/recovery/test_recovery_workers.py tests/modules/recovery/test_unknown_originals.py` | `1` | **6 failed, 8 passed, 2 warnings**（404.52s；6 項失敗全落在範圍外 `test_recovery_workers.py` 之 M08 案例，其餘 M01 4 項與 `test_unknown_originals.py` 4 項全過） |
| `"$VENV_PY" scripts/validate_docs.py` | `0` | PASS（14 modules, 321 API ops, 253 acceptance cases, 182 trace rows） |
| `"$VENV_PY" scripts/validate_contracts.py` | `0` | PASS（14 modules, 321 ops, 627 schemas, 76 event contracts, 584 positive, 597 negative） |
| `"$VENV_PY" scripts/validate_sql.py` | `0` | PASS（14 files, 2819 top-level statements） |

殘留路徑搜尋確認：`git grep -n "journal\.unsent\|def _deliver" workers/tasks/publication/ apps/api/src/modules/publication/` 僅命中 `workers/tasks/publication/tasks.py:185: def _deliver`。

### 跨模組呼叫端補列（F4 與 OPS #644 同步）

以 `git grep -n "workers\.tasks\.publication\|publication\.tasks" apps/ workers/ tests/ qa/` 完整盤點 `tests/modules/publication/` 以外所有呼叫端：

- `tests/modules/recovery/probe_ux5_open_gaps.py::test_g3_the_publication_outbox_already_keeps_an_unknown_result`：**已修復**（在 `write_scopes` 內；改由正式 `PublicationService` + `M08EventConsumer` + `PublicationWorker` 建立 `Publication` 與 `SendJournal` 登記，整份 probe 7/7 通過）。
- `tests/modules/recovery/test_recovery_workers.py`：**範圍外阻擋（OPS #644 `5be3f5a4` 新合入，CI `contracts-and-documentation` 執行）**。實跑 6 項 M08 失敗：`test_publication_worker[timeout]`、`test_publication_worker[unknown]`、`test_publication_worker[rejected]`（皆 `dead_letter != retry`）、`test_worker_recovery[publication-compliance-reviewer]`（`KeyError`）、`test_publication_investigation[leased]`（404 / `KeyError: 'id'`）、`test_publication_investigation[rejected]`（404 / `KeyError: 'id'`）。同根因與需同步處：
  1. `publication(world, event_type)` 直接寫入裸 `OutboxEvent`，缺 `Publication` 與 `SendJournal.reserve(...)`；
  2. `test_worker_recovery` 寫 `adapter.envelopes[uid] = {}` 而非真實 `event.envelope()`（觸發 `lookup_envelope_mismatch`）；
  3. `test_publication_investigation[rejected]` 預期逾時後直接再送取得 `publisher_not_accepted`，缺 `bus.lookup_mode = "confirmed_not_sent"`。
- `tests/modules/recovery/ux5-governance-queues.test.mjs`：**範圍外阻擋（OPS #644 `5be3f5a4` 新合入，CI `ux5-uat` 執行；本工作樹無 `apps/admin/dist` 未實跑，靜態核對第 38–60 行）**：匯入 `test_recovery_workers.publication`、寫入 `bus.envelopes[uid] = {}`，且 `publish` 分支在逾時後直接呼叫 `publisher.run_once("worker")` 而未設 `bus.lookup_mode = "confirmed_not_sent"`。
- `tests/modules/recovery/test_unknown_originals.py`、`tests/modules/recovery/test_ux5_ops_subflow_behavior.py`、`qa/test_ux_v4_recovery.py`、`qa/test_ux_v5_ops.py`、`tests/modules/report_signature/test_m07_contract_worker_http.py`、`qa/test_ux_v4_delivery.py`：均實跑通過，無其他受影響呼叫端。

## Codex2 接手與第二輪驗證（取代上段 F4 範圍外阻擋結論）

派工 `codex-20261227T063937Z-c3550c5e` 為本卡唯一 running worker，原工作樹已釋放。看板 owner Codex2、reviewer Claude。原 PR #649 的 `727eb170cf98e407e81c8f32519742571b0b469d` 與本機原分支相同。指定工作樹先以 `git merge --ff-only origin/dev` 同步至 `a301d025fe2fdd580435f43d5635fa2fc9989b36`，再正常合併原線為 `05ef89e11b610fb6617936a40b693acca108d593`，保留上文 Claude 對 292bfb02 的 F1–F5 與 881debe5、727eb170 修復。#644 僅是 OPS 上游。

第 22 輪 Codex 離線稿 dceec8b7（非 Claude）以 727eb170 為基準。兩檔原始 blob 仍為 3da163fb、ba0e308c，`python3 -IB "$D/verify.py"` 在暫存索引驗得 6c56a2f696280f3cf2817ad95b3efaef7bb38c53，反向還原 08f178dcfc02ea579478c67a2e24a10698a1026f。核讀兩處晚到回執及兩處確認未送前置，重現下列失敗後才 `git apply --check "$D/recovery.patch"` 及採用，另加實際送查次數。

| 觸發情境 | 失敗版本及觀察 | 正式路徑與驗證 |
| --- | --- | --- |
| 接手、兩種 timeout、回退與重建 ID | a301d025 原始五例 exit 1。前兩例各送 2，第三例拋 TimeoutError，回退查 0 送 2，重建後 (送、死信、成功) = (2,0,1) | c93653c8 同一份五例 exit 0，5 passed。回退查 1 送 1，新 ID 不套用舊收據，(1,1,0)。 |
| 領取後未進 prepare 即中斷 | 05ef89e1 的 `test_expired_lease_before_prepare_still_requires_lookup` 實得 processed=1、retried=0。e6fe4689 在首次鎖定後的重試租約過期也有相同反例，各 exit 1 | `OutboxPublisher._lease` 在交易中持久化接手原因，保留其他錯誤。兩種情境查無確證皆送 0，累計查 2 次後才憑 confirmed_not_sent 送 1 次。未搶租的正常解鎖仍查 0 送 1。 |
| 批次中斷 | e6fe4689 全套發現舊測試只為第一筆提供原件，預期第二筆未查直接送 | 第二筆改由合成端確認未送。中斷及 PG16 接手均逐一核對兩筆查詢 ID、只補送缺件。 |
| F1 | 原退修的 URLError 中斷整批 | `test_poison_lookup_exception_does_not_block_later_withdrawal` 加驗發布查 5 送 1、dead_letter/publisher_unknown，後續撤回正常送 1。 |
| F2、F3、F5 | 上段退修的舊票、缺占用列、登記上鎖 | 保留跨程序競爭、PG16 雙還原、同 worker 接手、刪列矛盾與首次切換缺登記反例。鎖定後接手及原 F3/F5 窄測 6 passed，exit 0。 |
| F4 Python | 05ef89e1 六敗，三個模式為 dead_letter 非 retry，另有佇列缺件及兩個 KeyError | `publication` 同時建立 Publication、正式 SendJournal.reserve 及 OutboxEvent。發布／更正／撤回各跑五輪，timeout 與 rejected 各事件送 1 查 4，unknown 送 1 查 5。延遲原件取自 `publication_envelope`，累計只送 1。 |
| F4 S21.2 | 同版建置成功後 1440×900 案例 ERR_ASSERTION，1 failed | 同用上述 helper，撤回採原信封，缺件須明確確認未送。驗查原、交接、第二人結案。JSDOM 及行程內 HTTP，無瀏覽器或外部服務。 |
| 撤銷與更正 | 保留先前 PG16 gate 及互斥終態斷言 | 新增簽章核驗後、發行前撤銷及回退再消費，兩輪均 supporting_report_signature_revoked、無 outbox、送查皆 0。更正後回退再撤回仍停送。 |

### 重跑命令與版本

`R` 指本機主工作區，以下均在指定隔離樹執行。測試用合成 adapter，沒有外部發布。原始輸出存於該樹的 `.artifacts/verify/`，下表及上表保留可追溯結果。

```bash
export PYTHON="$R/.venv/bin/python" PYTHONPATH=.:apps/api/src
D="$R/.artifacts/ux5-recovery-1227-22"
V=.artifacts/verify
P=tests/modules/publication
W=tests/modules/recovery
mkdir -p "$V"
git show 5aff2788:$P/test_ux5_outbox_recovery.py > "$V/test_dev.py"
PYTHONPATH=.:apps/api/src:$P "$PYTHON" -m pytest -q --confcutdir=. "$V/test_dev.py" -p conftest
bash "$D/frontend.sh" build
bash "$D/test.sh" "$W/test_recovery_workers.py" -k publication
bash "$D/frontend.sh" before
# 修正後
bash "$D/test.sh" "$W/test_recovery_workers.py" "$W/probe_ux5_open_gaps.py"
bash "$D/frontend.sh" ops
"$PYTHON" -m pytest -v -p no:cacheprovider -ra "$P"
git diff --check origin/dev...HEAD
node --check "$W/ux5-governance-queues.test.mjs"
git grep -n 'OutboxPublisher(' -- "$P/*.py" "$W/*.py" "$W/*.mjs"
```

搜尋共 117 處，publication 的 contract_worker_http 1、outbox_recovery 77、postgres_composition 5、postgres_recovery 28、publication_host 1，recovery 的 probe 1、test_recovery_workers 3、治理佇列 1。搜尋舊的 journal.unsent、空 envelopes[uid]、只查第一件的舊測試名，在上述程式與 M08 worker、API 模組零命中。變動檔案由 `git diff --name-only a301d025...HEAD` 列出，19 檔。無共用 schema、既有 migration 或 CI 改動。

前輪補查 GitHub job [160953231486](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52054571303/job/160953231486) 僅屬 292bfb02e7c578651243c2ffa22d924c31891572，attempt 1、database-runtime-and-isolation completed/success，PG16 版本驗證與零略過步驟皆成功。不得抵本輪 CI。

| 命令或輸出 | 版本 | 結果 |
| --- | --- | --- |
| test_dev.py → dev.log、dev-green.log | a301d025 → c93653c8 | 5 failed → 5 passed，exit 1 → 0 |
| frontend.sh build、before → build.txt、before.txt | 05ef89e1 | 281 modules，exit 0。指定案例 1 failed，exit 1 |
| test.sh -k publication → before.log | 05ef89e1 | 6 failed、4 deselected，exit 1 |
| test_recovery_workers.py、probe_ux5_open_gaps.py 分開執行 → workers.log、probe.log | e6fe46896ee37cb8196ed85a96142644167c05af | 10 passed、7 passed，各 exit 0，無略過 |
| test.sh 兩個完整檔 → recovery-final.log | c93653c8d8ca4ba56c68703fe9188f9afc87e7c1 | 17 passed（10 + 7），0 skipped，2 warnings，exit 0，189.05s |
| frontend.sh ops → ops.txt | c93653c8 | 11 passed，0 skipped，exit 0，245565 ms，沿用同一建置 |
| publication 全套 → pub.log | e6fe4689 | 198 passed、1 failed（上述批次中斷前置），exit 1 |
| publication 全套 → publication-final.log | c93653c8 | 200 passed，0 skipped，2 warnings，exit 0，575.73s。含 pgserver PostgreSQL 16.2 正式 migration、M08 提案、實體檔、跨程序、9 項 test_pg16_* |
| git diff --check、node --check | c93653c8 | exit 0 |

本輪程式與測試 head 為 c93653c8d8ca4ba56c68703fe9188f9afc87e7c1，後續僅補本證據檔，候選完整 SHA 由本卡 handoff 與 PR head 核對。依指定分支 `codex2/ux5-delivery-dev-19` 承接 #649 歷史，未改原遠端分支。兩則警告為既有 OpenTelemetry、Starlette 棄用提示。

**尚待** Claude 同版獨審（首輪列齊所有問題及同類反例）、六項同版 CI、合併及母卡接回。正式 broker 的未送查證權威、外部收據、獨立持久卷與首次上線盤點未驗。DB 與登記雙重倒退依 RUNBOOK 停送人工對帳。保留 UX5-DELIVERY 的原相依、正式驗收與 UX5-OPS 的 M09 還原複驗，未寫入母卡驗收值。

## PR #655 Claude 退修對照（UX5-DELIVERY-DEV-19）

比較起點 `fc09f01dbb5642251428be0f8fdd57a6bb94e31e`，與 origin/dev 的共同基準為 `a301d025fe2fdd580435f43d5635fa2fc9989b36`，本輪 fetch 所見 dev 為 `423b9079a68d6175e3a73fc34d47acb5d93732ae`。保留已發布歷史。測試先行版 `d08a4ff65c9837ace3220d49cc713573cdb343da`，R1、R3 程式版 `fbcb6e564ac1bee999bb476a994ddf783f275cea`，含 RUNBOOK、R2 probe 的檢查點 `7a143eabf3d3639dcff982eebaa3f4e43be816b9`。本輪尚未交審。

| 觸發、驗收 | 實際依據與舊版 | 修復與查驗 |
| --- | --- | --- |
| R1 A、D（2、5） | 未 prepare 或 prepare 後中斷，接手遇鎖。舊 _deliver 用 lookup_only 推定已有占用，解鎖後缺列誤報矛盾。 | workers/tasks/publication/tasks.py 的 _lease、prepare 持久化待查階段，接手遇鎖保存 locked_on_takeover。兩例均從查 0 送 0 死信變成查 1 送 1，PG16 另測 A。 |
| R1 B、C（2、5） | 首次鎖定後重試，prepare 後中斷或重試租約過期再鎖。舊 prepare 抹掉占用前狀態，失敗次數非零即誤報。 | mark_claimed 在 claim 成功後複核租約並持久化 publisher_unknown，才可接觸 broker。B、C 各查 1 送 1。既有占用後的鎖定仍需原列，初次鎖定無接手則查 0 送 1。 |
| R1 E（2、6） | 實體 SQLite 排他鎖，固定時鐘每件前進 5 秒，租約第 30 秒另一 worker 接手。原 5 件發布、3 件死信。 | test_preclaim_batch_lock_takeover 驗證 8 個不同 ID 各送一次，僅 3 件接手查原。test_ux5_postgres_composition.py 將接手未占用與已在途兩個狀態逐件精確區分。 |
| R2（3，仍阻擋） | apps/api/src/modules/recovery/sources.py 的 _integration_rows 僅對 publisher_unknown、local_bus_timeout 設 prior_anomaly。service.py 的 _history_only 對沒有調查歷史的其餘事件隱藏清單及明細。 | Claude 原 probe 在 fc09f01d 顯示 unavailable、mismatch、journal_locked 從有到無，not_found 仍列。7a143eab 新增 test_publication_stop_investigation，19 項均已驗到 worker 原碼與 retry/dead_letter，均在清單取 ID 時 KeyError，尚未進入查原與交接。 |
| R3 F（3，外部前置） | 舊呼叫尚在途時假 broker 回 confirmed_not_sent，接手再送。 | apps/api/src/modules/publication/ports.py 的 EventPublisherPort 與 workers/tasks/publication/RUNBOOK.md 要求終局未送、不能排除在途時回 unconfirmed、event_id 持久去重。違約假端前後都呼叫 2 次。未主張票據能取消在途請求或已通過 provider 驗收。 |

### R2 交回位置與阻擋範圍

Supervisor 需核對 UX5-OPS 後擴增 `apps/api/src/modules/recovery/sources.py`，或由 OPS 同步並列合併前置。該檔自 #644 起與本輪 dev 相同。接回 `_integration_rows` 的 publication 分支，保留原 owner、tenant、uid、aggregate_type、event_type、status 核對與版本計算。將下表需調查的錯誤碼納入 ambiguous，沿用現有 domain_state 原碼和 prior_anomaly。禁止以改寫 worker 錯誤來取得清單資格。調查期間仍不得重送。

| 錯誤碼（逐碼試驗） | 路徑 | 新開調查預期／實測 |
| --- | --- | --- |
| lookup_unavailable、lookup_envelope_mismatch、lookup_broker_contradiction | 逾時後查原 | 3 應列，0 列 |
| send_journal_not_configured、send_journal_missing、send_journal_table_missing、send_journal_corrupted、send_journal_unreserved、send_journal_envelope_mismatch、send_journal_db_contradiction、send_journal_action_conflict、send_journal_broker_contradiction | 逾時後缺配置或注入登記故障 | 9 應列，0 列 |
| send_journal_locked_after_claim、send_journal_unavailable_after_claim、send_journal_claim_stale | 逾時後占用已知 | 3 應列，0 列 |
| send_journal_locked、send_journal_unavailable、send_journal_locked_on_takeover、send_journal_unavailable_on_takeover | 只可能在占用前，分首次與接手，無法以已占用的逾時製造 | 4 應列，0 列 |
| send_journal_preclaim_takeover | leased 內部標記 | 不新開 |
| publisher_not_accepted | 明確拒絕 | 不新開，既有調查可追蹤 |

### 重跑

以下使用主工作區的虛擬環境及離線腳本，工作目錄仍為指定隔離樹。`.artifacts/rev/` 是本機原始輸出。外部 broker、登記故障注入只用於合成測試，R1 使用實體登記檔。未改 migration、共用 API、事件 schema 或 UI。

```bash
R=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")
export PYTHON="$R/.venv/bin/python" PYTHONPATH=.:apps/api/src:tests/modules/publication
P=tests/modules/publication
W=tests/modules/recovery
D="$R/.artifacts/ux5-recovery-1227-22"
"$PYTHON" -m pytest -q -s -p conftest --confcutdir=. /tmp/rev655/test_probe655*.py /tmp/rev655/test_queue655.py
"$PYTHON" -m pytest -q "$P"/test_ux5_{outbox,postgres}_recovery.py -k preclaim --tb=short
"$PYTHON" -m pytest -q "$P"/test_ux5_outbox_recovery.py --tb=short
"$PYTHON" -m pytest -q -s -p conftest --confcutdir=. /tmp/rev655/test_probe655*.py
PYTHONPATH=.:apps/api/src "$PYTHON" -m pytest -v -p no:cacheprovider -ra "$P"
bash "$D/test.sh" "$W/probe_ux5_open_gaps.py" -k publication_stop_investigation
bash "$D/test.sh" "$W/test_recovery_workers.py" "$W/probe_ux5_open_gaps.py" -k 'not publication_stop_investigation'
git diff --check origin/dev...HEAD
git grep -nE 'journal\.unsent|after_claim=lookup_only|previous_attempts' -- workers/tasks/publication apps/api/src/modules/publication
```

- before（fc09f01d）4 敗 6 過，exit 1。E、F 與佇列舊 probe 僅輸出觀察值，詳上表。red（d08a4ff6）6 敗 1 過，exit 1，含 PG16。
- unit（R1 程式版整理換行前）88 過，exit 0。after（7a143eab）Claude A–F 6 過，exit 0，其中 E、F 另讀實際計數。
- queue-red（7a143eab）19 敗，另 7 未選，exit 1。這些失敗獨立列出，不能用其他套件綠燈替代。
- publication（fbcb6e56，後續只變動 RUNBOOK、recovery probe 與本文）206 過、0 略過、2 棄用警告，405.22 秒，exit 0。含 10 項 test_pg16_*，正式 migration、還原、跨程序、撤回、更正及簽章撤銷回歸。
- recovery（7a143eab）既有 17 過、0 略過、2 棄用警告，109.68 秒，exit 0。另 19 項已於 queue-red 單獨執行。
- diff --check 通過。舊路徑搜尋零命中（exit 1），僅保留首次驗票與終局未送換票後兩個 publish 位置。
- 本輪未重跑治理 JSDOM。尚缺 R2、同版獨審、CI、合併與正式外部驗收。UX5-DELIVERY 母卡接回 UC-08-B，保留相依與 UX5-OPS 的 M09 還原複驗義務。

## 12/27 補驗還原階段遺失與外部錯誤碼碰撞

PR #655 延續上節的共同基準與 dev。前版 `fb9d3166caf280588068aba1663400be18925544`，反例版 `c9e897187f2e67a5db235c0c68d8ed880cd1264d`，實作與下列回歸版 `b4de7a6c3a60e16d4e46ae345e5bed603d992faf`。接回 UX5-OPS next 所指主工作區 `.artifacts/ux5-delivery-1227-26/worker/all.patch`，已核對四檔與套用基準。另依 api/openapi.yaml 的 domain_state 上限 80，扣除最長前綴 publication.corrected: 後，將草稿的 59 改為 58 並補測。該包未附 worker 作者簽名，交審前須核對 Claude 未參與實作。

| 觸發條件 | 正式路徑與修改 | 修前與修後 |
| --- | --- | --- |
| 還原後 retry、leased、pending 遺失階段 | OutboxPublisher._lease 保留查原義務。retry 或已有嘗試次數卻缺碼須核對既有占用。 | PG16 四例各送 1 次，修後均送 0 查 0，缺列即死信。既有占用能查回原信封。占用前連續中斷或鎖定仍能恢復。 |
| 傳輸重試碼與登記內部階段同名 | _deliver 首送及補送都使用 _transport_retry_code。只有 local_bus_timeout 保留原碼。 | 12 例先敗後過。含先送後遺失占用列仍再次發送的反例，修後停止並保留矛盾原因。 |
| 查原不可用卻帶拒收或登記碼 | _classify_lookup 與查詢例外共用 _lookup_failure_code，RUNBOOK 同步。 | 6 例先敗後過，另 4 例驗超長碼與自由文字。既有 broker_lookup_503 仍保留。 |
| R2 調查入口 | recovery/sources.py 非本卡範圍，_integration_rows 仍限兩碼。 | fb9d3166、b4de7a6c 各 19 敗，均於 probe_ux5_open_gaps.py:249 清單查 ID 時 KeyError，無法進入交接。 |

沿用上節 R、PYTHON、P、W、D。日誌在本機 .artifacts/rev/，畫面結果在 .artifacts/verify/。

```bash
bash "$D/frontend.sh" build ops
bash "$D/test.sh" "$W/probe_ux5_open_gaps.py" -k publication_stop_investigation
export PYTHONPATH=.:apps/api/src; "$PYTHON" -m pytest -q tests/modules/publication/test_ux5_{outbox,postgres}_recovery.py -k 'repeated_interruption or preclaim_retry_that or transport_retry_cannot or lookup_unavailability_cannot or restored_retry_with_claim or restored_attempt_without_phase' --tb=short
PYTHONPATH=.:apps/api/src "$PYTHON" -c 'import yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; raise SystemExit(pytest.main())' -v -p no:cacheprovider --tb=short tests/modules/publication
bash "$R/.artifacts/ux5-recovery-1227-22/test.sh" tests/modules/recovery/test_recovery_workers.py tests/modules/recovery/probe_ux5_open_gaps.py
git diff --check origin/dev...HEAD
node --check "$W/ux5-governance-queues.test.mjs"
```

- fb9d3166 離線 build 與治理 JSDOM 各 exit 0，11 過 0 略過，含 S21.2。非實機。r2-fb9d3166.log 為 19 敗、7 未選，exit 1。
- c9e89718 phase-red.log 為 22 敗、6 過、121 未選，exit 1。
- b4de7a6c phase-recovery.log 為 17 過、19 敗、0 略過、2 警告，exit 1。diff 與 node 語法檢查均 exit 0。
- b4de7a6c phase-full.log 為 238 過、0 略過、2 警告，490.71 秒，exit 0。含 14 項 test_pg16_*、跨程序、撤回、更正、簽章撤銷與隔離。僅合成 provider，未變更 migration、API 或事件契約。

R2 請 Supervisor 核對 UX5-OPS 後將 apps/api/src/modules/recovery/sources.py 加入本卡，或安排 OPS 同步。該檔物件仍為 a6f2287b7346d46575a8a719a360df4c91cc6f5b。上列來源包的 ops/all.patch 於 b4de7a6c 執行 git apply --check 成功，尚未套用。接續須同時覆核結構化查原回覆、信封歸屬、拒收不開新調查與原碼顯示。此版未交審，保留同版 CI、獨審、母卡 UC-08-B、M09 還原與外部驗收。

## 12/27 R2 追查人工查原信封與交接

Claude 退修版 fc09f01d，前一版 7349de8ddb3603796945738da72f80cc170f1040。本次反例版 76e57e7df78a79a85d86f461656e1564c566e189，與 PR #655 及遠端分支核對一致。共同基準 a301d025fe2fdd580435f43d5635fa2fc9989b36，核對 origin/dev 423b9079a68d6175e3a73fc34d47acb5d93732ae。

- 僅接回第 26 輪 ops/all.patch 的 test_recovery_workers.py，另加跨租戶信封。透過正式撤回事件的 worker、授權 API、查原與交接檢查，broker 為合成替身。
- 分支上的 RecoverySources.lookup 僅比對字串 accepted。測試第 186 行證實不同租戶、不同版本及本機回執遺失均誤報 succeeded。結構化 unavailable 漏標不可用。另六例在第 328 行清單查 ID 時 KeyError，含內部碼碰撞與舊自由文字。_integration_rows 未標 prior_anomaly，_history_only 因無既有調查而隱藏。
- 下列隔離對照只在無遠端的暫存副本載入 OPS 來源檔。補丁 SHA256 為 4eafe3d5cbc665f37ceb239e871b8542a88b8d65248add3875896d39606fc9b4。分支、#644 與上述 dev 的來源檔物件均為 a6f2287b7346d46575a8a719a360df4c91cc6f5b，隔離副本為 d1c408e8ac7f0056d0e8ec95856a5101192ba6c9。接回時只需來源檔，避免重套測試。

```bash
export PYTHON="$R/.venv/bin/python"
D="$R/.artifacts/ux5-delivery-1227-26"
W=tests/modules/recovery
bash "$R/.artifacts/ux5-recovery-1227-22/test.sh" "$W/test_recovery_workers.py" -k 'publication_receipt or withdrawal_lookup_stop'
tmp=$(mktemp -d)
git archive 76e57e7d | tar -x -C "$tmp"
(cd "$tmp" && git init -q &&
 git apply --include=apps/api/src/modules/recovery/sources.py "$D/ops/all.patch" &&
 bash "$D/test.sh" "$W/test_recovery_workers.py" "$W/probe_ux5_open_gaps.py" qa/test_ux_v4_recovery.py)
```

- 分支 .artifacts/rev/r2-new-red.log 為 7 敗、10 未選、2 警告，exit 1。git diff --check origin/dev...HEAD 通過。
- 隔離副本 .artifacts/rev/r2-isolated.log 為 59 過、0 略過、2 警告，322.40 秒，exit 0。含 19 碼清單、查原及交接，新 7 例及既有拒收、授權異動、退款和交付復原。此結果只適用於含 OPS 單檔的副本。
- 本輪沒有變更正式產品、契約或 migration，未重跑 PG16 與前端。分支仍缺 sources.py 授權及實作，需 Supervisor 協調 UX5-OPS，並確認草稿與 Claude 獨審無衝突。待正式接回再跑同版回歸、獨審與 CI。保留 UX5-DELIVERY UC-08-B、M09 還原及外部驗收。

## 12/27 PR #655 正式分支接回 R2 與查原回執核對

沿用 Claude 對 292bfb02 及 fc09f01d 的退修清單與上述修前紀錄。共同基準 a301d025fe2fdd580435f43d5635fa2fc9989b36，本輪 fetch 的 dev 為 313f3a1fdd0eb69b8635773cbe96caff33ff767c，原 PR 與工作區均為 bfb340fbd531ef7b3b87a70c796d186cdc3736e2。接回後完整程式與驗證版為 **209ebdb49866a93d5f44e6c31722e0513491a7d1**。持久化契約補充版 a82a60263f03fc1037a071fc5e9a61daf4899daa 僅改文件。最終送審 SHA 由原卡 handoff 記錄。

- 對前節同 SHA256 的 ops/all.patch 使用 `git apply --check --include=apps/api/src/modules/recovery/sources.py`，再以相同 include 套用，兩步 exit 0。00b9937fd4d89a781dc728c85d029d86efb0e0d1 的來源物件從 a6f2287b7346d46575a8a719a360df4c91cc6f5b 變為 d1c408e8ac7f0056d0e8ec95856a5101192ba6c9，未重套測試。後續共用核對後為 f94759319932bbb52666f793b6f2dec02dff7c2b。
- 本輪在派工工作樹的 .artifacts/rev/ 保留以下輸出。以專案 .venv/bin/python 執行，前兩組修前測試使用 git archive 的隔離副本，正式回歸直接在本分支執行。

```bash
export PYTHON="$R/.venv/bin/python" PYTHONPATH=.:apps/api/src LONGHAO_ENV=test LONGHAO_SYNTHETIC_PROVIDERS=true LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
W=tests/modules/recovery
O=tests/modules/publication/test_ux5_outbox_recovery.py
run_tests() {
  "$PYTHON" -c 'import yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; raise SystemExit(pytest.main())' -v -p no:cacheprovider --tb=short "$@"
}
for rev in 313f3a1f bfb340fb; do
  tmp=$(mktemp -d)
  git archive "$rev" | tar -x -C "$tmp"
  git show f0936729:"$O" >"$tmp/$O"
  (cd "$tmp" && run_tests "$O")
done
tmp=$(mktemp -d)
git archive bfb340fb | tar -x -C "$tmp"
(cd "$tmp" && git init -q && run_tests "$W/test_recovery_workers.py" "$W/probe_ux5_open_gaps.py" -k 'publication_receipt or withdrawal_lookup_stop or publication_stop_investigation')
# 新增反例版 ebb6293af1592c4f15c1b93584157e6d51638937
run_tests "$O" "$W/test_recovery_workers.py" -k 'without_any_receipt or publication_receipt'
# 正式回歸
run_tests tests/modules/publication
run_tests "$W/test_recovery_workers.py" "$W/probe_ux5_open_gaps.py" qa/test_ux_v4_recovery.py
run_tests "$W/test_unknown_originals.py"
bash "$R/.artifacts/ux5-delivery-1227-26/frontend.sh" build ops
node --test --test-concurrency=1 tests/modules/publication/*.test.mjs
git diff --check origin/dev...HEAD
git grep -nE 'publisher_unknown.*local_bus_timeout|lookup\(original.id\).*accepted|publisher\.publish\(' -- workers/tasks/publication apps/api/src/modules/{recovery,publication}
git grep -nE 'workers.tasks.publication|publication_lookup' -- '*.py' '*.mjs'
```

| 退修或情境 | 修前實跑輸出 | 修正與核對位置 |
| --- | --- | --- |
| R1 逾期接手、逾時、還原及重建 ID | dev-worker.log 5 failed，exit 1。兩筆 publish 次數 2 != 1、TimeoutError、查送 (0,2) != (1,1)、重建 (2,0,1) != (1,1,0)。bfb340fb-worker.log 5 passed，exit 0。 | OutboxPublisher._lease、_deliver.prepare、mark_claimed、SendJournal.claim 與換票。完整套件保留五情境，模擬受理時提供原信封。另驗未 prepare 接手、連續鎖定與解鎖、還原缺階段、跨程序競爭。 |
| R2 19 碼及 7 個查原反例 | bfb-red.log 26 failed, 17 deselected，exit 1。probe:249 共 19 個 KeyError，workers:328 共 6 個 KeyError。workers:186 異租戶、異版、缺本機回執均誤為 succeeded，unavailable 為 False。 | RecoverySources._integration_rows 將有錯誤的 retry/dead_letter 列為可調查，明確拒收只保留既有追查。機器碼受格式和長度限制，舊自由文字只顯示狀態。查原及交接不送出事件。 |
| R2 草稿仍接受無佐證回覆 | no-proof.log 3 failed, 132 deselected，exit 1。字串與結構化回覆均 processed=1，人工查原亦誤報成功。 | ports.receipt_matches 由 _classify_lookup 與 _publication_lookup 共用，至少一份完整信封，所有可用副本須吻合。若本機字典存在卻缺鍵，仍拒絕確認。對照測試保留原斷言，實體 broker 讀回已存 JSON。 |
| R3 終局未送與在途未知 | 靜態核對，不涉及 migration | EventPublisherPort、RUNBOOK 及 publication-persistence-contract.md 明列終局排除延遲收件、跨 worker 持久去重與在途時維持未確認。 |

搜尋結果只餘 tasks.py:274 首送及 :374 權威確認未送後的換票補送。舊兩碼限定與直接以 accepted 判成功皆無命中。跨模組查原呼叫端包含 recovery 的 probe、test_recovery_workers、test_unknown_originals、ux5-governance-queues.test.mjs。前端 .artifacts/verify/build.txt、ops.txt 均 exit 0，治理 JSDOM 11 過 0 略過，含 S21.2 清單、權限及調查保留。a82a6026 的 pub-ui.log 32 過 0 略過，exit 0。未啟動瀏覽器或預覽服務。

額外呼叫端 unknown.log 在 209ebdb4 為 1 敗 3 過 0 略過，exit 1。test_unknown_originals.py:29 的 seed_unknown 只有 accepted，:81 預期 succeeded，實際 unknown。需保留查原授權、冪等、版本衝突及禁止重送斷言，並由合成 adapter 提供原件。

### 本分支完整執行結果

209ebdb49866a93d5f44e6c31722e0513491a7d1 的兩次 pytest 均 exit 0，各有 2 個依賴棄用警告。與 bfb340fb 比對，本輪未刪減測試斷言。

| 日誌 | 通過 | 失敗 | 略過 | 分項 |
| --- | ---: | ---: | ---: | --- |
| publication.log | 240 | 0 | 0 | 386.62 秒。outbox 118、PG 組裝 24、PG 復原 37、宿主 9、PG store 2、HTTP 11、F1–F7 17、UAT 17、UI 4、更正 1。含撤回、更正、撤銷、簽章重放。 |
| recovery.log | 59 | 0 | 0 | 349.38 秒。test_recovery_workers 17、probe 26、qa 16。19 碼與 7 例均通過，包括清單、明細、查原、調查交接、拒收不新開案及人工查原不重送。 |

PG 使用 pgserver 的 PostgreSQL 16.2，正式 database/migrations 加上 M08/001_publication.sql 與 ux-v5/delivery/publication-persistence.sql 提案，無 migration 變動。上述 240 項內含 test_pg16_* 14、test_physical_send_journal* 8、名稱含 cross_process 的 5 項，計數有重疊。跨還原 DB、重建事件 ID 與多程序共用登記的合成發送次數斷言均通過。git diff --check 通過。

以本次 release 的 control_plane.infra.review_source 對程式版唯讀預檢，代入本卡原 generation、分支、SHA 與角色，_source_independent 及 task_is_dispatch_eligible_for_agent 對 Claude 皆 True。候選區間署名為 Antigravity2、Codex2，未把 Claude 讀取紀錄視為實作。外部草稿無單獨作者簽名，原生資格判定限於可核對的 Git 與任務紀錄。額外舊測試仍待 Supervisor 協調單檔寫入範圍，未正式交審。保留 PR #655 同版獨審、CI 與合併。母卡 UX5-DELIVERY 的 UC-08-B、M09 還原、正式 broker 接線與全部外部驗收仍待完成。合成 provider 與 JSDOM 未涵蓋外部服務或實機。

## PR #655 兩輪退修與最後一個查原替身

共同基準 `a301d025fe2fdd580435f43d5635fa2fc9989b36`，本輪起點 `733c46d9a736f3f4490c8a7af9e2ee7dc02a83a6`，fetch 時 dev 為 `b6992408679d51a9e47a35047500277d441da1b7`。本機、遠端及 PR 起點一致。派工工作樹只有 Codex2 在寫入，既有 apps/admin/node_modules 連結未納入提交。本輪測試版 `704b9952e368108da59e72be82fd0ed8446c6920` 只改 tests/modules/recovery/test_unknown_originals.py。正式查原、LegendFlow、原斷言、資料表、API 與畫面均無變動。

### Claude 獨審逐項核對

下表整合前文的修前輸出與修後行為。第一輪針對 292bfb02，第二輪針對 fc09f01d。F5 和 R1 的交集是「解鎖時是否已有占用」，R1 的重現與修正邊界以第二輪 A–E 和 d08a4ff6 為準，取代初版用嘗試次數判斷的說明。

| 項目 | 修前反例 | 修正位置與驗證結果 |
| --- | --- | --- |
| F1 | 查原拋 URLError 等例外，12 輪仍 leased 且擋住同批撤回 | tasks.py 的 _deliver 保留待查狀態，查詢例外計次。test_poison_lookup_exception_does_not_block_later_withdrawal 驗 5 次查詢後轉人工，原件只送一次，撤回成功。另驗 publish 例外與 BaseException 中斷。 |
| F2 | 還原兩庫共用舊票或同 worker ID 接手，舊回覆可使兩方都送 | send_journal.py 的 reclaim_for_confirmed_resend 用票據 CAS，verify_send_ticket 與 _require_lease 核對當次租約與送出票據。雙庫、同 worker 與跨程序競爭各只送一次。 |
| F3 | 逾時後刪 m08_started，舊版補列再送 | SendJournal.claim 要求已有占用時缺列即停止。test_deleted_started_claim_while_db_attempted_halts_as_contradiction 與 PG16 反例均驗矛盾死信，沒有補送。 |
| F4 | G3 缺正式發布件，OPS 舊替身造成錯誤死信，S21.2 查無原件 | probe 的 _create_formal_publication_outbox_event、test_recovery_workers.py 的 publication 與治理 JSDOM 補合法事件、登記及信封。G3 保留 retry/publisher_unknown，人工查原及交接不重送。最後一個替身另見下節。 |
| F5 | 首次 claim 前鎖定，解鎖後仍反覆查原至死信 | tasks.py 區分占用前錯誤，首次未接手查 0 送 1。RUNBOOK 說明寫入時無登記及首次上線舊件須先盤點，不能自動補送。 |
| R1 A–E | 從未占用的事件在接手遇鎖後被誤判矛盾，批次 8 件中 3 件轉死信 | _lease、prepare 區分須查原與已占用，mark_claimed 在成功占用後才記錄。test_preclaim_interleavings A–D 解鎖後各先查 1，確認未送才送 1。test_preclaim_batch_lock_takeover 的 8 件各送 1，接手 3 件先查原。PG16 覆蓋 A。占用後遺失登記仍按 F3 停送。 |
| R2 | 逾時後轉查詢不可用、信封不合或登記上鎖，案件從人工佇列消失 | sources.py 的 _integration_rows 保留原因。test_publication_stop_investigation 逐項核對 19 碼可列出、開啟與交接，明確拒收不新開案。_publication_lookup 與 worker 共用 receipt_matches。 |
| R3 F | 在途仍可能受理卻回 confirmed_not_sent，兩個 worker 可各呼叫一次 | ports.py、RUNBOOK、publication-persistence-contract.md 均要求終局未送與 broker 按 event_id 持久去重。無法排除在途須回 unconfirmed。違約替身仍可呼叫兩次，正式 broker 尚未接線。 |

### 查原替身與同類呼叫端

專案 .venv 啟用後執行 `PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/recovery/test_unknown_originals.py`。733c46d9 加 --tb=short，exit 1，1 敗 3 過 0 略，原第 81 行預期 succeeded 卻得到 unknown。seed_unknown 的 publication 分支給出 accepted，沒有可供比對的原信封。704b9952 使用 `Mock(is_fake=True, envelopes={uid: event.envelope()})` 後 exit 0，9 過 0 略，2 個依賴棄用警告。新測試經正式 HTTP query_original，分別移除原件或改變 tenant_id、aggregate_id、aggregate_version、event_type。五例的案件與查詢皆維持 unknown，無 provider_ref，查 1 送 0。

全庫搜尋 `git grep -n publication_lookup -- '*.py' '*.mjs'` 及直接 return、return_value、lambda 回 accepted 的替身。recovery 的 test_recovery_workers、probe_ux5_open_gaps、ux5-governance-queues 使用 LocalEventBus。test_unknown_originals 的併發回覆也共用 seed_unknown。publication 的 test_ux5_outbox_recovery、test_ux5_postgres_recovery 直接受理屬 publish 回覆，無佐證的查原只用於拒絕案例。LegendFlow 的 publication_lookup_failed 是快照錯誤碼。未發現其他把無原件的 accepted 當成 M08 查原成功的替身。tasks.py 仍只有首送及確認未送後換票兩處 publisher.publish。

### 本輪依序回歸

704b9952 啟動窄測與 recovery，執行期間 230767a11c67493a390f99872bc32cdb961cfd5f 僅補本文件。後續 probe、publication 與 JSDOM 在 230767a1 執行。使用專案 .venv 的 Python 3.12.3、pytest 9.2.0，完整命令如下。R 指向主工作區，只使用既有依賴和離線前端腳本。

```bash
export PATH="$R/.venv/bin:$PATH" LONGHAO_ENV=test LONGHAO_SYNTHETIC_PROVIDERS=true LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.:apps/api/src
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/recovery/test_unknown_originals.py
run_regression() {
  python3 -c 'import yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; raise SystemExit(pytest.main())' -v -rs --tb=short "$@"
}
run_regression tests/modules/recovery
run_regression tests/modules/recovery/probe_ux5_open_gaps.py
run_regression tests/modules/publication
PYTHON=$(which python3) bash "$R/.artifacts/ux5-delivery-1227-26/frontend.sh" build ops
git diff --check origin/dev...HEAD
```

| 輸出 | 通過 | 失敗 | 略過 | 退出碼 | 範圍 |
| --- | ---: | ---: | ---: | ---: | --- |
| .artifacts/rev/unknown.log | 9 | 0 | 0 | 0 | 含於下一列，不重複加總 |
| .artifacts/rev/recovery.log | 877 | 0 | 19 | 0 | 896 項。僅限 hosted 的治理 migration 1、持久化 10、還原演練 8 略過，M08 目標零略過 |
| .artifacts/rev/probe.log | 26 | 0 | 0 | 0 | 另指定非預設檔名，含 G3、19 碼調查交接 |
| .artifacts/rev/publication.log | 240 | 0 | 0 | 0 | 含 PG16、實體檔、跨程序、撤回、更正、簽章撤銷及前述 F1–F5、R1 |
| .artifacts/verify/build.txt、ops.txt | 11 | 0 | 0 | 0 | 建置成功，node --test --test-concurrency=1 tests/modules/recovery/ux5-governance-queues.test.mjs，含 S21.2 |

四組 pytest 各有 2 個依賴棄用警告。上表僅為本機結果。最終文件提交後的 SHA、推送後 PG16 與跨程序重跑結果及 PR #655 的 CI 連結由本卡交接記錄追蹤。733c46d9 的 72 項不計入新版。候選提交的 LLM-Agent 為 Antigravity2、Codex2，Claude 兩筆本卡紀錄均為 reviewer 退修。第 26 輪 worker 與 OPS 補丁沒有單獨署名，未見 Claude 實作紀錄。以 release 原生來源檢查複核送審資格。

此處只交 UX5-DELIVERY-DEV-19 的 M08 開發成果。合併後由 UX5-DELIVERY 接回 UC-08-B，保留 UX5-FOUNDATION、UX5-RESEARCH 相依、正式 broker 終局查原及 event_id 去重、M09 G18 還原複驗與母卡外部驗收。未登錄母卡驗收。

## T1 跨程序排程退修（PR #655，Claude 獨審）

前版 a58c3e6b4f98b9075b4e88b3d60929f99e77224e → 測試修正 968d96a579acf196627f6d9a3829fde0e96d1204。與 origin/dev 0e49e6dcca755b2a976b2686511a961b0ecb9663 的共同基底為 a301d025fe2fdd580435f43d5635fa2fc9989b36。後續只補本證據，交審 SHA 見同卡 handoff。

| Finding／驗收 | test_ux5_outbox_recovery.py 修改與正式路徑 | 舊版 → 修正版 |
| --- | --- | --- |
| T1a／6、7 | _spawn_race_worker 在第一次 OutboxPublisher.run_once 未完成後，依 event_id 等實體 broker 提交原件，再推進假時鐘查原。等待上限 10 秒，直接讀取不增加 lookup 次數。 | 送出延遲時 retry → 雙方 published，三個不同 PID，publish 一次 |
| T1b／6、7 | _BarrierBroker.lookup 保留兩方同票首查，p1 通過 verify_send_ticket 進入 publish 後才交還 p2 已取得的舊答案。p1 等 p2 首輪 reclaim_for_confirmed_resend 結束才寫入。後續查無原件只回 unconfirmed，p2 等原件再查。旗標有 10 秒上限。 | 送出兩次 → 一次，雙方 published、三個不同 PID、無殘留錯誤。移除票據核對仍抓得到 F2 |
| 1–5、8、10 | 沿用上文重現與產品修復，本輪限測試與證據。未變更產品、契約、資料表、畫面或設定。 | 保留 UC-08-B、正式 broker 終局查原與 event_id 去重、M09 G18 和母卡驗收 |
| 9 | 同版必要 CI 與 Claude 複審待候選流程。ci.yml 無 quick-checks，依 candidate-lifecycle.md 在本機驗證後交審。 | 本機結果不等同外部驗收或合併 |

### 延遲與 F2 反證

以下於兩版各執行延遲矩陣。僅在暫存測試副本對 a 的 publish 入口與 b 的 verify_send_ticket 成功返回後注入延遲。修正版 b 在驗票後也會走共用 publish。每列兩案、零略過、116 deselected。

```bash
export PATH="$PWD/../../../../.venv/bin:$PATH" LONGHAO_ENV=test LONGHAO_SYNTHETIC_PROVIDERS=true LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH=.:apps/api/src:tests/modules/publication
T=tests/modules/publication/test_ux5_outbox_recovery.py
D=.artifacts/t1/tests
mkdir -p "$D"
ln -sf "$PWD/tests/modules/publication/conftest.py" "$D/conftest.py"
for delay in 0 0.05 0.3; do
sed -e "/^class _SharedBrokerFile:/,/^def _file_m08/ { /    def publish(/a\        time.sleep($delay)
}" -e "/^    broker = _BarrierBroker/i\    verify = journal.verify_send_ticket\n    def delayed(claim):\n        verify(claim)\n        time.sleep($delay)\n    journal.verify_send_ticket = delayed" "$T" > "$D/test_delay.py"
python3 -B -m pytest -q --tb=short "$D/test_delay.py" -k 'cross_process_physical or cross_process_stale'
echo delay=$delay exit=$?
done
```

| 秒 | a58c3e6b | 968d96a5 |
| --- | --- | --- |
| 0 | 2 passed，exit 0 | 2 passed，exit 0 |
| 0.05 | 2 failed，exit 1，retry != published、2 != 1 | 2 passed，exit 0 |
| 0.3 | 2 failed，exit 1，retry != published、2 != 1 | 2 passed，exit 0 |

修正版反證在獨立 pytest 程序及 spawn 子程序內，僅移除正式 reclaim 函式的舊票判斷與 UPDATE 票據條件，保留 verify_send_ticket 與其他檢查。產品檔案未變更。

```bash
cat "$T" > "$D/test_mutant.py"
cat >> "$D/test_mutant.py" <<'PY'

import inspect, textwrap
from modules.publication import send_journal
src = textwrap.dedent(inspect.getsource(SendJournal.reclaim_for_confirmed_resend))
src = src[:src.index("        if current_ticket !=")] + src[src.index("        if confirmed:"):]
src = src.replace(" AND ticket=? AND confirmed=0", " AND confirmed=0").replace("event_hash, claim.ticket),", "event_hash),")
exec(src, vars(send_journal))
SendJournal.reclaim_for_confirmed_resend = send_journal.reclaim_for_confirmed_resend
PY
python3 -B -m pytest -q --tb=short "$D/test_mutant.py" -k cross_process_stale
```

輸出為 `assert pub_calls == 1 and lkp_calls >= 2`、`E assert (2 == 1)`，1 failed、117 deselected、0 略過、exit 1，符合反證預期。

### 全套回歸

同上環境，968d96a5 執行 `python3 -m pytest -q -rs --tb=short tests/modules/publication`，輸出 `240 passed, 2 warnings in 159.50s`，0 失敗、0 略過、exit 0。含 PG16、跨程序、撤回、更正及簽章撤銷。兩則為 FastAPI 相依套件棄用警告。僅使用合成 broker，本輪未重跑 recovery 與治理 JSDOM。另執行 `git diff --check origin/dev...HEAD` 通過。
