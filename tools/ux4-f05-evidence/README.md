# F05 研究檔案編碼錯誤的代管 Windows 收證

任務 `UX4-UAT-F05-ENCODING-DEV`，成果接回原卡 `UX4-UAT-F05-ENCODING`。

**本工具只收集並核對證據。退出 0 仍是 `acceptance=pending`，須由未參與實作者逐張看圖並判定。** 本卡不登錄 `operational_acceptance_sha` 或 `ux_v4_acceptance_report`，也不代表整體 UX4-UAT 通過。

## 版本

| 來源 | 固定值 |
| --- | --- |
| 受測產品 M（PR #119 的 squash） | `7f55abe49da7a4e7d9dd9e32e6c6b44ddb27e4d9` |
| 已審候選 C（PR #119 head） | `505111d05c5473ad18bb19228a902c55c797fdc2` |
| M 的唯一父版 | `07b2ba8bffa8e5efe04810bde2725233ae4b5d59` |
| M 的樹，也是父版與 C 的 merge-tree 結果 | `811a47c68a4b94442afff2050e59da3ee315c6ce` |
| 工具版 | PR 候選的完整 SHA，每次執行記在工作摘要與收據 |

`verify.py bind` 核對 C 是 PR #119 的 head、M 在 dev 第一父鏈、主旨編號、父版與兩個樹，並核對工具與產品兩份 checkout 的 HEAD。任一不符即退出 1。

## 執行方式

`.github/workflows/ux4-f05-evidence-windows.yml` 在同庫 PR 變動本卡五個檔案時於 `windows-latest` 執行，另保留 `workflow_dispatch`。權限只有 `contents: read`，不使用 secrets。

1. 工具與產品分開 checkout，核對版本後先跑 `test_verify.py`。
2. `capture.mjs` 在 M 的 `apps/admin` 用 Node 24.15.0 執行 `npm install --no-save --no-package-lock jsdom@26.1.0`、`node --test tests/research-revision-validation.mjs` 與 `npm run build`。子程序只取得列出的環境變數，不含 `NODE_OPTIONS`，也沒有匯入轉接。每個命令保存完整輸出與退出碼。
3. 服務沿用 M 的 `tests/e2e/ux4_uat/windows/run_windows.py` 人工情境，取其中的 `draft` 案件，只用 127.0.0.1 與合成身分。工具只加上伺服器存取紀錄，不改產品程式。
4. 用有畫面的 Edge 走下表各步，寫出 `receipt.json`，再從主控台輸出收據摘要。
5. workflow 把該摘要寫入工作摘要，並用它執行 `verify.py check`，之後才上傳。

成功或失敗都上傳原件，保留 90 天。收證或核驗失敗時工作為失敗，另附 `failure.txt`、`console.txt` 與 npm 紀錄。

## 步驟與核對

| 截圖 | 操作 | 核對 |
| --- | --- | --- |
| `open` | 以 `analyst` 開啟受派案件 | 尚無版本，POST 0 次 |
| `baseline` | 上傳第一版，作為後續比較的前版 | 201，v1 |
| `selected` | 填新摘要與新訊號，選入 `C3 28` 兩個位元組的檔案 | 瀏覽器讀到的位元組相同，POST 0 次 |
| `invalid` | 按「上傳並建立新版本」 | 繁中欄位提示在視窗內，`aria-invalid` 與 `aria-describedby` 指向該提示，POST 0 次 |
| `replaced` | 換成有效 UTF-8 檔 | 提示與 ARIA 標記清除，摘要與訊號保留，POST 0 次 |
| `unchanged` | 訊號改回 v1 的文字，內容也與 v1 相同，送出一次 | 409 `RESEARCH_UNCHANGED`，頁面顯示原因 |
| `edited` | 換成修訂檔並填新訊號 | POST 0 次。409 訊息此時仍在，見下節 |
| `revision` | 送出一次 | 201，v2 |
| `previous` | 切回 v1，展開版次證據並下載 | v1 的完整紀錄與建立時相同，下載檔 SHA-256 等於畫面與紀錄的摘要 |
| `current` | 切到 v2，展開版次證據並下載 | 下載檔 SHA-256 等於畫面與紀錄的摘要 |

