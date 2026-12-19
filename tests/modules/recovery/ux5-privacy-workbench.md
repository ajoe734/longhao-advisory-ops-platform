# UX5-OPS-DEV-6｜S21.3 個資請求與原操作查證

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 UC-21-E、W01、W02、W04。保留母卡的全部交付、`operational_acceptance_sha` 及 `ux_v5_acceptance_report`。本卡未修改母卡或其候選。這是首次交審，無前輪獨審退修。

## 入口、版本及異動

- 工作分支 `codex/ux5-ops-dev-6`。開工時 `git fetch origin` 後的 `origin/dev` 與本地 base 同為 `25935ac0972df5abb41a4a05fb4514b514a3db3f`，含 DEV-4、DEV-5。未發現其他 DEV-6 分支、PR 或同案寫入者。舊 UX4-OPS 已結案。
- 程式及專項測試 head `541ebe0b25938077e30e8f049f2519573e09c150`。其後只加本驗收文件。完整交審 SHA 見同分支 PR 說明與 Supervisor handoff 的 `CANDIDATE_SHA`。候選須與遠端分支及 PR head 逐一核對，獨審、CI checkout 與合併結果由同一代生命週期收錄。
- 正式管理端由 `#/operations/jobs` → `App` → `screens/operations.tsx::OperationsScreen` → [RecoveryWorkbench.tsx](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx) 的 `Inbox` 進入「個資請求」。返回重新載入原佇列，保留篩選、頁游標及入口焦點。沿用既有 `fetcher`、`roles`，未改呼叫端介面或三類 `RecoveryLink`。原 `Kind`、簽章、交付、退款的清單與 actions 契約不變。共用側欄的 operations 仍限原有 platform_admin，這本身不授予個資權限。DOM 從正式 hash 路由進入。
- [PrivacyRequestsWorkbench.tsx](../../../apps/admin/src/features/recovery/PrivacyRequestsWorkbench.tsx) 掛載 S21.3 單案模式，沿用共用 `StatePanel`、`confirmImpact`、台北時間、焦點、工作區與既有 recovery 樣式。依據 [tokens](../../../design/tokens.json)、[元件契約](../../../design/component-contracts.md)、[UI-34](../../../docs/10-ui-ux.md) 及工作包的 S21.3 欄位。未新增色票、路由或共用元件。
- [privacyApi.ts](../../../apps/admin/src/features/recovery/privacyApi.ts) 對映 [DEV-5 提案](../../../database/proposals/ux-v5/ops/privacy-http-contract.md) 的 `GET /api/v1/operations/privacy-requests/{request_id}` 及 `POST …/{request_id}/actions`。核對原件 UUID、強 ETag、正整數版號、命令與回執版本、回放標頭、方案及外部證據。只讀取來源投影，無前端驗身、編造核決、填寫回執或執行銷毀的入口。
- [ux5-privacy-workbench.test.mjs](ux5-privacy-workbench.test.mjs) 與本文件為其餘兩檔。沒有共享 App、正式 API、權限、事件、憑證、資料庫或外部專案變更。無 migration 或回滾步驟。

## 正式入口與隔離驗證的區別

| 實跑路徑 | 觀察與範圍 |
| --- | --- |
| 共享 App，專項 #2 | 建置後的管理端經行程內 `longhao_platform.http.create_app` 查原案。共享 App 尚未掛載個資 router，GET 404，顯示路由未接線，零 POST。只通過受阻驗證。 |
| 隔離 DEV-5 加正式事件目錄，#3 | `receive` 回 500 `EVENT_CONTRACT_NOT_REGISTERED`，顯示事件缺約。原案版本、稽核及 outbox 皆 0，未自動重送。 |
| 隔離 DEV-5 加提案事件，#4 | 以來源 UUID 明確受理，`If-Match: "0"`，取消零請求。DEV-5 的 `view` 沒有 `allowed_actions`，顯示缺項與唯讀提示，不能繼續提交個案動作。 |
| 隔離 DEV-5 加提案事件及合成能力，#5–10、#12–22 | 測試在 GET 的成功回應上明示每案可用的 `allowed_actions`，亦測空權限及矛盾投影。這是待 steward 提供的能力資料。實際送出的 POST、核心授權、CAS、指紋、異人核決、回執與交易均走既有實作。未對正式網站或供應商發送任何內容。 |

