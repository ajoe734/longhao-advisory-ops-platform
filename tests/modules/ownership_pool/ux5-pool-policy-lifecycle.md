# UX5-ATTRIBUTION-DEV-15　公司名單回收、核定政策選版、模擬與限制修正證據

接回母卡 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)（第 4 節 UC-12-A、UC-12-F，W04、W05，S12.4）。本子卡只做可獨立驗證的開發，不修改母卡狀態、相依、候選、正式驗收值或 `operational_acceptance_sha`；合併後由母卡正常同步接回，保留 `UX5-OPPORTUNITY` 相依與全部正式驗收。

- **初始基準 SHA (`origin/dev`)**: `cee8d164daae97ce22281425637b6d55ffc498a4`
- **本輪同步 `origin/dev` SHA**: `e72cfeef5146d271e76280a784ae54355ba84c32`（merge commit `8025ca09148896999e11d950be965594fe91ba31`，無衝突）
- **既有保留提交（未 amend／未 rebase／未 force push）**:
  - `178e76e1029a9f3ccfb3429e151fec02318833e6`
  - `ad9f8f62bb99f102318af2fadd5b2415529923b7`（`Claude` 首輪完整獨審退修 B1–B5、M1–M3）
  - `9b685a1bd608c717161b79e1cfd7b5ce99213c30`（B1–B5、M1–M3 錨點提交，PR #629 前版 head）
- **本輪狀態**: **交審候選（交 `Claude` 複審，PR #629）**——已完成 B1–B5、M1–M3、`629-timing.patch`（6 份舊測試檔）、PG16 B1/B2/B3 與混合批次實庫測試接入 `test_ux5_postgres_recovery.py`、混合批次預覽與正式執行一致性修正，並於最新 `origin/dev` 同步後通過完整 M11 Python（274/274，含 PG16 實庫 46/46、0 skipped）、`qa/test_ux_v4_crm.py`（7/7）、Node（78/78）、admin build 與契約／文件／SQL 檢查。
- **工作分支**: `antigravity2/ux5-attribution-dev-15`
- **環境**: Linux VM，Python 3.12.3（主工作區 `.venv`，含 `pgserver` PostgreSQL 16.2），Node v22.23.5，TypeScript 7.0.2，Vite 8.3.8。全部使用合成身分與 fake ports，未啟動 dev server、瀏覽器、Playwright 或 Docker Compose。
- **未核定政策聲明**: 七天（168 小時）服務中斷門檻、獎金率、成熟天數均為既有合成測資參數，**不是正式核定政策**。

## 1. 完整缺口盤點（G01–G27 分工對照）

對照 [DEV-13](ux5-attribution-subflow-behavior.md) 與 [DEV-14](ux5-recorded-gap-fix.md)（合併 `b5437d063c807591f95df925000bb54d2dda9246`）：

