# UX5-MEMBER-DEV-13 完整接合與跨模組驗證紀錄

## 第三輪接續交付 · PR #658

本輪依 08:05:52、10:06:04 UTC 兩次退修原文續修。原始基準 `5be3f5a444ff74f5df0a9fc0d9a275f8443db629`，退修版 `4a56076f6ff419c0ce003356f7912a2ffc4bb609`、`a37af71e1045ecd7e3d70e1611232346012f459f`。交接時前任程序與工作樹已退出，無待保存修改。指定工作樹由 `0e49e6dcca755b2a976b2686511a961b0ecb9663` 快轉後合入原分支，保留完整歷史，未重設。再同步 origin/dev 至下列基準。Codex2 實作，Claude 獨審。指定分支 codex2/ux5-member-dev-13 與原 PR 分支 antigravity2/ux5-member-dev-13 須指向同一候選。含證據的最終 SHA 以 PR 與交接紀錄為準。

- 實際 base `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`
- 程式與接合包 head `df90543ec56a2ba0f942537780eb33963a5ba799`，相對 base 35 檔均在指定範圍內。其後僅修訂三份驗證紀錄。
- [共用接合包](complete-flow.patch) SHA-256 `57187e337819294df7a31cd82aff983e4baa04342560c7554314842aed57b252`，21 檔，組裝 tree `9cedbedafa02c7de511d0067d02a0a165c587c1d`，保留上述程式 head 內全部文件。
- [30 步與 14 例外、G1–G23](../../../../tests/modules/member_portfolio/ux5-member-subflow-behavior.md) 和[兩輪 1–10 差異及失敗輸出](../../../../tests/modules/member_portfolio/ux5-recorded-gap-fix.md) 見各檔末節。

### 從已記錄版本重新組裝

只在一次性複本套包。下列命令假設使用專案 Python 3.12 虛擬環境和預裝管理端依賴；測試使用合成身分和隔離 DB。

```bash
set -e
base=9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6
code=df90543ec56a2ba0f942537780eb33963a5ba799
dest=$(mktemp -d)
deps=$(realpath apps/admin/node_modules)
git clone --no-local --no-checkout . "$dest"
cd "$dest"
git checkout --detach "$code"
git diff --check "$base" "$code"
python scripts/check_public_repository.py
pkg=database/proposals/ux-v5/member/complete-flow.patch
sha256sum "$pkg"
git apply --check "$pkg"
git apply --index "$pkg"
git diff --cached --check
git diff --cached --name-only | wc -l
git write-tree
ln -s "$deps" apps/admin/node_modules
export PYTHONPATH=.:apps/api/src
M=tests/modules/member_portfolio
F=$M/test_ux5_recorded_gap_fix.py
P=$M/test_ux5_member_postgres_store.py
H=$M/test_ux5_member_subflow_behavior.py
E=$M/test_ux5_execution_outcome_http.py
run13(){ python -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' "$@"; }
run13 -q "$M"/test_ux5*.py qa/test_ux_v4_member_{portfolio,research}.py --tb=short
run13 -q "$F" "$P" "$E" -k 'round3 or finding3' --tb=short
run13 -q tests/modules/service_cases/test_m13_security_automation.py tests/modules/analytics/test_ux5_dataset_version.py "$F" -k 'm13_security or dataset_version or round3_assembled' --tb=short
apps/admin/node_modules/.bin/tsc --project apps/admin/tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null
node --test "$M"/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs
python scripts/check_contract_generator_parity.py
python scripts/validate_contracts.py
```

### 實跑分層

下列各列使用上方命令或所列選擇器。沒有將中途整批結果算作最終版本整批重跑，也沒有加總重疊測試。修前實測另見退修對照。

| 執行版本與範圍 | 結果與退出碼 |
|---|---|
| 4aca81034de44d74ad458842e601fe9d496a17c8 未組裝整批 Python | 190 通過、2 略過（限組裝的案件和 KPI）、11 預期失敗（10 個共用缺口，G7 兩例），exit 0 |
| ed59df94d6f97bf0f68e4bde8f0bc786a35a4ab5 組裝整批 Python | 203 通過、0 略過、0 預期失敗，exit 0。未使用 --runxfail |
| e8f7b356cd2a20e7998779e406b50eb86e6eb0fe 未組裝 `run13 -q "$P" "$F" -k 'postgres_store or finding3 or pending_across or between_commits or finding5 or g21_external' --tb=short` | 80 通過、38 未選、0 略過，exit 0。含 PostgreSQL 建表、舊版升級、拒絕缺少必要歷史、重啟、重播與雙 worker |
| 同版隔離組裝 `run13 -q "$F" "$H" "$E" -k 'round3 or finding or gap or workers_project or g21_external' --tb=short` | 68 通過、35 未選、0 略過、0 預期失敗，exit 0。含 G1–G23 共 24 例 |
| df90543e 乾淨組裝的 round3 / finding3 | 61 通過、75 未選、0 略過，exit 0。含兩種儲存 17×2 列 |
| df90543e 組裝的 M13、分析與兩項組裝情境 | 先前 12 通過 4 失敗，修正指標數量後含兩項組裝情境 18 通過、41 未選、0 略過，exit 0 |
| df90543e 組裝與 380d574b031182d88cf0aafbf73a06cb322ef995 未組裝的 tsc、node | 兩邊 tsc exit 0，Node 各 142 通過、0 略過，exit 0 |
| 380d574b 未組裝 `run13 -q tests/e2e/ux5_uat/test_member.py --tb=short` | 舊版 15 失敗 40 通過，修復稀疏歷史相容性後 55 通過、0 略過，exit 0。僅離線 fixture |
| df90543e 公開倉庫檢查、組裝契約再生與驗證 | 2619 檔定向檢查、parity、validate_contracts 皆 exit 0。14 模組，334 操作、654 schemas、76 事件，605 正例、612 負例 |

