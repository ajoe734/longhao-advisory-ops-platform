# UX5-ATTRIBUTION-DEV-15　公司名單回收、核定政策選版、模擬與限制修正證據

接回母卡 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)（第 4 節 UC-12-A、UC-12-F，W04、W05，S12.4）。本子卡只做可獨立驗證的開發，不修改母卡狀態、相依、候選、正式驗收值或 `operational_acceptance_sha`；合併後由母卡正常同步接回，保留 `UX5-OPPORTUNITY` 相依與全部正式驗收。

- **基準 SHA (`origin/dev`)**: `cee8d164daae97ce22281425637b6d55ffc498a4`
- **工作分支**: `antigravity2/ux5-attribution-dev-15`
- **環境**: Linux VM，Python 3.12.3（主工作區 `.venv`），Node v22.23.5，TypeScript 7.0.2，Vite 8.3.8。全部使用合成身分與 fake ports，未啟動 dev server、瀏覽器、Playwright 或 Docker Compose。
- **未核定政策聲明**: 七天（168 小時）服務中斷門檻、獎金率、成熟天數均為既有合成測資參數，**不是正式核定政策**。

## 1. 完整缺口盤點（G01–G27 分工對照）

對照 [DEV-13](ux5-attribution-subflow-behavior.md) 與 [DEV-14](ux5-recorded-gap-fix.md)（合併 `b5437d063c807591f95df925000bb54d2dda9246`）：

