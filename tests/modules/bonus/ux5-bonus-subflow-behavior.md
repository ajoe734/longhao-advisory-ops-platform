# UX5-BONUS-DEV-10｜正式模組回歸證據

接回 [UX5-BONUS](../../../project/ux-v5-workpackets/UX5-BONUS.md) 的 UC-15-D、UC-15-G。下方 DEV-7 原始紀錄保留當時的十二項缺口，本節更新其中六項，另補拆分尾差。

- 本卡分支 `codex/ux5-bonus-dev-10`，基準 `dfb28fdf5a08aae270936507728543cd2ff70bd9`。先在基準實跑六案，再加入兩個尾差入口案例。紅燈測試提交 `901c3a2570868068af871d3cc04e577426f06fc8` 僅動測試，兩個尾差案例可在該版直接重現。
- 參考 [DEV-8 的修前與退修對照](../../../database/proposals/ux-v5/bonus/complete-flow-verification.md)（`9c7fd41f`）及同目錄 `complete-flow.patch`（舊基準 `8da16ff8`）。只接入七項。DEV-9 的 `8e8ea9e9` 隔離工具沒有參與本次執行。DEV 至 DEV-7 既有證據見下方歷史盤點。UX5-REFUND-DEV-8 另由原卡交付，本次以既有退款鏈及財會 QA 驗證相容性。
- 首輪實跑版本 `a05872b6ca9083184ec76bf74fa7358f530cb843`，首輪交審版僅補本檔收證。Claude2 的兩項退修與後續驗證見下方「Claude2 首輪退修與複驗」。
- M12 指 [apps/api/src/modules/commissions](../../../apps/api/src/modules/commissions/)。[HTTP 六案](test_ux5_bonus_subflow_behavior.py) 沿用原測試名與原斷言，僅移除對應六個 `@product_gap`，另加強 G3、G4。通過正式 FastAPI 路由、合成角色、記憶體交易與 worker，僅在本地模擬財務來源與薪資回執，無真實款項。

| 觸發與接回 | 基準實跑失敗輸出節錄 | 正式實作與驗證結果 |
|---|---|---|
| USER-11，W03／W05 | `preview_commissions` 及 `create_commission_run → run_calculation_job` 均在 `calculation.py:111` 報 `ValidationError: rounded marketing and sales shares exceed the base pool` | `compute_split` 先驗原分配，只修正一單位捨入超額。[尾差測試](../commissions/test_rounding_conservation.py) 確認 563 × 15% 得 84.45，行銷 25.34、業務 59.11、公司 0。兩種捨入、0／2 位、兩種衰減共 48,000 組守恆，7,544 組扣一單位。A/B 只有受影響側標記，試算無應付，重播與重算固定。 |
| 例外批次，W03 | 上述錯誤使批次無法進入覆核 | `automation.TRACE_EXPLANATIONS` 解釋尾差。`_run_totals` 按認列計例外，混合批九列一例外。`_require_confirmed_splits` 阻擋核准，回 422 `policy_not_approved`。付款建批回 422 `run_not_approved`，無付款列、無核准事件，仍可檢視與退回。普通批次可由異人核准。[USER-11、BIZ-COM-05](../../../docs/18-decision-register.md) 記錄財務待確認。 |
| G3，W04 | `rejected_entry_state='exported' despite accepted=False` | `_entry_state` 取該列受理結果，已受理才匯出，拒付與未知仍為 approved，已追調保留 adjusted。 |
| G4，W04 | `status=409, code=entry_already_batched` | `create_commission_payout_batch` 先保留，`_available_awards` 組裝與覆核核對逐列淨額。第二批 202，只重編拒付列。核准時才更換已送出列索引，送出前退回仍指向第一批拒付列。第三批僅該列，成功回執不改原批。[三列測試](../commissions/test_contract_worker_http.py) 同時驗已受理、拒付及漏列未知，排隊、待核與送出後重建均 409。 |
| G8，W05 | `status=200, state='approved', unresolved_parameters=['age_anchor', 'year3_assisted_marketing_rule']` | `approve_commission_policy` 檢查 `unresolved_parameters()` 全五項，任缺一項回 409 `policy_unresolved_rules`，保留草案。核准另改日期或池率回 `policy_content_mismatch`。[政策測試](../commissions/test_uat.py) 核對缺率不得以核定值補過。 |
| G10，W01／W03 | `run2_status=202, entries_for_same_recognition=6 (expected 3)` | `_settling_recognitions` 以租戶和有效批次保留認列，換截止時間重送回 409，仍三列。整期排除已占用認列，明列重疊拒絕，相同輸入取回原批，新增收入不混進排隊批，被拒釋放後可重新結算。 |
| G11，W05 | `status=202 accepted future policy effective_from=2028-01-01T00:00:00Z for period=2027-01-01..2027-02-01` | `_require_applicable` 比較 UTC 起含迄不含的完整結算期，差一微秒即回 422 `policy_not_approved`。較高版次生效後，舊版排隊批失敗且不寫分錄，已算批不得核准，退回後能改用新版。 |
| G12，W05 | `status=200, state='approved', effective_from='2026-01-01T00:00:00.000000Z'` | `_guard_settled_periods` 對其他政策重疊已核准或匯出的期間回 409 `policy_not_approved`，禁止以一般參數附件追溯。相鄰期間可核准，不改舊分錄、政策、付款及 outbox。 |

