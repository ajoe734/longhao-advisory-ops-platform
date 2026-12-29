# UX4-UAT 原型導覽 231 項收證與核驗器

任務 `UX4-UAT-DEV-9`，成果接回原卡 `UX4-UAT`。**本工具完成不代表原卡 `UX4-UAT` 或 Figma 原型導覽驗收通過。** 原卡 `UX4-UAT` 的兩項正式驗收（`operational_acceptance_sha`、`ux_v4_acceptance_report`）全部維持 `pending`。

## 固定版本與安全邊界

| 項目 | 值 |
| --- | --- |
| 工具基準／PR #120 候選 `C` | `6d0f8743eeb086827dec7559f3f8f829a19edeec`（`refs/pull/120/head`） |
| 受測產品合併版 `M` | `7253c90065bbc2c5591360c4e25bb14255fe3efa`（PR `#120`） |
| 執行器版本 `runner_sha` | 與 `C`/`M` 分列，由每次執行獨立寫入 `prototype-receipt.json` 與 `prototype.json` |
| 原型檔案與參考 | `GSwi3e3SsSYtPKmw8ISYVe`（`0931ca7e4a5a62f2fe278617810eb6d373ec976d:docs/ux-v4/05-prototype-map-and-coverage.md`） |
| 收據格式 | `UX4-UAT-Prototype-Windows/1` |
| 權威清單 | 唯讀載入 `tests/e2e/ux4_uat/windows/coverage.json` 之 `UC-01.nav-index` 至 `UC-21.nav-10` 共 **231** 項（`prototype.mjs` 已修正 JS `Object.entries` 整數鍵排序缺陷，固定 `NAV_ORDER`） |
| 憑證與付費禁令 | 拒絕 `FIGMA_*`／`LONGHAO_*` 環境變數；不讀 cookie/token/憑證、不登入、不繞過驗證、不新增付費（強制記錄 `credentials_read: false`, `paid_action_attempted: false`） |
| Workflow 安全 | `permissions: contents: read`、限同庫 PR、全部 actions 固定完整 40 碼 SHA、不使用 secrets |

## §0.7 第五輪退修與 PR #625 接回

**實際 Figma 導覽仍待授權，231 項均不得算作瀏覽器通過。** 保留 [52033046144/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52033046144) 原件 `17946765188`，231 項 `not_run`，`browser_pass=false`。母卡、原候選、歷史退修和既有索引不變。

| 反例 | 修正 | 回歸判準 |
| --- | --- | --- |
| R5-4 在 `UC-01.nav-01` 只將來源或目的圖框 expected 改成 `UC-21:恢復`，先前仍可通過。 | `prototype.mjs` 以權威圖譜建立預期值，`run_prototype.py` 的 `_validate_item` 同時核對 expected、actual、動作、來源和目的節點、畫面與版本。 | `test_rejects_graph_action_node_version_and_dom_violations` 各自竄改來源、目的與節點，拒收不一致資料。對允許多個目的的入口仍須核對可接受的集合。 |
| 候選錯版或收據自報 runner。 | 由驗證者提供可信 `--runner-sha`，分列 C、M、runner，逐 ID 比對 21 組入口及每組十條導覽。 | 驗證失敗、無授權探測和離線模擬不能算作真實導覽。相同執行器的產品與原型批次接回 [390 項矩陣](../ux4-uat-remaining-windows/README.md)。 |

診斷版 `a74dacbaf0187e6f39ffcad17597b91809c1c213` 的 [52040713658/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52040713658) ZIP `17950216609`，SHA-256 `813b2741a1bae217804896b576ebbaf83b2e91d7184ca1bae78823f7085af7c2`，收據 `5c76ad1473c103b23831cd957d05b9a39135c4deae8fecf44678ce61532f784d`。無授權探測完成，0 通過、0 失敗、231 未執行。與同版產品批次及 DEV-7、DEV-8 對帳共 390 項，完整性退出 0。此紀錄不可替代新候選 CI 或 Claude 獨立審查。

在 `a6c6140c151de17209137c49ee809d4ee9c61771` 執行 `node --check tools/ux4-uat-prototype-windows/prototype.mjs` 及下方 Python 套件的七個無伺服器測試，均退出 0。本機依 VM 限制排除 `test_mock_cdp_authorized_wrong_dest_wrong_page_and_auth_gate`，該測試會開啟本地伺服器。兩個 workflow 自 `810aac77` 未變，僅同庫、內容唯讀、固定 action SHA，未使用 secrets。

