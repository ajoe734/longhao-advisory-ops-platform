# UX5-FOUNDATION-DEV-3 指派提示操作後的鍵盤焦點

原卡是 UX5-FOUNDATION，成果接回 S00.1「接手；轉派」。依據是原卡對 `dda3aa83` 的 Windows 重驗報告（主工作區 `.orchestrator/evidence/ux5-foundation-dda3aa834892/report.md`）的 F1、F2。本卡不登錄 `operational_acceptance_sha`，也不代表原卡通過驗收。

## 版本

- 基準：`d15660944377d3404edb2dbf25505da8796eadf8`（origin/dev，已確認含 `9e32f42a` 與 `4c9b3186`）。
- 程式與 DOM 測試：`93f80ed5bc5af05876c13219bb8c2298bd56c3ad`，之後未再修改。
- 同步 dev：`a418f5e54de44b2a0153dbfc7564b2f3800d5c4b`，以一般合併帶入 #479、#480，兩者只新增其他模組的測試與說明文件。
- pytest 檔：`9dc9d9ecf8bd741372e4a75491174fa03286d60e`，下列本機結果都在這個內容上執行。
- 候選：上述提交之後只修改本文件的提交。文件無法寫入自己的 SHA，完整候選 SHA 以 PR head 與 handoff 紀錄為準。

## F1 的修正

原因：按鈕按下後被 React 移除，沒有接手焦點的對象。原本只有「取消」與「確認」在 `close()` 個別處理。

[assignment.tsx](../../../apps/admin/src/shell/assignment.tsx) 改為一套機制，`close()` 的個別處理已刪除：

- `handsOver`：掛在本檔會消失的按鈕、表單、提示與區塊上。元素移除前，先判定焦點是否在它裡面。
- `land`：唯一決定落點的地方。只在焦點確實落到 BODY 時移動，使用者已移到別處就不搶。

落點依序取第一個存在的：

1. 該工作的「責任指派」區塊，也就是發出指派的操作所在。提示與剩餘按鈕都在這個區塊內。
2. 該工作在清單上的標題按鈕。
3. 該工作的提示容器。
4. 清單第一列的標題按鈕，空清單的「清除篩選」，或載入失敗的「重新載入」。
5. 主內容區 `#main`。

兩點與任務說明的字面不同，請 reviewer 判斷：

- **落點在同一次畫面更新完成後才選，不是移除前選定。** 轉派完成後清單會重讀，原列與區塊可能同時消失，提示則移到清單上方。先選定的落點可能一起被移除。
- **「清單標題」用的是清單第一列的標題按鈕。** 頁面標題「我的工作」在 `App.tsx`，不能取得焦點，也不在本卡範圍。

同一機制也補上了報告未列的兩種遺失：「重新核對」按下後，以及區塊隨清單重讀消失後。

指派請求、冪等鍵、版本檢查與 `Assignments` 類別都沒有修改。

## 測試

[ux5-assignment-focus.test.mjs](ux5-assignment-focus.test.mjs) 自行建置並掛載正式 App，只模擬 HTTP。jsdom 不會把 Enter 轉成點擊，所以測試先讓按鈕取得焦點，再送出 Enter 按鍵事件與點擊。

| 驗收項 | 案例 | 基準版 | 修正版 |
|---|---|---|---|
| 「知道了」後焦點不落 BODY | 1、4、7（接手、轉派、搶接手失敗） | 失敗，焦點在 BODY | 通過 |
| 結案時的「查詢原筆」 | 2、5 | 失敗，焦點在 BODY | 通過 |
| 「以原請求重送」 | 3、6 | 失敗，焦點在 BODY | 通過 |
| 原列已消失、清單變空、提示不屬於選取列、清單載入失敗 | 8、9、10、11 | 失敗，焦點在 BODY | 通過 |
| 「取消」與「重新核對」 | 13 | 失敗於「重新核對」 | 通過 |
| 較晚回來的查詢結果不搶焦點 | 12（防止過度修正） | 通過 | 通過 |
| 提示仍可讀出 | 1 至 8、11 核對提示內容、`status` 或 `alert` 角色，且未被隱藏 | 焦點先失敗，未單獨判定 | 通過 |
| 不新增第二筆指派 | 2、5 只送 1 次。3、6 兩次的識別碼、版本、內容相同，只有 1 筆紀錄 | 焦點先失敗，未單獨判定 | 通過 |

基準版 13 案為 12 失敗、1 通過。修正版 13 案全數通過，零略過。

[test_ux5_assignment_focus.py](test_ux5_assignment_focus.py) 讓 CI 的「Module test suites」也執行同一組案例。它逐案核對三個操作在接手與轉派後都通過，並要求零失敗、零略過。

### 重現命令

在儲存庫根目錄執行，須先 `npm install --prefix apps/admin`：

