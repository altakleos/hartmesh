"use client";

import { useEffect } from "react";

export function NativeSelectionFocus() {
  useEffect(() => {
    const root = document.documentElement;
    const keyboardFocus = (event: KeyboardEvent) => {
      if (event.metaKey || event.altKey || event.ctrlKey) {
        return;
      }
      root.setAttribute("data-keyboard-focus", "");
    };
    const pointerFocus = () => root.removeAttribute("data-keyboard-focus");
    // Capture before native input behavior or a dialog's focus management.
    document.addEventListener("keydown", keyboardFocus, true);
    document.addEventListener("pointerdown", pointerFocus, true);
    return () => {
      document.removeEventListener("keydown", keyboardFocus, true);
      document.removeEventListener("pointerdown", pointerFocus, true);
      pointerFocus();
    };
  }, []);

  return null;
}
