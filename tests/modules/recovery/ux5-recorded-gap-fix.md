# UX5-OPS-DEV-26　修正 G6：圍堵者不得驗證自己的修復

**狀態：開發完成，交 Antigravity2 獨立審查。** 本機新增案例、`tests/modules/recovery` 全套與 Node 工作頁測試均退出 0。同版 CI 以 PR 為準。

接回 [UX5-OPS 工作包](../../../project/ux-v5-workpackets/UX5-OPS.md) W04、UC-21-D 步驟 4，案例 UX5-UC-21-D-N01。缺口來自 [UX5-OPS-DEV-25](ux5-ops-subflow-behavior.md)。原卡 UX5-OPS 的狀態、候選與外部驗收不變。

## 選擇

基底 `origin/dev@c3cb2dff8b680fa9101b3ccb78324819f8a9c9e2`，含 `63ac300aa2c0387ed3f526e508eccb0a99c2d361`。DEV-25 的重現程式在此版本仍是 18 例全部失敗，G1 至 G18 都還在。之後合併的 `origin/dev@42c45f80` 未改動 `apps/api/src/modules/recovery` 與 `tests/modules/recovery`。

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

重現提交是 `74197d3d`，只含測試與本文，未改產品程式。

## 修正

提交 `85571eb6`。[security_incident.py](../../../apps/api/src/modules/recovery/security_incident.py) 的 `_record` 在 `verify` 通過核定與授權檢查後，呼叫新增的 `_verifiable`：本案任一版本執行過圍堵的人送出驗證，回 403 `INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED`，只留一筆拒絕稽核。

- 比對範圍含先前版本。範圍擴大會產生新版，但不會讓先前的圍堵者變成獨立驗證者。
- HTTP 與服務入口都經 `_record`，判斷只有這一處。原本只看授權的行為已由它取代，沒有保留開關或另一條路徑。授權檢查仍需要，因此保留。
- 沒有新增欄位、動作、事件或政策值。只擋圍堵者，保全、評估與核定者能否驗證不在 G6 範圍，未自訂。
- `allowed_actions` 仍只表示逐案授權，圍堵者若有 `verify` 授權仍會看到該動作，送出才被拒。這與既有的「製單人不得核定」一致。
- 前端尚無此代碼的專屬文字，會顯示「此身分無權執行本案操作」。前端不在本卡範圍，接回 UX5-OPS。

## 修正後結果

執行版本是 `ec2a2e030ab76a13f72ae880a6ee611187e0252b`，已合併 `origin/dev@42c45f8030f8e4f1485c67185f4b7bd93b6bbb54`，其後的提交只改本文。環境為本 VM、Python 3.12.3、pytest 9.2.0、Node 22.23.5，全用合成資料。`python3` 須指向專案的 `.venv`。

```bash
export PATH=<專案根目錄>/.venv/bin:$PATH
export PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 LONGHAO_DECISION_SQLITE_PATH=:memory:
P=tests/modules/recovery/test_ux5
python3 -m pytest -q --tb=short -rs -p no:cacheprovider ${P}_recorded_gap_fix.py
python3 -m pytest -q --tb=short -rs -p no:cacheprovider ${P}_{security,privacy,vendor,command}*.py
python3 -m pytest -q --tb=short -rs -p no:cacheprovider ${P}_governance_*.py \
  ${P}_{trusted_governance,recorded_gap_fix,ops_subflow_behavior,people_restore_drill,restore_drill}.py
npm run build --prefix apps/admin
node --test --test-reporter=tap tests/modules/recovery/ux5-security-incident-workbench.test.mjs
```

| 執行 | 退出碼 | 通過 | 失敗 | 略過 |
| --- | ---: | ---: | ---: | ---: |
| 新增案例 | 0 | 4 | 0 | 0 |
| 全套第一段，11 個檔案 | 0 | 646 | 0 | 0 |
| 全套第二段，9 個檔案，含新增案例 | 0 | 113 | 0 | 18 |
| **全套合計，20 個檔案** | **0** | **759** | **0** | **18** |
| Node 工作頁測試 | 0 | 32 | 0 | 0 |

| 驗收 | 案例（省去 `test_`） | 核對內容 |
| --- | --- | --- |
| 原案例通過 | `the_person_who_contained_an_incident_cannot_verify_its_repair`，結果通過與失敗各一 | 圍堵者 403，修復維持未驗證、事件未完成。另一人驗證後才完成 |
| 版本、稽核、副作用 | 上列案例與 `Incident.act`、`Incident.refuse` | 成功命令恰好加一版、一筆稽核、一則事件。被拒命令不改版本、狀態、事件、收據與回執查詢次數，403 另留一筆拒絕稽核 |
| 換版不解除限制 | `a_new_scope_does_not_release_anyone_who_contained_the_incident` | 兩版的圍堵者都被拒，第三人可驗證 |
| 未授權、過期版本、重送 | `verification_needs_authority_the_current_version_and_runs_once` | 未授權者 403。舊版本 412。同人同鍵重送取回原收據，不增加任何紀錄。他人用同鍵得不到該收據 |

