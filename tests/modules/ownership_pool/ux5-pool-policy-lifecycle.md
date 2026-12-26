# UX5-ATTRIBUTION-DEV-15　公司名單回收、核定政策選版、模擬與限制修正證據

接回母卡 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)（第 4 節 UC-12-A、UC-12-F，W04、W05，S12.4）。本子卡只做可獨立驗證的開發，不修改母卡狀態、相依、候選、正式驗收值或 `operational_acceptance_sha`；合併後由母卡正常同步接回，保留 `UX5-OPPORTUNITY` 相依與全部正式驗收。

- **基準 SHA (`origin/dev`)**: `cee8d164daae97ce22281425637b6d55ffc498a4`
- **既有錨點／退修候選**:
  - `178e76e1029a9f3ccfb3429e151fec02318833e6`（未 amend／未 rebase，完整保留）
  - `ad9f8f62bb99f102318af2fadd5b2415529923b7`（`Claude` 首輪完整獨審退修 B1–B5、M1–M3，完整保留）
- **本輪狀態**: **尚未交審（`wip` anchor commit）**——B1–B5 與 M1–M3 均已在現行 `write_scopes` 內完成並通過全部範圍內測試（含實庫 `PostgresRepository` 案例）；但嚴格 B2 (`valid_until > valid_from`) 與 B4 (`as_of` 政策生效時點) 觸發 **6 份範圍外既有舊測試檔**的舊固定時鐘／核准前 `as_of` 假設失敗，需 Supervisor 依 `AI_COLLABORATION_GUIDE.md` §0.7 核對平行衝突並擴充 `write_scopes` 後補齊全綠再交審。
- **工作分支**: `antigravity2/ux5-attribution-dev-15`
- **環境**: Linux VM，Python 3.12.3（主工作區 `.venv`，含 `pgserver` PostgreSQL 16.2），Node v22.23.5，TypeScript 7.0.2，Vite 8.3.8。全部使用合成身分與 fake ports，未啟動 dev server、瀏覽器、Playwright 或 Docker Compose。
- **未核定政策聲明**: 七天（168 小時）服務中斷門檻、獎金率、成熟天數均為既有合成測資參數，**不是正式核定政策**。

## 1. 完整缺口盤點（G01–G27 分工對照）

對照 [DEV-13](ux5-attribution-subflow-behavior.md) 與 [DEV-14](ux5-recorded-gap-fix.md)（合併 `b5437d063c807591f95df925000bb54d2dda9246`）：

