# UX4-UAT 剩餘 89 項產品操作收證與 390 項全矩陣核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的 `C`/`M`、原簽核紀錄及兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）全部保留為 `pending`，本卡不改產品碼、不改既有 DEV-6/7/8 工具或歷史原件、不冒充 `UX4-UAT-Edge/2`。

## 固定版本與基準

| 項目 | 值 |
| --- | --- |
| 原始基準 → #710 合併基準（`origin/dev`） | `cee8d164daae97ce22281425637b6d55ffc498a4` → `640649903569935fa3451967f363dddb0c3f2010` |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `operations-receipt.json` 與 `operations.json`；`reconcile_matrix` 必須由可信 `--runner-sha` 綁定 DEV-9 批次 |
| 收據格式 | `UX4-UAT-Remaining-Windows/1`（閉集合欄位，強制同輪 `run_id`、`origin`、`records_sha256`、`edge`、`matrix_sha256`、62 筆合法合成角色、顯式 `kind`、禁空值／空白與型別語意斷言一致性、情境化預期 `4xx` 白名單、角色＋實體綁定 HTTP 契約、合法版本／`If-Match` 格式、89 項 `ITEM_CONTRACTS` 與實體綁定寫入、逐檔截圖摘要、禁用 `not_run` 遮蔽錯誤） |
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

