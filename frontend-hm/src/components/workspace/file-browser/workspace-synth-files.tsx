"use client";

import { ChevronRightIcon } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { AgentAvatar } from "@/components/workspace/instances/agent-avatar";
import { PersonName } from "@/components/workspace/person-name";
import { synthURL } from "@/core/agent-instances/addresses";
import { useI18n } from "@/core/i18n/hooks";
import { workspaceFilesTranslations } from "@/core/i18n/locales/workspace-files";

import { hasSynthFiles, useLocationSynths } from "./locations";

export function WorkspaceSynthFiles() {
  const { t, locale } = useI18n();
  const copy = workspaceFilesTranslations(locale);
  const { allowed, list } = useLocationSynths();
  const synths =
    list.data?.pages.flatMap((page) => page.instances).filter(hasSynthFiles) ??
    [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-4 pb-4 sm:px-6">
      <p className="text-muted-foreground py-3 text-sm">{copy.synthAudience}</p>
      {allowed && list.isPending ? (
        <div role="status">
          <span className="sr-only">{t.common.loading}</span>
          <div className="divide-y border-y" aria-hidden>
            {Array.from({ length: 6 }, (_, index) => (
              <div
                key={index}
                className="flex min-h-15 items-center gap-3 py-2"
              >
                <span className="bg-muted size-9 rounded-lg" />
                <span className="bg-muted h-4 w-3/5 rounded-sm" />
              </div>
            ))}
          </div>
        </div>
      ) : list.isError ? (
        <div role="alert" className="bg-bad-bg space-y-2 rounded-lg p-3">
          <p>{t.synths.list.failed}</p>
          <Button variant="outline" onClick={() => void list.refetch()}>
            {copy.tryAgain}
          </Button>
        </div>
      ) : synths.length === 0 ? (
        <p className="rounded-lg border p-4">{t.synths.list.sharedEmpty}</p>
      ) : (
        <ul className="divide-y border-y">
          {synths.map((synth) => (
            <li key={synth.id}>
              <Link
                href={synthURL(synth.id, { tab: "files", place: "library" })}
                className="control-target hover:bg-muted flex min-w-0 items-center gap-3 px-2 py-2.5"
              >
                <span aria-hidden>
                  <AgentAvatar instance={synth} />
                </span>
                <span className="min-w-0 grow">
                  <span className="block font-semibold wrap-anywhere">
                    {synth.name}
                  </span>
                  <span className="text-muted-foreground block text-sm wrap-anywhere">
                    {synth.access === "owner" ? (
                      copy.ownSynth
                    ) : synth.owner_id ? (
                      <PersonName
                        id={synth.owner_id}
                        inline
                        format={copy.ownedBy}
                      />
                    ) : (
                      t.synths.card.noOwner
                    )}
                  </span>
                </span>
                <ChevronRightIcon
                  aria-hidden
                  className="text-muted-foreground size-4 shrink-0"
                />
              </Link>
            </li>
          ))}
        </ul>
      )}
      {list.hasNextPage && (
        <Button
          variant="outline"
          className="mt-3"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {copy.showMore}
        </Button>
      )}
    </div>
  );
}
