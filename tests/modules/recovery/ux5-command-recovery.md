# UX5-OPS-DEV｜原命令查證與版本比較

本卡接回 UX5-OPS 的 UC-21-C、S21.2 整合事故、W01 查原命令及回執。入口為 `#/operations/jobs` → `OperationsScreen` → `RecoveryWorkbench`。原簽章、交付及退款頁仍由 `RecoveryLink` 導入。母卡及其候選未變動。

## 版本及驗證範圍

- 分支 `codex/ux5-ops-dev`。派工工作樹從 `012205cb15a92459995740e787be8ac893ef917a` 快轉到開工基線 `origin/dev` 的 `e68c54ed8d0a84568f4c9dd073516cc98b5d4494`。開工時無既有遠端任務分支、PR 或候選。
- 程式與測試版本 `caefc04c24ca71df9263944bb5a05d345b6d4572`。其後僅加入本驗收文件。PR 與 Supervisor handoff 記錄完整候選 SHA，供 Claude2 獨審及 GitHub CI 逐一核對。
- 正式 UI 只改 `apps/admin/src/features/recovery/{RecoveryWorkbench.tsx,view.ts,api.ts}`。對照 `docs/ux-v5/text/{UC_21,S21_2,States}.txt`、`design/tokens.json`、`design/component-contracts.md`、`docs/10-ui-ux.md`。沿用共用 `StatePanel` 及既有排版，不改 shell、`operations.tsx`、樣式或權限矩陣。
- 測試與證據在 `tests/modules/recovery/` 的 [掛載測試](ux5-command-recovery.test.mjs)、[HTTP 測試](test_ux5_command_recovery.py) 及本文件。Node 直接掛載建置產物，透過實際路由、身分選單、表單及按鈕操作，只替換 HTTP 邊界。Python 使用既有 `qa/test_ux_v4_recovery.py` 的合成世界與 FastAPI TestClient，走正式 router、授權、命令交易與模組 repository。只使用 fake providers。

## 逐項反例、修正及證據

以下均為 owner 在交審前的測試，沒有前輪 reviewer 退修。紅燈提交只加測試，在該版獨立工作樹先建置 admin 再跑 Node 即可重現。未重置活躍工作樹。

| 觸發情境 | 程式依據與修正 | 舊版實測 → 修正版實測 |
|---|---|---|
| 同輪查原、交接及交叉送出 | `Actions` 兩入口共用 `RecoverySession.send`。產生原鍵後、移焦及非同步請求前以身分和 kind/id 鎖定，回覆只更新仍持有該次命令的原件。 | `7adc44c` 同輪各出現 3 POST → `6a17c7f` 每組僅 1。422 明確拒絕後可修正。 |
| POST 掉回應、換頁或重開詳情 | `App` 依登入身分建立 `authorizedFetch`。以該物件分隔記憶體內的 `sessionFor`，再按 kind/id 保存原 ETag、序列化本文、鍵、原因及比較資料。`RecoveryApi.act` 僅接受這份命令。 | `7adc44c` 重開後新版直接放行 → `6a17c7f` 保持待查。最終版另驗整頁路由卸載重掛、佇列重載、同 ID 不同業務及無瀏覽器儲存。 |
| 查原失敗或僅有供應商觀察 | `RecoveryApi.get` 與 `canCheckReceipt` 核對資源、有效 ETag、版本及當前權限。`matchesReceipt` 核對重播事件與最新已授權歷程。 | 503、同版、錯誤 ETag、409、非重播、錯事件皆不解除待查。連點回執核對只送一次，所有核對 POST 的身分、路徑、本文、版本及鍵與首筆逐項相等。回執 v3 不覆蓋目前 v4。 |
| 412、重讀失敗或交接權限變更 | 移除以 ETag 重掛的 `Actions`。由 `Detail`、`Conflict` 與 `StatePanel changed` 比較原版、目前版、狀態、回執、觀察、交接及可用操作。 | `7adc44c` v3 未比較即能操作 → `6a17c7f` 比較後明示套入才恢復原因，另行送出才建立新鍵與新版 If-Match。同版、讀取失敗不解鎖。新版不允許原動作時不能套回。 |
| 遲到結果、切案、切身分及撤權 | `useRecoveryData` 取消舊讀取。`Inbox` 與 `Detail` 在拒絕時清除相應可見資料及命令，離開時解除通知。 | 延遲 GET/POST 不得把舊識別、提示或草稿帶入其他身分、其他案件或 403/404 畫面。原鍵核對遭拒後也清除詳情。 |
| 200 缺交接角色 | `RecoverySession.send` 必須收到實際交接角色才顯示成功。 | `b1284aa` 缺角色仍顯示已交接 → `db8a34e` 保留待查。 |
| 另一業務篩選遭拒、查詢回應沿用舊觀察 | `Inbox` 限定被拒業務，登入失效或整體拒絕則清除整體。`send` 驗證直接查詢的新追蹤碼，回放則驗原歷程。 | `687d1dd` 退款 403 清掉交付鎖、版本增加沿用舊觀察誤報已查詢 → `caefc04` 交付仍待查，舊觀察不解鎖，核到同鍵原回執才恢復。 |
| 正式 HTTP 與原業務效果 | `apps/api/src/modules/recovery/{http,service,sources}.py`、`longhao_platform/store.py`，測試共用 `check_original`。 | 每次命令各增加一筆成功稽核及 outbox。同鍵同內容回原結果，改版或本文 409，另鍵舊版 412，無權 403。另一人同文字鍵不能取回他人結果。三個正式 HTTP 案例及既有 16 例通過。 |

