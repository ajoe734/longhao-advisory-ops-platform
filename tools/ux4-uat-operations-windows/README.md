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
> - **Commit A（`b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a`）**：因應 `UX4-UAT-DEV-8`（PR `#594`）共用重構 `tools/ux4-uat-operations-windows/{operations.mjs,run_operations.py,test_operations.mjs}` 與第 2 輪修復，於代管 Windows Edge 重新完整執行 UC-01 至 UC-07 共 35 項（Run `51960658094`／attempt 1）。結果與 DEV-7 基準（`ff055e5a` / Run `51824306556`、`b9e3e118` / Run `51887142393`、`d397fcad` / Run `51958178273`）完全一致，工具回歸 `0` 項；因受測固定產品版 `7253c900` 的 4 項已知產品缺陷 `failed`，Commit A 的收證工作維持 **失敗／紅燈（`collect` 退出碼 `1`）** 並上傳完整原件（68 張 PNG）。
> - **Commit B（本雙批次 README-only 紀錄提交）**：僅修改 `tools/ux4-uat-operations-windows/README.md` 與 `tools/ux4-uat-operations-uc08-14/README.md`（符合 `sibling_readme_rel_paths` 雙批次規則），記錄 Commit A 的完整 SHA、run、attempt、收據摘要、records／operations 摘要、產物資訊、35 項結果與 DEV-7 歷史對照。workflow 先以 PR head 完整歷史核對「A 為 head 祖先」且「`A..head` 差異僅含核准批次 README（必含本檔）」，兩者都成立才略過重複收證並在執行摘要明示 Commit A 失敗結果；**這是略過重複收證，略過不算通過**。

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `b3dd6ad6681ef79c7e10c53e2c7d1eb083fc3e9a` |
| Run／attempt | [51960658094](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51960658094)／1 |
| 主控台 Operations Receipt SHA-256 | `28788a2f533604ad202432e4693ab598c4ddeb10bc961ac25a0352e571724551` |
| `records.json` SHA-256 | `a30f33e6f20d49943db726a61a045c47a15f61ea5fa4b3938374618ff978ff70` |
| `matrix_sha256`／`operations_sha256` | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`／`eb8feb9bb70d4cbf7c4c0bf3c69f396dbb4ccf5399ac80a0a59cbd24a9312548` |
| 產物 | `ux4-uat-operations-windows-51960658094-1`（ID `17916857906`，大小 `4739867` bytes，保留至 `2027-03-26T14:23:18Z`，壓縮檔 SHA-256 `9b9e23f82415ebb9bc8e07fff3ba43a29236f91fe1e7aee6dfb37d753bfeb240`，共 68 張 PNG；原件已放置於唯讀 `/tmp/ux4-dev7-round2-51960658094/evidence`） |
| 35 項結果統計 | **`passed: 25`、`failed: 4`、`not_run: 6`** |
| 離線核驗（代管與本機） | `--verify --allow-item-failures` 退出 `0`；不加旗標嚴格 `--verify` 退出 `1`；`images_verified: 68`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `1`（因 4 項產品缺陷 `failed`，依規工作失敗但仍上傳全部原件並續跑不受影響項目） |

> DEV-7 歷史對照：PR `#582` 合併版 `f0afa814c3c126582f1f51cd5dd8f828d31e45b4`（Commit A `ff055e5a3573f5cf0f85d899da61beb8a3ca6118` / Run [`51824306556`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51824306556)／1，收據 `f9330dc2fb9d4d63f28f53781a0c0b9fb74b7649a1ac99b0ba8ae34ecf98e472`，`25/4/6`）；第 1 輪共用重構重跑 `b9e3e118` / Run [`51887142393`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51887142393)／1（收據 `9337ce0b84717b79416d5e85e8e23e96ec70b0a417d2b3b0cca4688f724ed397`，`25/4/6`）；第 2 輪前次 `d397fcad` / Run [`51958178273`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51958178273)／1（收據 `c5d70ddbbf2de916126d31ab50d3dad434c496dfc879b60aa8e67e15dbfc9987`，`25/4/6`）。與本輪 `b3dd6ad6` / Run `51960658094` 逐項比對：35 項狀態差異 `0` 項、缺陷分類／產品卡差異 `0` 項、工具回歸 `0` 項。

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
| `UC-01.recovered` | `not_run` | `cms-operator` | — | — | 管理端 F13 無 LegendFlow 註冊事件重送（webhook replay）操作介面；`POST /webhooks/legendflow/registrations` 為外部 `legendflow-adapter` 入口 |
| `UC-02.entry` | `passed` | `product-operator` | `GET 200` | `UC-02.entry-before.png`, `UC-02.entry-after.png` | 展開快照 v2 來源、風險、已驗證績效、揭露版次與來源引用 |
| `UC-02.normal` | `passed` | `product-operator, research-supervisor, compliance-reviewer` | `GET 200, POST 200` | `UC-02.normal-before.png`, `UC-02.normal-after.png` | 依序產品、研究、法遵三段核准，中間維持 `尚未上架`，終態 `已核准上架 v2` |
| `UC-02.exception` | `passed` | `product-operator` | `GET 200` | `UC-02.exception-before.png`, `UC-02.exception-after.png` | 快照 v1 為 `來源／績效隔離`、`performance_not_verified`、`尚未上架`、無操作鈕 |
| `UC-02.return` | `failed` | `compliance-reviewer` | `GET 200, POST 200` | `UC-02.return-before.png`, `UC-02.return-after.png` | **產品缺陷（`UX4-CATALOG`）**：詳見下節 |
| `UC-02.recovered` | `not_run` | `product-operator` | — | — | 同一合成環境僅預置 v1（隔離）與 v2（已退修），F02 無 Pantheon 新版 snapshot（v3）intake 入口，亦無前版已上架基準驗證暫停不回舊版 |
| `UC-03.entry` | `passed` | `suitability-reviewer` | `GET 200` | `UC-03.entry-before.png`, `UC-03.entry-after.png` | 評估為 `適合`，畫面 `適合度評估 <id> ·` 等於 `start_ref` `records.upgrade.assessment`（`85683e2b-69ac-4de1-8613-7ecc83240597`，含 `evaluation_version`、`rule_version`） |
| `UC-03.normal` | `passed` | `suitability-reviewer, member-a` | `GET 200` | `UC-03.normal-before.png`, `UC-03.normal-reviewer-compare.png`, `UC-03.normal-after.png` | F03 兩筆合格模型無勾選框；F10 由 `member-a` 勾選兩筆合計 `2400.00 TWD` |
| `UC-03.exception` | `not_run` | `suitability-reviewer` | `GET 200` | `UC-03.exception-before.png`, `UC-03.exception-after.png` | 已核對目前第 7 次跨境排除與歷次評估第 5 次「無匹配」（`no_eligible_listing`／「目前沒有可推薦的組合」，0 候選列）；但該會員當前第 7 次為「符合資格」，F10 僅讀當前匹配狀態，同環境無當前 `no_match / suitability_denied` 會員可驗「全拒時不得申辦」 |
| `UC-03.return` | `passed` | `suitability-reviewer` | `GET 200, POST 200` | `UC-03.return-before.png`, `UC-03.return-after.png` | 請求釐清後顯示 `已登記釐清，補齊來源後可重新評估。`、按鈕停用，並核對表格 `需釐清 · 固定方案或上架版本待確認` 原因文字 |
| `UC-03.recovered` | `not_run` | `suitability-reviewer` | — | — | 管理端 F03／型錄無變更 `SyntheticMatchingInputs` 之入口；`matching/service.py _update` 在決策未變時維持冪等不建新 `evaluation_version`（無法產生 `> 7` 之新版），無法於畫面驗證「新版保留舊規則及釐清原因」 |
| `UC-04.entry` | `passed` | `member-a` | `GET 200` | `UC-04.entry-before.png`, `UC-04.entry-after.png` | 選擇兩項合資格模型合計 `2400.00 TWD`（含 `evaluation_version`、`matching_version`、`rule_version`、`offer_versions`） |
| `UC-04.normal` | `passed` | `member-a` | `GET 200` | `UC-04.normal-before.png`, `UC-04.normal-after.png` | 分查客簽已驗證、KYC/適合度/AML 通過、承接/生效/付款/權益分列（含 `application_version`、`evaluation_version`） |
| `UC-04.exception` | `not_run` | `member-a` | — | — | 同一合成環境 `upgrade` 已同步完成（`acknowledged`），管理端無注入同步延遲控制入口 |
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
| `UC-07.return` | `not_run` | `analyst-signer` | — | — | 本合成環境未預置未簽版之取消簽署／簽署失敗案件（依規不得推定通過） |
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
   - 失敗斷言：預期「只見本人受派原稿」，但以 `analyst` 開啟 `/reviews` 顯示 17 筆案件，其中 13 筆非本人受派（全數為 `未指派`）。`list_review_cases` 僅依 `tenant_id` 過濾，未限制 `analyst` 僅見本人受派案件。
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
