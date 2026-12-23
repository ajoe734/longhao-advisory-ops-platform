# UX5-FOUNDATION-DEV-4 對照表更新與證據欄位焦點框間距

原卡是 UX5-FOUNDATION。依據是原卡對 `dda3aa83` 的 Windows 重驗報告（主工作區 `.orchestrator/evidence/ux5-foundation-dda3aa834892/report.md`）的 F2、F3，以及 [DEV-3 的逐項判讀](ux5-assignment-focus.md)。本卡不登錄原卡驗收，也不代表原卡通過。

## 版本

- 基準：`e90f23f6779e2350612c4190952bce7114540a62`（origin/dev），也是對照表新的 `code_sha`。
- 程式、對照表與測試：`e217d8ff4728c89c99a09b171b0519ccc2bf744f`。
- 候選：上述提交之後只新增本文件。文件無法寫入自己的 SHA，完整候選 SHA 以 PR head 與 handoff 紀錄為準。

## F2：60 個模式的核對

舊表描述 `ea499d74`。核對方式：

1. 比對 `ea499d74` 到基準的 `apps/admin/src`，並沿 import 找出每個模式受影響的元件。只有 `shell/`、`features/matching/`、`features/audit/` 與 `styles.css` 有變動。
2. 重讀受影響的畫面。其餘模式的領域元件沒有變動，沿用舊表已審過的判讀，並以程式確認引用的檔案、元件與按鈕文字仍在，且從入口到得了。
3. 舊表引用後端事實的列，另查同一區間的後端變動。S02.1、S02.2、S12.4 的 403，S14.3 的缺路由，以及 S06.1 沒有寫入 `current_report_version_id`，都仍成立。

這是靜態核讀，沒有逐一在瀏覽器操作。結果為已有 1、部分 54、missing 5。改了 15 列：

| 模式 | 更新 |
|---|---|
| S00.1 | 改為「已有」。接手、轉派填入 `shell/assignment.tsx` 的按鈕，並寫明哪些來源不提供（#454） |
| S03.1、S03.2 | 加入受影響契約查詢（#464）。後端組裝沒有提供契約來源，目前只會顯示「契約影響未知」。三個設計動作仍缺 |
| S20.3 | 移除「沒有展延核定」，加入展延申請與獨立核定（#478） |
| S12.4、S14.1、S14.2、S19.3 | 補上「我的工作」也能認領、指派或改派（#454） |
| S02.2、S18.2 | 後端已有恢復訂閱與使用審查，畫面未接線 |
| S13.1、S13.2、S13.3、S15.3、S16.3 | 仍為 missing，補上來源位置。S13.1 另註明後端規則已有，但沒有 HTTP 路由 |

需留意：

- 同目錄的 `README.md` 仍寫「部分 55、已有 0」，那是 `ea499d74` 的紀錄，不在本卡範圍，未改。
- PR #482 會把恢復訂閱接到型錄畫面。它合併後，S02.2 的「畫面未接線」就過時，須由該領域更新該列與 `code_sha`。

## F3：證據 ID 欄位

原因：`assignment.tsx` 的欄位標籤與按鈕是同一行的相鄰元素，JSX 會去掉兩者之間的換行，所以間距是 0。按鈕畫在後面，蓋住欄位右側 4px 的焦點框（2px 線加 2px 外距）。

修正：`styles.css` 加一條 `.work-detail label + button`，左距用既有的 `--space-2`（8px）。`assignment.tsx`、焦點樣式與控制項尺寸都沒有改。

- **其他使用處：** `.work-detail` 另用於 `SecurityIncidentWorkbench.tsx` 與 `VendorGovernanceWorkbench.tsx`，兩者都沒有「標籤後緊接按鈕」的結構，不受影響。沒有選用範圍更大的 `.workbench`。
- **寬度推算：** 依原報告截圖，1280 時該列約用 371px。加 8px 後仍小於 1440 時最窄的面板內容寬約 454px，預期三種寬度都不換行，須實機確認。
- **在途寫入者：** 其他進行中與待審任務都沒有改 `styles.css`。未關閉的 PR #148 有改（最後更新 2026-12-15），但它的控制項尺寸與 `.screen` 內距修改已在 dev。

**同因但未修，請 reviewer 判斷：** 同檔的「接手」與「轉派」、「查詢原筆」與「以原請求重送」同時出現時，間距也是 0，前一顆按鈕的焦點框右側應會被遮住。原報告沒有測到這兩種組合，也不在本卡驗收項內。

