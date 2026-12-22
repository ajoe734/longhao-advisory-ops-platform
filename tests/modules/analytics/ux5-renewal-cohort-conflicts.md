# UX5-KPI-DEV-23 續約到期權益與 S05 證據

原卡 UX5-KPI，合併後接回 W02／UC-21 S21.4。保留原卡候選與外部驗收。開工時查核在辦清單，只有本卡在辦，分支無遠端 head、既有 PR 或退修。#70 已提供正式讀取路徑。指定查證點 `99e319ce1f463cae770209a0259631201502eb54` 至本次 origin/dev 基線 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e` 的 analytics 後端無差異。

## 修正邊界

- [UC-11](../../../docs/ux-v5/text/UC_11.txt) 的可續約到期件與 [UC-21](../../../docs/ux-v5/text/UC_21.txt) 的可比較分母，從 M02 Entitlement 篩選期間內已到期、有付款條件的權益。不同權益即使客戶、方案、到期月及規則相同仍逐筆保留。沿用既有指標標籤及已核准 renewal 判準，未擴充自助續約資料來源。
- [ModuleFacts.metric → _renewal](../../../apps/api/src/modules/analytics/module_facts.py) 只讀租戶內 M10 StoreState。依 [ux_sources.py](../../../apps/api/src/modules/crm/ux_sources.py) 的寫入方式，逐筆核對事件鍵、契約、客戶、權益、到期瞬間、條件、收據、批次租戶／識別／來源／事件成員／產生時間。分層用 SourceDecision.rule_number，因為事件適用規則按 occurred_at 選取，執行批次的當期規則可不同。
- 每個權益比較規則、資格、服務限制、商機與是否有符合時間及客戶的核准續約。按訊號 ID 排列證據，不以先後裁決。不同訊號可在同一批次，保留 source_decision 與去重後的 source_generation。矛盾時只列零分母 diagnostic。[AnalyticsService.view、records](../../../apps/api/src/modules/analytics/service.py) 共用 gaps，整體及各組皆不可比較。
- 資料集版本 m02/m10-expiry-s05-v2。沿用 OpenAPI AnalyticsRecord／AnalyticsSource、sales_supervisor 下鑽與 ImprovementHandoff 的來源版本欄位。無 migration、中央契約、CRM 寫入、共享畫面或外部操作。原始資料用合成身分與 M02、M10 記憶體 repository，未執行 PG、瀏覽器或外部驗收。

## 重現與回歸

Python 3.12.3、pytest 9.2.0。工作樹根目錄執行。首次未指定 PYTHONPATH 時引用其他安裝路徑，收集失敗，退出 2。以下均顯式指定本工作樹。重現提交 `db78c50c8d7226299f0f10f274457c70f3ea9335` 只有測試，修正與測試提交 `7654b4fc8926d96b357eb2ce99ad20ef5e821b66`。其後僅增加本證據，交審完整 SHA 以 PR head 與機器交接紀錄核對。

```sh
export PYTHONPATH=apps/api/src
P=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
python3 -m pytest -q "$P" --tb=short -x
python3 -m pytest -q "$P" --tb=short -rs
python3 -m pytest -q tests/modules/analytics/ --ignore="$P" --tb=short -rs
python3 -m pytest -q qa/test_ux_v4_analytics.py --tb=short -rs
```

| 驗收與觸發 | [正式服務回歸](test_ux5_renewal_cohort_conflicts.py) | 結果 |
| --- | --- | --- |
| 同權益順序、原時區與等價時區、同時刻及相差一微秒 | test_conflict | 基線首例退出 1，交換後 (0, []) 與 (1, [])。修正後兩順序摘要與明細完整相等，診斷列保留兩批次 |
| 衝突與有效列並存 | test_same_run_conflict_preserves_both_decisions_and_blocks_other_groups | 同批兩訊號均可查，其他組不顯示比率 |
| 重播、不同權益及未轉換 | test_replay_and_distinct_entitlements_in_same_group | 三訊號兩權益，0/2 |
| 到期、快照及租戶 | test_cutoff_and_tenant_isolation、test_approved_renewal_window | 截止前尚未到期無樣本，截止當下可計，晚到或異租戶無影響。核准時間過早或過晚 0/1，有效 1/1 |
| 排除、錯配及批次不一致 | test_no_eligible_expiry、test_missing_match、test_bad_generation_cannot_hide_behind_valid_decision | 零樣本無比率，缺證及錯配明示缺口 |
| 同 SHA 獨審及 CI | Codex 與 GitHub bus | 待交接後核對，未宣告合併或母卡驗收 |

