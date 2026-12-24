# UX5-RESEARCH-DEV-4｜SignScreen 首次送簽診斷

**目前完整診斷退出 1。** 正式畫面會把未核驗的憑證顯示為有效，並在首次送簽前採用本人未檢視的新版。15 例中 6 敗、9 過、0 略過。兩個產品缺陷都還在。此卡只交付[可重跑診斷](ux5-sign-screen-preview.test.mjs)與本紀錄，接回 [UX5-RESEARCH](../../project/ux-v5-workpackets/UX5-RESEARCH.md) W03–W05、S07.1、UC-07-A-E01 及 S07.2 的原請求恢復回歸。

## 版本與範圍

- 首輪，無前輪退修。Codex 在 `codex/ux5-research-dev-4` 實作，Antigravity2 獨審。未改母卡、原候選、畫面、授權、API、既有測試、CI、鎖檔或外部專案。
- 派工基準 `3078c903d32248d286cc1e849fe5f5a84cffdb5c`。核對無既有遠端任務分支、PR 或候選後，`git fetch origin`、`git merge --ff-only origin/dev` 快轉至實際 base `65150f284be21d81f58084cbb6fc1e25caa4d5e9`。差異僅為 orchestrator 收件匣及其測試，已含 DEV-3 合併 `9a1f97955799fc0d82d568ff1028f6b349586565`。
- W03 最小重現 `177ed905467939c92afa90b22f972249a3addc83`。完整測試 head `83dd5226e6b96a9f028ccbc6360a87b304e17da1`，測試檔 Git blob `cfe68509e1d015e1ccb1725191be4367e0ec0345`。其後僅新增本檔。最終交審 SHA 見 PR head 和 Supervisor 的 `CANDIDATE_SHA`，與測試提交及後續 merge SHA 分列。

## 實際操作及判定

