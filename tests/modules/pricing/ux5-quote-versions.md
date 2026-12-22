# UX5-PRICING-DEV-2 ｜ S13.3 固定報價版本與客戶決定

本卡交付 [quotes.py](../../../apps/api/src/modules/pricing/quotes.py)、[領域與原申辦隔離測試](test_ux5_quote_versions.py) 及本紀錄。範圍為母卡 [UX5-PRICING](../../../project/ux-v5-workpackets/UX5-PRICING.md) W04 與 W05 的接受證據判定，對應 UC-13-B-E03、UC-13-C 及 UC-13-E 的報價階段。取得合併證據後由母卡接回 [S13.3](../../../docs/ux-v5/text/S13_3.txt)，再由既有 UC-04 申辦處理器消費。母卡與其驗收維持原狀。

## 基準與重複範圍核對

分支 `codex/ux5-pricing-dev-2`，目標 `dev`。初次 fetch 後，指定核讀點、分支基準及 `origin/dev` 同為 `86b7a03a2329a5d78ea712f8d2390edb2cc645be`。在該版執行下列查詢，並核讀相關呼叫端，未找到同等的個案報價版本、逐版核決與本人同意規則。

```bash
git grep -inE 'quote_version|quote_approval|fixed_quote|accepted_quote|customer_quote|報價' 86b7a03 -- apps/api/src apps/admin/src api/openapi.yaml database/migrations tests/modules
git grep -inE '(class|def) .*([Qq]uote|[Oo]ffer|[Pp]ric(e|ing))' 86b7a03 -- apps/api/src/modules
```

- [assessment.assess](../../../apps/api/src/modules/pricing/assessment.py) 的 `Assessment.mode` 固定為 `internal_simulation`。S13.2 的留存、成本、意願與績效都不參與報價計費。[CRM FixedOffer](../../../apps/api/src/modules/crm/source_policy.py) 和 [ux_sources](../../../apps/api/src/modules/crm/ux_sources.py) 處理來源分派與方案推薦。
- [Checkout.submit](../../../apps/admin/src/features/subscriptions/Checkout.tsx) 送出 `plan_id` 及選填的 `handoff_id`、`preceding_contract_id`。[SubscriptionCreate 與 install.authorize](../../../apps/api/src/modules/subscriptions/http.py) 禁止額外欄位，從認證身分取得租戶及會員映射。[Plan.selection、Subscriptions._terms/create/guard_terms](../../../apps/api/src/modules/subscriptions/service.py) 處理固定目錄、匹配、前約歸屬、申辦與簽約檢查。未更動這些入口或 ProgressPanel。
- [Money、ServiceSelection、SubscriptionApplicationCreate](../../../api/openapi.yaml) 及事件、RBAC 不變。[0001_domains.sql](../../../database/migrations/0001_domains.sql) 的 `customer.application` 依租戶、客戶及前約引用固定 `package_version_id` 與 `service_selections` JSONB。M02 保有契約及權益寫入權。本卡沒有資料表、migration、回填、路由或客戶畫面，程式回退可移除三個新增檔。

## 接線時的信任邊界

1. 由伺服器查驗租戶、身分、機會與原約歸屬、用途、核決人權限／授權帶、職責分離、容量及當期政策。以上游核定的對客文案建立 `FixedTerms`，含單一服務、每計費區間固定金額、幣別、服務期間、與原約關係、開始及撤回條件。金額依 Money 使用非負十進位字串，最多 14 位整數及 6 位小數。沒有獲利分成公式。樣例條件全為合成，正式金額、授權帶與時限待核定。
2. `QuoteVersion` 保存當時的政策與條件。無核定政策傳 `None`，日後核定仍須 `revise`。每次決定、預覽、回執與申辦重查均顯式傳目前政策及可信時間。報價展示與接受採開始含、截止不含；可預先核准，生效前狀態為 `scheduled`。到期前發生但到期後才收到的同意不能接續。時效及衝突處理是本卡的保守規則，尚待正式政策接線。
3. 正式處理器須驗證核決原件和 LegendFlow 回執來源、收件本人、事件時間、原交付文件及其版本對照，再提供 `VerifiedReview`、`VerifiedReceipt`。不得把請求欄位直接轉成證據，亦不得以最新摘要代填舊回執。SHA-256 摘要僅用於比對快照。僅可送出 `customer_preview` 明列欄位，對客文字須經內容審核，不可序列化內部狀態或核決理由。
4. `QuoteVersion.number` 隨修訂增加。`Quote.version` 供每筆命令比對 `expected_version`。同一狀態上重收完全相同的證據回傳原物件，同 ID 異內容或接受與拒絕並存則保留兩筆並封鎖。未知先查原件，取得新查證紀錄才可解決。正式命令仍須載入當前版本、做持久化 CAS、保存各版歷史、按租戶與命令鍵冪等、跨版本去重，並將狀態、收據、audit 與 outbox 原子提交。記憶體檢查無法取代這些措施。
5. UC-04 須從最新狀態重查 `accepted_for_application`，同一租戶、報價及版次只連一次原申辦。接受證據不觸發簽約、承接、扣款、應收、收入、開權益或計獎。已成立者走 UC-04／UC-16 變更終止流程。S13.3 畫面、真實送達與查回、UC-13-D、追蹤至收入及貢獻、PG、瀏覽器、外部驗收與 UAT 均留母卡。本卡沒有啟動產品服務或連接外部供應商。

