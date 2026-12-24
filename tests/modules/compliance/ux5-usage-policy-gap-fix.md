# UX5-COMPLIANCE-DEV-18｜UC-18-C-E02（G10）缺口選擇、重現與修正證據

接回母卡 **UX5-COMPLIANCE**（UC-18-C、W04、S18.3）。母卡的 `UX5-FOUNDATION` 相依、S18.1 至 S18.3 畫面與全部正式驗收保留不變。本卡僅在核准的 `compliance` 後端範圍內修正單一缺口，不代行外部操作、不自訂正式申報期限／保存年限／核決層級。

## 版本與環境

- 分支：`antigravity2/ux5-compliance-dev-18`
- 基底：`origin/dev@b799d46a`（`git merge-base --is-ancestor 7e06ced144f7e64f8ac0e3f53c77b1c8f0d53b0a HEAD` 通過）
- 修正前重現提交：`8574564843d8234888cdb5fd0535aac9b995f839`
- Python：`.venv/bin/python`（Python 3.12.3、pytest），`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`
- 新測試不直接連 PostgreSQL，全部採用 `create_app` / `TestClient` 與合成 provider。
- **推送限制**：本環境無 GitHub 推送憑證，依 Task Brief 第 8 點未執行 `git push`。

## DEV-17 既有缺口在最新主線（`b799d46a`）的逐項重現結果

依據 `tests/modules/compliance/ux5-subflow-behavior.md` 末段 11 個缺口案例實跑（`EXIT: 1`，11 failed）：

| 編號 | 對應案例 | 重現結果（`b799d46a`） | 涉及範圍與能否納入本卡 |
| --- | --- | --- | --- |
| G1 | A-N01、A-E01 | FAIL（`422 == 201`，無 `claims` 欄位） | 需改 `api/openapi.yaml`、`apps/admin`（禁用） |
| G2 | A-N01、A-E02 | FAIL（`(422, 201) == (201, 409)`，無有效期欄位且十年後仍可使用） | 優先序 3。通路改變已阻擋；到期需改 `api/openapi.yaml`（`additionalProperties: false`，禁用）且正式有效期仍 `TBD` |
| G3 | B-N01 | FAIL（`422 == 201`，無講者／活動時間／同意欄位） | 需改 `api/openapi.yaml`（禁用）及跨 UC-11 協調 |
| G4 | B-E02 | FAIL（`200 == 409`，`filing_type == "TBD"` 仍結案 `closed`） | 優先序 1，**無法於本卡修正**：需改 `usage_review.py`（不在 `write_scopes`），`filing_type` 為 `TBD`（禁止自訂正式申報規則），且 `CLOSE` 契約無申報回執欄位 |
| G5 | B-E02 | FAIL（`[] == ['synthetic-event-01']`，撤回核准未建立待撤清單） | 優先序 1，**無法於本卡修正**：需改 `usage_review.py`（不在 `write_scopes`）；`recorded_uses()` / `view()` 假設案件承載不合格使用；且正式 PostgreSQL 模式下 `events/registry.json` 無 `compliance.usage_review_changed`（禁用），撤回時開案會觸發 503 |
| G6 | B-E02 | FAIL（`(422, 404)`，無人工核驗附件與轉事故路徑） | 優先序 1，**無法於本卡修正**：需改 `usage_review.py`、新增路徑與跨模組 UC-21（`UX5-OPS`，禁用） |
| G7 | C-N01 步驟 1 | FAIL（`422 == 201`，無 `change_source_ref`／`applies`） | 需改 `api/openapi.yaml`（禁用） |
| G8 | C-N01 步驟 2 | FAIL（`403 == 201`，`contract-supervisor` 無法提案） | 需改權責與 `rbac-matrix.csv`（禁用） |
| G9 | C-E01 | FAIL（`200 == 409`，影響評估填「無」仍核准生效） | 優先序 4。`CompliancePolicyProposal` 只有自由文字 `system_impact`（`additionalProperties: false`），不改契約難以可靠驗證結構化過渡規則 |
| **G10（選定）** | **C-E02** | **FAIL**（① 缺申報回執核准仍 `approved` 並填 `effective_at`；② `document`/`training`/`filing_receipt` 用同一附件仍 `201 submitted`） | **優先序 2，選定**：完全可於 `apps/api/src/modules/compliance/policy.py` 與 `service.py` 修正，不改契約、前端、事件登錄或 RBAC，亦不自訂正式期限／層級 |
| G11 | B 全部 | 既有測試重現（正式 PG 無 `compliance.usage_review_changed` 回 503；預設組裝無 `usage_source`） | 需改 `events/registry.json` 與 `longhao_platform/app.py`（禁用） |

