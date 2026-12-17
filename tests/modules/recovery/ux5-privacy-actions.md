# UX5-OPS-DEV-7｜UC-21-E 原案可用動作

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 S21.3、W01、W02、W04。保留母卡原候選、正式接線、`operational_acceptance_sha` 和 `ux_v5_acceptance_report`。本輪接回 [PR #221](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/221) 的 CI 失敗，先前尚未鎖定候選或退修。此處記錄本庫隔離驗證，外部作業未啟動。

## 基準與實際呼叫端

- 分支 `codex/ux5-ops-dev-7`。指定工作樹原位於 `25935ac0972df5abb41a4a05fb4514b514a3db3f`。首次開工時查無任務遠端分支、PR 或候選，`git fetch origin`、`git merge --ff-only origin/dev` 後基準為 `84561a0df8bc2d6a5db201770eaf2c070e7fd797`。對基準執行 `git merge-base --is-ancestor`，DEV-4 [#175](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/175) 合併 `11ea5b36e515422542270679ff5df2c6c2ecf603` 與 DEV-5 [#205](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/205) 合併 `25935ac0972df5abb41a4a05fb4514b514a3db3f` 均退出 0。
- DEV-6 原生 `show UX5-OPS-DEV-6` 為 done。候選、Antigravity2 核准及 [成功 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50102733243) 都是 `27d7f50ec97dca9829afebf42a4cb3908909574e`。收據的合併可達性原記 unknown。另查 [#220](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/220) 已合併至前述基準，`git fetch origin refs/pull/220/head` 取得同一候選，`git diff --exit-code` 比對實際合併所改五檔，退出 0。
- [工作頁](../../../apps/admin/src/features/recovery/PrivacyRequestsWorkbench.tsx) 的 `RequestDetail` 依 [PrivacyView.allowed_actions](../../../apps/admin/src/features/recovery/privacyApi.ts)、角色與原案顯示按鈕。既有 [create_privacy_router](../../../apps/api/src/modules/recovery/privacy_http.py) 直接回傳 [PrivacyRequests.view](../../../apps/api/src/modules/recovery/privacy.py)。本次只改核心、[新增專項](test_ux5_privacy_actions.py)、[HTTP 提案](../../../database/proposals/ux-v5/ops/privacy-http-contract.md)、[工作頁測試](ux5-privacy-workbench.test.mjs) 與本文件。
- [UC-21-E 原稿](../../../docs/ux-v5/text/UC_21.txt#L216)、[API 授權](../../../docs/09-api-events.md#L41) 與 [職責分離](../../../docs/11-security-rbac.md#L7) 對應已認證 Principal、[PrivacyAccess、PrivacyOriginals、PrivacyReceipts](../../../apps/api/src/modules/recovery/privacy_ports.py)。只有 `execute` 使用既有內部能力。讀取沿用同一份 Original，不寫回動作、不增角色、事件或資料欄位。無 migration。

## 反例

基準核心搭配重現提交 `252e58306b098de1d79fe5ac2edc09fe005a7366`。原案本人與範圍未驗，受理後 GET 200，承辦應可重查補正，但取 `view["allowed_actions"]` 發生 KeyError。下方專項命令於該提交只有此例，0 通過、1 失敗、0 略過，退出 1。修正 `aeca85547e1a7a98fee40e0d471ebfec2a63202f` 後同例 1 通過、0 失敗、0 略過，退出 0。舊版工作頁實跑另見下節。

## 驗收對照

下列案例都經由 [Http](test_ux5_privacy_http.py) 的 FastAPI TestClient、SyntheticAuthenticator 和隔離 router。沿用 [Scenario](test_ux5_privacy_requests.py) 的合成權限、原件、回執與提案事件目錄。授權、狀態轉移、CAS、冪等與寫入均走實際核心、CommandBus、InMemoryAtomicStore。拒絕命令保留既有拒絕稽核。

| 觸發與驗收 | 核心位置與專項案例 | 實際結果與限制 |
|---|---|---|
| N01、E01 受理後缺欄 | `_read`、`view`、`_allowed_actions`，`incomplete_intake` | 修前如上。修後承辦只有 refresh，評估及核決為空陣列。來源補齊仍須明示重查，原受理時間不變。 |
| 現行角色與逐案授權 | `_authorize`、`_original`，`each_action`、`view_revoked`、`tenant_subject` | 單獨撤 process 或 refresh 不影響另一項。同版換角色重算，停權、讀取中撤權與跨租戶無權回 403。錯租戶原件、原案換人回 404。 |
| 異人核定與來源變更 | `_assessment_material`、`_approval_plan`、`_current_plan`、`_dispatch_plan`，`same_person`、`missing_material`、`source_drift` | 兼任者只能評估自己的方案，硬送核決回 403。本人證據、通路、回覆、更正、政策或副本不明均拒絕。來源改版後失去舊核決、處置或回覆能力，提交回 412。更新後舊目標 409，舊 If-Match 412。 |
| E02 原操作與退回 | `_require_unprocessed`、`_pending_operation`、`_lookup`，`pending_copy`、`returned_reply` | 混合已確認與待查副本、失敗、逾時、未知或已寄出皆只列 lookup。已終結原操作拒查。退回同文不得重核，換通路重核後僅可回覆，保留一筆處置與兩筆不同回覆。 |
| 讀取無副作用 | `read`、`snapshot`、`pending_copy` | 每個受測 GET 前後比對完整 aggregate、含拒絕的 audit、outbox、回執呼叫清單。待查 GET 另包裝追蹤實際方法，來源只讀一次，bus.execute 零次。整例 7 次回執查詢均為明示 POST。 |
| 命令不信任能力或舊回執 | `execute`、`_handle`、`_transition`，`each_action`、`same_person`、`pending_copy` | POST 帶 allowed_actions 回 422。撤權後含同鍵重播皆 403。合法重播不重做、不再查 provider，舊 processing 回執不覆蓋現況 reply_ready。 |
| UC-14 客服隔離 | `case_view`、`_customer_result`，`service_projection` | 客服查內部原案 403。對待查與送達後的 /case 都比較完整回應，只有狀態、時間與可見結果，無內部能力、識別或調查內容。 |
| 舊版缺欄 | [legacy GET](ux5-privacy-workbench.test.mjs#L236)、`RequestDetail` | 僅在成功 GET 的傳輸邊界刪除 `allowed_actions`，保留 ETag。取消受理零請求，確認受理只送一筆 v0 命令。待補正僅供查閱，重查仍無操作按鈕，無額外命令或副作用。 |
| 原生能力與回執恢復 | [core GET](ux5-privacy-workbench.test.mjs#L269)、`load`、`getPrivacy`、`submit` | 不覆寫能力。補正保留受理時間，兼任評估人看不到核准，換人後可核准同一版摘要。待處置回執時不能回覆。回覆結果未知時重開原案不自動查證或重送。明示查同一操作直到送達，終態沒有可用動作。 |
| 回歸、獨審與 CI | 下表與舊 CI 原始日誌 | 工作頁錯誤假設已移除。保留獨立的矛盾能力案例，確認即使工作頁收到過寬能力，同人送核決仍遭拒。新候選的獨審、同 SHA 必要 CI 與合併由候選流程另記。 |

## 驗證命令與版本

本輪接回已推送的 `12454028d3ac874ae4583483e5f920015da0a55a`，`git fetch origin` 後 `git merge-base origin/dev HEAD` 仍是 `84561a0df8bc2d6a5db201770eaf2c070e7fd797`。原工作樹只有既有的 `apps/admin/node_modules` 連結未追蹤。已核對單一 Codex worker、解除阻塞與接手事件，Supervisor 增列工作頁測試後才修改。本輪程式與測試 head `a1205ddf627559ef2aeb0f767389eb5f3c480db4`，相對接回提交只改工作頁測試。其後只更新本驗收文件。完整候選 SHA 見 PR #221 與本任務 handoff 的 `CANDIDATE_SHA`。

下表為本輪重跑結果，與前次 `ef7cf5b2216f6efafd704f73e6df4b9a3a715db4` 一致。Python 3.12.3、pytest 9.2.0。完整回歸已包含三個專項，數量不加總。使用 TestClient 的檢查各有一則 Starlette 的 httpx 棄用警告。

```bash
export LONGHAO_DECISION_SQLITE_PATH=':memory:' PYTHONPATH=.:apps/api/src
python3 -m pytest -q tests/modules/recovery/test_ux5_privacy_requests.py --tb=short
python3 -m pytest -q tests/modules/recovery/test_ux5_privacy_http.py --tb=short
python3 -m pytest -q tests/modules/recovery/test_ux5_privacy_actions.py --tb=short
python3 -m pytest -q tests/modules/recovery qa/test_ux_v4_recovery.py --tb=short
```

| 檢查 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| 個資核心 | 41 | 0 | 0 | 0 |
| HTTP | 40 | 0 | 0 | 0 |
| 能力 | 15 | 0 | 0 | 0 |
| recovery 加既有 QA | 156 | 0 | 0 | 0 |

## 工作頁失敗定位與回歸

[原先的探針與結果](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/12454028d3ac874ae4583483e5f920015da0a55a/tests/modules/recovery/ux5-privacy-actions.md) 保留工作頁在基準缺欄、核心改版後的失敗與傳輸邊界試驗。本輪將兩種情境納入正式測試檔，移除「原生 GET 必然缺欄」的假設。未變更管理端、共享 App、正式設定或外部專案。

### 舊 CI 與本機反例

[CI 50113396599 attempt 1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50113396599/attempts/1) 對應接回提交。資料庫及契約文件兩個 job 成功。[ux5-uat 原始日誌](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50113396599/job/154516062489) 的 TAP 共 1,059 例，1,058 通過、1 失敗、0 略過，退出 1。唯一失敗 #998 `raw DEV-5 intake` 在 [原第 246 行](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/12454028d3ac874ae4583483e5f920015da0a55a/tests/modules/recovery/ux5-privacy-workbench.test.mjs#L246) 等待缺欄警示逾時。該 GET 已回傳 `["refresh"]`，工作頁可重查補正，故不會出現缺欄警示。以下 `field_check` 為本次唯讀查核使用的 shell 函式，依 attempt 核對 job、SHA、失敗位置及 TAP 統計。

```bash
field_check() {
  gh api "repos/{owner}/{repo}/actions/runs/$1/attempts/$2/jobs" --jq '.jobs[] | [.id,.run_attempt,.head_sha,.name,.status,.conclusion,([.steps[]|select(.conclusion=="failure")|.name])]';
  gh api --allow-escape-sequences "repos/{owner}/{repo}/actions/jobs/$3/logs" | grep -E 'Z (not ok |# (pass|fail|skipped|tests|todo|cancelled) [0-9]|##\[error\])|ux5-privacy-workbench.test.mjs:|Timed out waiting for';
}
field_check 50113396599 1 154516062489
```

### 管理端與測試指令

Node 22.23.5、npm 10.9.9。在 `git archive` 副本安裝相依，先建置並重現接回提交的失敗，再覆入程式與測試 head、重建並重跑。兩次建置都退出 0，Vite 提示既有 JS 超過 500 kB。新舊核心對照使用同一份管理端建置，`git diff --exit-code 84561a0 a1205dd -- apps/admin` 退出 0。對照組只在基準封存副本覆入新測試。聚焦命令僅適用於新測試檔。

```bash
export LONGHAO_DECISION_SQLITE_PATH=':memory:'
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund
npm run build --prefix apps/admin
node --test --test-name-pattern='legacy GET|core GET' tests/modules/recovery/ux5-privacy-workbench.test.mjs
node --test tests/modules/recovery/ux5-privacy-workbench.test.mjs
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs
```

| 版本與檢查 | 通過 | 失敗 | 略過 | 退出碼 |
|---|---:|---:|---:|---:|
| 接回提交 `12454028` 原工作頁全檔，同一行失敗 | 21 | 1 | 0 | 1 |
| 基準 `84561a0` 搭配新測試兩例，缺欄通過，原生流程在[重查補正](ux5-privacy-workbench.test.mjs#L279)逾時 | 1 | 1 | 0 | 1 |
| 程式與測試 head `a1205dd` 兩例 | 2 | 0 | 0 | 0 |
| 同版工作頁全檔 | 23 | 0 | 0 | 0 |
| 同版 [CI Node/DOM 範圍](../../../.github/workflows/ci.yml#L124)，含工作頁 | 1,060 | 0 | 0 | 0 |

工作頁用 jsdom 掛載管理端建置產物，透過合成登入、舊清單和行程內 TestClient 讀寫。原生案例從受理到送達，逐筆核對 9 次 POST 的身分與本文、原案版本 v9、9 筆稽核、9 筆事件。只有兩個操作，處置查一次，安全回覆的兩次查證都指向同一操作。健康檢查、身分、原件及回執為合成資料。

## 交接與保留驗收

以 `git log origin/dev..HEAD` 核對逐筆來源作者、提交者與尾註。Git 名稱沿用儲存庫預設 Claude2，任務提交均標記 `LLM-Agent: codex`、`Task-ID: UX5-OPS-DEV-7`、`Reviewer: Antigravity2`。原生 owner 為 Codex，Antigravity2 未參與撰寫。Supervisor release 的 `validate_task_eligibility` 與 `task_is_dispatch_eligible_for_agent` 核對兩角色資格通過。最終 PR head、原生 handoff、新一輪 CI、獨審結論及合併版本分開核對，舊 CI 不抵新候選驗收。

正式路由、OpenAPI、RBAC、事件登錄、持久化及 RLS 未變。正式事件目錄仍拒絕寫入，見既有 HTTP 回滾例。OPS-02 待核，沒有執行銷毀。未啟動服務、Docker Compose 或真實供應商。Windows 畫面、UC-14 接回、跨登入恢復、真實副本與安全交付及母卡完整驗收待辦。
