# UX4-UAT 剩餘 89 項產品操作收證與 390 項全矩陣核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的 `C`/`M`、原簽核紀錄及兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）全部保留為 `pending`，本卡不改產品碼、不改既有 DEV-6/7/8 工具或歷史原件、不冒充 `UX4-UAT-Edge/2`。

## 固定版本與基準

| 項目 | 值 |
| --- | --- |
| 開發基準（`origin/dev`） | `cee8d164daae97ce22281425637b6d55ffc498a4` |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `operations-receipt.json` 與 `operations.json`；`reconcile_matrix` 必須由可信 `--runner-sha` 綁定 DEV-9 批次 |
| 收據格式 | `UX4-UAT-Remaining-Windows/1`（閉集合欄位，強制同輪 `run_id`、`origin`、`records_sha256`、`edge`、`matrix_sha256`、62 筆合法合成角色、顯式 `kind`、禁空值／空白與型別語意斷言一致性、情境化預期 `4xx` 白名單、角色＋實體綁定 HTTP 契約、合法版本／`If-Match` 格式、89 項 `ITEM_CONTRACTS` 與實體綁定寫入、唯一截圖、禁用 `not_run` 遮蔽錯誤） |
| 草稿來源 | 已整合 `UX4-UAT.patch`（`8d5a4cbf806ff07da175e4aaf85637b8be7c1632`）的 KPI 驗證與操作邏輯至本統一入口，**不另留重複 KPI 工作流或執行路徑** |
| Workflow 安全 | `permissions: contents: read`、限同庫 PR、全部 actions 固定完整 40 碼 SHA、不使用 secrets |

