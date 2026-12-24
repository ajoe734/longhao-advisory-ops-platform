# UX5-RESEARCH-DEV-15 M06 正式宿主裝配

原卡是 [UX5-RESEARCH](../../../project/ux-v5-workpackets/UX5-RESEARCH.md)，接回 UC-06-A 至 UC-06-D。原卡的交付、對 FOUNDATION 與 DECISION 的相依、簽署流程、畫面證據及整體驗收不變。

本卡補上 [DEV-14](ux5-review-persistence.md) 回報的正式組裝缺口。開工時 `origin/dev`（`d1566094`，含 `ce2f4448`）的 `plugin.py` 仍固定使用記憶體儲存與替身，沒有既有裝配可沿用。

## 改動

| 檔案 | 內容 |
| --- | --- |
| [composition.py](../../../apps/api/src/modules/agora_review/composition.py)（新增） | `AgoraReviewHost` 接收儲存、Servant、差異比對、webhook 密鑰來源與租戶。驗證全部通過後才建立既有的 `AgoraReviewService` 與 HTTP 路由。 |
| [plugin.py](../../../apps/api/src/modules/agora_review/plugin.py) | `register()` 先分模式。只有 development／test 且明示 `synthetic_providers=True` 才建立記憶體儲存與替身，其餘一律走正式裝配。 |

儲存、migration、`service.py`、`http.py`、`app.py`、畫面與契約產生檔都沒有修改。

### 啟動端的用法

```python
runtime = PlatformRuntime.bootstrap(config, authenticator=authenticator, discover_modules=False)
runtime.agora_review_host = AgoraReviewHost(repository, servant, diff_port, webhook_secrets, tenant_id)
runtime.discover_modules()
```

- 儲存必須正好是 `PostgresAgoraReviewRepository`，且綁定的租戶與宿主相同。
- 三個介接與身分驗證器都要明示 `is_fake = False`，且方法是同步的。`is_fake` 是啟動端的聲明，程式無法據此證明對方是真實供應商。
- 任一項不符即拋出錯誤，不掛載路由，模組探索把 M06 列為 `broken`。合成模式若同時帶有宿主，也會拒絕。
- 正式路由只接受宿主租戶內已啟用的人員或服務身分。其餘在查詢資料前就回 403。

**行為改變**：development／test 關閉合成供應者、又沒有宿主時，M06 原本會以記憶體儲存啟用，現在拒絕掛載。

## 驗收對照

案例都在 [test_ux5_agora_review_host.py](test_ux5_agora_review_host.py)，共 35 案。

| 驗收項 | 案例 | 確認內容 |
| --- | --- | --- |
| 正式註冊入口裝配 PostgreSQL，不建立 `InMemoryRepository` | `test_configured_registration_uses_only_the_supplied_dependencies`、`test_module_discovery_serves_nothing_until_a_host_is_supplied` | 三種環境都使用注入的物件。測試期間建立記憶體儲存或任一替身即失敗。7 條路由各一份，重複註冊遭拒。 |
| 缺件、型別、租戶不符或假介接時拒絕掛載 | `test_untrusted_or_missing_dependency_mounts_nothing`（15 種）、`test_missing_host_or_verified_identity_mounts_nothing` | 三種環境都拋出錯誤且路由為空。探索案例另以 HTTP 確認 7 條路由都是 404。 |
| HTTP 建案、退修後重建讀回 | `test_case_and_revision_created_over_http_survive_a_rebuilt_host` | 兩個不同的作業系統程序。案件第 5 版、退修第 2 版，HTTP 回應與整份儲存狀態都相同，含退修說明、結果、差異與兩筆 outbox。 |
| 其他租戶與無權角色無法讀寫，不洩漏是否存在 | `test_other_tenants_and_roles_learn_nothing`、`test_another_tenants_host_cannot_see_the_case`、`test_staff_without_the_operation_role_or_assignment_cannot_write` | 7 種身分對全部 7 個操作都得到 403。資源存在與不存在時的回應相同，資料與稽核列數不變。 |
| 同鍵重建後重送回原結果，異內容遭拒 | 同第三列 | 4 個命令的狀態、內容與 ETag 都與原回應相同，並標示為重送。異內容都是 409 `idempotency_conflict`，狀態不變。 |
| 合成模式與事件消費不變 | `test_synthetic_mode_is_explicit_and_still_consumes_events`、既有 120 案 | 仍綁定同樣的儲存、消費者與替身，事件仍能建立案件並由 HTTP 查得。 |
| PostgreSQL 實跑、零略過 | 見「執行結果」 | 候選 SHA、同版 CI 與獨審結論以 PR 與 handoff 紀錄為準，本文件撰寫時尚未產生。 |

