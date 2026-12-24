# UX5-MATCH-DEV-20｜無匹配結果可登記釐清

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W03 的 UC-03-B 步驟 2。缺口編號沿用 [DEV-19 缺口表](ux5-matching-subflow-behavior.md)。首輪交審，沒有既有退修。母卡、原候選與外部驗收都沒有變動。

**選定 G6：有效的無匹配結果不能開啟釐清。**

## 7 項需修改的重跑結果

基準 `origin/dev@b5437d063c807591f95df925000bb54d2dda9246`，已含 `d845030e91c7663f6fd2b10eaa4c929ee66282e8`。7 項全部重現，沒有一項已被修正。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --runxfail --tb=line \
  tests/modules/matching/test_ux5_matching_subflow_behavior.py \
  -k "saved_deadline or profile_changed or disputed_no_match or source_timeout or failed_sync or denial_for_another or service_resumes"
```

退出 1，7 失敗、18 未選取。7 項都停在 `SpecGap`，前置步驟沒有失敗。

| 編號 | 最新主線的實際輸出 | 能否在本卡範圍修正 |
|---|---|---|
| G4 | 回應 15 個欄位都沒有資料期限 | 不能。`PortfolioMatchingStaffView` 不允許額外欄位，要改共用契約與 `apps/admin` |
| G5 | 同上，沒有 Profile 更新時點 | 不能。原因同 G4，另須先決定以哪個時點為準 |
| **G6** | 409 `matching_clarification_unavailable` | **能。只需改 `service.py` 的一個判斷，回應欄位不變** |
| G10 | 500 | 能，但優先序較低。逾時時讀取與命令都失敗，舊結論不會被拿來使用 |
| G11 | 匹配 0、分母 1 | 不能。同步失敗與正常的空目錄讀起來相同，事後的來源中斷也不能證明先前判斷有誤。須先核定標記誤判的依據 |
| G15 | 原服務變 `suspended` | 不能。要改 `synthetic_projections.py` 與 M02 `_gates_satisfied` |
| G16 | 恢復適合後仍為 `suspended` | 不能。要改 M02 `_compute_target` |

選 G6 的理由：範圍內只有 G6 與 G10 可完整修正。G6 使客戶對排除原因有疑問時，錯誤事實造成的無匹配仍沿用，審查人卻無法在該次評估留下疑點，最接近優先處理的條件。

## 修正前重現

[test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py) 經 `create_app` 的 HTTP 路由執行。下列結果是產品程式尚未修改時的輸出。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/matching/test_ux5_recorded_gap_fix.py
```

退出 1，5 失敗、1 通過、0 略過。5 項都是登記釐清時收到：

```text
409 {"code":"matching_clarification_unavailable","detail":"重新整理匹配結果後再送出釐清。","retryable":false}
```

通過的一項是既有保護：過期結果與沒有待釐清事項的結果都要拒絕。
