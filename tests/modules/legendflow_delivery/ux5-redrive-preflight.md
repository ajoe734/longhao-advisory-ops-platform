# UX5-DELIVERY-DEV-16 交付死信重驅

接回 [UX5-DELIVERY](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) W02、W03、S08.1 的 UC-08-B-N01、B-E01。
本卡處理 [DEV-15 診斷](ux5-delivery-subflow-behavior.md) 的 G4b 與 G4c。
DEV-15 由 Antigravity 獨審 [#490](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/490) 的
`d267a2433d00ad11dd212ecf60364a1d469e2840`，合併版為 `92b8ae8e5ceec42a04e2058570e1983a789cb34d`。
本分支 `codex/ux5-delivery-dev-16` 開工基底為含該合併版的 `origin/dev@a09d2b272a502c25292be47d94101ee0f60a0622`。

## 原探針與重現命令

開工基底執行 G，exit 1，2 failed、9 deselected、0 skipped，94.20 秒。
從 DEV-15 文件原樣抽出探針，兩例皆用 `delivery_host` 的正式 `create_app`、合成身分、發布流程與五次通路拒絕形成死信。

- G4b（`test_g4b_expired_dead_letter_omits_redrive_action` 第 104 行）在正式宿主取得 M09 服務後以主管身分呼叫 `_delivery_actions`，過期仍得到 `['redrive_delivery_event']`。
- G4c（`test_g4c_redrive_blocks_unreadable_report_at_command_time` 第 135 行）將原報告物件摘要換為 64 個零，主管 POST 回 `202`、`status=accepted`，預期 `409`。此時尚未執行下一輪派送。

```bash
export PYTHONPATH=.:apps/api/src
PY="$ORCH_STATUS_ROOT/.venv/bin/python"  # 或已安裝本庫測試相依的 Python 3.12
T=tests/modules/legendflow_delivery
OUT=$(mktemp -d)
awk '/^```python$/{p=1;next}/^```$/{p=0}p' "$T/ux5-delivery-subflow-behavior.md" > "$OUT/ux5_delivery_gaps.py"
# G
"$PY" -m pytest -q -rs --tb=short -p no:cacheprovider --rootdir=. "$OUT/ux5_delivery_gaps.py" -k 'test_g4b or test_g4c'
```

修正版 `12b5375522b3a848f7a36234bf148652ea6d3922` 重跑同一 G，exit 0，2 passed、9 deselected、0 skipped，154.81 秒。其餘九個探針未選取，仍保留 DEV-15 的診斷。主機為 Python 3.12.3、pytest 9.2.0、psycopg 3.3.9、pgserver 0.1.4（PostgreSQL 16.2）。

## 實作與驗收邊界

- [service.py](../../../apps/api/src/modules/legendflow_delivery/service.py) 只改 `_delivery_actions` 與 `redrive_delivery_event`。清單依伺服器當下時間檢查 `expires_at`，到期即拿掉重驅和 `dead_letter` 參數，保留原失敗與查原筆能力。[管理端 recoveryAction](../../../apps/admin/src/features/legendflow_delivery/api.ts) 仍依清單的 `allowed_actions` 及 `dead_letter` 決定是否提供重驅。
- 正式入口 [M09Controller](../../../apps/api/src/modules/legendflow_delivery/http.py) 的 `POST /api/v1/dead-letters/{dead_letter_id}/redrive` 沿用 `RedriveRequest`、`If-Match`、`Idempotency-Key`、主管本人與租戶限制。以 `dispatch_job.version` 做版本檢查。成功的 `202 CallbackReceipt` 只表示同一工作入列。
- M09 從原交付與本地發布投影取得固定快照。交易外先查 M02 當前權益與 M08 對該收件人的許可。比對原報告 ID、通路文字摘要、完整發布快照（含簽章、建議及有序支援報告），透過 [PublicationPort](../../../apps/api/src/modules/legendflow_delivery/ports.py) 的 `report_readable` 查原連結。合成宿主由 [SyntheticReportEligibility.guard_delivery](../../../apps/api/src/modules/legendflow_delivery/plugin.py) 連到 M07、M08、M02 及報告物件摘要。無簽票或改用新報告的退路。
- 可讀檢查成功後再讀權益、許可及發布快照，取前後權益期限的較早值。`_run_command` 交易內再比對事件、版本、交付內容、當下期限、發布狀態、撤簽及本地權益否決。跨模組讀取和本地提交之間仍可能有變動，保留 `process_job` 實際派送前的獨立重驗。
- 拒絕時保留既有稽核與冪等規則。已記錄的業務拒絕以同鍵重播仍拒絕，修復後須以新鍵申請。無法確認報告可讀時採既有 worker 原因碼 `report_not_readable` 回 409，權益或許可無法確認時沿用 `entitlement_not_active_cannot_redrive`。不回傳底層錯誤、報告網址或摘要。
- 沿用 [PostgresRepository](../../../apps/api/src/modules/legendflow_delivery/postgres_repository.py) 的 `Scope(tenant, "redrive", command)` 所載資料、租戶交易鎖與冪等回執。既有 PG 測試使用拋棄式資料庫、正式 migrations 與 [M09 持久化提案](../../../database/proposals/ux-v5/delivery/persistence.sql)，上游資料為合成 fixture。未更動資料表、OpenAPI、事件、RBAC、M02、RESEARCH、worker 或畫面。

## 逐項核對

新增 [test_ux5_redrive_preflight.py](test_ux5_redrive_preflight.py) 沿用 DEV-15 fixture。僅在測試中暫停自動 M09 派送，再明確呼叫 `DispatchWorker`。合成物件儲存、權威介面與通路用於注入故障或觀察呼叫。拒絕案例的 `_assert_denied` 比對工作、訊息、嘗試、回執、待確認派送及 outbox，並核對無新租約、無新增 send 或 lookup。稽核以 M09 錯誤本文的 `correlation_id` 查找，宿主 middleware 另產生回應標頭 ID。

| 驗收與觸發情境 | 位置與測試函式（省略 test_） | 基底 → 修正驗證 | 命令及限制 |
| --- | --- | --- | --- |
| 重現 G4b、G4c | DEV-15 原探針，見上節 | 2 failed → 2 passed | G，exit 1 → 0 |
| 截止點與直接命令 | `_delivery_actions`、`expiry_removes_action_and_dead_letter_details_and_blocks_direct_post` | 過期仍提供動作 → 截止前一秒可見，截止時只留查原筆，直接送出維持 409 `content_expired_cannot_redrive` | G、N。GET 正例另用具雙角色的合成讀者，單一主管仍 403，G3 保留 |
| 摘要損毀、物件逾時或相依失敗 | `redrive_delivery_event`、`unreadable_report_and_unavailable_authorities_leave_no_retry` | 錯誤接受 202 → 409。檢查拒絕稽核、重播及零重驅副作用 | G、N。模擬故障限物件及權威介面 |
| 查核途中變動 | `report_lookup_cannot_outlive_content_or_switch_supporting_versions`、`right_suspended_during_report_read_blocks_retry_before_event_arrives`、`late_delivery_receipt_wins_during_preflight` | 檢查途中到期、支援版本更換或 M02 已停權而事件未到均拒絕。已收到合法送達回執時保留送達結果 | N。另開同一 app 的 TestClient 送停權命令或簽章回執，未改寫資料庫 |
| 有效原版、角色、版本及冪等 | `only_authorized_current_command_retries_original_once_with_newer_report_present` | 新發布件另行派送。原件以原版本、原通路鍵與原摘要只重試一次。越權、冒用、版本衝突、錯誤事件及同鍵異文分別拒絕 | N、L。對照 DEV-15 B-N01，保留同鍵回執 |
| 派送前重驗 | `link_breaking_after_acceptance_still_blocks_worker_send` | 入列後才失去連結，worker 仍抑制派送 | N。通路只使用合成替身 |
| 受影響模組與 CI | 下表 G、N、L、P、C、K，GitHub Actions 的 `ci.yml` | 本機兩模組合計 454 passed，零失敗、零略過 | 以 PR head 的三個 hosted jobs 為準，另由 GitHub bus 記錄 |
| 獨審與接回 | Antigravity 審查同一候選，原卡 W02、W03 | 本卡無前輪退修。候選完整 SHA 見 PR 本文及 handoff 的 `CANDIDATE_SHA` | 保留合併、母卡整合與正式驗收，詳見下節 |

## 執行版本與命令

- A 為 `12b5375522b3a848f7a36234bf148652ea6d3922`，包含全部服務修正。B 為 `e1a44d71375ff612d55e9c4ed37415aecde98cca`，相對 A 只擴充本卡的回歸檔。B 之後只更新本文件。
- G 命令見上節。沿用同一環境，M09 分為全部既有檔案 L 及新增檔案 N，兩組互斥。M08 獨立執行。未重複計入原探針或開發中分段重跑的案例。

```bash
A=12b5375522b3a848f7a36234bf148652ea6d3922
B=e1a44d71375ff612d55e9c4ed37415aecde98cca
git diff --exit-code "$A" "$B" -- . ":!$T/test_ux5_redrive_preflight.py"
git diff --exit-code "$B" HEAD -- . ":!$T/ux5-redrive-preflight.md"
TEST=("$PY" -m pytest -q -rs --tb=short -p no:cacheprovider)
"${TEST[@]}" "$T/test_ux5_redrive_preflight.py"                     # N
"${TEST[@]}" "$T" --ignore="$T/test_ux5_redrive_preflight.py"       # L
"${TEST[@]}" tests/modules/publication                               # P
"${TEST[@]}" tests/e2e/ux5_uat/test_ci_integration.py -k covers_all_storage  # C
"$PY" scripts/validate_contracts.py                                  # K
"$PY" scripts/validate_docs.py
git clone -q --local --single-branch --branch codex/ux5-delivery-dev-16 . "$OUT/candidate"
test "$(git -C "$OUT/candidate" rev-parse HEAD)" = "$(git rev-parse HEAD)"
"$PY" "$OUT/candidate/scripts/check_public_repository.py"
git diff --check a09d2b272a502c25292be47d94101ee0f60a0622 HEAD
```

| 驗證 | 版本 | 退出碼 | 通過 | 失敗 | 略過 | 補充 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| G 原探針 | A | 0 | 2 | 0 | 0 | 9 deselected |
| N 新增 HTTP | B | 0 | 7 | 0 | 0 | 572.83 秒 |
| L 交付既有 13 檔 | A | 0 | 340 | 0 | 0 | 2116.40 秒，含 PG 重啟、權限、冪等及回執 |
| P 發布全套 | A | 0 | 107 | 0 | 0 | 1100.72 秒 |
| C 儲存測試清單 | B | 0 | 1 | 0 | 0 | 48 deselected，檢查清單覆蓋 |
| K 契約 | `5bd842483b664bcc0ec808297aff9a0bca37665a` | 0 | 485 正例與 503 反例 | 0 | — | 266 操作、493 schemas、68 事件契約 |

工作區原有未追蹤的 `apps/admin/node_modules` 絕對路徑符號連結，直接執行 `scripts/check_public_repository.py` 回 exit 1。保留該連結，改用上列乾淨本機複本核對實際候選。

測試警告為 FastAPI 遙測及 Starlette TestClient 相依棄用提示。第一次新增到期案例以宿主標頭查稽核未命中，修正為使用 M09 本文追蹤 ID 後單案重跑 1 passed，亦包含在 N。文件檢查、公開庫檢查及差異核對結果隨完整候選 SHA 記入 PR。

## 接回與未驗項

合併後由 Supervisor 將 PR、候選、獨審、同版 CI、實際合併 SHA 與本表接回 UX5-DELIVERY 的 S08.1／W02、W03。原卡與其候選未修改。保留 UX5-RESEARCH 相依、G1 共同研究授權、G2 客戶上下文、G3 主管清單、G4a 誤停恢復、G5 至 G7 更正撤回範圍及通知、G8 連結查核與 G9 歷史取用政策，另保留私人停止原因區分。

僅用合成身分、簽章、物件與通路，未聯絡真實提供者。S08.1／S08.2 的 1440×900 畫面、正式整合與外部驗收未在此 VM 執行。母卡仍須在其合併版重驗，保留 `operational_acceptance_sha` 與 `ux_v5_acceptance_report`。
