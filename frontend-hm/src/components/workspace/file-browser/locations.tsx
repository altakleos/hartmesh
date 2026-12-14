"use client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { synthURL } from "@/core/agent-instances/addresses";
import { hasCeiling } from "@/core/agent-instances/presentation";
import {
  listSynths,
  SYNTH_PAGE,
  type SynthView,
} from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { useAgentInstances } from "@/core/features";
import { browserHref, type BrowserArea } from "@/core/file-areas/browser";
import { useI18n } from "@/core/i18n/hooks";

import { useBrowserCopy } from "./copy";

/** Use the same admitted synth list in the Files tab and location picker. */
export function useLocationSynths() {
  const { user } = useAuth();
  const feature = useAgentInstances();
  const allowed =
    !!user &&
    hasCeiling(user.permissions, "agents:read") &&
    feature.known &&
    feature.enabled;
  const list = useInfiniteQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      "locations",
    ],
    enabled: allowed,
    initialPageParam: 0,
    queryFn: ({ pageParam, signal }) => listSynths(null, pageParam, signal),
    getNextPageParam: (page, _pages, offset) =>
      page.instances.length === SYNTH_PAGE ? offset + SYNTH_PAGE : undefined,
    retry: false,
  });
  return { allowed, list };
}

export function hasSynthFiles(synth: SynthView) {
  return (
    !!synth.home_id &&
    (synth.status === "active" || synth.status === "suspended")
  );
}

/** Every synth the person has access to, each with its two places. */
function SynthLocations({
  filter,
  current,
}: {
  filter: string;
  current?: string;
}) {
  const { t, locale } = useI18n();
  const copy = useBrowserCopy();
  const { allowed, list } = useLocationSynths();
  if (!allowed) return null;
  const group = t.synths.list.title;
  const entries = list.isError
    ? []
    : (list.data?.pages.flatMap((p) => p.instances).filter(hasSynthFiles) ??
      []);
  const counts = new Map<string, number>();
  for (const entry of entries)
    counts.set(entry.name, (counts.get(entry.name) ?? 0) + 1);
  const normalize = (s: string) =>
    s.normalize("NFKC").toLocaleLowerCase(locale);
  return (
    <section aria-label={group}>
      <h3 className="text-muted-foreground text-xs font-medium">{group}</h3>
      {entries
        .filter((a) => normalize(a.name).includes(normalize(filter)))
        .map((a) => (
          <details key={a.id} open={current === a.id}>
            <summary
              className="min-h-11 py-2 break-words"
              aria-current={current === a.id ? "location" : undefined}
            >
              {a.name}
              {(counts.get(a.name) ?? 0) > 1 && (
                <small className="ml-2">{a.id}</small>
              )}
            </summary>
            {(
              [
                ["library", t.synths.library.switch],
                ["conversations", t.synths.library.myConversations],
              ] as const
            ).map(([place, label]) => (
              <Link
                className="block min-h-11 py-2 pl-4 underline"
                key={place}
                aria-label={`${a.name} · ${label}`}
                href={synthURL(a.id, { tab: "files", place })}
              >
                {label}
              </Link>
            ))}
          </details>
        ))}
      {list.hasNextPage && (
        <Button
          type="button"
          variant="outline"
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {copy.more} · {group}
        </Button>
      )}
      {list.isError && (
        <Button variant="outline" onClick={() => void list.refetch()}>
          {t.files.retry}
        </Button>
      )}
    </section>
  );
}

export function BrowserLocations({
  area,
  instance,
}: {
  area: BrowserArea;
  instance?: string;
}) {
  const copy = useBrowserCopy(),
    { user } = useAuth();
  const [open, setOpen] = useState(false),
    [filter, setFilter] = useState("");
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        setOpen(v);
        if (!v) setFilter("");
      }}
    >
      <DialogTrigger asChild>
        <Button className="min-h-11" variant="outline">
          {copy.locations}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="max-h-[85dvh] overflow-y-auto"
        aria-describedby={undefined}
      >
        <DialogTitle>{copy.locations}</DialogTitle>
        {user &&
          hasCeiling(user.permissions, "threads:read") &&
          (["personal", "shared"] as const).map((a) => (
            <Link
              className="aria-current:bg-muted block min-h-11 rounded-md px-2 py-2"
              key={a}
              aria-current={a === area ? "location" : undefined}
              href={browserHref(a, "")}
              onClick={() => setOpen(false)}
            >
              {copy[a]}
            </Link>
          ))}
        <Input
          aria-label={copy.locationsFilter}
          placeholder={copy.locationsFilter}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        {open && <SynthLocations current={instance} filter={filter} />}
      </DialogContent>
    </Dialog>
  );
}
