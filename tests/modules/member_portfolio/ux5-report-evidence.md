# UX5-MEMBER-DEV-6 會員建議卡報告追溯

接回 [UX5-MEMBER 工作包](../../../project/ux-v5-workpackets/UX5-MEMBER.md) W03 的 UC-10-A、S10.1 研究引用，以及 W04 的 UC-10-B、S10.2 原建議版本與回報歷史。既有入口為 `#/entitlements` → 會員專屬 Portfolio → 契約 → 專屬決策與採納回報。此次只交付報告查閱與拒讀恢復。母卡、既有候選與驗收鍵維持原狀。首輪送審，無先前獨審退修。

## 版本與重現

- 分支 `codex/ux5-member-dev-6` 在指定工作樹快轉至當時的 `origin/dev`，基準 B 為 `3078c903d32248d286cc1e849fe5f5a84cffdb5c`。下列祖先檢查確認已包含 #265 的 `f0af0e725ef0b70b156058e93c2ce91f7504e1c0`。
- 反例 R 為 `d2b43f45dd13f3d09fbd98b326bb27557eff6b1f`，只新增 [DOM 測試](ux5-report-evidence.test.mjs)。B、R 的 [MemberPortfolioScreen.tsx](../../../apps/admin/src/features/member_portfolio/MemberPortfolioScreen.tsx) blob 同為 `845ebff7208f4f7cbb3496bf9f0ab8131b7eaebb`。最早一次測試在清單尚未載入時找不到契約，已修正等待，未計入重現。R 實際選入契約，核對歷史版本與執行證據，看到「共用研究・報告版本 10000000-0000-4000-8000-000000000011」，查找「查閱報告證據」按鈕失敗，報告 GET 與業務 POST 均為 0。
- 首修 A 為 `a4567f386e1e5ecb75724b87b65705faedb16869`。新增 [ReportEvidencePanel.tsx](../../../apps/admin/src/features/member_portfolio/ReportEvidencePanel.tsx) 並由 DecisionCard 掛載。同一反例改為一次原版本 GET，通過。
- 擴充測試 N 為 `57d44b469708418e174979db02ddb7767b687f01`。新增反例回傳 HTTP 200、相符 id 與 signed，缺少 source_artifact_ref。ReportFields 讀取 system 時發生 TypeError，工作區消失。修正 F 為 `74dd498dd46a4934d5d6b681325062e9283ef5dd`，hasEvidence 於呈現前驗證所用欄位，保留工作區並提供原版本重試。
- 程式與測試 T 為 `6b29e369a42653f6583a7aacbb784be1a213a05c`，補會員拒讀與等待時清除案例。其後只新增本文件。完整候選 SHA 由本卡 PR 說明及 handoff 鎖定，以下差異檢查核對 T 與候選的程式和測試。獨審與 CI 須對應相同候選，merge SHA 另由 GitHub bus 記錄。

## 來源、授權與限制

- 正式 App → [EntitlementsScreen](../../../apps/admin/src/screens/onboarding.tsx) 依登入身分掛載。WorkspaceDetail 沿用 [MemberPortfolioService.detail、_decisions、_decision_view](../../../apps/api/src/modules/member_portfolio/service.py) 的契約、當前有效綁定、顧客、來源及本人發布檢查。DecisionReference 的 research_kind、report_version_id 來自該次工作區。工作區的 allowed_actions 僅管原授權、關聯與回報命令。
- [M07 客戶端](../../../apps/admin/src/features/report_signature/api.ts) 對應本卡所稱 ReportSignatureApi 的實際類別為 FetchM07Api。只用 getReportVersion，保留 App 的 authorizedFetch、same-origin、no-store。GET `/api/v1/report-versions/{report_version_id}` 由 [get_report_version 與 _check_access](../../../apps/api/src/modules/report_signature/service.py) 核對角色、租戶與版本，[authorize_report](../../../apps/api/src/modules/research/service.py) 重查研究歸屬與授權。沿用查閱稽核，未放寬 [RBAC](../../../config/rbac-matrix.csv) 的 analyst、analyst_reviewer、compliance_reviewer 限制。
- DOM 案例只替換 fetch，正向回應以合成雙角色主管兼分析師驗證顯示。現行單一會員、顧問或主管角色無 M07 查閱權。下方 E 另以實際路由核對。未新增角色、假冒分析師、預載報告或採用簽署頁。無權使用者仍受拒讀限制。
- 畫面使用既有 member-actions、member-fields、StatePanel 與研究狀態文字。顯示原版本的來源、摘要及簽署欄位，無下載、正文、通路全文或發布結果推定。decision_scope 可為 null，有範圍時核對共用模型或本人專屬投組。未推定會員 decision_id 與研究 decision_case_id 可互換。
- 四個變更路徑為上列畫面、面板、測試及本文件。沿用 [OpenAPI](../../../api/openapi.yaml) MemberPortfolioDecision、ReportVersion 與既有事件。無伺服器、資料庫、migration、共享設計或相依變更。回退可還原兩個前端檔並重建 admin。