## 首輪驗收與修復紀錄

沒有前輪 reviewer 退修。基準缺少此領域函式，新增行為無舊版可重現。下表測試名省略 `test_`，結果見 A 至 D。合成證據只代替上游查證，測試直接呼叫本次領域函式。

| 驗收／觸發 | 位置及可觀察結果 | 證據及界線 |
|---|---|---|
| 1 未核定、範圍錯誤或撤銷 | `QuoteVersion`、`status`、`decide` 拒絕錯租戶或方案、過期政策、自報角色及布林值。試算不能預覽或直接升為核定 | A 的 `policy_is_a_current_scoped_record`、`trial_cannot_be_promoted_*`、`neither_actor_claim_*`、`current_policy_*`。上游核權未接線 |
| 2 同一固定條件 | `FixedTerms`、`QuoteVersion.digest` 綁定身分、機會、前約、條件及政策。拒絕換客戶、換核准、換條件、提前或未來回執。合法回傳原快照、核決與明確接受證據 | A 的 `only_fixed_complete_terms_*`、`digest_is_immutable_*`、`receipt_is_bound_*`、`cannot_transplant_*`。無對外驗簽主張 |
| 3 退回、競爭與修訂 | `decide` 退回須附理由。`revise` 保留舊物件，新版清空證據。即使金額未變，舊核准、舊接受及過時命令均失效 | A 的 `return_requires_reason_*`、`version_race_*`。僅驗證傳入狀態，未跑 DB 並行交易 |
| 4 失效、未知、重複與矛盾 | `receive`、`accepted_for_application` 在截止前一微秒有效，截止瞬間、逾期補送與未知不能接續。送出、送達及已讀均無同意效力。兩個順序的矛盾決定及重用 ID 改內容都進 `conflict` | A 的 `exact_validity_window_*`、`unknown_requires_*`、`contradictory_evidence_*`。查回用合成證據 |
| 自查發現重複時刻 | 同區時鐘回撥時兩次 01:30 原被視作相同政策截止點。原截止 05:30 UTC 過一微秒，換成 06:30 UTC 的政策仍誤回傳接受。`_normalize_times` 在快照及回執建立時固定 UTC，修後回傳空值 | D 的 `repeated_wall_time_*`，失敗與修正版本見下 |
| 5 原約持續 | 合成在效會員拒絕、撤回、過期或接受後，M01、M02、M10、M12、M14 快照、訂閱紀錄／請求與事件不變。夾帶接受資訊直接 POST 既有申辦回 422 | A 的 `quote_outcomes_leave_*` 及 B。使用行程內 TestClient、合成儲存庫，無實際契約變更 |
| 6 對客隔離 | `customer_preview` 逐欄比對完整內容，不含帶成本底線、意願推估的核決理由。改動輸出副本不影響下一次預覽 | A 的 `approved_customer_document_*`。未驗正式客戶文件 |
| 7 回歸、獨審及 CI | A、B、C 本機通過。最終文件提交後的完整 head 由 PR 及本卡 handoff 記錄 | 待 Antigravity2 同 SHA 獨審及 hosted CI，合併 SHA 另由 GitHub bus 記錄 |

## 可重跑紀錄

Python 3.12.3、pytest 9.2.0，從工作樹根目錄執行。

```bash
# A
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/pricing --tb=short
# B
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_subscriptions.py --tb=short
# C
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check 86b7a03a2329a5d78ea712f8d2390edb2cc645be...HEAD
# D
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/pricing/test_ux5_quote_versions.py -k repeated_wall_time --tb=short
```

- D 在 `8130f1a4742f4cc81b37030f1d150b5de369b1e2` 的程式與測試上 1 失敗，退出 1。修正 `4c3c1e0e40bbf7212dd2c02725c2c9f58c140fde` 後 1 通過，退出 0。兩次皆 47 未選。
- 同一修正版本執行 A 共 85 通過（報價 48、既有評估 37），B 共 5 通過，各 0 失敗、0 略過、退出 0。兩組各有一則 Starlette TestClient 使用 httpx 的棄用警告。窄測不重複加總。
- C 各退出 0。契約檢查涵蓋 14 模組、240 操作、407 schema、64 事件、447 正例與 475 反例。公開倉庫定向檢查及空白檢查通過。
