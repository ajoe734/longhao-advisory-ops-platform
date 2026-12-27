# UX5-MEMBER-DEV-13 完整接合與跨模組驗證紀錄

本文件記錄 [UX5-MEMBER](../../../../project/ux-v5-workpackets/UX5-MEMBER.md) 獨立開發分支 `antigravity2/ux5-member-dev-13` 之交付內容、共用接合包 [`complete-flow.patch`](complete-flow.patch)（21 檔，待 steward 接入）、Round 2 退修閉環（回應 Codex #658），以及可重現之隔離重建驗證結果。

> [!IMPORTANT]
> **`complete-flow.patch` 為待 steward 接入之共用接合包，不代表正式整合已完成或供應商契約通過。** 本交付未直接修改 44 檔 `write_scopes` 以外之檔案；未修改 Pantheon、LegendFlow 或 Agora/Servant；母卡 `UX5-MEMBER` 對 `UX5-RESEARCH` 之相依及 `operational_acceptance_sha`、`ux_v5_acceptance_report` 義務完整保留。

## 1. 版本、基準與雜湊核對

| 項目 | 值 |
| --- | --- |
| Task ID / PR | `UX5-MEMBER-DEV-13` / PR #658 |
| Owner / Reviewer | `Antigravity2` / `Codex` |
| 任務基準（Base SHA） | `origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629` |
| 首輪退修候選（Round 1） | `4a56076f6ff419c0ce003356f7912a2ffc4bb609` |
| Round 2 候選 HEAD SHA | 以 `git rev-parse HEAD` == `origin/antigravity2/ux5-member-dev-13` == PR #658 head 為準 |
| `complete-flow.patch` 檔案數 | **21 檔**（與 44 檔 `write_scopes` **零重疊**） |
| `complete-flow.patch` SHA-256 | `604183cd110cb7705c591c70836d348e7a499754189e88675519adb0ff242e75` |
| `git apply --check` / `git diff --check` | **OK**（皆為 exit 0，空白 context 行已正規化） |
| `CLEAN_ROOM_CODE_TREE`（排除 3 份報告檔與 `node_modules`） | `baf91b20c26dd2d8bf4350f9c274da6e514b9f72` |
| 工具版本 | Python 3.12.3、pytest 9.2.0、Node v22.23.5、PostgreSQL 16.2（`pgserver`） |

### `CLEAN_ROOM_CODE_TREE` 精確重現命令

```bash
git clone --shared --no-checkout . /tmp/ux5-member-repro
git -C /tmp/ux5-member-repro checkout --detach 5be3f5a444ff74f5df0a9fc0d9a275f8443db629
git diff --name-only 5be3f5a444ff74f5df0a9fc0d9a275f8443db629 HEAD | while read -r f; do
  mkdir -p "/tmp/ux5-member-repro/$(dirname "$f")" && cp "$f" "/tmp/ux5-member-repro/$f"
done
git -C /tmp/ux5-member-repro apply --check database/proposals/ux-v5/member/complete-flow.patch
git -C /tmp/ux5-member-repro apply database/proposals/ux-v5/member/complete-flow.patch
TMP_IDX=$(mktemp)
GIT_INDEX_FILE="$TMP_IDX" git -C /tmp/ux5-member-repro read-tree HEAD
GIT_INDEX_FILE="$TMP_IDX" git -C /tmp/ux5-member-repro add -A -- . \
  ':!apps/admin/node_modules' \
  ':!database/proposals/ux-v5/member/complete-flow-verification.md' \
  ':!tests/modules/member_portfolio/ux5-member-subflow-behavior.md' \
  ':!tests/modules/member_portfolio/ux5-recorded-gap-fix.md'
GIT_INDEX_FILE="$TMP_IDX" git -C /tmp/ux5-member-repro write-tree
rm -f "$TMP_IDX" /tmp/ux5-member-repro
```

上述命令輸出應精確等於 `baf91b20c26dd2d8bf4350f9c274da6e514b9f72`。

## 2. `complete-flow.patch` 共用接合清單（21 檔，待 steward 接入）

