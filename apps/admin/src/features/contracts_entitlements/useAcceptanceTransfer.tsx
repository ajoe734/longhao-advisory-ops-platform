import { useState } from "react";
import { scopeOf } from "./acceptanceCommand";
import { FetchM02Api, M02ApiError, type Versioned } from "./api";
import { clearReservation, reserve, useReservation } from "./commandReservation";
import { evidenceUuid } from "./renewalInstruction";
import type { AcceptanceReview, AcceptanceTransfer } from "./types";

type Marker = { id: string; version: number };
type Result = { scope: string; message: string; receipt?: AcceptanceTransfer };

function focusResult(node: HTMLParagraphElement | null) {
  if (node?.closest("dialog[open]")) node.focus();
}

export function useAcceptanceTransfer(api: FetchM02Api, operator: string, row: AcceptanceReview | null,
  check: (response: Versioned<AcceptanceReview>, id: string) => AcceptanceReview, reload: () => void) {
  const scope = operator && row ? scopeOf(row) + ":transfer:" + operator : null;
  const saved = useReservation(scope);
  const [result, setResult] = useState<Result>();
  const [checking, setChecking] = useState(false);
  if (!scope || !row) return undefined;

  const matches = (receipt: AcceptanceTransfer | null | undefined, marker: Marker)  : receipt is AcceptanceTransfer =>
    receipt?.application_id === row.id && receipt.application_version === marker.version
    && receipt.transferred_by === operator && receipt.transfer_id === marker.id && evidenceUuid.test(receipt.assignee_id);

  if (saved === "busy") return { status: <p role="status">轉派處理中，請勿重送。</p> };
  if (saved !== null) {
    let marker: Marker;
    try {
      marker = JSON.parse(saved);
      if (!evidenceUuid.test(marker.id) || !Number.isSafeInteger(marker.version)) throw new Error();
    } catch {
      return { status: <p role="alert">無法核對原轉派，請洽契約主管，勿重送。</p> };
    }
    const lookup = async () => {
      setChecking(true);
      try {
        const original = check(await api.getAcceptanceReview(row.id, marker.id), row.id);
        if (original.tenant_id !== row.tenant_id || original.customer_id !== row.customer_id
          || !matches(original.transfer, marker)) throw new Error();
        setResult({ scope, receipt: original.transfer, message: "" });
        clearReservation(scope);
      } catch {
        setResult({ scope, message: "尚無可核對的回執，請稍後再查。" });
      } finally { setChecking(false); }
    };
    return { status: <p tabIndex={-1} ref={focusResult} role="alert">轉派結果未知，勿重送。原版本 {marker.version} · 原操作 {marker.id}
      {result?.scope === scope && result.message}
      <button type="button" disabled={checking} onClick={lookup}>查詢原筆轉派</button></p> };
  }

  const current = result?.scope === scope ? result : undefined;
  const receipt = current?.receipt ?? row.transfer;
  if (receipt) return { status: <p key={receipt.transfer_id} tabIndex={-1} ref={focusResult} role="status">已轉派授權承接人 {receipt.assignee_id}（版本 {receipt.application_version}）
    · 轉派編號 {receipt.transfer_id}。轉派不代表公司承接。</p> };
  if (current?.message) return { status: <p tabIndex={-1} ref={focusResult} role="alert">{current.message}
    <button type="button" onClick={() => { setResult(undefined); reload(); }}>重載版本</button></p> };
  if (!row.customer_signature_id || row.contract_id || row.company_accepted_at
    || !["customer_signed", "due_diligence_pending", "review_in_progress"].includes(row.state)
    || row.decisions.some(item => item.decision === "reject" || item.decision === "accept")) {
    return { status: <p>目前申辦狀態無法轉派。</p> };
  }
  const send = async () => {
    const lock = reserve<Marker>(scope, "transfer_company_acceptance");
    if (!lock) return;
    const marker = { id: crypto.randomUUID(), version: row.version };
    try {
      lock.save(marker);
      const response = await api.transferAcceptance(row.id, row.version, marker.id, lock.key);
      if (!matches(response.value, marker)) return;
      setResult({ scope, receipt: response.value, message: "" });
      lock.save(null);
    } catch (failure) {
      const status = failure instanceof M02ApiError ? failure.problem.status : 0;
      if ([400, 401, 403, 404, 409, 412, 422, 428].includes(status)) {
        lock.save(null);
        setResult({ scope, message: status === 412 ? "申辦內容已改變，請重看新版再轉派。" : "轉派遭拒，請核對權限及案件狀態。" });
      }
    } finally { lock.finish(); }
  };
  return { send, status: <p>將由系統選派同租戶且未製作或核准本案條款的授權承接人。</p> };
}
