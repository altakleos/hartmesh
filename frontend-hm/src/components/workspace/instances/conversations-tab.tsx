"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import Link from "next/link";
import { useId } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { PeopleLine } from "@/components/workspace/chats/people-line";
import { dateText } from "@/core/agent-instances/dates";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  CONVERSATION_PAGE,
  listSynthConversations,
  type SynthView,
} from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";

/** The conversations with this synth that the reader is in, and no others. */
export function useSynthConversations(
  instance: Pick<SynthView, "id" | "generation" | "access">,
  enabled = true,
) {
  const { user } = useAuth();
  return useInfiniteQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      instance.id,
      "conversations",
      instance.generation,
      instance.access,
    ],
    enabled: enabled && !!user && hasCeiling(user.permissions, "threads:read"),
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) =>
      listSynthConversations(instance.id, pageParam, signal),
    getNextPageParam: (page, _pages, offset) =>
      page.conversations.length === CONVERSATION_PAGE
        ? offset + CONVERSATION_PAGE
        : undefined,
    retry: false,
  });
}

export function ConversationsTab({ instance }: { instance: SynthView }) {
  const { t, locale } = useI18n();
  const copy = t.agentInstances.conversations;
  const list = useSynthConversations(instance);
  const rows = !list.isError
    ? (list.data?.pages.flatMap((page) => page.conversations) ?? [])
    : [];
  const titleId = useId();
  const shared = instance.sharing === "shared";
  const refresh = (
    <Button
      type="button"
      variant="ghost"
      disabled={list.isFetching}
      onClick={() => void list.refetch()}
    >
      {t.agentInstances.refresh}
    </Button>
  );
  return (
    <section className="space-y-3">
      {shared && (
        <p className="text-muted-foreground text-[13px] leading-5">
          {t.synths.conversations.note}
        </p>
      )}
      {list.isPending ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : list.isError ? (
        <StatusBlock
          kind="failed"
          role="alert"
          title={copy.loadFailed}
          action={refresh}
        />
      ) : (
        <>
          {!rows.length ? (
            <p className="text-muted-foreground text-sm">
              {t.synths.conversations.empty(instance.name)}
            </p>
          ) : (
            <ul className="space-y-2">
              {rows.map((row, index) => (
                <li key={row.thread_id}>
                  <Link
                    data-theme-part="card"
                    aria-labelledby={`${titleId}-${index}`}
                    aria-describedby={`${titleId}-${index}-detail`}
                    className="border-border bg-card hover:border-primary focus-visible:outline-ring flex min-h-16 items-center gap-3 rounded-xl border px-3 py-2.5 text-sm focus-visible:outline-2 focus-visible:outline-offset-2"
                    href={`/workspace/chats/${encodeURIComponent(row.thread_id)}`}
                  >
                    <div className="min-w-0 flex-1 space-y-0.5 wrap-anywhere">
                      <p id={`${titleId}-${index}`} className="font-medium">
                        {row.title?.trim() ? row.title : copy.untitled}
                      </p>
                      <div
                        id={`${titleId}-${index}-detail`}
                        className="space-y-0.5"
                      >
                        <p className="text-muted-foreground text-[13px]">
                          {shared && (
                            <>
                              <span>
                                <PeopleLine
                                  ids={row.participant_ids}
                                  count={row.participant_count}
                                />
                              </span>
                              {" · "}
                            </>
                          )}
                          <time dateTime={row.updated_at}>
                            {dateText(row.updated_at, locale)}
                          </time>
                        </p>
                        {row.running && (
                          <Badge variant="secondary">{copy.running}</Badge>
                        )}
                      </div>
                    </div>
                    <ChevronRight
                      aria-hidden
                      className="text-muted-foreground size-4 shrink-0"
                    />
                  </Link>
                </li>
              ))}
            </ul>
          )}
          <div className="flex flex-wrap gap-2">
            {list.hasNextPage && (
              <Button
                type="button"
                variant="outline"
                disabled={list.isFetchingNextPage}
                onClick={() => void list.fetchNextPage()}
              >
                {t.agentInstances.more}
              </Button>
            )}
            {refresh}
          </div>
        </>
      )}
    </section>
  );
}