## 選定項目與設計邊界

- **選定**：**UC-18-C-E02（G10：前置未完成仍可生效／同一附件充當文件、訓練與回執）**。
- **與既有契約及前端的相容限制**：`api/openapi.yaml` 的 `CompliancePolicyVersion.state` 沒有 `pending_effective`；且 `apps/admin/src/features/compliance/api.ts`（`consistentPolicyStates`）強制 `decision == "approve"` 必同時滿足 `effective_at == decision.at` 與 `state == approved | superseded`，`Policies.tsx` 亦強制 `approved.length <= 1`。本卡禁止修改 `api/openapi.yaml` 與 `apps/admin`，因此後端採最小且契約完全相容的做法：
  1. `PROPOSE` 仍允許 `filing_receipt_asset_id=None`（保持 `submitted`、`effective_at=None`），但若 `document`、`training`、選填 `filing_receipt` 之間重複使用相同 `asset_id` 或 `sha256`，拒絕 `422 COMPLIANCE_POLICY_EVIDENCE_REUSED`。
  2. `POLICY_DECIDE` 仍允許 `return`（退回補正，`effective_at=None`）；`approve` 若缺少 `filing_receipt` 或提案前置附件不互斥，拒絕 `409 COMPLIANCE_POLICY_PREREQUISITE_MISSING`，維持 `submitted` 且不覆寫原有效版本。`_independent` 檢查維持在前，自核一律先回 `403 COMPLIANCE_INDEPENDENT_REVIEW_REQUIRED` 並留拒絕稽核。
  3. `POLICY_DECIDE`（`approve` 與 `return`）的覆核依據不得與提案的 `document`、`training`、`filing_receipt` 重複 `asset_id` 或 `sha256`，否則拒絕 `409 COMPLIANCE_REVIEW_EVIDENCE_REUSED`。
  4. `policy.py` 新增 `distinct_evidence`、`prerequisites_complete`、`is_effective`，並以 `is_effective(row)` 取代 `effective_references` 中原本的 `row["state"] == "approved"`。
  5. `service.py` 的 `_matches_frozen_revision`（`is_policy=True`）與 `_matches_decision`（`POLICY_DECIDE`）同步驗證前置完整性與證據互斥，收據查詢與命令寫入採同一規則。

### 單一路徑核對（無殘留舊判斷）

以 `grep -rn 'state.*==.*"approved"\|effective_references\|simulated_ready\|prerequisites_complete\|is_effective\|distinct_evidence' apps/api/src/modules/compliance/` 核對：

- 制度生效判定僅存在於 `policy.py::is_effective`（由 `effective_references` 與 `simulated_ready` 呼叫）。
- `service.py` 兩處 `state == "approved"` 分別為素材使用比對（`_matches_use`）與取代舊制度版本（`_policy_decide` 的 `previous["state"] = "superseded"`），非制度生效判定。

## 修正前最小重現（`b799d46a`，已單獨提交於 `8574564843d8234888cdb5fd0535aac9b995f839`）

```bash
VENV=.venv/bin/python  # 或依本機環境改用 python3
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: \
  "$VENV" -m pytest -q --tb=short -p no:cacheprovider tests/modules/compliance/test_ux5_usage_policy_gap_fix.py
```

退出碼：`1`（`5 failed, 2 warnings in 27.60s`）

- `test_missing_filing_receipt_blocks_approval_and_activation_until_supplemented`：`line 157`，`assert 200 == 409`
- `test_reused_policy_or_decision_evidence_is_rejected_with_zero_writes`：`line 246`，`assert 201 == 422`
- `test_incomplete_revision_preserves_prior_effective_policy_and_exposure_history`：`line 318`，`assert 200 == 409`
- `test_unauthorized_roles_stale_version_and_idempotent_replay`：`line 466`，`assert 200 == 409`
- `test_effective_references_defense_in_depth_filters_incomplete_rows`：`line 534`，`assert [{'document': 'business_plan_v25', ...}, ... (4 items)] == []`

## 修正後分段測試結果

全部在前景分段執行（`VENV=.venv/bin/python`，或依本機環境改用 `python3`；`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`）：