另有 `test_callback_accepts_only_the_hosts_webhook_key`：合成模式的公開測試密鑰在正式宿主無效。

### 「經 HTTP 建立案件」的實際路徑

M06 沒有建案 API，案件由 M05 的 `research.candidate_validated` 事件產生。測試因此從 M05 開始：

1. 以簽章請求呼叫 M05 的候選收件 API，再由服務身分呼叫驗證 API，兩者都寫入 M05 的 PostgreSQL 儲存。
2. M05 正式的 `OutboxPublisher` 送出事件，由 `M06EventConsumer` 寫入宿主的儲存。
3. 派案、開啟對話、請求退修與接收結果都走 M06 的 HTTP 路由。

M05 路由由測試直接掛載，沒有經過 M05 的 plugin，因為那需要另一張卡的 `DecisionHost`。事件由測試程序內的本地 bus 轉送。

## 執行結果

環境為 pgserver 提供的暫存 PostgreSQL 16 叢集，不讀取環境 DSN。缺少 PostgreSQL 時案例會失敗，不會略過。

```bash
python3 -m pytest -q -ra tests/modules/agora_review
python3 -m pytest -q -ra qa
python3 -m pytest -q mocks/test_server.py
python3 scripts/validate_docs.py && python3 scripts/validate_contracts.py
PYTHONPATH=apps/api/src python3 -m longhao_platform.main --check
```

以下在 `9364e940` 執行，之後只新增本文件。

| 範圍 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: |
| `tests/modules/agora_review`（既有 120、本卡 35） | 155 | 0 | 0 |
| `qa` | 303 | 0 | 0 |
| `mocks/test_server.py` | 8 | 0 | 0 |

文件與契約檢查通過，合成模式 14 個模組全部載入。其他模組的測試目錄由 CI 執行，本機沒有逐一重跑。

### 舊版重現

只把 `plugin.py` 換回 `d1566094` 的版本，保留 `composition.py` 與測試，35 案全部不通過（25 失敗、10 個前置步驟錯誤）：

- production：`fake M06 adapters are forbidden in production`，M06 無法啟用，重建讀回案例因此失敗。
- test、development：忽略宿主，直接建立 `InMemoryRepository`。

### 測試有效性

在暫存副本逐一拿掉或放寬一項檢查，再執行本卡 35 案。未改動的對照組全部通過，16 種改動都有案例失敗：

- 請求身分：租戶、啟用狀態、身分類型。
- 儲存與租戶：儲存型別、接受子類別、租戶相符。
- 介接：Servant、差異比對、密鑰來源、身分驗證器、未聲明 `is_fake`、傳入類別、非同步方法。
- 模式：重複註冊、合成模式帶宿主、只有 production 才走正式裝配。

## 模擬範圍與接回事項

Servant、差異比對、webhook 密鑰與人員身分都是聲明 `is_fake = False` 的本地測試替身，沒有連接外部服務。本卡證明的是裝配、拒絕條件與持久化，不是供應商介接。

| 子流程 | 本卡之後的狀態 | 原卡仍須完成 |
| --- | --- | --- |
| UC-06-A 原稿檢視 | 案件可由正式宿主查詢，重建後不遺失 | 原稿直接採用入口、簽署前確認與畫面證據 |
| UC-06-B 外部編修 | 沒有改動。上傳與比較屬 `modules/research` | 該模組的正式宿主與完整瀏覽器驗收 |
| UC-06-C 退修與再次覆核 | 退修要求、結果與歷史可在重建後讀回，重送不重複成立 | 逐問題解除、不採用終態與畫面 |
| UC-06-D 重大變更或改派 | 案件過期標記與派案沿用 DEV-12 的持久化 | 資格與利益衝突判定、待調度處理 |

正式啟用前還缺：

1. **啟動端。** 產品程式沒有任何地方建立 `AgoraReviewHost`，須由部署啟動設定提供 DSN、保留期間、真實介接與身分。
2. **事件轉送。** 本庫只有合成模式會自動轉送模組事件。正式環境須另行排程 M05 的 outbox 到 `M06EventConsumer`，以及 M06 的 outbox 到 Servant，否則不會產生案件，退修也不會送出。
3. **資料庫。** SQL 提案尚未成為正式 migration。存量回填、可見範圍與容量見[持久化契約](../../../database/proposals/ux-v5/research/agora-review-persistence-contract.md)。