專項實際掛載 admin 建置產物，jsdom 提供 DOM。替身只涵蓋健康狀態、合成登入選單、三類舊清單、個案能力與指定的掉包／延遲／錯誤回應。Python 子行程使用 [DEV-5 Http](test_ux5_privacy_http.py)、[DEV-4 Scenario](test_ux5_privacy_requests.py) 及 FastAPI TestClient。無監聽埠。原件、權限範圍及外部回執來自隔離的合成 ports。資料規則、命令、狀態及交易仍由 [PrivacyRequests](../../../apps/api/src/modules/recovery/privacy.py) 和 InMemoryAtomicStore 負責。

`roles` 取自既有登入身分。新案尚無個案投影，僅 cms_operator 可明示提交 v0 受理，查無案件不會自動建立。其後的操作須同時符合原生角色、原案投影與伺服器明示能力。cms_operator 負責重查補正、提交處置、安全回覆及查原操作。compliance_reviewer 送評估，compliance_supervisor 核決，只帶當次 `target.revision` 及 `digest`。同人分離由核心檢查。客服只限原有 `case_view`，本頁不取用客服或受限調查內容。沒有新增登入角色或傳入內部 capability。

## 逐項驗證

以下編號對應專項 TAP 順序。舊版為本次開發的可重現 checkpoint，修正版均在上列程式 head 重新跑過。

| 驗收或觸發 | 原始碼依據及修改位置 | 實際結果 |
| --- | --- | --- |
| 正式工作台進出，#1、#11 | `RecoveryWorkbench → Inbox`、`PrivacyRequestsWorkbench` | 基線 #1 缺入口而失敗。修正後保留三項選單、原篩選與焦點，進出期間無個資預讀。客服身分只見拒權，零請求。 |
| 受理、補正、權限缺漏，#2–5 | `getPrivacy`、`sendPrivacy`、`RequestDetail`、核心 `_missing` | 未接線、事件缺約及未提供能力分列如上。缺本人與範圍時待補正，從來源重讀後同案續行、原受理時間不變。 |
| 評估、核決與回執不符，#5 | `submit` → `_approve`、`_observe` | 同人兼兩角色仍回 403，清掉證據與輸入，版本停在 v3。換人核准 v4。資料操作 v5 的異筆回執未寫觀察，查回相符原筆後才進 v6 待回覆。 |
| 來源漂移及 CAS，#6–7 | `load`、`StatePanel changed` → `_current_plan`、store | 來源已變但同版仍鎖定。重評或他人先更新時比較原方案及新版摘要，確認新版不自動送出。再次核決採新摘要、新 If-Match 與新鍵。 |
| HTTP 未知，#8–9、#17–18、#20 | `command`、`outstandingFor`、`submit`、`sendPrivacy` | 同輪雙擊只一筆。處置與回覆掉包、返回清單再開，先查 GET。無新版、錯 ETag、錯原件、空能力無回放。原鍵查證沿用原路徑、身分、版號與逐字本文，重播無額外操作、查詢、稽核或事件。非重播及不符回執維持未知，舊 v6 不能覆蓋 v7。 |
| 外部結果未知、退回，#10、#19–22 | `validOperation`、`validView`、`receiptStatuses` → `_lookup` | 一筆回覆，三次 lookup 均帶相同原操作 ID。未知、寄出與送達分開。矛盾回應受阻。退回經修正重核後共 1 次資料處置、2 筆不同回覆。 |
| 撤權與遲到，#12–16 | `App.authorizedFetch` 依身分建立，`Inbox` 依 session 重掛，`deny`、AbortController | GET、POST 遲到不進新身分，也不再補讀。讀取、送出、原鍵查證被拒均移除識別碼、證據與待查鍵，返回重開亦無重播。 |
| 同候選獨審與必要 CI | PR head、Antigravity2、Supervisor GitHub bus | 交審時待核對同 SHA 的獨立結果、CI checkout 及 merge SHA。本機結果不代替這些門檻。 |

