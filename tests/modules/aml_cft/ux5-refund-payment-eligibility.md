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
| `apps/api/src/modules/aml_cft/postgres_repository.py` | `_Unit.load` 新增 `area == "payment_eligibility"`，實作純唯讀 `load_payment_eligibility`（不加列鎖 `FOR UPDATE`、不載入 `case_action`/`screening`/`filing_*`/`object_asset`、不解密受限檔案；`PostgresRepository._run` 仍會取得租戶 `pg_advisory_xact_lock` 以維持快照一致性） |
| `apps/api/src/modules/aml_cft/service.py` | 新增內部唯讀查詢 `AmlCftService.refund_payment_eligibility(...)`；PR #636 退修改為在外部 port 查詢與 `repository.read` 取得狀態後才呼叫 `self._clock()` 取樣 `checked_at`，並一致用於 `valid_until <= checked_at` 與回傳值（含 `indeterminate` 失敗後時間） |
| `apps/api/src/modules/aml_cft/__init__.py` | 匯出 `RefundPaymentEligibility` |
| `apps/api/src/modules/aml_cft/README.md` | 補充此內部唯讀契約之角色、中性狀態、`pg_advisory_xact_lock` 說明、判定時取樣 `checked_at` 與 `policy_status="TBD"` 說明 |
| `tests/modules/aml_cft/test_ux5_refund_payment_eligibility.py` | 純記憶體測試（原 23 例 + PR #636 退修新增 7 例跨界到期、未過期正例與失敗後時間回歸，共 30 例；不含 PG 模式或 `test_ux5_persistence_recovery` 匯入） |
| `tests/modules/aml_cft/test_ux5_persistence_recovery.py` | 擴充 `_service` / `either` 選填參數，新增 `test_refund_payment_eligibility_persists_across_two_reads_and_restart`（memory + PG16，PR #636 退修補入查詢中推進未過期正例與跨界到期拒絕）與 `test_refund_payment_eligibility_pg_rls_readonly_and_storage_fault`（PG16 RLS / 唯讀 / 歸檔獨立 / 讀取故障） |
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
| `checked_at` | `datetime`（dict 為 RFC3339 Z） | 於外部 port 查詢與 repository 鎖定讀取完成、實際進行狀態與效期判定時取樣之時點，並一致用於 `valid_until <= checked_at` 到期比較（`indeterminate` 亦於判定失敗後取樣） |
| `version_changed` | `bool` | 傳入 `expected_clearance_version`／`expected_clearance_id` 與目前狀態不符時為 `True` |
| `policy_status` | `"TBD"` | 替代退款政策尚未核定，固定標示 `TBD` |

防洩密保證：回應與 `repr()` 均**不含** `case_id`、`screening_id`、`risk_level`、`reason_code`、`safe_reason_code`、`restriction_scope`、`release_conditions`、`decided_by`、受限備註或申報內容；外部 port 或 DB 錯誤訊息亦不外洩。

### 3. `approve_refund` 與 `execute_refund` 兩時點重查建議（由 `UX5-REFUND` 接線）

1. **`approve_refund`（`finance_checker` staff）**：呼叫 `refund_payment_eligibility(context, refund.original_payment_id)`。若 `not result.eligible` 則 fail-closed 阻擋核准；若 `result.eligible`，將核准快照記錄 `linkage`、`clearance_id`、`clearance_version`、`expires_at`、`checked_at`（若 `unlinked`，clearance 三欄為 `None`）。
2. **`execute_refund`（`refund_service` service）**：於送出退款供應商前重查 `refund_payment_eligibility(context, refund.original_payment_id, expected_clearance_version=saved_version, expected_clearance_id=saved_id)`。
   - **效期與取樣語意**：M04 於外部 port（`confirmed_payment`、`customer_for`）及 `repository.read`（含 PG16 租戶 `pg_advisory_xact_lock` 等待與 `load_payment_eligibility` 讀取）完成後，才取樣 `checked_at` 並與 `valid_until <= checked_at` 比較。查詢期間若跨過到期邊界，該次重查即刻回傳 `("linked", "expired", eligible=False)` 且 `checked_at == 判定時點`，不會沿用進入查詢前的舊時間誤判放行。
   - **失敗／失效阻擋**：若 `not result.eligible`（涵蓋 `pending`、`denied`、`expired`、`version_changed`、`indeterminate` 或核准後撤銷）即阻擋出款。
   - **`unlinked -> linked` 轉換**：若 `approve_refund` 時為 `unlinked`（`saved_version=None, saved_id=None`），後續若新增轉介且處於 `pending`/`denied`/`expired`，重查會回傳 `eligible=False` 並阻擋；若後續轉介已另外獨立核准（`linkage == "linked", status == "approved", eligible=True`），`UX5-REFUND` 可依政策額外檢查 `result.linkage != saved_linkage` 以要求重走核准。
