# S14.2 結案阻擋依據與驗收探針差異

對象是 S14.2 驗收探針使用的兩個種子案件。資料全部為合成，沒有連接外部系統。

## 逐案判定

M14 只有一筆退款，由客服在「帳單與服務期間」案上提出，狀態 `approval_pending`，尚待財會覆核。種子步驟在 `synthetic_seed.py` 的 `finance_operations()`，以 `case_id` 指明所屬案件。

| | 合成客服受理 | 帳單與服務期間 |
| --- | --- | --- |
| 建立者 | 客服，建案時連結契約 | 會員本人，沒有填契約 |
| 客戶 | 合成客戶甲 | 合成客戶甲 |
| 案件契約 | 甲的契約 | 未連結 |
| 退款的 `case_id` | 不是本案 | **是本案** |
| 退款的客戶、契約、原付款 | 同客戶、同契約，但屬於另一案 | 甲、甲的契約、甲的原付款 |
| `linked_refund_id` | 空值。本案沒有退款 | 空值。財會確認後才連結，待覆核不等於沒有退款 |
| 應否因退款擋結案 | 不應擋 | 應擋。客戶的退款請求還沒有結果 |
| `X-Service-Closure-Block` | `notice_required`（尚無本輪通知證據） | `refund_outcome_pending` |

產品只查 `case_id` 等於本案的退款（`SyntheticCaseSources.case_refund`），同客戶、同契約的其他案件不受影響。兩案判定都正確，因此更新探針的逐案預期。

## 查核時發現並修正的缺陷

「帳單與服務期間」這類會員自建案沒有契約與付款。退款確認後，歸屬核對一直回 `refund_ownership_mismatch`。承辦只能補連付款，不能補連契約，因此無法結案。

- 重現：在 `013d0c13` 上，`save_case_progress` 帶 `contract_id` 回 422 `unsupported fields: contract_id`。
- 修正（`8004bfc7`）：「儲存處理」可補連原契約。契約與付款分別由 M02、M14 核對為同一客戶，已連結者不可改換，不符回 409。退款歸屬的核對沒有放寬。
- 測試：`test_ux5_case_continuity.py::test_refund_blocks_only_the_case_it_was_requested_for` 同時證明同契約的另一案可以結案。畫面測試在 `service-workspace.test.mjs`。

## 已更新的探針

- `run.py`：佇列列改取自佇列查詢，另由 M13、M02、M14 的儲存庫匯出原始紀錄 `source.originals`。原本的 `cases` 取自明細回應，已含 `context`，不能作為獨立依據。執行前後的原始紀錄也須一致。
- `service.mjs`：逐案核對阻擋值、原話、退款狀態。明細只准比佇列列多出 `context`。
- `test_service.py`：逐案預期，並核對退款所屬的案件、客戶、契約與原付款。

## 合跑時的誤判（已修正）

`b2dd1af3` 的 hosted `ux5-uat`（run 51734915963）有 14 項失敗。其中 13 項在 `test_service.py`，原因是下節的 `receipt.py` 差異尚未套用。另一項 `test_runner.py::test_all_selected_share_member_fixture` 有兩個原因：先遇到本節的 `run.py` 誤判，修正後仍會因同一份 `receipt.py` 差異而失敗。因此差異套用前，這 14 項在本分支上仍是紅的。

- 原因：`--all` 合跑時，S16.2 會為同一客戶新增一筆退款，`case_id` 為空。S14.2 的前後比對納入全部退款，因此誤判服務資料有變動，回 `service business effects`。
- 修正（`10904ed9`）：只比對有 `case_id` 的退款，以及本案的契約。
- 回歸：`test_service.py::test_refund_changes_that_concern_the_cases`。無案件的退款不算變動；任一案多出退款，或原退款狀態改變，都必須判為變動。
- 負向對照：同一組測試配上修正前的 `run.py`，無案件退款一例失敗，其餘三例通過。
- 本分支實測（`10904ed9` 的程式）：合跑測試的錯誤由 `service business effects` 變成 `service detail differs from fixture`。
- 暫存複本實測：同一版程式加上 PR 569（`0aa9e2a0`）的 `receipt.py` 與下列兩份差異，跑本文末的命令，223 項全過，退出碼 0。

## `receipt.py` 需要的差異（尚未套用）

`receipt.py` 目前由 PR 569 修改，本卡不寫入。**套用前，S14.2 的收據驗證會失敗**，因為現行程式要求明細與佇列列完全相同，且兩案都是 `notice_required`。

- `context` 逐欄由 `source.originals` 重建，並核對種子的原話與事件。沒有任何欄位取自明細回應。
- 其餘欄位維持嚴格相等：明細必須等於佇列列加上重建的 `context`。
- 阻擋值依退款所屬案件決定，兩案不共用。

