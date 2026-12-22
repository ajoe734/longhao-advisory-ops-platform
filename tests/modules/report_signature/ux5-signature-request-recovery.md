# UX5-RESEARCH-DEV-2｜M07 簽署請求待查與原筆恢復

本次接回 [UX5-RESEARCH 工作包](../../../project/ux-v5-workpackets/UX5-RESEARCH.md) W05、UC-07-B、S07.2 的 API 層。Owner Codex，指定獨審 Claude。本輪為首次候選，沒有前輪退修。未更動母卡、母卡候選或其他工作流。

- 分支 `codex/ux5-research-dev-2`。開工時 `git fetch origin` 後的 `origin/dev` 與工作樹皆為 `c80cd53d85c7afd5c504877590446c9b415e410b`，無既有遠端任務分支或 PR。
- 產品與測試定版 `454d518ab621ce525bc24dab9a998c252207f01c`。其後僅加入本證據檔。交審完整 SHA 以 PR head 及 Supervisor handoff 讀回為準。獨審、完整 hosted CI 和 merge 由同候選流程另記。
- 四個變更檔為 [正式 API](../../../apps/admin/src/features/report_signature/api.ts)、[原簽署請求保存與查詢](../../../apps/admin/src/features/report_signature/signatureRequestRecovery.ts)、[Node 測試](ux5-signature-request-recovery.test.mjs) 和本檔。無 API schema、事件、權限、migration、鎖檔、CI 或外部專案變更。

## 呼叫端、資料與權限

- `App.tsx` 每個登入身分建立 `authorizedFetch`。現有 `screens/research.tsx` 的 `ReportVersionsScreen` 和 `SignScreen` 都以兩個參數建立 `FetchM07Api`，唯一送簽入口為 `SignScreen.sign`。保留 constructor、四個命令參數和成功的 `Versioned<SignatureSession>`。原先直接呼叫 `command<SignatureSession>` 的路徑已移除。其他命令維持原契約。
- `api/openapi.yaml` 的 `get_report_version`、`AnalystSignatureRequest`、`request_analyst_signature` 和 `SignatureSession` 規範命令。先固定 JSON，再以不取快取的授權 GET 驗證 tenant、report、版本、強 ETag、ready_to_sign、allowed_actions、兩份 SHA-256 及覆核集合。GET 只供比對，不能改寫呼叫端傳入的版本、本文、鍵或 If-Match。資格 ID 為 UUID，需本人明確確認。送出只接受五個契約欄位。
- 沿用 `features/recovery/view.ts` 以 fetcher 隔離進行中的操作，及 `features/people/api.ts`、`legendflow_delivery/api.ts` 的同分頁 sessionStorage 送出前寫入模式。由授權 GET 取得 tenant_id 與 report_id 作為阻擋範圍，涵蓋同報告其他版次。原記錄只含範圍、reportVersionId、ETag、原鍵、序列化本文、時間、獨立 UUID 追蹤碼，找到原筆後可加 requestId。不保存 Authorization、名冊、簽章檔、權限或回應。寫入失敗即停，回應只可替換仍相符的記錄。
- 現有兩參數入口未提供 actor_id，不能以偏好選單或輸入的 credential_id 判斷登入者。同一分頁切換身分後，同租戶同報告仍受未決記錄保護。API 不回傳本地原鍵或本文。查詢僅傳已授權的版本 ID 或原案件 ID，沿用當前 fetcher 與 `features/recovery/api.ts` 的 `RecoveryApi.list/get`，完全沒有重播 POST。伺服器 `modules/recovery/{service,sources}.py` 及 M07 `authorize_signature_recovery` 依當下租戶、原簽署者、角色及資料範圍決定可見性。具獨立查詢權的覆核人仍依原有授權讀取。
- M07 `http.py` 的 `M07Controller` 接收請求端 X-Correlation-Id。`service.py` 的 `request_analyst_signature` 先授權、依 tenant/actor/operation/key 及本文查回執，再檢查 CAS、資格及建立工作階段。`_recovery_session` 從原稽核項投影追蹤碼。HTTP middleware 另產生的回應追蹤碼不可代替原碼。`database/migrations/0001_domains.sql` 的 report.report_version 與 report.signature_request 以 tenant_id、id UUID 和整數 version 記錄報告及請求。前端不碰資料庫，無需遷移或資料回滾。

