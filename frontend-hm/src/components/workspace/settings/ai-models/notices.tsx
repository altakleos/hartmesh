import { useQuery } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { AIModelsRefusal, checkNotice } from "@/core/ai-models/api";
import { useSlow } from "@/core/ai-models/hooks";
import { loadKeyProviders } from "@/core/ai-models/keys";
import { byStart, noticeText } from "@/core/ai-models/notices";
import type { AIModels, ModelNotice } from "@/core/ai-models/types";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features/hooks";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";

import { closeSettingsLayers } from "../settings-dialog-store";

import type { ScreenProps } from "./first-screen";
import { openAIModelsLayer } from "./layer";
import { Notice } from "./notice";

type Props = ScreenProps & {
  restricted: boolean;
  blocked?: boolean;
  keyId?: string;
  replace: (id: string) => void;
};

type Result = { models: AIModels; message: string };

export function Notices(props: Props) {
  const { models, keyId } = props;
  const [result, setResult] = useState<Result | null>(null);
  const restored = result?.models === models ? result.message : "";
  const root = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (restored)
      root.current?.closest('[role="dialog"]')?.querySelector("h1")?.focus();
  }, [restored]);
  const items = byStart(
    models.notices.filter((n) => {
      if (!keyId) return true;
      if (n.key?.kind !== "company") return false;
      if (n.key.id) return n.key.id === keyId;
      return (
        n.kind === "model_gone" &&
        models.rows.some(
          (row) =>
            n.models?.includes(row.name) &&
            row.asked.some(
              (a) =>
                a.kind === "company" &&
                a.key === keyId &&
                a.model_provider === n.key?.model_provider,
            ),
        )
      );
    }),
  );
  if (!items.length && !restored) return null;
  return (
    <div className="space-y-3" ref={root}>
      {restored && (
        <p role="status" className="text-ok text-sm [overflow-wrap:anywhere]">
          {restored}
        </p>
      )}
      {items.map((item) => (
        <Issue key={item.id} {...props} item={item} report={setResult} />
      ))}
    </div>
  );
}

function useAddOffer(enabled: boolean) {
  const { user } = useAuth();
  const { t } = useI18n();
  const explanation = useRef<HTMLDivElement>(null);
  const catalog = useQuery({
    queryKey: ["key-providers", user?.id, "notice"],
    enabled,
    // A paused query would never start the deadline, even on manual retry.
    networkMode: "always",
    // An optional lookup must eventually yield to the recovery controls.
    queryFn: ({ signal }) =>
      loadKeyProviders(AbortSignal.any([signal, AbortSignal.timeout(20_000)])),
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    gcTime: 0,
  });
  const slow = useSlow(catalog.isFetching);
  const offer =
    enabled &&
    catalog.isSuccess &&
    catalog.data.providers.some((p) => p.name.trim());
  const placingActions = enabled && catalog.isPending;
  const feedback =
    enabled &&
    (catalog.isError ? (
      <div role="alert" className="space-y-2">
        <Button
          type="button"
          variant="outline"
          className="h-auto max-w-full [overflow-wrap:anywhere] whitespace-normal"
          onClick={() => {
            explanation.current?.focus({ preventScroll: true });
            void catalog.refetch();
          }}
        >
          {t.aiModels.load.retry}
        </Button>
        <p>{t.aiModels.load.failed}</p>
      </div>
    ) : (
      placingActions && (
        <p role="status">
          {slow ? t.aiModels.company.wait : t.aiModels.load.loading}
        </p>
      )
    ));
  return { offer, feedback, placingActions, explanation };
}

