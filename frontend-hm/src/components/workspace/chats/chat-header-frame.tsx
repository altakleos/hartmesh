"use client";

import { MessageSquarePlus } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { SidebarTrigger, useSidebar } from "@/components/ui/sidebar";
import { useDocumentTitle } from "@/core/features";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";

export function ChatHeaderFrame({
  isMock,
  children,
}: {
  isMock?: boolean;
  children?: ReactNode;
}) {
  return (
    <header
      data-theme-part="bar"
      data-testid="conversation-header"
      className="z-40 flex h-14 w-full min-w-0 shrink-0 items-center gap-0.5 border-b px-1 sm:gap-2 sm:px-3"
    >
      {!isMock && <SidebarTrigger className="shrink-0" />}
      {children}
    </header>
  );
}

export function NewChatShortcut({ href }: { href: string }) {
  const { t } = useI18n();
  return (
    <Button variant="ghost" size="icon" asChild>
      <Link
        href={href}
        aria-label={t.sidebar.newChat}
        title={t.sidebar.newChat}
      >
        <MessageSquarePlus />
      </Link>
    </Button>
  );
}

export function NewChatHeader({ isMock }: { isMock: boolean }) {
  const { t } = useI18n();
  const productName = useProductName();
  const { isMobile, open: sidebarOpen } = useSidebar();
  useDocumentTitle(t.pages.newChat, productName);

  return (
    <ChatHeaderFrame isMock={isMock}>
      <div className="min-w-0 flex-1">
        <span
          data-theme-heading=""
          className="block truncate px-2 font-semibold"
        >
          {productName}
        </span>
      </div>
      {!isMock && (isMobile || !sidebarOpen) && (
        <NewChatShortcut href="/workspace/chats/new" />
      )}
    </ChatHeaderFrame>
  );
}
