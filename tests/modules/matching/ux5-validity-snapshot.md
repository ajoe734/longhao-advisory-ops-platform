# UX5-MATCH-DEV-6｜歷史匹配保留當次 Profile 期限

接回 [UX5-MATCH 工作包](../../../project/ux-v5-workpackets/UX5-MATCH.md) W02 的來源版本與期限、W04 的重評歷史，對應 UC-03-A、UC-03-C 與 UAT-M03-014、015。首輪無前次退修。母卡、原候選及外部驗收未變動。

## 版本與範圍

- 分支 `codex/ux5-match-dev-6` 同步 `origin/dev` 時的基準為 `6a6f71664f8b0b8f635af701a18ff415819c7d3f`。逐一以 `git merge-base --is-ancestor` 確認含 `20595accd0092857f75dd4f79c569cf16858168d` 及 MATCH #129、#173、#183、#238、#244，均退出 0。
- 產品及測試 head 為 `3263a5e2a816127e58fda53517420da98c82267a`。其後只新增本檔。最終候選完整 SHA 見 PR 本文與 Supervisor handoff，交接時比對 `git rev-parse HEAD`、遠端分支和 PR head。合併 SHA 另記。
- [rules.py](../../../apps/api/src/modules/matching/rules.py) 的 frozen `Decision` 已有 `assessment_ref` 和 `profile_version`。新增可空的 `profile_valid_until`，由唯一的 `evaluate` 在寫入 `source_digest` 時保留 [Profile](../../../apps/api/src/modules/matching/domain.py) 的原始 datetime。保留微秒與時區，不複製風險屬性、資格或問卷。摘要仍由全部輸入計算，規則 `synthetic-match-v1` 和到期判斷未變。
- [SyntheticMatchingInputs._read_profile](../../../apps/api/src/modules/matching/synthetic.py) 核對同租戶、客戶、申辦及 KYC，兩個期限齊備時取較早者。保存的是該次投影給出的期限。缺任何一項就保留空值，不推算政策期限。[MatchingService._update](../../../apps/api/src/modules/matching/service.py) 仍把整個 Decision 寫入原工作區的 Run。歷史讀回不依賴重查最新來源，當前可用性仍需即時核對。

## 重現與驗收

[專測](test_ux5_validity_snapshot.py) 重用 [QA scenario](../../../qa/test_ux_v4_matching.py) 與 [denial-validity](test_ux5_denial_validity.py) 的 KYC 核准及適合度命令。FastAPI TestClient 在程序內執行正式路由、服務與交易，透過 M03 repository 讀回 Run、收據、稽核與 outbox。身分、公司核定、目錄、投資屬性與記憶體儲存為合成環境。匹配時鐘固定從 `2026-12-18T08:00:00.123456Z` 開始。

