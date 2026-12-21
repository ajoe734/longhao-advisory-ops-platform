# UC-11-D 年度回顧分流與交接證據

UX5-OPPORTUNITY-DEV-2 對應 BUS-20-01、UXG-08、UX5-OPPORTUNITY-W02。
依據為 [PR #323 的修正計畫](https://github.com/ajoe734/longhao-advisory-ops-platform/blob/260042368d5d516d5e514089d90e923645e75b72/project/reviews/2026-12-20-ux5/correction-plan.json)、同版 supervisor-handoff 與 e2e-acceptance 的 E2E-03。
母卡 UC-11-A 至 F、E2E-03/04、畫面及 KPI 驗收均保留。

基準 `8b5056e836665094cd57529adbe88b3df2d575e4` 包含 `954469b09d53b1d740a3595bbde144d49e68a996`。
與 #189 反例 `d0fbb4aeed51b87c3357f54eef3190107aad83c9` 比對，原診斷、source_policy、ux_sources、synthetic_sources 無差異。
產品碼版本 `ed9db794b8f7fb56e76fdd55db1b4dc7babd6902`，QA 查詢時間修正 `fab07168467140a1d3ff546adbe9418c61c6e281`。
最後文件提交的完整 SHA 以 PR head 和 handoff 的 CANDIDATE_SHA 核對，獨審、CI、merge、合併後驗收待 lifecycle 收錄。

## 正式入口與資料歸屬

* S11.1 由 sales_supervisor 查 GET /api/v1/crm/sources/S06，再以規則 number、If-Match 與 Idempotency-Key 送 POST /api/v1/crm/sources/S06/generations。http.py 的 generate_crm_source 沿用 ux_sources.py 的 SourceCrmService.generate_source。預覽與規則模擬只讀，S06 在 offer、行銷同意、業務名單與商機去重之前分流。source_policy.py 保存原始事件、契約、服務列、權益、義務版本、週期和期限。S05 照常獨立去重。
* synthetic_sources.py 的合成條款限定 STANDARD_ADVISORY 與 GUIDED_ADVISORY，假設一期一年度、到期前 30 天及義務版 1。這些值只供 fixture 使用。正式 M02 須供應獨立的契約義務、週期、版本與事件，不得以方案或權益反推。正式服務身分及權限映射待 steward。
* [M13 #356](https://github.com/ajoe734/longhao-advisory-ops-platform/pull/356) 的 receive_annual_review_due 接受 service principal、annual_review:ingest、原 event_id、contract_id、obligation_id、cycle_id、due_at 與 expected_version。以租戶、契約、義務、週期唯一化。合成 adapter 共用 M13 repository，隔離測試時鐘與 lookup，沒有手動開案備援。S14.1 由 service-supervisor 在 GET /api/v1/service-cases?queue=advisory 追原案。M10 驗回條 event、義務、週期、來源版本、case_id、案件版及初始日期格式，保留於 source_decisions[(tenant, signal_id)].annual_receipt。annual_review_received 僅指 M13 收件，履約由 M13 另記。
* 缺介面、逾時或收據不符時，201 僅表示 M10 批次已記錄。GET 原來源 decisions 可查 annual_review_pending，未分類舊案顯示 annual_review_unclassified。repository.py 恢復 SQLite 時不補造這兩類終局收據。原鍵重播回原批次，查明後用新批次鍵重試相同原事件，M13 鍵固定為 annual-{event_id}。M10 保留 generation、audit、outbox 及命令回應，M13 獨立提交，沒有跨庫原子交易。缺義務、錯版或日期矛盾需 M02 校正後送新事件，同 ID 改內容拒絕。
* S11.2 舊 S06 案在 service.py 與 ux_sources.py 保留可查，停用銷售操作、成交核准及 cohort。新 S05/S07 可由受信任來源提供 annual_event_id，核同租戶、客戶、契約、權益、事件先後與收件，再獨立核銷售資格。公開 CrmSourceCandidate 沿用 reason，沒有擴增欄位。M13 案號與關聯查詢投影待 API steward。crm.source_generation_recorded v1 的 excluded_count 代表未分派數，KPI 不得將 S06 批次算入銷售漏斗。無公開契約、event schema、RBAC、正式 migration 或 UI 變更。

## 驗證

本機僅用合成資料及行程內 TestClient。以下命令從 repo 根執行，pytest 使用 PYTHONPATH=.:apps/api/src。未啟動服務、瀏覽器、PG 或外部供應者。

| 觸發與版本 | 命令與結果 | 原件及副作用 |
|---|---|---|
| #189 基準重現 | python3 tests/diagnostics/ux5-opportunity-source-order.py 退出 1，8 POST 有 3 步失敗 | S05 先來擋掉 S06，反序 S06 占用唯一 renewal 並擋 S05。兩序皆無年度案 |
| ed9db794 單獨搭配基準 M13 | 同命令退出 1，8 POST 有 2 步失敗。加 --control 退出 0，4 POST 零失敗 | 兩序各一筆 S05、零 S06 指派，缺 #356 使年度案 0、終局來源收據 1。直接 M13 對照可開案 |
| ed9db794 加 #356 | 以下隔離命令退出 0，8 POST 零失敗 | 兩序各 1 商機、1 S05 指派、0 S06 指派、2 批次、2 收據、3 CRM outbox、1 服務案、1 服務 outbox。advisory / new / v1，履約 0。成交、佣金、通知、付款與退款增量全為 0，原鍵重播無變動 |
| 契約案號查回 | #356 組合 QA 在 ed9db794 失敗 1，未傳 as_of 時讀到合成開案前的佇列。fab07168 同命令退出 0，1 passed、6 deselected | qa/test_ux_v4_crm.py 以相同時點核對服務列及原案 ID，保留 S05 重播 |
| M10 正反例 | python3 -m pytest -q tests/modules/crm/test_ux5_annual_obligation.py 退出 0，7 passed | test_order_replay_and_new_demand 兩序及獨立需求，test_pending_survives_feed_rotation_and_restart 三種未知回應與 SQLite 重啟，test_denials_and_original_event_version 驗拒權、錯版、缺義務、日期、租戶與事件衝突，test_historical_sales_record_is_read_only_and_does_not_block_renewal 驗舊案 |
| 515a1652a448b91c4732ffea113d7c660213acd6 回歸 | python3 -m pytest -q qa/test_ux_v4_crm.py qa/test_ux_v4_service.py tests/modules/crm tests/modules/service_cases 退出 0，326 passed | 中途版本，後續增補關聯、歷史唯讀、重試與 QA |
| ed9db794 CRM 回歸 | python3 -m pytest -q qa/test_ux_v4_crm.py tests/modules/crm 退出 0，84 passed | 最後產品碼。後續只修正 #356 分支測試查詢時間及文件 |
| #356 服務專測 | 以下年度案 pytest 退出 0，14 passed | M13 正式命令獨立驗未回、改期、履約、成本、原件更正、逾時、並行去重。未串成單一從 S06 至完成的瀏覽器流程 |

隔離組合只在暫存目錄匯入 #356 的 M13，保留本分支所有 M10 與原診斷。執行方式如下。

```bash
tmp=$(mktemp -d)
git archive a9a6b8308103268ce9d39694eed8f72e929a27b0 apps/api/src/modules/service_cases tests/modules/service_cases events | tar -x -C "$tmp"
printf "import modules\nmodules.__path__.insert(0, '%s/apps/api/src/modules')\n" "$tmp" > "$tmp/sitecustomize.py"
export PYTHONPATH="$tmp:.:apps/api/src"
python3 tests/diagnostics/ux5-opportunity-source-order.py
python3 -m pytest -q qa/test_ux_v4_crm.py -k standard_upgrade_renewal
python3 -m pytest -q "$tmp/tests/modules/service_cases/test_ux5_annual_review.py"
```

## 歷史分類與回填提案

1. 依 tenant、source=S06、signal_id 匯出原決策、規則版、批次、商機、分派與轉換參照。比對 M02 契約、客戶、服務列、權益及義務週期。分類為僅被排除、誤派未成交、已成交或涉及財務、資料不足。保留原始快照及分類理由。
2. M02 與 M13 核對唯一義務及原案。已存在者建立對照，缺案且仍有效者由權威來源送獨立事件。無義務不補案。多候選、舊手動案、逾期、矛盾或無法證明原件者交契約營運與客服覆核，不回填虛構完成日。
3. 另有合格需求才以新事件連原件。已成交、已付或已計獎者保留原交易、收入、佣金及 audit，由財務與歸因覆核逐案裁定後另走核准調整。禁止刪除、覆寫或自動沖回。
4. 由 data steward 核可對照表與租戶隔離後先 dry run，比對分類總數、重鍵、缺漏與財務前後差額。以原事件及義務鍵冪等補登，保存批次、操作者及前後摘要。回退時停用該批對照並依原件重核。本次未執行生產回填。