## 驗收差異表

案例編號按 T 的測試宣告與 TAP 輸出順序。每例記錄所有報告 GET 並拒絕任何非 GET、替代版本清單或額外路徑。合成資料僅供驗證。

| 觸發與驗收 | 原始碼依據與變更 | 舊版重現與修後可觀察結果 | 命令與證據 | 尚待核對 |
| --- | --- | --- | --- | --- |
| 建議卡查閱確切版本 | DecisionCard → ReportEvidencePanel、ReportFields | R 缺入口。A、T 按下才取原 ID，第 3 版與物件 version 9 分離，報告 ID、候選、來源、內容／清單／簽署檔 SHA-256 及簽署狀態分列。原回報版本與執行證據不變 | A1 案 1 | 真實研究整合仍屬 W03 |
| 共用研究與私人補充 | research_kind 分流，matches 核對回傳 id 與已有的 decision_scope | B 僅文字。T 共用已簽、私人待簽分開，缺關聯不提供查閱。拒絕同報告不同版本、共用誤指私人或他人投組，不取最新版 | A1 案 1–4、9 | 未驗私人交付 |
| 失敗與原版重試 | hasEvidence、StatePanel failed | N 不完整成功回應使工作區消失。F、T 遇缺欄、非 JSON、503、斷線或錯版，不留上一筆。手動重新載入才再 GET 同一 ID | A1 案 3–8 | 未模擬正式網路 |
| 401、403、404 | useReportEvidence 保留 HTTP 狀態，401 走 ContractSession.expireLogin | B 無報告查閱。T 空白或 JSON 401 清空詳情、歷史及來源草稿，提示重新登入，重讀不恢復草稿。403／404 同一受限訊息，可收合返回，保留有權查看的歷史及未送出採納選項 | A1 案 10–16、B1、E | 正式角色配置仍需原授權 |
| 遲到回應與切換 | WorkspaceContent 單一選取，AbortController 取消且回應前重查 signal | T 切換立即撤下舊證據。刻意讓傳輸在取消後送達，舊成功、401、404 不覆寫新決策。收合再開、換契約、換帳號即使同決策同版本仍不復現舊資料 | A1 案 14、17–22 | 實體瀏覽器待驗 |
| 查閱無業務寫入 | type=button 與原表單分離，僅呼叫 getReportVersion | T 全 22 案業務 POST 及其他非 GET 均為 0，無覆核、簽署、凍結、發布、回報或重送。簽署入口未掛載 | A1 全部，尤其案 2、13 | 查閱稽核仍由後端處理 |
| 回歸、獨審與 CI | 授權、來源草稿、客戶端、會員研究與建置 | 本機結果如下。Antigravity2 獨審及 GitHub bus 同版 CI、合併待接回 | A2–A4、B1、C、D、PR 及 handoff | 保留母卡所有驗收 |

## 可重跑命令與實際結果

在各提交的隔離工作樹根執行。Node 22.23.5、React 與 React DOM 19.3.1、jsdom 26.1.0、Vite 8.3.8、TypeScript 7.0.2、Python 3.12.3、pytest 9.2.0。使用工作樹預置相依，TypeScript 兩份專案各自檢查，避免共用 node_modules 留下增量快取。

