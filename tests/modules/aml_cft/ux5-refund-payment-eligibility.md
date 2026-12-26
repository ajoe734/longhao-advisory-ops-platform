# UX5-AML-REFUND-PAYMENT-ELIGIBILITY-20261227　M04 原付款與租戶綁定之退款中性判定

接回母卡 `UX5-REFUND`（`UX5-UC-17-B-E02` / G1）。本卡僅新增 M04 內部唯讀中性判定契約與其合成測試（記憶體 + 拋棄式 PG16/RLS），未修改退款端（`finance_control`）、共用介面（`api/`、`events/`、`config/`）、公開 HTTP 路由（`http.py`）、`workers/`、`.github/workflows/ci.yml` 或資料庫 migration。

- Base：`origin/dev@11b71a98245df5eada29bdf0d4fb805ab79a22a2`
- Branch：`antigravity2/ux5-aml-refund-payment-eligibility-20261227`
- Owner：`Antigravity2`
- Reviewer：`Codex2`
- Environment：本 VM，Python 3.12.3、pytest 9.2.0、`pgserver`、psycopg 3.3.9（全使用合成資料與替身供應商，未啟動產品伺服器、瀏覽器或 Compose）

## 變更範圍核對

| 檔案 | 說明 |
| --- | --- |
| `apps/api/src/modules/aml_cft/domain.py` | 新增 frozen dataclass `RefundPaymentEligibility` 與 `.to_dict()` |
| `apps/api/src/modules/aml_cft/ports.py` | 新增執行緒安全之 `FakeOriginalPayments`（含 `failure_mode` 故障注入） |
| `apps/api/src/modules/aml_cft/repository.py` | `Scope` 末尾新增相容選填欄位 `payment_id: str | None = None` |
| `apps/api/src/modules/aml_cft/postgres_repository.py` | `_Unit.load` 新增 `area == "payment_eligibility"`，實作純唯讀 `load_payment_eligibility`（不加鎖、不載入 `case_action`/`screening`/`filing_*`/`object_asset`、不解密受限檔案） |
| `apps/api/src/modules/aml_cft/service.py` | 新增內部唯讀查詢 `AmlCftService.refund_payment_eligibility(...)` |
| `apps/api/src/modules/aml_cft/__init__.py` | 匯出 `RefundPaymentEligibility` |
| `apps/api/src/modules/aml_cft/README.md` | 補充此內部唯讀契約之角色、中性狀態與 `policy_status="TBD"` 說明 |
| `tests/modules/aml_cft/test_ux5_refund_payment_eligibility.py` | 純記憶體測試（23 例，不含 PG 模式或 `test_ux5_persistence_recovery` 匯入） |
| `tests/modules/aml_cft/test_ux5_persistence_recovery.py` | 擴充 `_service` / `either` 選填參數，新增 `test_refund_payment_eligibility_persists_across_two_reads_and_restart`（memory + PG16）與 `test_refund_payment_eligibility_pg_rls_readonly_and_storage_fault`（PG16 RLS / 唯讀 / 歸檔獨立 / 讀取故障） |
| `tests/modules/aml_cft/ux5-refund-payment-eligibility.md` | 本交接與 §0.7 證據文件 |

## 給 `UX5-REFUND` 的接入點與資料契約

### 1. 入口與權限

```python
from modules.aml_cft import AmlCftService, RefundPaymentEligibility

result: RefundPaymentEligibility = aml_service.refund_payment_eligibility(
    context,
    original_payment_id,
    expected_clearance_version=None,  # optional positive int (not bool)
    expected_clearance_id=None,       # optional UUID
    correlation_id=None,              # optional UUID
)
```

- 僅允許以下身分呼叫（其餘一律先丟 `ForbiddenError`，不觸及 port 或資料庫，避免存在性 oracle）：
  - `principal_type == "staff"` 且持有 `finance_operator` 或 `finance_checker`
  - `principal_type == "service"` 且持有 `refund_service`
- 純唯讀保證：不呼叫 `repository.atomic()`，不寫入狀態、`core.audit_event` 或 `core.outbox`，不讀取／解密受限案情或申報原件。

### 2. 資料契約（`RefundPaymentEligibility` / `.to_dict()`）

