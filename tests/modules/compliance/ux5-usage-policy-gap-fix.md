# UX5-COMPLIANCE-DEV-18｜UC-18-C-E02（G10）缺口選擇與重現紀錄

接回母卡 **UX5-COMPLIANCE**（UC-18-C、W04、S18.3）。母卡的 `UX5-FOUNDATION` 相依、S18.1 至 S18.3 畫面與全部正式驗收保留不變。本卡僅在核准的 `compliance` 後端範圍內修正單一缺口，不代行外部操作、不自訂正式申報期限／保存年限／核決層級。

## 基底與環境

- 分支：`antigravity2/ux5-compliance-dev-18`
- 基底：`origin/dev@b799d46a`（`git merge-base --is-ancestor 7e06ced144f7e64f8ac0e3f53c77b1c8f0d53b0a HEAD` 通過）
- Python：`.venv/bin/python`（Python 3.12.3、pytest），`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`
- 新測試不直接連 PostgreSQL，全部採用 `create_app` / `TestClient` 與合成 provider。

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
  1. `PROPOSE` 仍允許 `filing_receipt_asset_id=None`（保持 `submitted`、`effective_at=None`），但若 `document`、`training`、選填 `filing_receipt` 之間重複使用相同 `asset_id` 或 `sha256`，直接拒絕 `422 COMPLIANCE_POLICY_EVIDENCE_REUSED`。
  2. `POLICY_DECIDE` 仍允許 `return`（退回補正，`effective_at=None`）；但 `approve` 若缺少 `filing_receipt` 或提案前置附件不互斥，直接拒絕 `409 COMPLIANCE_POLICY_PREREQUISITE_MISSING`，維持 `submitted` 且不覆寫原有效版本。
  3. `POLICY_DECIDE`（`approve` 與 `return`）的覆核依據不得與提案的 `document`、`training`、`filing_receipt` 重複 `asset_id` 或 `sha256`，否則拒絕 `409 COMPLIANCE_REVIEW_EVIDENCE_REUSED`。
  4. `policy.effective_references` 統一改經 `policy.is_effective(row)`（檢查 `state == "approved"`、`effective_at is not None` 及 `prerequisites_complete(row)`），避免模組內出現兩套判定。
  5. 既有獨立 `pending_effective` 狀態（核定與生效分離）與 UC-19 真實訓練完成來源整合，留待母卡 `UX5-COMPLIANCE` 搭配契約與前端一起推進。

## 修正前最小重現（`b799d46a`，未修改產品程式）

```bash
VENV=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: \
  "$VENV" -m pytest -q --tb=short -p no:cacheprovider tests/modules/compliance/test_ux5_usage_policy_gap_fix.py
```

退出碼：`1`（`5 failed, 2 warnings in 27.60s`）

- `test_missing_filing_receipt_blocks_approval_and_activation_until_supplemented`: `line 157`, `assert 200 == 409`（缺 `filing_receipt` 核准仍回 200 並標示 `approved`、`effective_at` 非空）
- `test_reused_policy_or_decision_evidence_is_rejected_with_zero_writes`: `line 246`, `assert 201 == 422`（提案重複使用 `document_asset_id` 作為 `training_asset_id` 仍回 201）
- `test_incomplete_revision_preserves_prior_effective_policy_and_exposure_history`: `line 318`, `assert 200 == 409`（缺 `filing_receipt` 的 v2 核准仍回 200）
- `test_unauthorized_roles_stale_version_and_idempotent_replay`: `line 466`, `assert 200 == 409`（缺 `filing_receipt` 核准仍回 200）
- `test_effective_references_defense_in_depth_filters_incomplete_rows`: `line 534`, `assert [{'document': 'business_plan_v25', ...}, ... (4 items)] == []`（`effective_references` 未檢查 `effective_at` 與前置附件完整性）
