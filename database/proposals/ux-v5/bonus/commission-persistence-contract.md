# M12 獎金結算 PostgreSQL 持久化契約（補充提案）

## 1. 定位、母卡與接回位置

- **母卡**：[UX5-BONUS](../../../../project/ux-v5-workpackets/UX5-BONUS.md)。母卡保留 S15.4、S15.5 差異表、畫面證據與全部外部驗收；本文件與 [commission-persistence.sql](commission-persistence.sql) 僅為獨立開發提案，尚未編號、尚未併入正式 migration，也未變更 `apps/api/src/modules/commissions/`。
- **不重複驗證**：
  - 開工基準 `origin/dev`（`822d89c35e8338517661291a4705f24c54c10397`）下，`database/proposals/ux-v5/bonus/` 僅有 [policy-comparison-contract.md](policy-comparison-contract.md)，並無 `commission-persistence*` 或 `test_ux5_commission_persistence.py`。
  - `UX5-BONUS-DEV-5`（`1e18ee78fd9fb03200f274a88034561766178d8d`，PR #394）僅交付前端 `PayoutPanel.tsx` 的隔離補丁 [payout-batch-host.patch](../../../../project/ux-v5-evidence/UX5-BONUS/payout-batch-host.patch) 與診斷紀錄 [ux5-payout-batch-host-patch.md](../../../../tests/diagnostics/ux5-payout-batch-host-patch.md)，與 M12 PostgreSQL 持久化無重疊。
- **套用順序**（僅提案，依序套用缺一會中止）：
  1. `database/migrations/0001..0010`（含 [0001_domains.sql](../../../migrations/0001_domains.sql)、[0003_business_guards.sql](../../../migrations/0003_business_guards.sql)、[0004_database_roles.sql](../../../migrations/0004_database_roles.sql)）
  2. [database/proposals/M12/001_commissions.sql](../../M12/001_commissions.sql)
  3. [commission-persistence.sql](commission-persistence.sql)（開頭以 `DO` 檢查 `payout_batch_run`、`payout_batch_ack`、`guard_policy_version_terms()`、`payout_line.accepted`、`policy_version.age_anchor` 與 `m12_entry_sales_actor_or_zero_ck`，缺少即以 SQLSTATE `55000` 拒絕）
- **依據程式（唯讀）**：[domain.py](../../../../apps/api/src/modules/commissions/domain.py)、[repository.py](../../../../apps/api/src/modules/commissions/repository.py)、[service.py](../../../../apps/api/src/modules/commissions/service.py) 與 [M12 contract-changes.md](../../M12/contract-changes.md)。
- **實測與證據**：[test_ux5_commission_persistence.py](../../../../tests/diagnostics/test_ux5_commission_persistence.py)、[ux5-commission-persistence.md](../../../../tests/diagnostics/ux5-commission-persistence.md)。
- **後續接回位置**：`apps/api/src/modules/commissions/postgres_repository.py` 與正式接線待 `UX5-ATTRIBUTION` 寫入範圍協調後另行續派。

## 2. `StoreState` 全 16 集合對照表

對照 [repository.py](../../../../apps/api/src/modules/commissions/repository.py)（L25-41）全部 16 個欄位：

