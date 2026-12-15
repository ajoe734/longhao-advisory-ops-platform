# UX5-COMPLIANCE-DEV 法遵命令查原與版本隔離

本卡接回 **UX5-COMPLIANCE** 的 UC-18-A、B、C。入口為 `#/compliance` 的素材與制度頁，沿用 `screens/compliance.tsx` 掛載的 `Materials`、`Policies` 和共用 `shell/states.tsx`。本輪只處理 S18.1–S18.3 已掛載表單的命令邊界。母卡的流程差異表、實測、公司核定及外部驗收仍保留。

## 版本與重現

- 分支 `codex/ux5-compliance-dev`，實際分支點 `origin/dev` 為 `c4bad8932faa6cf531d0c5a56049847be085f443`。
- 紅燈重現提交 `207911fc78dd6e59dd2ce013e727c8f4ef1b6b6b` 僅加入入口測試，產品碼與分支點相同。可在該 SHA 的獨立工作樹執行下列安裝、建置及 Node 專項。當時分兩次跑，先跑四例，加入重載案例後用 `node --test --test-name-pattern='reload after' tests/modules/compliance/ux5-command-recovery.test.mjs` 跑兩例。兩次均退出 1。首次修正版 `c8d3ab38e274444f1a4ebec4e9e9545952df3812` 六例全過。後續將重載併入各入口的查原案例。
- 產品碼與測試提交 `e73380a697d203b0bb50543e821b61f82db53829`。後續證據提交的完整候選 SHA 見本分支 PR 及同一代 handoff 的 `CANDIDATE_SHA`。審查與 CI 均以該 head 為準。
- 本輪由作者依派工與本機重現定位，無先前 reviewer 退修。指定 Claude2 獨立審查，正式 CI 與合併由候選流程記錄。

## 逐項驗證

路徑以 `apps/admin/src/features/compliance/` 為起點。表中 Node 指同目錄證據檔 [建置後畫面測試](ux5-command-recovery.test.mjs)，HTTP 指 [平台路由測試](test_ux5_command_recovery.py)。

| 驗收情境 | 依據與修改位置 | 原行為與本輪實測 | 邊界 |
|---|---|---|---|
| 素材、制度 POST 已受理但遺失回應，改值或換版 | `forms.tsx` 的 `ActionForm`、`useCommands` 和 `api.ts` 的 `ComplianceError` | 原兩入口各發出 2 個 POST。Node 的 lost after commit 兩例改值後各只有 1 個業務 POST 和 1 個附件，換頁回來仍可查原。422 及附件失敗另測，皆無假待查。 | 以 HTTP 替身控制回應遺失、延遲、空錯誤本文及版本可見時機。 |
| 保留原身分、資源、版本、本文、證據與原鍵 | `App.tsx` 依身分建立 `authorizedFetch`。`slotFor` 以該實例及主資源隔離，`ActionForm` 保存原路徑、鍵、If-Match、實際 JSON、送出時間與核對函式。 | 原表單依欄位換鍵、卸載就遺失。Node 核對實際授權、URL、標頭、正文。連點、同內容切素材、切分頁及附件上傳中換人都不挪用或重送。 | 限同一 App 登入工作階段記憶體，不將憑證或命令放進瀏覽器儲存。登出、切換帳號或整頁重開後無跨工作階段回執查詢。 |
| 查原失敗、舊版或他人更新 | `Materials.tsx` 的 `Draft`、`MaterialDetail` 和 `Policies.tsx` 的 `DocumentLine` 為每種命令提供核對條件。 | 原兩入口在 503、舊版、新版三次重載均丟失待查。Node 的重讀、錯證據、錯金額、錯提案人、錯訓練附件及缺送件回執均保留原鍵。對得上才提示查到相符紀錄。 | GET 無獨立冪等回執端點。缺乏對應紀錄時只提供查詢，不以版本上升推定成功。 |
| 412 比較與套回，撤權、換人 | `useCommands` 重新授權讀取。`Conflict` 掛載 `StatePanel` 比較版次、狀態及摘要，檢查同一目標和當次 `allowed_actions`。 | 原兩入口皆無比較。Node 確認舊 GET 和失敗不解鎖，新版先比較再選擇套回或捨棄。可套回的理由保留，決定及附件清空。下次送出才建新鍵、證據及版本。換版次或失去動作權不提供套回。 | 401、403、404 隱藏內容。換人後遲到的結果無法寫入新身分。 |
| 明細拒絕與清單回應競爭 | `Materials` 讓拒絕狀態優先於清單並停止舊讀取。 | `b9e1e131c8e84ea6701c112d93ab3bc59e91129d` 的素材 conflict read 測得 403 提示被清單覆蓋。修正版 `f921c52e54420b7a936c549e242dd5b941065628` 的 12 例全過，後續 15 例保留回歸。 | 另一個使用案例最初缺少 fixture 的 `policy_versions`，補齊後重跑，未列為產品缺陷。 |
| 同鍵回放與整體回歸 | `apps/api/src/modules/compliance/{http,service}.py`、`longhao_platform/{bus,store}.py` 原有命令交易及授權。 | HTTP 兩例驗證核准、使用、撤回、制度提案與覆核各增加一次稽核及 outbox，重播回原結果且不增加紀錄。改版本或本文 409，另鍵舊版 412，稽核角色 403，跨租戶讀取 404。撤回後重播歷史核准不改現狀。 | 合成 FastAPI TestClient 與原有記憶體 store。未變更 API、事件、資料表或 migration，無新增 PG 驗證主張。 |