DEV-25 文末的 `test_g6_…` 仍會失敗，但原因已不同：它的輔助函式要求圍堵者的 `verify` 先回 200，現在得到 403。修正前則是 `complete` 為 `true`。本卡案例直接斷言 403，取代該段重現。

## 既有測試與契約的更新

既有測試的共用 `Case` 原以 `owner` 同時圍堵與驗證，等於把 G6 寫成預期行為。修正後、更新前（`0e9223aa`）全套有 32 例失敗。原工作樹的 `pending-scope-tests.patch` 已遺失，以下依先前記錄重建。只更換操作者，未放寬斷言、刪案例或新增略過。`owner` 仍保有 `verify` 授權，拒絕來自職責分離，不是缺授權。

| 檔案 | 更新 |
| --- | --- |
| [test_ux5_security_incident.py](test_ux5_security_incident.py) | `Case` 增加 `verifier`，授予 `view`、`verify`。驗證、併發、證據不符與撤權案例改由此人送出 |
| [test_ux5_security_incident_http.py](test_ux5_security_incident_http.py) | 登錄 `verifier` 身分，兩處驗證改由此人送出 |
| [ux5-security-incident-workbench.test.mjs](ux5-security-incident-workbench.test.mjs) | 兩個按「記錄修復驗證」的案例切換到 `verifier`，再切回 `owner` 查回執。另加一個斷言，確認兩次驗證都由 `verifier` 送出 |
| [security-incident-contract.md](../../../database/proposals/ux-v5/ops/security-incident-contract.md) | `verify` 列寫明分離規則、拒絕代碼與稽核。註明是合成治理規則，不是已核定的正式職權 |

模組內搜尋 `verify` 的結果：命令只由 `_record` 處理，HTTP 只檢查欄位並轉送，bus 入口仍封閉。沒有其他允許同一人圍堵又驗證的判斷需要移除。

### Node 33 與 32 的差異

沒有漏跑或移除案例。測試檔在修正前後都是 32 例。33 是失敗時才出現的計數：

- 以更新前的測試（`8f775327` 的匯出副本）重跑，退出 1，33 項中 1 通過、32 失敗。第 1 至 32 項是案例，其中第 1 項不需後端資料，因此通過。
- 第 33 項的名稱是測試檔路徑，`failureType` 為 `hookFailed`，位置在第 173 行的 `test.after`。Python 子程序因 `INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED` 中斷並退出 1，收尾斷言 `1 !== 0` 失敗，Node 才把檔案本身列為一項。根因是測試前置資料讓圍堵者驗證，不是產品錯誤。
- 更新後退出 0，Node 不再列出檔案項目，只剩 32 例。兩次的名稱逐項比對，只差這個檔案路徑。

## 既有略過與剩餘缺口

上述 18 個略過項是既有的 hosted 限定 PostgreSQL 案例：`test_ux5_governance_migration.py` 1 例、`test_ux5_governance_persistence.py` 9 例、`test_ux5_governance_restore_drill.py` 8 例。本機未驗。本卡新增案例沒有略過。

DEV-25 留下的完整清單如下，除 G6 外都未處理，合併後接回 UX5-OPS。內容與建議檔案見 [DEV-25 缺口表](ux5-ops-subflow-behavior.md#缺口)。

| 子流程 | 缺口 |
| --- | --- |
| 共通 | G1 三類事件未登錄、G5 三類案件無清單 |
| UC-21-C | G2 無恢復方案流程、G3 缺付款、發布與同步的恢復清單、G4 版本不含原業務版本 |
| UC-21-D | **G6 本卡修正**、G7 範圍擴大後不再顯示原圍堵 |
| UC-21-E | G8 未說明待補項目、G9 保存期滿無法再處理 |
| UC-21-F | G10 同一供應商服務可重複核准、G11 核准無到期日、G12 原評估查不到、G13 退出不能轉事故 |
| UC-21-G | G14 演練無申請核准、G15 無 RTO／RPO 目標比較、G16 失敗報告缺復原點與損失窗口、G17 財務還原**未驗**、G18 還原後重送交付 |

緊急處置權限、備援目標、通報期限與保存政策尚未核定，本卡沒有自訂。正式組裝下事故命令仍因 G1 失敗，本卡沿用 DEV-25 的暫存事件目錄，屬於預演。
