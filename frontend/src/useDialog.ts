import { useLayoutEffect, useRef } from "react";

/** Open on the title, or on the field the user explicitly chose to edit. */
export function useDialog() {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const opener = document.activeElement;
    const initial =
      dialog.querySelector<HTMLElement>("[data-dialog-initial]") ??
      dialog.querySelector<HTMLElement>("h2, h3");
    // Set the native target before showModal so the close button never briefly
    // becomes active or gets announced as the purpose of the dialog.
    if (initial) initial.autofocus = true;
    if (dialog.showModal) dialog.showModal();
    else dialog.open = true;
    if (initial && document.activeElement !== initial)
      initial.focus({ preventScroll: true });
    return () => {
      dialog.close?.();
      if (
        opener instanceof HTMLElement &&
        opener.isConnected &&
        document.activeElement !== opener
      )
        opener.focus({ preventScroll: true });
    };
  }, []);
  return ref;
}
