# UX5-SERVICE-DEV-21　M13 業務拒絕未留稽核（G13）修正與驗證證據

接回原卡 `UX5-SERVICE`（[project/ux-v5-workpackets/UX5-SERVICE.md](../../../project/ux-v5-workpackets/UX5-SERVICE.md) §4 UC-14-B / C / D / E，W01–W05）與前卡 `UX5-SERVICE-DEV-20`（[ux5-service-subflow-behavior.md](ux5-service-subflow-behavior.md) G13）。原卡 `UX5-SERVICE` 的狀態、相依（`UX5-FOUNDATION`）、畫面與全部外部驗收維持不變。

## 基準與提交資訊

- 候選分支：`claude2/ux5-service-dev-21`，以 merge commit `c7d294cd` 併入原分支 `antigravity2/ux5-service-dev-21`，原 commit SHA 全數保留。
- 開工基準：`0d05083221ad4597baebe8fded78601e0ca85200`（含 `23e45969dfe79910f17790839f462ca072582858`）。候選已含 `origin/dev` 的 `b799d46a`。

| Commit | 內容 |
| --- | --- |
| `66e1fd23` | G13 最小重現測試，修正前 6/6 失敗 |
| `afcbfc47` | M13 產品修正 |
| `962bb7c0`、`03fa26ba` | 證據文件前兩版 |
| `d4a759f1` | 更新兩處舊版 0-audit 斷言 |
| `6dd3c5ef` → `d4158416` | 未指派專業人員可分辨案件是否存在：重現 → 修正 |
| `410869b2` → `027fb03a` | 佐證不存在的拒絕沒有稽核：重現 → 修正。另加 PostgreSQL 保留驗證 |
| `26cffb1a` | 把 PostgreSQL 案例移出專測，改為本文件末段的探針，見「hosted CI 退回」 |
| `96709ee0` → `727d9435` | 獨立審查退回的 F1、F2：重現 → 修正 |

產品碼自 `727d9435eed9b351fc96316680f84f268e78debd` 起未再變更，也是最後測試的版本，其後的 commit 只改本文件。

## hosted CI 退回（候選 `1864250d`）

[run 51591339927](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51591339927) 的 `ux5-uat` 失敗，1 failed / 1181 passed，其餘五個 job 通過：

```text
FAILED tests/e2e/ux5_uat/test_ci_integration.py::test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests
AssertionError: unregistered=['tests/modules/service_cases/test_ux5_recorded_gap_fix.py'], stale=[]
```

- 原因：專測從 `test_ux5_persistence_recovery.py` 匯入 PostgreSQL helper，CI 要求這類測試檔登記在 `.github/workflows/ci.yml` 的 `TARGETS`。產品行為沒有失敗。
- 處理：`ci.yml` 不在本卡範圍，因此把 `test_rejection_audit_survives_postgres_rollback` 原樣移為末段探針。專測由 10 例變為 9 例，其餘斷言不變。
- 結果：上述登記檢查在 `26cffb1a` 通過。同檔 46 例在本機有 45 例通過，`test_checkout_and_pair_across_tool_product_and_mixed_commits` 失敗：它以 symlink 呼叫虛擬環境的 `python3`，因此找不到 `pytest`。這是本機限制，該例在上述 hosted run 通過。`727d9435` 重跑結果相同（虛擬環境置於 PATH，45 passed / 1 failed），新候選以 hosted CI 為準。
- 限制：**這項 PostgreSQL 驗證目前不會在 CI 自動執行**。要恢復自動執行，可把探針併入已登記的 `tests/modules/service_cases/test_ux5_persistence_recovery.py`，需由 Supervisor 補該檔的 `write_scopes`。

該候選之後的 `107ad8c6` 在 [run 51601775477](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51601775477) 六個 job 全部通過，隨後因下節兩項被獨立審查退回。

## 獨立審查退回（候選 `107ad8c630247249dc52574362421cad2e98efef`）

