# UX5-PROFILE-DEV-11　UC-01-A 至 D 子流程逐案行為驗證

接回 [UX5-PROFILE 工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)第 4 節，對應 W01 至 W05。規格另據 [UC_01.txt](../../../docs/ux-v5/text/UC_01.txt)。原卡 UX5-PROFILE 的狀態、候選與外部驗收不變。

**十二個案例都有實際通過的測試，但對照規格仍有 24 項產品缺口（G1 至 G24），沒有一案可視為完整驗收通過。** 建議先處理會產生錯誤結果的缺口：

- **錯誤合併**：兩邊都有生效契約仍可一鍵合併（G23，已修正）、不附任何依據也能核准（G20）、申請人可自行核准系統已提示的配對（G17）。
- **合併後資料脫節**：被併客戶的生效契約從客戶 360 消失（G24），原網站帳號的新收件仍掛在已停用的客戶（G18）。
- **誤向客戶索件**：來源同步失敗時仍可送出更正要求（G9），本地缺檔與源檔損壞無法區分（G10）。

本卡只新增測試與本文，未改產品程式、契約或 CI。

**後續更新**：24 項缺口都已修正，其中 G19 由 [DEV-12](ux5-recorded-gap-fix.md)、G23 由 [DEV-13](ux5-followup-gap-fix.md)、其餘 22 項由 [UX5-PROFILE](ux5-profile-acceptance.md) 完成。測試檔已改為一般案例，名稱中的 `_gap_` 已移除，**現況與證據以 [UX5-PROFILE 驗收對照](ux5-profile-acceptance.md)為準**。以下是 DEV-11 當時的紀錄。

## 版本與執行結果

- 分支 `claude/ux5-profile-dev-11`，基底 `origin/dev@9f242240df8eeb9b8d04905d643dabf1c0956235`。
- 測試實跑版 `f87531cc97b974a57c2ec0b4122bb1b226bdd736`，其後只提交本文。候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`。
- 環境為本 VM，Python 3.12.3、pytest 9.2.0。使用合成資料與記憶體儲存，未連 PostgreSQL，未啟動伺服器、瀏覽器或 Compose。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/customer_identity_application/test_ux5_profile_subflow_behavior.py
python3 -m pytest -q -rsx -p no:cacheprovider $T                                           # T：本卡案例
python3 -m pytest -q -rsx -p no:cacheprovider tests/modules/customer_identity_application  # R：模組全套，含 T
python3 -m pytest -q --runxfail --tb=line -p no:cacheprovider $T -k gap                    # G：缺口重現
python3 -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k database_job_pins  # P
```

| 命令 | 退出碼 | 通過 | strict xfail（缺口） | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: | ---: |
| T | 0 | 15 | 24 | 0 | 0 |
| R | 0 | 170 | 24 | 0 | 0 |
| G | 1 | 0 | 不適用 | 24 | 0 |
| P | 0 | 1 | 0 | 0 | 0 |

- P 確認本卡新檔不需登錄 PostgreSQL 清單。基底已含 PR #494，先前未登錄的兩個檔案不再造成失敗。
- T 的 15 項通過來自 14 個函式，其中共用聯絡資料的案例分電話與 email 各跑一次。**24 項 xfail 是缺口，不計入通過。**
- G 取消 xfail 標記，讓每項缺口印出實際輸出，因此預期全部失敗。重現單一缺口時，把 `-k gap` 換成下方缺口表的測試名稱。
- xfail 只接受 `GapObserved`。前置步驟出錯，或缺口已被修好，都會使測試失敗，不會被當成缺口。

另在 `c96e3efebf642dc0484b00b224882d6cbab54f3a` 以執行期替換產品程式做了 14 種破壞，已符合的案例全部能偵測，產品檔案沒有修改：

- 收件：略過同事件異內容檢查、略過同版異內容檢查、略過版本缺號檢查、略過附件雜湊檢查、缺檔視為可讀、取消入口身分限制。
- 版本與重送：略過版本比對、允許核准舊版 KYC、停用冪等收據、允許重複更正要求。
- 申辦與合併：取消時連帶取消其他申辦、允許自行覆核、不建立疑似重複案、略過保存政策阻擋。

