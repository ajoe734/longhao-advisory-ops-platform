# UX4-UAT 代管 Windows Edge 操作收證（UC-01 至 UC-07）

任務 `UX4-UAT-DEV-7`，成果接回原卡 `UX4-UAT`。**完成本卡不代表原卡 `UX4-UAT` 驗收通過。** 原卡 `UX4-UAT` 的候選、獨審、合併紀錄與兩項正式驗收保持不變；合併後由 Supervisor 以同一操作程式續派其餘 124 項操作，再處理 231 項原型導覽。

## 固定版本與環境揭露

| 項目 | 值 |
| --- | --- |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 收據格式 | `UX4-UAT-Operations-Windows/1`（獨立格式，不冒充 `UX4-UAT-Edge/2` `--manual` 收據，也不將 `smoke_only` 改成驗收通過） |
| 執行環境 | GitHub 代管 `windows-latest`（Windows Server 虛擬機、有畫面 Microsoft Edge Stable `159.0.4402.55`、`1440x900`、`zh-TW`），僅用合成身分與 `127.0.0.1`。**不是實體桌面，沒有人員在場操作。** |
| Workflow 安全 | 權限僅 `contents: read`，限同庫 PR，所有 actions 固定完整 SHA，不使用 secrets |

## 執行紀錄（Commit A 正式收證）

> 本卡將「收證版本」與「結果紀錄」拆分為兩個提交：
> - **Commit A（`f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9`）**：分支 `antigravity2/ux4-uat-dev-10`（PR `#738`，接續 `9557b0a765ec1da93678a232404746c38104f819` 與 PR `#749` 退修）一次修完 `#749` 六組誤收退修（來源關聯、認領動作、成熟群組 ID、必要 HTTP 讀回、`UC-03.exception` 與 D7/D8 JS/Python 統一判決），在代管 Windows Edge 重跑 `UC-01` 至 `UC-07` 共 35 項（Run `52833891109`）。`UC-01.recovered`、`UC-02.recovered`、`UC-04.exception`、`UC-07.return` 通過。`UC-03.exception` 與 `UC-03.recovered` 缺操作入口，維持未執行。受測版 `7253c900` 的 4 項已知產品缺陷仍失敗，收證工作以退出碼 `1` 結束並上傳完整原件。
> - **Commit B（README-only 紀錄提交）**：直接接在 Commit A 之後，只改三份批次 README。符合略過條件時，工作流不重跑收證。**略過不算通過，實測結果以 Commit A 原件為準，其中 6 項凍結 `M` 產品缺陷仍失敗。**

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9` |
| Run／attempt | [52833891109](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52833891109)／1 |
| 主控台 Operations Receipt SHA-256 | `0fd6a8392075d768536e8c42eee74e653a0bd892d357fcd24ccdfac66552d9dd` |
| `records.json` SHA-256 | `950f6d18187045836082136ce635caa9d0fd4b8518c31cbdae2b253d6b7578cc` |
| `matrix_sha256`／`operations_sha256` | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`／`2f3d0b18ded5ee54e5fc9dfd936b506548987e2b4101eb823a7a997e3f05547e` |
| 產物 | artifact ID `18275398413`，原始 ZIP `5531996` bytes，SHA-256 `b36f7ffbb385a613947798271eece78fa482729bcce34a9d708cdf8a977485f2`。`77` 張 PNG，`58` 個相異雜湊。attempt 取自派工紀錄，原件沒有這個欄位 |
| 35 項結果統計 | **`passed: 29`、`failed: 4`、`not_run: 2`** |
| 離線核驗（本機） | `--verify --runner-sha f39033d3f00b79e6431fbd8ed4f19b24c2ee57c9 --allow-item-failures` 退出 `0`；不加旗標（嚴格驗證）退出 `1`（`bundle contains 4 failed item(s)`）；錯版 `--runner-sha` 退出 `1`。`images_verified: 77`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `1`（因 4 項產品缺陷 `failed`，依規工作失敗但仍上傳全部原件並續跑不受影響項目） |

> DEV-7 前版 Commit A `3bf6e2173cba6fcb6f503ec60a9a6a607f22145c`／Run [`52810448418`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52810448418)／1：收據 `c6c738d5bfc5e8a5954d29d2431b8fcffe9ca1e815b42f7e5dfe5e1ec3695b0a`，`records` `33d2ad569baecf81737d5638b51de6aa56ba6ad81c7a6180b142411cfdb0b73c`，`operations` `6605919a1f46e2cea1210d740b11c99ef19c953b642d44c80c8ffb712a2aa919`，產物 `18264458820`／`5518012` bytes／ZIP SHA-256 `cec1b66b274f75f0f70a1703a5ace59d31b8e11ab40f284ada858e60b2538919`／`77` PNGs／`58` unique，`29/4/2`。

> DEV-7 前版 Commit A `df149b911be8a314fcf194d8984156d2eb3030c9`／Run [`52785023808`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52785023808)／1：收據 `89bf2bb5c56c426f7f00f6c71c4e2a0309bd94a357b9671a501627b3add55cac`，`records` `03182ca6958fcaee0ab49b8bfd883d2a6875cf847f96c03538a7f2e84633db77`，`operations` `b7b2dde04b0ab63f7cd9f8fdfd8cf1705a4efa467bacf016d9e5a145848904ad`，產物 `18255821237`／`5492734` bytes／ZIP SHA-256 `384dde250ac1ae3c667be67c561d65b9314dd16f59558554d8c8c8996e3ffd22`／`77` PNGs，`29/4/2`。

> DEV-7 前版 Commit A `bd73acb5aaa1f3e06607c5c312b26544da4c3591`／Run [`52740310917`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52740310917)／1：收據 `ad2195d959fbeb089d994d57a9cdf10077b4bdc1f3b8982ca5a9e1c2224bc164`，`records` `9e6a6854a95aad00aa6b97007e9fff436f26f9832992cc1784d7585387fdc9d9`，`operations` `cd098a33e484c6d96c1a6dae846b0524776200ae0f7c7383030adc7c9cc1aa3e`，產物 `18236766030`／`5512387` bytes／ZIP SHA-256 `221b0562953fa452637104c9c7ee5783272951919bf4b56e443ab312e6d5a583`／`77` PNGs，`29/4/2`。

> DEV-7 前版 Commit A `a58304411116b9bf8ad1d9b8f643e1a3794b4d20`／Run [`52683251361`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251361)／1：收據 `537cc572ea66c95b845720db5702b5aa630024652ae38e63dd524c3a0e16883d`，`records` `b080162606781abac74ece1315e716a43634a6fa8e74781986199580fbad4079`，`operations` `f5e4310345654611e93302f83377165c9579831e826763de2de994c0babad2b4`，產物 `18212542155`／`5493312` bytes／`77` PNGs，`29/4/2`。下一段的「本輪」指這一版。

