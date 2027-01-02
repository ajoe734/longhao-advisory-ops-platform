# UC-12 正式契約整合增量（待共用檔交接）

UX5-ATTRIBUTION 的 M10、M11 服務與 HTTP 入口已依下列增量實作。`api/build_contracts.py`、`api/openapi.yaml`、`api/operation-catalog.json`、`config/rbac-matrix.csv` 於 2027-01-02 仍由 UX5-DELIVERY-DEV-21（PR #798，候選 43508163）持有寫入範圍，本卡未修改，也未執行產生器。**以下內容尚未產生、尚未驗證，不得視為已發布契約。** 交接後以當時的 dev 為基準套用並重新產生，再執行 parity、`validate_contracts.py`、`validate_docs.py` 與 HTTP 回應對照。

本檔取代 [crm-attribution-contract.md](crm-attribution-contract.md) 的「現行公開邊界」一節。M10 已移除 `attribution_preview()`，HTTP 直接回傳該節原先隔離的欄位，因此契約整合前本分支不可交審或合併。

## 新增與變更的操作

| 操作 | 角色 | 用途與限制 |
| --- | --- | --- |
| GET /crm/opportunities/{opportunity_id}/conversion-context | sales、sales_supervisor | 列出可引用的正式交易與事前活動、各方主張、退款、獎金進度。未成立交易附缺少的條件。獎金金額只在 M12 |
| POST /crm/conversions/{conversion_id}/evidence-requests | sales_supervisor | 指明 1–10 項缺件退回補證。爭議維持凍結。申請者不得處理 |
| POST /crm/activities/{activity_id}/promise-review | sales、sales_supervisor | return、approve 由非本人主管，correct、consent 由承辦。法遵審核窗口未核定，指定法遵者維持待審 |
| GET /crm/customers/{customer_id}/redevelopment | sales、sales_supervisor | 聯絡依據、中性限制、既有機會。他人案件只計數 |
| POST /ownership/pool-evaluations | 增加 sales_supervisor | 主管可預演。正式回收須指名客戶，且政策已核定並於基準時點有效。全體掃描仍限 ownership_service |

新增欄位均為選填，因為先前保存的收據沒有這些欄位。事件契約、資料表與 migration 不變。

## 產生器：既有內容的修改

- `evaluate_company_pool` 的 roles 改為 `ownership_service,sales_supervisor`，auth 改為 `staff_or_service`。
- `CRM_CLASSIFICATION` 增加 `confirmed_duplicate`。
- `CRM_CASE_ACTION` 增加 `transfer`、`request_correction`、`reject_correction`。
- `CrmSourceView.allowed_actions` 增加 `stop`。
- `CrmSourceRuleCommand` 增加 `obj({'action':enum('stop'),'number':POS,'reason':string(maxlen=500)},['action','number'])`。
- `CrmSourceCaseCommand` 的 reclassify 分支改為 `enum('reclassify','request_correction')`，另加 `{action: reject_correction, reason}` 與 `{action: transfer, owner_id, reason}`。

## 產生器：新增段落

置於「UX4-COMPLIANCE: M14's operational control surface」註解之前。

