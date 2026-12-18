# UX5-DELIVERY-DEV-6｜更正請求進行中阻擋重複提交

接回 [UX5-DELIVERY W04](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 UC-08-C／S08.2、UI-17。只改 [CorrectionWorkspace.tsx](../../../apps/admin/src/features/publication/CorrectionWorkspace.tsx)、[DOM 專測](ux5-correction-inflight.test.mjs) 及本紀錄。母卡、其候選及外部驗收維持原狀。

## 版本與範圍

- 開工時 `git fetch origin` 後，隔離分支 `codex/ux5-delivery-dev-6`、`origin/dev` 與遠端 dev 同為 B = `3078c903d32248d286cc1e849fe5f5a84cffdb5c`（#275）。`git merge-base --is-ancestor` 核對該合併退出 0。原診斷副本和 B 的元件 Git blob 同為 `e59d18dae31dd3b70ed1953aaab8b8a48fcbc2d4`。
- Supervisor 的 `show`、`list` 與容量設定顯示，開工時含本卡 Codex 使用 3/3 開發槽，Antigravity2 當時無在審卡，獨立負責後續審查。其他進行中及在審卡均未占用三檔。無同名遠端分支、PR、候選或前輪退修。
- 產品仍為 B 時先提交最小反例 R1 = `02a5abc5437c4a103c2c77b8d3a70e81cffd7813`，再擴為 R2 = `7e5d0565e3e1b5d4b748ce805bccba6e505a290e`。元件修正 F = `589d9bc4aab6816b7920b0b970e61a6ec611e9b8`。H = `dc556e022b20014449177af8f5beba41ef4ccaac` 再強化第 7 例的撤權後即時復權，並用完整 props 重掛第 9 例。H 之後只新增本紀錄。最終候選全長 SHA 見 PR head 與 Supervisor `CANDIDATE_SHA`。

## 逐項重現與修正

Vite 編譯正式元件和 [PublicationScreen](../../../apps/admin/src/screens/research.tsx#L351)，jsdom 以合成資料操作表單。下表以 H 的同一份測試對照 B 與 H。第 1–9 例控制父層回呼與資料更新，第 10–11 例僅替換 fetcher。次數代表回呼或合成 HTTP 請求，沒有推論伺服器重複寫入。

| 觸發條件與驗收 | 正式行為與修改位置 | 修前 B → 修後 H | 證據與限制 |
| --- | --- | --- | --- |
| 同輪雙提交、滑鼠連點與回呼內重入 | `submitCorrection` 先取消預設行為，立即寫入 `activeRequest`。`submission` 控制畫面，`authorized` 保留核對結果 | 同輪兩次 submit 從 2 次、按鈕可按，變為 1 次、停用。回呼內重入加連點及合成事件從 4 次變 1 次 | 專測 1、2。處理中顯示 `role="status"`，兩個輸入、查詢及提交皆停用，仍可讀替代報告 |
| 延遲完成、拒絕、同步拋錯及同步返回 | 同一入口支援 `void` 與 `Promise<void>`。同步回呼到微任務才釋鎖。拋錯與拒絕顯示無法確認結果，不顯示例外原文 | B 未鎖定，拋錯及同步返回均進入兩次。H 保留草稿，不宣告成功，維持授權和版本時可再次手動提交 | 專測 1–5。沒有計時重送或自動重載 |
| 版本前進、撤權及復權 | `canCorrect` 需目前授權及沒有進行中請求。原版號與授權變動清除 `lookup` | B 在改版或提前復權時可再查詢。H 未完成前無法提前解鎖，完成時若仍撤權繼續停用。新版或復權後必須重新查詢，核對新報告 ID 後才可手動提交 | 專測 6、7，加既有 [更正狀態](ux5-correction-state.test.mjs) 11 例及 [監控](ux5-publication-monitor-state.test.mjs) 10 例，含衝突、過期、讀取失敗與跨租戶拒絕 |
| 原發布切換、卸載後舊請求拒絕 | `sourceKey` 依租戶與原發布 ID 區隔草稿、版本下限與請求。卸載使舊請求失效，只有相同請求能更新狀態或釋鎖 | B 在未重掛直接切換時仍有舊草稿，卸載後有未處理拒絕。H 切到另一筆 v1 可獨立送出，舊拒絕無法解鎖新請求或寫入警示 | 專測 8、9。實際 [App](../../../apps/admin/src/App.tsx#L204) 按身分及路由重掛，`PublicationScreen` 按原 ID 設 key |
| 正式非同步呼叫端、回呼結束與業務結果 | `correct` 會提前返回或自行捕捉錯誤。成功呼叫 `reload`，失敗透過 `ActionError` 顯示。元件不從 Promise 推定業務狀態 | B 在回應前兩次點擊加一次 submit 各送 3 次 POST。H 兩種情境均只有 1 次。200 後重讀原件顯示 corrected 並禁送，503 僅見原錯誤及追蹤碼，保留輸入，不重送 | 專測 10、11。核對路徑、`If-Match` 為 `"3"`、冪等鍵及替代發布 ID、替代報告版 ID、去空白理由 |
| 同版獨審、必要 CI、合併 | Antigravity2 與 GitHub bus 對照候選 | 交審時待驗 | 合併 SHA 及母卡驗收另計 |

## 實跑結果

Node 22.23.5、npm 10.9.9、React 19.3.1、Vite 8.3.8、jsdom 26.1.0、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。最初共用的 `node_modules` 連結執行 `npm ls` 報缺件。僅解除隔離工作樹的連結，`npm install --prefix apps/admin --offline --ignore-scripts --no-audit --no-fund --package-lock=false` 與 `npm ls --prefix apps/admin --depth=0` 均退出 0。未改共用相依或 lockfile。

| 倉庫根目錄指令 | 版本 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: |
| `node --test tests/modules/publication/ux5-correction-inflight.test.mjs` | R1 | 1 | 0 | 1 | 0 |
| 同上 | R2 | 1 | 1 | 10 | 0 |
| 同上 | F | 0 | 11 | 0 | 0 |
| 同上，B 產品搭配 H 專測 | B | 1 | 0 | 11 | 0 |
| 同上 | H | 0 | 11 | 0 | 0 |
| `node --test tests/modules/publication/ux5-correction-state.test.mjs` | H | 0 | 11 | 0 | 0 |
| `node --test tests/modules/publication/ux5-publication-monitor-state.test.mjs` | H | 0 | 10 | 0 | 0 |
| `node --test --test-concurrency=1 tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` | H | 0 | 27 | 0 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/publication` | H | 0 | 49 | 0 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/modules/legendflow_delivery` | H | 0 | 123 | 0 | 0 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_delivery.py` | H | 0 | 2 | 0 | 0 |
| `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin`、`git diff --check 3078c903d32248d286cc1e849fe5f5a84cffdb5c..HEAD` | H | 各 0 | 3 條指令 | 0 | 0 |
| `npm exec --offline --yes --package=tsx@4.23.16 -- tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/delivery.mjs` | B、H | 各 1 | 各 0 | 各 1 個腳本 | 0，後段未執行 |
| `node --test apps/admin/tests/delivery-monitor-layout.mjs` | B、H | 各 1 | 各 0 | 各 1 | 各 3 |

H 的通過項合計 59 項 Node 測試及 174 項 pytest。三次 pytest 均有 Starlette TestClient 棄用警告。Vite 提醒主 JavaScript 壓縮後超過 500 kB。以上未合併計算舊版或重複執行次數。

### 基準對照與原有失敗

B 的 `delivery.mjs` 於改動前直接執行。另以 `git archive` 匯出 B 的 `apps/admin` 至獨立暫存目錄，沿用上述離線安裝與 build 指令，重跑 layout。第一次將快照置於 `node_modules` 內導致 TypeScript TS2883，移至獨立暫存目錄後正常建置，才採計腳本結果。B 的最終專測對照也使用獨立快照，可重現如下。

```sh
B=3078c903d32248d286cc1e849fe5f5a84cffdb5c
H=dc556e022b20014449177af8f5beba41ef4ccaac
snapshot=$(mktemp -d)
git archive "$B" apps/admin | tar -x -C "$snapshot"
git archive "$H" tests/modules/publication/ux5-correction-inflight.test.mjs | tar -x -C "$snapshot"
npm install --prefix "$snapshot/apps/admin" --offline --ignore-scripts --no-audit --no-fund --package-lock=false
node --test "$snapshot/tests/modules/publication/ux5-correction-inflight.test.mjs"
```

- [delivery.mjs 第 64 行](../../../apps/admin/tests/delivery.mjs#L64) 等待「查詢供應商並對帳」啟用失敗，未進入後段更正流程。樣本只有角色，缺 `actor_type=human`、`actor_id`、`tenant_id` 與 `content_sha256`。
- [delivery-monitor-layout.mjs 第 76 行](../../../apps/admin/tests/delivery-monitor-layout.mjs#L76) 找不到 `#m09-reason`，呼叫 `closest` 時為 null。樣本有 actor ID，缺 human 類型、租戶及內容摘要。另三個 Edge 案例需授權 Windows 環境。
- 兩者均受 [deliveryClient、validTarget、recoveryAction](../../../apps/admin/src/features/legendflow_delivery/api.ts) 限制。[RedriveReconciliation](../../../apps/admin/src/features/legendflow_delivery/RedriveReconciliation.tsx#L129) 在唯讀時無原因欄且停用操作。兩份樣本及 M09 程式均保留原狀。

## 契約與未驗範圍

[PublicationScreen.correct](../../../apps/admin/src/screens/research.tsx#L392) 以原發布 ID 和版號呼叫 [FetchM08Api.linkCorrection](../../../apps/admin/src/features/publication/api.ts)，沿用 [PublicationCorrection](../../../api/openapi.yaml#L19880) 與 `link_publication_correction`。`reason_code` 上限 80 字。[M08Controller](../../../apps/api/src/modules/publication/http.py) 解析強 ETag。[PublicationService](../../../apps/api/src/modules/publication/service.py#L317) 以 `_publication_actions` 提供操作，命令重查 analyst_reviewer、租戶、原件狀態、版本、替代發布、報告及受眾範圍。原件須 published 或 partially_failed，替代件須 published。沿用 `publication.corrected` 1.0.0 與 [publication.publication](../../../database/migrations/0001_domains.sql#L1679) 的租戶、ID 複合主鍵及正整數版本。無 API、事件、權限、資料結構或正式設定變更，無 migration 或回填。

本機只驗證合成資料、jsdom 與程式內測試。未執行實體瀏覽器、截圖、PG 或真實供應商操作。原 POST 412 尚由父層錯誤提示處理，衝突回歸以既有元件狀態驗證。SignScreen、POST 412 正式接線、更正回研究簽署與影響通知、瀏覽器及外部驗收留在母卡。未改 `research.tsx`、現役服務或訂閱草稿。