修正後上述後三條 pytest 命令各退出 0，新增 21 通過、既有 analytics 180 通過、QA 22 通過（含 test_renewal_requires_expiry_and_not_just_assignment），共 223 通過、0 失敗、0 略過。後兩組各有一則 Starlette TestClient 的 httpx 棄用警告。git diff --check 通過。

## PR #384 第一輪退修（Codex 獨審）

基線 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e`，被退回的候選 `78f38c21ab8c3767f4145869e2aeefac99c7daf7`。[前輪 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50750915416) 不適用新提交。抓取 origin/dev 至 `2730a11cf12bb520bf14ed604cb1e2854e2649f2`，共同基線未變，dev 側 analytics 無差異，沿用已發布分支。本輪以下均為檢查點，尚未交審。

Python 3.12.3，pytest 9.2.0。以下 T 為原測試檔。重現提交 `5b920c83f22f68a2030ae391edda405c5ee0360d` 僅增測試，沿用退修版產品碼。執行第一條 pytest 退出 1，4 失敗、1 通過、20 未選、0 略過。使用合成有效契約、權益、SyntheticSourceInputs 及 FakeEvidencePort，實際呼叫 SourceCrmService.generate_source、AnalyticsService.view 與 records，已核准結果以合成 Conversion 注入。

```sh
export PYTHONPATH=apps/api/src:tests/modules/analytics
T=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
python3 -m pytest -q -p no:cacheprovider --tb=short "$T" -k 'generated or expiry_units'
python3 -m pytest -q -p no:cacheprovider --tb=short "$T" -k 'generated_replay or unverified_replay'
python3 -m pytest -q -p no:cacheprovider --tb=short "$T" -k 'generated_rule_switch or event_rule'
python3 -m pytest -q -p no:cacheprovider --tb=short "$T" -k event_rule
export PYTHONPATH=apps/api/src
python3 -m pytest -q -p no:cacheprovider --tb=short "$T"
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/ --ignore="$T" --tb=short -rs
python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py --ignore="$T" --tb=short -rs
python3 -m pytest -q -p no:cacheprovider tests/modules/crm/test_ux5_annual_obligation.py::test_order_replay_and_new_demand --ignore="$T" --tb=short -rs
```

| 退修項 | 正式路徑及界線 | 前後結果 |
| --- | --- | --- |
| 同批 assigned 與 duplicate_open_opportunity | crm/ux_sources.py 的 _evaluate 只依客戶及目標服務擋重複，不能憑原因直接合併。module_facts.py 的 _renewal 核實唯一指派、同批、同事件規則、同報價及除 ID 外全訊號相等。保留兩訊號，核准時間依原指派。跨批無直接商機連結不推定同源。 | 舊版 0/1、1/1 各自重播皆 unavailable。修正 `b9465ea392d3e78b7c38a7012cfcdbac5cd60a38` 第二條 pytest 退出 0，9 通過。正反序等同未重播摘要，商機、方案、規則、同意、原因、限制及資格差異仍擋比較。 |
| 同批跨規則 | _renewal 按 SourceGeneration.rule_number 引批次，SourceDecision.rule_number 引事件及分層。AT、AT+1µs 事件在 AT+2µs 同批執行。 | 舊版同批列 1、2。修正 `14257916ec8297e93d78f8a0e653cc27a0885cc9` 第三條 pytest 退出 0，2 通過。衝突仍不可比，批次僅 2，判定保留 1、2。單筆舊事件仍分 S05@1。補測 `232bf6e9f2c2af2357d3c0585d45c24de334fb44` 第四條退出 0，1 通過。ImprovementHandoff.preview 沿用批次版本 2，判定證據 1，未呼叫 submit。 |
| 同戶兩權益一續約 | UC-11 要求有效續約件數 ÷ 全部可續約到期件數。domain.py Definition 經 service.py _description 傳到 AnalyticsComparison.tsx。 | test_expiry_units 兩筆明細及 1/2 正確，公式仍寫「完成有效續約客戶 ÷ 到期可續約客戶」，分母仍寫「到期且可續約客戶」。待 Supervisor 核對並擴充原卡 write_scopes 至 apps/api/src/modules/analytics/domain.py。未改共享畫面或繞過定義。 |

續約檔在 `232bf6e9f2c2af2357d3c0585d45c24de334fb44` 退出 1，32 通過、1 失敗、0 略過。唯一失敗是上述件數標示。原順序、時區、矛盾、截止、隔租戶、零樣本、重播及不同權益均通過。

其餘三組使用同一產品碼（14257916 至 232bf6e9 僅補續約檔的 preview 測試）。既有 analytics 180、QA 22、CRM 2 通過，各退出 0、0 失敗、0 略過。analytics 與 QA 各有一則 Starlette TestClient 的 httpx 棄用警告。git diff --check 通過。無 migration、契約或 CRM 修改。未執行 PG、瀏覽器及外部驗收。待修復件數標示並重跑後，再交同 SHA 獨審與 CI，保留原卡 W02。

## PR #384 退修續辦與件數驗證

Codex 審查 `78f38c21ab8c3767f4145869e2aeefac99c7daf7` 第三項。接手時本機、遠端及 PR head 均為 `c6f844e0ce09d2c769175a0637b3b526178ae72e`，共同基底 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e`。已取得 domain.py 寫入範圍。修正提交 `fb20fc8d3d53d564d9391bbffb19d83a2c7333f7` 僅替換 renewal_rate 的公式和分母。UC_11.txt 第 232 行按到期件數計算。AnalyticsService._description 直接輸出定義，AnalyticsComparison.tsx 第 79、81、112 行顯示分母與公式。

