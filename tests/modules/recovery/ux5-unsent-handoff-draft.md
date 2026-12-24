# UX5-OPS-DEV-19 恢復中心未送出交接草稿

接回 UX5-OPS 的 UI-34 `#/operations/jobs`，沿 App → OperationsScreen → RecoveryWorkbench。2026-12-21（臺北）開工以 release CLI 查 UX4-UAT-F20-FOCUS 為 acceptance，in_progress 清單未見 F20 新寫入租約。保留其指定候選 `40673a961a5fb30d9df5776b551086196196a374` 和原驗收，母卡候選未變更。

- 同步後 origin/dev base 為 `a5cfc055b8916762ce69f88373920e22eaa3f82f`，已含簡報所列 `bf2961901e99f545950107a31eb0cac729142e9d`。
- 首次修改前在 base 執行下列 build（成功）與草稿測試首例（當時僅此一例，退出 1，0 通過、1 失敗、0 略過）。可在獨立 base 建置後以新測試加 `--test-name-pattern='keep and return'` 重跑，舊版直接返回，重開值為空字串，預期 callback_evidence_required。重現測試與首修錨點 `28b9d49ef8fa74e9fb23e5e8a192b92737f3ea2e`。
- 實作與測試 head 為 `bdbd529cb399c2bd7bdaebe3b0bfd8f5dafcb281`。後續只加本證據文件，交審完整 SHA 見 UX5-OPS-DEV-19 的 candidate_sha 與 PR head。由 Antigravity 獨審該 SHA，必要 CI、合併及母卡外部驗收另由既有流程追蹤。

## 觸發條件與驗證

產品檔位於 `apps/admin/src/features/recovery/`。下表新測試均在 `tests/modules/recovery/ux5-unsent-handoff-draft.test.mjs`，每例結束檢查零 POST。首列為修改前後對照，其他反例於修正後執行。

| 情境 | 依據及修正 | 結果與限制 |
| --- | --- | --- |
| 保留後返回 | RecoveryWorkbench.tsx 的 Inbox.guard、decide 與 Detail。view.ts 的 RecoverySession.edit、matchesDraft 用 App 依 identity 建立的 fetcher 隔離記憶體 | keep and return 由空值改為回填原原因，返回焦點在原列 |
| 取消、捨棄、切案 | 返回、另選案件、重新載入及子工作頁入口共用原生 dialog | cancel return、switch case 通過。取消保留同一欄位，切案取消不讀另一案，捨棄後再開為空，保留後另一案不帶入。localStorage 與 sessionStorage 無草稿 |
| 身分切換、版本及撤權 | App 重建 authorizedFetch。Detail 重讀 RecoveryApi.get 的 kind、id、version、ETag、related_id、allowed_actions，Inbox 處理佇列撤權 | identity switch、detail invalidates、queue 系列通過。切回原身分不恢復。版本改變、錯誤 ETag、關聯不符、失去 handoff、401/403/404 清除，重新授權後仍空白 |
| 原命令與衝突 | RecoverySession.send 在取得命令鎖時移除未送出草稿，沿用 attempts、canCheckReceipt 與 Conflict | command-recovery 及返回焦點回歸通過。結果未知、原鍵核對、412 比較再確認維持原路徑 |

## 本機命令

下列命令於儲存庫根目錄執行。Node v22.23.5，jsdom 掛載實際 build，合成 HTTP，補足 jsdom 缺少的 dialog 開關方法。未驗瀏覽器原生焦點圈、模態限制或視覺截圖。

```sh
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
node --test tests/modules/recovery/ux5-unsent-handoff-draft.test.mjs
node --test tests/modules/recovery/ux5-command-recovery.test.mjs
node --test apps/admin/tests/recovery-return-focus.mjs
node --test apps/admin/tests/recovery-time.mjs
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/recovery/test_ux5_command_recovery.py --tb=short qa/test_ux_v4_recovery.py
```

typecheck、build 退出 0，Vite 提示主包大於 500 kB。四組 Node 各退出 0，依序通過 14、18、25、1，失敗均 0，略過 0、0、0、1。末組需要 Windows Edge 與 LONGHAO_EDGE_EVIDENCE 的 52 筆回執版面測試未跑。

Python FastAPI TestClient 與合成 provider 回歸退出 0，19 通過、0 失敗、0 略過，1 則 Starlette TestClient 的 httpx 棄用警告。修正後共 77 通過、0 失敗、1 略過。

API、event、資料表、權限契約及 production 設定無變更，無 migration。僅回退前端即可移除此功能。無真實簽章、退款、交付、外部整合或外部專案修改。VM 未啟動產品或瀏覽器伺服器。
