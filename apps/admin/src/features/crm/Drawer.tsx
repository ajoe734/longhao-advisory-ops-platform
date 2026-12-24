import { useId, useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/** Modal side panel. The page behind stays mounted, so its filters, scroll and drafts are kept. */
export function Drawer({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const modal = dialog.current;
    if (!modal) return;
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const root = document.getElementById("root");
    const wasInert = root?.hasAttribute("inert");
    const scroll = document.documentElement.style;
    const overflow = scroll.overflow;
    modal.showModal();
    root?.setAttribute("inert", "");
    scroll.overflow = "hidden";
    close.current?.focus({ preventScroll: true });
    return () => {
      if (modal.open) modal.close();
      if (!wasInert) root?.removeAttribute("inert");
      scroll.overflow = overflow;
      trigger?.focus({ preventScroll: true });
    };
  }, []);
  return createPortal(<dialog ref={dialog} className="m10-drawer m10-stack" aria-labelledby={titleId} aria-modal="true"
    onClose={onClose} onCancel={(event) => { event.preventDefault(); onClose(); }}>
    <header><h3 id={titleId}>{title}</h3>
      <button type="button" ref={close} onClick={onClose}>關閉</button></header>
    {children}
  </dialog>, document.body);
}
