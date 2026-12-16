# UX5-OPS-DEV-4｜UC-21-E 個資請求領域核心

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 W01、W02、W04 與 S21.3 個資請求模式。依 [UC-21-E](../../../docs/ux-v5/text/UC_21.txt)、[S21.3](../../../docs/ux-v5/text/S21_3.txt)、[證據與保存 §5](../../../docs/13-evidence-retention.md) 及 [OPS-02](../../../docs/18-decision-register.md) 實作。母卡和原候選未動。此處只提供領域命令、授權讀取及合成邊界測試。UC-21-E 全流程與母卡驗收仍待執行。

## 版本與修改範圍

- 分支 `codex/ux5-ops-dev-4`，開工時已 fetch，HEAD 和 origin/dev 均為 `c80cd53d85c7afd5c504877590446c9b415e410b`。無舊 PR、同卡候選或 reviewer 退修。
- 程式及測試 head 為 `bcf0ccdaed5566ee496d52a2950ac0b4164a56ab`。後續僅加入本文件。完整交審 SHA 由本分支 PR head 與 Supervisor handoff 同記。CI 實際 checkout、Claude2 獨審、merge 及合併後驗收尚無結果。
- [privacy.py](../../../apps/api/src/modules/recovery/privacy.py) 提供 PrivacyRequests、狀態轉移和投影。[privacy_ports.py](../../../apps/api/src/modules/recovery/privacy_ports.py) 定義唯讀來源與回執邊界。[test_ux5_privacy_requests.py](test_ux5_privacy_requests.py) 執行合成情境。第四檔為本文件。
- 基準的 `longhao_platform/app.py::PlatformRuntime.bootstrap` 沒有掛載個資處理。用該 runtime 的 `commands.execute` 送合成 `m14.privacy_request` receive 命令，得到 404 COMMAND_NOT_REGISTERED，audit/outbox 各 0，捕捉錯誤後 probe 退出 0。既有 `modules/recovery/{http,service,sources}.py` 只處理簽署、交付、退款。三個指定反例先於核心建檔，基準沒有可執行的同名業務邏輯，未把缺少模組或 404 算為業務拒絕通過。

## 呼叫與接線提案

入口為 `PrivacyRequests(bus, access, originals, receipts)`。以既有 `CommandBus` 註冊一次 HandlerSpec，授權入口 `execute(command, principal)` 呼叫 bus。Command 的 name 為 `m14.privacy_request`、aggregate_type 為 `privacy_request`、aggregate_id 為來源歸一的請求 UUID。tenant 和 actor 只取自已認證 Principal。建立時 expected_version 為 0，此後帶讀到的版本和每筆命令的冪等鍵。新命令可有新鍵，找回原結果須保留原鍵、原版及原本文。

| 命令或查詢 | 本核心的角色限制與輸入 | 可觀察的結果 |
|---|---|---|
| receive、refresh | cms_operator，只帶 action | 同案保留原來源、本人、受理時間與請求種類。needs_supplement 列 identity、scope、secure_channel 缺項。補正從來源重讀，ready 後再判斷。 |
| assess | compliance_reviewer，只帶 action | 逐類形成 review，保留歷次判斷。未知政策、缺依據或未知副本清單阻擋送核。 |
| approve | compliance_supervisor，另帶 revision 和 digest | 異人核定對應的完整版本，保存核定人與時間。核定或執行時權威資料已變會拒絕。 |
| process | cms_operator，只帶 action | 只建立一次核定清單和操作 UUID。processing 逐筆查證，全部確認或無待處理項才進 reply_ready。 |
| reply、lookup | cms_operator，lookup 另帶原 operation_id | reply_pending 只查原件，sent 不結案。delivered 才進 responded，returned 修正內容或通路後須重新核定，不重建已執行清單。 |
| view、case_view | 前三種操作角色可 view。service_agent、service_supervisor 只能 case_view | view 可核對版本、缺項、依據引用、範圍、操作與回執歷程。case_view 只給狀態、受理時間及已送達的安全結果。 |

上述角色是取自既有角色集合的局部測試限制，正式 RBAC、資源範圍與操作權仍須 steward 核定。未新增登入角色。三個 port 均由接線方提供，無允許所有請求的預設實作。

