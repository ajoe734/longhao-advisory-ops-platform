import { createContext, useLayoutEffect, useRef, useState } from "react";
import { useDraft } from "../../shell/drafts";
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
  returnTo?: { target: string; top: number };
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
  const [draft, saveDraft] = useDraft("analytics:" + entry);
  return { view, draft, saveDraft };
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

// Only the matching link in the fresh, authorized render receives this ref.
// Consume even a missing target once the layout settles, so a retry cannot revive it.
export function useSourceReturn(view: View, settled: boolean) {
  const [destination] = useState(view.returnTo);
  const link = useRef<HTMLAnchorElement>(null);
  const cancelled = useRef(false);
  useLayoutEffect(() => {
    if (view.returnTo === destination) view.returnTo = undefined;
    if (!destination || cancelled.current) return;
    if (document.activeElement !== document.body) {
      cancelled.current = true;
      return;
    }
    if (!settled) {
      const controller = new AbortController();
      const cancel = () => {
        cancelled.current = true;
        controller.abort();
      };
      const options = { signal: controller.signal, passive: true };
      for (const name of ["focusin", "pointerdown", "keydown", "wheel", "touchstart"]) {
        document.addEventListener(name, cancel, options);
      }
      window.addEventListener("scroll", cancel, options);
      return () => controller.abort();
    }
    cancelled.current = true;
    const anchor = link.current;
    if (!anchor) return;
    const details = anchor.closest("details");
    if (details) details.open = true;
    anchor.focus({ preventScroll: true });
    const height = (document.scrollingElement ?? document.documentElement).scrollHeight;
    const bottom = height ? Math.max(0, height - window.innerHeight) : destination.top;
    window.scrollTo({ top: Math.min(destination.top, bottom), behavior: "instant" });
  }, [destination, settled, view]);
  return { target: destination?.target, link };
}

export const SourceNavigation = createContext<{
  side: Side; view: View; restore: ReturnType<typeof useSourceReturn>;
} | null>(null);