```diff
--- a/tests/e2e/ux5_uat/receipt.py
+++ b/tests/e2e/ux5_uat/receipt.py
@@ -960,6 +960,49 @@
     return initial, other


+def service_context(row, held, source):
+    """Rebuild what the detail adds to the queue row, and what holds the case open, from the owners' own records."""
+    records = source["originals"]
+    stamp = lambda at: at and at.replace("+00:00", "Z")
+    case, = (r for r in records["cases"] if r["id"] == row["id"])
+    waiting = row["id"] == held["id"]
+    words, trail = (("請問年費的服務期間從哪一天開始計算？", [("started", "case_opened"), ("assigned", "billing_queue")])
+                    if waiting else ("合成客服來源摘要", [("started", "case_opened")]))
+    require(case["description"] == words and case["contract_id"] == row["linked_contract_id"]
+            and all(case[k] == row[k] for k in ("customer_id", "subject", "category"))
+            and not any(case[k] for k in ("payment_id", "publication_id", "delivery_id", "activity_id",
+                                          "joined_to_case_id", "original_content_asset_id", "research")),
+            "wrong original service case")
+    events = sorted((r for r in records["events"] if r["case_id"] == row["id"]), key=lambda r: r["occurred_at"])
+    require([(e["action"], e["reason_code"]) for e in events] == trail and not any(
+        e[k] for e in events for k in ("target_queue", "restricted", "note", "next_step", "next_step_due_at")),
+            "wrong original service events")
+    contract, = (r for r in records["contracts"] if r["id"] == source["contract"])
+    require(same(contract, dict(id=source["contract"], customer_id=source["customer"], status="effective",
+                                terminated_at=None)), "wrong original contract")
+    # M14 holds one refund. It was opened for the member's own case and nobody has approved it.
+    # The other case has the same customer and contract, but that refund is not its business.
+    refund, = records["refunds"]
+    require(same(refund, dict(id=refund["id"], case_id=held["id"], customer_id=source["customer"],
+                              contract_id=source["contract"], original_payment_id=source["payment"],
+                              status="approval_pending")), "wrong original refund")
+    related = sorted((r for r in records["cases"] if r["id"] != row["id"] and r["customer_id"] == row["customer_id"]
+                      and r["category"] == row["category"]), key=lambda r: r["created_at"], reverse=True)
+    require(len(related) == 13 and not any(r["joined_to_case_id"] for r in related), "wrong original related cases")
+    context = dict(
+        description=words, original_content_asset_id=None, resolutions=[], progress=None, payment=None, delivery=None,
+        research=None, activity=None, work_sessions=[],
+        events=[dict(action=e["action"], occurred_at=stamp(e["occurred_at"]), actor_id=e["actor_id"], target_queue=None,
+                     restricted=False, reason_code=e["reason_code"], note=None, next_step=None, next_step_due_at=None)
+                for e in events],
+        contract=dict(id=contract["id"], state="effective", ended_at=None) if row["linked_contract_id"] else None,
+        refund=dict(id=refund["id"], state="approval_pending") if waiting else None,
+        related_cases=[dict(id=r["id"], case_number=r["case_number"], relation="possible_duplicate", subject=r["subject"],
+                            state=r["status"], intake_channel=r["intake_channel"], created_at=stamp(r["created_at"]))
+                       for r in related])
+    return context, "refund_outcome_pending" if waiting else "notice_required"
+
+
 def service_fields(row, tab, http):
     assignee = row["assignee_id"]
     if tab == "queue":
@@ -1022,6 +1065,7 @@
     if failure:
         return failure
     initial, other = service_cases(world)
+    contexts = {row["id"]: service_context(row, other, world["source"]) for row in (initial, other)}
     # The outer HTTP middleware sets its own correlation header. M13's
     # problem ID is independent. Match each App response to the server copy.
     originals = iter(world["http"])
@@ -1074,7 +1118,7 @@
                 body = item["body"]
                 expected = dict(actor=actor, actor_id=actor_id, method="GET", path=path, body=body,
                                 status=403 if refusal else 200, correlation=cid,
-                                etag=f'"{row["version"]}"' if detail else None, block="notice_required" if detail else None)
+                                etag=f'"{row["version"]}"' if detail else None, block=contexts[row["id"]][1] if detail else None)
                 require(same(item, expected), "wrong service HTTP identity, route or ETag")
                 if refusal:
                     problem = body["correlation_id"]
@@ -1090,7 +1134,8 @@
                                    case=None if tab == "queue" else row["id"], result="succeeded",
                                    version=None if tab == "queue" else row["version"]))
                 if detail:
-                    require(same(body, row), "service detail differs from fixture")
+                    require("context" not in row and same(body, dict(row, context=contexts[row["id"]][0])),
+                            "service detail differs from the originals")
                     continue
                 items = body["items"]
                 at = datetime.fromisoformat(body["as_of"])
```

## 負例（與上列差異一起套用）

