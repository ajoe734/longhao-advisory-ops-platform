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

修正前的輸出，退出 1：

```text
tests/modules/ownership_pool/test_ux5_recorded_gap_fix.py:63: in test_a_resumed_service_refuses_the_outdated_claim
    desk.refused("sales-2", path, desk.pool_claim("sales-2"), etag, *UNAVAILABLE)
E   assert (201, None) == (409, 'pool_e...ot_available')
1 failed, 2 warnings in 14.28s
```
