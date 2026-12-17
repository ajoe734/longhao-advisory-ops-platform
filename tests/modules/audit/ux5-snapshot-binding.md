# UX5-AUDIT-DEV-10｜原始證據與鎖定樣本的對應

本卡合併後接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W02 的底稿原件與 W04 的受限調閱，入口為 UI-32 `/audit/evidence` →「稽核計畫與改善」→ S20.2「證據索引與工時」。保留母卡及其候選、完整 UC-20、實機及外部驗收。

## 分支與依據

- `codex/ux5-audit-dev-10` 起點為 `0ea511fdd6bb22159e3b939dd255960b31863cdc`。確認無同名遠端分支、PR 或候選後，以 `git fetch origin`、`git merge --ff-only origin/dev` 同步到基準 **`9a1f97955799fc0d82d568ff1028f6b349586565`**。
- 用 Supervisor 的 `ai-status.sh show`、`list --status in_progress` 與 `list --status review` 比對當班 worker 的分支、目標檔與寫入範圍。開工核對時 Codex 佔 2/3 槽（本卡 1 槽），Antigravity2 佔 0/2 槽，本卡只指定其獨審。三檔無其他在辦寫入者。
- `git merge-base --is-ancestor` 確認九份交付均在基準內。#139、#152、#167、#172、#180、#198、#202、#233、#239 分別涵蓋工作區讀取、證據隔離、命令隔離、期限、鎖樣、母體恢復、命令恢復、來源授權與條件標頭。查開放 PR、各工作樹三檔狀態及 `git log --all --no-merges -G 'snapshot: data|source_sha256|SampleEvidence' -- apps/admin/src/features/audit/Plan.tsx`，未見等效修正。本卡首次交審，無前輪退修。
- [AuditPlanScreen](../../../apps/admin/src/screens/audit.tsx) 依登入身分的 fetcher 建立 [AuditApi](../../../apps/admin/src/features/audit/api.ts)，[AuditSession](../../../apps/admin/src/features/audit/Workbench.tsx) 將 api、plan、owners、onSave 傳給 [PlanDetail](../../../apps/admin/src/features/audit/Plan.tsx)。只改此檔的原件讀取與樣本列識別、[專測](ux5-snapshot-binding.test.mjs) 及本文件。沿用既有按鈕、載入態與 `role="alert"`，未改共用畫面、樣式或設計 token。
- [OpenAPI](../../../api/openapi.yaml) 的 `read_audit_sample_evidence` 由 [source_snapshot](../../../apps/api/src/modules/audit/http.py) 進入 [AuditService.read_evidence](../../../apps/api/src/modules/audit/service.py)。伺服器核對租戶、指派、樣本與 [require_source_access](../../../apps/api/src/modules/audit/evidence.py) 後回傳保存的原件。計畫的 `_view` 排除原件，前端用 `Sample.id` 組 GET 路徑，用 `Sample.source.id` 核對 `Snapshot.id`。前端只比對回傳的摘要與鎖定值，沒有重算原件 SHA-256，無法偵測五欄一致但內容被替換的情況。

## 逐項重現與驗證

[專測](ux5-snapshot-binding.test.mjs) 以 Vite 和 jsdom 掛載正式 `PlanDetail`、`AuditApi`，僅替換 fetch，控制合成 HTTP 回應及抵達順序。每次點擊只允許一次 `GET /api/v1/audit/plans/{plan_id}/samples/{sample_id}/evidence`，結束時檢查無額外請求，全程零 POST、零儲存。

| 情境與測試 | 舊版 A | 修正 B 與回歸 |
| --- | --- | --- |
| A 樣本收到 B 原件，專測 1 | A 的來源尾碼 011 下出現 B 事件 012、關聯 032、附件 042 與前後摘要 | `SampleEvidence.load` 排除已取消的回應，`matchesSample` 先核對再更新狀態。錯配僅顯示本列警示。檢查整頁 DOM 及 MutationObserver 新增節點，原件關聯、附件、前後摘要均未出現 |
| 分別只改來源 ID、主體類型、主體 ID、摘要或擷取時間，專測 2–6 | 五例都顯示原件，包含同來源 ID 只換 `source_sha256` 或 `captured_at` | `id`、`aggregate_type`、`aggregate_id` 分別與 `sample.source` 比對，摘要和擷取時間與 `sample` 逐字比對。任一不符即清空原件。兩筆索引、封存狀態、封存時間及封包摘要保留 |
| 重查、另一筆與撤權，專測 1–7 | 重讀時錯配原件取代 A 原件 | 同一「唯讀查看原始證據」按鈕重查原筆，等待時停用並清除舊內容，正確回應恢復 A。再次 403 只顯示授權錯誤，B 已讀原件不變 |
| 同樣本、來源 ID 和摘要下單獨變更主體類型、主體 ID 或擷取時間，專測 8–10 | 重繪仍顯示舊原件 | `PlanDetail` 的列 key 包含樣本 ID 及五個比對欄位。換列即移除舊狀態、取消未完成讀取，遲到回應不能干擾目前讀取 |
| 身分切換、卸載、拒讀與遲到回應 | 沿用 #152、#233 的隔離與授權 | C 的 `ux5-evidence-isolation.test.mjs` 覆蓋身分及計畫切換、遲到成功與失敗、卸載取消、403／404 清除。D 覆蓋伺服器重驗來源授權與租戶隔離 |
| 同一候選的獨審與必要 CI | 首次送審 | Antigravity2 僅獨審 handoff 指定的候選。GitHub bus 另記同 SHA 的 CI 與合併結果，交接時尚待確認 |

