# UX5-UAT-DEV-12 · S20.1 封存後立即重讀

**離線可重現探測錯配。** 舊探測在「重新載入」準備點擊時收到自動 GET 的回應標頭，便選了那次讀取。即使兩次本文完全相同，舊請求也不能證明手動重讀成功。下列排程未重現產品狀態缺陷。歷史 Chrome 失敗的根因仍未知。

## 來源和接回位置

- 原卡 `UX5-UAT`，依 [UC-20-A](../../../docs/ux-v5/text/UC_20.txt) 和 [S20.1](../../../docs/ux-v5/text/S20_1.txt) 的鎖樣要求。接回 [run.py](run.py) → [receipt.py 的 PROBES 和 audit_plan](receipt.py) → [audit.mjs 的 audit、exchange、verifyReload](audit.mjs)。未改原卡、產品、收據格式或 CI。
- [MATCH #285](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/285) 的 head 為 `1637cf26679daf21222324388023135a4492fed6`。已核對 [第一輪 job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068/job/155838699924) 與 [第二輪 job](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50505724068/job/155846835502) 的 S20.1 步驟均失敗。依該 PR 的收據核對紀錄，兩輪 1440 寬度皆在 lock 後 `reload / interaction / HTTP 200`，首輪另有 1600。當時未保存請求身分和本文時序，不能由 200 推論哪個 GET 完成。
- 本卡合併後，由 `UX5-MATCH-DEV-8` 在原分支 `codex/ux5-match-dev-8` 正常同步已整合的 dev，再以新 head 重驗 [ux5-uat 的 S20.1 Chrome 步驟](../../../.github/workflows/ci.yml) 和必要檢查。未更新 #285，也不沿用其他 SHA 的簽核。

## 正式路徑與邊界

[AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) 依身分綁定的 fetcher 建立 [AuditApi](../../../apps/admin/src/features/audit/api.ts)。[AuditWorkbench](../../../apps/admin/src/features/audit/Workbench.tsx) 的 `savedPlan` 先顯示封存回執，推進 tick 和 detailTick。兩個 effect 自動讀工作區與計畫。`refresh` 透過 `changePage` 和 `select` 清空舊內容並重讀。前一個 effect 清理時 abort，成功與失敗回呼都查 signal。[PlanDetail](../../../apps/admin/src/features/audit/Plan.tsx) 依 allowed_actions 顯示選樣與封存按鈕。

[HTTP actor](../../../apps/api/src/modules/audit/http.py) 和 [AuditService](../../../apps/api/src/modules/audit/service.py) 的 `_record`、`_plan_visibility`、`_seal`、`_view` 決定租戶、指派、主辦權限及回傳內容。[OpenAPI](../../../api/openapi.yaml) 的 `seal_audit_evidence_pack` 與 `get_audit_plan` 均回傳 AuditPlanDetail。封存後抽樣鎖由收據另驗。API、事件、授權、資料表與 migration 無變更，無新增正式設定。

[離線測試](audit-reload-races.test.mjs) 用 Vite、React 和 jsdom 實掛正式元件，操作計畫、封存表單與重載按鈕。只有 fetch 傳輸與瀏覽器事件使用合成替身。每案核對全部請求，唯一命令為帶 `If-Match: "5"`、uc20 冪等鍵和說明的封存 POST。未連線外部供應商。既有 [讀取恢復測試](../../modules/audit/ux5-read-recovery.test.mjs) 涵蓋取消與切換，未配對封存後探測的請求身分。接手時未見同路徑的其他開啟 PR。

## 逐項重現

`node --test` 的逐案輸出分開標記 start、headers、body、abort、cancelled、failed、probe、parsed 和 UI 狀態。POST3 為封存，plan5 為自動 GET，plan7 為手動 GET。三者的序號代表請求次序。POST3 只有標頭時仍顯示 v5，本文完成後顯示 v6。手動重讀期間不得顯示先前計畫。

| 觸發條件 | 修前結果 | 修正位置和實測結果 |
| --- | --- | --- |
| A1 正常，自動本文先完成 | plan7 成功 | `observe` 仍取 plan7。重讀後顯示 v6、摘要、三筆樣本，無選樣或再封存 |
| A2 舊標頭先到，點擊取消，舊本文取消後新本文成功 | UI 已重讀 v6，探測讀 plan5 而拋出取消錯誤 | `exchange` 只接受本次 request 物件的 response。忽略 plan5.cancelled，plan7.parsed 成功 |
| A3 舊標頭先到，取消後緩衝本文晚於新本文完成 | UI 已重讀 v6，舊本文也相同，請求身分斷言失敗 | plan7.body → UI.reloaded.v6 → plan5.body。只讀 plan7，仍核對完整封存原件 |
| A4 新 GET 已啟動才收到舊標頭與 v5 | 新增回歸 | 新計畫仍在載入，舊結果無法覆蓋畫面或取代 plan7 |
| A5 新 GET 的 200 本文失敗，舊 v6 成功 | 新增回歸 | 探測拒絕，畫面保留錯誤與「重新載入計畫」。未採用舊成功，也無新命令 |
| A6–7 標頭已到但本文未完成，或封存後的自動讀取尚未啟動 | 新增回歸 | 探測必須取得 JSON。封存另觀察同計畫自動 GET 啟動，無須等它回應。忽略其他方法、路徑和封存回應前的讀取 |
| A8–12 請求失敗、關頁、崩潰、點擊失敗、逾時 | 新增回歸 | 全部拒絕。`finally` 清除計時器與本次監聽器，保留原監聽器。原 15 秒上限以模擬時鐘驗證，無重試 |
| A13 原件變動、封包樣本錯序、非 v6、恢復抽樣 | 新增回歸 | `verifyReload` 逐一拒絕。正式探測保留每筆原始證據 ID、摘要、時間和唯讀面板核對。封存送出後再發命令會被攔截並判失敗 |

## 版本與可重跑命令

分支 `codex/ux5-uat-dev-12` 的共同基準為 `5bc6052808ab6ee6e9b8cd279c5efcc885616d31`，包含 `3c8380334ed236ac75047c9504110754021e7d6f`。核對時 origin/dev 前進至 `53975891cbad6039d579afa69cd00793fef7dad7`，差異只涉及歸屬模組，保留已發布歷史。

從工作樹根目錄執行，Node 22.23.5、React 和 React DOM 19.3.1、Vite 8.3.8、jsdom 26.1.0、Python 3.12.3、pytest 9.2.0。

| 代號 | 命令 |
| --- | --- |
| A | `node --test tests/e2e/ux5_uat/audit-reload-races.test.mjs` |
| B | `node --test --test-concurrency=2 tests/modules/audit/ux5-*.test.mjs` |
| C | `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat/test_audit.py tests/e2e/ux5_uat/test_ci_integration.py --tb=short` |
| D | `node --check tests/e2e/ux5_uat/audit.mjs && node --check tests/e2e/ux5_uat/audit-reload-races.test.mjs && git diff --check 5bc6052808ab6ee6e9b8cd279c5efcc885616d31 HEAD` |

| 版本 | 實跑與退出碼 |
| --- | --- |
| 修前 `5d375640bb8f90f37854fb90309e737712e02d7d` | A 原三例 1 過、2 敗、0 略過，退出 1。失敗為 A2、A3 |
| 配對修正 `22fd9f284f60142917a57cf94b68f53981f2bf66` | A 相同三例 3 過、0 敗、0 略過，退出 0 |
| 失敗與清理 `0893c82cf352a01b5833be8154bbcb4a1e8809db` | A 12 過，B 189 過，C 72 過，各 0 敗、0 略過、退出 0 |
| 程式與測試 head `6c985deb827305928616dbcad41718fa2329d241` | 增加 A7。A 13 過、0 敗、0 略過、0 取消，退出 0。D 退出 0 |

Node 模擬時鐘有實驗性 API 警告，C 有 Starlette TestClient 的 httpx 棄用警告。C 使用行程內合成 HTTP、記憶體資料與離線收據，不能作為瀏覽器證據。

最終僅補本表，完整候選 SHA 和複跑結果見本卡 PR 與 `CANDIDATE_SHA`。同版 Codex2 獨審、必要 CI 與合併由原流程記錄。CI 的 DOM 清單未自動收集 A，須另跑 A。正式 Chrome 以候選的 `ux5-uat` 步驟、`revisions.txt`、`audit.exit`、三寬 `audit/audit.json` 和重驗收據為準。本機未跑瀏覽器、資料庫或外部驗收。單案仍為 PARTIAL，保留原卡 89 子流程、七條 E2E、Windows Edge 和完整驗收。
