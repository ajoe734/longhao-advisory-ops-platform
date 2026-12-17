# UX5-MATCH-DEV-5｜Matching 命令只接受一個版本

本卡接回 [UX5-MATCH 工作包](../../../project/ux-v5-workpackets/UX5-MATCH.md) W01 的版本競爭與 W05 的原鍵恢復，涵蓋 UC-03-A 評估與會員選擇。沿用 #129 的[原筆查核](test_ux5_evaluation_recovery.py)、#173 的[整頁重載](ux5-document-reload-recovery.md)、#183 的[釐清抽屜](ux5-clarification-drawer.md)與 #238 的[否決有效期](ux5-denial-validity.md)。首輪無退修。母卡與其候選未改動。

## 版本與寫入邊界

- 分支 `codex/ux5-match-dev-5` 與 `origin/dev` 同步時的基準為 `9a1f97955799fc0d82d568ff1028f6b349586565`，已含 `93affcb7a20f410179899dae0ab5f45604817d9a`。
- 測試與產品 head 為 `676f9e9bf71d3b78e89f6b9c83869e631c455d9d`。其後只新增本檔。最終候選完整 SHA 見 PR 本文與 Supervisor handoff，須與遠端分支及 PR head 一致。合併 SHA 另記。
- [http.py](../../../apps/api/src/modules/matching/http.py) 的 `_command` 改以 `headers.getlist("If-Match")` 讀全欄位，先核對數量再檢查整個值。保留原本雙引號內 1 至 18 位正整數的限制。移除只讀第一欄的路徑。所有動作都在進入 [MatchingService._command](../../../apps/api/src/modules/matching/service.py) 查收據及比對工作區版本前完成檢查。
- [OpenAPI](../../../api/openapi.yaml) 的兩個命令都要求強 ETag。`MatchingScreen.tsx` 送出原請求的工作區版本，`Checkout.tsx` 的 `chooseModels` 經 `subscriptions/api.ts` 帶回讀取的 ETag。未變更授權、冪等鍵、評估規則、HTTP 或事件 schema、UI、資料庫與外部專案。無 migration 或回填。

## 正式入口實測

[專測](test_ux5_http_preconditions.py) 沿用 [QA 的 scenario](../../../qa/test_ux_v4_matching.py)。FastAPI TestClient 在程序內走正式 app 與 [M03 註冊的 router](../../../apps/api/src/modules/kyc_suitability/plugin.py)。以欄位對清單保留重複標頭。身分、公司核定、Profile、目錄與記憶體儲存為合成環境，未替換版本解析、授權、命令或交易。

| 呼叫端與條件 | 基準版的兩欄請求 | 修正後的同一請求 |
|---|---|---|
| `suitability_reviewer` 經 `evaluate_matching` 對路徑客戶 POST `/api/v1/customers/{customer_id}/portfolio-matching/evaluations`，動作 `evaluate`，版本 `"1"` 和 `"99"` | 200。從無工作區變成版本 2，評次 0→1，收據 0→1，M03 稽核 11→12，outbox 3→4 | 422。仍無工作區，稽核 11，outbox 3 |
| 本人 `member-a` 經 `member_choice` POST `/api/v1/member/portfolio-matching/selection` 選擇 `model-a`，版本 `"3"` 和 `"99"` | 200。版本 3→4，既有評次 2，交接 0→1，收據 0→1，M03 稽核 13→14，outbox 4→5 | 422。版本 3，評次 2，交接與收據均 0，稽核 13，outbox 4 |

兩列各先以同鍵送單欄逗號清單，修前修後皆 422 且無增寫。員工使用尚無評估的合成客戶乙，會員使用已有合資格候選的合成客戶甲。合成中介層在 POST 後執行 `world.tick()`，會員案例先完成來源變動觸發的自動重評，再取基準快照。

