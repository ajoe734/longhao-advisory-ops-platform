import { useId, useLayoutEffect, useRef, useState } from "react";
import { StatePanel } from "../../shell/states";
import { FetchM07Api, M07ApiError } from "../report_signature/api";
import type { ReportVersion } from "../report_signature/types";
import { stateLabels } from "../research/view";
import type { DecisionReference, Workspace } from "./types";

type Evidence =
  | { kind: "loading" }
  | { kind: "ready"; version: ReportVersion }
  | { kind: "denied"; reference: string }
  | { kind: "failed"; title: string; reference: string };

// The shared client casts successful JSON to ReportVersion. Check the fields
// rendered here before a partial response can be presented as evidence.
function hasEvidence(version: ReportVersion) {
  const source = version.source_artifact_ref;
  return Number.isSafeInteger(version.version_number) && version.version_number > 0
    && typeof version.state === "string" && Object.hasOwn(stateLabels, version.state)
    && [version.report_id, version.source_candidate_id, version.report_content_sha256,
      source?.system, source?.kind, source?.external_id].every(field => typeof field === "string" && field.trim())
    && [source.version, source.checksum_sha256, version.bundle_manifest_sha256,
      version.signed_file_sha256, version.signature_id, version.signed_at]
      .every(field => field == null || typeof field === "string");
}

function matches(version: ReportVersion, row: DecisionReference, workspace: Workspace) {
  if (version?.id !== row.report_version_id) return false;
  const scope = version.decision_scope;
  // A shared report can originate from a model decision. A private scope
  // must never appear as shared evidence or under another portfolio.
  if (scope == null) return true;
  return row.research_kind === "shared" ? scope.portfolio_kind === "model"
    : scope.portfolio_kind === "member" && scope.portfolio_ref === workspace.member_portfolio_ref;
}

// Only an explicit action starts a read. A later action owns the entire
// workspace's evidence slot, even when both decisions cite the same version.
export function useReportEvidence(fetcher: typeof fetch, workspace: Workspace | null, onExpired: () => void) {
  const [selection, setSelection] = useState<{ row: DecisionReference; view: Evidence }>();
  const current = useRef<AbortController | null>(null);
  useLayoutEffect(() => {
    setSelection(undefined);
    return () => current.current?.abort();
  }, [fetcher, workspace]);

  function close() {
    current.current?.abort();
    setSelection(undefined);
  }

  async function read(row: DecisionReference) {
    if (!workspace || !row.report_version_id) return;
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    const { signal } = controller;
    setSelection({ row, view: { kind: "loading" } });
    // M07 parses JSON before throwing M07ApiError. Preserve the HTTP status
    // for empty or non-JSON refusals without changing the shared client.
    let status: number | undefined;
    let reference: string | null = null;
    const api = new FetchM07Api("/api/v1", async (input, init) => {
      const response = await fetcher(input, { ...init, signal });
      status = response.status;
      reference = response.headers.get("X-Correlation-Id");
      return response;
    });
    try {
      const { value } = await api.getReportVersion(row.report_version_id);
      if (signal.aborted) return;
      if (!matches(value, row, workspace)) {
        setSelection({ row, view: { kind: "failed", title: "報告版本與建議不符，已停止顯示", reference: reference ?? "版本不符" } });
        return;
      }
      if (!hasEvidence(value)) {
        setSelection({ row, view: { kind: "failed", title: "報告證據不完整", reference: reference ?? "未提供" } });
        return;
      }
      setSelection({ row, view: { kind: "ready", version: value } });
    } catch (error) {
      if (signal.aborted) return;
      if (status === 401) {
        close();
        onExpired();
        return;
      }
      const correlation = reference ?? (error instanceof M07ApiError ? error.problem.correlation_id : null);
      const ref = typeof correlation === "string" ? correlation : "未提供";
      setSelection({ row, view: status === 403 || status === 404
        ? { kind: "denied", reference: ref }
        : { kind: "failed", title: "報告證據讀取失敗", reference: ref } });
    }
  }

  return { selection, read, close };
}

export function ReportEvidencePanel({ row, evidence }: {
  row: DecisionReference; evidence: ReturnType<typeof useReportEvidence>;
}) {
  const panel = useId();
  if (!row.report_version_id || !row.research_kind) return <p>待研究關聯（S10.1 研究支持不足）</p>;
  const kind = row.research_kind === "shared" ? "共用研究" : "私人補充分析";
  const view = evidence.selection?.row === row ? evidence.selection.view : undefined;
  const read = () => void evidence.read(row);
  return <>
    <div className="member-actions">
      <span>{kind}（{row.research_kind === "shared" ? "可共用" : "僅本人與授權人員可見"}）</span>
      <button type="button" aria-expanded={!!view} aria-controls={view ? panel : undefined}
        aria-label={`${view ? "收合" : "查閱"}報告證據・${kind}・決策 ${row.decision_id}`}
        onClick={view ? evidence.close : read}>{view ? "收合報告證據" : "查閱報告證據"}</button>
    </div>
    {view && <section id={panel} aria-label={kind + "報告證據"}>
      {view.kind === "loading" && <StatePanel kind="loading" title="正在查閱原報告版本" />}
      {view.kind === "denied" && <StatePanel kind="denied" title="無法查閱此報告版本，請確認身分與授權範圍"
        reference={view.reference} />}
      {view.kind === "failed" && <StatePanel kind="failed" title={view.title} reference={view.reference} retry={read} />}
      {view.kind === "ready" && <ReportFields version={view.version} />}
    </section>}
  </>;
}

function ReportFields({ version }: { version: ReportVersion }) {
  const source = version.source_artifact_ref;
  return <>
    <p role="status">報告第 {version.version_number} 版・簽署狀態 {stateLabels[version.state]}</p>
    <dl className="member-fields">
      <div><dt>報告 ID</dt><dd>{version.report_id}</dd></div>
      <div><dt>報告版本 ID</dt><dd>{version.id}</dd></div>
      <div><dt>來源候選 ID</dt><dd>{version.source_candidate_id}</dd></div>
      <div><dt>來源原件</dt><dd>{source.system}・{source.kind}・{source.external_id}{source.version && "・" + source.version}</dd></div>
      {source.checksum_sha256 && <div><dt>來源 SHA-256</dt><dd>{source.checksum_sha256}</dd></div>}
      <div><dt>報告內容 SHA-256</dt><dd>{version.report_content_sha256}</dd></div>
      <div><dt>簽署包清單 SHA-256</dt><dd>{version.bundle_manifest_sha256 ?? "未提供"}</dd></div>
      <div><dt>簽章 ID</dt><dd>{version.signature_id ?? "未提供"}</dd></div>
      <div><dt>簽署時間</dt><dd>{version.signed_at ?? "未提供"}</dd></div>
      <div><dt>簽署檔 SHA-256</dt><dd>{version.signed_file_sha256 ?? "未提供"}</dd></div>
    </dl>
  </>;
}
