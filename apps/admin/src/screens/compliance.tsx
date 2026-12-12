import { useMemo, useState } from "react";
import { ComplianceApi } from "../features/compliance/api";
import { Materials } from "../features/compliance/Materials";
import { Policies } from "../features/compliance/Policies";
import "../features/compliance/compliance.css";
import type { ScreenProps } from "./common";
import { FunnelScreen } from "./operations";

// Keep the existing registry entry and funnel route. UC-18 uses the same
// operations workspace and gives reviewers a direct queue on role switch.
export function FunnelComplianceScreen(props: ScreenProps) {
  const { identity, fetcher } = props;
  const roles = identity?.roles ?? [];
  const canReadCompliance = roles.some((role) => ["marketing", "compliance_reviewer", "compliance_supervisor", "internal_auditor"].includes(role));
  const canReadFunnel = roles.some((role) => ["marketing", "sales", "sales_supervisor"].includes(role));
  const [view, setView] = useState<"materials" | "policies" | "funnel">(canReadCompliance ? "materials" : "funnel");
  const api = useMemo(() => new ComplianceApi(fetcher), [fetcher]);
  return <div className="compliance-workspace">
    <nav aria-label="漏斗與法遵工作區">
      {(canReadFunnel || !canReadCompliance) && <button type="button" aria-pressed={view === "funnel"} onClick={() => setView("funnel")}>漏斗分析</button>}
      <button type="button" aria-pressed={view === "materials"} onClick={() => setView("materials")}>廣告與活動素材</button>
      <button type="button" aria-pressed={view === "policies"} onClick={() => setView("policies")}>制度版本</button>
    </nav>
    {view === "funnel" && <FunnelScreen {...props} />}
    {view === "materials" && <Materials api={api} canCreate={roles.includes("marketing")} />}
    {view === "policies" && <Policies api={api} actorId={identity?.actor_id} />}
  </div>;
}