## DEV-10 重跑方式

```bash
export PYTHONPATH=.:apps/api/src
gaps='gap_g3_ or gap_g4_ or gap_g8_ or gap_g10_ or gap_g11_ or gap_g12_'
python3 -m pytest -q tests/modules/bonus --runxfail -k "$gaps" --tb=short
python3 -m pytest -q tests/modules/commissions/test_rounding_conservation.py -k test_563 --tb=short
python3 -m pytest -q tests/modules/bonus -k "$gaps" --tb=short
python3 -m pytest -q --tb=short tests/modules/commissions
python3 -m pytest -q --tb=short -rx tests/modules/bonus
python3 -m pytest -q --tb=short tests/diagnostics/test_ux5_bonus_refund_chain.py
python3 -m pytest -q --tb=short qa/test_ux_v4_finance.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/check_public_repository.py
python3 scripts/validate_docs.py
git diff --check dfb28fdf5a08aae270936507728543cd2ff70bd9 HEAD
```

- 前兩條 pytest 在修正前均退出 1，六個 SpecGap、兩個 ValidationError。首輪工作樹的 `.artifacts/UX5-BONUS-DEV-10/before-gaps.log`、`before-rounding.log` 未入版，上表保留每項關鍵行。本輪另從 Git 匯出基準重驗。修後六案常態重跑 6 passed、15 deselected，退出 0。
- 四組回歸各退出 0，依序為 69 passed、15 passed 與 6 xfailed、2 passed、11 passed，合計 97 passed、6 xfailed、0 skipped。六個 xfail 僅限 G1、G2、G5、G6、G7、G9，未算通過。TestClient 有 Starlette 對 httpx 的棄用警告。
- 產生器一致性、文件與空白檢查均退出 0。公開倉庫檢查在派工工作樹退出 1，唯一原因為既有未追蹤的 `apps/admin/node_modules` 絕對路徑連結。保留連結不入版，在同一 SHA 乾淨本機 clone 重跑退出 0，檢查 2,850 檔。原始結果同目錄 `a05872b6-*.log`。
- 沿用既有 HTTP 欄位、事件及 `CommissionRun.recognition_ids`、`PayoutLine.accepted`。未改 API 產生檔、mocks、config、synthetic_seed、synthetic_projections、finance_control 或 migration。未驗 PostgreSQL 並行與部署，`0001_domains.sql` 的 `payout_line` 仍有租戶與分錄唯一鍵，持久化重編須由資料契約接回。未驗真實外部服務、瀏覽器或正式簽核。費率、品質門檻、尾差仍待具名核定。追溯差額報表需另訂契約。
- 合併後由母卡等 UX5-SUBSCRIPTION 釋放共用檔，接回其餘六案及 S15.4／S15.5。未代登 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`。

## Claude2 首輪退修與複驗

[PR #793](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/793) 的首輪候選為 `d38d2d61757aa35edca52465e5aaa708764089d7`。以下按 Claude2 在本卡的 `reopen` 逐項核對。修後實跑版為 `48151ed94240d1aecd30e2b188983393e5a94d48`，交審版只再更新本驗證文件。新候選完整 SHA、快檢及後續獨審以本卡交接紀錄為準。

| 退修情境 | 正式路徑與修正 | 舊版重現 → 修後結果 |
|---|---|---|
| F1a，202 後一筆認列離開結算期 | `service.py` 的 `run_calculation_job` 將占用、`_run_policy`、`_compute_lines` 與集合核對納入同一段寫入前檢查。只捕捉 `ConflictError`、`ValidationError`。 | 原為 `queued`，工作持續重試。修後第一輪即記 `failed` 和 `commission_basis_incomplete`，`_settling_recognitions` 釋放整批。 |
| F1b／c，正常列後才遇到年次 0 或合成淨額 −50 | `calculation.age_coefficient` 與 `compute_split` 保留原驗證。上述固定錯誤均在 `InMemoryRepository.atomic` 內更新批次版本、完成時間、`failure_code` 與拒絕稽核。 | 原為 `queued`，修後分別記 `validation_failed`、`commission_conservation_violated`。a／b／c 均無分錄、無 outbox。正常認列用新冪等鍵重送由 409 改為 202，僅新批有三列及一個 `commission.run_calculated` 事件。負值只測計算邊界。 |
| F1d，缺少 cohort | `ports.py` 拋出的 `DependencyUnavailableError` 繼續向外傳給 `CommissionJobRunner`。重試及重驅方式見 [M12 README](../../../apps/api/src/modules/commissions/README.md)。 | 兩版均重試。工作進入 `dead_letter` 後批次仍 `queued`，整期重送取回原批，單送正常列回 `recognition_already_settled`。補快照並附原因重驅原工作後有六列、一個計算事件。財務逾時恢復案亦通過。 |
| F2，明列兩批但第一批被保留或已無可付列 | `M12Controller.handle → create_commission_payout_batch` 在建批前要求 `_available_awards` 的結算批次集合與 `approved_run_ids` 完全相同。 | 第一批待組裝、待核、結果未知或已受理時，原本四案均回 202 且只剩一批。修後均回 409 `entry_already_batched`，無新增批次、工作、付款列或冪等回條。單送第二批仍可受理。明確拒付時兩批可合編，共兩列、合計 30。部分拒付仍只重編拒付列，已受理及未知列不重發。 |

### 重現退修與修後比對

[正式回歸案例](../commissions/test_contract_worker_http.py) 使用合成 M14 認列、M11 快照及薪資回執，經真實模組命令、記憶體交易與工作執行器。僅以可控時鐘推進重試等待。從倉庫根目錄執行，舊版僅在暫存副本換入測試檔。

```bash
export PYTHONPATH=.:apps/api/src
suite=tests/modules/commissions/test_contract_worker_http.py
cases='permanent_calculation_failure or missing_cohort or commission_job_runner or payout_requires_every_requested_run or partial_payout'
old=$(mktemp -d)
git archive d38d2d61757aa35edca52465e5aaa708764089d7 | tar -x -C "$old"
git show "7683821c1e610959c4b1a135dd5015c797089717:$suite" > "$old/$suite"
(cd "$old" && python3 -m pytest -q --tb=short "$suite" -k "$cases")
python3 -m pytest -q --tb=short "$suite" -k "$cases"
```

- 舊版退出 1，7 failed、4 passed、14 deselected。三個固定錯誤均見 `('queued', None, 'retry')`，四個付款案均見 `assert 202 == 409`。修後退出 0，11 passed、14 deselected。F1 可單獨在 `a5a3f030` 與 `2c32689b` 比對，F2 在 `7683821c` 與 `48151ed9` 比對。
- 補查預設重試上限時，沿用 `_queue_recognition_pair`，每次 `run_once` 回重試就將測試時鐘推進 300 秒。原候選 a／b／c 五次後均為 `dead_letter / queued`，重送正常認列仍 409。修後均為一次 `done / failed`。d 兩版五次後均為 `dead_letter / queued`，可補資料重驅。常態測試把上限設為兩次以驗證 d。
- 本輪也從 `git archive dfb28fdf` 重跑上節六案及兩個尾差入口，尾差只換入 `901c3a25` 的 `test_rounding_conservation.py`。實得相同六個 SpecGap 與兩個 ValidationError，各命令退出 1。修後六案常態執行 6 passed，兩個入口 2 passed，均退出 0。

### 本輪回歸及驗收邊界

- 上節四組回歸以 Python 3.12.3、pytest 9.2.0 逐組執行，皆退出 0。commissions 78 passed，bonus 15 passed、6 xfailed，退款鏈 2 passed，財務 QA 11 passed。合計 106 passed、6 xfailed、0 skipped。預期失敗仍為母卡 G1、G2、G5、G6、G7、G9。
- 加跑下列離線測試，合成世界 16 passed，退款模組 29 passed、12 xfailed，UX4 離線回歸 45 passed（含 77 個子測試），均退出 0。六案的單獨前後比對及下列前兩組採用 PyYAML 6.0.3 的安全 C 解析器加速讀取契約，四組主要回歸使用預設解析器。TestClient 仍有 Starlette 的 httpx 棄用警告。

```bash
python3 -c 'import pytest,sys,yaml; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short qa/test_synthetic_world.py
python3 -c 'import pytest,sys,yaml; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short tests/modules/refund
python3 -m pytest -q --tb=short tests/e2e/ux4_uat
python3 scripts/validate_contracts.py
```

- 契約產生器一致性、契約驗證（374 個操作、726 個 schema、84 項事件）、文件及 `git diff --check` 均退出 0。工作樹的公開倉庫檢查仍僅因未追蹤的 `apps/admin/node_modules` 絕對連結退出 1。用 `git clone --shared --single-branch --branch codex/ux5-bonus-dev-10 . "$clean"`（`clean` 為空暫存目錄）建立本機暫存副本，核對 HEAD 相同且工作樹乾淨，重跑 `python3 scripts/check_public_repository.py` 退出 0，共 2,850 檔。
- 本輪僅改 M12 的 `service.py`、`README.md`、上述工作執行器測試及本文件。沿用 `CommissionRun.state=failed` 與既有 HTTP 409，失敗碼留在內部批次與稽核。無契約、worker、migration、`synthetic_projections` 或財會模組變更。未測 PostgreSQL、瀏覽器、真實出款，未變更財務待核定事項或母卡驗收。獨審通過後才由候選流程啟動同 SHA 完整 CI，合併後接回 UX5-BONUS 的 W01、W03–W05。

---

# UX5-BONUS-DEV-7｜UC-15-D 與 UC-15-G 逐案行為驗證與缺口對照

接回 [UX5-BONUS](../../../project/ux-v5-workpackets/UX5-BONUS.md) 第 4 節的 UC-15-D（獎金試算、獨立核准、發放及追調）與 UC-15-G（獎金政策 A/B 成本試算、補正與獨立核定），共八案。規格另據 [UC_15.txt](../../../docs/ux-v5/text/UC_15.txt)、[S15_4.txt](../../../docs/ux-v5/text/S15_4.txt) 與 [S15_5.txt](../../../docs/ux-v5/text/S15_5.txt)。

本卡只新增本檔與 [test_ux5_bonus_subflow_behavior.py](test_ux5_bonus_subflow_behavior.py)，不修改產品程式、`tests/modules/commissions/`、`qa/`、共用契約產生檔、`apps/admin/src/registry.json` 或 `.github/workflows/ci.yml`。母卡 `UX5-BONUS` 保留對 `UX5-FOUNDATION`、`UX5-ATTRIBUTION`、`UX5-LEDGER` 的相依、S15.4／S15.5 畫面及全部正式驗收。

> **參數聲明**：本卡所有獎金率（`0.10`、`0.15`）、行銷年係數（`1.0`／`0.5`／`0.25`）、介入分拆（`0.3`／`0.7`）、衰減模式、退款扣回與品質門檻皆尚未由公司正式核定，測試中一律僅作**試算值／合成測試參數**，不自訂正式值。

## 結果摘要

- **八案覆蓋**：`UX5-UC-15-D-N01`、`D-E01` 至 `D-E03` 與 `UX5-UC-15-G-N01`、`G-E01` 至 `G-E03` 共八案皆已對應實際測試識別碼或既有測試引用；另有需等 `UX5-ATTRIBUTION` / `UX5-LEDGER` 的項目明列為未驗。
- **本卡實測**：共 **20 例**，其中 **8 passed、12 xfailed（strict xfail 限定 `SpecGap`）、0 skipped**。
- **`--runxfail` 核對**：12 項缺口全部停在 `SpecGap`（`AssertionError` 子類），無任何一項停在前置步驟或夾具錯誤。
- **缺口分類**：12 項缺口（G1–G12）中，**需修改 5 項**（G3、G4、G8、G10、G11）、**缺 7 項**（G1、G2、G5、G6、G7、G9、G12）。缺口不計為通過。

## 版本與提交紀錄

- 分支：`antigravity2/ux5-bonus-dev-7`
- 工作樹：隔離工作樹（`.artifacts/worktrees/auto/antigravity2-ux5-bonus-dev-7`）
- 開工基準：`origin/dev@b5437d06`（已驗證含 `62d4b0df29199c9bc867a5b5dc72876edc11c0fd`）
- 執行期間 `origin/dev` 前進 2 筆至 `b799d46a`（`cbeb4d58` UX5-REFUND-DEV-4、`b799d46a` UX5-PROFILE-DEV-12），均未修改 M12／M14／M10／M11、共用契約或 `tests/modules/bonus/`，故不另合併。
- 測試分段提交：
  - Stage 1（UC-15-D E02、E03）：`f4c01cea`
  - Stage 2（UC-15-D N01、E01）：`78acccc2`
  - Stage 3（UC-15-G N01、E01–E03）：`8931bb390e49e785e9c3ce42cbd07a4963896421`
- 完整測試實跑 SHA：`8931bb390e49e785e9c3ce42cbd07a4963896421`（`test_ux5_bonus_subflow_behavior.py` 之後未再變更；`c07ecaf249b7613a964de058a75746eaa9f09991` 與可攜路徑修正僅更新本說明文件，並已於最新 `HEAD` 重跑靜態與 PG16 登錄檢查）
- 最終候選 SHA（含本說明文件）：以最新提交 `git rev-parse HEAD` 與 `ai-status` 紀錄為準。因本環境無 GitHub 推送憑證，依任務指示只完成本機提交並保持工作樹乾淨，待 Supervisor 安排 `Claude2` 沿同一分支推送並改派未參與實作與推送的獨立審查。

## 既有交付與測試盤點（UX5-BONUS-DEV 至 DEV-6）

| 來源 | 合併 SHA | 已涵蓋範圍（引用，不重複撰寫） | 未涵蓋／本卡補齊 |
|---|---|---|---|
| UX5-BONUS-DEV | `dfcfe92c` | [ux5-bonus-policy-basis.md](../../diagnostics/ux5-bonus-policy-basis.md)、`.py`、`.mjs`：從正式工作台重現政策基礎漂移與晚到回應覆寫 | 屬於單側試算漂移診斷；未驗政策核定／退回、正式 run 與發放鏈 |
| UX5-BONUS-DEV-2 | `5231007c` | [test_ux5_policy_comparison.py](../commissions/test_ux5_policy_comparison.py)、[ux5-policy-comparison.md](../commissions/ux5-policy-comparison.md)：S15.5 雙政策共用快照、防漂移、混幣／空集／重列 409、逾時 503 恢復 | 未驗 HTTP 層政策核決 SoD、退回補正、未來／追溯生效日保護 |
| UX5-BONUS-DEV-3 | `99e319ce` | [test_ux5_bonus_refund_chain.py](../../diagnostics/test_ux5_bonus_refund_chain.py)、[ux5-bonus-refund-chain.md](../../diagnostics/ux5-bonus-refund-chain.md)：兩次部分退款（unpaid／paid）、M14 timeout／failed、原獎金累計追調、重播去重 | 未驗 `original_payout_batch_id` 缺口、未驗發放未知與部分拒付重編 |
| UX5-BONUS-DEV-4 | `7fa6fd08` | [ux5-payout-batch-binding.md](../../diagnostics/ux5-payout-batch-binding.md)：PayoutPanel 查詢競態與核定原件綁定診斷 | 純前端元件診斷，非後端 HTTP 狀態機 |
| UX5-BONUS-DEV-5 | `1e18ee78` | [ux5-payout-batch-host-patch.md](../../diagnostics/ux5-payout-batch-host-patch.md)：PayoutPanel 隔離修復補丁（30 例） | 補丁尚未接回正式原檔；非後端 HTTP |
| UX5-BONUS-DEV-6 | `62d4b0df` | [ux5-commission-persistence.md](../../diagnostics/ux5-commission-persistence.md)、[test_ux5_commission_persistence.py](../../diagnostics/test_ux5_commission_persistence.py)：PG16 資料契約與約束實測（10 例） | DB 層提案約束，未接 `CommissionService` |
| `tests/modules/commissions/` | `origin/dev` | `test_uat.py`（M12-001 至 M12-012：未核率阻擋、自助零業務、年係數、30/70、兩衰減模式、退款追回原受領人、超額標記、重送去重、守恆、SoD／回執、已付轉人工）；`test_contract_worker_http.py`（路由、ETag／428／412、事件 schema、OpenAPI、F2/F4/F6 回歸）；`test_security_automation.py`（跨租戶、RBAC、allowed_actions、業務列隔離、explainer） | 直接呼叫 Service／Controller 與 FakePort；缺組裝後 FastAPI HTTP＋M10／M11／M14 跨模組行為與 UC-15-D／G 完整八案對照 |
| `qa/test_ux_v4_finance.py` | `origin/dev` | UC-15 應收／銀行／月結對帳、UC-16 已賺部分退款一次追回原獎金、全額未賺退款不衝獎金 | 未覆蓋 UC-15-D E01 爭議列隔離、E02 unknown 發放、E03 部分失敗重編、UC-15-G 政策退回與生效範圍 |

## 八案對照表

測試函式名稱均位於 `tests/modules/bonus/test_ux5_bonus_subflow_behavior.py`，下表省略前綴 `test_`。「已符合」僅指已實跑通過的斷言；「需修改／缺」均為 strict xfail，不算通過。

| 案例 | 既有測試引用 | 本卡新增測試（省略 `test_`） | 已符合 | 缺口（需修改／缺） | 未驗項與相依 |
|---|---|---|---|---|---|
| `UX5-UC-15-D-N01` | `test_uat.py`: M12-002、005、010、011；`qa/test_ux_v4_finance.py`: `test_uc15_original_receivable_bank_fees_and_close` | `uc15_d_n01_full_http_settlement_chain_excludes_claim_only_enforces_sod_and_hides_from_customer`、`uc15_d_n01_gap_g5_no_quality_hold_condition_gate_on_preview_or_run` | 未付款／僅指派維護人不產生認列與業務獎金；試算不落地；正式 run 冪等重送；製單人自核 403、越權 403、客戶端 403、過期版本 412；異人核准產生稽核與 outbox 並完成批次出款回執 | G5（缺） | S15.4 畫面與真實薪資出款待 `UX5-BONUS`；品質門檻正式定義待公司核定 |
| `UX5-UC-15-D-E01` | 無直接涵蓋歸屬爭議列阻擋與單列重算的測試 | `uc15_d_e01_undisputed_row_settles_independently_while_disputed_conversion_gets_zero_sales_award`、`uc15_d_e01_gap_g6_disputed_attribution_row_is_not_blocked_from_run_approval`、`uc15_d_e01_gap_g7_resolving_disputed_conversion_does_not_recalculate_only_disputed_row` | M10 爭議中案件在試算時業務獎金為 0；指定 `recognition_ids` 可獨立結算無爭議列 | G6（缺）、G7（缺） | **未驗（須等 `UX5-ATTRIBUTION`）**：S12.2 正式歸屬裁定版本契約、爭議列退回與裁定後單列重算觸發 |
| `UX5-UC-15-D-E02` | `test_uat.py`: M12-007、009、011、012；`test_ux5_bonus_refund_chain.py`: `test_two_partial_refunds[paid]` | `uc15_d_e02_unknown_payout_keeps_unpaid_payable_blocks_second_payout_and_settles_on_receipt`、`uc15_d_e02_late_refund_after_paid_batch_creates_linked_adjustment_once_and_preserves_batch`、`uc15_d_e02_gap_g1_unknown_payout_has_no_explicit_unknown_state_or_original_lookup_command`、`uc15_d_e02_gap_g2_adjustment_and_refund_trace_omit_original_payout_batch_reference` | 未取得回執前仍為 `approved` 未付應付且阻擋第二次建立批次（409）；`GET` 查原筆唯讀；遲到回執轉 `acknowledged` 且重複 `event_id` 去重；已付後遲到退款建立 `manual_review` 調整，同鍵與異鍵重送均只沖回一次，原批次與金額不變 | G1（缺）、G2（缺） | 真實銀行／薪資系統查詢回執待外部 readiness |
| `UX5-UC-15-D-E03` | `test_uat.py`: M12-001；`test_contract_worker_http.py`: `test_acknowledge_rejects_cross_batch_entries_and_overlapping_id_sets` | `uc15_d_e03_missing_policy_rate_or_decay_mode_only_previews_and_full_payout_rejection_rebatches`、`uc15_d_e03_gap_g3_partial_payout_rejection_marks_rejected_entry_as_exported`、`uc15_d_e03_gap_g4_partial_payout_rejection_blocks_rebatching_failed_entry_without_repaying_accepted` | 缺 `base_pool_rate` 或 `allocation_interpretation="unresolved"` 僅可試算、正式 run 回 422 `policy_not_approved`；整批拒付轉 `failed`、列仍為 `approved`，可重編第二批完成出款 | G3（需修改）、G4（需修改） | S15.4 失敗列修正受領方式流程待 `UX5-BONUS` |
| `UX5-UC-15-G-N01` | `test_uat.py`: M12-003、004、005、006、010；`test_ux5_policy_comparison.py`: `test_shared_snapshot_and_replay` | `uc15_g_n01_ab_comparison_policy_maker_checker_approval_and_live_run_snapshot`、`uc15_g_n01_gap_g8_policy_approval_allows_unresolved_age_anchor_and_year3_rule` | 雙政策並排 A/B 共用不可變快照且不落地；建檔重送冪等；自核 403、越權 403、過期版本 412、雜湊不符 409；異人核准綁定 `policy_sha256`；拒絕轉 `retired` 不可用於正式 run | G8（需修改） | S15.5 畫面、核決附件格式驗證與正式獎金參數待公司核定 |
| `UX5-UC-15-G-E01` | `test_uat.py`: M12-001；`test_ux5_policy_comparison.py`: `test_pending_rate_and_new_policy` | `uc15_g_e01_unresolved_rate_or_decay_mode_blocks_formal_run_while_preserving_ab_comparison`、`uc15_g_e01_gap_g9_policy_return_for_revision_not_supported` | 缺 rate 與缺模式兩份草案可並排比較並標示 `unapproved_assumptions`；缺模式核准回 409、正式 run 回 422；核定完整版後解鎖正式 run 且原比較結果可重放 | G9（缺） | 政策草稿退回補正後歷次試算保留 UI 待 `UX5-BONUS` |
| `UX5-UC-15-G-E02` | `qa/test_ux_v4_finance.py`: `test_uc16_earned_refund_reaches_original_commission_once`、`test_uc16_full_unearned_refund_removes_payment_condition` | `uc15_g_e02_gap_g10_same_recognition_can_be_settled_twice_across_runs` | （既有引用）已賺退款只沖回一次；全額未賺預收退款不產生獎金追調 | G10（需修改） | **未驗（須等 `UX5-LEDGER`）**：升級收入雙算防護、來源分錄與計獎基礎 E 的差異偵測 |
| `UX5-UC-15-G-E03` | `test_ux5_bonus_refund_chain.py`: 驗證原政策版本快照不變 | `uc15_g_e03_new_policy_version_preserves_old_run_policy_snapshot_and_paid_amounts`、`uc15_g_e03_gap_g11_new_policy_effective_from_not_enforced_against_run_period`、`uc15_g_e03_gap_g12_retroactive_policy_approval_overlapping_settled_period_is_not_guarded` | 新政策 v2（`15%` 試算值、`whole_pool_decay`）不改寫舊 Policy v1、Run 1、明細與已付批次；v1 遲到退款仍按 v1（`10%`：`-15`/`-35`）計算 | G11（需修改）、G12（缺） | 追溯核決差額與員工異議程序待公司制度核定 |

## 驗收條件負向與一致性核對

| 驗收要求 | 測試位置 | 實測結果 |
|---|---|---|
| 越權遭拒 | `uc15_d_n01_...`、`uc15_d_e02_unknown_payout_...`、`uc15_g_n01_...` | `sales` 核准 run 403、`finance-operator` 核准批次／政策 403、`member-a` 讀 `/commissions/entries` 與 `/commissions/runs/{id}` 403 `PRINCIPAL_NOT_ALLOWED` |
| 製單人自核遭拒 | `uc15_d_n01_...`、`uc15_d_e02_unknown_payout_...`、`uc15_g_n01_...` | 透過 `DualRoleSyntheticAuthenticator` 模擬同 `actor_id` 雙角色：run／批次 403 `segregation_conflict`；政策 403 `maker_checker_violation` |
| 過期版本遭拒 | `uc15_d_n01_...`、`uc15_d_e02_unknown_payout_...`、`uc15_g_n01_...` | `If-Match: "99"` 全部回 412 `stale_version` 且回報 `current_version: 1` |
| 同一命令重送不重複建檔 | `uc15_d_n01_...`、`uc15_d_e02_unknown_payout_...`、`uc15_d_e02_late_refund_...`、`uc15_g_n01_...`、`uc15_g_e01_...` | `Idempotency-Replayed: true`，run／job／policy／batch／adjustment 筆數零增加；調整與回執另測「不同 `Idempotency-Key` 但同業務去重鍵／`event_id`」仍只留一筆 |
| 終態、版本與稽核紀錄 | `uc15_d_n01_...`、`uc15_d_e02_unknown_payout_...`、`uc15_d_e02_late_refund_...`、`uc15_g_n01_...` | 核對 `version` 遞增、`audit_events` 的 `action`/`aggregate_id`/`aggregate_version`/`result` 與 `outbox` 事件種類 |
| 不直接改寫儲存狀態 | 全檔 `BonusPlatform` | 全部寫入皆經 `TestClient` 呼叫 `/api/v1/...` 或 `world.tick()`；`m12_snapshot()`／`m14_snapshot()` 僅唯讀 |

## 產品缺口清單（G1–G12）

單項重現命令：

```bash
PY="${VENV_PY:-.venv/bin/python}"
PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider --runxfail --tb=line \
  tests/modules/bonus/test_ux5_bonus_subflow_behavior.py -k <測試名稱>
