"use client";
import { BellIcon } from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { SidebarMenuButton, SidebarMenuItem } from "@/components/ui/sidebar";
import { useAttentionEntries } from "@/core/attention/entries";
import { useAttention } from "@/core/attention/hooks";
import { useAgentInstances, useSynthTasks } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

/** On the button of a hidden menu, where the number cannot be seen. */
export function AttentionDot() {
  const agents = useAgentInstances();
  const tasks = useSynthTasks();
  const { t } = useI18n();
  const { data, isError } = useAttentionEntries(
    "pending",
    tasks && agents.known && agents.enabled && !agents.isLoading,
  );
  const waiting = isError ? 0 : (data?.pages[0]?.counts.pending ?? 0);
  return (
    <>
      {waiting > 0 && (
        <span
          data-mark="attention"
          aria-hidden
          className="bg-primary absolute top-1/2 left-1/2 -mt-3 ml-1.5 size-2 rounded-full"
        />
      )}
      <span className="sr-only">
        {waiting > 0 ? t.attention.menuWaiting(waiting) : t.sidebar.openMenu}
      </span>
    </>
  );
}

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