## 查原依據與接回位置

- 素材以原 ID、租戶及建立者核對。新增未取得 ID 時由清單選取原件再查，核對首版內容、用途、受眾、通路、服務、來源與原附件 ID 及 SHA-256。補正版核對原版之後的指定版次。送審須同一版次、相同摘要及原先缺少的送審時間。
- 素材決定、撤回比對原版次新增的決定、理由與原證據。使用回執比對原有效版、摘要、通路、受眾、用途、來源、使用位置、成本、機會、轉換及原證據。素材入口僅傳入身分綁定的 fetcher 和新增權限，沒有傳入登入者的 actor ID。畫面只陳述紀錄相符，實際決定人依伺服器回傳，不能由 GET 推斷冪等鍵或操作人。
- 制度以整張看板的版本控制命令，另以服務、文件定位版次。提案檢查提案人、四項本文及文件、訓練、選填送件證據。覆核檢查版次、摘要、決定人、結果、理由及證據。合成核准不變更公司核定狀態。
- 母卡仍須完成 UC-18 全流程與例外、1440×900 繁中瀏覽器驗收、真實權限及外部證據檢查、合併後同 SHA 驗收。VM 未啟動開發、預覽、瀏覽器伺服器或 Compose。未外發素材或核發正式政策，申報、期限與核決制度仍待核定。

## 本機命令與結果

工作樹根目錄執行，Node 22.23.5、Python 3.12.3。安裝使用既有固定依賴，未改 lockfile。

| 指令 | 結果 |
|---|---|
| `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --package-lock=false --prefer-offline` | 退出 0，安裝 67 個套件 |
| `npm run build --prefix apps/admin` | 退出 0，TypeScript 與 Vite 建置完成，主 JS 超過 500 kB 警告 |
| `node --test tests/modules/compliance/ux5-command-recovery.test.mjs` | 退出 0，15 通過，0 跳過 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/compliance/` | 退出 0，2 通過，0 跳過 |
| `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_compliance.py` | 退出 0，13 通過，0 跳過 |
| `node --test apps/admin/tests/foundation.test.mjs` | 退出 0，95 通過，0 跳過 |

兩組 pytest 均有既存的 Starlette TestClient 與 httpx 棄用警告。Node 載入 `apps/admin/dist/index.html` 所指的正式 App，在 jsdom 以原表單提交。版面、實際瀏覽器及外部服務結果另驗。
