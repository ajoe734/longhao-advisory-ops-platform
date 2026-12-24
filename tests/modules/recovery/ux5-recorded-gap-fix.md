# UX5-OPS-DEV-26　修正 G6：圍堵者不得驗證自己的修復

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) W04、UC-21-D 步驟 4，案例 UX5-UC-21-D-N01。缺口來自 [UX5-OPS-DEV-25](ux5-ops-subflow-behavior.md)。原卡 UX5-OPS 的狀態、候選與外部驗收不變。

## 選擇

基底 `origin/dev@c3cb2dff8b680fa9101b3ccb78324819f8a9c9e2`，含 `63ac300aa2c0387ed3f526e508eccb0a99c2d361`。DEV-25 的重現程式在此版本仍是 18 例全部失敗，G1 至 G18 都還在。

| 依序評估 | 結論 | 理由 |
| --- | --- | --- |
| G1 三類事件未登錄 | 不選 | 必須改 `events/registry.json` 與共用契約，本卡禁止 |
| G18 還原後重送交付 | 不選 | 根因在 `legendflow_delivery/service.py` 的 `process_job`，不在 recovery 模組 |
| G6 圍堵者自行驗證修復 | **選定** | 判斷缺在 `security_incident.py` 的 `_record`，所需的圍堵者紀錄已在案件歷程，不需新欄位、契約或政策值 |

## 修正前重現

測試是 [test_ux5_recorded_gap_fix.py](test_ux5_recorded_gap_fix.py)，經 `create_app` 掛載的正式 HTTP 路由執行。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/recovery/test_ux5_recorded_gap_fix.py
```

退出 1，4 例全部失敗在同一個規格斷言。圍堵者送出 `verify` 得到 200，版本由 5 進到 6：

```text
test_ux5_recorded_gap_fix.py:126: in test_the_person_who_contained_an_incident_cannot_verify_its_repair
    incident.refuse(CONTAINER, "verify", 403, SAME_PERSON)
E   AssertionError: {"incident_id":"e5eca7cd-b281-49ca-8cfb-96cbbddbc63d","version":6,"action":"verify"}
E   assert (200, None) == (403, 'INCIDE...ION_REQUIRED')
```