| 範圍歸屬 | 項目 | 本卡處置／狀態 |
| --- | --- | --- |
| **本次完成（M11 / S12.4）** | **G03(b)** 離職生效早於現任歸屬起點 | 已於 `service.py::record_employee_departure` 修正：不倒改原 `valid_from`、以 `max(now, assignment.valid_from)` 結束區間並保留權威 `effective_at` 於收據、事件與快照；即時撤權並通過時間邊界驗證。 |
| **本次完成（M11）** | **G21** 正式回收接受未來時間 | 已於 `service.py::evaluate_company_pool` 加入未來時間閘門（`dry_run=False` 且 `as_of > now` → `422 future_as_of_not_allowed`），保留有效年約與原歸屬；`dry_run=True` 仍可模擬未來。 |
| **本次完成（M11 + consumer）** | **G22** 釋出與事件入口引用草稿政策 | 新增單一選版來源 `domain.py::is_policy_effective` / `select_effective_policy`，並於 `service.py`（移除 `_require_tenant_policy`）與 `workers/tasks/ownership_pool/consumer.py` 統一使用；禁止引用草稿或未生效版，歷史引用不改寫。 |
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

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版重現 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| G03(b) 離職生效早於現任起點 | `apps/api/src/modules/ownership_pool/service.py::record_employee_departure` | `cee8d164`: HTTP `422 invalid_interval_order` → 修正版：`202` 關閉既有區間（`valid_from` 不倒改、以 `max(now, valid_from)` 結束並保留 `departure_effective_at`）、即時撤權 `403 actor_departed` / `422 salesperson_departed` | `test_ux5_pool_policy_lifecycle.py`（11 過，退出 0） | G03(a) CRM 分派與人事事件接線屬 `UX5-OPPORTUNITY`／`UX5-PEOPLE` |
| G21 正式回收拒絕未來時間 | `apps/api/src/modules/ownership_pool/service.py::evaluate_company_pool` | `cee8d164`: `202 eligible_count=1, owner_state="released"` → 修正版：`dry_run=False` 且 `as_of > now` 回 `422 future_as_of_not_allowed` 零寫入；`dry_run=True` 仍允許模擬未來；168h 精確邊界與多契約聯集正確 | `test_ux5_pool_policy_lifecycle.py`（11 過，退出 0）；既有 `test_m11_uat.py::test_uat_m11_006` 因未推進時鐘觸發預期阻擋（失敗 1，詳見 §5） | 需 Supervisor 將 `test_m11_uat.py` 加入 `write_scopes` 後更新測試時鐘 |
| G22 釋出與事件入口一致選用核定生效政策 | `domain.py::DEFAULT_POLICY_CODE`, `is_policy_effective`, `select_effective_policy`；`service.py::_require_effective_policy`、`get_current_company_pool_policy`、`assign_maintenance_owner`、`release_maintenance_owner`、`record_employee_departure`、`evaluate_company_pool`；`workers/tasks/ownership_pool/consumer.py::_ensure_pool_baseline` | `cee8d164`: release 與 consumer 皆引用草稿 `:2`（current 為 `:1`）→ 修正版：全入口僅選已核定且 `approved_at <= at` 之最高版；僅草稿時 release/departure 拒 `pool_policy_not_approved`、consumer 略過建立基準、歷史引用維持 `:1` | `test_ux5_pool_policy_lifecycle.py`（11 過，退出 0）；既有 `test_m11_uat.py::test_uat_m11_008` 因期待草稿政策建立基準而 `KeyError`（失敗 1，詳見 §5） | `assign_maintenance_owner` 在租戶**完全無任何已生效核定政策**時保留既有草稿 FK 相容回退以不破壞 `UX5-OPPORTUNITY` 持有之 `test_ux5_attribution_subflow_behavior.py::test_f_e02`（不開 `PoolEntry`、不對外暴露 `policy_version`） |
| G23 模擬候選與原因可追溯 | `domain.py::PoolEvaluation.candidate_rows`, `to_api(include_candidates=False)`；`service.py::get_pool_evaluation`, `_evaluate_customer`；[pool-evaluation-contract.md](../../../database/proposals/ux-v5/attribution/pool-evaluation-contract.md) | `cee8d164`: 僅 8 欄計數無候選 → 修正版：領域查詢 `get_pool_evaluation` 回傳中性候選與原因並通過本地契約替身驗證；正式 POST HTTP 維持 8 欄通過 `api/openapi.yaml` 嚴格檢查 | `test_ux5_pool_policy_lifecycle.py`（11 過，退出 0）；`ux5-pool-policy-lifecycle.test.mjs`（8 過，退出 0） | 公開 OpenAPI 擴充與 `GET /ownership/pool-evaluations/{evaluation_id}` 尚未整合至正式契約／`http.py`／`screens`（替身測試不記為正式整合通過） |
| G24 中性限制、失敗關閉與恢復 | `ports.py::RestrictionStatus`, `evaluate_restriction`, `FakeRestrictionPort`；`service.py`、`consumer.py` 全部限制呼叫點 | `cee8d164`: 非布林 `None` 失敗開啟、`RuntimeError` 當機、受限建立條目解除後仍卡 `suppressed` → 修正版：異常與非布林一律 `unknown`（認領 `503 restriction_unavailable`、評估 `blocked/restriction_status_unknown`、收據查詢 `unknown`），多來源需全數解除才恢復，零敏感詞彙 | `test_ux5_pool_policy_lifecycle.py`（11 過，退出 0）；`ux5-pool-policy-lifecycle.test.mjs`（8 過，退出 0） | 真實客訴／退款限制來源屬 `UX5-SERVICE`；CRM 開商機與銷售聯絡限制屬 `UX5-OPPORTUNITY` |
| G25 服務恢復回歸 | `service.py::_pool_entry_availability`（沿用 DEV-14 統一判斷） | 回歸通過：解除限制不會讓仍有有效付費服務的 `paid_service_lapse` 項目恢復可認領；服務再次結束後恢復可認領 | `test_ux5_pool_policy_lifecycle.py`、`test_ux5_recorded_gap_fix.py`（全過） | 復訂是否重算七天起點屬待核定政策 |
| S12.4 公司名單與政策預演元件 | `CompanyPoolWorkbench.tsx`、`PolicyPreview.tsx`、`types.ts`、`styles.css` | 移除硬編色票與 3px focus（全改用 `design/tokens.json` 變數、2px focus 並限縮於 `.m11-panel`）；區分 503/409/412 錯誤與重試；草案模擬醒目警示且無正式回收鈕；候選表支援有無 `candidates` 降級與版本不符隱藏 | `tsc -b`、`vite build`（退出 0）；全部 7 份 M11 Node 測試 **78/78 通過**（退出 0） | 未改 `apps/admin/src/screens/`、`apps/admin/tests/`；1440×900 實機瀏覽器截圖與互動驗收留待母卡 |
| 權限、版本、冪等、併發、跨租戶、守恆 | `test_ux5_pool_policy_lifecycle.py` 與既有 M11 套件 | 403/428/412/409/503、同鍵重播、異 payload 衝突、`Barrier(2)` 併發唯一承辦、跨租戶隔離與 outbox/歸屬守恆全數通過 | `test_ux5_pool_policy_lifecycle.py`（11 過，退出 0）；QA 68 過（退出 0）；`covers_all_storage` 1 過（退出 0） | PostgreSQL 實機套件（`test_ux5_postgres_*.py`）未於本 VM 執行，由 hosted CI 執行 |

