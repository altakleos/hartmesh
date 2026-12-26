import { useQuery } from "@tanstack/react-query";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { AIModelsRefusal } from "@/core/ai-models/api";
import { useSlow } from "@/core/ai-models/hooks";
import {
  addKey,
  checkKey,
  hint,
  keyAdds,
  loadKeyProviders,
  type Draft,
  type Entry,
  type Listing,
  type Result,
} from "@/core/ai-models/keys";
import { hostOf } from "@/core/ai-models/source-line";
import type { Company } from "@/core/ai-models/types";
import type { Where } from "@/core/ai-models/where";
import { useAuth } from "@/core/auth/AuthProvider";
import { fill, valueIn } from "@/core/connections/presentation";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";

import { closeSettingsLayers } from "../settings-dialog-store";

import { ModelChoices, Results } from "./add-models";
import { CompanyFacts } from "./company-facts";
import { Notice } from "./first-screen";
import { KeyRow, rows, type Selection, useKeyCopy } from "./keys-list";
import { closeAIModelsLayer, openAIModelsLayer } from "./layer";
import { useLostRole } from "./lost-role";

const blank: Draft = { entry: null, address: "", key: "" };

export function AddKey({
  layer,
  language,
  modelProviders,
  setAdding,
  refresh,
  saved,
}: {
  layer: "add" | "check" | "choose";
  /** What is known of each; undefined where the server doesn't tell. */
  modelProviders?: Where["modelProviders"];
  /** The reader's, where the server tells who gets the text. */
  language?: string;
  setAdding: (pending: boolean) => void;
  refresh: () => void;
  saved: (item: Selection, signal: AbortSignal) => void;
}) {
  const { user } = useAuth();
  const account = useFileActionLifetime();
  const lost = useLostRole();
  const { copy, words, t, provider, locale } = useKeyCopy();
  const catalog = useQuery({
    queryKey: ["key-providers", user?.id],
    queryFn: ({ signal }) => loadKeyProviders(signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const [draft, setDraft] = useState(blank);
  const [listing, setListing] = useState<Listing>();
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  // Whom the server named since, instead of keeping the key.
  const [told, tell] = useState<Company[] | null>(null);
  const [results, setResults] = useState<Result[]>();
  const [complete, setComplete] = useState<Selection>();
  const [checked, select] = useState<string[]>([]);
  const [search, find] = useState("");
  const [saving, setSaving] = useState(false);
  const feedback = useRef<HTMLDivElement>(null);
  const visit = useRef<AbortController | null>(null);
  const field = useRef<HTMLInputElement>(null);
  const readSlow = useSlow(catalog.isFetching);
  const slow = useSlow(checking || saving);
  const name = draft.entry?.name ?? hostOf(draft.address) ?? copy.destination;
  const choices =
    listing?.models.filter((item) => checked.includes(item.id)) ?? [];

  useLayoutEffect(() => {
    const current = new AbortController();
    visit.current = current;
    setChecking(false);
    return () => current.abort();
  }, [layer]);
  useEffect(() => {
    if (error || results?.length === 0 || complete) feedback.current?.focus();
  }, [error, results, complete]);

  useEffect(() => {
    if (layer !== "choose" && results) {
      const { signal } = account;
      closeSettingsLayers(() => {
        if (!signal.aborted) openAIModelsLayer("keys");
      });
    }
  }, [account, layer, results]);

  /** Undefined where the server doesn't tell who gets the text. */
  const adds = listing?.companies && keyAdds(listing, checked, told);

  function failure(reason: unknown, save = false) {
    const role = lost(reason);
    if (role) return role;
    if (!(reason instanceof AIModelsRefusal))
      return save ? t.aiModels.acts.unanswered : copy.next;
    const { code } = reason;
    return (
      valueIn(copy.failure, code) ??
      valueIn(
        {
          busy: copy.busy,
          duplicate: copy.duplicate,
          invalid: copy.invalid,
          managed: fill(copy.managed, { name: provider, provider }),
          secret: fill(copy.secret, { provider }),
        },
        code,
      ) ??
      t.aiModels.acts.unavailable
    );
  }

  function pick(entry: Entry | null) {
    setDraft({ ...blank, entry });
    setListing(undefined);
    setError("");
    openAIModelsLayer("check");
  }

  async function check() {
    const { signal } = account;
    if (checking || signal.aborted) return;
    if (
      !draft.entry &&
      (!draft.address.trim().startsWith("https://") || !hostOf(draft.address))
    )
      return setError(copy.url);
    if (!draft.key.trim()) return setError(copy.invalid);
    const start = visit.current;
    const current = () => !signal.aborted && !start?.signal.aborted;
    setError("");
    setChecking(true);
    try {
      const answer = await checkKey(draft, language, signal);
      if (!current()) return;
      if (!answer.models.length) return setError(copy.empty);
      setListing(answer);
      tell(null);
      select(answer.models.filter((m) => m.offered && !m.off).map((m) => m.id));
      find("");
      openAIModelsLayer("choose");
    } catch (reason) {
      if (current()) setError(failure(reason));
    } finally {
      if (current()) setChecking(false);
    }
  }

  async function save() {
    const { signal } = account;
    if (signal.aborted || saving || !choices.length || choices.length > 100)
      return;
    const start = visit.current;
    const current = () => !signal.aborted && !start?.signal.aborted;
    setAdding(true);
    setSaving(true);
    setError("");
    setResults([]);
    try {
      const answer = await addKey(
        draft,
        choices.map((m) => m.id),
        adds,
        language,
        signal,
        (r) => {
          if (current()) setResults((old) => [...(old ?? []), r]);
        },
      );
      if (!current()) return;
      if (!answer.id) return setComplete({ id: "" });
      const passed = choices.filter((_, i) => answer.results[i]?.ok);
      const item = {
        id: answer.id,
        added: {
          newNames: passed
            .filter((m) => !m.offered && !m.off)
            .map((m) => m.name ?? m.id),
          shared: passed.some((m) => m.offered),
          companies: answer.added,
        },
      };
      setDraft(blank);
      if (passed.length === choices.length) saved(item, signal);
      else setComplete(item);
    } catch (reason) {
      if (!current()) return;
      setResults(undefined);
      if (
        reason instanceof AIModelsRefusal &&
        reason.code === "new_companies"
      ) {
        tell(reason.companies);
        return setError(t.aiModels.changed);
      }
      setError(failure(reason, true));
    } finally {
      if (current()) setSaving(false);
      // A save outlives Settings, but never the account that started it.
      if (!signal.aborted) {
        setAdding(false);
        refresh();
      }
    }
  }

  function finish() {
    if (complete?.id) return saved(complete, account.signal);
    setComplete(undefined);
    setResults(undefined);
    closeAIModelsLayer();
  }

  const message = error ? (
    <div role="alert" ref={feedback} tabIndex={-1} className="text-bad">
      <p>{error}</p>
      {Object.values(copy.failure).includes(error) && <p>{copy.next}</p>}
    </div>
  ) : null;
  const providers = catalog.data?.providers ?? [];
  const { entry, address, key } = draft;
  const other = hint(key, entry, providers);
  const host = hostOf(address);
  const nothingKnown = {
    id: "",
    kind: "address",
    based_in: null,
    owner_in: null,
    handles_in: null,
    trains: null,
    trains_note: null,
    read: null,
  };
  const facts = entry ? modelProviders?.[entry.id] : undefined;
  const here = facts
    ? { company: facts, passesOn: facts.passes_on }
    : entry || host
      ? { company: { ...nothingKnown, name }, passesOn: !!entry?.passes_on }
      : null;
  const group = (untested: boolean) => {
    const items = providers.filter((p) => p.untested === untested);
    return (
      items.length > 0 && (
        <>
          <h2 className="font-semibold">
            {untested
              ? copy.untested
              : fill(copy.tested, { product: t.pages.appName })}
          </h2>
          <ul className={rows}>
            {items.map((p) => (
              <KeyRow key={p.id} entry={p} open={() => pick(p)} />
            ))}
          </ul>
        </>
      )
    );
  };
  const custom = { name: copy.custom, letter: "+", picture: null };
  const current = layer === "choose" && !listing ? "check" : layer;
  return (
    <div
      className={
        current === "add" || results
          ? "space-y-4 text-sm [overflow-wrap:anywhere]"
          : "flex min-h-0 flex-1 flex-col gap-3 text-sm [overflow-wrap:anywhere]"
      }
    >
      {current === "add" ? (
        catalog.isError ? (
          <Notice title={t.aiModels.load.failed}>
            <Button
              variant="outline"
              disabled={catalog.isFetching}
              onClick={() => void catalog.refetch()}
            >
              {t.aiModels.load.retry}
            </Button>
          </Notice>
        ) : catalog.isPending ? (
          <p role="status">{readSlow ? copy.wait : t.aiModels.load.loading}</p>
        ) : (
          <>
            <p>{copy.choose}</p>
            {group(false)}
            {group(true)}
            <h2 className="font-semibold">{copy.elsewhere}</h2>
            <ul className={rows}>
              <KeyRow
                entry={custom}
                state={copy.help}
                open={() => pick(null)}
              />
            </ul>
          </>
        )
      ) : current === "check" ? (
        <>
          <div className="-mx-1 min-h-44 flex-1 space-y-4 overflow-y-auto px-1 py-1">
            {!entry && (
              <label className="block font-semibold">
                {copy.address}
                <Input
                  autoComplete="off"
                  autoCapitalize="off"
                  spellCheck={false}
                  type="url"
                  placeholder="https://"
                  value={address}
                  readOnly={checking}
                  onChange={(e) => {
                    setError("");
                    setListing(undefined);
                    setDraft({ ...draft, address: e.target.value });
                  }}
                />
              </label>
            )}
            <label className="block font-semibold">
              {entry ? fill(copy.field, { name }) : copy.key}
              <Input
                type="password"
                ref={field}
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                placeholder={copy.paste}
                value={key}
                readOnly={checking}
                onChange={(e) => {
                  setError("");
                  setListing(undefined);
                  setDraft({ ...draft, key: e.target.value });
                }}
              />
            </label>
            {message}
            {other && (
              <Notice title={fill(copy.hint, { name: other.name })}>
                <p>{fill(copy.choice, { name })}</p>
                <Button
                  className="h-auto max-w-full whitespace-normal"
                  variant="outline"
                  disabled={checking}
                  onClick={() => {
                    setError("");
                    setListing(undefined);
                    setDraft({ ...draft, entry: other });
                    field.current?.focus();
                  }}
                >
                  {fill(copy.change, { name: other.name })}
                </Button>
              </Notice>
            )}
            <div className="text-muted-foreground text-xs">
              <p>
                {entry
                  ? entry.key.found?.[locale === "zh-CN" ? "zh" : "en"]
                  : copy.account}
              </p>
              {entry?.key.page && (
                <a
                  className="control-target text-primary inline-flex items-center underline"
                  target="_blank"
                  rel="noreferrer"
                  href={entry.key.page}
                >
                  {copy.open}
                </a>
              )}
              <p>
                {key.trim() && key.trim().length < 20
                  ? copy.hidden
                  : copy.privacy}
              </p>
            </div>
            {modelProviders && here && (
              <CompanyFacts
                companies={[{ ...here, from: null }]}
                words={words}
              />
            )}
            <div className="bg-accent rounded-lg p-3">
              <p className="font-semibold">{fill(copy.sent, { name })}</p>
              <p>
                {fill(entry?.passes_on ? copy.relay : copy.bills, { name })}
              </p>
              {!entry && <p>{copy.trust}</p>}
            </div>
            {slow && <p role="status">{copy.wait}</p>}
          </div>
          <Button
            className="h-auto w-full whitespace-normal"
            aria-disabled={checking}
            onClick={() => void check()}
          >
            {checking ? copy.checking : copy.check}
          </Button>
        </>
      ) : results ? (
        <Results {...{ results, choices, complete, finish, slow, feedback }} />
      ) : (
        listing && (
          <ModelChoices
            {...{ listing, name, search, find, checked, message }}
            adds={adds}
            select={(ids) => {
              // Whom the server named holds for the models it was asked about.
              tell(null);
              select(ids);
            }}
            save={() => void save()}
          />
        )
      )}
    </div>
  );
}
