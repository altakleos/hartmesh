"use client";

import { usePathname } from "next/navigation";

import { useI18n } from "@/core/i18n/hooks";

export function WorkspaceSkipLink() {
  const { t } = useI18n();
  const pathname = usePathname();
  const hasComposer = /^\/workspace\/(?:agents\/[^/]+\/)?chats\/[^/]+\/?$/.test(
    pathname,
  );

  return (
    <a
      className="workspace-skip-link"
      href="#workspace-content"
      onClick={(event) => {
        const content = document.getElementById("workspace-content");
        if (!content) return;
        const composer = hasComposer
          ? content.querySelector<HTMLElement>(
              "[data-message-box]:not(:disabled, [aria-disabled=true])",
            )
          : null;
        event.preventDefault();
        (composer ?? content).focus();
      }}
    >
      {hasComposer ? t.workspace.skipToMessage : t.workspace.skipToContent}
    </a>
  );
}
