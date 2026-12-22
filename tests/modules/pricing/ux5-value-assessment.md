# UX5-PRICING-DEV ｜ UC-13-B 固定報價內部試算

本卡只交付 [UX5-PRICING 工作包](../../../project/ux-v5-workpackets/UX5-PRICING.md) W02 中 S13.2 的情境比較。**正式入口尚未接線，母卡 UX5-PRICING 驗收未完成。** 本卡沒有前輪退修。下表按驗收項記錄首輪證據。

## 基準與接回位置

- 分支 `codex/ux5-pricing-dev`，目標 `dev`。經 `git fetch origin` 核對，實際分支基準與指定起點同為 `c80cd53d85c7afd5c504877590446c9b415e410b`。原稿 `e6860703a5c3fa1743d0031928b95c8d03653df6` 的 `docs/ux-v5-originals/package/use_cases/UC-13_Design.md` 與 [S13.2](../../../docs/ux-v5/text/S13_2.txt) 定義公式及用途限制。
- 在基準執行 `git grep -nE 'retention_probability|expected_contribution|value_assess|留存機率|S13\.2' c80cd53 -- apps/api/src apps/admin/src`，只有 `shell/workbench.tsx` 的導覽宣告。未找到可替換的評估器。僅新增 [assessment.py](../../../apps/api/src/modules/pricing/assessment.py)、[專項測試](test_ux5_value_assessment.py) 與本文件，沒有相容轉接層。
- 母卡後續唯一消費入口為原 CRM 機會的 **S13.2 內部評估**。由該頁的伺服器端處理器查驗員工角色、租戶、物件範圍與資料用途，取得同一機會的假設後呼叫 `modules.pricing.assessment.assess`。本次僅回傳記憶體快照。正式授權、來源查證、儲存、版本競爭、冪等、稽核及 outbox 仍由母卡接線。
- [Checkout](../../../apps/admin/src/features/subscriptions/Checkout.tsx) 送出原申辦。[SubscriptionCreate 與 install.authorize](../../../apps/api/src/modules/subscriptions/http.py) 依會員身分及租戶驗證，僅收方案與可選的交接、前約識別碼。[Plan.selection、Subscriptions._terms/create](../../../apps/api/src/modules/subscriptions/service.py) 仍按固定版本連 M01/M02。[AnalyticsService.economics](../../../apps/api/src/modules/analytics/service.py) 仍以已認列收入扣除實際成本。這些路徑均未引用預測。
- 未改 OpenAPI、事件、RBAC、訂閱、ProgressPanel、共用 HTTP 或 UAT。[Money、SubscriptionPlan、AnalyticsEconomics](../../../api/openapi.yaml) 及 [contract.contract / contract.contract_service](../../../database/migrations/0001_domains.sql) 不變。無資料寫入、migration 或資料回填，回退可移除這三個新增檔。未修改或呼叫外部專案。

## 試算口徑

`Scenario` 以單一幣別及服務日期半開區間 `[start, end)` 涵蓋整組費用、成本與留存機率。上下界均須相同，無換匯或期間折算。金額須為非負 Decimal，整數至多 14 位、小數至多 6 位，機率為 0 到 1。計算以獨立十進位上下文執行，精度設為 50 位，無法精確表示時會報錯。

每個 `Cost.ref` 在同一情境只准出現一次。履約成本可有不同來源的成交條件額及已加權額。接洽、共同固定成本分攤額及其餘無條件成本分列，後者不得再含已分攤部分。來源須提供同口徑的分攤額與依據，核心不重算分攤。零成本需顯式給零，欠缺成本類別、數值、機率或分攤依據時，該側貢獻與差額保持未知，`missing_inputs` 列出缺項。

```text
預期貢獻 = q × (fixed_fee − Σ on_renewal)
         − Σ already_weighted − Σ contact − Σ shared_fixed − Σ other_unconditional
差額 = 提案預期貢獻 − 保留原價預期貢獻
```

合成年度情境以 TWD 計，續約才發生的成本 200，接洽 30、分攤 15、其他 5。原價 1,000、q = 0.9 得 670。提案 1,200、q = 0.5 得 450，差額 **−220**。若以已加權的 100 取代提案的條件成本 200，仍得 450。同時另有一筆不同來源的加權成本 100 則得 350。

## 驗收證據

