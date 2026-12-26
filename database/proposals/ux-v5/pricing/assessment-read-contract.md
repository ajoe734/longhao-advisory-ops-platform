# UX5-PRICING-DEV-9｜S13.2 內部評估唯讀契約提案

接回 [UX5-PRICING W02、UC-13-B 步驟 1、3、4](../../../../project/ux-v5-workpackets/UX5-PRICING.md) 與 [DEV-8 宿主契約](../../../../tests/modules/pricing/ux5-value-assessment-panel.md)。本卡僅驗證本庫讀取邊界。正式來源、畫面與政策尚待接入，母卡候選及完整驗收維持原狀。

## 基準與變更

- 分支 `codex/ux5-pricing-dev-9`。派工起點 `f4b85534a84d0760cf1936073dae018ae07939c1`。抓取後確認無遠端分支、PR 或候選，以 `git merge --ff-only origin/dev` 到 `10725fb29aa88c2498246b12cb83c1f170e32ee8`。中間的 #397 僅改 compliance。下列合入點與指定起點均以 `git merge-base --is-ancestor <SHA> HEAD` 核對，退出 0。

| 既有單元 | 合入點 | 本卡關係 |
|---|---|---|
| DEV-1 的原名為 UX5-PRICING-DEV | #190 `b52f5acd` | 直接呼叫 [assessment.assess](../../../../apps/api/src/modules/pricing/assessment.py) |
| DEV-2、3、4 | #230 `2315035d`、#234 `4de886ba`、#237 `2d305970` | 參照 [create_quote_router](../../../../apps/api/src/modules/pricing/http.py) 身分流程，不接報價命令 |
| DEV-5、6、7 | #271 `9df8aa97`、#347 `8b5056e8`、#380 `2730a11c` | 保留高精度試算、既有報價儲存及工作頁 |
| DEV-8 | #387 `0d85634a` | 對齊 [AssessmentHost](../../../../apps/admin/src/features/pricing/ValueAssessmentPanel.tsx) 及 [assessmentView](../../../../apps/admin/src/features/pricing/assessmentView.ts) |

基準上執行 `git grep -nE 'retention_probability|expected_contribution|value_assess|pricing\.assessment|S13\.2' 10725fb2 -- apps/api/src` 只找到 assessment.py。另查 `read_pricing_assessment|/pricing/opportunities/|create_assessment_router|AssessmentService` 在 apps/api/src、api、tests/modules/pricing 無相符項（退出 1）。首輪新增，無前輪退修。五個新增檔為本文、[服務](../../../../apps/api/src/modules/pricing/assessment_service.py)、[路由](../../../../apps/api/src/modules/pricing/assessment_http.py)、[授權測試 A](../../../../tests/modules/pricing/test_ux5_assessment_authority.py)、[HTTP 測試 B](../../../../tests/modules/pricing/test_ux5_assessment_http.py)。

## 由原機會進入

提議 `GET /api/v1/pricing/opportunities/{opportunity_id}/assessment`，operation_id 為 `read_pricing_assessment`。路徑沿用 M10 的小寫連字號 UUID。只接受單一強 `If-Match`，例如 `"read-7"`，引號內限 `[A-Za-z0-9._:-]{1,128}`。值為原機會宿主取得的讀取版本，僅供比對。禁止查詢參數或 GET 本文。不得接受瀏覽器提供的 allowed、租戶、客戶、來源、版本快照或試算輸入作為授權依據。

