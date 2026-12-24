# UX5-AUDIT-DEV-8｜保存樣本重讀時的來源授權

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W02、W04，對應 [S20.2](../../../docs/ux-v5/text/S20_2.txt) 的 UC-20-B 步驟 1、E02 與「原件更新不改封存包」。本輪是 Codex 的開發與自測。母卡、原候選及外部驗收均未更動。

## 基準與邊界

- 在指定隔離工作樹 `codex/ux5-audit-dev-8` 執行 `git fetch origin`，起始 HEAD 和 origin/dev 都是 `86b7a03a2329a5d78ea712f8d2390edb2cc645be`。當時沒有同名遠端分支、PR 或候選。七次 `git merge-base --is-ancestor <sha> HEAD` 均退出 0，涵蓋 #139 `012205c`、#152 `04d3207`、#167 `7c449ec`、#172 `81accdd`、#180 `2a82cde`、#198 `8895206`、#202 `1a76a03`。後續 origin/dev 到 `98a64a7676b30d3fe9a7259120842bde938b1b74`，#229 只改復原模組及提案。核對遠端分支、PR、工作流和本卡狀態後保留已推送歷史。
- 正式入口 `GET /api/v1/audit/plans/{plan_id}/samples/{sample_id}/evidence`。前端 `Plan.tsx::SampleEvidence` 重讀時先清空上次結果。本卡涵蓋 [http.py](../../../apps/api/src/modules/audit/http.py)、[service.py](../../../apps/api/src/modules/audit/service.py)、[evidence.py](../../../apps/api/src/modules/audit/evidence.py)、[專測](test_ux5_snapshot_access.py)、[鎖樣回歸](test_ux5_population_lock.py)、[報告流程](../../../qa/test_ux_v4_audit.py) 與本文件。
- `read_audit_sample_evidence` 沿用 staffBearer、internal_auditor、tenant_and_scope 及 `AuditSourceSnapshot`，維持計畫摘要投影。僅讀取當次計畫聚合和現有 M14 `list_audit_events`。未新增授權端點、直接查詢他模組資料庫、改 UI、生成契約、事件、政策或 migration。當時的 `internal_audit.sample` 提案後納入 [0007](../../../database/migrations/0007_audit.sql)。這次使用合成身分、記憶體儲存與行程內 TestClient。無正式外部供應商、PG 或瀏覽器驗收。

## 逐項證據

| 情境 | 正式入口與處理 | 舊版與修正後實測 | 檢查與界線 |
| --- | --- | --- | --- |
| 讀過原件，來源再回 403 且附完整舊頁 | `http.source_snapshot` → `AuditService.read_evidence` → `M14AuditEvidence.require_source_access` | 基準清單 403，證據卻 200 且含原件，服務也沒有拋錯。修後兩入口均拒絕 | A、B、C 的 `test_http_revoked_reader_*`、`test_service_revoked_reader_*` |
| 當前讀取人與調閱記錄 | `actor(request)` 驗當次人員，`_record/_plan_visibility/_item` 先查租戶、指派與樣本。傳遞中介層的 `request.state.correlation_id`，舊三參數直呼會產生新 UUID，仍需重驗 | `_context` 傳目前人員、角色、租戶及 `internal_audit`。原裝 M14 的 `/audit/events` 查到對應本次回應標頭、由覆核者發起的一筆 `m14.list_audit_events`。封存事件的關聯 ID 不變 | C、G 的 `test_http_current_reader_*`、`test_http_composed_m14_*`。來源調閱留痕獨立於業務命令 |
| 拒絕、離線、無來源或頁面失效 | 沿用 `_page` 核對成功回執與 schema，`_rows` 驗範圍摘要、核定時點與排他 UUID 分頁 | 403 不重試，503 可重試。拒絕例外、續頁逾時、未配置、重複游標分別回 403、503、503、409。HTTP 錯誤無舊原件、摘要或樣本識別碼，維持 no-store | C、G 的 `test_service_no_fallback_*`、`test_http_revoked_reader_*`。失敗行為在 M14 邊界合成 |
| 未指派、跨租戶及可見性改變 | 未指派同角色、跨租戶、服務、停權或失去角色都在計畫層擋下。通過後以 `_observable` 驗來源可見性，再核同一事件 UUID、主體類型及 ID | 計畫隔離 404，M14 呼叫 0。來源受限、遮蔽、換租戶、移至另個核定主體、期間外或消失都拒絕 404，其他可見事件無法代替 | C、G 的 `test_*_plan_isolation_*`、`test_service_only_assigned_*`、`test_http_other_visible_*` |
| 同一來源正常更新 | 授權成功後只回舊 `snapshot`、`source_sha256`、`captured_at`，不呼叫 `capture` 或重驗全母體證明 | 變更版本、動作、附件及雜湊仍讀到原版。鎖樣後跨三頁讀到原事件，每頁均沿用核定時點及同一查詢關聯 ID | C、G 的 `test_http_current_reader_*`、`test_service_later_page_*`。讀取與鎖樣的完整性檢查分開 |
| 無業務副作用 | HTTP `effects` 與服務 `Plan.effects` 前後比對 | 計畫全文含樣本、版本、鎖定依據和封包不變，平台稽核、outbox 與冪等回執數增量 0 | C、G。原裝 M14 讀取照常留下調閱紀錄 |
| 既有回歸與交審 | D、E、H 與下節 J–Q | 新調閱、來源恢復與兩種選樣分開驗證 | 正式候選 SHA 以 PR head 和本卡 handoff 回執為準。Antigravity2 依原生獨立性規則核查後同 SHA 獨審，必要 CI、合併與母卡收證另行記錄 |

