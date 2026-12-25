# UX5-CATALOG 差異表與驗收對照（UC-02、S02.1、S02.2）

規格依據為 `440793a2:docs/ux-v5/text/` 的 `UC_02.txt`、`S02_1.txt`、`S02_2.txt`，以及 [工作包](../../../project/ux-v5-workpackets/UX5-CATALOG.md)。
「原狀態」是已合併的 UX4-CATALOG 加 DEV 至 DEV-15 的實作，缺口重現見 [ux5-catalog-subflow-behavior.md](ux5-catalog-subflow-behavior.md)。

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
| A-5 回寫對外同步 | S02.1 | 缺 | 核定與同步分開，未知時查原筆（G02） | SF `a_n01_g02_...`；UI `UC-02-A-N01` |
| A 例外 1 缺費用口徑／交易證據 | S02.1 | 缺 | 隔離並標未驗證，補證新版可送審，原問題版保留（G04） | SF `a_e01_g04_...` 兩項；UI `UC-02-A-E01` |
| A 例外 2 描述退修、來源未變 | S02.1 | 缺 | 只另存說明新版，不重建 Pool（G05） | SF `a_e02_g05_...`；UI `UC-02-A-E02` |
| B-1 由現行版建立草稿 | S02.1 | 缺 | 說明新版；一般指標快照只留存、不開案（G05、G07） | SF `b_n01_g07_...`；UI `UC-02-B-E01` |
| B-2 判定是否影響適合度與契約 | S02.2 | 缺 | 系統比對分類，研究主管可調升、不可調降（G08） | SF `b_e01_g08_...`；UI `UC-02-B-N01` |
| B-3 核定新版及處理方式 | S02.2 | 需修改 | 有受影響對象時必須有處理方案與最新影響摘要（G09） | SF `b_e02_g09_...`；QA5 `uc02_b_material_change_...` |
| B-4 生效並交重評 | S02.1 | 缺 | 只對受影響的服務與申辦發重評事件（G06） | SF `b_n01_g06_...`；QA5 `uc02_b_material_change_...` |
| B 例外 1 只改名稱或文字 | S02.2 | 已符合 | 補後端分類，仍不產生客戶工作 | QA5 `uc02_b_text_correction_...`；UI `UC-02-B-E01` |
| B 例外 2 處理方案未決 | S02.1／S02.2 | 需修改 | 不能核定；可先限制新推薦，既有服務另行評估 | UI `UC-02-B-E02`；SF `b_e02_...` 兩項 |
| C-1 評估暫停影響 | S02.1 | 需修改 | 列出申辦、有效服務、待交付與已終止項目（G10、G13） | QA5 `service_impact_lists_only_the_selected_model`；UI `UC-02-C-N01` |
| C-2 分別指定新訂閱與既有服務 | S02.2 | 缺 | 兩者分欄；影響未查證時須明示緊急限制（G10） | SF `c_n01_g10_...`；UI `UC-02-C-N01`、`access` |
| C-3 限制生效並保留歷史 | S02.1 | 已符合 | 顯示限制範圍與後續責任人 | UI `UC-02-C-N01` |
| C-4 確認新鮮度、風險與展示權利 | S02.2 | 需修改 | 風險確認有正式入口（G11） | SF `c_n01_g11_...`；UI `UC-02-C-E01`；QA5 `uc02_c_resume_...` |
| C-5 只恢復仍有效的服務 | S02.1 | 需修改 | 核准新版而結束暫停時，也須留恢復範圍與排除名單（G12） | SF `c_e01_g12_...`；QA5 `uc02_c_resume_...` |
| C 例外 1 來源恢復但風險未釐清 | S02.2 | 已符合 | 無 | SF `c_e01_...`；UI `UC-02-C-E01` |
| C 例外 2 契約終止或已退訂 | S02.2 | 需修改 | 影響表標示不可恢復，恢復命令拒絕（G13） | SF `c_e02_...` 兩項；QA5 `uc02_c_resume_...` |

## 畫面專屬狀態

| 畫面 | 狀態 | 原狀態 | 現行行為 | 證據 |
| --- | --- | --- | --- | --- |
| S02.1 | 待審 | 需修改 | 標示待核定版本、負責角色與缺項 | UI `UC-02-A-N01` |
| S02.1 | 資料暫不可得 | 缺 | 顯示「來源資料載入失敗」與最後可靠時點，不以零代替 | UI `performance unavailable` |
| S02.1 | 來源未驗證 | 需修改 | 列出缺少的法人、權利或績效依據，禁止送審 | UI `UC-02-A-E01` |
| S02.1 | 暫停新訂閱 | 缺 | 新訂閱與既有服務分列，歷史仍可查 | UI `UC-02-B-E02`、`UC-02-C-N01` |
| S02.2 | 可核定 | 需修改 | 顯示差異、影響與生效範圍後才可決定 | UI `approvable`、`UC-02-B-N01` |
| S02.2 | 來源改變 | 缺 | 顯示「送審後來源已變更」，不能核定 | UI `source changed` |
| S02.2 | 權限不足 | 缺 | 只顯示審查摘要與待決角色 | UI `UC-02-A-N01`、`access` |
| S02.2 | 同步未知 | 缺 | 說明核定已保存，只查原筆同步 | UI `UC-02-A-N01` |

共用狀態沿用 UX5-FOUNDATION 的 `StatePanel` 與 `useDraft`：載入、空、失敗、必填錯誤、權限、版本衝突、結果未知、退回與恢復完成。結果未知時保留原鍵與原內容，見 UI `unknown result` 三項。

## G01 至 G14 修正前後

修正前結果取自 `59301d41` 的 `--runxfail` 輸出。修正後各案都是一般正向測試，沒有 xfail。