> DEV-7 歷史對照：前輪 DEV-10 `c2ee3738cff9b35e8ff79f2e1a4e73cae431d0a8` / Run [`52653033856`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52653033856)／1（收據 `7bf114e12d9d0c277db67c6accde0c9fed9fba4e8a078b958e6cfaad78865061`，`records` `40680ca7ba35dc4e717182b43024e27eef8490fc3e93851bd8663b3651024244`，`operations` `e7910a84ca8c1f92ba2d6301316a8fdae4024a757ba516d1fc06aedcf27e7b32`，產物 `18200077177`／`5431075` bytes／`77` PNGs，`29/4/2`）；DEV-7/DEV-8 共用重構 `b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a` / Run [`51960658094`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658094)／1（收據 `28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551`，`records` `a30f33e6f20d49943db726a61a045c47a15f61ea5fa4b3938374618ff978ff70`，`operations` `eb8feb9bb70d4cbf7c4c0bf3c69f396dbb4ccf5399ac80a0a59cbd24a9312548`，產物 `17916857906`／`4739867` bytes／`68` PNGs，`25/4/6`）；PR `#582` 合併版 `f0afa814c3c126582f1f51cd5dd8f828d31e45b4`（`ff055e5a3573f5cf0f85d899da61beb8a3ca6118` / Run [`51824306556`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51824306556)／1，收據 `f9330dc2fb9d4d63f28f53781a0c0b9fb74b7649a1ac99b0ba8ae34ecf98e472`，`25/4/6`）；第 1 輪共用重構重跑 `b9e3e118` / Run [`51887142393`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51887142393)／1（收據 `9337ce0b84717b79416d5e85e8e23e96ec70b0a417d2b3b0cca4688f724ed397`，`25/4/6`）；第 2 輪前次 `d397fcad` / Run [`51958178273`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51958178273)／1（收據 `c5d70ddbbf2de916126d31ab50d3dad434c496dfc879b60aa8e67e15dbfc9987`，`25/4/6`）。本輪 `a5830441` / Run `52683251361` 維持 `29/4/2` 且補強 `UC-01.recovered`（`body.id` 與 `/360` 讀回）、`UC-02.recovered`（獨立 `v3`/`v4` 系譜、`member-a` 三點目錄實查與 `resp.text()` + `AbortController`）、`UC-04.exception`（實際 DOM「待查原回執」）、`UC-07.return`（M07 `m07.receive_analyst_signature` 拒收稽核理由過濾）及 `M09` `seed_accepted` 延後至 DEV-10 `world.tick()` 後，原有 4 項產品缺陷分類與產品卡差異 `0` 項、`operation` 失敗 `0` 項。

> 前序基準：上一輪 Commit A（`58f66970` / Run [`51796869132`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51796869132)／1，收據 `7ecd51ac4aa4023404ab698bf76e09d8d04b037bd770a9454ce97960d6aad74e`）已由獨審確認 F1–F6 全數消除，僅退回 G1／G2。DEV-7 之 `ff055e5a`（Run `51824306556`）修改 `operations.mjs` 後重新完整執行 35 項，未拼接舊收據；本輪 `b9e3e118`（Run `51887142393`）亦重新完整執行 35 項，未拼接舊收據。

## 獨審退修 G1–G2 與同次補強對照（`5092f5fd` / `58f66970` → 新 Commit A `ff055e5a` / Run `51824306556`）

| 編號 | 問題摘要 | 修改位置／symbol | 舊版斷言（`58f66970` / Run `51796869132`） | 新版斷言與負例結果（`ff055e5a` / Run `51824306556`） |
| --- | --- | --- | --- | --- |
| G1（必修） | `UC-04.recovered` 拿 `receipt.portfolio_refs` 比 `records.upgrade.models`（同源自我比對），且未註明回執模型畫面未顯示 | `operations.mjs` `extractPortfolioRefFromDomItem`、`compareReceiptModelsWithSelection`、`UC-04.recovered`；`test_operations.mjs` | `receipt_models_match_selection`（`receipt.portfolio_refs` vs `records.upgrade.models`）與 `handoff_matches`；README 未註明 `ProgressPanel.tsx` 不顯示回執模型 | 原選擇改由畫面 `ul[aria-label="申辦的模型"]` 讀取並以 `selected_models_two_in_dom` 核對恰 2 筆相異模型；回執模型比對抽成純函式並改名 `api_only_receipt_models_match_dom_selection`（`handoff_id` 改名 `api_only_handoff_id_matches`），`original_ids.ui_unrendered_fields_checked_via_api` 明列 `["legendflow.receipt.portfolio_refs", "handoff_id"]`。本輪 `node --test` 負例驗證：選擇 `[MODEL-SYN-01, model-b]` 對回執 `[MODEL-SYN-01, model-x]` 失敗，筆數 1／3、重複模型、缺筆或空白亦均失敗；代管實測兩者皆為 `["MODEL-SYN-01", "model-b"]` 通過 |
| G2（必修） | `UC-03.entry` 以 matching 回應的 `assessment_ref` 查同一回應畫出的畫面 | `operations.mjs` `parseAssessmentIdFromDom`、`verifyDomAssessmentMatchesExpected`、`UC-03.entry`；`test_operations.mjs` | `assessment_matches_customer`（`matchingText.includes(body.assessment_ref)`） | 改從畫面 `適合度評估 <id> ·` 行解析評估 ID，以 `assessment_matches_start_ref_in_dom` 比對 `start_ref` 之 `records.upgrade.assessment`；`original_ids` 並記 `expected_assessment_ref` 與 `assessment_ref`。本輪 `node --test` 負例驗證：不同評估 ID、無法解析行、僅前綴相符與空預期值均失敗；代管實測兩者皆為 `fa72a8db-a8ab-470a-8048-d1e868a1f1b9` 通過 |
| 同次補強 | `UC-06.normal` 舊檔摘要改由畫面「來源 SHA-256」讀取再比新檔 | `operations.mjs` `UC-06.normal` | `v1_digest_differs_from_source`（JSON `v1Digest !== ws.source_artifact?.sha256`） | 新增 `source_sha256_visible_in_dom`（讀畫面 `來源 SHA-256`）、`v1_digest_visible_in_dom`（讀畫面 `文件 SHA-256`）與 `v1_digest_differs_from_source_in_dom`（DOM 新舊摘要互比）；代管實測 `08ce314f…5638 !== 28b8dd67…b97` 通過 |
| 同次補強 | `UC-03.return` 加驗「需釐清」列的原因文字 | `operations.mjs` `UC-03.return` | 僅驗 `clarification_message_visible` 與按鈕停用 | 新增 `needs_review_row_reason_visible` 核對表格 `需釐清 · <原因>` 非空文字；代管實測為 `需釐清 · 固定方案或上架版本待確認` 且完整入鏡 `UC-03.return-after.png` 通過 |

## 獨審退修 F1–F6 對照（已於前輪消除，舊版 `87b9ceb5` → `58f66970` → 沿用至 `ff055e5a`）