## 執行紀錄（Commit A 正式收證與 Commit B README-only 紀錄）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（`a6b3a8ebec74b0d95537b202e8866f13a80a713a`）**：於 GitHub 代管 `windows-latest`（有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`、Windows `10.0.26100`、Python `3.12.10`、Node `v24.24.0`）完整實跑剩餘 89 項產品操作（`remaining-all`）。結果 **`passed: 71`、`failed: 0`、`not_run: 18`**，驗證 **`250`** 張 PNG、`532/532` 筆 HTTP 回應皆帶實際 `role`，`stage: closed`，`collect` 退出碼 **`0`**；`browser_pass: false`、`acceptance: "pending"`（18 項 `not_run` 均為當前合成資料或管理端操作入口缺件，依規不得冒充通過）。
> - **Commit B（本雙批次 README-only 紀錄提交）**：僅修改 `tools/ux4-uat-remaining-windows/README.md` 與 `tools/ux4-uat-prototype-windows/README.md`，記錄同一 Commit A（`a6b3a8ebec74b0d95537b202e8866f13a80a713a`）兩支工作流之 SHA、run、attempt、收據摘要、89/231 逐項結果、§0.7 R3 退修逐項核對與 390 項全矩陣對帳。**略過重複收證不算通過。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `a6b3a8ebec74b0d95537b202e8866f13a80a713a` |
| Run／attempt | [52011656194](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52011656194)／1 |
| `run_id` | `8e115e62-efc3-482b-821a-d078016504c6` |
| 執行視窗 | `2026-12-26T21:41:49.495359+00:00` → `2026-12-26T21:44:00.268768+00:00`（job `2m50s`） |
| 主控台 Operations Receipt SHA-256 | `e8bed4906e7313283ac060cd809673602e40eea851c20d62a6cc8cbb05ad8a18` |
| `records.json` SHA-256 | `ff462f4dd7694a54b3de098736b4a6b259971390f2accfb4584825671fff4946` |
| `matrix_sha256`／`coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| `operations.json` SHA-256 | `4b7d8e8f8c20c11fb195c952485294f1d625cf76ac92c50770d2c75159521d14` |
| 產物 | `ux4-uat-remaining-windows-52011656194-1`（ID `17936393794`，大小 `18186837` bytes，ZIP SHA-256 `da0528f4c90b57bc9be496febd78b044a6e15485ee6f244fb2b3204cdc3e3629`，`250` 張 PNG） |
| 89 項結果統計 | **`passed: 71`、`failed: 0`、`not_run: 18`** |
| 離線嚴格核驗 | `--verify --runner-sha a6b3a8ebec74b0d95537b202e8866f13a80a713a` 退出 **`0`**（`--reject-not-run` 退出 **`1`**）；`images_verified: 250`、`integrity_only: false`、`browser_pass: false`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `0`（無失敗項） |

### 既有歷史證據保留（不得覆寫或回填）

- **前輪 DEV-9 R2 `d1f9dcf2b4dd1fbb6f2ec32a8600db8ae230dba5`（README-only `60947e0282fc5d0ee26b8c6d5a3e2c04c775135d`）**：
  - `remaining-all` Run [`52007232240`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52007232240)／1，產物 `17934834336`（`18022881` bytes，ZIP SHA-256 `ec2d937c971a9cdbd130942227913507043c834bb8dffa4a79aacca1bd2bf5d3`，收據 `28310ed3f5e218f385c8acb81a659eda4f9d404fe4164ae8d96746862bb2d582`，`operations.json` `eca475f5b85cec540ccefb07ffa8967a374202f893a26e73b269bbd130651d6f`）：`passed: 71`、`failed: 0`、`not_run: 18`（250 PNG）
  - `prototype-all` Run [`52007232188`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52007232188)／1，產物 `17934812405`（`6465` bytes，ZIP SHA-256 `044ac6f77a9f48c3109d19dc1f8fee8f81f949eb7a200bf8b281eaf58b5c15a6`，收據 `f2a0a13824d92c65f47d7fbcc6b90ff0583d684e8ede292f38525ad780781efb`）：`passed: 0`、`failed: 0`、`not_run: 231`
  - README-only skip runs：`52008920903`（`28s`, `success`）、`52008920839`（`24s`, `success`）

- **前輪 DEV-9 `c9662dbcce65aa3f31cdd781d85fac3b1bab38bc`（README-only `2f7a4d50`）**：
  - `remaining-all` Run [`52001664793`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001664793)／1，產物 `17933596848`（`18088413` bytes，ZIP SHA-256 `84c86431c356733ba62e749e00803829fa7f64c270cc8b55a54bb2f1c0ae8f5b`，收據 `11c73ca1825cef5041a89fa26e31eb96f06058b47ea583d5465ac8fb54fc886d`）：`passed: 73`、`failed: 0`、`not_run: 16`（R2 補修後 `flow-sales`、`flow-control` 因缺成熟分母／貢獻與獎金沖回明細，已改為誠實 `not_run`）
  - `prototype-all` Run [`52001664828`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001664828)／1，產物 `17931769594`（`6405` bytes，收據 `c46771ec47daa7f9bcefeb97153b493e8c483a06bbc392f364bea49fb0c63b07`）：`passed: 0`、`failed: 0`、`not_run: 231`
  - README-only skip runs：`52003690824`（`29s`, `success`）、`52003690867`（`27s`, `success`）
- **`UX4-UAT-DEV-7`**（`UC-01`–`UC-07`，35 項，Run [`51960658094`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658094)／1，產物 `ux4-uat-operations-windows-51960658094-1` ID `17916857906`，`4739867` bytes，ZIP SHA-256 `9b9e23f82415ebb9bc8e07fff3ba43a29236f91fe1e7aee6dfb37d753bfeb240`，收據 `28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551`，`runner_sha: b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a`）：`passed: 25`、`failed: 4`、`not_run: 6`
- **`UX4-UAT-DEV-8`**（`UC-08`–`UC-14`，35 項，Run [`51960658096`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658096)／1，產物 `ux4-uat-operations-uc08-14-windows-51960658096-1` ID `17917620979`，`5067870` bytes，ZIP SHA-256 `6e21f0db922987094f4b4679ad7b04623088921df3f18c4a98a9974820d03d93`，收據 `f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065`，`runner_sha: b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a`）：`passed: 31`、`failed: 1`、`not_run: 3`
- 五項已知產品失敗（核驗器與 390 項對帳器皆強制保留為 `failed`，拒絕標記為 `passed` 或改為 `not_run`）：
  - `UC-01.return`
  - `UC-02.return`
  - `UC-06.entry`
  - `UC-06.recovered`
  - `UC-08.recovered`

## §0.7 Codex2 R3 退修逐項核對（舊版 `60947e02`/`d1f9dcf2` 重現 → 新版 `a6b3a8eb` 補修與驗證）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `60947e02`/`d1f9dcf2` 重現 → 修正版 `a6b3a8eb` 結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **R3-1 (F3)** null／空白 DOM 斷言相等通過、自報 `expected:true` 偽造 4xx | `run_operations.py`: `_check_passed_assertion_consistency` 於相等判定前拒 `None`／空字串／空白／空容器／非有限浮點，依 check 強制型別與語意（保留合法 `0`/`False`），新增 `allowed_expected_http` 情境白名單與 `_is_approved_expected_4xx`（`passed`/`not_run` 同驗，禁止單信 `expected:true`），`flow_control_audit_pack_sha` 改為逐筆全驗；`operations.mjs`: 同步 `isPassedAssertionConsistent`，`CRM widget *`／`unexpected HTTP rejection` 標 `kind:"http"` | Probe 1A（artifact `17934834336` DOM 全改 `null`）：舊版 `71 passed` → 修正版 `ValueError: ... has null expected`（未竄改原件仍 `71 passed`）；Probe 1B（`keyboard` 偽造 `POST /api/v1/finance/refunds 403 expected:true`）：舊版 `89 passed` → 修正版 `ValueError: ... unexpected/unapproved 4xx`（`passed`/`not_run` 皆拒） | `python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v`（11/11 OK，exit 0）；hosted `52011656194`（`532/532` HTTP 帶 `role`） | `18 not_run` 保留未跑；母卡驗收仍 `pending` |
| **R3-2 (F2)** `X7` 缺 B 明細／未綁動作實體身分、`X9` 先 visit 再等回應且缺值補 403 | `operations.mjs`: `runRemainingSession` 追蹤 `currentRole` 寫入 `http_responses[].role`；匯出 `dispatchItem`；`X7` 改為真觸發 `member-a`/`member-b` 的 feed 與明細、移除硬寫 `200`、校驗 `/revoke` or `/revocations` 動作與目標實體；`X9` 改為 `Promise.all` 隨 `visit` 捕捉 `sales`／跨租戶回應並移除 `?? 403` fallback；`run_operations.py`: 收緊 `ITEM_CONTRACTS["X7"]` 與 `["X9"]` 角色＋實體綁定 | Probe 2（`X7` 前兩 HTTP 改 `/api/v1/deliveries/other/retry` 與 `/other` 且缺 B 明細）：舊版 `89 passed` → 修正版 `ValueError`；`dispatchItem` 正式呼叫端測試覆蓋 `X7`（錯動作/錯實體/A 仍可讀/B 失權/缺回應皆拒、單戶誠實 `not_run`）與 `X9`（缺 `sales` 回應/200/跨租戶洩漏/空白 DOM 皆拒、單租戶誠實 `not_run`） | `node --test tools/ux4-uat-remaining-windows/test_operations.mjs`（16/16 pass，exit 0）；`test_receipt.py` 11/11 OK | 合成環境 `X7`（單戶無入口）與 `X9`（單租戶）維持 `not_run`；真實瀏覽器跨租戶/雙戶撤權另驗專測 |
| **R3-3 (F2)** `X1`/`X8`/`X10`/`flow-control`/`flow-sales` API 或自比冒充 DOM | `operations.mjs`: 將 API 驗證分列 `kind:"data"`，改讀實際 `#main` DOM 檢核業務可見性：`X1` 檢查雙交付 ID、SHA 前綴、回執 ID 與未臆測送達；`X8` 檢查重放後回執與單筆分錄數；`X10` 拆出 `x10_v1_mature_denominator_visible` 與 `x10_v2_mature_denominator_visible`；`flow-control` 讀 `/commissions` DOM 檢核 `commissionEntryId` 與負向調整金額；`flow-sales` 拆出 `sales_upgrade_denominator_visible` 與 `sales_renewal_denominator_visible`；`run_operations.py`: 同步契約與語意綁定 | `dispatchItem` 負例：API 正常而 DOM 漏第 2 交付/SHA 前綴/回執 ID、誤顯已送達、漏 `v2` 分母、漏 `renewal` 分母、漏 `commissionEntryId` 或負向金額，全數拋錯拒收 | `node --test tools/ux4-uat-remaining-windows/test_operations.mjs`（16/16 pass，exit 0） | 合成環境上述 5 項缺前置資料/入口仍誠實 `not_run` |
| **R3-4 (F1)** 原型 `dom_by_name` 覆蓋同名矛盾斷言 | `run_prototype.py`: 於建立 `dom_by_name` 前檢查全筆 `assertions` 禁止重複 `check` 名稱，並拒收 `null`／空白／空容器與逐筆核對全部斷言（含 `source_frame_matches_map` / `source_node_matches_map`） | Probe 4（`a.insert(0, dict(a[4], actual="WRONG"))`）：舊版 `11 passed` → 修正版 `ValueError: UC-01.nav-index: duplicate assertion check name`；反序 append、相同重複、null/空白自訂斷言皆拒收，合法 11/11 通過 | `python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v`（8/8 OK，exit 0）；hosted `52011656214`（`231 not_run`） | **無授權 Figma 工作階段**，`231` 項維持 `not_run`（`MockCdpServer` 不代表真實 Figma 通過） |