## 十二案對照

測試名稱省去 `test_`，都在 [test_ux5_profile_subflow_behavior.py](test_ux5_profile_subflow_behavior.py)。「已符合」只指所列行為。

| 案例 | 設計步驟 | 本卡測試（通過） | 已符合 | 缺口 |
| --- | --- | --- | --- | --- |
| UX5-UC-01-A-N01 | 1、2 | `a_n01_one_complete_submission_becomes_one_checked_receipt` | 收件一筆，附件與授權通過檢核，來源與接收時間分開。重送不增加資料。只產生一筆待核對，不產生契約、權益或款項 | 步驟 3：G1。步驟 4：G2 |
| UX5-UC-01-A-E01 | 例外 1 | `a_e01_conflicting_content_never_replaces_the_original` | 同事件或同版本帶入不同內容都被拒，原資料不變。可驗證新版重新檢核 | G3 |
| UX5-UC-01-A-E02 | 例外 2 | `a_e02_a_request_prepared_on_the_old_version_is_void`、`a_e02_a_review_of_the_old_answers_cannot_be_submitted_or_carried_over` | 對舊版的更正要求回 412，對舊版 KYC 的核准回 409。新版沒有審查人，也沒有沿用結論，須重新決定 | G4、G5 |
| UX5-UC-01-B-N01 | 1、4 | `b_n01_a_missing_copy_is_repaired_at_the_source_without_asking_the_customer` | 顯示已提交的版本、原檔編號與本地錯誤。後台不能上傳、改答案或宣告可讀。錯誤內容不放行，原檔恢復後以網站新版通過，沒有向客戶索件 | 步驟 2、3：G6。步驟 4：G7 |
| UX5-UC-01-B-E01 | 例外 1 | `b_e01_a_silent_source_keeps_the_evidence_and_resumes_after_verification` | 同步失敗或來源逾時都不改原提交。恢復後驗版本連續與雜湊，才恢復核對 | G8、G9 |
| UX5-UC-01-B-E02 | 例外 2 | `b_e02_a_file_broken_at_the_source_goes_back_to_the_customer_once` | 只向客戶要求附件一次，重送與背景作業不再通知。新版通過後，損壞版本仍保留 | G10 |
| UX5-UC-01-C-N01 | 1 至 4 | `c_n01_one_request_covers_the_case_until_a_corrected_version_is_verified` | 同案只有一筆未結要求與一次通知。有新版不等於通過，仍矛盾就維持待更正。原版保留 | 步驟 1：G12。步驟 5：G11 |
| UX5-UC-01-C-E01 | 例外 1 | `c_e01_a_message_does_not_change_the_answers_or_close_the_request` | 客戶留言不改收件，也不結束要求。客服不能代送新版或代提更正 | G13、G14 |
| UX5-UC-01-C-E02 | 例外 2 | `c_e02_cancelling_one_application_leaves_the_other_contract_effective` | 只取消指定申辦。原契約、權益、另一申辦、客戶與收件歷史逐項不變。重送不重複處理 | G15、G16 |
| UX5-UC-01-D-N01 | 1、3 至 5 | `d_n01_a_shared_contact_is_only_a_hint_and_different_people_stay_apart`、`d_n01_the_same_person_is_linked_only_after_another_person_reviews` | 共用電話或 email 只產生待覆核案，不自動合併，也不外露對方資料。申請人兼具覆核角色仍不能自核。異人核准後舊編號導向保留客戶 | G17、G18 |
| UX5-UC-01-D-E01 | 例外 1 | `d_e01_an_unconfirmed_identity_is_never_merged`、`d_e01_new_applications_wait_for_the_identity` | 不存在的證據不受理。要求補證時不合併，補證後另提新案並再次異人覆核。身分待釐清時停止新申辦（DEV-12 修正） | G20、G21 |
| UX5-UC-01-D-E02 | 例外 2 | `d_e02_a_blocked_merge_leaves_both_customers_and_contracts_as_they_were`、`d_e02_unassigned_contracts_stop_the_merge` | 保存或法律保留政策阻擋時回 409，兩邊客戶、契約與款項不變。兩邊都有未了結的契約或款項時也回 409（DEV-13 修正）。判定不同人後，唯一差異是來源客戶恢復 `create_application` | G22、G24 |

