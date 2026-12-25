# UX5-COMPLIANCE-DEV-18｜UC-18-C-E02（G10）缺口選擇、重現與修正證據

接回母卡 **UX5-COMPLIANCE**（UC-18-C、W04、S18.3）。母卡的 `UX5-FOUNDATION` 相依、S18.1 至 S18.3 畫面與全部正式驗收保留不變。本卡僅在核准的 `compliance` 後端範圍內修正單一缺口，不代行外部操作、不自訂正式申報期限／保存年限／核決層級。

## 版本與環境

- 分支：`claude2/ux5-compliance-dev-18`。Antigravity2 的五個提交（止於 `c7016a114bea96c9c0de301542db4389335044e7`）以一般合併原樣接入，未改寫歷史；接手時原工作樹已移除，原分支仍在。
- 基底：重現與選題使用 `origin/dev@b799d46a`；接手時同步至 `origin/dev@b6e802fe`。兩者皆含 `7e06ced144f7e64f8ac0e3f53c77b1c8f0d53b0a`，其間主線只改 pricing，未動 compliance。
- 修正前重現提交：`8574564843d8234888cdb5fd0535aac9b995f839`
- Python：`.venv/bin/python`（Python 3.12.3、pytest），`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`
- 新測試不直接連 PostgreSQL，全部採用 `create_app` / `TestClient` 與合成 provider。
- 產品與測試程式實跑版：`fee418961d95e1f73b810349a9eed9d9dc3f3e40`，其後只提交本文件。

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
  3. `POLICY_DECIDE`（`approve` 與 `return`）的覆核依據不得與提案的 `document`、`training`、`filing_receipt` 重複 `asset_id` 或 `sha256`，否則拒絕 `409 COMPLIANCE_REVIEW_EVIDENCE_REUSED`。比對方式是覆核依據逐一對照每份提案附件；提案附件彼此是否重複，只由提案與 `approve` 把關（見「獨審退修 F1」）。
  4. `policy.py` 新增 `distinct_evidence`、`prerequisites_complete`、`is_effective`，並以 `is_effective(row)` 取代 `effective_references` 中原本的 `row["state"] == "approved"`。
  5. 上述規則只用於寫入與生效判定，不用於 `lookup_command_receipt`。收據查詢仍只比對當時凍結的內容、雜湊與決定，見下節。

### 接手時修正：修正前的收據被查成 `unknown`

- 觸發情境：規則上線前已提交的空回執核准，或重複使用附件的提案與核准。
- `c7016a11` 把新規則也加進 `_matches_frozen_revision` 與 `_matches_decision`，因此這些確實成功的命令查詢結果由 `accepted` 變成 `unknown`，不符「舊核准版本仍可查」。
- 修正：移除這兩處新增的判斷，兩個函式與 `origin/dev` 完全相同。寫入守門與 `is_effective` 不變。
- 案例 `test_records_committed_before_the_rule_stay_verifiable_but_no_longer_apply`：以暫時停用新規則的方式建立歷史紀錄，再用正式規則查詢。`c7016a11` 的產品程式上失敗（四筆收據有 `unknown`）；`a04d7114` 通過。`origin/dev` 的產品程式可查到全部四筆，但仍允許以不完整制度新增使用（`201`，應為 `409`）。
- 對舊資料的影響：既有不完整的核准版本與已記錄的使用照樣可查、內容不變，但不再支持**新的**使用，須補一版前置齊備的制度。

### 獨審退修 F1：規則前送審的重複附件版本無法退回

- 來源：Claude 獨立審查 `8d73a4732afccc8aed4b19c546605a43a5645d38`，首次提出。
- 觸發情境：規則上線前已送審、且附件重複的制度版本。舊寫法把文件、訓練、回執與覆核依據一起做互斥檢查，提案附件本身重複時，換上全新的覆核依據仍回 `409 COMPLIANCE_REVIEW_EVIDENCE_REUSED`。該文件線因此不能核准、不能退回，也不能補新版。
- 修正：`service.py::_policy_decide` 改為覆核依據逐一與每份提案附件比對 `asset_id` 與 `sha256`。`approve` 的前置檢查與提案的互斥檢查都沒有放寬，契約不變。
- 案例：`test_reused_attachments_submitted_before_the_rule_can_be_returned_and_replaced`，分「同一附件」「不同附件但內容相同」「回執即制度文件」三種。每種都核對：
  - `approve` 仍為 `409 COMPLIANCE_POLICY_PREREQUISITE_MISSING`；以任一提案附件或相同內容作覆核依據退回，仍為 `409`。兩者皆零寫入。
  - 以全新依據退回為 `200`，稽核、收據、事件各 +1，原有效版本與送審內容不變。
  - 補上齊備新版後可核准；提案與退回的原收據仍查得 `accepted`。