| `StoreState` 集合 | PostgreSQL 儲存位置 | 去重／唯一鍵與關聯 | 處置分類 | 說明 |
| --- | --- | --- | --- | --- |
| `policies` | `commission.policy_version` | PK `(tenant_id, id)`；`UNIQUE (tenant_id, policy_code, policy_version)` | 沿用既有表＋M12 提案 | 既有表加 M12 提案 9 欄與 `guard_policy_version_terms()`。`allocation_interpretation` → `decay_interaction`、`service_lineage_rule` → `tail_lineage_rule`。 |
| `policy_version_counters` | 不另建表；由 `commission.policy_version` 推導 | `UNIQUE (tenant_id, policy_code, policy_version)` | 沿用既有表 | 以同租戶同 `policy_code` 的 `max(policy_version) + 1` 與唯一約束防止撞號。 |
| `runs` | `commission.calculation_run` ＋ **`commission.calculation_run_recognition`** | PK `(tenant_id, id)`；子表 PK `(tenant_id, run_id, recognition_id)` | 沿用既有表＋M12 提案＋本次補充 | 主表加 M12 提案 `policy_sha256`/`failure_code`/`currency`；`CommissionRun.recognition_ids` 無欄位可存，本次新增 append-only 子表，暫不建跨模組 FK 至 `finance.revenue_recognition`（入隊階段只驗 UUID）。 |
| `run_keys` | `commission.calculation_run` | `UNIQUE (tenant_id, run_key)` | 沿用既有表 | 兩個獨立連線以相同 `run_key` 新增時，僅一筆成功，另一筆遭 `23505` 拒絕。 |
| `entries` | `commission.entry` | PK `(tenant_id, id)`；`UNIQUE (tenant_id, run_id, recognition_id, beneficiary_type)` | 沿用既有表＋M12 提案 | 套用 M12 提案 `m12_entry_sales_actor_or_zero_ck`，允許 0 元自然續約業務佔位列缺受款人，非零業務獎金缺受款人仍遭拒。 |
| `adjustments` | `commission.adjustment` | PK `(tenant_id, id)`；`UNIQUE (tenant_id, dedupe_key)` | 沿用既有表＋M12 提案；待核定 | 加 M12 提案 `original_recipient_id`/`exceeds_original_award`。ENG-COM-01 `CHECK (prepared_by <> approved_by)`、`refund_allocation_id` 語意與 `approved_at NOT NULL` 皆保留原樣列為待核定（見第 5 節）。 |
| `adjustment_dedupe` | `commission.adjustment` | `UNIQUE (tenant_id, dedupe_key)` | 沿用既有表 | `dedupe_key` 為 `canonical_hash({original_entry_id, refund_id})`，雙連線併發時僅一筆成功。 |
| `pending_adjustment_drafts` | **`commission.pending_adjustment_draft`** | PK `(tenant_id, id)`；`UNIQUE (tenant_id, dedupe_key)` | 本次補充 | 保存消費 `finance.refund_confirmed` 產生的待覆核草稿（`prepared_by` 為 service actor），使人工覆核時 `prepared_by <> approved_by` 成立。因 `refund_id` 語意未決，暫不對 `refund_id` 建跨模組 FK。 |
| `payout_batches` | `commission.payout_batch` ＋ `commission.payout_batch_run` ＋ `commission.payout_batch_ack` | `payout_batch_run`: `UNIQUE (tenant_id, batch_id, run_id)`；`payout_batch_ack`: `UNIQUE (tenant_id, batch_id, event_id)` | 沿用既有表＋M12 提案（本次補授權） | M12 提案已補 `payroll_mapping_version`/`control_sha256`/`export_asset_id` 與兩張 append-only 子表（保存 `run_ids` 與 `ack_event_ids`）；`line_count` 由 `commission.payout_line` 推導。本次補齊 `longhao_m12`/`longhao_audit` 最小權限。 |
| `payout_lines` | `commission.payout_line` | PK `(tenant_id, id)`；`UNIQUE (tenant_id, entry_id)` | 沿用既有表＋M12 提案＋本次補充約束 | M12 提案補 `accepted`；本次新增 `commission.guard_payout_line_terms()` trigger，鎖定識別與金額欄，且 `accepted` 一經寫入（`true`/`false`）即不可翻轉或清空。 |
| `payout_line_by_entry` | `commission.payout_line` | `UNIQUE (tenant_id, entry_id)` | 沿用既有表 | 同筆獎金列唯一對應付款列；與 `service.py` 允許 `reversed` 後重編的差異見第 6 節。 |
| `audit_events` | `core.audit_event` | PK `(tenant_id, id)` | 沿用既有表 | `longhao_m12` 僅具 `INSERT` 權限（只寫不讀），歷史由 `longhao_audit` 查閱。 |
| `outbox` | `core.outbox` | `UNIQUE (tenant_id, event_id)`；`UNIQUE (tenant_id, producer, idempotency_key)` | 沿用既有表 | `producer='M12'`；`OutboxEvent.next_attempt_at` 對應 `available_at`。與業務狀態同一交易提交或回滾。 |
| `inbox` | `core.inbox` | `UNIQUE (tenant_id, consumer, producer, event_id)` | 沿用既有表 | `consumer='M12'`；`immutable_envelope` trigger 鎖定非狀態欄位，僅允許 `status`/`lease_until`/`applied_at`/`result_code` 更新。 |
| `idempotency` | `core.idempotency_record` ＋ **`commission.command_response`** | 共用表 `UNIQUE (tenant_id, actor_id, operation, idempotency_key)`；私表 PK `(tenant_id, receipt_id)` | 沿用既有表＋本次補充 | 共用表保留去重鍵、請求指紋、HTTP 狀態、保存期限與非敏感定位資訊；M12 完整重播 `response` JSON 與可選 `error` 物件置於私有 append-only `commission.command_response`，避免其他模組角色讀取。 |
| `jobs` | **`commission.job`** | PK `(tenant_id, id)`；索引 `(tenant_id, status, next_attempt_at, lease_until)` | 本次補充 | 保存 `calculate_commission_run`／`assemble_payout_batch` 工作佇列狀態、payload、重試與 `redrive_reason`（詳見第 3 節）。 |