## 原鍵查證和業務權威

「查詢原筆」只 GET 原件，不自動 POST。GET 歷程沒有冪等鍵，HTTP middleware 另產生追蹤碼，故版本增加、看似相符的交接及 provider 成功均不能證明原命令成立。只有授權讀回同一原件、仍可查詢、ETag 有效且版本嚴格較新時，才提供「以原鍵核對操作回執」。使用者明示後走既有 actions POST。伺服器重查權限，依 tenant、actor、命令、鍵及完整指紋先找回執。沒有回執時舊版無法通過 CAS。回放須有 `Idempotency-Replayed: true`、原命令的結果版本及相符歷程，才重新讀取目前狀態。沒有新版或可核對權限時保留待查，不能靠換鍵解除。

- M07 供應商觀察成功時仍無簽章。原驗證回呼重複送達後僅一個簽署工作階段、一個請求及一筆簽章。
- M09 以原 provider 鍵查一次、交接一次，初次投遞只有一次，沒有額外發送或推進其他 worker。
- M14 合成退款首次執行逾時。查詢顯示供應商確認後，原狀態仍待對帳，付款、退款、日記帳及 M02 既有有效權益和開通決策不變。既有 HTTP 回歸另驗正式回呼重放只入帳一次。

## 命令與結果

Node 22.23.5、npm 10.9.9、Python 3.12.3。依本庫既有 API 測試相依環境，在工作樹根目錄執行。

```sh
(cd apps/admin && npm install --no-save --no-package-lock --no-audit --no-fund --prefer-offline)
npm run build --prefix apps/admin
node --test tests/modules/recovery/ux5-command-recovery.test.mjs
env -u LONGHAO_EDGE_EVIDENCE node --test apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/recovery-time.mjs tests/modules/recovery/ux5-command-recovery.test.mjs
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/recovery/test_ux5_command_recovery.py --tb=short qa/test_ux_v4_recovery.py
git diff --check e68c54ed8d0a84568f4c9dd073516cc98b5d4494 HEAD
python3 scripts/check_public_repository.py
```

| 執行版本 | 命令及結果 |
|---|---|
| `7adc44cfe0915c32e8e85ee3ec522a2d1b7cf9d0` | 只有新增測試，使用開工基線的建置產物。安裝及 build 退出 0。Node 專項 4 fail，退出 1。 |
| `6a17c7fc15214470822310e4d9c6b2d1f22a294d` | build、Node 專項 4 pass，各退出 0。 |
| `55ad40c807d21c36c617c0606cfd3798434d5ade` | 掛載擴至 13 pass。HTTP 測試初稿誤用攔截回呼的 DeferredSignature 回送簽章，1 fail、2 pass，退出 1。改由 Seeder 送正式回呼後單例與合跑 19 例均退出 0。 |
| `b1284aa633531ee5201550c9809f132b97c9066a` → `db8a34e5a679658238124411917e2f62b17f9223` | Node 專項加 `--test-name-pattern='200 without\|reauthorizes\|reopening'`，1 fail、2 pass，退出 1。修正後 build、專項 16 pass，各退出 0。 |
| `687d1dde6f3d5babbf9b2c013ef0a3ff94d5954b` → `caefc04c24ca71df9263944bb5a05d345b6d4572` | Node 專項加 `--test-name-pattern='denied refund\|version bump'`，2 fail，退出 1。修正後兩例均過，退出 0。 |
| `caefc04c24ca71df9263944bb5a05d345b6d4572` | build、Node 專項 18 pass、Node 合跑 44 pass / 1 skip / 0 fail、HTTP 合跑 19 pass / 0 skip / 0 fail，均退出 0。專項包含於合跑，不重複計數。Vite 提示既有大檔，Starlette 提示 TestClient 相依套件棄用。 |

本文件加入後，差異空白檢查與公開庫針對性檢查均退出 0。完整交審版本及命令結果另見同一 PR。

## 待驗與接回

- HTTP 方法、路徑、欄位、權限來源、事件及資料模型未改，沒有 migration。本機使用記憶體 store，未執行 PG。Claude2 獨立審查與完整 hosted CI 由同一候選的 lifecycle 收錄，尚待結果。
- 同一 App 身分內換頁、重讀與返回可續查。未將命令或授權寫入瀏覽器儲存。既有 API 缺少獨立只讀的命令回執查詢端點。跨瀏覽器分頁、登出再登入及重啟找回命令由母卡 W02 接續。
- 此 VM 不啟動服務、瀏覽器或 Compose。跳過的是 Windows Edge 1440px 雙頁 52 筆版面檢查，需 Windows 與 `LONGHAO_EDGE_EVIDENCE`。真實供應商未接線。完整事故、資安個資、供應商、備援、實機與外部驗收仍屬 UX5-OPS，未代為執行或更改正式政策及現場設定。
