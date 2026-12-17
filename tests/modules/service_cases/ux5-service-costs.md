# UX5-SERVICE-DEV-2 履約成本驗證紀錄

接回 [UX5-SERVICE W05](../../../project/ux-v5-workpackets/UX5-SERVICE.md) 的 UC-14-A 步驟 4–5、UC-14-E 步驟 4 及 E03，供 S14.3 工時與成本明細使用。這是本卡首次送審，沒有前一輪 reviewer 退修。下列紅燈是開發中自行重現的反例。

## 範圍與基準

- 使用指定 worktree 的 `codex/ux5-service-dev-2`。初始 `dfcfe92c8d16a90ae0142a8d554af2960415654f` 尚無本卡提交、遠端分支、PR 或候選。開工 `git fetch origin`、`git merge --ff-only origin/dev` 後基準為 `8c2a9dd56b12b2394f3d699ca92b3e6d834fe121`。`git merge-base --is-ancestor f620cf1ee08b29cf58de2d34ca72a30b2e1fe142 origin/dev` exit 0。
- [PR194](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/194) head `0d63727ac235512a472d5bdb709c9db9ac39ad76` 比對上述 merge 的服務路徑無差異。PR133 原分支 `85f90563ff11050bb86ae3ec53de3c625de216dd` 已在 PR194 歷史內。開工以 `git worktree list --porcelain` 逐樹核對服務路徑、`git log --all`、開啟的 PR 及 in_progress 任務，無同範圍草稿。原卡及先前候選均未修改。
- 程式與專項最終版 `6b2c7b76a2dc5dd37210685ceb3f4eeb5ba0b74f`。之後只補本紀錄及[接回提案](../../../database/proposals/ux-v5/service/cost-evidence-contract.md)。送審完整 SHA 記於本卡 PR 本文與 handoff 的 `CANDIDATE_SHA`，用 `git diff --exit-code 6b2c7b76a2dc5dd37210685ceb3f4eeb5ba0b74f HEAD -- apps/api/src/modules/service_cases tests/modules/service_cases/test_ux5_service_costs.py` 核對程式版。CI checkout、獨審與 merge SHA 由原候選流程另記。
- 實作四檔在 `apps/api/src/modules/service_cases/`，分別為 `fulfillment.py`、`ports.py`、`costs.py`、`service.py`。其餘是[專項測試](test_ux5_service_costs.py)、本紀錄及提案。合成契約與財會資料只在測試內提供。從現有 `create_service_case → record_service_fulfillment → get_service_costs` 執行，使用原 M13 記憶體交易、授權、冪等、稽核與 outbox。

## 修改前核對

- `service.py:record_service_fulfillment` 為唯一工時寫入者，`repository.StoreState.fulfillments` 以租戶、原件 ID 索引。既有 `list_service_fulfillments`、`http.M13Controller`、`ServiceFulfillmentWorkbench.tsx` 與 `features/service/api.ts` 讀取工時且無成本欄。OpenAPI 的 `ServiceFulfillmentRequest` 只允許 1–1440 分鐘，`ServiceFulfillment` 禁額外欄。事件 `support.service_fulfilled` 帶 aggregate_version，payload 不含單價。當前 `support.service_fulfillment` 只見於 `database/proposals/ux-v4/service/001_advisory_work.sql`。
- `ServiceCaseService` 組裝在 M13 plugin、測試 conftest 與 production guard 測試。新 port 為選填關鍵字並納入拒絕假件檢查。plugin 尚無正式提供端及成本 scope。成本與原列表共用 `_fulfillment_rows`，新查詢一次處理全案，無頁面停留時間或前端金額輸入。
- `finance_control` 的 RefundAllocation 用於退款。`analytics.module_facts._service_cost` 只有 diagnostic 缺料提示，`analytics.mock_facts` 為樣本，`pricing.assessment._forecast` 是假設評估，`compliance.service._metrics` 統計素材使用。未找到另一條服務實際成本計算，未移除上述不同用途的讀法。未讀寫 M14 資料庫。

