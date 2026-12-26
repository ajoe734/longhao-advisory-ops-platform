# UX5-ATTRIBUTION-DEV-15　公司名單回收、核定政策選版、模擬與限制修正證據

接回母卡 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)（第 4 節 UC-12-A、UC-12-F，W04、W05，S12.4）。本子卡只做可獨立驗證的開發，不修改母卡狀態、相依、候選、正式驗收值或 `operational_acceptance_sha`；合併後由母卡正常同步接回，保留 `UX5-OPPORTUNITY` 相依與全部正式驗收。

- **基準 SHA (`origin/dev`)**: `cee8d164daae97ce22281425637b6d55ffc498a4`
- **既有產品錨點 commit**: `178e76e1029a9f3ccfb3429e151fec02318833e6`（未 amend／未 rebase，完整保留）
- **測試補丁接回**: 主倉庫 `.artifacts/ux5-attribution-dev-15-178e76e1-1227/test_m11_uat.patch`（SHA-256: `eb92f5a6ec955b4c53a6e3aeae245fb73913062f37225c711a00ff7037b577ce`，`git apply --check` / `git apply` / `git diff --check` 通過）
- **工作分支**: `antigravity2/ux5-attribution-dev-15`
- **環境**: Linux VM，Python 3.12.3（主工作區 `.venv`），Node v22.23.5，TypeScript 7.0.2，Vite 8.3.8。全部使用合成身分與 fake ports，未啟動 dev server、瀏覽器、Playwright 或 Docker Compose。
- **未核定政策聲明**: 七天（168 小時）服務中斷門檻、獎金率、成熟天數均為既有合成測資參數，**不是正式核定政策**。

## 1. 完整缺口盤點（G01–G27 分工對照）

對照 [DEV-13](ux5-attribution-subflow-behavior.md) 與 [DEV-14](ux5-recorded-gap-fix.md)（合併 `b5437d063c807591f95df925000bb54d2dda9246`）：

| 範圍歸屬 | 項目 | 本卡處置／狀態 |
| --- | --- | --- |
| **本次完成（M11 / S12.4）** | **G03(b)** 離職生效早於現任歸屬起點 | 已於 `service.py::record_employee_departure` 修正：不倒改原 `valid_from`、以 `max(now, assignment.valid_from)` 結束區間並保留權威 `effective_at` 於收據、事件與快照；即時撤權並通過時間邊界驗證。 |
| **本次完成（M11）** | **G21** 正式回收接受未來時間 | 已於 `service.py::evaluate_company_pool` 加入未來時間閘門（`dry_run=False` 且 `as_of > now` → `422 future_as_of_not_allowed`），保留有效年約與原歸屬；`dry_run=True` 仍可模擬未來。`test_uat_m11_006` 已更新並驗證門檻前一秒零寫入、到點同鍵成功。 |
| **本次完成（M11 + consumer）** | **G22** 釋出與事件入口引用草稿政策 | 新增單一選版來源 `domain.py::is_policy_effective` / `select_effective_policy`，並於 `service.py`（移除 `_require_tenant_policy`）與 `workers/tasks/ownership_pool/consumer.py` 統一使用；禁止引用草稿或未生效版，歷史引用不改寫。`test_uat_m11_008` 已更新並驗證草稿零建立與較新草稿不遮蔽核定版。 |
| **本次完成（領域＋提案＋S12.4）** | **G23** 模擬候選與原因 | `domain.py::PoolEvaluation.candidate_rows()` 與 `service.py::get_pool_evaluation()` 提供中性候選與原因；正式 HTTP `POST /ownership/pool-evaluations` 仍嚴守現行 `PoolEvaluationResult`（`additionalProperties: false`）；公開 schema 差異提案見 [pool-evaluation-contract.md](../../../database/proposals/ux-v5/attribution/pool-evaluation-contract.md)（**尚未整合至正式 OpenAPI**）。 |
| **本次完成（M11 中性埠）** | **G24** 公司名單中性限制與查詢失敗阻擋 | 新增 `ports.py::evaluate_restriction` fail-closed 包裝與多來源 `FakeRestrictionPort`；`service.py` 與 `consumer.py` 全數改用（異常或非布林值回 `unknown`，認領回 `503 restriction_unavailable`），受限建立之條目解除後可恢復，且不暴露敏感案件文字。 |
| **保留回歸（DEV-14）** | **G25** 恢復服務後拒絕過期認領 | 已驗證 `paid_service_lapse` 項目於服務恢復後維持 `suppressed` 且認領回 `409 pool_entry_not_available`；解除限制不會繞過有效服務。 |
| **本次完成（模組層）** | **S12.4** 前端元件與設計 token | 更新 `CompanyPoolWorkbench.tsx`、`PolicyPreview.tsx`、`types.ts`、`styles.css`（全改用 `design/tokens.json` CSS 變數，移除硬編色票與 3px focus），完成專項 jsdom/Vite 測試；**未改 `apps/admin/src/screens/` 或 `apps/admin/tests/`**，跨域實機瀏覽器驗收留待母卡。 |
| **由其他卡處理** | G01–G02、G03(a)、G04–G11、G14、G17–G20、G26；G24 CRM 開商機與聯絡限制 | `UX5-OPPORTUNITY` |
| **由其他卡處理** | G24 客訴／退款限制來源交付 | `UX5-SERVICE` |
| **由其他卡處理** | G12 爭議保留、G13 重複獎金 | `UX5-BONUS` |
| **由其他卡處理** | G15 整批貢獻、G16 改善工作交接 | `UX5-KPI` |
| **由其他卡處理** | G27 已履約收入及財會確認 | `UX5-LEDGER` |