## §0.7 Codex2 R2 退修逐項核對（舊版 `2f7a4d50` 重現 → 新版 `d1f9dcf2` 補修與驗證）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `2f7a4d50` 重現 → 修正版 `d1f9dcf2` 結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **R2-1 (F3)** 假通過（缺 `kind`、`response_json`、`OK`/`ERROR`、`version="-1"`、`if_match="unrelated"`） | `run_operations.py`: 擴充 `NON_DOM_CHECK_RE`、新增 `UUID_RE`/`VALID_VERSION_TOKEN_RE`/`VALID_SEMVER_RE`/`VALID_IF_MATCH_RE`、`_is_valid_original_version`、`_validate_original_ids`、`_check_passed_assertion_consistency`、`_rule(..., bind_id_key=...)`、89 項 `required_dom_checks`/`required_original_id_keys`、強制顯式 `kind`；`operations.mjs`: 同步 `validateRemainingBundle`，修正 `F21` `metric_version`、`UC-17.normal` `aml_case_id`、`UC-19.normal` `staff_id` 與 `product_requirement` `kind:"dom"` | 舊 probe：`{'passed': 89, 'browser_pass': True}` → 修正版：`ValueError: KPI-eligible_match_rate.assertions[0].kind missing or invalid: None`；分項測試分別拒收缺 `kind`、`response_json`、`kind="http"`、`OK`/`ERROR`、`"-1"`/`"0"`/`"unrelated"`/`None`、`if_match="unrelated"`/`"-1"`/`"*"` 及錯實體寫入，保留 `"v1"`/`"ux4-kpi-v2"`/`"synthetic-v1"`/`"m08/m09:subscription:v1"`/UUID | `python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v`（10/10 OK，exit 0）；hosted run `52007232240` `--verify --runner-sha d1f9dcf2...`（exit 0，250 PNG） | VM 不起產品／瀏覽器，實機已由 hosted Windows Edge `52007232240` 驗證；母卡驗收仍 `pending` |
| **R2-2 (F1)** 原型假通過（`other-tab`、junk frame、`actual="WRONG"`、地圖蓋過實測、`postProbe` 未拒閘門） | `run_prototype.py`: 新增 `OPERATOR_SESSION_RE`/`FIGMA_FILE_URL_RE`/`VALID_INDEX_FRAME_RE`/`VALID_UC_STATE_FRAME_RE`、強制顯式 `kind`、綁定頂層 `operator_session`、檢查 `observed_source_node_id`/`observed_destination_node_id` 差異及各 DOM 斷言 `actual`；`prototype.mjs`: 修正 JS `Object.entries` 將 `"10"` 排首位的 `NAV_ORDER` 缺陷、`preProbe` 專責觀測（`node-map` 絕不替代實測）、點擊前驗 URL／版本／來源節點與地圖一致性、`postProbe` 拒 mid-run 閘門並中止後續點擊 | 舊 probe：`{'passed': 11, 'browser_pass': True}` → 修正版：`ValueError: UC-01.nav-10.operator_session invalid format: 'other-tab'`；`MockCdpServer` 7 情境通過（含地圖不合 0 點擊、無跳轉判 `failed`、中途 CAPTCHA 判 `failed` 並中止後續為 `not_run`） | `python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v`（8/8 OK，exit 0）；hosted run `52007232188`（exit 0，`231 not_run`） | **無授權 Figma 工作階段**，`MockCdpServer` 不代表真實 Figma 實機通過；真實 Figma `231` 項維持 `not_run` |
| **R2-3 (F2)** `X1`/`X7`/`X8`/`X9`/`X10`/`flow-sales`/`flow-control` 業務深度與收據契約 | `operations.mjs`: 匯出並接入 `verifyX1MultiRecipientDeliveries`、`verifyX7PostRevocation`、`verifyX8SingleSubmissionAndPosting`、`verifyX9CrossTenantIsolation`、`verifyX10DualVersionMatureCohorts`、`verifyFlowSalesMetrics`、`verifyFlowControlCommissionAndAudit`；`X1` 改由 `service-agent` 讀 `/publications/:id`；移除 `flow-control` 與 `receipts` 兩處 `?? "SHA-256"` fallback；修 `material_version`；`run_operations.py`: 收緊上述 7 項 `ITEM_CONTRACTS`（`X1` `recipient_count>=2`、`X7` 撤權＋甲拒讀/空 feed＋乙可讀、`X8` replay POST、`X9` 獨立 403 與 404、`X10` 雙版正分母、`flow-sales` 正成熟分母/升級/續約/貢獻、`flow-control` 64-hex `evidence_pack_sha256` 與 `commission_entry_id`） | 舊版 `flow-sales`／`flow-control` 缺業務數值仍 `passed`（`73 passed, 16 not_run`）→ 修正版 `flow-sales`（缺成熟分母與完整貢獻）、`flow-control`（該退款無原獎金明細）誠實改記 `not_run`（`71 passed, 18 not_run, 0 failed`），`test_operations.mjs` 覆蓋假雜湊、無效果按鈕、跨租戶洩漏、重複入帳、分母錯誤負例 | `node --test tools/ux4-uat-remaining-windows/test_operations.mjs`（13/13 pass，exit 0）；hosted run `52007232240`（`71 passed, 0 failed, 18 not_run`） | 缺前置資料／入口的 18 項維持 `not_run`（對應專測 `A`、`matching`、`delivery`、`finance`、`aml`、`crm` 另驗，非瀏覽器通過） |
| **R2-4 (產品錯誤遮蔽)** `not_run` 略過遮蔽已觀測 HTTP 5xx／非預期 4xx／失敗斷言 | `operations.mjs`: 抽出 `finalizeItemOutcome`，在檢查 `explicitlyNotRun` 之前優先處理 5xx／非預期 4xx 與失敗斷言（5xx 標 `defect_classification="product"` 並保存原件、非零結束）；`run_operations.py`: `status=="not_run"` 拒收 5xx、非預期 4xx 與 `passed=False` 斷言；`run_prototype.py`: `status=="not_run"` 拒收 `passed=False` 斷言 | 舊 probe：`{'failed': 0, 'not_run': 1, 'browser_pass': False}` → 修正版：`ValueError: keyboard: not_run item masked observed 5xx HTTP error: GET /api/v1/deliveries -> 500`（預設與 `--allow-item-failures` 皆拒收） | `node --test` `finalizeItemOutcome` + `unittest` `test_reject_not_run_and_product_failure_integrity_flags`（皆 exit 0） | 實機 run `52007232240` 觀察到零筆 5xx 或非預期 4xx |
| **R2-5 (F4)** `reconcile_matrix` 接受收據自報不同 `runner_sha` 拼接 | `run_operations.py`: `_verify_batch_bundle` 與 `reconcile_matrix` 禁止以收據自報 `runner_sha` 當 expected；DEV-9 兩格式強制由呼叫端提供 `--runner-sha` 綁定同版；歷史 `DEV-7`/`DEV-8` 保留各自 `b3dd6ad6...`；CLI 轉傳 `--runner-sha` | 舊 probe：收錄 `('interactions', '11111111'), ('kpi', '22222222')` → 修正版：`ValueError: reconcile_matrix requires trusted runner_sha for DEV-9 batch ...`；傳 `"1"*40` 時拒 `kpi` 的 `"2"*40` | 四批實證 `--reconcile-matrix --runner-sha d1f9dcf2... --require-complete-390`（exit 0，`390 total, 127 passed, 5 failed, 258 not_run, 0 missing`） | `DEV-7`/`DEV-8` 維持原歷史版收據與 5 項已知產品失敗 |

