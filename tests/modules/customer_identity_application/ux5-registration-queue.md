# UX5-PROFILE-DEV-5｜網站收件授權清單

接回 [UX5-PROFILE-W01](../../../project/ux-v5-workpackets/UX5-PROFILE.md) 的 UC-01-A／B／C、S01.1。交付範圍是 M01 服務內的最新收件摘要查詢。每筆仍待依制度判斷是否需要人工核對。此處沒有核對結論、有效 Profile 或權益投影。

## 基準與候選

- 分支 `codex/ux5-profile-dev-5`，開工同步後 `origin/dev` 與 HEAD 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。查核當時其餘 in_progress 寫入範圍、工作樹、開啟中 PR、各分支 M01 歷史，未見其他清單候選或相同路徑寫入者。
- [服務](../../../apps/api/src/modules/customer_identity_application/service.py)與[測試](test_ux5_registration_queue.py)的實跑版本為 `ae9a8963dfc0fafd73e2bb8d41cc3209b8d62870`。送審提交僅新增本文件。在本次 PR 分支以 `git log -1 --format=%H -- tests/modules/customer_identity_application/ux5-registration-queue.md` 取得候選完整 SHA，與 PR head、原生 handoff 的 `CANDIDATE_SHA` 核對。獨審、CI、merge 分別由 reviewer 與 GitHub bus 留證。

| 已完成的相鄰卡 | 已審候選／合入 dev | 核對差異與保留行為 |
|---|---|---|
| DEV #127 | `eb4062f9`／`2dadb61e` | Customer360 指定 ID 讀取、比較來源版本。申辦清單不能列出網站收件 |
| DEV-2 #140 | `c999af56`／`b2431440` | 單筆詳情選讀原要求、通知回執與工作恢復。未結判定沿用 `StoreState.open_corrections` |
| DEV-3 #144 | `985e2fd4`／`e68c54ed` | MergeReview 保留異人覆核草稿 |
| DEV-4 #161 | `9da44916`／`f18d0c68` | 更正草稿依原送出內容、版本與要求確認後清除 |

## 查詢與接線約定

`CustomerIdentityApplicationService.list_legendflow_registrations(context, *, state_filter=None, customer_id=None, has_open_correction=None, cursor=None, limit=50, correlation_id=None)` 回傳 `ServiceResponse`。伺服器在同一次 `repository.atomic` 內查詢並記錄成功讀取。

- 每頁先走 `_authorize_registration_reader`，租戶只取自 `ActorContext`。既有 staff 讀者為 cms_operator、cms_supervisor、kyc_reviewer、suitability_reviewer、internal_auditor、platform_admin。僅 cms_operator 可見及篩選布林值 `has_open_correction`。其他讀者的游標也不包含更正狀態。無權時拒絕，不給列數或版本。
- 以 `registration_latest_versions[(tenant, registration_id)]` 指到 `registrations[(tenant, registration_id, version)]`，先取最新才篩選。無索引的歷史版本不列入。指標缺件或實體租戶、收件 ID、版次錯置時回報來源不可用，禁止退讀舊版或回空清單。
- `state_filter` 依收件的 `state` 選取 unsubmitted、sync_failed、attachment_unreadable、data_inconsistent 或 validated，並可與客戶 UUID、未結條件取交集。預設保留五種狀態。validated 僅表示來源檢查結果。收到新版或通知送達都不會結清原要求。
- 回應只有 `items`、`as_of`、`next_cursor`。每列由 `_registration_summary` 明列 id、customer_id、version、event_id、event_version、answers_version、submission_state、state、occurred_at、created_at 及有權時的未結旗標。區分網站事件時間和本地收件時間。答案、文件、資產、校驗值、同意內容、更正理由、回執及可執行動作均不展開。保留 `get_legendflow_registration` 查詳情，需比對收件版本，問卷標籤可重用。
- 依 [API 清單規則 §6](../../../docs/09-api-events.md) 按本地 `created_at, id` 升冪，limit 1–200。首查時間固定為各頁 `as_of`。游標以 M01 HMAC 綁定租戶、讀者、用途、更正可見性、篩選、排序、時間、位置及符合條件的有序版本與可見未結旗標。允許換頁大小。末頁或空集合回 `next_cursor=null`。異動其他租戶或查詢範圍外的資料不影響續頁。
- 每次續頁重查同一範圍。加入、離開、換版或可見未結旗標改變時，即使時間相同也回 409 `registration_list_changed`。呼叫端須丟棄舊頁，從首查重取。竄改或跨範圍游標回 422。沒有保存另一份清單或歷史快照。

## 驗收對照