| 區段 | 測試檔／檢查 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: |
| 新增回歸 | `tests/modules/compliance/test_ux5_usage_policy_gap_fix.py`（移除 PG 測試檔傳遞匯入、補強 `USE` 收據 `result` 斷言與畸形 `filing_receipt` 變體後重跑） | 0 | 5 | 0 | 0 |
| v4 回歸 | `qa/test_ux_v4_compliance.py`（強化 `policy.distinct_evidence` 後重跑） | 0 | 13 | 0 | 0 |
| 制度與子流程回歸 | `test_ux5_policy_applicability.py`、`test_ux5_subflow_behavior.py`（強化 `policy.distinct_evidence` 後重跑） | 0 | 19 | 0 | 0 |
| Segment A | `test_ux5_policy_applicability.py`、`test_ux5_command_recovery.py`、`test_ux5_principal_projection.py`、`test_ux5_receipt_native_http.py`、`test_ux5_withdrawal_impact.py`、`test_ux5_compliance_migration.py` | 0 | 21 | 0 | 1 |
| Segment B | `test_ux5_usage_review.py` | 0 | 22 | 0 | 1 |
| Segment C | `test_ux5_usage_review_http.py` | 0 | 25 | 0 | 0 |
| Segment D | `test_ux5_usage_review_postgres.py` | 0 | 6 | 0 | 0 |
| Segment E | `test_ux5_subflow_behavior.py` | 0 | 17 | 0 | 0 |
| Segment F | `test_ux5_command_receipts.py`、`test_ux5_postgres_recovery.py` | 1 | 22 | 2 | 5 |
| CI／倉庫衛生 | `tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 |
| 文件與公開檢查 | `scripts/validate_docs.py`、`scripts/check_public_repository.py`、`git diff --check origin/dev...HEAD` | 0 | 3 | 0 | 0 |
| **`tests/modules/compliance` 合計** | 12 檔（Segment A–F 及新增回歸） | 1（見待補範圍） | **118** | **2** | **7** |

補充：`tests/modules/compliance/test_ux5_usage_policy_gap_fix.py` 先前曾匯入 `test_ux5_postgres_recovery.lookup`，導致 `test_ci_integration.py -k covers_all_storage` 失敗（`unregistered=['tests/modules/compliance/test_ux5_usage_policy_gap_fix.py']`）；改用本地 `_lookup` helper 後已轉為通過（1 passed, 45 deselected）。`scripts/validate_docs.py`（14 modules / 240 API operations traced / 224 acceptance cases / 182 trace rows）與 `scripts/check_public_repository.py`（2297 files）皆通過，且四支變更檔已無 `/home/` 本機絕對路徑。

### 既有略過項目（7 項，皆為 hosted 多連線 PostgreSQL 案例，本機未驗）

1. `tests/modules/compliance/test_ux5_compliance_migration.py:77`
2. `tests/modules/compliance/test_ux5_usage_review.py:489`
3. `tests/modules/compliance/test_ux5_postgres_recovery.py:364`（`test_postgres_cross_process_original_receipts`）
4. `tests/modules/compliance/test_ux5_postgres_recovery.py:403`（`test_postgres_current_authority_and_isolation`）
5. `tests/modules/compliance/test_ux5_postgres_recovery.py:489`（`test_postgres_expired_incomplete_and_missing_evidence`）
6. `tests/modules/compliance/test_ux5_postgres_recovery.py:522`（`test_postgres_competing_connections`）
7. `tests/modules/compliance/test_ux5_postgres_recovery.py:565`（`test_postgres_rollback_at_every_write_and_commit`）

新增案例零略過（5 passed, 0 skipped）。

## 待補範圍（Task Brief 第 5 點）

以下兩支既有測試檔**不在目前 `write_scopes` 內**，本輪未修改，因舊測資對「核准」的制度提案傳入 `filing_receipt_asset_id=None` 而觸發新守門 `409 COMPLIANCE_POLICY_PREREQUISITE_MISSING`：

1. `tests/modules/compliance/test_ux5_command_receipts.py`
   - 失敗案例：`test_multiple_uses_keep_their_own_policy_references_after_replacement`（L529 / L538 / L542）
   - 建議最小調整（不放寬斷言）：`revise_policy(document, decision)` 中僅對 `"return"` 維持 `filing_receipt_asset_id=None`，`"approve"` 補入互斥的 `filing_receipt_asset_id`（例如 `template["filing_receipt_asset_id"]`）；並將 L567–L571 的 `filing_receipt` 缺失竄改測試目標從 `decisions[-1]` 改為 `"return"` 那筆（`decisions[-2]`），完整保留 `filing_receipt=None` 的收據驗證覆蓋。
2. `tests/modules/compliance/test_ux5_postgres_recovery.py`
   - 失敗案例：`test_seven_command_http_sequence_on_synthetic_fixture`（呼叫 `_issue`，L287 / L291）
   - 同檔受影響的 hosted PG 略過案例：`test_postgres_cross_process_original_receipts`（呼叫 `_issue`）與 `test_postgres_current_authority_and_isolation`（L444）
   - 建議最小調整（不放寬斷言）：於 `_issue`（L287）與 `test_postgres_current_authority_and_isolation`（L444）補上與 `document`/`training`/`decision` 內容互斥的 `filing_receipt_asset_id`。

## 驗收對照（§0.7）

| 驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 逐項重現結果與選定理由 | 本文第 2–3 節 | `b799d46a` 重現 G1–G11 全數 11 敗 → 選定優先序 2 的 G10 | DEV-17 重現腳本退出碼 1（11 failed） | 外部契約／畫面項目保留原卡 |
| 修正前正式入口重現 | `test_ux5_usage_policy_gap_fix.py`（`85745648`） | 5 敗（`200 == 409`、`201 == 422`）→ 5 過 | `pytest` 退出碼 1 → 退出碼 0 | 無 |
| 終態、版本、稽核與副作用 | `policy.py`、`service.py` `_propose`/`_policy_decide` | 缺回執可核准 → `409` 零寫入；補齊後版本 +1、稽核/收據/事件各 +1 | `test_missing_filing_receipt_blocks_approval_and_activation_until_supplemented` 通過 | 無 |
| 舊核准、舊曝光與原政策可查 | `service.py` `_policy_decide`、`lookup_command_receipt` | 缺回執 v2 不可核准，v1 維持 `approved`，曝光 #1/#2 仍引 v1，原收據可查 | `test_incomplete_revision_preserves_prior_effective_policy_and_exposure_history` 通過 | 無 |
| 未授權、過期版本與冪等重送 | `service.py` `_policy_decide`、`execute` | 無權角色 403、自核 403（+1 拒絕稽核）、舊版 412、同鍵重送 `replayed=true` 零新增、異文 409 | `test_unauthorized_roles_stale_version_and_idempotent_replay` 通過 | 無 |
| 移除被取代判斷且無兩套路徑 | `policy.py::is_effective`、`effective_references` | 舊 `row["state"] == "approved"` 已取代 | grep 核對僅剩單一判定路徑 | 無 |
| 模組全套與 v4 回歸退出 0 | 見分段測試結果 | 新增 5 過 0 略；v4 13 過 0 略；其他 10 檔通過；2 既有檔因舊測資 `filing_receipt_asset_id=None` 核准而失敗 | Segment A–E 與 v4 退出碼 0；Segment F 退出碼 1 | 待補範圍 2 檔與 7 項 hosted PG 略過項 |
| 差異僅含核准範圍、同版 CI 與獨審 | `policy.py`、`service.py`、`test_ux5_usage_policy_gap_fix.py`、`ux5-usage-policy-gap-fix.md` | 本輪已修正 `covers_all_storage` 失敗並通過文件／公開倉庫／可攜路徑檢查；無推送、未改核准外檔案 | 本機 `test_ci_integration.py -k covers_all_storage`、`validate_docs.py`、`check_public_repository.py`、`git diff --check` 皆退出碼 0 | 待補範圍 2 檔、環境無推送憑證（Task Brief 第 8 點）、遠端 CI 與獨審未執行 |

## 保留給母卡 UX5-COMPLIANCE

- 獨立 `pending_effective` 狀態（允許核定與生效日分離），需搭配 `api/openapi.yaml` 與 `apps/admin/src/features/compliance/`（`api.ts`、`Policies.tsx`）。
- UC-19 真實訓練完成來源整合與 UC-18 申報期限／保存年限／核決層級的公司核定。
- G1–G9、G11 既有缺口、`UX5-FOUNDATION` 相依、S18.1–S18.3 畫面與瀏覽器驗證、真實外部回執及最終驗收。