1. `PrivacyAccess.allowed` 按當前任職、職權、tenant、原案、本人和動作重查。只允許啟用的人員。原案讀取前後、handler 提交前及重播後都檢查權限。`longhao_platform/store.py::InMemoryAtomicStore.execute` 在 handler 前就會判斷重播及 CAS，故 PrivacyRequests.execute 在進 bus 前先驗權，內部能力 privacy_request_scoped 不配給登入者。HTTP 未來應呼叫 execute，禁止將前端 claims 當成該能力。
2. `PrivacyOriginals.read` 從 LegendFlow／UC-14 歸一原案、本人安全驗證及各資料權責人的一致快照取得 Original。每類一項 ScopeItem，含用途、原件版、可處理判斷、保存 gate、政策版本、依據引用及副本清單。來源負責驗證安全通路屬於本人、版本與物件歸屬、回覆模板／附件及更正內容雜湊。受限來源只給不透明 gate。核定摘要綁原案、證據、通路、逐類判斷、副本、處理版、回覆和更正摘要。重評產新版，舊核定僅供追溯。
3. `PrivacyReceipts.lookup` 依 tenant、原請求、操作 UUID 讀已驗回執。提供者須驗證來源、目標與證據。沒有觀察或逾時留 unknown，failed 保留失敗歷程並等原件查證。庫內只讀，交易內不發外部請求。更正需不同新版證據，停止利用另需服務重評回執，刪除限 deletion_preview。hold、受限或不允許的項目不建立資料變動操作，已知副本仍須查證。沒有正式保存期限、實刪、外送或通知。
4. `operations.privacy_request_changed` 是待協調的 M14 事件提案。沿用既有 envelope，payload 只有 action、status。交易 store 驗證後一次提交 aggregate、遮罩 audit、outbox 和冪等回執。測試以 tmp_path 建獨立 EventCatalog，沿用原恢復事件 envelope 的驗證規則，替換事件名、aggregate 及封閉 payload。公開 registry 未註冊此事件，直接使用基準目錄會回 500 EVENT_CONTRACT_NOT_REGISTERED 且不提交。未沿用其他業務事件名，無共享契約、migration、HTTP、app.py 或外部專案變更。

## 逐項驗證

測試使用真正的 `longhao_platform/bus.py::CommandBus`、`InMemoryAtomicStore`、`EventCatalog`。替身只供應授權、合成原件與原操作觀察。表中函式名省略 test_。Scenario.reject 比對前後 aggregate、成功 audit 及 outbox 全值，拒權另可留下 denied audit。

| 流程／驗收項 | 源碼位置及情境 | 實際結果及未驗界線 |
|---|---|---|
| N01 步驟 1、E01 | _missing、_transition，unverified_identity_cannot_receive_sensitive_reply、supplement_in_place_then_access_and_secure_response | 未驗、本人不符、缺通路或範圍都不交付。拒絕自行填驗證與竄改時間。補正後走到送達，原受理時間不變，10 次成功各 1 筆歷程、audit、outbox。 |
| N01 步驟 2、E02 | _decision、_material，unknown_retention_cannot_authorize_deletion、unknown_policy_never_defaults_to_clear、delete_conflicts_and_safe_case_projection | 未知判斷及缺政策依據拒絕。混合五類只建一筆刪除試算，其他四類保留。OPS-02 未核，未啟動清理。 |
| N01 步驟 3 | _assess、_approve、_current_plan，revised_scope_cannot_consume_previous_approval、maker_cannot_approve_even_with_two_roles、changed_authority_requires_a_new_decision | 同人不得核定。十種權威變動拒用舊核定，重評後舊摘要仍遭拒，重核後才可處理。 |
| N01 步驟 4 | _dispatch、_observe，correction_requires_a_distinct_version_and_preserves_advice、correction_change_invalidates_approval_and_cannot_hide_in_reply_revision、stop_use_needs_service_reassessment_even_if_retention_applies | 更正保留原版與歷史建議，拒絕缺新版或覆用原版。停止利用與服務重評分兩筆。只驗證清單和合成回執。 |
| E02、原回執 | _lookup、_observe，copy_and_reply_unknown_query_only_committed_operations、unrelated_or_unproven_receipts_cannot_complete_work、returned_reply_reapproval_never_reprocesses_data | 一筆試算、兩筆副本、一次回覆，逾時與重播後四個操作 ID 不變。未知查原，跨案、無證據或狀態錯誤不完成。退回重核只建立新回覆。 |
| 授權、重播、409、412 | PrivacyRequests.execute、_read，same_key_original_receipt_role_revocation_and_stale_cas、authorization_checked_after_receipt_read、wrong_tenant_original_and_reassignment_do_not_expose_another_request | 遺失回應後另讀 v2，原鍵取回 v1 及原 event ID。同鍵異文 409，另鍵舊版 412，撤權、非人員、跨租戶或查詢中撤權均拒絕。 |
| 受限投影 | case_view、_customer_result，delete_conflicts_and_safe_case_projection、opaque_restriction_does_not_change_permitted_customer_results | 客服與對客結果無受限類別、內部調查、保全原由或內部引用。回覆未送達前無對客結果。 |
| 交易與相容性 | _handle，missing_event_contract_aborts_state_audit_outbox_and_receipt | 正式目錄缺此提案時 0 業務、0 成功稽核、0 outbox。測試目錄重試同鍵成功且非 replay，事件版本、命令結果與稽核追蹤相符。未驗 PG。 |
| 既有回歸、獨審與 CI | 下方指定合跑及 PR 同 SHA | 本機回歸通過。Claude2 待資格及容量恢復，獨審與完整 CI 仍待同候選結果。 |

