import { ChevronRightIcon } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { dateText } from "@/core/agent-instances/dates";
import { AIModelsRefusal } from "@/core/ai-models/api";
import { useSlow } from "@/core/ai-models/hooks";
import {
  discover,
  prioritize,
  removeKey,
  type SavedKey,
} from "@/core/ai-models/keys";
import type { ModelRow } from "@/core/ai-models/types";
import { fill, valueIn } from "@/core/connections/presentation";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { usePeople } from "@/core/people/hooks";

import { ServiceTile } from "../../connections/parts";
import { LowRow } from "../low-row";

import { shownName, type ScreenProps } from "./first-screen";
import { KeyEditor } from "./key-editor";
import { RemovalQuestion } from "./key-remove";
import { rows, useKeyCopy } from "./keys-list";
import { closeAIModelsLayer, openAIModelsLayer } from "./layer";
import { useLostRole } from "./lost-role";
import { Notices } from "./notices";

export type Details = ScreenProps & {
  item: SavedKey;
  name: string;
  layer: "detail" | "models" | "replace";
  restricted: boolean;
  failed: boolean;
  onRemoved: () => void;
  clearAdded: () => void;
};

export const hasProvider = (row: ModelRow) =>
  row.asked.some((s) => s.kind === "provider");
export const usesKey = (row: ModelRow, item: SavedKey, id?: string) =>
  row.asked.some(
    (s) =>
      s.kind === "company" &&
      s.key === item.id &&
      (id === undefined || (s.model_id ?? row.name) === id),
  );

export function useKeyAction({ refresh, onAct, failed, layer }: Details) {
  const { copy, provider, t } = useKeyCopy();
  const account = useFileActionLifetime();
  const lost = useLostRole();
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const feedback = useRef<HTMLParagraphElement>(null);
  const visit = useRef<AbortController | null>(null);
  const slow = useSlow(!!pending);
  useLayoutEffect(() => {
    const controller = new AbortController();
    visit.current = controller;
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (error) feedback.current?.focus();
  }, [error]);
  async function run<T>(
    label: string,
    send: (signal: AbortSignal) => Promise<T>,
    finish: (answer: T) => void,
    write: boolean | ((answer: T) => boolean) = true,
    refused?: (reason: AIModelsRefusal) => void,
  ) {
    const { signal } = account;
    if (pending || failed || signal.aborted) return;
    const owner = visit.current;
    const live = () => !signal.aborted && !owner?.signal.aborted;
    onAct(false);
    setError("");
    setPending(label);
    try {
      const answer = await send(signal);
      if (live()) finish(answer);
      if (
        (typeof write === "function" ? write(answer) : write) &&
        !signal.aborted
      )
        await refresh();
    } catch (reason) {
      if (signal.aborted) return;
      const role = lost(reason);
      const code = reason instanceof AIModelsRefusal ? reason.code : null;
      const changed = ["changed", "missing", "default", "last_model"].includes(
        code ?? "",
      );
      if (changed || (write && !code)) await refresh(changed);
      if (live() && reason instanceof AIModelsRefusal) refused?.(reason);
      if (live() && !changed)
        setError(
          role ??
            valueIn(copy.failure, code) ??
            valueIn(
              {
                busy: copy.busy,
                duplicate: copy.duplicate,
                invalid: layer === "models" ? copy.selectAgain : copy.invalid,
                unreadable: copy.state.needs_replacing,
                address_changed: copy.changed,
                managed: fill(copy.managed, { name: provider, provider }),
                secret: fill(copy.secret, { provider }),
                new_companies: t.aiModels.changed,
              },
              code,
            ) ??
            (!code && write
              ? t.aiModels.acts.unanswered
              : t.aiModels.acts.unavailable),
        );
    } finally {
      if (live()) setPending("");
    }
  }
  const message = error ? (
    <p role="alert" className="text-bad" ref={feedback} tabIndex={-1}>
      <span>{error}</span>
      {Object.values(copy.failure).includes(error) && (
        <span className="block">{copy.next}</span>
      )}
    </p>
  ) : pending ? (
    <p role="status">{slow ? copy.wait : pending}</p>
  ) : null;
  return { run, pending, message, setError, blocked: failed || !!pending };
}