function Issue(
  props: Props & { item: ModelNotice; report: (result: Result | null) => void },
) {
  const { item, context, models, keyId, refresh, report, onAct } = props;
  const { supportURL } = useBranding();
  const { locale } = useI18n();
  const { signal } = useFileActionLifetime();
  const { copy } = context;
  const words = copy.notices;
  const { kind, key } = item;
  const text = noticeText(item, models.rows, context, locale);
  const { say } = text;
  const restricted = props.restricted || item.provider_keeps_keys;
  const contact =
    kind === "provider_key_limit" ||
    kind === "provider_key_unanswered" ||
    (kind === "unknown_refusal" && key?.kind === "provider");
  const link = contact && context.provider && supportURL;
  const replacement =
    kind === "company_key_refused" ||
    kind === "company_key_moved" ||
    kind === "company_key_unreadable";
  const gone = kind === "model_gone";
  const chosen =
    gone && models.rows.some((r) => r.default && item.models?.includes(r.name));
  const { offer, feedback, placingActions, explanation } = useAddOffer(
    !!item.nobody_can_reply &&
      !restricted &&
      !models.keys.length &&
      !context.keys.length,
  );
  function advice() {
    switch (kind) {
      case "company_key_limit":
        return say(words.credit);
      case "company_key_refused":
        return say(restricted ? words.managed : words.replace);
      case "company_key_unreadable":
        return say(
          restricted
            ? copy.company.unreadable
            : copy.company.state.needs_replacing,
        );
      case "company_key_moved":
        return say(
          restricted ? copy.company.changedManaged : copy.company.changed,
        );
      case "unknown_refusal":
        return contact ? words.noReason : say(words.reason);
      case "model_gone":
        return chosen ? words.choose : words.switchOff;
    }
  }
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState("");
  const slow = useSlow(pending);
  async function check() {
    if (signal.aborted || pending || props.blocked) return;
    report(null);
    onAct(false);
    setError("");
    setResult("");
    setPending(true);
    try {
      const answer = await checkNotice(item.id, signal);
      if (signal.aborted) return;
      const fresh = await refresh();
      if (!fresh || signal.aborted) return;
      if (!fresh.notices.some((n) => n.id === item.id)) {
        // An unreadable key can disappear from the list without a probe.
        // Only the new state can distinguish replacement from removal.
        const works =
          key?.kind === "company" && !gone
            ? fresh.keys.some(
                (k) => k.id === key.id && k.state === "working",
              ) &&
              !fresh.notices.some(
                (n) => n.key?.kind === "company" && n.key.id === key.id,
              )
            : answer.checks.length > 0 && answer.checks.every((c) => c.works);
        report({
          models: fresh,
          message: works ? text.restored : copy.changed,
        });
      } else {
        const date = new Date(answer.checks.at(-1)?.at ?? Date.now());
        setResult(text.checked(text.clock(date)));
      }
    } catch (e) {
      if (signal.aborted) return;
      const code = e instanceof AIModelsRefusal ? e.code : null;
      if (code === "missing" || code === "changed") await refresh(true);
      else setError(code === "busy" ? copy.company.busy : words.failed);
    } finally {
      setPending(false);
    }
  }
  const instruction = advice();
  const when = text.since();
  const paragraphs = [
    when,
    ...text.meanwhile(),
    instruction,
    offer && words.tryKey,
    contact && !link && (context.provider ? say(words.ask) : words.askUnnamed),
  ].filter(Boolean);
  const button = "h-auto max-w-full whitespace-normal [overflow-wrap:anywhere]";
  return (
    <Notice title={text.title} failed={kind === "company_key_refused"}>
      <div
        ref={explanation}
        tabIndex={item.nobody_can_reply ? -1 : undefined}
        className={
          item.nobody_can_reply
            ? "min-h-[var(--control-target-size)]"
            : undefined
        }
      >
        {/* After a retry, leave text under the pointer, never another action. */}
        {feedback}
        {paragraphs.map((paragraph, i) => (
          <p
            key={i}
            className={
              i === 0 && when && !item.nobody_can_reply ? "text-sm" : "inline"
            }
          >
            {paragraph}{" "}
          </p>
        ))}
      </div>
      {!placingActions && (
        <div className="flex flex-wrap items-center gap-2">
          {link && (
            <Button asChild variant="outline" className={button}>
              <a href={link} target="_blank" rel="noopener noreferrer">
                {say(words.contact)}
              </a>
            </Button>
          )}
          {offer && (
            <Button
              type="button"
              variant="outline"
              className={button}
              data-lead="add"
              onClick={() => openAIModelsLayer("add")}
            >
              {copy.noModel.button}
            </Button>
          )}
          {keyId && gone && !chosen && (
            <Button
              type="button"
              variant="outline"
              className={button}
              onClick={() => closeSettingsLayers()}
            >
              {copy.company.back}
            </Button>
          )}
          {replacement && !restricted && key?.id && (
            <Button
              type="button"
              disabled={props.blocked}
              className={button}
              onClick={() => props.replace(key.id!)}
            >
              {copy.company.replace}
            </Button>
          )}
          {(chosen || kind === "default_unanswered") && (
            <Button
              type="button"
              variant="outline"
              className={button}
              onClick={() => {
                const go = () => {
                  if (!signal.aborted) openAIModelsLayer("default");
                };
                if (keyId) closeSettingsLayers(go);
                else go();
              }}
            >
              {copy.lead.default}
            </Button>
          )}
          <Button
            type="button"
            variant="outline"
            className={button}
            aria-disabled={pending || props.blocked}
            onClick={() => void check()}
          >
            {pending ? copy.company.checking : words.check}
          </Button>
        </div>
      )}
      <p role="status" className="empty:hidden">
        {slow ? copy.company.wait : result}
      </p>
      {error && (
        <p role="alert" className="text-bad">
          {error}
        </p>
      )}
    </Notice>
  );
}
