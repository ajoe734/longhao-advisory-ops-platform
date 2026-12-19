# UX5-OPS-DEV-14｜S21.3 資安事件分軸檢視與原案恢復

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) W04、UC-21-D 及 [S21.3 資安事件分頁](../../../docs/ux-v5/text/S21_3.txt)。原鍵查證與版本比較對應 W01、UC-21-C。Codex 首次交審，無前輪退修。Antigravity2 依本卡 handoff 的同一候選獨審。保留母卡候選、交付及外部驗收。

## 基線與呼叫端

- 在指定隔離工作樹 `codex/ux5-ops-dev-14` 開工。`git fetch origin` 後 HEAD 與 origin/dev 同為 `848e0e3baa067b5a76df39090d689dec351228a2`。開工時無同名遠端分支、PR 或候選。查過進行中任務、各 worktree 的 RecoveryWorkbench 修改及 open PR。舊 PR #65 為 UX4-OPS，該任務已 done，未發現在途寫入。原有 apps/admin/node_modules 連結未納入提交。
- DEV 至 DEV-13 合併物件 `884c89bb 0bd333a7 6915181a 11ea5b36 25935ac0 84561a0d 3dbc951e 1259772d 98a64a76 215caafc 50723f8b 6a6f7166 274ce278` 逐筆執行 `git merge-base --is-ancestor` 對基線均退出 0。後續 origin/dev 到 `51e21caa` 的差異僅會員及客服，沒有重疊。未改其他工作樹、原案核心、共用 App、樣式、事件、權限矩陣或 migration。
- 從 `#/operations/jobs` 經 [OperationsScreen](../../../apps/admin/src/screens/operations.tsx) 到 [RecoveryWorkbench.Inbox](../../../apps/admin/src/features/recovery/RecoveryWorkbench.tsx)。既有工作頁按鈕群組、模式切換及返回焦點共用同一份模式表。沿用 [tokens](../../../design/tokens.json)、[元件契約](../../../design/component-contracts.md)、[UI-34](../../../docs/10-ui-ux.md)、工作台版面及 [StatePanel、confirmImpact](../../../apps/admin/src/shell/states.tsx)。
- [SecurityIncidentWorkbench](../../../apps/admin/src/features/recovery/SecurityIncidentWorkbench.tsx) 使用 [App](../../../apps/admin/src/App.tsx) 按身分重建的 authorizedFetch 與既有 sessionFor 邊界。只在同一 fetcher 的記憶體按案號保存未核對操作，不把調查內容、核定通知或憑證寫入瀏覽器儲存。切案及離開會中止讀取並忽略晚回。
- [security-incident-api.ts](../../../apps/admin/src/features/recovery/security-incident-api.ts) 沿用 [DEV-9](../../../database/proposals/ux-v5/ops/security-incident-contract.md) 和 [DEV-10](../../../database/proposals/ux-v5/ops/security-incident-http-contract.md) 的原案 UUID、強 ETag、安全整數版號與原命令格式。一般 GET 只取分軸投影。受限 GET investigation、GET notices/{operation_id} 必須分別主動查閱。核定通知只顯示本次操作的內容雜湊。命令只記錄證明或查原回執，無發送、停帳、解除限制或結案能力。
- **現有 DEV-10 一般 GET 僅有九欄**，畫面可查閱，預設無受限操作。僅在明示逐案 `allowed_actions` 時開放相關控制，不能以其他業務角色替代。正式授權投影由母卡接回。測試 #2 使用原回應，不補權限。需操作的測試僅在成功的一般 GET 附加 DEV-9 合成來源按人、案、用途授權的清單。未知或無效授權不放行。
- [專項](ux5-security-incident-workbench.test.mjs) 在 jsdom 載入建置後的 App。健康檢查、登入選單、異常佇列、指定掉包與異常回應為合成資料。Python 子程序透過 stdin 及 stdout 呼叫 [Http、Case 和 TestClient](test_ux5_security_incident_http.py)，把畫面實際路徑、本文、版本與鍵送進 [DEV-10 路由](../../../apps/api/src/modules/recovery/security_incident_http.py)。[SecurityIncidents](../../../apps/api/src/modules/recovery/security_incident.py) 重驗已認證 Principal、原件歸屬、逐案授權、有效核定及證明，使用 CommandBus、InMemoryAtomicStore 及提案事件目錄。每次查驗外部操作計數為零。

## 驗收與修復證據

