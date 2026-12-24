# UX5-PROFILE-DEV-12　身分待釐清時停止新承接（G19）

接回 [UX5-PROFILE 工作包](../../../project/ux-v5-workpackets/UX5-PROFILE.md)第 4 節 UC-01-D-E01。缺口編號沿用 [DEV-11 缺口表](ux5-profile-subflow-behavior.md#缺口)。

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