## 3. 共用 `core.*` 資料表盤點

| 共用表 | 決定 | 依據 |
| --- | --- | --- |
| `core.idempotency_record` | **沿用**（搭配私有 `commission.command_response`） | 具備 `(tenant_id, actor_id, operation, idempotency_key)` 唯一鍵、`request_sha256`、`response_status`、`expires_at`；但 `redacted_response` 僅設計存放無敏感定位資訊，且 `longhao_m01..m14` 共用該表讀寫，故將完整重播 JSON 隔離至 `commission.command_response`。 |
| `core.inbox` | **沿用** | 具備 `(tenant_id, consumer, producer, event_id)` 唯一鍵與 `status`/`applied_at`/`result_code` 狀態機；`aggregate_version` 缺失對齊事項列於第 6 節。 |
| `core.outbox` | **沿用** | 欄位與 `OutboxEvent` 完全對應，`next_attempt_at` ↔ `available_at`，並有 `immutable_envelope` 保護。 |
| `core.audit_event` | **沿用**（只寫不讀） | `0004_database_roles.sql` 授予 `longhao_tenant_access` `INSERT`，保留最小權限，不放寬 `SELECT`。 |
| `core.job_lease` | **不直接替代 `StoreState.jobs`** | `core.job_lease` 僅含排程租約欄（`job_key`, `worker_id NOT NULL`, `fence_token NOT NULL`, `lease_until NOT NULL`, `checkpoint`），缺少 `kind`、`payload`、`status`、`attempt_count`、`max_attempts`、`next_attempt_at`、`last_error_code`、`redrive_reason`，因此另建 `commission.job`。 |

## 4. Trigger、CHECK、RLS 與最小權限

### 4.1 既有 M12 提案 §3 約束（本次已於一次性 PG16 實測）

- **`commission.guard_policy_version_terms()`**（`commission.policy_version`）：`draft` 時允許 `approve_commission_policy` 定案 `base_pool_rate` 與 `effective_from`；一旦離開 `draft`（如 `approved`／`retired`），修改這兩欄或其他不可變欄位皆以 `23514` 拒絕。maker 不可自核（`core.guard_policy_approval()`）。
- **`immutable_calculation`**（`commission.calculation_run`）：允許 worker 更新 `{status,completed_at,approved_by,approved_at,input_sha256,currency,failure_code}`（與 `version`/`updated_at`）；`status='failed'` 須填 `failure_code`；修改 `policy_version_id`/`run_key`/`policy_sha256` 等欄位遭 `23514` 拒絕。
- **`m12_entry_sales_actor_or_zero_ck`**（`commission.entry`）：取代 baseline unnamed CHECK，允許 `(beneficiary_type='sales', beneficiary_actor_id IS NULL, award_amount=0)` 的自然續約佔位列；非零業務獎金缺受款人遭 `23514` 拒絕。
  - **PG16 實測發現（`M12/001_commissions.sql` L234-239 遺漏刪除）**：PostgreSQL 16 的 `pg_get_constraintdef(oid)` 輸出含額外括號（`CHECK (((beneficiary_type <> 'sales'::text) OR (beneficiary_actor_id IS NOT NULL)))`），導致 `M12/001_commissions.sql` 原本的無括號精確字串比對回傳 `NULL`，未能刪除舊 `entry_check`，兩條 CHECK 同時存在而仍擋下 0 元自然續約佔位列。本提案 [commission-persistence.sql](commission-persistence.sql) 在確認 `m12_entry_sales_actor_or_zero_ck` 存在後，僅補刪該殘留 `entry_check`（不動 `commission.adjustment` 的 ENG-COM-01 CHECK）。建議資料 steward 正式編號 `M12/001_commissions.sql` 時一併修正該查詢條件。
- **`commission.guard_live_run()`**（`commission.calculation_run`）：`mode='live'` 除既有 `decay_interaction`/`tail_lineage_rule` 外，補擋 `age_anchor='unresolved'` 與 `year3_assisted_marketing_rule='unresolved'`；`mode='simulation'` 不受此阻擋。

### 4.2 本次補充約束與授權

- **補刪殘留 `commission.entry` baseline `entry_check`**：見上方 §4.1 PG16 實測發現，不放寬任何非零獎金受款人要求，亦不觸動 `commission.adjustment`。

