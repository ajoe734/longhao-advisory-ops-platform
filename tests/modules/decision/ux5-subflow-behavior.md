# UX5-DECISION-DEV-10　UC-05-A 至 D 子流程逐案行為驗證

接回 [UX5-DECISION 工作包](../../../project/ux-v5-workpackets/UX5-DECISION.md)第 4 節的 UC-05-A、B、C、D，對應 W01 至 W04。規格另據 [UC_05.txt](../../../docs/ux-v5/text/UC_05.txt)。原卡 UX5-DECISION 的狀態、候選、外部驗收與 UX5-FOUNDATION 相依不變。

**八個案例都有實際測試，但對照規格仍有十一項產品缺口（G1 至 G11），不能視為八案全部驗收通過。** 建議先處理三項會影響簽署或研究依據的缺口：

- G1：決策交給研究之後來源才撤銷，分析師仍可完成簽署並發布，決策案件也不顯示撤銷。會員端的交付會被擋下。
- G3：來源補來的新版即使已核驗，也沒有採用的操作。案件只能沿用原版繼續研究。
- G2：撤銷時若已對客，案件不顯示受影響的發布件與受眾，也沒有轉往 UC-08 的關聯。

本卡只新增測試與本文，未改產品程式、契約或 CI。

> 後續：G1 至 G11 已由母卡 UX5-DECISION 處理，結果與仍保留的限制見 [ux5-decision.md](ux5-decision.md)。以下保留 DEV-10 當時的紀錄，末段的重現程式使用示意欄位，不適用於現行契約。

## 版本與執行結果