| 驗收項與觸發 | 正式程式、測試與觀察 | 界線 |
|---|---|---|
| 1 同期同幣及版本 | `Scenario`、`assess`。A 的 `test_reject_mixed_currency_or_different_period` 拒絕 USD/TWD 與單邊日期差異。`test_small_change_survives_low_caller_precision_and_replays_from_the_snapshot` 由兩個假設版本、資料時點及政策版本重播，差額 0.0000009 | 呼叫端須提供已對齊的明細 |
| 2 提價後貢獻下降 | `_forecast`。A 的 `test_higher_fixed_fee_can_reduce_expected_contribution` 驗得 −220。`test_contact_and_fixed_costs_survive_nonrenewal` 驗得 q = 0 時 −50、q = 1 時 950 | 僅為預測，不列已實現收入 |
| 3 不重複加權 | `Cost`、`Scenario.__post_init__`。A 的 `test_preweighted_cost_is_deducted_once_even_alongside_conditional_cost` 驗得 450、350 並拒絕同一來源跨類重複 | 假設來源負責提供穩定明細識別碼 |
| 4 缺值及 E01、E02 | `Forecast.missing_inputs`、`Assessment.customer_evidence_status`。A 的 `test_missing_*` 和 `test_renewal_unknowns_*` 驗證缺值與零有別。`test_customer_evidence_*` 驗證用途不符為 restricted，自述、pool、模型、未知均為 unknown。用途涵蓋商業評估且來源已驗證才標 eligible_source | 僅記來源資格，不收客戶實績金額、資產或 pool 報酬，不產生客戶分數。仍可用獨立服務假設比較 |
| 5 E03 政策未核定 | `Assessment.mode` 固定為 `internal_simulation`。A 同時覆蓋 TBD、草案版本及空白版本拒絕 | 版本字串不授予核決、送客或建應收權限 |
| 6 無正式業務副作用 | A 的 `test_trial_and_checkout_rejection_leave_business_records_unchanged` 用既有合成會員及有效原約。試算後及夾帶評估的申辦 POST 回 422 後，M01、M02、M10、M12、M14 repository 快照、訂閱 records/requests 與事件均無變化。B 覆蓋合法原申辦、授權、已認列貢獻及 CRM 轉換 | 無報價接受命令，新增申辦、契約、權益、收款、獎金均為 0。使用行程內 TestClient 與合成儲存庫，沒有實際外部交易 |
| 7 同候選獨審及 CI | 程式與測試 head 見下方，最終文件提交後的完整候選 SHA 記於 PR 和本卡 handoff，須與遠端分支相同 | Claude2 認證可用後獨審，同 SHA 完整 hosted CI、整合與 merge SHA 由既有流程記錄，作者未代審 |
| 8 母卡接回 | 僅覆蓋 UC-13-B 步驟 1 的用途與可信度分類、步驟 3–4 的計算及步驟 5 的試算限制 | 尚無 S13.2 畫面或正式 API。步驟 2 的需求與報價類型、拒絕處置、核定授權帶、核准、對客預覽與 S13.3／UC-04 銜接待母卡。無瀏覽器、PG、外部驗收或 UAT 通過主張 |

## 可重跑紀錄

Python 3.12.3、pytest 9.2.0。下列命令於本工作樹根目錄執行。A、B 結果分開計，前置窄測不另加總。

```bash
# A
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs tests/modules/pricing/test_ux5_value_assessment.py --tb=short
# B
PYTHONPATH=.:apps/api/src python3 -m pytest -q -rs qa/test_ux_v4_subscriptions.py qa/test_ux_v4_analytics.py qa/test_ux_v4_crm.py tests/modules/analytics/test_ux5_snapshot_consistency.py --tb=short
# C
python3 scripts/validate_contracts.py
python3 scripts/check_public_repository.py
git diff --check c80cd53d85c7afd5c504877590446c9b415e410b...HEAD
```

- 基準無同等行為可重現。先提交反例 `def6d01c868127039d63cca1dd3ea3b300dac016`，A 移除 `--tb=short` 因尚無 `modules.pricing` 而收集錯誤 1、執行 0、退出 2，未當作行為測試結果。
- `956bb0d266ced08487477b7174090637371c8b37` 加入核心後，同命令 21 通過、0 失敗、0 略過、退出 0。
- 程式與測試 head `c88e6db0af9efde8a9a46c0b6717f51e4b334a2c`。A 加 `-k 'trial_and_checkout or small_change or invalid or renewal_unknowns'` 跑新增邊界，16 通過、0 失敗、0 略過、21 未選、退出 0。
- 同一程式與測試 head 完整執行 A，37 通過、0 失敗、0 略過、退出 0，耗時 4.74 秒。B 共 39 通過、0 失敗、0 略過、退出 0，耗時 152.03 秒。兩組各有一則 Starlette TestClient 使用 httpx 的棄用警告。
- C 各退出 0。契約驗證涵蓋 14 模組、240 操作、406 schema、64 事件契約、447 正例及 475 反例。公開倉庫定向檢查及空白檢查通過。完整 CI 結果仍須由 GitHub bus 對應候選。
