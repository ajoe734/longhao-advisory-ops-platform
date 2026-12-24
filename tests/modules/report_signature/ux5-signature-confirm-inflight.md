# UX5-RESEARCH-DEV-5｜簽署確認等待與同步重入

接回 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) 的 UC-07-A 第 2 步、S07.1 本人確認。變更限於 [SignatureConfirmation](../../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx)、[DOM 回歸](ux5-signature-confirm-inflight.test.mjs) 與本檔。Codex 首次交審，無前輪退修。指定 Antigravity 獨立複審。

## 版本與重現

- 分支 `codex/ux5-research-dev-5`。開工時 `git fetch origin` 後 HEAD 與 origin/dev 同為 `8eb6ca212543b766622f2f9ba95eda679b855d2f`，沒有同名遠端分支、PR 或已鎖候選。`git merge-base --is-ancestor 3137bf86fe9c2a0fbc70dc7673d7ee287bad00d6 HEAD` 退出 0，包含 [DEV-4 診斷](../../diagnostics/ux5-sign-screen-preview.md)。
- Supervisor 在 `4b53c3bc116ac461697e3e91cfceb185825a53b9` 觀察到連按兩次進入回呼。至開工基線，M07 前端和 `screens/research.tsx` 無差異。下方 A 將原 probe 的兩次 click 放在同一個 React act，首筆 Promise 保持未完成，直接斷言回呼次數及按鈕狀態。缺依賴的隔離建置未列入重現。
- 只加反例 `b0fba2297c03516c938c312f275dd3ead661109d`，修正 `c8cb80d82518138d415478781f38dcb1a53ed9aa`，產品與 13 例測試定版 `088b29993c750aa3fc1f36d00e3e92c40b121a80`。其後只新增本證據檔。完整候選 SHA 由 PR head 及 Supervisor handoff 記錄，合併 SHA 另由 GitHub bus 記錄。

## 實作與責任

[SignScreen.sign](../../../apps/admin/src/screens/research.tsx) 先等 getReportVersion 再呼叫 requestSignature。原先按鈕直接綁 onConfirmSign，兩次啟動都能進入首段讀取。此次保留無參數回呼，接受 void 或 Promise<void>。confirmSign 在呼叫前把本次物件放進 activeRequest，直到回呼結束後的微任務才比對物件並釋放，同步返回或拋錯也能防止同輪重入。只有本次操作能結束自己的等待狀態。

依 [UI-15](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md) 與 [設計 tokens](../../../design/tokens.json)，沿用原生按鈕、文字狀態及既有樣式。送出中停用確認、重新檢視勾選及元件內的重載。換預覽或簽署者仍清除勾選，保留等待並避免把舊回呼錯誤顯示在新預覽。回呼拋錯或拒絕時用一般提示引導查原筆，不呈現原始錯誤、不自動再送。正式 SignScreen 自行攔截 API 錯誤，元件不能從回呼結束推論已簽署或已發布。

[FetchM07Api](../../../apps/admin/src/features/report_signature/api.ts) 與 [原筆恢復](../../../apps/admin/src/features/report_signature/signatureRequestRecovery.ts) 未改。依 [OpenAPI](../../../api/openapi.yaml) 的 request_analyst_signature，保留 If-Match、Idempotency-Key、兩摘要、credential_id、required_review_ids 與 signing_intent_confirmed。202 僅表示受理。[M07 service](../../../apps/api/src/modules/report_signature/service.py) 的 _version_actions、request_analyst_signature 仍檢查授權、租戶、版本、覆核及專業資格。授權分析師明確確認，核驗成功後由 [report.signature_verified](../../../events/registry.json) 觸發 M08 自動發布。無新增簽署或發布入口。

[既有資料表](../../../database/migrations/0001_domains.sql) report.report_version 與 report.signature_request 使用 UUID 租戶及資源 ID、整數 version。412 比對同一資源的 version，畫面版次 version_number 另計。無 API、事件、transport、權限或 schema 異動，無 migration 或資料回滾需求。

## 逐項驗證

