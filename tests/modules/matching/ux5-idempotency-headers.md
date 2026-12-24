# UX5-MATCH-DEV-7｜員工評估與會員選擇只接受一個冪等鍵

接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 W01 版本衝突與 W05 原請求恢復，對應 UC-03-A 和 [UAT-M03-014、015](../../../qa/test-catalog.json) 的命令部分。首輪無前次退修。保留 [DEV-5 的 If-Match 檢查](ux5-http-preconditions.md) 與 [DEV-6 的評估快照](ux5-validity-snapshot.md)。

## 版本與範圍

- `codex/ux5-match-dev-7` 開工時從 `486551f6cbcbf2e9f0916309c412581778b88d5f` 快轉到 `origin/dev` 基準 `ee650b9dbf4e891dd0e520d10ee990c2a5d7547b`。已確認 DEV-6 合併 `aca12d3889ba69d48453782b4911bcf1af4f9fd4` 為祖先。
- 重現版本 `16db43200da479c7f27cf027ab29bf76ff50bbd3` 只增加[專測](test_ux5_idempotency_headers.py)。修正版 `7ab3ef4b28ddc140b7ebb758f76873587d0181a0` 只改 [matching/http.py](../../../apps/api/src/modules/matching/http.py) 的 `_command`。其後只新增本證據檔。本檔所在提交為本輪候選，完整 SHA 記於 PR 本文及 Supervisor handoff 的 `candidate_sha`，交接時比對本機、遠端分支與 PR head。合併 SHA 另記。
- [OpenAPI](../../../api/openapi.yaml) 的兩個 POST 均引用 `IdempotencyKey` 和 `IfMatch`。移除取第一欄的 `headers.get`，改在原始欄位中忽略名稱大小寫計數。必須恰好一欄，完整值限 8 至 128 個 ASCII 英數字或 `._:-`。通過後才解碼，保留值的大小寫，拒絕時沿用 422 `matching_invalid_idempotency_key`。未加相容開關，未改共用契約、事件、UI、授權或儲存結構。

| 正式命令與角色 | 呼叫端與身分來源 |
|---|---|
| `evaluate_portfolio_matching` → `evaluate_matching`，POST `/api/v1/customers/{customer_id}/portfolio-matching/evaluations` | [MatchingScreen](../../../apps/admin/src/features/matching/MatchingScreen.tsx) 送一個 `request.key` 和原工作區版本，重試沿用原請求。伺服器核對 `suitability_reviewer`，租戶來自驗證身分，客戶來自路徑。 |
| `choose_member_portfolio_matching` → `member_choice`，POST `/api/v1/member/portfolio-matching/selection` | [Checkout.chooseModels](../../../apps/admin/src/features/subscriptions/Checkout.tsx) 將單鍵與讀取的 ETag 交給 [request](../../../apps/admin/src/features/subscriptions/api.ts) 用 `Headers.set` 送出。[M03 的 _context_resolver](../../../apps/api/src/modules/kyc_suitability/plugin.py) 由已驗證身分映射本人客戶，路由要求 `member`。 |

## 重現與驗收

沿用 [QA scenario](../../../qa/test_ux_v4_matching.py) 與 [preconditions](test_ux5_http_preconditions.py) 的資料準備方式。員工對尚無工作區的客戶送 `evaluate`，會員在 `world.tick()` 完成自動重評後選 `model-a`。TestClient 在程序內走正式路由，逐欄比對送出的標頭。拒絕案例以 `wraps` 計數並轉呼叫原方法，保留實際交易行為。[MatchingService._command](../../../apps/api/src/modules/matching/service.py) 在交易內依 `(actor_id, mode, key)` 查收據，先查收據才比對版本。

每次預期於路由拒絕時，均核對沒有 ETag 或重播標頭、`staff_command` 或 `member_command` 及服務的 `_command` 呼叫各為零，並比對 [M03 repository.snapshot()](../../../apps/api/src/modules/kyc_suitability/repository.py) 全部內容，含所有工作區、評次、交接、活動、收據、audit 與 outbox。