A-E02 的結論競爭以 M03 的 KYC 決定驗證，因為目前沒有網站收件本身的核對結論命令（G1）。D-E02 第一案的阻擋來自保存政策，第二案由系統查出兩邊都有未了結的契約或款項。

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式入口 | 業務狀態都由 `create_app` 掛載的 HTTP 路由改變，契約由既有 seed 命令經同一路由建立。測試只讀儲存內容來計數與比對原件。LegendFlow 身分、原檔到達、會員登入連結、兼任角色與保存政策是外部邊界，由合成來源設定 |
| 終態、版本與歷史 | 核對讀回的狀態與版本，並比對舊版收件的完整內容 |
| 稽核與副作用筆數 | `effects` 比對十類資料、網站通知、成功稽核與拒絕稽核的增量，未列出的項目必須為零 |
| 越權遭拒 | 收件、更正、KYC 決定、取消及合併覆核都包含無權角色，且資料零增加 |
| 同一命令重送 | 收件、更正、KYC 決定、取消及合併覆核以同鍵重送，結果相同且零寫入 |

**稽核觀察**：入口角色不符或欄位錯誤時，M01 回 403 或 422，但不留拒絕稽核。交易內的拒絕（版本過期、內容衝突、自行覆核等）各留一筆。規格沒有明文要求前者，因此未列為缺口，請審查人判斷。

## 工作包原列待證缺口

| 項目 | 最新 dev 結果 |
| --- | --- |
| 待核對收件佇列 | **已符合**。`test_ux5_registration_queue_http.py`、`test_ux5_registration_work_items.py` |
| 更正通知原筆查詢 | **已符合**。`test_ux5_correction_recovery.py` 的 `new_session_reads_original_worker_receipt_on_the_mounted_route`、`ambiguous_dispatch_only_looks_up_original_job` |
| 必要人工核對命令 | 仍缺，G1 |
| 有效 Profile 結論投影 | 仍缺，G2、G4 |
| UC-21 同步調查子工作 | 仍缺，G6 |
| 源檔損壞與本地錯誤區別 | 仍缺，G10 |
| 單筆申辦取消關聯 | 取消本身已符合。與更正要求的關聯仍缺，G15 |
| 合併影響表與本人驗證 | 仍缺，G20、G22 |

## 缺口

除已修正的 G19 與 G23 外，每項都以 strict xfail 重現。測試名稱省去 `test_` 前綴。「共用檔」供排定唯一寫入者：**O** 為 `apps/admin/src/screens/onboarding.tsx`，**C** 為 `api/build_contracts.py` 及其產物，兩者都依建議修法判斷。未註明目錄的檔案位於 `apps/api/src/modules/customer_identity_application/`。