| 觸發與驗收 | 正式位置 | 修前 → 修後或修後回歸 | 證據與限制 |
| --- | --- | --- | --- |
| 未完成時同步連按 | confirmSign、activeRequest、submission | callbacks_before_first_settles=2、disabled=false → 1、true。aria-busy 與 aria-describedby 指向的送出中提示可辨識 | A、B 第 1 例。只計元件回呼，不推論後端建立兩筆 |
| 鍵盤重複啟動、同步巢狀 click | 同一按鈕及 guard | Enter、空白鍵首次可啟動，回呼尚未返回 Promise 時再按及後續連按均維持 1 次 | B 第 2–3 例。JSDOM 補送 detail=0 的 click 模擬鍵盤預設動作 |
| 正常完成、拒絕、同步返回與拋錯 | confirmSign 收尾及錯誤提示 | 等待解除，無自動重送或假成功，另一次明確點擊可進入回呼 | B 第 4–7 例。合成回呼 |
| 換回呼、簽署者、快照或經 loading 返回，舊操作延遲拒絕 | activeRequest、previewChanged | 同次掛載維持停用。舊回呼不污染新預覽，重新掛載後舊拒絕也不清除新等待 | B 第 8–9 例。跨掛載的原筆保護仍屬 transport |
| 資格未確認、撤權後恢復再撤權、412 與處理中 | allowed、recheck、reviewed、[failedState](../../../apps/admin/src/features/report_signature/viewState.ts) | 結束等待仍服從當下資格與 allowed_actions。版本 4 不可越過 412 要求的 5，重載到 5 後須重閱並再次確認。處理中保留原收據 | B 第 10–13 例及既有 [衝突測試](ux5-signature-conflict.test.mjs)。父層傳入狀態 |
| 未知查原筆、拒絕與並行防重 | requestSignature、recoverSignatureRequest | [原筆恢復測試](ux5-signature-request-recovery.test.mjs) 12 過，保留未知阻擋及授權查詢 | B、C。合成身分、模擬 HTTP 與 provider |
| 同版獨審、CI、合併及母卡接回 | PR head 與 candidate lifecycle | 交審時留待 Antigravity 原生核對獨立性及複審，GitHub bus 收錄同版 CI、合併證據 | 依候選與合併紀錄接回 S07.1，本卡不代行原卡實機驗收 |

## 重跑方式

Node 22.23.5、npm 10.9.9、React 19.3.1、JSDOM 26.1.0、TypeScript 7.0.2、Vite 8.3.8、Python 3.12.3、pytest 9.2.0。起初共用 node_modules 連結的 npm ls 報相依不齊，僅移除本工作樹連結後在此隔離安裝，未改動共用目標或 lockfile。以下從工作樹根目錄執行。

```sh
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --prefer-offline --fetch-retries=1
npm ls --prefix apps/admin --depth=0
# A
node --test tests/modules/report_signature/ux5-signature-confirm-inflight.test.mjs
# B
node --test --test-reporter=spec tests/modules/report_signature/ux5-signature-confirm-inflight.test.mjs tests/modules/report_signature/ux5-signature-conflict.test.mjs tests/modules/report_signature/ux5-signature-request-recovery.test.mjs
# C
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/report_signature --tb=short -rs
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
git diff --check 8eb6ca212543b766622f2f9ba95eda679b855d2f HEAD
python3 scripts/check_public_repository.py
```

| 檢查 | 版本 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: |
| A 修前 | b0fba229 | 1 | 0 | 1 | 0 |
| A 修後 | c8cb80d8 | 0 | 1 | 0 | 0 |
| B 等待 13、衝突 14、原筆 12 | 088b2999 | 0 | 39 | 0 | 0 |
| C M07 模組 | 088b2999 | 0 | 56 | 0 | 0 |

安裝、相依核對、typecheck、build、diff --check、公開庫檢查均退出 0。建置 234 個模組，主 JS 1,040.65 kB，Vite 提示超過 500 kB。B、C 合計 95 過，A 不重複計數。

## 母卡保留項

未改 research.tsx。W03–W05 仍須處理非空 credentialId 被推定為合格、確認後重新 GET 代換預覽的 ETag／摘要／覆核名單、整包差異、畫面 412 與未知查原筆接線。SignScreen.sign 捕捉失敗後僅設定錯誤，測試的 412 由正式 failedState 加舊值產生，未驗證整頁會進入該狀態。BIZ-SIG-01 正式資格、簽署方式及供應商設定待核定。未跑 PostgreSQL、實機鍵盤、讀屏、兩寬排版、真實簽章、外部發布或母卡驗收。
