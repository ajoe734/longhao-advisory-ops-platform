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

## §0.7 第五輪退修與 PR #625 接回

**UX4-UAT-DEV-9 仍在核驗。** R2 至 R4 表格和逐 ID 索引保留當輪原貌。不得將舊通過數、原件或 Codex2 的歷史審查移到新候選。分支接續 `810aac77853876fd2418bc16f41b1bd35319e4d0`，本次工作樹同步基準為 `a4067f57fa163117ccca4e13b54d7f279c756455`。已核對 `810aac77..057cabe28c09d4c314194eb7bcc2614fa1701dbb` 的整包差異，含退款修正，只套用一次。兩個 Windows workflow 自 `810aac77` 未改動。本卡無產品 API、事件、資料庫遷移或正式環境設定異動。

### 重現、修正與驗證邊界

| 退修項 | 舊原件或最小反例 | 正式操作和收據核驗 |
| --- | --- | --- |
| R5-1 操作不全 | 在 `17941777185` 只開待核標題、讀 GET 或缺恢復仍曾算通過。 | `operations.mjs` 的 `EXECUTION_ORDER`、`dispatchItem` 對照 `coverage.json` 的 35 個 UC 狀態、21 個畫面、5 條流程、10 個跨流程、5 種互動和 13 個 KPI。`ITEM_CONTRACTS` 逐 ID 核對可見結果、原件 ID、角色、HTTP、畫面及摘要。UC-15 查回原批次與認列，UC-19 同人同異動迴避轉派及異角色查原，UC-21 查原後重新開啟並驗證已離開未知佇列。缺前提寫明 `not_run`，實際斷言錯誤保留 `failed`。 |
| R5-2 版本 | 舊 F01、F04、F08、F14–16、F20、UC-15、16、17、21 可把物件 ID 填成版次。 | 移除 `observedVersion` 和舊寬鬆入口。使用回應的版次或 ETag，驗證欄位型別、實體與版次分離、異動前後的精確增量，拒絕缺值、以 ID 代版次和無關物件。 |
| R5-3 寫入 | 逐筆改付款、制度、覆核者、報告版次、角色、路徑、body、If-Match，再重送或倒序。 | `_validate_ordered_http_sequence`、`_rule_matches_http` 與各項業務檢查驗證同一原件及必要讀寫順序。UC-16 同退款單次執行，逾時後恰加兩版。UC-17 至 20、X 系列及表單亦驗證寫入內容，重送不得通過。 |
| R5-4 原型 | 改圖譜 expected 而保留 actual。 | 見 [原型 §0.7](../ux4-uat-prototype-windows/README.md)。 |
| 第五輪後的 Windows 反例 | [52033046206/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52033046206) 原件 `17946480846` 有 251 張圖。舊核驗器誤拒 UC-21.recovered 的整數零，原始 61／3／25 僅供診斷。 | `uc21_absent_from_unknown_queue` 僅收整數 0，拒絕布林、浮點、文字、缺值及非零。X5 在工作區讀 412 狀態，forms 保留錯誤輸入，修正認列後再比對試算及金額。原始失敗未重寫。 |
| X5 查不到發布 | 下列 `a74dacba` 原件在舊版覆核 412 後等不到發布 GET。M 的 UI-17 路由要求參數，交付清單只提供發布 ID。 | `1f0a8cd8` 以 `/publications/synthetic-id` 開清單，展開報告版次，使用已知發布和交付作對照，按 publication_id 關聯並拒絕不完整清單。 |
| 同類操作 | 只切到覆核角色、只看案件歷程、只開復原佇列或只看 KPI 首頁。 | `a6c6140c` 在 UC-15 退回後，由 F08 以 M 測試資料覆核原差異再查收入。F14 分開內部筆記、來訊摘要及新回覆草稿，不核准或傳送。F20 查原、交接、還原焦點和雙捲動。F21 套用期間、向下查詢、回跳與角色拒絕。 |

### R5 追加重現與修正

Codex2 退回的候選為 `f8b1bb6b034f4338f7e113e733bf95d9fdb3aa96`，其收證版為下方 R4 的 `8522d125`。後續診斷版 `033f3c0f2cce05cff2fc3dba8873e7ac0d3b2291` 在 [52046248974/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52046248974) 保留了 265 張圖，60 通過、2 失敗、27 未執行。原件 `17951729512` 的 ZIP SHA-256 為 `b52513a2efc202958c21b080933b18d9b7acbf3d249c8c15dacd51cb324d50cc`，收據為 `cfe697db4ee1cc30453b69c6b9e0231891aabc0084bbd3d46ca6f175bebc8f64`。同版[原型](../ux4-uat-prototype-windows/README.md)仍缺授權。兩批完整性各退出 0，嚴格檢查各退出 1。四批對帳 390 個唯一 ID，116 通過、7 失敗、267 未執行、缺 0。X5 這次有發布查詢，但仍缺當版凍結控制項的直接證據。兩項新失敗均為工具誤判，保留原狀。

| 觸發條件及舊結果 | 修改位置與回歸邊界 |
| --- | --- |
| UC-18.exception 與 F17 把文件的 TBD 當成服務的核定狀態。以 `f454476c` 跑 `unittest discover -s tools/ux4-uat-remaining-windows -k uc18_rejects`，只讀制度或標題的兩個反例都被誤收。 | `b2a17753`、`31fba5fc` 分驗送審中不能使用、退修、改版、異人核可、同用途重送 409 及獨立回查。解析 M 的 `application/problem+json`，對照回執與原素材。 |
| F17 缺異人退修前提，X5 未驗 UI-15 當版停用。合成補件 `all.patch` SHA-256 為 `f3f8c4bda9190d6b26fde12f7815da0c1ba642c9e20adc6a825d56e85853472a`。在 `ef1d9c97` 刪除另一服務或改成一起關閉，`-k unaffected_service` 兩例仍誤收。 | `prepare_policy_fixture` 僅在測試宿主以合成身分透過既有 API 建立異人退回。只在 F17 暫停合成模型核定，結束即還原。M 的服務判定、讀取與 UI 照常執行。`7574418c` 強制核對兩個服務的相反狀態及同一制度版本的提案人、退修人與時間。X5 查原報告版本及實際停用控制項。 |
| `180a5a7d` 上將上述 27 項未執行改標通過並補序號，F01、F04、F05、receipts 曾誤收。`d560013d` 的 `-k partial_screens` 另重現 12 個部分畫面或前提矛盾反例。 | `6cd0e1a5`、`e5edea80` 在工作清單返回時移焦，再以不同角色退回原草稿、指派原申訴。F02 核兩版快照、三方依序覆核及暫停。F04 對照衝突案與補證案，重啟、補研及指派。F11 分查受理、送達、未知、撤回及更正。F05 編修稿與既簽模型分開，無同版簽驗不得通過。receipts 缺可見 outbox 證據時保留未執行。清除略過原因並改標的 27 份副本於 `092656a8` 全被拒收。 |
| 付款、素材、申報、稽核回查缺原件識別，誤用一般 ID 當版次，或只讀取標題。 | `f454476c`、`180a5a7d` 核對版次來源、前後讀寫順序與精確文字。X4 核原權益，F12/F13 查原人與摘要，F15 驗更正試算，UC-19 查迴避與轉派，UC-21 查恢復及 KPI。每項缺前提與斷言失敗分列。 |

### F01 中斷原件及回歸

診斷版 `2f1f0789e4bf00ab6e398bf6c650cd401cd99dff` 的 [52055339718/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52055339718) 在 F01 第二次返回後中斷。原件 `17955737252` 的 ZIP SHA-256 為 `b0b908719b2266be5f51e1b1a9a3b3e9d1a250d6a0843b05af39d63dc4343f89`，主控台收據為 `1744d4b4a605a9e7a7160b699ef0311f459561d35e1341f968b80e59a5718c9e`。逐一重算 118 張 PNG 及 `operations.json` 摘要均相符，但收據階段為 `validation_failed`。完整性與嚴格檢查均退出 1，89 項均無可採結果。本輪不得併入四批矩陣。

F01 已有前圖、返回圖及 5 個通過斷言，第二次移焦後的截圖被健康檢查攔下。舊程式無法區分路由、頁面錯誤或崩潰。原始紀錄有 12 通過、67 失敗及 10 未執行，其中 65 筆共用失效旗標。另兩項 UC-19.recovered、UC-17.exception 的前置交易申報與轉介已中斷，無從判定產品缺陷。

| 最小反例 | 修正與實測 |
| --- | --- |
| `068355ce` 執行 `node --test --test-name-pattern='stop after the first unhealthy' tools/ux4-uat-remaining-windows/test_operations.mjs`，第一項失效仍繼續後兩項。以 `python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -k f01_rejects` 刪除第二次返回或載入中移焦，兩個反例誤收。兩命令皆退出 1。 | `fa16a75e` 先等同案工作區就緒，再以 `observeReturnFocus` 在載入標題可見時移焦，保留原網路路徑，核對第二次讀取及完成後焦點。固定 M 的 Workbench 在離線 jsdom 搭配合成清單與模擬元素尺寸，正常、載入時移焦、標題不可見分別落在 ARTICLE、SELECT、ARTICLE。此測試無法判定 Edge 的原始錯誤。 |
| 無法還原第一個錯誤的動作位置，失效後仍可能繼續同項寫入。 | `db0dcdc4313ba5beba468d9e8a0561eada5d1d0d` 的 `browserGuard` 在所有配對視窗共用首次失效狀態，只記分類、項目、互動及斷言數。後續請求在 fetch 前阻擋，保存當前證據即停止。測試涵蓋正常、來源、fetch、重導、回傳、頁面錯誤、崩潰與越界。下方離線命令提供兩批舊 ZIP 時，Node 53、Python 33 與原型無監聽測試 7 項通過，皆退出 0。 |

### 第二次返回與原件切換

在 `707eaa67f18900bc9a515afeeea66286c02e995d` 實跑 [52063595961/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52063595961)。F01 及 X5 通過，89 項均有分類，57 通過、7 失敗、25 未執行。原件 `17960030241` 的 ZIP SHA-256 為 `e16fa6f53587c09f16ce8d9bda46362d93d7881810ecc2f79875d02225083889`，主控台收據為 `67e6b9674015d7786a7350dc46c18755e241e06fe7cc8989abbed37c33e522e8`，284 張圖。完整性退出 0、嚴格核驗退出 1。合併同版原型及既有兩批得到 390 個唯一 ID，113 通過、12 失敗、265 未執行、缺 0。逐次移除原型、重複產品批次及指定錯版執行器，三次皆退出 1。

