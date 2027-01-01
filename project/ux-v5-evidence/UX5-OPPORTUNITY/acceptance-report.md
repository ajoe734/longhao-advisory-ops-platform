# UX5-OPPORTUNITY 共同版合成驗收報告與 DEV-6 畫面交接

**母卡實測產品是共同版 `18fa6b77ae42e27f3bc12a7f709d011ba43b42c8`。單獨的 [#619](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/619) 合併版 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6` 仍有 F-E01、F-E02、F-E04 缺陷，不可單獨部署。**

本稿接續母卡 Codex2 的完整交接原稿（2027-01-01 03:27 UTC）及原獨審 Claude 裁定 `662f7b5e857d4782b8f891cb6f531fe6`（2026-12-30 20:05 UTC）。裁定接受共同版合成環境結果，未退修母卡。DEV-6 僅交付後續呈現修正及版本化稿件。**真實金流、外部供應者、正式政策（TBD）與正式部署均未驗。**

## 一、實測版本與 UC-11 差異

| 版本 | 核對結果與用途 |
|---|---|
| 原卡 | dev 父版 `0fdd0d1f963f4c4fc35770b3fbc83b17fc838899`。#619 候選、獨審與 [CI 52084176254](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52084176254) 同為 `22906e99d00c927935a8514b2883833a5db21254`。與原合併版比較，CRM API、UI、模組測試、機會 QA 及例外測試無差異。 |
| 共同版 | 包含 #619、[#745](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/745) `42933338a2adff7d7d14cc52aeb3ff2252daabf8` 收款修正及 [#688](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/688) `18fa6b77ae42e27f3bc12a7f709d011ba43b42c8` 契約修正。下列流程判定、Edge、共同版 PG 收據限此產品。 |
| 本次開發 | `codex/ux5-opportunity-dev-6` 自 `c0fdbf2e05f36f2b6aa9fe16201359bbd4086915` 分出。畫面及測試版 `004c40a16ec020974af4f7e1f11b08350fed7899`，加入本報告後的完整候選 SHA 見同卡 PR 與 handoff。須在該 SHA 另核快檢、Antigravity2 獨審及完整 CI。 |

依[工作包](../../ux-v5-workpackets/UX5-OPPORTUNITY.md)及 [UX4 原判定與畫面狀態](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6/tests/modules/crm/ux5-opportunity-acceptance.md#子流程步驟)逐步對照。「合」為已符合，「改」為需修改，「缺」為缺。第三欄是共同版結果，例外編號對應[同版診斷](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/18fa6b77ae42e27f3bc12a7f709d011ba43b42c8/tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py)及 [QA](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/18fa6b77ae42e27f3bc12a7f709d011ba43b42c8/qa/test_ux_v5_opportunity.py)。

| UC-11 步驟 | UX4 依序判定 | 共同版合成結果與例外 |
|---|---|---|
| A1–5 | 合改改缺改 | S01／S02 核對用途，只有出席無同意不派案，同目的事件接回唯一原案，保留原始時間與下一步。A-E01、02。 |
| B1–5 | 改缺缺改合 | S03 檢查既有權益和新增互動需求。閱讀熱度不足以派案，未交付先處理履約，拒絕升級仍保留原服務。B-E01–03。 |
| C1–5 | 改缺改缺缺 | S04 檢查需求、資料用途、適合度及容量。滿額可候補，只有費用潛力便結束評估且不自動調價，資料不足不代填。C-E01–03。 |
| D1–5 | 改合改缺合 | S05 交易與 S06 年度履約各自完成。日期矛盾交契約營運，不續約仍保有期內權益，回顧未約成在原案改約。D-E01–03。 |
| E1–5 | 合改改改改 | S07 先分流，原權益回服務案，錯分更正保留來源，同目的只承接一次。E-E01–03，撤回範圍見下表。 |
| F1–6 | 缺缺改缺合合 | 正常自助續約不派案。支付與交付障礙先回原筆，留存須有明示需求。合格事前介入且成功轉換才歸因，F-E03 另見 CRM UAT 002、004、009、010。其餘見下表。 |

| 裁定項目 | 單獨 #619 或驗收邊界 | 共同版正確判定與案例 |
|---|---|---|
| E-E03 | 會員自助撤回單一請求**非驗收項**。M01 對 `requested_contact` 回 422。 | **已符合**。承辦可登記撤回，停止該請求待辦、保存首次時間且原權益不變。`test_ok_e_e03_*` 與 `test_gap_e_e03_*` 分別驗承辦流程及自助限制。 |
| F-E01 | 付款結果未明可再開付款，應收 24,000 可收 48,000 而未列差異。 | **已符合**。同帳單 pending 或 authorized 回 409 並指回原付款，超過剩餘應收也回 409。兩筆舊付款遲到實收均保留，另開一筆有人負責的對帳差異。見兩個 `test_ok_f_e01_*`。 |
| F-E02 | 未核定重扣政策仍宣告可重試。 | **已符合**。`retry_allowed=false`，不承諾寬限或延長權益。見 `test_ok_f_e02_no_retry_until_policy_approval`。 |
| F-E04 | 缺不續約控制，到期讀取與排程後權益不一致。 | **已符合**。不續約保有期末前權益，期末自然 `expired`，契約未因此終止。明確終止才走 `revoked`，M10、M11、M14 收件。見兩個 `test_f_e04_*`。 |

### 沿用裁定第一節的執行紀錄

Claude 在兩版 `git archive` 以合成資料重跑，以下均退出 0，無略過。DEV-6 未重跑下表的共同版業務測試。

| 版別 | 命令或測試群 | 結果 |
|---|---|---|
| 原合併版 | `pytest tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py -k 'f_e01 or f_e02 or f_e04'` | 3 passed，均為 `test_gap` 缺陷重現。 |
| 共同版 | `pytest tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py` | 22 passed。21 個函式含 D-E03 兩種順序。 |
| 共同版 | `pytest qa/test_ux_v5_opportunity.py` | 104 passed。 |
| 共同版 | `pytest tests/modules/crm qa/test_ux_v4_crm.py -k 'not test_opportunity_screens'` | 302 passed，排除 1 個另跑的 Node 封裝。 |
| 共同版 | `pytest tests/modules/finance_control/test_ux5_payment_collection.py tests/modules/service_cases/test_ux5_crm_annual_lifecycle.py` | 39 passed。 |
| 共同版 | `node --test apps/admin/tests/source-opportunity.test.mjs` | 14 passed。 |

母卡原件按不同群組拆跑。例外為 focused.log 5 加 exceptions.log 17。crm.log 的 310 含 8 項年度回顧，payments.log 有 31 項。上述 302 與 39 是獨審的分組，相同案例只計一次。

## 二、沿用 Windows Edge 原件

[執行 52822301693](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52822301693) 第 1 次，[原件 18271595113](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52822301693/artifacts/18271595113)。工具版 `5a0b7bcb048a9f1f015ceb3748c8b2c59d013e5e`，產品為共同版。Windows Edge 159.0.4402.55、zh-TW、Asia/Taipei、1440×900。依 `evidence/report.md` 共 14/14 通過，失敗、未執行、工具錯誤各 0，30 張 PNG。下列識別碼對應各 JSON、同前綴原圖與 `receipt.json`。

| 畫面與正式入口 | 收證識別碼 | 原獨審確認 |
|---|---|---|
| S11.1 `#/crm/worklists` | normal、empty、outage、policy、stop | 主管預覽、派案及開案，區分空清單與失敗，政策未核定 409，停止聯絡者排除。 |
| S11.2 `#/crm/opportunities/:id` | pending、waiting、complaint、declined、conflict | 非承辦讀寫 403，承辦聯絡、評估、報價、處理申訴及拒絕。衝突 412 後比較再套用，遺失回應以原鍵查回，只增一筆。 |
| S11.3 來源規則與歷史 | draft、purpose、sample、approved | 未核准用途與不合格抽樣核准均 409，自批 403，另一主管核准後依生效時點讀回原批次。 |

Claude 看過 30 張原圖並抽核 7 個狀態的請求。原件報告中的 F 項交辦文字沿用工具當時的分工，付款與契約判定見第一節。舊圖仍可看到第五節所列呈現問題。

## 三、沿用 PostgreSQL 收據

| 原件與版別 | 範圍 |
|---|---|
| [Hosted 52791968547](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52791968547)／[18258710398](https://github.com/ajoe734/longhao-advisory-ops-platform/actions/runs/52791968547/artifacts/18258710398) | 僅 #688 head `d2a9d18f171290a4c7939493e2802b040c4a9193`，PG 16.16。checkout.txt、server.json、junit.xml，46 通過。 |
| 母卡裁定 evidence_ref 的本機 server.json、junit.xml 及 pg.log | 共同版 PG 16.2，46 通過，失敗、錯誤、略過均 0。server.json SHA-256 `f6de4e864a38890fdd104cff8641bf434fc9392bfc99ac769a0b2f13c63657c1`，junit.xml `0276bb591770d19525dfcb3c7f51b44c4d8a9a894c8555d07800a8518690c238`。 |

兩版 M10、worker、migration、M10 與機會提案及診斷檔無差異。同一套 [PG 診斷](../../../tests/diagnostics/ux5-crm-persistence.md) 透過正式 schema、提案及宿主補丁驗持久化、租戶隔離、併發與中斷復原。Claude 核對兩份 JUnit 與伺服器版本，未重跑 PG，裁定無須補共同版 hosted。DEV-6 未啟動資料庫，無 schema、migration 或宿主部署變更。

## 四、交回母卡的登錄條件

1. 母卡維持 Codex2 原作者及 Claude 原獨審。由母卡依原生流程核對授權，再將共同版報告及更新後差異表發布至 **#619**，取得該則報告永久連結後，才可填 `ux_v5_acceptance_report`。本檔、DEV-6 PR 及其連結均不能替代。DEV-6 未發布母卡報告，也未代填任何驗收。
2. `operational_acceptance_sha` 依原裁定只能填母卡合併 SHA `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。登錄訊息與報告都須明載實測版為共同版 `18fa6b77ae42e27f3bc12a7f709d011ba43b42c8`，單獨原合併版仍有 F-E01、F-E02、F-E04 缺陷，不可單獨部署。不得填共同版、工具或 DEV-6 的 SHA。
3. 兩項登錄仍待母卡處理。保留真實金流、外部供應者、正式政策（TBD）與正式部署未驗聲明。不得用共同版結果替新畫面候選簽收。

## 五、裁定後續項目與 DEV-6 新證據

### 1. 舊差異文件的同步位置

本輪未改兩份舊檔。UX5-SUBSCRIPTION 持有例外文件及相關測試，另一份 CRM 原表也不在本卡寫入範圍。母卡待範圍安全釋出並確認租約後，按第一節同步下列段落並保留歷史重現紀錄。

| 舊檔與過時處 | 應更新的現況 |
|---|---|
| [例外表](../../../tests/diagnostics/ux5-opportunity-subflow-exceptions.md) 第 3、9–15、38–42、44–70 行 | 「尚未修好的缺口」、「逐條對照」及「其他模組待修內容」仍將 F-E01、02 列缺口、引用已不存在的兩個付款 `test_gap` 並把 E-E03 會員自助列待修。共同版 F-E01、02、04 均符合，E-E03 承辦符合，自助非驗收。F-E04 的收件狀態依共同版更新。 |
| 同檔「重跑」第 81 行 | 舊文寫 20 函式、3 個 gap。共同版現為 18 個 `test_ok_*`、2 個 `test_f_e04_*`、1 個會員端 `test_gap_e_e03_*`，合計 21 函式、22 案。 |
| [CRM 原表](../../../tests/modules/crm/ux5-opportunity-acceptance.md) 第 3 行、F2 第 42 行及歷史退修段 | 首段的付款、續訂控制及會員自行撤回缺口概述已過時。F2 改引兩個 F-E01 正向案例。歷史版本的缺陷重現和當時的未驗紀錄只解釋對應版本。 |

交付盤點已核六筆合併皆為共同版祖先。DEV-3 [#477](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/477) `dda3aa83` 負責例外，DEV-4 [#718](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/718) `2e06ee91` 負責 Edge 工具，DEV-5 [#724](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/724) `85cef5e973762d90e51454e67bc95c5fff4c9895` 負責 PG。ATTRIBUTION-DEV-15 #629 `11b71a98`、DELIVERY-DEV-17 #608 `63967ad1`、MEMBER-DEV-13 #668 `64e71ab3` 未交付本卡畫面修正。

### 2–5. 正式元件重現與修正

依 `apps/admin/src/screens/operations.tsx` 的 WorklistScreen、OpportunityRoute、OpportunityForms 進入原工作台。[新診斷](../../../tests/diagnostics/ux5-opportunity-presentation.test.mjs) 以 Vite 建置正式 App 和 CSS，jsdom 掛載 zh-Hant 文件，使用既有 `opportunity-host.mjs` 以標準輸入輸出連接 FastAPI TestClient。身分、客戶、來源及供應者為合成。S06 原因與詳情列舉組合只替換 GET 欄位，沒有偽造命令成功。其餘互動經正式處理器與回讀，不開監聽埠。

| 裁定與觸發 | 修改位置（`apps/admin/src/features/crm/`） | 基準重現 → 新版觀察 |
|---|---|---|
| 2. S11.2 多視窗 412 | `SourceCasePanel.tsx` 的 compared 與 `OpportunityDetail.tsx` 共用 `sourceLabels.ts` 的 opportunityStates | 原先兩欄均顯示 open。先驗兩欄「開放」，再用 S07 另一視窗送評估，舊版「開放」對目前「已篩選（已變更）」。手動套用保留草稿，未自動送出。再次儲存才從 412 轉 200，版本及新鍵正確，原 `record_outcome`、`unreachable` 及下一步內容未變。回讀兩筆各一次。 |
| 3. S11.1 清單與說明抽屜 | `SourceWorkbench.tsx` 的 Candidates 沿用 label、serviceName。對照 `source_policy.py` 的 SOURCE_CONDITIONS、`synthetic_sources.py` 的合成事件和 `ux_sources.py` 的年度判定 | 原 S07 顯示 support_question。現顯示「客服詢問」，與兩筆客戶主動詢問方案分開。排除列無開案連結，檢視零寫入。另驗 7 種來源條件、S06 的 7 種原因及待覆核限制。 |
| 4. 有／無原契約結案 | `SourceCasePanel.tsx` 的 CaseState 讓共用 `shell/states.tsx` terminal 加最後句號 | S01「結束。。」及 S03「不受影響。。」均重現。修正後保留兩句間的句號，末尾只接一次「。新事實請建立有引用的新案。」取消零寫入，確認才提交一次 `close_failed/declined`，回讀 lost 且不再顯示聯絡表單。 |
| 5. 詳情下半部 | `OpportunityDetail.tsx`、`sourceLabels.ts`，依 `types.ts`、M10 `domain.py` 的 API 列舉及 `synthetic_sources.py` 的 OFFERS | API 的 upgrade 經原樣式顯示為 UPGRADE，標題直接顯示 STANDARD_ADVISORY。現為「升級」及「標準顧問方案」。核對 7 個機會狀態、5 個類型、3 個服務碼及對應層級、6 個歸因狀態與活動選項原值。未知服務碼仍可辨識。 |
| 5. 聯絡結果 | `SourceCasePanel.tsx`、`styles.css` 的 m10-contact-form | 原本直欄表單套用規則表單的 `align-items: end`，各欄左緣不齊。現為 stretch，欄位同寬，按鈕靠起點，間距與高度取自設計變數。未填送出零寫入，錯誤可聚焦第一欄。S11.3 仍用原規則表單。 |

### DEV-6 實跑與限制

| 版本 | 命令與結果 |
|---|---|
| `c7008539188c1d6cfdc0ac3189ccdb1a45fc93a5` | 只加入重現測試，產品同基準。`node --test tests/diagnostics/ux5-opportunity-presentation.test.mjs` 退出 1，6 失敗、0 略過，對應上述四項。更早的草稿曾因按鈕名稱漏錯誤訊息逾時，已修正選取條件後重跑，不計為重現。 |
| `8f0dc00e157896f6fb566303a92fbd6a0cddf6fc` | 原 6 案改為全過，既有 `node --test apps/admin/tests/source-opportunity.test.mjs` 14 過。擴測 `node --test --test-name-pattern='S06\|renders all' tests/diagnostics/ux5-opportunity-presentation.test.mjs` 退出 1，另重現 5 個 S06 原因和 promise_review_pending 顯示代碼。擴充測試錨點 `c7087e7d13012ed9afedd4c84aedaab5480d417f` 的衝突及聯絡兩案通過。 |
| `004c40a16ec020974af4f7e1f11b08350fed7899` | 下列建置及兩組合跑退出 0，新 7、既有 14，共 21 通過，失敗及略過各 0。契約檢查通過（359 個操作、703 個結構、83 個事件契約）。Node 22.23.5、Python 3.12.3，Vite 提醒主檔超過 500 kB，TestClient 有 httpx 棄用警告。API、事件、授權、資料歸屬、命令與資料庫未改。 |

```sh
npm run build --prefix apps/admin
out=$(mktemp -d)
UX5_OPPORTUNITY_HTML="$out" node --test tests/diagnostics/ux5-opportunity-presentation.test.mjs apps/admin/tests/source-opportunity.test.mjs
python3 scripts/validate_contracts.py
```

**1440×900 繁中離線元件檢查**。jsdom 只驗 DOM、互動與樣式。另將同次輸出的 contact、conflict、closed-S01、closed-S03 HTML 連同實際建置 CSS，以 WeasyPrint 70.0 的 screen 模式、Noto CJK 字型排版，用 PyMuPDF 2.3 以 96 dpi 轉成 4 張 1440×900 圖逐張檢視。六個聯絡控制項左緣皆為 15 px，寬皆為 448 px，未重疊或超出畫面。儲存按鈕初次離線排版文字碰框，改套控制項高度後可讀。比較兩欄、變更註記及結案文字均可辨識。可在具備上述離線套件的環境重驗座標。

```sh
python3 - "$out" <<'PY'
from pathlib import Path
import sys
from weasyprint import CSS, HTML
for name in ("contact", "conflict", "closed-S01", "closed-S03"):
    path = Path(sys.argv[1]) / (name + ".html")
    doc = HTML(filename=str(path), media_type="screen").render(
        stylesheets=[CSS(string="@page{size:1440px 900px;margin:0}")])
    page, = doc.pages
    assert (page.width, page.height) == (1440, 900)
    if path.stem == "contact":
        fields = [b for b in page._page_box.descendants()
                  if b.element_tag in ("input", "select", "textarea") and b.is_flex_item and b.height > 0]
        assert len(fields) == 6 and len({b.position_x for b in fields}) == 1
        assert all(a.position_y + a.border_height() <= b.position_y for a, b in zip(fields, fields[1:]))
        print([(b.position_x, round(b.border_width())) for b in fields])
PY
```

整頁離線排版未完成（中止一次，另一次 65 秒逾時），上述座標限單一元件。VM 禁起預覽或瀏覽器測試服務。[Edge 工作流程](../../../.github/workflows/ux5-opportunity-evidence.yml) 要求產品在 dev 歷史中，工具與產品版本相異。新候選尚無完整瀏覽器收據，未驗原生日期選擇器、窄螢幕、讀屏或 200% 縮放。後續由原生流程在合適版本核對，第二、三節的收據不得沿用為新版本驗收。

### 本輪對歷史證據的離線核對

- `git diff --exit-code` 逐組核對第一、三節所列路徑，`git merge-base --is-ancestor` 確認原合併版在共同版歷史、共同版在基準歷史，均退出 0。
- 原件根目錄採母卡 evidence_ref 的 `/tmp/ux5-opportunity.0qeki5BM`。以 `sha256sum` 比對 edge.zip、pg-old.zip 與 GitHub artifact digest，分別為 `b8a4c22c9ae4c1641145cba980a0644ac49b9af108345e4524bd04eff6e16299`、`662cb783c8e36a2e6a5528012d2d86a81f91b52beaa27eb2ca0f3b4b881bdf4e`。Python zipfile 與 ElementTree 核對兩版 server.json、兩份 JUnit 的 46 個案例名及計數相符，退出 0。未上傳本機原件。
- 工具目錄與原工具 SHA 無差異。採同一次 Collect 日誌摘要執行下列命令，退出 0，14 項重驗通過。未重跑 Edge 或 PG。

```sh
python3 -B tools/ux5-opportunity-evidence/run_opportunity.py verify \
  --output /tmp/ux5-opportunity.0qeki5BM/edge/evidence \
  --product-sha 18fa6b77ae42e27f3bc12a7f709d011ba43b42c8 \
  --tool-sha 5a0b7bcb048a9f1f015ceb3748c8b2c59d013e5e \
  --run 52822301693 --attempt 1 \
  --sha256 e31b590887032b15f8fa413e104313d58357a7d7da061db47ef7827770db99b9
```

本次僅新增本檔與診斷，修改上列五個 CRM 前端檔案。候選完整版本與實跑命令由 DEV-6 PR 和 handoff 綁定。請 Antigravity2 首輪按第五節各項一次列完同類問題，作者依相鄰候選逐項回覆。獨審、完整 CI、合併與母卡正式驗收各自留證。