```python
# UX5-ATTRIBUTION: UC-12 assignment, attribution, cohort and company-list facts.
# Receipts stored before this release do not carry these fields, so none of them is required.
def extend(n,f): S[n]['properties'].update(f)
CRM_NOTE = string(maxlen=500)
extend('OpportunityCreate',{'source_pool_entry_id':U})
extend('Opportunity',{'source_pool_entry_id':nullable(U),'claim_assignment_id':nullable(U)})
CRM_PROMISE_STATE = enum('pending','returned','approved','consented')
extend('SalesActivityCreate',{'promise_review':enum('supervisor','compliance')})
extend('SalesActivity',{'promise_review':enum('supervisor','compliance'),'review_state':CRM_PROMISE_STATE,
    'review_role':enum('sales_supervisor','TBD'),'renewed_consent_required':B,
    'promise_steps':arr(obj({'state':CRM_PROMISE_STATE,'actor_id':U,'at':T,'content':string(maxlen=2000),'note':string(maxlen=2000),
        'consent_evidence_id':U},['state','actor_id','at']),0,1000)})
S['SalesPromiseReview']={'oneOf':[
    obj({'action':enum('return'),'note':string(maxlen=2000)}),
    obj({'action':enum('approve','correct'),'content':string(maxlen=2000)}),
    obj({'action':enum('consent'),'consent_evidence_id':U}),
]}
extend('Conversion',{'evidence_request':obj({'missing':arr(string(maxlen=200),1,10),'requested_by':U,'requested_at':T,
    'answered_at':nullable(T),'answered_by':nullable(U)})})
add('ConversionEvidenceRequest',{'missing':arr(string(maxlen=200),1,10)})
add('CrmTransaction',{'application_id':U,'contract_id':U,'finance_transaction_ref':nullable(U),'service_code':string(maxlen=80),
    'amount':nullable(ref('Money')),'paid_at':nullable(T),'effective_at':nullable(T),'established':B,'blockers':arr(CRM_REASON,0,10),
    'conversion_id':nullable(U)},d='同客戶、同服務的正式交易。established 為 false 時列出尚缺的成立條件，不能提出歸因。')
add('ConversionContext',{'opportunity':ref('Opportunity'),'as_of':T,'transactions_state':enum('ready','unavailable'),
    'transactions':arr(ref('CrmTransaction')),'activities':arr(ref('SalesActivity'),0,100000),'conversion':nullable(ref('Conversion')),
    'claims':arr(obj({'salesperson_id':U,'activity_ids':arr(U,1,50),'claimed_at':T,'reason_code':string(maxlen=80)}),0,1000),
    'maintenance_owner_id':nullable(U),'facilitator_id':nullable(U),
    'refunds':arr(obj({'refund_id':U,'state':CRM_REASON,'confirmed_at':nullable(T),'amount':ref('Money')}),0,1000),
    'commission':obj({'state':enum('none','calculated','approved','paid','adjusted'),'recipient_ids':arr(U,0,10)}),
    'commission_policy_state':enum('TBD'),'review_block':nullable(CRM_REASON)},
    d='成交歸屬所需的正式交易、事前活動、各方主張、退款與獎金進度。獎金金額只在 M12 提供。')
add('CustomerRedevelopment',{'customer_id':U,'as_of':T,'contact_basis':enum('available','missing'),
    'contactable_services':arr(string(maxlen=80),0,20),'claimed_by':nullable(U),'pool_entry_id':nullable(U),
    'opportunities':arr(obj({'id':U,'type':string(maxlen=80),'service_code':string(maxlen=80),'state':string(maxlen=80),'owner_id':nullable(U),
        'source_pool_entry_id':nullable(U)}),0,1000),
    'other_open':CRM_COUNT,'blockers':arr(CRM_REASON,0,10)},d='公司名單客戶目前能否再開發。限制只回中性狀態，其他承辦的案件只計數。')
op('M10','get','/crm/opportunities/{opportunity_id}/conversion-context','get_conversion_context',None,'ConversionContext','查詢可引用的正式交易、事前活動、各方主張、退款及獎金進度','sales,sales_supervisor')
op('M10','post','/crm/conversions/{conversion_id}/evidence-requests','request_conversion_evidence','ConversionEvidenceRequest','Conversion','指明缺件並退回補證，保留原申請','sales_supervisor',cas=True)
op('M10','post','/crm/activities/{activity_id}/promise-review','review_sales_promise','SalesPromiseReview','SalesActivity','退回、核定或更正超出服務範圍的承諾，並登錄客戶重新同意','sales,sales_supervisor',cas=True,
   description='If-Match 使用所屬業務機會的版本。法遵審核窗口尚未核定，指定法遵的承諾維持待審。')
op('M10','get','/crm/customers/{customer_id}/redevelopment','get_customer_redevelopment',None,'CustomerRedevelopment','查詢公司名單客戶的聯絡依據、限制及既有機會','sales,sales_supervisor',etag=False)
extend('CrmSourceSimulation',{'examples':arr(obj({'signal_id':U,'before':CRM_REASON,'after':CRM_REASON}),0,100000)})
extend('CrmSourceRule',{'hypothesis':nullable(CRM_NOTE),'stop':nullable(obj({'reason':CRM_NOTE,'actor_id':U,'at':T}))})
S['CrmSourceRuleCommand']['oneOf'][0]['properties']['hypothesis']=CRM_NOTE
extend('CrmSourceGenerate',{'capacity':{'type':'object','additionalProperties':{'type':'integer','minimum':0,'maximum':2147483647},
    'description':'本次各業務可新增件數，鍵為業務 UUID。未列者本次不派案。'}})
extend('CrmSourceGeneration',{'pending_signal_ids':arr(U,0,100000)})
extend('CrmSourceCandidate',{'current_owner_id':nullable(U),'maintenance_owner_id':nullable(U),
    'correction_state':nullable(enum('pending','approved','rejected'))})
CRM_SEGMENTS={'type':'object','additionalProperties':CRM_COUNT}
extend('CrmSourceView',{'unavailable_owner_ids':arr(U,0,1000),'workloads':arr(obj({'owner_id':U,'open':CRM_COUNT,'segments':CRM_SEGMENTS,'proposed':CRM_COUNT,
    'proposed_segments':CRM_SEGMENTS}))})
extend('CrmSourceCase',{'original_owner_id':U,'owner_available':nullable(B),
    'transfers':arr(obj({'from':U,'to':U,'reason':CRM_NOTE,'actor_id':U,'at':T}),0,1000),'transferees':arr(U,0,1000),
    'open_work':arr(obj({'id':U,'next_action':string(maxlen=500),'due_at':T,'owner_id':nullable(U)}),0,1000),
    'correction':nullable(obj({'classification':CRM_CLASSIFICATION,'reason':CRM_NOTE,'state':enum('pending','approved','rejected'),
        'requested_by':U,'requested_at':T,'reviewed_by':nullable(U),'reviewed_at':nullable(T),'review_reason':nullable(CRM_NOTE)})),
    'contact_attempts':CRM_COUNT,'attempt_limit':nullable(POS),'attempt_cooldown_days':nullable(POS),'attempt_policy':enum('TBD'),
    'refund_adjustment':nullable(obj({'refund_id':nullable(U),'conversion_id':U,'at':T,'state':enum('reversed')}))})
for name in ('CrmSalesCohort','CrmSourceCohort'):
    extend(name,{'original_denominator':CRM_COUNT,'refund_adjustments':CRM_COUNT,'net_successes':CRM_COUNT})
extend('CrmSourceCohort',{'outcomes':arr(obj({'outcome':CRM_REASON,'count':CRM_COUNT}),0,40),'unreported_outcomes':arr(CRM_REASON,0,10),
    'cases':arr(obj({'opportunity_id':U,'owner_id':U,'outcome':CRM_REASON,
        'original_service_active':nullable(B),'mature':B}),0,100000),
    'realized':nullable(obj({'currency':S['Money']['properties']['currency'],'collected':DEC,'recognized':DEC,'refunded':DEC,
        'cost':nullable(DEC),'contribution':nullable(DEC),'cost_state':enum('unsettled'),'expected_state':enum('TBD')})),
    'matures_through':T})
CRM_COMPARED={'type':'object','additionalProperties':{'anyOf':[string(maxlen=160),POS]}}
extend('CrmSourceCohorts',{'comparison_limits':arr(obj({'baseline_number':POS,'current_number':POS,'month':CRM_PERIOD,
    'reason':enum('multiple_changes'),'direct_attribution':{'type':'boolean','const':False},'changed':arr(CRM_REASON,1,10),
    'before':CRM_COMPARED,'after':CRM_COMPARED}),0,100000)})
extend('PoolEntry',{'coverage':obj({'active':B,'ends_at':nullable(T),
        'services':arr(obj({'contract_id':U,'starts_at':T,'ends_at':T,'active':B}))}),
    'hold':nullable(enum('restricted','unverified','service_active','not_current'))})
extend('PoolEvaluationResult',{'candidates':arr(obj({'customer_id':U,'outcome':enum('eligible','ineligible','blocked','not_applicable'),
    'reason':enum('all_paid_services_lapsed','active_paid_service_present','lapse_window_not_elapsed','compliance_hold',
        'restriction_status_unknown','no_known_paid_service','unknown'),
    'all_paid_services_lapsed':nullable(B),'lapse_started_at':nullable(T)}),0,1000)})
```

## 驗收目錄

`validate_docs.py` 要求每個操作都有驗收案例。下列三案須與產生器同一提交加入 `qa/test-catalog.json`，並把 `module_case_count` 加 3。

| ID | 需求 | 操作 | 預期 |
| --- | --- | --- | --- |
| UAT-UX5-ATTRIBUTION-01 | UC-12-C | get_conversion_context、request_conversion_evidence | 未成立交易不可提出歸因。缺件與各方主張可查。補件不改原申請。申請者不得裁定 |
| UAT-UX5-ATTRIBUTION-02 | UC-12-B | review_sales_promise | 核定與重新同意前不可報價。原承諾及每次處理均保留。本人不得自審 |
| UAT-UX5-ATTRIBUTION-03 | UC-12-F | get_customer_redevelopment、create_opportunity | 限制只回中性狀態。他人案件只計數。非認領人不得開案 |
