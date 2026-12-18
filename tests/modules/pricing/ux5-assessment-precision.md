# UX5-PRICING-DEV-5｜S13.2 內部評估的十進位精度

接回 [UX5-PRICING W02／UC-13-B 步驟 3–4](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 [S13.2](../../../docs/ux-v5/text/S13_2.txt)。本卡僅修正內部試算。沿用 [原評估器的情境、成本與缺值定義](ux5-value-assessment.md)，取代該紀錄的固定 50 位計算假設。母卡、候選和外部驗收均未變更。

## 版本與交付位置

- `codex/ux5-pricing-dev-5` → `dev`。初始本機 `52fdd72379a9763a447964a3c9d41a42dfb3c9d3`，確認無已發布分支、PR 或候選後，`git fetch origin`、`git merge --ff-only origin/dev` 到基準 **B** `661cd1d00afe7732618e891a7326461ee06e968c`。`git merge-base --is-ancestor 2d305970c18a23a4fa2324019aa657b93ac8274e 661cd1d00afe7732618e891a7326461ee06e968c` 退出 0，與 [DEV-4 #237](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/237) 已完成卡的 merge SHA 一致。
- 首輪，無相鄰退修。由 Supervisor 的 `start`、`show`、`list` 與執行中 worker 核對租約、Codex 身分、PID 工作目錄、分支和三檔寫入範圍，未見其他執行或在審卡重疊。首筆反例 **R** `2d09463720e4c3242bb468ddd35430f7d9f9a353` 只加測試，**F** `17e19abeaf44c189acda48a71bc64a5843b0115b` 為程式及完整測試版本。兩次普通推送後均用 `git ls-remote` 讀回對應 SHA。
- 只改 [assessment.py](../../../apps/api/src/modules/pricing/assessment.py)、[精度測試](test_ux5_assessment_precision.py) 及本紀錄。含本文的候選完整 SHA 以本卡 handoff 與 PR head 為準。F 之後只增本文。

## 原因與範圍

`Scenario.__post_init__` 接受有限的 Decimal 機率 0 至 1 或 None，無小數位數政策。B 的 `assess` 固定 50 位並捕捉 Inexact。實測長係數在 `_forecast` 乘法失敗，短係數 `1E-2500` 則在減去無條件成本時失敗。只按係數長度或提高一個固定精度都會漏掉後者。

F 保留唯一的 `assess → _forecast` 與 Inexact 陷阱。依 [Money](../../../api/openapi.yaml) 和 `_check_amount`，單筆小於 10¹⁴，至多 6 位小數。兩側費用和所有成本共 N 筆，每筆權重至多 1，因此每個中間值與差額的絕對值都小於 N × 10¹⁴。整數部分預留 14 加 N 的十進位位數，小數部分預留 6 加兩側較深的機率小數位。獨立上下文涵蓋加總、乘減和最後差額，快照保留輸入原件。只有測試用 Fraction 建立期望值。

## 逐項驗證

| 觸發或驗收項 | 依據與測試 | 舊版 → 修正結果 | 證據與限制 |
| --- | --- | --- | --- |
| 1 合法機率與 4 舊版反例 | 既有 [PROPOSAL、compare](test_ux5_value_assessment.py) 進正式 `assess`，新增 `test_exact_proposal_and_delta_across_caller_contexts` | B、R 的 60 個 3 拋 Inexact。F 的提案精確等於 `Fraction(q) * 1000 - 50`，差額等於該值減 670。0.9 在 B、F 同為 850、180 | 下方 A、B1、C。只用合成同幣同期情境 |
| 2 微小正負差與呼叫端隔離 | `_probability_places`、`assess`，新增 `test_last_probability_digit_survives_cancellation_and_six_place_money` | R 兩個方向均失敗。F 續約淨額 0.000001 乘機率差 10⁻¹²⁰，兩向差額 ±10⁻¹²⁶。呼叫端精度 2、28、120，ROUND_DOWN、Emin/Emax 為 −2/2，結果與分數一致，呼叫端旗標未改 | B1、C。未作金額結算或捨入 |
| 3 缺值、明示零及成本歸類 | 原 `_forecast`，新增 `test_missing_cost_*`、`test_large_cost_totals_*` | R 高精度側拋例外。F 另一側缺接洽金額仍列 `cost:outreach` 且差額未知，明示零時貢獻 480。101 筆最大金額履約成本與已加權成本並列，q 為 0、1 及 60 位時均只扣一次 | C、E 同跑舊有缺類、重複來源、非法機率、金額、用途與版本拒絕 |
| 指數與長輸入 | `test_extreme_zero_*`、`test_compact_exponent_*`、`test_long_coefficient_*` | B 未有資源專測。F 保留 5001 位係數末位，極端正負指數的零得到 −50、差額 −720。需超額展開時明確失敗，缺值或零淨額仍可處理 | C、G。下節列工程界線 |
| checkout 等待及隔離 | [platform](../../../qa/test_ux_v4_subscriptions.py)、`test_trial_and_checkout_rejection_leave_business_records_unchanged` | R、F 均跑完。夾帶 assessment 回 422，M01、M02、M10、M12、M14、訂閱請求和紀錄及事件快照均不變 | D、E、S。行程內 TestClient、合成身分與供應商，未開伺服器 |
| 5 同候選獨審與 CI | 最終 PR head、卡上 candidate SHA | 待 Antigravity2 唯讀獨審與 GitHub bus 同版 CI、合併紀錄 | 不以本機結果代替，母卡兩項驗收保留 |

## 可重跑檢查

在對應提交的隔離工作樹使用 Python 3.12.3、pytest 9.2.0。下列測試組有重疊，勿加總。各次有一則既有 Starlette TestClient 使用 httpx 的棄用警告。

```bash
export PYTHONPATH=.:apps/api/src
old=tests/modules/pricing/test_ux5_value_assessment.py
new=tests/modules/pricing/test_ux5_assessment_precision.py
# A
python3 -m pytest -q -rs --tb=short "$old" -k 'not checkout'
# B1
python3 -m pytest -q -rs --tb=short "$new"
# C
python3 -m pytest -q -rs --tb=short "$old" "$new" -k 'not checkout'
# D
python3 -m pytest -q -rs --tb=short "$old" -k checkout --durations=3
# E
python3 -m pytest -q -rs --tb=short --durations=10 tests/modules/pricing
# S
python3 -m pytest -q -rs --tb=short --durations=6 qa/test_ux_v4_subscriptions.py
```

- Supervisor 基準 `848e0e3baa067b5a76df39090d689dec351228a2` 到 B 的 pricing 程式、測試及訂閱 fixture 無差異。先前遭中止的執行沒有計為通過。B 實跑 A 為 36 通過、1 未選、退出 0。另直接呼叫 `assess(original=ORIGINAL, proposal=replace(PROPOSAL, retention_probability=q), evidence=EVIDENCE, policy_version="draft-v3")`，依序輸入 `Decimal("0." + "3" * 60)` 和 `Decimal("0.9")`，只捕捉並印出 Inexact。B、F 探測程序退出 0，數值及例外見表。
- R 實跑 B1 為 10 失敗、5 通過、退出 1。10 項皆為正式函式的 Inexact。F 實跑 B1 為 19 通過，含原 15 項及 4 項資源案例。C 為 55 通過、1 未選。兩者退出 0。
- F 實跑 D 為 1 通過、36 未選，setup 5.13 秒、call 0.06 秒。E 為 177 通過，34.22 秒，四個共用 fixture 的 setup 各 5.35–5.76 秒。S 為 5 通過，38.82 秒。三次皆 0 失敗、0 略過、退出 0。
- F 實跑 `python3 scripts/validate_contracts.py`（14 模組、240 操作、407 schemas、64 事件、447 正例、475 反例）、`python3 scripts/check_public_repository.py` 和 `git diff --check 661cd1d00afe7732618e891a7326461ee06e968c...HEAD` 均退出 0。

### checkout 初始化定位

R 用 `sys.setprofile` 量測 fixture 各段呼叫與返回，`timeout 90s` 下執行 D 的單例另加 `-s -o faulthandler_timeout=15`。含追蹤成本的 setup 18.81 秒，其中 `PlatformRuntime.bootstrap` 17.18 秒，`onboard_customer` 1.23 秒，案例本體 0.18 秒。15 秒堆疊落在 [bootstrap／discover_modules](../../../apps/api/src/longhao_platform/app.py) → [M05 register](../../../apps/api/src/modules/pantheon_intake/plugin.py) → [decision.synthetic.register](../../../apps/api/src/modules/decision/synthetic.py) → [create_router](../../../apps/api/src/modules/decision/http.py) 的 `yaml.safe_load(api/openapi.yaml)`。取樣後繼續跑完，1 通過、36 未選、退出 0。此為本次觀察，無從判定先前中止的唯一原因。未跳過模組初始化或替換 fixture。

### G　極端指數與輸入長度

非零 q 的係數長度為 L，首個有效數字前的小數零位數為 Z。每側預留 `L + min(Z, 1_000_000)` 位，另有前述金額和進位空間。此工程預算限制短科學記號放大的工作量，未改 `Scenario` 的允許值。只有精確結果無法容納時才將 Inexact 轉成明確的 `ValueError`，不回傳近似值。零與缺值無須依指數擴大精度。

`Decimal.as_tuple()` 暫存與顯式係數長度成正比，成本明細仍須逐筆走訪。現有內部物件沒有文字長度或明細筆數上限。F 在以下 256 MiB 位址空間限制內全數斷言通過、退出 0，含匯入 fixture 的最大 RSS 為 72,344 KiB。這只涵蓋列出的樣本。任意長係數仍可能耗盡記憶體，未來如提供外部輸入，須在解析前按該入口資源預算另定限制。未新增機率位數政策。

```bash
(ulimit -v 262144
PYTHONPATH=.:apps/api/src:tests/modules/pricing timeout 30s python3 - <<'PY'
from dataclasses import replace
from decimal import Decimal, MAX_EMAX, MIN_ETINY
from resource import getrusage, RUSAGE_SELF
from test_ux5_value_assessment import PROPOSAL, compare

def delta(q):
    return compare(replace(PROPOSAL, retention_probability=Decimal(q))).delta

assert delta(f"0E{MIN_ETINY}") == delta(f"-0E+{MAX_EMAX}") == -720
assert delta("1E-1000000") == Decimal("-719." + "9" * 999997)
for q in ("1E-1000000000", f"1E{MIN_ETINY}"):
    try:
        delta(q)
    except ValueError as error:
        assert "decimal expansion" in str(error)
    else:
        raise AssertionError(q)
n = 1_100_000
assert delta("0." + "3" * n) == Decimal("-386." + "6" * (n - 4) + "7")
assert delta("1." + "0" * n) == 280
print(getrusage(RUSAGE_SELF).ru_maxrss, "KiB")
PY
)
```

## 接回與保留項

基準 `git grep -nE 'pricing\.assessment|retention_probability|expected_contribution' -- '*.py'` 只有評估器和原測試。未新增正式呼叫端。由母卡在原 CRM 機會接回員工、租戶、物件與用途授權、資料查證和儲存。結果仍為 `internal_simulation`。[Checkout.submit](../../../apps/admin/src/features/subscriptions/Checkout.tsx) 只提交方案、交接與前約識別碼，[SubscriptionCreate](../../../apps/api/src/modules/subscriptions/http.py) 禁止額外欄位，[Subscriptions._terms／create](../../../apps/api/src/modules/subscriptions/service.py) 沿用核定版本和身分。

未改 ProgressPanel、訂閱成立、報價命令、OpenAPI、RBAC、事件或 [contract.contract_service 的 numeric(20,6)](../../../database/migrations/0001_domains.sql)。純計算無寫入、冪等命令、migration 或回填，回退只需撤本卡程式與測試。無新畫面或瀏覽器、PG、外部服務及 UAT 通過主張。母卡的正式政策、對客核准、外部接線、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 均待原流程驗收。
