# UX5-MATCH-DEV-20｜無匹配結果可登記釐清

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W03 的 UC-03-B 步驟 2。缺口編號沿用 [DEV-19 缺口表](ux5-matching-subflow-behavior.md)。首輪交審，沒有既有退修。母卡、原候選與外部驗收都沒有變動。

**選定 G6：有效的無匹配結果不能開啟釐清。**

## 7 項需修改的重跑結果

基準 `origin/dev@b799d46aef3394e50c0016e3355b88009b116f8a`，已含 `d845030e91c7663f6fd2b10eaa4c929ee66282e8`。7 項全部重現，沒有一項已被修正。開工時的 `b5437d063c807591f95df925000bb54d2dda9246` 結果相同。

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

[test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py) 經 `create_app` 的 HTTP 路由執行。以下是把目前測試檔放進上述基準的匯出快照後執行的輸出。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q -rs tests/modules/matching/test_ux5_recorded_gap_fix.py
```

退出 1，6 失敗、1 通過、0 略過。首次提交的重現在 `303ae20efb04d037b5bafdbb9b19a0023f13d208`，當時是 5 失敗、1 通過，之後補了一個過期情境。失敗都是登記釐清時收到：

```text
409 {"code":"matching_clarification_unavailable","detail":"重新整理匹配結果後再送出釐清。","retryable":false}
```

通過的一項是既有保護：無匹配結果過期後重評為合資格，兩次登記都要拒絕。

## 修正內容

只改 [service.py](../../../apps/api/src/modules/matching/service.py) 的 `staff_command`。

- 修正前，只有待釐清的結果，或含待釐清候選的結果，才能登記。修正後，無匹配也可以登記。
- 合資格且沒有待釐清候選的結果仍拒絕。過期或尚未評估的結果也仍拒絕。
- 原判斷 `has_exception` 已取代並移除，模組程式沒有殘留引用。`request_clarification` 只有這一個處理位置，沒有新舊兩套路徑。
- `rules.py`、`domain.py`、`http.py`、共用契約與資料結構都沒有修改。登記釐清不會改變結論、候選或統計。

## 驗收對照

測試名稱省去 `test_`。

| 驗收項 | 測試與核對內容 |
|---|---|
| 終態、版本、稽核與副作用次數 | `a_no_match_is_clarified_once_and_its_conclusion_stands`，涵蓋沒有合資格組合、適合度不適合與 KYC 拒絕。版本只加 1，新增一筆釐清、一筆稽核與一筆事件。申辦、契約、服務與統計都不變 |
| 硬條件先於偏好，原評估可查 | `corrected_facts_give_a_new_evaluation_and_the_disputed_one_stays_on_record`。市場限制在更正後仍排除 model-foreign。兩次舊評估的依據、結論與各自的釐清都能重讀。規則沒有偏好輸入，偏好排序是 DEV-19 的 G2，仍為缺 |
| 未授權角色、過期版本 | `a_refused_dispute_writes_nothing`。六種身分回 403，舊版本回 412，資料零增加 |
| 同一命令重送 | 第一項測試以同鍵重送，內容相同且零寫入。同鍵改送其他命令回 409。失去角色後重送回 403 |
| 過期結論不能登記 | `an_outdated_no_match_is_evaluated_again_before_it_can_be_disputed`。重評後仍無匹配時，釐清只記在新評估 |

以不同鍵再次登記同一評估時，稽核與事件各多一筆，釐清仍只有一筆，版本不變。這是既有的命令紀錄方式，本卡沒有改變。

**反向注入。** 逐次改壞 `service.py` 後執行本檔，再還原。三種錯誤都有測試失敗：任何最新結果都可登記、接受過期結果、同一評估重複登記。

## 實跑結果

Python 3.12.3、pytest 9.2.0，命令同上。受測版本為 `f769f310`，之後只更新說明文件。模組測試分段執行。

| 對象 | 退出碼 | 結果 |
|---|---|---|
| `test_ux5_recorded_gap_fix.py` | 0 | 7 通過、0 略過 |
| `qa/test_ux_v4_matching.py` | 0 | 8 通過、0 略過 |
| `test_ux5_matching_subflow_behavior.py` | 0 | 8 通過、17 xfail、0 略過 |
| `tests/modules/matching` 其餘 12 個 pytest 檔 | 各 0 | 259 通過、12 略過 |
| `node --test tests/modules/matching/*.test.mjs` | 0 | 165 通過、0 略過 |

12 項略過都是既有的 PostgreSQL 多連線案例，只在 hosted CI 執行：`test_ux5_postgres_recovery.py` 8 項、`test_ux5_matching_migration.py` 4 項。

## DEV-19 測試與說明的更新

G6 修正後，DEV-19 的 strict xfail 變成非預期通過。Supervisor 補入範圍後更新兩個檔案：

1. [test_ux5_matching_subflow_behavior.py](test_ux5_matching_subflow_behavior.py)：只刪除 G6 的 `@product_gap` 標記，斷言不變。該案現在是一般回歸測試。
2. [ux5-matching-subflow-behavior.md](ux5-matching-subflow-behavior.md)：註明 G6 已修正，並更新剩餘缺口數與執行結果。

## 未完成與接回

- 畫面還不能使用這項修正。[MatchingScreen.tsx](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 第 248 與 251 行在無匹配時仍停用「請求釐清」。`apps/admin` 不在本卡範圍，須接回 W03 另行修改並驗證。
- 本次只登記有疑點。保存專業判斷結論（G7）與連結網站更正案（G8）仍為缺。
- G4、G5、G10、G11、G15、G16 仍需修改，連同 DEV-19 的 11 項缺一併留在 UX5-MATCH。
- PostgreSQL 案例與單次完整執行以同版 CI 為準，目前尚未執行。母卡的 UX5-FOUNDATION 相依與正式驗收保留。