| 編號 | 問題摘要 | 修改位置／symbol | 舊版結果（`87b9ceb5` / Run `51774300992`） | 現行狀態（`ff055e5a` / Run `51824306556`） |
| --- | --- | --- | --- | --- |
| F1 | `UC-03.recovered` 放寬斷言（`>=`） | `operations.mjs` `UC-03.recovered` | `passed`（`previous=7, new=7`，無新版） | 恢復嚴格語意，不再放寬斷言；因無畫面入口可改 `SyntheticMatchingInputs` 使 `matching/service.py _update` 建新版，改記 `not_run` 並明列缺件 |
| F2 | 多項僅靠 API JSON 斷言，未核對畫面 | `operations.mjs` `UC-05.normal`、`UC-05.recovered`、`UC-06.entry`、`UC-06.return`、`UC-07.normal`、`UC-07.recovered` | `passed`（未查 DOM／忽略佇列越界與唯一發布） | `UC-05.normal` 由畫面時間線計數 `驗證收件=1`；`UC-05.recovered` 核對衝突案「已確認原件」且去隔離及退件案「待選研究」＋時間線原因；`UC-06.return` 畫面選回 v1 核對「待補正」與 `uc06_return_for_revision` 及 v2 摘要；`UC-07.normal` 以 `/deliveries?publication=...` 核對恰 1 列且 `已送達`；`UC-07.recovered` 核對簽署頁版號/包摘要與版本列表目標列 `v2 signed`，並明列 `signature_id`/`signed_file_sha256` 為畫面未顯示之 API 補充核對；`UC-06.entry` 實測 17 筆中 13 筆非本人受派（13 筆未指派），改記 `failed`（`M06-AGORA-REVIEW / UX4-RESEARCH`） |
| F3 | `after` 關鍵內容在視窗外 | `operations.mjs` `ensureVisibleInViewport` / `assertInViewport` + `extra` | 關鍵內容在畫面外 | 全數捲入視窗並斷言可見後截圖；跨頁／雙案以 `extra` 分拍（共 68 張 PNG），本輪 4 個修正項目截圖已逐張核對關鍵文字清晰入鏡 |
| F4 | `UC-06.exception` `stale_etag` 值誤用工作區 ETag `"4"` | `operations.mjs` `UC-06.exception` | `stale_etag: "\"4\""`（上傳回應標頭） | 改從實際 HTTP `412` 請求標頭讀取 `If-Match`，維持 `stale_etag: "\"1\""`、`stale_version: 1` |
| F5 | 7 項 `passed` 缺原件版本且未於 verify 強制 | `run_operations.py` `_has_original_version`、`operations.mjs` `hasOriginalVersion`、`test_operations.mjs` | 無強制檢核，`UC-04.*`、`UC-05.normal/recovered`、`UC-06.entry` 缺版本 | 補齊所有 `passed` 原件版本（排除 `*_version_id` UUID）；verify 與 JS 驗證器皆拒絕缺版本之 `passed`，本輪 `node --test`（含 F5、README-only skip、G1、G2 負例）`20/20` 通過 |
| F6 | `UC-03.exception` `not_run` 理由未提歷次評估第 5 次「無匹配」 | `operations.mjs` `UC-03.exception` | 直接 `not_run`，稱同環境無 `no_match` 案 | 實際於畫面開啟歷次評估第 5 次「無匹配」並留前後截圖，核對原因 `no_eligible_listing`／「目前沒有可推薦的組合」且 `candidates=0`、DOM 列數=0；因第 5 次屬歷史快照、該會員當前第 7 次仍「符合資格」而 F10 僅讀當前狀態，維持 `not_run` 並改寫為實際缺件 |

## 35 項逐項結果（UC-01 至 UC-07）

執行順序採「先讀取與正向操作 → 再退回、撤回與失效 → `UC-07.exception`（X6 查原撤權）排最後」。

