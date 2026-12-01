"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { PeopleLine } from "@/components/workspace/chats/people-line";
import { dateTimeText } from "@/core/agent-instances/dates";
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
  return (
    <section className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">
          {t.agentInstances.tabs.conversations}
        </h2>
        <Button
          type="button"
          variant="outline"
          disabled={list.isFetching}
          onClick={() => void list.refetch()}
        >
          {t.agentInstances.refresh}
        </Button>
      </div>
      {instance.sharing === "shared" && (
        <p className="text-muted-foreground text-sm">
          {t.synths.conversations.note}
        </p>
      )}
      {list.isPending ? (
        <p role="status">{t.agentInstances.loading}</p>
      ) : list.isError ? (
        <div role="alert">
          <p>{copy.loadFailed}</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => void list.refetch()}
          >
            {t.agentInstances.refresh}
          </Button>
        </div>
      ) : !rows.length ? (
        <p>{t.synths.conversations.empty(instance.name)}</p>
      ) : (
        <ul className="space-y-2">
          {rows.map((row) => (
            <li key={row.thread_id} className="rounded border p-3">
              <Link
                className="font-medium underline"
                href={`/workspace/chats/${encodeURIComponent(row.thread_id)}`}
              >
                {row.title?.trim() ? row.title : copy.untitled}
              </Link>
              <p className="text-muted-foreground flex flex-wrap gap-x-3 text-sm">
                <span>
                  <PeopleLine
                    ids={row.participant_ids}
                    count={row.participant_count}
                  />
                </span>
                <span>{dateTimeText(row.updated_at, locale)}</span>
                {row.running && <span>{copy.running}</span>}
              </p>
            </li>
          ))}
        </ul>
      )}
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
    </section>
  );
}