| Finding | 原因 | 修正（`727d9435`） |
| --- | --- | --- |
| F1：`draft_service_response` 引用未核准知識來源，422 `source_ref_not_approved`，稽核 0 筆 | `knowledge_base.approved()` 在 `_run_command` 之前查詢並拋錯 | 查詢移到 `mutate` 開頭。狀態碼、原因碼、欄位不變，仍先於案件查詢與版本檢查 |
| F2：非訊息供應商身分呼叫 `receive_service_response_receipt`，403 `forbidden`，稽核 0 筆 | 直接呼叫 `_authorize_staff` | 改走 `_check_access`，記為 `("service_response", response_id)`。`response_id` 缺漏或不是 UUID 時為空 |

修正前重現（測試為 `96709ee0`，產品碼與 `107ad8c6` 相同）：

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest tests/modules/service_cases/test_ux5_recorded_gap_fix.py -q -rs --tb=short -p no:cacheprovider -k "unapproved_knowledge or receipt_role"
```

退出碼 `1`：

```text
test_unapproved_knowledge_refusals_are_audited_with_case_identity
  -> assert len(added) == 1  /  AssertionError: assert 0 == 1
test_receipt_role_refusals_are_audited
  -> assert len(added) == 1  /  AssertionError: assert 0 == 1
```

`727d9435` 上整份專測 11 passed，退出碼 `0`。F1 案例另確認：案件存在與不存在的回應相同；同一鍵重送每次各留一筆稽核；來源核准後同一鍵可成功一次，再送只回放原草稿。

因為是同類缺口再次漏列，另以語法樹列出每個命令在交易前的全部 `raise` 與外部查詢。修正後，12 個命令在交易前已沒有外部資料查詢，剩下的拒絕逐項列於「沒有業務拒絕稽核的入口」。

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

### 3. 交接後審核補充的兩項重現

`6dd3c5ef`（產品碼仍為 `afcbfc47`）：未指派的 `analyst` 與 `compliance_reviewer` 呼叫結案與記錄履約，案件存在時回 403，不存在時回 404，兩個參數案例都失敗。

`410869b2`（產品碼為 `d4158416`）：

```bash
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest tests/modules/service_cases/test_ux5_recorded_gap_fix.py -q -rs --tb=short -p no:cacheprovider -k "missing_evidence or postgres"
```

```text
test_missing_evidence_refusals_are_audited_with_case_identity
  -> assert len(added) == 1  /  AssertionError: assert 0 == 1
