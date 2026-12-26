import { useMemo, useState } from "react";
import { AuditApi } from "../features/audit/api";
import { AuditWorkbench } from "../features/audit/Workbench";
import type { ScreenProps } from "./common";
import { AuditEvidenceScreen } from "./operations";

// Frame 18 also works from the original M14 screen while the additive registry lands.
export function AuditPlanScreen({ fetcher }: ScreenProps) {
  const api = useMemo(() => new AuditApi(fetcher), [fetcher]);
  return <AuditWorkbench api={api} />;
}

export function AuditEvidenceWorkspace(props: ScreenProps) {
  const roles = props.identity?.roles ?? [];
  const inboxOnly = roles.includes("compliance_supervisor") && !roles.includes("internal_auditor");
  const openInbox = inboxOnly || roles.includes("control_remediation_owner");
  const [view, setView] = useState<"evidence" | "plans">(openInbox ? "plans" : "evidence");
  return <>
    <nav aria-label="內部稽核工作區">
      {!inboxOnly && <button type="button" aria-pressed={view === "evidence"} onClick={() => setView("evidence")}>原始稽核證據</button>}
      <button type="button" aria-pressed={view === "plans"} onClick={() => setView("plans")}>稽核計畫與改善</button>
    </nav>
    {!inboxOnly && view === "evidence" ? <AuditEvidenceScreen {...props} /> : <AuditPlanScreen {...props} />}
  </>;
}