```bash
npm run build --prefix apps/admin
python -m pytest -q -p no:cacheprovider tests/modules/shell/
node --test --test-reporter=tap tests/modules/shell/ux5-assignment-focus.test.mjs
node --test --test-reporter=tap apps/admin/tests/workbench-assignment.test.mjs
node --test --test-reporter=tap apps/admin/tests/workbench-return-focus.mjs
node --test --test-reporter=tap apps/admin/tests/foundation.test.mjs
python -m pytest -q -p no:cacheprovider qa/test_ux_v5_foundation.py qa/test_ux_v5_workbench_assignment.py qa/test_ui_registry.py

# 基準版重現，請在乾淨副本執行
git checkout d15660944377d3404edb2dbf25505da8796eadf8 -- apps/admin/src/shell/assignment.tsx
python -m pytest -q -p no:cacheprovider tests/modules/shell/
```

### 本機結果（Node 22.23.5，Python 3.12）

| 項目 | 結果 |
|---|---|
| `npm run build --prefix apps/admin` | 退出 0 |
| `pytest tests/modules/shell/` | 修正版 1 過、退出 0。基準版 1 敗、退出 1，內含 12 案敗、1 案過 |
| `ux5-assignment-focus.test.mjs` | 13 過、0 敗、0 略過 |
| `workbench-assignment.test.mjs` | 30 過、0 敗、0 略過 |
| `workbench-return-focus.mjs` | 10 過、0 敗、0 略過 |
| `foundation.test.mjs` | 108 過、0 敗、1 略過（需要 Chrome 的案例，只在 CI 執行） |
| pytest：`qa/test_ux_v5_foundation.py`、`qa/test_ux_v5_workbench_assignment.py`、`qa/test_ui_registry.py` | 51 過、0 略過 |

未驗：真實瀏覽器、螢幕報讀與焦點框像素。本機不可啟動瀏覽器，由原卡在 Windows Chrome、Edge 三種寬度重驗。

## CI

`147b23c5` 的 `contracts-and-documentation` 在「Module test suites」中止：`tests/modules/shell/` 當時沒有 pytest 測試，pytest 退出 5。之後的宿主檢查、build、公開儲存庫檢查、工作樹計畫、空白檢查都沒有執行。加入 pytest 檔後不需改 `ci.yml`。

舊 SHA 的結果不沿用。候選的 CI 結果無法寫入候選自己的文件，請看 PR #481 head 的檢查與 handoff 紀錄。

## F2 逐項判讀：對照表資料過時，不是程式缺口

| 報告所列 | 判讀 | 依據 |
|---|---|---|
| 接手、轉派的 `control` 為 null | 對照表過時 | `assignment.tsx` 的 `AssignmentPanel` 已有兩個按鈕，由 `workbench.tsx` 掛載在 `/work` |
| `gap` 寫沒有接手、轉派控制項 | 對照表過時 | 同上，由 #454（`4c9b3186`）加入 |
| `code_sha` 早於 #454 | 對照表過時 | 表格描述 `ea499d74`，在該版本是正確的 |
| 既有測試不會失敗 | 測試的既定設計，不是缺陷 | `test_mode_rows_quote_code_mounted_at_the_recorded_revision` 刻意只核對表格記錄的版本 |

本卡不修改對照表，留待接回原卡 UX5-FOUNDATION 處理。需要修改的是 `project/ux-v5-evidence/UX5-FOUNDATION/screen-modes.json` 與同目錄的 `screen-modes.md`。

重現：

```bash
python3 -c "import json;d=json.load(open('project/ux-v5-evidence/UX5-FOUNDATION/screen-modes.json'));r=d['screens'][0];print(d['code_sha'],r['screen_id'],r['actions'],r['gap'])"
```

建議修法：

1. `code_sha` 改為 `4c9b3186b975ec2c51cb6eb2273de2160450fe82`。它與 `ea499d74` 之間，`apps/admin/src` 只有 `shell/` 的三個檔案不同，其他 59 列不必重讀。
2. S00.1 的接手、轉派：`control` 分別填「接手」、「轉派」，`file` 填 `apps/admin/src/shell/assignment.tsx`。
3. S00.1 的 `status` 改為 `implemented`，`gap` 改寫為：接手與轉派在右側「責任指派」區塊，沒有這類命令的來源不顯示按鈕，改顯示原因，見 `assignment.md`。
4. 執行 `python3 project/ux-v5-evidence/UX5-FOUNDATION/render_screen_modes.py` 重新產生 `screen-modes.md`。

已在臨時副本套用，`pytest qa/test_ux_v5_foundation.py -k mode` 5 項全過。

不建議直接把 `code_sha` 改到最新 dev。之後 #464 改了 S03.2、#478 改了 S20.3，例如 S20.3 仍寫「沒有展延核定」。改到最新版須一併重讀這些列，但測試不會提醒，因為它只核對引用的文字仍在程式內。

## 接回原卡

合併後由原卡依上節更新對照表，再以包含本修正的新 dev SHA，重驗 F1、F2 與 Windows Chrome、Edge 三種寬度，再交 Antigravity2 複審。F3 由原卡 reviewer 判斷，本卡未處理。