| 範圍歸屬 | 項目 | 本卡處置／狀態 |
| --- | --- | --- |
| **本次完成（M11 / S12.4）** | **G03(b)** 離職生效早於現任歸屬起點（含 B2、B3） | `service.py::_close_interval` 嚴格檢查 `valid_until <= valid_from`；`record_employee_departure` 以 `effective_at if effective_at > valid_from else max(now, valid_from + 1us)` 關閉，不倒改 `valid_from`、不產生空區間，保留權威 `effective_at` 於收據／事件／快照；離職選版追溯時回退登錄當下有效版，僅草稿時仍保存離職並立即撤權、不建池條目、不引用草稿且清除 `current_assignment`。PG16 實庫已驗證。 |
| **本次完成（M11）** | **G21** 正式回收接受未來時間 | `service.py::evaluate_company_pool` 未來時間閘門（`dry_run=False` 且 `as_of > now` → `422 future_as_of_not_allowed`），保留有效年約與原歸屬；`dry_run=True` 仍可模擬未來。`test_uat_m11_006` 驗證門檻前一秒零寫入、到點同鍵成功。 |
| **本次完成（M11 + consumer）** | **G22** 政策選擇入口（含 B3、B4、B5） | `domain.py::is_policy_effective` / `select_effective_policy` 為單一選版來源；正式回收 `evaluate_company_pool`（含 `run_policy_sweep`）須在 `as_of` 與 `now` 均已核定生效且等於當前有效版（否則回 `422 policy_not_approved`／`422 policy_version_superseded`）；`dry_run` 仍可預演草稿與比較舊版。離職撤權不因政策未核定而被整筆拒絕（見 B3）。 |
| **本次完成（領域＋提案＋S12.4）** | **G23** 模擬候選與原因（含混合批次一致性） | `domain.py::PoolEvaluation.candidate_rows()` 與 `service.py::get_pool_evaluation()` 提供中性候選與原因；正式 HTTP `POST /ownership/pool-evaluations` 仍嚴守現行 `PoolEvaluationResult`（`additionalProperties: false`）；`service.py::_plan_pool_evaluation()` 讓 `dry_run=True` 與 `dry_run=False` 共用同一嚴格 `as_of <= assignment.valid_from` 檢查，零部分寫入。公開 schema 差異與混合批次替代略過選項提案見 [pool-evaluation-contract.md](../../../database/proposals/ux-v5/attribution/pool-evaluation-contract.md)（**尚未整合至正式 OpenAPI**）。 |
| **本次完成（M11 中性埠）** | **G24** 公司名單中性限制與查詢失敗阻擋（含 B1、M3） | `ports.py::evaluate_restriction` 移除 `AssertionError` 特例，**任何異常**或非布林值皆回 `unknown`（認領 `503 restriction_unavailable`、評估 `blocked/restriction_status_unknown`）；改派關閉 `suppressed` 條目並清 `suppressed_reason`，可認領性一律核對該條目之 `company_pool` 歸屬仍為 current 且未結束（涵蓋既存資料）。PG16 實庫已驗證。 |
| **保留回歸（DEV-14）** | **G25** 恢復服務後拒絕過期認領 | 已驗證 `paid_service_lapse` 項目於服務恢復後維持 `suppressed` 且認領回 `409 pool_entry_not_available`；解除限制不會繞過有效服務。 |
| **模組層完成（M2 保留）** | **S12.4** 前端元件與設計 token | `CompanyPoolWorkbench.tsx`、`PolicyPreview.tsx`、`types.ts`、`styles.css` 均採 `design/tokens.json` CSS 變數與模組層單元測試；**`apps/admin/src/screens/operations.tsx` 未接線**（見 §2 M2 說明，跨域實機瀏覽器驗收留待母卡 `UX5-ATTRIBUTION`）。 |
| **由其他卡處理** | G01–G02、G03(a)、G04–G11、G14、G17–G20、G26；G24 CRM 開商機與聯絡限制 | `UX5-OPPORTUNITY` |
| **由其他卡處理** | G24 客訴／退款限制來源交付 | `UX5-SERVICE` |
| **由其他卡處理** | G12 爭議保留、G13 重複獎金 | `UX5-BONUS` |
| **由其他卡處理** | G15 整批貢獻、G16 改善工作交接 | `UX5-KPI` |
| **由其他卡處理** | G27 已履約收入及財會確認 | `UX5-LEDGER` |

