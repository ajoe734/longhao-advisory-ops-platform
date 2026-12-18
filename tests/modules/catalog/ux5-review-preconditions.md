# UX5-CATALOG-DEV-7｜型錄審查的 If-Match 版本前提

接回 [UX5-CATALOG 工作包](../../../project/ux-v5-workpackets/UX5-CATALOG.md) 的 UC-02-A／B／C。S02.1 選定來源後，S02.2 提交核對、退修、核准或暫停時，審查命令只能指向一個明確版本。原卡、原候選、UX5-FOUNDATION、桌面與外部驗收均保留。

## 範圍與版本

分支 `codex/ux5-catalog-dev-7`。開工前以 Supervisor 的 `show`、`list` 及執行中 worker 核對，三個檔案只由本卡的 Codex owner 寫入。Antigravity2 僅負責獨審，既有 MATCH 審查保持原排程。開工時無同名遠端分支、PR、候選或退修。

| 代號 | 完整 SHA | 用途 |
| --- | --- | --- |
| B | `6a6f71664f8b0b8f635af701a18ff415819c7d3f` | 初始 `origin/dev`。以 `git merge-base --is-ancestor` 確認含型錄 #137、#170、#216、#219、#223、#226 |
| R | `7e5a81362b092f88843dbad532bbb8caf58eb69b` | 首筆提交，只新增三個失敗案例，產品碼同 B |
| F | `6cee4793077520c71eb06523c12cbbc0e61826da` | 只改 [catalog/http.py](../../../apps/api/src/modules/catalog/http.py)，原三案轉綠 |
| T | `09645f9ee87114734f9c1342dad233fbbccda3c7` | 加驗請求格式、提交、重播及拒絕稽核 |
| H | `6116054a2f82baa84d37af556e8705bb69d9261e` | [專測](test_ux5_review_preconditions.py) 加入同鍵換人、換租戶與撤權，共 10 例 |
| D | `5632b5f60b37695d8c99fd7fdc1728d921b5273d` | 同步基準。#245 更新共用 App 建置會載入的更正工作頁 |
| V | `313a2e6c888b82f705673196406af6b4bdb540e6` | 核對無已發布分支、PR 或候選後，H 以 `git merge origin/dev` 接入 D，無解衝突變更。V 為同步後實測 head |

V 與 H 的型錄程式、測試相同。V 後只增加本文件。最終候選的完整 SHA 見本卡 handoff 的 `CANDIDATE_SHA` 與 PR 本文、head。可用 `git diff --name-status 5632b5f60b37695d8c99fd7fdc1728d921b5273d...HEAD` 核對三個檔案。

## 正式呼叫與資料邊界

- [PortfolioCatalogScreen.review](../../../apps/admin/src/screens/catalog.tsx) 將選定的 `record.version` 加上雙引號。[FetchCatalogApi.review](../../../apps/admin/src/features/catalog/api.ts) 送出 `POST /api/v1/catalog/portfolios/{portfolio_id}/reviews`，包含 `If-Match`、`Idempotency-Key` 及審查動作、理由與證據。412 沿用原畫面的讀回與重新核對流程。
- [IfMatch 產生器](../../../api/build_contracts.py) 與 [OpenAPI](../../../api/openapi.yaml) 要求 `^"[1-9][0-9]*"$`。[M05 register](../../../apps/api/src/modules/pantheon_intake/plugin.py) 掛載 `create_fastapi_router`。身分仍由受信任的 resolver 先解析。路由將 Starlette Headers 直接傳到 `CatalogController.handle`，由 `.items()` 逐欄保留同名值，忽略欄名大小寫。只有 `review_portfolio_catalog` 在 `_dispatch` 呼叫單一 `_if_match`，先核數量與完整字串，再轉整數。未提供時傳回 `None`，保留服務層授權及 428 的次序。
- [PortfolioCatalogService.review](../../../apps/api/src/modules/catalog/service.py) 仍先檢查員工資格、前提及本文，再按租戶、人員、操作與紀錄、鍵查回執，核對本文摘要。未重播才查版本和 `_transition`。沿用 [CatalogRepository.atomic](../../../apps/api/src/modules/catalog/repository.py) 寫入審查、版本、回執、稽核與 outbox。`_deny` 留下拒絕稽核。
- [既有 fixture](../../../qa/test_ux_v4_catalog.py) 透過 `TestClient(create_app(runtime))`、合成簽章收件與合成身分呼叫正式路由。只將 M05 註冊時的 repository 工廠指向測試持有的同一個 `CatalogRepository` 實例，以便逐次比較 `snapshot()`。它是專案既有記憶體測試實作。沒有替換解析、命令、稽核或儲存邏輯。單租戶 fixture 無法切換租戶，另以相同 repository 在 controller 傳入不同的已解析身分。
- 共享契約、RBAC、政策、資料型別與設定均未改動。[M05 SQL](../../../database/proposals/M05/002_portfolio_catalog.sql) 的正整數 `version` 與追加式審查表仍為提案。沒有 migration、回填或 PG 實測。