### 仍需取證與接回

- 只有提案 SQL 和接合包。六張新增表為 agent_claim、reference_request、data_request、discrepancy、privacy_request、remaining_review。PG 測試使用隔離合成資料，未改主 migration 或部署至正式庫。共用畫面、投影、契約產物與他域由 steward 在上述基準復核後接回。
- S09.1 限制與恢復、S09.2 參照未知和補件、S10.1 引用與阻擋、S10.2 交付、差異及更正，均需受控 1440×900 繁中原件。VM 禁止啟動服務或瀏覽器。現有 tests/e2e/ux5_uat/receipt.py 的會員 probe 只列 S09.1，尚缺其他三頁受控入口。此處沒有實機通過證據。
- 正式資料來源、用途、範圍、時效與報酬口徑須核定，未核定維持限制。無供應商時成交未知。外部參照由本地替身驗證，未動 Pantheon、LegendFlow 或 Agora/Servant。外部查詢、去重與回執仍需供應商契約驗證。
- 保留 UX5-MEMBER → UX5-RESEARCH 的決策來源與不適用原因接合，以及母卡 operational_acceptance_sha、ux_v5_acceptance_report。Claude 須獨立核對本候選並一輪列全問題與同類反例，必要 CI 須由流程對同 SHA 取證。此處未登錄驗收或宣告合併。

---

## 以下保留第二輪歷史，當時的雜湊、命令與結論僅供追溯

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

## 第四輪定位（原候選 1991af155d17ecdc8fd81f29e0731f8b0bd77715）

Claude 原件位於 .artifacts/ux5-member-dev-13-review-1991af15。組裝複本重放 test_zz_probe.py、test_zz_probe2.py、zz.test.mjs。先界定修正範圍。

- A 決策 _view 在衝突中消耗命令查核。B 已投影決策缺 M08 與 M07 即時複核，影響會員與客服。
- C/D 差異案須固定原來源及提報時已知最新版，重新核對當下授權。E 新矛盾覆蓋舊核定，原 JSONB 需保留歷程。
- F/J mismatch 須保持原請求，pending 不得結算。G 刪除以本人契約清冊核權。K/L 事件身分及契約人員結案須可追溯。
- H Profile 變更後仍計入 1/1。M 工作區 active 更新與顧問權限不一致。I 本機禁止瀏覽器，需 Supervisor 指派 hosted 取證。

### 第四輪修補矩陣（優先於前三輪數字）

同步 dev `33f6414aef08e5eddf109443161a2f0ce262981f`，含 M08 #655。程式與測試 head `581d60d0d5a130770823faffc2a44b40e6017340`。沿用上方一次性複本命令，改用本段 base、code，先驗公開倉庫再連結管理端依賴。完整接合包 SHA-256 `6425e067612be94461c51823558556637f1fa958bf188d5e007c3e25fee9d39d`，22 檔，套入該 code 的 tree `45c89e66a653dabc936b4d2980b9935d3fd57ea6`。程式之後的驗證文件依候選 SHA 取得。僅在隔離複本組裝，未直接改動共用路徑。

重現依據為 Claude 在 1991af15 的 review.md、兩份 test_zz_probe 與 zz.test.mjs。於本工作樹 .artifacts/recheck13 重跑兩份 pytest probe 與兩個決策檔，輸出 .artifacts/old.log。P6 自帶無效撤回欄位，改用 Q6 正確的 M08 請求。舊版原始總數 40 過、3 敗、1 設定錯誤（含 P6、M05 兩個 503 反例與 M05 啟動錯誤），只以可重現的正式行為判定。探針印出的值由以下有斷言的正式測試接手。