診斷版 `033f3c0f2cce05cff2fc3dba8873e7ac0d3b2291` 的 [52046248949/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52046248949) 原件 `17951853148` 的 ZIP SHA-256 為 `1f328c11811bc566cc6736aee5961735a594cee8ed5c36ae22217d2cb618cbd4`，收據為 `fd1239e1e115b4805ceab4e45098248fab6f4e56722eed668f89a732f44b1726`。完整性驗證退出 0，嚴格驗證退出 1，231 項未執行。在 `092656a8` 以 `node --check tools/ux4-uat-prototype-windows/prototype.mjs` 檢查語法，並透過 Python unittest 執行 7 個無監聽測試，均退出 0。本機排除需要 CDP 測試伺服器的案例，留給受控 Windows workflow。原型工作階段、法遵核定與真實外部整合仍待母卡驗收。

診斷版 `2f1f0789e4bf00ab6e398bf6c650cd401cd99dff` 的 [52055339684/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52055339684) 通過 8 項測試。原件 `17954014814` 的 ZIP SHA-256 為 `c209f4c2dec61fb2087d93945f1c1f7ea85a48c4f8f45b01aea35b37190a7121`，主控台收據為 `436436ff044d2f1699f3fa830e4ed0f34b7fc111f7595677aff54c9f90cc53ac`。無登入探測有 231 個唯一 ID，均為未執行，0 張圖。完整性退出 0，嚴格檢查退出 1。同版產品收證中斷，此批不得與另一提交的產品原件合併。

診斷版 `707eaa67f18900bc9a515afeeea66286c02e995d` 的 [52063595947/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52063595947) 通過 8 項測試。原件 `17959262172` 的 ZIP SHA-256 為 `ac2ee184aca456dabde2721dfca63ffab767923dbaf3ed005b7025b64e490bd1`，主控台收據為 `69bdbee24070c2a3c5bb1bd234ba27056dd5acd7b2849cb76a6213c21953289c`。231 項未執行，0 張圖，完整性退出 0、嚴格核驗退出 1。四批對帳及反例見[產品紀錄](../ux4-uat-remaining-windows/README.md)。

## 本輪正式執行紀錄（Commit A 正式探測與 Commit B README-only 紀錄）

| 項目 | 結果 |
| --- | --- |
| 收證提交（Commit A） | `45050e6e6b992fed6f193c5e8b098b81ffcfdcc4` |
| Run／attempt | [52384395403](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52384395403)／1 |
| `run_id` | `ead91cc0-36fe-4f8e-9d7b-eefe2492e834` |
| 執行視窗 | `2026-12-28T20:59:53.637651+00:00` → `2026-12-28T20:59:55.818821+00:00`（job `2026-12-28T20:59:32Z`–`2026-12-28T21:00:00Z`） |
| 主控台 Prototype Receipt SHA-256 | `9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d` |
| `coverage.json` SHA-256 | `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497` |
| `prototype.json` SHA-256 | `bdd9d151513de6c0236623018638df44eb245dfc7891af45fe04be1bfdc933a0` |
| 產物 | `ux4-uat-prototype-windows-52384395403-1`（ID `18088075720`，大小 `6459` bytes，ZIP SHA-256 `3f8386da4e28d9e8dea0fa0b75d8ec1e035d5d20c9b5ae11fff80f3868405101`） |
| 執行模式 | `unauthenticated_probe`（Windows `10.0.26100`、Edge `159.0.4402.55`、Python `3.12.10`、Node `v24.24.0`）。`credentials_read=false`、`paid_action_attempted=false`。 |
| 231 項結果統計 | **`passed: 0`、`failed: 0`、`not_run: 231`** |
| 離線核驗 | `run_prototype.py --verify "$OUT/proto/evidence" --sha256 9626d1f1995acf7cf2376b2e6134f533f053aae991a573a656e41db807b1058d --runner-sha 45050e6e6b992fed6f193c5e8b098b81ffcfdcc4 --allow-item-failures` 退出 `0`，加上 `--reject-not-run` 退出 `1`。 |

PR #710 承接 #625。本輪 Windows 上的 `unittest` 通過 8 項，含模擬 CDP。沒有既有授權分頁，231 項逐 ID 保留 `not_run`，`browser_pass=false`。產品與原型使用相同收證提交。詳見[四批對帳與執行指令](../ux4-uat-remaining-windows/README.md)。診斷版 `e6340166` 的 [52382567288/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52382567288) 未併入本輪。

