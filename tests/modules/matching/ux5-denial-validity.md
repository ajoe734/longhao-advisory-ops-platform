# UX5-MATCH-DEV-4｜適合度否決的有效期限

接回 [UX5-MATCH W02](../../../project/ux-v5-workpackets/UX5-MATCH.md) 的 [UC-03-A](../../../docs/ux-v5/source/UC_03.dc.html) 資料有效性判斷，涵蓋 S03.1、S03.2 與必要資料不足的 E02。原卡和原候選保持不變。本卡首輪無前次退修。

## 版本與變更

- 分支 `codex/ux5-match-dev-4` 從同步的 `origin/dev` 開始，基準 `4de886ba6d58b46d3ca6f31f047a6c380a0c81aa` 已包含 [DEV-3 #183](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/183) 合併 `22aa8037dea4344e3e90a2765105bde0002596f2`。
- 唯一產品變更在 [rules.py](../../../apps/api/src/modules/matching/rules.py) 的 `_evaluate`。原分支只調整 `valid_evaluation`，即使期限無效仍回傳 `no_match`。現在合適與不合適共用到期檢查，只有合適者需具備風險範圍才能繼續篩選。KYC 拒絕仍優先阻擋。
- [專測](test_ux5_denial_validity.py) 與產品版本為 `6f1d74fcc9b8d143fe0dbc6f4d5ce268743a4bd8`。最後一筆只新增本檔。完整候選 SHA、同版複驗及 PR 由 PR 本文與 Supervisor handoff 記錄。在候選分支執行 `git rev-parse HEAD` 核對，合併 SHA 另記。

## 驗收對照

固定匹配時鐘為 `2026-12-17T21:00:00Z`。以下四列均為 `Profile.state=not_suitable`。每個 HTTP 案例獨立建立合成會員，經正式 KYC 與適合度命令生成來源。統計欄為該批次有效評估會員數。

| valid_until（UTC） | 修正前狀態 | 修正後審查人員狀態與原因 | 會員原因 | 統計 |
|---|---|---|---|---|
| 20:59:59 | no_match | needs_review / profile_expired_or_incomplete | evaluation_pending | 0 |
| 21:00:00 | no_match | needs_review / profile_expired_or_incomplete | evaluation_pending | 0 |
| 21:00:01 | no_match | no_match / suitability_denied | no_eligible_listing | 1 |
| 缺少期限 | no_match | needs_review / profile_expired_or_incomplete | evaluation_pending | 0 |

| 觸發與測試 | 正式路徑 | 驗證結果與界線 |
|---|---|---|
| 時間邊界與 KYC 拒絕 · `test_denial_validity` | [domain.Profile](../../../apps/api/src/modules/matching/domain.py) → `rules.evaluate` → `_evaluate` | 四種期限都無推薦，保留評估引用與資料版。KYC 拒絕即使缺期限仍阻擋且不計入有效評估。合適但缺風險範圍仍待釐清。 |
| 目前結果與統計 · `test_denial_projection_and_selection` | [SyntheticMatchingInputs._read_profile](../../../apps/api/src/modules/matching/synthetic.py) 取同租戶客戶、同申辦 KYC 與最新評估。兩個期限齊備時取較早者。[MatchingService](../../../apps/api/src/modules/matching/service.py) 的 `get`、`metrics`、`member_command` | 比對服務與正式 HTTP，依 [OpenAPI](../../../api/openapi.yaml) 驗 staff、member、metrics 回應。會員無候選與交接，選擇回 409 `matching_selection_ineligible`，匹配工作區、稽核、outbox 均無增寫。 |
| 單純到期重評與歷史 · `test_expiry_reevaluates_once_and_keeps_history_without_restoring_handoff` | [router_for](../../../apps/api/src/modules/matching/http.py) 以 `suitability_reviewer` 讀取客戶並 POST `/api/v1/customers/{customer_id}/portfolio-matching/evaluations`。會員由驗證身分取得本人資料。經 `staff_command`、`_update`、`_view` 及 `refresh_tracked` | 從合資格建立交接，再取得有效否決。只將時間推進一秒到期，GET 先顯示 `evaluation_stale`。重評後來源摘要相同，新增一個待釐清評次、一筆收據、稽核與 outbox。同鍵重播及再次刷新均不增寫。登記釐清後以 `evaluation_version` 讀回原合資格及否決版的依據、時間、理由、候選與原釐清狀態。 |
| 不得新增申辦或權益 · 上述兩組 HTTP 測試 | `POST /api/v1/subscriptions/applications` → [Subscriptions._terms](../../../apps/api/src/modules/subscriptions/service.py) → `MatchingService.subscription_input` | 舊交接案例的合成公司核定包含展示、啟用。有效否決及到期重評後，舊交接皆取不到輸入，以不同鍵申辦均回 409 `match_handoff_unavailable`。M01 申辦 ID 集合及 M02 權益全量不變。 |
| 既有匹配、授權與冪等恢復 | [既有 QA](../../../qa/test_ux_v4_matching.py)、[原筆恢復](test_ux5_evaluation_recovery.py) 及 matching Node 回歸 | 涵蓋正常匹配、撤權與隔離、版本競爭、交易回滾、讀回原筆、重載和釐清抽屜。Node 使用 jsdom 與合成 HTTP，未執行桌面瀏覽器驗收。 |
| 同候選獨審與 CI | Antigravity2 僅獨審，GitHub bus 記錄同版 CI 及合併 | 本機檢查不授予獨審、CI 或合併證據。交接前核對角色資格、容量、提交作者、遠端分支及 PR head。 |

## 實跑紀錄

Python 3.12.3、pytest 9.2.0、Node 22.23.5。測試重用 `qa/test_ux_v4_matching.py` 的 `scenario`、`authority`、`command`、`catalog` 等。FastAPI TestClient 在程序內執行正式 handler、授權、規則與服務。合成身分、公司核定、資料來源及記憶體儲存只供測試。Python 整合測試各次有一則 Starlette TestClient 使用 httpx 的棄用警告。

| 版本 | 命令 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| 只加反例 `073ea3f198c013c759f5cbc079ad4c9c10b4f431` | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra tests/modules/matching/test_ux5_denial_validity.py --tb=short` | 1 | 3 / 3 / 0，expired、at-expiry、missing 均實得 no_match |
| 修正規則 `a314d68a0a693c99e62aa423e293f775b00a4602` | 同上 | 0 | 6 / 0 / 0 |
| 產品與專測 `6f1d74fcc9b8d143fe0dbc6f4d5ce268743a4bd8` | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra tests/modules/matching/test_ux5_denial_validity.py` | 0 | 12 / 0 / 0 |
| 同版，包含專測 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra tests/modules/matching` | 0 | 15 / 0 / 0 |
| 同版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra qa/test_ux_v4_matching.py` | 0 | 8 / 0 / 0 |
| 同版 | `node --test tests/modules/matching/*.test.mjs` | 0 | 41 / 0 / 0 |
| 同版 | `git diff --check 4de886ba6d58b46d3ca6f31f047a6c380a0c81aa...HEAD` | 0 | 無空白錯誤 |

開發中首次擴充 HTTP 測試時，上表首列命令在修正版工作樹退出 1（6 過、4 敗、0 略）。測試誤要求既有申辦的整筆內容不變。[M01 消費者](../../../workers/tasks/customer_identity_application/consumer.py) 收到 `suitability.assessed` 會更新原案的適合度引用、狀態及版本。改核對申辦 ID 集合和完整權益，`124b8d6ab11113cd7c06faec313389d80e4ea1b1` 同命令退出 0（10 過、0 敗、0 略）。

## 接回與限制

沿用 `synthetic-match-v1`、既有狀態與理由、HTTP 和事件契約。未改服務、權限、UI 或資料表。[0001_domains.sql](../../../database/migrations/0001_domains.sql) 兩個 `valid_until` 均允許空值，這次無 migration、歷史回填或 PG 實跑。正式問卷與期限仍依 `BIZ-KYC-01` 待核定。未啟動伺服器、瀏覽器、Docker 或外部串接。合併後原卡保留完整 UC03、FOUNDATION 收據、桌面與外部驗收，含 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`。