export function KeyScreen(props: Details) {
  const { item, models, name, layer, restricted } = props;
  const { copy, provider, subject, locale, t } = useKeyCopy();
  const action = useKeyAction(props);
  const info = models.keys.find((k) => k.id === item.id);
  const owned = models.rows.filter((row) => usesKey(row, item));
  const common = owned.filter(hasProvider);
  const author = item.added_by_id;
  const person = usePeople(author ? [author] : [])
    .get(author ?? "")
    ?.person?.name?.trim();
  const [notice, setNotice] = useState("");
  const [looked, setLooked] = useState("");
  const [fresh, mark] = useState<string[]>([]);
  const [asking, ask] = useState(false);
  const [target, setTarget] = useState("");
  const remove = useRef<HTMLButtonElement>(null);
  const list = (names: string[]) => new Intl.ListFormat(locale).format(names);
  const status = item.address_changed
    ? restricted
      ? copy.changedManaged
      : copy.changed
    : item.readable === false || info?.state === "needs_replacing"
      ? restricted
        ? copy.unreadable
        : copy.state.needs_replacing
      : info
        ? copy.state[info.state]
        : t.aiModels.load.failed;
  function begin(target: string) {
    props.clearAdded();
    setTarget(target);
    setNotice("");
    action.setError("");
  }
  function look() {
    begin("look");
    setLooked("");
    void action.run(
      copy.looking,
      (signal) => discover(item, props.context.language, signal),
      (answer) => {
        const names = answer.models
          .filter((m) => answer.new.includes(m.id))
          .map((m) => m.name ?? m.id);
        mark((previous) => [...new Set([...previous, ...answer.new])]);
        setLooked(
          answer.since === null
            ? fill(copy.reaches, { n: answer.reached })
            : names.length
              ? fill(copy.found, { n: names.length, names: list(names) })
              : fill(copy.unchanged, { day: dateText(answer.since, locale) }),
        );
      },
      false,
    );
  }
  function link(label: string, onClick: () => void, state?: string) {
    return (
      <LowRow
        name={
          <button
            type="button"
            aria-disabled={action.blocked}
            className="control-target text-start after:absolute after:inset-0 after:z-10"
            onClick={() => {
              if (!action.blocked) onClick();
            }}
          >
            {label}
          </button>
        }
        state={state && <span role="status">{state}</span>}
        control={<ChevronRightIcon className="size-4" aria-hidden />}
      />
    );
  }
  if (layer !== "detail")
    return (
      <KeyEditor
        {...props}
        fresh={fresh}
        finish={(message) => {
          mark([]);
          setLooked("");
          setNotice(message);
          closeAIModelsLayer();
        }}
      />
    );
  const logo = item.provider ? models.model_providers[item.provider] : null;
  const day = dateText(item.added_at ?? null, locale);
  return (
    <>
      {notice && <p role="status">{notice}</p>}
      <div className="text-muted-foreground flex items-center gap-2 text-xs">
        {logo && <ServiceTile {...logo} />}
        <p>
          <span className={info?.state === "working" ? "text-ok" : "text-warn"}>
            {fill(status, { provider })}
          </span>
          {item.last_four && (
            <> · {fill(copy.ends, { four: item.last_four })}</>
          )}
          {item.added_at && (
            <>
              {" "}
              ·{" "}
              {person
                ? fill(copy.by, { person, day })
                : fill(copy.date, { day })}
            </>
          )}
        </p>
      </div>
      <Notices
        {...props}
        keyId={item.id}
        blocked={action.blocked}
        replace={() => {
          begin("");
          openAIModelsLayer("replace");
        }}
      />
      <ul className={rows}>
        {link(
          copy.models,
          () => {
            begin("");
            openAIModelsLayer("models");
          },
          owned.map(shownName).join(locale === "zh-CN" ? "、" : ", "),
        )}
      </ul>
      {models.rows.some(hasProvider) && (
        <>
          <ul className={`${rows} [&>li>div]:items-start`}>
            <LowRow
              name={copy.priority}
              state={
                common.length
                  ? fill(item.first ? copy.preferred : copy.standard, {
                      models: list(common.map(shownName)),
                      name,
                      provider,
                    })
                  : fill(copy.noOverlap, { name: subject })
              }
              control={
                common.length > 0 && (
                  <Switch
                    checked={!!item.first}
                    aria-label={copy.priority}
                    aria-disabled={action.blocked}
                    onCheckedChange={() => {
                      if (action.blocked) return;
                      begin("first");
                      void action.run(
                        t.aiModels.acts.working,
                        (signal) => prioritize(item, signal),
                        () => undefined,
                      );
                    }}
                  />
                )
              }
            />
          </ul>
          {target === "first" && action.message}
        </>
      )}
      <ul className={rows}>
        {link(copy.discover, look, looked)}
        {!restricted &&
          !models.notices.some(
            (n) =>
              n.key?.id === item.id &&
              [
                "company_key_refused",
                "company_key_moved",
                "company_key_unreadable",
              ].includes(n.kind),
          ) &&
          link(copy.replace, () => {
            begin("");
            openAIModelsLayer("replace");
          })}
      </ul>
      {target === "look" && action.message}
      <Button
        variant="destructive"
        className="h-auto w-full whitespace-normal"
        ref={remove}
        disabled={action.blocked}
        onClick={() => {
          begin("remove");
          ask(true);
        }}
      >
        {copy.remove}
      </Button>
      {target === "remove" && action.message}
      <p className="text-muted-foreground text-xs">
        {fill(copy.destinationLine, { name })}
      </p>
      {asking && (
        <RemovalQuestion
          {...props}
          focus={remove}
          close={() => ask(false)}
          confirm={(last) => {
            ask(false);
            void action.run(
              t.aiModels.acts.working,
              (signal) => removeKey(item, last, signal),
              () => {
                props.onRemoved();
                closeAIModelsLayer();
              },
            );
          }}
        />
      )}
    </>
  );
}
