# UX5-OPS-DEV-16 個資請求 HTTP 邊界驗證

本卡接回 [UX5-OPS](../../../project/ux-v5-workpackets/UX5-OPS.md) 的 UC-21-E、S21.3 個資請求模式。W04 採用本次查閱與處置入口，W01、W02 沿用原鍵查回執。母卡、既有候選及外部驗收保留。

## 核對起點

- 工作分支 `codex/ux5-ops-dev-16`，同步後的 `origin/dev` 為 `5e8ae9e194081ef5611cfbf66610d3d22df4d9b5`。起始無本卡遠端分支、PR、候選或退修。僅 Codex 實作，Antigravity2 唯讀獨審。
- 對照 `git log --grep=UX5-OPS-DEV origin/dev`、十五份 `tests/modules/recovery/ux5-*.md`、遠端分支及 open PR。DEV 至 DEV-3 處理原命令、CRM 與人員還原（#146、#154、#162）。DEV-4 至 DEV-7 分別是[核心](ux5-privacy-requests.md)、[HTTP](ux5-privacy-http.md)、[工作頁](ux5-privacy-workbench.md)及[可用動作](ux5-privacy-actions.md)（#175、#205、#220、#221）。DEV-8、11、12、13 是供應商（#225、#236、#241、#251），DEV-9、10、14、15 是資安事件（#229、#232、#254、#259）。
- 基準只有 #205 改過此 adapter。對 `git for-each-ref refs/remotes/origin` 的每一個 ref 執行 `git ls-tree`，當時有該檔的 45 個 ref 均為 DEV-5 blob `78d0776b909e274254d847589a51f27b11be6f1e`，含 #208 的 head。未見其他候選補齊本卡缺口。
- [UC-21-E 原稿](../../../docs/ux-v5/text/UC_21.txt#L216)、[HTTP 提案](../../../database/proposals/ux-v5/ops/privacy-http-contract.md)、[privacyApi.ts](../../../apps/admin/src/features/recovery/privacyApi.ts) 的 `getPrivacy`、`sendPrivacy` 對應無查詢參數的查閱及 JSON 命令。參照同模組 [security_incident_http.py](../../../apps/api/src/modules/recovery/security_incident_http.py) 及 [vendor_http.py](../../../apps/api/src/modules/recovery/vendor_http.py) 的控制，僅修改 [privacy_http.py](../../../apps/api/src/modules/recovery/privacy_http.py)。[PrivacyRequests](../../../apps/api/src/modules/recovery/privacy.py) 的 `_original`、`_read`、`execute` 仍負責現行授權、原件歸屬及重播。

## 修復與驗收

[專項](test_ux5_privacy_http_boundaries.py) 沿用 [Http](test_ux5_privacy_http.py) 與 [Scenario](test_ux5_privacy_requests.py)。只用行程內 TestClient、合成身分、原件、授權與回執來源、暫存提案事件目錄。實跑 SyntheticAuthenticator、PrivacyRequests、CommandBus 和 InMemoryAtomicStore。

| 觸發情境／驗收 | 程式與案例 | 舊版 → 修正版與證據 |
|---|---|---|
| 前置欄位、認證與歧義格式 | `context`、`_headers`，`duplicate_header`、`invalid_preconditions`、`reads_reject`、`only_json` | A、B。舊版重複標頭仍受理至 v1。新版本拒絕重複或合併的認證 401、自帶租戶 400，命令缺 If-Match 或 Idempotency-Key 回 428，重複、合併、格式錯誤回 422，未讀本文。雙引號包住的 0、18 位版本、8 與 128 字元鍵保留。查詢參數、缺少或多個媒體型別及非 UTF-8 JSON 拒絕。 |
| 唯一解析路徑 | `_payload`、`_unique_fields`、`ActionInput`，`duplicate_action`、`approval_cannot_select`、`duplicate_operation` | A、B。舊版可取最後的動作、核定目標或查詢識別，查原操作可推進至 v5。現以 UTF-8 解碼一次，JSON 解碼時拒絕重名含跳脫等價鍵，再經 strict、extra forbid 與動作欄位集合檢查。多餘欄位、顯式 null、布林或浮點版次均回 422，不再嘗試其他解析方式。 |
| 串流與中斷 | `_payload`，`fragmented_post`、`overflow_stops`、`exact_limit`、`disconnect_with_a_complete_json_prefix` | A、B。TestClient 外層只提供分段 ASGI 訊息，保留真正的 Request 與 middleware。舊版超量回 422 前讀完尾段。新版依實收位元組累加，單段或累積至 1,025 即拒絕且不讀下一段。1,024 的最後一個位元組可為右大括號。收到完整 JSON 但尚未結束即斷線，兩版都未處置，同鍵重試和重播合計一筆處置。 |
| 保存控制與原回執 | `_response`，`privacy_success_is_never_stored`、`ambiguous_retry` | A、B。舊版四種成功回應皆缺 Cache-Control。新版原案、客服投影、首次命令與重播皆為 no-store。原案與命令保留各自版本的 ETag，客服投影無 ETag，命令首次／重播保留 false／true。已存在回執時夾第二把鍵也會拒絕，之後原鍵仍回 v5，只查一次合成回執。 |
| 拒絕無業務增量 | `no_dispatch`、`Http.effects` | B、C。在 HTTP 邊界拒絕時以 wraps 觀察真正的 execute、view、case_view、allowed、read、lookup，均未呼叫。逐案比對所有租戶的 aggregate、命令收據、audit、outbox、provider 呼叫。核心拒權仍可寫 denied audit，合法進入核心才發現回執不符的案例保留原查詢紀錄。 |
| 原流程與權限 | `full_flow`、`supplement_then_refresh`、`approval_by_another_person_only`、`revoked_authority`、`replay_requires`、`unknown_outcome` | C、D。receive、refresh、assess、approve、process、reply、lookup 全數涵蓋。異人核決、撤權、跨租戶、來源漂移、原版本同鍵重播、外部未知與退回重核通過。正式事件缺約仍回 500 且交易回滾。 |
| 獨立審查及必要 CI | PR head 與 Supervisor 同代 handoff | 待 Antigravity2 唯讀核對與 GitHub bus 收錄同 SHA 的 CI 及後續 merge。不得沿用較早版本的結果。 |

本次隔離提案採單一 `application/json`，可帶 UTF-8 charset。核定版次採供應商 adapter 的 1 至 18 位正整數限制，摘要依核心產生的 64 位小寫十六進位，查詢只收原操作的標準 UUID 字串。上述收緊僅在本地 adapter，未變更正式 OpenAPI。命令本文缺值或格式錯誤回 422，格式合法但已過期的核定目標仍由核心判定。

## 執行版本與命令

Python 3.12.3、pytest 9.2.0、FastAPI 0.165.0、Starlette 1.10.0、httpx 0.28.1、Node 22.23.5、npm 10.9.9。程式與測試 head `1abf4020495343c2a424b0a70553f53a89b0478a`，adapter blob `71e0d3d7579acca4ee951ac43d78a04dd9dc7d71`。其後僅補本文，完整候選以 PR head 與 handoff 的 `CANDIDATE_SHA` 為準。

A 為開發期間直接在下表各提交執行的對照。B 在同一份程式與測試封存副本只換 adapter，避免重置工作樹。C 在程式與測試 head 執行。D 使用 B 已還原的副本，複製預置相依，避免寫入共用 node_modules 連結。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=':memory:'
base=5e8ae9e194081ef5611cfbf66610d3d22df4d9b5
tested=1abf4020495343c2a424b0a70553f53a89b0478a
adapter=apps/api/src/modules/recovery/privacy_http.py
suite=tests/modules/recovery
probe() {
  python3 -m pytest -q --tb=short "$suite/test_ux5_privacy_http_boundaries.py" \
    "$suite/test_ux5_privacy_http.py" -k 'boundaries or never_stored' "$@"
}
# A
probe
# B
tmp=$(mktemp -d)
git archive "$tested" | tar -x -C "$tmp"
git show "$base:$adapter" > "$tmp/$adapter"
(cd "$tmp" && PYTHONDONTWRITEBYTECODE=1 probe --tb=no)  # 舊版預期退出 1
git archive "$tested" "$adapter" | tar -x -C "$tmp"
(cd "$tmp" && probe --tb=no)
# C
python3 -m pytest -q --tb=short "$suite/test_ux5_privacy_http_boundaries.py"
python3 -m pytest -q --tb=short "$suite"/test_ux5_privacy_*.py
python3 -m pytest -q --tb=short "$suite" qa/test_ux_v4_recovery.py
# D
cp -a "$(realpath apps/admin/node_modules)" "$tmp/apps/admin/node_modules"
(cd "$tmp" && npm run build --prefix apps/admin && node --test "$suite/ux5-privacy-workbench.test.mjs")
```

| 檢查與版本 | 通過 | 失敗 | 略過 | 未選 | 退出碼 |
|---|---:|---:|---:|---:|---:|
| A 最小反例 `0dae4ea8d47d4cb1ce4c60314f766ff33f0b88d5`，舊版 | 2 | 16 | 0 | 40 | 1 |
| A 擴充 `d79a8b29f64c1240ea1b3af417c057d88b0f63b4`，舊版，加 `--tb=no` | 37 | 33 | 0 | 40 | 1 |
| A 相同擴充案例 `d9603f78697ddcb1725631bb0c6d82f3ee43b35a`，修正版 | 70 | 0 | 0 | 40 | 0 |
| B 最終測試搭配基準 adapter | 37 | 36 | 0 | 40 | 1 |
| B 最終測試搭配修正 adapter | 73 | 0 | 0 | 40 | 0 |
| C 邊界專項 | 69 | 0 | 0 | 0 | 0 |
| C 全部 privacy 核心、HTTP、可用動作及邊界 | 169 | 0 | 0 | 0 | 0 |
| C recovery 及既有 UX4 QA，130.60 秒 | 642 | 0 | 0 | 0 | 0 |
| D 個資工作頁，0 取消、0 待辦 | 23 | 0 | 0 | 0 | 0 |

C 三組相互包含，不加總。TestClient 有一則 httpx 棄用警告。D 建置退出 0，Vite 提示壓縮後的 JS 超過 500 kB。既有 jsdom 測試涵蓋未接線阻擋、補正、授權變更、回應遺失、重播與退回重核。無 UI 修改或新截圖，未啟動伺服器或瀏覽器。

程式與測試 head 下列檢查各退出 0。契約含 14 模組、240 操作、407 schema、64 事件、447 正例與 475 反例。文件含 224 驗收例及 182 追蹤列，公開庫定向檢查 1,701 檔。

```bash
python3 -B scripts/validate_contracts.py
python3 -B scripts/validate_docs.py
python3 -B scripts/check_public_repository.py
git diff --check "$base" HEAD
git diff --exit-code "$base" HEAD -- apps/admin api events database config apps/api/src/longhao_platform
git diff --check
```

## 仍由母卡驗收

未掛載個資路由至共享 App，未改權限、事件登錄、migration 或外部專案。正式路徑與契約、OPS-02、事件核准與消費端、持久化、RLS、跨登入與重啟、UC-14 原案、外部副本及安全交付、實機與營運驗收仍待母卡接回。未操作真實個資、通知、provider 或資料庫服務。