| 欄位 | 型別／允許值 | 說明 |
| --- | --- | --- |
| `tenant_id` | `str` (UUID) | 取自可信任 `context.tenant_id` |
| `original_payment_id` | `str` (UUID) | 查詢之原付款識別 |
| `linkage` | `"unlinked"` \| `"linked"` \| `"indeterminate"` | 區別「確認無 AML 關聯」、「已關聯」與「無法判定」 |
| `status` | `"not_linked"` \| `"pending"` \| `"approved"` \| `"denied"` \| `"expired"` \| `"version_changed"` \| `"indeterminate"` | 中性判定狀態 |
| `eligible` | `bool` | **僅**在 `("unlinked", "not_linked")` 或 `("linked", "approved")` 且 `version_changed=False` 時為 `True`；其餘皆為 `False` |
| `clearance_id` | `str \| None` | 最新中性 clearance ID（僅 `linked` 且有 clearance 時提供） |
| `clearance_version` | `int \| None` | 最新中性 clearance 版本（僅 `linked` 且有 clearance 時提供） |
| `decided_at` | `datetime \| None`（dict 為 RFC3339 Z） | clearance 核定時間 |
| `expires_at` | `datetime \| None`（dict 為 RFC3339 Z） | clearance 到期時間 |
| `checked_at` | `datetime`（dict 為 RFC3339 Z） | 本次查詢時點 |
| `version_changed` | `bool` | 傳入 `expected_clearance_version`／`expected_clearance_id` 與目前狀態不符時為 `True` |
| `policy_status` | `"TBD"` | 替代退款政策尚未核定，固定標示 `TBD` |

防洩密保證：回應與 `repr()` 均**不含** `case_id`、`screening_id`、`risk_level`、`reason_code`、`safe_reason_code`、`restriction_scope`、`release_conditions`、`decided_by`、受限備註或申報內容；外部 port 或 DB 錯誤訊息亦不外洩。

### 3. `approve_refund` 與 `execute_refund` 兩時點重查建議（由 `UX5-REFUND` 接線）

1. **`approve_refund`（`finance_checker` staff）**：呼叫 `refund_payment_eligibility(context, refund.original_payment_id)`。若 `not result.eligible` 則 fail-closed 阻擋核准；若 `result.eligible` 且 `result.linkage == "linked"`，記錄 `result.clearance_id` 與 `result.clearance_version` 至核准快照（若 `unlinked`，兩者為 `None`）。
2. **`execute_refund`（`refund_service` service）**：於送出退款供應商前重查 `refund_payment_eligibility(context, refund.original_payment_id, expected_clearance_version=saved_version, expected_clearance_id=saved_id)`。若 `not result.eligible`（涵蓋 `pending`、`denied`、`expired`、`version_changed`、`indeterminate` 或核准後撤銷）即阻擋出款；即使核准時為 `unlinked` 後續新增轉介也會回傳 `linked` 並阻擋。
3. **未核定政策**：`policy_status="TBD"`；替代退款路徑與處置規則待法遵／業務核定，M04 不自行放行或改寫退款狀態。

## 驗證命令與結果