| 觸發情境或驗收 | 修改位置及既有契約 | 原版重現與修正版結果 | 命令與限制 |
|---|---|---|---|
| 新入口及返回位置 | Inbox.open、back、openers | 基線建置配 8fd9c91c 的 #1 缺資安事件按鈕。6e1885e8 同測通過，保留 delivery 篩選、案號欄焦點、返回按鈕鍵盤啟動與原入口焦點，零預取 | A、B。1440×900 jsdom，無實機排版證據 |
| N01 步驟 1、E01 範圍待查 | axes、InvestigationDetail、getIncident、investigate | #2–4、19。已知系統、人群與待查維度並存，明列來源、分級、時間、政策及待判期限。拒絕弱 ETag、錯案、歷程租戶不符、狀態矛盾 | B。調查資料不進普通查詢 |
| N01 步驟 2–3，證明與異人核定 | available、command、sendIncident、DEV-9 _ready | #6–7。取消零寫入，重按一次提交。缺圍堵或保全證明拒絕，補證後分開記錄。兼權製單人仍被拒，異人核對同一材料摘要後才記錄既有核定 | B、D。伺服器保有核定判斷 |
| N01 步驟 4、E02 修復與通知 | getNotice、readRestricted、send、通知操作 UUID | #5、8–9、30。禁止無效操作識別碼、錯案通知與多餘欄位。核定摘要不會查送達。修復失敗退回，再驗通過仍呈通知未知。已寄送、送達和多對象部分完成分列。材料換版使同版核定失效，重評後重查證明 | B、D。沒有任何發送行為 |
| 歷程兩種 failed 誤用同一文字 | outcomeLabel、validHistory、InvestigationDetail | #28。76bd6d29 的 v5 修復失敗誤標成通知失敗。29e11286 按動作校驗並翻譯，修復失敗與 v6 通知失敗分開呈現 | B 的 timeline 窄測。最初定位誤選標題，修正 selector 後才記錄產品反例 |
| 失聯、重播與比較 | requestsFor、load、send、StatePanel.changed 及 [store.execute](../../../apps/api/src/longhao_platform/store.py) | #10–14、18。先 GET，原版未前進不重播。推進後僅允許有權者主動用同案、原鍵、原版和原文查回。六種異常回執保持未知，正確重播不增加查證與事件。首次或重播遇 412 重讀比較，未讀到差異不解鎖。同版材料漂移須另取受限摘要。確認差異不送命令，重新選擇才產生新鍵 | B。無獨立 GET 命令收據端點，版本未前進且失聯時保留待查 |
| 切案、切身分、撤權及恢復 | clear、fail、AbortController、sessionFor | #15–27、31。一般、調查、核定通知及命令分別暫扣，換案或換租戶後放回，舊資料及命令不進新畫面。拒權清除內容，失效登入清除未核對鍵，重新授權後須重查 | B。跨工作階段恢復留 W02 |
| 受限查詢暫時故障 | fail、StatePanel.failed.previous | #29。246f8650 的第二次調查 GET 503 時連一般摘要也消失。d295a7cb 只保留標有舊資料與查詢時點的不可操作摘要，清除調查內容。重查 GET 後仍須另開調查 | B 的 temporary restricted 窄測 |
| 同候選回歸、獨審及 CI | 既有原筆、個資、供應商工作頁，PR head 與 handoff | C 覆蓋既有按鈕、焦點、查詢和恢復。完整候選 SHA 見 PR 本文及本卡 CANDIDATE_SHA。Antigravity2 獨審、必要 CI 及 merge 依各自紀錄判定 | 本文件未宣告獨審、CI、合併或正式驗收通過 |

## 可重跑檢查

Node 22.23.5、jsdom 26.1.0、Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0。程式及測試提交 `d295a7cb7353eacf950d35d7caf4fcf036391e05`，之後僅新增本文。舊版均可在獨立 checkout 以相同命令重跑。

```bash
export TZ=America/New_York PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
T=tests/modules/recovery/ux5-security-incident-workbench.test.mjs
git diff --exit-code d295a7cb HEAD -- apps/admin/src/features/recovery "$T"
# A
npm --prefix apps/admin run build
# B
node --test "$T"
node --test --test-name-pattern=timeline "$T"
node --test --test-name-pattern='temporary restricted|incorrect notice|expired identity' "$T"
# C
env -u LONGHAO_EDGE_EVIDENCE node --test --test-concurrency=2 \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/recovery-time.mjs \
  tests/modules/recovery/ux5-command-recovery.test.mjs tests/modules/recovery/ux5-privacy-workbench.test.mjs \
  tests/modules/recovery/ux5-vendor-{workbench,capabilities}.test.mjs
# D
PYTHONPATH=.:apps/api/src python3 -B -m pytest -q -p no:cacheprovider \
  tests/modules/recovery/test_ux5_security_incident{,_http}.py --tb=short
git diff --check 848e0e3b HEAD
python3 scripts/validate_contracts.py
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
```

| 版本與範圍 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| 8fd9c91c 基線產品 B 入口 | 0 | 1 | 0 | 1 |
| 6e1885e8 同一入口 | 1 | 0 | 0 | 0 |
| 76bd6d29 B timeline | 0 | 1 | 0 | 1 |
| 29e11286 同一 timeline | 1 | 0 | 0 | 0 |
| 246f8650 B 暫時失敗、通知錯誤、登入失效 | 2 | 1 | 0 | 1 |
| d295a7cb 同三項 | 3 | 0 | 0 | 0 |
| d295a7cb A、B 完整專項 | 31 | 0 | 0 | 0 |
| d295a7cb C 既有前端回歸 | 95 | 0 | 1 | 0 |
| 9608cfa7、d295a7cb 各跑 D 既有核心與 HTTP | 189 | 0 | 0 | 0 |

d295a7cb 與本文一起執行契約、文件及公開庫定向檢查，均退出 0。契約涵蓋 240 個操作、407 份 schema、64 項事件、447 個正例及 475 個反例。文件覆蓋 14 模組、224 項驗收及 182 筆追蹤。公開庫定向檢查涵蓋 1,679 個檔案。

窄測不重複計數。Vite 有既有大於 500 kB 的 bundle 警告，Starlette TestClient 有 httpx 棄用警告。C 的略過項是 52 筆回執的 Windows Edge 1440 排版，需要 Windows Edge 及 LONGHAO_EDGE_EVIDENCE。

## 母卡保留

未啟動產品、預覽或瀏覽器伺服器、Compose、真實圍堵及通知。未修改外部專案。共享 App 路由掛載、正式逐案能力、信任來源、政策與期限、事件登錄、持久化交易、RLS、跨階段查證、Windows 實機與營運驗收仍歸 UX5-OPS。本卡只有隔離 UI 與 TestClient 證據。
