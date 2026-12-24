# F10 訂閱申辦格式錯誤的代管 Windows 收證

任務 `UX4-UAT-F10-VALIDATION-DEV-2`，成果接回原卡 `UX4-UAT-F10-VALIDATION`。

**目前結論：workflow 已建立，尚無收證結果。**

## 執行方式與環境限制

`.github/workflows/ux4-f10-evidence-windows.yml` 在同庫 PR 變動本卡檔案時執行，也可在合併後手動觸發。工具固定為 `c2a055a0095bb01aca6c3477e7d6b3601fa7de5a`，受測產品固定為 `07b2ba8bffa8e5efe04810bde2725233ae4b5d59`。

- 這是 GitHub 代管的 Windows Server 虛擬機，不是實體桌面，也沒有人員在場操作。鍵盤與滑鼠事件由 Playwright 送進有畫面的 Edge。
- `--authorized-desktop` 在此只表示 Supervisor 排定在本庫的代管 runner 執行，不代表有人授權或操作實體桌面。
- 只使用合成身分與 127.0.0.1，不使用 secrets。安裝套件時會連線 PyPI 與 npm。
- 收據摘要取自 `capture.mjs` 的主控台輸出，寫入工作摘要，再交給 `verify.py check`，不由證據檔重算。
- 成功或失敗都上傳原件，保留 90 天。`evidence/` 是工具產生的原件。失敗時另附 `failure.txt` 與 `npm-logs/`，由 workflow 記錄。
- 使用 Node 24.24.0，因為 npm 10 在 Windows 將 `npm install --prefix <目錄>` 視為全域安裝，`capture.mjs` 的 `admin` 步驟會失敗。此原因由 `UX4-UAT-F20-FOCUS-DEV-2` 查明，內附的 npm 11 已修正。
