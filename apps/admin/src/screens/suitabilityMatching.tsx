import { useMemo, useState } from "react";
import { FetchM03Api, SuitabilityDetail, failedState } from "../features/kyc_suitability";
import type { SuitabilityAssessment, ViewState } from "../features/kyc_suitability/types";
import { MatchingScreen, positiveInteger, strings } from "../features/matching/MatchingScreen";
import { routeParam, useViewState } from "../shell/runtime";
import { ActionError, type ScreenProps } from "./common";

const uuid = /^[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}$/i;

export function SuitabilityMatchingScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  const api = useMemo(() => new FetchM03Api("/api/v1", fetcher), [fetcher]);
  const [error, setError] = useState<string | null>(null);
  // Both 360 and application history point to the immutable assessment. Resolve it once
  // under the active identity, before mounting either the detail or its matching controls.
  const [state, reload] = useViewState<ViewState<SuitabilityAssessment>>(async () => {
    if (!id) return { kind: "empty", message: "請由申請或既有深連結開啟適合度評估。" };
    try {
      const { value, etag } = await api.getSuitabilityAssessment(id);
      if (!uuid.test(id) || value.id !== id.toLowerCase() || !uuid.test(value.customer_id)
        || !positiveInteger(value.version) || etag !== `"${value.version}"`
        || !strings(value.conditions) || !strings(value.allowed_actions)) {
        throw new Error("INVALID_ASSESSMENT");
      }
      return { kind: "ready", value };
    } catch (failure) { return failedState<SuitabilityAssessment>(failure); }
  }, { kind: "loading" }, [api, id]);
  const assessment = state.kind === "ready" ? state.value : null;
  return <>
    <ActionError error={error} />
    <SuitabilityDetail state={state} onReload={reload}
      onReassess={() => setError("重新評估需要原申請的問卷與版本資料；請從申請審查流程重新發起。")} />
    {identity?.roles.includes("suitability_reviewer") && (!id || assessment) &&
      <MatchingScreen fetcher={fetcher} identity={identity} path={path} assessment={assessment} />}
  </>;
}
