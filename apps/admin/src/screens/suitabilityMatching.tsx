import { useState } from "react";
import { SuitabilityDetail, failedState } from "../features/kyc_suitability";
import type { SuitabilityAssessment, ViewState } from "../features/kyc_suitability/types";
import { MatchingScreen, readAssessment } from "../features/matching/MatchingScreen";
import { routeParam, useViewState } from "../shell/runtime";
import { ActionError, type ScreenProps } from "./common";

function AssessmentDetail({ state, reload }: { state: ViewState<SuitabilityAssessment>; reload: () => void }) {
  const [error, setError] = useState<string | null>(null);
  return <>
    <ActionError error={error} />
    <SuitabilityDetail state={state} onReload={reload}
      onReassess={() => setError("重新評估需要原申請的問卷與版本資料；請從申請審查流程重新發起。")} />
  </>;
}

export function SuitabilityMatchingScreen({ path, template, fetcher, identity }: ScreenProps) {
  const id = routeParam(path, template);
  const [state, reload] = useViewState<ViewState<SuitabilityAssessment>>(async () => {
    if (!id) return { kind: "empty", message: "請由申請或既有深連結開啟適合度評估。" };
    try {
      return { kind: "ready", value: await readAssessment(fetcher, id) };
    } catch (failure) { return failedState<SuitabilityAssessment>(failure); }
  }, { kind: "loading" }, [fetcher, id]);
  const assessment = state.kind === "ready" ? state.value : null;
  if (!identity?.roles.includes("suitability_reviewer") || (id && !assessment)) {
    return <AssessmentDetail state={state} reload={reload} />;
  }
  // Once a case is bound, the matching boundary owns visibility of its detail and errors.
  return <>
    {!id && <AssessmentDetail state={state} reload={reload} />}
    <MatchingScreen fetcher={fetcher} identity={identity} path={path} assessment={assessment}
      renderDetail={value => <AssessmentDetail state={{ kind: "ready", value }} reload={reload} />} />
  </>;
}
