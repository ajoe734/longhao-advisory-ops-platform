# UX5-OPS-DEV-2 合成備份還原與防重播

本卡接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 W05、UC-21-G、S21.2 備援視圖。提供離線 CLI 和測試，供原卡接入演練證據。範圍是 **M10 合成本機 SQLite、活動證據及本機事件匯流排**。原卡與前次命令恢復 [PR #146](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/146) 的六個檔案均保留。

## 版本與重跑

- 派工基準 `b0916bc4386994337d701b884f18cc14f3e58913`，獨立分支 `codex/ux5-ops-dev-2` 開工時無同名遠端分支、PR 或候選。快轉到 `origin/dev` 的 `8c74b3067b5c540a00cef2fcd553ef8e6147e3b6`。
- [CLI](../../../scripts/recovery_drill.py) 和 [專項測試](test_ux5_restore_drill.py) 的實測版本為 `37c82e14da65a78df174117cc6ebb213645326fd`。其後只加入本文件。完整候選 SHA、同版重跑結果見本分支 PR 本文與 Supervisor 的 UX5-OPS-DEV-2 handoff。可用下列第一個命令取得加入本文件的提交。Claude 獨審、CI checkout 與合併 SHA 由原流程分別記錄。
- 本機使用 Python 3.12.3、SQLite 3.45.1、pytest 9.2.0 和本庫 API 開發相依。在工作樹根目錄執行，不需服務。CLI 只接受列出的故障模式或 `--help`，拒絕其他參數並退出 2。每次執行自建私有暫存目錄，結束時清除，輸出 JSON。

```sh
git log -1 --format=%H -- tests/modules/recovery/ux5-restore-drill.md
python3 scripts/recovery_drill.py
for failure in missing-db corrupt-db missing-evidence corrupt-evidence incompatible-version; do
  python3 scripts/recovery_drill.py --fault "$failure"
  echo "$failure=$?"
done

export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
unset LONGHAO_SYNTHETIC_PEOPLE_DB LONGHAO_M10_STATE_PATH
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/recovery/test_ux5_restore_drill.py
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/recovery tests/modules/crm qa/test_ux_v4_recovery.py qa/test_ux_v4_crm.py
git diff --check 8c74b3067b5c540a00cef2fcd553ef8e6147e3b6 HEAD
python3 scripts/check_public_repository.py
```

## 逐項證據

首輪開發，無前輪 reviewer 退修。以下對應本卡驗收，原卡的畫面與完整 DR 仍待驗。

| 驗收與觸發情境 | 正式路徑及控制 | 實測與限制 |
| --- | --- | --- |
| UC-21-G-N01 建立業務樣本 | `longhao_platform.app.SyntheticAuthenticator` 解析合成人員。依 `modules/crm/plugin.py` 選用的 `SourceCrmService`、`SqliteRepository`、`SyntheticSourceInputs` 直接組裝，不啟動應用。主管執行 `generate_source` S07 規則 1，所屬業務依序 `record_sales_activity` v1、`change_source_case` v2。由 `CrmService._run_command` 寫入命令回執及稽核。 | `test_cli_restores_counts_evidence_totals_and_receipts` 核對實際業務與交易筆數。合成固定報價只加總兩筆已分派方案，排除一筆條件不符。沒有金流或獎金。 |
| 實際備份與隔離還原 | `_backup` 使用 SQLite backup API 納入已提交的 WAL 資料，另複製 `SyntheticWorld.register_asset` 產生的活動原件。移除來源目錄，在全新目錄複製兩個檔案、核對本輪保留的 SHA-256、跑 `PRAGMA integrity_check`，再建立新 repository 讀回。 | `test_only_fresh_repository_opens_a_verified_copy` 觀察兩次實際建立，第二次開啟前已有 SQLite 檔且來源目錄已不存在。測試攔截 DNS 和連線，另一 CLI 子程序確認三個現役儲存環境變數指向的合成哨兵檔未改。 |
| 筆數、雜湊與控制總額 | `_measure` 對 `StoreState` 所有非空集合保留索引鍵及完整欄位，逐組計數與雜湊。比對活動的客戶、證據 ID、待辦的證據引用、原件內容及 outbox 與 inbox 的 payload 雜湊。報價以 Decimal 加總。 | `test_restored_evidence_and_original_owner_are_required` 驗證原件回掛、正確 owner 讀回 v3 proposal，錯客戶證據被擋。非 owner、跨租戶、撤權讀取分別拒絕。 |
| UC-21-G-E01 備份不完整或不相容 | `_restore` 僅接受本輪固定檔名、整數格式版本及原始清單。M10 以 pickle 保存型別狀態，在開啟 repository 前先驗證還原副本，避免缺檔時初始化空庫。 | `test_rejects_bad_backup_before_repository_can_initialize_it` 五種故障都只建立來源 repository。另驗證同時重算清單也被拒、錯誤版本型別被拒、路徑不接受且不回顯。此版本指演練封裝，不含跨版資料遷移。 |
| UC-21-G-E02 已完成事件重播 | `workers/tasks/crm/tasks.py` 的 `OutboxPublisher.run_once` 實際發布到 `LocalEventBus`。在匯流排去重前計數，初次發布後封鎖後續發布。由 `M10EventConsumer.consume` 套用事件。還原後比對 fake 原回執、原鍵重播產生批次及推薦、從還原 outbox 重投 inbox、重跑 publisher。 | 兩筆命令均回原本文、狀態與 ETag，且 replay 標記成立。4 筆 inbox 均 duplicate，publisher 處理、重試及死信各 0。`test_same_event_with_changed_payload_fails_and_no_republish_is_allowed` 驗同 ID 改內容並重算雜湊後拒絕。另刻意嘗試第 5 次發布，計數器捕捉並封鎖，匯流排仍只有 4 筆。 |
| 權限與版本隔離 | `_isolation` 對還原商機重送推薦。正式命令依 tenant、actor、operation、key 及 request fingerprint 核對回執。 | 別的業務 403、跨租戶 404、原人撤權 403、同鍵改內容 409、換鍵舊版 412。五次拒絕只追加五筆拒絕稽核，原稽核、業務、回執及事件不變。 |
| 同版驗證與交接 | 見下列執行紀錄與候選 PR。 | owner 本地測試與獨審、必要 CI、merge 分開認定。無外部驗收結果。 |

## 本地實測紀錄

`37c82e14da65a78df174117cc6ebb213645326fd` 正常 CLI 退出 0。2026-12-15 09:51:22.373118 UTC 啟動，復原點 09:51:22.512199 UTC。備份 7.434 ms，複製還原至新實例完成核對 12.816 ms，全程 261.942 ms。樣本靜止後備份，無並行寫入，未量測營運資料損失窗口。三階段的 13 組筆數和雜湊及原件雜湊逐項相同。

| 控制項 | 備份前 | 還原後 | 重播後 |
| --- | ---: | ---: | ---: |
| 來源規則／批次／決策／來源事件索引 | 1／1／3／3 | 1／1／3／3 | 1／1／3／3 |
| 商機／分派／活動／待辦／待辦去重索引 | 2／2／1／1／1 | 2／2／1／1／1 | 2／2／1／1／1 |
| 命令回執／稽核／outbox／inbox | 3／7／4／4 | 3／7／4／4 | 3／7／4／4 |
| 已分派合成報價 TWD | 48000.00 | 48000.00 | 48000.00 |
| 發布事件／fake publish 累計呼叫 | 4／4 | 4／4 | 4／4 |

該輪資料庫備份 SHA-256 為 `c5e029758b9b61749ef1d76748b9bd1b6461eb9066216ef0939e90f0a7b952e4`，活動原件內容為 `805d48e2959075b9f324493b699c76121dc36b84054a4b0d3288c4a8f5408db7`，命令回執集合為 `b1e91e71c218b7972af113ea6839967970a1f25d29f17bffd07f8b93f6676657`。每輪新建 UUID 和時間戳，僅比較同一輪的 `before`、`restored`、`after_replay`。

| 同版 CLI 故障模式 | 明確失敗原因 | 退出碼 | 全程 ms |
| --- | --- | ---: | ---: |
| missing-db | missing:crm.sqlite3 | 1 | 225.192 |
| corrupt-db | corrupt:crm.sqlite3 | 1 | 168.274 |
| missing-evidence | missing:activity.json | 1 | 140.541 |
| corrupt-evidence | corrupt:activity.json | 1 | 151.150 |
| incompatible-version | incompatible_version | 1 | 151.344 |

| 版本與命令 | 實跑結果 |
| --- | --- |
| `29687db5864e3c2039fee8efb68bf9f95a7a9bf5` 加專項初稿 | 12 pass、1 fail，退出 1。測試誤把輸入欄位 `activity_evidence_asset_id` 當回應，依 `api/openapi.yaml` 及 `SalesActivity.to_api` 改讀 `evidence_asset_id`。測試錯誤，未改產品。 |
| `85edee5a7008b01222dc4b66cb70e60d4d27ee63` | 修正後 `-k restored_evidence` 1 pass，專項 13 pass。該輪合跑收集 109 例，全過，226.04 s，均退出 0，不含後加的四例。 |
| `f35d6cfe82924fc92f038c9406b9d94a58caa74a` → `37c82e14da65a78df174117cc6ebb213645326fd` | 專項加 `-k manifest_version`。Python 判斷 true、1.0 與 1 相等，舊版放行這兩例，2 fail、2 pass，退出 1。限 JSON 整數後 4 pass，退出 0。新版專項 17 pass、0 fail、0 skip，2.76 s，退出 0。 |
| 完整候選 | 以 PR 與 handoff 的完整 SHA 核對同版 CLI、專項、合跑、空白與公開庫檢查。合跑包含專項，不重複計數。 |

## 原卡接續範圍

- 本卡未改 HTTP、事件、資料表、migration、共用 UI、`operations.tsx` 或執行設定。測試使用服務與 worker 函式。沒有啟動服務、Compose 或瀏覽器。S21.2 實機畫面、權限核准和事故接回仍交 UX5-OPS。
- M10 SQLite 是本庫的開發用持久化 adapter。活動原件為本輪匯出的合成 `AssetRecord`，未演練正式物件儲存。M05 Decision 和 People 另有本機 SQLite，未納入此批次。共用命令 store、M02 權益、M04 AML、M07 簽章、M08 發布、M09 交付、M12 獎金及 M14 金流等目前組合使用記憶體實作，無此演練可還原的正式持久化樣本。
- 此次核對已完成的 M10 事件。外部服務未連線，沒有實際對客交付或扣退款。正式 PostgreSQL/PITR、RLS、跨模組 DR、未決外部結果、金流與交付控制總額、RPO/RTO 核定及實機驗收均由原卡保留。參照 [DR 手冊 §7](../../../docs/15-deployment-runbooks.md) 與 [OPS-01](../../../docs/18-decision-register.md)。