## 驗收與反例

以下對照 B 搭配 H 專測與修正後的 V。每次 HTTP 拒絕都比對前後 GET、ETag、完整紀錄及 repository 快照，含審查、回執、稽核、outbox。錯誤回應沒有成功 ETag 或重播標頭。重複標頭以配對清單送出，並讀回請求的 `get_list("If-Match")` 核對分列。

| 觸發與驗收 | 正式依據與測試 | 舊版重現 → 修正版結果 |
| --- | --- | --- |
| 單一強 ETag、ASCII 與正整數 | `_if_match`、`test_invalid_if_match`、`test_decoded_unicode_digits_and_case_variants_cannot_bypass_controller` | B 將 `"01"` 及已解碼的 `"١"` 各當成 1 並回 200。V 回 422 `validation_failed`。另驗 UTF-8 標頭、全形或混寫數字、大小寫不同的重複欄名。HTTP 以 Latin-1 解碼，另測 controller 的 Unicode 字串，避免將傳輸編碼的拒絕誤判成解析已修復 |
| 重複、多值及空欄 | `create_fastapi_router` → `handle` → `_dispatch`、`test_invalid_if_match` | B 分列 1/1、1/2、1/空值均回 200，2/1 回 412。V 全回 422，逗號合併的同值或異值也回 422。沒有新增審查、成功稽核、回執或 outbox |
| 缺少、格式錯誤與過時 | `test_missing_malformed_and_stale_are_distinct`、`review` | B、V 均缺欄回 428 `precondition_required`。空值、弱 ETag、裸數字、零、正負號、空白與萬用字元回 422，欄位為 `If-Match`。合法多位數 `"10"` 與當前 v1 不同，回 412 `stale_version` 和當前版本 |
| 合法成功、鍵重用與過時重播 | `test_valid_review_commits_once_and_only_valid_requests_replay`、`_replay` | B 首次重複欄就誤回 200。V 拒絕後同鍵單欄 `"1"` 仍能成功，待產品 v1 → 待研究 v2，只新增一筆產品審查、200 回執、accepted 稽核與 `portfolio.catalog_product_verified` 事件。原鍵再缺欄 428、格式錯誤 422、改本文 409，新鍵舊版 412。原鍵原本文原版本回 200、相同本文與 ETag，重播由 false 變 true，快照不變 |
| 拒絕稽核與授權隔離 | `test_review_checks_staff_and_action_permissions`、`test_receipt_is_scoped_to_current_staff_actor_and_tenant` | B、V 均通過。會員缺版本或帶合法版本、研究主管代做產品核對均 403。已有回執後，同鍵換人不重播而回 412，同人換租戶 404，同人撤銷角色 403。每次 403 只追加對應操作者的 denied 稽核，其餘快照不變 |
| 同候選作者、獨審與 CI | Supervisor release 角色資格、Git 歷史及原生 handoff | Codex 實作，Antigravity2 未參與撰寫。交審前逐筆核對作者、提交者與三個任務標記。獨審、必要 CI、整合與合併 SHA 由既有 candidate lifecycle 記錄，不沿用其他 SHA 的結論 |

## 實跑紀錄