1. 由平台 `runtime.authenticator` 依 `PlatformRequest` 驗證，拒絕重複 Authorization。僅允許啟用的 human、既有 sales 或 sales_supervisor。依 [CrmService._authorize_opportunity_owner](../../../../apps/api/src/modules/crm/service.py) 與 [crm.opportunity](../../../../database/migrations/0001_domains.sql) 的 (tenant_id, id)、customer_id、owner_actor_id，業務限本人承辦，主管仍需個案許可。
2. 伺服器注入 `AssessmentAuthority.current(actor, case_id)`，查當下任職、受派及主管範圍、原機會及客戶、工作階段和商業評估用途。無權或查無可見案件回 None。授權須綁定同一 Principal、承辦、identity_scope、revision 與 SourceRef。identity_scope 為伺服器產生的非敏感識別值，綁租戶、主體及已驗工作階段。Principal 無獨立 session 欄位，正式宿主須由可信的請求範圍取得該資訊，不可僅靠 actor_id 推定，亦不得回傳登入憑證。
3. `SourceRef` 指向同一 tenant_id、case_id、customer_id、source_version 與含時區的 as_of。authority 取目前索引，來源 `AssessmentSource.load(ref)` 只呼叫一次。正式提供者須以同一不可變版本或一致交易快照回傳實讀的 ref、原案、提案、Evidence 及政策版本，不能將要求的 ref 貼到分次讀取的資料。source_version 涵蓋整組輸入，兩側 assumptions_version 可不同。已授權且當期索引沒有可讀的試算資料時回 None。故障必須拋錯，不得冒充空資料。
4. `AssessmentService.read` 核對案件、客戶、來源版本及 Evidence 時點，以 UTC 比對實際瞬間。僅商業評估用途可交 `assess`。其他用途或未確認用途不釋出試算。未來若另有合法需求資料須另取合規的新快照。model、pool、自述和未知均維持實績未知。Evidence 只有來源、時點及用途，不提供客戶績效金額。政策版本只供辨識，模式固定 `internal_simulation`。
5. 取件後重查完整授權，回應送出前再驗目前身分。撤權、換案、換客戶、換工作階段或版本漂移均丟棄結果。無快取或失敗回退。正式 authority 須在權限、工作階段、來源（含空值轉有值）或任何輸入變更時更新 revision，不得重用。跨來源原子性與即時撤權仍須在正式提供者驗證。

## HTTP 回應與畫面對照

沿用平台 Problem、X-Correlation-Id 與 `Cache-Control: no-store`。成功回應 ETag 為強讀取版本。錯誤不回傳 ETag、來源內容或可用試算。

| HTTP 結果 | DEV-8 宿主應處理的狀態 |
|---|---|
| 200 authorized | 只將 case_id、identity_scope、source_version 對應至 caseId、identityScope、sourceVersion，原樣保留 kind、revision、result。核對目前範圍，不得覆寫成請求值 |
| 200 `{"kind":"unknown"}` | 同一授權範圍內無來源，顯示未知，沒有任何示例數值 |
| 401、403、404 | denied，清除舊畫面，不重試。404 同時遮蔽越界、撤權、用途受限與不可見資源 |
| 412 | 版本或時點不符。清除結果，回原機會重新取得授權及 revision，舊範圍保持 denied |
| 400、422、428 | 合成認證器拒收自報租戶、格式不符或缺少版本。中止讀取並修正宿主請求 |
| 503 | failed。未組裝或來源無效禁止自動重試，暫時查詢失敗可重新讀取。不得沿用前次成功 |

result 保留 Assessment 的 original、proposal、delta、evidence、policy_version、mode。兩組 Forecast 各含 scenario、expected_contribution、missing_inputs。scenario 含 start、end（半開期間）、currency、fixed_fee、retention_probability、costs（ref、kind、amount）、allocation_basis、assumptions_version。金額、機率、貢獻與差額以十進位定點字串傳輸，缺值保留 null，缺項逐項列出。負零呈現無負號的零，極端零指數收斂成 "0"。非零值若需在小數點後補超過一百萬個前導零，拒絕展開並回 503。as_of 採 UTC RFC3339 Z。

## 正式宿主及 API steward 接回