## 實跑紀錄

- A **`625c5b5551e4f9509b4301b037f1661106e17d54`** 僅加入專測。與基準的 Plan.tsx blob 均為 `13c8fc6901816ef3f68642208fcf8ef44b57bdce`。最初探測因輸出整個 DOM 物件耗用過多記憶體而中止，改用布林斷言後重跑。下表只計完整行程。
- B–H 的程式與測試 HEAD 為 **`24d50e656a159289c48cbaa80ced512d77d8fa2a`**。與 A 的差異只有 Plan.tsx。交接提交只新增本文件，完整候選 SHA 由本卡 `CANDIDATE_SHA` 與 PR head 核對，合併 SHA 另記。
- Node 22.23.5、React 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。D、E 共用前綴 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。兩次各一則 Starlette TestClient 的 httpx 棄用警告。

| 編號 | 命令或 pytest 參數 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- |
| A | `node --test tests/modules/audit/ux5-snapshot-binding.test.mjs` | 0／10／0 | 1 |
| B | 同 A，測試檔未變 | 10／0／0 | 0 |
| C | `node --test --test-concurrency=2 tests/modules/audit/ux5-{command-isolation,command-recovery,evidence-isolation,finding-deadline,population-recovery,read-recovery}.test.mjs` | 179／0／0 | 0 |
| D | `tests/modules/audit` | 126／0／0 | 0 |
| E | 建置後 `qa/test_ux_v4_audit.py tests/e2e/ux5_uat/test_audit.py` | 41／0／0 | 0 |
| F | `npm run typecheck --prefix apps/admin` | 通過 | 0 |
| G | `npm run build --prefix apps/admin` | 220 個模組。主 JS 917.21 kB，Vite 提示超過 500 kB | 0 |
| H | `git diff --check 9a1f97955799fc0d82d568ff1028f6b349586565 HEAD` | 通過 | 0 |

B–E 共 356 案通過，失敗、略過與 Node 取消均為 0。E 的 `test_audit_uat_mapping_and_admin_entry` 在 `dist/index.html` 已存在時經 TestClient 讀建置檔。離線收據測試使用合成資料並隔離瀏覽器和監聽器。另以 `modules.audit.evidence.audit_schema(...).validate` 核對專測的 `AuditPlanDetail`、正確原件與六個錯配 `AuditSourceSnapshot`，全部符合個別 schema，退出 0。

從修正版根目錄以相同專測回放 A，僅於 Vite 載入時代入舊版 Plan.tsx。實跑同為 10 敗、0 略過、退出 1，未重設工作樹。

```bash
(
  cd tests/modules/audit || exit 1
  export REV=625c5b5551e4f9509b4301b037f1661106e17d54
  sed '/root, configFile: false/a\  plugins: [{ name: "audit-replay", enforce: "pre", load(file) { if (file === join(root, "src/features/audit/Plan.tsx")) return require("node:child_process").execFileSync("git", ["show", process.env.REV + ":apps/admin/src/features/audit/Plan.tsx"], { encoding: "utf8" }); } }],' ux5-snapshot-binding.test.mjs | node --input-type=module
)
```

API、事件、權限、來源、抽樣政策與資料結構均未變，無 migration 或新增正式設定。[internal_audit.sample](../../../database/proposals/ux-v4/audit/001_audit_plan.sql) 仍屬提案。可單獨回退本次 Plan.tsx 差異。未啟動服務、瀏覽器或 Docker，未驗 PG、真實來源或外部整合。正式來源完整性宣告與抽樣政策仍待設定。母卡保留 UC-20-A/B/C、S20.1–S20.3 的實機與完整驗收。