| 原件與重現 | 修正及回歸 |
| --- | --- |
| UC-21.entry 開未知交付後又 reload，UC-18.return 退修後前角色重讀的清單搶先命中行銷查詢。兩項均失去原頁回應本文。UC-18.exception、normal、recovered 及 flow-control 缺同版 v2，F17 未執行。`b14c7f1d` 用 `node --test --test-name-pattern='previous reviewer\|listens before' tools/ux4-uat-remaining-windows/test_operations.mjs` 重現兩項時序錯誤，`python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -k role_transition` 重現三項漏驗，均退出 1。 | `b488d8ba` 先監聽再開原交付，核對畫面上的交付 ID、unknown 及回應版本。素材退回與核准均等覆核者清單重新讀取，再由行銷角色開同一份素材。收據核對雙方與原件順序，未另發 API 代替畫面操作。 |
| F13 在 `F13-fail.png` 的訊號摘要為 14 筆，`operations.json` 中 `F13_rows_signals` 實測 15 列。以 M 的 `Customer360.tsx` 和 jsdom 依序切換 2 筆契約、4 筆 Profile、3 筆 Portfolio、14 筆訊號。三筆權益的契約為 A、A、B 時，React 使用重複的 contract_id 當 key，第一筆權益殘留，訊號顯示 15 列。改為 A、C、B 則為 14 列。 | `71ed1738` 核對六個摘要、切頁後表格列數、遮罩及跨戶拒讀，記錄產品失敗並指向 `UX4-PROFILE`。以同一離線案例核對後續 [#127](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/127) 的 `2dadb61e3369e38799bd83a56ffae95be15f2ca6`，兩例均為 14 列。M 的失敗仍須保留。 |

在 `71ed173867207a8f888eb6ccdafb592af647cfb3` 依下表離線回歸，Node 56、Python 34、原型無監聽測試 7 項通過，均退出 0。jsdom 僅供定位，不計入受控 Windows 驗收。

### 離線檢查與資料範圍

固定 M 的封存副本與 C 的 Git tree 均為 `5011e4f20f1a42369fd8ef283aafc88058bb8ebd`。下表命令均退出 0。Python 模組測試使用 `PYTHONPATH=.:apps/api/src`。TestClient 直接呼叫本機合成宿主，不監聽連線。三個 adapter 測試只涵蓋本庫模擬供應端，未接線或改動任何外部專案。

| 執行位置及命令 | 實測結果 |
| --- | --- |
| M，`python3 -B scripts/validate_docs.py`、`python3 -B scripts/validate_contracts.py` | 14 模組、240 API、224 驗收案例、406 schemas、64 事件，447 正例及 475 反例。 |
| M，`python3 -B -m pytest -q tests/modules/ownership_pool/test_authorization.py` | RBAC 16 通過。 |
| M，依序令 module 為 `pantheon_intake`、`agora_review`、`legendflow_delivery` 並執行 `python3 -B -m pytest -q "tests/modules/$module/test_contract_worker_http.py" --tb=short` | 12、8、30 通過。 |
| M，`python3 -B -m pytest -q tests/e2e/ux4_uat qa/test_ux_v4_compliance.py`、`npm run build --prefix apps/admin` | 53 通過、77 子測試通過，TestClient 有棄用警告。前端建置完成 204 模組，含大於 500 kB 的分塊警告。 |
| `092656a8f9cc9418202cbb6fa295af181697fe0e`，下方 Node 與 Python 命令，另指定 `UX4_R5_OPERATIONS_ZIP` 為 R4 原件 `17941777185`，`UX4_R4_OPERATIONS_ZIP` 為 R3 原件 | Node 51 及 Python 32 通過。四批測試逐圖重算雜湊。Markdown 逐 ID 指向同批原件，JSON `items[].screenshot_sha256` 保留圖檔摘要。兩支 workflow 另核對 5、4 個完整 SHA、同庫判斷、唯讀權限及停用 checkout 憑證留存。 |

### 逐 ID 對帳及離線重現

診斷版 `a74dacbaf0187e6f39ffcad17597b91809c1c213` 的 Windows [52040713668/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52040713668) 失敗。保留 ZIP `17950026886`，SHA-256 `fec79a9c63ecd72620ff6b782c3b08f55a55244d7e07465def93df0acadf4a63`，收據 `83679f16e2994739cb18bad3646b5650e891fdc06bfec19809750d0f2ebac6e4`。原件完整，63 通過、X5 失敗、25 未執行。同版原型 [52040713658/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52040713658) 共 231 項未執行。用該版程式及下方 DEV-7、DEV-8 原件執行四批 `--require-complete-390` 退出 0，119 通過、6 失敗、265 未執行、缺 0。六項失敗含 X5 及歷史 `UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered`、`UC-08.recovered`。這是修正前的分類，不構成驗收。

在 `a6c6140c151de17209137c49ee809d4ee9c61771` 執行以下離線命令，兩項退出 0，分別通過 46、26 項。Python 回歸提供 R4 原始 ZIP。未啟動產品或瀏覽器伺服器。

```sh
node --test tools/ux4-uat-remaining-windows/test_operations.mjs
UX4_R4_OPERATIONS_ZIP="$R4_ZIP" python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows
```

每批先核對 Actions 的提交、attempt、ZIP 摘要和收據摘要。新版核驗時從 Actions 的 PR head 指定 `--runner-sha`，不得從待驗收據讀回當作預期值。DEV-7、DEV-8 固定既有執行器，另兩批需來自同一新版執行器。`--verify --allow-item-failures` 僅查完整性，`--reject-not-run` 另外拒絕必要略過。四批各用一個 `--batch 目錄=收據摘要`，參照下方歷史指令替換執行器及兩批新原件，輸出 JSON 與 Markdown 逐 ID 查核。重複、缺項、錯版、同一批內混輪均不得通過完整矩陣。候選仍須同 SHA 必要 CI、獨立審查及母卡兩項驗收。

## 本輪正式執行紀錄（Commit A 正式收證與 Commit B README-only 紀錄）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（本輪 `6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3`）**：於 GitHub 代管 `windows-latest`（有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`、Windows `10.0.26100`、Python `3.12.10`、Node `v24.24.0`）完整實跑剩餘 89 項產品操作（`remaining-all`）。結果 **`passed: 63`、`failed: 1`、`not_run: 25`**（Claude PR #625 第二輪退修 Findings 1–4 全數關閉：`UC-19.entry` 實機改選 `analyst_signer` 並展開已核准 `資格登錄` 驗起迄、`UC-17.normal` 展開 `受限證據引用（1）` 驗證據 ID 與預覽並補 `UC-17.normal-evidence.png`、`UC-21.return`/`UC-20.return`/`UC-20.entry`/`F10`/`F15`/`UC-16.recovered`/`UC-20.recovered`/`UC-18.entry` 補齊業務結果斷言、Finding 4 必要鍵 `0` 未綁定；`F13` 保留固定 `M=7253c900` 產品缺陷 `UX4-PROFILE`），驗證 **`294`** 張 PNG、`758/758` 筆 HTTP 回應皆帶實際 `role`，`stage: closed`，`collect` 退出碼 **`1`**；`browser_pass: false`、`acceptance: "pending"`。
> - **Commit B（本雙批次 README-only 紀錄提交）**：僅修改 `tools/ux4-uat-remaining-windows/README.md` 與 `tools/ux4-uat-prototype-windows/README.md`，記錄同一 Commit A（`6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3`）兩支工作流之 SHA、run、attempt、收據摘要、89/231 逐項結果、§0.7 第二輪退修核對、63 項 passed 矩陣對照表與 390 項全矩陣對帳。**略過重複收證不算通過。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3` |
| Run／attempt | [52108078495](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52108078495)／1 |
| `run_id` | `dc4b76d6-2a6c-4ff7-8226-3e4b987a8190` |
| 執行視窗 | `2026-12-27T12:27:44.291873+00:00` → `2026-12-27T12:30:54.128431+00:00`（job `4m24s`，`12:26:39Z`–`12:31:03Z`） |
| 主控台 Operations Receipt SHA-256 | `8978adc0fa435674680672ceeee384b654596bffa011a3943b59b0ab4c9f3819` |
| `records.json` SHA-256 | `2c01d067c0132d1e2293209b795081710fb0aaaa2aa1de4aa2b9210afc2fcb0c` |
| `matrix_sha256`／`coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| `operations.json` SHA-256 | `adb4fac2925e0c4c6ea0f0f203d216ed770cd9b10327a31eb0f55dee00cd4871` |
| 產物 | `ux4-uat-remaining-windows-52108078495-1`（ID `17974839658`，大小 `21167135` bytes，ZIP SHA-256 `dbaf261bff194c556d50fdf9d1c2387b4e2c630dc6569099cbf1c7459b6604a8`，`294` 張 PNG，`758/758` HTTP 帶 `role`） |
| 89 項結果統計 | **`passed: 63`、`failed: 1`、`not_run: 25`** |
| 離線核驗 | `--verify --sha256 8978adc0fa435674680672ceeee384b654596bffa011a3943b59b0ab4c9f3819 --runner-sha 6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3 --allow-item-failures` 退出 **`0`**（無 `--allow-item-failures` 退出 **`1`**，`--reject-not-run` 退出 **`1`**）；`images_verified: 294`、`integrity_only: true`、`browser_pass: false`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `1`（產品失敗 `F13` 保留原件） |

### §0.7 Claude PR #625 第二輪審查退修逐項核對（舊版 `915277d8`/`4d7323fe` → 新版 `6c7b9be8`）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `915277d8`/`4d7323fe` 重現 → 修正版 `6c7b9be8` 結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **R2-Claude-1 (P1)** `UC-19.entry` 實機假通過（誤取 `staffList.items[0]` `cms_operator`、期限 `—`） | `operations.mjs`: `hr-operator` 在 `選擇人員` 選取含 `analyst_signer` 之簽署人，監聽 `GET /api/v1/people/staff/<staff_id>` 並驗非空 `review_due_at`、展開已核准 `資格登錄` 驗 `預定生效` 與 `有效期限`（`effective_at < valid_until`，缺則 `not_run`）；`run_operations.py`: 新增 `uc19_signer_id_visible`/`uc19_signer_roles_visible`/`uc19_review_due_visible`/`uc19_qual_effective_visible`/`uc19_qual_valid_until`，並於 `_validate_handoffs` 綁定 `UC-19.entry.staff_id == UC-19.normal.staff_id` | 舊版 `4d7323fe` 實機誤選 `cms_operator`、期限 `—` 仍判 `passed` → 新 verifier 拒收舊 `4d7323fe`；實機 `6c7b9be8`（`52108078495`）選取 `0fac437b-eb5f-59aa-9d16-a77b3dc73c55`（`analyst、analyst_signer`，`複核期限 2027/1/26 下午8:28:58`，展開 `b05a2a81-aac2-4b31-9356-51b33dea40dc` `預定生效 2026/12/27 下午8:28:16`／`有效期限 2027-01-26T12:28:16.302859Z`）`passed` | `node --test` `67/67`、`unittest` `38/38`、`read_file` 目視 `UC-19.entry-before.png`（原預設 `cms_operator`）與 `UC-19.entry-after.png`（已展開 `資格登錄` 起迄）；單鍵突變 `staff_id`/`roles_cms_operator`/`review_due_blank` 全拒 | `UC-19.entry-after.png` 上半部摘要（`人員 ID`/`analyst_signer`/`複核期限`）捲出視窗外，已由 DOM 斷言與 `UC-19.normal-before.png` 核對 |
| **R2-Claude-2 (P1)** `UC-17.normal` 未展開 `受限證據引用（N）` | `operations.mjs`: `POST .../actions` 後同步擷取重整 `GET /api/v1/aml/cases/<id>`，若 `evidence_previews` 空則 `not_run`；否則展開 `受限證據引用` 驗資產 ID 與 `pre.m04-evidence-preview`，捲動至目標並補 `UC-17.normal-evidence.png`；`run_operations.py`: 新增 `uc17_restricted_evidence_id`/`uc17_restricted_evidence_preview` 與必要鍵綁定 | 舊版僅重讀自填 `uc17_edd_review` → 新 verifier 拒收舊 `4d7323fe`；實機 `6c7b9be8` 展開顯示 `99241c20-4861-5d26-ad4b-9d25d648bea7` 與 `synthetic asset: AML 合成作業證據 by aml-officer@synthetic.invalid 140f2604-b383-4cfb-9cc8-62fc0dc1e6c6` | `node --test` + `unittest` + `read_file` 目視 `UC-17.normal-evidence.png` 與 `UC-17.normal-after.png`；`preview_empty` 突變拒收 | - |
| **R2-Claude-3a (P2)** `UC-21.return` 未驗交接角色與時間軸 | `operations.mjs`: 驗 `交接角色 = 財務覆核員`、展開 `查詢與交接紀錄（2 筆）` 驗 `查原筆：` 與 `交接 財務覆核員`、斷言 `0` 筆重送按鈕並捲動入鏡；`run_operations.py`: 新增 `uc21_handoff_role`/`uc21_lookup_timeline_entry`/`uc21_handoff_timeline_entry`/`uc21_return_no_resubmit` | 舊版只驗退款 ID → 新 verifier 拒收舊 `4d7323fe`；實機 `6c7b9be8` `passed` | `read_file` 目視 `UC-21.return-after.png`（交接角色與 2 筆紀錄可見，無重送鈕，敏感欄位以洋紅遮罩）；`wrong_role`/`resubmit_present` 突變全拒 | - |
| **R2-Claude-3b (P2)** `UC-20.return` 未驗改善責任人 | `operations.mjs`: 移除純標題 `uc20_reviewer_workspace`，展開退回缺失驗 `責任人 財會改善責任人`；`run_operations.py`: 綁定 `uc20_finding_owner` | 舊版未驗責任人 → 新 verifier 拒收舊 `4d7323fe`；實機 `6c7b9be8` `passed` | `read_file` 目視 `UC-20.return-after.png`（`退回補正` 與 `責任人 財會改善責任人` 可見）；`wrong_owner` 突變拒收 | - |
| **R2-Claude-3c (P2)** `UC-20.entry` 只驗欄名「證據包封存」 | `operations.mjs`: 驗 64-hex `scope_sha256`、`核定 ...` 核定列、範圍目標 UUID，展開樣本點「唯讀查看原始證據」驗 `原始主體／動作` 位於核定範圍內；移除 `uc20_plan_selected`；`run_operations.py`: 綁定 `uc20_scope_sha256`/`uc20_scope_approved`/`uc20_scope_target`/`uc20_sample_in_scope` 與 `UC-20.entry -> F18 sample_id` 交接 | 舊版未驗範圍與選樣 → 新 verifier 拒收舊 `4d7323fe`；實機 `6c7b9be8` `passed`（`scope_sha256: a4c69aeb...`、`69ee7a86...`） | `read_file` 目視 `UC-20.entry-after.png`（範圍 SHA-256、核定列、樣本 `原始主體／動作` 完整可見）；`scope_sha256`/`sample_out_of_scope` 突變全拒 | - |
| **R2-Claude-3d (P2)** `F10` 只找申辦 ID | `operations.mjs`: 逐欄驗 `方案成交總額 = 2400.00 TWD`、2 個相異模型、`契約生效 = 已生效` + `#/contracts/<upgrade_contract_id>`、`LegendFlow 同步` 含 `已收到合成回執 synthetic-legendflow:<app_id>` 且不含 `失敗`、`原契約 = standard.contract_id`；`run_operations.py`: 綁定全部 7 項新 check | 舊版改 `9999.00`/`尚未生效`/`失敗` 仍收 → 新 verifier 全拒且拒收舊 `4d7323fe`；實機 `6c7b9be8` `passed` | `read_file` 目視 `F10-after.png`（`2400.00 TWD`、`已生效`、`已收到合成回執`、兩模型與原契約全可見）；`total_9999`/`contract_not_effective`/`legendflow_failed` 全拒 | - |
| **R2-Claude-3e (P2)** `F15` 與 `UC-16.recovered` 未驗「目前進度」 | `operations.mjs` + `run_operations.py`: 驗 `state === "accounting_adjusted"` 且 DOM `目前進度 = 外部成功，已調帳`（`F15_confirmed_state`/`uc16_confirmed_state`） | 舊版改 `外部失敗` 仍收 → 新 verifier 全拒且拒收舊 `4d7323fe`；實機 `6c7b9be8` 兩項皆 `passed` | `read_file` 目視 `F15-after.png` 與 `UC-16.recovered-after.png`（皆顯示 `目前進度 外部成功，已調帳`）；`external_failed` 突變全拒 | - |
| **R2-Claude-3f (P2)** `UC-20.recovered` 未驗「已結案」與「報告已留存」 | `operations.mjs` + `run_operations.py`: 驗 `uc20_finding_closed = "UX4 合成缺失項目 · 中 · 已結案"`、`uc20_plan_report_issued` 含 `報告已留存` 且不含 `證據已封存`、精確 64-hex `uc20_board_report_sha` | 舊版 `證據已封存` 仍收 → 新 verifier 全拒且拒收舊 `4d7323fe`；實機 `6c7b9be8` `passed` | `read_file` 目視 `UC-20.recovered-after.png`（`已結案` 與 `報告 SHA-256 3ae38dd9...` 可見）；`still_sealed`/`finding_open` 突變全拒 | 計畫狀態列 `專案 · 報告已留存` 捲出 `-after.png` 視窗外，已由 DOM 斷言 `uc20_plan_report_issued` 核驗 |
| **R2-Claude-4 (P3)** 必要鍵宣稱「逐鍵綁定」與原件不符 | `operations.mjs` + `run_operations.py`: 補綁 `F01.approval_id`、`F02.isolated_id`、`F04.event_id`/`review_case_id`、`forms`/`F15` `preview_sha256`、`UC-20.entry.scope_sha256`、`midnight.payment_ids`、`UC-19.entry.staff_id`；移除 `forms.assessment_id` 必要鍵；另補 `UC-18.entry` `uc18_entry_scope` 檢查 | 實機 `6c7b9be8` `operations.json` 單鍵突變：**Finding 4 全部 9 鍵 `0` 未綁定**（`F01`/`F02`/`F04`/`forms`/`F15`/`UC-20.entry`/`midnight`/`UC-19.entry` 全數拋 `ValueError`）；23/23 第二輪單鍵與結果突變全拒 | `python3` 實機 `operations.json` 突變掃描：334/370 跨鍵綁定，另 36 鍵為唯讀版本／期間／中繼欄位 | **誠實聲明**：其餘 36 個唯讀版本／期間／中繼鍵（`period`、`dates`、`*_version`、`report_version_number`、`flow-standard.contract_id`、`F09.models`）僅檢核格式／存在，未宣稱跨鍵等值綁定 |

#### 63 項 `passed` 矩陣 `expected` → 對應 check 對照表（`6c7b9be8`／Run `52108078495`）

| ID | 矩陣 `expected` | DOM checks（`ITEM_CONTRACTS.required_dom_checks`） | 關鍵 HTTP／`original_ids` 核驗 |
| --- | --- | --- | --- |
| `KPI-valid_delivery_rate` | 同事件回執僅計一次，依本輪期間重算分母 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | 3 筆角色＋路徑契約；鍵：`metric`, `metric_version`, `source_version`, `period` |
| `KPI-automatic_reconciliation_rate` | 指標與當輪明細可互查。T 的對照條件為原結算批號 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | 3 筆角色＋路徑契約；鍵：`metric`, `metric_version`, `source_version`, `period` |
| `KPI-refund_completion_time` | 指標與當輪明細可互查。T 的對照條件為原退款 ID | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | 3 筆角色＋路徑契約；鍵：`metric`, `metric_version`, `source_version`, `period` |
| `KPI-service_cost_per_customer` | 指標與當輪明細可互查。T 的對照條件為含履約來源，缺核定成本 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | 3 筆角色＋路徑契約；鍵：`metric`, `metric_version`, `source_version`, `period` |
| `midnight` | 排他迄日與三筆收款相符 | `midnight:before:total`, `midnight:after:total`, `midnight:midnight:total`, `midnight:midnight:payment_ids`, `cost:sum`, `revenue:posted:3:total` | 3 筆角色＋路徑契約；鍵：`dates`, `approved_run_id`, `payment_ids`, `revenue_run_version` |
| `UC-21.entry` | 待辦只見授權原件 | `uc21_unknown_todo_visible`, `uc21_selected_delivery`, `uc21_selected_unknown` | 2 筆角色＋路徑契約；鍵：`unknown_delivery`, `delivery_version` |
| `UC-21.normal` | 交付 ID 與原件相符 | `uc21_original_delivery_matches`, `snapshot`, `uc21_kpi_unknown_resolution_receipt`, `uc21_kpi_refund_source_visible` | 3 筆角色＋路徑契約；鍵：`unknown_delivery`, `recovery_version`, `metric_version`, `kpi_refund_source_id` |
| `UC-21.exception` | unknown 查原仍未知 | `uc21_still_unknown_not_failed` | 1 筆角色＋路徑契約；鍵：`unknown_delivery`, `before_version`, `recovery_version` |
| `F20` | 查原及交接不重送，切角色不殘留 | `F20_original`, `F20_query_receipt`, `F20_handoff_receipt`, `F20_same_focus`, `F20_dual_scroll_restored`, `no_residual_recovery_rows_after_switch` | 5 筆角色＋路徑契約；鍵：`before_version`, `after_query_version`, `unknown_delivery`, `recovery_version` |
| `UC-21.recovered` | 查同一原鍵成功，不重送。另列退款 KPI，不能代替原交付。 | `uc21_return_same_row`, `uc21_return_focus_visible`, `uc21_return_scroll_restored`, `uc21_recoverable_original_id`, `uc21_recoverable_succeeded_state`, `uc21_recoverable_original_id_after`, `uc21_absent_from_unknown_queue`, `uc21_live_access_denied_zero_rows`, `uc21_kpi_unknown_resolution_receipt`, `uc21_kpi_refund_source_visible` | 3 筆角色＋路徑契約；鍵：`recoverable_delivery`, `before_version`, `recovery_version`, `metric_version`, `kpi_refund_source_id` |
| `flow-model` | 同甲原約接新約，模型事件到唯一受理 | `f03_suitability_detail`, `upgrade_effective`, `upgrade_contract_href`, `legendflow_sync`, `model_decision_inbox_visible`, `model_version_visible`, `model_bundle_visible`, `model_publication_visible`, `model_delivery_visible`, `customer_360_visible` | 8 筆角色＋路徑契約；鍵：`customer_id`, `customer_version`, `assessment_id`, `application_id`, `contract_id`, `decision_id` 等 14 鍵 |
| `flow-standard` | 甲同服務履約 35 分鐘 | `standard_customer`, `fulfillment_35_min`, `fulfillment_contract_service`, `cost_unavailable_no_invented_rate`, `standard_cost_drill_visible` | 4 筆角色＋路徑契約；鍵：`customer_id`, `customer_version`, `contract_id`, `case_id`, `case_version`, `contract_service_id` 等 8 鍵 |
| `F01` | service-agent-2 退回 support.draft，service-supervisor 指派 complaint，返回不搶焦點 | `F01_visible`, `F01_filter_preserved`, `F01_return_focus_scroll`, `F01_focus_during_loading`, `F01_user_focus`, `F01_draft`, `F01_returned`, `F01_assigned` | 11 筆角色＋路徑契約；鍵：`case_id`, `case_version`, `support_case_id`, `draft_id`, `draft_version`, `returned_version` 等 12 鍵 |
| `F02` | 隔離版無上架動作，新版待產品驗證 | `F02_visible`, `F02_quarantined`, `F02_v1_digest`, `F02_v2_digest`, `F02_v1_risk`, `F02_v2_risk`, `F02_v1_disclosure`, `F02_v2_disclosure`, `F02_pending_research`, `F02_pending_compliance`, `F02_approved`, `F02_paused`, `F02_listing_pending_research`, `F02_listing_pending_compliance`, `F02_listing_approved`, `F02_listing_paused` | 13 筆角色＋路徑契約；鍵：`catalog_id`, `isolated_id`, `version`, `F02_v1_sha256`, `F02_v2_sha256`, `F02_v1_disclosure` 等 15 鍵 |
| `F03` | 輸入甲 customer_id 後符合、排除及待確認分列 | `F03_visible`, `F03_eligible_visible`, `F03_exclusion_visible`, `F03_needs_review_visible` | 2 筆角色＋路徑契約；鍵：`assessment_id`, `customer_id`, `evaluation_version`, `eligible_model`, `excluded_model`, `needs_review_model` |
| `F04` | 衝突無法接手，補證案可退來源 | `F04_visible`, `F04_source`, `F04_cannot_take`, `F04_before`, `F04_after`, `F04_received_once`, `F04_event_visible`, `F04_assigned`, `F04_review`, `F04_review_href`, `F04_history` | 9 筆角色＋路徑契約；鍵：`conflict_decision`, `return_decision`, `version`, `conflict_sha256`, `event_id`, `before_pct` 等 12 鍵 |
| `X5` | 未凍結不可發布 | `x5_draft_visible`, `x5_v1_returned_visible`, `x5_stale_review_412_visible`, `x5_current_version`, `x5_freeze_label`, `x5_scope_pending_visible`, `x5_control_publication`, `x5_control_delivery`, `x5_draft_cannot_freeze`, `x5_zero_publication_for_draft`, `x5_zero_delivery_for_draft` | 9 筆角色＋路徑契約；鍵：`review_case_id`, `report_id`, `v1_version_id`, `v2_version_id`, `publication_id`, `delivery_id` 等 13 鍵 |
| `F09` | 模型月費 1200 且無改價權 | `F09_sales_plan_visible`, `F09_sales_queue_denied`, `F09_capacity`, `F09_sales_cannot_order`, `F09_no_disabled_purchase` | 4 筆角色＋路徑契約；鍵：`models`, `matching_version` |
| `F10` | 兩模型 2400，拒絕另案不影響原契約 | `F10_error_preserved`, `F10_input_kept`, `F10_new_app_progress_visible`, `F10_withdrawn_visible`, `F10_visible`, `F10_total_amount`, `F10_models_count`, `F10_models_visible`, `F10_contract_effective`, `F10_contract_href`, `F10_legendflow_sync`, `F10_preceding_contract` | 5 筆角色＋路徑契約；鍵：`application_id`, `withdrawn_application_id`, `contract_id`, `upgrade_contract_id`, `models`, `before_version` 等 9 鍵 |
| `F12` | 投組只綁乙，採納非成交 | `F12_contract_visible`, `F12_portfolio_visible`, `F12_member_report_visible`, `F12_history`, `F12_withdraw` | 2 筆角色＋路徑契約；鍵：`contract_id`, `portfolio_ref`, `workspace_version`, `authorization_version` |
| `F14` | 顧問履約與行政案件分開，投訴待獨立人 | `F14_visible`, `F14_internal_note_separated`, `F14_timeline_internal_separated`, `F14_inbound_visible`, `F14_response_draft`, `F14_handoff_visible` | 9 筆角色＋路徑契約；鍵：`evidence_id`, `source_id`, `response_draft_id`, `draft_version`, `after_note_version`, `support_case_id` 等 9 鍵 |
| `F21` | 同期間同版可回查，缺值不補零 | `snapshot`, `metric`, `source version`, `denominator`, `drill heading`, `destination heading`, `source route`, `return to F21`, `f21_denied_visible`, `no metrics or records after denial` | 5 筆角色＋路徑契約；鍵：`metric`, `metric_version`, `source_version`, `period` |
| `X4` | 拒絕案保留有效原約 | `x4_rejected_status`, `x4_original_effective`, `x4_service`, `x4_right`, `x4_decision`, `x4_not_terminated` | 3 筆角色＋路徑契約；鍵：`rejected_application_id`, `original_contract_id`, `application_version`, `contract_version`, `customer_id`, `entitlement_version` 等 7 鍵 |
| `forms` | 拒絕保留輸入，改正才可送 | `forms_blank_error`, `forms_format_error_preserved`, `forms_format_input_kept`, `forms_missing_recognition`, `forms_cross_field_input_kept`, `forms_corrected_preview_receipt`, `forms_f15_visible` | 4 筆角色＋路徑契約；鍵：`payment_id`, `preview_sha256`, `invoice_version`, `matching_version`, `handoff_id`, `invoice_line_id` 等 7 鍵 |
| `handoff` | 自核或失效皆拒絕 | `maker_cannot_self_approve_refund`, `checker_sees_approval_control`, `handoff_unauthorized_denied`, `handoff_stale_version_412_visible`, `handoff_complaint_section`, `handoff_complaint_queue` | 6 筆角色＋路徑契約；鍵：`pending_refund_id`, `refund_version`, `stale_recovery_id`, `stale_before_version`, `complaint_id`, `complaint_version` |
| `keyboard` | 焦點可見且不搶回 | `keyboard_tab_order_recorded`, `keyboard_after_query_return_ok`, `keyboard_return_focus_visible` | 4 筆角色＋路徑契約；鍵：`case_id`, `before_version`, `after_query_version`, `recovery_version` |
| `UC-15.entry` | 原發票連到原約 | `uc15_contract_link_visible`, `uc15_contract_operator_reads_effective` | 3 筆角色＋路徑契約；鍵：`payment_id`, `contract_id`, `contract_version` |
| `UC-15.normal` | 36000 減費 720 等於 35280 | `uc15_gross_36000`, `uc15_fee_720`, `uc15_net_35280` | 1 筆角色＋路徑契約；鍵：`payment_id`, `invoice_version` |
| `UC-15.exception` | 未配對 1200 留待處理 | `uc15_unmatched_discrepancy`, `uc15_unmatched_source_id`, `uc15_unmatched_source_state` | 1 筆角色＋路徑契約；鍵：`reconciliation_id`, `reconciliation_version` |
| `UC-15.return` | 退回保留原批次 | `uc15_original_source`, `uc15_returned_recorded`, `uc15_returned_evidence` | 2 筆角色＋路徑契約；鍵：`reconciliation_id`, `before_version`, `reconciliation_version`, `review_evidence_id` |
| `UC-15.recovered` | 查得到原認列與結帳期間 | `uc15_trace_recognition_run`, `uc15_revenue_run_posted`, `uc15_revenue_run_manifest_sha`, `uc15_period_close_visible`, `uc15_accounting_export_id`, `uc15_accounting_export_balanced`, `uc15_accounting_export_sha`, `uc15_f21_reconciliation_detail_visible`, `uc15_f21_settlement_source_visible` | 7 筆角色＋路徑契約；鍵：`payment_id`, `recognition_id`, `settlement_import_id`, `revenue_run_id`, `revenue_run_version`, `revenue_manifest_sha256` 等 10 鍵 |
| `F08` | 原款扣費後與入帳相符，未配對獨立列 | `F08_visible`, `F08_trace_recognition_run`, `F08_trace_amounts`, `uc15_original_source`, `uc15_returned_recorded`, `uc15_returned_evidence`, `F08_revenue_visible` | 7 筆角色＋路徑契約；鍵：`reconciliation_id`, `review_evidence_id`, `checker_id`, `before_version`, `reconciliation_version`, `payment_id` 等 10 鍵 |
| `UC-16.entry` | 原付款與服務一致 | `uc16_payment_visible`, `uc16_contract_visible`, `uc16_service_line_visible` | 1 筆角色＋路徑契約；鍵：`payment_id`, `contract_id`, `invoice_line_id`, `invoice_version` |
| `UC-16.normal` | 試算摘要綁待核案且不可自核 | `uc16_maker_cannot_self_approve`, `uc16_approved_state` | 2 筆角色＋路徑契約；鍵：`refund_id`, `before_version`, `refund_version` |
| `UC-16.exception` | 原案只送一次 | `uc16_timeout_unknown`, `uc16_no_resubmit_button` | 3 筆角色＋路徑契約；鍵：`payment_id`, `refund_id`, `before_version`, `refund_version` |
| `UC-16.return` | 交接沿用同一查詢鍵 | `uc16_same_lookup_key_after_handoff` | 3 筆角色＋路徑契約；鍵：`refund_id`, `lookup_key_sha256`, `before_version`, `after_query_version`, `recovery_version` |
| `UC-21.return` | 交接有責任人且不重送 | `uc21_refund_id_preserved`, `uc21_handoff_role`, `uc21_lookup_timeline_entry`, `uc21_handoff_timeline_entry`, `uc21_return_no_resubmit` | 1 筆角色＋路徑契約；鍵：`refund_id`, `recovery_version` |
| `UC-16.recovered` | 同筆確認只入帳一次 | `uc16_confirmed_state`, `uc16_journal_visible`, `uc16_receipt_visible`, `uc16_single_journal_entry` | 1 筆角色＋路徑契約；鍵：`refund_id`, `journal_id`, `receipt_id`, `refund_version` |
| `F15` | 原案已確認，待核案僅異人可核決 | `F15_visible`, `F15_confirmed_state`, `F15_journal_visible`, `forms_corrected_preview_receipt` | 3 筆角色＋路徑契約；鍵：`payment_id`, `refund_id`, `journal_id`, `pending_id`, `invoice_version`, `refund_version` 等 9 鍵 |
| `UC-18.entry` | 送審版與用途可查 | `uc18_material_submitted`, `uc18_sha_visible`, `uc18_entry_scope` | 1 筆角色＋路徑契約；鍵：`material_id`, `version`, `revision_sha256` |
| `UC-18.return` | 修訂建立新摘要 | `uc18_returned_state`, `uc18_v2_visible`, `uc18_v2_submitted` | 6 筆角色＋路徑契約；鍵：`material_id`, `before_version`, `after_return_version`, `after_revise_version`, `material_version`, `revised_revision` 等 8 鍵 |
| `UC-18.exception` | 越用途被拒 | `uc18_pending_status`, `uc18_pending_scope`, `uc18_pending_sha`, `uc18_no_usage`, `uc18_marketing_cannot_decide`, `uc18_no_receipt` | 1 筆角色＋路徑契約；鍵：`material_id`, `version`, `revision_sha256` |
| `UC-18.normal` | 僅核准用途可留回執 | `uc18_approved_saved`, `uc18_use_recorded` | 5 筆角色＋路徑契約；鍵：`material_id`, `before_version`, `after_approve_version`, `material_version`, `approved_revision`, `approved_revision_sha256` 等 9 鍵 |
| `UC-18.recovered` | 獨立再核且重放不重計 | `uc18_recovered_history`, `uc18_replay_denied`, `uc18_use_id`, `uc18_use_sha`, `uc18_use_scope` | 3 筆角色＋路徑契約；鍵：`material_id`, `version`, `approved_revision_sha256`, `use_id`, `reviewer_id`, `creator_id` |
| `UC-20.entry` | 核定範圍內才可選樣 | `audit_plans_heading`, `uc20_scope_sha256`, `uc20_scope_approved`, `uc20_scope_target`, `uc20_sample_in_scope` | 2 筆角色＋路徑契約；鍵：`audit_plan_id`, `scope_sha256`, `scope_aggregate_id`, `approval_actor_id`, `approval_at`, `approval_note` 等 8 鍵 |
| `UC-20.normal` | 封包摘要固定 | `audit_plans_heading`, `uc20_evidence_pack_sha` | 2 筆角色＋路徑契約；鍵：`audit_plan_id`, `finding_id`, `evidence_pack_sha256`, `before_version`, `after_workpaper_version`, `version` |
| `UC-20.exception` | 受查人不能核結 | `uc20_owner_cannot_close_finding`, `uc20_remediation_submitted` | 1 筆角色＋路徑契約；鍵：`audit_plan_id`, `finding_id`, `before_version`, `version` |
| `UC-20.return` | 改善有責任人 | `audit_plans_heading`, `uc20_finding_returned`, `uc20_finding_owner` | 1 筆角色＋路徑契約；鍵：`audit_plan_id`, `finding_id`, `before_version`, `version` |
| `UC-20.recovered` | 獨立複核後可查報告 | `audit_plans_heading`, `uc20_finding_closed`, `uc20_plan_report_issued`, `uc20_board_report_sha` | 3 筆角色＋路徑契約；鍵：`audit_plan_id`, `finding_id`, `before_version`, `after_remediation_version`, `after_review_version`, `report_sha256` 等 8 鍵 |
| `F18` | 封包可查，受查人不得核結 | `audit_plans_heading`, `F18_event`, `F18_paper`, `F18_report`, `F18_reviewed_report` | 3 筆角色＋路徑契約；鍵：`audit_plan_id`, `version`, `sample_id`, `event_id`, `report_sha256`, `evidence_pack_sha256` |
| `UC-19.entry` | 簽署人資格有起迄 | `uc19_people_visible`, `uc19_signer_id_visible`, `uc19_signer_roles_visible`, `uc19_review_due_visible`, `uc19_qual_effective_visible`, `uc19_qual_valid_until` | 2 筆角色＋路徑契約；鍵：`staff_id`, `qualification_change_id`, `qualification_effective_at`, `qualification_valid_until`, `review_due_at`, `policy_version` 等 7 鍵 |
| `UC-19.normal` | 交易申報可追溯 | `uc19_trade_submitted` | 3 筆角色＋路徑契約；鍵：`staff_id`, `change_id`, `period`, `before_staff_revision`, `people_version`, `change_version` 等 7 鍵 |
| `UC-19.recovered` | 異人核准後依現權讀取 | `uc19_compliance_supervisor_view`, `uc19_independent_approved`, `uc19_hr_supervisor_view`, `uc19_hr_sees_approved` | 3 筆角色＋路徑契約；鍵：`staff_id`, `change_id`, `before_staff_revision`, `before_change_revision`, `change_version`, `people_version` |
| `UC-17.entry` | 轉介連原付款 | `uc17_referral_received`, `uc17_case_links_payment` | 3 筆角色＋路徑契約；鍵：`aml_case_id`, `payment_id`, `aml_version` |
| `UC-17.normal` | 專責可查附件 | `uc17_edd_recorded`, `uc17_restricted_evidence_id`, `uc17_restricted_evidence_preview` | 1 筆角色＋路徑契約；鍵：`aml_case_id`, `payment_id`, `before_version`, `aml_version`, `restricted_evidence_id`, `restricted_evidence_preview` |
| `UC-17.exception` | 一般人不可讀內文 | `uc17_sales_denied_case` | 3 筆角色＋路徑契約；鍵：`aml_case_id`, `payment_id`, `case_version` |
| `UC-17.return` | 補調查留主管理由 | `uc17_escalate_recorded`, `uc17_return_reason_visible` | 2 筆角色＋路徑契約；鍵：`aml_case_id`, `payment_id`, `before_version`, `after_escalate_version`, `case_version` |
| `UC-17.recovered` | 一般介面只有中性結果 | `uc17_re_escalate_recorded`, `uc17_neutral_status_only`, `uc17_no_restricted_note_leak` | 3 筆角色＋路徑契約；鍵：`aml_case_id`, `payment_id`, `before_version`, `after_escalate_version`, `case_version` |
| `F16` | 付款轉介只向專責揭露 | `aml_restricted_heading`, `F16_payment`, `F16_supervisor_case`, `sales_neutral_panel`, `F16_no_attachments` | 4 筆角色＋路徑契約；鍵：`referred_payment_id`, `aml_case_id`, `aml_version` |
| `flow-private` | 乙原授權連同一事件及收件人 | `advisor_sees_portfolio`, `supervisor_sees_portfolio`, `private_auth_history_visible`, `private_adoption_not_execution`, `member_a_isolated`, `private_version_visible`, `private_bundle_visible`, `private_delivery_visible` | 6 筆角色＋路徑契約；鍵：`contract_id`, `portfolio_ref`, `authorization_id`, `authorization_version`, `workspace_version`, `report_version_id` 等 10 鍵 |
| `X2` | 甲及撤權後原受派人無權 | `x2_member_a_empty`, `x2_member_b_has_contract`, `x2_withdrawal_confirmed`, `x2_advisor_revoked`, `x2_supervisor_revoked` | 4 筆角色＋路徑契約；鍵：`contract_id`, `authorization_id`, `before_version`, `workspace_version`, `policy_sha256` |
| `F17` | 送審中不可套用未核用途 | `F17_policy_heading`, `F17_policy_tbd`, `F17_dedicated_member_portfolio`, `F17_reviewed_policy`, `F17_maker`, `F17_checker` | 2 筆角色＋路徑契約；鍵：`material_id`, `policy_version`, `policy_revision_sha256`, `material_version`, `use_id`, `policy_revision` 等 9 鍵 |
| `X6` | 查原時撤權不得殘留 | `x6_sign_disabled`, `x6_return_same_row`, `x6_revoked_alert`, `x6_original_id`, `x6_return_focus_visible`, `x6_return_collapsed`, `x6_single_lookup_post`, `x6_no_residual_actions`, `x6_no_m07_panels`, `x6_kpi_no_drill`, `x6_no_residual_rows`, `x6_no_residual_facts`, `x6_version_denied`, `x6_kpi_denied`, `x6_reviewer_sees_pending`, `x6_reviewer_original_id` | 5 筆角色＋路徑契約；鍵：`before_version`, `signature_id`, `report_version_id`, `report_version_number` |

### §0.7 Claude PR #625 審查退修逐項核對（舊版 `9107f67f`/`a8570091` → 新版 `4d7323fe`）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `9107f67f`/`a8570091` 重現 → 修正版 `4d7323fe` 結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **Claude-1 (P1)** `F08` 實機查錯認列批次（誤取 `midnight` 批次） | `operations.mjs`: `F08` 改由同付款 `trace.recognitions`（`recognition_id=finance.recognition`）取 `run_id` 後查批次並記錄 `F08_trace_recognition_run`；`run_operations.py`: `ITEM_CONTRACTS["F08"]` 新增 `F08_trace_recognition_run`、`recognition_id` 必要鍵（移出無觀測來源的 `settlement_import_id`），綁定 `F08` 與 `UC-15.recovered` 同批次並拒 `midnight` 批次 | 舊版 `a8570091`（產物 `17966106684`）：`F08` 付款 `9d248766` 追溯顯示 `7b09b4be-...`，卻查 `midnight` 的 `31be0703-...` 並判 `passed` → 新版 `4d7323fe`（Run `52098270278`）：`F08` 與 `UC-15.recovered` 皆查回同付款追溯批次 `dea945d2-a1bb-4a85-a91c-f77a3aa8da21`（`34285.71 TWD`，計算 SHA-256 `b223dd5c...`）；歷史 `a8570091` 原件遭新 verifier 拒收 | `python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v`（exit `0`）；hosted [`52098270278`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52098270278)／1（`F08-trace-recognition.png`、`F08-after.png`、`UC-15.recovered-trace-recognition.png`、`UC-15.recovered-revenue-run.png`） | 保留歷史 `a8570091` 原件不回填；母卡驗收仍 `pending` |
| **Claude-2a (P1)** `UC-15.exception` 只驗「差異」標題且缺列退點第一列 | `operations.mjs`: 鎖定同列 `unmatched_settlement`、`0 TWD`、`1200 TWD`、`open` 與來源 ID，無該列不得退選；`run_operations.py`: `ITEM_CONTRACTS["UC-15.exception"]` 新增 `uc15_unmatched_source_id`、`uc15_unmatched_source_state` 與精確欄位核驗 | 舊版接受 `9999 TWD`／`resolved` 或僅含「差異」標題 → 新版 `dispatchItem` 與 verifier 全數拒收；實機 `4d7323fe` `UC-15.exception` `passed`（差異 `9b5afc01-d07f-4f21-a100-bccd3d23c4b2`） | `node --test` + `unittest` + hosted `52098270278`（`UC-15.exception-after.png`） | - |
| **Claude-2b (P1)** `F03` 整區查字誤中「歷次評估」；`a7f90b69` selector 修正 | `operations.mjs`: 改對模型組合比較表逐列綁定模型名稱、狀態與原因；Commit A2 `4d7323fe` 將 `has: locator("caption", ...)` 修正為 `compareTable = matchingSection.locator("table").filter({ hasText: "模型組合比較" })`；`run_operations.py`: 逐列斷言綁定 `original_ids` | 舊版 `a8570091` 把待確認列改符合資格仍收；過渡版 `a7f90b69`（Run `52092207613`）因 `caption` selector 誤判 `F03` 失敗 → 新版 `4d7323fe` 實機 `F03` `passed`（`低風險模型`/`跨境模型`/`待確認模型`） | `node --test` + hosted `52098270278`（`F03-after.png`） | - |
| **Claude-2c/2d (P1)** `flow-model` `upgrade_effective`/`decision_id`、`UC-16.entry` 服務列、`UC-21.recovered` 退款來源 | `operations.mjs` + `run_operations.py`: `flow-model` 綁 `upgrade_effective: "已生效"`、`upgrade_contract_href: "#/contracts/<id>"` 與 `model_decision_inbox_visible`（含 `decision_event_id`）；`UC-16.entry` 新增 `uc16_contract_visible` 與 `uc16_service_line_visible`（含 `invoice_line_id` + `34285.71 TWD`）；`UC-21.normal`/`UC-21.recovered` 新增 `uc21_kpi_refund_source_visible`（含 `kpi_refund_source_id`） | 舊版只找「生效」／「決策」／付款 ID／KPI 標題 → 新版逐值綁定；實機 `4d7323fe` 三項皆 `passed` | `node --test` + `unittest` + hosted `52098270278` | - |
| **Claude-3 (P1)** 89 項 `required_dom_checks` 仍可自報 `expected=actual` | `run_operations.py`: 新增 `_validate_kpi_dom_checks`、`_validate_neutral_aml_dom` 與全 89 項 `required_dom_checks` 固定預期值／`original_ids` 綁定；Commit A2 `4d7323fe` 補 `get_dom_all`／`require_all_contains`（多筆同名如 `drill heading`、`audit_plans_heading` 逐筆全驗）及 `require_actual_contains`（次要識別碼必含於 `actual`）；`test_receipt.py`: 新增逐 check 突變迴圈回歸 | 舊版 `a8570091` 可單改 `X6`/`X2`/`UC-17`/`UC-20`/`UC-21`/`midnight`/KPI/F21/flows/F10/F14/F15/handoff/UC-19 `expected=actual` 仍收 → 新版 **`306/306` DOM 突變迴圈全拒**；過渡版 `a7f90b69` `validation_failed` 已於 `4d7323fe` 消除（`stage: closed`） | `node --test` `62/62`、`unittest` `37/37` + `7/7`（exit `0`）；Commit A2 重複出現／次要識別碼負例全拒 | - |
| **Claude-4 (P2)** `original_ids` 缺觀測來源 | `operations.mjs` + `run_operations.py`: `UC-15.recovered.recognition_id` 綁定同付款追溯表；`F08`、`UC-15.normal/exception`、`flow-model`、`flow-private`、`X4`、`F16` 逐鍵綁定 HTTP 回應或可見 DOM，無觀測來源鍵（如 `F08` 舊 `settlement_import_id`）移出必要鍵並於契約對齊 | 舊版 `UC-15.recovered.recognition_id` 可任意換 UUID 仍收 → 新版綁追溯表與 HTTP/DOM 實值拒收錯值 | `unittest` + hosted `52098270278` | - |
| **Claude-5 (P2)** `F08` 與 `UC-15.recovered` 截圖未拍到目標結果 | `operations.mjs`: 捲動至目標後截圖並補齊 extra 截圖：`F08` 補 `F08-trace-recognition.png`、`F08-check-resolution.png`、`F08-after.png`（顯示批次標題與摘要）；`UC-15.recovered` 補 `UC-15.recovered-trace-recognition.png`、`UC-15.recovered-revenue-run.png`、`UC-15.recovered-period-close.png`、`UC-15.recovered-accounting-export.png`、`UC-15.recovered-period.png`、`UC-15.recovered-after.png`（顯示來源明細下鑽） | 舊版 `F08-after.png` 停在輸入框、`UC-15.recovered-after.png` 看不到下鑽與月結／匯出 → 新版 **`4d7323fe` 全部 9 張 PNG 經 `read_file` 目視確認**：追溯表與批次頁皆顯示 `dea945d2-...`（`34285.71 TWD`）、覆核頁顯示 `resolved`、月結列含 `dea945d2` 與 `75f5631e`、會計匯出顯示 `34285.71 TWD / 34285.71 TWD` 與 `export_sha256`、KPI 下鑽顯示 `settlement_import d25953ba` | `read_file` 目視檢核 `/tmp/ux4-dev9-antigravity-4d7323fe/rem/evidence/{F08,UC-15.recovered}*.png`；293 張 PNG 雜湊核驗通過 | 人工視覺複審標記 `visual_review_required: true` 保留 |
| **Claude-6 (P3)** `remaining README` 執行視窗空白（及 prototype `coverage_sha256` `None`） | `tools/ux4-uat-remaining-windows/README.md` 與 `tools/ux4-uat-prototype-windows/README.md`: 補齊 `started_utc` → `ended_utc`（本輪 `4d7323fe` 及歷史 `a8570091`）與正確 `coverage_sha256` | 舊版 `remaining README` 顯示空白 `→`、`prototype README` 顯示 `None` → 新版皆為實測完整值 | 兩份 README 與對應 receipt JSON 逐欄位核對 | - |

### 既有歷史證據保留（不得覆寫或回填）

- **前輪 DEV-9 `4d7323fe1dff27e94b4bc9dff60ca22c20a150af`（README-only `915277d8322036cd4baa2da23e6bacfeda0ef626`，Claude PR #625 第二輪退修前版）**：
  - `remaining-all` Run [`52098270278`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52098270278)／1，產物 `17974170752`（`21206618` bytes，ZIP SHA-256 `418e9891ddd93e2de5bbe66fe50bd335c6bb352e8a0719e1964af4a7d7989784`，`run_id` `a22f4ddc-1b6e-4cb0-83d3-9678aa30bfdc`，視窗 `2026-12-27T11:43:36.087157+00:00` → `2026-12-27T11:46:09.017101+00:00`，收據 `54c1cc502f70de2fe19dea1f55b876f7f398474de24d088ca7ce5800d17a5ca4`，`operations.json` `64d2982126a9bd11481bbde3fc9d20c49c266185f038411c90a944e1ecc27d31`）：原記 `passed: 63`、`failed: 1`、`not_run: 25`（293 PNG，755/755 HTTP 帶 `role`；`UC-19.entry`/`UC-17.normal`/`UC-21.return`/`UC-20.*`/`F10`/`F15`/`UC-16.recovered`/`UC-18.entry` 等 10 項皆已被本輪新 verifier 拒收）。
  - `prototype-all` Run [`52098270134`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52098270134)／1，產物 `17972298744`（`6466` bytes，ZIP SHA-256 `9500180d58fa77258b2084f301fff7d3b791e196c2fb802157448471e1493598`，`run_id` `a474619f-970d-44ad-9b2b-86df220d788b`，收據 `766dcd5c2e9da5f34c1d311a531ff857b1ec72fbe41160618387e7323670e5c2`，`coverage_sha256` `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`）：`passed: 0`、`failed: 0`、`not_run: 231`。

- **前輪 DEV-9 過渡版 `a7f90b69e640bf3964220a4a22a2f35bcab7b04c`（PR #625 審查退修初版，僅供診斷不併入對帳）**：
  - `remaining-all` Run [`52092207613`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52092207613)／1，產物 `17970878479`（`21113240` bytes，ZIP SHA-256 `00189abcd801d28aa69e80b3b0eded827d9d7e1cf0d41c3d686a1bb4247c8094`，`run_id` `67e23326-c80f-4240-9f29-c8e0bd8686d1`，視窗 `2026-12-27T10:49:41.811216+00:00` → `2026-12-27T10:52:06.987045+00:00`）：`stage: validation_failed`（`F03` `caption` selector 與 `run_operations.py` 多筆同名／次要識別碼檢查問題，已於 `4d7323fe` 修正）。
  - `prototype-all` Run [`52092207572`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52092207572)／1，產物 `17971498415`（`6459` bytes，ZIP SHA-256 `0a99a1085d51f8d3a79a5061a505b328fee380cd8fa16c106bee0f0591f4359b`）：`passed: 0`、`failed: 0`、`not_run: 231`。
- **前輪 DEV-9 `a85700919c8aac0dc1518b9589859e2e9f8946c0`（README-only `9107f67f2e310ebc392e5137d2c60d210d244733`，Claude PR #625 審查退修前版）**：
  - `remaining-all` Run [`52080771258`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52080771258)／1，產物 `17966106684`（`20870052` bytes，ZIP SHA-256 `349dfa2009b8de6a1d456bd264638c4ec01ff829173fb2d072011db4f09cc11c`，`run_id` `a34d2938-06d8-4e04-9f75-d3e6fd5ea537`，實際執行視窗 `2026-12-27T08:52:52.478800+00:00` → `2026-12-27T08:55:03.467883+00:00`，收據 `ebc3ab02e8e51f5d925a14e6a3e15382f9afa9b8cdecfc480d5a92325509e520`）：原記 `passed: 63`、`failed: 1`、`not_run: 25`（288 PNG，754/754 HTTP 帶 `role`；`F08` 等已被本輪強化後 verifier 拒收）。
  - `prototype-all` Run [`52080771201`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52080771201)／1，產物 `17965348448`（`6464` bytes，ZIP SHA-256 `6c3078c8b5a008c7cf5e6ad7d34959ea4eeb741ecad4c6fbe3f7e5b813bc44c9`，視窗 `2026-12-27T08:50:57.919246+00:00` → `2026-12-27T08:51:00.455330+00:00`，收據 `eff5f1b8d00402e7b554540b3b680063f03e8ea790672c3f1f544f00df729026`，`coverage_sha256` `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`）：`passed: 0`、`failed: 0`、`not_run: 231`。

- **前輪 DEV-9 `908204b7cd1d4820f5196dbf18fab9e74bb53949`（R5 中間診斷版）**：
  - `remaining-all` Run [`52074165493`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52074165493)／1，產物 `17963676185`：`passed: 62`、`failed: 2`（`F13`, `UC-15.recovered`）、`not_run: 25`（收據 `e74cdfac21ffe85165da7cea00b54dc1e54c65f4724931f0c89f053c8a95e267`）。
  - `prototype-all` Run [`52074165497`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52074165497)／1，產物 `17962792946`：`passed: 0`、`failed: 0`、`not_run: 231`（收據 `2b84790911b06a1fd7339b469ebfef840bea949b33de047ae69a614b39c3a715`）。
- **前輪 DEV-9 R4 `8522d1256cf66eaec225e2149b11992428abd7b0`（README-only `f8b1bb6b034f4338f7e113e733bf95d9fdb3aa96`）**：
  - `remaining-all` Run [`52023099863`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52023099863)／1，產物 `17941777185`（`18017009` bytes，ZIP SHA-256 `7b2f0b751da0295614c3cbf4ebef16d34e961701939892c3cde0855be768ae22`，收據 `4c430585f95d0af43a0708d6b8778953b942b436fd6837fbd5e882475eb515ae`，`operations.json` `ec38e832c09fc6baea8cdab7c4468ce0f66602fc8a5c335caa1ab693122426c3`）：`passed: 72`、`failed: 0`、`not_run: 17`（250 PNG，535/535 HTTP 帶 `role`）。
  - `prototype-all` Run [`52023099913`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52023099913)／1，產物 `17942042485`（`6465` bytes，ZIP SHA-256 `c25f25b5dc6b023d736060b918f0f8b2f1adbd2bd222cc6849bb81eea14bc65e`，收據 `7118a5a6839b5bda93bc7083fa824aafa615a3c5e117543a0d8039d1aab90681`）：`passed: 0`、`failed: 0`、`not_run: 231`。
- **前輪 DEV-9 R3 `a6b3a8ebec74b0d95537b202e8866f13a80a713a`（README-only `905cd9c695df31a2cce439dc70e6b5cf68714d85`）與過渡 Commit A1 `df51a637a2f273a1b84788a84416fa245ba0522e`**：
  - R3 `remaining-all` Run [`52011656194`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52011656194)／1，產物 `17936393794`（`18186837` bytes，ZIP SHA-256 `da0528f4c90b57bc9be496febd78b044a6e15485ee6f244fb2b3204cdc3e3629`，收據 `e8bed4906e7313283ac060cd809673602e40eea851c20d62a6cc8cbb05ad8a18`，`operations.json` `4b7d8e8f8c20c11fb195c952485294f1d625cf76ac92c50770d2c75159521d14`）：`passed: 71`、`failed: 0`、`not_run: 18`（250 PNG，532/532 HTTP 帶 `role`；R4 強化後全包核驗會拒收 `a6b3a8eb` 的 `UC-16.exception` 角色競態與 `UC-20` `"SHA-256"` 字面值）
  - R3 `prototype-all` Run [`52011656214`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52011656214)／1，產物 `17937415772`（`6460` bytes，ZIP SHA-256 `113aba2b34f0d20377eeeb2fa70d80cfd8c79d5462db32e3896bfb96de23de04`，收據 `27061d8540cbf91f0a7f76dfc5313949de45a727a859cb9962e13d4401e8e322`）：`passed: 0`、`failed: 0`、`not_run: 231`
  - 過渡 Commit A1 `df51a637a2f273a1b84788a84416fa245ba0522e`：`remaining-all` Run [`52020446454`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52020446454)／1（產物 `17941266053`，`71 passed / 1 failed (UC-21.recovered) / 17 not_run`）暴露新增通過的 `UC-15.return` `POST /resolution` 會於 `UC-21.recovered` 前觸發 `world.tick()`；`prototype-all` Run [`52020446786`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52020446786)／1（產物 `17940769475`，`6460` bytes）。已於 `8522d125` 修正執行順序並重收雙批次。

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

## §0.7 Codex2 R4 退修逐項核對（舊版 `905cd9c6`/`a6b3a8eb` 重現 → 新版 `8522d125` 補修與驗證）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `905cd9c6`/`a6b3a8eb` 重現 → 修正版 `8522d125` 結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **R4-1 (`X9`)** 跨租戶第二租戶合成身分與獨立回應綁定 | `run_operations.py`: 新增 `SECOND_TENANT_IDENTITY_RE`（`^tenant-(?:[2-9]\|[1-9]\d+)(?:-[a-z][a-z0-9-]{0,40})?$`），非 `X9` 項目仍嚴格限 `VALID_SYNTHETIC_ROLES`；`X9` 要求 `cross_tenant_identity` 符合該規則、不在 `VALID_SYNTHETIC_ROLES`、存在於 `roles_used`，且本租戶 `sales`（403/404）與第二租戶（404）綁定兩筆不同索引的獨立回應；`not_run` 亦拒收偽造 `cross_tenant_identity`。`operations.mjs`: `secondTenantOpt` 同步該規則與 `!VALID_SYNTHETIC_ROLES.has(...)`，並同步 `validateRemainingBundle` | R4-1A（`X9` `roles_used.append('tenant-2')`）：舊版誤報 `ValueError: invalid synthetic role(s) in roles_used: ['tenant-2']` → 修正版接受合法第二租戶 `tenant-2`；R4-1B（`cross_tenant_identity='sales'`＋彈出最後一筆回應）：舊版誤報 `89 passed` → 修正版拋 `ValueError` 拒收（同租戶／單筆回應／非 `X9` 混入 `tenant-2` 皆拒） | `node --test tools/ux4-uat-remaining-windows/test_operations.mjs`（`35/35 pass`，exit `0`）；`unittest` `test_r4_js_fields_round_trip`、`test_r4_x9_x10_role_and_business_value_negatives`（`16/16 OK`，exit `0`） | 合成環境僅具單一租戶身分，`X9` 維持誠實 `not_run`（另驗 `qa/test_ux_v4_aml.py`） |
| **R4-2** 逐回應 `role`/`body_fields`/業務值契約、無競態角色捕捉、`UC-16.exception`、`UC-20` 64-hex SHA、`X10` 雙控完整路徑 | `operations.mjs`: 於 `page.on("response")` 直接從 `Authorization: Bearer synthetic-<role>` 讀取真實角色（消弭角色切換競態，fallback `currentRole`）；`UC-16.exception` 先 `await observeJson(..., POST /execution, 202)` 再切 `finance-operator`；`UC-20.normal`/`recovered` 驗證完整 64-hex `evidence_pack.sha256` 與 `report_sha256`；`X10` 若 `draftDetails.count() === 0` 誠實回 `not_run` 且要求 `v2RuleVersion >= 2`；`EXECUTION_ORDER` 將 `UC-21.entry..recovered` 排在 `UC-15.entry..recovered` 之前，避免 `UC-15.return` `POST /resolution` 於 `UC-21.recovered` 前觸發 `world.tick()`。`run_operations.py`: 89 項 `required_http` 逐條綁定 `role`（及適用 `body_fields`），移除寬鬆無角色 `X9` `extra_expected_4xx`，缺 `role_from_id_key` 必回 `False`；新增 `_validate_x10_dual_control`（依序 `draft` `sales-supervisor` → `simulate` `sales-supervisor` → `approve` `sales-supervisor-2`、同 `number >= 2` 吻合 `rule_version`、合法 `if_match`、`x10_v2_approved_visible`）與 `_validate_business_dom_values`；`receipts` 必含 `receipts_audit_pack_sha` | R4-2A（`17936393794.zip` `UC-15.entry` 全改 `role='marketing'`）：舊版 `71 passed` → 修正版於 `8522d125` 產物拋 `ValueError: UC-15.entry: passed item has unexpected/unapproved 4xx ... -> 403`；R4-2B（`UC-15.normal` DOM 全改 `'0'`）：舊版 `71 passed` → 修正版拋 `ValueError: expected one ordered TWD gross, fee and net settlement`；`UC-16.exception` `POST /execution 202` 改 `role='finance-operator'` 亦遭拒；歷史 `17936393794.zip` 全包核驗遭拒（檢出 `a6b3a8eb` 角色競態與 `UC-20` `"SHA-256"` 字面值） | hosted `52023099863`（`72 passed / 0 failed / 17 not_run`，`535/535` HTTP 帶 `role`；`UC-15.return`、`UC-21.recovered` 皆 `passed`，`UC-16.exception` `POST /execution 202` `role='refund-service'`，`UC-15.normal` 實測 `36000/720/35280 TWD`）；3 組 R4-2 變異 probe 皆拒 | `17 not_run` 保留未跑；母卡驗收仍 `pending` |
| **R4-3 與 12/27 欄位反例增補** 精確列／欄 DOM 萃取、移除全頁 `includes`/自比/替代欄位、`dispatchItem` 直通 Python | 整合 `12/27` 增補（`00-previous.patch`、`01-repro.patch`、`02-fix.patch`）：`UC-15` 金額與幣別精度（`36000`/`720`/`35280 TWD`）、`X10` v1/v2 分母、`flow-sales` 欄名、`flow-control` 同列原受領人 ID 與負向沖回金額改從指定列／欄精確萃取；補上 `UC-15.return`（`returnReconciliation`）；`test_operations.mjs` 將完整 `dispatchItem` 產物輸出至 `UX4_R4_EXPORT_FILE` 直交 Python `ro._validate_item` 核驗 | 舊版 `905cd9c6`＋前輪提案仍接受 JS `13` 組與 Python `19` 組欄位錯值 → 修正版全數拒收，JS `35/35 pass`、Python `16/16 OK`（含 `X9`、`UC-15.normal`、`X10`、`flow-sales`、`flow-control` 正式 `dispatchItem` 產物往返驗證與 `17936393794.zip` `UC-15.normal` 8 項變異拒收） | `UX4_R4_OPERATIONS_ZIP=.../17936393794.zip python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v`（`16/16 OK`，exit `0`）；`node --test`（`35/35 pass`，exit `0`） | `flow-sales`、`flow-control`、`X10` 合成環境缺成熟分母／獎金沖回明細，仍誠實 `not_run` |
| **R4-4 (原型)** 原型斷言 `expected` 綁定 | `run_prototype.py`: 收緊 `frame_transition_occurred`、`independent_transition_distinct`、`node_id_valid`、`source_frame_matches_map`、`source_node_matches_map` 之 `expected` 一致性檢查；`test_receipt.py` 增 5 項負例 | 竄改上述 5 項斷言之 `expected` 皆拋 `ValueError` 拒收 | `python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v`（`8/8 OK`，exit `0`）；hosted [`52023099913`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52023099913)／1（`231 not_run`） | **無授權 Figma 工作階段**，`231` 項維持 `not_run`（`MockCdpServer` 不代表真實 Figma 通過） |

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
| 89 項剩餘產品操作與 231 項原型導覽逐 ID 有正式收證路徑 | `remaining-all` (`52108078495`, 89 項) + `prototype-all` (`52108078302`, 231 項) + CDP 實作與 MockCdpServer 測試 |
| 390 項矩陣逐項對帳且缺項與重複項不得算通過 | 下方 `--reconcile-matrix --runner-sha 6c7b9be8... --require-complete-390`：`total=390, missing=0`；負例拒缺項、重複、裸 JSON 與錯版拼接 |
| 產品 SHA 與工具 SHA 分列且混輪與錯版收據必須拒絕 | `product_sha: 7253c900...`、`tool_sha: 6d0f8743...`、`runner_sha: 6c7b9be8...`；混輪／錯版／未綁定 `runner_sha` 負例全數拒收 |
| 通過項目有可見畫面斷言與角色及版本及請求結果及截圖摘要 | 嚴格核驗強制顯式 `kind="dom"`、斷言一致性、全 89 項 `required_dom_checks` 固定／`original_ids` 綁定（`306/306` 突變全拒）、逐回應角色與業務值、`F08`/`UC-15.recovered` 同追溯批次、`X9` 第二租戶與 `X10` 雙控、合法版本與 `If-Match`、實體綁定寫入、`roles_used` 及 294 張唯一 PNG 雜湊 |
| 產品失敗仍以失敗結束並保存完整原件 | `finalizeItemOutcome` 於略過前處理錯誤；`not_run` 遮蔽 5xx/4xx/失敗斷言皆拒收；5 項已知 `M` 失敗保留 `failed` |
| 必要略過與純 API 檢查及完整性驗證不得代替瀏覽器通過 | `browser_pass: false`、`--reject-not-run` 退出 `1`、`integrity_only` 不得作通過；`response_json`/純 HTTP 斷言皆拒收 |
| 工作流只讀權限且限同庫並固定 actions SHA 且不使用 secrets | `.github/workflows/ux4-uat-remaining-windows.yml`、`ux4-uat-prototype-windows.yml` 皆未變更且符合 |
| 同候選必要 CI 與未參與實作的獨立審查完成 | 待 Commit B push 後由 PR #625 CI 與指定 reviewer `Claude` 完成；母卡 `UX4-UAT` 兩項驗收維持 `pending` |

## R4 歷史離線與 Repo 相關檢查結果與 VM 限制

| 檢查 | 實際指令 | 結果 | 耗時 | 退出碼 |
| --- | --- | --- | --- | --- |
| Remaining 工具離線檢查（`8522d125`） | `node --check tools/ux4-uat-remaining-windows/operations.mjs && node --test tools/ux4-uat-remaining-windows/test_operations.mjs && UX4_R4_OPERATIONS_ZIP=.../17936393794.zip python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v` | `node --test` `35/35` pass；`unittest` `16/16` OK（含 `dispatchItem`→Python 往返與 12/27 欄位反例） | `< 15s` | `0` |
| Prototype 工具離線檢查（`8522d125`） | `node --check tools/ux4-uat-prototype-windows/prototype.mjs && python3 -B -m py_compile ... && python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v` | `unittest` `8/8` OK（含 7 種 `MockCdpServer` 情境與 R3/R4 負例） | `< 10s` | `0` |
| R4 變異 probes（Commit A2 `52023099863`） | `validate_operations_data`（未改 / `UC-15.entry role=marketing` / `UC-15.normal DOM=0` / `UC-16.exception POST role=finance-operator`） | 3 項篡改全拒收（`ValueError`）；未改原件 `72 passed / 0 failed / 17 not_run` | `< 3s` | `0` |
| 差異格式檢查 | `git diff --check` | 無輸出 | `< 1s` | `0` |
| 前輪產品 Repo 檢查（產品 `M` 未變） | `npm run build --prefix apps/admin`；`qa/test_catalog_counts.py qa/test_ui_registry.py tests/modules/repository_checks/`（`47 passed`）；`pantheon_intake`（`110 passed`）；`agora_review`（`155 passed`）；`legendflow_delivery`（`380 passed`）；20 檔 UX4/API/RBAC/schema/E2E（`166 passed`） | 沿前輪同產品 `M=7253c900` 證據（本次僅修 DEV-9 工具 6 檔＋2 README） | 詳見前輪紀錄 | `0` |

> **VM 限制**：開發 VM 不啟動產品 dev server、Playwright 或 Docker Compose；有畫面 Windows Microsoft Edge 實測均於 GitHub 代管 `windows-latest`（PR #625）完成。

## 四批 390 項全矩陣對帳指令

```sh
# 1. 下載四批 GitHub Actions 原件並解壓至獨立目錄：
#    DEV-7: run 51960658094 / artifact ux4-uat-operations-windows-51960658094-1 (ID 17916857906)
#    DEV-8: run 51960658096 / artifact ux4-uat-operations-uc08-14-windows-51960658096-1 (ID 17917620979)
#    Remaining (Commit A): run 52108078495 / artifact ux4-uat-remaining-windows-52108078495-1 (ID 17974839658)
#    Prototype (Commit A): run 52108078302 / artifact ux4-uat-prototype-windows-52108078302-1 (ID 17975729541)
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix --require-complete-390 \
  --runner-sha 6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3 \
  --batch <DEV7_EVIDENCE_DIR>=28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551 \
  --batch <DEV8_EVIDENCE_DIR>=f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065 \
  --batch <REMAINING_EVIDENCE_DIR>=8978adc0fa435674680672ceeee384b654596bffa011a3943b59b0ab4c9f3819 \
  --batch <PROTOTYPE_EVIDENCE_DIR>=bcfbf3f98bead6162361b1ef34a6acd790dfd84ce3a9b3ecf263b82e828fe406 \
  --report-json /tmp/ux4-dev9-antigravity-6c7b9be8/reconcile-390.json \
  --report-md /tmp/ux4-dev9-antigravity-6c7b9be8/reconcile-390.md
```

## 390 項全矩陣對帳結果（`--require-complete-390`，退出碼 `0`）

| 類別 | 總數 | passed | failed | not_run | missing |
| --- | ---: | ---: | ---: | ---: | ---: |
| `cross` | 10 | 4 | 0 | 6 | 0 |
| `flows` | 5 | 3 | 0 | 2 | 0 |
| `interactions` | 5 | 4 | 0 | 1 | 0 |
| `kpi` | 13 | 4 | 0 | 9 | 0 |
| `prototype` | 231 | 0 | 0 | 231 | 0 |
| `screens` | 21 | 15 | 1 | 5 | 0 |
| `uc01-uc14` | 70 | 56 | 5 | 9 | 0 |
| `uc15-uc21` | 35 | 33 | 0 | 2 | 0 |
| **合計** | **390** | **119** | **6** | **265** | **0** |

- `operational_acceptance_eligible`: **`false`**
- `visual_review_required`: **`true`**
- `acceptance`: **`pending`**（母卡 `UX4-UAT` 之 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 均維持 `pending`）
- 6 項保留 `failed`：5 項歷史固定 `M` 產品失敗（`UC-01.return`, `UC-02.return`, `UC-06.entry`, `UC-06.recovered`, `UC-08.recovered`）＋ `F13`（`UX4-PROFILE`）。

## 89 項逐 ID 原件索引（`remaining-all`，run `52108078495`）

| ID | 狀態 | 畫面 | 角色 | before / after 截圖 | 說明／略過原因 |
| --- | --- | --- | --- | --- | --- |
| `KPI-eligible_match_rate` | `not_run` | `F21` | `suitability-reviewer,compliance-reviewer` | `KPI-eligible_match_rate-before.png` / `KPI-eligible_match_rate-after.png` (+`KPI-eligible_match_rate-period.png`, `KPI-eligible_match_rate-summary.png`, `KPI-eligible_match_rate-cohort-0-0.png`, `KPI-eligible_match_rate-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-recommendation_acceptance_rate` | `not_run` | `F21` | `suitability-reviewer,compliance-reviewer` | `KPI-recommendation_acceptance_rate-before.png` / `KPI-recommendation_acceptance_rate-after.png` (+`KPI-recommendation_acceptance_rate-period.png`, `KPI-recommendation_acceptance_rate-summary.png`, `KPI-recommendation_acceptance_rate-cohort-0-0.png`, `KPI-recommendation_acceptance_rate-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-signal_processing_time` | `not_run` | `F21` | `research-supervisor,compliance-reviewer` | `KPI-signal_processing_time-before.png` / `KPI-signal_processing_time-after.png` (+`KPI-signal_processing_time-period.png`, `KPI-signal_processing_time-summary.png`, `KPI-signal_processing_time-cohort-0-0.png`, `KPI-signal_processing_time-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-research_basis_completeness` | `not_run` | `F21` | `research-supervisor,compliance-reviewer` | `KPI-research_basis_completeness-before.png` / `KPI-research_basis_completeness-after.png` (+`KPI-research_basis_completeness-period.png`, `KPI-research_basis_completeness-summary.png`, `KPI-research_basis_completeness-cohort-0-0.png`, `KPI-research_basis_completeness-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-valid_delivery_rate` | `passed` | `F21` | `delivery-operator,compliance-reviewer` | `KPI-valid_delivery_rate-before.png` / `KPI-valid_delivery_rate-after.png` (+`KPI-valid_delivery_rate-period.png`, `KPI-valid_delivery_rate-summary.png`, `KPI-valid_delivery_rate-cohort-0-0.png`, `KPI-valid_delivery_rate-source-id.png`, `KPI-valid_delivery_rate-destination.png`, `KPI-valid_delivery_rate-returned.png`) | - |
| `KPI-same_source_upgrade_rate` | `not_run` | `F21` | `sales-supervisor,compliance-reviewer` | `KPI-same_source_upgrade_rate-before.png` / `KPI-same_source_upgrade_rate-after.png` (+`KPI-same_source_upgrade_rate-period.png`, `KPI-same_source_upgrade_rate-summary.png`, `KPI-same_source_upgrade_rate-cohort-0-0.png`, `KPI-same_source_upgrade_rate-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-rule_conversion_rate` | `not_run` | `F21` | `sales-supervisor,compliance-reviewer` | `KPI-rule_conversion_rate-before.png` / `KPI-rule_conversion_rate-after.png` (+`KPI-rule_conversion_rate-period.png`, `KPI-rule_conversion_rate-summary.png`, `KPI-rule_conversion_rate-cohort-0-0.png`, `KPI-rule_conversion_rate-cohort-1-0.png`, `KPI-rule_conversion_rate-cohort-2-0.png`, `KPI-rule_conversion_rate-cohort-3-0.png`, `KPI-rule_conversion_rate-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-renewal_rate` | `not_run` | `F21` | `sales-supervisor,compliance-reviewer` | `KPI-renewal_rate-before.png` / `KPI-renewal_rate-after.png` (+`KPI-renewal_rate-period.png`, `KPI-renewal_rate-summary.png`, `KPI-renewal_rate-cohort-0-0.png`, `KPI-renewal_rate-returned.png`) | 當輪無授權來源明細 |
| `KPI-automatic_reconciliation_rate` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `KPI-automatic_reconciliation_rate-before.png` / `KPI-automatic_reconciliation_rate-after.png` (+`KPI-automatic_reconciliation_rate-period.png`, `KPI-automatic_reconciliation_rate-summary.png`, `KPI-automatic_reconciliation_rate-cohort-0-0.png`, `KPI-automatic_reconciliation_rate-source-id.png`, `KPI-automatic_reconciliation_rate-destination.png`, `KPI-automatic_reconciliation_rate-returned.png`) | - |
| `KPI-refund_completion_time` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `KPI-refund_completion_time-before.png` / `KPI-refund_completion_time-after.png` (+`KPI-refund_completion_time-period.png`, `KPI-refund_completion_time-summary.png`, `KPI-refund_completion_time-cohort-0-0.png`, `KPI-refund_completion_time-source-id.png`, `KPI-refund_completion_time-destination.png`, `KPI-refund_completion_time-returned.png`) | - |
| `KPI-unknown_resolution_time` | `not_run` | `F21` | `finance-operator,compliance-reviewer` | `KPI-unknown_resolution_time-before.png` / `KPI-unknown_resolution_time-after.png` (+`KPI-unknown_resolution_time-period.png`, `KPI-unknown_resolution_time-summary.png`, `KPI-unknown_resolution_time-cohort-0-0.png`, `KPI-unknown_resolution_time-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `KPI-service_cost_per_customer` | `passed` | `F21` | `service-supervisor,compliance-reviewer` | `KPI-service_cost_per_customer-before.png` / `KPI-service_cost_per_customer-after.png` (+`KPI-service_cost_per_customer-period.png`, `KPI-service_cost_per_customer-summary.png`, `KPI-service_cost_per_customer-cohort-0-0.png`, `KPI-service_cost_per_customer-cohort-1-0.png`, `KPI-service_cost_per_customer-source-id.png`, `KPI-service_cost_per_customer-destination.png`, `KPI-service_cost_per_customer-returned.png`) | - |
| `KPI-audit_evidence_time` | `not_run` | `F21` | `internal-auditor,compliance-reviewer` | `KPI-audit_evidence_time-before.png` / `KPI-audit_evidence_time-after.png` (+`KPI-audit_evidence_time-period.png`, `KPI-audit_evidence_time-summary.png`, `KPI-audit_evidence_time-cohort-0-0.png`, `KPI-audit_evidence_time-returned.png`) | 當輪明細只顯示來源識別碼，無可回跳連結 |
| `midnight` | `passed` | `F21` | `finance-operator` | `midnight-before.png` / `midnight-after.png` (+`midnight-costs.png`) | - |
| `UC-21.entry` | `passed` | `F01` | `delivery-operator` | `UC-21.entry-before.png` / `UC-21.entry-after.png` | - |
| `UC-21.normal` | `passed` | `F20` | `delivery-operator,finance-operator` | `UC-21.normal-before.png` / `UC-21.normal-after.png` (+`UC-21.normal-delivery.png`, `UC-21.normal-period.png`) | - |
| `UC-21.exception` | `passed` | `F20` | `delivery-operator` | `UC-21.exception-before.png` / `UC-21.exception-after.png` | - |
| `F20` | `passed` | `F20` | `delivery-operator,member-a` | `F20-before.png` / `F20-after.png` (+`F20-handoff.png`) | - |
| `UC-21.recovered` | `passed` | `F20` | `delivery-operator,member-a,finance-operator` | `UC-21.recovered-before.png` / `UC-21.recovered-after.png` (+`UC-21.recovered-period.png`) | - |
| `flow-model` | `passed` | `F03` | `suitability-reviewer,member-a,research-supervisor,analyst,service-agent,delivery-operator,cms-operator` | `flow-model-before.png` / `flow-model-after.png` (+`flow-model-f03.png`) | - |
| `flow-standard` | `passed` | `F13` | `cms-operator,analyst-signer,service-supervisor` | `flow-standard-before.png` / `flow-standard-after.png` (+`flow-standard-f14.png`, `flow-standard-period.png`) | - |
| `flow-sales` | `not_run` | `F06` | `sales-supervisor,sales,finance-operator` | `flow-sales-before.png` / `flow-sales-after.png` | 已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：S01 成熟 cohort 分母、成熟同源升級分母 (same_source_upgrade_rate)、成熟續約分母 (renewal_rate)、完整服務收入貢獻 (service-economics contribution) |
| `F01` | `passed` | `F01` | `service-agent,service-agent-2,service-supervisor` | `F01-before.png` / `F01-after.png` (+`F01-return.png`, `F01-focus.png`, `F01-returned.png`) | - |
| `F02` | `passed` | `F02` | `research-supervisor,product-operator,compliance-reviewer` | `F02-before.png` / `F02-after.png` (+`F02-snapshot-1.png`, `F02-snapshot-2.png`, `F02-pending_research.png`, `F02-pending_compliance.png`, `F02-approved.png`, `F02-paused.png`) | - |
| `F03` | `passed` | `F03` | `suitability-reviewer` | `F03-before.png` / `F03-after.png` | - |
| `F04` | `passed` | `F04` | `research-supervisor` | `F04-before.png` / `F04-after.png` | - |
| `X5` | `passed` | `F05` | `analyst,analyst-reviewer,service-agent,delivery-operator` | `X5-before.png` / `X5-after.png` (+`X5-freeze.png`, `X5-publications.png`) | - |
| `F05` | `not_run` | `F05` | `analyst,analyst-reviewer,compliance-reviewer,analyst-signer` | `F05-before.png` / `F05-after.png` (+`F05-draft-preview.png`) | 已分查本輪異人覆核草稿與合成已簽模型包。草稿缺同版合資格模擬簽署回執 |
| `F06` | `not_run` | `F06` | `sales` | `F06-before.png` / `F06-after.png` | 無具同意證據、連結 S01 商機且允許認領的未指派待辦 |
| `F07` | `not_run` | `F07` | `sales-supervisor` | `F07-before.png` / `F07-after.png` | 缺可切回的 S01 成熟群組 |
| `F09` | `passed` | `F09` | `sales,member-a` | `F09-before.png` / `F09-after.png` | - |
| `F10` | `passed` | `F10` | `member-a` | `F10-before.png` / `F10-after.png` | - |
| `F11` | `not_run` | `F11` | `delivery-operator,service-agent` | `F11-before.png` / `F11-after.png` (+`F11-delivered.png`, `F11-accepted.png`) | 已分查送達、受理及未知原件，尚缺同筆更正與撤回依據 |
| `F12` | `passed` | `F12` | `member-portfolio-advisor,member-b` | `F12-before.png` / `F12-after.png` | - |
| `F13` | `failed` | `F13` | `cms-operator,member-b` | `F13-before.png` / `F13-after.png` (+`F13-contracts.png`, `F13-profile.png`, `F13-portfolios.png`, `F13-signals.png`, `F13-opportunities.png`, `F13-services.png`) | 產品缺陷（`UX4-PROFILE`）：Customer 360 signals: summary has 14 records but the detail renders 15 rows（opportunities 2→3、services 16→17） |
| `F14` | `passed` | `F14` | `service-agent,service-supervisor` | `F14-before.png` / `F14-after.png` (+`F14-draft.png`, `F14-timeline.png`) | - |
| `F21` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `F21-before.png` / `F21-after.png` (+`F21-period.png`, `F21-summary.png`, `F21-cohort-0-0.png`, `F21-source-id.png`, `F21-destination.png`, `F21-returned.png`) | - |
| `X1` | `not_run` | `F04` | `service-agent,delivery-operator` | `X1-before.png` / `X1-after.png` | manual_workbench 合成環境 model.publication 僅預置 1 位有效模型訂戶，無法於同版驗證多名訂戶逐戶回執（另跑 A） |
| `X3` | `not_run` | `F03` | `suitability-reviewer` | `X3-before.png` / `X3-after.png` | 當前合成會員甲狀態仍符合資格，缺乏當前 no_match / suitability_denied 會員以驗證全拒禁止申辦（另跑 matching） |
| `X4` | `passed` | `F10` | `member-a,contract-operator` | `X4-before.png` / `X4-after.png` | - |
| `X7` | `not_run` | `F11` | `delivery-operator` | `X7-before.png` / `X7-after.png` | 本輪 model.publication 僅 1 戶且管理端無同版發布後撤除單戶權益之操作入口（另跑 delivery） |
| `forms` | `passed` | `F03` | `member-a,finance-operator` | `forms-before.png` / `forms-after.png` (+`forms-f15-validation.png`) | - |
| `handoff` | `passed` | `F14` | `finance-operator,finance-checker,sales,delivery-operator,service-supervisor` | `handoff-before.png` / `handoff-after.png` | - |
| `receipts` | `not_run` | `F05` | `analyst,service-agent,delivery-operator,internal-auditor` | `receipts-before.png` / `receipts-after.png` | 已完成研究、建議、通路文案、受眾摘要、發布與逐戶回執核對，並重算證據包 SHA-256 及核對原始稽核事件；惟管理端未掛載 outbox 檢視畫面，無法於瀏覽器完成 audit/outbox 對照（另驗 tests/e2e/ux4_uat/test_bound_receipts.py） |
| `keyboard` | `passed` | `F01` | `service-agent,delivery-operator` | `keyboard-before.png` / `keyboard-after.png` | - |
| `UC-15.entry` | `passed` | `F08` | `finance-operator,contract-operator` | `UC-15.entry-before.png` / `UC-15.entry-after.png` (+`UC-15.entry-finance-denied.png`) | - |
| `UC-15.normal` | `passed` | `F08` | `finance-operator` | `UC-15.normal-before.png` / `UC-15.normal-after.png` | - |
| `UC-15.exception` | `passed` | `F08` | `finance-operator` | `UC-15.exception-before.png` / `UC-15.exception-after.png` | - |
| `UC-15.return` | `passed` | `F08` | `finance-checker` | `UC-15.return-before.png` / `UC-15.return-after.png` | - |
| `UC-15.recovered` | `passed` | `F21` | `finance-operator` | `UC-15.recovered-before.png` / `UC-15.recovered-after.png` (+`UC-15.recovered-trace-recognition.png`, `UC-15.recovered-revenue-run.png`, `UC-15.recovered-period-close.png`, `UC-15.recovered-accounting-export.png`, `UC-15.recovered-period.png`) | - |
| `F08` | `passed` | `F08` | `finance-operator,finance-checker` | `F08-before.png` / `F08-after.png` (+`F08-trace-recognition.png`, `F08-check-resolution.png`) | - |
| `UC-16.entry` | `passed` | `F15` | `finance-operator` | `UC-16.entry-before.png` / `UC-16.entry-after.png` | - |
| `UC-16.normal` | `passed` | `F15` | `finance-operator,finance-checker` | `UC-16.normal-before.png` / `UC-16.normal-after.png` | - |
| `UC-16.exception` | `passed` | `F15` | `refund-service,finance-operator` | `UC-16.exception-before.png` / `UC-16.exception-after.png` | - |
| `UC-16.return` | `passed` | `F15` | `finance-operator,finance-checker` | `UC-16.return-before.png` / `UC-16.return-after.png` | - |
| `UC-21.return` | `passed` | `F20` | `finance-checker` | `UC-21.return-before.png` / `UC-21.return-after.png` | - |
| `UC-16.recovered` | `passed` | `F15` | `finance-operator` | `UC-16.recovered-before.png` / `UC-16.recovered-after.png` | - |
| `F15` | `passed` | `F15` | `finance-operator` | `F15-before.png` / `F15-after.png` (+`F15-preview.png`) | - |
| `X8` | `not_run` | `F15` | `finance-operator` | `X8-before.png` / `X8-after.png` | 已完成 pending 同鍵查原、禁重送與原案單一分錄核對；惟管理端無重放 PSP 退款回調入口（同鍵回調重放另驗 qa/test_ux_v4_finance.py） |
| `UC-18.entry` | `passed` | `F17` | `compliance-reviewer` | `UC-18.entry-before.png` / `UC-18.entry-after.png` | - |
| `UC-18.return` | `passed` | `F17` | `compliance-reviewer,marketing` | `UC-18.return-before.png` / `UC-18.return-after.png` | - |
| `UC-18.exception` | `passed` | `F17` | `marketing` | `UC-18.exception-before.png` / `UC-18.exception-after.png` | - |
| `UC-18.normal` | `passed` | `F17` | `compliance-reviewer,marketing` | `UC-18.normal-before.png` / `UC-18.normal-after.png` | - |
| `UC-18.recovered` | `passed` | `F17` | `marketing,compliance-reviewer` | `UC-18.recovered-before.png` / `UC-18.recovered-after.png` (+`UC-18.recovered-replay.png`) | - |
| `UC-20.entry` | `passed` | `F18` | `internal-auditor` | `UC-20.entry-before.png` / `UC-20.entry-after.png` | - |
| `UC-20.normal` | `passed` | `F18` | `internal-auditor` | `UC-20.normal-before.png` / `UC-20.normal-after.png` | - |
| `UC-20.exception` | `passed` | `F18` | `audit-finance-owner` | `UC-20.exception-before.png` / `UC-20.exception-after.png` | - |
| `UC-20.return` | `passed` | `F18` | `audit-reviewer` | `UC-20.return-before.png` / `UC-20.return-after.png` | - |
| `UC-20.recovered` | `passed` | `F18` | `audit-finance-owner,audit-reviewer,internal-auditor` | `UC-20.recovered-before.png` / `UC-20.recovered-after.png` | - |
| `F18` | `passed` | `F18` | `internal-auditor,audit-reviewer` | `F18-before.png` / `F18-after.png` (+`F18-report.png`) | - |
| `UC-19.entry` | `passed` | `F19` | `hr-operator` | `UC-19.entry-before.png` / `UC-19.entry-after.png` | - |
| `UC-19.normal` | `passed` | `F19` | `analyst-signer` | `UC-19.normal-before.png` / `UC-19.normal-after.png` | - |
| `UC-19.exception` | `not_run` | `F19` | `hr-operator,analyst-signer` | `UC-19.exception-before.png` / `UC-19.exception-after.png` | 本人無法自核申報，仍缺可驗證利衝或資格到期拒簽的待簽件 |
| `UC-19.return` | `not_run` | `F19` | `analyst-signer,research-supervisor` | `UC-19.return-before.png` / `UC-19.return-after.png` | 合成環境尚無 ready_to_sign 且具第二位合資格改派承辦人之待簽研究工作項，無法完成迴避後改派（另驗 qa/test_ux_v4_people.py） |
| `UC-19.recovered` | `passed` | `F19` | `compliance-supervisor,hr-supervisor` | `UC-19.recovered-before.png` / `UC-19.recovered-after.png` | - |
| `F19` | `not_run` | `F19` | `hr-operator` | `F19-before.png` / `F19-after.png` | 本輪未完成迴避改派，已查原人員與交易申報 |
| `UC-17.entry` | `passed` | `F16` | `finance-operator,aml-officer` | `UC-17.entry-before.png` / `UC-17.entry-after.png` | - |
| `UC-17.normal` | `passed` | `F16` | `aml-officer` | `UC-17.normal-before.png` / `UC-17.normal-after.png` (+`UC-17.normal-evidence.png`) | - |
| `UC-17.exception` | `passed` | `F16` | `aml-officer,sales` | `UC-17.exception-before.png` / `UC-17.exception-after.png` | - |
| `UC-17.return` | `passed` | `F16` | `aml-officer,aml-supervisor` | `UC-17.return-before.png` / `UC-17.return-after.png` | - |
| `UC-17.recovered` | `passed` | `F16` | `aml-officer,aml-supervisor,sales` | `UC-17.recovered-before.png` / `UC-17.recovered-after.png` | - |
| `F16` | `passed` | `F16` | `aml-officer,aml-supervisor,sales` | `F16-before.png` / `F16-after.png` (+`F16-restricted.png`) | - |
| `flow-control` | `not_run` | `F08` | `finance-operator,aml-officer,sales,compliance-reviewer,internal-auditor,compliance-supervisor,finance-checker` | `flow-control-before.png` / `flow-control-after.png` | 合成環境該筆已確認退款無關聯原獎金明細，無法驗證獎金沖回（另驗 qa/test_ux_v4_finance.py） |
| `X9` | `not_run` | `F16` | `aml-officer,aml-supervisor,sales` | `X9-before.png` / `X9-after.png` | 已完成 AML 專責／主管覆核與業務 403/404 拒讀及中性視圖驗證；惟管理端合成工作階段僅具單一租戶身分，無法於瀏覽器驗證跨租戶查無（另驗 qa/test_ux_v4_aml.py） |
| `X10` | `not_run` | `F07` | `sales-supervisor,sales-supervisor-2,marketing` | `X10-before.png` / `X10-after.png` | 已完成 S01 v2 草稿、模擬、異人核准、v1 歷史保留與行銷隱私隔離；惟缺乏 v1 與 v2 雙版成熟分母比較資料（另驗 qa/test_ux_v4_crm.py） |
| `flow-private` | `passed` | `F12` | `member-portfolio-advisor,member-portfolio-supervisor,member-b,member-a,analyst,delivery-operator` | `flow-private-before.png` / `flow-private-after.png` | - |
| `X2` | `passed` | `F12` | `member-a,member-b,member-portfolio-advisor,member-portfolio-supervisor` | `X2-before.png` / `X2-after.png` (+`X2-withdrawn.png`) | - |
| `F17` | `passed` | `F17` | `compliance-reviewer` | `F17-before.png` / `F17-after.png` | - |
| `X6` | `passed` | `F20` | `compliance-reviewer,analyst-reviewer` | `X6-before.png` / `X6-after.png` (+`X6-revoked.png`) | - |

> DEV-7（`UC-01`–`UC-07`，35 項）與 DEV-8（`UC-08`–`UC-14`，35 項）共 70 項逐 ID 原件見 `tools/ux4-uat-operations-windows/` 與上述兩筆歷史 GitHub Actions 產物；231 項原型導覽逐 ID 原件索引見 [`tools/ux4-uat-prototype-windows/README.md`](../ux4-uat-prototype-windows/README.md)。
