"use client";

import { usePathname } from "next/navigation";

import { useI18n } from "@/core/i18n/hooks";

export function findWorkspaceMessageBox(content: HTMLElement) {
  return content.querySelector<HTMLElement>(
    "[data-message-box]:not(:disabled, [aria-disabled=true])",
  );
}

export function workspaceHasComposer(pathname: string) {
  return /^\/workspace\/(?:agents\/[^/]+\/)?chats\/[^/]+\/?$/.test(pathname);
}

export function focusWorkspaceSkipDestination(pathname: string) {
  const content = document.getElementById("workspace-content");
  if (!content) return false;
  const composer = workspaceHasComposer(pathname)
    ? findWorkspaceMessageBox(content)
    : null;
  (composer ?? content).focus();
  return true;
}

export function WorkspaceSkipLink() {
  const { t } = useI18n();
  const pathname = usePathname();

  return (
    <a
      className="workspace-skip-link"
      href="#workspace-content"
      onClick={(event) => {
        if (focusWorkspaceSkipDestination(pathname)) event.preventDefault();
      }}
    >
      {workspaceHasComposer(pathname)
        ? t.workspace.skipToMessage
        : t.workspace.skipToContent}
    </a>
  );
}