| 觸發與專測 | 正式行為及核對結果 |
|---|---|
| `test_denial_run_keeps_projected_deadline`，四種期限 | 修前四例均已寫入單一 Run，引用、版本、狀態和理由正確，讀期限均發生 `AttributeError`。修後到期前一秒保留原期限並判定 `no_match / suitability_denied`。恰好到期、逾期一秒、缺 KYC 期限均為 `needs_review / profile_expired_or_incomplete`，分別保留當下、過去的期限及空值。 |
| `test_missing_profile_stays_absent_when_only_catalog_is_missing_later` | 無 Profile 時，審查員命令寫入 `profile_incomplete`，引用、版本、期限均為空。補齊 Profile 後目錄及方案仍缺，worker 新評次為 `source_unavailable` 且保留來源版與期限。首筆 Run 全量不變。 |
| `test_expiry_and_new_profile_preserve_runs_and_close_old_handoff`，到期與換版 | 原合資格 Run 的期限不可賦值。到期時 GET 先標記過時，`subscription_input` 即時拒絕。以 `suitability_reviewer` 在原版本 POST `/api/v1/customers/{customer_id}/portfolio-matching/evaluations`，僅新增一評次、一收據、一稽核與一事件，摘要相同且轉待釐清。再過一秒改用新版評估及新期限，恢復合資格，摘要改變。重讀先前所有 Run 均相同。 |
| 同例，舊命令及訂閱交接 | 新版生效後，以原鍵和原 ETag 重播到期重評與會員選擇，均回原收據及 `Idempotency-Replayed: true`。刷新後整個工作區、活動、稽核及 outbox 不變。舊收據仍含原交接 ID，當前會員讀取無交接。[Subscriptions._terms](../../../apps/api/src/modules/subscriptions/service.py) 拒絕舊 ID，申辦回 409 `match_handoff_unavailable`，M01 申辦 ID 集合及 M02 權益不變。 |
| 同例，既有投影 | `_view` 的職員現況、指定歷史版及會員回應通過 [OpenAPI](../../../api/openapi.yaml) 封閉 schema。歷史保留原版與結論。`_record` 的 [事件](../../../events/schemas/portfolio_matching.action_recorded.v1.schema.json) 經 EventCatalog 驗證且 payload 僅五欄。`Handoff.to_subscription_input` 逐層核對頂層、組合、服務與價格欄位。三條投影均未帶出新增期限。 |
| 同候選資格、獨審、CI | 用本次 Supervisor release 的 `validate_task_eligibility` 及 `task_is_dispatch_eligible_for_agent` 核對 Codex 作者與 Antigravity2 審查角色，核對提交作者、任務標記與寫入範圍。Antigravity2 唯讀獨審與 GitHub bus 的同版 CI、合併結果由候選流程記錄。 |

## 實跑紀錄

Python 3.12.3、pytest 9.2.0、Node 22.23.5。每次 pytest 各有一則 Starlette TestClient 使用 httpx 的棄用警告。模組測試包含六例專測。Node 回歸用 jsdom 與合成 HTTP。

| 版本 | 命令 | 退出碼 | 通過 / 失敗 / 略過 |
|---|---|---|---|
| 基準產品加反例 `8935be0633ba7bf0e8c441e3b3a9c0014f297baf` | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching/test_ux5_validity_snapshot.py` | 1 | 0 / 4 / 0 |
| 修正期限 `0f477974ca93b70ba6340ad0b7add1470fde1ec1` | 同上 | 0 | 4 / 0 / 0 |
| 產品及測試 head | 同上，增加缺件和重評交接 | 0 | 6 / 0 / 0 |
| 同版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short tests/modules/matching` | 0 | 25 / 0 / 0 |
| 同版 | `PYTHONPATH=.:apps/api/src python3 -B -m pytest -p no:cacheprovider -q -ra --tb=short qa/test_ux_v4_matching.py` | 0 | 8 / 0 / 0 |
| 同版 | `node --test tests/modules/matching/*.test.mjs` | 0 | 41 / 0 / 0 |
| 同版 | `python3 -B scripts/validate_contracts.py` | 0 | 240 operations、407 schemas、64 事件契約，正例 447、反例 475 |
| 同版 | `git diff --check 6a6f71664f8b0b8f635af701a18ff415819c7d3f...HEAD` | 0 | 無空白錯誤 |

## 母卡接回缺件

- S03.1、S03.2 的職員期限顯示、職員讀取契約擴充與授權驗收留給 UX5-MATCH。未改產生器、HTTP schema、事件、共享 App、畫面或 lockfile。母卡仍須驗收受影響服務、完整 UC-03、桌面與外部整合，保留 `operational_acceptance_sha` 和 `ux_v5_acceptance_report`。
- [M03 儲存](../../../apps/api/src/modules/kyc_suitability/repository.py) 目前在記憶體內保存匹配工作區。[0001_domains.sql](../../../database/migrations/0001_domains.sql) 的 KYC 和適合度 `valid_until` 均可空。本次無 migration、既有歷史回填或持久化擴充。本機未跑 PostgreSQL、瀏覽器、Docker 或外部服務。正式來源及有效期政策仍待 `BIZ-KYC-01` 核定。