| 編號 | 測試 | 實際輸出 | 規格預期 | 涉及位置 | 共用檔 |
| --- | --- | --- | --- | --- | --- |
| G1 | `a_n01_gap_a_reviewer_can_complete_the_required_check` | 四種審查角色合計只有 `request_legendflow_correction` | 審查人可完成本次核對，結論歸屬該版本 | `service.py` `_registration_actions` 與新命令；`http.py` `ROUTES` | O、C |
| G2 | `a_n01_gap_the_customer_profile_cites_the_checked_version` | 360 的 `profile` 為 `[]` | 保存有來源版本與核對依據的有效 Profile | `apps/api/src/modules/profile/customer_360.py` `_profile`；G1 的結論 | C |
| G3 | `a_e01_gap_the_conflict_is_kept_for_clarification` | 409 後收件與工作清單完全不變 | 保留衝突原件，交來源與維運釐清 | `service.py` `receive_legendflow_registration`；`work_items.py` `_project` | C |
| G4 | `a_e02_gap_an_approved_conclusion_is_flagged_when_the_answers_change` | 網站答案改版後，KYC 仍為 `approved`、適合度仍為 `suitable`，沒有標記 | 受影響結論須重新核對 | `service.py` `receive_legendflow_registration`；`apps/api/src/modules/kyc_suitability/service.py` | C |
| G5 | `a_e02_gap_the_previous_version_can_be_read_for_comparison` | 詳情與清單只有第 2 版，第 1 版僅存於儲存層 | 可檢視新舊差異 | `service.py` `get_legendflow_registration`；`http.py` `ROUTES` | O、C |
| G6 | `b_n01_gap_a_missing_copy_can_be_sent_to_a_sync_investigation` | 承辦、主管與平台管理員都沒有調查操作 | 沿原案產生資訊子工作，等待技術修復 | `service.py` `_registration_actions` 與新命令；`apps/api/src/modules/recovery/sources.py` `READ_ROLES`。與 UX5-OPS 協調 | O、C |
| G7 | `b_n01_gap_the_same_version_is_checked_again_after_the_repair` | 重送原事件仍為 `attachment_unreadable`，須由網站另發新版 | 修復後重新驗證原檔並解除阻塞 | `service.py` `receive_legendflow_registration` 的已見事件分支 | 無 |
| G8 | `b_e01_gap_the_recovered_file_size_is_verified` | 422 `unsupported fields: size_bytes` | 恢復後驗雜湊、大小與版本 | `service.py` 附件檢核；`domain.py` `RegistrationAttachment`；`ports.py` `EvidencePort` | C |
| G9 | `b_e01_gap_the_customer_is_not_asked_while_the_source_is_unknown` | 收件為 `sync_failed`，更正要求仍回 202 `queued` | 來源待查時不向客戶索件 | `service.py` `request_legendflow_correction`、`_registration_actions` | 無 |
| G10 | `b_e02_gap_a_missing_copy_is_told_apart_from_a_broken_source` | 兩者狀態、代碼、操作與工作說明完全相同 | 技術缺漏交維運，源檔損壞交客戶 | `service.py` 附件檢核；`work_items.py` `_STATES` | O、C |
| G11 | `c_n01_gap_a_resolved_request_can_be_closed` | 收件已 `validated`，舊要求仍未結，且沒有任何操作 | 審查人可關閉已解項目或說明不接受原因 | `repository.py` `open_corrections`；`service.py` 新命令 | O、C |
| G12 | `c_n01_gap_only_an_item_of_the_original_answers_can_be_selected` | 欄位 `no_such_question` 回 202 並送往網站 | 只能選原答案中的矛盾項目 | `service.py` `request_legendflow_correction` | C |
| G13 | `c_e01_gap_the_reply_is_shown_with_the_original_request` | 客戶留言後，收件與工作項目不變 | 顯示已收到回覆，但欄位仍矛盾 | `work_items.py` `_project`；M13 `apps/api/src/modules/service_cases/service.py` 的關聯 | C |
| G14 | `c_e01_gap_the_original_request_can_be_supplemented` | 409 `correction_already_open` | 在原要求補充精確指引 | `service.py` `request_legendflow_correction` 或新命令 | O、C |
| G15 | `c_e02_gap_cancelling_stops_the_correction_follow_up` | 申辦已 `withdrawn`，更正要求仍為 `sent` 且未結 | 停止此申辦的更正追蹤 | `service.py` `withdraw_application`；`domain.py` `RegistrationCorrectionRequest` 缺申辦關聯 | C |
| G16 | `c_e02_gap_the_cancellation_reason_can_be_read_back` | 申辦讀取沒有取消原因欄位 | 記錄並可查取消原因與對客回覆 | `domain.py` `Application.to_api` | C |
| G17 | `d_n01_gap_the_proposer_of_a_suspected_pair_cannot_approve_it` | 提案沿用系統建立的案件，提案人仍是 adapter，補充的證據被捨棄。同一人隨後核准成功，200 `applied` | 合併申請人不能自行覆核 | `service.py` `propose_customer_merge` 的既有案分支 | 無 |
| G18 | `d_n01_gap_later_submissions_reach_the_surviving_customer` | 新收件的 `customer_id` 仍是已停用的客戶 | 同一人只有一致主檔 | `service.py` `_registration_customer`、`_find_or_create_customer_from_verified_identity` | 無 |
| G19 **已修正** | `d_e01_new_applications_wait_for_the_identity` | 修正前 201 `draft`，`3554d86a` 起為 409 `identity_review_pending` | 身分待釐清時停止新承接 | `service.py` `create_application`；`repository.py` `unresolved_identities` | 無 |
| G20 | `d_e01_gap_an_approval_needs_identity_evidence` | 不附覆核依據仍 200 `applied` | 員工判定不能取代本人驗證 | `service.py` `decide_customer_merge`。何者可作本人驗證待法遵核定 | O、C |
| G21 | `d_e01_gap_the_original_case_waits_for_the_new_evidence` | `request_changes` 後案件為 `rejected` | 標示身分待釐清，新證據交原覆核 | `service.py` `decide_customer_merge` | C |
| G22 | `d_e02_gap_the_review_shows_the_affected_contracts` | 覆核案只有兩個客戶編號、狀態與人員 | 列出契約、款項、授權與權益影響 | `domain.py` `MergeCase.to_api`；`service.py` `get_customer_merge` | O、C |
| G23 **已修正** | `d_e02_unassigned_contracts_stop_the_merge` | 修正前兩邊都有生效契約與款項仍 200 `applied`，`89f7238e` 起為 409 `merge_ownership_unresolved` | 逐項歸屬未完成前禁止合併 | `service.py` `decide_customer_merge`；`repository.py` `linked_customers` | 無 |
| G24 | `d_e02_gap_the_merged_contract_stays_visible_on_the_surviving_customer` | 契約仍為 `effective`，但合併後的 360 `contracts` 為 `[]` | 歷史客戶編號與契約關聯保留可查 | `apps/api/src/modules/profile/customer_360.py` 各來源讀取 | 無 |

