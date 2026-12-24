# UX5-FOUNDATION-DEV-4 對照表更新與證據欄位焦點框間距

原卡是 UX5-FOUNDATION。依據是原卡對 `dda3aa83` 的 Windows 重驗報告（主工作區 `.orchestrator/evidence/ux5-foundation-dda3aa834892/report.md`）的 F2、F3，[DEV-3 的逐項判讀](ux5-assignment-focus.md)，以及 PR #488 合併前瀏覽器試驗（`.orchestrator/evidence/ux5-foundation-dev-4-trial-8a35fa481836/report.md`）的 F4。本卡不登錄原卡驗收，也不代表原卡通過。

## 版本

- 修正前的基準：`e90f23f6779e2350612c4190952bce7114540a62`（開工時的 origin/dev）。
- 對照表的 `code_sha`：`9f242240df8eeb9b8d04905d643dabf1c0956235`（合併 #494 後的 origin/dev）。
- 程式、對照表與測試：`7723a65d276cce9d5fcdf5547f0654a62ebf467e`。
- 前兩版：`5222a775c418e2cf53586a0f375aa2c4df35df60`、`8a35fa4818364587e104c6c8cce9664c139ceced`，都卡在 CI 漏登測試檔，見「CI」。
- 候選：上述提交之後只改本文件。文件無法寫入自己的 SHA，完整候選 SHA 以 PR head 與 handoff 紀錄為準。

## F2：60 個模式的核對

舊表描述 `ea499d74`。核對方式：

1. 先比對 `ea499d74` 到 `e90f23f6` 的 `apps/admin/src`，並沿 import 找出每個模式受影響的元件。只有 `shell/`、`features/matching/`、`features/audit/` 與 `styles.css` 有變動。
2. 重讀受影響的畫面。其餘模式的領域元件沒有變動，沿用舊表已審過的判讀，並以程式確認引用的檔案、元件與按鈕文字仍在，且從入口到得了。
3. 舊表引用後端事實的列，另查同一區間的後端變動。S02.1、S02.2、S12.4 的 403，S14.3 的缺路由，以及 S06.1 沒有寫入 `current_report_version_id`，都仍成立。
4. `e90f23f6` 到 `756f85fe` 只有 #482 的型錄畫面與其測試變動，另外重讀 S02.1、S02.2。S02.2 已更新，S02.1 的敘述仍成立。
5. `756f85fe` 到 `9f242240` 只改 `.github/workflows/ci.yml` 與 `tests/e2e/ux5_uat/README.md`，畫面與後端都沒有變動。60 列的判讀沿用，只更新 `code_sha`，並以程式重新確認引用。

這是靜態核讀，沒有逐一在瀏覽器操作。結果為已有 1、部分 54、missing 5。改了 15 列：

| 模式 | 更新 |
|---|---|
| S00.1 | 改為「已有」。接手、轉派填入 `shell/assignment.tsx` 的按鈕，並寫明哪些來源不提供（#454） |
| S03.1、S03.2 | 加入受影響契約查詢（#464）。後端組裝沒有提供契約來源，目前只會顯示「契約影響未知」。三個設計動作仍缺 |
| S20.3 | 移除「沒有展延核定」，加入展延申請與獨立核定（#478） |
| S12.4、S14.1、S14.2、S19.3 | 補上「我的工作」也能認領、指派或改派（#454） |
| S02.2 | 加入「查看恢復條件」與恢復訂閱面板（#482）。正式組裝仍缺權限，會得到 403，因此維持「部分」 |
| S18.2 | 後端已有使用審查，畫面未接線 |
| S13.1、S13.2、S13.3、S15.3、S16.3 | 仍為 missing，補上來源位置。S13.1 另註明後端規則已有，但沒有 HTTP 路由 |

需留意：

- 同目錄的 `README.md` 仍寫「部分 55、已有 0」，那是 `ea499d74` 的紀錄，不在本卡範圍，未改。

## F3：證據 ID 欄位

原因：`assignment.tsx` 的欄位標籤與按鈕是同一行的相鄰元素，JSX 會去掉兩者之間的換行，所以間距是 0。按鈕畫在後面，蓋住欄位右側 4px 的焦點框（2px 線加 2px 外距）。

