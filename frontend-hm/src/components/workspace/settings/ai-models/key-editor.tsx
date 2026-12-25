import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { keyAddsText, keyNamedText, known } from "@/core/ai-models/companies";
import { useSlow } from "@/core/ai-models/hooks";
import {
  editKey,
  keyAdds,
  loadChoices,
  loadKeyProviders,
  type Choice,
  type Result,
} from "@/core/ai-models/keys";
import type { Company } from "@/core/ai-models/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { fill } from "@/core/connections/presentation";

import { ModelChoices } from "./add-models";
import { CompanyFacts } from "./company-facts";
import { Notice, shownName } from "./first-screen";
import { hasProvider, useKeyAction, usesKey, type Details } from "./key-screen";
import { useKeyCopy } from "./keys-list";
import { closeAIModelsLayer, openAIModelsLayer } from "./layer";
import { Question } from "./switch-question";

type Props = Details & { fresh: string[]; finish: (message: string) => void };
export function KeyEditor(props: Props) {
  const { item, name, models, restricted, layer, finish } = props;
  const replacing = layer === "replace";
  const { copy, words, locale, t, provider, subject } = useKeyCopy();
  const { language } = props.context;
  const action = useKeyAction(props);
  const { user } = useAuth();
  const choices = useQuery({
    queryKey: ["key-choices", user?.id, item.id, item.version, language],
    queryFn: ({ signal }) => loadChoices(item, language, signal),
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const catalog = useQuery({
    queryKey: ["key-providers", user?.id],
    queryFn: ({ signal }) => loadKeyProviders(signal),
    enabled: replacing && !!item.provider,
    retry: false,
    gcTime: 0,
    refetchOnWindowFocus: false,
  });
  const slow = useSlow(choices.isFetching || catalog.isFetching);
  const entry = catalog.data?.providers.find((e) => e.id === item.provider);
  const [key, setKey] = useState("");
  const [search, find] = useState("");
  const [draft, select] = useState<{ ids: string[]; version: number }>();
  const [tests, setTests] = useState<Result[]>([]);
  /** What to say once the failed tests were read. */
  const [complete, done] = useState("");
  const [loss, setLoss] = useState<{ lost: string[]; version: number }>();
  const [question, ask] = useState<{
    title: string;
    body: string;
    confirm: string;
    act: () => void;
  }>();
  // Whom the server named since, instead of saving.
  const [told, tell] = useState<Company[] | null>(null);
  const opener = useRef<HTMLElement>(null);
  const decision = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (loss) decision.current?.focus();
  }, [loss]);
  const ids = Array.from(new Set(item.models));
  const checked = draft?.version === item.version ? draft.ids : ids;
  const pick = (ids: string[]) => {
    // Whom the server named holds for the models it was asked about.
    tell(null);
    select({ ids, version: item.version });
  };
  const lost = loss?.version === item.version ? loss.lost : undefined;
  const kept = ids.filter((id) => !lost?.includes(id));
  const active = models.rows.filter((r) => r.on);
  const current = active.find((r) => r.default);
  const only = active.every((r) => r.asked.length === 1 && usesKey(r, item));
  const related = (id: string) =>
    models.rows.filter((r) => usesKey(r, item, id));
  const options = [...(choices.data?.models ?? [])];
  for (const id of ids) {
    if (options.some((m) => m.id === id)) continue;
    const row = related(id)[0];
    options.push({
      id,
      name: row ? shownName(row) : null,
      logo: row?.logo ?? { picture: null, letter: "" },
      off: false,
      offered: false,
    });
  }
  const listing = {
    first: !!item.first,
    companies: choices.data?.companies,
    models: options
      .filter((m) => !restricted || ids.includes(m.id))
      .map((m) => {
        if (!ids.includes(m.id)) return m;
        const rows = related(m.id);
        return rows.length
          ? {
              ...m,
              offered: rows.some(hasProvider),
              off: rows.every((r) => !r.on),
            }
          : m;
      }),
  };
  /** Undefined where the server doesn't tell who gets the text. */
  const adds = replacing
    ? // What is known of the key's models is of the address it was made for.
      language
      ? (told ?? [])
      : undefined
    : listing.companies && keyAdds(listing, checked, told);
  const label = (id: string) => options.find((m) => m.id === id)?.name ?? id;

  function untick(m: Choice, input: HTMLInputElement) {
    const rows = ids.includes(m.id) ? related(m.id) : [];
    const held = rows.find((r) => r.default && r.asked.length === 1);
    opener.current = input;
    const remove = () => pick(checked.filter((id) => id !== m.id));
    if (
      held &&
      (!only ||
        checked.some((id) => id !== m.id && related(id).some((r) => r.on)))
    )
      return ask({
        title: copy.defaultTitle,
        body: fill(copy.held, { model: shownName(held) }),
        confirm: t.aiModels.lead.default,
        act: () => openAIModelsLayer("default"),
      });
    const warnings = rows.flatMap((r) => {
      const n = r.people_last_30_days;
      const m = r.custom_agents;
      if (!n && !m) return [];
      const model = shownName(r);
      return [
        n
          ? fill(n === 1 ? copy.usageOne : copy.usagePeople, { n, model })
          : null,
        m
          ? fill(m === 1 ? copy.usageAgent : copy.usageAgents, { m, model })
          : null,
        r.asked.length > 1
          ? fill(copy.available, { model })
          : current && !r.default
            ? fill(copy.instead, { model: shownName(current) })
            : copy.last,
      ].filter(Boolean);
    });
    if (warnings.length)
      return ask({
        title: fill(copy.untick, { model: label(m.id) }),
        body: warnings.join(locale === "zh-CN" ? "" : " "),
        confirm: copy.takeOff,
        act: remove,
      });
    remove();
  }

  const saidOf = (text: string, added?: Company[]) =>
    [text, keyNamedText(added, words)]
      .filter(Boolean)
      .join(locale === "zh-CN" ? "" : " ");

  function save(last = false) {
    if (replacing && !key.trim()) return action.setError(copy.invalid);
    if (
      !replacing &&
      !last &&
      current?.asked.length === 1 &&
      usesKey(current, item) &&
      !checked.some((id) => usesKey(current, item, id))
    ) {
      opener.current = document.activeElement as HTMLElement;
      if (!only || checked.some((id) => !options.find((m) => m.id === id)?.off))
        return ask({
          title: copy.defaultTitle,
          body: fill(copy.held, { model: shownName(current) }),
          confirm: t.aiModels.lead.default,
          act: () => openAIModelsLayer("default"),
        });
      return ask({
        title: copy.saveTitle,
        body: copy.last,
        confirm: copy.save,
        act: () => save(true),
      });
    }
    const change = replacing
      ? {
          key: key.trim(),
          models: lost ? kept : undefined,
          companies: adds?.map(({ id }) => id),
        }
      : {
          models: checked,
          last_model: last || undefined,
          companies: adds?.map(({ id }) => id),
        };
    setTests([]);
    setLoss(undefined);
    void action.run(
      t.aiModels.acts.working,
      (signal) =>
        editKey(item, change, language, signal, (result) =>
          setTests((old) => [...old, result]),
        ),
      (answer) => {
        if (!replacing) {
          const saved = saidOf(copy.modelSaved, answer.added);
          if (answer.results.some((r) => !r.ok)) return done(saved);
          return finish(saved);
        }
        if (answer.replaced) {
          setKey("");
          finish(saidOf(copy.replaced, answer.added));
        } else if (
          answer.lost?.length &&
          kept.some((id) => !answer.lost?.includes(id))
        ) {
          setLoss({
            lost: ids.filter(
              (id) => !kept.includes(id) || answer.lost?.includes(id),
            ),
            version: item.version,
          });
        } else action.setError(copy.notSaved);
      },
      (answer) => answer.replaced !== false,
      ({ code, companies }) => {
        if (code === "new_companies") tell(companies);
      },
    );
  }

  const brings = replacing && !!adds?.length && (
    <div className="space-y-2">
      <p className="font-semibold">{keyAddsText(adds, words)}</p>
      <CompanyFacts companies={known([], words.copy, adds)} words={words} />
    </div>
  );
  const readError = choices.isError
    ? choices
    : catalog.isError
      ? catalog
      : null;
  const results = (
    <ul aria-live="polite">
      {tests.map((r, i) => (
        <li key={i}>
          {fill(copy.result, {
            model: label(r.id),
            status: r.ok ? copy.works : copy.failure[r.code],
          })}
        </li>
      ))}
    </ul>
  );
  if (readError)
    return (
      <Notice title={t.aiModels.load.failed}>
        <Button
          variant="outline"
          disabled={readError.isFetching}
          onClick={() => void readError.refetch()}
        >
          {slow ? copy.wait : t.aiModels.load.retry}
        </Button>
      </Notice>
    );
  if (choices.isPending || catalog.isLoading)
    return <p role="status">{slow ? copy.wait : t.aiModels.load.loading}</p>;
  if (complete)
    return (
      <>
        {results}
        <Button onClick={() => finish(complete)}>{copy.done}</Button>
      </>
    );
  if (!replacing)
    return (
      <>
        {restricted && <p>{fill(copy.managed, { name: subject, provider })}</p>}
        <ModelChoices
          listing={listing}
          name={name}
          search={search}
          find={find}
          checked={checked}
          select={pick}
          edit={{
            fresh: props.fresh,
            disabled: action.blocked,
            untick,
          }}
          message={null}
          adds={adds}
          save={() => save()}
        />
        {question && (
          <Question
            {...question}
            returnFocus={opener}
            onConfirm={() => {
              ask(undefined);
              question.act();
            }}
            onClose={() => ask(undefined)}
          />
        )}
        {action.message}
        {results}
      </>
    );
  if (lost)
    return (
      <>
        <p role="alert" ref={decision} tabIndex={-1}>
          {fill(copy.lost, {
            n: kept.length,
            m: ids.length,
            models: new Intl.ListFormat(locale).format(lost.map(label)),
          })}
        </p>
        {brings}
        {language && action.message}
        <Button
          disabled={action.blocked || !kept.length}
          onClick={() => save()}
        >
          {copy.use}
        </Button>
        <Button
          variant="outline"
          onClick={() => {
            setKey("");
            closeAIModelsLayer();
          }}
        >
          {copy.keep}
        </Button>
        {results}
      </>
    );
  return (
    <>
      <div className="min-h-44 flex-1 space-y-3 overflow-y-auto p-1">
        <label className="block font-semibold">
          {fill(copy.field, { name })}
          <Input
            type="password"
            autoComplete="off"
            autoCapitalize="off"
            spellCheck={false}
            placeholder={copy.paste}
            value={key}
            readOnly={action.blocked}
            onChange={(e) => {
              setKey(e.target.value);
              action.setError("");
              setTests([]);
            }}
          />
        </label>
        {action.message}
        {brings}
        <div className="text-muted-foreground text-xs">
          <p>
            {entry?.key.found?.[locale === "zh-CN" ? "zh" : "en"] ??
              copy.account}
          </p>
          {entry?.key.page && (
            <a
              className="control-target inline-flex items-center underline"
              target="_blank"
              rel="noreferrer"
              href={entry.key.page}
            >
              {copy.open}
            </a>
          )}
          <p>
            {key.trim() && key.trim().length < 20 ? copy.hidden : copy.privacy}
          </p>
        </div>
        {results}
      </div>
      <Button disabled={action.blocked || restricted} onClick={() => save()}>
        {copy.submit}
      </Button>
    </>
  );
}