| 項 | 修正與證據 |
|---|---|
| A | M05 DecisionInbox._view 僅預覽帶來源快照的 M02 案件，衝突中不查。初版只略過衝突，組裝 decision 全目錄 168 過、1 敗及同案 teardown 錯誤，查明仍重查已核定的舊回執，補上快照條件。保留原本兩項 503 與核定後禁止重查的測試。 |
| B | M08 撤回後 Q6 原採納 200、追蹤 201。SyntheticMemberInputs 對投影逐次重核原發布、受眾及 M07 簽章，並接收 publication.withdrawn。test_round4_publication 覆蓋撤回與撤銷後決策隱藏、採納 404、追蹤 403。簽章測試在進件前給合成法遵主管該投組權限及本人證據，未授權的首次嘗試為 404。 |
| C/D | 原 P7 換來源 404、P3 沿用 v2 得 200。_report_discrepancy 保存快照及可驗的提報版本，_resolve_discrepancy 先守當下授權再取原版。test_round4_publication[refresh] 在無可信對帳資料時仍拒絕，原案資料補齊後可維持原版。test_round3_verified_correction 只讓真正的新版通過，未知基準不可認定更正。 |
| E | P2 第二次衝突抹掉第一次理由。_bind_source 在 JSONB history 追加保留核定者、理由與來源，API 不外露歷程。test_round4_history_survives_second_conflict_and_restart 走 PG 重啟。 |
| F/J | P8 錯配後第二次建立成功，Q4 五次待查均計結算。_pending_reference、_reconcile_reference 與抽屜保留原請求，待查不寫入，test_round4_pending_worker 驗五次零結算、原 ID 不變、真實查無才解除。 |
| G | P1 終止後請求刪除 404。execute 與 handler 核本人契約。test_round4_terminated_privacy 驗他人 404、本人可請求及後續撤回。WithdrawalPanel 從獨立授權清單提交，JSDOM 驗 If-Match、冪等鍵及實際送出欄位。 |
| H | P9 Profile 失效後仍 1/1，現在 0/1。test_round4_profile_coverage 與 test_round3_assembled_history 覆蓋 Profile 與啟用分鐘。服務日數、三段啟用時間及越權件數待核定，差異與六子流程見 [第四輪範圍](../../../../tests/modules/member_portfolio/ux5-member-subflow-behavior.md)。 |
| I | 舊 CI [52096529147](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52096529147) 的 ux5-uat artifact 17973004398 中 member/receipt.json 為 BLOCKED。1280 初讀及重讀的 Pantheon Agent reference 多出「（非 pool）」，將說明移至欄位外。舊 Chrome 圖不能抵新版本。四個 1440×900 繁中畫面均需 hosted 新證據，僅 S09.1 有現役入口，另三頁需 Supervisor 安排範圍及執行者。 |
| K/L | P5 同版兩筆暫停原共用 ID。handoff_id 納入事件，原事件重播不重建。P11 sales 原得 200，現 403。GET 回傳 review_id、version，契約人員 POST /member-portfolio-workspaces/{contract_id}/remaining-review-resolutions，結案後待辦清單排除該筆。test_round4_remaining_review、test_round4_review_resolution_survives_restart 驗授權、重放、重啟與重複結案。 |
| M | P10 啟用時未列可執行更新，主管看到無權表單。detail 補更新與指派顧問動作，DecisionCard 依後端動作呈現。HTTP 與 JSDOM 覆蓋不同角色。 |

### 接回界線

M02 路由及事件需由共用 steward 套用接合包，新增契約角色結案命令、回傳待辦版本、動作列與 M02 消費撤回事件。既有 M08 payload 不變。提案 SQL 增加結案歷史表，15 張表檢查強制 RLS，未變更核心 migration。M02 交易在隔離 PG 驗證，跨域與外部服務只使用合成轉接。未操作任何外部專案。UX5-MEMBER 仍保留 UX5-RESEARCH 相依、正式政策、供應商驗證、operational_acceptance_sha、ux_v5_acceptance_report 與同版獨審及 CI。

### 第四輪最終接合基準與實跑（取代前述中間包）

- dev 基準 `33f6414aef08e5eddf109443161a2f0ce262981f`。後續 #666 僅更新驗收索引與工具，無接合包交集。程式與測試 head `e9dc88882bbfbc463a4d1c4c179b3b827dc3d9f8`，其後僅本證據文件。候選 SHA 以 PR #658 和 handoff 為準。
- 最終 `complete-flow.patch` SHA-256 `a4ca522a0204fb530204adcf5778611ae89709fc046005656728138e7aaeda8a`。依第三輪重建命令指定上述 base/code，22 檔，`git apply --index`、`git diff --cached --check` 皆 exit 0，`git write-tree` 得 `f79fa8ecc22c64ab31cb9fcc2f3b52a8476fcc3d`。由 581d60d0 到此包只新增 M02 host 的 active_advisor_actions=True，M05、契約與事件產物未再更動。
- 代號沿用本檔上方 run13、M、F、P、H、E。所有 pytest 均用 -q --tb=short。記錄檔放本 task worktree 的 .artifacts 下。本機驗證結束，以下列出分層結果，不合併為單次全綠。

