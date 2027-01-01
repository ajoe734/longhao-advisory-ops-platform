import { useState } from "react";
import { CaseList } from "../features/subscriptions/CaseList";
import { Checkout } from "../features/subscriptions/Checkout";
import { CaseDrawer } from "../features/subscriptions/CaseDrawer";
import { ProgressPanel } from "../features/subscriptions/ProgressPanel";
import { routeParam } from "../shell/runtime";
import { IdLookup, type ScreenProps } from "./common";
import { AcceptanceScreen, ApplicationScreen } from "./onboarding";

export function SubscriptionApplicationsScreen(props: ScreenProps) {
  const member = props.identity?.actor_type === "customer";
  const canReadCatalog = member || !props.identity || props.identity.roles.some(role =>
    ["contract_operator", "company_acceptor", "cms_operator", "sales"].includes(role));
  // Customer operations already work from the M01 application queue below.
  const canReadCases = !member && props.identity?.roles.some(role => ["contract_operator", "company_acceptor"].includes(role));
  return <>
    {canReadCases && <CaseList key={"cases:" + props.identity?.actor_id} fetcher={props.fetcher} search={props.search} />}
    {canReadCatalog && <Checkout key={props.identity?.actor_id} fetcher={props.fetcher} member={member} />}
    {member || (props.identity && !props.identity.roles.includes("cms_operator")) ? <IdLookup label="訂閱申辦 ID" base="/applications" /> : <ApplicationScreen {...props} />}
  </>;
}

export function SubscriptionApplicationScreen(props: ScreenProps) {
  const id = routeParam(props.path, props.template);
  const member = props.identity?.actor_type === "customer";
  const [decisions, setDecisions] = useState(0);
  return <>
    {id && <ProgressPanel key={id + ":" + props.identity?.actor_id} id={id} fetcher={props.fetcher} member={member}
      roles={props.identity?.roles} revision={decisions} canRecover={!member && !!props.identity?.roles.includes("contract_operator")} />}
    {!member && <CaseDrawer key={JSON.stringify([id, props.identity?.key, props.identity?.actor_id])}
      lazy={!props.identity?.roles.includes("company_acceptor")} open="處理公司承接決定" title="公司承接／退回／不承接決定">
      <AcceptanceScreen key={JSON.stringify(["acceptance", id, props.identity?.key, props.identity?.actor_id])} {...props}
        onDecided={() => setDecisions(count => count + 1)} />
    </CaseDrawer>}
  </>;
}