## 2. 退修項目（`ad9f8f62`：B1–B5、M1–M3）與本次接回項（1–7）對照（`AI_COLLABORATION_GUIDE.md` §0.7）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版問題 → 修正版結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **B1** 雙重承辦回歸（驗收 5） | `service.py::_close_dangling_pool_entry`、`_pool_entry_is_current_open`、`_pool_entry_availability`、`claim_pool_customer`；`test_ux5_pool_policy_lifecycle.py::test_b1_*`；`test_ux5_postgres_recovery.py::test_pg16_b1_*` | 舊版改派僅關 `available` 且重算所有非 `claimed` 條目 → 改派一併關閉 `state != "claimed"` 並清 `suppressed_reason = None`；列表與認領核對所屬 `company_pool` 歸屬為 current 且未結束 | 非 PG M11 228 passed（exit 0）；PG16 `test_ux5_postgres_recovery.py` 20/20（0 skipped，exit 0） | hosted PG16 `database-runtime-and-isolation` 待交審後 CI 執行 |
| **B2** 離職產生空區間（G03b／驗收 4） | `service.py::_close_interval`、`record_employee_departure`；`test_ux5_pool_policy_lifecycle.py::test_g03b_*`, `test_b2_*`；`test_ux5_postgres_recovery.py::test_pg16_b2_*` | 舊版僅拒 `<` 且 `close_at` 可等於 `valid_from` → `_close_interval` 嚴格拒 `<=`（`422 invalid_interval_order`）；離職使用 `effective_at if effective_at > valid_from else max(now, valid_from + 1us)` 並保留權威 `effective_at`；三邊界（equal、retro、future `valid_from`）通過 PG16 `CHECK (valid_until > valid_from)` | 非 PG M11 228 passed（exit 0）；PG16 20/20（0 skipped，exit 0） | 無 |
| **B3** 離職因選版整筆拒絕未撤權（驗收 2/4） | `service.py::record_employee_departure`；`test_ux5_pool_policy_lifecycle.py::test_g22_*`, `test_b3_*`；`test_ux5_postgres_recovery.py::test_pg16_b3_*` | 舊版追溯或僅草稿回 `422 pool_policy_not_approved` 未撤權 → 改 `select_effective_policy(..., close_at) or select_effective_policy(..., now)`；無生效核定版（僅草稿）仍關閉歸屬、刪除 `current_assignment`、保存離職、撤權且不建 `PoolEntry`、不引用草稿 | 非 PG M11 228 passed（exit 0）；PG16 20/20（0 skipped，exit 0） | 無 |
| **B4** 正式回收未檢查 `as_of` 政策適用時點（G22／驗收 2） | `service.py::evaluate_company_pool`；`test_ux5_pool_policy_lifecycle.py::test_b4_*`；`test_ux5_attribution_subflow_behavior.py::test_f_e02_*` | 舊版僅檢查 `now` → live 同時要求 `is_policy_effective(policy, as_of)` 與 `is_policy_effective(policy, now)`，否則 `422 policy_not_approved` 且零寫入；`test_f_e02` 保留核准前 `as_of` 拒 `422` 且零寫入，改用 `approved_at` 後成功 | 非 PG M11 228 passed（exit 0） | 無 |
| **B5** 正式回收可用被取代版本（G22） | `service.py::evaluate_company_pool`；`test_ux5_pool_policy_lifecycle.py::test_b5_*` | 舊版 live 帶舊版 `v1` 仍會回收 → live 指定版須同時等於 `as_of` 與 `now` 之 `select_effective_policy`，否則 `422 policy_version_superseded` 且零寫入；`dry_run` 仍可比較舊版 | 非 PG M11 228 passed（exit 0） | 無 |
| **M1** 未來離職生效前顯示可認領 | `service.py::_pool_entry_availability`、`claim_pool_customer`；`test_ux5_pool_policy_lifecycle.py::test_m1_*` | 生效前（`now < entered_at` 或 `now < valid_from`）顯示 `suppressed`/`[]` 且認領回 `409 pool_entry_not_available`；到點當下以 `max(now, valid_from + 1us)` 可認領 `201`，生效後以 `now` 關閉 `201` | 非 PG M11 228 passed（exit 0） | 無 |
| **M2** S12.4 證據界線（`screens/operations.tsx` 未接線） | 文件保留說明（本文件 §1、§2、§4）；未修改範圍外 `apps/admin/src/screens/operations.tsx` | 實際核對 `apps/admin/src/screens/operations.tsx`：`CompanyPoolContent.claim` 以 `catch` 吞掉錯誤呼叫 `setError(describe(failure))`，未重拋給 `CompanyPoolWorkbench`，故模組 503/409/412 內嵌分類與重新整理鈕**在正式畫面不會出現**；讀取錯誤走 `<StatePanel kind="failed" retry={reload} />`，故元件自己的「重試」鈕**亦不會在正式畫面顯示** | Node 78 passed（0 fail / 0 skip，exit 0） | **母卡接回點（`UX5-ATTRIBUTION`）**：`operations.tsx` 重拋 `M11ApiError` 或整合分類，並於 1440×900 實機瀏覽器驗收 |
| **M3** `evaluate_restriction` 對 `AssertionError` 特例放行 | `ports.py::evaluate_restriction`；`test_ux5_pool_policy_lifecycle.py::test_m3_*` | 移除 `except AssertionError: raise`，任何異常（含 `AssertionError`）皆 fail-closed 回 `"unknown"`（認領 `503 restriction_unavailable`、不洩漏訊息） | 非 PG M11 228 passed（exit 0） | 無 |
| **Item 1–3** `629-timing.patch`（6 份舊測試檔） | 核對 `.artifacts/ux5-attribution-629-9b685a1b-1227/SHA256SUMS` 全 OK 後套用 `629-timing.patch`（未重複套用）：`test_authorization.py`、`test_http.py`、`test_worker.py`、`test_ux5_recorded_gap_fix.py`、`ux5-policy-preview-time.test.mjs`、`test_ux5_attribution_subflow_behavior.py`（僅改 `test_f_e02_an_unapproved_policy_only_simulates`） | 舊固定時鐘 `effective_from=NOW` 失敗 → 推進時鐘 1 秒（`test_worker.py` 掃描再推 1 秒）；`test_f_e02` 先驗證核准前 `as_of` 回 `422 policy_not_approved` 零寫入，改用 `approved_at` 後成功 | `test_ux5_attribution_subflow_behavior.py` 等 98 passed（narrow）；全套非 PG M11 228 passed；Node 78 passed（exit 0） | `test_ux5_attribution_subflow_behavior.py` 其他案例未改動，保留與 PR 619 一般合併相容 |
| **Item 4** PG16 測試接入 `test_ux5_postgres_recovery.py` | `test_ux5_postgres_recovery.py` 新增 `new_actor(pg)` 與 `test_pg16_b1_*`、`test_pg16_b2_*`、`test_pg16_b3_*`、`test_pg16_mixed_batch_*`（移除 `test_ux5_pool_policy_lifecycle.py` 內重複 PG 案例與 import，維持該檔純記憶體） | 讓 `.github/workflows/ci.yml` 的 PG16 清單實際執行 B1/B2/B3 與混合批次實庫邊界 | PG16 `test_ux5_postgres_recovery.py` **20 executed / 20 passed / 0 skipped**；`test_ux5_postgres_composition.py` **26 executed / 26 passed / 0 skipped**（exit 0） | hosted PG16 CI 待交審後執行 |
| **Item 5** 混合批次預覽／正式執行一致性 | `service.py::_active_sales_assignment`、`_plan_pool_evaluation`、`evaluate_company_pool`；`test_ux5_pool_policy_lifecycle.py::test_mixed_batch_*`；`test_ux5_postgres_recovery.py::test_pg16_mixed_batch_*`；`pool-evaluation-contract.md` §2.4 | `9b685a1b` 重現：`offset_us=-1, 0` 時預覽回 `eligible_count=2`、正式執行回 `invalid_interval_order` → 共用 `_plan_pool_evaluation` 於任何寫入前嚴格檢查 `as_of <= assignment.valid_from`：`-1` 與 `0` 預覽／正式均回 `422 invalid_interval_order`（`field_name: as_of`）且零寫入；`1` 均 `eligible=2`；不影響非 eligible（例如 active 服務 `as_of == valid_from`）；替代「略過單筆」方案僅寫入 §2.4 提案 | Probe：`offset_us -1/0` preview & live 皆 `invalid_interval_order`, `changed []`；`offset_us 1` 皆 `eligible=2`。記憶體＋PG16 實庫回歸全綠 | 替代略過方案屬**未整合／待產品確認**提案 |
| **保留項（G21／G23／G25／tokens）** | `service.py`、`domain.py`、`styles.css`、`pool-evaluation-contract.md` | 未來時間閘門與同鍵到點重送、G23 正式 POST 8 欄契約與提案界線、G25 服務恢復拒絕過期認領、CSS tokens 均維持通過 | `validate_docs` / `validate_contracts` / `validate_sql` / `longhao_platform.main --check` / `prepare_worktrees` 全數 exit 0 | G23 公開 OpenAPI 擴充尚未整合至正式契約 |