| 範圍與版本 | 命令及結果 |
|---|---|
| 8fe36cc2 會員與 QA | `run13 -q "$M"/test_ux5*.py qa/test_ux_v4_member_{portfolio,research}.py --tb=short` 組裝 247 passed，exit 0，assembled.log。未組裝 228 passed、7 skipped、11 xfailed、1 failed，exit 1，raw.log。舊 OpenAPI 不接受 active 顧問新增動作，qa/test_ux_v4_member_portfolio.py:192 擋下。 |
| M 舊版契約修正 | 15991040 起由接合 host 開啟 active 顧問更新與 M13 追蹤，舊版顧問不顯示且 POST 403。未組裝 `run13 -q qa/test_ux_v4_member_portfolio.py "$F" -k 'member_binding_rechecks or finding6 or round3_reporting' --tb=short` 含原失敗案例 7 passed，compat.log。e9dc8888 另跑 `"$F" -k round4_legacy` 1 passed，legacy.log。皆 exit 0。最後未再跑兩套完整會員目錄。 |
| A 及六條流程 | 8fe36cc2 複本套用 581d60d0 的 M05 修正版，`run13 -q tests/modules/decision --tb=short` 169 passed，exit 0，decision-final.log。581d60d0 組裝 `run13 -q "$P" "$F" "$E" "$H" -k 'round4 or round3_verified or round3_assembled or uc09 or uc10' --tb=short` 55 passed，exit 0，cross-final.log，含 PG 與六子流程。 |
| e9dc8888 最終組裝 | `run13 -q qa/test_ux_v4_member_portfolio.py "$F" tests/modules/decision/test_ux5_source_{authority,recovery}.py -k 'member_binding_rechecks or round4_publication or round4_profile or round4_remaining or test_every_timeout_is_atomic or test_retain_original_cannot' --tb=short` 8 passed，exit 0，assembled-compat.log。 |
| 畫面 | 581d60d0 兩側 tsc exit 0，兩側 node 套件各 143 passed，離線 `run13 -q tests/e2e/ux5_uat/test_member.py --tb=short` 55 passed。e9dc8888 組裝 `node --test "$M"/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs` 143 passed，舊版 `node --test "$M"/ux5-execution-outcome-panel.test.mjs` 18 passed，exit 0。見 node-compat.log、node-legacy.log、uat-final.log。I 仍待 hosted。 |
| 共用產物 | 組裝 `python scripts/check_contract_generator_parity.py` 和 `python scripts/validate_contracts.py` exit 0，14 模組、335 operations、655 schemas、76 events、607 正例、614 負例，parity.log、contracts.log。原工作樹已有未追蹤的管理端絕對依賴連結，公開檢查拒絕該連結，未動它。e9dc8888 乾淨複本 `python scripts/check_public_repository.py` 2622 files，exit 0。 |

本輪未重跑 analytics、service_cases、compliance、contracts、recovery 全目錄。Claude 前輪在組裝前後皆觀察到 analytics 的 test_g6_g9_historical_crm 失敗，未在本卡宣告修復。VM 未啟動產品、瀏覽器或 Docker Compose。依 candidate-lifecycle，當前 ci.yml 無 quick-checks 工作，交審後由同版 PR 執行完整檢查。

## UX5-MEMBER-DEV-13 第五輪 · PR #668

接續 Claude 對 #658 的 5ad4249200ac19b5034cfcd12791d3af84b2708a 退修，基準與測試定位保留於 .artifacts/ux5-member-dev-13-review-5ad42492/review.md。複驗紀錄與輸出在 .artifacts/ux5-member-dev-13-codex2/。本輪以 b922c77ee17be4fad2eca39dbaf1cd60c9a6e480 為 base。程式 a9c68a97f411311990bcbd716feaf2bd771b2a66，42 檔見 paths10。原查證基準 5be3f5a444ff74f5df0a9fc0d9a275f8443db629。沿用 complete-flow-verification.md 第三輪的一次性複本命令替換 base 與 code。git apply --index、git diff --cached --check、git write-tree 均 exit 0。接合包 SHA256 97dbe87e9f641c44945d210b1b2b7730f7967624cd22b35940ff237bcfcfc01c，23 檔，tree de5236c4108a5abedcc636f89a868c24ecfcde86。合成身分及本庫假供應商，未修改外部專案或其他工作樹。

| 退修 | 舊版行為、修補與複驗入口 |
|---|---|
| N1、B | M02 原有 consumer 不接受 publication.withdrawn。接合包只經 EARLY_PROJECTIONS 一次處理，移除重複登錄。test_member_event_routes_have_one_receiver、test_round4_publication 同驗撤回後無投遞失敗、採納與追蹤受限。test_b_e01_withdrawn_research_is_refused_until_valid_research_replaces_it 原組裝三次失敗，本輪在客服全套通過。 |
| N2 | test_same_report_four_sources_keep_public_response_and_store_unchanged 自建 service 的動作旗標與 host 不同。改從實際 host 取值，e078cd95 修正原版 service 名稱。保留原本回應及儲存比較。 |
| C、O | 舊探針 test_zz_probe4.py 的 M2、M2b、M2c、M3、M4 為 404 或 409。service._closure_path 共用詳情與命令判斷，test_round5_restricted_closure_without_execution_access 涵蓋 Profile 更新、撤權重授、回報關閉再開、撤回與更正。行政結案留理由，不讀原成交。正常換來源以 _decision_binding 連回原快照，test_round4_publication[refresh] 核對會員採納及顧問實績。原發布失效僅顯示歷史。 |
| H | 同一 as_of 在後續 Profile 變更及終止後原由 1/1 變 0/1。接合包 ModuleFacts._dedicated_member_metric 依 M01、M02 可證版本歷史回推，缺歷程列 gap。test_round4_profile_coverage 核對舊時點仍 1，現在為 0。服務日數、三段時間與越權件數仍待核定。 |
| L | 原契約人員沒有結案表單。detail 限契約角色提供 remaining_reviews，MemberPortfolioScreen 的 CaseResponse 送出核定。test_round4_remaining_review 及 ux5-authorization-recovery.test.mjs 核對角色、If-Match、冪等鍵、送出內容與消除待辦。 |
| I | 71996707 / 52119522990 及 8bc07e25 / 52120253838 均在採納後等待錯誤的無來源文案而逾時。pre9 以正式 HTTP 重現已採納、執行未知、未取得成交查閱授權，見 host1.log、host2.log。a9c68a97 改由 member.mjs 驗 access_denied、空成交與空報酬，逐項比對 UI。 |

