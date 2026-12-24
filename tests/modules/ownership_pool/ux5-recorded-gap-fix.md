# UX5-ATTRIBUTION-DEV-14 服務恢復後拒絕依舊中斷紀錄認領

**開發證據**　修正 [UX5-ATTRIBUTION-DEV-13 對照](ux5-attribution-subflow-behavior.md)記錄的 G25 一項。接回母卡 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 第 4 節 UC-12-F 的 E04。母卡的相依、畫面驗收與正式驗收都保留，其 ledger 的 `NOT_RUN_AT_ACCEPTANCE_SHA` 不因本卡改變。

- 分支 `claude2/ux5-attribution-dev-14`，基準 `origin/dev` `42c45f80`，已含 `cd25ea24ffd08972b46bbf59b096714790803c0f`。
- 只用合成測資。七天中斷、獎金率與成熟天數仍未核定，本卡沒有訂定任何正式值。

## 缺口清單與選擇

在基準版執行 DEV-13 文件的重現程式：29 例全部失敗，退出 1，失敗位置與該文件的描述相同。G16 由既有測試 `test_submit_without_target` 重現（通過，退出 0）。因此 G01 至 G27 在最新主線都還存在。DEV-13 沒有以 `xfail` 標示缺口，沒有標記需要移除。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/ownership_pool/ux5-attribution-subflow-behavior.md > /tmp/ux5_attribution_gaps.py
python3 -m pytest -q --tb=line -p no:cacheprovider --rootdir=. /tmp/ux5_attribution_gaps.py
python3 -m pytest -q -p no:cacheprovider tests/modules/analytics/test_ux5_improvement_handoff_http.py::test_submit_without_target
```

ownership_pool 相關的缺口逐項判斷能否只在模組後端內完整修正：

| 缺口 | 基準版輸出 | 判斷 | 原因 |
| --- | --- | --- | --- |
| **G25（F-E04）服務恢復後仍可依舊中斷紀錄認領** | 認領 201，規格預期 409 | **選定** | 所需契約資料已在 M11 的 `state.contracts`，判斷只在 `service.py`，拒絕碼已有，不改契約 |
| G21（F-E01）未來時間正式回收 | 202，原歸屬 `released` | 不選 | 可在模組內修正，但只能選一項，優先序在 G25 之後 |
| G22（F-E02）正式釋出引用草稿政策 | 引用 `company_pool_lapse:2`，應為 `:1` | 不選 | `workers/tasks/ownership_pool/consumer.py` 的 `_ensure_pool_baseline` 有相同選法，只改模組會留下兩種行為 |
| G23（F-E02）模擬不列候選與原因 | 只有件數 | 不選 | 回應欄位須改共用契約 |
| G24（F-E03）客訴未結仍可認領、開商機與聯絡 | 201、201、201 | 不選 | 限制旗標的來源與開商機都在模組外 |
| G26（F-N01、E04）商機未連回認領 | 422；另一業務也開商機為 201 | 不選 | 只在 `crm` |
| G03(b)（A-E01）離職生效早於歸屬起點 | 422 `invalid_interval_order` | 不選 | 屬 UC-12-A，不在本卡優先範圍，且 (a) 在 `crm` |

其餘 G01、G02、G03(a)、G04 至 G20、G27 屬 `crm`、獎金、分析或財會模組，不在本卡範圍。

## 最小重現

核定政策下，客戶因服務中斷被正式收回公司名單。之後 M02 契約事件帶入仍有效的新契約，另一位業務再以原版本認領。

```bash
python3 -m pytest -q --tb=short -p no:cacheprovider tests/modules/ownership_pool/test_ux5_recorded_gap_fix.py
```

修正前版本 `ef1aaf20`（只比基準多了測試與本文）的輸出，退出 1：

```text
tests/modules/ownership_pool/test_ux5_recorded_gap_fix.py:63: in test_a_resumed_service_refuses_the_outdated_claim
    desk.refused("sales-2", path, desk.pool_claim("sales-2"), etag, *UNAVAILABLE)