| ID | 狀態 | 角色 | HTTP 狀態 | 截圖原件 | 說明／缺件／產品缺陷 |
| --- | --- | --- | --- | --- | --- |
| `UC-01.entry` | `passed` | `cms-operator` | `GET 200` | `UC-01.entry-before.png`, `UC-01.entry-after.png` | 查註冊事件 v2、問卷版本與雜湊、附件 `unreadable`（已捲入視窗核對可見） |
| `UC-01.normal` | `passed` | `cms-operator` | `GET 200` | `UC-01.normal-before.png`, `UC-01.normal-search.png`, `UC-01.normal-after.png` | 客戶搜尋唯一歸戶（狀態 `prospect`），收件 ID 一致 |
| `UC-01.exception` | `passed` | `cms-operator` | `GET 200` | `UC-01.exception-before.png`, `UC-01.exception-after.png` | 重複聯絡未自動併戶，建立異人覆核且 `核准合併` 停用 |
| `UC-01.return` | `failed` | `cms-operator` | `GET 200, POST 202` | `UC-01.return-before.png`, `UC-01.return-after.png` | **產品缺陷（`UX4-PROFILE`）**：詳見下節 |
| `UC-01.recovered` | `passed` | `cms-operator` | `GET 200` | `UC-01.recovered-before.png`, `UC-01.recovered-after.png` | DEV-10 隔離夾具重送 v2 註冊事件後讀回確認客戶數=1、前後 `customer_id`／`answers_version`／`answer_sha256` 一致 |
| `UC-02.entry` | `passed` | `product-operator` | `GET 200` | `UC-02.entry-before.png`, `UC-02.entry-after.png` | 展開快照 v2 來源、風險、已驗證績效、揭露版次與來源引用 |
| `UC-02.normal` | `passed` | `product-operator, research-supervisor, compliance-reviewer` | `GET 200, POST 200` | `UC-02.normal-before.png`, `UC-02.normal-after.png` | 依序產品、研究、法遵三段核准，中間維持 `尚未上架`，終態 `已核准上架 v2` |
| `UC-02.exception` | `passed` | `product-operator` | `GET 200` | `UC-02.exception-before.png`, `UC-02.exception-after.png` | 快照 v1 為 `來源／績效隔離`、`performance_not_verified`、`尚未上架`、無操作鈕 |
| `UC-02.return` | `failed` | `compliance-reviewer` | `GET 200, POST 200` | `UC-02.return-before.png`, `UC-02.return-after.png` | **產品缺陷（`UX4-CATALOG`）**：詳見下節 |
| `UC-02.recovered` | `passed` | `product-operator, research-supervisor, compliance-reviewer, member-a` | `GET 200, POST 200` | `UC-02.recovered-before.png`, `UC-02.recovered-after.png` | DEV-10 獨立系譜 `pantheon-model-portfolio-dev10`（先核准 `v3` 再匯入 `v4`），以 `member-a` 瀏覽器實查核准前／核准後／暫停後三點目錄清單（`resp.text()` + `AbortController`），驗證暫停 `v4` 後未回退至 `v3` |
| `UC-03.entry` | `passed` | `suitability-reviewer` | `GET 200` | `UC-03.entry-before.png`, `UC-03.entry-after.png` | 評估為 `適合`，畫面 `適合度評估 <id> ·` 等於 `start_ref` `records.upgrade.assessment`（`d023fc2d-0d14-4215-9dfb-a6fba45637bc`，含 `evaluation_version`、`rule_version`） |
| `UC-03.normal` | `passed` | `suitability-reviewer, member-a` | `GET 200` | `UC-03.normal-before.png`, `UC-03.normal-reviewer-compare.png`, `UC-03.normal-after.png` | F03 兩筆合格模型無勾選框；F10 由 `member-a` 勾選兩筆合計 `2400.00 TWD` |
| `UC-03.exception` | `not_run` | `suitability-reviewer` | `GET 200` | `UC-03.exception-before.png`, `UC-03.exception-after.png`, `UC-03.exception-historical-no-match.png` | 已於 F03 核對真實 M03 `not_suitable` 評估之當前無匹配與零候選（歷史無匹配截圖另存 `extra`）；因缺第三位獨立會員於 F10 實測全拒禁申辦，JS/Python 雙端維持誠實 `not_run`（歸屬更正：工具端可補，見 [DEV-9 README 第十三節](../ux4-uat-remaining-windows/README.md)） |
| `UC-03.return` | `passed` | `suitability-reviewer` | `GET 200, POST 200` | `UC-03.return-before.png`, `UC-03.return-after.png` | 請求釐清後顯示 `已登記釐清，補齊來源後可重新評估。`、按鈕停用，並核對表格 `需釐清 · 固定方案或上架版本待確認` 原因文字 |
| `UC-03.recovered` | `not_run` | `suitability-reviewer` | — | — | 管理端 F03／型錄無變更 `SyntheticMatchingInputs` 之入口；`matching/service.py _update` 在決策未變時維持冪等不建新 `evaluation_version`（無法產生 `> 11` 之新版），無法於畫面驗證「新版保留舊規則及釐清原因」 |
| `UC-04.entry` | `passed` | `member-a` | `GET 200` | `UC-04.entry-before.png`, `UC-04.entry-after.png` | 選擇兩項合資格模型合計 `2400.00 TWD`（含 `evaluation_version`、`matching_version`、`rule_version`、`offer_versions`） |
| `UC-04.normal` | `passed` | `member-a` | `GET 200` | `UC-04.normal-before.png`, `UC-04.normal-after.png` | 分查客簽已驗證、KYC/適合度/AML 通過、承接/生效/付款/權益分列（含 `application_version`、`evaluation_version`） |
| `UC-04.exception` | `passed` | `member-a` | `GET 200` | `UC-04.exception-before.png`, `UC-04.exception-after.png` | DEV-10 獨立延遲申請案以 `mode="unknown"` 執行付款，讀回確認 `legendflow.state == "unknown"`、`receipt == null` 且未覆寫原升級評估 |
| `UC-04.return` | `passed` | `member-a, contract-operator` | `GET 200, POST 200, POST 201, POST 422` | `UC-04.return-before.png`, `UC-04.return-withdrawn.png`, `UC-04.return-after.png` | 無效原契約 UUID 獲 422 提示保值；改正建草稿並撤回（`已放棄`／`已關閉`）；原契約維持 `effective`（含草稿與原契約版本） |
| `UC-04.recovered` | `passed` | `member-a` | `GET 200` | `UC-04.recovered-before.png`, `UC-04.recovered-after.png` | 重新查詢確認畫面 `synthetic-legendflow:<app_id>` 合成回執與 `ul[aria-label="申辦的模型"]` 恰 2 筆（`MODEL-SYN-01`、`model-b`）；註：`ProgressPanel.tsx` 未渲染 `legendflow.receipt.portfolio_refs` 與 `handoff_id`，該兩欄於收據 `api_only_*` 斷言比對畫面原選擇與預期 `handoff`（做法同 `UC-07.recovered`） |
| `UC-05.entry` | `passed` | `analyst` | `GET 200` | `UC-05.entry-before.png`, `UC-05.entry-after.png` | 展開前後持倉快照，核對事件 ID 與 payload SHA-256（含 `event_version`、`version`） |
| `UC-05.normal` | `passed` | `analyst` | `GET 200` | `UC-05.normal-before.png`, `UC-05.normal-after.png` | 搜尋 `model.event` 唯一 1 列，畫面時間線 `驗證收件` 計數為 `1` 筆（含 `event_version`、`version`） |
| `UC-05.exception` | `passed` | `analyst` | `GET 200` | `UC-05.exception-before.png`, `UC-05.exception-after.png` | `conflict.decision` 顯示 `異 hash 隔離中`、一般分析師無 `接手開案` 選項 |
| `UC-05.return` | `passed` | `analyst` | `GET 200, POST 200` | `UC-05.return-before.png`, `UC-05.return-after.png` | 待補證案退回來源後顯示 `已退回來源` 且時間線保留原因 |
| `UC-05.recovered` | `passed` | `research-supervisor` | `GET 200, POST 200` | `UC-05.recovered-before.png`, `UC-05.recovered-conflict-after.png`, `UC-05.recovered-reopen-header.png`, `UC-05.recovered-after.png` | 畫面核對衝突案「已確認原件」且不再顯示隔離（時間線含 `uc05_supervisor_retain_original`），以及退件案狀態「待選研究」（時間線含 `uc05_supervisor_reopen`） |
| `UC-06.entry` | `failed` | `analyst` | `GET 200` | `UC-06.entry-before.png`, `UC-06.entry-draft-row.png`, `UC-06.entry-after.png` | **產品缺陷（`M06-AGORA-REVIEW / UX4-RESEARCH`）**：詳見下節（原檔下載摘要與指派人皆相符，但佇列露出 13 筆未指派案件） |
| `UC-06.normal` | `passed` | `analyst` | `GET 200, POST 201` | `UC-06.normal-before.png`, `UC-06.normal-after.png` | 上傳 UTF-8 v1 稿，自畫面讀取 `來源 SHA-256` 與 `文件 SHA-256` 比對確認新舊摘要不同且畫面均完整可見 |
| `UC-06.exception` | `passed` | `analyst-reviewer` | `GET 200, POST 412` | `UC-06.exception-before.png`, `UC-06.exception-after.png` | 雙分頁保留舊 `If-Match: "1"`（自實際 412 請求標頭讀取）送審，實測 HTTP `412` 並顯示 `版次已更新，請重新核對後送出。` |
| `UC-06.return` | `passed` | `analyst-reviewer, analyst` | `GET 200, POST 201` | `UC-06.return-before.png`, `UC-06.return-v2-after.png`, `UC-06.return-after.png` | 退修 v1 後上傳修訂 v2 核對摘要不同，再於畫面選回 v1 展開證據核對 `待補正` 與 `uc06_return_for_revision` |
| `UC-06.recovered` | `failed` | `analyst-reviewer, compliance-reviewer, analyst` | `GET 200, GET 403, POST 201, POST 422` | `UC-06.recovered-before.png`, `UC-06.recovered-after.png` | **產品缺陷（`UX4-RESEARCH / M07`）**：詳見下節 |
| `UC-07.entry` | `passed` | `analyst` | `GET 200` | `UC-07.entry-before.png`, `UC-07.entry-after.png` | 預覽 `model.version` 精確雜湊與決策事件，已簽不可重簽 |
| `UC-07.normal` | `passed` | `service-agent, analyst-reviewer, delivery-operator` | `GET 200, GET 403` | `UC-07.normal-before.png`, `UC-07.normal-sign.png`, `UC-07.normal-after.png` | `/deliveries?publication=...` 與會員 ID 篩選後恰 1 列且 `已送達`（未知 0／失敗 0／停止 0），核對簽署頁內容與訊息包雜湊及停用簽署鈕 |
| `UC-07.exception` | `passed` | `compliance-reviewer, analyst-reviewer` | `GET 200, GET 404, POST 404` | `UC-07.exception-before.png`, `UC-07.exception-after.png` | **最後執行**：X6 查詢原簽一次撤權回 `404` 無殘留、重讀版本 `404`，分析覆核員歷史仍在 |
| `UC-07.return` | `passed` | `analyst-signer, service-agent` | `GET 200` | `UC-07.return-before.png`, `UC-07.return-after.png` | DEV-10 建立共用 `model` 案件並送出 `verification_result="failed"` 合成簽章回調，`analyst-signer` 讀回 HTTP 200 且完整分頁核對 0 筆發布 |
| `UC-07.recovered` | `passed` | `analyst-reviewer` | `GET 200` | `UC-07.recovered-before.png`, `UC-07.recovered-after.png` | 畫面核對簽署頁版號/內容雜湊/包摘要與版本列表目標列 `v2` `signed`（`aria-current="step"`）；註：`signature_id` 與 `signed_file_sha256` 畫面未渲染，僅於收據 `api_only_*` 斷言補充核對 |

