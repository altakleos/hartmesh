"use client";

import { InfoIcon } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useI18n } from "@/core/i18n/hooks";
import type { ItemListState, MemoryItemList } from "@/core/memory/item-list";

/** A memory this small is read at a glance and needs no search. */
export const SEARCH_FROM = 10;

/** As the server compares a search: lower case, accents left out. */
export function fold(text: string) {
  return text
    .normalize("NFKD")
    .replace(/\p{Mn}/gu, "")
    .toLowerCase();
}

/** The field's text; the list is asked 250 ms after typing stops. */
export function useListSearch(list: MemoryItemList) {
  const [text, setText] = useState("");
  useEffect(() => {
    const timer = setTimeout(() => list.search(text.trim()), 250);
    return () => clearTimeout(timer);
  }, [list, text]);
  return {
    text,
    setText,
    clear() {
      setText("");
      list.search("");
    },
  };
}

export function MemorySearch({
  state,
  search,
}: {
  state: ItemListState;
  search: ReturnType<typeof useListSearch>;
}) {
  const { t } = useI18n();
  if (state.total < SEARCH_FROM && !search.text && !state.search) return null;
  return (
    <Input
      type="search"
      aria-label={t.settings.memory.searchPlaceholder}
      placeholder={t.settings.memory.searchPlaceholder}
      value={search.text}
      onChange={(event) => search.setText(event.target.value)}
    />
  );
}

export function MemoryFullNotices({ full }: { full: ItemListState["full"] }) {
  const { t } = useI18n();
  return full.map(({ agent_name, only_by_hand }) => (
    <div
      key={agent_name ?? ""}
      className="bg-accent flex items-start gap-2 rounded-lg p-3 text-sm"
    >
      <InfoIcon className="text-primary mt-0.5 size-4 shrink-0" aria-hidden />
      <p className="min-w-0 [overflow-wrap:anywhere]">
        {agent_name && <strong className="block">{agent_name}</strong>}
        {only_by_hand ? t.settings.memory.fullByHand : t.settings.memory.full}
      </p>
    </div>
  ));
}

/**
 * "Show more", a failed read with "Try again", and the count a screen reader is
 * told after a search or a further page. The button stays focusable while it
 * reads; where the last page removes it, focus goes to the first new entry.
 */
export function MemoryListEnd({
  state,
  list,
  focusEntry,
}: {
  state: ItemListState;
  list: MemoryItemList;
  focusEntry: (index: number) => void;
}) {
  const { t } = useI18n();
  const copy = t.settings.memory;
  const from = useRef<number | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    if (from.current === null || state.reading || state.next) return;
    if (document.activeElement === document.body) focusEntry(from.current);
    from.current = null;
  });
  const { notice } = state;
  const [told, setTold] = useState({ number: 0, text: "" });
  useEffect(() => {
    if (!notice) return;
    const text =
      notice.kind === "more"
        ? copy.shown(state.items.length, state.found)
        : !state.search
          ? copy.shown(state.items.length, state.found)
          : state.found
            ? copy.matches(state.found)
            : copy.noMatches;
    setTold({ number: notice.number, text });
    // Once for each answer, not again when an entry changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [notice]);
  return (
    <>
      {state.failed && state.failed.kind !== "reload" && (
        <div role="alert" className="space-y-2 text-sm">
          <p>{copy.loadFailed}</p>
          <Button type="button" variant="outline" onClick={() => list.retry()}>
            {copy.tryAgain}
          </Button>
        </div>
      )}
      {state.next && state.failed?.kind !== "first" && (
        <div>
          <Button
            ref={button}
            type="button"
            variant="outline"
            aria-disabled={state.reading}
            className="aria-disabled:opacity-50"
            onClick={() => {
              if (state.reading) return;
              from.current = state.items.length;
              list.more();
            }}
          >
            {state.reading ? t.common.loading : t.settings.memory.showMore}
          </Button>
        </div>
      )}
      <p role="status" className="sr-only">
        {/* A new element each time, so the same words are said again. */}
        <span key={told.number}>{told.text}</span>
      </p>
    </>
  );
}