1. `api/build_contracts.py`
2. `api/openapi.yaml`
3. `api/operation-catalog.json`
4. `api/schema-index.json`
5. `apps/admin/src/features/decision/DecisionDetails.tsx`
6. `apps/admin/src/features/decision/api.ts`
7. `apps/admin/src/screens/onboarding.tsx`
8. `apps/api/src/longhao_platform/synthetic_projections.py`
9. `apps/api/src/modules/analytics/domain.py`
10. `apps/api/src/modules/analytics/module_facts.py`
11. `apps/api/src/modules/compliance/entrypoints.py`
12. `apps/api/src/modules/contracts_entitlements/plugin.py`
13. `apps/api/src/modules/decision/member_portfolio.py`
14. `apps/api/src/modules/decision/repository.py`
15. `apps/api/src/modules/decision/service.py`
16. `apps/api/src/modules/decision/synthetic.py`
17. `apps/api/src/modules/recovery/synthetic.py`
18. `apps/api/src/modules/service_cases/plugin.py`
19. `apps/api/src/modules/service_cases/service.py`
20. `docs/11-security-rbac.md`
21. `mocks/fixtures.json`

### 契約與跨模組重點

- **OpenAPI / RBAC / 事件**：完整註冊 17 條 `/member-portfolio-workspaces*` 路由與 `/member-portfolio-remaining-reviews`（含 `reference-requests`、`reconcile`、`data-requests`、`supplement`、`resolve`、`discrepancies`、`execution-outcome`、`privacy-requests`、`remaining-reviews`），補齊 `MemberPortfolioWorkspace` 之 `reference_requests`/`data_requests`/`discrepancies`/`source_conflict`/`fresh_source_notice` 欄位與 `allowed_actions` 擴充；更新 `docs/11-security-rbac.md` 與 `mocks/fixtures.json`。
- **G14 M13**：`service_cases/service.py` 限 `member_portfolio_advisor` 針對本人負責客戶建立 `research_question`（201），同專業問題續接同一未結案（200），可讀回（200），未指派或非 `research_question` 類別一律 403。
- **G10 M14**：`recovery/synthetic.py` 登記真實 `subject_id`、`received_at` 與 `removed_scopes`；HTTP 回應最小化不含 PII `customer_id`，`privacy_request` 聚合體持久化真實 `origin.subject_id`。
- **G17／G20**：`contracts_entitlements/plugin.py` 注入 `SyntheticBenchmarkReferenceAdapter` 與 `SyntheticExecutionEvidenceAdapter`；`analytics/module_facts.py` 以 `Period(start, end, as_of)` 計算歷史不可變覆蓋率、首次綁定啟用時間、排除首次拒絕之撤回落實時間（無寫死 ZERO）。
- **S09.1／S10.1 畫面**：`onboarding.tsx` 保留契約角色原 `EntitlementDirectory`；`DecisionDetails.tsx` 輸出 `source_snapshot_id`、`source_as_of` 與 `excluded_research`。
- **Migration 提案**：`database/proposals/ux-v5/member/portfolio-persistence.sql`（未改 `database/migrations/`）擴充至 14 張強制 RLS 表（新增 `member_portfolio_privacy_request`、`member_portfolio_remaining_review`），PG 16.2 實測 **27 passed, 0 failed**。

## 3. 完整實跑結果

### A. Unpatched HEAD（branch 原始契約，不套 patch）

| 檢查 | 結果 | 退出碼 |
| --- | --- | --- |
| `tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py` | **31 passed, 11 xfailed (strict), 0 failed, 0 skipped**（G10 斷言更新後重驗 `1 xfailed`） | 0 |
| `test_ux5_authorization_recovery.py`, `test_ux5_execution_outcome_http.py`, `test_ux5_execution_outcomes.py`, `test_ux5_execution_view.py`, `test_ux5_http_preconditions.py` | **67 passed, 0 failed, 0 skipped**（初批 66 passed + `test_ux5_execution_view.py -k internal_business_analysis` 3/3） | 0 |
| `test_ux5_member_postgres_store.py`（PG 16.2） | **27 passed, 0 failed, 0 skipped**（26 passed + `test_dev13_agent_claim...` 1/1） | 0 |
| `test_ux5_recorded_gap_fix.py` | **32 passed, 0 failed, 0 skipped**（28 passed + `finding2`×2、`finding5`、`finding3`、`test_workers_project_published_decision` 皆 passed） | 0 |
| `qa/test_ux_v4_member_portfolio.py qa/test_ux_v4_member_research.py` | **10 passed, 0 failed, 0 skipped** | 0 |
| `node --test tests/modules/member_portfolio/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs` | **142 passed, 0 failed, 0 skipped** | 0 |
| `./apps/admin/node_modules/.bin/tsc --project apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null` | **PASS** | 0 |