- 舊版重現：取 `fee41896` 的完整檔案，只把 `service.py` 換成 `8d73a473` 的版本，在暫存目錄執行下列命令。退出碼 `1`（`3 failed, 6 deselected`），三案都停在 L659 的退回步驟：`assert 409 == 200`，`COMPLIANCE_REVIEW_EVIDENCE_REUSED`。`fee41896` 全檔退出碼 `0`，9 過。

```bash
"$VENV" -m pytest -p no:cacheprovider -q --tb=short -k reused_attachments_submitted_before \
  tests/modules/compliance/test_ux5_usage_policy_gap_fix.py
```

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

## 修正後分段測試結果（`fee41896`）

全部以 `fee41896` 的內容分段執行（環境同上）：

| 區段 | 測試檔／檢查 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 | `test_ux5_usage_policy_gap_fix.py`（9 過 0 略過）、`test_ux5_compliance_migration.py` | 0 | 11 | 0 | 1 |
| 2 | `test_ux5_policy_applicability.py`、`test_ux5_command_recovery.py`、`test_ux5_principal_projection.py`、`test_ux5_receipt_native_http.py`、`test_ux5_withdrawal_impact.py` | 0 | 19 | 0 | 0 |
| 3 | `test_ux5_command_receipts.py`、`test_ux5_postgres_recovery.py`、`test_ux5_usage_review.py` | 0 | 46 | 0 | 6 |
| 4 | `test_ux5_usage_review_http.py`、`test_ux5_usage_review_postgres.py`、`test_ux5_subflow_behavior.py` | 0 | 48 | 0 | 0 |
| **`tests/modules/compliance` 合計** | **13 檔** | **0** | **124** | **0** | **7** |
| v4 回歸 | `qa/test_ux_v4_compliance.py`（與區段 4 同次執行，該次共 61 過） | 0 | 13 | 0 | 0 |

區段 1 與 2 原先合併執行時，因本機負載高而超過單次 10 分鐘上限，被中止且無結果；拆開重跑後如上表。

### 同版 CI（`fee41896`，run `51652312441`）

六項工作全部成功：

- `contracts-and-documentation`：`tests/modules/compliance` 131 過、0 略過；`qa` 303 過。
- `database-runtime-and-isolation`（PG16）：compliance 83 過、0 略過；其中 `test_ux5_postgres_recovery.py` 9/9、`test_ux5_compliance_migration.py` 3/3、`test_ux5_usage_review.py` 23/23。
- 本機略過的 7 項因此都已實跑通過。

補充：`tests/modules/compliance/test_ux5_usage_policy_gap_fix.py` 先前曾匯入 `test_ux5_postgres_recovery.lookup`，導致 `test_ci_integration.py -k covers_all_storage` 失敗（`unregistered=['tests/modules/compliance/test_ux5_usage_policy_gap_fix.py']`）；改用本地 `_lookup` helper 後已轉為通過。`scripts/validate_docs.py`、`scripts/check_public_repository.py` 與 `git diff --check` 皆通過，且所有變更檔皆無本機絕對路徑。

### 既有略過項目（7 項，皆為 hosted 多連線 PostgreSQL 案例；本機略過不算通過，已由上節 CI 實跑）

1. `tests/modules/compliance/test_ux5_compliance_migration.py:77`
2. `tests/modules/compliance/test_ux5_usage_review.py:489`
3. `tests/modules/compliance/test_ux5_postgres_recovery.py:365`（`test_postgres_cross_process_original_receipts`，**受本次前置資料調整影響**，CI 已通過）
4. `tests/modules/compliance/test_ux5_postgres_recovery.py:404`（`test_postgres_current_authority_and_isolation`，**受本次前置資料調整影響**，CI 已通過）
5. `tests/modules/compliance/test_ux5_postgres_recovery.py:491`（`test_postgres_expired_incomplete_and_missing_evidence`）
6. `tests/modules/compliance/test_ux5_postgres_recovery.py:524`（`test_postgres_competing_connections`）
7. `tests/modules/compliance/test_ux5_postgres_recovery.py:567`（`test_postgres_rollback_at_every_write_and_commit`）