`UX4-UAT-DEV-10`（[PR #738](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/738)，接續 [PR #749](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/749) `9557b0a7` 退修與 #710）一次修完 `#749` 六組誤收退修。**固定產品版 `M=7253c900` 仍有 1 項產品失敗（`F13`：`Customer 360 signals: summary has 17 records but the detail renders 18 rows`，歸屬 `UX4-PROFILE`），18 項非原型未執行（含 `F11` 誠實 `not_run`）。** 保留失敗退出碼與原件。無授權工作階段的[原型批次](../ux4-uat-prototype-windows/README.md)另有 231 項未執行。

Windows Edge `159.0.4402.55`、`1440x900`、`zh-TW`，Windows `10.0.26100`、Python `3.12.10`、Node `v24.24.0`。Commit B 僅更新三組批次 README（符合統一三批次 `sibling_readme_rel_paths` 規則），**Commit B 的綠燈僅代表僅 README 變更而略過重複收證，略過不算通過；實測結果以 Commit A 原件為準（其中 6 項凍結 `M` 產品缺陷仍失敗）。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9` |
| Run／attempt | [52833891141](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52833891141)／1 |
| `run_id` | `691cb157-ccf1-400e-a1f7-efc1e1488fa6` |
| 執行視窗 | `2026-12-30T20:31:01.366007+00:00` → `2026-12-30T20:34:01.974314+00:00` |
| 主控台 Operations Receipt SHA-256 | `c19cf1fd063f35231fac17dd4500c9c89397b13da0b121888bda4aac23463f7d` |
| `records.json` SHA-256 | `d954f141cc709a75b6bf4add0d357d2138f3284030710167fbd563f6ad4f23b7` |
| `matrix_sha256`／`coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| `operations.json` SHA-256 | `962f17c76d4d511b1cbb6da48406c8761c53591fb8c5e50782392ea3f7549a1a` |
| 產物 | artifact ID `18274667472`，原始 ZIP `21851312` bytes，SHA-256 `4e185c9241afded693e22cbf031c1bebcba65c65888c5315e641ebd62f5a7e42`。`303` 張 PNG，`248` 個相異雜湊。`786/786` 筆 HTTP 帶 `role`。attempt 取自派工紀錄，原件沒有這個欄位 |
| 89 項結果統計 | **`passed: 70`、`failed: 1`、`not_run: 18`** |
| 離線核驗 | `--verify --runner-sha f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9 --allow-item-failures` 退出 `0`。移除 `--allow-item-failures`（嚴格驗證：`bundle contains 1 failed item(s)`）、加上 `--reject-not-run` 或錯版 `--runner-sha` 均退出 `1`。`integrity_only=true`、`browser_pass=false`、`acceptance=pending`。 |
| `collect` 退出碼 | `1`（產品失敗 `F13` 保留原件） |

> **DEV-9 前版 Commit A** `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`／Run [`52810448401`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52810448401)／1：`run_id` `14ec1d0f-f2af-46ee-ab6f-5b0d1c9c15f8`，執行視窗 `2026-12-30T18:14:05.054242+00:00` → `2026-12-30T18:17:22.169825+00:00`，收據 `68c1762b4a7cd38ba44f035f1198be94e5d0d5f5d0f6471314cc10896a04a560`，`records` `04a9bc9b79ef81c6abc3d6333a258b3adf99201b4b055c4da1942a702c648074`，`operations` `1bb9ff123ce5ebac6752ad94eb0e9c37fc60c3c9fc9029acf114df40213146f2`，產物 `18264823277`／`21876337` bytes／ZIP SHA-256 `d538bdae0d25563067aa30335de4a993cf497d852a22b14a4b7377a9931dd4b4`／`303` PNGs／`248` unique／`786/786` HTTP 帶 `role`，`70/1/18`。

> **DEV-9 前版 Commit A** `df149b911be8a314fcf194d8984156d2eb3030c9`／Run [`52785023951`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52785023951)／1：`run_id` `57b905ec-397b-42cd-a064-1ccff04a7299`，執行視窗 `2026-12-30T15:52:24.912268+00:00` → `2026-12-30T15:55:22.663956+00:00`，收據 `d801f4bf963951834703095d18fc926db3d41fddf160b6bca8fb163ac872b7b5`，`records` `0e37877a4d68bfa1e7ed6b9248d063863aec7c6f6da95a3d3c5bb98c4f1c1d75`，`operations` `9aaf520262d4fc45f5b5395a86a713a2f41c9862e3b15bb66f9c718a5f1e59df`，產物 `18256031566`／`21736868` bytes／ZIP SHA-256 `3a58893f7374b9423dd8b1b92582e5648ae1cf53c57151166cc2af9704c04f2e`／`303` PNGs／`248` unique／`786/786` HTTP 帶 `role`，`70/1/18`。

> **DEV-9 前版 Commit A** `bd73acb5aaa1f3e06607c5c312b26544da4c3591`／Run [`52740310844`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52740310844)／1：`run_id` `74b31070-cbbe-45d0-9e69-a089b8e975d2`，執行視窗 `2026-12-30T11:28:21Z` → `2026-12-30T11:31:49Z`，收據 `c6954fd6a2b8bc612ae8f1da317fb699f6b8d2b2cef5964493106d63f4f68d37`，`records` `13685413440ee66c4fb757550c4903aa48b31f39ae2dd9c5ac6115985d9cc8df`，`operations` `214fb7d45e571436b568f2de6f003b14293b1504bdc3fafec1524d2461f702c8`，產物 `18237145736`／`21676852` bytes／ZIP SHA-256 `a8a21c1448c1c4a7587deadf99b7bff6cf7addad128ee535cac9293b750d4add`／`302` PNGs／`246` unique／`784/784` HTTP 帶 `role`，`70/1/18`。

> **DEV-9 前版 Commit A** `a58304411116b9bf8ad1d9b8f643e1a3794b4d20`／Run [`52683251129`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251129)／1：`run_id` `0d5ec676-1ad8-4a59-a557-0347f2040566`，收據 `37b12f67adb2a4ce0476db54adf9356ae5e9a2396e3c7dee1afc254b6b14465b`，`records` `451edf268b250701daeddb3c6fdd326c16ac48718854ae0dc9074a7b90e4e5e0`，`operations` `7efbcaff46c4b90f5f711d2dff7ba7b81b6ccf7f2732a17c370ff0a71fbbaf97`，產物 `18211948514`／`21683855` bytes／`302` PNGs，`70/1/18`。

> **DEV-9 歷史紀錄保留**：前輪 DEV-10 `c2ee3738cff9b35e8ff79f2e1a4e73cae431d0a8`／Run [`52653033875`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52653033875)／1（`run_id` `c461ebf2-1442-404d-97a1-bfd4edeb1057`，收據 `1ea52d30103ff798b5f70cfd3edd2928e3f3b93e1db6216466e0bb8f61249439`，`records` `2068ae786f09ad55eb21952e9f2ef476598c49cc3772a3374355450e6446851c`，`operations` `2781d6f592b5dca3c768db955753e9d6dcbb6e670b6ddf6dc110cd17f82a5579`，產物 `18200935904`／`21742294` bytes／`302` PNGs／`245` unique／`775/775` HTTP 帶 `role`，89 項為 `71/1/17`，當時 `F11` 誤拿無關撤回已於本輪修正為誠實 `not_run`）；PR `#710` 前版 Commit A `45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`／Run [`52384395374`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384395374)／1（`run_id` `c4fc6f43-0f06-4619-a746-dbbb56174195`，執行視窗 `2026-12-28T21:00:37.095190+00:00` → `2026-12-28T21:04:06.636228+00:00`，收據 `a61ae4b12bf66cca30930b40ce639577bd1f20844393ff9903225b96339624e6`，`records` `520bd653799c4f41ad75e777b1a3c447ffb0df91b087e5238569edb5fa622f4f`，`operations` `187323ce9f6e797920fc26bbd1795e6128329e87975b1a405546241a2dd0a585`，產物 `ux4-uat-remaining-windows-52384395374-1`／ID `18088305553`／`21640114` bytes／ZIP SHA-256 `91fc7b871f9d45b9dd207e1885da70ec765c0c4b7d1e153da1fce41b44d9867c`／`301` PNGs／`244` unique／`770/770` HTTP 帶 `role`，89 項為 `63 passed / 1 failed (F13: 14 vs 15) / 25 not_run`，同版原型 `52384395403/1` artifact `18088075720`／收據 `9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d`，原 390 列基準為 `119 passed / 6 failed / 34 非原型 not_run + 231 原型 not_run`）。

### §0.7 承接 #625 與回歸結果

`908204b7cd1d4820f5196dbf18fab9e74bb53949` 是 #625 候選 `5c88199037c405112b275a96149f66ee17e675da` 的祖先。指定工作樹快轉到該候選後，普通合併 `origin/dev` 的 `640649903569935fa3451967f363dddb0c3f2010`，得到 `e634016640070159afaff36e03f68b3d3c7efee9`。與基準相比只含兩個工作流及兩組工具共 11 檔，產品、API、migration、法遵核定與外部接線均未更動。

| 情境及版本 | 命令與核對依據 | 結果 |
| --- | --- | --- |
| [#625 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52244330235) 退款基準在淺層歷史缺失 | `e6340166` 與 `45050e6e` 各執行 `node --test tests/modules/refund/ux5-refund-candidate.test.mjs`。另以 `git clone --no-tags --depth=1 --single-branch --branch codex/ux4-uat-dev-9 "file://$PWD" "$TMP/shallow"` 建同版單提交副本，連結 admin 依賴後執行相同命令。確認淺複本沒有釘選的 `423b9079`，由測試自行取回。 | 完整歷史、depth=1 各 5/5，均退出 0。 |
| 同次 CI 的 G14 撤約後部分退款 | `e6340166` 與 `45050e6e` 各執行 `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/crm/test_ux5_attribution_crm_flows.py::test_g14_a_partial_refund_after_termination_keeps_the_original_ruling` | 1 通過，退出 0。TestClient 棄用警告 1。 |
| 歷史 R3 ZIP 的 UC-15 回歸被較早的 KPI 拒收中斷 | 在本工具目錄執行 `UX4_R4_OPERATIONS_ZIP=/path/17936393794.zip python3 -B -m unittest test_receipt.RemainingReceiptTests.test_r4_uc15_in_memory_copies`。舊版先因 `KPI-valid_delivery_rate` 缺少來源與回執筆數被拒，測試誤期望 HTTP 順序錯誤。 | `e6340166` 退出 1 → `22c53843` 有、無 ZIP 各退出 0。測試先驗整批必拒，再僅對 UC-15 副本逐驗版本碰撞、缺順序與 8 種金額異常。未修改驗證器或原件。 |
| F06、F07 未執行時，產表誤把預期狀態列為已驗 | `22c538433364107dcdb16a98016367f45a9fda74` 的 Windows 原件 `18087915864` 兩項 `verified` 均空，舊 `--render-screen-states --ops-json` 卻列出「正常」。本目錄執行 `python3 -B -m unittest test_receipt.RemainingReceiptTests.test_render_screen_states_preserves_unobserved_and_partial_states`。 | 舊版退出 1 → `45050e6e` 退出 0。產表改用 `validate_operations_data` 的結果。F06、F07 已驗為「無」，F11、F19 保留有斷言的部分狀態。拒收錯版與重複 ID。 |
| 工具測試 | `node --test tools/ux4-uat-remaining-windows/test_operations.mjs`、`UX4_R4_OPERATIONS_ZIP=/path/17936393794.zip UX4_R5_OPERATIONS_ZIP=/path/17941777185.zip python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -v` | 本機 Node 72/72，修正後 Python 42/42，退出 0。代管 Windows 的 Python 42 項中 1 項缺歷史 R4 ZIP 略過，本機已帶原件補驗。原型本機無監聽 7/7，Windows 含模擬 CDP 8/8。 |
| 文件、契約、前端與 CI 選案 | `python3 -B scripts/validate_docs.py`、`python3 -B scripts/validate_contracts.py`、`npm run typecheck --prefix apps/admin`、`python3 -B -m pytest -q tests/test_run_quick_checks.py`、`python3 -B -m pytest -q tests/e2e/ux5_uat/test_ci_integration.py` | 全部退出 0。358 個 API、702 個 schema、82 個事件，結構測試（`22c53843`）50 通過，選案測試 42 通過。正式 PR 快檢另看 Commit B 的 `quick-checks`。 |
| 收據完整性與驗收邊界 | 下方四批對帳，另逐一測缺原型批、重複原型批、錯版及未指定 runner、混入 `e6340166` 原型批。兩批各以 `--reject-not-run` 驗證，另以錯誤 `--product-sha` 驗證。 | 四批完整性退出 0，上述 8 個反例均退出 1。僅通過項有資格計入 119 項，失敗與略過保留。 |

本輪抽看 `UC-15.normal-after.png`，可見清算總額、費用與淨額依序為 36000、720、35280 TWD。`F13-signals.png` 可見訊號明細首列殘留訂閱資料，14 與 15 的計數取自同項 DOM 斷言。301 個圖檔均已核摘要，未逐張目視驗收。下方子句表節錄各檢查最多 100 個字元，完整實測值見同批 `operations.json`。

### 歷史 `origin/dev` 同步與 `test_g6_g9` 驗證紀錄（`64e71ab3` → `35590ada`）

| 項目 | 實際命令／依據 | 結果與退出碼 | 邊界／限制 |
| --- | --- | --- | --- |
| 普通 merge `origin/dev` | `git merge --no-edit origin/dev`（`64e71ab37992415c4fefa7ef52a0a13a6b97f50a` → `35590ada884139e06859fd22d9f25e4b53a522a9`）；`git merge-base --is-ancestor 2a3368bc HEAD` | 無衝突，exit `0`；PR #684（`2a3368bc`）測資修正已進入候選；`origin/dev...HEAD` 僅原 11 `write_scopes` 檔 | 未改 analytics、CRM、產品碼、workflow 或母卡；舊核准與舊專項成功不移用 |
| `test_g6_g9` 回歸 | `PYTHONPATH=.:apps/api/src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python3 -B -m pytest -q tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering` | `1 passed, 1 warning in 21.97s`（exit `0`） | 合成測試通過；不代表外部整合或母卡驗收通過 |
| Remaining 工具離線套件 | `node --check`、`py_compile`、`node --test test_operations.mjs`、`unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v` | 本機及 hosted Windows 皆 JS `72/72`、Python `41/41`（exit `0`） | - |
| Prototype 工具離線套件 | `node --check`、`py_compile`、本機 7 項非伺服器測試；hosted Windows `52243415809` 完整 `unittest` | 本機非伺服器 `7/7`（`0.586s`，exit `0`）；hosted `8/8`（`4.967s`，含 `test_mock_cdp_*`，exit `0`） | VM 依規排除 `test_mock_cdp_*`（本地監聽測試） |
| 390 項全矩陣與 5 項完整性反例 | `--reconcile-matrix --require-complete-390 --runner-sha 35590ada...` 與缺批／重複／錯 runner／未給 runner／混輪（舊 `7609425b` prototype） | 四批對帳 exit `0`（`390=119/6/265/缺0`）；5 項反例全數拒收 exit `1` | `operational_acceptance_eligible: false`、`acceptance: "pending"` |
| 更正 PNG 唯一數表述 | 前輪 `Claude` 核准備註指出 `7609425b` 實為 `301` 個檔名、`244` 個相異雜湊 | 本輪 `35590ada` 實測 **`301` 個 PNG 檔名、`243` 個相異雜湊**，已如實分列 | 歷史段落保留原貌，不再寫成「301 張唯一 PNG 雜湊」 |

### §0.7 Claude PR #625 第三輪審查退修逐項核對（舊版 `e8b9db7c`/`6c7b9be8` → 新版 `7609425b`）

| Finding／驗收項 | 原始碼依據與修改位置 | 舊版 `6c7b9be8`（`17974839658`）重現 → 修正版 `7609425b`（`52121164757`）結果 | 命令、退出碼、執行版本與證據位置 | 未驗項與具體限制 |
| --- | --- | --- | --- | --- |
| **R3-A1 (P1)** `F15`「待核案僅異人可核決」缺 pending HTTP 與製作人不可自核檢查 | `operations.mjs` + `run_operations.py`: 開啟 `pending_id` impact 頁，驗 `製作／核准人` 兩 ID 相異且製作人畫面無「送出覆核決定」鈕（`F15_pending_actors`, `F15_pending_maker_cannot_approve`），綁定 `UC-16.normal` | 舊版 `6c7b9be8` 無 pending `/impact` 請求 → 新 verifier 拒收（缺 `F15_pending_actors`、`F15_pending_maker_cannot_approve`）；新版實機 `passed`（`pending_id=1675f170-...`，`21d700ea-... ／ e5c4b37e-...`，`0` 核准鈕） | `node --test` `72/72`、`unittest` `41/41`；`read_file` 目視 `F15-pending.png`；突變 `pending_prepared_by==pending_approved_by`、`F15_pending_maker_cannot_approve=1`、移除 `/impact` 全拒 | - |
| **R3-A2 (P1)** `F18`「受查人不得核結」缺 `audit-finance-owner` 角色與異人 actor 比對 | `operations.mjs` + `run_operations.py`: 以 `audit-finance-owner` 開同計畫驗無「提交獨立複查」鈕並見「已結案」，並驗 `補正` 與 `複查結案` `actor_id` 相異（`F18_evidence_pack`, `F18_remediation_actor`, `F18_close_review_actor`, `F18_owner_cannot_close`, `F18_owner_sees_closed_finding`） | 舊版 `6c7b9be8` `roles_used` 無 `audit-finance-owner` → 新 verifier 拒收；新版實機 `passed`（3 角色齊全） | `node --test`（`PR625-R3 A2`）+ `unittest`；`read_file` 目視 `F18-owner.png`（顯示 `UX4 合成缺失項目 · 已結案`、無複查鈕）與 `F18-report.png`；突變同 actor / 按鈕=1 / 缺角色全拒 | `F18-report.png` 下方 `補正`/`複查結案`actor 列捲出視窗外，已由 DOM 斷言核驗 |
| **R3-A3 (P1)** `F10`「拒絕另案不影響原契約」未開 `upgrade.rejected` 與原約狀態 | `operations.mjs` + `run_operations.py`: 開啟 `records.upgrade.rejected` 驗「拒絕」，再由 `contract-operator` 驗原約仍 `effective` / `未終止`（`F10_rejected_status`, `F10_rejected_preceding_contract`, `F10_original_contract_effective`, `F10_original_not_terminated`） | 舊版 `6c7b9be8` 只撤回新稿 → 新 verifier 拒收；新版實機 `passed` | `node --test`（`PR625-R2/R3 F10`）+ `unittest`；`read_file` 目視 `F10-after.png`（`dbeb05b9-...` `effective`、`未終止`、`RESEARCH_ACCESS active`）；突變 `已核准`/`terminated`/`2026-12-27` 全拒 | - |
| **R3-A4 (P1)** `F21`「缺值不補零」缺無值指標與台北午夜前後切換 | `operations.mjs` + `run_operations.py`: 驗無值指標 `每戶服務成本` 顯示「不可計算」（值與完整度皆非 `0`），並切換 `midnight.dates` 前後期間核對 `1200`／`108000`（`F21_unavailable_metric`, `F21_unavailable_completeness`, `F21_midnight_before_*`, `F21_midnight_after_*`） | 舊版 `6c7b9be8` 僅跑單一期間且無缺值指標 → 新 verifier 拒收；新版實機 `passed` | `node --test`（`PR625-R3 B6 KPIs and A4 F21`）+ `unittest`；`read_file` 目視 `F21-unavailable.png`（`不可計算`）與 `F21-midnight-after.png`（`36,000 + 72,000 = 108,000`）；突變 `=0`/`=999`/替換批號 UUID 全拒 | - |
| **R3-B5 (P2)** `UC-16.normal`「試算摘要綁待核案」缺金額/製作人/原付款/分配列 | `operations.mjs` + `run_operations.py`: 逐欄驗 `uc16_pending_amount`（`500 TWD ／ —`）、`uc16_pending_maker`、`uc16_pending_payment`、`uc16_pending_allocation_row`（含 `invoice_line_id`/`recognition_id`/`500 TWD`）與異人核准；另於 `7609425b` 對齊原分配列文字 | 舊版 `6c7b9be8` 僅驗核准鈕數與狀態 → 新 verifier 拒收；新版實機 `passed` | `node --test`（`PR625-R3 B5`）+ `unittest`；`read_file` 目視 `UC-16.normal-before.png`（`1675f170-...`、`500 TWD / —`、分配列清晰）；突變 `999 TWD`/錯列/同 actor 全拒 | **誠實註明**：固定 `M=7253c900` 畫面未顯示 `preview_sha256`，改以可見分配內容（金額、原付款、原發票明細、原認列）核驗綁定 |
| **R3-B6 (P2)** `KPI-refund_completion_time`、`KPI-automatic_reconciliation_rate` 未綁原退款 ID／原結算批號 | `operations.mjs` + `run_operations.py`: runner 與 verifier 雙端新增 `kpi_bound_source_visible` 並透過 `_validate_handoffs` 綁定 `UC-16.recovered.refund_id` 與 `UC-15.recovered.settlement_import_id`（`F21` 同綁 `settlement_import_id`） | 舊版 `6c7b9be8` 整項換假 UUID 仍收 → 新 verifier 拒收（`handoff` 亦拒舊 `6c7b9be8`）；新版實機 `passed` | `node --test`（`PR625-R3 B6`）+ `unittest`（`test_pr625_r3_abc_verifier_negatives_and_kpi_uuid_swap`）；`read_file` 目視兩張 `-source-id.png`（`a8ec8014-...`、`ea1f1399-...`）；實機整項替換全 UUID 突變 3/3 全拒 | - |
| **R3-B7 (P2)** `flow-model`「到唯一受理」未驗 `delivered`、回執與筆數=1 | `operations.mjs` + `run_operations.py`: 新增 `model_pub_single_delivery=1`、`model_delivery_state`（含 `目前狀態：delivered`）、`model_delivery_receipt`（含 `receipt_id` 與 `receipt_event_id`），並將 `receipt_id` 設為必要鍵 | 舊版 `6c7b9be8` 只找交付 ID → 新 verifier 拒收；新版實機 `passed`（`405aff5a-...`、`0f024e4d-...`、筆數=`1`） | `node --test` + `unittest`；`read_file` 目視 `flow-model-after.png`；突變 `pending`/`count=2`/刪 `receipt_id` 全拒 | - |
| **R3-B8 (P2)** `F02`「新版待產品驗證」僅 API assert | `operations.mjs` + `run_operations.py`: 新增 DOM 斷言 `F02_quarantined_state`（`來源／績效隔離`）、`F02_pending_product`（`待產品核對`）、`F02_listing_pending_product`（`尚未上架`）並列為必要 check | 舊版 `6c7b9be8` 未記錄於收據 → 新 verifier 拒收；新版實機 `passed` | `node --test`（`PR625-R3 B8`）+ `unittest`；`read_file` 目視 `F02-before.png`（v1 隔離無按鈕、v2 `待產品核對`／`尚未上架`）與 `F02-snapshot-2.png`；突變全拒 | - |
| **R3-C (P3)** `UC-21.entry`「只見授權原件」與 `F12`「只綁乙」補反向隔離檢查 | `operations.mjs` + `run_operations.py`: `UC-21.entry` 增 `member-a` 反向檢查（`uc21_no_unauthorized_work_items=0`、`uc21_unauthorized_role_denied`、`uc21_unauthorized_zero_work_items=0`）；`F12` 增 `member-a` 反向檢查（`F12_member_a_isolated`、`F12_member_a_no_b_contract=0`） | 舊版 `6c7b9be8` 僅驗看得到自己的 → 新 verifier 拒收；新版實機兩項皆 `passed` | `node --test`（`PR625-R3 C`）+ `unittest`；`read_file` 目視 `UC-21.entry-after.png`（`沒有工作台權限`）與 `F12-after.png`（`目前沒有可檢視的親帶契約`）；反向突變 5/5 全拒 | - |
| **R3-驗證範圍誠實揭露** | `run_operations.py` 新增 `EXPECTED_CLAUSES`（全 89 項子句定義）、`SCREEN_STATE_COVERAGE`（15 個 F 項 7 態揭露）及 `--render-clause-table`／`--render-screen-states`；收據綁定 `screen_state_coverage` | 舊版 `6c7b9be8` 對照表僅列 check 名稱 → 新版逐子句列「子句原文 → check + 實機值 + handoff 綁定」並寫入 15 個 F 畫面未驗狀態 | `run_operations.py` 實機 `52121164757` 突變：舊 R2 `11/11` 拒收、定向 R3 突變 `28/28` 全拒（24 初跑＋`model_pub_single_delivery=2`＋`UC-21.entry` 反向 3 項）；單鍵 `original_ids` 掃描 **`416` 鍵（`360` 綁定 / `56` 未綁定）** | **誠實聲明**：56 個未綁定鍵含 `38` 個必要格式鍵（主要為 `*_version`、`report_version_number`、`period`、`F09.models`、`KPI-valid_delivery_rate.receipt_event_id`）及 `18` 個非必要中繼鍵，僅檢核格式或存在，未宣稱跨鍵等值綁定 |

#### 63 項 `passed` 矩陣子句級 `expected → check + 實機值` 對照表（`45050e6e`／Run `52384395374`，共 87 子句列）

| # | ID | 狀態 | 子句原文 | 必要 check | 實機值來源 | 實機值（`52384395374`） | 角色 | HTTP / 交接綁定 |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `KPI-valid_delivery_rate` | `passed` | 同事件回執僅計一次 | `kpi_bound_source_visible`, `kpi_receipt_dom_count` | F21 下鑽 .analytics-drill M09 delivery_receipt 與實機回執數 | `kpi_bound_source_visible`=有效交付率來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 待結果 0 / 1 M08 audience_recipient 456…；`kpi_receipt_dom_count`=1 | `delivery-operator` | GET `^/api/v1/analytics/metrics/valid_delivery_rate/records$` (delivery-operator); handoff `KPI-valid_delivery_rate.receipt_id==flow-model.receipt_id` |
| 2 | `KPI-valid_delivery_rate` | `passed` | 依本輪期間重算分母 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | F21 指標列、來源明細與越權拒絕 | `metric`=6.67%；`denominator`=分母：各發布應交付會員次數 15 · 觀測 15 · 待結果 14；`completeness`=含未完成樣本；`source version`=M08 受眾快照／M09 權益核對與交付回執 · m08/m09:subscription:v1；`drill heading`=[有效交付率來源紀錄、有效交付率來源紀錄]；`destination heading`=通路交付；`return to F21`=#/crm/funnel；`no metrics or records after denial`=0 | `delivery-operator`, `compliance-reviewer` | GET `^/api/v1/analytics/metrics$` (delivery-operator); GET `^/api/v1/analytics/metrics$` (compliance-reviewer) |
| 3 | `KPI-automatic_reconciliation_rate` | `passed` | 指標與當輪明細可互查 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | F21 指標列、來源下鑽、回跳與越權拒絕 | `metric`=50%；`denominator`=分母：已處理的待對帳交易 2 · 觀測 1 · 待結果 0；`completeness`=完整；`source version`=M14 結算匯入匹配結果 · m14-settlement-import-v1；`drill heading`=[對帳自動匹配率來源紀錄、對帳自動匹配率來源紀錄]；`destination heading`=財務對帳；`return to F21`=#/crm/funnel；`no metrics or records after denial`=0 | `finance-operator`, `compliance-reviewer` | GET `^/api/v1/analytics/metrics$` (finance-operator); GET `^/api/v1/analytics/metrics$` (compliance-reviewer) |
| 4 | `KPI-automatic_reconciliation_rate` | `passed` | T 的對照條件為原結算批號 | `kpi_bound_source_visible`, `drill heading` | F21 下鑽 M14 settlement_import 原結算批號 | `kpi_bound_source_visible`=對帳自動匹配率來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/28 凌晨12:00:00 已納入 1 / 2 M14 settlement_import 7…；`drill heading`=[對帳自動匹配率來源紀錄、對帳自動匹配率來源紀錄] | `finance-operator` | GET `^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$` (finance-operator); handoff `KPI-automatic_reconciliation_rate.settlement_import_id==UC-15.recovered.settlement_import_id` |
| 5 | `KPI-refund_completion_time` | `passed` | 指標與當輪明細可互查 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | F21 指標列、來源下鑽、回跳與越權拒絕 | `metric`=0.002728 分鐘；`denominator`=分母：有成功回執的退款 1 · 觀測 2 · 待結果 1；`completeness`=含未完成樣本；`source version`=M14 退款請求／外部確認 · m14-refund-confirmation-v2；`drill heading`=[退款完成時間來源紀錄、退款完成時間來源紀錄]；`destination heading`=退款核決；`return to F21`=#/crm/funnel；`no metrics or records after denial`=0 | `finance-operator`, `compliance-reviewer` | GET `^/api/v1/analytics/metrics$` (finance-operator); GET `^/api/v1/analytics/metrics$` (compliance-reviewer) |
| 6 | `KPI-refund_completion_time` | `passed` | T 的對照條件為原退款 ID | `kpi_bound_source_visible`, `destination`, `source route` | F21 下鑽 M14 refund_request 與原退款 impact | `kpi_bound_source_visible`=退款完成時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 已納入 0.002728 / 1 M14 refund_request…；`destination`=#/finance/refunds/2f30cfc6-845c-4af0-b292-3935712d6d71；`source route`=#/finance/refunds/2f30cfc6-845c-4af0-b292-3935712d6d71 | `finance-operator` | GET `^/api/v1/analytics/metrics/refund_completion_time/records$` (finance-operator); GET `^/api/v1/finance/refunds/([^/]+)/impact$` (finance-operator); handoff `KPI-refund_completion_time.refund_id==UC-16.recovered.refund_id` |
| 7 | `KPI-service_cost_per_customer` | `passed` | 指標與當輪明細可互查 | `metric`, `denominator`, `completeness`, `source version`, `drill heading`, `destination heading`, `return to F21`, `no metrics or records after denial` | F21 指標列、來源下鑽、回跳與越權拒絕 | `metric`=不可計算；`denominator`=分母：各服務鏈的同期有效服務戶 — · 觀測 17 · 待結果 0；`completeness`=不可計算；`source version`=M13 履約／服務成本與期間有效服務戶 · m13-fulfillment-v1；`drill heading`=[每戶服務成本來源紀錄 · 已記錄履約（未核定工時費率）、每戶服務成本來源紀錄 · 已開立服務案件（未歸集成本）、每戶服務成本來源紀錄 · 已開立服務案件（未歸集成本）]；`destination heading`=客服一案到底；`return to F21`=#/crm/funnel；`no metrics or records after denial`=0 | `service-supervisor`, `compliance-reviewer` | GET `^/api/v1/analytics/metrics$` (service-supervisor); GET `^/api/v1/analytics/metrics$` (compliance-reviewer) |
| 8 | `KPI-service_cost_per_customer` | `passed` | T 的對照條件為含履約來源，缺核定成本 | `kpi_bound_source_visible`, `metric`, `completeness` | F21 下鑽 M13 履約來源與「不可計算」缺值呈現 | `kpi_bound_source_visible`=每戶服務成本來源紀錄 · 已記錄履約（未核定工時費率） 收合來源紀錄 尚缺完整成本清冊及可核對的同期有效服務戶。 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01…；`metric`=不可計算；`completeness`=不可計算 | `service-supervisor` | GET `^/api/v1/analytics/metrics/service_cost_per_customer/records$` (service-supervisor) |
| 9 | `keyboard` | `passed` | 焦點可見且不搶回 | `keyboard_tab_order_recorded`, `keyboard_after_query_return_ok`, `keyboard_return_focus_visible` | F01/F20 鍵盤 Tab 序與返回焦點 | `keyboard_tab_order_recorded`=true；`keyboard_after_query_return_ok`=true；`keyboard_return_focus_visible`=true | `service-agent`, `delivery-operator` | GET `^/api/v1/operations/recovery$` (delivery-operator); POST `^/api/v1/operations/recovery/([^/]+)/actions$` (delivery-operator) |
| 10 | `forms` | `passed` | 拒絕保留輸入 | `forms_blank_error`, `forms_format_error_preserved`, `forms_format_input_kept`, `forms_missing_recognition`, `forms_cross_field_input_kept` | F03/F10/F15 欄位錯誤提示與保留原輸入值 | `forms_blank_error`=請輸入訂閱申辦 ID。；`forms_format_error_preserved`=原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。；`forms_format_input_kept`=bad-contract；`forms_missing_recognition`=操作失敗：validation_failed：earned_reversal_amount requires recognition_id（d89ff05f-4f53-4761-b7fe-d5728…；`forms_cross_field_input_kept`=100 | `member-a`, `finance-operator` | POST `^/api/v1/subscriptions/applications$` (member-a); POST `^/api/v1/finance/refunds/preview$` (finance-operator) |
| 11 | `forms` | `passed` | 改正才可送 | `forms_corrected_preview_receipt`, `forms_f15_visible`, `refund_preview_sha256` | F15 修正認列後退款試算回執與 preview_sha256 | `forms_corrected_preview_receipt`=退款 100 TWD；`forms_f15_visible`=UX4-15・M14 退款案件 收款與對帳退款案件收入認列月結與匯出獎金調整 輸入退款 ID 退款 ID 開啟 原付款 ID 查詢 依原發票試算退款 原付款／狀態 f6510e02-4e0f-442…；`refund_preview_sha256`=701ef6801c67c0d25fcb4d6a807dd5317644fd8cb4c616411890b2a954ca2b7d | `finance-operator` | POST `^/api/v1/finance/refunds/preview$` (finance-operator) |
| 12 | `handoff` | `passed` | 自核或失效皆拒絕 | `maker_cannot_self_approve_refund`, `checker_sees_approval_control`, `handoff_unauthorized_denied`, `handoff_stale_version_412_visible`, `handoff_complaint_section`, `handoff_complaint_queue` | 退款自核/越權 403、恢復 412 與申訴交接佇列 | `maker_cannot_self_approve_refund`=0；`checker_sees_approval_control`=1；`handoff_unauthorized_denied`=操作失敗：forbidden：actor role is not permitted for this operation（2d5b2f9c-5699-4b04-987c-1a4b70142098）；`handoff_stale_version_412_visible`=案件已有更新，請核對新版本後再操作。；`handoff_complaint_section`=原案件交接；`handoff_complaint_queue`=交接佇列 獨立法遵／申訴 | `finance-operator`, `finance-checker`, `sales`, `delivery-operator`, `service-supervisor` | GET `^/api/v1/finance/refunds/([^/]+)(?:/impact)?$` (sales); POST `^/api/v1/operations/recovery/([^/]+)/actions$` (delivery-operator) |
| 13 | `midnight` | `passed` | 排他迄日與三筆收款相符 | `midnight:before:total`, `midnight:after:total`, `midnight:midnight:total`, `midnight:midnight:payment_ids`, `cost:sum`, `revenue:posted:3:total` | F21 台北午夜前後/跨日實收與 M14 已過帳批次 | `midnight:before:total`=1200；`midnight:after:total`=108000；`midnight:midnight:total`=109200；`midnight:midnight:payment_ids`=43ff12da-2151-4e33-8547-8bbf8399523e,7840c2be-dcad-4f1b-a909-a29dbaf6f191,2652d07e-47b2-4a5c-8f5b-b…；`cost:sum`=900.01；`revenue:posted:3:total`=104000 | `finance-operator` | GET `^/api/v1/analytics/metrics$` (finance-operator); GET `^/api/v1/analytics/service-economics$` (finance-operator); GET `^/api/v1/finance/revenue-runs/([^/]+)$` (finance-operator) |
| 14 | `flow-model` | `passed` | 同甲原約接新約 | `f03_suitability_detail`, `upgrade_effective`, `upgrade_contract_href`, `model_preceding_contract`, `legendflow_sync`, `customer_360_visible` | F03 評估、升級申辦原約/新約連結與 Customer 360 | `f03_suitability_detail`=UI-08・M03 適合度評估 適合度詳情 適合 問卷版本 m03-suitability-questionnaire-v1 · 規則版本 m03-suitability-rule-v1 核定人：3…；`upgrade_effective`=已生效；`upgrade_contract_href`=#/contracts/8d6f642b-b0a4-4011-a2d6-c154b416d6ac；`model_preceding_contract`=7ee2a476-0083-49f6-98a5-c0b46db71dc3；`legendflow_sync`=UI-04・M02 申請審查 訂閱進度 重新查詢 申辦狀態 已承接 方案成交總額 2400.00 TWD 客簽 已驗證 2026-12-28T21:01:21.294071Z KYC 通過 適合度 …；`customer_360_visible`=UI-02・M01 Customer 360 CUSTOMER 360 合成客戶甲 b986c8f6-598f-49bd-92ee-17ec806c5e23 · active 更正白名單資料 依權限… | `suitability-reviewer`, `member-a`, `cms-operator` | GET `^/api/v1/subscriptions/applications/([^/]+)$` (member-a); GET `^/api/v1/customers/([^/]+)/360$` (cms-operator); handoff `flow-model.preceding_contract_id==flow-standard.contract_id` |
| 15 | `flow-model` | `passed` | 模型事件到唯一受理 | `model_decision_inbox_visible`, `model_version_visible`, `model_bundle_visible`, `model_publication_visible`, `model_pub_single_delivery`, `model_delivery_visible`, `model_delivery_state`, `model_delivery_receipt` | 決策事件、簽章版、發布、唯一交付數=1、delivered 狀態與回執/事件 | `model_decision_inbox_visible`=事件詳情 返回佇列 模型組合 · MODEL-SYN-01 · 已交研究 決策與持倉 增持 TWSE 2330 依模型風險預算增加持倉（合成示例）。 權重差異 市場／標的 變動前 變動後 百分點差 …；`model_version_visible`=UI-16・M07 簽章並自動發布 查看所有報告版本 資格憑證 ID 簽署確認 將簽的精確版本 a7ae46c5-64eb-4895-9626-7a174c5f5b65（v2） 內容雜湊 b2b3f…；`model_bundle_visible`=UI-16・M07 簽章並自動發布 查看所有報告版本 資格憑證 ID 簽署確認 將簽的精確版本 a7ae46c5-64eb-4895-9626-7a174c5f5b65（v2） 內容雜湊 b2b3f…；`model_publication_visible`=UI-17・M08 發布詳情 開啟發布報告 更正工作頁 原發布 2ca7f613-24be-4838-9368-b7a6fa61019c 已送內容永久可稽核；更正不會覆寫原訊息，只會新增關聯。 原內…；`model_pub_single_delivery`=1；`model_delivery_visible`=重驅與收件對帳 2ca7f613-24be-4838-9368-b7a6fa61019c 目前狀態：delivered・已嘗試 1 次・上次 provider ref：synthetic-2ca7f…；`model_delivery_state`=重驅與收件對帳 2ca7f613-24be-4838-9368-b7a6fa61019c 目前狀態：delivered・已嘗試 1 次・上次 provider ref：synthetic-2ca7f…；`model_delivery_receipt`=回執 a2d5a05c-9f26-4641-8b6e-e9e3dc7f61c8 · 事件 c559fad4-f55e-4498-b0f6-6248986d9335 | `research-supervisor`, `analyst`, `service-agent`, `delivery-operator` | GET `^/api/v1/decision-cases/([^/]+)$` (research-supervisor); GET `^/api/v1/report-versions/([^/]+)$` (analyst); GET `^/api/v1/publications/([^/]+)$` (service-agent); GET `^/api/v1/deliveries$` (delivery-operator) |
| 16 | `flow-standard` | `passed` | 甲同服務履約 35 分鐘 | `standard_customer`, `fulfillment_35_min`, `fulfillment_contract_service`, `cost_unavailable_no_invented_rate`, `standard_cost_drill_visible` | Customer 360、F14 35 分鐘工時與 F21 每戶成本不可計算來源 | `standard_customer`=UI-02・M01 Customer 360 CUSTOMER 360 合成客戶甲 b986c8f6-598f-49bd-92ee-17ec806c5e23 · active 更正白名單資料 依權限…；`fulfillment_35_min`=已說明核准研究・35 分鐘・2026-12-28T21:01:22.254253Z 合成研究說明 契約服務 382b0261-6838-4812-bfa5-722b50b94a4f・研究版本 d15…；`fulfillment_contract_service`=契約服務 382b0261-6838-4812-bfa5-722b50b94a4f・研究版本 d1524806-b62d-4999-9a29-22aa20086060；`cost_unavailable_no_invented_rate`=每戶服務成本 已歸集分攤的服務成本 ÷ 同期有效服務戶 不可計算 分母：各服務鏈的同期有效服務戶 — · 觀測 17 · 待結果 0 已記錄履約（未核定工時費率） · 不可計算 · 分母 — 尚缺完…；`standard_cost_drill_visible`=每戶服務成本來源紀錄 收合來源紀錄 尚缺完整成本清冊及可核對的同期有效服務戶。 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 來源觀測 0 / 0 M1… | `cms-operator`, `analyst-signer`, `service-supervisor` | GET `^/api/v1/customers/([^/]+)/360$` (cms-operator); GET `^/api/v1/service-cases/([^/]+)$` (analyst-signer); GET `^/api/v1/analytics/metrics/service_cost_per_customer/records$` (service-supervisor) |
| 17 | `flow-private` | `passed` | 乙原授權連同一事件及收件人 | `advisor_sees_portfolio`, `supervisor_sees_portfolio`, `private_auth_history_visible`, `private_adoption_not_execution`, `member_a_isolated`, `private_version_visible`, `private_bundle_visible`, `private_delivery_visible` | F12 授權履歷、甲隔離、補研簽版與乙單筆交付 | `advisor_sees_portfolio`=89fe0428-79d2-5f99-bbf8-72c93b663c45；`supervisor_sees_portfolio`=89fe0428-79d2-5f99-bbf8-72c93b663c45；`private_auth_history_visible`=授權履歷 版本 1・2026-12-28T21:01:40.425598Z・分析與回報；`private_adoption_not_execution`=回報歷史 2026-12-28T21:01:40.579109Z・未採納・決策 8d64484f-724f-4f18-9264-1aadae8ce809・授權版本 1 個別補充分析・報告版本 cec…；`member_a_isolated`=UI-06・M02 服務權限 會員專屬 Portfolio 撤回本人資料授權 目前沒有可撤回的資料授權。 目前沒有可檢視的親帶契約。 安全執行模式 本機環境只使用合成資料與 local provid…；`private_version_visible`=UI-16・M07 簽章並自動發布 查看所有報告版本 資格憑證 ID 簽署確認 將簽的精確版本 b79e7ada-4300-43e4-8ce7-85d77c8b666e（v2） 內容雜湊 b2b3f…；`private_bundle_visible`=UI-16・M07 簽章並自動發布 查看所有報告版本 資格憑證 ID 簽署確認 將簽的精確版本 b79e7ada-4300-43e4-8ce7-85d77c8b666e（v2） 內容雜湊 b2b3f…；`private_delivery_visible`=UI-18・M09 通路交付 返回原工作清單 查詢訊號投遞原筆與安全恢復 發布 caa4235d-04c5-42dd-b08a-bb4e71512068 會員 ID 共 1 筆 · 未知 0 · 失… | `member-portfolio-advisor`, `member-portfolio-supervisor`, `member-b`, `member-a`, `analyst`, `delivery-operator` | GET `^/api/v1/member-portfolio-workspaces/([^/]+)$` (member-b); GET `^/api/v1/member-portfolio-workspaces$` (member-a); GET `^/api/v1/deliveries$` (delivery-operator) |
| 18 | `F01` | `passed` | service-agent-2 退回 support.draft | `F01_draft`, `F01_returned`, `F01_approval_id` | F14 回覆草稿核定退回紀錄與 approval_id | `F01_draft`=草稿 adead724-0570-4fdc-b03f-7a2ad34d81c7；`F01_returned`=reject · human_reviewed；`F01_approval_id`=1c4484f3-2767-4879-a217-b6abc1bafe5c | `service-agent-2` | POST `^/api/v1/service-response-drafts/([^/]+)/approval$` (service-agent-2) |
| 19 | `F01` | `passed` | service-supervisor 指派 complaint | `F01_assigned` | F14 申訴指派獨立承辦 header | `F01_assigned`=合成客服受理 行政客服與申訴・已指派 承辦人 fd93c2e1-023b-5aa7-a83c-30af43b1dea1・首次回應期限 2026-12-29T21:01:33.437565Z 交接佇列… | `service-supervisor` | POST `^/api/v1/service-cases/([^/]+)/assignment$` (service-supervisor) |
| 20 | `F01` | `passed` | 返回不搶焦點 | `F01_visible`, `F01_filter_preserved`, `F01_return_focus_scroll`, `F01_focus_during_loading`, `F01_user_focus` | F01 工作清單篩選、捲動與載入中移焦結果 | `F01_visible`=UI-01・共用工作台・跨模組 我的工作 顯示狀態 全部待辦 待我決定 等待外部結果 外部結果未知 逾期或阻塞 近期完成 12 項工作 服務與客服・billing 近期完成 合成瀏覽器驗收案件 1 …；`F01_filter_preserved`=completed；`F01_return_focus_scroll`=true；`F01_focus_during_loading`=true；`F01_user_focus`=true | `service-agent` | GET `^/api/v1/work-items$` (service-agent) |
| 21 | `F02` | `passed` | 隔離版無上架動作 | `F02_quarantined`, `F02_quarantined_state`, `F02_isolated_id` | F02 快照 v1 狀態「來源／績效隔離」與按鈕數=0 | `F02_quarantined`=0；`F02_quarantined_state`=來源／績效隔離；`F02_isolated_id`=bf1f2dca-3979-43bc-b373-b5fcfb364567 | `research-supervisor` | GET `^/api/v1/catalog/portfolios$` (research-supervisor) |
| 22 | `F02` | `passed` | 新版待產品驗證 | `F02_pending_product`, `F02_listing_pending_product`, `F02_pending_research`, `F02_pending_compliance`, `F02_approved`, `F02_paused` | F02 快照 v2 初始「待產品核對／尚未上架」與三方審查流程 | `F02_pending_product`=待產品核對；`F02_listing_pending_product`=尚未上架；`F02_pending_research`=待研究核對；`F02_pending_compliance`=待法遵核准；`F02_approved`=已核准上架；`F02_paused`=已暫停 | `product-operator`, `research-supervisor`, `compliance-reviewer` | POST `^/api/v1/catalog/portfolios/([^/]+)/reviews$` (product-operator); POST `^/api/v1/catalog/portfolios/([^/]+)/reviews$` (research-supervisor); POST `^/api/v1/catalog/portfolios/([^/]+)/reviews$` (compliance-reviewer) |
| 23 | `F03` | `passed` | 輸入甲 customer_id 後符合 | `F03_visible`, `F03_eligible_visible` | F03 查詢客戶甲後「符合資格」模型列 | `F03_visible`=UI-08・M03 適合度評估 適合度詳情 適合 問卷版本 m03-suitability-questionnaire-v1 · 規則版本 m03-suitability-rule-v1 核定人：3…；`F03_eligible_visible`=低風險模型 · 符合資格 · 符合目前規則 | `suitability-reviewer` | GET `^/api/v1/customers/([^/]+)/portfolio-matching$` (suitability-reviewer) |
| 24 | `F03` | `passed` | 排除及待確認分列 | `F03_exclusion_visible`, `F03_needs_review_visible` | F03「已排除」與「需釐清」相異模型列 | `F03_exclusion_visible`=跨境模型 · 已排除 · 市場受限制；`F03_needs_review_visible`=待確認模型 · 需釐清 · 固定方案或上架版本待確認 | `suitability-reviewer` | GET `^/api/v1/customers/([^/]+)/portfolio-matching$` (suitability-reviewer) |
| 25 | `F04` | `passed` | 衝突無法接手 | `F04_visible`, `F04_source`, `F04_cannot_take` | F04 異 hash 隔離中與接手按鈕數=0 | `F04_visible`=模型組合 · MODEL-SYN-01 · 異 hash 隔離中；`F04_source`=c74aba31b7fce5e520aceeed3af0353aa31219ffe29daa3701884d44bd945759；`F04_cannot_take`=0 | `research-supervisor` | GET `^/api/v1/decision-cases/([^/]+)$` (research-supervisor) |
| 26 | `F04` | `passed` | 補證案可退來源 | `F04_before`, `F04_after`, `F04_received_once`, `F04_event_visible`, `F04_assigned`, `F04_review`, `F04_review_href`, `F04_history` | F04 補證案重啟、補研、指派與研究覆核連結 | `F04_before`=5%；`F04_after`=8%；`F04_received_once`=1；`F04_event_visible`=39e06ad9-04fe-4278-aeee-6d04efc663fd；`F04_assigned`=已指派分析師 7f5577ea-609b-55cb-917a-88b8471db849；`F04_review`=開啟研究覆核案件；`F04_review_href`=#/reviews/9a046ddf-25a2-54b5-9a66-372311bd78d6；`F04_history`=f04_assign_research | `research-supervisor` | POST `^/api/v1/decision-cases/([^/]+)/actions$` (research-supervisor) |
| 27 | `F08` | `passed` | 原款扣費後與入帳相符 | `F08_visible`, `F08_trace_amounts`, `F08_trace_recognition_run`, `F08_revenue_visible` | F08 付款追溯總額/費用/淨額與同批認列 | `F08_visible`=UI-28・M14 財務對帳 收款與對帳退款案件收入認列月結與匯出獎金調整 原付款 ID 查詢 原付款／狀態 f6510e02-4e0f-4429-bd6c-95d744e9e2d9 · paid …；`F08_trace_amounts`=36000 TWD ／ 720 TWD ／ 35280 TWD；`F08_trace_recognition_run`=671b064b-1118-4151-9e3e-709e8a91a313；`F08_revenue_visible`=批次 671b064b-1118-4151-9e3e-709e8a91a313 | `finance-operator` | GET `^/api/v1/finance/payments/([^/]+)/trace$` (finance-operator); GET `^/api/v1/finance/revenue-runs/([^/]+)$` (finance-operator) |
| 28 | `F08` | `passed` | 未配對獨立列 | `uc15_original_source`, `uc15_returned_recorded`, `uc15_returned_evidence` | F08 差異來源、覆核證據與採認狀態 | `uc15_original_source`=差異 f9879546-14c5-4c07-aae8-a507a3a8f9dc；`uc15_returned_recorded`=狀態 resolved · 覆核人 e5c4b37e-e5f5-557f-a546-c1d709ec0c85；`uc15_returned_evidence`=覆核證據 d875bbef-e98e-5373-a88b-b4224e4adef8 | `finance-checker` | POST `^/api/v1/finance/reconciliation-items/([^/]+)/resolution$` (finance-checker) |
| 29 | `F09` | `passed` | 模型月費 1200 | `F09_sales_plan_visible`, `F09_capacity` | F09 模型訊號訂閱價格 1200.00 TWD／月與容量 | `F09_sales_plan_visible`=1200.00 TWD／月；`F09_capacity`=容量 10 個模型 | `sales` | GET `^/api/v1/subscriptions/plans$` (sales) |
| 30 | `F09` | `passed` | 且無改價權 | `F09_sales_queue_denied`, `F09_sales_cannot_order`, `F09_no_disabled_purchase`, `F09_no_price_edit_input` | F09 業務無權佇列、無下單鈕、無停用方案鈕與無改價輸入 | `F09_sales_queue_denied`=UI-03・M01 申請佇列 固定服務方案 合成方案 · 正式制度核定 TBD 模型訊號訂閱 按所選合資格模型提供訊號 1200.00 TWD／月 容量 10 個模型 可受理合成申辦 標準會員 共用…；`F09_sales_cannot_order`=0；`F09_no_disabled_purchase`=0；`F09_no_price_edit_input`=0 | `sales`, `member-a` | GET `^/api/v1/applications$` (sales); GET `^/api/v1/subscriptions/plans$` (member-a) |
| 31 | `F10` | `passed` | 兩模型 2400 | `F10_error_preserved`, `F10_input_kept`, `F10_new_app_progress_visible`, `F10_withdrawn_visible`, `F10_visible`, `F10_total_amount`, `F10_models_count`, `F10_models_visible`, `F10_contract_effective`, `F10_contract_href`, `F10_legendflow_sync`, `F10_preceding_contract` | F10 格式錯保值、新稿撤回、升級案 2400.00 TWD／兩模型／已生效／回執 | `F10_error_preserved`=原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。；`F10_input_kept`=bad-contract；`F10_new_app_progress_visible`=訂閱進度；`F10_withdrawn_visible`=已放棄；`F10_visible`=UI-04・M02 申請審查 訂閱進度 重新查詢 申辦狀態 已承接 方案成交總額 2400.00 TWD 客簽 已驗證 2026-12-28T21:01:21.294071Z KYC 通過 適合度 …；`F10_total_amount`=2400.00 TWD；`F10_models_count`=2；`F10_models_visible`=MODEL-SYN-01、model-b；`F10_contract_effective`=已生效；`F10_contract_href`=#/contracts/8d6f642b-b0a4-4011-a2d6-c154b416d6ac；`F10_legendflow_sync`=已收到合成回執 synthetic-legendflow:bc2f5477-f182-4fb2-b74a-4201c43e4ed5 · 2026-12-28T21:01:30.232151Z；`F10_preceding_contract`=7ee2a476-0083-49f6-98a5-c0b46db71dc3 | `member-a` | POST `^/api/v1/subscriptions/applications$` (member-a); GET `^/api/v1/subscriptions/applications/([^/]+)$` (member-a) |
| 32 | `F10` | `passed` | 拒絕另案不影響原契約 | `F10_rejected_status`, `F10_rejected_preceding_contract`, `F10_original_contract_effective`, `F10_original_not_terminated` | F10 開啟 upgrade.rejected 驗拒絕，再由 contract-operator 驗原約仍 effective/未終止 | `F10_rejected_status`=拒絕；`F10_rejected_preceding_contract`=7ee2a476-0083-49f6-98a5-c0b46db71dc3；`F10_original_contract_effective`=effective；`F10_original_not_terminated`=未終止 | `member-a`, `contract-operator` | GET `^/api/v1/subscriptions/applications/([^/]+)$` (member-a); GET `^/api/v1/contracts/([^/]+)$` (contract-operator); handoff `F10.rejected_application_id==X4.rejected_application_id` |
| 33 | `F12` | `passed` | 投組只綁乙 | `F12_contract_visible`, `F12_portfolio_visible`, `F12_history`, `F12_withdraw`, `F12_member_a_isolated`, `F12_member_a_no_b_contract` | F12 顧問/乙檢視原授權，並切換甲驗證無乙契約 | `F12_contract_visible`=UI-06・M02 服務權限 會員專屬 Portfolio 親帶契約 工作區狀態 4874034b-2f38-43da-b866-bc8e5b7cb6d5 專屬投組可使用 安全執行模式 本機環境只使…；`F12_portfolio_visible`=89fe0428-79d2-5f99-bbf8-72c93b663c45；`F12_history`=授權履歷 版本 1・2026-12-28T21:01:40.425598Z・分析與回報；`F12_withdraw`=撤回資料授權；`F12_member_a_isolated`=UI-06・M02 服務權限 會員專屬 Portfolio 撤回本人資料授權 目前沒有可撤回的資料授權。 目前沒有可檢視的親帶契約。 安全執行模式 本機環境只使用合成資料與 local provid…；`F12_member_a_no_b_contract`=0 | `member-portfolio-advisor`, `member-b`, `member-a` | GET `^/api/v1/member-portfolio-workspaces/([^/]+)$` (member-b); GET `^/api/v1/member-portfolio-workspaces$` (member-a); handoff `F12.contract_id==flow-private.contract_id` |
| 34 | `F12` | `passed` | 採納非成交 | `F12_member_report_visible` | F12 會員乙回報區顯示「執行狀態未知」 | `F12_member_report_visible`=UI-06・M02 服務權限 會員專屬 Portfolio 返回契約清單 契約 4874034b-2f38-43da-b866-bc8e5b7cb6d5 專屬投組可使用・工作區版本 4 親帶權益效期… | `member-b` | GET `^/api/v1/member-portfolio-workspaces/([^/]+)$` (member-b) |
| 35 | `F14` | `passed` | 顧問履約與行政案件分開 | `F14_visible`, `F14_internal_note_separated`, `F14_timeline_internal_separated`, `F14_inbound_visible`, `F14_response_draft` | F14 雙佇列切換、內部筆記與對客來訊分離、回覆草稿 | `F14_visible`=UI-27・M13 客服一案到底 返回原工作清單 返回佇列 處理與履約 案件歷程 案件詳情 帳單與服務期間 2a1e2250-737f-4170-ac6a-f6484fecce12 · assign…；`F14_internal_note_separated`=0；`F14_timeline_internal_separated`=內部筆記：F14 內部處理筆記（不對客顯示）；`F14_inbound_visible`=F14 合成來訊摘要；`F14_response_draft`=草稿 34a0798e-14e0-4726-912a-037ea3b17496 | `service-agent` | POST `^/api/v1/service-cases/([^/]+)/interactions$` (service-agent); POST `^/api/v1/service-cases/([^/]+)/response-drafts$` (service-agent) |
| 36 | `F14` | `passed` | 投訴待獨立人 | `F14_handoff_visible` | F14 申訴案件顯示「獨立法遵／申訴」 | `F14_handoff_visible`=交接佇列 獨立法遵／申訴 | `service-supervisor` | GET `^/api/v1/service-cases/([^/]+)$` (service-supervisor) |
| 37 | `F15` | `passed` | 原案已確認 | `F15_visible`, `F15_confirmed_state`, `F15_journal_visible`, `forms_corrected_preview_receipt`, `refund_preview_sha256` | F15 試算回執、原退款「外部成功，已調帳」與調帳分錄 | `F15_visible`=UX4-15・M14 退款案件 收款與對帳退款案件收入認列月結與匯出獎金調整 輸入退款 ID 退款 ID 開啟 原付款 ID 查詢 依原發票試算退款 原付款／狀態 f6510e02-4e0f-442…；`F15_confirmed_state`=外部成功，已調帳；`F15_journal_visible`=UI-29・M14 退款核決 收款與對帳退款案件收入認列月結與匯出獎金調整 退款 2f30cfc6-845c-4af0-b292-3935712d6d71 重查進度 目前進度 外部成功，已調帳 申請…；`forms_corrected_preview_receipt`=退款 100 TWD；`refund_preview_sha256`=701ef6801c67c0d25fcb4d6a807dd5317644fd8cb4c616411890b2a954ca2b7d | `finance-operator` | POST `^/api/v1/finance/refunds/preview$` (finance-operator); GET `^/api/v1/finance/refunds/([^/]+)/impact$` (finance-operator) |
| 38 | `F15` | `passed` | 待核案僅異人可核決 | `F15_pending_actors`, `F15_pending_maker_cannot_approve` | F15 開 pending impact 驗製作/核准人 ID 相異，製作人無「送出覆核決定」鈕 | `F15_pending_actors`=21d700ea-4060-54df-a142-90a34fbdd373 ／ e5c4b37e-e5f5-557f-a546-c1d709ec0c85；`F15_pending_maker_cannot_approve`=0 | `finance-operator` | GET `^/api/v1/finance/refunds/([^/]+)/impact$` (finance-operator); handoff `F15.pending_id==UC-16.normal.refund_id` |
| 39 | `F16` | `passed` | 付款轉介只向專責揭露 | `aml_restricted_heading`, `F16_payment`, `F16_supervisor_case`, `sales_neutral_panel`, `F16_no_attachments` | F16 專責/主管受限視圖與業務中性面板無附件 | `aml_restricted_heading`=UI-09・M04 檢核狀態與工作佇列 AML/CFT 受限工作區 案件、申請或原付款 ID 搜尋受限案件 清除搜尋 AML 受限案件工作佇列 案件 目前階段 風險等級 下次覆核 52484a80-…；`F16_payment`=UI-10・M04 檢核工作詳情 返回工作佇列 案件 52484a80-8996-470c-b474-60e215588252 目前階段：已解除（版本 6） 下一步 已恢復一般作業 申請 ID 3b…；`F16_supervisor_case`=UI-10・M04 檢核工作詳情 返回工作佇列 案件 52484a80-8996-470c-b474-60e215588252 目前階段：已解除（版本 6） 下一步 已恢復一般作業 申請 ID 3b…；`sales_neutral_panel`=UI-09・M04 檢核狀態與工作佇列 申請檢核狀態 申請 ID 查詢 全部申請 申請 檢核狀態 2a781bc4-99f2-45bc-94f4-be0270b247e9 已通過 3b602140-…；`F16_no_attachments`=0 | `aml-officer`, `aml-supervisor`, `sales` | GET `^/api/v1/aml/cases/([^/]+)$` (aml-officer); GET `^/api/v1/aml/cases/([^/]+)$` (aml-supervisor); GET `^/api/v1/aml/check-statuses$` (sales) |
| 40 | `F17` | `passed` | 送審中不可套用未核用途 | `F17_policy_heading`, `F17_policy_tbd`, `F17_dedicated_member_portfolio`, `F17_reviewed_policy`, `F17_maker`, `F17_checker` | F17 制度異人退回紀錄、模型 TBD 關閉與親帶仍允許 | `F17_policy_heading`=制度版本與公司核定；`F17_policy_tbd`=公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉；`F17_dedicated_member_portfolio`=公司核定 已核定 · 對客顯示 已允許 · 服務啟用 已允許；`F17_reviewed_policy`=948525c0c18d057b34b38389f1a9884106ce553713dc5fd5f03bf8fe32896370；`F17_maker`=v1 · 退回補正 · 提案人 fd93c2e1-023b-5aa7-a83c-30af43b1dea1；`F17_checker`=退修 · 2026-12-28T21:01:38.513554Z · 2cf8d7dc-50e5-567c-85c6-2b7d56805872 | `compliance-reviewer` | GET `^/api/v1/compliance/policies$` (compliance-reviewer); handoff `F17.material_id==UC-18.exception.material_id` |
| 41 | `F18` | `passed` | 封包可查 | `audit_plans_heading`, `F18_event`, `F18_evidence_pack`, `F18_paper`, `F18_report`, `F18_reviewed_report` | F18 稽核樣本、證據包 SHA-256、底稿與董事會報告 | `audit_plans_heading`=[年度／專案稽核、年度／專案稽核]；`F18_event`=m14.record_control_exception · 2026-12-28T21:01:22.953303Z · 32 分鐘 合成控制抽樣 · 選樣 2026-12-28T21:01:25.…；`F18_evidence_pack`=UI-32・M14 稽核證據 原始稽核證據稽核計畫與改善 年度／專案稽核 重新載入新增稽核計畫 合成財務抽查 · 專案 · 報告已留存 合成財務抽查 專案 · 報告已留存 · 制度狀態 TBD · …；`F18_paper`=UX4 合成查核底稿；`F18_report`=UI-32・M14 稽核證據 原始稽核證據稽核計畫與改善 年度／專案稽核 重新載入新增稽核計畫 合成財務抽查 · 專案 · 報告已留存 合成財務抽查 專案 · 報告已留存 · 制度狀態 TBD · …；`F18_reviewed_report`=UI-32・M14 稽核證據 原始稽核證據稽核計畫與改善 年度／專案稽核 重新載入新增稽核計畫 合成財務抽查 · 專案 · 報告已留存 合成財務抽查 專案 · 報告已留存 · 制度狀態 TBD · … | `internal-auditor`, `audit-reviewer` | GET `^/api/v1/audit/plans/([^/]+)/samples/([^/]+)/evidence$` (internal-auditor); GET `^/api/v1/audit/plans/([^/]+)$` (audit-reviewer) |
| 42 | `F18` | `passed` | 受查人不得核結 | `F18_remediation_actor`, `F18_close_review_actor`, `F18_owner_cannot_close`, `F18_owner_sees_closed_finding` | F18 補正與複查結案 actor_id 相異，audit-finance-owner 無「提交獨立複查」鈕 | `F18_remediation_actor`=補正 2026-12-28T21:03:41.891477Z · 5db65553-4679-5628-9d56-e5feb796c6bf · 依複查意見完成補正說明；`F18_close_review_actor`=複查結案 · 2026-12-28T21:03:42.406855Z · f0450806-07e0-5931-b40d-1fd3acd5d570 · uc20_independent_close …；`F18_owner_cannot_close`=0；`F18_owner_sees_closed_finding`=UX4 合成缺失項目 · 已結案 | `audit-finance-owner`, `audit-reviewer` | GET `^/api/v1/audit/workspace$` (audit-finance-owner); handoff `F18.finding_id==UC-20.recovered.finding_id` |
| 43 | `F20` | `passed` | 查原及交接不重送 | `F20_original`, `F20_query_receipt`, `F20_handoff_receipt`, `F20_same_focus`, `F20_dual_scroll_restored` | F20 查原/交接回執、同列焦點與雙容器捲動還原 | `F20_original`=1843e2d4-8ebe-4e85-bae3-52eb19fde167；`F20_query_receipt`=已查詢原筆，請核對供應商觀察與原業務狀態。；`F20_handoff_receipt`=已記錄交接給交付作業員。；`F20_same_focus`=true；`F20_dual_scroll_restored`=true | `delivery-operator` | POST `^/api/v1/operations/recovery/([^/]+)/actions$` (delivery-operator) |
| 44 | `F20` | `passed` | 切角色不殘留 | `no_residual_recovery_rows_after_switch` | F20 切換 member-a 後佇列零列殘留 | `no_residual_recovery_rows_after_switch`=0 | `member-a` | GET `^/api/v1/operations/recovery$` (member-a) |
| 45 | `F21` | `passed` | 同期間同版可回查 | `snapshot`, `metric`, `source version`, `denominator`, `drill heading`, `kpi_bound_source_visible`, `destination heading`, `source route`, `return to F21`, `F21_midnight_before_snapshot`, `F21_midnight_before_total`, `F21_midnight_after_snapshot`, `F21_midnight_after_total`, `f21_denied_visible`, `no metrics or records after denial` | F21 同版下鑽綁原批號、切換 midnight.dates 台北午夜前後期間及拒讀 | `snapshot`=2026-12-27 至 2026-12-31（不含） · Asia/Taipei · 快照 2026/12/29 清晨5:03:14 · 指標口徑 ux4-kpi-v2；`metric`=50%；`source version`=M14 結算匯入匹配結果 · m14-settlement-import-v1；`denominator`=分母：已處理的待對帳交易 2 · 觀測 1 · 待結果 0；`drill heading`=[對帳自動匹配率來源紀錄、對帳自動匹配率來源紀錄]；`kpi_bound_source_visible`=對帳自動匹配率來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/28 凌晨12:00:00 已納入 1 / 2 M14 settlement_import 7…；`destination heading`=財務對帳；`source route`=#/finance/reconciliation；`return to F21`=#/crm/funnel；`F21_midnight_before_snapshot`=2026-12-25 至 2026-12-26（不含） · Asia/Taipei · 快照 2026/12/29 清晨5:03:15 · 指標口徑 ux4-kpi-v2；`F21_midnight_before_total`=1200；`F21_midnight_after_snapshot`=2026-12-26 至 2026-12-27（不含） · Asia/Taipei · 快照 2026/12/29 清晨5:03:15 · 指標口徑 ux4-kpi-v2；`F21_midnight_after_total`=108000；`f21_denied_visible`=目前身分無權查看此資料。；`no metrics or records after denial`=0 | `finance-operator`, `compliance-reviewer` | GET `^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$` (finance-operator); GET `^/api/v1/analytics/service-economics$` (finance-operator); GET `^/api/v1/analytics/metrics$` (compliance-reviewer); handoff `F21.settlement_import_id==UC-15.recovered.settlement_import_id` |
| 46 | `F21` | `passed` | 缺值不補零 | `F21_unavailable_metric`, `F21_unavailable_completeness` | F21 有權角色下缺值指標顯示「不可計算」且非 0 | `F21_unavailable_metric`=不可計算；`F21_unavailable_completeness`=不可計算 | `finance-operator` | GET `^/api/v1/analytics/metrics$` (finance-operator) |
| 47 | `X2` | `passed` | 甲及撤權後原受派人無權 | `x2_member_a_empty`, `x2_member_b_has_contract`, `x2_withdrawal_confirmed`, `x2_advisor_revoked`, `x2_supervisor_revoked` | F12 甲空清單、乙撤權、顧問與主管皆無權 | `x2_member_a_empty`=UI-06・M02 服務權限 會員專屬 Portfolio 撤回本人資料授權 目前沒有可撤回的資料授權。 目前沒有可檢視的親帶契約。 安全執行模式 本機環境只使用合成資料與 local provid…；`x2_member_b_has_contract`=UI-06・M02 服務權限 會員專屬 Portfolio 撤回本人資料授權 契約 4874034b-2f38-43da-b866-bc8e5b7cb6d5 · 授權第 1 版 · 會員執行回報、專…；`x2_withdrawal_confirmed`=已撤回資料授權。；`x2_advisor_revoked`=UI-06・M02 服務權限 會員專屬 Portfolio 目前沒有可檢視的親帶契約。 安全執行模式 本機環境只使用合成資料與 local provider。未整合、空清單或 mock 回應都不代表…；`x2_supervisor_revoked`=UI-06・M02 服務權限 會員專屬 Portfolio 親帶契約 工作區狀態 4874034b-2f38-43da-b866-bc8e5b7cb6d5 待會員確認資料用途 安全執行模式 本機環境… | `member-a`, `member-b`, `member-portfolio-advisor`, `member-portfolio-supervisor` | GET `^/api/v1/member-portfolio-workspaces$` (member-a); POST `^/api/v1/member-portfolio-workspaces/([^/]+)/authorization$` (member-b); GET `^/api/v1/member-portfolio-workspaces$` (member-portfolio-advisor) |
| 48 | `X4` | `passed` | 拒絕案保留有效原約 | `x4_rejected_status`, `x4_original_effective`, `x4_service`, `x4_right`, `x4_decision`, `x4_not_terminated` | F10 拒絕申辦與契約作業員檢視原約 effective/active/未終止 | `x4_rejected_status`=拒絕；`x4_original_effective`=effective；`x4_service`=RESEARCH_ACCESS；`x4_right`=active；`x4_decision`=9d1ee1b2-1f30-4068-872a-727b0c313cf2；`x4_not_terminated`=未終止 | `member-a`, `contract-operator` | GET `^/api/v1/subscriptions/applications/([^/]+)$` (member-a); GET `^/api/v1/contracts/([^/]+)$` (contract-operator) |
| 49 | `X5` | `passed` | 未凍結不可發布 | `x5_draft_visible`, `x5_v1_returned_visible`, `x5_stale_review_412_visible`, `x5_current_version`, `x5_freeze_label`, `x5_scope_pending_visible`, `x5_control_publication`, `x5_control_delivery`, `x5_draft_cannot_freeze`, `x5_zero_publication_for_draft`, `x5_zero_delivery_for_draft` | F05 退回、舊版 412、範圍未定凍結禁用與發布/交付零筆 | `x5_draft_visible`=UI-14・M06 Servant 修訂協作 決策來源 · 模型組合 · 200a2dce-64ac-43f3-a031-ae054e1a19b7 指派給我 研究工作頁 決策與研究依據 決策事件 2…；`x5_v1_returned_visible`=已記錄 v1 的退回修訂。；`x5_stale_review_412_visible`=版次已更新，請重新核對後送出。；`x5_current_version`=v2；`x5_freeze_label`=凍結此版本；`x5_scope_pending_visible`=發布範圍待整合驗證，此版可編修及覆核。；`x5_control_publication`=UI-17・M08 發布詳情 返回原工作清單 發布監控 由簽章到各通路結果 快照時間（as_of）：2026/12/29 上午5:03:01 發布 ID 狀態 受眾人數 發布時間 操作 17e64a…；`x5_control_delivery`=UI-18・M09 通路交付 返回原工作清單 查詢訊號投遞原筆與安全恢復 會員 ID 共 15 筆 · 未知 11 · 失敗 0 · 停止 0 · 已送達 1 更新回執 投遞監控表 通路交付 快照時…；`x5_draft_cannot_freeze`=true；`x5_zero_publication_for_draft`=false；`x5_zero_delivery_for_draft`=false | `analyst`, `analyst-reviewer`, `service-agent`, `delivery-operator` | POST `^/api/v1/review-cases/([^/]+)/research-versions/([^/]+)/review$` (analyst-reviewer); GET `^/api/v1/publications$` (service-agent); GET `^/api/v1/deliveries$` (delivery-operator) |
| 50 | `X6` | `passed` | 查原時撤權不得殘留 | `x6_sign_disabled`, `x6_return_same_row`, `x6_revoked_alert`, `x6_original_id`, `x6_return_focus_visible`, `x6_return_collapsed`, `x6_single_lookup_post`, `x6_no_residual_actions`, `x6_no_m07_panels`, `x6_kpi_no_drill`, `x6_no_residual_rows`, `x6_no_residual_facts`, `x6_version_denied`, `x6_kpi_denied`, `x6_reviewer_sees_pending`, `x6_reviewer_original_id` | F20 查中撤權、焦點還原、無殘留與 KPI 拒讀 | `x6_sign_disabled`=true；`x6_return_same_row`=true；`x6_revoked_alert`=找不到原業務物件，或合成恢復工作區尚未啟用。；`x6_original_id`=6bcaf9b0-eee6-449e-8e99-c10148eeeb08；`x6_return_focus_visible`=true；`x6_return_collapsed`=true；`x6_single_lookup_post`=1；`x6_no_residual_actions`=0；`x6_no_m07_panels`=0；`x6_kpi_no_drill`=0；`x6_no_residual_rows`=0；`x6_no_residual_facts`=0；`x6_version_denied`=無權限或版本不存在。；`x6_kpi_denied`=經營分析與單位服務經濟 資料模式 已接通的模組資料 合成對帳情境 起始日 結束日（不含） 套用 目前身分無權查看此資料。 重試；`x6_reviewer_sees_pending`=Unknown 未解時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:37 待結果 0 / 0 M07 signature_unkno…；`x6_reviewer_original_id`=6bcaf9b0-eee6-449e-8e99-c10148eeeb08 | `compliance-reviewer`, `analyst-reviewer` | POST `^/api/v1/operations/recovery/([^/]+)/actions$` (compliance-reviewer); GET `^/api/v1/report-versions/([^/]+)$` (compliance-reviewer); GET `^/api/v1/analytics/metrics$` (compliance-reviewer) |
| 51 | `UC-15.entry` | `passed` | 原發票連到原約 | `uc15_contract_link_visible`, `uc15_contract_operator_reads_effective` | F08 付款追溯契約連結、財務拒讀 403 與契約作業員讀 effective | `uc15_contract_link_visible`=UI-28・M14 財務對帳 收款與對帳退款案件收入認列月結與匯出獎金調整 原付款 ID 查詢 原付款／狀態 f6510e02-4e0f-4429-bd6c-95d744e9e2d9 · paid …；`uc15_contract_operator_reads_effective`=effective | `finance-operator`, `contract-operator` | GET `^/api/v1/finance/payments/([^/]+)/trace$` (finance-operator); GET `^/api/v1/contracts/([^/]+)$` (finance-operator); GET `^/api/v1/contracts/([^/]+)$` (contract-operator) |
| 52 | `UC-15.normal` | `passed` | 36000 減費 720 等於 35280 | `uc15_gross_36000`, `uc15_fee_720`, `uc15_net_35280` | F08 付款追溯清算總額、費用與淨額 | `uc15_gross_36000`=36000 TWD；`uc15_fee_720`=720 TWD；`uc15_net_35280`=35280 TWD | `finance-operator` | GET `^/api/v1/finance/payments/([^/]+)/trace$` (finance-operator) |
| 53 | `UC-15.exception` | `passed` | 未配對 1200 留待處理 | `uc15_unmatched_discrepancy`, `uc15_unmatched_source_id`, `uc15_unmatched_source_state` | F08 差異清單 1200 TWD 與 open 狀態 | `uc15_unmatched_discrepancy`=unmatched_settlement · 0 TWD · 1200 TWD · open；`uc15_unmatched_source_id`=差異 f9879546-14c5-4c07-aae8-a507a3a8f9dc；`uc15_unmatched_source_state`=狀態 open · 覆核人 尚未覆核 | `finance-operator` | GET `^/api/v1/finance/reconciliation-items/([^/]+)/source$` (finance-operator) |
| 54 | `UC-15.return` | `passed` | 退回保留原批次 | `uc15_original_source`, `uc15_returned_recorded`, `uc15_returned_evidence` | F08 覆核退回並重讀同 settlement_import_id 差異來源 | `uc15_original_source`=差異 f9879546-14c5-4c07-aae8-a507a3a8f9dc；`uc15_returned_recorded`=狀態 investigating · 覆核人 尚未覆核；`uc15_returned_evidence`=覆核證據 d875bbef-e98e-5373-a88b-b4224e4adef8 | `finance-checker` | POST `^/api/v1/finance/reconciliation-items/([^/]+)/resolution$` (finance-checker); handoff `UC-15.return.settlement_import_id==UC-15.recovered.settlement_import_id` |
| 55 | `UC-15.recovered` | `passed` | 查得到原認列與結帳期間 | `uc15_trace_recognition_run`, `uc15_revenue_run_posted`, `uc15_revenue_run_manifest_sha`, `uc15_period_close_visible`, `uc15_accounting_export_id`, `uc15_accounting_export_balanced`, `uc15_accounting_export_sha`, `uc15_f21_reconciliation_detail_visible`, `uc15_f21_settlement_source_visible` | F08/F21 認列批次、結帳期間、借貸平衡匯出與來源批號 | `uc15_trace_recognition_run`=671b064b-1118-4151-9e3e-709e8a91a313；`uc15_revenue_run_posted`=批次 671b064b-1118-4151-9e3e-709e8a91a313；`uc15_revenue_run_manifest_sha`=4b3dca49a3af3d59abbccc9c763153bcdf026262c656472bda377b75ab9d39ea；`uc15_period_close_visible`=2026-12-01 至 2027-01-01 blocked 1 671b064b-1118-4151-9e3e-709e8a91a313 ae7038a8-46c3-4d2a-ba3f-8c84…；`uc15_accounting_export_id`=ae7038a8-46c3-4d2a-ba3f-8c84a53c6c62 · prepared · 2 筆；`uc15_accounting_export_balanced`=34285.71 TWD ／ 34285.71 TWD；`uc15_accounting_export_sha`=ca8d0ea82268039c68ba7f7dcfb9e0a5d935bec12685ea2dbe78e21bacbc3bee；`uc15_f21_reconciliation_detail_visible`=對帳自動匹配率來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/28 凌晨12:00:00 已納入 1 / 2 M14 settlement_import 7…；`uc15_f21_settlement_source_visible`=對帳自動匹配率來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/28 凌晨12:00:00 已納入 1 / 2 M14 settlement_import 7… | `finance-operator` | GET `^/api/v1/finance/revenue-runs/([^/]+)$` (finance-operator); GET `^/api/v1/finance/period-closes$` (finance-operator); GET `^/api/v1/finance/accounting-exports/([^/]+)$` (finance-operator); GET `^/api/v1/analytics/metrics/automatic_reconciliation_rate/records$` (finance-operator) |
| 56 | `UC-16.entry` | `passed` | 原付款與服務一致 | `uc16_payment_visible`, `uc16_contract_visible`, `uc16_service_line_visible` | F15 原付款 Trace、原契約與原發票服務明細列 | `uc16_payment_visible`=f6510e02-4e0f-4429-bd6c-95d744e9e2d9 · paid · 36000 TWD；`uc16_contract_visible`=7ee2a476-0083-49f6-98a5-c0b46db71dc3；`uc16_service_line_visible`=0cdde9fe-fb85-4cf7-b998-a259255e2932 2026-12-28 至 2027-12-28 34285.71 TWD 1714.29 TWD | `finance-operator` | GET `^/api/v1/finance/payments/([^/]+)/trace$` (finance-operator) |
| 57 | `UC-16.normal` | `passed` | 試算摘要綁待核案 | `uc16_pending_amount`, `uc16_pending_maker`, `uc16_pending_payment`, `uc16_pending_allocation_row` | F15 待核案 500 TWD、製作人、原付款與原發票/認列分配列（M 無 preview_sha256） | `uc16_pending_amount`=500 TWD ／ —；`uc16_pending_maker`=21d700ea-4060-54df-a142-90a34fbdd373 ／ 待核准；`uc16_pending_payment`=f6510e02-4e0f-4429-bd6c-95d744e9e2d9；`uc16_pending_allocation_row`=0cdde9fe-fb85-4cf7-b998-a259255e2932 980a5a00-fe0a-4524-999b-78793ea0040b 0 TWD 500 TWD 0 TWD | `finance-operator` | GET `^/api/v1/finance/refunds/([^/]+)/impact$` (finance-operator); handoff `UC-16.normal.invoice_line_id==UC-16.entry.invoice_line_id` |
| 58 | `UC-16.normal` | `passed` | 且不可自核 | `uc16_maker_cannot_self_approve`, `uc16_approved_state`, `uc16_approved_actors` | F15 製作人無覆核鈕、覆核員核准後顯示相異製作/核准人 ID | `uc16_maker_cannot_self_approve`=0；`uc16_approved_state`=已核准，待送出；`uc16_approved_actors`=21d700ea-4060-54df-a142-90a34fbdd373 ／ e5c4b37e-e5f5-557f-a546-c1d709ec0c85 | `finance-operator`, `finance-checker` | POST `^/api/v1/finance/refunds/([^/]+)/approval$` (finance-checker) |
| 59 | `UC-16.exception` | `passed` | 原案只送一次 | `uc16_timeout_unknown`, `uc16_no_resubmit_button` | F15 送出逾時後進度未知且無重送按鈕 | `uc16_timeout_unknown`=外部結果未知，待查原單；`uc16_no_resubmit_button`=0 | `refund-service`, `finance-operator` | POST `^/api/v1/finance/refunds/([^/]+)/execution$` (refund-service); GET `^/api/v1/finance/refunds/([^/]+)/impact$` (finance-operator) |
| 60 | `UC-16.return` | `passed` | 交接沿用同一查詢鍵 | `uc16_same_lookup_key_after_handoff` | F20 查原、交接並由覆核員核對原查詢鍵指紋 | `uc16_same_lookup_key_after_handoff`=b330f332df955a9f91efe804e498fc88707ff233cc8622c2f21c33e221bb7982 | `finance-operator`, `finance-checker` | POST `^/api/v1/operations/recovery/([^/]+)/actions$` (finance-operator); GET `^/api/v1/operations/recovery/([^/]+)$` (finance-checker) |
| 61 | `UC-16.recovered` | `passed` | 同筆確認只入帳一次 | `uc16_confirmed_state`, `uc16_journal_visible`, `uc16_receipt_visible`, `uc16_single_journal_entry` | F15 已確認退款狀態、分錄 ID、回執 ID 與單一分錄計數=1 | `uc16_confirmed_state`=外部成功，已調帳；`uc16_journal_visible`=退款調帳 2026-12-28 · a7eac00e-71d3-4977-901d-2582f72e338b；`uc16_receipt_visible`=UI-29・M14 退款核決 收款與對帳退款案件收入認列月結與匯出獎金調整 退款 2f30cfc6-845c-4af0-b292-3935712d6d71 重查進度 目前進度 外部成功，已調帳 申請…；`uc16_single_journal_entry`=1 | `finance-operator` | GET `^/api/v1/finance/refunds/([^/]+)/impact$` (finance-operator) |
| 62 | `UC-17.entry` | `passed` | 轉介連原付款 | `uc17_referral_received`, `uc17_case_links_payment` | F16 轉介收件與專責依原付款查案 | `uc17_referral_received`=已收件。；`uc17_case_links_payment`=原付款 f6510e02-4e0f-4429-bd6c-95d744e9e2d9・政策 synthetic-payment-referral-v1 | `finance-operator`, `aml-officer` | POST `^/api/v1/aml/payment-referrals$` (finance-operator); GET `^/api/v1/aml/cases/([^/]+)$` (aml-officer) |
| 63 | `UC-17.normal` | `passed` | 專責可查附件 | `uc17_edd_recorded`, `uc17_restricted_evidence_id`, `uc17_restricted_evidence_preview` | F16 展開受限證據引用驗資產 ID 與預覽文字 | `uc17_edd_recorded`=uc17_edd_review；`uc17_restricted_evidence_id`=23f24495-58d7-569f-b1cf-c6c6aaffc8c8 synthetic asset: AML 合成作業證據 by aml-officer@synthetic.invalid 8…；`uc17_restricted_evidence_preview`=synthetic asset: AML 合成作業證據 by aml-officer@synthetic.invalid 86d94e8a-b42d-4999-b39a-da1416834cb0 | `aml-officer` | POST `^/api/v1/aml/cases/([^/]+)/actions$` (aml-officer) |
| 64 | `UC-17.exception` | `passed` | 一般人不可讀內文 | `uc17_sales_denied_case` | F16 業務讀受限案遭拒 403/404 且無內文洩露 | `uc17_sales_denied_case`=UI-10・M04 檢核工作詳情 返回工作佇列 無權限檢視此資料，或資料不存在。 安全執行模式 本機環境只使用合成資料與 local provider。未整合、空清單或 mock 回應都不代表通知、… | `aml-officer`, `sales` | GET `^/api/v1/aml/cases/([^/]+)$` (sales) |
| 65 | `UC-17.return` | `passed` | 補調查留主管理由 | `uc17_escalate_recorded`, `uc17_return_reason_visible` | F16 專責上呈與主管退補理由紀錄 | `uc17_escalate_recorded`=uc17_escalate_for_return；`uc17_return_reason_visible`=uc17_supervisor_return_info | `aml-officer`, `aml-supervisor` | POST `^/api/v1/aml/cases/([^/]+)/decision$` (aml-supervisor) |
| 66 | `UC-17.recovered` | `passed` | 一般介面只有中性結果 | `uc17_re_escalate_recorded`, `uc17_neutral_status_only`, `uc17_no_restricted_note_leak` | F16 覆核後業務中性狀態面板無受限文字/ID 洩露 | `uc17_re_escalate_recorded`=uc17_re_escalate；`uc17_neutral_status_only`=UI-09・M04 檢核狀態與工作佇列 申請檢核狀態 申請 ID 查詢 全部申請 申請 檢核狀態 2a781bc4-99f2-45bc-94f4-be0270b247e9 已通過 3b602140-…；`uc17_no_restricted_note_leak`=false | `aml-officer`, `aml-supervisor`, `sales` | GET `^/api/v1/aml/check-statuses$` (sales) |
| 67 | `UC-18.entry` | `passed` | 送審版與用途可查 | `uc18_material_submitted`, `uc18_sha_visible`, `uc18_entry_scope` | F17 待覆核素材 v1、SHA-256 與用途範圍 | `uc18_material_submitted`=最新版 v1 · 待法遵覆核 · 目前可用版 無；`uc18_sha_visible`=1b970391b3875a116d1282574d16f931e7f1ca7d36d1793c07b6f857c745f6a2；`uc18_entry_scope`=活動／潛在客戶／活動現場 · 既有服務 · 來源 campaign:synthetic-ux18 | `compliance-reviewer` | GET `^/api/v1/compliance/materials/([^/]+)$` (compliance-reviewer) |
| 68 | `UC-18.normal` | `passed` | 僅核准用途可留回執 | `uc18_approved_saved`, `uc18_use_recorded` | F17 異人核准後記錄核准用途使用回執 | `uc18_approved_saved`=已保存法遵決定。；`uc18_use_recorded`=v2 · uc18-placement-1 · 2026-12-28T21:03:37.328945Z | `compliance-reviewer`, `marketing` | POST `^/api/v1/compliance/materials/([^/]+)/decisions$` (compliance-reviewer); POST `^/api/v1/compliance/materials/([^/]+)/uses$` (marketing) |
| 69 | `UC-18.exception` | `passed` | 越用途被拒 | `uc18_pending_status`, `uc18_pending_scope`, `uc18_pending_sha`, `uc18_no_usage`, `uc18_marketing_cannot_decide`, `uc18_no_receipt` | F17 送審中不可登記使用、行銷無覆核權且零使用回執 | `uc18_pending_status`=最新版 v2 · 待法遵覆核 · 目前可用版 無；`uc18_pending_scope`=活動／潛在客戶／活動現場 · 既有服務 · 來源 campaign:synthetic-ux18；`uc18_pending_sha`=e7365b10c51bea7877cad941def04c5734ea1d69fd7d5c37c40cbf7ca026eb5f；`uc18_no_usage`=0；`uc18_marketing_cannot_decide`=0；`uc18_no_receipt`=尚無使用證據。 | `marketing` | GET `^/api/v1/compliance/materials/([^/]+)$` (marketing) |
| 70 | `UC-18.return` | `passed` | 修訂建立新摘要 | `uc18_returned_state`, `uc18_v2_visible`, `uc18_v2_submitted` | F17 退修後建 v2 並驗新舊 revision SHA-256 相異 | `uc18_returned_state`=最新版 v1 · 退回補正 · 目前可用版 無；`uc18_v2_visible`=合成活動 · v2 · 草稿；`uc18_v2_submitted`=最新版 v2 · 待法遵覆核 · 目前可用版 無 | `compliance-reviewer`, `marketing` | POST `^/api/v1/compliance/materials/([^/]+)/versions$` (marketing); POST `^/api/v1/compliance/materials/([^/]+)/submissions$` (marketing) |
| 71 | `UC-18.recovered` | `passed` | 獨立再核且重放不重計 | `uc18_recovered_history`, `uc18_replay_denied`, `uc18_use_id`, `uc18_use_sha`, `uc18_use_scope` | F17 同用途重送 409、維持 1 筆使用紀錄與覆核者再查 | `uc18_recovered_history`=2026-12-28T21:03:37.328945Z ～ 2026-12-28T21:03:37.328945Z · 1 筆合成使用 · NT$ 10.00；`uc18_replay_denied`=已存在相同使用證據，請核對使用紀錄。（ed389f3a-1bef-4b42-a50b-8dcd5a9b90d3）；`uc18_use_id`=bed83dc3-fdce-5aaf-857c-10bdb5807e83；`uc18_use_sha`=e7365b10c51bea7877cad941def04c5734ea1d69fd7d5c37c40cbf7ca026eb5f；`uc18_use_scope`=活動／潛在客戶／活動現場 · campaign:synthetic-ux18 · NT$ 10.00 · 1／2 | `marketing`, `compliance-reviewer` | POST `^/api/v1/compliance/materials/([^/]+)/uses$` (marketing); GET `^/api/v1/compliance/materials/([^/]+)$` (compliance-reviewer) |
| 72 | `UC-19.entry` | `passed` | 簽署人資格有起迄 | `uc19_people_visible`, `uc19_signer_id_visible`, `uc19_signer_roles_visible`, `uc19_review_due_visible`, `uc19_qual_effective_visible`, `uc19_qual_valid_until` | F19 選 analyst_signer 驗複核期限與已核准資格起迄 | `uc19_people_visible`=人員資格與權限；`uc19_signer_id_visible`=人員 ID 0fac437b-eb5f-59aa-9d16-a77b3dc73c55・版本 97；`uc19_signer_roles_visible`=analyst、analyst_signer；`uc19_review_due_visible`=複核期限 2027/1/28 上午5:02:05；`uc19_qual_effective_visible`=異動編號 2e4977f6-c0d7-4b1d-b120-acc4707470ac・預定生效 2026/12/29 上午5:01:21；`uc19_qual_valid_until`=2027-01-27T21:01:21.294071Z | `hr-operator` | GET `^/api/v1/people/staff/([^/]+)$` (hr-operator) |
| 73 | `UC-19.normal` | `passed` | 交易申報可追溯 | `uc19_trade_submitted` | F19 本人提交個人交易申報並重讀版次 +1 | `uc19_trade_submitted`=個人交易申報・待覆核・2026/12/29 上午5:03:45 | `analyst-signer` | POST `^/api/v1/people/staff/([^/]+)/changes$` (analyst-signer) |
| 74 | `UC-19.recovered` | `passed` | 異人核准後依現權讀取 | `uc19_compliance_supervisor_view`, `uc19_independent_approved`, `uc19_hr_supervisor_view`, `uc19_hr_sees_approved` | F19 合規主管核准後由人資主管重查已核准申報 | `uc19_compliance_supervisor_view`=人員資格與權限；`uc19_independent_approved`=個人交易申報・已核准・2026/12/29 上午5:03:45；`uc19_hr_supervisor_view`=人員資格與權限；`uc19_hr_sees_approved`=個人交易申報・已核准・2026/12/29 上午5:03:45 | `compliance-supervisor`, `hr-supervisor` | POST `^/api/v1/people/changes/([^/]+)/decision$` (compliance-supervisor); GET `^/api/v1/people/staff/([^/]+)$` (hr-supervisor) |
| 75 | `UC-20.entry` | `passed` | 核定範圍內才可選樣 | `audit_plans_heading`, `uc20_scope_sha256`, `uc20_scope_approved`, `uc20_scope_target`, `uc20_sample_in_scope` | F18 範圍 SHA-256、核定紀錄與樣本主體吻合核定範圍 | `audit_plans_heading`=年度／專案稽核；`uc20_scope_sha256`=8212df63ea01035205a25e71959cdf77453c134d9add2c0806d764045ab34507；`uc20_scope_approved`=核定 2026-12-28T21:01:25.065675Z · f0450806-07e0-5931-b40d-1fd3acd5d570 · 合成範圍覆核；`uc20_scope_target`=內控例外 b09fec56-a6c4-4ab3-b9e4-f146cbd30931；`uc20_sample_in_scope`=內控例外 · b09fec56-a6c4-4ab3-b9e4-f146cbd30931 · m14.record_control_exception · success | `internal-auditor` | GET `^/api/v1/audit/plans/([^/]+)/samples/([^/]+)/evidence$` (internal-auditor) |
| 76 | `UC-20.normal` | `passed` | 封包摘要固定 | `audit_plans_heading`, `uc20_evidence_pack_sha` | F18 證據包 SHA-256、底稿與缺失建立 | `audit_plans_heading`=年度／專案稽核；`uc20_evidence_pack_sha`=UI-32・M14 稽核證據 原始稽核證據稽核計畫與改善 年度／專案稽核 重新載入新增稽核計畫 合成財務抽查 · 專案 · 證據已封存 合成財務抽查 專案 · 證據已封存 · 制度狀態 TBD · … | `internal-auditor` | POST `^/api/v1/audit/plans/([^/]+)/workpapers$` (internal-auditor); POST `^/api/v1/audit/plans/([^/]+)/findings$` (internal-auditor) |
| 77 | `UC-20.exception` | `passed` | 受查人不能核結 | `uc20_owner_cannot_close_finding`, `uc20_remediation_submitted` | F18 audit-finance-owner 無「提交獨立複查」鈕並僅能送改善 | `uc20_owner_cannot_close_finding`=0；`uc20_remediation_submitted`=已提交改善證據，等候指定內稽複查。 | `audit-finance-owner` | POST `^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/remediation$` (audit-finance-owner) |
| 78 | `UC-20.return` | `passed` | 改善有責任人 | `audit_plans_heading`, `uc20_finding_returned`, `uc20_finding_owner` | F18 退回補正缺失顯示責任人 | `audit_plans_heading`=年度／專案稽核；`uc20_finding_returned`=UX4 合成缺失項目 · 中 · 退回補正；`uc20_finding_owner`=責任人 財會改善責任人 | `audit-reviewer` | POST `^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/review$` (audit-reviewer) |
| 79 | `UC-20.recovered` | `passed` | 獨立複核後可查報告 | `audit_plans_heading`, `uc20_finding_closed`, `uc20_plan_report_issued`, `uc20_board_report_sha` | F18 獨立複查結案後報告已留存與 64-hex 報告 SHA-256 | `audit_plans_heading`=[年度／專案稽核、年度／專案稽核]；`uc20_finding_closed`=UX4 合成缺失項目 · 中 · 已結案；`uc20_plan_report_issued`=專案 · 報告已留存 · 制度狀態 TBD · 抽查財務控制異常；`uc20_board_report_sha`=b72cea7f7504cc4e96d44e35758b9ed057fb5de28ed5f4deaa02d4e421fe9fa5 | `audit-finance-owner`, `audit-reviewer`, `internal-auditor` | POST `^/api/v1/audit/plans/([^/]+)/findings/([^/]+)/review$` (audit-reviewer); POST `^/api/v1/audit/plans/([^/]+)/reports$` (internal-auditor) |
| 80 | `UC-21.entry` | `passed` | 待辦只見授權原件 | `uc21_no_unauthorized_work_items`, `uc21_unknown_todo_visible`, `uc21_selected_delivery`, `uc21_selected_unknown`, `uc21_unauthorized_role_denied`, `uc21_unauthorized_zero_work_items` | F01 交付員待辦全屬發布與交付並開原交付，member-a 查 work-items 遭 403 且零列 | `uc21_no_unauthorized_work_items`=0；`uc21_unknown_todo_visible`=UI-01・共用工作台・跨模組 我的工作 顯示狀態 全部待辦 待我決定 等待外部結果 外部結果未知 逾期或阻塞 近期完成 12 項工作 發布與交付・交付回執 外部結果未知 確認訊號交付結果 來源 L…；`uc21_selected_delivery`=重驅與收件對帳 872d0891-eeb7-45d6-a428-ab8154596059 目前狀態：unknown・已嘗試 4 次・上次 provider ref：未提供 上次錯誤代碼：provid…；`uc21_selected_unknown`=重驅與收件對帳 872d0891-eeb7-45d6-a428-ab8154596059 目前狀態：unknown・已嘗試 4 次・上次 provider ref：未提供 上次錯誤代碼：provid…；`uc21_unauthorized_role_denied`=沒有工作台權限；`uc21_unauthorized_zero_work_items`=0 | `delivery-operator`, `member-a` | GET `^/api/v1/work-items$` (delivery-operator); GET `^/api/v1/deliveries$` (delivery-operator); GET `^/api/v1/work-items$` (member-a) |
| 81 | `UC-21.normal` | `passed` | 交付 ID 與原件相符 | `uc21_original_delivery_matches`, `snapshot`, `uc21_kpi_unknown_resolution_receipt`, `uc21_kpi_refund_source_visible` | F20 原物件 ID 與 F21 Unknown 未解時間來源 | `uc21_original_delivery_matches`=8d5c1073-96d0-4264-b343-4e05871b1cbe；`snapshot`=2026-12-27 至 2026-12-31（不含） · Asia/Taipei · 快照 2026/12/29 清晨5:02:42 · 指標口徑 ux4-kpi-v2；`uc21_kpi_unknown_resolution_receipt`=Unknown 未解時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 已納入 0.000793 / 1 M14 refund_u…；`uc21_kpi_refund_source_visible`=Unknown 未解時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 已納入 0.000793 / 1 M14 refund_u… | `delivery-operator`, `finance-operator` | GET `^/api/v1/operations/recovery/([^/]+)$` (delivery-operator); GET `^/api/v1/analytics/metrics/unknown_resolution_time/records$` (finance-operator) |
| 82 | `UC-21.exception` | `passed` | unknown 查原仍未知 | `uc21_still_unknown_not_failed` | F20 查原後仍顯示結果未知 | `uc21_still_unknown_not_failed`=異常詳情與安全恢復 返回佇列 已查詢原筆，請核對供應商觀察與原業務狀態。 訊號投遞 · 結果未知 · 原業務狀態 unknown 原物件 ID 8d5c1073-96d0-4264-b343-4e0… | `delivery-operator` | POST `^/api/v1/operations/recovery/([^/]+)/actions$` (delivery-operator) |
| 83 | `UC-21.return` | `passed` | 交接有責任人且不重送 | `uc21_refund_id_preserved`, `uc21_handoff_role`, `uc21_lookup_timeline_entry`, `uc21_handoff_timeline_entry`, `uc21_return_no_resubmit` | F20 交接角色財務覆核員、查原/交接時間軸與無重送鈕 | `uc21_refund_id_preserved`=6a756ec2-5d52-486f-8b85-ef7e1acf24fa；`uc21_handoff_role`=財務覆核員；`uc21_lookup_timeline_entry`=2026/12/29 清晨5:03:31 [GMT+8] · 財務作業員 · 查原筆：結果未知 處理人 21d700ea-4060-54df-a142-90a34fbdd373 · 回執 55957…；`uc21_handoff_timeline_entry`=2026/12/29 清晨5:03:31 [GMT+8] · 財務作業員 · 交接 財務覆核員 · 待核對原始回執 處理人 21d700ea-4060-54df-a142-90a34fbdd373 …；`uc21_return_no_resubmit`=0 | `finance-checker` | GET `^/api/v1/operations/recovery/([^/]+)$` (finance-checker) |
| 84 | `UC-21.recovered` | `passed` | 查同一原鍵成功 | `uc21_return_same_row`, `uc21_return_focus_visible`, `uc21_return_scroll_restored`, `uc21_recoverable_original_id`, `uc21_recoverable_succeeded_state`, `uc21_recoverable_original_id_after` | F20 返回焦點捲動、同原鍵查詢成功狀態 | `uc21_return_same_row`=true；`uc21_return_focus_visible`=true；`uc21_return_scroll_restored`=true；`uc21_recoverable_original_id`=4f1dd7fd-bb38-4acc-9656-05dd53d20479；`uc21_recoverable_succeeded_state`=異常詳情與安全恢復 返回佇列 已查詢原筆，請核對供應商觀察與原業務狀態。 訊號投遞 · 已成功 · 原業務狀態 accepted 原物件 ID 4f1dd7fd-bb38-4acc-9656-05d…；`uc21_recoverable_original_id_after`=4f1dd7fd-bb38-4acc-9656-05dd53d20479 | `delivery-operator` | POST `^/api/v1/operations/recovery/([^/]+)/actions$` (delivery-operator) |
| 85 | `UC-21.recovered` | `passed` | 不重送 | `uc21_absent_from_unknown_queue`, `uc21_live_access_denied_zero_rows` | F20 原列離開未知佇列且無權角色零列 | `uc21_absent_from_unknown_queue`=0；`uc21_live_access_denied_zero_rows`=0 | `delivery-operator`, `member-a` | GET `^/api/v1/operations/recovery$` (member-a) |
| 86 | `UC-21.recovered` | `passed` | 另列退款 KPI | `uc21_kpi_unknown_resolution_receipt`, `uc21_kpi_refund_source_visible` | F21 Unknown 未解時間來源紀錄 | `uc21_kpi_unknown_resolution_receipt`=Unknown 未解時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 已納入 0.000793 / 1 M14 refund_u…；`uc21_kpi_refund_source_visible`=Unknown 未解時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 已納入 0.000793 / 1 M14 refund_u… | `finance-operator` | GET `^/api/v1/analytics/metrics/unknown_resolution_time/records$` (finance-operator) |
| 87 | `UC-21.recovered` | `passed` | 不能代替原交付 | `uc21_recoverable_original_id_after`, `uc21_kpi_refund_source_visible` | 退款來源 ID 與已恢復原交付 ID 相異 | `uc21_recoverable_original_id_after`=4f1dd7fd-bb38-4acc-9656-05dd53d20479；`uc21_kpi_refund_source_visible`=Unknown 未解時間來源紀錄 收合來源紀錄 時間 狀態 分子 / 分母 來源識別、時間、版本 2026/12/29 清晨5:01:22 已納入 0.000793 / 1 M14 refund_u… | `delivery-operator`, `finance-operator` | handoff `UC-21.recovered.kpi_refund_source_id==UC-16.recovered.refund_id` |

#### 15 個 `F` 畫面 7 態揭露表（`SCREEN_STATE_COVERAGE`，`52384395374`）

以下依 `operations.json` 的 `screen_state_coverage` 列示。單一狀態有觀測仍須保留整項的失敗或未執行結果。未提供原件時，指令只列計畫。兩種產表命令（含 `--render-clause-table`）指定 `--ops-json` 時皆使用同版 `--runner-sha` 和對應範圍，先按下方四批命令核驗完整性。

```sh
python3 -B tools/ux4-uat-remaining-windows/run_operations.py --render-screen-states \
  --ops-json "$OUT/rem/evidence/operations.json" --runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4
```

| # | 畫面 | 項目狀態 | 已驗狀態 | 未驗狀態與具體原因 |
| ---: | --- | --- | --- | --- |
| 1 | `F02` | `passed` | **正常**（兩版型錄快照、待產品核對與三方依序核准上架）；**例外**（異常來源快照顯示來源／績效隔離且無上架按鈕）；**恢復**（核准後暫停上架，不回退舊版） | **空清單**（合成環境預置兩筆型錄快照，未提供清空後空清單狀態）；**載入中**（未於受控 Windows Edge 凍結網路觀測載入中過渡文字）；**權限不足**（未切換無型錄權限角色驗證拒讀畫面）；**結果未知**（型錄審查為同步模擬寫入，未觸發外部結果未知） |
| 2 | `F04` | `passed` | **正常**（決策來源、補證與指派研究覆核）；**例外**（異雜湊衝突隔離且不可接手）；**恢復**（補證案重啟、補件並留存歷史） | **空清單**（合成環境含預置衝突／退件決策，未驗空佇列）；**載入中**（未於實機凍結網路觀測載入中過渡狀態）；**權限不足**（未切換非研究角色驗證拒讀畫面）；**結果未知**（決策案件為內部狀態機，無外部逾時未知結果） |
| 3 | `F06` | `not_run` | 無 | **正常**（本輪項目狀態為 not_run，未完成該狀態斷言）；**空清單**（合成環境預置商機，未驗空清單畫面）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未另切換無 CRM 權限角色驗拒讀（亦未於目前條件驗雙業務互隔離））；**例外**（未於本畫面注入重複抑制／撤回同意例外）；**結果未知**（商機接手為同步 API，無外部結果未知狀態）；**恢復**（未於本畫面觸發錯誤後重試恢復） |
| 4 | `F07` | `not_run` | 無 | **正常**（本輪項目狀態為 not_run，未完成該狀態斷言）；**空清單**（未切至無樣本來源驗證空清單畫面）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未於本畫面切換無績效權限角色驗證拒讀）；**例外**（合成環境缺雙版成熟分母比較與分母不足顯示測試）；**結果未知**（績效查詢為唯讀聚合，無外部結果未知狀態）；**恢復**（未於本畫面觸發載入失敗後重試恢復） |
| 5 | `F08` | `passed` | **正常**（對帳原款扣費與入帳認列批次查詢）；**例外**（未配對 1200 TWD 差異獨立列示）；**恢復**（覆核員採認時差並重讀同差異證據） | **空清單**（合成環境含預置對帳差異，未驗空清單畫面）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未於本項切換非財會角色驗證拒讀（另見 UC-15.entry 財務讀契約 403））；**結果未知**（對帳覆核為同步命令，無外部結果未知狀態） |
| 6 | `F09` | `passed` | **正常**（模型月費 1200.00 TWD 與容量 10 個模型）；**權限不足**（業務無申辦佇列權限、無下單鈕且無改價輸入欄）；**例外**（未核定停用方案無購買按鈕） | **空清單**（合成目錄含有效與停用方案，未驗空清單狀態）；**載入中**（未於實機凍結網路觀測載入中狀態）；**結果未知**（方案目錄為唯讀查詢，無外部結果未知狀態）；**恢復**（未於本畫面觸發錯誤後重試恢復） |
| 7 | `F11` | `not_run` | **正常**（分別檢視已送達與已受理原件、回執及權益快照）；**結果未知**（結果未知原件顯示僅查詢不重送提示） | **空清單**（合成環境含預置交付列，未驗空清單畫面）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未於本項切換非授權角色驗拒讀（另見 X7））；**例外**（未於本項單獨檢視 expired/failed 失敗交付列）；**恢復**（本輪項目狀態為 not_run，未完成該狀態斷言） |
| 8 | `F12` | `passed` | **正常**（顧問與乙檢視親帶契約、投組、授權履歷與撤回鈕）；**空清單**（會員甲看到「目前沒有可檢視的親帶契約」且無乙契約）；**權限不足**（會員甲不可見會員乙之專屬投組契約）；**結果未知**（回報區明確顯示「執行狀態未知」區別採納與成交） | **載入中**（未於實機凍結網路觀測載入中狀態）；**例外**（未於本項觸發授權政策過期或錯誤碼（撤權見 X2））；**恢復**（未於本項觸發讀取失敗後重試恢復） |
| 9 | `F13` | `failed` | **正常**（搜尋合成客戶甲並展開六來源安全摘要）；**權限不足**（會員乙跨戶讀取顯示無權限且無殘留資料） | **空清單**（合成環境含客戶甲與六來源資料，未驗無結果搜尋）；**載入中**（未於實機凍結網路觀測載入中狀態）；**例外**（F13 目前於固定 M=7253c900 保留已知產品缺陷 UX4-PROFILE（訊號 15 列 vs 14 筆））；**結果未知**（Customer 360 為內部唯讀彙總，無外部結果未知狀態）；**恢復**（未於本項觸發來源異常後重試恢復） |
| 10 | `F14` | `passed` | **正常**（切換顧問與行政佇列、附加來訊並建立回覆草稿）；**例外**（內部筆記與對客時間軸隔離，投訴移交獨立處理） | **空清單**（合成環境預置客服案與申訴案，未驗空佇列）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未切換無客服權限角色驗拒讀）；**結果未知**（未觸發外寄訊息結果未知（不實際對客寄送））；**恢復**（未於本項觸發錯誤後重試恢復） |
| 11 | `F16` | `passed` | **正常**（專責與主管依原付款查閱同版 AML 受限案）；**權限不足**（業務僅見申請檢核狀態中性面板且無附件連結） | **空清單**（合成環境已執行轉介，未驗空清單狀態）；**載入中**（未於實機凍結網路觀測載入中狀態）；**例外**（未於本畫面單獨注入讀取失敗錯誤狀態（亦未驗名單命中））；**結果未知**（AML 案件查詢為內部受限 API，無外部結果未知狀態）；**恢復**（未於本畫面觸發錯誤後重試恢復） |
| 12 | `F17` | `passed` | **正常**（已核定之親帶服務閘門維持允許顯示與啟用）；**例外**（送審中／退回制度顯示公司核定 TBD 並關閉顯示與啟用） | **空清單**（合成環境含預置素材與制度版次，未驗空清單）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未於本項切換非合規角色驗拒讀（見 UC-18.exception））；**結果未知**（制度與素材覆核為同步命令，無外部結果未知狀態）；**恢復**（未於本項驗證退修後重新核定開放閘門） |
| 13 | `F18` | `passed` | **正常**（內稽與複查員查閱抽樣原證據、證據包、底稿與董事會報告）；**權限不足**（受查責任人畫面無「提交獨立複查」按鈕）；**恢復**（驗證補正與複查結案 actor_id 相異且受查人可見已結案） | **空清單**（合成環境含預置稽核計畫與缺失，未驗空工作區）；**載入中**（未於實機凍結網路觀測載入中狀態）；**例外**（未於本項注入讀取失敗或逾時錯誤）；**結果未知**（稽核證據包為內部封存，無外部結果未知狀態） |
| 14 | `F19` | `not_run` | **正常**（人資檢視人員版次與已核准交易申報紀錄） | **空清單**（合成環境含預置人員清單，未驗空清單狀態）；**載入中**（未於實機凍結網路觀測載入中狀態）；**權限不足**（未於本項切換非授權角色驗拒讀）；**例外**（固定 M 未預置利衝／到期 ready_to_sign 簽署件（UC-19.exception 為 not_run））；**結果未知**（人員異動為同步命令，無外部結果未知狀態）；**恢復**（固定 M 缺可改派第二位合資格人員待簽件（UC-19.return 為 not_run）） |
| 15 | `F21` | `passed` | **正常**（套用期間、下鑽回跳並切換台北午夜前後期間）；**權限不足**（合規覆核員遭拒讀且零指標與明細殘留）；**例外**（缺值指標顯示「不可計算」而非 0） | **空清單**（未於本項查詢無任何來源紀錄之空白日期區間）；**載入中**（未於實機凍結網路觀測載入中狀態）；**結果未知**（KPI 為唯讀查詢，無外部結果未知狀態）；**恢復**（未於本項觸發 API 失敗後重試恢復） |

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

- PR #710 的 `22c538433364107dcdb16a98016367f45a9fda74` 供報表重現。[52383251906/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52383251906) 原件 `18087915864`，收據 `bfb5a3c5701d9b798ac9238aefbe567048a75252637cac28cc04eee8c38d508f`。另一批 [52383252006/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52383252006) 原件 `18087500861`，收據 `7ca277c25d24871903444125ebd145d277e0a11a4951a5e9033039f2fb5f23d4`。診斷版四批 119 通過、6 失敗、265 未執行，缺 0。快檢 `52383251957` 因修正提交取消。
- PR #710 的合併提交 `e634016640070159afaff36e03f68b3d3c7efee9` 僅供診斷。[52382567294/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52382567294) 原件 `18087465652` 63 通過、F13 失敗、25 未執行。[52382567288/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52382567288) 原型原件 `18085583067` 231 未執行。兩批均未併入本輪。快檢 `52382567312` 因下一提交取消。
- PR #625 的收證版 `35590ada884139e06859fd22d9f25e4b53a522a9` 與 README 提交 `5c88199037c405112b275a96149f66ee17e675da`。完整舊索引及子句值見[原版紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/5c88199037c405112b275a96149f66ee17e675da/tools/ux4-uat-remaining-windows/README.md)。
  - [52243415775/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52243415775) 原件 `18029337038`，ZIP SHA-256 `880ca53de1873df7bf00b3dde8d64db1b41c442bc54cd38e3210036c5aa89d15`，收據 `db364acd9466a12c8d1432434e348ef240d2f03a4b531cbefbf32a1c9333c639`。63 通過、F13 失敗、25 未執行。
  - [52243415809/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52243415809) 原件 `18029635361`，收據 `24be22f91d5174fbd80abd294b8c065e998bd953b7a12ac2ad9d7e654cb4f383`，231 未執行。

- **前輪 DEV-9 `7609425b054e493fc772bde53f1accf359229322`（含前置 `897e70c6d81ffc07f1229c52faec186f80123700`；README-only `4ef1bcf81022c6799955121e7d40c85c62be453b`，PR #625 `Claude` 審查通過但 `contracts-and-documentation` 因 `dev` 同步前舊 analytics 測資失敗）**：
  - `remaining-all` Run [`52121164757`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52121164757)／1，產物 `17981825409`（`21594251` bytes，ZIP SHA-256 `bab038e4fad6bbc792bd56d4f1a05ea935515a6b00d83f49826aea335e8846a9`，`run_id` `46fbe2bc-0fa6-4b2d-bf52-0e899e4a0619`，視窗 `2026-12-27T14:22:39.382419+00:00` → `2026-12-27T14:25:46.233092+00:00`，收據 `5d674fe8757daf6039d14d337acade96002559907ebc577b2cc29eaab484fbf1`，`operations.json` `74170250fd9f00dec541fe6040f7bb0d14fbef628ffc04a205cad9f98aada127`，`records.json` `b1e17881a78601002b2b8c599cbefb3ab3b6bb22c93afb9963b6b3777183bd13`）：`passed: 63`、`failed: 1`（`F13`）、`not_run: 25`（`301` 個 PNG 檔名、`244` 個相異雜湊；`770/770` HTTP 帶 `role`；舊核准與舊專項成功不移用至 `45050e6e`）。
  - `prototype-all` Run [`52117868354`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52117868354)／1，產物 `17979483926`（`6462` bytes，ZIP SHA-256 `a8ca6010016623de97bbdf5e0b1bd26d98adffd79c048b45067fa2b6ef07545b`，`run_id` `35fdbb82-7652-4f5e-b163-c8fea3b94b4e`，收據 `e68375ea942a54a6d446cb17b22005ced46ba77699a7f2c28e7b7bdb039fcc7f`，`prototype.json` `56f78475b3d768fe8bdfdfc51244edf92834624abc0005c5271500a1368eb4c4`）：`passed: 0`、`failed: 0`、`not_run: 231`。
- **前輪 DEV-9 `6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3`（README-only `e8b9db7c3aa0971aafa985542f08057b49f3cfd9`，Claude PR #625 第三輪退修前版）**：
  - `remaining-all` Run [`52108078495`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52108078495)／1，產物 `17974839658`（`21167135` bytes，ZIP SHA-256 `dbaf261bff194c556d50fdf9d1c2387b4e2c630dc6569099cbf1c7459b6604a8`，`run_id` `dc4b76d6-2a6c-4ff7-8226-3e4b987a8190`，視窗 `2026-12-27T12:27:44.291873+00:00` → `2026-12-27T12:30:54.128431+00:00`，收據 `8978adc0fa435674680672ceeee384b654596bffa011a3943b59b0ab4c9f3819`，`operations.json` `adb4fac2925e0c4c6ea0f0f203d216ed770cd9b10327a31eb0f55dee00cd4871`）：原記 `passed: 63`、`failed: 1`、`not_run: 25`（294 PNG，758/758 HTTP 帶 `role`；上述 11 項 `F15`/`F18`/`F10`/`F21`/`UC-16.normal`/`KPI-*`/`flow-model`/`F02`/`F12`/`UC-21.entry` 均已被本輪新 verifier 拒收）。
  - `prototype-all` Run [`52108078302`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52108078302)／1，產物 `17975729541`（`6462` bytes，ZIP SHA-256 `c0fbd0f6bb8a2a5fd504088e4bbfc6e2b7c6afec2564be9d9ffe22232f8a1f65`，`run_id` `2d5ddb53-1cc4-4112-a3ab-847fdae83436`，收據 `bcfbf3f98bead6162361b1ef34a6acd790dfd84ce3a9b3ecf263b82e828fe406`）：`passed: 0`、`failed: 0`、`not_run: 231`。
- **診斷／暫態失敗跑次（僅供追溯，不併入 390 對帳）**：
  - `7609425b` `pull_request` Run [`52117868410`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52117868410)／1（`14:08:49Z`–`14:11:51Z`，`run_id` `5de3b87c-156c-4e5b-a15a-c49686728fcf`，收據 `8102d29c6603df0671b9f404f6fab192f6a3cf3d9a1a9b01d52f71e8b7ab267d`）：於 `F14` 觸發 Windows loopback 暫態錯誤（`browser unhealthy: origin guard: fetch at F14 after 2 interactions, 2 checks`），`stage: validation_failed`；隨即於同 SHA `7609425b` 重跑 `52121164757/1` 正常完成（`stage: closed`）。
  - `897e70c6` `pull_request` Run [`52116689525`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52116689525)／1（`13:37:30Z`–`13:40:58Z`）：`UC-16.normal` 分配列預期文字對齊修正前版本（已於 `7609425b` 修正）。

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
| 89 項剩餘產品操作與 231 項原型導覽逐 ID 有正式收證路徑 | `remaining-all` (`52384395374`, 89 項) + `prototype-all` (`52384395403`, 231 項) + CDP 實作與 MockCdpServer 測試 |
| 390 項矩陣逐項對帳且缺項與重複項不得算通過 | 下方 `--reconcile-matrix --runner-sha 45050e6e... --require-complete-390`：`total=390, missing=0`；負例拒缺項、重複、錯 runner、未給 runner、混輪 |
| 產品 SHA 與工具 SHA 分列且混輪與錯版收據必須拒絕 | `product_sha: 7253c900...`、`tool_sha: 6d0f8743...`、`runner_sha: 45050e6e...`；混輪／錯版／未綁定 `runner_sha` 負例全數拒收 |
| 通過項目有可見畫面斷言與角色及版本及請求結果及截圖摘要 | 嚴格核驗強制顯式 `kind="dom"`、斷言一致性、全 89 項子句級 `EXPECTED_CLAUSES`、15 畫面 `SCREEN_STATE_COVERAGE`、`F08`/`UC-15.recovered` 同追溯批次、`F15`/`F18`/`F10`/`F21`/`UC-16.normal`/`KPI-*`/`flow-model`/`F02`/`UC-21.entry`/`F12` R3 補強、逐回應角色與業務值、`roles_used` 及 `301` 個 PNG 檔名（`244` 個相異 SHA-256 雜湊） |
| 產品失敗仍以失敗結束並保存完整原件 | `finalizeItemOutcome` 於略過前處理錯誤；`not_run` 遮蔽 5xx/4xx/失敗斷言皆拒收；5 項已知 `M` 失敗與 `F13` 保留 `failed` |
| 必要略過與純 API 檢查及完整性驗證不得代替瀏覽器通過 | `browser_pass: false`、`--reject-not-run` 退出 `1`、`integrity_only` 不得作通過；`response_json`/純 HTTP 斷言皆拒收 |
| 工作流只讀權限且限同庫並固定 actions SHA 且不使用 secrets | `.github/workflows/ux4-uat-remaining-windows.yml`、`ux4-uat-prototype-windows.yml` 皆未變更且符合 |
| 同候選必要 CI 與未參與實作的獨立審查完成 | 以 PR #710 的 README 提交為候選，快檢後交 Claude 獨審，核准後由 GitHub bus 跑同版完整檢查；母卡 `UX4-UAT` 兩項驗收維持 `pending` |

## R4 歷史離線與 Repo 相關檢查結果與 VM 限制

| 檢查 | 實際指令 | 結果 | 耗時 | 退出碼 |
| --- | --- | --- | --- | --- |
| Remaining 工具離線檢查（`8522d125`） | `node --check tools/ux4-uat-remaining-windows/operations.mjs && node --test tools/ux4-uat-remaining-windows/test_operations.mjs && UX4_R4_OPERATIONS_ZIP=.../17936393794.zip python3 -B -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_*.py' -v` | `node --test` `35/35` pass；`unittest` `16/16` OK（含 `dispatchItem`→Python 往返與 12/27 欄位反例） | `< 15s` | `0` |
| Prototype 工具離線檢查（`8522d125`） | `node --check tools/ux4-uat-prototype-windows/prototype.mjs && python3 -B -m py_compile ... && python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v` | `unittest` `8/8` OK（含 7 種 `MockCdpServer` 情境與 R3/R4 負例） | `< 10s` | `0` |
| R4 變異 probes（Commit A2 `52023099863`） | `validate_operations_data`（未改 / `UC-15.entry role=marketing` / `UC-15.normal DOM=0` / `UC-16.exception POST role=finance-operator`） | 3 項篡改全拒收（`ValueError`）；未改原件 `72 passed / 0 failed / 17 not_run` | `< 3s` | `0` |
| 差異格式檢查 | `git diff --check` | 無輸出 | `< 1s` | `0` |
| 前輪產品 Repo 檢查（產品 `M` 未變） | `npm run build --prefix apps/admin`；`qa/test_catalog_counts.py qa/test_ui_registry.py tests/modules/repository_checks/`（`47 passed`）；`pantheon_intake`（`110 passed`）；`agora_review`（`155 passed`）；`legendflow_delivery`（`380 passed`）；20 檔 UX4/API/RBAC/schema/E2E（`166 passed`） | 沿前輪同產品 `M=7253c900` 證據（本次僅修 DEV-9 工具 6 檔＋2 README） | 詳見前輪紀錄 | `0` |

> **VM 限制**：開發 VM 不啟動產品 dev server、Playwright 或 Docker Compose；有畫面 Windows Microsoft Edge 實測均於 GitHub 代管 `windows-latest` 執行（歷史 PR #625，本輪 PR #710）。

## 四批 390 項全矩陣對帳指令

> **混版防護**：`--reconcile-matrix` 要求以 `--runner-sha` 綁定 DEV-9。DEV-7、DEV-8、DEV-9 必須是同一個 runner，即使分別用 `--ops-runner-sha` 指定正確版本也不能混用。唯一例外是下方第一段的 PR `#710` 三份歷史原件，程式以完整收據 SHA-256 辨識，不看參數。原型批次由 `--prototype-runner-sha` 綁定，省略時採已發布的 `45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`。誤傳批次 SHA，或將凍結 `M=7253c900` 六項產品失敗（含 `F13` / `UX4-PROFILE`）偽裝為 `passed`／`not_run` 一律 fail closed。

**一、重現 PR `#710` 歷史 390 項基準（`119 passed / 6 failed / 34 非原型 not_run + 231 原型 not_run = 390`）**

```sh
# 下載下列四批 Actions 原件，各自解壓至 $OUT 的 dev7、dev8、rem、proto 子目錄。
# OUT 指向解壓根目錄，各子目錄下保留 evidence/。
#    DEV-7: run 51960658094 / artifact ux4-uat-operations-windows-51960658094-1 (ID 17916857906)
#    DEV-8: run 51960658096 / artifact ux4-uat-operations-uc08-14-windows-51960658096-1 (ID 17917620979)
#    Remaining (Commit A): run 52384395374 / artifact ux4-uat-remaining-windows-52384395374-1 (ID 18088305553)
#    Prototype (Commit A): run 52384395403 / artifact ux4-uat-prototype-windows-52384395403-1 (ID 18088075720)
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix --require-complete-390 \
  --runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4 \
  --ops-runner-sha b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a \
  --prototype-runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4 \
  --batch "$OUT/dev7/evidence"=28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551 \
  --batch "$OUT/dev8/evidence"=f1cf4a81386c440c39518eb579b43e3c8fe8268889546113bac0b9bb51781065 \
  --batch "$OUT/rem/evidence"=a61ae4b12bf66cca30930b40ce639577bd1f20844393ff9903225b96339624e6 \
  --batch "$OUT/proto/evidence"=9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d \
  --report-json "$OUT"/reconcile-390.json \
  --report-md "$OUT"/reconcile-390.md
```

**二、新同版三批次＋原型 390 項正式對帳指令（`--ops-runner-sha` 預設等於 `--runner-sha`，強制三組同版）**

```sh
# 將 SAME_COMMIT_A_SHA 與三組新跑完之收據 SHA-256 填入後執行；原型沿用 52384395403/1（runner_sha=45050e6e）。
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix --require-complete-390 \
  --runner-sha "$SAME_COMMIT_A_SHA" \
  --prototype-runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4 \
  --batch "$OUT/dev7/evidence"="$DEV7_RECEIPT_SHA256" \
  --batch "$OUT/dev8/evidence"="$DEV8_RECEIPT_SHA256" \
  --batch "$OUT/rem/evidence"="$REM_RECEIPT_SHA256" \
  --batch "$OUT/proto/evidence"=9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d \
  --report-json "$OUT"/reconcile-390-new.json \
  --report-md "$OUT"/reconcile-390-new.md
```

## 390 項全矩陣對帳結果（Commit A `df149b911be8a314fcf194d8984156d2eb3030c9` 三組原件＋231 原型，不重不漏）

| 類別 | 總數 | passed | failed | not_run | missing |
| --- | ---: | ---: | ---: | ---: | ---: |
| `cross` | 10 | 6 | 0 | 4 | 0 |
| `flows` | 5 | 4 | 0 | 1 | 0 |
| `interactions` | 5 | 4 | 0 | 1 | 0 |
| `kpi` | 13 | 4 | 0 | 9 | 0 |
| `prototype` | 231 | 0 | 0 | 231 | 0 |
| `screens` | 21 | 17 | 1 | 3 | 0 |
| `uc01-uc14` | 70 | 61 | 5 | 4 | 0 |
| `uc15-uc21` | 35 | 35 | 0 | 0 | 0 |
| **合計** | **390** | **131** | **6** | **253**（非原型 **22** ＋ 原型 **231**） | **0** |

- 逐組統計（Commit A `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`）：DEV-7（`52810448418`/1）`29/4/2`、DEV-8（`52810448403`/1）`32/1/2`、DEV-9（`52810448401`/1）`70/1/18`。`131 + 6 + 22 + 231 = 390`，0 重複、0 缺漏。原型沿用 Run `52384395403`/1（`runner_sha=45050e6e`）。
- 正式 390 列對帳指令（可重跑驗證）：
  ```sh
  OUT=".artifacts/ux4-uat-dev-10-3bf6e217"
  python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
    --reconcile-matrix --require-complete-390 \
    --runner-sha 3bf6e2173cba6fcb6f503ec60a9a6a607f22145c \
    --prototype-runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4 \
    --batch "$OUT/dev7/evidence=c6c738d5bfc5e8a5954d29d2431b8fcffe9ca1e815b42f7e5dfe5e1ec3695b0a" \
    --batch "$OUT/dev8/evidence=2554940c477f2ea3d264ff101bc24e01ce49fe4677f2b253380c22eef13d689d" \
    --batch "$OUT/dev9/evidence=68c1762b4a7cd38ba44f035f1198be94e5d0d5f5d0f6471314cc10896a04a560" \
    --batch "$OUT/proto/evidence=9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d" \
    --report-json "$OUT/reconcile-390-3bf6e217.json" \
    --report-md "$OUT/reconcile-390-3bf6e217.md"
  ```
- 歷史基準保留：`df149b91`、`bd73acb5` 與 `a5830441` 計數同為 `131/6/22+231`（前版收據與原件目錄分開保存）；`c2ee3738` 為 `132 passed / 6 failed / 21 非原型 not_run + 231 原型 not_run = 390`；原 PR `#710` 基準（`45050e6e`）為 `119 passed / 6 failed / 34 非原型 not_run + 231 原型 not_run = 390`（`missing=0`）。
- `operational_acceptance_eligible`: **`false`**
- `visual_review_required`: **`true`**
- `acceptance`: **`pending`**（母卡 `UX4-UAT` 之 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 均維持 `pending`，本卡不登錄）
- 6 項保留 `failed`：5 項歷史固定 `M` 產品失敗（`UC-01.return`, `UC-02.return`, `UC-06.entry`, `UC-06.recovered`, `UC-08.recovered`）＋ `F13`（`UX4-PROFILE`）。

## 89 項逐 ID 原件索引（`remaining-all`，run `52810448401`）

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
| `keyboard` | `passed` | `F01` | `service-agent,delivery-operator` | `keyboard-before.png` / `keyboard-after.png` | - |
| `forms` | `passed` | `F03` | `member-a,finance-operator` | `forms-before.png` / `forms-after.png` (+`forms-f15-validation.png`) | - |
| `handoff` | `passed` | `F14` | `finance-operator,finance-checker,sales,delivery-operator,service-supervisor` | `handoff-before.png` / `handoff-after.png` | - |
| `receipts` | `not_run` | `F05` | `analyst,service-agent,delivery-operator,internal-auditor` | `receipts-before.png` / `receipts-after.png` | 已完成研究、建議、通路文案、受眾摘要、發布與逐戶回執核對，並重算證據包 SHA-256 及核對原始稽核事件；惟管理端未掛載 outbox 檢視畫面，無法於瀏覽器完成 audit/outbox 對照（另驗 tests/e2e/ux4_uat/test_bound_receipts.py） |
| `midnight` | `passed` | `F21` | `finance-operator` | `midnight-before.png` / `midnight-after.png` (+`midnight-costs.png`) | - |
| `flow-model` | `passed` | `F03` | `suitability-reviewer,member-a,research-supervisor,analyst,service-agent,delivery-operator,cms-operator` | `flow-model-before.png` / `flow-model-after.png` (+`flow-model-f03.png`) | - |
| `flow-standard` | `passed` | `F13` | `cms-operator,analyst-signer,service-supervisor` | `flow-standard-before.png` / `flow-standard-after.png` (+`flow-standard-f14.png`, `flow-standard-period.png`) | - |
| `flow-private` | `passed` | `F12` | `member-portfolio-advisor,member-portfolio-supervisor,member-b,member-a,analyst,delivery-operator` | `flow-private-before.png` / `flow-private-after.png` | - |
| `flow-sales` | `not_run` | `F06` | `sales-supervisor,sales,finance-operator` | `flow-sales-before.png` / `flow-sales-after.png` | 已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：成熟同源升級分母 (same_source_upgrade_rate)、成熟續約分母 (renewal_rate)、完整服務收入貢獻 (service-economics contribution) |
| `flow-control` | `passed` | `F08` | `finance-operator,aml-officer,sales,compliance-reviewer,internal-auditor,audit-reviewer,compliance-supervisor,finance-checker` | `flow-control-before.png` / `flow-control-after.png` | - |
| `F01` | `passed` | `F01` | `service-agent,service-agent-2,service-supervisor` | `F01-before.png` / `F01-after.png` (+`F01-return.png`, `F01-focus.png`, `F01-returned.png`) | - |
| `F02` | `passed` | `F02` | `research-supervisor,product-operator,compliance-reviewer` | `F02-before.png` / `F02-after.png` (+`F02-snapshot-1.png`, `F02-snapshot-2.png`, `F02-pending_research.png`, `F02-pending_compliance.png`, `F02-approved.png`, `F02-paused.png`) | - |
| `F03` | `passed` | `F03` | `suitability-reviewer` | `F03-before.png` / `F03-after.png` | - |
| `F04` | `passed` | `F04` | `research-supervisor` | `F04-before.png` / `F04-after.png` | - |
| `F05` | `not_run` | `F05` | `analyst,analyst-reviewer,compliance-reviewer,analyst-signer` | `F05-before.png` / `F05-after.png` (+`F05-draft-preview.png`) | 已分查本輪異人覆核草稿與合成已簽模型包。草稿缺同版合資格模擬簽署回執 |
| `F06` | `not_run` | `F06` | `sales` | `F06-before.png` / `F06-after.png` | 無具同意證據、連結 S01 商機且允許認領的未指派待辦 |
| `F07` | `passed` | `F07` | `sales-supervisor` | `F07-before.png` / `F07-after.png` | - |
| `F08` | `passed` | `F08` | `finance-operator,finance-checker` | `F08-before.png` / `F08-after.png` (+`F08-trace-recognition.png`, `F08-check-resolution.png`) | - |
| `F09` | `passed` | `F09` | `sales,member-a` | `F09-before.png` / `F09-after.png` | - |
| `F10` | `passed` | `F10` | `member-a,contract-operator` | `F10-before.png` / `F10-after.png` (+`F10-rejected-and-original.png`) | - |
| `F11` | `not_run` | `F11` | `delivery-operator,service-agent` | `F11-before.png` / `F11-after.png` (+`F11-delivered.png`, `F11-accepted.png`, `F11-correction.png`) | 已實測送達、受理、未知原件、原發布更正連結（`e012bfa5-8c7e-42ac-a30f-b982afc4f364`），以及另一筆發布的撤回（`e4390428-2f8a-44d5-b2f6-16704bbc96b4`）。M08 的更正與撤回是互斥終態，同一筆發布的更正與撤回對照未驗 |
| `F12` | `passed` | `F12` | `member-portfolio-advisor,member-b,member-a` | `F12-before.png` / `F12-after.png` (+`F12-member-b.png`) | - |
| `F13` | `failed` | `F13` | `cms-operator,member-b` | `F13-before.png` / `F13-after.png` (+`F13-contracts.png`, `F13-profile.png`, `F13-portfolios.png`, `F13-signals.png`, `F13-opportunities.png`, `F13-services.png`) | 產品缺陷（`UX4-PROFILE`）：Customer 360 signals: summary has 17 records but the detail renders 18 rows |
| `F14` | `passed` | `F14` | `service-agent,service-supervisor` | `F14-before.png` / `F14-after.png` (+`F14-draft.png`, `F14-timeline.png`) | - |
| `F15` | `passed` | `F15` | `finance-operator` | `F15-before.png` / `F15-after.png` (+`F15-preview.png`, `F15-pending.png`) | - |
| `F16` | `passed` | `F16` | `aml-officer,aml-supervisor,sales` | `F16-before.png` / `F16-after.png` (+`F16-restricted.png`) | - |
| `F17` | `passed` | `F17` | `compliance-reviewer` | `F17-before.png` / `F17-after.png` | - |
| `F18` | `passed` | `F18` | `internal-auditor,audit-reviewer,audit-finance-owner` | `F18-before.png` / `F18-after.png` (+`F18-report.png`, `F18-owner.png`) | - |
| `F19` | `passed` | `F19` | `hr-operator,research-supervisor` | `F19-before.png` / `F19-after.png` | - |
| `F20` | `passed` | `F20` | `delivery-operator,member-a` | `F20-before.png` / `F20-after.png` (+`F20-handoff.png`) | - |
| `F21` | `passed` | `F21` | `finance-operator,compliance-reviewer` | `F21-before.png` / `F21-after.png` (+`F21-period.png`, `F21-summary.png`, `F21-cohort-0-0.png`, `F21-source-id.png`, `F21-destination.png`, `F21-returned.png`, `F21-unavailable.png`, `F21-midnight-after.png`) | - |
| `X1` | `not_run` | `F04` | `service-agent,delivery-operator` | `X1-before.png` / `X1-after.png` | 本輪發布僅 1 位有效模型訂戶，已核對該戶交付與回執，無法驗證同版多名訂戶逐戶回執 |
| `X2` | `passed` | `F12` | `member-a,member-b,member-portfolio-advisor,member-portfolio-supervisor` | `X2-before.png` / `X2-after.png` (+`X2-withdrawn.png`) | - |
| `X3` | `passed` | `F03` | `suitability-reviewer` | `X3-before.png` / `X3-after.png` | - |
| `X4` | `passed` | `F10` | `member-a,contract-operator` | `X4-before.png` / `X4-after.png` | - |
| `X5` | `passed` | `F05` | `analyst,analyst-reviewer,service-agent,delivery-operator` | `X5-before.png` / `X5-after.png` (+`X5-freeze.png`, `X5-publications.png`) | - |
| `X6` | `passed` | `F20` | `compliance-reviewer,analyst-reviewer` | `X6-before.png` / `X6-after.png` (+`X6-revoked.png`) | - |
| `X7` | `not_run` | `F11` | `delivery-operator` | `X7-before.png` / `X7-after.png` | 已核對同版模型交付（`f971eefa-c748-4220-97cc-0508ceee93c3`）。管理端沒有發布後撤除單戶權益的操作入口，且本輪同版僅 1 位有效訂戶，撤權後甲拒讀、乙可讀未驗（對照 `qa/test_ux_v4_delivery.py:13-45`） |
| `X8` | `not_run` | `F15` | `finance-operator` | `X8-before.png` / `X8-after.png` | 已分列核對兩筆退款。待查退款以原鍵查回且不可重送。另一筆已確認退款在收證環境重放同一 PSP 回調，送出及同來源分錄前後各 1 筆。管理端沒有重放 PSP 回調的入口，畫面重放未驗（另驗 `qa/test_ux_v4_finance.py`） |
| `X9` | `passed` | `F16` | `aml-officer,aml-supervisor,sales,tenant-2-aml-officer` | `X9-before.png` / `X9-after.png` | - |
| `X10` | `not_run` | `F07` | `sales-supervisor,sales-supervisor-2,marketing` | `X10-before.png` / `X10-after.png` | 已完成 S01 v2 草稿、模擬、異人核准、v1 歷史保留與行銷隱私隔離；惟缺乏 v1 與 v2 雙版成熟分母比較資料（另驗 qa/test_ux_v4_crm.py） |
| `UC-15.entry` | `passed` | `F08` | `finance-operator,contract-operator` | `UC-15.entry-before.png` / `UC-15.entry-after.png` (+`UC-15.entry-finance-denied.png`) | - |
| `UC-15.normal` | `passed` | `F08` | `finance-operator` | `UC-15.normal-before.png` / `UC-15.normal-after.png` | - |
| `UC-15.exception` | `passed` | `F08` | `finance-operator` | `UC-15.exception-before.png` / `UC-15.exception-after.png` | - |
| `UC-15.return` | `passed` | `F08` | `finance-checker` | `UC-15.return-before.png` / `UC-15.return-after.png` | - |
| `UC-15.recovered` | `passed` | `F21` | `finance-operator` | `UC-15.recovered-before.png` / `UC-15.recovered-after.png` (+`UC-15.recovered-trace-recognition.png`, `UC-15.recovered-revenue-run.png`, `UC-15.recovered-period-close.png`, `UC-15.recovered-accounting-export.png`, `UC-15.recovered-period.png`) | - |
| `UC-16.entry` | `passed` | `F15` | `finance-operator` | `UC-16.entry-before.png` / `UC-16.entry-after.png` | - |
| `UC-16.normal` | `passed` | `F15` | `finance-operator,finance-checker` | `UC-16.normal-before.png` / `UC-16.normal-after.png` | - |
| `UC-16.exception` | `passed` | `F15` | `refund-service,finance-operator` | `UC-16.exception-before.png` / `UC-16.exception-after.png` | - |
| `UC-16.return` | `passed` | `F15` | `finance-operator,finance-checker` | `UC-16.return-before.png` / `UC-16.return-after.png` | - |
| `UC-16.recovered` | `passed` | `F15` | `finance-operator` | `UC-16.recovered-before.png` / `UC-16.recovered-after.png` | - |
| `UC-17.entry` | `passed` | `F16` | `finance-operator,aml-officer` | `UC-17.entry-before.png` / `UC-17.entry-after.png` | - |
| `UC-17.normal` | `passed` | `F16` | `aml-officer` | `UC-17.normal-before.png` / `UC-17.normal-after.png` (+`UC-17.normal-evidence.png`) | - |
| `UC-17.exception` | `passed` | `F16` | `aml-officer,sales` | `UC-17.exception-before.png` / `UC-17.exception-after.png` | - |
| `UC-17.return` | `passed` | `F16` | `aml-officer,aml-supervisor` | `UC-17.return-before.png` / `UC-17.return-after.png` | - |
| `UC-17.recovered` | `passed` | `F16` | `aml-officer,aml-supervisor,sales` | `UC-17.recovered-before.png` / `UC-17.recovered-after.png` | - |
| `UC-18.entry` | `passed` | `F17` | `compliance-reviewer` | `UC-18.entry-before.png` / `UC-18.entry-after.png` | - |
| `UC-18.normal` | `passed` | `F17` | `compliance-reviewer,marketing` | `UC-18.normal-before.png` / `UC-18.normal-after.png` | - |
| `UC-18.exception` | `passed` | `F17` | `marketing` | `UC-18.exception-before.png` / `UC-18.exception-after.png` | - |
| `UC-18.return` | `passed` | `F17` | `compliance-reviewer,marketing` | `UC-18.return-before.png` / `UC-18.return-after.png` | - |
| `UC-18.recovered` | `passed` | `F17` | `marketing,compliance-reviewer` | `UC-18.recovered-before.png` / `UC-18.recovered-after.png` (+`UC-18.recovered-replay.png`) | - |
| `UC-19.entry` | `passed` | `F19` | `hr-operator` | `UC-19.entry-before.png` / `UC-19.entry-after.png` | - |
| `UC-19.normal` | `passed` | `F19` | `analyst-signer` | `UC-19.normal-before.png` / `UC-19.normal-after.png` | - |
| `UC-19.exception` | `passed` | `F19` | `hr-operator,analyst-signer` | `UC-19.exception-before.png` / `UC-19.exception-after.png` | - |
| `UC-19.return` | `passed` | `F19` | `analyst-signer,research-supervisor` | `UC-19.return-before.png` / `UC-19.return-after.png` | - |
| `UC-19.recovered` | `passed` | `F19` | `compliance-supervisor,hr-supervisor` | `UC-19.recovered-before.png` / `UC-19.recovered-after.png` | - |
| `UC-20.entry` | `passed` | `F18` | `internal-auditor` | `UC-20.entry-before.png` / `UC-20.entry-after.png` | - |
| `UC-20.normal` | `passed` | `F18` | `internal-auditor` | `UC-20.normal-before.png` / `UC-20.normal-after.png` | - |
| `UC-20.exception` | `passed` | `F18` | `audit-finance-owner` | `UC-20.exception-before.png` / `UC-20.exception-after.png` | - |
| `UC-20.return` | `passed` | `F18` | `audit-reviewer` | `UC-20.return-before.png` / `UC-20.return-after.png` | - |
| `UC-20.recovered` | `passed` | `F18` | `audit-finance-owner,audit-reviewer,internal-auditor` | `UC-20.recovered-before.png` / `UC-20.recovered-after.png` | - |
| `UC-21.entry` | `passed` | `F01` | `delivery-operator,member-a` | `UC-21.entry-before.png` / `UC-21.entry-after.png` (+`UC-21.entry-delivery.png`) | - |
| `UC-21.normal` | `passed` | `F20` | `delivery-operator,finance-operator` | `UC-21.normal-before.png` / `UC-21.normal-after.png` (+`UC-21.normal-delivery.png`, `UC-21.normal-period.png`) | - |
| `UC-21.exception` | `passed` | `F20` | `delivery-operator` | `UC-21.exception-before.png` / `UC-21.exception-after.png` | - |
| `UC-21.return` | `passed` | `F20` | `finance-checker` | `UC-21.return-before.png` / `UC-21.return-after.png` | - |
| `UC-21.recovered` | `passed` | `F20` | `delivery-operator,member-a,finance-operator` | `UC-21.recovered-before.png` / `UC-21.recovered-after.png` (+`UC-21.recovered-period.png`) | - |

> DEV-7（`UC-01`–`UC-07`，35 項）與 DEV-8（`UC-08`–`UC-14`，35 項）共 70 項逐 ID 原件見 `tools/ux4-uat-operations-windows/` 與上述兩筆歷史 GitHub Actions 產物；231 項原型導覽逐 ID 原件索引見 [`tools/ux4-uat-prototype-windows/README.md`](../ux4-uat-prototype-windows/README.md)。

## UX4-UAT-DEV-10 34 筆非原型未執行完整盤點、21 筆隔離補件與 13 筆產品缺口交接

任務 `UX4-UAT-DEV-10`（基準 `origin/dev=287bdc8b`），接回母卡 **`UX4-UAT`**。**本交付不修改凍結 `C=6d0f8743eeb086827dec7559f3f8f829a19edeec`、受測合併版 `M=7253c90065bbc2c5591360c4e25bb14255fe3efa`、母卡或其候選、產品源碼、工作流、權限、驗收門檻與任何外部服務。** 既有 6 項產品失敗（`UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered`、`UC-08.recovered`、`F13`）與 231 項 Figma Present 原型未執行全部原樣保留；`operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`。

對帳原件來源（主庫唯讀）：`.artifacts/ux4-uat-acceptance-audit-7253c900/audit-390-report.md` 與 `reconcile-390.json`（390 列唯一 ID、0 缺漏、`119 passed / 6 failed / 265 not_run`；扣除 231 項原型導覽後共 **34** 筆非原型未執行：`4 + 17 + 13 = 34`）。

> **注意**：下表第二欄皆填中文分類，不使用 backtick 狀態詞，避免干擾 `parse_readme_evidence_record` 對上方 89 列正式原件表之唯一 ID 解析。

### 一、21 筆合成事件（4）與資料前置／收證器缺口（17）逐案處置

| 原始 ID | 類型 | 原批次 | 工具端入口與接回位置 | 處置結果與最小移交差異 |
| --- | --- | --- | --- | --- |
| `UC-01.recovered` | 合成事件 | `DEV-7` | `tools/ux4-uat-operations-windows/{run_operations.py,operations.mjs}` (`prepare_dev10_operations_fixture` / `verifyUc01ReplayReadback`) | 透過正式 webhook v2 重送並記錄 `replay_event_id`／`replay_outcome`（拒收 `quarantined`／`rejected`）；JS/Python 雙端 `_validate_dev10_passed_causal_fields`／`validateDev10PassedItem` 逐案強制綁角色、UI 動作、HTTP 路徑、重放結果與前後客戶／答案雜湊一致 |
| `UC-02.recovered` | 合成事件 | `DEV-7` | `tools/ux4-uat-operations-windows/{run_operations.py,operations.mjs}` (`uc02_v3` / `verifyUc02PausedNoFallback`) | 改建獨立型錄系譜 `pantheon-model-portfolio-dev10`（不干擾原 `001` 案）：先匯入並三段核准上架較舊 `v3`、再匯入待審 `v4`，以 `member-a` 瀏覽器 `fetch` 實查 `GET /api/v1/member/catalog/portfolios` 完成核准前／核准後／暫停後三點會員可見清單讀回（移除 `?? 3`／`?? null` 預填，拒收 `['v2']` 等退修／隔離版混入） |
| `UC-04.exception` | 合成事件 | `DEV-7` | `tools/ux4-uat-operations-windows/{run_operations.py,operations.mjs}` (`uc04_delayed` / `verifyUc04DelayedReadback`) | 透過 `prepare_catalog` wrapper 先建延遲申請並暫切 `legendflow_subscriptions.mode="unknown"`；`verifyUc04DelayedReadback` 與雙端檢核嚴格拒收「已完成」／`completed` 字樣與假回執，確認 `delayed_app != upgrade.application_id` |
| `X8` | 合成事件 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`x8_replay`／`x8ReplayError`／`_validate_x8_readbacks`） | 待查退款與重放退款是兩筆不同退款，分列記錄。待查退款只做原鍵查回與禁止重送。另一筆已確認退款在夾具內重放同一 PSP 回調，前後各清點一次同租戶、同來源的分錄與送出次數，都必須是同一筆。**固定 `M` 的管理端沒有重放入口**，所以此項不得通過，只能以完整讀回維持未執行 |
| `UC-03.exception` | 資料前置 | `DEV-7` | `tools/ux4-uat-operations-windows/{run_operations.py,operations.mjs}` (`uc03_no_match` / `verifyUc03NoMatchReadback` / `recordUc03NoMatch`) | `create_no_match_customer` 以正式 API 建立 M03 `not_suitable` 評估，並把該客戶的會員身分 `dev10-no-match-member` 放進合成登入清單。收證器先在 F03 核對單筆排除、歷史與目前的無匹配，再以同一客戶開 F10，核對沒有可申辦的模型、勾選框 0 個、「建立申辦」停用。會員端與審查端的評估時間、評估版次、規則版次與工作區版次必須相同。未執行的舊判讀已移除，見第十四節 |
| `X3` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`dev10.no_match`） | 讀當前同戶的評估與匹配。結論只取適合度詳情的標題欄，必須恰為「不適合」，不再搜尋整頁文字。另驗零候選、停止推薦原因與評估 ID |
| `UC-07.return` | 資料前置 | `DEV-7` | `tools/ux4-uat-operations-windows/{run_operations.py,operations.mjs}` (`uc07_failed_sig` / `checkUc07Readback` / `verifyUc07FailedSigNoPublication`) | 對齊凍結 `M=7253c900` `report_signature/service.py:672-700`（隔離與有效失敗皆回 `202` 且重開）：強制核對回調 `status == 202`、`body["status"] == "accepted"`（拒收 `"quarantined"`）、`event_id`／`receipt_id`、M07 稽核事件 `reason_code == "provider_verification_failed"`、`state == "ready_to_sign"`、完整分頁（`next_cursor === null`）及 0 筆發布 |
| `F05` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`runScreen` `F05`） | 修訂稿與已簽模型包分開記錄。收證器自己上傳修訂稿且不代簽，因此此項在固定 `M` 不得通過。未執行時須留下修訂稿的簽署 ID 與簽署檔摘要為空的讀回。`research.tsx:freeze` 送出空 `required_review_ids` 屬 `UX5-RESEARCH` |
| `UC-12.normal` | 資料前置 | `DEV-8` | `tools/ux4-uat-operations-windows/run_operations.py` (`uc12_mature_s01`) + `tools/ux4-uat-operations-uc08-14/operations.mjs` (`runUc12Normal`) | 夾具端補 2 筆 `now - 45d` 合成 `SourceSignal` 並回撥 `m10._clock`（`finally` 還原）產生 S01 成熟分母（`denominator=2 > 0`）並保留 `UC-12.exception` `insufficient_sample`／`success_rate=None`；雙端收據檢核已強制綁 `mature_cohorts_count > 0`、`rule_version === "v" + rule_number` 與觀察窗。已取得 D8 `operations.mjs` 授權並完成 `runUc12Normal` 切回 S01 後 DOM 讀回（Run `52683251130`/1 通過） |
| `F07` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/run_operations.py` (`dev10.crm_mature`) | 回撥 `m10._clock` 補齊 3 筆 `now - 45d` 之 S01 成熟 cohort（`denominator > 0`） |
| `flow-sales` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/run_operations.py` (`dev10.crm_mature`) | 工具端已補 S01 成熟 cohort；**移交缺件**：`same_source_upgrade_rate`、`renewal_rate` 與 `service-economics` 成熟分母依賴 M02 到期與 M14 跨期間 `CostStatement`（追 `UX5-KPI`／`UX5-ATTRIBUTION`），未滿觀察期不得補零 |
| `X10` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}` (`dev10.crm_mature.x10_handoff_reason`) | `install_rule_clock` 讓合成 M10 時鐘依標記檔前進三個階段。收證器在畫面核准 v2 後，依序產生 v1 與 v2 各一批名單，等兩批都過觀察期再比較。v2 之前的 v1 成熟分母必須不變。時鐘用完一定還原，缺任一批即失敗，不再記未執行，見第十四節 |
| `F06` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}` (`dev10.f06_unassigned`) | 固定 `M` 的 `SourceCrmService.generate_source`（`apps/api/src/modules/crm/ux_sources.py`）一律指派承辦人，沒有人選時回 `no_assignee`，沒有公開 API 可產生未指派的 S01 待辦。補齊非空查詢結果與缺前置對照後維持未執行。移交理由已改引函式名稱，不再引用行號 |
| `F11` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`dev10.f11_correction`） | 原發布讀到 `corrected`，另開一筆發布讀到 `withdrawn`，兩者分列。M08 的更正與撤回是互斥終態，同一筆的對照未驗，因此此項在固定 `M` 不得通過 |
| `X1` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`verifyX1RecipientReceipts`／`_validate_x1_recipients`） | 夾具另建合成會員丙並完成模型訂閱，再用正式流程簽發一份兩戶同收的專用發布（`publish_to_two_members`）。收證器核對同一決策、簽發版本與發布，並逐戶開啟交付與回執。交付、會員、回執、事件都須相異，且等於夾具送出的兩戶。少於兩戶即失敗，不再記未執行，見第十四節 |
| `X7` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`runCross` `X7`） | 與 `X1` 讀同一份兩戶發布。固定 `M` 的契約頁有逐筆「暫停」鈕：契約作業員可讀頁面但按鈕停用，契約主管具暫停權但讀契約回 `403`，所以此項不得通過。未執行時須留下兩戶交付、契約與權益讀回、停用按鈕及主管遭拒的畫面。日後主管可讀契約時，會員端應讀 `/api/v1/member/feed` 與 `/api/v1/member/reports/{id}/access` |
| `UC-19.exception` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`dev10.uc19_people`） | 只接受 `dev10.uc19_people` 指定的研究版次。缺夾具就維持未執行，不改取其他受阻項目。畫面承辦必須是申報交易的同一人 |
| `UC-19.return` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`dev10.uc19_people` / `uc19Recusable` / `uc19Target` / `uc19Evidence` / `uc19Receipt`） | 核對迴避與改派兩次寫入、證據及版次。改派後切回原承辦，畫面必須仍看得到該列、承辦已是新的人，且沒有任何可用動作。看不到該列視為失敗 |
| `F19` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`dev10.uc19_people`） | `UC-19.entry`、`UC-19.exception`、`UC-19.return`、`UC-19.recovered` 都須通過。人員、資格異動、資格起訖與複核期限須與 `UC-19.entry` 同一筆，資格起日也要與畫面相符 |
| `flow-control` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`dev10.flow_control_earned_refund`） | 退款頁須顯示同一筆原付款、退款與分錄。該退款的每一筆獎金明細都要有已核准的沖回，並在獎金頁與退款頁各核對一次。`UC-17.recovered`、`UC-18.recovered`、`UC-20.recovered` 都須通過。稽核包另由 `audit-reviewer` 覆核 |
| `X9` | 資料前置 | `DEV-9-REM` | `tools/ux4-uat-remaining-windows/{run_operations.py,operations.mjs}`（`verifyX9CrossTenantIsolation`） | 第二租戶固定為 `tenant-2-aml-officer`／`5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012`。業務拒讀頁、業務中性佇列與跨租戶頁都不得出現 AML 案件 ID 或原付款 ID |

### 二、13 筆非原型產品缺口在最新 `origin/dev` 的逐案重現與歸屬（不重寫 KPI 實作）

重現版本為 `origin/dev=52625bea487c6f1760f3245864fd912f9da55f18`。本分支未改產品檔，測的就是該版產品碼。做法是用 `tests/e2e/ux4_uat/windows` 的合成夾具在行程內建立資料，再以各角色呼叫正式 API（指令見表後）。

**`UX5-KPI-DEV-29` 已結案（PR `#731`），未補下列回跳連結，不能再當承接卡。** 未完成的 KPI 項目改交母卡 `UX5-KPI`，其寫入範圍包含 `apps/api/src/modules/analytics/`。九項指標的 `compliance-reviewer` 明細查詢均回 `403`，屬預期的權限負例，不是連結被隱藏。

| 原始 ID | 類型 | `52625bea` 實測 | 責任檔與實際差異 | 承接與接回驗法 |
| --- | --- | --- | --- | --- |
| `KPI-eligible_match_rate` | 產品缺口 | `suitability-reviewer` 1 筆，5 個 `M03/matching_assessment` 來源皆無連結 | `analytics/portfolio.py:18` 建立 `Evidence` 時未給 `link`、`link_roles` | `UX5-KPI`。補來源連結與授權角色後，從 F21 明細點回原件 |
| `KPI-recommendation_acceptance_rate` | 產品缺口 | `suitability-reviewer` 3 筆，評估、推薦組合、訂閱回執來源皆無連結 | `analytics/portfolio.py:18,47,52` | `UX5-KPI`，同上 |
| `KPI-signal_processing_time` | 產品缺口 | `research-supervisor` 7 筆，`M05/decision_event`、`M07/verified_signature` 皆無連結 | `analytics/portfolio.py:94,107` | `UX5-KPI`，同上 |
| `KPI-research_basis_completeness` | 產品缺口 | `research-supervisor` 2 筆，決策、報告版本、發布來源皆無連結 | `analytics/portfolio.py:94,101-102` | `UX5-KPI`，同上 |
| `KPI-same_source_upgrade_rate` | 待新版本複驗 | `sales-supervisor` 1 筆，`M10/source_assignment` 已連到 `/crm/opportunities` | `analytics/module_facts.py:3393` 已由 `UX5-KPI-DEV-26`（PR `#632`）補上。凍結 `M` 沒有此修正 | 不需新實作。受測版本更新後，用 `sales-supervisor` 重跑 F21 |
| `KPI-rule_conversion_rate` | 待新版本複驗 | `sales-supervisor` 10 筆，每筆指派來源都有商機連結 | 同上 | 同上 |
| `KPI-renewal_rate` | 產品缺口 | `sales-supervisor` 0 筆，沒有可核對的到期續約明細 | `analytics/module_facts.py:2895,3472`（`_renewal`）。合成資料缺已到期且可續約的契約。`retention_rate` 是另一個指標 | `UX5-KPI`。需先有到期續約樣本，再驗明細與連結 |
| `KPI-audit_evidence_time` | 產品缺口 | `internal-auditor` 1 筆，`M14/audit_plan`、`M14/evidence_pack` 皆無連結 | `analytics/module_facts.py:3097-3122`（`_audit`） | `UX5-KPI`。補稽核計畫連結後，由 `internal-auditor` 重跑 F21 |
| `KPI-unknown_resolution_time` | 產品缺口 | `finance-operator` 1 筆，`M14/refund_unknown`、`M14/refund_callback` 皆無連結 | `analytics/module_facts.py:4644,4696`（`_recovery`、`_unknown`） | `UX5-KPI`。補原退款連結後，由 `finance-operator` 重跑 F21 |
| `receipts` | 產品缺口 | 後端 `GET /internal/platform/outbox` 回 `200`，`apps/admin/src` 沒有任何 `outbox` 引用 | `apps/api/src/longhao_platform/http.py:155` 有資料，管理端缺檢視畫面 | 尚無承接卡，須由 Supervisor 指派。接回時跑 `tests/e2e/ux4_uat/test_bound_receipts.py`，並在畫面核對同一筆事件 |
| `UC-03.recovered` | 產品缺口 | `suitability-reviewer` 連續重評兩次皆回 `200`，評估版次維持 `7 → 7 → 7` | `matching/service.py:837-843`（`_update`）在結論相同時不建新版。`MatchingScreen.tsx` 沒有變更評估來源的入口 | `UX5-MATCH`。須由補件或型錄變更產生新版，再核對舊版規則與釐清原因 |
| `UC-10.recovered` | 產品缺口 | `member-b` 工作區只列 `adoption_decision`，不含同輪 `private.decision` | `decision/member_portfolio.py` 與 `MemberPortfolioScreen.tsx:999-1013` 未關聯補研決策 | `UX5-MEMBER`。補關聯後，於 F12 對同一筆決策回報不採納 |
| `UC-11.return` | 產品缺口 | 撤回同意後聯絡回 `409 outreach_suppressed`，只剩 `close_failed`。管理端 `recordConsent` 只有 API 定義，沒有元件呼叫 | `customer_identity_application/api.ts:337` 缺畫面入口。`SourceCasePanel.tsx` 的 `withdrawn` 是關閉商機，不是撤回聯絡同意 | `UX5-OPPORTUNITY`。補入口後跑 `qa/test_ux_v4_crm.py:484-504`，並從 F06 核對停止聯絡 |

<details>
<summary>重現指令（不開連接埠，決策資料庫寫入新建暫存目錄）</summary>

```sh
db=$(mktemp -d)
LONGHAO_ENV=test LONGHAO_DECISION_SQLITE_PATH="$db/m05.sqlite" PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$PWD/apps/api/src:$PWD:$PWD/tests/e2e/ux4_uat/windows" python - <<'PY'
import json
from collections import Counter
import scenario_fixture, run_windows, manual_scenarios
from fastapi.testclient import TestClient
from longhao_platform.synthetic_seed import Seeder
from qa.test_ux_v4_analytics import auth
def prep(app, records):
    s = Seeder(TestClient(app), scenario_fixture.existing_world(app.state.runtime))
    scenario_fixture.sample_case(s.client, "member")
    manual_scenarios.extend(s, records); return {}
scenario_fixture.prepare = prep
app, _, rec = run_windows.build_fixture("manual")
c = TestClient(app); G = lambda p, u: c.get("/api/v1" + u, headers=auth(p))
K = dict(eligible_match_rate="suitability-reviewer", recommendation_acceptance_rate="suitability-reviewer", signal_processing_time="research-supervisor",
  research_basis_completeness="research-supervisor", same_source_upgrade_rate="sales-supervisor", rule_conversion_rate="sales-supervisor",
  renewal_rate="sales-supervisor", audit_evidence_time="internal-auditor", unknown_resolution_time="finance-operator")
for k, p in K.items():
    b = G(p, f"/analytics/metrics/{k}/records").json(); rows = b.get("records", b.get("items"))
    n = Counter(f"{q['module']}/{q['resource']}:{q['link'] and q['link'].rsplit('/', 1)[0]}" for r in rows for q in r.get("sources", r.get("evidence", [])))
    d = G("compliance-reviewer", f"/analytics/metrics/{k}/records")
    print(k, p, "rows", len(rows), dict(n), "| compliance-reviewer", d.status_code)
u = f"/customers/{rec['standard']['customer_id']}/portfolio-matching"; a = G("suitability-reviewer", u); v = [a.json()["evaluation_version"]]
for n in (1, 2):
    r = c.post("/api/v1" + u + "/evaluations", json={"action": "evaluate"}, headers={**auth("suitability-reviewer"), "If-Match": a.headers["etag"], "Idempotency-Key": f"dev10-probe-{n}"})
    a = G("suitability-reviewer", u); v.append(a.json()["evaluation_version"])
print("UC-03.recovered evaluate", r.status_code, "evaluation_version", v)
w = G("member-b", f"/member-portfolio-workspaces/{rec['private']['contract']}"); ds = [x["decision_id"] for x in w.json()["decisions"]]
print("UC-10.recovered", w.status_code, "decisions", ds, "private.decision", rec["private"]["decision"], rec["private"]["decision"] in ds, "adoption_decision", rec["private"]["adoption_decision"] in ds)
print("receipts outbox", c.get("/internal/platform/outbox", headers=auth("internal-auditor")).status_code)
PY
```

此夾具略過 `X6`、`midnight` 兩組情境，與本表無關。

</details>

`X1`、`X7` 的雙戶探測：`qa/test_ux_v4_delivery.py`、上述 CRM 案例與 `tests/e2e/ux4_uat/test_bound_receipts.py` 在 `52625bea` 共 7 項通過。同版研究報告發布有兩筆不同交付 ID，停用甲的權益後，甲讀取回 `403`、乙仍回 `200`。模型訂戶另由 `test_decision_subscriber_cut_and_exclusive_owner` 驗證兩戶受眾與單戶排除。這是 API 層結果，不能取代 Edge 操作，兩案維持未執行。

### 三、DEV-10 §0.7 驗證證據與限制

| 驗證範圍 | 命令 | 結果／退出碼 | 限制 |
| --- | --- | --- | --- |
| PR #738 `860d2cbc` Windows Edge 退修與 F03/F10 防護（固定 `M=7253c900`，runs `52631658754` / `52631658769` / `52631658768`） | `UC-03.{entry,normal,exception}` / `UC-07.return` / `UC-12.exception` / `UC-21.recovered` / `X3` / `UC-19.return` / `F19` / `flow-control` / `X8` | 已整合修正待 Windows 重跑 | 套用回收七檔 `seven.patch`＋`combined-uat/target-checks.patch`＋`uc03combo/{ordering,ownership-test}.patch`＋`order-guard`＋`receipt-guard`：`UC-03` 保留原升級評估與申請歸屬不覆寫且 JS/Python 兩端阻擋缺 F10 同會員證據之 `passed`；`UC-07.return` 驗證共用 `model` 線 `analyst-signer` 200、完整分頁與正例對照；`UC-12` 補 2 筆保 `insufficient_sample`；`UC-21.recovered` 由 `scroll_with_dev10` 先跑 `prepare_dev10_remaining_fixture` 再執行 `manual_scenarios.scroll` 並斷言 `state == "unknown"`；`X3` 改真實 `not_suitable` 評估；`UC-19.return`/`F19` 嚴格綁定目標工作、證據欄位與雙動作回執；`flow-control`/`X8` 以 `nullcontext` 相容凍結 `M=7253c900` |
| PR #738 `535df3f4` Windows Edge 回歸修正（Run `52644148046` / `52644148124` / `52644148118`） | `UC-03.exception`（DEV-7）與 `UC-19.return` / `UC-19.recovered`（DEV-9） | 已修待重跑 | `535df3f4` 實測 DEV-8 `32/1/2` 無操作回歸；DEV-9 有 69 項通過（`F07`/`F11`/`X3`/`UC-19.exception`/`flow-control`/`X9`/`UC-21.recovered` 全過，`F13` 保留固定 `M=7253c900` 產品失敗），唯一操作回歸為 `UC-19.return` 未等 `recuse`／`assign` 背景刷新且未綁角色查詢 `/api/v1/people/work-items`，誤配切頁前被銷毀的 `analyst-signer` 回應拋 `Protocol error` 並波及 `UC-19.recovered` 角色驗證與 `F19`。本輪全部 work-items 觀察均顯式帶入角色，並於 `recuse` 與 `assign` 後等齊同角色刷新與畫面渲染 |
| 語法檢查 | `node --check` 與 `python3 -B -m py_compile`（DEV-7/8/9 工具與測試檔） | 通過，exit 0 | 離線靜態語法核對 |
| Commit A `a58304411116b9bf8ad1d9b8f643e1a3794b4d20` 代管 Windows Edge 三組同版原件 | `DEV-7` Run `52683251361`/1、`DEV-8` Run `52683251130`/1、`DEV-9` Run `52683251129`/1 | 全部通過完整性核驗（exit `0`）；嚴格 verify 與錯版 runner SHA 均 exit `1` | `DEV-7`: `29/4/2`（`77` PNGs／`58` unique，收據 `537cc572...883d`，`collect` exit `1`）；`DEV-8`: `32/1/2`（`81` PNGs／`72` unique，收據 `86fd5ac8...bc61`，`collect` exit `1`）；`DEV-9`: `70/1/18`（`302` PNGs／`246` unique，`784/784` HTTP 帶 `role`，收據 `37b12f67...465b`，`collect` exit `1`，`--reject-not-run` exit `1`）。合計 390 列：`131 passed / 6 failed / 22 非原型 not_run / 231 原型 not_run`（0 重複、0 缺漏，0 `operation` 失敗） |
| 歷史 Commit A `c2ee3738cff9b35e8ff79f2e1a4e73cae431d0a8` 保留 | `DEV-7` Run `52653033856`/1、`DEV-8` Run `52653033886`/2、`DEV-9` Run `52653033875`/1 | 已由 `a5830441` 取代 | 舊 `c2ee3738` 合計 `132/6/21+231`（其中 `F11` 當時誤以無關撤回記通過，已修正） |
| 統一三批次 README-only skip 規則與回歸 | 三組 `run_operations.py --check-skip` ＋ 三組測試檔新增回歸 | 通過，exit `0` | 互相列入彼此 README，強制直接父提交、非 README 拒略過、缺任一組拒略過、收據摘要與前一版不同且跨組不重複、支援 `--receipt-sha256`；Windows `test_receipt.py` 測試夾具強制 `newline="\n"`。Commit B 綠燈僅代表 README-only 略過收證，不算通過，實測結果以 Commit A 原件為準 |
| DEV-7 工具回歸 | `node --test tools/ux4-uat-operations-windows/test_operations.mjs` | 38/38 通過，exit 0 | 0 fail / 0 skipped；含三批次 skip 回歸、`UC-04` DOM「待查原回執」正反例與 `UC-03.exception` F10 防護 |
| DEV-8 工具回歸 | `node --test tools/ux4-uat-operations-uc08-14/test_operations.mjs` | 18/18 通過，exit 0 | 0 fail / 0 skipped；含 `runUc12Normal` 切回 S01 後 DOM 核對與三批次 skip 回歸 |
| DEV-9 工具回歸 | `node --test tools/ux4-uat-remaining-windows/test_operations.mjs` | 82/82 通過，exit 0 | 0 fail / 0 skipped；含 `UC-19.return` 角色綁定、競態、`F19` 複核期限解析正反例 |
| DEV-9 收據與 390 對帳回歸 | `.venv/bin/python -m unittest discover -s tools/ux4-uat-remaining-windows -p 'test_receipt.py'` | 46 ran, OK (skipped=1)，exit 0 | 含 `UC-01.recovered` `/360` 路徑、`UC-12.normal` 新格式與三批次 skip 回歸；1 項既有 env-gated `UX4_R4_OPERATIONS_ZIP` skip |
| 原型工具回歸 | `.venv/bin/python -m unittest discover -s tests/e2e/ux4_uat/windows -p 'test_receipt.py'` | 14/14 OK，exit 0 | 原型與窗口收據回歸測試全過 |
| In-process FastAPI 夾具實測（凍結 `M=7253c900` + `C=6d0f8743`） | `.venv/bin/python` 執行 `serve_operations_scenario` 與 `serve_policy_scenario`（替換 `serve_fixture` 為 `build_fixture("manual")`，無 socket） | 全數通過，exit 0 | DEV-7：`upgrade_unchanged=true`、`delayed_app_distinct=true`、`delayed_state="unknown"`、真實 `uc03_no_match` HTTP 200、`f10_available=false`、`uc07` `analyst-signer` 200 / `signature_id=null` / `pubs=0`、`uc12` `sample=2, denom=2, insufficient_sample, success_rate=null`。DEV-9：真實 `no_match` HTTP 200、`flow_control` `available=true, adj_count=2, approved=true, -15`、`x8_replay` `duplicate`/`quarantined`/`submit_count=1`、`uc19_people` `available=true, ready_to_sign_count=1`、`uc21_recoverable` `state="unknown"`、`x9` 第二租戶資訊就緒 |
| 原件完整性核對與差異空白檢查 | `parse_readme_evidence_record` ＋ `git diff --check` | 通過，exit 0 | DEV-7 既有紀錄表 `35/25/4/6`、DEV-9 `89/63/1/25` 未異動；未追蹤 `apps/admin/node_modules` 絕對 symlink 為預存環境檔，未 stage；本 VM 未執行 Windows Edge、Playwright 或 Docker Compose |

### 四、PR `#738`（`d64b6a25` / Commit A `c2ee3738` → 中繼 `bf4993d7`..`0cfb1731` → 最終 Commit A `a5830441`）Codex 獨審退修 §0.7 逐項追蹤

| 編號 | 退修問題摘要與舊版重現 | 本輪修正與驗證結果（`write_scopes` 13 檔內） | 最終 `a5830441` 實測與負例結果 |
| --- | --- | --- | --- |
| 1（P1） | 正式 390 對帳混版：`reconcile_matrix` 拒 `A`、`D7`/`D8` 硬鎖 `b3dd6ad6`、`D7` `--verify` 誤傳 `runner_sha`、缺第 6 項 `F13` 失敗與 `parents[4]` 靜默略過 | `KNOWN_PRODUCT_FAILURES_AT_M` 補齊 `F13`（`UX4-PROFILE`）；`reconcile_matrix`／`run_operations.py` 補 `--ops-runner-sha` 與 `--prototype-runner-sha` 嚴格拒混版與錯批次；D7 `verify_bundle` 強制比對 `runner_sha`；`test_receipt.py` 改用 `git rev-parse --git-common-dir` | 實跑 390 對帳 `total=390, missing=0`（`131/6/22+231`）；缺 D7 批、錯 D8 摘要、重複 D7 批、混版 `ops-runner-sha` 及篡改 `UC-01.return`/`F13` 全拒（exit `1`） |
| 2（P1） | 缺操作誤過：將 `UC-01.recovered`、`UC-02.recovered`、`UC-04.exception`、`UC-07.return`、`UC-12.normal` UI/HTTP/斷言換成無關點擊仍通過；`UC-07` 接受 `quarantined` | D7 JS/Python 雙端新增 `_validate_dev10_passed_causal_fields`／`validateDev10PassedItem`；修 `UC-01.recovered`（`body.id` 與 `/360`）、`UC-04.exception`（「待查原回執」納入待確認規則，仍拒「已完成」）、`UC-07.return`（`m07.receive_analyst_signature` 拒收稽核過濾，拒 `quarantined`）；延後 `M09` `seed_accepted` 消弭 `UC-08.return` 競態 | 真實 `a5830441` 副本變異：`UC-01` 移 `/360`、`UC-02` 回退 v3、`UC-04` 改「已完成」、`UC-07` 改 `quarantined`、`UC-12` 改 `v999` 全拒（exit `1`） |
| 3（P1） | 會員與分母：`UC-02.recovered` 傳 `memberVisibleRefs=[]` 與預填 `3`/`null`；`D8` `runUc12Normal:1513` 用切換前 API 且未核對切回後成熟分母 DOM | `UC-02.recovered` 改獨立 `v3`/`v4` 系譜並以 `member-a` 實查 3 點目錄（`resp.text()` + `AbortController` 消弭 1200s 逾時）；取得 D8 `operations.mjs` 授權重寫 `runUc12Normal` 僅讀切回後 `cohorts` 與 DOM（刪除預設 `?? 1`） | Windows Edge `52683251361`（`UC-02.recovered`）與 `52683251130`（`UC-12.normal`）均通過且無 `operation` 失敗 |
| 4（P1） | `F11` 誤拿無關撤回 `0d7ab440` 當原發布；`X8` 跨筆退款未驗 `submit_count=1`／`duplicate`／`quarantined` | `F11` 僅查原 `f11Pub`（`2aa9989c-...`）並要求 `corrected_publication_id`，M08 互斥終態下誠實維持未執行；`X8` 綁同筆退款重放前後讀回、拒 `submit_count=2` | Windows Edge `52683251129` `F11` 與 `X8` 皆維持誠實未執行且附完整原始 ID 移交 |
| 5（P1） | `UC-19.return` 未驗刷新內容與原承辦拒絕、`F19` 未驗資格期與迴避效果；兩端 `SCREEN_STATE_COVERAGE` 與 `18/17` 舊版不符 | `UC-19.return` 修正 `uc19_recuse_refreshed_unassigned`／`uc19_assign_refreshed_new_assignee` 字典比對與雙筆 POST `evidence_id`；`F19` 修 `review_due_at` 自 `有效職務 ...・複核期限 ...` 解析並補 `readTrade` `body` | 真實 `a5830441` 副本變異：`UC-19` 改 `recuse_revision=99`／刪 `uc19_recuse_recorded`、`F19` 清空 `review_due_at`／刪期限斷言全拒（exit `1`） |
| 6（P1） | `X3`／`flow-control`／`X9` 變異未拒收（「適合」、「案件 0 筆」、`tenant-3-sales`） | 雙端收據驗證嚴格綁 `X3` `not_suitable`/`suitability_denied`、`flow-control` `forms.payment_id`／AML 案件／`audit-reviewer` 獨立覆核及 `X9` `tenant-2-aml-officer` | 真實 `a5830441` 副本變異：`X3` 刪空候選斷言、`flow-control` 改角色、`X9` 刪跨租戶 404 全拒（exit `1`） |
| 7（P2） | `X10` 缺值補零、單參測試、`X1`/`X7` 舊 `model.*`/`member-b`/管理端 `/deliveries`、`F06` 空 `original_ids` | `X10` 保留實測 `v1` 分母、缺 `v2` 維持 `null` 並補四參測試；`X7` 對齊 `qa/test_ux_v4_delivery.py` 會員 feed/access 與第三位訂戶移交；`F06` 補查詢 `original_ids` | Windows Edge `52683251129` `X10`/`X1`/`X7`/`F06` 均附完整移交資訊 |
| 8（P2） | 13 筆產品缺口仍引 `287bdc8b` 行號且誤將 `close_failed`/`withdrawn` 等同撤回行銷同意 | 上表第二節已核對 `origin/dev=b9898150`、`c4678526`（0 變動）及 `52625bea`（已含 PR `#731` `6eb2caec` `UX5-KPI-DEV-29`）與 `qa/test_ux_v4_crm.py:484-504` | 已完成文件核實（不重寫 KPI） |

- 中繼除錯記錄保留：`bf4993d7`（`52670459219`/`52670459281` `m07.` 前綴、`52670459271` `F19` 複核期限與 `UC-19.return` 斷言）、`af1297f9`（`52673727900`/`52673727899` `Path(work)`、`52673727952` `readTrade` `body`）、`3ee397dc`（`52674883880`/`52674883603` `state` vs `status`）、`f430c1b8`（`52676490890`/`52676490789` M07 尾隨 `None` 稽核）、`2d737eed`（`52677498639` `UC-01` `body.id`、`UC-04`「待查原回執」、`UC-02` `fetch` body 未消費逾時；DEV-8 `52677498571` 與 DEV-9 `52677498652` 無操作失敗）、`ab1d319b`（`52681495013` `/360` 驗證路徑、`52681495007` `UC-08.return` `world.tick()` 競態；DEV-9 `52681495041` 無操作失敗）、`0cfb1731`（`52682467326` `test_receipt.py:1093` 模擬 `/360`；DEV-7 `52682467328` 與 DEV-8 `52682467340` 無操作失敗）。
- 本機離線回歸結果：`DEV-7 node` **`38/38`**、`DEV-8 node` **`18/18`**、`DEV-9 node` **`82/82`**、canonical `.venv` `DEV-9 test_receipt.py` **`46 ran, OK (skipped=1)`**、原型 `test_receipt.py` **`14/14 OK`**。

### 五、`a5830441` 之後的複核與修正（分支 `claude/ux4-uat-dev-10`）

接手者用 `a5830441` 的三組原件重跑正式對帳與變異測試。舊驗證器仍會接受下列竄改，本輪已全部拒收。真實原件在新驗證器下仍通過完整性核驗，正式 390 列對帳結果不變：`131` 通過、`6` 失敗、`22` 筆非原型及 `231` 筆原型未執行。

| 對應退修 | 舊版 `4719dfb3` 重現 | 本輪修正 |
| --- | --- | --- |
| 2、3 | `UC-02.recovered` 改最終版次、`UC-12.normal` 改樣本數或成熟群組仍通過 | JS 與 Python 兩端核對四次審核的動作順序與 `If-Match`，並比對畫面上的樣本、方案、月份與客群 |
| 4 | `F11` 未執行項刪除更正原件，或換成無關撤回原件仍通過 | 移交內容須對應畫面上的原發布、更正交付、回執與權益 |
| 4 | `X8` 宣稱已重放，但刪除重放證據或改變重放後版次仍通過 | 宣稱重放就必須附同筆證據。退款版次、回執、待查退款與查詢鍵均須一致 |
| 5 | `UC-19.return` 改原承辦、`F19` 改複核期限仍通過。原承辦頁若沒有顯示該工作，會被當成已阻擋 | 原承辦須與前案人員相同且不得等於新承辦。複核期限須等於畫面時間。工作須實際顯示才核對按鈕，並捲入截圖範圍 |
| 6 | `flow-control` 改認列、素材或稽核版次，`X9` 改案件版次或刪除第二租戶 ID 仍通過 | 分別綁定退款畫面、`UC-18.recovered`、`UC-20.recovered`、AML 案件畫面及注入的租戶 |
| 1 | hosted runner 沒有主庫稽核檔時，重複 ID、混版及錯租戶反例會一起略過 | 稽核檔核對拆成獨立測試，反例在所有環境都會執行 |
| 8 | 九項 KPI 仍移交已結案的 `UX5-KPI-DEV-29`，`renewal_rate` 誤指 `_retention` | 第二節改為 `52625bea` 逐案實測，更新承接卡與責任檔 |

**尚未取得的證據：** 本輪改動了 `UC-19.return` 與 `X8` 的收證動作，`a5830441` 原件不能代表新候選的 Edge 結果。新候選的 PR 建立後會重跑三組 Windows 收證，審查時須以該同版原件為準。

**無法獨立對照的欄位：** 第六節已重新盤點，並更正本節原先不完整的清單。

離線結果：DEV-7 `38/38`、DEV-8 `18/18`、DEV-9 `83/83`；DEV-9 收據 47 項，46 項通過、1 項因缺 R5 舊原件（`UX4_R5_OPERATIONS_ZIP`）略過；原型收據 `8/8`。

### 六、欄位綁定重新盤點與 `6a924d0e` 原件狀態（分支 `claude2/ux4-uat-dev-10`）

以 `a5830441` 三組真實原件，對 21 筆中已通過的 12 筆逐欄改值或刪除，再交驗證器判定。`6a924d0e` 的驗證器仍會接受下表的竄改。本輪只改驗證器，沒有改收證動作，所以 `6a924d0e` 的原件仍可用新驗證器核對。

| 案例 | `6a924d0e` 仍接受的竄改 | 本輪對照來源 | 配對反例 |
| --- | --- | --- | --- |
| `UC-01.recovered` | 改 `answer_sha256`、`event_version`、`replay_outcome` | `UC-01.entry` 另次開啟同一收件的摘要、版次，以及畫面「附件無法讀取 · 來源版次 2」。`replay_outcome` 須為原收件狀態，取代原先只排除三個字詞的檢查 | 兩案任一邊改值或缺值 |
| `UC-02.recovered` | 改 `catalog_id_v1`、`catalog_id_v2`、`portfolio_ref` | v1 對 `UC-02.exception`，v2 對 `UC-02.normal`。`portfolio_ref` 須為夾具的 DEV-10 系譜，取代原先只查非空的檢查 | 改值、v1 與 v2 對調、換成 `001` 系譜 |
| `UC-04.exception` | 把 `contract_id` 換成已同步案的契約 | 申請與契約都不得等於 `UC-04.normal` 的已同步案 | 契約或申請與已同步案相同 |
| `UC-12.normal` | 改 `cohorts_count`，刪 `comparisons_count` | 群組數與成熟群組須對應 `UC-12.entry` 畫面的群組卡。`comparisons_count` 須為非負整數 | 改群組數、刪除或負值、卡片清單為空或月份不同 |
| `UC-19.exception` | 改或刪 `period` | `UC-19.normal` 送出申報時的期間 | 改值、刪除 |
| `flow-control` | 改 `refund_version` | `X8` 另頁讀取同一筆退款的版次、分錄與退款 ID | 三欄各改一次 |

對照案沒有通過時，被對照的案例也不得通過。DEV-7／DEV-8 的規則在 JS 與 Python 兩端相同，DEV-9 的規則在 Python 收據驗證器。

**原件裡沒有第二份讀回，無法獨立對照的欄位：**

| 案例 | 欄位 | 目前只驗到 |
| --- | --- | --- |
| `UC-01.recovered` | `replay_event_id` | 非空 |
| `UC-04.exception` | `application_version`、`evaluation_version` | 正整數 |
| `UC-04.exception` | `contract_id` | 非空，且不是已同步案的契約 |
| `UC-07.return` | `signature_request_id`、`callback_receipt_id`、`callback_event_id` | 非空 |
| `UC-07.return` | `version` | 正整數。畫面只顯示 `version_number` |
| `UC-12.normal` | `comparisons_count` | 非負整數 |
| `X3` | `version` | 有值。畫面只顯示評估次數與規則版次，沒有匹配版次 |

這些欄位只靠收據 SHA-256 防止事後竄改，不能當成獨立證據。

**`6a924d0e` 同版原件：** 三份 ZIP 尚未取得，所以逐案分類、圖像核對及同版 390 列對帳都還沒做。以下只來自 job 日誌：

| 批次 | Run／attempt | Artifact ID | 日誌統計（過／敗／未執行） | 日誌列出的產品失敗 | 收據 SHA-256 |
| --- | --- | --- | --- | --- | --- |
| DEV-7 | `52697188759`／1 | `18217813119` | 29／4／2 | `UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered` | `bfbc77abe98c9c7330fb4d4621bb10c396b73e1854c04ffe79fd47fdaf100c84` |
| DEV-8 | `52697188896`／1 | `18217279816` | 32／1／2 | `UC-08.recovered` | `1967586f65d50362e7b897a4bef5d444fc15430db70df7da6dfdd4333e10c185` |
| DEV-9 | `52697188752`／1 | `18218043819` | 70／1／18 | `F13` | `f596b6232fb11f3065332cb966fc696075d831a5eed71938e72d9e2c293cba20` |

六項失敗與凍結 `M` 的已知產品失敗相同，全部保留。日誌沒有列出未執行項的 ID，不能用 `a5830441` 的清單代替。`52697188839`／1 只代表 `Specification and database verification` 成功，不是完整 CI 或產品驗收。

取得 ZIP 後，先核對封存檔 SHA-256（DEV-7 `aa77a09c58afef77b18a548fdfa1dc94b08ec6a5f7d9c9046b328caf9e0e598b`、DEV-8 `1088d7179ef1e8e05e3db8587d9488ddeff7b1322774fdb3292aa2134a3897c8`、DEV-9 `cb57ab04ba5fdaa81f8e298a9a1ef03047709d230d1c40c5c7e52c135941e9f8`），解壓至 `$OUT/{dev7,dev8,rem,proto}` 後執行：

```sh
python3 -B tools/ux4-uat-remaining-windows/run_operations.py \
  --reconcile-matrix --require-complete-390 \
  --runner-sha 6a924d0ecbff75d3c85c7e8be0e3e4b377c8b0a8 \
  --prototype-runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4 \
  --batch "$OUT/dev7/evidence"=bfbc77abe98c9c7330fb4d4621bb10c396b73e1854c04ffe79fd47fdaf100c84 \
  --batch "$OUT/dev8/evidence"=1967586f65d50362e7b897a4bef5d444fc15430db70df7da6dfdd4333e10c185 \
  --batch "$OUT/rem/evidence"=f596b6232fb11f3065332cb966fc696075d831a5eed71938e72d9e2c293cba20 \
  --batch "$OUT/proto/evidence"=9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d \
  --report-json "$OUT"/reconcile-390-6a924d0e.json \
  --report-md "$OUT"/reconcile-390-6a924d0e.md
```

本分支的新 SHA 會另收一輪原件。`6a924d0e` 的原件只能代表 `6a924d0e`。

**本輪檢查結果：**

| 檢查 | 結果 |
| --- | --- |
| Node 回歸 | DEV-7 `38/38`、DEV-8 `18/18`、DEV-9 `83/83` |
| DEV-9 收據回歸 | 47 項中 46 項通過，1 項略過（缺 runner `8522d125` 的 R5 舊原件）。提供 `UX4_R4_OPERATIONS_ZIP` 的真實原件測試已實跑通過 |
| 原型回歸 | `tests/e2e/ux4_uat/windows` `14/14`、`tools/ux4-uat-prototype-windows` `8/8` |
| `a5830441` 原件的正式 390 對帳 | exit `0`：`131` 過、`6` 敗、`22` 非原型未執行、`231` 原型未執行，無重複或缺漏 |
| 混版與缺件 | 舊原件冒充 `6a924d0e`、缺 DEV-8、重複 DEV-7、錯原型 SHA、錯摘要、混入 `c2ee3738`，皆 exit `1` |
| 上輪竄改清單 | Python `129` 筆、JS `20` 筆全部拒收 |

`a5830441` 的結果只證明驗證器行為，不代表 `6a924d0e` 或本分支新 SHA 的 Edge 實測。

### 七、`bd73acb5` 同版原件的正式結果（前版紀錄）

**原件綁定 `bd73acb5aaa1f3e06607c5c312b26544da4c3591`。** 記錄本節的提交是它的直接子提交，只改三份 README，本輪未重跑 Windows 收證。能否沿用這批原件，由獨立審查者 Codex 依差異判定。

第五、六節提到「尚未取得」的原件，由本節補上的是 `bd73acb5` 這一輪。`6a924d0e` 的三份 ZIP 仍未取得。

| 批次 | Run | Artifact ID | ZIP 與收據摘要 | 過／敗／未執行 | 失敗項 |
| --- | --- | --- | --- | --- | --- |
| DEV-7 | `52740310917` | `18236766030` | 皆與派工清單相符 | 29／4／2 | `UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered` |
| DEV-8 | `52740310807` | `18235479279` | 皆與派工清單相符 | 32／1／2 | `UC-08.recovered` |
| DEV-9 | `52740310844` | `18237145736` | 皆與派工清單相符 | 70／1／18 | `F13` |

三份收據的 `runner_sha` 都是 `bd73acb5`，`product_sha` 都是 `7253c900`。attempt 取自派工紀錄，原件沒有這個欄位。完整摘要見各批次 README 的正式紀錄表。原件存於主庫未追蹤目錄 `.artifacts/ux4-uat-dev-10-bd73acb5/`。

**390 列對帳：** exit `0`，131 過、6 敗、22 筆非原型未執行、231 筆原型未執行，沒有重複或缺漏。六項失敗與凍結 `M` 的已知產品失敗相同，全部保留。

**21 筆合成事件與資料前置：** 12 筆通過，9 筆未執行。寫「建議」的承接卡尚未確認接手。

| 原始 ID | 批次 | 結果 | 原件 ID | 實測結果或移交 |
| --- | --- | --- | --- | --- |
| `UC-01.recovered` | DEV-7 | 通過 | 收件 `a3a03b7e-6d11-4fc2-a75b-31f250abb896`；重送事件 `116036e1-1421-498b-939d-3e1d4b4a503d`；客戶前後同為 `978c98af-facb-4957-9785-5a4e9b331211` | 重送回 `202`，客戶與問卷摘要不變。圖上可見收件、客戶、摘要及來源版次 2 |
| `UC-02.recovered` | DEV-7 | 通過 | v4 `2f2da4cb-5e47-46d5-9145-8c1cdb826fa4`；v3 `00fbb868-b3b8-4a89-861e-470c275b115e` | 會員可見清單依序為 v3、v4、空。圖上 v4 已暫停，v3 為「已核准・非現行上架」，沒有退回舊版 |
| `UC-04.exception` | DEV-7 | 通過 | 申請 `f7130d16-7dbf-43b1-a27a-5d0d6099e002`；契約 `b0a41abb-0a6a-4639-8844-b4634983c748` | LegendFlow 狀態為 `unknown`，沒有回執。圖上顯示「待查原回執」 |
| `X8` | DEV-9 | 未執行 | 待查退款 `fd9bb722-3828-40a3-831a-d5bfcf503c4f`；重放退款 `26f4a675-20c8-45bb-bf44-56b32f3f3853`；分錄 `e70e945d-e2b6-43d2-a6bf-e019ca825527`；回執 `0a27d1e9-f5a6-53a8-8c11-2802abff84f4` | 兩筆是不同退款。待查退款只做原鍵查回。重放退款得到 `duplicate` 與 `quarantined`，版次 7 不變。這版的「分錄 1 筆」只由單一 `journal.id` 推得，未清點同來源分錄，見第八節。**產品前置**：退款頁沒有重放入口。建議由 `UX5-REFUND` 確認 |
| `UC-03.exception` | DEV-7 | 未執行 | 客戶 `18bc89d0-7648-46eb-a115-011347608295`；評估 `9d9603bb-097d-4a6a-be89-519b6081836f` | F03 顯示無匹配、零候選，圖上可見停止推薦原因。**共用種子前置**：`synthetic_identities.py` 缺第三位獨立會員，無法在 F10 驗證不得申辦。尚無承接卡 |
| `X3` | DEV-9 | 通過 | 客戶 `6e0adc04-f607-4cd5-bc3e-472d3f259d3b`；評估 `06568c43-fefc-4a2f-83bc-362e24486bbf` | 評估為 `not_suitable`，匹配原因為 `suitability_denied`。圖上可見「不適合」與客戶 ID |
| `UC-07.return` | DEV-7 | 通過 | 報告 `08da687e-b755-43a9-a8ed-e94b7dd58b7a`；回調事件 `f99080fb-2c30-4b94-9e59-c6c6dea45753`；回執 `d71655da-1614-4fc6-b796-cb5af364cc43` | 驗簽失敗，稽核原因為 `provider_verification_failed`，該報告 0 筆發布。圖上是已發布的對照報告 |
| `F05` | DEV-9 | 未執行 | 修訂稿 `a3a48793-4c0a-4721-8b16-485415d43947`；已簽對照 `dfab7c10-1b15-4357-bea9-31c93c3f0c04` | 修訂稿沒有同版簽署回執，不以另一份已簽報告代替。**產品前置**：`research.tsx:293` 仍可能送出空的覆核清單，由 `UX5-RESEARCH` 承接。簽署須由合資格人員執行 |
| `UC-12.normal` | DEV-8 | 通過 | S01／v1／2026-11 | 成熟樣本與分母為 2／2，觀察期 7 天。圖上可見，並標示樣本不足、不可計算 |
| `F07` | DEV-9 | 通過 | S01／v1／2026-11；6 筆商機 ID 見原件 `sales_s01` | 成熟樣本與分母為 3／3，圖上可見 |
| `flow-sales` | DEV-9 | 未執行 | 商機 `be4477d4-d8f1-4551-ad02-616011be3f66`；申請 `29ce5aa4-557e-4073-ad25-157dcfcba91b` | S01 分母已補為 3。**產品前置**：升級與續約分母、服務貢獻仍為空，未補零。由 `UX5-KPI`、`UX5-ATTRIBUTION` 承接 |
| `X10` | DEV-9 | 未執行 | S01 規則 v1 對 v2 | v1 分母為 3，v2 為空。**時序前置**：v2 核准後尚無滿觀察期的樣本。尚無承接卡，建議由 `UX5-OPPORTUNITY` 確認 |
| `F06` | DEV-9 | 未執行 | 已指派對照商機 `be4477d4-d8f1-4551-ad02-616011be3f66`；承辦 `3c4e11d4-71ff-5c5f-be11-d4133354d779` | 7 筆待辦中有 6 筆未指派，但沒有一筆同時連到具同意證據的 S01 商機並允許認領。**產品前置**：S01 產生名單時一律指派承辦人。建議由 `UX5-OPPORTUNITY` 確認 |
| `F11` | DEV-9 | 未執行 | 原發布 `485e9e93-26ae-4096-a2a1-96f187c2740b`；更正發布 `c722e5cf-758e-4989-a1e4-62f162cadbe7`；另一筆撤回 `a29eb339-63ff-4089-972b-03f79fbea883` | 原發布為 `corrected`，圖上可見。這版收據的畫面狀態欄「恢復」誤寫成已核對撤回原發布，實際沒有，見第八節。**產品規格前置**：更正與撤回是互斥終態，不能用另一筆撤回代替。建議由 `UX5-DELIVERY` 確認規格 |
| `X1` | DEV-9 | 未執行 | 發布 `e9e43dfe-488b-49c5-913f-b566e5b2aec6`；交付 `a6ba6148-0a33-47b9-9de5-d0d7fadbc26d` | 只有 1 位收件人，圖上為「共 1 筆」。**共用種子前置**：缺第三位模型訂戶。尚無承接卡 |
| `X7` | DEV-9 | 未執行 | 發布 `e9e43dfe-488b-49c5-913f-b566e5b2aec6`；交付 `a6ba6148-0a33-47b9-9de5-d0d7fadbc26d` | 只有 1 位收件人。**前置**：同 `X1`，另缺單戶撤權入口。建議由 `UX5-DELIVERY` 確認 |
| `UC-19.exception` | DEV-9 | 通過 | 報告 `586fa113-a1e2-4759-8242-fa3a5d29e329`；申報 `a1238e0d-c4a0-49b2-aa5a-19d75ff6f175` | 簽署遭 `PEOPLE_INSTRUMENT_CONFLICT` 阻擋。圖上可見申報標的與期間 |
| `UC-19.return` | DEV-9 | 通過 | 迴避證據 `ace35495-4d24-50f2-b51c-47fb2a975572`；改派證據 `15dfe43c-3add-5976-9ceb-3e176da39a2f` | 版次 2 → 3 → 4，承辦改為 `fe381f94-93d8-5440-b9bb-f65bad9433f3`。圖上可見新承辦與原承辦的利益衝突 |
| `F19` | DEV-9 | 通過 | 人員 `0fac437b-eb5f-59aa-9d16-a77b3dc73c55`（版本 123）；申報 `a1238e0d-c4a0-49b2-aa5a-19d75ff6f175` | 複核期限、資格期限與改派結果均符合。before 圖可見人員版本、複核期限及已核准申報 |
| `flow-control` | DEV-9 | 通過 | 付款 `6e4cfe58-a128-4339-94fd-f6c2b5d63a35`；退款 `26f4a675-20c8-45bb-bf44-56b32f3f3853`；AML 案 `c8db5bcd-60e0-471f-87bd-f534da820304` | 獎金沖回兩筆，均已核准：`-15 TWD`（明細 `1b8d080c-0678-4544-af61-dc61fd212164`、調整 `888932c3-dd1b-450c-b18a-65417cf8ce46`）與 `-35 TWD`（明細 `b97800cf-8aba-4ea5-98a4-264dfe7b11f6`、調整 `066fb067-1685-4bff-88c1-6318553ca149`）。AML 案已解除。稽核包 `b86d3b8b5aeb6137707a0b8d53d61c418a1a75c083a167f519756696f570efa9` 經獨立覆核 |
| `X9` | DEV-9 | 通過 | AML 案 `c8db5bcd-60e0-471f-87bd-f534da820304`；第二租戶 `5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012` | `tenant-2-aml-officer` 查不到案件。圖上為「無權限檢視此資料，或資料不存在」 |

13 筆產品缺口的歸屬見第二節。責任檔從 `52625bea` 到 `origin/dev=8bba80d0` 沒有變動，本輪未重跑該節的重現指令。

**圖像核對：** 已逐一開啟 21 筆與 6 項失敗的主要截圖，其餘 PNG 只由程式核對摘要。以下內容不在截圖範圍，只有收據中的 DOM 斷言可查：

| 案例 | 截圖沒有拍到的內容 |
| --- | --- |
| `X3` | 「適合度未通過，停止推薦」與零候選 |
| `UC-19.exception` | 該工作的利益衝突阻擋文字 |
| `F19` | 資格期限與改派結果。after 圖停在研究主管頁 |
| `flow-control` | 退款、獎金沖回、AML 與稽核包。兩張圖只有對帳首頁與恢復中心 |
| `F06` | 未指派待辦清單 |
| `flow-sales`、`X10` | 缺少的分母欄位 |
| `F13` | 摘要 17 筆與明細 18 筆的對照。`F13-signals.png` 只拍到部分明細列 |

**反例：** 都以本版真實原件執行。

| 反例 | 結果 |
| --- | --- |
| 缺 DEV-8、重複 DEV-7、混入 `a5830441` 的 DEV-8、錯 runner SHA、錯原型 SHA、錯收據摘要 | 6 筆對帳皆 exit `1` |
| 12 筆通過項刪除實際操作，並重算摘要 | 12 筆皆 exit `1` |
| 9 筆未執行項改成通過，並重算摘要 | 9 筆皆 exit `1` |

**離線回歸：** Node 測試 DEV-7 `38/38`、DEV-8 `18/18`、DEV-9 `83/83`。DEV-9 收據 47 項中 46 項通過，1 項因缺 R5 舊原件略過。原型測試 `14/14` 與 `8/8`。

母卡 `UX4-UAT` 的 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`。

### 八、PR `#749`（`6fb02c90`）Codex 獨審退修（收證版 `df149b911be8a314fcf194d8984156d2eb3030c9`）

舊版以 `bd73acb5` 三組真實原件重現。新版的 DEV-7、DEV-8 用同一批原件。DEV-9 收證欄位已改，所以先把 `bd73acb5` 原件改寫成新格式，再套用同一個反例。改寫檔只用來測驗證器，不是收證結果。

54 個單案反例在 `6fb02c90` 全部被接受，在 `df149b91` 全部被拒收。兩種混版組合也由完整對帳成功變成拒收。未竄改的對照組兩版都通過。DEV-9 的規則另用 `a5830441` 的原件改寫檔核對過，結果相同。

| 退修項 | `6fb02c90` 的重現 | `df149b91` 的處理 | 回歸位置 |
| --- | --- | --- | --- |
| 1 混版 | DEV-9 用 `bd73acb5`、DEV-7／8 用 `a5830441`，參數各自正確仍完整對帳成功，反向亦同 | `reconcile_matrix` 要求三批同一 runner。只有 PR `#710` 的三份收據摘要可例外 | `test_reconcile_matrix_strict_bundles_and_rejects_bare_or_forged` |
| 2 假通過 | `F05` 借用覆核案 ID、`F11` 改標撤回、`X8` 假重放、`X1` 用發布 ID 當第二戶，都可改成通過 | `F05`、`F11`、`X7`、`X8` 在固定 `M` 一律不得通過。`X1` 逐戶核對交付、會員與回執 | `test_dev10_codex749_forged_passes_and_empty_handoffs`、`test_r4_js_fields_round_trip` |
| 3 DEV-7／8 缺操作 | 只留搜尋、會員讀取全移到核准前、查成正常申請、實測值為 500 或已有發布、`2／20` 前綴，都可通過 | JS 與 Python 對五案及其對照案核對完整步驟、請求順序、輸入與實測值 | 兩份 `test_operations.mjs` 的 DEV-10 案例 |
| 4 DEV-9 無關操作 | 七案各換成一筆無關點擊仍通過。`X3` 與 `X9` 的頁面文字可夾帶相反結論或受限 ID | 87 案都要依序核對必要步驟，可取得 ID 的步驟另綁定對象。其餘兩案是固定失敗的 `F13`，以及本來就沒有操作的 `X7`。`X3` 只看結論欄，`X9` 三個頁面都查兩種 ID | 同第 2 項 |
| 5 前置 | 前置案清空後，依賴案仍通過。承辦、資格起日、原付款、第二筆沖回可任意改 | 前置未通過時依賴案不得通過。收證端會改記未執行，並寫明是哪個前置。人員、資格、原付款與全部沖回須一致 | 同第 2 項、`test_dev10_prerequisites_match_the_collector` |
| 6 移交 | 刪除原始 ID 或把缺少的分母改成零仍通過。`X7` 收證端與驗證端契約不同 | 未執行但寫明已做的項目，須保留步驟、請求、畫面、原始 ID 與空值讀回。`X7` 兩端改用同一契約 | 同第 2 項 |

收證器寫出的 `X1`、`X7`、`X8`、`X9`、`X10`、`F11`、`UC-15.normal`、`flow-sales`、`flow-control` 項目，會直接交給 Python 驗證器核對，避免兩端契約再度分歧。

**檢查結果（`df149b91`）：**

| 檢查 | 結果 |
| --- | --- |
| Node 回歸 | DEV-7 `40/40`、DEV-8 `18/18`、DEV-9 `85/85` |
| DEV-9 收據回歸，帶 R4 與 R5 原件 | `49/49`，無略過 |
| 原型收據回歸 | `8/8` |
| PR `#710` 四批歷史對帳 | exit `0`，119 過、6 敗、265 未執行，逐 ID 與主庫 `reconcile-390.json` 相同 |
| `bd73acb5` 的 DEV-7、DEV-8 原件 | 新驗證器接受，`29/4/2` 與 `32/1/2` |
| DEV-9 夾具於固定 `M` 行程內執行 | 完成。`X8` 重放前後，同租戶同來源分錄各 1 筆，送出各 1 次 |

**尚未完成（本節為 `df149b91` 提交當下狀態，後續原件結果已補入第九節）：**

- 本節寫入時 `df149b91` 的三組 Windows 原件尚未取得；現已落地核驗，最新正式結果見第九節。第七節保留為 `bd73acb5` 前版紀錄。
- `bd73acb5` 的 DEV-9 原件缺少新欄位，新驗證器不接受。請勿與 `df149b91` 的其他批次合併。
- 本機沒有執行 Edge、模擬 CDP 或完整 CI。

母卡兩項驗收維持 `pending`。

### 九、`df149b91` 同版三組原件核驗、21 案逐案結果與 390 列正式對帳（前版紀錄）

**原件綁定 `df149b911be8a314fcf194d8984156d2eb3030c9`（Commit A）。** 本次 Commit B 是它的直接子提交，只修改三份批次 README（保留 `e28900535c46fd6a33533404760d4dead7535b5d` 第八節紀錄並補齊本節）。原件存放於主庫未追蹤目錄 `.artifacts/ux4-uat-dev-10-df149b91/{dev7,dev8,dev9,proto}`，工具固定 `C=6d0f8743eeb086827dec7559f3f8f829a19edeec`、受測產品固定 `M=7253c90065bbc2c5591360c4e25bb14255fe3efa`、PR `#120`。

#### 9.1 原件清單、`failure.txt` 與雙模式 `--verify`

| 批次 | Run／attempt | Artifact ID | ZIP 位元組／SHA-256 | 收據 SHA-256／`operations.json` SHA-256／`records_sha256` | 首個失敗步驟／`failure.txt` | 過／敗／未執行 | 嚴格 `--verify`／完整性 `--verify --allow-item-failures` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DEV-7 | `52785023808`／1 | `18255821237` | `5492734`／`384dde250ac1ae3c667be67c561d65b9314dd16f59558554d8c8c8996e3ffd22` | `89bf2bb5c56c426f7f00f6c71c4e2a0309bd94a357b9671a501627b3add55cac`／`b7b2dde04b0ab63f7cd9f8fdfd8cf1705a4efa467bacf016d9e5a145848904ad`／`03182ca6958fcaee0ab49b8bfd883d2a6875cf847f96c03538a7f2e84633db77` | Step 11 `Collect UC operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；4 項凍結 `M` 產品失敗） | 29／4／2（`77` PNG、`58` unique） | 退出 `1`／退出 `0` |
| DEV-8 | `52785023979`／1 | `18255426382` | `5124406`／`7ea6767751e0942ef75bd84ec326c3e50423dd1c6a4852f7c3655cefa43d0004` | `13fa150f5162549342d79cdbccb4aab551acd215a3463b9d15354a3028736fbe`／`6809a6bd34095c365d5fdf2739b950df435a679718fa27097692a05f59431b8e`／`7cb734308cb336233b95b8f67757785e7a3ac3334e5fbdf9500a0b6ae79b1b43` | Step 11 `Collect UC-08..UC-14 operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；1 項凍結 `M` 產品失敗） | 32／1／2（`81` PNG、`72` unique） | 退出 `1`／退出 `0` |
| DEV-9 | `52785023951`／1 | `18256031566` | `21736868`／`3a58893f7374b9423dd8b1b92582e5648ae1cf53c57151166cc2af9704c04f2e` | `d801f4bf963951834703095d18fc926db3d41fddf160b6bca8fb163ac872b7b5`／`9aaf520262d4fc45f5b5395a86a713a2f41c9862e3b15bb66f9c718a5f1e59df`／`0e37877a4d68bfa1e7ed6b9248d063863aec7c6f6da95a3d3c5bb98c4f1c1d75` | Step 11 `Collect remaining operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；1 項凍結 `M` 產品失敗） | 70／1／18（`303` PNG、`248` unique） | 退出 `1`／退出 `0` |
| 原型 | `52384395403`／1 | `18088075720` | SHA-256 `3f8386da4e28d9e8dea0fa0b75d8ec1e035d5d20c9b5ae11fff80f3868405101` | `9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d`（`runner_sha=45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`） | 無（`success`） | 0／0／231 | `not_run` 全數保留 |

三份 `df149b91` 收據 SHA-256 均與各自 GitHub Actions 主控台輸出一致，`runner_sha` 全為 `df149b911be8a314fcf194d8984156d2eb3030c9`，`product_sha` 全為 `7253c90065bbc2c5591360c4e25bb14255fe3efa`，`tool_sha` 全為 `6d0f8743eeb086827dec7559f3f8f829a19edeec`，`windows=10.0.26100`、`edge=159.0.4402.55`。DEV-7／DEV-8／DEV-9 的 `commands.browser` 均為 `1`，其餘前置命令均為 `0`。

#### 9.2 390 列對帳結果

執行 `--reconcile-matrix --require-complete-390` 退出 `0`：`total=390`、`passed=131`、`failed=6`、`not_run=253`（非原型 `22` ＋ 原型 `231`）、`missing=0`、0 重複。保留全部 6 項凍結 `M` 產品失敗（`UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered`、`UC-08.recovered`、`F13`）。`operational_acceptance_eligible=false`、`visual_review_required=true`、`acceptance=pending`。報表輸出於主庫 `.artifacts/ux4-uat-dev-10-df149b91/reconcile-390-df149b91.{json,md}`。

#### 9.3 21 筆合成事件與資料前置逐案實測（`df149b91`，12 通過 / 9 未執行 / 0 失敗）

| 原始 ID | 批次 | 結果 | 原件 ID（取自 `df149b91` `operations.json`） | 實測摘要或前置移交 |
| --- | --- | --- | --- | --- |
| `UC-01.recovered` | DEV-7 | 通過 | 客戶 `d41f8dd9-31f4-491b-a814-02e55a08334b`；收件 `b78b1fdd-af9e-466d-bb7e-97718b0f10de`；重送事件 `03485f3d-03c9-492e-ad3e-1fbaf5bdcab8`；`event_version=2` | 5 步驟 / 4 HTTP（0 個 5xx），重送回 `202`，`answer_sha256=959714f8…22a6` 與 `UC-01.entry` 一致 |
| `UC-02.recovered` | DEV-7 | 通過 | v4 `1fa61544-56a7-4137-ba32-b54e16a80183`；v1 `94fa252a-ec39-42b5-b501-c2373769a6ca`；v2 `cd3640c3-489b-4618-bc95-2a5c98cd9475`；v3 `fb13954d-7d46-4524-82bc-494d2cc2473c`；系譜 `pantheon-model-portfolio-dev10` | 8 步驟 / 19 HTTP（0 個 5xx），會員可見清單依序為 `[v3]`、`[v4]`、`[]`，暫停後未回退舊版 |
| `UC-04.exception` | DEV-7 | 通過 | 申請 `d5b5c16b-c5d7-4023-9984-84a922085136`（v6，評估 v2）；契約 `3772262a-075d-4d7b-991f-ba9465b4c990` | 2 步驟 / 2 HTTP，`legendflow_state=unknown`、`receipt_ref=null`，畫面顯示「待查原回執」且與 `UC-04.normal` 區隔 |
| `X8` | DEV-9 | 未執行 | 待查退款 `8deb39ef-814b-4350-a5bd-ecfabe8cbb88`；已確認退款 `ff802d4e-1ca2-4718-87dd-6773edee81eb`；分錄 `aeb1dc86-ee2f-4c0f-add9-4c60700d5898`；回執 `bf07bf8f-90b5-5e62-87f7-a129d25fd94c`；重放事件 `0c3c95ad-0a54-4611-b529-189bdb02bec5`／隔離 `9cc77e2e-db79-4064-8c0e-8fe0e3896004` | 已在收證環境重放同一 PSP 回調：`journal_ids_before==journal_ids_after==[aeb1dc86-…]`、`submit_count_before==submit_count_after==1`、`before/after_refund_version==7`、`duplicate`/`quarantined`。**產品前置**：管理端缺重放 PSP 回調入口 |
| `UC-03.exception` | DEV-7 | 未執行 | 客戶 `0d363d4d-ff33-404d-892e-06e0b6812914`（評估 `e1d4a3ea-67f1-4ffd-9d77-7ca9977c25f9`，當前 v11／歷史 v9）；無匹配客戶 `e4c1a51c-f649-4df0-8802-8d3cb8eaf6d5`（申請 `7901de83-300f-4e0b-b53c-fd5d39f858f5`、評估 `f06e4d66-0779-400d-b558-77de64f17b04`） | 保留 6 步驟 / 8 HTTP / 兩位客戶原始 ID 與零候選畫面讀回。**共用種子前置**：缺同一會員於 F10 實測全拒禁申辦 |
| `X3` | DEV-9 | 通過 | 客戶 `252ca59e-112c-42b9-a177-5635492927ec`；評估 `c096c202-b5ba-4af1-b1f8-e0bca7befcf2`（`not_suitable`、`no_match`、`suitability_denied`、v2） | 1 步驟 / 3 HTTP，`x3_assessment_conclusion=不適合`、`x3_no_choices=0`、`x3_empty_table=0` |
| `UC-07.return` | DEV-7 | 通過 | 報告版 `6d1a37e5-d240-44ec-bf89-e30ada6c17aa`（v2，物件版 6）；簽章請求 `f398e0a0-8107-41fd-96c0-92ecc3098604`；回執 `3dd65908-4fd6-48ec-aebd-2d90d850f397`；事件 `581202a2-4171-4257-86a8-737f023e32dd` | 1 步驟 / 2 HTTP，`callback_status=failed`、`callback_audit_reason=provider_verification_failed`、`publications_for_version=0` |
| `F05` | DEV-9 | 未執行 | 覆核案 `12a297ba-c967-57dc-adbc-04643e132dd2`；上傳版 `50fe1aa2-f073-444c-a49d-6f4389e0de0b`；已簽模型版 `72381ce6-9c5f-4927-909d-ce76d70beb56`／簽章 `efdcd2c7-4f4f-4bb5-a024-dc760c7a70a2` | 保留 4 步驟 / 21 HTTP、`draft_state=in_review`、`draft_signature_id=null`、`draft_signed_sha256=null`。缺本次修訂版簽署回執 |
| `UC-12.normal` | DEV-8 | 通過 | `S01` `v1`、`cohorts_count=2`、`mature_cohorts_count=1`、`sample=2`、`denominator=2`、`observation_window_days=7`、`comparisons_count=0` | 2 步驟 / 5 HTTP，完整儲存格 `2／2・樣本不足（至少 3）`，與 `UC-12.entry` 一致 |
| `F07` | DEV-9 | 通過 | `sales_s01` 6 筆（首筆 `6125769f-dd4c-43ec-b61b-8f30589a5c32`）；`v1`、`online@offer-2026.11`、`2026-11`、`3／3` | 2 步驟 / 5 HTTP（0 個 5xx） |
| `flow-sales` | DEV-9 | 未執行 | 商機 `a4020f69-f80b-45c6-be75-a9a5df435c95`；申請 `74c50656-7f7d-45e7-a406-f11c847b2313`；`sales_s01` 6 筆 | 保留 10 步驟 / 21 HTTP；明確保留 `upgrade_denominator=null`、`renewal_denominator=null`、`upgrade_group=null`、`renewal_group=null`、`service_contribution=null` |
| `X10` | DEV-9 | 未執行 | `sales_s01` 6 筆；`baseline_revision=1`、`draft_revision=1`、`simulated_revision=2`、`v1`→`v2` | 保留 7 步驟 / 16 HTTP；`v1_mature_denominator=3`、`v2_mature_denominator=null` |
| `F06` | DEV-9 | 未執行 | `S01` `v1`、`worklist_total=7`、`unassigned_worklist_count=6`、`sample_assigned_opportunity_id=a4020f69-f80b-45c6-be75-a9a5df435c95` | `claimable_opportunity_id=null`（`crm/ux_sources.py:405-417` 產生商機一律已指派） |
| `F11` | DEV-9 | 未執行 | 原發布 `e012bfa5-8c7e-42ac-a30f-b982afc4f364`（`corrected`）；更正發布 `4d809eb9-163f-497d-a7ad-bedf61948d34`；另一撤回發布 `e4390428-2f8a-44d5-b2f6-16704bbc96b4`（`withdrawn`）；交付 `25708baf-…`／`096bca43-…`／`3ccac7d6-…` | 保留 4 步驟 / 5 HTTP、`same_publication_withdrawal=null`（M08 更正與撤回為互斥終態） |
| `X1` | DEV-9 | 未執行 | 決策 `8424b5b3-f2f7-4911-b7ed-82284f27b629`；發布 `f971eefa-c748-4220-97cc-0508ceee93c3`；唯一交付 `9323ffdc-d510-4238-aa44-aa2547659791`；客戶 `62c425c2-9d97-4e49-af87-ddbfaf220561`；回執 `826c6852-a104-46b2-b399-0a5976050c21` | `recipient_count=1`，採用正式 M09 欄位並保留逐戶回執陣列；缺第二位有效模型訂戶 |
| `X7` | DEV-9 | 未執行 | 模型發布 `f971eefa-c748-4220-97cc-0508ceee93c3`；交付 `9323ffdc-d510-4238-aa44-aa2547659791`；報告版 `72381ce6-9c5f-4927-909d-ce76d70beb56` | `recipient_count=1`、`member_b_delivery=null`（0 步驟 / 1 HTTP，雙端同契約）；缺雙戶與單戶撤權入口 |
| `UC-19.exception` | DEV-9 | 通過 | 報告版 `d5f56153-2f2e-4de9-9d20-b3bbec8e1e14`（v2）；變更 `619a80b7-a706-4026-bf16-0c4f476653f9`（v1）；人員 `0fac437b-eb5f-59aa-9d16-a77b3dc73c55`（v122） | 3 步驟 / 8 HTTP，`signing_block=PEOPLE_INSTRUMENT_CONFLICT` |
| `UC-19.return` | DEV-9 | 通過 | 報告版 `d5f56153-2f2e-4de9-9d20-b3bbec8e1e14`（v2→v3→v4）；原承辦 `0fac437b-…`；改派 `fe381f94-93d8-5440-b9bb-f65bad9433f3`；迴避 `98cdfee3-…`／改派 `195f1dce-…` | 2 步驟 / 13 HTTP，同人同案與前後版次一致 |
| `F19` | DEV-9 | 通過 | 人員 `0fac437b-…`（v123）；變更 `619a80b7-…`（v2）；資格變更 `7dbcbcdf-aa92-4bbd-9145-0fa29177d9ce`；起日 `2026-12-30T15:52:55.985004Z`；迄日 `2027-01-29T15:52:55.985004Z` | 3 步驟 / 6 HTTP，資格起日與 `UC-19.entry` 一致 |
| `flow-control` | DEV-9 | 通過 | 原付款 `cab884cf-730f-4f9c-a845-ead78f8f5c39`（`referred_payment_id` 相同）；退款 `ff802d4e-…`（v7）；分錄 `aeb1dc86-…`；兩筆沖回 `-15 TWD`（`21866c76-0684-42e3-ba75-503cd7dcdb16`）與 `-35 TWD`（`fe927aa9-5004-4c19-9e23-e5524094de56`）；AML `0570cd1f-7d02-4a00-ab77-f20ed50c8681`；稽核計畫 `6a915386-4000-5d52-927c-ceb094bb4b95`（v11） | 7 步驟 / 21 HTTP，原付款與兩筆 approved 沖回、AML 解除及稽核包 `b70a1e72…9ae` 全部對齊 |
| `X9` | DEV-9 | 通過 | AML 案 `0570cd1f-7d02-4a00-ab77-f20ed50c8681`（v6）；原付款 `cab884cf-730f-4f9c-a845-ead78f8f5c39`；第二租戶 `5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012` | 3 步驟 / 7 HTTP，`sales` 403 且無受限附件，`tenant-2-aml-officer` 404，三頁均查無兩種受限 ID |

13 筆產品缺口移交（9 項 KPI 缺回跳／授權明細、`receipts` 缺 outbox 畫面、`UC-03.recovered`、`UC-10.recovered`、`UC-11.return`）在 `df149b91` 原件中均維持 `not_run`，歸屬與重現位置與第二節一致（未改動凍結產品、權限或驗收門檻）。

#### 9.4 實件反例、混版反例與離線回歸結果

未發現新的可重現工具缺口，因此本輪維持 README-only Commit B，不改動 JS／Python 工具碼。

| 檢查項目 | 命令／條件 | 結果 |
| --- | --- | --- |
| 實件正例對照 | `df149b91` 原件 DEV-7、DEV-8、DEV-9 `validate_operations_data` 與四批 `--reconcile-matrix --require-complete-390` | 全數通過（`exit 0`） |
| 54 項單案反例（實件） | 針對 `df149b91` 三組真實 `operations.json` 執行記憶體變異（F2 假通過 8、F3 DEV-7/8 缺步驟／錯序／5xx／前綴 16、F4 DEV-9 無關點擊與 X3/X9 竄改 12、F5 前置清空與跨案／雙沖回不一致 10、F6 移交刪 ID 與 null→0 8） | **`54/54` 全數拒收** |
| 雙向混版與結構反例 | `df149b91` DEV-9 + `bd73acb5` DEV-7/8（含 `--ops-runner-sha`）→ 混版拒收；反向 `bd73acb5` DEV-9 + `df149b91` DEV-7/8（含 `--ops-runner-sha`）→ 因缺欄位拒收；缺 DEV-8、重複 DEV-7、錯 `--runner-sha`、錯 `--prototype-runner-sha`、竄改收據 SHA-256 | **`7/7` 全數 `exit 1`** |
| Node 回歸 | `node --test` 三套 `test_operations.mjs` | DEV-7 **`40/40`**、DEV-8 **`18/18`**、DEV-9 **`85/85`**（0 fail / 0 skipped） |
| Python `py_compile` | 三套 `run_operations.py` ＋ DEV-9 `test_receipt.py` | `exit 0` |
| DEV-9 `test_receipt.py` | 系統 Python（缺 `httpx`）＋ `UX4_R4_OPERATIONS_ZIP`／`UX4_R5_OPERATIONS_ZIP`（`17936393794.zip`，`da0528f4…629`）：49 項中 48 過、1 略過（`test_dev10_second_tenant_authenticator_wrapper`）。改用主庫 `.venv/bin/python` + `PYTHONPATH=.:apps/api/src` 並帶相同 ZIP | **`49/49 OK`（0 skipped）** |
| 原型與 `windows` 單測 | `tools/ux4-uat-prototype-windows` `test_*.py`；`.venv/bin/python` + `PYTHONPATH=.:apps/api/src` 跑 `tests/e2e/ux4_uat/windows` `test_*.py` | 原型 **`8/8 OK`**；`windows` **`18/18 OK`** |

**本機限制與邊界**：本機 VM 未啟動產品伺服器、Playwright、Edge、模擬 CDP、Docker Compose 或完整 CI。三份 `df149b91` 原件尚未逐張目視驗收所有 PNG（僅雜湊驗證與斷言對照）。母卡 `UX4-UAT` 的 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`。

**本機限制與邊界**：本機 VM 未啟動產品伺服器、Playwright、Edge、模擬 CDP、Docker Compose 或完整 CI。三份 `df149b91` 原件尚未逐張目視驗收所有 PNG（僅雜湊驗證與斷言對照）。母卡 `UX4-UAT` 的 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`。

### 十、`3bf6e217` 行尾空白修正後同版原件核驗與 390 列正式對帳（歷史基準）

**原件綁定 `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`（Commit A'）。** 該提交僅移除 `tools/ux4-uat-operations-windows/operations.mjs:704` 行尾空白（修正 `a3d6a195` 之 `quick-checks` Run `52793479992` 中唯一失敗項 `whitespace exit=2`；其餘 33 個測試群組與 docs／contracts 檢查均通過）。本 Commit B' 為其直接子提交，只更新三份批次 README，並將上述範例 `OUT` 路徑改為相對路徑 `.artifacts/ux4-uat-dev-10-3bf6e217`。原件存於主庫未追蹤目錄 `.artifacts/ux4-uat-dev-10-3bf6e217/{dev7,dev8,dev9,proto}`，固定 `C=6d0f8743eeb086827dec7559f3f8f829a19edeec`、`M=7253c90065bbc2c5591360c4e25bb14255fe3efa`、PR `#120`。

#### 10.1 原件清單、`failure.txt` 與雙模式 `--verify`

| 批次 | Run／attempt | Artifact ID | ZIP 位元組／SHA-256 | 收據 SHA-256／`operations.json` SHA-256／`records_sha256` | 首個失敗步驟／`failure.txt` | 過／敗／未執行 | 嚴格 `--verify`／完整性 `--verify --allow-item-failures` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DEV-7 | `52810448418`／1 | `18264458820` | `5518012`／`cec1b66b274f75f0f70a1703a5ace59d31b8e11ab40f284ada858e60b2538919` | `c6c738d5bfc5e8a5954d29d2431b8fcffe9ca1e815b42f7e5dfe5e1ec3695b0a`／`6605919a1f46e2cea1210d740b11c99ef19c953b642d44c80c8ffb712a2aa919`／`33d2ad569baecf81737d5638b51de6aa56ba6ad81c7a6180b142411cfdb0b73c` | Step 11 `Collect UC operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；4 項凍結 `M` 產品失敗） | 29／4／2（`77` PNG、`58` unique） | 退出 `1`／退出 `0` |
| DEV-8 | `52810448403`／1 | `18266150996` | `5131721`／`893ec603482360a56e2fb9dab6bacce56ae56845fb2743de3fd56df092241e3b` | `2554940c477f2ea3d264ff101bc24e01ce49fe4677f2b253380c22eef13d689d`／`48f11cc1ec839d9d69c840fc89da192e4ac9149bb8d7fb4284a87c224477b069`／`d2d46a0ab1118f8285805dfc2dc323a70c21e9b0db2139555f52d376d2415eb1` | Step 11 `Collect UC-08..UC-14 operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；1 項凍結 `M` 產品失敗） | 32／1／2（`81` PNG、`72` unique） | 退出 `1`／退出 `0` |
| DEV-9 | `52810448401`／1 | `18264823277` | `21876337`／`d538bdae0d25563067aa30335de4a993cf497d852a22b14a4b7377a9931dd4b4` | `68c1762b4a7cd38ba44f035f1198be94e5d0d5f5d0f6471314cc10896a04a560`／`1bb9ff123ce5ebac6752ad94eb0e9c37fc60c3c9fc9029acf114df40213146f2`／`04a9bc9b79ef81c6abc3d6333a258b3adf99201b4b055c4da1942a702c648074` | Step 11 `Collect remaining operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；1 項凍結 `M` 產品失敗） | 70／1／18（`303` PNG、`248` unique） | 退出 `1`／退出 `0` |
| 原型 | `52384395403`／1 | `18088075720` | `6459`／`3f8386da4e28d9e8dea0fa0b75d8ec1e035d5d20c9b5ae11fff80f3868405101` | `9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d`（`runner_sha=45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`） | 無（`success`） | 0／0／231 | `not_run` 全數保留 |

三份 `3bf6e217` ZIP 雜湊均已與 GitHub Artifacts API digest 比對通過，`runner_sha` 全為 `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`，`product_sha` 全為 `7253c90065bbc2c5591360c4e25bb14255fe3efa`，`tool_sha` 全為 `6d0f8743eeb086827dec7559f3f8f829a19edeec`，`windows=10.0.26100`、`edge=159.0.4402.55`。DEV-9 `run_id=14ec1d0f-f2af-46ee-ab6f-5b0d1c9c15f8`，`786/786` 筆 `http_responses` 帶 `role`。

#### 10.2 390 列對帳結果

執行 `--reconcile-matrix --require-complete-390` 退出 `0`：`total=390`、`passed=131`、`failed=6`、`not_run=253`（非原型 `22` ＋ 原型 `231`）、`missing=0`、0 重複。保留全部 6 項凍結 `M` 產品失敗（`UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered`、`UC-08.recovered`、`F13`）。`operational_acceptance_eligible=false`、`visual_review_required=true`、`acceptance=pending`。報表輸出於主庫 `.artifacts/ux4-uat-dev-10-3bf6e217/reconcile-390-3bf6e217.{json,md}`。

#### 10.3 21 筆合成事件與資料前置逐案實測（`3bf6e217`，12 通過 / 9 未執行 / 0 失敗）

| 原始 ID | 批次 | 結果 | 原件 ID（取自 `3bf6e217` `operations.json`） | 步驟／HTTP |
| --- | --- | --- | --- | --- |
| `UC-01.recovered` | DEV-7 | 通過 | 客戶 `040556b1-e012-45e4-9817-94da6c563815`；收件 `e2e4a6bb-70e0-4af9-85e2-70480becbe7c`；重送事件 `8d8f27a3-617e-41d5-b2fb-fe62491bde4f`；`event_version=2` | 5／4 |
| `UC-02.recovered` | DEV-7 | 通過 | v4 `78983537-0bc5-4a06-8546-4645f7d1c8bc`；v1 `fe0cdbd7-e62b-4226-9787-fdab0e90b2fc`；v2 `9fad484a-111a-4e86-9537-2fbdd463c783`；v3 `a4d56a36-714c-444f-81f8-dad20915d5e3`；系譜 `pantheon-model-portfolio-dev10` | 8／19 |
| `UC-04.exception` | DEV-7 | 通過 | 申請 `95b09d85-073a-401c-a408-bdb3bfc29b03`（v6，評估 v2）；契約 `d220ea2d-ddfb-4877-a88d-c71c428e7700`；`legendflow_state=unknown`、`receipt_ref=null` | 2／2 |
| `X8` | DEV-9 | 未執行 | 待查退款 `e4689a94-4a14-4be7-b49b-db6d39b50c03`；已確認退款 `1e455218-74b1-4ea8-bc69-6fada0d39d5f`；分錄 `3fc84529-4d35-40b5-98bb-691554c11d50`；回執 `df6ab6d1-ed33-5552-829d-34270057fadd`；重放事件 `d7389468-3283-439a-adbf-9f1d5e6f2f4e`／隔離 `2b6e4474-15ca-4dfb-856f-6d0273a4515f` | 3／10 |
| `UC-03.exception` | DEV-7 | 未執行 | 客戶 `4f7f7ffb-46d2-4603-9458-c1879d1dc675`（評估 `dea5410d-549b-42ee-9f7e-ae26dde1d59b`，當前 v11／歷史 v9）；無匹配客戶 `9175dcad-a0b4-4024-b4f8-739d88ee8cb5`（申請 `0f32f4e5-78d0-4845-8758-b3815152dd61`、評估 `9d483590-06a9-4fbf-b8ea-6f5485a04c0b`） | 6／8 |
| `X3` | DEV-9 | 通過 | 客戶 `96e08a31-cabb-4631-aad9-e173632a5c7d`；評估 `e5d5ee1c-01ac-42f8-b6a0-b4c3dbce8ac8`（`not_suitable`、`no_match`、`suitability_denied`、v2） | 1／3 |
| `UC-07.return` | DEV-7 | 通過 | 報告版 `9b1447a3-d7c2-4ccb-ae9e-f1e097edbf24`（v2，物件版 6）；簽章請求 `4bda6441-615e-45c0-8f16-b1ae886b1200`；回執 `81e0d18c-cfae-4453-aa76-baf255993ac7`；事件 `4fc3d725-2410-4fee-ba02-a451d947858c` | 1／2 |
| `F05` | DEV-9 | 未執行 | 覆核案 `a170d5ea-8ed9-5e7e-9251-2dab021f2b72`；上傳版 `2d60781d-986d-4b59-87e6-8d2723620737`；已簽模型版 `b735aaa0-12ae-462a-b0f5-fec31c8e0b61`／簽章 `454f9908-767a-4033-b70e-91a3208dbc2c` | 4／21 |
| `UC-12.normal` | DEV-8 | 通過 | `S01` `v1`、`cohorts_count=2`、`mature_cohorts_count=1`、`sample=2`、`denominator=2`、`observation_window_days=7`、`comparisons_count=0` | 2／5 |
| `F07` | DEV-9 | 通過 | `sales_s01` 6 筆（首筆 `9329f1b4-8ba2-4ff0-a251-5d7bef60aec8`）；`v1`、`online@offer-2026.11`、`2026-11`、`3／3` | 2／5 |
| `flow-sales` | DEV-9 | 未執行 | 商機 `74a8e310-8c82-4b19-adae-6ea4eda34d41`；申請 `520ebc94-7a19-4dcb-b870-96ff980b5dff`；`sales_s01` 6 筆；升級／續約／貢獻均 `null` | 10／21 |
| `X10` | DEV-9 | 未執行 | `sales_s01` 6 筆；`baseline_revision=1`、`draft_revision=1`、`simulated_revision=2`、`v1`→`v2`；`v2_mature_denominator=null` | 7／16 |
| `F06` | DEV-9 | 未執行 | `S01` `v1`、`worklist_total=7`、`unassigned_worklist_count=6`、`sample_assigned_opportunity_id=74a8e310-8c82-4b19-adae-6ea4eda34d41`、`claimable_opportunity_id=null` | 1／2 |
| `F11` | DEV-9 | 未執行 | 原發布 `20b1a510-0142-4cbb-9a2e-53abfb48199d`（`corrected`）；更正發布 `489a65e3-fa70-407e-8943-725240a62ef8`；另一撤回發布 `6e84fbb2-e755-485c-bedd-85961700733b`（`withdrawn`）；交付 `2ae415d8-…`／`6bfe8a77-…`／`bda75b7c-…` | 4／5 |
| `X1` | DEV-9 | 未執行 | 決策 `d5a2b014-6a23-4ded-a8c5-807b2934513f`；發布 `7818573a-d51c-41db-a289-f2d0d1d30a10`；唯一交付 `f8cbcd8b-a026-47e1-81b5-71f8e7160359`；客戶 `dc8d8124-1646-47bc-8f12-a28f3e9e3393`；回執 `7caa435b-74f6-4b4d-b481-01eb110e57d0` | 1／3 |
| `X7` | DEV-9 | 未執行 | 模型發布 `7818573a-d51c-41db-a289-f2d0d1d30a10`；交付 `f8cbcd8b-a026-47e1-81b5-71f8e7160359`；報告版 `b735aaa0-12ae-462a-b0f5-fec31c8e0b61`；`member_b_delivery=null` | 0／1 |
| `UC-19.exception` | DEV-9 | 通過 | 報告版 `ce2848ea-8bbb-49ef-af02-5dca2dbe8fcc`（v2）；變更 `6ea5173b-6313-4d79-b747-90b5314bb898`（v1）；人員 `0fac437b-eb5f-59aa-9d16-a77b3dc73c55`（v122）；`PEOPLE_INSTRUMENT_CONFLICT` | 3／8 |
| `UC-19.return` | DEV-9 | 通過 | 報告版 `ce2848ea-8bbb-49ef-af02-5dca2dbe8fcc`（v2→v3→v4）；原承辦 `0fac437b-…`；改派 `fe381f94-93d8-5440-b9bb-f65bad9433f3`；迴避 `a286d37f-…`／改派 `6e1d948b-…` | 2／13 |
| `F19` | DEV-9 | 通過 | 人員 `0fac437b-…`（v123）；變更 `6ea5173b-…`（v2）；資格變更 `5ce42c6e-d207-4940-a20b-ed71db7c5660`；起日 `2026-12-30T18:14:32.718654Z`；迄日 `2027-01-29T18:14:32.718654Z` | 3／6 |
| `flow-control` | DEV-9 | 通過 | 原付款 `e877d27e-ad8f-4e40-b308-104711084fec`；退款 `1e455218-…`（v7）；分錄 `3fc84529-…`；兩筆沖回 `-15 TWD`（`bf889a16-1a13-4d4f-8e1a-c2e4c02a73a8`）與 `-35 TWD`（`e2100141-b0db-4bff-98a0-385c7a322316`）；AML `a1fb03c3-b6fb-4652-be12-731ab199cc50`；稽核計畫 `8a90f45d-816b-5550-a5af-7ebee9ef5914`（v11）；封包 `53620154…ddcc75` | 7／21 |
| `X9` | DEV-9 | 通過 | AML 案 `a1fb03c3-b6fb-4652-be12-731ab199cc50`（v6）；原付款 `e877d27e-ad8f-4e40-b308-104711084fec`；第二租戶 `5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012` | 3／7 |

13 筆產品缺口移交與 21 案未執行前置條件維持與第二、九節一致。本機驗證已於 `a3d6a195`（與 `3bf6e217` 僅差單一行尾空白）通過 DEV-7 `40/40`、DEV-8 `18/18`、DEV-9 `85/85`、`py_compile` exit `0`、`test_receipt.py` `49/49`（0 skipped）與原型 `8/8`，且 `3bf6e217` 已重跑 DEV-7 `40/40` 與三組真實原件雙模式 `--verify` 及四批 390 列對帳；母卡 `UX4-UAT` 的 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`。

### 十一、`f39033d3` PR `#749` 六組退修完整核驗與 390 列正式對帳（前版紀錄）

**原件綁定 `f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9`（Commit A，PR `#738`）。** 接續 `9557b0a765ec1da93678a232404746c38104f819` 與 PR `#749` 退修六項，一次完成 9 個核准程式碼／測試檔之來源關聯、認領動作、成熟群組 ID、必要 HTTP 讀回與 JS/Python 統一判決修正，並重新取得三組同版 Windows Edge 原件；工具執行器 SHA（`f39033d3`）與凍結產品 `M=7253c900`／工具基準 `C=6d0f8743` 分列。原件存於主庫未追蹤目錄 `.artifacts/ux4-uat-dev-10-f39033d3/{dev7,dev8,dev9,proto}`。本 Commit B 為其直接子提交，只更新三份批次 README（略過不算通過，實測結果以 Commit A 原件為準）。

#### 11.1 §0.7 六組退修對照與修前／修後實測證據

以 `A=3bf6e217` 原件副本在 `9557b0a7`（修前基線）與 `f39033d3` 新原件副本（修後）經正式入口 `--reconcile-matrix --require-complete-390 -> verify_bundle -> _validate_item` 及 JS `validateEvidenceBundle` 交叉檢驗（PNG 以 hardlink 保留、JSON 重算內外雜湊並同步 `summary`/`item_statuses`/`screen_state_coverage`）：

| 退修組 | 原始碼修改位置 | 修前基線（`9557b0a7` + `A=3bf6e217` 副本） | 修後實測（`f39033d3` 新原件副本） | 未驗項／限制 |
| --- | --- | --- | --- | --- |
| ① `X10` 與 `flow-sales` | `tools/ux4-uat-remaining-windows/{operations.mjs,run_operations.py}`：`visitOn`/`ctx.visit` 回傳 `goto`/`reload`；`X10` 驗 `x10_data_dual_mature_denominators`、`v1/v2_mature_opportunity_ids`、`x10_funnel_v1` 雙標題與 `select` detail；`flow-sales` 驗 `economics_state=="complete"`、禁用 `*_missing`、`recognized_revenue - total_cost == service_contribution`（±0.02）、`服務貢獻 <val>`、`funnel_screening_visible` 無矛盾及唯一 UUID `mature_opportunity_ids`（兼顧非分層 `renewal_rate`） | 升級 `X10` `rc=0`（`132/6/252`）、升級 `flow-sales` `rc=0`（`132/6/252`）、`X10` filter detail=`unrelated` `rc=0` | 未修改 `f39033d3` `rc=0`（`131/6/253`）；升級 `X10` `rc=1`（`must not carry x10_v2_cohort_count=0`）、升級 `flow-sales` `rc=1`（`cannot retain sales_upgrade_denominator_missing`）、filter detail=`unrelated` `rc=1`（`missing required UI step select '篩選規則版本' on '1'`） | 缺 `v2` 成熟樣本與完整收入貢獻資料（屬 `UX5-KPI`／資料前置） |
| ② `X1`、`X7`、`F05` | `tools/ux4-uat-remaining-windows/{operations.mjs,run_operations.py}`：`_validate_handoffs` 跨 `not_run` 綁定 `flow-model` 至 `F05`/`X7`/`X1`；阻擋 `X1` 借用 `F11`/`X3` ID；`X1` 驗 `發布 {pub_id}`、所有 `共 N 筆` 等於 `len(recipients)`、列前綴與 `x1_recipient_{n}_state` 雙 ID；`X7` 同列綁定 `{pub_id} 交付 {deliv_id}`；`F05` 驗 `signature_id` 相異 UUID 與 `f05_signed_report` 綁定 | 升級 `X1` 借用 `F11`/`X3` `rc=0`（`132/6/252`）、`X1` 替換 `F11` 回執／事件 `rc=0`、`X7` 置換 `model_publication` `rc=0`、`F05` `signature_id=review_case_id` `rc=0` | 升級 `X1` `rc=1`（`row totals [1, 1] do not match recipient count 2`）、替換 `F11` `rc=1`（`recipient 1 is not backed by its own screen readback`）、`X7` 置換 `rc=1`（`x7_delivery_visible must bind ...`）、`F05` `rc=1`（`must be a distinct signature UUID`） | 同版雙戶與撤權操作入口屬 `UX5-DELIVERY`；草稿模擬簽章回執未掛載 |
| ③ `F06` | `tools/ux4-uat-remaining-windows/{operations.mjs,run_operations.py}`：`not_run` 精確核對 `select S01 規則版本 {active_rule}`；`passed` 強制 3 個相異 UUID、`active_rule`/`claimable_opportunity_id`、禁用 handoff/assigned-sample 欄位、`F06_visible` 含 `" 未指派 "`、`F06_before=="未指派"`、`F06_consent`、`F06_claimed`、有序讀寫 HTTP，並阻擋借用 `flow-sales`/`F11` ID | 升級 `F06` 重用已指派樣本 `rc=0`（`132/6/252`）、`not_run` detail=`99` `rc=0`、四案合併升級 `rc=0`（`135/6/249`） | 升級 `F06` `rc=1`（`must not carry handoff/assigned-sample fields`）、`not_run` detail=`99` `rc=1`（`handoff ui_interactions must select active_rule 1`）、四案合併升級 `rc=1` | `generate_source` 永遠指派 `owner_id`，無未指派 S01 可認領商機 |
| ④ `F07` 與 `UC-12.normal` | `tools/ux4-uat-operations-uc08-14/operations.mjs`、`tools/ux4-uat-operations-windows/{operations.mjs,run_operations.py}`、`tools/ux4-uat-remaining-windows/{operations.mjs,run_operations.py}`：對齊 M `crm/ux_sources.py:307-374`，強制 `sample == denominator > 0`、`assigned == sample + immature`、`minimum_sample >= 1`、唯一 UUID `opportunity_ids`、`F07_window`、`F07_before_after_match` 與 DOM 區塊切片、`UC-12.normal` 雙側 `expected`/`actual` 驗證 | `F07` `2026-12 6/6` `rc=0`、`F07` `sales_s01` 6 重複 ID `rc=0`、`UC-12.normal` `expected.denominator=0` `rc=0`、`2/20` `rc=0` | `F07` `6/6` `rc=1`（`mature_opportunity_ids must contain 6 unique UUIDs`）、重複 ID `rc=1`（`must contain unique UUIDs`）、`UC-12.normal` `expected.denominator=0` `rc=1`（JS=1）、`2/20` `rc=1`（JS=1） | 無 |
| ⑤ 必要 HTTP 讀回刪除 | `tools/ux4-uat-remaining-windows/run_operations.py`：`ITEM_CONTRACTS` 與 `_validate_item` 補齊 `UC-19.return`、`F19`、`X8`、`X9`、`F05`、`flow-sales`、`X10`、`flow-control` 逐案角色＋有序 HTTP 讀回與 HTTP/data 斷言 | 八案刪除關鍵讀回請求均曾 `rc=0` | 八案全數 `rc=1`：`UC-19.return`（`expected 5 passing GET /api/v1/people/work-items HTTP assertions, got 0`）、`F19`、`X8`、`X9`、`F05`、`flow-sales`、`X10`、`flow-control` 均精確報錯拒絕 | 無 |
| ⑥ D7/D8 與 `UC-03.exception` | `tools/ux4-uat-operations-windows/{operations.mjs,run_operations.py}`：全 70 項 `manual_matrix.json` metadata 綁定；`UC-07.return` 雙控制項綁定並拒借 `UC-07.exception`；`UC-01.recovered`/`UC-04.exception`/`UC-07.return` UUID 兩兩相異；`UC-02` 強制動作順序與 `evidence_ref`；控制項完整斷言（移除 `checks: null`）；統一 `UC-03.exception` JS/Python 角色、截圖（含 extra）、metrics 200 與 `historical_no_match_reason_label` | 全部 12 類反例 Python `rc=0`（且 `UC-03.exception` 缺 `reason_label` 出現 JS 拒收但 Python 放行之不一致） | 全部 12 類反例 **Python `rc=1` 且 JS 全部 `>=1` 錯誤**（含 `UC-07.return` 借用 `UC-07.exception`、`UC-07.entry not_run`、`replay_event_id=missing/reg_id`、`contract=app`、3 ID=rv、缺 `evidence_ref`、3 POST pause、4 控制項 `unrelated=true`、metadata 錯配、`UC-03.exception` 空角色/截圖/500/缺 `reason_label`） | 無 |

#### 11.2 `f39033d3` 原件清單、`failure.txt` 與雙模式 `--verify`

| 批次 | Run／attempt | Artifact ID | ZIP 位元組／SHA-256 | 收據 SHA-256／`operations.json` SHA-256／`records_sha256` | 首個失敗步驟／`failure.txt` | 過／敗／未執行 | 嚴格 `--verify`／完整性 `--verify --allow-item-failures`／錯版 `--runner-sha` |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DEV-7 | `52833891109`／1 | `18275398413` | `5531996`／`b36f7ffbb385a613947798271eece78fa482729bcce34a9d708cdf8a977485f2` | `0fd6a8392075d768536e8c42eee74e653a0bd892d357fcd24ccdfac66552d9dd`／`2f3d0b18ded5ee54e5fc9dfd936b506548987e2b4101eb823a7a997e3f05547e`／`950f6d18187045836082136ce635caa9d0fd4b8518c31cbdae2b253d6b7578cc` | Step 11 `Collect UC operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；4 項凍結 `M` 產品失敗） | 29／4／2（`77` PNG、`58` unique） | 退出 `1`／退出 `0`／退出 `1` |
| DEV-8 | `52833891099`／1 | `18275521400` | `5127511`／`68703511dec915b4a1c0c893e8f8efcf070ee9687e328bd7965ad48bdc5a4b8e` | `5b2ce485242ecaba4a3cb891eedcfee44472a05bb8a66d8ffd4cac2ccea8c15e`／`43714f2c1a22cbf9c83e6bab4d34cb5f06a0b2ea70cde36e920a50f19e4165da`／`a1740b2b046d3412dd18eea36b179bd9b6cfd1be331363819b3d403cca3e0744` | Step 11 `Collect UC-08..UC-14 operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；1 項凍結 `M` 產品失敗） | 32／1／2（`81` PNG、`72` unique） | 退出 `1`／退出 `0`／退出 `1` |
| DEV-9 | `52833891141`／1 | `18274667472` | `21851312`／`4e185c9241afded693e22cbf031c1bebcba65c65888c5315e641ebd62f5a7e42` | `c19cf1fd063f35231fac17dd4500c9c89397b13da0b121888bda4aac23463f7d`／`962f17c76d4d511b1cbb6da48406c8761c53591fb8c5e50782392ea3f7549a1a`／`d954f141cc709a75b6bf4add0d357d2138f3284030710167fbd563f6ad4f23b7` | Step 11 `Collect remaining operations evidence in headed Edge`（`job: failure`, `collect: failure`, `verify: success`；1 項凍結 `M` 產品失敗） | 70／1／18（`303` PNG、`248` unique） | 退出 `1`／退出 `0`／退出 `1` |
| 原型 | `52384395403`／1 | `18088075720` | `6459`／`3f8386da4e28d9e8dea0fa0b75d8ec1e035d5d20c9b5ae11fff80f3868405101` | `9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d`（`runner_sha=45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`） | 無（`success`） | 0／0／231 | `not_run` 全數保留 |

`runner_sha` 三批皆為 `f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9`，`product_sha=7253c90065bbc2c5591360c4e25bb14255fe3efa`，`tool_sha=6d0f8743eeb086827dec7559f3f8f829a19edeec`，`windows=10.0.26100`、`edge=159.0.4402.55`。DEV-9 `run_id=691cb157-ccf1-400e-a1f7-efc1e1488fa6`，執行視窗 `2026-12-30T20:31:01.366007+00:00` → `2026-12-30T20:34:01.974314+00:00`，`786/786` 筆 HTTP 帶 `role`。

#### 11.3 390 列對帳結果

執行 `--reconcile-matrix --require-complete-390` 退出 `0`：`total=390`、`passed=131`、`failed=6`、`not_run=253`（非原型 `22` ＋ 原型 `231`）、`missing=0`、0 重複。保留全部 6 項凍結 `M` 產品失敗（`UC-01.return`、`UC-02.return`、`UC-06.entry`、`UC-06.recovered`、`UC-08.recovered`、`F13`）。`operational_acceptance_eligible=false`、`visual_review_required=true`、`acceptance=pending`。報表輸出於主庫 `.artifacts/ux4-uat-dev-10-f39033d3/reconcile-390.{json,md}`。

#### 11.4 21 筆合成事件與資料前置逐案實測（`f39033d3`，12 通過 / 9 未執行 / 0 失敗）

| 原始 ID | 批次 | 結果 | 原件 ID（取自 `f39033d3` `operations.json`） | 步驟／HTTP |
| --- | --- | --- | --- | --- |
| `UC-01.recovered` | DEV-7 | 通過 | 客戶 `2da2c804-5573-48fa-9391-fe4ded462f81`；收件 `2c57410f-f035-403f-a98b-665c8b7294c7`；重送事件 `d2cb8482-6b84-4eb9-a343-b3590dc81c25`；`event_version=2` | 5／4 |
| `UC-02.recovered` | DEV-7 | 通過 | v4 `54536eb1-2ea1-4b42-adb9-d1549c556ebb`；v1 `a4de079c-7d72-44d6-963c-c254fd1c9b92`；v2 `264e9cfc-f50d-4679-9669-b894be03079e`；v3 `52c6228c-de8f-4f91-9f50-1a69ce520493`；系譜 `pantheon-model-portfolio-dev10` | 8／19 |
| `UC-04.exception` | DEV-7 | 通過 | 申請 `f59bf36b-9c10-4c6c-8b69-d63066822769`（v6，評估 v2）；契約 `e889ee31-c60e-4b68-b07c-14a615959e3b`；`legendflow_state=unknown`、`receipt_ref=null` | 2／2 |
| `X8` | DEV-9 | 未執行 | 待查退款 `0f6acee3-37ae-4d3c-91e9-227c4958ff10`；已確認退款 `35690fb5-0553-4ac8-b399-3b4bf9b1d182`；分錄 `39d4d59c-697f-45a6-a568-257c57d10cad`；回執 `02a025f7-f0b5-5c22-bcc4-b6fbf44fdaf9`；重放事件 `67b9a14e-1aba-40a0-be2a-4d40c03907f4`／隔離 `05c8ba6c-59ea-4e81-9076-d7d995acfc4f` | 3／10 |
| `UC-03.exception` | DEV-7 | 未執行 | 客戶 `47ae9ac4-7dc1-4eff-9102-e5445bc34c19`（評估 `5bc67eb4-72b0-47e6-913d-ec50193dd958`，當前 v11／歷史 v9）；無匹配客戶 `700b2c34-7dc6-4bd1-b664-c59c6d0c4785`（申請 `8f4512ae-362f-40f6-8db1-e1a20f3d4554`、評估 `03c87ef0-9b34-4df3-ba29-ec91bde58445`） | 6／8 |
| `X3` | DEV-9 | 通過 | 客戶 `23fbf7ee-5659-4b26-adea-7ebfc3089674`；評估 `cd7ef6c8-f513-42b3-969a-4e7e455896dd`（`not_suitable`、`no_match`、`suitability_denied`、v2） | 1／3 |
| `UC-07.return` | DEV-7 | 通過 | 報告版 `108151dc-304b-4b22-96cd-8cb96266009f`（v2，物件版 6）；簽章請求 `e1c86a17-9e81-4bfd-80f1-39e763604471`；對照版 `d3896387-72f3-42fe-8faf-5b4993ad876c`／簽章 `e3366a61-6132-4b20-8cd7-e568e0dc6256`；回執 `06caecdb-f880-4c0e-8a2f-7d4b1d026857`；事件 `dc795b1c-e1c8-46f4-88a8-42a431bba7ad` | 1／2 |
| `F05` | DEV-9 | 未執行 | 覆核案 `67703f3f-823b-5a6b-b8ff-6e78ca377c5d`；上傳版 `0d7d49bc-d030-4992-a9cb-5875cddd5096`；已簽模型版 `bc7f62eb-7388-463a-8cb8-0e19e4a56056`／簽章 `df480449-2aa8-4242-9ea7-97ce9255fa8a` | 4／21 |
| `UC-12.normal` | DEV-8 | 通過 | `S01` `v1`、`cohorts_count=2`、`mature_cohorts_count=1`、`sample=2`、`denominator=2`、`assigned=2`、`immature=0`、`minimum_sample=3`、`opportunity_ids` 2 筆相異 UUID（`0beb1971-…`、`3be5b6bc-…`）、`observation_window_days=7` | 2／5 |
| `F07` | DEV-9 | 通過 | `sales_s01` 6 筆相異 UUID（首筆 `57d8eac5-…`）；`v1`、`online@offer-2026.11`、`2026-11`、`初次接觸／合成來源批次・7 天觀察期`、`3／3`、`assigned=3`、`immature=0`、`mature_opportunity_ids` 3 筆相異 UUID（`20447de6-…`、`5766b7b1-…`、`d269d051-…`） | 2／5 |
| `flow-sales` | DEV-9 | 未執行 | 商機 `b8bb1156-3aa8-4fe1-9ee6-76e5e8d8cbd5`；申請 `81d171c0-02c6-444b-8f9e-f24729495aed`；`sales_s01` 6 筆；`mature_opportunity_ids` 3 筆；升級／續約／收入／成本／貢獻均 `null` | 10／21 |
| `X10` | DEV-9 | 未執行 | `sales_s01` 6 筆；`baseline_revision=1`、`draft_revision=1`、`simulated_revision=2`、`v1`→`v2`；`v1_mature_opportunity_ids` 3 筆；`v2_mature_denominator=null`、`v2_mature_opportunity_ids=null` | 7／16 |
| `F06` | DEV-9 | 未執行 | `S01` `v1`、`worklist_total=7`、`unassigned_worklist_count=6`、`s01_consented_decisions_count=5`、`sample_assigned_opportunity_id=b8bb1156-3aa8-4fe1-9ee6-76e5e8d8cbd5`、`claimable_opportunity_id=null` | 1／2 |
| `F11` | DEV-9 | 未執行 | 原發布 `4ef57f7a-e054-4eaf-97c2-feb6ba7a737f`（`corrected`）；更正發布 `b97d3acc-b7ca-478d-893b-06b5d5422f3d`；另一撤回發布 `f8327fc3-e2a6-4856-858c-ac7c3d187312`（`withdrawn`）；交付 `f623eae9-…`／`84e016cd-…`／`6e9e80b0-…` | 4／5 |
| `X1` | DEV-9 | 未執行 | 決策 `8261f001-04e9-4991-9328-46bc666128d5`；發布 `51b5980e-4cab-40c9-8849-4449d6dbcbee`；唯一交付 `cb42a308-f527-46d5-b276-a1ecf60dbc8e`；客戶 `3b95ceb5-8c1b-47e5-9126-4db2f1ce997d`；回執 `0b0594dc-28ea-4b53-afeb-660da86075b0`；事件 `ebfd38bc-eaa7-42f3-bd2c-bb038f460415` | 1／3 |
| `X7` | DEV-9 | 未執行 | 模型發布 `51b5980e-4cab-40c9-8849-4449d6dbcbee`；交付 `cb42a308-f527-46d5-b276-a1ecf60dbc8e`；報告版 `bc7f62eb-7388-463a-8cb8-0e19e4a56056`；`member_b_delivery=null` | 0／1 |
| `UC-19.exception` | DEV-9 | 通過 | 報告版 `56f8c327-d9f4-4fef-9736-a71381957f95`（v2）；變更 `ea022333-2fab-4ac5-a49f-45d40eaee4db`（v1）；人員 `0fac437b-eb5f-59aa-9d16-a77b3dc73c55`（v122）；`PEOPLE_INSTRUMENT_CONFLICT` | 3／8 |
| `UC-19.return` | DEV-9 | 通過 | 報告版 `56f8c327-d9f4-4fef-9736-a71381957f95`（v2→v3→v4）；原承辦 `0fac437b-…`；改派 `fe381f94-93d8-5440-b9bb-f65bad9433f3`；迴避 `a87a1353-…`／改派 `784a1622-…` | 2／13 |
| `F19` | DEV-9 | 通過 | 人員 `0fac437b-…`（v123）；變更 `ea022333-…`（v2）；資格變更 `98faa20b-c5d0-4a07-aef1-4146de206e61`；起日 `2026-12-30T20:31:28.671388Z`；迄日 `2027-01-29T20:31:28.671388Z` | 3／6 |
| `flow-control` | DEV-9 | 通過 | 原付款 `57562361-0f7b-4c2e-88db-c4f37e7a96ae`；退款 `35690fb5-…`（v7）；分錄 `39d4d59c-…`；兩筆沖回 `-15 TWD`（`cd398f96-bad8-42e7-ac64-7fc45752fdd5`）與 `-35 TWD`（`fba9d6c0-0a24-4357-bba4-c4e57e4fc1b4`）；AML `20b256c7-ea23-4654-9b83-647813e579c6`；稽核計畫 `881205d8-1477-5e03-b2a7-696c5b7a5cdc`（v11）；封包 `b9eed9ef…ded8bf4` | 7／21 |
| `X9` | DEV-9 | 通過 | AML 案 `20b256c7-ea23-4654-9b83-647813e579c6`（v6）；原付款 `57562361-0f7b-4c2e-88db-c4f37e7a96ae`；第二租戶 `5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012` | 3／7 |

#### 11.5 13 筆產品缺口歸屬與本機限制

經核對 `git diff --stat 5a0b7bcb..origin/dev`，13 筆產品缺口對應檔案（`crm/ux_sources.py`、`legendflow_delivery/`、`analytics/`、`catalog/`、`suitability_matching/`、`report_signature_publication/`、`finance_refund/`、`research_conversation/` 與對應 Admin 畫面）在 `origin/dev` 均無異動，移交歸屬維持與第二、九節一致（研究入口與恢復交 `UX5-RESEARCH`；交付合法讀回與恢復交 `UX5-DELIVERY`；九來源 KPI 接合交 `UX5-KPI`）。

離線驗證於 `f39033d3` 通過：DEV-7 Node `40/40`、DEV-8 Node `18/18`、DEV-9 Node `85/85`、DEV-9 Python `test_receipt.py` `50/50`（2 skipped；新增 `test_pr749_six_groups_reconcile_matrix_end_to_end`）、原型 `test_receipt.py` `8/8`、`node --check`/`py_compile`/`git diff --check` 全數退出 `0`，並對 `f39033d3` 新原件副本完成 `36/36` 項（2 項未修改對照 `rc=0` ＋ 34 項六組負例 `rc=1`／D7·D8 JS 全數 `>=1` 錯誤）驗證。本機 VM 未啟動產品伺服器、Playwright、Edge 或 Docker Compose；Commit B 的 Windows workflow 僅為 README-only 略過檢查（不算通過）；母卡 `UX4-UAT` 的 `operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`。

### 十二、`423bc564` 三份原件的核對、collect 失敗原因與「只改狀態即通過」修正

**結論：`423bc564ed73c17332f15821d0704bd302ac6d4e` 三份原件完整，390 列對帳為 131 過、6 敗、253 未執行。核對時另外查出該版 DEV-7／DEV-8 驗證器的漏洞，已在 `43be5b98`、`218326aa` 修正，所以要再收一次同版原件。** `423bc564` 的原件只能用 `423bc564` 的工具核驗。修正後的工具多收一個回應欄位，會以 `X3: matching version` 拒收舊原件，這是預期結果。

原件、`metadata.json`、對帳報表、反例腳本與紀錄都在主庫未追蹤目錄 `.artifacts/ux4-uat-dev-10-423bc564/`（解壓檔在 `unpacked/`，修後紀錄在 `after-fix/`）。

#### 12.1 原件清單與雙模式 `--verify`

三份 ZIP 的 SHA-256 與派工單相同。`runner_sha` 皆為 `423bc564…`，`product_sha=7253c900…`、`tool_sha=6d0f8743…`、Windows `10.0.26100`、Edge `159.0.4402.55`、`stage=closed`。

| 批次 | Run／attempt | Artifact | ZIP 位元組／SHA-256 | 收據／`operations.json`／`records` SHA-256 | 過／敗／未執行（PNG／相異） | 嚴格／`--allow-item-failures`／錯版 `--runner-sha` 退出碼 |
| --- | --- | --- | --- | --- | --- | --- |
| DEV-7 | `52864996249`／1 | `18287818136` | `5547579`／`9d23b2d1d524483fe6c9c84d10aa94faf3e90289b57caa1f0bca080c45c50129` | `d6f8b543c1b7dd12bf13576cf1c1b1ae8e4b60e9df59e3391deb15966faaccfa`／`46b3435fde7721a1767f57a14b0e93b67fc116681aa671fcf71c66eb9b8b1de9`／`8e4426fca2059673906b3d1eee17564016f945808eaa20dc2ec20c3b0232fb40` | 29／4／2（77／58） | `1`／`0`／`1` |
| DEV-8 | `52864996214`／1 | `18287378337` | `5119794`／`46ab7b0c7908a43fc95fe4f1b37daa71bd1f6954f46695a5a0d5caf5560a2f0a` | `c713ff7e137aa4e2de0683ddc3c5b7d345e643f833b8d54e922c0fa66cb10e0d`／`020ff989550ff554afc04c9fc32806de29bd7d73dcaeea66f63cc65734693b1a`／`28da367bd6ecf0d0f801b8068b6df4524b54fccda00352724f91c1ebce0fc721` | 32／1／2（81／72） | `1`／`0`／`1` |
| DEV-9 | `52864996202`／1 | `18288742133` | `21859493`／`809cba9d88a45a50b349977b2bb7e2f160adfd98eaeed408b9facd9fcccef654` | `3b6ee0ff1fc113f1e05dbc0fa3ae8334716f89c3697dbf11e5d44163ed493570`／`53d9c4c11c9f3e6294912dc962e827a7102f12e8ab537ecdd04937fe0adf5a99`／`6a11b9bd1ec1f00deae95971a0907f3c826b39067f670159c270f32140c63632` | 70／1／18（303／248） | `1`／`0`／`1` |
| 原型 | `52384395403`／1 | `18088075720` | `6459`／`3f8386da4e28d9e8dea0fa0b75d8ec1e035d5d20c9b5ae11fff80f3868405101` | 收據 `9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d` | 0／0／231 | 沿用 `45050e6e` |

#### 12.2 collect 第 11 步的失敗原因

三批的收證器都跑完全部案例，建置、夾具與啟動步驟退出 `0`，`failure.txt` 沒有逾時或例外。`browser=1` 只因下列 6 案的產品斷言失敗，步驟依規以 `1` 結束。**6 案都是凍結 `M=7253c900` 的產品原因，沒有工具原因。** 原結果保留，斷言沒有放寬。

| 案 | 批次 | 產品卡 | 實際觀測 | 責任檔 |
| --- | --- | --- | --- | --- |
| `UC-01.return` | DEV-7 | UX4-PROFILE | 畫面與送出前相同，無更正回執文字或 ID | `apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx` |
| `UC-02.return` | DEV-7 | UX4-CATALOG | 僅顯示「已退修」，無退修理由或 reviews 紀錄 | `apps/admin/src/features/catalog/CatalogWorkbench.tsx` |
| `UC-06.entry` | DEV-7 | M06-AGORA-REVIEW / UX4-RESEARCH | 佇列共 18 筆，其中 13 筆非本人受派（含 13 筆未指派） | `apps/api/src/modules/agora_review/service.py` |
| `UC-06.recovered` | DEV-7 | UX4-RESEARCH / M07 | HTTP 422（code=validation_failed；畫面顯示需求覆核 0 筆） | `apps/admin/src/screens/research.tsx & apps/api/src/modules/report_signature/service.py` |
| `UC-08.recovered` | DEV-8 | UX5-DELIVERY | HTTP 403: UI-17・M08 發布詳情 無權限 此發布不存在或不在你的授權範圍。 | `apps/api/src/modules/publication/service.py` |
| `F13` | DEV-9 | UX4-PROFILE | signals 摘要 17、明細 18；opportunities 摘要 2、明細 3；services 摘要 16、明細 17 | `apps/admin/src/features/customer_identity_application/Customer360.tsx` |

#### 12.3 390 列對帳與混版

`--reconcile-matrix --require-complete-390` 退出 `0`：`total=390`、`passed=131`、`failed=6`、`not_run=253`（非原型 22、原型 231）、`missing=0`、ID 無重複。`acceptance=pending`、`operational_acceptance_eligible=false`。

混版與缺件 17 案全部退出 `1`，對照組退出 `0`：以 `f39033d3` 原件替換任一批、任兩批或三批，指定錯誤的批次或原型 runner，缺任一批，重複一批，以及把舊批改標成 `423bc564` 並重算摘要。

#### 12.4 21 筆合成事件與資料前置逐案實測（12 通過、9 未執行、0 失敗）

ID 全部取自本輪 `operations.json`。

| 原始 ID | 批次 | 結果 | 原件 ID | 步驟／HTTP |
| --- | --- | --- | --- | --- |
| `UC-01.recovered` | DEV-7 | 通過 | 客戶 `a70d87f4-3f61-4713-a4a9-2089bf96baf2`；收件 `f34b03bf-9600-4e8f-a89b-56f04dcb086c`；重送事件 `da12e6e8-f164-52de-83d5-57b61f0c52b0`；`event_version` `2` | 5／4 |
| `UC-02.recovered` | DEV-7 | 通過 | v4 `25bf37f2-383b-4e1c-a718-e6b6cc13f6a7`；v3 `c77ce2c9-c06f-4b9d-bbbb-530cebe224d4`；v2 `76305760-6373-40cd-bb58-c77049a587cf`；v1 `54286897-0d33-4172-a360-3a0339dfa45e`；暫停後上架版 `null` | 8／19 |
| `UC-04.exception` | DEV-7 | 通過 | `application_id`=`7fb4470c-325f-4520-9091-1b1acf44bfcf`；`application_version`=`6`；`evaluation_version`=`2`；`contract_id`=`5f4a0c52-b157-4824-9d9a-77af39325f52` | 2／2 |
| `X8` | DEV-9 | 未執行（管理端沒有重放 PSP 回調的入口） | `before_version`=`3`；`pending_refund_id`=`cdfad896-eba5-4942-b31b-d633107533a0`；`lookup_key_sha256`=`fa283f05256317c1dab375bf33f21bed6af03ad8f88e0a6bda3dd59aab045a20`；`confirmed_refund_id`=`def38797-7597-481d-a4b8-1ed4edd76edb`；`journal_id`=`d9b38c5d-e741-451b-a05f-11578ace3a52`；`receipt_id`=`304d3927-6ed3-5f44-978f-91fc07189bcf`；`refund_version`=`7` | 3／10 |
| `UC-03.exception` | DEV-7 | 未執行（同一會員在 F10 全拒時不得申辦未驗） | `customer_id`=`48972e9f-ad15-4c1b-a5ce-cfb915af575d`；`assessment_ref`=`9d6427a1-8293-4dce-b8b3-3b13685ac0e9`；`current_evaluation_version`=`11`；`historical_no_match_evaluation_version`=`9`；`no_match_customer_id`=`c7cde499-2bee-4ee8-8d49-39af2d08e240`；`no_match_application_id`=`b5fa1ae2-3b2f-4b55-be76-9a0c15e6eeb5`；`no_match_assessment_ref`=`dd684a58-5528-43a1-9990-19d4b5095465` | 6／8 |
| `X3` | DEV-9 | 通過 | `customer_id`=`786ff37f-2cf7-4e73-8742-0f59abb65053`；`assessment_id`=`5511abd9-7cd4-46b2-8b49-df7ca125766b`；`assessment_state`=`not_suitable`；`matching_state`=`no_match`；`matching_reason`=`suitability_denied` | 1／3 |
| `UC-07.return` | DEV-7 | 通過 | `report_version_id`=`722df954-d1c9-4e50-be31-bd0641c28c01`；`signature_request_id`=`f845074f-4fb5-4472-ab02-52909384374f`；`callback_event_id`=`bdff49cf-ba6f-5bc3-8d4d-c0889294a0cd`；`callback_receipt_id`=`5339242e-c305-4081-8f59-701945f079ab` | 1／2 |
| `F05` | DEV-9 | 未執行（草稿沒有同版合資格簽署回執） | `review_case_id`=`716ed7ac-dae2-5315-8946-2376b577508f`；`uploaded_version_id`=`c3ae6758-3ed1-4440-ba6d-b345fa7c5062`；`draft_state`=`in_review`；`draft_signature_id`=`null`；`report_version_id`=`38ff9876-fc32-4fae-bcfd-e04621b33953`；`signature_id`=`9c4d6083-1c12-43d8-989a-32aa71622c4e` | 4／21 |
| `UC-12.normal` | DEV-8 | 通過 | `rule_version`=`v1`；`mature_sample`=`2`；`mature_denominator`=`2`；`mature_assigned`=`2`；`mature_immature`=`0`；`minimum_sample`=`3`；`observation_window_days`=`7`；`mature_opportunity_ids` 2 筆，首筆 `dd98588b-82d1-4f22-ab17-117e2efc1535` | 2／5 |
| `F07` | DEV-9 | 通過 | `sales_s01` 6 筆，首筆 `acef6f0c-0349-4487-876f-afbbd1857885`；`rule_version`=`v1`；`offer`=`online@offer-2026.11`；`month`=`2026-11`；`sample`=`3`；`denominator`=`3`；`assigned`=`3`；`immature`=`0`；`mature_opportunity_ids` 3 筆，首筆 `22fae664-b08f-4ae9-a85f-ce5ce06256d7` | 2／5 |
| `flow-sales` | DEV-9 | 未執行（缺升級、續約分母與完整服務貢獻） | `opportunity_id`=`bbf8f52d-5a45-4413-b637-a280dd687fa7`；`application_id`=`1361d1e2-8a94-4cdf-93a2-96999938bb8a`；`contract_id`=`b705a484-f529-48e6-aac3-a76505f77d46`；`upgrade_application_id`=`db4c23ef-d405-43de-9a6e-bf268c185113`；`upgrade_contract_id`=`5b992b3e-4a86-432f-865d-1b3a0e54dd38`；`mature_cohort_denominator`=`3`；`upgrade_denominator`=`null`；`renewal_denominator`=`null`；`recognized_revenue`=`138285.71`；`total_cost`=`null`；`service_contribution`=`null` | 10／25 |
| `X10` | DEV-9 | 未執行（缺 v2 成熟分母） | `baseline_revision`=`1`；`draft_revision`=`1`；`simulated_revision`=`2`；`v1_mature_denominator`=`3`；`v2_mature_denominator`=`null`；`v1_mature_opportunity_ids` 3 筆，首筆 `22fae664-b08f-4ae9-a85f-ce5ce06256d7` | 7／16 |
| `F06` | DEV-9 | 未執行（沒有可認領的未指派 S01 待辦） | `source`=`S01`；`rule_version`=`v1`；`worklist_total`=`7`；`unassigned_worklist_count`=`6`；`s01_consented_decisions_count`=`5`；`sample_assigned_opportunity_id`=`bbf8f52d-5a45-4413-b637-a280dd687fa7` | 1／2 |
| `F11` | DEV-9 | 未執行（同一筆發布的更正與撤回互斥） | `publication_id`=`62804759-47bd-4d52-8295-c6196f0b43d9`；`publication_state`=`corrected`；`correction_publication_id`=`dd5c6a66-4c00-4979-a96f-3833b875c108`；`withdrawn_publication_id`=`44f86418-64da-40b7-8bda-56e5b99273dd`；`model_delivery`=`9e6ec409-19d8-4b79-aee1-d365dd787f20`；`private_delivery`=`d14c582f-47a2-41af-895c-de856eb22703`；`unknown_delivery`=`78429863-c8f3-4e0f-a02c-f5b734ab260b` | 4／5 |
| `X1` | DEV-9 | 未執行（同版只有 1 位有效訂戶） | `decision_id`=`ae977886-494f-464f-9280-ab586f371439`；`publication_id`=`2441a048-f066-40b9-a453-754cc47f4d96`；`delivery_id`=`33664edf-0042-4e9a-8788-f057a4fda64c`；`recipient_count`=`1` | 1／3 |
| `X7` | DEV-9 | 未執行（管理端沒有發布後撤除單戶權益的入口） | `model_publication`=`2441a048-f066-40b9-a453-754cc47f4d96`；`model_delivery`=`33664edf-0042-4e9a-8788-f057a4fda64c`；`report_version_id`=`38ff9876-fc32-4fae-bcfd-e04621b33953`；`recipient_count`=`1` | 0／1 |
| `UC-19.exception` | DEV-9 | 通過 | `signing_block`=`PEOPLE_INSTRUMENT_CONFLICT`；`report_version_id`=`3c3b7cb4-5593-4260-9f1f-55eaf5c10500`；`work_version`=`2`；`work_title`=`DEV-10 利衝迴避待簽研究`；`period`=`2026-12`；`change_id`=`028561b1-d71f-47d6-a79e-c10a0e21557f`；`change_version`=`1`；`policy_version`=`ux4-people-synthetic-v1`；`people_version`=`122` | 3／8 |
| `UC-19.return` | DEV-9 | 通過 | `report_version_id`=`3c3b7cb4-5593-4260-9f1f-55eaf5c10500`；`original_assignee_id`=`0fac437b-eb5f-59aa-9d16-a77b3dc73c55`；`reassigned_staff_id`=`fe381f94-93d8-5440-b9bb-f65bad9433f3`；`recuse_evidence_id`=`69a475db-67f5-5b0f-bb92-bd8cd7c25072`；`assign_evidence_id`=`c1fc3e29-0689-589c-99fe-12621e9fb861`；`before_work_version`=`2`；`recuse_revision`=`3`；`work_version`=`4` | 2／13 |
| `F19` | DEV-9 | 通過 | `staff_id`=`0fac437b-eb5f-59aa-9d16-a77b3dc73c55`；`people_version`=`123`；`change_id`=`028561b1-d71f-47d6-a79e-c10a0e21557f`；`change_version`=`2`；`report_version_id`=`3c3b7cb4-5593-4260-9f1f-55eaf5c10500`；`reassigned_staff_id`=`fe381f94-93d8-5440-b9bb-f65bad9433f3`；`work_version`=`4`；`review_due_at`=`2027-01-29T23:51:36.829976Z`；`qualification_change_id`=`26d27f74-8ece-4187-a58d-94fed95b99d8` | 3／6 |
| `flow-control` | DEV-9 | 通過 | `payment_id`=`1b2be3a7-dd62-4017-ba02-0b91d97e6462`；`refund_id`=`def38797-7597-481d-a4b8-1ed4edd76edb`；`refund_version`=`7`；`journal_id`=`d9b38c5d-e741-451b-a05f-11578ace3a52`；`commission_entry_id`=`1d8460e9-8eed-45ca-acf8-979c7570aa6f`；`commission_run_id`=`11f74519-6c2e-4bde-8b48-91176015bf14`；`commission_recipient_id`=`87bcf625-4cd9-535a-857b-9c353f147651`；`reversal_currency`=`TWD`；`recognition_id`=`191dcb60-490f-446c-8100-f81a78bccf7b` | 7／21 |
| `X9` | DEV-9 | 通過 | `aml_case_id`=`f655abf6-d870-4723-a325-b4390a589d60`；`payment_id`=`1b2be3a7-dd62-4017-ba02-0b91d97e6462`；`case_version`=`6`；`cross_tenant_identity`=`tenant-2-aml-officer`；`cross_tenant_id`=`5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012` | 3／7 |

13 筆產品缺口的責任檔在 `52625bea` → `origin/dev=d65098b3` 之間沒有異動，第二節的歸屬不變。

#### 12.5 本輪查出的漏洞與修正

`5710ba18` 退修的 ①至⑧ 在 `423bc564` 真實原件上重跑：Python 55 案、JS 16 案，對照組通過，反例全部拒收。另對全部 159 筆非原型列做刪改掃描，查出以下問題。

| 觸發情境 | `423bc564` 結果 | 修正位置 | 修後結果 |
| --- | --- | --- | --- |
| `UC-10.recovered`、`UC-11.return` 只把未執行改成通過 | 正式 CLI 退出 `0`，`132/6/252` | DEV-7 `operations.mjs` `PASSED_OPERATIONS`、`validatePassedOperation`；`run_operations.py` `_validate_passed_operation` | 兩案皆退出 `1`（`cannot pass at M=7253c900, no recorded operation completes it`）。22 筆未執行與 6 筆失敗改成通過，全部拒收 |
| DEV-7／DEV-8 沒有專屬契約的 49 個通過案，刪到只剩第一個步驟、請求或斷言 | 多數接受 | 同上。每案固定角色、原始 ID、完整步驟、寫入順序、必要讀回，以及每筆斷言的預期與實測 | 逐筆刪除步驟、斷言或必要讀回，全部拒收 |
| `F05` 上傳的 `base_version_id` 換成別的版本 | 接受 | DEV-9 `run_operations.py` `_validate_readbacks`：須等於上傳前工作台讀到的目前版本 | 拒收 |
| `X3.version` 改值 | 接受，原件沒有留下可比對的回應欄位 | 匹配回應加收 `version`，DEV-9 核對 | 拒收。需新原件 |
| DEV-9 的 HTTP 斷言把預期與實測同時改成 `500`，回應仍是 `200` | 接受 | `_validate_item`：斷言狀態須有同路徑的回應 | 拒收 |
| `flow-sales.conversion_id` | 任意值皆接受，`M` 的該流程沒有任何畫面或回應讀得到它 | 不再收錄這個無法佐證的 ID，其餘 ID 要求不變 | 不適用 |

`PASSED_OPERATIONS` 由五次完整 Windows 收證（`bd73acb5`、`df149b91`、`3bf6e217`、`f39033d3`、`423bc564`）歸納，這 49 案在五次收證中的步驟與斷言完全一致。沒有參與歸納的 PR `#710` 原件也逐案相符，所以 `#710` 不需豁免，歷史對帳仍為 `119/6/265`。JS 與 Python 讀同一份表。

修後以 `423bc564` 原件的副本核對，副本只補 `X3` 回應的 `version` 並移除 `conversion_id`，**副本不是收證原件**：Python 55 案、翻轉 3 案、JS 16 案，對照組通過、反例全部拒收。

仍可更動而不被拒收的內容，請審查者判定是否需要處理：

- 背景載入與重複讀取的 GET，刪除後仍接受。
- 自由文字：型錄審查的 `evidence_ref`、`F05` 上傳的 `content`、`F06` 的說明欄 `f06_handoff_reason`。
- DEV-9 部分只記錄附帶內容的斷言。必要的可見斷言仍由逐案契約要求。

#### 12.6 驗證與未驗項

| 驗收項 | 命令與結果 | 狀態 |
| --- | --- | --- |
| 21 筆逐案實測或移交 | 12.4 節，三份原件逐案對照 | `423bc564` 完成。修正後的同版原件未收 |
| 390 列不重不漏，拒絕缺操作與混版 | 12.3、12.5 節 | 同上 |
| 三組工具的失敗反例與隔離回歸 | `node --test` DEV-7 `44/44`、DEV-8 `19/19`、DEV-9 `91/91`；DEV-9 `unittest` `54/54`，零略過（以主庫 `.venv` 執行，並提供 `UX4_PR710_ORIGINALS`、`UX4_R5_OPERATIONS_ZIP`）；原型 `8/8`；`node --check`、`git diff --check` 退出 `0` | 通過 |

歷史 ZIP `17941777185` 本輪使用本機既有副本，SHA-256 為 `7b2f0b751da0295614c3cbf4ebef16d34e961701939892c3cde0855be768ae22`，與本文件較早的記錄相同。三份批次 README 的「收證提交」主表仍是 `f39033d3`，等新版原件核對後再由 README-only 提交更新。沒有逐張看圖，`visual_review_required=true` 保留。母卡兩項驗收維持 `pending`。

### 十三、9 筆未執行案的逐案重現、歸屬更正與 `ebfdeac6` 原件狀態

**結論：9 案都有可重跑的重現，其中 3 案先前的歸屬寫錯。`X1`、`UC-03.exception` 是本卡工具夾具的缺口，不是產品或共用種子的前置。`X7` 的產品缺口是有權的主管讀不到契約頁，不是沒有按鈕。`ebfdeac6` 的三份原件還沒取得，驗收項 1、2 尚未完成，本卡不能送審。** 本節只改 README，工具版仍是 `ebfdeac6`。

#### 13.1 版本與原件狀態

| 項目 | 版本 | 狀態 |
| --- | --- | --- |
| 工具版 | `ebfdeac64a3ec819045fc790aa693cbb68558d5a` | 三個收證工作流已跑完 |
| 受測產品版 | `M=7253c90065bbc2c5591360c4e25bb14255fe3efa` | 凍結，未改 |
| 對照的 dev | `da277b8a2947878acc85a8c4879e8ac943dd64a8` | 只用於本節重現 |
| 最近一次核驗過的原件 | `423bc564`（第十二節） | 只適用該版，不能移作 `ebfdeac6` 的結果 |
| `ebfdeac6` 原件 | DEV-7 `52892454120`／`18300251346`、DEV-8 `52892454112`／`18300655020`、DEV-9 `52892454156`／`18299969266` | **未取得。** 單次取件請求於 `2026-12-31T05:45:43Z` 被拒（`apr-20261231T054513Z-6b0fa6db`），裁決要求由派工器的原生收據入口提供。沒有改用其他方式取件 |

唯讀日誌索引顯示 DEV-7 `29/4/2`、DEV-8 `32/1/2`、DEV-9 `70/1/18`，加上原型 231 項合計 `131/6/253`。這是日誌數字，不是原件對帳。21 案中，下表 9 案在日誌為未執行。其餘 12 案（`UC-01.recovered`、`UC-02.recovered`、`UC-04.exception`、`X3`、`UC-07.return`、`UC-12.normal`、`F07`、`UC-19.exception`、`UC-19.return`、`F19`、`flow-control`、`X9`）只能記為「日誌未列失敗或未執行」。

#### 13.2 逐案重現與移交

結果來自 13.3 的腳本，除 `X7` 另有註明外，`M` 與 dev 相同。原始 ID 取自 `423bc564` 原件，完整清單在 12.4 節，`ebfdeac6` 的 ID 待原件核對。行號為 `M`／dev。

| 原始 ID | 原件 ID（`423bc564`） | 重現結果 | 實際缺少的前置 | 責任檔 | 承接 |
| --- | --- | --- | --- | --- | --- |
| `UC-03.exception` | 客戶 `c7cde499-2bee-4ee8-8d49-39af2d08e240` | 替無匹配客戶加裝合成會員身分後，F10 讀回 `no_match`、0 候選。選模型回 `409 matching_selection_ineligible`，申辦回 `409 match_handoff_unavailable` | **工具缺口。** 夾具沒有把該客戶的身分放進登入清單，收證器也沒有 F10 步驟。`X9` 已有同樣的加裝做法 | DEV-7 `run_operations.py`、`operations.mjs`；身分安裝函式在 DEV-9 `run_operations.py` | 本卡 |
| `X1` | 發布 `2441a048-f066-40b9-a453-754cc47f4d96` | 現有發布 1 位收件人。夾具另建第三位合成會員並完成模型訂閱後，新發布有 2 筆 `accepted` 交付，分屬 2 位客戶 | **工具缺口。** 需要第二位模型訂戶及其專用發布。須排在 `scroll` 之後，以免改變捲動樣本 | DEV-9 `run_operations.py`、`operations.mjs` | 本卡 |
| `X7` | 交付 `33664edf-0042-4e9a-8788-f057a4fda64c` | `contract-operator` 可開契約頁，但沒有暫停動作。`contract-supervisor` 有暫停權，讀契約與權益卻都回 `403`，因此按不到。直接呼叫 API 可暫停，`M` 上甲變 `403`、feed 為空，乙仍為 `200` | **產品缺口。** 主管須能讀取契約與權益。工具端也要先補 `X1` 的第二位訂戶 | `contracts_entitlements/service.py:498,705`／`:831,1367`，`config/rbac-matrix.csv` 的 `get_contract`、`list_customer_entitlements` | 目錄屬於 `UX5-SUBSCRIPTION`、`UX5-REFUND` 的範圍，由 Supervisor 指定 |
| `F05` | 修訂稿 `c3ae6758-3ed1-4440-ba6d-b345fa7c5062` | 覆核都通過後，讀回的 `required_review_ids` 仍為空。照管理端送出回 `422`，同一請求改帶已核准的覆核 ID 回 `200`、`ready_to_sign` | **產品缺口。** 管理端凍結時須帶已核准的覆核 ID。與 `UC-06.recovered` 同一原因，dev 尚未修正 | `apps/admin/src/screens/research.tsx:155`／`:293` | `UX5-RESEARCH` |
| `F06` | 商機 `bbf8f52d-5a45-4413-b637-a280dd687fa7` | 6 筆未指派待辦都不是 S01，可認領的 S01 為 0 筆 | **產品前置。** 產生 S01 商機時一律指派承辦人，沒有「待分派」狀態 | `crm/ux_sources.py:148`／`:354`（`generate_source`） | `UX5-ATTRIBUTION`（S12.1 待分派） |
| `F11` | 發布 `62804759-47bd-4d52-8295-c6196f0b43d9` | 已更正的發布再撤回，回 `409 publication_terminal` | **產品規則。** 更正與撤回互斥，同一筆無法兼有。矩陣只寫「對照更正連結和撤回」，沒有要求同一筆，須由母卡判定兩筆分列是否足夠 | `publication/service.py:290`／`:293` | 規則屬 `UX5-DELIVERY`，判定屬 `UX4-UAT` |
| `X8` | 退款 `def38797-7597-481d-a4b8-1ed4edd76edb` | 同一回調重放得 `duplicate`，另一事件得 `quarantined`，送出次數前後都是 1 | 管理端沒有重放 PSP 回調的入口。回調由外部發起，是否需要畫面入口須由母卡判定 | `finance_control/http.py:283`／`:320` | 若需要入口則屬 `UX5-REFUND`，判定屬 `UX4-UAT` |
| `X10` | 首筆 v1 商機 `22fae664-b08f-4ae9-a85f-ce5ce06256d7` | v1 成熟分母 3，版本比較 0 筆。v2 生效日設在 30 天前，回 `422` | **測試時鐘前置，不是產品缺陷。** 規則只能未來生效，且要觀察 7 天。需在畫面核准 v2 後推進 M10 時鐘，尚未證明工具端做得到 | `crm/ux_sources.py:100`／`:194`；時鐘在 DEV-9 `run_operations.py` | 本卡先評估，做不到再移交 |
| `flow-sales` | 商機 `bbf8f52d-5a45-4413-b637-a280dd687fa7` | 升級只有 1 筆未成熟樣本，門檻是 3 筆。續約分母為 0。服務貢獻缺同期成本、服務戶清冊、完整結算及服務鏈歸屬 | **合成資料前置，沒有證據顯示是產品缺陷。** 需 3 筆成熟的 S03／S04 指派、已到期的可續約契約，以及五類成本 | `analytics/module_facts.py:320,354`／`:3368,3472` | `UX5-KPI`、`UX5-ATTRIBUTION` |

`X7` 在 dev 另有差異，請 `UX5-DELIVERY` 判定。甲有兩筆同服務的模型權益，只暫停該筆交付所屬的權益時，feed 已空，報告存取仍回 `200`。兩筆都暫停才回 `403`。`M` 在第一筆暫停後就回 `403`。相關程式在 `legendflow_delivery/service.py:344`（`_report_eligibility`）。

第二節 13 筆產品缺口的責任檔在 `52625bea` → `da277b8a` 之間沒有異動，歸屬不變。

#### 13.3 重現指令

不開連接埠，不改產品檔。`$TREE` 是待測產品版的完整檔案（例如 `git archive <SHA>` 解出），`$REPO` 是本分支工作區。把下列內容存成 `repro9.py`：

```sh
cd "$TREE" && LONGHAO_ENV=test LONGHAO_DECISION_SQLITE_PATH="$(mktemp -d)/m05.sqlite" PYTHONDONTWRITEBYTECODE=1 \
PYTHONPATH="$TREE/apps/api/src:$TREE:$TREE/tests/e2e/ux4_uat/windows" python repro9.py "$REPO"
```

<details>
<summary><code>repro9.py</code></summary>

```py
import json, sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from uuid import UUID
sys.path.insert(0, str(Path(sys.argv[1]) / "tools/ux4-uat-remaining-windows"))
import manual_scenarios as ms, run_operations as ro, run_windows
from longhao_platform import synthetic_identities as si, synthetic_seed as seed
from qa import test_ux_v4_subscriptions as sub

any_, out, cfg, plat = tuple(range(200, 600)), {}, {}, []
C = si.SyntheticPersona("dev10-member-c", "合成客戶丙", "客戶", frozenset({"member"}), actor_type="customer")
NM = si.SyntheticPersona("dev10-no-match", "合成無匹配客戶", "客戶", frozenset({"member"}), actor_type="customer",
                         actor_id=UUID("8d32b701-4f6a-4c22-9e11-2a5b6c7d8e9f"))
real = {"scroll": ms.scroll, "extend": ms.extend, "upgrade": ms.upgrade, "conf": seed.seed_configuration}

class ThirdMember(sub.SubscriptionSeeder):  # the QA helpers are written for member-a
    def call(self, who, method, path, body=None, *, headers=None, **k):
        if who in ("member-a", C.key):
            who, headers = None, {"Authorization": C.authorization, **(headers or {})}
        return super().call(who, method, path, body, headers=headers, **k)
    def actor(self, who):
        return str(C.id) if who in ("member-a", C.key) else super().actor(who)

def scroll(s, r):
    ro.prepare_dev10_remaining_fixture(s, r)
    real["scroll"](s, r)
    d, auth = r["dev10"], s.client.app.state.runtime.base_authenticator
    known = auth.authenticate
    auth.authenticate = lambda q: next((p.principal() for p in (C, NM) if q.headers.get("authorization") == p.authorization), None) or known(q)
    get = lambda who, path, **k: s.call(who, "GET", path, expect=any_, **k)
    code = lambda x: [x.status, x.body.get("code") or x.body.get("state")]

    nm = {"Authorization": NM.authorization}
    view = get(None, "/member/portfolio-matching", headers=nm)
    out["UC-03.exception"] = {"F10": [view.status, view.body["state"], len(view.body["candidates"])],
        "select": code(s.call(None, "POST", "/member/portfolio-matching/selection", {"action": "select", "portfolio_refs": ["model-b"]}, headers=nm, etag=view.etag, expect=any_)),
        "apply": code(s.call(None, "POST", sub.APPLICATIONS, {"plan_id": "model_signal", "handoff_id": str(NM.id)}, headers=nm, expect=any_))}
    out["X8"] = {k: d["x8_replay"][k] for k in ("duplicate_status", "quarantined_status", "submit_count_before", "submit_count_after")}
    work = get("sales", "/crm/worklists").body["items"]
    out["F06"] = {"unassigned": sum(not w["owner_id"] for w in work), "claimable_s01": d["f06_unassigned"]["available"],
                  "s01_owned": sum(x["opportunity_id"] is not None for x in get("sales-supervisor", "/crm/sources/S01").body["decisions"])}
    f = d["f11_correction"]["publication_id"]
    pub = get("service-agent", f"/publications/{f}")
    out["F11"] = {"state": pub.body["state"], "withdraw": code(s.call("compliance-supervisor", "POST", f"/publications/{f}/withdrawal", {
        "reason_code": "superseded_by_correction", "evidence_asset_id": s.asset("repro").asset_id, "notify_recipients": False,
        "notice_template_version": "withdrawal-notice-v1"}, etag=pub.etag, expect=any_))}
    src = get("sales-supervisor", "/crm/sources/S01")
    rule = max(src.body["rules"], key=lambda x: x["number"])
    late = s.call("sales-supervisor", "POST", "/crm/sources/S01/rules", {"action": "draft", "number": rule["number"] + 1, "settings": rule["settings"],
        "effective_from": seed.iso(datetime.now(timezone.utc) - timedelta(days=30))}, etag=f'"{rule["revision"]}"', expect=any_)
    cohorts = get("sales-supervisor", "/crm/sources/S01/cohorts").body
    out["X10"] = {"maturity_days": rule["settings"]["maturity_days"], "v2 effective 30 days ago": [late.status, late.body.get("code"), late.body.get("detail")],
                  "mature": {f"v{c['rule_number']}": c["denominator"] for c in cohorts["cohorts"] if c["denominator"]}, "comparisons": len(cohorts["comparisons"])}
    metrics = {m["id"]: m for m in get("sales-supervisor", "/analytics/metrics").body["metrics"]}
    econ = get("finance-operator", "/analytics/service-economics").body
    out["flow-sales"] = {**{k: [[g["gaps"], g["observations"], g["pending"]] for g in metrics[k]["groups"]] or metrics[k]["gaps"] for k in ("same_source_upgrade_rate", "renewal_rate")},
                         "economics": [econ["state"], econ["gaps"]]}

    class Freeze(Exception): pass
    send = s.client.request
    def stop(method, url, **k):
        if str(url).endswith("/freeze"): raise Freeze(str(url).split("/")[-2], k["json"], k["headers"])
        return send(method, url, **k)
    try:
        with patch.object(s.client, "request", stop): ro._publish_model_signal(s, r, "f05")
    except Freeze as e: version, body, headers = e.args
    cur = get("analyst", f"/report-versions/{version}")
    frozen = lambda ids: code(s.call(None, "POST", f"/report-versions/{version}/freeze", {**body, "required_review_ids": ids}, headers={"Authorization": headers["Authorization"]}, etag=cur.etag, expect=any_))
    out["F05"] = {"GET required_review_ids": cur.body["required_review_ids"], "admin sends that": frozen(cur.body["required_review_ids"]), "same request with the approved reviews": frozen(body["required_review_ids"])}

    c = ThirdMember(s.client, s.world)
    who = seed.onboard_customer(c, cfg, C.key, C.label, "+886900000777")
    listing = sub.catalog
    model = lambda *a: tuple(tuple(replace(x, portfolio_ref="MODEL-SYN-01") if x.portfolio_ref == "model-a" else x for x in rows) for rows in listing(*a))
    with patch.object(sub, "catalog", model): first = sub.model_checkout((c, plat[0][1], cfg, who), ["MODEL-SYN-01", "model-b"])
    contract = sub.check_and_accept(c, who["customer_id"], first); s.world.tick()
    sub.pay(c, who["customer_id"], contract, first["application_id"], "2400.00")
    pub = ro._publish_model_signal(s, r, "x1"); rows = pub["deliveries"]
    out["X1"] = {"existing publication": sum(x["publication_id"] == r["model"]["publication"] for x in get("delivery-operator", "/deliveries").body["items"]),
                 "with a third synthetic member": [x["state"] for x in rows], "distinct customers": len({x["customer_id"] for x in rows})}
    mine = next(x for x in rows if x["customer_id"] == r["standard"]["customer_id"])
    rights = {x["id"]: x for x in get("contract-operator", f"/customers/{mine['customer_id']}/entitlements").body["items"]}
    right = rights[mine["entitlement_id"]]
    access = lambda: {k: [x.call(p, "GET", f"/member/reports/{pub['report_version_id']}/access", expect=any_).status,
                          sum(i["publication_id"] == pub["publication_id"] for i in x.call(p, "GET", "/member/feed").body["items"])] for k, x, p in (("甲", s, "member-a"), ("丙", c, C.key))}
    suspend = lambda e: s.call("contract-supervisor", "POST", f"/entitlements/{e['id']}/suspension", {"reason_code": "x7", "evidence_ref": s.asset("x7").asset_id}, etag=f'"{e["version"]}"', expect=any_)
    out["X7"] = {"page reads [contract, entitlements]": {p: [get(p, f"/contracts/{right['contract_id']}").status, get(p, f"/customers/{mine['customer_id']}/entitlements").status] for p in ("contract-operator", "contract-supervisor")},
                 "operator actions": right["allowed_actions"], "access/feed before": access(), "supervisor API": code(suspend(right))}
    s.world.tick(); out["X7"]["after"] = access()
    for e in rights.values():
        if e["service_code"] == right["service_code"] and e["id"] != right["id"]: suspend(e)
    s.world.tick(); out["X7"]["after both model rights"] = access()

def extend(s, r):
    ro.install_second_tenant_persona(s.client.app.state.runtime); real["extend"](s, r)
with patch.multiple(ms, scroll=scroll, extend=extend, upgrade=lambda p, r: (plat.append(p), real["upgrade"](p, r))), \
        patch.object(seed, "seed_configuration", lambda s: cfg.update(real["conf"](s)) or cfg):
    run_windows.build_fixture("manual")
for k in ("UC-03.exception", "X8", "F05", "F06", "F11", "X1", "X7", "X10", "flow-sales"):
    print(k, json.dumps(out[k], ensure_ascii=False))
```

</details>

#### 13.4 接下來的修正範圍

以下都要改工具檔，會產生新的工具版並需重收三批原件，所以先列清單，等 `ebfdeac6` 原件核對後一次修完：

1. `UC-03.exception`：加裝無匹配客戶的登入身分，補 F10 讀回與申辦受阻步驟。兩端驗證器改為綁定同一客戶、評估與受阻畫面，缺任一項仍不得通過。
2. `X1`：補第二位模型訂戶與專用發布，逐戶核對交付、客戶、回執與事件 ID。
3. `X7`：改正未執行理由，留下契約頁的角色讀回。產品補好讀取權前維持未執行。
4. `F06`：移交理由引用的 `405-417` 是舊 dev 行號，改為函式名稱。
5. `X10`：評估受控時鐘。做不到就維持未執行。

| 驗收項 | 目前證據 | 狀態 |
| --- | --- | --- |
| 21 筆逐案實測或移交 | 9 案有 13.2 節的重現。`X1`、`UC-03.exception` 待修工具。12 案待原件 | 未完成 |
| 390 列不重不漏，拒絕缺操作與混版 | 只有 `423bc564` 的正式對帳。`ebfdeac6` 只有日誌數字 | 未完成 |
| 三組工具的失敗反例與隔離回歸 | 工具檔未改，沿用 12.6 節的離線結果。新版原件上的反例未跑 | 未完成 |

### 十四、`X1`、`UC-03.exception`、`X10` 夾具修正與四輪退修對照

**結論：三案的工具缺口已補齊，離線檢查全部通過，但還沒有 Windows 原件，不能算實測通過。** 本節取代第十三節 13.4 的待修清單。`X7` 仍受產品權限阻擋，只改正未執行理由。新版原件由原生收據入口提供前，驗收項 1、2 未完成，本卡不能送審。

#### 14.1 修正內容

舊版為 `fb808f35`（工具檔與 `ebfdeac6` 相同），重現方式見 13.3。新版結果來自本機行程內的完整夾具，產品為固定 `M=7253c900`，沒有開連接埠，也沒有開瀏覽器。

| 案 | 舊版 | 新版夾具讀回 | 收證與判讀 |
| --- | --- | --- | --- |
| `UC-03.exception` | 該客戶不在登入清單，收證器沒有 F10 步驟，兩端驗證器一律不准通過 | 登入清單有 `dev10-no-match-member`。會員端與審查端讀到同一次評估（`evaluated_at`、`evaluation_version`、`rule_version`、`version` 皆相同），`no_match`、0 候選，模型方案可受理 | 角色、7 個步驟、6 個必要請求、11 筆斷言與 2 張附加截圖逐筆固定。會員端評估不同、可選模型、按鈕可按、送出申辦，或改記未執行，都拒收 |
| `X1` | 同版只有 1 位收件人 | 新發布 2 筆 `delivered` 交付，2 位會員、2 筆回執、2 個事件，發布 `recipient_count=2`。會員甲的原評估、`UC-21.recovered` 的未知交付都沒有變 | 決策、事件、簽發版本、簽署、發布與兩戶交付逐一對照回應。不得借用 `flow-model` 的單戶發布 |
| `X10` | v1 成熟分母 3，v2 沒有樣本 | 三個階段讀回時間與計畫一致。v1、v2 各分派 6 筆、各 2 位業務，成熟分母各 6，版本比較 1 筆。2026-11 的 v1 分母 3 與商機 ID 前後相同。時鐘還原，沒有失敗事件 | 每批的規則版次、分派時間、成熟時間與商機須等於該版樣本。生效時間須落在兩批之間，三者同月。v2 前的分母須等於改規則前讀到的值 |
| `X7` | 理由寫「沒有撤權入口」 | 契約作業員讀契約與權益 `200`、無可用動作。契約主管兩者都是 `403` | 固定 `M` 不得通過。改核對兩戶交付、停用按鈕與主管遭拒 |

**受控時鐘的範圍：** 只改合成測試宿主的 M10 時鐘，產品檔、資料庫與其他模組的時鐘都不變。規則草擬、模擬、異人核准、產生名單與讀數都由畫面操作。原件以 `original_ids.m10_clock` 記錄三個階段，驗證器會與每次回應的 `as_of` 比對，所以不會被當成真實經過的時間。`X10` 在它之後的項目開始前還原時鐘，中途失敗也會還原。

`X1`、`X7` 的 `start_ref` 仍是矩陣指定的 `model.decision`、`model.delivery`。實際核對的是同一條流程另外簽發的兩戶發布，因為原發布只有一戶，且其他案例依賴它維持一戶。

移除的舊路徑：`UC-03.exception` 的未執行移交判讀、`X1` 與 `X10` 的未執行理由及空值欄位、`X10` 的 `x10_no_draft_entry`／`x10_v2_cohort_count`、`X7` 的 `x7_no_revoke_control`，以及 DEV-9 重複的無匹配客戶建立函式。這三案現在只能通過或失敗。PR `#710` 的三份歷史收據仍依既有摘要例外處理。

#### 14.2 四輪退修對照

三組工具共用同一份清單。「回歸」都在本節版本重跑通過。

| 退修輪次 | 要求 | 目前的約束 | 回歸 |
| --- | --- | --- | --- |
| `#738` `d64b6a25`（第四、五節） | 混版、缺操作、會員與分母、`F11`／`X8` 跨筆、`UC-19`／`F19`、`X3`／`flow-control`／`X9` 變異、缺值補零 | 三批同 runner。每個通過案有固定操作。`X10` 不再有可補零的缺值 | `test_reconcile_matrix_strict_bundles_and_rejects_bare_or_forged`、`test_dev10_codex738_mutation_rejections` |
| `#749` `6fb02c90`（第八節） | 混版、`F05`／`F11`／`X8`／`X1` 假通過、DEV-7／8 缺操作、無關點擊、前置、移交 | `F05`、`F11`、`X7`、`X8` 在 `M` 不得通過。`X1`、`X10` 改記未執行也拒收 | `test_dev10_codex749_forged_passes_and_empty_handoffs`、`test_r4_js_fields_round_trip` |
| `#749` `9557b0a7`（第 11.1 節六組） | `X10`／`flow-sales`、`X1`／`X7`／`F05`、`F06`、`F07`／`UC-12.normal`、刪除 HTTP 讀回、DEV-7／8 與 `UC-03.exception` | 第二組的綁定改變：`X1`、`X7` 互相綁定同一份兩戶發布，且不得等於 `flow-model` 的發布。`F05` 仍綁 `flow-model` | `test_pr749_six_groups_reconcile_matrix_end_to_end`、DEV-7 `UC-03.exception passes only with…` |
| `#738` `5710ba18`（①至⑧） | 樣本借用、金額、逐戶清單、認領、快照、必要請求與來源事件、實測值、`#710` 對帳 | ①、③ 改以真正的第二版樣本與第二戶核對，反例改成竄改批次、時鐘、舊分母、決策與簽署 | `test_dev10_samples_bind_ids_responses_and_screen`、`test_real_710_originals_reconcile` |

另對 `UC-03.exception`、`X1`、`X10`、`X7` 逐一刪除每個步驟、請求、斷言與必要原始 ID，全部拒收。逐一改值時，原始 ID 也全部拒收，只有單獨核對 `X7` 時的 `report_version_id` 例外，它在整批核對時須等於 `X1` 的值。仍可改而不被拒收的，是沒有拿來下結論的回應欄位，例如其他發布的交付列、個別業務的筆數與未成熟群組。

用 `423bc564` 的 159 筆真實原件逐案核對新驗證器：154 筆結果不變。拒收的 5 筆是 `UC-03.exception`、`X1`、`X7`、`X10`（本節改了契約）與 `X3`（第 12.5 節已說明）。這只確認其他案例未受影響，舊原件不能當成新版結果。

#### 14.3 驗證與未驗項

| 檢查 | 結果 |
| --- | --- |
| `node --test` | DEV-7 `40/40`、DEV-8 `19/19`、DEV-9 `92/92` |
| DEV-9 `unittest`，以 `.venv` 執行並提供 `#710` 與 R4 歷史原件 | `55/55`，零略過 |
| 原型收據回歸 | `8/8` |
| `#710` 四批歷史對帳 | 退出 `0`，`119/6/265` |
| 固定 `M` 行程內夾具 | DEV-7 `UC-03.exception`、DEV-9 `X1`／`X7`／`X10` 讀回如 14.1 |
| 三組 Windows Edge 收證 | **未完成。** 推送後由既有工作流執行，結果以原件為準 |
| 390 列正式對帳 | **未完成。** 需要新版三份原件 |

`ae77e4e5` 先推送過一次。複查時發現它的 `X7` 判讀要求「暫停」按鈕與停用說明之間有空白，但固定 `M` 的頁面兩者相連，真實原件會被誤拒。因此 `ae77e4e5` 的收證不採用，改收修正後提交的原件。同時在夾具上確認：移動時鐘期間漏斗、指標與工作清單都回 `200`，`UC-21` 使用的未知交付仍是未知。

DEV-7 的案例數由 44 降為 40，因為七個只測舊未執行判讀的案例改成三個新案例，另一個改寫。新案例中，整批收據的竄改情境有 25 個。

| 驗收項 | 狀態 |
| --- | --- |
| 21 筆逐案實測或移交 | 未完成。其餘 6 筆未執行案沿用 13.2 節重現（`F05`、`F06`、`F11`、`X7`、`X8`、`flow-sales`），15 筆待新版原件 |
| 390 列不重不漏，拒絕缺操作與混版 | 未完成，待新版原件 |
| 三組工具的失敗反例與隔離回歸 | 離線完成。新版原件上的反例未跑 |

母卡兩項驗收維持 `pending`。
