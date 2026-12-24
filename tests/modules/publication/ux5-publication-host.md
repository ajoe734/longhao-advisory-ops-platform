# UX5-DELIVERY-DEV-14 驗證與接回紀錄

M08 的正式宿主已由 DEV-10 完成並合併，最新 `plugin.py` 不再固定使用 `InMemoryRepository`。依本卡「若已有正式裝配就只補缺少的驗證」，**本卡不改產品碼**，只新增 9 項從模組探索與 HTTP 進入的案例。成果接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md)，母卡狀態、FOUNDATION 與 RESEARCH 相依、外部發布及驗收均不變。

## 版本

| 項目 | 內容 |
| --- | --- |
| 基準 | `origin/dev@0e4a77bb`，已含指定的 `5504fa138f1dafdde86097f4aa70ee1c4818513d`。 |
| 既有宿主 | UX5-DELIVERY-DEV-10，PR #442，合併 `c1cc483b40efba4ac8677f58e3bde3130b1325b7`。`plugin.py` 之後沒有變動。 |
| 本卡測試 | `4fec0348a9eeb8054cad75d7fced4696162907fa`：只新增 [test_ux5_publication_host.py](test_ux5_publication_host.py)。 |
| 候選 | 測試之後只新增本文件。完整 SHA 以 handoff 與 PR head 為準。 |

## 現況核對

| 本卡要求 | `plugin.py` 現況 |
| --- | --- |
| 宿主明確接收儲存、內容、證據、報告、受眾與會員綁定 | `M08Host` 的六個欄位，沒有預設值。儲存必須正好是 `PostgresPublicationRepository`。 |
| 由 `register` 依明示的供應模式選擇 | `synthetic_providers=False` 加上 `M08Host` 走正式組裝。`True`、development 或 test、且沒有宿主時走合成組裝。其他組合一律拒絕。 |
| 移除非合成模式落到假轉接的舊路徑 | 已移除，重現見下節。 |
| 背景發布使用同一個 service | `runtime.m08_publication` 就是路由使用的服務物件。 |

## 反例重現

舊版是 DEV-10 之前（`356485ad`）的 `plugin.py`，其餘檔案與本卡測試提交相同。探測在 test 環境設定 `synthetic_providers=False`、不提供宿主，啟動兩次並以同一個冪等鍵建立系列。

| 版本 | 模組狀態 | 第一次 | 重建後以同鍵重送 |
| --- | --- | --- | --- |
| 舊版 | `loaded` | 201，新系列 | 201，**另一個新系列**，`Idempotency-Replayed: false` |
| 現版 | `broken`，`MODULE_REGISTRATION_FAILED` | 404，沒有路由 | 404，沒有路由 |

舊版掛載了記憶體儲存，重建後資料與冪等收據都消失。現版在相同設定下不提供服務。將探測存成 `probe.py`，在各版本的副本根目錄以 `PYTHONPATH=.:apps/api/src python3 probe.py` 執行：

```python
import sys; sys.path[:0] = ["tests/modules/publication"]
from fastapi.testclient import TestClient
from conftest import INSTRUMENT_REF, RESEARCH_ORIGIN_REF
from longhao_platform.http import create_app
from test_ux5_postgres_composition import _bare_runtime

for _ in range(2):
    runtime = _bare_runtime(environment="test")
    runtime.discover_modules()
    print([row for row in runtime.module_statuses if row.module_id == "M08"])
    response = TestClient(create_app(runtime)).post(
        "/api/v1/recommendation-series", headers={"Authorization": "analyst", "Idempotency-Key": "series:probe"},
        json={"instrument_ref": INSTRUMENT_REF, "strategy_scope_ref": "probe", "research_origin_ref": RESEARCH_ORIGIN_REF},
    )
    print(response.status_code, response.json().get("id"), response.headers.get("Idempotency-Replayed"))
```

## 驗收對照

「DEV-10」指 [test_ux5_postgres_composition.py](test_ux5_postgres_composition.py)，其他案例都在本卡測試檔。

| 驗收項 | 本卡案例 | 既有案例與限制 |
| --- | --- | --- |
| 缺宿主、記憶體儲存或假轉接時啟動失敗且不掛載路由 | `test_discovery_serves_m08_only_with_a_complete_host`（三種環境）、`test_a_configured_host_is_never_replaced_by_the_synthetic_world` | DEV-10 直接呼叫 `register`，已涵蓋每個介面的四種無效值。本卡補上模組探索、就緒狀態與 HTTP 結果。失敗的表現是 M08 標為 `broken`、就緒檢查 503、路由 404，**程序本身不會結束**，這是 `app.py` 的既有行為。 |
| 建立發布並撤回後，重建服務仍可讀回發布、撤回與稽核 | `test_every_step_survives_a_restart_and_resending_all_of_them_adds_nothing` | 建立、背景發布、撤回、重送、讀回各在獨立的作業系統程序。撤回後，內容、受眾快照與收件人與發布當時相同。M08 角色依設計不能讀回稽核表，稽核由測試的資料庫管理者核對。 |
| 重建後以原冪等鍵重送只回原結果 | 同上 | 建立系列、建立版本、撤回三個命令都回原狀態碼、內容與 ETag，標示為重送。發布、outbox、內容資產與稽核筆數不變。原簽章事件為 duplicate，worker 無工作。同鍵異內容回 409。 |
| 跨租戶與未綁定會員遭拒，且不洩漏資料是否存在 | `test_another_tenant_cannot_tell_an_existing_record_from_a_missing_one`、`test_a_member_without_a_binding_learns_nothing_and_reaches_no_storage` | 四個帶 ID 的路由各以真實 ID 與不存在的 ID 請求，除關聯編號外，狀態、內容與標頭完全相同。未比較回應時間。 |
| 背景發布使用同一個 service | `test_background_publishing_uses_the_service_behind_the_routes` | 無 |
| 合成模式行為不變，兩套測試通過，PostgreSQL 案例零略過 | 見「執行結果」 | 產品碼沒有變動。 |
| 候選 SHA 與可重現命令 | 見「執行結果」 | 同版 CI 與 Claude 獨審在 handoff 後由候選流程記錄。 |