## 2. 修前反例 vs 修後結果（基準 `cee8d164`）

修前以正式掛載 HTTP App（`TestClient(create_app(runtime))`）及 `M11EventConsumer` 執行唯讀 probe（退出 0，輸出如下）：

```json
{
  "G03b": {
    "status": 422,
    "code": "invalid_interval_order"
  },
  "G21": {
    "status": 202,
    "eligible_count": 1,
    "owner_state": "released"
  },
  "G22": {
    "release_policy_version": "company_pool_lapse:2",
    "consumer_baseline_policy_version": "company_pool_lapse:2",
    "current_policy_version": "company_pool_lapse:1"
  },
  "G23": {
    "status": 202,
    "keys": [
      "blocked_count",
      "dry_run",
      "eligible_count",
      "evaluated_count",
      "evaluation_id",
      "evidence_export_asset_id",
      "policy_version",
      "rule_status"
    ],
    "contains_customer": false
  },
  "G24": {
    "none_list_state": "available",
    "none_eval_eligible": 1,
    "exception_behavior": "RuntimeError:restriction down",
    "created_restricted_before_clear": "suppressed",
    "created_restricted_after_clear": "suppressed"
  }
}
```

## 3. 交付品質與交接對照表（`AI_COLLABORATION_GUIDE.md` §0.7）

