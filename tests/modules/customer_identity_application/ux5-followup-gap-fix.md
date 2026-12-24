# UX5-PROFILE-DEV-13　兩邊都有契約或款項時停止合併（G23）

接回 [UX5-PROFILE 工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)第 4 節 UC-01-D-E02。缺口編號沿用 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)。

## 選定項目

選 **G23**：兩個主檔都有生效契約與款項，覆核人仍可一鍵合併。規格要求完成逐項歸屬決定才合併。

| 優先順序 | 對應缺口 | 決定 |
| --- | --- | --- |
| 1. UC-01-D-E02 兩主檔契約或資金矛盾仍可合併 | G23 | **選定**。M01 已有讀取契約與款項摘要的介面，既有 409 與 503 格式即可回覆，不需改契約、畫面、資料表或其他模組 |
| 2. UC-01-A-E02 新版到達後舊結論仍可送出 | G4、G5 | 不選。送出舊版已會被拒（DEV-11 通過案例）。剩餘的 G4 須改 M03，G5 須改共用契約與畫面 |
| 3. UC-01-A-E01 同事件不同內容覆蓋原件 | G3 | 不選。原件不會被覆蓋（DEV-11 通過案例）。剩餘的是保留衝突內容，需要新的資料表與契約 |
| 4. UC-01-D-E01 身分未確認仍可承接 | G19 | 不重做。DEV-12 已修正 |

## 既有缺口在最新主線的重現結果

版本 `origin/dev@b6e802fe55aaae57e93d9c9aae2c5d161d998947`，已含 `b799d46aef3394e50c0016e3355b88009b116f8a`。**DEV-12 之後剩餘的 23 項全部仍可重現**，命令退出碼 1，23 failed，都是 `GapObserved`，沒有前置步驟錯誤：

```bash
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory: \
  python -m pytest -q --runxfail --tb=line -p no:cacheprovider \
  tests/modules/customer_identity_application/test_ux5_profile_subflow_behavior.py -k gap
```

| 缺口 | 實際輸出 |
| --- | --- |
| G1 完成核對 | 操作只有 `request_legendflow_correction` |
| G2 有效 Profile | `[]` |
| G3 衝突原件 | 409 後工作清單不變 |
| G4 結論待重審 | 改版後 KYC 仍為 `approved` |
| G5 舊版讀回 | 只有第 2 版 |
| G6 同步調查 | 操作只有 `request_legendflow_correction` |
| G7 同版重驗 | `attachment_unreadable` |
| G8 附件大小 | 422 `unsupported fields: size_bytes` |
| G9 來源未知仍可索件 | 202 `queued` |
| G10 缺檔與損壞分流 | 兩者狀態、代碼與操作相同 |
| G11 結案 | `validated`，沒有任何操作 |
| G12 更正欄位核對 | 202，接受 `no_such_question` |
| G13 顯示客戶回覆 | 工作項目不變 |
| G14 補充說明 | `correction_already_open` |
| G15 停止追蹤 | 更正要求仍為 `sent` |
| G16 取消原因 | 申辦讀取沒有原因欄位 |
| G17 提案人自核 | 200 `applied` |
| G18 新收件歸戶 | 仍掛在已停用的客戶 |
| G20 本人驗證依據 | 200 `applied` |
| G21 待釐清狀態 | `rejected` |
| G22 影響表 | 只有客戶編號、狀態與人員 |
| **G23 契約歸屬** | **200 `applied`** |
| G24 併後契約可見 | `[]` |

## 最小重現

產品程式未改，版本同上，新測試檔 26 failed、10 passed，退出碼 1：

```text
$ python -m pytest -q --tb=line -p no:cacheprovider \
    tests/modules/customer_identity_application/test_ux5_followup_gap_fix.py
E   AssertionError: (200, 'applied')      # 18 案：應為 409，實際已合併
E   AssertionError: (200, 'applied')      # 7 案：契約或款項讀不到，應為 503，實際已合併
E   AttributeError: 'StoreState' object has no attribute 'linked_customers'
26 failed, 10 passed
```

通過的 10 案是修正後也必須維持的行為：已了結的紀錄不阻擋合併，其他判定不依賴外部來源。

上述輸出來自 `a259956d`。之後新增兩案，分別核對監測標籤與正式組裝，新測試檔現為 38 案。

## 修正內容

核准合併前，先查兩邊客戶的契約（M02）與款項（M14）。兩邊都有未了結的紀錄就停止。

| 情境 | 結果 |
| --- | --- |
| 兩邊都有未了結的契約或款項 | `409 merge_ownership_unresolved`，留一筆拒絕稽核。案件仍待覆核、版本不變，兩邊資料不變 |
| 只有一邊有，或兩邊都沒有 | 照常合併，契約與款項保留原客戶編號 |
| 契約或款項讀不到、過期或缺少其中一項 | `503 merge_impact_unavailable`，可重試。沿用 M01 對來源中斷的既有做法，不留稽核 |
| 一邊由契約與財務人員了結後，重送先前被拒的同一命令 | 成功一次，再重送為零寫入 |
| 判定不同人或要求補證 | 不查來源，行為不變 |

- **先前併入的客戶一併計算**：`repository.py` 的 `linked_customers` 找出兩邊所有已併入的客戶，契約不會因先前合併而漏查。
- **查核期間的變動**：來源在交易外讀取，不佔住 M01 的鎖。交易內會重算關聯客戶，有尚未查過的就回 503。
- **訊息不外露資料**：覆核角色不能讀 M14，因此錯誤只說明需先完成歸屬，不含編號或金額。
- **監測**：這種 503 記在 `customer_sources`，不再算成身分驗證服務中斷（`http.py`）。
- **沒有新舊並存**：核准合併只有 `decide_customer_merge` 一個入口，判斷直接加在其中，沒有旁路或強制合併選項。這項判斷原本不存在，所以沒有舊判斷要刪。
- `domain.py` 與 `postgres_repository.py` 不需修改。

