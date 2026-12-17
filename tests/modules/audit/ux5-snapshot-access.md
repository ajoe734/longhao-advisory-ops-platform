# UX5-AUDIT-DEV-8｜保存樣本重讀時的來源授權

接回 [UX5-AUDIT](../../../project/ux-v5-workpackets/UX5-AUDIT.md) W02、W04，對應 [S20.2](../../../docs/ux-v5/text/S20_2.txt) 的 UC-20-B 步驟 1、E02 與「原件更新不改封存包」。本輪是 Codex 的開發與自測。母卡、原候選及外部驗收均未更動。

## 基準與邊界

- 在指定隔離工作樹 `codex/ux5-audit-dev-8` 執行 `git fetch origin`，起始 HEAD 和 origin/dev 都是 `86b7a03a2329a5d78ea712f8d2390edb2cc645be`。當時沒有同名遠端分支、PR 或候選。七次 `git merge-base --is-ancestor <sha> HEAD` 均退出 0，涵蓋 #139 `012205c`、#152 `04d3207`、#167 `7c449ec`、#172 `81accdd`、#180 `2a82cde`、#198 `8895206`、#202 `1a76a03`。後續 origin/dev 到 `98a64a7676b30d3fe9a7259120842bde938b1b74`，#229 只改復原模組及提案。核對遠端分支、PR、工作流和本卡狀態後保留已推送歷史。
- 正式入口 `GET /api/v1/audit/plans/{plan_id}/samples/{sample_id}/evidence`。前端 `Plan.tsx::SampleEvidence` 重讀時先清空上次結果。改動僅及 [http.py](../../../apps/api/src/modules/audit/http.py)、[service.py](../../../apps/api/src/modules/audit/service.py)、[evidence.py](../../../apps/api/src/modules/audit/evidence.py)、[專測](test_ux5_snapshot_access.py) 與本文件。
- `read_audit_sample_evidence` 沿用 staffBearer、internal_auditor、tenant_and_scope 及 `AuditSourceSnapshot`，維持計畫摘要投影。僅讀取當次計畫聚合和現有 M14 `list_audit_events`。未新增授權端點、直接查詢他模組資料庫、改 UI、生成契約、事件、政策或 migration。既有 `internal_audit.sample` SQL 仍是提案，這次使用合成身分、記憶體儲存與行程內 TestClient。無正式外部供應商、PG 或瀏覽器驗收。

## 逐項證據

| 情境 | 正式入口與處理 | 舊版與修正後實測 | 檢查與界線 |
| --- | --- | --- | --- |
| 讀過原件，來源再回 403 且附完整舊頁 | `http.source_snapshot` → `AuditService.read_evidence` → `M14AuditEvidence.require_source_access` | 基準清單 403，證據卻 200 且含原件，服務也沒有拋錯。修後兩入口均拒絕 | A、B、C 的 `test_http_revoked_reader_*`、`test_service_revoked_reader_*` |
| 當前讀取人與調閱記錄 | `actor(request)` 驗當次人員，`_record/_plan_visibility/_item` 先查租戶、指派與樣本。傳遞中介層的 `request.state.correlation_id`，舊三參數直呼會產生新 UUID，仍需重驗 | `_context` 傳目前人員、角色、租戶及 `internal_audit`。原裝 M14 的 `/audit/events` 查到對應本次回應標頭、由覆核者發起的一筆 `m14.list_audit_events`。封存事件的關聯 ID 不變 | C、G 的 `test_http_current_reader_*`、`test_http_composed_m14_*`。來源調閱留痕獨立於業務命令 |
| 拒絕、離線、無來源或頁面失效 | 沿用 `_page` 核對成功回執與 schema，`_rows` 驗範圍摘要、核定時點與排他 UUID 分頁 | 403 不重試，503 可重試。拒絕例外、續頁逾時、未配置、重複游標分別回 403、503、503、409。HTTP 錯誤無舊原件、摘要或樣本識別碼，維持 no-store | C、G 的 `test_service_no_fallback_*`、`test_http_revoked_reader_*`。失敗行為在 M14 邊界合成 |
| 未指派、跨租戶及可見性改變 | 未指派同角色、跨租戶、服務、停權或失去角色都在計畫層擋下。通過後以 `_observable` 驗來源可見性，再核同一事件 UUID、主體類型及 ID | 計畫隔離 404，M14 呼叫 0。來源受限、遮蔽、換租戶、移至另個核定主體、期間外或消失都拒絕 404，其他可見事件無法代替 | C、G 的 `test_*_plan_isolation_*`、`test_service_only_assigned_*`、`test_http_other_visible_*` |
| 同一來源正常更新 | 授權成功後只回舊 `snapshot`、`source_sha256`、`captured_at`，不呼叫 `capture` 或重驗全母體證明 | 變更版本、動作、附件及雜湊仍讀到原版。鎖樣後跨三頁讀到原事件，每頁均沿用核定時點及同一查詢關聯 ID | C、G 的 `test_http_current_reader_*`、`test_service_later_page_*`。讀取與鎖樣的完整性檢查分開 |
| 無業務副作用 | HTTP `effects` 與服務 `Plan.effects` 前後比對 | 計畫全文含樣本、版本、鎖定依據和封包不變，平台稽核、outbox 與冪等回執數增量 0 | C、G。原裝 M14 讀取照常留下調閱紀錄 |
| 既有回歸與交審 | D、E、H 及下節定位 | 舊測試預期和合成來源生命週期待調整 | 未鎖候選、未沿用舊簽核。須在回歸通過後交 Antigravity2 同 SHA 獨審與必要 CI，合併後由 UX5-AUDIT 收證 |

