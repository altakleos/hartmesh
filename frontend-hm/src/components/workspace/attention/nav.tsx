"use client";
import { BellIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { SidebarMenuButton, SidebarMenuItem } from "@/components/ui/sidebar";
import { useAttentionEntries } from "@/core/attention/entries";
import { useAttention } from "@/core/attention/hooks";
import { useSynthTasks } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

export function AttentionNav({ enabled = true }: { enabled?: boolean }) {
  const tasks = useSynthTasks();
  const questions = useAttention("pending", 0, undefined, enabled && !tasks);
  const entries = useAttentionEntries("pending", enabled && tasks);
  const { t } = useI18n();
  const path = usePathname();
  const query = tasks ? entries : questions;
  const counts =
    enabled &&
    !query.isError &&
    (tasks ? entries.data?.pages[0] : questions.data)?.counts;
  const label = counts
    ? (tasks ? t.attention.navWaiting : t.attention.navCount)(counts.pending)
    : undefined;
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
              aria-label={label}
              title={label}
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