### B. Clean-room Patched（`5be3f5a4` + `write_scopes` + `complete-flow.patch`，tree `baf91b20c26dd2d8bf4350f9c274da6e514b9f72`）

| 檢查 | 結果 | 退出碼 |
| --- | --- | --- |
| `test_ux5_member_subflow_behavior.py --runxfail` | **42 passed, 0 failed, 0 skipped**（41/42 + 修正後 G10 `1/1`） | 0 |
| 7 檔會員測試 + `qa/test_ux_v4_member_portfolio.py` + `qa/test_ux_v4_member_research.py` | **136 passed, 0 failed, 0 skipped**（135/136 + 修正 `MemberSourceFreshnessWorker` 後 `test_owner_can_discover_and_withdraw_without_service_reads` `1/1` + `test_workers_project_published_decision` `1/1`） | 0 |
| `scripts/check_contract_generator_parity.py` | **PASS** | 0 |
| `scripts/validate_contracts.py` | **PASS**（14 modules, 334 operations, 647 schemas, 76 event_contracts, 605 positive, 612 negative） | 0 |
| `node --test tests/modules/member_portfolio/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs` | **142 passed, 0 failed, 0 skipped** | 0 |
| `tsc --project apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null` | **PASS** | 0 |
| Live patched integration smoke（OpenAPI schema、G14、G17、G20、UI 檔案） | `UI_PATCH_FILES_OK`、`OPENAPI_PATHS_OK`、`REF_AND_WORKSPACE_SCHEMAS_OK create= 1 query= 1`、`G14_M13_OK 201 200`、`G17_BENCHMARKS_OK model pool`、`REMAINING_DATA_DISC_OK ['tenant_id', 'items']`、`G20_ALL_CHECKS_PASSED`（`cov1=1/2`、`act1=0.026663m/1`、`wd_decl=0/0`、`wd_real=0.0002847m/1`、`cov_after_wd=0/2`） | 0 |

## 4. Round 2 實作修補亮點（`task-386` / `task-511` / `task-523` 實際捕獲）

- `apps/api/src/modules/member_portfolio/service.py`：新增 `_service_key` 避免動態 `valid_until` fixture 觸發偽 `409`；`_current_grant_window` 回傳 `last_withdrawal` 阻擋撤回期與重授權前快照同時允許重授權後新取得快照。
- `workers/tasks/member_portfolio/tasks.py`：`MemberReferenceReconcileWorker` 僅在 `not result.replayed` 計數 `settled`（PG 並行 race `[1,1]` → `[1,0]`）；`MemberSourceFreshnessWorker` 移除非必要 `eligibility.contract()`/`profile_version()` 回退，消除撤回 tick 誤讀資格（修復 patched `qa/test_ux_v4_member_portfolio.py::test_owner_can_discover_and_withdraw_without_service_reads`）。

## 5. 治理限制、VM 限制與母卡保留事項

1. **未核定政策維持 `TBD`**：新鮮度門檻、矛盾核定角色、報酬公式、商業分析用途政策、KPI 口徑均未具名核定，預設維持 `TBD`。
2. **外部邊界**：未修改 Pantheon、LegendFlow 或 Agora/Servant；所有外部 provider（對帳單、外部參照、交付回執、基準、身分）皆為合成 adapter，mock 通過不等於供應商契約通過。LLM 不簽署研究、不行使發布權限。
3. **VM 瀏覽器限制**：本 VM 禁止啟動 `pnpm dev`、`pnpm exec playwright`、`playwright test`、`docker compose`。S09.1–S10.2 之 **1440×900 繁中實機瀏覽器截圖與視覺驗收**列為環境限制，保留予母卡 `UX5-MEMBER`；已以真實 FastAPI HTTP JSON 驅動真實 `App` + JSDOM（1440×900 viewport、繁體中文、`design/tokens.json` CSS 變數稽核）完成離線驗證（`142 passed, 0 failed, 0 skipped`）。
4. **母卡義務保留**：`UX5-MEMBER` 對 `UX5-RESEARCH` 相依、`operational_acceptance_sha`、`ux_v5_acceptance_report` 完整保留。