| 觸發／驗收 | 正式入口與反例 | 觀察結果 |
|---|---|---|
| 本租戶最新收件 | `receive_legendflow_registration` → `get_legendflow_registration` → 新清單，見 `test_list_discovers_latest_receipts_without_knowing_an_id` | 基準雙租戶同 ID、兩版本，詳情只傳回指定筆第 2 版，清單 AttributeError。修正後各租戶僅見自有最新版本，跨租戶客戶條件等同查無符合項 |
| 分頁及篩選 | `test_stable_filtered_pages_*`、`test_changed_result_*`、`test_invalid_filters_*` | 同時收件依 ID 打破平手，逐頁串接等於一次讀完。重播同頁一致，已讀或未讀換版、移出篩選、新件進入均要求重取 |
| 拒絕與隔離 | `test_read_authorization_*`、`test_cursor_is_bound_*`、`test_other_readers_*`、`test_mislinked_latest_row_*` | 非讀者、客戶、服務身分含同名角色均拒絕。換租戶、人員、用途、條件、撤權及錯置資料均無收件或統計外洩 |
| 正常、異常與空結果 | `test_empty_and_populated_*`、`test_source_exceptions_*`、`test_only_indexed_versions_*` | 精確比對欄位與交易前後完整 StoreState。空頁與非空頁各增加一筆 `m01.list_legendflow_registrations` 稽核，新增更正、工作、業務 outbox 均為 0。四種異常保持原狀 |
| 更正恢復與原版本 | `test_open_request_stays_*` 經原命令與 `LegendFlowCorrectionWorker`，另跑原更正、Profile 與離線 UI 回歸 | 排隊與 sent 都待結。同問卷標籤第 2 版到達，單筆仍讀到第 1 版的原要求，未建立新通知或核對結論 |
| 同候選驗證 | Codex 交 Claude 唯讀獨審，核對同 SHA CI | 待獨立審查及 CI 證據。未自行核准、合併或代驗母卡 |

## 可重跑證據

從工作樹根目錄使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5。先設定下列變數。所有資料為合成，使用 M01 的 InMemoryRepository、合成身分與證據、local adapter。既有整合測試使用程序內 TestClient，離線 UI 使用 Vite 與 jsdom。

```bash
export PYTHONPATH=.:apps/api/src
suite=tests/modules/customer_identity_application
testfile=$suite/test_ux5_registration_queue.py
```

| 執行版本與命令 | 退出碼與結果 |
|---|---|
| 基準程式加入 `521faa7bfa5dce14a586ea82b8c5be36bcfe1dd7` 的單一反例，`python3 -m pytest -q -rs "$testfile" --tb=short` | 1，1 failed，0 skipped。正式收件及詳情成功後缺清單方法。實作 `ae30c75d` 同命令 0，1 passed，0 skipped |
| `fa76f181` 執行 `python3 -m pytest -q -rs --tb=short "$suite" qa/test_ux_v4_profile.py` | 2，兩目錄同名 conftest 導致 5 個收集錯誤，0 實跑。依 CI 拆開執行，M01 105、Profile 13 通過，0 skipped。隨後補租戶錯置反例、限定快照簽章範圍，下列各列於 `ae9a8963` 重跑 |
| `python3 -m pytest -q -rs --tb=short "$testfile"` | 0，33 passed，0 failed，0 skipped |
| `python3 -m pytest -q -rs --tb=short "$suite/test_ux5_correction_recovery.py"` | 0，11 passed，0 failed，0 skipped |
| `python3 -m pytest -q -rs --tb=short "$suite"` | 0，106 passed（含前兩列），0 failed，0 skipped |
| `python3 -m pytest -q -rs --tb=short qa/test_ux_v4_profile.py` | 0，13 passed，0 failed，0 skipped |
| `node --test "$suite"/ux5-*.test.mjs` | 0，45 passed，0 failed，0 skipped，0 cancelled |
| `python3 scripts/validate_contracts.py` | 0，既有 240 operations、406 schemas、64 events，正例 447、反例 475。清單尚未納入契約 |
| `python3 scripts/check_public_repository.py` | 0，送審文件加入前檢查 1502 個路徑，加入後 1503 個路徑 |

TestClient 的各次執行有一項 Starlette／httpx 棄用警告。沒有啟動產品、預覽、瀏覽器測試服務或 Compose。

## 回到母卡的工作

**HTTP、共用契約、我的工作與 Customer360 清單接線均未完成。** 目前 `http.py:M01Controller`、`api/openapi.yaml`、RBAC 與 `FetchM01Api.getLegendFlowRegistration` 仍只提供指定收件 ID 的詳情。W01 須經 steward 增補清單路由、摘要與錯誤型別、授權契約，再由「我的工作」帶客戶及收件版次進入 `screens/onboarding.tsx` 的 Customer360 核對模式。空頁、拒絕、來源不可用、資料變更後重載等新畫面尚未接線。逐題答案、原件、人工核對、同步調查及結案仍歸母卡。

本次無 API、事件、migration 或外部專案變更。未驗 PG／RLS、跨程序持久化、正式 IdP、正式金鑰配置、瀏覽器或外部供應商。LegendFlow 為 `NOT_CONNECTED`。保留 UX5-PROFILE 的完整交付、候選、`operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