- 分支 `claude/ux5-decision-dev-10`，PR #492。上一個候選 `dcc83f75ca1037bc6d7803ad7f16412f9778f549` 的基底是 `origin/dev@7e06ced1`。
- 本次實跑版 `70eedfc1cd703720dee2166b2352ebe22325e826`，是上一個候選與 `origin/dev@9f242240df8eeb9b8d04905d643dabf1c0956235` 的一般合併，已含 `1a0bc9fbe879792302c66c3881303249fb5f3f9f`。兩個指定檔案在合併前後內容相同，其後只提交本文。
- 候選完整 SHA 記於 PR head 與 handoff 的 `candidate_sha`，因為文件無法寫入自己的 commit。相對 `dev` 的差異只有本文與測試檔。
- 環境為本 VM，版本庫 `.venv` 的 Python 3.12.3、pytest 9.2.0，以及 `pgserver` 內附的 PostgreSQL 16.2。全用合成資料，未啟動伺服器、瀏覽器或 Compose。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1
PY=<版本庫根目錄>/.venv/bin/python
# S：儲存測試清單檢查
$PY -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage
# T：本卡新增案例
$PY -m pytest -q -rs -p no:cacheprovider tests/modules/decision/test_ux5_subflow_behavior.py
# R1、R2：兩個模組全套，R1 含 T。本次 R1 依下表逐段執行，合起來就是整個目錄
$PY -m pytest -q -rs -p no:cacheprovider tests/modules/decision
$PY -m pytest -q -rs -p no:cacheprovider tests/modules/pantheon_intake
# Q：本文引用的既有 v4 案例
$PY -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_decision.py
# G：缺口重現，由本文末段取出，不屬於版本庫測試
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/decision/ux5-subflow-behavior.md > /tmp/ux5_decision_gaps.py
$PY -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_decision_gaps.py
```

| 命令 | 退出碼 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | ---: | --- |
| S | 0 | 1 | 0 | 0 | 另有 45 例未選取 |
| T | 0 | 13 | 0 | 0 | 九個函式，其中三個含參數化案例 |
| R1a | 0 | 37 | 0 | 0 | `test_ux5_source_recovery.py`、`test_ux5_source_authority.py`、`test_ux5_snapshot_consistency.py` |
| R1b1 | 0 | 43 | 0 | 0 | `test_ux5_shared_research_support.py` |
| R1b2 | 0 | 23 | 0 | 0 | `test_ux5_host_registration.py` |
| R1b3 | 0 | 6 | 0 | 0 | `test_ux5_persistent_composition.py` |
| R1c | 0 | 38 | 0 | 0 | `test_ux5_postgres_recovery.py`、`test_ux5_postgres_composition.py`，含本機 PostgreSQL 案例 |
| **R1 合計** | 各段皆 0 | **160** | 0 | 0 | T 加上述五段，與整個目錄的收集數 160 相符 |
| R2 | 0 | 110 | 0 | 0 | 含本機 PostgreSQL 案例 |
| Q | 0 | 21 | 0 | 0 | 既有回歸 |
| G | 1 | 0 | 11 | 0 | G1 至 G11 各一例，全部在規格斷言處失敗 |

R1 分段是因為單次命令有 10 分鐘上限。R1b 的三個檔案原本合跑，當時機器另有其他測試在跑，逾時中止（退出碼 143，中止前 63 例通過、沒有失敗），該次不計入，改為逐檔重跑。S 與 T 以外的命令另加 `-W ignore`，只隱藏套件棄用警告。前次工作階段留下的 R1 沒有退出碼，也未引用。

本卡新增案例沒有 `skip` 或 `xfail`。G 的 11 例失敗是尚未補上的產品缺口，不計入通過數。

上一個候選的 hosted CI 是 `contracts-and-documentation`、`database-runtime-and-isolation` 通過，`ux5-uat` 失敗。失敗的只有 `covers_all_storage` 一例，原因是當時 `dev` 有 agora_review 與 compliance 兩個測試檔未登錄，與本卡檔案無關。#494 已補登並含於本次基底，即上表的 S。新候選的 hosted CI 與 Antigravity2 獨審由候選流程記錄，本文不預填。

上一個候選另在執行期替換產品函式，做了 13 種破壞，對應的案例都會失敗：略過來源撤銷通知、證據核對、方向、假設時效、職務權限、會員歸屬或投資公司核對，把查詢逾時當成查無，衝突不阻擋，重複建立研究，結案後可續做，重播回傳非原收據，以及會員端交付不查決策來源。產品檔案沒有修改，破壞程式未納入版本庫。測試檔自該次之後沒有變更，本次未重做。

## 八案對照

測試名稱省去 `test_`。未註明檔案者都在 [test_ux5_subflow_behavior.py](test_ux5_subflow_behavior.py)。「已符合」只指所列行為。

| 案例 | 本卡測試 | 直接引用的既有測試 | 已符合 | 需修改 | 缺 |
| --- | --- | --- | --- | --- | --- |
| UX5-UC-05-A-N01 | `a_n01_a_new_event_becomes_one_research_case_with_a_named_analyst` | V4 `verified_intake_and_dedup`、`supervisor_assigns_member_case_to_eligible_analyst_and_opens_real_m06_conversation` | 收件、接手、交接、指派到 S06.1 檢視，全程一案一研究。各時點分列，退回有明確結果 | 無 | G10 |
| UX5-UC-05-A-E01 | `a_e01_a_refused_source_creates_no_work_and_the_same_event_returns_once`（三例） | V4 `member_binding_missing_and_mismatch_are_isolated_and_recoverable` | 未上架、投資公司不符、會員歸屬不符都不產生可簽的工作。修正後原事件以原鍵進案，只建一案 | G5，**模型來源被拒時不留紀錄** | 無 |
| UX5-UC-05-B-N01 | `b_n01_a_resend_adds_no_work_and_a_different_content_is_verified_first` | SR `resend_after_handoff_stays_duplicate_without_new_research_work`、SA `authoritative_a_is_independent_of_arrival_and_resolution` | 同內容重送不新增研究、事件或版本。同編號異內容隔離，研究暫停，主管依權威結果維持原版後續做原研究案 | G11 | G3，**無法採用新版** |
| UX5-UC-05-B-E01 | `b_e01_an_unknown_answer_keeps_the_case_blocked_until_the_same_event_is_answered` | SA `unavailable_or_wrong_authority_never_confirms_and_recovers_on_same_case`、`every_timeout_is_atomic_and_resolved_replay_keeps_conclusion` | 顯示查詢時間與待查原因，續查同一事件，查明後原研究案恢復 | 無 | G2、G4 |
| UX5-UC-05-C-N01 | `c_n01_the_source_supplements_and_the_same_case_reaches_research`、`c_n01_a_lapsed_source_closes_the_case_and_only_a_new_event_starts_again`（兩例） | SA `dated_authority_notice_stops_dispatch_after_reregistration`、SR `act_time_expiry_closes_the_case_and_reactivation_requires_a_new_event` | 要求補件、來源補送、核驗、恢復到同一研究案，原時點不回填。交接前過期或撤銷即結案，只能以新事件重開 | G1、G6 | G3、G7 |
| UX5-UC-05-C-E01 | `c_e01_a_withdrawn_source_stops_access_and_later_research_cannot_erase_it` | PR `source_withdrawal_keeps_prior_block_and_original_event` | 撤銷後會員立即不能再讀。撤銷記入案件後，來源恢復或補件都不能抹除。UC-08 撤回保留原版本、受眾數與交付紀錄 | G1，**要靠異內容重送才會記入案件** | G2 |
| UX5-UC-05-D-N01 | `d_n01_one_report_supports_two_decisions_but_signs_neither` | SS `valid_shared_research_reused_by_model_and_multiple_members_persists_across_sqlite_restart`、`model_scoped_decision_research_reusable_only_by_same_model_portfolio` | 一份報告支持模型與會員兩個決策，引用精確到版本與摘要。原簽署不涵蓋新決策，新決策須另行覆核簽署 | 無 | G8 |
| UX5-UC-05-D-E01 | `d_e01_an_unfit_report_is_excluded_until_a_new_report_supports_the_decision`（兩例） | SS `opposite_direction_and_hold_reports_are_excluded_and_rejected_at_link`、`expired_or_invalidated_assumptions_exclude_report_even_while_report_is_valid`、`post_listing_invalidation_rejects_link_research_with_zero_handoff_side_effects` | 同標的但方向相反或假設過期者不列出，直接指定也被拒。新報告可供引用，原報告的發布與會員閱讀資格不變 | 無 | G9 |

檔案縮寫：V4 為 [qa/test_ux_v4_decision.py](../../../qa/test_ux_v4_decision.py)，SR 為 [test_ux5_source_recovery.py](test_ux5_source_recovery.py)，SA 為 [test_ux5_source_authority.py](test_ux5_source_authority.py)，SS 為 [test_ux5_shared_research_support.py](test_ux5_shared_research_support.py)，PR 為 [test_ux5_postgres_recovery.py](test_ux5_postgres_recovery.py)。

C-N01 的「補來源」目前是指：新版證據以隔離版本留存並完成核驗，案件恢復後研究依據仍是原版（G3）。

## 驗收項目與核對方式

| 驗收 | 核對內容 |
| --- | --- |
| 正式收件入口 | 每案都從簽章的 `POST /api/v1/decision-events` 開始，再由員工路由接手、補件、恢復與交接。儲存只讀取計數，沒有寫入草稿或決策狀態 |
| 副作用次數 | 逐步核對案件、稽核、事件、收據、收件鍵、隔離、候選、研究案、報告版本與發布件，共十項。每個成功的員工命令恰好增加一筆稽核、一則事件與一筆收據，交接另加一筆候選與一個研究案 |
| 重送與衝突 | 相同內容只多一個收件鍵。相同編號不同內容回 409 `DECISION_HASH_CONFLICT`，原稿不變，兩份內容與權威摘要並列 |
| 版本與原收據 | 每個成功命令版本恰好加一，舊版本回 412。後續狀態改變後，以原鍵重送仍得原收據，且零寫入（A-N01、B-N01、C-N01、D-N01） |
| 無權限拒絕 | A：業務、覆核員、非負責人與自行指派。B：分析師自行處置衝突。C：非負責人恢復、業務撤回發布。D：業務引用、未授權者讀會員案。被拒的決策命令均為零寫入，案件不變 |

合成替身為來源登錄、會員歸屬、證據與來源權威，都只改變「來源怎麼回答」。身分與簽署供應商沿用合成環境。本卡案例使用記憶體 SQLite，沒有在 PostgreSQL 執行八案。

## M05 收件儲存：注入與重建讀回

**既有測試已涵蓋，本卡沒有重做。** 這些案例都在本次 R1、R2 內實跑。

| 項目 | 測試識別碼 |
| --- | --- |
| 非合成模式注入決策儲存，拒絕缺件與不受信任的替代品 | `test_ux5_host_registration.py::test_m05_registers_decision_once`、`::test_missing_or_untrusted_m05_dependencies_fail_before_mount`、`::test_synthetic_is_explicit_and_exclusive` |
| 非合成模式注入候選儲存，不建立記憶體儲存 | `tests/modules/pantheon_intake/test_ux5_postgres_recovery.py::test_decision_host_serves_candidates_from_postgres_across_outage_and_restart`、`::test_synthetic_mode_still_refuses_an_injected_repository` |
| 決策、候選與型錄三個儲存同時注入，缺一不掛載 | `test_ux5_postgres_composition.py::test_one_missing_or_untrusted_store_mounts_nothing` |
| 以新程序重建後讀回並重播原收據 | `test_ux5_postgres_composition.py::test_rebuilt_host_reads_and_replays_all_three_stores`、`test_ux5_host_registration.py::test_outage_then_recover_and_replay_in_fresh_process`、`tests/modules/pantheon_intake/test_ux5_postgres_recovery.py::test_every_collection_survives_a_restart_in_a_separate_process` |

`apps/api/src` 與 `workers` 內沒有程式指定 `runtime.decision_host` 或 `runtime.pantheon_repository`，正式部署的啟動接線仍待提供。這與 [DEV-8 紀錄](ux5-postgres-composition.md)一致。

## 缺口

G1 至 G11 都以末段程式在實跑版重現。每例斷言規格預期，因此**目前全部失敗**，修好後應轉為通過。新欄位與操作名稱只作示意，由契約負責人決定。「決策服務」指 `apps/api/src/modules/decision/service.py`。

| 編號 | 分類 | 輸入 | 實際輸出 | 規格預期 | 涉及檔案 |
| --- | --- | --- | --- | --- | --- |
| G1（C-N01、C-E01） | 需修改 | 決策已交接並指派，來源權威回覆撤銷，再走完覆核與簽署 | 發布件 `published`、受眾 1。該筆交付為 `suppressed`，會員未收到。案件仍為 `handed_off`，`source_block` 為空 | 來源撤銷後對客輸出暫停，不能再簽署 | `apps/api/src/modules/research/http.py` `get_case_for_review`；`apps/api/src/modules/publication/audience.py` `resolve_signed_audience`；決策服務 `_actions`，指派後沒有會重查來源的操作 |
| G2（B-E01、C-E01） | 缺 | 已發布後撤銷，且撤銷已記入案件 | 案件回應沒有發布件或受眾，發布件仍為 `published` | 顯示受影響發布件與受眾，轉 UC-08 評估 | 決策服務 `_view`、`_block_source`；`api/openapi.yaml` `DecisionCase`；`apps/admin/src/features/decision/DecisionDetails.tsx`。與 UX5-DELIVERY 協調 |
| G3（B-N01、C-N01） | 缺 | 來源補送第 2 版並加一份證據，權威查詢為 `confirmed` | 主管只有 `retain_original`。處置後事件仍是第 1 版、一份證據 | 可採用經核驗新版，舊版保留 | 決策服務 `act`、`_actions`、`STAGES`；`api/openapi.yaml` `DecisionActionCode` |
| G4（B-E01） | 缺 | 只想續查原事件，尚不處置 | 422 `DECISION_SCHEMA_INVALID`。只能等來源重送，或由主管送出含處置理由的 `retain_original` | 維運可續查同一原事件 | 同 G3，加決策服務 `_query`。維運角色對應待權責核定 |
| G5（A-E01） | 需修改 | 未上架模型送來事件 | 403 `DECISION_SOURCE_SCOPE`，沒有稽核，也沒有隔離紀錄 | 顯示來源不可用，並交由來源權責人修正 | 決策服務 `ingest`；`apps/api/src/modules/decision/intake.py` `verify_source`；`api/openapi.yaml` `DecisionSourceQuarantine` |
| G6（C-N01 步驟 1） | 需修改 | 收件後證據不能讀取，分析師接手 | 422 `DECISION_EVIDENCE_INVALID`，沒有指出是哪一份。案件不留缺證標記 | 顯示缺少哪份資料、來源時間與引用決策 | `intake.py` `verify_evidence`；決策服務 `act` |
| G7（C-N01 步驟 2） | 缺 | 補件理由只寫「請補件」；另附具體項目與截止時間 | 前者 200，後者 422 `DECISION_SCHEMA_INVALID` | 必須指向欄位、資料期或引用，並有截止時間 | `api/openapi.yaml` `DecisionInboxAction`；決策服務 `act`；`DecisionDetails.tsx`。期限規則待核定 |
| G8（D-N01 步驟 1） | 缺 | 讀取可引用的報告候選 | 只有標題、版本、摘要與簽署、發布時間 | 一併展示方向、假設、風險與適用時間 | `apps/api/src/modules/decision/research.py` `find_shared`；`api/openapi.yaml` `DecisionFormalResearch` |
| G9（D-E01） | 缺 | 同標的報告方向相反 | 候選為空，也沒有說明。指定引用時只回一句通用原因 | 排除並指出不適用原因 | 同 G8，加 `DecisionDetails.tsx` |
| G10（A-N01 步驟 2） | 缺 | 讀取待辦清單 | 每列沒有負責人與處理期限，須逐案打開 | 看得出未分派件、負責分析師與期限 | 決策服務 `summary`；`api/openapi.yaml` `DecisionCaseSummary`。自動分派與時效規則待核定 |
| G11（B-N01 步驟 1） | 需修改 | 同一事件重送 | 回應標示 `duplicate`，但時間是首次收件時間。儲存只留下收件鍵，沒有重送時間 | 新增一筆收件回執，連回原案 | 決策服務 `ingest`；`apps/api/src/modules/decision/repository.py` `ingest_keys` |

G1 只重現模型決策。讀碼可見會員決策的研究授權（`authorize_research`）同樣沒有查詢事件層級的撤銷通知，但本卡未重現。

另有一項既有行為供原卡確認：模型登錄在收件後被移除或更正，案件會直接成為 `source_withdrawn` 且不能恢復（SR `model_source_withdrawn_from_registry_blocks_existing_case_actions`）。這與 A-E01「重驗來源後進原事件」只在收件前一致，本卡未列為缺口。

## 保留給原卡

S05.1、S05.2 畫面與瀏覽器驗證、真實來源權威與 Pantheon 接線、八案的 PostgreSQL 執行，以及最終驗收均未由本卡完成。合併後由 Supervisor 依上表決定續派。

## 缺口重現程式

```python
from longhao_platform.synthetic_seed import SERVICE_CODE, Seeder, onboard_customer, seed_configuration
from qa.test_ux_v4_decision import action, event_from, platform, post_event
from qa.test_ux_v4_research import publish_decision
from tests.modules.decision.test_ux5_subflow_behavior import (
    SUPERVISOR, commit, confirm, footprint, fresh_evidence, handed_off, in_queue, notify, opened_for, read,
    receive, shared_report, subscribe,
)