Python 3.12.3。接手版執行第一條 pytest，實跑 1 失敗、32 未選、0 略過，退出 1。同戶兩權益的 1/2 與兩筆明細已通過，公式仍寫客戶。修正版依序執行以下命令。

```sh
export PYTHONPATH=apps/api/src PYTHONDONTWRITEBYTECODE=1
T=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
set -e
python3 -m pytest -q -p no:cacheprovider "$T" -k test_expiry_units --tb=short -rs
python3 -m pytest -q -p no:cacheprovider --tb=short "$T"
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/ --ignore="$T" --tb=short -rs
python3 -m pytest -q -p no:cacheprovider qa/test_ux_v4_analytics.py --ignore="$T" --tb=short -rs
python3 -m pytest -q -p no:cacheprovider tests/modules/crm/test_ux5_annual_obligation.py::test_order_replay_and_new_demand --ignore="$T" --tb=short -rs
git diff --check 90a5117d93fd14afa86fa371d5d6d3234b2a0e9e HEAD
```

| 驗證 | 修正版結果 | 退出碼 |
| --- | --- | --- |
| test_expiry_units | 1 通過、32 未選。1/2、兩筆明細、有效續約件數 ÷ 全部可續約到期件數、分母「全部可續約到期件數」一致 | 0 |
| 完整續約檔 | 33 通過，含上列單例、前兩項退修的重播與跨規則、換序、時區、矛盾、零樣本、截止及隔租戶 | 0 |
| 既有 analytics | 180 通過 | 0 |
| QA v4 analytics | 22 通過 | 0 |
| CRM 重播與新需求 | 2 通過 | 0 |
| git diff --check | 通過 | 0 |

四組共 237 通過、0 失敗、0 略過。既有 analytics 與 QA 各一則 Starlette TestClient 使用 httpx 的棄用警告。無契約、migration、前端或 CRM 變更。後續僅提交本證據，完整候選 SHA 由交接紀錄及 PR head 核對。待新候選 Codex 獨審及必要 CI，未執行本機 PG、瀏覽器或外部驗收。保留 UX5-KPI W02 與全部母卡驗收。

## PR #384 分批重播退修定位

Codex 獨審退回 9a3ca162e730a90360d2cc947a44c11512f0a148，與 origin/dev b70946a130429136c7cf75d9d01f04a08ffb3912 共同基底 90a5117d93fd14afa86fa371d5d6d3234b2a0e9e。沿用原分支。Python 3.12.3，在該版加入 test_generated_replay 參數後執行下列命令，退出 1，4 失敗、2 通過、31 未選、0 略過。

```sh
export PYTHONPATH=apps/api/src
T=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
check(){ python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
check "$T" -k test_generated_replay
```