2026-12-18（台北）。Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5、Vite 8.3.8。下表 P 使用 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider --tb=short`，專測參數為 `tests/modules/catalog/test_ux5_review_preconditions.py`。數字依序是通過／失敗／略過，每個版本獨立計算。專測包含在模組回歸內。

| 版本 | 命令或參數 | 結果 | 退出碼 |
| --- | --- | --- | --- |
| B 加入首三案（R），修改產品碼前 | P 專測 | 0／3／0，三案均 200 而預期 422 | 1 |
| F | P 專測 | 3／0／0 | 0 |
| T | P 專測 | 9／0／0 | 0 |
| B 加入 H 的完整專測 | 下方暫存副本命令 | 3／7／0。五個參數案、已解碼 Unicode、重播測試首次送件失敗 | 1 |
| H、V 各一次 | P 專測 | 10／0／0 | 0 |
| H、V 各一次 | P `tests/modules/catalog` | 81／0／0 | 0 |
| H、V 各一次 | P `qa/test_ux_v4_catalog.py qa/test_ux_v5_foundation.py::test_catalog_stale_request_changes_is_still_permitted_after_product_review` | 7／0／0 | 0 |
| H、V 各一次 | `(cd apps/admin && node_modules/.bin/vite build --configLoader runner)` | 靜態建置成功，222 個模組，主檔超過 500 kB 警告 | 0 |
| H、V 各一次 | `node --test --test-concurrency=1 --test-reporter=spec tests/modules/catalog/*.test.mjs \| tail -18` | 72／0／0，取消 0 | 0 |
| H、V 各一次 | `node --test --test-reporter=spec apps/admin/tests/foundation.test.mjs \| tail -18` | 107／0／0，取消 0 | 0 |
| H、V 各一次 | `python3 scripts/validate_contracts.py` | 14 模組、240 操作、407 schemas、64 事件契約，正例 447、反例 475 | 0 |

Node 管線使用 `set -o pipefail`。pytest 每次均有一則 Starlette TestClient 使用 httpx 的棄用警告。Node 使用 JSDOM 和模擬 HTTP，未啟動瀏覽器或伺服器。未驗證外部 Pantheon、LegendFlow、Agora/Servant、正式 IdP、實機或正式環境。

以相同專測重跑舊版，保留工作樹與分支不變。

```bash
python3 -c '
import subprocess, tempfile
with tempfile.TemporaryDirectory() as copy:
    for paths in (["6a6f71664f8b0b8f635af701a18ff415819c7d3f"], ["6116054a2f82baa84d37af556e8705bb69d9261e", "tests/modules/catalog/test_ux5_review_preconditions.py"]):
        subprocess.run(["tar", "-x", "-C", copy], input=subprocess.check_output(["git", "archive", *paths]), check=True)
    raise SystemExit(subprocess.call(["bash", "-c", "PYTHONPATH=.:apps/api/src python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/catalog/test_ux5_review_preconditions.py"], cwd=copy))
'
```

額外解析器檢查在 H、V 各執行一次，退出碼 0。沿用 Python 執行環境的整數轉換限制，這台機器上 4,300 位可解析，4,301 位回 422，避免未處理的 `ValueError`。共享格式沒有另訂位數上限。

```bash
PYTHONPATH=.:apps/api/src python3 -c '
import sys
from modules.catalog.http import CatalogController, ValidationError
n = sys.get_int_max_str_digits()
assert n > 0
assert CatalogController._if_match([chr(34) + "1" * n + chr(34)]) > 0
try:
    CatalogController._if_match([chr(34) + "1" * (n + 1) + chr(34)])
except ValidationError as e:
    assert (e.status, e.field_name) == (422, "If-Match")
    print(n, "digits parsed,", n + 1, "digits:", e.status)
else:
    raise AssertionError("expected integer limit error")
'
```

## 候選核對

- 用指定 Supervisor release `d10fbe4b503dd4186f19ee8b05f74a1dbe04a65c` 的 `ai-status.sh show UX5-CATALOG-DEV-7` 單卡輸出，在記憶體呼叫 `validate_state`、`validate_task_eligibility` 及 `task_is_dispatch_eligible_for_agent`。Codex owner 與 Antigravity2 reviewer 各自符合資格，退出碼 0。這些函式不檢查 Git 作者。
- 另以 `git log --format='%H %an %cn%n%b' 5632b5f60b37695d8c99fd7fdc1728d921b5273d..HEAD` 核對作者與提交者均為 Codex，尾註含 `LLM-Agent: codex`、`Task-ID: UX5-CATALOG-DEV-7` 及 `Reviewer: Antigravity2`。以 `git diff --check 5632b5f60b37695d8c99fd7fdc1728d921b5273d...HEAD` 和 `git show --format= --check HEAD` 核對空白，V 退出碼均為 0。
- 交接時再對最終候選執行角色、作者、範圍與空白檢查。由任務 handoff 及 PR 對照本機、遠端分支與 PR 的完整 SHA。獨審與必要 CI 須對應同一候選。原卡的 `operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍待原流程驗收。
