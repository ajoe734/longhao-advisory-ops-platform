# UX5-OPS-DEV-27　修正 G4：原業務已更新，舊版本仍可執行恢復命令

**狀態：開發完成，交 Antigravity2 獨立審查。** 本機新增案例、`tests/modules/recovery` 的 Python 全套與 `qa/test_ux_v4_recovery.py` 均退出 0。同版 CI 以 PR 為準。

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

選 G4 的理由：任務卡把「UC-21-C 舊版本仍可執行」列為第一優先，根因只在 `recovery/service.py`，不需新欄位、契約或政策值。同一優先項的「結果未知仍可重送」沒有重現：DEV-25 的 C-E01 在本版仍通過，查詢只用原鍵。

## 修正前重現

測試是 [test_ux5_remaining_gap_fix.py](test_ux5_remaining_gap_fix.py)，經 `create_app` 掛載的正式 HTTP 路由執行，簽署、交付與退款三類都測。

```bash
python3 -m pytest -q -rsf --tb=line -p no:cacheprovider tests/modules/recovery/test_ux5_remaining_gap_fix.py
```

最終案例放到修正前的產品碼（`34425cb8` 的匯出副本，`apps/` 與 `b6e802fe` 相同）執行，退出 1，7 例失敗、6 例通過、0 略過。7 例都失敗在同一個規格斷言：原業務已有新結果，用先前讀到的版本送出命令仍得到 200。

```text
test_ux5_remaining_gap_fix.py:74: in refuse
E   assert (200, None) == (412, 'RECOVE...URCE_CHANGED')
FAILED test_a_new_result_of_the_original_makes_the_held_version_stale[signature|delivery|refund]
FAILED test_a_first_command_also_needs_the_current_original[signature|delivery|refund]
FAILED test_a_failure_that_an_unresolved_attempt_reopens_is_still_a_change[refund]
7 failed, 6 passed
```

通過的 6 例是修正時不得退化的既有行為。`34425cb8` 是改產品碼前的重現提交，當時的最後一例與最終版不同，原因見「退款只計結果」。

根因：`_view` 與 `act` 的版本只計調查紀錄。原業務更新不會改變它，因此 `If-Match` 擋不住已過期的判斷。

## 修正

提交 `f902a8a2` 與 `72dd5307`，只改 [service.py](../../../apps/api/src/modules/recovery/service.py) 與 [sources.py](../../../apps/api/src/modules/recovery/sources.py)。

- **版本**：`Original` 新增 `revision`，只增不減。案件版本是上次命令後的版本，加上原業務此後的 `revision` 增量。自己的命令仍固定加 1，前端 `api.ts` 依賴這點。
- **拒絕**：處理命令時，送來的版本與目前版本不同就回 412 `RECOVERY_SOURCE_CHANGED`，不查詢供應商，也不寫入。已被其他恢復命令取代的版本仍回 412 `STALE_AGGREGATE_VERSION`。原業務已完成則維持 409 `RECOVERY_ACTION_UNAVAILABLE`。
- **查詢途中的變更**：查詢本身造成或途中到達的結果會顯示在該次回應，因此算已看過，不使回應的版本過期。
- **重送**：每次命令後的版本都保存，用來找出送出者當時看過幾個命令。同鍵同內容重送因此仍對到原收據，即使原業務之後又有變更。
- **移除**：`expected_version - 1` 換算、`version + 1` 顯示，以及處理函式內另一份狀態還原與種類檢查都已刪除，只剩 `_restore`。模組內搜尋沒有殘留引用。

沒有新增對外欄位、動作、事件或政策值。

### 退款只計結果

退款列在每次執行時都會更新，即使供應商仍未回覆。第一版修正直接採用列版本，結果範圍外的 `tests/e2e/ux5_uat/test_recovery.py` 失敗：該驗收要求未決重試後的案件版本仍是 1，當時列版本是 6。

因此退款的 `revision` 只計已接受的回呼與有結果的執行。未決重試不影響操作者手上的版本，但若它把已到達的「失敗」又改回未知，仍算變更。該驗收檔沒有修改，現在 82 例全過。

簽署與交付沿用列版本。交付的未決重試會增加列版本，操作者需要重讀，這是偏向安全的一側。