## 執行紀錄

A–I 為前次工作提交的實測。Python 3.12.3、pytest 9.2.0、Node 22.23.5。以下 pytest 共用前綴 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。TestClient 產生一則 httpx 棄用警告。重跑及子集不重複計入。

| 編號 | 執行版本與命令或 pytest 參數 | 通過／失敗／略過，退出碼 |
| --- | --- | --- |
| A | `44ec27204748153a7b81f0f7c31862b2324efd2d` 僅新增反例，產品碼同基準。`tests/modules/audit/test_ux5_snapshot_access.py` | 0／2／0，退出 1。HTTP 200 與預期 403 不符，服務未拋 PlatformError |
| B | `393dcc0eeddf63fc37b0dbb4b4caece432529e9e`，同 A | 2／0／0，退出 0 |
| C | `44102c540ce668542da45a330ddf3d7e36dfee02`，同 A，已擴充案例 | 22／0／0，退出 0 |
| D | 同 C，`tests/modules/audit/ --ignore=tests/modules/audit/test_ux5_snapshot_access.py qa/test_ux_v4_audit.py`，僅扣除 C 專測 | 87／2／0，退出 1。既有模組 82 過 2 敗，QA 5 過 |
| E | 同 C，`qa/test_ux_v4_audit.py` 單跑 | 4／1／0，退出 1。末次重讀缺合成事件 |
| F | `393dcc0` 產品與 C 同版，`set -o pipefail; node --test tests/modules/audit/*.test.mjs \| tail -24` | 179／0／0，取消 0，退出 0 |
| G | `4e3b2f96a47fdef45171c7080b76c644bac0e92e`，同 A，加入原裝 M14 調閱測試 | 23／0／0，退出 0 |
| H | 同 G，`tests/modules/audit/ qa/test_ux_v4_audit.py` | 110／2／0，退出 1。失敗均在 `test_ux5_population_lock.py` 第 287、621 行，QA 本次 5 過 |
| I | 同 C，`python3 scripts/validate_contracts.py`、`PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check`、pytest `tests/e2e/ux5_uat/test_audit.py::test_same_fixture_gap_recovery_and_stored_lock` | 各退出 0。240 操作、407 schema、64 事件，正例 447、負例 475。合成模式載入 14 模組。離線測試 1／0／0 |

首次以原裝 M14 驗證調閱的探索性探針多要求附件清單非空，退出 1。核對 `finance_control/domain.py::ModuleAuditEvent` 與 `service.py::_audit` 後確認此事件附件預設為空，控制異常本身的附件不會自動複製到事件。G 驗證與來源事件原值一致。另由 C、G 合成來源後加附件，核對重讀不會載入新附件。

## 復工後的定位與修復

從 `a1b864e4215d49edb93a90203ce8168afdee3d14` 接回，核對本卡新增兩個回歸檔的寫入範圍及七份前置交付。執行 `git fetch origin` 後確認原遠端分支同版，沒有候選、PR 或執行中的 CI。以 `git merge origin/dev` 納入 `2315035d1fb08a8d95e3335b7362685ed96d67fc`。合併提交 `7ce56a54890ba0a71bfad5c42d1737595096be26` 保留原提交為第一親本。復工後僅修改兩個回歸檔與本文件。原行程內探針留在 `a1b864e4` 的文件歷史，以下均由 pytest 直接執行檔內案例。

