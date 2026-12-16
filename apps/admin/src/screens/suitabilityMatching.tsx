import { MatchingScreen } from "../features/matching/MatchingScreen";
import { SuitabilityScreen } from "./onboarding";
import type { ScreenProps } from "./common";

export function SuitabilityMatchingScreen(props: ScreenProps) {
  const canReview = props.identity?.roles.includes("suitability_reviewer");
  return <>
    <SuitabilityScreen {...props} />
    {canReview && <MatchingScreen fetcher={props.fetcher} identity={props.identity} />}
  </>;
}