## 固定受測版（`7253c900`）產品缺陷回報

本卡未修改任何產品碼，亦未放寬任何斷言。四項 `failed` 如下：

1. **`UC-01.return` — `UX4-PROFILE`**
   - 檔案：`apps/admin/src/features/customer_identity_application/LegendFlowRegistrationReceipt.tsx`
   - 失敗斷言：`POST /api/v1/legendflow/registrations/{id}/correction-requests` 回傳 `202`（含 `correction_request_id`）且原答案未覆寫，但畫面捨棄 `202` 回應，未顯示更正回執或 ID。
   - 後續 `dev` 修正提交：`2dadb61e`（`UX5-PROFILE-DEV`）／`b2431440`（`UX5-PROFILE-DEV-2`）。固定受測版仍記 `failed`。
2. **`UC-02.return` — `UX4-CATALOG`**
   - 檔案：`apps/admin/src/features/catalog/CatalogWorkbench.tsx`
   - 失敗斷言：`POST /api/v1/catalog/portfolios/{id}/reviews` 回傳 `200`（`listing_state=changes_requested`、`reason_code=source_or_description_correction`）且揭露版次保留，但畫面未顯示 `reviews` 紀錄或退修理由。
   - 後續 `dev` 修正提交：`8908fc66`（`UX5-CATALOG-DEV-3`）。固定受測版仍記 `failed`。
3. **`UC-06.entry` — `M06-AGORA-REVIEW / UX4-RESEARCH`**
   - 檔案：`apps/api/src/modules/agora_review/service.py`（`AgoraReviewService.list_review_cases` line 521–531）
   - 失敗斷言：預期「只見本人受派原稿」，但以 `analyst` 開啟 `/reviews` 顯示 18 筆案件，其中 13 筆非本人受派（全數為 `未指派`）。`list_review_cases` 僅依 `tenant_id` 過濾，未限制 `analyst` 僅見本人受派案件。
   - 後續 `dev` 修正狀態：**尚未修正**（截至 `dev`，`list_review_cases` 邏輯仍相同）。請 Supervisor 分派產品修復。
4. **`UC-06.recovered` — `UX4-RESEARCH / M07`**
   - 檔案：`apps/admin/src/screens/research.tsx`（`ReportVersionsScreen.freeze`）與 `apps/api/src/modules/report_signature/service.py`（`freeze_report_version` line 437 / 497）
   - 失敗斷言：`v3` 已獲專業與法遵雙覆核核准且「凍結此版本」按鈕已啟用，但點擊後送出 `required_review_ids: current.value.required_review_ids`（凍結前必為 `[]`），後端要求 `1–10` 筆而回傳 `HTTP 422`。
   - 後續 `dev` 修正狀態：**尚未修正**（截至 `dev` `0f73cebd`，`research.tsx:287-295` 與 `domain.py:186` 仍相同）。請 Supervisor 分派產品修復。

## 未執行範圍

| 項目 | 數量 | 狀態 |
| --- | ---: | --- |
| 其餘人工產品矩陣（非原型，159 − 35） | 124 | `not_run` |
| 原型導覽（`prototype: true`） | 231 | `not_run` |
| 合計未執行 | 355 | `not_run` |

## 本機檢查與離線核驗

```sh
node --check tools/ux4-uat-operations-windows/operations.mjs
node --test tools/ux4-uat-operations-windows/test_operations.mjs
python3 -B -c "import py_compile; py_compile.compile('tools/ux4-uat-operations-windows/run_operations.py', doraise=True)"
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux4-uat-operations-windows.yml', encoding='utf-8'))"
git diff --check
python3 -B scripts/check_public_repository.py
```

> 備註：工作樹預存未追蹤軟連結 `apps/admin/node_modules`（指向 canonical worktree 絕對路徑），非本卡變更；本卡 5 個核准檔案皆單獨通過 `check_public_repository.py` 規則檢查。

獨立審查者 `Claude2` 核驗 Commit A（`b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a` / Run `51960658094`，原件已放置於唯讀 `/tmp/ux4-dev7-round2-51960658094/evidence`）：

```sh
python3 -B tools/ux4-uat-operations-windows/run_operations.py \
  --verify /tmp/ux4-dev7-round2-51960658094/evidence \
  --sha256 28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551 \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc01-uc07 \
  --allow-item-failures
```

核對 `A..B` 差異僅含核准雙批次 README：

```sh
git diff --name-only b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a HEAD
```

測試負例（A 非祖先、SHA 格式錯誤、另有工具／workflow 變更、shallow clone、不一致紀錄等皆不得略過）：

```sh
node --test tools/ux4-uat-operations-windows/test_operations.mjs
python3 -B tools/ux4-uat-operations-windows/run_operations.py \
  --check-skip . \
  --head-sha <Commit B SHA> \
  --event-name pull_request \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc01-uc07
```

## UX4-UAT-DEV-10 隔離事件與前置資料補強（接回母卡 `UX4-UAT`）

任務 `UX4-UAT-DEV-10`（base `origin/dev` `287bdc8b`）在不修改凍結 `C=6d0f8743eeb086827dec7559f3f8f829a19edeec`、受測合併版 `M=7253c90065bbc2c5591360c4e25bb14255fe3efa`、母卡 `UX4-UAT`、產品碼、既有 6 項產品失敗與 231 項原型未執行結果的前提下，於 `tools/ux4-uat-operations-windows/` 補齊下列 6 筆項目的隔離合成事件／資料前置入口、嚴格讀回斷言與失敗反例驗證。**本卡不登錄母卡驗收（`operational_acceptance_sha` 與 `ux_v4_acceptance_report` 維持 `pending`）。**

