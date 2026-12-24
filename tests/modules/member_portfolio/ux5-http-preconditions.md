# UX5-MEMBER-DEV-4 會員工作區版本條件

[UX5-MEMBER 工作包](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UC-09 與 UC-10 共用工作區版本。此卡只修正 HTTP 命令解析，合併後由母卡接回 S09.1、S09.2 的授權與來源操作、S10.2 的採納回報。既有 #163、#179、#215 和 #131 均未替換此解析，未改母卡或其候選。這是本卡首輪，無前輪退修。

## 版本與範圍

- 分支 `codex/ux5-member-dev-4`，核讀及開工時的 `origin/dev` 為 `848e0e3baa067b5a76df39090d689dec351228a2`。
- 首筆測試提交 `68b6c4d52a3a73a5aebb2f0f77a712b260beae0b` 保留原解析。產品修正 `10cfd0cedf4ff67cc228540f99a29959f43e5582`。程式與測試 head `a30237ae0d14a6d314fa496eede1f65cc5c8be3d`。
- 程式與測試 head 之後只變更本文件。完整候選 SHA、同版重跑結果與 PR 連結由 PR 說明及 `UX5-MEMBER-DEV-4` 的 handoff 記錄。以 `git diff --exit-code a30237ae0d14a6d314fa496eede1f65cc5c8be3d HEAD -- apps/api/src/modules/member_portfolio/http.py tests/modules/member_portfolio/test_ux5_http_preconditions.py` 核對程式及測試。
- 唯一產品變更在 [http.py](../../../apps/api/src/modules/member_portfolio/http.py) 的 `create_router.command_for` 和 `VERSION_TAG`。測試在 [test_ux5_http_preconditions.py](test_ux5_http_preconditions.py) 的 `test_workspace_requires_one_strong_if_match`。三個 POST 都在 `/api/v1/member-portfolio-workspaces/{contract_id}` 下。

| 呼叫端與後綴 | 正式角色與前提 | 舊版雙欄位結果 | 修正後單值與 GET 回讀 |
| --- | --- | --- | --- |
| `set_authorization` → `/authorization` | 本人，有效專屬契約 | `"1"` 後加另一版本，200 | 線上 1 → 2，`authorization_history` 增一筆 |
| `bind_source` → `/portfolio` | 專屬投組主管，已授權及有來源快照 | `"2"` 後加另一版本，200 | 線上 2 → 3，`source_history` 增一筆 |
| `report_adoption` → `/decisions/{decision_id}/adoption-reports` | 本人，已綁定、有回報用途及本人發布紀錄 | `"3"` 後加另一版本，200 | 線上 3 → 4，`adoption_reports` 增一筆 |

## 驗收與證據

以 QA 的 `scenario` 在程序內載入正式 FastAPI 應用與 14 個模組。身分、核准、持倉快照、發布決策及供應商皆為合成資料。M02 的 `contracts_entitlements/plugin.py` 掛入正式 router，經公司能力檢查、`MemberPortfolioService.execute`、`CommandBus` 和 `InMemoryAtomicStore`。前端 `MemberPortfolioApi.mutate`（含 `withdraw`）原本即送單值。沿用 OpenAPI `IfMatch` 強 ETag 及本模組既有 1 至 15 位限制。

| 驗收項 | 觸發與核對方式 | 實跑結果 |
| --- | --- | --- |
| 三個入口只收單一強 ETag | A 用成對 header 傳入並回查實際請求欄位。原先 `get` 取首值。現在從 `request.headers.raw` 不分欄名大小寫計數，只有一行才用 bytes 正規式完整比對 | 上表三例的第二行皆為 `"999999999999999"`。舊版全回 200，修正後全回 422 `ETAG_INVALID` |
| 歧義、非法與零寫入 | A 每入口 15 組，含不同版兩種順序、同版重複、混空值或萬用字元、單欄逗號清單、弱標籤、萬用字元、空值、未加引號、零、前導零及 16 位數 | 全回 422。每次拒絕前後比對 GET 全文與 ETag、aggregate、冪等收據副本、稽核及 outbox，全部相等。回應不帶 ETag 或重播標頭 |
| 缺少條件與版本競爭 | A 省略欄位、合法 15 位但不符現況、成功後新鍵送舊版本 | 依序為 428 `PRECONDITION_REQUIRED`、412、412。後兩者仍走 CAS |
| 認證與授權 | A 無身分送雙欄位、顧問越權，以及提交後跨租戶持原鍵請求 | 依序為 401、403、403，未取得收據 |
| 合法單值及重播 | A 拒絕後以同鍵單值提交，再以原鍵送雙欄位、變更條件及原請求 | 首次成功僅一份收據、一筆成功稽核與一筆相符事件，線上版號為 aggregate 加一。其後依序 422、409、200。重播旗標由 false 變 true，回執及 ETag 相同，狀態與證據不變 |
| 同候選回歸與審查 | A 至 E 見下。以 PR head 對照 handoff SHA | Antigravity2 唯讀獨審、同版 hosted CI 與合併結果由既有流程記錄，未計入本機通過數 |

## 命令與結果

在分支根目錄執行，使用 Python 3.12.3、pytest 9.2.0、Node v22.23.5。

```bash
# A 專測
PYTHONPATH=.:apps/api/src python3 -m pytest -q -o faulthandler_timeout=15 tests/modules/member_portfolio/test_ux5_http_preconditions.py --tb=short
# B 會員回歸（包含 A）
PYTHONPATH=.:apps/api/src python3 -m pytest -q -o faulthandler_timeout=15 tests/modules/member_portfolio qa/test_ux_v4_member_portfolio.py --tb=short
# C 既有合成綁定與撤回
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux4_uat/test_bound_receipts.py --tb=short
# D 客戶端與 JSDOM 合成重試
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs apps/admin/tests/member-portfolio-client.test.mjs
# E 契約與差異
python3 scripts/validate_contracts.py
git diff --check 848e0e3baa067b5a76df39090d689dec351228a2 HEAD
```

| 程式版與步驟 | 通過 | 失敗 | 略過 | 退出碼 | 觀察 |
| --- | ---: | ---: | ---: | ---: | --- |
| 原基準，B 去掉 `--tb=short`，當時尚無 A | 28 | 0 | 0 | 0 | 173.23 秒，原有測試沒有攔到雙欄位 |
| 68b6c4d5，A | 0 | 3 | 0 | 1 | 23.21 秒，三入口均為 200，預期 422 |
| 10cfd0ce，A | 0 | 3 | 0 | 1 | 版本檢查已通過。新增跨租戶案例誤期望 404，實際 403。核讀 `modules/compliance/entrypoints.py` 的 `dependency`，另一租戶未獲核准，先拒絕。只修正測試預期 |
| a30237ae，A | 3 | 0 | 0 | 0 | 20.86 秒，同一組案例含上述修正 |
| a30237ae，B | 31 | 0 | 0 | 0 | 187.60 秒，授權恢復 11、實績 12、版本條件 3、UX4 QA 5 |
| a30237ae，C | 4 | 0 | 0 | 0 | 49.72 秒，程序內合成世界 |
| a30237ae，D | 88 | 0 | 0 | 0 | 14.59 秒，合成 fetch 與 JSDOM |

E 兩項退出碼皆為 0。契約驗證涵蓋 14 模組、240 operations、407 schemas、64 事件契約、447 正例及 475 反例。pytest 各次有一則 Starlette TestClient 使用 httpx 的棄用警告。

`904b1450a37e5993c368003489b7e6ef81be7539` 重跑 A、B、C、D 各通過 3、31、4、88 項，皆 0 失敗、0 略過，A 至 E 退出碼均為 0。A 與 B 同時執行，分別耗時 46.22 秒與 215.08 秒。A 已包含在 B，兩輪結果不累加。

## 初始化診斷（不計入測試數）

Supervisor 先前只收集 28 項，實跑中止退出 130，未計為通過。原基準與 a30237ae 皆正常跑完。904b1450 的 A 有一例觸發 15 秒堆疊取樣，當時已進入 Starlette TestClient 與 ASGI middleware。測試持續推進，未中止。

同版另用 `PYTHONPATH=.:apps/api/src python3` 在同一程序以 `time.monotonic()` 計時，兩組建立應用前各設 `faulthandler.dump_traceback_later(2)`，離開 TestClient 後取消。該探針退出碼為 0。

- 空白 `FastAPI()` 於 0.067 秒進入 TestClient，未註冊的 `GET /health/ready` 回 404，0.090 秒結束。
- 依 QA `scenario` 使用合成專屬服務與 `approved_member_runtime(authenticator=TwoTenantAuthenticator())`。2 秒時的堆疊為 `bootstrap → discover_modules → pantheon_intake.plugin.register → decision.synthetic.register → decision.http.create_router`（第 61 行讀取 OpenAPI YAML）。9.446 秒完成 bootstrap，9.646 秒 readiness 回 200 並確認 14 模組。完成 seed、開戶及工作區 GET（ETag `"1"`）後於 11.205 秒結束。

這次初始化確實完成。取樣只指出當時執行位置，無法據此推定先前中止的原因。

**保留驗收**　無共用產生器、全域路由、身分、政策、OpenAPI、事件或資料庫變動。無需 migration，未跑 PostgreSQL，回退可還原此 HTTP 修正。未操作外部系統或啟動服務。母卡保留 UX5-FOUNDATION、UX5-RESEARCH、UC-09-A/B/C 與 UC-10-A/B/C 全流程、S09/S10 實際瀏覽器、外部來源契約、正式政策核定及合併後完整驗收。
