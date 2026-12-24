# UX5-MATCH-DEV-14｜相同瞬間沿用原評估與交接

本卡接回 [UX5-MATCH](../../../project/ux-v5-workpackets/UX5-MATCH.md) W02 的來源時效、W04 的重大變更重評及 W05 的原件保存。範圍限 UC-03-A、C 的時間判斷。首輪由 Codex 實作，交 Claude 獨審。母卡與其候選未變更。

## 版本及變更

- 在指定工作樹 `codex/ux5-match-dev-14` 執行 `git fetch origin`，起點與 `origin/dev` 均為 `0e4184e3bb01757af7359a519ae651628e0b98e3`。含 [DEV-13 #412](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/412) 合併 `0298b9305e85d6d9551964bc7316c999431148f9`。以 `git merge-base --is-ancestor` 確認，兩版間 matching 產品與測試路徑無差異。開工無同名遠端、PR、候選或退修。
- 舊規則加[反例](test_ux5_equivalent_instants.py)為 `e0edb322b2c11f38bab36f57d86d87a1041239e7`（A）。[規則修正](../../../apps/api/src/modules/matching/rules.py)為 `87c818e91bb3ff895a8066bf94529edb7b2cf451`（B）。其後僅本文件。完整候選 SHA 在 PR 及本卡 handoff，交接時核對本機、遠端分支及 PR head。
- [Inputs](../../../apps/api/src/modules/matching/domain.py) 中的四個時間欄位代表瞬間。`evaluate` 將列表各列及根物件送入同一個 `_canonical_input`。舊版直接使用來源的 `isoformat()`，偏移量進入摘要。現在僅在計算摘要時以 `astimezone(timezone.utc).isoformat()` 表示。保留微秒與原 UTC 格式，未帶時區的時間明確拒絕，避免採用主機時區。排序、明示日期與字串、原始時間與偏移、`Candidate.to_api`、`synthetic-match-v1` 和有效期比較均未變。沒有第二種摘要或相容分支。

## 舊資料影響

[合成投影](../../../apps/api/src/modules/matching/synthetic.py)取同租戶、客戶與申辦的 KYC 和評估期限較早者。[M03 解析器](../../../apps/api/src/modules/kyc_suitability/service.py)的 `_parse_time` 已轉 UTC。型錄與方案由來源提供，[受信宿主](../../../apps/api/src/modules/kyc_suitability/plugin.py)的 `matching_inputs` 也能提供帶偏移的 Profile。來源缺件或候選被排除時，已提供的時間仍可進入摘要。

[0008](../../../database/migrations/0008_matching.sql) 的 `kyc.m03_state_revision` 以 `matching_workspaces` 保存受保護的工作區。[M03 repository](../../../apps/api/src/modules/kyc_suitability/postgres_repository.py) 的 `_pack` 和 `_unpack` 保留 Run、Decision、交接與收據。表上 `key_digest` 識別工作區，來源摘要在 `Run.decision.source_digest`。歷史判斷未保存全部原始輸入，不能從摘要還原來源時區。未讀正式資料，受影響筆數未知。

升級前應由 M03 依租戶核對既有來源、最近評次與待交接清單，保留原修訂及原始證據。若舊摘要含非零偏移，新版即時比較可能顯示過期並拒絕原交接。首次正式重評會新增評次、關閉舊交接，需依新結果重新選擇。未做轉檔、回填、歷史修訂或收據替換。若需轉換，須另案處理資料範圍、原件留存及交接影響。

以兩個 Python 程序實測 A → B。第一個程序以 `git show e0edb322:apps/api/src/modules/matching/rules.py` 載入 A 的規則，使用專測的 `inputs`、`matching`、`assess`、`choose`，分別以全 UTC 與全 UTC+8 建立工作區。以 `_encode` 輸出，第二個程序用 B 的 `_unpack`、`_validate` 驗證往返位元組後，將各工作區載入合成記憶體 repository，以相同來源查詢及刷新兩次。兩組原 Run 編碼、兩張收據及交接原件均保留，原鍵可重播。退出 0。此探針僅移交工作區，下表只計新事件，未連正式資料庫。

| A 的來源 | B 首讀 stale / 可交接 | B 刷新後評次 | 新 audit / outbox | 舊交接 |
| --- | --- | --- | --- | --- |
| UTC，摘要前綴 `e2dde4242910` | 否 / 是 | 1 | 0 / 0 | 保留 |
| UTC+8，摘要前綴 `c0085d6b5a53` | 是 / 否 | 2，最新為 `e2dde4242910` | 1 / 1 | 關閉，第二次刷新無新增 |

## 驗收對照

下表的專測使用 [MatchingService](../../../apps/api/src/modules/matching/service.py)、實際公司展示權限檢查和事件契約。投影、公司核定來源、身分、時鐘及記憶體儲存是合成測試環境。A 和 B 執行相同測試，指令與結果見下節。

| 觸發與驗收 | 原始碼與測試 | A → B 觀察 |
| --- | --- | --- |
| 僅改 Profile 期限表示 | `evaluate`、`test_profile_deadline_only`，無 listing 及 offer | `2026-12-23T01:30:00.123456+00:00`、`2026-12-23T09:30:00.123456+08:00`、`2026-12-22T20:30:00.123456-05:00` 的舊摘要前綴依序為 `83eb23c499cb`、`37865f332b59`、`1ca6f964f4df`。舊 Decision 不等，排除摘要後其他欄位相等。B 三者同為原 UTC 摘要，完整 Decision 相等。 |
| 來源時間、排序及精度 | `test_same_instant_same_digest_and_decision`、`test_naive_timestamp_cannot_use_the_host_timezone` | 分別和同時改 Profile.valid_until、Listing.risk_as_of、Offer.valid_from、Offer.valid_until，以兩種偏移和原序、反序比對 UTC。A 十例摘要不等，B 全相等且保留原 Profile 時區。無時區的 Profile 期限在 A 比較時被拒絕，B 在序列化時即拒絕。 |
| 查詢與訂閱交接 | `get`、`_view`、`subscription_input`、`test_offset_changes_preserve_reads_refresh_handoff_and_receipts` | UTC+8 建立評估與選擇後改用 UTC 和跨日 UTC−5。A 首讀 `evaluation_stale`，原交接查無。B 職員及會員結果完整相同，保有合資格候選、交接 ID、評次及固定報價。 |
| 刷新與原鍵重播 | 同例及補充探針，`refresh_tracked`、`_update`、`_close_handoff`、`_record`、`_command` | A 刷新前後評次 1 → 2，工作區版本 3 → 4，活動、audit、outbox 各 2 → 3，收據維持 2，原交接關閉。B 保持 1 次、版本 3、活動與 audit、outbox、收據各 2，交接仍可用。評估及選擇原鍵均重播原結果，整份儲存快照相等。 |
| 真正時間或版本變動 | `test_real_change_invalidates_even_if_still_eligible` | 四種時間各移動 1 微秒，或變動 Profile 版、上架與對應方案的 listing 版、offer 版。兩版皆立即阻擋舊交接，刷新恰新增一評次、一稽核及一事件，維持 eligible 仍換摘要。歷史與原收據保留，重播不重開交接。 |
| 到期與生效瞬間 | `_evaluate`、`test_time_alone_can_still_expire_a_selection`、`test_offer_starts_at_the_exact_instant` | 兩版皆在 Profile 或方案截止瞬間失效，風險快照恰滿 30 天仍有效，再過 1 微秒失效。只走時鐘時摘要不變，失效後刷新為 needs_review。方案生效前 1 微秒不可用，生效當下可用。 |
| 同版審查及必要 CI | PR、Supervisor handoff 與 GitHub bus | 待 Claude 獨審及同候選 CI。PR head、各 job 實際 checkout 及合併 SHA 分開核對。 |

另以 B 的 [QA scenario](../../../qa/test_ux_v4_matching.py) 在程序內執行 TestClient 探針，先用 `ready_profile`、`catalog`、`world.tick()` 及會員本人選擇 model-a，再反轉兩個列表，風險及方案終點轉 UTC−5，起點轉 UTC+8。刷新前後職員 GET、ETag、會員 GET、選擇重播及 `subscription_input` 相同，`matching_snapshot` 保持評次 2、收據 1、稽核 3、outbox 3，退出 0。這組包含合成種子評次，與專測分開計數。

[原路由](../../../apps/api/src/modules/matching/http.py) 仍由 `resolve_context`、`_staff` 及 `_member` 核對審查員與會員本人。`/api/v1/customers/{customer_id}/portfolio-matching` 及 `/api/v1/member/portfolio-matching` 沿用 [OpenAPI](../../../api/openapi.yaml) 的 `PortfolioMatchingStaffView` 與 `PortfolioMatchingMemberView`。[訂閱端](../../../apps/api/src/modules/subscriptions/service.py) 的申辦及 `guard_terms` 仍檢查原交接，`_eligible_after_review` 仍沿用 `evaluate`。未修改畫面、共享 API、事件、RBAC、migration 或外部專案。

## 可重跑檢查

Python 3.12.3、pytest 9.2.0、Node 22.23.5。沿用 Starlette TestClient 的 httpx 棄用警告。各 Python 目錄分開執行。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
check_cases() { python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
check_cases tests/modules/matching/test_ux5_equivalent_instants.py
check_cases tests/modules/matching
check_cases tests/modules/kyc_suitability
check_cases qa/test_ux_v4_matching.py qa/test_ux_v4_subscriptions.py qa/test_platform_runtime.py qa/test_synthetic_world.py
node --test --test-concurrency=1 --test-reporter=tap tests/modules/matching/*.test.mjs
python3 scripts/validate_contracts.py
python3 scripts/validate_sql.py
python3 database/tools/verify_database.py --standalone
python3 -m longhao_platform.main --check
python3 scripts/validate_docs.py
python3 scripts/check_public_repository.py
git diff --check 0e4184e3...HEAD
```

| 版本及檢查 | 退出碼 | 實跑結果 |
| --- | --- | --- |
| A 專測，另加 `--tb=line -rf` | 1 | 12 過、12 敗、0 略過。失敗落在單一 Profile、十組來源與查詢。 |
| B 專測 | 0 | 24 過、0 敗、0 略過。`TZ=Asia/Taipei` 與 `TZ=America/New_York` 各重跑 24 過，不重複計入總數。 |
| B matching 全部 Python，含專測 | 0 | 83 過、0 敗、12 略過。僅 hosted 多連線 PostgreSQL 的 [migration](test_ux5_matching_migration.py) 4 例及 [recovery](test_ux5_postgres_recovery.py) 8 例。 |
| B kyc_suitability、QA 四檔、matching Node / DOM | 各 0 | 各 34、40、95 過，均 0 敗、0 略過。QA 包含身分隔離、拒絕、競爭重試與訂閱。 |
| B 正式契約、SQL 語法、合成宿主載入 | 各 0 | 240 operations、407 schemas、64 events、447 正例、475 反例。SQL 14 檔 2819 句。14 模組載入、0 broken。 |
| B 單使用者 PostgreSQL 16.2 | 0 | 10 份正式 migration 含 0008、合成 seed、52 項斷言、1 筆 outbox schema 與摘要驗證。無多連線或執行期 RLS 證據。 |
| B 加本文件後的文件、公開倉庫及空白檢查 | 各 0 | 文件 224 案、182 列。公開倉庫定向檢查 2087 檔。三個授權路徑無空白錯誤。 |

## 待驗

本機未做 hosted 多連線 PG、瀏覽器、Windows Edge 或外部來源驗收。保留母卡 UX5-FOUNDATION、完整 UC-03-A/B/C、S03.1、S03.2、E2E-01/02/07、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。正式 Profile、Catalog、方案來源、公司核定與期限政策仍依母卡及 BIZ-KYC-01 辦理。