完整 34 筆非原型未執行盤點（21 筆合成事件／前置資料 ＋ 13 筆產品缺口與 `origin/dev` 現況歸屬）見 [`tools/ux4-uat-remaining-windows/README.md`](../ux4-uat-remaining-windows/README.md)。

### 本工具涵蓋之 6 筆合成事件與前置資料

| 原始 ID | 類型 | 工具夾具入口與讀回斷言 | 因果與防誤通過邊界 |
| --- | --- | --- | --- |
| `UC-01.recovered` | 合成事件 | `prepare_dev10_operations_fixture` 透過正式 `POST /api/v1/webhooks/legendflow/registrations`（依 `service.py:853-896` 欄位：`event_id`、`verified_identity_proof_ref`、`answers_version` 字串、`answer_snapshot_asset_id`、`attachments`）重送 `records.registration[0]` v2 事件；`operations.mjs` 的 `verifyUc01ReplayReadback` 核對客戶數=1、前後 `customer_id`／`answers_version`／`answer_sha256` 一致 | `_validate_dev10_passed_causal_fields` 強制檢查 `registration_id`、`before_customer_id == after_customer_id`、`answers_version`；歷史 `not_run` 原件仍相容 |
| `UC-02.recovered` | 合成事件 | 改建獨立型錄系譜 `pantheon-model-portfolio-dev10`（不干擾 `001` 案）：先匯入並三段核准上架較舊 `v3`，再匯入待審 `v4`；`member-a` 瀏覽器 `fetch` 實查 `GET /api/v1/member/catalog/portfolios` 完成核准前／核准後／暫停後三點會員可見清單讀回（移除 `?? 3`／`?? null` 預填） | 強制檢查 `snapshot_version >= 3`、`paused_published_listing_version is None`、核准／暫停前後會員可見清單一致且不含退修／隔離版（拒 `['v2']`） |
| `UC-04.exception` | 合成事件 | `serve_operations_scenario` 透過 `prepare_catalog` wrapper 在固定 `manual_scenarios.upgrade` 之前先建立並接受延遲申請（`delayed_app` / `delayed_contract`），再於原交付快照完成後在 `prepare_dev10_operations_fixture` 暫切 `legendflow_subscriptions.mode="unknown"` 執行付款（`finally` 還原）；核對 `records["upgrade"]["assessment"]`、`application_id`、`customer_id` 未被改寫且與延遲案分離，並保留 US 市場限制與空選取狀態；`verifyUc04DelayedReadback` 核對 `legendflow.state == "unknown"`、`receipt == null` 且 DOM 無「已收到合成回執」 | 強制檢查 `delayed_app != records["upgrade"]["application_id"]`、`staff_match["assessment_ref"] == assessment["id"] == original["assessment"]`、`legendflow_state == "unknown"`；禁止以 `acknowledged` 冒充延遲或覆寫原升級評估 ID |
| `UC-03.exception` | 資料前置 | `_create_real_no_match_customer` 以正式 `POST /customers`、契約包、簽署、KYC 與 `suitability-reviewer` `POST /applications/{id}/suitability-assessments` 建立真實 M03 `not_suitable` `SuitabilityAssessment`（HTTP `200` 讀回，無 `_nm_read` monkeypatch）；`operations.mjs` 以 `matchUc03Current`、`verifyUc03NoMatchReadback` 與 `recordUc03NoMatch` 核對當前無查詢參數 GET 與 DOM 狀態／理由／評估版本／零候選列 | **F10 防誤通過與交接缺件**：`SyntheticAuthenticator` 僅有 `member-a`（甲）與 `member-b`（親帶），缺第三位獨立會員身分於 F10 `/applications` 驗證全拒禁申辦；JS（`validateEvidenceBundle`）與 Python（`_validate_dev10_passed_causal_fields`）兩端收據檢查一律拒絕將 `UC-03.exception` 標記為 `passed`（含缺旗標、`false`、`true` 或 `--allow-item-failures`），保留誠實 `not_run` 與移交缺件 |
| `UC-07.return` | 資料前置 | 改建共用 `model` 案件（`params={"portfolio_kind": "model"}`）產生待簽報告版本後，以 `signature-adapter` 送出 `verification_result="failed"` 合成回調（對齊凍結 `M=7253c900` `report_signature/service.py:672-700`，隔離與有效失敗皆回 `202` 且重開），並以 `analyst-signer` 驗證 `GET /report-versions/{rv_id}` 回 `200`；`checkUc07Readback` 與 `verifyUc07FailedSigNoPublication` 核對完整發布清單（`next_cursor === null`）、已簽模型正例對照、無 `signature_id` 及 0 筆發布 | 強制檢查 `callback_http_status == 202`、`callback_receipt_status == "accepted"`（拒 `"quarantined"`）、`event_id`／`receipt_id`、`callback_audit_reason == "provider_verification_failed"`、`state == "ready_to_sign"` 及 `publications_for_version == 0` |
| `UC-12.normal` | 資料前置 | 新增 **2** 筆 `occurred_at = now - 45d` 之 `SourceSignal`（`consent_granted=True`）並暫時回撥 `m10._clock`（`finally` 還原）執行 `crm_qa.generate(seeder, "S01")`，同時滿足 `denominator=2 > 0`（解鎖 `UC-12.normal`）與 `sample=2 < minimum_sample=3`（維持 `UC-12.exception` 之 `data_completeness="insufficient_sample"`、`success_rate=None`） | 不修改 `tools/ux4-uat-operations-uc08-14/`；僅在 `serve_operations_scenario()` 測試宿主內執行 |

### DEV-10 §0.7 離線與 in-process 驗證紀錄

- **Commit A（`a58304411116b9bf8ad1d9b8f643e1a3794b4d20`）代管 Windows Edge 三組同版原件**：
  - `DEV-7` Run [`52683251361`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251361)／1（收據 `537cc572ea66c95b845720db5702b5aa630024652ae38e63dd524c3a0e16883d`，artifact `18212542155`／`5493312` bytes）：`35 total / 29 passed / 4 failed / 2 not_run`（`77` PNGs／`58` unique，`collect` exit `1`，`--verify --allow-item-failures` exit `0`，嚴格 `--verify` exit `1`，錯版 `--runner-sha` exit `1`）。
  - `DEV-8` Run [`52683251130`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251130)／1（收據 `86fd5ac85696a501aab76e589c499805265e5671ecc165de7d043379fcacbc61`，artifact `18213575582`／`5118678` bytes）：`35 total / 32 passed / 1 failed / 2 not_run`（`81` PNGs／`72` unique，`collect` exit `1`，`UC-12.normal` 已通過切回 S01 後 DOM 讀回，`UC-08.return` 確定性通過）。
  - `DEV-9` Run [`52683251129`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52683251129)／1（收據 `37b12f67adb2a4ce0476db54adf9356ae5e9a2396e3c7dee1afc254b6b14465b`，artifact `18211948514`／`21683855` bytes）：`89 total / 70 passed / 1 failed / 18 not_run`（`302` PNGs／`246` unique，`784/784` HTTP 帶 `role`，`collect` exit `1`，`F11` 誠實 `not_run`）。
  - 390 列對帳合計（綁定 `--ops-runner-sha a58304411116b9bf8ad1d9b8f643e1a3794b4d20`、`--prototype-runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4`、`--batch` 原型 `18088075720`／`9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d`）：`131 passed / 6 failed / 22 非原型 not_run / 231 原型 not_run`（0 重複、0 缺漏；`operational_acceptance_eligible: false`、`acceptance: "pending"`）。