### `required_acceptance` 對應表

| 驗收條件 | 證據 |
| --- | --- |
| 89 項剩餘產品操作與 231 項原型導覽逐 ID 有正式收證路徑 | `remaining-all` (`52007232240`, 89 項) + `prototype-all` (`52007232188`, 231 項) + CDP 實作與 MockCdpServer 測試 |
| 390 項矩陣逐項對帳且缺項與重複項不得算通過 | 下方 `--reconcile-matrix --runner-sha d1f9dcf2... --require-complete-390`：`total=390, missing=0`；負例拒缺項、重複、裸 JSON 與錯版拼接 |
| 產品 SHA 與工具 SHA 分列且混輪與錯版收據必須拒絕 | `product_sha: 7253c900...`、`tool_sha: 6d0f8743...`、`runner_sha: d1f9dcf2...`；混輪／錯版／未綁定 `runner_sha` 負例全數拒收 |
| 通過項目有可見畫面斷言與角色及版本及請求結果及截圖摘要 | 嚴格核驗強制顯式 `kind="dom"`、斷言一致性、合法版本與 `If-Match`、實體綁定寫入、`roles_used`、HTTP 契約與 250 張唯一 PNG 雜湊 |
| 產品失敗仍以失敗結束並保存完整原件 | `finalizeItemOutcome` 於略過前處理錯誤；`not_run` 遮蔽 5xx/4xx/失敗斷言皆拒收；5 項已知 `M` 失敗保留 `failed` |
| 必要略過與純 API 檢查及完整性驗證不得代替瀏覽器通過 | `browser_pass: false`、`--reject-not-run` 退出 `1`、`integrity_only` 不得作通過；`response_json`/純 HTTP 斷言皆拒收 |
| 工作流只讀權限且限同庫並固定 actions SHA 且不使用 secrets | `.github/workflows/ux4-uat-remaining-windows.yml`、`ux4-uat-prototype-windows.yml` 皆未變更且符合 |
| 同候選必要 CI 與未參與實作的獨立審查完成 | 待 Commit B push 後由 PR #625 CI 與指定 reviewer `Codex2` 完成；母卡 `UX4-UAT` 兩項驗收維持 `pending` |