## 3. 本輪實跑命令與結果彙整（`origin/dev` `e72cfeef` 合併後）

環境變數：`PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:`；Python 執行檔為主工作區 `.venv/bin/python`（含 `pgserver` PostgreSQL 16.2）。

| 命令 | 退出碼 | 執行／通過 | 失敗／錯誤 | 略過 | 耗時 | 備註 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 混合批次 probe（mirroring `observe_batch.py`，`offset_us` `-1, 0, 1`） | 0 | 3/3 | 0 | 0 | <2s | `-1, 0` 預覽／正式皆 `invalid_interval_order`、`changed []`、`lapse_entries 0`；`+1` 皆 `eligible=2`、`lapse_entries 2` |
| `pytest -p no:cacheprovider -q -rs --tb=short tests/modules/ownership_pool/ --ignore=tests/modules/ownership_pool/test_ux5_postgres_recovery.py --ignore=tests/modules/ownership_pool/test_ux5_postgres_composition.py` | 0 | 228 passed | 0 | 0 | 502.67s | 含 `test_ux5_pool_policy_lifecycle.py`、`test_m11_uat.py`、`test_consumer.py`、`test_automation.py`、`test_admin_ui_contract.py`、`test_ux5_claim_{http,receipts}.py` 與 5 份修補後 Python 測試（2 warnings） |
| `pytest -p no:cacheprovider -v -rs --tb=short tests/modules/ownership_pool/test_ux5_postgres_recovery.py tests/modules/ownership_pool/test_ux5_postgres_composition.py` | 0 | 46 passed | 0 | 0 | 187.10s | `test_ux5_postgres_recovery.py`: **20 executed / 20 passed / 0 skipped**（含 B1/B2/B3 與混合批次）；`test_ux5_postgres_composition.py`: **26 executed / 26 passed / 0 skipped**（2 warnings） |
| `pytest -p no:cacheprovider -q -rs --tb=short qa/test_ux_v4_crm.py` | 0 | 7 passed | 0 | 0 | 270.81s | 2 warnings |
| `PATH=.../.venv/bin:$PATH TZ=America/New_York node --test tests/modules/ownership_pool/*.test.mjs` | 0 | 78 passed | 0 | 0 | 94.43s | 0 cancelled / 0 todo |
| `(cd apps/admin && ./node_modules/.bin/tsc -b && ./node_modules/.bin/vite build)` | 0 | — | 0 | 0 | 3.83s | 274 modules transformed |
| `validate_docs.py` / `validate_contracts.py` / `validate_sql.py` / `longhao_platform.main --check` / `prepare_worktrees.py --base HEAD` | 0 | — | 0 | 0 | — | 14 modules / 281 ops / 529 schemas / 74 events / 2819 SQL statements |
| `scripts/check_public_repository.py` | 1 | — | worktree symlink | — | — | 僅回報本機 worktree 未追蹤之絕對路徑 symlink `apps/admin/node_modules`（指向主工作區，不納入 commit）；hosted CI 為乾淨 checkout |

靜態稽核：`git grep -n "pytest\.skip\|@pytest\.mark\.skip\|skipif" tests/modules/ownership_pool/` 零筆；`test_ux5_attribution_subflow_behavior.py` 僅改動 `test_f_e02_an_unapproved_policy_only_simulates`。

## 4. 尚未完成與接回母卡提醒

- 本候選已推送至 `origin/antigravity2/ux5-attribution-dev-15`（PR #629）並正式交 `Claude` 獨審；**未呼叫 `done`**，待獨立審查與同版 hosted CI 結果。
- `operational_acceptance_sha` 與 `ux_v5_acceptance_report`：本文件僅提供工程原件與證據供母卡 `UX5-ATTRIBUTION` 接回，**不代填母卡驗收值**。
- `apps/admin/src/screens/operations.tsx`（M2 未接線項目）、正式 OpenAPI（G23 公開擴充與 §2.4 混合批次替代略過提案）、1440×900 瀏覽器驗收、跨域限制來源與 hosted PG16 CI 結果均保留於後續整合與母卡範疇，不計為正式整合通過。