| 編號 | 修正前 | 修正後 | SF 測試 |
| --- | --- | --- | --- |
| G01 | 已有較新來源，舊版仍可核准（200） | 409 `catalog_source_changed`，原理由保留 | `a_n01_g01_...` |
| G02 | 核准即對會員可見，沒有同步狀態 | 有同步埠時，收到對外目錄回執才可見；未知不寫入、不重送 | `a_n01_g02_...` |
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
| `tests/e2e/ux5_uat/test_catalog.py` | `69dfa236` 加畫面修改 | 38 | 37 | 0 | 未解，原因見下節 `receipt.py` |
| 接手後：`tests/modules/catalog` 全部，含 G15 兩項 | `e76ebb86` | 362 | 0 | 0 | 含本機 PG 案例 |
| 接手後：QA5、QA4、子流程、恢復命令與恢復 HTTP 五檔 | `e76ebb86` 的同內容工作樹 | 218 | 0 | 0 | 與上列部分重疊 |
| 接手後：上列兩個 DOM 檔與模組 `ux5-*.test.mjs` | `e76ebb86` | 234 | 0 | 1 | 略過項需 hosted Chrome |
| 接手後：跨模組、事件順序、平台執行期與 V4 分析四檔 | `e76ebb86` | 46 | 0 | 0 | 契約 parity 與公開庫檢查另行通過 |
| 文件、契約、SQL、公開庫檢查 | `2620a21f` | 4 | 0 | 0 | 四個 `scripts/` 檢查 |

## Hosted CI 結果

[PR #565](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/565) 的 `56fcfab356e2e0b6d432886e4e30cde4fea6c66d`，[執行紀錄 51694261753](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51694261753)：

| Job | 結果 | 內容 |
| --- | --- | --- |
| `contracts-and-documentation` | 通過 | 含 `qa`、`tests/e2e/ux4_uat`、各模組測試與建置 |
| `database-runtime-and-isolation` | 通過 | PG16 |
| `ux5-browser-evidence` 三項 | 通過 | 診斷與退款，不含目錄 |
| `ux5-uat` | 失敗 | DOM 測試 3433 項全過；離線收據 1144 通過、38 失敗（`test_catalog.py` 37 項、`test_runner.py` 1 項） |

`720e50ad` 只比 `56fcfab3` 多一份文件更新，[執行紀錄 51700799474](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/51700799474) 的各 job 結果相同：只有 `ux5-uat` 失敗，其餘都通過。

`ux5-uat` 的 S02.1 Chrome 情境在 1280、1440、1600×900 三種寬度各 17 步，互動都通過並留有截圖。收據核對因 `different catalog intake` 回 `BLOCKED`，所以這份瀏覽器結果還不能當驗收證據。38 項離線失敗是同一原因，見下節 `receipt.py`。

## 需要其他卡配合

| 對象 | 內容 |
| --- | --- |
| UX5-DECISION：`apps/api/src/modules/pantheon_intake/plugin.py` | 供應 `catalog:service_impact:read` 給 staff 的 `product_operator`、`research_supervisor`、`compliance_reviewer`、`compliance_supervisor`。合成模式目前要求 `runtime.catalog_service_links` 為空，需改接 `ServiceLinkPort.read(ServiceImpactRequest) -> ServiceLinkSnapshot \| None`。`CatalogSyncPort.read(CatalogSyncRequest)` 也尚未注入 |
| Supervisor：`tests/e2e/ux5_uat/receipt.py` | `catalog_originals()` 嚴格比對整份回應，須補 fixture 新增的三個欄位。此檔不在本卡 scope，本卡未改；修正與驗證見下節 |
| UX5-PROFILE、UX5-SUBSCRIPTION、UX5-MATCH、UX5-DECISION | 試合併時只有產生檔 `api/schema-index.json` 衝突。後合併者先同步 `origin/dev` 再重跑 `api/build_contracts.py` |

### `receipt.py` 的修正與驗證

在拋棄式 clone 對 `815bdddd` 套用下列差異，未提交到本分支。仍是整份嚴格比對，三個欄位的預期值取自原始收件內容。

```diff
@@ def catalog_originals(world):
                         risk_disclosure_version=description["risk_disclosure_version"],
+                        display_rights=source["display_rights"],
                         **{"performance_" + k: source["performance_snapshot"][k] for k in
-                           ("as_of", "period_start", "period_end", "return_bps", "verified")})
+                           ("as_of", "period_start", "period_end", "return_bps", "verified",
+                            "fee_basis", "trade_evidence_ref")})
```

| 範圍 | 未修正 | 套用後 |
| --- | --- | --- |
| `test_catalog.py` | 38 通過、37 失敗 | 75 通過 |
| `test_runner.py` | hosted CI 1 項失敗 | 36 通過 |
| 臨時負例：三個欄位各自刪除、改值，另加一項正向 | 未執行 | 7 通過，6 個負例都以 `different catalog intake` 拒絕 |

## 未驗與 TBD

- 組裝後的端到端結果未驗。組裝應用目前對服務影響一律回 403，見 QA5 `composed_host_still_refuses_the_unassigned_scope`，需等 UX5-DECISION 接線。
- 1440×900 真實瀏覽器只跑過 S02.1 的清單、詳情與無權限畫面，且收據尚未成立。S02.2 與三條子流程只有 DOM 行為測試，版面未驗，需由 Windows 驗收環境補跑。
- 正式身分的 scope 發放對象、過期門檻、審查期限均為 TBD。
- 真實 Pantheon 與 LegendFlow 目錄同步未驗，測試使用合成來源與合成回執。
- `operational_acceptance_sha`、`ux_v5_acceptance_report` 仍缺件，需合併後補。