## 接回方式與限制

1. 收到 `SignatureRequestUnknown` 時停用再次簽署，使用原版本呼叫 `api.recoverSignatureRequest(reportVersionId, requestId?)`。只在明確查詢時 GET。沒有本分頁待查記錄回 null，不能據此推論供應商未受理。通過核對後只回傳伺服器提供的案件，等待與未知保留原筆。
2. UC-21 依原版本過濾，頁面須完整，案件須唯一對應 kind、related_id、原追蹤碼。詳情另核 id、ETag、版本前進、摘要及狀態一致。僅 verified/succeeded 對應 signed 與 signature_id，或 failed/failed、expired/closed 對應 ready_to_sign 才解除待查。明確拒絕後必須另行確認才可新送。202 只代表受理。此流程不簽核、不發布、不觸發 provider 重送。
3. 若首次查詢時已完成並離開清單，可傳入另由授權管道查得的原 requestId 做詳情比對。沒有唯一原筆、回應衝突、存取被拒、查詢未開通或首次根本未抵達時，需查證原筆，不提供本機清除或換鍵捷徑。關閉分頁、清除儲存、跨裝置和多分頁互斥不在 sessionStorage 的保障內。UC-21 路由目前僅在合成環境接線。
4. **母卡仍未完成**。`SignatureConfirmation` 的 onConfirmSign 沒有攜帶已閱快照。`SignScreen.sign` 仍在預覽後重新 GET，可能在首次送入 API 前更換 ETag、摘要和覆核名單，且畫面仍以 credentialId 非空顯示 qualified。此次 API 無法還原預覽版本。待共用畫面寫入權釋放，由 UX5-RESEARCH W03–W05 固定預覽、接伺服器資格與差異再確認、接上明確查原筆及 S07.2 發布／可讀／交付狀態。未修改 research.tsx，未完成正式簽署、真實 provider、瀏覽器或母卡外部驗收。BIZ-SIG-01 供應商、正式身分與部署設定仍待確認。

## 逐項重現與驗證

表中的序號依 Node 測試檔排列。舊版反例均先在僅增測試的提交執行。擴充覆蓋未在舊版實跑者只列修後結果。

| 觸發或驗收 | 實作與依據 | 舊版 → 修後 | 驗證與未驗項 |
| --- | --- | --- | --- |
| 受理後丟回應、再按換鍵 | FetchM07Api.requestSignature、requestSignature、stored | 11f75c4 的合成 provider 接受首筆，次筆換鍵 POST 收 412，兩次 POST。bec886e 起僅一次 | A，Node 1。舊版證明換鍵送出，未推論後端雙重落帳 |
| 並行、精確保存、重建 API 和整頁重載 | sessions、replace、target、matchesPackage | 修後在 POST 時已可讀回原版、原 ETag、原鍵和逐字本文，改動呼叫物件無效。新文件只轉移 Storage 字串 | D，Node 1–3、10–11。涵蓋送出未回時重載、延遲完成、配額與損壞 |
| 變更 ID、ETag、兩摘要、覆核、資格或意圖 | 同 tenant/report 保護，舊直接送出路徑移除 | 修後變更內容和同報告新版均未再 POST | D，Node 3、11。首次畫面預覽缺口仍在 |
| 租戶、換人、登出、撤權 | 授權 GET、RecoveryApi、authorize_signature_recovery | 同報告換人找不到原筆、跨租戶讀不到該範圍、登出遭拒，切回可查。無重播 | D、F，Node 5–6，合成身分 |
| 明確拒絕、錯誤或不完整回執 | rejected、validSession、terminal | bf495c1 對缺 provider ref 及終態矛盾各失敗一次，a1872c1 修後保留待查。403 明拒或查得確切失敗後允許重新確認 | B、D，Node 6–11 |
| 恢復成功、離開清單及未明持續阻擋 | recoverSignatureRequest，明確 GET 清單及詳情 | f1d91d6 首查已離開清單即失敗。454d518 可用已知原 ID，錯 ID 或追蹤碼不解鎖。等待核驗後查得 verified，未新增簽署 | C、D、F、G，Node 4、6、8、12 |
| Claude 獨審與完整 CI | PR head、Supervisor candidate lifecycle | 待同 SHA 獨審和 GitHub 完整 CI | 不自審，不代寫合併或驗收 |
| 母卡預覽固定、畫面及正式簽署 | SignScreen、SignatureConfirmation、W03–W05 | 未修、未驗 | 共用畫面與正式環境留母卡 |