同時覆蓋全部缺陷項（G03b／G21–G25／S12.4）及六項 `required_acceptance`：

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **驗收 1 / G21** 正式回收拒絕未來時間且保留有效付費服務與原歸屬 | `apps/api/src/modules/ownership_pool/service.py::evaluate_company_pool`；`tests/modules/ownership_pool/test_m11_uat.py::test_uat_m11_006` | `cee8d164`: `202 eligible_count=1, owner_state="released"`；`178e76e1` 未套補丁時舊 `UAT-006` 失敗於 `future_as_of_not_allowed` → 本候選：同鍵請求於門檻前一秒回 `422 future_as_of_not_allowed`（`field_name="as_of"`）且 `current_assignment`／`assignments`／`pool_entries`／`evaluations`／`outbox`／`idempotency` 全數零寫入；時鐘前進 1 秒到點後同鍵請求成功建立唯一 `paid_service_lapse` 紀錄；有效年約與原歸屬保留 | `test_m11_uat.py -k "m11_006 or m11_008"`（2 過，退出 0）；`test_m11_uat.py` + `test_ux5_pool_policy_lifecycle.py`（25 過，退出 0）；M11 全套非 PG（213 過，退出 0） | PG 實機套件待 hosted `database-runtime-and-isolation` CI 執行 |
| **驗收 2 / G22** 釋出與事件入口一致選用有效核定政策並保留歷史政策引用 | `domain.py::DEFAULT_POLICY_CODE`, `is_policy_effective`, `select_effective_policy`；`service.py::_require_effective_policy`、`get_current_company_pool_policy`、`assign_maintenance_owner`、`release_maintenance_owner`、`record_employee_departure`、`evaluate_company_pool`；`workers/tasks/ownership_pool/consumer.py::_ensure_pool_baseline`；`test_m11_uat.py::test_uat_m11_008` | `cee8d164`: release 與 consumer 皆引用草稿 `:2`（current 為 `:1`）；`178e76e1` 未套補丁時舊 `UAT-008` 於讀取草稿歸屬拋 `KeyError` → 本候選：僅草稿時契約事件、試算與拒絕均零寫入；`supervisor_b` 獨立核准後再建 `lapse_days=30` 新草稿，`CUSTOMER_B` 仍選已核定版且不追補 `CUSTOMER_A`；歷史引用維持 `:1` | `test_m11_uat.py -k "m11_006 or m11_008"`（2 過，退出 0）；25 過（退出 0）；M11 全套非 PG（213 過，退出 0） | `assign_maintenance_owner` 在租戶**完全無任何已生效核定政策**時保留既有草稿 FK 相容回退以不破壞 `UX5-OPPORTUNITY` 持有之 `test_ux5_attribution_subflow_behavior.py::test_f_e02`（不開 `PoolEntry`、不對外暴露 `policy_version`） |
| **驗收 3 / G23** 模擬候選與原因可追溯且不產生正式移轉或獎金 | `domain.py::PoolEvaluation.candidate_rows`, `to_api(include_candidates=False)`；`service.py::get_pool_evaluation`, `_evaluate_customer`；[pool-evaluation-contract.md](../../../database/proposals/ux-v5/attribution/pool-evaluation-contract.md)；`PolicyPreview.tsx` | `cee8d164`: 僅 8 欄計數無候選 → 本候選：領域查詢 `get_pool_evaluation` 回傳中性候選與原因、模擬零正式移轉或獎金，正式 POST HTTP 維持 8 欄通過 `validate_contracts.py`（529 schemas / 281 ops / 74 events）；`PolicyPreview` 草案警示與有無 `candidates` 降級均通過 | `test_ux5_pool_policy_lifecycle.py`（含於 25 過，退出 0）；`ux5-pool-policy-lifecycle.test.mjs`（含於 78 過，退出 0）；`validate_contracts.py`（退出 0） | 公開 OpenAPI 擴充與 `GET /ownership/pool-evaluations/{evaluation_id}` 尚未整合至正式契約／`http.py`／`screens`（領域替身不記為正式整合通過） |
| **驗收 4 / G03(b) / G24 / G25** 離職時間邊界與中性限制及服務恢復均有正反案例 | `service.py::record_employee_departure`；`ports.py::RestrictionStatus`, `evaluate_restriction`, `FakeRestrictionPort`；`service.py`、`consumer.py` 全部限制呼叫點；`service.py::_pool_entry_availability` | `cee8d164`: G03b `422 invalid_interval_order`、G24 `None` 失敗開啟與 `RuntimeError` 當機、受限建立解除後卡 `suppressed` → 本候選：G03b `202` 關閉區間不倒改 `valid_from`、保留 `departure_effective_at` 並即時撤權；G24 異常／非布林回 `unknown`（認領 `503 restriction_unavailable`、評估 `blocked/restriction_status_unknown`），多來源全解除才恢復，零敏感詞彙；G25 有效付費服務恢復後拒絕認領 `409 pool_entry_not_available` | M11 全套非 PG（213 過，退出 0）；7 份 Node 測試（78 過，退出 0） | G03(a) CRM 分派／人事接線屬 `UX5-OPPORTUNITY`／`UX5-PEOPLE`；真實客訴／退款限制來源屬 `UX5-SERVICE`；復訂是否重算七天起點屬待核定政策 |
| **驗收 5** 權限與預期版本及冪等及併發不破壞唯一承辦和原收據 | `service.py`、`test_ux5_pool_policy_lifecycle.py`、既有 M11 套件（含 `test_m11_uat.py::test_uat_m11_006` 同鍵拒絕後恢復） | 全數通過：403/428/412/409/503、同鍵重播、異 payload 衝突、同鍵被拒零寫入後到點可重送、`Barrier(2)` 併發唯一承辦、跨租戶隔離與 outbox/歸屬守恆 | M11 全套非 PG（213 過，退出 0）；QA（68 過，退出 0）；`covers_all_storage`（1 過，退出 0） | PostgreSQL 實機併發／RLS 套件（`test_ux5_postgres_*.py`）待 hosted CI 執行 |
| **S12.4** 公司名單與政策預演元件 | `CompanyPoolWorkbench.tsx`、`PolicyPreview.tsx`、`types.ts`、`styles.css` | 移除硬編色票與 3px focus（全改用 `design/tokens.json` CSS 變數、2px focus 限縮於 `.m11-panel`）；區分 503/409/412 錯誤與重試；草案模擬警示無正式回收鈕 | `tsc -b`、`vite build`（退出 0）；7 份 M11 Node 測試（78/78 通過，退出 0） | 未改 `apps/admin/src/screens/`、`apps/admin/tests/`；1440×900 實機瀏覽器截圖與互動驗收留待母卡 |
| **驗收 6** 一份候選完成全部本次領域增量並取得同版必要 CI 與獨立審查 | 沿 `antigravity2/ux5-attribution-dev-15` 保留 `178e76e1` 並疊加本輪測試補丁與證據提交 | 本機必要檢查與全套非 PG 測試全過，提交正式候選並建立 PR 交 `Claude` 首輪完整獨審 | `validate_docs`、`validate_contracts`、`validate_sql`、`longhao_platform.main --check`、`prepare_worktrees` 退出 0；PR／hosted CI 於 handoff 後回填同版結果 | 本機 `check_public_repository.py` 僅回報 harness 未追蹤符號連結 `apps/admin/node_modules`（無追蹤／任務檔問題）；hosted `contracts-and-documentation`、`ux5-uat`、`ux5-browser-evidence`、`database-runtime-and-isolation` 待 CI 執行 |

