import { CheckIcon, LoaderCircleIcon, TriangleAlertIcon } from "lucide-react";
import type { ReactNode, Ref } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { keyAddsText, rowLine } from "@/core/ai-models/companies";
import {
  type Choice,
  type Listing,
  type Result,
  wayOf,
} from "@/core/ai-models/keys";
import type { Company } from "@/core/ai-models/types";
import { fill } from "@/core/connections/presentation";

import { ServiceTile } from "../../connections/parts";
import { LowRow } from "../low-row";

import { rows, type Selection, useKeyCopy } from "./keys-list";

export function ModelChoices({
  listing,
  name,
  search,
  find,
  checked,
  select,
  message,
  save,
  edit,
  adds,
}: {
  listing: Listing;
  name: string;
  search: string;
  find: (s: string) => void;
  checked: string[];
  select: (ids: string[]) => void;
  message: ReactNode;
  save: () => void;
  /** Those that get everybody's chats through these models, and none until now. */
  adds?: Company[];
  edit?: {
    fresh: string[];
    disabled: boolean;
    untick: (choice: Choice, input: HTMLInputElement) => void;
  };
}) {
  const { copy, words, locale, provider, subject } = useKeyCopy();
  const visible = listing.models.filter((m) =>
    (m.name ?? m.id)
      .toLocaleLowerCase(locale)
      .includes(search.trim().toLocaleLowerCase(locale)),
  );
  const count = checked.length;
  const brings = adds && keyAddsText(adds, words);
  /** Whom a model's text goes on to. Where nobody can name them, the step before said so. */
  function onward(m: Choice): string | null {
    const way = wayOf(listing, m);
    return way?.onward.length && way.onward.every(({ name }) => name !== null)
      ? rowLine({ ways: [way] }, words)
      : null;
  }
  function group(offered: boolean) {
    const items = visible.filter((m) => offered === m.offered);
    if (!listing.models.some((m) => offered === m.offered)) return null;
    return (
      <>
        <h2 className="font-semibold">
          {offered ? fill(copy.existing, { name: subject }) : copy.fresh}
        </h2>
        <p className="text-muted-foreground text-xs">
          {fill(
            !offered ? copy.newCost : listing.first ? copy.first : copy.backup,
            { name, provider },
          )}
        </p>
        {items.length > 0 && (
          <ul className={rows}>
            {items.map((m) => {
              const title = m.name ?? m.id;
              const goes = onward(m);
              return (
                <li key={m.id} className="border-b last:border-b-0">
                  <label className="flex items-center gap-2 py-2">
                    <input
                      type="checkbox"
                      checked={checked.includes(m.id)}
                      disabled={edit?.disabled}
                      onChange={(event) =>
                        edit && !event.target.checked
                          ? edit.untick(m, event.currentTarget)
                          : select(
                              event.target.checked
                                ? [...checked, m.id]
                                : checked.filter((id) => id !== m.id),
                            )
                      }
                    />
                    <ServiceTile name={title} {...m.logo} />
                    <span className="min-w-0 font-medium">
                      {title}
                      {edit?.fresh.includes(m.id) && (
                        <Badge className="ms-2">{copy.mark}</Badge>
                      )}
                      {goes && (
                        <span className="text-muted-foreground block text-xs">
                          {goes}
                        </span>
                      )}
                      {m.off && (
                        <span className="text-muted-foreground block text-xs">
                          {copy.off}
                        </span>
                      )}
                      {m.name === null && (
                        <span className="text-muted-foreground block text-xs">
                          {copy.unknown}
                        </span>
                      )}
                    </span>
                  </label>
                </li>
              );
            })}
          </ul>
        )}
      </>
    );
  }
  return (
    <>
      <div className="-mx-1 min-h-44 flex-1 space-y-4 overflow-y-auto px-1 py-1">
        <p>{copy.pick}</p>
        {listing.models.length > 8 && (
          <>
            <p className="text-muted-foreground text-xs">
              {fill(copy.many, { n: listing.models.length })}
            </p>
            <Input
              type="search"
              autoComplete="off"
              placeholder={copy.find}
              aria-label={copy.find}
              value={search}
              onChange={(e) => find(e.target.value)}
            />
          </>
        )}
        {group(true)}
        {group(false)}
        {!visible.length && <p role="status">{copy.nomatch}</p>}
        {message}
      </div>
      {!edit && (
        <p className="text-muted-foreground text-xs">
          {fill(copy.cost, { name })}
        </p>
      )}
      {brings && <p className="font-semibold">{brings}</p>}
      {count > 100 && <p role="alert">{copy.tooMany}</p>}
      <Button
        className="h-auto w-full whitespace-normal"
        disabled={(edit?.disabled ?? !count) || count > 100}
        onClick={save}
      >
        {edit
          ? copy.done
          : count === 0
            ? copy.add
            : count === 1
              ? copy.addOne
              : fill(copy.addMany, { n: count })}
      </Button>
    </>
  );
}

export function Results({
  results,
  choices,
  complete,
  finish,
  slow,
  feedback,
}: {
  results: Result[];
  choices: Choice[];
  complete?: Selection;
  finish: () => void;
  slow: boolean;
  feedback: Ref<HTMLDivElement>;
}) {
  const { copy } = useKeyCopy();
  const failed = results.filter((r) => !r.ok).length;
  return (
    <>
      <div role="status" ref={feedback} tabIndex={-1}>
        {complete
          ? complete.id
            ? fill(copy.partial, { n: failed, m: choices.length })
            : copy.none
          : slow
            ? copy.wait
            : copy.testing}
      </div>
      <ul className={rows} aria-live="polite">
        {choices.map((m) => {
          const result = results.find((r) => r.id === m.id);
          return (
            <LowRow
              key={m.id}
              name={m.name ?? m.id}
              state={
                !result
                  ? copy.progress
                  : result.ok
                    ? m.name
                      ? copy.works
                      : copy.textOnly
                    : copy.failure[result.code]
              }
              control={
                !result ? (
                  <LoaderCircleIcon
                    className="size-4 motion-safe:animate-spin"
                    aria-hidden
                  />
                ) : result.ok ? (
                  <CheckIcon className="size-4" aria-hidden />
                ) : (
                  <TriangleAlertIcon aria-hidden className="text-warn size-4" />
                )
              }
            />
          );
        })}
      </ul>
      {complete && (
        <Button className="w-full" onClick={finish}>
          {complete.id ? copy.done : copy.retry}
        </Button>
      )}
    </>
  );
}