| 專測與觸發情境 | 兩個正式入口的實測結果 |
|---|---|
| `test_duplicate_fields_cannot_commit_or_consume_a_key` | 修前同鍵兩欄均回 200，重播旗標為 false，命令與交易入口各進入一次，快照改變。修後同值、異值、欄名大小寫混用、合法與空值兩種順序及三欄均回 422。接著用原鍵單欄首次提交成功。 |
| `test_ambiguous_fields_cannot_replay_an_existing_receipt` | 修前已提交的鍵夾帶另一欄異鍵回 200，重播旗標為 true，命令與交易入口各進入一次，即使快照未變仍回傳原收據。修後無論原鍵在前或後、重複同鍵、夾帶空值或單欄逗號清單均回 422，之後合法單鍵仍可重播。 |
| `test_missing_empty_combined_and_malformed_keys` | 修前後缺欄、單一空欄、空白、7 或 129 字元、前後空格、斜線及單欄逗號清單均回 422。 |
| `test_identity_and_version_checks_keep_their_precedence` | 帶兩鍵且未登入回 401，角色互換回 403。已授權但兩鍵並缺少版本時，修前回 428，修後先拒絕歧義鍵並回 422。合法單鍵時缺版本仍回 428，兩欄版本回 422 `matching_invalid_version`。 |
| `test_one_key_commits_once_and_preserves_replay_and_conflicts` | 修前後 8、128 字元單鍵均首次 200，版本加一，員工增加一次評估或會員增加一次交接。精確鍵值的收據與本文一致，新增一筆稽核和一筆 `portfolio_matching.action_recorded`，核對操作者、客戶與 correlation ID。原鍵原版重播 200，旗標為 true，本文與 ETag 相同。同鍵換內容回 409，僅改鍵值大小寫並沿用舊版回 412。每次重播及衝突後全快照均等於提交後。 |
| 同候選獨立審查與 CI | Supervisor release 的 `show`、`list --status in_progress`、`validate_task_eligibility` 及 `task_is_dispatch_eligible_for_agent` 確認開工時只有本卡在製，Codex 與 Antigravity2 的角色資格均通過。Antigravity2 唯讀獨審及 GitHub bus 的 CI、合併結果由候選流程記錄。 |

## 實跑與重跑

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5。每次 pytest 各有一則 Starlette TestClient 使用 httpx 的棄用警告。模組回歸已含 12 個專測，與 QA、Node 合計 86 個通過、0 個失敗、0 個略過。

| 版本 | 命令 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| 重現版本 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching/test_ux5_idempotency_headers.py` | 1 | 6 / 6 / 0 |
| 修正版 | 同上 | 0 | 12 / 0 / 0 |
| 修正版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching` | 0 | 37 / 0 / 0 |
| 修正版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short qa/test_ux_v4_matching.py` | 0 | 8 / 0 / 0 |
| 修正版 | `node --test tests/modules/matching/*.test.mjs` | 0 | 41 / 0 / 0 |
| 修正版 | `python3 -B scripts/validate_contracts.py` | 0 | 14 模組、240 操作、407 schemas、64 事件契約，正例 447、反例 475，無略過 |
| 修正版 | `git diff --check ee650b9dbf4e891dd0e520d10ee990c2a5d7547b...HEAD` | 0 | 無空白錯誤 |

<details>
<summary>補充檢查原始 ASGI 欄位名稱與非 ASCII 值（修正版退出 0，4 通過、0 失敗、0 略過）</summary>

TestClient 會將欄名轉成小寫。以下另用 Starlette Request 直接傳入大小寫不同的原始欄名，驗證同一個 HTTP 解析函式。此檢查只涵蓋解析，業務交易由上表專測驗證。

```bash
PYTHONPATH=.:apps/api/src python3 -B - <<'PY'
import asyncio
from starlette.requests import Request
from longhao_platform.types import PlatformError
from modules.matching.http import _command

async def body():
    return {"type": "http.request", "body": b'{"action":"evaluate"}'}

async def probe():
    a = (b"idempotency-key", b"Az0._:-9")
    b = (b"IDEMPOTENCY-Key", b"other-key")
    for fields in ([b], [a, b], [b, a], [(a[0], b"invalid-\xff")]):
        request = Request({"type": "http", "headers": [(b"if-match", b'"1"'), *fields]}, body)
        try:
            result = await _command(request)
        except PlatformError as error:
            assert fields != [b] and (error.status, error.code) == (422, "matching_invalid_idempotency_key")
        else:
            assert fields == [b] and result == ("other-key", 1, {"action": "evaluate"})
    print("4 raw ASGI cases passed")
asyncio.run(probe())
PY
```

</details>

## 尚待驗收

身分、公司核定、Profile、目錄、M03 記憶體儲存及 Node 的 jsdom 與 HTTP 回應為合成環境。未修改共用契約、外部專案或資料表，無 migration 或回填。本機未啟動伺服器、瀏覽器或 Docker，未驗 PostgreSQL 或真實供應商。正式來源、持久化及政策核定仍待整合。母卡保留 UX5-FOUNDATION 相依、完整 UC-03、S03.1 與 S03.2 桌面畫面和營運驗收，含 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。本卡未改母卡或其候選。
