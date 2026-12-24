# UX5-SERVICE-DEV-21　M13 業務拒絕未留稽核（G13）修正與驗證證據

接回原卡 `UX5-SERVICE`（[project/ux-v5-workpackets/UX5-SERVICE.md](../../../project/ux-v5-workpackets/UX5-SERVICE.md) §4 UC-14-B / C / D / E，W01–W05）與前卡 `UX5-SERVICE-DEV-20`（[ux5-service-subflow-behavior.md](ux5-service-subflow-behavior.md) G13）。原卡 `UX5-SERVICE` 的狀態、相依（`UX5-FOUNDATION`）、畫面與全部外部驗收維持不變。

## 基準與提交資訊

- 分支：`antigravity2/ux5-service-dev-21`
- 工作樹：`.artifacts/worktrees/auto/antigravity2-ux5-service-dev-21`
- 開工基準 SHA：`0d05083221ad4597baebe8fded78601e0ca85200`（已驗證包含 `23e45969dfe79910f17790839f462ca072582858`，`git merge-base --is-ancestor` 退出 0）。期間 `origin/dev` 前進至 `b5437d063c807591f95df925000bb54d2dda9246`（無關 PR #524 `UX5-ATTRIBUTION-DEV-14`），依分支策略保留原基準。
- Commit 1（最小重現測試，修改前 6/6 失敗）：`66e1fd2339cbf36fba0fbb7002e8cd9ddac036a4`
- Commit 2（M13 產品修正）：`afcbfc4770c8d89a4d0d649d1c7cf8657c0c2635`
- Commit 3（初版 G13 證據文件與範圍回報）：`962bb7c0a86cf03ad400e9331df3316fe4a7ca3a`
- Commit 4（更新兩處舊版 0-audit 斷言）：`d4a759f17ad5329f42e4ac6440185869cd8b8f73`
- Commit 5：本文件（完整候選 SHA 以 `git rev-parse HEAD` 為準）。
- **環境與推送說明**：本地實作、兩處舊版 0-audit 斷言更新與全套分段測試皆已全綠通過（退出碼 0）。本環境無 GitHub 推送憑證，依派工第 7 點僅在本卡分支建立本地提交並保持工作樹乾淨，未嘗試推送或 `handoff`；待 Supervisor 安排 Claude2 沿同一分支 `antigravity2/ux5-service-dev-21` 推送，並交由未參與實作與推送之合格者獨立審查。

## DEV-20 缺口表 G13 原文與範圍核對

引自 `tests/modules/service_cases/ux5-service-subflow-behavior.md` 第 168 行：

> | G13（B-E02、C-E01、D-N01、D-E03、E-N01、E-E02 及其他交易前拒絕） | 稽核均為 0 筆：指派、轉交、建案及 M14 退款核准的角色拒絕（403），契約外服務 `contract_service_unavailable`（409），無聯絡同意 `service_contact_consent_required`（409） | 拒絕留有稽核 | `service.py` `_authorize_staff`、`_authorize_case_create`，以及 `create_service_case` 在 `_run_command` 之前的契約與同意檢查。`finance_control/service.py` `_authorize` |

引自 `tests/modules/service_cases/ux5-service-subflow-behavior.md` 第 404–434 行（G13 重現清單）：

- `assignment`（M13，`POST /service-cases/{case_id}/assignment`，403 `forbidden`）
- `escalations`（M13，`POST /service-cases/{case_id}/escalations`，403 `forbidden`）
- `create`（M13，`POST /service-cases`，403 `forbidden`）
- `refund_approval`（**M14 範圍外**，`POST /finance/refunds/{refund_id}/approval`，403 `forbidden`）
- `contract_service`（M13，`POST /service-cases`，409 `contract_service_unavailable`）
- `contact_consent`（M13，`POST /service-cases`，409 `service_contact_consent_required`）

## 修正前重現命令與輸出（基準 `0d050832`）