> PR #625 收證版 `35590ada884139e06859fd22d9f25e4b53a522a9`，[52243415809/1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52243415809)，原件 `18029635361`，ZIP SHA-256 `8b861bf829ca5cf961e442d3d9378741b77a62c1252667644791e8e1a3fa75d9`，收據 `24be22f91d5174fbd80abd294b8c065e998bd953b7a12ac2ad9d7e654cb4f383`。231 項未執行。[原版紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/5c88199037c405112b275a96149f66ee17e675da/tools/ux4-uat-prototype-windows/README.md)。

> 歷史紀錄保留：前輪 `7609425b054e493fc772bde53f1accf359229322`（README-only `4ef1bcf81022c6799955121e7d40c85c62be453b`）Run [`52117868354`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52117868354)／1（產物 `17979483926`，`6462` bytes，ZIP SHA-256 `a8ca6010016623de97bbdf5e0b1bd26d98adffd79c048b45067fa2b6ef07545b`，`run_id` `35fdbb82-7652-4f5e-b163-c8fea3b94b4e`，收據 `e68375ea942a54a6d446cb17b22005ced46ba77699a7f2c28e7b7bdb039fcc7f`，`prototype.json` `56f78475b3d768fe8bdfdfc51244edf92834624abc0005c5271500a1368eb4c4`，`231 not_run`）；同 SHA `7609425b` 亦完成 `workflow_dispatch` Run [`52117866042`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52117866042)／1（產物 `17980247246`，`6460` bytes，ZIP SHA-256 `636b9165e629daacc61d9d3ce7d7e4c89cc528a089ebf0d29b0a1b687615925e`，`success`）；前輪 `6c7b9be8e22263d3b045683f8bf7c0c5b065d3f3`（Run [`52108078302`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52108078302)／1，產物 `17975729541`，`6462` bytes，ZIP SHA-256 `c0fbd0f6bb8a2a5fd504088e4bbfc6e2b7c6afec2564be9d9ffe22232f8a1f65`，收據 `bcfbf3f98bead6162361b1ef34a6acd790dfd84ce3a9b3ecf263b82e828fe406`，`231 not_run`；README-only `e8b9db7c`）；前輪 `4d7323fe1dff27e94b4bc9dff60ca22c20a150af`（Run [`52098270134`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52098270134)／1，產物 `17972298744`，`6466` bytes，ZIP SHA-256 `9500180d58fa77258b2084f301fff7d3b791e196c2fb802157448471e1493598`，收據 `766dcd5c2e9da5f34c1d311a531ff857b1ec72fbe41160618387e7323670e5c2`，`231 not_run`；README-only `915277d8`）；前輪過渡版 `a7f90b69e640bf3964220a4a22a2f35bcab7b04c`（Run [`52092207572`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52092207572)／1，產物 `17971498415`，`6459` bytes，ZIP SHA-256 `0a99a1085d51f8d3a79a5061a505b328fee380cd8fa16c106bee0f0591f4359b`，`231 not_run`）；前輪 `a85700919c8aac0dc1518b9589859e2e9f8946c0`（Run [`52080771201`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52080771201)／1，產物 `17965348448`，視窗 `2026-12-27T08:50:57.919246+00:00` → `2026-12-27T08:51:00.455330+00:00`，`coverage_sha256` `69cc02825c2c23662d1297b28ca2f8b4ea34e6c7ffc85b5168cbbb3af8afc497`，收據 `eff5f1b8d00402e7b554540b3b680063f03e8ea790672c3f1f544f00df729026`，`231 not_run`；README-only `9107f67f`）；更早 `908204b7`（Run [`52074165497`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52074165497)／1，產物 `17962792946`，收據 `2b84790911b06a1fd7339b469ebfef840bea949b33de047ae69a614b39c3a715`，`231 not_run`）；R4 `8522d1256cf66eaec225e2149b11992428abd7b0`（Run [`52023099913`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52023099913)／1，產物 `17942042485`，收據 `7118a5a6839b5bda93bc7083fa824aafa615a3c5e117543a0d8039d1aab90681`，`231 not_run`；README-only `f8b1bb6b`）；前輪 R3 `a6b3a8ebec74b0d95537b202e8866f13a80a713a`（Run [`52011656214`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52011656214)／1，產物 `17937415772`，收據 `27061d8540cbf91f0a7f76dfc5313949de45a727a859cb9962e13d4401e8e322`，`231 not_run`；README-only `905cd9c6`）；過渡 Commit A1 `df51a637a2f273a1b84788a84416fa245ba0522e`（Run [`52020446786`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52020446786)／1，產物 `17940769475`，`6460` bytes）；更早 R2 `d1f9dcf2b4dd1fbb6f2ec32a8600db8ae230dba5`（Run [`52007232188`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52007232188)／1，產物 `17934812405`，收據 `f2a0a13824d92c65f47d7fbcc6b90ff0583d684e8ede292f38525ad780781efb`，`231 not_run`，README-only `60947e02` skip run `52008920839`）；最早 `c9662dbcce65aa3f31cdd781d85fac3b1bab38bc`（Run [`52001664828`](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52001664828)／1，產物 `17931769594`，收據 `c46771ec47daa7f9bcefeb97153b493e8c483a06bbc392f364bea49fb0c63b07`，`231 not_run`）與 README-only skip run `52003690867`（`27s`, `success`）。

