# UX5-PRICING-DEV-16　報價依核准方案與容量把關

修正 [DEV-15 缺口表](ux5-pricing-subflow-behavior.md)的 G2：未核准、超負荷或暫停的方案仍可報價，客戶接受後也照樣放行。成果接回 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) 的 W01、W04、W05，原卡狀態、相依與正式驗收不變。

**目前不能交審。** 新案例 38 個全部通過，但三個既有測試檔不在本卡範圍，未更新前全套為紅燈。所需修改見[待補範圍](#待補範圍)。

## 選擇理由

- 基準 `origin/dev@b5437d063c807591f95df925000bb54d2dda9246`，含 `2cf110159d551cbc4bdf4f6fd3df5a834225ef86`。DEV-15 的 22 個缺口案例以 `--runxfail` 重跑，全部仍可重現。
- UC-13-E 過期或撤回後仍可接受：已符合，不重做。
- UC-13-C 核准與接受的版本一致：舊版同意已被拒絕，只缺澄清紀錄（G8）。
- UC-13-A 容量或成本依據失效：沒有任何把關，就是 G2。它會讓公司賣出無法履行的服務，涵蓋 A-N01、A-E03、D-E03、E-E01 四案，產品修正只需 pricing 後端。

## 修正內容

接法依[方案契約](../../../database/proposals/ux-v5/pricing/plan-version-contract.md)。`QuoteAuthority` 新增必要的唯讀方法 `plan`，取回本租戶的方案與當次容量讀數。缺少此方法時 `compose_pricing` 回 503，不掛載路由。

| 步驟 | 方案不可承接 | 讀數或依據失效 |
| --- | --- | --- |
| 建立、修訂、核准 | `409 QUOTE_PLAN_BLOCKED`，`detail` 為原因，零寫入 | `503 QUOTE_AUTHORITY_UNAVAILABLE`，零寫入 |
| 對客預覽 | `409 QUOTE_PREVIEW_UNAVAILABLE`，`detail` 為原因 | 同上 |
| 接受重查 | `200`，`accepted: false`，另加 `blocked` 說明原因 | 同上 |
| 退回、撤回、客戶回執、讀歷史 | 照常 | 照常 |

- 原因有 `not_found`、`not_effective`、`expired`、`suspended`、`capacity_insufficient`、`terms_mismatch: 欄位`。別的租戶的方案視為 `not_found`。
- 客戶的接受回執照樣保存。`blocked` 表示客戶已同意，但公司目前不能承接。接受仍不等於契約生效。
- 每次建立、修訂與核准都把方案版本摘要、方案狀態版與讀數編號存入該版報價狀態。兩個儲存庫共用同一份編碼，PostgreSQL 不需改表。舊資料沒有這個欄位也能讀取，報價摘要不變。
- 方案核准不等於個別報價授權。沒有現行公司政策時仍只能試算。
- `commands.py` 的核准、預覽與接受重查原本只查政策，三處都改為同時查方案。沒有留下繞過關卡的舊路徑。

## 重現與結果

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing/test_ux5_recorded_gap_fix.py
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/pricing
node --test tests/modules/pricing/*.test.mjs
python3 -m pytest -q --runxfail --tb=line -p no:cacheprovider tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
```

| 版本 | 範圍 | 退出碼 | 結果 |
| --- | --- | ---: | --- |
| 基準 | 全套 pytest | 0 | 381 通過、22 xfail、92 略過 |
| 基準 | DEV-15 缺口重現（`--runxfail`） | 1 | 22 失敗、12 通過 |
| `7f4cc7eb`，產品碼同基準 | 新案例 | 1 | 31 失敗、4 通過 |
| `e727f2eb` 乾淨匯出 | 新案例 | 0 | 38 通過、0 略過 |
| `e727f2eb` 乾淨匯出 | 全套 pytest | 1 | 317 通過、54 失敗、67 錯誤、3 xfail、92 略過 |
| `e727f2eb` 加待補修改 | 全套 pytest | 0 | 425 通過、17 xfail、92 略過 |
| `e727f2eb` 加待補修改 | Node | 0 | 85 通過 |

修正前，容量已滿的方案仍可建立報價：

```text
E   AssertionError: {"quote_id":"0c2606b4-…","version":1,"number":1,"digest":"37280b74…","status":"pending_approval"}
E        +        where json = <Response [201 Created]>.json
```

修正後同一案例回 `409 QUOTE_PLAN_BLOCKED`、`capacity_insufficient`。

| 驗收 | 測試（省略 `test_`） |
| --- | --- |
| 八種不可售狀態，重送仍拒絕，恢復後同一命令只建立一次 | `a_plan_that_cannot_take_new_business_opens_no_quote` |
| 版本、稽核與副作用次數，核准與接受同一摘要 | `approval_and_consent_name_the_same_version_and_the_plan_behind_it` |
| 接受後失去容量，契約與權益不變 | `an_accepted_quote_keeps_the_answer_and_shows_the_plan_is_blocked` |
| 未核定政策只可試算 | `an_approved_plan_is_not_a_policy_for_individual_quotes` |
| 未授權角色、跨租戶、過期版本 | `role_owner_and_version_are_checked_before_the_plan_is_read` |
| 兩個儲存庫行為一致，交易衝突重試會重讀方案 | `both_repositories_refuse_and_continue_alike`、`a_retry_after_a_conflict_reads_the_plan_again` |

略過的 92 例都在既有的 `test_ux5_quote_persistence.py` 與 `test_ux5_plan_persistence.py`，需 hosted PostgreSQL 16，本 VM 未執行。新案例的 PostgreSQL 部分用替身連線跑正式轉接層，不驗證 SQL、RLS 或資料表限制，這些仍以 CI 的 `pg16-module-storage` 為準。

## 待補範圍

請 Supervisor 將下列檔案加入 `write_scopes`。斷言都沒有放寬，G2 的四個 strict xfail 標記因修正後通過而須移除。

| 檔案 | 修改 |
| --- | --- |
| `tests/modules/pricing/test_ux5_quote_commands.py` | 共用替身 `Sources` 補 `plan`，回傳同租戶的合成核准方案 |
| `tests/modules/pricing/test_ux5_pricing_subflow_behavior.py` | 移除四個 G2 標記，合成方案改用報價所屬租戶 |
| `tests/modules/pricing/test_ux5_pricing_composition.py` | 缺少介面的案例加入 `plan` |

<details><summary>已驗證的修改全文</summary>

```diff
diff --git a/tests/modules/pricing/test_ux5_pricing_composition.py b/tests/modules/pricing/test_ux5_pricing_composition.py
index aafde412..4a9329e9 100644
--- a/tests/modules/pricing/test_ux5_pricing_composition.py
+++ b/tests/modules/pricing/test_ux5_pricing_composition.py
@@ -69,7 +69,7 @@ def create(client, cmd=CREATE_CASE):
     ("quote_repository", "read", "QUOTE_PERSISTENCE_UNAVAILABLE"),
     ("quote_repository", "write", "QUOTE_PERSISTENCE_UNAVAILABLE"),
     *(("quote_authority", name, "QUOTE_AUTHORITY_UNAVAILABLE")
-      for name in ("scope", "fixed_terms", "current_policy", "verified_review", "verified_receipt")),
+      for name in ("scope", "fixed_terms", "current_policy", "plan", "verified_review", "verified_receipt")),
     ("assessment_authority", "current", "ASSESSMENT_AUTHORITY_UNAVAILABLE"),
     ("assessment_source", "load", "ASSESSMENT_AUTHORITY_UNAVAILABLE"),
 ])
diff --git a/tests/modules/pricing/test_ux5_pricing_subflow_behavior.py b/tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
index 7c6ddd52..52139a4f 100644
--- a/tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
+++ b/tests/modules/pricing/test_ux5_pricing_subflow_behavior.py
@@ -33,7 +33,9 @@ from qa.test_ux_v4_compliance import CompanyAuthorityFixture
 from qa.test_ux_v4_matching import TwoTenantAuthenticator
 from qa.test_ux_v4_subscriptions import SubscriptionSeeder
 from test_ux5_assessment_authority import EVIDENCE, GRANT, REF, SNAPSHOT, FakeAuthority, FakeSource
-from test_ux5_plan_versions import HOUR, LIVE, QUOTE_TERMS, TERMS as PLAN_TERMS, active, blocked, decide, reading
+from test_ux5_plan_versions import (
+    HOUR, KINDS, LIVE, NOW, QUOTE_TERMS, TERMS as PLAN_TERMS, Plan, basis, blocked, decide, reading, submit,
+)
 from test_ux5_quote_commands import Sources
 
 
@@ -61,8 +63,16 @@ def actor_id(persona):
     return PERSONAS_BY_KEY[persona].principal().actor_id
 
 
+def active(host, terms=PLAN_TERMS):
+    """An approved plan of the quote's own tenant."""
+    tenant = host.world.tenant_id
+    return decide(submit(Plan.draft(
+        tenant_id=tenant, plan_id="plan-a", terms=terms, maker_id="maker-a", now=NOW,
+        bases=tuple(basis(terms, kind, tenant_id=tenant) for kind in KINDS))))
+
+
 class Originals(Sources):
-    """The server-side originals. plan() is offered for a later wiring; nothing calls it today."""
+    """The server-side originals, including the plan every sale step must pass."""
 
     def __init__(self):
         super().__init__()
@@ -192,7 +202,7 @@ def case(host):
         tenant_id=host.world.tenant_id, service_code=QUOTE_TERMS.service_code,
         offer_version=QUOTE_TERMS.offer_version, version=1, evidence_id="synthetic-policy",
         effective_from=LIVE - HOUR, valid_until=END + HOUR)
-    host.originals.service_plan = active()
+    host.originals.service_plan = active(host)
     return Case(host, host.originals, host.member["customer_id"], host.member["contract_id"])
 
 
@@ -238,14 +248,12 @@ def test_gap_a_n01_a_plan_can_be_drafted_submitted_and_approved(host):
     assert [path for _, path in operations if not path.startswith((QUOTES, "/pricing/opportunities"))]
 
 
-@gap("G2: quote commands never ask for an approved plan")
 def test_gap_a_n01_a_plan_that_was_never_approved_cannot_be_quoted(case):
     case.originals.service_plan = None
     response = case.create()
     assert not response.is_success, (response.status_code, response.json()["status"])
 
 
-@gap("G2: quote commands never read capacity or a suspension")
 @pytest.mark.parametrize("state", ["capacity_insufficient", "suspended"])
 def test_gap_a_e03_a_plan_that_stopped_new_business_takes_no_new_quote(case, state):
     before = Case(case.host, case.originals, case.customer, case.contract)
@@ -296,7 +304,7 @@ def quote_member_service(case, **changes):
     terms = current_service(case.host, **changes)
     case.originals.policy = replace(case.originals.policy, service_code=terms["service_code"])
     case.originals.terms["terms-1"] = quoted = replace(QUOTE_TERMS, **terms)
-    plan = case.originals.service_plan = active(replace(PLAN_TERMS, **{
+    plan = case.originals.service_plan = active(case.host, replace(PLAN_TERMS, **{
         name: getattr(quoted, name) for name in ("service_code", "service_scope", "package_version_id",
                                                  "tax_mapping_version", "amount", "relationship")}))
     try:
@@ -564,7 +572,6 @@ def test_gap_d_e02_a_start_date_that_conflicts_with_the_contract_is_shown(host,
         str(end), days, approved.json()["status"])
 
 
-@gap("G2: an accepted quote ignores capacity that was lost afterwards")
 def test_gap_d_e03_lost_capacity_is_shown_on_an_accepted_quote(case):
     ok(case.approved().receipt("accepted"))
     if not case.accepted():
@@ -654,7 +661,6 @@ def test_gap_e_n01_the_original_opportunity_records_the_refusal(host, case):
     assert after != before, after["state"]
 
 
-@gap("G2: losing capacity does not stop an approved quote that was not sent")
 def test_gap_e_e01_lost_capacity_stops_an_unsent_quote(case):
     ok(case.approved().preview())
     case.originals.service_plan = decide(case.originals.service_plan, "suspend", LIVE)
diff --git a/tests/modules/pricing/test_ux5_quote_commands.py b/tests/modules/pricing/test_ux5_quote_commands.py
index 423ef443..3f122ee5 100644
--- a/tests/modules/pricing/test_ux5_quote_commands.py
+++ b/tests/modules/pricing/test_ux5_quote_commands.py
@@ -13,9 +13,11 @@ import pytest
 
 from longhao_platform.types import Command, PlatformError, Principal
 from modules.pricing.commands import QuoteCommands, QuoteScope
+from modules.pricing.plans import VerifiedAvailability
 from modules.pricing.quotes import FixedTerms, VerifiedPolicy, VerifiedReceipt, VerifiedReview
 from modules.pricing.repository import SQLiteQuoteRepository
 from qa.test_ux_v4_subscriptions import platform as subscription_platform
+from test_ux5_plan_versions import KINDS, TERMS as PLAN_TERMS, Plan, basis, decide
 
 
 START = datetime(2026, 12, 18, tzinfo=UTC)
@@ -44,6 +46,21 @@ ACCEPT = command("receive_quote_receipt", 2, evidence_id="accept")
 REVISE = command("revise_quote", 3, terms_ref="terms-2")
 
 
+HOUR = timedelta(hours=1)
+PLAN = replace(PLAN_TERMS, effective_from=START, valid_until=END + timedelta(days=90), **{
+    name: getattr(TERMS, name) for name in ("service_code", "service_scope", "offer_version", "package_version_id",
+                                            "tax_mapping_version", "amount", "relationship")})
+
+
+def plan_for(tenant):
+    """An approved synthetic plan for TERMS, with room for new business."""
+    bases = tuple(basis(PLAN, kind, tenant_id=tenant, effective_from=START - 3 * HOUR,
+                        valid_until=PLAN.valid_until + HOUR) for kind in KINDS)
+    plan = Plan.draft(tenant_id=tenant, plan_id="plan-a", terms=PLAN, bases=bases, maker_id="maker",
+                      now=START - 2 * HOUR)
+    return decide(plan.submit(expected_version=1, actor_id="maker", now=START - 2 * HOUR), at=START - HOUR)
+
+
 class Sources:
     """Only upstream lookups are synthetic. Never derive evidence from a requested digest."""
     def __init__(self):
@@ -68,6 +85,14 @@ class Sources:
     def current_policy(self, scope, terms):
         return self.policy
 
+    def plan(self, scope, terms):
+        plan = plan_for(scope.tenant_id)
+        version = plan.releases[0].snapshot
+        return plan, VerifiedAvailability(
+            tenant_id=version.tenant_id, plan_id=version.plan_id, version_digest=version.digest,
+            evidence_id="reading", basis_ids=tuple(b.evidence_id for b in version.bases), committed=0,
+            overloaded=False, observed_at=self.now, valid_until=self.now + HOUR)
+
     def verified_review(self, principal, snapshot, evidence_id):
         return self.reviews.get(evidence_id)
 
```

</details>

## 接回原卡

- 仍可重現：G1、G3 至 G16，共 17 個 xfail。內容與所需檔案見 DEV-15 缺口表。
- 正式的方案來源尚未接線，須由宿主提供 `plan`，依租戶、服務與方案版本取回方案及即時容量。
- 關卡不保留名額。兩筆報價可同時通過，UC-04 建立申辦時仍須鎖定並扣減容量。
- 接受重查只在讀取當下有效。UC-04 消耗時須在自己的交易內重查。
- 方案改版後，舊版報價會以 `terms_mismatch: offer_version` 停止。是否放行待公司核定撤銷政策。
- 工作台收到 `blocked` 時仍顯示「目前沒有有效的同版接受證據」，須由 S13.3 畫面改為顯示原因。
- [HTTP 契約提案](../../../database/proposals/ux-v5/pricing/quote-http-contract.md)須補 `blocked` 與 `QUOTE_PLAN_BLOCKED`，方案契約提案的「沒有任何呼叫端」也已過時。兩檔不在本卡範圍。
