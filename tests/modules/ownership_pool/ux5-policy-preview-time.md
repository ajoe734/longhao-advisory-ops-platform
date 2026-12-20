# UX5-ATTRIBUTION-DEV-6 公司名單政策預演時間

母卡 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 合併後接回 S12.4 步驟 3（UI-22 公司名單政策預演）。本次首次交審，無前輪退修。基準 origin/dev `bc4839f69c130f21815aeb50555676d946c53f7b`，分支 `codex2/ux5-attribution-dev-6`，實作與測試 `02d366ef4333d164d7b6eefee509e21b82ce34d7`。後續僅加入本紀錄，完整候選 SHA 由本卡 handoff 和 PR head 鎖定，交 Antigravity 獨審與同版 CI。

| 驗收 | 依據與變更 | 基準 → 修正後 | 驗證與限制 |
|---|---|---|---|
| 明示台北時間、有效 RFC3339 | [PolicyPreview.tsx](../../../apps/admin/src/features/ownership_pool/PolicyPreview.tsx) 的 datetime-local、taipeiTimestamp、submit。欄位標明台北時間 UTC+08:00，step=1。UTC 僅作日曆欄位往返驗證，送出固定偏移 | 回呼原為 2026-12-20T00:30，服務 422 validation_failed（as_of）→ 2026-12-20T00:30:00+08:00，服務 202 | A、B。沿用既有標籤、按鈕、樣式 |
| 跨日與秒 | [實際元件及 HTTP 測試](ux5-policy-preview-time.test.mjs) 經 operations.tsx 的 CompanyPoolPolicy.runPreview、api.ts 的 FetchM11Api.evaluateCompanyPool | 原本秒值也缺偏移 → 三區寫入的評估時間均為 2026-12-19 16:30:00 UTC，輸入 00:30:47 時保留 47 秒 | B。React、jsdom、Vite，未跑實體瀏覽器 |
| 空白、無效日期、狀態 | submit 與 disabled 共用驗證結果，原 policyState 可用條件不變 | 原空字串直接派送 submit 仍呼叫回呼 → 空白、非閏日、四月 31 日、24 時、非整秒都不送。合法閏日可用，loading、denied、processing、empty、error 不送。sales 看不到表單 | A、B、F。無效日期包含原生控制項清空行為 |
| dry_run 與授權 | POST /api/v1/ownership/pool-evaluations，OpenAPI PoolEvaluationRequest，M11 http.py 的 create_fastapi_router、service.py 的 evaluate_company_pool 和 _parse_time | 合成主管 403，畫面顯示拒絕。另以合成 ownership_service 對相同 URL、headers、原始 body 驗證，422 → 202，符合候選 1 人。前後 assignments、current_assignment、pool_entries、outbox 相同，維護歸屬佣金旗標為 false | B、C、D。GET 使用合成回應，POST 為行程內 FastAPI TestClient、固定時鐘、記憶體 repository。保留評估紀錄，未測 M12 實際結算 |
| 型別、相容性、獨審 | 回呼仍為 (policyVersion, asOf)，沿用 dry_run=true、冪等鍵。未改 operations.tsx、後端、API、事件、資料型別或 migration | E、F。無 DDL 或資料移轉 | 獨審、CI、合併待同候選流程 |

## 重跑

在工作樹根目錄使用 Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。以下 B 至 F 最終退出碼皆 0，測試皆 0 失敗、0 跳過。各次有重疊，不累計。

- A 在基準加入同份測試後執行 `node --test tests/modules/ownership_pool/ux5-policy-preview-time.test.mjs`，退出 1，0 通過、4 失敗、0 跳過。
- B 分別設定 `TZ=UTC`、`TZ=Asia/Taipei`、`TZ=America/New_York` 執行 A 命令，各 4 通過。
- C `node --test tests/modules/ownership_pool/ux5-*.test.mjs`，53 通過。
- D `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool`，164 通過，Starlette TestClient 的 httpx 棄用警告。
- E `npm run typecheck --prefix apps/admin -- --force`，通過。
- F `node --test apps/admin/tests/foundation.test.mjs` 首跑缺 dist/index.html，退出 1（1 通過、106 失敗、0 跳過）。`npm run build --prefix apps/admin` 成功（有大於 500 kB 的 chunk 警告），重跑 107 通過。

主管的正式授權銜接仍需母卡確認，未在產品新增身分切換或重送。政策核准、服務中斷與寬限設定、完整畫面、PG 持久化及外部驗收仍由母卡保留。未啟動伺服器、Docker 或外部整合。