## 修正後結果

執行版本 `72dd5307cda8e897562abce6abfebc2e0843921a`，其後的提交只改本文。環境為本 VM，全用合成資料。新測試不連 PostgreSQL。

```bash
P=tests/modules/recovery/test_ux5
python3 -m pytest -q --tb=short -rs -p no:cacheprovider ${P}_{security,privacy,vendor,command}*.py
python3 -m pytest -q --tb=short -rs -p no:cacheprovider ${P}_governance_*.py \
  ${P}_{trusted_governance,recorded_gap_fix,remaining_gap_fix,ops_subflow_behavior,people_restore_drill,restore_drill}.py
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_recovery.py
```

| 執行 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| 新增案例（含於第二段） | 0 | 13 | 0 | 0 |
| 全套第一段，11 個檔案 | 0 | 646 | 0 | 0 |
| 全套第二段，10 個檔案 | 0 | 126 | 0 | 18 |
| **全套合計，21 個檔案** | **0** | **772** | **0** | **18** |
| `qa/test_ux_v4_recovery.py` | 0 | 16 | 0 | 0 |
| DEV-25 重現程式的 G4 | 0 | 1 | 0 | 0 |
| 其他使用恢復資料的測試：分析、v4 驗收、退款子流程、People 職權、Windows 案例資料 | 0 | 66 | 0 | 0，另有既有 xfail 23 |
| `tests/e2e/ux5_uat/test_recovery.py` | 0 | 82 | 0 | 0 |
| `tests/e2e/ux5_uat` 的另外 7 個檔案 | 1 | 435 | 1 | 0 |

最後一列的失敗是 `test_checkout_and_pair_across_tool_product_and_mixed_commits`：它以符號連結呼叫 `python3`，本機虛擬環境因此找不到 pytest。修正前的副本以相同原因失敗，DEV-25 也有記錄。**此例本機未驗**，由 hosted `ux5-uat` 執行。

18 個略過項是既有的 hosted 限定 PostgreSQL 案例，本機未驗：`test_ux5_governance_migration.py` 1 例、`test_ux5_governance_persistence.py` 9 例、`test_ux5_governance_restore_drill.py` 8 例。

| 驗收 | 案例（省去 `test_`） | 核對內容 |
| --- | --- | --- |
| 終態、版本、稽核、副作用 | 全部案例的 `Case.act`、`Case.refuse` | 成功命令恰好加一版、一筆稽核、一則事件。被拒命令不改版本、紀錄、事件、收據與查詢次數，403 另留一筆拒絕稽核。簽署、送出、出款與分錄次數不變 |
| 過期版本遭拒 | `a_new_result_of_the_original_makes_the_held_version_stale`、`a_first_command_also_needs_the_current_original`、`only_one_of_two_readers_of_the_changed_original_can_act` | 原業務更新後 412，重讀後可續行。兩人都重讀時只有一人成立 |
| 結果未知只查原請求 | `an_unresolved_retry_keeps_the_version_and_a_confirmed_refund_ends_it`、`a_failure_that_an_unresolved_attempt_reopens_is_still_a_change` | 只用原供應商鍵查詢，出款送出一次。確認回呼後分錄一筆，案件不再接受命令 |
| 重送與未授權 | `a_retry_returns_its_first_result_after_the_original_changed` | 同鍵重送取回原結果，不增加任何紀錄。同鍵改內容或改版本為 409。業務角色一律 403 |
| 原紀錄未被覆寫 | 上列第二、四列案例 | 失敗結果、先前的調查與最後一次查詢在重讀後都還在 |

開通不在這三類恢復的命令範圍。既有的 `test_refund_observation_cannot_pay_again_post_a_journal_or_reactivate_entitlement` 核對權益不變，仍通過。

## 接回 UX5-OPS

合併後接回 UX5-OPS 第 4 節 UC-21-C 的 UX5-UC-21-C-E02。上表標示「仍在」的項目，除 G4 外都未處理，內容與建議檔案見 [DEV-25 缺口表](ux5-ops-subflow-behavior.md#缺口)。

UX5-FOUNDATION 相依、共用檔協調、S21.2 與 S21.3 畫面，以及全部正式驗收都保留在原卡。