1. Vite 打包 [research.tsx 的 SignScreen](../../apps/admin/src/screens/research.tsx#L312) 與 [authorizedFetch](../../apps/admin/src/shell/runtime.ts)。`mount` 以 UI-16 的 `/report-versions/:id/sign`、合成 human 身分及 React DOM 在 jsdom 掛載正式畫面。讀取用 analyst，送簽另有 analyst_signer。只替換身分與 fetch，核對身分標頭、方法及路徑，未定義的請求直接報錯。每例卸載、清除分頁儲存。無真實外送。
2. `enter` 對正式憑證欄送 input 事件。`inspect` 核對畫面版次、正文與整包摘要、期限、決策、Portfolio、簽署者、文案、受眾與自動發布提示。ETag 和必要覆核 ID 由同一次預覽 GET 記下，畫面未直接列出這兩者。未證明完整附件和私密內容可預覽。
3. `activate` 若有可用的檢視勾選框會先勾選，檢查尚未 POST，再按一次正式「確認簽署」。沒有傳入自造 signer、替代元件、假回呼或直接呼叫送簽 API。初次 ready **沒有勾選框**，實測 `checked: null`。未確認控制只驗未按確認不送出。第 15 例另以真實操作走到合成 412，仍無重載按鈕或勾選框，原按鈕仍可用。[SignatureConfirmation](../../apps/admin/src/features/report_signature/SignatureConfirmation.tsx) 的 `showReview` 只在 conflict 或 stale 後重載才會成立。此處 `SignScreen.sign` 失敗只設 `setError`，畫面讀取失敗呼叫 `m07Failed` 也未帶 previous。實際勾選、取消和再次確認由既有 DEV-3 元件回歸覆蓋，未宣稱在本次 SignScreen 操作過不存在的控制項。
4. 每例輸出 `preview`、`reads`、`activation`（有點擊時）、`posts` 及 GET／POST 總數。保留實際 If-Match、完整五欄本文與合成回覆狀態。W03 要求未核驗時不能顯示有效、啟用或送出。W04 在按下後才切換讀取結果，須實際讀到變更。任何 POST 都先逐欄比對預覽，再要求變更後重新檢視前為零筆。若資格門檻先擋下，不能把沒跑到版本比較算作 W04 通過。
5. [M07 service](../../apps/api/src/modules/report_signature/service.py) 的 `_version_actions` 依角色、狀態給動作，並未核驗這次輸入的憑證。[ReportVersion](../../api/openapi.yaml#L19266) 和 DevIdentity 沒有該憑證的資格判定欄位。後端 `request_analyst_signature` 另有 CAS、摘要、覆核、`_signing_denial` 和 `_verify_qualification`。診斷以未知 UUID 的合成 403 與另一 UUID 的合成 202 區分回覆，沒有新增資格欄位。202 只模擬 pending 收據。未證明後端接受錯版、繞過資格或完成簽章。

## 六個失敗反例

預覽 GET 1 都是同一資源 `00000000-0000-4000-8000-000000000010`，畫面 v2，CAS 4、ETag `"4"`，正文 A、整包 B、覆核 [16]，文案「已閱合成文案」，受眾 PREVIEW。A、B、C、D 各代表小寫 a、b、c、d 重複 64 次的合成摘要。[16]、[21] 是 `id(16)`、`id(21)`，完整值由每例輸出。POST 一律走該資源的 `/signature`，實測 `signing_intent_confirmed=true`。

| 例與觸發 | 首次 POST 的 If-Match、正文、整包、覆核 | GET / POST | 實際結果 |
| --- | --- | ---: | --- |
| 1 W03 未核驗，輸入 id(2) | `"4"` A B [16] | 3 / 1 | 「資格未確認」變「資格有效」，disabled=false，送出後才收到 qualification_invalid 403 |
| 2 W04 只變 CAS 及 ETag | `"5"` A B [16] | 4 / 1 | 換用新 ETag |
| 3 W04 只變正文摘要 | `"4"` C B [16] | 4 / 1 | 換用未閱正文摘要 |
| 4 W04 只變整包摘要 | `"4"` A D [16] | 4 / 1 | 換用未閱整包摘要 |
| 5 W04 只變必要覆核 | `"4"` A B [21] | 4 / 1 | 換用另一筆覆核 |
| 6 W04 整包改版，含文案及受眾 | `"5"` C D [21] | 4 / 1 | GET 2 起回「未閱合成文案」與 UNSEEN，首次 POST 已換包 |

W04 的 id(3) 僅供測量送出內容，無正式資格證明。GET 2 是 `SignScreen.sign` 重新取值，GET 3 是 [requestSignature](../../apps/admin/src/features/report_signature/signatureRequestRecovery.ts) 的 `target` 再查。兩次都回新版，`matchesPackage` 比對的是畫面已代換的本文，無從找回原預覽。GET 4 是合成 202 **之後**重載的 signature_pending，前三次才是送出前讀取。單欄案例故意固定其他欄位，並未主張資料庫會原地改寫凍結包。依 [0001_domains.sql](../../database/migrations/0001_domains.sql#L1423)，report.report_version 的整數 version 與報告版號分開。沒有 DB 寫入、migration 或回滾需求。

## 九個通過的控制案例

| 例與觸發 | GET / POST | 通過範圍 |
| --- | ---: | --- |
| 7 整包不變 | 4 / 1 | If-Match `"4"`、A B [16]、id(3)、本人確認均相符，202 後重載停用 |
| 8 只有讀權且無送簽動作 | 1 / 0 | 顯示不允許簽署，點擊無效 |
| 9 輸入再清空 | 1 / 0 | 回到資格未確認，點擊無效 |
| 10 檢視但未按確認 | 1 / 0 | 輸入和預覽本身無副作用 |
| 11、12 初讀 403、503 | 各 1 / 0 | 有錯誤提示，沒有摘要和確認按鈕 |
| 13 按下後讀取 503 | 2 / 0 | 顯示 read_failed，未送出 |
| 14 到 API 再查時才改版 | 3 / 0 | 4 → 4 → 5，出現重新檢視提示，API 成功攔下，與第 6 例區分 |
| 15 首次 POST 收 412 | 3 / 1 | 顯示 version_conflict，沒有自動重送。不能據此認定可安全手動重試 |

## 從工作樹根目錄重跑

Node 22.23.5、npm 10.9.9、React 19.3.1、Vite 8.3.8、jsdom 26.1.0、Python 3.12.3、pytest 9.2.0。最初 `npm ls --prefix apps/admin --depth=0` 在共用連結報缺 Playwright 及額外套件。只移除本工作樹的連結，保留目標，改用快取安裝隔離相依。下列安裝及再次核對均退出 0。已有對應相依即可直接從 `probe=` 開始。各命令獨立執行，保留非零退出碼。

```sh
npm install --offline --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false
npm ls --prefix apps/admin --depth=0
probe=tests/diagnostics/ux5-sign-screen-preview.test.mjs
node --check "$probe"
node --test "$probe"
node --test --test-name-pattern='^W03' "$probe"
node --test --test-name-pattern='^W04' "$probe"
node --test --test-name-pattern='^control:' "$probe"
node --test tests/modules/report_signature/ux5-signature-request-recovery.test.mjs
node --test tests/modules/report_signature/ux5-signature-conflict.test.mjs
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/report_signature --tb=short -rs
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q qa/test_ux_v4_recovery.py -k signature --tb=short -rs
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
git diff --check 65150f284be21d81f58084cbb6fc1e25caa4d5e9 HEAD
python3 scripts/check_public_repository.py
```

| 檢查 | 提交 | 退出碼 | 過 | 敗 | 未選取 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 最小版整檔 | 177ed905 | 1 | 0 | 1 | 0 | 0 |
| 定版整檔 | 83dd5226 | 1 | 9 | 6 | 0 | 0 |
| ^W03 | 83dd5226 | 1 | 0 | 1 | 14 | 0 |
| ^W04 | 83dd5226 | 1 | 0 | 5 | 10 | 0 |
| ^control: | 83dd5226 | 0 | 9 | 0 | 6 | 0 |
| [DEV-2 原請求恢復](../modules/report_signature/ux5-signature-request-recovery.md) | 83dd5226 | 0 | 12 | 0 | 0 | 0 |
| [DEV-3 衝突與重載](../modules/report_signature/ux5-signature-conflict.md) | 83dd5226 | 0 | 14 | 0 | 0 | 0 |
| M07 pytest | 83dd5226 | 0 | 56 | 0 | 0 | 0 |
| QA 恢復依 signature 篩選 | 83dd5226 | 0 | 8 | 0 | 8 | 0 |

子集不重複計數。定版語法、typecheck、build、diff 與公開儲存庫檢查均退出 0。Vite 轉換 225 模組，主 JS 964.00 kB，超過既有 500 kB 提示門檻。QA 有一次 Starlette TestClient 使用 httpx 的棄用提示。

## 同候選交接與未驗項

- 交審時待 Antigravity2 同 SHA 獨審及必要 hosted CI。現有 CI 的 Node 清單選取 `tests/modules/*/ux5-*.test.mjs`，未選取本診斷。CI 綠燈不能代替上列重跑結果。由既有 candidate lifecycle 留存審查、CI 與合併證據。
- 由母卡原畫面唯一寫入者接回 W03 的權威資格與已閱快照、W04 的差異和重新確認。修後重跑同一診斷，核對未核驗不得啟用，已讀與新讀不同時不得 POST，合法不變包仍可送一次。若新資格契約使原前提不再可達，須核對真實投影並補合成邊界，不能自行傳入 signer 或將未觸發算通過。
- W05 沿用 DEV-2 對未知查原筆、跨載入阻擋換鍵重送、明拒後重試的回歸。S07.2 查原筆、簽章核驗、自動發布及可讀性仍須母卡接線驗收。本次未啟動開發或預覽伺服器，未跑瀏覽器、PostgreSQL、真實身分或簽署服務。保留 PROFILE 範圍准入、FOUNDATION、DECISION、BIZ-SIG-01 正式設定與母卡 `operational_acceptance_sha`、`ux_v5_acceptance_report`。