def test_g1_a_withdrawn_source_stops_signing_and_publication(platform):
    client, world = platform
    seeder = Seeder(client, world)
    customer = onboard_customer(seeder, seed_configuration(seeder), "member-a", "合成會員甲", "+886900008712")
    event = event_from(client, "model")
    subscribe(world, seeder, customer, event["portfolio"]["portfolio_ref"])
    accepted, assigned = handed_off(client, world, event)
    notify(world, event, "withdrawn")
    try:
        publish_decision(client, world, assigned.json(), SERVICE_CODE)
    except AssertionError:
        pass  # Any refusal on the way is the expected outcome.
    case = read(client, accepted["decision_case_id"], SUPERVISOR).json()
    published = [(row.state, row.recipient_count) for row in world.modules["M08"].repository.snapshot().publications.values()]
    delivered = [(row["state"], row["accepted_at"]) for row in seeder.call("service-agent", "GET", "/deliveries").body["items"]]
    assert published == [], (delivered, case["state"], case["source_block"])


def test_g2_a_withdrawal_after_publication_lists_what_customers_received(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    publish_decision(client, world, assigned.json(), SERVICE_CODE)
    (publication,) = world.modules["M08"].repository.snapshot().publications.values()
    notify(world, event, "withdrawn")
    post_event(client, {**event, "event_version": 2, "rationale": "觸發查核"})
    record = read(client, accepted["decision_case_id"], SUPERVISOR)
    action(client, record, "retain_original", actor=SUPERVISOR)
    closed = read(client, accepted["decision_case_id"], SUPERVISOR)
    assert closed.json()["state"] == "source_withdrawn"
    assert publication.id in closed.text


def test_g3_a_verified_new_version_can_be_adopted(platform):
    client, world = platform
    event = event_from(client, "model")
    taken = commit(client, world, read(client, receive(client, world, event)["decision_case_id"]), "take")
    commit(client, world, taken, "request_evidence")
    supplied = {**event, "event_version": 2, "evidence": [*event["evidence"], fresh_evidence(world, "g3")]}
    confirm(world, supplied)
    post_event(client, supplied)
    record = read(client, taken.json()["id"], SUPERVISOR)
    assert record.json()["conflicts"][0]["query_state"] == "confirmed"
    kept = action(client, record, "retain_original", actor=SUPERVISOR)
    adopted = kept.json()["event"]["event_version"], len(kept.json()["event"]["evidence"])
    assert adopted == (2, 2), record.json()["allowed_actions"]


def test_g4_the_original_event_can_be_queried_without_deciding(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    post_event(client, {**event, "rationale": "來源內容不同"})
    record = read(client, accepted["decision_case_id"], SUPERVISOR)
    confirm(world, event)
    queried = action(client, record, "query_source", actor=SUPERVISOR)
    assert queried.status_code == 200, queried.text


def test_g5_an_unlisted_model_leaves_a_visible_refusal(platform):
    client, world = platform
    intake = world.service("M05", "delivery_decisions").intake
    event = event_from(client, "model")
    del intake._sources[world.tenant_id, event["portfolio"]["portfolio_ref"]]
    before = footprint(world)
    assert post_event(client, event).json()["code"] == "DECISION_SOURCE_SCOPE"
    assert footprint(world) != before or in_queue(client, event, SUPERVISOR)["source_quarantine"], "no audit, no quarantine"


def test_g6_the_case_shows_which_evidence_is_missing(platform):
    client, world = platform
    event = event_from(client, "model")
    record = read(client, receive(client, world, event)["decision_case_id"])
    asset_id = event["evidence"][0]["asset_id"]
    del world.assets[asset_id]
    refused = action(client, record, "take")
    after = read(client, record.json()["id"]).json()
    assert refused.json()["code"] == "DECISION_EVIDENCE_INVALID"
    assert asset_id in refused.text or after["source_block"], (refused.json()["detail"], after["version"], after["state"])


def test_g7_a_request_names_the_missing_items_and_a_deadline(platform):
    client, world = platform
    taken = commit(client, world, read(client, receive(client, world, event_from(client, "model"))["decision_case_id"]), "take")
    vague = action(client, taken, "request_evidence", reason="請補件")
    precise = action(client, vague if vague.is_success else taken, "request_evidence",
                     items=[{"field": "data_at", "note": "資料期"}], due_at="2026-12-31T00:00:00Z")
    assert (vague.status_code, precise.status_code) == (422, 200), precise.text


def test_g8_a_candidate_report_shows_why_it_fits(platform):
    client, world = platform
    shared_report(client, world)
    (candidate,) = opened_for(client, world, "model", "analyst").json()["formal_research"]
    missing = {"direction", "assumptions", "risks", "valid_until"} - candidate.keys()
    assert not missing, sorted(candidate)


def test_g9_an_excluded_report_is_listed_with_its_reason(platform):
    client, world = platform
    old = shared_report(client, world, direction="short")
    opened = opened_for(client, world, "model", "analyst")
    refused = action(client, opened, "link_research", report_version_id=old["report_version_id"])
    assert old["report_version_id"] in opened.text, (opened.json()["formal_research"], refused.json()["detail"])


def test_g10_the_queue_shows_who_is_responsible_and_until_when(platform):
    client, world = platform
    event = event_from(client, "model")
    commit(client, world, read(client, receive(client, world, event)["decision_case_id"]), "take")
    (row,) = in_queue(client, event)["items"]
    assert {"owner_actor_id", "due_at"} <= row.keys(), sorted(row)


def test_g11_each_resend_is_kept_with_its_own_time(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    before = read(client, accepted["decision_case_id"]).json()
    repeated = post_event(client, event).json()
    after = read(client, accepted["decision_case_id"]).json()
    assert repeated["received_at"] != accepted["received_at"] or after != before, repeated
```
