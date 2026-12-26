# UX4-UAT 剩餘 89 項產品操作收證與 390 項全矩陣核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的 `C`/`M`、原簽核紀錄及兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）全部保留為 `pending`，本卡不改產品碼、不改既有 DEV-6/7/8 工具或歷史原件、不冒充 `UX4-UAT-Edge/2`。

## 固定版本與基準

| 項目 | 值 |
| --- | --- |
| 開發基準（`origin/dev`） | `cee8d164daae97ce22281425637b6d55ffc498a4` |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `operations-receipt.json` 與 `operations.json` |
| 收據格式 | `UX4-UAT-Remaining-Windows/1`（閉集合欄位，強制同輪 `run_id`、`origin`、`records_sha256`、`edge`、`matrix_sha256`、62 筆合法合成角色、89 項 `ITEM_CONTRACTS` 與唯一截圖） |
| 草稿來源 | 已整合 `UX4-UAT.patch`（`8d5a4cbf806ff07da175e4aaf85637b8be7c1632`）的 KPI 驗證與操作邏輯至本統一入口，**不另留重複 KPI 工作流或執行路徑** |
| Workflow 安全 | `permissions: contents: read`、限同庫 PR、全部 actions 固定完整 40 碼 SHA、不使用 secrets |

## 執行紀錄（Commit A 正式收證與 Commit B README-only 紀錄）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（`c9662dbcce65aa3f31cdd781d85fac3b1bab38bc`）**：於 GitHub 代管 `windows-latest`（有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`、Windows `10.0.26100`、Python `3.12.10`、Node `v24.24.0`）完整實跑剩餘 89 項產品操作（`remaining-all`）。結果 **`passed: 73`、`failed: 0`、`not_run: 16`**，驗證 **`250`** 張 PNG，`stage: closed`，`collect` 退出碼 **`0`**；`browser_pass: false`、`acceptance: "pending"`（16 項 `not_run` 為合成資料或無回跳連結／入口缺件，依規不得冒充通過）。
> - **Commit B（本雙批次 README-only 紀錄提交）**：僅修改 `tools/ux4-uat-remaining-windows/README.md` 與 `tools/ux4-uat-prototype-windows/README.md`，記錄同一 Commit A（`c9662dbcce65aa3f31cdd781d85fac3b1bab38bc`）兩支工作流之 SHA、run、attempt、收據摘要、89/231 逐項結果、§0.7 退修逐項核對與 390 項全矩陣對帳。**略過重複收證不算通過。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `c9662dbcce65aa3f31cdd781d85fac3b1bab38bc` |
| Run／attempt | [52001664793](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001664793)／1（`2026-12-26T20:19:05.773824+00:00` → `2026-12-26T20:21:36.802028+00:00`，job `3m15s`） |
| `run_id` | `f5ea4ed9-e931-48b0-aa55-d3f9084759f9` |
| 主控台 Operations Receipt SHA-256 | `11c73ca1825cef5041a89fa26e31eb96f06058b47ea583d5465ac8fb54fc886d` |
| `records.json` SHA-256 | `4af8c9fb854ee7b89fa0fa69b7302cde1735bca96bcaa24662ef387b3e7022f6` |
| `matrix_sha256`／`coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| `operations.json` SHA-256 | `4f385bca84ed0e67385683c8e4c395de04f6e5d1e4313f8b45a2bf15350f23b6` |
| 產物 | `ux4-uat-remaining-windows-52001664793-1`（ID `17933596848`，大小 `18088413` bytes，ZIP SHA-256 `84c86431c356733ba62e749e00803829fa7f64c270cc8b55a54bb2f1c0ae8f5b`，`250` 張 PNG） |
| 89 項結果統計 | **`passed: 73`、`failed: 0`、`not_run: 16`** |
| 離線嚴格核驗 | `--verify` 退出 **`0`**；`images_verified: 250`、`integrity_only: false`、`browser_pass: false`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `0`（無失敗項） |

### 既有 `M=7253c900` 歷史結果保留（不得覆寫或回填）

- `UX4-UAT-DEV-7`（`UC-01`–`UC-07`，35 項，Run [`51960658094`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658094)／1，產物 `ux4-uat-operations-windows-51960658094-1` ID `17916857906`，`4739867` bytes，ZIP SHA-256 `9b9e23f82415ebb9bc8e07fff3ba43a29236f91fe1e7aee6dfb37d753bfeb240`，收據 `28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551`，`runner_sha: b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a`）：`passed: 25`、`failed: 4`、`not_run: 6`
- `UX4-UAT-DEV-8`（`UC-08`–`UC-14`，35 項，Run [`51960658096`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658096)／1，產物 `ux4-uat-operations-uc08-14-windows-51960658096-1` ID `17917620979`，`5067870` bytes，ZIP SHA-256 `6e21f0db922987094f4b4679ad7b04623088921df3f18c4a98a9974820d03d93`，收據 `f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065`，`runner_sha: b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a`）：`passed: 31`、`failed: 1`、`not_run: 3`
- 五項已知產品失敗（核驗器與 390 項對帳器皆強制保留為 `failed`，拒絕標記為 `passed` 或改為 `not_run`）：
  - `UC-01.return`
  - `UC-02.return`
  - `UC-06.entry`
  - `UC-06.recovered`
  - `UC-08.recovered`

## §0.7 Codex2 首輪審查退修逐項核對（舊版 `8475ad43` 重現 → 新版 `c9662dbc` 補修與驗證）

| # | Codex2 首輪發現 | 舊版 `8475ad43` 重現 | 補修與程式碼證據 | 新版 `c9662dbc` 驗證結果 |
| --- | --- | --- | --- | --- |
| 1 | `prototype.mjs` 兩分支皆只呼叫 `makeNotRunItem`，且 `run_prototype.py` 未依圖譜拒錯 `action`/`node`/`frame`/版本 | 注入 `action="fake"`, `node_id="bogus"`, `observed_source_frame="wrong"`, `observed_destination_frame="wrong"`, `prototype_version="drift"`，舊版實得 `{'passed': 11, 'browser_pass': True}` | `prototype.mjs` 補原生 loopback WebSocket CDP 客戶端、既有授權分頁 `GSwi3e3SsSYtPKmw8ISYVe` 檢查、登入/CAPTCHA/付費閘門、`prototype_version` 與逐 ID 熱區點擊及 1440×900 截圖；`run_prototype.py` 補精確圖譜 `uc`/`action`/`node_id` 正則與來源目的畫面及 DOM 斷言驗證 | `tools/ux4-uat-prototype-windows/test_receipt.py` 8/8 OK（含 `MockCdpServer` 可用／錯目的地／錯頁／未授權與 9 項負例）；hosted run `52001664828` `231 not_run`、`browser_pass: false` |
| 2 | `operations.mjs` 五鏈／`X8`/`X9`/`X10` 深度不足、`ctx.interact` 空操作、`version: 1`/`seeded` 硬編碼、`X1`/`X3`/`X7`/`UC-20.return`/`UC-20.recovered` 無條件 `setNotRun` | 靜態與 hosted run `51996997183` 曝露 `flow-model`/`flow-standard`/`flow-sales`/`receipts`/`UC-18`/`X10`/`flow-private` 缺陷、硬編碼版號、`UC-20` 閉合 `<details>` 誤跳與 `UC-21.recovered` 條件略過 | 修正 `EXECUTION_ORDER`（`UC-21.recovered < UC-16.normal`；`flow-private < X2`）；升級五鏈與 `X1`/`X3`/`X7`/`X8`/`X9`/`X10` 為條件略過；補齊 `/customers/:id/360` 與 `/publications/:id` 實際路由；移除所有硬編碼 `version: 1`/`seeded` 改用 `ctx.observedVersion(...)`；`UC-19.exception` 補 `hr-operator`、`UC-19.recovered` 補 `compliance-supervisor` 核准＋`hr-supervisor` 複查；`UC-20.return`/`recovered` 修正 CSS `locator("button")` 選取閉合 `<details>` | `node --test` 11/11 pass；hosted run `52001664793` `stage: closed`、`73 passed, 0 failed, 16 not_run`（`UC-20.return`/`recovered`、`UC-21.recovered`、`UC-19.recovered`、`flow-*`、`X10`、`receipts` 均實測通過，零契約錯誤） |
| 3 | `run_operations.py` 與 `operations.mjs` 僅擋意外 4xx，未拒 5xx／錯角色／純 API／假 `matrix_sha256` | 以 `mutator` 改唯一 GET 為 `500`、`roles_used=["wrong-role"]`、`check="http_status"`、`matrix_sha256="c"*64`，舊版實得 `{'passed': 89, 'browser_pass': True}` | `findUnexpectedHttpErrors` 與 `run_operations.py` 無條件拒 5xx；強制 `matrix_sha256 == COVERAGE_SHA256`、62 筆 `VALID_SYNTHETIC_ROLES`、89 項 `ITEM_CONTRACTS`（`frame`/`role`/`start_ref`/`required_roles`/必需 HTTP 方法路徑狀態 `if_match` 與 `expected`）、`kind="dom"` 可見斷言與禁用 `seeded` 佔位值 | `tools/ux4-uat-remaining-windows/test_receipt.py` 9/9 OK（含 Finding 3 重現拒收與分項負例）；hosted run `52001664793` 嚴格 `--verify` 退出 `0` |
| 4 | `reconcile_matrix` 未驗原件或 scope，裸 JSON 塞滿 390 ID 並改 5 已知失敗為 `not_run` 可通過 | 單一裸 `interactions` JSON 塞滿 390 ID 且五項已知失敗改 `not_run`，舊版實得 `{'total': 390, 'passed': 385, 'failed': 0, 'not_run': 5, 'missing': 0}` | 重寫 `reconcile_matrix` 強制 `--batch <DIR>=<64-hex-sha256>`，拒收裸 JSON；逐批派送真實核驗器（含 DEV-7/8 歷史格式）；拒收混輪／重複 `run_id`／重複 `(schema, scope)`／錯版摘要，並強制保留 5 項 `KNOWN_PRODUCT_FAILURES_AT_M` 為 `failed` | `test_reconcile_matrix_strict_bundles_and_rejects_bare_or_forged` 通過；真實四批 390 項對帳退出 `0`（`129 passed, 5 failed, 256 not_run, 0 missing`） |
| 5 | README 缺少 repo 檢查實際命令結果、VM 限制、可重現四批對帳指令與逐 ID 原件索引 | 舊 README 無完整 repo 檢查表、無四批可重現指令、索引未齊 | 本 README 與 `tools/ux4-uat-prototype-windows/README.md` 補齊下方 repo 檢查表、VM 限制、可重現四批對帳指令、89＋231 逐 ID 原件索引與 `UX4-UAT` `pending` 聲明 | 雙 `--check-skip` 對本 Commit B 須回傳 `skip: true` 且 `evidence_sha == c9662dbcce65aa3f31cdd781d85fac3b1bab38bc` |

### `required_acceptance` 對應表

| 驗收條件 | 證據 |
| --- | --- |
| 89 項剩餘產品操作與 231 項原型導覽逐 ID 有正式收證路徑 | `remaining-all` (`52001664793`, 89 項) + `prototype-all` (`52001664828`, 231 項) + CDP 實作與 MockCdpServer 測試 |
| 390 項矩陣逐項對帳且缺項與重複項不得算通過 | 下方 `--reconcile-matrix --require-complete-390`：`total=390, missing=0`；負例拒缺項、重複、裸 JSON |
| 產品 SHA 與工具 SHA 分列且混輪與錯版收據必須拒絕 | `product_sha: 7253c900...`、`tool_sha: 6d0f8743...`、`runner_sha: c9662dbc...`；混輪／錯版負例全數拒收 |
| 通過項目有可見畫面斷言與角色及版本及請求結果及截圖摘要 | 嚴格核驗強制檢查 `kind="dom"`、`roles_used`、`original_ids` 版本、HTTP 契約與 250 張唯一 PNG 雜湊 |
| 產品失敗仍以失敗結束並保存完整原件 | `test_reject_not_run_and_product_failure_integrity_flags` 通過；5 項已知 `M` 失敗保留 `failed` |
| 必要略過與純 API 檢查及完整性驗證不得代替瀏覽器通過 | `browser_pass: false`、`--reject-not-run` 退出 `1`、`integrity_only` 不得作通過 |
| 工作流只讀權限且限同庫並固定 actions SHA 且不使用 secrets | `.github/workflows/ux4-uat-remaining-windows.yml`、`ux4-uat-prototype-windows.yml` 皆符合 |
| 同候選必要 CI 與未參與實作的獨立審查完成 | 待 Commit B push 後由 PR #625 CI 與指定 reviewer `Codex2` 完成；母卡 `UX4-UAT` 兩項驗收維持 `pending` |

## Repo 相關檢查結果與 VM 限制

| 檢查 | 實際指令 | 結果 | 耗時 | 退出碼 |
| --- | --- | --- | --- | --- |
| Remaining 工具離線檢查 | `node --check operations.mjs && node --test test_operations.mjs && python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -v` | `node --test` `11/11` pass；`unittest` `9/9` OK | `< 10s` | `0` |
| Prototype 工具離線檢查 | `node --check prototype.mjs && python3 -B -m py_compile ... && python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -v` | `unittest` `8/8` OK | `5.15s` | `0` |
| Admin 前端 build | `npm run build --prefix apps/admin` | 274 modules，`dist/assets/index-7zG1tFXz.js` | `4.07s` | `0` |
| 目錄計數／UI 註冊／Repo 檢查 | `PYTHONPATH=apps/api/src:. pytest -q qa/test_catalog_counts.py qa/test_ui_registry.py tests/modules/repository_checks/` | `47 passed` | `19.29s` | `0` |
| `pantheon_intake` adapter 套件 | `PYTHONPATH=apps/api/src:. pytest -q tests/modules/pantheon_intake/` | `110 passed, 1 warning`（含 15 例 PG 160002） | `223.18s` | `0` |
| `agora_review` adapter 套件 | `PYTHONPATH=apps/api/src:. pytest -q tests/modules/agora_review/` | `155 passed, 1 warning` | `309.80s` | `0` |
| `legendflow_delivery` adapter 套件 | `PYTHONPATH=apps/api/src:. pytest -q tests/modules/legendflow_delivery/` | `380 passed, 1 warning` | `1216.94s` | `0` |
| UX4/API/RBAC/schema/in-process E2E（20 檔） | `PYTHONPATH=apps/api/src:. pytest -q tests/e2e/ux4_uat/test_bound_receipts.py tests/e2e/ux4_uat/test_decision_receipts.py qa/test_ux_v4_*.py qa/test_platform_runtime.py qa/test_synthetic_identities.py` | `166 passed, 1 warning` | `2498.85s` | `0` |

> **VM 限制**：開發 VM 不啟動產品 dev server、Playwright 或 Docker Compose；有畫面 Windows Microsoft Edge 實測均於 GitHub 代管 `windows-latest`（PR #625）完成。合併跑 `agora_review` 與 `legendflow_delivery` 在單一 `pytest` 指令中會因測試模組／conftest 同名碰撞產生 collection error，因此已依各自獨立目錄分跑並皆以 `exit 0` 通過。

## 可重現的四批 390 項全矩陣對帳指令

```sh
# 1. 下載四批 GitHub Actions 原件並解壓至獨立目錄：
#    DEV-7: run 51960658094 / artifact ux4-uat-operations-windows-51960658094-1 (ID 17916857906)
#    DEV-8: run 51960658096 / artifact ux4-uat-operations-uc08-14-windows-51960658096-1 (ID 17917620979)
#    Remaining: run 52001664793 / artifact ux4-uat-remaining-windows-52001664793-1 (ID 17933596848)
#    Prototype: run 52001664828 / artifact ux4-uat-prototype-windows-52001664828-1 (ID 17931769594)
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix --require-complete-390 \
  --batch <DEV7_EVIDENCE_DIR>=28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551 \
  --batch <DEV8_EVIDENCE_DIR>=f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065 \
  --batch <REMAINING_EVIDENCE_DIR>=11c73ca1825cef5041a89fa26e31eb96f06058b47ea583d5465ac8fb54fc886d \
  --batch <PROTOTYPE_EVIDENCE_DIR>=c46771ec47daa7f9bcefeb97153b493e8c483a06bbc392f364bea49fb0c63b07 \
  --report-json /tmp/ux4-reconcile/reconcile-390.json \
  --report-md /tmp/ux4-reconcile/reconcile-390.md
