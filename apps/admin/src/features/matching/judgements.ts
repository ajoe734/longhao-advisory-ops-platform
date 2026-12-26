// No imports. The matching screens import each other and need these labels while they load.
export const judgementLabels = {
  explain: "可解釋", request_correction: "需客戶更正原答案", confirm_no_match: "確認無可提供方案",
  report_source_failure: "資料傳輸失敗，不是無匹配", propose_rule_review: "提出產品或規則檢討",
  propose_service_handling: "既有服務處理建議",
};
export const handlingLabels = {
  continue: "續行原服務", restrict_new_advice: "限縮新建議", contract_adjustment: "建議契約調整",
};
export type JudgementAction = keyof typeof judgementLabels;
export type Handling = keyof typeof handlingLabels;
export interface Judgement { action: JudgementAction; reason: string; contract_id?: string; handling?: Handling }