- 由 [PlatformRuntime](../../../../apps/api/src/longhao_platform/app.py) 的 M02 組裝點注入已驗認證器、正式 authority 與 source。使用 runtime.include_router 一次，由 [create_app](../../../../apps/api/src/longhao_platform/http.py) 加前綴與共用依賴。缺設定明確拒絕。正式接線前需核准資料用途、權限與讀取稽核，核實服務成本、需求、歷史固定費與來源時效。測試 fake 不得載入正式環境。
- API steward 於 [api/build_contracts.py](../../../../api/build_contracts.py) 的 M02 訂閱作業區登錄 staffBearer、sales/sales_supervisor、tenant_and_scope、封閉回應 schema 及上述錯誤。以 extra_params 與該操作專用的 ETag 格式處理不透明讀取版本，保留共用整數 IfMatch 與 CAS 規則。同步核對 OpenAPI、operation-catalog、schema-index、fixtures、RBAC、projection map 與 SDK。沒有新增命令或事件。
- 母卡從 CRM 原機會提供 AssessmentHost，allowed 來自已驗授權。切換案件、帳號、工作階段或 revision 就取消舊請求，撤權立即卸載。畫面接線、實機與無障礙驗收、保存試算、政策核定、送核決與對客流程均保留。未修改共用 app、screens、產生檔或外部專案。沒有 migration、回填或資料異動，回退移除這五檔即可。

## 驗收與可重跑證據

程式與測試 head `f6e2fd06fe6b8578f0105f9f19b1ae6b46afba18`。其後僅加本文。含本文的候選由 PR head 和本卡 handoff 記錄。使用 Python 3.12.3、pytest 9.2.0 及 Node v22.23.5，未啟動產品、瀏覽器或資料庫伺服器。

| 驗收或觸發情境 | 正式行為與測試 | 結果與限制 |
|---|---|---|
| 已驗身分與注入 | A 的 one_source_read、role_or_identity，B 的 verified_identity、unconfigured_host | 正向涵蓋承辦與獲准主管。偽造欄位、非人員、失效與缺設定被拒 |
| 單次快照與授權漂移 | A 的 change_during_load、invalid_or_restricted，B 的 version_drift、inflight_revocation | 資料僅取一次，核對 assess 結果。跨租戶、錯案、換版、用途不符及撤權均無舊結果 |
| 無來源與故障 | B 的 failures_are_sanitized、last_decimal_digit | 無來源、欄位缺項、故障及恢復分開驗證。使用 FakeAuthority、FakeSource |
| 精度與畫面 | B 的 whole_assessment_view_shape、exact_wire_zeros、last_decimal_digit | 完整欄位對照正式 assess，負 10⁻¹²⁶ 末位仍在。另以下方管線實跑 assessmentView |
| HTTP 與零業務寫入 | B 的 reads_leave_quote_contract_payment_and_commands_unchanged | 真路由與 TestClient，合成已生效契約。比對 SQLite 報價五表、M01/M02/M10/M12/M14、訂閱、事件、稽核與 outbox，監看兩個 execute 均無呼叫 |
| 重複地方時間、認證器缺失或故障 | `498eadc97f1ca8371678f394683c6ef97f98f6ba` 的實作，`f9a3f86ce5eed8faf1e7822f90b347bf4b0d6b58` 加重現，見下方第一個命令 | 修前 3 敗、退出 1。紐約回撥同為 01:30 的兩個時點曾放行，缺認證器或例外曾回 500。修後分別回 412、503，3 過、退出 0 |
| 獨立審查與 CI | Claude 只審 handoff 的完整 SHA，GitHub bus 接同候選結果 | 交接時待審、待 hosted CI 及合併，母卡外部驗收另列 |

以下命令在程式 head 均退出 0。Python 全套 239 過、0 敗、32 略，含本卡 60 過。略過均為 test_ux5_quote_persistence.py 需 hosted disposable PostgreSQL 16+ 雙連線的案例，既有單機獨立 SQL 檢查已跑。Starlette TestClient 有一則 httpx 棄用警告。Node 60 過、0 敗、0 略。契約檢查為既有 240 operations、407 schemas、64 events，未登錄本提案。