使用第三輪 run13 函式，另加 PYTHONPATH 的 tests/modules/member_portfolio。下列檢查均 exit 0。

- 組裝 run13 -q --tb=short tools/ux5-member-browser/test_receipt.py tests/modules/service_cases，376 passed、無略過，services10.log。未設定 MEMBER_CAPTURE。
- 原版及組裝 npm run typecheck --prefix apps/admin、node --test tests/modules/member_portfolio/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs tools/ux5-member-browser/test_member.mjs，兩側各 145 passed、0 skipped，raw-ts10.log、asm-ts10.log、raw-ui10.log、asm-ui10.log。
- 乾淨原版 python scripts/check_public_repository.py 2632 files。組裝 python scripts/check_contract_generator_parity.py、python scripts/validate_contracts.py（335 operations、657 schemas、76 events、607 正例、614 負例）、python scripts/validate_docs.py（257 acceptance cases）、python scripts/validate_sql.py（14 files）。SQL 語法檢查與 PG 行為分列。
- a9c68a97 的 Chrome run 52121969397、artifact 17982050088，screens10/receipt.json 對應上列 tree，四畫面及換戶拒絕、恢復共六張 1440×900。重跑與保留方式見 tools/ux5-member-browser/README.md。

### 第五輪補驗來源到期邊界

a9c68a97 的 raw-9.log、asm-9.log、assembled10.log 中斷，沒有完整結果。依收集順序定位第 203 案，在原樹執行 `run13 -q --tb=short "$F" -k a_new_source_restores`，舊斷言第 288 行預期空陣列卻取得已採納決策，1 failed，exit 1。O 的正常換來源修補也納入了到期後重新綁定的舊決策。

程式 aa9f9030eaa77bee9e3c007e21b6585acf5acbe2，組裝 tree e125a64aaa1c864e16d2674a6e10f1d3254eedc4。MemberPortfolioService._decision_binding 從最新快照回查，後繼綁定時間達到前一份到期時間就停止。沿用原測試並再換一次新來源，確認兩次都不重現舊決策、實績仍為 404。組裝版另核對連續換來源仍可讀原交付、撤回及撤權後限制使用。未變更 API、事件或 migration。

`run13 -q --tb=short "$F" -k 'a_new_source_restores or round4_publication'` 原樹 1 passed、3 skipped（需組裝），組裝 4 passed，兩者 exit 0，narrow11.log、asm-narrow11.log。整套使用 `run13 -v -rs --tb=short -p no:cacheprovider "$M"/test_ux5*.py qa/test_ux_v4_member_{portfolio,research}.py`，結果與最終同版 Chrome 收據以交接引用的 review10.md、raw-11.log、asm-11.log 為準。

接合包由各共用檔 steward 接回。維持母卡 UX5-MEMBER 對 UX5-RESEARCH 的相依、operational_acceptance_sha 與 ux_v5_acceptance_report。合成測試不代表外部供應商、正式政策或營運驗收通過。

### 第五輪 L 與多角色遮罩交叉回歸

aa9f9030 原版 231 passed、13 skipped、11 xfailed，exit 0。組裝 test_finding3_multirole_redaction_and_mid_read_rechecks 在撤回後仍斷言契約角色無動作，單跑同樣在第 626 行得到 resolve_member_remaining_review（find3-11.log）。service.py 的 detail 僅向契約角色列出同契約待辦，_resolve_review 授權契約營運與主管。依 L 修正舊測試，保留中途撤回、持倉與決策遮罩檢查，組裝版撤回後只准結案與四個待辦欄位，其餘狀態及原版仍無動作。僅更新測試與本紀錄，未變更產品行為。兩側複驗以 run13 -q --tb=short "$F" -k 'finding3_multirole or round4_remaining_review' 執行，見原交接矩陣。

## 第六輪 · PR #668 退修 P、Q、R

