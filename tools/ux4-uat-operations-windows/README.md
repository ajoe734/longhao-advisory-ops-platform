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
> - **Commit A（`58f66970c93fe7e4e286c913d557581d01aa4c4d`）**：含 `.github/workflows/ux4-uat-operations-windows.yml`、`run_operations.py` 與 `test_operations.mjs`，實際在代管 Windows Edge 執行 UC-01 至 UC-07 共 35 項。因 4 項已確認產品缺陷 `failed`，Commit A 的收證工作維持 **失敗／紅燈（`collect` 退出碼 `1`）** 並上傳完整原件。
> - **Commit B（本 README-only 紀錄提交）**：僅修改本檔 `tools/ux4-uat-operations-windows/README.md`，記錄 Commit A 的完整 SHA、run、attempt、收據摘要、35 項結果與失敗項對應原產品卡。workflow 先以 PR head 完整歷史核對「A 為 head 祖先」且「`A..head` 差異僅含本檔」，兩者都成立才略過重複收證並在執行摘要明示 Commit A 失敗結果；**略過不算通過**。

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `58f66970c93fe7e4e286c913d557581d01aa4c4d` |
| Run／attempt | [51796869132](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51796869132)／1 |
| 主控台 Operations Receipt SHA-256 | `7ecd51ac4aa4023404ab698bf76e09d8d04b037bd770a9454ce97960d6aad74e` |
| `records.json` SHA-256 | `4d99feaf526727af39d004710463107f6fbbb6f5b46a0b8a0dcb840f15dbcf2e` |
| `matrix_sha256`／`operations_sha256` | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`／`1c00ca0e133f4f097da9f1b7c5c0098c375c3ffb47017d36250cd6f889f12498` |
| 產物 | `ux4-uat-operations-windows-51796869132-1`（ID `17853149011`，大小 `4750624` bytes，保留至 `2027-03-25T14:05:15Z`，壓縮檔 SHA-256 `3be2523e5c521a4324ce73d4a8e84a4ce89087ede2b111419a946fd14214424c`，共 68 張 PNG） |
| 35 項結果統計 | **`passed: 25`、`failed: 4`、`not_run: 6`** |
| 離線核驗（代管與本機） | `--verify --allow-item-failures` 退出 `0`；`images_verified: 68`、`visual_review_required: true`、`acceptance: "pending"` |
| `collect` 退出碼 | `1`（因 4 項產品缺陷 `failed`，依規工作失敗但仍上傳全部原件並續跑不受影響項目） |

> 前序基準：拆分 Commit A／B 前，已先下載並離線核驗 `130afae4997edc01e57815803f536f0a4ca6663a` 的 Run [`51788556931`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51788556931)／1（收據 `4dee5107aea412fb98a74714c1a479cb6fa11430fb71287823618ce4c13243dc`、`68` PNG、`passed: 25`／`failed: 4`／`not_run: 6`），確認 35 個 ID 齊全、verify 通過且 F1–F6 皆已修正。本輪 Commit A（`58f66970` / Run `51796869132`）未修改 `operations.mjs`，完整重跑結果與前序一致。

## 獨審退修 F1–F6 對照（舊版 `87b9ceb5` / Run `51774300992` → 現行 Commit A `58f66970` / Run `51796869132`）

| 編號 | 問題摘要 | 修改位置／symbol | 舊版結果（`87b9ceb5` / Run `51774300992`） | 現行結果（`58f66970` / Run `51796869132`） |
| --- | --- | --- | --- | --- |
| F1 | `UC-03.recovered` 放寬斷言（`>=`） | `operations.mjs` `UC-03.recovered` | `passed`（`previous=7, new=7`，無新版） | 恢復嚴格語意，不再放寬斷言；因無畫面入口可改 `SyntheticMatchingInputs` 使 `matching/service.py _update` 建新版，改記 `not_run` 並明列缺件 |
| F2 | 多項僅靠 API JSON 斷言，未核對畫面 | `operations.mjs` `UC-05.normal`、`UC-05.recovered`、`UC-06.entry`、`UC-06.return`、`UC-07.normal`、`UC-07.recovered` | `passed`（未查 DOM／忽略佇列越界與唯一發布） | `UC-05.normal` 由畫面時間線計數 `驗證收件=1`；`UC-05.recovered` 核對衝突案「已確認原件」且去隔離及退件案「待選研究」＋時間線原因；`UC-06.return` 畫面選回 v1 核對「待補正」與 `uc06_return_for_revision` 及 v2 摘要；`UC-07.normal` 以 `/deliveries?publication=...` 核對恰 1 列且 `已送達`；`UC-07.recovered` 核對簽署頁版號/包摘要與版本列表目標列 `v2 signed`，並明列 `signature_id`/`signed_file_sha256` 為畫面未顯示之 API 補充核對；`UC-06.entry` 實測 17 筆中 13 筆非本人受派（13 筆未指派），改記 `failed`（`M06-AGORA-REVIEW / UX4-RESEARCH`） |
| F3 | `after` 關鍵內容在視窗外 | `operations.mjs` `ensureVisibleInViewport` / `assertInViewport` + `extra` | 關鍵內容在畫面外 | 全數捲入視窗並斷言可見後截圖；跨頁／雙案以 `extra` 分拍（共 68 張 PNG），前序 Run `51788556931` 已逐張抽檢確認關鍵文字與列皆清晰可見 |
| F4 | `UC-06.exception` `stale_etag` 值誤用工作區 ETag `"4"` | `operations.mjs` `UC-06.exception` | `stale_etag: "\"4\""`（上傳回應標頭） | 改從實際 HTTP `412` 請求標頭讀取 `If-Match`，收據實測為 `stale_etag: "\"1\""`、`stale_version: 1` |
| F5 | 7 項 `passed` 缺原件版本且未於 verify 強制 | `run_operations.py` `_has_original_version`、`operations.mjs` `hasOriginalVersion`、`test_operations.mjs` | 無強制檢核，`UC-04.*`、`UC-05.normal/recovered`、`UC-06.entry` 缺版本 | 補齊所有 `passed` 原件版本（排除 `*_version_id` UUID）；verify 與 JS 驗證器皆拒絕缺版本之 `passed`，新增 5 個負例斷言，`node --test`（含 README-only skip 負例）18/18 通過 |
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
| `UC-03.entry` | `passed` | `suitability-reviewer` | `GET 200` | `UC-03.entry-before.png`, `UC-03.entry-after.png` | 評估為 `適合` 且與客戶評估 ID 相符（已捲入視窗顯示評估 ID 與規則版） |
| `UC-03.normal` | `passed` | `suitability-reviewer, member-a` | `GET 200` | `UC-03.normal-before.png`, `UC-03.normal-reviewer-compare.png`, `UC-03.normal-after.png` | F03 兩筆合格模型無勾選框；F10 由 `member-a` 勾選兩筆合計 `2400.00 TWD` |
| `UC-03.exception` | `not_run` | `suitability-reviewer` | `GET 200` | `UC-03.exception-before.png`, `UC-03.exception-after.png` | 已核對目前第 7 次跨境排除與歷次評估第 5 次「無匹配」（`no_eligible_listing`／「目前沒有可推薦的組合」，0 候選列）；但該會員當前第 7 次為「符合資格」，F10 僅讀當前匹配狀態，同環境無當前 `no_match / suitability_denied` 會員可驗「全拒時不得申辦」 |
| `UC-03.return` | `passed` | `suitability-reviewer` | `GET 200, POST 200` | `UC-03.return-before.png`, `UC-03.return-after.png` | 請求釐清後顯示 `已登記釐清，補齊來源後可重新評估。` 且按鈕停用 |
| `UC-03.recovered` | `not_run` | `suitability-reviewer` | — | — | 管理端 F03／型錄無變更 `SyntheticMatchingInputs` 之入口；`matching/service.py _update` 在決策未變時維持冪等不建新 `evaluation_version`（無法產生 `> 7` 之新版），無法於畫面驗證「新版保留舊規則及釐清原因」 |
| `UC-04.entry` | `passed` | `member-a` | `GET 200` | `UC-04.entry-before.png`, `UC-04.entry-after.png` | 選擇兩項合資格模型合計 `2400.00 TWD`（含 `evaluation_version`、`matching_version`、`rule_version`、`offer_versions`） |
| `UC-04.normal` | `passed` | `member-a` | `GET 200` | `UC-04.normal-before.png`, `UC-04.normal-after.png` | 分查客簽已驗證、KYC/適合度/AML 通過、承接/生效/付款/權益分列（含 `application_version`、`evaluation_version`） |
| `UC-04.exception` | `not_run` | `member-a` | — | — | 同一合成環境 `upgrade` 已同步完成（`acknowledged`），管理端無注入同步延遲控制入口 |
| `UC-04.return` | `passed` | `member-a, contract-operator` | `GET 200, POST 200, POST 201, POST 422` | `UC-04.return-before.png`, `UC-04.return-withdrawn.png`, `UC-04.return-after.png` | 無效原契約 UUID 獲 422 提示保值；改正建草稿並撤回（`已放棄`／`已關閉`）；原契約維持 `effective`（含草稿與原契約版本） |
| `UC-04.recovered` | `passed` | `member-a` | `GET 200` | `UC-04.recovered-before.png`, `UC-04.recovered-after.png` | 重新查詢確認 `synthetic-legendflow:<app_id>` 兩模型與原 `handoff` 一致（含 `application_version`、`evaluation_version`） |
| `UC-05.entry` | `passed` | `analyst` | `GET 200` | `UC-05.entry-before.png`, `UC-05.entry-after.png` | 展開前後持倉快照，核對事件 ID 與 payload SHA-256（含 `event_version`、`version`） |
| `UC-05.normal` | `passed` | `analyst` | `GET 200` | `UC-05.normal-before.png`, `UC-05.normal-after.png` | 搜尋 `model.event` 唯一 1 列，畫面時間線 `驗證收件` 計數為 `1` 筆（含 `event_version`、`version`） |
| `UC-05.exception` | `passed` | `analyst` | `GET 200` | `UC-05.exception-before.png`, `UC-05.exception-after.png` | `conflict.decision` 顯示 `異 hash 隔離中`、一般分析師無 `接手開案` 選項 |
| `UC-05.return` | `passed` | `analyst` | `GET 200, POST 200` | `UC-05.return-before.png`, `UC-05.return-after.png` | 待補證案退回來源後顯示 `已退回來源` 且時間線保留原因 |
| `UC-05.recovered` | `passed` | `research-supervisor` | `GET 200, POST 200` | `UC-05.recovered-before.png`, `UC-05.recovered-conflict-after.png`, `UC-05.recovered-reopen-header.png`, `UC-05.recovered-after.png` | 畫面核對衝突案「已確認原件」且不再顯示隔離（時間線含 `uc05_supervisor_retain_original`），以及退件案狀態「待選研究」（時間線含 `uc05_supervisor_reopen`） |
| `UC-06.entry` | `failed` | `analyst` | `GET 200` | `UC-06.entry-before.png`, `UC-06.entry-draft-row.png`, `UC-06.entry-after.png` | **產品缺陷（`M06-AGORA-REVIEW / UX4-RESEARCH`）**：詳見下節（原檔下載摘要與指派人皆相符，但佇列露出 13 筆未指派案件） |
| `UC-06.normal` | `passed` | `analyst` | `GET 200, POST 201` | `UC-06.normal-before.png`, `UC-06.normal-after.png` | 上傳 UTF-8 v1 稿，新舊檔 SHA-256 不同且畫面可見完整摘要 |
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

獨立審查者 `Claude2` 核驗 Commit A（`58f66970c93fe7e4e286c913d557581d01aa4c4d` / Run `51796869132`）下載原件：

```sh
python3 -B tools/ux4-uat-operations-windows/run_operations.py \
  --verify <下載目錄>/evidence \
  --sha256 7ecd51ac4aa4023404ab698bf76e09d8d04b037bd770a9454ce97960d6aad74e \
  --candidate-sha 6d0f8743eeb086827dec7559f3f8f829a19edeec \
  --product-sha 7253c90065bbc2c5591360c4e25bb14255fe3efa \
  --uat-pr 120 \
  --scope uc01-uc07 \
  --allow-item-failures
```

核對 `A..B` 差異僅含本檔：

```sh
git diff --name-only 58f66970c93fe7e4e286c913d557581d01aa4c4d HEAD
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