## 執行紀錄

工作提交均為已推送的 checkpoint。Python 3.12.3、pytest 9.2.0、Node 22.23.5。以下 pytest 共用前綴 `PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs -p no:cacheprovider --tb=short`。TestClient 產生一則 httpx 棄用警告。重跑及子集不重複計入。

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

## 回歸衝突與接續修正

1. [鎖樣測試第 276–289 行](test_ux5_population_lock.py#L276) 在 `plan.source.rows.clear()` 後，要求命令重播、舊版衝突、鎖後取樣和兩次新調閱一律不呼叫來源。新調閱於第 287 行得到 `404 AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE`。應保留重播與命令拒絕的零呼叫斷言，另驗來源消失時重讀拒絕、恢復後仍回原始封存內容，兩者都不改計畫與回執。
2. [合成來源第 543–621 行](test_ux5_population_lock.py#L543) 的 `synthetic_control_population` 提供真實測試 M14 成功事件及額外一筆合成失敗事件。每次執行的事件 UUID 不同，排名可能選中任一筆。退出測資上下文時失敗列已移除。若選到該列，第 621 行重讀將收到 404，取 `json()["id"]` 觸發 KeyError。應在上下文內核對原件，仍於退出後驗證下一個未配置計畫不能封包。
3. [QA 第 214 行](../../../qa/test_ux_v4_audit.py#L214) 在報告完成後也會讀同一原件。D 抽到仍存在的成功列、E 抽到已撤下的失敗列。應在最後一次查詢時用同一 draft 與來源還原該測資，核對仍是選中的事件，保留報告、權限、複查及稽核數斷言。

依協作規範 §0.7 已用任務 CLI 提請 Supervisor 核對這兩個測試檔的寫入範圍。兩檔未在本次五檔授權內，工作樹未改寫。新的證據查詢即使省略追蹤參數也必須重驗，不能因舊測試要求零呼叫而略過 M14。

### 僅供定位的行程內實驗

在 C 版以記憶體中的函式副本驗證上述三處測試調整。產品碼、正式路由、來源選樣與供應者行為不變。退出 0，前兩個案例各執行一次，QA 依序出現 `success`、`failed` 各一次，四次斷言都通過。此實驗不計入 pytest 通過數，亦無法代替兩個原檔的修正、正式回歸、同候選獨審或 CI。

```bash
PYTHONPATH=.:apps/api/src python3 - <<'PY'
from contextlib import contextmanager
from inspect import getsource
from qa import test_ux_v4_audit as qa
from tests.modules.audit import test_ux5_population_lock as lock

seen = set()

def probe(fn, before, after, *args):
    src = getsource(fn)
    assert src.count(before) == 1
    scope = dict(fn.__globals__, seen=seen)
    exec(compile(src.replace(before, after), "<probe>", "exec"), scope)
    scope[fn.__name__](*args)
    print("PROBE OK", fn.__name__)

fn = lock.test_reproducible_lock_preserves_originals_and_one_atomic_receipt
start = '    for sample in state["samples"]:\n'
block = getsource(fn).split(start)[-1]
end = '    assert plan.effects() == locked and len(plan.source.calls) == calls\n'
assert block.endswith(end)
probe(fn, start + block, end + '''    for sample in state["samples"]:
        with pytest.raises(PlatformError, match="AUDIT_SOURCE_NOT_IN_APPROVED_SCOPE"):
            plan.service.read_evidence(REVIEWER, PLAN_ID, UUID(sample["id"]))
    assert len(plan.source.calls) > calls
    plan.source.rows = deepcopy(ORIGINALS)
''' + start + block.removesuffix(end) + '    assert plan.effects() == locked\n')

fn = lock.test_composed_control_with_synthetic_failure_and_unconfigured_followup
line = next(x for x in getsource(fn).splitlines() if '/evidence"' in x)
probe(fn, line, '    ' + line)
fn = qa.test_plan_sample_to_report_and_independent_recheck
line = next(x for x in getsource(fn).splitlines() if '== snapshot' in x)
schemas = qa.schemas.__wrapped__()
for _ in range(12):
    with contextmanager(qa.platform.__wrapped__)() as platform:
        probe(fn, line, '''    with synthetic_control_population(client, draft, source) as restored:
        assert restored == chosen
        print("restored", restored["outcome"])
        seen.add(restored["outcome"])
    ''' + line, platform, schemas)
    if seen == {'success', 'failed'}:
        break
assert seen == {'success', 'failed'}
PY
```
