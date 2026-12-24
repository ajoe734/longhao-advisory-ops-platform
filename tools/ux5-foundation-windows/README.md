# UX5-FOUNDATION 合併版的 Windows 瀏覽器補驗

任務 UX5-FOUNDATION-DEV-5，原卡 UX5-FOUNDATION。本工具在 GitHub 代管的 `windows-latest` 上，以有畫面的 Chrome 與 Edge 測試固定的合併版 `1dd5415b00526a5533b094454afdfc3aae2bd35b`。只用本機服務與合成身分，沒有使用 secrets。

本卡不登錄原卡驗收。代管 Windows 的證據是否足夠，由 Antigravity2 判定。

## 結果

run [51609604269](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51609604269)，attempt 1，工具版 `9634f2138e8553005ffbd76ae4cd69bc5920d705`，Windows Server 2025（10.0.26100）：

| 瀏覽器 | 版本 | 案例 | 檢查 | 截圖 | `receipt.json` 的 SHA-256 | 壓縮檔的 SHA-256 |
|---|---|---|---|---|---|---|
| Chrome | 159.0.8154.59 | 72/72 | 987 | 445 | `7b222acb86a91eaec4e09a63e44c5bf7b6fcea238547e6a3f29e4f7ff497d967` | `f48075e7359638386078937ba40a4c249e989a2fa44651fa0e10df83bf8fc481` |
| Edge | 159.0.4402.55 | 72/72 | 987 | 445 | `be3697d5d2d4b8619f33824b3681f2632271e96ee10fd3dd9c1fc58ae19a31f6` | `a886d20edb2d901d3130d340793a12f8669dc29ba469a4c35c28fb8801a29336` |

72 案是 24 個案例各跑 1280、1440、1600 三種寬度，高度 900。沒有略過的案例。每張截圖的雜湊都在收據內。

產品沒有發現缺陷。上表的工具版只比本檔的提交少了 README。候選自己的 run 會寫在 PR #543 與交審說明，因為提交內容不能包含自己的 run。

F1、F3、F4 在兩個瀏覽器、三種寬度的結果相同：

| 項目 | 案例 | 結果 |
|---|---|---|
| F1 指派提示操作後的焦點 | 11 個 `take-*`、`transfer-*`、`race-*`、`lost-*`、`pair-investment` 案例 | 取消、送出、查詢原筆、重送與「知道了」之後，焦點都在「責任指派」區塊，下一次 Tab 仍在工作區內 |
| F3「證據 ID」焦點框 | `transfer-signing` | 四側都是 100% |
| F4「接手」與「轉派」 | `pair-investment` | 兩顆按鈕四側都是 100% |
| F4「查詢原筆」與「以原請求重送」 | `lost-unsent` | 兩顆按鈕四側都是 100% |

焦點框的百分比是從截圖像素量出來的。每組另做一次反向檢查：暫時把間距改回 0，右側會量到 0%，表示這個量法抓得到原本的缺陷。

## 原卡七項驗收條件

| 條件 | 本次案例 | 其他既有證據 | 仍未驗 |
|---|---|---|---|
| 1. 差異表 | 無，這是文件條件 | 合併版 `design/component-contracts.md`「UX5-FOUNDATION 差異與掛載契約」與 PR #122 的審查 | 本次沒有重審差異表內容 |
| 2. 13 項主導覽、60 個畫面編號、舊入口 | `navigation`：62 個身分的項目與順序，60 個編號各出現一次。`legacy-links`：平台管理員可見的 35 條路由逐一開啟，另以 12 條深連結核對新位置 | `qa/test_ui_registry.py` 核對全部 37 條路由 | `/aml/cases` 清單沒有在瀏覽器開啟（案件頁有）。畫面編號代表歸屬，不代表該領域功能已完成 |
| 3. 設計變數、字級與焦點樣式 | `design-tokens`：32 個變數與內文字級。`focus-ring`：三個角色逐一按 Tab，核對每個停留點的焦點框 | 差異與取捨同條件 1 | 頂欄量到 65px，設計值 64px 是以最小高度套用，只記錄、不判定。其他角色與畫面沒有逐一量測 |
| 4. 11 種共用狀態 | `shared-states`：文字、按鈕、忙碌標示、錯誤定位、先比較再套用。`return-suite` 再驗一次 | `apps/admin/tests/foundation.test.mjs` | 用受測版的狀態展示頁，不是逐一走過各領域畫面。「取代各畫面零散實作」只有程式核讀 |
| 5. 互動規則 | `return-suite`：搜尋、篩選、排序、捲動、草稿提示與 Tab 順序。`dangerous-action`：取消不送出，確認只送一筆。`view-*`：無權時不顯示按鈕並說明條件。`layout`：1280 抽屜、1440 三欄、1600 加寬 | 複合狀態分欄：`docs/10-ui-ux.md` 與差異表 | 複合狀態只驗了「恢復完成」分列已恢復與仍停止，其他領域畫面沒有驗。危險操作只驗研究候選的拒絕 |
| 6. S00.1 我的工作 | `role-worklist`：六個欄位、無待辦、載入失敗、結果未知、等待外部。`transfer-complaint`：被他人接手 | `qa/test_ux_v5_foundation.py` | 「等待外部」沒有現成的合成資料，只把真實回應的狀態欄改成 `waiting_external` |
| 7. 1280 與 1440×900 行為測試 | 全部 24 個案例，另加 1600 | PR #508 的 CI run 51513331281（Linux Chrome） | 無 |

