# UX5-AUDIT-DEV-6｜S20.1 母體缺口、鎖樣阻擋與來源換版

本卡接回 [UX5-AUDIT-W01、UC-20-A](../../../project/ux-v5-workpackets/UX5-AUDIT.md) 的 UI-32 `/audit/evidence` →「稽核計畫與改善」→ 取證中計畫。涵蓋 N01 的來源選擇、封存回執及 E01、E02 的阻擋與重讀。母卡、既有候選與外部驗收維持原狀。本卡首次交審，無前輪獨審退修。

## 版本與範圍

- 分支 `codex/ux5-audit-dev-6`。派工基準 `2a82cdee63841924b8d36f6cc68faa98108ae831`。逐筆執行 `git merge-base --is-ancestor <SHA> HEAD`，#139 `012205cb15a92459995740e787be8ac893ef917a`、#152 `04d320747a56a1eeb82fc38d5c4c4c017d6692f5`、#167 `7c449ec1ecfb033e6c41e6a62f3547ffa99de4eb`、#172 `81accdd8f645d5e932a7a90433bf4104f4efc2bd`、#180 `2a82cdee63841924b8d36f6cc68faa98108ae831` 均退出 0。沿用 DEV-5。
- 初次 fetch 無同名遠端、PR 或候選，`git merge --ff-only origin/dev` 至本卡 base `dfcfe92c8d16a90ae0142a8d554af2960415654f`。後續 fetch 至 `54f8fc9470d5d55bcf98e7c13d3c127e483bc2bc`，新增 AML、會員及研究簽署，未涉及本卡路徑。保留已推送歷史。
- 程式與測試 head `f19d9276b64a6795c4764bf39654601a2776364c`。其後只加本驗收文件。含文件的交審 SHA 以本卡 `CANDIDATE_SHA` 與 PR head 為準。CI 實際 checkout、獨審與 merge SHA 分別由既有流程記錄。

## 原因、改動與逐項驗證

[測試 A](ux5-population-recovery.test.mjs) 以 Vite 建置正式 [AuditWorkbench](../../../apps/admin/src/features/audit/Workbench.tsx)、[PlanDetail](../../../apps/admin/src/features/audit/Plan.tsx) 與 [AuditApi](../../../apps/admin/src/features/audit/api.ts)，在 React、jsdom 操作按鈕與表單。只替換 fetch 的合成回應，刻意允許已取消的讀取晚到。下列案號依最終 A 順序。每次取出請求都核對整批 HTTP 方法、路徑及數量，命令另驗帶引號的 If-Match、Idempotency-Key、JSON。卸載後不得剩餘未核對的請求。

