// Hosted Windows Edge UI operations collector for UX4-UAT-DEV-9 (remaining 89 product items).
// Integrates draft KPI logic from UX4-UAT.patch (8d5a4cbf) into this single unified entrypoint.
// Pure helpers are exported for offline node:test on Linux without Playwright.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { mkdtempSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";

import {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  assertInViewport,
  ensureVisibleInViewport,
  findUnexpected4xx,
  matchAuth,
  normalizeText,
  parseCliArgs,
  projectResponse,
  readDefinitionList,
  readStreamSha256,
  resolveRef,
  sanitizeHttpPath,
  selectExecutionPlan,
} from "../ux4-uat-operations-windows/operations.mjs";

export {
  EXPECTED_PRODUCT_SHA,
  EXPECTED_TOOL_SHA,
  EXPECTED_UAT_PR,
  ProductDefectError,
  assertInViewport,
  ensureVisibleInViewport,
  findUnexpected4xx,
  matchAuth,
  normalizeText,
  parseCliArgs,
  readDefinitionList,
  readStreamSha256,
  resolveRef,
  sanitizeHttpPath,
  selectExecutionPlan,
};

export const SCHEMA = "UX4-UAT-Remaining-Windows/1";
export const MATRIX_BASE = "aac0ca10cd5289f4028e986dd6cdf77168df2b08";
export const KNOWN_PRODUCT_FAILURES_AT_M = Object.freeze([
  "UC-01.return",
  "UC-02.return",
  "UC-06.entry",
  "UC-06.recovered",
  "UC-08.recovered",
  "F13",
]);

export const SEVEN_SCREEN_STATES = Object.freeze(["正常", "空清單", "載入中", "權限不足", "例外", "結果未知", "恢復"]);
export const SCREEN_STATE_COVERAGE = Object.freeze({
  "F02": {
    "verified": {
      "正常": {
        "checks": [
          "F02_visible",
          "F02_v1_digest",
          "F02_v2_digest",
          "F02_pending_product",
          "F02_approved"
        ],
        "summary": "兩版型錄快照、待產品核對與三方依序核准上架"
      },
      "例外": {
        "checks": [
          "F02_quarantined",
          "F02_quarantined_state"
        ],
        "summary": "異常來源快照顯示來源／績效隔離且無上架按鈕"
      },
      "恢復": {
        "checks": [
          "F02_paused",
          "F02_listing_paused"
        ],
        "summary": "核准後暫停上架，不回退舊版"
      }
    },
    "unverified": {
      "空清單": "合成環境預置兩筆型錄快照，未提供清空後空清單狀態",
      "載入中": "未於受控 Windows Edge 凍結網路觀測載入中過渡文字",
      "權限不足": "未切換無型錄權限角色驗證拒讀畫面",
      "結果未知": "型錄審查為同步模擬寫入，未觸發外部結果未知"
    }
  },
  "F04": {
    "verified": {
      "正常": {
        "checks": [
          "F04_visible",
          "F04_event_visible",
          "F04_assigned",
          "F04_review"
        ],
        "summary": "決策來源、補證與指派研究覆核"
      },
      "例外": {
        "checks": [
          "F04_source",
          "F04_cannot_take"
        ],
        "summary": "異雜湊衝突隔離且不可接手"
      },
      "恢復": {
        "checks": [
          "F04_received_once",
          "F04_history"
        ],
        "summary": "補證案重啟、補件並留存歷史"
      }
    },
    "unverified": {
      "空清單": "合成環境含預置衝突／退件決策，未驗空佇列",
      "載入中": "未於實機凍結網路觀測載入中過渡狀態",
      "權限不足": "未切換非研究角色驗證拒讀畫面",
      "結果未知": "決策案件為內部狀態機，無外部逾時未知結果"
    }
  },
  "F06": {
    "verified": {
      "正常": {
        "checks": [
          "F06_visible",
          "F06_consent",
          "F06_claimed"
        ],
        "summary": "業務檢視同意證據並接手所派商機"
      }
    },
    "unverified": {
      "空清單": "合成環境預置商機，未驗空清單畫面",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未另切換無 CRM 權限角色驗拒讀（亦未於目前條件驗雙業務互隔離）",
      "例外": "未於本畫面注入重複抑制／撤回同意例外",
      "結果未知": "商機接手為同步 API，無外部結果未知狀態",
      "恢復": "未於本畫面觸發錯誤後重試恢復"
    }
  },
  "F07": {
    "verified": {
      "正常": {
        "checks": [
          "F07_visible",
          "F07_cohort",
          "F07_sample"
        ],
        "summary": "切換來源／規則版本檢視成熟 cohort 樣本與分母"
      }
    },
    "unverified": {
      "空清單": "未切至無樣本來源驗證空清單畫面",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未於本畫面切換無績效權限角色驗證拒讀",
      "例外": "合成環境缺雙版成熟分母比較與分母不足顯示測試",
      "結果未知": "績效查詢為唯讀聚合，無外部結果未知狀態",
      "恢復": "未於本畫面觸發載入失敗後重試恢復"
    }
  },
  "F08": {
    "verified": {
      "正常": {
        "checks": [
          "F08_visible",
          "F08_trace_recognition_run",
          "F08_trace_amounts",
          "F08_revenue_visible"
        ],
        "summary": "對帳原款扣費與入帳認列批次查詢"
      },
      "例外": {
        "checks": [
          "uc15_original_source"
        ],
        "summary": "未配對 1200 TWD 差異獨立列示"
      },
      "恢復": {
        "checks": [
          "uc15_returned_recorded",
          "uc15_returned_evidence"
        ],
        "summary": "覆核員採認時差並重讀同差異證據"
      }
    },
    "unverified": {
      "空清單": "合成環境含預置對帳差異，未驗空清單畫面",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未於本項切換非財會角色驗證拒讀（另見 UC-15.entry 財務讀契約 403）",
      "結果未知": "對帳覆核為同步命令，無外部結果未知狀態"
    }
  },
  "F09": {
    "verified": {
      "正常": {
        "checks": [
          "F09_sales_plan_visible",
          "F09_capacity"
        ],
        "summary": "模型月費 1200.00 TWD 與容量 10 個模型"
      },
      "權限不足": {
        "checks": [
          "F09_sales_queue_denied",
          "F09_sales_cannot_order",
          "F09_no_price_edit_input"
        ],
        "summary": "業務無申辦佇列權限、無下單鈕且無改價輸入欄"
      },
      "例外": {
        "checks": [
          "F09_no_disabled_purchase"
        ],
        "summary": "未核定停用方案無購買按鈕"
      }
    },
    "unverified": {
      "空清單": "合成目錄含有效與停用方案，未驗空清單狀態",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "結果未知": "方案目錄為唯讀查詢，無外部結果未知狀態",
      "恢復": "未於本畫面觸發錯誤後重試恢復"
    }
  },
  "F11": {
    "verified": {
      "正常": {
        "checks": [
          "F11_visible",
          "F11_delivered_id",
          "F11_delivered",
          "F11_accepted_id",
          "F11_accepted",
          "F11_receipt",
          "F11_entitlement"
        ],
        "summary": "分別檢視已送達與已受理原件、回執及權益快照"
      },
      "結果未知": {
        "checks": [
          "F11_unknown_id",
          "F11_unknown",
          "F11_unknown_notice"
        ],
        "summary": "結果未知原件顯示僅查詢不重送提示"
      },
      "恢復": {
        "checks": [
          "F11_replacement_id",
          "F11_correction",
          "F11_publication",
          "F11_publication_state",
          "F11_withdrawn_publication",
          "F11_withdrawn_state"
        ],
        "summary": "更正連結與原發布的已更正狀態，另一筆發布的撤回狀態（兩者互斥，同筆未驗）"
      }
    },
    "unverified": {
      "空清單": "合成環境含預置交付列，未驗空清單畫面",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未於本項切換非授權角色驗拒讀（另見 X7）",
      "例外": "未於本項單獨檢視 expired/failed 失敗交付列"
    }
  },
  "F12": {
    "verified": {
      "正常": {
        "checks": [
          "F12_contract_visible",
          "F12_portfolio_visible",
          "F12_history",
          "F12_withdraw"
        ],
        "summary": "顧問與乙檢視親帶契約、投組、授權履歷與撤回鈕"
      },
      "空清單": {
        "checks": [
          "F12_member_a_isolated",
          "F12_member_a_no_b_contract"
        ],
        "summary": "會員甲看到「目前沒有可檢視的親帶契約」且無乙契約"
      },
      "權限不足": {
        "checks": [
          "F12_member_a_no_b_contract"
        ],
        "summary": "會員甲不可見會員乙之專屬投組契約"
      },
      "結果未知": {
        "checks": [
          "F12_member_report_visible"
        ],
        "summary": "回報區明確顯示「執行狀態未知」區別採納與成交"
      }
    },
    "unverified": {
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "例外": "未於本項觸發授權政策過期或錯誤碼（撤權見 X2）",
      "恢復": "未於本項觸發讀取失敗後重試恢復"
    }
  },
  "F13": {
    "verified": {
      "正常": {
        "checks": [
          "F13_visible",
          "F13_contract",
          "F13_sources"
        ],
        "summary": "搜尋合成客戶甲並展開六來源安全摘要"
      },
      "權限不足": {
        "checks": [
          "F13_cross_customer_denied",
          "F13_no_residual"
        ],
        "summary": "會員乙跨戶讀取顯示無權限且無殘留資料"
      }
    },
    "unverified": {
      "空清單": "合成環境含客戶甲與六來源資料，未驗無結果搜尋",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "例外": "F13 目前於固定 M=7253c900 保留已知產品缺陷 UX4-PROFILE（訊號 #710 15/14；DEV-10 18/17）",
      "結果未知": "Customer 360 為內部唯讀彙總，無外部結果未知狀態",
      "恢復": "未於本項觸發來源異常後重試恢復"
    }
  },
  "F14": {
    "verified": {
      "正常": {
        "checks": [
          "F14_visible",
          "F14_inbound_visible",
          "F14_response_draft"
        ],
        "summary": "切換顧問與行政佇列、附加來訊並建立回覆草稿"
      },
      "例外": {
        "checks": [
          "F14_internal_note_separated",
          "F14_timeline_internal_separated",
          "F14_handoff_visible"
        ],
        "summary": "內部筆記與對客時間軸隔離，投訴移交獨立處理"
      }
    },
    "unverified": {
      "空清單": "合成環境預置客服案與申訴案，未驗空佇列",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未切換無客服權限角色驗拒讀",
      "結果未知": "未觸發外寄訊息結果未知（不實際對客寄送）",
      "恢復": "未於本項觸發錯誤後重試恢復"
    }
  },
  "F16": {
    "verified": {
      "正常": {
        "checks": [
          "aml_restricted_heading",
          "F16_payment",
          "F16_supervisor_case"
        ],
        "summary": "專責與主管依原付款查閱同版 AML 受限案"
      },
      "權限不足": {
        "checks": [
          "sales_neutral_panel",
          "F16_no_attachments"
        ],
        "summary": "業務僅見申請檢核狀態中性面板且無附件連結"
      }
    },
    "unverified": {
      "空清單": "合成環境已執行轉介，未驗空清單狀態",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "例外": "未於本畫面單獨注入讀取失敗錯誤狀態（亦未驗名單命中）",
      "結果未知": "AML 案件查詢為內部受限 API，無外部結果未知狀態",
      "恢復": "未於本畫面觸發錯誤後重試恢復"
    }
  },
  "F17": {
    "verified": {
      "正常": {
        "checks": [
          "F17_policy_heading",
          "F17_dedicated_member_portfolio"
        ],
        "summary": "已核定之親帶服務閘門維持允許顯示與啟用"
      },
      "例外": {
        "checks": [
          "F17_policy_tbd",
          "F17_reviewed_policy",
          "F17_maker",
          "F17_checker"
        ],
        "summary": "送審中／退回制度顯示公司核定 TBD 並關閉顯示與啟用"
      }
    },
    "unverified": {
      "空清單": "合成環境含預置素材與制度版次，未驗空清單",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未於本項切換非合規角色驗拒讀（見 UC-18.exception）",
      "結果未知": "制度與素材覆核為同步命令，無外部結果未知狀態",
      "恢復": "未於本項驗證退修後重新核定開放閘門"
    }
  },
  "F18": {
    "verified": {
      "正常": {
        "checks": [
          "audit_plans_heading",
          "F18_event",
          "F18_evidence_pack",
          "F18_paper",
          "F18_report",
          "F18_reviewed_report"
        ],
        "summary": "內稽與複查員查閱抽樣原證據、證據包、底稿與董事會報告"
      },
      "權限不足": {
        "checks": [
          "F18_owner_cannot_close"
        ],
        "summary": "受查責任人畫面無「提交獨立複查」按鈕"
      },
      "恢復": {
        "checks": [
          "F18_remediation_actor",
          "F18_close_review_actor",
          "F18_owner_sees_closed_finding"
        ],
        "summary": "驗證補正與複查結案 actor_id 相異且受查人可見已結案"
      }
    },
    "unverified": {
      "空清單": "合成環境含預置稽核計畫與缺失，未驗空工作區",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "例外": "未於本項注入讀取失敗或逾時錯誤",
      "結果未知": "稽核證據包為內部封存，無外部結果未知狀態"
    }
  },
  "F19": {
    "verified": {
      "正常": {
        "checks": [
          "F19_visible",
          "F19_person",
          "F19_approved",
          "F19_change"
        ],
        "summary": "人資檢視人員版次與已核准交易申報紀錄"
      }
    },
    "unverified": {
      "空清單": "合成環境含預置人員清單，未驗空清單狀態",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "權限不足": "未於本項切換非授權角色驗拒讀",
      "例外": "利衝拒簽於 UC-19.exception 驗證；F19 本項未單獨注入資格過期錯誤狀態",
      "結果未知": "人員異動為同步命令，無外部結果未知狀態",
      "恢復": "迴避改派與資格期效果於 UC-19.return 及 F19 驗證（缺 dev10 夾具時退回 not_run）"
    }
  },
  "F21": {
    "verified": {
      "正常": {
        "checks": [
          "snapshot",
          "metric",
          "source version",
          "denominator",
          "drill heading",
          "kpi_bound_source_visible",
          "destination heading",
          "source route",
          "return to F21",
          "F21_midnight_before_snapshot",
          "F21_midnight_before_total",
          "F21_midnight_after_snapshot",
          "F21_midnight_after_total"
        ],
        "summary": "套用期間、下鑽回跳並切換台北午夜前後期間"
      },
      "權限不足": {
        "checks": [
          "f21_denied_visible",
          "no metrics or records after denial"
        ],
        "summary": "合規覆核員遭拒讀且零指標與明細殘留"
      },
      "例外": {
        "checks": [
          "F21_unavailable_metric",
          "F21_unavailable_completeness"
        ],
        "summary": "缺值指標顯示「不可計算」而非 0"
      }
    },
    "unverified": {
      "空清單": "未於本項查詢無任何來源紀錄之空白日期區間",
      "載入中": "未於實機凍結網路觀測載入中狀態",
      "結果未知": "KPI 為唯讀查詢，無外部結果未知狀態",
      "恢復": "未於本項觸發 API 失敗後重試恢復"
    }
  }
});
export function buildScreenStateCoverage(itemId, status, assertions) {
  const spec = SCREEN_STATE_COVERAGE[itemId];
  if (!spec) return null;
  const passingDom = new Set(
    (assertions || [])
      .filter(a => a && a.kind === "dom" && a.passed === true)
      .map(a => String(a.check)),
  );
  const verified = {};
  const unverified = {};
  for (const st of SEVEN_SCREEN_STATES) {
    if (Object.hasOwn(spec.verified, st)) {
      const meta = spec.verified[st];
      if (status === "passed" || meta.checks.every(chk => passingDom.has(chk))) {
        verified[st] = String(meta.summary);
      } else {
        unverified[st] = `本輪項目狀態為 ${status}，未完成該狀態斷言`;
      }
    } else {
      unverified[st] = String(spec.unverified[st]);
    }
  }
  return { verified, unverified, not_claimed_full: Object.keys(unverified).length > 0 };
}

const WRITE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
export const SECOND_TENANT_ID = "5e74a901-8c2b-5d3e-9a14-2b4f7c8e9012";
export const SECOND_TENANT_KEY = "tenant-2-aml-officer";
const SECOND_TENANT_IDENTITY_RE = /^tenant-(?:[2-9]|[1-9]\d+)(?:-[a-z][a-z0-9-]{0,40})?$/;
const AUTH_SYNTHETIC_ROLE_RE = /^Bearer synthetic-([a-z][a-z0-9-]{0,63})$/;
const VALID_SYNTHETIC_ROLES = new Set([
  "accounting-adapter", "aml-adapter", "aml-officer", "aml-officer-2", "aml-supervisor",
  "analyst", "analyst-2", "analyst-reviewer", "analyst-signer",
  "audit-finance-owner", "audit-reviewer", "audit-service-owner",
  "cms-operator", "cms-supervisor", "commission-approver", "commission-operator",
  "company-acceptor", "compliance-reviewer", "compliance-supervisor",
  "contract-operator", "contract-supervisor", "delivery-operator", "delivery-supervisor",
  "entitlement-service", "finance-checker", "finance-operator",
  "hr-maker-checker", "hr-operator", "hr-supervisor", "internal-auditor", "kyc-reviewer",
  "legendflow-adapter", "marketing", "member-a", "member-b",
  "member-portfolio-advisor", "member-portfolio-advisor-2", "member-portfolio-supervisor",
  "ownership-service", "pantheon-adapter", "payment-adapter", "payroll-adapter", "payroll-operator",
  "platform-admin", "product-operator", "refund-service", "research-intake-service",
  "research-supervisor", "sales", "sales-2", "sales-supervisor", "sales-supervisor-2",
  "servant-adapter", "service-agent", "service-agent-2", "service-messaging-adapter",
  "service-response-service", "service-supervisor", "signature-adapter",
  "suitability-authorizer", "suitability-reviewer", "worker",
]);
const HEX40 = /^[0-9a-f]{40}$/;
const HEX64 = /^[0-9a-f]{64}$/;
const UUID_RE = /^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/;
function isVersionKey(key) {
  return key === "version" || key.endsWith("_version") || key.endsWith("_version_number");
}

function escapeRegExp(value) {
  return String(value).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function hasVersionToken(text, token) {
  if (typeof text !== "string" || typeof token !== "string" || !token.trim()) return false;
  const re = new RegExp(`(?<![A-Za-z0-9])${escapeRegExp(token.trim())}(?![A-Za-z0-9_.-])`);
  return re.test(text);
}

export function hasVersionEqualsEntityCollision(originalIds) {
  if (!originalIds || typeof originalIds !== "object") return null;
  const entityValues = new Set();
  for (const [k, v] of Object.entries(originalIds)) {
    if (isVersionKey(k) || k.endsWith("_sha256") || k === "period" || k === "dates" || k === "state_notes" || k === "records") continue;
    if (typeof v === "string" && v.trim()) entityValues.add(v.trim());
    else if (Array.isArray(v)) {
      for (const el of v) {
        if (typeof el === "string" && el.trim()) entityValues.add(el.trim());
      }
    }
  }
  for (const [k, v] of Object.entries(originalIds)) {
    if (!isVersionKey(k)) continue;
    if (typeof v === "string" && entityValues.has(v.trim())) {
      return `${k}==${v}`;
    }
  }
  return null;
}

function canonicalJsonString(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonicalJsonString).join(",") + "]";
  const keys = Object.keys(value).sort();
  return "{" + keys.map(k => JSON.stringify(k) + ":" + canonicalJsonString(value[k])).join(",") + "}";
}

function canonicalJsonSha256(value) {
  return sha256Hex(Buffer.from(canonicalJsonString(value), "utf8"));
}

export function findUnexpectedHttpErrors(httpResponses) {
  return (httpResponses || []).filter(resp => {
    const status = resp?.status;
    if (typeof status !== "number") return true;
    if (status >= 500) return true;
    if (status >= 400 && status < 500 && resp?.expected !== true) return true;
    return false;
  });
}

export function finalizeItemOutcome(item, { explicitlyNotRun = false } = {}) {
  const unexpected = findUnexpectedHttpErrors(item.http_responses);
  if (unexpected.length) {
    const first = unexpected[0];
    const msg = `Unexpected HTTP error response: ${first.method} ${first.path} -> ${first.status}`;
    item.assertions = item.assertions || [];
    item.assertions.push({
      check: "no_unexpected_http_errors",
      kind: "http",
      passed: false,
      expected: "no 5xx or unexpected 4xx",
      actual: msg,
    });
    item.status = "failed";
    item.first_failure_assertion = msg;
    if (first.status >= 500) {
      item.defect_classification = "product";
      item.product_card = item.product_card || "UX4-UAT-HTTP-5XX";
    } else {
      item.defect_classification = item.defect_classification || "operation";
    }
    return { failed: true, error: msg };
  }
  const failedAssertions = (item.assertions || []).filter(a => a?.passed === false);
  if (failedAssertions.length) {
    const first = failedAssertions[0];
    const msg = item.first_failure_assertion
      || `Assertion failed [${first.check}]: expected=${JSON.stringify(first.expected)} actual=${JSON.stringify(first.actual)}`;
    item.status = "failed";
    item.first_failure_assertion = msg;
    item.defect_classification = item.defect_classification || "operation";
    return { failed: true, error: msg };
  }
  if (explicitlyNotRun) {
    item.status = "not_run";
    return { failed: false };
  }
  const collision = hasVersionEqualsEntityCollision(item.original_ids);
  assert.ok(!collision, `version equals entity ID: ${collision}`);
  item.status = "passed";
  return { failed: false };
}

function resolveAuditPlanId(audit) {
  const planId = typeof audit === "string" ? audit : (audit?.plan_id ?? audit?.id ?? null);
  assert.ok(typeof planId === "string" && UUID_RE.test(planId), `expected real audit plan UUID, got ${String(planId)}`);
  return planId;
}

const matrix = JSON.parse(
  readFileSync(new URL("../../tests/e2e/ux4_uat/windows/manual_matrix.json", import.meta.url), "utf8"),
);
const STATES = ["entry", "normal", "exception", "return", "recovered"];
const KPI_IDS = Object.keys(matrix).filter(key => key.startsWith("KPI-"));
const INTERACTION_IDS = ["keyboard", "forms", "handoff", "receipts", "midnight"];
const FLOW_IDS = ["flow-model", "flow-standard", "flow-private", "flow-sales", "flow-control"];
const SCREEN_IDS = Array.from({ length: 21 }, (_, i) => `F${String(i + 1).padStart(2, "0")}`);
const CROSS_IDS = Array.from({ length: 10 }, (_, i) => `X${i + 1}`);
const UC15_21_IDS = Array.from({ length: 7 }, (_, i) =>
  STATES.map(state => `UC-${i + 15}.${state}`),
).flat();

assert.equal(KPI_IDS.length, 13, "expected 13 KPI items");

export const SCOPES = Object.freeze({
  kpi: Object.freeze([...KPI_IDS]),
  interactions: Object.freeze([...INTERACTION_IDS]),
  flows: Object.freeze([...FLOW_IDS]),
  screens: Object.freeze([...SCREEN_IDS]),
  cross: Object.freeze([...CROSS_IDS]),
  "uc15-uc21": Object.freeze([...UC15_21_IDS]),
  "remaining-all": Object.freeze([
    ...KPI_IDS,
    ...INTERACTION_IDS,
    ...FLOW_IDS,
    ...SCREEN_IDS,
    ...CROSS_IDS,
    ...UC15_21_IDS,
  ]),
});
assert.equal(SCOPES["remaining-all"].length, 89, "expected 89 remaining product items");

// Non-polluting deterministic execution order:
// 1) Read-only KPI (13) + midnight + non-destructive flows + screens + non-destructive cross cases + interactions
// 2) UC-21 recovery (entry/normal/exception) -> F20 -> UC-21.recovered (BEFORE any non-recovery POST triggers world.tick())
// 3) UC-15 reconciliation (UC-15.return performs POST /resolution)
// 4) UC-16 refund lifecycle -> UC-21.return (inspects finance.pending) -> F15 -> X8
// 5) UC-18 compliance (return before normal)
// 6) UC-20 audit -> F18
// 7) UC-19 people -> F19
// 8) UC-17 AML referral & clearance (AFTER all delivery checks!) -> F16 -> flow-control -> X9
// 9) X10 (S01 v2 rule draft/sim/approve, then both batches on the synthetic M10 clock)
// 10) flow-private (BEFORE X2 revokes member-b authorization!) -> X2
// 11) F17 after all operations requiring both synthetic company grants
// 12) X6 (VERY LAST: live compliance grant revocation during lookup)
export const EXECUTION_ORDER = Object.freeze([
  ...KPI_IDS,
  "midnight",
  "UC-21.entry", "UC-21.normal", "UC-21.exception", "F20", "UC-21.recovered",
  "flow-model",
  "flow-standard",
  "flow-sales",
  "F01", "F02", "F03", "F04", "X5", "F05", "F06", "F07", "F09", "F10", "F11", "F12", "F13", "F14", "F21",
  "X1", "X3", "X4", "X7",
  "forms",
  "handoff",
  "receipts",
  "keyboard",
  "UC-15.entry", "UC-15.normal", "UC-15.exception", "UC-15.return", "UC-15.recovered", "F08",
  "UC-16.entry", "UC-16.normal", "UC-16.exception", "UC-16.return", "UC-21.return", "UC-16.recovered", "F15", "X8",
  "UC-18.entry", "UC-18.return", "UC-18.exception", "UC-18.normal", "UC-18.recovered",
  "UC-20.entry", "UC-20.normal", "UC-20.exception", "UC-20.return", "UC-20.recovered", "F18",
  "UC-19.entry", "UC-19.normal", "UC-19.exception", "UC-19.return", "UC-19.recovered", "F19",
  "UC-17.entry", "UC-17.normal", "UC-17.exception", "UC-17.return", "UC-17.recovered", "F16", "flow-control", "X9",
  "X10",
  "flow-private",
  "X2",
  "F17",
  "X6",
]);
assert.equal(EXECUTION_ORDER.length, 89, "EXECUTION_ORDER must have 89 items");
assert.equal(new Set(EXECUTION_ORDER).size, 89, "EXECUTION_ORDER must have no duplicates");

// ---------------------------------------------------------------------------
// Pure KPI helpers (integrated from UX4-UAT.patch draft 8d5a4cbf)
// ---------------------------------------------------------------------------
const metricsPath = "/api/v1/analytics/metrics";
const funnelPath = "/api/v1/crm/funnel-metrics";
const zone = "Asia/Taipei";
const dateFmt = new Intl.DateTimeFormat("sv-SE", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit" });
const clockFmt = new Intl.DateTimeFormat("zh-TW", { timeZone: zone, dateStyle: "short", timeStyle: "medium" });
const kpiLabels = {
  unavailable: "不可計算", partial: "含未完成樣本", complete: "完整", segmented: "依分層呈現",
  pending: "待結果", observed: "已納入", excluded: "已排除", diagnostic: "來源觀測",
};

export function filtersAt(asOf) {
  const ts = Date.parse(asOf);
  assert.ok(Number.isFinite(ts), "invalid snapshot time");
  const day = 86400000;
  return { period_start: dateFmt.format(ts - 2 * day), period_end: dateFmt.format(ts + 2 * day), mode: "module_data" };
}

export function amount(raw, unit) {
  if (raw == null) return "—";
  assert.ok(typeof raw === "string" && /^-?\d+(\.\d+)?$/.test(raw), "invalid amount");
  const n = Number(raw);
  if (unit === "ratio") return n.toLocaleString("zh-TW", { style: "percent", maximumFractionDigits: 2 });
  return n.toLocaleString("zh-TW", { maximumFractionDigits: 6 }) +
    (unit === "minutes" ? " 分鐘" : unit === "TWD" ? " 元" : "");
}

export function validatePage(overview, metric, group, detail, offset) {
  assert.equal(detail.mode, "module_data");
  assert.equal(detail.metric, metric.id);
  assert.deepEqual(detail.period, overview.period);
  assert.equal(detail.metric_version, overview.metric_version);
  assert.equal(detail.source_version, metric.source_version);
  assert.ok(Number.isSafeInteger(detail.total) && detail.total >= offset);
  const next = offset + detail.records.length;
  assert.ok(next <= detail.total && (next > offset || detail.total === 0), "inconsistent page length");
  assert.equal(detail.next_offset, next < detail.total ? next : null);
  for (const record of detail.records) {
    assert.ok(record.id && record.sources.length, "missing source record");
    assert.equal(record.group, group?.key ?? null);
    const day = dateFmt.format(new Date(record.at));
    assert.ok(day >= detail.period.start && day < detail.period.end, "record outside reporting period");
    for (const ref of [record, ...record.sources]) {
      assert.ok(Date.parse(ref.at) <= Date.parse(detail.period.as_of), "future record");
    }
    for (const source of record.sources) {
      assert.ok(source.id && source.version && source.module && source.resource, "missing source metadata");
    }
  }
}

export function validateTotals(summary, records) {
  assert.equal(new Set(records.map(r => r.id)).size, records.length, "duplicate sample across pages");
  assert.equal(summary.observations, records.length, "incomplete cohort");
  assert.equal(summary.pending, records.filter(r => r.state === "pending").length);
  if (summary.state === "unavailable" || summary.state === "segmented") {
    assert.equal(summary.value, null, "missing result converted to a number");
    assert.equal(summary.numerator, null);
    assert.ok(summary.denominator === null || summary.denominator === "0");
    return;
  }
  for (const field of ["numerator", "denominator"]) {
    assert.ok(summary[field] != null && records.every(r => r[field] != null));
    const sum = records.reduce((n, r) => n + Number(r[field]), 0);
    assert.ok(Math.abs(Number(summary[field]) - sum) <= (records.length + 1) / 1e6, "invalid " + field);
  }
  assert.ok(Number(summary.denominator) > 0 && summary.value != null);
  assert.ok(Math.abs(Number(summary.numerator) / Number(summary.denominator) - Number(summary.value)) <= 1e-6);
}

export function validateDelivery(records, fixture, messages) {
  const { model, private: other, recovery } = fixture;
  const rows = id => records.filter(r => r.sources.some(s => s.resource === "delivery" && s.id === id));
  assert.equal(rows(model.delivery).length, 1);
  const [row] = rows(model.delivery);
  assert.equal(row.numerator, "1");
  assert.deepEqual(row.sources.map(s => s.resource), [
    "audience_recipient", "delivery_entitlement_check", "delivery", "delivery_attempt", "delivery_receipt",
  ]);
  assert.equal(row.sources.at(-1).id, model.receipt);
  assert.equal(records.flatMap(r => r.sources).filter(s => s.id === model.receipt).length, 1);
  assert.ok(records.every(r => r.denominator === "1"));
  assert.ok(recovery.unknown.length > 0);
  for (const id of [other.delivery, ...recovery.unknown]) {
    assert.equal(rows(id).length, 1);
    assert.equal(rows(id)[0].numerator, "0");
    assert.equal(rows(id)[0].state, "pending");
  }
  const delivered = messages.filter(m => m.id === model.delivery);
  assert.equal(delivered.length, 1);
  const receipts = delivered[0].receipts.filter(r => r.event_id === model.receipt_event);
  assert.equal(receipts.length, 1, "replayed receipt counted twice");
  assert.equal(receipts[0].id, model.receipt);
  assert.equal(receipts[0].applied, true);
}

export function linkTarget(source) {
  const id = source.id;
  assert.ok(/^[A-Za-z0-9_-]+$/.test(id), "invalid linked id");
  const target = {
    delivery: ["/deliveries", "通路交付", "/deliveries"],
    settlement_import: ["/finance/reconciliation", "財務對帳", "/finance/reconciliation-items"],
    refund_request: ["/finance/refunds/" + id, "退款核決", "/finance/refunds/" + id + "/impact"],
    opportunity: ["/crm/opportunities/" + id, "業務機會", "/crm/opportunities/" + id],
    service_case: ["/support/" + id, "客服一案到底", "/service-cases/" + id],
  }[source.resource];
  assert.ok(target && target[0] === source.link, "unexpected source route");
  return target;
}

// ---------------------------------------------------------------------------
// Pure midnight / revenue / validation helpers
// ---------------------------------------------------------------------------
const parseMoney = value => {
  assert.match(String(value).trim(), /^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/);
  return Number(String(value).trim().replaceAll(",", ""));
};

export function parseMidnightPeriod(snapshot, total, lines, times, payments) {
  const match = normalizeText(snapshot).match(
    /^(\d{4}-\d\d-\d\d) 至 (\d{4}-\d\d-\d\d)（不含） · (Asia\/Taipei) · 快照 /,
  );
  assert.ok(match, `unexpected snapshot header: ${snapshot}`);
  const [, start, end, tz] = match;
  const rows = lines.map(normalizeText).filter(line => line.startsWith("實收 ")).map(line => {
    const [prefix, source, timeStr] = line.split(" · ");
    const pMatch = prefix.match(/^實收 (線上訂閱|標準會員|親帶會員) ([\d,.]+)$/);
    const sMatch = source?.match(/^M14 confirmed_payment ([\da-f-]+)$/);
    assert.ok(pMatch && sMatch, `unexpected payment line: ${line}`);
    const [, chain, price] = pMatch;
    const [, id] = sMatch;
    const index = payments.findIndex(row => row.id === id);
    assert.ok(index >= 0 && UUID_RE.test(id), `unknown payment id: ${id}`);
    const { formatted, local } = times[index];
    return { id, chain, amount: parseMoney(price), local: normalizeText(formatted) === timeStr ? local : null };
  });
  const order = row => payments.findIndex(item => item.id === row.id);
  return { start, end, zone: tz, total: parseMoney(total), payments: rows.sort((a, b) => order(a) - order(b)) };
}

export function parseCostHeadings(headings) {
  const result = {};
  for (const line of headings) {
    const match = normalizeText(line).match(/^(共用研究|AI|資料|人工|履約) ([\d,.]+)$/);
    assert.ok(match, `unexpected cost heading: ${line}`);
    const [, key, price] = match;
    assert.ok(!Object.hasOwn(result, key), `duplicate cost heading: ${key}`);
    result[key] = parseMoney(price);
  }
  return result;
}

export function parseRevenueRunSummary(title, summary, indexes) {
  const id = normalizeText(title).replace(/^批次 /, "");
  assert.ok(UUID_RE.test(id), `invalid revenue run id: ${id}`);
  const match = normalizeText(summary).match(
    /^(calculated|posted) · 政策 .+ · 未稅認列 (\d+(?:\.\d+)?) TWD · 預收餘額 .+ · (\d+) 筆$/,
  );
  assert.ok(match, `unexpected revenue summary: ${summary}`);
  const [, state, total, count] = match;
  const journals = indexes.flatMap(line => normalizeText(line).replace(/^總帳索引 /, "").split("、").filter(Boolean));
  assert.ok(journals.every(key => UUID_RE.test(key)), "invalid journal uuid");
  return { id, state, count: Number(count), total, journals: journals.length };
}

// M09 list_deliveries returns state, accepted_at and receipts[].id/event_id/state for every recipient.
export function verifyX1RecipientReceipts(samePub, { publication, content, members }) {
  const rows = Array.isArray(samePub) ? samePub : [];
  const failed = reason => ({ outcome: "failed", recipientCount: new Set(rows.map(r => r?.customer_id)).size, reason });
  if (!rows.length) return failed("publication has no delivery");
  if (!HEX64.test(String(content || ""))) return failed("invalid expected content_sha256");
  const seen = { delivery: new Set(), customer: new Set(), receipt: new Set(), event: new Set() };
  const recipients = [];
  for (const r of rows) {
    if (r?.publication_id !== publication) return failed(`publication_id mismatch: ${String(r?.publication_id)}`);
    if (r.content_sha256 !== content) return failed(`content_sha256 mismatch for delivery ${String(r.id)}`);
    const receipt = (Array.isArray(r.receipts) ? r.receipts : []).find(row => row?.state === r.state && row.applied === true);
    if (!receipt) return failed(`delivery ${String(r.id)} is ${String(r.state)} without its own receipt`);
    if (typeof r.accepted_at !== "string" || !r.accepted_at) return failed(`delivery ${r.id} was never accepted`);
    for (const [key, value] of [["delivery", r.id], ["customer", r.customer_id], ["receipt", receipt.id], ["event", receipt.event_id]]) {
      if (!UUID_RE.test(String(value)) || seen[key].has(value)) return failed(`missing or duplicate ${key} id: ${String(value)}`);
      seen[key].add(value);
    }
    recipients.push({
      delivery_id: r.id, customer_id: r.customer_id, state: r.state, accepted_at: r.accepted_at,
      receipt_id: receipt.id, event_id: receipt.event_id, content_sha256: r.content_sha256,
    });
  }
  // The same content reached more than one member, and each row is the one the fixture sent to that member.
  const sent = (members ?? []).map(m => [m.customer, m.delivery, m.receipt, m.receipt_event].join());
  const read = recipients.map(r => [r.customer_id, r.delivery_id, r.receipt_id, r.event_id].join());
  if (sent.length < 2 || JSON.stringify(read.sort()) !== JSON.stringify(sent.sort())) {
    return failed(`expected the deliveries of ${sent.length} members, got ${recipients.length}`);
  }
  return { outcome: "passed", recipientCount: recipients.length, recipients };
}

/** The fixture replays the accepted callback and a new event for one refund, counting its rows before and after. */
export function x8ReplayError(replay, refundVersion) {
  const one = key => Array.isArray(replay[key]) && replay[key].length === 1 && UUID_RE.test(String(replay[key][0]));
  if (![replay.refund_id, replay.receipt_id, replay.callback_event_id, replay.quarantined_event_id].every(id => UUID_RE.test(String(id)))) {
    return "missing callback identity";
  }
  if (replay.callback_refund_id !== replay.refund_id || replay.quarantined_event_id === replay.callback_event_id) {
    return "callback belongs to another refund or event";
  }
  if (replay.duplicate_status !== "duplicate" || replay.quarantined_status !== "quarantined") return "callback was applied again";
  if (!one("journal_ids_before") || !one("journal_ids_after") || replay.journal_ids_before[0] !== replay.journal_ids_after[0]) {
    return `postings before=${JSON.stringify(replay.journal_ids_before)} after=${JSON.stringify(replay.journal_ids_after)}`;
  }
  if (replay.submit_count_before !== 1 || replay.submit_count_after !== 1) {
    return `submissions before=${String(replay.submit_count_before)} after=${String(replay.submit_count_after)}`;
  }
  if (!Number.isInteger(refundVersion) || replay.before_refund_version !== refundVersion || replay.after_refund_version !== refundVersion) {
    return "refund version changed";
  }
  return null;
}

export function verifyX9CrossTenantIsolation({
  salesCaseStatus,
  salesDeniedText,
  salesQueueText,
  crossTenantCaseStatus,
  crossTenantBody = null,
  crossTenantVisibleText,
  restrictedIds = [],
}) {
  if (![403, 404].includes(salesCaseStatus)) {
    return { ok: false, reason: `sales read AML case was not denied: status=${String(salesCaseStatus)}` };
  }
  if (crossTenantCaseStatus !== 404) {
    return { ok: false, reason: `cross-tenant AML lookup must return 404, got ${String(crossTenantCaseStatus)}` };
  }
  if (!restrictedIds.length || restrictedIds.some(id => !UUID_RE.test(String(id)))) {
    return { ok: false, reason: "missing restricted case or payment ID" };
  }
  const body = typeof crossTenantBody === "string" ? crossTenantBody : JSON.stringify(crossTenantBody ?? "");
  for (const [page, text] of [
    ["sales denied page", salesDeniedText], ["sales queue", salesQueueText],
    ["cross-tenant response", body], ["cross-tenant page", crossTenantVisibleText],
  ]) {
    if (typeof text !== "string") return { ok: false, reason: `missing ${page}` };
    const leaked = restrictedIds.filter(id => text.includes(id));
    if (leaked.length) return { ok: false, reason: `${page} leaked restricted ID(s): ${leaked.join(", ")}` };
  }
  return { ok: true };
}

export function verifyX10DualVersionMatureCohorts(supCohorts, baselineRuleNumber, currentRuleNumber, mktCohorts) {
  const privacy = checkMarketingCohorts(mktCohorts);
  if (privacy) return privacy;
  return compareMatureCohorts(supCohorts, baselineRuleNumber, currentRuleNumber);
}

function checkMarketingCohorts(mktCohorts) {
  const mktRows = Array.isArray(mktCohorts?.cohorts) ? mktCohorts.cohorts : [];
  const mktSalesLeaks = mktRows.reduce((n, c) => n + (c?.salespeople?.length || 0) + (c?.opportunity_ids?.length || 0), 0);
  if (mktSalesLeaks > 0) {
    return { outcome: "failed", reason: `marketing leaked ${mktSalesLeaks} salespeople/opportunity details` };
  }
  if (Array.isArray(mktCohorts?.comparisons) && mktCohorts.comparisons.length > 0) {
    return { outcome: "failed", reason: "marketing must not receive version comparisons" };
  }
  return null;
}

function compareMatureCohorts(supCohorts, baselineRuleNumber, currentRuleNumber) {
  const cohorts = Array.isArray(supCohorts?.cohorts) ? supCohorts.cohorts : [];
  for (const c of cohorts) {
    const denom = c?.denominator ?? c?.mature_count ?? c?.mature;
    const total = c?.total ?? c?.sample;
    if (typeof denom === "number" && (denom < 0 || (typeof total === "number" && denom > total))) {
      return { outcome: "failed", reason: `invalid cohort denominator ${denom} (total=${String(total)}) for rule v${String(c?.rule_number)}` };
    }
    if ((denom === 0 || denom == null) && c?.success_rate != null) {
      return { outcome: "failed", reason: `non-null success_rate with zero/missing mature denominator for rule v${String(c?.rule_number)}` };
    }
  }
  const comparisons = Array.isArray(supCohorts?.comparisons) ? supCohorts.comparisons : [];
  const keyOf = c => `${c.offer}|${c.month}|${c.segment}|${c.campaign}`;
  const matching = comparisons.find(cmp =>
    cmp?.baseline_number === baselineRuleNumber && cmp?.current_number === currentRuleNumber,
  );
  if (!matching) {
    return { outcome: "failed", reason: `comparisons missing pair v${baselineRuleNumber} vs v${currentRuleNumber}` };
  }
  const cmpKey = keyOf(matching);
  const v1 = cohorts.find(c => keyOf(c) === cmpKey && c.rule_number === baselineRuleNumber);
  const v2 = cohorts.find(c => keyOf(c) === cmpKey && c.rule_number === currentRuleNumber);
  const v1Denom = v1?.denominator ?? v1?.mature_count ?? v1?.mature ?? null;
  const v2Denom = v2?.denominator ?? v2?.mature_count ?? v2?.mature ?? null;
  if (!v1 || !v2 || !(typeof v1Denom === "number" && v1Denom > 0) || !(typeof v2Denom === "number" && v2Denom > 0)) {
    return {
      outcome: "failed",
      reason: `comparison entry lacks positive mature denominators (v${baselineRuleNumber}=${String(v1Denom)}, v${currentRuleNumber}=${String(v2Denom)})`,
    };
  }
  if (v1.maturity_days !== v2.maturity_days || v1.opportunity_ids.some(id => v2.opportunity_ids.includes(id))) {
    return { outcome: "failed", reason: "comparison cohorts share an opportunity or use different observation windows" };
  }
  if (v1.success_rate == null || v2.success_rate == null) {
    return { outcome: "failed", reason: "comparison cohorts missing success_rate despite positive mature denominator" };
  }
  return {
    outcome: "passed", v1MatureDenominator: v1Denom, v2MatureDenominator: v2Denom,
    baseline: v1, current: v2,
  };
}

// The detail pane has no loading status. Bind both reads and the write to
// the same import before treating an unavailable action as a prerequisite.
export async function returnReconciliation(ctx) {
  if (!await reviewReconciliation(ctx, false)) {
    ctx.setNotRun("原批次沒有授權覆核的未配對差異", ["同批次可處理的 1200 TWD 差異"]);
  }
  await ctx.after();
}

async function reviewReconciliation(ctx, approve) {
  const state = approve ? "resolved" : "investigating";
  const { finance } = ctx.records;
  const root = "/api/v1/finance/reconciliation-items";
  const list = await observeJson(ctx, root, () => ctx.visit("finance-checker", "/finance/reconciliation"));
  const rows = ctx.page.locator("table.m14-table-scroll tbody tr");
  assert.ok(Array.isArray(list.items), "missing reconciliation list");
  const candidates = list.items.filter(item => item.difference_type === "unmatched_settlement"
    && item.actual_amount?.currency === "TWD" && Number(item.actual_amount.amount) === 1200);
  if (candidates.length) await rows.first().waitFor({ state: "visible" });
  if (!approve) await ctx.before();
  const panel = ctx.page.locator("section[aria-label='差異原始證據']");
  for (const row of candidates) {
    const path = root + "/" + row.id;
    const button = rows.nth(list.items.indexOf(row)).getByRole("button", { name: "查看來源" });
    const source = await observeJson(ctx, path + "/source", () => button.click());
    ctx.interact("click", "查看來源");
    same(ctx, "uc15_source_id", source.item.id, row.id, "data");
    await textEq(ctx, "uc15_original_source", panel.locator("h3"), "差異 " + row.id);
    if (source.statement_line?.import_id !== finance.settlement_import_id) continue;
    assert.ok(Array.isArray(source.item.allowed_actions), "missing allowed actions");
    if (!source.item.allowed_actions.includes("resolve_reconciliation_item")) continue;
    const save = panel.getByRole("button", { name: "儲存差異覆核" });
    await save.waitFor({ state: "visible" });
    await panel.locator("select[name='decision']").selectOption(approve ? "accept_timing" : "reject");
    await panel.locator("input[name='reason']").fill(approve ? "f08_timing" : "uc15_return_check");
    await panel.locator("input[name='evidence']").fill(finance.review_evidence);
    const [reload, updated] = await Promise.all([
      ctx.page.waitForResponse(matchAuth(path + "/source")),
      observeJson(ctx, path + "/resolution", () => save.click(), null, 200, "POST"),
    ]);
    same(ctx, "uc15_reread_http", reload.status(), 200, "http");
    const reread = await reload.json();
    ctx.interact("click", "儲存差異覆核");
    same(ctx, "uc15_updated_id", updated.id, row.id, "data");
    same(ctx, "uc15_updated_state", updated.state, state, "data");
    same(ctx, "uc15_updated_version", updated.version, source.item.version + 1, "data");
    same(ctx, "uc15_reread_id", reread.item.id, row.id, "data");
    same(ctx, "uc15_reread_state", reread.item.state, updated.state, "data");
    same(ctx, "uc15_reread_version", reread.item.version, updated.version, "data");
    same(ctx, "uc15_reread_evidence", reread.resolution_evidence_asset_id, finance.review_evidence, "data");
    same(ctx, "uc15_import", reread.statement_line.import_id, finance.settlement_import_id, "data");
    await textEq(ctx, "uc15_returned_evidence", panel.getByText("覆核證據 " + finance.review_evidence, { exact: true }),
      "覆核證據 " + finance.review_evidence);
    const reviewer = reread.item.resolved_by;
    if (approve) assert.ok(reviewer, "F08 approval did not record a checker");
    const result = `狀態 ${state} · 覆核人 ${approve ? reviewer : "尚未覆核"}`;
    await textEq(ctx, "uc15_returned_recorded", panel.getByText(result, { exact: true }), result);
    ctx.item.original_ids = {
      settlement_import_id: finance.settlement_import_id, reconciliation_id: row.id,
      before_version: source.item.version, reconciliation_version: updated.version, review_evidence_id: finance.review_evidence,
      ...(approve ? { checker_id: reviewer } : {}),
    };
    return true;
  }
  return false;
}

// A grouped KPI intentionally has no top-level denominator. Keep each
// comparison within a single reported cohort, never pool unrelated groups.
const POSITIVE_DENOMINATOR_RE = /分母(?:：\S+)? [1-9]/;

const cohortId = row => JSON.stringify([row.offer, row.rule_number, row.month, row.segment, row.campaign]);

function cohortCounts(row) {
  const suffix = row.sample < row.minimum_sample ? "・樣本不足（至少 " + row.minimum_sample + "）" : "";
  return row.sample + "／" + row.denominator + suffix;
}

function salesSample(metric) {
  if (metric?.state === "restricted") return { error: "sales metric restricted" };
  if (!metric) return {};
  const segmented = metric.state === "segmented";
  const rows = segmented ? metric.groups : [metric];
  if (!Array.isArray(rows)) return { error: "missing metric groups" };
  let sample;
  for (const row of rows) {
    if (segmented && !row.key) return { error: "missing group key" };
    if (row.state === "unavailable" || row.denominator == null || Number(row.denominator) === 0) {
      if (row.value != null) return { error: "reported value without a usable denominator" };
      continue;
    }
    const den = Number(row.denominator);
    const num = Number(row.numerator);
    const ratio = Number(row.value);
    if (!Number.isSafeInteger(den) || den <= 0 || !Number.isSafeInteger(num) || num < 0 || num > den
      || row.numerator == null || row.value == null || !Number.isFinite(ratio) || Math.abs(ratio - num / den) > 1e-4) {
      return { error: "inconsistent sales ratio" };
    }
    if (["complete", "partial"].includes(row.state)) sample ??= row;
  }
  return { sample };
}

export function verifyFlowSalesMetrics({ cohortsDoc, metricsDoc, economicsDoc, expectedSource = "S01" }) {
  if (cohortsDoc?.source !== expectedSource) {
    return { outcome: "failed", reason: `expected cohort source ${expectedSource}, got ${String(cohortsDoc?.source)}` };
  }
  for (const s of cohortsDoc?.screening || []) {
    if (typeof s.sample !== "number" || typeof s.excluded !== "number" || s.excluded < 0 || s.excluded > s.sample) {
      return { outcome: "failed", reason: `invalid screening counts: excluded=${String(s.excluded)} sample=${String(s.sample)}` };
    }
    if (s.sample > 0 && typeof s.exclusion_rate === "number" && Math.abs(s.exclusion_rate - s.excluded / s.sample) > 1e-4) {
      return { outcome: "failed", reason: `screening exclusion_rate mismatch: ${s.exclusion_rate} !== ${s.excluded / s.sample}` };
    }
  }
  const cohorts = Array.isArray(cohortsDoc?.cohorts) ? cohortsDoc.cohorts : [];
  for (const c of cohorts) {
    if (c.denominator != null && (!Number.isSafeInteger(c.denominator) || c.denominator < 0)) {
      return { outcome: "failed", reason: "invalid cohort denominator" };
    }
    if (!(c.denominator > 0) && c.success_rate != null) {
      return { outcome: "failed", reason: "cohort reports success_rate without a mature denominator" };
    }
  }
  const metricsList = Array.isArray(metricsDoc?.metrics) ? metricsDoc.metrics : [];
  const upgrade = salesSample(metricsList.find(m => m.id === "same_source_upgrade_rate"));
  const renewal = salesSample(metricsList.find(m => m.id === "renewal_rate"));
  if (upgrade.error || renewal.error) return { outcome: "failed", reason: upgrade.error || renewal.error };
  // Revenue is recognized before the costs are complete, so each amount stands on its own.
  const [recognizedRevenue, totalCost, contribution] = [
    economicsDoc?.consolidated?.recognized, economicsDoc?.total_cost, economicsDoc?.contribution,
  ].map(value => (value == null ? null : Number(value)));
  if ([recognizedRevenue, totalCost, contribution].some(value => value !== null && !Number.isFinite(value))) {
    return { outcome: "failed", reason: "invalid service economics amount" };
  }
  if (contribution !== null && (recognizedRevenue === null || totalCost === null
      || Math.abs((recognizedRevenue - totalCost) - contribution) > 0.02)) {
    return { outcome: "failed", reason: "service contribution mismatch" };
  }
  const mature = cohorts.find(c => c.denominator > 0 && c.success_rate != null);
  const upgradeGroup = typeof upgrade.sample?.key === "string" && upgrade.sample.key.trim() ? upgrade.sample.key : null;
  const renewalGroup = typeof renewal.sample?.key === "string" && renewal.sample.key.trim() ? renewal.sample.key : null;
  const evidence = {
    matureCohortDenominator: mature?.denominator ?? null,
    matureOpportunityIds: Array.isArray(mature?.opportunity_ids) ? [...mature.opportunity_ids] : null,
    upgradeDenominator: upgrade.sample ? Number(upgrade.sample.denominator) : null,
    renewalDenominator: renewal.sample ? Number(renewal.sample.denominator) : null,
    upgradeGroup,
    renewalGroup,
    recognizedRevenue,
    totalCost,
    contribution,
  };
  const missing = [];
  if (!mature) missing.push("S01 成熟 cohort 分母");
  if (!upgrade.sample) missing.push("成熟同源升級分母 (same_source_upgrade_rate)");
  if (!renewal.sample) missing.push("成熟續約分母 (renewal_rate)");
  if (economicsDoc?.state !== "complete" || contribution === null) missing.push("完整服務收入貢獻 (service-economics contribution)");
  if (missing.length) {
    return {
      outcome: "not_run",
      ...evidence,
      reason: `已完成 S01–S07 來源規則與轉換機會檢視；惟當前合成資料尚缺：${missing.join("、")}`,
      prerequisites: missing,
    };
  }
  return { outcome: "passed", ...evidence };
}

export function verifyFlowControlCommissionAndAudit({ commTrace, refundId, planData, planId, impact, paymentId }) {
  if (planData?.id !== planId) {
    return { outcome: "failed", reason: `audit plan id mismatch: ${String(planData?.id)} !== ${String(planId)}` };
  }
  const pack = planData?.evidence_pack ?? null;
  if (!pack) {
    return {
      outcome: "not_run",
      reason: "稽核計畫尚未封存 evidence_pack，無法核對證據包 SHA-256",
      prerequisites: ["已封存之稽核 evidence_pack"],
    };
  }
  if (!HEX64.test(String(pack.sha256 || ""))) {
    return { outcome: "failed", reason: `invalid evidence_pack sha256: ${String(pack.sha256)}` };
  }
  if (commTrace?.refund_id !== refundId) {
    return { outcome: "failed", reason: `commission trace refund_id mismatch: ${String(commTrace?.refund_id)} !== ${String(refundId)}` };
  }
  if (!Array.isArray(commTrace.items)) return { outcome: "failed", reason: "missing commission trace items" };
  const items = commTrace.items;
  if (!items.length) {
    return {
      outcome: "not_run",
      evidencePackSha256: pack.sha256,
      reason: "合成環境該筆已確認退款無關聯原獎金明細，無法驗證獎金沖回（另驗 qa/test_ux_v4_finance.py）",
      prerequisites: ["具已賺原獎金明細與負向沖回紀錄之已確認退款"],
    };
  }
  const unverified = {
    outcome: "not_run", evidencePackSha256: pack.sha256,
    reason: "已賺退款缺少同一認列及已核准的原獎金沖回，擬調整不算已入帳",
    prerequisites: ["同一已確認退款、已賺認列與已核准負向調整"],
  };
  let proof;
  let unassigned = false;
  const reversals = [];
  for (const row of items) {
    if (!row?.original_entry_id || !row.original_run_id) {
      return { outcome: "failed", reason: "commission trace row missing original_entry_id or original_run_id" };
    }
    const proposed = Number(row.proposed_adjustment?.amount);
    if (!Number.isFinite(proposed) || proposed > 0) {
      return { outcome: "failed", reason: "invalid commission reversal proposal" };
    }
    if (proposed === 0 && !row.adjustment) continue;
    if (!row.adjustment) return unverified;
    const adj = row.adjustment;
    const refund = impact?.refund;
    const allocation = refund?.allocations?.find(a => a.recognition_id === row.recognition_id);
    const value = Number(adj.amount?.amount);
    if (!row.recognition_id || !paymentId || !adj.id || !refundId || !impact?.allocation_snapshot_id
        || refund?.id !== refundId || refund.original_payment_id !== paymentId
        || impact.journal?.source_id !== refundId || impact.allocation_snapshot_id !== commTrace.allocation_snapshot_id
        || adj.refund_id !== refundId || adj.original_entry_id !== row.original_entry_id
        || adj.original_recipient_id !== row.original_recipient_id
        || !(value < 0) || proposed !== value || !/^[A-Z]{3}$/.test(adj.amount.currency)
        || typeof adj.amount.amount !== "string" || !/^-\d+(?:\.\d+)?$/.test(adj.amount.amount)
        || adj.amount.amount !== row.proposed_adjustment.amount
        || adj.amount.currency !== row.proposed_adjustment?.currency
        || allocation?.earned_reversal_amount?.currency !== adj.amount.currency
        || !(Number(allocation?.earned_reversal_amount?.amount) > 0)) {
      return { outcome: "failed", reason: "commission adjustment is not bound to the earned refund" };
    }
    if (adj.state !== "approved" || !refund.confirmed_at || !impact.provider_receipt_asset_id) return unverified;
    reversals.push({
      run_id: row.original_run_id, entry_id: row.original_entry_id, recipient_id: row.original_recipient_id,
      adjustment_id: adj.id, amount: adj.amount.amount, currency: adj.amount.currency,
    });
    // Both API fields are nullable. An unassigned row cannot prove who
    // received the commission, but a separate assigned row still can.
    if (row.original_recipient_id === null) {
      unassigned = true;
      continue;
    }
    if (typeof row.original_recipient_id !== "string" || !row.original_recipient_id.trim()) {
      return { outcome: "failed", reason: "commission recipient missing" };
    }
    proof ??= {
      outcome: "passed", evidencePackSha256: pack.sha256,
      commissionEntryId: row.original_entry_id, commissionRunId: row.original_run_id,
      commissionRecipientId: row.original_recipient_id, reversalCurrency: adj.amount.currency,
      recognitionId: row.recognition_id, adjustmentId: adj.id, reversalAmount: adj.amount.amount,
    };
  }
  if (!proof && unassigned) {
    return { ...unverified, reason: "原獎金未指定受領人，無法確認沖回對象", prerequisites: ["具原受領人的已核准沖回"] };
  }
  return proof ? { ...proof, reversals } : unverified;
}

// ---------------------------------------------------------------------------
// Shared browser action helpers
// ---------------------------------------------------------------------------
function sha256Hex(buffer) {
  return createHash("sha256").update(buffer).digest("hex");
}

function same(ctx, label, actual, expected, kind = "dom") {
  ctx.check(label, actual === expected, expected, actual, kind);
}

async function textEq(ctx, label, locator, expected) {
  await locator.waitFor({ state: "visible" });
  same(ctx, label, normalizeText(await locator.innerText()), normalizeText(expected), "dom");
}

function containsField(actual, value) {
  const left = /^[A-Za-z0-9]/.test(value) ? "(?<![A-Za-z0-9_.-])" : "";
  const right = /[A-Za-z0-9]$/.test(value) ? "(?![A-Za-z0-9_.-])" : "";
  return new RegExp(left + escapeRegExp(value) + right).test(actual);
}

async function textIncludes(ctx, label, locator, needle) {
  await locator.waitFor({ state: "visible" });
  const actual = normalizeText(await locator.innerText());
  ctx.check(label, containsField(actual, normalizeText(needle)), `includes ${needle}`, actual, "dom");
}

function matchAuthPath(pathOrRegex, method = "GET", role = null) {
  return res => {
    if (res.request().method() !== method || !res.request().headers().authorization) return false;
    if (role && AUTH_SYNTHETIC_ROLE_RE.exec(res.request().headers().authorization)?.[1] !== role) return false;
    const pathname = new URL(res.url()).pathname;
    return typeof pathOrRegex === "string" ? pathname === pathOrRegex : pathOrRegex.test(pathname);
  };
}

async function observeJson(ctx, path, trigger, query = null, status = 200, method = "GET", role = null) {
  const [response] = await Promise.all([ctx.page.waitForResponse(matchAuthPath(path, method, role)), trigger()]);
  same(ctx, `${method} ${path}`, response.status(), status, "http");
  if (query) {
    const params = new URL(response.url()).searchParams;
    for (const [key, value] of Object.entries(query)) same(ctx, `query:${key}`, params.get(key), String(value), "http");
    same(ctx, "query size", params.size, Object.keys(query).length, "http");
  }
  return status === 200 || status === 201 || status === 202 ? response.json() : null;
}

async function readJsonResponse(response) {
  const type = (response.headers()["content-type"] ?? "").split(";")[0].trim().toLowerCase();
  return type === "application/json" || type === "application/problem+json" ? response.json() : null;
}

async function waitApiPost(ctx, pathOrRegex, trigger) {
  const matches = res => {
    if (res.request().method() !== "POST") return false;
    const pathname = new URL(res.url()).pathname;
    return typeof pathOrRegex === "string" ? pathname === pathOrRegex : pathOrRegex.test(pathname);
  };
  const [response] = await Promise.all([ctx.page.waitForResponse(matches), trigger()]);
  const label = `POST ${new URL(response.url()).pathname}`;
  const status = response.status();
  ctx.check(label, status >= 200 && status < 300, "2xx", status, "http");
  return readJsonResponse(response);
}

async function waitTextInMain(ctx, label, needle, timeout = 15000) {
  const target = ctx.page.locator("#main").getByText(needle, { exact: false }).first();
  await target.waitFor({ state: "visible", timeout });
  const actual = normalizeText(await target.innerText());
  const expectedNeedle = normalizeText(needle);
  ctx.check(label, containsField(actual, expectedNeedle), `includes ${needle}`, actual, "dom");
}

async function textVersionToken(ctx, label, locator, token) {
  await locator.waitFor({ state: "visible" });
  const actual = normalizeText(await locator.innerText());
  ctx.check(label, hasVersionToken(actual, token), `token ${token}`, actual, "dom");
}

async function waitVersionTokenInMain(ctx, label, token, timeout = 15000) {
  const re = new RegExp(`(?<![A-Za-z0-9])${escapeRegExp(token)}(?![A-Za-z0-9_.-])`);
  const target = ctx.page.locator("#main").getByText(re).first();
  await target.waitFor({ state: "visible", timeout });
  const actual = normalizeText(await target.innerText());
  ctx.check(label, hasVersionToken(actual, token), `token ${token}`, actual, "dom");
}

function parseIntHeader(val) {
  if (val == null) return null;
  const match = /^"([1-9]\d*)"$/.exec(val);
  assert.ok(match && Number.isSafeInteger(Number(match[1])), "invalid integer ETag");
  return Number(match[1]);
}

async function observeJsonWithEtag(ctx, path, trigger, query = null, status = 200, method = "GET") {
  const [response] = await Promise.all([ctx.page.waitForResponse(matchAuthPath(path, method)), trigger()]);
  same(ctx, `${method} ${path}`, response.status(), status, "http");
  if (query) {
    const params = new URL(response.url()).searchParams;
    for (const [key, value] of Object.entries(query)) same(ctx, `query:${key}`, params.get(key), String(value), "http");
    same(ctx, "query size", params.size, Object.keys(query).length, "http");
  }
  const etagVersion = parseIntHeader(response.headers()["etag"]);
  const body = status === 200 || status === 201 || status === 202 ? await response.json() : null;
  return { body, etagVersion, status: response.status(), response };
}

async function waitApiPostWithEtag(ctx, pathOrRegex, trigger, expectedStatus = null) {
  const matches = res => {
    if (res.request().method() !== "POST") return false;
    const pathname = new URL(res.url()).pathname;
    return typeof pathOrRegex === "string" ? pathname === pathOrRegex : pathOrRegex.test(pathname);
  };
  const [response] = await Promise.all([ctx.page.waitForResponse(matches), trigger()]);
  const label = `POST ${new URL(response.url()).pathname}`;
  const status = response.status();
  if (expectedStatus !== null) {
    same(ctx, label, status, expectedStatus, "http");
  } else {
    ctx.check(label, status >= 200 && status < 300, "2xx", status, "http");
  }
  const body = await readJsonResponse(response);
  const etagVersion = parseIntHeader(response.headers()["etag"]);
  return { body, etagVersion, status };
}

async function waitNotLoading(page, timeout = 12000) {
  await page.waitForFunction(
    () => ![...document.querySelectorAll('[role="status"]')].some(el => /正在載入|載入.*中|查詢.*中|載入.*…/.test(el.textContent || "")),
    null,
    { timeout },
  ).catch(() => {});
}

async function readDlValue(container, labelText) {
  const dt = container.locator("dt").filter({ hasText: new RegExp(`^${escapeRegExp(labelText)}$`) });
  await dt.waitFor({ state: "visible" });
  return normalizeText(await dt.locator("xpath=following-sibling::dd[1]").innerText());
}

// ---------------------------------------------------------------------------
// 1. KPI (13 items) — unified directly from UX4-UAT.patch draft 8d5a4cbf
// ---------------------------------------------------------------------------
async function visitF21(ctx, role, path, denied = false) {
  const funnelStatus = role === "sales-supervisor" ? 200 : 403;
  if (funnelStatus === 403) ctx.expectHttpStatus("GET", funnelPath, 403);
  if (denied) ctx.expectHttpStatus("GET", metricsPath, 403);
  const [funnel, overview] = await Promise.all([
    ctx.page.waitForResponse(matchAuth(funnelPath)),
    observeJson(ctx, metricsPath, () => ctx.visit(role, path), null, denied ? 403 : 200),
  ]);
  same(ctx, `CRM widget ${role}`, funnel.status(), funnelStatus, "http");
  return overview;
}

async function applyKpiPeriod(ctx, initial, { captureBefore = true } = {}) {
  const filters = filtersAt(initial.period.as_of);
  const form = ctx.page.locator(".analytics form");
  await ctx.ensureVisibleInViewport(form, "F21 period");
  if (captureBefore) await ctx.before();
  same(ctx, "module data", await form.getByLabel("資料模式").inputValue(), filters.mode);
  for (const [label, value] of [["起始日", filters.period_start], ["結束日（不含）", filters.period_end]]) {
    await form.getByLabel(label).fill(value);
    ctx.interact("fill", label, value);
  }
  const data = await observeJson(ctx, metricsPath, () => form.getByRole("button", { name: "套用" }).press("Enter"), filters);
  ctx.interact("keyboard", "套用", "Enter");
  same(ctx, "mode", data.mode, filters.mode);
  same(ctx, "start", data.period.start, filters.period_start);
  same(ctx, "exclusive end", data.period.end, filters.period_end);
  same(ctx, "zone", data.period.timezone, zone);
  assert.ok(data.metric_version && data.period.as_of);
  const p = data.period;
  await textEq(
    ctx,
    "snapshot",
    ctx.page.locator(".analytics > p:not([role])"),
    `${p.start} 至 ${p.end}（不含） · ${zone} · 快照 ${clockFmt.format(new Date(p.as_of))} · 指標口徑 ${data.metric_version}`,
  );
  await ctx.extra("period");
  return { data, filters };
}

async function readKpiSummary(ctx, metric) {
  const row = ctx.page.locator(".analytics > .analytics-table tbody tr")
    .filter({ has: ctx.page.getByText(metric.title, { exact: true }) });
  await ctx.ensureVisibleInViewport(row.locator("th strong"), metric.title, "center");
  const sample = row.locator("td").nth(0);
  const status = row.locator("td").nth(1);
  const display = s => (s.value === null ? kpiLabels[s.state] : amount(s.value, metric.unit));
  await textEq(ctx, "metric", sample.locator("strong"), display(metric));
  await textEq(
    ctx,
    "denominator",
    sample.locator("small"),
    `分母：${metric.denominator_label} ${amount(metric.denominator)} · 觀測 ${metric.observations} · 待結果 ${metric.pending}`,
  );
  await textEq(ctx, "completeness", status.locator("strong"), kpiLabels[metric.state]);
  await textEq(ctx, "source version", status.locator("small"), `${metric.source} · ${metric.source_version}`);
  assert.deepEqual(await status.locator("li").allTextContents(), metric.gaps);
  const groups = row.locator("td:first-of-type > ul > li");
  same(ctx, "cohort count", await groups.count(), metric.groups.length);
  for (const [i, group] of metric.groups.entries()) {
    const li = groups.nth(i);
    const expected = `${group.key} · ${display(group)} · 分母 ${amount(group.denominator)}`;
    const actual = await li.evaluate(el => Array.from(el.childNodes)
      .filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join(""));
    same(ctx, "cohort summary", normalizeText(actual), normalizeText(expected), "dom");
    assert.deepEqual(await li.locator("li").allTextContents(), group.gaps);
  }
  await ctx.extra("summary");
  return row;
}

async function checkKpiRows(ctx, drill, records) {
  const rows = drill.locator("tbody tr");
  let choice = null;
  if (!records.length) {
    await drill.getByText("這個期間沒有可檢視的來源紀錄。", { exact: true }).waitFor();
    return null;
  }
  await rows.first().waitFor();
  same(ctx, "rendered rows", await rows.count(), records.length);
  for (const [i, record] of records.entries()) {
    const cells = rows.nth(i).locator("td");
    await textEq(ctx, "record time", cells.nth(0), clockFmt.format(new Date(record.at)));
    await textEq(ctx, "record state", cells.nth(1), kpiLabels[record.state] ?? record.state);
    await textEq(ctx, "record sample", cells.nth(2), `${amount(record.numerator)} / ${amount(record.denominator)}`);
    const refs = cells.nth(3).locator("li");
    same(ctx, "source count", await refs.count(), record.sources.length);
    for (const [j, source] of record.sources.entries()) {
      const ref = refs.nth(j);
      await textEq(
        ctx,
        "source",
        ref,
        `${source.module} ${source.resource} ${source.id} · ${clockFmt.format(new Date(source.at))} · ${source.version}`,
      );
      await textEq(ctx, "source ID", ref.locator(source.link ? "a" : "code"), source.id);
      if (source.link) {
        same(ctx, "source href", await ref.locator("a").getAttribute("href"), `#${source.link}`);
        if (!choice || source.id === ctx.item.start_value) choice = source;
      }
    }
  }
  return choice;
}

async function drillKpiPage(ctx, overview, filters, metric, row, groupIndex, offset) {
  const drill = ctx.page.locator(".analytics-drill");
  const group = metric.groups[groupIndex];
  const request = { ...filters, as_of: overview.period.as_of, offset };
  if (group) request.group = group.key;
  const button = offset
    ? drill.getByRole("button", { name: "下一頁" })
    : group
      ? row.locator("td:first-of-type > ul > li").nth(groupIndex).getByRole("button", { name: "查看分層來源" })
      : row.getByRole("button", { name: `查看${metric.title}來源` });
  const path = `${metricsPath}/${metric.id}/records`;
  const detail = await observeJson(ctx, path, () => button.click(), request);
  ctx.interact("click", "來源紀錄", { group: group?.key ?? null, offset });
  validatePage(overview, metric, group, detail, offset);
  await textEq(ctx, "drill heading", drill.locator("h4"), `${metric.title}來源紀錄${group ? ` · ${group.key}` : ""}`);
  await textEq(ctx, "drill count", drill.locator(".analytics-controls span"), `共 ${detail.total} 筆授權紀錄`);
  return detail;
}

async function drillKpiAll(ctx, data, filters, metric, row) {
  const drill = ctx.page.locator(".analytics-drill");
  const all = [];
  let target = null;
  let boundSourceSeen = false;
  const financeIds = ctx.records?.finance;
  const modelIds = ctx.records?.model;
  for (let i = 0; i < Math.max(1, metric.groups.length); i++) {
    const group = metric.groups[i];
    const cohort = [];
    let offset = 0;
    do {
      const page = await drillKpiPage(ctx, data, filters, metric, row, i, offset);
      const source = await checkKpiRows(ctx, drill, page.records);
      if (!boundSourceSeen) {
        if (metric.id === "refund_completion_time") {
          const rid = financeIds?.refund_id;
          assert.ok(rid && UUID_RE.test(rid), "KPI-refund_completion_time missing seeded finance.refund_id");
          if (page.records.some(r => r.sources.some(s => s.module === "M14" && s.resource === "refund_request" && s.id === rid))) {
            await textIncludes(ctx, "kpi_bound_source_visible", drill, `M14 refund_request ${rid}`);
            ctx.item.original_ids.refund_id = rid;
            boundSourceSeen = true;
          }
        } else if (metric.id === "automatic_reconciliation_rate") {
          const sid = financeIds?.settlement_import_id;
          assert.ok(sid && UUID_RE.test(sid), `${ctx.item.id} missing seeded finance.settlement_import_id`);
          if (page.records.some(r => r.sources.some(s => s.module === "M14" && s.resource === "settlement_import" && s.id === sid))) {
            await textIncludes(ctx, "kpi_bound_source_visible", drill, `M14 settlement_import ${sid}`);
            ctx.item.original_ids.settlement_import_id = sid;
            boundSourceSeen = true;
          }
        } else if (metric.id === "valid_delivery_rate") {
          const rcptId = modelIds?.receipt;
          const evId = modelIds?.receipt_event;
          assert.ok(rcptId && UUID_RE.test(rcptId) && evId && UUID_RE.test(evId), "KPI-valid_delivery_rate missing seeded model.receipt/receipt_event");
          if (page.records.some(r => r.sources.some(s => s.module === "M09" && s.resource === "delivery_receipt" && s.id === rcptId))) {
            await textIncludes(ctx, "kpi_bound_source_visible", drill, `M09 delivery_receipt ${rcptId}`);
            const drillTxt = normalizeText(await drill.innerText());
            const hits = drillTxt.split(rcptId).length - 1;
            same(ctx, "kpi_receipt_dom_count", hits, 1, "dom");
            ctx.item.original_ids.receipt_id = rcptId;
            ctx.item.original_ids.receipt_event_id = evId;
            boundSourceSeen = true;
          }
        } else if (metric.id === "service_cost_per_customer") {
          if (page.records.some(r => r.sources.some(s => s.module === "M13"))) {
            const drillTxt = normalizeText(await drill.innerText());
            ctx.check("kpi_bound_source_visible", containsField(drillTxt, "M13 "), "includes M13 ", drillTxt, "dom");
            boundSourceSeen = true;
          }
        }
      }
      if (source && (!target || source.id === ctx.item.start_value)) target = { source, index: i, offset };
      await ctx.ensureVisibleInViewport(drill.locator("h4"), "drill title");
      await ctx.extra(`cohort-${i}-${offset}`);
      cohort.push(...page.records);
      same(ctx, "page length", cohort.length, page.next_offset ?? page.total);
      offset = page.next_offset;
    } while (offset !== null);
    if (group) validateTotals(group, cohort);
    all.push(...cohort);
    await drill.getByRole("button", { name: "收合來源紀錄" }).click();
    ctx.interact("click", "收合來源紀錄");
    await drill.waitFor({ state: "detached" });
  }
  validateTotals(metric, all);
  if (["refund_completion_time", "automatic_reconciliation_rate", "valid_delivery_rate", "service_cost_per_customer"].includes(metric.id)) {
    assert.ok(boundSourceSeen, `${ctx.item.id} drill records missing bound live source`);
  }
  ctx.item.original_ids.records = all.map(r => ({ id: r.id, sources: r.sources.map(s => s.id) }));
  return { target, all };
}

async function followKpiSource(ctx, data, filters, metric, row, target, all) {
  const { source, index, offset } = target;
  const [link, heading, endpoint] = linkTarget(source);
  let page = await drillKpiPage(ctx, data, filters, metric, row, index, 0);
  while (page.next_offset !== null && page.next_offset <= offset) {
    page = await drillKpiPage(ctx, data, filters, metric, row, index, page.next_offset);
  }
  const ref = ctx.page.locator(".analytics-drill").getByRole("link", { name: source.id, exact: true }).first();
  await ctx.ensureVisibleInViewport(ref, "linked source", "center");
  same(ctx, "destination", await ref.getAttribute("href"), `#${link}`);
  await ctx.extra("source-id");
  const result = await observeJson(ctx, `/api/v1${endpoint}`, () => ref.click());
  ctx.interact("click", `來源 ${source.id}`);
  await textEq(ctx, "destination heading", ctx.page.locator(".page-heading h2"), heading);
  same(ctx, "source route", new URL(ctx.page.url()).hash, `#${link}`);
  if (metric.id === "valid_delivery_rate") {
    validateDelivery(all, ctx.records, result.items);
    ctx.item.original_ids.receipt = ctx.records.model.receipt;
    ctx.item.original_ids.receipt_event = ctx.records.model.receipt_event;
  }
  await ctx.extra("destination");
  const returnedData = await observeJson(ctx, metricsPath, () => ctx.page.goBack());
  await ctx.page.locator(".analytics > .analytics-table").waitFor();
  same(ctx, "return to F21", new URL(ctx.page.url()).hash, `#${ctx.target()[1]}`);
  return returnedData;
}

async function runKpiMetric(ctx, id = ctx.item.id.slice(4), { onReturned = null } = {}) {
  const [role, path] = ctx.target();
  const initial = await visitF21(ctx, role, path);
  const { data, filters } = await applyKpiPeriod(ctx, initial);
  const metric = data.metrics.find(m => m.id === id);
  assert.ok(metric?.can_drill && metric.source_version, `assigned persona cannot drill ${id}`);
  Object.assign(ctx.item.original_ids, {
    metric: id,
    metric_version: data.metric_version,
    source_version: metric.source_version,
    period: data.period,
  });
  const row = await readKpiSummary(ctx, metric);
  const { target, all } = await drillKpiAll(ctx, data, filters, metric, row);
  const returnedData = target ? await followKpiSource(ctx, data, filters, metric, row, target, all) : null;
  await ctx.ensureVisibleInViewport(row.locator("th strong"), "returned metric", "center");
  await ctx.extra("returned");
  if (onReturned) await onReturned({ data: returnedData ?? data, filters, metric, row, all });
  await visitF21(ctx, "compliance-reviewer", path, true);
  const section = ctx.page.locator(".analytics");
  await ctx.ensureVisibleInViewport(section.getByText("目前身分無權查看此資料。", { exact: true }), "denied");
  await textEq(ctx, "f21_denied_visible", section.getByText("目前身分無權查看此資料。", { exact: true }), "目前身分無權查看此資料。");
  same(ctx, "no metrics or records after denial", await section.locator(".analytics-table, .analytics-drill").count(), 0);
  await ctx.after();
  same(ctx, "unexpected HTTP rejection", findUnexpected4xx(ctx.item.http_responses).length, 0, "http");
  if (!target) {
    const reason = all.length ? "當輪明細只顯示來源識別碼，無可回跳連結" : "當輪無授權來源明細";
    ctx.setNotRun(reason, ["可核對並回跳的 module_data 來源"]);
  }
}

async function runF21(ctx) {
  await runKpiMetric(ctx, "automatic_reconciliation_rate", {
    onReturned: async ({ data }) => {
      const unavail = data.metrics.find(
        m => m.id !== "automatic_reconciliation_rate" && m.state === "unavailable" && m.value === null,
      );
      assert.ok(unavail, "F21 missing unavailable metric for no-zero check");
      const unavailRow = ctx.page.locator(".analytics > .analytics-table tbody tr")
        .filter({ has: ctx.page.getByText(unavail.title, { exact: true }) });
      await ctx.ensureVisibleInViewport(unavailRow.locator("th strong"), unavail.title, "center");
      await textEq(ctx, "F21_unavailable_metric", unavailRow.locator("td").nth(0).locator("strong"), "不可計算");
      await textEq(ctx, "F21_unavailable_completeness", unavailRow.locator("td").nth(1).locator("strong"), "不可計算");
      ctx.item.original_ids.unavailable_metric = unavail.id;
      await ctx.extra("unavailable");

      const ledger = ctx.scenarios?.midnight;
      assert.ok(Array.isArray(ledger?.dates) && ledger.dates.length === 3, "F21 missing midnight.dates");
      const [a, b, c] = ledger.dates;
      const controls = ctx.page.locator(".analytics-controls");
      const book = ctx.page.locator(".analytics-economics");
      for (const [key, start, end, expectedTotal] of [["before", a, b, 1200], ["after", b, c, 108000]]) {
        await controls.getByLabel("起始日").fill(start);
        await controls.getByLabel("結束日（不含）").fill(end);
        ctx.interact("fill", "期間", `${start}..${end}`);
        const [metricsRes, econRes] = await Promise.all([
          ctx.page.waitForResponse(matchAuthPath(metricsPath, "GET", "finance-operator")),
          ctx.page.waitForResponse(matchAuthPath("/api/v1/analytics/service-economics", "GET", "finance-operator")),
          controls.getByRole("button", { name: "套用" }).click(),
        ]);
        same(ctx, `GET ${metricsPath}`, metricsRes.status(), 200, "http");
        same(ctx, "GET /api/v1/analytics/service-economics", econRes.status(), 200, "http");
        ctx.interact("click", "套用");
        const snapshot = ctx.page.locator(".analytics > p:not([role])").filter({ hasText: `${start} 至 ${end}（不含）` });
        await snapshot.waitFor({ state: "visible" });
        await textIncludes(ctx, `F21_midnight_${key}_snapshot`, snapshot, `${start} 至 ${end}（不含）`);
        await book.locator("summary").click();
        ctx.interact("click", "展開財務紀錄與分攤依據");
        await book.locator("details[open] > ul > li").first().waitFor({ state: "visible" });
        const collected = book.getByRole("rowheader", { name: "實收", exact: true });
        const totalStr = await collected.locator("..").locator("td").first().innerText();
        same(ctx, `F21_midnight_${key}_total`, parseMoney(totalStr), expectedTotal, "dom");
        if (key === "after") await ctx.extra("midnight-after");
        await book.locator("summary").click();
      }
      ctx.item.original_ids.midnight_dates = [a, b, c];
    },
  });
}

// ---------------------------------------------------------------------------
// 2. Midnight (cross-day Taipei periods + M14 trials & posted run)
// ---------------------------------------------------------------------------
async function runMidnight(ctx) {
  const ledger = ctx.scenarios.midnight;
  const [a, b, c] = ledger.dates;
  const book = ctx.page.locator(".analytics-economics");
  const expected = {
    before: { start: a, end: b, total: 1200, count: 1 },
    after: { start: b, end: c, total: 108000, count: 2 },
    midnight: { start: a, end: c, total: 109200, count: 3 },
  };
  await ctx.visit("finance-operator", "/crm/funnel");
  ctx.expectHttpStatus("GET", funnelPath, 403);
  await ctx.page.locator(".analytics form").waitFor();
  await ctx.before();

  for (const key of ["before", "after", "midnight"]) {
    const exp = expected[key];
    const controls = ctx.page.locator(".analytics-controls");
    await controls.getByLabel("資料模式").selectOption("module_data");
    ctx.interact("select", "資料模式", "module_data");
    await controls.getByLabel("起始日").fill(exp.start);
    await controls.getByLabel("結束日（不含）").fill(exp.end);
    ctx.interact("fill", "期間", `${exp.start}..${exp.end}`);
    await observeJson(ctx, metricsPath, () => controls.getByRole("button", { name: "套用" }).click());
    ctx.interact("click", "套用");
    const snapshot = ctx.page.locator(".analytics > p").filter({ hasText: `${exp.start} 至 ${exp.end}` });
    await snapshot.waitFor({ state: "visible" });
    await book.locator("summary").click();
    ctx.interact("click", "展開財務紀錄與分攤依據");
    const entries = book.locator("details[open] > ul > li");
    await entries.first().waitFor({ state: "visible" });
    const collected = book.getByRole("rowheader", { name: "實收", exact: true });
    const totalStr = await collected.locator("..").locator("td").first().innerText();
    const times = await ctx.page.evaluate(payments => {
      const fmt = new Intl.DateTimeFormat("zh-TW", { timeZone: "Asia/Taipei", dateStyle: "short", timeStyle: "medium" });
      return payments.map(({ at }) => ({
        formatted: fmt.format(new Date(at)),
        local: new Date(Date.parse(at) + 8 * 3600000).toISOString().slice(0, 19).replace("T", " "),
      }));
    }, ledger.payments);
    const parsed = parseMidnightPeriod(await snapshot.innerText(), totalStr, await entries.allInnerTexts(), times, ledger.payments);
    same(ctx, `midnight:${key}:total`, parsed.total, exp.total);
    same(ctx, `midnight:${key}:count`, parsed.payments.length, exp.count);
    same(ctx, `midnight:${key}:zone`, parsed.zone, "Asia/Taipei");
    if (key === "midnight") {
      same(ctx, "midnight:midnight:payment_ids", parsed.payments.map(p => p.id).join(","), ledger.payments.map(p => p.id).join(","), "dom");
      const headings = book.locator("details[open] > section > h4");
      const costs = parseCostHeadings(await headings.allInnerTexts());
      same(ctx, "cost:shared_research", costs["共用研究"], 300.01);
      same(ctx, "cost:ai", costs.AI, 150);
      same(ctx, "cost:data", costs["資料"], 90);
      same(ctx, "cost:labor", costs["人工"], 300);
      same(ctx, "cost:fulfilment", costs["履約"], 60);
      const costSum = Number(Object.values(costs).reduce((s, n) => s + n, 0).toFixed(2));
      same(ctx, "cost:sum", costSum, 900.01);
      await ctx.extra("costs");
    }
    await book.locator("summary").click();
  }

  await ctx.visit("finance-operator", "/finance/revenue");
  const panel = ctx.page.locator("section.panel").filter({ has: ctx.page.getByLabel("認列批次 ID") });
  const runs = [...ledger.trials.map(row => ({ ...row, state: "calculated", journals: 0 })), { id: ledger.approved, count: 3, total: "104000", state: "posted", journals: 1 }];
  let approvedVersion;
  for (const run of runs) {
    await panel.getByLabel("認列批次 ID").fill(run.id);
    ctx.interact("fill", "認列批次 ID", run.id);
    const detail = await observeJson(ctx, `/api/v1/finance/revenue-runs/${run.id}`, () => panel.getByRole("button", { name: "查詢", exact: true }).click());
    assert.equal(detail.id, run.id);
    assert.equal(detail.state, run.state);
    if (run.id === ledger.approved) approvedVersion = detail.version;
    ctx.interact("click", "查詢");
    const title = panel.getByRole("heading", { name: `批次 ${run.id}`, exact: true });
    await title.waitFor({ state: "visible" });
    const parsed = parseRevenueRunSummary(
      await title.innerText(),
      await panel.locator("h3 + p").innerText(),
      await panel.locator("p").filter({ hasText: /^總帳索引/ }).allInnerTexts(),
    );
    same(ctx, `revenue:${run.state}:${run.count}:total`, parsed.total, run.total);
    same(ctx, `revenue:${run.state}:${run.count}:journals`, parsed.journals, run.journals);
  }
  ctx.item.original_ids = {
    dates: ledger.dates,
    approved_run_id: ledger.approved,
    trial_ids: ledger.trials.map(t => t.id),
    payment_ids: ledger.payments.map(p => p.id),
    revenue_run_version: approvedVersion,
  };
  await ctx.after();
}

// ---------------------------------------------------------------------------
// 3. Non-destructive & end-to-end flows
// ---------------------------------------------------------------------------
async function runFlowModel(ctx) {
  const { standard, upgrade, model } = ctx.records;
  await observeJson(ctx, `/api/v1/suitability-assessments/${upgrade.assessment}`,
    () => ctx.visit("suitability-reviewer", `/suitability/assessments/${upgrade.assessment}`));
  await waitNotLoading(ctx.page);
  await ctx.before();
  await textIncludes(ctx, "f03_suitability_detail", ctx.page.locator("#main"), "適合度詳情");
  await ctx.ensureVisibleInViewport(ctx.page.locator("#main .m03-panel").first(), "F03 assessment");
  await ctx.extra("f03");

  await ctx.visit("member-a", `/applications/${upgrade.application_id}`);
  await waitNotLoading(ctx.page);
  const appData = await observeJson(
    ctx,
    `/api/v1/subscriptions/applications/${upgrade.application_id}`,
    () => ctx.page.getByRole("button", { name: "重新查詢" }).click(),
  );
  ctx.interact("click", "重新查詢");
  const contractDd = ctx.page.locator("#main dt").filter({ hasText: /^契約生效$/ }).locator("xpath=following-sibling::dd[1]");
  const contractLink = contractDd.locator("a").first();
  await textEq(ctx, "upgrade_effective", contractLink, "已生效");
  same(ctx, "upgrade_contract_href", await contractLink.getAttribute("href"), `#/contracts/${upgrade.contract_id}`, "dom");
  same(ctx, "model_preceding_contract", await readDlValue(ctx.page.locator("#main"), "原契約"), standard.contract_id, "dom");
  await textIncludes(ctx, "legendflow_sync", ctx.page.locator("#main"), `synthetic-legendflow:${upgrade.application_id}`);
  same(ctx, "model_upgrade_contract_state", appData?.contract_state, "effective", "data");
  same(ctx, "model_upgrade_contract_id", appData?.contract_id, upgrade.contract_id, "data");
  same(ctx, "model_upgrade_payment_id", appData?.payment?.id, upgrade.payment, "data");
  same(ctx, "model_upgrade_signature_id", appData?.customer_signature?.id, upgrade.signature, "data");

  await ctx.visit("research-supervisor", "/research/candidates/decision-inbox");
  await waitNotLoading(ctx.page);
  const eventBtn = ctx.page.getByRole("button", { name: model.event, exact: true });
  await eventBtn.waitFor({ state: "visible" });
  const decisionDetail = await observeJson(
    ctx,
    `/api/v1/decision-cases/${model.decision}`,
    () => eventBtn.click(),
  );
  ctx.interact("click", "開啟模型決策事件", model.event);
  assert.equal(decisionDetail?.id, model.decision, "flow-model decision ID mismatch");
  assert.equal(decisionDetail?.event?.event_id, model.event, "flow-model decision event ID mismatch");
  await textIncludes(ctx, "model_decision_inbox_visible", ctx.page.locator(".decision-detail"), model.event);

  const versionData = await observeJson(
    ctx,
    `/api/v1/report-versions/${model.version}`,
    () => ctx.visit("analyst", `/report-versions/${model.version}/sign`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "model_version_visible", ctx.page.locator("#main"), model.version);
  await textIncludes(ctx, "model_bundle_visible", ctx.page.locator("#main"), model.bundle);
  await textIncludes(ctx, "model_report_sha_visible", ctx.page.locator("#main"), model.report_sha256);
  await textIncludes(ctx, "model_decision_event_visible", ctx.page.locator("#main"), model.event);
  same(ctx, "model_signature_id_data", versionData?.signature_id, model.signature, "data");
  same(ctx, "model_signed_sha_data", versionData?.signed_file_sha256, model.signed_sha256, "data");

  const pubData = await observeJson(
    ctx,
    `/api/v1/publications/${model.publication}`,
    () => ctx.visit("service-agent", `/publications/${model.publication}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "model_publication_visible", ctx.page.locator("#main"), model.publication);
  await textIncludes(ctx, "model_pub_version_visible", ctx.page.locator("#main"), model.version);
  same(ctx, "model_pub_signature_match", pubData?.signature_id, model.signature, "data");
  same(ctx, "model_pub_audience_match", pubData?.audience_snapshot_id, model.audience, "data");
  same(ctx, "model_pub_snapshot_sha", pubData?.audience?.snapshot_sha256, model.snapshot_sha256, "data");

  const delivList = await observeJson(
    ctx,
    "/api/v1/deliveries",
    () => ctx.visit("delivery-operator", `/deliveries?delivery=${model.delivery}`),
  );
  await waitNotLoading(ctx.page);
  const samePub = (delivList?.items || []).filter(r => r.publication_id === model.publication);
  assert.ok(samePub.length === 1 && samePub[0].id === model.delivery, `flow-model expected single delivery ${model.delivery} for publication ${model.publication}, got ${samePub.length}`);
  const delivRow = samePub[0];
  assert.equal(delivRow.state, "delivered", `flow-model expected delivered state, got ${delivRow.state}`);
  const liveReceipt = (delivRow.receipts || []).find(r => r?.applied === true && r?.id === model.receipt)
    ?? (delivRow.receipts || []).find(r => r?.applied === true);
  assert.ok(liveReceipt && UUID_RE.test(liveReceipt.id) && UUID_RE.test(liveReceipt.event_id), "flow-model missing applied receipt/event UUID");
  const pubRows = ctx.page.locator(".m09-table-scroll tbody tr").filter({ hasText: model.publication });
  same(ctx, "model_pub_single_delivery", await pubRows.count(), 1, "dom");
  await pubRows.first().getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
  ctx.interact("click", "查看原始回執與對帳", model.delivery);
  const delivHeader = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" });
  await textIncludes(ctx, "model_delivery_visible", delivHeader.filter({ hasText: model.delivery }), `交付 ${model.delivery}`);
  await textIncludes(ctx, "model_delivery_state", delivHeader, "目前狀態：delivered");
  await textEq(
    ctx,
    "model_delivery_receipt",
    ctx.page.getByText(`回執 ${liveReceipt.id} · 事件 ${liveReceipt.event_id}`, { exact: true }),
    `回執 ${liveReceipt.id} · 事件 ${liveReceipt.event_id}`,
  );
  ctx.check("model_delivery_content_sha", delivRow?.content_sha256 === model.content, model.content, delivRow?.content_sha256 ?? null, "data");

  const customerData = await observeJson(
    ctx,
    `/api/v1/customers/${standard.customer_id}/360`,
    () => ctx.visit("cms-operator", `/customers/${standard.customer_id}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "customer_360_visible", ctx.page.locator("#main"), standard.customer_id);
  const summaryBtn = ctx.page.locator("#main button[aria-pressed]").first();
  if (await summaryBtn.count() > 0) {
    await summaryBtn.click();
    ctx.interact("click", "查看實際摘要");
  }
  await ctx.after();
  ctx.item.original_ids = {
    customer_id: standard.customer_id,
    customer_version: customerData.customer.version,
    assessment_id: upgrade.assessment,
    application_id: upgrade.application_id,
    preceding_contract_id: standard.contract_id,
    contract_id: upgrade.contract_id,
    decision_id: model.decision,
    decision_event_id: model.event,
    report_version_id: model.version,
    report_version_number: versionData.version_number,
    signature_id: model.signature,
    bundle_manifest_sha256: model.bundle,
    publication_id: model.publication,
    delivery_id: model.delivery,
    receipt_id: liveReceipt.id,
    receipt_event_id: liveReceipt.event_id,
    content_sha256: model.content,
    evaluation_version: appData.evaluation_version,
    application_version: appData.application_version,
  };
}

async function runFlowStandard(ctx) {
  const { standard } = ctx.records;
  const custData = await observeJson(
    ctx,
    `/api/v1/customers/${standard.customer_id}/360`,
    () => ctx.visit("cms-operator", `/customers/${standard.customer_id}`),
  );
  await waitNotLoading(ctx.page);
  await ctx.before();
  await textIncludes(ctx, "standard_customer", ctx.page.locator("#main"), standard.customer_id);
  const summaryBtn = ctx.page.locator("#main button[aria-pressed]").first();
  if (await summaryBtn.count() > 0) {
    await summaryBtn.click();
    ctx.interact("click", "查看實際摘要");
  }

  const caseData = await observeJson(
    ctx,
    `/api/v1/service-cases/${standard.case_id}`,
    () => ctx.visit("analyst-signer", `/support/${standard.case_id}`),
  );
  await waitNotLoading(ctx.page);
  await waitTextInMain(ctx, "fulfillment_35_min", "35 分鐘");
  await waitTextInMain(ctx, "fulfillment_contract_service", standard.contract_service_id);
  const historyBtn = ctx.page.getByRole("button", { name: "案件歷程" }).first();
  if (await historyBtn.count() > 0) {
    await historyBtn.click();
    ctx.interact("click", "案件歷程");
  }
  await ctx.extra("f14");

  const initial = await visitF21(ctx, "service-supervisor", "/crm/funnel");
  const { data, filters } = await applyKpiPeriod(ctx, initial, { captureBefore: false });
  const costMetric = data.metrics.find(m => m.id === "service_cost_per_customer");
  ctx.check("standard_cost_metric_present", Boolean(costMetric), "service_cost_per_customer present", costMetric?.id ?? null, "data");
  const row = ctx.page.locator(".analytics > .analytics-table tbody tr")
    .filter({ has: ctx.page.getByText("每戶服務成本", { exact: true }) });
  await ctx.ensureVisibleInViewport(row.first(), "service_cost_per_customer");
  await textIncludes(ctx, "cost_unavailable_no_invented_rate", row.first(), "不可計算");
  const drillBtn = row.first().getByRole("button", { name: "查看每戶服務成本來源" });
  const drillDetail = await observeJson(
    ctx,
    `${metricsPath}/service_cost_per_customer/records`,
    () => drillBtn.click(),
    { ...filters, as_of: data.period.as_of, offset: 0 },
  );
  ctx.interact("click", "查看每戶服務成本來源");
  ctx.check(
    "standard_cost_has_m13_source",
    drillDetail.records.some(r => r.sources.some(s => s.module === "M13")),
    "M13 fulfilment source",
    drillDetail.records.map(r => r.sources.map(s => `${s.module}:${s.resource}`)),
    "data",
  );
  await textIncludes(ctx, "standard_cost_drill_visible", ctx.page.locator(".analytics-drill"), "每戶服務成本來源紀錄");
  await ctx.after();
  ctx.item.original_ids = {
    customer_id: standard.customer_id,
    customer_version: custData.customer.version,
    contract_id: standard.contract_id,
    case_id: standard.case_id,
    case_version: caseData?.version,
    contract_service_id: standard.contract_service_id,
    report_version_id: standard.report_version_id,
    metric_version: data.metric_version,
    source_version: costMetric?.source_version ?? null,
  };
}

async function runFlowPrivate(ctx) {
  const { private: priv } = ctx.records;
  await ctx.visit("member-portfolio-advisor", "/entitlements");
  await waitNotLoading(ctx.page);
  await ctx.before();
  const advisorHasContract = (await ctx.page.locator(`button[data-contract="${priv.contract}"]`).count()) > 0;

  let wsVersion = null;
  let authVersion = null;
  if (advisorHasContract) {
    const advisorWs = await observeJson(
      ctx,
      `/api/v1/member-portfolio-workspaces/${priv.contract}`,
      () => ctx.page.locator(`button[data-contract="${priv.contract}"]`).click(),
    );
    ctx.interact("click", "開啟親帶契約詳情");
    await waitNotLoading(ctx.page);
    await waitTextInMain(ctx, "advisor_sees_portfolio", priv.portfolio);
    wsVersion = advisorWs?.version ?? null;
    authVersion = advisorWs?.authorization?.version ?? null;

    await ctx.visit("member-portfolio-supervisor", "/entitlements");
    await waitNotLoading(ctx.page);
    await observeJson(
      ctx,
      `/api/v1/member-portfolio-workspaces/${priv.contract}`,
      () => ctx.page.locator(`button[data-contract="${priv.contract}"]`).click(),
    );
    ctx.interact("click", "主管開啟親帶契約詳情");
    await waitNotLoading(ctx.page);
    await waitTextInMain(ctx, "supervisor_sees_portfolio", priv.portfolio);
  } else {
    await textIncludes(ctx, "advisor_isolated_after_withdrawal", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
    await ctx.visit("member-portfolio-supervisor", "/entitlements");
    await waitNotLoading(ctx.page);
    await textIncludes(ctx, "supervisor_requires_auth_after_withdrawal", ctx.page.locator("#main"), "待會員確認資料用途");
  }

  await ctx.visit("member-b", "/entitlements");
  await waitNotLoading(ctx.page);
  const memberBtn = ctx.page.locator(`button[data-contract="${priv.contract}"]`);
  const memberWs = await observeJson(
    ctx,
    `/api/v1/member-portfolio-workspaces/${priv.contract}`,
    () => memberBtn.click(),
  );
  ctx.interact("click", "會員乙開啟親帶契約詳情");
  await waitNotLoading(ctx.page);
  wsVersion = memberWs.version;
  authVersion = memberWs.authorization.version;
  const authHist = ctx.page.locator("details").filter({ hasText: "授權履歷" }).first();
  if (await authHist.count() > 0) {
    await authHist.locator("summary").click();
    ctx.interact("click", "展開授權履歷");
    await textIncludes(ctx, "private_auth_history_visible", authHist, `版本 ${authVersion}`);
  }
  const reportHist = ctx.page.locator("details").filter({ hasText: "回報歷史" }).first();
  if (await reportHist.count() > 0) {
    await reportHist.locator("summary").click();
    ctx.interact("click", "展開回報歷史");
    await textIncludes(ctx, "private_adoption_not_execution", reportHist, "執行狀態未知");
  } else {
    await textIncludes(ctx, "private_execution_status_separated", ctx.page.locator("#main"), "執行狀態未知");
  }

  await ctx.visit("member-a", "/entitlements");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "member_a_isolated", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");

  const privVerData = await observeJson(
    ctx,
    `/api/v1/report-versions/${priv.version}`,
    () => ctx.visit("analyst", `/report-versions/${priv.version}/sign`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "private_version_visible", ctx.page.locator("#main"), priv.version);
  await textIncludes(ctx, "private_bundle_visible", ctx.page.locator("#main"), priv.bundle);
  same(ctx, "private_signature_id_data", privVerData?.signature_id, priv.signature, "data");

  const privDelivList = await observeJson(
    ctx,
    "/api/v1/deliveries",
    () => ctx.visit("delivery-operator", `/deliveries?publication=${priv.publication}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "private_delivery_visible", ctx.page.locator("#main"), priv.delivery);
  const matching = (privDelivList?.items || []).filter(r => r.publication_id === priv.publication);
  same(ctx, "private_single_recipient_delivery", matching.length, 1, "data");
  same(ctx, "private_recipient_is_member_b", matching[0]?.customer_id, priv.customer, "data");
  await ctx.after();
  ctx.item.original_ids = {
    contract_id: priv.contract,
    portfolio_ref: priv.portfolio,
    authorization_id: priv.authorization,
    authorization_version: authVersion,
    workspace_version: wsVersion,
    decision_id: priv.decision,
    report_version_id: priv.version,
    report_version_number: privVerData.version_number,
    bundle_manifest_sha256: priv.bundle,
    signature_id: priv.signature,
    publication_id: priv.publication,
    delivery_id: priv.delivery,
    content_sha256: priv.content,
    adoption_decision_id: priv.adoption_decision,
  };
}

async function runFlowSales(ctx) {
  const { sales, standard, upgrade } = ctx.records;
  const s01Initial = await observeJson(
    ctx,
    "/api/v1/crm/sources/S01",
    () => ctx.visit("sales-supervisor", "/crm/worklists"),
  );
  await waitNotLoading(ctx.page);
  await ctx.before();
  let observedRuleVersion = s01Initial?.active_rule ? `v${s01Initial.active_rule}` : null;
  await textIncludes(ctx, "worklist_s01_visible", ctx.page.locator("#main"), "S01");
  ctx.check("sales_source_S01_has_rule", Boolean(s01Initial?.active_rule), "active_rule >= 1", s01Initial?.active_rule ?? null, "data");
  for (const src of ["S02", "S03", "S04", "S05", "S06", "S07", "S01"]) {
    const tab = ctx.page.getByRole("button", { name: new RegExp(`^${src}\\b`) }).first();
    await tab.waitFor({ state: "visible" });
    const srcView = await observeJson(
      ctx,
      `/api/v1/crm/sources/${src}`,
      () => tab.click(),
    );
    ctx.interact("click", `切換來源 ${src}`);
    await waitNotLoading(ctx.page);
    if (src === "S01" && srcView?.active_rule) observedRuleVersion = `v${srcView.active_rule}`;
    ctx.check(`sales_source_${src}_has_rule`, Boolean(srcView?.active_rule), "active_rule >= 1", srcView?.active_rule ?? null, "data");
  }

  ctx.expectHttpStatus("GET", `/api/v1/crm/opportunities/${standard.opportunity_id}/source-case`, 404);
  const oppData = await observeJson(
    ctx,
    `/api/v1/crm/opportunities/${standard.opportunity_id}`,
    () => ctx.visit("sales", `/crm/opportunities/${standard.opportunity_id}`),
  );
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "sales_opportunity_visible", ctx.page.locator("#main"), "業務機會");
  await textIncludes(ctx, "sales_opportunity_converted", ctx.page.locator("#main"), "已轉換");
  same(ctx, "sales_opportunity_id_match", oppData?.id, standard.opportunity_id, "data");

  // M10 claimed this conversion on the standard application. The upgrade is a separate contract that follows it.
  const contracts = {};
  for (const [name, source] of [["standard", standard], ["upgrade", upgrade]]) {
    const contract = await observeJson(ctx, `/api/v1/contracts/${source.contract_id}`,
      () => ctx.visit("contract-operator", `/contracts/${source.contract_id}`));
    await waitNotLoading(ctx.page);
    same(ctx, `sales_${name}_contract_visible`, await readDlValue(ctx.page.locator("#main dl"), "契約編號"), source.contract_id);
    same(ctx, `sales_${name}_application_match`, contract.application_id, source.application_id, "data");
    same(ctx, `sales_${name}_customer_match`, contract.customer_id, oppData.customer_id, "data");
    contracts[name] = contract;
  }
  same(ctx, "sales_upgrade_follows_standard", contracts.upgrade.preceding_contract_id, standard.contract_id, "data");

  const cohortPath = "/api/v1/crm/sources/S01/cohorts";
  const [cohortResponse, metricsDoc] = await Promise.all([
    ctx.page.waitForResponse(matchAuth(cohortPath)),
    visitF21(ctx, "sales-supervisor", "/crm/funnel"),
  ]);
  same(ctx, "sales_cohorts_http", cohortResponse.status(), 200, "http");
  let cohorts = await cohortResponse.json();
  same(ctx, "sales_metric_mode", metricsDoc.mode, "module_data", "data");
  await waitNotLoading(ctx.page);
  const perfSection = ctx.page.locator("section[aria-label='原型 07 業務績效與篩選品質']");
  const s02PerfTab = perfSection.getByRole("button", { name: /^S02\b/ }).first();
  if (await s02PerfTab.count() > 0) {
    await observeJson(ctx, "/api/v1/crm/sources/S02/cohorts", () => s02PerfTab.click());
    ctx.interact("click", "切換 S02 績效");
    await waitNotLoading(ctx.page);
    const s01PerfTab = perfSection.getByRole("button", { name: /^S01\b/ }).first();
    cohorts = await observeJson(ctx, cohortPath, () => s01PerfTab.click());
    ctx.interact("click", "切回 S01 績效");
    await waitNotLoading(ctx.page);
  }
  await textIncludes(ctx, "funnel_screening_visible", ctx.page.locator("#main"), "篩選品質");
  ctx.check("sales_cohorts_source_s01", cohorts?.source === "S01", "S01", cohorts?.source ?? null, "data");

  const matureIndex = cohorts.cohorts.findIndex(c => c.denominator > 0 && c.success_rate != null);
  if (matureIndex >= 0) {
    const cohort = cohorts.cohorts[matureIndex];
    const section = perfSection.locator("section.m10-panel").nth(matureIndex);
    await textEq(ctx, "sales_cohort_version", section.locator("h3"), cohort.offer + "・v" + cohort.rule_number + "・" + cohort.month);
    await textEq(ctx, "sales_mature_cohort_visible", section.locator("tbody tr").first().locator("td").nth(1),
      cohortCounts(cohort));
  }
  for (const [id, check] of [
    ["same_source_upgrade_rate", "sales_upgrade_denominator_visible"],
    ["renewal_rate", "sales_renewal_denominator_visible"],
  ]) {
    const metric = metricsDoc.metrics.find(m => m.id === id);
    const { sample, error } = salesSample(metric);
    if (error) throw new Error(id + ": " + error);
    const row = ctx.page.locator(".analytics > .analytics-table tbody tr")
      .filter({ has: ctx.page.getByText(metric.title, { exact: true }) });
    // The whole cell, so that every group and its state stay on record beside the chosen sample.
    const whole = normalizeText(await row.locator("td").first().innerText());
    ctx.check(check.replace("_denominator_visible", "_metric_cell"), containsField(whole, "分母：" + metric.denominator_label),
      "includes 分母：" + metric.denominator_label, whole);
    if (!sample) {
      ctx.check(check.replace("_visible", "_missing"), !POSITIVE_DENOMINATOR_RE.test(whole), "no positive denominator", whole);
      continue;
    }
    const cell = sample.key
      ? row.locator("td:first-of-type > ul > li").nth(metric.groups.indexOf(sample))
      : row.locator("td").first().locator("small");
    const prefix = sample.key
      ? sample.key + " · " + amount(sample.value, metric.unit) + " · 分母 "
      : "分母：" + metric.denominator_label + " ";
    await ctx.ensureVisibleInViewport(cell, metric.title);
    // A group may have nested gap text and a drill-down button. Neither
    // supplies a denominator. The non-grouped KPI includes observation counts.
    const value = sample.key ? await cell.evaluate(el =>
      [...el.childNodes].filter(node => node.nodeType === 3).map(node => node.textContent).join("")
    ) : await cell.innerText();
    const tail = sample.key ? "" : " · 觀測 " + metric.observations + " · 待結果 " + metric.pending;
    same(ctx, check, normalizeText(value), normalizeText(prefix + amount(sample.denominator) + tail));
  }

  // Only the finance persona can see economics. Never reuse its masked KPIs.
  await visitF21(ctx, "finance-operator", "/crm/funnel");
  await waitNotLoading(ctx.page);
  const econ = await observeJson(
    ctx,
    "/api/v1/analytics/service-economics",
    () => ctx.page.locator(".analytics-controls").getByRole("button", { name: "套用" }).click(),
  );
  ctx.interact("click", "套用經營分析");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "sales_economics_visible", ctx.page.locator("#main"), "三條服務鏈的收入與成本");
  same(ctx, "sales_economics_mode", econ.mode, "module_data", "data");
  const salesCheck = verifyFlowSalesMetrics({ cohortsDoc: cohorts, metricsDoc, economicsDoc: econ, expectedSource: "S01" });
  ctx.item.original_ids = {
    opportunity_id: standard.opportunity_id,
    sales_s01: sales.S01,
    customer_id: standard.customer_id,
    application_id: standard.application_id,
    contract_id: standard.contract_id,
    upgrade_application_id: upgrade.application_id,
    upgrade_contract_id: upgrade.contract_id,
    rule_version: observedRuleVersion,
    currency: econ?.currency ?? null,
    economics_state: econ?.state ?? null,
    mature_cohort_denominator: salesCheck.matureCohortDenominator ?? null,
    mature_opportunity_ids: salesCheck.matureOpportunityIds ?? null,
    upgrade_denominator: salesCheck.upgradeDenominator ?? null,
    renewal_denominator: salesCheck.renewalDenominator ?? null,
    upgrade_label: metricsDoc.metrics.find(m => m.id === "same_source_upgrade_rate")?.denominator_label ?? null,
    renewal_label: metricsDoc.metrics.find(m => m.id === "renewal_rate")?.denominator_label ?? null,
    upgrade_group: salesCheck.upgradeGroup ?? null,
    renewal_group: salesCheck.renewalGroup ?? null,
    recognized_revenue: salesCheck.recognizedRevenue ?? null,
    total_cost: salesCheck.totalCost ?? null,
    service_contribution: salesCheck.contribution ?? null,
  };
  if (salesCheck.outcome === "failed") {
    throw new Error(`flow-sales business check failed: ${salesCheck.reason}`);
  }
  const total = title => ctx.page.locator(".analytics-economics tbody tr")
    .filter({ has: ctx.page.getByRole("rowheader", { name: title, exact: true }) }).locator("td").first();
  await textEq(ctx, "sales_recognized_revenue_visible", total("已認列收入"), amount(econ.consolidated?.recognized));
  await textEq(ctx, "sales_total_cost_visible", total("總服務成本"), amount(econ.total_cost));
  const contribution = total("服務貢獻");
  await textEq(ctx, econ.contribution == null ? "sales_contribution_missing" : "sales_contribution_visible",
    contribution, amount(econ.contribution));
  if (salesCheck.outcome === "not_run") {
    await ctx.after();
    ctx.setNotRun(salesCheck.reason, salesCheck.prerequisites);
    return;
  }
  await ctx.after();
}

// ---------------------------------------------------------------------------
// 4. Individual screens (F01..F21)
// ---------------------------------------------------------------------------
// M09 deliveries refer to a publication, never directly to a report version.
export function checkDraftIsolation(publications, deliveries, drafts) {
  const versions = new Map();
  assert.ok(publications.length && deliveries.length, "X5 missing control records");
  for (const item of publications) {
    assert.ok(item.id && item.report_version_id && !versions.has(item.id), "X5 missing or duplicate publication");
    versions.set(item.id, item.report_version_id);
  }
  const delivered = deliveries.map(row => {
    assert.ok(row.id && versions.has(row.publication_id), "X5 unknown delivery publication");
    return versions.get(row.publication_id);
  });
  return {
    published: drafts.some(id => publications.some(p => p.report_version_id === id)),
    delivered: drafts.some(id => delivered.includes(id)),
  };
}

function currentUpload(result, number) {
  const currentId = result?.report?.current_version_id;
  const versions = result?.versions?.filter(row => row.id === currentId);
  assert.ok(currentId && versions?.length === 1, "X5 missing unique current version");
  const [current] = versions;
  if (number !== undefined) assert.equal(current.version_number, number, "X5 unexpected upload number");
  assert.ok(Number.isSafeInteger(current.version) && current.version > 0, "X5 missing revision");
  return current;
}

export function verifyNeutralExport(rows, content) {
  const labels = { pending: "待處理", approved: "已通過", denied: "未通過" };
  assert.ok(rows.length > 0);
  const csv = ["申請 ID,檢核狀態", ...rows.map(row => {
    assert.ok(UUID_RE.test(row.application_id) && Object.hasOwn(labels, row.status));
    return row.application_id + "," + labels[row.status];
  })].join("\r\n");
  assert.ok(content.equals(Buffer.from("\uFEFF" + csv, "utf8")), "F16 unexpected neutral export columns or data");
  return sha256Hex(content);
}

// Company gates are separate from the TBD status on each document line.
export async function provePolicyReturn(ctx, policy) {
  const decision = policy.decision;
  assert.ok(policy.state === "returned" && decision?.decision === "return" && HEX64.test(policy.revision_sha256));
  assert.ok(Number.isInteger(policy.revision) && policy.revision > 0);
  for (const s of [policy.created_by, decision.actor_id, decision.at]) {
    assert.ok(typeof s === "string" && s.trim() && normalizeText(s) === s);
  }
  assert.notEqual(policy.created_by, decision.actor_id);
  const panel = ctx.page.locator("#main section").filter({
    has: ctx.page.getByRole("heading", { level: 4, name: "模型組合訊號訂閱", exact: true }),
  }).last();
  const matches = panel.locator("details").filter({
    has: ctx.page.getByText(policy.revision_sha256, { exact: true }),
  });
  assert.equal(await matches.count(), 2, "expected one document containing one target revision");
  const outer = matches.first();
  if (!await outer.evaluate(el => el.open)) await outer.locator("summary").first().click();
  const evidence = matches.last();
  if (!await evidence.evaluate(el => el.open)) await evidence.locator("summary").first().click();
  await textEq(ctx, "F17_reviewed_policy", evidence.getByText(policy.revision_sha256, { exact: true }), policy.revision_sha256);
  await textEq(ctx, "F17_maker", evidence.locator(":scope > summary"),
    `v${policy.revision} · 退回補正 · 提案人 ${policy.created_by}`);
  const record = evidence.locator(":scope > p").filter({ hasText: /^退修 · / });
  await record.waitFor({ state: "visible" });
  const firstLine = (await record.innerText()).split(/\r?\n/)[0];
  same(ctx, "F17_checker", normalizeText(firstLine), `退修 · ${decision.at} · ${decision.actor_id}`);
  Object.assign(ctx.item.original_ids, {
    policy_revision_sha256: policy.revision_sha256, policy_revision: policy.revision,
    policy_maker: policy.created_by, policy_checker: decision.actor_id, policy_returned_at: decision.at,
  });
}

export async function closedPolicyScopes(ctx, board) {
  const services = {
    model_signal_subscription: "模型組合訊號訂閱",
    dedicated_member_portfolio: "親帶會員專屬 Portfolio",
  };
  const gates = board.service_gates.items;
  assert.deepEqual(gates.map(row => row.service_scope).sort(), Object.keys(services).sort());
  const closed = new Set();
  for (const gate of gates) {
    const { service_scope: scope, company_status: status, customer_display_allowed: display,
      service_activation_allowed: activation } = gate;
    assert.ok(["approved", "TBD"].includes(status) && typeof display === "boolean" && typeof activation === "boolean");
    const panel = ctx.page.locator("#main section").filter({
      has: ctx.page.getByRole("heading", { level: 4, name: services[scope], exact: true }),
    }).last();
    const line = panel.locator(":scope > p");
    if (status === "TBD") {
      assert.ok(!display && !activation, "TBD service must be closed");
      await textEq(ctx, closed.size ? "F17_other_closed" : "F17_policy_tbd", line,
        "公司核定 TBD · 對客顯示 關閉 · 服務啟用 關閉");
      closed.add(scope);
    } else {
      await textEq(ctx, "F17_" + scope, line,
        `公司核定 已核定 · 對客顯示 ${display ? "已允許" : "關閉"} · 服務啟用 ${activation ? "已允許" : "關閉"}`);
    }
  }
  return closed;
}

// Run in the real page. Observe the loading commit before the worklist
// response can replace it. Leave the request and origin guard untouched.
export function observeReturnFocus(select) {
  const doc = select.ownerDocument;
  const state = { moved: false };
  state.observer = new doc.defaultView.MutationObserver(() => {
    const heading = doc.querySelector('#main .worklist-state[aria-busy="true"] h3');
    if (heading?.textContent !== "正在載入我的工作" || !heading.getClientRects().length) return;
    state.observer.disconnect();
    select.focus();
    state.moved = doc.activeElement === select;
  });
  state.observer.observe(doc.querySelector("#main"), { childList: true, subtree: true });
  return state;
}

// Keep checking the other authorized tabs and the denied view even if a
// previous tab left rows behind. The count mismatch must still fail F13.
export function recordCustomerRows(item, source, actual) {
  const expected = source.items.length;
  assert.ok(expected > 0);
  const passed = actual === expected;
  item.assertions.push({ check: "F13_rows_" + source.source, kind: "dom", expected, actual, passed });
  if (passed) return null;
  return new ProductDefectError(
    `Customer 360 ${source.source}: summary has ${expected} records but the detail renders ${actual} rows`,
    {
      productCard: "UX4-PROFILE",
      productFile: "apps/admin/src/features/customer_identity_application/Customer360.tsx",
      devFixCommit: "2dadb61e3369e38799bd83a56ffae95be15f2ca6",
      expected, actual,
    },
  );
}

async function runScreen(ctx) {
  const { standard, upgrade, support, finance, model, private: priv, recovery, catalog, draft, conflict, material, audit, sales } = ctx.records;
  switch (ctx.item.id) {
    case "F01": {
      await ctx.visit("service-agent", "/work");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const filter = ctx.page.getByRole("combobox", { name: "顯示狀態" });
      await filter.selectOption("completed");
      ctx.interact("select", "顯示狀態", "completed");
      await waitNotLoading(ctx.page);
      let cards = ctx.page.getByRole("article");
      let selectedFilter = "completed";
      if ((await cards.count()) === 0) {
        await filter.selectOption("all");
        ctx.interact("select", "顯示狀態", "all");
        selectedFilter = "all";
        await waitNotLoading(ctx.page);
      }
      await cards.first().waitFor({ state: "visible" });
      const row = cards.last();
      const targetId = await row.getAttribute("id");
      const openBtn = row.getByRole("button", { name: "開啟工作" });
      await openBtn.scrollIntoViewIfNeeded();
      await openBtn.focus();
      const savedY = await ctx.page.evaluate(() => Math.round(window.scrollY));
      let caseVersion = null;
      let openedCaseId = support.case_id;
      if (targetId?.startsWith("support:")) {
        openedCaseId = targetId.slice("support:".length);
        const detailResp = await observeJson(
          ctx,
          `/api/v1/service-cases/${openedCaseId}`,
          () => openBtn.press("Enter"),
        );
        caseVersion = detailResp?.version;
      } else {
        await openBtn.press("Enter");
      }
      ctx.interact("keyboard", "開啟工作", "Enter");
      await waitNotLoading(ctx.page);
      const backBtn = ctx.page.getByRole("button", { name: "返回原工作清單", exact: true });
      await backBtn.waitFor({ state: "visible" });
      await backBtn.click();
      ctx.interact("click", "返回原工作清單");
      await ctx.page.waitForURL(url => url.hash === "#/work");
      await ctx.page.waitForFunction(
        ({ id, y }) => document.activeElement?.id === id && Math.abs(window.scrollY - y) <= 2,
        { id: targetId, y: savedY },
        { timeout: 10000 },
      );
      same(ctx, "F01_filter_preserved", await filter.inputValue(), selectedFilter, "dom");
      const focusRestored = await ctx.page.evaluate(({ id, y }) => document.activeElement?.id === id && Math.abs(window.scrollY - y) <= 2, { id: targetId, y: savedY });
      same(ctx, "F01_return_focus_scroll", focusRestored, true, "dom");
      await textIncludes(ctx, "F01_visible", ctx.page.locator("#main"), "我的工作");
      await ctx.extra("return");
      const reopened = await observeJson(ctx, "/api/v1/service-cases/" + openedCaseId, () => openBtn.click());
      assert.equal(reopened.version, caseVersion);
      await ctx.page.locator(".ux-service-stack header").first().waitFor();
      const identity = ctx.page.locator(".identity select");
      const focus = await identity.evaluateHandle(observeReturnFocus);
      try {
        await observeJson(ctx, "/api/v1/work-items", () => backBtn.click());
        ctx.interact("click", "再次返回原工作清單");
        await openBtn.waitFor();
        same(ctx, "F01_focus_during_loading", await focus.evaluate(state => state.moved), true);
        ctx.interact("keyboard", "載入時主動移焦至身分選單");
        same(ctx, "F01_user_focus", await identity.evaluate(el => document.activeElement === el), true);
      } finally {
        await focus.evaluate(state => state.observer.disconnect());
        await focus.dispose();
      }
      await ctx.extra("focus");

      // Workbench actions live in the linked M13 workspace. Use the
      // manual fixture's distinct return and assign records.
      const historyPath = "/api/v1/service-cases/" + support.case_id + "/responses";
      const history = await observeJson(ctx, historyPath,
        () => ctx.visit("service-agent-2", "/support/" + support.case_id));
      const original = history.items.find(r => r.draft?.id === support.draft)?.draft;
      assert.equal(original.case_id, support.case_id);
      assert.ok(original.allowed_actions.includes("approve_service_response_draft"));
      const rowDraft = ctx.page.locator("li").filter({
        has: ctx.page.getByText("草稿 " + original.id, { exact: true }),
      });
      await textEq(ctx, "F01_draft", rowDraft.locator("strong"), "草稿 " + original.id);
      await rowDraft.getByLabel("覆核結果").selectOption("reject");
      await rowDraft.getByLabel("覆核理由").fill("needs_revision");
      let review;
      const refreshed = await observeJson(ctx, historyPath, async () => {
        review = await waitApiPostWithEtag(ctx, "/api/v1/service-response-drafts/" + original.id + "/approval",
          () => rowDraft.getByRole("button", { name: "記錄覆核" }).click(), 201);
      });
      ctx.interact("click", "退回客服草稿", original.id);
      const approval = refreshed.items.find(r => r.approval?.id === review.body.id)?.approval;
      assert.equal(approval.draft_id, original.id);
      assert.equal(approval.decision, "reject");
      assert.equal(approval.draft_content_sha256, sha256Hex(Buffer.from(original.text)));
      same(ctx, "F01_approval_id", approval.id, review.body.id, "data");
      const revised = refreshed.items.find(r => r.draft?.id === original.id)?.draft;
      assert.equal(revised.version, original.version + 1);
      await ctx.page.getByRole("button", { name: "案件歷程", exact: true }).click();
      ctx.interact("click", "查原草稿核定");
      const log = ctx.page.locator('section[aria-labelledby="response-timeline"] li').filter({ hasText: "草稿核定" });
      await textEq(ctx, "F01_returned", log.locator("p"), "reject · human_reviewed");
      await ctx.extra("returned");

      const path = "/api/v1/service-cases/" + support.complaint;
      const complaint = await observeJson(ctx, path, () => ctx.visit("service-supervisor", "/support/" + support.complaint));
      assert.equal(complaint.state, "waiting_internal");
      const assignee = complaint.eligible_handlers[0].actor_id;
      const form = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "核對並指派" }) });
      await form.locator("select[name=handler]").selectOption(assignee);
      await form.locator("input[name=reason]").fill("independent_handler");
      const assigned = await observeJson(ctx, path, () => waitApiPostWithEtag(ctx, path + "/assignment",
        () => form.getByRole("button", { name: "核對並指派" }).click(), 200));
      ctx.interact("click", "獨立承辦申訴", support.complaint);
      assert.equal(assigned.assignee_id, assignee);
      assert.equal(assigned.version, complaint.version + 1);
      await textIncludes(ctx, "F01_assigned", ctx.page.locator(".ux-service-stack header").filter({ hasText: assignee }), assignee);
      await ctx.after();
      ctx.item.original_ids = {
        case_id: openedCaseId, case_version: caseVersion, support_case_id: support.case_id,
        draft_id: original.id, draft_version: original.version, returned_version: revised.version,
        draft_sha256: approval.draft_content_sha256, approval_id: approval.id,
        complaint_id: complaint.id, assignee_id: assignee,
        before_version: complaint.version, complaint_version: assigned.version,
      };
      break;
    }
    case "F02": {
      const path = "/api/v1/catalog/portfolios";
      const load = role => observeJson(ctx, path, () => ctx.visit(role, "/catalog"));
      const list = await load("research-supervisor");
      await ctx.before();
      await textEq(ctx, "F02_visible", ctx.page.locator("#portfolio-catalog-title"), "模型 Portfolio Catalog");
      const row = v => ctx.page.locator(".catalog-workbench tbody tr").filter({ hasText: new RegExp("快照 v" + v + "(?![0-9])") });
      const snapshots = catalog.map(c => list.items.find(item => item.id === c.id));
      const [prior, current] = snapshots;
      assert.equal(prior.listing_state, "quarantined");
      assert.equal(current.listing_state, "pending_product");
      ctx.check("F02_isolated_id", UUID_RE.test(prior.id) && prior.id !== current.id, "distinct quarantined catalog UUID", prior.id, "data");
      const ids = { catalog_id: current.id, isolated_id: prior.id };
      for (const [i, snapshot] of snapshots.entries()) {
        const v = i + 1;
        assert.equal(snapshot.snapshot_version, v);
        const evidence = row(v).locator("xpath=following-sibling::tr[1]").locator("details");
        await evidence.locator("summary").click();
        ctx.interact("click", "核對來源、績效與對客說明", "v" + v);
        const prefix = "F02_v" + v;
        ids[prefix + "_sha256"] = snapshot.source_snapshot_sha256;
        ids[prefix + "_disclosure"] = snapshot.description_version + "・" + snapshot.risk_disclosure_version;
        await textEq(ctx, prefix + "_digest", evidence.locator("code"), snapshot.source_snapshot_sha256);
        same(ctx, prefix + "_disclosure", await readDlValue(evidence, "說明與風險揭露版次"), ids[prefix + "_disclosure"]);
        same(ctx, prefix + "_risk", (await readDlValue(evidence, "風險等級")).split("・")[0],
          ({ low: "低", moderate: "中", high: "高", very_high: "極高" })[snapshot.risk_level]);
        await ctx.extra("snapshot-" + v);
      }
      same(ctx, "F02_quarantined", await row(1).getByRole("button").count(), 0);
      await textEq(ctx, "F02_quarantined_state", row(1).locator("strong"), "來源／績效隔離");
      await textEq(ctx, "F02_pending_product", row(2).locator("strong"), "待產品核對");
      await textEq(ctx, "F02_listing_pending_product", row(2).locator("td").nth(3), "尚未上架");
      let last = current;
      for (const [role, action, button, state, label] of [
        ["product-operator", "product_verified", "產品核對完成", "pending_research", "待研究核對"],
        ["research-supervisor", "research_verified", "研究核對完成", "pending_compliance", "待法遵核准"],
        ["compliance-reviewer", "compliance_approved", "法遵核准上架", "approved", "已核准上架"],
        ["product-operator", "pause", "暫停上架", "paused", "已暫停"],
      ]) {
        const next = (await load(role)).items.find(it => it.id === current.id);
        assert.equal(next.version, last.version);
        ids[action + "_version"] = next.version;
        ctx.page.once("dialog", dialog => dialog.accept("f02_" + action));
        const updates = await observeJson(ctx, path, () => waitApiPostWithEtag(ctx, path + "/" + current.id + "/reviews",
          () => row(2).getByRole("button", { name: button, exact: true }).click(), 200));
        ctx.interact("click", button, current.id);
        last = updates.items.find(it => it.id === current.id);
        assert.equal(last.version, next.version + 1);
        assert.equal(last.listing_state, state);
        assert.equal(last.source_snapshot_sha256, current.source_snapshot_sha256);
        assert.equal(last.published_listing_version, state === "approved" ? 2 : null);
        ids[action + "_evidence_id"] = last.reviews.at(-1).evidence_ref;
        await textEq(ctx, "F02_" + state, row(2).locator("strong"), label);
        await textEq(ctx, "F02_listing_" + state, row(2).locator("td").nth(3), state === "approved" ? "v2" : "尚未上架");
        await ctx.extra(state);
      }
      ctx.item.original_ids = { ...ids, version: last.version };
      await ctx.after();
      break;
    }
    case "F03": {
      const assess = await observeJson(
        ctx,
        `/api/v1/suitability-assessments/${upgrade.assessment}`,
        () => ctx.visit("suitability-reviewer", `/suitability/assessments/${upgrade.assessment}`),
      );
      void assess;
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F03_visible", ctx.page.locator("#main"), "適合度詳情");
      const matchingSection = ctx.page.locator("section[aria-labelledby='matching-title']");
      const customerInput = matchingSection.getByLabel("客戶 ID");
      await customerInput.waitFor({ state: "visible" });
      await customerInput.fill(standard.customer_id);
      ctx.interact("fill", "F03 客戶 ID", standard.customer_id);
      const matchView = await observeJson(
        ctx,
        `/api/v1/customers/${standard.customer_id}/portfolio-matching`,
        () => matchingSection.getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "F03 查詢匹配");
      await waitNotLoading(ctx.page);
      await customerInput.focus();
      await ctx.page.keyboard.press("Tab");
      ctx.interact("keyboard", "F03 鍵盤篩選切換", "Tab");
      const compareTable = matchingSection.locator("table").filter({ hasText: "模型組合比較" });
      const compareRows = compareTable.locator("tbody tr");
      await compareRows.first().waitFor({ state: "visible" });
      const rowCount = await compareRows.count();
      const candidates = Array.isArray(matchView?.candidates) ? matchView.candidates : [];
      assert.equal(rowCount, candidates.length, `F03 candidate row count mismatch: DOM=${rowCount} API=${candidates.length}`);
      const observedRows = [];
      for (let i = 0; i < rowCount; i++) {
        const tr = compareRows.nth(i);
        const name = normalizeText(await tr.locator("td").nth(0).locator("strong").innerText());
        const statusReason = normalizeText(await tr.locator("td").nth(2).innerText());
        const cand = candidates[i];
        const expectedStatus = MATCHING_STATE_LABELS[cand.state] ?? cand.state;
        const expectedReason = MATCHING_REASON_LABELS[cand.reason] ?? cand.reason;
        assert.equal(name, cand.name, `F03 row[${i}] model name mismatch: ${name} !== ${cand.name}`);
        assert.equal(
          statusReason,
          `${expectedStatus} · ${expectedReason}`,
          `F03 row[${i}] (${name}) status/reason mismatch: ${statusReason}`,
        );
        observedRows.push({ cand, name, statusReason, expectedStatus, expectedReason });
      }
      const elig = observedRows.find(r => r.cand.state === "eligible");
      const excl = observedRows.find(r => r.cand.state === "excluded");
      const rev = observedRows.find(r => r.cand.state === "needs_review");
      assert.ok(elig && excl && rev, "F03 missing one of eligible / excluded / needs_review rows in current comparison table");
      assert.equal(new Set([elig.name, excl.name, rev.name]).size, 3, "F03 state rows must belong to distinct models");
      same(ctx, "F03_eligible_visible", `${elig.name} · ${elig.statusReason}`, `${elig.cand.name} · 符合資格 · ${elig.expectedReason}`, "dom");
      same(ctx, "F03_exclusion_visible", `${excl.name} · ${excl.statusReason}`, `${excl.cand.name} · 已排除 · ${excl.expectedReason}`, "dom");
      same(ctx, "F03_needs_review_visible", `${rev.name} · ${rev.statusReason}`, `${rev.cand.name} · 需釐清 · ${rev.expectedReason}`, "dom");
      await ctx.ensureVisibleInViewport(compareTable, "F03 模型組合比較", "center");
      await ctx.after();
      ctx.item.original_ids = {
        assessment_id: upgrade.assessment,
        customer_id: standard.customer_id,
        evaluation_version: matchView.evaluation_version,
        eligible_model: elig.name,
        excluded_model: excl.name,
        needs_review_model: rev.name,
      };
      break;
    }
    case "F04": {
      const path = "/api/v1/decision-cases";
      const inbox = await observeJson(ctx, path, () => ctx.visit("research-supervisor", "/research/candidates/decision-inbox"));
      const panel = ctx.page.locator(".decision-detail");
      async function openCase(id) {
        const rows = inbox.items.filter(r => r.id === id);
        assert.equal(rows.length, 1);
        const event = rows[0].event_id;
        assert.equal(inbox.items.filter(r => r.event_id === event).length, 1);
        const detail = await observeJson(ctx, path + "/" + id,
          () => ctx.page.getByRole("button", { name: event, exact: true }).click());
        ctx.interact("click", "開啟決策", event);
        assert.equal(detail.id, id);
        assert.equal(detail.event.event_id, event);
        await panel.getByText(detail.event.payload_sha256, { exact: true }).waitFor();
        return detail;
      }
      const isolated = await openCase(conflict.decision);
      await ctx.before();
      assert.equal(isolated.event.event_id, conflict.event);
      assert.equal(isolated.conflict_pending, true);
      await textIncludes(ctx, "F04_visible", panel.locator(".decision-ids"), "異 hash 隔離中");
      await textEq(ctx, "F04_source", panel.getByText(isolated.event.payload_sha256, { exact: true }), isolated.event.payload_sha256);
      same(ctx, "F04_cannot_take", await panel.locator("option[value=take]").count(), 0);
      const change = isolated.changes.find(r => r.instrument.instrument_code === isolated.event.instrument.instrument_code);
      const cells = panel.locator("tbody tr").filter({ hasText: change.instrument.instrument_code }).locator("td");
      await textEq(ctx, "F04_before", cells.nth(0), change.before_pct + "%");
      await textEq(ctx, "F04_after", cells.nth(1), change.after_pct + "%");
      await panel.getByRole("button", { name: "返回佇列" }).click();
      await panel.waitFor({ state: "detached" });

      const id = ctx.records.return;
      let decision = await openCase(id);
      assert.ok(decision.allowed_actions.includes("return_to_source"));
      const ids = { conflict_decision: conflict.decision, conflict_sha256: isolated.event.payload_sha256,
        return_decision: id, event_id: decision.event.event_id, before_pct: change.before_pct + "%", after_pct: change.after_pct + "%" };
      for (const action of ["reopen", "supplement", "assign_research"]) {
        assert.ok(decision.allowed_actions.includes(action));
        const command = panel.locator(".decision-command");
        await command.getByLabel("選擇操作").selectOption(action);
        if (action === "assign_research") {
          ids.analyst_id = decision.eligible_analysts[0].actor_id;
          await command.getByLabel("接手分析師").selectOption(ids.analyst_id);
        }
        await command.getByLabel("操作原因").fill("f04_" + action);
        ids[action + "_version"] = decision.version;
        const resource = path + "/" + id;
        decision = await observeJson(ctx, resource, () => waitApiPostWithEtag(ctx, resource + "/actions",
          () => command.getByRole("button", { name: "確認送出" }).click(), 200));
        ctx.interact("click", action, id);
        assert.equal(decision.id, id);
        assert.equal(decision.version, ids[action + "_version"] + 1);
        assert.equal(decision.event.event_id, ids.event_id);
        assert.equal(decision.timeline.at(-1).action, action);
        if (action !== "assign_research") {
          await command.locator("legend").filter({ hasText: "案件 v" + decision.version + " 操作" }).waitFor();
        }
      }
      assert.equal(decision.assigned_analyst_id, ids.analyst_id);
      const eventDd = await readDlValue(panel.locator(".decision-facts").first(), "Event ID／來源版次");
      same(ctx, "F04_event_visible", eventDd.split(" · ")[0], ids.event_id, "dom");
      await textEq(ctx, "F04_assigned", panel.getByText("已指派分析師 " + ids.analyst_id, { exact: true }), "已指派分析師 " + ids.analyst_id);
      const reviewLink = panel.locator('a[href="#/reviews/' + decision.review_case_id + '"]');
      await textEq(ctx, "F04_review", reviewLink, "開啟研究覆核案件");
      same(ctx, "F04_review_href", await reviewLink.getAttribute("href"), "#/reviews/" + decision.review_case_id, "dom");
      const timeline = panel.locator("details").filter({ hasText: "處理紀錄" });
      await timeline.locator("summary").click();
      ctx.interact("click", "驗證處理紀錄");
      same(ctx, "F04_received_once", await timeline.locator("li").filter({ hasText: "驗證收件" }).count(), 1);
      await textEq(ctx, "F04_history", timeline.locator("li").last().locator("p"), "f04_assign_research");
      ctx.item.original_ids = { ...ids, review_case_id: decision.review_case_id, version: decision.version };
      await ctx.after();
      break;
    }
    case "F05": {
      await observeJson(
        ctx,
        `/api/v1/review-cases/${draft}`,
        () => ctx.visit("analyst", `/reviews/${draft}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await waitTextInMain(ctx, "F05_visible", draft);
      const downloadBtn = ctx.page.getByRole("button", { name: "下載原研究文件" });
      await downloadBtn.waitFor({ state: "visible" });
      const [download] = await Promise.all([
        ctx.page.waitForEvent("download"),
        downloadBtn.click(),
      ]);
      ctx.interact("click", "下載原研究文件");
      const { sha256: dlSha, bytes: dlBytes } = await ctx.readStreamSha256(download);
      ctx.check("f05_source_download_sha256", HEX64.test(dlSha) && dlBytes > 0, "64-hex sha256 and bytes > 0", { sha256: dlSha, bytes: dlBytes });

      const { body: wbInit, etagVersion: uploadVersion } = await observeJsonWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-workbench`,
        () => ctx.page.reload(),
      );
      await waitNotLoading(ctx.page);
      const uploadPath = join(ctx.uploadDir, "f05-revision.md");
      writeFileSync(uploadPath, "# F05 修訂版本\n\n已核對來源數據並更新風險提示。\n", "utf8");
      const fileInput = ctx.page.locator("input[name='file']");
      await fileInput.waitFor({ state: "visible" });
      if (!wbInit?.report) {
        await ctx.page.locator("input[name='title']").fill("UX4 F05 修訂研究");
        const marketInput = ctx.page.locator("input[name='market']");
        if (!(await marketInput.inputValue())) await marketInput.fill("TWSE");
        const codeInput = ctx.page.locator("input[name='instrument_code']");
        if (!(await codeInput.inputValue())) await codeInput.fill("2330");
      }
      await fileInput.setInputFiles(uploadPath);
      await ctx.page.locator("textarea[name='change_summary']").fill("F05 修訂與版本比較");
      await ctx.page.locator("textarea[name='signal_text']").fill("合成對客訊號修訂文案");
      const uploaded = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions`,
        () => ctx.page.getByRole("button", { name: "上傳並建立新版本" }).click(),
        201,
      );
      ctx.interact("file_upload", "上傳修訂版本");
      await waitNotLoading(ctx.page);
      const latestVer = currentUpload(uploaded.body);
      const latestVerId = latestVer.id;
      await waitTextInMain(ctx, "f05_diff_visible", "版本比較");

      // Independent professional review
      await ctx.visit("analyst-reviewer", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      const profForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await profForm.waitFor({ state: "visible" });
      await profForm.locator("select[name='review_type']").selectOption("professional").catch(() => {});
      await profForm.getByLabel("覆核結果").selectOption("approve");
      for (const box of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
        await profForm.locator(`input[name='${box}']`).check();
      }
      await profForm.locator("textarea[name='note']").fill("F05 獨立專業覆核通過");
      const profRes = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${latestVerId}/review`,
        () => profForm.getByRole("button", { name: "送出覆核" }).click(),
        201,
      );
      ctx.interact("click", "送出獨立專業覆核");
      await waitNotLoading(ctx.page);

      // Independent compliance review
      ctx.expectHttpStatus("GET", "/api/v1/decision-cases", 403);
      ctx.expectHttpStatus("GET", `/api/v1/review-cases/${draft}`, 403);
      await ctx.visit("compliance-reviewer", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      const compForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await compForm.waitFor({ state: "visible" });
      await compForm.locator("select[name='review_type']").selectOption("compliance").catch(() => {});
      await compForm.getByLabel("覆核結果").selectOption("approve");
      for (const box of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
        await compForm.locator(`input[name='${box}']`).check();
      }
      await compForm.locator("textarea[name='note']").fill("F05 獨立法遵覆核通過");
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${latestVerId}/review`,
        () => compForm.getByRole("button", { name: "送出覆核" }).click(),
        201,
      );
      ctx.interact("click", "送出獨立法遵覆核");
      await waitNotLoading(ctx.page);

      // Observe the simulated signer's preview for this upload only. The
      // runner never exercises a professional's signature authority.
      const previewVer = await observeJson(
        ctx,
        `/api/v1/report-versions/${latestVerId}`,
        () => ctx.visit("analyst-signer", `/report-versions/${latestVerId}/sign`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "f05_signer_preview_visible", ctx.page.locator("#main"), latestVerId);
      await ctx.extra("draft-preview");
      // The fixed manual guide has a separate already-signed model. A
      // signature on that model cannot authorize the edited draft.
      const signed = await observeJson(ctx, "/api/v1/report-versions/" + model.version,
        () => ctx.visit("analyst", "/report-versions/" + model.version + "/sign"));
      assert.notEqual(model.version, latestVerId);
      assert.equal(signed.signature_id, model.signature);
      assert.equal(signed.signed_file_sha256, model.signed_sha256);
      assert.equal(signed.bundle_manifest_sha256, model.bundle);
      assert.equal(signed.report_content_sha256, model.report_sha256);
      await textIncludes(ctx, "f05_signed_version", ctx.page.locator("#main"), model.version);
      await textIncludes(ctx, "f05_signed_bundle", ctx.page.locator("#main"), model.bundle);
      await textIncludes(ctx, "f05_signed_report", ctx.page.locator("#main"), model.report_sha256);
      ctx.item.original_ids = {
        review_case_id: draft, uploaded_version_id: latestVerId, upload_version: uploadVersion,
        professional_version: currentUpload(profRes.body).version,
        report_version_number: previewVer.version_number, source_download_sha256: dlSha,
        review_version: latestVer.version, report_version_id: model.version,
        signature_id: signed.signature_id, signed_file_sha256: signed.signed_file_sha256,
        bundle_manifest_sha256: signed.bundle_manifest_sha256, report_sha256: signed.report_content_sha256,
        draft_state: previewVer.state, draft_signature_id: previewVer.signature_id,
        draft_signed_sha256: previewVer.signed_file_sha256,
      };
      await ctx.after();
      // This runner uploads the revision itself and never signs for a professional, so no receipt can exist yet.
      assert.equal(previewVer.signature_id, null, "F05 revision signed outside this run");
      assert.equal(previewVer.signed_file_sha256, null, "F05 revision has a signed file from outside this run");
      ctx.setNotRun("已分查本輪異人覆核草稿與合成已簽模型包。草稿缺同版合資格模擬簽署回執",
        ["本次修訂版的簽署回執，其他報告不可替代"]);
      break;
    }
    case "F06": {
      let work;
      const source = await observeJson(ctx, "/api/v1/crm/sources/S01", async () => {
        work = await observeJson(ctx, "/api/v1/crm/worklists", () => ctx.visit("sales", "/crm/worklists"));
      });
      await waitNotLoading(ctx.page);
      await ctx.before();
      const rule = source.active_rule;
      assert.ok(Number.isInteger(rule) && rule > 0);
      await ctx.page.getByLabel("篩選已處理結果的規則版本").selectOption(String(rule));
      ctx.interact("select", "S01 規則版本", String(rule));
      await textIncludes(ctx, "F06_visible", ctx.page.locator("#main"), "新客有效留資／行銷聯絡");
      const matches = source.decisions.filter(row => row.rule_number === rule && row.consent_evidence_id && row.opportunity_id);
      const index = work.items.findIndex(item => !item.owner_id && item.allowed_actions.includes("set_next_action")
        && matches.some(row => row.opportunity_id === item.opportunity_id && row.customer_id === item.customer_id));
      if (index < 0) {
        const unassignedCount = work.items.filter(item => !item.owner_id).length;
        const sampleAssigned = work.items.find(item => item.owner_id && item.opportunity_id) ?? null;
        ctx.item.original_ids = {
          source: "S01",
          active_rule: rule,
          rule_version: `v${rule}`,
          worklist_total: work.items.length,
          unassigned_worklist_count: unassignedCount,
          s01_consented_decisions_count: matches.length,
          sample_assigned_opportunity_id: sampleAssigned?.opportunity_id ?? null,
          sample_assigned_owner_id: sampleAssigned?.owner_id ?? null,
          claimable_opportunity_id: null,
          f06_handoff_reason: "apps/api/src/modules/crm/ux_sources.py:405-417 generate_source always assigns an owner; no public API creates an unassigned S01 opportunity.",
        };
        same(ctx, "f06_claimable_s01_count", index + 1, 0, "data");
        await ctx.after();
        ctx.setNotRun("無具同意證據、連結 S01 商機且允許認領的未指派待辦", ["可認領的 S01 商機及同意證據"]);
        break;
      }
      const target = work.items[index];
      const id = target.opportunity_id;
      const consent = matches.find(row => row.opportunity_id === id).consent_evidence_id;
      const candidate = ctx.page.locator("tr").filter({ has: ctx.page.locator(`a[href="#/crm/opportunities/${id}"]`) });
      await textEq(ctx, "F06_consent", candidate.locator("td").nth(4), consent.slice(0, 8));
      const rows = ctx.page.locator("section[aria-labelledby='worklist-table'] tbody tr");
      const row = rows.nth(index);
      const whole = async locator => normalizeText(await locator.innerText());
      const listed = await whole(candidate);
      ctx.check("F06_candidate_row", listed.endsWith(" 開啟 " + id.slice(0, 8)), "includes 開啟 " + id.slice(0, 8), listed);
      const before = await whole(row);
      ctx.check("F06_row_before", before.includes(" 未指派 "), "includes " + target.customer_id.slice(0, 8) + "…", before);
      await textEq(ctx, "F06_before", row.locator("td").nth(5), "未指派");
      const path = "/api/v1/crm/opportunities/" + id;
      let original, assigned;
      const refreshed = await observeJson(ctx, "/api/v1/crm/worklists", async () => {
        original = await observeJsonWithEtag(ctx, path, async () => {
          assigned = await waitApiPostWithEtag(ctx, path + "/next-actions",
            () => row.getByRole("button", { name: "認領", exact: true }).click(), 201);
        });
      });
      ctx.interact("click", "認領同意聯絡商機", id);
      const owner = assigned.body.owner_id;
      const claimed = refreshed.items.findIndex(item => item.id === target.id && item.opportunity_id === id && item.owner_id === owner);
      assert.ok(owner && claimed >= 0);
      const after = await whole(rows.nth(claimed));
      ctx.check("F06_row_after", after.includes(" " + owner.slice(0, 8) + "… "), "includes " + owner.slice(0, 8) + "…", after);
      await textEq(ctx, "F06_claimed", rows.nth(claimed).locator("td").nth(5), owner.slice(0, 8) + "…");
      ctx.item.original_ids = {
        active_rule: rule, work_item_id: target.id, customer_id: target.customer_id,
        claimable_opportunity_id: id,
        opportunity_id: id, consent_evidence_id: consent, owner_id: owner, rule_version: `v${rule}`,
        before_version: original.etagVersion, opportunity_version: assigned.etagVersion,
      };
      await ctx.after();
      break;
    }
    case "F07": {
      await ctx.page.evaluate(() => {
        try { window.sessionStorage.removeItem("longhao.crm.source"); } catch {}
      }).catch(() => {});
      const s01 = await observeJson(ctx, "/api/v1/crm/sources/S01/cohorts", () => ctx.visit("sales-supervisor", "/crm/funnel"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F07_visible", ctx.page.locator("#main"), "績效");
      const perfSection = ctx.page.locator("section[aria-label='原型 07 業務績效與篩選品質']");
      const s02Tab = perfSection.getByRole("button", { name: /^S02\b/ }).first();
      let restored;
      if (await s02Tab.count() > 0) {
        await observeJson(ctx, "/api/v1/crm/sources/S02/cohorts", () => s02Tab.click());
        ctx.interact("click", "切換 S02 績效");
        await waitNotLoading(ctx.page);
        restored = await observeJson(ctx, "/api/v1/crm/sources/S01/cohorts", () => perfSection.getByRole("button", { name: /^S01\b/ }).first().click());
        ctx.interact("click", "切回 S01 績效");
        await waitNotLoading(ctx.page);
      }
      const i = restored?.cohorts.findIndex(row => row.denominator > 0 && row.success_rate !== null) ?? -1;
      if (i < 0) {
        await ctx.after();
        ctx.setNotRun("缺可切回的 S01 成熟群組", ["同方案、版本與月份的成熟樣本"]);
        break;
      }
      const cohort = restored.cohorts[i];
      const previous = s01.cohorts.find(row => ["offer", "month", "rule_number", "segment", "campaign"]
        .every(key => row[key] === cohort[key]));
      assert.ok(previous, "F07 matching pre-switch S01 cohort missing");
      assert.equal(cohort.sample, cohort.denominator);
      assert.equal(cohort.assigned, cohort.sample + cohort.immature);
      assert.ok(Array.isArray(cohort.opportunity_ids)
        && new Set(cohort.opportunity_ids).size === cohort.assigned
        && cohort.opportunity_ids.every(id => UUID_RE.test(String(id))),
        "F07 mature cohort must carry unique assigned opportunity_ids");
      const sortedIds = arr => [...arr].sort();
      const beforeAfterMatch = previous.sample === cohort.sample
        && previous.denominator === cohort.denominator
        && previous.assigned === cohort.assigned
        && previous.immature === cohort.immature
        && previous.maturity_days === cohort.maturity_days
        && JSON.stringify(sortedIds(previous.opportunity_ids ?? [])) === JSON.stringify(sortedIds(cohort.opportunity_ids));
      ctx.check(
        "F07_before_after_match",
        beforeAfterMatch,
        ...[previous, cohort].map(row => ({
          sample: row.sample, denominator: row.denominator, assigned: row.assigned, immature: row.immature,
          observation_window_days: row.maturity_days, opportunity_ids: sortedIds(row.opportunity_ids ?? []),
        })),
        "data",
      );
      assert.ok(beforeAfterMatch, "F07 mature cohort changed across S01 -> S02 -> S01 switch");
      const panel = perfSection.locator("section.m10-panel").nth(i);
      const heading = cohort.offer + "・v" + cohort.rule_number + "・" + cohort.month;
      const windowMeta = `${cohort.segment}／${cohort.campaign}・${cohort.maturity_days} 天觀察期`;
      await textEq(ctx, "F07_cohort", panel.locator("h3"), heading);
      await textEq(ctx, "F07_window", panel.locator("p").first(), windowMeta);
      await textEq(ctx, "F07_sample", panel.locator("tbody tr").first().locator("td").nth(1), cohortCounts(cohort));
      await ctx.after();
      ctx.item.original_ids = {
        sales_s01: sales.S01, rule_version: "v" + cohort.rule_number, offer: cohort.offer, month: cohort.month,
        segment: cohort.segment, campaign: cohort.campaign, observation_window_days: cohort.maturity_days,
        assigned: cohort.assigned, immature: cohort.immature,
        mature_opportunity_ids: [...cohort.opportunity_ids],
        sample: cohort.sample, denominator: cohort.denominator,
      };
      break;
    }
    case "F08": {
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢");
      const rec = selectRecognitionRunFromTrace(trace, finance.recognition);
      const recTable = ctx.page.locator("section[aria-label='原付款及履約'] table").filter({ hasText: "原收入認列" });
      const recRunCell = recTable.locator("tbody tr").filter({ hasText: `${rec.period_start} 至 ${rec.period_end}` }).locator("td").nth(1);
      await textEq(ctx, "F08_trace_recognition_run", recRunCell, rec.run_id);
      await ctx.ensureVisibleInViewport(recRunCell, "F08 trace recognition run", "center");
      await ctx.extra("trace-recognition");
      await textIncludes(ctx, "F08_visible", ctx.page.locator("#main"), "PSP 與銀行差異");
      const settlement = ctx.page.locator("section[aria-label='原付款及履約'] details").filter({ hasText: "清算" }).first();
      await settlement.locator("summary").click();
      ctx.interact("click", "開啟清算明細");
      same(ctx, "F08_trace_amounts", await readDlValue(settlement, "清算總額／費用／淨額"),
        "36000 TWD ／ 720 TWD ／ 35280 TWD", "dom");
      // Same synthetic unmatched_settlement and decision as M's test_ux_v4_finance.
      const approved = await reviewReconciliation(ctx, true);
      if (approved) await ctx.extra("check-resolution");
      const reconList = await observeJson(ctx, "/api/v1/finance/revenue-runs", () => ctx.visit("finance-operator", "/finance/revenue"));
      await waitNotLoading(ctx.page);
      const posted = (reconList.items || []).find(row => row.id === rec.run_id && row.state === "posted");
      assert.ok(posted?.id, `F08 missing posted revenue run ${rec.run_id} from payment trace`);
      const panel = ctx.page.locator("section.panel").filter({ has: ctx.page.getByLabel("認列批次 ID") });
      await panel.getByLabel("認列批次 ID").fill(posted.id);
      const detail = await observeJson(ctx, `/api/v1/finance/revenue-runs/${posted.id}`,
        () => panel.getByRole("button", { name: "查詢", exact: true }).click());
      ctx.interact("click", "查詢已過帳批次", posted.id);
      assert.equal(detail.id, rec.run_id);
      assert.equal(detail.state, "posted");
      const revHeading = panel.getByRole("heading", { name: `批次 ${posted.id}`, exact: true });
      await textEq(ctx, "F08_revenue_visible", revHeading, `批次 ${posted.id}`);
      await ctx.ensureVisibleInViewport(revHeading, "F08 revenue run heading", "center");
      await ctx.after();
      ctx.item.original_ids = {
        ...ctx.item.original_ids, payment_id: standard.payment_id,
        recognition_id: rec.recognition_id,
        invoice_version: trace?.invoice?.version ?? null,
        revenue_run_id: posted.id, revenue_run_version: detail.version,
      };
      if (!approved) ctx.setNotRun("缺同批次可覆核差異", ["可由財務覆核員確認的合成期間差"]);
      break;
    }
    case "F09": {
      ctx.expectHttpStatus("GET", "/api/v1/applications", 403);
      const plansData = await observeJson(ctx, "/api/v1/subscriptions/plans", () => ctx.visit("sales", "/applications"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const modelPlan = ctx.page.locator(".data-grid section").filter({ has: ctx.page.getByRole("heading", { name: "模型訊號訂閱", exact: true }) });
      await textEq(ctx, "F09_sales_plan_visible", modelPlan.getByText("1200.00 TWD／月", { exact: true }), "1200.00 TWD／月");
      await textEq(ctx, "F09_capacity", modelPlan.getByText("容量 10 個模型", { exact: true }), "容量 10 個模型");
      await textIncludes(ctx, "F09_sales_queue_denied", ctx.page.locator("#main"), "無權限");
      const activePlan = plansData.items.find(p => p.plan_id === "model_signal");
      assert.equal(activePlan.available, true);
      assert.equal(activePlan.customer_display_allowed, true);
      assert.equal(activePlan.service_activation_allowed, true);
      assert.equal(activePlan.fixed_price.currency, "TWD");
      assert.equal(Number(activePlan.fixed_price.amount), 1200);
      same(ctx, "F09_sales_cannot_order", await ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).count(), 0, "dom");
      same(ctx, "F09_no_price_edit_input", await modelPlan.locator("input, textarea, select").count(), 0, "dom");
      const memberPlans = await observeJson(ctx, "/api/v1/subscriptions/plans", () => ctx.visit("member-a", "/applications"));
      await waitNotLoading(ctx.page);
      const unavailable = memberPlans.items.filter(p => !p.available);
      assert.ok(unavailable.length > 0, "F09 missing unavailable plan");
      same(ctx, "F09_disabled_hidden", await ctx.page.locator(".data-grid button").count(),
        memberPlans.items.filter(p => p.available).length, "data");
      for (const plan of unavailable) {
        const card = ctx.page.locator(".data-grid section").filter({ has: ctx.page.getByRole("heading", { name: plan.title ?? "公司核定中", exact: true }) });
        await card.first().waitFor({ state: "visible" });
        same(ctx, "F09_no_disabled_purchase", await card.locator("button").count(), 0, "dom");
      }
      const pickBtn = ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).first();
      const matching = await observeJsonWithEtag(ctx, "/api/v1/member/portfolio-matching", () => pickBtn.click());
      ctx.interact("click", "選擇模型訊號訂閱");
      const backBtn = ctx.page.getByRole("button", { name: "返回方案" });
      await backBtn.waitFor({ state: "visible" });
      await backBtn.click();
      ctx.interact("click", "返回方案");
      await ctx.after();
      ctx.item.original_ids = { models: matching.body.candidates.map(c => c.portfolio_ref), matching_version: matching.etagVersion };
      break;
    }
    case "F10": {
      await ctx.visit("member-a", "/applications");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const matching = await observeJsonWithEtag(ctx, "/api/v1/member/portfolio-matching",
        () => ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).first().click());
      ctx.interact("click", "選擇模型訊號訂閱");
      const checks = ctx.page.locator("input[type='checkbox']");
      await checks.nth(1).waitFor({ state: "visible" });
      await checks.nth(0).check();
      await checks.nth(1).check();
      ctx.interact("click", "勾選兩個模型");
      const preceding = ctx.page.locator("fieldset input[type='text'], fieldset input:not([type])").first();
      await preceding.fill("bad-contract");
      ctx.expectHttpStatus("POST", "/api/v1/subscriptions/applications", 422);
      const selection = await observeJson(ctx, "/api/v1/member/portfolio-matching/selection",
        async () => { await waitApiPostWithEtag(ctx, "/api/v1/subscriptions/applications",
          () => ctx.page.getByRole("button", { name: "建立申辦" }).click(), 422); }, null, 200, "POST");
      ctx.interact("click", "送出格式錯誤原契約 ID");
      await textEq(ctx, "F10_error_preserved", ctx.page.locator("#preceding-contract-error[role='alert']"), "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。");
      same(ctx, "F10_input_kept", await preceding.inputValue(), "bad-contract", "dom");

      // Fix preceding contract, submit valid application, then withdraw it
      await preceding.fill("   ");
      const created = await waitApiPostWithEtag(
        ctx,
        "/api/v1/subscriptions/applications",
        () => ctx.page.getByRole("button", { name: "建立申辦" }).click(),
        201,
      );
      ctx.interact("click", "修正後建立申辦");
      const newAppId = created.body?.application_id ?? null;
      assert.ok(newAppId, "F10 missing created application_id");
      await ctx.page.waitForURL(url => url.hash === `#/applications/${newAppId}`);
      await waitTextInMain(ctx, "F10_new_app_progress_visible", "訂閱進度");
      const withdrawBtn = ctx.page.getByRole("button", { name: "放棄本次申辦" });
      await withdrawBtn.waitFor({ state: "visible" });
      const withdrawn = await waitApiPostWithEtag(
        ctx,
        `/api/v1/applications/${newAppId}/withdrawal`,
        () => withdrawBtn.click(),
        200,
      );
      ctx.interact("click", "放棄本次申辦");
      await waitNotLoading(ctx.page);
      await textEq(ctx, "F10_withdrawn_visible", ctx.page.locator("#main").getByText("已放棄", { exact: true }).first(), "已放棄");

      // Also verify completed stage receipts on upgrade application
      const appData = await observeJson(
        ctx,
        `/api/v1/subscriptions/applications/${upgrade.application_id}`,
        () => ctx.visit("member-a", `/applications/${upgrade.application_id}`),
      );
      await waitNotLoading(ctx.page);
      const main = ctx.page.locator("#main");
      await textIncludes(ctx, "F10_visible", main, upgrade.application_id);
      same(ctx, "F10_total_amount", await readDlValue(main, "方案成交總額"), "2400.00 TWD", "dom");
      const modelLines = await main.locator("ul[aria-label='申辦的模型'] li").allInnerTexts();
      const modelRefs = modelLines.map(t => normalizeText(t).split(" · ")[0]);
      const expectedRefs = (Array.isArray(appData?.portfolios) ? appData.portfolios : []).map(p => p.portfolio_ref);
      same(ctx, "F10_models_count", modelRefs.length, 2, "dom");
      assert.equal(new Set(modelRefs).size, 2, "F10 models must be 2 distinct models");
      same(ctx, "F10_models_visible", modelRefs.join("、"), expectedRefs.join("、"), "dom");
      const contractDd = main.locator("dt").filter({ hasText: /^契約生效$/ }).locator("xpath=following-sibling::dd[1]");
      const contractLink = contractDd.locator("a").first();
      await textEq(ctx, "F10_contract_effective", contractLink, "已生效");
      assert.ok(appData?.contract_id, "F10 missing upgrade contract_id");
      same(ctx, "F10_contract_href", await contractLink.getAttribute("href"), `#/contracts/${appData.contract_id}`, "dom");
      const syncDd = await readDlValue(main, "LegendFlow 同步");
      ctx.check(
        "F10_legendflow_sync",
        syncDd.includes("已收到合成回執") && syncDd.includes(`synthetic-legendflow:${upgrade.application_id}`) && !syncDd.includes("失敗"),
        `includes synthetic-legendflow:${upgrade.application_id}`,
        syncDd,
        "dom",
      );
      same(ctx, "F10_preceding_contract", await readDlValue(main, "原契約"), standard.contract_id, "dom");
      // Also verify rejected upgrade application does not affect original contract (same pattern as X4)
      assert.ok(upgrade.rejected && UUID_RE.test(upgrade.rejected), "F10 missing upgrade.rejected UUID");
      const rejData = await observeJson(
        ctx,
        `/api/v1/subscriptions/applications/${upgrade.rejected}`,
        () => ctx.visit("member-a", `/applications/${upgrade.rejected}`),
      );
      await waitNotLoading(ctx.page);
      const rejMain = ctx.page.locator("#main");
      await textEq(ctx, "F10_rejected_status", rejMain.locator("dt").filter({ hasText: /^申辦狀態$/ }).locator("xpath=following-sibling::dd[1]"), "拒絕");
      same(ctx, "F10_rejected_preceding_contract", await readDlValue(rejMain, "原契約"), standard.contract_id, "dom");
      const origContract = await observeJsonWithEtag(
        ctx,
        `/api/v1/contracts/${standard.contract_id}`,
        () => ctx.visit("contract-operator", `/contracts/${standard.contract_id}`),
      );
      await waitNotLoading(ctx.page);
      await textEq(ctx, "F10_original_contract_effective", ctx.page.locator("#main dt").filter({ hasText: /^狀態$/ }).locator("xpath=following-sibling::dd[1]"), "effective");
      same(ctx, "F10_original_not_terminated", await readDlValue(ctx.page.locator("#main dl"), "終止時間"), "未終止", "dom");
      await ctx.extra("rejected-and-original");
      await ctx.after();
      ctx.item.original_ids = {
        application_id: upgrade.application_id,
        withdrawn_application_id: newAppId,
        rejected_application_id: upgrade.rejected,
        rejected_application_version: rejData?.application_version ?? rejData?.version ?? null,
        contract_id: standard.contract_id,
        original_contract_version: origContract.etagVersion ?? origContract.body?.version ?? null,
        upgrade_contract_id: appData.contract_id,
        models: modelRefs,
        before_version: created.etagVersion ?? created.body?.application_version ?? created.body?.version ?? null,
        application_version: withdrawn.etagVersion ?? withdrawn.body?.version ?? withdrawn.body?.application_version ?? null,
        matching_version: matching.etagVersion,
        handoff_id: selection.handoff_id,
      };
      break;
    }
    case "F11": {
      const f11Fix = ctx.records.dev10?.f11_correction;
      assert.ok(f11Fix?.available, `F11 correction fixture unavailable: ${f11Fix?.handoff_reason ?? "missing"}`);
      const f11Pub = f11Fix.publication_id;
      const f11Deliv = f11Fix.delivery_id;
      const f11Receipt = f11Fix.receipt_id;
      const f11ReceiptEvent = f11Fix.receipt_event;
      const delivData = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?delivery=${f11Deliv}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F11_visible", ctx.page.locator("#main"), f11Deliv);
      const modelRow = (delivData?.items || []).find(r => r.id === f11Deliv);
      const header = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" });
      async function showDelivery(id, state) {
        const row = ctx.page.locator(".m09-table-scroll tbody tr").filter({ hasText: id });
        await row.getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
        ctx.interact("click", "查看原始回執與對帳", id);
        await textIncludes(ctx, "F11_" + state + "_id", header.filter({ hasText: id }), id);
        if (state !== "replacement") await textIncludes(ctx, "F11_" + state, header, "目前狀態：" + state);
      }
      await showDelivery(f11Deliv, "delivered");
      await textEq(ctx, "F11_entitlement", header.locator("p").filter({ hasText: "權益 " }),
        "權益 " + modelRow.entitlement_id + " · 快照版本 " + modelRow.entitlement_version);
      await textEq(ctx, "F11_receipt", ctx.page.getByText("回執 " + f11Receipt + " · 事件 " + f11ReceiptEvent, { exact: true }),
        "回執 " + f11Receipt + " · 事件 " + f11ReceiptEvent);
      await ctx.extra("delivered");
      await showDelivery(priv.delivery, "accepted");
      await ctx.extra("accepted");
      await showDelivery(recovery.unknown[0], "unknown");
      await textIncludes(ctx, "F11_unknown_notice", header, "結果未明，僅查詢原交付，不重送。");
      const correction = delivData.items.find(r => r.replaces_delivery_id === f11Deliv);
      assert.equal(correction?.publication_id, f11Fix.correction_publication_id, "F11 replacement delivery");
      await showDelivery(correction.id, "replacement");
      await textIncludes(ctx, "F11_correction", header, "更正原交付 " + f11Deliv);
      await ctx.extra("correction");
      // Always inspect the SAME original publication f11Pub (never substitute an unrelated withdrawn publication).
      const showPublication = async (id, state, check, stateCheck) => {
        const shown = await observeJson(ctx, "/api/v1/publications/" + id,
          () => ctx.visit("service-agent", "/publications/" + id));
        assert.equal(shown.state, state, `F11 publication ${id} state`);
        await textEq(ctx, check, ctx.page.locator("#main h1").filter({ hasText: id }), "原發布 " + id);
        await textEq(ctx, stateCheck, ctx.page.locator('article[aria-labelledby="original-heading"]')
          .getByText("狀態：" + state, { exact: true }), "狀態：" + state);
      };
      // M08 ends a publication as corrected or withdrawn, never both. The withdrawal is read on another publication.
      await showPublication(f11Fix.withdrawn_publication_id, "withdrawn", "F11_withdrawn_publication", "F11_withdrawn_state");
      await ctx.extra("withdrawn");
      await showPublication(f11Pub, "corrected", "F11_publication", "F11_publication_state");
      ctx.item.original_ids = {
        model_delivery: f11Deliv, private_delivery: priv.delivery, unknown_delivery: recovery.unknown[0],
        publication_id: f11Pub, publication_state: "corrected",
        delivery_version: modelRow.version, entitlement_id: modelRow.entitlement_id,
        entitlement_version: modelRow.entitlement_version, receipt_id: f11Receipt, event_id: f11ReceiptEvent,
        correction_id: correction.id, correction_publication_id: correction.publication_id,
        withdrawn_publication_id: f11Fix.withdrawn_publication_id, withdrawn_state: "withdrawn",
        same_publication_withdrawal: null,
      };
      ctx.setNotRun(
        "已實測送達、受理、未知原件、原發布更正連結，以及另一筆發布的撤回。M08 的更正與撤回是互斥終態，同一筆發布的更正與撤回對照未驗",
        ["同一筆發布同時具備更正連結與撤回依據（或產品對 M08 互斥終態之正式規格確認）"],
      );
      await ctx.after();
      break;
    }
    case "F12": {
      await ctx.visit("member-portfolio-advisor", "/entitlements");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "F12_contract_visible", ctx.page.locator("#main"), priv.contract);
      const advisorWs = await observeJson(
        ctx,
        `/api/v1/member-portfolio-workspaces/${priv.contract}`,
        () => ctx.page.locator(`button[data-contract="${priv.contract}"]`).click(),
      );
      ctx.interact("click", "開啟親帶契約詳情");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "F12_portfolio_visible", priv.portfolio);
      await ctx.visit("member-b", "/entitlements");
      await waitNotLoading(ctx.page);
      const memberBtn = ctx.page.locator(`button[data-contract="${priv.contract}"]`);
      const memberWs = await observeJson(
        ctx,
        `/api/v1/member-portfolio-workspaces/${priv.contract}`,
        () => memberBtn.click(),
      );
      ctx.interact("click", "會員乙切換檢視授權歷史與回報");
      await waitNotLoading(ctx.page);
      const authHist = ctx.page.locator("details").filter({ hasText: "授權履歷" }).first();
      assert.equal(advisorWs.version, memberWs.version);
      await authHist.locator("summary").click();
      ctx.interact("click", "展開授權履歷");
      await textIncludes(ctx, "F12_history", authHist, "版本 " + memberWs.authorization.version);
      await textEq(ctx, "F12_withdraw", ctx.page.getByRole("button", { name: "撤回資料授權", exact: true }), "撤回資料授權");
      await textIncludes(ctx, "F12_member_report_visible", ctx.page.locator("#main"), "執行狀態未知");
      await ctx.extra("member-b");
      const aWsList = await observeJson(ctx, "/api/v1/member-portfolio-workspaces", () => ctx.visit("member-a", "/entitlements"));
      await waitNotLoading(ctx.page);
      assert.ok(Array.isArray(aWsList?.items) && aWsList.items.length === 0, `F12 expected member-a empty workspace list, got ${aWsList?.items?.length}`);
      await textIncludes(ctx, "F12_member_a_isolated", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
      const bContractHits = (await ctx.page.locator(`button[data-contract="${priv.contract}"]`).count())
        + ((await ctx.page.locator("#main").innerText()).includes(priv.contract) ? 1 : 0);
      same(ctx, "F12_member_a_no_b_contract", bContractHits, 0, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        contract_id: priv.contract,
        portfolio_ref: priv.portfolio,
        workspace_version: memberWs.version, authorization_version: memberWs.authorization.version,
      };
      break;
    }
    case "F13": {
      await ctx.visit("cms-operator", "/customers");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("姓名").fill("合成客戶甲");
      await observeJson(ctx, "/api/v1/customers", () => ctx.page.getByRole("button", { name: "搜尋" }).click());
      ctx.interact("click", "搜尋合成客戶甲");
      await waitNotLoading(ctx.page);
      const custData = await observeJson(
        ctx,
        `/api/v1/customers/${standard.customer_id}/360`,
        () => ctx.page.getByRole("button", { name: "開啟" }).first().click(),
      );
      ctx.interact("click", "開啟客戶 360");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F13_visible", ctx.page.locator("#main"), standard.customer_id);
      const sources = { contracts: "契約與權益", profile: "投資 Profile", portfolios: "Portfolio",
        signals: "訊號與研究交付", opportunities: "業務機會", services: "服務與客服" };
      assert.deepEqual(custData.sources.map(row => row.source).sort(), Object.keys(sources).sort());
      const grid = ctx.page.locator(".m01-source-grid article");
      same(ctx, "F13_sources", await grid.count(), 6);
      ctx.item.original_ids = {
        customer_id: standard.customer_id,
        contract_id: standard.contract_id,
        customer_version: custData.customer.version,
      };
      let firstMismatch;
      for (const [index, source] of custData.sources.entries()) {
        const article = grid.nth(index);
        const label = sources[source.source];
        await textEq(ctx, "F13_status_" + source.source, article.locator("p").first(), "來源狀態：available");
        const show = article.getByRole("button");
        await textEq(ctx, "F13_summary_" + source.source, show, "查看實際摘要（" + source.items.length + "）");
        await show.click();
        ctx.interact("click", "查看實際摘要", source.source);
        const detail = ctx.page.locator(".m01-source-detail");
        await textEq(ctx, "F13_" + source.source, detail.locator("caption"), label + "安全摘要");
        const rows = detail.locator("tbody tr");
        const mismatch = recordCustomerRows(ctx.item, source, await rows.count());
        firstMismatch ??= mismatch;
        same(ctx, "F13_restricted_" + source.source, await detail.locator("th").filter({
          hasText: /身分證|手機|電話|電子郵件|銀行帳號|受限附件|email|phone|national_id|bank_account|attachment/i,
        }).count(), 0);
        if (source.source === "contracts") {
          await textEq(ctx, "F13_contract", detail.getByText(standard.contract_id, { exact: true }), standard.contract_id);
        }
        await detail.locator("caption").evaluate(el => el.scrollIntoView({ block: "start" }));
        await ctx.extra(source.source);
      }
      ctx.expectHttpStatus("GET", `/api/v1/customers/${standard.customer_id}/360`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/customers/${standard.customer_id}/360`, 404);
      await ctx.visit("member-b", `/customers/${standard.customer_id}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F13_cross_customer_denied", ctx.page.locator("#main"), "無權限");
      same(ctx, "F13_no_residual", await ctx.page.locator(".m01-source-detail, .m01-source-grid, .m01-stack header").count(), 0);
      await ctx.after();
      if (firstMismatch) throw firstMismatch;
      break;
    }
    case "F14": {
      await ctx.visit("service-agent", "/support");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const advBtn = ctx.page.getByRole("button", { name: "顧問服務" }).first();
      if (await advBtn.count() > 0) {
        await observeJson(ctx, "/api/v1/service-cases", () => advBtn.click());
        ctx.interact("click", "切換顧問服務佇列");
        await waitNotLoading(ctx.page);
      }
      const supBtn = ctx.page.getByRole("button", { name: "行政客服與申訴" }).first();
      if (await supBtn.count() > 0) {
        await observeJson(ctx, "/api/v1/service-cases", () => supBtn.click());
        ctx.interact("click", "切換行政客服佇列");
        await waitNotLoading(ctx.page);
      }
      const caseBefore = await observeJsonWithEtag(
        ctx,
        `/api/v1/service-cases/${support.case_id}`,
        () => ctx.visit("service-agent", `/support/${support.case_id}`),
      );
      await waitNotLoading(ctx.page);
      const beforeVer = caseBefore.etagVersion ?? caseBefore.body?.version ?? null;
      const scopeSel = ctx.page.getByLabel("摘要可見範圍");
      const path = `/api/v1/service-cases/${support.case_id}`;
      const add = async (direction, summary) => {
        await scopeSel.selectOption(direction);
        const form = scopeSel.locator("xpath=ancestor::form[1]");
        const occVal = new Intl.DateTimeFormat("sv-SE", {
          timeZone: "Asia/Taipei", year: "numeric", month: "2-digit", day: "2-digit",
          hour: "2-digit", minute: "2-digit", hour12: false,
        }).format(new Date()).replace(" ", "T");
        await form.locator("input[name='occurred']").fill(occVal);
        await form.locator("input[name='asset']").fill(support.evidence);
        await form.locator("textarea[name='summary']").fill(summary);
        const refreshed = await observeJsonWithEtag(ctx, path, () =>
          waitApiPostWithEtag(ctx, path + "/interactions", () =>
            form.getByRole("button", { name: "附加於原案件" }).click(), 201));
        ctx.interact("click", "附加於原案件", direction);
        await textEq(ctx, "F14_" + direction + "_saved", ctx.page.locator(".ux-service-channels").getByText(summary, { exact: true }), summary);
        return refreshed.etagVersion ?? refreshed.body.version;
      };
      const internal = "F14 內部處理筆記（不對客顯示）";
      const inbound = "F14 合成來訊摘要";
      const afterNote = await add("internal", internal);
      const afterVer = await add("inbound", inbound);
      // Draft only. Never approve or send a customer communication.
      await ctx.page.locator("input[name='kb_version']").fill("service-kb-2026.11");
      await ctx.page.locator("input[name='refs']").fill(support.source);
      await ctx.page.locator("select[name='intent']").selectOption("billing_explanation");
      const reply = await observeJson(ctx, path + "/response-drafts",
        () => ctx.page.getByRole("button", { name: "建立草稿" }).click(), null, 202, "POST");
      ctx.interact("click", "建立草稿");
      assert.ok(reply.id && reply.id !== support.draft && reply.state === "drafted");
      const draftLabel = "草稿 " + reply.id;
      await textEq(ctx, "F14_response_draft", ctx.page.getByText(draftLabel, { exact: true }), draftLabel);
      await ctx.extra("draft");
      await ctx.page.getByRole("button", { name: "案件歷程" }).first().click();
      ctx.interact("click", "開啟案件歷程");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F14_visible", ctx.page.locator("#main"), "客服");
      const timeline = ctx.page.locator("section[aria-labelledby='timeline']");
      await textEq(ctx, "F14_timeline_internal_separated", timeline.locator("li[data-direction='internal'] p").filter({ hasText: internal }), "內部筆記：" + internal);
      await textEq(ctx, "F14_inbound_visible", timeline.locator("li[data-direction='inbound'] p").filter({ hasText: inbound }), inbound);
      same(ctx, "F14_internal_note_separated", await timeline.locator("li:not([data-direction='internal'])").filter({ hasText: internal }).count(), 0);
      await ctx.extra("timeline");
      await observeJson(ctx, `/api/v1/service-cases/${support.complaint}`,
        () => ctx.visit("service-supervisor", `/support/${support.complaint}`));
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "F14_handoff_visible", "獨立法遵／申訴");
      await ctx.after();
      ctx.item.original_ids = {
        support_case_id: support.case_id,
        complaint_id: support.complaint, evidence_id: support.evidence, source_id: support.source,
        response_draft_id: reply.id, draft_version: reply.version,
        after_note_version: afterNote, before_version: beforeVer,
        case_version: afterVer,
      };
      break;
    }
    case "F15": {
      await ctx.visit("finance-operator", "/finance/refunds");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款");
      await textIncludes(ctx, "F15_visible", ctx.page.locator("#main"), "退款工作佇列");
      const preview = await refundPreview(ctx, trace, false);
      await ctx.extra("preview");
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.refund_id}`),
      );
      await waitNotLoading(ctx.page);
      assert.equal(impact?.refund?.state, "accounting_adjusted", `F15 expected accounting_adjusted, got ${impact?.refund?.state}`);
      same(ctx, "F15_confirmed_state", await readDlValue(ctx.page.locator("#main dl").first(), "目前進度"), "外部成功，已調帳", "dom");
      await textIncludes(ctx, "F15_journal_visible", ctx.page.locator("#main"), finance.journal);
      assert.ok(finance.pending && UUID_RE.test(finance.pending), "F15 missing seeded finance.pending UUID");
      const pendingImpact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      const pendingRefund = pendingImpact?.refund;
      assert.ok(
        pendingRefund?.id === finance.pending
          && UUID_RE.test(String(pendingRefund?.prepared_by || ""))
          && UUID_RE.test(String(pendingRefund?.approved_by || ""))
          && pendingRefund.prepared_by !== pendingRefund.approved_by,
        `F15 pending refund requires distinct maker/approver UUIDs, got prepared_by=${pendingRefund?.prepared_by} approved_by=${pendingRefund?.approved_by}`,
      );
      same(ctx, "F15_pending_actors", await readDlValue(ctx.page.locator("#main dl").first(), "製作／核准人"), `${pendingRefund.prepared_by} ／ ${pendingRefund.approved_by}`, "dom");
      same(ctx, "F15_pending_maker_cannot_approve", await ctx.page.getByRole("button", { name: "送出覆核決定" }).count(), 0, "dom");
      await ctx.extra("pending");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        refund_id: finance.refund_id,
        pending_id: finance.pending,
        pending_prepared_by: pendingRefund.prepared_by,
        pending_approved_by: pendingRefund.approved_by,
        pending_version: pendingRefund.version ?? null,
        preview_sha256: preview.preview_sha256, recognition_id: finance.recognition, invoice_line_id: standard.invoice_line_id,
        journal_id: finance.journal,
        invoice_version: trace?.invoice?.version ?? null,
        refund_version: impact?.refund?.version ?? null,
      };
      break;
    }
    case "F16": {
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.visit("aml-officer", "/aml/cases"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "aml_restricted_heading", ctx.page.locator("#main"), "AML/CFT 受限工作區");
      const payment = ctx.records.aml.refer_last;
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(payment);
      const cases = await observeJson(ctx, "/api/v1/aml/cases",
        () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      ctx.interact("click", "依轉介付款搜尋受限案件", payment);
      if (!cases.items.length) {
        await ctx.after();
        ctx.setNotRun("查無該合成付款的轉介案件", ["UC-17.entry 已轉介付款"]);
        break;
      }
      const caseId = cases.items[0].id;
      const path = "/api/v1/aml/cases/" + caseId;
      const officer = await observeJson(ctx, path, () => ctx.page.getByRole("button", { name: caseId, exact: true }).click());
      await textIncludes(ctx, "F16_payment", ctx.page.locator("#main"), payment);
      await ctx.extra("restricted");
      const supervisor = await observeJson(ctx, path, () => ctx.visit("aml-supervisor", "/aml/cases/" + caseId));
      assert.equal(supervisor.version, officer.version);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F16_supervisor_case", ctx.page.locator("#main"), caseId);
      const neutral = await observeJson(ctx, "/api/v1/aml/check-statuses", () => ctx.visit("sales", "/aml/cases"));
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "sales_neutral_panel", ctx.page.locator("#main"), "申請檢核狀態");
      same(ctx, "F16_no_attachments", await ctx.page.locator("#main a[href*='attachments'], #main button:has-text('附件')").count(), 0);
      const visible = normalizeText(await ctx.page.locator("#main").innerText());
      assert.ok(!visible.includes(caseId) && !visible.includes(payment), "F16 restricted reference in neutral panel");
      if (!neutral.items.length) {
        await ctx.after();
        ctx.setNotRun("一般角色本頁無可匯出之中性檢核狀態", ["至少一筆授權的中性申請狀態"]);
        break;
      }
      const [download] = await Promise.all([
        ctx.page.waitForEvent("download"),
        ctx.page.getByRole("button", { name: "匯出本頁 CSV", exact: true }).click(),
      ]);
      ctx.interact("click", "匯出中性狀態");
      assert.equal(download.suggestedFilename(), "check-status.csv");
      const chunks = [];
      for await (const chunk of await download.createReadStream()) chunks.push(chunk);
      const digest = verifyNeutralExport(neutral.items, Buffer.concat(chunks));
      await ctx.after();
      ctx.item.original_ids = { referred_payment_id: payment, aml_case_id: caseId, aml_version: officer.version, neutral_export_sha256: digest };
      break;
    }
    case "F17": {
      const materials = await observeJson(ctx, "/api/v1/compliance/materials",
        () => ctx.visit("compliance-reviewer", "/compliance"));
      assert.ok(materials.items.some(row => row.id === material), "F17 missing material");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const policiesData = await observeJson(
        ctx,
        "/api/v1/compliance/policies",
        () => ctx.page.getByRole("button", { name: "制度版本", exact: true }).click(),
      );
      ctx.interact("click", "制度版本");
      await waitTextInMain(ctx, "F17_policy_heading", "制度版本與公司核定");
      const closed = await closedPolicyScopes(ctx, policiesData);
      assert.deepEqual([...closed], ["model_signal_subscription"], "only the synthetic model approval must be held");
      ctx.item.original_ids = { material_id: material, policy_version: policiesData.version };
      const decisions = policiesData.lines.filter(line => closed.has(line.service_scope)
        && line.service_scope === "model_signal_subscription" && line.document === "disclosure")
        .flatMap(line => line.versions).filter(row => row.decision);
      if (!decisions.length || !ctx.runState.materialReplay) {
        const missing = [];
        if (!decisions.length) missing.push("同一關閉服務的制度異人覆核版次");
        if (!ctx.runState.materialReplay) missing.push("UC-18 同素材退修、核准與重放查回");
        await ctx.after();
        ctx.setNotRun("已逐服務核對閘門，仍缺" + missing.join("、"), missing);
        break;
      }
      assert.equal(decisions.length, 1);
      Object.assign(ctx.item.original_ids, ctx.runState.materialReplay);
      await provePolicyReturn(ctx, decisions[0]);
      await ctx.after();
      break;
    }
    case "F18": {
      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planId = resolveAuditPlanId(audit);
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "選取稽核計畫");
      await waitNotLoading(ctx.page);
      if (!planData.report || !planData.samples?.length || !planData.workpapers?.length) {
        await ctx.after();
        ctx.setNotRun("本計畫尚缺樣本、底稿或複查結案後的報告", ["UC-20 的證據包、底稿與董事會報告"]);
        break;
      }
      const sampleId = planData.samples[0].id;
      const sample = ctx.page.locator("#audit-sample-" + sampleId);
      await sample.locator("summary").click();
      const snapshot = await observeJson(ctx, `/api/v1/audit/plans/${planId}/samples/${sampleId}/evidence`,
        () => sample.getByRole("button", { name: "唯讀查看原始證據" }).click());
      ctx.interact("click", "唯讀查看原始證據", sampleId);
      await textIncludes(ctx, "F18_event", sample, snapshot.id);
      const paper = planData.workpapers.find(row => row.title === "UX4 合成查核底稿");
      assert.ok(paper?.id);
      await textEq(ctx, "F18_paper", ctx.page.locator("#audit-paper-" + paper.id + " summary").first(), paper.title);
      await textIncludes(ctx, "F18_evidence_pack", ctx.page.locator("#main"), planData.evidence_pack.sha256);
      await textIncludes(ctx, "F18_report", ctx.page.locator("#main"), planData.report.report_sha256);
      assert.equal(planData.report.evidence_pack_sha256, planData.evidence_pack.sha256);
      await ctx.extra("report");
      await ctx.visit("audit-reviewer", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const reviewed = await observeJson(ctx, `/api/v1/audit/plans/${planId}`,
        () => ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first().click());
      ctx.interact("click", "獨立複查同一計畫");
      assert.equal(reviewed.version, planData.version);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "F18_reviewed_report", ctx.page.locator("#main"), planData.report.report_sha256);
      const closedFinding = (reviewed.findings || []).find(f => f.state === "closed" && f.title === "UX4 合成缺失項目")
        ?? (reviewed.findings || []).find(f => f.state === "closed");
      assert.ok(closedFinding?.id, "F18 missing closed finding");
      const submission = closedFinding.submissions?.at(-1);
      const closeReview = [...(closedFinding.reviews || [])].reverse().find(r => r.decision === "close");
      assert.ok(
        submission && closeReview
          && UUID_RE.test(String(submission.actor_id || ""))
          && UUID_RE.test(String(closeReview.actor_id || ""))
          && submission.actor_id !== closeReview.actor_id,
        "F18 closed finding requires distinct remediation and close reviewer actor_ids",
      );
      const findingEl = ctx.page.locator(`#audit-finding-${closedFinding.id}`);
      await findingEl.waitFor({ state: "visible" });
      if (!(await findingEl.evaluate(el => el.open))) await findingEl.locator("summary").click();
      ctx.interact("click", "展開已結案缺失核對異人複查", closedFinding.id);
      const remEl = findingEl.locator("p").filter({ hasText: /^補正 / }).last();
      await remEl.waitFor({ state: "visible" });
      const remTxt = normalizeText(await remEl.innerText());
      ctx.check("F18_remediation_actor", remTxt.startsWith("補正 ") && containsField(remTxt, submission.actor_id), remTxt, remTxt, "dom");
      const closeEl = findingEl.locator("p").filter({ hasText: /^複查結案 · / }).last();
      await closeEl.waitFor({ state: "visible" });
      const closeTxt = normalizeText(await closeEl.innerText());
      ctx.check("F18_close_review_actor", closeTxt.startsWith("複查結案 · ") && containsField(closeTxt, closeReview.actor_id), closeTxt, closeTxt, "dom");
      await observeJson(ctx, "/api/v1/audit/workspace", () => ctx.visit("audit-finance-owner", "/audit/evidence"));
      await waitNotLoading(ctx.page);
      same(ctx, "F18_owner_cannot_close", await ctx.page.getByRole("button", { name: "提交獨立複查" }).count(), 0, "dom");
      const ownerAssignment = ctx.page.locator("section[aria-label='我的缺失改善'] details").filter({ hasText: closedFinding.title }).first();
      await ownerAssignment.waitFor({ state: "visible" });
      await textIncludes(ctx, "F18_owner_sees_closed_finding", ownerAssignment.locator("summary"), "已結案");
      await ctx.extra("owner");
      await ctx.after();
      ctx.item.original_ids = {
        audit_plan_id: planId, version: planData.version, sample_id: sampleId, event_id: snapshot.id,
        finding_id: closedFinding.id,
        remediation_actor_id: submission.actor_id,
        close_reviewer_actor_id: closeReview.actor_id,
        report_sha256: planData.report.report_sha256, evidence_pack_sha256: planData.evidence_pack.sha256,
      };
      break;
    }
    case "F19": {
      const { analystSignerStaffId, tradeChangeId, reassignReportId, reassignedStaffId, reassignWorkVersion } = ctx.runState;
      if (!analystSignerStaffId || !tradeChangeId) {
        await ctx.visit("hr-operator", "/admin/access");
        await ctx.before();
        await textIncludes(ctx, "F19_visible", ctx.page.locator("#main"), "人員資格與權限");
        await ctx.after();
        ctx.setNotRun("本輪沒有可追溯的交易申報", ["UC-19.normal 的人員和異動編號"]);
        break;
      }
      const { staff, change, body: staffBody } = await readTrade(ctx, "hr-operator", "approved");
      await ctx.before();
      await textIncludes(ctx, "F19_visible", ctx.page.locator("#main"), "人員資格與權限");
      const person = `人員 ID ${staff.staff_id}・版本 ${staff.revision}`;
      await textEq(ctx, "F19_person", ctx.page.getByText(person, { exact: true }), person);
      const reviewDue = staff.review_due_at ?? null;
      const qualChange = (Array.isArray(staffBody?.history) ? staffBody.history : []).find(
        c => c && c.kind === "qualification" && c.state === "approved"
          && typeof c.effective_at === "string" && c.effective_at.trim()
          && typeof c.details?.valid_until === "string" && c.details.valid_until.trim(),
      ) ?? null;
      const staffPanel = ctx.page.locator("#main section.panel").filter({ hasText: `人員 ID ${staff.staff_id}` }).first();
      const roleDueText = normalizeText(await staffPanel.locator("p").filter({ hasText: /^有效職務 / }).first().innerText());
      const roleDueParts = roleDueText.split("・複核期限 ");
      assert.equal(roleDueParts.length, 2, `F19 unexpected role/review line: ${roleDueText}`);
      const duePart = roleDueParts[1];
      const hasValidDue = typeof reviewDue === "string" && reviewDue.trim() !== "" && duePart !== "—" && /\d{4}[/-]\d{1,2}[/-]\d{1,2}/.test(duePart);
      ctx.check(
        "F19_review_due_visible",
        hasValidDue,
        "includes 複核期限",
        `複核期限 ${duePart}`,
        "dom",
      );
      if (qualChange) {
        const qualDetails = staffPanel.locator("details").filter({
          has: ctx.page.locator("p", { hasText: `異動編號 ${qualChange.id}・` }),
        }).first();
        await qualDetails.locator("summary").click();
        ctx.interact("click", "展開已核准資格登錄期間", qualChange.id);
        await textIncludes(ctx, "F19_qual_effective_visible",
          qualDetails.locator("p").filter({ hasText: `異動編號 ${qualChange.id}・` }),
          `異動編號 ${qualChange.id}・預定生效`);
        const validUntilVal = await readDlValue(qualDetails, "有效期限");
        same(ctx, "F19_qual_valid_until_visible", validUntilVal, qualChange.details.valid_until, "dom");
      } else {
        ctx.check("F19_qual_valid_until_visible", false, "approved qualification valid_until", null, "dom");
      }
      await textIncludes(ctx, "F19_approved", tradeRecord(ctx).locator("summary"), "個人交易申報・已核准・");
      await tradeRecord(ctx).locator("summary").click();
      ctx.interact("click", "展開已核准交易申報", change.id);
      await textIncludes(ctx, "F19_change", tradeRecord(ctx), change.id);

      let observedReassigned = reassignedStaffId ?? null;
      let observedWorkVersion = reassignWorkVersion ?? null;
      if (reassignReportId && reassignedStaffId) {
        const supWork = await observeJson(
          ctx,
          "/api/v1/people/work-items",
          () => ctx.visit("research-supervisor", "/admin/access"),
          null,
          200,
          "GET",
          "research-supervisor",
        );
        await waitNotLoading(ctx.page);
        const supItem = (supWork?.items || []).find(w => w.report_version_id === reassignReportId) ?? null;
        assert.ok(supItem, `F19 missing reassigned work item ${reassignReportId}`);
        assert.equal(supItem.assignee_id, reassignedStaffId, "F19 reassigned assignee mismatch");
        assert.notEqual(supItem.assignee_id, analystSignerStaffId, "F19 work item remained assigned to conflicted signer");
        if (observedWorkVersion != null) assert.equal(supItem.revision, observedWorkVersion, "F19 work item revision mismatch");
        observedReassigned = supItem.assignee_id;
        observedWorkVersion = supItem.revision;
        const workSection = uc19Target(ctx.page, supItem);
        await workSection.getByText(observedReassigned, { exact: false }).first().waitFor({ state: "visible" });
        await textIncludes(ctx, "F19_reassignment_effect_visible", workSection.locator("p").nth(1), `承辦 ${observedReassigned}`);
      }
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: staff.staff_id, people_version: staff.revision, change_id: change.id,
        change_version: change.revision, report_version_id: reassignReportId,
        reassigned_staff_id: observedReassigned,
        work_version: observedWorkVersion,
        review_due_at: reviewDue,
        qualification_change_id: qualChange?.id ?? null,
        qualification_effective_at: qualChange?.effective_at ?? null,
        qualification_valid_until: qualChange?.details?.valid_until ?? null,
      };
      if (!reassignReportId || !observedReassigned) ctx.setNotRun(
        "本輪未完成迴避改派，已查原人員、資格期與交易申報",
        ["UC-19.return 已迴避並改派給另一名合資格承辦人之工作"],
      );
      break;
    }
    case "F20": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const stateSelect = ctx.page.locator(".recovery-filters").getByLabel("結果");
      await stateSelect.selectOption("unknown");
      ctx.interact("select", "結果", "unknown");
      const recList = await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      ctx.interact("click", "搜尋");
      await waitNotLoading(ctx.page);
      const deliveryId = recovery.unknown[3];
      assert.ok(deliveryId && recList.items.some(row => row.id === deliveryId), "F20 missing dedicated unknown delivery");
      const lastRow = ctx.page.locator(`#recovery-delivery-${deliveryId}`);
      await lastRow.waitFor({ state: "visible" });
      await lastRow.scrollIntoViewIfNeeded();
      const savedScroll = await ctx.page.evaluate(() => ({
        y: window.scrollY,
        top: document.querySelector(".recovery-scroll")?.scrollTop ?? 0,
      }));
      const detailRes = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${deliveryId}`, () => lastRow.press("Enter"));
      ctx.interact("keyboard", "開啟未知列", "Enter");
      const recVer = detailRes.etagVersion ?? detailRes.body.version;
      same(ctx, "F20_original", await readDlValue(ctx.page.locator(".recovery-detail .recovery-facts"), "原物件 ID"), deliveryId);
      const detail = ctx.page.locator(".recovery-detail");
      const actions = `/api/v1/operations/recovery/${deliveryId}/actions`;
      const queried = await waitApiPostWithEtag(ctx, actions, () => detail.getByRole("button", { name: "查詢原始結果" }).press("Enter"), 200);
      ctx.interact("keyboard", "查詢原始結果", "Enter");
      const queryText = "已查詢原筆，請核對供應商觀察與原業務狀態。";
      await textEq(ctx, "F20_query_receipt", ctx.page.getByText(queryText, { exact: true }), queryText);
      await detail.locator("select").first().selectOption("callback_evidence_required");
      const handed = await waitApiPostWithEtag(ctx, actions, () => detail.getByRole("button", { name: "開啟人工核對" }).press("Enter"), 200);
      ctx.interact("keyboard", "開啟人工核對", "Enter");
      const handoffText = "已記錄交接給交付作業員。";
      await textEq(ctx, "F20_handoff_receipt", ctx.page.getByText(handoffText, { exact: true }), handoffText);
      await ctx.extra("handoff");
      await detail.getByRole("button", { name: "返回佇列" }).press("Enter");
      ctx.interact("keyboard", "返回佇列", "Enter");
      await ctx.page.locator(".recovery-detail").waitFor({ state: "detached" });
      const restoredScroll = await ctx.page.evaluate(() => ({
        y: window.scrollY,
        top: document.querySelector(".recovery-scroll")?.scrollTop ?? 0,
      }));
      same(ctx, "F20_same_focus", await lastRow.evaluate(el => document.activeElement === el && el.matches(":focus-visible")), true, "dom");
      same(ctx, "F20_dual_scroll_restored", Math.abs(restoredScroll.y - savedScroll.y) <= 2 && Math.abs(restoredScroll.top - savedScroll.top) <= 2, true, "dom");
      ctx.expectHttpStatus("GET", "/api/v1/operations/recovery", 403);
      await ctx.visit("member-a", "/operations/jobs");
      await waitNotLoading(ctx.page);
      same(ctx, "no_residual_recovery_rows_after_switch", await ctx.page.locator(".recovery-scroll tbody tr").count(), 0);
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: deliveryId, before_version: recVer,
        after_query_version: queried.etagVersion ?? queried.body.version,
        recovery_version: handed.etagVersion ?? handed.body.version,
      };
      break;
    }
    case "F21":
      await runF21(ctx);
      break;
    default:
      throw new Error(`Unhandled screen ID: ${ctx.item.id}`);
  }
}

// ---------------------------------------------------------------------------
// 5. Cross-flow checks (X1..X10)
// ---------------------------------------------------------------------------
const X7_REASON = "已核對同版發布的兩位會員各自交付。契約頁有逐筆暫停按鈕，但可讀契約的契約作業員不具暫停權，具暫停權的契約主管讀取契約回 403，因此撤權後甲拒讀、乙可讀未驗（對照 qa/test_ux_v4_delivery.py:13-45）";

async function runCross(ctx) {
  const { standard, upgrade, model, private: priv, finance, draft, sales } = ctx.records;
  switch (ctx.item.id) {
    case "X1": {
      const signal = ctx.records.dev10.two_members;
      const [{ delivery }] = signal.members;
      // One decision, signed once, is what every recipient below receives.
      const signed = await observeJson(
        ctx,
        `/api/v1/report-versions/${signal.version}`,
        () => ctx.visit("analyst", `/report-versions/${signal.version}/sign`),
      );
      await waitNotLoading(ctx.page);
      assert.equal(signed.decision_scope?.decision_case_id, signal.decision, "X1 report version belongs to another decision");
      await textIncludes(ctx, "x1_signed_version_visible", ctx.page.locator("#main"), signal.version);
      await textIncludes(ctx, "x1_decision_event_visible", ctx.page.locator("#main"), signed.decision_scope.event_id);
      const pubData = await observeJson(
        ctx,
        `/api/v1/publications/${signal.publication}`,
        () => ctx.visit("service-agent", `/publications/${signal.publication}`),
      );
      assert.equal(pubData.id, signal.publication);
      const delivList = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?publication=${signal.publication}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x1_model_delivery_visible", ctx.page.locator("#main"), delivery);
      const samePub = (delivList?.items || []).filter(r => r.publication_id === signal.publication);
      const x1Res = verifyX1RecipientReceipts(samePub, signal);
      if (x1Res.outcome === "failed") throw new Error(`X1 verification failed: ${x1Res.reason}`);
      const rows = ctx.page.locator(".m09-table-scroll tbody tr");
      same(ctx, "x1_publication_row_count", await rows.count(), x1Res.recipientCount, "dom");
      const header = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" });
      for (const [i, r] of x1Res.recipients.entries()) {
        await rows.filter({ hasText: r.delivery_id }).getByRole("button", { name: "查看原始回執與對帳", exact: true }).click();
        ctx.interact("click", "查看原始回執與對帳", r.delivery_id);
        const recipient = `會員 ${r.customer_id} · 交付 ${r.delivery_id}`;
        const receipt = `回執 ${r.receipt_id} · 事件 ${r.event_id}`;
        await textEq(ctx, `x1_recipient_${i + 1}_delivery`, header.getByText(recipient, { exact: true }), recipient);
        await textIncludes(ctx, `x1_recipient_${i + 1}_state`, header, `目前狀態：${r.state}`);
        await textEq(ctx, `x1_recipient_${i + 1}_receipt`, ctx.page.getByText(receipt, { exact: true }), receipt);
        same(ctx, `x1_recipient_${i + 1}_content`, r.content_sha256, signal.content, "data");
      }
      ctx.item.original_ids = {
        decision_id: signal.decision,
        decision_event_id: signed.decision_scope.event_id,
        report_version_id: signal.version,
        signature_id: signed.signature_id,
        publication_id: signal.publication,
        delivery_id: delivery,
        recipient_count: x1Res.recipientCount,
        recipients: x1Res.recipients,
        content_sha256: signal.content,
        version: samePub.find(row => row.id === delivery)?.version,
      };
      await ctx.after();
      break;
    }
    case "X2": {
      await ctx.visit("member-a", "/entitlements");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x2_member_a_empty", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
      const authorizations = await observeJson(ctx, "/api/v1/member-portfolio-workspaces/withdrawable-authorizations",
        () => ctx.visit("member-b", "/entitlements"));
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x2_member_b_has_contract", ctx.page.locator("#main"), priv.contract);
      const startWithdraw = ctx.page.getByRole("button", { name: "撤回這筆授權" }).first();
      if (await startWithdraw.count() === 0) {
        await ctx.after();
        ctx.setNotRun("member-b 畫面無可點擊之撤回授權按鈕", ["可撤回授權操作入口"]);
        break;
      }
      await startWithdraw.click();
      ctx.interact("click", "撤回這筆授權");
      const confirmWithdraw = ctx.page.getByRole("button", { name: "確認撤回資料授權" });
      await confirmWithdraw.waitFor({ state: "visible" });
      const authResp = await observeJsonWithEtag(
        ctx,
        `/api/v1/member-portfolio-workspaces/${priv.contract}/authorization`,
        () => confirmWithdraw.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "確認撤回資料授權");
      await waitTextInMain(ctx, "x2_withdrawal_confirmed", "已撤回資料授權。");
      await ctx.extra("withdrawn");
      await ctx.visit("member-portfolio-advisor", "/entitlements");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x2_advisor_revoked", ctx.page.locator("#main"), "目前沒有可檢視的親帶契約");
      await ctx.visit("member-portfolio-supervisor", "/entitlements");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x2_supervisor_revoked", ctx.page.locator("#main"), "待會員確認資料用途");
      await ctx.after();
      ctx.item.original_ids = {
        contract_id: priv.contract,
        authorization_id: priv.authorization, policy_sha256: authorizations.policy_sha256,
        before_version: authorizations.items.find(row => row.contract_id === priv.contract).version,
        workspace_version: authResp.etagVersion,
      };
      break;
    }
    case "X3": {
      const nmFix = ctx.records.dev10?.no_match;
      const x3Assessment = nmFix?.assessment_id ?? upgrade.assessment;
      const x3Customer = nmFix?.customer_id ?? standard.customer_id;
      const assessmentDoc = await observeJson(
        ctx,
        `/api/v1/suitability-assessments/${x3Assessment}`,
        () => ctx.visit("suitability-reviewer", `/suitability/assessments/${x3Assessment}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const conclusion = ctx.page.locator("header.m03-panel").filter({ hasText: "適合度詳情" });
      await textEq(ctx, "x3_assessment_visible", conclusion.locator("p.m03-eyebrow"), "適合度詳情");
      await textEq(ctx, "x3_assessment_conclusion", conclusion.locator("h1"), "不適合");
      const section = ctx.page.locator("section[aria-labelledby='matching-title']");
      await section.getByLabel("客戶 ID").fill(x3Customer);
      const matching = await observeJson(ctx, `/api/v1/customers/${x3Customer}/portfolio-matching`,
        () => section.getByRole("button", { name: "查詢", exact: true }).click());
      ctx.interact("click", "查詢目前客戶的匹配結果", x3Customer);
      ctx.item.original_ids = {
        customer_id: x3Customer,
        assessment_id: x3Assessment,
        assessment_state: assessmentDoc?.state ?? null,
        matching_state: matching?.state ?? null,
        matching_reason: matching?.reason ?? null,
        version: matching.version,
      };
      if (matching.state !== "no_match") {
        await ctx.after();
        ctx.setNotRun(
          "當前合成會員甲狀態仍符合資格，缺乏當前 no_match / suitability_denied 會員以驗證全拒禁止申辦（另跑 matching）",
          ["當前狀態為 no_match / suitability_denied 之合成會員"],
        );
        break;
      }
      assert.equal(assessmentDoc?.customer_id, x3Customer, "X3 assessment belongs to another customer");
      assert.equal(assessmentDoc?.state, "not_suitable", "X3 assessment must be not_suitable");
      assert.equal(matching.stale, false, "X3 matching must be current");
      assert.equal(matching.reason, "suitability_denied", "X3 matching reason must be suitability_denied");
      assert.deepEqual(matching.candidates, []);
      assert.equal(matching.assessment_ref, x3Assessment);
      await textEq(ctx, "x3_no_match_empty_candidates", section.locator("h4").first(), "無匹配");
      await textIncludes(ctx, "x3_no_match_reason_visible", section, "適合度未通過，停止推薦");
      await textIncludes(ctx, "x3_matching_assessment_visible", section, x3Assessment);
      same(ctx, "x3_no_choices", await section.locator("tbody tr, input[type=checkbox], button:enabled").filter({ hasText: /選擇|申辦|成交/ }).count(), 0, "dom");
      same(ctx, "x3_empty_table", await section.locator("tbody tr").count(), 0, "dom");
      await ctx.after();
      break;
    }
    case "X4": {
      const appData = await observeJson(
        ctx,
        `/api/v1/subscriptions/applications/${upgrade.rejected}`,
        () => ctx.visit("member-a", `/applications/${upgrade.rejected}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textEq(ctx, "x4_rejected_status", ctx.page.locator("#main dt").filter({ hasText: /^申辦狀態$/ }).locator("xpath=following-sibling::dd[1]"), "拒絕");
      const recheckBtn = ctx.page.getByRole("button", { name: "重新查詢" });
      if (await recheckBtn.count() > 0) {
        await recheckBtn.click();
        ctx.interact("click", "重新查詢拒絕升級案");
        await waitNotLoading(ctx.page);
      }
      assert.equal(appData.preceding_contract_id, standard.contract_id);
      assert.equal(appData.company_acceptance, "rejected");
      assert.deepEqual(appData.entitlement.active_ids, []);
      const [rights, origContract] = await Promise.all([
        ctx.page.waitForResponse(matchAuthPath(`/api/v1/customers/${standard.customer_id}/entitlements`)),
        observeJsonWithEtag(ctx, `/api/v1/contracts/${standard.contract_id}`,
          () => ctx.visit("contract-operator", `/contracts/${standard.contract_id}`)),
      ]);
      assert.equal(rights.status(), 200);
      const active = (await rights.json()).items.filter(row => row.contract_id === standard.contract_id);
      assert.equal(active.length, 1);
      const [entitlement] = active;
      assert.equal(entitlement.state, "active");
      assert.equal(entitlement.service_code, "RESEARCH_ACCESS");
      const row = ctx.page.locator("#main .m02-table-scroll tbody tr").filter({ hasText: entitlement.last_decision_id });
      await textEq(ctx, "x4_service", row.locator("td").nth(0), "RESEARCH_ACCESS");
      await textEq(ctx, "x4_right", row.locator("td").nth(1), "active");
      await textEq(ctx, "x4_decision", row.locator("td").nth(3), entitlement.last_decision_id);
      same(ctx, "x4_not_terminated", await readDlValue(ctx.page.locator("#main dl"), "終止時間"), "未終止");
      await waitNotLoading(ctx.page);
      await textEq(ctx, "x4_original_effective", ctx.page.locator("#main dt").filter({ hasText: /^狀態$/ }).locator("xpath=following-sibling::dd[1]"), "effective");
      await ctx.after();
      ctx.item.original_ids = {
        customer_id: standard.customer_id, entitlement_id: entitlement.id,
        entitlement_version: entitlement.version, decision_id: entitlement.last_decision_id,
        rejected_application_id: upgrade.rejected,
        original_contract_id: standard.contract_id,
        application_version: appData.application_version,
        contract_version: origContract.etagVersion ?? origContract.body.version,
      };
      break;
    }
    case "X5": {
      await observeJson(
        ctx,
        `/api/v1/review-cases/${draft}`,
        () => ctx.visit("analyst", `/reviews/${draft}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "x5_draft_visible", ctx.page.locator("#main"), draft);
      const { body: wbInit, etagVersion: uploadVersion } = await observeJsonWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-workbench`,
        () => ctx.page.reload(),
      );
      await waitNotLoading(ctx.page);

      // 1) Upload v1 draft
      const v1Path = join(ctx.uploadDir, "x5-v1.md");
      writeFileSync(v1Path, "# X5 草稿 v1\n\n待退修初版內容。\n", "utf8");
      if (!wbInit?.report) {
        await ctx.page.locator("input[name='title']").fill("UX4 X5 退修草稿");
        const mInput = ctx.page.locator("input[name='market']");
        if (!(await mInput.inputValue())) await mInput.fill("TWSE");
        const cInput = ctx.page.locator("input[name='instrument_code']");
        if (!(await cInput.inputValue())) await cInput.fill("2330");
      }
      await ctx.page.locator("input[name='file']").setInputFiles(v1Path);
      await ctx.page.locator("textarea[name='change_summary']").fill("X5 v1 初版");
      await ctx.page.locator("textarea[name='signal_text']").fill("X5 合成訊號 v1");
      const v1Upload = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions`,
        () => ctx.page.getByRole("button", { name: "上傳並建立新版本" }).click(),
        201,
      );
      ctx.interact("file_upload", "上傳 X5 v1 草稿");
      await waitNotLoading(ctx.page);
      const v1 = currentUpload(v1Upload.body, 1);

      // 2) Reviewer returns v1
      await ctx.visit("analyst-reviewer", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      const revForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await revForm.waitFor({ state: "visible" });
      await revForm.getByLabel("覆核結果").selectOption("return");
      await revForm.locator("textarea[name='note']").fill("X5 退回補正");
      const returned = await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${v1.id}/review`,
        () => revForm.getByRole("button", { name: "送出覆核" }).click(),
        201,
      );
      ctx.interact("click", "退回 X5 v1 草稿");
      await waitNotLoading(ctx.page);
      await textEq(ctx, "x5_v1_returned_visible", ctx.page.locator("#main").getByText("已記錄 v1 的退回修訂。", { exact: true }).first(), "已記錄 v1 的退回修訂。");

      // 3) Stale-version review 412: keep ctx.page on returned v1 form while page2 uploads v2
      await ctx.page.reload();
      await waitNotLoading(ctx.page);
      const staleForm = ctx.page.locator("form").filter({ has: ctx.page.getByRole("button", { name: "送出覆核" }) }).first();
      await staleForm.waitFor({ state: "visible" });

      const { context: ctx2, page: page2 } = await ctx.openIsolatedPage();
      let v2 = null, reportId;
      try {
        if (!ctx.item.roles_used.includes("analyst")) ctx.item.roles_used.push("analyst");
        await ctx.visitOn(page2, "analyst", `/reviews/${draft}`);
        await waitNotLoading(page2);
        const v2Path = join(ctx.uploadDir, "x5-v2.md");
        writeFileSync(v2Path, "# X5 草稿 v2\n\n補正後待範圍驗證。\n", "utf8");
        await page2.locator("input[name='file']").setInputFiles(v2Path);
        await page2.locator("textarea[name='change_summary']").fill("X5 v2 補正版");
        await page2.locator("textarea[name='signal_text']").fill("X5 合成訊號 v2");
        const [v2Res] = await Promise.all([
          page2.waitForResponse(r =>
            r.request().method() === "POST"
            && new URL(r.url()).pathname === `/api/v1/review-cases/${draft}/research-versions`,
          ),
          page2.getByRole("button", { name: "上傳並建立新版本" }).click(),
        ]);
        same(ctx, "POST x5 v2 upload", v2Res.status(), 201, "http");
        const uploaded = await v2Res.json();
        v2 = currentUpload(uploaded, 2);
        reportId = uploaded.report.id;
        assert.ok(reportId && reportId === v1Upload.body.report.id, "X5 changed reports");
        assert.ok(v2?.id && v2.id !== v1.id, "X5 missing distinct v2 version id");
      } finally {
        await ctx2.close().catch(() => {});
      }

      // Now submit stale review on v1 in ctx.page -> expect 412!
      ctx.expectHttpStatus("POST", `/api/v1/review-cases/${draft}/research-versions/${v1.id}/review`, 412);
      await staleForm.getByLabel("覆核結果").selectOption("approve");
      for (const box of ["source_confirmed", "figures_confirmed", "risks_confirmed"]) {
        await staleForm.locator(`input[name='${box}']`).check();
      }
      await staleForm.locator("textarea[name='note']").fill("X5 舊版覆核應回 412");
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/review-cases/${draft}/research-versions/${v1.id}/review`,
        () => staleForm.getByRole("button", { name: "送出覆核" }).click(),
        412,
      );
      ctx.interact("click", "舊版覆核觸發 412");
      // A 412 reloads ResearchWorkbench and replaces the review form.
      const message = "版次已更新，請重新核對後送出。";
      const notice = ctx.page.locator("section.research-workbench > p[role='status']").filter({ hasText: message });
      await textEq(ctx, "x5_stale_review_412_visible", notice, message);

      // 4) Reload as analyst -> scope pending & freeze refused
      await ctx.visit("analyst", `/reviews/${draft}`);
      await waitNotLoading(ctx.page);
      await textEq(ctx, "x5_scope_pending_visible", ctx.page.locator("#main").getByText("發布範圍待整合驗證，此版可編修及覆核。", { exact: true }).first(), "發布範圍待整合驗證，此版可編修及覆核。");
      const v2Detail = await observeJson(
        ctx,
        `/api/v1/report-versions/${v2.id}`,
        () => ctx.visit("analyst", `/report-versions/${v2.id}/sign`),
      );
      await waitNotLoading(ctx.page);
      // UI-16 has no freeze action. Inspect the current row in UI-15, never click freeze.
      const versions = await observeJson(ctx, `/api/v1/reports/${reportId}/versions`, () =>
        ctx.page.getByRole("button", { name: "查看所有報告版本", exact: true }).click());
      ctx.interact("click", "查看所有報告版本");
      const rows = versions.items.filter(row => row.version_number === v2.version_number);
      assert.equal(rows.length, 1, "X5 missing or duplicate v2");
      for (const observed of [v2Detail, rows[0]]) {
        assert.ok(observed.id === v2.id && observed.report_id === reportId && observed.version === v2.version
          && observed.version_number === v2.version_number, "X5 wrong report version");
        assert.ok(Array.isArray(observed.allowed_actions)
          && !observed.allowed_actions.includes("freeze_report_version"), "X5 draft allows freeze");
      }
      const current = ctx.page.locator(".m07-timeline li[aria-current='step']");
      await textEq(ctx, "x5_current_version", current.locator("strong"), `v${v2.version_number}`);
      const freezeBtn = current.getByRole("button", { name: "凍結此版本", exact: true });
      await textEq(ctx, "x5_freeze_label", freezeBtn, "凍結此版本");
      same(ctx, "x5_draft_cannot_freeze", await freezeBtn.isDisabled(), true, "dom");
      await ctx.extra("freeze");

      // 5) Zero publication & zero delivery for v1/v2 (never fill review_case_id into member filter!)
      // UI-17 requires a route parameter. M maps synthetic-id to the list view.
      const pubList = await observeJson(ctx, "/api/v1/publications", () => ctx.visit("service-agent", "/publications/synthetic-id"));
      const main = ctx.page.locator("#main");
      assert.ok(!pubList.next_cursor, "X5 incomplete publication list");
      for (const pub of pubList.items) {
        const row = main.getByRole("row").filter({ hasText: pub.id });
        await row.locator("summary").click();
        ctx.interact("click", "簽署與受眾快照", pub.id);
        await textEq(ctx, "x5_published_version", row.getByText(`報告版本 ${pub.report_version_id}`, { exact: true }),
          `報告版本 ${pub.report_version_id}`);
      }
      await textIncludes(ctx, "x5_control_publication", main, model.publication);
      const publicationText = await main.innerText();
      await ctx.extra("publications");
      const delivData = await observeJson(ctx, "/api/v1/deliveries", () => ctx.visit("delivery-operator", "/deliveries"));
      assert.ok(!delivData.next_cursor, "X5 incomplete delivery list");
      await main.getByText(model.delivery, { exact: false }).first().waitFor({ state: "visible" });
      await textIncludes(ctx, "x5_control_delivery", main, model.delivery);
      const deliveryText = await main.innerText();
      const drafts = [v1.id, v2.id];
      const isolation = checkDraftIsolation(pubList.items, delivData.items, drafts);
      same(ctx, "x5_zero_publication_for_draft", isolation.published || drafts.some(id => publicationText.includes(id)), false);
      same(ctx, "x5_zero_delivery_for_draft", isolation.delivered || drafts.some(id => deliveryText.includes(id)), false);
      await ctx.after();
      ctx.runState.draftV1Id = v1.id;
      ctx.runState.draftV2Id = v2.id;
      ctx.item.original_ids = {
        review_case_id: draft, report_id: reportId, publication_id: model.publication, delivery_id: model.delivery,
        upload_version: uploadVersion,
        v1_revision: v1.version,
        returned_revision: currentUpload(returned.body, 1).version,
        reupload_version: returned.etagVersion,
        v1_version_id: v1.id,
        v2_version_id: v2.id,
        v1_version_number: v1.version_number,
        v2_version_number: v2.version_number,
        review_version: v2.version,
      };
      break;
    }
    case "X6": {
      const x = ctx.scenarios.X6;
      const recoveryPath = "/api/v1/operations/recovery";
      const actionsPath = `${recoveryPath}/${x.signature}/actions`;
      const versionPath = `/api/v1/report-versions/${x.version}`;
      const row = ctx.page.locator(`#recovery-signature-${x.signature}`);
      const detail = ctx.page.locator(".recovery-detail");
      const query = detail.getByRole("button", { name: "查詢原始結果" });
      const back = detail.getByRole("button", { name: "返回佇列" });
      const drill = ctx.page.getByRole("button", { name: "查看Unknown 未解時間來源", exact: true });

      const statusSign = await observeJson(ctx, versionPath, () => ctx.visit("compliance-reviewer", `/report-versions/${x.version}/sign`));
      void statusSign;
      await ctx.before();
      const signBtn = ctx.page.locator(".m07-panel button").filter({ hasText: "確認簽署" });
      same(ctx, "x6_sign_disabled", await signBtn.isDisabled(), true);
      await ctx.page.getByRole("link", { name: "查詢分析師簽章原筆與安全恢復" }).click();
      ctx.interact("click", "查詢分析師簽章原筆與安全恢復");
      await row.press("Enter");
      ctx.interact("keyboard", "展開原筆簽章列", "Enter");
      await query.waitFor({ state: "visible" });
      await back.press("Enter");
      ctx.interact("keyboard", "返回佇列", "Enter");
      await detail.waitFor({ state: "detached" });
      const backState = await row.evaluate(btn => ({
        sameRow: document.activeElement === btn,
        focusVisible: btn.matches(":focus-visible"),
        collapsed: btn.getAttribute("aria-expanded") === "false",
      }));
      same(ctx, "x6_return_same_row", backState.sameRow, true);
      same(ctx, "x6_return_focus_visible", backState.focusVisible, true);
      same(ctx, "x6_return_collapsed", backState.collapsed, true);

      const reopened = await observeJsonWithEtag(ctx, `${recoveryPath}/${x.signature}`, () => ctx.page.keyboard.press("Enter"));
      ctx.interact("keyboard", "重新展開原筆簽章列", "Enter");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const original = await readDlValue(detail.locator(".recovery-facts"), "原物件 ID");
      same(ctx, "x6_original_id", original, x.signature);

      let postCount = 0;
      const counter = req => {
        if (new URL(req.url()).pathname === actionsPath && req.method() === "POST") postCount++;
      };
      ctx.page.on("request", counter);
      try {
        ctx.expectHttpStatus("POST", actionsPath, 404);
        await Promise.all([
          ctx.page.waitForResponse(matchAuth(actionsPath, "POST")),
          ctx.page.waitForResponse(matchAuth(recoveryPath)),
          query.click(),
        ]);
        ctx.interact("click", "查詢原始結果");
        const alert = detail.getByRole("alert");
        await alert.waitFor({ state: "visible" });
        await textIncludes(ctx, "x6_revoked_alert", alert, "找不到原業務物件");
        same(ctx, "x6_single_lookup_post", postCount, 1);
        same(ctx, "x6_no_residual_rows", await row.count(), 0);
        same(ctx, "x6_no_residual_facts", await detail.locator(".recovery-facts").count(), 0);
        same(ctx, "x6_no_residual_actions", await detail.locator(".recovery-actions").count(), 0);
      } finally {
        ctx.page.off("request", counter);
      }
      await ctx.extra("revoked");

      await back.press("Enter");
      await detail.waitFor({ state: "detached" });
      ctx.expectHttpStatus("GET", versionPath, 404);
      await observeJson(ctx, versionPath, () => ctx.visit("compliance-reviewer", `/report-versions/${x.version}/sign`), null, 404);
      await textEq(ctx, "x6_version_denied", ctx.page.getByText("無權限或版本不存在。", { exact: true }), "無權限或版本不存在。");
      same(ctx, "x6_no_m07_panels", await ctx.page.locator(".m07-panel").count(), 0);

      await visitF21(ctx, "compliance-reviewer", "/crm/funnel", true);
      await textIncludes(ctx, "x6_kpi_denied", ctx.page.locator(".analytics"), "目前身分無權查看此資料。");
      same(ctx, "x6_kpi_no_drill", await drill.count(), 0);

      await visitF21(ctx, "analyst-reviewer", "/crm/funnel");
      await observeJson(ctx, `${metricsPath}/unknown_resolution_time/records`, () => drill.click());
      ctx.interact("click", "查看Unknown 未解時間來源");
      await textIncludes(ctx, "x6_reviewer_sees_pending", ctx.page.locator(".analytics-drill"), x.signature);

      await ctx.visit("analyst-reviewer", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await row.press("Enter");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      same(ctx, "x6_reviewer_original_id", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), x.signature);
      await ctx.after();
      ctx.item.original_ids = {
        signature_id: x.signature,
        before_version: reopened.etagVersion ?? reopened.body.version,
        report_version_id: x.version,
        report_version_number: statusSign.version_number,
      };
      break;
    }
    case "X7": {
      const signal = ctx.records.dev10.two_members;
      const [first, second] = signal.members;
      const delivData = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?publication=${signal.publication}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const main = ctx.page.locator("#main");
      await textIncludes(ctx, "x7_first_delivery_visible", main, `${signal.publication} 交付 ${first.delivery}`);
      await textIncludes(ctx, "x7_second_delivery_visible", main, `${signal.publication} 交付 ${second.delivery}`);
      const samePub = (delivData?.items || []).filter(r => r.publication_id === signal.publication);
      const firstRow = samePub.find(r => r.id === first.delivery);
      assert.ok(firstRow && samePub.some(r => r.id === second.delivery), "X7 deliveries missing");

      // The contract page has a 暫停 button per entitlement. The operator who can read the page may not suspend.
      const contractPath = `/api/v1/contracts/${signal.contract}`;
      const entitlementsPath = `/api/v1/customers/${first.customer}/entitlements`;
      const suspendButtons = ctx.page.getByRole("button", { name: "暫停", exact: true });
      const entitlementsRead = ctx.page.waitForResponse(matchAuthPath(entitlementsPath));
      await observeJson(ctx, contractPath, () => ctx.visit("contract-operator", `/contracts/${signal.contract}`));
      const entitlementsRes = await entitlementsRead;
      same(ctx, `GET ${entitlementsPath}`, entitlementsRes.status(), 200, "http");
      const entitlement = (await entitlementsRes.json()).items.find(row => row.id === first.entitlement);
      await suspendButtons.first().waitFor({ state: "visible" });
      // Both fields are required before any button is enabled, so fill them first.
      await ctx.page.getByLabel("原因代碼").fill("x7_single_member");
      ctx.interact("fill", "原因代碼", "x7_single_member");
      await ctx.page.getByLabel("證據 ID").fill(ctx.records.support.evidence);
      ctx.interact("fill", "證據 ID", ctx.records.support.evidence);
      await textIncludes(ctx, "x7_operator_cannot_suspend", main, "不具暫停權限的原因由伺服器決定，按鈕不可操作。");
      let enabled = 0;
      for (const button of await suspendButtons.all()) enabled += await button.isEnabled() ? 1 : 0;
      same(ctx, "x7_operator_enabled_suspend_buttons", enabled, 0);
      await ctx.extra("operator-contract");

      // The supervisor may suspend, but M02 refuses to show that role the contract.
      ctx.expectHttpStatus("GET", contractPath, 403);
      await observeJson(ctx, contractPath, () => ctx.visit("contract-supervisor", `/contracts/${signal.contract}`), null, 403);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x7_supervisor_contract_denied", main, "無權限查看此契約。");
      same(ctx, "x7_supervisor_suspend_buttons", await suspendButtons.count(), 0);
      ctx.item.original_ids = {
        model_publication: signal.publication,
        report_version_id: signal.version,
        model_delivery: first.delivery,
        member_b_delivery: second.delivery,
        recipient_count: new Set(samePub.map(r => r.customer_id)).size,
        customer_id: first.customer,
        contract_id: signal.contract,
        entitlement_id: first.entitlement,
        entitlement_version: entitlement?.version,
        version: firstRow.version,
        suspended_entitlement_id: null,
      };
      await ctx.after();
      ctx.setNotRun(X7_REASON, ["契約主管可讀取契約與服務權限，並在契約頁暫停單戶權益"]);
      break;
    }
    case "X8": {
      await ctx.visit("finance-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const row = ctx.page.locator(`#recovery-refund-${finance.pending}`);
      if (await row.count() === 0) {
        await ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click();
        await waitNotLoading(ctx.page);
      }
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${finance.pending}`, () => row.click());
      ctx.interact("click", "開啟待查原退款列", finance.pending);
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const keyBefore = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
      await observeJson(ctx, `/api/v1/operations/recovery/${finance.pending}/actions`, () => queryBtn.click(), null, 200, "POST");
      ctx.interact("click", "同鍵查詢原始結果", finance.pending);
      await waitNotLoading(ctx.page);
      const keyAfter = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      same(ctx, "x8_same_lookup_key", keyAfter, keyBefore, "dom");

      await ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x8_pending_unknown", ctx.page.locator("#main"), "外部結果未知，待查原單");
      same(ctx, "x8_no_resubmit_button", await ctx.page.getByRole("button", { name: "向 PSP 送出已核准退款" }).count(), 0, "dom");

      // Two different refunds: the pending one above is only looked up again. The callback replay ran on this confirmed one.
      const replay = ctx.records.dev10?.x8_replay;
      assert.ok(replay?.available, `X8 replay fixture unavailable: ${replay?.handoff_reason ?? "missing"}`);
      assert.notEqual(replay.refund_id, finance.pending, "X8 replayed refund must not be the pending refund");
      await ctx.visit("finance-operator", `/finance/refunds/${replay.refund_id}`);
      await waitNotLoading(ctx.page);
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${replay.refund_id}/impact`,
        () => ctx.page.getByRole("button", { name: "重查進度" }).click(),
      );
      ctx.interact("click", "重查原退款調帳影響", replay.refund_id);
      await waitNotLoading(ctx.page);
      same(ctx, "x8_refund_adjusted_state", impact?.refund?.state, "accounting_adjusted", "data");
      same(ctx, "x8_journal_matches_record", impact?.journal?.id, replay.journal_ids_after[0], "data");
      same(ctx, "x8_receipt_matches_record", impact?.provider_receipt_asset_id, replay.receipt_id, "data");
      await textIncludes(ctx, "x8_confirmed_single_journal", ctx.page.locator("#main"), replay.journal_ids_after[0]);
      same(ctx, "x8_no_replay_control",
        await ctx.page.getByRole("button", { name: /重放回調|重送回調|webhook/i }).count(), 0);
      const replayError = x8ReplayError(replay, impact?.refund?.version);
      if (replayError) throw new Error(`X8 synthetic callback replay failed: ${replayError}`);
      ctx.item.original_ids = {
        before_version: opened.etagVersion ?? opened.body.version,
        pending_refund_id: finance.pending,
        lookup_key_sha256: keyAfter,
        confirmed_refund_id: replay.refund_id,
        journal_id: impact.journal.id,
        receipt_id: impact.provider_receipt_asset_id,
        refund_version: impact.refund.version,
        synthetic_webhook_replay: replay,
      };
      await ctx.after();
      ctx.setNotRun(
        "已分列核對兩筆退款。待查退款以原鍵查回且不可重送。另一筆已確認退款在收證環境重放同一 PSP 回調，送出及同來源分錄前後各 1 筆。管理端沒有重放 PSP 回調的入口，畫面重放未驗（另驗 qa/test_ux_v4_finance.py）",
        ["管理端或受控工作階段可觸發 PSP 退款回調重放入口"],
      );
      break;
    }
    case "X9": {
      const paymentId = ctx.records.aml.refer_last;
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      ctx.interact("fill", "案件、申請或原付款 ID", paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      ctx.interact("click", "搜尋受限案件");
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      await caseBtn.waitFor({ state: "visible" });
      const caseId = normalizeText(await caseBtn.innerText());
      const officerCase = await observeJson(
        ctx,
        `/api/v1/aml/cases/${caseId}`,
        () => caseBtn.click(),
      );
      ctx.interact("click", "AML 專責開啟受限案件", caseId);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x9_officer_sees_case", ctx.page.locator("#main"), caseId);

      const supCase = await observeJson(
        ctx,
        `/api/v1/aml/cases/${caseId}`,
        () => ctx.visit("aml-supervisor", `/aml/cases/${caseId}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x9_supervisor_sees_case", ctx.page.locator("#main"), caseId);

      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 404);
      const [salesCaseRes] = await Promise.all([
        ctx.page.waitForResponse(
          res => res.request().method() === "GET" && new URL(res.url()).pathname === `/api/v1/aml/cases/${caseId}`,
          { timeout: 10000 },
        ).catch(() => null),
        ctx.visit("sales", `/aml/cases/${caseId}`),
      ]);
      await waitNotLoading(ctx.page);
      const salesCaseStatus = salesCaseRes?.status() ?? null;
      ctx.check("x9_sales_case_http_denied", [403, 404].includes(salesCaseStatus), "403 or 404", salesCaseStatus, "http");
      await textIncludes(ctx, "x9_sales_denied_aml_case", ctx.page.locator("#main"), "無權限檢視此資料");
      const salesDeniedText = normalizeText(await ctx.page.locator("#main").innerText());
      const salesAttCount = await ctx.page.locator("a[href*='/attachments'], button:has-text('附件')").count();
      same(ctx, "x9_sales_no_restricted_attachment", salesAttCount, 0, "dom");

      await ctx.visit("sales", "/aml/cases");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "x9_sales_neutral_panel", ctx.page.locator("#main"), "申請檢核狀態");
      const salesQueueText = normalizeText(await ctx.page.locator("#main").innerText());
      const expectedSecondTenant = ctx.records.dev10?.x9_second_tenant?.identity_key ?? SECOND_TENANT_KEY;
      const expectedSecondTenantId = ctx.records.dev10?.x9_second_tenant?.tenant_id ?? SECOND_TENANT_ID;
      const secondTenantOpt = await ctx.page.locator(".identity select option").evaluateAll(
        (opts, targetKey) => opts.some(o => o.value === targetKey) ? targetKey : null,
        expectedSecondTenant,
      );
      const validSecondTenant = (
        expectedSecondTenant === SECOND_TENANT_KEY
        && expectedSecondTenantId === SECOND_TENANT_ID
        && secondTenantOpt === SECOND_TENANT_KEY
        && SECOND_TENANT_IDENTITY_RE.test(secondTenantOpt)
        && !VALID_SYNTHETIC_ROLES.has(secondTenantOpt)
      ) ? secondTenantOpt : null;
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        case_version: supCase.version,
        cross_tenant_identity: validSecondTenant,
        cross_tenant_id: validSecondTenant ? expectedSecondTenantId : null,
      };
      if (!validSecondTenant) {
        await ctx.after();
        ctx.setNotRun(
          "已完成 AML 專責／主管覆核與業務 403/404 拒讀及中性視圖驗證；惟管理端合成工作階段僅具單一租戶身分，無法於瀏覽器驗證跨租戶查無（另驗 qa/test_ux_v4_aml.py）",
          ["第二租戶合成身分"],
        );
        break;
      }
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 404);
      const [crossRes] = await Promise.all([
        ctx.page.waitForResponse(
          res => res.request().method() === "GET" && new URL(res.url()).pathname === `/api/v1/aml/cases/${caseId}`,
          { timeout: 10000 },
        ).catch(() => null),
        ctx.visit(validSecondTenant, `/aml/cases/${caseId}`),
      ]);
      await waitNotLoading(ctx.page);
      const crossStatus = crossRes?.status() ?? null;
      const crossBody = crossRes ? await crossRes.text().catch(() => "") : "";
      const crossVisible = normalizeText(await ctx.page.locator("#main").innerText());
      const x9Res = verifyX9CrossTenantIsolation({
        salesCaseStatus,
        salesDeniedText,
        salesQueueText,
        crossTenantCaseStatus: crossStatus,
        crossTenantBody: crossBody,
        crossTenantVisibleText: crossVisible,
        restrictedIds: [caseId, paymentId],
      });
      if (!x9Res.ok) {
        throw new Error(`X9 cross-tenant isolation failed: ${x9Res.reason}`);
      }
      same(ctx, "x9_cross_tenant_http_status", crossStatus, 404, "http");
      ctx.check(
        "x9_cross_tenant_not_found",
        /找不到|不存在|查無|無權限|not found/i.test(crossVisible) && !crossVisible.includes(caseId),
        "找不到 or 不存在 or 無權限",
        crossVisible,
        "dom",
      );
      await ctx.after();
      break;
    }
    case "X10": {
      const clock = ctx.records.dev10.rule_clock;
      const before = await observeJson(ctx, "/api/v1/crm/sources/S01/cohorts",
        () => ctx.visit("sales-supervisor", "/crm/funnel"));
      const history = before.cohorts.filter(row => row.success_rate != null);
      assert.ok(history.length === 1 && history[0].rule_number === 1, "X10 needs one mature v1 cohort before the change");
      const baseline = await observeJson(ctx, "/api/v1/crm/sources/S01",
        () => ctx.visit("sales-supervisor", "/crm/worklists"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const s01Tab = ctx.page.getByRole("button", { name: /^S01\b/ }).first();
      await s01Tab.click();
      ctx.interact("click", "切換 S01 來源規則");
      await waitNotLoading(ctx.page);
      const draftDetails = ctx.page.locator("details").filter({ hasText: "建立下一版草稿" }).first();
      const baselineRule = baseline.rules.find(rule => rule.number === 1);
      await draftDetails.locator("summary").click();
      ctx.interact("click", "展開建立下一版草稿");
      // The field takes Taipei wall-clock minutes.
      const effectiveTaipei = new Date(Date.parse(clock.effective_from) + 8 * 3600_000).toISOString().slice(0, 16);
      await draftDetails.locator("input[name='effective_from']").fill(effectiveTaipei);
      const drafted = await waitApiPost(ctx, "/api/v1/crm/sources/S01/rules", () =>
        draftDetails.getByRole("button", { name: "儲存草稿" }).click(),
      );
      ctx.interact("click", "儲存 v2 草稿");
      await waitNotLoading(ctx.page);
      const v2RuleVersion = drafted.number;
      assert.equal(v2RuleVersion, 2);
      const simBtn = ctx.page.getByRole("button", { name: "模擬" }).first();
      await simBtn.waitFor({ state: "visible" });
      const simulated = await waitApiPost(ctx, "/api/v1/crm/sources/S01/rules", () => simBtn.click());
      assert.equal(simulated.number, v2RuleVersion);
      ctx.interact("click", "模擬 v2 規則");
      await waitNotLoading(ctx.page);

      await ctx.visit("sales-supervisor-2", "/crm/worklists");
      await waitNotLoading(ctx.page);
      await ctx.page.getByRole("button", { name: /^S01\b/ }).first().click();
      await waitNotLoading(ctx.page);
      const approveBtn = ctx.page.getByRole("button", { name: "核准生效排程" }).first();
      await approveBtn.waitFor({ state: "visible" });
      const approved = await waitApiPost(ctx, "/api/v1/crm/sources/S01/rules", () => approveBtn.click());
      ctx.interact("click", "異人核准 v2 生效排程");
      await waitNotLoading(ctx.page);
      assert.equal(approved.number, v2RuleVersion);
      const ruleRow = ctx.page.locator(".m10-table-scroll tbody tr").filter({
        has: ctx.page.locator("td:first-child", { hasText: new RegExp(`^v${v2RuleVersion}$`) }),
      }).first();
      await ruleRow.waitFor({ state: "visible" });
      const ruleVerText = normalizeText(await ruleRow.locator("td").nth(0).innerText());
      const ruleStatusText = normalizeText(await ruleRow.locator("td").nth(2).innerText());
      const rowActual = `${ruleVerText} · ${ruleStatusText}`;
      ctx.check(
        "x10_v2_approved_visible",
        ruleVerText === `v${v2RuleVersion}` && ruleStatusText === "已核准",
        `v${v2RuleVersion} · 已核准`,
        rowActual,
        "dom",
      );

      const verFilter = ctx.page.getByLabel("篩選已處理結果的規則版本");
      if (await verFilter.count() > 0) {
        await verFilter.selectOption("1");
        ctx.interact("select", "篩選規則版本", "1");
        await waitNotLoading(ctx.page);
      }
      // The rest runs on the synthetic M10 clock: a v1 batch, v2 taking effect, a v2 batch, then both windows closed.
      await withRuleClock(ctx.repoDir, async reach => {
        const batches = {};
        for (const [stage, number] of [["v1_batch", 1], ["v2_batch", v2RuleVersion]]) {
          reach(stage);
          const source = await observeJson(ctx, "/api/v1/crm/sources/S01",
            () => ctx.visit("sales-supervisor", "/crm/worklists"), null, 200, "GET", "sales-supervisor");
          await waitNotLoading(ctx.page);
          same(ctx, `x10_${stage}_clock`, source.as_of, clock[stage], "data");
          const activeRow = ctx.page.locator(".m10-table-scroll tbody tr").filter({
            has: ctx.page.locator("td:first-child", { hasText: new RegExp(`^v${number}$`) }),
          }).first();
          same(ctx, `x10_${stage}_active_rule`, normalizeText(await activeRow.locator("td").nth(2).innerText()), "生效中");
          const generated = await waitApiPost(ctx, "/api/v1/crm/sources/S01/generations", () =>
            ctx.page.getByRole("button", { name: "產生名單並公平分派", exact: true }).click());
          ctx.interact("click", "產生名單並公平分派", `v${number}`);
          batches[number] = generated.decisions.filter(row => row.opportunity_id).map(row => row.opportunity_id);
          await textEq(ctx, `x10_${stage}_receipt`, ctx.page.getByText(/^已處理 \d+ 筆，分派 \d+ 筆。$/),
            `已處理 ${generated.decisions.length} 筆，分派 ${batches[number].length} 筆。`);
          await waitNotLoading(ctx.page);
        }
        reach("matured");
        const supCohorts = await observeJson(ctx, "/api/v1/crm/sources/S01/cohorts",
          () => ctx.visit("sales-supervisor", "/crm/funnel"));
        await waitNotLoading(ctx.page);
        same(ctx, "x10_matured_clock", supCohorts.as_of, clock.matured, "data");
        await textVersionToken(ctx, "x10_funnel_v1", ctx.page.locator("#main"), "v1");
        const pair = compareMatureCohorts(supCohorts, 1, v2RuleVersion);
        if (pair.outcome !== "passed") throw new Error(`X10 verification failed: ${pair.reason}`);
        for (const [number, row] of [[1, pair.baseline], [v2RuleVersion, pair.current]]) {
          same(ctx, `x10_v${number}_batch_is_the_cohort`, [...row.opportunity_ids].sort().join(" "), batches[number].sort().join(" "), "data");
        }
        // The supervisor's matching panels disappear after switching to marketing.
        const panels = ctx.page.locator("section[aria-label='原型 07 業務績效與篩選品質']").locator("section.m10-panel");
        const [kept] = history;
        const after = supCohorts.cohorts.find(row => cohortId(row) === cohortId(kept));
        for (const [label, row] of [["history", after], ["v1", pair.baseline], ["v2", pair.current]]) {
          assert.ok(row, `X10 ${label} cohort missing`);
          const panel = panels.nth(supCohorts.cohorts.indexOf(row));
          const cell = panel.locator("tbody tr").first().locator("td").nth(1);
          await ctx.ensureVisibleInViewport(cell, "來源整體樣本／分母");
          const actual = normalizeText(await panel.locator("h3").innerText()) + " · " + normalizeText(await cell.innerText());
          // 改規則不改舊分母: the older cohort is compared with what was read before v2 existed.
          const wanted = label === "history" ? kept : row;
          same(ctx, `x10_${label}_mature_denominator_visible`, actual,
            wanted.offer + "・v" + wanted.rule_number + "・" + wanted.month + " · " + cohortCounts(wanted));
        }
        await ctx.extra("two-versions");

        let mktNavType = "goto";
        const mktCohorts = await observeJson(
          ctx,
          "/api/v1/crm/sources/S01/cohorts",
          async () => { mktNavType = (await ctx.visit("marketing", "/crm/funnel")) || "goto"; },
        );
        ctx.interact(mktNavType, "行銷檢視 S01 績效", "/crm/funnel");
        await waitNotLoading(ctx.page);
        same(ctx, "x10_marketing_no_drill_link", await ctx.page.getByRole("link", { name: "查看來源規則與候選" }).count(), 0, "dom");
        const leak = checkMarketingCohorts(mktCohorts);
        if (leak) throw new Error(`X10 verification failed: ${leak.reason}`);
        ctx.item.original_ids = {
          sales_s01: sales.S01,
          baseline_revision: baselineRule.revision,
          draft_revision: drafted.revision,
          simulated_revision: simulated.revision,
          approved_revision: approved.revision,
          rule_version: `v${v2RuleVersion}`,
          baseline_rule_version: "v1",
          draft_effective_from: drafted.effective_from,
          m10_clock: { v1_batch: clock.v1_batch, v2_batch: clock.v2_batch, matured: clock.matured },
          v1_mature_denominator: pair.v1MatureDenominator,
          v2_mature_denominator: pair.v2MatureDenominator,
          v1_mature_opportunity_ids: [...pair.baseline.opportunity_ids],
          v2_mature_opportunity_ids: [...pair.current.opportunity_ids],
          compared_cohort: {
            offer: pair.baseline.offer, month: pair.baseline.month,
            segment: pair.baseline.segment, campaign: pair.baseline.campaign,
            observation_window_days: pair.baseline.maturity_days,
          },
          history_month: kept.month,
          history_denominator: kept.denominator,
          history_opportunity_ids: [...kept.opportunity_ids],
        };
        ctx.check(
          "x10_data_dual_mature_denominators",
          pair.v1MatureDenominator > 0 && pair.v2MatureDenominator > 0,
          ">= 1",
          Math.min(pair.v1MatureDenominator, pair.v2MatureDenominator),
          "data",
        );
        await ctx.after();
      });
      break;
    }
    default:
      throw new Error(`Unhandled cross ID: ${ctx.item.id}`);
  }
}

// ---------------------------------------------------------------------------
// 6. Interactions (keyboard, forms, handoff, receipts)
// ---------------------------------------------------------------------------
async function refundPreview(ctx, trace, validateMissing) {
  const { finance, standard } = ctx.records;
  await ctx.page.getByLabel("退款理由代碼").fill("form_validation_check");
  await ctx.page.getByLabel("試算政策版本").fill("v1");
  await ctx.page.getByLabel("客戶退款申請證據 ID").fill(finance.request_evidence);
  // An overpayment is a 409. The matrix calls for an earned reversal without a recognition (422).
  assert.ok(standard.invoice_line_id && finance.recognition && trace?.payment_id === standard.payment_id);
  assert.ok(trace.invoice?.lines.some(line => line.invoice_line_id === standard.invoice_line_id));
  assert.ok(trace.recognitions?.some(row => row.recognition_id === finance.recognition));
  await ctx.page.getByLabel("原發票明細").first().selectOption(standard.invoice_line_id);
  const recognition = ctx.page.getByLabel("原收入認列").first();
  const earnedInput = ctx.page.getByLabel("已認列沖回").first();
  assert.equal(await recognition.inputValue(), "");
  await earnedInput.fill("100");
  if (validateMissing) {
    ctx.expectHttpStatus("POST", "/api/v1/finance/refunds/preview", 422);
    await waitApiPostWithEtag(
      ctx,
      "/api/v1/finance/refunds/preview",
      () => ctx.page.getByRole("button", { name: "試算" }).click(),
      422,
    );
    ctx.interact("click", "已認列沖回未選原收入認列");
    const reason = "earned_reversal_amount requires recognition_id";
    await textIncludes(ctx, "forms_missing_recognition", ctx.page.locator("#main [role='alert']").filter({ hasText: reason }), reason);
    same(ctx, "forms_cross_field_input_kept", await earnedInput.inputValue(), "100", "dom");
    await ctx.extra("f15-validation");
  }
  // 4) Corrected state & receipt (修正後狀態及回執)
  await recognition.selectOption(finance.recognition);
  const previewRes = await waitApiPostWithEtag(
    ctx,
    "/api/v1/finance/refunds/preview",
    () => ctx.page.getByRole("button", { name: "試算" }).click(),
    200,
  );
  ctx.interact("click", validateMissing ? "補選原收入認列後重送試算" : "依原收入認列試算退款");
  const preview = previewRes.body;
  assert.equal(preview?.original_payment_id, standard.payment_id);
  assert.deepEqual(preview.requested_amount, { amount: "100", currency: "TWD" });
  assert.equal(preview.allocations?.length, 1);
  assert.equal(preview.allocations[0].invoice_line_ref, standard.invoice_line_id);
  assert.equal(preview.allocations[0].recognition_id, finance.recognition, "forms preview recognition mismatch");
  assert.deepEqual(preview.allocations[0].earned_reversal_amount, preview.requested_amount);
  assert.ok(HEX64.test(preview.preview_sha256));
  ctx.check("refund_preview_sha256", HEX64.test(preview.preview_sha256), "64-hex sha256", preview.preview_sha256, "data");
  const previewPanel = ctx.page.locator("section[aria-label='退款試算結果']");
  await previewPanel.waitFor({ state: "visible" });
  const receiptLine = await previewPanel.locator("p").first().innerText();
  same(ctx, "forms_corrected_preview_receipt", normalizeText(receiptLine.split(" · ")[0]), "退款 100 TWD", "dom");
  await textIncludes(ctx, "forms_f15_visible", ctx.page.locator("#main"), "依原發票試算退款");
  return preview;
}

async function runInteraction(ctx) {
  const { standard, support, draft, model, private: priv, audit, finance } = ctx.records;
  switch (ctx.item.id) {
    case "forms": {
      // 1) Blank submission (空白) on /applications lookup
      await ctx.visit("member-a", "/applications");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.locator(".lookup input").first();
      await lookup.fill("   ");
      ctx.interact("fill", "空白申辦查詢", "   ");
      await ctx.page.getByRole("button", { name: "開啟", exact: true }).click();
      ctx.interact("click", "送出空白查詢");
      await waitTextInMain(ctx, "forms_blank_error", "請輸入訂閱申辦 ID");

      // 2) Format error (格式錯) with input preserved
      // Checkout renders the form before the matching request chooses its controls.
      const matchingPath = "/api/v1/member/portfolio-matching";
      const form = ctx.page.locator("form.panel").filter({ has: ctx.page.getByRole("heading", { name: /訂閱申辦 · 模型訊號訂閱/ }) });
      const matched = await observeJsonWithEtag(ctx, matchingPath,
        () => ctx.page.getByRole("button", { name: /選擇模型訊號訂閱/ }).first().click());
      let matching = matched.body;
      let resumedVersion;
      if (matching.declined) {
        const resumed = await observeJsonWithEtag(ctx, matchingPath + "/selection",
          () => form.getByRole("button", { name: "重新選擇模型" }).click(), null, 200, "POST");
        matching = resumed.body;
        resumedVersion = resumed.etagVersion;
      }
      if (matching.handoff_id) {
        await textEq(ctx, "forms_confirmed_handoff", form.locator("section p"), `模型選擇已確認 · ${matching.handoff_id}`);
      } else {
        const checks = form.locator("input[type='checkbox']:enabled");
        await checks.nth(1).waitFor({ state: "visible" });
        await checks.nth(0).check();
        await checks.nth(1).check();
      }
      const preceding = form.getByLabel("原契約 ID（僅升級填寫）");
      await preceding.fill("bad-contract");
      ctx.expectHttpStatus("POST", "/api/v1/subscriptions/applications", 422);
      const submitInvalid = async () => {
        await waitApiPostWithEtag(ctx, "/api/v1/subscriptions/applications",
          () => ctx.page.getByRole("button", { name: "建立申辦" }).click(), 422);
      };
      if (matching.handoff_id) await submitInvalid();
      else matching = await observeJson(ctx, matchingPath + "/selection", submitInvalid, null, 200, "POST");
      assert.ok(matching.handoff_id, "forms missing confirmed handoff");
      ctx.interact("click", "送出格式錯誤原契約 ID");
      await textEq(ctx, "forms_format_error_preserved", form.locator("#preceding-contract-error[role='alert']"), "原契約 ID 請填寫有效的 UUID（8-4-4-4-12 碼），非升級申辦請留空。");
      same(ctx, "forms_format_input_kept", await preceding.inputValue(), "bad-contract", "dom");

      // 3) Cross-field contradiction (跨欄矛盾) on F15 refund preview -> 422 + preserved input
      await ctx.visit("finance-operator", "/finance/refunds");
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("原付款 ID").fill(standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => ctx.page.getByLabel("原付款 ID").locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("fill", "F15 原付款 ID", standard.payment_id);
      await waitNotLoading(ctx.page);
      const preview = await refundPreview(ctx, trace, true);
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        preview_sha256: preview.preview_sha256,
        invoice_version: trace?.invoice?.version ?? null,
        matching_version: matched.etagVersion,
        resumed_version: resumedVersion,
        handoff_id: matching.handoff_id,
        invoice_line_id: standard.invoice_line_id,
        recognition_id: finance.recognition,
      };
      break;
    }
    case "handoff": {
      // 1) Self-approval denial vs independent checker control
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      same(ctx, "maker_cannot_self_approve_refund", await ctx.page.getByRole("button", { name: "送出覆核決定" }).count(), 0, "dom");
      await ctx.visit("finance-checker", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      const approveBtn = ctx.page.getByRole("button", { name: "送出覆核決定" });
      same(ctx, "checker_sees_approval_control", await approveBtn.count(), 1, "dom");
      await ctx.page.getByRole("button", { name: "重查進度" }).click();
      ctx.interact("click", "重查待核退款權限");
      await waitNotLoading(ctx.page);

      // 2) Unauthorized role denial (越權拒絕)
      ctx.expectHttpStatus("GET", `/api/v1/finance/refunds/${finance.pending}`, 403);
      await ctx.visit("sales", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "handoff_unauthorized_denied", ctx.page.locator("#main [role='alert']").first(), "forbidden");

      // 3) Invalidated / stale handoff version (失效, 412) on dedicated recovery row unknown[4]
      const staleId = ctx.records.recovery.unknown[4];
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.page.locator(".recovery-filters").getByLabel("原物件／Correlation ID／Provider").fill(staleId);
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      const staleRow = ctx.page.locator(`#recovery-delivery-${staleId}`);
      const initialRec = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${staleId}`,
        () => staleRow.click(),
      );
      const staleDetail = ctx.page.locator(".recovery-detail");
      await staleDetail.locator(".recovery-facts").waitFor({ state: "visible" });
      const staleBeforeVer = initialRec.etagVersion ?? initialRec.body?.version ?? null;

      const { context: ctx2, page: page2 } = await ctx.openIsolatedPage();
      try {
        if (!ctx.item.roles_used.includes("delivery-operator")) ctx.item.roles_used.push("delivery-operator");
        await ctx.visitOn(page2, "delivery-operator", "/operations/jobs");
        await waitNotLoading(page2);
        await page2.locator(".recovery-filters").getByLabel("原物件／Correlation ID／Provider").fill(staleId);
        await Promise.all([
          page2.waitForResponse(matchAuthPath("/api/v1/operations/recovery")),
          page2.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click(),
        ]);
        await page2.locator(`#recovery-delivery-${staleId}`).click();
        await page2.locator(".recovery-detail .recovery-facts").waitFor({ state: "visible" });
        const [advRes] = await Promise.all([
          page2.waitForResponse(r =>
            r.request().method() === "POST"
            && new URL(r.url()).pathname === `/api/v1/operations/recovery/${staleId}/actions`,
          ),
          page2.locator(".recovery-detail").getByRole("button", { name: "查詢原始結果" }).click(),
        ]);
        same(ctx, "POST stale handoff advance", advRes.status(), 200, "http");
      } finally {
        await ctx2.close().catch(() => {});
      }

      ctx.expectHttpStatus("POST", `/api/v1/operations/recovery/${staleId}/actions`, 412);
      await waitApiPostWithEtag(
        ctx,
        `/api/v1/operations/recovery/${staleId}/actions`,
        () => staleDetail.getByRole("button", { name: "查詢原始結果" }).click(),
        412,
      );
      ctx.interact("click", "過期版本操作觸發 412");
      const staleAlert = staleDetail
        .locator("[role='status'], [role='alert']")
        .filter({ hasText: "更新" })
        .first();
      await staleAlert.waitFor({ state: "visible" });
      await textEq(ctx, "handoff_stale_version_412_visible", staleAlert, "案件已有更新，請核對新版本後再操作。");

      // 4) Complaint handoff before/after roles & version
      const complaintData = await observeJson(
        ctx,
        `/api/v1/service-cases/${support.complaint}`,
        () => ctx.visit("service-supervisor", `/support/${support.complaint}`),
      );
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "handoff_complaint_section", "原案件交接");
      await waitTextInMain(ctx, "handoff_complaint_queue", "獨立法遵／申訴");
      await ctx.after();
      ctx.item.original_ids = {
        pending_refund_id: finance.pending,
        refund_version: impact?.refund?.version ?? null,
        stale_recovery_id: staleId,
        stale_before_version: staleBeforeVer,
        complaint_id: support.complaint,
        complaint_version: complaintData?.version ?? null,
      };
      break;
    }
    case "receipts": {
      const planId = resolveAuditPlanId(audit);
      const verData = await observeJson(
        ctx,
        `/api/v1/report-versions/${model.version}`,
        () => ctx.visit("analyst", `/report-versions/${model.version}/sign`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      await textIncludes(ctx, "receipts_model_version", ctx.page.locator("#main"), model.version);
      await textIncludes(ctx, "receipts_bundle_sha", ctx.page.locator("#main"), model.bundle);

      const pubData = await observeJson(
        ctx,
        `/api/v1/publications/${model.publication}`,
        () => ctx.visit("service-agent", `/publications/${model.publication}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "receipts_publication_visible", ctx.page.locator("#main"), model.publication);
      await textIncludes(ctx, "receipts_pub_version_visible", ctx.page.locator("#main"), model.version);
      same(ctx, "receipts_pub_signature", pubData?.signature_id, model.signature, "data");
      same(ctx, "receipts_pub_audience", pubData?.audience_snapshot_id, model.audience, "data");
      same(ctx, "receipts_snapshot_sha", pubData?.audience?.snapshot_sha256, model.snapshot_sha256, "data");

      const delivData = await observeJson(
        ctx,
        "/api/v1/deliveries",
        () => ctx.visit("delivery-operator", `/deliveries?delivery=${model.delivery}`),
      );
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "receipts_model_delivery", ctx.page.locator("#main"), model.delivery);
      const delivRow = (delivData?.items || []).find(r => r.id === model.delivery);
      same(ctx, "receipts_content_sha_matches", delivRow?.content_sha256, model.content, "data");

      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "選取已封存稽核計畫");
      await waitNotLoading(ctx.page);
      const auditPackSha = planData?.evidence_pack?.sha256 ?? null;
      if (!planData?.evidence_pack) {
        await ctx.after();
        ctx.setNotRun("稽核計畫尚未封存 evidence_pack，無法核對證據包 SHA-256", ["已封存之稽核 evidence_pack"]);
        break;
      }
      same(ctx, "receipts_audit_pack_sha_valid", HEX64.test(String(auditPackSha || "")), true, "data");
      await textIncludes(ctx, "receipts_audit_pack_sha", ctx.page.locator("#main"), auditPackSha);

      // Recompute evidence pack SHA-256 matching apps/api/src/modules/audit/service.py:digest
      const { sha256: _dropSha, ...packWithoutSha } = planData.evidence_pack;
      void _dropSha;
      const sampleShas = (planData.samples || []).map(s => s.source_sha256);
      const recomputedPackSha = canonicalJsonSha256({ pack: packWithoutSha, sources: sampleShas });
      same(ctx, "receipts_recomputed_pack_sha_match", recomputedPackSha, auditPackSha, "data");

      // Check raw audit events tab
      await observeJson(
        ctx,
        "/api/v1/audit/events",
        () => ctx.page.getByRole("button", { name: "原始稽核證據", exact: true }).click(),
      );
      ctx.interact("click", "切換原始稽核證據核對 audit events");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "receipts_audit_events_visible", ctx.page.locator("#main"), "稽核事件");
      await ctx.after();
      ctx.item.original_ids = {
        signature_id: model.signature,
        report_version_id: model.version,
        report_version_number: verData.version_number,
        bundle_manifest_sha256: model.bundle,
        policy_sha256: model.policy_sha256,
        snapshot_sha256: model.snapshot_sha256,
        publication_id: model.publication,
        delivery_id: model.delivery,
        content_sha256: model.content,
        private_delivery_id: priv.delivery,
        audit_plan_id: planId,
        audit_pack_sha256: auditPackSha,
        recomputed_pack_sha256: recomputedPackSha,
        audit_plan_version: planData?.version ?? null,
        outbox_event_id: null,
      };
      // Admin UI at M=7253c900 has no outbox view (/internal/platform/outbox is not mounted in admin).
      ctx.setNotRun(
        "已完成研究、建議、通路文案、受眾摘要、發布與逐戶回執核對，並重算證據包 SHA-256 及核對原始稽核事件；惟管理端未掛載 outbox 檢視畫面，無法於瀏覽器完成 audit/outbox 對照（另驗 tests/e2e/ux4_uat/test_bound_receipts.py）",
        ["管理端 outbox 檢視畫面以完成瀏覽器端 audit/outbox 對照"],
      );
      break;
    }
    case "keyboard": {
      // F01 keyboard focus check as service-agent (matches coverage.json frames: ["F01", "F20"])
      await observeJson(ctx, "/api/v1/work-items", () => ctx.visit("service-agent", "/work"));
      await waitNotLoading(ctx.page);
      const workControl = ctx.page.locator("#main select, #main button, #main a").first();
      if ((await workControl.count()) > 0) {
        await workControl.focus();
        await ctx.page.keyboard.press("Tab");
        ctx.interact("keyboard", "F01 Tab 焦點檢查", "Tab");
      }

      const targetId = ctx.records.recovery.unknown[5];
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();

      // Record forward Tab & reverse Shift+Tab order with visible focus
      const filters = ctx.page.locator(".recovery-filters");
      const queryInput = filters.getByLabel("原物件／Correlation ID／Provider");
      await queryInput.focus();
      await queryInput.fill(targetId);
      const tabOrder = [];
      for (let i = 0; i < 4; i++) {
        await ctx.page.keyboard.press("Tab");
        const activeTag = await ctx.page.evaluate(() => ({
          tag: document.activeElement?.tagName,
          text: (document.activeElement?.textContent || "").trim().slice(0, 30),
          visible: document.activeElement?.matches(":focus-visible") ?? false,
        }));
        tabOrder.push(activeTag);
      }
      ctx.interact("keyboard", "Tab 順序記錄", tabOrder);
      await ctx.page.keyboard.press("Shift+Tab");
      ctx.interact("keyboard", "Shift+Tab 反向焦點", "Shift+Tab");
      same(ctx, "keyboard_tab_order_recorded", tabOrder.length === 4 && tabOrder.some(t => t.visible), true, "dom");

      // Pure keyboard search
      const searchBtn = filters.getByRole("button", { name: "搜尋" });
      await searchBtn.focus();
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.keyboard.press("Enter"));
      ctx.interact("keyboard", "Enter 搜尋目標異常", "Enter");

      const rowBtn = ctx.page.locator(`#recovery-delivery-${targetId}`);
      await rowBtn.waitFor({ state: "visible" });
      await rowBtn.scrollIntoViewIfNeeded();
      await rowBtn.focus();
      const savedScroll = await ctx.page.evaluate(() => ({
        y: Math.round(window.scrollY),
        top: Math.round(document.querySelector(".recovery-scroll")?.scrollTop ?? 0),
      }));

      // Cycle 1: Query original via keyboard and return
      const open1 = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${targetId}`, () => ctx.page.keyboard.press("Enter"));
      ctx.interact("keyboard", "Enter 展開原筆（查原）", "Enter");
      const beforeVer = open1.etagVersion ?? open1.body?.version ?? null;
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
      await queryBtn.focus();
      const queried = await waitApiPostWithEtag(ctx, `/api/v1/operations/recovery/${targetId}/actions`, () => ctx.page.keyboard.press("Enter"), 200);
      ctx.interact("keyboard", "Enter 查詢原始結果", "Enter");
      const afterQueryVer = queried.etagVersion ?? queried.body?.version ?? null;
      await waitTextInMain(ctx, "keyboard_query_receipt", "已查詢原筆");
      const backBtn1 = detail.getByRole("button", { name: "返回佇列" });
      await backBtn1.focus();
      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "Enter 返回佇列（查原後）", "Enter");
      await detail.waitFor({ state: "detached" });
      const ret1 = await rowBtn.evaluate((el, saved) => ({
        sameRow: document.activeElement === el,
        focusVisible: el.matches(":focus-visible"),
        dy: Math.abs(window.scrollY - saved.y),
        dtop: Math.abs((document.querySelector(".recovery-scroll")?.scrollTop ?? 0) - saved.top),
      }), savedScroll);
      same(ctx, "keyboard_after_query_return_ok", ret1.sameRow && ret1.focusVisible && ret1.dy <= 2 && ret1.dtop <= 2, true, "dom");

      // Cycle 2: Handoff via keyboard and return
      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "Enter 展開原筆（交接）", "Enter");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const handoffSelect = detail.locator("select").first();
      await handoffSelect.focus();
      await ctx.page.keyboard.press("ArrowDown");
      ctx.interact("keyboard", "ArrowDown 選擇交接原因", "ArrowDown");
      const handoffBtn = detail.getByRole("button", { name: "開啟人工核對" });
      await handoffBtn.focus();
      const handed = await waitApiPostWithEtag(ctx, `/api/v1/operations/recovery/${targetId}/actions`, () => ctx.page.keyboard.press("Enter"), 200);
      ctx.interact("keyboard", "Enter 開啟人工核對", "Enter");
      const afterHandoffVer = handed.etagVersion ?? handed.body?.version ?? null;
      await waitTextInMain(ctx, "keyboard_handoff_receipt", "已記錄交接");
      const backBtn2 = detail.getByRole("button", { name: "返回佇列" });
      await backBtn2.focus();
      await ctx.page.keyboard.press("Enter");
      ctx.interact("keyboard", "Enter 返回佇列（交接後）", "Enter");
      await detail.waitFor({ state: "detached" });
      const ret2 = await rowBtn.evaluate((el, saved) => ({
        sameRow: document.activeElement === el,
        focusVisible: el.matches(":focus-visible"),
        dy: Math.abs(window.scrollY - saved.y),
        dtop: Math.abs((document.querySelector(".recovery-scroll")?.scrollTop ?? 0) - saved.top),
      }), savedScroll);
      same(ctx, "keyboard_return_focus_visible", ret2.sameRow && ret2.focusVisible && ret2.dy <= 2 && ret2.dtop <= 2, true, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        case_id: targetId,
        before_version: beforeVer,
        after_query_version: afterQueryVer,
        recovery_version: afterHandoffVer,
      };
      break;
    }
    default:
      throw new Error(`Unhandled interaction ID: ${ctx.item.id}`);
  }
}

// ---------------------------------------------------------------------------
// 7. UC-15..UC-21 (35 items)
// ---------------------------------------------------------------------------
export const MATCHING_STATE_LABELS = Object.freeze({
  eligible: "符合資格",
  needs_review: "需釐清",
  no_match: "無匹配",
  excluded: "已排除",
});

export const MATCHING_REASON_LABELS = Object.freeze({
  evaluation_pending: "尚未評估",
  evaluation_stale: "來源已更新，請重新評估",
  profile_incomplete: "適合度尚未確認或缺少授權的屬性",
  profile_expired_or_incomplete: "投資屬性已到期或資料不足",
  suitability_denied: "適合度未通過，停止推薦",
  source_unavailable: "型錄或固定方案來源暫不可用",
  ambiguous_listing: "型錄存在衝突版本",
  listing_unavailable: "型錄未開放新訂閱",
  risk_snapshot_unavailable: "風險資料不足或已到期",
  market_restricted: "市場受限制",
  risk_outside_profile: "超出有效風險範圍",
  fixed_offer_unavailable: "固定方案或上架版本待確認",
  qualification_required: "尚未具備方案資格",
  service_not_assessed: "適合度尚未涵蓋該服務",
  meets_versioned_rules: "符合目前規則",
  eligible_listings: "已有符合資格的既有模型組合",
  clarification_required: "請釐清缺件，補齊後重新評估",
  no_eligible_listing: "目前沒有可推薦的組合",
});

export function selectRecognitionRunFromTrace(trace, expectedRecognitionId = null) {
  const rows = Array.isArray(trace?.recognitions) ? trace.recognitions : [];
  const valid = rows.filter(
    r => r && typeof r.recognition_id === "string" && typeof r.run_id === "string",
  );
  const matched = expectedRecognitionId
    ? valid.filter(r => r.recognition_id === expectedRecognitionId)
    : valid;
  assert.equal(
    matched.length,
    1,
    `expected exactly 1 recognition in payment trace${expectedRecognitionId ? ` for ${expectedRecognitionId}` : ""}, got ${matched.length}`,
  );
  const rec = matched[0];
  assert.ok(UUID_RE.test(rec.recognition_id), `invalid recognition_id in payment trace: ${rec.recognition_id}`);
  assert.ok(UUID_RE.test(rec.run_id), `invalid run_id in payment trace: ${rec.run_id}`);
  return rec;
}

export function selectTargetRevenueRun(runs, period) {
  const list = Array.isArray(runs) ? runs : [];
  const posted = list.filter(r => r && r.state === "posted" && typeof r.id === "string" && r.id.trim() !== "");
  if (Array.isArray(period) && period.length === 2) {
    const matched = posted.filter(r => r.period_start === period[0] && r.period_end === period[1]);
    assert.equal(
      matched.length,
      1,
      `UC-15.recovered expected exactly 1 posted revenue run for period ${period[0]}..${period[1]}, got ${matched.length}`,
    );
    return matched[0];
  }
  assert.ok(posted.length >= 1, "UC-15.recovered missing posted revenue run");
  return posted[0];
}

export function selectPeriodCloseForRun(closes, run, exportsList) {
  assert.ok(run && typeof run.id === "string" && run.id, "UC-15.recovered missing target revenue run");
  const closeRows = Array.isArray(closes) ? closes : [];
  const matchedCloses = closeRows.filter(
    c => c
      && c.period_start === run.period_start
      && c.period_end === run.period_end
      && Array.isArray(c.revenue_run_ids)
      && c.revenue_run_ids.includes(run.id),
  );
  assert.equal(
    matchedCloses.length,
    1,
    `UC-15.recovered expected exactly 1 period close containing revenue run ${run.id} (${run.period_start}..${run.period_end}), got ${matchedCloses.length}`,
  );
  const periodClose = matchedCloses[0];
  const exportIds = Array.isArray(periodClose.accounting_export_ids)
    ? periodClose.accounting_export_ids.filter(id => typeof id === "string" && id.trim() !== "")
    : [];
  assert.ok(exportIds.length >= 1, `UC-15.recovered period close ${periodClose.close_key ?? periodClose.period_start} missing accounting_export_ids`);
  const exportRows = Array.isArray(exportsList) ? exportsList : [];
  const exportSummary = exportRows.find(e => e && exportIds.includes(e.id));
  assert.ok(
    exportSummary && typeof exportSummary.id === "string",
    `UC-15.recovered accounting export ${exportIds[0]} not found in exports list`,
  );
  return { periodClose, exportSummary };
}

export function formatBalancedTotals(exportDetail) {
  const debit = exportDetail?.debit_total;
  const credit = exportDetail?.credit_total;
  assert.ok(
    debit && typeof debit.amount === "string" && debit.amount.trim() !== "" && typeof debit.currency === "string" && debit.currency.trim() !== "",
    "UC-15.recovered export missing debit_total",
  );
  assert.ok(
    credit && typeof credit.amount === "string" && credit.amount.trim() !== "" && typeof credit.currency === "string" && credit.currency.trim() !== "",
    "UC-15.recovered export missing credit_total",
  );
  assert.equal(debit.currency, credit.currency, `UC-15.recovered currency mismatch: ${debit.currency} vs ${credit.currency}`);
  const debitNum = Number(debit.amount);
  const creditNum = Number(credit.amount);
  assert.ok(Number.isFinite(debitNum) && Number.isFinite(creditNum) && debitNum > 0, `UC-15.recovered invalid debit/credit amounts: ${debit.amount} / ${credit.amount}`);
  assert.equal(debit.amount, credit.amount, `UC-15.recovered unbalanced accounting export: ${debit.amount} vs ${credit.amount}`);
  return `${debit.amount} ${debit.currency} ／ ${credit.amount} ${credit.currency}`;
}

async function runUc15(ctx) {
  const { standard, finance } = ctx.records;
  switch (ctx.item.id) {
    case "UC-15.entry": {
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      await observeJson(ctx, `/api/v1/finance/payments/${standard.payment_id}/trace`, () =>
        lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢");
      await textIncludes(ctx, "uc15_contract_link_visible", ctx.page.locator("#main"), standard.contract_id);
      ctx.expectHttpStatus("GET", `/api/v1/contracts/${standard.contract_id}`, 403);
      await ctx.page.locator(`a[href="#/contracts/${standard.contract_id}"]`).first().click();
      ctx.interact("click", "點選原契約連結（驗證財務拒讀）");
      await waitNotLoading(ctx.page);
      await ctx.extra("finance-denied");
      const contractData = await observeJsonWithEtag(
        ctx,
        `/api/v1/contracts/${standard.contract_id}`,
        () => ctx.visit("contract-operator", `/contracts/${standard.contract_id}`),
      );
      await waitNotLoading(ctx.page);
      await textEq(ctx, "uc15_contract_operator_reads_effective", ctx.page.locator("#main dt").filter({ hasText: /^狀態$/ }).locator("xpath=following-sibling::dd[1]"), "effective");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        contract_id: standard.contract_id,
        contract_version: contractData.etagVersion ?? contractData.body?.version ?? null,
      };
      break;
    }
    case "UC-15.normal": {
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      const trace = await observeJson(ctx, `/api/v1/finance/payments/${standard.payment_id}/trace`, () =>
        lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款清算");
      const settlement = ctx.page.locator("section[aria-label='原付款及履約'] details").filter({ hasText: "清算" }).first();
      if (await settlement.count() > 0) {
        await settlement.locator("summary").click();
        ctx.interact("click", "展開清算明細");
      }
      const amounts = settlement.locator("dt").filter({ hasText: /^清算總額／費用／淨額$/ })
        .locator("xpath=following-sibling::dd[1]");
      await ctx.ensureVisibleInViewport(amounts, "清算總額／費用／淨額");
      const fields = normalizeText(await amounts.innerText()).split(" ／ ");
      same(ctx, "uc15_gross_36000", fields.length === 3 ? fields[0] : fields.join(" ／ "), "36000 TWD");
      same(ctx, "uc15_fee_720", fields[1], "720 TWD");
      same(ctx, "uc15_net_35280", fields[2], "35280 TWD");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        invoice_version: trace?.invoice?.version ?? null,
      };
      break;
    }
    case "UC-15.exception": {
      const reconList = await observeJson(ctx, "/api/v1/finance/reconciliation-items", () => ctx.visit("finance-operator", "/finance/reconciliation"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const matchedApi = (Array.isArray(reconList?.items) ? reconList.items : []).filter(
        r => r
          && r.difference_type === "unmatched_settlement"
          && r.expected_amount?.amount === "0"
          && r.expected_amount?.currency === "TWD"
          && r.actual_amount?.amount === "1200"
          && r.actual_amount?.currency === "TWD"
          && r.state === "open",
      );
      assert.equal(
        matchedApi.length,
        1,
        `UC-15.exception expected exactly 1 open unmatched_settlement 0/1200 TWD item, got ${matchedApi.length}`,
      );
      const tableRows = ctx.page.locator("table.m14-table-scroll tbody tr");
      await tableRows.first().waitFor({ state: "visible" });
      const rowCount = await tableRows.count();
      let matchedRow = null;
      let matchedText = null;
      for (let i = 0; i < rowCount; i++) {
        const candidate = tableRows.nth(i);
        const c0 = normalizeText(await candidate.locator("td").nth(0).innerText());
        const c1 = normalizeText(await candidate.locator("td").nth(1).innerText());
        const c2 = normalizeText(await candidate.locator("td").nth(2).innerText());
        const c3 = normalizeText(await candidate.locator("td").nth(3).innerText());
        if (c0 === "unmatched_settlement" && c1 === "0 TWD" && c2 === "1200 TWD" && c3 === "open") {
          assert.equal(matchedRow, null, "UC-15.exception found multiple matching unmatched_settlement 1200 TWD rows");
          matchedRow = candidate;
          matchedText = [c0, c1, c2, c3].join(" · ");
        }
      }
      assert.ok(matchedRow !== null, "UC-15.exception missing visible row unmatched_settlement 0 TWD / 1200 TWD / open (no fallback allowed)");
      same(ctx, "uc15_unmatched_discrepancy", matchedText, "unmatched_settlement · 0 TWD · 1200 TWD · open", "dom");
      const src = await observeJsonWithEtag(
        ctx,
        /\/api\/v1\/finance\/reconciliation-items\/[^/]+\/source$/,
        () => matchedRow.getByRole("button", { name: "查看來源" }).click(),
      );
      ctx.interact("click", "查看來源", matchedApi[0].id);
      await waitNotLoading(ctx.page);
      const reconItem = src.body?.item;
      assert.equal(reconItem?.id, matchedApi[0].id, "UC-15.exception source item ID mismatch");
      assert.equal(reconItem?.difference_type, "unmatched_settlement", "UC-15.exception source difference_type mismatch");
      assert.equal(reconItem?.expected_amount?.amount, "0", "UC-15.exception source expected_amount mismatch");
      assert.equal(reconItem?.actual_amount?.amount, "1200", "UC-15.exception source actual_amount mismatch");
      assert.equal(reconItem?.state, "open", "UC-15.exception source state mismatch");
      const reconId = reconItem.id;
      const reconVer = src.etagVersion ?? reconItem.version ?? null;
      const sourceSection = ctx.page.locator("section[aria-label='差異原始證據']");
      await textEq(ctx, "uc15_unmatched_source_id", sourceSection.locator("h3"), `差異 ${reconId}`);
      await textEq(ctx, "uc15_unmatched_source_state", sourceSection.locator("p").first(), "狀態 open · 覆核人 尚未覆核");
      await ctx.ensureVisibleInViewport(sourceSection, "UC-15.exception source detail", "center");
      await ctx.after();
      ctx.item.original_ids = {
        reconciliation_id: reconId,
        reconciliation_version: reconVer,
      };
      break;
    }
    case "UC-15.return":
      await returnReconciliation(ctx);
      break;
    case "UC-15.recovered": {
      // 0) Observe exact recognition_id and run_id from payment trace
      await ctx.visit("finance-operator", "/finance/reconciliation");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const traceLookup = ctx.page.getByLabel("原付款 ID");
      await traceLookup.fill(standard.payment_id);
      ctx.interact("fill", "原付款 ID", standard.payment_id);
      const trace = await observeJson(
        ctx,
        `/api/v1/finance/payments/${standard.payment_id}/trace`,
        () => traceLookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款追溯認列");
      const rec = selectRecognitionRunFromTrace(trace, finance.recognition);
      const recTable = ctx.page.locator("section[aria-label='原付款及履約'] table").filter({ hasText: "原收入認列" });
      const recRunCell = recTable.locator("tbody tr").filter({ hasText: `${rec.period_start} 至 ${rec.period_end}` }).locator("td").nth(1);
      await textEq(ctx, "uc15_trace_recognition_run", recRunCell, rec.run_id);
      await ctx.ensureVisibleInViewport(recRunCell, "UC-15.recovered trace recognition", "center");
      await ctx.extra("trace-recognition");

      // 1) Check exact seeded posted revenue run (認列) via the ID lookup form
      const runsList = await observeJson(ctx, "/api/v1/finance/revenue-runs", () => ctx.visit("finance-operator", "/finance/revenue"));
      await waitNotLoading(ctx.page);
      const postedRun = selectTargetRevenueRun(runsList?.items || [], finance.period);
      assert.equal(postedRun.id, rec.run_id, `UC-15.recovered revenue run ${postedRun.id} disagrees with payment trace run ${rec.run_id}`);
      const revSection = ctx.page.locator("section.panel").filter({ has: ctx.page.getByRole("heading", { name: "期間收入認列", exact: true }) });
      const runLookup = revSection.getByLabel("認列批次 ID");
      await runLookup.waitFor({ state: "visible" });
      await runLookup.fill(postedRun.id);
      ctx.interact("fill", "認列批次 ID", postedRun.id);
      const runDetail = await observeJson(
        ctx,
        `/api/v1/finance/revenue-runs/${postedRun.id}`,
        () => revSection.getByRole("button", { name: "查詢", exact: true }).click(),
      );
      ctx.interact("click", "查詢已過帳認列批次", postedRun.id);
      assert.equal(runDetail?.id, postedRun.id, "UC-15.recovered revenue run detail ID mismatch");
      assert.equal(runDetail?.state, "posted", `UC-15.recovered expected posted revenue run, got ${runDetail?.state}`);
      assert.ok(Number.isSafeInteger(runDetail?.version) && runDetail.version > 0, `UC-15.recovered invalid revenue run version: ${runDetail?.version}`);
      assert.ok(/^[0-9a-f]{64}$/.test(String(runDetail?.calculation_manifest_sha256 ?? "")), "UC-15.recovered missing/invalid calculation_manifest_sha256");
      const revHeading = revSection.getByRole("heading", { name: `批次 ${postedRun.id}`, exact: true });
      await textEq(
        ctx,
        "uc15_revenue_run_posted",
        revHeading,
        `批次 ${postedRun.id}`,
      );
      await textEq(
        ctx,
        "uc15_revenue_run_manifest_sha",
        revSection.locator("code").first(),
        runDetail.calculation_manifest_sha256,
      );
      await ctx.ensureVisibleInViewport(revHeading, "UC-15.recovered revenue run", "center");
      await ctx.extra("revenue-run");

      // 2) Check exact linked period close & balanced accounting export (結帳)
      const [closes, exportsList] = await Promise.all([
        ctx.page.waitForResponse(matchAuth("/api/v1/finance/period-closes")).then(r => r.json()),
        ctx.page.waitForResponse(matchAuth("/api/v1/finance/accounting-exports")).then(r => r.json()),
        ctx.visit("finance-operator", "/finance/close"),
      ]);
      await waitNotLoading(ctx.page);
      const { periodClose, exportSummary } = selectPeriodCloseForRun(closes?.items || [], postedRun, exportsList?.items || []);
      const closePanel = ctx.page.locator("section.panel").filter({ has: ctx.page.getByRole("heading", { name: "月結就緒", exact: true }) });
      const closeRow = closePanel.locator("tbody tr").filter({ hasText: `${periodClose.period_start} 至 ${periodClose.period_end}` }).first();
      await closeRow.waitFor({ state: "visible" });
      const closeRowText = normalizeText(await closeRow.innerText());
      ctx.check(
        "uc15_period_close_visible",
        containsField(closeRowText, `${periodClose.period_start} 至 ${periodClose.period_end}`)
          && containsField(closeRowText, postedRun.id)
          && containsField(closeRowText, exportSummary.id),
        `includes ${periodClose.period_start} 至 ${periodClose.period_end}`,
        closeRowText,
        "dom",
      );
      await ctx.ensureVisibleInViewport(closeRow, "UC-15.recovered period close", "center");
      await ctx.extra("period-close");
      const expPanel = ctx.page.locator("section.panel").filter({ has: ctx.page.getByRole("heading", { name: "會計匯出與外部回執", exact: true }) });
      const expLookup = expPanel.getByLabel("會計匯出 ID");
      await expLookup.waitFor({ state: "visible" });
      await expLookup.fill(exportSummary.id);
      ctx.interact("fill", "會計匯出 ID", exportSummary.id);
      const exportDetail = await observeJson(
        ctx,
        `/api/v1/finance/accounting-exports/${exportSummary.id}`,
        () => expPanel.getByRole("button", { name: "查詢", exact: true }).click(),
      );
      ctx.interact("click", "查詢會計匯出回執", exportSummary.id);
      assert.equal(exportDetail?.id, exportSummary.id, "UC-15.recovered accounting export detail ID mismatch");
      assert.ok(/^[0-9a-f]{64}$/.test(String(exportDetail?.export_sha256 ?? "")), "UC-15.recovered missing/invalid export_sha256");
      const balancedTotals = formatBalancedTotals(exportDetail);
      same(
        ctx,
        "uc15_accounting_export_id",
        await readDlValue(expPanel, "匯出"),
        `${exportDetail.id} · ${exportDetail.state} · ${exportDetail.entry_count} 筆`,
        "dom",
      );
      same(
        ctx,
        "uc15_accounting_export_balanced",
        await readDlValue(expPanel, "借貸合計"),
        balancedTotals,
        "dom",
      );
      await textEq(
        ctx,
        "uc15_accounting_export_sha",
        expPanel.locator("dl code").first(),
        exportDetail.export_sha256,
      );
      await ctx.ensureVisibleInViewport(expPanel.locator("dl").first(), "UC-15.recovered accounting export", "center");
      await ctx.extra("accounting-export");

      // 3) Check F21 metric detail (明細) and bind exact settlement_import_id
      const initial = await visitF21(ctx, "finance-operator", "/crm/funnel");
      await waitNotLoading(ctx.page);
      const { data: metricsData } = await applyKpiPeriod(ctx, initial, { captureBefore: false });
      const recRow = ctx.page.locator(".analytics > .analytics-table tbody tr").filter({ has: ctx.page.getByText("對帳自動匹配率", { exact: true }) }).first();
      await recRow.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `${metricsPath}/automatic_reconciliation_rate/records`,
        () => recRow.getByRole("button", { name: /查看.*來源/ }).click(),
      );
      ctx.interact("click", "下鑽對帳自動匹配率明細");
      const drillPanel = ctx.page.locator(".analytics-drill");
      await textIncludes(ctx, "uc15_f21_reconciliation_detail_visible", drillPanel, "對帳自動匹配率來源紀錄");
      await textIncludes(ctx, "uc15_f21_settlement_source_visible", drillPanel, finance.settlement_import_id);
      await ctx.ensureVisibleInViewport(drillPanel, "UC-15.recovered F21 drill", "center");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        recognition_id: rec.recognition_id,
        settlement_import_id: finance.settlement_import_id,
        revenue_run_id: postedRun.id,
        revenue_run_version: runDetail.version,
        revenue_manifest_sha256: runDetail.calculation_manifest_sha256,
        close_key: periodClose.close_key,
        export_id: exportDetail.id,
        export_sha256: exportDetail.export_sha256,
        export_balanced_totals: balancedTotals,
        period_close_count: Array.isArray(closes?.items) ? closes.items.length : 0,
        period: finance.period,
        metric_version: metricsData?.metric_version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-15 ID: ${ctx.item.id}`);
  }
}

export function unknownRefundEvidence(id, before, execution, impact) {
  const after = execution?.body;
  const checked = impact?.refund;
  assert.ok(id && [before, after, checked].every(row => row?.id === id), "UC-16.exception refund ID");
  assert.ok(before.state === "approved" && after.state === "reconciliation_required"
    && checked.state === after.state, "UC-16.exception refund states");
  assert.ok(Number.isSafeInteger(before.version) && before.version > 0
    && Number.isSafeInteger(after.version) && after.version === before.version + 2
    && execution.etagVersion === after.version && checked.version === after.version,
  "UC-16.exception refund versions");
  return { refund_id: id, before_version: before.version, refund_version: after.version };
}

async function runUc16(ctx) {
  const { standard, finance } = ctx.records;
  switch (ctx.item.id) {
    case "UC-16.entry": {
      await ctx.visit("finance-operator", "/finance/refunds");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const lookup = ctx.page.getByLabel("原付款 ID");
      await lookup.fill(standard.payment_id);
      const trace = await observeJson(ctx, `/api/v1/finance/payments/${standard.payment_id}/trace`, () =>
        lookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
      );
      ctx.interact("click", "查詢原付款");
      assert.equal(trace?.invoice?.contract_id, standard.contract_id, "UC-16.entry trace contract_id mismatch");
      assert.ok(
        Array.isArray(trace?.invoice?.lines)
          && trace.invoice.lines.some(l => l.invoice_line_id === standard.invoice_line_id && l.contract_service_id === standard.contract_service_id),
        "UC-16.entry trace invoice line/service mismatch",
      );
      const traceSection = ctx.page.locator("section[aria-label='原付款及履約']");
      same(ctx, "uc16_payment_visible", await readDlValue(traceSection, "原付款／狀態"), `${standard.payment_id} · paid · 36000 TWD`, "dom");
      same(ctx, "uc16_contract_visible", await readDlValue(traceSection, "原契約"), standard.contract_id, "dom");
      const invDetails = traceSection.locator("details").filter({ hasText: "原發票明細" }).first();
      await invDetails.locator("summary").click();
      ctx.interact("click", "展開原發票明細");
      const invRow = invDetails.locator("tbody tr").filter({ hasText: standard.invoice_line_id }).first();
      await invRow.waitFor({ state: "visible" });
      const invRowText = normalizeText(await invRow.innerText());
      ctx.check(
        "uc16_service_line_visible",
        containsField(invRowText, standard.invoice_line_id) && containsField(invRowText, "34285.71 TWD"),
        `includes ${standard.invoice_line_id}`,
        invRowText,
        "dom",
      );
      await ctx.ensureVisibleInViewport(traceSection, "UC-16.entry trace detail", "center");
      await ctx.after();
      ctx.item.original_ids = {
        payment_id: standard.payment_id,
        contract_id: standard.contract_id,
        invoice_line_id: standard.invoice_line_id,
        invoice_version: trace?.invoice?.version ?? null,
      };
      break;
    }
    case "UC-16.normal": {
      const beforeImpact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const pendingRefund = beforeImpact?.refund;
      assert.ok(pendingRefund?.id === finance.pending, "UC-16.normal missing pending refund");
      const preparedBy = pendingRefund.prepared_by;
      assert.ok(UUID_RE.test(String(preparedBy || "")), `UC-16.normal invalid prepared_by: ${preparedBy}`);
      assert.equal(pendingRefund.original_payment_id, standard.payment_id, "UC-16.normal original_payment_id mismatch");
      assert.ok(
        pendingRefund.requested_amount?.currency === "TWD" && /^500(?:\.00)?$/.test(String(pendingRefund.requested_amount?.amount || "")),
        `UC-16.normal expected 500 TWD requested_amount, got ${JSON.stringify(pendingRefund.requested_amount)}`,
      );
      const alloc = pendingRefund.allocations?.[0];
      assert.ok(alloc?.invoice_line_ref && alloc?.recognition_id, "UC-16.normal missing allocation invoice_line_ref/recognition_id");
      const mainDl = ctx.page.locator("#main dl").first();
      same(ctx, "uc16_pending_amount", await readDlValue(mainDl, "申請／核准金額"), `${pendingRefund.requested_amount.amount} TWD ／ —`, "dom");
      same(ctx, "uc16_pending_maker", await readDlValue(mainDl, "製作／核准人"), `${preparedBy} ／ 待核准`, "dom");
      same(ctx, "uc16_pending_payment", await readDlValue(mainDl, "原付款"), standard.payment_id, "dom");
      const allocRow = ctx.page.locator("table.m14-table-scroll")
        .filter({ has: ctx.page.locator("caption", { hasText: "原發票與認列分配" }) })
        .locator("tbody tr").first();
      await allocRow.waitFor({ state: "visible" });
      const allocTxt = normalizeText(await allocRow.innerText());
      ctx.check(
        "uc16_pending_allocation_row",
        containsField(allocTxt, alloc.invoice_line_ref) && containsField(allocTxt, alloc.recognition_id) && /500(?:\.00)? TWD/.test(allocTxt),
        allocTxt,
        allocTxt,
        "dom",
      );
      same(ctx, "uc16_maker_cannot_self_approve", await ctx.page.getByRole("button", { name: "送出覆核決定" }).count(), 0);
      await ctx.visit("finance-checker", `/finance/refunds/${finance.pending}`);
      await waitNotLoading(ctx.page);
      await ctx.page.locator("select[name='decision']").selectOption("approve");
      await ctx.page.locator("input[name='reason']").fill("uc16_independent_approve");
      await ctx.page.locator("input[name='evidence']").fill(finance.review_evidence);
      const [reloadRes, approved] = await Promise.all([
        ctx.page.waitForResponse(matchAuthPath(`/api/v1/finance/refunds/${finance.pending}/impact`, "GET", "finance-checker")),
        observeJsonWithEtag(
          ctx,
          `/api/v1/finance/refunds/${finance.pending}/approval`,
          () => ctx.page.getByRole("button", { name: "送出覆核決定" }).click(),
          null,
          200,
          "POST",
        ),
      ]);
      same(ctx, `GET /api/v1/finance/refunds/${finance.pending}/impact`, reloadRes.status(), 200, "http");
      const reloadedImpact = await reloadRes.json();
      ctx.interact("click", "送出覆核決定");
      await waitNotLoading(ctx.page);
      const approvedBy = reloadedImpact?.refund?.approved_by ?? approved.body?.approved_by;
      assert.ok(UUID_RE.test(String(approvedBy || "")) && approvedBy !== preparedBy, "UC-16.normal requires distinct approved_by UUID");
      await textEq(ctx, "uc16_approved_state", ctx.page.locator("#main dt").filter({ hasText: /^目前進度$/ }).locator("xpath=following-sibling::dd[1]"), "已核准，待送出");
      same(ctx, "uc16_approved_actors", await readDlValue(ctx.page.locator("#main dl").first(), "製作／核准人"), `${preparedBy} ／ ${approvedBy}`, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.pending,
        payment_id: standard.payment_id,
        invoice_line_id: alloc.invoice_line_ref,
        recognition_id: alloc.recognition_id,
        prepared_by: preparedBy,
        approved_by: approvedBy,
        before_version: pendingRefund.version ?? null,
        refund_version: approved.etagVersion ?? approved.body?.version ?? null,
      };
      break;
    }
    case "UC-16.exception": {
      const beforeRefund = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}`,
        () => ctx.visit("refund-service", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const execBtn = ctx.page.getByRole("button", { name: "向 PSP 送出已核准退款" });
      await execBtn.waitFor({ state: "visible" });
      const execRes = await observeJsonWithEtag(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/execution`,
        () => execBtn.click(),
        null,
        202,
        "POST",
      );
      ctx.interact("click", "向 PSP 送出已核准退款");
      await waitNotLoading(ctx.page);
      const afterImpact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.pending}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.pending}`),
      );
      await waitNotLoading(ctx.page);
      await textEq(ctx, "uc16_timeout_unknown", ctx.page.locator("#main dt").filter({ hasText: /^目前進度$/ }).locator("xpath=following-sibling::dd[1]"), "外部結果未知，待查原單");
      same(ctx, "uc16_no_resubmit_button", await ctx.page.getByRole("button", { name: "向 PSP 送出已核准退款" }).count(), 0);
      await ctx.after();
      ctx.item.original_ids = unknownRefundEvidence(finance.pending, beforeRefund, execRes, afterImpact);
      assert.equal(beforeRefund.original_payment_id, ctx.records.standard.payment_id);
      ctx.item.original_ids.payment_id = beforeRefund.original_payment_id;
      break;
    }
    case "UC-16.return": {
      await ctx.visit("finance-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const row = ctx.page.locator(`#recovery-refund-${finance.pending}`);
      if (await row.count() === 0) {
        await ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click();
        await waitNotLoading(ctx.page);
      }
      const initialRec = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}`,
        () => row.click(),
      );
      ctx.interact("click", "開啟退款異常列");
      const beforeVer = initialRec.etagVersion ?? initialRec.body?.version ?? null;
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const keyFingerprint = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" });
      const queried = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}/actions`,
        () => queryBtn.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "查詢原始結果");
      const afterQueryVer = queried.etagVersion ?? queried.body?.version ?? null;
      await waitNotLoading(ctx.page);
      const handoffSelect = detail.locator("select").first();
      const val = await handoffSelect.locator("option").nth(1).getAttribute("value");
      await handoffSelect.selectOption(val);
      ctx.interact("select", "交接原因", val);
      const handoffBtn = detail.getByRole("button", { name: "開啟人工核對" });
      await handoffBtn.waitFor({ state: "visible" });
      const handed = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}/actions`,
        () => handoffBtn.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "開啟人工核對");
      const afterHandoffVer = handed.etagVersion ?? handed.body?.version ?? null;
      await waitNotLoading(ctx.page);
      await ctx.visit("finance-checker", "/operations/jobs");
      await waitNotLoading(ctx.page);
      const checkerRec = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${finance.pending}`,
        () => row.click(),
      );
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const checkerKey = await readDlValue(detail.locator(".recovery-facts"), "原查詢鍵指紋");
      same(ctx, "uc16_same_lookup_key_after_handoff", checkerKey, keyFingerprint);
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.pending,
        lookup_key_sha256: keyFingerprint,
        before_version: beforeVer,
        after_query_version: afterQueryVer,
        recovery_version: checkerRec.etagVersion ?? checkerRec.body.version,
      };
      break;
    }
    case "UC-16.recovered": {
      const impact = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.visit("finance-operator", `/finance/refunds/${finance.refund_id}`),
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const rechecked = await observeJson(
        ctx,
        `/api/v1/finance/refunds/${finance.refund_id}/impact`,
        () => ctx.page.getByRole("button", { name: "重查進度" }).click(),
      );
      ctx.interact("click", "重查原退款調帳分錄");
      assert.equal(rechecked?.refund?.state, "accounting_adjusted", `UC-16.recovered expected accounting_adjusted, got ${rechecked?.refund?.state}`);
      same(ctx, "uc16_confirmed_state", await readDlValue(ctx.page.locator("#main dl").first(), "目前進度"), "外部成功，已調帳", "dom");
      await waitTextInMain(ctx, "uc16_journal_visible", finance.journal);
      await textIncludes(ctx, "uc16_receipt_visible", ctx.page.locator("#main"), finance.receipt);
      const journalHits = (await ctx.page.locator("#main").innerText()).split(finance.journal).length - 1;
      same(ctx, "uc16_single_journal_entry", journalHits, 1, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.refund_id,
        receipt_id: finance.receipt,
        journal_id: finance.journal,
        refund_version: rechecked.refund.version,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-16 ID: ${ctx.item.id}`);
  }
}

async function runUc17(ctx) {
  const paymentId = ctx.records.aml.refer_last;
  switch (ctx.item.id) {
    case "UC-17.entry": {
      await ctx.visit("finance-operator", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("第三人付款的原付款 ID").fill(paymentId);
      ctx.interact("fill", "第三人付款的原付款 ID", paymentId);
      await waitApiPost(ctx, "/api/v1/aml/payment-referrals", () =>
        ctx.page.getByRole("button", { name: "轉介原付款" }).click(),
      );
      ctx.interact("click", "轉介原付款");
      await waitTextInMain(ctx, "uc17_referral_received", "已收件。");
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      ctx.interact("click", "搜尋受限案件");
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const amlDetail = await observeJsonWithEtag(
        ctx,
        `/api/v1/aml/cases/${caseId}`,
        () => caseBtn.click(),
      );
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_case_links_payment", paymentId);
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        aml_version: amlDetail.etagVersion ?? amlDetail.body?.version ?? null,
      };
      break;
    }
    case "UC-17.normal": {
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      await waitNotLoading(ctx.page);
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/aml/cases/${caseId}`, () => caseBtn.click());
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("調查動作").selectOption("request_edd");
      await ctx.page.getByLabel("調查或處置理由").fill("uc17_edd_review");
      const [acted, refreshedRes] = await Promise.all([
        waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/actions`, () =>
          ctx.page.getByRole("button", { name: "送出調查作業" }).click(),
          200,
        ),
        ctx.page.waitForResponse(matchAuthPath(`/api/v1/aml/cases/${caseId}`, "GET", "aml-officer")),
      ]);
      ctx.interact("click", "送出調查作業");
      assert.equal(refreshedRes.status(), 200);
      const refreshedCase = await refreshedRes.json();
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_edd_recorded", "uc17_edd_review");
      const baseIds = {
        aml_case_id: caseId,
        payment_id: paymentId,
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        aml_version: acted.etagVersion ?? acted.body?.version ?? null,
      };
      const restrictedIds = Array.isArray(refreshedCase?.restricted_evidence_ids) ? refreshedCase.restricted_evidence_ids : [];
      const previews = Array.isArray(refreshedCase?.evidence_previews) ? refreshedCase.evidence_previews : [];
      const matchedPreview = previews.find(
        p => p && typeof p.asset_id === "string" && restrictedIds.includes(p.asset_id)
          && typeof p.text === "string" && normalizeText(p.text).length > 0,
      );
      if (!matchedPreview) {
        ctx.item.original_ids = baseIds;
        await ctx.after();
        ctx.setNotRun("AML 案件無可預覽之受限證據附件（evidence_previews 為空）", ["含受限證據預覽內容之 AML 案件"]);
        break;
      }
      const evDetails = ctx.page.locator("#main details").filter({
        has: ctx.page.locator("summary", { hasText: /^受限證據引用（[1-9]\d*）$/ }),
      }).first();
      await evDetails.waitFor({ state: "visible" });
      await evDetails.locator("summary").click();
      ctx.interact("click", "展開受限證據引用");
      const evLi = evDetails.locator("ul li").filter({ hasText: matchedPreview.asset_id }).first();
      await textIncludes(ctx, "uc17_restricted_evidence_id", evLi, matchedPreview.asset_id);
      const expectedPreviewText = normalizeText(matchedPreview.text);
      await textEq(ctx, "uc17_restricted_evidence_preview", evLi.locator("pre.m04-evidence-preview"), expectedPreviewText);
      await ctx.ensureVisibleInViewport(evDetails, "受限證據引用", "center");
      await ctx.extra("evidence");
      await ctx.after();
      ctx.item.original_ids = {
        ...baseIds,
        restricted_evidence_id: matchedPreview.asset_id,
        restricted_evidence_preview: expectedPreviewText,
      };
      break;
    }
    case "UC-17.exception": {
      const listed = await (async () => {
        await ctx.visit("aml-officer", "/aml/cases");
        await waitNotLoading(ctx.page);
        await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
        return observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      })();
      await waitNotLoading(ctx.page);
      const caseId = normalizeText(await ctx.page.locator(".m04-case-row button").first().innerText());
      const listedRow = (listed?.items || []).find(r => r.id === caseId);
      await ctx.visit("sales", `/aml/cases/${caseId}`);
      await ctx.before();
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 403);
      ctx.expectHttpStatus("GET", `/api/v1/aml/cases/${caseId}`, 404);
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc17_sales_denied_case", ctx.page.locator("#main"), "無權限檢視此資料");
      await ctx.page.getByRole("link", { name: "返回工作佇列" }).click();
      ctx.interact("click", "返回中性狀態檢核佇列");
      await waitNotLoading(ctx.page);
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        case_version: listedRow?.version ?? null,
      };
      break;
    }
    case "UC-17.return": {
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      await waitNotLoading(ctx.page);
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/aml/cases/${caseId}`, () => caseBtn.click());
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("調查動作").selectOption("escalate");
      await ctx.page.getByLabel("調查或處置理由").fill("uc17_escalate_for_return");
      const escalated = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/actions`, () =>
        ctx.page.getByRole("button", { name: "送出調查作業" }).click(),
        200,
      );
      ctx.interact("click", "移交主管");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_escalate_recorded", "uc17_escalate_for_return");
      await ctx.visit("aml-supervisor", `/aml/cases/${caseId}`);
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("核定或退回理由").fill("uc17_supervisor_return_info");
      const decided = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/decision`, () =>
        ctx.page.getByRole("button", { name: "退回補正" }).click(),
        200,
      );
      ctx.interact("click", "退回補正");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_return_reason_visible", "uc17_supervisor_return_info");
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        after_escalate_version: escalated.etagVersion ?? escalated.body?.version ?? null,
        case_version: decided.etagVersion ?? decided.body?.version ?? null,
      };
      break;
    }
    case "UC-17.recovered": {
      await ctx.visit("aml-officer", "/aml/cases");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await ctx.page.getByLabel("案件、申請或原付款 ID").fill(paymentId);
      await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
      await waitNotLoading(ctx.page);
      const caseBtn = ctx.page.locator(".m04-case-row button").first();
      const caseId = normalizeText(await caseBtn.innerText());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/aml/cases/${caseId}`, () => caseBtn.click());
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("調查動作").selectOption("escalate");
      await ctx.page.getByLabel("調查或處置理由").fill("uc17_re_escalate");
      const escalated = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/actions`, () =>
        ctx.page.getByRole("button", { name: "送出調查作業" }).click(),
        200,
      );
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc17_re_escalate_recorded", "uc17_re_escalate");
      await ctx.visit("aml-supervisor", `/aml/cases/${caseId}`);
      await waitNotLoading(ctx.page);
      await ctx.page.getByLabel("核定或退回理由").fill("uc17_approve_clearance");
      const decided = await waitApiPostWithEtag(ctx, `/api/v1/aml/cases/${caseId}/decision`, () =>
        ctx.page.getByRole("button", { name: "核定解除" }).click(),
        200,
      );
      ctx.interact("click", "核定解除");
      await waitNotLoading(ctx.page);
      await ctx.visit("sales", "/aml/cases");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc17_neutral_status_only", ctx.page.locator("#main"), "申請檢核狀態");
      const text = normalizeText(await ctx.page.locator("#main").innerText());
      same(ctx, "uc17_no_restricted_note_leak", text.includes("uc17_supervisor_return_info"), false);
      await ctx.after();
      ctx.item.original_ids = {
        aml_case_id: caseId,
        payment_id: paymentId,
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        after_escalate_version: escalated.etagVersion ?? escalated.body?.version ?? null,
        case_version: decided.etagVersion ?? decided.body?.version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-17 ID: ${ctx.item.id}`);
  }
}

async function openMaterial(ctx, role, materialId) {
  const queue = await observeJson(ctx, "/api/v1/compliance/materials",
    () => ctx.visit(role, "/compliance"), null, 200, "GET", role);
  const index = queue.items.findIndex(row => row.id === materialId);
  assert.ok(index >= 0, "missing UC-18 material");
  const button = ctx.page.locator("#main ul button[aria-pressed]").nth(index);
  const result = await observeJsonWithEtag(ctx, `/api/v1/compliance/materials/${materialId}`, () => button.click());
  assert.equal(result.body.id, materialId);
  if (result.etagVersion !== null) assert.equal(result.etagVersion, result.body.version);
  await ctx.page.locator("#main").getByText(/^最新版 v[0-9]+ ·/).waitFor({ state: "visible" });
  ctx.interact("click", "開啟素材", materialId);
  return result;
}

async function submitMaterialDecision(ctx, material) {
  // Materials.saved refreshes the queue independently of the detail. Read
  // that refresh before changing roles and destroying the reviewer's page.
  const [queue, decision] = await Promise.all([
    ctx.page.waitForResponse(matchAuthPath("/api/v1/compliance/materials", "GET", "compliance-reviewer")),
    waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/decisions`,
      () => ctx.page.getByRole("button", { name: "提交覆核決定" }).click(), 200),
  ]);
  assert.equal(queue.status(), 200);
  assert.ok((await queue.json()).items.some(row => row.id === material));
  return decision;
}

export async function submitMaterialUse(ctx, material, status) {
  const button = ctx.page.getByRole("button", { name: "記錄 v2 合成使用", exact: true });
  const form = ctx.page.locator("form").filter({ has: button });
  await form.locator("input[name='placement']").fill("uc18-placement-1");
  await form.locator("textarea[name='evidence']").fill("合成使用回執證據");
  await form.locator("input[name='cost']").fill("1000");
  await form.locator("input[name='opportunities']").fill("2");
  await form.locator("input[name='conversions']").fill("1");
  const path = `/api/v1/compliance/materials/${material}/uses`;
  if (status === 409) ctx.expectHttpStatus("POST", path, status);
  const result = await waitApiPostWithEtag(ctx, path, () => button.click(), status);
  ctx.interact("click", status === 409 ? "重送相同使用證據" : "記錄合成使用");
  return result.body;
}

export function materialUseProof(detail) {
  assert.equal(detail.effective_revision, 2);
  const [first, revised] = detail.versions;
  assert.equal(first.state, "returned");
  assert.equal(first.decisions.at(-1).decision, "return");
  assert.equal(revised.state, "approved");
  assert.equal(revised.revision, 2);
  const approval = revised.decisions.at(-1);
  assert.equal(approval.decision, "approve");
  assert.ok(UUID_RE.test(approval.actor_id) && UUID_RE.test(revised.created_by) && approval.actor_id !== revised.created_by);
  assert.equal(detail.uses.length, 1);
  const [use] = detail.uses;
  assert.ok(UUID_RE.test(use.id) && HEX64.test(revised.revision_sha256));
  assert.equal(use.revision_sha256, revised.revision_sha256);
  assert.equal(use.approval_evidence.asset_id, approval.evidence.asset_id);
  assert.equal(use.revision, 2);
  assert.equal(use.placement_ref, "uc18-placement-1");
  assert.equal(use.purpose, "event");
  assert.equal(use.audience, "prospects");
  assert.equal(use.channel, "event");
  assert.equal(use.cost_twd_cents, 1000);
  return { use_id: use.id, approved_revision_sha256: use.revision_sha256,
    reviewer_id: approval.actor_id, creator_id: revised.created_by };
}

async function runUc18(ctx) {
  const { material } = ctx.records;
  switch (ctx.item.id) {
    case "UC-18.entry": {
      const { body: matDetail } = await openMaterial(ctx, "compliance-reviewer", material);
      await ctx.before();
      await textEq(ctx, "uc18_material_submitted", ctx.page.locator("#main").getByText("最新版 v1 · 待法遵覆核 · 目前可用版 無", { exact: true }).first(), "最新版 v1 · 待法遵覆核 · 目前可用版 無");
      const revision = matDetail.versions.find(row => row.revision === 1);
      assert.ok(HEX64.test(revision.revision_sha256));
      await textEq(ctx, "uc18_sha_visible", ctx.page.locator("#main details[open] p code").filter({ hasText: revision.revision_sha256 }), revision.revision_sha256);
      const openPanel = ctx.page.locator("#main details[open]").filter({ has: ctx.page.locator("p code", { hasText: revision.revision_sha256 }) }).first();
      await textEq(ctx, "uc18_entry_scope", openPanel.locator(":scope > p").first(), "活動／潛在客戶／活動現場 · 既有服務 · 來源 campaign:synthetic-ux18");
      await ctx.after();
      ctx.item.original_ids = { material_id: material, version: matDetail.version, revision_sha256: revision.revision_sha256 };
      break;
    }
    case "UC-18.return": {
      const initDetail = await openMaterial(ctx, "compliance-reviewer", material);
      await ctx.before();
      await ctx.page.locator("select[name='decision']").selectOption("return");
      await ctx.page.locator("textarea[name='reason']").fill("uc18_return_for_revision");
      await ctx.page.locator("textarea[name='evidence']").fill("合成退修證據");
      const returned = await submitMaterialDecision(ctx, material);
      ctx.interact("click", "退回補正");
      await textEq(ctx, "uc18_returned_state", ctx.page.locator("#main").getByText("最新版 v1 · 退回補正 · 目前可用版 無", { exact: true }).first(), "最新版 v1 · 退回補正 · 目前可用版 無");
      await openMaterial(ctx, "marketing", material);
      const revDetails = ctx.page.locator("details").filter({ hasText: "另立新版本" }).first();
      await revDetails.locator("summary").click();
      await revDetails.locator("textarea[name='content']").fill("合成補正後內容 v2");
      const revised = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/versions`, () =>
        revDetails.getByRole("button", { name: "建立補正版" }).click(),
        201,
      );
      ctx.interact("click", "建立補正版");
      const submitBtn = ctx.page.getByRole("button", { name: "送審 v2" });
      await submitBtn.waitFor({ state: "visible" });
      const submitted = await waitApiPostWithEtag(ctx, `/api/v1/compliance/materials/${material}/submissions`, () =>
        submitBtn.click(),
        200,
      );
      ctx.interact("click", "送審 v2");
      await waitVersionTokenInMain(ctx, "uc18_v2_visible", "v2");
      await textEq(ctx, "uc18_v2_submitted", ctx.page.locator("#main").getByText("最新版 v2 · 待法遵覆核 · 目前可用版 無", { exact: true }).first(), "最新版 v2 · 待法遵覆核 · 目前可用版 無");
      await ctx.after();
      const v2Rev = submitted.body.versions.find(v => v.revision === 2);
      ctx.item.original_ids = {
        material_id: material,
        before_version: initDetail.etagVersion ?? initDetail.body.version,
        returned_sha256: returned.body.versions[0].revision_sha256,
        after_return_version: returned.etagVersion ?? returned.body?.version ?? null,
        after_revise_version: revised.etagVersion ?? revised.body?.version ?? null,
        material_version: submitted.etagVersion ?? submitted.body?.version ?? null,
        revised_revision: v2Rev.revision,
        revised_revision_sha256: v2Rev?.revision_sha256 ?? null,
      };
      break;
    }
    case "UC-18.normal": {
      const initDetail = await openMaterial(ctx, "compliance-reviewer", material);
      await ctx.before();
      const decisionSelect = ctx.page.locator("select[name='decision']");
      await decisionSelect.waitFor({ state: "visible" });
      await decisionSelect.selectOption("approve");
      await ctx.page.locator("textarea[name='reason']").fill("uc18_approve_v2");
      await ctx.page.locator("textarea[name='evidence']").fill("合成核准證據 v2");
      const approved = await submitMaterialDecision(ctx, material);
      ctx.interact("click", "核准 v2");
      await waitTextInMain(ctx, "uc18_approved_saved", "已保存法遵決定。");
      const approvedVer = approved.body.versions.find(v => v.revision === 2);
      const approvedRev = approvedVer?.revision ?? null;
      const approvedRevSha = approvedVer?.revision_sha256 ?? null;
      await openMaterial(ctx, "marketing", material);
      const used = await submitMaterialUse(ctx, material, 201);
      const proof = materialUseProof(used);
      await waitTextInMain(ctx, "uc18_use_recorded", "uc18-placement-1");
      await ctx.after();
      ctx.item.original_ids = {
        material_id: material,
        before_version: initDetail.etagVersion ?? initDetail.body.version,
        after_approve_version: approved.etagVersion ?? approved.body?.version ?? null,
        material_version: used.version, use_id: proof.use_id, reviewer_id: proof.reviewer_id, creator_id: proof.creator_id,
        approved_revision: approvedRev,
        approved_revision_sha256: approvedRevSha,
      };
      break;
    }
    case "UC-18.exception": {
      // Inspect the marketing user's actual v2 permissions before the reviewer approves.
      const { body } = await openMaterial(ctx, "marketing", material);
      await ctx.before();
      const current = body.versions.at(-1);
      assert.equal(current.revision, 2);
      assert.equal(current.state, "submitted");
      assert.equal(body.effective_revision, null);
      assert.ok(!body.allowed_actions.includes("record_compliance_material_use"));
      assert.equal(body.uses.length, 0);
      const panel = ctx.page.locator("#main details[open]").filter({ has: ctx.page.getByText(current.revision_sha256, { exact: true }) });
      await textEq(ctx, "uc18_pending_status", ctx.page.locator("#main").getByText(/^最新版 v/), "最新版 v2 · 待法遵覆核 · 目前可用版 無");
      await textEq(ctx, "uc18_pending_scope", panel.locator(":scope > p").first(), "活動／潛在客戶／活動現場 · 既有服務 · 來源 campaign:synthetic-ux18");
      await textEq(ctx, "uc18_pending_sha", panel.getByText(current.revision_sha256, { exact: true }), current.revision_sha256);
      same(ctx, "uc18_no_usage", await ctx.page.getByRole("button", { name: /記錄.*合成使用/ }).count(), 0);
      same(ctx, "uc18_marketing_cannot_decide", await ctx.page.getByRole("button", { name: "提交覆核決定" }).count(), 0);
      await textEq(ctx, "uc18_no_receipt", ctx.page.locator("#main").getByText("尚無使用證據。", { exact: true }), "尚無使用證據。");
      await ctx.after();
      ctx.item.original_ids = { material_id: material, version: body.version, revision_sha256: current.revision_sha256 };
      break;
    }
    case "UC-18.recovered": {
      const { body: initial } = await openMaterial(ctx, "marketing", material);
      await ctx.before();
      const original = materialUseProof(initial);
      const rejection = await submitMaterialUse(ctx, material, 409);
      assert.equal(rejection.code, "COMPLIANCE_USE_EVIDENCE_REUSED");
      await textIncludes(ctx, "uc18_replay_denied", ctx.page.getByRole("alert"), "已存在相同使用證據，請核對使用紀錄。");
      await ctx.extra("replay");
      const { body: reviewed } = await openMaterial(ctx, "compliance-reviewer", material);
      assert.equal(reviewed.version, initial.version);
      assert.deepEqual(materialUseProof(reviewed), original);
      const main = ctx.page.locator("#main");
      await textIncludes(ctx, "uc18_recovered_history", main.locator("dl").filter({ hasText: "campaign:synthetic-ux18" }).locator("dd").first(), "1 筆合成使用 · NT$ 10.00");
      const receipt = main.locator("details").filter({ has: ctx.page.locator("summary").filter({ hasText: /^v2 · uc18-placement-1 ·/ }) });
      await receipt.locator("summary").click();
      ctx.interact("click", "查回原始合成使用回執");
      await textEq(ctx, "uc18_use_id", receipt.locator("p").first().locator("code").nth(0), original.use_id);
      await textEq(ctx, "uc18_use_sha", receipt.locator("p").first().locator("code").nth(1), original.approved_revision_sha256);
      await textEq(ctx, "uc18_use_scope", receipt.locator("p").nth(1), "活動／潛在客戶／活動現場 · campaign:synthetic-ux18 · NT$ 10.00 · 1／2");
      await ctx.after();
      ctx.item.original_ids = { material_id: material, version: reviewed.version, ...original };
      ctx.runState.materialReplay = { use_id: original.use_id, material_version: reviewed.version };
      break;
    }
    default:
      throw new Error(`Unhandled UC-18 ID: ${ctx.item.id}`);
  }
}

async function readTrade(ctx, role, state) {
  const { analystSignerStaffId: staffId, tradeChangeId: changeId } = ctx.runState;
  assert.ok(staffId && changeId, "UC-19 requires the original trade request");
  const path = `/api/v1/people/staff/${staffId}`;
  // StaffDetail refreshes the same URL after approval. A response from
  // that page can arrive during navigation and lose its body. Subscribe
  // once before visiting, including when the signer is already selected.
  const [response] = await Promise.all([
    ctx.page.waitForResponse(matchAuthPath(path, "GET", role)),
    (async () => {
      await ctx.visit(role, "/admin/access");
      const select = ctx.page.getByLabel("選擇人員");
      await select.waitFor({ state: "visible" });
      if (await select.inputValue() !== staffId) {
        await select.selectOption(staffId);
        ctx.interact("select", "選擇人員", staffId);
      }
      assert.equal(await select.inputValue(), staffId, "UC-19 selected staff identity");
    })(),
  ]);
  same(ctx, `GET ${path}`, response.status(), 200, "http");
  const { staff, history } = await response.json();
  assert.equal(staff?.staff_id, staffId, "UC-19 staff identity");
  assert.ok(Number.isSafeInteger(staff.revision) && staff.revision > 0, "UC-19 staff revision");
  assert.equal(response.headers().etag, `"${staff.revision}"`, "UC-19 staff revision ETag");
  const changes = history.filter(row => row.id === changeId);
  assert.equal(changes.length, 1, "UC-19 trade history");
  const [change] = changes;
  assert.equal(change.staff_id, staffId, "UC-19 trade staff identity");
  assert.equal(change.kind, "trade_declaration", "UC-19 trade kind");
  assert.equal(change.state, state, "UC-19 trade state");
  assert.ok(Number.isSafeInteger(change.revision) && change.revision > 0, "UC-19 trade revision");
  return { staff, change, body: { staff, history } };
}

function tradeRecord(ctx) {
  const id = ctx.runState.tradeChangeId;
  assert.ok(id, "UC-19 requires the original change");
  return ctx.page.locator("#main details").filter({
    has: ctx.page.locator("p", { hasText: `異動編號 ${id}・` }),
  });
}

export function uc19Recusable(items, reportId) {
  assert.ok(Array.isArray(items), "missing signer work list");
  assert.ok(typeof reportId === "string" && reportId.trim(), "missing conflict case identity");
  const matches = items.filter(w => w.report_version_id === reportId);
  assert.equal(matches.length, 1, "missing or duplicate conflict case");
  const [work] = matches;
  assert.ok(work.state === "ready_to_sign" && Array.isArray(work.allowed_actions) && work.allowed_actions.includes("recuse"));
  assert.ok(Number.isInteger(work.revision) && work.revision > 0);
  return work;
}

export function uc19Target(page, work) {
  assert.ok(typeof work.title === "string" && work.title.trim());
  // The pinned UI has no version attribute. Require one exact visible heading.
  return page.locator("section.people-work").filter({
    has: page.locator("h4").filter({ hasText: new RegExp("^" + escapeRegExp(work.title) + "$") }),
  });
}

export async function uc19Evidence(page, section) {
  const input = section.locator("input[name='evidence_id']");
  assert.equal(await input.inputValue(), "", "unexpected previous evidence");
  await section.getByRole("button", { name: "建立合成證據", exact: true }).click();
  const handle = await input.elementHandle();
  try {
    await page.waitForFunction(el => el.isConnected && el.value.trim() !== "",
      handle, { timeout: 15000 });
    const value = (await input.inputValue()).trim();
    assert.ok(value, "empty evidence after refresh");
    return value;
  } finally {
    await handle.dispose();
  }
}

export function uc19Receipt(reply, reportId, previousVersion, action, evidenceId, assignee) {
  const { body, etagVersion } = reply;
  assert.equal(body.report_version_id, reportId);
  assert.equal(body.revision, previousVersion + 1);
  assert.equal(etagVersion, body.revision);
  assert.equal(body.assignee_id, assignee);
  const step = body.history.at(-1);
  assert.equal(step.revision, body.revision);
  assert.equal(step.action, action);
  assert.equal(step.evidence_id, evidenceId);
  assert.equal(step.assignee_id, assignee);
}

async function runUc19(ctx) {
  switch (ctx.item.id) {
    case "UC-19.entry": {
      const staffList = await observeJson(ctx, "/api/v1/people/staff", () => ctx.visit("hr-operator", "/admin/access"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const signer = (staffList?.items || []).find(row => Array.isArray(row.roles) && row.roles.includes("analyst_signer"));
      if (!signer?.staff_id) {
        await ctx.after();
        ctx.setNotRun("人員名錄中無 analyst_signer 簽署人可查資格", ["具 analyst_signer 職務之人員記錄"]);
        break;
      }
      const staffSelect = ctx.page.getByLabel("選擇人員");
      await staffSelect.waitFor({ state: "visible" });
      let staffDetail;
      if (await staffSelect.inputValue() !== signer.staff_id) {
        staffDetail = await observeJsonWithEtag(
          ctx,
          `/api/v1/people/staff/${signer.staff_id}`,
          () => staffSelect.selectOption(signer.staff_id),
        );
        ctx.interact("select", "選擇人員", signer.staff_id);
      } else {
        staffDetail = await observeJsonWithEtag(
          ctx,
          `/api/v1/people/staff/${signer.staff_id}`,
          () => ctx.page.reload(),
        );
        ctx.interact("click", "重新載入簽署人資格", signer.staff_id);
      }
      await waitNotLoading(ctx.page);
      const staffView = staffDetail.body;
      assert.equal(staffView?.staff?.staff_id, signer.staff_id, "UC-19.entry selected staff_id mismatch");
      assert.ok(Array.isArray(staffView.staff.roles) && staffView.staff.roles.includes("analyst_signer"), "UC-19.entry staff missing analyst_signer role");
      if (typeof staffView.staff.review_due_at !== "string" || !staffView.staff.review_due_at.trim()) {
        await ctx.after();
        ctx.setNotRun("簽署人複核期限空白，無法核驗起迄", ["含有效 review_due_at 之簽署人記錄"]);
        break;
      }
      const qualChange = (Array.isArray(staffView.history) ? staffView.history : []).find(
        c => c && c.kind === "qualification" && c.state === "approved"
          && typeof c.effective_at === "string" && c.effective_at.trim()
          && typeof c.details?.valid_until === "string" && c.details.valid_until.trim(),
      );
      if (!qualChange) {
        await ctx.after();
        ctx.setNotRun("簽署人尚無已核准之資格登錄起迄紀錄", ["已核准之簽署人資格登錄（含預定生效與有效期限）"]);
        break;
      }
      assert.ok(
        Date.parse(qualChange.effective_at) < Date.parse(qualChange.details.valid_until),
        "UC-19.entry qualification effective_at must precede valid_until",
      );
      await waitTextInMain(ctx, "uc19_people_visible", "人員資格與權限");
      const staffPanel = ctx.page.locator("#main section.panel").filter({ hasText: `人員 ID ${signer.staff_id}` }).first();
      await textEq(
        ctx,
        "uc19_signer_id_visible",
        staffPanel.locator("p").filter({ hasText: `人員 ID ${signer.staff_id}` }).first(),
        `人員 ID ${signer.staff_id}・版本 ${staffView.staff.revision}`,
      );
      const roleDueText = normalizeText(await staffPanel.locator("p").filter({ hasText: /^有效職務 / }).first().innerText());
      const roleDueParts = roleDueText.split("・複核期限 ");
      assert.equal(roleDueParts.length, 2, `UC-19.entry unexpected role/review line: ${roleDueText}`);
      const rolesPart = roleDueParts[0].replace(/^有效職務 /, "");
      const duePart = roleDueParts[1];
      const expectedRoles = staffView.staff.roles.join("、");
      same(ctx, "uc19_signer_roles_visible", rolesPart, expectedRoles, "dom");
      assert.ok(rolesPart.split("、").includes("analyst_signer"), `UC-19.entry DOM roles missing analyst_signer: ${rolesPart}`);
      const hasValidDue = duePart !== "—" && /\d{4}[/-]\d{1,2}[/-]\d{1,2}/.test(duePart);
      ctx.check("uc19_review_due_visible", hasValidDue, "includes 複核期限", `複核期限 ${duePart}`, "dom");

      const qualDetails = staffPanel.locator("details").filter({
        has: ctx.page.locator("p", { hasText: `異動編號 ${qualChange.id}・` }),
      }).first();
      await qualDetails.locator("summary").click();
      ctx.interact("click", "展開已核准資格登錄", qualChange.id);
      const effLine = normalizeText(await qualDetails.locator("p").filter({ hasText: `異動編號 ${qualChange.id}・預定生效 ` }).first().innerText());
      const effDate = effLine.split("・預定生效 ")[1] ?? "";
      const hasValidEff = effDate !== "—" && /\d{4}[/-]\d{1,2}[/-]\d{1,2}/.test(effDate);
      ctx.check("uc19_qual_effective_visible", hasValidEff, `includes 異動編號 ${qualChange.id}・預定生效`, effLine, "dom");
      const validUntilVal = await readDlValue(qualDetails, "有效期限");
      same(ctx, "uc19_qual_valid_until", validUntilVal, qualChange.details.valid_until, "dom");
      await ctx.ensureVisibleInViewport(qualDetails, "已核准資格登錄", "center");
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: signer.staff_id,
        qualification_change_id: qualChange.id,
        qualification_effective_at: qualChange.effective_at,
        qualification_valid_until: qualChange.details.valid_until,
        review_due_at: staffView.staff.review_due_at,
        policy_version: staffList?.policy?.version ?? null,
        people_version: staffView.staff.revision,
      };
      break;
    }
    case "UC-19.normal": {
      const initialStaff = await observeJsonWithEtag(ctx, /^\/api\/v1\/people\/staff\/[^/]+$/,
        () => ctx.visit("analyst-signer", "/admin/access"));
      await waitNotLoading(ctx.page);
      await ctx.page.locator("#main").getByText("沿革與證據", { exact: false }).first().waitFor({ state: "visible" });
      await ctx.before();
      const proposeDetails = ctx.page.locator("details").filter({ hasText: "提出人員異動或申報" }).first();
      if (await proposeDetails.count() === 0) {
        await ctx.after();
        ctx.setNotRun("analyst-signer 畫面無可提出交易申報表單", ["交易申報操作入口"]);
        break;
      }
      await proposeDetails.locator("summary").click();
      ctx.interact("click", "展開提出人員異動或申報");
      const kindSelect = proposeDetails.getByLabel("異動類型");
      const hasTrade = (await kindSelect.locator("option[value='trade_declaration']").count()) > 0;
      if (!hasTrade) {
        await ctx.after();
        ctx.setNotRun("目前人員選項不含 trade_declaration", ["可申報交易之人員記錄"]);
        break;
      }
      const taipeiPast = new Intl.DateTimeFormat("sv-SE", {
        timeZone: "Asia/Taipei",
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(new Date(Date.now() - 120_000)).replace(" ", "T");
      const period = taipeiPast.slice(0, 7);
      ctx.runState.tradePeriod = period;
      await kindSelect.selectOption("trade_declaration");
      await proposeDetails.locator("input[name='effective_at']").fill(taipeiPast);
      await proposeDetails.locator("input[name='period']").fill(period);
      await proposeDetails.locator("input[name='instruments']").fill("TWSE:2330");
      await proposeDetails.locator("input[name='reason']").fill("uc19_trade_decl");
      await proposeDetails.getByRole("button", { name: "建立合成證據" }).click();
      await ctx.page.waitForFunction(() => {
        const el = document.querySelector("input[name='evidence_id']");
        return Boolean(el && el.value && el.value.trim().length > 0);
      }, null, { timeout: 15000 });
      const evidenceId = await proposeDetails.locator("input[name='evidence_id']").inputValue();
      assert.ok(evidenceId);
      const staffSelect = ctx.page.getByLabel("選擇人員");
      const selectedStaff = initialStaff.body.staff.staff_id;
      assert.ok(selectedStaff && initialStaff.etagVersion === initialStaff.body.staff.revision);
      if (await staffSelect.count()) assert.equal(await staffSelect.inputValue(), selectedStaff);
      const beforeStaffRev = initialStaff.etagVersion;
      const staffPath = `/api/v1/people/staff/${selectedStaff}`;
      const [created, refreshed] = await Promise.all([
        waitApiPostWithEtag(ctx, staffPath + "/changes", () =>
          proposeDetails.getByRole("button", { name: "送出異動" }).click(), 201),
        ctx.page.waitForResponse(matchAuthPath(staffPath)),
      ]);
      assert.equal(refreshed.status(), 200);
      const observed = (await refreshed.json()).staff;
      assert.equal(observed.staff_id, selectedStaff);
      assert.equal(observed.revision, beforeStaffRev + 1);
      assert.equal(refreshed.headers().etag, `"${observed.revision}"`);
      assert.equal(created.body.staff_id, selectedStaff);
      assert.equal(created.body.kind, "trade_declaration");
      assert.equal(created.body.revision, created.etagVersion);
      const createdChange = created.body;
      if (createdChange?.staff_id) ctx.runState.analystSignerStaffId = createdChange.staff_id;
      if (createdChange?.id) ctx.runState.tradeChangeId = createdChange.id;
      ctx.interact("click", "送出個人交易申報");
      await textIncludes(ctx, "uc19_trade_submitted", tradeRecord(ctx).locator("summary"), "個人交易申報・待覆核・");
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: ctx.runState.analystSignerStaffId ?? null,
        change_id: createdChange?.id ?? null,
        period,
        evidence_id: evidenceId,
        before_staff_revision: beforeStaffRev, people_version: observed.revision,
        change_version: created.etagVersion,
      };
      break;
    }
    case "UC-19.exception": {
      const staffList = await observeJson(ctx, "/api/v1/people/staff", () => ctx.visit("hr-operator", "/admin/access"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const targetId = ctx.runState.analystSignerStaffId;
      const staff = staffList.items.find(row => row.staff_id === targetId);
      if (!staff || !ctx.runState.tradeChangeId) {
        ctx.setNotRun("缺本輪申報人員或異動", ["UC-19.normal 同人申報"]);
        break;
      }
      const staffRev = staff.revision;
      const hr = await readTrade(ctx, "hr-operator", "requested");
      assert.equal(hr.staff.revision, staffRev);
      await waitTextInMain(ctx, "uc19_hr_people_visible", "人員資格與權限");
      const pendingPolicy = ctx.page.locator("#main details summary").filter({ hasText: "待公司核定項目" }).first();
      await pendingPolicy.waitFor({ state: "visible" });
      await pendingPolicy.click();
      ctx.interact("click", "展開待公司核定項目");
      const [workResponse, own] = await Promise.all([
        ctx.page.waitForResponse(matchAuthPath("/api/v1/people/work-items")),
        readTrade(ctx, "analyst-signer", "requested"),
      ]);
      assert.equal(own.staff.revision, hr.staff.revision);
      assert.equal(own.change.revision, hr.change.revision);
      const record = tradeRecord(ctx);
      await textIncludes(ctx, "uc19_self_pending", record.locator("summary"), "個人交易申報・待覆核・");
      await record.locator("summary").click();
      ctx.interact("click", "展開本人申報核對核准權限", own.change.id);
      same(ctx, "uc19_self_cannot_approve_own_change", await record.getByRole("button", { name: "核准", exact: true }).count(), 0, "dom");
      assert.equal(workResponse.status(), 200);
      const work = (await workResponse.json()).items;
      // Only the DEV-10 conflict case counts. Another blocked report cannot stand in for it.
      const conflictId = ctx.records.dev10?.uc19_people?.available ? ctx.records.dev10.uc19_people.report_version_id : null;
      const index = conflictId ? work.findIndex(row => row.report_version_id === conflictId) : -1;
      if (index < 0) {
        await ctx.after();
        ctx.setNotRun("本人無法自核申報，仍缺本輪指定的利衝待簽件", ["dev10.uc19_people 的 ready_to_sign 研究版次"]);
        break;
      }
      const blocked = work[index];
      assert.equal(blocked.state, "ready_to_sign", "UC-19.exception work state");
      assert.equal(blocked.signing_block, "PEOPLE_INSTRUMENT_CONFLICT", "UC-19.exception expected instrument conflict");
      assert.equal(blocked.assignee_id, targetId, "UC-19.exception work must belong to the declaring signer");
      ctx.runState.conflictReportVersionId = blocked.report_version_id;
      ctx.runState.conflictWorkRevision = blocked.revision;
      const section = ctx.page.locator(".people-work").nth(index);
      await textEq(ctx, "uc19_blocked_title", section.locator("h4"), blocked.title);
      await textEq(ctx, "uc19_signing_block", section.locator("p").nth(1), `承辦 ${targetId}・本人簽署狀態：有未解除的標的利益衝突`);
      same(ctx, "uc19_no_sign_link", await section.getByRole("link", { name: "開啟簽署" }).count(), 0);
      await ctx.after();
      ctx.item.original_ids = {
        signing_block: blocked.signing_block, report_version_id: blocked.report_version_id,
        work_version: blocked.revision, work_title: blocked.title,
        period: ctx.runState.tradePeriod,
        change_id: own.change.id, change_version: own.change.revision,
        policy_version: staffList?.policy?.version ?? null,
        people_version: staffRev,
        staff_id: ctx.runState.analystSignerStaffId,
      };
      break;
    }
    case "UC-19.return": {
      const signerWork = await observeJson(
        ctx,
        "/api/v1/people/work-items",
        () => ctx.visit("analyst-signer", "/admin/access"),
        null,
        200,
        "GET",
        "analyst-signer",
      );
      await waitNotLoading(ctx.page);
      await ctx.before();
      const preferredWorkId = ctx.records.dev10?.uc19_people?.report_version_id ?? null;
      const recusable = preferredWorkId === null ? null : uc19Recusable(signerWork?.items, preferredWorkId);
      if (!recusable) {
        const supWork = await observeJson(
          ctx,
          "/api/v1/people/work-items",
          () => ctx.visit("research-supervisor", "/admin/access"),
          null,
          200,
          "GET",
          "research-supervisor",
        );
        void supWork;
        await waitNotLoading(ctx.page);
        await ctx.after();
        ctx.item.original_ids = {
          policy_version: signerWork?.policy?.version ?? null,
        };
        ctx.setNotRun(
          "合成環境尚無 ready_to_sign 且具第二位合資格改派承辦人之待簽研究工作項，無法完成迴避後改派（另驗 qa/test_ux_v4_people.py）",
          ["ready_to_sign 狀態且具可改派合資格承辦人之待簽研究工作項"],
        );
        break;
      }
      const reportVerId = recusable.report_version_id;
      const beforeWorkVer = recusable.revision ?? null;
      assert.equal(recusable.assignee_id, ctx.runState.analystSignerStaffId);
      const recuseSection = uc19Target(ctx.page, recusable);
      assert.equal(await recuseSection.count(), 1, "ambiguous signer work");
      await recuseSection.locator("details summary").filter({ hasText: "記錄迴避或改派" }).click();
      await recuseSection.locator("input[name='reason']").fill("uc19_instrument_conflict_recuse");
      const recuseEvidence = await uc19Evidence(ctx.page, recuseSection);
      const [recused, recuseRefreshed] = await Promise.all([
        waitApiPostWithEtag(
          ctx,
          `/api/v1/people/work-items/${reportVerId}/actions`,
          () => recuseSection.getByRole("button", { name: "迴避此件" }).click(),
          200,
        ),
        ctx.page.waitForResponse(matchAuthPath("/api/v1/people/work-items", "GET", "analyst-signer")),
      ]);
      same(ctx, "GET /api/v1/people/work-items", recuseRefreshed.status(), 200, "http");
      const recuseRefreshedBody = await recuseRefreshed.json();
      const recusedRow = (recuseRefreshedBody?.items || []).find(w => w.report_version_id === reportVerId) ?? null;
      ctx.check(
        "uc19_recuse_refreshed_unassigned",
        Boolean(recusedRow) && recusedRow.revision === recused.etagVersion && recusedRow.assignee_id === null,
        { revision: recused.etagVersion, assignee_id: null },
        recusedRow ? { revision: recusedRow.revision, assignee_id: recusedRow.assignee_id } : null,
        "data",
      );
      uc19Receipt(recused, reportVerId, beforeWorkVer, "recuse", recuseEvidence, null);
      ctx.interact("click", "迴避此件", reportVerId);
      await waitTextInMain(ctx, "uc19_recuse_recorded", "迴避已記錄。");

      const supWork = await observeJson(
        ctx,
        "/api/v1/people/work-items",
        () => ctx.visit("research-supervisor", "/admin/access"),
        null,
        200,
        "GET",
        "research-supervisor",
      );
      await waitNotLoading(ctx.page);
      const supItem = (supWork?.items || []).find(w => w.report_version_id === reportVerId) ?? null;
      const nextAssignee = supItem?.eligible_assignees?.[0]?.staff_id ?? null;
      if (!supItem || !nextAssignee || !supItem.allowed_actions?.includes("assign")) {
        await ctx.after();
        ctx.item.original_ids = {
          report_version_id: reportVerId,
          before_work_version: beforeWorkVer,
          work_version: recused.etagVersion ?? recused.body?.revision ?? null,
        };
        ctx.setNotRun(
          "已完成迴避；惟缺乏第二位合資格改派承辦人，無法完成轉派（另驗 qa/test_ux_v4_people.py）",
          ["具第二位合資格簽署承辦人之待簽研究工作項"],
        );
        break;
      }
      assert.equal(supItem.revision, recused.etagVersion);
      assert.equal(supItem.assignee_id, null);
      assert.notEqual(nextAssignee, recusable.assignee_id);
      const assignSection = uc19Target(ctx.page, supItem);
      assert.equal(await assignSection.count(), 1, "ambiguous supervisor work");
      await assignSection.locator("details summary").filter({ hasText: "記錄迴避或改派" }).click();
      await assignSection.locator("select[name='assignee_id']").selectOption(nextAssignee);
      await assignSection.locator("input[name='reason']").fill("uc19_supervisor_reassign");
      const assignEvidence = await uc19Evidence(ctx.page, assignSection);
      const [assigned, assignRefreshed] = await Promise.all([
        waitApiPostWithEtag(
          ctx,
          `/api/v1/people/work-items/${reportVerId}/actions`,
          () => assignSection.getByRole("button", { name: "改派" }).click(),
          200,
        ),
        ctx.page.waitForResponse(matchAuthPath("/api/v1/people/work-items", "GET", "research-supervisor")),
      ]);
      same(ctx, "GET /api/v1/people/work-items", assignRefreshed.status(), 200, "http");
      const assignRefreshedBody = await assignRefreshed.json();
      const assignedRow = (assignRefreshedBody?.items || []).find(w => w.report_version_id === reportVerId) ?? null;
      ctx.check(
        "uc19_assign_refreshed_new_assignee",
        Boolean(assignedRow) && assignedRow.revision === assigned.etagVersion && assignedRow.assignee_id === nextAssignee,
        { revision: assigned.etagVersion, assignee_id: nextAssignee },
        assignedRow ? { revision: assignedRow.revision, assignee_id: assignedRow.assignee_id } : null,
        "data",
      );
      uc19Receipt(assigned, reportVerId, recused.etagVersion, "assign", assignEvidence, nextAssignee);
      ctx.interact("click", "改派", `${reportVerId} → ${nextAssignee}`);
      ctx.runState.reassignReportId = reportVerId;
      ctx.runState.reassignedStaffId = nextAssignee;
      ctx.runState.reassignWorkVersion = assigned.etagVersion ?? assigned.body?.revision ?? null;
      await waitTextInMain(ctx, "uc19_reassign_recorded", "改派已記錄。");
      await assignSection.getByText(nextAssignee, { exact: false }).first().waitFor({ state: "visible" });
      await textIncludes(ctx, "uc19_reassigned_assignee_visible", assignSection, nextAssignee);

      // Re-open as the ORIGINAL conflicted assignee and prove it can no longer process this work item.
      const postReassignWork = await observeJson(
        ctx,
        "/api/v1/people/work-items",
        () => ctx.visit("analyst-signer", "/admin/access"),
        null,
        200,
        "GET",
        "analyst-signer",
      );
      await waitNotLoading(ctx.page);
      // The original assignee still sees the reassigned row. Without it on screen nothing proves the block.
      const origRow = (postReassignWork?.items || []).find(w => w.report_version_id === reportVerId);
      assert.ok(origRow, "UC-19.return reassigned row missing for the original assignee");
      const origSection = uc19Target(ctx.page, origRow);
      await origSection.waitFor({ state: "visible" });
      await origSection.scrollIntoViewIfNeeded();
      await textIncludes(ctx, "uc19_original_view_new_assignee", origSection.locator("p").nth(1), `承辦 ${nextAssignee}`);
      const origDomBlocked = (await origSection.getByRole("link", { name: "開啟簽署" }).count()) === 0
        && (await origSection.getByRole("button", { name: "迴避此件" }).count()) === 0;
      const origState = (assignee, actions, blocked) =>
        `origRowPresent=true; assignee_id=${assignee}; allowed_actions=${actions}; origDomBlocked=${blocked}`;
      same(
        ctx,
        "uc19_original_assignee_cannot_process",
        origState(origRow.assignee_id, origRow.allowed_actions?.join(",") || "none", origDomBlocked),
        origState(nextAssignee, "none", true),
      );
      await waitNotLoading(ctx.page);
      await ctx.after();
      ctx.item.original_ids = {
        report_version_id: reportVerId,
        original_assignee_id: recusable.assignee_id,
        reassigned_staff_id: nextAssignee,
        recuse_evidence_id: recuseEvidence,
        assign_evidence_id: assignEvidence,
        before_work_version: beforeWorkVer,
        recuse_revision: recused.etagVersion ?? recused.body?.revision ?? null,
        work_version: assigned.etagVersion ?? assigned.body?.revision ?? null,
      };
      break;
    }
    case "UC-19.recovered": {
      const { analystSignerStaffId: staffId, tradeChangeId: changeId } = ctx.runState;
      const before = await readTrade(ctx, "compliance-supervisor", "requested");
      const details = tradeRecord(ctx);
      const pendingDetails = details.filter({ has: ctx.page.locator("summary", { hasText: "待覆核" }) });
      await pendingDetails.waitFor({ state: "visible" });
      await ctx.before();
      await waitTextInMain(ctx, "uc19_compliance_supervisor_view", "人員資格與權限");
      await pendingDetails.locator("summary").click();
      ctx.interact("click", "展開待覆核異動");
      await pendingDetails.locator("input[name='reason']").fill("uc19_independent_approve");
      const approveBtn = pendingDetails.getByRole("button", { name: "核准", exact: true });
      await approveBtn.waitFor({ state: "visible" });
      const decided = await waitApiPostWithEtag(
        ctx,
        `/api/v1/people/changes/${changeId}/decision`,
        () => approveBtn.click(),
        200,
      );
      ctx.interact("click", "獨立核准異動");
      assert.equal(decided.body?.id, changeId, "UC-19 decision identity");
      assert.equal(decided.body.staff_id, staffId, "UC-19 decision staff identity");
      assert.equal(decided.body.state, "approved", "UC-19 decision state");
      assert.equal(decided.body.revision, before.change.revision + 1, "UC-19 decision revision");
      assert.equal(decided.etagVersion, decided.body.revision, "UC-19 decision ETag");
      const approved = details.locator("summary").filter({ hasText: "已核准" });
      await textIncludes(ctx, "uc19_independent_approved", approved, "個人交易申報・已核准・");

      const hr = await readTrade(ctx, "hr-supervisor", "approved");
      assert.equal(hr.change.revision, decided.body.revision, "UC-19 trade revision");
      assert.equal(hr.staff.revision, before.staff.revision + 1, "UC-19 staff revision");
      await waitTextInMain(ctx, "uc19_hr_supervisor_view", "人員資格與權限");
      await textIncludes(ctx, "uc19_hr_sees_approved", approved, "個人交易申報・已核准・");
      await ctx.after();
      ctx.item.original_ids = {
        staff_id: hr.staff.staff_id,
        change_id: hr.change.id,
        before_staff_revision: before.staff.revision,
        before_change_revision: before.change.revision,
        change_version: hr.change.revision,
        people_version: hr.staff.revision,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-19 ID: ${ctx.item.id}`);
  }
}

async function openAuditPlansTab(ctx) {
  const plansTab = ctx.page.getByRole("button", { name: "稽核計畫與改善", exact: true });
  await plansTab.waitFor({ state: "visible" });
  await plansTab.click();
  ctx.interact("click", "稽核計畫與改善");
  await waitTextInMain(ctx, "audit_plans_heading", "年度／專案稽核");
}

async function runUc20(ctx) {
  const { audit } = ctx.records;
  const planId = resolveAuditPlanId(audit);
  switch (ctx.item.id) {
    case "UC-20.entry": {
      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const btn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => btn.click(),
      );
      ctx.interact("click", "選取稽核計畫");
      await waitNotLoading(ctx.page);
      assert.ok(HEX64.test(String(planData?.scope_sha256 || "")), `UC-20.entry missing 64-hex scope_sha256: ${String(planData?.scope_sha256)}`);
      assert.ok(
        planData?.approval?.actor_id && planData?.approval?.at && planData?.approval?.note,
        "UC-20.entry missing plan approval metadata",
      );
      assert.ok(Array.isArray(planData?.scopes) && planData.scopes.length >= 1, "UC-20.entry missing plan scopes");
      ctx.check("uc20_has_samples", Array.isArray(planData?.samples) && planData.samples.length >= 1, ">= 1 sample", planData?.samples?.length ?? 0, "data");
      const scopeKeys = new Set(planData.scopes.map(s => `${s.aggregate_type}:${s.aggregate_id}`));
      for (const s of planData.samples) {
        const key = `${s?.source?.aggregate_type}:${s?.source?.aggregate_id}`;
        assert.ok(scopeKeys.has(key), `UC-20.entry sample ${s?.id} source ${key} outside approved scope`);
      }
      await textEq(ctx, "uc20_scope_sha256", ctx.page.locator("#main p").filter({ hasText: "範圍 SHA-256" }).locator("code").first(), planData.scope_sha256);
      const expectedApproval = `核定 ${planData.approval.at} · ${planData.approval.actor_id} · ${planData.approval.note}`;
      await textEq(ctx, "uc20_scope_approved", ctx.page.locator("#main p").filter({ hasText: /^核定 / }).first(), expectedApproval);
      const scopeId = planData.scopes[0].aggregate_id;
      await textIncludes(ctx, "uc20_scope_target", ctx.page.locator("#main ul li").filter({ hasText: scopeId }).first(), scopeId);
      const sampleId = planData.samples[0].id;
      const sampleDetails = ctx.page.locator(`#audit-sample-${sampleId}`);
      await sampleDetails.locator("summary").click();
      ctx.interact("click", "展開範圍內樣本", sampleId);
      const snapshot = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}/samples/${sampleId}/evidence`,
        () => sampleDetails.getByRole("button", { name: "唯讀查看原始證據" }).click(),
      );
      ctx.interact("click", "唯讀查看樣本原始證據", sampleId);
      await waitNotLoading(ctx.page);
      assert.ok(scopeKeys.has(`${snapshot?.aggregate_type}:${snapshot?.aggregate_id}`), `UC-20.entry snapshot ${snapshot?.aggregate_id} outside approved scope`);
      const sampleSourceDd = await readDlValue(sampleDetails, "原始主體／動作");
      ctx.check("uc20_sample_in_scope", sampleSourceDd.includes(scopeId), `includes ${scopeId}`, sampleSourceDd, "dom");
      await ctx.ensureVisibleInViewport(sampleDetails, "核定範圍樣本證據", "center");
      await ctx.after();
      ctx.item.original_ids = {
        audit_plan_id: planId,
        scope_sha256: planData.scope_sha256,
        scope_aggregate_id: scopeId,
        approval_actor_id: planData.approval.actor_id,
        approval_at: planData.approval.at,
        approval_note: planData.approval.note,
        sample_id: sampleId,
        version: planData?.version,
      };
      break;
    }
    case "UC-20.normal": {
      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "選取稽核計畫");
      await waitNotLoading(ctx.page);
      const sampleSummary = ctx.page.locator("details[id^='audit-sample-'] summary").first();
      await sampleSummary.click();
      ctx.interact("click", "展開樣本");
      await ctx.page.getByRole("button", { name: "唯讀查看原始證據" }).first().click();
      ctx.interact("click", "唯讀查看原始證據");
      await waitNotLoading(ctx.page);
      const packSha = planData?.evidence_pack?.sha256 ?? null;
      assert.ok(HEX64.test(String(packSha || "")), `UC-20.normal missing 64-hex evidence_pack sha256: ${String(packSha)}`);
      await textIncludes(ctx, "uc20_evidence_pack_sha", ctx.page.locator("#main"), packSha);

      let latestVersion;
      let afterWorkpaperVersion = null;
      const wpForm = ctx.page.locator("form.audit-form").filter({ has: ctx.page.getByRole("button", { name: "新增底稿" }) }).first();
      if (await wpForm.count() > 0) {
        await wpForm.locator("input[name='title']").fill("UX4 合成查核底稿");
        await wpForm.locator("textarea[name='procedure']").fill("核對封存證據雜湊與原始事件");
        await wpForm.locator("textarea[name='conclusion']").fill("發現一項待改善之流程控管缺失");
        const sampleSelect = wpForm.locator("select[name='sample']");
        const sampleVals = await sampleSelect.locator("option").evaluateAll(opts => opts.map(o => o.value));
        await sampleSelect.selectOption(sampleVals);
        const savedWp = await waitApiPostWithEtag(ctx, `/api/v1/audit/plans/${planId}/workpapers`, () =>
          wpForm.getByRole("button", { name: "新增底稿" }).click(),
          201,
        );
        ctx.interact("click", "新增底稿");
        await waitNotLoading(ctx.page);
        afterWorkpaperVersion = savedWp.etagVersion ?? savedWp.body?.version ?? null;
        latestVersion = afterWorkpaperVersion;
      }

      const findForm = ctx.page.locator("form.audit-form").filter({ has: ctx.page.getByRole("button", { name: "指派分級缺失" }) }).first();
      let findingId = null;
      if (await findForm.count() > 0) {
        const dueUtc = new Date(Date.now() + 7 * 86400_000).toISOString().slice(0, 10);
        await findForm.locator("input[name='title']").fill("UX4 合成缺失項目");
        await findForm.locator("textarea[name='description']").fill("請補齊獨立核對憑證並回覆改善說明");
        await findForm.locator("select[name='severity']").selectOption("medium");
        await findForm.locator("input[name='due']").fill(dueUtc);
        const ownerSelect = findForm.locator("select[name='owner']");
        const finOwnerOpt = ownerSelect.locator("option").filter({ hasText: "財會" }).first();
        const ownerVal = (await finOwnerOpt.count()) > 0
          ? await finOwnerOpt.getAttribute("value")
          : await ownerSelect.locator("option").first().getAttribute("value");
        await ownerSelect.selectOption(ownerVal);
        const savedFinding = await waitApiPostWithEtag(ctx, `/api/v1/audit/plans/${planId}/findings`, () =>
          findForm.getByRole("button", { name: "指派分級缺失" }).click(),
          201,
        );
        ctx.interact("click", "指派分級缺失");
        await waitNotLoading(ctx.page);
        latestVersion = savedFinding.etagVersion ?? savedFinding.body.version;
        findingId = savedFinding.body?.findings?.at(-1)?.id ?? null;
      }
      await ctx.after();
      ctx.runState.auditFindingId = findingId;
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: findingId,
        evidence_pack_sha256: planData?.evidence_pack?.sha256 ?? null,
        before_version: planData?.version ?? null,
        after_workpaper_version: afterWorkpaperVersion,
        version: latestVersion,
      };
      break;
    }
    case "UC-20.exception": {
      const ws = await observeJson(ctx, "/api/v1/audit/workspace", () => ctx.visit("audit-finance-owner", "/audit/evidence"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      same(ctx, "uc20_owner_cannot_close_finding", await ctx.page.getByRole("button", { name: "提交獨立複查" }).count(), 0, "dom");
      const assignDetails = ctx.page.locator("section[aria-label='我的缺失改善'] details").first();
      if (await assignDetails.count() === 0) {
        await ctx.after();
        ctx.setNotRun("受查責任人尚無已指派缺失可供驗證提交改善（需先執行 UC-20.normal）", ["已指派給財會改善責任人之缺失"]);
        break;
      }
      const beforeVer = ws?.assignments?.[0]?.version ?? null;
      await assignDetails.locator("summary").click();
      ctx.interact("click", "展開我的缺失改善");
      await assignDetails.locator("textarea[name='summary']").fill("首次提交改善說明");
      await assignDetails.locator("textarea[name='evidence']").fill("合成首次改善證據 v1");
      const savedRem = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/remediation$`), () =>
        assignDetails.getByRole("button", { name: /提交改善證據|重新提送補正/ }).click(),
        200,
      );
      ctx.interact("click", "提交改善證據");
      await waitNotLoading(ctx.page);
      await waitTextInMain(ctx, "uc20_remediation_submitted", "已提交改善證據");
      await ctx.after();
      const fid = savedRem.body?.finding?.id ?? ctx.runState.auditFindingId ?? ws?.assignments?.[0]?.id ?? null;
      ctx.runState.auditFindingId = fid;
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: fid,
        before_version: beforeVer,
        version: savedRem.etagVersion ?? savedRem.body?.finding?.version ?? null,
      };
      break;
    }
    case "UC-20.return": {
      await ctx.visit("audit-reviewer", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await ctx.before();
      await openAuditPlansTab(ctx);
      const planBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await planBtn.waitFor({ state: "visible" });
      const planData = await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => planBtn.click(),
      );
      ctx.interact("click", "開啟稽核計畫進行獨立複查");
      await waitNotLoading(ctx.page);
      const submittedDetails = ctx.page.locator("details[id^='audit-finding-']").filter({
        has: ctx.page.locator("button", { hasText: "提交獨立複查" }),
      }).first();
      if (await submittedDetails.count() === 0) {
        await ctx.after();
        ctx.setNotRun(
          "本輪稽核計畫未有已提交待退回之缺失改善（需先執行 UC-20.normal 與 UC-20.exception）",
          ["已指派並提交改善證據之缺失"],
        );
        break;
      }
      await submittedDetails.locator("summary").click();
      ctx.interact("click", "展開待複查缺失");
      await submittedDetails.locator("select[name='decision']").selectOption("return");
      await submittedDetails.locator("textarea[name='note']").fill("uc20_independent_return");
      const returned = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/review$`), () =>
        submittedDetails.getByRole("button", { name: "提交獨立複查" }).click(),
        200,
      );
      ctx.interact("click", "退回缺失改善");
      await waitNotLoading(ctx.page);
      await textEq(ctx, "uc20_finding_returned", ctx.page.locator("#main").getByText("UX4 合成缺失項目 · 中 · 退回補正", { exact: true }).first(), "UX4 合成缺失項目 · 中 · 退回補正");
      const fid = ctx.runState.auditFindingId ?? returned.body?.findings?.at(-1)?.id ?? planData?.findings?.at(-1)?.id ?? null;
      const findingDetails = fid
        ? ctx.page.locator(`#audit-finding-${fid}`)
        : ctx.page.locator("details[id^='audit-finding-']").filter({ hasText: "UX4 合成缺失項目" }).first();
      await findingDetails.waitFor({ state: "visible" });
      if (!(await findingDetails.evaluate(el => el.open))) {
        await findingDetails.locator("summary").click();
      }
      await textEq(ctx, "uc20_finding_owner", findingDetails.locator("p").filter({ hasText: /^責任人 / }).first(), "責任人 財會改善責任人");
      await ctx.ensureVisibleInViewport(findingDetails, "缺失責任人", "center");
      await ctx.after();
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: fid,
        before_version: planData?.version ?? null,
        version: returned.etagVersion ?? returned.body?.version ?? null,
      };
      break;
    }
    case "UC-20.recovered": {
      const ws = await observeJson(ctx, "/api/v1/audit/workspace", () => ctx.visit("audit-finance-owner", "/audit/evidence"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      const returnedAssign = ctx.page.locator("section[aria-label='我的缺失改善'] details").filter({
        has: ctx.page.locator("button", { hasText: /重新提送補正|提交改善證據/ }),
      }).first();
      if (await returnedAssign.count() === 0) {
        await ctx.after();
        ctx.setNotRun(
          "本輪稽核計畫未有退回待重送之缺失改善（需先執行 UC-20.return）",
          ["退回補正待重新提送之缺失"],
        );
        break;
      }
      const beforeVer = ws?.assignments?.[0]?.version ?? null;
      await returnedAssign.locator("summary").click();
      ctx.interact("click", "展開退回缺失補正");
      await returnedAssign.locator("textarea[name='summary']").fill("依複查意見完成補正說明");
      await returnedAssign.locator("textarea[name='evidence']").fill("合成補正後改善證據 v2");
      const remRes = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/remediation$`), () =>
        returnedAssign.getByRole("button", { name: /重新提送補正|提交改善證據/ }).click(),
        200,
      );
      ctx.interact("click", "重新提送補正");
      await waitNotLoading(ctx.page);

      await ctx.visit("audit-reviewer", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const revPlanBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await revPlanBtn.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => revPlanBtn.click(),
      );
      await waitNotLoading(ctx.page);
      const reviewDetails = ctx.page.locator("details[id^='audit-finding-']").filter({
        has: ctx.page.locator("button", { hasText: "提交獨立複查" }),
      }).first();
      await reviewDetails.locator("summary").click();
      ctx.interact("click", "展開複查補正後缺失");
      await reviewDetails.locator("select[name='decision']").selectOption("close");
      await reviewDetails.locator("textarea[name='note']").fill("uc20_independent_close");
      const revRes = await waitApiPostWithEtag(ctx, new RegExp(`/api/v1/audit/plans/${planId}/findings/[^/]+/review$`), () =>
        reviewDetails.getByRole("button", { name: "提交獨立複查" }).click(),
        200,
      );
      ctx.interact("click", "確認獨立結案");
      await waitNotLoading(ctx.page);

      await ctx.visit("internal-auditor", "/audit/evidence");
      await waitNotLoading(ctx.page);
      await openAuditPlansTab(ctx);
      const leadPlanBtn = ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first();
      await leadPlanBtn.waitFor({ state: "visible" });
      await observeJson(
        ctx,
        `/api/v1/audit/plans/${planId}`,
        () => leadPlanBtn.click(),
      );
      await waitNotLoading(ctx.page);
      const reportForm = ctx.page.locator("form.audit-form").filter({ has: ctx.page.getByRole("button", { name: "留存董事會報告" }) }).first();
      await reportForm.locator("textarea[name='note']").fill("UX4 合成獨立複查結案後董事會查核報告");
      const finalRes = await waitApiPostWithEtag(ctx, `/api/v1/audit/plans/${planId}/reports`, () =>
        reportForm.getByRole("button", { name: "留存董事會報告" }).click(),
        201,
      );
      ctx.interact("click", "留存董事會報告");
      await waitNotLoading(ctx.page);
      const finalPlan = finalRes.body;
      const reportSha = finalPlan?.report?.report_sha256 ?? null;
      assert.ok(HEX64.test(String(reportSha || "")), `UC-20.recovered missing 64-hex report_sha256: ${String(reportSha)}`);
      await textEq(ctx, "uc20_finding_closed", ctx.page.locator("#main").getByText("UX4 合成缺失項目 · 中 · 已結案", { exact: true }).first(), "UX4 合成缺失項目 · 中 · 已結案");
      const planStatusLine = ctx.page.locator("#main .audit-workspace section.panel p").filter({ hasText: "制度狀態" }).first();
      const planStatusText = normalizeText(await planStatusLine.innerText());
      ctx.check(
        "uc20_plan_report_issued",
        planStatusText.includes("報告已留存") && !planStatusText.includes("證據已封存"),
        "includes 報告已留存",
        planStatusText,
        "dom",
      );
      await textEq(ctx, "uc20_board_report_sha", ctx.page.locator("#main p").filter({ hasText: "報告 SHA-256" }).locator("code").first(), reportSha);
      await ctx.after();
      ctx.item.original_ids = {
        audit_plan_id: planId,
        finding_id: remRes.body?.finding?.id ?? ctx.runState.auditFindingId ?? ws?.assignments?.[0]?.id ?? null,
        before_version: beforeVer,
        after_remediation_version: remRes.etagVersion ?? remRes.body?.finding?.version ?? null,
        after_review_version: revRes.etagVersion ?? revRes.body?.version ?? null,
        report_sha256: reportSha,
        evidence_pack_sha256: finalPlan?.evidence_pack?.sha256 ?? null,
        version: finalRes.etagVersion ?? finalPlan?.version ?? null,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-20 ID: ${ctx.item.id}`);
  }
}

async function recoveryMetric(ctx) {
  const expectedRefundId = ctx.records.finance.refund_id;
  const initial = await visitF21(ctx, "finance-operator", "/crm/funnel");
  await waitNotLoading(ctx.page);
  const { data: metricsData } = await applyKpiPeriod(ctx, initial, { captureBefore: false });
  const kpiRow = ctx.page.locator(".analytics > .analytics-table tbody tr").filter({ has: ctx.page.getByText("Unknown 未解時間", { exact: true }) }).first();
  await kpiRow.waitFor({ state: "visible" });
  const drillData = await observeJson(
    ctx,
    `${metricsPath}/unknown_resolution_time/records`,
    () => kpiRow.getByRole("button", { name: /查看.*來源/ }).click(),
  );
  ctx.interact("click", "下鑽 Unknown 未解時間 KPI 回執");
  const hasRefundSource = (Array.isArray(drillData?.records) ? drillData.records : []).some(
    rec => Array.isArray(rec?.sources) && rec.sources.some(s => s.module === "M14" && s.resource === "refund_unknown" && s.id === expectedRefundId),
  );
  assert.ok(hasRefundSource, `recoveryMetric missing M14 refund_unknown source for ${expectedRefundId}`);
  const drillPanel = ctx.page.locator(".analytics-drill");
  await textIncludes(ctx, "uc21_kpi_unknown_resolution_receipt", drillPanel, "Unknown 未解時間來源紀錄");
  await textIncludes(ctx, "uc21_kpi_refund_source_visible", drillPanel, `M14 refund_unknown ${expectedRefundId}`);
  await ctx.ensureVisibleInViewport(drillPanel, "Unknown 未解時間來源紀錄", "center");
  return { metricVersion: metricsData.metric_version, kpiRefundSourceId: expectedRefundId };
}

async function runUc21(ctx) {
  const { recovery, finance } = ctx.records;
  switch (ctx.item.id) {
    case "UC-21.entry": {
      const workList = await observeJson(ctx, "/api/v1/work-items", () => ctx.visit("delivery-operator", "/work"));
      await waitNotLoading(ctx.page);
      await ctx.before();
      assert.ok(
        Array.isArray(workList?.items)
          && workList.items.length > 0
          && workList.items.every(it => it.workspace === "發布與交付" && String(it.work_item_id || "").startsWith("delivery:")),
        "UC-21.entry delivery-operator must only see 發布與交付 delivery: work items",
      );
      same(ctx, "uc21_no_unauthorized_work_items", await ctx.page.locator(".work-item").filter({ hasNotText: "發布與交付" }).count(), 0, "dom");
      const filter = ctx.page.getByRole("combobox", { name: "顯示狀態" });
      await filter.selectOption("unknown_external_result");
      ctx.interact("select", "顯示狀態", "unknown_external_result");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc21_unknown_todo_visible", ctx.page.locator("#main"), "確認訊號交付結果");
      const unknownCard = ctx.page.locator(`[id="delivery:${recovery.unknown[0]}"]`);
      const delivList = await observeJson(ctx, "/api/v1/deliveries",
        () => unknownCard.getByRole("button", { name: "開啟工作" }).click());
      ctx.interact("click", "開啟未知交付工作");
      const record = delivList.items.find(row => row.id === recovery.unknown[0]);
      assert.equal(record?.state, "unknown");
      const selected = ctx.page.locator("main.m09-stack header.m09-panel").filter({ hasText: "重驅與收件對帳" });
      await textIncludes(ctx, "uc21_selected_delivery", selected, "交付 " + record.id);
      await textIncludes(ctx, "uc21_selected_unknown", selected, "目前狀態：unknown");
      await ctx.extra("delivery");
      ctx.expectHttpStatus("GET", "/api/v1/work-items", 403);
      await observeJson(ctx, "/api/v1/work-items", () => ctx.visit("member-a", "/work"), null, 403);
      await waitNotLoading(ctx.page);
      await textEq(ctx, "uc21_unauthorized_role_denied", ctx.page.locator("#main .worklist-state h3"), "沒有工作台權限");
      same(ctx, "uc21_unauthorized_zero_work_items", await ctx.page.locator(".work-item").count(), 0, "dom");
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: recovery.unknown[0],
        delivery_version: record.version,
      };
      break;
    }
    case "UC-21.normal": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const stateSelect = ctx.page.locator(".recovery-filters").getByLabel("結果");
      await stateSelect.selectOption("unknown");
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      ctx.interact("click", "搜尋未知項目");
      const btn = ctx.page.locator(`#recovery-delivery-${recovery.unknown[0]}`);
      const detailRes = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.unknown[0]}`, () => btn.click());
      ctx.interact("click", "開啟未知交付原件");
      await ctx.page.locator(".recovery-detail .recovery-facts").waitFor({ state: "visible" });
      same(ctx, "uc21_original_delivery_matches", await readDlValue(ctx.page.locator(".recovery-detail .recovery-facts"), "原物件 ID"), recovery.unknown[0]);
      await ctx.extra("delivery");
      const { metricVersion, kpiRefundSourceId } = await recoveryMetric(ctx);
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: recovery.unknown[0],
        recovery_version: detailRes.etagVersion ?? detailRes.body?.version ?? null,
        metric_version: metricVersion,
        kpi_refund_source_id: kpiRefundSourceId,
      };
      break;
    }
    case "UC-21.exception": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const stateSelect = ctx.page.locator(".recovery-filters").getByLabel("結果");
      await stateSelect.selectOption("unknown");
      await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click());
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.unknown[0]}`, () =>
        ctx.page.locator(`#recovery-delivery-${recovery.unknown[0]}`).click(),
      );
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      const acted = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.unknown[0]}/actions`, () =>
        detail.getByRole("button", { name: "查詢原始結果" }).click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "查詢原始結果");
      await waitNotLoading(ctx.page);
      await textIncludes(ctx, "uc21_still_unknown_not_failed", detail, "結果未知");
      await ctx.after();
      ctx.item.original_ids = {
        unknown_delivery: recovery.unknown[0],
        before_version: opened.etagVersion ?? opened.body?.version ?? null,
        recovery_version: acted.etagVersion ?? acted.body?.version ?? null,
      };
      break;
    }
    case "UC-21.return": {
      await ctx.visit("finance-checker", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const btn = ctx.page.locator(`#recovery-refund-${finance.pending}`);
      if (await btn.count() === 0) {
        await ctx.page.locator(".recovery-filters").getByRole("button", { name: "搜尋" }).click();
        await waitNotLoading(ctx.page);
      }
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${finance.pending}`, () => btn.click());
      ctx.interact("click", "檢視交接後之退款原件");
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      same(ctx, "uc21_refund_id_preserved", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), finance.pending);
      same(ctx, "uc21_handoff_role", await readDlValue(detail.locator(".recovery-facts"), "交接角色"), "財務覆核員", "dom");
      const timelineDetails = detail.locator("details").filter({
        has: ctx.page.locator("summary", { hasText: /^查詢與交接紀錄（[1-9]\d* 筆）$/ }),
      }).first();
      await timelineDetails.waitFor({ state: "visible" });
      await timelineDetails.locator("summary").click();
      ctx.interact("click", "展開查詢與交接紀錄");
      await textIncludes(ctx, "uc21_lookup_timeline_entry", timelineDetails.locator("ol li").filter({ hasText: "查原筆：" }).first(), "查原筆：");
      await textIncludes(ctx, "uc21_handoff_timeline_entry", timelineDetails.locator("ol li").filter({ hasText: "交接 財務覆核員" }).first(), "交接 財務覆核員");
      same(ctx, "uc21_return_no_resubmit", await detail.getByRole("button", { name: /向 PSP 送出|重新出款|重送/ }).count(), 0, "dom");
      await ctx.ensureVisibleInViewport(timelineDetails, "交接角色與紀錄", "center");
      await ctx.after();
      ctx.item.original_ids = {
        refund_id: finance.pending,
        recovery_version: opened.etagVersion ?? opened.body?.version ?? null,
      };
      break;
    }
    case "UC-21.recovered": {
      await ctx.visit("delivery-operator", "/operations/jobs");
      await waitNotLoading(ctx.page);
      await ctx.before();
      const filters = ctx.page.locator(".recovery-filters");

      // 1) Measure focus & dual-container scroll return on unknown queue
      await filters.getByLabel("結果").selectOption("unknown");
      await observeJson(ctx, "/api/v1/operations/recovery", () => filters.getByRole("button", { name: "搜尋" }).click());
      const scrollBtn = ctx.page.locator(".recovery-scroll tbody button.recovery-link").last();
      await scrollBtn.waitFor({ state: "visible" });
      await scrollBtn.scrollIntoViewIfNeeded();
      await scrollBtn.focus();
      const savedScroll = await ctx.page.evaluate(() => ({
        y: Math.round(window.scrollY),
        top: Math.round(document.querySelector(".recovery-scroll")?.scrollTop ?? 0),
      }));
      await scrollBtn.press("Enter");
      await ctx.page.locator(".recovery-detail").waitFor({ state: "visible" });
      await ctx.page.locator(".recovery-detail").getByRole("button", { name: "返回佇列" }).press("Enter");
      await ctx.page.locator(".recovery-detail").waitFor({ state: "detached" });
      const returnCheck = await scrollBtn.evaluate((el, saved) => ({
        sameRow: document.activeElement === el,
        focusVisible: el.matches(":focus-visible"),
        scrollOk: Math.abs(window.scrollY - saved.y) <= 2 && Math.abs((document.querySelector(".recovery-scroll")?.scrollTop ?? 0) - saved.top) <= 2,
      }), savedScroll);
      same(ctx, "uc21_return_same_row", returnCheck.sameRow, true, "dom");
      same(ctx, "uc21_return_focus_visible", returnCheck.focusVisible, true, "dom");
      same(ctx, "uc21_return_scroll_restored", returnCheck.scrollOk, true, "dom");

      // 2) Recover the recoverable delivery with exact If-Match
      await filters.getByLabel("結果").selectOption("");
      await filters.getByLabel("原物件／Correlation ID／Provider").fill(recovery.recoverable);
      ctx.interact("fill", "原物件查詢", recovery.recoverable);
      await Promise.all([
        ctx.page.waitForResponse(res =>
          res.request().method() === "GET"
          && new URL(res.url()).pathname === "/api/v1/operations/recovery"
          && new URL(res.url()).searchParams.get("q") === recovery.recoverable
          && res.status() === 200,
        ),
        filters.getByRole("button", { name: "搜尋" }).click(),
      ]);
      ctx.interact("click", "搜尋可恢復交付");
      const btn = ctx.page.locator(`#recovery-delivery-${recovery.recoverable}`);
      const opened = await observeJsonWithEtag(ctx, `/api/v1/operations/recovery/${recovery.recoverable}`, () => btn.click());
      const beforeVer = opened.etagVersion ?? opened.body?.version ?? null;
      ctx.interact("click", "開啟可恢復原交付");
      const detail = ctx.page.locator(".recovery-detail");
      await detail.locator(".recovery-facts").waitFor({ state: "visible" });
      same(ctx, "uc21_recoverable_original_id", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), recovery.recoverable);
      const queryBtn = detail.getByRole("button", { name: "查詢原始結果" }).first();
      await queryBtn.waitFor({ state: "visible" });
      const acted = await observeJsonWithEtag(
        ctx,
        `/api/v1/operations/recovery/${recovery.recoverable}/actions`,
        () => queryBtn.click(),
        null,
        200,
        "POST",
      );
      ctx.interact("click", "查詢原始結果（恢復）");
      await waitNotLoading(ctx.page);
      const detailText = normalizeText(await detail.innerText());
      ctx.check(
        "uc21_recoverable_succeeded_state",
        detailText.includes("已成功") || detailText.includes("供應商已回報成功"),
        "已成功 or 供應商已回報成功",
        detailText,
      );
      same(ctx, "uc21_recoverable_original_id_after", await readDlValue(detail.locator(".recovery-facts"), "原物件 ID"), recovery.recoverable);
      await Promise.all([
        ctx.page.waitForResponse(res => {
          const url = new URL(res.url());
          return res.request().method() === "GET"
            && url.pathname === "/api/v1/operations/recovery"
            && url.searchParams.get("q") === recovery.recoverable
            && url.searchParams.get("state") === "unknown"
            && res.status() === 200;
        }),
        filters.getByLabel("結果").selectOption("unknown"),
      ]);
      ctx.interact("select", "結果", "unknown");
      same(ctx, "uc21_absent_from_unknown_queue", await ctx.page.locator(`#recovery-delivery-${recovery.recoverable}`).count(), 0);

      // 3) Live permission check (current role denied)
      ctx.expectHttpStatus("GET", "/api/v1/operations/recovery", 403);
      await ctx.visit("member-a", "/operations/jobs");
      await waitNotLoading(ctx.page);
      same(ctx, "uc21_live_access_denied_zero_rows", await ctx.page.locator(".recovery-scroll tbody tr").count(), 0, "dom");

      // 4) KPI receipt drill on F21
      const { metricVersion, kpiRefundSourceId } = await recoveryMetric(ctx);
      await ctx.after();
      ctx.item.original_ids = {
        recoverable_delivery: recovery.recoverable,
        before_version: beforeVer,
        recovery_version: acted.etagVersion ?? acted.body?.version ?? null,
        metric_version: metricVersion,
        kpi_refund_source_id: kpiRefundSourceId,
      };
      break;
    }
    default:
      throw new Error(`Unhandled UC-21 ID: ${ctx.item.id}`);
  }
}

async function runFlowControl(ctx) {
  const { standard, finance, material, audit } = ctx.records;
  const fcFix = ctx.records.dev10?.flow_control_earned_refund?.available
    ? ctx.records.dev10.flow_control_earned_refund
    : null;
  const fcRefundId = fcFix?.refund_id ?? finance.refund_id;
  const fcJournalId = fcFix?.journal_id ?? finance.journal;
  const planId = resolveAuditPlanId(audit);
  await ctx.visit("finance-operator", "/finance/reconciliation");
  await waitNotLoading(ctx.page);
  await ctx.before();
  await ctx.page.getByLabel("原付款 ID").fill(standard.payment_id);
  await observeJson(
    ctx,
    `/api/v1/finance/payments/${standard.payment_id}/trace`,
    () => ctx.page.getByLabel("原付款 ID").locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
  );
  ctx.interact("click", "查詢原付款鏈", standard.payment_id);
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_payment", ctx.page.locator("#main"), standard.payment_id);

  await visitF21(ctx, "finance-operator", "/crm/funnel");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_economics", ctx.page.locator("#main"), "三條服務鏈的收入與成本");

  const impact = await observeJson(
    ctx,
    `/api/v1/finance/refunds/${fcRefundId}/impact`,
    () => ctx.visit("finance-operator", `/finance/refunds/${fcRefundId}`),
  );
  await waitNotLoading(ctx.page);
  // The refund page loads its commission rows with a second request.
  await ctx.page.locator("#main section[aria-label='退款與原獎金明細'] tbody tr").first().waitFor({ state: "visible" });
  await textIncludes(ctx, "flow_control_refund", ctx.page.locator("#main"), fcJournalId);

  await ctx.visit("finance-operator", "/commissions");
  await waitNotLoading(ctx.page);
  const refundLookup = ctx.page.getByLabel("已確認退款 ID");
  await refundLookup.fill(fcRefundId);
  const commTrace = await observeJson(
    ctx,
    `/api/v1/commissions/refunds/${fcRefundId}/trace`,
    () => refundLookup.locator("xpath=ancestor::form[1]").getByRole("button", { name: "查詢" }).click(),
  );
  ctx.interact("click", "查詢退款與原獎金批次", fcRefundId);
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_commission_trace", ctx.page.locator("#main"), "原獎金批次與退款調整");
  const ledger = ctx.page.locator("section[aria-label='退款與原獎金明細'] tbody tr");
  same(ctx, "flow_control_commission_row_count", await ledger.count(), commTrace.items.length, "dom");
  let assigned = 0;
  for (const row of commTrace.items) {
    if (!row.adjustment) continue;
    // The API proof stores the first assigned row. Still verify every other
    // displayed adjustment, without mixing observations across rows.
    const suffix = row.original_recipient_id == null ? "_unassigned" : (++assigned === 1 ? "" : "_" + assigned);
    const line = ledger.filter({ has: ctx.page.getByRole("link", { name: row.original_entry_id, exact: true }) });
    const cell = line.locator("td").first();
    await ctx.ensureVisibleInViewport(cell, "原獎金批次／明細");
    const actual = normalizeText(await cell.innerText());
    const matches = actual === row.original_run_id + " " + row.original_entry_id;
    ctx.check("flow_control_commission_reversal_visible" + suffix, matches, "includes " + row.original_entry_id, actual);
    ctx.check("flow_control_commission_run_visible" + suffix, matches, "includes " + row.original_run_id, actual);
    await textEq(ctx, "flow_control_commission_recipient_visible" + suffix, line.locator("td").nth(1), row.original_recipient_id ?? "—");
    await textEq(ctx, "flow_control_commission_reversal_amount_visible" + suffix, line.locator("td").nth(3),
      [row.adjustment.id, row.adjustment.state, row.adjustment.amount.amount + " " + row.adjustment.amount.currency].join(" · "));
  }

  await ctx.visit("aml-officer", "/aml/cases");
  await waitNotLoading(ctx.page);
  await ctx.page.getByLabel("案件、申請或原付款 ID").fill(ctx.records.aml.refer_last);
  const amlList = await observeJson(ctx, "/api/v1/aml/cases", () => ctx.page.getByRole("button", { name: "搜尋受限案件" }).click());
  ctx.interact("click", "搜尋受限 AML 案件", ctx.records.aml.refer_last);
  await waitNotLoading(ctx.page);
  const fcAmlCase = (amlList?.items || []).find(
    row => row.payment_id === ctx.records.aml.refer_last || row.original_payment_id === ctx.records.aml.refer_last,
  ) ?? (amlList?.items?.length === 1 ? amlList.items[0] : null);
  assert.ok(fcAmlCase?.id, `flow-control AML case not found for referred payment ${ctx.records.aml.refer_last}`);
  await textIncludes(ctx, "flow_control_aml_case", ctx.page.locator("#main"), fcAmlCase.id);

  await ctx.visit("sales", "/aml/cases");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_sales_neutral_aml", ctx.page.locator("#main"), "申請檢核狀態");

  const matList = await observeJson(ctx, "/api/v1/compliance/materials", () => ctx.visit("compliance-reviewer", "/compliance"));
  await waitNotLoading(ctx.page);
  const matBtn = ctx.page.locator("#main button").filter({ hasText: material }).first();
  if (await matBtn.count() > 0) {
    await matBtn.click();
    ctx.interact("click", "開啟法遵素材紀錄");
    await waitNotLoading(ctx.page);
  }
  await textIncludes(ctx, "flow_control_material_visible", ctx.page.locator("#main"), "v2");

  await ctx.visit("internal-auditor", "/audit/evidence");
  await waitNotLoading(ctx.page);
  await openAuditPlansTab(ctx);
  const planData = await observeJson(
    ctx,
    `/api/v1/audit/plans/${planId}`,
    () => ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first().click(),
  );
  ctx.interact("click", "選取稽核計畫與封包", planId);
  await waitNotLoading(ctx.page);
  const packSha = planData?.evidence_pack?.sha256 ?? null;
  if (HEX64.test(String(packSha || ""))) {
    await textIncludes(ctx, "flow_control_audit_pack_sha", ctx.page.locator("#main"), packSha);
  }
  await ctx.visit("audit-reviewer", "/audit/evidence");
  await waitNotLoading(ctx.page);
  await openAuditPlansTab(ctx);
  const revPlanData = await observeJson(
    ctx,
    `/api/v1/audit/plans/${planId}`,
    () => ctx.page.locator("#main .audit-workspace ul button[aria-pressed]").first().click(),
  );
  ctx.interact("click", "獨立複核員選取稽核封包", planId);
  await waitNotLoading(ctx.page);
  assert.equal(revPlanData?.evidence_pack?.sha256, packSha, "flow-control audit reviewer pack digest mismatch");
  if (HEX64.test(String(packSha || ""))) {
    await textIncludes(ctx, "flow_control_audit_independent_review", ctx.page.locator("#main"), packSha);
  }

  await ctx.visit("compliance-supervisor", "/admin/access");
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_people_visible", ctx.page.locator("#main"), "人員資格與權限");

  await observeJson(ctx, "/api/v1/operations/recovery", () => ctx.visit("finance-checker", "/operations/jobs"));
  await waitNotLoading(ctx.page);
  await textIncludes(ctx, "flow_control_recovery_visible", ctx.page.locator("#main"), "結果");

  const mat = (matList?.items || []).find(m => m.id === material);
  const fcCheck = verifyFlowControlCommissionAndAudit({
    commTrace, refundId: fcRefundId, planData, planId, impact, paymentId: standard.payment_id,
  });
  ctx.item.original_ids = {
    payment_id: standard.payment_id,
    refund_id: fcRefundId,
    refund_version: impact?.refund?.version,
    journal_id: fcJournalId,
    commission_entry_id: fcCheck.commissionEntryId ?? null,
    commission_run_id: fcCheck.commissionRunId ?? null,
    commission_recipient_id: fcCheck.commissionRecipientId ?? null,
    reversal_currency: fcCheck.reversalCurrency ?? null,
    recognition_id: fcCheck.recognitionId ?? null,
    adjustment_id: fcCheck.adjustmentId ?? null,
    reversal_amount: fcCheck.reversalAmount ?? null,
    commission_reversals: fcCheck.reversals ?? [],
    referred_payment_id: ctx.records.aml.refer_last,
    aml_case_id: fcAmlCase.id,
    material_id: material,
    material_version: mat?.version,
    audit_plan_id: planId,
    audit_plan_version: planData?.version,
    evidence_pack_sha256: fcCheck.evidencePackSha256 ?? packSha,
  };
  if (fcCheck.outcome === "failed") {
    throw new Error(`flow-control business check failed: ${fcCheck.reason}`);
  }
  if (fcCheck.outcome === "not_run") {
    await ctx.after();
    ctx.setNotRun(fcCheck.reason, fcCheck.prerequisites);
    return;
  }
  ctx.check("flow_control_data_commission_reversal", Number(fcCheck.reversalAmount) < 0, "< 0", Number(fcCheck.reversalAmount), "data");
  await ctx.after();
}

// ---------------------------------------------------------------------------
// Dispatch + session runner
// ---------------------------------------------------------------------------
/** Move the synthetic M10 clock of install_rule_clock forward one stage at a time, and always give it back. */
export async function withRuleClock(repoDir, collect) {
  const reached = [];
  try {
    return await collect(stage => {
      const marker = join(repoDir, `.x10-clock-${stage}`);
      writeFileSync(marker, stage, { flag: "wx" });
      reached.push(marker);
    });
  } finally {
    for (const marker of reached.reverse()) rmSync(marker);
  }
}

export async function withF17Hold(repoDir, collect) {
  const marker = join(repoDir, ".f17-model-hold");
  writeFileSync(marker, "F17", { flag: "wx" });
  try {
    return await collect();
  } finally {
    rmSync(marker);
  }
}

// An item that reads or continues the records written by an earlier item in the same run.
export const PREREQUISITES = Object.freeze({
  "UC-16.normal": ["UC-16.entry"], "UC-16.exception": ["UC-16.normal"], "UC-16.return": ["UC-16.exception"],
  "UC-21.return": ["UC-16.return"], F15: ["UC-16.normal"],
  "UC-17.normal": ["UC-17.entry"], "UC-17.exception": ["UC-17.normal"], "UC-17.return": ["UC-17.exception"],
  "UC-17.recovered": ["UC-17.return"], F16: ["UC-17.recovered"], X9: ["UC-17.recovered"],
  "UC-18.return": ["UC-18.entry"], "UC-18.exception": ["UC-18.return"], "UC-18.normal": ["UC-18.exception"],
  "UC-18.recovered": ["UC-18.normal"], F17: ["UC-18.recovered"],
  "UC-19.normal": ["UC-19.entry"], "UC-19.exception": ["UC-19.normal"], "UC-19.return": ["UC-19.exception"],
  "UC-19.recovered": ["UC-19.normal"],
  F19: ["UC-19.entry", "UC-19.exception", "UC-19.return", "UC-19.recovered"],
  "UC-20.normal": ["UC-20.entry"], "UC-20.exception": ["UC-20.normal"], "UC-20.return": ["UC-20.exception"],
  "UC-20.recovered": ["UC-20.return"], F18: ["UC-20.recovered"],
  "flow-control": ["UC-17.recovered", "UC-18.recovered", "UC-20.recovered"],
});

export async function dispatchItem(ctx) {
  const id = ctx.item.id;
  // Partial scopes run without the earlier items, so only a recorded result can block.
  const blocked = (PREREQUISITES[id] ?? []).filter(p => (ctx.itemStatuses?.[p] ?? "passed") !== "passed");
  if (blocked.length) {
    ctx.setNotRun(`前置案例未通過：${blocked.join("、")}`, blocked);
    return undefined;
  }
  if (id.startsWith("KPI-")) return runKpiMetric(ctx);
  if (id === "midnight") return runMidnight(ctx);
  if (id === "flow-model") return runFlowModel(ctx);
  if (id === "flow-standard") return runFlowStandard(ctx);
  if (id === "flow-private") return runFlowPrivate(ctx);
  if (id === "flow-sales") return runFlowSales(ctx);
  if (id === "flow-control") return runFlowControl(ctx);
  if (id === "F17") return withF17Hold(ctx.repoDir, () => runScreen(ctx));
  if (/^F\d\d$/.test(id)) return runScreen(ctx);
  if (/^X\d+$/.test(id)) return runCross(ctx);
  if (["forms", "handoff", "receipts", "keyboard"].includes(id)) return runInteraction(ctx);
  if (id.startsWith("UC-15.")) return runUc15(ctx);
  if (id.startsWith("UC-16.")) return runUc16(ctx);
  if (id.startsWith("UC-17.")) return runUc17(ctx);
  if (id.startsWith("UC-18.")) return runUc18(ctx);
  if (id.startsWith("UC-19.")) return runUc19(ctx);
  if (id.startsWith("UC-20.")) return runUc20(ctx);
  if (id.startsWith("UC-21.")) return runUc21(ctx);
  throw new Error(`No handler for item ID: ${id}`);
}

export async function runRemainingItems(session) {
  for (const id of session.selectedIds) {
    session.assertHealthy?.();
    await session.runItem(id, dispatchItem);
    session.assertHealthy?.();
  }
}

// All pages share a single guard. Keep the first failure even when aborting
// pending requests triggers additional page errors. Never log URLs or bodies.
export function browserGuard(origin) {
  let failure;
  let item;
  const bodies = new WeakMap();
  const stop = category => {
    const position = item
      ? `${item.id} after ${item.ui_interactions.length} interactions, ${item.assertions.length} checks`
      : "startup";
    failure ??= new Error(`browser unhealthy: ${category} at ${position}`);
  };
  const assertHealthy = () => {
    if (failure) throw failure;
  };
  return {
    assertHealthy,
    get failure() { return failure; },
    track(active) { item = active; },
    body(request) { return bodies.get(request); },
    checkOrigin(url) {
      if (new URL(url).origin !== origin) stop("off-origin");
      assertHealthy();
    },
    watch(page) {
      page.on("pageerror", err => {
        const kind = ["AbortError", "TypeError", "ReferenceError", "RangeError"].includes(err?.name)
          ? err.name : "other";
        stop("pageerror " + kind);
      });
      page.on("crash", () => stop("crash"));
    },
    async route(route) {
      let stage = "origin";
      try {
        assertHealthy();
        const url = new URL(route.request().url());
        assert.ok(url.origin === origin && !url.username && !url.password);
        stage = "fetch";
        const response = await route.fetch({ maxRedirects: 0 });
        assertHealthy();
        stage = "status " + response.status();
        assert.ok(response.status() < 300 || response.status() >= 400);
        // Read here: the browser drops a response body on the next navigation.
        stage = "body";
        if (url.pathname.startsWith("/api/")) bodies.set(route.request(), await response.body());
        stage = "fulfill";
        await route.fulfill({ response });
      } catch {
        stop("origin guard: " + stage);
        await route.abort().catch(() => {});
      }
    },
  };
}

export async function runRemainingSession(args) {
  const origin = args.origin;
  const output = resolve(args.output);
  const toolDir = resolve(args["tool-dir"]);
  const repoDir = resolve(args["repo-dir"]);
  const scope = args.scope;
  const candidateSha = args["candidate-sha"];
  const productSha = args["product-sha"];
  const runnerSha = args["runner-sha"];
  const runId = args["run-id"] || randomUUID();
  const uatPr = Number(args["uat-pr"]);
  const recordsSha256 = args["records-sha256"];

  assert.equal(process.platform, "win32", "Windows runner required");
  assert.equal(candidateSha, EXPECTED_TOOL_SHA, "tool SHA mismatch");
  assert.equal(productSha, EXPECTED_PRODUCT_SHA, "product SHA mismatch");
  assert.ok(HEX40.test(runnerSha), "invalid runner SHA");
  assert.ok(runnerSha !== candidateSha && runnerSha !== productSha, "runner SHA must differ from C and M");
  assert.ok(UUID_RE.test(runId), "invalid run_id");
  assert.equal(uatPr, EXPECTED_UAT_PR, "UAT PR mismatch");

  const selectedIds = selectExecutionPlan(scope, SCOPES, EXECUTION_ORDER);
  const { localOrigin, manualTarget, handoffs } = await import(
    pathToFileURL(join(toolDir, "browser.mjs")).href
  );
  localOrigin(origin);

  const records = JSON.parse(readFileSync(join(repoDir, "records.json"), "utf8"));
  const scenarios = JSON.parse(readFileSync(join(repoDir, "scenarios.json"), "utf8"));
  const guide = JSON.parse(readFileSync(join(repoDir, "instructions.json"), "utf8"));
  const handoffMap = handoffs(records);
  const { chromium } = createRequire(resolve(repoDir, "apps/admin/package.json"))("playwright");

  const evidence = {
    schema: SCHEMA,
    run_id: runId,
    origin,
    platform: process.platform,
    channel: "msedge",
    edge: null,
    viewport: [1440, 900],
    ready: null,
    product_sha: productSha,
    target: productSha,
    tool_sha: candidateSha,
    runner_sha: runnerSha,
    uat_pr: uatPr,
    scope,
    records_sha256: recordsSha256,
    outcome: "running",
    images: {},
    items: [],
  };
  const save = () => {
    const dest = join(output, "operations.json");
    writeFileSync(dest + ".tmp", JSON.stringify(evidence, null, 2));
    renameSync(dest + ".tmp", dest);
  };

  let browser;
  const uploadDir = mkdtempSync(join(tmpdir(), "ux4-rem-uploads-"));
  const runState = {};
  const guard = browserGuard(origin);
  let currentHttp = null;
  let currentExpectedHttp = null;
  const expectedKey = (method, path, status) => `${String(method).toUpperCase()} ${path} ${status}`;

  try {
    const readyRes = await fetch(`${origin}/health/ready`, {
      redirect: "manual",
      signal: AbortSignal.timeout(5000),
    });
    assert.equal(readyRes.status, 200);
    const { status, environment, provider_mode, loaded_modules } = await readyRes.json();
    assert.equal(status, "ready");
    evidence.ready = { environment, provider_mode, loaded_modules };
    assert.deepEqual(evidence.ready, { environment: "test", provider_mode: "synthetic", loaded_modules: 14 });

    browser = await chromium.launch({
      channel: "msedge",
      headless: false,
      args: ["--no-proxy-server"],
    });
    const attachOriginGuard = async targetContext => {
      await targetContext.route("**/*", guard.route);
      await targetContext.routeWebSocket("**/*", socket => socket.close());
    };
    const context = await browser.newContext({
      viewport: { width: 1440, height: 900 },
      locale: "zh-TW",
      serviceWorkers: "block",
      acceptDownloads: true,
    });
    await attachOriginGuard(context);
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    assert.match(await page.evaluate(() => navigator.userAgent), / Edg\/\d+/);
    await page.goto(`${origin}/health/ready`);
    evidence.edge = await page.evaluate(async () => {
      const hints = await navigator.userAgentData.getHighEntropyValues(["fullVersionList"]);
      return hints.fullVersionList?.find(entry => entry.brand === "Microsoft Edge")?.version;
    });
    assert.match(evidence.edge, /^\d+\.\d+\.\d+\.\d+$/);
    const attachPageListener = targetPage => {
      guard.watch(targetPage);
      targetPage.on("response", response => {
        if (!currentHttp) return;
        try {
          const url = new URL(response.url());
          if (url.origin === origin && url.pathname.startsWith("/api/")) {
            const method = response.request().method();
            const path = sanitizeHttpPath(response.url());
            const statusCode = response.status();
            const entry = { method, path, status: statusCode, sequence: currentHttp.length + 1 };
            const readback = projectResponse(path, statusCode, guard.body(response.request()));
            if (readback !== undefined) entry.response_body = readback;
            if (method === "GET" && /^\/api\/v1\/people\/staff\/[^/]+$/.test(path)) {
              entry.staff_etag = response.headers().etag;
            }
            const reqHeaders = response.request().headers();
            const authHeader = reqHeaders["authorization"] || "";
            const authRoleMatch = AUTH_SYNTHETIC_ROLE_RE.exec(authHeader);
            const observedRole = authRoleMatch?.[1];
            if (observedRole) entry.role = observedRole;
            if (WRITE_METHODS.has(method)) {
              const postData = response.request().postData();
              if (postData) {
                try {
                  entry.request_body = JSON.parse(postData);
                } catch {
                  entry.request_body = postData.slice(0, 2000);
                }
              }
              const ifMatch = reqHeaders["if-match"];
              if (ifMatch !== undefined) entry.if_match = ifMatch;
            }
            if (currentExpectedHttp?.has(expectedKey(method, path, statusCode))) entry.expected = true;
            currentHttp.push(entry);
          }
        } catch {
          // Ignore unparseable URLs.
        }
      });
    };
    attachPageListener(page);
    save();

    const captureScreenshot = async (filename, targetPage = page) => {
      guard.checkOrigin(targetPage.url());
      const png = await targetPage.screenshot({
        mask: [
          targetPage.locator('input[type="password"], input[autocomplete="one-time-code"]'),
          targetPage.getByLabel("資格憑證 ID"),
          targetPage.locator(".m07-panel dl, .m07-panel section, .recovery-detail small"),
          targetPage.locator(".recovery-facts dd:nth-of-type(n+3):nth-of-type(-n+6)"),
          targetPage.locator(".recovery-facts dd:nth-of-type(8), .recovery-facts dd:nth-of-type(9)"),
        ],
      });
      writeFileSync(join(output, filename), png, { flag: "wx" });
      const digest = sha256Hex(png);
      evidence.images[filename] = digest;
      console.log(`Captured ${filename} ${digest}`);
      return { file: filename, sha256: digest };
    };

    const visitOn = async (targetPage, role, hashPath) => {
      const dest = `${origin}/admin/?as=${encodeURIComponent(role)}#${hashPath}`;
      const isReload = targetPage.url() === dest;
      if (isReload) await targetPage.reload();
      else await targetPage.goto(dest);
      await targetPage.locator(".identity select").waitFor();
      assert.equal(await targetPage.locator(".identity select").inputValue(), role);
      return isReload ? "reload" : "goto";
    };

    const runItem = async (id, fn) => {
      const task = guide[id];
      assert.ok(task, `missing guide entry for ${id}`);
      let explicitlyNotRun = false;
      const expectedHttp = new Set();
      const item = {
        id,
        frame: task.frame,
        role: task.role,
        roles_used: [],
        action: task.action,
        expected: task.expected,
        start_ref: task.start_ref,
        start_value: resolveRef(records, task.start_ref),
        status: "running",
        ui_interactions: [],
        assertions: [],
        http_responses: [],
        original_ids: {},
        screenshots: { before: null, after: null, failure: null, extra: [] },
        not_run_reason: null,
        missing_prerequisites: [],
        first_failure_assertion: null,
        defect_classification: null,
        product_card: null,
        product_file: null,
        dev_fix_commit: null,
      };
      const ctx = {
        item,
        repoDir,
        page,
        context,
        browser,
        origin,
        uploadDir,
        runState,
        itemStatuses: Object.fromEntries(evidence.items.map(row => [row.id, row.status])),
        records,
        scenarios,
        task,
        handoffMap,
        matchAuth,
        ensureVisibleInViewport,
        assertInViewport,
        readDefinitionList,
        readStreamSha256,
        visitOn,
        attachPage: attachPageListener,
        async openIsolatedPage() {
          const isoContext = await browser.newContext({
            viewport: { width: 1440, height: 900 },
            locale: "zh-TW",
            serviceWorkers: "block",
            acceptDownloads: true,
          });
          await attachOriginGuard(isoContext);
          const isoPage = await isoContext.newPage();
          isoPage.setDefaultTimeout(15000);
          attachPageListener(isoPage);
          return { context: isoContext, page: isoPage };
        },
        target(param) {
          const resolved = manualTarget(task, records, param);
          assert.ok(resolved, `manualTarget returned null for ${id}`);
          return resolved;
        },
        handoff(name) {
          const resolved = handoffMap.get(name);
          assert.ok(resolved, `handoffs missing key ${name}`);
          return resolved;
        },
        async visit(role, hashPath, targetPage = page) {
          if (!item.roles_used.includes(role)) item.roles_used.push(role);
          return await visitOn(targetPage, role, hashPath);
        },
        interact(type, target, detail = undefined) {
          const step = { type, target };
          if (detail !== undefined) step.detail = detail;
          item.ui_interactions.push(step);
        },
        expectHttpStatus(method, path, expectedStatus) {
          const key = expectedKey(method, path, expectedStatus);
          expectedHttp.add(key);
          for (const resp of item.http_responses) {
            if (expectedKey(resp.method, resp.path, resp.status) === key) resp.expected = true;
          }
        },
        check(name, condition, expected, actual, kind = "dom") {
          const passed = Boolean(condition);
          item.assertions.push({ check: name, kind, passed, expected, actual });
          if (!passed) {
            throw new Error(`Assertion failed [${name}]: expected=${JSON.stringify(expected)} actual=${JSON.stringify(actual)}`);
          }
        },
        async before(targetPage = page) {
          item.screenshots.before = await captureScreenshot(`${id}-before.png`, targetPage);
        },
        async after(targetPage = page) {
          item.screenshots.after = await captureScreenshot(`${id}-after.png`, targetPage);
        },
        async extra(suffix, targetPage = page) {
          item.screenshots.extra.push(await captureScreenshot(`${id}-${suffix}.png`, targetPage));
        },
        setNotRun(reason, prerequisites) {
          explicitlyNotRun = true;
          item.status = "not_run";
          item.not_run_reason = reason;
          item.missing_prerequisites = prerequisites;
        },
      };

      currentHttp = item.http_responses;
      currentExpectedHttp = expectedHttp;
      guard.track(item);
      console.log(`=== START ${id} ===`);
      try {
        await fn(ctx);
        guard.assertHealthy();
        const finalized = finalizeItemOutcome(item, {
          explicitlyNotRun,
        });
        if (finalized.failed) {
          if (!item.screenshots.after && !item.screenshots.failure) {
            item.screenshots.failure = await captureScreenshot(`${id}-fail.png`).catch(() => null);
          }
          console.error(`=== FAILED ${id} (${item.defect_classification}): ${finalized.error} ===`);
        }
      } catch (error) {
        item.status = "failed";
        const err = guard.failure ?? error;
        const message = err instanceof Error ? err.message : String(err);
        item.first_failure_assertion = message;
        if (err instanceof ProductDefectError) {
          item.defect_classification = "product";
          item.product_card = err.productCard;
          item.product_file = err.productFile;
          item.dev_fix_commit = err.devFixCommit;
          item.assertions.push({
            check: "product_requirement",
            kind: "dom",
            passed: false,
            expected: err.expected ?? task.expected,
            actual: err.actual ?? message,
          });
        } else {
          item.defect_classification = "operation";
        }
        if (!item.screenshots.after && !item.screenshots.failure) {
          item.screenshots.failure = await captureScreenshot(`${id}-fail.png`).catch(() => null);
        }
        console.error(`=== FAILED ${id} (${item.defect_classification}): ${message} ===`);
      } finally {
        const cov = buildScreenStateCoverage(id, item.status, item.assertions);
        if (cov) item.screen_state_coverage = cov;
        currentHttp = null;
        currentExpectedHttp = null;
        evidence.items.push(item);
        save();
        console.log(`=== END ${id} -> ${item.status} ===`);
      }
    };

    await runRemainingItems({
      scope,
      selectedIds,
      records,
      scenarios,
      guide,
      handoffMap,
      manualTarget,
      page,
      context,
      origin,
      output,
      uploadDir,
      runItem,
      assertHealthy: guard.assertHealthy,
    });

    guard.assertHealthy();
    assert.ok(!page.isClosed(), "browser page closed");
    evidence.outcome = "finished";
  } catch (err) {
    evidence.outcome = "failed";
    console.error("Remaining operations runner aborted:", err instanceof Error ? err.message : String(err));
    throw err;
  } finally {
    rmSync(uploadDir, { recursive: true, force: true });
    try {
      save();
    } finally {
      await browser?.close();
    }
  }

  if (evidence.items.some(item => item.status === "failed")) {
    process.exitCode = 1;
  }
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  runRemainingSession(parseCliArgs(process.argv.slice(2))).catch(error => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
