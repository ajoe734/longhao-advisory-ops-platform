# UX5-AUDIT-DEV-11｜稽核命令的單一冪等鍵

合併後接回 [UX5-AUDIT 工作包](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W01–W03 的命令與 W05 的錯誤恢復。UI-32 `/audit/evidence` 的 S20.1 建立、核定、取樣，S20.2 封存、底稿，S20.3 缺失、改善、複查、報告共用這個入口。這是本卡首次交審。母卡、其候選、FOUNDATION 相依及驗收均保留。

## 基準、呼叫路徑與契約

- 分支 `codex/ux5-audit-dev-11`。開工時 `git fetch origin` 後 HEAD 與 `origin/dev` 均為 `486551f6cbcbf2e9f0916309c412581778b88d5f`，無同名遠端分支、PR 或既有候選。對派工診斷版 `848e0e3baa067b5a76df39090d689dec351228a2`、`661cd1d00afe7732618e891a7326461ee06e968c` 分別執行 `git diff --exit-code <診斷版> 486551f6 -- apps/api/src/modules/audit/http.py`，兩次退出 0。
- 核對基準內十份交付。讀取恢復 #139、來源隔離 #152、命令隔離 #167、改善期限 #172、母體鎖樣 #180、母體恢復 #198、[命令重試 #202](ux5-command-recovery.md)、快照授權 #233、[條件版本 #239](ux5-conditional-headers.md)、原件綁定 #242 均保留。[AuditApi.post](../../../apps/admin/src/features/audit/api.ts) 重試沿用原鍵、內容與原始版本。
- [PlatformRuntime.bootstrap](../../../apps/api/src/longhao_platform/app.py) 註冊 [audit/http.py](../../../apps/api/src/modules/audit/http.py) 的九個 POST。唯一 `mutate` 先由 `actor` 驗證身分、角色與人員資格。既有計畫再經 [AuditService.check_access](../../../apps/api/src/modules/audit/service.py) 核對租戶、計畫指派或缺失責任人，然後由 `_expected_version` 檢查 If-Match。建立沿用版本 0。
- `_idempotency_key` 逐行比對 `request.headers.raw` 的欄名，忽略大小寫。超過一行時，沒有可唯一採用的必要冪等鍵，沿用 428 `IDEMPOTENCY_KEY_REQUIRED`。這一步在建立用的 UUIDv5、解析本文、`CommandBus.execute` 和回執查找之前。認證用的單值映射排除冪等鍵，其他欄位按小寫欄名保留第一個值。
- [OpenAPI IdempotencyKey](../../../api/openapi.yaml) 要求 8–128 字元，允許英數與 `._:-`。[API 規則 §4–5](../../../docs/09-api-events.md) 和 [InMemoryAtomicStore.execute](../../../apps/api/src/longhao_platform/store.py) 是錯誤與重播依據。缺漏和單一欄位維持原驗證順序，單值不分割、不修剪。回執仍依租戶、執行者、命令與鍵查找，先比對指紋，再對尚未提交的命令比對聚合版本。同鍵同指紋可跨已提交版本重播。

## 逐項驗證

[新增 HTTP 專測](test_ux5_idempotency_headers.py) 沿用 [QA 的 platform、source_event 和 plan_body](../../../qa/test_ux_v4_audit.py)，由 TestClient 呼叫正式組裝的 `/api/v1/audit/plans` 路由。認證身分及 M14 資料為合成，鎖樣採用 [synthetic_control_population](test_ux5_population_lock.py) 的合成母體與策略。呼叫觀察使用 `wraps` 執行原函式。未替換授權、冪等驗證、命令、回執或交易實作。

| 觸發情境與驗收 | 原始碼與測試 | 修前觀察 → 修後結果 | 證據 |
| --- | --- | --- | --- |
| 新請求同值、異值、混合大小寫 | `mutate`、`test_duplicates_stop_before_plan_id_and_dispatch` | 舊版建立四案均 201，計畫、事件、稽核、回執各 +1。核定四案均 200，事件、稽核、回執各 +1。修後八案均 428，未呼叫計畫 UUIDv5 或命令派送 | A、C、G |
| 傳輸層保留原始大小寫 | `actor`、`test_asgi_preserves_original_header_case` | 一般 TestClient 會小寫化欄名。另以 ASGI 包裝器只還原欄名大小寫，重現 `dict(request.headers)` 在驗證前拋出 KeyError。修後偽造租戶 400、匿名 401、重複鍵 428、混合大小寫單鍵 201，正常欄名可重播 | E、F、G |
| 已有回執與衝突 | `test_only_a_single_key_can_replay` | 舊版重複同鍵取回 201／200，增量雖為零仍誤判成功。修後同鍵兩行、已用鍵與另一鍵互換、空行與已用鍵互換均 428，未派送。合法單鍵改內容 409 `IDEMPOTENCY_PAYLOAD_CONFLICT` | B、C、G |
| 拒絕零增量、合法重播 | `snapshot`、`reject`、`test_every_plan_command_accepts_the_original_key_after_rejection` | 每次拒絕逐項比較聚合全文含版本、outbox、稽核、回執，四者不變，Problem 有關聯 ID、no-store，無 ETag 或重播標頭。九個命令依次拒絕雙鍵，同一原鍵單獨送出時各提交一次，版本由 1 到 9，事件、稽核、回執每次各 +1。原版本重送回同狀態碼、本文與 ETag，重播標記 false → true，四者不再變動 | D、G、H |
| 缺漏與無效單鍵 | `test_missing_and_invalid_single_keys`、`test_only_a_single_key_can_replay` | 缺漏、空值、7／129 字元、首尾空格、斜線、逗號合併同值或異值均 428。8 與 128 字元合法鍵保持原值。核對回執範圍與事件 ID、成功稽核關聯、draft v1 與 fieldwork v2 | B、C、G |
| 認證、角色、物件與版本順序 | `test_authentication_and_role_precede_duplicates`、`test_visibility_and_if_match_precede_duplicates`、九命令測試 | 未登入 401、缺角色及服務身分 403、跨租戶及未指派內稽 404、無此缺失或非責任人 404。缺版本先回 428 `AUDIT_IF_MATCH_REQUIRED`，重複、弱或多值版本先回 422 `AUDIT_ETAG_INVALID`。格式有效但過期的版本遇雙鍵先回冪等 428，合法新鍵才進 CAS 回 412 | B、D、G |
| 獨審與必要 CI | 本卡 handoff、PR head、GitHub bus | 本機驗證見下。Antigravity2 獨審、同候選 CI 與正常合併由原流程記錄 | 待交接後確認，不計入本機通過數 |

## 版本與實跑紀錄

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5、Vite 8.3.8。下列 pytest 使用 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`，專測指 `tests/modules/audit/test_ux5_idempotency_headers.py`。每個 pytest 行程均有一則 Starlette TestClient 使用 httpx 的棄用警告。分母依各命令分列，子集合不重複加總。

| 編號 | 執行版本 | 命令或 pytest 參數 | 通過／失敗／略過 | 退出碼 |
| --- | --- | --- | --- | --- |
| A | `c5c92bc03f6a3f20a90212afe0379439bcf632f2`，僅反例 | 專測 | 0／8／0 | 1 |
| B | `1fb62fd6730e37a3e5f68c50bf9f1738aaed70f9`，產品碼同基準 | 專測 `-k 'not duplicates_stop' --durations=3` | 5／2／0，另 8 未選 | 1 |
| C | `f08a2d73e18480eb0f3471811ad8ac5e86822e4b`，修正鍵的讀取 | 專測 `--durations=3` | 15／0／0 | 0 |
| D | `0acba58bfc3e0fd45375f51d4db554534eb50cd1`，擴至九條路由 | 專測 `-k 'every_plan_command or visibility'` | 2／0／0，另 14 未選 | 0 |
| E | `a475f5a55288dde64faafa7f4a207d2811724660`，補原始大小寫反例 | 專測 `-k asgi_preserves` | 0／1／0，另 16 未選 | 1 |
| F | `86c413c9651685fbfd099e3111f2879da4b79472`，修正認證映射 | 專測 `-k asgi_preserves` | 1／0／0，另 16 未選 | 0 |
| G | 同 F | `tests/modules/audit --durations=3` | 143／0／0，含專測 17 案 | 0 |
| H | 同 F，先完成 I | `qa/test_ux_v4_audit.py qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py tests/e2e/ux5_uat/test_audit.py --durations=3` | 43／0／0，依序 6、1、1、35 案 | 0 |
| I | 同 F | `(cd apps/admin && ./node_modules/.bin/vite build --configLoader runner)` | 225 模組，主 JS 963.72 kB，有超過 500 kB 提示 | 0 |
| J | 同 F | `node --test --test-concurrency=2 tests/modules/audit/*.test.mjs` | 189／0／0，取消 0 | 0 |
| K | 同 F | `python3 scripts/validate_contracts.py` | 240 操作、407 schema、64 事件，正例 447、負例 475 | 0 |
| L | 同 F | `PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check` | 合成模式 14/14 模組載入，缺少 0、損壞 0 | 0 |
| M | 交審版 | `python3 scripts/validate_docs.py`、`python3 scripts/check_public_repository.py`、`git diff --check 486551f6 HEAD` | 文件與連結、公開倉庫指定項目、空白檢查通過 | 各 0 |

J、L 使用 `pipefail` 並分別以 `tail -16`、`head -50` 摘錄。D 版另啟動的中間回歸也已讀取結果，稽核模組 142／142、相關 QA 43／43、Node 189／189。期間補了 E、F，因此交審以 F 版重新執行的 G–L 為準。

候選提交只新增本文件。完整候選 SHA 見本卡 `CANDIDATE_SHA` 與 PR head，另以 `git diff --exit-code 86c413c9 HEAD -- apps/api/src/modules/audit/http.py tests/modules/audit/test_ux5_idempotency_headers.py` 確認與 F–L 受測程式和測試相同。

## 邊界與接回

- H 的 QA 以已建置的靜態檔檢查管理端入口。UX5 的 35 案是無監聽埠的行程內流程和驗收證據檢查，J 使用行程內 DOM。未啟動伺服器、瀏覽器或 Docker。未驗實際反向代理、PG 與外部服務。
- 僅調整稽核 HTTP、專測及本文件。無 UI、共享 API、事件、RBAC、設定或 migration 變更。[internal_audit.plan.version](../../../database/proposals/ux-v4/audit/001_audit_plan.sql) 仍為資料庫提案。回退可還原本卡的 HTTP 變更，無資料轉換。
- 保留母卡完整 UC-20、S20.1–S20.3 的 1440×900 繁中畫面、FOUNDATION 及合併後 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`。本卡交審不提供這些驗收結論。