| 情境與驗收 | 正式依據與實作 | 舊版 → 修正後，實際請求與證據 | 界線 |
| --- | --- | --- | --- |
| 母體未核實、主體或結果缺口、來源頁無效 | [population.py](../../../apps/api/src/modules/audit/population.py) 的 verify_population 與 [evidence.py](../../../apps/api/src/modules/audit/evidence.py) 的 _page、_rows。api.ts 的 samplingProblems、unpack | A 1、4–6、15、24 原為 AUDIT_* 代碼。現說明核對來源證明、核定範圍與期間、成功或失敗紀錄、頁次或時點，保留關聯 ID。按「重新載入」只 GET 工作區及原計畫，有選樣權時再 GET 來源首頁。每案原命令 1 次，來源頁錯誤案 0 次 | 未推測哪個主體或幾筆缺資料，未發送補件 |
| 抽樣政策、數量、指定來源、鎖樣時變更或選樣未齊 | [AuditService._sample、_seal、_view](../../../apps/api/src/modules/audit/service.py) 與 select、lock_selection | A 7–14、16–20。舊版有裸碼或缺重讀指引。現區分規則未設、母體不足、未選中、容量、重複、範圍、狀態、來源與樣本異動、未選齊及主辦權限。各送 1 次 POST，無成功通知，重讀後依最新 allowed_actions 收回操作 | 無前端完整性欄位或抽樣算法，合成錯誤涵蓋伺服器直送命令才可能觸發的防線 |
| 成功、失敗、拒絕與封存 | [SourceSelection](../../../apps/admin/src/features/audit/SourceSelection.tsx) 使用 AuditScopedSource.outcome，PlanDetail 顯示版本 | A 21。舊選項未帶結果。現在三個選項保留各自 ID，讀到末頁仍提示按頁顯示。選失敗事件 POST samples 1 次，收到第 3 版才有封存權。POST evidence-pack 1 次，第 4 版回執與重讀均見封存摘要。每次成功只另 GET 工作區和原計畫 | 合成回執，無正式政策核定 |
| 同計畫、同範圍換版，已載入或延遲的第二頁 | Plan.tsx 刪除內嵌實作。唯一呼叫點將版本鍵從內層 Action 移至整個 SourceSelection。上層沿用讀取身分、計畫 ID 和範圍摘要。effect 清理中止 GET，成功與失敗均驗 signal | A 2、3、27。舊版第 2 版第二頁選事件 11 成功，剩餘事件 12 仍可帶第 3 版送第二次 POST。舊讀取也未中止。修後 A 2 只有原 POST，換版立即移除舊選項、游標和草稿，GET 首頁排除已選樣本。A 3、27 遲到成功或 409 都不能覆蓋新頁。新頁事件 13 送第 3 版，412 保留輸入 | 版本採正式計畫版本，來源 API 未回傳獨立母體版本 |
| 讀取失敗、撤權、切換與卸載 | [AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) 依登入 fetcher 建立 API。AuditSession 隔離身分，PlanDetail 依權限掛載。來源失敗局部重試 | A 22–26、28。曾見來源 403 裸碼。現 403 顯示權限，409 與 503 分開說明。只重讀失敗游標，成功空頁才顯示無可選事件。撤權取消讀取，重新授權從首頁開始。共 0 POST。B 另覆蓋登入者、計畫、證據、卸載及命令晚到 | 限合成 HTTP 及行程內授權回歸 |
| 回應遺失、手動重試 | [Action.run](../../../apps/admin/src/features/audit/forms.tsx) 依欄位與版本保留原鍵。工作區重讀會卸載表單，AuditApi.post 在同一 API 實例按選樣或封存路徑僅保留最近一次未確認命令，逐字核對本文與版本，確定回應只清除自己這次紀錄 | A 29–39。原表單本來能重試，重讀後原先會換鍵。現顯示結果未知，重讀 0 POST，手動再送才有第 2 次 POST，兩次鍵、本文與版本一致。換人、計畫、版本、本文或明確拒絕後重讀不沿用。A 38 舊回應晚到不會清掉新嘗試，兩次明確操作加一次手動重試共 3 POST。A 39 重讀取得已保存樣本，總計 1 POST | 不持久化、不自動回填舊頁。跨整頁重開、登出或不同 API 實例仍須查原件 |

[OpenAPI](../../../api/openapi.yaml) 的 AuditScopedSourceList 只有 items、next_cursor。[HTTP 路由](../../../apps/api/src/modules/audit/http.py) 與 [service.py](../../../apps/api/src/modules/audit/service.py) 依租戶、員工身分、指派、主辦、版本及核定範圍決定權限。正式計畫投影不含私有母體、抽樣設定與鎖樣依據。沿用 [UI-32](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md)、[tokens](../../../design/tokens.json) 和現有按鈕、表單、alert、status。未改樣式、共用契約、後端、事件、資料庫或外部專案。無 migration，回退限本卡前端，已送命令仍須查原紀錄。

## 可重跑的檢查

Node 22.23.5、npm 10.9.9、React／React DOM 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。工作樹沿用既有依賴連結，未提交。全量 `npm ls --prefix apps/admin --depth=0` 回報 ELSPROBLEMS，連結內有額外套件且缺 Playwright。限定本次依賴的 `npm ls --prefix apps/admin --depth=0 vite react react-dom jsdom typescript` 退出 0。依 VM 限制未執行瀏覽器、服務或 Compose。

下表命令從工作樹根目錄執行，測試結果依序為通過／失敗／略過。Node 取消及 todo 均為 0。A 和各子集已含在 B，重跑不累計。

