# UX5-KPI-DEV-21｜S21.4 改善提案 HTTP 與未知結果查回

接回 [UX5-KPI](../../../project/ux-v5-workpackets/UX5-KPI.md) 的 UC-21-H 第 4 步。原卡與候選不變。分支 `codex2/ux5-kpi-dev-21`，base 為 DEV-20 合併版 `8eb6ca212543b766622f2f9ba95eda679b855d2f`。程式與測試 head 為 `117768974a86251d8a5bb7b5a93fc0368db6eac9`。後續只補本文件。含證據的完整候選 SHA 由 PR head 與同版 handoff 的 CANDIDATE_SHA 記錄。

## 呼叫與驗收

[AnalyticsImprovementHandoff.tsx](../../../apps/admin/src/features/analytics/AnalyticsImprovementHandoff.tsx) 僅匯出 Selection。新增 [AnalyticsImprovementHttpPort.ts](../../../apps/admin/src/features/analytics/AnalyticsImprovementHttpPort.ts) 的 createImprovementHttpPort，使用既有 ImprovementPort。[專測](ux5-improvement-http-port.test.mjs) 在記憶體編譯正式 AnalyticsWorkbench、Proposal、shell/runtime.ts 的 authorizedFetch 和 transport，於 jsdom 操作下鑽與表單。身分、目標版本和 HTTP 回應為合成資料。

| 觸發／驗收 | 正式依據與結果 |
| --- | --- |
| 無 HTTP 實作 | 僅加測試的 `4a9392f04e88a1ee8f1dd9832a19de588ec77cdf` 在檔案不存在時沿用未配置 port。已開啟提案，仍顯示未接通，找不到核對鍵。加入 transport 的 `d0ed1948969dc77263d98edb6fcfacd4c0f1ca08` 同案例通過。最終測試直接匯入實作 |
| 同源與身分 | post 僅送 /api/v1/analytics/improvements/preview 與 /submit，拒絕重新導向。依 [DEV-20 HTTP 測試](test_ux5_improvement_handoff_http.py) 預覽直接送 Selection，提交送完整 Request。只保留契約欄位，含指定責任人 owner_id，排除頂層及巢狀 tenant_id、actor_id、roles、ports。無查詢參數 |
| 版本與來源 | target.expected_version 取自呼叫端明確傳入的授權目標快照。未配置、負值、非安全整數或型別不符維持草稿，零須明示。測得版本 7 原樣送出。與快照不同的請求在送出前拒絕。Proposal 的 matches 擋下預覽來源異動 |
| 拒權、衝突、驗證 | 兩路由 401/403 顯示權限不足，409/412 要求重查。400/422 預覽可再核對，提交可改草稿。首次 not_connected 未建立工作 |
| 結果未知 | 只有 200 confirmed 與非空白字串編號才確認。模擬 TimeoutError、503、無效 JSON、202、缺漏／空白／數字編號、unknown 均鎖定原稿。手動查回再遇 not_connected 保持未知。兩次重播逐字比對完整 POST 本文與原鍵，最後顯示 work-1。沿用 Proposal.original，未增加查原路由或自動重試 |
| 獨審與 CI | Antigravity 對含本證據的同一候選獨審，CI、merge 及驗收依原流程另記 |

## 重跑

Node v22.23.5，TypeScript 7.0.2，Python 3.12。以下於工作樹執行。

```bash
node --test tests/modules/analytics/ux5-improvement-http-port.test.mjs
(cd apps/admin && npm run typecheck)
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/analytics/ qa/test_ux_v4_analytics.py
NODE_OPTIONS=--max-old-space-size=4096 node --test --test-concurrency=2 tests/modules/analytics/ux5-*.test.mjs
git diff --check 8eb6ca212543b766622f2f9ba95eda679b855d2f
```

另從正式下鑽專測擷取送出本文，與 [DEV-18 模型](../../../apps/api/src/modules/analytics/improvement_handoff.py) 及 DEV-20 使用的 case fixture 比對。只在測試輸出增加合成本文，不改工作樹。

```bash
set -o pipefail
wire=$(mktemp)
(cd tests/modules/analytics && sed '/assert.deepEqual(JSON.parse(posts\[0\].body), snapshot.selection);/a\  console.log("WIRE", JSON.stringify(posts.map(p => JSON.parse(p.body))));' ux5-improvement-http-port.test.mjs | node --test-name-pattern='正式下鑽' --input-type=module) > "$wire"
PYTHONPATH=.:apps/api/src python3 -B - "$wire" <<'PY'
import json, sys
from modules.analytics.improvement_handoff import Selection, Request
from tests.modules.analytics.test_ux5_improvement_handoff import case
preview, submit = json.loads(next(line.split("WIRE ", 1)[1] for line in open(sys.argv[1]) if "WIRE " in line))
payload = case.__wrapped__()[2]
assert Selection.model_validate(preview).model_dump() == preview == submit["selection"]
assert Request.model_validate(submit).model_dump() == submit
for actual, expected in [(preview, payload["selection"]), (submit, payload)]:
    assert {k:type(v) for k,v in actual.items()} == {k:type(v) for k,v in expected.items()}
PY
rm "$wire"
```

## 接回限制

正式 screens/operations.tsx 和 screens/finance.tsx 仍只傳 fetcher。待取得相符身分、目標及授權版本後才可在 AnalyticsWorkbench.improvementPort 注入同一個穩定實例，切換授權範圍須換實例。未新增版本端點。HTTP 等待上限採 30 秒，專測模擬逾時例外，未等待實際網路。未更動畫面、資料庫或 migration。回退可移除 transport、Selection 匯出及測試。中央 OpenAPI／RBAC 登錄、M10／M13 真實授權與承接、持久化去重及稽核／outbox 原子性、成熟後成效與指定環境驗收仍留母卡。本機未跑 PG、瀏覽器或外部整合。

## 實跑結果

| 檢查／版本 | 通過 | 失敗 | 略過 | exit |
| --- | ---: | ---: | ---: | ---: |
| 專測重現 4a9392f0 | 0 | 1 | 0 | 1 |
| 同案例 d0ed1948 | 1 | 0 | 0 | 0 |
| transport 專測 11776897 | 30 | 0 | 0 | 0 |
| 本文擷取及模型比對 11776897，e29b25d2 另重跑上方指令 | 1 | 0 | 0 | 0 |
| 既有 UI 單跑 e29b25d2 首次 | 17 | 1 | 0 | 1 |
| 既有 UI 單跑 e29b25d2 不改碼重跑 | 18 | 0 | 0 | 0 |
| Node 全部分析測試 11776897，含上列 UI 與 transport | 1191 | 0 | 0 | 0 |
| Python 分析及 QA d0ed1948 啟動，含 DEV-20 HTTP，Python 檔案全程未改 | 202 | 0 | 0 | 0 |

Node 取消 0。單跑命令為 `node --test tests/modules/analytics/ux5-improvement-handoff-ui.test.mjs`。首跑第 8 項在第 200 行預期來源不一致，click 固定等待 10 ms 後仍顯示正在核對。重跑及整組均通過，保留此時序風險。新增測試等待狀態出現。Python 3.12.3 有一則 Starlette TestClient 使用 httpx 的棄用警告。admin typecheck 在 d0ed1948 退出 0，後續未改產品程式。git diff --check 在 e29b25d2 退出 0。各子集及重跑不重複計入整組。