1 failed, 1 passed, 8 deselected in 15.85s
```

通過的一例是 `test_rejection_audit_survives_postgres_rollback`，現為末段探針。它驗證既有修正在 PostgreSQL 上成立，不是缺陷重現。

## 修正摘要（`apps/api/src/modules/service_cases/service.py`）

1. **刪除舊路徑 `_audit_failure` 並統一為 `_record_rejection`**：移除原本寫入 `aggregate_type="security"` 且漏傳 `aggregate_id` 的 `_audit_failure`，改以單一 `_record_rejection(..., aggregate_type="service_case", aggregate_id=...)` 與 `_check_access(...)` 處理所有拒絕稽核。`service.py` 內無任何 `_audit_failure` 殘留；`postgres_repository.py:62` 僅剩一行歷史註解文字提及 `_audit_failure`（無程式呼叫，且該檔不在核准 `write_scopes` 內，未修改）。
2. **涵蓋全部 12 個 M13 命令與 `get_service_costs`**：
   - `create_service_case`：角色檢查經 `_check_access`（`aggregate_id=None`）；`customer_mismatch`、客戶 `service_origin` 限制、年度回顧非員工限制移入 `_run_command` 的 `authorize`；`original_content_asset_id`、`contract_service_unavailable`、`annual_obligation_required`、`service_contact_consent_required` 移入 `mutate`，業務拒絕後在獨立稽核交易留存 1 筆 `rejected` 紀錄且不留業務資料、outbox 或冪等收據。
   - `receive_annual_review_due`：授權經 `_check_access`（`_authorize_annual_review_ingest`），並以 `rejection_target` 在定位既有或新開案件後帶入 `case_id`。
   - `update_annual_review`、`record_service_fulfillment`、`add_case_interaction`、`assign_service_case`、`escalate_service_case`、`draft_service_response`、`resolve_service_case`、`reopen_service_case`、`send_service_response`：全部在 `_check_access` 與 `_run_command` 傳入 `aggregate_type="service_case"` 與可辨識之 `aggregate_id=case_id`（前置檢查使用 `_safe_uuid(case_id)` 避免非 UUID 汙染稽核鍵）。`add_case_interaction` 的 `customer_direction_forbidden` 移入 `authorize`（於案件查詢前拒絕）。
   - `approve_service_response_draft`：查詢草稿前以 `("response_draft", draft_id)` 稽核，查詢草稿後改以 `("service_case", draft.case_id)` 稽核。
   - `get_service_costs`：改呼叫 `_record_rejection(..., aggregate_id=None)`（保留既有 `test_ux5_cost_http.py:95` 與 `test_ux5_service_costs.py:328` 對 `aggregate_id is None` 的斷言）。
3. **保留既有前置驗證順序與 Webhook 行為**：`Idempotency-Key` 格式／重複檢查仍維持於 `_run_command` 的交易前抛出 422（不寫稽核雜訊）；`receive_service_response_receipt` 只有角色檢查改為留稽核，其餘拒絕維持原行為，見「沒有業務拒絕稽核的入口」。
4. **消除客戶端 404 存在性洩漏**：`_stored_case` 原先回傳 `"service case was not found"`，而 `_authorize_case_actor` 回傳 `"resource was not found"`，使非本人客戶可區分案件是否存在。統一 `_stored_case` 為 `NotFoundError("resource was not found")`，與跨租戶與無權限拒絕行為一致。
5. **消除未指派專業人員的存在性洩漏**：`resolve_service_case` 與 `record_service_fulfillment` 改經 `_case_visible_to_staff` 取得案件。看不到該案的專業人員，不論案件是否存在都得到相同的 403。可讀取全部案件的客服人員仍會收到 404。
6. **佐證不存在的拒絕納入稽核**：`add_case_interaction`（`content_asset_id`、`recording_consent_evidence_id`）與 `escalate_service_case`（`minimum_necessary_context_asset_id`）的 `evidence_not_found` 移入 `mutate`，與建案、結案、重開一致。狀態碼、原因碼與欄位不變，仍先於案件查詢與版本檢查。
7. **知識來源核准與回條角色拒絕納入稽核**：見「獨立審查退回」F1、F2。

## 修正後驗證結果（§0.7 對照表）

環境：Python 3.12.3、合成資料與假供應商，PostgreSQL 案例使用 `pgserver` 暫存 PostgreSQL 16。測試皆在 `727d9435` 分段執行並等待結束。

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令與結果 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 引用 G13 原文並列出最新主線重現 | `ux5-service-subflow-behavior.md` G13 列與重現清單 | `0d050832` 6 例皆 `audits 0` | 見上方兩節 | 無 |
| 修正前從正式入口重現失敗 | `test_ux5_recorded_gap_fix.py` | `66e1fd23` 6 failed、`6dd3c5ef` 2 failed、`410869b2` 1 failed、`96709ee0` 2 failed | 見上方各重現段落 | 無 |
| 每次業務拒絕恰有一筆稽核，含操作者、動作、原因碼與案件 | `_record_rejection`、`_check_access`、`_run_command` | 專測 11 passed。DEV-20 G13 探針 M13 5 例由 `audits 0` 變為 `audits 1` | 專測退出 0。DEV-20 探針 5 passed / 1 failed，退出 1，失敗的是 M14 `refund_approval` | 新建案被拒時尚無案件，`aggregate_id` 為空。M14 不在範圍 |
| 拒絕稽核在業務交易回復後保留 | `_record_rejection` 另開交易 | PostgreSQL 上指派 403 與 412、建案 409、草稿 422、回條角色 403 各只新增 1 筆 `core.audit_event`，案件、outbox、冪等列數不變 | 末段探針 1 passed，退出 0 | 暫存資料庫，非正式環境。未納入 CI 自動執行 |
| 拒絕不改變狀態與版本，不產生對外事件 | `_assert_single_rejection` | 除 `audit_events` 外完整 `StoreState` 相同 | 專測退出 0 | 無 |
| 越權、過期版本、重送不重複建立 | 專測第 1–4 例，以及 `test_ux5_idempotency_headers.py`、`test_ux5_annual_review.py` | 失敗轉通過 | 專測與 G 段退出 0 | 無 |
| 拒絕回應不洩漏案件是否存在 | `_stored_case`、`_case_visible_to_staff` | 跨租戶、無權限員工、他人客戶、未指派專業人員的回應內容相同 | 兩個 `do_not_leak_case_existence` 測試通過 | 無 |
| 舊稽核寫法已刪除 | `_audit_failure` 已移除 | `service.py` 只剩 `_record_rejection` | `grep -rn "_audit_failure" apps/api/src/modules/service_cases` 只剩 `postgres_repository.py:62` 註解 | 該檔不在範圍，註解未改 |
| 模組全套與 `qa/test_ux_v4_service.py` | 見下表 | 336 passed / 0 failed / 0 skipped，qa 5 passed | 全部退出 0 | 無略過項目 |
| 差異只含核准範圍，CI 與獨立審查 | `git diff --name-only origin/dev HEAD` | 5 個核准檔案 | `validate_contracts.py`、`check_public_repository.py`、`git diff --check` 退出 0 | 新候選的 hosted CI 與獨立審查於推送後進行 |

### 分段測試明細（`727d9435`）

| 區段 | 檔案 | 通過 | 失敗 | 略過 | 耗時 | 退出碼 |
| --- | --- | --- | --- | --- | --- | --- |
| REST | 除 E、G 外的全部測試檔，含專測 11 例 | 279 | 0 | 0 | 622.30s | 0 |
| E | `test_ux5_service_subflow_behavior.py` | 19 | 0 | 0 | 540.29s | 0 |
| G | `test_ux5_idempotency_headers.py`、`test_ux5_annual_review.py` | 38 | 0 | 0 | 84.42s | 0 |
| **合計** | `tests/modules/service_cases` | **336** | **0** | **0** | — | **0** |
| F | `qa/test_ux_v4_service.py` | 5 | 0 | 0 | 134.13s | 0 |

三組同時執行，耗時不可與前版比較。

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

2. **沒有業務拒絕稽核的入口**
   - **12 個命令的交易前檢查**：只看請求本身、不查外部資料，回 422 `validation_error` 或 428，不寫稽核。包括欄位格式與必填、`Idempotency-Key`、`receive_annual_review_due` 與 `update_annual_review` 的版本必填，以及三種較接近業務規則的檢查：
     - 建案的 `service_origin` 與類別不符，或非活動追蹤卻帶 `contact_consent_id`。
     - `record_service_fulfillment` 的時間在未來，或核准與發送的 `valid_until` 已過。
     - 非員工或非 inbound 的互動帶 `external_message_id`。
   - **`receive_service_response_receipt` 角色檢查之後的拒絕**，全部維持原行為，不寫稽核：

     | 拒絕 | 回應 | 約束此行為的既有測試 |
     | --- | --- | --- |
     | 欄位格式與必填、`Integration-Key-Id` 缺漏 | 422 `validation_error` | 無快照斷言 |
     | `provider_receipt_asset_id` 不存在 | 422 `evidence_not_found` | 無 |
     | `Idempotency-Key` 缺漏或重複 | 422 `validation_error` | `test_ux5_idempotency_headers.py:278` 要求快照不變 |
     | 時間戳格式或逾時、nonce 格式 | 422 `validation_error` | `test_m13_contract_worker_http.py:457` 只驗欄位名稱 |
     | 金鑰未登記 | 403 `integration_key_unknown` | `test_m13_contract_worker_http.py:457` 只驗原因碼 |
     | 簽章錯誤 | 403 `webhook_signature_invalid` | `test_ux5_json_request_contract.py:171`、`test_ux5_idempotency_headers.py:278` 要求快照不變 |
     | nonce 重放 | 409 `webhook_nonce_replayed` | 同上兩例要求快照不變 |

     這些測試都以訊息供應商身分呼叫，不涵蓋角色拒絕。
   - 除 `get_service_costs` 外，讀取入口遭拒仍不寫稽核。G13 只列命令，本卡未擴大。

## 保留給原卡 `UX5-SERVICE` 與後續接手

- 本卡僅完成 M13 業務拒絕稽核路徑（G13 的 M13 部分）與案件存在性洩漏修正；其餘 DEV-20 缺口（G1–G12、G14–G19）、G13 的 M14 部分、S14.1–S14.3 前端畫面、正式供應商、完整 UAT 及 `UX5-FOUNDATION` 相依皆保留給原卡 `UX5-SERVICE`。
- 後續步驟：由未參與實作與推送者（Claude）獨立審查，並以同一 SHA 的 hosted CI 為準。合併後把剩餘缺口接回 `UX5-SERVICE`。

## PostgreSQL 保留驗證探針

在正式 repository 上確認拒絕只新增一筆 `core.audit_event`，案件、outbox 與冪等列數不變。使用 `pgserver` 暫存資料庫與合成資料。

```bash
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/service_cases/ux5-recorded-gap-fix.md > /tmp/ux5_rejection_audit_pg.py
PYTHONPATH=.:apps/api/src .venv/bin/python -m pytest -q -rs -p no:cacheprovider --rootdir=. /tmp/ux5_rejection_audit_pg.py
```

```python
"""PostgreSQL retention of M13 refusals. Synthetic data only."""
from uuid import uuid4

