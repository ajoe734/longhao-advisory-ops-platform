# DEV-FIX-3B722C232DAB7D9C｜服務案重大缺失轉稽核改善流程的接收、分流與狀態回讀

接回位置：
- 原卡：**UX5-SERVICE**（[UX5-SERVICE.md](../../../project/ux-v5-workpackets/UX5-SERVICE.md) `UC-14-D` 第 6 步與正常完成說明）
- 差異表接回行：[ux5-service-difference-table.md](../service_cases/ux5-service-difference-table.md#L33) 第 33 行（D-6 保留重開與改善關聯）、第 90 行（改善原因能回到制度）、第 101 行（D-6 重大缺失轉改善案）
- 稽核對應：**UX5-AUDIT**（[UX5-AUDIT.md](../../../project/ux-v5-workpackets/UX5-AUDIT.md) `UC-20-B`、`UC-20-C`）
- 接線契約提案：[service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md)

本卡**不**登錄 `UX5-SERVICE` 的驗收，**不**宣稱 HTTP、事件、資料表或畫面已接通，也**未修改** `UX5-SERVICE` 原候選、`service_cases`、`audit/service.py`、`api/*`、`events/*`、`apps/admin/*` 與共用宿主／migration 檔案。

## 1. 基準與缺口重現

- 起始基線：`origin/dev` `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`（分支 `antigravity/dev-fix-3b722c232dab7d9c`）。
- 以正式 M13 `ServiceCaseService` 建立申訴案、執行 `escalate_service_case` 與完整 `draft -> approve -> send -> worker -> receipt -> resolve -> reopen_service_case` 後核對（重現邏輯保留為 [test_ux5_service_referral.py](test_ux5_service_referral.py) 第一個案例 `test_gap_reproduction_m13_escalation_and_reopen_have_no_existing_m14_entry`）：
  1. `AuditService` 公開方法僅有 `check_access`、`list_sources`、`read_access_requests`、`read_evidence`、`read_finding_extensions`、`read_plan`、`read_population`、`read_workpaper_responses`、`workspace`，無任何服務案轉介接收、分流或查詢入口。
  2. `events/registry.json` 的 `support.case_escalated.consumers` 僅為 `["M13"]`（無 `M14`）；亦無 `support.case_reopened` 或 `audit.service_referral_changed`。
  3. 裸 `internal_auditor` 呼叫 M13 `get_service_case` 遭拒（`403 forbidden`）；`M13ServiceCaseQueryAdapter` 忠實轉拋 `403 AUDIT_SERVICE_SOURCE_FORBIDDEN`。
  4. 即便以 `service_supervisor` 讀 M13 `get_service_case`，`SlaEvent.to_api()` 仍省略 `id`（`source_event_id`）與 `evidence_asset_ids`，且 `handoff_context_asset_id` 僅回傳給該案指定專責處理者（`apps/api/src/modules/service_cases/service.py:595`）。
- 已併入契約提案：[service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md) 第 2–7 節。

## 2. 驗收對照（`AI_COLLABORATION_GUIDE.md` §0.7）

全部案例位於 [test_ux5_service_referral.py](test_ux5_service_referral.py)，使用真實 M13 `ServiceCaseService` 與真實 M14 `AuditService`（僅替換時鐘與外部供應者）。**新增測試 21 項全數通過、0 敗、0 略、0 xfail。**

| 驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 正式 M13 申訴轉交與重開可建立轉介並保留欄位 | `service_referral.py`：`M13ServiceCaseQueryAdapter`、`ServiceReferralService.receive_referral`、`derive_m13_event_id` | 舊版無接收入口 → `test_gap_reproduction_...` 證明缺口；`test_receive_referral_from_real_m13_escalation_and_reopen` 通過（含完整 7 欄提案契約驗證） | `pytest tests/modules/audit/test_ux5_service_referral.py`（21 passed, exit 0） | 現行 M13 `get_service_case` 未公開 `SlaEvent.id`、重開 `evidence_asset_ids`、非指定人員之 `handoff_context_asset_id` 與歷史 `case_version`；待 M13 補齊 |
| 同租戶同來源事件重送／並行只有一筆，同鍵異內容拒絕 | `service_referral.py`：`referral_id_for`、`_intake_lock`、`receive_referral` | 舊版無防重 → `test_dedup_replay_payload_conflict_and_concurrent_intake` 涵蓋同鍵重送、新鍵/他人重送、5 種欄位竄改 `409 AUDIT_REFERRAL_PAYLOAD_CONFLICT`、同鍵異事件 `409 IDEMPOTENCY_PAYLOAD_CONFLICT`、6 執行緒並行僅 1 筆且 1 稽核紀錄、並行 accept/reject 1 成功 1 `412` | 同上 | PG `UNIQUE (tenant_id, source_event_id)` 尚未套用正式 migration |
| 來源逾時或失敗保持待查，不建轉介、不顯無缺失 | `service_referral.py`：`_load_source_event`、`inspect_case_referrals` | 舊版無來源查詢 → `test_source_timeout_and_failure_keep_pending_without_creating_referral_or_claiming_no_findings` 驗證 `TimeoutError`/`OSError`/`DependencyUnavailableError` 回 `504`/`503` retryable 且零寫入，檢視回 `pending_verification`、`candidates=None`、`no_finding_confirmed=False` | 同上 | 尚未接通 HTTP／UI 顯示狀態 |
| 重大與否由具稽核權限人員判定，不自訂門檻且標 TBD | `service_referral.py`：`POLICY_STATUS`、`POLICY_METADATA`、`accept_referral` | 舊版無政策隔離 → `test_policy_tbd_and_human_materiality_judgment_required` 驗證急件與重開維持 `pending_triage`、`policy_status="TBD"`、空白理由 `422`、僅 3 個命令無第二套結案入口 | 同上 | 重大門檻、改善期限與申報日程仍待公司核定 |
| 接受時僅能連到同租戶且有權查看的既有計畫缺失 | `service_referral.py`：`_handle_accept` 呼叫 `AuditService.read_plan` | 舊版無分流 → `test_accept_links_existing_finding_...` 驗證未受派內稽 `404 AUDIT_PLAN_NOT_FOUND`、缺失不存在 `404`、已結案缺失 `409` | 同上 | 跨計畫授權政策如須放寬另行核定 |
| 改善／展延／獨立複查／結案一律讀自原 UC-20-C 缺失 | `service_referral.py`：`_finding_status_from_plan`、`_view`、`list_referrals_for_finding` | 舊版無狀態回讀 → `test_accept_links_existing_finding_...` 與 `test_multiple_source_cases_linked_to_same_finding` 驗證展延、提交、退回、再改善、結案均即時讀回且轉介本身維持 `version=2` | 同上 | 無 HTTP／UI 接線 |
| 不接受須填理由且保留原轉介與判定歷程 | `service_referral.py`：`_handle_reject` | 舊版無不接受命令 → `test_reject_requires_reason_and_preserves_original_referral_and_history` 驗證空白 `422`、核准拒絕後保留原 `source` 與 `["received", "rejected"]` 歷程 | 同上 | 無 |
| 受限事項只顯中性狀態，不含調查內容或原因 | `service_referral.py`：`M13ServiceCaseQueryAdapter`、`_normalize_source_event`、`_handle_receive`、`_view` | 舊版無轉介投影 → `test_restricted_sla_event_...` 同時驗證真實 M13 `billing -> compliance` 與惡意帶原因/資產之來源埠，回應／讀回／清單／儲存／稽核紀錄均不含敏感字串 | 同上 | 待真實 M13 授權埠與 UI 再次驗收 |
| 跨租戶、無權角色、服務身分、停用身分拒絕且零變動 | `service_referral.py`：`_require_auditor`、`M13ServiceCaseQueryAdapter._build_context` | 舊版無授權入口 → `test_unauthorized_roles_...` 與 `test_cross_tenant_auditor_isolated_with_zero_mutation` 驗證 7 類身分 × 7 個方法及跨租戶讀寫／直呼 bus 均拒絕且 M13／M14 零副作用 | 同上 | 無 |
| 版本過期與無效冪等鍵零變動 | `service_referral.py`：`_require_expected_version`、`_require_idempotency_key` | `test_stale_version_and_invalid_idempotency_key_rejected_with_zero_mutation` 驗證 `412`/`422`/`428` 且零副作用 | 同上 | 無 |
| 未登錄事件不送出 outbox | `service_referral.py`：三個 handler 固定回傳 `events=()` | `test_receive_referral_from_real_m13_escalation_and_reopen` 確認 outbox 零新增，稽核紀錄只寫固定符號 | 同上 | 待事件 steward 登錄 `audit.service_referral_changed` |
| 契約提案列出 HTTP、事件、資料表、畫面確切檔案與欄位 | [service-referral-contract.md](../../../database/proposals/ux-v5/audit/service-referral-contract.md) | 逐節列出 M13 查詢、HTTP/OpenAPI/RBAC、events、migration DDL、admin UI 與 7 種畫面狀態 | `python3 scripts/validate_docs.py`（見下方結果） | 寫入權現由 `UX5-OPS`、`UX5-RESEARCH` 持有 |
| `tests/modules/audit` 全數執行且無新增略過或 xfail | 見第 3 節完整執行輸出 | 補齊 21 項新案例後重跑全模組 | `pytest tests/modules/audit`（356 passed, 7 skipped, exit 0） | 既有 7 項 hosted PG 測試本機環境略過，由 hosted CI 執行 |

## 3. 驗證命令與結果

基準 checkout：`b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`（`origin/dev`），分支 `antigravity/dev-fix-3b722c232dab7d9c`。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit/test_ux5_service_referral.py
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/audit
python3 -m pytest -q -p no:cacheprovider -rs tests/modules/service_cases/test_ux5_case_continuity.py
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check origin/dev...HEAD
```

| 檢查項目 | 結果 | 耗時 | 退出碼 | 備註 |
| --- | --- | --- | --- | --- |
| `tests/modules/audit/test_ux5_service_referral.py` | **21 passed, 0 failed, 0 skipped, 0 xfailed**（1 warning） | 20.20s | `0` | 涵蓋缺口重現、正式 M13 申訴轉交與重開、防重/並行、來源逾時、政策 TBD、UC-20-C 展延/退回/再改善/結案回讀、多案連同缺失、不接受保留歷程、受限中性遮罩、版本與冪等鍵、無權角色/停用/服務身分/跨租戶（含真實 M13 跨租戶與直呼 bus 驗證及 malformed M13 event ID 回 502）、未受派內稽隱藏計畫與缺失 ID |
| `tests/modules/audit` | **356 passed, 0 failed, 7 skipped, 0 xfailed**（1 warning） | 1305.59s | `0` | 7 個 skip 全數為既有 hosted PostgreSQL 測試，本卡**新增 0 個 skip／xfail**（清單見下） |
| `tests/modules/service_cases/test_ux5_case_continuity.py` | **35 passed, 0 failed, 0 skipped, 0 xfailed**（1 warning） | 412.59s | `0` | M13 既有連續性案例零回歸 |
| `scripts/validate_docs.py` | `PASS documentation: 14 parallel modules, 321 API operations traced, 253 acceptance cases, 182 trace rows` | — | `0` | 相對連結與文件結構通過 |
| `scripts/validate_contracts.py` | `status: passed`（14 modules, 321 operations, 634 schemas, 76 event contracts） | — | `0` | 契約驗證通過 |
| 本卡 4 檔秘密／檔案衛生掃描 | `OWN_FILES_HYGIENE: PASS` | — | `0` | `scripts/check_public_repository.py` 本身回 exit 1，唯一訊息為工作樹既有 untracked symlink：`apps/admin/node_modules: symlink target must not be an absolute path`（非本卡建立，未 stage） |

`tests/modules/audit` 既有 7 個 hosted PostgreSQL skip（皆非本卡新增）：
1. `tests/modules/audit/test_ux5_audit_migration.py:275` — normal multi-session PostgreSQL requires the authorized hosted runner
2. `tests/modules/audit/test_ux5_finding_extension.py:428` — normal multi-session PostgreSQL requires the authorized hosted runner
3. `tests/modules/audit/test_ux5_finding_extension_http.py:359` — normal multi-session PostgreSQL requires the authorized hosted runner
4. `tests/modules/audit/test_ux5_persistence_recovery.py:174` — normal multi-session PostgreSQL requires the authorized hosted runner
5. `tests/modules/audit/test_ux5_persistence_recovery.py:301` — normal multi-session PostgreSQL requires the authorized hosted runner
6. `tests/modules/audit/test_ux5_persistence_recovery.py:339` — normal multi-session PostgreSQL requires the authorized hosted runner
7. `tests/modules/audit/test_ux5_population_schema.py:56` — runtime RLS requires a normal PostgreSQL backend on an authorized runner

## 4. 完整盤點與接回提醒

- **本次已完成**：`UC-14-D` 第 6 步重大缺失轉改善案的模組內接收、分流與 UC-20-C 狀態回讀（`service_referral.py`）、真實 M13+M14 整合測試（21 項）、契約提案與本證據頁。
- **由其他卡處理**：約定顧問會議到期義務（`UX5-SUBSCRIPTION`）；重開率與準時履約率指標（`UX5-KPI`）；研究需求自動進研究佇列（`UX5-RESEARCH`）；活動後續需求自動轉入 S02（`UX5-OPPORTUNITY`）；`dev` 既有分析測試失敗（`UX5-KPI-DEV-27`，本卡未觸碰）。
- **待外部條件**：HTTP、OpenAPI、事件登錄、資料庫 migration 與 `apps/admin` 畫面接線（寫入權釋出後依契約提案實作）；`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 由 `UX5-SERVICE` 原卡承接。
- **合併後**：請通知 `UX5-SERVICE` 更新 `tests/modules/service_cases/ux5-service-difference-table.md` 第 33、90、101 行之承接位置指標。