修正若採用測試未涵蓋的新路由或欄位（例如 G5 另開版本查詢），須同步改寫該案，不能只移除 xfail。

## 保留給原卡

UX5-FOUNDATION 相依、S00.2／S01.1／S01.2 的畫面與 Windows 實機、真實 LegendFlow、PostgreSQL 執行、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均未由本卡完成。合併後由 Supervisor 依缺口表接回 UX5-PROFILE 並決定續派。

## UX5-SUBSCRIPTION 接上公司退回（2026-12-26）

以下由 `UX5-SUBSCRIPTION` 補上，本卡原有的候選、合併紀錄與驗收不變。

- **讀取入口**：`get_company_return_items` 只回項目代碼與名稱，`get_company_return` 以決定編號查原筆。兩者只給持有 `m01:company_return` 的契約服務身分。
- **沒有網站收件**：退回可不列項目，仍記為 `held`／`no_registration`。已有收件而沒有項目，仍回 `422` 且不留紀錄。
- **`c_e02_a_company_return_holds_*`**：M02 決定補上 `customer_data` 與 `horizon`，原有斷言未改，另加三種缺項目遭拒的負例。案例先暫停 M02 送出工作，才能逐筆量測 M01 的寫入；恢復後 M02 對同一決定送出，沒有第二筆。
- **`c_e02_a_supplement_waits_until_the_original_request_is_confirmed`**：先前單獨重跑才通過的就是這一項，與 `UX5-CATALOG` 回報的相同。重試以真實時鐘等待 2 秒，主機較慢時原要求在最後一次執行前再次到期，狀態退回 `retry`。在最後一次執行前多等 2.1 秒可穩定重現（`['retry', 'sent'] != ['sent', 'sent']`）。測試改用固定時鐘，正式退避政策未改。
- **原案改版**：`revise_application` 供會員在同一申辦改選條件，見[訂閱子流程文件 §8.4](../ux5_subscription/ux5-subflow-behavior.md)。
