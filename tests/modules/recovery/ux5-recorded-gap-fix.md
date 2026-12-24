# UX5-OPS-DEV-26　修正 G6：圍堵者不得驗證自己的修復

**狀態：產品修正完成，尚不能交審。** 新增 4 例通過，但 3 個既有測試檔仍讓同一人圍堵又驗證，須補進寫入範圍才能更新，見「待補範圍」。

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

重現提交是 `74197d3d`，只含測試與本文，未改產品程式。

## 修正

提交 `85571eb6`。[security_incident.py](../../../apps/api/src/modules/recovery/security_incident.py) 的 `_record` 在 `verify` 通過核定與授權檢查後，呼叫新增的 `_verifiable`：本案任一版本執行過圍堵的人送出驗證，回 403 `INCIDENT_INDEPENDENT_VERIFICATION_REQUIRED`，只留一筆拒絕稽核。

- 比對範圍含先前版本。範圍擴大會產生新版，但不會讓先前的圍堵者變成獨立驗證者。
- HTTP 與服務入口都經 `_record`，判斷只有這一處。原本只看授權的行為已由它取代，沒有保留開關或另一條路徑。授權檢查仍需要，因此保留。
- 沒有新增欄位、動作、事件或政策值。只擋圍堵者，保全、評估與核定者能否驗證不在 G6 範圍，未自訂。
- `allowed_actions` 仍只表示逐案授權，圍堵者若有 `verify` 授權仍會看到該動作，送出才被拒。這與既有的「製單人不得核定」一致。
- 前端尚無此代碼的專屬文字，會顯示「此身分無權執行本案操作」。前端不在本卡範圍，接回 UX5-OPS。

## 修正後結果

同一命令在 `85571eb6` 退出 0：4 通過、0 失敗、0 略過。環境為本 VM、Python 3.12.3、pytest 9.2.0，全用合成資料。

| 驗收 | 案例（省去 `test_`） | 核對內容 |
| --- | --- | --- |
| 原案例通過 | `the_person_who_contained_an_incident_cannot_verify_its_repair`，結果通過與失敗各一 | 圍堵者 403，修復維持未驗證、事件未完成。另一人驗證後才完成 |
| 版本、稽核、副作用 | 上列案例與 `Incident.act`、`Incident.refuse` | 成功命令恰好加一版、一筆稽核、一則事件。被拒命令不改狀態、事件、收據與回執查詢次數，403 另留一筆拒絕稽核 |
| 換版不解除限制 | `a_new_scope_does_not_release_anyone_who_contained_the_incident` | 兩版的圍堵者都被拒，第三人可驗證 |
| 未授權、過期版本、重送 | `verification_needs_authority_the_current_version_and_runs_once` | 未授權者 403。舊版本 412。同人同鍵重送取回原收據，不增加任何紀錄。他人用同鍵得不到該收據 |

DEV-25 文末的 `test_g6_…` 仍會失敗，但原因已不同：它的輔助函式要求圍堵者的 `verify` 先回 200，現在得到 403。修正前則是 `complete` 為 `true`。本卡案例直接斷言 403，取代該段重現。

## 待補範圍

在 `0e9223aa` 完整執行 `tests/modules/recovery`：**退出 1，727 通過、32 失敗、18 略過**。32 例全部由上述新代碼造成，因為共用的 `Case` 以 `owner` 同時圍堵與驗證，等於把 G6 寫成預期行為。失敗只出現在下表兩個 Python 檔，沒有其他檔案。

| 需加入寫入範圍的檔案 | 目前失敗 | 需要的更新 |
| --- | ---: | --- |
| `tests/modules/recovery/test_ux5_security_incident.py` | 28 | `Case` 增加獨立的驗證者並授予 `view`、`verify`，`act`、`stage` 的 `verify` 改用此人。併發、證據不符與撤權案例同步改人 |
| `tests/modules/recovery/test_ux5_security_incident_http.py` | 4 | `Http` 登錄驗證者身分，兩處 `http.act("verify")` 改由此人送出 |
| `tests/modules/recovery/ux5-security-incident-workbench.test.mjs` | 32（共 33） | 重用同一個 `Case`，建立資料時就中斷，後續案例連帶失敗。加入驗證者身分，兩個按「記錄修復驗證」的案例改由此人操作，再切回 `owner` 查回執 |

更新內容已在暫存副本（`0e9223aa` 的完整匯出，不在本分支）試跑，只換操作者，未刪改或放寬任何斷言，另加一個斷言確認兩次驗證都由驗證者送出：

| 試跑 | 結果 |
| --- | --- |
| `tests/modules/recovery` 全套 | 759 通過、0 失敗、18 略過 |
| `ux5-security-incident-workbench.test.mjs`，先執行 `npm run build --prefix apps/admin` | 退出 0，32 通過、0 失敗、0 略過 |

全套試跑的同一命令另含 `tests/diagnostics/test_ux5_governance_events_patch.py`，它需要 git 歷史，在副本失敗，使該命令退出 1。該檔改在本分支工作樹單獨執行，退出 0、1 通過。

**以上是試跑，不是本候選的驗收結果。** 範圍補齊後，須在本分支套用、重跑全套並退出 0 才能交審。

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
