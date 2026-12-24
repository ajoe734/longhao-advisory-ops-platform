# UX5-PROFILE　網站資料核對、更正與客戶 360 驗收對照

依 [工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)、[UC_01.txt](../../../docs/ux-v5/text/UC_01.txt) 與 [S00.2](../../../docs/ux-v5/text/S00_2.txt)、[S01.1](../../../docs/ux-v5/text/S01_1.txt)、[S01.2](../../../docs/ux-v5/text/S01_2.txt)。以已合併的 UX4-PROFILE、UX5-PROFILE-DEV 至 DEV-13 為基礎，只補差異。缺口編號沿用 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)。

**DEV-11 列出的 24 項缺口都已修正，測試中沒有預期失敗。** 還不能視為正式驗收完成，見[未驗與限制](#未驗與限制)。

## 差異表

「原狀」指本卡開工時的 `origin/dev`。測試省略 `test_`，未註明者在 [test_ux5_profile_subflow_behavior.py](test_ux5_profile_subflow_behavior.py)；「畫面 n」指 [profile-review.test.mjs](../../../apps/admin/tests/profile-review.test.mjs) 的第 n 案。

### UC-01 步驟與例外

| 項目 | 原狀 | 本卡結果 | 證據 |
| --- | --- | --- | --- |
| A 1、2 收件去重與機械檢核 | 已符合 | 不變 | `a_n01_one_complete_submission_becomes_one_checked_receipt` |
| A 3 指定人員完成核對 | 缺（G1） | 結論綁定收件版本，保存審查人、時間與檢核規則版本 | `a_n01_a_person_concludes_on_the_version_they_read`、畫面 1、2 |
| A 4 保存有效 Profile | 缺（G2） | 360 的投資 Profile 列出收件、版本與核對狀態 | `a_n01_the_customer_profile_cites_the_checked_version` |
| A-E01 同事件不同內容 | 需修改（G3） | 被拒內容保留一份，本版暫停核對，可驗證新版到達後恢復 | `a_e01_the_conflict_is_kept_until_a_verifiable_version_arrives`、`a_e01_a_reused_command_key_does_not_hide_the_conflict` |
| A-E02 核對中收到新版 | 需修改（G4、G5） | 舊版送出回 412，意見留作草稿；新舊逐題比較；進行中申辦標為須重新核對，公司承接被擋 | `a_e02_*` 五案、畫面 3 |
| B 1 查來源證據 | 已符合 | 不變 | `b_n01_a_missing_copy_is_repaired_at_the_source_without_asking_the_customer` |
| B 2、3 轉同步調查與查修 | 缺（G6） | 附原事件與檔案識別交平台管理員，不含客戶答案 | `b_n01_a_missing_copy_is_investigated_without_asking_the_customer`、畫面 5 |
| B 4 重新驗證後回原位 | 需修改（G7） | 同一版本重新檢核版本、雜湊與大小，相符才解除 | `b_n01_the_same_version_is_checked_again_after_the_repair` |
| B-E01 來源待查 | 需修改（G8、G9） | 查明前不得向客戶索件 | `b_e01_*` 三案 |
| B-E02 源檔損壞 | 需修改（G10） | 與本地缺檔分開；確認損壞後才可要求更正 | `b_e02_*` 兩案 |
| C 1、2 選項目並送出 | 需修改（G12） | 有逐題格式的原件，伺服器只接受原件內的項目 | `c_n01_only_an_item_of_the_original_answers_can_be_selected`、畫面 6 |
| C 3、4 等待並重審新版 | 已符合 | 不變 | `c_n01_one_request_covers_the_case_until_a_corrected_version_is_verified` |
| C 5 結案或說明不接受 | 缺（G11） | 接受新版時結案；不接受須指定項目與理由，要求維持未結 | `c_n01_accepting_the_corrected_version_closes_the_request` |
| C-E01 只回覆訊息 | 缺（G13、G14） | 列出要求後的客服案件，可在原要求補充說明 | `c_e01_*` 四案、畫面 6 |
| C-E02 取消本次申辦 | 需修改（G15、G16） | 沒有其他進行中申辦時停止更正；取消原因與對客回覆可查 | `c_e02_*` 四案、畫面 7 |
| D 1 至 3 提示、比對與判定 | 需修改（G20） | 只有聯絡資料相同時，沒有本人驗證依據不能核准 | `d_e01_an_approval_needs_identity_evidence`、畫面 8 |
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
| S00.2 資料過期 | 需修改 | 標示逾覆核日或早於網站新版的結論及影響 |
| S01.1 可核對 | 缺 | 核對工作區：檢核項目、逐題原答案、附件、授權、意見與三個操作的啟用條件 |
| S01.1 無待核對項目 | 需修改 | 完成後離開我的工作，清單可切換已完成 |
| S01.1 文件不可讀 | 需修改 | 區分本地缺檔與源檔損壞 |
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
- **M02 承接條件**：合成環境的投影會把 M01 的 `refresh_required` 帶入 M02，因此公司承接被擋。已簽約的申辦不受影響。

## 驗證

測試版本 `1a448f0af4bddbeb32f112d428f0711e09ee6423`，已含 `origin/dev@f4c04e1e`。其後只修改本文與一個測試檔的檔尾空行。候選完整 SHA 以 PR head 與 handoff 為準。環境為 Python 3.12.3、Node v22.23.5，合成資料，未啟動伺服器或瀏覽器。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python -m pytest -q -p no:cacheprovider tests/modules/customer_identity_application
python -m pytest -q -p no:cacheprovider qa/test_ux_v5_profile.py
node --test apps/admin/tests/profile-review.test.mjs
```

| 範圍 | 通過 | 失敗 | 略過 | 預期失敗 |
| --- | ---: | ---: | ---: | ---: |
| M01 模組全套，含 PostgreSQL 14 案 | 250 | 0 | 0 | 0 |
| `qa` 全套，含本卡新增 4 案 | 307 | 0 | 0 | 0 |
| Node：M01 與 `apps/admin/tests` 的 DOM 案例，含本卡新增 10 案 | 233 | 0 | 1 | 0 |
| `tests/e2e/ux5_uat`，含 S00.2 離線比對 | 1181 | 1 | 0 | 0 |
| `tests/e2e/ux4_uat` | 42 | 0 | 0 | 0 |
| `tests/diagnostics` | 122 | 0 | 0 | 0 |
| matching、kyc、contracts、service_cases、recovery、crm、aml、subscription、member_portfolio、delivery、shell | 2215 | 0 | 30 | 51 |
| compliance | 114 | 1 | 7 | 0 |

- **`ux5_uat` 的 1 個失敗**：該案另開的程序使用系統 `python3`，本機沒有安裝 pytest。由同版 CI 執行。
- **compliance 的 1 個失敗**：`test_two_processes_on_one_case_have_a_single_winner` 等不到兩個互鎖的 PostgreSQL 連線。未含本卡變更的 `origin/dev@6ab5e3f1` 在本機同樣失敗。
- 略過的是須在 hosted 環境執行的 PostgreSQL 或 Chrome 案例；預期失敗屬其他任務的既有缺口。
- `npm run build`、契約、文件、SQL 與公開倉庫檢查都通過。

## 採用的假設

以下規格未定，採較保守的做法，請審查：

- **核對結論由 `cms_operator` 或 `kyc_reviewer` 作成。** 這不取代 M03 的 KYC 決定。是否須第二人覆核，畫面標示待核定。
- **「本人驗證依據」** 指系統提示以外、由人員補入的證據編號。哪些文件合格待法遵核定。
- **雜湊不符** 可能是傳輸或內容問題，伺服器同時允許調查與更正；畫面引導先調查。
- **原件沒有逐題格式時**，伺服器無法核對更正項目，仍會接受。逐題格式沿用 KYC 的 `QuestionAnswer`，LegendFlow 實際格式待確認。
- 期限、通知文案與網站連結仍未核定，畫面不填示例值。

## 未驗與限制

| 項目 | 狀態 |
| --- | --- |
| 1440×900 實際版面 | 未驗。本 VM 不可啟動瀏覽器，jsdom 沒有版面計算。S00.2 由 hosted CI 執行；S01.1 工作區與 S01.2 抽屜待 Windows 驗收環境補跑 |
| 正式環境的 M02 承接條件 | repo 尚無正式的 KYC 條件來源。接上時須採用 M01 的 `kyc_status`，否則改版後仍可能承接 |
| M03 自動建立重審案 | 未做。需在 `workers/tasks/kyc_suitability/consumer.py` 的 `_RISK_RELEVANT_FIELDS` 加入 `website_registration`，不在本卡範圍 |
| 逐項歸屬決定 | 仍由契約與財務人員以既有命令處理，沒有新增歸屬命令 |
| 客戶訊息對應哪一筆要求 | M13 沒有這個關聯，畫面列出要求之後的客服案件並註明 |
| 建立具體需求 | 只連到既有的客服與業務入口，該兩處表單尚不能帶入客戶 |
| 真實 LegendFlow、正式身分與物件儲存 | 未連線，全部為合成資料 |