E   assert (201, None) == (409, 'pool_e...ot_available')
1 failed, 2 warnings in 14.28s
```

修正版 `3c8061da` 執行同一檔案：16 過，退出 0。該次認領回 409 `pool_entry_not_available`。

## 修正

- `OwnershipPoolService._paid_service_coverage` 是唯一的有效服務判斷，讀取客戶在 M11 的全部契約期間。`_evaluate_customer` 原有的計算已刪除，改用它。
- `_pool_entry_live_state` 對 `paid_service_lapse` 項目加查有效服務，有則回 `suppressed`。
- `claim_pool_customer` 在同一交易內改用 `_pool_entry_live_state`，刪除原本另寫的狀態與限制檢查。認領與名單因此共用一個判斷：不能認領的項目在名單上也沒有認領動作。
- 拒絕碼沿用 `pool_entry_not_available`，前端 `claimRecovery.ts` 已能處理。拒絕只寫一筆稽核，不寫項目、歸屬、收據或事件。
- `domain.py` 只更新一處說明文字。契約、前端、workers、`registry.json` 與 `ci.yml` 都沒有變更。

`unassigned_web`、`employee_departure` 與 `manual_release` 的客戶本來就可能仍有有效服務，規則不變。

### 保留的界線

- 恢復的服務再次結束後，原項目立即可認領，不會重新計算七天，名單上的中斷起點也仍是舊值。是否重算屬復訂處理政策，待核定。
- 服務恢復的客戶仍歸公司，不會自動還給原業務。主管可依最新版本改派。
- 畫面把 `suppressed` 一律顯示為「受限（不可促銷）」，看不出是服務已恢復。改顯示須動到前端，且可能要新增契約欄位。
- 本卡只處理認領。G21 仍在：以未來時間執行正式回收仍會錯誤釋出原歸屬，只是所產生的項目在服務有效期間不能認領。

## 驗收對照

T 為[新增測試](test_ux5_recorded_gap_fix.py)，函式名稱省略 `test_`。

| 驗收項 | 證據 |
| --- | --- |
| 缺口清單、最新主線重現、選定項目與理由 | 上節表格 |
| 修正前從正式 HTTP 入口重現 | 最小重現的輸出，以及下節的舊版對照 |
| 終態、版本、稽核與副作用次數 | T `a_resumed_service_refuses_the_outdated_claim`：歸屬、契約、收據與事件不變，項目版本不變，稽核恰好一筆拒絕，名單顯示與拒絕一致 |
| 未授權角色、過期版本、同命令重送 | T `a_refused_command_can_be_resent_and_later_claims_once`：行銷與代他人認領 403，缺版本 428，舊版本 412，原鍵重送仍為 409。服務結束後同一命令只成功一次。T `a_service_after_the_claim_changes_neither_owner_nor_receipt`：已成功的認領重送只回原收據 |
| 併發，不產生第二個主要承辦 | T `two_claims_on_an_outdated_entry_both_fail`、`a_claim_racing_the_new_service_leaves_one_owner`：兩人認領與契約事件同時進行，最多一人成功，未結束的歸屬恰好一筆 |
| 原指派歷史與契約資料保留 | 上述案例及 T `a_supervisor_can_still_correct_the_owner_of_a_resumed_customer` |
| 未核定政策只產生模擬 | T `an_unapproved_policy_opens_nothing_to_claim` |
| 其他入池原因仍可認領 | T `other_entry_reasons_stay_claimable_with_a_service_in_force` 三例 |
| 沒有新舊兩套判斷 | T `the_evaluation_and_the_claim_agree_on_what_is_in_force` 六例：期限前一微秒與到期當下、撤約、服務提前結束、其他客戶、其他租戶。搜尋 `effective_end(`，模組內只有 `_paid_service_coverage` 呼叫 |

## 驗證結果

產品與測試版本為 `3c8061da`，其後只更新本文。環境為 Python 3.12.3、pytest 9.2.0。全套依檔案分三段在前景執行。新增案例不連 PostgreSQL。

| 命令（環境變數同上） | 結果 | 退出碼 |
| --- | --- | --- |
| `tests/modules/ownership_pool`，不含下兩列的檔案 | 180 過，含新增 16 例 | 0 |
| `test_ux5_attribution_subflow_behavior.py`（DEV-13） | 22 過 | 0 |
| `test_ux5_postgres_composition.py`、`test_ux5_postgres_recovery.py` | 42 過 | 0 |
| `qa/test_ux_v4_crm.py qa/test_ux_v5_workbench_assignment.py` | 20 過 | 0 |
| 最終版新增測試搭配修正前版本 `ef1aaf20` 的產品碼 | 4 敗、12 過，4 例都因舊項目仍可認領而失敗 | 1 |

ownership_pool 全套合計 244 過、0 敗、0 略過，即 DEV-13 的 228 例加本卡 16 例。`qa/test_ux_v4_crm.py` 也沒有略過，因此沒有既有略過項目。前端沒有變更，未執行 Node 測試。hosted CI 與獨立審查由候選流程記錄。

## 待 Supervisor 處理

- `ux5-attribution-subflow-behavior.md` 不在本卡寫入範圍，內容未更動，其中 G25 仍列為待修。它的 G25 重現程式先從名單取「可認領」的項目，修正後該項目不再列為可認領，程式會在取項目時以 `ValueError` 停止，不會走到原斷言。DEV-13 的測試不需修改。
- G01 至 G24、G26、G27 接回 UX5-ATTRIBUTION。模組內可優先安排 G21。G22 須把 `workers/tasks/ownership_pool/consumer.py` 一併列入寫入範圍。
