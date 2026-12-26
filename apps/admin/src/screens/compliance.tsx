import { useMemo, useState } from "react";
import { ComplianceApi } from "../features/compliance/api";
import { Materials } from "../features/compliance/Materials";
import { Policies } from "../features/compliance/Policies";
import "../features/compliance/compliance.css";
import type { ScreenProps } from "./common";

export function ComplianceScreen({ identity, fetcher }: ScreenProps) {
  const [view, setView] = useState<"materials" | "usage" | "policies">("materials");
  const api = useMemo(() => new ComplianceApi(fetcher), [fetcher]);
  return <div className="compliance-workspace">
    <nav aria-label="法遵工作區">
      <button type="button" aria-pressed={view === "materials"} onClick={() => setView("materials")}>廣告與活動素材</button>
      <button type="button" aria-pressed={view === "usage"} onClick={() => setView("usage")}>實際使用與撤回</button>
      <button type="button" aria-pressed={view === "policies"} onClick={() => setView("policies")}>制度版本</button>
    </nav>
    {view !== "policies" && <Materials api={api} usageFirst={view === "usage"} canCreate={identity?.roles.includes("marketing") ?? false} />}
    {view === "policies" && <Policies api={api} actorId={identity?.actor_id} />}
  </div>;
}
