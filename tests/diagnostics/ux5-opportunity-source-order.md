# UC-11-D 同一契約的續約與年度回顧

**實測兩種順序都遺失年度回顧。** 先到的來源取得唯一一筆 `renewal` 與業務指派，後到的被判成 `duplicate_open_opportunity`。四次原鍵重播都沒有增件。重播保留了錯誤的首次結果。

此為 `UX5-OPPORTUNITY-DEV` 的可重跑反例，接回 [UX5-OPPORTUNITY-W02](../../project/ux-v5-workpackets/UX5-OPPORTUNITY.md#L46)（[UXG-08](../../project/reviews/2026-12-15-ux5/gap-register.md#L14)）。本卡只增加[診斷程式](ux5-opportunity-source-order.py)與本報告。產品行為、原卡候選、QA、UAT、契約、事件、migration 及正式設定均未變更。

## 版本與重跑

- 產品基準及分支起點為 `c80cd53d85c7afd5c504877590446c9b415e410b`（`origin/dev`）。
- 下表實跑於 `897971bff0ec5822d9a15f1f54ffaa5df7c22b93`。程式 SHA-256 為 `f5744970a74ee8508684e62e7256db01001339cedaef49d00f0bebe0b52e7b48`。
- **候選 SHA** 以 `codex/ux5-opportunity-dev` 的交審 PR 本文「候選實跑」及兩份 JSON 的 `git_head` 為準。報告隨候選一起提交，在該 checkout 用下列第一行取得完整 SHA。程式提交與合併提交均不能代替交審紀錄。

在 repo 根目錄、已安裝 `requirements-dev.txt` 和 `apps/api` 的 Python 3.12 環境逐條執行。第二行會因目前產品缺陷退出 1，請保留其退出碼。

```bash
git rev-parse HEAD
python3 -B tests/diagnostics/ux5-opportunity-source-order.py
python3 -B tests/diagnostics/ux5-opportunity-source-order.py --control
env -u LONGHAO_M10_STATE_PATH LONGHAO_DECISION_SQLITE_PATH=:memory: PYTHONPATH=apps/api/src:. python3 -B -m pytest -q -p no:cacheprovider qa/test_ux_v4_crm.py qa/test_ux_v4_service.py tests/modules/crm --tb=short
```

標準輸出是 JSON，`runs[].steps[]` 逐次保存 `request`、`receipt`、`idempotency_replayed`、`readback`、`delta` 和 `issues`。錯誤摘要寫到標準錯誤。退出 0 代表所選模式通過，1 代表行為不符，2 代表診斷無法完整取證。商機及服務案 ID、時間、回應摘要會隨執行改變，僅比較同一輪內的原件與重播。

## 輸入與觀測點

沿用 [UX4 CRM 的標準會員情境](../../qa/test_ux_v4_crm.py#L354)。每個順序各建一個 `PlatformRuntime`、`create_app`、`TestClient` 及 `Seeder`。外部提供者皆為合成替身，M10、M05 不沿用磁碟狀態。僅在建約期間固定 M01、M02 的測試 UUID 序列與 `STANDARD_ADVISORY`，以 HTTP 確認有效契約與唯一有效權益。兩組使用同一合成客戶 `f24ddcf8-ff72-54ca-8482-2b5fb6a6cfb8`、契約 `bca0c462-901e-5aa3-89df-ce31a182ff79` 和權益 `11b62193-c305-51eb-b3ec-6fb2315c4db2`（v2）。

[合成來源](../../apps/api/src/modules/crm/synthetic_sources.py#L74) 以該權益產生 S05（到期前 45 日）及 S06（前 30 日）。每組 M10 時鐘固定在到期前 20 日，核對兩訊號都已到期且客戶、契約和權益相符。窗口只供測試，正式政策仍為 TBD。

1. 合成 `sales-supervisor` 依 [SourceWorkbench](../../apps/admin/src/features/crm/SourceWorkbench.tsx#L165) 讀 `GET /api/v1/crm/sources/{source}` 的生效規則與訊號，再 `POST` 同路徑的 `/generations`。S05 為 `renewable_contract / renewal_contact`，S06 為 `annual_review_due / service_review`。兩者規則號與 revision 均為 1，`If-Match: "1"`，原始本文 `{"number":1}` 的 SHA-256 為 `3d6a916e86efba9105154ea95dda8d8da47df173d931c23e7a346c7babd81a3e`。這是 HTTP 本文摘要，M10 另把路徑來源納入內部指紋。
2. 基線、每次首次送出及緊接的原鍵重播都跑合成 `world.tick()`，再以正式 HTTP 讀回兩來源決策及 `/cohorts`、`/crm/opportunities` 與各筆 `/source-case`。比對來源、owner、商機 ID、契約和權益。以 `service-supervisor` 查 `/service-cases?queue=advisory`，只認同客戶同契約的 `annual_review` 待辦，另查該案 `/fulfillments` 排除偽完成。這是[現有 UC-14 可查服務案](../../qa/test_ux_v4_service.py#L88)，尚無獨立的年度義務清單 API。
3. 以 `commission-operator` 查 `/commissions/entries`。另唯讀檢查 M10 指派、批次、收據、轉換與 outbox，M12 試算及撥款批次，M13 案件與對客發送，M14 付款與退款。建約前置作業經假金流產生一筆合成付款，故從建約後的基線比較增量。未聯絡真實客戶或操作真實金流。

## 逐筆證據

下表以每筆命令前的狀態為基準。每列含首次送出與一次相同身分、鍵、本文及版本的重播。「指派」分列 S05／S06。最後一欄為重播的商機／年度案／總指派增量。

| 順序 | Idempotency-Key | 首次讀回 | 商機 | 年度案 | 指派 | 重播 |
|---|---|---|---:|---:|---|---|
| A 先續約 | `ux5-S05-S06-S05` | S05 assigned，open renewal | +1 | 0 | +1／0 | 0／0／0 |
| A 後回顧 | `ux5-S05-S06-S06` | S06 duplicate_open_opportunity | 0 | 0 | 0／0 | 0／0／0 |
| B 先回顧 | `ux5-S06-S05-S06` | S06 assigned，open renewal | +1 | 0 | 0／+1 | 0／0／0 |
| B 後續約 | `ux5-S06-S05-S05` | S05 duplicate_open_opportunity | 0 | 0 | 0／0 | 0／0／0 |
| 對照先續約 | `ux5-S05-M13-S05` | S05 assigned，open renewal | +1 | 0 | +1／0 | 0／0／0 |
| 對照另建回顧 | `ux5-S05-M13-M13` | M13 annual_review，new，未指派，履約紀錄 0 | 0 | +1 | 0／0 | 0／0／0 |

A 的商機 `78905453-e01b-4543-8b43-a0e2ba5d8d20` 屬 S05，B 的 `8cd4eed0-4d47-4a0f-b247-0c4cb17b8f94` 卻屬 S06。兩者 owner 均為合成業務 `3c4e11d4-71ff-5c5f-be11-d4133354d779`。對照才由 `service-agent` 直接 `POST /api/v1/service-cases`，讀回獨立案 `de0a6e5d-49a7-4001-9f1f-c6018f1feaec`。對照未呼叫 S06，不給來源分流驗收信用。

| 驗收／觸發 | 正式依據及診斷位置 | 實跑結果與限制 |
|---|---|---|
| 同契約兩序及目的分離 | [UC-11-D](../../project/ux-v5-workpackets/UX5-OPPORTUNITY.md#L224)、`scenario`、`command`、`check_effects` | 預設模式 2 組、8 POST、8 次命令後讀回，3 次首次命令不符（A 後、B 先、B 後），退出 1。未修產品。 |
| 原鍵重播及兩種工作 | [M10 _run_command](../../apps/api/src/modules/crm/service.py#L1213)、`readback`、`run` | 嚴格模式 4/4 重播 HTTP 201、ETag `"1"`、重播標記由 false 轉 true，本文摘要及讀回不變。無新增批次、收據或 outbox。 |
| 可成功對照 | [M13 _run_command](../../apps/api/src/modules/service_cases/service.py#L1326)、`--control` | 1 組、4 POST、4 次命令後讀回，退出 0。2/2 重播為 201，本文與狀態相同。M13 直接建案首次有 ETag，重播沒有 aggregate version，故記錄缺值，未認證 M13 重播 ETag 一致。 |
| 成交、獎金及聯絡 | [M10 _source_case](../../apps/api/src/modules/crm/ux_sources.py#L382)、`readback`、`check_effects` | 全部 12 次讀回的成交、成交事件、獎金明細、試算、撥款、對客發送、付款及退款增量為 0。無促成人或獎金受領人，accepted／paid／active 均 false。未執行真實財會結算。 |
| 既有回歸 | 上列 pytest，含來源越權、撤銷同意、錯版與雙佇列 | 81 passed、0 failed、0 skipped、2 項套件棄用警告，退出 0。舊 CRM 案例仍斷言 S06 被排重，無法證明 v5 合格。 |
| 同一候選獨審及完整 CI | 交審 PR、Claude2、GitHub Actions `ci.yml` | 以候選 SHA 對應的 reviewer 與兩個 CI job 結論為準。CI 預設不執行此獨立診斷，須另讀上述退出碼。未自行核准。 |

## 母卡修正邊界

[來源對照表](../../apps/api/src/modules/crm/source_policy.py#L20) 將 S06 映為 `renewal`。[generate_source](../../apps/api/src/modules/crm/ux_sources.py#L148) 對合格來源一律走 [_assign](../../apps/api/src/modules/crm/ux_sources.py#L536)，而 [_unclosed_target](../../apps/api/src/modules/crm/ux_sources.py#L526) 按同客戶與目標服務排重，於是先到者佔用商機。

由原卡 W02 在共享服務分流，S06 依契約義務進 UC-14／S14.1，S05 獨立進 UC-13。只有另有明確新需求才另記商機。修正後重跑兩序，均應只留一筆 S05 續約、一份未完成年度義務、零 S06 業務指派及零成交獎金，重播不增件。若履約權威入口有變，須同步更新讀回與原 QA 斷言。沿原卡追蹤同一根因。

本卡未驗瀏覽器或畫面、拒絕續約、契約期限衝突、回顧改約、跨程序重啟、併發、正式 PostgreSQL 資料歸屬、外部接線或合併後 UAT。母卡的 `operational_acceptance_sha` 和 `ux_v5_acceptance_report` 均保留。