## §0.7 Codex2 R4 原型斷言 `expected` 綁定補修

- 舊版 `905cd9c6`/`a6b3a8eb`：僅校驗部分斷言之 `actual`，未嚴格綁定 `frame_transition_occurred`、`independent_transition_distinct`、`node_id_valid`、`source_frame_matches_map`、`source_node_matches_map` 的 `expected` 值。
- 新版 `8522d125`：`run_prototype.py` 收緊上述 5 項斷言之 `expected` 一致性核驗，並於 `test_receipt.py` 補上 5 組負例測試（全部拋 `ValueError` 拒收）；`test_receipt.py` `8/8 OK`（exit `0`）。無授權 Figma 工作階段，真實 `231` 項仍誠實維持 `not_run`。

## §0.7 Codex2 R3 Finding 4 (F1) 補修

- 舊版 `60947e02`/`d1f9dcf2`：`dom_by_name = {str(a["check"]): a for a in visible_dom}` 覆蓋同名矛盾斷言；`a.insert(0, dict(a[4], actual="WRONG"))` 仍得 `uc01-nav 11 passed`。
- 新版 `a6b3a8eb`：`run_prototype.py` 於折疊 `dom_by_name` 前拒絕任何重複 `check` 名稱，對全部 `passed` 斷言拒絕 `null`／空字串／空白／空容器，並逐筆驗證全部斷言與 `source_frame_matches_map`／`source_node_matches_map`。正反順序插入矛盾斷言、相同重複與 null/空白自訂斷言皆拒收，合法 `uc01-nav` 11/11 通過。`test_receipt.py` 8/8 OK（exit 0）。

## §0.7 Codex2 R2 Finding 1 補修與 Figma 觀測限制說明

- 舊版 `2f7a4d50`：`UC-01.nav-10` 改 `operator_session="other-tab"`, `observed_source_frame="UC-01 junk"`, `observed_destination_frame="UC-12 junk"`, 各斷言 `actual="WRONG"` 仍得 `{'passed': 11, 'browser_pass': True}`。
- 新版 `d1f9dcf2`：
  - `run_prototype.py` 強制頂層 `operator_session` 與每項 `operator_session` 一致並符合 `^cdp-target:[A-Za-z0-9._-]+$`；`VALID_INDEX_FRAME_RE`／`VALID_UC_STATE_FRAME_RE` 拒絕 `"UC-01 junk"`／`"UC-12 junk"`；強制顯式 `kind`、`observed_source_node_id`/`observed_destination_node_id` 差異、並逐一核對 `file_key_matches`、`prototype_version_matches`、`no_midrun_security_gate`、`source_frame_matches_graph`、`destination_frame_matches_graph`、`frame_transition_occurred` 與 `independent_transition_distinct` 的 `actual` 值；`not_run` 亦拒收 `passed=False` 斷言。
  - `prototype.mjs` 修正 `NAV_ORDER` 排序（`index`, `01`–`10`）；`observed_source_frame`／`observed_source_node_id` **僅取自即時 `preProbe`**（`mapped.source_frame` 絕不替代實測）；點擊前驗 URL、版本與地圖／圖譜來源一致；`postProbe` 偵測 auth／CAPTCHA／paywall 即判 `failed`（`environment`）並中止後續點擊改記 `not_run`。
  - **Figma 即時狀態取得方式與限制**：`PROBE_PAGE_EXPRESSION` 讀取 DOM `data-prototype-version`／`meta[name="prototype-version"]`（fallback URL `version-id`）、`data-current-node-id`（fallback URL `node-id`）與 `data-current-frame`。**若真實 Figma 畫布未暴露可讀 `data-current-frame` 或 `node_id`，工具會誠實記錄 `not_run` 而不點擊。`node-map` 絕不可替代實測觀測，`MockCdpServer` 離線測試亦不能證明真實 Figma 實機通過。**
  - `test_receipt.py` 8/8 通過（含 R2 組合與分項負例，及 `MockCdpServer` 地圖不合 0 點擊、無跳轉失敗、中途 CAPTCHA 失敗並中止後續 7 種情境）。