~~~sh
export PYTHONPATH=.:apps/api/src
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing/test_ux5_assessment_{authority,http}.py -k 'repeated_wall_time or unavailable_authenticator'
python3 -m pytest -q -rs --tb=short -p no:cacheprovider tests/modules/pricing
node --test tests/modules/pricing/*.test.mjs
python3 scripts/validate_contracts.py
git diff --check 10725fb2...HEAD
~~~

以實際 HTTP 回應驗證三組畫面投影，退出 0。此管線只執行函式，沒有啟動瀏覽器。

~~~sh
set -o pipefail
PYTHONPATH=.:apps/api/src:tests/modules/pricing python3 - <<'PY' | node --experimental-strip-types --input-type=module -e '
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import {assessmentView} from "./apps/admin/src/features/pricing/assessmentView.ts";
const [normal,tiny,gap] = JSON.parse(readFileSync(0,"utf8")).map(r=>assessmentView(r.result));
assert.equal(normal.delta,"-220.0");
assert.equal(tiny.delta,"-0."+"0".repeat(125)+"1");
assert.equal(tiny.declining,true);
assert.equal(gap.delta,null);
assert.equal(gap.quality,"實績來源未知");
assert.deepEqual(gap.proposal.missing,["固定費"]);
console.log("HTTP -> assessmentView: normal / precision / missing model inputs OK");'
from test_ux5_assessment_http import *
issuer = SyntheticAuthenticator()
issuer._principals = {HEADERS["Authorization"]: SALES}
source = FakeSource()
with TestClient(isolated_app(issuer, AssessmentService(FakeAuthority(), source))) as client:
    replies = [get(client)]
    low = replace(PROPOSAL, fixed_fee=Decimal("200.000001"), retention_probability=Decimal("0.5"))
    high = replace(low, retention_probability=Decimal("0.5"+"0"*118+"1"))
    source.snapshot = replace(SNAPSHOT, original=high, proposal=low)
    replies.append(get(client))
    source.snapshot = replace(SNAPSHOT, proposal=replace(PROPOSAL, fixed_fee=None), evidence=replace(EVIDENCE, source="model"))
    replies.append(get(client))
    print(json.dumps(replies))
PY
~~~

## DEV-18 保存與用途提示提案

原讀取欄位保留。唯讀宿主仍僅註冊 GET。組裝持久化後，同一路徑另接受 POST。
`AssessmentGrant.save_allowed` 預設 false。允許保存時，GET 額外提供
`saved_version`，初值 0，及同來源的 `saved_choice`，無同源紀錄時為 null。
POST 以原授權修訂的強 If-Match、Idempotency-Key 及
`{"version":"0","choice":"trial"}` 保存。choice 限 trial、original、proposal，
僅記錄試算選擇。version 是十進位字串，對應已保存狀態版。
伺服器重查登入者、客戶、用途、來源與時點，完整保存兩側原始假設及政策版本。
相同鍵同內容重播，同鍵異內容 409，來源或狀態版競爭 412。保存不產生調價或升級授權。

用途預設及未知用途均遮蔽。僅在主管機關與公司政策已由可信授權端查證，
當次 grant 帶有效的 `disclosure_policy` 版本識別且為本人負責案件，
用途為 other 時才顯示 403 ASSESSMENT_PURPOSE_RESTRICTED。權限取消、
身份不符或無案件時維持遮蔽。不回傳來源、數值或成本。尚無正式核定版本。

授權端應提供伺服器端 DisclosurePolicy，限正整數 version、approved 嚴格為 true，
且有時區的 effective_from ≤ 查核時點 < valid_until。字串、草稿、未生效及到期皆遮蔽。
提示前再次核對登入者。保存沿用該請求的 correlation_id。宿主只在 GET 有 saved_version
時提供保存操作，每次採用當次讀取的版本，並核對回應的下一版、選擇與 Idempotency-Replayed。
