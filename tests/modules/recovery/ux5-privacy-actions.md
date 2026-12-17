# UX5-OPS-DEV-7｜UC-21-E 原案可用動作

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 S21.3、W01、W02、W04。保留母卡原候選、正式接線、`operational_acceptance_sha` 和 `ux_v5_acceptance_report`。本輪首次實作，沒有前輪退修。此處記錄本庫隔離驗證，外部作業未啟動。

## 基準與實際呼叫端

- 分支 `codex/ux5-ops-dev-7`。指定工作樹原位於 `25935ac0972df5abb41a4a05fb4514b514a3db3f`。查無既有任務遠端分支、PR 或候選，`git fetch origin`、`git merge --ff-only origin/dev` 後基準為 `84561a0df8bc2d6a5db201770eaf2c070e7fd797`。對基準執行 `git merge-base --is-ancestor`，DEV-4 [#175](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/175) 合併 `11ea5b36e515422542270679ff5df2c6c2ecf603` 與 DEV-5 [#205](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/205) 合併 `25935ac0972df5abb41a4a05fb4514b514a3db3f` 均退出 0。
- DEV-6 原生 `show UX5-OPS-DEV-6` 為 done。候選、Antigravity2 核准及 [成功 CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/50102733243) 都是 `27d7f50ec97dca9829afebf42a4cb3908909574e`。收據的合併可達性原記 unknown。另查 [#220](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/220) 已合併至前述基準，`git fetch origin refs/pull/220/head` 取得同一候選，`git diff --exit-code` 比對實際合併所改五檔，退出 0。
- [工作頁](../../../apps/admin/src/features/recovery/PrivacyRequestsWorkbench.tsx) 的 `RequestDetail` 依 [PrivacyView.allowed_actions](../../../apps/admin/src/features/recovery/privacyApi.ts)、角色與原案顯示按鈕。既有 [create_privacy_router](../../../apps/api/src/modules/recovery/privacy_http.py) 直接回傳 [PrivacyRequests.view](../../../apps/api/src/modules/recovery/privacy.py)。本次只改核心、[新增專項](test_ux5_privacy_actions.py)、[HTTP 提案](../../../database/proposals/ux-v5/ops/privacy-http-contract.md) 與本文件。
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
| 回歸、獨審與 CI | 下表與工作頁反例 | 核心、HTTP 與 recovery 通過。工作頁原測試尚有一例與新契約衝突。獨審、同 SHA 必要 CI、合併由候選流程另記。 |

## 驗證命令與版本

程式與測試 head `ef7cf5b2216f6efafd704f73e6df4b9a3a715db4`。Python 3.12.3、pytest 9.2.0。完整回歸已包含三個專項，數量不加總。使用 TestClient 的檢查各有一則 Starlette 的 httpx 棄用警告。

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

## 工作頁相容性與未解項

在乾淨的 `git archive` 副本執行，未改工作樹既有的 node_modules 連結。Node 22.23.5，使用行程內 jsdom 和 TestClient，無監聽埠。基準執行下列安裝與建置皆退出 0，Vite 提示 JS 超過 500 kB。各次測試使用同一未變更的管理端建置，覆入對應提交的封存檔。

```bash
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund
npm run build --prefix apps/admin
node --test --test-name-pattern='raw DEV-5 intake' tests/modules/recovery/ux5-privacy-workbench.test.mjs
node --test tests/modules/recovery/ux5-privacy-workbench.test.mjs
```

- 基準的第 4 例 1 通過、0 失敗、0 略過，退出 0。它證實缺欄時承辦看到唯讀警示，不能重查補正。
- `aeca85547e1a7a98fee40e0d471ebfec2a63202f` 完整工作頁測試 21 通過、1 失敗、0 略過，退出 1。唯一失敗在 [第 4 例第 246 行](ux5-privacy-workbench.test.mjs#L246)。測試直接使用當前 GET，等待「伺服器未提供個案操作權限」。現行後端已對有權承辦回傳 `["refresh"]`，工作頁正確顯示重查補正。[CI 的 DOM 步驟](../../../.github/workflows/ci.yml#L124) 會跑此檔。
- `ef7cf5b2216f6efafd704f73e6df4b9a3a715db4` 透過 stdin 附加下列探針，不注入能力，1 通過、0 失敗、0 略過，退出 0。初次探針在標題查找「結果未知」逾時，改查操作列後通過。核對 9 次 POST、9 筆稽核、9 筆事件，回覆兩次查證都用同一操作。
- `f6c6b70d082b659c969a563d7a6888ec0e53f5d0` 在記憶體試驗修正邊界。只在第 4 例以 `ui.transport.after` 從成功 GET 移除 `allowed_actions` 以模擬 DEV-5，保留原有唯讀斷言。附加相同探針跑全檔，23 通過、0 失敗、0 略過，退出 0。這個定位結果不列入原測試通過數。測試檔在四檔範圍外，已依 §0.7 提請 Supervisor 核對並增列，未改該檔或工作頁。

<details>
<summary>重跑直接採用伺服器能力的探針（從已建置的封存副本執行）</summary>

```bash
cd tests/modules/recovery
{ cat ux5-privacy-workbench.test.mjs; cat <<'JS'

test("DEV-7 scoped actions from unmodified isolated GET through the built S21.3", async t => {
  const ui = await scenario(t, "incomplete");
  ui.type();
  await ui.click("受理原案");
  await ui.detail("待補正");
  assert.ok(!ui.text().includes("伺服器未提供個案操作權限"));
  assert.match(ui.text(), /本人驗證、請求範圍/);
  assert.ok(ui.button("重查補正資料") && !ui.button("提交安全回覆"));
  const received = ui.find(".work-item dl").querySelectorAll("dd")[1].textContent;
  await fixture({ correct: true });
  await ui.click("重查補正資料");
  await ui.detail("待評估");
  assert.ok(ui.text().includes(received));
  await ui.switchTo("both");
  await ui.query();
  await ui.click("送核處置或回覆");
  await ui.detail("待異人核決");
  assert.ok(!ui.button("核准本版方案"));
  await ui.switchTo("checker");
  await ui.query();
  await ui.click("核准本版方案");
  await ui.detail("已核准");
  await ui.switchTo("owner");
  await ui.query();
  await ui.click("提交核准處置");
  await ui.detail("處置回執待查");
  assert.ok(!ui.button("提交安全回覆"));
  const op = await fixture({ observation: "confirmed" });
  await ui.click("查原操作回執 · " + op);
  await ui.detail("待安全回覆");
  await ui.click("提交安全回覆");
  await ui.detail("回覆回執待查");
  const reply = await fixture({ observation: "unknown" });
  await ui.click("查原操作回執 · " + reply);
  await until(() => ui.text().includes("安全回覆 · 結果未知"));
  assert.ok(!ui.button("提交安全回覆"));
  await fixture({ observation: "delivered" });
  await ui.click("查原操作回執 · " + reply);
  await ui.detail("安全回覆已送達");
  assert.deepEqual(ui.posts.map(p => JSON.parse(p.body).action),
      ["receive", "refresh", "assess", "approve", "process", "lookup", "reply", "lookup", "lookup"]);
  const effects = await fixture();
  assert.deepEqual(effects.lookups, [op, reply, reply]);
  assert.deepEqual([effects.version, effects.events, effects.audits], [9, 9, 9]);
});
JS
} | node --input-type=module --test-name-pattern='DEV-7 scoped actions'
```

</details>

## 交接與保留驗收

以 `git log` 逐筆核對，工作樹沿用儲存庫預設 Git 名稱 Claude2，任務提交均標記 `LLM-Agent: codex`。原生 owner 為 Codex，Antigravity2 未參與撰寫。Supervisor release 的 `validate_task_eligibility` 與 `task_is_dispatch_eligible_for_agent` 核對 owner、reviewer 成功，送審時仍需核對最終 SHA 與獨審資格。完整分支 head 由 PR 與原生狀態記錄，並與最終送審、CI checkout、合併版本分開核對。

正式路由、OpenAPI、RBAC、事件登錄、持久化及 RLS 未變。正式事件目錄仍拒絕寫入，見既有 HTTP 回滾例。OPS-02 待核，沒有執行銷毀。未啟動服務、Docker Compose 或真實供應商。Windows 畫面、UC-14 接回、跨登入恢復、真實副本與安全交付及母卡完整驗收待辦。
