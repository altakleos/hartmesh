"use client";

import { MessageSquarePlus, XIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { Button } from "@/components/ui/button";
import { useSidebar } from "@/components/ui/sidebar";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";
import { useProductIdentity } from "@/core/product/context";
import { env } from "@/env";
import { cn } from "@/lib/utils";

export function WorkspaceHeader({ className }: { className?: string }) {
  const { t } = useI18n();
  const { isMobile, setOpenMobile } = useSidebar();
  const pathname = usePathname();
  const identity = useProductIdentity();
  const name = useProductName();
  const logo =
    identity?.mode === "configured" ? (
      <img
        src={identity.product.logo}
        alt=""
        className="size-6 shrink-0 rounded bg-white object-contain"
      />
    ) : null;
  return (
    <div className={cn("flex flex-col gap-2 pb-2", className)}>
      <div className="flex min-h-11 items-center gap-2">
        {logo}
        <div
          data-theme-heading=""
          className="min-w-0 flex-1 font-serif text-lg font-semibold [overflow-wrap:anywhere]"
        >
          {env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true" ? (
            <Link href="/">{name}</Link>
          ) : (
            name
          )}
        </div>
        {isMobile && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label={t.sidebar.closeMenu}
            onClick={() => setOpenMobile(false)}
          >
            <XIcon />
          </Button>
        )}
      </div>
      <Button className="w-full" asChild>
        <Link
          href="/workspace/chats/new"
          aria-current={
            pathname === "/workspace/chats/new" ? "page" : undefined
          }
        >
          <MessageSquarePlus />
          {t.sidebar.newChat}
        </Link>
      </Button>
    </div>
  );
}
