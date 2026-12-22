# UX5-ATTRIBUTION-DEV-8 公司名單政策預演

接回 UX5-ATTRIBUTION 的 S12.4（UI-22 公司名單）。基準 origin/dev 為 `803c4849df6377d85bd72237982c73816184b67b`。依派工反例改成 A，先在原元件執行，僅加入測試的錨點為 `84e20ca98eb48006c95570bfc9ef3f53640d4489`。修正程式為 `df99dcb0a439b372cbb462be3e60b550d3e33845`。後續只補本紀錄，完整候選 SHA 以 PR head 與 handoff 為準。

## 正式路徑

`apps/admin/src/screens/operations.tsx` 的 CompanyPoolScreen 僅為 sales_supervisor 掛載 CompanyPoolPolicy。其政策讀取與 preview 各自保存，runPreview 經 FetchM11Api.evaluateCompanyPool 傳送 policy_version、as_of、dry_run=true 與冪等鍵，再更新結果或失敗狀態。沿用 `apps/admin/src/features/ownership_pool/types.ts` 的 ViewState 及 OpenAPI 的 CompanyPoolPolicyVersion、PoolEvaluationResult 字串 policy_version。只改同目錄 PolicyPreview.tsx 的內部 Result，不改 onPreview、畫面入口、授權、API、資料庫或樣式，無 migration。

| 觸發與驗收 | 修改位置 | 基準 → 修正後 | 證據 | 限制 |
| --- | --- | --- | --- | --- |
| ready 後 loading、denied 或其他不可讀狀態 | PolicyPreview 沿用可讀政策判斷，Result 檢查版本是否存在 | 原先仍見 137、53、84。現在隱藏全部統計及舊版號，保留政策原因與隱藏提示 | A 1、3、9 | processing 即使附值也不可讀。ready、stale、conflict 沿用現行可讀定義 |
| 第 1 版切第 2 版、恢復及有效結果 | Result 比對完整 policy_version，從結果取版號 | 原先舊數字仍在且無結果版號。現在提示版本不符與重新預演，恢復匹配可見，匹配第 2 版也標明第 2 版。保留匹配結果的 stale、conflict 訊息 | A 1、3、5、7、8、10 | 只決定當次呈現，未新增快取 |
| 待決時換版、載入或撤權，舊回覆晚到 | pending 結束後依當次 props 判斷 | 原先解鎖後顯示舊人數。現在仍隱藏，恢復匹配才顯示，回呼共一次 | A 2、4、6 | jsdom 掛載正式元件，以合成 props 與 Promise 控制回覆時序 |
| 403、防重入與台北時間 | Result 先處理非統計狀態，submit 與 taipeiTimestamp 沿用 | 主管預演被拒仍見追蹤碼，重複送出只呼叫一次，三區固定 +08:00 | A 9、B、C | B 使用合成 fetcher，C 使用行程內 M11 TestClient 與記憶體資料 |
| 同候選獨審、CI 及合併 | PR 至 dev | 待 Antigravity 獨審及 GitHub bus 紀錄 | handoff、PR | 完整 S12.4 畫面與營運驗收留母卡 |

## 本機執行

Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。各組有重疊，分開列計。

| 編號 | 命令 | 結果 |
| --- | --- | --- |
| A | `node --test tests/modules/ownership_pool/ux5-policy-preview-result-context.test.mjs` | 基準 10 敗，退出 1。修正後 10 過，退出 0 |
| B | `node --test tests/modules/ownership_pool/ux5-policy-preview-inflight.test.mjs` | 7 過，退出 0 |
| C | 分別以 `TZ=UTC`、`TZ=Asia/Taipei`、`TZ=America/New_York` 執行 `node --test tests/modules/ownership_pool/ux5-policy-preview-time.test.mjs` | 各 4 過，退出 0 |
| D | `node --test tests/modules/ownership_pool/ux5-*.test.mjs` | 70 過，退出 0 |
| E | `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool` | 164 過，退出 0，Starlette TestClient 的 httpx 棄用警告 |
| F | `npm run typecheck --prefix apps/admin -- --force`、`npm run build --prefix apps/admin` | 各退出 0，Vite 提示主 JS 超過 500 kB |
| G | 建置後 `node --test apps/admin/tests/foundation.test.mjs` | 107 過，退出 0 |

修正後上述測試無跳過或失敗。依 VM 限制未啟動伺服器、瀏覽器或 Docker。未驗 PG/RLS、實機及外部服務。主管與服務身分的 403 銜接仍由母卡處理，中斷與寬限政策仍待核定。