- **歷史 Commit A（`c2ee3738cff9b35e8ff79f2e1a4e73cae431d0a8`）保留**：`DEV-7` Run `52653033856`/1（`7bf114e1...5061`，`29/4/2`）、`DEV-8` Run `52653033886`/2（`c3efd252...3e9b`，`32/1/2`）、`DEV-9` Run `52653033875`/1（`1ea52d30...9439`，`71/1/17`）。
- **統一三批次 README-only skip 規則與回歸**：三組 `run_operations.py` 互相列入彼此 README，要求 Commit A 為 Commit B 直接父提交（`git rev-list --parents`）、非 README 變更不得略過、觸發批次 README 缺一不得略過、各組須綁定同一 Commit A 且收據摘要不得與前一版相同或跨組重複、並支援 `--receipt-sha256` 校驗。Commit B 綠燈僅代表 README-only 略過收證（不算通過），實測結果以 Commit A 原件為準。
- **離線與公開庫檢查**：`DEV-7 node` `38/38`、`DEV-8 node` `18/18`、`DEV-9 node` `82/82`、`DEV-9 python` `46 ran, OK (skipped=1)`（env-gated `UX4_R4_OPERATIONS_ZIP`），原型 `test_receipt.py` `14/14 OK`，`git diff --check` 乾淨；預存未追蹤軟連結 `apps/admin/node_modules` 未更動且未 stage。
- **原件核驗指令**：`python3 -B tools/ux4-uat-operations-windows/run_operations.py --verify <DEV-7 evidence> --sha256 537cc572ea66c95b845720db5702b5aa630024652ae38e63dd524c3a0e16883d --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa --uat-pr 120 --scope uc01-uc07 --runner-sha a58304411116b9bf8ad1d9b8f643e1a3794b4d20 --allow-item-failures`
- 執行環境限制：本 VM 禁啟產品伺服器、瀏覽器、Playwright 與 Docker Compose，故未在本機執行代管 Windows Edge `collect`。
- PR #738 `860d2cbc` 退修與 F03/F10 收據防護整合：依序套用回收七檔 `seven.patch`（SHA-256 `548c1524...cf3f7`）、`combined-uat/target-checks.patch`（UC-07 完整分頁與正例對照、UC-19 指定工作與回執綁定）、`uc03combo/ordering.patch` 與 `ownership-test.patch`（於 `prepare_catalog` 先完成延遲案申請與審查，不覆寫原升級評估 ID）、`order-guard`（DEV-7 JS F03/F10 查回與防誤通過）與 `receipt-guard`（DEV-7 Python `_validate_dev10_passed_causal_fields` 三行防護）；並將 `UC-03 Python` 4 項收據防護測試常態化加入 `test_operations.mjs`（移除 `UC03_PHASE` 環境變數分支）。
- `node --check` 與 `python3 -B -m py_compile`：涵蓋 DEV-7 / DEV-8 / DEV-9 工具與測試檔，全數通過，exit 0。
- PR #738 `535df3f4` Windows Edge 回歸修正：`ux4-uat-operations-windows`（Run `52644148046`）驗證 `UC-01.recovered`、`UC-02.recovered`、`UC-03.entry`、`UC-03.normal`、`UC-04.exception`、`UC-07.return` 均通過，`ux4-uat-operations-uc08-14-windows`（Run `52644148124`）達 `32 passed / 1 failed (UC-08.recovered) / 2 not_run (UC-10.recovered, UC-11.return)`；唯一操作回歸為 `UC-03.exception` 因歷史無匹配與當前無匹配兩段皆呼叫 `ctx.after()` 觸發 `EEXIST`。本輪改以 `hasNoMatchFixture` 分流將歷史無匹配存為 `ctx.extra("historical-no-match")`，僅保留一次 `ctx.after()` 並補結構與收據核驗測試。
- `node --test tools/ux4-uat-operations-windows/test_operations.mjs`：37/37 通過（0 fail / 0 skipped / 0 cancelled / 0 todo），exit 0（含新增 `UC-03.exception` `historical-no-match` 分流與收據核驗回歸）。
- `node --test tools/ux4-uat-operations-uc08-14/test_operations.mjs`：15/15 通過（0 fail / 0 skipped / 0 cancelled / 0 todo），exit 0（共用 `run_operations.py` 與歷史 `not_run` 相容回歸）。
- `parse_readme_evidence_record`：本檔既有 Commit A/B 原件表核對維持 `total=35, passed=25, failed=4, not_run=6`，exit 0。
- In-process FastAPI `TestClient`（凍結 `M=7253c900` + `C=6d0f8743`，`.venv/bin/python`，無 socket，exit 0）：
  - `UC-03` / `UC-04`：`records["upgrade"]` 於 `manual_scenarios.upgrade` 後與 `prepare_dev10_operations_fixture` 後完全一致（`upgrade_unchanged=true`、`match_ref_eq_orig=true`、`app_matches_orig=true`、`cust_matches=true`、`delayed_app_distinct=true`、`delayed_state="unknown"`）。
  - `uc03_no_match`：真實 M03 `not_suitable` 評估 `GET /suitability-assessments/{id}` 回 `200`、`state="no_match"`、`candidates_count=0`、`f10_member_persona_available=false`。
  - `uc07_failed_sig`：`analyst-signer` `GET /report-versions/{rv_id}` 回 `200`、`signature_id=null`、`callback_status="failed"`、`publications_for_version=0`。
  - `uc12_mature_s01`：`source="S01"`、`rule_number=1`、`month="2026-11"`、`sample=2`、`denominator=2`、`success_rate=null`、`data_completeness="insufficient_sample"`、`mature_count=1`。
