# UX5-ATTRIBUTION-DEV 公司名單認領連點驗證

本增量接回 `UX5-ATTRIBUTION` 的 UC-12-F 步驟 05、例外 3–5 及 S12.4「認領衝突／服務資料更新」。原卡的依賴、候選與外部驗收維持原狀。只修改 [CompanyPoolWorkbench.tsx](../../../apps/admin/src/features/ownership_pool/CompanyPoolWorkbench.tsx)、[互動回歸](ux5-claim-inflight.test.mjs) 與本表。

## 版本與正式入口

- 分支 `codex/ux5-attribution-dev`，同步 `origin/dev` 的 base 為 `e30995121f12a34a587e9f1f2928d035939f2f3d`。重現測試提交 `5a6a4b5bf11b0b2a7242677d6905ff968f43569a` 保留原始元件。
- 首次防重入修正 `e06ad7186e0b6604c9e57a124844fbecff981d4d`。補上同版草稿與正式入口測試的程式及測試 head 為 `df9df068700bfa1fc616461df327b035db81fe70`。其後只加入本表。最終候選完整 SHA 與同版重跑結果見本卡 PR 及 handoff 的 `CANDIDATE_SHA`，不以 checkpoint 代替獨審。
- 依據為 [M11](../../../docs/modules/M11-ownership_pool.md)、[UC-12-F](../../../docs/ux-v5/text/UC_12.txt#L292)、[S12.4](../../../docs/ux-v5/text/S12_4.txt)、[States](../../../docs/ux-v5/text/States.txt) 與 [UI-22](../../../docs/10-ui-ux.md)。保留既有表格、原生控制項及樣式，處理狀態使用文字與 `role="status"`，沒有新增視覺參數。
- `apps/admin/src/registry.json` 的 `/ownership/pool` → `screens/index.ts` 的 UI-22 → [operations.tsx](../../../apps/admin/src/screens/operations.tsx#L149) 的 `CompanyPoolScreen`、`CompanyPoolContent` → `CompanyPoolWorkbench`、`PoolRow.submit` → 同工作台按租戶及名單 ID 同步上鎖 → 既有 `CompanyPoolContent.claim` → [FetchM11Api.claimPoolCustomer](../../../apps/admin/src/features/ownership_pool/api.ts)。只保留原列的認領按鈕。唯一正式呼叫端符合 `Promise<void>`，未修改 `operations.tsx`。
- `claim` 等待 API，成功會重讀，失敗由 `ActionError` 顯示，兩者都可能正常結束 Promise。元件只解除本次鎖定，依最新資料判斷能否操作。伺服器仍由 [M11Controller](../../../apps/api/src/modules/ownership_pool/http.py) 轉 [OwnershipPoolService.claim_pool_customer](../../../apps/api/src/modules/ownership_pool/service.py#L499)，依可信任身分、本人、即時限制、`_cas` 與冪等鍵判斷。
- [PoolEntry](../../../apps/admin/src/features/ownership_pool/types.ts) 的 `state` 為 `available / claimed / suppressed`。對照 `database/migrations/0001_domains.sql` 的 `ownership.pool_entry` 複合主鍵 (tenant_id, id) 與正整數 version、`0002_isolation_indexes.sql` 的租戶隔離及版本觸發器、`0003_business_guards.sql` 的 `one_current_assignment`。本次無 migration、API、事件或設定變更，回退只需還原 UI 變更。未在本機驗證 PostgreSQL。

## 逐項追蹤

| 觸發情境與驗收 | 修改或核對位置 | 舊版重現與修正結果 | 命令與證據 | 邊界 |
| --- | --- | --- | --- | --- |
| 同列快速連點 | `PoolRow.submit`、工作台 `active` 與 `pending` | 基線未完成 Promise 同一批兩次 click 造成 2 次呼叫，預期 1，退出 1。首次修正後 1 次，處理中再次點擊仍為 1 | A 第 1 案與第 6 案 | 單一掛載的工作台 |
| 保留對象、期限與送出版本 | `entryKey`、`PendingClaim`、`PoolRow` | 兩列各送一次。鎖定期間不能改期限。重排、列移除再出現、同筆換版均不重送。換版後須重新填寫 | A 第 1、2、6 案 | 不會將草稿自動套到新版 |
| 另一列成功後重讀，原列再收到 412 | `PoolRow` 同客戶同版的期限初值 | 首次修正上跑 A 第 6 案新增斷言，實際空字串，預期 `2027-01-02T10:30`，退出 1。補正後保留草稿與原 412 錯誤，無追加 POST | A 第 6 案、D | 完整衝突比較和重查由原卡接回 |
| 拒絕、撤權、受限與卸載 | `claimable`、`editable`、清理及 finally | 拒絕不顯示成功或原始錯誤，保留輸入供人工修正。撤權後不解鎖。受限、已領、過期及衝突不可送。卸載後舊拒絕不影響新畫面 | A 第 3–5 案、D、E、F | 不推斷認領、付款或成交成功 |
| 不建立獎金或成交歸屬 | `Assignment.to_api`、`_emit_assignment_changed`，M11-003/004/009/010 | 主管與代領各 403，受限 409。本人 201 且 `commission_entitlement_granted=false`。另一人持舊版 412，改用新版仍 409。有效指派及新增指派事件各 1，成交、計獎、付款列均 0 | B、E、F | 行程內合成提供者與記憶體資料庫 |
| 同候選回歸、建置、獨審及 CI | 下列 A–F，PR 指向 dev | 本機結果如下。Claude 獨審及正常 CI 待候選流程記錄 | PR、handoff 與 GitHub bus | 未宣告合併或原卡驗收 |
| 失聯後查原筆 | 原卡 UC-12-F、States 結果未知 | **本增量未證明**。現有回呼攔截 HTTP 錯誤，無原請求查詢結果供元件判斷 | 未執行 | 交回 UX5-ATTRIBUTION |
| 跨入口恢復 | 原卡工作清單與公司名單 | **本增量未證明**。工作台卸載後清除本機鎖，沒有跨入口共用紀錄 | 未執行 | 交回 UX5-ATTRIBUTION |

## 可重跑檢查

在 repo 根目錄使用 Node v22.23.5、npm 10.9.9、Python 3.12.3、pytest 9.2.0。先執行 `npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund --no-package-lock --prefer-offline`。測試以 admin 的 `package.json` 解析 Vite、React、React DOM 與 jsdom。A 前五案控制 callback，第六案實掛正式畫面並只替換 fetcher。D 使用建置後 App。E、F 使用 FastAPI TestClient，不開網路服務。

| 編號 | 命令 | 本機結果 |
| --- | --- | --- |
| A | `node --test tests/modules/ownership_pool/ux5-claim-inflight.test.mjs` | 6 通過，退出 0 |
| B | `python3 -m pytest tests/modules/ownership_pool -q` | 73 通過，退出 0 |
| C | `npm run build --prefix apps/admin` | tsc -b、Vite 通過，退出 0。主 JS 742.41 kB，超過 500 kB 警告 |
| D | `node --test --test-name-pattern='pool' apps/admin/tests/foundation.test.mjs` | 公司名單相關 16 通過，退出 0 |
| E | `PYTHONPATH=.:apps/api/src python3 -m pytest -q qa/test_ux_v5_foundation.py::test_pool_customer_across_authorized_pages` | 1 通過，退出 0。Starlette TestClient 的 httpx 棄用警告 |
| F | 下方正式 HTTP 負向探針 | 6 個預期 HTTP 結果及事件與資料斷言通過，退出 0。同 E 警告 |

未執行瀏覽器、截圖、實機讀屏、真實外部串接或付款。VM 限制禁止啟動測試服務及 Compose。此處僅驗證合成情境，沒有變更正式政策或啟用任何外部服務。

### F　正式 HTTP 負向探針

每次透過 `Seeder.call` 帶入不同的冪等鍵。先用合成身分建立公司名單，再用相同版本依序送出兩名業務的請求，核對版本競爭。逐次投遞 outbox，唯讀檢查 M10 與 M12。以下命令執行本表內唯一的 Python 區塊。

```bash
sed -n '/^```python$/,/^```$/p' tests/modules/ownership_pool/ux5-claim-inflight.md | sed '1d;$d' | env -u LONGHAO_M10_STATE_PATH LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=.:apps/api/src python3 -
```

```python
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, assign_owner
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.ports import VerifiedIdentity

runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
with TestClient(create_app(runtime)) as client:
    s = Seeder(client, existing_world(runtime))
    policies = "/ownership/company-pool-policies"
    draft = s.call("sales-supervisor", "POST", policies, {"lapse_days": 7, "departure_immediate": True})
    s.call("sales-supervisor-2", "POST", f"{policies}/{draft.body['id']}/approval",
           {"decision": "approve"}, etag=draft.etag)
    name = "合成認領測試"
    proof = s.asset(name)
    s.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
        "legendflow", "synthetic:claim", "https://legendflow.example.invalid", "longhao-ops",
        s.now, s.now + timedelta(days=30), "aal2", name, "claim@example.invalid", "+886900000001"))
    customer = s.call("cms-operator", "POST", "/customers", {
        "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id,
        "display_name": name, "marketing_source_ref": "campaign:synthetic-2026q4",
    }).body["id"]
    owner = assign_owner(s, customer, "sales-2")
    s.call("sales-supervisor", "POST", f"/ownership/assignments/{owner}/release",
           {"reason_code": "handoff"}, etag='"1"', expect=(201,))
    s.world.relay()
    def snapshot(module):
        return s.world.modules[module].repository.snapshot()
    def check_zero():
        s.world.relay()
        assert not s.world.failures
        commissions = snapshot("M12")
        assert not snapshot("M10").conversions
        assert not commissions.entries and not commissions.runs and not commissions.payout_lines
    check_zero()
    entry, = s.call("sales", "GET", "/ownership/company-pool").body["items"]
    assert entry["customer_id"] == customer and entry["allowed_actions"] == ["claim_pool_customer"]
    path = f"/ownership/pool-entries/{entry['id']}/claim"
    v = entry["version"]
    due = "2027-01-02T10:30:00+08:00"
    def claim(actor, status, version=v, target=None):
        body = {"salesperson_id": s.actor(target or actor), "first_contact_due_at": due, "reason_code": "pool_claim"}
        result = s.call(actor, "POST", path, body, etag=f'"{version}"', expect=(status,)).body
        print(actor, version, status, result.get("code", "created"))
        check_zero()
        return result
    before = snapshot("M11")
    assert claim("sales-supervisor", 403)["code"] == "forbidden"
    assert claim("sales", 403, target="sales-2")["code"] == "claim_requires_self"
    restrictions = s.service("M11", "restriction")
    restrictions.restrict(entry["tenant_id"], customer)
    assert claim("sales", 409)["code"] == "pool_entry_not_available"
    restrictions.clear(entry["tenant_id"], customer)
    assert snapshot("M11").outbox == before.outbox
    winner = claim("sales", 201)
    assert winner["commission_entitlement_granted"] is False and winner["source_pool_entry_id"] == entry["id"]
    stale = claim("sales-2", 412)
    assert stale["code"] == "stale_version" and stale["current_version"] == v + 1
    assert claim("sales-2", 409, v + 1)["code"] == "pool_entry_not_available"
    end = snapshot("M11")
    active, = [a for a in end.assignments.values() if a.customer_id == customer and a.valid_until is None]
    assert active.id == winner["id"] and active.owner_actor_id == s.actor("sales")
    stored = end.pool_entries[entry["tenant_id"], entry["id"]]
    assert stored.version == v + 1 and stored.first_contact_due_at == datetime.fromisoformat(due)
    change, = [event for key, event in end.outbox.items() if key not in before.outbox]
    assert change.event_type == "ownership.assignment_changed" and change.aggregate_id == active.id
    audit = [a for a in end.audit_events if a.action == "m11.claim_pool_customer"]
    assert sum(a.result == "succeeded" for a in audit) == 1
    assert any(a.reason_code == "stale_version" and a.correlation_id == stale["correlation_id"] for a in audit)
    print("active=1 assignment_changed=1 conversions=0 commission_entries=0 runs=0 payout_lines=0")
```