產品在送出時才讀取檔案，所以提示在按下按鈕後出現，不是在選檔當下。整輪共三次 POST，依序為 201、409、201，其中第一次是建立前版。

`verify.py check` 從 `events.json` 的請求與畫面、`server-access.log`、命令輸出及下載檔重新推導上述結果。POST 次數以瀏覽器與伺服器兩份紀錄互相比對。收據內的案號、版本 ID 與請求順序只用來比對，不當作依據。缺圖、錯版、零案例、略過、摘要不符或請求次數不符都退出 1，`test_verify.py` 各有負向測試。

## 請審查者裁定

- **409 訊息在換檔後不會消失。** 收到 409 後換成修訂檔並改寫訊號，「文件與訊號未改變。」仍留在表單下方，直到再次送出。編碼錯誤的欄位提示則在換檔時立即清除。`ResearchForms.tsx` 的 `useCommand` 只在送出時清除這類錯誤。本卡驗收只要求清除編碼錯誤，所以核驗器把這個現況記為固定版的預期畫面，不判為失敗。是否另開產品卡由 Supervisor 決定。
- **提示出現後焦點落在 BODY。** 送出時表單短暫停用，按鈕失去焦點，之後沒有移回檔案欄位。提示有 `role="alert"`。本卡驗收沒有要求復焦。

## 限制與未驗項目

- 這是 GitHub 代管的 Windows Server 虛擬機，不是實體桌面，也沒有人員在場操作。滑鼠與鍵盤事件由 Playwright 送進有畫面的 Edge。
- **沒有操作 Windows 原生檔案對話框。** 工具點擊「編修文件」欄位觸發選檔，再由 Playwright 的 `filechooser` 送入磁碟上的檔案。是否滿足原驗收的「原生選檔」由審查者判斷。
- 版本下拉選單由 Playwright 直接選值。下載由 Edge 觸發，經 Playwright 另存，沒有檢查 Windows 下載資料夾。
- 焦點位置記在 `events.json`，但不作為通過條件。沒有用螢幕報讀軟體實測提示，只核對 DOM 的 ARIA 屬性。
- 未驗其他編碼（例如 Big5 或 UTF-16）、含 BOM 的檔案、超過 64 KiB 的檔案、過時版本的 412、覆核與簽署。M 的回歸測試在 jsdom 內涵蓋含 BOM 的有效檔。
- npm 依 M 的 `package.json` 安裝，不使用鎖定檔。實際版本記在 `installed.json`。
- 前次驗收的舊版 `35c14c1d` 曾量到 409 `RESEARCH_UNCHANGED`，只供對照，不是 M 的結果。

## 覆核

執行編號、attempt、收據摘要與產物雜湊記在 PR 本文，也列在該次執行的工作摘要。工具版隨候選改變，所以不寫在本頁。

在候選版的完整工作樹取得 dev 歷史與 PR #119 head，再以工作摘要的值核驗下載的原件：

```sh
git fetch origin +refs/heads/dev:refs/remotes/origin/dev +refs/pull/119/head:refs/remotes/origin/pr/119
python3 -B tools/ux4-f05-evidence/verify.py check <下載目錄>/evidence --sha256 <工作摘要的收據 SHA-256> \
  --tool-sha <候選完整 SHA> --run-id <run> --attempt <attempt>
```

審查者另須逐張核對提示字樣、遮蔽、欄位內容與版本。合併後由 Supervisor 把 run、attempt、收據摘要與審查結論接回 `UX4-UAT-F05-ENCODING`，並安排未參與本工具實作的人判定。`Claude2` 是工具作者，不得再覆核這份證據。

本機檢查（不啟動服務或瀏覽器）：

```sh
node --check tools/ux4-f05-evidence/capture.mjs
python3 -B tools/ux4-f05-evidence/test_verify.py -v
python3 -B scripts/check_public_repository.py
```
