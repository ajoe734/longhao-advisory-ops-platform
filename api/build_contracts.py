#!/usr/bin/env python3
"""Rebuild versioned OpenAPI/events/synthetic fixtures; no external systems are accessed."""
from pathlib import Path
import json, yaml, re, uuid
ROOT=Path(__file__).resolve().parents[1]
OPS=[]
SHA_PARAM={'type':'string','pattern':'^[a-f0-9]{64}$'}
def op(module,method,path,oid,req,res,summary,roles,auth='staff',status=200,cas=False,event=None,extra_params=None,codes=None,skip_auto_page=False,etag=True,description=None,success_description=None,response_media_types=('application/json',)):
    OPS.append(dict(module=module,method=method,path=path,operation_id=oid,request=req,response=res,summary=summary,roles=roles.split(','),auth=auth,status=status,compare_and_set=cas,emits=event,extra_params=extra_params or [],codes=codes,skip_auto_page=skip_auto_page,etag=etag,description=description,success_description=success_description,response_media_types=response_media_types))
# M01
op('M01','post','/customers','create_customer','CustomerCreate','Customer','建立或解析單一客戶主檔','cms_operator','customer',201)
op('M01','get','/customers','list_customers',None,'CustomerPage','依授權範圍查詢客戶','cms_operator,sales,service_agent')
op('M01','get','/customers/{customer_id}','get_customer',None,'Customer','取得客戶總覽及遮罩資料','cms_operator,sales,service_agent')
op('M01','post','/customers/{customer_id}/identity-links','link_external_identity','IdentityLinkRequest','ExternalIdentity','綁定已驗證外部身分','cms_operator','customer',201,True)
op('M01','post','/customer-merges','propose_customer_merge','CustomerMergeRequest','MergeCase','提出重複主檔合併覆核','cms_operator',status=201)
op('M01','post','/customer-merges/{merge_case_id}/decision','decide_customer_merge','Decision','MergeCase','由不同人覆核身分合併','cms_supervisor',cas=True)
op('M01','post','/applications','create_application','ApplicationCreate','Application','建立申辦案件，保留行銷來源','cms_operator','customer',201)
op('M01','get','/applications/{application_id}','get_application',None,'Application','取得申辦進度與允許下一動作','cms_operator','customer')
op('M01','post','/applications/{application_id}/withdrawal','withdraw_application','ReasonRequest','Application','客戶撤回申請並啟動款項處理','cms_operator','customer',cas=True)
op('M01','post','/customers/{customer_id}/consents','record_consent','ConsentRequest','Consent','新增版次化同意證據','cms_operator','customer',201,True)
op('M01','get','/customers/{customer_id}/360','get_customer_360',None,'Customer360','按權限彙整客戶 Profile、契約、訊號、服務與財務摘要','cms_operator,cms_supervisor,kyc_reviewer,suitability_reviewer,contract_operator,contract_supervisor,company_acceptor,finance_operator,finance_checker,internal_auditor,platform_admin')
op('M01','post','/webhooks/legendflow/registrations','receive_legendflow_registration','LegendFlowRegistrationIngress','LegendFlowRegistration','接收可重播的 LegendFlow 註冊、授權與附件版本，並以已驗證身分建立或解析客戶','legendflow_adapter','integration',202)
op('M01','get','/legendflow/registrations/{registration_id}','get_legendflow_registration',None,'LegendFlowRegistration','取得註冊同步狀態與不可變來源版本','cms_operator,cms_supervisor,kyc_reviewer,suitability_reviewer,internal_auditor,platform_admin')
op('M01','post','/legendflow/registrations/{registration_id}/correction-requests','request_legendflow_correction','LegendFlowCorrectionRequest','RegistrationCorrectionRequest','將資料不一致的更正要求安全回傳 LegendFlow，保留原始答案','cms_operator',status=202,cas=True)
op('M01','get','/legendflow/registrations','list_legendflow_registrations',None,'LegendFlowRegistrationSummaryPage','依目前權限列出網站註冊收件最新版本','cms_operator,cms_supervisor,kyc_reviewer,suitability_reviewer,internal_auditor,platform_admin',
   codes=[400,401,403,409,422,429,503],skip_auto_page=True,etag=False,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},
    {'in':'query','name':'state','required':False,'schema':{'type':'string','enum':['unsubmitted','sync_failed','attachment_unreadable','data_inconsistent','validated']}},
    {'in':'query','name':'review_state','required':False,'description':'人工核對進度。awaiting_correction 與 doubt_unresolved 僅對 cms_operator 出現','schema':{'type':'string','enum':['awaiting_review','recheck_required','awaiting_correction','doubt_unresolved','not_accepted','checked']}},
    {'in':'query','name':'customer_id','required':False,'schema':{'type':'string','format':'uuid'}},
    {'in':'query','name':'has_open_correction','required':False,'description':'僅 cms_operator 可用','schema':{'type':'boolean'}}])
op('M01','get','/legendflow/registrations/{registration_id}/review','get_registration_review',None,'RegistrationReviewWorkspace','取得單一收件的原答案、各版本、檢核、衝突與核對結論；每次讀取另留稽核','cms_operator,cms_supervisor,kyc_reviewer,suitability_reviewer,internal_auditor,platform_admin')
op('M01','post','/legendflow/registrations/{registration_id}/reviews','complete_registration_review','RegistrationReviewRequest','RegistrationReview','對固定收件版本記錄人工核對結論，不代表簽約、收款或開通','cms_operator,kyc_reviewer',status=201,cas=True)
op('M01','post','/legendflow/registrations/{registration_id}/sync-investigations','request_registration_sync_investigation','SyncInvestigationRequest','SyncInvestigation','引用來源事件與檔案識別轉同步調查，不向客戶索件','cms_operator',status=201,cas=True)
op('M01','post','/legendflow/sync-investigations/{investigation_id}/resolution','resolve_registration_sync_investigation','SyncInvestigationResolution','SyncInvestigation','原檔重新通過檢核，或確認源檔損壞後結束同步調查','platform_admin',cas=True)
# M02
op('M02','post','/contract-packages','create_contract_package','PackageCreate','ContractPackage','建立契約文件版本，待法遵核准','contract_operator',status=201)
op('M02','post','/contract-packages/{package_version_id}/approval','approve_contract_package','Decision','ContractPackage','核准可供簽署的固定文件包','compliance_reviewer',cas=True)
op('M02','get','/contract-packages/{package_version_id}','get_contract_package',None,'ContractPackage','取得指定契約文件與版本','contract_operator','customer')
op('M02','post','/applications/{application_id}/customer-signature','create_customer_signature','CustomerSignatureRequest','SignatureSession','客戶先簽署申辦／契約文件包','contract_operator','customer',202,True)
op('M02','get','/applications/{application_id}/customer-signature','get_customer_signature',None,'CustomerSignatureStatus','查詢原簽署事件與結果，不建立新的簽署','contract_operator,company_acceptor','customer',etag=False)
op('M02','post','/webhooks/customer-signatures','receive_customer_signature','CustomerSignatureCallback','CallbackReceipt','驗證客戶簽署完成回呼','signature_adapter','integration',202)
op('M02','get','/applications/{application_id}/company-acceptance','get_company_acceptance_review',None,'CompanyAcceptanceReview','讀取承接決定所依據的申辦版本、簽署、審查與收款引用','company_acceptor,contract_operator',
   extra_params=[{'in':'query','name':'transfer_id','schema':{'type':'string','format':'uuid'},'description':'查原案指定轉派回執，省略時顯示目前版本轉派。'}])
op('M02','post','/applications/{application_id}/company-acceptance/transfers','transfer_company_acceptance','AcceptanceTransferRequest','AcceptanceTransfer','依申辦版本轉派同租戶合格承接人，保留原決策狀態','contract_operator',cas=True,event='application.acceptance_transferred')
op('M02','post','/applications/{application_id}/company-acceptance','decide_company_acceptance','CompanyAcceptanceRequest','CompanyAcceptance','KYC、適合度與 AML clearance 完成後記錄公司承諾','company_acceptor',cas=True)
contract_changes=('create_contract_amendment','terminate_contract','record_renewal_instruction')
change_key={'type':'string','minLength':8,'maxLength':128,'pattern':'^[A-Za-z0-9._:-]+$'}
op('M02','get','/contracts/{contract_id}','get_contract',None,'Contract','查看契約成立、生效與服務期間','contract_operator','customer',
   extra_params=[
    {'in':'header','name':'X-Contract-Change-Operation','required':False,'schema':{'type':'string','enum':list(contract_changes)},'description':'契約營運查詢本人原操作時，與 X-Contract-Change-Key 一併提供。'},
    {'in':'header','name':'X-Contract-Change-Key','required':False,'schema':dict(change_key),'description':'原操作的 Idempotency-Key，須同時指定操作。查無回執時仍須保留待查。'}])
op('M02','post','/contracts/{contract_id}/amendments','create_contract_amendment','AmendmentRequest','Application','升級或變更形成新申辦與明確差額','contract_operator','customer',201,True)
op('M02','post','/contracts/{contract_id}/renewal-instructions','record_renewal_instruction','RenewalInstructionRequest','Contract',
   '依客戶原件登記本期的自動續訂授權或不續約','contract_operator',cas=True,event='contract.renewal_instruction_recorded',
   description='依契約版本核對同一期完整服務及本人原件。明示不續約時停止本期提案，保留已付權益至期末。結果未知時以原操作與原鍵查詢 get_contract。')
op('M02','post','/contracts/{contract_id}/termination','terminate_contract','TerminationRequest','Contract','記錄契約終止及退款評估','contract_operator',cas=True)
op('M02','get','/customers/{customer_id}/entitlements','list_customer_entitlements',None,'EntitlementPage','列示服務權限及有效區間','contract_operator','customer')
op('M02','post','/contracts/{contract_id}/entitlement-evaluations','evaluate_entitlements','EntitlementEvaluationRequest','EntitlementDecision','授權系統重算條件而非任意開通','entitlement_service','service',202,True)
op('M02','post','/entitlements/{entitlement_id}/suspension','suspend_entitlement','SuspensionRequest','Entitlement','有依據的服務權限暫停','contract_supervisor',cas=True)
# UX4-MEMBER uses M02's effective contract and entitlement, plus a dedicated member-owned authorization.
member_workspace_roles='member,member_portfolio_advisor,member_portfolio_supervisor'
op('M02','get','/member-portfolio-workspaces','list_member_portfolio_workspaces',None,'MemberPortfolioWorkspaceList','列出本人或授權職務可檢視的親帶工作區',member_workspace_roles,'customer',etag=False,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'}])
op('M02','get','/member-portfolio-workspaces/{contract_id}','get_member_portfolio_workspace',None,'MemberPortfolioWorkspace','親帶授權、資料時點、專屬決策與採納證據',member_workspace_roles,'customer',
   description='首次設定前工作區版本為 1。會員只查本人，顧問限有效指派，主管限本租戶親帶服務。')
op('M02','post','/member-portfolio-workspaces/{contract_id}/authorization','set_member_portfolio_authorization','MemberPortfolioAuthorizationRequest','MemberPortfolioCommandReceipt','會員更新專屬投組用途授權或撤回','member','customer',cas=True,event='member_portfolio.changed')
op('M02','post','/member-portfolio-workspaces/{contract_id}/portfolio','bind_member_portfolio_source','MemberPortfolioSourceRequest','MemberPortfolioCommandReceipt','主管關聯已驗證的會員資料來源、Agent 與指定顧問','member_portfolio_supervisor',cas=True,event='member_portfolio.changed')
op('M02','post','/member-portfolio-workspaces/{contract_id}/decisions/{decision_id}/adoption-reports','report_member_portfolio_adoption','MemberPortfolioAdoptionRequest','MemberPortfolioCommandReceipt','會員向本人已發布的專屬決策回報採納與自述執行','member','customer',cas=True,event='member_portfolio.changed')
# M03
op('M03','post','/applications/{application_id}/kyc-submissions','create_kyc_submission','KycDraftRequest','KycSubmission','簽署後建立線上 KYC 資料草稿','kyc_reviewer','customer',201,True)
op('M03','post','/kyc-submissions/{submission_id}/document-uploads','request_kyc_upload','DocumentUploadRequest','UploadTicket','取得隔離區上傳票證與檔案掃描狀態','kyc_reviewer','customer',201,True)
op('M03','post','/kyc-submissions/{submission_id}/submit','submit_kyc','KycSubmitRequest','KycSubmission','提交問卷原始回答與證明文件','kyc_reviewer','customer',202,True)
op('M03','get','/kyc-submissions/{submission_id}','get_kyc_submission',None,'KycSubmission','依受限權限取得 KYC 案件','kyc_reviewer')
op('M03','post','/kyc-submissions/{submission_id}/decision','decide_kyc','KycDecisionRequest','KycSubmission','完成核驗或要求補件','kyc_reviewer',cas=True)
op('M03','post','/applications/{application_id}/suitability-assessments','assess_suitability','SuitabilityRequest','SuitabilityAssessment','適合度評估使用固定問卷與規則版本','suitability_reviewer',status=201,cas=True)
op('M03','post','/customers/{customer_id}/due-diligence-refreshes','request_due_diligence_refresh','RefreshRequest','KycSubmission','依到期或風險事件建立重評案件','kyc_reviewer',status=201,cas=True)
# M04
op('M04','post','/applications/{application_id}/aml-declarations','submit_aml_declaration','AmlDeclarationRequest','AmlDeclarationReceipt','客戶線上聲明與證明資料，並非 AML 放行','aml_officer','customer',201,True)
op('M04','post','/aml/screenings','start_aml_screening','ScreeningRequest','AmlScreening','發起身分／名單篩檢','aml_officer',status=202)
op('M04','get','/aml/screenings','list_aml_screenings',None,'AmlScreeningList','查詢未完成的檢核，或指定申請的完整檢核歷程','aml_officer,aml_supervisor',etag=False,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'in':'query','name':'application_id','required':False,'schema':{'type':'string','format':'uuid'},'description':'省略時只列各申請最近一次且尚無結果的檢核'}])
op('M04','post','/webhooks/aml-screenings','receive_aml_screening','ScreeningCallback','CallbackReceipt','接收受限區名單比對結果','aml_adapter','integration',202)
op('M04','get','/aml/check-statuses','list_aml_check_statuses',None,'AmlCheckStatusList','查詢或依申請 ID 篩選中性檢核狀態','aml_officer,aml_supervisor,finance_operator,finance_checker,sales,sales_supervisor,cms_operator,cms_supervisor,service_agent,service_supervisor,analyst,analyst_reviewer,analyst_signer,research_supervisor,platform_admin,internal_auditor,contract_operator,contract_supervisor,company_acceptor,kyc_reviewer,suitability_reviewer,suitability_authorizer,compliance_reviewer,compliance_supervisor',etag=False,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'in':'query','name':'application_id','required':False,'schema':{'type':'string','format':'uuid'}}])
op('M04','post','/aml/payment-referrals','refer_third_party_payment','AmlPaymentReferralRequest','AmlPaymentReferralReceipt','財會以原交易引用提出受限轉介，僅回中性收件狀態','finance_operator,finance_checker',status=202,etag=False)
op('M04','get','/aml/cases','list_aml_cases',None,'AmlCasePage','受限 AML 案件工作佇列','aml_officer,aml_supervisor',
   extra_params=[{'in':'query','name':'reference','required':False,'schema':{'type':'string','format':'uuid'},'description':'受限案件、申請或原付款 ID'},
                 {'in':'query','name':'view','required':False,'schema':{'type':'string','enum':['new_match','data_conflict','payment_exception','review_due','awaiting_supervisor']},'description':'受限佇列視圖'}])
op('M04','get','/aml/cases/{aml_case_id}','get_aml_case',None,'AmlCase','檢視 AML 證據與審查紀錄','aml_officer,aml_supervisor')
op('M04','post','/aml/cases/{aml_case_id}/actions','add_aml_case_action','AmlActionRequest','AmlCase','要求 EDD、補件、向主管升級、建立關聯複核或受限結案','aml_officer',cas=True,
   description='以案件版本進行 compare-and-set。open_related_review 只用於已核決案件，回傳新案，原案與其版本不變。close_case 須附下次複核日，且申報已有收件回執，或主管已決定不申報且其後沒有新稿。')
op('M04','get','/aml/filings','list_aml_filings',None,'AmlFilingWorkList','受限申報跨案工作清單','aml_officer,aml_supervisor',etag=False,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'in':'query','name':'view','required':False,'schema':{'type':'string','enum':['awaiting_decision','awaiting_submission','awaiting_receipt','correction','monitoring']}}])
op('M04','get','/aml/cases/{aml_case_id}/filing','get_aml_filing',None,'AmlFilingHistory','讀取受限申報版本、核決與原回執','aml_officer,aml_supervisor',
   description='只讀已存歷史並留調閱稽核，不聯絡申報通路。案件調閱授權不含此查詢。')
op('M04','post','/aml/cases/{aml_case_id}/filing','command_aml_filing','AmlFilingCommand','AmlFilingResult','受限申報建稿、核決、提交與補正，或決定不申報','aml_officer,aml_supervisor',cas=True,
   description='以案件版本進行 compare-and-set。建稿、補正與提交限專責，核准、退回與不申報限未經手的主管。no_filing 是已核決案件的整案決定，須附理由與本案證據，原提交未取得收件回執時不得使用，其後建立新稿即須重新判斷。沒有原回執時回 202，只能以原鍵查原，不得換鍵重送。正式通路與申報資格待 BIZ-AML-01 核定。',
   success_description='已記錄')
op('M04','post','/aml/cases/{aml_case_id}/decision','decide_aml_case','AmlDecisionRequest','BusinessClearance','受權人裁決與公司建立關係之 clearance','aml_supervisor',cas=True)
op('M04','get','/applications/{application_id}/business-clearance','get_business_clearance',None,'BusinessClearance','僅輸出通過／待處理／不通過及有效期限','company_acceptor')
# M05
op('M05','post','/research-candidates','ingest_research_candidate','CandidateCreate','ResearchCandidate','接收 Pantheon Persona 或分析師來源候選研究','pantheon_adapter','integration',202)
op('M05','get','/research-candidates','list_research_candidates',None,'ResearchCandidatePage','候選研究接收與錯誤佇列','analyst,analyst_reviewer')
op('M05','get','/research-candidates/{candidate_id}','get_research_candidate',None,'ResearchCandidate','查詢來源版本、證據與 checksum','analyst,analyst_reviewer')
op('M05','post','/research-candidates/{candidate_id}/validation','validate_research_candidate','CandidateValidationRequest','ResearchCandidate','驗證雜湊、版次、授權範圍與來源引用','research_intake_service','service',202,True)
op('M05','post','/research-candidates/{candidate_id}/rejection','reject_research_candidate','ReasonRequest','ResearchCandidate','拒絕不適當候選並保留原始接收紀錄','analyst_reviewer',cas=True)
# UX4-CATALOG: Pantheon facts enter through the same signed adapter as M05
# research candidates, while LongGood owns only reviewable listing state.
op('M05','post','/catalog/intake','ingest_portfolio_catalog_snapshot','PortfolioCatalogIntake','PortfolioCatalogRecord','接收 Pantheon 法人、Pool、Agent、Portfolio 與風險／績效快照','pantheon_adapter','integration',202)
op('M05','get','/catalog/portfolios','list_portfolio_catalog',None,'PortfolioCatalogPage','依產品、研究與法遵權限檢視型錄與隔離狀態','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor')
op('M05','get','/catalog/portfolios/{portfolio_id}','get_portfolio_catalog',None,'PortfolioCatalogRecord','取得單一型錄快照、來源與上架覆核紀錄','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor')
op('M05','get','/catalog/portfolios/{portfolio_id}/history','get_portfolio_catalog_history',None,'PortfolioCatalogPage','取得同一 Pantheon Portfolio 的歷史快照與上架版本','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor')
op('M05','post','/catalog/portfolios/{portfolio_id}/reviews','review_portfolio_catalog','PortfolioCatalogReviewRequest','PortfolioCatalogRecord','產品、研究與法遵依序核對、退修、核准或暫停上架','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor',cas=True)
catalog_binding=lambda:[{'in':'query','name':'expected_version','required':True,'schema':{'type':'integer','minimum':1,'maximum':2147483647}},
 {'in':'query','name':'expected_portfolio_ref','required':True,'schema':{'type':'string','minLength':1,'maxLength':256}},
 {'in':'query','name':'expected_source_snapshot_sha256','required':True,'schema':{'type':'string','pattern':'^[a-f0-9]{64}$'}}]
op('M05','get','/catalog/portfolios/{portfolio_id}/service-impact','preview_service_impact',None,'PortfolioServiceImpact','核定或限制前查詢受影響的有效服務、待簽申辦、待交付與已終止服務','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor',etag=False,
   extra_params=[*catalog_binding(),{'in':'query','name':'expected_preview_sha256','required':False,'schema':{'type':'string','pattern':'^[a-f0-9]{64}$'}}],
   description='唯讀。無法取得、過期或不完整的關聯一律回 unknown，不以零筆代替。另需 catalog:service_impact:read。')
op('M05','get','/catalog/portfolios/{portfolio_id}/resume-readiness','check_resume_readiness',None,'PortfolioResumeReadiness','列出暫停模型尚未滿足的恢復條件','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor',etag=False,extra_params=catalog_binding(),
   description='唯讀。來源連線恢復不等於業務條件合格，每項條件分別標示。另需 catalog:service_impact:read。')
op('M05','post','/catalog/portfolios/{portfolio_id}/resume-risk-confirmations','confirm_resume_risk','PortfolioResumeRiskConfirmation','PortfolioCatalogRecord','研究主管記錄暫停後的風險確認，模型仍維持暫停','research_supervisor',cas=True)
op('M05','post','/catalog/portfolios/{portfolio_id}/resumes','resume_portfolio_catalog','PortfolioResumeRequest','PortfolioResumeReceipt','條件齊備時依範圍恢復暫停模型，不補發過時訊號','compliance_reviewer,compliance_supervisor',cas=True)
op('M05','post','/catalog/portfolios/{portfolio_id}/description-revisions','revise_portfolio_catalog_description','PortfolioDescriptionRevisionRequest','PortfolioCatalogRecord','以同一來源快照另存對客說明新版，原版與退修理由保留','product_operator',status=201,cas=True)
op('M05','post','/catalog/portfolios/{portfolio_id}/sync-checks','check_portfolio_catalog_sync','PortfolioSyncCheckRequest','PortfolioSyncCheckResult','以原上架決定查詢對外目錄同步結果，不重送核定','product_operator,research_supervisor,compliance_reviewer,compliance_supervisor',cas=True)
op('M05','get','/member/catalog/portfolios','list_member_portfolio_catalog',None,'MemberPortfolioCatalogPage','會員端只讀取仍在上架的已核准模型 Portfolio 版本','member','customer')
# M06
op('M06','get','/review-cases','list_review_cases',None,'ReviewCasePage','研究覆核工作佇列','analyst,analyst_reviewer',
   extra_params=[{'in':'query','name':'assigned_to_me','required':False,'schema':{'type':'boolean'},
                  'description':'為 true 時僅回傳指派給目前分析師本人的覆核案件。'}])
op('M06','get','/review-cases/{review_case_id}','get_review_case',None,'ReviewCase','最新候選、修改請求及審查狀態','analyst,analyst_reviewer')
op('M06','post','/review-cases/{review_case_id}/assignment','assign_review_case','AssignmentRequest','ReviewCase','分派具資格覆核人員','research_supervisor',cas=True)
op('M06','post','/review-cases/{review_case_id}/conversations','open_servant_conversation','ConversationRequest','Conversation','啟動或續接 scoped Agora Servant 對話','analyst',status=201,cas=True)
op('M06','post','/review-cases/{review_case_id}/revision-requests','request_servant_revision','RevisionRequest','Revision','送出有版本前提的報告修改要求','analyst',status=202,cas=True)
op('M06','post','/webhooks/servant-revisions','receive_servant_revision','RevisionCallback','CallbackReceipt','接收新 artifact；過時回覆不覆寫審查版','servant_adapter','integration',202)
# M07
op('M07','post','/reports','create_report','ReportCreate','AdvisoryReport','將候選研究建立為正式投顧報告工作項目','analyst',status=201)
op('M07','post','/reports/{report_id}/versions','create_report_version','ReportVersionCreate','ReportVersion','建立不可覆寫的報告／訊息／受眾規則版本','analyst',status=201,cas=True)
op('M07','get','/report-versions/{report_version_id}','get_report_version',None,'ReportVersion','取得簽章包與研究證據鏈','analyst,analyst_reviewer,compliance_reviewer')
op('M07','post','/report-versions/{report_version_id}/reviews','record_report_review','ReportReviewRequest','ReviewDecision','專業或法遵審查綁定精確版次及雜湊','analyst_reviewer,compliance_reviewer',status=201,cas=True)
op('M07','post','/report-versions/{report_version_id}/freeze','freeze_report_version','FreezeReportRequest','ReportVersion','凍結報告、建議、各渠道文本與受眾規則','analyst',cas=True)
op('M07','post','/report-versions/{report_version_id}/signature','request_analyst_signature','AnalystSignatureRequest','SignatureSession','授權分析師簽署已完成所有審查的版本','analyst_signer',status=202,cas=True)
op('M07','post','/webhooks/analyst-signatures','receive_analyst_signature','AnalystSignatureCallback','CallbackReceipt','驗證最終簽章；成功事件自動觸發發布','signature_adapter','integration',202)
op('M07','post','/signatures/{signature_id}/revocation','revoke_signature','SignatureRevocationRequest','SignatureRevocation','新增撤銷證據，保留原簽章與下游撤回事件','compliance_supervisor',status=201,cas=True)
# M08
op('M08','post','/recommendation-series','create_recommendation_series','RecommendationSeriesCreate','RecommendationSeries','建立帶進、更新、帶出共同系列','analyst',status=201)
op('M08','post','/recommendation-series/{series_id}/versions','create_recommendation_version','RecommendationVersionCreate','RecommendationVersion','建議版次必須對應研究依據及後續簽章包','analyst',status=201,cas=True)
op('M08','get','/publications','list_publications',None,'PublicationPage','檢視簽章後自動發布狀態','analyst,service_agent,compliance_reviewer')
op('M08','get','/publications/{publication_id}','get_publication',None,'Publication','檢視版本、受眾快照、渠道狀態','analyst,service_agent,compliance_reviewer')
op('M08','post','/publications/{publication_id}/withdrawal','withdraw_publication','PublicationWithdrawal','Publication','撤回後停用尚未送出內容並保留歷史','analyst_reviewer,compliance_supervisor',cas=True)
op('M08','post','/publications/{publication_id}/correction-links','link_publication_correction','PublicationCorrection','Publication','關聯另已簽署的新更正版本，禁止覆寫原訊息','analyst_reviewer',cas=True)
# M09
op('M09','get','/member/feed','get_member_feed',None,'MemberFeedPage','LegendFlow 取得目前授權的已發布訊息','member','customer')
op('M09','get','/member/reports/{report_version_id}/access','request_member_report_access',None,'AccessTicket','即時檢查契約權限後提供短效報告存取票證','member','customer')
op('M09','post','/member/channel-bindings','bind_member_channel','ChannelBindingRequest','ChannelBinding','驗證官方渠道身分後設定接收渠道','member','customer',201)
op('M09','post','/member/communication-preferences','set_communication_preference','CommunicationPreferenceRequest','CommunicationPreference','區分服務通知與行銷同意','member','customer')
op('M09','get','/deliveries','list_deliveries',None,'DeliveryPage','逐客戶、逐渠道投遞狀態查詢','service_agent,delivery_operator,delivery_supervisor,sales',
   extra_params=[{'in':'query','name':key,'required':False,'schema':{'type':'string','format':'uuid'}} for key in ('publication_id','customer_id','check_delivery_id')])
op('M09','post','/webhooks/message-receipts','receive_message_receipt','DeliveryReceiptRequest','CallbackReceipt','驗證供應商 accepted/sent/delivered/failed，未知讀取仍未知','messaging_adapter','integration',202)
op('M09','post','/deliveries/{delivery_id}/reconciliation','reconcile_delivery','ReconciliationRequest','Delivery','查詢模糊投遞狀態後再判斷是否安全重送','delivery_operator',status=202,cas=True)
op('M09','post','/dead-letters/{dead_letter_id}/redrive','redrive_delivery_event','RedriveRequest','CallbackReceipt','經檢查內容期限與最新權限後重新入列','delivery_supervisor',status=202,cas=True)
# M10
op('M10','get','/crm/worklists','list_crm_worklists',None,'CrmWorkItemPage','續約、升級、補件、流失與留存工作清單','sales,sales_supervisor,marketing')
op('M10','post','/crm/opportunities','create_opportunity','OpportunityCreate','Opportunity','建立具體續約、升級或重新開發機會','sales',status=201)
op('M10','post','/crm/opportunities/{opportunity_id}/activities','record_sales_activity','SalesActivityCreate','SalesActivity','留下真實業務介入、客戶需求與下一步證據','sales',status=201,cas=True)
op('M10','post','/crm/opportunities/{opportunity_id}/next-actions','set_next_action','NextActionRequest','CrmWorkItem','指定負責人、期限與執行動作','sales,sales_supervisor',status=201,cas=True)
op('M10','post','/crm/opportunities/{opportunity_id}/conversion-claims','claim_conversion','ConversionClaim','Conversion','提出與成功續約／升級交易相連的業務歸因','sales',status=201,cas=True)
op('M10','post','/crm/conversions/{conversion_id}/decision','decide_conversion','ConversionDecision','Conversion','以證據及付款／生效事實裁定轉換歸因','sales_supervisor',cas=True)
op('M10','post','/crm/suppressions','create_crm_suppression','SuppressionRequest','Suppression','拒絕行銷、客訴或受限狀態暫停銷售觸達','service_agent,sales_supervisor',status=201)
op('M10','get','/crm/funnel-metrics','get_funnel_metrics',None,'FunnelMetrics','依來源、服務代碼與 cohort 檢視轉換／留存','sales_supervisor,marketing')
op('M10','get','/crm/sources/{source_code}','get_crm_source',None,'CrmSourceView','查詢單一來源的版本、預覽及可見商機','sales,sales_supervisor',etag=False)
op('M10','post','/crm/sources/{source_code}/rules','change_crm_source_rule','CrmSourceRuleCommand','CrmSourceRule','建立與修改草稿、試算、抽樣送覆核、退回及獨立核准來源版本','sales_supervisor',cas=True)
op('M10','post','/crm/sources/{source_code}/generations','generate_crm_source','CrmSourceGenerate','CrmSourceGeneration','使用來源事件時點有效版本篩選及公平分派','sales_supervisor',status=201,cas=True)
op('M10','get','/crm/sources/{source_code}/cohorts','get_crm_source_cohorts',None,'CrmSourceCohorts','比較同來源、方案、版本及期間客群的成熟樣本','sales_supervisor,marketing',etag=False)
op('M10','get','/crm/opportunities/{opportunity_id}/source-case','get_crm_source_case',None,'CrmSourceCase','查詢來源商機、固定方案、原契約及歸因','sales,sales_supervisor')
op('M10','post','/crm/opportunities/{opportunity_id}/source-case','change_crm_source_case','CrmSourceCaseCommand','CrmSourceCase','記錄聯絡結果、送需求評估、提出固定方案、結束本次機會或更正分類','sales,sales_supervisor',cas=True)
# M11
op('M11','get','/ownership/company-pool','list_company_pool',None,'PoolEntryPage','查看可重新開發的公司客戶池','sales,sales_supervisor')
op('M11','post','/customers/{customer_id}/maintenance-assignments','assign_maintenance_owner','MaintenanceAssignmentRequest','MaintenanceAssignment','指定維護責任與有效期間，不直接給獎金','sales_supervisor',status=201,cas=True)
op('M11','post','/ownership/pool-entries/{pool_entry_id}/claim','claim_pool_customer','PoolClaimRequest','MaintenanceAssignment','競爭領取以版本鎖保證只有一位新維護人','sales',status=201,cas=True)
op('M11','post','/ownership/assignments/{assignment_id}/release','release_maintenance_owner','ReasonRequest','PoolEntry','釋出維護關係但不撤回有效投顧服務','sales_supervisor',status=201,cas=True)
op('M11','post','/ownership/departures','record_employee_departure','EmployeeDepartureRequest','DepartureReceipt','業務離職即刻回公司池並停用授權','hr_operator',status=202)
op('M11','post','/ownership/pool-evaluations','evaluate_company_pool','PoolEvaluationRequest','PoolEvaluationResult','規則化計算付費服務中斷七日；不是七日未聯絡','ownership_service','service',202)
# UX4-PEOPLE extends the M11 staffing/access surface without adding a module.
PEOPLE_STAFF_ROLES = 'platform_admin,internal_auditor,cms_operator,cms_supervisor,contract_operator,contract_supervisor,company_acceptor,kyc_reviewer,suitability_reviewer,suitability_authorizer,aml_officer,aml_supervisor,analyst,analyst_reviewer,analyst_signer,research_supervisor,compliance_reviewer,compliance_supervisor,delivery_operator,delivery_supervisor,sales,sales_supervisor,marketing,hr_operator,hr_supervisor,commission_operator,commission_approver,payroll_operator,finance_operator,finance_checker,service_agent,service_supervisor'
op('M11','get','/people/staff','list_people_staff',None,'PeopleStaffList','列出本人或合資格主管範圍內的人員',PEOPLE_STAFF_ROLES,etag=False)
op('M11','get','/people/staff/{staff_id}','get_people_staff',None,'PeopleStaffDetail','查看人員職權、申報與版本歷史',PEOPLE_STAFF_ROLES)
op('M11','post','/people/staff/{staff_id}/changes','request_people_change','PeopleChangeRequest','PeopleChange','提出任職、資格、訓練、代理、職權、申報或迴避異動',PEOPLE_STAFF_ROLES,status=201,cas=True)
op('M11','post','/people/changes/{change_id}/decision','decide_people_change','PeopleChangeDecision','PeopleChange','由獨立人員核准或退回人員異動','hr_supervisor,compliance_supervisor',cas=True)
op('M11','get','/people/work-items','list_people_work_items',None,'PeopleWorkList','依實際簽署資格、利益衝突與承辦狀態讀取 M07 待辦','analyst,analyst_signer,research_supervisor',etag=False)
op('M11','post','/people/work-items/{report_version_id}/actions','change_people_work_item','PeopleWorkCommand','PeopleWorkItem','記錄自行迴避或改派至有權處理的研究承辦人','analyst,analyst_signer,research_supervisor',cas=True)
# M12
op('M12','post','/commissions/policies','create_commission_policy','CommissionPolicyCreate','CommissionPolicy','建立100/50/25、30/70及未稅收入規則版次','commission_operator',status=201)
op('M12','post','/commissions/policies/{policy_id}/approval','approve_commission_policy','PolicyApprovalRequest','CommissionPolicy','核准池率及尚待定義之交互規則，異人覆核','commission_approver',cas=True)
op('M12','post','/commissions/previews','preview_commissions','CommissionRunRequest','CommissionPreview','純試算：回傳假設、未核准條件及逐筆拆分','commission_operator',status=201)
op('M12','post','/commissions/runs','create_commission_run','CommissionRunRequest','CommissionRun','僅核准政策與已結算財務基礎可入正式台帳','commission_operator',status=202)
op('M12','get','/commissions/runs/{run_id}','get_commission_run',None,'CommissionRun','查看計算批次、差異與核准狀態','commission_operator,commission_approver')
op('M12','get','/commissions/entries','list_commission_entries',None,'CommissionEntryPage','依權限查看逐筆獎金歸因和退款調整','commission_operator,commission_approver,sales')
op('M12','post','/commissions/runs/{run_id}/approval','approve_commission_run','Decision','CommissionRun','異人核對批次與公式後核准','commission_approver',cas=True)
op('M12','post','/commissions/adjustments','create_commission_adjustment','CommissionAdjustmentRequest','CommissionAdjustment','原收入／原受領人連結的負向調整，不轉嫁接手人','commission_operator',status=201)
op('M12','post','/commissions/payout-batches','create_commission_payout_batch','PayoutBatchRequest','PayoutBatch','產生核准批次的薪酬介接檔與控制總額','payroll_operator',status=202)
# M13
service_case_readers='service_agent,service_supervisor,analyst,compliance_reviewer'
op('M13','post','/service-cases','create_service_case','ServiceCaseCreate','ServiceCase','線上、電話、現場、郵件與官方訊息整併案件','service_agent','customer',201)
op('M13','get','/service-cases','list_service_cases',None,'ServiceCasePage','客服與顧問雙佇列及 SLA 優先順序',service_case_readers,
   extra_params=[{'in':'query','name':'queue','required':False,'schema':{'type':'string','enum':['advisory','support']}}],
   description='前線及主管持原租戶範圍；專責僅讀目前已指派且資格仍有效的案件。')
op('M13','get','/service-cases/{case_id}','get_service_case',None,'ServiceCase','客服時間軸與關聯契約／研究／退款',service_case_readers)
op('M13','post','/service-cases/{case_id}/interactions','add_case_interaction','CaseInteractionCreate','CaseInteraction','記錄跨渠道互動與原始內容證據','service_agent','customer',201,True)
op('M13','post','/service-cases/{case_id}/assignment','assign_service_case','AssignmentRequest','ServiceCase','客服承辦人與業務維護人分離','service_supervisor',cas=True)
op('M13','post','/service-cases/{case_id}/escalations','escalate_service_case','CaseEscalationRequest','ServiceCase','升級分析師、財會或法遵並限制敏感資料','service_agent',cas=True)
op('M13','post','/service-cases/{case_id}/response-drafts','draft_service_response','ResponseDraftRequest','ResponseDraft','標準回覆由獲准知識起草；專業說明由指派顧問引用正式研究撰寫',service_case_readers,status=202,cas=True)
op('M13','post','/service-cases/{case_id}/resolution','resolve_service_case','CaseResolutionRequest','ServiceCase','記錄解決方式及客戶告知證據',service_case_readers,cas=True,
   description='投資問題及申訴由已指派且資格有效的專責結案；一般案件沿用客服角色。')
op('M13','post','/service-cases/{case_id}/reopen','reopen_service_case','ReasonRequest','ServiceCase','客戶回覆或未解決問題重新開案','service_agent','customer',cas=True)
op('M13','get','/service-cases/{case_id}/fulfillments','list_service_fulfillments',None,'ServiceFulfillmentPage','查詢本案契約履約與工時證據',service_case_readers,etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'}])
op('M13','post','/service-cases/{case_id}/fulfillments','record_service_fulfillment','ServiceFulfillmentRequest','ServiceFulfillment','記錄實際工時、合約服務、核准研究及成果',service_case_readers,status=201,cas=True,event='support.service_fulfilled')
# UX5-SERVICE S14.1 to S14.3
op('M13','get','/service-schedule','list_service_schedule',None,'ServiceSchedulePage','到期契約義務、承辦資格容量與可約時段',service_case_readers,etag=False,skip_auto_page=True,
   extra_params=[{'in':'query','name':'view','required':False,'schema':{'type':'string','enum':['open','unscheduled','waiting_customer','blocked','ended'],'default':'open'}},
     {'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'}],
   description='source_state 不是 complete 時，清單不完整，不得顯示為沒有到期工作。專責顧問只看到指派給自己的義務。')
op('M13','get','/service-cases/{case_id}/annual-review','get_annual_review',None,'ServiceAnnualReview','原到期日、約定與改期歷程',service_case_readers)
op('M13','post','/service-cases/{case_id}/annual-review','update_annual_review','ServiceAnnualReviewUpdate','ServiceAnnualReview','記錄約定、改期或已送達但未回覆，不改原到期日','service_agent,service_supervisor',cas=True)
op('M13','post','/service-cases/{case_id}/progress','save_case_progress','CaseProgressRequest','ServiceCase','保存查明事實、分類與下一步，不自動結案',service_case_readers,cas=True)
op('M13','post','/service-cases/{case_id}/returns','return_service_case','CaseReturnRequest','ServiceCase','覆核者指出具體缺漏並退回承辦','service_supervisor',cas=True)
op('M13','post','/service-cases/{case_id}/original-case','link_original_case','CaseOriginalRequest','ServiceCase','客服確認同一客戶的同一問題後關聯原案，保留本案原話與收件時間','service_agent',cas=True)
op('M13','post','/service-cases/{case_id}/research-requests','request_case_research','CaseResearchRequest','ServiceCase','新個別建議送研究，未發布前不得結案','analyst',cas=True)
op('M13','post','/service-cases/{case_id}/fulfillments/{fulfillment_id}/corrections','correct_fulfillment_time','FulfillmentCorrectionRequest','ServiceFulfillment','原執行人附理由校正工時，保留原值',service_case_readers,status=201,cas=True)
op('M13','get','/service-cases/{case_id}/costs','get_service_costs',None,'ServiceCosts','本案實際投入、共同成本分攤與預算暫估差異','service_supervisor',etag=False,
   extra_params=[{'in':'query','name':'revision','required':False,'schema':SHA_PARAM,'description':'重讀先前查閱過的成本版本。'}])
op('M13','get','/service-activities','list_service_activities',None,'ServiceActivityPage','會員活動、出席、缺席與後續聯絡意願','service_agent,service_supervisor',etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'}])
op('M13','post','/service-activities','create_service_activity','ServiceActivityCreate','ServiceActivity','關聯正式研究、合格會員與預算；不得建立對未簽約大眾的活動','service_agent',status=201)
op('M13','post','/service-activities/{activity_id}/attendance','record_activity_attendance','ActivityAttendanceRequest','ServiceActivity','依簽到或平台紀錄登錄出席與聯絡意願，保留各次修正','service_agent',cas=True)
op('M13','post','/service-activities/{activity_id}/cancellation','cancel_service_activity','ActivityCancellationRequest','ServiceActivity','停止不適當安排；已有人出席時不得取消','service_agent',cas=True)
# M14
op('M14','post','/finance/invoices','create_invoice','InvoiceCreate','Invoice','依契約、稅務代碼與服務期建立應收','finance_operator',status=201)
op('M14','post','/finance/payment-intents','create_payment_intent','PaymentIntentCreate','PaymentIntent','建立支付意圖；簽約前後款項保持獨立狀態','finance_operator','customer',201)
op('M14','post','/webhooks/payments','receive_payment_webhook','PaymentCallback','CallbackReceipt','回呼驗簽與交易去重；不直接認列收入','payment_adapter','integration',202)
op('M14','post','/finance/settlement-imports','import_settlement','SettlementImportRequest','SettlementImport','匯入金流／銀行對帳檔與控制總數','finance_operator',status=202)
op('M14','get','/finance/reconciliation-items','list_reconciliation_items',None,'ReconciliationItemPage','列示短溢付、重複、手續費與未知交易','finance_operator')
op('M14','post','/finance/reconciliation-items/{item_id}/resolution','resolve_reconciliation_item','ReconciliationResolution','ReconciliationItem','覆核有差異對帳項目','finance_checker',cas=True)
op('M14','post','/finance/revenue-runs','run_revenue_recognition','RevenueRunRequest','RevenueRun','依核准服務期攤認收入並產生獎金基礎事件','finance_operator',status=202)
op('M14','post','/finance/refunds','request_refund','RefundCreate','Refund','區分未履約預收退回與已認列收入沖回','finance_operator,service_agent',status=201)
op('M14','post','/finance/refunds/{refund_id}/approval','approve_refund','Decision','Refund','退款金額／原付款／收入分攤由異人核准','finance_checker',cas=True)
op('M14','post','/finance/refunds/{refund_id}/execution','execute_refund','RefundExecutionRequest','Refund','受控執行核准退款，timeout 先查帳再重送','refund_service','service',202,True)
op('M14','post','/webhooks/refunds','receive_refund_webhook','RefundCallback','CallbackReceipt','退款供應商確認及帳務沖回','payment_adapter','integration',202)
op('M14','post','/finance/accounting-exports','create_accounting_export','AccountingExportRequest','AccountingExport','輸出平衡借貸、來源索引與會計映射版本','finance_operator',status=202)
op('M14','post','/finance/accounting-exports/{export_id}/acknowledgement','acknowledge_accounting_export','ExportAckRequest','AccountingExport','會計系統回覆成功／部分失敗，禁止重複過帳','accounting_adapter','integration',202)
op('M14','get','/audit/events','list_audit_events',None,'AuditEventPage','依權限查核系統與作業稽核紀錄','internal_auditor,compliance_reviewer')
op('M14','post','/audit/evidence-exports','create_evidence_export','EvidenceExportRequest','EvidenceExport','重建客戶或發布完整證據鏈並留匯出存取紀錄','internal_auditor',status=202)
op('M14','post','/audit/legal-holds','create_legal_hold','LegalHoldRequest','LegalHold','受控保全阻止自動刪除','compliance_supervisor',status=201)
op('M14','post','/audit/control-exceptions','record_control_exception','ControlExceptionRequest','ControlException','可追蹤內控缺失、改善人、期限與覆核','internal_auditor',status=201)
S={}
def ref(n): return {'$ref':'#/components/schemas/'+n}
def string(desc='',maxlen=500): return dict(type='string',maxLength=maxlen,**({'description':desc} if desc else {}))
def enum(*vals): return {'type':'string','enum':list(vals)}
U={'type':'string','format':'uuid'}
T={'type':'string','format':'date-time','pattern':r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$','description':'UTC RFC3339；不得用來源交易時間倒填發布時間。'}
D={'type':'string','format':'date'}
SHA={'type':'string','pattern':'^[a-f0-9]{64}$'}
DEC={'type':'string','pattern':r'^-?(?:0|[1-9]\d{0,13})(?:\.\d{1,6})?$','description':'十進位字串，最多6位小數；禁止binary float算帳。'}
POS={'type':'integer','minimum':1}
B={'type':'boolean'}
def arr(item,mi=0,ma=500): return dict(type='array',items=item,minItems=mi,maxItems=ma)
def nullable(schema): return {'anyOf':[schema,{'type':'null'}]}
def obj(fields,required=None,desc=''):
 return dict(type='object',additionalProperties=False,properties=fields,required=required if required is not None else list(fields),**({'description':desc} if desc else {}))
def add(n,f,r=None,d=''): S[n]=obj(f,r,d)
def resource(n,f,r=None):
 base={'id':U,'tenant_id':U,'version':POS,'created_at':T,'updated_at':T,'allowed_actions':arr(string('後端依角色、狀態、資格與SoD計算的operation_id',100),0,40)}
 add(n,{**base,**f},list(base)+(list(f) if r is None else r))
def page(n,item):
 add(n,{'items':arr(ref(item),0,200),'next_cursor':nullable(string(maxlen=1024)),'as_of':T,'total_estimate':nullable({'type':'integer','minimum':0})},['items','next_cursor','as_of'])
add('Money',{'amount':DEC,'currency':{'type':'string','pattern':'^[A-Z]{3}$'}},d='幣別必須與契約/來源收入一致；四捨五入在計獎政策定義的結算層做。')
add('ExternalRef',{'system':enum('pantheon','agora','legendflow','signature_provider','screening_provider','payment_provider','accounting_provider','messaging_provider'),'external_id':string(maxlen=256),'kind':string(maxlen=80),'version':string(maxlen=128),'checksum_sha256':SHA},['system','external_id','kind'])
add('ReasonRequest',{'reason_code':string(maxlen=80),'note':string(maxlen=4000),'evidence_asset_ids':arr(U,0,30)},['reason_code'])
add('Decision',{'decision':enum('approve','reject','request_changes'),'reason_code':string(maxlen=80),'note':string(maxlen=4000),'evidence_asset_ids':arr(U,0,30)},['decision','reason_code'])
add('AssignmentRequest',{'assignee_id':U,'reason_code':string(maxlen=80),'effective_at':T},['assignee_id','reason_code'])
add('CallbackReceipt',{'receipt_id':U,'event_id':U,'status':enum('accepted','duplicate','quarantined'),'received_at':T,'correlation_id':U})
add('DocumentRef',{'asset_id':U,'sha256':SHA,'media_type':enum('application/pdf','application/json','text/plain','image/jpeg','image/png'),'classification':enum('internal','customer_confidential','aml_restricted','research_confidential'),'scan_status':enum('pending','clean','rejected')})
# M01
add('CustomerCreate',{'external_system':enum('legendflow','manual'),'verified_identity_proof_ref':U,'display_name':string(maxlen=100),'marketing_source_ref':nullable(string(maxlen=160))},['external_system','verified_identity_proof_ref'])
resource('Customer',{'status':enum('prospect','applicant','active','inactive','blocked','merged'),'display_name':string(maxlen=100),'masked_email':nullable(string(maxlen=254)),'masked_phone':nullable(string(maxlen=40)),'maintenance_owner_id':nullable(U),'original_marketing_attribution_id':nullable(U),'merged_into_customer_id':nullable(U)},['status','display_name','masked_email','masked_phone'])
add('IdentityLinkRequest',{'provider':enum('legendflow','line','email','phone'),'verified_proof_ref':U,'proof_expires_at':T},['provider','verified_proof_ref'])
resource('ExternalIdentity',{'customer_id':U,'provider':enum('legendflow','line','email','phone'),'subject_hash':SHA,'verified_at':T,'status':enum('verified','revoked')})
add('CustomerMergeRequest',{'source_customer_id':U,'target_customer_id':U,'evidence_asset_ids':arr(U,1,20),'reason_code':string(maxlen=80)})
resource('MergeCase',{'source_customer_id':U,'target_customer_id':U,'status':enum('proposed','approved','rejected','applied','evidence_requested'),'proposer_id':U,'reviewer_id':nullable(U),
 'reason_code':string(maxlen=80),'evidence_asset_ids':arr(U,1,20),'reviewer_evidence_asset_ids':arr(U,0,30),'identity_evidence_required':B,'statements':arr(ref('MergeStatement'),0,22),'impact':nullable(ref('MergeImpact'))},
 ['source_customer_id','target_customer_id','status','proposer_id','reviewer_id'])
add('MergeStatement',{'role':enum('proposal','review'),'actor_id':U,'reason_code':string(maxlen=80),'note':nullable(string(maxlen=4000)),'evidence_asset_ids':arr(U,0,30),'recorded_at':T},d='每位人員提出或覆核時所寫的理由與依據，只追加不改寫。')
add('MergeImpactSide',{'side':enum('source','target'),'customer_id':U,'linked_customer_ids':arr(U,0,200),
 'applications':arr(obj({'application_id':U,'state':string(maxlen=40)}),0,200),
 'consents':arr(obj({'consent_id':U,'purpose':string(maxlen=80),'document_version':string(maxlen=80),'granted':B,'recorded_at':T}),0,200),
 'contracts':nullable(arr(obj({'contract_id':U,'state':string(maxlen=40),'effective_at':nullable(T),'terminated_at':nullable(T)}),0,200)),
 'portfolios':nullable(arr(obj({'entitlement_id':U,'contract_id':U,'service_code':string(maxlen=80),'state':string(maxlen=40),'valid_until':nullable(T)}),0,200)),
 'unsettled_money':nullable(B)},d='null 表示來源無法取得，不可解讀為沒有。款項只揭露是否未了結，不含金額或編號。')
add('MergeImpact',{'blockers':arr(enum('merge_impact_unavailable','merge_ownership_unresolved','merge_retention_blocked'),0,3),'customers':arr(ref('MergeImpactSide'),2,2)})
add('ApplicationCreate',{'customer_id':U,'package_version_id':U,'service_selections':arr(ref('ServiceSelection'),1,10),'acquisition_touch_ref':nullable(string(maxlen=160)),'intent':enum('new','renewal','upgrade','reactivation'),'preceding_contract_id':nullable(U)},['customer_id','package_version_id','service_selections','intent'])
add('ServiceSelection',{'service_code':string(maxlen=80),'offer_version':string(maxlen=40),'quantity':{'type':'integer','minimum':1,'maximum':100},'billing_interval':enum('month','year','one_time'),'quoted_price':ref('Money'),'tax_mapping_version':string(maxlen=40)})
resource('Application',{'customer_id':U,'package_version_id':U,'state':enum('draft','customer_signed','due_diligence_pending','review_in_progress','accepted','rejected','withdrawn'),'customer_signed_at':nullable(T),'company_accepted_at':nullable(T),'kyc_status':enum('not_started','pending','approved','rejected','refresh_required'),'suitability_status':enum('pending','suitable','conditional','not_suitable'),'business_clearance':enum('pending','approved','denied','expired'),'payment_status':enum('not_required','pending','authorized','paid','refunded','disputed'),'contract_id':nullable(U),'withdrawn_at':nullable(T),'withdrawal_reason_code':nullable(string(maxlen=80)),'withdrawal_note':nullable(string('撤回時對客戶的回覆',4000))},['customer_id','package_version_id','state','customer_signed_at','company_accepted_at','kyc_status','suitability_status','business_clearance','payment_status'])
add('ConsentRequest',{'purpose':enum('privacy','electronic_signing','marketing','service_notification','aml_declaration','suitability_declaration'),'document_version':string(maxlen=80),'document_sha256':SHA,'granted':B,'evidence_asset_id':U})
resource('Consent',{'customer_id':U,'purpose':string(maxlen=80),'document_version':string(maxlen=80),'document_sha256':SHA,'granted':B,'recorded_at':T,'evidence_asset_id':U})
add('LegendFlowRegistrationAttachment',{'asset_id':U,'attachment_version':POS,'sha256':SHA,'media_type':enum('application/pdf','application/json','text/plain','image/jpeg','image/png'),'readable':B,'size_bytes':POS},['asset_id','attachment_version','sha256','media_type','readable'])
add('LegendFlowRegistrationConsent',{'purpose':enum('privacy','electronic_signing','suitability_declaration'),'document_version':string(maxlen=80),'document_sha256':SHA,'granted':B,'evidence_asset_id':U})
add('LegendFlowRegistrationIngress',{'event_id':U,'registration_id':U,'customer_id':U,'verified_identity_proof_ref':U,'event_version':POS,'submission_state':enum('unsubmitted','submitted','sync_failed'),'occurred_at':T,'reason_code':nullable(string(maxlen=80)),'answers_version':nullable(string(maxlen=80)),'answer_snapshot_asset_id':nullable(U),'answer_sha256':nullable(SHA),'attachments':arr(ref('LegendFlowRegistrationAttachment'),0,30),'consents':arr(ref('LegendFlowRegistrationConsent'),0,10)},['event_id','registration_id','verified_identity_proof_ref','event_version','submission_state','occurred_at'])
S['LegendFlowRegistrationIngress']['allOf']=[{'if':{'properties':{'submission_state':{'const':'submitted'}},'required':['submission_state']},'then':{'required':['answers_version','answer_snapshot_asset_id','answer_sha256']}}]
resource('LegendFlowRegistration',{'customer_id':U,'event_id':U,'event_version':POS,'submission_state':enum('unsubmitted','submitted','sync_failed'),'state':enum('unsubmitted','sync_failed','attachment_unreadable','data_inconsistent','validated'),'occurred_at':T,'reason_code':nullable(string(maxlen=80)),'answers_version':nullable(string(maxlen=80)),'answer_snapshot_asset_id':nullable(U),'answer_sha256':nullable(SHA),'attachments':arr(obj({'asset_id':U,'attachment_version':POS,'sha256':SHA,'media_type':enum('application/pdf','application/json','text/plain','image/jpeg','image/png'),'state':enum('readable','unreadable'),'size_bytes':POS},['asset_id','attachment_version','sha256','media_type','state']),0,30),'consents':arr(ref('LegendFlowRegistrationConsent'),0,10),'inconsistency_codes':arr(string(maxlen=80),0,30),'duplicate_review_case_ids':arr(U,0,30)},['customer_id','event_id','event_version','submission_state','state','occurred_at','attachments','consents','inconsistency_codes','duplicate_review_case_ids'])
add('LegendFlowCorrectionRequest',{'requested_fields':arr(string(maxlen=80),1,20),'reason_code':string(maxlen=80),'note':string('內部註記，不送往網站',4000),'supplements_request_id':U},['requested_fields','reason_code'],'supplements_request_id 補充同案未結要求；不帶時同案只能有一筆未結要求。')
resource('RegistrationCorrectionRequest',{'registration_id':U,'customer_id':U,'original_answers_version':nullable(string(maxlen=80)),'requested_fields':arr(string(maxlen=80),1,20),'reason_code':string(maxlen=80),'state':enum('queued','sent','retry','manual_recovery'),'provider_reference':nullable(string(maxlen=256)),'supplements_request_id':nullable(U),'resolution':nullable(enum('resolved','application_withdrawn')),'resolved_at':nullable(T)},['registration_id','customer_id','original_answers_version','requested_fields','reason_code','state','provider_reference'])
add('RegistrationCorrectionCase',{**S['RegistrationCorrectionRequest']['properties'],'original_registration_version':nullable(POS),'note':nullable(string('內部註記，不送往網站',4000))})
RECEIPT_STATE=enum('unsubmitted','sync_failed','attachment_unreadable','data_inconsistent','validated')
REVIEW_STATE=enum('awaiting_review','recheck_required','awaiting_correction','doubt_unresolved','not_accepted','checked')
INCONSISTENCIES=arr(string(maxlen=80),0,30)
add('LegendFlowRegistrationSummary',{'id':U,'customer_id':U,'version':POS,'event_id':U,'event_version':POS,'answers_version':nullable(string(maxlen=80)),'submission_state':enum('unsubmitted','submitted','sync_failed'),'state':RECEIPT_STATE,'occurred_at':T,'created_at':T,'review_state':REVIEW_STATE,'has_source_conflict':B,'has_open_investigation':B,'identity_review_pending':B,'has_open_correction':B},
 ['id','customer_id','version','event_id','event_version','answers_version','submission_state','state','occurred_at','created_at','review_state','has_source_conflict','has_open_investigation','identity_review_pending'],'has_open_correction 只對 cms_operator 提供，其他讀者必須省略。')
add('LegendFlowRegistrationSummaryPage',{'items':arr(ref('LegendFlowRegistrationSummary'),0,200),'next_cursor':nullable(string(maxlen=1024)),'as_of':T})
add('RegistrationReviewRequest',{'conclusion':enum('accepted','not_accepted'),'item_codes':arr(string(maxlen=80),0,20),'reason_code':string(maxlen=80)},['conclusion'],'not_accepted 必須指定項目及理由。')
S['RegistrationReviewRequest']['allOf']=[{'if':{'properties':{'conclusion':{'const':'not_accepted'}},'required':['conclusion']},'then':{'required':['item_codes','reason_code'],'properties':{'item_codes':{'minItems':1}}}}]
add('RegistrationReview',{'id':U,'registration_id':U,'registration_version':POS,'reviewer_id':U,'conclusion':enum('accepted','not_accepted'),'item_codes':arr(string(maxlen=80),0,20),'reason_code':nullable(string(maxlen=80)),'ruleset_version':string(maxlen=80),'reviewed_at':T})
add('SyncInvestigationRequest',{'reason_code':string(maxlen=80)})
add('SyncInvestigationResolution',{'outcome':enum('repaired','source_damaged'),'reason_code':string(maxlen=80)})
resource('SyncInvestigation',{'registration_id':U,'registration_version':POS,'source_event_id':U,'asset_ids':arr(U,0,31),'reason_code':string(maxlen=80),'requested_by':U,'state':enum('open','repaired','source_damaged','superseded'),'resolution_reason':nullable(string(maxlen=80)),'resolved_by':nullable(U),'resolved_at':nullable(T)})
add('RegistrationReviewWorkspace',{'registration_id':U,'tenant_id':U,'customer_id':U,'version':POS,'state':RECEIPT_STATE,'inconsistency_codes':INCONSISTENCIES,'review_state':REVIEW_STATE,
 'blockers':arr(enum('registration_not_submitted','source_check_required','content_unresolved','source_conflict_open','correction_awaiting_new_version','identity_review_pending','review_already_recorded'),0,7),
 'allowed_actions':arr(string(maxlen=100),0,40),
 'versions':arr(ref('LegendFlowRegistration'),1,1000),'reviews':arr(ref('RegistrationReview'),0,1000),
 'checks':arr(obj({'id':U,'registration_version':POS,'state':RECEIPT_STATE,'inconsistency_codes':INCONSISTENCIES,'checked_at':T}),0,1000),
 'conflicts':arr(obj({'id':U,'kept_version':nullable(POS),'event_id':U,'event_version':POS,'code':enum('registration_event_payload_mismatch','registration_version_conflict'),'answers_version':nullable(string(maxlen=80)),'answer_snapshot_asset_id':nullable(U),'answer_sha256':nullable(SHA),'received_at':T}),0,1000),
 'investigations':arr(ref('SyncInvestigation'),0,1000),
 'doubts':arr(obj({'correction_request_id':nullable(U),'decision_id':nullable(U),'item_codes':arr(string(maxlen=80),1,20),'reason_code':string(maxlen=80),'raised_at':T}),0,1000),
 'company_returns':arr(obj({'decision_id':U,'application_id':U,'item_codes':arr(string(maxlen=80),1,20),'decided_at':T,'registration_id':U,'registration_version':POS,'correction_request_id':nullable(U),'held_reason':nullable(enum('newer_version_received','registration_not_submitted','source_check_required','application_closed'))}),0,1000),
 'corrections':arr(ref('RegistrationCorrectionCase'),0,1000),
 'answers':arr(obj({'registration_version':POS,'answers_version':nullable(string(maxlen=80)),'status':enum('available','unstructured','unverified','restricted'),'items':arr(ref('QuestionAnswer'),0,150)}),0,2),
 'customer_messages':nullable(obj({'status':enum('available','unavailable'),'items':arr(obj({'case_id':U,'state':string(maxlen=40),'category':string(maxlen=80),'opened_at':T}),0,200)}))},
 d='answers 首筆為目前版本，次筆為前一次提交。customer_messages 是提出要求後開立的客服案件，來源未指明回覆哪一筆要求。doubts 是本版尚未釐清、目前也沒有向客戶追問的疑點，來自已取消申辦的更正要求（correction_request_id）或公司承接退回（decision_id）。doubts 不為空時本版不能完成核對，只有新版核對完成才解除。company_returns 是承接人以客戶資料退回的決定。兩者只提供給可作結論的角色。conflicts 的 kept_version 是被牴觸的已收版本，未保存該版時為 null。')
add('Customer360Source',{'source':enum('contracts','profile','portfolios','signals','opportunities','services','finance'),'source_status':enum('available','degraded','stale'),'last_success_at':nullable(T),'items':nullable(arr({'type':'object','additionalProperties':True},0,200)),'error_code':nullable(string(maxlen=100))})
add('Customer360',{'customer':ref('Customer'),'sources':arr(ref('Customer360Source'),0,10),'identity_review':obj({'pending':B,'case_ids':arr(U,0,200)}),'specialist_handling':{**B,'description':'部分申辦事項由專責單位處理中。只提供是否，不含結論、原因、案件或申辦編號。'}})
# M02
add('PackageCreate',{'package_code':string(maxlen=80),'version_label':string(maxlen=40),'documents':arr(ref('DocumentRef'),1,20),'service_codes':arr(string(maxlen=80),1,20),'effective_from':T,'acceptance_terms_version':string('客戶簽署為申請，公司承諾另行記錄；條款需核定',80)})
resource('ContractPackage',{'package_code':string(maxlen=80),'version_label':string(maxlen=40),'documents':arr(ref('DocumentRef'),1,20),'state':enum('draft','approved','retired'),'approved_by':nullable(U),'effective_from':T,'acceptance_terms_version':string(maxlen=80)})
add('CustomerSignatureRequest',{'package_version_id':U,'package_sha256':SHA,'electronic_signing_consent_id':U,'return_route':enum('application_progress','member_contracts')})
resource('SignatureSession',{'purpose':enum('customer_application','analyst_report'),'subject_id':U,'provider_session_ref':string(maxlen=160),'redirect_url':{'type':'string','format':'uri','pattern':'^https://'},'expires_at':T,'status':enum('pending','verified','failed','expired')})
add('CustomerSignatureStatus',{'application_id':U,'state':enum('not_started','pending','unknown','verified','failed','expired'),'session':nullable(ref('SignatureSession')),'provider_state':nullable(enum('pending','signed','failed','expired')),'checked_at':T})
add('CustomerSignatureCallback',{'event_id':U,'provider_session_ref':string(maxlen=160),'application_id':U,'package_version_id':U,'document_sha256':SHA,'signed_asset_id':U,'signed_file_sha256':SHA,'provider_signed_at':T,'verification_evidence_asset_id':U,'result':enum('signed','failed','expired')})
correction_item=enum('customer_data','customer_signature','suitability','contract_terms','service_capacity','start_date')
service_capacity=enum('confirmed','later_start')
requested_fields={**arr(string(maxlen=80),0,20),'uniqueItems':True,'description':'客戶須更正的項目代碼，由M01提供；只在退回項目含customer_data時使用，且必填。只有網站尚無收件（no_registration）時可為空。'}
no_items_reason=enum('no_registration')
add('CompanyAcceptanceRequest',{'decision':enum('accept','reject','request_changes'),'kyc_submission_id':U,'suitability_assessment_id':U,'business_clearance_id':U,'package_version_id':U,'customer_signature_id':U,'intended_effective_at':T,'reason_code':string(maxlen=80),'company_signature_evidence_asset_id':nullable(U),'payment_condition_version':string(maxlen=80),
    'correction_items':{**arr(correction_item,1,6),'uniqueItems':True},'requested_fields':requested_fields,'service_capacity':service_capacity,'start_consent_evidence_id':U},
    ['decision','package_version_id','customer_signature_id','reason_code'],
    'accept 另需三項審查引用、起始時點與收款條件版本；request_changes 必須列出補正項目；延後起始必須附客戶同意證據。')
resource('CompanyAcceptance',{'application_id':U,'decision':enum('accept','reject','request_changes'),'actor_id':U,'decided_at':T,'decision_evidence_ids':arr(U,1,30),'intended_effective_at':nullable(T),'contract_id':nullable(U),'correction_items':arr(correction_item,1,6),'requested_fields':requested_fields,'no_items_reason':no_items_reason,'service_capacity':service_capacity},
    ['application_id','decision','actor_id','decided_at','decision_evidence_ids','intended_effective_at','contract_id'])
add('RegistrationItems',{'state':enum('available','no_registration','unknown'),'items':arr(obj({'code':string(maxlen=80),'name':string(maxlen=200)}),0,200)},
    d='公司承接人可要求客戶更正的項目代碼與名稱，不含答案。no_registration表示網站尚無收件；unknown表示目前讀不到，不代表沒有項目。')
add('AcceptanceTransferRequest',{'transfer_id':U})
transfer_fields={'transfer_id':U,'application_id':U,'application_version':POS,'assignee_id':U,'transferred_by':U}
add('AcceptanceTransfer',transfer_fields)
add('CompanyAcceptanceReview',{'transfer':nullable(ref('AcceptanceTransfer')),'id':U,'tenant_id':U,'version':POS,'customer_id':U,'package_version_id':U,'state':string(maxlen=80),'customer_signature_id':nullable(U),
    'kyc_status':enum('pending','approved','rejected','refresh_required'),'kyc_submission_id':nullable(U),
    'suitability_status':enum('pending','suitable','conditional','not_suitable'),'suitability_assessment_id':nullable(U),
    'business_clearance':enum('pending','approved','denied','expired'),'business_clearance_id':nullable(U),
    'payment_status':enum('pending','paid'),'payment_id':nullable(U),'company_accepted_at':nullable(T),'contract_id':nullable(U),
    'decisions':arr(ref('CompanyAcceptance'),0,20),'registration_items':ref('RegistrationItems'),
    'customer_data_return':nullable(obj({'decision_id':U,'state':enum('pending','correction_requested','held','failed'),'held_reason':nullable(string(maxlen=80))},
        desc='最近一次客戶資料退回在M01的狀態。pending與failed表示M01尚未確認，確認前不可承接。'))},
    ['id','tenant_id','version','customer_id','package_version_id','state','customer_signature_id','kyc_status','kyc_submission_id','suitability_status','suitability_assessment_id','business_clearance','business_clearance_id','payment_status','payment_id','company_accepted_at','contract_id','decisions','customer_data_return'],
    'registration_items只提供給公司承接人。')
resource('Contract',{'customer_id':U,'application_id':U,'package_version_id':U,'state':enum('pending_company_acceptance','accepted','effective','suspended','expired','terminated'),'customer_signed_at':T,'company_accepted_at':nullable(T),'effective_at':nullable(T),'service_starts_at':nullable(T),'service_ends_at':nullable(T),'terminated_at':nullable(T),'termination_requested_at':nullable(T),'termination_effective_at':nullable(T),'service_selections':arr(ref('ServiceSelection'),1,10),'preceding_contract_id':nullable(U)})
add('AmendmentRequest',{'amendment_type':enum('upgrade','renewal','scope_change'),'new_package_version_id':U,'service_selections':arr(ref('ServiceSelection'),1,10),'effective_at':T,'opportunity_id':nullable(U),'customer_consent_evidence_id':U},['amendment_type','new_package_version_id','service_selections','effective_at'])
renewal_decisions=('declined','authorized')
renewal_services={**arr(U,1,20),'uniqueItems':True}
add('RenewalInstructionRequest',{
    'decision':enum(*renewal_decisions),'contract_service_ids':renewal_services,
    'requested_at':T,'customer_request_evidence_id':U,
},d='原件載明的 UTC 請求時間及指定契約同一期的全部服務。授權須在該期付款前取得。登記意願不執行扣款、增訂或終止。')
add('TerminationRequest',{'requested_at':T,'effective_at':T,'reason_code':string(maxlen=80),'customer_request_evidence_id':U,'refund_evaluation_required':B})
resource('Entitlement',{'customer_id':U,'contract_id':U,'service_code':string(maxlen=80),'state':enum('locked','eligible','active','suspended','expired','revoked'),'valid_from':T,'valid_until':T,'last_decision_id':U,'restriction_codes':arr(string(maxlen=80),0,20)})
add('EntitlementEvaluationRequest',{'cause_event_id':U,'policy_version':string(maxlen=80),'evaluation_at':T},['cause_event_id','policy_version'])
resource('EntitlementDecision',{'contract_id':U,'decision':enum('grant','keep','suspend','expire','revoke','deny'),'policy_version':string(maxlen=80),'condition_snapshots':arr(ref('GateSnapshot'),1,20),'entitlement_ids':arr(U,0,20),'decided_at':T})
add('GateSnapshot',{'gate':enum('customer_signature','company_acceptance','contract_effective','kyc','suitability','business_clearance','payment','service_period','credential','review','signature'),'result':enum('pass','pending','fail','expired'),'record_id':U,'record_version':POS,'evaluated_at':T})
add('SuspensionRequest',{'reason_code':string(maxlen=80),'evidence_ref':U,'until':nullable(T),'customer_notice_template_version':string(maxlen=80)},['reason_code','evidence_ref'])
# UX4-MEMBER
MEMBER_PURPOSES=enum('member_portfolio_analysis','member_execution_reporting')
MEMBER_SUMMARY={'contract_id':U,'customer_id':U,'member_portfolio_ref':nullable(U),'version':POS,
                'status':enum('service_inactive','authorization_required','source_required','source_stale','active')}
add('MemberPortfolioAuthorizationRequest',{'scopes':arr(MEMBER_PURPOSES,0,2),'policy_version':string(maxlen=80),'policy_sha256':SHA})
S['MemberPortfolioAuthorizationRequest']['properties']['scopes']['uniqueItems']=True
add('MemberPortfolioSourceRequest',{'source_snapshot_id':U,'advisor_id':U})
add('MemberPortfolioAdoptionRequest',{'adoption':enum('adopted','not_adopted'),'executed_at':nullable({'type':'string','format':'date-time'})},['adoption'])
add('MemberPortfolioCommandReceipt',{'contract_id':U,'version':POS,'adoption_report_id':nullable(U)})
add('MemberPortfolioAuthorization',{'id':U,'version':POS,'scopes':arr(MEMBER_PURPOSES,0,2),'analysis_grant_id':nullable(U),'member_id':U,'profile_version':nullable(POS),'policy_version':string(maxlen=80),'policy_sha256':SHA,'recorded_at':T})
add('MemberPortfolioReference',{'member_portfolio_ref':U,'advisor_id':U,'authorization_id':U,'profile_version':POS,'agent_ref':string(maxlen=160),'source_snapshot_id':U,'source_ref':string(maxlen=256),'source_kind':enum('member_self_report','authorized_member_snapshot'),'source_as_of':T,'source_received_at':T,'source_valid_until':T,'source_sha256':SHA,'investment_condition_ref':string(maxlen=256),'bound_at':T})
add('MemberPortfolioDecision',{'decision_id':U,'decided_at':T,'research_kind':nullable(enum('shared','supplemental')),'report_version_id':nullable(U),'publication_id':nullable(U),'adoption_status':enum('unknown','adopted','not_adopted'),'execution_status':enum('unknown','member_reported')})
add('MemberExecutionEvidence',{'id':U,'source':enum('member_self_report'),'executed_at':T})
add('MemberAdoptionReport',{'id':U,'decision_id':U,'publication_id':U,'adoption':enum('adopted','not_adopted'),'execution_evidence':nullable(ref('MemberExecutionEvidence')),'report_version_id':U,'research_kind':enum('shared','supplemental'),'authorization_id':U,'authorization_version':POS,'member_id':U,'recorded_at':T})
add('MemberPortfolioWorkspaceSummary',MEMBER_SUMMARY)
add('MemberPortfolioWorkspaceList',{'items':arr(ref('MemberPortfolioWorkspaceSummary'),0,200),'next_cursor':nullable(U)})
add('MemberPortfolioWorkspace',{**MEMBER_SUMMARY,'policy_status':enum('TBD'),'policy_version':string(maxlen=80),'policy_sha256':SHA,'policy_text':string(maxlen=500),'authorization':nullable(ref('MemberPortfolioAuthorization')),'authorization_history':{'type':'array','items':ref('MemberPortfolioAuthorization')},'portfolio':nullable(ref('MemberPortfolioReference')),'source_history':{'type':'array','items':ref('MemberPortfolioReference')},'entitlement_id':nullable(U),'entitlement_valid_until':nullable(T),'decisions':{'type':'array','items':ref('MemberPortfolioDecision')},'adoption_reports':{'type':'array','items':ref('MemberAdoptionReport')},'allowed_actions':arr(enum('set_member_portfolio_authorization','bind_member_portfolio_source','report_member_portfolio_adoption'),0,3)})
# M03
add('KycDraftRequest',{'form_version':string(maxlen=80),'customer_signature_id':U})
add('QuestionAnswer',{'question_id':string(maxlen=80),'answer_type':enum('text','choice','multi_choice','number','boolean','date'),'text_value':nullable(string(maxlen=2000)),'choice_codes':arr(string(maxlen=80),0,30),'number_value':nullable(DEC),'boolean_value':nullable(B),'date_value':nullable(D)},['question_id','answer_type'])
resource('KycSubmission',{'application_id':U,'customer_id':U,'form_version':string(maxlen=80),'state':enum('not_started','in_progress','submitted','incomplete','under_review','approved','rejected','refresh_required'),'answer_snapshot_asset_id':nullable(U),'answer_sha256':nullable(SHA),'document_ids':arr(U,0,30),'submitted_at':nullable(T),'reviewer_id':nullable(U),'reviewed_at':nullable(T),'next_review_due_at':nullable(T),'missing_field_codes':arr(string(maxlen=80),0,100)})
add('DocumentUploadRequest',{'document_type':enum('identity_front','identity_back','passport','address_evidence','corporate_registry','beneficial_owner_evidence','other_approved'),'filename_extension':enum('pdf','jpg','jpeg','png'),'media_type':enum('application/pdf','image/jpeg','image/png'),'size_bytes':{'type':'integer','minimum':1,'maximum':20971520},'sha256':SHA})
add('UploadTicket',{'asset_id':U,'upload_url':{'type':'string','format':'uri','pattern':'^https://'},'expires_at':T,'max_size_bytes':{'type':'integer','maximum':20971520},'scan_required':{'type':'boolean','const':True},'classification':enum('customer_confidential','aml_restricted')})
add('KycSubmitRequest',{'form_version':string(maxlen=80),'answers':arr(ref('QuestionAnswer'),1,150),'document_ids':arr(U,1,30),'declaration_consent_id':U})
add('KycDecisionRequest',{'decision':enum('approve','reject','request_information'),'identity_verification_method':enum('approved_remote_identity','verified_e_signature','manual_document_review','approved_equivalent'),'verification_evidence_ids':arr(U,1,30),'missing_field_codes':arr(string(maxlen=80),0,100),'reason_code':string(maxlen=80),'next_review_due_at':nullable(T)},['decision','identity_verification_method','verification_evidence_ids','reason_code'])
add('SuitabilityRequest',{'kyc_submission_id':U,'questionnaire_version':string(maxlen=80),'rule_version':string(maxlen=80),'answers':arr(ref('QuestionAnswer'),1,100),'service_codes':arr(string(maxlen=80),1,20),'decision':enum('suitable','conditional','not_suitable'),'conditions':arr(string(maxlen=300),0,20),'reason_code':string(maxlen=80),'next_review_due_at':T})
resource('SuitabilityAssessment',{'application_id':U,'customer_id':U,'kyc_submission_id':U,'questionnaire_version':string(maxlen=80),'rule_version':string(maxlen=80),'state':enum('pending','suitable','conditional','not_suitable','reassessment_due'),'conditions':arr(string(maxlen=300),0,20),'assessed_by':U,'assessed_at':T,'next_review_due_at':T})
add('RefreshRequest',{'trigger':enum('scheduled','identity_change','risk_change','service_change','regulatory_request'),'reason_code':string(maxlen=80),'due_at':T,'form_version':string(maxlen=80)})
# M04
add('AmlDeclarationRequest',{'form_version':string(maxlen=80),'declaration_consent_id':U,'restricted_answer_asset_id':U,'restricted_document_ids':arr(U,0,30),'customer_signature_id':U})
resource('AmlDeclarationReceipt',{'application_id':U,'received_at':T,'state':enum('received','requires_information'),'is_business_clearance':{'type':'boolean','const':False}})
add('ScreeningRequest',{'application_id':U,'customer_id':U,'kyc_submission_id':U,'screening_policy_version':string(maxlen=80),'scope':arr(enum('sanctions','terrorist_financing','pep','adverse_media'),1,4),'restricted_identity_asset_id':U,'reason_code':string(maxlen=80)})
resource('AmlScreening',{'application_id':U,'customer_id':U,'provider_ref':string(maxlen=160),'policy_version':string(maxlen=80),'list_version':nullable(string(maxlen=160)),'state':enum('pending','clear','possible_match','confirmed_match','error','identity_conflict','edd_required'),'result_asset_id':nullable(U),'screened_at':nullable(T),'expires_at':nullable(T),'case_id':nullable(U)})
add('ScreeningCallback',{'event_id':U,'screening_id':U,'provider_ref':string(maxlen=160),'list_version':string(maxlen=160),'screened_at':T,'result':enum('clear','possible_match','confirmed_match','error','identity_conflict','edd_required'),'restricted_result_asset_id':U,'result_sha256':SHA})
add('AmlScreeningEntry',{**S['AmlScreening']['properties'],'kyc_submission_id':U,'scope':arr(enum('sanctions','terrorist_financing','pep','adverse_media'),0,4),'reason_code':string(maxlen=80),'restricted_identity_asset_id':nullable(U),'manual_required':B,'dispatch_state':nullable(enum('pending','leased','retry','done','dead_letter')),'dispatch_error_code':nullable(string(maxlen=80))})
add('AmlScreeningList',{'items':arr(ref('AmlScreeningEntry'),0,200),'next_cursor':nullable(U)})
# Synthetic codes from the S17.2 design. The approved lists are pending (BIZ-AML-01).
AML_ITEMS=arr(enum('identity_document','payer_relationship','source_of_funds','payment_account_ownership','business_relationship_purpose','other_document'),0,6)
AML_SCOPES=arr(enum('new_relationship','payment_refund','service_delivery'),0,3)
AML_CONDITIONS=arr({**string(maxlen=200),'minLength':1},0,10)
AML_RECOMMENDATION=enum('exclude_match','enhanced_review','restrict','maintain','unable_to_complete')
resource('AmlCase',{'customer_id':U,'application_id':U,'screening_ids':arr(U,0,50),'state':enum('open','under_review','escalated','cleared','rejected','closed'),'risk_level':enum('low','standard','high'),'assignee_id':nullable(U),'restricted_evidence_ids':arr(U,0,100),'opened_at':T,'next_review_due_at':nullable(T)})
add('AmlCaseScreening',{'id':U,'provider':string(maxlen=160),'list_version':nullable(string(maxlen=160)),'result':enum('possible_match','confirmed_match','identity_conflict','edd_required'),'policy_version':string(maxlen=80),'screened_at':T,'result_asset_id':nullable(U),'trigger':string(maxlen=80),'requested_at':T,'identity_asset_id':nullable(U),'identity_preview':nullable(string(maxlen=4000)),'result_preview':nullable(string(maxlen=4000))},['id','provider','list_version','result','policy_version','screened_at','result_asset_id'])
add('AmlCaseEvidencePreview',{'asset_id':U,'text':string(maxlen=4000)})
add('AmlCaseActionEntry',{'id':U,'actor_id':U,'action':string(maxlen=80),'reason_code':string(maxlen=80),'occurred_at':T,'note_asset_id':U,'due_at':nullable(T),'requested_items':AML_ITEMS,'recommendation':nullable(AML_RECOMMENDATION),'restriction_scope':AML_SCOPES,'release_conditions':AML_CONDITIONS,'related_case_id':nullable(U)},['id','actor_id','action','reason_code','occurred_at','note_asset_id'])
add('AmlOriginalDecision',{'case_id':U,'decision':nullable(enum('approve','deny')),'reason_code':nullable(string(maxlen=80)),'decided_at':nullable(T),'restriction_scope':AML_SCOPES,'release_conditions':AML_CONDITIONS})
add('AmlNeutralStatus',{'version':POS,'decision':enum('pending','approved','denied','expired'),'decided_at':nullable(T),'expires_at':nullable(T),'delivery':enum('pending','published','failed','not_recorded')})
add('AmlCustomerSubmission',{'version':POS,'state':enum('received','requires_information'),'received_at':T,'documents':arr(obj({'asset_id':U,'text':nullable(string(maxlen=4000))}),1,31)})
add('AmlThirdPartyPaymentReference',{'original_payment_id':U,'policy_version':string(maxlen=80)})
S['AmlCase']['properties'].update({'policy_status':enum('TBD'),'evidence_previews':{'type':'array','items':ref('AmlCaseEvidencePreview')},'screenings':{'type':'array','items':ref('AmlCaseScreening')},'third_party_payments':{'type':'array','items':ref('AmlThirdPartyPaymentReference')},'actions':{'type':'array','items':ref('AmlCaseActionEntry')},
 'triggers':arr(enum('new_match','data_conflict','enhanced_review','payment_exception','related_review'),0,5),
 'available_case_actions':arr(enum('record_investigation','request_edd','request_information','escalate','open_related_review','close_case'),0,6),
 'original_decision':nullable(ref('AmlOriginalDecision')),'neutral_status':nullable(ref('AmlNeutralStatus')),'customer_submission':nullable(ref('AmlCustomerSubmission'))})
add('AmlCheckStatus',{'application_id':U,'status':enum('pending','approved','denied')})
add('AmlCheckStatusList',{'items':arr(ref('AmlCheckStatus'),0,200),'next_cursor':nullable(U),'allowed_actions':arr(enum('refer_third_party_payment'),0,1)})
add('AmlPaymentReferralRequest',{'original_payment_id':U})
add('AmlPaymentReferralReceipt',{'status':enum('received')})
add('AmlActionRequest',{'action':enum('request_edd','request_information','escalate','record_investigation','record_filing_reference','open_related_review','close_case'),'reason_code':string(maxlen=80),'restricted_note_asset_id':U,'restricted_evidence_ids':arr(U,0,30),'due_at':nullable(T),'requested_items':AML_ITEMS,'recommendation':nullable(AML_RECOMMENDATION),'restriction_scope':AML_SCOPES},['action','reason_code','restricted_note_asset_id'])
add('AmlDecisionRequest',{'decision':enum('approve','deny','request_information'),'risk_level':enum('low','standard','high'),'reason_code':string(maxlen=80),'restricted_evidence_ids':arr(U,1,50),'independent_reviewer_id':nullable(U),'expires_at':nullable(T),'requested_items':AML_ITEMS,'restriction_scope':AML_SCOPES,'release_conditions':AML_CONDITIONS},['decision','risk_level','reason_code','restricted_evidence_ids'])
FILING_TEXT={'type':'string','minLength':1,'pattern':r'\S'}
FILING_REFS={**arr(U,1,100),'uniqueItems':True}
S['AmlFilingCommand']={'oneOf':[
 obj({'action':{'type':'string','const':'draft'},'content':FILING_TEXT,'restricted_evidence_ids':FILING_REFS}),
 obj({'action':{'type':'string','const':'correct'},'content':FILING_TEXT,'restricted_evidence_ids':FILING_REFS,'correction_of':POS}),
 obj({'action':enum('approve','return'),'revision':POS,'document_sha256':SHA,'reason':FILING_TEXT}),
 obj({'action':{'type':'string','const':'submit'},'revision':POS,'approval_sha256':SHA}),
 obj({'action':{'type':'string','const':'no_filing'},'reason':FILING_TEXT,'restricted_evidence_ids':FILING_REFS}),
]}
filing_channel={'tenant_id':U,'submission_id':U,'provider':string(maxlen=160),'approval_sha256':SHA}
filing_state=enum('draft','returned','approved','pending','accepted','correction_required')
filing_summary={'version':POS,'revision':POS,'state':filing_state,'document_sha256':SHA,'approval_sha256':nullable(SHA),'submission_id':nullable(U),
 'receipt':nullable(obj({**filing_channel,'receipt_id':string(maxlen=500),'outcome':enum('accepted','correction_required')}))}
add('AmlFilingSummary',filing_summary)
add('AmlNoFilingDecision',{'version':POS,'revision':{**nullable(POS),'description':'決定當時的最新稿版，未曾建稿時為 null'},'state':{'type':'string','const':'no_filing'},'reviewer_id':U,'decided_at':T,'reason':FILING_TEXT,'restricted_evidence_ids':FILING_REFS})
S['AmlFilingResult']={'oneOf':[ref('AmlFilingSummary'),ref('AmlNoFilingDecision')]}
add('AmlFilingRevision',{**filing_summary,
 'document':obj({'tenant_id':U,'case_id':U,'revision':POS,'maker_id':U,'created_at':T,'content':FILING_TEXT,
  'evidence':arr({**arr({'type':'string'},2,2),'description':'依序為資產 UUID 與全文 SHA-256'},1,100),'correction_of':nullable(POS),'original_receipt_id':nullable(string(maxlen=500))}),
 'decision':nullable(obj({'document_sha256':SHA,'reviewer_id':U,'decided_at':T,'case_version':POS,'decision':enum('approve','return'),'reason':FILING_TEXT})),
 'intent':nullable(obj({**filing_channel,'submitted_by':U,'submitted_at':T})),'received_at':nullable(T)})
add('AmlFilingHistory',{'version':POS,'revisions':{'type':'array','items':ref('AmlFilingRevision')},'no_filing_decisions':{'type':'array','items':ref('AmlNoFilingDecision'),'description':'由舊到新。主管沒有作過不申報決定時省略'}},['version','revisions'])
add('AmlFilingWorkItem',{'case_id':U,'application_id':U,'case_state':enum('open','under_review','escalated','cleared','rejected','closed'),'case_version':POS,'revision':nullable(POS),'state':enum('undecided','no_filing',*filing_state['enum']),'updated_at':T,'next_review_due_at':nullable(T)})
add('AmlFilingWorkList',{'items':arr(ref('AmlFilingWorkItem'),0,200),'next_cursor':nullable(U)})
resource('BusinessClearance',{'application_id':U,'customer_id':U,'decision':enum('pending','approved','denied','expired'),'decided_at':nullable(T),'expires_at':nullable(T),'policy_version':string(maxlen=80)})
# M05-06
add('CandidateCreate',{'external_event_id':U,'origin':enum('persona_autonomous','analyst_initiated'),'persona_ref':nullable(string(maxlen=160)),'pool_ref':nullable(string(maxlen=160)),'ticket_ref':ref('ExternalRef'),'plan_ref':nullable(ref('ExternalRef')),'artifact_ref':ref('ExternalRef'),'artifact_content_sha256':SHA,'evidence_bundle_refs':arr(ref('ExternalRef'),1,100),'source_created_at':T,'source_available_at':T,'source_committed_at':nullable(T),'data_scope':{'type':'string','const':'research_only'},'provenance_snapshot_asset_id':U,'license_scope_ref':string(maxlen=160)},['external_event_id','origin','ticket_ref','artifact_ref','artifact_content_sha256','evidence_bundle_refs','source_created_at','source_available_at','data_scope','provenance_snapshot_asset_id','license_scope_ref'])
resource('ResearchCandidate',{'external_event_id':U,'origin':enum('persona_autonomous','analyst_initiated'),'artifact_ref':ref('ExternalRef'),'artifact_content_sha256':SHA,'evidence_bundle_refs':arr(ref('ExternalRef'),1,100),'state':enum('received','validating','accepted','quarantined','rejected'),'source_created_at':T,'source_available_at':T,'received_at':T,'review_case_id':nullable(U),'validation_failure_codes':arr(string(maxlen=80),0,30)})
add('CandidateValidationRequest',{'observed_content_sha256':SHA,'evidence_access_confirmed':B,'license_scope_confirmed':B,'source_snapshot_asset_id':U})
# UX4-CATALOG.  These are source *references*, never a way to edit Pantheon
# trades, positions or fund ownership from LongGood.
add('CatalogLegalEntity',{'external_id':string(maxlen=256),'legal_name':string(maxlen=240),'jurisdiction':string(maxlen=80),'source_ref':ref('ExternalRef')})
add('CatalogPool',{'external_id':string(maxlen=256),'capital_owner':{'type':'string','const':'pantheon_investment_company'},'member_assets_included':{'type':'boolean','const':False},'source_ref':ref('ExternalRef')})
add('CatalogAgent',{'external_id':string(maxlen=256),'source_ref':ref('ExternalRef')})
add('CatalogPortfolio',{'external_id':string(maxlen=256),'display_name':string(maxlen=240),'strategy_category':string(maxlen=120),'market':string(maxlen=120),'portfolio_kind':{'type':'string','const':'model'},'source_ref':ref('ExternalRef')})
add('CatalogRiskSnapshot',{'as_of':T,'risk_level':enum('low','moderate','high','very_high'),'source_ref':ref('ExternalRef')})
add('CatalogPerformanceSnapshot',{'as_of':T,'period_start':T,'period_end':T,'return_bps':{'type':'integer','minimum':-1000000,'maximum':1000000},'verified':B,'source_ref':ref('ExternalRef'),
 'fee_basis':string('績效的費用口徑；缺少時不得以實績宣稱',240),'trade_evidence_ref':string('支持績效的交易證據引用；缺少時不得以實績宣稱')},
 ['as_of','period_start','period_end','return_bps','verified','source_ref'])
add('CatalogDisplayRights',{'evidence_ref':string('公司可對客展示此來源的授權依據'),'source_ref':ref('ExternalRef')})
add('CatalogClientDescription',{'version':string(maxlen=80),'risk_disclosure_version':string(maxlen=80),'text':string(maxlen=12000)})
catalog_intake={'external_event_id':U,'external_version':POS,'source_occurred_at':T,'legal_entity':ref('CatalogLegalEntity'),'pool':ref('CatalogPool'),'agent':ref('CatalogAgent'),'portfolio':ref('CatalogPortfolio'),'risk_snapshot':ref('CatalogRiskSnapshot'),'performance_snapshot':ref('CatalogPerformanceSnapshot'),'client_description':ref('CatalogClientDescription')}
add('PortfolioCatalogIntake',{**catalog_intake,'display_rights':ref('CatalogDisplayRights')},list(catalog_intake))
# Fresh copies keep this module's shared values from renumbering every YAML anchor below.
def fresh(value): return json.loads(json.dumps(value))
CATALOG_EXISTING=enum('keep_active','manual_review','stop_new_advice')
CATALOG_REFS=arr(U,0,500)
CATALOG_CHANGE=enum('description_correction','material_change')
CATALOG_EXCLUSION=enum('contract_terminated','member_unsubscribed','pending_individual_review')
add('CatalogPauseScope',{'new_subscriptions':enum('pause','stop'),'existing_services':CATALOG_EXISTING,'follow_up_owner':string(maxlen=120),
 'contract_basis_ref':string(),'notification_plan_ref':string()},['new_subscriptions','existing_services'],'新訂閱與既有服務分開限制。停止特定新建議須附契約依據與通知方案。')
add('CatalogTreatmentPlan',{'existing_services':CATALOG_EXISTING,'pending_applications':enum('reassess','hold'),'contract_basis_ref':string(),'notification_plan_ref':string()},
 d='重大變更對受影響客戶的處理方式。沒有移轉到其他模型的選項。')
add('CatalogResumeScope',{'new_subscriptions':enum('resume','keep_paused'),'existing_services':enum('resume_verified','keep_paused'),'replay_stale_signals':{'type':'boolean','const':False}})
add('CatalogServiceExclusion',{'service_ref':U,'reason':CATALOG_EXCLUSION})
add('CatalogNonResumableService',{'service_ref':U,'reason':CATALOG_EXCLUSION,'resumable':{'type':'boolean','const':False},'in_service_impact':B})
catalog_resume={'pause_review_id':U,'research_review_id':U,'service_impact_sha256':nullable(SHA),'resume_scope':ref('CatalogResumeScope'),
 'resumed_service_refs':CATALOG_REFS,'non_resumable_services':arr(ref('CatalogNonResumableService'),0,500),
 'deferred_application_refs':CATALOG_REFS,'withheld_delivery_refs':CATALOG_REFS,'replay_stale_signals':{'type':'boolean','const':False}}
catalog_resume_evidence={'restored_state':enum('pending_product','pending_research','pending_compliance','approved'),'source_recovery_evidence_ref':string(),
 'source_freshness_valid_until':T,'policy_decision_refs':obj({'data_freshness':string(),'display_rights':string()})}
add('CatalogReviewDetails',{'effective_at':T,'change_classification':CATALOG_CHANGE,'treatment_plan':ref('CatalogTreatmentPlan'),'pause_scope':ref('CatalogPauseScope'),
 'follow_up_owner':string(maxlen=120),'contract_basis_ref':string(),'notification_plan_ref':string(),'affected_service_refs':nullable(CATALOG_REFS),
 'affected_application_refs':nullable(CATALOG_REFS),'pending_delivery_refs':nullable(CATALOG_REFS),
 'resume':obj({**catalog_resume,'retained_existing_services':CATALOG_EXISTING}),**catalog_resume,**catalog_resume_evidence,
 'sync_key':U,'target':enum('published','withdrawn'),'recorded_at':T},[],'該決定除理由外所固定的內容；未記錄的項目不出現。')
add('CatalogReviewRecord',{'id':U,'actor_id':U,'role':enum('product_operator','research_supervisor','compliance_reviewer','compliance_supervisor'),'action':enum('product_verified','research_verified','compliance_approved','request_changes','pause','resume','external_sync_accepted','external_sync_rejected'),'reason_code':string(maxlen=80),'evidence_ref':string(maxlen=500),'decided_at':T,'note':nullable(string(maxlen=4000)),'details':ref('CatalogReviewDetails')},
 ['id','actor_id','role','action','reason_code','evidence_ref','decided_at','note'])
catalog_record={'portfolio_ref':string(maxlen=256),'portfolio_name':string(maxlen=240),'strategy_category':string(maxlen=120),'market':string(maxlen=120),'agent_ref':string(maxlen=256),'pool_ref':string(maxlen=256),'pool_legal_entity_name':string(maxlen=240),'snapshot_version':POS,'listing_state':enum('pending_product','pending_research','pending_compliance','approved','changes_requested','paused','quarantined','snapshot_retained'),'integrity_codes':arr(string(maxlen=100),0,30),'source_occurred_at':T,'risk_as_of':T,'risk_level':enum('low','moderate','high','very_high'),'performance_period_start':T,'performance_period_end':T,'performance_as_of':T,'performance_return_bps':{'type':'integer','minimum':-1000000,'maximum':1000000},'performance_verified':B,'description_version':string(maxlen=80),'risk_disclosure_version':string(maxlen=80),'published_listing_version':nullable(POS),'source_snapshot_sha256':SHA,'client_description':string(maxlen=12000),'source_refs':obj({'legal_entity':nullable(ref('ExternalRef')),'pool':nullable(ref('ExternalRef')),'agent':nullable(ref('ExternalRef')),'portfolio':nullable(ref('ExternalRef')),'risk_snapshot':nullable(ref('ExternalRef')),'performance_snapshot':nullable(ref('ExternalRef'))}),'reviews':arr(ref('CatalogReviewRecord'),0,100)}
catalog_facts={'performance_fee_basis':string(maxlen=240),'performance_trade_evidence_ref':string(),'display_rights':ref('CatalogDisplayRights'),
 'description_revision':{'type':'integer','minimum':2,'description':'同一來源快照的說明版次；收件原文不帶此欄'},'effective_at':T,
 'change_classification':enum('routine_snapshot','description_correction','material_change'),'changed_fields':arr(string(maxlen=100),0,20),
 'baseline':obj({'record_id':U,'snapshot_version':POS,'description_revision':POS,'risk_level':enum('low','moderate','high','very_high')}),
 'source_change':obj({'record_id':U,'snapshot_version':POS,'description_revision':POS,'received_at':T},desc='送審後出現、使本版決定失效的較新修訂'),
 'published_record_id':U,
 'service_restriction':obj({'new_subscriptions':enum('open','pause','stop'),'existing_services':CATALOG_EXISTING,'snapshot_version':POS,'review_id':nullable(U),'follow_up_owner':nullable(string(maxlen=120))},desc='新訂閱與既有服務是兩個獨立狀態'),
 'external_sync_status':{**enum('not_connected','pending','accepted','rejected'),'description':'對外目錄同步與核定分開；只有 accepted 是已證實的結果'},
 'customer_visible':{**B,'description':'僅在具同步收據且為目前生效版時為 true'}}
resource('PortfolioCatalogRecord',{**catalog_record,**catalog_facts},list(catalog_record))
page('PortfolioCatalogPage','PortfolioCatalogRecord')
catalog_impact_group=obj({'count':{'type':'integer','minimum':0},'items':arr(obj({'id':U,'version':POS}),0,500)})
add('PortfolioServiceImpact',{'tenant_id':U,'record_id':U,'portfolio_ref':string(maxlen=256),'version':POS,'snapshot_version':POS,'source_snapshot_sha256':SHA,
 'published_listing_version':nullable(POS),'status':enum('known','unknown'),'reason':nullable(enum('unavailable','expired','incomplete','unverified')),
 'pending_decisions':arr(enum('change_classification','new_subscription_handling','existing_service_handling','pending_application_handling','pending_delivery_handling'),2,5),
 'association_snapshot':nullable(obj({'source_version':POS,'observed_at':T,'valid_until':T,'complete':{'type':'boolean','const':True}})),
 'active_services':nullable(catalog_impact_group),'pending_applications':nullable(catalog_impact_group),'pending_deliveries':nullable(catalog_impact_group),
 'non_resumable_services':nullable(obj({'count':{'type':'integer','minimum':0},'items':arr(obj({'id':U,'version':POS,'reason':enum('contract_terminated','member_unsubscribed')}),0,500)})),
 'preview_sha256':nullable(SHA)})
catalog_resume_source=obj({'record_id':U,'version':POS,'snapshot_version':POS,'source_snapshot_sha256':SHA,'listing_state':catalog_record['listing_state'],'received_at':T,'integrity_codes':arr(string(maxlen=100),0,30)})
CATALOG_CONDITION=enum('pause_release','current_approval','source_recovery','risk_level','product_review','research_review','compliance_review','service_links','data_freshness','display_rights')
add('PortfolioResumeReadiness',{'tenant_id':U,'portfolio_ref':string(maxlen=256),'paused_source':catalog_resume_source,'action_source':nullable(catalog_resume_source),
 'restriction_retained':B,'open_conditions':arr(CATALOG_CONDITION,0,10),'pending_roles':arr(string(maxlen=80),0,4),
 'conditions':arr(obj({'condition':CATALOG_CONDITION,'status':enum('satisfied','unmet','unknown'),'reason':nullable(string(maxlen=80)),'source':catalog_resume_source,
  'review':nullable(ref('CatalogReviewRecord')),'pending_role':nullable(string(maxlen=80)),'details':{'type':'object','description':'該條件的時點或版本'}}),10,10),
 'service_impact':ref('PortfolioServiceImpact'),'as_of':T})
catalog_command_binding={'expected_portfolio_ref':string(maxlen=256),'expected_source_snapshot_sha256':SHA}
add('PortfolioResumeRiskConfirmation',{**catalog_command_binding,'pause_review_id':U,'reason_code':string(maxlen=80),'evidence_ref':string(),'note':nullable(string(maxlen=4000))},
 [*catalog_command_binding,'pause_review_id','reason_code','evidence_ref'])
add('PortfolioResumeRequest',{**catalog_command_binding,'reason_code':string(maxlen=80),'evidence_ref':string(),'pause_review_id':U,'research_review_id':nullable(U),
 'source_recovery_evidence_ref':nullable(string()),'source_freshness_valid_until':nullable(T),
 'policy_decision_refs':obj({'data_freshness':nullable(string()),'display_rights':nullable(string())},[]),'service_impact_sha256':nullable(SHA),'resume_scope':ref('CatalogResumeScope'),
 'resumed_service_refs':CATALOG_REFS,'excluded_service_refs':arr(ref('CatalogServiceExclusion'),0,500),'note':nullable(string(maxlen=4000))},
 [*catalog_command_binding,'reason_code','evidence_ref','pause_review_id','resume_scope'])
resource('PortfolioResumeReceipt',{**catalog_record,**catalog_facts,'resume_summary':obj({**catalog_resume,**catalog_resume_evidence,'resume_review_id':U})},[*catalog_record,'resume_summary'])
add('PortfolioDescriptionRevisionRequest',{'client_description':obj({'version':string(maxlen=80),'risk_disclosure_version':string(maxlen=80),'text':string(maxlen=12000)}),'reason_code':string(maxlen=80),'evidence_ref':string()})
add('PortfolioSyncCheckRequest',{},d='不接受欄位；查詢對象由路徑與 If-Match 決定。')
resource('PortfolioSyncCheckResult',{**catalog_record,**catalog_facts,'sync_check':obj({'result':enum('accepted','rejected','unknown'),'reason':nullable(enum('no_receipt','not_connected','unavailable','unverified'))})},[*catalog_record,'sync_check'])
add('PortfolioCatalogReviewRequest',{'action':enum('product_verified','research_verified','compliance_approved','request_changes','pause'),'reason_code':string(maxlen=80),'evidence_ref':string(maxlen=500),'note':nullable(string(maxlen=4000)),
 'change_classification':{**CATALOG_CHANGE,'description':'僅限 research_verified；可提高為重大變更，不可降低'},
 'effective_at':{**T,'description':'僅限 compliance_approved；不得早於核定當下'},'treatment_plan':ref('CatalogTreatmentPlan'),
 'pause_scope':ref('CatalogPauseScope'),'service_impact_sha256':{**SHA,'description':'核定或限制當下所見的服務影響摘要'},
 'resume_scope':ref('CatalogResumeScope'),'resumed_service_refs':CATALOG_REFS,'excluded_service_refs':arr(ref('CatalogServiceExclusion'),0,500)},['action','reason_code','evidence_ref'])
add('MemberPortfolioCatalogEntry',{'id':U,'portfolio_ref':string(maxlen=256),'portfolio_name':string(maxlen=240),'strategy_category':string(maxlen=120),'market':string(maxlen=120),'agent_ref':string(maxlen=256),'pool_ref':string(maxlen=256),'pool_legal_entity_name':string(maxlen=240),'snapshot_version':POS,'listing_version':POS,'description_revision':POS,'effective_at':T,'source_occurred_at':T,'risk_as_of':T,'risk_level':enum('low','moderate','high','very_high'),'performance_period_start':T,'performance_period_end':T,'performance_as_of':T,'performance_return_bps':nullable({'type':'integer','minimum':-1000000,'maximum':1000000}),'performance_verified':{**B,'description':'缺費用口徑或交易證據時為 false，且不提供報酬數值'},'description_version':string(maxlen=80),'risk_disclosure_version':string(maxlen=80),'client_description':string(maxlen=12000)})
page('MemberPortfolioCatalogPage','MemberPortfolioCatalogEntry')
resource('ReviewCase',{'candidate_id':U,'current_artifact_ref':ref('ExternalRef'),'current_report_version_id':nullable(U),'state':enum('queued','assigned','under_review','revision_requested','ready_to_sign','signed','rejected','stale'),'assignee_id':nullable(U),'professional_reviewer_id':nullable(U),'compliance_review_required':B,'pending_revision_ids':arr(U,0,30),'source_version_stale':B})
add('ConversationRequest',{'candidate_id':U,'artifact_ref':ref('ExternalRef'),'existing_conversation_ref':nullable(ref('ExternalRef')),'allowed_evidence_refs':arr(ref('ExternalRef'),1,100),'purpose':enum('review','revision','counter_analysis','evidence_request')})
resource('Conversation',{'review_case_id':U,'external_conversation_ref':ref('ExternalRef'),'scoped_artifact_ref':ref('ExternalRef'),'status':enum('opening','active','closed','failed'),'audit_transcript_asset_id':nullable(U)})
add('RevisionRequest',{'conversation_id':U,'base_artifact_ref':ref('ExternalRef'),'base_content_sha256':SHA,'instructions':string(maxlen=12000),'required_evidence_refs':arr(ref('ExternalRef'),0,100),'requested_output':enum('revised_report','additional_evidence','counter_analysis','message_draft')})
resource('Revision',{'review_case_id':U,'conversation_id':U,'base_artifact_ref':ref('ExternalRef'),'state':enum('queued','running','completed','failed','stale','cancelled'),'result_artifact_ref':nullable(ref('ExternalRef')),'result_content_sha256':nullable(SHA),'requested_by':U,'completed_at':nullable(T)})
add('RevisionCallback',{'event_id':U,'revision_id':U,'conversation_ref':ref('ExternalRef'),'base_artifact_ref':ref('ExternalRef'),'result_artifact_ref':nullable(ref('ExternalRef')),'result_content_sha256':nullable(SHA),'status':enum('completed','failed'),'completed_at':T,'transcript_snapshot_asset_id':U},['event_id','revision_id','conversation_ref','base_artifact_ref','status','completed_at','transcript_snapshot_asset_id'])
# M07-08
add('ReportCreate',{'review_case_id':U,'title':string(maxlen=200),'instrument_refs':arr(ref('InstrumentRef'),1,50),'report_type':enum('initial','update','exit','supplement','correction'),'preceding_report_id':nullable(U)},['review_case_id','title','instrument_refs','report_type'])
add('InstrumentRef',{'market':string(maxlen=40),'instrument_code':string(maxlen=40),'instrument_type':enum('equity','etf','fund','bond','other_approved')})
resource('AdvisoryReport',{'review_case_id':U,'title':string(maxlen=200),'instrument_refs':arr(ref('InstrumentRef'),1,50),'report_type':enum('initial','update','exit','supplement','correction'),'current_version_id':nullable(U),'state':enum('draft','active','withdrawn','archived')})
add('ChannelText',{'channel':enum('legendflow','line','sms','email'),'locale':enum('zh-TW'),'body':string(maxlen=12000),'body_sha256':SHA,'template_version':string(maxlen=80),'recommendation_version_ids':arr(U,1,50)},d='完整具實質投資建議的文字需先納入審查簽章包；簽後只可替換已核定的無實質變動傳輸欄位。')
add('AudiencePolicy',{'policy_id':U,'policy_version':string(maxlen=80),'service_codes':arr(string(maxlen=80),1,30),'required_entitlement_state':{'type':'string','const':'active'},'restriction_policy_version':string(maxlen=80),'audience_policy_sha256':SHA})
add('DecisionSignatureScope',{'decision_case_id':U,'event_id':U,'event_sha256':SHA,'portfolio_kind':enum('model','member'),'portfolio_ref':string(maxlen=100),'instrument':obj({'market':string(maxlen=40),'instrument_code':string(maxlen=40)}),'data_at':T,'decided_at':T})
add('ReportVersionCreate',{'source_candidate_id':U,'source_artifact_ref':ref('ExternalRef'),'decision_scope':nullable(ref('DecisionSignatureScope')),'report_asset_id':U,'report_content_sha256':SHA,'evidence_snapshot_asset_ids':arr(U,1,100),'recommendation_version_ids':arr(U,1,50),'channel_texts':arr(ref('ChannelText'),1,8),'audience_policy':ref('AudiencePolicy'),'valid_from':T,'valid_until':T,'supersedes_version_id':nullable(U)},['source_candidate_id','source_artifact_ref','report_asset_id','report_content_sha256','evidence_snapshot_asset_ids','recommendation_version_ids','channel_texts','audience_policy','valid_from','valid_until'])
resource('ReportVersion',{'report_id':U,'version_number':POS,'source_candidate_id':U,'source_artifact_ref':ref('ExternalRef'),'decision_scope':nullable(ref('DecisionSignatureScope')),'report_asset_id':U,'report_content_sha256':SHA,'bundle_manifest_asset_id':nullable(U),'bundle_manifest_sha256':nullable(SHA),'signed_file_sha256':nullable(SHA),'state':enum('draft','in_review','changes_requested','ready_to_sign','signature_pending','signed','superseded','withdrawn'),'channel_texts':arr(ref('ChannelText'),1,8),'audience_policy':ref('AudiencePolicy'),'valid_from':T,'valid_until':T,'frozen_at':nullable(T),'signed_at':nullable(T),'signature_id':nullable(U),'required_review_ids':arr(U,0,10)})
add('ReportReviewRequest',{'review_type':enum('professional','compliance'),'decision':enum('approve','request_changes','reject'),'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'review_policy_version':string(maxlen=80),'checklist_result_asset_id':U,'reason_code':string(maxlen=80)})
resource('ReviewDecision',{'report_version_id':U,'review_type':enum('professional','compliance'),'decision':enum('approve','request_changes','reject'),'reviewer_id':U,'reviewed_at':T,'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'checklist_result_asset_id':U})
add('FreezeReportRequest',{'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'required_review_ids':arr(U,1,10),'canonicalization':{'type':'string','const':'RFC8785'}})
add('AnalystSignatureRequest',{'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'credential_id':U,'required_review_ids':arr(U,1,10),'signing_intent_confirmed':{'type':'boolean','const':True}})
add('AnalystSignatureCallback',{'event_id':U,'signature_request_id':U,'provider_session_ref':string(maxlen=160),'report_version_id':U,'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'signed_asset_id':U,'signed_file_sha256':SHA,'signer_subject_ref':string(maxlen=256),'signed_at':T,'verification_evidence_asset_id':U,'verification_result':enum('verified','failed'),'certificate_chain_asset_id':nullable(U),'trusted_timestamp_asset_id':nullable(U)},['event_id','signature_request_id','provider_session_ref','report_version_id','report_content_sha256','bundle_manifest_sha256','signed_asset_id','signed_file_sha256','signer_subject_ref','signed_at','verification_evidence_asset_id','verification_result'])
add('SignatureRevocationRequest',{'reason_code':string(maxlen=80),'evidence_asset_id':U,'effective_at':T,'notify_recipients':B})
resource('SignatureRevocation',{'signature_id':U,'reason_code':string(maxlen=80),'evidence_asset_id':U,'effective_at':T,'revoked_by':U,'publication_withdrawal_event_id':U})
add('RecommendationSeriesCreate',{'instrument_ref':ref('InstrumentRef'),'strategy_scope_ref':string(maxlen=160),'research_origin_ref':ref('ExternalRef')})
resource('RecommendationSeries',{'instrument_ref':ref('InstrumentRef'),'strategy_scope_ref':string(maxlen=160),'state':enum('open','closed','withdrawn'),'latest_version_id':nullable(U)})
add('RecommendationVersionCreate',{'action':enum('entry','update','exit','hold','correction'),'rationale':string(maxlen=12000),'supporting_report_version_ids':arr(U,1,20),'valid_from':T,'valid_until':T,'supersedes_version_id':nullable(U)},['action','rationale','supporting_report_version_ids','valid_from','valid_until'])
resource('RecommendationVersion',{'series_id':U,'version_number':POS,'action':enum('entry','update','exit','hold','correction'),'rationale_asset_id':U,'supporting_report_version_ids':arr(U,1,20),'state':enum('draft','under_review','signed','expired','withdrawn'),'valid_from':T,'valid_until':T,'supersedes_version_id':nullable(U)})
resource('Publication',{'report_version_id':U,'signature_id':U,'recommendation_version_ids':arr(U,1,50),'bundle_manifest_sha256':SHA,'state':enum('queued','publishing','published','partially_failed','expired','corrected','withdrawn'),'created_from_signature_event_id':U,'audience_snapshot_id':U,'recipient_count':{'type':'integer','minimum':0},'published_at':nullable(T),'valid_until':T,'correction_publication_id':nullable(U),'withdrawal_reason_code':nullable(string(maxlen=80))})
S['Publication']['properties']['audience']=obj({'kind':enum('research','model','member'),'portfolio_ref':{'type':'string','maxLength':100},'snapshot_sha256':SHA,'rule_version':string(maxlen=80),'stopped':{'type':'integer','minimum':0}})
add('PublicationWithdrawal',{'reason_code':string(maxlen=80),'evidence_asset_id':U,'notify_recipients':B,'notice_template_version':string(maxlen=80)})
add('PublicationCorrection',{'replacement_publication_id':U,'replacement_report_version_id':U,'reason_code':string(maxlen=80)})
# M09
add('MemberFeedItem',{'publication_id':U,'recommendation_series_id':U,'recommendation_version_id':U,'action':enum('entry','update','exit','hold','correction'),'approved_text':string(maxlen=12000),'body_sha256':SHA,'report_version_ids':arr(U,1,20),'published_at':T,'valid_until':T,'state':enum('published','corrected','withdrawn'),'correction_publication_id':nullable(U)})
add('AccessTicket',{'report_version_id':U,'download_url':{'type':'string','format':'uri','pattern':'^https://'},'expires_at':T,'content_sha256':SHA,'audit_access_id':U},d='票證最長120秒，兌換時再次確認subject/權限；URL不可放日誌或事件。')
add('ChannelBindingRequest',{'channel':enum('line','sms','email'),'verified_channel_proof_ref':U,'service_delivery_enabled':B})
resource('ChannelBinding',{'customer_id':U,'channel':enum('line','sms','email'),'masked_destination':string(maxlen=200),'state':enum('verified','unsubscribed','blocked','revoked'),'service_delivery_enabled':B})
add('CommunicationPreferenceRequest',{'channel':enum('legendflow','line','sms','email'),'purpose':enum('service','marketing'),'enabled':B,'consent_id':U})
resource('CommunicationPreference',{'customer_id':U,'channel':enum('legendflow','line','sms','email'),'purpose':enum('service','marketing'),'enabled':B,'consent_id':U})
resource('Delivery',{'publication_id':U,'customer_id':U,'channel':enum('legendflow','line','sms','email'),'content_sha256':SHA,'state':enum('queued','accepted','sent','delivered','failed','expired','suppressed','unknown'),'provider_message_ref':nullable(string(maxlen=200)),'attempt_count':{'type':'integer','minimum':0},'accepted_at':nullable(T),'sent_at':nullable(T),'delivered_at':nullable(T),'read_at':nullable(T),'read_capability':enum('unsupported','supported','unknown'),'last_entitlement_decision_id':nullable(U),'last_error_code':nullable(string(maxlen=100))})
S['Delivery']['properties'].update({
 'link_status':enum('readable','unreadable','not_entitled','withdrawn','corrected','revoked','changed','unavailable'),
 'link_checked_at':T,'entitlement_checked_at':T,
 'link_check_available':B,'adoption_status':enum('unknown','adopted','not_adopted'),
 'purpose':enum('service','marketing','corrected_notice','withdrawn_notice'),
 'report_version_id':U,'publication_state':nullable(enum('published','withdrawn','corrected')),
 'correction_publication_id':nullable(U),
 'entitlement_id':U,'entitlement_version':nullable(POS),'replaces_delivery_id':nullable(U),
 'dead_letter':obj({'id':U,'version':POS,'event_id':U}),
 'receipts':{'type':'array','items':obj({'id':U,'event_id':U,'state':enum('accepted','sent','delivered','failed','read'),
   'occurred_at':T,'received_at':T,'asset_id':U,'sha256':SHA,'applied':{'type':'boolean'}})},
})
add('DeliveryReceiptRequest',{'event_id':U,'provider_message_ref':string(maxlen=200),'delivery_id':U,'provider_sequence':nullable({'type':'integer','minimum':0}),'provider_status':enum('accepted','sent','delivered','failed','read'),'provider_occurred_at':T,'provider_receipt_asset_id':U},['event_id','provider_message_ref','delivery_id','provider_status','provider_occurred_at','provider_receipt_asset_id'])
add('ReconciliationRequest',{'reason_code':string(maxlen=80),'last_known_provider_message_ref':nullable(string(maxlen=200))},['reason_code'])
add('RedriveRequest',{'reason_code':string(maxlen=80),'expected_event_id':U,'approved_by':U,'revalidate_entitlement':{'type':'boolean','const':True},'revalidate_content_expiry':{'type':'boolean','const':True}})
# M10
add('OpportunityCreate',{'customer_id':U,'type':enum('new_subscription','renewal','upgrade','retention','reactivation'),'service_code':string(maxlen=80),'contract_id':nullable(U),'reason_code':string(maxlen=80),'owner_id':U,'due_at':T},['customer_id','type','service_code','reason_code','owner_id','due_at'])
resource('Opportunity',{'customer_id':U,'type':enum('new_subscription','renewal','upgrade','retention','reactivation'),'service_code':string(maxlen=80),'owner_id':U,'state':enum('open','qualified','proposal','awaiting_customer','converted','lost','suppressed'),'contract_id':nullable(U),'due_at':T,'converted_at':nullable(T)})
add('SalesActivityCreate',{'activity_type':enum('two_way_message','completed_call','meeting','needs_resolution','proposal','follow_up'),'occurred_at':T,'customer_response_evidence_id':nullable(U),'activity_evidence_asset_id':U,'needs_summary':string(maxlen=2000),'next_action':string(maxlen=500),'next_action_due_at':T,'outcome':enum('contacted','needs_identified','proposal_requested','follow_up','declined','converted')},['activity_type','occurred_at','activity_evidence_asset_id','needs_summary','next_action','next_action_due_at','outcome'])
resource('SalesActivity',{'opportunity_id':U,'customer_id':U,'actor_id':U,'activity_type':enum('two_way_message','completed_call','meeting','needs_resolution','proposal','follow_up'),'occurred_at':T,'evidence_asset_id':U,'qualifies_for_attribution':B,'attribution_review_reason':nullable(string(maxlen=80))})
add('NextActionRequest',{'owner_id':U,'action_type':enum('call','message','meeting','complete_documents','renewal_offer','upgrade_assessment','resolve_issue'),'due_at':T,'reason_code':string(maxlen=80),'note':string(maxlen=2000)},['owner_id','action_type','due_at','reason_code'])
resource('CrmWorkItem',{'customer_id':U,'opportunity_id':nullable(U),'worklist':enum('incomplete_application','pending_review','unpaid','renewal','upgrade','retention','reactivation','company_pool'),'owner_id':nullable(U),'action_type':string(maxlen=80),'due_at':T,'state':enum('open','in_progress','completed','suppressed','cancelled'),'reason_codes':arr(string(maxlen=80),1,20),'evidence_refs':arr(U,0,20),'suggestion_origin':enum('rule','llm','human'),'suppression_applied':B})
add('ConversionClaim',{'application_id':U,'contract_id':U,'finance_transaction_ref':U,'sales_activity_ids':arr(U,1,50),'conversion_type':enum('new_subscription','renewal','upgrade','reactivation'),'claimed_salesperson_id':U,'reason_code':string(maxlen=80)})
resource('Conversion',{'customer_id':U,'opportunity_id':U,'contract_id':U,'conversion_type':enum('new_subscription','renewal','upgrade','reactivation'),'claimed_salesperson_id':U,'approved_salesperson_id':nullable(U),'state':enum('claimed','under_review','approved','rejected','disputed','reversed'),'evidence_activity_ids':arr(U,1,50),'decision_at':nullable(T),'finance_transaction_ref':U})
add('ConversionDecision',{'decision':enum('approve','reject','dispute'),'reason_code':string(maxlen=80),'approved_salesperson_id':nullable(U),'qualifying_activity_ids':arr(U,0,50),'causality_evidence_asset_id':U},['decision','reason_code','causality_evidence_asset_id'])
add('SuppressionRequest',{'customer_id':U,'scope':enum('marketing_contact','sales_contact','all_nonessential_contact'),'reason_category':enum('opt_out','open_complaint','refund_pending','customer_request','restricted_process'),'reason_ref':U,'expires_at':nullable(T)})
resource('Suppression',{'customer_id':U,'scope':enum('marketing_contact','sales_contact','all_nonessential_contact'),'reason_category':enum('opt_out','open_complaint','refund_pending','customer_request','restricted_process'),'active':B,'expires_at':nullable(T)})
add('FunnelMetric',{'stage':enum('lead','application_started','customer_signed','due_diligence','accepted','paid','active','renewal','upgrade','churn'),'count':{'type':'integer','minimum':0},'cohort_key':string(maxlen=160),'service_code':string(maxlen=80),'period_start':D,'period_end':D})
add('FunnelMetrics',{'items':arr(ref('FunnelMetric'),0,500),'as_of':T,'attribution_policy_version':string(maxlen=80),'data_complete_through':T})
# M11
add('MaintenanceAssignmentRequest',{'salesperson_id':U,'effective_from':T,'reason_code':string(maxlen=80),'previous_assignment_id':nullable(U),'handoff_evidence_asset_id':nullable(U)},['salesperson_id','effective_from','reason_code'])
resource('MaintenanceAssignment',{'customer_id':U,'salesperson_id':U,'valid_from':T,'valid_until':nullable(T),'reason_code':string(maxlen=80),'state':enum('active','released','departure','superseded'),'source_pool_entry_id':nullable(U),'commission_entitlement_granted':{'type':'boolean','const':False}})
resource('PoolEntry',{'customer_id':U,'entered_at':T,'entry_reason':enum('unassigned_web','employee_departure','paid_service_lapse','manual_release'),'paid_service_lapse_started_at':nullable(T),'state':enum('available','claimed','suppressed'),'claimed_by':nullable(U),'policy_version':string(maxlen=80)})
add('PoolClaimRequest',{'salesperson_id':U,'first_contact_due_at':T,'reason_code':string(maxlen=80)})
add('EmployeeDepartureRequest',{'employee_id':U,'effective_at':T,'hr_evidence_asset_id':U,'reason_code':string(maxlen=80)})
add('DepartureReceipt',{'departure_id':U,'employee_id':U,'effective_at':T,'assignments_closed':{'type':'integer','minimum':0},'pool_entries_created':{'type':'integer','minimum':0},'access_revocation_event_id':U})
add('PoolEvaluationRequest',{'as_of':T,'policy_version':string(maxlen=80),'dry_run':B,'customer_ids':arr(U,0,1000)},['as_of','policy_version','dry_run'])
add('PoolEvaluationResult',{'evaluation_id':U,'policy_version':string(maxlen=80),'dry_run':B,'rule_status':enum('proposed','approved'),'evaluated_count':{'type':'integer','minimum':0},'eligible_count':{'type':'integer','minimum':0},'blocked_count':{'type':'integer','minimum':0},'evidence_export_asset_id':U})
# M12
add('CommissionPolicyCreate',{'policy_code':string(maxlen=80),'effective_from':T,'effective_until':nullable(T),'base_pool_rate':nullable({'type':'string','pattern':r'^(?:0(?:\.\d{1,6})?|1(?:\.0{1,6})?)$'}),'marketing_year_1':{'type':'string','const':'1.0'},'marketing_year_2':{'type':'string','const':'0.5'},'marketing_year_3_auto':{'type':'string','const':'0.25'},'assisted_marketing_share':{'type':'string','const':'0.3'},'assisted_sales_share':{'type':'string','const':'0.7'},'allocation_interpretation':enum('unresolved','marketing_decay_only','whole_pool_decay'),'age_anchor':enum('unresolved','first_paid_effective_start'),'service_lineage_rule':enum('unresolved','sticky_assisted_share','transaction_only_share'),'year3_assisted_marketing_rule':enum('unresolved','zero_unless_continuous_auto','approved_custom_rule'),'pool_policy_version':string(maxlen=80),'recognition_policy_version':string(maxlen=80),'rounding_mode':enum('ROUND_HALF_UP','ROUND_HALF_EVEN'),'rounding_scale':{'type':'integer','minimum':0,'maximum':6},'notes':string(maxlen=4000)},['policy_code','effective_from','base_pool_rate','marketing_year_1','marketing_year_2','marketing_year_3_auto','assisted_marketing_share','assisted_sales_share','allocation_interpretation','age_anchor','service_lineage_rule','year3_assisted_marketing_rule','pool_policy_version','recognition_policy_version','rounding_mode','rounding_scale'])
for name in ('CatalogDisplayRights','CatalogPauseScope','CatalogTreatmentPlan','CatalogServiceExclusion','CatalogNonResumableService','CatalogReviewDetails','PortfolioServiceImpact',
 'PortfolioResumeReadiness','PortfolioResumeRiskConfirmation','PortfolioResumeRequest','PortfolioResumeReceipt','PortfolioDescriptionRevisionRequest','PortfolioSyncCheckResult'):S[name]=fresh(S[name])
for name in ('PortfolioCatalogRecord','PortfolioCatalogReviewRequest'):
 S[name]['properties']={k:v if k in {**catalog_record,'id':0,'tenant_id':0,'version':0,'created_at':0,'updated_at':0,'allowed_actions':0} else fresh(v) for k,v in S[name]['properties'].items()}
resource('CommissionPolicy',{'policy_code':string(maxlen=80),'state':enum('draft','proposed','approved','retired'),'effective_from':T,'effective_until':nullable(T),'base_pool_rate':nullable({'type':'string','pattern':r'^(?:0(?:\.\d{1,6})?|1(?:\.0{1,6})?)$'}),'allocation_interpretation':enum('unresolved','marketing_decay_only','whole_pool_decay'),'age_anchor':enum('unresolved','first_paid_effective_start'),'service_lineage_rule':enum('unresolved','sticky_assisted_share','transaction_only_share'),'year3_assisted_marketing_rule':enum('unresolved','zero_unless_continuous_auto','approved_custom_rule'),'full_policy_asset_id':U,'policy_sha256':SHA,'approved_by':nullable(U),'approved_at':nullable(T),'unresolved_parameters':arr(string(maxlen=80),0,30)})
add('PolicyApprovalRequest',{'decision':enum('approve','reject'),'policy_sha256':SHA,'approved_base_pool_rate':{'type':'string','pattern':r'^(?:0(?:\.\d{1,6})?|1(?:\.0{1,6})?)$'},'parameter_decision_evidence_asset_id':U,'effective_from':T,'reason_code':string(maxlen=80)})
add('CommissionRunRequest',{'policy_id':U,'period_start':D,'period_end':D,'revenue_cutoff_at':T,'recognition_ids':arr(U,0,10000),'assumption_overrides_asset_id':nullable(U)},['policy_id','period_start','period_end','revenue_cutoff_at'])
add('CommissionLine',{'recognition_id':U,'contract_id':U,'customer_id':U,'basis':ref('Money'),'base_pool_rate':DEC,'base_pool':ref('Money'),'marketing_share':DEC,'marketing_age_coefficient':DEC,'sales_share':DEC,'marketing_award':ref('Money'),'sales_award':ref('Money'),'company_retained':ref('Money'),'conversion_id':nullable(U),'marketing_attribution_id':nullable(U),'salesperson_id':nullable(U),'policy_id':U,'rule_trace_codes':arr(string(maxlen=80),1,30)},d='每列需滿足 marketing+sales+company=base_pool；退款額不能重複扣除預收負債退回。')
add('CommissionPreview',{'preview_id':U,'policy_id':U,'lines':arr(ref('CommissionLine'),0,10000),'live_payable':{'type':'boolean','const':False},'unapproved_assumptions':arr(string(maxlen=300),0,100),'control_total':ref('Money')})
resource('CommissionRun',{'policy_id':U,'period_start':D,'period_end':D,'revenue_cutoff_at':T,'state':enum('queued','calculating','calculated','review_pending','approved','rejected','exported','failed'),'basis_total':ref('Money'),'pool_total':ref('Money'),'marketing_total':ref('Money'),'sales_total':ref('Money'),'company_retained_total':ref('Money'),'prepared_by':U,'approved_by':nullable(U),'entry_count':{'type':'integer','minimum':0},'exception_count':{'type':'integer','minimum':0}})
resource('CommissionEntry',{'run_id':U,'calculation':ref('CommissionLine'),'recipient_type':enum('marketing','sales','company_retained'),'recipient_id':nullable(U),'amount':ref('Money'),'state':enum('calculated','approved','exported','adjusted'),'original_entry_id':nullable(U)})
add('CommissionAdjustmentRequest',{'original_entry_id':U,'refund_id':U,'attributable_recognition_id':U,'adjustment_amount':ref('Money'),'reason_code':string(maxlen=80),'evidence_asset_id':U})
resource('CommissionAdjustment',{'original_entry_id':U,'refund_id':U,'original_recipient_id':nullable(U),'amount':ref('Money'),'reason_code':string(maxlen=80),'state':enum('proposed','approved','disputed','exported'),'payroll_offset_allowed':B})
add('PayoutBatchRequest',{'approved_run_ids':arr(U,1,100),'payout_period':{'type':'string','pattern':'^\\d{4}-\\d{2}$'},'payroll_mapping_version':string(maxlen=80)})
resource('PayoutBatch',{'run_ids':arr(U,1,100),'state':enum('prepared','approval_pending','approved','exported','acknowledged','failed'),'total':ref('Money'),'line_count':{'type':'integer','minimum':0},'export_asset_id':nullable(U),'control_sha256':SHA})
# M13
add('ServiceCaseCreate',{'customer_id':nullable(U),'intake_channel':enum('web','line','email','phone','onsite'),'category':enum('application','contract','access','research_question','billing','refund','complaint','technical','other'),'subject':string(maxlen=200),'description':string(maxlen=12000),'original_content_asset_id':nullable(U),'contract_id':nullable(U),'publication_id':nullable(U),'payment_id':nullable(U),'priority':enum('normal','high','urgent')},['intake_channel','category','subject','description','priority'])
resource('ServiceCase',{'customer_id':nullable(U),'intake_channel':enum('web','line','email','phone','onsite'),'category':enum('application','contract','access','research_question','billing','refund','complaint','technical','other'),'subject':string(maxlen=200),'state':enum('new','triaged','assigned','waiting_customer','waiting_internal','resolved','closed','reopened'),'priority':enum('normal','high','urgent'),'assignee_id':nullable(U),'maintenance_owner_id':nullable(U),'first_response_due_at':T,'resolution_due_at':T,'sla_paused_reason':nullable(string(maxlen=80)),'linked_contract_id':nullable(U),'linked_publication_id':nullable(U),'linked_refund_id':nullable(U)})
add('CaseInteractionCreate',{'channel':enum('web','line','email','phone','onsite'),'direction':enum('inbound','outbound','internal'),'occurred_at':T,'content_asset_id':U,'summary':string(maxlen=4000),'publication_reference_ids':arr(U,0,20),'recording_consent_evidence_id':nullable(U)},['channel','direction','occurred_at','content_asset_id','summary'])
resource('CaseInteraction',{'case_id':U,'channel':enum('web','line','email','phone','onsite'),'direction':enum('inbound','outbound','internal'),'occurred_at':T,'recorded_by':U,'content_asset_id':U,'summary':string(maxlen=4000),'publication_reference_ids':arr(U,0,20)})
add('CaseEscalationRequest',{'target_queue':enum('analyst','finance','compliance','technical','service_supervisor'),'reason_code':string(maxlen=80),'due_at':T,'minimum_necessary_context_asset_id':U})
CASE_SERVICE_ORIGIN=enum('contract_service','annual_review','professional_request','consented_event_followup')
FULFILLMENT_OUTCOME=enum('research_explained','review_completed','request_addressed','follow_up_required')
SERVICE_MINUTES={'type':'integer','minimum':1,'maximum':1440}
S['ServiceCaseCreate']['properties'].update({'service_origin':nullable(CASE_SERVICE_ORIGIN),'contact_consent_id':nullable(U),'contract_service_id':nullable(U)})
S['ServiceCase']['properties'].update({'work_queue':enum('advisory','support'),'service_origin':nullable(CASE_SERVICE_ORIGIN),
    'contract_service_id':nullable(U),'handoff_queue':nullable(S['CaseEscalationRequest']['properties']['target_queue']),
    'eligible_handlers':{'type':'array','items':ref('ServiceEligibleHandler')},'handoff_context_asset_id':nullable(U)})
S['CaseEscalationRequest']['properties']['target_actor_id']=nullable(U)
S['CaseInteractionCreate']['properties']['external_message_id']=nullable(string(maxlen=200))
add('ServiceEligibleHandler',{'actor_id':U,'label':string(maxlen=160)})
add('ServiceFulfillmentRequest',{'occurred_at':T,'minutes_spent':SERVICE_MINUTES,'outcome':FULFILLMENT_OUTCOME,'outcome_summary':string(maxlen=2000),
    'publication_id':nullable(U),'contract_service_id':nullable(U),'work_source_id':nullable(string(maxlen=200)),
    'time_correction_reason':nullable(string(maxlen=400))},['occurred_at','minutes_spent','outcome','outcome_summary'])
add('ServiceFulfillment',{'id':U,'case_id':U,'contract_id':nullable(U),'contract_service_id':nullable(U),'entitlement_id':nullable(U),'performed_by':U,
    'occurred_at':T,'recorded_at':T,'minutes_spent':SERVICE_MINUTES,'outcome':FULFILLMENT_OUTCOME,'outcome_summary':string(maxlen=2000),
    'publication_id':nullable(U),'report_version_id':nullable(U),'work_source_id':nullable(string(maxlen=200)),
    'source_minutes':nullable(SERVICE_MINUTES),'correction_reason':nullable(string(maxlen=400)),'corrects_id':nullable(U),'superseded_by':nullable(U),
    'allowed_actions':arr(enum('correct_fulfillment_time'),0,1)},d='allowed_actions 逐筆計算；只有原執行人可校正自己尚未被取代的紀錄。')
page('ServiceFulfillmentPage','ServiceFulfillment')
# UX5-SERVICE. The case keeps its own words and references. Owning modules supply the current state.
S['ServiceCaseCreate']['properties'].update({'delivery_id':nullable(U),'activity_id':nullable(U)})
CASE_CATEGORY,CASE_PRIORITY,CASE_STATE=(S['ServiceCase']['properties'][name] for name in ('category','priority','state'))
OWNER_STATE=string('權責模組目前狀態；unavailable 表示暫時讀不到，不代表沒有。',40)
WHOLE={'type':'integer','minimum':0}
add('CaseEvent',{'action':string(maxlen=40),'occurred_at':T,'actor_id':U,'target_queue':nullable(S['CaseEscalationRequest']['properties']['target_queue']),
    'restricted':B,'reason_code':nullable(string(maxlen=80)),'note':nullable(string(maxlen=4000)),
    'next_step':nullable(string(maxlen=400)),'next_step_due_at':nullable(T)},d='受限事項只顯示已轉交及對象，不含原因。')
add('CaseResolutionRecord',{'resolution_code':string(maxlen=80),'resolution_summary':string(maxlen=4000),'resolved_by':U,'resolved_at':T,
    'customer_notice_evidence_id':U,'linked_refund_id':nullable(U),'follow_up_due_at':nullable(T)})
add('CaseResearchState',{'question':string(maxlen=2000),'scope':string(maxlen=1000),'state':enum('pending','answered'),'requested_by':U,'requested_at':T,
    'previous_publication_id':nullable(U),'publication_id':nullable(U),'answered_at':nullable(T)})
add('CaseResearch',{'publication_id':nullable(U),'state':nullable(OWNER_STATE),'title':nullable(string(maxlen=200)),'report_version_id':nullable(U),
    'valid_until':nullable(T),'withdrawal_reason':nullable(string(maxlen=80)),'review_case_id':nullable(U),
    'replacement_publication_id':nullable(U),'request':nullable(ref('CaseResearchState'))},d='publication_id 保留客戶當時收到的版本；更正版另列於 replacement_publication_id。')
add('RelatedCase',{'id':U,'case_number':string(maxlen=80),'relation':enum('original','joined','possible_duplicate'),'subject':string(maxlen=200),
    'state':CASE_STATE,'intake_channel':enum('web','line','email','phone','onsite'),'created_at':T})
add('WorkSession',{'source_id':string(maxlen=200),'performed_by':U,'occurred_at':T,'minutes':SERVICE_MINUTES,'recorded':B},d='通話或會議紀錄量得的時間；頁面停留時間不是來源。')
add('ServiceCaseContext',{'description':string(maxlen=12000),'original_content_asset_id':nullable(U),'events':arr(ref('CaseEvent'),0,5000),
    'resolutions':arr(ref('CaseResolutionRecord')),'progress':nullable(ref('CaseEvent')),
    'contract':nullable(obj({'id':U,'state':OWNER_STATE,'ended_at':nullable(T)})),'payment':nullable(obj({'id':U,'state':OWNER_STATE})),
    'refund':nullable(obj({'id':nullable(U),'state':OWNER_STATE})),
    'delivery':nullable(obj({'id':U,'state':OWNER_STATE,'affected_at':T,'recovered_at':nullable(T)})),
    'research':nullable(ref('CaseResearch')),'related_cases':arr(ref('RelatedCase')),'work_sessions':nullable(arr(ref('WorkSession'))),
    'activity':nullable(obj({'id':U,'title':string(maxlen=200),'scheduled_at':T,'state':enum('planned','cancelled')}))},
    d='只在員工讀取單一案件時提供，會員介面不含此欄位。')
S['ServiceCase']['properties']['context']=ref('ServiceCaseContext')
add('CaseProgressRequest',{'note':string(maxlen=4000),'next_step':string(maxlen=400),'next_step_due_at':nullable(T),'category':nullable(CASE_CATEGORY),
    'priority':nullable(CASE_PRIORITY),'contract_id':nullable(U),'payment_id':nullable(U)},['note','next_step'])
add('CaseReturnRequest',{'reason_code':string(maxlen=80),'note':string(maxlen=4000)})
add('CaseOriginalRequest',{'original_case_id':U,'reason_code':string(maxlen=80)})
add('CaseResearchRequest',{'question':string(maxlen=2000),'scope':string(maxlen=1000)})
add('FulfillmentCorrectionRequest',{'minutes_spent':SERVICE_MINUTES,'reason':string(maxlen=400)})
REVIEW_ACTION=enum('scheduled','rescheduled','no_response')
add('ServiceAnnualReviewUpdate',{'action':REVIEW_ACTION,'appointment_at':T,'reason':string(maxlen=200),'notice_id':U},['action'])
add('ServiceAnnualReviewStep',{'action':enum('scheduled','rescheduled','no_response','completed','declined'),'actor_id':U,'recorded_at':T,'assignee_id':nullable(U),
    'appointment_at':nullable(T),'reason':nullable(string(maxlen=200)),'notice_id':nullable(U),'fulfillment_id':nullable(U)})
REVIEW_STATUS=enum('pending','scheduled','rescheduled','no_response','completed','declined')
add('ServiceAnnualReview',{'case_id':U,'version':POS,'case_state':CASE_STATE,'assignee_id':nullable(U),'contract_id':U,'contract_service_id':U,
    'obligation_id':string(maxlen=200),'cycle_id':string(maxlen=200),'source_version':POS,'event_id':U,'initial_due_at':T,'status':REVIEW_STATUS,
    'corrections':arr(obj({'event_id':U,'source_version':POS,'due_at':T,'reason':string(maxlen=200)})),'history':arr(ref('ServiceAnnualReviewStep'),0,5000)})
add('ServiceScheduleItem',{'case_id':U,'version':POS,'case_state':CASE_STATE,'customer_id':U,'contract_id':U,'obligation_id':string(maxlen=200),
    'cycle_id':string(maxlen=200),'purpose':string(maxlen=200),'views':arr(enum('open','unscheduled','waiting_customer','blocked','ended'),1,5),
    'review_status':REVIEW_STATUS,'initial_due_at':T,'due_at':T,'service_ends_at':T,'appointment_at':nullable(T),'last_reason':nullable(string(maxlen=200)),
    'assignee_id':nullable(U),'assignee_qualified':nullable(B),
    'capacity':enum('open','exceeded','unassigned','unqualified','unavailable','closed'),'open_slots':arr(T,0,20),
    'entitlement':obj({'id':U,'used_count':WHOLE}),'publication_id':nullable(U)})
add('ServiceSchedulePage',{'items':arr(ref('ServiceScheduleItem'),0,200),'next_cursor':nullable(string(maxlen=1024)),'as_of':T,'total_estimate':WHOLE,
    'source_state':enum('complete','incomplete','unavailable'),'missing_obligations':nullable(WHOLE)})
COST_GAP=string('仍缺的成本依據。',80)
add('ServiceCostAllocation',{'activity_id':string(maxlen=200),'source_id':string(maxlen=200),'version':POS,'policy_version':string(maxlen=200),'share_labor':B,
    'amount':nullable(DEC),'budget':nullable(DEC),'estimate':nullable(DEC),'weight':WHOLE,'denominator':WHOLE,'share':nullable(DEC),'basis_sha256':SHA})
add('ServiceCostItem',{'fulfillment_id':U,'version':POS,'contract_id':nullable(U),'contract_service_id':nullable(U),'entitlement_id':nullable(U),'performed_by':U,
    'occurred_at':T,'recorded_at':T,'minutes_spent':SERVICE_MINUTES,
    'rate':nullable(obj({'source_id':string(maxlen=200),'version':POS,'per_minute':DEC,'valid_from':T,'valid_until':T})),
    'allocations':arr(ref('ServiceCostAllocation')),'labor':nullable(DEC)})
add('ServiceCosts',{'case_id':U,'customer_id':nullable(U),'method':string(maxlen=80),'finance_version':nullable(POS),'currency':nullable({'type':'string','pattern':'^[A-Z]{3}$'}),
    'status':enum('actual','estimated','unknown'),'gaps':arr(COST_GAP,0,20),'budget':nullable(DEC),'estimate':nullable(DEC),
    'items':arr(ref('ServiceCostItem'),0,5000),'total':nullable(DEC),'revision':nullable(SHA)},d='estimated 只表示共同費用未結；total 在全部依據齊備前為 null。')
ATTENDANCE,FOLLOW_UP=enum('attended','absent','unknown'),enum('granted','declined','unknown')
ATTENDANCE_FACT={'attendance':ATTENDANCE,'follow_up':FOLLOW_UP,'contact_consent_id':nullable(U)}
add('ActivityAttendanceRevision',{**ATTENDANCE_FACT,'reason':string(maxlen=400),'evidence_asset_id':U,'recorded_by':U,'recorded_at':T})
add('ActivityParticipant',{'customer_id':U,'contract_id':U,'contract_service_id':U,'entitlement_id':U,**ATTENDANCE_FACT,
    'revisions':arr(ref('ActivityAttendanceRevision'))})
resource('ServiceActivity',{'state':enum('planned','cancelled'),'title':string(maxlen=200),'scheduled_at':T,'publication_id':U,'report_version_id':U,'budget':ref('Money'),
    'participants':arr(ref('ActivityParticipant'),1,500),'attended_count':WHOLE,'absent_count':WHOLE,'unknown_count':WHOLE,'cancel_reason':nullable(string(maxlen=400))})
page('ServiceActivityPage','ServiceActivity')
add('ServiceActivityCreate',{'title':string(maxlen=200),'scheduled_at':T,'publication_id':U,'budget':ref('Money'),
    'participants':arr(obj({'customer_id':U,'contract_id':U,'contract_service_id':nullable(U)},['customer_id','contract_id']),1,500)})
add('ActivityAttendanceRequest',{'customer_id':U,'attendance':ATTENDANCE,'follow_up':FOLLOW_UP,'evidence_asset_id':U,'reason':string(maxlen=400),
    'contact_consent_id':nullable(U)},['customer_id','attendance','follow_up','evidence_asset_id','reason'])
add('ActivityCancellationRequest',{'reason':string(maxlen=400)})

add('ResponseDraftRequest',{'knowledge_version':string(maxlen=80),'approved_source_refs':arr(U,1,30),'intent':enum('status','procedure','approved_report_explanation','billing_explanation'),'requested_tone':enum('professional','concise'),'model_policy_version':string(maxlen=80),
    'text':string('指派承辦人撰寫的回覆；未提供時由標準知識起草。',8000),'publication_id':nullable(U),'contains_new_advice':B},
    ['knowledge_version','approved_source_refs','intent','requested_tone','model_policy_version'])
resource('ResponseDraft',{'case_id':U,'state':enum('queued','drafted','requires_human','blocked','failed'),'text':nullable(string(maxlen=12000)),'citations':arr(U,0,30),'model_version':string(maxlen=100),'prompt_version':string(maxlen=100),'contains_new_investment_judgment':B,'publication_id':nullable(U),'send_authorized':{'type':'boolean','const':False}})
add('CaseResolutionRequest',{'resolution_code':string(maxlen=80),'resolution_summary':string(maxlen=4000),'customer_notice_evidence_id':U,'linked_refund_id':nullable(U),'follow_up_due_at':nullable(T)},['resolution_code','resolution_summary','customer_notice_evidence_id'])
# M14
add('InvoiceLineCreate',{'contract_service_id':U,'service_code':string(maxlen=80),'service_period_start':D,'service_period_end':D,'quantity':{'type':'integer','minimum':1},'untaxed_service_amount':ref('Money'),'tax_amount':ref('Money'),'tax_code':string(maxlen=40),'tax_mapping_version':string(maxlen=80)})
add('InvoiceCreate',{'customer_id':U,'contract_id':U,'invoice_date':D,'due_date':D,'lines':arr(ref('InvoiceLineCreate'),1,100),'invoice_type':enum('service','prepayment','adjustment')})
resource('Invoice',{'customer_id':U,'contract_id':U,'invoice_date':D,'due_date':D,'state':enum('draft','issued','partially_paid','paid','voided','credited'),'untaxed_service_amount':ref('Money'),'tax_amount':ref('Money'),'total_amount':ref('Money'),'lines':arr(ref('InvoiceLineCreate'),1,100)})
add('PaymentIntentCreate',{'application_id':U,'invoice_id':nullable(U),'amount':ref('Money'),'method':enum('card','bank_transfer','approved_wallet'),'return_route':enum('application_progress','member_billing')},['application_id','amount','method','return_route'])
resource('PaymentIntent',{'application_id':U,'provider_intent_ref':string(maxlen=160),'state':enum('pending','authorized','paid','failed','expired'),'checkout_url':{'type':'string','format':'uri','pattern':'^https://'},'amount':ref('Money'),'expires_at':T})
add('PaymentCallback',{'event_id':U,'provider_transaction_ref':string(maxlen=200),'payment_intent_id':U,'status':enum('authorized','paid','failed','disputed'),'amount':ref('Money'),'provider_occurred_at':T,'evidence_asset_id':U,
    'payer_ref':string('供應商判定付款人不是契約客戶時才傳送的不透明代碼，不含姓名或帳號。',160)},
    ['event_id','provider_transaction_ref','payment_intent_id','status','amount','provider_occurred_at','evidence_asset_id'])
add('SettlementImportRequest',{'provider':string(maxlen=80),'batch_ref':string(maxlen=160),'settlement_date':D,'statement_asset_id':U,'statement_sha256':SHA,'declared_gross':ref('Money'),'declared_fee':ref('Money'),'declared_net':ref('Money'),'declared_count':{'type':'integer','minimum':0},'format_version':string(maxlen=80)})
resource('SettlementImport',{'provider':string(maxlen=80),'batch_ref':string(maxlen=160),'state':enum('received','parsing','matched','exceptions','rejected'),'settlement_date':D,'matched_count':{'type':'integer','minimum':0},'exception_count':{'type':'integer','minimum':0},'gross':ref('Money'),'fee':ref('Money'),'net':ref('Money')})
resource('ReconciliationItem',{'settlement_id':U,'payment_id':nullable(U),'difference_type':enum('unmatched_payment','unmatched_settlement','amount_mismatch','duplicate','fee_mismatch','timing','third_party_payer'),'expected_amount':ref('Money'),'actual_amount':ref('Money'),'state':enum('open','investigating','resolved','escalated'),'owner_id':nullable(U),'resolved_by':nullable(U)})
add('ReconciliationResolution',{'decision':enum('match','correct_mapping','accept_timing','reject','escalate'),'payment_id':nullable(U),'reason_code':string(maxlen=80),'evidence_asset_id':U},['decision','reason_code','evidence_asset_id'])
add('RevenueRunRequest',{'period_start':D,'period_end':D,'recognition_policy_version':string(maxlen=80),'cutoff_at':T,'dry_run':B,'adjustment':ref('PeriodAdjustmentBasis')},['period_start','period_end','recognition_policy_version','cutoff_at','dry_run'])
resource('RevenueRun',{'period_start':D,'period_end':D,'recognition_policy_version':string(maxlen=80),'state':enum('queued','calculated','review_pending','approved','posted','failed'),'recognized_untaxed_total':ref('Money'),'deferred_remaining':ref('Money'),'entry_count':{'type':'integer','minimum':0},'exception_count':{'type':'integer','minimum':0},'journal_ids':arr(U,0,10000)})
add('RefundAllocation',{'invoice_line_ref':U,'recognition_id':nullable(U),'unearned_amount':ref('Money'),'earned_reversal_amount':ref('Money'),'tax_adjustment_amount':ref('Money')},d='unearned_amount與earned_reversal_amount分開；獎金只扣已進計獎基礎的earned reversal。')
add('RefundCreate',{'customer_id':U,'contract_id':U,'original_payment_id':U,'case_id':nullable(U),'reason_code':string(maxlen=80),'requested_amount':ref('Money'),'allocations':arr(ref('RefundAllocation'),1,100),'calculation_policy_version':string(maxlen=80),'customer_request_evidence_id':U},['customer_id','contract_id','original_payment_id','reason_code','requested_amount','allocations','calculation_policy_version','customer_request_evidence_id'])
resource('Refund',{'customer_id':U,'contract_id':U,'original_payment_id':U,'state':enum('requested','calculated','approval_pending','approved','submitted','confirmed','failed','reconciliation_required','accounting_adjusted','closed','rejected'),'requested_amount':ref('Money'),'approved_amount':nullable(ref('Money')),'allocations':arr(ref('RefundAllocation'),1,100),'prepared_by':U,'approved_by':nullable(U),'provider_refund_ref':nullable(string(maxlen=200)),'confirmed_at':nullable(T)})
add('RefundExecutionRequest',{'approval_record_id':U,'original_payment_id':U,'provider_idempotency_key':string(maxlen=128),'last_provider_status':enum('not_submitted','confirmed_absent')})
add('RefundCallback',{'event_id':U,'refund_id':U,'provider_refund_ref':string(maxlen=200),'status':enum('confirmed','failed','pending'),'amount':ref('Money'),'provider_occurred_at':T,'evidence_asset_id':U})
add('AccountingExportRequest',{'period_start':D,'period_end':D,'journal_ids':arr(U,1,10000),'account_mapping_version':string(maxlen=80),'tax_mapping_version':string(maxlen=80),'export_format':enum('csv_v1','json_v1')})
resource('AccountingExport',{'state':enum('prepared','approved','exported','partially_acknowledged','acknowledged','failed'),'account_mapping_version':string(maxlen=80),'tax_mapping_version':string(maxlen=80),'debit_total':ref('Money'),'credit_total':ref('Money'),'entry_count':{'type':'integer','minimum':0},'export_asset_id':nullable(U),'export_sha256':nullable(SHA),'acknowledgement_ref':nullable(string(maxlen=160))})
add('ExportAckRequest',{'event_id':U,'external_batch_ref':string(maxlen=160),'export_sha256':SHA,'status':enum('accepted','partial','rejected'),'accepted_journal_ids':arr(U,0,10000),'rejected_journal_ids':arr(U,0,10000),'rejection_evidence_asset_id':nullable(U)})
resource('AuditEvent',{'actor_id':nullable(U),'actor_type':enum('staff','customer','service'),'action':string(maxlen=160),'aggregate_type':string(maxlen=80),'aggregate_id':U,'occurred_at':T,'correlation_id':U,'outcome':enum('success','denied','failed'),'evidence_asset_ids':arr(U,0,50),'before_sha256':nullable(SHA),'after_sha256':nullable(SHA),'classification':enum('internal','customer_confidential','aml_restricted','research_confidential')})
add('EvidenceExportRequest',{'scope':enum('customer','application','contract','publication','commission_run','refund'),'subject_id':U,'purpose':enum('internal_audit','regulatory_exam','complaint_investigation','litigation'),'include_restricted_aml':B,'approval_record_id':U,'expires_at':T})
resource('EvidenceExport',{'scope':string(maxlen=80),'subject_id':U,'state':enum('queued','building','ready','failed','expired'),'manifest_asset_id':nullable(U),'export_asset_id':nullable(U),'manifest_sha256':nullable(SHA),'expires_at':T,'requester_id':U})
add('LegalHoldRequest',{'scope':enum('customer','contract','publication','commission_run','refund','record_set'),'subject_ids':arr(U,1,1000),'reason_code':string(maxlen=80),'authority_evidence_asset_id':U,'review_due_at':T})
resource('LegalHold',{'scope':string(maxlen=80),'subject_ids':arr(U,1,1000),'state':enum('active','released'),'reason_code':string(maxlen=80),'authority_evidence_asset_id':U,'created_by':U,'review_due_at':T})
add('ControlExceptionRequest',{'control_code':string(maxlen=80),'severity':enum('low','medium','high','critical'),'description':string(maxlen=4000),'evidence_asset_ids':arr(U,1,50),'remediation_owner_id':U,'due_at':T})
resource('ControlException',{'control_code':string(maxlen=80),'severity':enum('low','medium','high','critical'),'state':enum('open','remediating','ready_for_review','closed','reopened'),'remediation_owner_id':U,'due_at':T,'closed_by':nullable(U),'closure_evidence_id':nullable(U)})
# Core query and approval loops: no module must require direct DB edits for operations.
op('M01','get','/customer-merges','list_customer_merges',None,'MergeCasePage','列出等待異人覆核的身分合併案件','cms_supervisor')
op('M01','get','/customer-merges/{merge_case_id}','get_customer_merge',None,'MergeCase','查詢合併證據與原始主檔關係','cms_operator,cms_supervisor')
op('M03','get','/documents/{asset_id}/status','get_document_status',None,'DocumentStatus','查詢本人或受權文件的隔離掃描狀態','kyc_reviewer','customer')
op('M06','get','/revision-requests/{revision_id}','get_revision_request',None,'Revision','查詢Servant非同步修訂進度及版本','analyst,analyst_reviewer')
op('M10','get','/crm/opportunities','list_opportunities',None,'OpportunityPage','依owner與客戶scope檢視機會清單','sales,sales_supervisor')
op('M10','get','/crm/opportunities/{opportunity_id}','get_opportunity',None,'Opportunity','查詢具體業務機會與狀態','sales,sales_supervisor')
op('M11','get','/customers/{customer_id}/ownership-history','get_ownership_history',None,'MaintenanceAssignmentPage','查看有效期間與交接歷史，不以現owner覆寫舊獎金','sales,sales_supervisor')
op('M12','get','/commissions/payout-batches/{batch_id}','get_commission_payout_batch',None,'PayoutBatch','查詢薪酬匯出、核准及接收狀態','payroll_operator,commission_approver')
op('M12','post','/commissions/payout-batches/{batch_id}/approval','approve_commission_payout_batch','Decision','PayoutBatch','薪酬輸出由不同人核准與原run控制總額對比','commission_approver',cas=True)
op('M12','post','/commissions/payout-batches/{batch_id}/acknowledgement','acknowledge_commission_payout_batch','PayoutAckRequest','PayoutBatch','記錄薪酬接收結果，部分成功不重複發放','payroll_adapter','integration',202)
op('M13','get','/service-response-drafts/{draft_id}','get_service_response_draft',None,'ResponseDraft','取回草稿及引用供客服覆核或原撰稿人查閱',service_case_readers)
op('M14','get','/finance/revenue-runs/{run_id}','get_revenue_run',None,'RevenueRun','檢視收入攤認批次與控制總額','finance_operator,finance_checker')
op('M14','post','/finance/revenue-runs/{run_id}/approval','approve_revenue_run','RevenueApprovalRequest','RevenueRun','異人核准攤認批次，核准後才能過帳及產生獎金基礎','finance_checker',cas=True)
op('M14','get','/finance/refunds/{refund_id}','get_refund',None,'Refund','查詢退款、對帳與收入沖回進度','finance_operator,service_agent,finance_checker,refund_service')
op('M14','get','/finance/accounting-exports/{export_id}','get_accounting_export',None,'AccountingExport','查詢會計匯出hash與部分接收回覆','finance_operator,finance_checker')
op('M14','get','/audit/evidence-exports/{export_id}','get_evidence_export',None,'EvidenceExport','查詢稽核匯出與到期票證流程','internal_auditor')
op('M14','post','/audit/legal-holds/{hold_id}/release','release_legal_hold','LegalHoldReleaseRequest','LegalHold','依權威解除證據保全，不能由排程自行解除','compliance_supervisor',cas=True)
op('M14','post','/audit/control-exceptions/{exception_id}/actions','act_on_control_exception','ControlExceptionActionRequest','ControlException','改善承辦與獨立稽核覆核保留歷程','control_remediation_owner,internal_auditor',cas=True)
add('DocumentStatus',{'asset_id':U,'scan_status':enum('pending','clean','rejected'),'rejection_code':nullable(enum('malware','mime_mismatch','oversized','invalid_format')),'scanned_at':nullable(T),'classification':enum('customer_confidential','aml_restricted','research_confidential','internal')})
add('PayoutAckRequest',{'event_id':U,'external_batch_ref':string(maxlen=160),'control_sha256':SHA,'status':enum('accepted','partial','rejected'),'accepted_entry_ids':arr(U,0,10000),'rejected_entry_ids':arr(U,0,10000),'acknowledgement_evidence_id':U})
add('RevenueApprovalRequest',{'decision':enum('approve','reject'),'calculation_manifest_sha256':SHA,'reason_code':string(maxlen=80),'review_evidence_id':U})
S['RevenueRun']['properties']['calculation_manifest_sha256']=SHA
S['RevenueRun']['required'].append('calculation_manifest_sha256')
add('LegalHoldReleaseRequest',{'reason_code':string(maxlen=80),'release_authority_evidence_id':U,'independent_approver_id':U,'effective_at':T})
add('ControlExceptionActionRequest',{'action':enum('add_remediation_evidence','request_closure','approve_closure','reject_closure','reopen'),'reason_code':string(maxlen=80),'evidence_asset_ids':arr(U,1,50),'note':string(maxlen=4000)},['action','reason_code','evidence_asset_ids'])
op('M13','post','/service-cases/{case_id}/responses','send_service_response','ServiceResponseRequest','ServiceResponse','核定精確草稿或低風險固定模板後由本平台送出客服回覆','service_agent,service_supervisor,service_response_service','staff_or_service',202,True)
op('M13','get','/service-responses/{response_id}','get_service_response',None,'ServiceResponse','查詢客服回覆之排程、接受、送達或未知結果','service_agent,service_supervisor')
op('M13','post','/webhooks/service-response-receipts','receive_service_response_receipt','ServiceResponseReceipt','CallbackReceipt','接收客服回覆渠道receipt，不能用outbound紀錄冒充送達','service_messaging_adapter','integration',202)
add('ServiceResponseRequest',{'draft_id':U,'draft_content_sha256':SHA,'channel_binding_id':U,'channel':enum('web','line','email','sms'),'approval_mode':enum('human_reviewed','approved_low_risk_template'),'approval_id':U,'template_version':string(maxlen=80),'publication_reference_ids':arr(U,0,20),'valid_until':T},['draft_id','draft_content_sha256','channel_binding_id','channel','approval_mode','approval_id','template_version','publication_reference_ids','valid_until'])
resource('ServiceResponse',{'case_id':U,'draft_id':U,'content_sha256':SHA,'channel_binding_id':U,'channel':enum('web','line','email','sms'),'approval_mode':enum('human_reviewed','approved_low_risk_template'),'approval_id':U,'state':enum('queued','accepted','sent','delivered','failed','unknown','cancelled','expired'),'provider_message_ref':nullable(string(maxlen=200)),'accepted_at':nullable(T),'sent_at':nullable(T),'delivered_at':nullable(T),'read_at':nullable(T),'valid_until':T,'outbound_interaction_id':nullable(U)})
add('ServiceResponseReceipt',{'event_id':U,'response_id':U,'provider_message_ref':string(maxlen=200),'provider_status':enum('accepted','sent','delivered','failed','read'),'provider_occurred_at':T,'provider_receipt_asset_id':U})
op('M13','post','/service-response-drafts/{draft_id}/approval','approve_service_response_draft','ServiceResponseApprovalRequest','ServiceResponseApproval','對固定草稿做人工核定或可信固定模板規則核定，產生server approval record','service_agent,service_supervisor,service_response_service','staff_or_service',201,True)
add('ServiceResponseApprovalRequest',{'draft_content_sha256':SHA,'decision':enum('approve','reject'),'approval_mode':enum('human_reviewed','approved_low_risk_template'),'template_version':string(maxlen=80),'policy_version':string(maxlen=80),'reason_code':string(maxlen=80),'publication_reference_ids':arr(U,0,20),'valid_until':T})
resource('ServiceResponseApproval',{'draft_id':U,'draft_content_sha256':SHA,'decision':enum('approve','reject'),'approval_mode':enum('human_reviewed','approved_low_risk_template'),'reviewer_id':U,'template_version':string(maxlen=80),'policy_version':string(maxlen=80),'evidence_asset_id':U,'approved_at':T,'valid_until':T})
for schema_name in ('ChannelBindingRequest','ChannelBinding','CommunicationPreferenceRequest','CommunicationPreference'):
 channel=S[schema_name]['properties']['channel']
 if 'web' not in channel['enum']: channel['enum'].append('web')
# Incremental catalog fixes requested by module author.
op('M01','patch','/customers/{customer_id}','update_customer','CustomerUpdate','Customer','本人／受權客服更新白名單資料，驗證聯絡資料以proof另核','cms_operator,service_agent','customer',cas=True)
add('CustomerUpdate',{'display_name':string(maxlen=100),'preferred_locale':enum('zh-TW','en'),'contact_update_proof_ref':U},[])
S['CustomerUpdate']['minProperties']=1
S['RecommendationVersionCreate']['properties']['source_candidate_id']=U
S['RecommendationVersionCreate']['properties']['supporting_report_version_ids']['minItems']=0
S['RecommendationVersionCreate']['required'].append('source_candidate_id')
# GAP-M07-M08-VERSION-LINK: caller-stable version id so M07's manifest can reference the M08 version before it exists.
S['RecommendationVersionCreate']['properties']['client_version_id']=nullable(U)
S['RecommendationVersionCreate']['description']='支援循環建立時，呼叫端可先提供 client_version_id（UUID）給 M07 manifest 引用；M08 會以該 UUID 建立版本，重複使用在同一 tenant 回 409。正式建立仍必須帶至少一個 supporting_report_version_id，且該 M07 版本的 immutable manifest 必須列出同一 UUID。'
# Reject/request-information decisions may occur before all due diligence exists.
S['CompanyAcceptanceRequest']['required']=['decision','package_version_id','customer_signature_id','reason_code']
S['CompanyAcceptanceRequest']['allOf']=[{'if':{'properties':{'decision':{'const':'accept'}},'required':['decision']},'then':{'required':['kyc_submission_id','suitability_assessment_id','business_clearance_id','intended_effective_at','payment_condition_version']}},
    {'if':{'properties':{'correction_items':{'contains':{'const':'customer_data'}}},'required':['correction_items']},'then':{'required':['requested_fields']}}]
S['CompanyAcceptanceRequest']['description']='accept必須綁完整且有效的KYC/適合度/clearance；reject或request_changes可在尚未完成審查時記錄，不得要求偽造不存在的核准證據。'
# A submitted answer must carry exactly the value corresponding to its declared type.
S['QuestionAnswer']={'oneOf':[
 obj({'question_id':string(maxlen=80),'answer_type':{'const':'text','type':'string'},'text_value':{'type':'string','minLength':1,'maxLength':2000}}),
 obj({'question_id':string(maxlen=80),'answer_type':{'const':'choice','type':'string'},'choice_codes':arr(string(maxlen=80),1,1)}),
 obj({'question_id':string(maxlen=80),'answer_type':{'const':'multi_choice','type':'string'},'choice_codes':arr(string(maxlen=80),1,30)}),
 obj({'question_id':string(maxlen=80),'answer_type':{'const':'number','type':'string'},'number_value':DEC}),
 obj({'question_id':string(maxlen=80),'answer_type':{'const':'boolean','type':'string'},'boolean_value':B}),
 obj({'question_id':string(maxlen=80),'answer_type':{'const':'date','type':'string'},'date_value':D})
], 'description':'表單版次另限制每question_id之允許型別、選項及必填；不能使用空值假裝已回答。'}
# Failure callbacks do not have fictitious signed bytes.
for name, discriminator, success in [('CustomerSignatureCallback','result','signed'),('AnalystSignatureCallback','verification_result','verified')]:
 for field in ['signed_asset_id','signed_file_sha256','provider_signed_at','signed_at','verification_evidence_asset_id','signer_subject_ref']:
  if field in S[name]['required']: S[name]['required'].remove(field)
 needed=[f for f in ['signed_asset_id','signed_file_sha256','provider_signed_at','signed_at','verification_evidence_asset_id','signer_subject_ref'] if f in S[name]['properties']]
 S[name]['allOf']=[{'if':{'properties':{discriminator:{'const':success}},'required':[discriminator]},'then':{'required':needed}}]
# GAP-API-CONTRACT-GENERATOR-RECONCILIATION: converge GAP-M02-CONTRACT-SERVICES, GAP-M03-SUITABILITY-READ,
# GAP-M07-M08-VERSION-LINK, GAP-M11-POOL-POLICY-API, GAP-M01-READ-APIS, GAP-M13-CASE-TIMELINE and
# GAP-M14-FINANCE-READS operation/schema additions back into generator inputs so regeneration does not
# discard the read APIs those tasks already merged into api/openapi.yaml.
# GAP-M02-CONTRACT-SERVICES
add('ContractServiceRead',{'contract_service_id':U,'service_code':string(maxlen=80),'service_period_start':T,'service_period_end':T,'untaxed_service_amount':ref('Money'),'status':enum('locked','eligible','active','suspended','expired','revoked')},d='M02 contract.contract_service 的可開立發票讀取投影；status 為相應 entitlement 的目前安全狀態。')
S['ContractServiceRead']['properties'].update({
    'auto_renew':{**B,'description':'客戶是否已授權該期自動續訂。單憑關閉狀態不能推定客戶拒絕續約。'},
    'can_authorize_renewal':{**B,'description':'契約營運可憑原件登記該期付款前授權時才為真。全組服務均須符合。'},
    'renewal_instruction':{**nullable(enum(*renewal_decisions)),'description':'declined 表示客戶明示不續約，authorized 表示已授權。未登記時為空。'},
})
S['Contract']['properties']['services']={'type':'array','description':'此契約下所有服務期；`contract_service_id` 可直接用於 M14 InvoiceLineCreate。','items':ref('ContractServiceRead'),'minItems':1,'maxItems':200}
S['Contract']['properties']['change_receipt']=obj({
    'operation':enum(*contract_changes),'key':change_key,'actor_id':U,'contract_version':POS,'request_sha256':SHA,
},desc='僅限 get_contract 查得本人於指定契約的成功回執。版本為原操作寫入後的契約版本，摘要涵蓋 contract_id 與原請求本文。')
# GAP-M03-SUITABILITY-READ
add('SuitabilityAssessmentList',{'items':{'type':'array','items':ref('SuitabilityAssessment')}})
op('M03','get','/applications/{application_id}/suitability-assessments','list_suitability_assessments',None,'SuitabilityAssessmentList','依申請列出適合度評估歷史','suitability_reviewer',
   etag=False,
   description='僅回傳已驗證 tenant 內的不可變評估歷史；輸出採既有資料分級投影，不包含原問卷、規則計算細節或人工例外證據。')
op('M03','get','/suitability-assessments/{assessment_id}','get_suitability_assessment',None,'SuitabilityAssessment','取得單筆適合度評估','suitability_reviewer',
   description='僅限適合度審查角色讀取；不同 tenant 的 assessment id 不揭露存在性。')
# GAP-M07-M08-VERSION-LINK
add('ReportVersionPage',{'items':arr(ref('ReportVersion'),0,200),'next_cursor':nullable(U),'as_of':T,'total_estimate':nullable({'type':'integer','minimum':0})})
S['ReportVersion']['properties']['recommendation_version_ids']=arr(U,1,50)
add('ReportCommonReadingRequest',{'source_distribution_ref':{'type':'string','minLength':1,'maxLength':200}},
    d='開放報告本文供有效會員共同閱讀的來源再散布授權編號。不改變建議的交付對象，會員專屬研究不適用。')
add('ReportCommonReading',{'classification':{'type':'string','const':'common_research_body'},'audience':{'type':'string','const':'active_members'},
    'source_distribution_ref':string(maxlen=200),'evidence_sha256':arr(SHA,1,100)})
S['ReportVersion']['properties']['common_reading']=nullable(ref('ReportCommonReading'))
S['ReportVersionCreate']['properties']['common_reading']=ref('ReportCommonReadingRequest')
add('ResearchEmptyCommand',{})
op('M07','get','/reports/{report_id}','get_report',None,'AdvisoryReport','取得正式投顧報告與目前狀態','analyst,analyst_reviewer,compliance_reviewer',
   codes=[400,401,403,404,422],
   description='僅回傳呼叫者租戶內的報告；platform_admin 不因平台角色取得此研究資料讀取權。')
op('M07','get','/reports/{report_id}/versions','list_report_versions',None,'ReportVersionPage','列出報告的不可覆寫版本','analyst,analyst_reviewer,compliance_reviewer',
   codes=[400,401,403,404,422],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'}],
   description='依版號遞增排序；cursor 只可指向同一租戶、同一報告的既有版本。platform_admin 不可讀取。')
# GAP-M11-POOL-POLICY-API
add('CompanyPoolPolicyVersionCreate',{'lapse_days':{'type':'integer','minimum':1},'departure_immediate':B})
add('CompanyPoolPolicyVersionApproval',{'decision':{'type':'string','const':'approve'}})
resource('CompanyPoolPolicyVersion',{'policy_code':{'type':'string','const':'company_pool_lapse'},'policy_version':string(maxlen=80),'approval_status':enum('draft','approved'),'lapse_basis':{'type':'string','const':'proposed_all_paid_services_ended'},'lapse_days':{'type':'integer','minimum':1},'departure_immediate':B,'proposed_by':U,'approved_by':nullable(U),'approved_at':nullable(T)})
op('M11','post','/ownership/company-pool-policies','create_company_pool_policy','CompanyPoolPolicyVersionCreate','CompanyPoolPolicyVersion','建立公司Pool中斷規則政策版本','sales_supervisor',status=201,
   description='建立草稿版次；僅異位業務主管可核准，草稿不會成為生效政策或開啟自動回Pool。')
op('M11','post','/ownership/company-pool-policies/{policy_id}/approval','approve_company_pool_policy','CompanyPoolPolicyVersionApproval','CompanyPoolPolicyVersion','異位業務主管核准公司Pool政策版本','sales_supervisor',cas=True,
   description='製作者不得自行核准；以政策版本強ETag作compare-and-set，核准後才成為可讀取的目前生效政策。')
op('M11','get','/ownership/company-pool-policies/current','get_current_company_pool_policy',None,'CompanyPoolPolicyVersion','讀取目前生效的公司Pool政策','sales_supervisor',
   description='僅回傳同tenant中版本最高且已核准的公司Pool政策；draft不會遮蔽既有生效版本。')
# GAP-M01-READ-APIS
op('M01','get','/applications','list_applications',None,'ApplicationPage','依申辦狀態與客戶篩選申請佇列','cms_operator',
   codes=[400,401,403,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'},
     {'in':'query','name':'state','required':False,'schema':enum('draft','customer_signed','due_diligence_pending','review_in_progress','accepted','rejected','withdrawn'),'description':'只允許申請狀態列舉，不允許任意查詢語法。'},
     {'in':'query','name':'customer_id','required':False,'schema':U}],
   description='後台申請佇列；僅回傳目前 tenant，platform_admin 不因全域角色而取得讀取權。')
for f in ('customer_signature_id','kyc_submission_id','suitability_assessment_id','business_clearance_id'):
 S['Application']['properties'][f]=nullable(U)
# GAP-M13-CASE-TIMELINE
add('CustomerCaseInteraction',{'id':U,'case_id':U,'channel':enum('web','line','email','phone','onsite'),'direction':enum('inbound','outbound'),'occurred_at':T,'summary':string(maxlen=4000)},d='本人案件可公開的互動摘要；絕不包含原始內容資產、員工身分或內部／研究參照。')
S['CaseInteractionTimelineItem']={'oneOf':[ref('CaseInteraction'),ref('CustomerCaseInteraction')]}
S['CaseResponseTimelineItem']={'type':'object','additionalProperties':False,'description':'內部案件回覆流程事件；每筆只承載 draft、approval 或 response 其中一種。',
 'properties':{'id':U,'record_type':enum('draft','approval','response'),'occurred_at':T,
  'channel':nullable(enum('web','line','sms','email')),'draft':nullable(ref('ResponseDraft')),'approval':nullable(ref('ServiceResponseApproval')),'response':nullable(ref('ServiceResponse'))},
 'required':['id','record_type','occurred_at','channel','draft','approval','response'],
 'allOf':[
  {'if':{'properties':{'record_type':{'const':'draft'}},'required':['record_type']},'then':{'properties':{'draft':ref('ResponseDraft'),'approval':{'type':'null'},'response':{'type':'null'}}}},
  {'if':{'properties':{'record_type':{'const':'approval'}},'required':['record_type']},'then':{'properties':{'draft':{'type':'null'},'approval':ref('ServiceResponseApproval'),'response':{'type':'null'}}}},
  {'if':{'properties':{'record_type':{'const':'response'}},'required':['record_type']},'then':{'properties':{'draft':{'type':'null'},'approval':{'type':'null'},'response':ref('ServiceResponse')}}},
 ]}
add('CustomerCaseResponseTimelineItem',{'id':U,'case_id':U,'occurred_at':T,'channel':enum('web','line','sms','email'),'state':enum('sent','delivered'),'text':string(maxlen=12000),'sent_at':nullable(T),'delivered_at':nullable(T)},d='本人已確認對外送出的精確回覆；不包含草稿／核准／雜湊／provider 證據。')
S['CaseResponseTimelineItemView']={'oneOf':[ref('CaseResponseTimelineItem'),ref('CustomerCaseResponseTimelineItem')]}
add('CaseInteractionTimelinePage',{'items':arr(ref('CaseInteractionTimelineItem'),0,200),'next_cursor':nullable(string(maxlen=1024)),'as_of':T,'total_estimate':{'type':'integer','minimum':0}})
add('CaseResponseTimelinePage',{'items':arr(ref('CaseResponseTimelineItemView'),0,200),'next_cursor':nullable(string(maxlen=1024)),'as_of':T,'total_estimate':{'type':'integer','minimum':0}})
op('M13','get','/service-cases/{case_id}/interactions','list_case_interactions',None,'CaseInteractionTimelinePage','讀取案件跨通路互動時間軸','member,'+service_case_readers,'customer',
   codes=[400,401,403,404,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'}],
   description='客戶僅能讀取本人案件的 inbound/outbound 摘要；internal 互動及原始內容、員工身分與研究參照不會回傳。',
   success_description='依互動實際時間升冪的游標分頁；續頁沿用首頁 as_of。')
op('M13','get','/service-cases/{case_id}/responses','list_case_responses',None,'CaseResponseTimelinePage','讀取案件草稿、核准與回覆送達時間軸','member,'+service_case_readers,'customer',
   codes=[400,401,403,404,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'}],
   description='客服與主管可讀草稿、核准與 dispatch 狀態；指派專責採最小投影，客戶只可讀本人已由 provider 確認 sent/delivered 的精確回覆文字、通路與送達時間，不會看到草稿、核准、hash 或 provider 證據。',
   success_description='依草稿建立、核准或 dispatch 建立時間升冪的游標分頁；客戶回覆依 provider 確認寄送時間排序。')
# GAP-M14-FINANCE-READS
# ENG-CONTRACT-01's temporary non-required cut on these three response properties is resolved now
# that this reconciliation keeps mocks/fixtures.json regenerated in lockstep with api/openapi.yaml;
# M14 runtime and its module tests already always emit all three, so making them required only
# tightens the documented contract to match the guarantee that already exists.
add('InvoiceLine',{'invoice_line_id':U,'contract_service_id':U,'service_code':string(maxlen=80),'service_period_start':D,'service_period_end':D,'quantity':{'type':'integer','minimum':1},'untaxed_service_amount':ref('Money'),'tax_amount':ref('Money'),'tax_code':string(maxlen=40),'tax_mapping_version':string(maxlen=80)})
S['Invoice']['properties']['lines']['items']=ref('InvoiceLine')
S['AccountingExport']['properties']['period_start']=D
S['AccountingExport']['properties']['period_end']=D
S['AccountingExport']['required']+=['period_start','period_end']
add('PeriodClose',{'close_key':{'type':'string','minLength':21,'maxLength':21,'pattern':r'^\d{4}-\d{2}-\d{2}:\d{4}-\d{2}-\d{2}$'},'period_start':D,'period_end':D,'state':enum('blocked','revenue_pending','ready_for_export','export_pending','closed'),'revenue_run_ids':arr(U,0,10000),'accounting_export_ids':arr(U,0,10000),'unresolved_reconciliation_count':{'type':'integer','minimum':0}})
op('M14','get','/finance/revenue-runs','list_revenue_runs',None,'RevenueRunPage','依狀態與期間列出收入認列批次','finance_operator,finance_checker',
   codes=[400,401,403,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'},{'$ref':'#/components/parameters/PeriodStart'},{'$ref':'#/components/parameters/PeriodEnd'},
     {'in':'query','name':'state','required':False,'schema':enum('queued','calculated','review_pending','approved','posted','failed')}],
   description='期間使用半開區間 [period_start, period_end)，回傳只讀快照並以 cursor 分頁。')
op('M14','get','/finance/refunds','list_refunds',None,'RefundPage','依狀態與建立期間列出退款','finance_operator,finance_checker',
   codes=[400,401,403,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'},{'$ref':'#/components/parameters/PeriodStart'},{'$ref':'#/components/parameters/PeriodEnd'},
     {'in':'query','name':'state','required':False,'schema':enum('requested','calculated','approval_pending','approved','submitted','confirmed','failed','reconciliation_required','accounting_adjusted','closed','rejected')}],
   description='期間篩選以退款建立日的半開區間 [period_start, period_end) 計算；平台管理角色不因管理身分取得此讀取權限。')
op('M14','get','/finance/accounting-exports','list_accounting_exports',None,'AccountingExportPage','依狀態與會計期間列出總帳匯出','finance_operator,finance_checker',
   codes=[400,401,403,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'},{'$ref':'#/components/parameters/PeriodStart'},{'$ref':'#/components/parameters/PeriodEnd'},
     {'in':'query','name':'state','required':False,'schema':enum('prepared','approved','exported','partially_acknowledged','acknowledged','failed')}],
   description='期間使用匯出資料的半開會計期間 [period_start, period_end)，回傳只讀快照並以 cursor 分頁。')
op('M14','get','/finance/period-closes','list_period_closes',None,'PeriodClosePage','列出期間關帳的只讀就緒狀態','finance_operator,finance_checker',
   codes=[400,401,403,422,429,503],etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/AsOf'},{'$ref':'#/components/parameters/PeriodStart'},{'$ref':'#/components/parameters/PeriodEnd'},
     {'in':'query','name':'state','required':False,'schema':enum('blocked','revenue_pending','ready_for_export','export_pending','closed')}],
   description='此端點由既有收入批次、GL 匯出和未解對帳投影關帳就緒狀態；它不執行或宣告不可逆的正式關帳。')
# UC-15 difference ownership, straight-line recognition, close versions and corrections of a closed period.
def extend(name, fields, required=None):
    S[name]['properties'].update(fields)
    S[name]['required'] += list(fields) if required is None else required
finance_close_state = enum('blocked','revenue_pending','open_items','ready_for_export','export_pending','approval_pending','closed')
extend('ReconciliationItem',{'owner_role':nullable(enum('finance_operator','finance_checker')),'reason_code':nullable(string(maxlen=80)),
    'difference_amount':ref('Money'),'business_date':nullable(D),
    'case_handoff':{**nullable(enum('refund_review','aml_payer_check')),'description':'須先由其他流程處理的去向；不含 AML 調查內容。'}})
add('PeriodAdjustmentBasis',{'reason_code':string(maxlen=80),'evidence_asset_id':U},d='只在補認列已關帳期間時提供，核准人另定入帳日。')
extend('RevenueRun',{'dry_run':B,'policy_status':enum('TBD'),'prepared_by':U,'approved_by':nullable(U),'posted_at':nullable(T),
    'accounting_date':nullable(D),'adjusts_close_id':nullable(U)})
extend('RevenueApprovalRequest',{'accounting_date':{**D,'description':'只用於已關帳期間的補認列：由覆核人指定承接調整的未關帳日期。'}},[])
add('RevenueRunEntry',{'schedule_id':U,'contract_id':U,'contract_service_id':U,'invoice_id':U,'service_period_start':D,'service_period_end':D,
    'service_ended_on':nullable(D),'recognized_from':D,'recognized_to':D,'billed_untaxed':ref('Money'),'amount':ref('Money'),'collected':ref('Money'),'prepayment_remaining':ref('Money')})
add('RevenueRunException',{'schedule_id':U,'contract_id':U,'contract_service_id':U,'service_ended_on':nullable(D),
    'reason_code':enum('contract_basis_missing','contract_service_ended','refund_balance_held')})
add('RevenueRunDetail',{**S['RevenueRun']['properties'],'entries':arr(ref('RevenueRunEntry'),0,10000),
    'exceptions':arr(ref('RevenueRunException'),0,10000),'superseded':B})
extend('AccountingExport',{'journal_ids':arr(U,0,10000),'rejected_journal_ids':arr(U,0,10000),'replaces_export_id':nullable(U)})
S['PeriodClose']['properties']['state'] = finance_close_state
extend('PeriodClose',{'locked':B,'close_version':{'type':'integer','minimum':0},
    'restated':{**B,'description':'關帳後已有核准的更正，原版本仍保留。'}})
add('PeriodCloseTotals',{'currency':{'type':'string','pattern':'^[A-Z]{3}$'},'debit':ref('Money'),'credit':ref('Money')})
add('PeriodCloseLedger',{'ledger':string(maxlen=80),'status':enum('clear','open','unavailable'),'owner_role':enum('finance_operator','finance_checker'),
    'item_ids':arr(U,0,100000)})
add('PeriodCloseJournal',{'id':U,'source_type':enum('revenue','refund','correction'),'source_id':U,'accounting_date':D,
    'receipt':enum('unexported','pending','accepted','rejected')})
add('PeriodCloseDisclosure',{'ledger':string(maxlen=80),'treatment':enum('disclosed_open','accrual_required'),'reason_code':string(maxlen=80)})
add('PeriodCloseAdjustment',{'type':enum('revenue_run','period_correction'),'id':U,'journal_id':nullable(U),'accounting_date':D,'amount':ref('Money')})
add('PeriodCloseVersion',{'id':U,'close_version':POS,'kind':enum('close','correction'),'previous_id':nullable(U),'control_sha256':SHA,
    'totals':arr(ref('PeriodCloseTotals'),0,20),'journal_ids':arr(U,0,100000),'disclosures':arr(ref('PeriodCloseDisclosure'),0,20),
    'adjustments':arr(ref('PeriodCloseAdjustment'),0,10000),'reason_code':string(maxlen=80),'review_evidence_id':U,'approved_by':U,'approved_at':T})
add('PeriodCloseDetail',{**S['PeriodClose']['properties'],
    'blockers':arr(enum('reconciliation_open','journal_unbalanced','revenue_run_returned','export_rejected'),0,4),
    'ledgers':arr(ref('PeriodCloseLedger'),0,20),
    'ledgers_not_connected':{**arr(enum('payables','commission_payouts','accruals'),0,3),'description':'尚無來源可查的子帳，不代表沒有未決項目。'},
    'totals':arr(ref('PeriodCloseTotals'),0,20),'journals':arr(ref('PeriodCloseJournal'),0,100000),'control_sha256':SHA,
    'versions':arr(ref('PeriodCloseVersion'),0,1000),'allowed_actions':arr(string(maxlen=100),0,10)})
add('PeriodCloseApproval',{'control_sha256':SHA,'disclosures':arr(ref('PeriodCloseDisclosure'),0,20),'reason_code':string(maxlen=80),'review_evidence_id':U})
add('PeriodCorrectionCreate',{'recognition_id':U,'amount':ref('Money'),'reason_code':string(maxlen=80),'evidence_asset_id':U})
add('PeriodCorrectionApproval',{'decision':enum('approve','reject'),'reason_code':string(maxlen=80),'review_evidence_id':U,'accounting_date':D},
    ['decision','reason_code','review_evidence_id'])
resource('PeriodCorrection',{'recognition_id':U,'original_journal_id':U,'close_id':U,'amount':ref('Money'),'reason_code':string(maxlen=80),
    'evidence_asset_id':U,'state':enum('review_pending','posted','rejected'),'prepared_by':U,'approved_by':nullable(U),
    'accounting_date':nullable(D),'journal_id':nullable(U)})
next(row for row in OPS if row['operation_id']=='get_revenue_run')['response'] = 'RevenueRunDetail'
closes = next(row for row in OPS if row['operation_id']=='list_period_closes')
closes['extra_params'][-1]['schema'] = finance_close_state
closes['description'] = '依期間內的分錄、收入批次、會計匯出、對帳差異與已核准關帳版本計算狀態。此端點只讀。'
op('M14','get','/finance/period-closes/{close_key}','get_period_close',None,'PeriodCloseDetail','列出單一期間的勾稽結果、未決來源、控制總額與關帳版本','finance_operator,finance_checker',
   etag=False,description='close_key 為 period_start:period_end。外部子帳查不到時標示 unavailable，不視為已清。')
op('M14','post','/finance/period-closes/{close_key}/approval','approve_period_close','PeriodCloseApproval','PeriodCloseDetail','由未參與製單的覆核人核准並鎖定關帳版本','finance_checker',
   etag=False,description='control_sha256 須與目前勾稽結果相同。每個未決子帳都要說明處理方式。有對帳差異、借貸不平、退回批次或遭拒匯出時不可核准。')
op('M14','get','/finance/period-corrections','list_period_corrections',None,'PeriodCorrectionPage','列出已關帳期間的更正申請','finance_operator,finance_checker')
op('M14','post','/finance/period-corrections','request_period_correction','PeriodCorrectionCreate','PeriodCorrection','引用原認列與新證據發起原期更正','finance_operator',status=201)
op('M14','post','/finance/period-corrections/{correction_id}/approval','approve_period_correction','PeriodCorrectionApproval','PeriodCorrection','由覆核人指定承接期間並入帳，原分錄與關帳版本不變','finance_checker',cas=True)
# UC04/13 projects the existing application, contract and payment lifecycle.
op('M02','get','/subscriptions/plans','list_subscription_plans',None,'SubscriptionPlans','列出固定服務方案、契約包及對客核定狀態','contract_operator,company_acceptor,cms_operator,sales','customer',etag=False)
op('M02','post','/subscriptions/applications','create_subscription_application','SubscriptionApplicationCreate','SubscriptionProgress','由會員本人依固定方案或匹配交接建立 M01 申辦','member','customer',201,etag=False)
op('M02','post','/subscriptions/applications/{application_id}/revision','revise_subscription_application','SubscriptionRevision','SubscriptionProgress','公司退回重簽後，由會員本人在同一申辦改選方案或模型，重新評估並重新簽署','member','customer',cas=True,etag=False)
op('M02','get','/subscriptions/applications','list_subscription_applications',None,'SubscriptionWorkPage','依目前阻塞項與下一處理人列出申辦案件','contract_operator,company_acceptor,cms_operator',etag=False,skip_auto_page=True,
   extra_params=[{'$ref':'#/components/parameters/Limit'},{'in':'query','name':'cursor','required':False,'schema':{'type':'string','format':'uuid'}},
    {'in':'query','name':'view','required':False,'schema':enum('company','external','customer','review','technical','upcoming','settled')}])
op('M02','get','/subscriptions/applications/{application_id}','get_subscription_progress',None,'SubscriptionProgress','查客簽、業務檢核、公司承接、生效、收款、權益及合成回執','contract_operator,company_acceptor,cms_operator','customer',etag=False)
op('M02','post','/subscriptions/applications/{application_id}/activation-sync/retry','retry_subscription_activation','SubscriptionActivationRetry','SubscriptionProgress','來源確認未執行且權益仍有效時，以原開通事件重送一次','contract_operator',status=202,etag=False)
subscription_plan = enum('model_signal','standard_member','dedicated_member')
subscription_check = enum('pending','passed','failed')
add('SubscriptionApplicationCreate',{'plan_id':subscription_plan,'handoff_id':nullable(U),'preceding_contract_id':nullable(U)},['plan_id'])
add('SubscriptionRevision',{'plan_id':subscription_plan,'handoff_id':nullable(U)},['plan_id'])
add('SubscriptionActivationRetry',{'reason_code':string(maxlen=80),
    'event_ref':{**string('申辦進度所示的原開通事件。若與目前權益不符，回傳 409 並要求重新查詢。',128),'minLength':1}},['reason_code'])
add('SubscriptionPlan',{'plan_id':subscription_plan,'title':nullable(string(maxlen=120)),'service_scope':nullable(string(maxlen=300)),
    'fixed_price':nullable(ref('Money')),'billing_interval':nullable(enum('month','year','one_time')),'capacity':nullable(POS),'package_version_id':nullable(U),
    'shared_model_ref':nullable(string(maxlen=160)),'policy_status':enum('TBD'),'pricing_mode':enum('fixed'),'simulation':B,
    'customer_display_allowed':B,'service_activation_allowed':B,'available':B})
add('SubscriptionPlans',{'items':arr(ref('SubscriptionPlan'),3,3)})
add('SubscriptionSelectedPortfolio',{'portfolio_ref':string(maxlen=160),'listing_version':POS,'description_version':string(maxlen=160),'offer_version':string(maxlen=80)})
add('SubscriptionLegendFlowReceipt',{'application_id':U,'receipt_ref':string(maxlen=160),'entitlement_ids':arr(U,1,10),'portfolio_refs':arr(string(maxlen=160),0,10),'received_at':T,'adapter':enum('synthetic')})
subscription_views = ('company','external','customer','review','technical','upcoming','settled')
subscription_relation = enum('new','parallel','upgrade')
subscription_period = obj({'starts_at':T,'ends_at':T})
subscription_waiting = nullable(enum('customer_signature','signature_result','kyc','suitability','business_clearance','company_acceptance','correction',
    'payment','service_start','activation','website','entitlement','refund'))
add('SubscriptionProgress',{
    'application_id':U,'state':string(maxlen=80),'application_version':POS,'plan_id':subscription_plan,'policy_status':enum('TBD'),
    'package_version_id':U,'package_sha256':nullable(SHA),'fixed_total':nullable(ref('Money')),'portfolios':arr(ref('SubscriptionSelectedPortfolio'),0,10),
    'shared_model_ref':nullable(string(maxlen=160)),'preceding_contract_id':nullable(U),'handoff_id':nullable(U),'evaluation_version':nullable(POS),
    'customer_signature':obj({'state':enum('pending','unknown','verified','failed','expired'),'id':nullable(U),'at':nullable(T)}),
    'checks':obj({'kyc':subscription_check,'suitability':subscription_check,'business_clearance':subscription_check}),
    'company_acceptance':enum('pending','changes_requested','accepted','rejected'),'contract_id':nullable(U),
    'contract_state':nullable(string(maxlen=80)),'effective_at':nullable(T),'termination_effective_at':nullable(T),
    'payment':obj({'state':enum('pending','received','confirmed','not_required','refund_review','refunded'),'id':nullable(U)}),
    'refund':nullable(obj({'state':enum('review_pending','approval_pending','approved','submitted','reconciliation_required','confirmed','accounting_adjusted','failed','rejected'),'id':nullable(U),'confirmed_at':nullable(T)})),
    'entitlement':obj({'state':enum('locked','eligible','active','suspended','expired','revoked','closed'),'active_ids':arr(U,0,10)}),
    'legendflow':obj({'state':enum('pending','unknown','acknowledged','stopped'),'receipt':nullable(ref('SubscriptionLegendFlowReceipt')),
        'event_ref':nullable(string(maxlen=128)),'submitted_at':nullable(T),'last_checked_at':nullable(T),'next_check_at':nullable(T),
        'escalation_required_at':nullable(T),'backfilled_at':nullable(T),'retried_at':nullable(T)},['state','receipt'],
        '原開通事件識別、查詢計畫、升級與回補時點只回給內部人員；查詢間隔正式值 TBD。'),
    'can_revise':B,'can_withdraw':B,'as_of':T,'relation':subscription_relation,'plan_title':nullable(string(maxlen=120)),
    'billing_interval':nullable(enum('month','year','one_time')),'service_period':nullable(subscription_period),
    'other_contracts':arr(obj({'contract_id':U,'state':string(maxlen=80),'service_codes':arr(string(maxlen=80),1,10),'ends_at':T}),0,100),
    'company_decision':nullable(obj({'decision':enum('accept','reject','request_changes'),'decided_at':T,
        'correction_items':arr(correction_item,0,6),'reason_code':nullable(string(maxlen=80))},desc='理由代碼只回給內部人員。')),
    'waiting_on':subscription_waiting,
})
S['SubscriptionProgress']['required'].remove('as_of')  # 只有 GET 帶資料時點，命令重送須回同一內容。
add('SubscriptionWorkItem',{
    'application_id':U,'application_version':POS,'state':string(maxlen=80),'customer_id':U,'plan_title':nullable(string(maxlen=120)),
    'relation':subscription_relation,'waiting_on':subscription_waiting,'service_period':nullable(subscription_period),
    'view':enum(*subscription_views),'created_at':T,'updated_at':T,
})
add('SubscriptionWorkPage',{'items':arr(ref('SubscriptionWorkItem'),0,200),
    'counts':obj({name:{'type':'integer','minimum':0} for name in subscription_views}),'as_of':T,'next_cursor':nullable(U)})

# Member-only withdrawal discovery remains available when service display is suspended.
op('M02','get','/member-portfolio-workspaces/withdrawable-authorizations','list_member_portfolio_withdrawable_authorizations',None,'MemberWithdrawableAuthorizations','列出本人仍可撤回的資料授權版本','member','customer',etag=False,
   extra_params=[{'$ref':'#/components/parameters/Cursor'},{'$ref':'#/components/parameters/Limit'}],
   description='僅回傳經驗證本人、同租戶、同一契約與原授權身分有效的撤回引用。撤回仍沿用原授權命令、版本檢核及冪等性，不受服務展示或權益狀態控制。')
add('MemberWithdrawableAuthorization',{'contract_id':U,'version':POS,'authorization_version':POS,'scopes':arr(enum('member_portfolio_analysis','member_execution_reporting'),1,2)})
add('MemberWithdrawableAuthorizations',{'items':arr(ref('MemberWithdrawableAuthorization'),0,200),'next_cursor':nullable(U),'policy_version':string(maxlen=80),'policy_sha256':SHA})
# UX4-AUDIT extends M14 evidence authority with a separately scoped audit plan.
audit_roles = 'internal_auditor'
audit_owner = 'control_remediation_owner'
audit_event = 'audit.plan_changed'
audit_cursor = [{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/Cursor'}]
op('M14','get','/audit/workspace','get_audit_workspace',None,'AuditWorkspace','檢視本人稽核計畫或被指派的缺失',f'{audit_roles},{audit_owner},compliance_supervisor',etag=False,extra_params=audit_cursor)
op('M14','post','/audit/plans','create_audit_plan','AuditPlanRequest','AuditPlanDetail','建立年度／專案計畫並提出精確資料範圍',audit_roles,status=201,event=audit_event)
op('M14','get','/audit/plans/{plan_id}','get_audit_plan',None,'AuditPlanDetail','查詢授權計畫、樣本、底稿、缺失與董事會報告',audit_roles)
op('M14','patch','/audit/plans/{plan_id}','revise_audit_plan','AuditPlanRequest','AuditPlanDetail','主查修正尚未核定的計畫草案並保留退回歷程',audit_roles,cas=True,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/approval','approve_audit_plan','AuditPlanApprovalRequest','AuditPlanDetail','指定的異人內稽核定精確資料範圍或退回修正',audit_roles,cas=True,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/amendments','amend_audit_plan','AuditPlanAmendmentRequest','AuditPlanDetail','依已核定或執行中計畫另立關聯變更／緊急版本並揭露資源影響',audit_roles,cas=True,status=201,event=audit_event)
op('M14','get','/audit/plans/{plan_id}/population','get_audit_plan_population',None,'AuditPopulationBasis','檢視計畫的完整母體證明、鎖定樣本依據與最初缺口歷程',audit_roles)
op('M14','post','/audit/plans/{plan_id}/population-gaps','record_audit_population_gap','AuditPopulationGapRequest','AuditPlanDetail','由來源驗證母體缺口並留存不可變要求補足紀錄',audit_roles,cas=True,status=201,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/access-requests','request_audit_access','AuditAccessRequestCreate','AuditPlanDetail','計畫主查申請限目的及範圍之受限證據調閱權限',audit_roles,cas=True,status=201,event=audit_event)
op('M14','get','/audit/plans/{plan_id}/access-requests','list_audit_access_requests',None,'AuditAccessRequestList','查閱受限證據調閱申請與核定歷程',f'{audit_roles},compliance_supervisor')
op('M14','post','/audit/plans/{plan_id}/access-requests/{request_id}/decision','decide_audit_access','AuditAccessRequestDecision','AuditAccessRequestList','具權限且非申請人之主管核定或駁回限目的調閱申請','compliance_supervisor',cas=True,event=audit_event)
op('M14','get','/audit/plans/{plan_id}/source-events','list_audit_plan_source_events',None,'AuditScopedSourceList','在核准主體及期間內找可抽樣的原始稽核事件',audit_roles,etag=False,
   extra_params=audit_cursor+[{'name':'recheck_finding_id','in':'query','required':False,'schema':U,
      'description':'指定待複查缺失時，僅供已獲計畫授權的獨立複查員查詢最新改善提交後同主體的受限事件。'}])
op('M14','post','/audit/plans/{plan_id}/samples','sample_audit_evidence','AuditSamplingRequest','AuditPlanDetail','選樣並保存原始事件快照與實際工時',audit_roles,cas=True,status=201,event=audit_event)
op('M14','get','/audit/plans/{plan_id}/samples/{sample_id}/evidence','read_audit_sample_evidence',None,'AuditSourceSnapshot','唯讀查閱核准範圍內的精確版本證據',audit_roles,etag=False)
op('M14','post','/audit/plans/{plan_id}/evidence-pack','seal_audit_evidence_pack','AuditReason','AuditPlanDetail','封存證據索引、工時與查核範圍',audit_roles,cas=True,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/workpapers','create_audit_workpaper','AuditWorkpaperRequest','AuditPlanDetail','新增底稿並連到計畫中已選取的證據或原證據缺失',audit_roles,cas=True,status=201,event=audit_event)
op('M14','get','/audit/plans/{plan_id}/workpapers/{workpaper_id}/responses','list_audit_workpaper_responses',None,'AuditWorkpaperResponses','查詢底稿上的責任單位補充說明',f'{audit_roles},{audit_owner}')
op('M14','post','/audit/plans/{plan_id}/workpapers/{workpaper_id}/responses','respond_audit_workpaper','AuditWorkpaperResponseRequest','AuditWorkpaperResponseReceipt','責任單位針對底稿缺口新增補充說明或明示原紀錄不存在',audit_owner,cas=True,status=201,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/findings','create_audit_finding','AuditFindingRequest','AuditPlanDetail','指派有期限的分級缺失並連結底稿',audit_roles,cas=True,status=201,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/findings/{finding_id}/recurrence','create_audit_recurrence_finding','AuditFindingRequest','AuditPlanDetail','針對已結案缺失另立關聯再發缺失並保留原結案依據',audit_roles,cas=True,status=201,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/findings/{finding_id}/remediation','submit_audit_remediation','AuditRemediationRequest','AuditFindingReceipt','責任單位提交或補正其缺失證據',audit_owner,cas=True,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/findings/{finding_id}/review','review_audit_finding','AuditFindingReview','AuditPlanDetail','由指定獨立內稽依精確證據退修或結案',audit_roles,cas=True,event=audit_event)
op('M14','get','/audit/plans/{plan_id}/findings/{finding_id}/extensions','list_audit_finding_extensions',None,'AuditFindingExtensions','查詢缺失展延申請與核定歷程',f'{audit_roles},{audit_owner}')
op('M14','post','/audit/plans/{plan_id}/findings/{finding_id}/extensions','request_audit_finding_extension','AuditFindingExtensionRequest','AuditFindingExtensionReceipt','責任單位申請缺失改善展延並保留原期限及逾期事實',audit_owner,cas=True,status=201,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/findings/{finding_id}/extensions/{extension_id}/decision','decide_audit_finding_extension','AuditFindingExtensionDecision','AuditFindingExtensionReceipt','指定獨立內稽核定或駁回缺失改善展延',audit_roles,cas=True,event=audit_event)
op('M14','post','/audit/plans/{plan_id}/reports','issue_audit_report','AuditReportRequest','AuditPlanDetail','留存可回溯範圍、樣本、底稿、缺失、指標及工時的董事會報告',audit_roles,cas=True,status=201,event=audit_event)

def audit_text(length):
    return {**string(maxlen=length), 'minLength':1}
op('M14','post','/audit/plans/{plan_id}/report-deliveries','record_audit_report_delivery','AuditReportDeliveryRequest','AuditPlanDetail','依報告雜湊分別登錄董事會或申報送件與收件證明',audit_roles,cas=True,status=201,event=audit_event)
def audit_entries(name):
    return {'type':'array','items':ref(name)}
audit_nonnegative = {'type':'integer','minimum':0}
audit_workflow = enum('draft','fieldwork','evidence_ready','reported')
audit_finding_status = enum('open','submitted','returned','closed')
audit_severity = enum('low','medium','high','critical')
audit_unit = enum('finance','customer_service')
audit_plan_kind = enum('annual','project')
audit_outcomes = enum('denied','failed','success')
audit_resource_type = enum(
    'invoice','payment','settlement_import','reconciliation_item','revenue_run','refund',
    'accounting_export','control_exception','evidence_export',
    'research_report','publication_batch','member_portfolio','customer_profile',
    'subscription_contract','aml_case','access_role','compliance_rule',
)
add('AuditPlanScope',{'aggregate_type':audit_resource_type,'aggregate_id':U})
audit_plan_req_required = ['kind','title','objective','period_start','period_end','scopes','reviewer_id']
audit_plan_req_props = {'kind':audit_plan_kind,'title':audit_text(160),'objective':audit_text(2000),'period_start':D,'period_end':D,
    'scopes':{**arr(ref('AuditPlanScope'),1,30),'uniqueItems':True},'reviewer_id':U,
    'legal_entity':audit_text(160),'sampling_method':audit_text(500),'resources':audit_text(2000),
    'schedule':audit_text(2000),'exclusion_reason':audit_text(2000),
    'supersedes_plan_id':U,'resource_impact':audit_text(2000)}
add('AuditPlanRequest',audit_plan_req_props,audit_plan_req_required)
add('AuditPlanAmendmentRequest',{**{k:v for k,v in audit_plan_req_props.items() if k != 'supersedes_plan_id'}},['resource_impact'])
add('AuditReportDeliveryRequest',{'report_id':U,'report_sha256':SHA,'channel':enum('board','filing'),
    'stage':enum('sent','received'),'reference':audit_text(160),'asset_id':U})
add('AuditReportDelivery',{**S['AuditReportDeliveryRequest']['properties'],'id':U,'actor_id':U,'at':T,'sha256':SHA})
add('AuditReportRequest',{'note':audit_text(2000),'interim':B,'due_start':D,'due_end':D},['note'])
add('AuditReason',{'note':audit_text(2000)})
add('AuditPlanApprovalRequest',{'note':audit_text(2000),'decision':enum('approve','return')},['note'])
add('AuditPlanReturnEntry',{'id':U,'actor_id':U,'at':T,'scope_sha256':SHA,'note':audit_text(2000)})
add('AuditPopulationGapRequest',{'note':audit_text(2000)})
add('AuditPopulationGapEntry',{'id':U,'at':T,'actor_id':U,'code':audit_text(80),
    'missing_outcomes':arr(audit_outcomes,0,3),'missing_scopes':arr(ref('AuditPlanScope'),0,30),
    'outcome_counts':{'type':'object','additionalProperties':{'type':'integer','minimum':0}},
    'source_version':nullable(audit_text(160)),'note':audit_text(2000),'sha256':SHA},
    ['id','at','actor_id','code','missing_outcomes','outcome_counts','source_version','note','sha256'])
add('AuditPopulationBasis',{'plan_id':U,'version':POS,'state':audit_workflow,'policy_status':enum('TBD'),
    'population':nullable({'type':'object','additionalProperties':True}),
    'sample_lock':nullable({'type':'object','additionalProperties':True}),
    'population_gaps':audit_entries('AuditPopulationGapEntry')})
add('AuditAccessRequestCreate',{'purpose':enum('internal_audit'),'scope':enum('restricted_aml'),'reason':audit_text(2000)})
add('AuditAccessRequestDecision',{'decision':enum('approve','reject'),'note':audit_text(2000)})
add('AuditAccessRequestDecisionEntry',{'decision':enum('approve','reject'),'note':audit_text(2000),'actor_id':U,'at':T,'request_sha256':SHA})
add('AuditAccessRequestEntry',{'id':U,'applicant_id':U,'at':T,'purpose':enum('internal_audit'),'scope':enum('restricted_aml'),
    'reason':audit_text(2000),'state':enum('pending','approve','reject'),'sha256':SHA,
    'decision':nullable(ref('AuditAccessRequestDecisionEntry'))})
add('AuditAccessRequestList',{'plan_id':U,'version':POS,'access_requests':audit_entries('AuditAccessRequestEntry')})
add('AuditScopedSource',{'id':U,**S['AuditPlanScope']['properties'],'occurred_at':T,'action':audit_text(160),
    'outcome':enum('success','denied','failed'),'classification':enum('internal','aml_restricted')})
add('AuditScopedSourceList',{'items':arr(ref('AuditScopedSource'),0,200),'next_cursor':nullable(string(maxlen=1024))})
add('AuditSourceSnapshot',{**S['AuditScopedSource']['properties'],'actor_id':nullable(U),'correlation_id':U,
    'evidence_asset_ids':arr(U,0,50),'before_sha256':nullable(SHA),'after_sha256':nullable(SHA),
    'source_sha256':SHA,'captured_at':T})
add('AuditSamplingRequest',{'source_event_id':U,'selection_reason':audit_text(1000),
    'collection_minutes':{'type':'integer','minimum':1,'maximum':1440}})
add('AuditSample',{'id':U,'source':ref('AuditScopedSource'),'source_sha256':SHA,'captured_by':U,'captured_at':T,
    'selection_reason':audit_text(1000),'collection_minutes':{'type':'integer','minimum':1,'maximum':1440}})
add('AuditPlanApproval',{'actor_id':U,'at':T,'scope_sha256':SHA,'note':audit_text(2000)})
add('AuditMissingEvidenceItem',{'kind':audit_text(160),'status':enum('not_found','incomplete','unavailable'),'note':audit_text(2000)},['kind','status'])
audit_workpaper_req_required = ['title','procedure','conclusion','sample_ids']
add('AuditWorkpaperRequest',{'title':audit_text(160),'procedure':audit_text(2000),'conclusion':audit_text(2000),
    'sample_ids':{**arr(U,0,30),'uniqueItems':True},'control_precedence_verified':B,'limitations':audit_text(2000),
    'requested_owner_id':U,'missing_evidence':arr(ref('AuditMissingEvidenceItem'),1,30)},audit_workpaper_req_required)
add('AuditWorkpaper',{'id':U,'requested_unit':audit_unit,**S['AuditWorkpaperRequest']['properties'],'created_by':U,'created_at':T},
    ['id',*audit_workpaper_req_required,'created_by','created_at'])
audit_evidence_statuses = enum('supplemental_explanation','original_not_found')
add('AuditWorkpaperResponseRequest',{'explanation':audit_text(2000),'evidence_status':audit_evidence_statuses},['explanation'])
add('AuditWorkpaperResponseEntry',{'id':U,'actor_id':U,'responsible_unit':audit_unit,'at':T,
    'explanation':audit_text(2000),'evidence_status':audit_evidence_statuses,'workpaper_sha256':SHA,'sha256':SHA})
add('AuditWorkpaperResponses',{'plan_id':U,'version':POS,'workpaper_id':U,'plan_state':audit_workflow,
    'responses':audit_entries('AuditWorkpaperResponseEntry')})
add('AuditWorkpaperResponseReceipt',{'workpaper_responses':ref('AuditWorkpaperResponses')})
audit_finding_req_required = ['title','description','severity','due_on','workpaper_id','responsible_unit','owner_id']
add('AuditFindingRequest',{'title':audit_text(160),'description':audit_text(2000),'severity':audit_severity,'due_on':D,
    'workpaper_id':U,'responsible_unit':audit_unit,'owner_id':U,'related_plan_id':U,'related_finding_id':U},audit_finding_req_required)
audit_rem_props = {'summary':audit_text(2000),'evidence_text':audit_text(4000),'root_cause':audit_text(2000),
    'corrective_actions':arr(audit_text(500),1,30),'evidence_asset_ids':arr(U,0,50),
    'control_period_start':D,'control_period_end':D}
add('AuditRemediationRequest',audit_rem_props,['summary','evidence_text'])
add('AuditRemediationSubmission',{'id':U,**audit_rem_props,'actor_id':U,'at':T,'sha256':SHA},
    ['id','summary','evidence_text','actor_id','at','sha256'])
audit_review_props = {'decision':enum('return','close'),'submission_sha256':SHA,'note':audit_text(2000),
    'unmet_conditions':arr(audit_text(500),1,30),'recheck_sample_ids':arr(U,0,30)}
add('AuditFindingReview',audit_review_props,['decision','submission_sha256','note'])
add('AuditFindingDecision',{**audit_review_props,'actor_id':U,'at':T},
    ['decision','submission_sha256','note','actor_id','at'])
audit_ext_deadlines = {'due_on':D,'effective_due_on':D,'original_overdue':B,'effective_overdue':B}
add('AuditFindingExtensionRequest',{'reason':audit_text(2000),'interim_controls':audit_text(2000),
    'residual_risk':audit_text(2000),'requested_due_on':D})
add('AuditFindingExtensionDecision',{'decision':enum('approve','reject'),'note':audit_text(2000)})
add('AuditFindingExtensionDecisionEntry',{'decision':enum('approve','reject'),'note':audit_text(2000),
    'actor_id':U,'at':T,'request_sha256':SHA,**audit_ext_deadlines})
add('AuditFindingExtensionEntry',{'id':U,'actor_id':U,'at':T,**audit_ext_deadlines,
    'reason':audit_text(2000),'interim_controls':audit_text(2000),'residual_risk':audit_text(2000),
    'requested_due_on':D,'sha256':SHA,'decision':nullable(ref('AuditFindingExtensionDecisionEntry'))})
add('AuditFindingExtensions',{'plan_id':U,'version':POS,'finding_id':U,'state':audit_finding_status,
    **audit_ext_deadlines,'pending_id':nullable(U),'extensions':audit_entries('AuditFindingExtensionEntry'),
    'policy_status':enum('TBD')})
add('AuditFindingExtensionReceipt',{'extension':ref('AuditFindingExtensions')})
finding_vis_required = ['id','title','description','severity','due_on','responsible_unit','owner_id','state','submissions','reviews']
finding_visibility = {'id':U,'title':audit_text(160),'description':audit_text(2000),'severity':audit_severity,
    'due_on':D,'responsible_unit':audit_unit,'owner_id':U,'state':audit_finding_status,
    'submissions':audit_entries('AuditRemediationSubmission'),'reviews':audit_entries('AuditFindingDecision'),
    'related_plan_id':U,'related_finding_id':U,'effective_due_on':D,'original_overdue':B,'effective_overdue':B,
    'extensions':audit_entries('AuditFindingExtensionEntry')}
add('AuditPlanFinding',{**finding_visibility,'workpaper_id':U,'created_at':T,'created_by':U},
    [*finding_vis_required,'workpaper_id','created_at','created_by'])
add('AuditAssignedFinding',{'plan_id':U,'version':POS,'response_workpaper_id':U,'requested_evidence':arr(audit_text(160),1,30),**finding_visibility},
    ['plan_id','version',*finding_vis_required])
add('AuditFindingReceipt',{'finding':ref('AuditAssignedFinding')})
add('AuditEvidencePack',{'sha256':SHA,'scope_sha256':SHA,'sample_ids':arr(U,1,500),'ready_at':T,'prepared_by':U,
    'collection_minutes':audit_nonnegative,'elapsed_seconds':audit_nonnegative,'note':audit_text(2000)})
audit_rate = nullable({'type':'string','pattern':r'^(?:0(?:\.\d{1,6})?|1(?:\.0{1,6})?)$','description':'比例十進位字串（0–1），禁止 binary float。'})
audit_report_required = ['id','issued_at','issued_by','audience','scope_sha256','evidence_pack_sha256','report_sha256',
    'sample_ids','workpaper_ids','finding_ids','collection_minutes','elapsed_seconds','note']
add('AuditBoardReport',{'id':U,'issued_at':T,'issued_by':U,'audience':enum('board'),'scope_sha256':SHA,
    'evidence_pack_sha256':SHA,'report_sha256':SHA,'sample_ids':arr(U,1,500),'workpaper_ids':arr(U,1,500),
    'finding_ids':arr(U,0,500),'collection_minutes':audit_nonnegative,'elapsed_seconds':audit_nonnegative,'note':audit_text(2000),
    'overdue_count':audit_nonnegative,'extended_count':audit_nonnegative,'on_time_closed_count':audit_nonnegative,
    'on_time_rate':audit_rate,'recurrence_count':audit_nonnegative,'recurrence_rate':audit_rate,
    'interim':B,'due_start':D,'due_end':D,'due_count':audit_nonnegative,
    'residual_high_risk_count':audit_nonnegative,'policy_status':enum('TBD')},audit_report_required)
add('AuditPlanSummary',{'id':U,'version':POS,'title':audit_text(160),'kind':audit_plan_kind,'state':audit_workflow,'lead_id':U,'reviewer_id':U})
add('AuditDirectoryActor',{'id':U,'label':audit_text(100),'responsible_unit':nullable(audit_unit)})
add('AuditEvidenceRequest',{'plan_id':U,'version':POS,'response_workpaper_id':U,'requested_evidence':arr(audit_text(160),1,30)})
add('AuditWorkspace',{'evidence_requests':audit_entries('AuditEvidenceRequest'),'access_inbox':arr(ref('AuditAccessRequestList'),0,200),'plans':arr(ref('AuditPlanSummary'),0,200),'assignments':audit_entries('AuditAssignedFinding'),
    'reviewers':arr(ref('AuditDirectoryActor'),0,50),'owners':arr(ref('AuditDirectoryActor'),0,50),
    'next_cursor':nullable(string(maxlen=1024))},['plans','assignments','reviewers','owners','next_cursor'])
audit_detail_required = [*audit_plan_req_required,'state','lead_id','scope_sha256','approval','samples','workpapers','findings','evidence_pack','report','policy_status']
resource('AuditPlanDetail',{**S['AuditPlanRequest']['properties'],'state':audit_workflow,'lead_id':U,'scope_sha256':SHA,
    'approval':nullable(ref('AuditPlanApproval')),'samples':audit_entries('AuditSample'),'workpapers':audit_entries('AuditWorkpaper'),
    'findings':audit_entries('AuditPlanFinding'),'evidence_pack':nullable(ref('AuditEvidencePack')),'report':nullable(ref('AuditBoardReport')),'report_history':audit_entries('AuditBoardReport'),
    'report_deliveries':audit_entries('AuditReportDelivery'),
    'policy_status':enum('TBD'),'approval_returns':audit_entries('AuditPlanReturnEntry'),
    'population_gaps':audit_entries('AuditPopulationGapEntry'),'access_requests':audit_entries('AuditAccessRequestEntry')},
    audit_detail_required)
# UC03 matching operations
matching_event='portfolio_matching.action_recorded'
op('M03','get','/customers/{customer_id}/portfolio-matching','get_portfolio_matching',None,'PortfolioMatchingStaffView','讀取目前或指定歷史版匹配與釐清狀態','suitability_reviewer',extra_params=[{'in':'query','name':'evaluation_version','required':False,'schema':{'type':'integer','minimum':1}}])
op('M03','post','/customers/{customer_id}/portfolio-matching/evaluations','evaluate_portfolio_matching','PortfolioMatchingEvaluationRequest','PortfolioMatchingStaffView','用權威資料重算匹配或開啟當前版釐清','suitability_reviewer',cas=True,event=matching_event)
op('M03','get','/member/portfolio-matching','get_member_portfolio_matching',None,'PortfolioMatchingMemberView','本人讀取目前可比較的模型組合與核定固定方案','member','customer')
op('M03','post','/member/portfolio-matching/selection','choose_member_portfolio_matching','PortfolioMatchingSelectionRequest','PortfolioMatchingMemberView','本人選擇、放棄或重新開啟一次匹配交接','member','customer',cas=True,event=matching_event)
op('M03','get','/portfolio-matching/metrics','get_portfolio_matching_metrics',None,'PortfolioMatchingMetrics','讀取同期間及規則版本的匹配與推薦接受率','suitability_reviewer',etag=False,extra_params=[{'in':'query','name':'cohort','required':False,'schema':{'type':'string','pattern':r'^[0-9]{4}-(?:0[1-9]|1[0-2])/[a-z0-9-]{1,80}$'}}])
evaluation_version_param={'in':'query','name':'evaluation_version','required':False,'schema':{'type':'integer','minimum':1}}
op('M03','get','/customers/{customer_id}/portfolio-matching/clarification','get_portfolio_matching_clarification',None,'PortfolioMatchingClarification','讀取釐清抽屜的資料時點、網站更正案與專業判斷','suitability_reviewer',extra_params=[evaluation_version_param])
op('M03','post','/customers/{customer_id}/portfolio-matching/clarification','record_portfolio_matching_judgement','PortfolioMatchingJudgementRequest','PortfolioMatchingClarification','保存附理由的專業判斷或處理建議，不改規則結果與契約','suitability_reviewer',cas=True,event=matching_event)
op('M03','get','/customers/{customer_id}/portfolio-matching/contract-impact','get_portfolio_matching_contract_impact',None,'PortfolioMatchingContractImpact','比較兩次評估並列出受影響契約與升級申辦','suitability_reviewer',etag=False,extra_params=[{'in':'query','name':name,'required':True,'schema':{'type':'integer','minimum':1}} for name in ('previous_version','current_version')])
op('M03','get','/customers/{customer_id}/available-services','get_customer_available_services',None,'CustomerAvailableServices','業務唯讀客戶可申辦的既有組合與中性狀態','sales',etag=False)
op('M03','get','/customers/{customer_id}/portfolio-matching/overdue-notices','list_portfolio_matching_overdue_notices',None,'PortfolioMatchingOverdueNotices','讀取客戶資料逾期重評通知與仍有效服務範圍','suitability_reviewer',etag=False)
op('M03','get','/member/portfolio-matching/overdue-notices','list_member_portfolio_matching_overdue_notices',None,'MemberPortfolioMatchingOverdueNotices','本人讀取資料逾期通知與仍有效服務範圍','member','customer',etag=False)
# UC03 matching schemas
matching_states=enum('eligible','needs_review','no_match')
matching_rates=nullable({'type':'number','minimum':0,'maximum':1})
matching_count={'type':'integer','minimum':0}
add('PortfolioMatchingOffer',{'offer_version':string(maxlen=40),'service_name':string(maxlen=240),'term_months':POS,'billing_interval':enum('month','year','one_time'),'amount':DEC,'currency':{'type':'string','pattern':'^[A-Z]{3}$'}})
add('PortfolioMatchingCandidate',{'portfolio_ref':string(maxlen=256),'listing_version':POS,'name':string(maxlen=240),'market':string(maxlen=120),'risk_level':string(maxlen=80),'risk_as_of':T,'description_version':string(maxlen=80),'description':string(maxlen=12000),'state':enum('eligible','needs_review','excluded'),'reason':string(maxlen=80),'offer':nullable(ref('PortfolioMatchingOffer'))})
extend('PortfolioMatchingCandidate',{'sale_status':{**enum('available','unavailable','unknown'),
    'description':'審查人目前查詢及命令回應依候選版本即時查詢的新售狀態。歷史評次及會員檢視省略。只有 available 且適合度仍有效才可列為可申辦。'}},required=[])
add('PortfolioMatchingRun',{'evaluation_version':POS,'evaluated_at':T,'state':matching_states,'rule_version':string(maxlen=80)})
matching_view={'version':POS,'evaluation_version':nullable(POS),'evaluated_at':nullable(T),'rule_version':nullable(string(maxlen=80)),'state':matching_states,'reason':string(maxlen=80),'declined':B,'handoff_id':nullable(U),'candidates':arr(ref('PortfolioMatchingCandidate'),0,5000)}
add('PortfolioMatchingMemberView',matching_view)
add('PortfolioMatchingStaffView',{**matching_view,'assessment_ref':nullable(U),'profile_version':nullable(string(maxlen=160)),'cohort':nullable(string(maxlen=100)),'stale':B,'clarification_requested':B,'history':arr(ref('PortfolioMatchingRun'),0,20)})
add('PortfolioMatchingEvaluationRequest',{'action':enum('evaluate','request_clarification')})
matching_selection_refs=arr({'type':'string','minLength':1,'maxLength':256},0,10)|{'uniqueItems':True}
add('PortfolioMatchingSelectionRequest',{'action':enum('decline','select','resume'),'portfolio_refs':matching_selection_refs})
S['PortfolioMatchingSelectionRequest']['allOf']=[{'if':{'properties':{'action':{'const':'select'}}},'then':{'properties':{'portfolio_refs':{'minItems':1}}},'else':{'properties':{'portfolio_refs':{'maxItems':0}}}}]
add('PortfolioMatchingReasonCount',{'reason':string(maxlen=80),'members':POS})
add('PortfolioMatchingMetrics',{'cohort':string(maxlen=100),'as_of':T,'evaluated_members':matching_count,'matched_members':matching_count,'recommended_portfolios':matching_count,'subscribed_portfolios':matching_count,'match_rate':matching_rates,'acceptance_rate':matching_rates,'no_match_reasons':arr(ref('PortfolioMatchingReasonCount'),0,100),'due_reassessments':matching_count,'completed_reassessments':matching_count,'overdue_reassessments':matching_count,'reassessment_rate':matching_rates})
# S03.2 clarification. Judgements never change a rule result or a contract.
matching_judgements=enum('explain','request_correction','confirm_no_match','report_source_failure','propose_rule_review','propose_service_handling')
matching_handlings=enum('continue','restrict_new_advice','contract_adjustment')
add('PortfolioMatchingJudgement',{'evaluation_version':POS,'action':matching_judgements,'reason':string(maxlen=1000),'actor_id':U,'recorded_at':T,'contract_id':nullable(U),'handling':nullable(matching_handlings)})
add('PortfolioMatchingWebsiteCorrection',{'id':U,'status':string(maxlen=80),'requested_fields':arr(string(maxlen=120),0,100),'requested_at':T,'last_reply_at':nullable(T),'related':B})
# The answers and requirements one run used. A member or sales view must never reuse these.
add('PortfolioMatchingCustomerProfile',{'assessed_at':nullable(T),'risk_tolerance':nullable(string(maxlen=80)),'horizon_months':nullable({'type':'integer','minimum':0}),'liquidity_need':nullable(string(maxlen=80)),'preferred_risk':nullable(string(maxlen=80)),'allowed_risks':arr(string(maxlen=80),0,100),'restricted_markets':arr(string(maxlen=120),0,500),'denied_services':nullable(arr(string(maxlen=80),0,20))})
add('PortfolioMatchingRequirement',{'portfolio_ref':string(maxlen=256),'min_horizon_months':nullable({'type':'integer','minimum':0}),'liquidity_needs':nullable(arr(string(maxlen=80),0,100))})
add('PortfolioMatchingClarification',{'customer_id':U,'version':POS,'evaluation_version':nullable(POS),'stale':B,'profile_updated_at':nullable(T),'profile_valid_until':nullable(T),'customer_profile':nullable(ref('PortfolioMatchingCustomerProfile')),'requirements':arr(ref('PortfolioMatchingRequirement'),0,5000),'progress':nullable(enum('clarifiable','correction_pending','correction_unverified','waiting_customer','customer_replied','rule_conflict','no_match_confirmed','source_failed')),'website_corrections':nullable(arr(ref('PortfolioMatchingWebsiteCorrection'),0,20)),'judgements':arr(ref('PortfolioMatchingJudgement'),0,100),'allowed_actions':arr(matching_judgements,0,6)})
add('PortfolioMatchingJudgementRequest',{'action':matching_judgements,'reason':{'type':'string','minLength':1,'maxLength':1000},'contract_id':U,'handling':matching_handlings},['action','reason'])
S['PortfolioMatchingJudgementRequest']['allOf']=[{'if':{'properties':{'action':{'const':'propose_service_handling'}}},'then':{'required':['contract_id','handling']},'else':{'properties':{'contract_id':False,'handling':False}}}]
# UC-03-C contract impact. An unknown answer has no lists, so it cannot read as no impact.
matching_conclusion={'conclusion':enum('supported','not_supported','undetermined'),'reason':string(maxlen=80)}
matching_contract={'id':U,'version':POS}
matching_in_force=enum('pending_company_acceptance','accepted','effective','suspended')
add('PortfolioMatchingEvaluationBasis',{'evaluation_version':POS,'evaluated_at':T,'state':matching_states,'reason':string(maxlen=80),'rule_version':string(maxlen=80),'assessment_ref':nullable(U),'profile_version':nullable(string(maxlen=160))})
add('PortfolioMatchingConclusion',matching_conclusion)
add('PortfolioMatchingModelSide',{**matching_conclusion,'listing_version':nullable(POS),'risk_level':nullable(string(maxlen=80))})
add('PortfolioMatchingModelChange',{'portfolio_ref':string(maxlen=256),'previous':ref('PortfolioMatchingModelSide'),'current':ref('PortfolioMatchingModelSide'),'changed':B})
add('PortfolioMatchingLinkedModel',{'portfolio_ref':string(maxlen=256),'previous':ref('PortfolioMatchingConclusion'),'current':ref('PortfolioMatchingConclusion'),'affected':B,'follow_up':nullable(enum('contract_adjustment_review','upgrade_not_supported','own_terms_review','awaiting_data'))})
add('PortfolioMatchingLinkedContract',{**matching_contract,'status':matching_in_force,'portfolios':arr(ref('PortfolioMatchingLinkedModel'),1)})
add('PortfolioMatchingOtherContract',{**matching_contract,'status':matching_in_force,'service_codes':arr(string(maxlen=80),1),'follow_up':enum('own_terms_review')})
add('PortfolioMatchingEndedContract',{**matching_contract,'status':enum('expired','terminated'),'portfolio_refs':arr(string(maxlen=256),0)})
add('PortfolioMatchingUpgradeRequest',{**matching_contract,'preceding_contract_id':U,'portfolios':arr(ref('PortfolioMatchingLinkedModel'),1)})
matching_impact={'customer_id':U,'previous':ref('PortfolioMatchingEvaluationBasis'),'current':ref('PortfolioMatchingEvaluationBasis'),'is_latest':B,'stale':B,'portfolios':arr(ref('PortfolioMatchingModelChange'),0,5000)}
matching_lists={'affected_contracts':'LinkedContract','unaffected_contracts':'LinkedContract','other_contracts':'OtherContract','ended_contracts':'EndedContract','upgrade_requests':'UpgradeRequest'}
add('PortfolioMatchingKnownContractImpact',{**matching_impact,'status':{'const':'known'},'reason':{'type':'null'},'association_snapshot':obj({'source_version':POS,'observed_at':T,'valid_until':T,'complete':{'const':True}}),
 **{name:obj({'items':arr(ref('PortfolioMatching'+item)),'count':matching_count}) for name,item in matching_lists.items()}})
add('PortfolioMatchingUnknownContractImpact',{**matching_impact,'status':{'const':'unknown'},'reason':enum('unavailable','incomplete','expired','unverified'),**{name:{'type':'null'} for name in ('association_snapshot',*matching_lists)}})
S['PortfolioMatchingContractImpact']={'oneOf':[ref('PortfolioMatchingKnownContractImpact'),ref('PortfolioMatchingUnknownContractImpact')]}
# Sales reads the member's own choices. No reason, risk or Profile field belongs here.
add('CustomerAvailableService',{'portfolio_ref':string(maxlen=256),'listing_version':POS,'name':string(maxlen=240),'description':string(maxlen=12000),'offer':ref('PortfolioMatchingOffer')})
add('CustomerAvailableServices',{'customer_id':U,'evaluated_at':nullable(T),'state':enum('available','none','pending'),'declined':B,'services':arr(ref('CustomerAvailableService'),0,5000),'selected_portfolio_refs':arr(string(maxlen=256),0,10)})
# UC-03-C-E01 overdue suitability reassessment notice records. Template wording and timing policy remain TBD.
matching_overdue_state=enum('queued','sent','failed','unknown','superseded')
add('PortfolioMatchingOverdueNotice',{'notice_id':U,'evaluation_version':POS,'profile_valid_until':T,'suspended_scope':string(maxlen=80),'continuing_services':arr(string(maxlen=80),0,50),'continuing_contract_ids':arr(U,0,50),'continuing_services_known':B,'template_version':string(maxlen=80),'policy_status':enum('TBD'),'state':matching_overdue_state,'idempotency_key':string(maxlen=160),'attempts':matching_count,'provider_receipt_ref':nullable(string(maxlen=160)),'last_error_code':nullable(string(maxlen=80)),'created_at':T,'sent_at':nullable(T),'updated_at':T})
add('PortfolioMatchingOverdueNotices',{'customer_id':U,'notices':arr(ref('PortfolioMatchingOverdueNotice'),0,50)})
add('MemberPortfolioMatchingOverdueNotice',{'notice_id':U,'profile_valid_until':T,'suspended_scope':string(maxlen=80),'continuing_services':arr(string(maxlen=80),0,50),'continuing_services_known':B,'template_version':string(maxlen=80),'policy_status':enum('TBD'),'state':matching_overdue_state,'provider_receipt_ref':nullable(string(maxlen=160)),'created_at':T,'sent_at':nullable(T),'updated_at':T})
add('MemberPortfolioMatchingOverdueNotices',{'notices':arr(ref('MemberPortfolioMatchingOverdueNotice'),0,50)})
# UX4-PEOPLE. Dates and scope are carried from each approval; policy remains TBD.
PEOPLE_ROLE = enum('analyst','analyst_signer','analyst_reviewer','delivery_operator','sales')
PEOPLE_SYMBOL = {'type':'string','pattern':r'^[A-Z0-9_]{1,16}:[A-Z0-9._-]{1,40}$'}
PEOPLE_MONTH = {'type':'string','pattern':r'^\d{4}-(0[1-9]|1[0-2])$'}
PEOPLE_REASON = string(maxlen=400)
PEOPLE_SCOPE = {'role':enum('analyst_signer'),'purpose':enum('analyst_report'),'classification':enum('research_confidential'),
    'resource_id':nullable(U),'valid_until':T}
PEOPLE_FIELDS = {
    'hire':obj({'roles':arr(PEOPLE_ROLE,0,5)}),
    'transfer':obj({'roles':arr(PEOPLE_ROLE,0,5)}),
    'departure':obj({}),
    'qualification':obj({'credential_id':U,'valid_until':T}),
    'training':obj({'course_code':string(maxlen=80),'valid_until':T}),
    'grant':obj(PEOPLE_SCOPE,['role','purpose','classification','valid_until']),
    'revoke':obj({'role':PEOPLE_ROLE,'resource_id':nullable(U)},['role']),
    'delegate':obj({**PEOPLE_SCOPE,'delegator_id':U},['role','delegator_id','purpose','classification','valid_until']),
    'review':obj({'review_due_at':T}),
    'trade_declaration':obj({'period':PEOPLE_MONTH,'instruments':arr(PEOPLE_SYMBOL,0,100)}),
    'conflict_disclosure':obj({'instruments':arr(PEOPLE_SYMBOL,1,100)}),
    'clear_conflict':obj({'disclosure_id':U}),
}
S['PeopleChangeRequest']={'oneOf':[obj({'kind':enum(kind),'details':details,'effective_at':T,'reason':PEOPLE_REASON,'evidence_id':U})
    for kind,details in PEOPLE_FIELDS.items()]}
add('PeopleChangeDecision',{'decision':enum('approve','return'),'reason':PEOPLE_REASON})
add('PeopleAccessRule',{'role':PEOPLE_ROLE,'purpose':string(maxlen=80),
    'classification':enum('internal','customer_confidential','research_confidential','aml_restricted'),
    'resource':string(maxlen=80),'max_seconds':POS,'delegable':B})
add('PeoplePolicy',{'status':enum('TBD'),'mode':enum('synthetic'),'version':string(maxlen=80),
    'pending_company_decisions':arr(string(maxlen=160),0,20),
    'access_rules':arr(ref('PeopleAccessRule'),0,200)},
    ['status','mode','version','pending_company_decisions'])
add('PeopleStaff',{'staff_id':U,'name':string(maxlen=160),'employment':enum('active','departed','unknown'),
    'roles':arr(string(maxlen=80),0,100),'revision':POS,'qualification_required':B,'review_due_at':nullable(T)})
add('PeopleStaffList',{'items':arr(ref('PeopleStaff'),0,10000),'policy':ref('PeoplePolicy')})
add('PeopleChange',{'id':U,'staff_id':U,'kind':enum(*PEOPLE_FIELDS),'revision':POS,'state':enum('requested','approved','returned'),
    'maker_id':U,'checker_id':nullable(U),'effective_at':T,'proposed_at':T,'decided_at':nullable(T),
    'details':{'anyOf':list(PEOPLE_FIELDS.values())},'reason':PEOPLE_REASON,'evidence_id':U,
    'decision_reason':nullable(PEOPLE_REASON),'policy_version':string(maxlen=80)})
add('PeopleStaffDetail',{'staff':ref('PeopleStaff'),'history':arr(ref('PeopleChange'),0,10000),'policy':ref('PeoplePolicy'),
    'allowed_changes':arr(enum(*PEOPLE_FIELDS),0,12),'can_review':B,
    'effective_access':arr(U,0,10000),'active_conflict_count':{'type':'integer','minimum':0},'disclosures_redacted':B},
    ['staff','history','policy','allowed_changes','can_review'])
S['PeopleWorkCommand']={'oneOf':[
    obj({'action':enum('recuse'),'reason':PEOPLE_REASON,'evidence_id':U}),
    obj({'action':enum('assign'),'assignee_id':U,'reason':PEOPLE_REASON,'evidence_id':U}),
]}
add('PeopleWorkAction',{'action':enum('recuse','assign'),'actor_id':U,'at':T,'reason':PEOPLE_REASON,'evidence_id':U,
    'previous_assignee_id':nullable(U),'assignee_id':nullable(U),'revision':POS})
add('PeopleWorkItem',{'tenant_id':U,'report_version_id':U,'title':string(maxlen=300),'instruments':arr(string(maxlen=160),0,100),
    'revision':POS,'assignee_id':nullable(U),'state':enum('draft','in_review','changes_requested','ready_to_sign','signature_pending','signed','superseded','withdrawn','expired'),'expires_at':T,
    'signing_block':nullable(string(maxlen=100)),'assignee_signing_block':nullable(string(maxlen=100)),
    'allowed_actions':arr(enum('recuse','assign'),0,2),
    'eligible_assignees':arr(obj({'staff_id':U,'name':string(maxlen=160)}),0,10000),'history':arr(ref('PeopleWorkAction'),0,10000)})
add('PeopleWorkList',{'items':arr(ref('PeopleWorkItem'),0,10000),'policy':ref('PeoplePolicy')})
# UX4-FINANCE uses the existing M14 command and M12 adjustment authority.
finance_trace_roles = 'finance_operator,finance_checker'
op('M14','get','/finance/payments/{payment_id}/trace','get_payment_trace',None,'FinancePaymentTrace','按原付款核對應收、PSP／銀行、手續費、預收及期間收入',finance_trace_roles,etag=False)
op('M14','get','/finance/reconciliation-items/{item_id}/source','get_reconciliation_source',None,'FinanceReconciliationSource','從差異追到清算行及原付款，如已配對',finance_trace_roles)
op('M14','post','/finance/refunds/preview','preview_refund','RefundCreate','FinanceRefundPreview','按原付款與發票期間驗證並試算分配，保存可重驗的 SHA-256','finance_operator,service_agent',etag=False)
op('M14','get','/finance/refunds/{refund_id}/impact','get_refund_impact',None,'FinanceRefundImpact','查退款原款、制度版本、核准證據、外退回執及調帳',finance_trace_roles)
op('M12','get','/commissions/refunds/{refund_id}/trace','get_refund_commission_trace',None,'FinanceRefundCommissionTrace','依已確認退款追原所得、原獎金批次及補正紀錄',finance_trace_roles+',commission_operator,commission_approver',etag=False)
def finance_records(item):
 return {'type':'array','items':ref(item)}
S['RefundCreate']['properties']['preview_sha256'] = SHA
add('FinanceSettlementSourceLine',{'import_id':U,'provider':string(maxlen=80),'batch_ref':string(maxlen=160),
    'settlement_date':D,'statement_asset_id':U,'statement_sha256':SHA,'provider_transaction_ref':string(maxlen=256),
    'bank_line_ref':string(maxlen=256),'gross':ref('Money'),'fee':ref('Money'),'net':ref('Money')})
add('FinanceTraceSettlement',{'id':U,'provider_settlement_ref':string(maxlen=420),'bank_line_ref':string(maxlen=256),
    'statement_line':nullable(ref('FinanceSettlementSourceLine')),'gross':ref('Money'),'fee':ref('Money'),'net':ref('Money')})
add('FinanceTraceRecognition',{'recognition_id':U,'run_id':U,'contract_service_id':U,'invoice_line_id':nullable(U),'period_start':D,'period_end':D,'original_untaxed':ref('Money')})
add('FinancePaymentTrace',{'payment_id':U,'application_id':nullable(U),'payment_state':string(maxlen=80),
    'provider':string(maxlen=80),'provider_transaction_ref':string(maxlen=256),'paid_at':nullable(T),
    'payment_evidence_asset_id':nullable(U),'original_payment':ref('Money'),'refunded':ref('Money'),
    'invoice':nullable(ref('Invoice')),'invoice_number':nullable(string(maxlen=160)),'settlements':finance_records('FinanceTraceSettlement'),
    'recognitions':finance_records('FinanceTraceRecognition'),'prepayment_remaining':nullable(ref('Money')),'earned_reversed':ref('Money')})
add('FinanceReconciliationSource',{'item':ref('ReconciliationItem'),'statement_line':nullable(ref('FinanceSettlementSourceLine')),'original_payment':nullable(ref('FinancePaymentTrace')),'resolution_evidence_asset_id':nullable(U)})
add('FinanceRefundPreview',{'customer_id':U,'contract_id':U,'original_payment_id':U,'invoice_id':U,'invoice_number':string(maxlen=160),
    'requested_amount':ref('Money'),'available_payment_amount':ref('Money'),'allocations':finance_records('RefundAllocation'),
    'calculation_policy_version':string(maxlen=80),'policy_status':enum('TBD'),'preview_sha256':SHA})
add('FinanceTraceJournalLine',{'account_code':string(maxlen=80),'debit':ref('Money'),'credit':ref('Money')})
add('FinanceTraceJournal',{'id':U,'source_id':U,'source_type':enum('refund'),'accounting_date':D,'lines':finance_records('FinanceTraceJournalLine')})
add('FinanceRefundImpact',{'refund':ref('Refund'),'source':ref('FinancePaymentTrace'),'allocation_snapshot_id':nullable(U),
    'refund_policy_version':string(maxlen=80),'policy_status':enum('TBD'),'customer_request_evidence_id':U,
    'approval_evidence_asset_ids':arr(U,0,100),'provider_receipt_asset_id':nullable(U),'journal':nullable(ref('FinanceTraceJournal'))})
add('FinanceRefundCommissionEntry',{'original_entry_id':U,'original_run_id':U,'recognition_id':U,'original_recipient_id':nullable(U),
    'refund_earned_reversal':ref('Money'),'proposed_adjustment':ref('Money'),'adjustment':nullable(ref('CommissionAdjustment'))})
add('FinanceRefundCommissionTrace',{'refund_id':U,'allocation_snapshot_id':U,'items':finance_records('FinanceRefundCommissionEntry'),
    'affected_recognition_ids':arr(U,0,100)})
# CRM UX v4 source policy, fixed recommendations and cohorts.
CRM_SOURCE = enum('S01','S02','S03','S04','S05','S06','S07')
CRM_COUNT = {'type':'integer','minimum':0}
CRM_RATE = {'type':'number','minimum':0,'maximum':1}
CRM_REASON = string(maxlen=80)
CRM_PERIOD = {'type':'string','pattern':r'^\d{4}-\d{2}$'}
CRM_CONTACT = enum('contacted','unreachable','interested','deferred','applying','waitlisted')
CRM_CHANNEL = enum('phone','message','email','meeting')
CRM_FAILURE = enum('declined','unsuitable','application_failed','no_new_service_need','withdrawn')
CRM_CLASSIFICATION = enum('service_request','source_corrected')
CRM_CASE_ACTION = enum('request_assessment','recommend','record_outcome','close_failed','reclassify')
add('CrmFixedOffer',{'code':string(maxlen=80),'version':string(maxlen=40),'title':string(maxlen=160),
    'amount':S['Money']['properties']['amount'],'currency':S['Money']['properties']['currency'],
    'billing_interval':enum('month','year','one_time'),'terms':string(maxlen=500),'service_code':string(maxlen=80),'status':enum('approved')})
add('CrmSourceSettings',{'maturity_days':{'type':'integer','minimum':1,'maximum':3650},
    'minimum_sample':{'type':'integer','minimum':1,'maximum':100000},'minimum_signals':{'type':'integer','minimum':0,'maximum':100000},
    'renewal_window_days':nullable({'type':'integer','minimum':1,'maximum':3650}),
    'observation_window_days':nullable({'type':'integer','minimum':1,'maximum':3650}),
    'contact_cooldown_days':nullable({'type':'integer','minimum':1,'maximum':3650})},
    ['maturity_days','minimum_sample','minimum_signals'],'觀察窗口與聯絡冷卻期為 null 時表示待公司核定，只可試算，不能核准或分派。')
add('CrmReasonCount',{'reason':CRM_REASON,'count':CRM_COUNT})
add('CrmSourceSimulation',{'at':T,'sample':CRM_COUNT,'baseline_number':nullable(POS),
    'baseline':arr(ref('CrmReasonCount')),'draft':arr(ref('CrmReasonCount')),
    'candidates':arr(obj({'signal_id':U,'customer_id':U,'reason':CRM_REASON}),0,100000)})
CRM_FINDING = enum('valid','misjudged','data_missing')
CRM_FIELDS = arr(string(maxlen=80),1,20)
CRM_RULE_STATUS = enum('draft','simulated','sample_failed','submitted','approved','returned')
add('CrmSampleReview',{'at':T,'actor_id':U,'note':string(maxlen=500),
    'rows':arr(obj({'signal_id':U,'customer_id':U,'finding':CRM_FINDING,'reason':nullable(string(maxlen=500))}),1,200)})
add('CrmDataUse',{'field':string(maxlen=80),'purpose':CRM_REASON,'approved':B,'version':string(maxlen=80),'reason':nullable(string(maxlen=500))})
add('CrmDemand',{'evidence_id':U,'kind':enum('question','request','dissatisfaction','cancellation'),'summary':string(maxlen=500),'recorded_at':T})
add('CrmDataItem',{'item':string(maxlen=80),'purpose':string(maxlen=200),'status':enum('valid','missing','expired','unsuitable'),
    'required':B,'version':nullable(string(maxlen=80))})
add('CrmCapacity',{'status':enum('available','full','unknown'),'next_available_on':nullable(D)})
add('CrmRenewal',{'ends_at':T,'mode':enum('manual','automatic'),'payment':enum('none','unknown','failed','settled'),'payment_id':nullable(U),
    'successor_contract_id':nullable(U)})
add('CrmPriorOpportunity',{'opportunity_id':U,'source':nullable(CRM_SOURCE),'owner_id':nullable(U),'outcome':CRM_REASON,'closed_at':T},
    d='同客戶、同目標服務最近一次已結束的機會。新週期由此接續；開啟原案仍依原案權限。')
crm_facts={'data_items':arr(ref('CrmDataItem'),0,20),'capacity':nullable(ref('CrmCapacity')),
    'renewal':nullable(ref('CrmRenewal')),'existing_entitlement_id':nullable(U)}
add('CrmSourceRule',{'number':POS,'revision':POS,'status':CRM_RULE_STATUS,
    'effective_from':T,'maker_id':nullable(U),'checker_id':nullable(U),'condition':CRM_REASON,
    'consent_purpose':CRM_REASON,'denominator':enum('mature_valid_assigned'),'settings':ref('CrmSourceSettings'),
    'simulation':nullable(ref('CrmSourceSimulation')),'undecided_parameters':arr(string(maxlen=80),0,10),'data_fields':CRM_FIELDS,
    'sample_review':nullable(ref('CrmSampleReview')),'return_reason':nullable(string(maxlen=500)),'first_batch_at':nullable(T)},
    ['number','revision','status','effective_from','maker_id','checker_id','condition','consent_purpose','denominator','settings',
     'simulation','undecided_parameters','data_fields','sample_review','return_reason'])
S['CrmSourceRuleCommand']={'oneOf':[
    obj({'action':enum('draft','revise'),'number':POS,'settings':ref('CrmSourceSettings'),'effective_from':T,'data_fields':CRM_FIELDS},
        ['action','number','settings','effective_from']),
    obj({'action':enum('submit'),'number':POS,'note':string(maxlen=500),
         'sample':arr(obj({'signal_id':U,'finding':CRM_FINDING,'reason':nullable(string(maxlen=500))},['signal_id','finding']),1,200)}),
    obj({'action':enum('return'),'number':POS,'reason':string(maxlen=500)}),
    obj({'action':enum('simulate','approve'),'number':POS}),
]}
add('CrmSourceGenerate',{'number':POS})
add('CrmSourceCandidate',{'signal_id':U,'customer_id':U,'segment':string(maxlen=160),'source':CRM_SOURCE,
    'condition':CRM_REASON,'consent_purpose':CRM_REASON,'consent_evidence_id':nullable(U),'rule_number':POS,
    'evaluated_at':T,'reason':CRM_REASON,'offer':nullable(ref('CrmFixedOffer')),'opportunity_id':nullable(U),
    'owner_id':nullable(U),'assigned_at':nullable(T),'mature_at':nullable(T),'outcome':nullable(CRM_REASON),
    'opportunity_state':nullable(CRM_REASON),'next_step_due_at':nullable(T),'occurred_at':T,'campaign':string(maxlen=160),
    'current_service':nullable(string(maxlen=80)),'current_contract_id':nullable(U),'demand':nullable(ref('CrmDemand')),
    'checks':arr(obj({'code':CRM_REASON,'passed':B,'reason':nullable(CRM_REASON)}),0,40),'waiting':B,'handler':nullable(CRM_REASON),
    'linked_opportunity_id':nullable(U),'prior_opportunity':nullable(ref('CrmPriorOpportunity')),**crm_facts,
    'history':arr(obj({'evaluated_at':T,'rule_number':POS,'reason':CRM_REASON}),0,1000)})
add('CrmSourceGeneration',{'decisions':arr(ref('CrmSourceCandidate'),0,100000)})
add('CrmSourceView',{'source':CRM_SOURCE,'as_of':T,'policy_state':enum('TBD'),'configuration':enum('synthetic','configured'),
    'feed_state':enum('ready','unavailable'),'assignable':B,'blockers':arr(CRM_REASON,0,10),
    'data_uses':arr(ref('CrmDataUse'),0,100),'active_rule':nullable(POS),'rules':arr(ref('CrmSourceRule'),0,100000),
    'preview':arr(ref('CrmSourceCandidate'),0,100000),'decisions':arr(ref('CrmSourceCandidate'),0,100000),
    'allowed_actions':arr(enum('draft','revise','simulate','submit','approve','return','generate'))})
S['CrmSourceCaseCommand']={'oneOf':[
    obj({'action':enum('recommend','request_assessment')}),
    obj({'action':enum('record_outcome'),'outcome':CRM_CONTACT,'next_step':string(maxlen=500),'contacted_at':nullable(T),
         'channel':nullable(CRM_CHANNEL),'need_summary':nullable(string(maxlen=500)),'next_step_due_at':nullable(T)},
        ['action','outcome','next_step']),
    obj({'action':enum('close_failed'),'outcome':CRM_FAILURE,'withdrawn_at':nullable(T)},['action','outcome']),
    obj({'action':enum('reclassify'),'classification':CRM_CLASSIFICATION,'reason':string(maxlen=500)}),
]}
add('CrmSourceCase',{'opportunity':ref('Opportunity'),'source':CRM_SOURCE,'rule_number':POS,'condition':CRM_REASON,
    'segment':string(maxlen=160),'consent_purpose':CRM_REASON,'consent_evidence_id':nullable(U),'outreach_exclusion':nullable(CRM_REASON),
    'assigned_at':T,'mature_at':T,'offer':ref('CrmFixedOffer'),'recommended_at':nullable(T),'current_service':nullable(string(maxlen=80)),
    'current_contract_id':nullable(U),'current_entitlement_id':nullable(U),'original_service_active':nullable(B),
    'failure_reason':nullable(enum(*CRM_FAILURE['enum'],'misclassified')),'outcome':string(maxlen=80),'next_step':nullable(string(maxlen=500)),
    'maintenance_owner_id':nullable(U),'current_maintenance_owner_id':nullable(U),'facilitator_id':nullable(U),
    'commission_recipient_id':nullable(U),'conversion':nullable(ref('Conversion')),'activities':arr(ref('SalesActivity'),0,100000),
    'sources':arr(obj({'signal_id':U,'source':CRM_SOURCE,'condition':CRM_REASON,'occurred_at':T,'recorded_at':T,
        'campaign':string(maxlen=160),'consent_purpose':CRM_REASON,'original':B}),0,1000),
    'prior_opportunity':nullable(ref('CrmPriorOpportunity')),
    'demand':nullable(ref('CrmDemand')),'need_summary':nullable(string(maxlen=500)),'need_confirmed':B,'need_confirmed_at':nullable(T),
    'contacts':arr(obj({'recorded_at':T,'actor_id':U,'outcome':CRM_CONTACT,'next_step':string(maxlen=500),'contacted_at':nullable(T),
        'channel':nullable(CRM_CHANNEL),'need_summary':nullable(string(maxlen=500)),'next_step_due_at':nullable(T)}),0,1000),
    'next_step_due_at':nullable(T),'assessment_requested_at':nullable(T),
    'assessment_blockers':arr(CRM_REASON,0,10),'offer_blockers':arr(CRM_REASON,0,10),'restricted_since':nullable(T),
    'service_cases':arr(obj({'id':U,'category':CRM_REASON,'priority':CRM_REASON,'open':B,'resolved_at':nullable(T)}),0,1000),
    **crm_facts,'date_corrections':arr(obj({'signal_id':U,'before':T,'after':T,'reason':CRM_REASON,'recorded_at':T}),0,100),
    'withdrawn_at':nullable(T),'reclassified':nullable(obj({'classification':CRM_CLASSIFICATION,'reason':string(maxlen=500),
        'actor_id':U,'recorded_at':T,'service_case_id':nullable(U)})),
    'conversion_progress':obj({'accepted':B,'paid':B,'active':B}),'allowed_actions':arr(CRM_CASE_ACTION)})
crm_kpi={'assigned':CRM_COUNT,'sample':CRM_COUNT,'denominator':CRM_COUNT,'immature':CRM_COUNT,'misclassified':CRM_COUNT,'successes':CRM_COUNT,
    'valid_demand':CRM_COUNT,'minimum_sample':POS,'success_rate':nullable(CRM_RATE),'demand_rate':nullable(CRM_RATE),
    'assigned_from':T,'assigned_through':T,'data_completeness':enum('sufficient','insufficient_sample')}
crm_group={'offer':string(maxlen=128),'rule_number':POS,'month':CRM_PERIOD,'segment':string(maxlen=160),'campaign':string(maxlen=160)}
add('CrmSalesCohort',{'owner_id':U,**crm_kpi})
add('CrmSourceCohort',{**crm_group,**crm_kpi,'maturity_days':POS,'salespeople':arr(ref('CrmSalesCohort')),
    'opportunity_ids':arr(U,0,100000)})
add('CrmSourceScreening',{**crm_group,'sample':CRM_COUNT,'excluded':CRM_COUNT,'exclusion_rate':CRM_RATE,'reasons':arr(ref('CrmReasonCount'))})
add('CrmRuleComparison',{**{key: value for key, value in crm_group.items() if key!='rule_number'},
    'baseline_number':POS,'current_number':POS,'review_required':B})
add('CrmSourceCohorts',{'source':CRM_SOURCE,'as_of':T,'cohorts':arr(ref('CrmSourceCohort'),0,100000),
    'screening':arr(ref('CrmSourceScreening'),0,100000),'comparisons':arr(ref('CrmRuleComparison'),0,100000),'data_state':enum('synthetic','configured')})
# UX4-COMPLIANCE: M14's operational control surface, separate from AML.
compliance_readers = 'marketing,compliance_reviewer,compliance_supervisor,internal_auditor'
compliance_material_event = 'compliance.material_changed'
compliance_policy_event = 'compliance.policy_changed'
compliance_usage_event = 'compliance.usage_review_changed'
compliance_policy_owners = 'compliance_reviewer,compliance_supervisor,contract_supervisor'
op('M14','get','/compliance/materials','list_compliance_materials',None,'ComplianceMaterialQueue','列出廣告／活動素材與目前版本',compliance_readers,etag=False,
   extra_params=[{'$ref':'#/components/parameters/Limit'},{'$ref':'#/components/parameters/Cursor'}])
op('M14','post','/compliance/materials','create_compliance_material','ComplianceMaterialDraft','ComplianceMaterial','建立首版素材', 'marketing',status=201,event=compliance_material_event)
op('M14','get','/compliance/materials/{material_id}','get_compliance_material',None,'ComplianceMaterial','查看版次、覆核歷程、使用證據與來源成本',compliance_readers)
op('M14','post','/compliance/materials/{material_id}/versions','revise_compliance_material','ComplianceMaterialDraft','ComplianceMaterial','另立不可覆寫版本','marketing',status=201,cas=True,event=compliance_material_event)
op('M14','post','/compliance/materials/{material_id}/submissions','submit_compliance_material','ComplianceMaterialTarget','ComplianceMaterial','按版次及雜湊送法遵覆核','marketing',cas=True,event=compliance_material_event)
op('M14','post','/compliance/materials/{material_id}/decisions','decide_compliance_material','ComplianceMaterialDecision','ComplianceMaterial','獨立法遵退修、核准或主管撤回','compliance_reviewer,compliance_supervisor',cas=True,event=compliance_material_event)
op('M14','post','/compliance/materials/{material_id}/uses','record_compliance_material_use','ComplianceMaterialUseRequest','ComplianceMaterial','只允許依核准範圍使用的合成回執；關聯來源與成本。通路實際內容不符時仍回 201，並改列使用審查案件','marketing',status=201,cas=True,event=compliance_material_event)
op('M14','get','/compliance/materials/{material_id}/usage-review','get_compliance_usage_review',None,'ComplianceUsageReview','查看實際使用、核准比對、申報與逐通路止用狀態',compliance_readers)
for compliance_path,compliance_name,compliance_request,compliance_summary,compliance_roles in (
    ('takedowns','request_compliance_usage_takedown','ComplianceUsageTakedownRequest','逐通路登記止用要求；不代表已通知或已停止','marketing,compliance_reviewer,compliance_supervisor'),
    ('takedown-checks','recheck_compliance_usage_takedown','ComplianceUsageTakedownTarget','依原止用要求查詢結果，不產生新要求','marketing,compliance_reviewer,compliance_supervisor'),
    ('takedown-verifications','verify_compliance_usage_takedown','ComplianceUsageTakedownVerification','查無回執時以人工核驗證據確認停止','compliance_reviewer,compliance_supervisor'),
    ('escalations','escalate_compliance_usage_case','ComplianceUsageEscalation','證據不足的止用案件轉 UC-21；本案維持未結','compliance_reviewer,compliance_supervisor'),
    ('filings','record_compliance_usage_filing','ComplianceUsageFilingRequest','記錄一筆使用或案件的申報判斷與回執','compliance_reviewer,compliance_supervisor'),
    ('use-checks','recheck_compliance_material_use','ComplianceUsageCheckRequest','重新讀取通路實際內容並與核准版比對','marketing,compliance_reviewer,compliance_supervisor'),
    ('confirmations','confirm_compliance_material_use','ComplianceUsageConfirmationRequest','內容相符且申報齊備後確認實際使用','compliance_reviewer,compliance_supervisor'),
    ('closures','close_compliance_usage_deviation','ComplianceUsageClosure','全部通路停止且申報齊備後由異人結案','compliance_reviewer,compliance_supervisor')):
    op('M14','post','/compliance/materials/{material_id}/usage-review/'+compliance_path,compliance_name,compliance_request,'ComplianceUsageReview',compliance_summary,compliance_roles,cas=True,event=compliance_usage_event)
op('M14','get','/compliance/policies','get_compliance_policies',None,'CompliancePolicyBoard','查看 v25、內控、契約與揭露差異、責任人及版本證據',compliance_readers+',contract_supervisor')
op('M14','post','/compliance/policies/versions','propose_compliance_policy','CompliancePolicyProposal','CompliancePolicyBoard','責任人另立制度版本並送獨立覆核；非法遵審查員只能提交自己負責的文件',compliance_policy_owners,status=201,cas=True,event=compliance_policy_event)
op('M14','post','/compliance/policies/decisions','decide_compliance_policy','CompliancePolicyDecision','CompliancePolicyBoard','記錄合成制度覆核與補正要求；前置未齊的核定標為待生效','compliance_supervisor',cas=True,event=compliance_policy_event)
op('M14','post','/compliance/policies/supplements','supplement_compliance_policy','CompliancePolicySupplement','CompliancePolicyBoard','補上待生效版本缺少的訓練或申報回執',compliance_policy_owners,cas=True,event=compliance_policy_event)
op('M14','post','/compliance/policies/activations','activate_compliance_policy','CompliancePolicyActivation','CompliancePolicyBoard','由未參與準備的法遵查核前置後標為合成生效','compliance_reviewer,compliance_supervisor',cas=True,event=compliance_policy_event)
op('M14','get','/compliance/service-gates','get_compliance_service_gates',None,'ComplianceServiceGates','對客顯示與服務啟用的最小安全投影，未公司核定時均關閉','entitlement_service',auth='service',etag=False)

def compliance_text(length):
    return {**string(maxlen=length), 'minLength':1}
compliance_service = enum('model_signal_subscription','dedicated_member_portfolio')
compliance_scope = enum('existing_services', *compliance_service['enum'])
compliance_document = enum('business_plan_v25','internal_control','contract','disclosure')
compliance_version_state = enum('draft','submitted','returned','approved','superseded','withdrawn')
compliance_purpose = enum('advertisement','event')
compliance_audience = enum('public','prospects','members')
compliance_channel = enum('website','email','social','event','print')
compliance_count = {'type':'integer','minimum':0,'maximum':1000000000}
compliance_total = {'type':'integer','minimum':0}
def compliance_optional(name, optional):
    S[name]['required'] = [key for key in S[name]['required'] if key not in optional]
def compliance_history(name):
    return {'type':'array','items':ref(name)}
add('ComplianceEvidence',{'asset_id':U,'sha256':SHA,'label':compliance_text(160)})
# Optional members are omitted, never null, when a revision was sent without them.
add('ComplianceClaim',{'text':compliance_text(500),'kind':enum('performance','research','service_fact'),
    'performance_basis':nullable(enum('pool','model','customer_actual')),'source_ref':nullable(compliance_text(160)),'data_as_of':nullable(D)})
compliance_scope_terms = {'claims':arr(ref('ComplianceClaim'),0,20),'disclosure':compliance_text(2000),'valid_from':T,'valid_until':T}
add('ComplianceMaterialDraft',{'title':compliance_text(160),'purpose':compliance_purpose,'audience':compliance_audience,
    'channel':compliance_channel,'service_scope':compliance_scope,'source_ref':compliance_text(160),'content_asset_id':U,**compliance_scope_terms})
compliance_optional('ComplianceMaterialDraft',compliance_scope_terms)
material_target = {'revision':POS,'revision_sha256':SHA}
add('ComplianceFinding',{'claim_index':nullable({'type':'integer','minimum':0,'maximum':19}),'location':compliance_text(160),
    'category':enum('missing_evidence','content_error','policy_change'),'comment':compliance_text(1000)})
add('ComplianceFilingRuling',{'requirement':enum('required','not_required'),'basis':compliance_text(2000)})
compliance_ruling_terms = {'findings':arr(ref('ComplianceFinding'),1,20),'filing':ref('ComplianceFilingRuling')}
add('ComplianceMaterialTarget',material_target)
add('ComplianceMaterialDecision',{**material_target,'decision':enum('approve','return','withdraw'),'reason':compliance_text(2000),'evidence_asset_id':U,**compliance_ruling_terms})
compliance_optional('ComplianceMaterialDecision',compliance_ruling_terms)
add('ComplianceSpeaker',{'name':compliance_text(160),'qualification_ref':compliance_text(160),'qualification_valid_until':nullable(D)})
add('ComplianceActivity',{'held_at':T,'ended_at':T,'speakers':arr(ref('ComplianceSpeaker'),1,20),'attendees':compliance_count,
    'consent_refs':{**arr(compliance_text(160),0,1000),'uniqueItems':True},'consent_evidence_asset_id':nullable(U)})
add('ComplianceMaterialUseRequest',{**material_target,'purpose':compliance_purpose,'audience':compliance_audience,'channel':compliance_channel,
    'placement_ref':compliance_text(160),'evidence_asset_id':U,'cost_twd_cents':compliance_count,'opportunities':compliance_count,'conversions':compliance_count,'activity':ref('ComplianceActivity')})
compliance_optional('ComplianceMaterialUseRequest',('activity',))
add('ComplianceDecisionEvidence',{'decision':enum('approve','return','withdraw'),'actor_id':U,'at':T,'reason':compliance_text(2000),'evidence':ref('ComplianceEvidence'),**compliance_ruling_terms})
compliance_optional('ComplianceDecisionEvidence',compliance_ruling_terms)
add('ComplianceMaterialVersion',{'title':compliance_text(160),'purpose':compliance_purpose,'audience':compliance_audience,'channel':compliance_channel,
    'service_scope':compliance_scope,'source_ref':compliance_text(160),'revision':POS,'revision_sha256':SHA,'state':compliance_version_state,
    'created_by':U,'created_at':T,'content':compliance_text(12000),'content_evidence':ref('ComplianceEvidence'),'submitted_at':nullable(T),
    'effective_at':nullable(T),'decisions':compliance_history('ComplianceDecisionEvidence'),**compliance_scope_terms})
compliance_optional('ComplianceMaterialVersion',compliance_scope_terms)
add('CompliancePolicyUseReference',{'document':compliance_document,**material_target})
add('ComplianceMaterialUse',{'id':U,**material_target,'purpose':compliance_purpose,'audience':compliance_audience,'channel':compliance_channel,
    'source_ref':compliance_text(160),'placement_ref':compliance_text(160),'evidence':ref('ComplianceEvidence'),'approval_evidence':ref('ComplianceEvidence'),
    'policy_versions':arr(ref('CompliancePolicyUseReference'),0,4),'cost_twd_cents':compliance_count,'opportunities':compliance_count,'conversions':compliance_count,'used_at':T,'actor_id':U,'mode':enum('synthetic'),
    'activity':ref('ComplianceActivity'),'consent_evidence':nullable(ref('ComplianceEvidence'))})
compliance_optional('ComplianceMaterialUse',('activity','consent_evidence'))
add('ComplianceSourceMetrics',{'source_ref':compliance_text(160),'uses':POS,'first_used_at':T,'last_used_at':T,'cost_twd_cents':compliance_total,
    'opportunities':compliance_total,'conversions':compliance_total,
    'conversion_rate_bps':nullable({'type':'integer','minimum':0,'maximum':10000}),
    'cost_per_conversion_twd_cents':nullable(compliance_total),
    'consented_contacts':compliance_total,'cost_per_consented_contact_twd_cents':nullable(compliance_total)})
compliance_optional('ComplianceSourceMetrics',('consented_contacts','cost_per_consented_contact_twd_cents'))
compliance_period = nullable(enum('undeclared','not_started','in_period','expired'))
add('ComplianceMaterialSummary',{'id':U,'title':compliance_text(160),'latest_revision':POS,'effective_revision':nullable(POS),'state':compliance_version_state,'approval_period':compliance_period})
compliance_optional('ComplianceMaterialSummary',('approval_period',))
add('ComplianceClaimGap',{'claim_index':{'type':'integer','minimum':0,'maximum':19},'code':enum('source_missing','performance_basis_changed')})
add('ComplianceMaterialQueue',{'items':arr(ref('ComplianceMaterialSummary'),0,200),'next_cursor':nullable(string(maxlen=1024))})
resource('ComplianceMaterial',{'created_by':U,'versions':compliance_history('ComplianceMaterialVersion'),'effective_revision':nullable(POS),
    'uses':compliance_history('ComplianceMaterialUse'),'metrics_by_source':compliance_history('ComplianceSourceMetrics'),
    'approval_period':compliance_period,'claim_gaps':arr(ref('ComplianceClaimGap'),0,20)})
compliance_optional('ComplianceMaterial',('approval_period','claim_gaps'))
usage_target = {'case_id':U,'target_id':U}
add('ComplianceUsageTakedownTarget',usage_target)
add('ComplianceUsageTakedownRequest',{**usage_target,'reason':compliance_text(2000)})
add('ComplianceUsageTakedownVerification',{**usage_target,'stopped_at':T,'reason':compliance_text(2000),'evidence_asset_id':U})
add('ComplianceUsageEscalation',{'case_id':U,'reason':compliance_text(2000)})
add('ComplianceUsageFilingRequest',{'subject_id':U,**S['ComplianceFilingRuling']['properties'],'receipt_asset_id':nullable(U)})
add('ComplianceUsageCheckRequest',{'use_id':U})
add('ComplianceUsageConfirmationRequest',{'use_id':U,'reason':compliance_text(2000),'evidence_asset_id':U})
add('ComplianceUsageClosure',{'case_id':U,'reason':compliance_text(2000),'evidence_asset_id':U})
compliance_difference = enum('content','purpose','audience','channel','period','approval_withdrawn')
compliance_content_status = enum('matched','deviated','content_unverified')
add('ComplianceUsageObservation',{'channel':compliance_text(160),'placement_ref':compliance_text(160),'audience':compliance_text(160),
    'purpose':compliance_text(160),'content':{'type':'string','minLength':1},'content_sha256':SHA,'observed_at':T,'differences':arr(compliance_difference,0,6)})
add('ComplianceUsageMatch',{'use_id':U,'readback_reference':compliance_text(500),'observations':compliance_history('ComplianceUsageObservation')})
add('ComplianceUsageFilingEntry',{'subject_id':U,**S['ComplianceFilingRuling']['properties'],'receipt':nullable(ref('ComplianceEvidence')),'actor_id':U,'at':T})
add('ComplianceUsageFiling',{'status':enum('undetermined','not_required','receipt_missing','filed'),'history':compliance_history('ComplianceUsageFilingEntry')})
add('ComplianceUsageCheck',{'use_id':U,'status':compliance_content_status,'readback_reference':nullable(compliance_text(500)),'actor_id':U,'at':T})
add('ComplianceUsageConfirmation',{'use_id':U,'actor_id':U,'at':T,'reason':compliance_text(2000),'evidence':ref('ComplianceEvidence')})
add('ComplianceReviewedUse',{**S['ComplianceMaterialUse']['properties'],'deviation_id':nullable(U),'content_status':compliance_content_status,
    'match':nullable(ref('ComplianceUsageMatch')),'filing':ref('ComplianceUsageFiling'),'checks':compliance_history('ComplianceUsageCheck'),
    'confirmation':nullable(ref('ComplianceUsageConfirmation')),
    'expense':obj({'voucher_id':U,'allocation_version':{'type':'integer','minimum':1,'maximum':9007199254740991},
                   'amount_twd_cents':{'type':'integer','minimum':0,'maximum':9007199254740991}})})
compliance_optional('ComplianceReviewedUse',('activity','consent_evidence','expense'))
add('ComplianceTakedownLookup',{'at':T,'actor_id':U,'outcome':enum('stopped','unknown'),'reference':nullable(compliance_text(500))})
add('ComplianceTakedownReceipt',{'reference':compliance_text(500),'stopped_at':T,'executed_by':nullable(U),'confirmed_at':T,
    'verified_by':U,'reason':compliance_text(2000),'evidence':ref('ComplianceEvidence')},['reference','stopped_at','executed_by','confirmed_at'],
    'verified_by、reason 與 evidence 只在人工核驗時出現。')
add('ComplianceTakedown',{'request_id':U,'requested_by':U,'requested_at':T,'reason':compliance_text(2000),
    'lookups':compliance_history('ComplianceTakedownLookup'),'receipt':nullable(ref('ComplianceTakedownReceipt'))})
compliance_target_uses = {'use_ids':arr(U,1,10000),'revisions':arr(POS,1,10000)}
add('ComplianceUsageTarget',{'id':U,'channel':compliance_text(160),'placement_ref':compliance_text(160),'differences':arr(compliance_difference,1,6),
    'last_observed_at':T,'takedown':nullable(ref('ComplianceTakedown')),'status':enum('pending','stopped','unknown'),**compliance_target_uses})
compliance_optional('ComplianceUsageTarget',compliance_target_uses)
add('ComplianceUsageApproval',{**material_target,'purpose':compliance_purpose,'audience':compliance_audience,'channel':compliance_channel,
    'effective_at':T,'valid_from':T,'valid_until':T,'content_sha256':SHA,'decision':ref('ComplianceDecisionEvidence')})
compliance_optional('ComplianceUsageApproval',('valid_from','valid_until'))
add('ComplianceUsageCaseEscalation',{'id':U,'actor_id':U,'at':T,'reason':compliance_text(2000),'incident_ref':nullable(U)},
    d='已交 UC-21 的轉出紀錄。incident_ref 由 UC-21 接手後提供，未提供時不得視為已受理。')
add('ComplianceUsageCaseClosure',{'actor_id':U,'at':T,'reason':compliance_text(2000),'evidence':ref('ComplianceEvidence')})
add('ComplianceTakedownSummary',{status:arr(U,0,10000) for status in ('pending','stopped','unknown')})
add('ComplianceUsageCase',{'id':U,'kind':enum('deviation','withdrawal'),'state':enum('open','closed'),'opened_at':T,
    'use':nullable(ref('ComplianceMaterialUse')),'withdrawal':nullable(ref('ComplianceDecisionEvidence')),'approval':ref('ComplianceUsageApproval'),
    'readback_reference':nullable(compliance_text(500)),'observations':compliance_history('ComplianceUsageObservation'),
    'targets':compliance_history('ComplianceUsageTarget'),'takedown_summary':ref('ComplianceTakedownSummary'),'filing':ref('ComplianceUsageFiling'),
    'escalation':nullable(ref('ComplianceUsageCaseEscalation')),'closure':nullable(ref('ComplianceUsageCaseClosure'))})
add('ComplianceUsageAction',{'action':compliance_text(100),'subject_id':U,'target_id':nullable(U)})
add('ComplianceUsagePolicyStatus',{name:enum('TBD') for name in ('filing_type','retention_period','validity_period')},
    d='公司尚未核定的規則。查詢只如實標示 TBD，不據以放行或清除。')
add('ComplianceUsageReview',{'material_id':U,'version':POS,'new_use_blocked':B,'uses':compliance_history('ComplianceReviewedUse'),
    'deviations':compliance_history('ComplianceUsageCase'),'policy_status':ref('ComplianceUsagePolicyStatus'),
    'matched_metrics_by_source':compliance_history('ComplianceSourceMetrics'),'allowed_actions':compliance_history('ComplianceUsageAction')})

policy_target = {'service_scope':compliance_service,'document':compliance_document}
policy_change = {**policy_target,'change_summary':compliance_text(2000),'applicability':compliance_text(2000),
    'system_impact':compliance_text(2000),'filing_note':compliance_text(1000)}
add('ComplianceChangeSource',{'type':enum('regulation','product_decision','control_gap'),'ref':compliance_text(160)})
add('ComplianceImpact',{'area':enum('policy','contract','disclosure','permission','rule','training'),'affected':B,
    'reference':compliance_text(200),'detail':compliance_text(1000)})
add('ComplianceTransition',{'existing_contracts':compliance_text(1000),'in_flight_cases':compliance_text(1000)})
policy_assessment = {'change_source':ref('ComplianceChangeSource'),'applies':B,'impacts':arr(ref('ComplianceImpact'),1,6),
    'transition':ref('ComplianceTransition'),'effective_from':T}
add('CompliancePolicyProposal',{**policy_change,'document_asset_id':U,'training_asset_id':nullable(U),'filing_receipt_asset_id':nullable(U),**policy_assessment})
compliance_optional('CompliancePolicyProposal',policy_assessment)
add('CompliancePolicySupplement',{**policy_target,**material_target,'training_asset_id':nullable(U),'filing_receipt_asset_id':nullable(U),'note':compliance_text(1000)})
add('CompliancePolicyActivation',{**policy_target,**material_target,'reason':compliance_text(2000),'evidence_asset_id':U})
add('CompliancePolicySupplementEntry',{'training_evidence':nullable(ref('ComplianceEvidence')),'filing_receipt':nullable(ref('ComplianceEvidence')),
    'note':compliance_text(1000),'actor_id':U,'at':T})
add('CompliancePolicyActivationEntry',{'actor_id':U,'at':T,'reason':compliance_text(2000),'evidence':ref('ComplianceEvidence')})
policy_progress = {'supplements':compliance_history('CompliancePolicySupplementEntry'),'activation':ref('CompliancePolicyActivationEntry')}
add('CompliancePolicyDecision',{**policy_target,**material_target,'decision':enum('approve','return'),'reason':compliance_text(2000),'evidence_asset_id':U})
add('CompliancePolicyVersion',{**policy_change,**material_target,'state':enum('submitted','returned','pending_effective','not_applicable','approved','superseded'),
    'created_by':U,'created_at':T,'effective_at':nullable(T),'document_evidence':ref('ComplianceEvidence'),'training_evidence':nullable(ref('ComplianceEvidence')),
    'filing_receipt':nullable(ref('ComplianceEvidence')),'decision':nullable(ref('ComplianceDecisionEvidence')),**policy_assessment,**policy_progress})
compliance_optional('CompliancePolicyVersion',{**policy_assessment,**policy_progress})
add('CompliancePolicyLine',{**policy_target,'baseline_source':compliance_text(200),'gap':compliance_text(500),'responsible_role':compliance_text(100),
    'company_status':enum('TBD'),'versions':compliance_history('CompliancePolicyVersion')})
add('ComplianceServiceGate',{'service_scope':compliance_service,'company_status':enum('TBD','approved'),
    'customer_display_allowed':B,'service_activation_allowed':B})
S['ComplianceServiceGate']['allOf'] = [{
    'if': {'properties': {'company_status': {'const':'TBD'}}},
    'then': {'properties': {'customer_display_allowed':{'const':False},'service_activation_allowed':{'const':False}}},
}]
add('CompanyCapabilityEvidence',{'service_scope':compliance_service,'allowed':B,
    'approval_id':nullable(U),'evidence_sha256':nullable(SHA)})
S['GateSnapshot']['properties']['company_capability'] = ref('CompanyCapabilityEvidence')
add('ComplianceServiceGates',{'items':arr(ref('ComplianceServiceGate'),2,2)})
add('CompliancePolicyOpenItem',{**policy_target,'revision':POS,'responsible_role':compliance_text(100),
    'code':enum('change_source','transition','training_evidence','filing_receipt','effective_from',*('impact:'+area for area in S['ComplianceImpact']['properties']['area']['enum']))})
add('CompliancePolicyBoard',{'version':POS,'lines':compliance_history('CompliancePolicyLine'),
    'service_gates':ref('ComplianceServiceGates'),'allowed_actions':arr(string(maxlen=100),0,4),
    'owned_documents':arr(compliance_document,0,4),'open_items':compliance_history('CompliancePolicyOpenItem')})
compliance_optional('CompliancePolicyBoard',('owned_documents','open_items'))
# All named list responses use stable cursor pagination.
for row in OPS:
 if row['response'].endswith('Page') and row['response'] not in S:
  page(row['response'], 'MemberFeedItem' if row['response']=='MemberFeedPage' else row['response'][:-4])
# Closed envelope for RFC9457-style domain problems.
add('Problem',{'type':{'type':'string','format':'uri'},'title':string(maxlen=200),'status':{'type':'integer','minimum':400,'maximum':599},'detail':string(maxlen=2000),'instance':string(maxlen=500),'code':string(maxlen=100),'correlation_id':U,'retryable':B,'field_errors':arr(ref('FieldError'),0,100),'current_version':nullable(POS)},['type','title','status','code','correlation_id','retryable'])
add('FieldError',{'field':string(maxlen=200),'code':string(maxlen=100),'message':string(maxlen=300)})
# UX4-OPS cross-domain operations view, catalogued under M14 controls.
RECOVERY_KIND = enum('signature','delivery','refund','payment','publication','legendflow_sync')
RECOVERY_STATE = enum('waiting','unknown','failed','succeeded','closed')
RECOVERY_ACTION = enum('query_original','handoff')
RECOVERY_STEP = enum('query_original','handoff','propose_plan','approve_plan','close')
RECOVERY_PLAN = enum('attach_receipt','replay_event','repair_data','manual_resolution')
RECOVERY_ROOT_CAUSE = enum('provider_timeout','callback_lost','data_mismatch','operator_error','undetermined')
RECOVERY_FOLLOW_UP = enum('none','provider_improvement','control_fix','data_repair','investigation')
RECOVERY_REASON = enum('callback_evidence_required','provider_confirmation_required','domain_follow_up')
RECOVERY_ROLE = enum('analyst_signer','compliance_reviewer','delivery_operator','delivery_supervisor','finance_operator','finance_checker')
add('RecoveryReceipt',{'kind':enum('callback','attempt'),'ref':string(maxlen=160),'state':string(maxlen=80),'at':T})
add('RecoveryLookup',{'state':RECOVERY_STATE,'provider_ref':nullable(string(maxlen=160)),'unavailable':B,'at':T,'correlation_id':U})
add('RecoveryTimelineEntry',{'id':U,'action':RECOVERY_STEP,'actor_id':U,'actor_role':RECOVERY_ROLE,
    'assigned_role':nullable(RECOVERY_ROLE),'reason':nullable(RECOVERY_REASON),'at':T,'correlation_id':U,'observation':nullable(RECOVERY_STATE),
    'plan':RECOVERY_PLAN,'root_cause':RECOVERY_ROOT_CAUSE,'follow_up':RECOVERY_FOLLOW_UP},
    ['id','action','actor_id','actor_role','assigned_role','reason','at','correlation_id','observation'])
add('RecoveryPlan',{'plan':RECOVERY_PLAN,'proposed_by':U,'proposed_role':RECOVERY_ROLE,'proposed_at':T,'evidence':nullable(ref('RecoveryLookup')),
    'approval':nullable(obj({'actor_id':U,'actor_role':RECOVERY_ROLE,'at':T})),'current':B})
add('RecoveryClosure',{'root_cause':RECOVERY_ROOT_CAUSE,'follow_up':RECOVERY_FOLLOW_UP,'actor_id':U,'actor_role':RECOVERY_ROLE,'at':T,
    'effects':{'type':'integer','minimum':0},'domain_state':string(maxlen=80),'current':B})
add('RecoveryResolution',{'plans':arr(RECOVERY_PLAN,0,4),'plan':nullable(ref('RecoveryPlan')),'closure':nullable(ref('RecoveryClosure')),
    'allowed_actions':arr(enum('propose_plan','approve_plan','close'),0,3)})
RECOVERY_SUMMARY = {'id':U,'kind':RECOVERY_KIND,'related_id':U,'state':RECOVERY_STATE,
    'domain_state':string(maxlen=80),'version':POS,'provider':nullable(string(maxlen=160)),
    'provider_ref':nullable(string(maxlen=160)),'lookup_key_sha256':nullable(SHA),'correlation_id':nullable(U),
    'started_at':T,'wait_seconds':{'type':'integer','minimum':0},'last_receipt':nullable(ref('RecoveryReceipt')),
    'last_lookup':nullable(ref('RecoveryLookup')),'responsible_role':nullable(RECOVERY_ROLE),'allowed_actions':arr(RECOVERY_ACTION,0,2),
    'resolution':ref('RecoveryResolution')}
RECOVERY_REQUIRED = [name for name in RECOVERY_SUMMARY if name != 'resolution']  # Present once the original has been investigated.
add('RecoverySummary',RECOVERY_SUMMARY,RECOVERY_REQUIRED)
add('RecoveryCase',{**RECOVERY_SUMMARY,'timeline':{'type':'array','items':ref('RecoveryTimelineEntry')}},[*RECOVERY_REQUIRED,'timeline'])
add('RecoveryInboxPage',{'items':arr(ref('RecoverySummary'),0,200),'next_after':nullable(string(maxlen=70)),
    'counts':obj({state:{'type':'integer','minimum':0} for state in ('waiting','unknown','failed','succeeded','closed')})})
add('RecoveryAction',{'action':RECOVERY_STEP,'reason':nullable(RECOVERY_REASON),'plan':nullable(RECOVERY_PLAN),
    'root_cause':nullable(RECOVERY_ROOT_CAUSE),'follow_up':nullable(RECOVERY_FOLLOW_UP)},['action'])
RECOVERY_READ_ROLES = 'analyst_signer,analyst_reviewer,compliance_reviewer,delivery_operator,delivery_supervisor,finance_operator,finance_checker'
RECOVERY_WRITE_ROLES = 'analyst_signer,compliance_reviewer,delivery_operator,delivery_supervisor,finance_operator,finance_checker'
RECOVERY_KIND_PARAM = {'name':'kind','in':'query','required':True,'schema':RECOVERY_KIND}
op('M14','get','/operations/recovery','list_provider_recovery_cases',None,'RecoveryInboxPage','分域查詢原簽章、投遞、付款及退款的外部狀態',
    RECOVERY_READ_ROLES,etag=False,skip_auto_page=True,extra_params=[
        {**RECOVERY_KIND_PARAM,'required':False},{'name':'state','in':'query','schema':RECOVERY_STATE},
        {'name':'q','in':'query','schema':string(maxlen=160)},{'name':'after','in':'query','schema':string(maxlen=70)},
        {'$ref':'#/components/parameters/Limit'},
    ],description='依原業務角色與租戶讀取已送出的原物件；各域權限互不傳遞。')
op('M14','get','/operations/recovery/{original_id}','get_provider_recovery_case',None,'RecoveryCase','查詢原業務狀態、回執及異常處理紀錄',
    RECOVERY_READ_ROLES,extra_params=[RECOVERY_KIND_PARAM],description='只回傳原物件與最小必要證據，無連線憑證、目的地或原始 payload。')
op('M14','post','/operations/recovery/{original_id}/actions','act_on_provider_recovery_case','RecoveryAction','RecoveryCase',
    '查詢原筆 provider 結果、交接、提出或核定恢復方案及結案',RECOVERY_WRITE_ROLES,cas=True,extra_params=[RECOVERY_KIND_PARAM],
    description='只以已保存的原物件與 provider 識別查原結果，或記錄業務角色交接。簽章及退款正式結果依原業務驗證回呼。方案核定與結案須由另一人執行，且不代為執行原業務。')
# UC-21-D/E/F/G governance. Roles are the synthetic duties; the rights matrix is still pending approval.
GOV_VERSION = {'type':'integer','minimum':0}
GOV_CASE_MATCH = {'name':'If-Match','in':'header','required':True,'schema':{'type':'string','pattern':'^"(0|[1-9][0-9]{0,17})"$'},
    'description':'強 ETag。"0" 表示來源已知但尚無命令的案件。不足回428，過時回412。'}
GOV_CODES = arr(string(maxlen=160),0,200)
def gov_ops(noun,base,param,summary_schema,view_schema,action_schema,receipt_schema,roles,read_roles,label,note):
 op('M14','get',base,f'list_{noun}s',None,summary_schema,f'列出可查的{label}',read_roles,etag=False,skip_auto_page=True,
    description='逐案檢查現行職權。unreadable 是目前無法讀取的案件數，不可視為沒有案件。')
 op('M14','get',f'{base}/{{{param}}}',f'get_{noun}',None,view_schema,f'查詢單一{label}現況與可用操作',read_roles,description='唯讀。不查外部供應商、不寫入。ETag 可為 "0"。')
 op('M14','post',f'{base}/{{{param}}}/actions',f'act_on_{noun}',action_schema,receipt_schema,f'對{label}記錄一項受控操作',roles,
    extra_params=[GOV_CASE_MATCH],description=note)
INCIDENT_AXES = {'version':GOV_VERSION,'impact':enum('unknown','known'),'contained':B,'containment':enum('none','current','earlier_scope'),
    'preserved':B,'approval':enum('pending','stale','approved'),'deadline':enum('pending_approval','specified','not_required'),
    'repair':enum('unverified','passed','failed'),'notification':enum('pending_approval','not_required','unknown','pending','sent','failed','returned','delivered','partial'),
    'complete':B}
INCIDENT_ORIGIN = enum('monitor','staff','vendor')
INCIDENT_COMMAND = enum('assess','contain','preserve','approve','verify','lookup')
INCIDENT_VIEW = {**INCIDENT_AXES,'allowed_actions':arr(enum(*INCIDENT_COMMAND['enum'],'investigation','notice'),0,8)}
add('SecurityIncident',INCIDENT_VIEW)
add('SecurityIncidentRow',{'incident_id':U,'origin':INCIDENT_ORIGIN,'severity':string(maxlen=80),'detected_at':T,**INCIDENT_VIEW})
add('SecurityIncidentInbox',{'items':arr(ref('SecurityIncidentRow'),0,1000),'unreadable':GOV_VERSION})
add('SecurityIncidentNotice',{'operation_id':U,'audience_id':U,'content_sha256':SHA,'due_at':nullable(T)})
add('SecurityIncidentMaterial',{'tenant_id':U,'incident_id':U,'revision':POS,'origin':INCIDENT_ORIGIN,'detected_at':T,'owner_id':U,
    'severity':string(maxlen=80),'investigation_id':U,'systems':GOV_CODES,'data_classes':GOV_CODES,'groups':GOV_CODES,
    'unresolved':arr(enum('systems','data_classes','groups'),0,3),'policy_version':nullable(string(maxlen=80)),'repair_sha256':nullable(SHA),
    'notices':nullable(arr(ref('SecurityIncidentNotice'),0,200)),'synthetic':B})
add('SecurityIncidentStep',{'action':INCIDENT_COMMAND,'actor_id':U,'at':T,'correlation_id':U,'version':POS,'evidence_id':U,
    'outcome':string(maxlen=40),'observed_at':T,'operation_id':U},['action','actor_id','at','correlation_id','version'])
add('SecurityIncidentRevision',{'material':ref('SecurityIncidentMaterial'),'digest':SHA,'maker':U,'history':arr(ref('SecurityIncidentStep'),0,10000)})
add('SecurityIncidentInvestigation',{**INCIDENT_AXES,'material':ref('SecurityIncidentMaterial'),'digest':SHA,
    'revisions':arr(ref('SecurityIncidentRevision'),0,10000)})
add('SecurityIncidentApprovedNotice',{'content_sha256':SHA})
add('SecurityIncidentAction',{'action':INCIDENT_COMMAND,'digest':SHA,'operation_id':U},['action'])
add('SecurityIncidentReceipt',{'incident_id':U,'version':POS,'action':INCIDENT_COMMAND})
gov_ops('security_incident','/operations/security-incidents','incident_id','SecurityIncidentInbox','SecurityIncident','SecurityIncidentAction','SecurityIncidentReceipt',
    'platform_admin,compliance_reviewer,compliance_supervisor','platform_admin,compliance_reviewer,compliance_supervisor','資安事件',
    '只記錄伺服器查驗過的評估、圍堵、保全、核定、修復驗證與原通知回執。assess、approve 需 digest，lookup 需 operation_id。圍堵者不得驗證修復。')
op('M14','get','/operations/security-incidents/{incident_id}/investigation','get_security_incident_investigation',None,'SecurityIncidentInvestigation',
    '查閱受限的資安調查歷程','platform_admin,compliance_reviewer,compliance_supervisor',description='限調查用途，另行授權。不得轉入客服或對客通知。')
op('M14','get','/operations/security-incidents/{incident_id}/notices/{operation_id}','get_security_incident_approved_notice',None,
    'SecurityIncidentApprovedNotice','查詢核定通知的內容摘要','compliance_supervisor,service_supervisor',etag=False,description='只回傳核定內容的雜湊，不含對象或調查內容。')
PRIVACY_KIND = enum('access','correct','stop_use','delete')
PRIVACY_STATUS = enum('needs_supplement','ready','review','approved','processing','reply_ready','reply_pending','returned','responded')
PRIVACY_COMMAND = enum('receive','refresh','assess','approve','process','reply','lookup')
PRIVACY_MISSING = arr(enum('identity','scope','secure_channel'),0,3)
PRIVACY_CATEGORY = enum('contact','profile','consent','contract','advice','financial','restricted')
PRIVACY_DECISION = enum('retain','prepare_access','append_version','stop_use','deletion_preview')
PRIVACY_REASON = enum('limited','preservation_required','schedule_pending','permitted')
add('GovernanceTarget',{'revision':POS,'digest':SHA})
add('PrivacyRequestRow',{'request_id':U,'kind':PRIVACY_KIND,'origin':enum('legendflow','service_case'),'received_at':T,'version':GOV_VERSION,
    'status':enum('new',*PRIVACY_STATUS['enum']),'missing':PRIVACY_MISSING,'allowed_actions':arr(PRIVACY_COMMAND,0,7)})
add('PrivacyRequestInbox',{'items':arr(ref('PrivacyRequestRow'),0,1000),'unreadable':GOV_VERSION})
add('PrivacyDecision',{'category':PRIVACY_CATEGORY,'purpose':enum('service','marketing','evidence'),'action':PRIVACY_DECISION,'reason':PRIVACY_REASON,
    'retention':enum('clear','retain','hold'),'basis_id':U,'version_id':U,'copy_ids':arr(U,0,1000)})
add('PrivacyObservation',{'checked_at':T,'observed_at':T,'evidence_id':nullable(U),'new_version_id':U,
    'status':enum('unknown','pending','confirmed','failed','sent','delivered','returned')},['checked_at','status'])
add('PrivacyOperation',{'operation_id':U,'target':ref('GovernanceTarget'),
    'kind':enum('prepare_access','append_version','stop_use','deletion_preview','reassess_services','check_copy','secure_reply'),
    'status':enum('unknown','pending','confirmed','failed','sent','delivered','returned'),'category':nullable(PRIVACY_CATEGORY),
    'version_id':nullable(U),'copy_id':nullable(U),'observations':arr(ref('PrivacyObservation'),0,10000)})
add('PrivacyRequest',{'request_id':U,'version':POS,'status':PRIVACY_STATUS,'missing':PRIVACY_MISSING,'received_at':T,'kind':PRIVACY_KIND,
    'target':nullable(ref('GovernanceTarget')),'allowed_actions':arr(PRIVACY_COMMAND,0,7),
    'evidence':nullable(obj({'identity_evidence':U,'scope_evidence':U,'channel_id':U,'reply_sha256':SHA,'correction_sha256':nullable(SHA)})),
    'approval':nullable(obj({'revision':POS,'digest':SHA,'actor_id':U,'at':T})),
    'decisions':arr(ref('PrivacyDecision'),0,7),'operations':arr(ref('PrivacyOperation'),0,10000)})
add('PrivacyRequestCase',{'status':PRIVACY_STATUS,'received_at':T,'missing':PRIVACY_MISSING,
    'customer_result':nullable(obj({'outcome':enum('processed','limited'),
        'items':arr(obj({'category':PRIVACY_CATEGORY,'action':PRIVACY_DECISION,'reason':PRIVACY_REASON}),0,7)}))})
add('PrivacyRequestAction',{'action':PRIVACY_COMMAND,'revision':POS,'digest':SHA,'operation_id':U},['action'])
add('PrivacyRequestReceipt',{'request_id':U,'version':POS,'action':PRIVACY_COMMAND,'status':PRIVACY_STATUS})
gov_ops('privacy_request','/operations/privacy-requests','request_id','PrivacyRequestInbox','PrivacyRequest','PrivacyRequestAction','PrivacyRequestReceipt',
    'cms_operator,compliance_reviewer,compliance_supervisor','cms_operator,compliance_reviewer,compliance_supervisor','個資權利請求',
    '受理、評估、異人核決、處置與安全回覆。approve 需 revision、digest，lookup 需 operation_id。刪除只做試算，保存政策核定前不銷毀。')
op('M14','get','/operations/privacy-requests/{request_id}/case','get_privacy_request_case_view',None,'PrivacyRequestCase',
    '客服查閱可對客說明的處理結果與待補項目','service_agent,service_supervisor',etag=False,description='只含代碼，不含證據、保全原因或受限類別。')
VENDOR_STATUS = enum('pending','review','approved','exiting','exited')
VENDOR_VIEW_STATUS = enum('new',*VENDOR_STATUS['enum'],'review_required')
VENDOR_COMMAND = enum('submit','approve','begin_exit','check_exit','escalate')
VENDOR_CONTROLS = ('responsibility','service_level','data_use','exit','incident')
VENDOR_MISSING = arr(enum(*VENDOR_CONTROLS),0,5)
add('VendorEngagementScope',{'tenant_id':U,'engagement_id':U,'vendor_id':U,'service_id':U,'version':POS,'contract_version_id':U,'purpose':string(maxlen=500),
    'data_classes':GOV_CODES,'access_scope':GOV_CODES,'cost':string(maxlen=40),'currency':{'type':'string','pattern':'^[A-Z]{3}$'},'synthetic':B,'valid_until':nullable(T)})
add('VendorAssessment',{'assessment_id':U,'assessor_id':U,**{name:nullable(B) for name in VENDOR_CONTROLS}})
add('VendorApproval',{'revision':POS,'digest':SHA,'actor_id':U,'at':T})
add('VendorProposal',{'target':ref('GovernanceTarget'),'scope_version':POS,'contract_version_id':U,'assessment':nullable(ref('VendorAssessment')),
    'missing':VENDOR_MISSING,'approval':nullable(ref('VendorApproval'))})
add('VendorObservation',{'checked_at':T,'observed_at':T,'evidence_id':nullable(U),
    'outcome':enum('unknown','pending','failed','payment_stopped','returned','deleted','revoked')},['checked_at','outcome'])
add('VendorObligation',{'revision':POS,'digest':SHA,'kind':enum('data','access'),'item':string(maxlen=160),'operation_id':U,'evidence_id':nullable(U),
    'observations':arr(ref('VendorObservation'),0,10000)})
add('VendorEngagement',{'version':GOV_VERSION,'status':VENDOR_VIEW_STATUS,'allowed_actions':arr(VENDOR_COMMAND,0,5),'scope':ref('VendorEngagementScope'),
    'scope_digest':SHA,'target':nullable(ref('GovernanceTarget')),'assessment':nullable(ref('VendorAssessment')),'missing':VENDOR_MISSING,
    'obligations':arr(ref('VendorObligation'),0,10000),'remaining':arr(ref('VendorObligation'),0,10000),'expired':B,
    'escalation':nullable(obj({'incident_id':U,'actor_id':U,'at':T,'operation_ids':arr(U,1,10000)})),'proposals':arr(ref('VendorProposal'),0,10000)})
add('VendorEngagementRow',{'engagement_id':U,'vendor_id':U,'service_id':U,'purpose':string(maxlen=500),'valid_until':nullable(T),
    'version':GOV_VERSION,'status':VENDOR_VIEW_STATUS,'expired':B,'allowed_actions':arr(VENDOR_COMMAND,0,5),'remaining':GOV_VERSION})
add('VendorEngagementInbox',{'items':arr(ref('VendorEngagementRow'),0,1000),'unreadable':GOV_VERSION})
add('VendorEngagementAction',{'action':VENDOR_COMMAND,'scope_digest':SHA,'revision':POS,'digest':SHA},['action'])
add('VendorEngagementReceipt',{'engagement_id':U,'version':POS,'action':VENDOR_COMMAND,'status':VENDOR_STATUS})
add('VendorEligibility',{'eligible':B})
VENDOR_READ = 'contract_operator,contract_supervisor,compliance_reviewer,compliance_supervisor'
gov_ops('vendor_engagement','/operations/vendor-engagements','engagement_id','VendorEngagementInbox','VendorEngagement','VendorEngagementAction','VendorEngagementReceipt',
    'contract_operator,contract_supervisor',VENDOR_READ,'供應商服務案',
    '送審、異人核定、退出查證與轉資安事件。submit 需 scope_digest，approve 需 revision、digest。同一供應商服務已有未退出案件時回409。不開通帳號、不付款。')
op('M14','get','/operations/vendor-engagements/{engagement_id}/eligible','get_vendor_eligibility',None,'VendorEligibility','查核本版當下是否可取用資料',
    'contract_operator,contract_supervisor',etag=False,extra_params=[{'name':'revision','in':'query','required':True,'schema':POS},
    {'name':'digest','in':'query','required':True,'schema':SHA}],description='只適用查詢當下的精確版本，不是可重用的許可。')
DRILL_STATUS = enum('review','returned','approved','verifying','failed','verified')
DRILL_COMMAND = enum('request','approve','return','run','verify')
DRILL_REASON = enum('scope_unclear','isolation_unconfirmed','point_unsuitable','plan_changed')
add('RecoveryPoint',{'point_id':U,'label':string(maxlen=160),'datasets':arr(string(maxlen=80),1,50),'batch_sha256':SHA,'taken_at':T})
add('RecoveryTargets',{'policy_version':string(maxlen=80),'recovery_time_seconds':POS,'recovery_point_seconds':POS})
add('DrillCheck',{'code':string(maxlen=80),'passed':B,'expected':string(maxlen=2000),'actual':string(maxlen=2000)})
add('DrillReport',{'started_at':T,'finished_at':T,'recovery_ms':GOV_VERSION,'loss_window_seconds':GOV_VERSION,'batch_sha256':SHA,
    'checks':arr(ref('DrillCheck'),1,200),'blocked_actions':GOV_VERSION,'external_effects':GOV_VERSION,'passed':B})
DRILL_TARGET_RESULT = enum('target_not_approved','not_measured','met','missed')
add('DrillAttempt',{'attempt':POS,'point':ref('RecoveryPoint'),'targets':nullable(ref('RecoveryTargets')),'digest':SHA,'requested_by':U,'requested_at':T,
    'returned':nullable(obj({'actor_id':U,'at':T,'reason':DRILL_REASON})),'approval':nullable(obj({'actor_id':U,'at':T})),'run_by':nullable(U),
    'report':nullable(ref('DrillReport')),'verification':nullable(obj({'actor_id':U,'at':T,'accepted':B,'target_result':DRILL_TARGET_RESULT})),
    'target_result':DRILL_TARGET_RESULT})
add('RecoveryDrill',{'drill_id':U,'version':POS,'status':DRILL_STATUS,'attempts':arr(ref('DrillAttempt'),1,1000),
    'plan_change':nullable(enum('point','targets')),'allowed_actions':arr(DRILL_COMMAND,0,5)})
add('RecoveryDrillBoard',{'items':arr(ref('RecoveryDrill'),0,1000),'points':arr(ref('RecoveryPoint'),0,1000),'targets':nullable(ref('RecoveryTargets')),
    'allowed_actions':arr(DRILL_COMMAND,0,1)})
add('RecoveryDrillAction',{'action':DRILL_COMMAND,'point_id':U,'attempt':POS,'digest':SHA,'reason':DRILL_REASON,'accepted':B},['action'])
add('RecoveryDrillReceipt',{'drill_id':U,'version':POS,'action':DRILL_COMMAND,'status':DRILL_STATUS})
gov_ops('recovery_drill','/operations/recovery-drills','drill_id','RecoveryDrillBoard','RecoveryDrill','RecoveryDrillAction','RecoveryDrillReceipt',
    'platform_admin,compliance_supervisor,finance_checker','platform_admin,compliance_supervisor,finance_checker,internal_auditor','隔離復原演練',
    '申請、異人核定、隔離還原與獨立驗證。request 需 point_id，approve 需 attempt、digest，return 另需 reason，verify 需 accepted。核定後批次或復原目標變更時不可執行，可在原案退回或重新送核。不對外送出、付款或通知。目標未核定時不標達標。')
# UX4-DECISION local Pantheon bridge, separate from existing candidate input.
DECISION_KIND = enum('model','member')
DECISION_STATE = enum('received','opened','needs_evidence','returned','handed_off','declined','source_expired','source_withdrawn')
DECISION_ACTIONS = ('take','request_evidence','return_to_source','reopen','retain_original','link_research','supplement','assign_research',
    'query_source','adopt_version','decline','set_deadline','classify_anomaly')
S['DecisionActionCode'] = enum(*DECISION_ACTIONS)
S['DecisionDirection'] = enum('entry','increase','decrease','exit','rebalance')
DECISION_ROLE = enum('pantheon_adapter','analyst','research_supervisor')
DECISION_CODE = {'type':'string','pattern':r'^[A-Za-z0-9._:-]{1,100}$'}
# Source notices are distinct from an inconclusive active-binding lookup.
DECISION_SOURCE_REASON = enum('DECISION_SOURCE_SCOPE','DECISION_MEMBER_BINDING_MISSING','DECISION_MEMBER_BINDING_MISMATCH',
    'DECISION_MEMBER_BINDING_INACTIVE','DECISION_MEMBER_BINDING_EXPIRED','DECISION_SOURCE_WITHDRAWN',
    'DECISION_SOURCE_EXPIRED','DECISION_SOURCE_QUERY_UNKNOWN','DECISION_SOURCE_RESPONSE_INVALID','DECISION_MEMBER_BINDING_CHANGED')
# A first receipt is also kept when its own content is refused. The last code covers absent required values only.
DECISION_QUARANTINE_REASON = enum(*DECISION_SOURCE_REASON['enum'],'DECISION_RATIONALE_REQUIRED','DECISION_EVIDENCE_INVALID',
    'DECISION_TIME_ORDER','DECISION_DIRECTION_MISMATCH','DECISION_HOLDINGS_INVALID','DECISION_SCHEMA_INVALID')
DECISION_CORRECTION_FIELD = enum('schema_version','portfolio','instrument','decision_type','rationale','data_at','decided_at',
    'executed_at','research_at','before','after','evidence')
add('DecisionPortfolioRef',{'kind':DECISION_KIND,'portfolio_ref':DECISION_CODE,'agent_ref':DECISION_CODE,
    'owner_ref':DECISION_CODE,'pool_ref':nullable(DECISION_CODE),'agent_ref_version':DECISION_CODE},
    ['kind','portfolio_ref','agent_ref','owner_ref','pool_ref'])
add('DecisionInstrument',{'market':DECISION_CODE,'instrument_code':DECISION_CODE})
add('DecisionHolding',{'instrument':ref('DecisionInstrument'),'weight_pct':DEC})
add('DecisionHoldingChange',{'instrument':ref('DecisionInstrument'),'before_pct':DEC,'after_pct':DEC,'delta_pct':DEC})
add('DecisionEvidenceRef',{'asset_id':U,'sha256':SHA})
add('DecisionEventInput',{'schema_version':enum('1.0'),'event_id':U,'event_version':POS,'payload_sha256':SHA,
    'portfolio':ref('DecisionPortfolioRef'),'instrument':ref('DecisionInstrument'),
    'decision_type':ref('DecisionDirection'),
    'rationale':{'type':'string','minLength':1,'maxLength':2000},'data_at':T,'decided_at':T,
    'executed_at':nullable(T),'research_at':nullable(T),'before':arr(ref('DecisionHolding'),0,200),
    'after':arr(ref('DecisionHolding'),0,200),'evidence':arr(ref('DecisionEvidenceRef'),1,30)},
    d='SHA-256 為去除 payload_sha256 後的 UTF-8 JSON 雜湊，鍵排序、無額外空白且保留 Unicode。')
add('DecisionIntakeReceipt',{'decision_case_id':U,'event_id':U,'payload_sha256':SHA,
    'status':enum('accepted','duplicate'),'received_at':T})
add('DecisionFormalResearch',{'report_id':U,'report_version_id':U,'publication_id':U,'title':string(maxlen=300),
    'version_number':POS,'report_content_sha256':SHA,'signed_at':T,'published_at':T,
    'support':ref('DecisionResearchSupport')},
    ['report_id','report_version_id','publication_id','title','version_number','report_content_sha256','signed_at','published_at'],
    d='support 為簽署證據所載的方向、假設、風險與適用時間；關聯時一併留存。舊關聯可能沒有此欄。')
add('DecisionResearchSupport',{'direction':enum('long','short'),'supported_decision_types':arr(ref('DecisionDirection'),1,5),
    'as_of':T,'valid_until':T,'assumptions':arr(obj({'id':string(maxlen=200),'statement':string(maxlen=2000),'valid_until':T}),1,100),
    'risks':arr(obj({'code':string(maxlen=200),'summary':string(maxlen=2000)}),1,100)})
add('DecisionConflict',{'payload_sha256':SHA,'event_version':POS,'received_at':T,'resolved_at':nullable(T),
    'resolution':nullable(enum('retained','adopted','declined')),
    'resolution_reason':nullable(string(maxlen=1000)),'resolved_by':nullable(U),
    'query_state':nullable(enum('not_found','confirmed','identity_mismatch','evidence_invalid','content_invalid','digest_mismatch')),
    'query_reason':nullable(DECISION_CODE),'authority_sha256':nullable(SHA),
    'changed_fields':nullable(arr(DECISION_CODE,0,20)),'conflicting_rationale':nullable(string(maxlen=2000)),
    'source_time':nullable(T),'queried_at':nullable(T)},
    d='逐筆保存權威摘要、來源時間、查詢結果與處置人。查詢未知時 query_state 為 null，query_reason 記錄阻擋原因。')
DECISION_ANOMALY_CLASS = enum('missing_field','time_reversed','entity_mismatch','content_conflict')
DECISION_ADDED_CLASS = enum('missing_field','time_reversed','entity_mismatch')
add('DecisionAnomaly',{'target_payload_sha256':nullable(SHA),'open':B,'system_classes':arr(DECISION_ANOMALY_CLASS,0,4),
    'added':arr(obj({'anomaly_class':DECISION_ADDED_CLASS,'reason':string(maxlen=1000),'recorded_by':U,'recorded_at':T}),0,3)},
    d='每個重送內容一筆；target_payload_sha256 為 null 是案件本身的來源異常。system_classes 由系統依收件內容與核驗結果產生，added 為承辦補充，不影響處置與原始內容。')
add('DecisionTimelineEntry',{'action':enum('receive','quarantine',*DECISION_ACTIONS),'actor_id':U,'actor_role':DECISION_ROLE,
    'next_role':nullable(DECISION_ROLE),'reason':nullable(string(maxlen=1000)),'recorded_at':T,'correlation_id':U})
add('DecisionInboxAction',{'action':ref('DecisionActionCode'),'reason':{'type':'string','minLength':1,'maxLength':1000},
    'report_version_id':U,'analyst_id':U,'target_payload_sha256':nullable(SHA),
    'items':arr(ref('DecisionEvidenceItemInput'),1,20),'due_at':T,'anomaly_class':DECISION_ADDED_CLASS},['action','reason'],
    d='target_payload_sha256 於 retain_original 或 adopt_version 指定要處置的衝突版本；僅一筆待處理衝突時可省略。'
      'items 與 due_at 供 request_evidence 列出缺項與要求回覆時間；due_at 於 set_deadline 為研究主管核定的處理期限。'
      'classify_anomaly 以 anomaly_class 補充分類，target_payload_sha256 指定重送內容，省略則為案件本身的來源異常；content_conflict 只由系統判定。')
DECISION_EVIDENCE_FIELD = enum('evidence','rationale','assumptions','risks','data_at','decided_at','executed_at','research_at',
    'before','after','portfolio')
add('DecisionEvidenceItemInput',{'field':DECISION_EVIDENCE_FIELD,'data_period':{'type':'string','minLength':1,'maxLength':80},
    'reference':{'type':'string','minLength':1,'maxLength':200},'note':{'type':'string','minLength':1,'maxLength':300}},['field'])
add('DecisionEvidenceRequest',{'items':arr(obj({'field':DECISION_EVIDENCE_FIELD,'data_period':nullable(string(maxlen=80)),
    'reference':nullable(string(maxlen=200)),'note':nullable(string(maxlen=300))}),0,20),'due_at':nullable(T),
    'reason':string(maxlen=1000),'requested_at':T,'requested_by':U,'resolved_at':nullable(T)},
    d='items 為空代表由舊用戶端送出，只有原因文字。')
add('DecisionDeadline',{'due_at':T,'approved_by':U,'approved_at':T,'reason':string(maxlen=1000)},
    d='研究主管逐案核定。公司時效規則仍待核定，系統不推算期限。')
S['DecisionNextStep'] = enum('take','select_research','await_source','query_source','resolve_conflict','assign_research',
    'continue_research','closed')
add('DecisionSupersededVersion',{'event':ref('DecisionEventInput'),'changes':arr(ref('DecisionHoldingChange'),1,400),
    'received_at':T,'replaced_at':T,'replaced_by':U,'reason':string(maxlen=1000),
    'linked_research':nullable(ref('DecisionFormalResearch'))},d='採用新版前的原始事件，內容與時點不變。')
add('DecisionCaseSummary',{'source_block':nullable(ref('DecisionSourceBlock')),'id':U,'event_id':U,'portfolio':ref('DecisionPortfolioRef'),
    'instrument':ref('DecisionInstrument'),'state':DECISION_STATE,'decided_at':T,'received_at':T,
    'review_case_id':nullable(U),'conflict_pending':B,'decision_type':ref('DecisionDirection'),
    'primary_change':ref('DecisionHoldingChange'),'linked_report_version_id':nullable(U),
    'event_version':POS,'data_at':T,'owner_actor_id':nullable(U),'assigned_analyst_id':nullable(U),'due_at':nullable(T),
    'next_step':ref('DecisionNextStep')})
add('DecisionMemberBinding',{'member_id':U,'customer_id':U,'approved_agent_ref':DECISION_CODE,'approved_agent_version':DECISION_CODE,
    'authorization_id':U,'authorization_version':POS,'profile_id':U,'profile_version':POS,'entitlement_id':U,'entitlement_version':POS})
add('DecisionSourceQuarantine',{'event_id':U,'payload_sha256':SHA,'reason_code':DECISION_QUARANTINE_REASON,
    'received_at':T,'resolved_at':nullable(T),'correlation_id':U,'source_time':nullable(T),
    'portfolio_kind':DECISION_KIND,'event_version':nullable(POS),'system_classes':arr(DECISION_ANOMALY_CLASS,0,4),
    'correction_fields':arr(DECISION_CORRECTION_FIELD,0,12)},
    d='建案前被拒的收件，每個內容摘要一筆。correction_fields 為來源須更正或補上的事件欄位，由來源身分或歸屬造成者為空。同一事件成功建案時全部解除，原因與收件時間保留。')
add('DecisionSourceBlock',{'reason_code':DECISION_SOURCE_REASON,'event_version':nullable(POS),
    'source_version':nullable(POS),'source_time':nullable(T),'blocked_at':T,'resolved_at':nullable(T)},
    d='既有案件在接案後才被來源權威判定過期或撤銷時的終態證據，獨立於新事件入件的 source_quarantine。')
add('DecisionInboxPage',{'items':arr(ref('DecisionCaseSummary'),0,200),'next_after_id':nullable(U),
    'source_quarantine':arr(ref('DecisionSourceQuarantine'),0,50),'counts':obj({state:{'type':'integer','minimum':0} for state in ('pending','needs_evidence','returned','quarantined')})})
resource('DecisionCase',{'state':DECISION_STATE,'event':ref('DecisionEventInput'),'received_at':T,
    'changes':arr(ref('DecisionHoldingChange'),1,400),'owner_actor_id':nullable(U),
    'candidate_id':nullable(U),'review_case_id':nullable(U),'linked_research':nullable(ref('DecisionFormalResearch')),
    'assigned_analyst_id':nullable(U),'eligible_analysts':arr(obj({'actor_id':U,'label':string(maxlen=100)}),0,50),
    'formal_research':arr(ref('DecisionFormalResearch'),0,50),'conflicts':{'type':'array','items':ref('DecisionConflict')},
    'member_binding':nullable(ref('DecisionMemberBinding')),'conflict_pending':B,'timeline':{'type':'array','items':ref('DecisionTimelineEntry')},
    'source_block':nullable(ref('DecisionSourceBlock')),'source_history':{'type':'array','items':ref('DecisionSourceBlock')},
    'next_step':nullable(ref('DecisionNextStep')),'deadline':nullable(ref('DecisionDeadline')),'event_received_at':T,
    'evidence_requests':{'type':'array','items':ref('DecisionEvidenceRequest')},
    'superseded_versions':{'type':'array','items':ref('DecisionSupersededVersion')},
    'anomalies':{'type':'array','items':ref('DecisionAnomaly')}})
S['DecisionCase']['properties']['allowed_actions'] = arr(ref('DecisionActionCode'),0,len(DECISION_ACTIONS))
add('DecisionSourceStatus',{'decision_case_id':U,'case_version':POS,'checked_at':T,
    'source':obj({'state':enum('current','expired','withdrawn','changed','unknown'),'reason_code':nullable(DECISION_SOURCE_REASON),
        'source_time':nullable(T),'source_version':nullable(POS)}),
    'evidence':arr(obj({'asset_id':U,'sha256':SHA,'state':enum('available','missing','unknown')}),0,30),
    'receipt_count':{'type':'integer','minimum':0},
    'receipts':arr(obj({'received_at':T,'payload_sha256':SHA,'kind':enum('original','duplicate','conflict')}),0,50),
    'impact':obj({'state':enum('none','affected','unknown'),'unsigned_reports':nullable({'type':'integer','minimum':0}),
        'signed_reports':nullable({'type':'integer','minimum':0}),
        'publications':{'type':'array','items':obj({'publication_id':U,'report_version_id':U,'state':string(maxlen=40),
            'recipient_count':{'type':'integer','minimum':0},'event_sha256':nullable(SHA),'published_at':nullable(T)})}}),
    'excluded_research':arr(obj({'report_id':U,'report_version_id':U,'title':string(maxlen=300),'version_number':POS,
        'reasons':arr(string(maxlen=200),1,10)}),0,50)},
    d='讀取當下的來源、附件、收件回執、已簽研究與交付影響，以及未列入候選的報告原因。讀取不寫入案件；查不到時標示 unknown。')

op('M05','post','/decision-events','ingest_decision_event','DecisionEventInput','DecisionIntakeReceipt','驗證並接收 Pantheon 模型或會員專屬決策','pantheon_adapter','integration',202,etag=False)
op('M05','get','/decision-cases','list_decision_cases',None,'DecisionInboxPage','查詢授權範圍內的決策事件','analyst,analyst_reviewer,research_supervisor',etag=False,skip_auto_page=True,extra_params=[
    {'in':'query','name':'q','schema':{'type':'string','maxLength':100}},
    {'in':'query','name':'portfolio_kind','schema':{'type':'string','enum':['model','member']}},
    {'in':'query','name':'review_case_id','schema':{'type':'string','format':'uuid'}},
    {'in':'query','name':'after_id','schema':{'type':'string','format':'uuid'}},
    {'$ref':'#/components/parameters/Limit'},
])
op('M05','get','/decision-cases/{decision_case_id}','get_decision_case',None,'DecisionCase','讀取決策、驗證證據、異常隔離與可引用正式研究','analyst,analyst_reviewer,research_supervisor')
op('M05','get','/decision-cases/{decision_case_id}/source-status','get_decision_source_status',None,'DecisionSourceStatus','查詢來源現況、附件可讀性、收件回執與已對客影響','analyst,analyst_reviewer,research_supervisor',etag=False)
op('M05','post','/decision-cases/{decision_case_id}/actions','act_on_decision_case','DecisionInboxAction','DecisionCase','接案、補件、退回或交接實際覆核案件','analyst,research_supervisor',cas=True)
# UX4-RESEARCH Frame 05, backed by the same M07 report and review aggregates.
RESEARCH_TYPES = enum('professional','compliance')
RESEARCH_DISPOSITIONS = enum('approve','request_evidence','return','reject')
RESEARCH_NONEMPTY = {'type':'string','minLength':1,'maxLength':200}
add('ResearchArtifact',{'id':U,'filename':string(maxlen=120),'sha256':SHA,'media_type':enum('text/plain','text/markdown','text/csv'),
    'size_bytes':{'type':'integer','minimum':0,'maximum':65536}})
add('ResearchDecisionOrigin',{'id':U,'event_id':U,'event_sha256':SHA,'portfolio_kind':enum('model','member'),
    'portfolio_ref':string(maxlen=100),'instrument':obj({'market':string(maxlen=100),'instrument_code':string(maxlen=100)}),
    'data_at':T,'decided_at':T,'decision_type':nullable(string(maxlen=40)),'rationale':nullable(string(maxlen=4000)),
    'conflict_pending':B,'linked_report_version_id':nullable(U)})
RESEARCH_TOPICS = arr(enum('figure','direction','source','risk','conclusion'),0,5)
add('ResearchDiffLine',{'before_line':nullable(POS),'after_line':nullable(POS),'before':nullable(string(maxlen=65536)),
    'after':nullable(string(maxlen=65536)),'changed_numbers':B,'classification':enum('text','table'),
    'part':enum('signal','report'),'topics':RESEARCH_TOPICS})
add('ResearchComparison',{'before_sha256':SHA,'after_sha256':SHA,'change_count':{'type':'integer','minimum':0},
    'truncated':B,'lines':arr(ref('ResearchDiffLine'),0,200)})
RESEARCH_HISTORY = {**S['ReviewDecision']['properties'], 'disposition':nullable(RESEARCH_DISPOSITIONS),
                    'note':nullable(string(maxlen=200))}
add('ResearchReviewHistory',RESEARCH_HISTORY)
add('ResearchWorkbenchVersion',{'id':U,'version':POS,'version_number':POS,'state':S['ReportVersion']['properties']['state'],
    'created_at':T,'author_id':U,'change_summary':nullable(string(maxlen=200)),
    'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'publication_scope_pending':B,
    'decision_scope':nullable(ref('DecisionSignatureScope')),'recommendation_version_ids':arr(U,1,50),
    'artifact':nullable(ref('ResearchArtifact')),'channel_texts':arr(ref('ChannelText'),1,8),
    'reviews':{'type':'array','items':ref('ResearchReviewHistory')},
    'adoption':obj({'risks':RESEARCH_NONEMPTY,'audience':RESEARCH_NONEMPTY,'confirmed_at':T,'digest':SHA})},
    ['id','version','version_number','state','created_at','author_id','change_summary','report_content_sha256','bundle_manifest_sha256',
     'publication_scope_pending','decision_scope','recommendation_version_ids','artifact','channel_texts','reviews'])
RESEARCH_SIDES = enum('analyst','professional','compliance')
RESEARCH_ISSUE_CATEGORY = enum('source','assumption','figure','risk','conclusion','other')
RESEARCH_ISSUE_OWNER = enum('analyst','research_ops')
add('ResearchIssue',{'id':U,'raised_as':RESEARCH_SIDES,'category':RESEARCH_ISSUE_CATEGORY,'description':RESEARCH_NONEMPTY,
    'responsible_role':RESEARCH_ISSUE_OWNER,'version_id':nullable(U),'version_number':nullable(POS),
    'state':enum('open','answered','resolved'),'rounds':arr(obj({'kind':enum('raised','answered','returned','resolved'),
        'text':RESEARCH_NONEMPTY,'version_number':nullable(POS),'actor_id':U,'at':T}),1,200)},
    d='退修問題與各回合。新版不會自動解除問題，須由原提出職務確認已解決。')
RESEARCH_SNAPSHOT = obj({'id':U,'sha256':SHA})
add('ResearchAdoptionSource',{'case_id':U,'case_version':POS,'assignee_id':U,'candidate_id':U,'candidate_version':POS,'event_id':U,
    'artifact':ref('ExternalRef'),'asset_id':U,'available_at':T,'created_at':T,'committed_at':nullable(T),'license':string(maxlen=160),
    'attachments':arr(obj({'id':U,'ref':ref('ExternalRef'),'version':POS,'preview':string(maxlen=65536)}),1,100),
    'snapshots':arr(RESEARCH_SNAPSHOT,2,2),'decision':nullable(ref('ResearchDecisionOrigin')),'source':ref('ExternalRef'),'digest':SHA})
add('ResearchDownloadItem',{'role':enum('internal_source','common_research','member_private'),'name':string(maxlen=200),
    'asset_id':nullable(U),'downloadable':B,'reason':nullable(string(maxlen=200))})
RESEARCH_CLOSURE = obj({'status':enum('not_adopted','source_ended'),'reason':nullable(string(maxlen=2000)),'actor_id':U,'effective_at':T,
    'stopped_version_ids':arr(U,0,200),'decision_case_id':nullable(U),'decision_state':nullable(enum('stopped','awaiting_supervisor'))})
RESEARCH_ACTIONS = enum('return_to_source','respond_issues','resolve_issues','confirm_takeover','continue_on_source','not_adopt','reassign')
RESEARCH_STAGE = enum('original_available','source_insufficient','review_required','scope_required','ready_to_confirm','ready_to_sign',
    'signature_pending','signed','source_changed','takeover_required','eligibility_blocked','closed')
add('ResearchWorkbench',{'review_case_id':U,'candidate_id':U,'assignee_id':nullable(U),'source_ref':ref('ExternalRef'),
    'source_artifact':nullable(ref('ResearchArtifact')),'decision':nullable(ref('ResearchDecisionOrigin')),
    'source_needs_attention':B,'report':nullable(obj({'id':U,'title':string(maxlen=200),'current_version_id':nullable(U)})),
    'versions':{'type':'array','items':ref('ResearchWorkbenchVersion')},'selected_version_id':nullable(U),
    'preview':nullable(string(maxlen=65536)),'comparison_base_asset_id':nullable(U),'comparison':nullable(ref('ResearchComparison')),
    'allowed_upload':B,'allowed_reviews':arr(RESEARCH_TYPES,0,2),'allowed_publication_scope':B,
    'stage':RESEARCH_STAGE,'case_version':POS,'allowed_actions':arr(RESEARCH_ACTIONS,0,7),'due_at':nullable(T),
    'open_issues':arr(ref('ResearchIssue'),0,200),'resolved_issues':arr(ref('ResearchIssue'),0,200),
    'download_scope':arr(ref('ResearchDownloadItem'),0,400),
    'privacy_check':nullable(obj({'kinds':arr(string(maxlen=80),1,40),'policy_version':string(maxlen=80),'policy_status':enum('pending_approval')})),
    'source_changes':nullable(obj({'kind':enum('candidate','decision'),'fields':arr(obj({'field':string(maxlen=40),
        'before':nullable(string(maxlen=4000)),'after':nullable(string(maxlen=4000))}),0,10),
        'comparison':nullable(ref('ResearchComparison')),'continue_case_id':nullable(U),'ready':B})),
    'continued_from':nullable(obj({'review_case_id':U,'candidate_id':U})),
    'takeover':obj({'required':B,'previous_author_id':nullable(U),'confirmed_at':nullable(T)}),
    'eligibility':obj({'checked':B,'own_denial':nullable(enum('RESEARCH_INSTRUMENT_CONFLICT','RESEARCH_DUTY_INACTIVE')),
        'assignee_state':enum('unassigned','blocked','clear'),'awaiting_qualified_analyst':B,
        'available_analysts':arr(obj({'actor_id':U,'label':string(maxlen=200)}),0,200)}),
    'review_requirement':nullable(obj({'types':arr(RESEARCH_TYPES,1,2),'missing':arr(RESEARCH_TYPES,0,2),
        'policy_version':string(maxlen=80),'policy_status':enum('pending_approval')})),
    'signing':nullable(obj({'report_version_id':U,'state':S['ReportVersion']['properties']['state'],'can_freeze':B,
        'blocker':nullable(obj({'code':string(maxlen=100),'detail':string(maxlen=500)}))})),
    'closure':nullable(RESEARCH_CLOSURE),'adoption':ref('ResearchAdoptionSource'),'adoption_blocker':string(maxlen=500)},
    ['review_case_id','candidate_id','assignee_id','source_ref','source_artifact','decision','source_needs_attention','report','versions',
     'selected_version_id','preview','comparison_base_asset_id','comparison','allowed_upload','allowed_reviews','allowed_publication_scope',
     'stage','case_version','allowed_actions','due_at','open_issues','resolved_issues','download_scope','privacy_check','source_changes','continued_from','takeover',
     'eligibility','review_requirement','signing','closure'])
RESEARCH_ANSWERS = arr(obj({'issue_id':U,'response':RESEARCH_NONEMPTY}),0,50)
RESEARCH_NEW_ISSUES = arr(ref('ResearchIssueInput'),1,20)
add('ResearchIssueInput',{'category':RESEARCH_ISSUE_CATEGORY,'description':RESEARCH_NONEMPTY,'responsible_role':RESEARCH_ISSUE_OWNER,
    'issue_id':nullable(U)},['category','description','responsible_role'],d='issue_id 表示再次退回同一問題，不另開平行問題。')
add('ResearchWorkbenchUpload',{'filename':{'type':'string','minLength':1,'maxLength':120},
    'content':{'type':'string','minLength':1,'maxLength':65536},'change_summary':RESEARCH_NONEMPTY,
    'signal_text':{'type':'string','minLength':1,'maxLength':12000},'base_version_id':nullable(U),
    'instrument':nullable(ref('InstrumentRef')),'title':nullable(RESEARCH_NONEMPTY),'issue_responses':RESEARCH_ANSWERS},
    ['filename','content','change_summary','signal_text'])
add('ResearchSourceAdoption',{'source_digest':SHA,'title':RESEARCH_NONEMPTY,'instrument':ref('InstrumentRef'),
    'signal_text':{'type':'string','minLength':1,'maxLength':12000},'risks':RESEARCH_NONEMPTY,'audience':RESEARCH_NONEMPTY,
    'source_confirmed':B,'recommendation_confirmed':B,'risks_confirmed':B,'audience_confirmed':B,'resolved_issue_ids':arr(U,0,50)},
    ['source_digest','title','instrument','signal_text','risks','audience','source_confirmed','recommendation_confirmed',
     'risks_confirmed','audience_confirmed'])
add('ResearchReturnToSource',{'issues':RESEARCH_NEW_ISSUES})
add('ResearchIssueResponses',{'responses':{**RESEARCH_ANSWERS,'minItems':1}})
add('ResearchIssueResolutions',{'issue_ids':arr(U,1,50),'note':RESEARCH_NONEMPTY})
add('ResearchTakeoverConfirmation',{'report_version_id':U,'note':RESEARCH_NONEMPTY})
add('ResearchNotAdopt',{'reason':RESEARCH_NONEMPTY})
add('ResearchContinuation',{'review_case_id':U,'continued_from':U})
add('ResearchWorkbenchReview',{'review_type':RESEARCH_TYPES,'disposition':RESEARCH_DISPOSITIONS,'note':RESEARCH_NONEMPTY,
    'checklist':obj({'source_confirmed':B,'figures_confirmed':B,'risks_confirmed':B}),
    'issues':RESEARCH_NEW_ISSUES,'resolved_issue_ids':arr(U,0,50)},['review_type','disposition','note','checklist'],
    d='退回時逐項列出問題。核可時以 resolved_issue_ids 確認本職務提出的問題均已解決。未提供者不會解除問題。')
add('ResearchPublicationAudience',{'policy_id':U,'policy_version':string(maxlen=80),'service_codes':arr(string(maxlen=80),1,30),'restriction_policy_version':string(maxlen=80)})
add('ResearchPublicationScope',{'action':enum('entry','update','exit','hold','correction'),'rationale':string(maxlen=12000),
    'signal_text':string(maxlen=12000),'template_version':string(maxlen=80),'audience_policy':ref('ResearchPublicationAudience'),
    'valid_from':T,'valid_until':T,'supersedes_recommendation_version_id':nullable(U),
    'common_reading':ref('ReportCommonReadingRequest')},
    ['action','rationale','signal_text','template_version','audience_policy','valid_from','valid_until'])
S['ResearchFileContent'] = string(maxlen=65536)
RESEARCH_READ_ROLES = 'analyst,analyst_reviewer,compliance_reviewer,research_supervisor'
op('M07','get','/review-cases/{review_case_id}/research-workbench','get_research_case_workbench',None,'ResearchWorkbench',
   '讀取研究來源、文件、版本及差異',RESEARCH_READ_ROLES,extra_params=[
     {'name':'version_id','in':'query','schema':U},{'name':'compare_from_asset_id','in':'query','schema':U},
   ])
op('M07','get','/review-cases/{review_case_id}/research-artifacts/{asset_id}','download_research_artifact',None,'ResearchFileContent',
   '下載授權範圍內的原研究或不可變版次',RESEARCH_READ_ROLES,etag=False,response_media_types=('text/plain','text/markdown','text/csv'))
op('M07','post','/review-cases/{review_case_id}/research-versions','upload_research_version','ResearchWorkbenchUpload',
   'ResearchWorkbench','上傳外部編修文件及建立新 M07 草案版次','analyst',status=201,cas=True)
op('M07','post','/review-cases/{review_case_id}/research-versions/adopt-source','adopt_research_source','ResearchSourceAdoption',
   'ResearchWorkbench','不修改原稿，核對來源後直接採用為可覆核首版','analyst',status=201,cas=True)
for research_path,research_operation,research_request,research_summary,research_roles in (
    ('return-to-source','return_to_source_research_case','ResearchReturnToSource','依據不足時逐項退回補充，保留同一研究案','analyst'),
    ('issue-responses','respond_issues_research_case','ResearchIssueResponses','逐項回覆退修問題並記錄補回的來源','analyst'),
    ('issue-resolutions','resolve_issues_research_case','ResearchIssueResolutions','由原提出職務確認退修問題已解決','analyst,analyst_reviewer,compliance_reviewer'),
    ('takeover-confirmation','confirm_takeover_research_case','ResearchTakeoverConfirmation','接手分析師重新確認目前版本','analyst'),
    ('not-adopt','not_adopt_research_case','ResearchNotAdopt','不採用並結束研究，停止衍生建議','analyst,research_supervisor'),
):
    op('M07','post','/review-cases/{review_case_id}/'+research_path,research_operation,research_request,'ResearchWorkbench',
       research_summary,research_roles,status=201,cas=True)
op('M07','post','/review-cases/{review_case_id}/source-continuation','continue_research_on_source','ResearchEmptyCommand','ResearchContinuation',
   '來源已有新版時，由原分析師接續新版的研究案','analyst',status=201,cas=True,etag=False)
op('M07','post','/review-cases/{review_case_id}/research-versions/{report_version_id}/review','review_research_workbench_version',
   'ResearchWorkbenchReview','ResearchWorkbench','異人對確切版次確認、補證、退回或不予確認',
   'analyst_reviewer,compliance_reviewer',status=201,cas=True)
op('M07','post','/review-cases/{review_case_id}/research-versions/{report_version_id}/publication-scope','set_research_publication_scope',
   'ResearchPublicationScope','ResearchWorkbench','以決策事件、Portfolio、對客訊號和受眾規則建立待重新覆核的正式簽章包',
   'analyst',status=201,cas=True)

# UX5-RESEARCH S07.1 and S07.2: the package a signer confirms, a frozen batch, and what became of each signature.
SIGNING_READ_ROLES = 'analyst,analyst_reviewer,compliance_reviewer'
SIGNING_OWNER = enum('analyst','analyst_reviewer','compliance_reviewer','research_supervisor','delivery_operator')
COUNT = {'type':'integer','minimum':0}
add('SigningPackage',{'report_version_id':U,'version':POS,'version_number':POS,'report_id':U,'review_case_id':U,'title':string(maxlen=200),
    'instrument_refs':arr(ref('InstrumentRef'),1,50),'state':S['ReportVersion']['properties']['state'],'report_text':nullable(string(maxlen=65536)),
    'decisions':arr(obj({'recommendation_version_id':U,'action':enum('entry','update','exit','hold','correction'),'rationale':nullable(string(maxlen=12000)),
        'valid_from':T,'valid_until':T,'messages':arr(obj({'channel':S['ChannelText']['properties']['channel'],'body':string(maxlen=12000),
        'template_version':string(maxlen=80)}),0,8)}),0,50),
    'attachments':arr(obj({'role':enum('internal_source','common_research','member_private'),'name':string(maxlen=300),'published':B,
        'artifact':nullable(ref('ResearchArtifact'))}),1,400),
    'common_reading':nullable(ref('ReportCommonReading')),
    'reviews':arr(obj({'id':U,'review_type':RESEARCH_TYPES,'decision':enum('approve','request_changes','reject'),'reviewer_id':U,'reviewed_at':T}),0,200),
    'missing_reviews':arr(RESEARCH_TYPES,0,2),
    'blockers':arr(obj({'code':string(maxlen=100),'detail':string(maxlen=500),'owner_role':SIGNING_OWNER}),0,20),
    'signing_method':obj({'kind':enum('provider_session'),'synthetic':B,'policy_status':enum('pending_approval')})})
SIGNATURE_STATE = enum('not_requested','waiting','unknown','established','verified','failed','cancelled','not_found','expired','mismatch','revoked')
add('SigningOutcome',{'report_version_id':U,'version_number':POS,'report_id':U,'review_case_id':U,'title':string(maxlen=200),
    'state':S['ReportVersion']['properties']['state'],'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'checked_at':T,
    'signature':obj({'state':SIGNATURE_STATE,'can_query':B,'can_retry':B,'revoked_at':nullable(T),
        'evidence':nullable(obj({'signature_id':U,'signer_id':U,'signed_at':T,'verified_at':T,'content_sha256':SHA,'bundle_sha256':SHA,
            'signed_file_sha256':SHA,'matches_report':B})),
        'attempts':arr(obj({'signature_request_id':U,'state':SIGNATURE_STATE,'signer_id':U,'requested_at':T,'expires_at':T,'bundle_sha256':SHA,
            'provider_ref':nullable(string(maxlen=160)),'reason_code':nullable(string(maxlen=100)),'last_queried_at':nullable(T),
            'receipts':arr(obj({'kind':enum('query','callback'),'at':T,'result':string(maxlen=40)}),0,200)}),0,200)}),
    'reading':obj({'state':enum('not_ready','publishing','readable','blocked','withdrawn','corrected'),'report_stored':B,'published':B,'readable':B,
        'recipient_count':COUNT,'stopped_count':COUNT,'published_at':nullable(T),'publication_ids':arr(U,0,50),'failure_code':nullable(string(maxlen=100))}),
    'delivery':obj({'waiting_count':COUNT,'items':arr(obj({'recommendation_version_id':U,'publication_id':nullable(U),
        'state':enum('waiting_basis','in_progress','delivered','exception','stopped','no_recipient'),
        'delivered':COUNT,'unknown':COUNT,'failed':COUNT,'stopped':COUNT,'waiting':COUNT}),1,50)}),
    'blocker':nullable(obj({'code':string(maxlen=100),'detail':string(maxlen=500),'owner_role':SIGNING_OWNER,
        'open':enum('recovery','decision','publication'),'target_id':nullable(U)})),
    'timeline':arr(obj({'at':T,'event':string(maxlen=80),'ref':nullable(U)}),0,1000)},
    d='簽署、可讀與交付是三件獨立事實。已發布不等於會員可讀，簽署成功不等於建議已交付。')
SIGNING_ITEM = {'report_version_id':U,'version':POS,'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'required_review_ids':arr(U,1,10)}
SIGNING_EXCLUSION = enum('not_reviewed','content_changed','review_incomplete','source_changed','expired','not_applicable','insufficient_data',
    'signature_pending','not_eligible','research_blocked')
add('SigningCandidateList',{'items':arr(obj({**S['ReportVersion']['properties'],'title':string(maxlen=200),
    'blocked_reason':nullable(SIGNING_EXCLUSION),
    'recommendation_actions':arr(enum('entry','update','exit','hold','correction'),0,50)}),0,200)},d='同一研究本文已形成的決策。不含尚未形成的決策，也不揭露無權簽署的案件。')
add('SigningBatchCreate',{'items':arr(obj(SIGNING_ITEM),1,20),'exclusions':arr(obj({'report_version_id':U,'reason_code':SIGNING_EXCLUSION}),0,20),
    'credential_id':U,'signing_intent_confirmed':{'type':'boolean','const':True}})
add('SigningBatch',{'id':U,'signer_id':U,'confirmed_at':T,'exclusions':S['SigningBatchCreate']['properties']['exclusions'],
    'items':arr(obj({**SIGNING_ITEM,'title':string(maxlen=200),'decision_scope':nullable(ref('DecisionSignatureScope')),
        'state':enum('not_sent','waiting','unknown','established','verified','failed','cancelled','not_found','expired','mismatch')}),1,20)},
    d='本次確認的固定清單。各項各有一筆簽署，其中一項變動不影響其他項，簽後新增的決策不會加入。')
REQUEST_KEY = {'type':'string','pattern':'^[A-Za-z0-9._:-]{8,128}$'}
add('SignatureQuery',{'signature_request_id':U})
add('SignatureQueryResult',{'signature_request_id':U,'report_version_id':U,'result':enum('waiting','established','failed','cancelled','not_found','unknown'),
    'provider_state':string(maxlen=80),'queried_at':T,'queried_by':U})
op('M07','get','/report-versions/{report_version_id}/signing-package','get_signing_package',None,'SigningPackage',
   '簽署前整包預覽：報告全文、各決策訊息、附件角色與缺項',SIGNING_READ_ROLES,etag=False)
op('M07','get','/report-versions/{report_version_id}/signing-outcome','get_signing_outcome',None,'SigningOutcome',
   '分列簽署證據、正式報告可讀與建議交付，並指出阻塞原因與負責人',SIGNING_READ_ROLES,etag=False)
op('M07','get','/report-versions/{report_version_id}/signing-candidates','list_signing_candidates',None,'SigningCandidateList',
   '列出同一研究已形成、可逐筆檢視的決策','analyst_signer',etag=False,skip_auto_page=True)
op('M07','post','/report-versions/{report_version_id}/signature-query','query_original_signature','SignatureQuery','SignatureQueryResult',
   '只查詢原簽署請求，不建立第二筆簽署','analyst_signer,compliance_reviewer',etag=False)
op('M07','post','/signing-batches','request_signing_batch','SigningBatchCreate','SigningBatch','固定本次清單並逐項送簽，任一項變動則整批不送出',
   'analyst_signer',status=202,etag=False)
op('M07','get','/signing-batches/by-request/{request_key}','find_signing_batch',None,'SigningBatch','以原請求鍵查回本人的批次；查無表示未成立','analyst_signer',etag=False)
op('M07','get','/signing-batches/{signing_batch_id}','get_signing_batch',None,'SigningBatch','讀取固定清單與各項簽署結果',
   'analyst_signer,compliance_reviewer',etag=False)

# OpenAPI assembly: every command has auth, explicit resource schema, replay and conflict behavior.
parameters={
 'CorrelationId':{'in':'header','name':'X-Correlation-Id','required':False,'schema':U,'description':'未提供時由API產生並回傳；不得承載個資。'},
 'IdempotencyKey':{'in':'header','name':'Idempotency-Key','required':True,'schema':{'type':'string','minLength':8,'maxLength':128,'pattern':'^[A-Za-z0-9._:-]+$'},'description':'依tenant+principal+operation+key唯一；相同payload重送回原結果，異payload回409。敏感外部支付key保存到最長業務重送窗口，已完成金融命令不得因cache到期重複執行。'},
 'IfMatch':{'in':'header','name':'If-Match','required':True,'schema':{'type':'string','pattern':'^"[1-9][0-9]*"$'},'description':'強ETag，例如 "7"；不足回428，過時回412。以操作路徑主aggregate的version做CAS。'},
 'Cursor':{'in':'query','name':'cursor','required':False,'schema':{'type':'string','maxLength':1024}},
 'Limit':{'in':'query','name':'limit','required':False,'schema':{'type':'integer','minimum':1,'maximum':200,'default':50}},
 'AsOf':{'in':'query','name':'as_of','required':False,'schema':T,'description':'首次query建立snapshot time；續頁游標綁定，不可偷偷換filter/tenant。'},
 'PeriodStart':{'in':'query','name':'period_start','required':False,'schema':{'type':'string','format':'date','pattern':r'^\d{4}-\d{2}-\d{2}$'},'description':'半開財務期間的起點（inclusive）。'},
 'PeriodEnd':{'in':'query','name':'period_end','required':False,'schema':{'type':'string','format':'date','pattern':r'^\d{4}-\d{2}-\d{2}$'},'description':'半開財務期間的終點（exclusive），提供時必須晚於 period_start。'},
 'WebhookTimestamp':{'in':'header','name':'X-Webhook-Timestamp','required':True,'schema':{'type':'string','pattern':'^[0-9]{10}$'},'description':'簽署的Unix seconds；允許±300秒，可調但版本留痕。'},
 'WebhookNonce':{'in':'header','name':'X-Webhook-Nonce','required':True,'schema':{'type':'string','minLength':16,'maxLength':128}},
 'IntegrationKeyId':{'in':'header','name':'X-Integration-Key-Id','required':True,'schema':{'type':'string','minLength':8,'maxLength':128}}
}
error_descriptions={400:'輸入語法不正確',401:'身分／回呼簽章無效',403:'權限、資格或SoD不符',404:'不存在或不在可見授權範圍',409:'狀態衝突、重放payload不一致或規則未核准',412:'If-Match版本過時，請重讀比較',422:'資料與業務規則未滿足',428:'缺少If-Match或必要冪等前提',429:'超過速率限制，依Retry-After',503:'依賴服務不可用，不能假裝空資料或完成'}
responses={}
for code,description in error_descriptions.items():
 responses['Error'+str(code)]={'description':description,'headers':{'X-Correlation-Id':{'schema':U}},'content':{'application/problem+json':{'schema':ref('Problem')}}}
 if code in (429,503): responses['Error'+str(code)]['headers']['Retry-After']={'schema':{'type':'integer','minimum':1}}
# Frame 21 analytics projects already authorized module evidence.
PERIOD_KEY = S['PeriodClose']['properties']['close_key']
METRIC_ID = enum('eligible_match_rate','recommendation_acceptance_rate','signal_processing_time','research_basis_completeness',
    'valid_delivery_rate','same_source_upgrade_rate','rule_conversion_rate','renewal_rate','automatic_reconciliation_rate',
    'refund_completion_time','service_cost_per_customer','audit_evidence_time','unknown_resolution_time')
ANALYTIC_MODE = enum('module_data','mock_reconciliation')
ANALYTIC_GROUP = string(maxlen=200)
ANALYTIC_AMOUNT = string(maxlen=120)
ANALYTIC_COUNT = {'type':'integer','minimum':0}
ANALYTIC_CHAIN = enum('online_model','standard_advisory','guided_member')
ANALYTIC_KIND = enum('receivable','collected','settled','psp_fee','prepaid','recognized','refunded','commission_paid')
ANALYTIC_CATEGORY = enum('shared_research','ai','data','labor','fulfilment')
ANALYTIC_ROLES = 'finance_operator,finance_checker,research_supervisor,analyst_reviewer,suitability_reviewer,sales_supervisor,marketing,delivery_operator,service_agent,service_supervisor,internal_auditor,platform_admin'
ANALYTIC_DETAIL_ROLES = 'finance_operator,finance_checker,research_supervisor,analyst_reviewer,suitability_reviewer,sales_supervisor,delivery_operator,service_agent,service_supervisor,internal_auditor'
ANALYTIC_PARAMS = [
    {'in':'query','name':'period_start','required':False,'schema':D,'description':'未指定期間時使用 Asia/Taipei 當月。指定期間時須同時提供起迄日期。'},
    {'in':'query','name':'period_end','required':False,'schema':D,'description':'Asia/Taipei 期間終點，不包含當日，最長 366 天。'},
    {'in':'query','name':'mode','required':False,'schema':{**ANALYTIC_MODE,'default':'module_data'}},
    {'$ref':'#/components/parameters/AsOf'},
]
op('M14','get','/analytics/metrics','list_analytics_metrics',None,'AnalyticsOverview','查詢十三項指標、來源狀態與可下鑽分層',
   ANALYTIC_ROLES,etag=False,extra_params=ANALYTIC_PARAMS,
   description='按已驗證租戶與有效角色查閱。缺少完整來源時不可計算；合成對帳場景獨立選用。')
op('M14','get','/analytics/metrics/{metric_id}/records','list_analytics_metric_records',None,'AnalyticsRecordResult','查閱期間、分母與各筆可見來源證據',
   ANALYTIC_DETAIL_ROLES,etag=False,extra_params=ANALYTIC_PARAMS+[
       {'in':'query','name':'group','required':False,'schema':ANALYTIC_GROUP},
       {'in':'query','name':'offset','required':False,'schema':ANALYTIC_COUNT},
       {'in':'query','name':'limit','required':False,'schema':{'type':'integer','minimum':1,'maximum':100,'default':20}},
   ],description='每個指標分別驗證原始紀錄讀取權限，只回傳該租戶與相符時段的證據。')
op('M14','get','/analytics/service-economics','get_analytics_service_economics',None,'AnalyticsEconomics','查詢三條服務鏈的收現、認列、成本及貢獻',
   'finance_operator,finance_checker',etag=False,extra_params=ANALYTIC_PARAMS)
add('AnalyticsPeriod',{'start':D,'end':D,'timezone':enum('Asia/Taipei'),'as_of':T})
analytic_request={'period':ref('AnalyticsPeriod'),'mode':ANALYTIC_MODE,'metric_version':string(maxlen=80)}
analytic_summary={
    'state':enum('complete','partial','unavailable','segmented','restricted'),'value':nullable(ANALYTIC_AMOUNT),
    'numerator':nullable(ANALYTIC_AMOUNT),'denominator':nullable(ANALYTIC_AMOUNT),'observations':nullable(ANALYTIC_COUNT),
    'pending':nullable(ANALYTIC_COUNT),'gaps':arr(string(maxlen=400),0,100),
}
add('AnalyticsGroup',{'key':ANALYTIC_GROUP,**analytic_summary})
add('AnalyticsMetric',{'id':METRIC_ID,'title':string(maxlen=160),'source':string(maxlen=200),'formula':string(maxlen=250),
    'denominator_label':string(maxlen=160),'unit':enum('ratio','minutes','TWD'),**analytic_summary,
    'source_version':nullable(string(maxlen=1000)),'groups':arr(ref('AnalyticsGroup'),0,100000),'can_drill':B})
add('AnalyticsOverview',{**analytic_request,'metrics':arr(ref('AnalyticsMetric'),0,13),'can_view_economics':B})
add('AnalyticsSource',{'module':string(maxlen=80),'resource':string(maxlen=160),'id':string(maxlen=180),
    'at':T,'version':string(maxlen=160),'link':nullable(string(maxlen=250))})
add('AnalyticsRecord',{'id':string(maxlen=200),'at':T,'numerator':ANALYTIC_AMOUNT,'denominator':ANALYTIC_AMOUNT,
    'group':nullable(ANALYTIC_GROUP),'state':enum('observed','pending','excluded','diagnostic'),
    'sources':arr(ref('AnalyticsSource'),0,100000)})
add('AnalyticsRecordResult',{**analytic_request,'metric':METRIC_ID,'source_version':string(maxlen=1000),
    'records':arr(ref('AnalyticsRecord'),0,100),'gaps':arr(string(maxlen=400),0,100),
    'total':ANALYTIC_COUNT,'next_offset':nullable(ANALYTIC_COUNT)})
analytic_flows=obj({kind:nullable(ANALYTIC_AMOUNT) for kind in ANALYTIC_KIND['enum']})
analytic_costs=obj({category:nullable(ANALYTIC_AMOUNT) for category in ANALYTIC_CATEGORY['enum']})
add('AnalyticsChainEconomics',{'id':ANALYTIC_CHAIN,'flows':analytic_flows,'costs':analytic_costs,
    'total_cost':nullable(ANALYTIC_AMOUNT),'contribution':nullable(ANALYTIC_AMOUNT)})
add('AnalyticsLedgerEntry',{'kind':ANALYTIC_KIND,'chain':nullable(ANALYTIC_CHAIN),'amount':ANALYTIC_AMOUNT,
    'currency':string(maxlen=3),'source':ref('AnalyticsSource')})
add('AnalyticsAllocation',{'category':ANALYTIC_CATEGORY,'source_cost':ANALYTIC_AMOUNT,'currency':string(maxlen=3),
    'shares':arr(obj({'chain':ANALYTIC_CHAIN,'amount':ANALYTIC_AMOUNT,'weight':POS}),0,3),'source':ref('AnalyticsSource')})
add('AnalyticsEconomics',{**analytic_request,'currency':nullable(string(maxlen=3)),'close_state':nullable(string(maxlen=80)),
    'policy_state':enum('TBD'),'state':enum('complete','unavailable'),'gaps':arr(string(maxlen=400),0,100),
    'consolidated':analytic_flows,'chains':arr(ref('AnalyticsChainEconomics'),0,3),
    'cost_totals':analytic_costs,'total_cost':nullable(ANALYTIC_AMOUNT),'contribution':nullable(ANALYTIC_AMOUNT),
    'entries':arr(ref('AnalyticsLedgerEntry'),0,100000),'allocations':arr(ref('AnalyticsAllocation'),0,100000)})
# UC-15-C: opt-in M14 simulation only. No payout, accounting or production authority.
payable_event = 'finance.payable_changed'
payable_root = '/finance/payables'
payable_item = payable_root + '/{payable_id}'
payable_scope = '限合成環境同租戶有效人員，不接受查詢參數。'
payable_codes = [400,401,403,404,409,412,422,428,500,503]
payable_steps = [
    ('create_payable', payable_root, 'PayableClaim', 'draft', '依原憑證建立應付草稿',
     'If-Match 必須為 "0"。同一原件重複建立回 409 與既有 ID。'),
    ('verify_payable', payable_item+'/verification', 'PayableVerification', 'verified', '核對應付原憑證與驗收',
     '僅原建立人可核對未核准案件。補件保存前版並撤銷先前送核。'),
    ('submit_payable', payable_item+'/submission', 'PayableEmpty', 'submitted', '送核已核對的應付',
     '僅原建立人可送核 verified 案件。重驗原件並鎖定試算政策。'),
    ('approve_payable', payable_item+'/approval', 'PayableEmpty', 'approved', '異人核准已送核應付',
     '僅 submitted 可核准。核准人須與建立人及送核人不同，重驗來源及試算政策，不啟動付款。'),
]
for oid,path,request,status,summary,guard in payable_steps:
    op('M14','post',path,oid,request,'Payable'+status.title(),summary,
       'finance_checker' if oid=='approve_payable' else 'finance_operator',
       status=201 if oid=='create_payable' else 200,cas=True,event=payable_event,codes=payable_codes,
       description=payable_scope+guard+' 限單一強 If-Match 與 Idempotency-Key，JSON 至多 4096 bytes，拒絕重複鍵。')
op('M14','get',payable_item,'get_payable',None,'Payable','讀取應付與歷次核對快照',
   'finance_operator,finance_checker',codes=[400,401,403,404,422],
   description=payable_scope+'僅讀已存版本，跨租戶或找不到回 404。')

payable_version = {**POS,'maximum':2**63-1}
payable_code = {'type':'string','pattern':r'^[A-Za-z0-9._:-]{1,80}$'}
payable_amount = {'type':'string','pattern':r'^(0|[1-9][0-9]{0,13})(\.[0-9]{1,6})?$'}
payable_status = enum('draft','verified','submitted','approved')
simulation_only = {'type':'boolean','const':True}
add('PayableClaim',{'voucher_id':U,'voucher_version':payable_version,
    'purpose':{'type':'string','pattern':r'^\s*\S(?:[\s\S]{0,238}\S)?\s*$','description':'去除首尾空白後 1–240 字。'}})
add('PayableVerification',{'voucher_version':payable_version,'acceptance_id':U,'acceptance_version':payable_version})
add('PayableEmpty',{})
add('PayableMoney',{'amount':payable_amount,'currency':{'type':'string','pattern':'^[A-Z]{3}$'}})
add('PayableVoucher',{
    'tenant_id':U,'voucher_id':U,'version':payable_version,'supplier_id':U,'supplier_version':payable_version,
    'gross':{**ref('PayableMoney'),'properties':{'amount':{'not':{'pattern':r'^0(\.0+)?$'}}}},
    'untaxed_amount':payable_amount,'tax_amount':payable_amount,'tax_code':payable_code,
    'period_start':D,'period_end':D,'expense_category':payable_code,'cost_center':payable_code,
    'cost_driver':nullable(payable_code),'allocation_version':nullable(payable_version),
    'budget_cleared':B,'account_verified':B,
},d='原件快照，總額為正且等於未稅額加稅額。缺成本動因或分攤版保留 null。')
add('PayableAcceptance',{'tenant_id':U,'acceptance_id':U,'version':payable_version,'voucher_id':U,
    'voucher_version':payable_version,'supplier_id':U,'accepted':{'type':'boolean','const':True}})
add('PayableTrialPolicy',{'tenant_id':U,'approval_version':payable_code,'ceiling':ref('PayableMoney'),
    'tax_version':payable_code,'tax_code':payable_code,'tax_rate':{'type':'string','pattern':r'^(0(\.[0-9]{1,6})?|1(\.0{1,6})?)$'}})
payable_review = {
    'status':payable_status,'version':payable_version,'voucher':ref('PayableVoucher'),
    'acceptance':nullable(ref('PayableAcceptance')),'policy':nullable(ref('PayableTrialPolicy')),'submitted_by':nullable(U),
}
add('PayablePreviousReview',{**payable_review,'status':enum('draft','verified','submitted')})
payable_follow_up = {
    'payment_status':enum('not_initiated','in_batch','unknown','not_executed','failed','paid'),'payment_batch_id':nullable(U),
    'cost_status':{**enum('pending','basis_recorded','assigned'),'description':'pending 表示缺成本動因或分攤版本，待歸集。'},
    'similar_payable_ids':{**arr(U,0,1000),'description':'同供應商、同額、同期間但原憑證不同的應付。比對條件待公司核定，只提示不合併。'},
}
add('Payable',{**payable_review,'payable_id':U,'created_by':U,'approved_by':nullable(U),
    'purpose':{'type':'string','minLength':1,'maxLength':240,'pattern':r'^\S(?:[\s\S]*\S)?$'},
    'previous_reviews':{'type':'array','items':ref('PayablePreviousReview')},
    'simulation_only':simulation_only,**payable_follow_up})
for schema in ('PayablePreviousReview','Payable'):
    S[schema]['allOf'] = [
        {'if':{'properties':{'status':{'const':'draft'}}},
         'then':{'properties':{'acceptance':{'type':'null'}}},
         'else':{'properties':{'acceptance':{'type':'object'}}}},
        {'if':{'properties':{'status':enum('submitted','approved')}},
         'then':{'properties':{'policy':{'type':'object'},'submitted_by':U,
                               'voucher':{'properties':{'budget_cleared':{'const':True},'account_verified':{'const':True}}}}},
         'else':{'properties':{'policy':{'type':'null'},'submitted_by':{'type':'null'}}}},
    ]
S['Payable']['allOf'].append({'if':{'properties':{'status':{'const':'approved'}}},
    'then':{'properties':{'approved_by':U}},'else':{'properties':{'approved_by':{'type':'null'}}}})
for _,_,_,status,_,_ in payable_steps:
    S['Payable'+status.title()] = {**ref('Payable'),'properties':{'status':{'const':status}}}

# UC-15-C payment batches and UC-15-E cost records. Every operating policy they need is still TBD.
spending_kinds = {'payment_batch':'payment_batch','cost_allocation':'cost_allocation','finance_budget':'budget',
                  'finance_asset':'asset','finance_deposit':'deposit'}
spending_codes = [400,401,403,404,409,412,422,428,500,503]
spending_roles = 'finance_operator,finance_checker'
spending_decision = enum('approve','return')
reason = payable_code
positive_amount = {**payable_amount,'not':{'pattern':r'^0(\.0+)?$'}}
currency = {'type':'string','pattern':'^[A-Z]{3}$'}
add('PayableSummary',{'payable_id':U,'tenant_id':U,'version':payable_version,'status':payable_status,'purpose':string(maxlen=240),'created_by':U,'supplier_id':U,
    'gross':ref('PayableMoney'),'period_start':D,'period_end':D,'expense_category':payable_code,'cost_center':payable_code,
    'budget_cleared':B,'account_verified':B,**payable_follow_up})
add('ReceivedVoucher',{'voucher_id':U,'status':enum('received','claimed'),'payable_id':nullable(U),'voucher':ref('PayableVoucher'),
    'acceptance':nullable(ref('PayableAcceptance'))})
add('SpendingEmpty',{})
add('SpendingDecision',{'decision':spending_decision,'reason_code':reason})
add('SpendingChangeDecision',{'decision':spending_decision,'reason_code':reason,'external_proof_id':nullable(U)},['decision','reason_code'],
    '核准資產處分或保證金退回時必填外部證明。')
add('PaymentBatchCreate',{'payable_ids':arr(U,1,50),'planned_payment_date':D,'distinct_from':{**arr(U,0,50),
    'description':'製單人已比對並確認不是同一筆的相似應付。'}},['payable_ids','planned_payment_date'])
add('SupplierPaymentResend',{'payable_id':U,'reason_code':reason,'evidence_asset_id':U})
add('SupplierPaymentCheck',{'at':T,'by':U,'action':enum('submit','inquiry','resend'),'status':enum('submitted','unknown','not_executed','failed','confirmed'),
    'reason_code':nullable(reason),'evidence_asset_id':nullable(U)})
add('SupplierPayment',{'payable_id':U,'payable_version':payable_version,'purpose':string(maxlen=240),'supplier_id':U,'supplier_version':payable_version,
    'masked_account':{'type':'string','pattern':r'^\*{2,}[0-9]{2,6}$','maxLength':40},'account_changed_since_approval':B,'distinct_from':arr(U,0,50),
    'gross':ref('PayableMoney'),'instruction_key':U,'status':enum('pending','submitted','unknown','not_executed','failed','confirmed'),
    'attempts':{'type':'integer','minimum':0},'reference':nullable(string(maxlen=160)),'bank_line_ref':nullable(string(maxlen=160)),
    'settled_on':nullable(D),'checks':arr(ref('SupplierPaymentCheck'),0,10000)})
def spending_record(name,status,fields):
    add(name,{'id':U,'version':payable_version,'status':status,**fields,'simulation_only':simulation_only})
spending_record('PaymentBatch',enum('review_pending','returned','unknown','repair_required','paid'),{'prepared_by':U,'released_by':nullable(U),
    'reason_code':nullable(reason),'planned_payment_date':D,'schedule_policy_status':enum('TBD'),'total':ref('PayableMoney'),'item_count':POS,
    'items':arr(ref('SupplierPayment'),1,50)})
add('CostShareInput',{'target':payable_code,'quantity':nullable(payable_amount)})
add('CostMethodRequest',{'basis_code':payable_code,'evidence_asset_id':nullable(U),'substitute':{**B,'description':'會計主管核定的替代基礎。'},
    'shares':arr(ref('CostShareInput'),1,100)})
add('CostAllocationCreate',{'payable_id':U,**S['CostMethodRequest']['properties']})
add('CostShare',{'target':payable_code,'quantity':nullable(payable_amount),'amount':nullable(payable_amount)})
add('CostMethod',{'method_version':POS,'basis_code':payable_code,'substitute':B,'evidence_asset_id':nullable(U),'shares':arr(ref('CostShare'),1,100),
    'allocated':payable_amount,'unallocated':payable_amount,'unit_cost':nullable(payable_amount),
    'unit_cost_status':enum('computed','substitute','not_computable'),'prepared_by':U,'approved_by':nullable(U),'reason_code':nullable(reason)},
    d='已分攤加未分攤等於來源成本。缺使用量時不計算，也不補估。')
spending_record('CostAllocation',enum('basis_missing','review_pending','approved','returned'),{'payable_id':U,'policy_status':enum('TBD'),
    'total':ref('PayableMoney'),'period_start':D,'period_end':D,'method':ref('CostMethod'),
    'effective':{**nullable(ref('CostMethod')),'description':'最近一次核准的分攤。重算待核時仍有效。'},'previous_methods':arr(ref('CostMethod'),0,1000)})
budget_input = {'amount':positive_amount,'reason_code':reason,'evidence_asset_id':U}
asset_input = {'name':string(maxlen=240),'custodian_id':U,'useful_life_months':nullable({'type':'integer','minimum':1,'maximum':1200}),'reason_code':reason,'evidence_asset_id':U}
deposit_input = {'name':string(maxlen=240),'custodian_id':U,'maturity_date':nullable(D),'reason_code':reason,'evidence_asset_id':U}
budget_key = {'cost_center':payable_code,'expense_category':payable_code,'period_start':D,'period_end':D,'currency':currency}
add('FinanceBudgetCreate',{**budget_key,**budget_input}); add('FinanceBudgetRevision',budget_input)
add('FinanceBudgetChange',{'change':enum('adjust'),**budget_input})
add('FinanceAssetCreate',{'payable_id':U,**asset_input}); add('FinanceAssetRevision',asset_input)
add('FinanceAssetChange',{'change':enum('transfer','dispose'),'custodian_id':nullable(U),'reason_code':reason,'evidence_asset_id':U},
    ['change','reason_code','evidence_asset_id'],'移轉須指定下一位保管人，處分不可帶保管人。')
add('FinanceDepositCreate',{'payable_id':U,**deposit_input}); add('FinanceDepositRevision',deposit_input)
add('FinanceDepositChange',{'change':enum('return'),**budget_input})
add('SpendingPendingChange',{'change':enum('adjust','transfer','dispose','return'),'amount':nullable(positive_amount),'custodian_id':nullable(U),
    'reason_code':reason,'evidence_asset_id':U,'prepared_by':U},['change','reason_code','evidence_asset_id','prepared_by'])
add('SpendingSnapshot',{'amount':payable_amount,'custodian_id':U},['amount'])
add('SpendingEvent',{'action':enum('register','adjust','transfer','dispose','return'),'decision':spending_decision,'before':ref('SpendingSnapshot'),
    'after':ref('SpendingSnapshot'),'status':string(maxlen=40),'requested_by':U,'request_reason_code':reason,'evidence_asset_id':U,'decided_by':U,
    'reason_code':reason,'external_proof_id':nullable(U),'at':T})
def register_record(name,fields,closed):
    spending_record(name,enum('review_pending','returned','active','change_pending',*closed),{**fields,'original_amount':payable_amount,'currency':currency,
        'prepared_by':U,'approved_by':nullable(U),'policy_status':enum('TBD'),'pending_change':nullable(ref('SpendingPendingChange')),
        'events':arr(ref('SpendingEvent'),0,10000)})
add('BudgetPosition',{'paid':payable_amount,'committed':payable_amount,'forecast':payable_amount,'remaining':DEC,'over_budget':B},
    d='已付款、已核准未付款、已送核分開列。剩餘額只扣前兩項。均為未稅。')
register_record('FinanceBudget',{**budget_key,**budget_input,'position':ref('BudgetPosition')},[])
# A receivable balance may reach zero.
register_record('FinanceAsset',{'payable_id':U,**asset_input,'amount':payable_amount,'depreciation_status':enum('policy_pending')},['disposed'])
register_record('FinanceDeposit',{'payable_id':U,**deposit_input,'amount':payable_amount},['refunded'])
for name,item in (('PayablePage','PayableSummary'),('ReceivedVoucherPage','ReceivedVoucher'),('PaymentBatchPage','PaymentBatch'),
                  ('CostAllocationPage','CostAllocation'),('FinanceBudgetPage','FinanceBudget'),('FinanceAssetPage','FinanceAsset'),
                  ('FinanceDepositPage','FinanceDeposit')):
    page(name,item)
def spending_op(method,path,oid,request,response,summary,roles=spending_roles,kind=None):
    create = request is not None and oid.startswith('create_')
    op('M14',method,'/finance/'+path,oid,request,response,summary,roles,status=201 if create else 200,cas=request is not None,
       event=kind and f'finance.{spending_kinds[kind]}_changed',codes=spending_codes if request else [400,401,403,404,422,503],
       etag=not response.endswith('Page'),description='限合成環境同租戶有效人員。'+(
           '建立時 If-Match 必須為 "0"。' if create else '限單一強 If-Match 與 Idempotency-Key。' if request else ''))
spending_op('get','payables','list_payables',None,'PayablePage','列出請款、應付、付款狀態與待歸集成本')
spending_op('get','payable-vouchers','list_payable_vouchers',None,'ReceivedVoucherPage','列出已收原憑證、可引用驗收與既有應付')
spending_op('get','payment-batches','list_payment_batches',None,'PaymentBatchPage','列出付款批次與各筆原指令狀態')
spending_op('get','payment-batches/{record_id}','get_payment_batch',None,'PaymentBatch','查看付款批次、遮罩帳戶與每次查詢紀錄')
spending_op('post','payment-batches','create_payment_batch','PaymentBatchCreate','PaymentBatch','由已核准應付建立付款批次','finance_operator','payment_batch')
spending_op('post','payment-batches/{record_id}/approval','decide_payment_batch','SpendingDecision','PaymentBatch','非製單人核准出款或退回','finance_checker','payment_batch')
spending_op('post','payment-batches/{record_id}/inquiry','query_payment_batch','SpendingEmpty','PaymentBatch','以原指令查詢出款與銀行結果',kind='payment_batch')
spending_op('post','payment-batches/{record_id}/resubmission','resend_supplier_payment','SupplierPaymentResend','PaymentBatch',
            '確認原指令未執行後以同一指令重送','finance_checker','payment_batch')
spending_op('get','cost-allocations','list_cost_allocations',None,'CostAllocationPage','列出成本分攤、待歸集與方法版本')
spending_op('post','cost-allocations','create_cost_allocation','CostAllocationCreate','CostAllocation','依使用量分攤一筆已核准支出','finance_operator','cost_allocation')
spending_op('post','cost-allocations/{record_id}/revision','revise_cost_allocation','CostMethodRequest','CostAllocation','補來源或替代基礎後另立方法版本','finance_operator','cost_allocation')
spending_op('post','cost-allocations/{record_id}/approval','decide_cost_allocation','SpendingDecision','CostAllocation','異人核定分攤基礎','finance_checker','cost_allocation')
for kind,schema,label,revision,change in (
        ('finance_budget','FinanceBudget','預算','補正遭退回的預算申請','申請調整核定預算'),
        ('finance_asset','FinanceAsset','資產','補正遭退回的資產登錄','申請移轉或處分資產'),
        ('finance_deposit','FinanceDeposit','營業保證金','補正遭退回的保證金登錄','申請保證金退回')):
    path = spending_kinds[kind]+'s'
    spending_op('get',path,f'list_{kind}s',None,schema+'Page','列出'+label+'、待核異動與歷次事件')
    spending_op('post',path,f'create_{kind}',schema+'Create',schema,'登錄'+label+'並送核','finance_operator',kind)
    spending_op('post',path+'/{record_id}/revision',f'revise_{kind}',schema+'Revision',schema,revision,'finance_operator',kind)
    spending_op('post',path+'/{record_id}/changes',f'change_{kind}',schema+'Change',schema,change,'finance_operator',kind)
    spending_op('post',path+'/{record_id}/approval',f'decide_{kind}','SpendingChangeDecision',schema,'異人核准或退回'+label+'登錄與異動','finance_checker',kind)
spending_oids = {row['operation_id'] for row in OPS if row['path'].startswith('/finance/payable') or any(
    row['path'].startswith('/finance/'+part) for part in ('payment-batches','cost-allocations','budgets','assets','deposits'))}
spending_writes = {row['operation_id'] for row in OPS if row['operation_id'] in spending_oids and row['method']=='post'}
spending_creates = {oid for oid in spending_writes if oid.startswith('create_')}

# Preserve the positive-version IfMatch contract for all other commands.
parameters['PayableCreateIfMatch'] = {**parameters['IfMatch'],'schema':{'type':'string','const':'"0"'},
                                      'description':'建立時只接受強 ETag "0"。'}
parameters['PayableIfMatch'] = {**parameters['IfMatch'],'schema':{'type':'string','pattern':'^"[1-9][0-9]{0,17}"$'}}
responses['Error500'] = {'description':'事件契約缺漏或驗證失敗，整筆命令回滾。',
                         'headers':{'X-Correlation-Id':{'schema':U}},
                         'content':{'application/problem+json':{'schema':ref('Problem')}}}
paths={}
for row in OPS:
 oid=row['operation_id']; method=row['method']; auth=row['auth']; mutation=method!='get'
 params=[{'$ref':'#/components/parameters/CorrelationId'}]
 for p in re.findall(r'{([^}]+)}',row['path']): params.append({'in':'path','name':p,'required':True,'schema':PERIOD_KEY if p=='close_key' else METRIC_ID if p=='metric_id' else CRM_SOURCE if p=='source_code' else REQUEST_KEY if p=='request_key' else U})
 if mutation: params.append({'$ref':'#/components/parameters/IdempotencyKey'})
 if row['compare_and_set']:
  match = 'PayableCreateIfMatch' if oid in spending_creates else 'PayableIfMatch' if oid in spending_writes else 'IfMatch'
  params.append({'$ref':'#/components/parameters/'+match})
 if row['response'].endswith('Page') and not row['skip_auto_page']:
  params += [{'$ref':'#/components/parameters/'+p} for p in ['Cursor','Limit','AsOf']]
  params.append({'in':'query','name':'state','required':False,'schema':string(maxlen=80),'description':'只允許該資源已定義state；不允許任意SQL語法。'})
 params += row['extra_params']
 if auth=='integration':
  params += [{'$ref':'#/components/parameters/'+p} for p in ['WebhookTimestamp','WebhookNonce','IntegrationKeyId']]
  security=[{'integrationSignature':[]}]
 elif auth=='service': security=[{'serviceBearer':[]}]
 elif auth=='staff_or_service': security=[{'staffBearer':[]},{'serviceBearer':[]}]
 elif auth=='customer': security=[{'customerBearer':[]}]+([] if row['roles']==['member'] else [{'staffBearer':[]}])
 else: security=[{'staffBearer':[]}]
 codes=row['codes'] if row['codes'] is not None else list(error_descriptions)
 success_headers={'X-Correlation-Id':{'schema':U}}
 if row['etag']: success_headers['ETag']={'schema':{'type':'string','pattern':'^"[1-9][0-9]*"$'}}
 if oid in spending_oids:
  success_headers['Cache-Control']={'schema':{'type':'string','const':'no-store'}}
 success_description=row['success_description'] if row['success_description'] is not None else ('成功（202僅表示已持久接收，需讀取資源／事件確認完成）' if row['status']==202 else '成功')
 d={'operationId':oid,'summary':row['summary'],'tags':[row['module']],'security':security,'parameters':params,
    'x-module':row['module'],'x-allowed-roles':row['roles'],'x-resource-ownership':('self_or_authorized_staff' if auth=='customer' and row['roles']!=['member'] else 'self' if auth=='customer' else 'tenant_and_scope'),
    'x-audit-action':row['module'].lower()+'.'+oid,'x-idempotency-required':mutation,
    'description':row['description'] if row['description'] is not None else '本平台目標契約；外部系統端點需透過adapter映射，不能假定供應商已實作。'+(' 此命令以路徑主aggregate版本進行compare-and-set。' if row['compare_and_set'] else '')+(' 非人工操作，服務身分必須持有明確scope與因果事件引用。' if auth=='service' else ''),
    'responses':{str(row['status']):{'description':success_description,'headers':success_headers,'content':{media:{'schema':ref(row['response'])} for media in row['response_media_types']}},**{str(k):{'$ref':'#/components/responses/Error'+str(k)} for k in codes}}}
 if mutation:
  d['requestBody']={'required':True,'content':{'application/json':{'schema':ref(row['request'])}}}
  d['responses'][str(row['status'])]['headers']['Idempotency-Replayed']={'schema':B}
 if oid in spending_oids:
  d['x-synthetic-only']=True
 paths.setdefault(row['path'],{})[method]=d
filing_responses=paths['/aml/cases/{aml_case_id}/filing']['post']['responses']
filing_responses['202']={**filing_responses['200'],'description':'提交意圖已保存，尚無原回執。以原鍵查原，不得另送'}
for row in OPS:
 for key in ['request','response']:
  if row[key] and row[key] not in S: raise ValueError((row['operation_id'],row[key]))
spec={'openapi':'3.1.0','jsonSchemaDialect':'https://json-schema.org/draft/2020-12/schema','info':{'title':'龍好智慧投顧營運平台 — 14 模組完整 API 契約','version':'1.0.0','description':'完整範圍平行開發之契約基準。此版本為設計契約與離線mock，尚非生產功能；無MVP縮減。正式上線須14模組、外部adapter與控制完整通過驗收。'},'servers':[{'url':'https://ops.example.invalid/api/v1','description':'正式網域待部署設定；example.invalid不得當真實服務'},{'url':'http://127.0.0.1:8765/api/v1','description':'離線合約mock；不是營運後端'}],'tags':[{'name':f'M{i:02}','description':n} for i,n in enumerate(['客戶與身分／申辦','契約與服務權限','KYC與適合度','AML/CFT','Pantheon候選接收','Agora/Servant審查協作','研究報告與簽章','簽章後自動發布','LegendFlow與訊息投遞','CRM行銷漏斗與業務','維護歸屬與公司池','獎金計算與結算','線上線下客服','財會與內控稽核'],1)],'paths':paths,'components':{'securitySchemes':{'staffBearer':{'type':'http','scheme':'bearer','bearerFormat':'JWT','description':'OIDC aud=longgood-ops，MFA、sub、tenant及role scopes由可信issuer提供。'},'customerBearer':{'type':'http','scheme':'bearer','bearerFormat':'JWT','description':'LegendFlow BFF驗證之customer subject；server端映射customer_id，不能相信body任意id。'},'serviceBearer':{'type':'http','scheme':'bearer','bearerFormat':'JWT','description':'短效workload identity token；每服務獨立aud/scope，禁止共用staff token。'},'integrationSignature':{'type':'apiKey','in':'header','name':'X-Webhook-Signature','description':'HMAC-SHA256(key, timestamp+newline+nonce+newline+METHOD+newline+path+newline+SHA256(raw_body))；hex編碼constant-time compare。供應商原生簽章由專屬adapter驗證後轉標準內部信封。'}},'parameters':parameters,'responses':responses,'schemas':S}}
(ROOT/'api/openapi.yaml').write_text(yaml.safe_dump(spec,allow_unicode=True,sort_keys=False,width=120))
_catalog_fields=['module','method','path','operation_id','request','response','summary','roles','auth','status','compare_and_set','emits']
(ROOT/'api/operation-catalog.json').write_text(json.dumps([{k:row[k] for k in _catalog_fields} for row in OPS],ensure_ascii=False,indent=2)+'\n')
(ROOT/'api/schema-index.json').write_text(json.dumps({'openapi_version':'3.1.0','contract_version':'1.0.0','schema_count':len(S),'schemas':sorted(S)},ensure_ascii=False,indent=2)+'\n')
print('schemas',len(S),'paths',len(paths),'operations',len(OPS))
# Complete versioned event contracts. Payloads contain references, never names/documents/AML narratives.
EV=[]
def evt(name,producer,consumers,aggregate,fields,classification='internal',purpose='',optional_fields=()):
 EV.append(dict(event_type=name,schema_version='1.0.0',producer=producer,consumers=consumers.split(',') if consumers else [],aggregate_type=aggregate,payload_properties=fields,classification=classification,purpose=purpose,optional_fields=optional_fields))
evt('customer.created','M01','M10,M13','customer',{'customer_id':U,'marketing_attribution_id':nullable(U)},'customer_confidential','建立CRM主檔投影，不帶直接個資。')
evt('customer.identity_linked','M01','M09','customer',{'customer_id':U,'identity_id':U,'provider':enum('legendflow','line','email','phone')},'customer_confidential')
evt('application.created','M01','M02,M10','application',{'application_id':U,'customer_id':U,'package_version_id':U,'intent':enum('new','renewal','upgrade','reactivation')},'customer_confidential')
evt('application.revised','M01','M02','application',{'application_id':U,'customer_id':U,'package_version_id':U},'customer_confidential','公司退回後由會員在同一申辦改選條件；原簽署與適合度不再適用。')
evt('application.customer_signed','M02','M01,M03,M04,M10','application',{'application_id':U,'customer_signature_id':U,'package_version_id':U,'document_sha256':SHA,'customer_signed_at':T},'customer_confidential')
evt('application.acceptance_transferred','M02','','acceptance_transfer',transfer_fields,'customer_confidential','公司承接待辦轉派，由 M02 原案查閱。')
evt('application.company_decided','M02','M01,M10,M14','application',{'application_id':U,'acceptance_id':U,'decision':enum('accept','reject','request_changes'),'contract_id':nullable(U)},'customer_confidential')
evt('contract.effective','M02','M10,M11,M14','contract',{'contract_id':U,'customer_id':U,'effective_at':T,'service_starts_at':T,'service_ends_at':T},'customer_confidential')
evt('contract.renewal_instruction_recorded','M02','M10,M11,M14','contract',{
    'contract_id':U,'customer_id':U,'contract_service_ids':renewal_services,'decision':enum(*renewal_decisions),
    'service_ends_at':T,'recorded_at':T,
},'customer_confidential','更新該契約指定服務期的續約意願。消費端核對最新版本，保留已付權益，不據此直接收款。')
evt('member_portfolio.changed','M02','M02','member_portfolio_workspace',{'contract_id':U,'change':enum('authorization','portfolio','adoption')},'customer_confidential','親帶工作區的最小變更引用；接收端重查會員授權、Profile 與權益。')
evt('contract.terminated','M02','M09,M10,M11,M14','contract',{'contract_id':U,'customer_id':U,'terminated_at':T,'refund_evaluation_required':B},'customer_confidential')
evt('entitlement.changed','M02','M08,M09,M10','entitlement',{'entitlement_id':U,'customer_id':U,'contract_id':U,'state':enum('locked','eligible','active','suspended','expired','revoked'),'decision_id':U,'valid_until':T},'customer_confidential')
evt('kyc.decision_recorded','M03','M01,M02,M04','kyc_submission',{'submission_id':U,'application_id':U,'decision':enum('approved','rejected','incomplete'),'next_review_due_at':nullable(T)},'customer_confidential')
evt('suitability.assessed','M03','M01,M02','suitability_assessment',{'assessment_id':U,'application_id':U,'state':enum('suitable','conditional','not_suitable'),'rule_version':string(maxlen=80)},'customer_confidential')
evt(matching_event,'M03','','portfolio_matching',{
 'action':enum('evaluate','request_clarification','select','decline','resume','refresh',*matching_judgements['enum']),
 'actor_id':U,'purpose':enum('suitability_review','member_choice','matching_refresh'),
 'evaluation_version':POS,'rule_version':string(maxlen=80),
},'customer_confidential','UC-03 匹配操作與自動重評紀錄。不得據此取得交接資料或啟用訂閱。')
evt('portfolio_matching.overdue_notice_recorded','M03','','portfolio_matching',{
 'notice_id':U,'customer_id':U,'evaluation_version':POS,'profile_valid_until':T,
 'state':matching_overdue_state,'continuing_services_known':B,'continuing_service_count':matching_count,
 'template_version':string(maxlen=80),'policy_status':enum('TBD'),
},'customer_confidential','UC-03-C-E01 資料逾期重評通知狀態事實；不含範本正文或個資答案。')
evt('aml.case_changed','M04','M04','aml_case',{'case_id':U,'screening_id':U,'restricted_record_version':POS},'aml_restricted','僅AML隔離topic可訂閱；財會轉介尚未篩檢時省略 screening_id。',optional_fields=('screening_id',))
evt('business_clearance.changed','M04','M01,M02','business_clearance',{'clearance_id':U,'application_id':U,'decision':enum('pending','approved','denied','expired'),'expires_at':nullable(T)},'customer_confidential','安全摘要不含名單命中、申報或調查原因。')
evt('application.information_requested','M04','','information_request',{'information_request_id':U,'clearance_id':U,'application_id':U,'requested_items':{**AML_ITEMS,'minItems':1},'due_at':T},'customer_confidential','對客中性補證要求，只含項目代碼與期限。申請端與 LegendFlow 尚未接線，因此沒有 consumer。')
evt('research.candidate_received','M05','M05','research_candidate',{'candidate_id':U,'external_event_id':U,'artifact_content_sha256':SHA,'origin':enum('persona_autonomous','analyst_initiated')},'research_confidential')
evt('research.candidate_validated','M05','M06','research_candidate',{'candidate_id':U,'review_case_id':U,'artifact_content_sha256':SHA,'validation_result':enum('accepted','quarantined','rejected')},'research_confidential')
evt('decision.case_changed','M05','','decision_case',{'decision_case_id':U,'action':enum('receive','quarantine',*DECISION_ACTIONS),'state':DECISION_STATE,'actor_role':enum('pantheon_adapter','analyst','research_supervisor'),'conflict_pending':B},'research_confidential','M05 Decision Inbox 的原子案例、角色歷程與 outbox 事實；不含會員或持倉資料。')
evt('portfolio.catalog_snapshot_received','M05','M05','portfolio_catalog',{'portfolio_catalog_id':U,'portfolio_ref':string(maxlen=256),'snapshot_version':POS,'integrity_codes':arr(string(maxlen=100),0,30)},'research_confidential','Pantheon模型組合來源快照已保存；不代表對客上架。')
evt('portfolio.catalog_quarantined','M05','M05','portfolio_catalog',{'portfolio_catalog_id':U,'portfolio_ref':string(maxlen=256),'snapshot_version':POS,'integrity_codes':arr(string(maxlen=100),1,30)},'research_confidential','來源或績效驗證失敗的型錄快照隔離，禁止對客交付。')
catalog_event={'portfolio_catalog_id':U,'portfolio_ref':string(maxlen=256),'snapshot_version':POS}
catalog_listing_event={**catalog_event,'listing_state':enum('pending_research','pending_compliance','approved','changes_requested','paused'),'reason_code':string(maxlen=80)}
for event_name in ('portfolio.catalog_product_verified','portfolio.catalog_research_verified','portfolio.catalog_changes_requested'):
 evt(event_name,'M05','M05','portfolio_catalog',catalog_listing_event,'research_confidential','型錄上架狀態的可稽核轉換；客戶讀取只接受 approved。')
evt('portfolio.catalog_approved','M05','M05','portfolio_catalog',{**catalog_listing_event,'review_id':U,'effective_at':T},'research_confidential','型錄版本核定與生效時間；不代表對外目錄已同步，也不取代每次建議的分析師確認。',optional_fields=('review_id','effective_at'))
evt('portfolio.catalog_paused','M05','M05','portfolio_catalog',{**catalog_listing_event,'review_id':U,'pause_scope':obj({'new_subscriptions':enum('pause','stop'),'existing_services':CATALOG_EXISTING}),'affected_service_refs':nullable(CATALOG_REFS)},'research_confidential','模型限制生效，新訂閱與既有服務分開；受影響服務為 null 表示當下未查證。',optional_fields=('review_id','pause_scope','affected_service_refs'))
evt('portfolio.catalog_resumed','M05','M05','portfolio_catalog',{**catalog_listing_event,'listing_state':enum('approved','pending_product','pending_research','pending_compliance'),'source_snapshot_sha256':SHA,'resume_review_id':U,'effective_at':T,**catalog_resume,
 # Event schemas stand alone and cannot point into the OpenAPI document.
 'resume_scope':S['CatalogResumeScope'],'non_resumable_services':arr(S['CatalogNonResumableService'],0,500),'retained_existing_services':CATALOG_EXISTING},'research_confidential','暫停解除的範圍、排除名單與生效時間，未到 effective_at 不得提前恢復；不補發過時訊號，不重啟已終止服務。',optional_fields=('retained_existing_services',))
evt('portfolio.catalog_description_revised','M05','M05','portfolio_catalog',{**catalog_event,'description_revision':{'type':'integer','minimum':2},'base_portfolio_catalog_id':U,'reason_code':string(maxlen=80),'evidence_ref':string()},'research_confidential','同一來源快照另存說明新版並重新送審；原版保留。')
evt('portfolio.catalog_reassessment_required','M05','M03','portfolio_catalog',{**catalog_event,'review_id':U,'changed_fields':arr(string(maxlen=100),1,20),'previous_risk_level':enum('low','moderate','high','very_high'),'risk_level':enum('low','moderate','high','very_high'),'effective_at':T,'existing_services':CATALOG_EXISTING,'pending_applications':enum('reassess','hold'),'service_impact_sha256':SHA,'affected_service_refs':CATALOG_REFS,'affected_application_refs':CATALOG_REFS},'research_confidential','重大變更核定後交 UC-03 的受影響服務引用；只含已查證對象，純說明修正不發出。')
evt('portfolio.catalog_sync_recorded','M05','M05','portfolio_catalog',{**catalog_event,'sync_key':U,'target':enum('published','withdrawn'),'result':enum('accepted','rejected'),'receipt_ref':string()},'research_confidential','對外目錄對同一筆上架決定的回執。')
evt('review.revision_requested','M06','M06','review_case',{'review_case_id':U,'revision_id':U,'conversation_id':U,'base_content_sha256':SHA},'research_confidential')
evt('review.revision_received','M06','M07','review_case',{'review_case_id':U,'revision_id':U,'candidate_id':U,'result_content_sha256':SHA,'stale':B},'research_confidential')
evt('report.version_frozen','M07','M07','report_version',{'report_version_id':U,'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'review_decision_ids':arr(U,1,10)},'research_confidential')
evt('report.signature_verified','M07','M08','report_version',{'report_version_id':U,'signature_id':U,'report_content_sha256':SHA,'bundle_manifest_sha256':SHA,'signed_file_sha256':SHA,'verified_at':T,'valid_until':T},'research_confidential','同交易持久化 verified signature 與 outbox；M08驗證簽章狀態後自動發布，無第二人工發布。')
evt('report.signature_revoked','M07','M08,M09','signature',{'signature_id':U,'report_version_id':U,'revocation_id':U,'effective_at':T},'research_confidential')
evt('publication.created','M08','M09','publication',{'publication_id':U,'report_version_id':U,'signature_id':U,'audience_snapshot_id':U,'bundle_manifest_sha256':SHA,'valid_until':T},'research_confidential')
evt('publication.withdrawn','M08','M09,M13','publication',{'publication_id':U,'withdrawal_record_id':U,'effective_at':T,'notify_recipients':B},'research_confidential')
evt('publication.corrected','M08','M09,M13','publication',{'publication_id':U,'replacement_publication_id':U,'replacement_report_version_id':U},'research_confidential')
evt('delivery.status_changed','M09','M08,M13','delivery',{'delivery_id':U,'publication_id':U,'customer_id':U,'channel':enum('legendflow','line','sms','email'),'state':enum('queued','accepted','sent','delivered','failed','expired','suppressed','unknown'),'receipt_id':nullable(U),'read_at':nullable(T)},'customer_confidential')
evt('crm.opportunity_changed','M10','M10','opportunity',{'opportunity_id':U,'customer_id':U,'state':enum('open','qualified','proposal','awaiting_customer','converted','lost','suppressed'),'owner_id':U},'customer_confidential')
evt('crm.source_rule_changed','M10','M10','crm_source_rule',{
    'crm_source_rule_id':U,'source':CRM_SOURCE,'rule_number':POS,'revision':POS,
    'status':CRM_RULE_STATUS,'effective_from':T,
},'internal','版本化來源規則的 maker/checker 生命週期；詳細條件與模擬快照由 M10 受權查詢保存。')
evt('crm.source_generation_recorded','M10','M10','crm_source_generation',{
    'crm_source_generation_id':U,'source':CRM_SOURCE,'rule_number':POS,'rule_revision':POS,
    'source_event_count':{'type':'integer','minimum':0},'assigned_count':{'type':'integer','minimum':0},
    'excluded_count':{'type':'integer','minimum':0},'generated_at':T,
},'internal','來源篩選批次的持久化收件；逐筆客戶與排除原因只保留在 M10 的受權 cohort 下鑽。')
evt('crm.conversion_decided','M10','M12','conversion',{'conversion_id':U,'contract_id':U,'decision':enum('approved','rejected','disputed','reversed'),'approved_salesperson_id':nullable(U),'evidence_snapshot_id':U},'customer_confidential')
evt('crm.suppression_changed','M10','M09,M10','suppression',{'suppression_id':U,'customer_id':U,'scope':enum('marketing_contact','sales_contact','all_nonessential_contact'),'active':B},'customer_confidential')
evt('ownership.assignment_changed','M11','M01,M10,M12,M13','maintenance_assignment',{'assignment_id':U,'customer_id':U,'salesperson_id':nullable(U),'effective_at':T,'state':enum('active','released','departure','superseded')},'customer_confidential')
evt('ownership.pool_entered','M11','M10','pool_entry',{'pool_entry_id':U,'customer_id':U,'entry_reason':enum('unassigned_web','employee_departure','paid_service_lapse','manual_release'),'policy_version':string(maxlen=80)},'customer_confidential')
evt('ownership.employee_departed','M11','M01,M10,M11','employee',{'employee_id':U,'departure_id':U,'effective_at':T},'internal')
evt('commission.run_calculated','M12','M12','commission_run',{'run_id':U,'policy_id':U,'entry_count':{'type':'integer','minimum':0},'calculation_manifest_sha256':SHA},'internal')
evt('commission.run_approved','M12','M14','commission_run',{'run_id':U,'policy_id':U,'approval_id':U,'ledger_manifest_sha256':SHA},'internal')
evt('commission.adjustment_recorded','M12','M14','commission_adjustment',{'adjustment_id':U,'original_entry_id':U,'refund_id':U,'original_recipient_id':nullable(U)},'internal')
evt('support.case_opened','M13','M10,M13','service_case',{'case_id':U,'customer_id':nullable(U),'category':enum('application','contract','access','research_question','billing','refund','complaint','technical','other'),'priority':enum('normal','high','urgent')},'customer_confidential')
evt('support.case_escalated','M13','M13','service_case',{'case_id':U,'target_queue':enum('analyst','finance','compliance','technical','service_supervisor'),'due_at':T},'customer_confidential')
evt('support.service_fulfilled','M13','M13','service_fulfillment',{'fulfillment_id':U,'case_id':U,'contract_service_id':U,'minutes_spent':SERVICE_MINUTES,'outcome':FULFILLMENT_OUTCOME},'customer_confidential','服務單位成本可引用的履約工時，不攜帶會談內容。')
evt('support.case_resolved','M13','M10','service_case',{'case_id':U,'customer_id':nullable(U),'resolution_record_id':U},'customer_confidential')
evt('finance.payment_confirmed','M14','M02,M10','payment',{'payment_id':U,'application_id':U,'invoice_id':nullable(U),'confirmed_at':T,'evidence_snapshot_id':U},'customer_confidential')
evt('finance.revenue_recognized','M14','M12','revenue_recognition',{'recognition_id':U,'contract_id':U,'contract_service_id':U,'policy_version':string(maxlen=80),'service_period_start':D,'service_period_end':D,'posted_journal_id':U},'internal')
evt('finance.refund_confirmed','M14','M02,M10,M12,M13','refund',{'refund_id':U,'contract_id':U,'original_payment_id':U,'allocation_snapshot_id':U,'confirmed_at':T},'customer_confidential')
evt('finance.accounting_export_acknowledged','M14','M14','accounting_export',{'export_id':U,'status':enum('accepted','partial','rejected'),'acknowledgement_id':U,'export_sha256':SHA},'internal')
evt('audit.legal_hold_changed','M14','M14','legal_hold',{'legal_hold_id':U,'state':enum('active','released'),'scope':enum('customer','contract','publication','commission_run','refund','record_set')},'internal')
evt('support.response_status_changed','M13','M13','service_response',{'response_id':U,'case_id':U,'state':enum('queued','accepted','sent','delivered','failed','unknown','cancelled','expired'),'receipt_id':nullable(U)},'customer_confidential')
evt('customer.profile_updated','M01','M03,M04','customer',{'customer_id':U,'changed_field_codes':arr(enum('display_name','contact_channel','identity_evidence','residency','beneficial_owner','website_registration'),1,6),'profile_evidence_ref':U},'customer_confidential','僅欄位代碼，不攜直接個資；必要時觸發重評。')
evt('customer.consent_changed','M01','M09,M10','customer',{'customer_id':U,'consent_id':U,'purpose':enum('privacy','electronic_signing','marketing','service_notification','aml_declaration','suitability_declaration'),'granted':B},'customer_confidential')
evt('research.candidate_superseded','M05','M06,M07','research_candidate',{'candidate_id':U,'replacement_candidate_id':U,'previous_artifact_sha256':SHA,'replacement_artifact_sha256':SHA},'research_confidential','舊review標記stale，不可自動覆寫或沿用簽章。')
evt('kyc.refresh_required','M03','M01,M02,M10','kyc_submission',{'customer_id':U,'submission_id':U,'refresh_case_id':U,'due_at':T},'customer_confidential')
evt('finance.payment_failed','M14','M10','payment',{'payment_id':U,'application_id':U,'customer_id':U,'retry_allowed':B,'customer_safe_reason_code':enum('payment_incomplete','payment_not_authorized','payment_provider_unavailable')},'customer_confidential')
evt('contract.service_ended','M02','M11,M10,M14','contract_service',{'contract_service_id':U,'contract_id':U,'customer_id':U,'ended_at':T},'customer_confidential','單一服務終止；M11需重新查全部付費服務，不能據此直接判定全部中斷。')
evt(audit_event,'M14','','audit_plan',{'audit_plan_id':U,'focus_id':nullable(U),'action':enum('create','approve','sample','seal','workpaper','finding','remediate','return','close','report')},purpose='UC-20 計畫稽核索引；事件只含識別碼與動作。')
evt('operations.recovery_recorded','M14','','provider_recovery',{
 'original_id':U,'kind':RECOVERY_KIND,'action':enum('query_original','handoff','propose_plan','approve_plan','close'),
 'state':enum('waiting','unknown','failed','succeeded','closed'),
 'responsible_role':nullable(enum('compliance_reviewer','delivery_operator','finance_checker')),'observed_at':T,
},'internal','UC-21 安全恢復查原與責任交接的最小必要索引；不含 provider key、憑證或原始 payload。')
evt('operations.security_incident_changed','M14','','security_incident',{
 'action':enum('assess','contain','preserve','approve','verify','lookup'),
},'internal','UC-21-D 資安事件動作索引，須經授權重查，不含調查證據或通知內容。')
evt('operations.privacy_request_changed','M14','','privacy_request',{
 'action':enum('receive','refresh','assess','approve','process','reply','lookup'),
 'status':enum('needs_supplement','ready','review','approved','processing','reply_ready','reply_pending','returned','responded'),
},'internal','UC-21-E 個資請求進度索引，不含原件、身分證據或回覆內容。')
evt('operations.vendor_governance_changed','M14','','vendor_engagement',{
 'action':enum('submit','approve','begin_exit','check_exit','escalate'),
 'status':enum('pending','review','approved','exiting','exited'),
},'internal','UC-21-F 供應商治理進度索引，不含條款、存取權限或退出證明。')
evt('operations.recovery_drill_changed','M14','','recovery_drill',{
 'action':enum('request','approve','return','run','verify'),
 'status':enum('review','returned','approved','verifying','failed','verified'),
},'internal','UC-21-G 隔離復原演練進度索引，不含備份內容或差異明細。')
evt(compliance_material_event,'M14','','compliance_material',{'compliance_material_id':U,'revision':POS,'revision_sha256':SHA,'action':enum('create','revise','submit','approve','return','withdraw','use'),'use_id':nullable(U)},purpose='UC-18 素材變動與合成使用證據索引；無外部觸達。')
evt(compliance_policy_event,'M14','','compliance_policy',{'compliance_policy_id':U,**policy_target,**material_target,'action':enum('propose','approve','return','supplement','activate'),'company_status':enum('TBD')},purpose='UC-18 制度演練證據；不授權正式顯示或啟用。')
evt(compliance_usage_event,'M14','','compliance_material',{'compliance_material_id':U,'case_id':nullable(U),'use_id':nullable(U),'target_id':nullable(U),'request_id':nullable(U),
 'action':enum('deviation_opened','takedown_requested','takedown_checked','takedown_verified','case_escalated','filing_recorded','use_checked','use_confirmed','deviation_closed')},
 purpose='UC-18 實際使用審查索引；只含識別碼，不代表已通知通路或已完成申報。')
evt(payable_event,'M14','','payable',{'status':payable_status,'voucher_version':payable_version,
    'acceptance_version':nullable(payable_version),'simulation_only':simulation_only},
    purpose='UC-15-C 合成應付變更索引，禁止正式過帳、計獎或出款。月結直接讀取應付現況。')
for kind,name in spending_kinds.items():
    evt(f'finance.{name}_changed','M14','',kind,{'action':string(maxlen=80),'status':string(maxlen=80),'simulation_only':simulation_only},
        purpose='UC-15-C／E 合成支出紀錄變更索引，不含金額、帳戶或證據。')
envelope={
 'event_id':U,'event_type':string(maxlen=160),'schema_version':{'type':'string','pattern':r'^\d+\.\d+\.\d+$'},'tenant_id':U,'producer':string(maxlen=80),'aggregate_type':string(maxlen=80),'aggregate_id':U,'aggregate_version':POS,'sequence_no':POS,'occurred_at':T,'emitted_at':T,'correlation_id':U,'causation_id':nullable(U),'idempotency_key':string(maxlen=160),'classification':enum('internal','customer_confidential','aml_restricted','research_confidential'),'payload_sha256':SHA}
# Schema-derived fixture helper: returns type-valid deterministic SYNTHETIC data, not business-valid approvals.
def sample(schema,key='value',depth=0):
 if depth>20: raise RuntimeError('schema recursion')
 if '$ref' in schema: return sample(S[schema['$ref'].split('/')[-1]],key,depth+1)
 if 'oneOf' in schema:return sample(schema['oneOf'][0],key,depth+1)
 if 'const' in schema:return schema['const']
 if 'enum' in schema:return schema['enum'][0]
 if 'anyOf' in schema:
  for branch in schema['anyOf']:
   if branch.get('type')=='null':return None
  return sample(schema['anyOf'][0],key,depth+1)
 typ=schema.get('type')
 if typ=='object':
  fields=schema.get('required',list(schema.get('properties',{})))
  if not fields and schema.get('minProperties',0): fields=list(schema['properties'])[:schema['minProperties']]
  data={k:sample(schema['properties'][k],k,depth+1) for k in fields}
  for condition in schema.get('allOf',[]):
   cond=condition.get('if',{}).get('properties',{})
   if all(data.get(k)==v.get('const') for k,v in cond.items()):
    for k in condition.get('then',{}).get('required',[]):data[k]=sample(schema['properties'][k],k,depth+1)
  return data
 if typ=='array':return [sample(schema['items'],key,depth+1) for _ in range(schema.get('minItems',0))]
 if typ=='boolean':return False
 if typ=='integer':return schema.get('minimum',1)
 if typ=='number':return schema.get('minimum',0)
 if typ=='null':return None
 if schema.get('format')=='uuid':return str(uuid.uuid5(uuid.NAMESPACE_URL,'longgood.synthetic.'+key))
 if schema.get('format')=='date-time':return '2026-12-22T00:00:00Z' if key in {'valid_until','expires_at','next_review_due_at','due_at','review_due_at','service_ends_at','service_period_end','first_contact_due_at','resolution_due_at','first_response_due_at'} else '2026-11-22T00:00:00Z'
 if schema.get('format')=='date':return '2026-11-22'
 if schema.get('format')=='uri':return 'https://example.invalid/synthetic/'+key
 if schema.get('format')=='email':return 'synthetic@example.invalid'
 pat=schema.get('pattern','')
 if pat=='^[a-f0-9]{64}$':return hashlib.sha256(('synthetic:'+key).encode()).hexdigest()
 if '0(?:' in pat and '1(?:' in pat:return '0.03'
 if pat=='^[A-Z]{3}$':return 'TWD'
 if '-?' in pat and '\\d{0,13}' in pat:return '100.000000'
 if pat==payable_amount['pattern']:return '100.00'
 if pat.startswith(r'^\*{2,}'):return '****0000'
 if pat=='^\\d{4}-\\d{2}$':return '2026-11'
 if pat.startswith('^"'):return '"1"'
 if schema.get('minLength')==21 and pat.startswith(r'^\d{4}-'):return '2026-11-01:2026-12-01'
 if schema.get('minLength',0)>len('synthetic'):return 'synthetic'.ljust(schema['minLength'],'x')
 return ('synthetic_'+key)[:schema.get('maxLength',500)]
import hashlib
registry=[]
for e in EV:
 fields={**envelope,'event_type':{'const':e['event_type'],'type':'string'},'schema_version':{'const':e['schema_version'],'type':'string'},'producer':{'const':e['producer'],'type':'string'},'aggregate_type':{'const':e['aggregate_type'],'type':'string'},'classification':{'const':e['classification'],'type':'string'},'payload':obj(e['payload_properties'], [k for k in e['payload_properties'] if k not in e['optional_fields']])}
 if e['event_type']==payable_event:
  fields['payload'].update({
      'if':{'properties':{'status':{'const':'draft'}}},
      'then':{'properties':{'acceptance_version':{'type':'null'}}},
      'else':{'properties':{'acceptance_version':{'type':'integer'}}},
  })
 fn=e['event_type']+'.v1.schema.json'
 sch={'$schema':'https://json-schema.org/draft/2020-12/schema','$id':'https://schemas.example.invalid/longgood/'+fn,'title':e['event_type'],**obj(fields),'description':e['purpose'] or 'LongGood內部已持久化事實；consumer不得直接相信事件即可越過自身授權與版本檢查。'}
 (ROOT/'events/schemas'/fn).write_text(json.dumps(sch,ensure_ascii=False,indent=2)+'\n')
 ex=sample(sch);ex['event_id']=str(uuid.uuid5(uuid.NAMESPACE_URL,e['event_type']))
 if e['optional_fields']:
  ex['payload']=sample(obj(e['payload_properties']))
 aggregate_keys={'member_portfolio_workspace':'contract_id','kyc_submission':'submission_id','suitability_assessment':'assessment_id','aml_case':'case_id','business_clearance':'clearance_id','research_candidate':'candidate_id','decision_case':'decision_case_id','maintenance_assignment':'assignment_id','commission_run':'run_id','commission_adjustment':'adjustment_id','service_case':'case_id','service_fulfillment':'fulfillment_id','revenue_recognition':'recognition_id','accounting_export':'export_id','service_response':'response_id','provider_recovery':'original_id'}
 aggregate_key=aggregate_keys.get(e['aggregate_type'],e['aggregate_type']+'_id')
 if aggregate_key in ex['payload']:ex['aggregate_id']=ex['payload'][aggregate_key]
 ex['idempotency_key']=e['event_type']+':synthetic-1'
 ex['payload_sha256']=hashlib.sha256(json.dumps(ex['payload'],sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
 (ROOT/'events/examples'/(e['event_type']+'.v1.json')).write_text(json.dumps(ex,ensure_ascii=False,indent=2)+'\n')
 registry.append({k:e[k] for k in ['event_type','schema_version','producer','consumers','aggregate_type','classification','purpose']}|{'schema':'schemas/'+fn,'example':'examples/'+e['event_type']+'.v1.json','ordering_key':'tenant_id:aggregate_type:aggregate_id','delivery_semantics':'at_least_once','dedup_key':'consumer:tenant_id:event_id'})
(ROOT/'events/registry.json').write_text(json.dumps(registry,ensure_ascii=False,indent=2)+'\n')
fixtures={r['operation_id']:{'module':r['module'],'request':sample(S[r['request']]) if r['request'] else None,'response_status':r['status'],'response':sample(S[r['response']])} for r in OPS}
# Keep the five synthetic snapshots on one original, including the prior draft at verification.
draft = fixtures['create_payable']['response']
voucher = draft['voucher']
draft['payable_id'] = str(uuid.uuid5(uuid.UUID(voucher['tenant_id']), 'm14.payable:'+voucher['voucher_id']))
voucher['gross']['amount'] = voucher['untaxed_amount'] = '100.00'
voucher.update(tax_amount='0.00',budget_cleared=True,account_verified=True)
acceptance = sample(S['PayableAcceptance'])
trial = sample(S['PayableTrialPolicy'])
trial['ceiling'] = voucher['gross']
trial['tax_rate'] = '0'
history = [{key:draft[key] for key in payable_review}]
verified = dict(draft,status='verified',version=2,acceptance=acceptance,previous_reviews=history)
submitted = dict(verified,status='submitted',version=3,submitted_by=draft['created_by'],policy=trial)
approved = dict(submitted,status='approved',version=4,approved_by=sample(U,'approved_by'))
fixtures['verify_payable']['response'] = verified
fixtures['submit_payable']['response'] = submitted
fixtures['approve_payable']['response'] = fixtures['get_payable']['response'] = approved
(ROOT/'mocks/fixtures.json').write_text(json.dumps(fixtures,ensure_ascii=False,indent=2)+'\n')
print('events',len(registry),'fixtures',len(fixtures))
