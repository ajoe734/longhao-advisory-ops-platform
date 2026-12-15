# UX5-OPS-DEV-3 人員治理備份還原與撤權核對

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) W05、UC-21-G、S21.2 備援演練的權限核對。只驗證本輪合成 People SQLite、合成證據與撤權判斷。由原卡接收結果，原卡交付、候選及外部驗收維持原狀。

## 版本與重跑

- 分支 `codex/ux5-ops-dev-3` 基準 `dd11fe58e77778240cc093e7c769a619aa285a19`。已確認 [#146](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/146) `884c89bba3253272053f1151df6a1022c8eda8ac` 和 [#154](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/154) `0bd333a797af16e0d19bd1d9b5d450f64a239d4f` 均為祖先。
- [CLI](../../../scripts/recovery_drill.py) 與 [People 專項](test_ux5_people_restore_drill.py) 實測版本 `c28f074c8b65c5106ea8ff7cd36aa8698536c059`，其後僅加入本文件。下方第一行可取得本文件提交。PR 與 UX5-OPS-DEV-3 handoff 記完整候選 SHA 及同版重跑。Codex2 獨審、GitHub bus 的同版 CI 及合併證據待登錄。
- 工作樹根目錄，Python 3.12.3、SQLite 3.45.1、pytest 9.2.0。CLI 預設沿用 M10。每次執行各自產生新 UUID 與時間戳，只比較同一輪的摘要。

```sh
git log -1 --format=%H -- tests/modules/recovery/ux5-people-restore-drill.md
python3 scripts/recovery_drill.py --source people
python3 scripts/recovery_drill.py
for fault in missing-db corrupt-db missing-evidence corrupt-evidence incompatible-version; do
  python3 scripts/recovery_drill.py --source people --fault "$fault"
  echo "$fault=$?"
done

export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
unset LONGHAO_SYNTHETIC_PEOPLE_DB LONGHAO_M10_STATE_PATH
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/recovery/test_ux5_restore_drill.py
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/recovery/test_ux5_people_restore_drill.py
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/recovery qa/test_ux_v4_recovery.py
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/people qa/test_ux_v4_people.py
git diff --check dd11fe58e77778240cc093e7c769a619aa285a19 HEAD
python3 scripts/check_public_repository.py
```

## 驗收對照

| 驗收與觸發情境 | 原始碼依據與修改位置 | 實測結果及證據 | 驗證邊界 |
| --- | --- | --- | --- |
| UC-21-G-N01 建立可用再撤權的樣本 | `longhao_platform.app.SyntheticAuthenticator`、`modules/people/{inputs,policy,service}.py`。CLI 的 `_seed_people` 依 `PeopleChangeRequest` 和 `PeopleChangeDecision`，由合成人資作業員提出、獨立主管覆核，使用實際版本、冪等鍵與證據參照。 | `test_people_cli_restores_governance_and_revoked_authority` 實跑 `request_change`、`decide_change` 核定資格、訓練、複核、限指定報告的授權，再由研究主管 `change_work` 指派，最後核定撤回。三個現役儲存變數指向的測試哨兵不變。 | `DrillResearchQueue` 只從本輪合成證據提供一個待簽版本。未啟動 M07 或簽署。 |
| 關閉來源、隔離還原 | `modules/people/repository.py` 的 `SQLitePeopleRepository._connect` 逐次關閉。共用 `run_drill`、`_backup`、`_restore`，固定檔名與本輪記憶體清單。 | `test_sqlite_backup_is_opened_once_after_source_closes_without_commands_or_sends` 追蹤真正的 SQLite backup 一次、三個不同目錄、兩個 repository。目標建構時來源目錄已刪除，兩條備份連線已關閉，副本與備份位元組相同且已含 11 筆命令。結束清除暫存。 | 無任意資料庫路徑或歷史批次匯入。 |
| 筆數、摘要、撤權及可重建紀錄 | `SQLitePeopleRepository.command` 在同交易保存 `staff_work_projection` 與 `people_command`。後者兼作不可改稽核、事件及冪等回執。`_measure_people` 從有序回執重建核定和指派歷史，比對 `get_staff`、`list_work` 和 `read`。 | 8 組筆數與 SHA-256 一致，詳下表。`test_restored_history_is_verified_against_live_policy_and_immutable_receipts` 確認刪除稽核被觸發器拒絕。只在測試的拋棄式副本模擬理由失真、撤權核定消失，分別被 `people_history_mismatch`、`people_revocation_lost` 攔下。 | 只讀核對業務歷史，無重新送審或執行舊授權。 |
| UC-21-G-E01 壞備份 | `_restore` 先驗清單版本、來源檔名及副本雜湊，再以唯讀連線做 `integrity_check`、`_schema_digest`、`_people_records`，重算證據內容摘要後才建 repository。 | `test_bad_backup_never_initializes_destination` 五種模式都只建來源。`test_manifest_must_match_the_current_run` 拒絕缺清單、破損 JSON、改檔重算清單、布林版本。指定私有路徑、重複或不合法來源退出 2 且不回顯。 | 下方另列備份寫入途中故障的重現。 |
| UC-21-G-E02 禁止額外動作 | `_authority` 以原簽署人身分重查 `access_principal`、`recovery_access`、`signing_denial` 及可見待辦。測試觀測真正的 repository 命令，攔截 M07 `FakeSignatureProvider.create_session`、M09 `FakeChannelSendPort.send`、socket 連線和 DNS。 | 來源提出 5、核定 5、指派 1。還原命令呼叫 0、命令筆數差 0。全程 fake 簽署 0、fake 通知 0、網路連線 0、DNS 0。撤權後留存指派歷史，當事人看不到該待辦。 | 計數為本機測試觀測，真實 IdP、外部簽署和通知未接線。 |
| M10 回歸與同版查驗 | [原 M10 專項](test_ux5_restore_drill.py) 及 `test_explicit_m10_still_runs_original_replay`。 | 預設與明示 `--source m10` 都走原重播。原樣本總額 TWD 48000.00，發布 4 次，重播 inbox 重複 4 筆，新增發布 0。 | 獨審與 CI 依同版候選流程，未代為核准。 |

## 逐項重現與修正

本次為首次交審，無前輪退修。下表的 `-k` 選項接在上方 People 專項 pytest 命令後。失敗情境均使用正式 CLI、服務或實際 SQLite 備份，故障注入只改隔離樣本。

| 觸發與命令 | 舊版實測 | 修正版實測 |
| --- | --- | --- |
| `--source people` 與首版 People 專項 | 基準 CLI 僅有 M10，退出 2。新增測試 `e51c1d54fe2d30f79bb774e4179db9555e2c5983` 1 fail，退出 1。 | `080796a4123d6f2c6149d450dcdb8ada25835f59` 1 pass，退出 0。擴充測試時曾先匯入 repository 造成循環匯入，收集錯誤退出 2。調整測試載入順序，未改 People。 |
| `-k incompatible_image`，缺表、欄位改名、缺稽核防改觸發器 | `efcf1a75da065f9b8ee1d58f3ee392d904d022a2` 僅檢查表名時 1 pass、2 fail，退出 1。後兩項通過 SQLite 完整性檢查後仍開啟目標。 | `77806131317774f84d5690d0a054cf056eb9b9fe` 比對來源結構摘要，3 pass，退出 0。 |
| `-k 'incompatible_image or restored_history'`，加入投影遺失或等筆數變更 | 在 `7780613` 加測，4 pass、2 fail，退出 1。備份產生檔案雜湊前已壞，開啟後才被角色或歷史核對發現。 | `4ac164387a834aa2dfa392c2b14cb7d8195a5548` 先比對來源資料列摘要，6 pass，退出 0。 |
| `-k 'explicit_m10 or evidence_changed'`，複製途中證據變成空物件 | 在 `4ac1643` 加測，1 pass、1 fail，退出 1。從損毀副本取摘要導致 `KeyError`。 | `c28f074` 改在複製前對原檔取摘要，正確回報 `corrupt:governance.json`。2 pass，退出 0。 |

## 本機實測紀錄

`c28f074` 的 People CLI 正常退出 0。2026-12-15 13:41:14.736229 UTC 啟動，復原點 13:41:14.884107 UTC。備份 8.284 ms，還原與查驗 13.564 ms，全程 170.857 ms。SQLite 備份 SHA-256 為 `044fb1f7a0094a59d674a20896fdf2a151e6738b817135aed0bef968873d59a2`，原證據檔為 `06bed4cf7cb8dc081f820344b03ae4277a0df33d21e54aaeb8d1b6c420c13d64`。

| 控制項 | 來源 | 還原 | 同輪摘要比對 |
| --- | ---: | ---: | --- |
| 租戶投影／人員異動／人員版本 | 1／5／1 | 1／5／1 | 各自相符 |
| 工作指派／指派歷史 | 1／1 | 1／1 | 各自相符 |
| 核定歷史／有效權限 | 5／1 | 5／1 | 各自相符 |
| 命令與稽核回執 | 11 | 11 | `b90a78b6b1a2aa3ee702dce74564bccbf8972cc15d9d9f1c3a5761d11f33ef0a` |

撤回前有 `analyst_signer`，People 允許查詢指定版本的簽署原件，簽署資格檢查通過，可見待辦 1 筆。撤回後及還原後仍在職，帳號有效，只保留 `analyst`，該版本的原件查詢權已撤銷，簽署資格檢查回傳 `PEOPLE_ROLE_OUT_OF_SCOPE`，可見待辦 0 筆。

| People 故障模式 | JSON reason | 退出碼 |
| --- | --- | ---: |
| missing-db | `missing:people.sqlite3` | 1 |
| corrupt-db | `corrupt:people.sqlite3` | 1 |
| missing-evidence | `missing:governance.json` | 1 |
| corrupt-evidence | `corrupt:governance.json` | 1 |
| incompatible-version | `incompatible_version` | 1 |

| `c28f074` 測試範圍 | 通過 | 失敗 | 跳過 | 退出碼 | 秒 |
| --- | ---: | ---: | ---: | ---: | ---: |
| M10 還原專項 | 17 | 0 | 0 | 0 | 2.77 |
| People 還原專項 | 24 | 0 | 0 | 0 | 3.40 |
| Recovery 模組及 QA，含以上兩項 | 60 | 0 | 0 | 0 | 105.26 |
| People 模組及 QA | 40 | 0 | 0 | 0 | 150.56 |

兩組擴大回歸分開執行，合計 100 例。各有一則 Starlette TestClient 對 httpx 的棄用警告。`git diff --check` 及公開庫針對性檢查皆退出 0。

## 原卡保留

無 HTTP、事件契約、migration、People、Decision、現役設定或畫面變更。未啟動開發服務、瀏覽器或 Compose。此處使用靜止的單一合成來源，未量營運資料損失窗口。正式 PostgreSQL/PITR、RLS、跨模組一致復原點、物件儲存、外部效果對帳、RPO/RTO 核定、S21.2 實機與母卡兩項驗收仍由 UX5-OPS 保留。見 [備份手冊 §7](../../../docs/15-deployment-runbooks.md) 和 [OPS-01](../../../docs/18-decision-register.md)。
