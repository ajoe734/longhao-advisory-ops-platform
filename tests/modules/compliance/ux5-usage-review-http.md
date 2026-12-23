# UX5-COMPLIANCE-DEV-16｜使用審查的 HTTP 端點

接回 **UX5-COMPLIANCE** 的 UC-18-B（S18.2、W02、W03）HTTP 部分。原卡及其候選未改，本文不代表母卡通過。路徑、角色、標頭、錯誤碼與後續接線見 [HTTP 契約](../../../database/proposals/ux-v5/compliance/usage-review-http-contract.md)。

## 結論

- 偏離登錄、止用、止用查詢、異人複驗與讀回，都可從正式應用入口操作。
- **正式組裝的 PostgreSQL 仍不能保存偏離。** `events/registry.json` 沒有 `compliance.usage_review_changed`，四個偏離命令回 503 且零寫入。這是服務契約的缺口，HTTP 層沒有繞過。
- 下表的 PostgreSQL 案例除最後一列外都是**預演**：以宿主的 `event_registry_path` 加入提案事件，其餘為正式 router、服務、repository、全部編號 migration 與 longhao_m14 角色。

## 版本

- 起點 `16cd38f4`，含 `46a12878`。該版沒有這些端點，也沒有前一執行者的分支或未提交修改。
- 重現提交 `1f6ed4b4f5ad1161f473e286f7d63cfae0c90de1`：只有案例，`http.py` 為舊版。25 案全敗，GET 回 404。
- 程式與測試版本 `dddcf06e06b3926f01a37cd1ecb41663ba6fd32f`。之後只加文件。候選 SHA 以 handoff 與 PR head 為準。

## 修改

只改 `http.py`：

- `register` 接上一個 GET 與三個 POST，沿用 `principal`、`mutate`、`_expected`、`_read_response`。沒有另建權限或冪等處理。
- 受信來源由宿主的 `compliance_usage_source` 提供。未設定時，使用維持「內容未核對」。
- `/uses` 與 `command-receipts:lookup` 只回公開的 `ComplianceMaterial`，審查結果由 `/usage-review` 讀取。

## 逐項驗證

案例在 [test_ux5_usage_review_http.py](test_ux5_usage_review_http.py)。狀態變更與讀回都經 `create_app` 掛載的路由，在記憶體與 PostgreSQL 各跑一次，另有標示者除外。替身為受信來源、合成附件、合成身分與稽核鏈前筆摘要。

| 驗收 | 案例 | 觀察結果 |
| --- | --- | --- |
| 1. 登錄偏離並讀回 | `test_a_deviation_is_recorded_…` | 讀回核准版次、摘要、決定與內容雜湊，以及實際內容原文與差異。四種讀者結果相同 |
| 2. 止用後拒絕新使用，歷史不變 | `test_new_use_stays_refused_…` | 開案、提出止用、確認停止後的新使用都回 409，不查來源也不寫入。既有使用、成效、版次與案件事實不變 |
| 3. 異人複驗 | `test_the_recorder_cannot_close_…` | 登錄人兼具覆核角色仍回 403，止用提出人亦同，各留一筆拒絕稽核。另一位覆核人結案成功 |
| 4. `If-Match` | `test_if_match_is_required_…`（四個命令） | 缺少 428、11 種錯誤格式 422、過期與超前版本 412。業務資料、稽核、收據、拒絕稽核與來源呼叫皆無增加 |
| 5. 冪等 | `test_the_original_key_…` | 四個命令重送都回原狀態碼與原內容，同鍵異文 409，缺鍵或格式不符 428，皆無寫入 |
| 6. 角色與租戶 | `test_roles_and_tenants_…` | 他租戶具全部角色仍回 404。存在與不存在的素材回應相同，只有關聯編號不同。無權角色 403，未驗證 401 |
| 7. 重建後讀回 | `test_a_rebuilt_service_…`（PostgreSQL） | 新程序的新應用讀回相同審查與素材，四個命令重送取回原結果。未完成的案件可由下一個應用以原止用請求接續結案 |
| 8. 既有回歸 | 下節 | 全部通過，略過項由 CI 補足 |
| 其他拒絕 | `test_refusals_keep_…` | 本文、案件、順序錯誤零寫入。來源故障後可用原鍵再試 |
| 公開契約 | `test_a_matched_use_…`、`test_without_a_host_source_…`（記憶體） | 回應符合 `ComplianceMaterial`。請求夾帶來源或內容欄位回 422 |
| 正式組裝的 PostgreSQL | `test_postgres_refuses_deviations_…` | 四個命令 503，零寫入 |

### 請獨審判定

- 驗收 7 及驗收 1 至 6 的 PostgreSQL 部分只有預演證據。記憶體模式用的是預設組裝與正式事件登錄。
- 驗收 2 的「止用後」採服務現有規則：從開案擋到複驗結案為止。結案後，核准版本可以再使用。
- `/uses` 判定為偏離時回 201，呼叫端必須讀 `/usage-review`。這是為了不改公開契約。

## 實跑結果

Python 3.12.3、pytest 9.2.0、PostgreSQL 16.2（本機 `pgserver` 內附），在工作樹根目錄執行。資料庫為暫存目錄與私有 Unix socket。找不到執行檔時目標案例失敗，不會略過。

```bash
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance/test_ux5_usage_review_http.py
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/compliance
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v4_compliance.py qa/test_module_integration.py \
  qa/test_event_ordering.py qa/test_platform_runtime.py qa/test_synthetic_identities.py
```

| 版本 | 範圍 | 通過 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: |
| `1f6ed4b4` | 本卡案例 | 0 | 25 | 0 |
| `dddcf06e` | 本卡案例 | 25 | 0 | 0 |
| `dddcf06e` | compliance 全部 | 98 | 0 | 7 |
| `dddcf06e` | 相關 qa | 63 | 0 | 0 |

略過的 7 項是既有的 hosted 多連線案例，**本機未驗**，由候選同版 CI 補足。未做瀏覽器驗證，因為畫面不在本卡範圍。

## 接回原卡仍缺

- 登錄 `compliance.usage_review_changed`，再以正式組裝重跑 PostgreSQL 案例。
- 注入真實來源前，改為先讀取來源再開交易。
- OpenAPI、收據查原、`allowed_actions` 與 S18.2 畫面接線，見契約第 6 節。
- 申報類型、保存期限、核決層級及止用角色的核定，以及外部驗收。
