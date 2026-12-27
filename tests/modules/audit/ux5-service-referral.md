# DEV-FIX-3B722C232DAB7D9C｜服務案重大缺失轉稽核改善流程的接收、分流與狀態回讀

接回位置：
- 原卡：**UX5-SERVICE**（[UX5-SERVICE.md](../../../project/ux-v5-workpackets/UX5-SERVICE.md) `UC-14-D` 第 6 步與正常完成說明）
- 差異表接回行：[ux5-service-difference-table.md](../service_cases/ux5-service-difference-table.md#L33) 第 33 行（D-6 保留重開與改善關聯）、第 90 行（改善原因能回到制度）、第 101 行（D-6 重大缺失轉改善案）
- 稽核對應：**UX5-AUDIT**（[UX5-AUDIT.md](../../../project/ux-v5-workpackets/UX5-AUDIT.md) `UC-20-B`、`UC-20-C`）
- 接線契約提案：[service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md)
- PR：#677（`antigravity/dev-fix-3b722c232dab7d9c` → `dev`）

本卡**不**登錄 `UX5-SERVICE` 的驗收，**不**宣稱 HTTP、事件、資料表或畫面已接通，也**未修改** `UX5-SERVICE` 原候選、`service_cases`、`audit/service.py`、`api/*`、`events/*`、`apps/admin/*` 與共用宿主／migration 檔案。

## 1. 基準與缺口重現

- 起始基線：`origin/dev` `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`（分支 `antigravity/dev-fix-3b722c232dab7d9c`）。
- 第一輪候選 SHA：`f852c64d17f4f43912cd93136b4b4234e9ef2f70`（Codex2 第一輪退修 F1–F6，見第 2 節）。
- 第二輪候選 SHA：`9e27f2e08728f87e09577137562cb9e69bedffba`（Codex2 第二輪退修 2 項：直呼 `CommandBus` 重播／綁鍵／即時 UC-20-C 回讀、來源無效資料投影 `502` 待查，見第 2.1 節）。
- 第三輪候選 SHA：`093725b59240f14e60b6f2ff8206d6c59b8d1a71`（Codex2 第三輪退修 3 項：同批重複事件 ID 衝突／去重、必要 `restricted` 旗標缺漏、來源邊界 `action`/`source_event_id_origin` 型別與 `occurred_at` UTC 越界，見第 2.1 節）。
- 第四輪修正基底：`093725b59240f14e60b6f2ff8206d6c59b8d1a71`（本機以普通 commit 疊加，無 rebase/amend/force push；確切 Round 4 SHA 見 PR #677 head 與 `handoff`）。
- 以正式 M13 `ServiceCaseService` 建立申訴案、執行 `escalate_service_case` 與完整 `draft -> approve -> send -> worker -> receipt -> resolve -> reopen_service_case` 後核對（`test_gap_reproduction_m13_escalation_and_reopen_have_no_existing_m14_entry`）：
  1. `AuditService` 公開方法無任何服務案轉介接收、分流或查詢入口。
  2. `events/registry.json` 的 `support.case_escalated.consumers` 僅為 `["M13"]`（無 `M14`）；亦無 `support.case_reopened` 或 `audit.service_referral_changed`。
  3. 裸 `internal_auditor` 呼叫 M13 `get_service_case` 遭拒（`403 forbidden`）；`M13ServiceCaseQueryAdapter` 不自行補權，忠實轉拋 `403 AUDIT_SERVICE_SOURCE_FORBIDDEN`。
  4. M13 `get_service_case` 的 `SlaEvent.to_api()`（`domain.py:548-557`）省略 `id`、`case_version`、`evidence_asset_ids`；`escalate_service_case`（`service.py:1172-1178`）建立 `SlaEvent` 時也未寫入 `evidence_asset_ids=[context_asset_id]`；案件層 `handoff_context_asset_id` 每次轉交會覆寫（`service.py:1164`）且僅回給指定專責處理者（`service.py:595`）。
- 已併入契約提案：[service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md) 第 2–7 節。

## 2. Codex2 第一輪退修（F1–F6）逐項修復紀錄（`AI_COLLABORATION_GUIDE.md` §0.7）

第一輪候選：`f852c64d17f4f43912cd93136b4b4234e9ef2f70`（base `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`）。

| Finding | 原始碼依據與修改位置 | 舊版重現（`f852c64d`）→ 修正版結果 | 命令、退出碼與測試證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **F1** 受限判定後仍輸出自由文字 | `service_referral.py`：`_RESTRICTED_DECISION_ALLOWLIST`、`_RESTRICTED_DECISION_PLAN_ALLOWLIST`、`_RESTRICTED_HISTORY_ALLOWLIST`、`_RESTRICTED_HISTORY_PLAN_ALLOWLIST`、`_project_restricted_decision`、`_project_restricted_history`、`_view` | 舊版：`billing → escalate_restricted → reject/accept` 後，回應、`read_referral`、`list_referrals`、`list_referrals_for_finding`、`inspect_case_referrals` 均含 `F1_REJECT_MARKER`／`F1_ACCEPT_MARKER`（probe `{'reject_leaks': True, 'accept_leaks': True}`）→ 修正版：內部 `agg.state` 保留判定理由；所有對外投影（含重播、未受派讀者、受派讀者、反查缺失與稽核紀錄）僅輸出白名單欄位且不含任何自由文字標記 | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_service_referral.py`（29 passed, exit 0）；案例 `test_restricted_sla_event_exposes_only_neutral_status_and_redacts_decisions_and_history`、`test_accept_links_existing_finding_...`（非受限正例） | UI 端受限渲染待寫入權釋出後依契約接線 |
| **F2** 來源事件快照不穩定與 `handoff_context_asset_id` 錯配 | `service_referral.py`：`ServiceReferralSourceEvent`（區分 `case_version` 與 `observed_case_version`）、`SOURCE_EVENT_ID_ORIGINS`、`M13ServiceCaseQueryAdapter.list_case_events`、`_normalize_source_event`、`_sanitize_candidate`、`_view`；`service-referral-contract.md` §2/§6 | 舊版：申訴 `escalate`（v2）收件後再 `resolve_and_reopen`（v5）重送得 `(409, 'AUDIT_REFERRAL_PAYLOAD_CONFLICT')`，且案件層 `handoff_context_asset_id` 被套至歷次轉交 → 修正版：`observed_case_version` 保留首次觀測值並排除於指紋；不套用 `handoff_context_asset_id`；`source_event_id_origin` 永久保留於轉介；真實事件內容變更與事件級 `case_version` 變更仍回 `409`；契約補齊 `service_referral_event_alias` 切換防重方案 | 同上（29 passed, exit 0）；案例 `test_source_snapshot_stable_across_case_progression_repeated_escalations_and_readers`、`test_receive_referral_from_real_m13_escalation_and_reopen` | M13 尚未公開 `SlaEvent.id`、事件級 `case_version` 與 `evidence_asset_ids` |
| **F3** 捕捉 412 未綁定新冪等鍵、`receive` 重播不一致與 `accept` 重播回過期缺失狀態 | `service_referral.py`：`ServiceReferralService._receive_key_bindings`（leaf `_binding_lock`）、`receive_referral`、`initial_snapshot`、`accept_referral`、`reject_referral` | 舊版：`K1` 收 A → `reject` → `K1` 回 `(1, 'pending_triage')`、`K2` 回 `(2, 'rejected')`，且 `K2` 收 B 竟建立成功；`accept` 同鍵重播回過期 `'open'` → 修正版：`K1`/`K2` 一致回原 `v1 pending_triage`（保留首次 `observed_case_version`）；`K2` 改送 B（含並行落敗鍵與直呼 `CommandBus`）均回 `409 IDEMPOTENCY_PAYLOAD_CONFLICT` 且零變動；`accept`/`reject` 重播一律重讀 `_view(agg.state, actor)` 取得即時 UC-20-C 缺失狀態 | 同上（29 passed, exit 0）；案例 `test_idempotency_key_binding_after_triage_and_live_uc20c_accept_replay`、`test_dedup_replay_payload_conflict_and_concurrent_intake` | 跨程序持久化綁定待 PG `core.idempotency_receipt`／migration 接線 |
| **F4** 移除補權函式、統一權威來源驗證 | `service_referral.py`：刪除 `m13_staff_read_context`、移除 `M13ServiceCaseQueryAdapter(context_factory=...)`、`_RECEIVE_SCHEMA`、`_handle_receive` 強制呼叫 `_load_source_event`、`_fetch_case` 核對 `data["tenant_id"]` | 舊版：`m13_staff_read_context` 固定補 `service_supervisor`；直呼 `CommandBus` 可寫入偽造事件（probe `{'direct_bus_fabricated_created': True}`）→ 修正版：正向測試改採真實雙角色合成 `Principal`；保留裸內稽 `403` 拒絕測試；直呼 `CommandBus` 查無事件 `404`、內容/摘要/解遮罩不符 `409`、欄位無效 `422` 均零寫入；上游 `tenant_id` 不符回 `403 AUDIT_TENANT_MISMATCH` | 同上（29 passed, exit 0）；案例 `test_gap_reproduction_...`、`test_direct_bus_verifies_authoritative_source_and_handles_malformed_m13_and_cross_tenant`、`test_cross_tenant_auditor_isolated_with_zero_mutation` | M13 目的限定內稽唯讀埠待 M13 實作 |
| **F5** 500/502/429 來源故障未待查 | `service_referral.py`：`_is_source_unavailable`、`_load_source_event`、`M13ServiceCaseQueryAdapter._fetch_case`、`inspect_case_referrals` | 舊版：`PlatformError(502, 'AUDIT_SERVICE_SOURCE_UNAVAILABLE', retryable=True)` 時 `inspect_case_referrals` 直接拋 `502` → 修正版：`TimeoutError`/`OSError`/`DependencyUnavailableError`/`500`/`502`/`503`/`504`/retryable `429` 均回 `source_status="pending_verification"`、`candidates=None`、`no_finding_confirmed=False` 並保留既有轉介、零新增；`403`/`404` 錯誤不吞掉 | 同上（29 passed, exit 0）；案例 `test_source_timeout_and_failure_keep_pending_without_creating_referral_or_claiming_no_findings`、`test_inspect_does_not_swallow_403_or_404_source_errors` | HTTP／UI 顯示狀態待接線 |
| **F6** 契約提案補齊 M13 缺口、事件對應與 S14 服務人員讀回接點 | [service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md) §2、§4.2、§5、§6、§7 | 舊版：漏記 `service.py:1172` 未寫 `evidence_asset_ids`、`support.case_escalated` 缺 `sla_event_id` 對應，及 7 個端點均限內稽導致 S14 無接點 → 修正版：明列 `service.py:1164/1172-1178` 與 `domain.py:529-557`、`support.case_escalated.v1.schema.json` 與 `SlaEvent.id` 對應、S14 服務人員讀回方案 A/B 與中性白名單及待決事項，並更新 DDL 與 `service_referral_event_alias` | `python3 scripts/validate_docs.py`（exit 0）；`python3 scripts/validate_contracts.py`（exit 0） | 共用檔案由 `UX5-OPS`、`UX5-RESEARCH` 持有，本卡不修改 |

### 2.1 Codex2 第二輪退修（Round 2 `9e27f2e0` → Round 3）逐項修復紀錄

第二輪候選：`9e27f2e08728f87e09577137562cb9e69bedffba`（base `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，PR #677）。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`9e27f2e0`）→ 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Round 2 #1（高）** F3/F4 直呼 `CommandBus.execute` 重播不符合契約 §3 | `service_referral.py`：`_validate_claimed_source`、`_receive_key_bindings`（擴充儲存 `cmd_fingerprint`）、`ServiceReferralService.__init__`（註冊 handler 後掛接 `self.bus.execute = self._execute_on_bus`）、`_require_referral_command_access`、`_execute_receive_command`、`_execute_triage_command`、`receive_referral`/`accept_referral`/`reject_referral`（統一委派 `self.bus.execute`）；`service-referral-contract.md` §3。未修改共用 `longhao_platform/bus.py` 或 `store.py` | 舊版（`9e27f2e0`）最小回歸與 probe：`K1(A) → K2(A)` 拋 `412 STALE_AGGREGATE_VERSION` → `K2(B)` 竟建立成功；來源 `A` 改 `reason_code="changed"` 後原 `K1` 回 `replayed=True`；`ACCEPT` 直呼在 `plan.remediate + plan.review("close")` 後重播仍回 `'open'` → 修正版：`K1(A) → K2(A)` 回原 `v1 pending_triage`（`replayed=True`）並綁 `K2`，`K2(B)` 直呼／wrapper 均回 `409 IDEMPOTENCY_PAYLOAD_CONFLICT` 零變動；來源 `A` 變動後原 `K1` 回 `409 AUDIT_REFERRAL_PAYLOAD_CONFLICT` 零變動；`ACCEPT` 直呼與 wrapper 重播皆即時讀回 `'closed'`；含混用、6 執行緒並行與零變動反例 | 修正前：`PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_service_referral.py -k "test_direct_bus_replay_key_binding_source_conflict_and_live_uc20c_readback or test_inspect_treats_invalid_source_data_and_projection_502_as_pending_without_swallowing_403_404"`（2 failed, exit 1，於 `9e27f2e0`）；修正後：`test_ux5_service_referral.py` 31 passed (7.72s, exit 0)；`tests/modules/audit` 366 passed / 7 skipped (805.59s, exit 0)；案例 `test_direct_bus_replay_key_binding_source_conflict_and_live_uc20c_readback` | 繞過 `CommandBus` 直接呼叫 `InMemoryAtomicStore.execute` 非受支援入口（已於契約 §3 註明）；跨程序持久化綁定仍待 PG `core.idempotency_receipt`／migration 接線 |
| **Round 2 #2（中）** F5 來源無效資料與投影 `502` 未納入待查 | `service_referral.py`：`_require_nonblank`（支援 `status`/`code`）、`M13ServiceCaseQueryAdapter.list_case_events`（驗證 `occurred_at` 時間格式且保留原始字串供 `derive_m13_event_id`、驗證 `target_queue`/`restricted`/`reason_code`）、`_normalize_source_event`（`restricted` 型別檢查與來源模式 `502`）、`_sanitize_candidate`（核對 `expected_case_id`、`restricted`、`reason_code`、`evidence_asset_ids`、`target_queue`）、`inspect_case_referrals`（將 `list_case_events`、序列檢查與 `_sanitize_candidate` 全部納入 `try`） | 舊版（`9e27f2e0`）：`_BadM13Stub` 回 `events=[{"action":"reopened","occurred_at":"invalid","restricted":false,"reason_code":"test"}]` 時，`M13ServiceCaseQueryAdapter → inspect_case_referrals` 直接於 `_sanitize_candidate → _normalize_timestamp` 拋出 `502 AUDIT_SERVICE_SOURCE_INVALID` → 修正版：涵蓋 adapter 驗證與直返無效 `ServiceReferralSourceEvent` 之投影 `502` 均回 `source_status="pending_verification"`、`no_finding_confirmed=False`、`candidates=None`、`error_code="AUDIT_SERVICE_SOURCE_INVALID"`、`retryable=False` 並保留既有轉介、零寫入；`receive_referral` 仍拋 `502`；`403`/`404`/`AUDIT_TENANT_MISMATCH` 絕不吞掉 | 同上（修正前 2 failed, exit 1；修正後 `test_ux5_service_referral.py` 31 passed, exit 0；`tests/modules/audit` 366 passed / 7 skipped, exit 0）；案例 `test_inspect_treats_invalid_source_data_and_projection_502_as_pending_without_swallowing_403_404` | HTTP／UI 呈現 `pending_verification` 狀態待寫入權釋出後依契約接線 |

#### Codex2 第三輪退修（Round 3 `093725b5` → Round 4）逐項修復紀錄

第三輪候選：`093725b59240f14e60b6f2ff8206d6c59b8d1a71`（base `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，PR #677）。前輪直呼 bus K1/K2、即時 `closed` 與 invalid 時間字串案例均已通過。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現（`093725b5`）→ 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Round 3 #1（高）** 同批重複事件 ID 未檢查衝突，`get_source_event` 直取第一筆 | `service_referral.py`：`M13ServiceCaseQueryAdapter.list_case_events`（新增 `seen_events`／`non_eligible_ids`、`immutable_key` 以 `normalized_occurred_at` 比較不可變內容，衝突拋 `502 AUDIT_SERVICE_SOURCE_INVALID`、完全相同去重；`seen_ordinals` 僅於 `raw_event_id is None` 時遞增）、`_candidate_immutable_key`、`_dedup_candidates`、`inspect_case_referrals`（涵蓋直返 `ServiceReferralSourcePort`）；`service-referral-contract.md` §3。`get_source_event` 委派 `list_case_events`，先完整驗批再回傳 | 舊版（`093725b5`）probe 與回歸：`events=[row, dict(row, reason_code="different")]` 實得 `inspect=('available', 2, None)`、`receive=('OK', 1, 'synthetic')`、`mutated=True`；新增回歸失敗於 `AssertionError: reason_diff ('available' != 'pending_verification')` → 修正版：涵蓋理由不同、反序、`restricted` 不同與反序、`action`/`occurred_at`/`case_version`/`evidence_asset_ids`/`target_queue` 差異、大小寫 UUID 碰撞、非目標列共用顯式 ID 與直連來源埠衝突，全部查詢回 `pending_verification`／`candidates=null`／`error_code=AUDIT_SERVICE_SOURCE_INVALID`／`retryable=false` 並保留既有轉介、收件 `502` 零寫入；完全相同重複列（含等價 `+08:00` 時間字串與受限中性列）去重為 1 筆；無 `id` 列維持 `derived_query_shim` 兩筆區分 | 修正前：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_service_referral.py -k "test_duplicate_source_event_id_in_batch or test_missing_restricted_flag or test_invalid_action_origin_types_and_utc_overflow"`（3 failed, 10.67s, exit 1，於 `093725b5`）；修正後：`test_ux5_service_referral.py` 34 passed (22.66s, exit 0)；`tests/modules/audit` 369 passed / 7 skipped (940.34s, exit 0)；案例 `test_duplicate_source_event_id_in_batch_rejects_conflicts_and_deduplicates_exact_matches` | 顯式 `SlaEvent.id` 屬提案支援路徑；現行 M13 仍走 `derived_query_shim` |
| **Round 3 #2（高）** `row.get("restricted", False)` 將缺漏當成非受限 | `service_referral.py`：`M13ServiceCaseQueryAdapter.list_case_events`（移除預設值，改為 `if "restricted" not in row or not isinstance(row["restricted"], bool): raise PlatformError(502, "AUDIT_SERVICE_SOURCE_INVALID")`）；`service-referral-contract.md` §2/§3 | 舊版（`093725b5`）probe 與回歸：刪除 `row["restricted"]` 實得 `inspect=('available', 1, None)`、`receive=('OK', 1, 'synthetic')`、`mutated=True`；新增回歸失敗於 `AssertionError: missing ('available' != 'pending_verification')` → 修正版：缺漏鍵與 `restricted=None` 均回 `pending_verification`／`candidates=null`／`error_code=AUDIT_SERVICE_SOURCE_INVALID`／`retryable=false`，不含 `synthetic`、保留既有轉介，收件 `502` 零寫入；明確 `restricted=False`／`True` 正例皆正常通過且受限列不漏秘密文字 | 同上（修正前 3 failed, exit 1；修正後 `test_ux5_service_referral.py` 34 passed, exit 0；`tests/modules/audit` 369 passed / 7 skipped, exit 0）；案例 `test_missing_restricted_flag_is_pending_and_rejected_while_explicit_bools_succeed` | M13 現行 `domain.py:552` 固定輸出 `restricted`；HTTP／UI 待寫入權釋出後接線 |
| **Round 3 #3（中）** F5 同類無效來源漏網（`action=[]`/`null`、`occurred_at` UTC 越界、非字串型別） | `service_referral.py`：`M13ServiceCaseQueryAdapter._fetch_case`（驗證 `tenant_id` 型別）、`list_case_events`（`raw_action`／`raw_actor_id` 型別先驗再查 `ELIGIBLE_ACTIONS`）、`_normalize_timestamp`（捕捉 `astimezone(UTC)` 之 `OverflowError`/`ValueError`）、`_normalize_source_event`（`source_event_id_origin`/`action` 先驗 `isinstance(..., str)` 並補 `target_queue` 型別檢查）、`_sanitize_candidate`（`source_event_id_origin`/`action` 先驗 `isinstance(..., str)`）、`list_referrals`（`state` 先驗字串）；`service-referral-contract.md` §3 | 舊版（`093725b5`）probe：`action=[]` 查詢／收件皆拋 `TypeError: unhashable type: 'list'`、`action=null` 得 `('available', 0, None)`／`404`、`occurred_at="0001-01-01T00:00:00+08:00"` 皆拋 `OverflowError: date value out of range`；新增回歸失敗於 `service_referral.py:288 TypeError` → 修正版：adapter 與直連來源埠對 `action=[]`/`{}`/`null`/缺漏/空字串/空白/`int`/`bool`、`source_event_id_origin=[]`/`{}`/`null`、`occurred_at` 最小/最大 UTC 越界、`actor_id`/`target_queue`/`tenant_id` 非字串型別、`restricted=None` 統一查詢 `pending_verification`／`candidates=null`／`retryable=false` 並保留既有轉介、收件 `502` 零寫入；直接匯流排 claimed `source` UTC 越界回 `422`；合法非目標動作（`started`/`met`/`breached`）仍略過；`403`/`404`/`AUDIT_TENANT_MISMATCH` 仍傳出 | 同上（修正前 3 failed, exit 1；修正後 `test_ux5_service_referral.py` 34 passed, exit 0；`tests/modules/audit` 369 passed / 7 skipped, exit 0）；案例 `test_invalid_action_origin_types_and_utc_overflow_handled_at_source_boundaries` | HTTP／UI 呈現 `pending_verification` 狀態待寫入權釋出後依契約接線 |

## 3. 驗收對照（Round 4 完整狀態）

全部案例位於 [test_ux5_service_referral.py](test_ux5_service_referral.py)，使用真實 M13 `ServiceCaseService` 與真實 M14 `AuditService`（僅替換時鐘與外部供應者；正向整合測試採真實雙角色合成 `Principal`，無任何補權 helper）。**新增／更新測試 34 項全數通過、0 敗、0 略、0 xfail。**

| 驗收項 | 對應測試與檔案 | 結果 | 未驗項／限制 |
| --- | --- | --- | --- |
| 正式 M13 申訴轉交與重開可建立轉介並保留欄位 | `test_gap_reproduction_...`、`test_receive_referral_from_real_m13_escalation_and_reopen`、`test_missing_restricted_flag_is_pending_and_rejected_while_explicit_bools_succeed` | PASS | M13 現行 `get_service_case` 缺 `SlaEvent.id`、`case_version`、`evidence_asset_ids` |
| 同租戶同來源事件重送／並行只有一筆，同鍵異內容拒絕 | `test_dedup_replay_payload_conflict_and_concurrent_intake`、`test_idempotency_key_binding_after_triage_and_live_uc20c_accept_replay`、`test_direct_bus_replay_key_binding_source_conflict_and_live_uc20c_readback`、`test_duplicate_source_event_id_in_batch_rejects_conflicts_and_deduplicates_exact_matches`、`test_source_snapshot_stable_...` | PASS | PG `UNIQUE` 與 `core.idempotency_receipt` 尚未套用正式 migration |
| 來源逾時或失敗保持待查，不建轉介、不顯無缺失 | `test_source_timeout_and_failure_...`（8 種錯誤參數化）、`test_inspect_does_not_swallow_403_or_404_source_errors`、`test_inspect_treats_invalid_source_data_and_projection_502_as_pending_without_swallowing_403_404`、`test_invalid_action_origin_types_and_utc_overflow_handled_at_source_boundaries`、`test_missing_restricted_flag_is_pending_and_rejected_while_explicit_bools_succeed`、`test_duplicate_source_event_id_in_batch_rejects_conflicts_and_deduplicates_exact_matches` | PASS | 尚未接通 HTTP／UI |
| 重大與否由具稽核權限人員判定，不自訂門檻且標 TBD | `test_policy_tbd_and_human_materiality_judgment_required` | PASS | 政策門檻、期限與申報日程仍待核定 |
| 接受時僅能連到同租戶且有權查看的既有計畫缺失 | `test_accept_links_existing_finding_...` | PASS | 無 |
| 改善／展延／獨立複查／結案一律讀自原 UC-20-C 缺失 | `test_accept_links_existing_finding_...`、`test_idempotency_key_binding_after_triage_and_live_uc20c_accept_replay`、`test_direct_bus_replay_key_binding_source_conflict_and_live_uc20c_readback`、`test_multiple_source_cases_linked_to_same_finding` | PASS | 無 HTTP／UI 接線 |
| 不接受須填理由且保留原轉介與判定歷程 | `test_reject_requires_reason_and_preserves_original_referral_and_history` | PASS | 無 |
| 受限事項只顯中性狀態，不含調查內容或原因 | `test_restricted_sla_event_exposes_only_neutral_status_and_redacts_decisions_and_history`、`test_missing_restricted_flag_is_pending_and_rejected_while_explicit_bools_succeed` | PASS | 待真實 M13 授權埠與 UI 驗收 |
| 跨租戶、無權角色、服務身分、停用身分拒絕且零變動 | `test_unauthorized_roles_...`、`test_cross_tenant_auditor_isolated_with_zero_mutation`、`test_direct_bus_verifies_authoritative_source_...` | PASS | 無 |
| 契約提案列出 HTTP、事件、資料表、畫面確切檔案與欄位 | [service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md) | PASS | 寫入權由 `UX5-OPS`、`UX5-RESEARCH` 持有 |
| `tests/modules/audit` 全數執行且無新增略過或 xfail | 第 4 節完整結果（369 passed, 7 pre-existing hosted PG skipped, 0 xfailed） | PASS | 既有 7 項 hosted PG 測試由 hosted CI 執行 |

## 4. Round 4 驗證命令與實際結果

分支：`antigravity/dev-fix-3b722c232dab7d9c`（基於 `origin/dev` `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`、Round 1 `f852c64d17f4f43912cd93136b4b4234e9ef2f70`、Round 2 `9e27f2e08728f87e09577137562cb9e69bedffba` 與 Round 3 `093725b59240f14e60b6f2ff8206d6c59b8d1a71`）。

```bash
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_service_referral.py
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
git diff --check origin/dev...HEAD
git diff --name-only origin/dev...HEAD
```

| 檢查項目 | 結果 | 耗時 | 退出碼 | 備註 |
| --- | --- | --- | --- | --- |
| `tests/modules/audit/test_ux5_service_referral.py` | **34 passed, 0 failed, 0 skipped, 0 xfailed**（1 warning） | 22.66s | `0` | 較 Round 3（31 passed）新增 3 項完整回歸案例，涵蓋 Round 3 #1、#2、#3 全數情境（修正前於 `093725b5` 為 3 failed, 10.67s, exit 1） |
| `tests/modules/audit` | **369 passed, 0 failed, 7 skipped, 0 xfailed**（1 warning） | 940.34s (15m40s) | `0` | 7 個 skip 與 Round 1–3 完全相同（既有 hosted PostgreSQL 測試），**新增 0 個 skip／xfail** |
| `scripts/validate_docs.py` | `PASS documentation: 14 parallel modules, 321 API operations traced, 253 acceptance cases, 182 trace rows` | — | `0` | 文件連結與結構通過 |
| `scripts/validate_contracts.py` | `status: passed`（14 modules, 321 operations, 634 schemas, 76 event contracts） | 48s（含 docs + diff 檢查） | `0` | 契約驗證通過 |
| `git diff --check origin/dev...HEAD` | 無格式／空白錯誤 | — | `0` | — |
| `git diff --name-only origin/dev...HEAD` | 僅含核准 4 檔 | — | `0` | `apps/api/src/modules/audit/service_referral.py`、`database/proposals/ux-v5/audit/service-referral-contract.md`、`tests/modules/audit/test_ux5_service_referral.py`、`tests/modules/audit/ux5-service-referral.md` |

> Round 3（`093725b5`）參考紀錄：`test_ux5_service_referral.py` 31 passed (7.72s)；`tests/modules/audit` 366 passed / 7 skipped (805.59s)。Round 2（`9e27f2e0`）參考紀錄：`test_ux5_service_referral.py` 29 passed (7.85s)；`tests/modules/audit` 364 passed / 7 skipped (835.57s)。Round 1（`f852c64d`）參考紀錄：`test_ux5_service_referral.py` 21 passed (20.20s)；`tests/modules/audit` 356 passed / 7 skipped (1305.59s)；`test_ux5_case_continuity.py` 35 passed (412.59s)。Round 4 未修改 `service_cases`。

`tests/modules/audit` 既有 7 個 hosted PostgreSQL skip（皆非本卡新增）：
1. `tests/modules/audit/test_ux5_audit_migration.py:275` — normal multi-session PostgreSQL requires the authorized hosted runner
2. `tests/modules/audit/test_ux5_finding_extension.py:428` — normal multi-session PostgreSQL requires the authorized hosted runner
3. `tests/modules/audit/test_ux5_finding_extension_http.py:359` — normal multi-session PostgreSQL requires the authorized hosted runner
4. `tests/modules/audit/test_ux5_persistence_recovery.py:174` — normal multi-session PostgreSQL requires the authorized hosted runner
5. `tests/modules/audit/test_ux5_persistence_recovery.py:301` — normal multi-session PostgreSQL requires the authorized hosted runner
6. `tests/modules/audit/test_ux5_persistence_recovery.py:339` — normal multi-session PostgreSQL requires the authorized hosted runner
7. `tests/modules/audit/test_ux5_population_schema.py:56` — runtime RLS requires a normal PostgreSQL backend on an authorized runner

## 5. 完整盤點與接回提醒

- **本次已完成**：`UC-14-D` 第 6 步重大缺失轉改善案的模組內接收、分流與 UC-20-C 即時狀態回讀（`service_referral.py`）、Codex2 第一輪退修 F1–F6 修正、第二輪退修（直呼 `CommandBus` 重播／綁鍵／即時 UC-20-C 回讀與來源無效資料投影 `502` 待查）修正、第三輪退修（同批重複事件 ID 衝突拒絕與完全相同去重、必要 `restricted` 旗標缺漏拒絕、來源邊界 `action`/`source_event_id_origin` 型別與 `occurred_at` UTC 越界處理）修正、真實 M13+M14 整合測試（34 項）、契約提案與本證據頁。
- **由其他卡處理**：約定顧問會議到期義務（`UX5-SUBSCRIPTION`）；重開率與準時履約率指標（`UX5-KPI`）；研究需求自動進研究佇列（`UX5-RESEARCH`）；活動後續需求自動轉入 S02（`UX5-OPPORTUNITY`）；`dev` 既有分析測試失敗（`UX5-KPI-DEV-27`，本卡未觸碰）。
- **待外部條件**：HTTP、OpenAPI、事件登錄、資料庫 migration、`apps/admin` 畫面接線、M13 `SlaEvent` 欄位與授權埠、S14 服務人員讀回方案 A/B（寫入權釋出後依契約提案實作）；`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 由 `UX5-SERVICE` 原卡承接。
- **合併後**：請通知 `UX5-SERVICE` 更新 `tests/modules/service_cases/ux5-service-difference-table.md` 第 33、90、101 行之承接位置指標。
