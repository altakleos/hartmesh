"use client";

import { useQueryClient } from "@tanstack/react-query";
import { ChevronRightIcon } from "lucide-react";
import { useId, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { dateTimeText } from "@/core/agent-instances/dates";
import { AIModelsRefusal } from "@/core/ai-models/api";
import { useSlow } from "@/core/ai-models/hooks";
import {
  changeSearch,
  searchCache,
  type SearchChange,
  type SearchOffer,
  type SearchRow,
  type Searches,
  useWebSearch,
} from "@/core/ai-models/web-search";
import { useAuth } from "@/core/auth/AuthProvider";
import { fill, valueIn } from "@/core/connections/presentation";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { cn } from "@/lib/utils";

import { ActionDialog, ServiceTile } from "../../connections/parts";

import { Notice } from "./notice";
import { SearchNotice, useSearchCopy } from "./web-search-status";

export type SearchPage =
  | "search"
  | "searchOffers"
  | "searchAdd"
  | "searchKey"
  | "searchReplace";
interface Props {
  page: SearchPage;
  open: (page: SearchPage) => void;
  onTitle?: (title: string) => void;
  onPosition?: (text: string) => void;
}
type Item = SearchOffer | SearchRow;
/** A 5xx is no refusal: the change may be kept although its reload failed. */
const refused = (error: unknown) =>
  error instanceof AIModelsRefusal && error.status < 500 ? error : null;
const focus = (node: HTMLElement | null) => node?.focus();
const list = "bg-card divide-y rounded-xl border";
const gap = "space-y-3 md:space-y-2";
const button = "h-auto max-w-full whitespace-normal [overflow-wrap:anywhere]";
function Choice({
  item,
  label,
  extra,
  click,
  disabled,
}: {
  item: Item;
  label: string;
  extra?: string;
  click: () => void;
  disabled: boolean;
}) {
  const warning = "state" in item && item.state !== "working";
  return (
    <li>
      <button
        type="button"
        disabled={disabled}
        onClick={click}
        className="control-target flex w-full items-center gap-3 p-3 text-start md:py-2"
      >
        <ServiceTile name={item.name} picture={item.picture} />
        <span className="min-w-0 flex-1 text-sm font-semibold">
          {label}
          {extra && (
            <span
              className={cn(
                "block text-xs font-normal",
                warning ? "text-warn" : "text-muted-foreground",
              )}
            >
              {extra}
            </span>
          )}
        </span>
        <ChevronRightIcon aria-hidden className="size-4 shrink-0" />
      </button>
    </li>
  );
}

export function WebSearch(props: Props) {
  const { user } = useAuth();
  return user?.system_role === "admin" ? (
    <Settings {...props} account={user.id} key={user.id} />
  ) : null;
}

function Settings({
  page,
  open,
  onTitle,
  onPosition,
  account,
}: Props & { account: string }) {
  const {
    copy,
    company,
    words,
    locale,
    product,
    provider,
    providerName,
    name,
    source,
    status,
    history,
    title,
    clock,
  } = useSearchCopy();
  const lifetime = useFileActionLifetime();
  const query = useWebSearch();
  const cache = useQueryClient();
  const data = query.data;
  const [selection, setSelection] = useState("");
  const [asked, ask] = useState(false);
  const [busy, wait] = useState(false);
  const [last, act] = useState<SearchChange["action"] | null>(null);
  const errorId = useId();
  const [failure, fail] = useState("");
  // Both tell a result: `message` takes the focus, `outcome` leaves it alone.
  const [message, say] = useState("");
  const [outcome, report] = useState("");
  // What stood above the list when a search was picked.
  const [held, hold] = useState<{ warning: string; height: number } | null>(
    null,
  );
  const above = useRef<HTMLDivElement>(null);
  const remove = useRef<HTMLButtonElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const result = useRef<HTMLParagraphElement>(null);
  const visit = useRef<object | null>(null);
  const readSlow = useSlow(query.isFetching, 3000);
  const slow = useSlow(busy, 3000);
  const blocked = query.isError || query.isFetching;
  const chosen = data?.rows.find(
    (r) => r.id === selection && r.source === "company",
  );
  const offer = data?.offers.find((r) => r.id === selection);
  const replacing = page === "searchReplace";
  const entry = replacing ? chosen : offer;
  const heading =
    page === "searchKey" && chosen
      ? fill(company.field, { name: chosen.name })
      : replacing
        ? company.replace
        : page === "searchAdd" || page === "searchOffers"
          ? copy.start
          : words.lead.search;
  const step = page === "searchAdd" ? 2 : page === "searchOffers" ? 1 : null;
  useLayoutEffect(() => {
    onTitle?.(heading);
    onPosition?.(step ? fill(copy.step, { n: step }) : "");
  }, [heading, onTitle, onPosition, step, copy.step]);
  useLayoutEffect(() => {
    wait(false);
    act(null);
    fail("");
    report("");
    ask(false);
    hold(null);
    if (page !== "search") say("");
    return () => {
      visit.current = null;
    };
  }, [page]);
  useLayoutEffect(() => {
    if (message && page === "search") result.current?.focus();
  }, [message, page]);

  function go(page: SearchPage, id = "") {
    if (page !== "search") setSelection(id);
    open(page);
  }
  const warning = (now: Searches) =>
    [now.chosen, status(now).sentence].join(" ");
  function begin(action: SearchChange["action"]) {
    if (!data || blocked || visit.current) return null;
    const current = {};
    visit.current = current;
    const { signal } = lifetime;
    const { version } = data;
    act(action);
    wait(true);
    fail("");
    say("");
    report("");
    const live = () => !signal.aborted && visit.current === current;
    return {
      live,
      // Leaving the page does not stop what the Gateway may already have done.
      send: (change: SearchChange) =>
        changeSearch(
          change,
          version,
          AbortSignal.any([signal, AbortSignal.timeout(35_000)]),
        ),
      /** Show the snapshot a change returned, or else read a new one. */
      async update(next?: Searches) {
        const queryKey = searchCache(account);
        // A read that began earlier must not replace what comes now.
        await cache.cancelQueries({ queryKey });
        if (signal.aborted) return;
        const shown = cache.getQueryData<Searches>(queryKey);
        if (!next || !shown) await cache.invalidateQueries({ queryKey });
        else if (next.version >= shown.version)
          cache.setQueryData(queryKey, next);
        for (const key of ["ai-models-summary", "features"])
          void cache.invalidateQueries({ queryKey: [key, account] });
        return cache.getQueryData<Searches>(queryKey);
      },
      end() {
        if (!live()) return;
        visit.current = null;
        wait(false);
      },
    };
  }
  async function submit(
    change: Exclude<SearchChange, { action: "check" }>,
    item: Item,
  ) {
    const turn = begin(change.action);
    if (!turn) return;
    if (change.action === "choose")
      hold({
        warning: warning(data!),
        height: above.current!.getBoundingClientRect().height,
      });
    const label = "source" in item ? name(item) : item.name;
    try {
      const next = await turn.send(change);
      await turn.update(next);
      if (!turn.live()) return;
      const text = {
        add: copy.added,
        replace: copy.replaced,
        remove: company.removed,
        choose: copy.selected,
      };
      const line = fill(text[change.action], { name: label });
      if (change.action === "choose") report(line);
      else {
        say(line);
        ask(false);
        go("search");
      }
    } catch (error) {
      const refusal = refused(error);
      const stale = refusal?.code === "stale";
      // Refresh the facts without repeating an action on a changed key.
      if (stale && change.action === "remove" && turn.live()) ask(false);
      if (stale || !refusal) await turn.update();
      if (!turn.live()) return;
      const known = valueIn(
        {
          key_refused: copy.key_refused,
          invalid_key: copy.invalid_key,
          slow: copy.slow,
          at_limit: copy.at_limit,
          not_answering: copy.not_answering,
          too_many: copy.too_many,
          stale: copy.stale,
        },
        refusal?.code ?? "",
      );
      const generic = refusal ? copy.failed : words.acts.unanswered;
      fail(fill(known ?? generic, { name: label }));
      field.current?.focus();
    } finally {
      turn.end();
    }
  }
  async function check(rows: SearchRow[]) {
    const turn = begin("check");
    if (!turn) return;
    const answers = await Promise.all(
      rows.map(async ({ id, state }) => {
        // There is no key to check, only a newer state to read.
        if (state === "needs_replacing") return {};
        try {
          return { next: await turn.send({ action: "check", id }) };
        } catch (error) {
          const refusal = refused(error);
          // The Gateway answers 422 when the search still fails.
          if (refusal?.status === 422) return {};
          const known = { stale: copy.stale, too_many: copy.too_many };
          return {
            problem:
              valueIn(known, refusal?.code ?? "") ?? words.notices.failed,
          };
        }
      }),
    );
    const latest = await turn.update(
      rows.length === 1 ? answers[0]?.next : undefined,
    );
    if (!turn.live() || !latest) return turn.end();
    const n = words.notices;
    const lines = rows.flatMap((row, i) => {
      const { next, problem } = answers[i]!;
      const state = latest.rows.find(({ id }) => id === row.id)?.state;
      if (problem || !state) return [];
      if (next || state === "working")
        return fill(copy.again, { name: name(row) });
      const still = {
        refused: n.stillRefused,
        at_limit: n.stillLimit,
        needs_replacing: n.stillBroken,
        not_answering: n.stillSilent,
      }[state];
      const line = fill(still, { time: clock(new Date()) });
      return rows.length > 1 ? `${name(row)} · ${line}` : line;
    });
    const text = lines.join("\n");
    const problem =
      answers.find((answer) => answer.problem)?.problem ??
      (text ? "" : copy.stale);
    if (status(latest).sentence) {
      report(text);
      fail(problem);
    } else say([text, problem].filter(Boolean).join("\n"));
    turn.end();
  }
  const feedback = failure ? (
    <p className="text-bad text-sm" role="alert" id={errorId}>
      {failure}
    </p>
  ) : slow ? (
    <p role="status">{words.acts.slow}</p>
  ) : null;
  const error = query.isError && (
    <Notice title={words.load.searchFailed}>
      <Button
        type="button"
        variant="outline"
        disabled={query.isFetching}
        onClick={() => void query.refetch()}
      >
        {words.load.retry}
      </Button>
    </Notice>
  );
  if (!data)
    return (
      error || (
        <p role="status">{readSlow ? words.load.slow : words.load.search}</p>
      )
    );
  const restricted = data.provider_keeps_keys || !!data.problem;
  const own = data.rows.filter((r) => r.source === "company");
  const offers = data.offers;
  const canAdd = !restricted && offers.length > 0;
  const add = () => go("searchOffers");
  function group(items: SearchOffer[], label?: string) {
    return (
      items.length > 0 && (
        <>
          {label && <h3 className="font-semibold">{label}</h3>}
          <ul className={list}>
            {items.map((item) => (
              <Choice
                key={item.id}
                item={item}
                label={item.name}
                click={() => go("searchAdd", item.id)}
                disabled={blocked}
              />
            ))}
          </ul>
        </>
      )
    );
  }
  const home = page === "search";
  const replacement =
    data.after_removal === "builtin" ? copy.native : data.after_removal;
  const untested = offers.filter((o) => !o.verified);
  // With a message, what is missing here is the reader's own change.
  const outdated = !busy && !message && (
    <p role="alert" tabIndex={-1} ref={focus}>
      {failure || words.changed}
    </p>
  );
  const id = chosen?.id;
  let screen;
  if (home) {
    const told = (
      <>
        {outcome && (
          <p role="status" className="whitespace-pre-line">
            {outcome}
          </p>
        )}
        {feedback}
      </>
    );
    const facts = (
      <>
        {message && (
          <p
            role="status"
            tabIndex={-1}
            ref={result}
            className="whitespace-pre-line"
          >
            {message}
          </p>
        )}
        <SearchNotice
          data={data}
          busy={busy || blocked}
          checking={busy && last === "check"}
          check={(rows) => void check(rows)}
          replace={() => go("searchReplace", data.chosen)}
          add={add}
          feedback={last !== "choose" && told}
        />
      </>
    );
    // A choice moves nothing above the list: a second press at the same point
    // could pick another search. What it changes is told below, and so is a
    // failed read after any action here.
    const moved = held && held.warning !== warning(data);
    screen = (
      <>
        <div ref={above} className={gap} style={{ minHeight: held?.height }}>
          {!last && error}
          <p className="text-muted-foreground">
            {fill(copy.intro, { product })}
          </p>
          {!moved && facts}
        </div>
        <div role="radiogroup" aria-label={words.lead.search} className={list}>
          {data.rows.map((row) => (
            <label
              key={row.id}
              className="flex min-h-[var(--control-target-size)] cursor-pointer items-center gap-2 px-2 py-2 md:py-1"
            >
              <input
                type="radio"
                name="search-choice"
                checked={row.id === data.chosen}
                disabled={row.state === "needs_replacing"}
                aria-disabled={busy || blocked}
                onChange={() =>
                  void submit({ id: row.id, action: "choose" }, row)
                }
              />
              <span className="min-w-0 flex-1 font-semibold">
                {name(row)}
                <span className="text-muted-foreground block text-xs font-normal">
                  {source(row)}
                </span>
              </span>
            </label>
          ))}
        </div>
        {last === "choose" && told}
        {last && error}
        {moved && facts}
        {data.by && data.at && (
          <p className="text-muted-foreground text-xs">
            {fill(copy.changed, {
              by: data.by,
              at: dateTimeText(data.at, locale),
            })}
          </p>
        )}
        {own.length > 0 && (
          <>
            <h3 className="font-semibold">{copy.keys}</h3>
            <ul className={list}>
              {own.map((row) => (
                <Choice
                  item={row}
                  key={row.id}
                  label={title(row)}
                  extra={history(row, false, restricted)}
                  disabled={busy || blocked}
                  click={() => go("searchKey", row.id)}
                />
              ))}
            </ul>
          </>
        )}
        {restricted ? (
          <p>
            {fill(data.provider_keeps_keys ? company.managed : company.secret, {
              name: providerName ?? company.unnamed,
              provider,
            })}
          </p>
        ) : (
          canAdd && (
            <Button variant="outline" disabled={busy || blocked} onClick={add}>
              {copy.add}
            </Button>
          )
        )}
        {data.rows.length > 1 && (
          <p className="text-muted-foreground text-xs">{copy.fallback}</p>
        )}
      </>
    );
  } else if (page === "searchOffers") {
    screen = canAdd ? (
      <>
        <p>{company.choose}</p>
        {group(
          offers.filter((o) => o.verified),
          untested.length ? fill(company.tested, { product }) : undefined,
        )}
        {group(untested, company.untested)}
      </>
    ) : (
      outdated
    );
  } else if (page === "searchKey") {
    screen =
      chosen && id ? (
        <>
          <p>{history(chosen, true, restricted)}</p>
          {!restricted && (
            <Button
              variant="outline"
              className="w-full justify-between"
              onClick={() => go("searchReplace", id)}
              disabled={blocked}
            >
              {company.replace}
              <ChevronRightIcon aria-hidden />
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            className="text-destructive w-full"
            ref={remove}
            // Disabled, it would lose the focus while the page is read again.
            aria-disabled={busy || blocked}
            onClick={() => {
              if (busy || blocked) return;
              fail("");
              ask(true);
            }}
          >
            {company.remove}
          </Button>
          <p className="text-muted-foreground text-xs">
            {data.chosen === id
              ? fill(copy.chosen, { name: chosen.name })
              : copy.idle}
          </p>
          {!asked && feedback}
          {asked && (
            <ActionDialog
              title={fill(company.removeTitle, { name: chosen.name })}
              destructive
              confirm={company.confirm}
              busy={busy}
              disabled={blocked}
              returnFocus={remove}
              onClose={() => {
                ask(false);
                fail("");
              }}
              onConfirm={() => void submit({ action: "remove", id }, chosen)}
            >
              <p>
                {data.chosen === id
                  ? fill(copy.back, { name: replacement })
                  : copy.stays}
              </p>
              <p>{company.deleted}</p>
              <p>{fill(copy.account, { name: chosen.name })}</p>
              {feedback}
            </ActionDialog>
          )}
        </>
      ) : (
        outdated
      );
  } else {
    screen =
      entry && !restricted ? (
        <form
          key={entry.id}
          className="flex min-h-0 flex-1 flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            const key = field.current?.value.trim();
            if (!key) {
              fail(copy.invalid_key);
              field.current?.focus();
              return;
            }
            void submit(
              { action: replacing ? "replace" : "add", key, id: entry.id },
              entry,
            );
          }}
        >
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-1">
            <label className="block font-semibold">
              {fill(company.field, { name: entry.name })}
              <Input
                type="password"
                className="mt-1"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                ref={field}
                aria-invalid={[
                  copy.key_refused,
                  copy.invalid_key,
                  copy.at_limit,
                ].some(
                  (fault) => failure === fill(fault, { name: entry.name }),
                )}
                aria-describedby={failure ? errorId : undefined}
                placeholder={company.paste}
                readOnly={busy}
              />
            </label>
            {feedback}
            <p className="text-muted-foreground text-xs">
              {entry.found?.[locale === "zh-CN" ? "zh" : "en"]}{" "}
              {entry.page && (
                <a
                  className="control-target text-primary inline-flex items-center underline"
                  href={entry.page}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {company.open}
                </a>
              )}
              <span className="block">{company.privacy}</span>
            </p>
            <div className="bg-accent flex gap-2 rounded-xl p-3">
              <span
                aria-hidden
                className="bg-primary mt-1.5 size-2 shrink-0 rounded-full"
              />
              <div className="min-w-0">
                <strong>{fill(copy.sent, { name: entry.name })}</strong>
                <p>
                  {fill(entry.web_fetch ? copy.pages : copy.query, {
                    name: entry.name,
                  })}
                </p>
              </div>
            </div>
            {!replacing && (
              <p className="text-muted-foreground text-xs">{copy.works}</p>
            )}
          </div>
          <div className="border-t pt-3">
            <Button
              type="submit"
              className={cn(button, "w-full md:w-auto")}
              aria-disabled={busy || blocked}
            >
              {busy ? company.checking : replacing ? copy.save : copy.check}
            </Button>
          </div>
        </form>
      ) : (
        outdated
      );
  }
  return (
    <div
      className={cn(
        "text-sm [overflow-wrap:anywhere] [&_button]:h-auto [&_button]:max-w-full [&_button]:whitespace-normal",
        replacing || page === "searchAdd"
          ? "flex min-h-0 flex-1 flex-col gap-4"
          : gap,
      )}
    >
      {!home && error}
      {screen}
    </div>
  );
}