## 離線與 Repo 相關檢查結果與 VM 限制

| 檢查 | 實際指令 | 結果 | 耗時 | 退出碼 |
| --- | --- | --- | --- | --- |
| Remaining 工具離線檢查（`a6b3a8eb`） | `node --check tools/ux4-uat-remaining-windows/operations.mjs && node --test tools/ux4-uat-remaining-windows/test_operations.mjs && python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v` | `node --test` `16/16` pass；`unittest` `11/11` OK | `< 10s` | `0` |
| Prototype 工具離線檢查（`a6b3a8eb`） | `node --check tools/ux4-uat-prototype-windows/prototype.mjs && python3 -B -m py_compile ... && python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v` | `unittest` `8/8` OK（含 7 種 `MockCdpServer` 情境與 R3 重複斷言負例） | `5.90s` | `0` |
| R3 4 項 probes 與歷史原件相容 | `validate_operations_data`（`17934834336` 未改 / null 篡改）、`keyboard` 偽造 403、`X7` 錯路徑無 B 明細、`prototype` 同名矛盾斷言 | 4 項篡改全拒收（`ValueError`）；未改原件 `71 passed / 0 failed / 18 not_run` | `< 3s` | `0` |
| 差異格式檢查 | `git diff --check` | 無輸出 | `< 1s` | `0` |
| 前輪產品 Repo 檢查（產品 `M` 未變） | `npm run build --prefix apps/admin`；`qa/test_catalog_counts.py qa/test_ui_registry.py tests/modules/repository_checks/`（`47 passed`）；`pantheon_intake`（`110 passed`）；`agora_review`（`155 passed`）；`legendflow_delivery`（`380 passed`）；20 檔 UX4/API/RBAC/schema/E2E（`166 passed`） | 沿前輪同產品 `M=7253c900` 證據（本次僅修 DEV-9 工具 6 檔＋2 README） | 詳見前輪紀錄 | `0` |

