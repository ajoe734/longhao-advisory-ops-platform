# UX5-ATTRIBUTION-DEV-5 維護歸屬釋出與時間軸讀取恢復

本卡接回 [UX5-ATTRIBUTION](../../../project/ux-v5-execution.md#ux5-attribution-分派成交歸屬來源績效與公司名單) 的 UC-12-A 交接及 UC-12-F 公司名單，落在 UI-23 `/ownership/transfers`。本機已驗證元件和正式畫面的讀取、釋出請求。**共享頁面仍有兩項切換客戶後的延遲回應測試失敗**，下方 P 可重現。已透過本卡 `ai-status.sh progress` 請 Supervisor 協調唯一寫入者，未修改母卡、共享頁面或契約。

## 版本與範圍

- 分支 `codex/ux5-attribution-dev-5`，開工同步的 `origin/dev` 為 `c44a74a8701ef60a3271608b1cba25d7db6c3bfe`。已用 `git merge-base --is-ancestor` 確認包含 `53975891cbad6039d579afa69cd00793fef7dad7`。兩版的 `features/ownership_pool`、`screens/operations.tsx` 與 `shell/runtime.ts` 差異為空。派工探針的暫存 revision 標示 `a00350476a9df01d964e9d8ed63df8db29396e64`，三份來源的 Git blob 與指定基準相同。重現採用本分支正式原碼。
- 反例提交 `40ba7a72196be20008299f521d3f404d354b02f2` 僅加入專測。讀取與狀態修正 `983b8f7705d74c591cf2fdf73b852d83bf0a7eae`，非同步鎖與生命週期 `639ec4e127ef16322d283e66fbe47e3dd3d6a018`。完整程式與測試 head 為 `47aa8aa419038b67511a57b7b88584ec9bc58146`。後續僅加入本表，最終候選全長 SHA 及同版重跑見 PR 與本卡 handoff 的 `CANDIDATE_SHA`。
- 寫入範圍為 [MaintenanceTimeline.tsx](../../../apps/admin/src/features/ownership_pool/MaintenanceTimeline.tsx)、[ux5-release-lifecycle.test.mjs](ux5-release-lifecycle.test.mjs) 與本表。沿用 [UI-23](../../../docs/10-ui-ux.md)、[元件契約](../../../design/component-contracts.md)、[tokens](../../../design/tokens.json) 的既有控制項與外觀，採原生按鈕、文字、status 和 alert，無新增樣式。
- 開工時以 Supervisor release 的 `health.collect_lane_summary`、原生派工上限與 active workers 核對。UTC 00:33:02，Codex、Codex2 均啟用且未暫停，分屬不同 provider。Codex 含本卡 2/3，Codex2 3/3，後續獨審由原生排程接手。本輪為首次交審，尚無相鄰退修。前四筆提交沿用工作區預設 Git 作者 Claude2，執行者與提交 trailer 均為 Codex，未重寫已推送歷史。

## 正式行為與授權

- [OwnershipTransfersScreen](../../../apps/admin/src/screens/operations.tsx#L229) 的 `selectCustomer` 選定客戶，[useViewState](../../../apps/admin/src/shell/runtime.ts#L74) 讓舊讀取失效。[FetchM11Api](../../../apps/admin/src/features/ownership_pool/api.ts) 執行 `getOwnershipHistory`，由 [failedState](../../../apps/admin/src/features/ownership_pool/viewState.ts) 將 403／404 轉為拒絕，有舊值與目前版本的 412 轉為衝突，其餘讀取錯誤提供重試。
- [MaintenanceAssignment](../../../apps/admin/src/features/ownership_pool/types.ts) 只有 `ready`、`active` 且後端 `allowed_actions` 包含 `release_maintenance_owner` 才可釋出。`ReleaseAction.submit` 透過 `MaintenanceTimeline.release` 先以租戶、客戶、assignment ID 同步上鎖，再等待唯一呼叫端的 `Promise<void>`。鎖內的送出版本用於顯示及 If-Match，換版後原請求仍受保護。回呼結束後依最新資料判斷權限。原列同版直接拒絕時只提供重讀核對，沒有自動重送或推定成功。
- [OpenAPI](../../../api/openapi.yaml#L6900) 與 [M11 服務](../../../apps/api/src/modules/ownership_pool/service.py#L681) 維持原契約。正式頁面送出 `POST /api/v1/ownership/assignments/{id}/release`，帶引號版號、操作冪等鍵與 `{"reason_code":"handoff"}`。由 `_assignment_actions` 提供可用操作，服務端重查可信任身分、主管、租戶、離職、版本及有效區間。釋出不給獎金。
- 核對 `database/migrations/0001_domains.sql` 的 `ownership.assignment` 主鍵 (tenant_id, id) 與正整數版本、`0002_isolation_indexes.sql` 的租戶隔離及版本觸發器、`0003_business_guards.sql` 的 `one_current_assignment`。未變更 API、事件、migration、共享程式、設定或正式資料，回退只需還原元件。

## 逐項驗證

A 的編號按專測宣告順序。基準反例執行 `node --test tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs`，在僅加入測試的版本為 0 通過、4 失敗、0 略過、退出 1。下表 A–G 為完整程式與測試 head 的結果，P 獨立列出。

| 觸發情境／驗收 | 原始碼與修正 | 舊版重現 → 修正版結果 | 命令與證據 | 未驗項與限制 |
| --- | --- | --- | --- | --- |
| 未完成回呼期間連點、同步重入、換版 | `release` 的 active、pending 和 finally | 連點 2 次 → 1 次。讀取修正後以冒泡事件同步重入仍為 2 次，退出 1 → 1 次。重讀新版仍鎖住，人工下次使用新 ETag | A1、7、15。重入用 A 加 `--test-name-pattern='synchronous reentry'` | 鎖限同一掛載，未提供跨分頁持久化 |
| stale、conflict 唯讀 | `ReleaseAction.allowed` 與兩個重載按鈕 | 沿用舊權限仍可釋出 → 停用釋出，手動重載各 1，命令各 0 | A2、3。讀取修正時 `--test-name-pattern='UI-23\|stale\|conflict\|failed history'` 5 通過，退出 0 | 正式頁面的 POST 412 由父頁攔截，見 P |
| 讀取失敗與重試 | `error` 的 onReload、正式 history GET | 原 0 個按鈕 → 保留錯誤碼及追蹤碼，1 個重試。503 後只重讀原客戶，不讀 Pool、不發 POST。拒絕時隱藏舊資料 | A4–6、9–10 | 合成 HTTP 回應 |
| 完成、失敗、撤權及最新授權 | `ReleaseAction` 依指派及版本隔離提示 | 直接拒絕時可查原時間軸，無原始例外、成功宣告或重送。延遲回應不覆蓋新版或恢復舊授權。released、departure、superseded 均無動作 | A7–10、13、15–16 | `Promise<void>` 無法證明服務端結果 |
| 切客戶、卸載、外部焦點 | 元件清理、列 key、正式頁面讀取 | A、B 請求獨立，回 A 仍鎖定。不同租戶同 ID 不互鎖。舊 GET、卸載後回應與元件拒絕不污染新畫面，外部焦點保留 | A5–7、11–17 | **部分通過**。共享頁面處理延遲 POST 回應時仍有 P 兩項失敗 |
| 既有認領、防重送、M11 與建置 | 原認領核心、工作台、API 及建置後 App | A–G 本機 217 項通過，強制型別檢查與建置通過 | 下表及 PR | Codex2 同 SHA 獨審、必要 CI、合併待候選流程記錄 |

## 可重跑命令

在 repo 根目錄，Node 22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0，沿用已安裝依賴。A 以 Vite、React、jsdom 載入正式元件及畫面。元件案例控制回呼，正式畫面只替換 fetcher。認領恢復使用行程內 FastAPI TestClient 與合成資料。未啟動網路服務。

| 代號 | 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | --- | --- | --- | --- | --- |
| A | `node --test --test-reporter=spec tests/modules/ownership_pool/ux5-release-lifecycle.test.mjs` | 17 | 0 | 0 | 0 |
| B | `node --test --test-reporter=spec tests/modules/ownership_pool/ux5-claim-recovery.test.mjs` | 14 | 0 | 0 | 0 |
| C | `node --test --test-reporter=spec tests/modules/ownership_pool/ux5-claim-inflight.test.mjs` | 6 | 0 | 0 | 0 |
| D | `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool` | 164 | 0 | 0 | 0 |
| E | `npm run typecheck --prefix apps/admin -- --force` | 通過 | 0 | 不適用 | 0 |
| F | `npm run build --prefix apps/admin` | 通過 | 0 | 不適用 | 0 |
| G | `node --test --test-reporter=spec --test-name-pattern='pool' apps/admin/tests/foundation.test.mjs` | 16 | 0 | 0 | 0 |
| P | 下方共享頁面跨客戶探針 | 0 | 2 | 0 | 1 |

B、D 有 Starlette TestClient 的 httpx 棄用警告。F 主 JS 974.72 kB，Vite 提示超過 500 kB。未在本機執行瀏覽器、1440×900 截圖、實機鍵盤／讀屏、PostgreSQL 或外部整合。母卡的正式接線、資料持久化、權限工作階段與營運驗收仍待驗證。

## P　共享頁面切換客戶後收到舊釋出結果，待協調

A 客戶送出後切到 B。基準與程式 head 都重現以下兩項。專測 A11 測元件邊界，不能覆蓋父頁先執行的副作用。

1. 延遲 412 時，B 頁面的 `.action-error` 出現 A 的 `stale_version` 與追蹤碼 `old-a`。同一客戶時，父頁也只顯示 ActionError，時間軸未收到 conflict 狀態。
2. 延遲 201 時，預期 GET 維持 3 筆，實際變成 5 筆。父頁重設 Pool 分頁並多查 Pool 及 B 的時間軸。

[OwnershipTransfersScreen.release](../../../apps/admin/src/screens/operations.tsx#L251) 在 Promise 結束前自行執行 `setError`、`poolPagination.reset`、`reloadPool`、`reload`，攔截錯誤後也正常返回。時間軸只收到 state、onRelease 與 onReload。請共享檔唯一寫入者在這些副作用前比對目前客戶、工作階段、掛載及選取世代，讓呼叫端處理 412 與未知結果時能要求唯讀重查，再以 P 和 A 驗證。此檔超出本卡授權，尚未改動。

下列命令取用專測的同一套正式掛載工具，另執行本節兩個預期安全行為的斷言。

```bash
(
  cd tests/modules/ownership_pool || exit 1
  {
    sed '/^test(/,$d' ux5-release-lifecycle.test.mjs
    sed -n '/^```js$/,/^```$/p' ux5-release-lifecycle.md | sed '1d;$d'
  } | node --input-type=module
)
```

```js
for (const status of [412, 201]) {
  test(`UI-23 ignores a former customer's late POST ${status}`, async t => {
    const response = Promise.withResolvers();
    const { reads, posts } = await transfers(t, row => page([row]), response.promise);
    await choose(first);
    act(() => release().click());
    await choose(second);
    assert.match(main.textContent, /sales-b/);
    const before = [...reads];
    await act(async () => response.resolve(status === 201
      ? Response.json({ id: "entry-a" }, { status })
      : Response.json({ ...problem, status, code: "stale_version", correlation_id: "old-a" }, { status })));
    assert.equal(posts.length, 1);
    assert.match(main.textContent, /sales-b/);
    assert.equal(main.querySelector(".action-error")?.textContent, undefined);
    assert.deepEqual(reads, before);
  });
}
```