| 階段 | 版本與命令 | 結果及退出碼 |
| --- | --- | --- |
| 最小重現 | `9045c5f5909e32aa0bf25aa575ab083941f8a18a` 僅新增測試，產品同 base。A 為 `node --test tests/modules/audit/ux5-population-recovery.test.mjs` | 0／3／0，退出 1。裸碼、第二頁殘留、未取消。加驗 POST 後以 `--test-name-pattern='a saved sample'` 在未改產品前實跑 0／1／0，退出 1 |
| 來源換版 | `3165ab93e52d6246a5ca8a6fee3b222a233f2901`，A 加 `--test-name-pattern='a saved sample\|same plan and scope'`。另跑 `node --test tests/modules/audit/ux5-{command-isolation,evidence-isolation}.test.mjs` | 2／0／0、45／0／0，均退出 0 |
| 提示與重讀 | `78532ed6359b3ff9303da4a52d30c7747d31b29f`，A | 25／0／0，退出 0 |
| 回應遺失 | `42c685144eb644b3f848312abaed4ac2664f1d4e`，A 加 `--test-name-pattern='lost response'` | 2／2／0，退出 1。原表單兩案過，重讀後選樣與封存換鍵 |
| 保留原鍵 | `758b2fbb2b3fe4c7be55fb467479e5b06f037da7`，A 另帶 `tests/modules/audit/ux5-command-isolation.test.mjs` | 56／0／0，退出 0 |
| 最終 A 回放 | 下方以程式與測試 head 的測試載入 base 產品，隔離於暫存目錄 | 7／32／0，退出 1。通過 23、28、33–37，失敗 1–22、24–27、29–32、38–39。多個斷言驗同一行為，非 32 個獨立缺陷 |
| A、B | 程式與測試 head。A 及 B `node --test tests/modules/audit/*.test.mjs` | A 39／0／0，B 137／0／0，均退出 0。新 39、命令 27、取證 18、工作區讀取 15、期限 38 |
| C | 同 head，`npm run typecheck --prefix apps/admin && npm run build --prefix apps/admin` | 兩者退出 0。Vite 210 模組，主 JS 839.68 kB 超過 500 kB 警告 |
| D | 同 head，完成 C 後執行下方 pytest，涵蓋已建置的管理端入口 | 92／0／0，退出 0。行程內 TestClient 使用 httpx 的棄用警告 1 則。包含合成來源、跨租戶、拒絕、冪等、封存重查、audit 與 outbox、分析指標、UAT 及 Windows 離線資料 |
| E | 同 head，`python3 scripts/validate_contracts.py`、`python3 scripts/validate_sql.py`、`python3 scripts/validate_docs.py`、`git diff --check origin/dev...HEAD` | 均退出 0。240 操作、407 schema、64 事件，SQL 語法 7 檔，文件 224 案。無 PG 執行證據 |

D 的完整命令如下。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/modules/audit/ qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_refs
```

舊版回放使用相同的合成測試及依賴，不切換或重設工作樹。

```bash
python3 - <<'PY'
from pathlib import Path
from subprocess import check_output, run
from tempfile import TemporaryDirectory

base = "dfcfe92c8d16a90ae0142a8d554af2960415654f"
head = "f19d9276b64a6795c4764bf39654601a2776364c"
test = "tests/modules/audit/ux5-population-recovery.test.mjs"
with TemporaryDirectory() as tmp:
    tree = Path(tmp)
    paths = ["apps/admin/package.json", "apps/admin/src/shell/runtime.ts", "apps/admin/src/features/audit"]
    for name in [*check_output(["git", "ls-tree", "-r", "--name-only", base, *paths], text=True).splitlines(), test]:
        (tree/name).parent.mkdir(parents=True, exist_ok=True)
        (tree/name).write_bytes(check_output(["git", "show", (head if name == test else base) + ":" + name]))
    (tree/"apps/admin/node_modules").symlink_to(Path("apps/admin/node_modules").resolve())
    raise SystemExit(run(["node", "--test", test], cwd=tmp).returncode)
PY
```

## 交接與未驗範圍

- 本機 B、D 合計 229 案通過，失敗與略過皆 0。交由 Antigravity 待容量釋出後獨審，必要完整 CI、合併與合併後驗收另待同候選流程，不沿用前卡結果。
- 正式母體來源宣告、政策核定、PG 持久化、補件與新快照歷史、完整 S20.1–S20.3 及合併後實機、視窗寬度、鍵盤、讀屏與截圖驗收仍屬 UX5-AUDIT。保留母卡 `operational_acceptance_sha`、`ux_v5_acceptance_report`。本卡沒有實機或外部供應商驗收。