```

| 編號 | 案例 | 測試識別碼（省略 `test_`） | 分類 | 實際輸出（`--runxfail`） | 程式位置 | 建議修正範圍 |
|---|---|---|---|---|---|---|
| G1 | D-E02 | `uc15_d_e02_gap_g1_unknown_payout_has_no_explicit_unknown_state_or_original_lookup_command` | 缺 | `SpecGap: ack(status='unknown')=422 (status is not supported); has_lookup_route=False` | [service.py](../../../apps/api/src/modules/commissions/service.py) L701、[http.py](../../../apps/api/src/modules/commissions/http.py) L168-182 | 新增 `unknown`／`reconciliation_required` 狀態與查原發放結果查詢端點（需同步共用契約） |
| G2 | D-E02 | `uc15_d_e02_gap_g2_adjustment_and_refund_trace_omit_original_payout_batch_reference` | 缺 | `SpecGap: trace_item_keys=['adjustment', 'original_entry_id', 'original_recipient_id', 'original_run_id', 'proposed_adjustment', 'recognition_id', 'refund_earned_reversal']; adjustment_keys=[...]` | [domain.py](../../../apps/api/src/modules/commissions/domain.py) L392-407、[service.py](../../../apps/api/src/modules/commissions/service.py) L480-489 | 於 `get_refund_commission_trace` 與 `CommissionAdjustment` 補帶 `original_payout_batch_id`（需同步 OpenAPI） |
| G3 | D-E03 | `uc15_d_e03_gap_g3_partial_payout_rejection_marks_rejected_entry_as_exported` | 需修改 | `SpecGap: rejected_entry_state='exported' despite accepted=False` | [service.py](../../../apps/api/src/modules/commissions/service.py) L760、L1200-1205 | `_entry_state` 應依該列 `PayoutLine.accepted` 判定，不可僅看整批 `batch.status in {"exported", "paid"}` |
| G4 | D-E03 | `uc15_d_e03_gap_g4_partial_payout_rejection_blocks_rebatching_failed_entry_without_repaying_accepted` | 需修改 | `SpecGap: status=409, code=entry_already_batched` | [service.py](../../../apps/api/src/modules/commissions/service.py) L617-622、L846-859 | 允許僅重新組裝 `accepted is False` 的失敗列至新批次，同時阻擋重複納入 `accepted is True` 或未知列 |
| G5 | D-N01 | `uc15_d_n01_gap_g5_no_quality_hold_condition_gate_on_preview_or_run` | 缺 | `SpecGap: line_keys=[...]; run_keys=[...]; entry_keys=[...]`（均無 quality／hold 欄位） | [calculation.py](../../../apps/api/src/modules/commissions/calculation.py) L131-150、[domain.py](../../../apps/api/src/modules/commissions/domain.py) L306-328、L353-369 | 待品質門檻核定後，於計算與核准契約補上品質保留欄位與阻擋閘門 |
| G6 | D-E01 | `uc15_d_e01_gap_g6_disputed_attribution_row_is_not_blocked_from_run_approval` | 缺 | `SpecGap: exception_count=0, approval_status=200 (approved)` | [synthetic_projections.py](../../../apps/api/src/longhao_platform/synthetic_projections.py) L503-508、[ports.py](../../../apps/api/src/modules/commissions/ports.py) L99-105、[service.py](../../../apps/api/src/modules/commissions/service.py) L402-434、L1157-1160 | 需與 `UX5-ATTRIBUTION` 協調投影 `disputed` 歸屬狀態，並在 run 核准時標記例外並阻擋爭議列 |
| G7 | D-E01 | `uc15_d_e01_gap_g7_resolving_disputed_conversion_does_not_recalculate_only_disputed_row` | 缺 | `SpecGap: salesperson_id=None, sales_award='0' after crm.conversion_decided=approved` | [synthetic_projections.py](../../../apps/api/src/longhao_platform/synthetic_projections.py) L515-540、[consumer.py](../../../workers/tasks/commissions/consumer.py) L161-162 | 消費 `crm.conversion_decided` 時同步更新 `SalesConversionPort` 投影，並提供僅重算該裁定列而不影響無爭議列的機制 |
| G8 | G-N01 | `uc15_g_n01_gap_g8_policy_approval_allows_unresolved_age_anchor_and_year3_rule` | 需修改 | `SpecGap: status=200, state='approved', unresolved_parameters=['age_anchor', 'year3_assisted_marketing_rule']` | [service.py](../../../apps/api/src/modules/commissions/service.py) L228-238 | 收斂核准閘門，確保 `unresolved_parameters()` 非空時不可核定為 `approved`（對齊 S15.5「任一必定參數未核定仍只能試算」） |
| G9 | G-E01 | `uc15_g_e01_gap_g9_policy_return_for_revision_not_supported` | 缺 | `SpecGap: status=422, detail='decision is not supported'` | [service.py](../../../apps/api/src/modules/commissions/service.py) L199、L225-227、[http.py](../../../apps/api/src/modules/commissions/http.py) L168-182 | 支援 `request_changes` 退回補正狀態並補上 `GET /commissions/policies/{policy_id}` 查詢（需同步 OpenAPI） |
| G10 | G-E02 | `uc15_g_e02_gap_g10_same_recognition_can_be_settled_twice_across_runs` | 需修改 | `SpecGap: run2_status=202, entries_for_same_recognition=6 (expected 3)` | [service.py](../../../apps/api/src/modules/commissions/service.py) L297-322、L786-811 | 建立或計算正式 run 時阻擋重複納入已在有效／已核准 run 結算過的 `recognition_id` |
| G11 | G-E03 | `uc15_g_e03_gap_g11_new_policy_effective_from_not_enforced_against_run_period` | 需修改 | `SpecGap: status=202 accepted future policy effective_from=2027-01-01T00:00:00Z for period=2026-12-01..2027-01-01` | [service.py](../../../apps/api/src/modules/commissions/service.py) L291-296 | `create_commission_run` 檢核政策 `effective_from`／`effective_until` 涵蓋該結算期間與截止點 |
| G12 | G-E03 | `uc15_g_e03_gap_g12_retroactive_policy_approval_overlapping_settled_period_is_not_guarded` | 缺 | `SpecGap: status=200, state='approved', effective_from='2025-01-01T00:00:00.000000Z'` | [service.py](../../../apps/api/src/modules/commissions/service.py) L214-238 | 核准政策時檢核是否回溯覆蓋已核准／已發放期間；無明確追溯授權時阻擋並輸出既有批次成本差異 |

## 實跑紀錄與 CI 相容性

Python 3.12.3、pytest 9.2.0。以下各命令皆於前景分段執行（`PY="${VENV_PY:-.venv/bin/python}"`）。

| 命令 | 退出碼 | 實測結果 |
|---|---|---|
| `PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider -rs tests/modules/bonus/test_ux5_bonus_subflow_behavior.py`（分段 `-k` 執行） | 0 | 分段實測合計 8 passed, 12 xfailed, 0 skipped（Stage 1 3p/4x、Stage 2 2p/3x、Stage 3 3p/5x；Stage 2 N01 修正後重跑 1p） |
| `"$PY" -m pytest -q -p no:cacheprovider -rs tests/modules/bonus`（無 `PYTHONPATH`，比照 CI） | 0 | 8 passed, 12 xfailed, 0 skipped（122.97s） |
| `PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider --runxfail --tb=line tests/modules/bonus/test_ux5_bonus_subflow_behavior.py -k "_gap_"` | 1 | 12 failed（全部停在 `SpecGap`，128.83s） |
| `PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage` | 0 | 1 passed, 45 deselected（6.66s；未將本卡檔案誤判為未登錄 PG 測試） |
| `PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider tests/modules/commissions` | 0 | 36 passed, 0 skipped（10.70s，於 `8931bb39` 重跑） |
| `PYTHONPATH=.:apps/api/src "$PY" -m pytest -q -p no:cacheprovider qa/test_ux_v4_finance.py` | 0 | 6 passed, 0 skipped（47.82s，於 `8931bb39` 重跑） |
| `"$PY" scripts/validate_docs.py` | 0 | PASS documentation（14 parallel modules, 240 API operations traced, 224 acceptance cases, 182 trace rows） |
| `"$PY" scripts/check_public_repository.py` | 0 | PASS targeted public-repository checks（2293 files） |
| `git diff --check origin/dev...HEAD` | 0 | 無空白／格式錯誤 |

> TestClient 有既有 `StarletteDeprecationWarning` 與 `opentelemetry._logs` `DeprecationWarning`（均非本卡造成）。
> 本檔不直接連 PostgreSQL，亦不含任何 PG 觸發字樣，可安全納入 CI `for suite in tests/modules/*/; do` 迴圈。

## 接回母卡說明

- **接回目標**：[UX5-BONUS](../../../project/ux-v5-workpackets/UX5-BONUS.md)。合併後可將 G1–G12 缺口表接回母卡工作單元：G5/G6/G7 接回 W02/W03、G1/G2/G3/G4/G10 接回 W04、G8/G9/G11/G12 接回 W05。
- **保留相依與正式驗收**：本卡不關閉 `UX5-BONUS`，亦不代行外部出款、真實 PSP／薪資整合、PG 持久化接線或瀏覽器畫面驗收。