> **VM 限制**：開發 VM 不啟動產品 dev server、Playwright 或 Docker Compose；有畫面 Windows Microsoft Edge 實測均於 GitHub 代管 `windows-latest`（PR #625）完成。

## 可重現的四批 390 項全矩陣對帳指令

```sh
# 1. 下載四批 GitHub Actions 原件並解壓至獨立目錄：
#    DEV-7: run 51960658094 / artifact ux4-uat-operations-windows-51960658094-1 (ID 17916857906)
#    DEV-8: run 51960658096 / artifact ux4-uat-operations-uc08-14-windows-51960658096-1 (ID 17917620979)
#    Remaining (R3): run 52011656194 / artifact ux4-uat-remaining-windows-52011656194-1 (ID 17936393794)
#    Prototype (R3): run 52011656214 / artifact ux4-uat-prototype-windows-52011656214-1 (ID 17937415772)
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix --require-complete-390 \
  --runner-sha a6b3a8ebec74b0d95537b202e8866f13a80a713a \
  --batch <DEV7_EVIDENCE_DIR>=28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551 \
  --batch <DEV8_EVIDENCE_DIR>=f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065 \
  --batch <REMAINING_EVIDENCE_DIR>=e8bed4906e7313283ac060cd809673602e40eea851c20d62a6cc8cbb05ad8a18 \
  --batch <PROTOTYPE_EVIDENCE_DIR>=27061d8540cbf91f0a7f76dfc5313949de45a727a859cb9962e13d4401e8e322 \
  --report-json /tmp/ux4-r3-reconcile/reconcile-390.json \
  --report-md /tmp/ux4-r3-reconcile/reconcile-390.md
```

