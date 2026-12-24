# UX5-OPS-DEV-27　修正 G4：原業務已更新，舊版本仍可執行恢復命令

**狀態：已選定並重現，尚未修正。**

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md)第 4 節 UC-21-C，案例 UX5-UC-21-C-E02。缺口來自 [UX5-OPS-DEV-25](ux5-ops-subflow-behavior.md#缺口)，前一張修正卡是 [UX5-OPS-DEV-26](ux5-recorded-gap-fix.md)。原卡 UX5-OPS 的狀態、候選與外部驗收不變。

## 既有缺口在最新主線的重現結果

基底 `origin/dev@b6e802fe`，含 `0d05083221ad4597baebe8fded78601e0ca85200`。取 DEV-25 文末的重現程式，不改內容直接執行：

```bash
export PATH=<專案根目錄>/.venv/bin:$PATH
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/recovery/ux5-ops-subflow-behavior.md > /tmp/ux5_ops_gaps_dev27.py
PYTHONPATH=$PYTHONPATH:tests/modules/recovery python3 -m pytest -q --tb=line -p no:cacheprovider --rootdir=. /tmp/ux5_ops_gaps_dev27.py
```

退出 1，18 例失敗。G6 的失敗來自該程式的輔助函式要求圍堵者驗證得到 200，現在是 403，缺口已由 DEV-26 修正。其餘 17 項仍在。

| 缺口 | 結果 | 本卡是否選用 |
| --- | --- | --- |
| **G4** 原業務已更新，舊版本仍可執行（C） | 仍在 | **選定** |
| G2 無恢復方案、送核與結案（C） | 仍在 | 否。需要新動作與新欄位，須改共用契約 |
| G3 付款、發布與同步沒有恢復清單（C） | 仍在 | 否。需要新的 `kind` 列舉值，須改共用契約 |
| G1 三類事件未登錄（D、E、F） | 仍在 | 否。須改 `events/registry.json` |
| G5 三類案件沒有清單（D、E、F） | 仍在 | 否。需要新路由與權限矩陣 |
| G6 圍堵者自行驗證（D） | 已修正 | 不重做 |
| G7 範圍擴大後不再顯示原圍堵（D） | 仍在 | 否。呈現方式待資安核定 |
| G8 未說明待補項目、G9 保存期滿無法再處理（E） | 仍在 | 否。G8 需要新欄位，G9 依 OPS-02 核定 |
| G10 同一供應商服務可重複核准（F） | 仍在 | 否。優先順序在 G4 之後 |
| G11 核准無到期日、G12 原評估查不到、G13 退出不能轉事故（F） | 仍在 | 否。需要新欄位或新動作 |
| G14 演練無申請核准、G15 無目標比較、G16 失敗報告不完整、G17 財務還原（G） | 仍在 | 否。在 `scripts/` 與其他模組，G15 另依 OPS-01 核定 |
| G18 還原後重送交付（G） | 仍在 | 否。根因在 `legendflow_delivery/service.py` |

選 G4 的理由：任務卡把「UC-21-C 舊版本仍可執行」列為第一優先，根因只在 `recovery/service.py`，不需新欄位、契約或政策值。同一優先項的「結果未知仍可重送」沒有重現：DEV-25 的 C-E01 仍通過，查詢只用原鍵。

## 修正前重現

測試是 [test_ux5_remaining_gap_fix.py](test_ux5_remaining_gap_fix.py)，經 `create_app` 掛載的正式 HTTP 路由執行，簽署、交付與退款三類都測。

```bash
python3 -m pytest -q -rsf --tb=line -p no:cacheprovider tests/modules/recovery/test_ux5_remaining_gap_fix.py
```

退出 1，7 例失敗、5 例通過、0 略過。失敗都在同一個規格斷言：原業務改為「失敗」或另有新的執行紀錄後，用先前讀到的版本送出命令仍得到 200。

```text
test_ux5_remaining_gap_fix.py:74: in refuse
E   assert (200, None) == (412, 'RECOVE...URCE_CHANGED')
FAILED test_a_new_result_of_the_original_makes_the_held_version_stale[signature|delivery|refund]
FAILED test_a_first_command_also_needs_the_current_original[signature|delivery|refund]
FAILED test_an_unresolved_retry_also_needs_a_reread_and_a_confirmed_refund_ends_it[refund]
7 failed, 5 passed
```

通過的 5 例是既有行為，修正時不得退化：同鍵重送、查詢途中到達的結果，以及兩人同時操作。

根因：`_view` 與 `act` 的版本只計調查紀錄。原業務更新不會改變它，因此 `If-Match` 擋不住已過期的判斷。