修正：`styles.css` 的 `.work-detail label + button` 左距用既有的 `--space-2`（8px）。`assignment.tsx`、焦點樣式與控制項尺寸都沒有改。

- **其他使用處：** `.work-detail` 另用於 `SecurityIncidentWorkbench.tsx` 與 `VendorGovernanceWorkbench.tsx`，兩者都沒有「標籤後緊接按鈕」的結構，不受影響。沒有選用範圍更大的 `.workbench`。
- **寬度推算：** 依原報告截圖，1280 時該列約用 371px，加 8px 後仍放得下。合併前試驗（`8a35fa48`）在兩個瀏覽器、三種寬度都量到欄位四側焦點框 100%。
- **在途寫入者：** 其他進行中與待審任務都沒有改 `styles.css`。未關閉的 PR #148 有改（最後更新 2026-12-15），但它的控制項尺寸與 `.screen` 內距修改已在 dev。

## F4：並排的指派按鈕

試驗證實「查詢原筆」與「以原請求重送」、「接手」與「轉派」並排時，前一顆按鈕右側的焦點框是 0%，三種寬度、兩個瀏覽器都一樣。原因與 F3 相同：相鄰按鈕的間距是 0。

修正只在 `styles.css`，與 F3 共用同一條 8px 左距。選擇器依既有的 id 前綴 `assignment-panel:`、`assignment-notice:`，只取其直屬的相鄰按鈕，`assignment.tsx` 不用改。

- **通知有兩個位置：** 在「責任指派」區塊內，或工作不在清單、未選取、清單讀取失敗時移到清單上方，不在 `.work-detail` 裡。以 id 選取可涵蓋兩處。
- **不影響其他按鈕：** 沒有用 `.work-detail button + button`，因為資安事件頁的側欄有連續按鈕，會被內縮。表單的「取消」與「確認」之間本來就有空白，試驗量到四側 100%，維持不變。
- **寬度：** 試驗量到這兩組按鈕右側最少還有 191px，加 8px 預期不換行，須實機確認。

## 驗收對照

| 驗收項 | 證據 | 基準版 | 修正版 |
|---|---|---|---|
| 60 模式逐項對照，過時項目更新 | 「F2」一節，`test_rows_changed_since_the_first_table_are_refreshed` | 失敗 | 通過 |
| JSON 與 MD 一致 | `test_markdown_lists_the_same_sixty_rows`，直接讀 MD，不經產生器 | 通過 | 通過 |
| 數量與唯一性 | `test_sixty_unique_modes_match_the_design` | 通過 | 通過 |
| 引用的檔案與元件存在 | `test_references_exist_in_the_current_tree`，60 案 | 通過 | 通過 |
| 缺的模式標示為缺並附來源 | `test_missing_modes_say_so_and_give_the_source_location` | 失敗 | 通過 |
| 間距容納 4px 焦點框 | `ux5-evidence-focus-ring.test.mjs` 第 1 案 | 失敗，間距 0px | 通過，8px |
| 並排按鈕的焦點框（F4） | 同檔第 3、4 案，第 4 案涵蓋通知的兩個位置 | 失敗，間距 0px | 通過，8px |
| 焦點樣式、尺寸與按鈕功能不變，間距只加在指定按鈕 | 同檔第 2 案 | 失敗，因為還沒有間距 | 通過 |
| DEV-3 焦點恢復 | `ux5-assignment-focus.test.mjs` | 未重跑 | 13 案通過 |

基準版通過的案例用來防止退步，不是缺陷重現。引用測試只要求檔案、元件與 route 現在仍存在。按鈕文字由既有的 `qa/test_ux_v5_foundation.py` 依 `code_sha` 核對，避免其他任務改文字就讓本套件失敗。

## CI

`5222a775` 與 `8a35fa48` 都敗在 `test_ci_integration.py::test_database_job_pins_pg16_preserves_existing_checks_and_covers_all_storage_tests`。原因是 #484、#485 的兩個 PostgreSQL 測試檔沒有登記到 `ci.yml` 的 `TARGETS`。#494 已在 dev 補登，本分支合併後兩檔都在清單內，同一案在本機通過。本卡沒有改 `ci.yml`。

舊候選的 CI 結果不沿用，三項 CI 須在新候選的 SHA 重新通過。

## 重現命令