新增案例零略過（9 passed, 0 skipped）。

## 補範圍測試前置資料調整與全庫 `filing_receipt_asset_id` 盤點

Supervisor 補入 `write_scopes` 後，自 `adadee5f24af12322e76a1a2e43575d66495cd54` 續行，僅更新兩支既有測試檔中的核准前置資料與因此移位的檢查目標，未放寬產品規則、未加 `skip`/`xfail`、未改 API 契約：

1. `tests/modules/compliance/test_ux5_command_receipts.py`
   - 調整函式：`test_multiple_uses_keep_their_own_policy_references_after_replacement`
   - 理由：先前 `revise_policy(document, decision)` 對 `"approve"` 也傳入 `filing_receipt_asset_id=None`，觸發新守門 `409 COMPLIANCE_POLICY_PREREQUISITE_MISSING`。
   - 調整內容：`"approve"` 時補入與制度文件（`"合成制度文件"`）、訓練教材（`"合成訓練教材"`）及覆核依據（`f"合成制度核決 {version}"`）互異的合成送件回執 `asset(client, f"合成送件回執 {version}", REVIEWER)["asset_id"]` 並斷言 `filing_receipt is not None`；`"return"` 保留 `filing_receipt_asset_id=None` 並斷言 `filing_receipt is None`。原本對空回執的斷言與刪除 `filing_receipt` 欄位後查得 `unknown`（還原後仍查得 `accepted`）的竄改測試，改指向 `"return"` 那筆決定（`decisions[-2]`）。版本序列 `[1, 1, 3]`、歷史收據比對、重送與零副作用斷言皆未更動。
   - 未動項目：`test_appended_revision_requires_its_own_evidence_in_both_snapshots`（現位於 L942，只提案並退回，不核准）維持原樣並通過。
2. `tests/modules/compliance/test_ux5_postgres_recovery.py`
   - 調整位置：`_issue`（L288）與 `test_postgres_current_authority_and_isolation`（L446）。
   - 理由：兩處皆以 `filing_receipt_asset_id=None` 提案後立即執行 `approve`，觸發新守門 `409 COMPLIANCE_POLICY_PREREQUISITE_MISSING`。
   - 調整內容：分別補入與文件、訓練、核決依據互異的合成送件回執（`f"合成送件回執 {document} {board['version']}"` 與 `"合成送件回執"`），其餘斷言完全不變。

### 全庫 `filing_receipt_asset_id` 搜尋盤點

以 `git grep -n "filing_receipt_asset_id"` 搜尋整個版本庫，確認**沒有其他範圍外呼叫端以空回執核准制度版本**：

- 契約與 schema：`api/build_contracts.py:954`、`api/openapi.yaml:27760,27773`、`database/proposals/ux-v4/compliance/001_compliance.sql:31,39`（提案欄位允許 nullable，核准生效時由產品規則要求齊備）。
- 產品程式碼：`apps/api/src/modules/compliance/service.py:164,916`（正規化與互斥檢查）、`apps/admin/src/features/compliance/Policies.tsx:86`（提案表單送件欄位，非核准呼叫）。
- 靜態 fixture／文件：`mocks/fixtures.json:6135`（僅 `propose_compliance_policy` 提案範例）、`tests/modules/compliance/ux5-subflow-behavior.md:208,216`（文件說明）。
- 其他測試：`qa/test_ux_v4_compliance.py:274`、`tests/e2e/ux5_uat/receipt.py:2465`、`test_ux5_command_receipts.py:251,635,800`、`test_ux5_command_recovery.py:89`、`test_ux5_policy_applicability.py:25`、`test_ux5_subflow_behavior.py:356`、`ux5-command-recovery.test.mjs:329` 皆已提供獨立回執；`test_ux5_command_receipts.py:942` 只提案並退回不核准；`test_ux5_usage_policy_gap_fix.py:74,240,241,251,271,286,628,653` 為本卡新增之正向／負向測試。