Claude 對 `206fad2f326c78fa463404c8de2e500f3ce548bd` 的 review.md 與 C1、C2、C6、C7 見主庫 .artifacts/ux5-member-dev-13-review-206fad2f/。基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`。本輪記錄在任務工作樹 .artifacts/repair6/。六流程、四畫面、G1–G23、歷輪負例及其未驗項沿用上方差異表，本輪只重跑下列範圍。

| 項目 | 重現與修正邊界 | 複驗 |
| --- | --- | --- |
| P · UC-09-B、UC-10-B | 206fad2f 組裝 tree 15de9244a9e5c5db1578c69aa4b344c5640718cc 加 8f12d493 的測試。矛盾核定解除及超出 60 秒政策時效再更新，舊決策都重現。67193fad 的 service.py 在 _bind_source 將前一快照中斷與否寫入既有 JSONB，_decision_binding 回查不可跨越。未標記的舊資料依核定解除快照、到期日和現行時效推斷，無法還原未保存的過往政策。_public_source 排除內部欄位。 | P.log 6 過。再更新一次及放寬時效後兩角色仍無決策，採納 404，追蹤 403。含正常更新、到期、撤回及撤權。 |
| Q · G14、S10.2 | 舊版換來源後 POST 403 仍列動作。混合報告在 67193fad 的實際 App 也誤顯示按鈕。e9176835 在 detail 比照 M13 的 _decisions(binding) 只認當前快照。接合包 MemberPortfolioDecision 新增選填布林 follow_up_allowed，types.ts、MemberPortfolioScreen.tsx 要求工作區和個別報告都允許。舊報告說明來源已更新。M13 命令與舊 host 不變。 | Q.log 1 過，更新前 201、更新後兩次 403，動作同步消失。Q-ui.log 1 過，真實元件搭配合成 HTTP，僅可用卡顯示按鈕。舊版首次 DOM 斷言輸出過大中止，改布林斷言重跑 ui-old2.log 1 敗，exit 1。 |
| R · H 指標 | 舊版在終止後第 35 天才開始的期間仍列 0/1。114b69b5 接合包 analytics/module_facts.py 的 _dedicated_member_metric 依台北半開期間排除未重疊契約，保留 as_of。 | R.log 3 過，終止前 1/1、期間內終止暫列 0/1（待業務核定，請 steward 接回決策登記）、期初已終止不列入，並驗 Profile 與授權歷史。 |

沿用第三輪組裝程序，使用 .venv Python 3.12、PYTHONPATH=.:apps/api/src:tests/modules/member_portfolio、run13 加 -p no:cacheprovider。下列窄測除舊版外皆 exit 0。舊組裝僅置換測試，修正按上述提交依序複製進同一隔離複本。

```bash
J=$M/ux5-execution-outcome-panel.test.mjs
run13 -q --tb=short "$F" -k round6  # old.log，4 failed，exit 1
run13 -q --tb=short "$F" -k 'round6 and (conflict or window) or a_new_source_restores or round4_publication'
run13 -q --tb=short "$F" -k 'round6 and continuous'
node --test --test-name-pattern='advisor can' "$J"
run13 -q --tb=short "$F" -k 'round6_coverage or round4_profile or round3_assembled_history'
```

程式 `114b69b5b70d1c6897b1e62747e68cad0500f065` 乾淨複本套用 complete-flow.patch（SHA256 `25e8453e2fc586e8be92b0da7cc568d8fcede2f98f5c663abd4f09f31e2daa26`）得 23 檔、tree `4142870d29d6fbccd4a6f3ed91a052a80eab4067`，git diff --cached --check 過。與上輪接合內容差異僅 api/build_contracts.py、api/openapi.yaml 及 module_facts.py，其餘為補丁行號及檔案次序。無事件、資料表或 migration 變更。

同程式版回歸如下，所有命令 exit 0。前兩項分別在未組裝和組裝環境，後續均為組裝環境。未設定 MEMBER_CAPTURE。

```bash
run13 -q -rs --tb=short "$F" qa/test_ux_v4_member_portfolio.py -k 'round4_legacy or member_binding_rechecks or a_new_source_restores or finding3_multirole or finding6'
run13 -v -rs --tb=short "$F" "$H" "$P" tools/ux5-member-browser/test_receipt.py -k 'round6 or round4 or round3_assembled or finding3_multirole or a_new_source_restores or uc10_b_n01 or test_receipt or finding6'
npm run typecheck --prefix apps/admin
node --test "$M"/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs tools/ux5-member-browser/test_member.mjs
python scripts/check_contract_generator_parity.py
python scripts/validate_contracts.py
python scripts/validate_docs.py
```

raw.log 5 過。cross.log 26 過、1 略過（舊 host 專用，已在 raw 跑），含 PG 重啟、M13 開案、歷史口徑、畫面離線收據。types.log 通過、ui.log 146 過。check_contract_generator_parity.log、validate_contracts.log、validate_docs.log 通過，335 operations、657 schemas、76 events、607 正例、614 負例、257 驗收案例。未重跑全庫或完整會員套件。後續提交僅補本檔。最終候選 SHA、組裝 tree 與同版 hosted Chrome 收據由交接引用，前輪圖片不代替本輪。保留 UX5-MEMBER 的 UX5-RESEARCH 相依、operational_acceptance_sha、ux_v5_acceptance_report 及供應商驗收。

## 第七輪 S · 台北凌晨的指標期間

Claude 在 PR #668 退修 `107f594da165bb241ae62789c3c57b267c7e01d7`（基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`）。`3c800a4237e17e1c9a3312b58ecae37e3ff9df05` 僅修 tests/modules/member_portfolio/test_ux5_recorded_gap_fix.py。台北 00:00 至 08:00 前，UTC 日期的次日正是台北當日，作為排他終點會排除剛生效的契約。round3 的 metric、round4 的 current、round6 的 coverage 均依查詢時點 `at.astimezone(TAIPEI).date()` 建立前一天至次日的半開期間。沿用 analytics.domain 的 TAIPEI、Period 及 ModuleFacts._dedicated_member_metric，保留 as_of、原斷言與所有篩選。未改產品、接合包、契約或 migration。

