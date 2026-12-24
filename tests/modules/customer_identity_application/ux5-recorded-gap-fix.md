# UX5-PROFILE-DEV-12　身分待釐清時停止新承接（G19）

接回 [UX5-PROFILE 工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)第 4 節 UC-01-D-E01。缺口編號沿用 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)。

**G19 已修正，但模組全套尚未退出 0。** DEV-11 的測試檔仍把 G19 標為預期失敗，且有一個測試前置會建立現在已被禁止的申辦。該檔不在本卡範圍，須由 Supervisor 補範圍後才能交審，見[待補範圍](#待補範圍)。

## 選定項目

選 **G19**：疑似重複的新帳號，身分尚未有結論就能建立新申辦。規格要求顯示「身分待釐清」並停止本次新承接。

在 `origin/dev@2c7d5bda19620c37544b44584599de33b5c6c66b` 重現，產品程式未改：

```text
$ python -m pytest -q --runxfail --tb=line -p no:cacheprovider \
    tests/modules/customer_identity_application/test_ux5_profile_subflow_behavior.py -k d_e01_gap_new
E   test_ux5_profile_subflow_behavior.GapObserved: (201, 'draft')
1 failed, 38 deselected

$ python -m pytest -q --tb=line -p no:cacheprovider \
    tests/modules/customer_identity_application/test_ux5_recorded_gap_fix.py
E   AssertionError: (201, 'draft')      # 七案：應為 409，實際建立了申辦
E   AssertionError: (201, None)         # 保留代碼仍可由提案人使用
E   AttributeError: 'StoreState' object has no attribute 'unresolved_identities'
9 failed
```

| 優先評估項目 | 對應缺口 | 決定 |
| --- | --- | --- |
| UC-01-D-E01 身分未釐清時停止新承接 | G19 | **選定**。判斷所需資料都在 M01，既有錯誤格式即可回覆，不需改契約、畫面或資料表 |
| UC-01-A-E02 核對中到達新版 | G4、G5 | 不選。G4 須改 M03 的 KYC 結論，G5 須改共用契約與畫面 |
| UC-01-C 更正後重審 | G11、G12、G14 | 不選。結案與補充說明需要新命令、契約與畫面。G12 缺原始答案的欄位清單來源 |
| UC-01-A-E01 同事件不同內容的隔離 | G3 | 不選。保留衝突原件需要新的保存位置與契約 |

## 修正內容

疑似重複案的來源客戶在得到結論前，建立申辦回 `409 identity_review_pending`，訊息為「身分待釐清，完成覆核前停止新承接」。拒絕只留一筆稽核，不寫入其他資料。

| 情境 | 結果 |
| --- | --- |
| 案件待覆核 | 停止。`allowed_actions` 同時移除 `create_application` |
| 覆核人要求補證 | 原案結束，但身分仍無結論，繼續停止。兩邊對調另提新案也不會放行 |
| 判定不同人 | 恢復。先前被拒的同一命令可成功一次，再重送為零寫入 |
| 判定同一人 | 被併帳號回既有的 `customer_merged`，只能由保留客戶申辦 |
| 之後又提新案 | 重新停止，不沿用舊結論 |

- 修改位置：`repository.py` 的 `unresolved_identities` 是唯一判斷，`service.py` 的建立申辦與客戶操作清單都使用它。`domain.py` 定義補證代碼，提案人不能使用這個保留代碼。
- 會員自助訂閱呼叫同一個 M01 命令，因此一併停止，不需修改訂閱模組。
- PostgreSQL 與記憶體使用同一判斷，只讀既有欄位，不需改資料表。
- 沒有新舊並存：客戶操作清單改為必須傳入待釐清名單，全部呼叫端已更新，原本寫死的補證字串也改用同一常數。

### 採用的假設

- **只停止新帳號，不停止既有客戶。** 否則任何人填入他人電話，就能讓既有客戶無法申辦。人工提案時，停止的是被提議併入的一方。
- **新約、續約、升級與重新啟用都停止。** 規格只寫「新承接」，沒有列出例外。
- **已建立的申辦不自動取消。** 仍可查詢與撤回。後續簽約與接受屬 M02，本卡未加入阻擋。

## 驗證

環境為本 VM，Python 3.12.3，合成資料。產品程式與新測試的實跑版為 `3554d86a`，其後只改本文。

| 命令（`python -m pytest -q -p no:cacheprovider` 加下列路徑） | 退出碼 | 結果 |
| --- | ---: | --- |
| `tests/modules/customer_identity_application/test_ux5_recorded_gap_fix.py`，修正前 | 1 | 9 失敗 |
| 同上，修正後 | 0 | 9 通過，0 略過 |
| `tests/modules/customer_identity_application`，修正前且不含新測試 | 0 | 170 通過，24 預期失敗，0 略過 |
| 同上，修正後 | **1** | 178 通過，21 預期失敗，**1 失敗、3 錯誤**，0 略過。原因見待補範圍 |
| `qa/test_ux_v4_profile.py qa/test_ux_v4_subscriptions.py` | 0 | 18 通過，0 略過 |
| `qa` 其餘檔案 | 未記錄 | 285 案全部通過，0 略過。退出碼被管線遮蔽，由 CI 重跑確認 |
| `tests/modules/matching tests/modules/aml_cft/test_ux5_subflow_behavior.py` | 未記錄 | 271 通過，12 略過。略過為既有的 matching PostgreSQL 案例，由 hosted job 執行 |
| `tests/modules/ux5_subscription` | 未記錄 | 12 通過，10 既有預期失敗 |

其他模組測試與瀏覽器未在本機執行，留給 CI。

- **PostgreSQL**：以既有 DEV-10 的一次性資料庫 fixture 執行臨時探針，通過。每次停止只增加一筆稽核，申辦維持零筆。補證後仍停止，判定不同人後只建立一筆，重送不增加。探針未提交，避免新增須登錄 `ci.yml` 的檔案。
- **破壞測試**：執行期替換產品判斷，四種都被新測試偵測：補證後即放行、連同既有客戶停止、結論後仍不放行、操作清單仍提供申辦。

| 驗收 | 對應案例（省略 `test_`） |
| --- | --- |
| 資料版本、稽核與副作用次數 | 全部經 `held` 與 `opened` 核對 |
| 原資料可追溯，舊結論不套用 | `asking_for_evidence_does_not_answer_the_question`、`a_suspected_account_waits_and_the_known_customer_does_not` |
| 未授權角色、過期版本、同命令重送 | `members_and_other_roles_cannot_go_around_the_hold`、`asking_for_evidence_does_not_answer_the_question`、`an_earlier_application_is_kept_but_cannot_absorb_a_new_one` |
| 兩種儲存一致 | `postgres_rows_give_the_same_answer`，只模擬資料庫回傳列，另有上述 PostgreSQL 探針 |

## 待補範圍

需要補入 `tests/modules/customer_identity_application/test_ux5_profile_subflow_behavior.py`，修改三處，不放寬斷言：

1. `d_e01_gap_new_applications_wait_for_the_identity`：移除 G19 的預期失敗標示並改名，改為直接核對 `409 identity_review_pending`。
2. `contracted` 前置：原本讓兩個同電話的客戶各自完成簽約，第二人現在會被正確阻擋，造成三案錯誤。改為兩人各用自己的電話完成簽約，再提出疑似重複案。
3. `d_e02_a_blocked_merge_leaves_both_customers_and_contracts_as_they_were`：判定不同人後，明確核對唯一差異是來源客戶恢復 `create_application`，其餘仍須完全相同。

已在範圍外的暫存副本套用這三處並執行：16 通過，23 預期失敗，0 失敗。建議同時補入 `ux5-profile-subflow-behavior.md`，把 G19 標為已修正。

## 接回 UX5-PROFILE 的剩餘缺口

DEV-11 共列 24 項，G19 以外的 23 項仍在，逐項實際輸出與修改位置見 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)：

| 子流程 | 剩餘缺口 |
| --- | --- |
| UC-01-A | G1 完成核對、G2 有效 Profile、G3 衝突原件、G4 結論待重審、G5 舊版讀回 |
| UC-01-B | G6 同步調查、G7 同版重驗、G8 附件大小、G9 來源未知仍可索件、G10 缺檔與損壞分流 |
| UC-01-C | G11 結案、G12 更正欄位核對、G13 顯示客戶回覆、G14 補充說明、G15 停止追蹤、G16 取消原因 |
| UC-01-D | G17 提案人自核、G18 新收件歸戶、G20 本人驗證依據、G21 待釐清狀態、G22 影響表、G23 契約歸屬、G24 併後契約可見 |

- G21 只剩案件狀態：要求補證後，案件仍顯示 `rejected`，但新申辦已會停止。
- 前端尚未依 `identity_review_pending` 提供專屬畫面。
- 母卡的 UX5-FOUNDATION 相依、實機、真實 LegendFlow 與正式驗收都未由本卡完成。
