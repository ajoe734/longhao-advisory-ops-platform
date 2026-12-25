# UX5-PROFILE　網站資料核對、更正與客戶 360 驗收對照

依 [工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)、[UC_01.txt](../../../docs/ux-v5/text/UC_01.txt) 與 [S00.2](../../../docs/ux-v5/text/S00_2.txt)、[S01.1](../../../docs/ux-v5/text/S01_1.txt)、[S01.2](../../../docs/ux-v5/text/S01_2.txt)。以已合併的 UX4-PROFILE、UX5-PROFILE-DEV 至 DEV-13 為基礎，只補差異。缺口編號沿用 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)。

**DEV-11 列出的 24 項缺口都已修正，測試中沒有預期失敗。** 還不能視為正式驗收完成，見[未驗與限制](#未驗與限制)。

## 退修對照

獨審 `6cc87a1cc39165c59887ae0301370acf47818f25` 退回 4 項。新案例先放進該版的獨立匯出目錄執行，確認因缺陷失敗，再於修正版執行。測試名稱省略 `test_`。

| 退修項目 | 修正位置與做法 | `6cc87a1c` 的結果 | 修正版的證據 |
| --- | --- | --- | --- |
| F1 未核對的新版仍可完成公司承接 | [repository.py](../../../apps/api/src/modules/customer_identity_application/repository.py) `StoreState.kyc_status`：M03 的決定原樣保存；客戶最新收件未核對時，對外的 KYC 條件一律是 `refresh_required`。M01 申辦、M02 投影與 360 標示共用同一判斷，`service.py` `_following_check` 在條件改變時更新申辦版本並發事件 | 先改版、後核准：公司承接成功，契約成立。先核准、後改版：核對新版後仍不能恢復 | `c_n01_only_the_checked_latest_version_reaches_company_acceptance`（兩種順序，走完正式 seed 命令至承接）、`c_n01_every_unchecked_receipt_holds_an_application_in_progress`（同步失敗、雜湊不符、更正未結、已核對版本再提更正、主檔合併）；PG `an_accepted_version_is_final_and_only_the_checked_one_lets_an_approval_count` |
| F2 同步調查跨版後卡死 | `service.py` `_hand_over_investigation`：新版到達時，舊調查以 `superseded` 結束、不作結論；新版仍有同步問題時，自動以新事件與檔案接續一筆 | 調查停在舊版，新版沒有可執行的操作 | `b_e02_an_investigation_continues_on_the_version_that_replaced_it`（同步失敗→缺檔、缺檔→缺檔，走到更正要求）、`b_e01_an_investigation_ends_when_the_customer_reopens_the_registration`；PG `an_investigation_is_handed_over_to_the_next_version`；畫面 9 |
| F3 雜湊不符時指示矛盾、按鈕無作用 | `service.py` `_in_question` 為唯一判斷，缺檔、雜湊與大小不符在確認源檔損壞前都不得索件。`LegendFlowRegistrationReceipt.tsx` `sourceIssue` 採同一規則；沒有更正抽屜時，`RegistrationReview.tsx` 停用「帶入更正要求」並說明原因 | 更正要求回 202 並通知客戶；按鈕可按但沒有反應 | `b_n01_a_copy_that_differs_is_investigated_before_the_customer_is_asked`（三種不符）；畫面 6、7、8、10 |
| F4 同版結論三處不一致 | **已核對的版本不能撤回**，命令、操作清單與唯一索引一致。事後疑點改提更正要求，申辦隨即暫停承接 | 核對後仍可記錄不接受（201） | `a_n01_a_person_concludes_on_the_version_they_read`、`a_n01_later_doubt_about_a_checked_version_becomes_a_correction`；PG 同 F1；畫面 1 |

UC-01-C 的案例改用可讀、雜湊相符但答案互相矛盾的原件。

產品碼的修正在 `88545501`（F1、F2 及 F3、F4 的命令判斷）與 `315c0dab`（契約、畫面、資料表提案與回歸案例）。各項可單獨執行，環境變數同[驗證](#驗證)：

```bash
M01=tests/modules/customer_identity_application
python -m pytest -q -p no:cacheprovider $M01 -k "c_n01_only_the_checked or c_n01_every_unchecked or an_accepted_version_is_final"          # F1
python -m pytest -q -p no:cacheprovider $M01 -k "an_investigation_continues or an_investigation_ends or an_investigation_is_handed_over"  # F2
python -m pytest -q -p no:cacheprovider $M01 -k "b_n01_a_copy_that_differs"                                                             # F3
python -m pytest -q -p no:cacheprovider $M01 -k "a_person_concludes or later_doubt or an_accepted_version_is_final"                     # F4
```

同一組案例分別在兩版執行：

| 項目 | `6cc87a1c` 的產品碼 | `ac4a5e36` |
| --- | --- | --- |
| F1 | 4 案失敗：公司承接沒有被擋、KYC 條件仍為 `approved` | 4 案通過 |
| F2 | 4 案失敗：舊調查仍為 `open`，新版沒有接續 | 4 案通過 |
| F3 | 3 案失敗：查明前仍列出 `request_legendflow_correction` | 3 案通過 |
| F4 | 3 案失敗：2 案顯示核對後仍可另作結論；PG 案與 F1 共用，先停在 F1 的斷言 | 3 案通過 |
| 畫面 15 案 | 7 案失敗（1、6 至 10、14），8 案通過 | 15 案通過 |

失敗都出自上述行為，沒有環境或 fixture 錯誤，也沒有略過。

### UX4 案例隨 F3 改變

[test_ux_v4_profile.py](../../../qa/test_ux_v4_profile.py) 的 `legendflow_registration_replay_distinguishes_all_exception_states_and_returns_correction_without_overwriting_original_answers` 原本對雜湊不符的收件直接索件，預期 202。這正是 F3 退回的行為：雜湊不符可能只是同步問題，查明前不應要客戶重送。`ac4a5e36` 只改這一案：

1. 直接索件必須回 409 `source_check_required`，且沒有新增更正要求、工作或通知。
2. 經正式 HTTP 入口轉同步調查，由 `platform-admin` 確認源檔損壞。
3. 再索件回 202，之後的原有斷言全部保留。`If-Match` 改用當時讀回的 ETag，不再寫死版本。

同一檔案在修正前的 `1bb6dafa` 是 12 過 1 敗（`assert 409 == 202`），在 `ac4a5e36` 是 13 過。

## 差異表

「原狀」指本卡開工時的 `origin/dev`。測試省略 `test_`，未註明者在 [test_ux5_profile_subflow_behavior.py](test_ux5_profile_subflow_behavior.py)；「畫面 n」指 [profile-review.test.mjs](../../../apps/admin/tests/profile-review.test.mjs) 的第 n 案。

### UC-01 步驟與例外

| 項目 | 原狀 | 本卡結果 | 證據 |
| --- | --- | --- | --- |
| A 1、2 收件去重與機械檢核 | 已符合 | 不變 | `a_n01_one_complete_submission_becomes_one_checked_receipt` |
| A 3 指定人員完成核對 | 缺（G1） | 結論綁定收件版本，保存審查人、時間與檢核規則版本 | `a_n01_a_person_concludes_on_the_version_they_read`、畫面 1、2 |
| A 4 保存有效 Profile | 缺（G2） | 360 的投資 Profile 列出收件、版本與核對狀態 | `a_n01_the_customer_profile_cites_the_checked_version` |
| A-E01 同事件不同內容 | 需修改（G3） | 被拒內容保留一份，本版暫停核對，可驗證新版到達後恢復 | `a_e01_the_conflict_is_kept_until_a_verifiable_version_arrives`、`a_e01_a_reused_command_key_does_not_hide_the_conflict` |
| A-E02 核對中收到新版 | 需修改（G4、G5） | 舊版送出回 412，意見留作草稿；新舊逐題比較；進行中申辦在新版核對前不能承接，與 KYC 決定的先後無關 | `a_e02_*` 四案、`c_n01_only_the_checked_latest_version_*`、畫面 3 |
| B 1 查來源證據 | 已符合 | 不變 | `b_n01_a_missing_copy_is_repaired_at_the_source_without_asking_the_customer` |
| B 2、3 轉同步調查與查修 | 缺（G6） | 附原事件與檔案識別交平台管理員，不含客戶答案 | `b_n01_a_missing_copy_is_investigated_without_asking_the_customer`、畫面 5 |
| B 4 重新驗證後回原位 | 需修改（G7） | 同一版本重新檢核版本、雜湊與大小，相符才解除 | `b_n01_the_same_version_is_checked_again_after_the_repair` |
| B-E01 來源待查 | 需修改（G8、G9） | 查明前不得向客戶索件，含雜湊與大小不符 | `b_e01_*` 四案、畫面 6 至 8 |
| B-E02 源檔損壞 | 需修改（G10） | 與本地缺檔分開；確認損壞後才可要求更正。結論只適用實際查驗的版本，新版自動接續調查 | `b_e02_*` 三案、畫面 9 |
| C 1、2 選項目並送出 | 需修改（G12） | 有逐題格式的原件，伺服器只接受原件內的項目 | `c_n01_only_an_item_of_the_original_answers_can_be_selected`、畫面 11 |
| C 3、4 等待並重審新版 | 已符合 | 不變 | `c_n01_one_request_covers_the_case_until_a_corrected_version_is_verified` |
| C 5 結案或說明不接受 | 缺（G11） | 接受新版時結案；不接受須指定項目與理由，要求維持未結 | `c_n01_accepting_the_corrected_version_closes_the_request` |
| C-E01 只回覆訊息 | 缺（G13、G14） | 列出要求後的客服案件，可在原要求補充說明 | `c_e01_*` 四案、畫面 11 |
| C-E02 取消本次申辦 | 需修改（G15、G16） | 沒有其他進行中申辦時停止更正；取消原因與對客回覆可查 | `c_e02_*` 四案、畫面 12 |
| D 1 至 3 提示、比對與判定 | 需修改（G20） | 只有聯絡資料相同時，沒有本人驗證依據不能核准 | `d_e01_an_approval_needs_identity_evidence`、畫面 13 |
| D 4 獨立覆核 | 需修改（G17、G22） | 補入依據的人也不能核准；列出契約、款項、權益、申辦與授權影響 | `d_n01_the_person_who_added_evidence_cannot_approve_the_pair`、`d_e02_the_review_shows_what_the_merge_affects` |
| D 5 關聯後回原核對 | 需修改（G18、G24） | 新收件歸保留客戶，兩邊契約都看得到，舊編號與原件不改寫 | `d_n01_later_submissions_reach_the_surviving_customer`、`d_e02_the_merged_contract_stays_visible_on_the_surviving_customer` |
| D-E01 身分待釐清 | 需修改（G21） | 原案顯示待釐清並停止新申辦與核對結論 | `d_e01_the_identity_waits_for_the_new_evidence` |
| D-E02 契約或資金矛盾 | 已符合（DEV-13） | 不變，影響表標示原因並停用核准 | `d_e02_unassigned_contracts_stop_the_merge` |

### 畫面狀態

| 畫面與專屬狀態 | 原狀 | 本卡結果 |
| --- | --- | --- |
| S00.2 多契約並行 | 已符合 | 每列可依角色開啟原契約 |
| S00.2 限制處理中 | 已符合 | 不變，只顯示中性狀態 |
| S00.2 身份疑似重複 | 缺 | 顯示待釐清與覆核案，可直接開啟，不需先找收件編號 |
| S00.2 資料過期 | 需修改 | 標示逾覆核日的結論；網站最新資料未核對時，標示不可用於新承接 |
| S01.1 可核對 | 缺 | 核對工作區：檢核項目、逐題原答案、附件、授權、意見與三個操作的啟用條件 |
| S01.1 無待核對項目 | 需修改 | 完成後離開我的工作，清單可切換已完成 |
| S01.1 文件不可讀 | 需修改 | 區分本地缺檔、校驗不符與源檔損壞，索件前須先查明 |
| S01.1 資料版本已更新 | 需修改 | 保留未送出的意見，逐題列出差異 |
| S01.1 權限不足 | 已符合 | 無權角色看不到原答案，操作旁說明條件 |
| S01.2 待送出 | 需修改 | 對客內容與內部註記分開，註記不送出 |
| S01.2 已有未結要求 | 需修改 | 可補充原要求；前一則通知未確認時不可再送 |
| S01.2 客戶回傳新版 | 需修改 | 同 S01.1 的逐題比較 |
| S01.2 身分仍無法確定 | 缺 | 可選要求補證；承辦補入依據後交他人覆核 |
| S01.2 通知結果待查 | 已符合 | 不變 |

三個畫面沿用 UX5-FOUNDATION 的 `StatePanel`、`confirmImpact` 與草稿保存。逐題原答案只在按下「開始核對」後讀取，並另留查閱稽核。

## 契約與資料

- **新增五個 M01 操作**，已同步產生 OpenAPI、操作目錄、schema 索引、mock、RBAC 與 UAT 對照。收件清單由提案轉為正式契約。既有收件詳情的欄位不變。
- **事件**：`customer.profile_updated` 的欄位代碼新增 `website_registration`。M03、M04 目前會忽略此代碼。
- **資料表**：[registration-review.sql](../../../database/proposals/ux-v5/profile/registration-review.sql) 新增四張表與欄位，只提案、未編 migration 號。結論、重新檢核與衝突只能追加。
- **M02 承接條件**：合成環境的投影採用 `StoreState.kyc_status`，與 M01 申辦回應相同。客戶從未由網站送件，或申辦已結束，都不受影響。
- **同步調查**：狀態新增 `superseded`，表示新版到達而未作結論。

## 驗證

測試版本是 `ac4a5e36b58498b29d0dcb1878c4ce29a19d1d0d`，已含 `origin/dev` 的 `d273b389`。其後改了本文件，並合併 `origin/dev` 的 `63f89eae`（含 UX5-DECISION）；衝突只在 `openapi.yaml`、`schema-index.json` 與 `test-catalog.json`，前兩者以產生器重建，後者保留兩邊案例，本卡產品碼不變。合併後的候選須重跑，結果記在 [PR 558](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/558)，下表不代表該版。環境為 Python 3.12.3、Node v22.23.5，合成資料，本機未啟動伺服器或瀏覽器。

Hosted 結果取自 [run 51716002601](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51716002601)，六項檢查全部通過。`ux5-uat` 直接執行 `ac4a5e36`；契約與資料庫兩項執行 PR 合併提交 `beb409e1`，即 `ac4a5e36` 併入 `d273b389`。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python -m pytest -q -p no:cacheprovider tests/modules/customer_identity_application
python -m pytest -q -p no:cacheprovider qa/test_ux_v5_profile.py qa/test_ux_v4_profile.py
node --test apps/admin/tests/profile-review.test.mjs
```

| 範圍 | 執行位置 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: |
| M01 模組全套，含 PostgreSQL | 本機、hosted | 261 | 0 | 0 |
| `qa/test_ux_v4_profile.py` | 本機 | 13 | 0 | 0 |
| `qa/test_ux_v5_profile.py` | 本機 | 4 | 0 | 0 |
| `profile-review.test.mjs` | 本機 | 15 | 0 | 0 |
| `qa` 全套 | hosted | 307 | 0 | 0 |
| 全部模組套件 | hosted | 5493 | 0 | 0 |
| `tests/e2e/ux4_uat` | hosted | 42 | 0 | 0 |
| `tests/e2e/ux5_uat` | hosted | 1182 | 0 | 0 |
| Node 與 DOM 全套 | hosted | 3433 | 0 | 0 |
| M01 儲存案例，PostgreSQL 16 | hosted | 27 | 0 | 0 |
| 全部模組儲存案例，PostgreSQL 16 | hosted | 1491 | 0 | 0 |
| `tests/diagnostics` | 本機 | 122 | 0 | 0 |

- **預期失敗不計入通過**：全部模組套件另有 193 案預期失敗，都屬於其他模組，M01 沒有。
- **`tests/diagnostics` 分兩處執行**：115 案在匯出副本通過；另 7 案需要 git 倉庫，在副本無法執行，改在同版工作樹通過。CI 不執行這個目錄。
- 契約、文件、SQL、公開倉庫檢查與 `npm run build` 都在同一次 hosted run 通過。

## 採用的假設

以下規格未定，採較保守的做法，請審查：

- **核對結論由 `cms_operator` 或 `kyc_reviewer` 作成。** 這不取代 M03 的 KYC 決定。是否須第二人覆核，畫面標示待核定。
- **「本人驗證依據」** 指系統提示以外、由人員補入的證據編號。哪些文件合格待法遵核定。
- **首次送件也須核對。** 進行中的申辦只要客戶有網站收件，最新版未核對就不能承接，不限於改版。
- **核對新版後恢復適用既有 KYC 決定。** M01 只解除自己的暫停，不代替 M03 重評；M03 要求更新時仍須重做。改版後是否一律重做 KYC 待法遵核定，完成核對的確認視窗已寫明此影響。
- **已核對的版本不能撤回。** 若制度要求可撤回，須另定撤回人員與影響範圍。
- **原件沒有逐題格式時**，伺服器無法核對更正項目，仍會接受。逐題格式沿用 KYC 的 `QuestionAnswer`，LegendFlow 實際格式待確認。
- 期限、通知文案與網站連結仍未核定，畫面不填示例值。

## 未驗與限制

| 項目 | 狀態 |
| --- | --- |
| 1440×900 實際版面 | 未驗。本 VM 不可啟動瀏覽器，jsdom 沒有版面計算。S00.2 由 hosted CI 執行；S01.1 工作區與 S01.2 抽屜待 Windows 驗收環境補跑 |
| 正式環境的 M02 承接條件 | repo 尚無正式的 KYC 條件來源。接上時須採用 M01 申辦回應的 `kyc_status`。資料表欄位只保存 M03 的決定，直接讀取會漏掉未核對的收件 |
| M03 自動建立重審案 | 未做。需在 `workers/tasks/kyc_suitability/consumer.py` 的 `_RISK_RELEVANT_FIELDS` 加入 `website_registration`，不在本卡範圍 |
| 逐項歸屬決定 | 仍由契約與財務人員以既有命令處理，沒有新增歸屬命令 |
| 客戶訊息對應哪一筆要求 | M13 沒有這個關聯，畫面列出要求之後的客服案件並註明 |
| 建立具體需求 | 只連到既有的客服與業務入口，該兩處表單尚不能帶入客戶 |
| 真實 LegendFlow、正式身分與物件儲存 | 未連線，全部為合成資料 |
