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