- **`commission.guard_payout_line_terms()`**（`commission.payout_line`）：一旦 `accepted` 為 `true` 或 `false`，即不可翻轉或清空；`amount`/`entry_id`/`batch_id`/`adjustment_ids` 等欄位全程不可修改（`23514`）。
- **`m12_job_immutable_definition`**（`commission.job`）：`kind`/`payload`/`max_attempts` 建立後不可修改；僅允許 `{status,attempt_count,lease_owner,lease_until,next_attempt_at,last_error_code,redrive_reason}`（與 `version`/`updated_at`）更新；`status='leased'` 須同時具有 `lease_owner` 與 `lease_until`。
- **RLS 與最小權限**：`payout_batch_run`、`payout_batch_ack`、`calculation_run_recognition`、`pending_adjustment_draft`、`command_response`、`job` 全數啟用 `ENABLE ROW LEVEL SECURITY` 與 `FORCE ROW LEVEL SECURITY`，政策為 `tenant_isolation`（`tenant_id = core.current_tenant_id()`）。`longhao_m12` 在前五張 append-only 表僅有 `SELECT, INSERT`，在 `commission.job` 有 `SELECT, INSERT, UPDATE`，均無 `DELETE`/`TRUNCATE`；`longhao_audit` 僅有 `SELECT`；其他模組（如 `longhao_m01`）無權讀取。函式 `guard_policy_version_terms()` 與 `guard_payout_line_terms()` 已 `REVOKE ALL ... FROM PUBLIC` 並僅授權 `longhao_m12`。

## 5. 未決事項（保留既有約束，不得自行放寬或核定）

依 [M12 contract-changes.md](../../M12/contract-changes.md) §4 與 [docs/18-decision-register.md](../../../../docs/18-decision-register.md)，以下三項本次**原樣保留**，不放寬 CHECK、不自行做業務決定：

1. **ENG-COM-01（追調兩人覆核）**：保留 `commission.adjustment` baseline `CHECK (prepared_by <> approved_by)`。現行 `service.py` 在沒有 `finance.refund_confirmed` 產生的 `PendingAdjustmentDraft` 時，單人簡化人工路徑會寫入 `prepared_by == approved_by`，於真實 PostgreSQL 會遭 `23514` 拒絕。待 steward 核定是否補齊獨立覆核端點或正式調整 SoD 規則。
2. **`refund_id` 與 `refund_allocation_id` 語意對齊**：保留 `commission.adjustment.refund_allocation_id` 為 nullable FK（指向 `finance.refund_allocation`），不改 `NOT NULL` 也不自行等同 `refund_id`；`commission.pending_adjustment_draft.refund_id` 同樣暫不建跨模組 FK。
3. **`commission.adjustment.approved_at`**：保留 baseline `NOT NULL`。現行 `domain.py` `CommissionAdjustment` 尚未獨立建模此欄；待 ENG-COM-01 定案後，須於覆核事件寫入真實覆核時間，而非直接複製建立時間。

## 6. 後續 `postgres_repository.py` 接線前須對齊事項與部署前提

1. **時鐘語意**：`core.touch_version()` 會以資料庫時鐘覆寫 `updated_at`，若 API 回應需與 `service.py` 服務時鐘逐微秒一致，接線時須決定是否另存 `service_updated_at`。
2. **`commission.calculation_run.input_sha256`**：baseline 為 `char(64) NOT NULL`，`queued` 階段尚未完成計算；接線時須約定初始合法 64-hex 佔位摘要（待 `run_calculation_job` 覆寫）。
3. **`commission.entry.beneficiary_actor_id`**：baseline 外鍵指向 `core.actor`，而現行 `service.py`（L788/L798）對 `marketing` 列填入 `marketing_attribution_id`，接線前須確認映射或調整 `service.py`。
4. **`commission.payout_line` 唯一鍵**：baseline 為無條件 `UNIQUE (tenant_id, entry_id)`，與 `service.py`（L621）允許 `reversed` 批次後重新編列之行為存在差異，接線前須由 steward 確認是否改為部分唯一索引或禁止重編。
5. **`core.audit_event.resource_id`**：baseline 為 `NOT NULL`，但清單查詢與失敗稽核（`aggregate_id=None`）無單一資源 ID；且 `purpose`/`aggregate_version`/`reason_code` 需放入 `redacted_changes`。
6. **`core.inbox.aggregate_version`**：現行 `InboxReceipt` 未攜帶 `aggregate_version` 與 `schema_version`/`aggregate_type`；接線時須由來源 envelope 或擴充 `InboxReceipt` 帶入，不得捏造版號。
7. **`core.idempotency_record.expires_at`**：保存期限屬營運／法遵決定，正式接線須注入核定設定。
8. **`SERVICE_ACTOR_ID` 預建**：`00000000-0000-0000-0000-000000000001` 須先以 `actor_type='service'` 建立於各租戶 `core.actor`，否則 `pending_adjustment_draft` 與 `audit_event` 的 FK 會拒絕整筆交易。