| 驗收與觸發 | 修前 → 修後及讀回證據 |
|---|---|
| `test_rejects_ambiguous_or_missing_version_without_writes`，兩入口各 15 組輸入 | 同版重複由 200 改 422。修後異版正反順序、空值夾帶有效值、單欄同版或異版清單、萬用字元、弱標籤、無引號、零、前導零與過長數字均回 422 `matching_invalid_version`。缺欄及唯一空欄維持 428 `matching_version_required`。每次拒絕比對 repository 的完整 `matching_workspaces`（含評次、選擇、活動與收據）、`audit_events` 和 `outbox`，各項差異均為零。 |
| `test_one_version_commits_once_replays_and_rejects_competing_key`，兩入口 | 合法單值首次 200，版本加一，僅新增一次評估或交接，各有一筆新收據、稽核和 outbox。同鍵原版重播 200，`Idempotency-Replayed: true`、本文與 ETag 相同。異鍵持舊版維持 412 `matching_version_conflict`。同鍵同時帶原版及新版由 200 改 422，不回傳重播標頭。重播及拒絕後 M03 全快照等於首次提交後。 |
| 同候選獨立審查、CI 與合併 | Antigravity2 僅獨審。由 Supervisor 與 GitHub bus 依同一候選記錄，本文僅記本機結果。 |

## 驗證紀錄

Python 3.12.3、pytest 9.2.0、Node 22.23.5。每次 pytest 各有一則 Starlette TestClient 使用 httpx 的棄用警告。專測包含在模組測試內，不重複計數。

| 版本 | 命令 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| 只加反例 `ea46ecb4752c3e89cb42189bfee4f55f5f622cda` | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching/test_ux5_http_preconditions.py` | 1 | 2 / 2 / 0，兩入口同版重複均實得 200 |
| 再加歧義重播反例 `d2e02189c900c6e7e91a72c5337700df7a2a25c7` | 同上 | 1 | 0 / 4 / 0，兩入口同版重複與異版重播均實得 200 |
| 產品與測試 head | 同上 | 0 | 4 / 0 / 0 |
| 同版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching` | 0 | 19 / 0 / 0 |
| 同版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short qa/test_ux_v4_matching.py` | 0 | 8 / 0 / 0 |
| 同版 | `node --test tests/modules/matching/*.test.mjs` | 0 | 41 / 0 / 0 |
| 同版 | `git diff --check 9a1f97955799fc0d82d568ff1028f6b349586565...HEAD` | 0 | 無空白錯誤 |

<details>
<summary>重跑上表異版寫入探針（基準版與產品 head 各退出 0，HTTP 結果見表）</summary>

在各版本的獨立 checkout 根目錄執行。輸出依序為工作區版本、評次、交接、收據、M03 稽核與 outbox 的數量。探針只列印觀測值，斷言由專測執行。

```bash
PYTHONPATH=.:apps/api/src python3 -B - <<'PY'
from datetime import datetime, timezone
from qa.test_ux_v4_matching import (
    MEMBER, REVIEWER, auth, authority, catalog, ready_profile, scenario, staff_path,
)

def counts(world, customer):
    state = world.modules["M03"].repository.snapshot()
    w = state.matching_workspaces.get((world.tenant_id, customer["customer_id"]))
    return (w.version if w else None, len(w.runs) if w else 0, len(w.handoffs) if w else 0,
            len(w.receipts) if w else 0, len(state.audit_events), len(state.outbox))

for role in ("staff", "member"):
    fixture = scenario.__wrapped__(authority.__wrapped__())
    client, world, summary = next(fixture)
    first, second = summary["customers"]
    if role == "staff":
        customer, path, route, actor = second, staff_path(second), "/evaluations", REVIEWER
        payload = {"action": "evaluate"}
    else:
        ready_profile(client, world, first)
        world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
        world.tick()
        customer, path, route, actor = first, MEMBER, "/selection", "member-a"
        payload = {"action": "select", "portfolio_refs": ["model-a"]}
    view = client.get(path, headers=auth(actor))
    etag = view.headers["ETag"]
    print(role, view.status_code, etag, counts(world, customer))
    for versions in [(f'{etag}, "99"',), (etag, '"99"')]:
        headers = [*auth(actor).items(), ("Idempotency-Key", "matching-version")]
        headers.extend(("If-Match", tag) for tag in versions)
        response = client.post(path + route, headers=headers, json=payload)
        print(role, versions, response.status_code, response.json().get("code"), counts(world, customer))
    fixture.close()
PY
```

</details>

## 合併後接回

將同版審查、CI 和合併結果接回 UX5-MATCH 的版本比較、重播與恢復證據。Node 回歸使用 jsdom 與合成 HTTP。未啟動開發伺服器、瀏覽器或 Docker，未實跑 PostgreSQL 或外部服務。完整 UC-03、正式 Profile 來源與政策核定、FOUNDATION、1440×900 桌面及外部驗收由母卡保留，含 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
