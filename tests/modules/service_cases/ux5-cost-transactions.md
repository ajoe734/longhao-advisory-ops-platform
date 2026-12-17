# UX5-SERVICE-DEV-3 履約成本交易與歷史查核

接回 [UX5-SERVICE W05](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14-A 步驟 4–5、UC-14-E 步驟 4 及 E03，供 S14.3「查看成本明細」使用。延續 [DEV-2 成本證據](ux5-service-costs.md) 及[接回提案](../../../database/proposals/ux-v5/service/cost-evidence-contract.md)。本輪沿用原分支與 PR，母卡與外部驗收範圍不變。

## PR #204 同步共同修復後的驗證

- 首輪候選 `04b3c7f53f5372292d52788198bd9898ac3ad0b2` 經 Antigravity 獨審通過。[Run 50055165075](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50055165075) 的契約、資料庫兩個工作成功，`ux5-uat` 的 Node 測試 916 通過、47 失敗、0 略過。失敗均在會員測試載入 App。這次接回 [#215](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/215) 的[共同修復](../../../project/ux-v5-evidence/UX5-MEMBER/dom-build-boundary.md)，保留原審查和失敗紀錄。
- `git fetch origin` 後確認本機、遠端任務分支和 [PR #204](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/204) 同為首輪候選。五檔未見其他寫入者。原工作樹只有未追蹤的 `apps/admin/node_modules` 連結，本輪沿用預裝相依。以 `git merge origin/dev` 保留兩側歷史。同步 base 為 `1655fc684ba181d263b225b89002ddeeb2c1ed8e`，實跑 head 為 `fed0ba3d65ed2c2d0342ee5c40304a1ff5992889`。
- 實跑後只更新本文件。完整送審 SHA 見 PR 本文及 handoff 的 `CANDIDATE_SHA`。可用 `git diff --name-only fed0ba3d65ed2c2d0342ee5c40304a1ff5992889 HEAD` 確認差異。新版由 Antigravity 另行獨審，必要 CI 以相同 SHA 的 GitHub 回執為準，舊核准不沿用。

| 核對項目 | 依據與本輪結果 | 證據界線 |
| --- | --- | --- |
| 會員測試匯入 | 首輪 head 重現下方單例，`mountApp` 第 1667 行因 ES 模組呼叫 `require("react")` 失敗。同步後第 201 行 `rolldownOptions.external` 包含 `react-dom`，同一案例通過。測試 blob 與 base 相同，為 `64bd04ad48b013e3cebb50b2c5034c4d82865178`。 | 沿用原斷言，jsdom 掛載實際 App，身分及 HTTP 回應為合成資料。 |
| 成本交易、原分攤與結案 | 重跑下文「重跑修前反例」的相同 13 例，在 `97c6a00` 全部失敗，合併後全部通過。逐案對應見下表，含交錯重建、兩種稽核回滾、九種來源衝突、撤權及跨租戶。整份交易狀態比對確認無新增業務 outbox、應付或出款。 | 兩實例共用同一記憶體 repository。未驗 PG、正式成本 HTTP、真實財會或 S14.3 成本畫面。 |

### 本輪命令與結果

在根目錄用 Python 3.12.3、Node v22.23.5、npm 10.9.9 執行。下列測試均 0 略過，除指定修前反例外均 0 失敗、退出 0。M13 專項與會員 Node 測試各已計入對應的完整回歸，不重複加總。

| 命令 | 實跑結果 |
| --- | --- |
| 下文「重跑修前反例」的 `git archive` 程序 | 13 失敗，退出 1 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/service_cases/test_ux5_cost_transactions.py --tb=short -p no:cacheprovider` | 13 通過 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/service_cases/test_ux5_service_costs.py --tb=short -p no:cacheprovider` | 46 通過 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/service_cases/test_ux5_closure_evidence.py --tb=short -p no:cacheprovider` | 66 通過 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/service_cases --tb=short -p no:cacheprovider` | 175 通過 |
| `node --test --test-name-pattern='^PR131 late list resend denial' tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs` | 首輪 head 1 失敗，退出 1。同步後 1 通過 |
| `node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs` | 85 通過，0 待辦 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/member_portfolio --tb=short -p no:cacheprovider` | 23 通過，1 項 Starlette／httpx 棄用警告 |
| `npm run build --prefix apps/admin` | 建置成功。Vite 提示 JS 區塊壓縮後超過 500 kB |
| 下方 [ux5-uat 的 Node 與 DOM 命令](../../../.github/workflows/ci.yml#L117-L131) | 1,005 通過，0 取消、0 待辦，三項 TAP 檢查均通過。含 Starlette／httpx 與 MockTimers 警告 |

```bash
set -euo pipefail
export LONGHAO_DECISION_SQLITE_PATH=':memory:' UX5_SHA="$(git rev-parse HEAD)" RUNNER_TEMP="$(mktemp -d)"
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs | tee "$RUNNER_TEMP/ux5.tap"
grep -Exq '# tests [1-9][0-9]*' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# skipped 0' "$RUNNER_TEMP/ux5.tap"
grep -Fxq '# todo 0' "$RUNNER_TEMP/ux5.tap"
```

下列檢查均退出 0。另執行 `python3 -B scripts/validate_contracts.py`、`python3 -B scripts/validate_docs.py`、`python3 -B scripts/check_public_repository.py`，依序通過 240 項操作與 64 份事件契約、224 個驗收案例的文件檢查及 1,583 檔公開倉庫檢查。相對同步基準，任務差異只含本文、交易測試及三個 M13 產品檔。瀏覽器與資料庫工作由 hosted CI 執行，母卡保留營運與外部驗收。

```bash
base=1655fc684ba181d263b225b89002ddeeb2c1ed8e
git merge-base --is-ancestor "$base" HEAD
git merge-base --is-ancestor df1652d397051ed001f7c3da324e701fa0c3fecc HEAD
git diff --exit-code "$base" HEAD -- tests/modules/member_portfolio apps/admin .github/workflows api events database/migrations config/rbac-matrix.csv
git diff --exit-code 04b3c7f53f5372292d52788198bd9898ac3ad0b2 HEAD -- apps/api/src/modules/service_cases tests/modules/service_cases/test_ux5_cost_transactions.py
git diff --check "$base"...HEAD
```

## 首輪版本與修改範圍

- 指定分支 `codex/ux5-service-dev-3`。更新遠端追蹤後，與 `origin/dev` 的共同基準為 `97c6a00a93e119031b54fced6e287d331b38e745`。`git merge-base --is-ancestor df1652d397051ed001f7c3da324e701fa0c3fecc HEAD` exit 0。[PR 199](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/199) head `88117c0b92ae5ec3e5aa8ac373d7203f7b52122c` 與基準的三個產品檔相同。
- 復用已發布的測試提交 `a8245306c37f8c28c466288419272fbfdbcfdc70`。核對各 worktree 的五個路徑、in_progress、分支歷史和開啟的 PR。#66、#133 為既有工作，未見新增重疊寫入者。本分支當時無 PR 或鎖定候選。
- 產品修改 `e74b2463d0f65e6d3444e3e94eafb11ae81509c2`。補測 `efe95db143e572c0f46dc7a2c17ab04b86bbae02` 後，以 `6bdb4999a974c54fa4d6bb35da0faf6cf9c25c10` 固定[最終測試](test_ux5_cost_transactions.py)。此後只增加本紀錄。完整送審 head 記在 PR 本文及 handoff 的 `CANDIDATE_SHA`。用 `git diff --exit-code 6bdb4999a974c54fa4d6bb35da0faf6cf9c25c10 HEAD -- apps/api/src/modules/service_cases tests/modules/service_cases/test_ux5_cost_transactions.py` 核對候選程式。

## 正式路徑與交易邊界

- [service.py](../../../apps/api/src/modules/service_cases/service.py) 的 `record_service_fulfillment` 寫入原件。`get_service_costs` 每次檢查 staff、`service_supervisor`、`service_cost:read`，再由 `_fulfillment_rows` 檢查原案讀權、租戶和時間。唯一成本呼叫改為在交易內執行 `CostEvidence(state).query`。移除服務私有索引。plugin、測試和 production guard 的服務建構參數未變。
- [repository.py](../../../apps/api/src/modules/service_cases/repository.py) 的 `StoreState` 新增四組獨立字典。`cost_snapshots` 以租戶、原案、revision 保留財會輸入，`cost_source_heads` 記錄來源版及摘要，`cost_finance_versions` 保存租戶最新財會版，`cost_memberships` 記錄原件參與的活動和名單完整性。既有 `InMemoryRepository.atomic` 在鎖內複製狀態，回呼成功才替換。成功稽核與四組索引一起提交。領域拒絕沿用 `_audit_failure` 另記拒絕原因。
- [costs.py](../../../apps/api/src/modules/service_cases/costs.py) 的 `CostEvidence.query` 與 `_remember` 只用本次交易狀態。歷史依 `FulfillmentRecord.cost_ref()` 和已保存的 `FinanceCosts` 重算並核對摘要。分攤名單也從同交易、同租戶的原件取回。當前值仍經唯讀 `FinanceCostPort.lookup`。保留 `weighted_largest_remainder_v1`、原件版及 SHA-256 計算。
- 核對 `http.M13Controller`、`ServiceWorkspaceApi.fulfillments` 與 `ServiceFulfillmentWorkbench`，既有工時清單無費率欄。OpenAPI 的 `ServiceFulfillmentRequest` 分鐘為 1–1440，`ServiceFulfillment` 禁額外欄。`support.service_fulfilled` 仍為 1.0.0。`support.service_fulfillment` 與成本歷史表仍是提案，這次無 SQL、授權映射、HTTP 或 UI 修改。

## 逐項驗證

以 Python 3.12.3 在隔離工作樹執行。最初 10 例在 `a824530` 為 10 failed，exit 1，在 `e74b246` 為 10 passed，exit 0。下表採最終 13 例，舊版和修正版使用同一測試檔。案例沿用既有合成身分、契約與財會 adapter，實跑建案、工時、成本、稽核與 repository。兩個服務各有自己的財會 adapter。

| 觸發與驗收 | 程式與測試依據 | 舊版重現 → 修正結果 | 未驗界線 |
| --- | --- | --- | --- |
| 重建實例後交錯查原版與修正版 | `get_service_costs`、`cost_snapshots`，`test_recreated_service_rebuilds_offline_and_interleaves_revisions` | 舊版查原版 404 → 兩邊都能重建 178.76、155。歷史不查財會，離線查當前回 503。重讀後仍只有兩個 revision。 | 僅同一 repository，未驗跨行程或 PG 復原。 |
| 初讀在成功稽核寫入後拋錯 | `atomic`、`_audit`，`test_first_read_cannot_expose_an_unaudited_revision` | 以獨立 repository 對同一原件成功查詢取得確切 revision。舊版回滾後原實例仍能讀出 178.76 → 完整狀態與讀前相同，兩實例均回 404，重試提交後可讀。 | 僅在真正的 `_audit` 寫入後注入 RuntimeError。 |
| 已有原版，第二版稽核失敗 | `StoreState` 四組索引，`test_audit_exception_rolls_back_cost_sources_and_allows_corrected_retry` | 舊版把第一版誤判為倒退 → 讀前後完整狀態相等，原版仍可讀，同版修正後重試為 180。 | 未模擬實體資料庫故障。 |
| 同版異文、來源倒退或名單不一致 | `_remember`，`test_another_instance_cannot_replace_shared_sources` 9 組 | 舊版 9 組均未拒絕 → 同版費率／費用改值，費率／費用／財會版倒退，增刪名單，替換執行人費率來源或改完整性，均回 409 `cost_source_conflict`。只多一筆拒絕稽核，正確資料可重試。 | 名單真實性與單價核定由財會提供。 |
| 當前和歷史均重驗權限 | `_authorize_case_staff_principal`、`_authorize_staff`、`_fulfillment_rows`，`test_new_instance_rechecks_scope_and_tenant_before_current_or_historical_reads` | 既有撤權 403、跨租戶及錯案 404 仍成立，拒絕前未查財會。原本另一實例讀合法歷史 404 → 不同租戶同來源可各自讀回正確版本與單價。 | 合成 ActorContext，未驗正式 IdP 或 HTTP scope。 |
| 原分攤、結案與副作用 | 交錯查詢比較整份 StoreState，搭配下列成本及結案回歸 | 只允許四組索引及讀取稽核變動。案件、工時、冪等、outbox、jobs 等均無異動。無應付、出款或退款命令。 | 未接 M14、LEDGER 或 KPI。 |
| 獨立審查與必要 CI | 本分支 PR 與 candidate lifecycle | 交審時由 Antigravity 及 GitHub bus 核對完整候選 SHA。 | 本檔不授予審查、CI、合併或母卡驗收結論。 |

### 重跑修前反例

以下命令以暫存目錄解出基準產品與最終測試，不切換工作樹。13 failed，0 skipped，exit 1。首次嘗試縮小匯出範圍漏了 `modules/__init__.py`，收集失敗 exit 4，已補齊後重跑，收集失敗未計入反例。

```bash
python3 -B - <<'PY'
import io, subprocess, sys, tarfile, tempfile
with tempfile.TemporaryDirectory() as folder:
    for rev, paths in [
        ("97c6a00a93e119031b54fced6e287d331b38e745", ["apps/api/src/modules/__init__.py", "apps/api/src/modules/service_cases", "tests/modules/service_cases"]),
        ("6bdb4999a974c54fa4d6bb35da0faf6cf9c25c10", ["tests/modules/service_cases/test_ux5_cost_transactions.py"])
    ]:
        archive = subprocess.check_output(["git","archive",rev,"--",*paths])
        with tarfile.open(fileobj=io.BytesIO(archive)) as package:
            package.extractall(folder, filter="data")
    sys.exit(subprocess.call([sys.executable,"-B","-m","pytest","-q","tests/modules/service_cases/test_ux5_cost_transactions.py","--tb=short"],cwd=folder))
PY
```

### 首輪修正後回歸

下列均為 exit 0，測試均 0 skipped。專項已包含在 M13 模組數內。前三項及模組在 `6bdb499` 重跑。QA 與 jsdom 在 `efe95db` 執行，與 `6bdb499` 的產品碼完全相同。Node v22.23.5。

| 根目錄命令 | 實跑結果 |
| --- | --- |
| `python3 -B -m pytest -q tests/modules/service_cases/test_ux5_cost_transactions.py --tb=short` | 13 passed |
| `python3 -B -m pytest -q tests/modules/service_cases/test_ux5_service_costs.py --tb=short` | 46 passed |
| `python3 -B -m pytest -q tests/modules/service_cases/test_ux5_closure_evidence.py --tb=short` | 66 passed |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/service_cases --tb=short` | 175 passed |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q qa/test_ux_v4_service.py qa/test_ui_registry.py --tb=short` | 14 passed，1 項 Starlette／httpx 棄用警告 |
| `PYTHONPATH=.:apps/api/src node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` | 19 passed，含原工作頁與歷史頁的結案、重開、衝突與失聯恢復，TestClient 同一棄用警告 |
| `python3 -B scripts/validate_contracts.py` | 14 模組、240 operations、407 schemas、64 events、447 正例、475 反例 |
| `python3 -B scripts/validate_docs.py`、`python3 -B scripts/check_public_repository.py` | 文件追蹤與既有公開倉庫檢查通過 |
| `git diff --check 97c6a00..HEAD`、`git diff --exit-code 97c6a00..HEAD -- api events database/migrations config/rbac-matrix.csv` | 無空白錯誤，契約、事件、核心 migration 與 RBAC 無差異 |

本機使用記憶體交易、行程內 TestClient 和 jsdom。沒有啟動產品、瀏覽器測試伺服器或 Docker Compose。正式 PG 持久化、HTTP 成本讀權、財會提供端、分攤政策、S14.3 成本明細畫面與母卡完整驗收仍由原交付流程處理。