SyntheticSourceInputs 只改事件 ID。crm/ux_sources.py 的 generate_source、_pending 依收據生成兩批，_evaluate、_unclosed_target 依同客戶與目標服務排重。_assign 只存一筆 SourceAssignment 和 Opportunity。AnalyticsService.view、records 經 module_facts.py 的 _renewal 強制同批，導致同時、相差 1µs 的兩批都把原商機與空值當衝突，正反序皆 unavailable，同批仍為 0/1 或 1/1。修正限制在跨批時能還原重播當時唯一原商機的情況，保留事件、批次、原核准窗和不明來源的診斷。

### 跨批修正與驗證

回歸提交 `88546ffc23b3c46daef4faaa6e6df2b31bfad55d`。第一次修正 `e051e719a849aa1fbe29435f3054a49a7bbe4e9b` 執行上列 test_generated_replay，6 通過、31 未選，退出 0。補強測試 `0522840432c22b1ca424e843d2440b43dc60d375` 續約檔 57 通過。再加取消與結案時點案例，執行 `check "$T" -k 'cancelled_upgrade or closure_must'`，1 失敗、3 通過、57 未選，退出 1。修正後產品與測試 SHA `47f31e9f3f0b267f661424d7684726a7a4c26797` 同命令 4 通過、57 未選，退出 0。以上均無略過。

| 觸發與驗收 | 依據與修正 | 驗證結果 |
| --- | --- | --- |
| 同一 S05 分兩次抵達 | module_facts.py 的 _renewal 保留收據、批次、事件、到期與租戶檢查。_renewal_replay 核對同租戶指派、原事件、規則、資格、完整報價、契約與商機。跨批再查重播時開啟的同目標商機。 | test_generated_replay 同批與跨批 6 通過。兩批各自有事件證據，正反序都與未重播的摘要一致，未核准 0/1、核准 1/1。 |
| 原核准窗與時間界線 | crm/service.py 核准寫 converted_at，crm/ux_sources.py 的 close_failed 寫 failed_at。只有原指派判定取核准紀錄。 | test_split_assignment_boundary、test_split_original_approval_window、test_split_closure_must_follow_replay 覆蓋同時、前後 1µs。重播早於指派或結案與重播同時且無先後證據，保留不可比。 |
| 其他商機、來源不明與真正衝突 | _unclosed_target 只依客戶與目標服務，排除 S06。crm/service.py 建立不符適合度的 upgrade 即 cancelled。 | test_split_requires_unique_original_target 的 12 例保留 diagnostic，包含第二次真實生成前另植入他案、原案已結或兩案同時開啟。test_split_cancelled_upgrade_never_competed 排除已取消升級案後恢復分母。 |
| 不同權益、截止及租戶 | UC_11.txt 第 232 行按件計算。_renewal 僅取到期前且不晚於快照的判定。 | test_split_isolation_and_other_expiry 同戶兩件保留 2，外租戶及後建商機無影響。test_generated_after_expiry_does_not_change_snapshot 比較第二批移除前後一致。既有跨規則、同戶 1/2、公式、診斷、零樣本仍通過。 |

沿用上列 check 函式，Python 3.12.3。以下先執行回歸，再獨立驗證 3! + 4! 種排列的摘要與下鑽。兩段各自退出碼見下表。

```sh
set -e
check "$T" -k test_generated_replay
check "$T"
check tests/modules/analytics/ --ignore="$T"
check qa/test_ux_v4_analytics.py
check tests/modules/crm/test_ux5_annual_obligation.py::test_order_replay_and_new_demand
git diff --check 90a5117d93fd14afa86fa371d5d6d3234b2a0e9e HEAD
echo checks-passed
```

```sh
PYTHONPATH=apps/api/src:tests/modules/analytics python3 -B - <<'PY'
from itertools import permutations
from test_ux5_renewal_cohort_conflicts import *
from test_ux5_source_cutoff import validate_contract
count = 0
for conflict in (False, True):
    item, crm = generated_batch(split_at=AT+3*TICK)
    other = replace(item, id="second", contract_id="another")
    extra = [decision("second-event", other)]
    if conflict:
        extra.append(decision("bad", item, eligible=False))
    expected = snapshot(*extra, items=(item,other), repository=crm)
    assert bool(expected[0]["gaps"]) == conflict
    for order in permutations(crm.snapshot().source_decisions.items()):
        def reorder(state):
            state.source_decisions = dict(order)
        result = snapshot(items=(other,item), repository=crm, setup=reorder)
        assert result == expected
        validate_contract("AnalyticsMetric", result[0])
        validate_contract("AnalyticsRecordResult", result[1])
        count += 1
assert count == 30
print(count, "permutations passed")
PY
```

