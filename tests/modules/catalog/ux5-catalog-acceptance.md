# UX5-CATALOG 差異表與驗收對照（UC-02、S02.1、S02.2）

最新證據見 [#765 同步 dev 與完整檢查失敗定位](#pr765-sync)，產品修正見 [#765 恢復條件唯讀時保留原草稿](#post765)。前輪見 [#755 草稿退修](#post755)、[#750 同步競態退修](#post750) 及 [#748 關閉後的乾淨分支複驗](#post748)。

規格依據為 `440793a2:docs/ux-v5/text/` 的 `UC_02.txt`、`S02_1.txt`、`S02_2.txt`，以及 [工作包](../../../project/ux-v5-workpackets/UX5-CATALOG.md)。
「原狀態」是已合併的 UX4-CATALOG 加 DEV 至 DEV-15 的實作，缺口重現見 [ux5-catalog-subflow-behavior.md](ux5-catalog-subflow-behavior.md)。
本輪見 [#737 合併後的停售與審查摘要退修](#post737)。保留 [#737 的 UAT 失敗與複驗](#pr737-uat)、[#737 新分支複驗](#pr737-recheck)、[#686 歷史紀錄](#pr686-recheck)、[#654 合併後退修與 S02.1 驗證](#post654)、[§0.7 三項回歸與跨模組停售檢查](#sales-integrated)、[#641 退修](#post641)、[#634 合併後退修](#post634)、[#634 前輪](#pr634-recheck)、[#620 合併後退修](#post620) 與 [#620 組裝複驗](#pr620-recheck)。下表逐步對應原設計，歷次候選與合併版的證據分列。目錄核定只決定服務範圍，不會授權對客建議、分析師簽章或研究發布。

本文的測試縮寫：

| 縮寫 | 檔案 |
| --- | --- |
| SF | `tests/modules/catalog/test_ux5_catalog_subflow_behavior.py`（省略 `test_uc02_` 前綴） |
| QA5 | `qa/test_ux_v5_catalog.py`（省略 `test_` 前綴） |
| QA4 | `qa/test_ux_v4_catalog.py`（省略 `test_` 前綴） |
| UI | `apps/admin/tests/catalog-subflows.test.mjs` |

## 子流程步驟

| 步驟 | 畫面 | 原狀態 | 本卡補的差異 | 證據 |
| --- | --- | --- | --- | --- |
| A-1 核對法人、Pool、風險與績效性質 | S02.1 | 需修改 | 七個設計欄位分區；缺漏逐項列出並隔離，不能送審（G04、G14） | UI `UC-02-A-N01`、`UC-02-A-E01`；QA4 `catalog_refuses_review_while_any_source_evidence_is_missing` |
| A-2 送出審查 | S02.1 | 已符合 | 送出後直接開 S02.2 摘要 | UI `UC-02-A-N01`；SF `a_n01_staff_approval_...` |
| A-3 核對描述、授權與適用服務 | S02.2 | 需修改 | 前後差異表；退回必填具體項目 | UI `UC-02-A-E02` |
| A-4 核定版本及生效時間 | S02.2 | 缺 | 生效時間可指定未來、不可回填（G03）；來源改變時擋下（G01） | SF `a_n01_g01_...`、`a_n01_g03_...`；UI `source changed` |
| A-5 回寫對外同步 | S02.1 | 缺 | 核定後查原決定，展示權、回執及生效條件分開檢查（G02）。晚到回應不重設其他操作 | SF `a_n01_g02_...`、UI `UC-02-A-N01`、[同步競態](#post750)、共用 `test_shared_gate_at_candidate_catalog_public_entry` |
| A 例外 1 缺費用口徑／交易證據 | S02.1 | 缺 | 隔離並標未驗證，補證新版可送審，原問題版保留（G04） | SF `a_e01_g04_...` 兩項；UI `UC-02-A-E01` |
| A 例外 2 描述退修、來源未變 | S02.1 | 缺 | 只另存說明新版，不重建 Pool（G05） | SF `a_e02_g05_...`；UI `UC-02-A-E02` |
| B-1 由現行版建立草稿 | S02.1 | 缺 | [說明新版四欄及跨版比較](#post755)，一般指標快照只留存、不開案（G05、G07） | SF `b_n01_g07_...`；UI `UC-02-B-E01` |
| B-2 判定是否影響適合度與契約 | S02.2 | 缺 | 系統比對分類，研究主管可調升、不可調降（G08） | SF `b_e01_g08_...`；UI `UC-02-B-N01` |
| B-3 核定新版及處理方式 | S02.2 | 需修改 | 有受影響對象時必須有處理方案與最新影響摘要（G09） | SF `b_e02_g09_...`；QA5 `uc02_b_material_change_...` |
| B-4 生效並交重評 | S02.1 | 缺 | M05 轉送核定批次，M03 到期才對該次指定的有效服務或待簽申辦重評，不沿用舊受眾（G06） | SF `b_n01_g06_...`、QA5 `composed_material_change_reassesses_only_linked_customers_at_effective_time`、`composed_reassessment_boundary` |
| B 例外 1 只改名稱或文字 | S02.2 | 已符合 | 補後端分類，仍不產生客戶工作 | QA5 `composed_catalog_relay_preserves_intake_and_does_not_reassess_copy`、UI `UC-02-B-E01` |
| B 例外 2 處理方案未決 | S02.1／S02.2 | 需修改 | 處理未決時不能核定。從最新核定版停售，待審草稿仍可退修及預覽 | UI `UC-02-B-E02`、SF `b_e02_...` 兩項與 [錯版回歸](#post737) |
| C-1 評估暫停影響 | S02.1 | 需修改 | 依當次職務與明確授權列出申辦、有效服務、待交付與已終止項目（G10、G13） | QA5 `service_impact_lists_only_the_selected_model`、`composed_scopes_and_people_revocation`、UI `UC-02-C-N01` |
| C-2 分別指定新訂閱與既有服務 | S02.2 | 缺 | 兩者分欄。緊急限制仍查核版本，首次核定前僅暫停審查（G10、[錯版回歸](#post737)） | SF `c_n01_g10_...`；UI `UC-02-C-N01`、`access` |
| C-3 限制生效並保留歷史 | S02.1 | 需修改 | 列限制範圍與責任人。選配、交接、建單、修訂、送簽、承接及續期均核對可售版本。保留歷史及有效權益 | UI `UC-02-C-N01`、[退修①③與多選、重送、退補正反例](#sales-integrated) |
| C-4 確認新鮮度、風險與展示權利 | S02.2 | 需修改 | 風險確認有正式入口（G11），[重查保留佐證並重選恢復範圍](#post755)。[唯讀時不還原或刪除草稿](#post765) | SF `c_n01_g11_...`、UI `UC-02-C-E01`、QA5 `uc02_c_resume_...`、`catalog-drafts.test.mjs` 的 `#765` |
| C-5 只恢復仍有效的服務 | S02.1 | 需修改 | 排程到期前維持原限制。到期後依範圍與排除名單恢復，不補發過時訊號，另查回執（G12） | SF `c_e01_g12_...`、`scheduled_direct_resume`、QA5 `composed_resume` |
| C 例外 1 來源恢復但風險未釐清 | S02.2 | 需修改 | 原案需確認風險，另有送審稿也須在暫停後重新核對 | SF `c_e01_...`、QA5 `pre_pause_research`、UI `UC-02-C-E01`、`pre-pause research` |
| C 例外 2 契約終止或已退訂 | S02.2 | 需修改 | 影響表標示不可恢復，恢復命令拒絕（G13） | SF `c_e02_...` 兩項；QA5 `uc02_c_resume_...` |

## 畫面專屬狀態

| 畫面 | 狀態 | 原狀態 | 現行行為 | 證據 |
| --- | --- | --- | --- | --- |
| S02.1 | 待審 | 需修改 | 標示待核定版本、負責角色與缺項 | UI `UC-02-A-N01` |
| S02.1 | 資料暫不可得 | 缺 | 顯示「來源資料載入失敗」與最後可靠時點，不以零代替 | UI `performance unavailable` |
| S02.1 | 來源未驗證 | 需修改 | 列出缺少的法人、權利或績效依據，禁止送審 | UI `UC-02-A-E01` |
| S02.1 | 暫停新訂閱 | 缺 | 新訂閱與既有服務分列，歷史仍可查。排程恢復前篩選仍顯示暫停版 | UI `UC-02-B-E02`、`UC-02-C-N01`、`scheduled direct resume` |
| S02.2 | 可核定 | 需修改 | 顯示差異、影響與生效範圍後才可決定 | UI `approvable`、`UC-02-B-N01` |
| S02.2 | 來源改變 | 缺 | 顯示「送審後來源已變更」，不能核定 | UI `source changed` |
| S02.2 | 權限不足 | 缺 | 送審後及重開僅有唯讀差異、待決角色及取消鍵。恢復條件拒權時無表單，離開不提示或刪除已保留的草稿 | UI `S02.2 denied summary`、`UC-02-A-N01`、`access`、[#765 撤權](#post765) |
| S02.2 | 同步未知 | 缺 | 共用原筆同步查詢。仍停留在原摘要才重整，保留後續開啟的表單與進行中的提交 | UI `S02.2 sync unknown`、`UC-02-A-N01`、[同步競態](#post750) |

共用狀態沿用 UX5-FOUNDATION 的 `StatePanel` 與依身分分開的 `Drafts`：載入、空、失敗、必填錯誤、權限、版本衝突、結果未知、退回與恢復完成。結果未知時保留原鍵與原內容，見 UI `unknown result` 三項。

## G01 至 G14 修正前後

修正前結果取自 `59301d41` 的 `--runxfail` 輸出。修正後各案都是一般正向測試，沒有 xfail。

| 編號 | 修正前 | 修正後 | SF 測試 |
| --- | --- | --- | --- |
| G01 | 已有較新來源，舊版仍可核准（200） | 409 `catalog_source_changed`，原理由保留 | `a_n01_g01_...` |
| G02 | 核准即對會員可見，沒有同步狀態 | 所有模式都要有對外目錄接受回執，未接埠也不曝光。未知不寫入、不重送 | `a_n01_g02_...`、`test_disconnected_catalog_never_exposes_an_approval` |
| G03 | 帶 `effective_at` 回 422 | 記錄生效時間，未到時間由前版續行 | `a_n01_g03_...` |
| G04 | 缺費用口徑與交易證據仍進入 `pending_product` | 所有環境都隔離；規則之前存入的版本也不能往前送審 | `a_e01_g04_...` 兩項 |
| G05 | 同來源版本改說明回 409 | 201，另存說明版次，來源與 Pool 不變 | `a_e02_g05_...` |
| G06 | 重大變更只發一般核准事件 | 另發 `portfolio.catalog_reassessment_required`，只列受影響對象 | `b_n01_g06_...` |
| G07 | 只更新指標的快照也進入審查 | 狀態為 `snapshot_retained`，不開案 | `b_n01_g07_...` |
| G08 | 回應沒有變更分類 | 回傳 `change_classification` 與 `changed_fields` | `b_e01_g08_...` |
| G09 | 風險升高、沒有處理方案仍可核准 | 409，狀態與版本不變 | `b_e02_g09_...` |
| G10 | 暫停不接受範圍，影響預覽沒有待交付 | 新訂閱、既有服務分開記錄，預覽含待交付 | `c_n01_g10_...` |
| G11 | `confirm_resume_risk` 沒有 HTTP 路由 | `POST .../resume-risk-confirmations` | `c_n01_g11_...` |
| G12 | 暫停後核准新版即重新公開，沒有恢復紀錄 | 記錄恢復範圍、排除名單並發 `portfolio.catalog_resumed` | `c_e01_g12_...` |
| G13 | 有終止契約時整份預覽變成 `unknown` | 列入 `non_resumable_services` 並附原因 | `c_e02_g13_...` |
| G14 | 帶 `display_rights` 回 422 | 記錄權利依據；缺漏即隔離 | `a_n01_g14_...` 兩項 |

G04、G14 只有一套規則：收件時缺漏即隔離，完整性代碼為 `missing_display_rights`、`missing_performance_fee_basis`、`missing_performance_trade_evidence_ref`。往前審查的三個動作會再核對一次，處理規則之前存入的資料。沒有可關閉的參數。

### 接手後補的缺口

| 編號 | 修正前（`815bdddd`） | 修正後（`e76ebb86`） | SF 測試 |
| --- | --- | --- | --- |
| G15 | 以未來時間核定新版並結束暫停時，`portfolio.catalog_resumed` 立刻發出且沒有生效時間，下游會提早恢復服務；新增測試得到 `KeyError: 'effective_at'` | 事件必填 `effective_at`，與 `portfolio.catalog_approved` 一致。排程中的版本先暫停再恢復，也保留原定生效時間 | `c_n01_scheduled_reopening_...`、`c_n01_resuming_before_...` |

`portfolio.catalog_resumed` 是本卡新增的事件，`dev` 上還沒有消費者，所以必填欄位沒有相容性問題。

## 本機執行結果

環境為 Python 3.12.3 與合成資料，PG 案例用本機 `pgserver` 16.2。候選 SHA 以 handoff 的 `CANDIDATE_SHA` 為準。DOM 測試須先建置，且 `python3` 要能載入 `requirements-dev.txt` 的套件。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider qa/test_ux_v5_catalog.py qa/test_ux_v4_catalog.py tests/modules/catalog
npm run build --prefix apps/admin
node --test apps/admin/tests/foundation.test.mjs apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
```

| 範圍 | 執行 SHA | 通過 | 失敗 | 略過 | 說明 |
| --- | --- | ---: | ---: | ---: | --- |
| `qa/test_ux_v5_catalog.py` | `2620a21f` | 9 | 0 | 0 | 注入 resolver，另含組裝應用 403 負例 |
| `tests/modules/catalog` | `69dfa236` | 359 | 1 | 0 | 失敗為 PG 雜湊約束測試的手寫 INSERT 未帶 `display_rights`，先撞到另一條約束 |
| 同上，修正後重跑 PG 復原與子流程兩檔，連同 `tests/e2e/ux4_uat` | `2620a21f` | 96 | 0 | 0 | 另有 77 個 subtest 通過；上列失敗已消除 |
| `qa/test_ux_v5_foundation.py`、`qa/test_ux_v4_compliance.py`、M05 `test_ux5_host_registration.py`、`test_ux5_postgres_composition.py` | `69dfa236` | 85 | 0 | 0 | 共用 fixture 的使用者 |
| `foundation.test.mjs` | `bce3e920` | 108 | 0 | 1 | 略過項需 hosted Chrome |
| `catalog-subflows.test.mjs` 原 13 項與模組 `ux5-*.test.mjs` 111 項 | `2620a21f` | 124 | 0 | 0 | 正式 App 接真實服務與路由 |
| `catalog-subflows.test.mjs` 新增 2 項 | `bce3e920` | 2 | 0 | 0 | 資料暫不可得、可核定 |
| `tests/e2e/ux5_uat/test_catalog.py` | `69dfa236` 加畫面修改 | 38 | 37 | 0 | 當時未解；`27c0548f` 修正後全過，見本表末列與 `receipt.py` 一節 |
| 接手後：`tests/modules/catalog` 全部，含 G15 兩項 | `e76ebb86` | 362 | 0 | 0 | 含本機 PG 案例 |
| 接手後：QA5、QA4、子流程、恢復命令與恢復 HTTP 五檔 | `e76ebb86` 的同內容工作樹 | 218 | 0 | 0 | 與上列部分重疊 |
| 接手後：上列兩個 DOM 檔與模組 `ux5-*.test.mjs` | `e76ebb86` | 234 | 0 | 1 | 略過項需 hosted Chrome |
| 接手後：跨模組、事件順序、平台執行期與 V4 分析四檔 | `e76ebb86` | 46 | 0 | 0 | 契約 parity 與公開庫檢查另行通過 |
| 文件、契約、SQL、公開庫檢查 | `2620a21f` | 4 | 0 | 0 | 四個 `scripts/` 檢查 |
| 合併 `dev` 後：`tests/modules/catalog` 全部 | `5f5c3231` | 367 | 2 | 0 | 失敗為 `test_ux5_postgres_host.py` 兩個 `rebuilt_host` 案例，子行程超過 120 秒 |
| 上列兩項單獨重跑 | `5f5c3231` | 2 | 0 | 0 | 第一次單獨重跑也逾時，當時負載約 20（4 核）；負載降到約 11 後通過 |
| 合併 `dev` 後：QA5、QA4、事件順序、V5 foundation、V4 compliance、V5 decision 六檔 | `5f5c3231` | 97 | 0 | 0 | 共用 fixture 的使用者 |
| 合併 `dev` 後：`tests/modules/decision` 全部 | `5f5c3231` | 168 | 0 | 0 | 含本機 PG 案例 |
| 合併 `dev` 後：兩個 DOM 檔與模組 `ux5-*.test.mjs` | `5f5c3231` | 234 | 0 | 1 | 略過項需 hosted Chrome |
| 合併 `dev` 後：`test_catalog.py` 與 `test_runner.py` | `5f5c3231` | 111 | 0 | 0 | 原 38 項失敗全部轉為通過 |

## 併入 UX5-MATCH（#561）的核對

候選 `0aa9e2a0` 與 `dev` 的 `e50bd7db` 衝突，以一般合併產生 `2bc61e46`。合併基準是 `4a331bb4`。

| 檔案 | 合併方式 |
| --- | --- |
| `api/schema-index.json` | 唯一衝突檔。先合併 `api/build_contracts.py`，再由它重建，沒有手改 |
| `api/build_contracts.py`、`api/openapi.yaml`、`api/operation-catalog.json`、`api/adapter-ports.yaml`、`config/rbac-matrix.csv`、`mocks/fixtures.json`、`qa/test-catalog.json` | 雙方都有改，Git 自動合併，沒有衝突。重跑產生器後工作樹沒有差異 |

以合併基準、`dev`、舊候選與合併結果逐鍵比對：

| 項目 | 基準 | `dev` | 舊候選 | 合併後 | 遺漏 |
| --- | ---: | ---: | ---: | ---: | ---: |
| OpenAPI schema | 415 | 436 | 430 | 451 | 0 |
| API 操作 | 241 | 245 | 247 | 251 | 0 |
| 事件 | 64 | 64 | 68 | 68 | 0 |

- 雙方沒有改到同一個 schema、操作、事件、fixture 或測試條目，只有 `schema_count` 總數重新計算。
- 只有單方改動的檔案，合併後都與該方版本相同。
- 合併結果相對 `dev` 的 67 個檔案都在本卡 `write_scopes` 內。

以下在 `2bc61e46` 執行，環境同上節。Python 測試檔分組執行，避免同名檔衝突。

| 範圍 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | --- |
| `validate_contracts.py`、`check_contract_generator_parity.py`、`validate_docs.py`、`validate_sql.py` | 4 | 0 | 0 | 四個 `scripts/` 檢查 |
| `test_catalog.py`、`test_runner.py`、`test_ux5_receipt_evidence_fields.py` | 118 | 0 | 0 | 含原 38 項失敗案例，斷言沒有改動 |
| QA5、QA4、V5 matching、V5 foundation、V4 compliance、V5 decision 六檔 | 95 | 0 | 0 | |
| `tests/modules/catalog` 全部 | 369 | 0 | 0 | 含本機 PG 案例，沒有逾時 |
| `tests/modules/matching` 全部 | 315 | 0 | 12 | 略過項為多連線 PG，只在 hosted 執行。另有 2 項 strict xfail，是 #561 保留給其他卡的 G16、G17 |
| `foundation.test.mjs`、`catalog-subflows.test.mjs` 與目錄模組 `ux5-*.test.mjs` | 234 | 0 | 1 | 略過項需 hosted Chrome |
| 適合度模組 `ux5-*.test.mjs` | 180 | 0 | 0 | |
| `mocks/test_server.py` | 8 | 0 | 0 | |

```bash
export PYTHONPATH=.:apps/api/src
python3 api/build_contracts.py && git diff --exit-code
python3 scripts/validate_contracts.py
python3 -m pytest -q -rs -p no:cacheprovider tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py tests/modules/catalog/test_ux5_receipt_evidence_fields.py
python3 -m pytest -q -rs -p no:cacheprovider qa/test_ux_v5_catalog.py qa/test_ux_v4_catalog.py qa/test_ux_v5_matching.py qa/test_ux_v5_foundation.py qa/test_ux_v4_compliance.py qa/test_ux_v5_decision.py
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/catalog
python3 -m pytest -q -rs -p no:cacheprovider tests/modules/matching
node --test apps/admin/tests/foundation.test.mjs apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
node --test tests/modules/matching/ux5-*.test.mjs
```

## Hosted CI 結果

本節是併入 UX5-MATCH 前的歷史紀錄。合併後候選的 CI 結果記在 PR 說明與 handoff。

[PR #569](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/569) 的 `5f5c3231731278459160ce4db061766f1a41fd89`，[執行紀錄 51733749320](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51733749320)：

| Job | 結果 | 內容 |
| --- | --- | --- |
| `database-runtime-and-isolation` | 通過 | PG16 |
| `ux5-browser-evidence` 三項 | 通過 | 診斷與退款，不含目錄 |
| `ux5-uat` | 通過 | 離線收據 1182 項、DOM 3448 項全過，沒有略過；各探針的結束碼都是 0 |
| `contracts-and-documentation` | 寫入本文時仍在執行 | 不列為通過 |

本文更新後的候選 SHA 會重跑完整 CI。該次結果記在 PR 說明與 handoff，不以上表代替。

S02.1 的 Chrome 收據（SHA-256 `d7a8a1d94f2260c165dc75750efddbf4da5b1f5e56ff2d9f931de0719aa71192`，artifact `ux5-uat-51733749320-1`）：

- `S02.1` 為 `PASS`，`BLOCKED` 0、略過 0。產品與工具 SHA 都是 `5f5c3231`。
- Google Chrome 159、1280／1440／1600×900、zh-TW，各 17 步通過，沒有寫入或外部請求，留有 18 張截圖。
- 兩筆原始收件的三個證據欄位都與回應一致。
- 收據整體是 `PARTIAL`：355 個案例只選跑這一個，`acceptance` 為 `NOT_RUN`。它只證明 S02.1 的清單、切換、重新整理與無權限畫面，不是 `ux_v5_acceptance_report`。

先前 `56fcfab3`（[51694261753](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51694261753)）、`720e50ad`（[51700799474](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51700799474)）的 `ux5-uat` 都失敗：離線收據 38 項失敗，S02.1 收據因 `different catalog intake` 為 `BLOCKED`。這些舊結果只作修正前對照。

## 需要其他卡配合（#569 時的狀況）

#620 已由組裝入口接入兩個埠與授權。以下保留當時的介面缺口供追溯，現況見文末的組裝退修與未驗範圍。

| 對象 | 內容 |
| --- | --- |
| UX5-DECISION：`apps/api/src/modules/pantheon_intake/plugin.py` | 仍未接線。UX5-DECISION 的 #563 已合併，但沒有改此檔，需由 Supervisor 指定承接的卡。內容：供應 `catalog:service_impact:read` 給 staff 的 `product_operator`、`research_supervisor`、`compliance_reviewer`、`compliance_supervisor`。合成模式目前要求 `runtime.catalog_service_links` 為空，需改接 `ServiceLinkPort.read(ServiceImpactRequest) -> ServiceLinkSnapshot \| None`。`CatalogSyncPort.read(CatalogSyncRequest)` 也尚未注入 |
| UX5-PROFILE、UX5-SUBSCRIPTION | 試合併時只有產生檔 `api/schema-index.json` 衝突。後合併者先同步 `origin/dev` 再重跑 `api/build_contracts.py` |

### `receipt.py` 的修正與驗證

`tests/e2e/ux5_uat/receipt.py` 已納入本卡 scope，`27c0548f` 提交下列差異。只改 `catalog_originals()`，仍是整份嚴格比對。三個欄位的預期值取自原始收件 `source`，不讀回應 `body`。

```diff
@@ def catalog_originals(world):
                         risk_disclosure_version=description["risk_disclosure_version"],
+                        display_rights=source["display_rights"],
                         **{"performance_" + k: source["performance_snapshot"][k] for k in
-                           ("as_of", "period_start", "period_end", "return_bps", "verified")})
+                           ("as_of", "period_start", "period_end", "return_bps", "verified",
+                            "fee_basis", "trade_evidence_ref")})
```

負例在 `tests/modules/catalog/test_ux5_receipt_evidence_fields.py`：三個欄位各自缺少、遭竄改共 6 項，另有 1 項正向。世界資料由 runner 的 `CatalogWorld` 經簽章收件產生，每個負例都先確認未改動的收件可通過，再分別改兩筆收件。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/modules/catalog/test_ux5_receipt_evidence_fields.py
PYTHONPATH=.:apps/api/src python3 -m pytest -q tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py
```

| `receipt.py` 版本 | 新測試結果 | 說明 |
| --- | --- | --- |
| 修正前（`f571c5af`） | 7 失敗 | 正常收件也被拒，原缺陷重現 |
| 修正後（`27c0548f`） | 7 通過 | 6 個負例都以 `different catalog intake` 拒絕 |
| 變異檢查：三欄預期值改抄 `body`，未提交 | 3 失敗、4 通過 | 三個竄改負例會漏放而失敗，所以這組測試能擋下抄回應的寫法 |

## 接續 #569 的回歸與驗收（2026-12-26）

從 `601142f7838ef55a97fc3e9dbaa98022c19bc6d9` 接手，沿用上方逐步對照和 DEV 至 DEV-15 的交付。前候選因合併衝突退回。下列兩個行為缺陷由接手檢查發現。最後一次歸檔沒有未提交的產品差異，更早的拆檔與 QA 草稿保留作對照。可重跑的回歸在 [HTTP 契約測試](test_ux5_catalog_contract.py)，使用正式路由、合成身分和合成來源。

| 觸發情境或驗收項 | 原始碼依據與修改位置 | 舊版重現與修正版結果 | 執行證據 | 未驗範圍 |
| --- | --- | --- | --- | --- |
| 主機時區為台北 | `catalog/service.py` 的 `_time` 共用 `wire_time` | `601142f7` 員工清單、歷史與會員清單的時點帶 +08:00，`bebfc0c6` 同一瞬間輸出 UTC Z | `page_times` 退出 1 → 0 | 時區切換使用支援 tzset 的主機 |
| 已上架 v2，暫停後恢復待同步或遭拒 | `catalog/listing.py` 的 `customer_record` 同時供 `list_public` 和 `staff_facts` 使用 | `601142f7` 和 `abcdc273` 錯誤顯示舊版。自 `41929d01` 起兩種狀態都不可見，收到新回執才顯示 v2。一般改版待同步仍可保留有效前版 | `exchanges_and_events` 退出 1 → 0，核對 12 條路由的請求、回應及目錄事件 | 合成回執 |
| S02.2 與三條流程原只有 DOM 驗證 | [瀏覽器測試](../../../apps/admin/tests/catalog-layout.test.mjs) 使用建置後的 App 和 `catalog-host.mjs` | `d2e42cc4` 的 Hosted Chrome 在 1440×900 繁中環境走通 A、B、C，含拒絕、未知查原筆、恢復與六個版面檢查點 | [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51932770240/job/160565406720) 退出 0 | 合成埠與 TestClient，未接正式身分 |
| 組裝後的影響查詢 | 上方 M05 `pantheon_intake/plugin.py` 仍缺 scope、關聯與同步埠 | QA5 注入 resolver 的正例通過，組裝負例仍回 403 | `composed_host_still_refuses_the_unassigned_scope` | 待該檔負責人接線，未放寬權限 |
| `operational_acceptance_sha` | 實際合併版 | 尚未合併 | 未執行 | 必須記錄 merge SHA |
| `ux_v5_acceptance_report` | Windows 1440×900，S02.1、S02.2 和 UC-02 全流程 | 尚無合併版報告 | 未執行 | 需重建合併版並驗證實際組裝 |

重現舊版只把測試檔複製到獨立副本。固定 UTC 使第二個案例能到達恢復步驟，第一個案例自行設定台北時區。

```bash
export PYTHONPATH=.:apps/api/src
copy=$(mktemp -d)
git archive 601142f7838ef55a97fc3e9dbaa98022c19bc6d9 | tar -x -C "$copy"
testfile=tests/modules/catalog/test_ux5_catalog_contract.py
cp "$testfile" "$copy/$testfile"
(cd "$copy" && TZ=UTC python3 -m pytest -q -p no:cacheprovider "$testfile" --tb=short)
python3 -m pytest -q -p no:cacheprovider "$testfile" tests/modules/catalog/test_ux5_catalog_subflow_behavior.py
```

舊版 2 失敗，`d2e42cc49152806603fc329cf8b45658ad18679a` 連同子流程 31 通過。該版 [CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51932770240) 六項通過，catalog 371 通過，Node 3569 通過且無略過。S02.1 唯讀收據仍為部分驗證。Windows 合成畫面可在建置後設 `$env:CATALOG_SCREENSHOTS` 為輸出目錄，再執行 `node --test apps/admin/tests/catalog-layout.test.mjs`，依 checkout SHA 留圖。

首次同步由 `8bc15462` 比較 `601142f7` 與 `2e94ae10`，從合併後的 `api/build_contracts.py` 產生 `abcdc273`。#606 進入 dev 後再以 `2e94ae10` 比較 `d2e42cc4` 和 `bbf3943e`，僅 `api/schema-index.json` 衝突。兩輪都逐鍵比較 OpenAPI 操作、operation-catalog、schema、fixture 和事件的完整值。相對基準只有單方改動時保留該方，沒有雙方不一致或遺漏。第二輪操作 281、schema 529、fixture 281、事件 74。每輪確切候選 SHA、命令與各自的 CI 見 [PR #569](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/569)。

### #569 最後一輪驗證與分支交接（2026-12-26）

[PR #569](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/569) 的來源分支為 `claude2/ux5-catalog`。基準為 `bbf3943ec4b0f4f7c337aa195a81c73bf6b945a2`，受測版本為 `23c3eb112ed0900e7625ea48b68f9aae93559ae5`。接手的 `codex/ux5-catalog` 已保留該提交及前次合併歷史。下表記錄 [51937039136](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937039136) 的六項成功結果及同版 VM 驗證。新分支交審的 SHA、CI 與獨審結論另以對應 PR 和任務紀錄為準。

| 驗證 | 版次、指令或證據 | 實際結果與範圍 |
| --- | --- | --- |
| UTC 格式、恢復回執、三條子流程與收據欄位 | 上節的隔離副本命令及下方第一條 pytest | `601142f7` 重現兩項失敗，退出 1。`23c3eb11` 38 過，退出 0，含六個證據缺漏／改值負例 |
| 組裝權限與合成流程 | VM，Python 3.12.3，QA4、QA5 | 18 過，退出 0。組裝後四個員工角色的服務影響查詢均為 403，正例使用合成授權與關聯 |
| VM 收據與畫面 | 下方收據、建置與 Node 22.23.5 命令 | 收據 118 過，含上述七個收據案例。建置成功，Node 234 過、2 略過，均退出 0。兩個瀏覽器案例在 hosted 執行 |
| 契約與資料庫提案 | 產生器 parity、契約、文件、SQL 語法與乾淨副本公開庫檢查 | 均退出 0。281 項操作、529 個 schema、74 個事件。與兩個 parent 依共同基準逐鍵比對無遺漏 |
| 模組與 QA | [contracts-and-documentation](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937039136/job/160578859027)，`python scripts/run_module_tests.py qa` | 目錄 371 過、QA 451 過，兩組均無略過。33 組合計 6280 過、153 預期失敗、0 略過、0 失敗 |
| PostgreSQL 16 | [database-runtime-and-isolation](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937039136/job/160578858771)，`pg16-module-storage-51937039136-1` | 目錄五檔合計 252 過、0 略過。依序套用 migrations、M05/002、catalog-persistence.sql，未部署 |
| S02.1、S02.2 及 A／B／C | [ux5-uat](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937039136/job/160578859061)，`catalog-layout.test.mjs` | 直接 checkout `23c3eb11`。Chrome 1440×900 繁中六處核對來源、權限不足、同步未知、風險變更、限制與恢復。Node 3572 過、0 略過，離線 1185 過。另三個瀏覽器 job 只涵蓋診斷與退款 |

資料庫和模組 job 的 checkout 為 GitHub 試合併 `4a10df30da7f3793191948d00914e68ebeb96450`。以 `git rev-parse <sha>^{tree}` 核對，與 `23c3eb11` 的樹均為 `c266e32bbcec9ec58de5b1182c75578edd1525d0`。試合併不作為實際合併證據。

[ux5-uat-51937039136-1](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51937039136/artifacts/17907837754) 的 `catalog/receipt.json` SHA-256 為 `3529d352c11ec9fc0f64d1ee702245ae84a0c8a26117d6765e703d256429a4a0`。該收據僅選跑 S02.1，1 過、354 未執行，整體 `PARTIAL`，驗收 `NOT_RUN`。S02.2 互動見上述 Node job 的第 13 個測試。

```bash
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/catalog/test_ux5_catalog_{contract,subflow_behavior}.py tests/modules/catalog/test_ux5_receipt_evidence_fields.py
python3 -m pytest -q -rs -p no:cacheprovider --tb=short qa/test_ux_v{5,4}_catalog.py
python3 -m pytest -q -rs -p no:cacheprovider --tb=short tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py tests/modules/catalog/test_ux5_receipt_evidence_fields.py
npm run build --prefix apps/admin
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/{foundation,catalog-layout,catalog-subflows}.test.mjs tests/modules/catalog/ux5-*.test.mjs
for check in validate_contracts check_contract_generator_parity validate_docs validate_sql check_public_repository; do python3 "scripts/$check.py" || exit 1; done
```

### #611 清單來源欄位分行（S02.1／UC-02-A 第 1 步）

檢視 `1c6812256ecb008bd748796157d61ce1174598bd` 的 [Chrome 原件](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51942868629/artifacts/17910168822) 時，`catalog/catalog-list-1440.png` 中的 Agent ID 和 Pool ID 連寫，模型名稱與策略、風險時點與績效補充也未分隔。該版 [CI](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51942868629) 六項通過，但當時只檢查頁寬與操作。收據 SHA-256 為 `78ea0006b65338a64a5db31e4619577ebc0c590fb57b8142f1b1ed70eac1ccca`，兩份 JSON 及 18 張畫面均與收據雜湊相符。

| 觸發與位置 | 修正邊界 | 前後驗證 | 證據與限制 |
| --- | --- | --- | --- |
| `CatalogWorkbench.tsx` 的資料列將主值與次要值放在同一格 | `features/catalog/styles.css` 只對目錄主清單下一層的 `small` 分行。保留資料值與收據核對規則 | `1c681225` 三格均為 inline，以下探針退出 1。修正後三格均為 block，退出 0 | 新增 `apps/admin/tests/catalog-layout.test.mjs` 的 Chrome 斷言，透過 `innerText` 檢查實際分行。最終 SHA、截圖及 CI 結果見 [#611](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/611) |

以下在倉庫根目錄以 Node 22 和 Python 3.12 執行，沿用正式 App 的建置產物與合成資料。此探針只驗證套用的樣式。

```bash
node --input-type=module <<'JS'
import test from "node:test"
import assert from "node:assert/strict"
import { mount, css } from "./apps/admin/tests/catalog-host.mjs"
test("S02.1 separates primary text from source details", async t => {
  const ui = await mount(t, { prepare: 'source("model-a")' })
  const style = ui.document.createElement("style")
  style.textContent = css
  ui.document.head.append(style)
  const cells = Array.from(ui.row("model-a").cells).slice(0, 3)
  const displays = cells.map(c => ui.window.getComputedStyle(c.querySelector("small")).display || "inline")
  assert.deepEqual(displays, ["block", "block", "block"])
})
JS
```

## #611 合併後組裝退修與 [#620](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/620) 回歸

Antigravity 的驗收退回 `28e1bb6856004afab6ab3e9ea2247dd5` 對照候選 `bb06bbfcff996f4eeb6e54e231bb05d95074bd86` 和合併版 `ba4395ebee7faac5c295f98ecfe0f125a1219f93`。以下重跑使用後者的隔離副本。#620 共同基準為 `63967ad1e6b3ffa1c912bcd569de1517384bf50f`，實作檢查版為 `7d894a23055549ea3ca0e21fecc071aecaed9a07`。完整交審 SHA、同版 CI 和獨審結果依 #620 及任務卡的候選紀錄。前文 #569 與 #611 的結果保留為歷史對照。

| 觸發情境 | 原始碼與修正邊界 | 重現與驗證 | 限制 |
| --- | --- | --- | --- |
| A-4/5 核定但外部狀態未知 | `catalog/listing.py::customer_record` 同時供員工與會員查詢使用。所有模式都須有該次決定的有效回執。組裝入口為 `PlatformRuntime.include_router`、`catalog/http.py::bind_runtime` 與 `catalog/composition.py::bind_catalog` | 原探針在合併版得到 `unknown/not_connected`、員工 false、會員 [1]。修正後為 `unknown/no_receipt`、false、[]。QA4 `catalog_full_http_review_history_and_pause_flow` 再確認收到回執才看見 v1。未接埠、暫停後恢復待查及拒絕見 `test_ux5_catalog_contract.py` | 僅測查原筆。傳輸成功不建立外部接受回執，不簽署或發布研究 |
| B-2/3、C-1/4/5 影響與恢復入口 | `app.py::ScopedPrincipal` 綁定簽發時職務。合成四人各有明確授權，`PeopleAuthenticator` 每次重算職務。`platform_context` 固定租戶並傳遞精確集合，原 M05 簽章入口不變。`SyntheticServiceLinks.read` 另查現職與查詢目的 | 原探針四角色的兩個查詢全為 403，修正後均 200。QA5 `composed_scopes_and_people_revocation` 驗證真實人員調職、缺 scope、字串、停權與異租戶拒絕。`composed_resume` 驗證風險確認、終止排除、未同步不重開與不補發 | 未提供關聯快照時顯示未知。正式角色授權政策 TBD |
| B-4 M05 事件未收集、轉送後可能錯送研究驗證 | `synthetic_projections.py::_M05Repositories` 合併唯讀 outbox，保留兩個獨立命令庫。`workers/tasks/catalog/consumer.py::CatalogConsumer` 依登錄的收件模組、租戶、schema、雜湊與物件檢查目錄事件，其他彙總交原消費者 | 4 筆上架事件原轉送 0 筆，修正後 4 筆。QA5 `composed_catalog_relay_preserves_intake_and_does_not_reassess_copy` 在 `f0bbc6ab757a76d9a1f9ac334daec100deac012d` 為 0/10，退出 1。在 `c921bd90988529e7ce886ef281a6cab2117fd5fd` 加恢復共 2 過，退出 0。文案 10/10、零重評、零研究驗證工作 | 合成世界的收件去重只在該程序內有效 |
| B-4 合法重大變更被 M03 拒收 | `bind_catalog_matching` 把目錄事件接到 M03 的 `_CatalogMatchingInputs`。先核對原始 M05 outbox，再由 M02 契約服務或 M01 待簽申辦取得同租戶客戶。到生效時間才向該客戶提供新版輸入。原 `MatchingService.refresh_tracked` 負責評估、歷史、稽核及 outbox | 在 `c921bd90` 經正式 HTTP 核定後，M03 回 failed，退出 1。`1af47f8cb4dbf22c926dc57e0b1e8c5168a5d6d1` 有效服務 1 過。`58c5a1eb89f4e1da035215c7e22caa9565ce9dcc` 的 `composed_material_change_reassesses_only_linked_customers_at_effective_time` 兩種關聯均過，退出 0。生效前零變更，生效後原評估保留，該客戶新增一版與各一筆稽核和事件。另一客戶完全不變。重送不重複，改租戶、物件、雜湊或原信封遭拒 | 原探針最後一筆來自另一個獨立的 QA 庫，沒有同庫來源和可查客戶，從 `unsupported_event_type` 變為 `retry/catalog_source_unavailable`。不列入成功重評。正例使用同一組裝世界的簽章收件與真實申辦流程 |
| 獨立載入目錄時的循環匯入 | 把帶 scope 的身分類型移至 `longhao_platform/app.py`，讓目錄服務的常數無須匯入平台 | `58c5a1eb` 單獨匯入退出 1，Node 87 過、39 失敗。`7d894a23` 匯入退出 0 | 首輪 Node 的錯誤摘要管線提前關閉，shell 退出 141。依 TAP 結尾計算失敗項目 |
| `operational_acceptance_sha` | 需使用本輪實際合併 SHA 複驗組裝 | 待合併 | #611 已退回，#620 的測試合併不可替代實際合併 |
| `ux_v5_acceptance_report` | 需於 #620 附同一合併版報告，含 Windows 1440×900 繁中行為 | 待合併及驗收 | DOM、舊版畫面與局部瀏覽器收據均不能替代 |

### 重現與命令

原裁決探針只在最後一行加印回傳值。於修復版根目錄執行，使用相同探針讀兩版正式路由和組裝物件。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
d=$(mktemp -d)
mkdir "$d/old"
git archive ba4395ebee7faac5c295f98ecfe0f125a1219f93 | tar -x -C "$d/old"
cat > "$d/probe.py" <<'PY'
from contextlib import closing
from uuid import uuid4
from inspect import getclosurevars
import qa.test_ux_v5_catalog as q
from qa.test_ux_v4_catalog import review
from longhao_platform.synthetic_world import existing_world
def auth(who):
    return {"Authorization":"Bearer synthetic-"+who}
def probe(row,endpoint):
    path=q.BASE+"/"+row["id"]
    for who in q.STAFF:
        h=auth(who)
        res=c.get(path+"/"+endpoint,headers=h,params={"expected_version":row["version"],**q.binding(row)})
        print(who,c.get(path,headers=h).status_code,endpoint,res.status_code)
with closing(q.client.__wrapped__()) as f:
    c=next(f)
    rt=c.app.state.runtime
    world=existing_world(rt)
    ep,=[r.endpoint for t in rt.routers for r in t.routes if r.name=="list_portfolio_catalog"]
    svc=getclosurevars(ep).nonlocals["controller"].service
    x=q.signed_ingest(c,q.catalog_snapshot(str(uuid4()),source_version=1),uuid4().hex).json()
    for who,action in q.STEPS:
        x=review(c,x["id"],x["version"],who,action,uuid4().hex).json()
    probe(x,"service-impact")
    ids={e.event_id for e in svc.repository.snapshot().outbox.values()}
    world.relay()
    print("outbox/relay",len(ids),len(ids & {e["event_id"] for e in world.events}))
    h={**auth(q.STAFF[0]),"If-Match":'"%s"'%x["version"],"Idempotency-Key":uuid4().hex}
    sync=c.post(q.BASE+"/"+x["id"]+"/sync-checks",json={},headers=h).json()
    print(sync["sync_check"],sync["customer_visible"],[i["listing_version"] for i in c.get("/api/v1/member/catalog/portfolios",headers=auth("member-a")).json()["items"]])
    x=review(c,x["id"],x["version"],q.STAFF[3],"pause",uuid4().hex).json()
    probe(x,"resume-readiness")
with closing(q.adapter.__wrapped__()) as f:
    a=next(f)
    q.test_uc02_b_material_change_needs_a_current_plan_and_hands_over_affected_customers(a)
    event,=[e.envelope() for e in a.repository.snapshot().outbox.values() if e.event_type=="portfolio.catalog_reassessment_required"]
    rt.catalog.validate(event)
    print("services/apps",len(event["payload"]["affected_service_refs"]),len(event["payload"]["affected_application_refs"]))
    print(world.modules["M03"].consumer.consume(event))
PY
(cd "$d/old" && python3 -u "$d/probe.py")
python3 -u "$d/probe.py"
```

舊版退出 1，`7d894a23` 退出 0。以下命令沿用同一組環境變數。Python 3.12 與 Node 22.23.5。

```bash
python3 -c 'from modules.catalog import PortfolioCatalogService'
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v{4,5}_catalog.py qa/test_synthetic_world.py tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
python3 -m pytest -q -p no:cacheprovider --tb=short tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py tests/modules/catalog/test_ux5_receipt_evidence_fields.py
npm run build --prefix apps/admin
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
for check in validate_contracts check_contract_generator_parity validate_docs validate_sql; do python3 "scripts/$check.py" || exit 1; done
copy=$(mktemp -d)
git archive HEAD | tar -x -C "$copy"
git init -q "$copy"
(cd "$copy" && python3 scripts/check_public_repository.py)
```

### 回歸結果與版本

| 位置與版本 | 實際結果 | 範圍與未執行項 |
| --- | --- | --- |
| VM，`7d894a23` | QA4、QA5、合成世界和目錄 370 過，3 項未選，1 則 Starlette 棄用警告。離線收據、執行器及欄位 118 過。兩組退出 0 | 第二組含第一組的收據欄位案例，數量不合計。兩個 PG 檔排除，另 3 項 PG 測試由 `-k` 排除。接手時 `f0bbc6ab` 的較窄回歸 243 過，當中一項 fixture 自動暫啟 PG，後續 PG 證據以 hosted 為準 |
| VM，`58c5a1eb` 建置、`7d894a23` DOM | 管理端建置退出 0，有 chunk 大小警告。修正循環匯入後 Node 126 過，0 失敗、0 跳過，退出 0 | 兩版間未變更前端。瀏覽器由 hosted 執行 |
| VM，`7d894a23` | 契約與產生器一致，281 個操作、529 個 schema、74 種事件。文件、SQL 語法（14 檔 2819 敘述）、空白與公開倉庫掃描（2492 檔）均過，退出 0 | 首次以無 Git metadata 的 archive 掃描退出 1，補暫存副本的 `git init` 後重跑。沿用 API、事件、RBAC 和資料表，沒有 migration 變更 |
| [Hosted PG16](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51966419935/job/160671194496)，試合併 `dfb6ea698fad0d765343578e55e656dabb943fe0` | checkout 與 `7d894a23` 同一 tree `aeed69cf75287295878082806b9a47beb2445a49`。56 檔 1525 項執行。目錄 host 11、recovery 27、resume command 74、HTTP 97、readiness 44，共 253 過、0 跳過、0 失敗、0 錯誤 | `pg16-module-storage-51966419935-1`。新增 `test_configured_receipt_and_impact_use_the_verified_grant_and_survive_restart` 用正式 schema、repository 和組裝路由。測試替身只提供身分與外部埠。偽造 header 仍 403，可信身分可查，接受回執重新啟動後仍可讀 |
| [Hosted UX5](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51966419935/job/160671194139)，`7d894a23` | 離線 1185 過，Node 3572 過、0 失敗、0 跳過。Chrome `catalog-layout.test.mjs` 於 1440×900 zh-TW 核對來源、拒絕、同步未知、風險、限制與恢復六態，頁面 1440/1440、畫面 1160/1160 | Linux，合成來源。獨立 S02.1 收據 `ux5-uat-51966419935-1/catalog/receipt.json` 雜湊 `d2f289506fc86ff509dbeb8995a00f3db9605540ab5a9d6fd183c216d15af88e`。1 PASS、354 NOT_RUN、PARTIAL、acceptance NOT_RUN。人工檢視 `catalog-initial-1440.png` 的來源、說明與風險版本。S02.2 的行為由上述 Node 瀏覽器測試覆蓋，無獨立整體驗收收據 |

`58c5a1eb` 的 [51966172128](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51966172128) 於下一版推送時取消。上表只列已跑完的檢查，交審版本的完整 CI 見 #620。四項員工授權限合成身分，目錄核定不給予任何對客建議、簽章或發布權。

### #620 全庫回歸的後續修正

[51969069866](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51969069866) 的分支版為 `74fe9c86531c0eb5ea880ad02b2bad4596df9b2f`，只比 `7d894a23` 多此驗收文件。試合併版 `6db6b6834b71ff51c57d620ad7bff57e8601d8be` 的另一個父版為 `befc8d464a1eda1cfafe210d59e307f2f82b6884`。試合併差異只有 AGENTS.md 和 project/deliverables.json。以下授權作法取代上表 `ScopedPrincipal` 的做法。

- [全庫工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51969069866/job/160679639966) 退出 1。目錄 373 過。復原 807 過、23 失敗，分布在 persistence 5、restore drill 9 和 trusted governance 9。QA 454 過、1 失敗。
- [PG16 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51969069866/job/160679639510) 使用上述試合併版，56 檔 1525 項執行，目錄 253 過、0 跳過、0 失敗。
- [UX5 工作](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51969069866/job/160679639910) 直接檢出 `74fe9c86`，離線 1185 過，Node 3572 過，0 失敗、0 跳過。S02.1／S02.2 六態 1440×900 zh-TW 通過。核對 `ux5-uat-51969069866-1/catalog/receipt.json` 的產品版和工具版相同，雜湊 `a7fe3c00084056ff2c1c5de600a439e30398e717aa9f6ec2bd02aa727df22765`。1 PASS、354 NOT_RUN，限 S02.1，整體驗收 NOT_RUN。另人工檢視清單及拒絕畫面。

| 發現 | 定位與修正邊界 | 驗證 | 未驗項 |
| --- | --- | --- | --- |
| 具目錄授權的人員在復原流程變成 401 | `modules/recovery/http.py` 和 `composition.py` 只接受原生 `Principal`。在 `e077bcb45d44e07f54cc654f2bc0caecb1fbbfa1` 移除子類別，`SyntheticPersona.principal` 保留原型別。授權由 `PlatformRuntime.catalog_scopes` 向可信簽發端查詢 People 核對後的完整身分。缺少查詢或傳回字串均無權。關聯埠另查現職及 scope | 下方第一組的復原案例在基準版過，`74fe9c86` 應回 500 但回 401。修正後復原與目錄撤權兩項均過。三個復原檔 45 過、8 項 hosted 未選、2 警告，退出 0。QA4 和 QA5 目錄 22 過、1 警告，退出 0 | 未變更復原端的型別與權限檢查。PG16 重啟及 hosted 復原重跑結果以新版本 CI 為準 |
| 公司展示核准後、同步回執前應否顯示 | `qa/test_ux_v4_compliance.py::test_shared_gate_at_candidate_catalog_public_entry[True]` 只核准公司展示權，缺少目錄回執卻預期一筆。公司資格與同步證明必須分別成立 | 基準版過，`74fe9c86` 回 200 空清單，原斷言失敗。`e077bcb4` 另用同一組裝與測試來源執行下方獨立探針，退出 0。資格未核准 403、目錄核准後仍 403、公司展示權核准 200 空清單、目錄回執確認 200 版本 1、公司授權來源失效 403 | 需由 Supervisor 將該共用測試加入本卡範圍。保留原正例，先驗證無回執時為空，再補 `probes.acknowledge(client, approved.json())`。探針未取代原測試 |

基準版 `63967ad1e6b3ffa1c912bcd569de1517384bf50f` 的 archive 執行第一組 2 過，退出 0。同一命令於 `74fe9c86` 為 2 失敗，退出 1。其餘命令在 `e077bcb4` 執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q --tb=short --disable-warnings -p no:cacheprovider tests/modules/recovery/test_ux5_trusted_governance.py::test_missing_events_roll_back 'qa/test_ux_v4_compliance.py::test_shared_gate_at_candidate_catalog_public_entry[True]'
python3 -m pytest -q --tb=short -p no:cacheprovider tests/modules/recovery/test_ux5_trusted_governance.py tests/modules/recovery/test_ux5_governance_composition.py tests/modules/recovery/test_ux5_governance_restore_drill.py -k 'not hosted'
python3 -m pytest -q --tb=short -p no:cacheprovider qa/test_ux_v4_catalog.py qa/test_ux_v5_catalog.py
python3 - <<'PY'
from uuid import uuid4
from qa import test_ux_v4_catalog as probes
from qa.test_ux_v4_compliance import (
    CompanyAuthorityFixture, PlatformRuntime, PlatformConfig, TestClient,
    create_app, MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY, problem,
)
authority = CompanyAuthorityFixture()
runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority)
with TestClient(create_app(runtime)) as client:
    path = "/api/v1/member/catalog/portfolios"
    def member():
        return client.get(path, headers={"Authorization": "Bearer synthetic-member-a"})
    def denied():
        problem(member(), 403, "COMPANY_CAPABILITY_NOT_APPROVED")
    denied()
    created = probes.ingest(client, probes.catalog_snapshot(str(uuid4()), source_version=1), "gate-source")
    assert created.status_code == 202
    record = created.json()["id"]
    for version, actor, action in ((1, "product-operator","product_verified"), (2,"research-supervisor","research_verified"), (3,"compliance-reviewer","compliance_approved")):
        approved = probes.review(client, record, version, actor, action, f"gate-{version}")
        assert approved.status_code == 200
    denied()
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
    pending = member()
    assert pending.status_code == 200 and pending.json()["items"] == []
    probes.acknowledge(client, approved.json())
    visible = member()
    assert visible.status_code == 200 and [r["listing_version"] for r in visible.json()["items"]] == [1]
    authority.unavailable = True
    denied()
    print("403 -> 403 -> 200 [] -> 200 [1] -> 403")
PY
```

<a id="pr620-recheck"></a>

## #620 組裝與共用契約複驗（2026-12-27）

沿用退修 `28e1bb6856004afab6ab3e9ea2247dd5` 和前手 `d99b597ff01c9885549181221a3a3ab3ef0809a8`。
`9f524b588cb674e93d78fbbc6bddaed096ae64c8` 只改共用測試，`33cb39ed2ddcac3e955f57aee6310f6f7ead34c9` 一般合併
`origin/dev` 的 `45780a121279f1521a0f1c13a322b7e811650ea7`，沒有共用契約衝突。
以下實作版為 `11e1249a85fb4eb8e199fdc13ae3349feda575ca`。最終文件版 SHA、各組回歸結束碼、同版 CI 及獨審進度見
[PR #620](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/620)。舊 run 51976930553/1 僅屬 `d99b597f`。

| 觸發與退修項 | 正式入口及本次核對 | 重現與修正版證據 | 未驗範圍 |
| --- | --- | --- | --- |
| A-4/5 公司展示核准後立刻期待一筆 | `qa/test_ux_v4_compliance.py::test_shared_gate_at_candidate_catalog_public_entry` 經公司授權閘門與會員 GET。用 QA4 `acknowledge` 對原決定查回執後，另將公司權限縮至僅啟用服務 | `d99b597f` 的 True 因 200 空清單失敗，False 通過，退出 1。相同產品程式僅替換該測試，兩項通過，退出 0。上節獨立探針在實作版另驗授權來源中斷，退出 0。兩種拒絕序列均為 403 → 403 → 200 [] → 200 [1] → 403 | 單獨核准公司展示或核准產品仍不足以展示。公司核准與回執均為合成 |
| A-4/5 同步與兩端可見性 | `bind_catalog` 分別接合成或設定式 `CatalogSyncPort`，`staff_facts`、`list_public` 共用 `customer_record`。查原筆與傳輸收件分開 | 重跑上方原裁決探針，`ba4395eb` 為 not_connected、false、[1]，實作版為 no_receipt、false、[]。QA4 再讀版本 1，拒絕及恢復情境見 HTTP 契約測試 | 正式 LegendFlow 回執未驗。設定式主機重啟須看同版 hosted PG16 |
| B-2/3、C-1/4/5 服務影響與撤權 | `PeopleAuthenticator.authenticate` 每次重算現職，`PlatformRuntime.catalog_scopes` 只讀可信簽發端對完整 Principal 的集合。`SyntheticServiceLinks.read` 再核對身分、用途及現職。沒有依角色名稱補 scope | 原探針四角色詳情 200，影響／恢復查詢各四筆 403 → 全部 200。QA5 `composed_scopes_and_people_revocation` 覆蓋無權、字串偽裝、調職、停權及跨租戶。`composed_resume` 覆蓋未確認風險 409、企圖恢復終止服務 409、只恢復有效範圍、無關模型不中斷 | 合成人事與服務關聯。正式授權與服務關聯來源待接 |
| B-4 轉送、重送與精確重評 | `_M05Repositories` 合併讀取兩個 outbox，`CatalogConsumer` 分流，`_CatalogMatchingInputs` 核對來源後由 M03 `refresh_tracked` 重評 | 原探針 0/4 → 4/4。獨立 QA 庫的另一事件原為 unsupported_event_type（退出 1），現為 retry/catalog_source_unavailable（退出 0），不可算完成。QA5 的同庫正例分別從有效服務與待簽申辦經簽章收件、核准與 relay 到 M03，核對生效前零變更、生效後僅該客戶新增評估、稽核及事件各一筆，重送不重複。純文案另核對 10/10 轉送、零重評 | 限組裝的合成世界，獨立 worker 與正式持久排程仍待整合 |
| OPS G3 原件查詢寫出事件回 500 | 套用 `bc5864775d31b2204734fa6bf515e1c309d45c33` 的 `database/proposals/ux-v5/ops/recovery-kind.patch`。`api/build_contracts.py` 讓查詢、摘要、詳情與事件 kind 共用 RECOVERY_KIND，保留舊四值並加 publication、legendflow_sync | OPS 隔離副本原 2 敗 2 過，兩類均在 payload/kind 回 500，退出 1。只套入實作版三個契約檔後，原四項及 G3/G9/G18 共 9 過、23 未選、退出 0。含權限拒絕、查詢期間版本競爭、重試不重送 | 此分支只承接契約。現有 `recovery/sources.py::READ_ROLES` 仍為四類，兩種新查詢的處理程式與角色由 UX5-OPS 交付。未向外部送件 |
| operational_acceptance_sha | 待本輪實際合併版，重驗上列組裝、恢復及 PG16 | 未提交，無實際合併 SHA | 不採用 #611、分支或 GitHub 試合併 |
| ux_v5_acceptance_report | 同一合併版 Windows 1440×900 zh-TW，S02.1／S02.2 與 A/B/C，含權限拒絕、未知查原筆及恢復 | 未提交。以本檔前述 Windows 命令保留 SHA 目錄與畫面原件，另附組裝結果和未接項 | VM 不跑瀏覽器或服務，離線收據、DOM 及 Linux Chrome 都不能替代 Windows 原件 |

搜尋會員路由、操作識別、`list_public`、`customer_visible` 及 QA4 引用。QA4、QA5、SF、HTTP 契約與
`apps/admin/tests/catalog-host.mjs` 的正例已使用回執，或斷言待查時不可見。Foundation、分析、Decision、
UX4 Windows 和 UX5 runner 的共用資料只用於收件、員工查詢或審查。未找到其他需提前交接的相同斷言。

### 同版對照與兩個撤權測試

在 `f3fb54627f0747f74093c2deac2488ad2a32492e` 的隔離副本，僅將
`qa/test_ux_v4_compliance.py` 換回 `d99b597f`，共用測試 1 敗 1 過（退出 1，空清單被當成應有一筆）。
原樣 checkout 的共用兩項、QA4 全程與 QA5 五項組裝合計 8 過、8 未選，退出 0。
管理端建置通過，有 chunk 大小警告。DOM 126 過、零略過，退出 0。

目錄組首次跑出 368 過、2 敗、3 未選，退出 1。兩個失敗亦在 `f3fb5462` 各自重現。
`e077bcb4` 保留原生 Principal 後，以下兩個測試仍以 `replace(..., scopes=...)` 建立身分，
在進入 HTTP 前就拋出 TypeError。這是測試準備失敗，不能證明撤權有效。
全庫搜尋 `issuer._principals` 及 `scopes=` 確認只有這兩處。其他目錄測試使用有 scopes 欄位的 ActorContext。

| 原測試 | `4d540e76b255ccb52ff7e3022ef3c3dad18cc68b` 的修正與實測 |
| --- | --- |
| `test_ux5_service_impact_http.py::test_composed_issuer_without_scope_rejects_header` | 同一研究主管查詢 200，從簽發端移除該 Principal 的授權後，加上 X-Scopes 仍為 403 forbidden |
| `test_ux5_resume_http.py::test_composed_revoked_grant_cannot_be_replaced_by_a_header` | 先確認法遵主管有精確授權，再移除簽發端的授權。偽造 X-Scopes 的恢復條件 GET 及恢復 POST 均為 403 forbidden |

這兩項合跑 2 過、退出 0。未改授權判斷或角色。其後 `b940d0515fcf1157460966110426f676f6cd40c0`
一般合併 `cee8d164daae97ce22281425637b6d55ffc498a4`，只帶入調度工具差異。最新完整回歸見 PR #620。

### 可重跑命令

沿用上節環境與兩個探針。以下在最終 checkout 執行。舊版以 `git archive` 隔離，不切換工作樹。
目錄回歸排除兩個 PG 檔與三個 PG 案例，另跑不開監聽埠的離線收據。復原組不啟動 PG。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
gate=qa/test_ux_v4_compliance.py::test_shared_gate_at_candidate_catalog_public_entry
old=$(mktemp -d)
git archive d99b597ff01c9885549181221a3a3ab3ef0809a8 | tar -x -C "$old"
(cd "$old" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider "$gate")
python3 -m pytest -q --tb=short -rs -p no:cacheprovider "$gate"
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/catalog/test_ux5_resume_http.py::test_composed_revoked_grant_cannot_be_replaced_by_a_header tests/modules/catalog/test_ux5_service_impact_http.py::test_composed_issuer_without_scope_rejects_header
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v{4,5}_catalog.py qa/test_synthetic_world.py tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_compliance.py qa/test_ux_v4_recovery.py qa/test_ux_v5_ops.py tests/modules/recovery/test_ux5_{trusted_governance,governance_composition,governance_restore_drill}.py tests/modules/recovery/test_ux5_governance_persistence.py::test_memory_restart_loses_state_and_receipts tests/modules/recovery/test_ux5_governance_persistence.py::test_configured_store_unavailable_never_uses_memory -k 'not hosted'
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py
npm run build --prefix apps/admin && node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
```

共用契約在套提案前後均由 `scripts/check_contract_generator_parity.py` 確認。實作版在乾淨副本重建，
`api/`、`events/` 及 `mocks/` 和工作樹相同。相較基準只有產生器、OpenAPI 與
`operations.recovery_recorded.v1.schema.json` 改動。三處查詢參數、兩個回應結構及事件驗證均接受六值並拒絕 other。
契約 281 操作、529 schema、74 事件，正向 513、負向 533。文件、SQL 語法（14 檔 2819 敘述）、
乾淨副本公開庫掃描（2497 檔）與空白檢查皆退出 0。無 migration、RBAC、事件路由或 fixture 變更。

```bash
ops=$(mktemp -d)
git archive bc5864775d31b2204734fa6bf515e1c309d45c33 | tar -x -C "$ops"
(cd "$ops" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/recovery/test_unknown_originals.py)
git archive HEAD api/build_contracts.py api/openapi.yaml events/schemas/operations.recovery_recorded.v1.schema.json | tar -x -C "$ops"
(cd "$ops" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/recovery/{test_unknown_originals,probe_ux5_open_gaps}.py qa/test_ux_v5_ops.py -k 'expired_contract or unknown_original or g3_ or g18_')
for check in validate_contracts check_contract_generator_parity validate_docs validate_sql; do python3 "scripts/$check.py" || exit 1; done
```

## 未驗與 TBD

- 組裝後的合成流程已通過 QA4、QA5。透過既有 `PlatformRuntime` 和 `synthetic_projections` 接線，沿用 M05 的簽章驗證、M03 的匹配規則和 People 的職務檢查。未改 `pantheon_intake/plugin.py`、`types.py`、`synthetic_world.py` 或跨卡的 People、M03、M05 收件程式。
- 目錄事件由組裝後的 M03、M05 收件入口分流。直接呼叫獨立的 `M03EventConsumer` 和 `PantheonIntakeEventConsumer` 仍不支援目錄事件。正式佇列、跨程序去重與重評排程未接入或驗收。若需擴充獨立 worker，須由 Supervisor 協調 UX5-MATCH 與修改範圍。
- 合成來源的 Hosted Chrome 結果如上。合併版 Windows 驗收需另跑。
- 正式身分的 scope 發放對象、過期門檻、審查期限均為 TBD。
- 真實 Pantheon 與 LegendFlow 目錄同步未驗，測試使用合成來源與合成回執。
- `operational_acceptance_sha`、`ux_v5_acceptance_report` 仍缺件，需合併後補。

<a id="post620"></a>

## §0.7　#620 合併後退修、逐項複驗與交接（2026-12-27）

Antigravity 依驗收請求 `88dd66c514e2424f80482ab4ac83dfe8` 退回兩項新發現。前候選
`098a9524b0e28f3cacfa93c0d4277c17bf6e6e2c` 與 #620 合併版
`e72cfeef5146d271e76280a784ae54355ba84c32` 同樹。接回時本機、遠端與 #620 head 相同，只有既有未追蹤的
`apps/admin/node_modules` 連結。一般合併 `origin/dev` 後，`b1d43a4397e97f8a5945d4d3af779ffd977ff30b`
與基準 `230d4d6cb833e9ed94761f77fda6626f56f34b09` 零差異，保留 #617 的稽核投影。
反例先推到 `fa2e1875ced8ec6dafe20208c96e13cce8edcb6f`，其後才修產品碼。交審完整 SHA、PR head、同版 CI 與獨審以新 PR 和 handoff 記錄為準。

### 裁決、重現與修正邊界

以下 A 至 D 的命令見下節。A 在 #620 合併版只換入測試，8 個 HTTP 失敗、4 個 DOM 失敗，兩個命令各退出 1，沒有略過。B 至 D 使用同一套正式路由和元件，外部來源、身分、服務關聯、同步埠與記憶體儲存庫是合成測試環境。QA5 組裝案例經簽章收件與 People 授權。UI 以 JSDOM 掛載建置後的 App，經 TestClient 呼叫正式控制器，沒有開監聽埠。

| 退修觸發與對應步驟 | 正式資料與修改位置 | A 舊版實測 → 修正結果 | 證據及未驗界線 |
| --- | --- | --- | --- |
| ① A-E01、A-4/5、C-4/5。v1 暫停，v2 少展示權利，再從 v1 建立說明新版 | `listing.unresolved_quarantine` 只看相同租戶、模型的原始收件。最高來源仍隔離時不受遲到資料遮蔽。另辨識暫停後最後一筆隔離收件。說明版次大於 1 不算來源。核定前與交易內 `review.check_source`、`_compute_resume_readiness`、`project_resume_readiness` 共用此判斷 | 正常風險確認已回 409，舊核定卻回 200，回執後會員讀到 v1。倒序 v2 暫停後收到 v1 亦回 200。兩組現均可編輯並完成產品與研究核對，核定無論預設或逐件恢復都回 409 `catalog_snapshot_quarantined`。查未核定版回 409 `catalog_sync_not_applicable`，整個 store 相等，含審查、版號、冪等收據、稽核及 outbox。會員僅見另一模型 | B、D。QA5 `quarantine_blocks_copy_until_corrected_source_is_reviewed` 兩組，含 `resume-readiness` 原始阻擋 ID、staff GET 可退回與暫停。未改原草稿與來源原件 |
| ① v3 補完整證據，舊草稿不能代表 v3 | `service._is_routine` 將補證收件交審，`listing.source_change` 要求改審取代暫停版的新來源。`reopening_scope` 和 `resolve_resume_scope` 核對受影響清單 | 舊版已在 v1 錯誤開放。新版 v1 核定 409 `catalog_source_changed`，v3 逐件誤納終止服務 409，僅有效服務可恢復。查原筆未知不寫入，接受回執後才出現 v3。只一筆恢復，保留終止排除與待交付，不補發過時訊號，另一模型完整 GET 不變 | B、D。QA5 同案、UI `a quarantined source`，僅合成回執 |
| ① S02.1、S02.2，包括核定視窗開著才收到隔離 | `_staff_response` 與 `staff_facts` 回傳 `source_change` 和過濾後的 `allowed_actions`。`CatalogWorkbench` 傳入完整清單，`PortfolioSourceDetails.SourceChangeNotice` 依租戶、模型及指定收件 ID 在兩畫面顯示同一原因。`screens/catalog.tsx` 遇隔離拒絕重查原案 | 舊 DOM 經查回執讀到 `[["model-a",1,"copy-v2"]]`，審查途中亦等不到隔離錯誤。後端修正後的 `24c8831e` 另重現 409 後殘留舊按鈕。現兩畫面顯示隔離 v2、權利缺漏與不能核定，保留退回。途中 409 自動更新原審查，核定 POST 僅一次，沒有恢復或對客 | D。UI `a quarantined source`、`quarantine arriving`。真實瀏覽器另驗 |
| ② B-E01、C-2/3/5。暫停後連續純修字 | `listing.service_restriction` 以生效決定控制新訂閱，`_existing_services` 沿核定順序回查明確的暫停、處理方案或合法逐件恢復。排除尚未生效的核定、被取代後的操作與核定前草稿限制。兩畫面共用 `modelStatus.serviceStatus` | 舊版首輪丟失責任人，次輪將 `stop_new_advice` 或 `manual_review` 改為 `keep_active`。新版三輪仍保留限制及責任人。只在首次重開新售發出一筆 `keep_paused`，服務恢復清單空、重評 0、其他模型不變。兩輪 S02.2 送出與 S02.1 讀回皆顯示停止特定新建議及責任人 | C、D。QA5 `copy_inherits_restriction_and_owner_across_three_approvals`、UI `two copy approvals`。未據此推論曾實際錯發 |
| ② C-4/5 直接恢復與合法解除 | `POST /resumes` 的 `resume_scope` 與核定中的 `details.resume` 都納入。明確逐件恢復解除暫停的既有服務限制及原責任人，排除項仍按原事件個別保留 | 舊版直接 `keep_paused` 後修字使限制消失，直接 `resume_verified` 仍顯示舊暫停責任人。現兩種決定在原筆及再修字兩輪均一致，只一筆恢復，逐件清單與原決定一致 | C。SF `c_resume_then_copy_preserves_the_explicit_scope`，QA5 `verified_reopening_and_new_plan_after_copy`。無實際訊號或收費 |
| ② B-2/3/4、B-E02。重大變更方案、排程生效及再修字 | 依核定記錄的 `effective_at` 與 `treatment_plan.existing_services` 決定，單純修字沿用，不建立新方案 | 舊版修字後人工評估及停止特定新建議都變續行。新版生效前沿用前案，生效後按新方案，再修字不變。單次重大變更只交接原有效服務與待簽申辦一次，兩筆重大變更共兩次 | C、D。SF `b_only_effective_plans_change_inherited_scope`、QA5 `verified_reopening_and_new_plan_after_copy`、UI `correcting a material approval`。M03 生效與去重另見下表 |
| ① 資料庫對照測試仍用舊版號 | `test_ux5_postgres_recovery._refusals` 也先收到未驗證 v2 才核定 v1。改以未增加的版本 3 暫停，保留重複暫停的負例，另斷言兩次隔離拒絕 | 記憶體路徑用舊版號連得兩次 412，缺少狀態拒絕，斷言退出 1。新測試核定 409、暫停 200 版號 4、再暫停 409 `catalog_state_transition_invalid`，退出 0 | E。只核對本機記憶體參照結果。PG16 必須在代管工作使用正式提案及儲存庫重跑 |

### A 至 E 最小重現命令

在本 repo 根目錄執行。A 的兩個失敗命令分開讀退出碼。B 的來源修正版為
`5bbfe99f1a4300755a245912d9c2787f96941517`，17 過、148 未選。C 的限制修正版為
`f229cc8834dc908847a9aa4f204ba410e8e2ed67`，7 過、43 未選。D 的修正版為
`7596e113f3e5ae294fcabd0875651a994531f235`，4 過。三條均退出 0。E 修正版為
`066573b68a1ff8c5941e736531b8c68e152b12f9`，測試版號前後對照使用相同產品邏輯。
上述檢查在各次提交前的相同檔案內容執行。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
old=$(mktemp -d)
git archive e72cfeef5146d271e76280a784ae54355ba84c32 | tar -x -C "$old"
git archive 8e369d6897afb4ba74db9804e7b452d0771aa25c qa/test_ux_v5_catalog.py tests/modules/catalog/test_ux5_catalog_subflow_behavior.py apps/admin/tests/catalog-subflows.test.mjs | tar -x -C "$old"
ln -s "$(realpath apps/admin/node_modules)" "$old/apps/admin/node_modules"
# A
(cd "$old" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v5_catalog.py tests/modules/catalog/test_ux5_catalog_subflow_behavior.py -k 'quarantine_blocks_copy or inherits_restriction or verified_reopening or resume_then_copy or effective_plans')
(cd "$old" && node --test --test-reporter=tap --test-name-pattern='lineage' apps/admin/tests/catalog-subflows.test.mjs)
# B
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v5_catalog.py tests/modules/catalog/test_ux5_resume_{readiness,command}.py tests/modules/catalog/test_ux5_catalog_subflow_behavior.py -k '(quarantine or g01 or g07 or g12 or newer_usable or fenced_receipt) and not postgres'
# C
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/catalog/test_ux5_catalog_subflow_behavior.py qa/test_ux_v5_catalog.py -k 'resume_then_copy or effective_plans or inherits or verified_reopening or scheduled'
# D
node --test --test-reporter=tap --test-name-pattern='lineage' apps/admin/tests/catalog-subflows.test.mjs
# E
PYTHONPATH=.:apps/api/src:tests/modules/catalog python3 - <<'PY'
import test_ux5_postgres_recovery as p
local = p.PortfolioCatalogService(p.CatalogRepository())
outcomes = p._refusals(lambda: local)[0]
print(outcomes[11:16])
assert ("StaleVersionError", 412, "stale_version", 2) in outcomes
assert ("ConflictError", 409, "catalog_snapshot_quarantined", None) == outcomes[11]
assert "catalog_state_transition_invalid" in {o[2] for o in outcomes}
assert outcomes.count(("ConflictError", 409, "catalog_snapshot_quarantined", None)) == 2
assert (200, '"4"', "paused", False) in outcomes
PY
```

### 全部流程、例外及畫面複核清單

依 `440793a2bfeb10e4de378e16ebeac3c19ca7b7a2:docs/ux-v5/text/{UC_02,S02_1,S02_2}.txt` 與工作包核對。
[UX4 逐項差異](#子流程步驟) 及 [專屬狀態](#畫面專屬狀態) 保留原狀態與既有測試，下表列出本次複核點。①② 對應上節裁決。所有操作從 `/catalog`、目錄 HTTP 或對應正式服務進入。

| 步驟／例外 | 畫面 | 現行判斷及終態 | 複核證據 |
| --- | --- | --- | --- |
| A-1 | S02.1 | 來源、Agent、另一投資公司法人、Pool、績效性質、費用、交易證據與展示權利分欄 | UI A-N01、A-E01，SF G04、G14 |
| A-2 | S02.1 → S02.2 | 產品角色送審凍結來源、對客說明與揭露版，未核定不可見 | UI A-N01，SF `a_n01_staff_approval` |
| A-3 | S02.2 | 研究核對與法遵分權，比對差異，退修必填具體項目 | UI A-E02、`approvable`、`access` |
| A-4 | S02.2 | 來源變更須重比，隔離阻擋核定，可指定未來生效時間 | SF G01、G03，UI `source changed`、① |
| A-5 | S02.1 | 按原決定查回執，未知不重送，需公司展示權且核定已生效 | SF G02，UI A-N01、①，QA4、法遵共用閘門 |
| A-E01 | S02.1／S02.2 | 缺證來源不可送審，歷史原件保留。舊說明可修但不能繞過新來源隔離 | SF G04、G14，QA5 及 UI ① |
| A-E02 | S02.1 → S02.2 | 退回修字另存版次，原 Pool 不變，重新三角審查 | SF G05、`a_e02_returned_description`，UI A-E02 |
| B-1 | S02.1 | 僅更新指標的收件只留存，編輯草稿不覆蓋已核定版本 | SF G07，UI B-E01 |
| B-2 | S02.2 | 比對風險、揭露、適合度及契約變更，不得調降重大分類 | SF G08，UI B-N01 |
| B-3 | S02.2 | 核對有效服務、待簽申辦、待交付與受影響範圍摘要，重大變更未決不核定 | SF G09，QA5 `uc02_b_material_change`，UI B-E02 |
| B-4 | S02.1 | 按生效批次交接 M03，只重評關聯客戶，保留歷史與其他模型，重送不重複 | SF G06，QA5 `composed_material_change_reassesses_only_linked_customers_at_effective_time` 兩組 |
| B-E01 | S02.1／S02.2 | 純文案不發重評，不解除既有限制 | QA5 `composed_catalog_relay_preserves_intake_and_does_not_reassess_copy`、② |
| B-E02 | S02.1／S02.2 | 先限制新推薦，核對契約依據、通知與排除名單後再核定，後續修字沿用方案 | UI B-E02、`correcting a material approval`，SF G09、② |
| C-1 | S02.1 | 只查同租戶與模型的影響，缺權或來源不明不能當作零件 | SF G10、G13，QA5 `composed_scopes_and_people_revocation`，UI `access` |
| C-2 | S02.2 | 新售和既有服務分開選，停止特定建議須契約、通知依據，保留責任人 | UI C-N01、`two copy approvals`，SF G10 |
| C-3 | S02.1 | 暫停不刪歷史，限制按生效決定承接，其他模型不變 | SF `c_n01_pause_model_a`，QA5 及 UI ② |
| C-4 | S02.2 | 來源、風險確認、展示權利、期限與恢復範圍分別核對，技術回復不自動開放 | SF G11、G12，`test_ux5_resume_readiness.py`、`test_ux5_resume_command.py`、① |
| C-5 | S02.1 | 按核准時間只恢復有效清單，不補過時訊號。保持限制與逐件解除均可查 | SF G15，QA5 `composed_resume`、①② |
| C-E01 | S02.2 | 來源已復原但風險未清時維持暫停，研究主管確認後法遵另決 | UI C-E01，SF `c_e01_source_recovered`、G11、G12 |
| C-E02 | S02.2 → S02.1 | 終止或已退訂者不得恢復，不自動重啟收費 | SF `c_e02_services_ended`、G13，UI C-E01 末段，QA5 ① |
| S02.1 四態 | 待審、資料暫不可得、來源未驗證、暫停新訂閱 | 待核對角色與缺項、最後可靠時點、來源隔離與補證、歷史及有效限制 | UI A-N01、`performance unavailable`、A-E01、C-N01、①② |
| S02.2 四態 | 可核定、來源改變、權限不足、同步未知 | 只提供伺服器允許的動作，展示範圍與阻擋，未知查原筆。目錄核定不取代分析師逐次確認 | UI `approvable`、`source changed`、`access`、A-N01、①② |
| 共用互動 | S02.1／S02.2 | 載入、空清單、讀取失敗、欄位錯誤、拒絕、衝突、送出鎖、未知、退回、恢復及終態 | UI `unknown result` 三組、A-E02、C-E01，模組 `ux5-review-confirmation`、`ux5-review-inflight`、`ux5-resume-ui`、`ux5-service-impact-ui`、`ux5-source-details`、`ux5-source-revision-comparison` |

### 歷次退修與本輪驗收責任

| 來源 | 本輪保留的實作及驗證位置 | 未驗或後續 |
| --- | --- | --- |
| UX4 與 DEV 至 DEV-15（含 #557） | 本檔 G01–G15 表與上表對應 SF、QA4、QA5、UI。所有原正負案例保留 | 不重寫共用契約 |
| #565／#569 收據、來源證據與 UTC、同步回退 | `test_ux5_receipt_evidence_fields.py` 正例及三項各刪除、竄改，離線 `test_catalog.py`、`test_runner.py`。時區與上架／恢復的原回執見 `test_ux5_catalog_contract.py` | 未動 SERVICE 的 `receipt.py`。重啟、RLS 與正式持久化由 PG16 驗證 |
| #611 分行與組裝裁決 `28e1bb6856004afab6ab3e9ea2247dd5` | `catalog-layout.test.mjs` 保留來源次行檢查。A-4/5 原決定回執與公司授權、B-2/3 與 C-1/4/5 四角色可信現職與撤權、B-4 M05 轉送及 M03 逐件重評均沿用 [#620 既有對照](#pr620-recheck) 的 QA 與原始碼 | 既有 Linux 畫面不沿用為本輪收據 |
| #620 共用契約及撤權測試 | OPS G3 的兩種 recovery kind 保持相容。原 People 調職、授權撤回、錯租戶、偽造標頭及無 scope 檢查仍走原路由。正式身分與公司政策未設定 | 沒有更動 People、OPS、M03、收件外掛或 RBAC |
| #620 驗收裁決 `88dd66c514e2424f80482ab4ac83dfe8` | ①② 的失敗、定位、變更邊界、正負回歸與相鄰版本見上節。S02.2 摘要加了既有服務欄，初跑 DOM 129 過 1 敗，嚴格逐欄預期漏了新欄。補驗缺值顯示「未提供」後 `ux5-review-confirmation.test.mjs` 9 過，沒有放寬整份比對 | 請 Antigravity 首輪一次列出所有問題及同類入口。舊簽核、CI 和驗收結果均不沿用 |
| `operational_acceptance_sha` | 新候選同版獨審與必要 CI 通過後，依實際合併版重跑目錄、組裝、服務範圍與原件復原 | 待合併。候選、試合併及 #620 都不能填此鍵 |
| `ux_v5_acceptance_report` | 同一合併版 Windows 1440×900 繁中，含權限拒絕、未知查原筆、終止服務排除、隔離阻擋、v3 恢復及兩輪修字。保存原圖、命令、SHA 和結果，連結至新 PR | 待合併及 Windows。VM 不執行瀏覽器、PG 或伺服器。Linux 與 JSDOM 分開記錄 |

沿用 `database/proposals/ux-v5/catalog/catalog-persistence.sql` 的 `description_revision`、`received_no`、`review_no` 與
`details`。PostgreSQL 讀取依原收件與逐案審查順序重建，依 `tenant_id` 與 `external_portfolio_id` 分組。
無 schema、事件、RBAC、fixture、migration、歷史資料回填或外部專案更動。沿用 `source_change` 的四個欄位
與 `service_restriction` 既有列舉。佈署回復只涉及應用版本。未連真實 Pantheon、LegendFlow、Agora／Servant，
正式授權、時間門檻、排程、獨立消費者及跨程序去重仍依前節界線。

Windows 取證時在已安裝依賴及 Chrome 的授權環境執行。以實際合併 SHA 分目錄保留原件，與 CI 的 Linux 結果區分。

```powershell
$sha = git rev-parse HEAD
$env:CATALOG_SCREENSHOTS = Join-Path $env:TEMP "UX5-CATALOG"
$target = Join-Path $env:CATALOG_SCREENSHOTS $sha
New-Item -ItemType Directory -Force -Path $target | Out-Null
npm run build --prefix apps/admin
if ($LASTEXITCODE -ne 0) { throw "Admin build failed" }
node --test --test-reporter=tap apps/admin/tests/catalog-layout.test.mjs | Tee-Object -FilePath (Join-Path $target "catalog.tap")
if ($LASTEXITCODE -ne 0) { throw "Catalog screen test failed" }
Get-ChildItem -File $target | Get-FileHash -Algorithm SHA256
```

### 追加反例與本輪回歸結果

A-4／C-4 再檢查首次上架前的暫停。以 v2 待審案暫停、遲到的 v1 因 `source_version_stale` 隔離，再修訂 v2 的說明。原本 `_select_paused_holder` 可找出未曾核定的暫停案，核定檢查卻只找已核定版本。恢復查詢已回 `latest_source_quarantined`，核定仍回 200。現在兩者使用 `listing.paused_holder`，核定回 409 `catalog_snapshot_quarantined`，整個儲存庫不變。v3 沿用 v2 文案仍能進入產品核對，舊稿改回 409 `catalog_source_changed`，核定 v3 成功。

將 SF 同一測試放入 `9b92c87a3b001755fc9f9f1dcf9edb3a1bc28a87` 的乾淨副本，1 敗、32 未選、退出 1。
`463525d43830401b0a27d9c6a309780d5e29d456` 為下表「修正版」，1 過、32 未選、退出 0。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
old=$(mktemp -d)
git archive 9b92c87a3b001755fc9f9f1dcf9edb3a1bc28a87 | tar -x -C "$old"
git archive 463525d43830401b0a27d9c6a309780d5e29d456 tests/modules/catalog/test_ux5_catalog_subflow_behavior.py | tar -x -C "$old"
(cd "$old" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/catalog/test_ux5_catalog_subflow_behavior.py -k prelisting_pause)
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/catalog/test_ux5_catalog_subflow_behavior.py -k prelisting_pause
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/catalog/test_ux5_catalog_subflow_behavior.py tests/modules/catalog/test_ux5_resume_{readiness,command}.py -k 'not postgres'
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v5_catalog.py tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
```

下表各批次有重複案例，不相加。其餘全組的命令見前節 [#620 組裝與共用契約複驗](#pr620-recheck)，結果在本輪重新取得。通過各列均退出 0，失敗 0、跳過 0。排除的 PostgreSQL 與代管測試留給本候選 CI。

| 執行時的檔案版本 | 本輪檢查 | 結果 |
| --- | --- | --- |
| `24c8831e367cf00946455adcfd12f1a3803d57b1`，追加首次上架前反例之前 | QA4、QA5、`qa/test_synthetic_world.py` 與目錄非 PG 全組 | 378 過、3 未選 |
| `f229cc8834dc908847a9aa4f204ba410e8e2ed67` 的後端 | QA4 法遵、復原、QA5 OPS 和治理回歸 | 99 過、8 未選 |
| 修正版 | 離線收據 `tests/e2e/ux5_uat/{test_catalog,test_runner}.py` | 111 過 |
| `7596e113f3e5ae294fcabd0875651a994531f235` 所含前端 | `npm run build --prefix apps/admin` | 成功，Vite 提示部分檔案大於 500 kB |
| `58322f2102113be0588e4191a2d17f2777ef1cdc` 所含前端和測試 | `catalog-subflows.test.mjs` 及模組 `ux5-*.test.mjs` | 130 過 |
| 修正版 | 上述 SF 與恢復二檔，另跑 QA5 與目錄非 PG 全組、D 和 E | 148 過、3 未選。全組 354 過、3 未選。D 的 DOM 4 過。E 的記憶體斷言通過 |
| 修正版 | `scripts/{validate_contracts,check_contract_generator_parity,validate_docs,validate_sql}.py`、`git diff --check` | 14 模組、295 操作、555 schema、74 事件，正向 537、負向 553。產物一致，文件通過，SQL 14 檔 2819 敘述 |

pytest 有 Starlette TestClient 的 httpx 棄用提示，法遵組另提示具建構式的測試輔助類別 `TestAuthenticator` 不參與收集。
`node --check apps/admin/tests/catalog-layout.test.mjs` 只驗語法。Chrome 與 Windows 的畫面實測、螢幕尺寸和原件仍須依前節流程另取。

<a id="pr634-recheck"></a>

## §0.7　PR #634 排程、補證與無有效服務的恢復（2026-12-27）

[Antigravity 首輪退修原文](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/634#issuecomment-8104663914)針對 `8d59122eed67d6e681e2e7026f083226df6f2f22`。
前輪 #620 的隔離與限制案例保留。這次另測排程尚未生效、從未暫停及最後一筆契約結束三種狀態。
分支 `codex/ux5-catalog`，共同基準 `230d4d6cb833e9ed94761f77fda6626f56f34b09`，
核對時 `origin/dev` 為 `11b71a98245df5eada29bdf0d4fb805ab79a22a2`。
本節下稱修正版為 `2b3fc08b5b1702e1cf5e48291caee5001574a99d`，含所有程式及測試。
[PR #634](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/634) 記錄追加本節後的候選 SHA、代管工作及原件。
本檔開頭的[步驟差異表](#子流程步驟)、[畫面狀態](#畫面專屬狀態)及上節完整流程清單繼續適用。

| 審查項目 | 正式入口與修正位置 | 退修版 → 修正版 | 證據與界線 |
| --- | --- | --- | --- |
| 1A、1B　B-3/4、B-E01。重大變更尚未生效，修字或同風險 v3 先核定 | `http.py` 的 `POST /catalog/portfolios/{portfolio_id}/reviews` → `service.py::PortfolioCatalogService.review` 交易內依同租戶及模型取 `latest_approval`。若 `is_scheduled` 為真，`decisions.py::approval_details` 將含預設值的時間與排程比較 | 省略或提早一秒，兩入口共 4 例原回 200，現均 409 `catalog_effective_at_before_scheduled`，含版本、審查、冪等、稽核及 outbox 的完整儲存庫相等。相同或晚一分鐘核定皆可。生效前仍為 v1，生效時及兩分鐘後查員工與會員版本，既有服務承接 `stop_new_advice`，只有一筆原時點重評事件 | 下方 SF 的 `plan-copy`、`plan-source`。S02.2 `ReviewDecisionFields` 與 `readDecision` 顯示台北時間下限，留空及提早皆可在原欄修正，輸入同一時刻以 UTC 送出。DOM 的 `scheduled baseline` |
| 1C　C-4/5。排程逐件恢復後再修字 | 同一核定檢查防止 `listing.py::_existing_services` 回查時越過原決定，未改寫過往審查。直接恢復仍走原 `POST /resumes` | 原本另 2 例回 200，現在 409 且無寫入。同時或稍後生效皆先保留暫停與責任人，會員清單為空。到期開放新訂閱、解除既有服務限制及責任人，只有一筆原時點恢復事件 | SF 的 `resume-copy`。三種情境皆用合成時鐘、服務關聯及同步回執，檢查正式事件 schema。未啟動實際排程或下游服務 |
| 2　A-E01、A-4/5。未暫停的 v1 原案或修字稿，v2 缺展示權利，v3 恢復 v1 原文與權利 | `listing.py::source_change` 依 `source_order` 檢查較新的隔離收件，與暫停模型共用補證版判斷，略過純指標留存。核定前、交易內與員工查詢共用 | 隔離期間兩例皆 409 `catalog_snapshot_quarantined`。補證後原本都回 200，現均 409 `catalog_source_changed` 且儲存庫不變。查原案指向 v3，只可退修或暫停。完成 v3 三階審查及回執後會員看到 v3，重評 0 筆 | QA5 的 `pending-original`、`live-copy`。組裝入口使用合成簽章收件、People 身分及 M05 服務 |
| 3　C-4/5、C-E02。既有契約均終止或退訂 | `CatalogReviewConfirmation` 重查影響。S02.2 `ReviewDecisionFields` 於暫停且影響已知時顯示範圍，只有有效服務非空才顯示 `ServiceDecisions`。沿用 `readDecision`、`resolve_resume_scope` | 原先已顯示 0 件仍找不到選單。現在預設維持限制，選解除送出 `resume_verified` 和空清單，兩筆終止或退訂的服務仍不可恢復。S02.1 讀回既有服務續行，原責任人已清除 | DOM 的 `zero active services`。JSDOM 掛載 App，經 TestClient 呼叫正式路由，檢查請求、事件與畫面。影響未知不當作 0 件 |
| `operational_acceptance_sha` | 以實際合併 SHA 重驗組裝、目錄、服務範圍及復原 | 待合併與實測 | 不沿用 #620、退修候選或測試合併 SHA |
| `ux_v5_acceptance_report` | 依上節 Windows 取證命令，保留 1440×900 繁中權限拒絕、未知查原筆、補證及恢復，新增 `S02.2-no-active-services`、`S02.2-scheduled-correction` | 待合併版 Windows 驗收 | 本 VM 對瀏覽器腳本僅檢查語法。代管 Linux Chrome 與 Windows 實機分列 |

### 同一組回歸的重現命令

Python 3.12.3、pytest 9.2.0、Node 22.23.5。從本分支執行，需有後台相依套件。
舊版只覆蓋三個測試檔。各命令獨立執行，舊版預期退出 1。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
old=8d59122eed67d6e681e2e7026f083226df6f2f22
fixed=2b3fc08b5b1702e1cf5e48291caee5001574a99d
sf=tests/modules/catalog/test_ux5_catalog_subflow_behavior.py
qa=qa/test_ux_v5_catalog.py
ui=apps/admin/tests/catalog-subflows.test.mjs
before=$(mktemp -d)
git archive "$old" | tar -x -C "$before"
git archive "$fixed" "$sf" "$qa" "$ui" | tar -x -C "$before"
ln -s "$(realpath apps/admin/node_modules)" "$before/apps/admin/node_modules"
for tree in "$before" "$PWD"; do
  (cd "$tree" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider "$sf" -k scheduled_successor)
  (cd "$tree" && python3 -m pytest -q --tb=short -rs -p no:cacheprovider "$qa" -k repaired_source_supersedes)
  (cd "$tree" && node --test --test-name-pattern='scheduled baseline|zero active services' "$ui")
done
```

| 命令 | 退修版，退出 1 | 首次修正驗證，退出 0 |
| --- | --- | --- |
| SF | 6 敗、6 過、33 未選 | `5043bc1fd3eff055a341433d4dda63cf5409725f`，12 過、33 未選 |
| QA5 | 2 敗、18 未選 | `22cfeb5210db5e1842202ffea2fff3d9021fdbe4`，2 過、18 未選 |
| DOM | 2 敗，缺下限提示及恢復選單 | `110723adc083b270c8a8cefc843fd70d71072213` 無有效服務 1 過，`f6ba246502a9a2305eecc8ce1c3e809406ce518f` 時間提示 1 過 |

### 整體檢查

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_catalog.py qa/test_ux_v5_catalog.py tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_compliance.py tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py
node --test --test-concurrency=2 apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
npm run build --prefix apps/admin
node --check apps/admin/tests/catalog-layout.test.mjs
for check in validate_contracts check_contract_generator_parity validate_docs validate_sql; do python3 "scripts/$check.py"; done
git diff --check origin/dev...HEAD
```

- 目錄非 PG、QA4/5 於 `22cfeb52` 開始，377 過、3 未選，退出 0。到修正版的 Python 檔案無差異。
- `f6ba2465` 的 App 及 DOM 全組 132 過、0 略過。建置成功，Vite 提示部分檔案大於 500 kB。契約與產物一致、文件及 SQL 通過，14 模組、295 操作、555 schema、74 事件、14 份 SQL 共 2819 敘述。以上退出 0。
- 法遵及離線收據首跑 121 過、3 敗，退出 1。執行期間 HEAD 由 `110723ad` 前進至 `f6ba2465`，三個 `test_catalog_dispatch_and_cli` 都因 `wrong tool checkout` 失敗。固定在 `f6ba2465` 的乾淨副本重跑 `python3 -m pytest -q tests/e2e/ux5_uat/test_catalog.py -k catalog_dispatch_and_cli`，3 過、72 未選，退出 0。整批固定版結果及最終代管驗證見 PR。未更動收據工具或放寬版本比對。
- 沿用 `PortfolioCatalogReviewRequest`、`CatalogResumeScope`、既有 409 錯誤結構、角色、影響查詢權限及 `If-Match`。資料仍依 `catalog-persistence.sql` 與 `postgres_repository.py` 的來源版次、說明版次、收件與審查順序、JSONB `details` 還原。沒有 migration、回填、事件或權限變更。未修復歷史異常資料。PostgreSQL 16 由同版 CI 驗證，真實外部平台、正式公司授權及營運政策仍待獨立確認。

<a id="post634"></a>

## §0.7　PR #634 合併後退修，暫停前核對、排程與同批重評（2026-12-27）

Antigravity 裁決 `cc0e24c772ac486fba07176c29abdedb`（00:19:30 UTC）針對[候選 cc267f22](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/cc267f224fd37910a11600db36c2c26a51028e15)，[合併版 bb89039d](https://github.com/ajoe734/longhao-advisory-ops-platform/commit/bb89039d00fa5c436fff6eddab84d459880e0932)。
本次三種觸發條件另列於下，保留 [#634 前輪](#pr634-recheck) 及原 [UC-02 差異表](#子流程步驟)、[畫面狀態](#畫面專屬狀態)。
分支 `codex/ux5-catalog` 以 `e57fda927941c13c316f5bf7438213d301a90f5e` 為比較基準。
本輪程式與測試固定在 `d3dd784e8f223be0b357e64d95b86ab97c5dd076`。附上本節後的候選、PR head 及 CI checkout 另見本輪 PR 與看板。

### 缺陷、正式入口與證據

| 觸發情境 | 原始碼與修正邊界 | 舊版重現 → 本輪結果 | 重跑依據及限制 |
| --- | --- | --- | --- |
| ① C-4/5、C-E01。修字稿或高風險新來源先核對，才停前版 | `service.py::review` 在交易內由同租戶、模型的 `latest_approval` 找前版。以 `resume_readiness.py::reopening_reviews` 查該前版最近的暫停、該稿最近的研究主管核對，與恢復查詢共用嚴格晚於判斷。`decisions.py::require_reopening_reviews` 先核對，再驗方案與範圍，`reopening_scope` 只引用通過檢查的兩筆審查 | 恢復查詢已列 `review_predates_pause`，舊版四種組合仍回 200，同一時刻也誤放行。現在一律 409 `catalog_resume_conditions_unmet`，完整儲存庫不變，包含稽核、事件與冪等收據。無回執不對客，退修仍可用 | A、B。QA5 用簽章收件與組裝路由。SF 用固定時鐘及正式 HTTP。非研究角色復查 403，舊版次重送 412 |
| ① S02.1、S02.2 與 B-E02 | `service.py::_staff_response`、`_allowed_actions` 與 `_transition` 僅讓研究主管對失效的待法遵稿重新核對。原審查保留，另增一筆。畫面 `modelStatus.ts`、`ListingOverview`、`CatalogReviewConfirmation` 由審查紀錄說明原因，按鈕取自伺服器。仍須獨立法遵決定 | 原列表有「核定此版本」。現在列表、單筆與歷史皆無核定，保留退修。復查後未附方案的重大變更仍被擋下，核准後事件引用新研究 ID、原暫停 ID，只恢復核定的有效服務。一般修字不新建重評 | A、D。JSDOM 實際切換角色、送出、查同步。B-E02 的授權、契約依據、通知與逐件排除仍驗證 |
| ① 視窗已開或已取得處理預覽時才暫停 | `apps/admin/src/screens/catalog.tsx::refused` 收到上述 409 重新開原稿摘要。`review` 先核研究再核影響摘要，仍檢查 CAS、來源、服務關聯與授權 | `fef99d74` 遇 409 未重讀，舊按鈕仍在。`336a7a46` 有舊預覽時先回 412。現在一次送出後重讀，不自動重試。舊預覽也回 409 且零寫入 | E、F。原版本真的改動仍走 412。未修改同步或重送契約 |
| ② A-4、B-3/4、B-E01。排程高風險版於 T 生效，先暫停或退回再修字 | `service.py::review` 將前核定版 `effective_at()` 直接交由 `approval_details` 比對。保留 `listing.py::is_scheduled`、生效版選擇及緊急限制原判斷。`ReviewDecision.tsx::scheduledStart` 與送出檢核按前版核定時間顯示台北時間下限 | 原先省略與 T−1 秒共四例 200。現在均 409 `catalog_effective_at_before_scheduled` 且儲存庫不變。T 及 T+60 秒可核定。即使已收同步回執，生效前仍停止新售、保留既有服務限制，至生效才顯示高風險修字版，原 T 批次仍只有一筆 | B、D。JSDOM 驗未停、暫停與退修，留空及提早一分鐘不送出，合法時間換算 UTC。SF 另驗 T−1、T、T+60、T+120 秒的員工與會員狀態 |
| ③ B-4。高風險版暫停後，同 T 核定修字版並確認同步 | `synthetic_projections.py::_CatalogMatchingInputs.receive/read` 仍核對 M05 已提交的信封，以 M02 有效契約服務及 M01 待簽申辦取得對象。依租戶、客戶、審查 ID 保存原時間與模型，到期才從同模型歷程取 `deciding_revision`，並核對該決定的 `sync_receipt`。重評寫入仍由 M03 `refresh_tracked` 負責 | 原本會員看到 copy-v3，兩種對象的重評卻讀 description-v2，晚生效也未更新。現在兩者同 T 均讀 copy-v3、`risk_outside_profile`。未確認或仍暫停為 `listing_unavailable`。晚一分鐘生效在 T 不可用，T+120 秒讀到修字版。原批次僅一筆、無關客戶未變、歷史保留，重送不重複 | C。合成時鐘與本機同步回執，對照組保留無後繼版的兩種關聯。驗證真實組裝路由、relay、匹配決定、稽核及 outbox，未驗獨立持久排程 |
| `operational_acceptance_sha` | 合併後依實際 merge SHA 重跑目錄、組裝、權限與復原 | 待同版獨審、完整 CI 及合併 | 不沿用 #634 或本機 SHA |
| `ux_v5_acceptance_report` | 沿用上節 Windows 取證命令及 `apps/admin/tests/catalog-layout.test.mjs`。新增 `S02.1-recheck`、`S02.2-recheck`、`S02.2-returned-schedule`，保留拒絕、同步未知、終止排除、隔離與恢復 | 待同一合併版 Windows 1440×900 繁中畫面與原始輸出 | 本 VM 僅驗腳本語法，未執行瀏覽器或啟動服務 |

### 最小重現命令

Python 3.12.3、pytest 9.2.0、Node 22.23.5。A–D 以 `cc267f22` 的產品碼與測試增量重現。
測試增量為 `d8dc79ce`、`871db3fc`，後者保留全部案例。每個子命令分開判讀退出碼。
以下只在暫存副本覆蓋測試檔，不移動工作樹。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONDONTWRITEBYTECODE=1
old=cc267f224fd37910a11600db36c2c26a51028e15
tests=871db3fc41628136dfa9ddcbdfda1cb7a6ef89fe
fixed=d3dd784e8f223be0b357e64d95b86ab97c5dd076
qa=qa/test_ux_v5_catalog.py
sf=tests/modules/catalog/test_ux5_catalog_subflow_behavior.py
ui=apps/admin/tests/catalog-subflows.test.mjs
before=$(mktemp -d)
git archive "$old" | tar -x -C "$before"
git archive "$tests" "$qa" "$sf" "$ui" | tar -x -C "$before"
ln -s "$(realpath apps/admin/node_modules)" "$before/apps/admin/node_modules"
for tree in "$before" "$PWD"; do
  (cd "$tree" && python3 -m pytest -q --tb=short "$qa" -k pre_pause_research)
  (cd "$tree" && python3 -m pytest -q --tb=short "$sf" -k 'research_at_pause or stopped_schedule')
  (cd "$tree" && python3 -m pytest -q --tb=short "$qa" -k composed_material_change)
  (cd "$tree" && node --test --test-name-pattern='pre-pause research|B-E02|scheduled baseline' "$ui")
done
# E、F 使用在本輪另外發現問題的版本。
for version in fef99d74d51ef81023e3fe8575b4ea1d140cd397 336a7a46ff3130e785cb8e49d19de4c29af0faf3; do
  prior=$(mktemp -d)
  git archive "$version" | tar -x -C "$prior"
  git archive "$fixed" "$sf" "$ui" | tar -x -C "$prior"
  ln -s "$(realpath apps/admin/node_modules)" "$prior/apps/admin/node_modules"
  if [[ "$version" == fef99d74* ]]; then
    (cd "$prior" && node --test --test-name-pattern='pause during an open approval' "$ui")
  else
    (cd "$prior" && python3 -m pytest -q --tb=short "$sf" -k pre_pause_plan)
  fi
done
```

| 測試 | 修正前，退出 1 | 首次修正檢查，退出 0 |
| --- | --- | --- |
| A、B | A 4 敗。B 5 敗、4 過 | `6c8ab455` QA5 + SF `-k 'pre_pause_research or research_at_pause or b_e02 or g12 or resume_then_copy'` 10 過。`f1224eb3` SF `-k 'stopped_schedule or scheduled or effective_plans'` 22 過 |
| C | 3 敗、4 過 | `811f0d03` 7 過 |
| D | 4 敗、1 過 | `6c8ab455` 的 `pre-pause research` 與 `B-E02` 2 過，`f1224eb3` 的 `scheduled baseline` 3 過 |
| E、F | 各 1 敗 | `336a7a46` 連同來源隔離重讀 2 過。`d3dd784e` SF `-k 'pre_pause_plan or research_at_pause or stopped_schedule or g12'` 11 過 |

### 整體回歸與交接

以下在根目錄執行，沿用前述環境變數。

```bash
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_catalog.py qa/test_ux_v5_catalog.py
python3 -m pytest -q --tb=short -rs -p no:cacheprovider tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_matching.py tests/modules/matching/test_ux5_{matching_subflow_behavior,reevaluation_gap_fix}.py
python3 -m pytest -q --tb=short -rs -p no:cacheprovider qa/test_ux_v4_compliance.py tests/e2e/ux5_uat/test_catalog.py tests/e2e/ux5_uat/test_runner.py
node --test --test-concurrency=2 apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
npm run build --prefix apps/admin
node --check apps/admin/tests/catalog-layout.test.mjs
for check in validate_contracts check_contract_generator_parity validate_docs validate_sql; do python3 "scripts/$check.py"; done
git diff --check origin/dev...HEAD
```

| 檢查 | 結果 |
| --- | --- |
| QA4、QA5、SF 及目錄模組 | `d3dd784e` 兩行分別 38 過、358 過，合計 396 過，退出 0。排除 2 個 PostgreSQL 檔案，另 3 個 PostgreSQL 案例未選。前一次合跑由 `811f0d03` 啟動，395 過、3 未選，當時未加 F |
| M03 匹配回歸 | 51 過，2 項既有預期失敗（`test_ux5_matching_subflow_behavior.py` G16 適合度恢復後的服務恢復、G17 逾期後的客戶通知），退出 0。起跑 `811f0d03`，匹配程式及投影至 `d3dd784e` 零差異。這兩項不列為通過 |
| 法遵與離線收據 | 124 過，退出 0。起跑 `336a7a46`，命令結束時為 `d3dd784e`，收據工具未改。離線比對使用 TestClient 和測試資料，不算 Windows 證據 |
| App 與 JSDOM | `336a7a46`、`d3dd784e` 各 136 過、0 略過，退出 0 |
| 建置與畫面腳本 | `336a7a46` 的 TypeScript、Vite 及 `node --check` 通過，退出 0。Vite 提示有壓縮後超過 500 kB 的區塊 |
| 契約、產物一致性、文件、SQL | 14 模組、295 操作、555 schema、74 事件，文件檢查及 14 份 SQL 共 2819 敘述通過，四項各退出 0。`fef99d74`，至 `d3dd784e` 無契約或 SQL 變更 |

- pytest 提示 Starlette TestClient 使用的 httpx 介面將棄用。法遵的 `TestAuthenticator` 是有建構式的測試輔助類別，不參與收集。
- 權威來源仍為員工身分及 `catalog:service_impact:read`，合成關聯由 M01／M02 投影。沿用 `PortfolioCatalogReviewRequest`、`If-Match`、冪等鍵與原事件格式。研究復查新增一筆 `research_verified`，不覆蓋原核對，目錄核定不授權分析師簽署或發布。
- 無 schema、RBAC、事件、fixture 或 migration 變更。依 `database/proposals/ux-v5/catalog/catalog-persistence.sql`、`postgres_repository.py` 既有 `received_no`、`review_no`、`decided_at`（timestamptz）與 `details`（JSONB）讀回。回復涉及應用程式版本，無歷史資料回填。本機未執行 PG、RLS、服務、容器或瀏覽器。
- 僅在本平台使用合成身分、來源、服務關聯及回執。未連接或修改外部專案。真實供應商契約、獨立排程持久化、正式公司授權與時間門檻仍待確認。

<a id="post641"></a>

## §0.7　PR #641 合併後退修（2026-12-27）

Antigravity 依 `d239a5848f084aa3a6ad57eeb7d5e694` 退回三項新反例。原候選 `7737dafc7e494f193c2b016890253c96c457e338`，合併版 `fdf453d0aaa6e8f1ef8df690ddaa90c6aa851c3c`。
`codex/ux5-catalog` 合入 `dev` 的 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41` 後，`5bed2ee9c7694f6c5d1a65ba568171b107154edc` 與此基準的 tree 相同。沿用文首 UC-02-A/B/C 步驟、例外及 S02.1/S02.2 差異表。

| 退修與判定 | 程式依據 | 舊行為與驗證 | 邊界 |
| --- | --- | --- | --- |
| ① C-3/4/5，排程版暫停後直接恢復 | `PortfolioCatalogService.resume` 以暫停及研究核對的 ID、來源及服務影響摘要核對原命令。恢復事件生效時間取核定起點與命令時間較晚者。`catalog/listing.py` 的 `_scheduled_pause`、`deciding_revision`、`published_record`、`service_restriction`、`_existing_services` 讀取該次暫停 | 舊版於 T 前回到 v1、開放新訂閱、丟失責任人。SF 的 `scheduled_direct_resume` 在 `fe1a2c57` 4 敗，退出 1。`2792e774` 連同排程及修字 27 過，退出 0。命令收據、兩版員工清單與會員讀回都納入測試 | T 前一微秒仍依原暫停 ID 保留 `stop_new_advice` 及主管。T 起 `keep_paused` 保留原限制與責任人，`resume_verified` 只列核定有效服務。已終止者排除，過時訊號不補發。早到回執不會提早開放，晚到回執確認前仍不對客 |
| ① S02.1、S02.2，主管確認與篩選 | `CatalogResumePanel.tsx` 依原生效時間、限制及恢復收據顯示排程或已受理結果。`modelStatus.ts` 比對暫停決定 ID，避免把同模型的舊版列為暫停中的版本 | UI 的 `scheduled direct resume` 在 `fe1a2c57` 2 敗，退出 1。`2792e774` 首次修復含立即恢復對照 3 過。追加暫停篩選後以 `cfe479cb` 產品碼重現 2 敗，退出 1。`8c5bf85e` 的 UC-02-C 4 過，退出 0 | 正式 App 用主管身分送出兩種範圍，確認 POST 內容。重新載入後僅暫停篩選列 v2，可新訂閱無 v1。過 T 再查含晚到回執的會員清單 |
| ② B-3/4、B-E01，過往受眾不可套用新決定 | `synthetic_projections.py::_CatalogMatchingInputs.receive/read` 用 M05 已提交的原事件核對 M02 有效服務與 M01 未簽申辦歸屬，依租戶、客戶保存核定及記錄 ID、模型和生效時間。`catalog/listing.py::reassessment_revision` 按來源順序取該客戶已到期的指定核定 | QA5 的 `reassessment_boundary` 在 `ddfa62e2` 重現同申辦改 hold、另一位客戶與一般修字越界，3 敗，重新指派及晚回執兩例通過，退出 1。`813b3a79` 連同原組裝案例 11 過，退出 0。`73cadf58` 另補無受眾及排程修字再暫停恢復 | 同來源同時生效的修字、暫停後核准的修字及原筆晚回執可跟進。新來源或另一重大核定須另有指派。比較兩位客戶全部歷史、稽核與 outbox，驗證原事件重送去重 |
| ③ C-3，無重評事件的停售 | `MatchingService.member_command`、`subscription_input` 到 `Subscriptions._terms`、`guard_terms`、`_eligible_after_review`、`guard_renewal`。即時新售要依 M05 `customer_record` 和版本判斷，與 M03 的評估摘要分開 | 原補件兩例回建單 201、送簽 202。`cfe479cb` 新增 `test_ux5_catalog_sales.py`，5 敗，退出 1。另見新續期 201、審後資格仍真、修訂草稿重送 200 | 待協調 M03、M02 寫入範圍。需同時檢查新售拒絕、其他模型、歷史權益、已承接的重送及取得復售回執後的新續期 |
| `operational_acceptance_sha` | 需本輪審查、CI 與合併後的 SHA | 未取得 | 前輪合併版不可沿用 |
| `ux_v5_acceptance_report` | 同一新合併版的 Windows 1440×900 繁中 S02.1、S02.2 | 未執行 | 包含權限不足、同步未知、原件查證及恢復原圖與 TAP。JSDOM 僅驗證行為 |

### 重現與回歸

於個別提交的乾淨副本根目錄執行，使用 Python 3.12.3、pytest 9.2.0、Node 22.23.5，安裝專案相依套件。舊行為重現用含回歸測試、尚未加入對應修復的提交，無需移動工作分支。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
sf=tests/modules/catalog/test_ux5_catalog_subflow_behavior.py
qa=qa/test_ux_v5_catalog.py
ui=apps/admin/tests/catalog-subflows.test.mjs
sales=tests/modules/catalog/test_ux5_catalog_sales.py
catalog_pytest() {
  python3 -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q -p no:cacheprovider --tb=short -rs "$@"
}
# ① fe1a2c57，2792e774
python3 -m pytest -q --tb=short "$sf" -k scheduled_direct_resume
python3 -m pytest -q --tb=short "$sf" -k 'scheduled or stopped_schedule or resume_then_copy'
node --test --test-name-pattern='scheduled direct resume' "$ui"
node --test --test-name-pattern='scheduled direct resume|UC-02-C-E01' "$ui"
# 暫停篩選反例在 cfe479cb 副本先 git restore --source=8c5bf85e -- "$ui"，修正對照用 8c5bf85e
node --test --test-name-pattern='scheduled direct resume|UC-02-C' "$ui"
# ② ddfa62e2，813b3a79，再以 73cadf58 覆蓋新增的兩例
catalog_pytest "$qa" -k 'reassessment_boundary or unconfirmed'
catalog_pytest "$qa" -k 'reassessment_boundary or composed_material_change'
# ③ cfe479cb
catalog_pytest "$sales"
# 整體回歸
catalog_pytest qa/test_ux_v4_catalog.py "$qa"
catalog_pytest tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
node --test --test-concurrency=2 "$ui" tests/modules/catalog/ux5-*.test.mjs
npm run build --prefix apps/admin
node --check apps/admin/tests/catalog-layout.test.mjs
for check in validate_docs validate_contracts check_contract_generator_parity validate_sql; do
  python3 "scripts/$check.py"
done
git diff --check origin/dev...HEAD
```

- `73cadf58e35b3f22b3ce02e7962a2fcc6777f5b4` 啟動 QA4 與 QA5，44 過，退出 0。包含空受眾、同一來源修字排在 T 後一分鐘且再次暫停、直接恢復與早到回執。T 時 M03 仍不可用，T 後兩分鐘只增加一筆評估、稽核與 outbox。另驗證晚回執後再次 tick 不會重評。Python 提示 OpenTelemetry 和 Starlette TestClient 的既有棄用警告。
- `813b3a79` 啟動目錄模組回歸，362 過、3 項 PostgreSQL 案例未選，退出 0。排除兩個 PostgreSQL 檔。未包含 `cfe479cb` 才加入的五項停售案例。
- `2792e774`、`8c5bf85eec303236e945c2adf2b588aec4a090a8` 各自啟動 App 及 JSDOM 回歸，兩次皆 138 過、0 跳過，退出 0。畫面腳本語法檢查通過。`2792e774` 與 `8c5bf85e` 的 TypeScript 與 Vite 建置均退出 0，Vite 提示壓縮後區塊超過 500 kB。
- `d7c938ed5708551fe6cfa52c4d405016b305ae5c` 文件、契約、產物一致性、SQL 語法及差異空白檢查均退出 0。契約涵蓋 14 模組、319 操作、623 schema、75 事件，581 個正例及 594 個反例。SQL 共 14 檔、2819 個敘述，未驗 PostgreSQL 執行及 RLS。
- ③ 至 `cd92072b7d508d680437b036f9b6a13683a34488` 未套用跨模組修補。`cfe479cb388c387e2faf9f5a4ce813c68a7994f7` 的五例及該階段後續提交沒有更改 M03、M02。原提案涉及 `apps/api/src/modules/matching/{domain,rules,service}.py`、`apps/api/src/modules/subscriptions/service.py`。合成驗證副本的修補 SHA-256 為 `9a52a9a941b31a1be15639eb2366c7fd1eb2945eb0fab12d6c07fa6cfed42376`，只做補丁相容性與 tree 校驗。獨立副本的結果不計入本分支通過數。未鎖定新候選。
- 僅使用行程內 HTTP、合成身分、記憶體儲存庫、合成來源及外部回執。未啟動伺服器、瀏覽器或容器。正式供應商與跨服務一致性、獨立持久排程、正式授權及資料新鮮度政策仍待驗證。
- 沿用現有 OpenAPI、事件、RBAC 及 `database/proposals/ux-v5/catalog/catalog-persistence.sql` 的 `review_no`、`decided_at` 與 JSONB `details`。沒有 migration 或回填，沒有修改其他專案。

<a id="sales641"></a>

### ③ 停售後的選配與訂閱（接續 #641 合併後退修）

基準仍為 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41`。本次實作為 `1fbf9d0b82102effa5ca67c5e07d7e0d40323d7b`，`ab28d6230d217e856974507f0dd48c57507adf09` 再補兩個測試的多入口核對。以下結果限於合成環境。未送新候選。

| 觸發與責任入口 | 舊結果 → 本次分支結果 | 仍需核對 |
| --- | --- | --- |
| 單一選配後停售、多選中一個停售、只變更說明版或只變更來源版 | `cd92072b` 單一建單 201。`3fa06c69` 多選三例皆 201，僅選無關模型的對照通過。`1fbf9d0b` 前四種建單均回 409 `match_handoff_unavailable`。只選無關模型仍 201。多選拒絕沒有建立部分申辦或記住失敗的鍵，四例中評估、稽核及 outbox 均未異動 | M03 自身仍回舊交接 |
| 建單後停售，首次送簽、完成審查後承接、退補原件再簽 | 首次送簽由 202 變 409。`4aa2cd66` 確認公司承接原會回 200 並建契約。`1fbf9d0b` 承接及退補重簽都回 409 `subscription_terms_unavailable`，未新增契約、核決或重簽 session。業務代客建單 403，重送鍵內容不同 409 `idempotency_conflict` | `Subscriptions._eligible_after_review` 仍回真，和契約層的最後檢查不一致。測試保留此失敗斷言並在檢查實際命令後才比對 |
| 已生效、已付款服務，停售後要求新一期 | 原為 201。`1fbf9d0b` 停售中及核准恢復但尚無回執時都回 409，回執確認後同鍵續期 201，僅新權益為 locked。原契約、已付權益、網站回執與評估沒有改寫。已生效申辦同鍵或新鍵均取回原筆 | 尚無正式外部回執與跨服務併發證據 |
| M03 會員和業務查詢、選配重送及重新選擇 | `ab28d623` 仍可讀到停售模型及原交接，同鍵重送 200、舊 ETag 新鍵 412、目前 ETag 新鍵 200，改選另一模型 409 `matching_handoff_pending`。預期停售選配均回 409 `matching_selection_ineligible`，僅保留可售模型可選 | `apps/api/src/modules/matching/service.py` 的 `get`、`available_services`、`_command`、`member_command`、`subscription_input`。保留已確認訂閱、退訂意向、歷史與原鍵衝突判斷 |
| M02 未簽草稿建單或修訂重送 | `ab28d623` 建單同鍵及相同交接新鍵皆 201，`1fbf9d0b` 修訂同鍵 200。兩者回傳原草稿。預期皆為 409 `match_handoff_unavailable` | `apps/api/src/modules/subscriptions/service.py` 的 `create` 和 `revise` 在 `_terms` 前返回，須於核對 fingerprint 後重查未簽草稿。不應阻擋已承接原件查詢 |

**程式邊界**　`apps/api/src/modules/catalog/service.py::blocked_for_sale` 依租戶與模型，在同次讀取用 M05 時鐘及會員目錄的 `customer_record` 核對來源版和說明版。未由 M05 接管的模型沿用來源原判斷。`apps/api/src/longhao_platform/synthetic_projections.py::_CatalogSales` 透過現有 `MatchingPort`、`subscription_terms_guard` 和 `subscription_renewal_guard` 保留 M03、M02 的原檢查。原交接已因審查關閉時，改查申辦綁定的選配。只影響新交易，不以停售改動評估摘要或發出重評。

`da34925e` 在模組探索時接線過早，訂閱服務尚未建立，六項窄測為一過五敗。`1fbf9d0b` 在 `apps/api/src/longhao_platform/http.py::create_app` 完成 `install_subscriptions` 後接線。未更動正式供應商、HTTP 契約、事件、RBAC 或資料表。原先的整份隔離補件已有重疊邏輯，後續應按本分支逐處接合。最小額外寫入範圍為表內兩個 `service.py`，待 Supervisor 依 §0.7 協調 UX5-MATCH 與 UX5-SUBSCRIPTION。

沿用上方 `catalog_pytest`、`sales` 及環境變數。非零退出為實際失敗。

```bash
# cd92072b，原五項皆失敗，退出 1
catalog_pytest "$sales"
# 3fa06c69，1 過 3 敗，退出 1
catalog_pytest "$sales" -k checkout_checks_every_selected_version
# da34925e，1 過 5 敗，退出 1
catalog_pytest "$sales" -k 'checkout_checks_every_selected_version or prevents_new_subscription or blocks_starting_signature'
# 4aa2cd66，1 敗，退出 1
catalog_pytest "$sales" -k reviewed_but_not_accepted
# 1fbf9d0b，5 過 4 敗，退出 1
catalog_pytest "$sales"
# ab28d623，2 敗 7 未選，退出 1
catalog_pytest -vv "$sales" -k 'prevents_new_subscription or blocks_starting_signature'
# 1fbf9d0b，另跑原目錄模組 362 過 3 未選，退出 0
catalog_pytest tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py \
  --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py --ignore="$sales" -k 'not postgres'
# 1fbf9d0b，QA4 與 QA5 共 69 過，退出 0
catalog_pytest qa/test_ux_v{4,5}_{catalog,matching,subscriptions}.py
# 1fbf9d0b 開始檢查，ab28d623 僅更新停售測試。下列檢查皆退出 0
python3 -m longhao_platform.main --check
for check in validate_docs validate_contracts check_contract_generator_parity validate_sql; do
  python3 "scripts/$check.py"
done
git diff --check origin/dev...HEAD
# ab28d623，JSDOM 138 過，0 跳過，退出 0
node --test --test-concurrency=2 "$ui" tests/modules/catalog/ux5-*.test.mjs
```

合成環境載入 14 個模組，契約檢查涵蓋 319 個操作、623 個 schema、75 種事件、581 個正例與 594 個反例。SQL 語法為 14 檔、2819 個敘述。Python 仍有 OpenTelemetry 與 Starlette TestClient 兩則棄用提示。`7c9dbde45a9c079e8b3fe12d2f86e66698bd7a83` 另跑文件檢查，將該版以暫存索引 `git read-tree HEAD`、`git checkout-index --all` 匯出後執行 `python3 scripts/check_public_repository.py`，2556 檔通過。兩項退出 0。未追蹤的 `apps/admin/node_modules` 既有連結未列入提交。

同版以 `git merge-tree --write-tree HEAD` 分別檢查 `dev` 的 `870e7e3bcab049627989d224ba0ce38f68d7652d` 與 UX5-MATCH #613 的 `911cf34c6e1f3d1f7d4077be92cc2d34510a4916`，均退出 0。只確認無文字衝突，沒有合併或在組合版執行驗收。四項失敗未解除，`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 仍待新候選獨審、CI、合併及 Windows 1440×900 繁中原圖與 TAP。未啟動伺服器、容器或瀏覽器，未執行 PG、外部供應商或正式環境驗證。

<a id="replay641"></a>

### ③ 選配重送時核對原件版本（接續 #641，2026-12-27）

分支 `codex/ux5-catalog`，與 `origin/dev` 的共同基準為 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41`。接續 [停售後的選配與訂閱](#sales641)。本輪從 `bfce475f54d7d10a0472e96d9a3708e2b8483aa5` 開始。產品改動限於 `apps/api/src/longhao_platform/synthetic_projections.py`，測試為 `tests/modules/catalog/test_ux5_catalog_sales.py`。沒有變更 HTTP、事件、角色、資料表或 migration。

| UC-02-C-3 情境 | 原始碼、觀察與版本 | 尚待修復或驗收 |
| --- | --- | --- |
| 無重評批次時讀取新售限制 | `da44e0c9ad4f65e257d94fc3822c971f7ba225ed` 從組裝環境的 M03 來源取不到 `blocked_for_sale`。在 `6d257b322eaf7dbca64ca7cfd98b018f1326b422`，`bind_catalog_matching` 交給 `_CatalogMatchingInputs` 的 M05 服務提供同一個 `PortfolioCatalogService.blocked_for_sale`。清單刷新、同來源只換說明、停售及不同租戶對照均通過。未改動 M03 輸入、評估、稽核或 outbox，沒有新增重評事件 | 可售性由 M05 的 `customer_record` 與來源、說明版本共同決定。未接管的模型仍由其來源判定 |
| 停售後會員換選、業務查詢與草稿重送 | `bfce475f` 的四項失敗在 `522bcad61db24c266a1bfac8794296708e4f7673` 仍存在。同鍵改送「原模型加其他模型」或「只換其他模型」正確回 409 `matching_idempotency_conflict`。相同內容仍回舊選配。會員、業務及 M03 交接仍可見停售模型。M02 未簽草稿建單重送 201、修訂重送 200、審後資格為真 | `MatchingService.get/available_services/member_command/_command/subscription_input` 及 `Subscriptions.create/revise/_eligible_after_review` 須消費新售查詢。先核對同鍵內容，再查未簽草稿綁定的版本。已承接原件、現有權益與無關模型仍須可讀 |
| M03 已關閉交接，會員以舊鍵和舊 ETag 重送 | `522bcad6` 的 `selection_replay` 三例先經 M05 主管暫停或核定修字，再變更合成來源，經 `world.tick()` 確認舊交接已關閉。當前 GET 已移除模型、標示來源不可用或顯示 copy-v2，但同鍵 POST 仍全數回 200 | 同鍵重送應按原收據中的模型、來源版及說明版重新核對。僅讀目前 `Inputs.listings` 會漏掉已移除或換版的舊選配。清單可為 None。會員應能看到待確認狀態，舊選配應回 409 `matching_selection_ineligible`，不能新增評估、稽核或事件 |

沿用 [前節](#post641) 的 `catalog_pytest`、`sales` 與環境設定。各版本使用同一個工作分支的順序提交，Python 3.12.3、pytest 9.2.0，合成身分、記憶體資料及進程內 TestClient。

```bash
# bfce475f，5 過 4 敗，退出 1
python3 -m pytest -q --tb=short "$sales"
# da44e0c9，2 敗 8 未選，退出 1
catalog_pytest "$sales" -k 'sale_lookup or prevents_new_subscription' -vv
# 6d257b32，1 過 9 未選，退出 0
catalog_pytest "$sales" -k sale_lookup
# 522bcad6，3 敗 10 未選，退出 1
catalog_pytest "$sales" -k selection_replay --tb=short -vv
# 522bcad6，6 過 7 敗，退出 1
catalog_pytest "$sales" --tb=line
# 522bcad6，以下皆退出 0
python3 -m longhao_platform.main --check
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
git diff --check origin/dev...HEAD
```

模組載入 14/14。契約驗證涵蓋 319 個操作、623 個 schema、75 種事件、581 正例及 594 反例。原契約重生後語意相同。

#### 隔離驗證與協調邊界

本機協作補件位於 `.artifacts/ux5-merge-1227-16/catalog/`，不在 Git。以暫存 Git 索引、暫存物件庫驗證樹，再以 `git checkout-index --all --prefix` 匯出獨立快照。未把 M03、M02 補件寫入工作分支。

- 舊補件從 `bfce475f` 套 `scoped.patch`，核對樹 `1d3dcec008ba2561736d0102ddd5ee68c26c6aca` 後只換入 `522bcad6` 的停售測試。執行 `catalog_pytest -vv "$sales" -k 'selection_replay or sale_lookup or prevents_new_subscription or blocks_starting_signature or reviewed_but_not_accepted or revised_draft' --tb=short`，5 過、3 敗、5 未選，退出 1。移除及換版仍回 200。來源缺失時在會員 GET 的 `matching/service.py:414` 迭代 None 引發 TypeError。
- 新補件從 `522bcad6` 對應 `current-services.patch`，分拆為 `current-matching.patch` 與 `subscriptions.patch`。以 `python3 -IB "$PACKET/verify.py" current-split` 核對樹 `5f9dfe343e96c1af40161b07c1ad544e48ae7611`，退出 0。此處 `PACKET` 指上層 `ux5-merge-1227-16`。先前校驗期間 README 更新導致總和不符，更新後重跑通過。
- 以臨時索引在 UX5-MATCH #613 的 `911cf34c6e1f3d1f7d4077be92cc2d34510a4916` 執行 `git apply --cached --check` 核對匹配補件成功。UX5-SUBSCRIPTION 的 `f26c8a12fbdc89ecb78e62deb4fa9794ec079f37` 已匯入 ContractService，訂閱補件直接套用失敗。以 `522bcad6` 為共同原檔，兩份 service.py 分別用 `git merge-file -p` 比對同模組分支、原檔、上述新補件，兩份輸出經 Python `ast.parse` 皆成功。這只驗證兩個檔案的文字相容性，未合併其他分支或執行三方組合測試。
- 以 `522bcad6`、`current-services.patch` 核對同一樹 `5f9dfe34` 後匯出，執行 `catalog_pytest "$sales" --tb=short -vv`，13 過、0 跳過、1 則 Starlette TestClient 棄用提示，退出 0。重送使用已存收據版本，原始清單不存在時會員 GET 仍為待確認。這是隔離補件的結果，本分支仍有上表七項失敗。
- 待 Supervisor 依 §0.7 協調 `apps/api/src/modules/matching/service.py` 與 `apps/api/src/modules/subscriptions/service.py`。尚未 handoff。`operational_acceptance_sha` 待新候選獨審、CI 與合併。`ux_v5_acceptance_report` 待同一合併版 Windows 1440×900 繁中 S02.1、S02.2 權限不足、結果未知與恢復原圖及 TAP。本輪未執行 PG、實際瀏覽器或外部供應商驗收。

#### 非 M05 收據對照與本輪回歸

上面的 `current-services.patch` 僅供重現。新增的交接重送案例與先前的非 M05 回歸必須同時通過。

| 版本與核對點 | 重現命令與實際結果 |
| --- | --- |
| 分支 `522bcad6`，目錄、匹配、訂閱 QA4/5 | `catalog_pytest qa/test_ux_v{4,5}_{catalog,matching,subscriptions}.py --tb=short`，69 過、0 跳過、1 則 Starlette 棄用提示，退出 0。這六檔不含停售專檔。其 7 敗仍待處理 |
| 分支 `00869c9b678e1b1e68108820f78f340a452be9be`，只補前節驗收紀錄 | `python3 scripts/validate_docs.py` 與匯出提交快照後的 `python3 -IB scripts/check_public_repository.py` 皆退出 0，檢查 2556 個版本檔案。未納入既有的 node_modules 連結 |
| 隔離樹 `5f9dfe34`，非 M05 模型換版前已拒絕選配 | `catalog_pytest qa/test_ux_v4_matching.py -k decline_survives -vv`，1 敗、7 未選，退出 1。第 443 行舊選配查回缺 `Idempotency-Replayed`。若對所有來源套用最新匹配清單比對，會誤拒其他來源的合法收據 |
| 隔離樹 `c51fd4e98fd0cbe1b86e9752f1c0854130caa6cf`，由 `522bcad6` 與 `final-services.patch` 組成 | `catalog_pytest "$sales" qa/test_ux_v4_matching.py -k 'selection_replay or decline_survives or prevents_new_subscription' -vv`，5 過、16 未選，退出 0。重送按原收據版本查 M05，保留非 M05 收據規則。協作端的 `catalog/current-catalog.txt` 及 `catalog/current-matching.txt` 分別記載此樹 13 過及 7 過，不重複計入本輪分支成績 |

`python3 -IB "$PACKET/verify.py" final-services final-split for-matching for-subscriptions` 核對四種組合皆退出 0。後續協調使用 `final-services.patch`，或分拆為 `final-matching.patch` 和 `subscriptions.patch`。兩個平行版本另有 `for-matching-911cf34c.patch`、`for-subscriptions-f26c8a12.patch`。補件以外的分支未因此取得實作、獨審或驗收結果。

<a id="freshness641"></a>

### ① 排程恢復當下的資料有效期限與③停售整合核對（2026-12-27）

接續 Antigravity 對 [#641 的退修](#post641) 與[選配重送](#replay641)。本輪起點 `fe039d5e0514ddc54aba24f4bd8e324c74316fb0`，共同基準 `2aa55ba752d3b5556ba1d18e12085ed6202bbf41`。重現版 `449f3c5085b1d93bdc2a86a5f9fc2f3119372010` 僅加測試。修正版 `60d78e6a30baa082977fc0c6a76d02304cb97966` 已普通推送至 `codex/ux5-catalog`。以上均為工作提交。

| 觸發與驗收項 | 對應原始碼與核對結果 | 證據及限制 |
| --- | --- | --- |
| ① UC-02-C-4/5，送出時資料有效，原核准生效時刻 T 卻已到期 | `apps/api/src/modules/catalog/resume_readiness.py::evaluate_resume_command` 在原子交易內取命令時間與原核准時間較晚者，`service.py::PortfolioCatalogService.resume` 用同一時間寫入 `portfolio.catalog_resumed.effective_at`。沿用既有到期即失效規則，不指定有效天數 | 下方 SF 於 `449f3c50` 5 過 2 敗，退出 1。期限為 T 前一微秒或正好 T 都誤回 200。`60d78e6a` 7 過，退出 0。兩案均回 409 `catalog_resume_conditions_unmet`，詳情為 `data_freshness:source_freshness_not_valid_at_resume`。版本、稽核、outbox、冪等紀錄均未改變。改為 T 後一微秒可用同版本同鍵送出，確認同步後到 T 才對客可見 |
| ① S02.1、S02.2 主管恢復流程 | `apps/admin/src/features/catalog/CatalogResumePanel.tsx::prepare` 比對台北時間與 `record.effective_at`。伺服器拒絕時亦有對應繁中原因。兩種既有服務處理均驗證 | 下方 UI 在 `449f3c50` 兩案都誤入確認頁，退出 1。`60d78e6a` 兩案過，退出 0。五分鐘後到期、十分鐘後生效時留在表單、指出期限欄位且零 POST。修正後送出並驗證原限制、責任人與早到或晚到回執 |
| ② UC-02-B-3/4 批次及恢復對照 | `qa/test_ux_v5_catalog.py` 的 `composed_reassessment_boundary`、`composed_material_change` 與直接恢復組裝案例 | `60d78e6a` 選測 15 過、20 未選，退出 0。涵蓋同批修字、晚回執、下一批 hold、空受眾、改派他人及同一人重新指派 |
| ③ 停新售後的重送與審後資格 | `fe039d5e` 的 `test_ux5_catalog_sales.py` 6 過 7 敗，退出 1。M03 仍對會員與業務顯示停售選配、保留交接，清單移除、不可讀或換說明版後舊鍵仍回 200。M02 未簽草稿建單重送 201、修訂重送 200，審後資格仍為真 | 本輪未改兩個服務。依 §0.7 待 Supervisor 核對 UX5-MATCH #613 與 UX5-SUBSCRIPTION 後，將 `apps/api/src/modules/matching/service.py` 與 `apps/api/src/modules/subscriptions/service.py` 加入本卡 `write_scopes`。下方隔離檢查單列 |
| `operational_acceptance_sha` | 仍待新候選獨審、CI、合併及該合併版重跑 | 不沿用 #641 的合併版 |
| `ux_v5_acceptance_report` | 待同一合併版 Windows 1440×900 繁中 S02.1、S02.2、權限、未知結果查原件與恢復原圖及 TAP | 本機使用合成身分、行程內 TestClient、記憶體資料庫及 JSDOM。未啟動產品伺服器、容器或瀏覽器，未驗 PG、真實供應商及正式 TTL 政策 |

#### 分支重現與回歸

沿用 [#641 重現與回歸](#post641) 的環境變數和 `catalog_pytest`。SF 為 `tests/modules/catalog/test_ux5_catalog_subflow_behavior.py`，UI 為 `apps/admin/tests/catalog-subflows.test.mjs`。原「兩天後生效」正例改為生效後一小時到期，使測試證據涵蓋核准時間，生效時間與不提前公開的斷言不變。

```bash
# fe039d5e
catalog_pytest "$sales"
# 449f3c50 與 60d78e6a
catalog_pytest "$sf" -k 'scheduled_direct_resume or resuming_before_the_approved_start'
node --test --test-name-pattern='scheduled direct resume' "$ui"
# 60d78e6a
catalog_pytest tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py \
  --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py --ignore="$sales" -k 'not postgres'
catalog_pytest qa/test_ux_v5_catalog.py -k 'composed_reassessment_boundary or composed_material_change or composed_resume or uc02_c_resume'
node --test --test-concurrency=2 "$ui" tests/modules/catalog/ux5-*.test.mjs
npm run build --prefix apps/admin
python3 -m longhao_platform.main --check
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
git diff --check origin/dev...HEAD
```

目錄模組 364 過，3 個 PG 案例未選，另排除上列兩個 PG 檔與停售專檔。App/JSDOM 138 過，0 略過。聚焦案例已包含在各自回歸數字內。建置成功，Vite 提示有壓縮後超過 500 kB 的區塊。合成環境載入 14 個模組，契約涵蓋 319 操作、623 schema、75 事件、581 正例及 594 反例。契約產生器語意一致，以上回歸及差異檢查皆退出 0。Python 測試提示 OpenTelemetry 和 Starlette TestClient 的棄用警告。本輪沿用 `PortfolioResumeRequest` 的日期欄位、既有 409 回應、事件及資料表，無 migration 或回填。

#### 與 dev 的隔離核對

`git merge-tree --write-tree` 以 `60d78e6a` 及 `9c7fd41f6c243b59aca86644fd5c0671ff007de7` 產生無衝突樹 `e72379d51992d6dbaf0c0106ec69ffc71e7ef105`。協作補件 `final-services.patch` 的 SHA-256 為 `7f4567f0ebbe0ea734a26f7ec0cbef8b46af3f2d5d951417855f6f773bab64bb`。校驗清單後只在臨時索引套用，差異限上表兩個服務檔，匯出樹 `70a41d60c98a8be561348f209d35a1f5cd07e939`。在該樹選測停售 13 項、非 M05 拒絕收據 1 項、排程直接恢復 6 項，共 20 過、62 未選、2 則警告，退出 0。此結果只適用於隔離副本，未計入分支成績。

在持有協作補件的主機上，`PACKET` 指向專案根目錄下 `.artifacts/ux5-merge-1227-16/catalog` 的絕對路徑，`PYTHON` 為專案 Python 絕對路徑。以全新暫存目錄 `tmp` 執行下列命令。

```bash
set -eu
(cd "$PACKET" && sha256sum -c --quiet SHA256SUMS)
base=$(git merge-tree --write-tree 60d78e6a 9c7fd41f)
(
  mkdir "$tmp/objects" "$tmp/tree"
  export GIT_INDEX_FILE="$tmp/index"
  export GIT_ALTERNATE_OBJECT_DIRECTORIES="$(git rev-parse --path-format=absolute --git-path objects)"
  export GIT_OBJECT_DIRECTORY="$tmp/objects"
  git read-tree "$base"
  git apply --cached --check "$PACKET/final-services.patch"
  git apply --cached "$PACKET/final-services.patch"
  git write-tree
  git diff --name-only --cached "$base"
  git checkout-index --all --prefix="$tmp/tree/"
)
(cd "$tmp/tree" && PYTHON="$PYTHON" bash "$PACKET/test.sh" "$sales" qa/test_ux_v4_matching.py "$sf" \
  -k 'sales or decline_survives or scheduled_direct_resume')
```

協作補件屬本機暫存證據。若以平行分支 `911cf34c`、`f26c8a12` 為底，應分別核對 `for-matching-911cf34c.patch` 與 `for-subscriptions-f26c8a12.patch`，避免覆蓋其餘變動。未使用舊的 `current-services.patch`，未合併、未送審。

<a id="match613"></a>

#### ③ 接入 #613 後的分支與補件（2026-12-27）

GitHub 已合併 [UX5-MATCH #613](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/613)，候選 `911cf34c6e1f3d1f7d4077be92cc2d34510a4916`，合併版 `991d0cf8cdb4fe0717008e928b6dc0a28cfb1599`。由於 `project_suitability_gate` 與 `MatchingService.refresh_tracked` 已變動，確認目錄分支無進行中的 PR、候選或 CI 後，自 `ce8dde5d2472c90c3dff34f127debd9ac0f53bd7` 一般合併 `origin/dev`。目錄工作提交 `69561ad7f5fa94c23db66d4f934d5902571a9743` 已普通推送，樹 `a89921240908b596287fb9321b488047364f3ae5` 與合併前預查一致。相對 `991d0cf8` 的 12 個目錄差異檔均在本卡範圍。

| 執行位置 | 內容與結果 |
| --- | --- |
| 分支 `69561ad7` | 選測 18 過、7 敗、92 未選、2 則警告，退出 1。排程直接恢復 6、重評批次 5、非 M05 收據 1 均通過。停售專檔 6 過 7 敗，仍為上表 M03 選配與交接 4 項及 M02 草稿與審後資格 3 項 |
| 同版其他檢查 | 管理端建置成功，有 500 kB 區塊提示。JSDOM 直接恢復兩種範圍及 C-E01 共 3 過。合成環境載入 14 個模組。文件、契約與產生器一致性都通過，共 321 操作、627 schema、76 事件、584 正例、597 反例。上述檢查與 `git diff --check` 均退出 0 |
| 隔離樹 `4a5d6153d56a6356c682db696a3b67e78fbef67c` | 同版只套用下述兩檔補件後，停售 13 項與非 M05 收據 1 項全過，7 未選、2 則警告，退出 0。補件只在匯出的副本驗證，未納入本卡分支 |

```bash
# 沿用前節設定，於 69561ad7 執行
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 catalog_pytest "$sales" qa/test_ux_v5_catalog.py qa/test_ux_v4_matching.py "$sf" \
  -k 'sales or composed_reassessment_boundary or decline_survives or scheduled_direct_resume' --tb=line -v
npm run build --prefix apps/admin
node --test --test-name-pattern='scheduled direct resume|UC-02-C-E01' "$ui"
python3 -m longhao_platform.main --check
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
git diff --check 991d0cf8...69561ad7
```

本版核對 `git rev-parse 69561ad7:apps/api/src/modules/matching/service.py` 與 `911cf34c` 同檔均為 `f00697fa`，訂閱的 `service.py` 與 `522bcad6` 同為 `6c140945`。要重建隔離樹，沿用前節的臨時索引與匯出流程，改用 `base=$(git rev-parse 69561ad7^{tree})`。兩次 `git apply --cached` 都將單一補件換成 `"$PACKET/for-matching-911cf34c.patch" "$PACKET/subscriptions.patch"`。匯出後在該副本執行下列指令。

```bash
PYTHON="$PYTHON" bash "$PACKET/test.sh" "$sales" qa/test_ux_v4_matching.py -k 'sales or decline_survives'
```

目前分支尚未包含 UX5-SUBSCRIPTION 的 `f26c8a12`。若後續版本已包含該變更，須重新核對 M02 原檔，當時的專用補件為 `for-subscriptions-f26c8a12.patch`。兩個服務檔的正式修復仍待 Supervisor 依 §0.7 協調原卡範圍。#613 的合併紀錄不計入本卡 `operational_acceptance_sha` 或 `ux_v5_acceptance_report`，本卡仍待獨審、CI、合併及 Windows 同版驗收。

<a id="sales-integrated"></a>

## §0.7 三項回歸與跨模組停售檢查（2026-12-27）

本輪接續 [Antigravity 對 #641 的三項裁決](#post641)（原候選 `7737dafc7e494f193c2b016890253c96c457e338`，合併版 `fdf453d0aaa6e8f1ef8df690ddaa90c6aa851c3c`，請求 `d239a5848f084aa3a6ad57eeb7d5e694`）。
[子流程步驟](#子流程步驟)對照 UX4 的 14 步、6 個例外，[畫面專屬狀態](#畫面專屬狀態)對照 8 個狀態。請逐項核對下表與原表，首輪一併列出同類入口的問題。

| 版本 | 用途 |
| --- | --- |
| `1a4c7d5c104bede887738bd480f9201ea105184a` | 原分支、原 13 例重現。①② 已在此版，③ 尚缺兩個服務 |
| `81385aaff4a56fd060ce2e20a0c5af4f2775c396` | 正常合入 `origin/dev@5be3f5a444ff74f5df0a9fc0d9a275f8443db629`。兩個服務與重現版相同 |
| `af7cef76d64f417c2b9496697251a60aeba86fc2` | 只改 `apps/api/src/modules/matching/service.py`、`apps/api/src/modules/subscriptions/service.py`。不再以舊收據或單獨的適合度結論放行新售 |
| `7923ec197ab71ce63250f889a782dc66a8b08ec3` | 只增強 `tests/modules/catalog/test_ux5_catalog_sales.py`。原 13 例中的 4 例增加重送斷言，另加 1 例首次修訂。後續驗收文件提交的完整候選 SHA 以 PR head 和 handoff 為準 |

### 缺陷、正式入口與重跑結果

| 退修與範圍 | 原始碼及判斷 | 舊版 → 修正版、命令對照 | 仍需驗收 |
| --- | --- | --- | --- |
| ① C-3/4/5、C-E01，排程版直接恢復 | `catalog/listing.py::_scheduled_pause`、`service_restriction` 及 `resume_readiness.py::evaluate_resume_command` 沿用暫停決定、負責人，按實際恢復時刻驗新鮮度。兩種既有服務處置由 `CatalogResumePanel` 顯示 | [原 T 前誤開新售](#post641)與[期限反例](#freshness641) → B 中 `scheduled_direct_resume` 6 過，含早到與晚到回執、維持暫停與只恢復核定服務。T 前不回退 v1，過時訊號不補發 | 同版 Windows 兩畫面 |
| ② B-3/4、B-E01，重大變更與舊受眾 | `_CatalogMatchingInputs.receive/read` 與 `catalog/listing.py::reassessment_revision` 依租戶、客戶、決定、記錄及到期時間選批次 | [舊批次跨越 hold、換人或改文案](#post641) → B 中 `composed_reassessment_boundary` 5 過。比對評估、稽核及 outbox，保留同批晚回執與再次指派 | 正式排程與持久化 |
| ③ C-3，會員、業務與交接 | `matching/http.py` 由驗證身分取得租戶及會員。會員 GET 與業務 `available_services` 都經 `_sale_view`，沒有可售項目顯示無匹配。內部歷史查詢和評估摘要保留。M02 取得 `MatchingService.subscription_input` 前同時驗評估與所有選取版本 | A 中停售仍可交接、選配重送 200、舊 ETag 新鍵 412、目前 ETag 新鍵 200 → B 的 `prevents_new_subscription` 三種選配皆 409 `matching_selection_ineligible`，建單 409 `match_handoff_unavailable`。可另選其他模型，原交接失效 | 跨程序同時寫入未驗 |
| ③ C-3，重送與關閉交接 | `_command` 先驗同鍵內容，再按原收據的來源與說明版本查 `PortfolioCatalogService.blocked_for_sale`。後者按租戶讀 `customer_record`，只判定 M05 持有的模型。會員可用新選擇替代停售的未訂閱交接 | A 的來源移除、不可讀、換說明三例均重送 200 → B 的 `selection_replay` 三例均 409，改內容仍為鍵衝突。非 M05 的 `decline_survives` 原拒絕意向與收據保留。C 中多選含停售、換來源或換文案皆整筆拒絕，單選其他模型可查原交接且不再顯示失效版本 | 非 M05 仍依原來源規則 |
| ③ C-3，建單、退補與修訂 | `subscriptions/http.py` 限會員本人，`Subscriptions._terms` 取可信交接。兩個 `create` 重送入口與 `revise` 先驗指紋，再由 `_check_draft_replay` 查 M01 未簽稿與 M02 綁定項目，拒絕時不消耗新鍵 | A 建單同鍵、同交接新鍵均 201，修訂重送 200 → B 均 409 `match_handoff_unavailable`，篡改內容 409 `idempotency_conflict`，業務代辦 403。C 首次修訂遭拒，原稿、版本與請求紀錄不變，改選其他模型才另存變更前原件 | 合成會員及契約 |
| ③ C-3/5，送簽、承接、續期與歷史權益 | `contracts_entitlements/service.py` 的送簽與承接呼叫 `guard_terms`，續期呼叫 `guard_renewal`。交接關閉後 `_eligible_after_review` 經 `_sale_inputs` 檢查申辦原選配、最新適合度、原價格及契約包。既有 `_CatalogSales` 在組裝邊界保留最後檢查 | [原建單 201、送簽 202](#sales641)，A 中契約層已拒絕但審後資格仍為真 → B 資格為假，首次送簽、退補再簽、公司承接及新續期皆 409 `subscription_terms_unavailable`。既有效申辦可查回，原權益、網站回執和歷史不變。復售回執後同鍵只建下一期鎖定權益 | 真實網站回執未驗 |

本輪只在兩個服務檔消費既有查詢，沿用兩份 HTTP 路由與共用投影。未改寫研究審查、簽署或發布權限。M05 上架決定只約束服務範圍，對客建議仍須分析師逐次確認。

### 可重跑的分支檢查

在各版乾淨副本的根目錄執行。Python 3.12.3、pytest 9.2.0、Node 22.23.5。測試均用合成對象與外部替身，實際命令走行程內 TestClient 與正式服務。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
sales=tests/modules/catalog/test_ux5_catalog_sales.py
sf=tests/modules/catalog/test_ux5_catalog_subflow_behavior.py
catalog_pytest() {
  python3 -c 'import sys,yaml,pytest; yaml.SafeLoader=yaml.CSafeLoader; sys.exit(pytest.main(sys.argv[1:]))' -q -p no:cacheprovider --tb=short -rs "$@"
}
# A · 1a4c7d5c，6 過 7 敗，退出 1
catalog_pytest "$sales" -v
# B · af7cef76，25 過 92 未選，退出 0。停售 13、非 M05 1、排程 6、批次 5
catalog_pytest "$sales" qa/test_ux_v4_matching.py "$sf" qa/test_ux_v5_catalog.py \
  -k 'sales or composed_reassessment_boundary or decline_survives or scheduled_direct_resume' -vv --tb=line
# C · 7923ec19，5 過 9 未選，退出 0。四例與 B 重疊
catalog_pytest "$sales" -k 'returned_application or checkout_checks_every_selected_version' -vv
```

### 補件校驗與隔離接合

原分支在 `81385aaf` 的 M03 與 `911cf34c` 同為 `f00697fa`，M02 與 `522bcad6` 同為 `6c140945`。
在本機補件目錄 `.artifacts/ux5-merge-1227-16/catalog` 執行 `sha256sum -c SHA256SUMS` 全數相符。用 `git apply --check` 確認適用後，僅納入下表前兩檔。未使用舊合併補件。

| 補件 | SHA-256 | 接合後的 Git blob |
| --- | --- | --- |
| `for-matching-911cf34c.patch` | `23204c8809d032cce2d35f14cee26f0b60c5e56f719573f54dd4365248bde3f7` | `6fe889300f1c6585a8ea388166c4e11efa48d06a` |
| `subscriptions.patch` | `99851b176d2bbf8b5cee876fa8db157700494935ef05b046ed7737f42e75c4c2` | `19d8112790836370bd8cd148af934126a23cb874` |
| `for-subscriptions-f26c8a12.patch`（只在臨時索引核對） | `cded6d1f59115de3c3fd4671b4bcf06942609ca7cab6adfc6e4eee65bc96677d` | `aeb1f9c207ec9afdc6b4a99fc64d550bf327a330` |

**隔離結果單列**　以 `af7cef76` 加上 M02 相依的七檔產生樹 `605b1f42d6af213c56715e9931cdbe0bfa1f35e5`，原停售 13 項與非 M05 收據 1 項通過，7 未選，退出 0。未計入正式分支，也不代表 SUBSCRIPTION 整卡可合併。

無策略的 `git merge-tree --write-tree af7cef76 f26c8a12` 退出 1。四處檔案衝突分別在共用投影、契約 domain、契約 service 與 UC-04 子流程測試。隔離時保留本卡的投影、測試與逐服務判斷，另取對方契約 domain 的 `Entitlement.for_read` 供延後終止的查詢使用。未改兩邊工作樹或分支指標，這些衝突仍需由 SUBSCRIPTION 復工時正式接合。兩個停售服務檔無文字衝突。

M02 的 `subscriptions/service.py` 原差異與接合後差異均為 211 行新增、82 行刪除。原始 `--full-index` 差異 SHA-256 為 `bf6182c86a973f6cf04d31471864137e623d8d587e339707f6a8a3537b3755b4`。下方兩次比對增刪行的 SHA-256 均為 `0fb530afa984094fa47468841df8a5bb692c288c6a40dd1da452e1287f59da2e`。

在有上述 Git 物件及補件的主機，設定 `P` 為補件目錄、`PYTHON` 為專案直譯器的絕對路徑，沿用前述 `sales`。重跑不需要切換分支。

```bash
set -eu
v=af7cef76d64f417c2b9496697251a60aeba86fc2
f=f26c8a12fbdc89ecb78e62deb4fa9794ec079f37
s=apps/api/src/modules/subscriptions/service.py
tmp=$(mktemp -d)
(cd "$P" && sha256sum -c --quiet SHA256SUMS)
git diff --full-index "$v^" "$f" -- "$s" > "$tmp/f26-subscription-original.patch"
sha256sum "$tmp/f26-subscription-original.patch"
a=$(git merge-tree --write-tree -Xours "$v" "$f")
b=$(git merge-tree --write-tree -Xtheirs "$v" "$f")
(
  export GIT_INDEX_FILE="$tmp/index"
  git read-tree "$f"
  git apply --cached --check "$P/for-subscriptions-f26c8a12.patch"
  git apply --cached "$P/for-subscriptions-f26c8a12.patch"
  test "$(git rev-parse ":$s")" = "$(git rev-parse "$a:$s")"
  git read-tree "$v"
  git restore --staged --source="$a" -- api/openapi.yaml \
    apps/api/src/modules/{subscriptions,contracts_entitlements}/{service,http}.py \
    workers/tasks/contracts_entitlements/tasks.py
  git restore --staged --source="$b" -- apps/api/src/modules/contracts_entitlements/domain.py
  git write-tree
  git diff --cached --numstat "$v" -- "$s"
  git diff --cached "$v" -- "$s" | grep '^[+-]' | sha256sum
  git diff 522bcad6 "$f" -- "$s" | grep '^[+-]' | sha256sum
  git checkout-index --all --prefix="$tmp/tree/"
)
(cd "$tmp/tree" && PYTHON="$PYTHON" bash "$P/test.sh" "$sales" qa/test_ux_v4_matching.py -k 'sales or decline_survives')
```

### 受影響回歸與審查範圍

`af7cef76` 以後兩個服務均未再修改。`edfccdf3edfc2b4bbd8cbbc280f1c07f27b0a9ce` 和 `1296ead1217b86c348e38d635d0d87000bf01b6d` 只更新本文件。以下在上節環境分組執行。各組列出起跑 SHA，重複選測不加總。

```bash
# 目錄
catalog_pytest tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_postgres_host.py \
  --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py --ignore="$sales" -k 'not postgres' -v
catalog_pytest qa/test_ux_v{4,5}_catalog.py -v
catalog_pytest "$sales" qa/test_ux_v4_matching.py -k 'sales or decline_survives' -vv
# 匹配
catalog_pytest tests/modules/matching --ignore=tests/modules/matching/test_ux5_postgres_recovery.py \
  --ignore=tests/modules/matching/test_ux5_matching_migration.py \
  -k 'not configured_postgres_host and not rebuilt_postgres_repository' -v
catalog_pytest qa/test_ux_v{4,5}_matching.py -v
# 申辦與退補
catalog_pytest tests/modules/ux5_subscription/ -v
catalog_pytest tests/modules/ux5_subscription/test_ux5_subflow_behavior.py -k an_unknown_result_is_looked_up -vv --durations=2
catalog_pytest qa/test_ux_v{4,5}_subscriptions.py -v
catalog_pytest tests/modules/ux5_subscription/ -vv --durations=3
# 離線收據與法遵
catalog_pytest tests/e2e/ux5_uat/test_catalog.py qa/test_ux_v4_compliance.py -v
catalog_pytest tests/e2e/ux5_uat/test_catalog.py -vv
# 管理端與契約
node --test --test-concurrency=2 apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
node --check apps/admin/tests/catalog-layout.test.mjs
npm run build --prefix apps/admin
node --test --test-concurrency=2 apps/admin/tests/matching-desktop.test.mjs tests/modules/matching/ux5-*.test.mjs
node --test --test-concurrency=1 apps/admin/tests/subscription-{change,states}.test.mjs
python3 -m longhao_platform.main --check
for check in validate_sql validate_contracts check_contract_generator_parity validate_docs; do
  python3 "scripts/$check.py"
done
git diff --check 5be3f5a4...HEAD
```

| 項目 | 實際結果 |
| --- | --- |
| 目錄 | `af7cef76` 364 過、3 項 PG 未選。另排除兩份 PG 檔及單獨執行的停售檔。`7923ec19` QA4/5 共 44 過。`1296ead1` 全部停售 14 項與非 M05 拒絕收據 1 項同跑，15 過、7 未選。皆退出 0 |
| UI 與建置 | `af7cef76` 目錄 App/JSDOM 138 過，含 S02.1、S02.2、兩種排程恢復、權限、版本衝突、同步未知與查原筆。`edfccdf3` 匹配 181 過、畫面腳本語法、TypeScript 和 Vite 建置成功。`1296ead1` 申辦 45 過。均退出 0，三組行為測試均 0 跳過 |
| 組裝及契約 | `7923ec19` 載入 14 模組。`edfccdf3` SQL 語法 14 檔、2819 敘述，契約 321 操作、627 schema、76 事件、584 正例、597 反例。`1296ead1` 產生器一致，文件 253 個驗收案例、182 列追蹤，均退出 0 |
| 法遵與離線收據 | `7923ec19` 起跑，期間 HEAD 前進到 `edfccdf3`，85 過 3 敗，退出 1。法遵 13 過，離線 `test_catalog_dispatch_and_cli` 三例均因 `wrong tool checkout` 拒收。固定 `edfccdf3` 原樣重跑整份收據，75 過、退出 0。沒有鬆綁版本檢查，也未執行瀏覽器 |
| 匹配 | `af7cef76` 模組 364 過、2 個 PG 案例未選，另排除 PG 復原及 migration 檔。`1296ead1` QA4/5 共 17 過。兩組退出 0 |
| 申辦 | `af7cef76` 首跑 75 過、1 敗，退出 1。下節記錄時間差及同版對照。`1296ead1` 全套重新執行 76 過，QA4/5 共 8 過，兩組退出 0。未改原測試或延長重試時間 |

### UC-04 退補計數的時間差

`af7cef76` 首跑第 30 例 `an_unknown_result_is_looked_up_before_the_return_is_sent_again[False]` 在 `tests/modules/ux5_subscription/test_ux5_subflow_behavior.py:1630` 回報工作已完成但計數 1，預期 2。單獨重跑兩種情境在 `edfccdf3` 均通過，74 未選、退出 0。

在 `1a4c7d5c` 及 `1296ead1` 的乾淨副本各執行下列診斷，皆在原第 1630 行退出 1。兩版同樣觀察到 `retry 1` → `gate_not_satisfied done correction_requested [1, 1]`。第一次超時後，`TaskRunner.fail` 排定兩秒後再試。測試在裝上第二個計數器前先以 POST 嘗試承接。若到達重試時間，`correlation_middleware` 的 `world.tick()` 已讓 `CompanyReturnWorker` 查原筆並完成更正請求。M02 先因 KYC 擋下承接，未走到本次服務條款檢查。各一筆退回及更正請求，沒有重複送出。本卡未改 UC-04 測試、計時器或重試邏輯。建議 SUBSCRIPTION 在首次退補前固定測試時鐘，以免重試早於計數。

```bash
python3 - <<'PY'
from contextlib import closing
from datetime import datetime, timezone
from time import sleep
import pytest, yaml
yaml.SafeLoader = yaml.CSafeLoader
from tests.modules.ux5_subscription import test_ux5_subflow_behavior as u
with pytest.MonkeyPatch.context() as m, closing(u.harness.__wrapped__(m)) as fixture:
    h = next(fixture)
    accept = u.ReturnCase.accept
    def after_deadline(case, *args, **kwargs):
        job, = case.recorded()[1]
        print("before", job.status, job.attempt_count, flush=True)
        sleep(max(0, (job.next_attempt_at - datetime.now(timezone.utc)).total_seconds()) + .1)
        result = accept(case, *args, **kwargs)
        job, = case.recorded()[1]
        print("after", result.body["code"], job.status, job.result["state"], [len(rows) for rows in case.asked()], flush=True)
        return result
    m.setattr(u.ReturnCase, "accept", after_deadline)
    u.test_uc04_b_n01_an_unknown_result_is_looked_up_before_the_return_is_sent_again(h, u.m01.__wrapped__(h), m, False)
PY
```

### 契約、上線限制與兩項正式驗收

- 沿用 `PortfolioCatalogReviewRequest`、`PortfolioResumeRequest`、`SubscriptionCreate`、`SubscriptionRevision`、版本標頭及冪等鍵。M05 依租戶、模型讀現有來源版與說明版。未更動 API、事件、權限矩陣、fixture、資料表或 migration，無歷史回填。SQL 檢查不含 PostgreSQL 實跑及 RLS。
- 本次 dispatch 由 `1a4c7d5c` 接續，除正常同步 dev 外，僅新增兩個服務的停售判斷、停售測試與本文件。共用投影、HTTP、畫面均沿用前輪內容。合成環境透過 `bind_catalog_matching`、`bind_catalog_subscriptions` 組裝。正式 host 需由可信來源提供 M05 的即時可售查詢，未綁目錄的來源沿用其原規則。外部供應商、跨程序一致性、正式新鮮度政策與公司授權仍待核對。
- `operational_acceptance_sha` 待 Antigravity 獨審、同一候選必要 CI、合併及新合併 SHA 的營運複驗。此版 `ci.yml` 無獨立 `quick-checks` 工作，依 candidate lifecycle 在本機驗證後交審。完整 CI 結果以同一 SHA 實際工作紀錄為準。
- `ux_v5_acceptance_report` 待同一合併 SHA 的 Windows 1440×900 繁中 S02.1、S02.2 原圖與 TAP。依[本檔 Windows 取證命令](#歷次退修與本輪驗收責任)保存來源、權限不足、未知查原筆、限制、恢復與排程畫面。VM 未啟動伺服器、瀏覽器或容器。既有 Edge S02.1 唯讀探測與 Linux 行為測試均無法涵蓋兩畫面正式驗收。

<a id="post654"></a>

## §0.7 S02.1 可訂閱版本與現行限制（2026-12-28）

Antigravity 依驗收請求 `323652e43f2641169ba990cb7d035b4a` 退回 [#654](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/654)。
原候選 `f3bff930de0a67f3ac773db142d4ff988e077f97` 與合併版 `313f3a1fdd0eb69b8635773cbe96caff33ff767c` 的目錄元件、測試與後端相同。
本輪在 `codex/ux5-catalog` 正常合併 `dev`，`267cd9cbcd80dbb59db293ae7e7ae2cf771e0d05` 與基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480` 的檔案樹相同。

### 修正位置與驗證

`apps/admin/src/screens/catalog.tsx` 讀取員工清單，`checkSync` 查原決定，收到確認後重讀。
`CatalogWorkbench.tsx` 的「型錄篩選」把所選視圖交給 `apps/admin/src/features/catalog/modelStatus.ts` 的 `filterRows → inView`。內部核定版仍由 `isPublished` 標示。
`apps/api/src/modules/catalog/listing.py` 的 `staff_facts` 以 `customer_record` 逐筆給出 `customer_visible`，與 `service.py` 的會員查詢 `list_public`、停售檢查 `blocked_for_sale` 共用判斷。
下表 A2 代表 `model-a` 快照 v2，其餘類推。

| 退修情境 | 修正依據與行為 | 原候選實測 → 修正版實測 | 回歸位置 |
| --- | --- | --- | --- |
| ① A-5、B-4、C-5 對外拒收、待同步或未取得回執 | 「可新訂閱」須有 `customer_visible === true` 且新訂閱為 `open`。新版等待回執時，仍可列出會員看得到的前版 | 原列 A2、C1、D2、E1 → 只列 A2、D1，與會員目錄及停售查詢相符。C1 拒收，D2 待同步，E1 查無回執 | UI `S02.1 views follow` 核對會員的來源版與說明版、畫面的模型及快照 |
| ① C-5 排程直接恢復 | 以恢復事件的 `effective_at` 固定時鐘，分別查到期前、到期查無回執、查原筆確認後 | UI／會員筆數 0/0、1/0、1/1 → 0/0、0/0、1/1。提前取得回執也須等到期，僅一次恢復命令 | UI `scheduled direct resume` 兩種既有服務範圍 |
| ② C-3、C-5 新版復售後仍有舊暫停紀錄 | `hasCurrentPause` 核對新售仍受限，且本列 `pause` 的 ID 等於 `service_restriction.review_id`。「僅既有服務」另須 `keep_active`。無限制資料且未曾核定時才用該列暫停狀態 | 兩視圖都列 A1、B1 → 都只列 B1。全部七列保留。再暫停 A2 後「暫停」為 A2、B1，「僅既有服務」仍只有 B1。首次核定前暫停只入「暫停」 | UI `S02.1 views follow`、`S02.1 views retain` |
| C-N01 跨模型對照 | 原測試只設定供應者的下一次回答。改在該案例中對 A、B 各呼叫 `h.accept` 經正式同步查詢取得回執 | 限制前兩列均可新訂閱，停止 A 新售後只剩 B，會員清單為 B1、`description-v1` | UI `UC-02-C-N01`，原契約依據、影響摘要與清除篩選斷言保留 |

### 重現與回歸命令

Node 22.23.5、Python 3.12.3、pytest 9.2.0。由專案根目錄執行。UI 是 `apps/admin/tests/catalog-subflows.test.mjs`，透過 `catalog-host.mjs` 掛載正式 App、JSDOM、行程內 HTTP 路由及目錄服務。僅使用合成身分、來源、服務關聯、外部同步及記憶體儲存。會員查詢使用會員身分，員工清單使用產品營運身分。

在原候選與 `5735053efacb2dc7be9c146db0778c124f5239c2` 各以 `node --input-type=module` 重跑上述請求內的兩個原探針，2 敗退出 1 → 2 過退出 0。以下在臨時副本只換入新測試，可獨立重現相同差異，不切換工作樹。

```bash
python3 - <<'PY'
from pathlib import Path
from subprocess import check_output, run
from tempfile import TemporaryDirectory
with TemporaryDirectory() as work:
    archive = check_output(["git","archive","f3bff930de0a67f3ac773db142d4ff988e077f97"])
    run(["tar","-x","-C",work],input=archive,check=True)
    ui = "apps/admin/tests/catalog-subflows.test.mjs"
    (Path(work)/ui).write_bytes(check_output(["git","show","65953931:"+ui]))
    deps = Path("apps/admin/node_modules")
    (Path(work)/deps).symlink_to(deps.resolve(), target_is_directory=True)
    raise SystemExit(run(["node","--test",r"--test-name-pattern=S02\.1 views|UC-02-C-N01|scheduled direct resume",ui],cwd=work).returncode)
PY
```

以下五例在上述原版副本及純測試提交 `65953931c6fdeec66fe53a4e6be1f92b738bec14` 均為 3 過 2 敗，退出 1。
僅修正①的 `7a3369b3c72e61751957b8f6dc397bf75ee8ac21` 為 4 過 1 敗，退出 1，僅餘兩視圖多列 A1。
修正②後 `5735053e` 為 5 過，退出 0。

```bash
node --test --test-name-pattern='S02\.1 views|UC-02-C-N01|scheduled direct resume' apps/admin/tests/catalog-subflows.test.mjs
```

另驗證 C-N01 的前置條件。以上述臨時副本命令把 `git archive` 版本改為 `5735053e`、`git show` 版本改為 `f3bff930`，只選 `--test-name-pattern=UC-02-C-N01`。舊測試期待 B，實際無可訂閱列，1 敗退出 1。兩個模型各取得回執後，同版產品碼通過此例。

```bash
npm run build --prefix apps/admin
node --test --test-concurrency=2 apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
node --test --test-name-pattern='catalog' apps/admin/tests/foundation.test.mjs
node --check apps/admin/tests/catalog-layout.test.mjs
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/catalog/ \
  --ignore=tests/modules/catalog/test_ux5_postgres_host.py \
  --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres' qa/test_ux_v{4,5}_catalog.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/e2e/ux5_uat/test_catalog.py
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
git diff --check origin/dev...HEAD
```

| 版本與檢查 | 結果 |
| --- | --- |
| `5735053e` 管理端 | TypeScript、Vite 建置退出 0，Vite 提醒主檔最小化後大於 500 kB。目錄 App／JSDOM 140 過，含上述五例、UC-02 A/B/C、拒權、衝突及未知查原筆，0 跳過，退出 0 |
| `5735053e` 啟動的 Python 目錄及 QA4/5 | 422 過、3 項 PG 未選、退出 0，含 14 項跨模組停售測試。此組與離線收據各有一次 Starlette TestClient 相依套件棄用警告。排除兩份 PG 檔。執行中僅新增下列瀏覽器測試步驟，Python、App 與 JSDOM 測試檔未變 |
| `a851d80c8506afd77f41bf8cae2060615499d959` | 共用介面的目錄衝突及撤權 3 過，離線收據 75 過。契約 321 操作、634 schema、76 事件、584 正例、597 反例及產生器比對通過。`node --check`、`git diff --check` 通過，各命令退出 0 |

### 交審與正式驗收

- 僅修改 `modelStatus.ts`、`apps/admin/tests/catalog-subflows.test.mjs`、`apps/admin/tests/catalog-layout.test.mjs` 及本文件。沿用 `types.ts` 的 `CatalogFacts` 與 OpenAPI，沒有變更 API、事件、權限、資料表、migration、歷史資料或後端停售判斷。目錄核定不替代分析師逐次確認。未連真實 Pantheon、LegendFlow 或 Agora／Servant，正式授權與新鮮度政策沿用前述待核事項。
- `operational_acceptance_sha` 待 Antigravity 獨審、同一候選 CI 及實際合併後，依新合併 SHA 重跑目錄與停售整合驗收。PR 及 handoff 記錄最後候選 SHA。此版 CI 無獨立 `quick-checks`。
- `ux_v5_acceptance_report` 待同一合併版的 [Windows 取證](#歷次退修與本輪驗收責任)。瀏覽器腳本新增 `S02.1-open-unknown`、`S02.1-open-confirmed`，核對拒權、限制、恢復及舊版仍可查。保留 1440×900 繁中 S02.1、S02.2 原圖與 TAP。此 VM 只驗腳本語法，沒有啟動瀏覽器、伺服器或 PG。

<a id="pr686-recheck"></a>

## §0.7 PR #686 同步 #684 後的複驗（2026-12-30）

舊候選 `b74ac29b6919b7c50e6e7eb35cc96da2bf1287b0` 的 [CI 失敗紀錄](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52198049761/job/161413123718) 顯示 analytics 有 379 過、13 項預期失敗、1 敗。Antigravity 對該版的核准只適用於該 SHA。
在原分支普通合併 `dev` 的 `562b9208c53ce31f21b87e36b9c8174ebcdab7f2`，得到 `9f7ea0d27e89599dcff2049821186b75b0d6b347`。這是本輪本機受測版。最終候選、快檢與審查以 [PR #686](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/686) 和同版交接紀錄為準。

### CRM 歷史聯絡結果

| 觸發情境 | 實際路徑與修正邊界 | 結果 |
| --- | --- | --- |
| G6/G9 首筆記錄有意願 | `tests/modules/analytics/test_ux5_remaining_product_gaps.py` 由 `Seeder.call` 送出 `record_outcome`。M10 的 `apps/api/src/modules/crm/ux_sources.py` 在 `_case_command` 核對時間與通路，在 `_record_contact` 驗證真實聯絡、需求及下次時間 | 合併前在 `b74ac29b` 原地重跑，第一筆 POST 因缺 `contacted_at` 回 422，1 敗、退出 1，與上述 CI 相同 |
| 多次聯絡、結案及反轉冪等紀錄順序 | [#684](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/684) 補齊有意願的聯絡時間、電話通路、需求摘要及延後聯絡的未來日期。測試檔與 #684 合併版逐位元相同，沿用原 CRM 驗證 | `9f7ea0d2` 同例與兩項 CRM 回歸共 3 過、退出 0。09:05 未聯絡、09:15 有意願、09:25 延後、09:35 婉拒。反轉後仍按原時間查得後三項結果 |

在各版根目錄以 Python 3.12.3、pytest 9.2.0 執行。舊版只跑 `"$probe"`，合併後執行以下命令。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
git merge-base --is-ancestor 2a3368bcf5ddd06321de397378f39c1f663351a5 HEAD
git diff --exit-code 2a3368bcf5ddd06321de397378f39c1f663351a5 HEAD -- tests/modules/analytics/test_ux5_remaining_product_gaps.py
probe=tests/modules/analytics/test_ux5_remaining_product_gaps.py::test_g6_g9_historical_crm_contact_outcomes_multiple_commands_and_reordering
python3 -m pytest -q -p no:cacheprovider --tb=short "$probe" \
  tests/modules/crm/test_ux5_opportunity_flows.py::test_contact_results_carry_their_own_facts \
  tests/modules/crm/test_ux5_opportunity_flows.py::test_b_n01_the_need_comes_before_the_assessment_and_the_offer
```

### 目錄及驗收範圍

相對上述 `dev`，變更限於 `apps/admin/src/features/catalog/modelStatus.ts`、`apps/admin/tests/catalog-subflows.test.mjs`、`apps/admin/tests/catalog-layout.test.mjs` 和本文件。前三檔與 `b74ac29b` 相同。沿用 [S02.1 退修與回歸命令](#post654)，檢查 `filterRows` 與 `customer_record`、`service_restriction` 的結果。未改 API、事件、RBAC、migration 或資料。目錄核准不取代逐次建議的分析師確認。

| `9f7ea0d2` 檢查 | 實測結果（各命令退出 0） |
| --- | --- |
| A-5、B-4、C-3、C-5 及六項例外 | Node 22.23.5 建置成功，Vite 提醒主檔超過 500 kB。App／JSDOM 140 過、0 略過。可新訂閱僅 A2、D1，暫停及僅既有服務僅 B1，七版歷史都可查。排程恢復前、到期無回執、確認回執後，UI／會員依序 0/0、0/0、1/1 |
| 目錄、QA4、QA5 | 422 過，含 14 項跨模組停售案例、未授權與撤權、重大風險變更只重評受影響對象、純文字修正不建工單、排除終止服務。排除兩份 PG 測試檔，另有 3 項 PG 未選 |
| 共用狀態與離線收據 | Foundation 目錄 3 過，涵蓋衝突比較、撤權、不可沿用驗證。離線收據 75 過。瀏覽器腳本僅驗 `node --check` |
| 契約與檢查工具 | 契約 358 項操作、702 個 schema、82 種事件、653 正例、664 反例。產生器一致。`python3 scripts/validate_docs.py` 通過，`python3 -m pytest -q -p no:cacheprovider --tb=short tests/test_run_quick_checks.py` 42 過。此項是快檢工具測試，正式快檢另看 PR 的 `quick-checks` 工作 |

使用合成身分、合成供應者、記憶體儲存及行程內 HTTP。Starlette 對 TestClient 相依套件發出棄用警告。未在 VM 啟動瀏覽器、伺服器、容器或 PostgreSQL。真實外部整合、正式授權和新鮮度政策仍待驗。

| 驗收項 | 狀態與證據要求 |
| --- | --- |
| `operational_acceptance_sha` | 待證。PR 快檢通過後交新候選獨審，核准後由 GitHub bus 跑同版完整 CI。待實際合併進 dev 後，以該次合併 SHA 重跑目錄、跨模組停售與恢復，不填本地同步提交 |
| `ux_v5_acceptance_report` | 待證。依[既有 Windows 命令](#歷次退修與本輪驗收責任)取同一合併版 1440×900 繁中 S02.1、S02.2 原圖與 TAP，含拒權、查原筆、`S02.1-open-unknown` 0 筆及 `S02.1-open-confirmed` 1 筆。`.github/workflows/ux5-catalog-windows.yml` 的 `PRODUCT_SHA` 和 `tools/ux5-catalog-windows/run_catalog.py` 的 `PRODUCT` 均固定為 #654 的 `313f3a1fdd0eb69b8635773cbe96caff33ff767c`，其原件只適用舊產品 |

<a id="pr737-recheck"></a>

## §0.7 PR #737 新分支複驗（2026-12-30）

[PR #737](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/737) 由 `dev` 的 `287bdc8b1a5fb90ffef316f8f27e7a5f00068a04` 另開 `codex/ux5-catalog-clean`。交審候選為 [#737 的最後一筆提交](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/737/commits)，以 `git ls-remote origin refs/pull/737/head` 讀取完整 SHA，與 PR 本文及交接的 `CANDIDATE_SHA` 核對。該版重跑結果和快檢連結同列於 PR 本文，供 Antigravity2 獨審。

#686 因分支歷史關閉。以共同基底 `562b9208c53ce31f21b87e36b9c8174ebcdab7f2` 到來源 `86519d1577edb4399484c9a5d7833bfee474d614` 的四檔差異建立移植提交 `299ec95894925b417479fde41223b7f3365341d1`。四檔與來源逐一相同，樹為 `a2659be16bbd0c6a0c29bc7393cc9884e756e6d7`，保留 #730 三檔。後續僅更新本文件。未合併舊分支，舊核准、快檢及 CI 均不沿用。

| #654 退修 `323652e43f2641169ba990cb7d035b4a` | `287bdc8b` 加新測試 → `299ec958` | 正式路徑與斷言 |
| --- | --- | --- |
| A-5、B-4、C-5 等待同步、拒收、查無回執 | A2、C1、D2、E1 → A2、D1。排程到期無回執由誤列 A2 改為空，原筆確認後才列 A2 | `CatalogWorkbench → filterRows → inView` 同時要求 `staff_facts.customer_visible` 和新售開放。UI `S02.1 views follow`、`scheduled direct resume` 核對會員清單及恢復命令次數 |
| C-3、C-5 暫停歷史、僅既有服務 | 兩視圖從 A1、B1 → B1。全七版保留，首次核定前暫停仍可查 | `hasCurrentPause` 依現行限制對應本列暫停決定。UI `S02.1 views` 兩例及 `UC-02-C-N01` 驗兩模型各自收到回執後只停售 A |
| B-4 同一快照兩版說明 | 待回執、未知、已接收各為 copy-2、copy-2、copy-2 → copy-1、copy-1、copy-2 | M05 合成 HTTP 與 `blocked_for_sale` 逐版比對 `filterRows`，文案修正零重評。1 過，另 11 組篩選比對通過（8 組修正、3 組不變），退出 0。重跑方式見 PR 本文 |

沿用[原退修命令](#post654)，在暫存副本將 `git archive` 版本換為 `287bdc8b`、測試檔取自 `299ec958`，同五例 3 過 2 敗（退出 1）。在移植版直接跑五例全過（退出 0），`node --check apps/admin/tests/catalog-layout.test.mjs` 退出 0。前兩次基準環境因相依目錄遺失及重複載入 React 未能掛載，改用單一管理端相依目錄後才計入上述重現。Node 22.23.5、Python 3.12.3、pytest 9.2.0，僅用合成身分、替身供應者、行程內 HTTP 及 JSDOM。

| 正式驗收項 | #737 證據要求 |
| --- | --- |
| `operational_acceptance_sha` | 待同版快檢、獨審、完整 CI 與合併。依實際合併 SHA 重跑上表 A／B／C、六例外、跨模組停售及恢復後登記。API、事件、授權、資料表與 migration 均未變更 |
| `ux_v5_acceptance_report` | 待同一合併版 Windows 1440×900 繁中 S02.1、S02.2 原圖及 TAP，含拒權、查原筆、恢復與可訂閱 0 → 1 筆。VM 未跑瀏覽器或 PG。舊 Windows 工具仍固定 #654，需由維護者依新合併版取證。真實外部同步與正式政策仍待確認 |

<a id="pr737-uat"></a>

## PR #737 退修與複驗（2026-12-30）

### 失敗定位

[完整 run 52671640849，attempt 1，job 163004099975](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52671640849/job/163004099975)
的 `expected`、`checkout` 與看板 `ci_sha` 同為 `200b19be990ab12b757a2117d27dfc15c56fae81`。
Antigravity2 的前次獨審對應此版，generation `f7e391f1773d47a88ae9c22cdb8d387d`。
日誌較早的 `completed-count` 是 `tests/e2e/ux5_uat/test_runner.py` 明確要求的 S00.1 負向對照，`pair.exit=0`。
實際失敗在第 21 步 `Run built admin and UX5 module Node and DOM tests`，`dom.exit=1`。
3,782 例中 3,781 過、0 略過，唯一失敗為 TAP 223「缺 Profile 的釐清未送達，補齊後新案獨立，原評次才可核對」。
`apps/admin/tests/matching-context.test.mjs:550:3` 宣告案例，`:632:22` 在 `ui.find("重新整理").click()` 報 `Cannot read properties of undefined (reading 'click')`。

`shell/runtime.ts:idempotencyKey` 在命令鍵中加入 UUID。`MatchingScreen.tsx:command` 重播時先核對原評次，
未知狀態的 `StatePanel` 仍會顯示原鍵。舊測試只等整個面板包含 `412`，原鍵就可能滿足條件。
衝突回應真正到達後才會寫入 `changed`、顯示衝突警示與重新整理。Hosted 日誌沒有保留該次隨機鍵，
下表以合成鍵重現同一行堆疊，沒有改動正式元件、等待時間、儲存、重播或 HTTP 判斷。

| 情境 | 舊版或對照 | 共同修正及複驗 |
| --- | --- | --- |
| TAP 223 未送達 | `200b19be` 與第二親代 `b989815019f4606d9bb993c9b1b41913a5886f5d` 使用相同測試檔 `ca4893af`。兩版固定 412 前綴均在 632 行失敗（退出 1），舊候選改用 abc 前綴 1 過（退出 0） | [#673](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/673) 的 `c46785262a34146321d0d1c034c6cd40c8be5343` 已帶入 MATCH `2d2a135098cd1834721aa55affbaef97d6774f4f` 的測試檔 `0b686002`。`versionConflict` 同時要求 `role="alert"` 內「匹配版本衝突（412）」與可操作的「重新整理」。`52625bea` 同探針 1 過 |
| 另一處原案重播（舊 478 行） | 在 `b9898150` 暫存副本僅替換 `legacyKey`，預期 `changed`，實際 `unknown`（退出 1） | `52625bea` 相同替換 1 過（退出 0）。兩處都已改用 `versionConflict`，原本確認差異、不得操作新案與清掉原鍵的斷言仍在 |
| 同類判斷 | 全域搜尋 `textContent.includes("412")`。`tests/modules/matching/ux5-clarification-drawer.test.mjs` 直接從可操作抽屜首次送出，沒有先顯示未知原鍵。`ux5-evaluation-recovery`、`ux5-projection-read-recovery`、`ux5-document-reload-recovery` 等待具名 `request-412` | 抽屜原例在舊版固定 412 前綴亦通過。匹配整組另測，未更動其他卡的測試或產品程式 |

### 最小重現與原指令

Node 22.23.5。分別在前候選、舊基準與同步後的版本建置，使用獨立相依目錄及合成 HTTP。基準對照取 `git archive <SHA> apps/admin`，未移動工作分支。
以下第一個探針只固定 JSDOM 使用的 UUID 輸入。連號保留了新舊兩案鍵必須不同的斷言。

```bash
npm install --prefix apps/admin --ignore-scripts --no-audit --no-fund
npm run build --prefix apps/admin
file=apps/admin/tests/matching-context.test.mjs
pattern='缺 Profile 的釐清未送達，補齊後新案獨立，原評次才可核對'
probe="data:text/javascript,import c from 'node:crypto';let n=0;c.randomUUID=()=>'41200000-0000-4000-8000-'+String(++n).padStart(12,'0')"
node --import="$probe" --test --test-concurrency=2 --test-reporter=tap --test-name-pattern="$pattern" "$file"
node --import="$probe" --test --test-concurrency=2 --test-reporter=tap --test-name-pattern='^412 comparison survives' tests/modules/matching/ux5-clarification-drawer.test.mjs

# 只在上述暫存副本驗另一個固定原鍵
sed 's/portfolio-matching:00000000-0000-0000-0000-0000000000de/portfolio-matching:41200000-0000-4000-8000-0000000000de/' "$file" > apps/admin/tests/legacy-probe.mjs
node --test --test-reporter=tap --test-name-pattern='^原案核對時版本倒退' apps/admin/tests/legacy-probe.mjs
```

舊候選重跑 [CI 的 DOM 命令](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/200b19be990ab12b757a2117d27dfc15c56fae81/.github/workflows/ci.yml#L292-L305)。
為可重現，僅對 `matching-context.test.mjs` 子行程指定相同鍵前綴。VM 未設 `GITHUB_ACTIONS`，未啟動瀏覽器或伺服器。

```bash
set -o pipefail
export RUNNER_TEMP="$(mktemp -d)"
cat > "$RUNNER_TEMP/key.cjs" <<'JS'
if (process.argv[1]?.endsWith('/matching-context.test.mjs')) {
  let n=0;
  require("node:crypto").randomUUID=()=>"41200000-0000-4000-8000-"+String(++n).padStart(12,"0");
}
JS
export NODE_OPTIONS="--require=$RUNNER_TEMP/key.cjs"
node --test --test-concurrency=2 --test-reporter=tap \
  apps/admin/tests/*.test.mjs apps/admin/tests/workbench-return-focus.mjs \
  apps/admin/tests/recovery-return-focus.mjs apps/admin/tests/research-revision-validation.mjs \
  tests/modules/*/ux5-*.test.mjs | tee "$RUNNER_TEMP/ux5.tap"
unset NODE_OPTIONS
```

本機舊版 TAP 共 3,683 例，3,669 過、3 敗、11 個瀏覽器案例略過，退出 1。另有一個內嵌 audit PG 測試略過。
TAP 223 同行同錯，222「已寫入」通過。以下兩項只見於本機，未計入 hosted 失敗。

- `tests/modules/analytics/ux5-cost-conservation.test.mjs` 在約 2 GiB 觸及 V8 heap 上限，程序中止，造成計數差異。原 SHA 單跑
  `NODE_OPTIONS=--max-old-space-size=6144 node --test --test-concurrency=2 --test-reporter=tap tests/modules/analytics/ux5-cost-conservation.test.mjs`，570 過、0 略過，退出 0。
- `tests/modules/analytics/ux5-improvement-handoff-ui.test.mjs:200`「核對發現來源換版或數值、規則、證據不符時禁止送出」在仍顯示「正在核對」時斷言「來源不一致」。[#731](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/731) 已改等指定結果。

### 同步與 UC-02 對照

普通合併 `80fc0ef47d1e02ea5ca5b18386b056734879aa5b` 的兩親代為 `200b19be990ab12b757a2117d27dfc15c56fae81` 和 `52625bea487c6f1760f3245864fd912f9da55f18`。
兩份共用測試與第二親代逐位元相同，未重作修正。合併後執行上方最小重現 1 過，移除 `--test-name-pattern` 再跑 21 過。
`node --test --test-concurrency=2 --test-reporter=tap tests/modules/analytics/ux5-improvement-handoff-ui.test.mjs` 19 過，均 0 略過、退出 0。
本次 PR 與 dev 的差異仍只有 `modelStatus.ts`、`catalog-subflows.test.mjs`、`catalog-layout.test.mjs` 與本檔，API、事件、授權、資料表及 migration 無差異。

沿用[逐步差異表](#子流程步驟)、[八項專屬狀態](#畫面專屬狀態)與[前輪退修](#pr737-recheck)。
前候選本機型錄 Python 422 過、0 敗、0 略過，排除兩份 PG 專用檔、另 3 例 PG 未選，退出 0。新候選用相同命令複驗，結果綁在 PR 本文。

| 歷次退修及步驟 | 正式路徑與本輪核對 |
| --- | --- |
| A-1 至 A-5、E01／E02，#565、#569、#611、#620 | SF G01–G05、G14，QA4／5 與 UI 驗證法人、來源、展示權、缺證隔離與退修新版。`staff_facts.customer_visible`、`list_public`、`blocked_for_sale` 共用 `customer_record`。`ReviewDecision` 顯示分析師責任，`test_uc02_a_listing_names_its_source_and_disclosure_versions` 確認上架只產生 portfolio 事件，另驗未授權簽署、未簽稿與正式覆核後發布 |
| B-1 至 B-4、E01／E02，#620、#634、#641 | SF G06–G09、QA5 `composed_material_change`、`composed_reassessment_boundary` 與 UI 驗證重大變更依生效批次只重評關聯服務、未決方案阻擋、純文案零重評。前版可見至新版取得回執 |
| C-1 至 C-5、E01／E02，#634、#641、#654 | SF G10–G13、G15、`test_ux5_catalog_sales.py` 14 例與 UI 驗停售、選配、送簽、續期、風險重查及已終止服務排除。`hasCurrentPause` 以現行決定區分歷史暫停，排程到期未確認時仍不可售 |
| S02.1、S02.2，#654、#686、#737 | `CatalogWorkbench → filterRows → inView` 只列會員可見且開放新售的版本。UI `S02.1 views`、`scheduled direct resume`、`access`、`unknown result`、Foundation 及六組模組測試涵蓋兩畫面、撤權、查原筆、回復與共用狀態。#684、#735 的 CRM 歷史與跨年另跑，與本輪 412 分列 |

```bash
export PYTHONPATH="$PWD:$PWD/apps/api/src" LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -v -p no:cacheprovider --tb=short -rs qa/test_ux_v5_catalog.py qa/test_ux_v4_catalog.py tests/modules/catalog/ \
  --ignore=tests/modules/catalog/test_ux5_postgres_host.py \
  --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
python3 -m pytest -v -p no:cacheprovider --tb=short -rs \
  tests/modules/report_signature/test_m07_uat.py::test_uat_m07_001_missing_review_blocks_freeze_and_sign \
  tests/modules/report_signature/test_m07_uat.py::test_uat_m07_003_unqualified_signer_is_denied_without_provider_request
python3 -m pytest -v -p no:cacheprovider --tb=short -rs \
  tests/modules/publication/test_uat.py::test_uat_m08_002_unsigned_draft_never_appears_in_publications \
  tests/modules/publication/test_uat.py::test_non_analyst_cannot_create_series
python3 -m pytest -v -p no:cacheprovider --tb=short -rs tests/e2e/ux5_uat/test_catalog.py
python3 -m pytest -v -p no:cacheprovider --tb=short -rs qa/test_ux_v4_crm.py qa/test_ux_v4_compliance.py \
  qa/test_ux_v4_research.py::test_research_scope_rebuilds_a_formal_signed_and_auto_published_bundle
node --check apps/admin/tests/catalog-layout.test.mjs
node --test --test-name-pattern='catalog' apps/admin/tests/foundation.test.mjs
node --test --test-concurrency=2 apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
node --test --test-concurrency=2 apps/admin/tests/matching-{context,desktop}.test.mjs tests/modules/matching/ux5-*.test.mjs
```

### 同步後的執行紀錄

在 `87d915189095b136e93e58857458c2a4528a5b2e` 執行。首輪把 M07、M08 放進同一個 pytest 行程，
兩者都從各自的 `conftest` 匯入常數，M07 收集時誤讀 M08 的同名檔，缺 `CANDIDATE_ID`，退出 1。
上方已依模組分開，未修改測試或產品。分組結果如下，全部退出 0。

| 組別 | 執行結果 |
| --- | --- |
| 型錄 | 型錄模組收集 419 例。排除專用 PG 檔與其餘 3 個 PG 案例後 378 過，另 QA5 35 過、QA4 9 過，合計 422 過、0 略過 |
| 產品治理與研究授權 | M07 缺審查、無資格簽署 2 過。M08 未簽稿、非分析師 2 過。CRM、法遵、研究覆核至自動發布分別 8、13、1 過。離線 S02.1 收據 75 過 |
| 管理端 | 建置與語法通過。合成 412 鍵 21 過，普通鍵匹配組 210 過（含該 21 例），型錄 140 過、Foundation 3 過、分析交接 19 過，均 0 略過 |
| [#737 本文](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/737) 的三個篩選探針 | 3 過。開放 A2、D1，暫停和僅既有服務都只有 B1。排程前、到期未收回執、已確認的畫面／會員筆數為 0/0、0/0、1/1。同快照的兩版說明按待同步、未知、已確認依序列 copy-1、copy-1、copy-2，每次與會員清單及可售查詢一致，均零重評 |

以上是交審前的版本。最終交審 SHA、快檢與同版測試結果請見 PR 本文。

### 畫面原件與驗收範圍

[前候選的原件 18209790580](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52671640849/artifacts/18209790580)
壓縮檔 SHA-256 為 `d031754a316cbc03692995cc279e4d8f0d562e8a0497d5d3033f5a1603c08268`，與上傳日誌相符。
`catalog/` 內有 S02.1 查閱、切換、刷新、重新載入及拒權等六張 1440×900 PNG，也保留 1280、1600 寬度。
舊候選下列離線複驗退出 0，僅 S02.1 通過，354 未執行，`PARTIAL`、`acceptance: NOT_RUN`。

```bash
old=200b19be990ab12b757a2117d27dfc15c56fae81
export RUNNER_TEMP="$(mktemp -d)"
gh api repos/ajoe734/longhao-advisory-ops-platform/actions/artifacts/18209790580/zip > "$RUNNER_TEMP/hosted.zip"
sha256sum "$RUNNER_TEMP/hosted.zip"
unzip -q "$RUNNER_TEMP/hosted.zip" "catalog/*" -d "$RUNNER_TEMP"
python3 tests/e2e/ux5_uat/receipt.py "$RUNNER_TEMP/catalog" --product-sha "$old" --tool-sha "$old" \
  --case S02.1 --channel chrome --run-id ci-52671640849-1-catalog \
  --receipt-sha256 d204990cd335240964fda00b47272d7b8eaea52e5b1a7caed20fea72986a9d7a
```

同一 job 的 TAP 29 `catalog-layout.test.mjs` 以 Chrome、zh-TW、1440×900 驗過 20 個畫面檢查點，含 `S02.2-denied`、`S02.1-open-unknown`、`S02.1-open-confirmed` 與 `S02.2-resumed`。
其 `capture` 只在設定 `CATALOG_SCREENSHOTS` 時寫圖，本次 ZIP 沒有那組 S02.2 圖片。驗收主機須在實測版本建置後執行
`CATALOG_SCREENSHOTS="$OUT" node --test --test-reporter=tap apps/admin/tests/catalog-layout.test.mjs`，保留該 SHA 子目錄原圖與 TAP。

| 版本／正式責任 | 狀態與依據 |
| --- | --- |
| #737 新候選 | [PR 本文](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/737) 綁完整 SHA、同版重跑與快檢。Antigravity2 重審後由 GitHub bus 跑同版完整 CI。前述舊版畫面不得移作本版通過證據 |
| `operational_acceptance_sha` | 尚無新合併 SHA。待同候選獨審、完整 CI、合併後以實際合併版重跑三條流程、六例外、跨模組停售及恢復，再登錄合併 SHA |
| `ux_v5_acceptance_report` | 待合併版報告逐項連結原圖、TAP、拒權、未知查原筆與恢復 0 → 1，附獨立核驗。Windows workflow 與 `run_catalog.py` 仍固定 #654（`313f3a1f`），需由工具維護者對應新合併版。PG16 留給 hosted，外部同步、正式授權與資料新鮮度政策未驗 |

<a id="post737"></a>

## §0.7 PR #737 合併後退修（2026-12-30）

Antigravity2 依接受審查請求 `281be4d436404513ac8b1bf9c59d6f0a` 退回 [#737](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/737)。
原候選 `e1d83282887890442ad5bc97aaf5a68ebb2d73d1`，合併及本次基準 `4b74bc8795006fa30c5393fb1d1f9123e09cd70b`。
指定分支從已關閉的 #686 保留原歷史。同步提交 `5472a12478aa72ed64359f66e99f0f28e08f8d23` 與基準的 Git tree 同為
`205d0da4216459419a66ea5ed3c44c0e218dfb25`。下列修正版為 `77ad0c73edb9376fddf3eea08def4c7c566bbd65`，最終交審 SHA 與快檢另見本輪 PR。

### 觸發條件、決定與查證

| 退修項／驗收項 | 正式入口及修正邊界 | 原版觀察 → 本輪驗證 | 待驗 |
| --- | --- | --- | --- |
| B-E02、C-1～5，A1 可見而 A2 待審 | `listing.can_restrict` 以同租戶、同模型的 `latest_approval` 紀錄 ID 選版。`service.review` 在角色、狀態及版本檢查後、`atomic` 內再次判斷。`_staff_response → _allowed_actions` 套用同一規則 | 待產品、研究、法遵及同快照說明稿均可錯停 200 → 4 種草稿都回 409 `catalog_not_controlling_revision`，狀態、版本、冪等收據、稽核與 outbox 不變。草稿仍可退修或查影響。首次核定前僅暫停審查，保留恢復到原步驟 | PG16 寫入及鎖競爭留給 hosted |
| C-2～5，A2 已核定未獲回執或已接收，對 A1 緊急停售 | `preview_service_impact` 區分待審、目前生效與已核定排程版。舊核定版退回也會宣稱停售，故與 pause 同樣檢查。沿用 `paused_holder`、`customer_record`、`service_restriction` | 舊版預覽 412 後無摘要仍回 200 → 有無摘要均無法錯停。新核定版可緊急停售，恢復條件 200，過期回執 412，兩版都不可售。A1 生效、A2 排程、A3 待審時，只能從 A2 停售，生效日仍停售 | 真實外部回執未驗 |
| C-3 會員已選配後建單 | `test_ux5_catalog_sales.py::test_wrong_revision_pause_cannot_claim_to_stop_checkout` 走組裝服務。M05 `blocked_for_sale` → M03 `subscription_input` → M02 `_terms` | 舊版已查證影響並送 stop，但會員申辦仍回 201 → 錯版被拒，改由 A1 送 stop 只發一筆對應 A1 的暫停事件。申辦立即回 409 `match_handoff_unavailable`，其他模型仍可選，產品越權核准仍回 403 | 合併後重驗 |
| S02.1／S02.2 錯版入口 | `CatalogWorkbench` 的清單、詳情與 `CatalogReviewConfirmation` 依伺服器操作清單，`modelStatus.pauseGuidance` 只指向同租戶同模型的可操作核定版。`ReviewDecisionFields` 分開說明首次上架前與核定後效果 | 草稿、待回執舊版及已同步舊版都能開限制 → 三個入口均無法錯停。清單載入後才換版時，`CatalogSession.refused` 顯示未生效並重讀正確版次，沒有自動重送或發出事件 | Windows 畫面待驗 |
| S02.2 權限不足及合成主機 | `CatalogReviewConfirmation` 的拒權模式只保留差異及轉交提示。明確授權的退回、首次核定前暫停、來源變更及重新核對保留原入口。`catalog-host.mjs` 依 `app.readiness` 及 `App.tsx` 的欄位建構單模組回應 | 送審後與「查看上架審查」原可點退回及限制 → 摘要無表單、輸入欄及送出鍵，只能取消，只有一筆送審。主機由 undefined/14 改為 1/14 已載入・本機降級模式 | Windows 畫面待驗 |
| S02.2 同步未知 | `ListingOverview.SyncField` 供詳情、審查摘要共用。`CatalogSession.checkSync → FetchCatalogApi.checkSync → check_external_sync` 綁原紀錄及版本 | 原摘要沒有查詢入口 → 從詳情查無回執後，摘要可再查原筆。三次查詢同一路徑及 If-Match v4，會員可見 0 → 1，原核定事件仍一筆，未另送 reviews。拒收與未知分開顯示 | 真實 LegendFlow 未驗 |
| `operational_acceptance_sha` | 同候選獨審、完整 CI、合併後，依新 merge SHA 複驗 [三流程及六例外](#子流程步驟)、選配、申辦、恢復與異模型隔離 | 尚未產生新合併版 | 不以本機或前輪合併版代填 |
| `ux_v5_acceptance_report` | `catalog-layout.test.mjs` 增加 1440×900 zh-TW 拒權兩入口、錯版限制、`S02.2-sync-unknown` 和 `S02.2-sync-confirmed`，保留 S02.1 篩選及逐件恢復 | 本 VM 不啟動瀏覽器及服務。待 Windows 新合併版原圖、TAP、獨立核驗 | Windows workflow 與 `run_catalog.py` 仍固定 #654。`tools/ux5-catalog-windows/catalog.mjs` 第 92、222–227 行仍要求拒權摘要可進退回與暫停，需工具維護者同步更新舊斷言及收據 |

`PortfolioCatalogReviewRequest` 仍使用現有 enum、pause_scope 與選填摘要，錯版沿用 409 Problem。沒有變更 OpenAPI、RBAC、事件、資料表或 migration。
`catalog.portfolio_listing_review` 既有 action、details 與 `postgres_repository.atomic` 的租戶鎖適用。歷史審查不回寫。
測試使用合成身分、記憶體儲存、服務關聯及外部回執替身。實際權利、資料新鮮度門檻及供應商測試仍待核定。每次對客建議仍須有資格的分析師確認。

### 可重現命令與執行版本

Python 3.12.3、Node 22.23.5。舊版紅燈可在暫存副本重跑，無須移動工作分支。
`92aaf2d6d688c5e35ef8bd2dc796e0b0fddf4820` 只有新增 Python 測試，與基準的產品程式相同。
在該版執行下方第一個 pytest，6 個錯版 200 加上 1 個會員建單 201，7 敗、退出 1。
另以原 #737 候選套入本輪測試，含排程和畫面換版的兩組各 7 敗、退出 1。

```bash
export PYTHONPATH="$PWD:$PWD/apps/api/src" LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/catalog/test_ux5_catalog_{subflow_behavior,sales}.py -k wrong_revision_pause

OUT="$(mktemp -d)"
red="$OUT/old"
mkdir -p "$red"
git archive e1d83282887890442ad5bc97aaf5a68ebb2d73d1 apps/admin apps/api tests/modules/catalog qa api events config mocks project/module-manifest.json | tar -x -C "$red"
git archive 77ad0c73edb9376fddf3eea08def4c7c566bbd65 apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/test_ux5_catalog_subflow_behavior.py | tar -x -C "$red"
ln -s "$PWD/apps/admin/node_modules" "$red/apps/admin/node_modules"
PYTHONPATH="$red:$red/apps/api/src" python3 -m pytest -q -p no:cacheprovider --tb=short "$red/tests/modules/catalog/test_ux5_catalog_subflow_behavior.py" -k 'wrong_revision_pause or scheduled_pause_target'
PYTHONPATH="$red:$red/apps/api/src" node --test --test-reporter=tap --test-name-pattern='S02.2 (host|denied|sync unknown|wrong revision|stale emergency)' "$red/apps/admin/tests/catalog-subflows.test.mjs"
```

### 修正版回歸

下列命令沿用上方環境，從本輪版本的根目錄執行。分組執行避免不同模組的 conftest 互相覆蓋。驗收文件以外的最終差異可用
`git diff --stat 4b74bc8795006fa30c5393fb1d1f9123e09cd70b 77ad0c73edb9376fddf3eea08def4c7c566bbd65` 核對。

```bash
catalog_tests() { python3 -m pytest -q -p no:cacheprovider --tb=short -rs "$@"; }
catalog_tests qa/test_ux_v4_catalog.py
catalog_tests qa/test_ux_v5_catalog.py -k 'composed_material_change or composed_reassessment_boundary'
catalog_tests qa/test_ux_v5_catalog.py -k 'not (composed_material_change or composed_reassessment_boundary)'
catalog_tests tests/modules/catalog/test_ux5_catalog_sales.py
catalog_tests tests/modules/catalog/ --ignore=tests/modules/catalog/test_ux5_catalog_sales.py \
  --ignore=tests/modules/catalog/test_ux5_postgres_host.py --ignore=tests/modules/catalog/test_ux5_postgres_recovery.py -k 'not postgres'
node --check apps/admin/tests/catalog-layout.test.mjs
node --check apps/admin/tests/catalog-host.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --tsBuildInfoFile "$OUT/app.tsbuildinfo" &&
  node_modules/.bin/tsc -p tsconfig.node.json --tsBuildInfoFile "$OUT/node.tsbuildinfo" &&
  node_modules/.bin/vite build --outDir "$OUT/dist")
# Foundation 在新工作樹的 apps/admin/dist 讀取此次建置
cp -r "$OUT/dist" apps/admin/dist
node --test --test-reporter=tap --test-name-pattern='catalog' apps/admin/tests/foundation.test.mjs
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_sql.py
python3 scripts/validate_docs.py
catalog_tests tests/e2e/ux5_uat/test_catalog.py
catalog_tests tests/modules/report_signature/test_m07_uat.py::test_uat_m07_001_missing_review_blocks_freeze_and_sign \
  tests/modules/report_signature/test_m07_uat.py::test_uat_m07_003_unqualified_signer_is_denied_without_provider_request
catalog_tests tests/modules/publication/test_uat.py::test_uat_m08_002_unsigned_draft_never_appears_in_publications \
  tests/modules/publication/test_uat.py::test_non_analyst_cannot_create_series
catalog_tests qa/test_ux_v4_crm.py qa/test_ux_v4_compliance.py \
  qa/test_ux_v4_research.py::test_research_scope_rebuilds_a_formal_signed_and_auto_published_bundle
```

| 組別 | 執行及退出碼 |
| --- | --- |
| 型錄 QA4、QA5、銷售、其餘模組 | 9、13、22、15、371 過，合計 430 過、0 略過，各退出 0。兩份 PG 專用檔排除，其餘 3 個 PG 案例未選。含 SF 三流程六例外、同快照新版、B-E01 零重評、B-E02 未決限制、C-E01 重查及 C-E02 排除 |
| 型錄 App、元件及 Foundation | 語法、TypeScript 及 Vite 建置退出 0，建置有檔案大小警告。App／元件 147 過、Foundation 3 過，各 0 略過、退出 0。含 S02.1 可新訂閱、暫停與僅既有服務回歸。JSDOM 只驗互動，未量測像素 |
| 相容性及周邊 | 契約 358 operations、702 schemas、82 events，產生器一致、14 份 SQL 語法及文件檢查均退出 0。離線收據 75 過、M07 與 M08 各 2 過、CRM／法遵與研究 22 過，各退出 0 |

中間結果分列。排程測試初稿缺合成有效服務，無重評事件可讀，退出 1。補服務後通過，該次錯誤不算產品重現。
首輪 Python 428 過、2 敗，App 146 過、1 敗，各退出 1。兩個恢復測試向新程式寫入錯版暫停，現在先驗證拒絕且不寫入，再由隔離的正式審查流程產生同形歷史列，載入合成讀取模型，保留舊資料不得恢復的斷言。
`ux5-review-inflight.test.mjs` 將驗證「立即生效」的取消測試改用已核定版，未核定稿另驗暫停審查文案。
Foundation 首次因暫存建置尚未放到 `apps/admin/dist` 造成 3 個 ENOENT、退出 1，放回同一建置後重跑通過。

<a id="post748"></a>

## §0.7 接續 #748 的獨審與行為複驗（2026-12-30）

依 [#748 關閉說明](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/748#issuecomment-8225768838) 保留原分支。
#748 從 `4b74bc8795006fa30c5393fb1d1f9123e09cd70b` 到 `629c2123a4a32d0f3e8dead2946a7f94bf2c9330` 的 17 檔差異由 Codex 實作。
原分支相對 dev 共 138 筆提交，含 Antigravity2 在先前工作撰寫的 7 筆。這次從 `8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32` 另開 `codex/ux5-catalog-review`。
移植提交 `51ad7671ca8ddd647afa5a15cad13838c3b0d411` 的 17 檔逐一與來源比對相同，保留 dev 後續三個 PR 的所有變更。
Supervisor release `63f3b9f6` 的 `_source_independent` 唯讀預檢對指定審查者由 False 變為 True。正式獨審另由 Antigravity2 對交接 SHA 執行。

沿用 [#737 退修逐項定位、修正與完整命令](#post737) 及[子流程步驟](#子流程步驟)。將同三份測試套到本輪 dev 基準，在行程內用合成身分、記憶體儲存及替身供應者重現，然後在移植提交執行相同測試。Python 3.12.3、Node 22.23.5。

| 觸發情境 | 正式路徑 | dev 加測試 → 移植版 |
| --- | --- | --- |
| B-E02、C-2～5，已有核定版卻從待產品、研究、法遵、說明稿或待回執／已同步的前版停售 | `PortfolioCatalogService.review`、`listing.can_restrict`、`_staff_response` | 6 例錯版回 200 → 全回 409 且未寫入。最新核定版停售後可查恢復條件 |
| A-4、C-1～3，A1 生效、A2 排程、A3 待審。會員另有已選模型的申辦交接 | `preview_service_impact`、`blocked_for_sale`、M03 選配與 M02 建單 | 多一個可停售的草稿 → 只允許 A2。原錯版停售後申辦回 201 → 拒絕錯版，正確停售後申辦回 409，無關模型保留 |
| S02.1／S02.2，錯版操作與開窗後換版 | `CatalogWorkbench`、`CatalogSession.refused` | 三個錯版入口情境及一個緊急限制競態共 4 敗 → 4 過，重讀最新核定版且未自動重送 |
| S02.2，產品送審、重開、查原同步回執及主機狀態 | `CatalogReviewConfirmation`、`SyncField`、`catalog-host.mjs` | 拒權仍可編輯、無查詢入口、undefined/14 共 3 敗 → 3 過。唯讀摘要僅能取消，查原筆後可見 0 → 1，核定事件仍一筆，合成主機顯示 1/14 |
| `operational_acceptance_sha` | 合併後從新的 merge SHA 重跑 UC-02-A／B／C、六例外、選配、申辦與恢復 | 待同版獨審、完整 CI 和合併。既有 API、RBAC、事件與 migration 均未變更 |
| `ux_v5_acceptance_report` | 合併後依同版 Windows 1440×900 繁中原圖、TAP 與收據驗證 | 待驗。Windows 收證工具仍鎖 #654 且要求拒權表單可編輯，需維護者更新。VM 未執行瀏覽器或 PG16，實際外部供應者未驗 |

重現命令從乾淨的交審分支根目錄執行，管理端需已安裝相依套件。兩組在基準分別 8 敗和 7 敗，均退出 1。移植版分別 8 過和 7 過，均退出 0。
另跑 QA4 9 過、Foundation 3 過、型別、建置、JS 語法及契約檢查退出 0。Vite 提醒主檔超過 500 kB。
首次執行時暫存工作樹消失，Python 與 App 均退出 1。從已推送提交還原後，複製的相依目錄多一層連結，載入兩份 React，App 7 敗、Foundation 3 敗。移除測試副本的巢狀連結，重建並核對只載入一份 React 後重跑。兩次環境問題均排除於產品重現計數。
最終提交只補本文件。新 PR 本文列交審完整 SHA、回歸結果與同版快檢連結，舊版 CI 不沿用。

```bash
base=8bba80d04d38ecf2d5f1fdff6cbcebfa88542d32
src=629c2123a4a32d0f3e8dead2946a7f94bf2c9330
patch=51ad7671ca8ddd647afa5a15cad13838c3b0d411
git diff --exit-code "$src" "$patch" -- $(git diff --name-only "$base" "$patch")
git diff --exit-code "$patch" HEAD -- . ':!tests/modules/catalog/ux5-catalog-acceptance.md'
red="$(mktemp -d)"
git archive "$base" apps/admin apps/api tests/modules tests/e2e qa api events config mocks project/module-manifest.json workers | tar -x -C "$red"
git archive "$patch" apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/test_ux5_catalog_{subflow_behavior,sales}.py | tar -x -C "$red"
ln -s "$PWD/apps/admin/node_modules" "$red/apps/admin/node_modules"
export LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
for root in "$red" "$PWD"; do
  (
    cd "$root" || exit 2
    export PYTHONPATH=.:apps/api/src
    python3 -m pytest -q -p no:cacheprovider --tb=short tests/modules/catalog/test_ux5_catalog_{subflow_behavior,sales}.py -k 'wrong_revision_pause or scheduled_pause_target'
    node --test --test-reporter=tap --test-name-pattern='S02.2 (host|denied|sync unknown|wrong revision|stale emergency)' apps/admin/tests/catalog-subflows.test.mjs
  )
done
```

<a id="post750"></a>

## §0.7 原目錄同步晚到時保留目前操作（2026-12-31）

Antigravity2 依請求 `212dbf7721dc4f0ba912765ec2694765` 退回 [#750](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/750)。
前輪候選 `111f98511731a744ce840a4cb1739517f83c9d0d` 與合併版 `973cfcdad14c338f04eb73b5bb8210e2312fa5e4` 的管理端、目錄服務與模組測試相同。
本輪依 `440793a2:docs/ux-v5/text/States.txt` 第 65 行、UC-02-A-5、C-2～3、S02.1 和 S02.2 補差異，沿用[逐步差異表](#子流程步驟)、[八項畫面狀態](#畫面專屬狀態)及 [#737 退修紀錄](#post737)。

基準 `dev` 為 `5a0b7bcb048a9f1f015ceb3748c8b2c59d013e5e`。指定分支 `codex/ux5-catalog` 的實作提交為 `cb4cf0b387f01164e9043a3025ec6b5c589d0b1c`，保留全部歷史。
該分支仍含指定審查者舊作 7 筆，`4852e010` 的獨審預檢為 False。依 [#748 關閉決議](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/748#issuecomment-8225768838) 從 dev 帶入本輪三檔到 `codex/ux5-catalog-sync`。
實測版 `d730782955229e065c11e5d3744f1961026f5cd5` 與實作分支全樹相同，release `63f3b9f6` 的 `_source_independent` 唯讀預檢為 True。後續提交只更新本文件。交審完整 SHA、快檢及延伸回歸見本輪 PR。

### 競態與驗證邊界

`apps/admin/tests/catalog-subflows.test.mjs` 透過 `catalog-host.mjs` 掛載正式 App、JSDOM、FastAPI handler 和記憶體 repository。身分、來源、服務關聯及外部回執使用合成資料。
`deferSync` 暫停已由 handler 產生的回應。模擬 HTTP 拒絕或斷線時，僅替換不寫入的 unknown 回應。另讓其他人先取得回執，實際觸發 412，再延遲原件 GET。
原退修的 12 案探針在舊候選 4 過、8 敗、0 略過（退出 1），實測版 12 過、0 敗、0 略過（退出 0）。下列 26 案使用同一份新增測試，舊候選 5 過、21 敗、0 略過（退出 1），修正後 26 過、0 敗、0 略過。

| 觸發情境或驗收項 | 正式路徑與修正位置 | 舊候選 → 實測版 | 證據與未驗項 |
| --- | --- | --- | --- |
| A 查同步，B 正填退修理由 | `CatalogWorkbench.syncProps` 將詳情或審查摘要的選取、序號與版本綁定到 `isCurrent`。編輯時背景詳情不發查詢 | 兩入口的 accepted、rejected 造成 A 重載、B 重開空白，403 移除表單 → 文字仍在 B，無額外請求、拒權頁或送出。unknown 持續通過 | `preserves model B 退回修正` 8 例 |
| A 查同步，B 已按確認限制範圍，第二次查證尚未返回 | `CatalogSession.checkSync` 在成功及 catch 先核對當前請求與畫面，保留 `CatalogReviewConfirmation.confirm` 和 `useServiceImpact.read` 的查證機制 | 原探針兩次 200 且摘要相同，仍有四例 POST 和事件均為 0，B 仍可售 → 兩入口四種結果都只送一次 pause，附原摘要及 stop／keep_active，僅 B 有一筆 `portfolio.catalog_paused`。會員清單移除 B，A 依其回執決定可見性 | `preserves model B 評估暫停影響` 8 例 |
| 關閉面板、換筆、同筆重開後查詢重疊 | `activePanel` 只接受當前面板，`syncSequence` 限最新請求結束查詢中狀態 | 舊 401 清除清單，舊斷線讓新按鈕提早解鎖 → 兩入口關閉後 401／404／409／412、斷線、unknown、rejected 均不干擾重開，新查詢仍鎖定至自己的拒收結果 | `cannot reopen`、`cannot clear` 各 2 例 |
| 同筆轉審查、退修、說明新版或恢復 | `CatalogWorkbench` 依選取與表單切換使舊查詢失效。保留 `CatalogResumePanel` 的版本條件 | 舊 unknown 寫入另一檢視，403 卸載恢復表單 → 摘要無舊結果，退修、說明與恢復草稿保留，版本失效仍阻擋恢復 | `leaves the same model`、`preserves the resume draft` 各 1 例 |
| 原身分的 412 遲到，或 412 後原件重讀期間切至 B | `PortfolioCatalogScreen` 沿用身分 key。共用 `CatalogSession.refused` 在 `api.get` 成功及失敗後再驗 `isCurrent` | 換人後仍多發 GET，或 B 理由因衝突頁／失敗頁消失 → 不再代舊身分發 GET，v4 → v5 的重讀與斷線均保留 B | `after an identity switch` 1 例、`late sync 412` 2 例 |
| 持續停在同一筆 | `FetchCatalogApi.checkSync` 依紀錄 ID、If-Match、冪等鍵 POST 空物件。伺服器 `check_external_sync` 依身分、租戶與原決定核對回執 | 兩版均呈現斷線未知、409、412 比較與 403 拒權。有效回執仍可重整原檢視，未自動重送 reviews | `current sync still` 1 例及原 `S02.2 sync unknown`、`UC-02-A-N01` |
| `operational_acceptance_sha` | 新候選獨審、完整 CI、合併後，從新 merge SHA 重跑上列競態、三流程六例外、錯版停售、選配及恢復 | 尚待新合併版。前輪證據僅適用 #750 | PG16 留給 hosted 環境。未連接真實供應者 |
| `ux_v5_acceptance_report` | 新合併版 Windows Chrome、Edge 1440×900 zh-TW，含拒權唯讀、同步未知、恢復和跨模型操作 | 尚待原圖、TAP、收據及獨立核驗 | VM 未啟動伺服器或瀏覽器。`.github/workflows/ux5-catalog-windows.yml` 與 `tools/ux5-catalog-windows/run_catalog.py` 仍固定 `313f3a1f`，需工具維護者更新版本及拒權斷言 |

初版恢復案例以 rejected 回執準備可編輯表單，附加 9 例中 8 過、1 敗（退出 1）。定位為回執已將伺服器版本推至 v7，v6 的恢復條件讀取正確回 412。
改用不寫入的回應測草稿保留，另保留版本變動時禁止恢復的斷言，該例重跑通過（退出 0）。
本輪僅改 `apps/admin/src/features/catalog/CatalogWorkbench.tsx`、`apps/admin/src/screens/catalog.tsx`、上述 App 測試及本文件。API、事件、RBAC、migration 與資料庫交易均無變更。
核定上架仍只處理服務範圍。每次對客建議仍須分析師確認。真實授權、展示權與時效政策仍待核定。

### 重跑方法

Node 22.23.5、Python 3.12.3，從交審分支根目錄執行，管理端已安裝相依。舊候選以暫存副本載入相同測試，未移動活躍工作樹。

```bash
old=111f98511731a744ce840a4cb1739517f83c9d0d
patch=d730782955229e065c11e5d3744f1961026f5cd5
git diff --exit-code "$old" 973cfcdad14c338f04eb73b5bb8210e2312fa5e4 -- apps/admin apps/api/src/modules/catalog tests/modules/catalog
git diff --exit-code cb4cf0b387f01164e9043a3025ec6b5c589d0b1c "$patch"
git diff --exit-code "$patch" HEAD -- . ':!tests/modules/catalog/ux5-catalog-acceptance.md'
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
OUT="$(mktemp -d)"
mkdir "$OUT/red"
git archive "$old" apps/admin apps/api tests/modules tests/e2e qa api events config mocks project/module-manifest.json workers | tar -x -C "$OUT/red"
git archive "$patch" apps/admin/tests/catalog-subflows.test.mjs | tar -x -C "$OUT/red"
ln -s "$PWD/apps/admin/node_modules" "$OUT/red/apps/admin/node_modules"
(cd "$OUT/red" && node --test --test-reporter=tap --test-name-pattern='late sync|current sync still' apps/admin/tests/catalog-subflows.test.mjs)
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/catalog-subflows.test.mjs tests/modules/catalog/ux5-*.test.mjs
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/modules/catalog/test_ux5_catalog_{subflow_behavior,sales}.py -k 'wrong_revision_pause or scheduled_pause_target'
node --check apps/admin/tests/catalog-subflows.test.mjs
node --check apps/admin/tests/catalog-host.mjs
node --check apps/admin/tests/catalog-layout.test.mjs
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --tsBuildInfoFile "$OUT/app.tsbuildinfo" &&
  node_modules/.bin/tsc -p tsconfig.node.json --tsBuildInfoFile "$OUT/node.tsbuildinfo" && node_modules/.bin/vite build)
node --test --test-reporter=tap --test-name-pattern='catalog' apps/admin/tests/foundation.test.mjs
```

實測版管理端及元件合計 173 過（含上表 26 例）、Foundation 3 過，均 0 敗、0 略過。#737 相關 pytest 8 過、75 未選。
`python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v4_catalog.py` 9 過。上述修正版測試、JS 語法、TypeScript 與 Vite 建置均退出 0。
Vite 提示主檔壓縮前高於 500 kB，Starlette 提醒 TestClient 的 httpx 相依將改版。
`python3 scripts/validate_contracts.py`（359 操作、703 schemas、83 事件）、`python3 scripts/check_contract_generator_parity.py` 與
`python3 scripts/validate_sql.py`（14 檔、2,819 陳述式）均退出 0。SQL 僅查語法。
延伸執行的 QA5、完整子流程與離線收據測試命令及結果另列在本次 PR，以各次執行的 SHA 為準。

<a id="post755"></a>

## §0.7 主動切換模型、換版與草稿保留

Antigravity2 依原卡請求 `42b99448795c4191ad2296daef60ef61` 退回 [#755](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/755)。
候選 `04e450e62ac471f45fcb7a7b46d8ebdfcab0396d`、合併 `7745b1cb1ab99439ae3151dfef11db4e229a33b2` 與原工作樹 `90bbcae258fc4030e836038631060f8b2ebf0e01` 的相關程式相同。
原工作樹歷史含審查者舊作，依 [#748 決議](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/748#issuecomment-8225768838) 及 #755 的交接紀錄，在指定目錄接續 `codex/ux5-catalog-sync`。
保留原 refs 與鎖定工作樹，正常合併 `origin/dev` 後 `0cce0f0994bf3cbe85319dfabf31f7eb0ace0c64` 全樹等同基準 `36247de5227c8b38d2a49b6c927aecd6e371b912`。

以下實測版為 `6306dbb0b843dbd08752dc471aba1f752f210164`。最終交審 SHA 與 PR 快檢另見 PR 本文及原卡 handoff。
核對依據為 `440793a2:docs/ux-v5/text/States.txt` 第 65 行及 UC-02-A 至 C。原退修命令在原工作樹與實測版分別執行，合成資料搭配正式 App、JSDOM、FastAPI TestClient、catalog handler、記憶體 repository。只替換外部身分、來源、關聯及回執，並於 HTTP 邊界模擬回應遺失、延遲與不符原件。

| 觸發或驗收項 | 原始碼與證據 | 舊版 → 修正後 | 限制 |
| --- | --- | --- | --- |
| B-1～2 建立說明新版後切筆 | `DescriptionRevision`、`useFields`、`catalogDraft.useCatalogDraft`，`revisions.py:classify` 及 `catalog-drafts.test.mjs` 的 `#755 direct/keep/v2` | 直接儲存一直是 risk-A／material_change。選保留再回甲原為 risk-disclosure-v1／description_correction，現在正文、版名、風險揭露與原因都可在 POST 核對，清單讀回 risk-A／material_change。只改任一欄或清空正文均提示 | 同一登入期間保存。瀏覽器關閉只提示，未寫入磁碟 |
| A-3、C-1～2 退修或暫停中切筆 | `CatalogReviewConfirmation`、`ReviewDecision.readDecision`、`useServiceImpact`，`#755 return/pause`、離開表單矩陣、受眾變動 | 原為提示 0、理由空白。現在提示一次，保留理由、限制範圍、依據與責任人或捨棄。重查受眾，由服務回傳的新摘要送出 stop／keep_active。未確認時 POST 0 | 不存受眾、緊急確認、核定時間或核定方案 |
| C-4 研究確認與恢復 | `CatalogResumePanel.RiskReview`、`load`、`ServiceDecisions`，離開研究／恢復、手動重查與 `ux5-resume-ui.test.mjs` 的拒絕後更正 | 原無提示。現在保留理由、核對內容及全部佐證。手動重查另重現仍選 resume_verified，改後清空範圍、逐件決定及確認畫面。重新選擇才可提交 | 恢復前重查 readiness，伺服器仍決定權限及契約範圍 |
| 跨版與身分 | `App` 依 identity 重建 `Drafts`。以租戶、模型、Agent、Pool、動作、紀錄 ID、版本、快照及摘要等辨識。`FetchCatalogApi.get` 不用快取，`CompareDraft` 跨紀錄另查原件 | 原先 v1 正文覆蓋高風險 v2。現在先顯示新版，明確比較後才可按採用。撤權、錯租戶、紀錄或摘要、同角色換人與重讀遲到均無錯帶 | `takeDraft` 僅接收既有拒絕或已比對的提交內容，未送出輸入只走一套表單 |
| 成功、未知、競態 | `CatalogWorkbench`、`unanswered`、原 `UnconfirmedCommand`、`catalog-subflows.test.mjs`、Foundation | 儲存成功清除。未知先查，原鍵及 body 完全相同，兩次 POST 只新增一版。前輪 [#750 競態](#post750) 26 例全過，涵蓋 412、換人與跨筆 | 未對外送出，無正式供應者驗收 |
| 驗收 1～3 | [UX4 差異表與三流程、六例外](#子流程步驟)、[八個畫面狀態](#畫面專屬狀態)、上述切換測試 | 沿用 A-1～5、B-1～4、C-1～5 原測試，補 A-3、B-1～2、C-2、C-4 的草稿與重查 | 原畫面與投影未改 |
| 驗收 4～5 | UI `UC-02-A-N01`、`UC-02-B-N01/E01/E02`、`UC-02-C-N01/E01`、QA4、QA5、SF 及 sales | 核定和同步分開。重大變更只交相關重評，文案不增全員工單。暫停不影響乙，終止服務不恢復，過時建議不補發。目錄核定不替代分析師確認 | API、事件、RBAC、資料庫與 migration 均無變動。展示權及時效正式政策仍待核定 |
| 驗收 6、`ux_v5_acceptance_report` | `apps/admin/tests/catalog-layout.test.mjs` 使用 1440×900、zh-TW，補 `S02.1-draft-compare`、`S02.1-draft-restored`、`S02.1-draft-unknown`、`S02.2-pause-restored` | 本機只驗 JS 語法。真實 Chrome／Edge 圖、TAP、收據、獨立核驗待補 | 本 VM 禁啟動瀏覽器與服務。Windows workflow 及 `tools/ux5-catalog-windows/run_catalog.py` 仍固定 `313f3a1f`，須由工具維護者更新產品版本及拒權斷言 |
| `operational_acceptance_sha` | 新候選獨審、同版完整 CI、合併後重跑三流程、六例外與跨模組服務驗收 | 尚無本輪合併 SHA，兩項驗收均未登錄 | PG16 與完整 CI 待 hosted，不能使用 #755 綠燈代替 |

### 重現與結果

Node 22.23.5、Python 3.12.3、pytest 9.2.0、React 19.3.1、JSDOM 26.1.0、TypeScript 7.0.2、Vite 8.3.8。從根目錄執行，管理端已安裝相依。
以暫存副本對照舊候選，不移動工作樹。以下第一段預期在舊版退出 1，第二段在實測版退出 0。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory:
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
set -eo pipefail
old=04e450e62ac471f45fcb7a7b46d8ebdfcab0396d
patch=6306dbb0b843dbd08752dc471aba1f752f210164
red=$(mktemp -d)
git archive "$old" apps/admin apps/api tests/modules tests/e2e qa api events config mocks project/module-manifest.json workers | tar -x -C "$red"
git archive "$patch" apps/admin/tests/catalog-drafts.test.mjs | tar -x -C "$red"
ln -s "$PWD/apps/admin/node_modules" "$red/apps/admin/node_modules"
(cd "$red" && node --test --test-reporter=tap --test-name-pattern='#755|手動重查|離開研究表單後保留|離開恢復表單後保留|單獨編輯 risk_disclosure_version' apps/admin/tests/catalog-drafts.test.mjs)
```

```bash
git diff --exit-code "$patch" HEAD -- . ':!tests/modules/catalog/ux5-catalog-acceptance.md'
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/catalog-{drafts,subflows}.test.mjs tests/modules/catalog/ux5-*.test.mjs
python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v4_catalog.py qa/test_ux_v5_catalog.py tests/modules/catalog/test_ux5_catalog_{subflow_behavior,sales}.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/e2e/ux5_uat/test_catalog.py
out=$(mktemp -d)
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --tsBuildInfoFile "$out/app.tsbuildinfo" &&
 node_modules/.bin/tsc -p tsconfig.node.json --tsBuildInfoFile "$out/node.tsbuildinfo" && node_modules/.bin/vite build)
node --test --test-reporter=tap --test-name-pattern='catalog' apps/admin/tests/foundation.test.mjs
node --check apps/admin/tests/catalog-drafts.test.mjs
node --check apps/admin/tests/catalog-layout.test.mjs
node --check tests/modules/catalog/ux5-resume-ui.test.mjs
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_sql.py
```

- 原五例在 `90bbcae2` 與同步後版本均 1 過 4 敗，實測版 5 過。上段擴為 9 例，舊候選 1 過 8 敗，實測版全部通過。舊版 8 敗分別為分類、換版、退修、暫停、研究與恢復離開提示、純風險欄與手動重查。均為實際斷言失敗。
- 第一版矩陣 28 過 2 敗。重查原件改用同一次 fixture 呼叫取得紀錄，重送後等待舊清單卸載，兩例重跑成功。手動重查反例在 `36e13fd9` 仍見 resume_verified，修後窄測 11 過。實測版 App／元件 208 過，其中草稿 35、同步競態 26。Foundation 首次在建置結束前執行缺 dist，建置後 3 過。另有 Vite 大分塊提示。
- QA4／QA5、SF 與 sales 在 `f4f95090a038a6f1225f398373f973ab0484321e` 合計 127 過，與實測版相關 Python 程式及測試無差異。實測版離線收據 75 過。兩次 pytest 各有一項 TestClient 棄用警告。上述成功回歸 0 敗、0 略過，退出 0。JS 語法、型別、建置、文件、契約、產生器一致性與 SQL 語法均退出 0。

<a id="pr765-sync"></a>

## #765 同步 dev 與完整檢查失敗定位

候選 `5b42ee134dcf47424f596260ae5657155b8c0747` 經 Antigravity2 核准後，完整檢查 [52995110837](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52995110837) 有兩個 job 失敗。本輪沒有修改產品碼或測試，只以一般合併將 `dev` 的 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915` 併入，得到 `8f33d0b40822335293026312f0e01832623ce6e5`。
合併沒有衝突。本卡相對 `dev` 的 11 檔差異，合併前後 `git patch-id --stable` 都是 `c83d0f4e6cf9da7f8a4d0fcb1234630b87c63072`。

| 失敗 | 原因 | 同步後結果 |
| --- | --- | --- |
| `ux5-uat`（job 164087197248）：analytics 四檔 25 敗 | 測試取用執行當天的月份，台北時間進入 2027 年 1 月後與合成資料不符。[#772](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/772) 已固定日期 | 四檔 84 過、0 敗 |
| `contracts-and-documentation`（job 164087197200）：`tests/e2e/ux4_uat/windows/test_manual_scenarios.py::test_manual_preserves_replay_scenarios` | 該步驟執行時跨過台北月初零時。測試未帶期間查詢，12 月建立的紀錄不在 1 月。`dev` 以固定時鐘可重現同一失敗 | 不跨月執行，`tests/e2e/ux4_uat` 42 過、0 敗。測試本身未改 |
| 新發現：`tests/modules/finance_control/test_m14_uat.py::test_uat_m14_010_evidence_export_manifest_traces_audit_chain` | 匯出到期日寫死為 `2027-01-01T00:00:00Z`，該時點後狀態為 `expired`。檔案與 `dev` 相同，[#773 的 job 164286526748](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/53055123862/job/164286526748) 也在同一案失敗 | 仍失敗。檔案不在本卡範圍，已請 Supervisor 另派。修正併入 `dev` 前，完整檢查不會通過 |

`8f33d0b4` 的本機結果，環境同下節：

| 範圍 | 通過 | 失敗 | 略過 | 說明 |
| --- | ---: | ---: | ---: | --- |
| `ux5-uat` 的整條 Node／DOM 命令，UTC 2027-01-01 00:00 後執行 | 4018 | 0 | 12 | 略過項需 hosted Chrome。本機須設 `NODE_OPTIONS=--max-old-space-size=4096`，預設 2 GB 時 `ux5-cost-conservation.test.mjs` 因記憶體不足中止 |
| QA4、QA5 | 44 | 0 | 0 | |
| `tests/modules/catalog` | 427 | 0 | 0 | 含本機 PG 案例 |
| `tests/e2e/ux5_uat` 離線收據 | 1352 | 0 | 0 | |
| `tests/modules/finance_control` | 142 | 1 | 0 | 即上表新發現的案例 |

文件、契約、產生器一致性、SQL、`longhao_platform.main --check`、工作樹計畫、mocks 與模組執行器測試、管理端建置均退出 0。瀏覽器、多連線 PG 與合併版驗收未在本機執行，兩項 `required_acceptance` 未登錄。

<a id="post765"></a>

## §0.7 恢復條件唯讀時保留原草稿

Antigravity2 退回 [PR #765](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/765) 的候選 `95b41619eb40894c5e6967bb73baf8fc5b8e617e`（原基準 `36247de5227c8b38d2a49b6c927aecd6e371b912`，交接代次 `52ab366b13734055a98997dbba68f638`）。
依 `440793a2:docs/ux-v5/text/States.txt` 第 65 行及 UC-02-C 第 4 步，只有可操作的恢復表單才需要提示保留未送出的輸入。
本輪基準為 `ec5beb8e535639738e1f5df523523993758eb2ae`，實測版為 `5a7e5bae869555d306e6e76193fa1d34d09ecfb6`。最終候選及快檢見 PR 本文及原卡交接。

指定工作樹已普通推送 `codex/ux5-catalog` 的 `544f966c4d7ef189b61a40d9fd15d73ba70fcad5`。該分支仍有 7 筆審查者舊提交，release `dd00bfc3` 的 `_source_independent` 預檢為 False。
依 [#748 決議](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/748#issuecomment-8225768838) 延續 #765 的 `codex/ux5-catalog-sync`，正常合併同一 dev 基準後帶入本輪三筆提交。實測版與指定分支全樹相同，預檢為 True。

### 觸發、實作與驗收

`apps/admin/tests/catalog-drafts.test.mjs` 經 `catalog-host.mjs` 掛載正式 App、JSDOM、FastAPI TestClient、目錄服務與記憶體 repository。
主管在甲模型填入七欄佐證，切到乙並選保留。身分、服務關聯、外部來源與回執為合成資料。新來源情境在寫入時複製的 repository 分支以正式 intake 寫入 v2，再接回原 fixture 核對 v1 草稿。延遲只控制回應到達時間。
`check_resume_readiness` 仍由服務核對租戶、角色、`catalog:service_impact:read`、紀錄版本及來源摘要。前端 `FetchCatalogApi.resumeReadiness` 驗證回應，`CatalogResumePanel.open` 再判斷服務影響、暫停與研究確認、其他來源及未解條件。

| 觸發或驗收項 | 修改位置與檢查 | 舊版 → 修正版 | 邊界 |
| --- | --- | --- | --- |
| C-4 撤權、出現 v2 或關聯不可得 | `CatalogResumePanel` 經 `useFields` 傳入 `editable`，`useCatalogDraft` 分開處理還原與離開。案例 `revoked_scope_403`、`unmet_new_source`、`links_unavailable` | 原本無表單仍攔截卸載、關閉與切列各提示一次，取消後說明空白。現在只查 readiness，無表單、不攔截、兩次均零提示，權限或條件恢復後七欄完整且範圍空白，零 POST | 仍須重新查證原紀錄。草稿只在該登入期間留存 |
| 載入、編輯中重查遭拒、拒收後重開 | `#765 延遲`、`#765 編輯中`、`#765 拒收` 及 `ux5-resume-ui.test.mjs` 的 `a refused command` | 舊版誤攔離開。現在唯讀時不還原、不提示、不消耗保留內容。原頁重查延續本次更正，跨頁回到明確保留的版本。恢復後重選 `existing_services` 與 `service:*` | 拒收測試僅原請求一次。更正後重新送出用新鍵，未知結果仍查原筆、用原鍵 |
| 成功回執晚於切列 | `CatalogWorkbench.sendResume` 按原鍵及確認結果呼叫 `useClearResumeDraft`，只刪該身分與送出版本的草稿 | 舊候選對照通過。第一版修補 `022ed9ba5c28b983c41d7c01e4367cf60cfe3164` 保留過久，再暫停時出現已送出 v6 的比較按鈕，1 敗。修正後乙仍開啟，再暫停甲也無舊草稿，1 過 | 只清除已確認的原件，不能用切列或重查推斷成功 |
| 驗收 1～5 | [三流程及六例外](#子流程步驟)、[八項畫面狀態](#畫面專屬狀態)、[#755 草稿](#post755)、[#750 同步](#post750) | 本輪補 C-4 唯讀、重查及回執，沿用新售、既有服務與重評驗證。核定目錄不取代分析師對每次建議的確認 | 無 API、事件、RBAC、資料庫或 migration 變更，無真實外部驗收 |
| 驗收 6 與 `ux_v5_acceptance_report` | `apps/admin/tests/catalog-layout.test.mjs` 的 1440×900 zh-TW、拒權、未知及恢復 | 本機限 JS 語法與 JSDOM，未登錄報告 | VM 禁用瀏覽器及服務。Windows 工具仍釘 `313f3a1f`，須更新版本及拒權斷言，補合併版 Chrome／Edge 原圖、TAP、收據與獨立核驗 |
| `operational_acceptance_sha` | 合併後以實際 merge SHA 重跑受影響流程與負向案例 | 尚無本輪合併證據，未登錄 | 同版獨審、完整 CI、PG16 與合併待後續程序 |

### 可重跑命令

根目錄，Node 22.23.5、Python 3.12.3、pytest 9.2.0、React 19.3.1、JSDOM 26.1.0、TypeScript 7.0.2、Vite 8.3.8。管理端已安裝相依。下列兩個對照組各自執行，預期退出 1。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
set -eo pipefail
red=$(mktemp -d)
git archive 95b41619eb40894c5e6967bb73baf8fc5b8e617e apps/admin apps/api tests/modules tests/e2e qa api events config mocks project/module-manifest.json workers | tar -x -C "$red"
git archive HEAD apps/admin/tests/catalog-drafts.test.mjs | tar -x -C "$red"
ln -s "$PWD/apps/admin/node_modules" "$red/apps/admin/node_modules"
(cd "$red" && node --test --test-reporter=tap --test-name-pattern='#765' apps/admin/tests/catalog-drafts.test.mjs)
```

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
set -eo pipefail
first=$(mktemp -d)
git archive 8524546f33017b12d2153612cd6e5b782f094434 apps/admin apps/api tests/modules tests/e2e qa api events config mocks project/module-manifest.json workers | tar -x -C "$first"
git archive HEAD apps/admin/tests/catalog-drafts.test.mjs | tar -x -C "$first"
ln -s "$PWD/apps/admin/node_modules" "$first/apps/admin/node_modules"
(cd "$first" && node --test --test-reporter=tap --test-name-pattern='切列後才收到' apps/admin/tests/catalog-drafts.test.mjs)
```

修正版及整體回歸使用下列命令。

```bash
export PYTHONPATH=.:apps/api/src LONGHAO_DECISION_SQLITE_PATH=:memory: PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONDONTWRITEBYTECODE=1
set -eo pipefail
git diff --exit-code 544f966c 5a7e5bae
git diff --exit-code 5a7e5bae HEAD -- . ':!tests/modules/catalog/ux5-catalog-acceptance.md'
git diff --check ec5beb8e...HEAD
node --test --test-reporter=tap --test-name-pattern='#765' apps/admin/tests/catalog-drafts.test.mjs
node --test --test-concurrency=2 --test-reporter=tap apps/admin/tests/catalog-{drafts,subflows}.test.mjs tests/modules/catalog/ux5-*.test.mjs
python3 -m pytest -q -p no:cacheprovider --tb=short -rs qa/test_ux_v4_catalog.py qa/test_ux_v5_catalog.py tests/modules/catalog/test_ux5_catalog_{subflow_behavior,sales}.py
python3 -m pytest -q -p no:cacheprovider --tb=short -rs tests/e2e/ux5_uat/test_catalog.py
out=$(mktemp -d)
(cd apps/admin && node_modules/.bin/tsc -p tsconfig.app.json --tsBuildInfoFile "$out/app.tsbuildinfo" && node_modules/.bin/tsc -p tsconfig.node.json --tsBuildInfoFile "$out/node.tsbuildinfo" && node_modules/.bin/vite build)
node --test --test-reporter=tap --test-name-pattern='catalog' apps/admin/tests/foundation.test.mjs
node --check apps/admin/tests/catalog-drafts.test.mjs
node --check apps/admin/tests/catalog-layout.test.mjs
node --check tests/modules/catalog/ux5-resume-ui.test.mjs
python3 scripts/validate_docs.py
python3 scripts/validate_contracts.py
python3 scripts/check_contract_generator_parity.py
python3 scripts/validate_sql.py
clean=$(mktemp -d)
git archive HEAD | tar -x -C "$clean"
(cd "$clean" && git init -q && python3 scripts/check_public_repository.py)
```

### 本機結果

- 同一組 `#765` 七例，原候選 1 過 6 敗，退出 1。第七例是成功清除的正向對照，第一版修補單跑該例 0 過 1 敗，退出 1。修正後七例全過，退出 0。兩組舊版失敗皆為實際 App 斷言失敗，沒有略過。
- 實測版 App 及元件 214 過，包含 41 個草稿案例（擴充原撤權測試並新增六例）及 26 個同步競態案例。Foundation 3 過，QA4、QA5、SF 及 sales 共 127 過，離線收據 75 過。合計 419 過、0 敗、0 略過，各命令退出 0，七例窄測不重複計入。
- JS 語法、兩份 TypeScript 設定、Vite 建置、文件、契約（359 操作、703 schemas、83 事件）、產生器一致性、SQL 語法、乾淨匯出副本公開庫檢查（2,811 檔）及 `git diff --check` 均退出 0。原工作樹現有的 node_modules 絕對連結未提交。Vite 提示主檔大於 500 kB，兩次 pytest 各有一項 TestClient 相依棄用警告。
