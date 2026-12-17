# UX5-OPS-DEV-5 個資權利請求 HTTP adapter 驗證證據

原卡：`UX5-OPS`（不改動）。核心：`UX5-OPS-DEV-4`（`privacy.py`）。契約提案：`database/proposals/ux-v5/ops/privacy-http-contract.md`。
Base：`97c6a00a93e119031b54fced6e287d331b38e745`（origin/dev，已含 `11ea5b36e515422542270679ff5df2c6c2ecf603`）。Head 見 handoff 的 CANDIDATE_SHA。
四個指定檔案開工前無其他寫入者（新檔，origin/dev 無歷史）。

## 實作

`privacy_http.py` 以依賴注入取得既有 authenticator 與 `PrivacyRequests`，提供 POST actions、GET view、GET case 三條路由。不含狀態機、回執或 provider；不改共享 App、既有 recovery 路由、OpenAPI、RBAC、事件目錄與畫面。

## 逐項驗證（`test_ux5_privacy_http.py`，隔離 FastAPI app、fake ports、核心提案目錄）

| 驗收項 | 測試 | 結果 |
|---|---|---|
| 沿用核心命令與查詢 | full_flow_through_http_matches_core | receive→…→responded，8 筆歷程、audit、outbox 相等；view 與核心相同。 |
| 伺服器驗證身分，拒絕自報能力或角色 | authentication_comes_from_the_authenticator_only、client_cannot_supply_*（9 例）、role_claims_and_capability_in_headers_* | 偽造 token 401、租戶標頭 400；本文帶 verified/roles/tenant/capability/回執 皆 422；標頭角色無效，403。副作用 0。 |
| 動作契約封閉 | action_contract_is_closed（9 例）、preconditions_and_identifiers_are_required | view/case_view/未知動作、缺 digest、錯型別 422；缺／壞 If-Match、冪等鍵 428/422；超量 422。 |
| 補正 | supplement_then_refresh_keeps_received_time | 補正前不可評估，補正後 ready，受理時間不變。 |
| 異人核決 | approval_by_another_person_only | 同人兼兩角色核決 403，留下拒絕 audit，另人可核。 |
| 版本漂移 | version_drift_and_stale_if_match | 來源變動 412 SOURCE_CHANGED，重評後舊摘要 409，舊 If-Match 412。 |
| 遺失回應 | lost_response_replays_original_and_never_repeats_work | 同鍵以舊版重送回原回應 replayed=true，操作與效果不變；同鍵異文 409。 |
| 查原不重做 | unknown_outcome_queries_only_the_original_operation | 逾時 unknown，重播不再查；僅查已提交操作；process/reply 不重複，共 4 個操作。 |
| 退回重核 | returned_reply_reapproval_sends_one_new_reply_without_reprocessing | 同回覆 409，改版後只新增 1 個回覆，資料處理不重做。 |
| 撤權、跨租戶 | revoked_authority_and_cross_tenant_are_denied_and_atomic | 跨租戶 403/404、撤權 403，皆無副作用。 |
| 受限欄位隔離 | restricted_investigation_data_never_reaches_service_or_customer | 客服不可讀 view；case 與回應不含受限、hold、依據、本人或通路識別。 |
| 缺正式事件契約 | unregistered_event_contract_is_rejected_and_rolled_back | 正式目錄回 500 EVENT_CONTRACT_NOT_REGISTERED，無 aggregate、成功稽核或 outbox。 |

## 實跑

Python 3.12.3，任務工作樹根目錄，`PYTHONPATH=.:apps/api/src`：

- `python3 -m pytest -q tests/modules/recovery/test_ux5_privacy_http.py` → 31 passed、0 skipped。
- `python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py` → 132 passed、0 failed，169.56 秒；1 則既有 Starlette TestClient 棄用警告。

## 未宣告

獨立審查（Antigravity2，之後 PROFILE）、完整 CI、合併與外部驗收待同候選結果。未驗 PostgreSQL、正式持久化、OPS-02、S21.3、真實副本與安全交付。接回需契約 steward 決定正式前綴、OpenAPI、RBAC 與事件登錄。
