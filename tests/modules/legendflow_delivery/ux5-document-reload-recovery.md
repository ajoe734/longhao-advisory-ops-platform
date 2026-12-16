# UX5-DELIVERY-DEV-2｜逐會員交付在同分頁整頁重載後恢復

接回原卡 `UX5-DELIVERY` 的 UC-08-B、S08.1（UI-18），對應 `project/ux-v5-workpackets/UX5-DELIVERY.md` 的查原交付、部分恢復與成功項排除。此卡限內部工作台。原卡、AUDIT 候選、App、screens、shell、共享契約及外部專案均未修改。

## 版本與重現

- 指定基準與首次反例使用的產品碼為 `06571e81779426472cdacbd6914db5b62f373e25`。僅新增反例的提交為 `9f32655310f69613e333da669b50fdc7d1137d10`，可在該版本以命令 A 重跑。
- `codex/ux5-delivery-dev-2` 已在 `8524fc4014efd231fcd3a6bdf1c5da74af45eb45` 正常合入 `origin/dev` 的 `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb`。下表修正版程式與測試 head 為 `877576b778b2dcfdfdb16eba22f3e93ebae986c5`。交審 head 含本文件，以 PR head 和本卡 handoff 的完整 `CANDIDATE_SHA` 交叉核對。
- 測試用 Vite 在記憶體建置 `apps/admin/src/main.tsx`，透過 App 的 `?as=operator#/deliveries?delivery=<id>` 實際填原因並按確認。合成身分以 HTTP 提供，模擬 HTTP 和確認對話框。保留分頁的 sessionStorage 字串，關閉舊 window，再把字串帶入第二個 JSDOM 並重新執行 bundle，不共用 JS 物件或 WeakMap。沒有啟動伺服器。
- 第一份文件提交失敗交付 v4 的死信工作 v9，模擬後端可能已受理但回應遺失。第二份文件讀到相同 failed 工作，若能操作就再次填相同原因並按重試。修前命令 A 退出 1，斷言 `2 !== 1`。兩次 POST 都是 `/api/v1/dead-letters/90000000-0000-4000-8000-000000000002/redrive`、`If-Match: "9"`，依序使用以下兩把鍵，本文逐位元組相同。

```text
redrive_delivery_event:87fcd1e1-ae46-4959-8a82-a772f1dc3845
redrive_delivery_event:65d50d63-8847-4bdb-9586-4dba0cdfdbd9
```

```json
{"reason_code":"核對原筆 A-09","approved_by":"90000000-0000-4000-8000-000000000001","expected_event_id":"90000000-0000-4000-8000-000000000003","revalidate_entitlement":true,"revalidate_content_expiry":true}
```

修後相同步驟合計 1 次 POST，第二份文件顯示原鍵、結果未知及「查詢原筆」。這些數字只計前端對 fake HTTP 的請求，無法推論後端受理或 provider 執行次數。

## 依據與驗收對照

- 修改 `apps/admin/src/features/legendflow_delivery/api.ts`，新增 `tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` 和本文件。實際入口為 `App.tsx` 的 `useDevIdentity`、`authorizedFetch`、`screens/research.tsx` 的 `DeliveryWorkspace`、`deliveryClient`、`RedriveReconciliation` 和 `FetchM09Api.recover`。原筆查詢原因為唯讀，只有使用者操作才會重播。
- M09 `service.py` 的 `list_deliveries` 依已驗證的租戶與讀取角色列出交付，`_delivery_actions` 提供目前可用動作與對應死信明細。契約沒有另一條交付明細 GET。新文件先由 shell 取得目前身分，再以該身分重新讀清單，按租戶及交付 ID 找回原命令。保存範圍限同分頁，沒有把 Authorization、角色、可用動作、完整會員回執或 provider reference 當作恢復資料。
- `api/openapi.yaml` 的兩個 POST、If-Match、Idempotency-Key 及本文欄位不變。查詢 CAS 用交付版本，重試 CAS 用工作版本。伺服器仍負責角色、租戶、核准者、事件、權益及時效核對。M09 `Delivery.to_api` 的查詢回應可省略清單專屬欄位。工作 202 只代表已受理，不能當成會員已送達。無資料表、migration、事件或外部 adapter 變更。

