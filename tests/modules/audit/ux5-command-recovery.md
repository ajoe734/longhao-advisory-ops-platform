# UX5-AUDIT-DEV-7｜稽核命令在重讀後保留原請求

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 UI-32 `/audit/evidence` →「稽核計畫與改善」。涵蓋 S20.1 計畫與選樣、S20.2 底稿及 S20.3 缺失改善、獨立複查、董事會報告的送出與未知狀態。母卡、原候選及外部驗收皆未變更。本卡首次交審，無前輪退修。

## 基準與前六份交付

隔離分支 `codex/ux5-audit-dev-7`。指定起點 `df1652d397051ed001f7c3da324e701fa0c3fecc`。執行 `git merge-base --is-ancestor <merge> df1652d397051ed001f7c3da324e701fa0c3fecc` 六次，均退出 0。開工 fetch 無同名遠端分支、PR 或候選，`git merge --ff-only origin/dev` 同步至共同基準 `954469b09d53b1d740a3595bbde144d49e68a996`。新增 #189 未動稽核。再 fetch 見 dev 前進至 `97c6a00a93e119031b54fced6e287d331b38e745`，五筆新增皆未動相關路徑。遠端任務分支與本機一致，當時無 PR、候選或 CI，保留已發布歷史。

| 既有交付 | 合併 SHA | 本卡銜接與回歸 |
| --- | --- | --- |
| [#139 工作區讀取](ux5-read-recovery.md) | `012205cb15a92459995740e787be8ac893ef917a` | 工作區與計畫分別重讀，GET 不消耗命令紀錄 |
| [#152 取證隔離](ux5-evidence-isolation.md) | `04d320747a56a1eeb82fc38d5c4c4c017d6692f5` | 保留來源與證據撤權、取消和清除行為 |
| [#167 命令隔離](ux5-command-isolation.md) | `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb` | 保留表單、檢視序號、版本與卸載檢查，移除元件內請求指紋和鍵 |
| [#172 改善期限](ux5-finding-deadline.md) | `81accdd8f645d5e932a7a90433bf4104f4efc2bd` | 區分歷史改善狀態與本次工作區通知 |
| [#180 鎖樣](ux5-population-lock.md) | `2a82cdee63841924b8d36f6cc68faa98108ae831` | 不改母體、選樣規則或後端鎖樣，沿用正式行程內測試 |
| [#198 抽樣恢復](ux5-population-recovery.md) | `88952068defba37d5334165e9409030aaf6d61a9` | 選樣與封存沿用版本及本文界定各筆請求，改由九個入口共用的管理器保管 |

## 正式依據與實作

- [App.tsx](../../../apps/admin/src/App.tsx) 依登入身分建立 authorizedFetch。[AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) 依該 fetcher 建立 AuditApi。[Workbench.tsx](../../../apps/admin/src/features/audit/Workbench.tsx) 換 API 即重掛 AuditSession。責任人只在 workspace 指派為 open 或 returned 時有表單。[Plan.tsx](../../../apps/admin/src/features/audit/Plan.tsx) 使用伺服器的 allowed_actions，複查限 submitted。計畫 tenant_id 另綁元件與命令。指派回傳沒有 tenant_id，授權邊界為綁定身分的 API 實例。
- [forms.tsx](../../../apps/admin/src/features/audit/forms.tsx) 的 Action 繼續處理表單驗證、忙碌、遲到回應和通知。UnknownCommands 只顯示動作和原版本，重掛不回填舊證據。依 [UI-32](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md) 和 [tokens](../../../design/tokens.json) 沿用既有表單、重載、文字提示與 live 提示，未改樣式。
- [api.ts](../../../apps/admin/src/features/audit/api.ts) 的 AuditApi.post 在 await 前向 [CommandAttempts.ts](../../../apps/admin/src/features/audit/CommandAttempts.ts) 取得唯一一筆待送請求。以實際 JSON 字串比對。七個非抽樣入口按租戶與完整命令路徑鎖定，涵蓋計畫及缺失 ID。相同目標未知時，改過的本文在 fetch 前停止，原文手動重試沿用原鍵、原本文、原 If-Match。建立計畫不帶 If-Match。選樣與封存依 DEV-6 另將版本與本文納入識別，同樣經 begin、finish，已移除 samplingAttempts。未改 [SourceSelection](../../../apps/admin/src/features/audit/SourceSelection.tsx)，它直接轉交 Action 的第二參數。
- 傳輸失敗、成功本文無法解析、回執錯配、408 或伺服器故障保留未知。首次明確拒絕解除該次鎖定。重試遭拒只說明本次未能取得回執。重試必須收到相符的命令結果與 Idempotency-Replayed。false 只接受仍是原版時的首次成功，跨版只認 true。舊版回執不取代新畫面。
- [OpenAPI](../../../api/openapi.yaml) 的 AuditPlanDetail、AuditFindingReceipt 與 [HTTP mutate](../../../apps/api/src/modules/audit/http.py) 仍由伺服器驗證身分與 If-Match。[AuditService](../../../apps/api/src/modules/audit/service.py) 使用 _assigned、_owns、check_access 和 _complete。[InMemoryAtomicStore.execute](../../../apps/api/src/longhao_platform/store.py) 按租戶、actor、命令、鍵先查回執，再做版本檢查。指紋包含目標、預期版本和 payload。未改 API、事件、授權、後端或[資料表提案](../../../database/proposals/ux-v4/audit/001_audit_plan.sql)，無 migration。回退前端不撤銷已送交易。

## 修復與驗收對照

[測試 A](ux5-command-recovery.test.mjs) 以 Vite 建置正式 AuditWorkbench、Action、AuditApi，使用 React 與 jsdom 操作真正的欄位、按鈕和重新載入。合成 provider 控制 HTTP 回應，accept 在回應遺失前登記接受，以合成租戶、actor、路徑及鍵計算模擬副作用。每批核對方法、完整路徑、順序及數量。POST 另核對精確 JSON、Content-Type、uc20 鍵和引號版本，未預期請求使測試失敗。副作用計數只代表假 provider。正式行程內冪等、audit 和 outbox 由 D 另驗。

| 情境及 A 案號 | 修前重現 → 修正結果 | 程式與界線 |
| --- | --- | --- |
| 1–6 改善、複查、報告接受後斷線或成功 JSON 損毀 | 舊版相同本文和版本重讀後換鍵。現首次 POST、使用者重讀、手動再送，兩次 POST 完全相同，副作用 1 次。只有回執通過才有成功通知及更新 | AssignmentPanel、PlanDetail、AuditApi.post。改善 GET workspace，複查和報告另 GET 原計畫 |
| 7–12、19 修改原表單、重掛後改欄位或換補正雜湊 | 舊版產生額外 POST。現停止，保留草稿，改回原內容才能照原請求重試。複查連同 submission_sha256 比對 | CommandAttempts.begin。只比對實際送出的本文 |
| 13–18、39、41–42 版本前進、操作消失、重播拒絕、缺重播證據或第一次未提交 | 舊版重讀失去未知狀態。現讀到已提交、已結案、已報告仍不推定成功。第 13 版重試帶原第 7／8 版，403 後不換鍵。歷史回執保留第 13 版。未接受時明確重試可首次生效 | savedPlan、savedFinding、matchesReceipt。重讀只有 GET。無法證實者維持未知 |
| 20–26、40 原 POST 未結束、換人、換租戶、換計畫、同計畫不同缺失 | 重掛不能再送待決請求。乙的鍵與甲不同。甲晚到成功或遺失均不清掉乙的未知、草稿或鍵。不同缺失各存一次 | 既有 DEV-3 已有遲到隔離。新增驗證涵蓋重掛及精確重播，未將舊版測試失敗解讀成曾洩漏資料 |
| 27–34 不符租戶、目標、版本、報告或錯誤回應 | 先前錯配可能報成功或重讀後遺失鍵。現無假成功，保留原請求。首次明確 412 可重讀修正再用新鍵，修前此案已過 | matchesReceipt、finish。涵蓋 408、503 與首次 412 |
| 35–38 建立、核定、底稿、指派缺失 | 同一 API 重掛整個工作台後仍能阻止改文、使用原鍵和原文手動重播，兩次 POST 各案只生效一次 | 工作台 remount 與換 API 分開驗證 |
| 單一路徑及建置 | B、C、D、E 與呼叫端檢查如下 | 不含正式環境、真實供應商或實機驗收 |
| 同候選交付 | 使用本卡 handoff 的完整 CANDIDATE_SHA 與 PR head，合併另記 | 待 Antigravity 依排程獨審及必要完整 CI，未自行核准或合併 |

## 執行版本、命令與結果

Node 22.23.5、npm 10.9.9、React 與 React DOM 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。沿用既有管理端依賴連結，未提交。程式與測試 head 為 `de32cd29cc64117edf21d0025b71a6b7faadd708`。其後補本文件，最終候選以 PR 與 handoff 為準。

| 階段 | 命令與版本 | 通過／失敗／略過、退出碼 |
| --- | --- | --- |
| 最小重現 | A 初版 `bbafef36880054e63bb1746175d8dd044883bd74` | 0／6／0，退出 1。兩案誤比歷史改善文字，改查工作區通知後重跑 |
| 修前確認 | A `8cdd28ed5fc56e80337a8c4746d67d2d554c416b`，產品同基準 | 0／12／0，退出 1。鍵改變 6 案，修改後多送 6 案 |
| 單一路徑 | A + DEV-3、DEV-6 `05033b1c01f5b1f08e537c3bd81ace1dbe93609b` | 78／0／0，退出 0 |
| 回執與版本 | A `fec2aa5dbef5cb24586382134ab702e0b9d2a273` → A + DEV-3、DEV-6 `40656af296165cc059b0367aa6693c5eb91204b8` | 28／6／0，退出 1，14、16、18、27、30、31 → 100／0／0，退出 0 |
| 其他入口 | A `d4bce9ec6f9a67648f46a7c55b23ec07ba50b22d`，再加最後兩案測此產品 | 40／0／0，退出 0。新增案 1／1／0，退出 1，同版缺重播資訊曾誤報成功 |
| 最終 A 載入基準產品 | 下方隔離回放 | 1／41／0，退出 1。僅 34 通過。多個案例涵蓋同一缺陷 |
| 最終 A + DEV-3、DEV-6 | `node --test tests/modules/audit/ux5-{command-recovery,command-isolation,population-recovery}.test.mjs` | 108／0／0，退出 0。42 + 27 + 39 |
| B | `node --test tests/modules/audit/*.test.mjs` | 179／0／0，退出 0。含上述 108 與取證 18、讀取 15、期限 38。MockTimers 實驗性警告。Node 取消、todo 均 0 |
| C | `npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin` | 均退出 0。213 模組，主 JS 857.12 kB 超過 500 kB 警告 |
| D | C 後執行下方 pytest | 92／0／0，退出 0。Starlette TestClient 使用 httpx 棄用警告 1 則 |
| E | `python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/validate_docs.py`、`git diff --check origin/dev...HEAD` | 均退出 0。240 操作、407 schema、64 事件，SQL 語法 7 檔，文件 224 案。無 PG 執行證據 |

A 單跑與 D、呼叫端檢查如下。B 與 D 合計 271 案通過，重複執行不累計。

```bash
node --test tests/modules/audit/ux5-command-recovery.test.mjs
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/ qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs
rg -n 'api\.post<|<Action|attempts\.begin|idempotencyKey\(' apps/admin/src/features/audit
! rg 'samplingAttempts|attempt\.current|fingerprint' apps/admin/src/features/audit
```

### 基準回放

在候選分支以 git show 讀舊產品和最終 A，暫存目錄隔離，不切換工作樹。

```bash
set -o pipefail
python3 - <<'PY' | grep -E '^(not ok|ok |# (tests|pass|fail|skipped|cancelled|todo))'
from pathlib import Path
from subprocess import check_output, run
from tempfile import TemporaryDirectory
base = "954469b09d53b1d740a3595bbde144d49e68a996"
test = "tests/modules/audit/ux5-command-recovery.test.mjs"
paths = ["apps/admin/package.json", "apps/admin/src/shell/runtime.ts", "apps/admin/src/features/audit"]
with TemporaryDirectory() as tmp:
    for path in [*check_output(["git","ls-tree","-r","--name-only",base,*paths], text=True).splitlines(), test]:
        file = Path(tmp)/path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(check_output(["git", "show", ("HEAD" if path == test else base) + ":" + path]))
    (Path(tmp)/"apps/admin/node_modules").symlink_to(Path("apps/admin/node_modules").resolve())
    raise SystemExit(run(["node","--test",test], cwd=tmp).returncode)
PY
```

## 未驗項與契約缺口

現有 GET 只能讀工作區、計畫、來源和證據，無依命令鍵查原交易的端點。手動重試是 POST，若前次未送達仍可能首次生效。取不到相符回執、原操作不再授權或已不能重建相同本文時，維持未知。資料僅保留在同一 AuditApi 記憶體，無跨登入、換 API、整頁重開或持久恢復保證。原請求內容不寫瀏覽器儲存、URL 或紀錄檔。

本機只跑合成資料、受控 HTTP 與行程內 TestClient。未啟開發或瀏覽器伺服器、Compose、PG 或外部整合。未變更 Pantheon、LegendFlow、Agora／Servant。正式抽樣與改善政策、完整 UC-20、實機畫面、鍵盤、讀屏、截圖與合併後驗收留母卡，保留 `operational_acceptance_sha`、`ux_v5_acceptance_report`。本卡無新增正式設定。
