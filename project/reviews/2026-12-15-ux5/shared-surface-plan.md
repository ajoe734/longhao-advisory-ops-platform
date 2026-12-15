# 平行實作與共享檔協調

本平台仍是十四模組全範圍交付。24張UX任務是跨模組的操作流程責任，不取代M01–M14的資料owner。外部系統只做本repo adapter，不改Pantheon、LegendFlow、Agora／Servant。

## 1. 可平行工作的組別

| 組別 | 任務 | 可先做什麼 | 整合時要接誰 |
|---|---|---|---|
| 客戶與契約 | PROFILE、CATALOG、MATCH、SUBSCRIPTION | 對已發布契約及明標fake建UI、命令與負向流程；接回127/129 | Profile結論→matching→具體申辦，簽署與付款各自狀態 |
| 研究責任與交付 | DECISION、RESEARCH、DELIVERY、MEMBER | 接回128/130、原稿採用、具體簽署、共用庫與私人範圍 | 同一來源／報告版本／簽署／可讀性／受眾，不拼不同synthetic worlds |
| 商業與服務 | OPPORTUNITY、ATTRIBUTION、PRICING、SERVICE、KPI | 來源條件、年度履約分流、固定報價與成熟cohort；先用版本化fixtures | 客戶需求→報價→契約→認列／成本；原案同一ID鏈 |
| 財會與控制 | LEDGER、BONUS、REFUND、AML、COMPLIANCE、PEOPLE、AUDIT、OPS | 正反流程、角色隔離、原筆恢復、支出及治理模式 | 帳務adjustment與佣金reversal各自一次；稽核獨立複驗 |
| 共用與驗收 | FOUNDATION、UAT-PREP、UAT | FOUNDATION已合併可重用；PREP立即準備runner／fixtures／ledger | UAT最後依22原任務+PREP全部完成收斂；不以PREP替代產品驗收 |

表中是開發工作分組，不是刪除正式depends_on。現場若依賴仍在acceptance，僅按supervisor-runbook的已驗證development edge協議先開工；沒有證據不得用merged標記解除依賴。上游公司參數或真provider未定，先用契約與替身開發，不擅核正式設定。

## 2. 共用檔的具體協調單位

| 共享表面 | Steward責任 | 交付規則 |
|---|---|---|
| apps/admin/src/App.tsx、screens/、registry、shell、tokens | UI steward，優先由FOUNDATION責任線收斂 | 領域feature獨立export；提交新增route/mode、role、影響清單的patch。不各自覆寫全部registry |
| OpenAPI、api/build_contracts.py、operation-catalog、schema-index、RBAC、events | Integration coordinator | 同一operation資料owner，新增相容欄位/版本及fixtures，驗生成器parity；命令不存在不能前端假成功 |
| app.py、http.py、synthetic_projections、synthetic identities/seed | Platform steward | 標明注入點與所需read model；共用fixture必綁同一run/tenant。禁止每任務獨立造世界後稱E2E |
| database/catalog與主migration編號 | Data steward | 領域寫database/proposals/ux-v5/，由steward分配相容migration；不直接覆寫其他模組表 |
| package/lockfile、CI、瀏覽器工具安裝 | Build/QA steward；UAT-PREP提出具體變更 | 全程使用現有版本化依賴，保留原tests；runner完成不等於業務PASS |
| crm/service.py、ux_sources.py、source_policy.py | CRM資料owner協調OPPORTUNITY/ATTRIBUTION | OPPORTUNITY管來源入選／分流；ATTRIBUTION管證據與轉換／Pool。重疊方法在anchor內宣告slice，合併相容patch |
| subscriptions/service.py與contracts_entitlements | SUBSCRIPTION資料owner協調PRICING/REFUND | PRICING產生固定報價及接受事實；SUBSCRIPTION成立契約；REFUND引用終止／款項。不得各自定另一套契約生效條件 |
| finance_control與screens/finance.tsx | 財會資料owner協調LEDGER/REFUND/BONUS | LEDGER管帳務來源；REFUND管原退款請求；BONUS讀已確認E與調整；共享畫面按mode分patch |
| report_signature、research、publication、delivery | 研究與交付協調者 | RESEARCH綁本人已閱版及簽署，publication deterministic發布，DELIVERY管可讀資格與逐受眾回執；不多設人工發布關卡 |

write_scopes是允許範圍，不是鎖。每個worker開工前列「實際要改的檔案＋symbol slice＋相依契約＋reviewer」，已有候選不重置或force-push。共享steward收斂局部patch，其他領域仍可對contract/fake平行寫功能與測試。

## 3. 可審查的小批次，不能變成縮減範圍

每個packet的W編號是一個可交付切面。先挑完整的使用者動作：讀到來源→看影響→提交→查原件→處理一個失敗及恢復→驗副作用。不要切成「畫按鈕」或「加狀態字」就關卡。已有-DEV卡在原packet註明實際覆蓋步驟；餘項仍保留。最終89/199/60與7鏈的責任不因拆小PR而消失。
