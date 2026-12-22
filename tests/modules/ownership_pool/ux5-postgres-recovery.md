# UX5-ATTRIBUTION-DEV-11 PostgreSQL 恢復與併發驗收紀錄

接回 [UX5-ATTRIBUTION](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 的持久化缺口。母卡的相依、畫面差異表與全部驗收不變。設計與限制見[契約](../../../database/proposals/ux-v5/attribution/ownership-pool-persistence-contract.md)。

- 基準：`ce66a284514d8e95d59e5084e64d71901b612ec5`。開工時主線與已抓取的遠端分支都沒有 M11 PostgreSQL 實作。本機 `gh` 未登入，無法另列開啟中的 PR。
- 候選 SHA 以 handoff 為準。

## 執行環境

[測試](test_ux5_postgres_recovery.py)自建拋棄式 PostgreSQL 叢集，套用正式 0001–0010、M11/001 與本案 SQL，再以非特權帳號執行正式 repository、服務、事件消費與工作程式。每案複製一個獨立資料庫。資料全為合成。

有 `pgserver` 時使用該套件，否則用 `/usr/lib/postgresql` 的 16 版以上執行檔，兩者皆無則**測試失敗，不略過**。CI 的 `Module test suites` 步驟會執行本目錄。

模擬範圍：證據與限制來源使用既有假件，加密使用測試替身，事件匯流排為本機替身。資料庫、角色、RLS 與觸發器都是真的。

## 命令與結果

Python 3.12.3，於工作樹根目錄以專案 `.venv/bin/python` 執行。

| 命令 | 結果 |
| --- | --- |
| `python -m pytest -q -p no:cacheprovider tests/modules/ownership_pool/ -rs` | 180 通過，0 略過，exit 0（既有 164，本案 16） |
| 同上目錄，停用 `pgserver` 改走原生執行檔分支（模擬 CI） | 180 通過，0 略過，exit 0 |
| `scripts/validate_docs.py`、`validate_contracts.py`、`validate_sql.py`、`check_public_repository.py` | 各 exit 0 |
| 一次性檢查：載入 `001_synthetic.sql` 與一筆舊式已認領名單，套兩份提案，再跑 `001_invariants.sql` | 補值為 `claimed`，不變式全部通過。缺 M11/001 時明確報錯 |

GitHub Actions 尚未執行，由 handoff 後的同版 CI 補上。

## 驗收對照

| 驗收項 | 案例 | 對照結果 | 未驗或限制 |
| --- | --- | --- | --- |
| 相同 atomic／read 語意，`is_fake` 為 False | `test_every_commit_reads_back_identically…`、`test_a_lost_connection_or_callback_error…` | callback 例外原樣拋出且不提交，`read` 的修改不寫回 | 讀取時 `audit_events` 為空，因 M11 無稽核讀取權 |
| 重建後內容一致 | 同上第一案、`test_postgres_restart_replays_the_claim…`、`test_in_memory_control_loses_everything…` | 記憶體版重啟後查無認領。PostgreSQL 版每次提交都用新 repository 讀回並全欄比對，涵蓋政策、認領、釋出、轉派、離職、中斷評估、限制、事件缺號、發布與重驅。稽核以 `longhao_audit` 逐欄還原 | 更新過的列，`updated_at` 以資料庫時間為準。同一程序內重建，未另起作業系統程序 |
| 兩連線併發認領只有一筆成功 | `test_two_connections_claiming_one_customer…` | 先到者確認後到者已在等鎖才繼續。後到者得 `StaleVersionError`，類型、代碼與版本和記憶體版相同。只增一筆歸屬與一筆事件 | 未做壓力測試 |
| 原鍵重送、異內容、其他呼叫者 | `test_original_key_replays_only…`、`test_unreadable_or_expired_original…` | 重啟後取回原收據與原本文。異內容得 `idempotency_conflict`。他人查詢與查無此鍵的回應相同 | 查原 GET 仍未正式發布 |
| 中途失敗全部回滾 | `test_a_failed_write_rolls_back…` 四種寫入點、斷線案例 | 原表內容逐列不變，只另留一筆拒絕稽核。排除故障後同鍵可正常執行 | 未模擬提交回應遺失 |
| 強制 RLS 與安全失敗 | `test_forced_rls_rejects…`、`test_missing_tenant_role_or_privilege…` | 未設租戶或設錯租戶時，讀取為零列、寫入被拒。錯誤模組、superuser、BYPASSRLS、缺權限都拒絕，訊息不含連線資訊 | 正式帳號由部署端核發 |
| CI 實跑、不得略過，既有測試通過 | 整個目錄 | 本機兩種路徑均零略過 | 待同版 CI |
| 契約文件 | [契約](../../../database/proposals/ux-v5/attribution/ownership-pool-persistence-contract.md) §1、§2、§4、§5 | 已列對應、鎖定、未接線宿主與待核定項 | 保留期限待核定 |

另有兩案確認明確拒絕：自動化草稿寫入會被拒，不會靜默遺失；資料庫獨有的限制會轉成安全的領域錯誤。

## 變異檢查

在隔離副本逐一破壞實作，未變異對照組 16 案全過，每個變異都有案例失敗：移除租戶鎖、移除版本檢查、重播遺失 ETag 版本、限制原因寫錯、自動化紀錄靜默丟棄、過期原證仍可確認、移除角色檢查、遺失重驅原因、放開 RLS 政策。

過程中發現一項實作缺陷並已修正：callback 自身的 `OSError`（例如證據服務逾時）原本會被誤報為資料庫無法使用。`cf70cc78` 上新案例失敗，`eb4a90a7` 通過。

## 接回 UX5-ATTRIBUTION

合併後把合併 SHA、CI 實跑案例與下列剩餘工作寫回母卡：

1. 正式宿主接線（契約 §4 六項）。
2. `domain.py` 與 `consumer.py` 補 inbox 的 `aggregate_version`。
3. 收據與密文的保留政策。
