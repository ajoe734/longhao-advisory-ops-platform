# UX5-MEMBER-DEV-11｜修正 G5：資料過期後，主管看得到過期的來源與時點

接回 [UX5-MEMBER](../../../project/ux-v5-workpackets/UX5-MEMBER.md) 的 UX5-MEMBER-W02、UC-09-B 步驟 1。缺口原文在 [UX5-MEMBER-DEV-10 的缺口表](ux5-member-subflow-behavior.md)。母卡、原候選與外部驗收都沒有變動。

## 七項需修改的重跑結果

版本：`origin/dev@e00cba932ce4ab94b0f447d6cc9e3358052622b9`，產品程式未修改。七項共 8 例，都停在 `SpecGap`，退出碼 1。

```bash
PYTHONPATH=.:apps/api/src python3 -m pytest -p no:cacheprovider -q --runxfail \
  tests/modules/member_portfolio/test_ux5_member_subflow_behavior.py \
  -k "reference_belongs or advisor_still_sees or which_source_expired or marked_without or fresh_data_that or snapshot_behind or original_figure"
```

| 編號 | 主線實際輸出 | 能否在核准檔案內完整修正 |
|---|---|---|
| G2 | 200，兩位會員共用 `synthetic-member-agent-01` | 否。兩個工作區同時綁定時，只有資料庫的唯一限制擋得住，須改 migration 與 `postgres_repository.py` |
| G4 | 404 `MEMBER_WORKSPACE_NOT_FOUND` | 可以。只開放頁面仍不會顯示過期的是哪份資料，因此排在 G5 之後 |
| **G5** | `source_stale`，`portfolio` 為空，`source_history` 為空 | **可以，本卡選定** |
| G7（兩例） | `source_block` 為空，案件為 `opened` 與 `handed_off` | 否。須改 `decision/service.py` |
| G19 | 損益 -600，差額與原版都為空 | 後端可以，但 S10.2 要並列原版，仍須改 `apps/admin` 的型別與畫面 |
| G22 | `authorization_required`，`portfolio` 與 `source_history` 為空 | 否。來源介面只能以快照編號查詢，新增查詢要改 `synthetic.py` 與正式來源 |
| G23 | `member_binding` 沒有快照編號 | 否。須改 `decision/member_portfolio.py` 與共用契約 |

## 選擇 G5 的理由

- 七項中沒有「撤回後仍使用資料」或「自述當成成交」。與來源過期直接相關的是 G4、G5、G7。
- 主管是唯一能更換來源的角色，但過期後看不到要換的是哪一份。修正後可在同一頁核對並更換。
- 回應欄位與 `api/openapi.yaml` 不變。現有畫面已會顯示 `portfolio` 的資料時點與來源效期，不必修改 `apps/admin`。