from modules.service_cases.http import M13Controller
from tests.modules.service_cases.conftest import TENANT, case_body, create_case, draft_body
from tests.modules.service_cases.test_ux5_persistence_recovery import _agent, _build_service, _supervisor, cluster, pg  # noqa: F401


def test_rejection_audit_survives_postgres_rollback(pg):  # noqa: F811
    """On the production repository the refusal commits exactly one audit row and nothing else."""
    staff, supervisor = _agent(), _supervisor()
    case_id = create_case(_build_service(pg.dsn), staff, "pg-rejection-001").data["id"]
    assign = {"assignee_id": staff.actor_id, "reason_code": "assign"}
    response_id = str(uuid4())

    def counts():
        return tuple(
            pg.db.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"]
            for table in ("support.case_file", "core.outbox", "core.idempotency_record", "core.audit_event")
        )

    for op, actor, path, body, version, status, code, kind, target in [
        ("assign_service_case", staff, {"case_id": case_id}, assign, 1, 403, "forbidden", "service_case", case_id),
        ("assign_service_case", supervisor, {"case_id": case_id}, assign, 9, 412, "stale_version", "service_case", case_id),
        ("draft_service_response", staff, {"case_id": case_id}, draft_body(approved_source_refs=[str(uuid4())]),
         1, 422, "source_ref_not_approved", "service_case", case_id),
        ("receive_service_response_receipt", staff, {}, {"response_id": response_id},
         None, 403, "forbidden", "service_response", response_id),
        ("create_service_case", staff, {}, case_body(
            category="contract", service_origin="contract_service",
            contract_id=str(uuid4()), contract_service_id=str(uuid4()),
        ), None, 409, "contract_service_unavailable", "service_case", None),
    ]:
        corr = str(uuid4())
        headers = {"X-Correlation-Id": corr, "Idempotency-Key": "pg-rejected-command"}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        *business, audits = counts()
        # A fresh repository per command: nothing is carried over in process memory.
        resp = M13Controller(_build_service(pg.dsn)).handle(op, actor, path=path, body=body, headers=headers)
        assert (resp.status, resp.body["code"]) == (status, code), resp.body
        assert counts() == (*business, audits + 1)
        row = pg.db.execute("SELECT * FROM core.audit_event WHERE correlation_id=%s", (corr,)).fetchone()
        assert (str(row["tenant_id"]), str(row["actor_id"])) == (TENANT, actor.actor_id)
        assert (row["action"], row["resource_type"], row["outcome"]) == (f"m13.{op}", f"support.{kind}", "denied")
        assert row["redacted_changes"]["reason_code"] == code
        # Storage requires a resource id; a refusal that opened no case points at its own audit row.
        assert str(row["resource_id"]) == (target or str(row["id"]))
    final = _build_service(pg.dsn).get_service_case(supervisor, case_id).data
    assert (final["version"], final["state"]) == (1, "new")
```