| 範圍歸屬 | 項目 | 本卡處置／狀態 |
| --- | --- | --- |
| **本次完成（M11 / S12.4）** | **G03(b)** 離職生效早於現任歸屬起點（含 B2、B3） | `service.py::_close_interval` 嚴格檢查 `valid_until <= valid_from`；`record_employee_departure` 以 `effective_at if effective_at > valid_from else max(now, valid_from + 1us)` 關閉，不倒改 `valid_from`、不產生空區間，保留權威 `effective_at` 於收據／事件／快照；離職選版追溯時回退登錄當下有效版，僅草稿時仍保存離職並立即撤權、不建池條目、不引用草稿且清除 `current_assignment`。 |
| **本次完成（M11）** | **G21** 正式回收接受未來時間 | `service.py::evaluate_company_pool` 未來時間閘門（`dry_run=False` 且 `as_of > now` → `422 future_as_of_not_allowed`），保留有效年約與原歸屬；`dry_run=True` 仍可模擬未來。`test_uat_m11_006` 驗證門檻前一秒零寫入、到點同鍵成功。 |
| **本次完成（M11 + consumer）** | **G22** 政策選擇入口（含 B3、B4、B5） | `domain.py::is_policy_effective` / `select_effective_policy` 為單一選版來源；正式回收 `evaluate_company_pool`（含 `run_policy_sweep`）須在 `as_of` 與 `now` 均已核定生效且等於當前有效版（否則回 `422 policy_not_approved`／`422 policy_version_superseded`）；`dry_run` 仍可預演草稿與比較舊版。離職撤權不因政策未核定而被整筆拒絕（見 B3）。 |
| **本次完成（領域＋提案＋S12.4）** | **G23** 模擬候選與原因 | `domain.py::PoolEvaluation.candidate_rows()` 與 `service.py::get_pool_evaluation()` 提供中性候選與原因；正式 HTTP `POST /ownership/pool-evaluations` 仍嚴守現行 `PoolEvaluationResult`（`additionalProperties: false`）；公開 schema 差異提案見 [pool-evaluation-contract.md](../../../database/proposals/ux-v5/attribution/pool-evaluation-contract.md)（**尚未整合至正式 OpenAPI**）。 |
| **本次完成（M11 中性埠）** | **G24** 公司名單中性限制與查詢失敗阻擋（含 B1、M3） | `ports.py::evaluate_restriction` 移除 `AssertionError` 特例，**任何異常**或非布林值皆回 `unknown`（認領 `503 restriction_unavailable`、評估 `blocked/restriction_status_unknown`）；改派關閉 `suppressed` 條目並清 `suppressed_reason`，可認領性一律核對該條目之 `company_pool` 歸屬仍為 current 且未結束（涵蓋既存資料）。 |
| **保留回歸（DEV-14）** | **G25** 恢復服務後拒絕過期認領 | 已驗證 `paid_service_lapse` 項目於服務恢復後維持 `suppressed` 且認領回 `409 pool_entry_not_available`；解除限制不會繞過有效服務。 |
| **模組層完成（M2 更正）** | **S12.4** 前端元件與設計 token | `CompanyPoolWorkbench.tsx`、`PolicyPreview.tsx`、`types.ts`、`styles.css` 均採 `design/tokens.json` CSS 變數與模組層單元測試；**`apps/admin/src/screens/operations.tsx` 未接線**（見 §3 M2 說明，跨域實機瀏覽器驗收留待母卡 `UX5-ATTRIBUTION`）。 |
| **由其他卡處理** | G01–G02、G03(a)、G04–G11、G14、G17–G20、G26；G24 CRM 開商機與聯絡限制 | `UX5-OPPORTUNITY` |
| **由其他卡處理** | G24 客訴／退款限制來源交付 | `UX5-SERVICE` |
| **由其他卡處理** | G12 爭議保留、G13 重複獎金 | `UX5-BONUS` |
| **由其他卡處理** | G15 整批貢獻、G16 改善工作交接 | `UX5-KPI` |
| **由其他卡處理** | G27 已履約收入及財會確認 | `UX5-LEDGER` |