## 逐項重現和修復

下表使用 Python 3.12.3，根目錄執行 `python3 -B -m pytest -q tests/modules/service_cases/test_ux5_service_costs.py --tb=short`。列出篩選式時附加 `-k '<式>'`。測試提交記錄當輪案例與修前產品碼，可在獨立檢出重跑。紅燈均為 exit 1，綠燈均為 exit 0。

| 驗收與觸發 | 正式依據與修改 | 修前命令與結果 | 修正後與剩餘界線 |
| --- | --- | --- | --- |
| 原始工時、服務引用與兩戶共同成本 | `FulfillmentRecord.cost_ref` 與事件共用原件版本。服務查詢從原案取客戶，從原件取承辦、分鐘、契約、服務列、權益及時間。 | 基準以實際列表讀兩戶，各 1 筆 35 分鐘且服務列一致。當時沒有成本查詢。首兩例在 `4b4c619739c9b42599d4c1c8089df5bac4d71cdb` 對應程式版因缺 `get_service_costs` 失敗 2 項，沒有舊計算可對照。 | `e32bbdc49568e45d1c1cecbada1cb4cb53230a43` 通過 2 項。35 × 2.25 = 78.75。兩戶各分 67.5 人工與 50.005 費用，合計 235.01。均為合成值。 |
| 核定期間、零分母、重複與衝突 | `FinanceCostPort.lookup`、`_read`、`_rate`、`_basis`、`_split`。發生時有效、到期當刻失效。只計核定的單價。 | 新能力測試，舊版無入口。另驗顯式零、無核定、模糊費率、錯原件版、負數、重複來源與零分母。 | `de2392031645410d85fb2cf134c8eef0735a33de` 累計 31 passed。缺資料為 unknown／null。權重 1、1、2 合計 2.000001，尾差可核對。正式動因與尾差政策待核定。 |
| 跨查詢縮減名單、同版異價及歷史重建 | `CostEvidence._remember/query` 按租戶、原案、財會快照及來源版核對，歷史依 revision 與原工時再算。 | `18564087057cae4bd8268dd8358ba23d6b9addcf` 篩選 `same_expense or same_rate or rebuild`，3 failed。兩處未拒絕置換，另缺 revision。 | `67d7933a0eb30c440051cb458b3ee4cad583f549` 累計 34 passed。更正版 155 取代 178.76，另增 10 分鐘後為 185。離線仍可重建前兩次讀取，查當前值回 503。僅限同一服務實例。 |
| 跨租戶、撤權、來源失聯、原命令重播 | `get_service_costs` 每讀先驗 staff、主管及成本 scope，再走原案讀權。明細與歷史都不交給一般客服、客戶、服務帳號、分析師、財會單一角色或 admin。 | 正反例見 `test_current_and_historical_reads_reauthorize_before_lookup`、`test_tenant_and_target_echo_required_and_foreign_member_cannot_dilute_denominator`、`test_offline_retry_and_authoritative_absence_do_not_fall_back_to_cached_costs`、`test_replay_of_original_command_does_not_add_time_or_cost`。 | `48bdf86d7539958adfb2c56618d118e8ea68031c` 累計 39 passed。無權查詢不觸及財會，503 恢復重查同原件。原鍵同文僅一筆履約與一個事件。讀取只增加查詢稽核，沒有結案或財務命令。 |
| 同快照漏列共用人工、換費率或只改小數尾零 | `CostEvidence._membership` 與來源摘要核對完整名單及執行人費率。`_canonical_amount` 統一十進位表示。 | `76456cc48ebde715f5d09956aaf450e780a54955` 篩選 `one_finance_revision or numerically`，5 failed。四種不一致未擋，等值金額反而誤擋。 | `0b56dd44da8b01b775274304735d167fcf687e6c` 累計 44 passed。名單真實性仍由財會提供者背書。 |
| 換鍵重送同時段、兩人同時履約 | `_calculate` 對同案同人同服務列同一時間的多筆原件標記 ambiguous_work_time，保留全部原件。 | `c1c434778e43cdf234c25903e2f466f440a3ddd6` 篩選 `identical_work or two_performers`，1 failed、1 passed。換鍵重送被加至 157.5。 | 程式最終版累計 46 passed。重複疑義不出合計，兩人分別 78.75 與 35 仍得 113.75。自動工時來源與校正命令待原卡。 |