### 1. DEV-20 G13 探針（修正前）

```bash
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/service_cases/ux5-service-subflow-behavior.md > /tmp/ux5_service_gaps_check.py
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -s --tb=line -p no:cacheprovider --rootdir=. /tmp/ux5_service_gaps_check.py -k test_g13
rm -f /tmp/ux5_service_gaps_check.py
```

退出碼 `1`（6 failed, 21 deselected, 76.36s）：

```text
G13 assignment 403 forbidden audits 0
FG13 escalations 403 forbidden audits 0
FG13 create 403 forbidden audits 0
FG13 refund_approval 403 forbidden audits 0
FG13 contract_service 409 contract_service_unavailable audits 0
FG13 contact_consent 409 service_contact_consent_required audits 0
6 failed, 21 deselected, 2 warnings in 76.36s (0:01:16)
```

### 2. 新增回歸測試 `test_ux5_recorded_gap_fix.py`（修正前）

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest tests/modules/service_cases/test_ux5_recorded_gap_fix.py -q -rs --tb=short
```

退出碼 `1`（6 failed, 25.49s）：

```text
test_g13_m13_pre_transaction_refusals_are_audited_with_case_identity
  -> AssertionError: assert 0 == 1 (len(added) == 0)
test_other_m13_command_refusals_are_audited_with_identifiable_target
  -> AssertionError: assert 0 == 1 (len(added) == 0)
test_stale_version_and_in_transaction_conflicts_keep_rejection_audit_only
  -> AssertionError: assert 'security' == 'service_case'
test_rejected_retries_and_succeeded_replay_never_duplicate_data
  -> AssertionError: assert 0 == 1 (len(added) == 0)
test_unauthorized_and_cross_tenant_refusals_do_not_leak_case_existence
  -> 首次因 OTHER_TENANT 未註冊合成資產回 422 evidence_not_found；補齊資產後再跑單例，
     額外捕捉到真實存在性洩漏：{'detail': 'resource was not found'} != {'detail': 'service case was not found'}（退出碼 1，2.73s）
test_single_unified_rejection_audit_path
  -> AssertionError: assert False (hasattr(ServiceCaseService, '_record_rejection'))