3. **責任邊界與未核定政策**：M04 僅保證至該次判定後 `checked_at` 為止之中性唯讀點位判定一致性；防止重複出款、核准快照鎖定與 HTTP G1 阻擋驗收仍由 `UX5-REFUND` 交付。`policy_status="TBD"`；替代退款路徑與處置規則待法遵／業務核定，M04 不自行放行或改寫退款狀態。

## PR #636 退修紀錄（Codex2 P1：`09d976c8` → 本次修正候選）

- **缺陷與審查來源**：Codex2 獨審 PR #636（base `11b71a98245df5eada29bdf0d4fb805ab79a22a2` → `09d976c82a5fa578a55fb95d6b9157c88c4f507f`）指出 P1（驗收第 2 項失敗）：`service.py:914` 在 `confirmed_payment`、`customer_for` 與 `repository.read`（以及 `postgres_repository.py` `_run` 的租戶 `pg_advisory_xact_lock` 等待）前先取 `now`，`:984` 比較 `valid_until <= now` 沿用舊時間，導致查詢中到期仍放行。
- **修正內容**：移除函式開頭提前取樣之 `now`；改於 `query(state)` 讀到狀態進行判定時呼叫 `self._clock()` 取得 `checked_at`，並一致用於 `unlinked`、`clearance is None`、`valid_until <= checked_at` 與回傳物件（`indeterminate(checked_at=...)` 預設亦於失敗當下呼叫 `self._clock()`）。
- **最小重現前後結果**（以本機 canonical venv `/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python` 執行相同 `python -c` probe，`Idempotency-Key` 使用符合契約長度之 `refer-repro-1` / `decide-repro-1`，exit 0）：
  - 舊候選 `09d976c82a5fa578a55fb95d6b9157c88c4f507f`：
    - `read1: approved True 2026-07-14 01:02:03+00:00 2026-01-15 01:02:03+00:00`
    - `crossing: approved True expires_at= 2026-07-14 01:02:03+00:00 checked_at= 2026-07-14 01:02:02+00:00 clock_now= 2026-07-14 01:02:03+00:00`（**失敗**：跨界該次仍 `approved/True`）
    - `immediate_reread: expired False checked_at= 2026-07-14 01:02:03+00:00`
  - 本次修正候選（`09d976c8` 之後 PR #636 跟進 commit）：
    - `read1: approved True 2026-07-14 01:02:03+00:00 2026-01-15 01:02:03+00:00`
    - `crossing: expired False expires_at= 2026-07-14 01:02:03+00:00 checked_at= 2026-07-14 01:02:03+00:00 clock_now= 2026-07-14 01:02:03+00:00`（**通過**：跨界該次即拒絕並填入一致 `checked_at`）
    - `immediate_reread: expired False checked_at= 2026-07-14 01:02:03+00:00`