在儲存庫根目錄執行，須先 `npm install --prefix apps/admin`，`python` 須已安裝專案相依套件：

```bash
npm run build --prefix apps/admin
python -m pytest -q -p no:cacheprovider tests/modules/shell/
python -m pytest -q -p no:cacheprovider qa/test_ux_v5_foundation.py qa/test_ux_v5_workbench_assignment.py qa/test_ui_registry.py
node --test --test-reporter=tap tests/modules/shell/ux5-evidence-focus-ring.test.mjs
node --test --test-reporter=tap tests/modules/shell/ux5-assignment-focus.test.mjs

python -m pytest -q -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k database_job_pins

# F4 修正前重現，請在乾淨副本執行：第 3、4 案失敗
git checkout 8a35fa4818364587e104c6c8cce9664c139ceced -- apps/admin/src/styles.css
node --test --test-reporter=tap tests/modules/shell/ux5-evidence-focus-ring.test.mjs

# 基準版重現，請在乾淨副本執行
git checkout e90f23f6779e2350612c4190952bce7114540a62 -- apps/admin/src/styles.css project/ux-v5-evidence/UX5-FOUNDATION
python -m pytest -q -p no:cacheprovider tests/modules/shell/test_ux5_screen_modes.py
node --test --test-reporter=tap tests/modules/shell/ux5-evidence-focus-ring.test.mjs
```

## 本機結果

除了註明的項目，修正版的數字都在 `7723a65d` 的內容上重跑。

| 項目 | 結果 |
|---|---|
| admin build | 退出 0 |
| `tests/modules/shell/` 與上列三個 `qa` 檔 | 116 過、0 敗、0 略過 |
| `ux5-evidence-focus-ring.test.mjs` | 修正版 4 過、0 略過。換回 `8a35fa48` 的樣式 2 敗、2 過；換回 `e90f23f6` 的樣式 4 敗 |
| `test_ux5_screen_modes.py` | 修正版 64 過。基準版 2 敗、62 過，S02.2 的斷言在 `5222a775` 的對照表上失敗（這兩項是先前的結果，本輪未重跑） |
| `ux5-assignment-focus.test.mjs` | 13 過、0 略過 |
| `workbench-assignment.test.mjs`、`workbench-return-focus.mjs` | 30 過、10 過，都是 0 略過 |
| `foundation.test.mjs` | 108 過、1 略過（需要 Chrome 的既有案例，只在 CI 執行） |
| `ux5-vendor-workbench`、`ux5-security-incident-workbench` | 24 過、32 過。`python3` 須指向已裝相依套件的環境 |
| `test_ci_integration.py -k database_job_pins` | 1 過 |
| `test_ci_integration.py` 全檔 | **44 過、2 敗**，都是本機環境限制：`test_checkout_and_pair_across_tool_product_and_mixed_commits` 的子程序用到沒有 pytest 的系統 Python；`test_pg16_module_storage_step_enforces_junit_counts_and_zero_skips` 超過 60 秒上限，單獨重跑這兩個測試時逾時的參數案例由 1 個變 2 個。以候選的 CI 為準 |
| `validate_docs.py`、`check_public_repository.py` | 通過 |

`ux5-evidence-focus-ring.test.mjs` 由 CI 的 `tests/modules/*/ux5-*.test.mjs` 執行，對照表測試由「Module test suites」執行。候選的 CI 結果請看 PR head。

## 待實機重驗

jsdom 沒有版面，以上只證明結構與樣式規則，**不是實機通過**。合併後由原卡以新的 dev SHA，在 Windows Chrome、Edge 的 1280、1440、1600 三種寬度確認：

1. 研究簽署轉派表單的「證據 ID」焦點框四側完整，按鈕沒有換行或超出面板。
2. 「建立合成證據」的焦點框四側完整，按下後欄位填入證據編號。
3. DEV-3 的指派提示焦點恢復（F1）。
4. 「查詢原筆」與「以原請求重送」並排時（F4），兩顆按鈕的焦點框四側完整且沒有換行，通知在區塊內與清單上方都要看。
5. 「接手」與「轉派」並排時（F4）同上。目前的合成身分不會同時看到這兩顆，試驗是改寫讀取回應產生的。

完成後再向 Antigravity2 提出新的驗收請求。
