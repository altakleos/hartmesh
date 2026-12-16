import { paintTheme, type AppearanceRecord } from "./paint";
import { validRecord } from "./record";
import type { ThemeGround } from "./themes";

declare global {
  interface Window {
    appearance: ReturnType<typeof start>;
  }
}

// Compiled on the server and used both before hydration and after sign-in.
function start(paint: typeof paintTheme, valid: typeof validRecord) {
  const key = "appearance-record";
  function read(): AppearanceRecord | null {
    try {
      const stored = localStorage.getItem(key);
      if (stored === null) return null;
      const copy = JSON.parse(stored) as { v: number; record: unknown };
      if (copy.v === 1 && valid(copy.record)) return copy.record;
    } catch {
      /* Storage can be unavailable. */
    }
    try {
      localStorage.removeItem(key);
    } catch {
      /* No persistent copy. */
    }
    return null;
  }
  // Keep unthemed routes free of the extra stylesheet. A saved appearance
  // installs it from the head before first paint. Later reads wait for it.
  let sheet: Promise<void> | undefined;
  function styles() {
    return (sheet ??= new Promise<void>((resolve) => {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = "/appearance.css";
      link.setAttribute("blocking", "render");
      link.onload = () => resolve();
      link.onerror = () => {
        sheet = undefined;
        link.remove();
        resolve();
      };
      document.head.append(link);
    }));
  }
  let choice: string | null = null;
  try {
    choice = localStorage.getItem("theme");
  } catch {
    /* Use the initial light appearance. */
  }
  let mode: ThemeGround =
    location.pathname === "/" ||
    choice === "dark" ||
    (choice === "system" && matchMedia("(prefers-color-scheme: dark)").matches)
      ? "dark"
      : "light";
  let record = read(),
    session = false;
  const root = document.documentElement;
  if (record) void styles();
  paint(root, record, mode);
  function show(
    next: AppearanceRecord | null,
    version = mode,
    authenticated = session,
  ) {
    if (version !== mode || JSON.stringify(record) !== JSON.stringify(next)) {
      if (next) void styles();
      record = next;
      mode = version;
      paint(root, record, mode, authenticated);
    } else if (
      session !== authenticated &&
      record &&
      Object.keys(record.faces).length
    ) {
      paint(root, record, mode, authenticated, true);
    }
    session = authenticated;
    return record;
  }
  return {
    valid,
    styles,
    read,
    show,
    get current() {
      return record;
    },
    save(next: AppearanceRecord | null) {
      try {
        if (next)
          localStorage.setItem(key, JSON.stringify({ v: 1, record: next }));
        else localStorage.removeItem(key);
      } catch {
        try {
          localStorage.removeItem(key);
        } catch {
          /* Keep using memory. */
        }
      }
    },
  };
}
export function initialAppearanceScript() {
  return (
    "window.appearance=(" +
    start.toString() +
    ")(" +
    paintTheme.toString() +
    "," +
    validRecord.toString() +
    ");"
  );
}