## 可重跑檢查與結果

工作樹根目錄執行。Node 22.23.5、npm 10.9.9、jsdom 26.1.0、TypeScript 7.0.2、Vite 8.3.8、Python 3.12.3、pytest 9.2.0。Node 以 Vite 記憶體打包正式 API，在 JSDOM 新文件重建模組及 fetcher，HTTP 為合成邊界。無開發伺服器、預覽伺服器或 Docker。

```sh
testfile=tests/modules/report_signature/ux5-signature-request-recovery.test.mjs
node --test "$testfile"
node --test --test-name-pattern='delayed|mismatched|invalid receipts' "$testfile"
node --test --test-name-pattern='absent from the queue' "$testfile"
node --test --test-name-pattern='absent from the queue|explicit GET|definite failure' "$testfile"
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q tests/modules/report_signature --tb=short
PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q qa/test_ux_v4_recovery.py -k signature --tb=short
npm --prefix apps/admin run typecheck
npm --prefix apps/admin run build
git diff --check origin/dev HEAD
python3 scripts/check_public_repository.py
```

- A 單例版 `11f75c4fd4ba27f745348066e253d7984d91dea4` 退出 1，1 敗。`bec886e9dc830a9cbcd441d4bc4d7d2f8eafd10a` 退出 0，1 過。擴充至 `d2bac6529bb1ccb0b8dbf045698038b8c70e8d58` 退出 0，10 過。
- B 第二條 Node 篩選在 `bf495c16195090c39d88cea3349fdea522682f46` 退出 1，2 敗 1 過。`a1872c1578ef76b98db27f54a0f18530f8236e00` 篩選 3 過，全部 11 過，均退出 0。
- C 第三條 Node 篩選在 `f1d91d62573b2e8d137a97c14c15161eb2a18f6d` 退出 1，1 敗。454d518 採第四條篩選退出 0，3 過。
- D–G 以下均為產品及測試定版 454d518。D 完整 Node 專項退出 0，12 過，0 敗，0 跳過。前述子集不重複計數。
- E report_signature 回歸退出 0，56 過，無跳過。涵蓋 M07 UAT 對應的合成測試、HTTP、權限、冪等回執、CAS、worker 與 UI 靜態契約。
- F 既有恢復測試依 signature 篩選，退出 0，8 過、8 未選取，無跳過，Starlette TestClient 對 httpx 的棄用提示一次。
- G 另以 `PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: node --input-type=module` 執行一次性記憶體串接探針，退出 0。Node 以標準輸入輸出接 Python `TestClient(create_app(runtime))`，用 `synthetic_seed.publish_research` 的 Seeder.call 送簽點交給正式 FetchM07Api。捨棄真實路由回傳的合成 202、重載換鍵被擋，查原筆為 waiting，讓原 Seeder 送合成回呼後再重載查得同 ID verified。前端 7 GET、1 POST，FakeSignatureProvider 工作階段、M07 repository 的 signature_requests 和 signatures 各 1 筆。未連外。可重跑的拆分案例見 D、F。
- typecheck、admin build、diff --check、公開儲存庫檢查均退出 0。Vite 建置 210 模組，主 JS 828.85 kB，超過既有 500 kB 提示門檻。本機未跑 PostgreSQL、真實瀏覽器、整套 hosted CI、真實外部或正式簽署驗收。