```bash
# A1–A4
node --test tests/modules/member_portfolio/ux5-report-evidence.test.mjs
node --test tests/modules/member_portfolio/ux5-authorization-recovery.test.mjs
node --test tests/modules/member_portfolio/ux5-source-draft-retention.test.mjs
node --test apps/admin/tests/member-portfolio-client.test.mjs
# B1
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B -m pytest -q -p no:cacheprovider tests/modules/member_portfolio/test_ux5_authorization_recovery.py qa/test_ux_v4_member_portfolio.py qa/test_ux_v4_member_research.py
# C
(cd apps/admin && node_modules/.bin/tsc --project tsconfig.app.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/tsc --project tsconfig.node.json --noEmit --tsBuildInfoFile /dev/null && node_modules/.bin/vite build)
# D
node --check tests/modules/member_portfolio/ux5-report-evidence.test.mjs
git merge-base --is-ancestor f0af0e725ef0b70b156058e93c2ce91f7504e1c0 3078c903d32248d286cc1e849fe5f5a84cffdb5c
git diff --check 3078c903d32248d286cc1e849fe5f5a84cffdb5c HEAD
git diff --exit-code 6b29e369a42653f6583a7aacbb784be1a213a05c HEAD -- apps/admin/src/features/member_portfolio tests/modules/member_portfolio/ux5-report-evidence.test.mjs
```

| 提交與命令 | 通過 | 失敗 | 略過 | 退出碼 |
| --- | ---: | ---: | ---: | ---: |
| R A1 | 0 | 1 | 0 | 1 |
| A A1 | 1 | 0 | 0 | 0 |
| N A1 | 19 | 1 | 0 | 1 |
| F A1 | 20 | 0 | 0 | 0 |
| T A1 | 22 | 0 | 0 | 0 |
| T A2 | 85 | 0 | 0 | 0 |
| T A3 | 14 | 0 | 0 | 0 |
| T A4 | 3 | 0 | 0 | 0 |
| F B1 | 21 | 0 | 0 | 0 |
| T C、D | 建置及靜態檢查通過 | 0 | 0 | 0 |

C 的 Vite 建置轉換 226 個模組，提示壓縮後 JS 區塊 968.55 kB 超過 500 kB。B1 有一則 Starlette TestClient 的 httpx 棄用警告。以上採最後一次同套案例計數，未重複加計重跑。

### E 既有角色與私人報告讀取

F 以 FastAPI TestClient 在行程內使用既有 member_case 測試資料及正式 M07 路由，退出 0。依序得到會員 403、顧問 403、主管 403、未指派分析師 404、受指派分析師 200 且 id 相符。這 5 次 GET 另列，未加進測試數。建立合成測試情境使用原 fixture，零業務 POST 的斷言範圍為 A1 的畫面查閱。

```bash
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=apps/api/src:. LONGHAO_DECISION_SQLITE_PATH=:memory: python3 -B - <<'PY'
from contextlib import contextmanager
import pytest
from qa.test_ux_v4_member_research import platform, member_case, auth
with pytest.MonkeyPatch.context() as patch, contextmanager(platform.__wrapped__)(patch) as env:
    client, _, _, _, _, draft, _ = member_case.__wrapped__(env)
    url = "/api/v1/report-versions/" + draft["id"]
    for actor in ("member-a", "member-portfolio-advisor", "member-portfolio-supervisor", "analyst-2", "analyst"):
        response = client.get(url, headers=auth(actor))
        print(actor, response.status_code)
        if actor == "analyst":
            assert response.status_code == 200 and response.json()["id"] == draft["id"]
            print(response.json()["state"], sorted(response.json()["source_artifact_ref"]))
        else:
            assert response.status_code in (401, 403, 404)
PY
```

VM 未啟動服務、瀏覽器或 Docker。DOM 未涵蓋實際版面、鍵盤讀屏、雙寬截圖或真實供應商。完整研究整合、私人投遞、正式授權設定、E2E、`operational_acceptance_sha` 與 `ux_v5_acceptance_report` 由原卡保留。未操作 Pantheon、LegendFlow 或 Agora/Servant。
