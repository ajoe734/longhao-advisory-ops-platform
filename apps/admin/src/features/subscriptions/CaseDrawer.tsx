import { useId, useRef, type ReactNode } from "react";
import "./styles.css";

/**
 * Modal drawer over the current case. Its content stays mounted while closed,
 * so an unsent draft and an unresolved command survive closing it.
 */
export function CaseDrawer({ open, title, children }: { open: string; title: string; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  return <>
    <button type="button" className="worklist-reload" aria-haspopup="dialog"
      onClick={() => dialog.current?.showModal()}>{open}</button>
    <dialog ref={dialog} className="panel case-drawer" aria-labelledby={heading}>
      <header>
        <h2 id={heading}>{title}</h2>
        <button type="button" className="worklist-reload" onClick={() => dialog.current?.close()}>關閉</button>
      </header>
      {children}
    </dialog>
  </>;
}