- 相關 repo 檢查、四批 390 項全矩陣對帳指令與母卡 `UX4-UAT` `pending` 聲明統一列於 [`tools/ux4-uat-remaining-windows/README.md`](../ux4-uat-remaining-windows/README.md)。

## 執行模式

1. **`unauthenticated_probe`（預設，GitHub 代管 `windows-latest`）**
   - 僅偵測 Windows 與 Microsoft Edge 實體版本，不進行外部登入或抓取。
   - 逐項誠實記錄 `status: "not_run"` 並明列 `missing_prerequisites`；核驗器禁止在此模式下將任何項目標記為 `passed`。
2. **`existing_authorized_cdp`（本機操作者既有授權 Edge 工作階段）**
   - 僅接受 loopback `--cdp-url http://127.0.0.1:<port>`。
   - 只有在此模式且具備同工作階段、即時觀測來源／目的畫面與節點、真實 UI 互動、通過之全部可見 DOM 斷言、`prototype_version` 與前後 1440×900 PNG 摘要時，核驗器才允許 `passed`。

## 離線驗證指令

```sh
node --check tools/ux4-uat-prototype-windows/prototype.mjs
python3 -B -m py_compile tools/ux4-uat-prototype-windows/run_prototype.py tools/ux4-uat-prototype-windows/test_receipt.py
python3 -B -m unittest discover -s tools/ux4-uat-prototype-windows -p 'test_*.py' -v
```

## 231 項逐 ID 原件索引（`prototype-all`，run `52384395403`）