```

## 390 項全矩陣對帳結果（`--require-complete-390`，退出碼 `0`）

| 類別 | 總數 | passed | failed | not_run | missing |
| --- | ---: | ---: | ---: | ---: | ---: |
| `cross` | 10 | 4 | 0 | 6 | 0 |
| `flows` | 5 | 5 | 0 | 0 | 0 |
| `interactions` | 5 | 5 | 0 | 0 | 0 |
| `kpi` | 13 | 4 | 0 | 9 | 0 |
| `prototype` | 231 | 0 | 0 | 231 | 0 |
| `screens` | 21 | 21 | 0 | 0 | 0 |
| `uc01-uc14` | 70 | 56 | 5 | 9 | 0 |
| `uc15-uc21` | 35 | 34 | 0 | 1 | 0 |
| **合計** | **390** | **129** | **5** | **256** | **0** |

- `operational_acceptance_eligible`: **`false`**
- `visual_review_required`: **`true`**
- `acceptance`: **`pending`**（母卡 `UX4-UAT` 之 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 均維持 `pending`）

## 89 項逐 ID 原件索引（`remaining-all`，run `52001664793`）

| ID | 狀態 | 畫面 | 角色 | before / after 截圖 | 說明／略過原因 |
| --- | --- | --- | --- | --- | --- |
| `KPI-eligible_match_rate` | `not_run` | `F21` | `suitability-reviewer,compliance-reviewer` | `KPI-eligible_match_rate-before.png` / `KPI-eligible_match_rate-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-recommendation_acceptance_rate` | `not_run` | `F21` | `suitability-reviewer,compliance-reviewer` | `KPI-recommendation_acceptance_rate-before.png` / `KPI-recommendation_acceptance_rate-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-signal_processing_time` | `not_run` | `F21` | `research-supervisor,compliance-reviewer` | `KPI-signal_processing_time-before.png` / `KPI-signal_processing_time-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-research_basis_completeness` | `not_run` | `F21` | `research-supervisor,compliance-reviewer` | `KPI-research_basis_completeness-before.png` / `KPI-research_basis_completeness-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-valid_delivery_rate` | `passed` | `F21` | `delivery-operator,compliance-reviewer` | `KPI-valid_delivery_rate-before.png` / `KPI-valid_delivery_rate-after.png` | - |
| `KPI-same_source_upgrade_rate` | `not_run` | `F21` | `sales-supervisor,compliance-reviewer` | `KPI-same_source_upgrade_rate-before.png` / `KPI-same_source_upgrade_rate-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-rule_conversion_rate` | `not_run` | `F21` | `sales-supervisor,compliance-reviewer` | `KPI-rule_conversion_rate-before.png` / `KPI-rule_conversion_rate-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-renewal_rate` | `not_run` | `F21` | `sales-supervisor,compliance-reviewer` | `KPI-renewal_rate-before.png` / `KPI-renewal_rate-after.png` | 當輪無授權來源明細 |
| `KPI-automatic_reconciliation_rate` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `KPI-automatic_reconciliation_rate-before.png` / `KPI-automatic_reconciliation_rate-after.png` | - |
| `KPI-refund_completion_time` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `KPI-refund_completion_time-before.png` / `KPI-refund_completion_time-after.png` | - |
| `KPI-unknown_resolution_time` | `not_run` | `F21` | `finance-operator,compliance-reviewer` | `KPI-unknown_resolution_time-before.png` / `KPI-unknown_resolution_time-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-service_cost_per_customer` | `passed` | `F21` | `service-supervisor,compliance-reviewer` | `KPI-service_cost_per_customer-before.png` / `KPI-service_cost_per_customer-after.png` | - |
| `KPI-audit_evidence_time` | `not_run` | `F21` | `internal-auditor,compliance-reviewer` | `KPI-audit_evidence_time-before.png` / `KPI-audit_evidence_time-after.png` | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `midnight` | `passed` | `F21` | `finance-operator` | `midnight-before.png` / `midnight-after.png` | - |
| `flow-model` | `passed` | `F03` | `suitability-reviewer,member-a,research-supervisor,analyst,service-agent,delivery-operator,cms-operator` | `flow-model-before.png` / `flow-model-after.png` | - |
| `flow-standard` | `passed` | `F13` | `cms-operator,analyst-signer,service-supervisor` | `flow-standard-before.png` / `flow-standard-after.png` | - |
| `flow-sales` | `passed` | `F06` | `sales-supervisor,sales,finance-operator` | `flow-sales-before.png` / `flow-sales-after.png` | - |
| `F01` | `passed` | `F01` | `service-agent` | `F01-before.png` / `F01-after.png` | - |
| `F02` | `passed` | `F02` | `research-supervisor` | `F02-before.png` / `F02-after.png` | - |
| `F03` | `passed` | `F03` | `suitability-reviewer` | `F03-before.png` / `F03-after.png` | - |
| `F04` | `passed` | `F04` | `research-supervisor` | `F04-before.png` / `F04-after.png` | - |
| `F05` | `passed` | `F05` | `analyst` | `F05-before.png` / `F05-after.png` | - |
| `F06` | `passed` | `F06` | `sales` | `F06-before.png` / `F06-after.png` | - |
| `F07` | `passed` | `F07` | `sales-supervisor` | `F07-before.png` / `F07-after.png` | - |
| `F08` | `passed` | `F08` | `finance-operator` | `F08-before.png` / `F08-after.png` | - |
| `F09` | `passed` | `F09` | `sales,member-a` | `F09-before.png` / `F09-after.png` | - |
| `F10` | `passed` | `F10` | `member-a` | `F10-before.png` / `F10-after.png` | - |
| `F11` | `passed` | `F11` | `delivery-operator` | `F11-before.png` / `F11-after.png` | - |
| `F12` | `passed` | `F12` | `member-portfolio-advisor` | `F12-before.png` / `F12-after.png` | - |
| `F13` | `passed` | `F13` | `cms-operator` | `F13-before.png` / `F13-after.png` | - |
| `F14` | `passed` | `F14` | `service-agent` | `F14-before.png` / `F14-after.png` | - |
| `F21` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `F21-before.png` / `F21-after.png` | - |
| `X1` | `not_run` | `F04` | `delivery-operator` | `X1-before.png` / `X1-after.png` | manual_workbench 合成環境 model.publication 僅預置 1 位有效模型訂戶，無法於同版驗證多名訂戶逐戶回執（另跑 A） |
| `X3` | `not_run` | `F03` | `suitability-reviewer` | `X3-before.png` / `X3-after.png` | 當前合成會員甲狀態仍符合資格，缺乏當前 no_match / suitability_denied 會員以驗證全拒禁止申辦（另跑 matching） |
| `X4` | `passed` | `F10` | `member-a,contract-operator` | `X4-before.png` / `X4-after.png` | - |
| `X5` | `passed` | `F05` | `analyst,delivery-operator` | `X5-before.png` / `X5-after.png` | - |
| `X7` | `not_run` | `F11` | `delivery-operator` | `X7-before.png` / `X7-after.png` | 本輪 model.publication 僅 1 戶且管理端無同版發布後撤除單戶權益之操作入口（另跑 delivery） |
| `forms` | `passed` | `F03` | `suitability-reviewer,finance-operator` | `forms-before.png` / `forms-after.png` | - |
| `handoff` | `passed` | `F14` | `finance-operator,finance-checker,service-supervisor` | `handoff-before.png` / `handoff-after.png` | - |
| `receipts` | `passed` | `F05` | `analyst,service-agent,delivery-operator,internal-auditor` | `receipts-before.png` / `receipts-after.png` | - |
| `keyboard` | `passed` | `F01` | `service-agent,delivery-operator` | `keyboard-before.png` / `keyboard-after.png` | - |
| `UC-15.entry` | `passed` | `F08` | `finance-operator,contract-operator` | `UC-15.entry-before.png` / `UC-15.entry-after.png` | - |
| `UC-15.normal` | `passed` | `F08` | `finance-operator` | `UC-15.normal-before.png` / `UC-15.normal-after.png` | - |
| `UC-15.exception` | `passed` | `F08` | `finance-operator` | `UC-15.exception-before.png` / `UC-15.exception-after.png` | - |
| `UC-15.return` | `not_run` | `F08` | `finance-checker` | `UC-15.return-before.png` / `UC-15.return-after.png` | 差異項目目前未開放退回覆核表單（另驗 finance） |
| `UC-15.recovered` | `passed` | `F21` | `finance-operator` | `UC-15.recovered-before.png` / `UC-15.recovered-after.png` | - |
| `UC-21.entry` | `passed` | `F01` | `delivery-operator` | `UC-21.entry-before.png` / `UC-21.entry-after.png` | - |
| `UC-21.normal` | `passed` | `F20` | `delivery-operator` | `UC-21.normal-before.png` / `UC-21.normal-after.png` | - |
| `UC-21.exception` | `passed` | `F20` | `delivery-operator` | `UC-21.exception-before.png` / `UC-21.exception-after.png` | - |
| `F20` | `passed` | `F20` | `delivery-operator,member-a` | `F20-before.png` / `F20-after.png` | - |
| `UC-21.recovered` | `passed` | `F20` | `delivery-operator` | `UC-21.recovered-before.png` / `UC-21.recovered-after.png` | - |
| `UC-16.entry` | `passed` | `F15` | `finance-operator` | `UC-16.entry-before.png` / `UC-16.entry-after.png` | - |
| `UC-16.normal` | `passed` | `F15` | `finance-operator,finance-checker` | `UC-16.normal-before.png` / `UC-16.normal-after.png` | - |
| `UC-16.exception` | `passed` | `F15` | `refund-service,finance-operator` | `UC-16.exception-before.png` / `UC-16.exception-after.png` | - |
| `UC-16.return` | `passed` | `F15` | `finance-operator,finance-checker` | `UC-16.return-before.png` / `UC-16.return-after.png` | - |
| `UC-21.return` | `passed` | `F20` | `finance-checker` | `UC-21.return-before.png` / `UC-21.return-after.png` | - |
| `UC-16.recovered` | `passed` | `F15` | `finance-operator` | `UC-16.recovered-before.png` / `UC-16.recovered-after.png` | - |
| `F15` | `passed` | `F15` | `finance-operator` | `F15-before.png` / `F15-after.png` | - |
| `X8` | `not_run` | `F15` | `finance-operator` | `X8-before.png` / `X8-after.png` | 已完成 pending 同鍵查原、禁重送與原案單一分錄核對；惟管理端無重放 PSP 退款回調入口（同鍵回調重放另驗 qa/test_ux_v4_finance.py） |
| `UC-18.entry` | `passed` | `F17` | `compliance-reviewer` | `UC-18.entry-before.png` / `UC-18.entry-after.png` | - |
| `UC-18.return` | `passed` | `F17` | `compliance-reviewer,marketing` | `UC-18.return-before.png` / `UC-18.return-after.png` | - |
| `UC-18.normal` | `passed` | `F17` | `compliance-reviewer,marketing` | `UC-18.normal-before.png` / `UC-18.normal-after.png` | - |
| `UC-18.exception` | `passed` | `F17` | `marketing` | `UC-18.exception-before.png` / `UC-18.exception-after.png` | - |
| `UC-18.recovered` | `passed` | `F17` | `compliance-reviewer` | `UC-18.recovered-before.png` / `UC-18.recovered-after.png` | - |
| `F17` | `passed` | `F17` | `compliance-reviewer` | `F17-before.png` / `F17-after.png` | - |
| `UC-20.entry` | `passed` | `F18` | `internal-auditor` | `UC-20.entry-before.png` / `UC-20.entry-after.png` | - |
| `UC-20.normal` | `passed` | `F18` | `internal-auditor` | `UC-20.normal-before.png` / `UC-20.normal-after.png` | - |
| `UC-20.exception` | `passed` | `F18` | `audit-finance-owner` | `UC-20.exception-before.png` / `UC-20.exception-after.png` | - |
| `UC-20.return` | `passed` | `F18` | `audit-reviewer` | `UC-20.return-before.png` / `UC-20.return-after.png` | - |
| `UC-20.recovered` | `passed` | `F18` | `audit-finance-owner,audit-reviewer,internal-auditor` | `UC-20.recovered-before.png` / `UC-20.recovered-after.png` | - |
| `F18` | `passed` | `F18` | `internal-auditor` | `F18-before.png` / `F18-after.png` | - |
| `UC-19.entry` | `passed` | `F19` | `hr-operator` | `UC-19.entry-before.png` / `UC-19.entry-after.png` | - |
| `UC-19.normal` | `passed` | `F19` | `analyst-signer` | `UC-19.normal-before.png` / `UC-19.normal-after.png` | - |
| `UC-19.exception` | `passed` | `F19` | `hr-operator,analyst-signer` | `UC-19.exception-before.png` / `UC-19.exception-after.png` | - |
| `UC-19.return` | `passed` | `F19` | `hr-supervisor` | `UC-19.return-before.png` / `UC-19.return-after.png` | - |
| `UC-19.recovered` | `passed` | `F19` | `compliance-supervisor,hr-supervisor` | `UC-19.recovered-before.png` / `UC-19.recovered-after.png` | - |
| `F19` | `passed` | `F19` | `hr-operator` | `F19-before.png` / `F19-after.png` | - |
| `UC-17.entry` | `passed` | `F16` | `finance-operator,aml-officer` | `UC-17.entry-before.png` / `UC-17.entry-after.png` | - |
| `UC-17.normal` | `passed` | `F16` | `aml-officer` | `UC-17.normal-before.png` / `UC-17.normal-after.png` | - |
| `UC-17.exception` | `passed` | `F16` | `aml-officer,sales` | `UC-17.exception-before.png` / `UC-17.exception-after.png` | - |
| `UC-17.return` | `passed` | `F16` | `aml-officer,aml-supervisor` | `UC-17.return-before.png` / `UC-17.return-after.png` | - |
| `UC-17.recovered` | `passed` | `F16` | `aml-officer,aml-supervisor,sales` | `UC-17.recovered-before.png` / `UC-17.recovered-after.png` | - |
| `F16` | `passed` | `F16` | `aml-officer,sales` | `F16-before.png` / `F16-after.png` | - |
| `flow-control` | `passed` | `F08` | `finance-operator,aml-officer,sales,compliance-reviewer,internal-auditor,compliance-supervisor,finance-checker` | `flow-control-before.png` / `flow-control-after.png` | - |
| `X9` | `not_run` | `F16` | `aml-officer,aml-supervisor,sales` | `X9-before.png` / `X9-after.png` | 已完成 AML 專責／主管覆核與業務 403/404 拒讀及中性視圖驗證；惟管理端合成工作階段僅具單一租戶身分，無法於瀏覽器驗證跨租戶查無（另驗 qa/test_ux_v4_aml.py） |
| `X10` | `not_run` | `F07` | `sales-supervisor,sales-supervisor-2,marketing` | `X10-before.png` / `X10-after.png` | 已完成 S01 v2 草稿、模擬、sales-supervisor-2 異人核准、v1 歷史保留與行銷隱私隔離；惟單日合成資料缺乏 v2 已過觀察期之成熟分母可供兩版成熟分母比較（另驗 qa/test_ux_v4_crm.py） |
| `flow-private` | `passed` | `F12` | `member-portfolio-advisor,member-portfolio-supervisor,member-b,member-a,analyst,delivery-operator` | `flow-private-before.png` / `flow-private-after.png` | - |
| `X2` | `passed` | `F12` | `member-a,member-b,member-portfolio-advisor,member-portfolio-supervisor` | `X2-before.png` / `X2-after.png` | - |
| `X6` | `passed` | `F20` | `compliance-reviewer,analyst-reviewer` | `X6-before.png` / `X6-after.png` | - |

> DEV-7（`UC-01`–`UC-07`，35 項）與 DEV-8（`UC-08`–`UC-14`，35 項）共 70 項逐 ID 原件見 `tools/ux4-uat-operations-windows/` 與上述兩筆歷史 GitHub Actions 產物；231 項原型導覽逐 ID 原件索引見 [`tools/ux4-uat-prototype-windows/README.md`](../ux4-uat-prototype-windows/README.md)。
