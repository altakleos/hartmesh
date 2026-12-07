"use client";
import { BellIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { SidebarMenuButton, SidebarMenuItem } from "@/components/ui/sidebar";
import { useAttention } from "@/core/attention/hooks";
import { useI18n } from "@/core/i18n/hooks";

export function AttentionNav({ enabled = true }: { enabled?: boolean }) {
  const query = useAttention("pending", 0, undefined, enabled);
  const { t } = useI18n();
  const path = usePathname();
  const counts = enabled && !query.isError && query.data?.counts;
  return (
    <SidebarMenuItem>
      <SidebarMenuButton
        isActive={path.startsWith("/workspace/attention")}
        asChild
      >
        <Link
          href="/workspace/attention"
          aria-current={
            path.startsWith("/workspace/attention") ? "page" : undefined
          }
        >
          <BellIcon />
          <span>{t.attention.title}</span>
          {counts && counts.pending > 0 && (
            <span
              aria-label={t.attention.navCount(counts.pending)}
              title={t.attention.navCount(counts.pending)}
              className="bg-primary text-primary-foreground ml-auto grid size-6 place-items-center rounded-full text-xs font-semibold"
            >
              {counts.pending}
            </span>
          )}
        </Link>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}