| ID | 狀態 | UC | 動作 | 節點 | 略過原因 |
| --- | --- | --- | --- | --- | --- |
| `UC-01.nav-index` | `not_run` | `UC-01` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-01` | `not_run` | `UC-01` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-02` | `not_run` | `UC-01` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-03` | `not_run` | `UC-01` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-04` | `not_run` | `UC-01` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-05` | `not_run` | `UC-01` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-06` | `not_run` | `UC-01` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-07` | `not_run` | `UC-01` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-08` | `not_run` | `UC-01` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-09` | `not_run` | `UC-01` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-01.nav-10` | `not_run` | `UC-01` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-index` | `not_run` | `UC-02` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-01` | `not_run` | `UC-02` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-02` | `not_run` | `UC-02` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-03` | `not_run` | `UC-02` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-04` | `not_run` | `UC-02` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-05` | `not_run` | `UC-02` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-06` | `not_run` | `UC-02` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-07` | `not_run` | `UC-02` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-08` | `not_run` | `UC-02` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-09` | `not_run` | `UC-02` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-02.nav-10` | `not_run` | `UC-02` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-index` | `not_run` | `UC-03` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-01` | `not_run` | `UC-03` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-02` | `not_run` | `UC-03` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-03` | `not_run` | `UC-03` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-04` | `not_run` | `UC-03` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-05` | `not_run` | `UC-03` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-06` | `not_run` | `UC-03` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-07` | `not_run` | `UC-03` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-08` | `not_run` | `UC-03` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-09` | `not_run` | `UC-03` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-03.nav-10` | `not_run` | `UC-03` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-index` | `not_run` | `UC-04` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-01` | `not_run` | `UC-04` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-02` | `not_run` | `UC-04` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-03` | `not_run` | `UC-04` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-04` | `not_run` | `UC-04` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-05` | `not_run` | `UC-04` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-06` | `not_run` | `UC-04` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-07` | `not_run` | `UC-04` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-08` | `not_run` | `UC-04` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-09` | `not_run` | `UC-04` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-04.nav-10` | `not_run` | `UC-04` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-index` | `not_run` | `UC-05` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-01` | `not_run` | `UC-05` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-02` | `not_run` | `UC-05` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-03` | `not_run` | `UC-05` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-04` | `not_run` | `UC-05` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-05` | `not_run` | `UC-05` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-06` | `not_run` | `UC-05` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-07` | `not_run` | `UC-05` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-08` | `not_run` | `UC-05` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-09` | `not_run` | `UC-05` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-05.nav-10` | `not_run` | `UC-05` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-index` | `not_run` | `UC-06` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-01` | `not_run` | `UC-06` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-02` | `not_run` | `UC-06` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-03` | `not_run` | `UC-06` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-04` | `not_run` | `UC-06` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-05` | `not_run` | `UC-06` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-06` | `not_run` | `UC-06` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-07` | `not_run` | `UC-06` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-08` | `not_run` | `UC-06` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-09` | `not_run` | `UC-06` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-06.nav-10` | `not_run` | `UC-06` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-index` | `not_run` | `UC-07` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-01` | `not_run` | `UC-07` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-02` | `not_run` | `UC-07` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-03` | `not_run` | `UC-07` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-04` | `not_run` | `UC-07` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-05` | `not_run` | `UC-07` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-06` | `not_run` | `UC-07` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-07` | `not_run` | `UC-07` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-08` | `not_run` | `UC-07` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-09` | `not_run` | `UC-07` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-07.nav-10` | `not_run` | `UC-07` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-index` | `not_run` | `UC-08` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-01` | `not_run` | `UC-08` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-02` | `not_run` | `UC-08` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-03` | `not_run` | `UC-08` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-04` | `not_run` | `UC-08` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-05` | `not_run` | `UC-08` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-06` | `not_run` | `UC-08` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-07` | `not_run` | `UC-08` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-08` | `not_run` | `UC-08` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-09` | `not_run` | `UC-08` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-08.nav-10` | `not_run` | `UC-08` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-index` | `not_run` | `UC-09` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-01` | `not_run` | `UC-09` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-02` | `not_run` | `UC-09` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-03` | `not_run` | `UC-09` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-04` | `not_run` | `UC-09` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-05` | `not_run` | `UC-09` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-06` | `not_run` | `UC-09` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-07` | `not_run` | `UC-09` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-08` | `not_run` | `UC-09` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-09` | `not_run` | `UC-09` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-09.nav-10` | `not_run` | `UC-09` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-index` | `not_run` | `UC-10` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-01` | `not_run` | `UC-10` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-02` | `not_run` | `UC-10` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-03` | `not_run` | `UC-10` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-04` | `not_run` | `UC-10` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-05` | `not_run` | `UC-10` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-06` | `not_run` | `UC-10` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-07` | `not_run` | `UC-10` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-08` | `not_run` | `UC-10` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-09` | `not_run` | `UC-10` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-10.nav-10` | `not_run` | `UC-10` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-index` | `not_run` | `UC-11` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-01` | `not_run` | `UC-11` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-02` | `not_run` | `UC-11` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-03` | `not_run` | `UC-11` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-04` | `not_run` | `UC-11` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-05` | `not_run` | `UC-11` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-06` | `not_run` | `UC-11` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-07` | `not_run` | `UC-11` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-08` | `not_run` | `UC-11` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-09` | `not_run` | `UC-11` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-11.nav-10` | `not_run` | `UC-11` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-index` | `not_run` | `UC-12` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-01` | `not_run` | `UC-12` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-02` | `not_run` | `UC-12` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-03` | `not_run` | `UC-12` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-04` | `not_run` | `UC-12` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-05` | `not_run` | `UC-12` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-06` | `not_run` | `UC-12` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-07` | `not_run` | `UC-12` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-08` | `not_run` | `UC-12` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-09` | `not_run` | `UC-12` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-12.nav-10` | `not_run` | `UC-12` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-index` | `not_run` | `UC-13` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-01` | `not_run` | `UC-13` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-02` | `not_run` | `UC-13` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-03` | `not_run` | `UC-13` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-04` | `not_run` | `UC-13` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-05` | `not_run` | `UC-13` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-06` | `not_run` | `UC-13` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-07` | `not_run` | `UC-13` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-08` | `not_run` | `UC-13` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-09` | `not_run` | `UC-13` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-13.nav-10` | `not_run` | `UC-13` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-index` | `not_run` | `UC-14` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-01` | `not_run` | `UC-14` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-02` | `not_run` | `UC-14` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-03` | `not_run` | `UC-14` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-04` | `not_run` | `UC-14` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-05` | `not_run` | `UC-14` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-06` | `not_run` | `UC-14` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-07` | `not_run` | `UC-14` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-08` | `not_run` | `UC-14` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-09` | `not_run` | `UC-14` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-14.nav-10` | `not_run` | `UC-14` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-index` | `not_run` | `UC-15` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-01` | `not_run` | `UC-15` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-02` | `not_run` | `UC-15` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-03` | `not_run` | `UC-15` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-04` | `not_run` | `UC-15` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-05` | `not_run` | `UC-15` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-06` | `not_run` | `UC-15` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-07` | `not_run` | `UC-15` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-08` | `not_run` | `UC-15` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-09` | `not_run` | `UC-15` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-15.nav-10` | `not_run` | `UC-15` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-index` | `not_run` | `UC-16` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-01` | `not_run` | `UC-16` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-02` | `not_run` | `UC-16` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-03` | `not_run` | `UC-16` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-04` | `not_run` | `UC-16` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-05` | `not_run` | `UC-16` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-06` | `not_run` | `UC-16` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-07` | `not_run` | `UC-16` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-08` | `not_run` | `UC-16` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-09` | `not_run` | `UC-16` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-16.nav-10` | `not_run` | `UC-16` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-index` | `not_run` | `UC-17` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-01` | `not_run` | `UC-17` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-02` | `not_run` | `UC-17` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-03` | `not_run` | `UC-17` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-04` | `not_run` | `UC-17` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-05` | `not_run` | `UC-17` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-06` | `not_run` | `UC-17` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-07` | `not_run` | `UC-17` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-08` | `not_run` | `UC-17` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-09` | `not_run` | `UC-17` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-17.nav-10` | `not_run` | `UC-17` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-index` | `not_run` | `UC-18` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-01` | `not_run` | `UC-18` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-02` | `not_run` | `UC-18` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-03` | `not_run` | `UC-18` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-04` | `not_run` | `UC-18` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-05` | `not_run` | `UC-18` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-06` | `not_run` | `UC-18` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-07` | `not_run` | `UC-18` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-08` | `not_run` | `UC-18` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-09` | `not_run` | `UC-18` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-18.nav-10` | `not_run` | `UC-18` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-index` | `not_run` | `UC-19` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-01` | `not_run` | `UC-19` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-02` | `not_run` | `UC-19` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-03` | `not_run` | `UC-19` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-04` | `not_run` | `UC-19` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-05` | `not_run` | `UC-19` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-06` | `not_run` | `UC-19` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-07` | `not_run` | `UC-19` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-08` | `not_run` | `UC-19` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-09` | `not_run` | `UC-19` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-19.nav-10` | `not_run` | `UC-19` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-index` | `not_run` | `UC-20` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-01` | `not_run` | `UC-20` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-02` | `not_run` | `UC-20` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-03` | `not_run` | `UC-20` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-04` | `not_run` | `UC-20` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-05` | `not_run` | `UC-20` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-06` | `not_run` | `UC-20` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-07` | `not_run` | `UC-20` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-08` | `not_run` | `UC-20` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-09` | `not_run` | `UC-20` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-20.nav-10` | `not_run` | `UC-20` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-index` | `not_run` | `UC-21` | `00 索引 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-01` | `not_run` | `UC-21` | `入口 → 正常` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-02` | `not_run` | `UC-21` | `入口 → 例外` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-03` | `not_run` | `UC-21` | `例外 → 退回` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-04` | `not_run` | `UC-21` | `退回 → 恢復` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-05` | `not_run` | `UC-21` | `正常 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-06` | `not_run` | `UC-21` | `正常 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-07` | `not_run` | `UC-21` | `恢復 → 本 UC 入口` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-08` | `not_run` | `UC-21` | `恢復 → 下一 UC，末案核對實際目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-09` | `not_run` | `UC-21` | `§05 未列端點，按原型順序記其餘第一條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
| `UC-21.nav-10` | `not_run` | `UC-21` | `§05 未列端點，按原型順序記其餘第二條獨立轉換的按鈕、來源與目的地` | `-` | 未提供既有授權本機工作階段（--cdp-url）。依安全規範不讀取憑證、不登入、不繞過驗證、不新增付費，逐項誠實保留 not_run。 |