## 驗收對照（§0.7）

| 驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼與證據 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| 逐項重現結果與選定理由 | 本文第 2–3 節 | `b799d46a` 重現 G1–G11 全數 11 敗 → 選定優先序 2 的 G10 | DEV-17 重現腳本退出碼 1（11 failed） | 外部契約／畫面項目保留原卡 |
| 修正前正式入口重現 | `test_ux5_usage_policy_gap_fix.py`（`85745648`） | 5 敗（`200 == 409`、`201 == 422`）→ 同 5 案通過 | `pytest` 退出碼 1 → 退出碼 0 | 無 |
| 終態、版本、稽核與副作用 | `policy.py`、`service.py` `_propose`/`_policy_decide` | 缺回執可核准 → `409` 零寫入；補齊後版本 +1、稽核/收據/事件各 +1 | `test_missing_filing_receipt_blocks_approval_and_activation_until_supplemented` 通過 | 無 |
| 舊核准、舊曝光與原政策可查 | `service.py` `_policy_decide`、`lookup_command_receipt` | 缺回執 v2 不可核准，v1 維持 `approved`，曝光 #1/#2 仍引 v1，原收據可查 | `test_incomplete_revision_preserves_prior_effective_policy_and_exposure_history`、`test_records_committed_before_the_rule_stay_verifiable_but_no_longer_apply` 通過 | 歷史紀錄以合成資料建立，未讀取正式資料 |
| 退修 F1：規則前送審的重複附件版本 | `service.py::_policy_decide` | `8d73a473` 退回 `409`，文件線卡死 → `fee41896` 退回 `200`，可補新版；`approve` 與重複依據仍 `409` 零寫入 | `test_reused_attachments_submitted_before_the_rule_can_be_returned_and_replaced` 三案，退出碼 1 → 0 | 同上，合成資料 |
| 未授權、過期版本與冪等重送 | `service.py` `_policy_decide`、`execute` | 無權角色 403、自核 403（+1 拒絕稽核）、舊版 412、同鍵重送 `replayed=true` 零新增、異文 409 | `test_unauthorized_roles_stale_version_and_idempotent_replay` 通過 | 無 |
| 移除被取代判斷且無兩套路徑 | `policy.py::is_effective`、`effective_references` | 舊 `row["state"] == "approved"` 已取代 | grep 核對僅剩單一判定路徑 | 無 |
| 模組全套與 v4 回歸退出 0 | 見修正後分段測試結果（13 檔 + v4） | 新增 9 過 0 略；`tests/modules/compliance` 全套 124 過 0 敗 7 略；v4 13 過 0 略 | 全數以 `fee41896` 的內容分段執行，退出碼皆為 0；CI run `51652312441` compliance 131 過 0 略過、PG16 83 過 0 略過 | 本機 7 項 hosted PG 略過，已由 CI 實跑 |
| 差異僅含核准範圍、同版 CI 與獨審 | `policy.py`、`service.py`、`test_ux5_usage_policy_gap_fix.py`、`ux5-usage-policy-gap-fix.md`、`test_ux5_command_receipts.py`、`test_ux5_postgres_recovery.py` | 僅含核准的 6 個檔案；全庫 `filing_receipt_asset_id` 盤點無範圍外空回執核准呼叫端 | 最終提交上 `test_ci_integration.py -k covers_all_storage`、`validate_docs.py`、`check_public_repository.py`、`git diff --check` 皆退出碼 0 | 同版 CI（含 PG）與獨審結果記於 PR 與任務狀態；Antigravity2 與 Claude2 均不得擔任獨審 |

## 保留給母卡 UX5-COMPLIANCE

- 獨立 `pending_effective` 狀態（允許核定與生效日分離），需搭配 `api/openapi.yaml` 與 `apps/admin/src/features/compliance/`（`api.ts`、`Policies.tsx`）。
- UC-19 真實訓練完成來源整合與 UC-18 申報期限／保存年限／核決層級的公司核定。
- G1–G9、G11 既有缺口、`UX5-FOUNDATION` 相依、S18.1–S18.3 畫面與瀏覽器驗證、真實外部回執及最終驗收。