全部使用 `.venv/bin/python`、`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1`（node 測試需將 `.venv/bin` 置於 `PATH` 前段以讓 `ux5-filing-workbench.test.mjs` 子程序取得含 `pytest` 的 `python3`）。

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 耗時／備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| `pytest -q -rs --tb=short tests/modules/aml_cft/test_ux5_refund_payment_eligibility.py` | 0 | 23 | 0 | 0 | 0.57s（純記憶體全情境） |
| `pytest -q -rs --tb=short tests/modules/aml_cft/{test_contract_worker_http,test_security_automation,test_uat,test_ui_contract,test_ux5_screen_fixture}.py` | 0 | 51 | 0 | 0 | 29.19s（2 warnings，既有 fastapi/starlette deprecation） |
| `pytest -q -rs --tb=short tests/modules/aml_cft/{test_ux5_case_recovery,test_ux5_evidence_selection,test_ux5_filing_composition,test_ux5_filing_http,test_ux5_filing_lifecycle,test_ux5_filing_native_entry,test_ux5_filing_schema,test_ux5_recorded_gap_fix,test_ux5_subflow_behavior,test_ux5_subflow_gap_fixes}.py` | 0 | 107 | 0 | 0 | 963.23s（2 warnings） |
| `pytest -q -rs --tb=short tests/modules/aml_cft/{test_ux5_aml_migration,test_ux5_persistence_recovery,test_ux5_summary_composition}.py` | 0 | 46 | 0 | 0 | 592.78s（PG16 via `pgserver`；2 warnings；含新增 `either` 與 PG16/RLS 測試） |
| **合計：`tests/modules/aml_cft` 全套**（`--collect-only`：`227 tests collected`） | **0** | **227** | **0** | **0** | 與收集總數 227 完全相符，零略過 |
| `pytest -q -rs --tb=short qa/test_ux_v4_aml.py` | 0 | 4 | 0 | 0 | 98.03s（2 warnings） |
| `pytest -q -rs --tb=short tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 20.71s（48 deselected；確認未新增未登記 PG 測試檔） |
| `node --test --test-concurrency=2 --test-reporter=tap tests/modules/aml_cft/ux5-*.test.mjs` | — | 192 | 16 | 0 | 首跑未將 `.venv/bin` 放進 `PATH`，`ux5-filing-workbench.test.mjs:49` 呼叫系統 `/usr/bin/python3` 缺 `pytest` |
| `PATH=".venv/bin:$PATH" node --test --test-concurrency=1 --test-reporter=spec tests/modules/aml_cft/ux5-filing-workbench.test.mjs` | 0 | 16 | 0 | 0 | 84.18s（合併其餘 2 檔 192 例，合計 `208 passed, 0 failed, 0 skipped`） |

## §0.7 交接證據表（對應全部驗收項）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 1. 依權限及租戶查詢原付款關聯，區別確實無關聯和無法判定，無關付款與同客戶其他服務不受影響，中性回應不得暴露調查、申報或限制理由 | `service.py` `AmlCftService.refund_payment_eligibility`；`domain.py` `RefundPaymentEligibility`；`postgres_repository.py` `_Unit.load_payment_eligibility`；`ports.py` `FakeOriginalPayments` | 舊版無付款綁定之中性唯讀查詢入口（`list_aml_check_statuses` 僅回申請層級且為 `atomic` 並無 `refund_service`）→ 新版區別 `unlinked/not_linked`（`eligible=True`）、`linked` 與 `indeterminate`（`eligible=False`），13 種非授權身分先擋 `ForbiddenError`，無關付款與同客戶其他服務不受影響，全狀態及 `repr()` 不含受限欄位／案情／申報／例外字串 | 記憶體 23 例 exit 0；PG16 RLS 測試確認 `app.tenant_id` 隔離、`core.audit_event`/`outbox`/`business_clearance`/`case_file` 列數不變、損毀受限歸檔仍可查詢、撤銷 `SELECT` 權限時 fail-closed 且不洩漏 DSN/SQL | 實際 HTTP 端點阻擋與防止重複出款由 `UX5-REFUND` 接線驗收 |
| 2. 合成案例覆蓋待驗、拒絕、查詢失敗、錯誤租戶、版本已變、過期、核准與核准後撤銷，確認可在兩次讀取及既有持久化重啟後正確反映，失效狀態不可當作核准 | `test_ux5_refund_payment_eligibility.py`；`test_ux5_persistence_recovery.py::test_refund_payment_eligibility_persists_across_two_reads_and_restart`、`test_refund_payment_eligibility_pg_rls_readonly_and_storage_fault` | 舊版無此契約 → 新版全部情境通過（待驗、拒絕、port 缺失／拋錯／`OSError`／DB 故障、客戶不符、錯誤租戶、版本已變含 `clearance_id`/`clearance_version` 與 `unlinked` 帶預期版本、到期邊界 `valid_until <= now`、核准兩讀、核准後開複核轉 `pending`/`denied`）；`either` 每次讀取皆新建 `PostgresRepository` 與 `AmlCftService` | `test_ux5_refund_payment_eligibility.py` exit 0（23/23）；`test_ux5_aml_migration.py` + `test_ux5_persistence_recovery.py` + `test_ux5_summary_composition.py` exit 0（46/46）；`tests/modules/aml_cft` 合計 227/227 零略過；`qa/test_ux_v4_aml.py` exit 0（4/4）；`covers_all_storage` exit 0（1/1）；node 208/208 | 同一候選之 hosted CI 與 Codex2 獨立審查待 handoff 後觸發與裁定 |
| 3. 提供原卡可直接使用的接入點、資料契約及同版 M04 測試，經必要 CI、獨立審查及合併後交接；防止重複出款與 HTTP 驗收仍由 `UX5-REFUND` 交付 | 本文件「給 `UX5-REFUND` 的接入點與資料契約」；`apps/api/src/modules/aml_cft/__init__.py`、`README.md` | 明確記錄入口、權限、欄位表、兩時點重查建議與 `policy_status="TBD"` | 僅異動 `apps/api/src/modules/aml_cft/` 與 `tests/modules/aml_cft/`（`git diff --name-only origin/dev`）；其餘未觸及 | **待辦**：hosted CI、Codex2 獨審、合併，及交回 `UX5-REFUND` 完成退款端接線、防重複出款與 G1 HTTP 驗收 |
