// An address opened directly has no local step to consume.
export function enterFileView(
  url: URL,
  key: "thread" | "file",
  open: boolean,
  replace = false,
) {
  if (open) {
    if (replace || new URL(location.href).searchParams.has(key))
      history.replaceState({ synthView: history.state?.synthView }, "", url);
    else history.pushState({ synthView: key }, "", url);
  } else if (history.state?.synthView === key) {
    history.back();
    return false;
  } else history.replaceState({}, "", url);
  return true;
}

// Below the docking breakpoint the file covers the workspace. Leave the
// dialog portal outside this subtree available for menus and confirmations.
export function coverWorkspace(panel: HTMLDivElement | null) {
  if (!panel) return;
  const narrow = window.matchMedia("(max-width: 1023.98px)");
  const covered = new Set<HTMLElement>();
  function restore() {
    for (const node of covered) node.inert = false;
    covered.clear();
  }
  function update() {
    restore();
    if (!narrow.matches) return;
    for (
      let node: HTMLElement | null = panel;
      node?.parentElement && node.parentElement !== document.body;
      node = node.parentElement
    ) {
      for (const sibling of node.parentElement.children) {
        if (
          sibling === node ||
          !(sibling instanceof HTMLElement) ||
          sibling.inert
        )
          continue;
        sibling.inert = true;
        covered.add(sibling);
      }
    }
  }
  update();
  narrow.addEventListener("change", update);
  return () => {
    narrow.removeEventListener("change", update);
    restore();
  };
}