## 2. 退修項目（`ad9f8f62`：B1–B5、M1–M3）與修前／修後對照（`AI_COLLABORATION_GUIDE.md` §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | `ad9f8f62` 退修問題 → 本輪修正結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **B1** 雙重承辦回歸（破壞驗收 5） | `service.py::_close_dangling_pool_entry`、`_pool_entry_is_current_open`、`_pool_entry_availability`、`claim_pool_customer`；`test_ux5_pool_policy_lifecycle.py::test_b1_*`、`test_postgres_b2_b3_b1_*` | 舊版僅關 `state == "available"` 且 `_pool_entry_availability` 重算所有非 `claimed` 條目，導致受限改派後解除限制會雙重承辦 → 改派時一併關閉 `state != "claimed"` 並清 `suppressed_reason = None`；列表與認領皆核對條目所屬 `company_pool` 歸屬仍為 current 且 `valid_until is None`（涵蓋既存資料）；實庫 PostgreSQL 滿足 `pool_entry_suppression_check` | `test_ux5_pool_policy_lifecycle.py` + `test_m11_uat.py`（37 passed，exit 0，含 PG 16.2 `pgserver` 實庫） | hosted PG16 `database-runtime-and-isolation` 待交審後 CI 執行 |
| **B2** 離職產生空區間（G03b／驗收 4） | `service.py::_close_interval`、`record_employee_departure`；`test_m11_uat.py`；`test_ux5_pool_policy_lifecycle.py::test_g03b_*`, `test_b2_*`, `test_postgres_b2_b3_b1_*` | 舊版 `_close_interval` 僅拒 `<` 且 `close_at` 可等於 `valid_from`（正式庫 `CHECK(valid_until > valid_from)` 拒絕）→ `_close_interval` 改為嚴格 `<=` 拋 `422 invalid_interval_order`；`record_employee_departure` 使用 `effective_at if effective_at > valid_from else max(now, valid_from + 1us)`；三種邊界（`effective_at == valid_from`、`now == valid_from`、`valid_from > now`）記憶體與實庫 PG 皆通過 | 37 passed（exit 0，含實庫 PG 16.2）；既有 `test_ux5_postgres_recovery.py` + `composition` 等 158 passed（exit 0） | 5 份範圍外舊測試檔在固定時鐘下 `effective_from == valid_from`，待 Supervisor 擴充 `write_scopes`（見 §4） |
| **B3** 離職因選版整筆拒絕未撤權（驗收 2/4） | `service.py::record_employee_departure`；`test_ux5_pool_policy_lifecycle.py::test_g22_*`, `test_b3_*`, `test_postgres_b2_b3_b1_*` | 舊版僅用 `close_at` 選版且無後備，追溯離職與僅草稿均回 `422 pool_policy_not_approved` 未撤權 → 改採 `select_effective_policy(..., close_at) or select_effective_policy(..., now)`；無生效核定版（含僅草稿）仍關閉歸屬、刪除 `current_assignment`、保存離職並即時撤權，不建 `PoolEntry`、不引用草稿；實庫 PG 重載一致 | 37 passed（exit 0，含實庫 PG 16.2） | 無 |
| **B4** 正式回收未檢查 `as_of` 政策適用時點（G22／驗收 2） | `service.py::evaluate_company_pool`；`test_ux5_pool_policy_lifecycle.py::test_b4_*` | 舊版僅檢查 `is_policy_effective(policy, now)`，允許於核定前 `as_of` 正式移轉 → live 同時要求 `is_policy_effective(policy, as_of)` 與 `is_policy_effective(policy, now)`，否則 `422 policy_not_approved` 且零寫入；`dry_run` 仍允許模擬 | 37 passed（exit 0） | `UX5-OPPORTUNITY` 持有之 `test_ux5_attribution_subflow_behavior.py::test_f_e02` 在核准前擷取 `at` 並重用於核准後 live，待 Supervisor 擴充 `write_scopes`（見 §4） |
| **B5** 正式回收可用被取代版本（G22） | `service.py::evaluate_company_pool`；`test_ux5_pool_policy_lifecycle.py::test_b5_*` | 舊版 live 帶已核定舊版 `v1`（`v2` 為現行版）仍會執行回收 → live 指定版須同時等於 `as_of` 與 `now` 的 `select_effective_policy` 結果，否則 `422 policy_version_superseded` 且零寫入；`dry_run` 仍可比較舊版；已補 `run_policy_sweep` 正反案例 | 37 passed（exit 0） | 無 |
| **M1** 未來離職生效前顯示可認領 | `service.py::_pool_entry_availability`、`claim_pool_customer`；`test_ux5_pool_policy_lifecycle.py::test_m1_*` | 舊版未來離職立即顯示 `available` 但認領回 `422 invalid_interval_order` → 生效前（`now < entry.entered_at` 或 `now < assignment.valid_from`）顯示 `suppressed`/`[]` 且認領回 `409 pool_entry_not_available`；到點當下以 `claim_at = max(now, valid_from + 1us)` 可認領 `201` 且滿足嚴格區間；生效後以 `now` 關閉 `201` | 37 passed（exit 0） | 無 |
| **M2** S12.4 證據過度宣稱（`screens/operations.tsx` 未接線） | 文件更正（本文件 §1、§2、§5）；未修改範圍外 `apps/admin/src/screens/operations.tsx` | 原文件暗示正式畫面已呈現 503/409/412 分類與重試鈕 → **實際核對 `apps/admin/src/screens/operations.tsx`**：`CompanyPoolContent.claim`（約 lines 173–182）以 `catch` 呼叫 `setError(describe(failure))` 吞掉錯誤，未重拋給 `CompanyPoolWorkbench`，故模組新增之 503/409/412 內嵌分類與重新整理鈕**在正式畫面不會出現**；讀取錯誤（約 lines 186–188）走 `<StatePanel kind="failed" ... retry={reload} />`，故 `CompanyPoolWorkbench` 元件自己的「重試」鈕**也不會在正式畫面顯示**。`ux5-pool-policy-lifecycle.test.mjs` 係以自製會拋錯的 `onClaim` 與直接傳入 `state.kind === "error"` 測試獨立元件 | `ux5-pool-policy-lifecycle.test.mjs` 通過（含於 Node 測試 76/78；唯一 2 敗為範圍外 `ux5-policy-preview-time.test.mjs`） | **母卡接回點（`UX5-ATTRIBUTION`）**：`apps/admin/src/screens/operations.tsx` `CompanyPoolContent.claim` 重拋 `M11ApiError` 或改於外層整合 503/409/412 分類，並於 1440×900 實機瀏覽器驗收 |
| **M3** `evaluate_restriction` 對 `AssertionError` 特例放行 | `ports.py::evaluate_restriction`；`test_ux5_pool_policy_lifecycle.py::test_m3_*` | 舊版 `except AssertionError: raise` 與「任何異常皆 `unknown`」不符 → 移除特例，任何 `Exception`（含 `AssertionError`）皆 fail-closed 回 `"unknown"`（認領 `503 restriction_unavailable`、不洩漏訊息） | 37 passed（exit 0） | 無 |
| **保留項（G21／G23／G25／tokens）** | `service.py`、`domain.py`、`styles.css`、`pool-evaluation-contract.md` | 未來時間閘門與同鍵到點重送、G23 正式 POST 8 欄契約與提案界線、G25 服務恢復拒絕過期認領、CSS tokens 均維持通過 | `validate_docs` / `validate_contracts` / `validate_sql` / `longhao_platform.main --check` / `prepare_worktrees` 全數 exit 0 | G23 公開 OpenAPI 擴充尚未整合至正式契約 |