```

## 修正摘要（`apps/api/src/modules/service_cases/service.py`）

1. **刪除舊路徑 `_audit_failure` 並統一為 `_record_rejection`**：移除原本寫入 `aggregate_type="security"` 且漏傳 `aggregate_id` 的 `_audit_failure`，改以單一 `_record_rejection(..., aggregate_type="service_case", aggregate_id=...)` 與 `_check_access(...)` 處理所有拒絕稽核。`service.py` 內無任何 `_audit_failure` 殘留；`postgres_repository.py:62` 僅剩一行歷史註解文字提及 `_audit_failure`（無程式呼叫，且該檔不在核准 `write_scopes` 內，未修改）。
2. **涵蓋全部 12 個 M13 命令與 `get_service_costs`**：
   - `create_service_case`：角色檢查經 `_check_access`（`aggregate_id=None`）；`customer_mismatch`、客戶 `service_origin` 限制、年度回顧非員工限制移入 `_run_command` 的 `authorize`；`original_content_asset_id`、`contract_service_unavailable`、`annual_obligation_required`、`service_contact_consent_required` 移入 `mutate`，業務拒絕後在獨立稽核交易留存 1 筆 `rejected` 紀錄且不留業務資料、outbox 或冪等收據。
   - `receive_annual_review_due`：授權經 `_check_access`（`_authorize_annual_review_ingest`），並以 `rejection_target` 在定位既有或新開案件後帶入 `case_id`。
   - `update_annual_review`、`record_service_fulfillment`、`add_case_interaction`、`assign_service_case`、`escalate_service_case`、`draft_service_response`、`resolve_service_case`、`reopen_service_case`、`send_service_response`：全部在 `_check_access` 與 `_run_command` 傳入 `aggregate_type="service_case"` 與可辨識之 `aggregate_id=case_id`（前置檢查使用 `_safe_uuid(case_id)` 避免非 UUID 汙染稽核鍵）。`add_case_interaction` 的 `customer_direction_forbidden` 移入 `authorize`（於案件查詢前拒絕）。
   - `approve_service_response_draft`：查詢草稿前以 `("response_draft", draft_id)` 稽核，查詢草稿後改以 `("service_case", draft.case_id)` 稽核。
   - `get_service_costs`：改呼叫 `_record_rejection(..., aggregate_id=None)`（保留既有 `test_ux5_cost_http.py:95` 與 `test_ux5_service_costs.py:328` 對 `aggregate_id is None` 的斷言）。
3. **保留既有前置驗證順序與 Webhook 行為**：`Idempotency-Key` 格式／重複檢查仍維持於 `_run_command` 的交易前抛出 422（不寫稽核雜訊）；`receive_service_response_receipt` 未更動（既有 webhook 測試明確要求 422/403/409 快照不變）。
4. **消除客戶端 404 存在性洩漏**：`_stored_case` 原先回傳 `"service case was not found"`，而 `_authorize_case_actor` 回傳 `"resource was not found"`，使非本人客戶可區分案件是否存在。統一 `_stored_case` 為 `NotFoundError("resource was not found")`，與跨租戶與無權限拒絕行為一致。

## 修正後驗證結果（§0.7 對照表）

環境：Python 3.12.3、pytest 9.2.0、`.venv/bin/python`、合成資料與假供應商；`test_ux5_persistence_recovery.py` 使用 `pgserver` 暫存 PostgreSQL 16。全部指令均加上 `PYTHONPATH=.:apps/api/src`。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 引用 G13 原文並列出最新主線重現結果 | `ux5-service-subflow-behavior.md:168,404-434` | `0d050832` 重現 6/6 失敗（均 `audits 0`） | 見本文「DEV-20 缺口表 G13 原文與範圍核對」與「修正前重現命令與輸出」 | 無 |
| 修正前從正式 HTTP／服務入口重現失敗並留命令與輸出 | `test_ux5_recorded_gap_fix.py`（Commit 1 `66e1fd23`） | DEV-20 探針 6 failed (`audits 0`)；`test_ux5_recorded_gap_fix.py` 6 failed（退出 1） | `task-69`（探針，退出 1，76.36s）、`task-129`（專測，退出 1，25.49s）及客戶端 Oracle 單例（退出 1，2.73s） | 無 |
| 修正後同一案例通過，每次業務拒絕恰有一筆稽核（操作者、動作、原因碼、可辨識案件） | `service.py` `_record_rejection`、`_check_access`、`_run_command` 及 12 個 command | `6 failed` → `6 passed, 0 failed, 0 skipped`；DEV-20 探針 M13 `5 passed`（均 `audits 1`） | `test_ux5_recorded_gap_fix.py`（`d4a759f1`）退出 0（22.99s）；前輪 `afcbfc47` DEV-20 G13 探針退出 1（M13 5 pass / M14 `refund_approval` 1 fail，77.39s） | M14 `refund_approval` 屬範圍外 `finance_control/service.py` |
| 業務拒絕不改變案件狀態與版本且不產生對外事件 | `service.py` `_run_command`、`test_ux5_recorded_gap_fix.py` `_assert_single_rejection` | 通過：比對排除 `audit_events` 後之完整 `StoreState`、`status`、`version`、`outbox` 皆完全相同 | 同上 `test_ux5_recorded_gap_fix.py` 退出 0（22.99s）；PG16 `test_ux5_persistence_recovery.py` 10 passed（47.09s，退出 0） | 僅測合成租戶與本機 `pgserver`，未連正式 DB |
| 包含越權遭拒、過期版本遭拒及同命令重送不重複建立資料的負向案例 | `test_ux5_recorded_gap_fix.py`、`test_ux5_idempotency_headers.py`、`test_ux5_annual_review.py` | 3 項負向專測全數從失敗轉通過；2 處舊版 0-audit 斷言已更新並驗證拒絕稽核與重送無副作用 | `test_ux5_recorded_gap_fix.py` 6 passed（22.99s，退出 0）；Segment G 38 passed（45.82s，退出 0） | 無 |
| 跨租戶或無權限的拒絕回應不洩漏案件是否存在 | `service.py` `_stored_case` 統一訊息；`test_unauthorized_and_cross_tenant_refusals_do_not_leak_case_existence` | 發現並消除 `"service case was not found"` vs `"resource was not found"` 差異；跨租戶 404 與受害租戶 0 筆稽核通過 | 同上 `test_ux5_recorded_gap_fix.py` 退出 0（22.99s） | 無 |
| 被取代的稽核寫法已刪除且模組內無新舊兩套路徑 | `service.py` 移除 `_audit_failure` | `hasattr(ServiceCaseService, '_audit_failure')` 為 `False`；`_record_rejection` 為唯一拒絕稽核路徑 | `grep -rn "_audit_failure" apps/api/src/modules/service_cases/` 僅剩 `postgres_repository.py:62` 一行歷史註解 | `postgres_repository.py` 不在 `write_scopes`，註解未改 |
| `tests/modules/service_cases` 全套與 `qa/test_ux_v4_service.py` 退出 0，新增案例零略過 | 分段前景執行（見下表，皆於 `d4a759f1` 執行） | 新增 6/0/0；`tests/modules/service_cases` 20 檔合計 **331 passed / 0 failed / 0 skipped**（全數退出 0）；`qa/test_ux_v4_service.py` **5 passed / 0 failed / 0 skipped**（退出 0） | 全數區段退出 0；既有略過項目：無 | 無 |
| 差異只含核准範圍且同版 CI 通過並由未參與實作與推送者獨立審查 | `git diff --name-only origin/dev...HEAD` | 僅含 5 個核准檔案：`service.py`、`test_ux5_recorded_gap_fix.py`、`test_ux5_idempotency_headers.py`、`test_ux5_annual_review.py`、`ux5-recorded-gap-fix.md`；`validate_contracts.py`、`check_public_repository.py`、`git diff --check` 退出 0 | `validate_contracts.py` 退出 0（14 modules, 240 ops, 407 schemas, 64 events, 447 positive / 475 negative）；`check_public_repository.py` 退出 0（2291 files） | 本環境無推送憑證；尚未推送、未跑 hosted CI、未獨審 |

### 分段測試明細（於 `d4a759f1` 執行，全部 0 skipped，既有略過項目：無）

| 區段 | 檔案 | 通過 | 失敗 | 略過 | 耗時 | 退出碼 |
| --- | --- | --- | --- | --- | --- | --- |
| New | `test_ux5_recorded_gap_fix.py` | 6 | 0 | 0 | 22.99s | 0 |
| A | `test_m13_case_timeline.py`, `test_m13_contract_worker_http.py`, `test_m13_security_automation.py`, `test_m13_uat.py`, `test_m13_ui_contract.py` | 50 | 0 | 0 | 75.98s | 0 |
| B | `test_ux5_closure_evidence.py`, `test_ux5_cost_composition.py`, `test_ux5_cost_http.py`, `test_ux5_cost_provider_injection.py`, `test_ux5_cost_transactions.py`, `test_ux5_service_costs.py` | 148 | 0 | 0 | 165.70s | 0 |
| C | `test_ux5_crm_annual_lifecycle.py`, `test_ux5_json_request_contract.py`, `test_ux5_qualification_provider_injection.py`, `test_ux5_storage_codec.py` | 60 | 0 | 0 | 164.08s | 0 |
| D | `test_ux5_persistence_recovery.py`（暫存 PG16 `pgserver`） | 10 | 0 | 0 | 47.09s | 0 |
| E | `test_ux5_service_subflow_behavior.py` | 19 | 0 | 0 | 350.48s | 0 |
| G | `test_ux5_idempotency_headers.py`, `test_ux5_annual_review.py` | 38 | 0 | 0 | 45.82s | 0 |
| **合計** | `tests/modules/service_cases` 全套（20 檔） | **331** | **0** | **0** | — | **0** |
| F | `qa/test_ux_v4_service.py` | 5 | 0 | 0 | 90.29s | 0 |
| G13 Probe（前輪 `afcbfc47`） | DEV-20 文件內嵌 `test_g13`（M13 5 例 + M14 1 例） | 5 | 1 | 0 | 77.39s | 1 |

## 既有測試更新與範圍外保留項

### 已擴充 `write_scopes` 並完成更新的 2 支既有測試檔（Commit 4 `d4a759f1`）

1. **`tests/modules/service_cases/test_ux5_idempotency_headers.py:113`**（`test_platform_authentication_and_role_precede_key_error`）
   - 原問題：`service-supervisor` 呼叫 `POST /api/v1/service-cases` 遭 403 `forbidden` 後，舊測試斷言 `assert repository.snapshot() == before`（編碼了修正前 G13 零稽核行為）。
   - 已修正：於 `status == 403` 時斷言新增 1 筆 `AuditEvent(action='m13.create_service_case', actor_id=str(PERSONAS_BY_KEY[persona].id), aggregate_type='service_case', aggregate_id=None, result='rejected', reason_code='forbidden')`，且排除該事件後其餘 22 個欄位完全不變（並將 `before = after` 以核對後續 422 請求不產生額外稽核或副作用）。
2. **`tests/modules/service_cases/test_ux5_annual_review.py:293`**（`test_authority_timeout_recovery_and_receipt_with_revoked_scope`）
   - 原問題：撤權呼叫 `receive_annual_review_due` 遭 403 `forbidden` 後，舊測試斷言 `assert service.repository.snapshot() == before`。
   - 精確範圍說明：`before` 於初始 503 逾時與 201 建案成功後才擷取（第 288 行），因此 `before` 與 `after_denied` 之間僅差撤權 403 呼叫所產生的 1 筆 `forbidden` 拒絕稽核。
   - 已修正：斷言撤權呼叫回 403 `forbidden` 並新增 1 筆 `AuditEvent(action='m13.receive_annual_review_due', actor_id=caller.actor_id, aggregate_type='service_case', aggregate_id=None, result='rejected', reason_code='forbidden')` 且其餘欄位不變，後續合法 `replay` 則維持 `service.repository.snapshot() == after_denied`（0 筆新增稽核與副作用）。

### 範圍外保留項（M14 財會模組）

1. **`apps/api/src/modules/finance_control/service.py`（`_authorize` — G13 `refund_approval`）**
   - 屬 M14 財會模組，依派工第 4 點明確禁止跨領域修改，仍維持 `audits 0`，應交回 `UX5-REFUND` / M14 處理。

## 保留給原卡 `UX5-SERVICE` 與後續接手

- 本卡僅完成 M13 業務拒絕稽核路徑（G13 的 M13 部分）與客戶端 404 存在性洩漏修正；其餘 DEV-20 缺口（G1–G12、G14–G19）、G13 的 M14 部分、S14.1–S14.3 前端畫面、正式供應商、完整 UAT 及 `UX5-FOUNDATION` 相依皆保留給原卡 `UX5-SERVICE`。
- 後續步驟：本分支與全套測試已在本地就緒 → 由 Supervisor 安排 Claude2 推送 `antigravity2/ux5-service-dev-21` → 由未參與實作與推送者進行獨立審查與同版 CI。