## 4. 實跑命令與結果彙整

環境變數：`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`；Python 執行檔為主工作區 `.venv/bin/python`。

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 耗時 | 備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `pytest -q -rs -p no:cacheprovider tests/modules/ownership_pool/test_ux5_pool_policy_lifecycle.py` | 0 | 11 | 0 | 0 | 27.70s | 本卡新增專項測試 |
| `pytest -q -rs -p no:cacheprovider tests/modules/ownership_pool --ignore=...postgres_composition.py --ignore=...postgres_recovery.py --ignore=...pool_policy_lifecycle.py` | 1 | 200 | 2 | 0 | 304.74s | 僅 `test_m11_uat.py` 之 `test_uat_m11_006` 與 `test_uat_m11_008` 失敗（詳見 §5） |
| `pytest -q -rs -p no:cacheprovider qa/test_ux_v4_crm.py qa/test_ux_v5_workbench_assignment.py qa/test_synthetic_identities.py qa/test_synthetic_world.py qa/test_ui_registry.py` | 0 | 68 | 0 | 0 | 226.15s | 既有 QA 全過 |
| `pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 | 0 | 0 | 13.64s | 48 deselected |
| `(cd apps/admin && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build)` | 0 | — | 0 | 0 | 3.35s | 型別檢查與建置通過 |
| `PATH=.../.venv/bin:$PATH TZ=America/New_York node --test tests/modules/ownership_pool/ux5-{claim-inflight,claim-recovery,policy-preview-inflight,policy-preview-result-context,policy-preview-time,pool-policy-lifecycle,release-lifecycle}.test.mjs` | 0 | 78 | 0 | 0 | — | 首次未加 `.venv/bin` 至 `PATH` 時 `ux5-claim-recovery` 與 `ux5-policy-preview-time` 因缺 `fastapi` 失敗；補上 `PATH` 後 18/18 通過，其餘 5 份 60/60 通過（合計 78/78） |
| `tests/modules/ownership_pool/test_ux5_postgres_composition.py`、`test_ux5_postgres_recovery.py` | 未執行 | — | — | — | — | 本 VM 禁啟 Docker Compose；待 hosted `database-runtime-and-isolation` CI 執行 |

## 5. Blocker（需擴大 `write_scopes` 以更新既有過時測試）

以下唯一失敗檔案不在本卡 `write_scopes` 內，依規範未擅自修改，亦未放寬 G21/G22 產品閘門：

1. **`tests/modules/ownership_pool/test_m11_uat.py:165` — `test_uat_m11_006_only_full_168_hour_interruption_is_a_candidate`**
   - 原因：未推進 `m11["clock"]` 即以 `as_of = ends_at + 168h` 呼叫 `evaluate_company_pool(..., dry_run=False)`，現正確被 G21 未來時間閘門以 `ValidationError: future_as_of_not_allowed` 拒絕。
   - 建議修法：在 `live = service.evaluate_company_pool(...)` 前先 `m11["clock"].value = ends_at + timedelta(hours=168)`（並可同步補驗推進前 `dry_run=False` 會回 `future_as_of_not_allowed`）。
2. **`tests/modules/ownership_pool/test_m11_uat.py:215` — `test_uat_m11_008_unapproved_policy_blocks_live_recovery_but_allows_preview`**
   - 原因：僅建立草稿政策（`approve=False`）後消費 `contract.effective`，舊版 G22 缺陷會以草稿政策建立 `company_pool` baseline；修正後 consumer 正確略過建立 baseline，導致 `snapshot.current_assignment[(TENANT, CUSTOMER_A)]` 拋出 `KeyError`。
   - 建議修法：改為斷言 `(TENANT, CUSTOMER_A) not in snapshot.current_assignment` 與無任何 `PoolEntry` 引用草稿政策。

請 Supervisor 將 `tests/modules/ownership_pool/test_m11_uat.py` 加入 `UX5-ATTRIBUTION-DEV-15` 的 `write_scopes`，完成這兩處測試更新並全套重跑後即可正式推送並交 `Claude` 獨審。

## 6. 尚未完成與接回母卡提醒

- `operational_acceptance_sha` 與 `ux_v5_acceptance_report`：本文件提供本次同版工程原件與逐案例證據供母卡 `UX5-ATTRIBUTION` 接回，**不代填母卡驗收值**。
- 正式 OpenAPI／共用契約／`screens/`／1440×900 瀏覽器驗收／跨域限制來源／PostgreSQL 測試均保留在後續整合與母卡範疇。
