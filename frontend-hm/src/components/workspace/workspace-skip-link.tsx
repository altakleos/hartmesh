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
        if (!hasComposer) return;
        const composer = document.querySelector<HTMLElement>(
          "#workspace-content [data-message-box]:not(:disabled, [aria-disabled=true])",
        );
        if (composer) {
          event.preventDefault();
          composer.focus();
        }
      }}
    >
      {hasComposer ? t.workspace.skipToMessage : t.workspace.skipToContent}
    </a>
  );
}
