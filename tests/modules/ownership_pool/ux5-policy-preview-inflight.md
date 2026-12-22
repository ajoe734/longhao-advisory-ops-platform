# UX5-ATTRIBUTION-DEV-7 公司名單政策預演防重入

合併後接回 [UX5-ATTRIBUTION 的 UC-12-F、S12.4 步驟 3](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md#L370)（UI-22 公司名單）。本卡首次交審，無前輪退修。變更限於 [PolicyPreview.tsx](../../../apps/admin/src/features/ownership_pool/PolicyPreview.tsx)、[回歸測試](ux5-policy-preview-inflight.test.mjs) 與本紀錄。母卡與其候選維持原狀。

## 版本與呼叫路徑

- 分支 `codex/ux5-attribution-dev-7`，基準 `origin/dev` 為 `31a95834be9a5292f06addfdc91258c7db8b7ce0`。先提交測試 `6bd2b0e7ff40094cf31118abf49e8416e0cb02bb`，再提交修正與最終測試 `dc3350e4432754ba2c1688edf22f5a3e6c2c624b`。後續僅加入本紀錄。交審版本與同版重跑結果以 PR head 及本卡 handoff 的完整 SHA 為準。
- [operations.tsx](../../../apps/admin/src/screens/operations.tsx#L210) 的 `CompanyPoolContent` 只為 `sales_supervisor` 掛載 `CompanyPoolPolicy`。唯一呼叫端 `runPreview(policyVersion, asOf)` 回傳 `Promise<void>`，等待 [FetchM11Api.evaluateCompanyPool](../../../apps/admin/src/features/ownership_pool/api.ts) 後更新 `preview`，HTTP 失敗經 `m11Failed` 轉為畫面狀態。元件等待原回呼，解鎖後交還 `Result` 呈現。保留同步回呼相容性。未改共用檔、路由、樣式或新增入口。
- [PoolEvaluationRequest](../../../api/openapi.yaml#L21056) 沿用 `POST /api/v1/ownership/pool-evaluations`、`Idempotency-Key`、`policy_version`、`as_of`、`dry_run=true`。[OwnershipPoolService.evaluate_company_pool](../../../apps/api/src/modules/ownership_pool/service.py#L799) 由服務身分 `ownership_service` 授權，依 `context.tenant_id` 和政策版本查找。預演仍記錄評估與稽核。版本字串沿用 `PolicyVersion.wire_code`，對應 [ownership.policy_version](../../../database/migrations/0001_domains.sql#L2146) 的政策代碼與整數版號。API、事件、授權、政策、DB 均無修改，無 migration 或資料回填。回退只涉及此元件。

## 逐項驗證

| 觸發情境與驗收 | 依據與修正位置 | 基準與修正後結果 | 命令及證據 | 邊界 |
| --- | --- | --- | --- | --- |
| React 更新前連點或派送兩次 submit | `PolicyPreview.submit` 在呼叫前同步設定 `inFlight`，攔截表單預設行為 | 基準各有 2 次回呼，混合點擊和 requestSubmit 有 2 筆 POST。修正後各 1 次，停用後再派送仍只有 1 次 | A 第 1、2、7 案 | 同一掛載的表單，未建立跨分頁鎖 |
| 修改時間、政策換版 | `pending` 保存送出版本與完整時間，`onChange` 檢查鎖，表單標記 aria-busy，文字狀態在表單外 | 基準按鈕仍可按。修正後按鈕和時間欄停用，政策換版仍顯示送出的第 1 版及 `2026-12-20T00:30:47+08:00`。結束後才可明確送出第 2 版與新時間 | A 第 1–3 案 | jsdom 檢查欄位與 role，未驗實機讀屏 |
| 完成、拒絕或卸載 | `submit` 的 catch、finally 和卸載清理 | 基準未接住兩個 Promise 拒絕。修正後成功及拒絕均保留輸入、解除鎖定，無自動重送。拒絕僅顯示可行動提示。卸載後舊拒絕不會解除新表單的鎖或顯示舊錯誤 | A 第 1–4、6 案 | 控制回呼結束時機，卸載不取消已送請求 |
| 權限撤銷、主管 403、日期與時區 | `policyState`、`taipeiTimestamp`、`Result` 及原畫面回呼 | 基準與修正版撤權均隱藏版本、完成後仍禁送。sales 無表單。主管 403 保留追蹤碼。空白、無效日期、非整秒和不可用政策均禁送。台北跨日與秒數在三區一致 | A 第 5、7 案，B、D | A 的 fetcher 合成 403。B 透過行程內 TestClient 實驗主管 403，另用合成服務身分重放同一請求得 202，未變更指派、池紀錄或 outbox |
| 同候選回歸、獨審與 CI | 下列檢查與 PR → dev | 本機通過。Antigravity 在既有審查後依序獨審，同 SHA CI 與合併由既有流程記錄 | A–F、PR、handoff | 尚無獨審、CI 或合併結論 |

## 可重跑的本機檢查

工作樹根目錄使用 Node 22.23.5、npm 10.9.9、React 19.3.1、jsdom 26.1.0、Vite 8.3.8、Python 3.12.3、pytest 9.2.0。A 前六案掛載實際元件，第七案掛載正式畫面並替換 fetcher。B 的 GET 用合成資料，POST 使用 M11 路由、固定時鐘、記憶體 repository。各組重疊，分開計數。

| 編號 | 命令 | 結果 |
| --- | --- | --- |
| A | `node --test tests/modules/ownership_pool/ux5-policy-preview-inflight.test.mjs` | 基準 1 過、6 敗，退出 1。修正後 7 過，退出 0 |
| B | 分別以 `TZ=UTC`、`TZ=Asia/Taipei`、`TZ=America/New_York` 執行 `node --test tests/modules/ownership_pool/ux5-policy-preview-time.test.mjs` | 每區 4 過，各退出 0 |
| C | `node --test tests/modules/ownership_pool/ux5-*.test.mjs` | 60 過，退出 0 |
| D | `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool` | 164 過，退出 0，Starlette TestClient 的 httpx 棄用警告 |
| E | `npm run typecheck --prefix apps/admin -- --force`、`npm run build --prefix apps/admin` | 各退出 0，Vite 提示主 JS 超過 500 kB |
| F | 建置後執行 `node --test apps/admin/tests/foundation.test.mjs` | 107 過，退出 0 |

第一輪修正後 A 有 5 過、2 敗，退出 1。jsdom 在 datetime-local 秒數後補上 `.000`，改以送出前欄位值比對保留情況，回呼和 POST 仍逐字驗證整秒及固定偏移。B 首次 UTC 通過但同步測試回呼引發 React act 警告，改為只等待非同步回傳後重跑三區，該警告消失。以 `git archive 31a95834be9a5292f06addfdc91258c7db8b7ce0 apps/admin/src apps/admin/package.json` 匯出到暫存目錄，沿用 admin 相依套件並複製最終 A 到同相對路徑，重跑仍為上述基準結果。修正版 A–F 測試均無失敗或跳過。

母卡仍需處理主管與服務身分的 403 銜接、完整 S12.4 畫面及營運驗收。未核定的中斷與寬限政策維持原狀。未啟動伺服器、瀏覽器或 Docker，未驗證實機畫面、PG/RLS 或外部服務。
