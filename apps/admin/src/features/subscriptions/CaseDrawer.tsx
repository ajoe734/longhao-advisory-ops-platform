import { useId, useRef, useState, type ReactNode } from "react";
import "./styles.css";

/**
 * Modal drawer over the current case. Its content stays mounted while closed,
 * so an unsent draft and an unresolved command survive closing it.
 */
export function CaseDrawer({ open, title, children, available = true, lazy = false }: { lazy?: boolean; open: string; title: string; children: ReactNode; available?: boolean }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useId();
  const [opened, setOpened] = useState(false);
  return <>
    <button type="button" className="worklist-reload" aria-haspopup="dialog" disabled={!available}
      onClick={() => { setOpened(true); dialog.current?.showModal(); }}>{open}</button>
    <dialog ref={dialog} className="panel case-drawer" aria-labelledby={heading}>
      <header>
        <h2 id={heading}>{title}</h2>
        <button type="button" className="worklist-reload" onClick={() => dialog.current?.close()}>關閉</button>
      </header>
      {(!lazy || opened) && children}
    </dialog>
  </>;
}
