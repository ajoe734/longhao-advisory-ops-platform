import rawScreens from "./registry.json";

export type ModuleState = "loaded" | "missing" | "broken";

export interface ModuleStatus {
  module_id: string;
  slug: string;
  title: string;
  status: ModuleState;
  error_code: string | null;
}

export interface Readiness {
  status: "ready" | "degraded" | "not_ready";
  environment: string;
  provider_mode: "synthetic" | "configured";
  module_count: number;
  loaded_modules: number;
  missing_module_count: number;
  broken_module_count: number;
  release_gate_passed: boolean;
  modules?: ModuleStatus[];
}

export interface ScreenDefinition {
  id: string;
  moduleId: string;
  group: string;
  workspace?: string;
  path: string;
  title: string;
}

const workspaceById: Record<string, string> = {
  "UI-01": "customer",
  "UI-02": "customer",
  "UI-03": "customer",
  "UI-04": "customer",
  "UI-05": "customer",
  "UI-06": "customer",
  "UI-07": "customer",
  "UI-08": "customer",
  "UI-09": "aml",
  "UI-10": "aml",
  "UI-11": "research",
  "UI-12": "research",
  "UI-13": "research",
  "UI-14": "research",
  "UI-15": "research",
  "UI-16": "research",
  "UI-17": "delivery",
  "UI-18": "delivery",
  "UI-19": "crm",
  "UI-20": "crm",
  "UI-21": "analytics",
  "UI-22": "crm",
  "UI-23": "crm",
  "UI-24": "finance",
  "UI-25": "finance",
  "UI-26": "support",
  "UI-27": "support",
  "UI-28": "finance",
  "UI-29": "finance",
  "UI-30": "finance",
  "UI-31": "finance",
  "UI-32": "audit",
  "UI-33": "people",
  "UI-34": "operations",
  "UX4-02": "portfolio",
  "UX4-15": "finance",
  "UX4-17": "aml",
  "UX4-18": "finance",
};

export const screens = rawScreens.map(screen => ({
  ...screen, workspace: workspaceById[screen.id],
})) satisfies ScreenDefinition[];

const legacyScreens = screens.filter((screen) => /^UI-\d{2}$/.test(screen.id));
const uxV4Screens = screens.filter((screen) => screen.id.startsWith("UX4-"));
const supportedScreenCount = legacyScreens.length + uxV4Screens.length;

if (legacyScreens.length !== 34 || supportedScreenCount !== screens.length) {
  throw new Error("The shared UI registry must retain 34 UI-* screens and use UX4-* IDs for UX v4 additions.");
}
if (new Set(screens.map((screen) => screen.id)).size !== screens.length) {
  throw new Error("The shared UI registry cannot contain duplicate screen IDs.");
}
if (new Set(screens.map((screen) => screen.path)).size !== screens.length) {
  throw new Error("The shared UI registry cannot contain duplicate screen paths.");
}

export function currentPath(): string {
  const raw = window.location.hash.slice(1) || "/work";
  return raw.length > 1 ? raw.replace(/\/$/, "") : raw;
}

function routePattern(template: string): RegExp {
  const escaped = template
    .split("/")
    .map((part) => (part.startsWith(":") ? "[^/]+" : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))
    .join("/");
  return new RegExp(`^${escaped}$`);
}

export function matchScreen(path: string): ScreenDefinition | undefined {
  return screens.find((screen) => routePattern(screen.path).test(path));
}

export async function fetchReadiness(signal: AbortSignal): Promise<Readiness> {
  const response = await fetch("/health/ready", {headers: {Accept: "application/json"}, signal});
  const body = (await response.json()) as Readiness;
  if (!response.ok && response.status !== 503) {
    throw new Error("READINESS_REQUEST_FAILED");
  }
  return body;
}