| 觸發情境與驗收 | 修正位置 | 修前與修後證據 | 檢查及限制 |
|---|---|---|---|
| 整頁重載、回應前卸載、完整原命令 | `target`、`commandBody`、`update`、`restore` | 修前同工作產生兩鍵。修後先寫入原交付、工作、事件、版本、原鍵、時間與序列化本文，再送出。換文件時 submitting 視為未知，遲到回應未寫入新畫面。儲存失敗時 0 POST，損壞本文無法送出 | A 第 1、3、8 例，僅模擬分頁保存 |
| 恢復前重新授權，缺明細、403、換身分及租戶 | `listDeliveries`、`authorize`、`storageKey`、`notify` | 授權讀取未結束不顯示原鍵。缺原筆、讀取遭拒、無身分或撤掉動作均不可重播。同名選單的不同 actor、同 actor 不同 tenant 各用自己的命令，切回原身分可恢復。輪換憑證後 POST 只用新憑證 | A 第 2、4、5 例。新授權由 HTTP fixture 提供 |
| 重播途中撤權 | `recover` 的 401/403 分支 | 在 `2e464333671f1682eef4c65cd7be9be04229d5dd` 重播 403 後清單已撤掉動作，仍看得到原鍵。修後撤權隱藏，重獲授權才以原鍵、原本文繼續。拒絕此次查詢不能證明首筆完成 | I 修前退出 1，1 通過、1 失敗。修後退出 0，2 通過。A 第 10 例 |
| 舊快照、另一人的操作、不同工作與成功項 | `sameLineage`、`sameJob`、`awaitingOriginal`、`recoveryAction` | 未知重試不可再次 POST。會員、發布、渠道、內容、權益、更正來源、工作或事件不符，版本降低或授權消失，不套用原命令，也不另開新命令。新版失敗或工作消失未解除待查。成功對象即使帶失敗動作也無重推 | A 第 1、6、7 例，B、C 補同文件切換、412、工作與合成 provider 呼叫次數 |
| 允許的原筆查詢重播 | `recover`、`command` | 原查詢以同一路徑、鍵、If-Match 及原序列化本文重播。低版本結果仍待查，吻合的回應才記下新版本，清單尚未追上時不能另發 | A 第 2、7、9、10 例，B 補重複點擊與失敗恢復 |
| 既有流程及建置 | 本卡兩個程式與測試檔 | 新舊 App、Python、admin 建置與契約檢查通過 | A–H，結果如下 |
| 獨立審查、CI 與合併 | 本卡候選紀錄及 PR | 交 Claude 獨審，核對同一 SHA 的 CI 後由既有流程合併，merge SHA 另外記錄 | 交接時待驗，不代簽 |

## 可重跑檢查

以下由指定工作樹根目錄執行，Node v22.23.5、Python 3.12.3。A–H 在上述程式與測試 head 全部退出 0，無 skipped。I 另列窄範圍前後比較。早期第 9 例曾在 submitting 畫面過早擷取快照，已改成等待重新讀取及「等待更新回執」後才關閉文件，沒有將該測試時序當成產品缺陷。

| 編號 | 命令 | 實跑結果 |
|---|---|---|
| A | `node --test tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` | 10 通過 |
| B | `node --test tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs` | 17 通過 |
| C | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/legendflow_delivery` | 83 通過 |
| D | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_delivery.py tests/modules/publication/test_uat.py` | 19 通過 |
| E | `npm run build --prefix apps/admin` | tsc 及 Vite 8.3.8 成功，207 個模組 |
| F | `python3 scripts/validate_contracts.py` | 14 模組、240 operations、406 schemas、64 event contracts |
| G | `python3 scripts/check_public_repository.py` | 公開倉庫指定檢查通過 |
| H | `git diff --check origin/dev...HEAD` | 無空白錯誤 |
| I | `node --test --test-name-pattern 'matching replay\|403 during' tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` | 修正撤權後 2 通過 |

C、D 各有 1 則 Starlette TestClient 使用 httpx 的棄用警告。E 有壓縮後 chunk 大於 500 kB 的警告。上述警告均未造成檢查失敗。

## 接回條件與未驗範圍

- 只保證同分頁保留的 sessionStorage。清除資料、關閉分頁或換裝置後無跨裝置恢復。對應不到原工作與授權時畫面只讀，舊紀錄留在原範圍。現有清單不能按命令鍵回查 redrive 的確定結果，未明時不自動解除。無可辨識的人工操作者或無法安全保存時停止送出。正式身分接線仍須提供可信的操作者與租戶授權。
- 依 VM 限制未啟動 dev server、瀏覽器伺服器、Playwright 或 Compose，未執行本機 PostgreSQL、實機截圖或真實通路驗收。舊版 `apps/admin/tests/delivery.mjs` 的獨立元件 fixture 缺操作者與租戶 ID，未作此次授權驗收入口。沒有發送客戶訊息。
- 由 candidate lifecycle 記錄同版審查、CI 及合併後，將本證據接回原卡 `UX5-DELIVERY` 的 UC-08-B／S08.1。原卡保留 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`，另取實機畫面、整合及外部驗收。
