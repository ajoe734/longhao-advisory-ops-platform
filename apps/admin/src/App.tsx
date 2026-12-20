import { StatePanel } from "./shell/states";
import { Drafts } from "./shell/drafts";
import { useEffect, useMemo, useState } from "react";
import { currentPath, fetchReadiness, matchScreen, screens, type Readiness } from "./platform";
import { CandidateSession, createCandidateRegistry } from "./screens/candidateDecisions";
import { SCREENS } from "./screens";
import { authorizedFetch, fetchDevIdentities, storeIdentityKey, storedIdentityKey, type DevIdentity } from "./shell/runtime";
import { hasAmlRole, hasWorkListContext, ReturnToWorkListButton, Workbench, workspaceNavigation } from "./shell/workbench";
import "./styles.css";

type LoadState =
  | { kind: "loading" }
  | { kind: "loaded"; readiness: Readiness }
  | { kind: "error"; reference: string };

function useHashPath(): string {
  const [path, setPath] = useState(currentPath);
  useEffect(() => {
    const update = () => setPath(currentPath());
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  return path;
}

function useDevIdentity() {
  // undefined while resolving, null when identities are unavailable.
  const [identities, setIdentities] = useState<DevIdentity[] | null>();
  const [attempt, setAttempt] = useState(0);
  const retryIdentity = () => { setIdentities(undefined); setAttempt(n => n + 1); };
  // ?as=<identity key> selects an identity directly (shareable demo links); otherwise the stored one.
  const [selectedKey, setSelectedKey] = useState<string | null>(() => {
    const requested = new URLSearchParams(window.location.search).get("as");
    if (requested) storeIdentityKey(requested);
    return requested ?? storedIdentityKey();
  });
  useEffect(() => {
    const controller = new AbortController();
    fetchDevIdentities(controller.signal).then(rows => {
      if (controller.signal.aborted) return;
      const usable = rows?.length && rows.every(row =>
        typeof row?.key === "string" && row.key.trim() &&
        typeof row.authorization === "string" && row.authorization.trim() &&
        Array.isArray(row.roles)
      );
      setIdentities(usable ? rows : null);
    }).catch(() => {
      if (!controller.signal.aborted) setIdentities(null);
    });
    return () => controller.abort();
  }, [attempt]);
  const selected = identities?.find((row) => row.key === selectedKey) ?? identities?.find((row) => row.key === "platform-admin") ?? null;
  const choose = (key: string) => { storeIdentityKey(key); setSelectedKey(key); };
  return [identities, selected, choose, retryIdentity] as const;
}

function isWorkspaceMounted(path: string): boolean {
  const screen = matchScreen(path);
  return path === "/work" || Boolean(screen && SCREENS[screen.id]);
}

export function App() {
  const location = useHashPath();
  const [path = "/work", search] = location.split("?", 2);
  const [loadState, setLoadState] = useState<LoadState>({kind: "loading"});
  const [retry, setRetry] = useState(0);
  const [identities, identity, chooseIdentity, retryIdentity] = useDevIdentity();
  const [candidateSession] = useState(createCandidateRegistry);
  const drafts = useMemo(() => new Map<string, string>(), [identity]);
  const fetcher = useMemo(() => authorizedFetch(identity), [identity]);
  const selected = matchScreen(path);
  const canSeeAml = hasAmlRole(identity);
  const legacyScreens = useMemo(() => screens.filter((screen) => screen.moduleId !== "M04" || canSeeAml), [canSeeAml]);
  const groups = useMemo(() => [...new Set(legacyScreens.map((screen) => screen.group))], [legacyScreens]);
  const workspaces = useMemo(() => workspaceNavigation(identity, isWorkspaceMounted), [identity]);
  const isWorkHome = path === "/work";
  const canBrowseLegacyEntries = identity?.roles.includes("platform_admin") ?? false;

  useEffect(() => {
    const controller = new AbortController();
    fetchReadiness(controller.signal)
      .then((readiness) => setLoadState({kind: "loaded", readiness}))
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setLoadState({kind: "error", reference: error instanceof Error ? error.message : "UNKNOWN_ERROR"});
        }
      });
    return () => controller.abort();
  }, [retry]);

  const moduleStatus =
    selected?.moduleId === "SHARED" || loadState.kind !== "loaded"
      ? undefined
      : loadState.readiness.modules?.find((module) => module.module_id === selected?.moduleId);
  const ScreenView = selected ? SCREENS[selected.id] : undefined;
  const moduleReady = selected?.moduleId === "SHARED" || moduleStatus?.status === "loaded";

  return (
    <>
      <a className="skip-link" href="#main" onClick={(event) => {
        event.preventDefault();
        document.getElementById("main")?.focus();
      }}>跳到主要內容</a>
      <div className="app-shell">
        <header className="topbar">
          <div>
            <p className="eyebrow">Longhao advisory operations</p>
            <h1>龍好營運管理平台</h1>
          </div>
          <div className="topbar-tools">
            {identities && (
              <label className="identity">
                <span>目前身分（開發環境）</span>
                <select value={identity?.key ?? ""} onChange={(event) => chooseIdentity(event.target.value)}>
                  {!identity && <option value="" disabled>請選擇工作身分</option>}
                  {[...new Set(identities.map((row) => row.group))].map((group) => (
                    <optgroup key={group} label={group}>
                      {identities.filter((row) => row.group === group).map((row) => (
                        <option key={row.key} value={row.key}>{row.label}（{row.roles.join(", ")}）</option>
                      ))}
                    </optgroup>
                  ))}
                </select>
              </label>
            )}
            <div className={`status ${loadState.kind}`} role="status" aria-live="polite">
              {loadState.kind === "loading" && "正在檢查模組…"}
              {loadState.kind === "error" && `狀態服務失敗・${loadState.reference}`}
              {loadState.kind === "loaded" &&
                (loadState.readiness.status === "ready"
                  ? "14/14 模組已載入"
                  : `${loadState.readiness.loaded_modules}/14 已載入・${loadState.readiness.status === "degraded" ? "本機降級模式" : "平台未就緒"}`)}
            </div>
          </div>
        </header>
        <aside className="sidebar" aria-label="主要導覽">
          <nav>
            <section className="nav-group workspace-nav">
              <h2>工作區</h2>
              {workspaces.map((workspace) => (
                workspace.path ? (
                  <a data-frames={workspace.frames?.join(" ")} title={workspace.frames?.join("、")} href={`#${workspace.path}`} aria-current={workspace.path === path ? "page" : selected?.workspace === workspace.key ? "location" : undefined} key={workspace.key}>
                    {workspace.label}
                  </a>
                ) : (
                  <span className="workspace-unavailable" aria-disabled="true" title={workspace.unavailableReason} key={workspace.key}>
                    {workspace.label}（尚待掛載）
                  </span>
                )
              ))}
            </section>
            {canBrowseLegacyEntries && (
              <details className="legacy-nav">
                <summary>既有功能入口</summary>
                {groups.map((group) => (
                  <section className="nav-group" key={group}>
                    <h2>{group}</h2>
                    {legacyScreens.filter((screen) => screen.group === group).map((screen) => (
                      <a
                        href={`#${screen.path.replace(":id", "synthetic-id")}`}
                        aria-current={screen.id === selected?.id ? "page" : undefined}
                        key={screen.id}
                      >
                        {screen.title}
                      </a>
                    ))}
                  </section>
                ))}
              </details>
            )}
          </nav>
        </aside>
        <main id="main" tabIndex={-1}>
          <section className="page-heading">
            <p className="eyebrow">{isWorkHome ? "S00.1・角色工作清單" : selected?.id ?? "ROUTE-NOT-FOUND"}・{isWorkHome ? "跨模組" : selected?.moduleId ?? "共用"}</p>
            <h2>{isWorkHome ? "我的工作" : selected?.title ?? "找不到畫面"}</h2>
          </section>
          {!selected && !isWorkHome && (
            <section className="panel error" role="alert">
              <h3>畫面不存在</h3>
              <p>請從工作區選擇畫面，或使用仍可用的既有深連結。</p>
            </section>
          )}
          {(isWorkHome || selected) && (
            !identity ? (
              <div className="screen">
                {identities === undefined
                  ? <StatePanel kind="loading" title="正在確認工作身分" />
                  : <StatePanel kind="failed" title="無法確認工作身分" reference="IDENTITY_UNAVAILABLE" retry={retryIdentity} />}
              </div>
            ) : isWorkHome ? (
              <CandidateSession.Provider value={candidateSession(identity)}>
                <Workbench key={identity.key} fetcher={fetcher} identity={identity} />
              </CandidateSession.Provider>
            ) : (
              <>
                {selected && loadState.kind === "loading" && (
                  <StatePanel kind="loading" title="模組狀態" />
                )}
                {selected && loadState.kind === "error" && (
                  <StatePanel kind="failed" title="無法載入模組狀態" reference={loadState.reference}
                    retry={() => { setLoadState({kind: "loading"}); setRetry(n => n + 1); }} />
                )}
                {selected && loadState.kind === "loaded" && !moduleReady && (
                  <section className="panel">
                    <h3>模組狀態</h3>
                    {moduleStatus ? (
                      <>
                        <p><strong>{moduleStatus.module_id} {moduleStatus.title}</strong></p>
                        <span className={`badge ${moduleStatus.status}`}>{moduleStatus.status === "broken" ? "載入失敗" : "尚未整合"}</span>
                        {moduleStatus.error_code && <p>參考代碼：{moduleStatus.error_code}</p>}
                      </>
                    ) : (
                      <p>模組明細在此環境不公開；請由授權的營運狀態端點查詢。</p>
                    )}
                  </section>
                )}
                {selected && ScreenView && loadState.kind === "loaded" && moduleReady && (
                  <>
                    {hasWorkListContext(identity.key) && <ReturnToWorkListButton />}
                    <div className="screen" key={`${identity.key}:${location}`}>
                      <CandidateSession.Provider value={candidateSession(identity)}>
                        <Drafts.Provider value={drafts}><ScreenView path={path} search={search} template={selected.path} fetcher={fetcher} identity={identity} /></Drafts.Provider>
                      </CandidateSession.Provider>
                    </div>
                  </>
                )}
              </>
            )
          )}
          <section className="panel notice">
            <h3>安全執行模式</h3>
            <p>本機環境只使用合成資料與 local provider。未整合、空清單或 mock 回應都不代表通知、付款、簽章或正式發布已成功。</p>
          </section>
        </main>
      </div>
    </>
  );
}