### 採用的假設

- **「矛盾」指兩邊都有未了結的契約或款項。** 規格沒有定義，也沒有逐項歸屬的命令，所以由契約與財務人員以既有命令了結其中一邊。
- **視為已了結**：契約 `expired`、`terminated`；款項 `failed`、`refunded`；退款 `confirmed`、`accounting_adjusted`、`closed`、`rejected`。其他狀態一律阻擋，包括日後新增的狀態。
- **已知限制**：讀取來源後到提交前，M02 或 M14 新增的紀錄不會被發現。要完全排除須跨模組鎖定，不在本卡範圍。

## 正式組裝

| 組裝方式 | 契約與款項來源 | 結果 |
| --- | --- | --- |
| `create_app` 加合成資料（開發與測試的預設） | `plugin.py` 接上 `SyntheticCustomer360Sources`，直接讀 M02 與 M14 | **已接上**。一般合併 200；拿掉 M02 或 M14 任一個就回 503，接回後成功 |
| 正式主機 `M01Host` | 由主機注入，缺少或使用替身就拒絕啟動 | **repo 內還沒有正式實作**，產品程式也還沒有組出這個主機 |

- 第一列由 `the_mounted_application_reads_contracts_and_money_itself` 驗證，沒有替換任何來源。不需修改 `app.py` 或其他領域模組。
- 第二列是既有狀況，客戶 360 也受影響。正式環境接上 M01 時，注入的來源必須回報 `contracts` 與 `finance`，否則核准合併一律回 503，不會誤放行。

## 驗證

環境為本 VM，Python 3.12.3，合成資料，未啟動伺服器或瀏覽器。前置變數同上，命令為 `python -m pytest -q -rsx -p no:cacheprovider` 加路徑。

| 版本 | 範圍 | 退出碼 | 通過 | 預期失敗 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `a259956d` | 新測試檔，修正前（36 案） | 1 | 10 | 0 | 26 | 0 |
| `89f7238e` | 新測試檔，修正後（36 案） | 0 | 36 | 0 | 0 | 0 |
| `f1b3828a` | `tests/modules/customer_identity_application` 全套，含新測試 38 案 | 0 | 219 | 22 | 0 | 0 |
| `f1b3828a` | `qa/test_ux_v4_profile.py` | 0 | 13 | 0 | 0 | 0 |

- `f1b3828a` 已含 `origin/dev@e00cba93`，其後只提交說明文件。
- **沒有略過項目**。17 個 DOM 案例與 PostgreSQL 案例都已實跑。DOM 案例使用本 VM 主工作樹已安裝的前端套件。環境缺少前端套件或 PostgreSQL 時，這兩類案例才會略過。
- 22 項預期失敗是文末的剩餘缺口，不計入通過。
- **破壞測試**：在工作樹外的副本以 `89f7238e` 的產品程式逐一改壞七處判斷，全部被新測試偵測：不查款項、不查先前併入的客戶、讀不到視為沒有、逾時視為沒有、略過查核期間的新關聯、只有一邊有也阻擋、未知狀態視為已了結。
- **PostgreSQL**：既有測試使用一次性資料庫，已走過成功合併。409 只在記憶體儲存驗證。

| 驗收 | 對應案例（省略 `test_`） |
| --- | --- |
| 終態、版本、稽核與副作用次數 | 全部經 `held` 與 `merged` 核對 |
| 原資料與舊編號仍可查 | `the_same_case_is_merged_after_one_side_is_settled` |
| 未授權角色與過期版本 | `contracts_and_money_on_both_sides_stop_the_merge` |
| 同命令重送 | 上列兩案、`an_unknown_impact_is_not_an_empty_one` |
| 來源未回報時不合併 | `an_unknown_impact_is_not_an_empty_one` 的六種情形、`the_mounted_application_reads_contracts_and_money_itself` |

## 待補範圍

已全部補上，沒有未處理的檔案。Supervisor 於 2026-12-24 將下列既有檔納入核准範圍：

| 路徑（`tests/modules/customer_identity_application/`） | 修改 |
| --- | --- |
| `test_ux5_profile_subflow_behavior.py` | 只移除 G23 的預期失敗並改名為 `test_d_e02_unassigned_contracts_stop_the_merge`。核對 409、兩筆主檔與案件及版本不變、既有稽核不變且只多一筆拒絕。其他缺口不動 |
| `test_uat.py` 的 `test_uat_m01_008` | 核准前，來源替身明確回報兩邊的契約與款項為空。原斷言不變 |
| `test_ux5_postgres_repository.py` 的 `test_applications_touches_withdrawal_consent_and_alias` | 同上 |
| `ux5-profile-subflow-behavior.md` | G23 標為已修正，剩餘 22 項 |

來源沒有回報不等於沒有契約，否則未接妥的來源會直接放行合併。

## 接回 UX5-PROFILE 的剩餘缺口

G19 與 G23 以外的 22 項仍在，實際輸出見上表：UC-01-A 的 G1 至 G5、UC-01-B 的 G6 至 G10、UC-01-C 的 G11 至 G16，以及 UC-01-D 的 G17、G18、G20、G21、G22、G24。

- G23 只做到阻擋。影響表仍缺（G22），逐項歸屬的命令與畫面也還沒有。
- G24 仍在：只有一邊有契約時可以合併，但併後客戶 360 看不到該契約。契約本身仍可用原編號查詢。
- 母卡的 UX5-FOUNDATION 相依、S00.2、S01.1、S01.2 畫面與全部正式驗收都未由本卡完成。
