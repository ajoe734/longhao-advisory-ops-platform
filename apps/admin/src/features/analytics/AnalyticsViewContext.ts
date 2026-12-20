import { createContext, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { currentPath } from "../../platform";
import { allCohorts, cohortView, readableGroups } from "./AnalyticsCohortFilter";
import type { Metrics, Query, Selection } from "./AnalyticsWorkbench";

export type Side = "analysis" | "baseline";
type Drill = { id: string; group?: string; offset: number };
export type View = {
  query: Query;
  filter: typeof allCohorts;
  analysis?: Drill;
  baseline?: Drill;
  focus?: string;
};

// App creates a new authorizedFetch on every identity transition, including A → B → A.
// Keep only navigation intent, never responses, credentials or authorization decisions.
const sessions = new WeakMap<typeof fetch, Map<string, View>>();

export function useEntry(fetcher: typeof fetch, initial: () => Query) {
  const [entry] = useState(() => currentPath().split("?")[0]!);
  const [view] = useState<View>(() => sessions.get(fetcher)?.get(entry) ?? {
    query: initial(), filter: allCohorts,
  });
  useLayoutEffect(() => {
    const entries = sessions.get(fetcher) ?? new Map<string, View>();
    entries.set(entry, view);
    sessions.set(fetcher, entries);
  }, [entry, fetcher, view]);
  return view;
}

export function restoreDrill(data: Metrics | undefined, drill: Drill | undefined, filter: View["filter"]): Selection | null {
  if (!data || !drill) return null;
  const metric = data.metrics.find(m => m.id === drill.id);
  const version = metric?.source_version?.trim();
  if (!metric?.can_drill || metric.state === "restricted" || !version || /^(TBD|unknown|N\/A)$/i.test(version)) return null;
  if (drill.group !== undefined) {
    const group = readableGroups(metric).find(g => g.key === drill.group);
    if (!group || !cohortView(filter, data).visible(metric, group)) return null;
  }
  return { metric, group: drill.group, offset: drill.offset };
}

// Consume the previous visit's target only on this return. Any new interaction
// cancels delayed focus, even if the newly focused control is later removed.
export function useReturnFocus(view: View) {
  const pending = useRef(view.focus);
  useLayoutEffect(() => {
    view.focus = undefined;
    const cancel = () => { pending.current = undefined; };
    if (document.activeElement !== document.body) cancel();
    document.addEventListener("focusin", cancel);
    document.addEventListener("pointerdown", cancel);
    return () => {
      document.removeEventListener("focusin", cancel);
      document.removeEventListener("pointerdown", cancel);
    };
  }, [view]);
  return pending;
}

export const SourceNavigation = createContext<{
  side: Side; view: View; pending: RefObject<string | undefined>;
} | null>(null);
