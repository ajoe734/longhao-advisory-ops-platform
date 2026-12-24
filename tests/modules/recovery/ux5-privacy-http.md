# UX5-OPS-DEV-5 個資權利請求 HTTP adapter 驗證證據

接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 W01、W02、W04 與 UC-21-E、S21.3 個資請求模式。沿用 [DEV-4 領域核心](ux5-privacy-requests.md)。本卡未改母卡、候選或外部驗收。

## 交付版本與接手紀錄

- 初次基準 `97c6a00a93e119031b54fced6e287d331b38e745`，已含 `11ea5b36e515422542270679ff5df2c6c2ecf603`。Antigravity 在 [PR #205](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/205) 提交 `6d9866bc6128c5bcbbc1647e472809cc07a0d061`，當時 HTTP 專項 31 通過、0 略過，含專項的 recovery 回歸 132 通過、0 失敗、169.56 秒。
- [舊 CI 50055570742](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50055570742/job/154312799287) 的 ux5-uat checkout 為上述候選。Node/DOM 963 例中 916 通過、47 失敗、0 略過、0 待辦。首敗 #775 `PR131 late list resend denial clears remounted detail and retains report`，會員測試 `mountApp` 匯入時無法以 `require` 載入 React。另兩項 contracts-and-documentation、database-runtime-and-isolation 成功。保留此失敗，不沿用舊 CI 作新候選驗收。
- 接手時原生任務指定 Codex，Supervisor 僅有本卡一個 running worker，其他在辦工作與四檔無重疊。原工作樹已由 Supervisor 清理，原分支 `antigravity/ux5-ops-dev-5`、遠端與 PR head 一致。在指派的 `codex/ux5-ops-dev-5` 執行 `git fetch origin`、`git merge origin/dev`（已同步），再合併原分支，保留兩側歷史與預置的 node_modules 連結。
- 本輪 base `1655fc684ba181d263b225b89002ddeeb2c1ed8e` 已含 [會員共用修復](../../../project/ux-v5-evidence/UX5-MEMBER/dom-build-boundary.md)。合併 head `66eb9b577b9e4f3bd68e8abeddce33ef0d0d91c6` 使用修後會員測試 blob `64bd04ad48b013e3cebb50b2c5034c4d82865178`，本卡未修改建置或會員測試。此版建置及既有 HTTP 專項 31 例均通過。
- 程式與測試 head `5d9557d0e73bc20651de4032e0ad1e3115a6f0c1`。其後只更新契約提案與本文件。交審完整 SHA 以普通快轉推送後的 PR #205 head 和原生 handoff 為準。

## HTTP 接線與測試邊界

[privacy_http.py](../../../apps/api/src/modules/recovery/privacy_http.py) 的 `create_privacy_router` 只轉接 `PrivacyRequests.execute / view / case_view`。測試掛在 `/api/v1/operations/privacy-requests/{request_id}`，GET 讀原案、GET `/case` 讀客服投影、POST `/actions` 送命令。[契約提案](../../../database/proposals/ux-v5/ops/privacy-http-contract.md) 列明輸入、標頭與回應。未改共享 App、既有 recovery 路由、OpenAPI、RBAC、事件目錄、畫面或 migration。

[test_ux5_privacy_http.py](test_ux5_privacy_http.py) 用隔離 FastAPI TestClient、平台 `SyntheticAuthenticator.authenticate` 與每例獨立的合成身分。授權、原件與回執依 [privacy_ports.py](../../../apps/api/src/modules/recovery/privacy_ports.py) 注入 DEV-4 的合成來源。使用真正的 [PrivacyRequests](../../../apps/api/src/modules/recovery/privacy.py)、CommandBus、InMemoryAtomicStore 和 EventCatalog。成功例使用 tmp_path 提案目錄，正式目錄拒絕例另列。操作數只計已提交的操作與合成回執讀取，不涉及外送或實刪。

## 逐項驗證

下列測試省略 `test_`，均在程式與測試 head 執行。拒絕時比對 aggregate、成功 audit 及 outbox，拒權可另留 denied audit。

| 驗收項或觸發情境 | 原始碼與測試 | 修正前後與實測結果 |
|---|---|---|
| N01 七個命令與兩項讀取 | `create_privacy_router`、`full_flow_through_http_matches_core` | receive 至 responded，sent 仍未交付。view 與核心相同，客服只看三個欄位。8 筆歷程、8 筆 audit、8 筆 outbox。 |
| 驗證身分、角色與能力 | `principal`、`authentication_comes_from_the_authenticator_only`、`client_cannot_supply_*`、`role_claims_and_capability_in_headers_*` | 改用平台合成驗證器。偽造或缺身分 401，自帶租戶標頭 400。9 種本文越權欄位 422，角色或能力標頭無法取得權限，403。 |
| 封閉命令契約 | `_headers`、`_payload`、`action_contract_is_closed`、`preconditions_and_identifiers_are_required` | 非法動作、缺值、型別錯誤、超量及無效識別回 422。缺前置標頭 428，格式錯誤 422。 |
| refresh 夾帶 null | `_payload`、`explicit_null_is_not_an_omitted_field` | 舊版濾掉 revision、digest 或 operation_id 的顯式 null，三例均回 200、寫入 v2。改用 exclude_unset 保留實際鍵並檢查空值，三例均回 422，無寫入，合法 refresh 可進 v2。 |
| E01 補正 | `_transition`、`supplement_then_refresh_keeps_received_time` | 未驗本人及通路前，評估人不能評估，承辦不能回覆。從來源補正後 ready，受理時間不變。 |
| 異人核決與漂移 | `_approve`、`_current_plan`、`approval_by_another_person_only`、`version_drift_and_stale_if_match` | 同人兼兩角色核決 403，另人可核。來源變動 412，重評後舊摘要 409，舊 If-Match 412。 |
| 遺失回應、撤權與跨租戶 | `execute`、`_read`、`lost_response_replays_*`、`replay_requires_*`、`revoked_authority_*` | 同鍵原文取回原版本與 ETag，現況 v2 仍可回 v1。同版異文 409。另一人同鍵舊版 412，撤權 403，換本人 404，同人跨租戶先拒 403，給予當地權限後原件歸屬不符 404。 |
| E02 副本與回覆未知 | `_lookup`、`_observe`、`unknown_outcome_*`、`mismatched_receipt_*` | 1 次刪除試算、2 筆副本、1 次回覆。共查 6 次，試算 1 次、第一筆副本 1 次、第二筆副本 2 次、回覆 2 次。重播零額外查詢。回執租戶、原案或操作不符均 409，改回原回執才成功。 |
| 退回重核 | `_assess`、`_dispatch`、`returned_reply_reapproval_*` | 同文 409。變更通路及回覆後重核，1 筆資料處理、2 筆回覆，第二次送達才結案。 |
| 受限投影 | `case_view`、`_customer_result`、`restricted_investigation_data_*` | 客服直接讀內部 view 回 403。客服與對客結果無受限類別、調查、依據、本人或通路識別。 |
| 正式事件缺約 | `InMemoryAtomicStore.execute`、`unregistered_event_contract_*` | 正式目錄回 500 EVENT_CONTRACT_NOT_REGISTERED，無 aggregate、audit、outbox。只將同一測試 store 切至提案目錄，原鍵原版重試得 v1、replayed=false，audit 與 outbox 各一筆且關聯相同。 |

## 重現與完整回歸

- 舊候選與 `222917b143e9e0c33a459d1139fd21b2e2976351` 的 adapter blob 同為 `1f810f7895a4f0bf6ee22651a9d9f530b8ced5c3`。在後者執行下列 HTTP 專項加 `-k explicit_null`，3 失敗、0 略過、退出 1。在 `83bbf2b3201aa30e6693eaa1fbc349fc4f89eab3` 用相同命令重跑，3 通過、0 失敗、0 略過、退出 0。另以 `-k "action_contract or full_flow"` 跑 12 例，全過。
- 完整回歸使用上述程式與測試 head，Python 3.12.3、pytest 9.2.0、Node 22.23.5、npm 10.9.9。為保留工作樹的共用 node_modules 連結，在同一提交的乾淨 `git archive` 副本執行 npm 與 Node，Python 在任務工作樹執行。順序按 [ci.yml 的 dom 步驟](../../../.github/workflows/ci.yml#L116) 並在建置後加跑專項與回歸。

```bash
set -euo pipefail
export LONGHAO_DECISION_SQLITE_PATH=':memory:'
out=$(mktemp -d)
mkdir "$out/source"
git archive 5d9557d0e73bc20651de4032e0ad1e3115a6f0c1 | tar -x -C "$out/source"
(
  cd "$out/source"
  npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund
  npm run build --prefix apps/admin
)
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/recovery/test_ux5_privacy_http.py --tb=short
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
cd "$out/source"
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs > "$out/member.tap"
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs | tee "$out/ux5.tap"
grep -Exq '# tests [1-9][0-9]*' "$out/ux5.tap"
grep -Fxq '# skipped 0' "$out/ux5.tap"
grep -Fxq '# todo 0' "$out/ux5.tap"
```

| 檢查 | 通過 | 失敗 | 略過 | 退出碼與備註 |
|---|---:|---:|---:|---|
| npm 安裝及 admin 建置 | — | — | — | 各 0。Vite 8.3.8 建置 214 個模組，提示壓縮後 JS 大於 500 kB。 |
| HTTP 專項 | 40 | 0 | 0 | 0，3.48 秒 |
| recovery 含 HTTP 專項與既有 QA | 141 | 0 | 0 | 0，139.13 秒。兩次 pytest 各有一則 Starlette TestClient 的 httpx 棄用警告。 |
| 會員 Node/DOM | 85 | 0 | 0 | 0，0 取消、0 待辦，舊首敗在本檔第 39 例通過。 |
| 完整 UX5 Node/DOM | 1,005 | 0 | 0 | 0，0 取消、0 待辦。舊首敗在第 817 例通過，三項 TAP 檢查均退出 0。 |

專項為完整回歸的子集，不加總。另跑 `python3 scripts/validate_contracts.py`，14 模組、240 個 operation、407 個 schema、64 個事件契約，退出 0。此結果不核准本提案。

## 交審及母卡未驗項

獨審交 Antigravity2 依原生排程核對同一候選。新 CI、實際 checkout、reviewed SHA、合併 SHA 及合併後驗收依 [PR #205](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/205) 和 Supervisor 同一代紀錄補證。本機沒有啟動產品或瀏覽器伺服器、Compose、PG 或真實 provider。

正式路徑、OpenAPI、RBAC、事件與消費者、持久化及 RLS 留待 steward 接回。母卡仍需核定 OPS-02、接入 S21.3、查核本人與受限保存、外部副本及安全交付，並驗證跨登入與重啟、UC-14 客服原案和全部外部驗收。未新增畫面或資料表，無新截圖及 migration。