假轉接的判斷依據是介面自行宣告的 `is_fake`。錯誤宣告為 `False` 的替身無法由程式辨識，接線時須由審查把關。

## 宿主如何觸發背景發布

註冊不會啟動任何 worker，由部署端的排程決定何時執行。HTTP 與背景工作可在同一程序，也可分成不同程序，後者須以相同方式組裝宿主。

```python
runtime = PlatformRuntime.bootstrap(config, authenticator=verified, discover_modules=False)
runtime.m08_host = M08Host(repository, content_assets, evidence, report_bundles, audiences, bindings)
runtime.discover_modules()          # 必須在設定 m08_host 之後
service = runtime.m08_publication   # 註冊失敗時沒有這個屬性，不得改用自建的 service

M08EventConsumer(service).consume(envelope)                       # 收到 M07、M02 或 M09 事件時
PublicationWorker(service).run_once(worker_id)                    # 定期執行：已簽版本 → 發布
OutboxPublisher(service.repository, publisher).run_once(worker_id)  # 定期執行：outbox → 正式 broker
```

- 每個宿主只服務儲存所綁定的租戶，多租戶須各自組裝並各自排程。
- 每個執行中的 worker 使用不同的 `worker_id`，租約為 30 秒。

## 執行結果

環境為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9 與 pgserver 0.1.4，在 `4fec0348` 執行，退出碼皆為 0。資料庫沿用既有隔離環境：暫存目錄內的叢集，用畢刪除，不讀取環境 DSN。

```bash
python3 -m pip install -r requirements-dev.txt -r requirements-db-local.txt -e apps/api
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider -rsfE <範圍>
```

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `tests/modules/publication` 全部 | 107 | 0 | 0 |
| 其中本卡新增 | 9 | 0 | 0 |
| `tests/modules/legendflow_delivery` | 326 | 0 | 0 |
| `qa` 全部，含模組探索與平台啟動 | 303 | 0 | 0 |

`validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` 與 `python3 -m longhao_platform.main --check` 均退出 0。

## 測試有效性

新案例在現版直接通過，因此在暫存副本逐一植入缺陷，重跑本卡 9 項與 DEV-10 的 24 項。未植入缺陷的副本全數通過，副本已刪除。

| 植入的缺陷 | 本卡失敗 | DEV-10 失敗 |
| --- | ---: | ---: |
| 換回 DEV-10 之前的 `plugin.py` | 9 | 14 |
| 略過宿主檢查 | 3 | 1 |
| 有宿主時仍使用合成世界 | 2 | 1 |
| 移除租戶檢查 | 2 | 1 |
| 移除會員綁定檢查 | 1 | 1 |
| 路由與背景工作使用不同的 service 物件 | 1 | 1 |
| 忽略冪等收據 | 1 | 1 |
| 404 訊息帶出查詢的 ID | 1 | 0 |
| 非合成模式改走合成組裝 | 0 | 4 |

- 舊版的失敗多半只因為沒有 `M08Host`，行為上的證據以「反例重現」為準。
- 最後一列在現行平台不會真的掛載：非合成設定沒有合成世界，註冊仍會失敗。本卡案例看到的對外結果因此相同，DEV-10 則以錯誤訊息辨識出差異。

## 接回位置

| 母卡單元 | 本卡提供 | 仍待母卡 |
| --- | --- | --- |
| W01 共用研究閱讀資格 | 發布與受眾快照在正式宿主可持久讀回，未綁定會員遭拒 | 會員端的閱讀資格與正式會員身分 |
| W03 交付前檢查與未知結果 | 重送不會重複發布或重複產生事件 | 報告連結可讀性、通路查詢與重試 |
| W04 更正與撤回 | 撤回跨重建保留原發布與稽核 | 正式通路的通知與回執。更正的重啟讀回由 DEV-9 驗證，本卡未另做 HTTP 案例。 |

## 模擬範圍

身分驗證、會員綁定與撤回證據是測試內的固定宣告。內容、報告包與受眾介面讀寫同一個暫存資料庫，上游資料取自倉庫的合成種子。測試固定服務時鐘，因為合成報告只在特定時間有效。沒有連接真實會員、簽章服務、通路或 broker。

## 剩餘工作

- **目前沒有任何正式啟動程式會建立 `M08Host`。** `longhao_platform.main` 直接執行 `bootstrap`，不設定宿主，所以非合成模式下 M08 會標為 `broken`。正式 adapter 與部署接線須另開卡處理，不在本卡範圍。
- `publication_evidence_rejected` 仍會中止整批發布工作，正式啟用 worker 前必須處理，見 [DEV-10 紀錄](ux5-postgres-composition.md)的剩餘工作。
- 存量回填、保留期間與容量量測依[持久化契約](../../../database/proposals/ux-v5/delivery/publication-persistence-contract.md)處理。