## 4. 實跑命令與結果彙整（本候選）

環境變數：`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`；Python 執行檔為主工作區 `.venv/bin/python`。

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 耗時 | 備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `pytest -p no:cacheprovider -q --tb=short tests/modules/ownership_pool/test_m11_uat.py -k "m11_006 or m11_008"` | 0 | 2 | 0 | 0 | 1.38s | 12 deselected；補丁前在 `178e76e1` 為 2 敗 |
| `pytest -p no:cacheprovider -q --tb=short tests/modules/ownership_pool/test_m11_uat.py tests/modules/ownership_pool/test_ux5_pool_policy_lifecycle.py` | 0 | 25 | 0 | 0 | 34.44s | 完整 UAT 與政策生命週期重驗通過 |
| `pytest -p no:cacheprovider -q -rs --tb=short tests/modules/ownership_pool --ignore=...postgres_composition.py --ignore=...postgres_recovery.py` | 0 | 213 | 0 | 0 | 636.98s | M11 全套非 PG（2 warnings）；0 失敗 0 略過 |
| `pytest -p no:cacheprovider -q -rs --tb=short qa/test_ux_v4_crm.py qa/test_ux_v5_workbench_assignment.py qa/test_synthetic_identities.py qa/test_synthetic_world.py qa/test_ui_registry.py` | 0 | 68 | 0 | 0 | 466.61s | 既有 QA 全過（2 warnings） |
| `pytest -p no:cacheprovider -q -rs --tb=short tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 46.54s | 48 deselected |
| `(cd apps/admin && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build)` | 0 | — | 0 | 0 | 2.41s | 274 modules transformed，型別檢查與建置通過 |
| `PATH=.../.venv/bin:$PATH TZ=America/New_York node --test tests/modules/ownership_pool/ux5-{claim-inflight,claim-recovery,policy-preview-inflight,policy-preview-result-context,policy-preview-time,pool-policy-lifecycle,release-lifecycle}.test.mjs` | 0 | 78 | 0 | 0 | 78.18s | 7 份 M11 Node 測試 78/78（0 fail / 0 skipped / 0 todo） |
| `python scripts/validate_docs.py` | 0 | — | 0 | 0 | — | 14 parallel modules, 281 API ops, 241 acceptance cases, 182 trace rows |
| `python scripts/validate_contracts.py` | 0 | — | 0 | 0 | — | 14 modules, 281 ops, 529 schemas, 74 event contracts, 513 pos / 533 neg |
| `python scripts/validate_sql.py` | 0 | — | 0 | 0 | — | 14 files, 2819 top-level statements |
| `python -m longhao_platform.main --check` | 0 | — | 0 | 0 | — | `status: ready`, 14 loaded, 0 missing, 0 broken, `release_gate_passed: true` |
| `python scripts/prepare_worktrees.py --base HEAD` | 0 | — | 0 | 0 | — | `mode: plan_only`, 14 modules |
| `python scripts/check_public_repository.py` | 1* | — | — | — | — | *僅回報隔離工作樹 harness 建立的未追蹤符號連結 `apps/admin/node_modules: symlink target must not be an absolute path`；追蹤與任務檔案零違規（hosted CI 為 `.gitignore` 忽略之實體目錄） |
| `tests/modules/ownership_pool/test_ux5_postgres_composition.py`、`test_ux5_postgres_recovery.py` | 未執行 | — | — | — | — | 本 VM 禁啟 Docker Compose；待 hosted `database-runtime-and-isolation` CI 執行 |

## 5. UAT-006／UAT-008 舊測試修正與 M11 全量同類盤點

已將 Supervisor 核對後加入 `write_scopes` 之 `tests/modules/ownership_pool/test_m11_uat.py` 套用補丁 `test_m11_uat.patch`（SHA-256 `eb92f5a6ec955b4c53a6e3aeae245fb73913062f37225c711a00ff7037b577ce`），並未放寬任何 G21／G22 產品閘門：

1. **`test_uat_m11_006_only_full_168_hour_interruption_is_a_candidate`**
   - 保留 167h 與 168h 試算；新增同鍵 `evaluate-006c` 於門檻前一秒執行 `dry_run=False` 必拒 `ValidationError(code="future_as_of_not_allowed", field_name="as_of")` 且六張快照集合零寫入；合成時鐘前進 1 秒到點後同鍵請求成功，原業務區間關閉並建立唯一 `paid_service_lapse` 紀錄。
2. **`test_uat_m11_008_unapproved_policy_blocks_live_recovery_but_allows_preview`**
   - 僅有草稿政策時，契約事件、試算與正式拒絕均不得建立歸屬或名單；`supervisor_b` 獨立核准第 1 版後再新增 `lapse_days=30` 新草稿，`CUSTOMER_B` 契約事件仍選核定版且不追補 `CUSTOMER_A`。
3. **其餘 M11 測試同類假設盤點**
   - 已檢索 `tests/modules/ownership_pool/*.py` 中所有 `evaluate_company_pool`、`approve=False`、`dry_run=False`、`propose_policy_version`、`record_employee_departure`、`release_maintenance_owner` 呼叫點（含 `test_ux5_postgres_recovery.py`、`test_ux5_postgres_composition.py` 與 `test_ux5_attribution_subflow_behavior.py`），無其他衝突的 G21／G22 舊測試假設；非 PG 全套 213/213 通過確認一致。

## 6. 尚未完成與接回母卡提醒

- `operational_acceptance_sha` 與 `ux_v5_acceptance_report`：本文件提供本次同版工程原件與逐案例證據供母卡 `UX5-ATTRIBUTION` 接回，**不代填母卡驗收值**。
- 正式 OpenAPI／共用契約（G23 公開擴充）／`apps/admin/src/screens/`／1440×900 瀏覽器驗收／跨域限制來源／PostgreSQL 16 實機測試均保留在後續整合、hosted CI 與母卡範疇，不把領域替身計為整合通過。
