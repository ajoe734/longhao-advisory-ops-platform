# UX5-DELIVERY-DEV-12 驗證與接回紀錄

M09 的正式宿主組裝已由 DEV-8 交付，本卡沿用，只補三個漏洞與從 `plugin.register` 進入的驗收案例。成果接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 W02、W03。畫面、更正撤回整合與母卡驗收都不變。

## 與任務說明不同之處

卡片要求先重現「非合成模式仍建立替身與記憶體儲存」。**這個問題在基準上不存在。** DEV-8（`d35864a0`，#414）已讓 `plugin.register` 在非合成模式改走 [composition.py](../../../apps/api/src/modules/legendflow_delivery/composition.py) 的 `register_configured`，並使用 DEV-11 的 `PostgresRepository`。`test_configured_mode_without_a_host_never_builds_doubles` 在修正前即通過。

因此沒有在 `plugin.py` 另建一份宿主設定。宿主沿用兩個既有物件：

| 物件 | 內容 |
| --- | --- |
| `runtime.m09_host`（`M09Host`） | 儲存、發布、收件人、權益、報告讀取、通道證明、通道送出、整合金鑰、HMAC 金鑰，以及選用的事件轉送端 |
| `runtime.m09_context_resolver`（`M09ContextResolver`） | 平台驗證器與會員綁定 |

## 修正內容

逐項核對驗收後，基準會接受下列宿主並掛上路由。[plugin.py](../../../apps/api/src/modules/legendflow_delivery/plugin.py) 新增 `_refuse_synthetic_parts`，在掛載前拒絕：

| 缺口 | 基準的行為 | 修正後 |
| --- | --- | --- |
| 合成 HMAC 金鑰 | 只檢查長度，接受原始碼內公開的 `_SYNTHETIC_HMAC_KEY` | 拒絕，尾端補零的同值金鑰也拒絕 |
| 合成驗證器 | 只看 `is_fake`。子類別改標為可信，或在外層包一個可信驗證器，都會通過 | 平台目前的與原始的驗證器只要是 `SyntheticAuthenticator` 即拒絕，與 M03、M11 一致 |
| 替身事件轉送端 | 註冊成功，到建立 outbox 轉送工作時才失敗 | 註冊時拒絕。未提供轉送端仍可註冊 |

檔頭說明已更新為兩條路徑與不互相退回的規則。合成路徑、`service.py`、儲存層與 `composition.py` 均未修改。

## 版本

| 項目 | 內容 |
| --- | --- |
| 基準 | `15bf3d69`，已含 DEV-11 的 `71740ed6` |
| 反例 | `588c89a5`，只有測試 |
| 實作 | `5c76d3cb`，修改 `plugin.py`。之後只新增本文件，完整候選 SHA 以 handoff 為準 |

## 驗收對照

案例均在 [test_ux5_host_composition.py](test_ux5_host_composition.py)，共 68 項，其中 62 項使用 PostgreSQL。「前」是未修改的 `plugin.py`。

| 驗收項 | 案例 | 前 → 後 |
| --- | --- | --- |
| 只接受受信宿主並使用 PostgreSQL | `configured_mode_mounts_the_hosts_postgres_service`（三種環境）：由另一個宿主寫入，註冊後的路由讀得到 | 通過 → 通過 |
| 缺件時註冊失敗，不掛路由、不退回記憶體 | `configured_mode_without_a_host`（3）、`every_missing_part`（3）、`port_missing_one_operation`（13）、`missing_or_unreachable_database`（3） | 21 過、1 敗（轉送端缺操作）→ 22 過 |
| 拒絕替身、合成驗證器、合成 HMAC 金鑰 | `double_in_the_host`（27）、`synthetic_report_authority`、`synthetic_hmac_key`（6）、`synthetic_authenticator`（6）、`discovery_reports_a_refused_host_as_broken` | 25 過、16 敗 → 41 過 |
| 新連線與新 runtime 讀回相同結果，重送沒有新效果 | `rebuilt_runtime_reads_back_and_replays`：重建後交付清單與會員清單相同。重送回執、通道綁定與發布事件後，8 張表逐列不變，外送仍為 1 次，事件沒有再次轉送 | 通過 → 通過 |
| 跨租戶與未綁定會員遭拒 | `other_tenants_and_unbound_members`：清單為空、對帳 404、領不到工作、他租戶事件遭拒、會員讀寫 403，資料不變 | 通過 → 通過 |
| 合成模式與既有回歸不變 | 既有 M09 測試 258 項，含 `test_platform_integration.py` 的正式環境缺設定仍回報 `broken` | 通過 → 通過 |

合計：修正前 **17 敗、51 過**，修正後 **68 過**。修正前的結果是在 `aadb679f` 的 `plugin.py` 上執行，該版到 `15bf3d69` 之間 M09 與平台程式沒有差異，測試檔與 `588c89a5` 相同。

## 執行結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 0.1.4 的 PostgreSQL 16.2。資料庫是暫存目錄內的叢集，用畢刪除，缺少 PostgreSQL 工具時測試會失敗而不是略過。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
python3 -m pytest -q -p no:cacheprovider --tb=short -rfEs <範圍>
```

| 範圍（均為 `5c76d3cb`） | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `tests/modules/legendflow_delivery` 全部，含本卡 68 項 | 326 | 0 | 0 |
| `qa` 與 `tests/e2e/ux5_uat/test_delivery.py` | 367 | 0 | 0 |

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` 與 `longhao_platform.main --check` 均退出 0，差異沒有空白錯誤。CI 會自動選入本卡測試，同候選的結果由候選流程記錄。

## 限制與剩餘工作

1. **範圍缺口：** 新檢查位於 `plugin.register`。直接呼叫 `composition.register_configured` 或 `M09Host.router` 不會經過它，目前只有測試這樣呼叫。若正式啟動端要用這兩個入口，應另開卡把檢查移入 `composition.py`。
2. 註冊只掛 HTTP 路由。事件訂閱、派送與轉送須由排程端以同一個宿主的 `consumer`、`dispatch_worker`、`outbox_publisher` 建立，並指定租戶。
3. 重啟案例在同一個程序內重建儲存、宿主、runtime 與服務。跨作業系統程序的讀回由 DEV-8、DEV-11 的案例涵蓋。
4. 發布、權益、報告、通道、金鑰、驗證器與 broker 都是本庫的測試物件，沒有連接 LegendFlow 或任何外部服務。
5. 模組 `README.md` 仍寫著非正式環境一律使用合成元件，與現況不符。該檔不在本卡範圍，建議接回時更新。
6. 正式 migration、部署端建立宿主與母卡的外部驗收依原卡處理。
