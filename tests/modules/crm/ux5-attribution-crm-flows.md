# UX5-ATTRIBUTION-DEV-16｜UC-12 CRM 驗證紀錄

分支 `codex2/ux5-attribution-dev-16`。基準 `b922c77ee17be4fad2eca39dbaf1cd60c9a6e480`，含 #619 `9cc5ed18339f9aa83b88870c3c6de70a6c8fb5a6`。事件、沖回、退稿先落在 6eb191db，服務與測試續於 a370fa99，轉交驗證與補測至 `f5ca4727fa80b4860eba7eb0357b744ce3261dd2`。後續 7b5979b8 僅加契約提案，`134b11cde3f773319d1459b01c23a1e1e10d0863` 僅補兩個測試。這些都是開發紀錄，未鎖交審候選。

由 [UX5-ATTRIBUTION 工作包](../../../project/ux-v5-workpackets/UX5-ATTRIBUTION.md) 第 4 節接回 UC-12-A 至 F、S12.1 至 S12.4。母卡保留正式契約、畫面、跨模組 E2E、operational_acceptance_sha 與 ux_v5_acceptance_report。未修改母卡、M11、分析、佣金、財會、共用契約或正式 migration。服務層增量詳見[契約提案](../../../database/proposals/ux-v5/attribution/crm-attribution-contract.md)。合成供應者與行程內 TestClient 只證明本機組合行為。

## 基準重現方法

使用 git archive b922c77e 在暫存目錄解出完整基準。取 [DEV-13 末段 Python](../ownership_pool/ux5-attribution-subflow-behavior.md) 為 test_crm_gaps.py。依 #619 調整 fixture，從同一測試模組匯入 WINDOWS，G17a、G19 的 settings 展開 **WINDOWS，G19 退回加 reason="修訂"，G07 改用 next_step_due_at，G07、G09 同時帶 channel="phone" 與 contacted_at=iso(now())。重現命令如下，使用 Python 3.12 與專案虛擬環境。

```sh
export PYTHONPATH=apps/api/src:.
python -c 'import yaml,pytest,sys; yaml.SafeLoader=yaml.CSafeLoader;sys.exit(pytest.main(sys.argv[1:]))' -q --tb=short -p no:cacheprovider test_crm_gaps.py -k 'g0 or g10 or g11 or g14 or g17 or g18 or g19 or g20 or g24 or g26'
```

退出 1，19 failed、2 passed、8 deselected。通過的是 G03b、G07。G07 的約定日期已由 #619 處理，G03b 見 [DEV-15 §1](../ownership_pool/ux5-pool-policy-lifecycle.md)。其他失敗的實際結果逐項列於下表。G02、G05、G18 依現有命令與報表分開驗證，未引入第二條更正路徑。

## 修正與驗證對照

表中服務檔均在 apps/api/src/modules/crm。O 為 test_ux5_opportunity_flows.py，A 為 test_ux5_attribution_crm_flows.py，W 為 test_crm_contract_worker_http.py。可用小寫編號搭配 pytest -k 篩選。O 的 _guarded 對轉交、更正、派案、未接通、承諾、規則命令核對越權、版本、異租戶、拒絕後業務狀態與 outbox 不變、同鍵重送。失敗稽核另存。新增商機無既有版次。

| 缺口 | 基準觸發與結果 | 修正位置與本機檢查 |
| --- | --- | --- |
| G01 | 預覽無人員 | ux_sources.list_source 顯示分群承接與預計新增，O g01 不寫入 |
| G02 | 改待辦承辦回 409 source_assignment_fixed | change_source_case 新增 transfer，O g02 檢查原指派、績效、待辦、舊承辦拒絕、空理由拒絕。原待辦命令不作轉交 |
| G03 | 離職仍分到一案，原案回 409。補登已回 202 | synthetic_sources.assignees、service._authorize_opportunity_owner 查 M11，A g03a 零派案且 403，g03b 保留 202 |
| G04 | capacity 回 422 | generate_source 只派 1+2，O g04 餘三筆下次取回，再跑零新增 |
| G05 | 獨立更正路徑 404 | change_source_case 沿用 reclassify，O g05 原分母 1、更正後 0、歷史 1 |
| G06 | M01 已改乙，CRM 仍甲 | workers/tasks/crm/consumer.py、service.record_ownership_assignment_changed 比對區間與指派，A g06、W assignment_close_after_successor_and_redelivery 驗晚到重送 |
| G07 | 調整日期欄位後 200 | O contact_results_carry_their_own_facts 覆蓋漏填、過期及改約，未另建流程 |
| G08 | 承諾送審 422 | service.record_sales_activity、domain.SalesActivity，O g08 待審、需重新同意、不得推薦或列促成。審核角色待核定 |
| G09 | 三次未接通無計數 | ux_sources._source_case，O g09 計三次，上限及冷卻期留空 |
| G10、G11 | 同事面談、虛構交易均核准 200 | service.decide_conversion、synthetic_sources.transaction_at，A g10 回 422、g11 回 409，W 使用合成交易埠。交易缺資料不可核准 |
| G14 | 終止再退 500 後 reversed、無促成人、成功 0 | reverse_conversion_for_refund 保留原決定，_source_case 與 _kpi 分列調整。A g14 原促成人、成功 1、淨 0，W 驗沖回事件。底層 reversed 保留給分析 |
| G17 | 假設 422，試算無範例 | change_source_rule、_simulate，O g17 保存假設及判斷差異，不自動判定誤判 |
| G18 | 規則與活動同變僅見空比較 | _comparison_limits，A g18 主管看 multiple_changes，禁止直接歸因，行銷不見明細 |
| G19 | 退回遠期草稿後近期修正 422 | change_source_rule，A g19 可訂明日，O g19 核准中和已核准仍限制 |
| G20 | 停止 422，仍可派 201 | change_source_rule、generate_source，O g20 停派後拒絕新增，舊案不變 |
| G24 | 客訴未結認領、開案、聯絡均 201 | service._check_complaint、_require_outreach，O g24 已投影高優先客訴阻擋開案及既有案聯絡，解除可重試。M13 至 M11 正式限制來源仍由 UX5-SERVICE 接回 |
| G26 | 帶來源 422，兩人皆可開案 | service.create_opportunity、synthetic_sources.current_claim，A g26 驗收據、敗方、偽造及重複開案，O g26 驗租戶、角色及重送 |

G12、G13 由 UX5-BONUS 接回，G15、G16 由 UX5-KPI 接回，G21–G23、G25 見 DEV-15，G27 由 UX5-LEDGER 接回。未授予正式審核權、啟用未核定冷卻與上限，亦未執行外部操作或瀏覽器驗收。