## 回歸與相容性

以下指令在隔離工作樹執行，均為 exit 0。測試以程式最終版啟動，後續錨點只新增兩份文件，沒有更換產品碼或測試。Python 3.12.3、Node v22.23.5。

| 命令 | 實跑結果 |
| --- | --- |
| `python3 -B -m pytest -q tests/modules/service_cases/test_ux5_service_costs.py --tb=short` | 46 passed |
| `python3 -B -m pytest -q tests/modules/service_cases/test_ux5_closure_evidence.py --tb=short` | 66 passed |
| `PYTHONPATH=.:apps/api/src node --test tests/modules/service_cases/ux5-closure-evidence.test.mjs` | 19 passed，無略過。兩個頁籤的結案、重開、專責投影、失聯恢復與衝突 |
| `PYTHONPATH=.:apps/api/src python3 -B -m pytest -q tests/modules/service_cases qa/test_ux_v4_service.py qa/test_ui_registry.py tests/e2e/ux4_uat --tb=short` | 218 passed、77 subtests passed，449.47 秒，1 項警告，無略過 |
| `python3 -B scripts/validate_contracts.py` | 14 modules、240 operations、407 schemas、64 events，正例 447 及反例 475 |
| `python3 -B scripts/validate_docs.py` | 14 modules、240 operations、224 acceptance cases、182 trace rows |
| `python3 -B scripts/check_public_repository.py` | 通過既有公開倉庫檢查 |
| `git diff --check 8c2a9dd..HEAD`、`git diff --exit-code 8c2a9dd..HEAD -- api events database/migrations config/rbac-matrix.csv` | 無空白錯誤，共享契約、RBAC 與核心 migration 均無差異 |

在 `6887cee918ccbb0a36f817640d31c40d39accef4` 額外核對正式分攤函式。下列命令 exit 0，輸出 9513。每組加總守恆、輸入順序無關，每筆分配與理想值相差小於一個最小計算單位。

```bash
PYTHONPATH=.:apps/api/src python3 -B - <<'PY'
from itertools import product
from modules.service_cases.costs import _split
checks = 0
for n in range(1, 6):
    for row in product(range(4), repeat=n):
        d = sum(row)
        if d:
            w = {str(i): value for i, value in enumerate(row)}
            for amount in (0, 1, 2, 3, 7, 10**6, 10**20 - 1):
                s = _split(amount, w)
                assert sum(s.values()) == amount and s == _split(amount, dict(reversed(w.items())))
                assert all(abs(v * d - w[k] * amount) < d for k, v in s.items())
                checks += 1
print(checks)
PY
```

## 仍待驗收

- 本機僅使用合成身分、合成契約與財會 port、記憶體交易、行程內 TestClient 與 jsdom。TestClient 有既有的 Starlette／httpx 棄用警告。未啟動產品伺服器、瀏覽器或 Docker Compose。
- HTTP 授權映射、PG 跨行程持久化與復原、財會核定單價、實際出席與分攤來源、LEDGER／KPI 同版串接、工時校正與 S14.1–S14.3 全畫面仍待原卡及 steward 驗證。未切換正式政策，未寫入財會或執行外部操作。
- 本次交付僅供獨立審查。同一候選的完整 hosted CI、Antigravity 結論與合併狀態以 candidate lifecycle 為準。原卡 UX5-SERVICE 的交付與外部驗收保留。