### 本輪退修實跑結果（`PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python`、`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1`）

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 耗時／備註 |
| --- | ---: | ---: | ---: | ---: | --- |
| `python -c` 最小重現 probe（修正前 `09d976c8`） | 0 | — | 重現缺陷 | — | `crossing` 回傳 `approved True`、`checked_at=01:02:02Z` |
| `python -c` 最小重現 probe（修正後） | 0 | 1 | 0 | 0 | `crossing` 回傳 `expired False`、`checked_at=01:02:03Z` |
| `pytest -q -rs --tb=short -p no:cacheprovider tests/modules/aml_cft/test_ux5_refund_payment_eligibility.py` | 0 | 30 | 0 | 0 | 1.64s（原 23 + 新增 7 例：`confirmed_payment`/`customer_for`/`repository_read` 跨界與未過期正例、失敗後時間） |
| `pytest -q -rs --tb=short -p no:cacheprovider tests/modules/aml_cft/test_ux5_persistence_recovery.py -k refund_payment_eligibility` | 0 | 3 | 0 | 0 | 75.83s（31 deselected；memory + PG16 兩讀／跨界／未過期正例 + PG16 RLS／唯讀／讀取故障） |
| `pytest -q -rs --tb=short -p no:cacheprovider tests/modules/aml_cft/{test_contract_worker_http,test_security_automation,test_uat,test_ui_contract,test_ux5_screen_fixture}.py` | 0 | 51 | 0 | 0 | 89.45s（2 warnings，既有 fastapi/starlette deprecation） |
| `pytest -q -rs --tb=short -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 64.47s（48 deselected；確認未新增未登記 PG 測試檔） |

註：其餘前輪（`09d976c8`）已通過但本輪未重跑之項目列於下方「前輪驗證命令與結果」，本次退修未變更其對應程式碼或介面；待 handoff 後由 GitHub bus 記錄同一候選之 hosted CI。

## 前輪驗證命令與結果（`09d976c8`，本輪未重跑項目詳見上表區分）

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
| PR #636 Codex2 P1：查詢中到期仍放行（驗收第 2 項） | `apps/api/src/modules/aml_cft/service.py` `AmlCftService.refund_payment_eligibility`；`apps/api/src/modules/aml_cft/README.md`；`tests/modules/aml_cft/test_ux5_refund_payment_eligibility.py`；`tests/modules/aml_cft/test_ux5_persistence_recovery.py` | 舊候選 `09d976c8`：`confirmed_payment` 將時鐘推至 `expires_at` 時，回傳 `approved/True` 且 `checked_at=01:02:02Z` → 修正版：於外部 port 查詢及 `repository.read` 讀到狀態後才呼叫 `self._clock()`，跨界當次即回傳 `expired/False` 且 `checked_at=01:02:03Z`；未過期前推進仍為 `approved/True` 且 `checked_at` 反映判定後時點；失敗亦回報失敗後時點 | `python -c` probe 前後皆 exit 0；`test_ux5_refund_payment_eligibility.py` exit 0（30/30）；`test_ux5_persistence_recovery.py -k refund_payment_eligibility` exit 0（3/3，含 memory + PG16）；詳見上表「本輪退修實跑結果」 | 同一新候選之 hosted CI 與 Codex2 獨審複查待 handoff 後觸發；PG16 實際 advisory lock 競爭等待僅以單元/重啟替身模擬 |
| 1. 依權限及租戶查詢原付款關聯，區別確實無關聯和無法判定，無關付款與同客戶其他服務不受影響，中性回應不得暴露調查、申報或限制理由 | `service.py` `AmlCftService.refund_payment_eligibility`；`domain.py` `RefundPaymentEligibility`；`postgres_repository.py` `_Unit.load_payment_eligibility`；`ports.py` `FakeOriginalPayments` | 舊版無付款綁定之中性唯讀查詢入口（`list_aml_check_statuses` 僅回申請層級且為 `atomic` 並無 `refund_service`）→ 新版區別 `unlinked/not_linked`（`eligible=True`）、`linked` 與 `indeterminate`（`eligible=False`），13 種非授權身分先擋 `ForbiddenError`，無關付款與同客戶其他服務不受影響，全狀態及 `repr()` 不含受限欄位／案情／申報／例外字串 | 記憶體 30/30 exit 0；PG16 RLS 測試 3/3 exit 0（確認 `app.tenant_id` 隔離、`core.audit_event`/`outbox`/`business_clearance`/`case_file` 列數不變、損毀受限歸檔仍可查詢、撤銷 `SELECT` 權限時 fail-closed 且不洩漏 DSN/SQL | 實際 HTTP 端點阻擋與防止重複出款由 `UX5-REFUND` 接線驗收 |
| 2. 合成案例覆蓋待驗、拒絕、查詢失敗、錯誤租戶、版本已變、過期、核准與核准後撤銷，確認可在兩次讀取及既有持久化重啟後正確反映，失效狀態不可當作核准 | `test_ux5_refund_payment_eligibility.py`；`test_ux5_persistence_recovery.py::test_refund_payment_eligibility_persists_across_two_reads_and_restart`、`test_refund_payment_eligibility_pg_rls_readonly_and_storage_fault` | 舊版無此契約 → `09d976c8` 出現查詢中到期仍放行 → 本次修正候選覆蓋待驗、拒絕、port 缺失／拋錯／`OSError`／DB 故障、客戶不符、錯誤租戶、版本已變、靜態與查詢中到期邊界、查詢中未過期正例、核准兩讀、核准後開複核轉 `pending`/`denied`；`either` 每次讀取皆新建 `PostgresRepository` 與 `AmlCftService` | 本輪：`test_ux5_refund_payment_eligibility.py` exit 0（30/30）；`test_ux5_persistence_recovery.py -k refund_payment_eligibility` exit 0（3/3）；fast M04 suites exit 0（51/51）；`covers_all_storage` exit 0（1/1）。前輪（`09d976c8` 未重跑）：其餘 `tests/modules/aml_cft` 全套 227/227、`qa/test_ux_v4_aml.py` 4/4、node 208/208 | 同一新候選之 hosted CI 與 Codex2 獨立審查待 handoff 後觸發與裁定 |
| 3. 提供原卡可直接使用的接入點、資料契約及同版 M04 測試，經必要 CI、獨立審查及合併後交接；防止重複出款與 HTTP 驗收仍由 `UX5-REFUND` 交付 | 本文件「給 `UX5-REFUND` 的接入點與資料契約」；`apps/api/src/modules/aml_cft/__init__.py`、`README.md` | 明確記錄入口、權限、欄位表、修正後之兩時點重查契約（含 `checked_at` 取樣時點、`unlinked -> linked` 與 `pg_advisory_xact_lock` 說明）與 `policy_status="TBD"` | 僅異動 `apps/api/src/modules/aml_cft/` 與 `tests/modules/aml_cft/`（`git diff --name-only origin/dev`）；其餘未觸及 | **待辦**：hosted CI、Codex2 獨審、合併，及交回 `UX5-REFUND` 完成退款端接線、防重複出款與 G1 HTTP 驗收 |