| 檢查 | 47f31e9f 結果 | 退出碼 |
| --- | --- | --- |
| test_generated_replay | 6 通過、55 未選，計入完整續約檔 | 0 |
| 續約檔、既有 analytics、QA、CRM | 61、180、22、2 通過，共 265 通過、0 失敗、0 略過 | 各 0 |
| 排列與 OpenAPI | 30 種通過，AnalyticsMetric、AnalyticsRecordResult 各 30 份 | 0 |
| git diff --check | 通過 | 0 |

既有 analytics、QA 與排列檢查各一則 Starlette TestClient 的 httpx 棄用警告。只用合成 M02、M10 記憶體資料與 FakeEvidencePort，核准、結案、異常資料由測試注入。未變更 CRM、中央契約、migration、畫面或正式設定。未跑本機 PG、瀏覽器或外部驗收。最後提交只更新本檔，候選完整 SHA 由 PR #384 與 handoff 核對。待 Codex 同 SHA 獨審與必要 CI，合併後接回 UX5-KPI W02，保留母卡驗收。

## PR #384 截止後沖回退修（Codex 獨審）

共同基底 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e`，退修候選 `17b3b2077ff88ad1c9678740cb9e11249bcb33e2`。本次觸發為 M10 沖回覆寫核准，與上輪跨批重播不同。測試提交 `96c40cafba19038eeedfe5bd1fff33359ef8cf3d` 保留舊產品碼。修正與補測提交 `dded5ce40dcc53170e70e47ce3f04b7c8aa878aa`。最後只更新本檔，候選完整 SHA 見機器 handoff 和 PR head。

UC_11 到期件數口徑沿用。crm/service.py 的 decide_conversion 同步寫入 decision_at、converted_at 及核准事件。workers/tasks/crm/consumer.py 將 finance.refund_confirmed 交給 reverse_conversion_for_refund，原列變 reversed、版本加一、updated_at 更新。_emit_conversion_decided 依 crm.conversion_decided v1 發事件，payload.contract_id 對應 contract_service_id。_emit 再取時鐘，故事件時間可稍晚。原 _renewal 只認當前 approved，造成歷史查詢遺失核准。

最小重現使用記憶體 M02、M10、SyntheticSourceInputs、FakeEvidencePort。refunded_batch 兩次正式 generate_source，注入已轉換商機和核准列，呼叫正式核准事件產生器與 reverse_conversion_for_refund。以 2026-01-09 00:00:00 UTC 為核准與截止，1µs 後沖回，逐欄比對 AnalyticsService.view 的 renewal_rate 與 records。沒有重跑 reviewer 的完整銷售命令鏈，退款 consumer 另跑既有 CRM 測試。

| 觸發／驗收 | 修改與驗證 | 舊版 → 修正版 |
| --- | --- | --- |
| 固定截止、兩種順序及版本 | module_facts.py 的 _renewal 在 decision_at ≤ as_of < updated_at 查 _prior_renewal_version，核對同租戶商機、服務索引、事件時間、序號及相鄰版本。test_refund_preserves_approval_snapshot | 沖回後 0/1、complete、無缺口 → 正反序均維持 1/1，核准 v2 或 v4，無未來版本。 |
| 沖回邊界、跨租戶與缺證 | test_refund_effective_at_boundary、test_refund_unverified_history、test_refund_delayed_emit_and_foreign_collision | 同時核准與沖回、沖回當下及後 1µs 維持 0/1。缺任一同租戶事件、版本／服務／時間／商機不符從靜默 0/1 改為顯示缺口、分層無比率。另驗延遲發事件和異租戶同 ID 不改結果。 |
| S05 衝突、重播、無核准、不同權益 | 保留 _renewal_replay、來源規則和衝突診斷，續約全檔與上節 30 排列 | 衝突仍不可比，等價重播單一分母，無核准 0/1，不同權益分列。 |

Python 3.12.3、pytest 9.2.0。舊產品碼第一條 check 退出 1，8 失敗、4 通過、61 未選。修正後同命令退出 0，13 通過、61 未選，含新增延遲發事件案例。

```sh
export PYTHONPATH=apps/api/src
T=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
check(){ python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
check "$T" -k test_refund
check "$T"
check tests/modules/analytics/ --ignore="$T"
check qa/test_ux_v4_analytics.py
check tests/modules/crm/test_ux5_annual_obligation.py::test_order_replay_and_new_demand
check tests/modules/crm/test_crm_contract_worker_http.py::test_refund_confirmed_reverses_an_approved_conversion
git diff --check 90a5117d93fd14afa86fa371d5d6d3234b2a0e9e HEAD
```

另以兩批正式生成、三批合成同源重播及第二權益檢查分頁、權限、改善預覽與五批排列，退出 0。

```sh
PYTHONPATH=apps/api/src:tests/modules/analytics python3 -B - <<'PY'
from itertools import permutations
from longhao_platform.types import PlatformError
from test_ux5_renewal_cohort_conflicts import *
item, crm, before = refunded_batch(EXPIRY + TICK)
contracts = Entitlements()
other = replace(item, id="second", contract_id="another")
contracts.atomic(lambda s: s.entitlements.update({(TENANT,x.id):x for x in (item,other)}))
svc = analytics(contracts, crm)
args = ("renewal_rate","2026-01-01","2026-02-01","module_data",EXPIRY.isoformat())
crm.atomic(lambda s: seed(s,decision("second-event",other)))
def page(actor,offset):
    return svc.records(actor,*args,None,offset,1)
first, second = page(ACTOR,0), page(ACTOR,1)
assert first["next_offset"] == 1 and second["next_offset"] is None
assert first["records"] == before[1]["records"] and second["records"][0]["id"] == other.id
try:
    page(replace(ACTOR,roles=frozenset()),0)
except PlatformError as exc:
    assert exc.status == 403
else:
    raise AssertionError
preview = ImprovementHandoff(svc).preview(ACTOR,dict(metric=args[0],group=first["records"][0]["group"],
    record_id=item.id,start=args[1],end=args[2],as_of=before[1]["period"]["as_of"]))
assert [r.version for r in preview.evidence if r.resource=="approved_renewal"] == ["2"]
print("pagination, 403, preview v2 passed")
def extra(s):
    replay = s.source_decisions[TENANT,"replay"]
    for i in range(4,7):
        seed(s,replace(replay,signal=replace(replay.signal,id=str(i)),generation_id="run-"+str(i),evaluated_at=AT+i*TICK))
crm.atomic(extra)
expected = snapshot(items=(item,other),repository=crm)
assert expected[0]["groups"][0]["numerator"] == "1" and not expected[0]["gaps"]
entries = crm.snapshot().source_decisions
for n,order in enumerate(permutations(k for k in entries if k[1]!="second-event"),1):
    def reorder(s):
        s.source_decisions = {k:entries[k] for k in (*order,(TENANT,"second-event"))}
    assert snapshot(items=(item,other),repository=crm,setup=reorder) == expected
assert n == 120
print(n,"orders passed")
PY
```

| 檢查 | dded5ce4 結果 | 退出碼 |
| --- | --- | --- |
| 續約檔、其餘 analytics、QA、CRM 重播、CRM 退款 consumer | 74、180、22、2、1 通過，共 279 通過，0 失敗、0 略過 | 各 0 |
| 上節 OpenAPI 排列、上列五批排列 | 30 組摘要與明細符合契約、120 種順序一致。分頁正確，無權限 403，preview 只引用 v2 | 各 0 |
| git diff --check | 通過 | 0 |

其餘 analytics、QA 與 OpenAPI 各一則 Starlette TestClient 的 httpx 棄用警告。只改 analytics 唯讀投影、測試及本證據。CRM、API、事件、migration、畫面及正式設定無變更。未執行本機 PG、瀏覽器或外部驗收。同候選 Codex 獨審、必要 hosted CI 與合併待原流程核對，接回 UX5-KPI W02，保留母卡驗收。

## PR #384 退修紀錄 · M02 到期重評與終止

Codex 獨審退回 `ba6da649a1e36a68b8b4b9a908ebb5ffdc3dc8ae`。共同基底 `90a5117d93fd14afa86fa371d5d6d3234b2a0e9e`。本次觸發為 M02 權益改版，前輪 M10 退款回歸保留。僅改 `apps/api/src/modules/analytics/module_facts.py`、`tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py` 與本檔。

### 重現及修正邊界

- 測試提交 `d492c799ad3fc950d63680a7929cb37c8de567dc` 沿用退回版產品碼。初次測試傳入未正規化的 as_of，preview 拒絕，未計入重現。改用 records 回傳的 period.as_of 後，下方第一條 check 退出 1，10 失敗、74 未選、0 略過。三例固定到期時刻明細實得 v4、預期 v2，七例無法核實事件或判定卻回空 gaps。
- `contracts_entitlements/service.py` 建立 locked v1，evaluate_entitlements 啟用時記錄付款依據，到期重評及 terminate_contract 會再改版。_emit 在同一交易按權益遞增序號，發出 entitlement.changed。原 ModuleFacts.metric → _renewal 在 valid_until 顯示最新版本，連帶改變 ImprovementHandoff.preview 的 rows 指紋。
- `5ef69119e38249c735da57c69e127bbb01d02eef` 同命令 10 通過、74 未選，退出 0。_expiring_entitlements 於同次 M02 讀取中處理截止後改版的權益。_expiry_version 依同租戶 outbox 序號核對連續版本、事件時間、身分、狀態、判定及截止前已啟用證據，取 occurred_at 不晚於截止的最後一筆實際版本。截止當下仍有效的現行列直接取用。缺證時 _renewal 保留分母和 S05，省略無法核實的 M02 引用並揭露缺口。
- 最終產品與回歸提交 `2f3c330e72276bd32d8f2ca148bd833094a98aa4` 補查重評後立即重讀、狀態與時間相容性、序號、客戶及到期日。後續只提交本檔，候選完整 SHA 由 PR head 與 handoff 對照。

Python 3.12.3、pytest 9.2.0。合成身分、M02 記憶體庫及假外部提供者、M10 FakeEvidencePort，核准例植入 Conversion。實跑簽約、接受、評估、終止、SourceCrmService.generate_source、AnalyticsService.view、records 與改善預覽，未送出改善單。

```sh
export PYTHONPATH=apps/api/src
T=tests/modules/analytics/test_ux5_renewal_cohort_conflicts.py
check(){ python3 -B -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
check "$T" -k test_m02
check "$T"
check tests/modules/analytics/ --ignore="$T"
check qa/test_ux_v4_analytics.py
check tests/modules/crm/test_ux5_annual_obligation.py::test_order_replay_and_new_demand
check tests/modules/crm/test_crm_contract_worker_http.py::test_refund_confirmed_reverses_an_approved_conversion
sed -n '133,156p;200,240p' tests/modules/analytics/ux5-renewal-cohort-conflicts.md | bash -e
git diff --check 90a5117d93fd14afa86fa371d5d6d3234b2a0e9e HEAD
```

| 驗收項 | 2f3c330e 實跑結果 | 退出碼 |
| --- | --- | --- |
| M02 截止、異租戶及缺證 | test_m02 選取 14 通過、74 未選。到期、+1µs 重評、+2µs 終止、+3µs 分別引用 v2、v3、v4、v4。重讀前兩個截止的摘要、明細、預覽指紋相同。倒序及外租戶同 ID 不變，同批及跨批 0/1、跨批核准 1/1。11 項缺證或衝突保留一件、兩個 S05 來源，無 M02 未核實引用，分組值為空。 | 0 |
| S05 換序、衝突、等價重播、不同權益及 M10 沖回 | 續約檔 88（含上列 14）、其餘 analytics 180、QA 22、CRM 重播 2、退款 consumer 1，共 293 通過，0 失敗、0 略過。 | 各 0 |
| 契約及排列 | 上文兩段 probe 實跑 30 種排列符合 OpenAPI，120 種順序一致，分頁、403、改善預覽 v2 通過。git diff --check 通過。 | 各 0 |

其餘 analytics、QA 與 OpenAPI 各一則 Starlette TestClient 的 httpx 棄用警告。上游、中央契約、資料庫 schema、畫面及正式設定均未更動，無 migration。未在 VM 跑 PG、瀏覽器或真實外部驗收。同候選 Codex 獨審、必要 hosted CI 與合併待原流程核對，接回 UX5-KPI W02，保留母卡外部驗收。