- **PR `#738`（`d64b6a25` / Commit A `c2ee3738` → 中繼 `bf4993d7`..`0cfb1731` → 新 Commit A `a5830441`）Codex 獨審 §0.7 退修（DEV-7 範圍）**：
  - Findings 1–3 & 7：`verify_bundle` 與 `run_cli --verify` 強制綁定 40-hex `runner_sha`（不再誤傳錯版）；JS/Python 雙端新增 `validateDev10PassedItem`／`_validate_dev10_passed_causal_fields`，拒收缺操作／無關點擊之 `UC-01.recovered`（改 `body.id` 與 `/api/v1/customers/{id}/360` 讀回）、`UC-02.recovered`（獨立 `v3`/`v4` 系譜、`member-a` 三點目錄實查、`resp.text()` + `AbortController` 消弭 1200s 逾時）、`UC-04.exception`（實測 DOM「待查原回執」納入待確認規則，仍拒「已完成」字樣）、`UC-07.return`（M07 `m07.receive_analyst_signature` 拒收稽核理由過濾，拒 `quarantined`）、`UC-12.normal`（已取得 D8 `operations.mjs` 授權並完成切回 S01 後 DOM 讀回），並保留 `UC-03.exception` F10 防誤通過；`serve_operations_scenario` 延後 `M09` `channel_send.seed_accepted` 至 DEV-10 `world.tick()` 後消除 `UC-08.return` 競態。
  - 離線驗證：`DEV-7 node --test` **`38/38`**、`DEV-8 node --test` **`18/18`**、`DEV-9 node --test` **`82/82`**、`DEV-9 test_receipt.py` **`46 ran, OK (skipped=1)`**；新同版 Commit A `a5830441` Windows Edge 三組與正式 390 列對帳全數完成（`131 passed / 6 failed / 22 非原型 not_run / 231 原型 not_run`，0 重複、0 缺漏，0 `operation` 失敗）。
  - 中繼除錯記錄保留：`bf4993d7`（`52670459219` `m07.` 稽核前綴）、`af1297f9`（`52673727900` `str / str`）、`3ee397dc`（`52674883880` `state` vs `status`）、`f430c1b8`（`52676490890` `provider_verification_failed` 尾隨 `None`）、`2d737eed`（`52677498639` `UC-01` `body.id`、`UC-04` `待查原回執`、`UC-02` `fetch` body 未消費逾時）、`ab1d319b`（`52681495013` `/360` 驗證路徑、`52681495007` `UC-08.return` `world.tick()` 競態）、`0cfb1731`（`52682467326` `test_receipt.py:1093` 模擬 `/360`）。
- **`a5830441` 之後的修正**：分支 `claude/ux4-uat-dev-10` 收緊了共用驗證器，並調整 DEV-9 收證動作。逐項重現、尚未取得的同版 Edge 原件與離線結果見 [DEV-9 README 第五節](../ux4-uat-remaining-windows/README.md)。
- **`bd73acb5` 同版原件（前版紀錄）**：DEV-7 `29/4/2`、DEV-8 `32/1/2`、DEV-9 `70/1/18`，三份 ZIP 與收據摘要均已核對。上方 `a5830441` 條目是更早的前版紀錄。21 筆逐案結果、圖像核對限制與 390 列對帳見 [DEV-9 README 第七節](../ux4-uat-remaining-windows/README.md)。
- **PR `#749` 退修（`6fb02c90` → `df149b91`）**：`UC-01.recovered`、`UC-02.recovered`、`UC-04.exception`、`UC-07.return` 及對照案 `UC-01.entry`、`UC-02.exception`、`UC-02.normal`、`UC-04.normal`，JS 與 Python 兩端都核對完整步驟、請求順序、輸入與實測值。留有缺件說明、含 5xx 或實測狀態碼不符的項目不得通過。`UC-03.exception` 維持未執行時，須保留 F03 兩位客戶的原始 ID、查詢步驟與畫面讀回。`bd73acb5` 的 DEV-7 原件仍通過新驗證器。新版同版原件結果見下一條與 [DEV-9 README 第八、九節](../ux4-uat-remaining-windows/README.md)。
- **`df149b91` 同版原件（前版紀錄）**：Run `52785023808`／1、artifact `18255821237`（ZIP SHA-256 `384dde250ac1ae3c667be67c561d65b9314dd16f59558554d8c8c8996e3ffd22`、收據 `89bf2bb5c56c426f7f00f6c71c4e2a0309bd94a357b9671a501627b3add55cac`），`29/4/2`，嚴格驗證退出 `1`、完整性驗證退出 `0`；54 項實件反例、雙向混版反例與 Node `40/40` 詳見 [DEV-9 README 第九節](../ux4-uat-remaining-windows/README.md)。
- **`423bc564` 同版原件與本輪修正**：Run `52864996249`／1、artifact `18287818136`，`29/4/2`，三份摘要、4 項失敗原因與對帳見 [DEV-9 README 第十二節](../ux4-uat-remaining-windows/README.md)。`UC-01` 至 `UC-14` 沒有專屬契約的通過案，改由 `operations.mjs` 的 `PASSED_OPERATIONS` 固定步驟、請求、斷言與原始 ID，JS 與 Python 讀同一份。`UC-03.recovered` 在 `M` 沒有可完成的操作，不得標成通過。修正後的同版原件未收，上方主表仍是 `f39033d3`。
- **`f39033d3` 同版原件（目前正式紀錄）**：修正 `#749` 六組退修（`manual_matrix.json` metadata 綁定、`UC-07.return` 雙控制項綁定與拒借 `UC-07.exception`、UUID 兩兩相異、`UC-02` `evidence_ref` 與動作序列、`UC-01.entry`/`UC-02.exception`/`UC-02.normal`/`UC-04.normal`/`UC-07.entry`/`UC-07.normal` 完整斷言、`UC-03.exception` JS/Python 統一判決含角色／截圖／metrics 200／reason label）。Run `52833891109`／1、artifact `18275398413`（ZIP `5531996` bytes、SHA-256 `b36f7ffbb385a613947798271eece78fa482729bcce34a9d708cdf8a977485f2`、收據 `0fd6a8392075d768536e8c42eee74e653a0bd892d357fcd24ccdfac66552d9dd`），`29/4/2`，`77` PNG（`58` unique），嚴格驗證退出 `1`、完整性驗證退出 `0`、錯版 `--runner-sha` 退出 `1`。詳見 [DEV-9 README 第十一節](../ux4-uat-remaining-windows/README.md)。
- **`3bf6e217` 同版原件（前版紀錄）**：僅移除 `operations.mjs:704` 行尾空白（修正 `quick-checks` Run `52793479992` `whitespace exit=2`）。Run `52810448418`／1、artifact `18264458820`（ZIP `5518012` bytes、SHA-256 `cec1b66b274f75f0f70a1703a5ace59d31b8e11ab40f284ada858e60b2538919`、收據 `c6c738d5bfc5e8a5954d29d2431b8fcffe9ca1e815b42f7e5dfe5e1ec3695b0a`），`29/4/2`，`77` PNG（`58` unique），嚴格驗證退出 `1`、完整性驗證退出 `0`。詳見 [DEV-9 README 第十節](../ux4-uat-remaining-windows/README.md)。
- **`ebfdeac6` 狀態與 `UC-03.exception` 歸屬更正**：Run `52892454120`／1 的原件尚未取得，日誌為 `29/4/2`，不能當成核驗結果。`UC-03.exception` 不需改共用種子，工具端加裝該客戶的合成身分後，F10 會拒絕選模型與申辦。這是本卡待補的工具缺口，重現與修正清單見 [DEV-9 README 第十三節](../ux4-uat-remaining-windows/README.md)。