在兩版隔離複本的倉庫根目錄套用相同 complete-flow.patch，Python 3.12，沿用上文 run13 與 PYTHONPATH。一般時段另用隔離安裝的 time-machine 3.6.0，在 run13 的 pytest.main 前執行下列 Python 行，讓時鐘繼續前進。正式指標查詢照常執行。

```python
import time_machine
time_machine.travel("2026-12-27T06:00:00+00:00", tick=True).start()
```

```bash
run13 -p no:cacheprovider -q --tb=short "$F" -k 'round6_coverage_period or round4_profile_coverage or round3_assembled_history'
```

| 組裝版本與台北時間 | 三案結果 | 工作樹 .artifacts/round7 |
| --- | --- | --- |
| 107f594d，12/28 00:18 實時 | round3、round4 取樣 StopIteration，round6 終止前為空，3 敗，exit 1 | old.log |
| 3c800a42，12/28 00:18 實時 | 3 過、0 略過，exit 0 | night.log |
| 3c800a42，12/27 14:00 模擬 | 3 過、0 略過，exit 0 | day.log |

R 待業務核定並請 steward 接回決策登記。期間內終止目前列 0/1（round6 已驗）。期間結束後、as_of 前才終止時，依現行 as_of 判斷推定也列 0/1，未另跑此情境。兩種口徑均未核定。其餘驗收沿用上輪範圍，未重跑全庫。新候選的 Chrome 收據與審查另由交接記錄，母卡相依與正式驗收維持原狀。

## PR #668 完整檢查退修 · UC-10-C E02 商業授權後的觀測時間

基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，舊候選 `ee0be6710455f50ec2f067b762f746e0035e82d7`，[失敗工作 161215683924](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52136605383/job/161215683924)。修正程式版 `39b77e499c84d266589d66171e7775be3d44b402`，後續只補本檔。Python 3.12，沿用上文 run13、M、PYTHONPATH。紀錄在工作樹 .artifacts/round8。

| 觸發與來源 | 舊版重現 | 修改與驗證 | 限制 |
| --- | --- | --- | --- |
| G16，會員另授商業用途後，合法新成交應顯示 700 與證據摘要 | CI 的 test_uc10_c_e02_a 得到兩個 null。本機原版 -k 'uc10_c_e02_a or commercial' 3 過，exit 0。加下述時間探針後三案皆敗，exit 1，old-probe.log | test_ux5_execution_outcomes.py、test_ux5_execution_view.py、test_ux5_member_subflow_behavior.py 都在 qa.consent 成功後取期間起點，讀回 binding 並確認舊資料遭拒後取終點，保留授權與金額斷言。未組裝 new.log、組裝 join.log 各 3 過，0 略過，exit 0 | 合成成交供應者。未改 service.execution_outcome 或 outcomes._history 的 observed_at <= now 限制 |
| 分析 G6/G9 的 interested 聯絡紀錄 | 同一 CI 及乾淨基準 git archive 都在第一筆 r1 回 422，base.log 1 敗，44 未選，exit 1 | tests/modules/analytics/test_ux5_remaining_product_gaps.py 未傳 contacted_at，apps/api/src/modules/crm/ux_sources.py 的 _record_contact 要求真實聯絡時間，另檢核 need_summary | 超出本卡 scope，已透過 progress 請 Supervisor 協調 KPI 與 CRM，仍會影響完整 CI |

舊版在乾淨副本三案的 `post_end = post_start + timedelta(microseconds=500)` 後插入 `assert post_end <= utc_now()`，揭示先填未來時間再依賴執行耗時的問題。新版保留時間檢查。組裝使用 git archive 程式版後在副本 git init、git apply database/proposals/ux-v5/member/complete-flow.patch 並反向 --check。僅計入確認套用的 join.log。

```bash
K='uc10_c_e02_a or business_requires_separate or business_purpose_never'
run13 -q --tb=short "$M"/test_ux5_{execution_view,execution_outcomes,member_subflow_behavior}.py -k "$K"
# 未組裝亦可對整個 "$M" 使用相同 -k
for suite in execution_view execution_outcomes member_subflow_behavior; do
  run13 -q --tb=short -rs "$M/test_ux5_${suite}.py"
done
# 在乾淨基準執行
run13 -q --tb=short tests/modules/analytics/test_ux5_remaining_product_gaps.py -k g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering
```

