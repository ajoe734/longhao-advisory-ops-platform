# UX5-ATTRIBUTION-DEV-12 M11 正式入口接線與單筆租約隔離

接回 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md)。沿用 DEV-11 的 [PostgresRepository 與資料契約](../../../database/proposals/ux-v5/attribution/ownership-pool-persistence-contract.md)，沒有另建儲存。母卡的 FOUNDATION、OPPORTUNITY 相依與畫面驗收全部保留。

- 基準：`6449b1bdf12dbb65e4f277305ccca7283ddf0188`，已含 `356485ad`。開工時 dev 沒有任何 M11 接線，本卡完成全部差異。
- 候選 SHA、PR 與同版 CI 結果以 handoff 及 PR 為準。

## 行為

**入口**（[plugin.py](../../../apps/api/src/modules/ownership_pool/plugin.py)）

| 模式 | 條件 | 結果 |
| --- | --- | --- |
| 合成 | `synthetic_providers is True`、環境為 test 或 development、沒有 `m11_host` | 記憶體與 Fake 元件，加入 SyntheticWorld |
| 正式 | `synthetic_providers is False`、`runtime.m11_host` 為 `M11Host` | 只用 PostgreSQL |
| 其他 | 任何其他組合 | `RuntimeError`，不掛路由，不退回記憶體 |

- `M11Host(repositories, evidence, restriction)`：DEV-11 的 repository 一個實例只服務一個租戶，所以每個租戶給一個。入口依已驗證身分的租戶選用，未配置的租戶回 403。
- 註冊前會檢查 repository 型別、租戶不重複、加密與兩個來源皆非假件、驗證器可信，並實際讀一次資料庫。
- 停用的身分現在一律回 403，兩種模式相同，與 M01、M03 一致。原本 M11 未檢查。
- 以 `synthetic_providers=False` 啟動但沒有 host 的 test 或 development 環境，原本會得到記憶體版 M11，現在模組列為 `broken`。

**租約**（[tasks.py](../../../workers/tasks/ownership_pool/tasks.py)）

- 完成或失敗回寫時若得到 `worker_lease_lost`，該筆不寫入任何欄位，同批其餘事件繼續。
- 該筆只計入新欄位 `WorkerResult.lease_lost`（預設 0），不計入 `processed`、`retried`、`dead_lettered`。四項相加等於本批租用筆數。
- 事件可能已由舊 worker 送出，新持有者會以同一 `event_id` 再送，接收端須照既有規則去重。
- 其他錯誤照舊拋出，包括其他代碼的 `ConflictError`，以及發布端自己拋出的錯誤。

## 舊版重現

在基準的 `git archive` 副本執行，不動工作樹。

| 案例 | 舊版 | 修正版 |
| --- | --- | --- |
| 重啟後讀回收據 | 一次性 probe：`register` 建立的是 `InMemoryRepository`。同一服務重送為重播，再次 `register` 後重送得 `resource_not_found` | 通過 |
| 首筆租約遺失 | 8 種組合全數因 `ConflictError: outbox lease was lost` 中斷整批 | 通過 |
| 本案測試檔整份 | 18 失敗、8 通過。為了能匯入，副本補了一個舊 `register` 不使用的 `M11Host` 類別 | 26 通過 |

## 驗收對照

案例都在 [test_ux5_postgres_composition.py](test_ux5_postgres_composition.py)。26 案中 22 案使用 PostgreSQL，其餘 4 案為模式判斷。

| 驗收項 | 案例 | 未驗或限制 |
| --- | --- | --- |
| DEV-11 repository 經 `plugin.register` 進入 | `test_a_restarted_host…`，經正式 HTTP 路由 | 證據、限制、加密與驗證器是測試替身 |
| 合成模式須明示 | `test_only_explicit_synthetic_mode…`、`test_unclear_provider_mode…` | 無 |
| 缺 host、Fake 元件、資料庫不可用時失敗且不退回 | `test_a_host_with_any_fake…` 三種環境、`test_an_unavailable_database…`、`test_discovery_reports…` | 無 |
| 重啟讀回原收據，同鍵不新增資料 | `test_a_restarted_host…`：重播回應、ETag 與原證查詢一致，M11 寫入的 14 張表逐列不變 | 同一程序內重建服務與連線，未另起作業系統程序。原證查詢路由尚未發布，測試另行掛載 |
| 並行認領只成立一筆 | `test_two_hosts_claiming…`：兩筆交易確實重疊，結果為 201 與 412 | 未做壓力測試 |
| 跨租戶遭拒 | `test_each_verified_tenant…` | 無 |
| 首筆租約遺失的隔離 | `test_a_lost_first_lease…`：完成與失敗回寫，各含被接手與已由他人發布。該列所有欄位不變 | 接手由第二個連線直接改寫租約模擬，原因見下節 |
| 其他錯誤仍拋出 | `test_other_errors…`、`test_another_conflict_code…`、`test_an_error_raised_by_the_publisher…` | 無 |
| 託管 CI 實跑 PostgreSQL | `Module test suites` 會執行本目錄，日誌逐案列出 `M11 composition PG` | 待同版 CI |
| 既有測試通過、獨立審查 | 見下表 | 審查待 Antigravity2 |

## 命令與結果

Python 3.12.3、PostgreSQL 16.2（`pgserver`），`PYTHONPATH=.:apps/api/src`。

| 命令 | 結果 |
| --- | --- |
| `python -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/` | 206 通過（既有 180，本案 26），0 略過，exit 0 |
| 本案測試檔，`LONGHAO_TEST_DATABASE_URL` 指向另一個拋棄式伺服器 | 26 通過，0 略過，exit 0。結束後沒有留下資料庫或登入角色 |
| `python -m pytest -q -p no:cacheprovider qa` | 285 通過，0 略過，exit 0 |
| `validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py`、`longhao_platform.main --check` | 各 exit 0 |

未執行變異檢查。

設定 `LONGHAO_TEST_DATABASE_URL` 時，測試只在該伺服器建立並刪除自己的資料庫與登入角色，不寫入網址所指的資料庫。migration 建立的 `longhao_*` 群組角色屬於整個伺服器，會留下。CI 的模組測試步驟沒有此變數，改用 runner 的 PostgreSQL 執行檔自建叢集。兩者皆無時測試失敗，不略過。

## 發現但未修改

**租約過期的事件不會被重新領取。** `OutboxPublisher._lease` 只挑 `pending` 與 `retry`，`TaskRunner.lease` 也一樣。worker 在租用後當掉，或回寫時遇到資料庫錯誤而中斷，該批事件會停在 `leased`，`redrive` 也只接受 `dead_letter`。已用 probe 確認：租約過期一小時後再執行，處理 0 筆。M06、M09 的同類程式會納入 `leased`。本卡限定只處理單筆隔離，建議另開卡修正，正式啟用發布前應完成。

## 接回 UX5-ATTRIBUTION

合併後由 Supervisor 把合併 SHA 與 CI 案例數寫回母卡。[資料契約 §4](../../../database/proposals/ux-v5/attribution/ownership-pool-persistence-contract.md) 的第 1、2 項由本卡完成，仍待處理：

1. 正式的證據、限制、加密與身分驗證來源，並由部署端建立 `M11Host`。
2. 逐租戶執行事件消費、outbox 發布與排程評估。
3. 租約過期事件的重新領取（見上節）。
4. migration 編號、系統帳號與保留期限，以及契約 §4、模組 README 的現況文字更新，均不在本卡檔案範圍。