## 實跑紀錄

Python 3.12.3、pytest 9.2.0，在任務工作樹根目錄執行。各輪專項是合跑子集，數量不重複加總。篩選未選取的案例不計 skipped。

```sh
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/recovery/test_ux5_privacy_requests.py --tb=short
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py
git diff --check c80cd53d85c7afd5c504877590446c9b415e410b HEAD
python3 scripts/check_public_repository.py
```

| 版本 | 命令、結果與定位 |
|---|---|
| `8810b2d0d1d7a7797be798610f0b37b3908eafe6` → `694fe14a94fe78f01a40312b25807e4c3361b48d` | 先提交三個反例，核心可呼叫後首次專項 3 passed、0 skipped、退出 0。未驗交付、未知保存、沿用舊核定全拒絕，成功副作用增量均為 0。 |
| `d4e0499a8756916c95ac3f98e0360b8bd730fde8` → `3eebf205adb0f135a51de6cb9e6e2aa298ed66f2` | 專項分別 24、33 passed，0 skipped、退出 0。 |
| `e3632df77966fd9886783147c6f25a742ff980b1` → `7e560f9c30082b370ad6a66dc589abce92511cb3` | 專項加 `-k 'current_subject or external_copy or requires_a_change or older_observation or opaque_restriction'`。原件換人仍能取回舊回執、保留類副本被略過、原文退回可重核、舊觀察倒退狀態、隱藏項改變公開結果，5 failed、退出 1。修正 _read、_dispatch、_assess、_observe、_customer_result 後 5 passed，專項 38 passed，0 skipped、退出 0。 |
| `f50bd7708d596dd2f69a1a3255687850170d9b31` → `bcf0ccdaed5566ee496d52a2950ac0b4164a56ab` | 專項加 `-k 'correction_payload or actor_sees_pending'`，更正缺獨立證據仍送核，待查誤示重核，2 failed、退出 1。修正 _material、_assess、_dispatch。加 `-k 'correction or actor_sees_pending'` 4 passed，專項 41 passed，0 skipped、退出 0。 |
| `bcf0ccdaed5566ee496d52a2950ac0b4164a56ab` | 指定合跑 101 passed、0 failed、0 skipped，退出 0，91.31 秒。1 則既有 Starlette TestClient 使用 httpx 棄用警告。 |

## 母卡仍須接回

- 由契約及平台 steward 協調 OpenAPI、RBAC、事件與消費者去重、持久化交易及 RLS。沒有新增資料表或 migration，未做 PostgreSQL 遷移或還原驗證。
- 母卡在內部作業入口接 HTTP、S21.3 個資模式、核定前原件比對、版本衝突、補正、待查、退回及跨登入恢復。現有 /operations/recovery 未擴充。沒有新路由、瀏覽器畫面或截圖。
- 接 UC-09/10 撤回後的服務判定、UC-17 保存及調查保全、UC-14 原案安全摘要，以及本人驗證、資料權責人新版寫入、外部副本、實際安全交付和查證。處理後範圍或政策改變需交原權責人重新核對，本核心禁止重做既有處理。OPS-02 正式核定和期限來源仍待確認。
- VM 未啟動開發伺服器、瀏覽器或 Compose。正式 provider、跨模組實機、跨啟動恢復、完整 CI、獨審、合併與外部驗收均未宣告通過。
