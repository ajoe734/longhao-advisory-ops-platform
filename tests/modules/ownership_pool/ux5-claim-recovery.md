# UX5-ATTRIBUTION-DEV-2 公司名單認領原意圖與查原

本卡交給 Claude2 獨審，接回 [UX5-ATTRIBUTION 工作包](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 的 W01、UC-12-F 步驟 5、E03–E05 及 [S12.4](../../../docs/ux-v5/text/S12_4.txt) 認領衝突。範圍只有 [恢復核心](../../../apps/admin/src/features/ownership_pool/claimRecovery.ts)、[可重跑測試](ux5-claim-recovery.test.mjs) 和本表。**正式入口尚未接線，母卡、UC-12 全流程和外部驗收仍待完成。**

## 版本與交付邊界

- 分支 `codex/ux5-attribution-dev-2`，起點與同步後的 `origin/dev` 同為 `c80cd53d85c7afd5c504877590446c9b415e410b`。前一份[連點交付](ux5-claim-inflight.md)是 [PR #135](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/135)，候選 `bac91a63f370b1fdce9b861b905a0a39c5260a56`，合併 `df9eb85f46c35799d7e7b60aa29a60c7dc42f403`。本卡未改動該卡或母卡。
- 程式及測試 head 為 `d9b34b33edda3dd634d067991582d267268dbf53`。其後只新增本表。最終候選完整 SHA 見本卡 PR 與 handoff 的 `CANDIDATE_SHA`。交審前重跑下列 A–D，另查 `git diff --check c80cd53d85c7afd5c504877590446c9b415e410b HEAD`。合併 SHA 由 GitHub bus 另記。
- 沒有改 API、事件、資料表、共享 runtime 或畫面。M11 的 [資料表](../../../database/migrations/0001_domains.sql) 以 `(tenant_id, id)` 為 `ownership.pool_entry` 主鍵，`version` 是正整數。[one_current_assignment](../../../database/migrations/0003_business_guards.sql) 限制同租戶同客戶的有效指派。這次無 migration，回退可移除這三個新增檔。未執行 PostgreSQL、瀏覽器、正式 IdP、跨分頁持久化或外部整合驗收。

## 正式入口須如何接回

1. 現行 `/ownership/pool` 及帶 `?customer=` 的工作連結經 [CompanyPoolScreen → CompanyPoolContent.claim](../../../apps/admin/src/screens/operations.tsx) 和 [CompanyPoolWorkbench → PoolRow.submit](../../../apps/admin/src/features/ownership_pool/CompanyPoolWorkbench.tsx) 呼叫 [FetchM11Api.claimPoolCustomer](../../../apps/admin/src/features/ownership_pool/api.ts)。欄位為台北牆鐘時間，`available` 且有 `claim_pool_customer` 才能認領。既有鎖只涵蓋同次掛載、尚未結束的 Promise。回呼每次呼叫都產新鍵，`catch` 設定錯誤後正常返回，工作台無法分辨未知與已拒絕。**接線須替換這條產鍵及吞掉未知錯誤的路徑，所有入口使用同一份保存與恢復狀態，不能保留雙軌恢復。** 既有列鎖可用於送出中的顯示，不能用解除列鎖表示允許另送。
2. 在授權後用 `createClaimRecovery(source, entry, ports)` 固定來源與資料列。每次進入先 `inspect()`。新命令只由明確操作 `submit(datetimeLocal)` 建立。未知時顯示原版本與期限，停用另送，讓「查詢原筆」呼叫 `recover()`。即使名單已更新或該列從篩選結果消失也要保留原物件的查原入口。查無、逾時、拒絕查詢、收據不符、`idempotency_conflict` 都不能解除未知。禁止依現在的責任人、時間、金額或清單消失推斷成功。
3. `accepted` 後重新載入原案，`closed` 只防止舊畫面重送。`rejected` 僅在核對原命令的明確拒絕後允許人工改正。`conflict` 保留送出版本與期限，須重讀、比較、有更新的可認領版本且重新授權才可明確再送。`denied` 隱藏資料，`blocked` 停止操作並檢查保存，禁止把損壞或讀取失敗視作空白。畫面流程、比較操作與可及性仍由母卡驗證，見 [States](../../../docs/ux-v5/text/States.txt)。
4. 沿用 [runtime.idempotencyKey](../../../apps/admin/src/shell/runtime.ts)、M11 的 `isAllowed`、[PoolEntry / MaintenanceAssignment / ApiProblem](../../../apps/admin/src/features/ownership_pool/types.ts)。核讀 [MatchingScreen.readAttempt / replaceAttempt](../../../apps/admin/src/features/matching/MatchingScreen.tsx)、[People.envelope / restore](../../../apps/admin/src/features/people/api.ts) 及 [M09.restore](../../../apps/admin/src/features/legendflow_delivery/api.ts)，它們綁各自的操作或資料型別。此處沿用分身分保存、嚴格還原、比對舊值才替換的做法，沒有另改共享工具。

## 四個注入邊界及缺口

- `authorize` 必須同步給出當下已核實的本人、租戶、穩定身分選項與該物件的權限。來源須綁定實際送出用的工作階段，同一人不可靠切換別名取得另一份認領權。登入狀態不明、撤權、登出或正在重查時回傳 `null`。讀原收據與新認領分開授權，後者須確認本人仍具 sales 資格、當前版本、限制及接洽依據。現有 `DevIdentity` 沒有租戶欄位，不能只信畫面提供的 tenant 或 localStorage 選單。後端仍須對每次操作授權。
- `store` 按租戶、actor、身分選項、pool entry 隔離。只有確認不存在時才讀回 `null`，需要可靠的同步 `compareAndSet` 和寫後讀回。保存原命令包含客戶綁定、版本、強 ETag、期限、鍵及精確 JSON 字串，不保存授權憑證。SHA-256 檢查意外損壞，無法防止有寫入權限的人重算。測試使用跨控制器保留的 Map。正式儲存、跨分頁原子性、保留期限與資料遺失後的安全處置仍需接線驗證。
- `send` 對應 [OpenAPI claim_pool_customer](../../../api/openapi.yaml) 的 `POST /ownership/pool-entries/{pool_entry_id}/claim`，傳原 `Idempotency-Key`、`If-Match` 及原本文。本文只有 `salesperson_id`、`first_contact_due_at`、`reason_code=pool_claim`。適配器要保留實際 HTTP 結果，核對 201 的指派，區分 409 名單不可用、412 版本競爭、422 驗證失敗與 428 前提缺失。傳輸例外一律保留未知。
- **`lookup` 缺正式權威唯讀入口。** [M11Controller](../../../apps/api/src/modules/ownership_pool/http.py) 的名單與歷史查詢沒有原命令鍵和本文綁定。[OwnershipPoolService.claim_pool_customer / _run_command](../../../apps/api/src/modules/ownership_pool/service.py) 以租戶、actor、operation、key 查收據，指紋是 pool entry 和本文的 canonical hash，沒有原 If-Match 或逐位元組本文。重送 POST 命中時可回原結果，未命中會執行命令。不能用它冒充唯讀查原。正式適配器需要能驗證原身分、物件、鍵、原版及精確本文的權威證據，不能把查詢輸入自行貼到回傳結果上。無此能力時保持未知。本卡只在合成接收端額外索引送達的原命令與實際結果。

## 實跑證據

在 repo 根目錄使用 Node v22.23.5、npm 10.9.9、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0，沿用 admin 已安裝依賴與專案 Python 測試套件。A 透過 Vite 載入本次核心，Python 子行程以行程內 FastAPI TestClient、合成身分和記憶體 repository 操作 M11 並投遞事件，沒有啟動伺服器。422 前置驗證、查原索引、連線故障、授權與保存注入為合成邊界。A 出現 Starlette 的 httpx 棄用警告。

| 編號 | 命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | --- | --- | --- | --- | --- |
| A | `node --test tests/modules/ownership_pool/ux5-claim-recovery.test.mjs` | 14 | 0 | 0 | 0 |
| B | `node --test tests/modules/ownership_pool/ux5-claim-inflight.test.mjs` | 6 | 0 | 0 | 0 |
| C | `npm run typecheck --prefix apps/admin -- --force` | tsc -b 通過 | 0 | 不適用 | 0 |
| D | `python3 -m pytest -q -p no:cacheprovider tests/modules/ownership_pool` | 73 | 0 | 0 | 0 |

| 觸發或驗收 | 來源及修改位置 | 重現與結果 | 證據 | 限制 |
| --- | --- | --- | --- | --- |
| 接受後失聯、改期限、重試、重建 | `CompanyPoolContent.claim`、`commandFor / execute / restore` | 下方基準探針為 2 POST、2 鍵、2 本文。核心先保存，再送一次。改期、換版及重建後查詢仍用完全相同鍵、版本、期限和本文 | 基準 P 退出 1，A1、2、14 | P 對舊入口仍會失敗，A 只涵蓋新核心 |
| 查無、錯筆、明確拒絕、競爭 | `resultFor`、M11 `_cas` | 不符原命令或指派保持未知。明確拒絕可人工更正。即時受限 409，另一業務先取得後 412，兩者不自動改版送出 | A3–6、13、14 | 缺正式 lookup |
| 錯配錯誤碼或切換身分選項 | `resultFor`、`scope` | 下方 R 曾將 409 搭 stale_version 當成終態，同 actor 換選項也曾碰到舊保存。改按狀態及代碼配對，並在讀取前分隔身分選項 | R、A6–7 | 授權由合成介面注入 |
| 撤權、跨租戶、跨 actor、切換後晚回 | `authorized / execute` | 撤權時不讀取或重播，途中失權不揭露結果、不清原紀錄。另一租戶及 actor 只讀自己範圍，恢復授權後可查原 | A7–8、12–13，B4–5 | 待正式工作階段驗證 |
| 損壞、保存失敗、較早請求延遲 | `encode / restore / replace` | 讀寫失敗、假寫入或資料被修改均不另送。終態寫入失敗可查原，晚回不覆寫較新結果 | A2、9–11 | 只驗注入的原子保存 |
| 認領副作用唯一且無成交或獎金 | M11 `Assignment.to_api / _emit_assignment_changed`，測試 `snapshot` | 成功原筆新增指派 1、有效指派 1、指派事件 1。M10 conversions 及 M12 entries、runs、payout_lines 均 0 | A1–2、4–5、14，D | 合成資料及記憶體狀態 |
| 同候選獨立審查、完整 CI 與母卡 | Claude2、GitHub bus、本卡 PR | 交審時待驗。Claude2 認證恢復後須就同候選獨審並重跑完整 CI。不可自審或合併 | PR、handoff | 本機結果不抵正式入口或 UC-12 驗收 |

### R　開發中兩個反例

前一檢查點 `0c1fa06fb45fd52fa8d532b9655073ef9f3c0a04` 原 12 案通過。Owner 補上負向斷言後，`6272390cd29381f83656812137a065e7b510ec2c` 的 `node --test --test-name-pattern='lookup failure|logout' tests/modules/ownership_pool/ux5-claim-recovery.test.mjs` 為 0 通過、2 失敗、0 略過，退出 1。`954f27a34957178c25527666c54558bba4367f4c` 以 `node --test --test-name-pattern='lookup failure|logout|M11 409|M11 412' tests/modules/ownership_pool/ux5-claim-recovery.test.mjs` 重跑及驗相鄰行為，4 通過、0 失敗、0 略過，退出 0。均為開發檢查點，尚無獨審退修。

### P　舊入口最小重現

在上述 base 實跑，使用 B 的掛載工具與真正的 `CompanyPoolScreen`。合成 fetch 接受第一筆後拋錯，第二筆回 412。結果 `POST/key/body 2 2 2`，預期只送一次的斷言失敗，0 通過、1 失敗、0 略過，退出 1。待母卡接線後須在正式入口重新驗證。

```bash
(
cd tests/modules/ownership_pool || exit 1
{
  sed '/^test("two clicks/,$d' ux5-claim-inflight.test.mjs
  cat <<'JS'
test("lost response must not mint another claim", async t => {
  const app = rootFor(t), accepted = new Map(), posts = [];
  const fetcher = async (url, init) => {
    if (init.method !== "POST") return Response.json({ items: [first], next_cursor: null });
    const key = new Headers(init.headers).get("Idempotency-Key");
    posts.push([key, init.body]);
    if (!accepted.size) {
      accepted.set(key, init.body);
      throw new TypeError("response lost");
    }
    return Response.json({ code: "stale_version", status: 412 }, { status: 412 });
  };
  await act(async () => app.render(createElement(CompanyPoolScreen, {
    path: "/ownership/pool", template: "/ownership/pool", fetcher,
    identity: { actor_id: "sales-a", roles: ["sales"] },
  })));
  for (const value of [due, later]) {
    row().change(value);
    await act(async () => row().button.click());
  }
  assert.equal(accepted.size, 1);
  console.log("POST/key/body", posts.length, ...[0, 1].map(i => new Set(posts.map(p => p[i])).size));
  assert.equal(posts.length, 1);
});
JS
} | node --input-type=module
)
```