## 3. 本輪實跑命令與結果彙整（範圍內全綠＋範圍外失敗清單）

環境變數：`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`；Python 執行檔為主工作區 `.venv/bin/python`（含 `pgserver` PostgreSQL 16.2）。

| 命令 | 退出碼 | 通過 | 失敗／錯誤 | 略過 | 耗時 | 備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| `pytest -p no:cacheprovider -q -rs --tb=short tests/modules/ownership_pool/test_ux5_pool_policy_lifecycle.py tests/modules/ownership_pool/test_m11_uat.py` | 0 | 37 | 0 | 0 | 63.25s | 含實庫 `PostgresRepository`（B1/B2/B3）案例 |
| `pytest -p no:cacheprovider -q -rs --tb=short tests/modules/ownership_pool/test_{consumer,automation,admin_ui_contract,ux5_claim_http,ux5_claim_receipts,ux5_postgres_recovery,ux5_postgres_composition}.py` | 0 | 158 | 0 | 0 | 245.24s | 含既有實庫 PG 16.2 recovery／composition 套件（1 warning） |
| `pytest -p no:cacheprovider -q -rs --tb=short tests/modules/ownership_pool/test_{authorization,http,worker,ux5_recorded_gap_fix,ux5_attribution_subflow_behavior}.py` | 1 | 59 | 6 fail / 7 error | 0 | 560.61s | 全數屬 §4 列出之範圍外舊測試假設（非新回歸） |
| `(cd apps/admin && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build)` | 0 | — | 0 | 0 | 6.26s | 274 modules transformed |
| `PATH=.../.venv/bin:$PATH TZ=America/New_York node --test tests/modules/ownership_pool/ux5-{claim-inflight,claim-recovery,policy-preview-inflight,policy-preview-result-context,policy-preview-time,pool-policy-lifecycle,release-lifecycle}.test.mjs` | 1 | 76 | 2 fail | 0 | 61.01s | 唯一 2 敗為 §4 之 `ux5-policy-preview-time.test.mjs`（第 113–116 行 `effective_from=NOW`） |
| `validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`longhao_platform.main --check`、`prepare_worktrees.py --base HEAD` | 0 | — | 0 | 0 | 161s | 14 modules / 281 ops / 529 schemas / 74 events / 2819 SQL statements |

## 4. 需 Supervisor 擴充 `write_scopes` 之 6 份範圍外既有舊測試檔

依 `AI_COLLABORATION_GUIDE.md` §0.7，本輪**未修改**以下範圍外檔案；請 Supervisor 核對平行任務衝突（另註：`UX5-OPPORTUNITY` 持有 `test_ux5_attribution_subflow_behavior.py`）並更新 `write_scopes` 後續修至全綠：

| 檔案路徑 | Blob SHA (`ad9f8f62`) | 失敗案例與數量 | 最小修正原因 |
| --- | --- | --- | --- |
| `tests/modules/ownership_pool/test_authorization.py` | `0d3a1d2fcccfdaf6dba51e9f6bad1896b5ec13ae` | 2 fail：`test_idempotency_replay_returns_the_same_assignment`、`test_idempotency_key_reused_with_different_payload_conflicts` | 固定時鐘下 `seed_customer_with_contract` 後未推進時鐘即以 `effective_from=NOW` 指派，遭嚴格 B2 `_close_interval` 拒 `422 invalid_interval_order` |
| `tests/modules/ownership_pool/test_http.py` | `fabc369a3544190ee91ac326b59fdf7595a75787` | 2 fail：`test_assign_via_controller_sets_etag_and_replay_header`、`test_idempotency_replay_keeps_the_original_etag` | 同上（lines 36、113 固定時鐘 `effective_from=NOW`） |
| `tests/modules/ownership_pool/test_worker.py` | `6b0ccf32fbdc7bfc0c5ecb115253622773a625aa` | 1 fail：`test_policy_sweep_is_idempotent_per_key` | 同上（line 141 固定時鐘 `effective_from=NOW`） |
| `tests/modules/ownership_pool/test_ux5_recorded_gap_fix.py` | `365bda462c36631cf2a08b08031ff6b005fc5c20` | 7 setup error：`test_the_evaluation_and_the_claim_agree_on_what_is_in_force[*]` (6) + `test_a_claim_racing_the_new_service_leaves_one_owner` | 同上（`pooled` fixture line 201 固定時鐘 `effective_from=NOW`） |
| `tests/modules/ownership_pool/test_ux5_attribution_subflow_behavior.py` | `747d69a7f1a67e2bff19a269601fc30a672cf2a4` | 1 fail：`test_f_e02_an_unapproved_policy_only_simulates` | line 809 在政策核准前擷取 `at`，line 821 核准後於 line 823 重用 `live`（`as_of == at < approved_at`），遭 B4 拒 `422 policy_not_approved` |
| `tests/modules/ownership_pool/ux5-policy-preview-time.test.mjs` | `e1cfddc1381a872c27ba3b32d909c4536f764efe` | 2 fail：`CompanyPoolScreen → FetchM11Api → M11 dry_run 2026-12-20T00:30` / `:47` | `replay()` lines 113–116 固定時鐘 `seed_customer_with_contract` 後未推進時鐘即以 `effective_from=NOW` 指派，subprocess 拋 `ValidationError` 導致 `posts.length === 0` |

> **另註（可選）**：若需將本輪新增的實庫 PostgreSQL 案例（B1/B2/B3）一併納入 hosted CI `database-runtime-and-isolation` job（`.github/workflows/ci.yml` 清單僅列 `test_ux5_postgres_composition.py` 與 `test_ux5_postgres_recovery.py`），可同時將 `tests/modules/ownership_pool/test_ux5_postgres_recovery.py`（blob `12037b32f4a9a178a54810712a2e4014e348444f`）加入 `write_scopes`。

## 5. 尚未完成與接回母卡提醒

- 本文件與分支目前為 **anchor commit（`wip`）**，尚未 `handoff` 給 `Claude` 複審。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report`：本文件僅提供工程原件與證據供母卡 `UX5-ATTRIBUTION` 接回，**不代填母卡驗收值**。
- `apps/admin/src/screens/operations.tsx`（M2 未接線項目）、正式 OpenAPI（G23 公開擴充）、1440×900 瀏覽器驗收、跨域限制來源與 hosted PG16 CI 結果均保留於後續整合與母卡範疇，不計為正式整合通過。