## 執行方式

`.github/workflows/ux5-foundation-windows.yml` 在本卡五個檔案變動的 PR 自動執行，也保留 `workflow_dispatch`。工具與受測產品分開 checkout，兩者的 HEAD 都會核對。

- `acceptance.mjs`：起服務、操作瀏覽器、存截圖，寫出 `receipt.json`。
- `verify.py`：自帶應有的案例、檢查與截圖清單，不從收據推算。缺瀏覽器、版本不符、零案例、略過、失敗、缺圖或圖檔與雜湊不符時，都以非零退出。
- `test_verify.py`：上述每種情況的負向測試，另核對 workflow、腳本與核驗器的清單一致。

本機只做這兩項，不開瀏覽器：

```sh
node --check tools/ux5-foundation-windows/acceptance.mjs
cd tools/ux5-foundation-windows && python3 -B -m unittest -v test_verify
```

核驗下載的原件，兩個瀏覽器的資料夾放在同一個目錄下：

```sh
python3 -B tools/ux5-foundation-windows/verify.py <目錄> --tool-sha <工具 SHA> --run-id <run> --attempt <attempt>
```

單一瀏覽器加 `--channel chrome` 或 `--channel msedge`。原件保留 90 天。

## 腳本來源

沿用原工作區 `.orchestrator/evidence/ux5-foundation-dev-4-trial-8a35fa481836/tools` 的 `focus.mjs`、`measure.mjs`、`nav.mjs`、`assignment.mjs`，整併後改為可選瀏覽器且有畫面。返回清單的情境直接執行受測版的 `apps/admin/tests/workbench.e2e.mjs`，只替換瀏覽器啟動參數與寬度，斷言不變。

## 失敗紀錄

| run | 工具版 | 結果 | 原因與處理 |
|---|---|---|---|
| [51604732082](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51604732082) | `73f3bdc2` | 安裝階段失敗，沒有跑案例 | `npm` 在錯誤的目錄執行，改在 `target/apps/admin` 內安裝 |
| [51605712268](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51605712268) | `df7cbd2e` | 兩個瀏覽器各 66/69 | 見下段 |
| [51607742494](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51607742494) | `d37de0ec` | 兩個瀏覽器各 72/72 | 判定正確，但收據有一欄被後續步驟改寫。改為當下複製，核驗器也會比對，所以現在的核驗器會退回這份收據 |

51605712268 的六筆失敗都是 `shared-states` 的 `dangerous-action-runs-only-after-confirmation`，原因在受測版的測試夾具，不在產品。`apps/admin/tests/state-fixture.tsx` 第 22 行寫成 `mark("withdraw")`，只取得函式而沒有執行，所以確認後標記不會改變，不論產品對錯都會失敗。

重現：在該展示頁按「撤回」並確認，`document.body.dataset.action` 不會變成 `withdraw`。

這項檢查改到正式的研究候選畫面，以真實指令核對，見 `dangerous-action`。它比原本嚴格：取消後原件不變且沒有送出，確認後只送一筆且原件變成已拒絕。夾具本身留給原卡決定是否修正，本卡不改產品檔案。

## 限制

- 代管環境是 Windows Server 2025，不是 Windows 11。
- 鍵盤操作由 Playwright 送出，沒有測實體鍵盤與螢幕報讀。
- 量焦點框的案例以兩倍像素密度執行，其餘為一倍。
- 斷線、逾時與 503 是在瀏覽器端模擬。`return-suite` 的長清單情境沿用受測版測試的模擬回應。
- 「接手」與「轉派」並排時，需要一位兼具投資資格的主管。現有合成身分沒有這種人，測試透過 M13 的資格服務登記一位。
- 安裝依賴時沒有鎖定檔，前端套件版本以當次 run 為準。

## 接回原卡

獨審通過後，由 Claude2 把 run 與報告整理到 UX5-FOUNDATION，由 Antigravity2 判定是否滿足原驗收，再依原生流程登錄 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。本卡通過不代表其他 UX5 卡通過。