共 43 例。每例都重算雜湊，因此是由原始紀錄比對拒絕，不是由雜湊拒絕，並核對拒絕理由。

| 情境 | 例數 |
| --- | --- |
| 兩案各自缺 `context`、多出欄位、明細其他欄位不符 | 6 |
| 兩案各自竄改 `context` 的 13 個欄位 | 26 |
| 兩案的 `context` 互換 | 1 |
| 兩案各自用錯阻擋值、缺阻擋值，以及互換 | 5 |
| 佇列列混入 `context` | 1 |
| 原始紀錄的退款改屬另一案、改為已完成、原話不同、多出下一步 | 4 |

```diff
--- a/tests/e2e/ux5_uat/test_service.py
+++ b/tests/e2e/ux5_uat/test_service.py
@@ -339,6 +339,74 @@
         receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)


+CONTEXT = ("description", "original_content_asset_id", "events", "resolutions", "progress", "contract", "payment", "refund",
+           "delivery", "research", "related_cases", "work_sessions", "activity")
+ORIGINALS, HEADERS = "service detail differs from the originals", "wrong service HTTP identity"
+# Steps that read each case's detail: the first case, then the second one before and after a reload.
+DETAILS = ((1, 2), (4, 5, 6, 7))
+
+
+@pytest.mark.parametrize("fault,reason", [
+    *((f"{case}:{key}", ORIGINALS) for case in (0, 1) for key in ("missing", "extra", "detail", *CONTEXT)),
+    ("swapped_contexts", ORIGINALS), ("0:block", HEADERS), ("1:block", HEADERS), ("0:no_block", HEADERS),
+    ("1:no_block", HEADERS), ("swapped_blocks", HEADERS), ("queue_context", "service detail differs"),
+    ("refund_moved", "wrong original refund"), ("refund_settled", "wrong original refund"),
+    ("words", "wrong original service case"), ("next_step", "wrong original service events"),
+])
+def test_reject_service_context(tmp_path, observations, fault, reason):
+    """Hashes are recomputed, so only the comparison with the owners' records can refuse these."""
+    context, rows, original, source, _ = observations
+    trace, world = deepcopy((original, source))
+    steps, originals = trace["checks"][1]["steps"], world["source"]["originals"]
+    details = [[steps[i]["http"]["detail"] for i in group] for group in DETAILS]
+    case, _, key = fault.partition(":")
+    if key:
+        for item in details[int(case)]:
+            body = item["body"]
+            if key in ("block", "no_block"):
+                item["block"] = None if key == "no_block" else BLOCKS[world["cases"][1 - int(case)]["subject"]]
+            elif key == "missing":
+                del body["context"]
+            elif key == "extra":
+                body["context"]["reviewed"] = True
+            elif key == "detail":
+                body["priority"] = "urgent"
+            else:
+                body["context"][key] = [] if body["context"][key] is None else None
+    elif fault in ("swapped_contexts", "swapped_blocks"):
+        first, second = (deepcopy(group[0]) for group in details)
+        for group, other in zip(details, (second, first)):
+            for item in group:
+                if fault == "swapped_blocks":
+                    item["block"] = other["block"]
+                else:
+                    item["body"]["context"] = other["body"]["context"]
+    elif fault == "queue_context":
+        world["cases"][0]["context"] = details[0][0]["body"]["context"]
+        for check in trace["checks"]:
+            for index in (0, 3):
+                for row in check["steps"][index]["http"]["queue"]["body"]["items"]:
+                    if row["id"] == world["cases"][0]["id"]:
+                        row["context"] = world["cases"][0]["context"]
+    elif fault == "refund_moved":
+        originals["refunds"][0]["case_id"] = world["cases"][0]["id"]
+    elif fault == "refund_settled":
+        originals["refunds"][0]["status"] = "closed"
+    elif fault == "words":
+        next(r for r in originals["cases"] if r["id"] == world["cases"][1]["id"])["description"] = "其他問題"
+    else:
+        assert fault == "next_step"
+        originals["events"][0]["next_step"] = "已約定"
+    by_id = {o["correlation"]: o for o in world["http"]}
+    for check in trace["checks"]:
+        for step in check["steps"]:
+            for item in step["http"].values():
+                by_id[item["correlation"]]["sha256"] = receipt.service_digest(item)
+    artifacts(tmp_path, trace, world)
+    with pytest.raises(ValueError, match=reason):
+        receipt.report(tmp_path, context, rows, [SCREEN], COMMANDS)
+
+
 @pytest.mark.parametrize("outcome", ["partial", "failure", "missing"])
 def test_service_dispatch_and_cli(tmp_path, monkeypatch, observations, outcome):
     """Keep real CLI selection, runner and verifier. Stand in only for build, listener and browser."""
```

套用後須先提交再測，`receipt.py` 會拒絕未提交的工具檔。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_service.py tests/e2e/ux5_uat/test_runner.py tests/e2e/ux5_uat/test_catalog.py
```
