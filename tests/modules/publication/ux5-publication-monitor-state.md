# UX5-DELIVERY-DEV-5｜發布清單過期與衝突時的操作限制

合併後接回 [UX5-DELIVERY W04](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 的 UC-08-C。此次只改 [PublicationMonitor](../../../apps/admin/src/features/publication/PublicationMonitor.tsx)、[DOM 專測](ux5-publication-monitor-state.test.mjs) 與本紀錄。清單路由為 `/publications`（UI-16），更正入口前往 `/publications/:id`（UI-17）。詳情頁的 [DEV-4 證據](ux5-correction-state.md) 對應 [#245](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/245)，獨審候選 `d2fb8dfa4e181d4e1ce416e6a3eb3e5712c6f20e`。

## 版本與責任

- 隔離分支 `codex/ux5-delivery-dev-5` 開工時已同步 `origin/dev`，基準 B 為 `9df8aa97e64e7d64be086e1c957314281a0cb559`。診斷版 `848e0e3baa067b5a76df39090d689dec351228a2` 與 B 的監控元件 Git blob 相同。開工時無同名遠端分支、PR、候選或退修。後續 dev 的 `3e5d142a60992aafcd57a9f8aa08c227be7c2116` 僅改 audit。
- Supervisor 的任務、執行中 worker、容量與寫入範圍核對時，Codex 含本卡使用 2/3 開發槽，其他在寫或在審卡未占用這三檔。Antigravity2 僅獨審。母卡及其候選不變，未納入訂閱草稿。
- 修前最小反例 R1 為 `9182b80e1f97119c5887dbe10f223fc1ab9abea9`，完整反例 R2 為 `9d18dc407c0e53fc10566b3f969b2edbbbe866e1`，兩版產品均為 B。修後元件與專測 H 為 `31fca7e786fdf5c9b99c7164dd5ca313a3d567b9`。其後只新增本紀錄。完整候選 SHA 記於 PR 與 Supervisor `CANDIDATE_SHA`，獨審、CI、合併各自核對。

## 逐項驗證

Vite 編譯正式 M08 匯出，jsdom 反覆渲染同一個 React 元件。父層提供合成清單、狀態及回呼，412、503 經 [failedState](../../../apps/admin/src/features/publication/viewState.ts) 轉換。DOM 編號依 R2 與 H 的測試順序。

| 觸發與驗收 | 修改位置與依據 | 實際修前 → 修後 | 證據及限制 |
| --- | --- | --- | --- |
| ready 轉 stale 或 conflict，舊列仍有兩項權限 | `isReady` 與逐列 `canWithdraw`、`canCorrect` 同時決定 disabled 及是否掛載 onClick | R1、R2 每個狀態兩鍵皆啟用，撤回與更正各 2 次。H 兩鍵停用，兩回呼各 0 次 | DOM 1、5，每鍵各一次 `.click()` 及冒泡 `MouseEvent("click")` |
| 保留原件與唯讀導覽 | 簽署與受眾快照明細、報告與交付按鈕 | R2 未列發布版本號。H 展開可見 v3、報告版本、簽署、快照 ID、規則、摘要、符合 17 人與停止 2 人。報告傳報告版本 ID，交付傳發布 ID，各一次 | DOM 2、6、9，缺少選用的交付回呼時隱藏該入口 |
| 過期或衝突可重讀，含空快照 | `aside` 與 ready 空清單判斷 | R2 過期無重讀，空快照直接返回。H 可按「重新載入」或「重載並比較」，只呼叫 `onReload` | DOM 2、4、6、8 |
| 重讀失敗、再衝突、撤權及恢復 | loading、error、conflict 與最新列的 `allowed_actions` | R2 過期無入口，衝突仍觸發兩種操作。H 載入及 503 無操作列，顯示錯誤與追蹤碼後可重試。連續衝突 v5、v6 與 ready 撤權時零回呼。重讀取得 v7、19 人後沒有自動操作，點擊才各傳新版一次 | DOM 3、7，父層回應採合成狀態 |
| 合法 ready 與其他狀態 | 每列各自檢查動作，拒絕、處理中及空結果提前返回 | R2 與 H 均按列只允許各自授權的動作，無權、處理中、空結果不洩漏舊列 | DOM 9、10 |
| 完整候選獨審與必要 CI | PR、candidate lifecycle | 交審時待 Antigravity2 與 GitHub 驗證 | 本機不代核准或合併 |

## 重跑與結果

Node 22.23.5、npm 10.9.9、React 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。倉庫未提交 admin lockfile。只解除隔離工作樹原有的 `apps/admin/node_modules` 共用連結，依 [package.json](../../../apps/admin/package.json) 精確版本執行 `npm install --prefix apps/admin --offline --ignore-scripts --no-audit --no-fund --package-lock=false` 與 `npm ls --prefix apps/admin --depth=0`，均退出 0。未改共用相依或 lockfile。

| 工作樹根目錄指令 | 版本 | 退出碼 | 通過 / 總數 | 失敗 | 略過 |
| --- | --- | ---: | ---: | ---: | ---: |
| `node --test tests/modules/publication/ux5-publication-monitor-state.test.mjs` | R1 | 1 | 0/2 | 2 | 0 |
| 同上 | R2 | 1 | 2/10 | 8 | 0 |
| 同上 | H | 0 | 10/10 | 0 | 0 |
| `node --test tests/modules/publication/ux5-correction-state.test.mjs` | H | 0 | 11/11 | 0 | 0 |
| `node --test --test-concurrency=1 tests/modules/legendflow_delivery/ux5-partial-recovery.test.mjs tests/modules/legendflow_delivery/ux5-document-reload-recovery.test.mjs` | H | 0 | 27/27 | 0 | 0 |
| `python3 -m pytest -q -rs tests/modules/publication` | H | 0 | 49/49 | 0 | 0 |
| `npm run typecheck --prefix apps/admin`、`npm run build --prefix apps/admin` | H | 各 0 | 2/2 指令 | 0 | 0 |
| `git diff --check 9df8aa97e64e7d64be086e1c957314281a0cb559..HEAD` | H | 0 | 1/1 指令 | 0 | 0 |
| 下方 M08 控制器檢查 | H | 0 | 10/10 回應 | 0 | 0 |
| 下方原版 delivery.mjs | B、H | 各 1 | 各 0/1 腳本 | 各 1 | 0，後段未執行 |

pytest 有一則 Starlette TestClient 棄用警告。建置時 Vite 提醒壓縮後主 JavaScript 超過 500 kB。

### 既有 delivery.mjs 失敗

```sh
npm exec --offline --yes --package=tsx@4.23.16 -- tsx --tsconfig apps/admin/tsconfig.app.json apps/admin/tests/delivery.mjs
```

B、H 均在 [第 64 行](../../../apps/admin/tests/delivery.mjs#L64) 等待「查詢供應商並對帳」啟用時失敗。原 fixture 缺 human 操作者類型與 ID、租戶及內容摘要，[deliveryClient、validTarget、recoveryAction](../../../apps/admin/src/features/legendflow_delivery/api.ts) 維持唯讀。後段更正流程未執行。保留原檔與失敗結果，未補 fixture。

## 伺服器與接回範圍

[PublicationScreen](../../../apps/admin/src/screens/research.tsx) 仍由 `reloadList` 查詢清單，撤回依原列版本確認，更正開啟原發布 ID。清單 [ViewState](../../../apps/admin/src/features/publication/types.ts) 的衝突版本未指定哪一列，整頁阻擋至父層重讀成功，再用各列新權限。報告按鈕仍導向 SignScreen，本卡只驗證導覽參數。

[FetchM08Api](../../../apps/admin/src/features/publication/api.ts) 沿用 [OpenAPI](../../../api/openapi.yaml) 的 If-Match 與 Idempotency-Key。[M08Controller](../../../apps/api/src/modules/publication/http.py) 解析強 ETag，[PublicationService](../../../apps/api/src/modules/publication/service.py) 的 `_publication_actions` 按狀態和角色提供動作。撤回限 analyst_reviewer 或 compliance_supervisor，更正限 analyst_reviewer。命令各自經 `_authorize`、租戶內 `_stored_publication` 與 `_cas`，對應 [publication.publication](../../../database/migrations/0001_domains.sql) 的租戶與 ID 複合主鍵及正整數版本。未改 props、呼叫端、API、事件、授權或資料結構，無 migration、回填或新增正式設定。

<details>
<summary>控制器重跑指令與合成邊界</summary>

沿用 M08 測試的記憶體 repository、合成身分及假供應商。兩命令各驗證無權 403、缺版本 428、版本不符 412（目前 v1）、有效 v1 成功 200（回 v2）、同鍵重播 200。各僅增加一筆 outbox。正式控制器與服務直接執行，未啟動 HTTP 伺服器。

```sh
PYTHONPATH=tests/modules/publication:apps/api/src:. python3 - <<'PY'
import conftest as f
import test_uat as u
from modules.publication.http import M08Controller

for op in ("withdraw_publication", "link_publication_correction"):
    env = f.m08.__wrapped__()
    service = env["service"]
    api = M08Controller(service)
    analyst, reviewer = f.analyst.__wrapped__(), f.analyst_reviewer.__wrapped__()
    ids = []
    for i, (report, signature) in enumerate([(u.REPORT_A, u.SIGNATURE_A), (u.REPORT_B, u.SIGNATURE_B)]):
        series = f.create_series(service, analyst, f"series-check-{i}", strategy=f"momentum-core-v{i+1}").data
        version = service.create_recommendation_version(analyst, series["id"], f.version_body(report),
            expected_version=1, idempotency_key=f"version-check-{i}").data
        u._publish(env, series["id"], version["id"], report, signature)
        ids.append(env["repository"].snapshot().publications_by_version[(f.TENANT, version["id"])])
    body = (dict(reason_code="recall", evidence_asset_id=f.EVIDENCE_WITHDRAW,
                 notify_recipients=True, notice_template_version="notice-v1")
            if op == "withdraw_publication" else
            dict(reason_code="correction", replacement_publication_id=ids[1], replacement_report_version_id=u.REPORT_B))
    before = len(env["repository"].snapshot().outbox)
    for actor, tag, status in [(analyst, '"1"', 403), (reviewer, None, 428), (reviewer, '"2"', 412),
                               (reviewer, '"1"', 200), (reviewer, '"1"', 200)]:
        headers = {"Idempotency-Key": f"monitor-{status}"}
        if tag:
            headers["If-Match"] = tag
        result = api.handle(op, actor, body=body, path={"publication_id": ids[0]}, headers=headers)
        assert result.status == status, result
        if status == 412:
            assert result.body["current_version"] == 1
        if status == 200:
            assert result.headers["ETag"] == '"2"'
        print(op, status, result.headers.get("Idempotency-Replayed"))
    assert result.headers["Idempotency-Replayed"] == "true"
    assert len(env["repository"].snapshot().outbox) == before + 1
PY
```

</details>

[母卡 W04](../../../project/ux-v5-workpackets/UX5-DELIVERY.md) 仍須處理 SignScreen、POST 412 接線與整體流程。現有 `research.tsx` 將命令錯誤交給 ActionError，清單讀取失敗也未傳前值。完整修訂與簽署、歷史連結與私密隔離、通知回執、實機與外部驗收保留。此處沒有啟動瀏覽器、開發伺服器、Compose、PostgreSQL 或任何正式供應商，未發送通知。