| 觸發情境 | 依據與修正位置 | 原因與前後結果 | 驗證邊界 |
| --- | --- | --- | --- |
| 鎖樣後來源消失、恢復 | [test_reproducible_lock_preserves_originals_and_one_atomic_receipt](test_ux5_population_lock.py#L224) 分開驗命令與查詢 | J 清空來源後讀取收到 404，舊斷言仍期待成功。K、L 驗證封包命令重播、舊版與鎖後取樣拒絕均零來源呼叫。兩筆新調閱各查一次且各得 404。還原同一批列後各重查一次，回傳完整原件、擷取時間及原摘要 | 單頁合成來源。每階段 `Plan.effects()` 比對整份計畫、鎖樣與封包、outbox、平台稽核及冪等回執數均不變 |
| 封包後重讀合成失敗事件 | [test_composed_control_with_synthetic_failure_and_unconfigured_followup](test_ux5_population_lock.py#L614) | K 離開合成來源後，成功列仍可讀，失敗列已撤下而得到 404。L 在有效上下文內重讀，兩案均 200，核對原事件 ID、結果及摘要 | 離開上下文後另建未配置計畫，只有成功列，封包仍為 409 `AUDIT_POPULATION_UNVERIFIED` |
| 報告後重讀同一樣本 | [test_plan_sample_to_report_and_independent_recheck](../../../qa/test_ux_v4_audit.py#L126) | K 只在選中失敗列時得到 404。L 以原 draft、來源事件及選樣條件恢復測資，斷言 `restored == chosen`，再驗 200、`AuditSourceSnapshot` 及完整原快照相等 | 兩案都經指派、退回、修正、獨立複查、報告與權限檢查，業務稽核和 outbox 各 11 筆 |

[synthetic_control_population](test_ux5_population_lock.py#L557) 沿用 M14 在測試環境建立的成功事件，僅補合成失敗列與母體宣告。M14 每次產生新 UUID，因此兩個參數化案例分別指定 `success`、`failed`，對當次固定清單在核定前依序用正式 `select` 找出首個符合的測試種子（上限 256，找不到明確失敗）。每案只跑一次流程，未替換選樣、核定、封包或調閱邏輯。未傳 `selected_outcome` 的分析與 UAT 呼叫端沿用原政策。

### 復工實測

J–L 共用以下三個節點。K `5db208728e2a601ddda2c6ef1e169cd5504f6d9a` 已修正第一項，加入確定性案例並保留兩處舊重讀位置。L–Q 的程式與測試版為 `3adc2a4d0d5028887730bb62b849a119e8fbc093`。最後的交接提交只更新本文件。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short \
  tests/modules/audit/test_ux5_population_lock.py::test_reproducible_lock_preserves_originals_and_one_atomic_receipt \
  tests/modules/audit/test_ux5_population_lock.py::test_composed_control_with_synthetic_failure_and_unconfigured_followup \
  qa/test_ux_v4_audit.py::test_plan_sample_to_report_and_independent_recheck
```

| 編號 | 版本與命令（pytest 沿用共用前綴） | 通過／失敗／略過，退出碼 |
| --- | --- | --- |
| J | `7ce56a54`，上列原三案 | 2／1／0，退出 1。僅鎖樣第 287 行重現，兩個 HTTP 案當次通過 |
| K | `5db20872`，上列五案 | 3／2／0，退出 1。兩個 `[failed]` 分別於鎖樣第 648 行與 QA 第 216 行回 404 `AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE` |
| L | `3adc2a4d`，上列五案 | 5／0／0，退出 0 |
| M | `tests/modules/audit/ qa/test_ux_v4_audit.py` | 114／0／0，退出 0。含 L 的 5 案及 G 的 23 項專測，覆蓋跨租戶、未指派、撤權、不可用、原件與副作用檢查 |
| N | `node --test tests/modules/audit/*.test.mjs`（同 F，開啟 pipefail 並截取末 24 行） | 179／0／0，取消 0，退出 0 |
| O | `tests/e2e/ux5_uat/test_audit.py` | 35／0／0，退出 0。含 I 的母體補齊、鎖樣和原件讀回，另驗離線收據及拒絕路徑 |
| P | `qa/test_ux_v4_analytics.py::test_audit_pack_must_be_sealed_and_assigned qa/test_ux_v4_uat.py::test_three_contracts_and_scoped_drills` | 2／0／0，退出 0 |
| Q | `python3 scripts/validate_contracts.py`、`PYTHONPATH=.:apps/api/src python3 -m longhao_platform.main --check` | 各退出 0。240 操作、407 schema、64 事件，正例 447、負例 475。合成模式載入 14 模組，缺失與損壞均 0 |

本機 M–P 合計 330 過、0 敗、0 略過。pytest 的 TestClient 有 httpx 棄用警告。此工作樹沒有 `apps/admin/dist/index.html`，QA 的條件式靜態資產檢查未進入。未在 VM 啟動伺服器、瀏覽器或資料庫。正式來源完整性宣告與抽樣政策仍待設定，母卡 UX5-AUDIT 的相依和驗收條件維持原狀。