未知命令只在同一登入 fetcher 的記憶體中按原案保存，沒有寫入 Web Storage。切模式或站內路由落下的請求保留為待查。先手動 GET 同原件，版本須嚴格增加，且有查核或原動作能力才提供明示原鍵查證。store 先檢查原鍵指紋再 CAS，舊版不可能再次執行新的處置。只接受相符的 `Idempotency-Replayed: true`，再讀目前原案。供應商結果未知則針對既有 `operation_id` 明示 lookup，兩種查核分開。

## 重現及實跑紀錄

以 Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0 執行。為保留派工工作樹原有的 node_modules 連結，Node 以 git archive 副本安裝並建置。初次安裝在 base，後續以同一相依及覆蓋相應程式、測試或提交的副本建置。從乾淨提交重現可執行下列命令。

```sh
set -euo pipefail
export LONGHAO_DECISION_SQLITE_PATH=:memory:
out=$(mktemp -d)
git archive HEAD | tar -x -C "$out"
(
  cd "$out"
  npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund
  npm run build --prefix apps/admin
  node --test tests/modules/recovery/ux5-privacy-workbench.test.mjs
  env -u LONGHAO_EDGE_EVIDENCE node --test apps/admin/tests/recovery-return-focus.mjs \
    apps/admin/tests/recovery-time.mjs tests/modules/recovery/ux5-command-recovery.test.mjs
)
PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check 25935ac0972df5abb41a4a05fb4514b514a3db3f HEAD
```

| 版本及檢查 | 通過 | 失敗 | 略過 | 退出碼及證據 |
| --- | ---: | ---: | ---: | --- |
| 基線建置 + `a2d5a2c7af345eb4358d7309323ccffbc113062a` 測試 | 0 | 1 | 0 | 1，missing privacy mode at OperationsScreen。`fc8a72656635007f9b3d8617a01cb1daf81d1827` 修正後 1/1，退出 0。 |
| `8d1e1c7504328ed486daeeeb14bedb9e232e6d97` 專項加 `--test-name-pattern='claimed delivery\|impossible reply'` | 0 | 2 | 0 | 1，處置仍未知卻顯示送達、舊 reply 回執冒稱送達解除待查。`98fb5e14579839ae1f146ff6c0d452da65bd4330` 修正後 2/2，退出 0。 |
| `7d3ae0e9531ff0bc91813aaf6eb4056e7d8e961a` 加 `--test-name-pattern='stale reply_ready'` | 0 | 1 | 0 | 1，摘要與未解交付矛盾時仍可回覆。程式 head 加 `--test-name-pattern='stale reply_ready\|returned reply\|claimed delivery\|impossible reply'` 4/4，退出 0。 |
| 程式 head admin build | — | — | — | 0，217 modules。Vite 提示既有大於 500 kB 的 JS chunk。 |
| 程式 head 專項 DOM | 22 | 0 | 0 | 0，25.83 秒。包含上述修正版窄測，不重複計數。 |
| 程式 head 既有 recovery Node | 44 | 0 | 1 | 0，21.21 秒。略過 Windows Edge 1440px 雙頁 52 筆畫面，缺 Windows Edge 與 LONGHAO_EDGE_EVIDENCE。 |
| Python recovery 及 QA，於 `98fb5e14579839ae1f146ff6c0d452da65bd4330` 啟動 | 141 | 0 | 0 | 0，170.82 秒。至程式 head 的差異只在 TS、TSX 及 Node 測試。TestClient 提示 httpx 棄用。 |
| 程式 head 契約、公有庫及空白檢查 | — | — | — | 均 0。14 模組、240 operations、407 schemas、64 events。公有庫檢查只涵蓋腳本列項。 |

## 母卡接回限制

- DEV-5 尚缺正式路徑掛載、OpenAPI、RBAC、逐案操作能力、事件 schema 與消費者。單案模式無伺服器待辦清單、期限、原文或權威來源名稱，未以示例填補。接線須一併核對 middleware 不推進無關 worker。
- OPS-02 未核定，刪除僅能試算。正式持久化與 RLS、跨分頁／重新登入／重啟查回、對客服原案的安全投影、實際來源、副本核對與安全交付，均待原線接回。
- 本機無服務、Compose、PG、瀏覽器或 Windows 實拍。未執行真人、實際供應商、外部驗收或全平台驗收。母卡其他事故、資安、供應商及備援範圍維持原承諾。