## 驗收對照

| 驗收項 | 證據 | 基準版 | 修正版 |
|---|---|---|---|
| 60 模式逐項對照，過時項目更新 | 上節，`test_rows_changed_since_the_first_table_are_refreshed` | 失敗 | 通過 |
| JSON 與 MD 一致 | `test_markdown_lists_the_same_sixty_rows`，直接讀 MD，不經產生器 | 通過 | 通過 |
| 數量與唯一性 | `test_sixty_unique_modes_match_the_design` | 通過 | 通過 |
| 引用的檔案與元件存在 | `test_references_exist_in_the_current_tree`，60 案 | 通過 | 通過 |
| 缺的模式標示為缺並附來源 | `test_missing_modes_say_so_and_give_the_source_location` | 失敗 | 通過 |
| 間距容納 4px 焦點框 | `ux5-evidence-focus-ring.test.mjs` 第 1 案 | 失敗，間距 0px | 通過，8px |
| 焦點樣式、尺寸與按鈕功能不變 | 同檔第 2 案 | 通過 | 通過 |
| DEV-3 焦點恢復 | `ux5-assignment-focus.test.mjs` | 未重跑 | 13 案通過 |

基準版通過的案例用來防止退步，不是缺陷重現。引用測試只要求檔案、元件與 route 現在仍存在。按鈕文字由既有的 `qa/test_ux_v5_foundation.py` 依 `code_sha` 核對，避免其他任務改文字就讓本套件失敗。

## 重現命令

在儲存庫根目錄執行，須先 `npm install --prefix apps/admin`，`python` 須已安裝專案相依套件：

```bash
npm run build --prefix apps/admin
python -m pytest -q -p no:cacheprovider tests/modules/shell/
python -m pytest -q -p no:cacheprovider qa/test_ux_v5_foundation.py qa/test_ux_v5_workbench_assignment.py qa/test_ui_registry.py
node --test --test-reporter=tap tests/modules/shell/ux5-evidence-focus-ring.test.mjs
node --test --test-reporter=tap tests/modules/shell/ux5-assignment-focus.test.mjs

# 基準版重現，請在乾淨副本執行
git checkout e90f23f6779e2350612c4190952bce7114540a62 -- apps/admin/src/styles.css project/ux-v5-evidence/UX5-FOUNDATION
python -m pytest -q -p no:cacheprovider tests/modules/shell/test_ux5_screen_modes.py
node --test --test-reporter=tap tests/modules/shell/ux5-evidence-focus-ring.test.mjs
```

## 本機結果

| 項目 | 結果 |
|---|---|
| admin build | 退出 0 |
| `tests/modules/shell/` 與上列三個 `qa` 檔 | 116 過、0 敗、0 略過 |
| `ux5-evidence-focus-ring.test.mjs` | 修正版 2 過、0 略過。基準版 1 敗、1 過 |
| `test_ux5_screen_modes.py` | 修正版 64 過。基準版 2 敗、62 過 |
| `ux5-assignment-focus.test.mjs` | 13 過、0 略過 |
| `workbench-assignment.test.mjs`、`workbench-return-focus.mjs` | 30 過、10 過，都是 0 略過 |
| `foundation.test.mjs` | 108 過、1 略過（需要 Chrome 的既有案例，只在 CI 執行） |
| `ux5-vendor-workbench`、`ux5-security-incident-workbench` | 24 過、32 過。`python3` 須指向已裝相依套件的環境 |
| `validate_docs.py`、`check_public_repository.py` | 通過 |

`ux5-evidence-focus-ring.test.mjs` 由 CI 的 `tests/modules/*/ux5-*.test.mjs` 執行，對照表測試由「Module test suites」執行。候選的 CI 結果請看 PR head。

## 待實機重驗

jsdom 沒有版面，以上只證明結構與樣式規則，**不是實機通過**。合併後由原卡以新的 dev SHA，在 Windows Chrome、Edge 的 1280、1440、1600 三種寬度確認：

1. 研究簽署轉派表單的「證據 ID」焦點框四側完整，按鈕沒有換行或超出面板。
2. 「建立合成證據」的焦點框四側完整，按下後欄位填入證據編號。
3. DEV-3 的指派提示焦點恢復（F1）。
4. 「接手」與「轉派」、「查詢原筆」與「以原請求重送」並列時的焦點框。

完成後再向 Antigravity2 提出新的驗收請求。