未組裝整檔回歸三項各 exit 0，execution_view.log 23 過、execution_outcomes.log 13 過、member_subflow_behavior.log 31 過及 11 預期失敗（未接入 MemberPortfolioEventConsumer 時的 product_gap），合計 67 過、11 xfailed、0 skipped。未重跑全部組裝案例、PG 或全庫。未改 UI、API、事件、migration 或接合包。六流程、G1–G23 和四畫面其餘證據及限制沿用上文，最終候選由交接指向，新版 hosted 圖片、同版獨審與完整 CI 分別核對。UX5-MEMBER 的 UX5-RESEARCH 相依、operational_acceptance_sha、ux_v5_acceptance_report 與正式用途核定維持待辦。

## PR #668 同步 dev 後重驗 analytics 422 與會員接合

舊候選 `4a47490a956aee019e4447ed66759d44f937c2c3` 的 [CI 工作 161240458925](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52144384660/job/161240458925) 失敗。Codex2 在原分支合併 dev `2a3368bcf5ddd06321de397378f39c1f663351a5`，含 `a3738cf1d39b7f32742c4e476238ffb0b3c0000b`，得到 `b56db73b1b842c1a6902a5978eaa148fd114d63b`。合併無衝突，後續只更新本紀錄。相對 dev 的 42 個檔案見 `git diff --name-only 2a3368bc b56db73b`。沒有另改 analytics、SUBSCRIPTION、共用檔、UI 或 migration。

依第三輪程序在隔離副本組裝上述合併版。complete-flow.patch SHA-256 `25e8453e2fc586e8be92b0da7cc568d8fcede2f98f5c663abd4f09f31e2daa26`，23 檔，組裝 tree `f37644630f479667e277d51a5af95959f16698c7`。正向套用、反向 --check 和兩側 diff --check 均 exit 0。最終候選含本文件，須重新計算其 tree。以下用 Python 3.12，沿用上文 run13，加 -p no:cacheprovider。工作樹記錄在 .artifacts/round9。

```bash
export PYTHONPATH=.:apps/api/src:tests/modules/member_portfolio
A=tests/modules/analytics/test_ux5_remaining_product_gaps.py
K=g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering
M=tests/modules/member_portfolio
python -m pytest -p no:cacheprovider -q --tb=short "$A" -k "$K"
# 組裝後
run13 -q --tb=short "$A" tests/modules/service_cases/test_ux5_service_subflow_behavior.py tests/modules/decision/test_ux5_source_{authority,recovery}.py -k "$K or test_b_e01_withdrawn_research or test_every_timeout_is_atomic or test_retain_original_cannot"
for script in check_contract_generator_parity validate_contracts validate_docs validate_sql; do python scripts/$script.py; done
# 兩側
node --test "$M"/ux5-*.test.mjs apps/admin/tests/member-portfolio-client.test.mjs tools/ux5-member-browser/test_member.mjs
npm run typecheck --prefix apps/admin
run13 -v -rs --tb=short "$M"/test_ux5*.py qa/test_ux_v4_member_{portfolio,research}.py tools/ux5-member-browser/test_receipt.py
```

| 觸發與檢核依據 | 實測及限制 |
| --- | --- |
| analytics G6/G9，CRM source-case 首次 interested | old.log 1 敗 44 未選，exit 1，原測試第 1396 行 POST 422。dev 的同一測試補入 contacted_at、channel、need_summary 等欄位，new.log 1 過 52 未選，exit 0。組裝後含客服撤回與決策 A 回歸 cross.log 4 過 98 未選，exit 0 |
| 接合包與新版 analytics/module_facts.py 共存 | 四支 scripts 各 exit 0，同名 log。產生器一致，335 操作、657 schemas、76 事件，文件與 14 個 SQL 檔語法通過 |
| 四畫面用戶端與收據檢查 | raw、assembled 各 146 過 0 略過，型別檢查皆過，exit 0，見兩側 -node.log、-ts.log。未在 VM 啟動瀏覽器或預覽服務 |
| UC-09-A 至 UC-10-C，30 步、14 例外與 G1–G23 | 逐案對照 [既有步驟與 G 表](../../../../tests/modules/member_portfolio/ux5-member-subflow-behavior.md)。本次 subflow_behavior 原版 31 過、G7×2、G9–15、G20、G23 共 11 xfail，組裝 42 過。兩側 G4 受限顧問工作區、G5 來源與時點皆過，PG store 各 78 過 |
| 未組裝主機與旅程前置條件 | raw.log 整批 exit 1，232 過、17 略過（需組裝）、11 xfail、1 敗。含額外執行的組裝專用 test_receipt.py，拒絕殘缺收據通過，test_journey 第 16 行因 M02 未註冊 member_portfolio_consumer 失敗。會員與 QA 子集 231 過，未把整批視為通過 |
| 接合主機與同一旅程 | assembled.log exit 0，260 過、1 略過（test_ux5_recorded_gap_fix.py:1178 僅舊主機）、0 xfail、0 敗。顯式接入 consumer 後旅程通過，未改測試或降低斷言 |

最終 SHA、PR #668 與 hosted 原件由交接及同版執行紀錄綁定。舊版 Chrome、獨審與 CI 不沿用。共享接合仍須各 steward 接回，SUBSCRIPTION 事件由既有寫入者處理。母卡 UX5-MEMBER 保留 UX5-RESEARCH 相依、operational_acceptance_sha、ux_v5_acceptance_report、R 口徑核定及真實供應商驗收。