## 390 項全矩陣對帳結果（`--require-complete-390`，退出碼 `0`）

| 類別 | 總數 | passed | failed | not_run | missing |
| --- | ---: | ---: | ---: | ---: | ---: |
| `cross` | 10 | 4 | 0 | 6 | 0 |
| `flows` | 5 | 3 | 0 | 2 | 0 |
| `interactions` | 5 | 5 | 0 | 0 | 0 |
| `kpi` | 13 | 4 | 0 | 9 | 0 |
| `prototype` | 231 | 0 | 0 | 231 | 0 |
| `screens` | 21 | 21 | 0 | 0 | 0 |
| `uc01-uc14` | 70 | 56 | 5 | 9 | 0 |
| `uc15-uc21` | 35 | 34 | 0 | 1 | 0 |
| **合計** | **390** | **127** | **5** | **258** | **0** |

- `operational_acceptance_eligible`: **`false`**
- `visual_review_required`: **`true`**
- `acceptance`: **`pending`**（母卡 `UX4-UAT` 之 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 均維持 `pending`）

## 89 項逐 ID 原件索引（`remaining-all`，run `52011656194`）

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
| `flow-sales` | `not_run` | `F06` | `sales-supervisor,sales,finance-operator` | `flow-sales-before.png` / `flow-sales-after.png` | 已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：S01 成熟 cohort 分母、成熟同源升級分母 (same_source_upgrade_rate)、成熟續約分母 (renewal_rate)、完整服務收入貢獻 (service-economics contribution) |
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
| `X1` | `not_run` | `F04` | `service-agent,delivery-operator` | `X1-before.png` / `X1-after.png` | manual_workbench 合成環境 model.publication 僅預置 1 位有效模型訂戶，無法於同版驗證多名訂戶逐戶回執（另跑 A） |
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
| `flow-control` | `not_run` | `F08` | `finance-operator,aml-officer,sales,compliance-reviewer,internal-auditor,compliance-supervisor,finance-checker` | `flow-control-before.png` / `flow-control-after.png` | 合成環境該筆已確認退款無關聯原獎金明細，無法驗證獎金沖回（另驗 qa/test_ux_v4_finance.py） |
| `X9` | `not_run` | `F16` | `aml-officer,aml-supervisor,sales` | `X9-before.png` / `X9-after.png` | 已完成 AML 專責／主管覆核與業務 403/404 拒讀及中性視圖驗證；惟管理端合成工作階段僅具單一租戶身分，無法於瀏覽器驗證跨租戶查無（另驗 qa/test_ux_v4_aml.py） |
| `X10` | `not_run` | `F07` | `sales-supervisor,sales-supervisor-2,marketing` | `X10-before.png` / `X10-after.png` | 已完成 S01 v2 草稿、模擬、異人核准、v1 歷史保留與行銷隱私隔離；惟缺乏 v1 與 v2 雙版成熟分母比較資料（另驗 qa/test_ux_v4_crm.py） |
| `flow-private` | `passed` | `F12` | `member-portfolio-advisor,member-portfolio-supervisor,member-b,member-a,analyst,delivery-operator` | `flow-private-before.png` / `flow-private-after.png` | - |
| `X2` | `passed` | `F12` | `member-a,member-b,member-portfolio-advisor,member-portfolio-supervisor` | `X2-before.png` / `X2-after.png` | - |
| `X6` | `passed` | `F20` | `compliance-reviewer,analyst-reviewer` | `X6-before.png` / `X6-after.png` | - |

> DEV-7（`UC-01`–`UC-07`，35 項）與 DEV-8（`UC-08`–`UC-14`，35 項）共 70 項逐 ID 原件見 `tools/ux4-uat-operations-windows/` 與上述兩筆歷史 GitHub Actions 產物；231 項原型導覽逐 ID 原件索引見 [`tools/ux4-uat-prototype-windows/README.md`](../ux4-uat-prototype-windows/README.md)。
