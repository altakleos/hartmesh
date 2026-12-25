"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  INHERIT_VALUE,
  MAX_AGENT_OUTPUT_TOKENS,
  parseAgentModelSettingsDraft,
  resolveEffectiveModel,
  DEFAULT_MODEL_VALUE,
  selectionToThinkingEnabled,
  thinkingEnabledToSelection,
  type ThinkingSelection,
} from "@/components/workspace/agents/agent-settings-dialog-helpers";
import { InstanceApiError } from "@/core/agent-instances/api";
import {
  getSynthDefinition,
  type SynthDefinition,
} from "@/core/agent-instances/synths";
import type { AgentModelSettings } from "@/core/agents/types";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { synthSettingsTranslations } from "@/core/i18n/locales/synth-settings";
import { useModels } from "@/core/models/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { MAX_BRIEF } from "./brief-step";
import {
  LifecycleFailure,
  useLifecycleActions,
  useLifecycleModal,
} from "./lifecycle-actions";
import { NARROW_BUTTON } from "./narrow-button";

const EFFORTS = ["low", "medium", "high"];

/** One read of the current brief serves the editor, the header and the memory switch. */
export function useDefinition(enabled = true) {
  const { instance } = useLifecycleActions();
  const { user } = useAuth();
  return useQuery({
    queryKey: [
      "agent-instances",
      user?.id,
      user?.system_role,
      user?.permissions,
      instance.id,
      "definition",
      instance.definition_revision,
      instance.access,
    ],
    queryFn: ({ signal }) => getSynthDefinition(instance.id, signal),
    enabled,
    retry: false,
  });
}

export function BriefSettings({
  disabled,
  onBusy,
  visible = true,
}: {
  disabled: boolean;
  onBusy: (busy: boolean) => void;
  visible?: boolean;
}) {
  const { t } = useI18n();
  const definition = useDefinition();
  if (definition.isPending)
    return <p role="status">{t.agentInstances.loading}</p>;
  if (definition.isError)
    return (
      <div role="alert">
        <p>{t.agentInstances.create.briefFailed}</p>
        <Button type="button" onClick={() => void definition.refetch()}>
          {t.agentInstances.refresh}
        </Button>
      </div>
    );
  return (
    <BriefEditor
      key={definition.data.revision}
      definition={definition.data}
      disabled={disabled}
      onBusy={onBusy}
      visible={visible}
    />
  );
}

function text(value: unknown) {
  return typeof value === "string" ? value : null;
}

function startingModel(settings: SynthDefinition["settings"]) {
  const numbers = (settings.model_settings ?? {}) as AgentModelSettings;
  return {
    model: text(settings.model) ?? DEFAULT_MODEL_VALUE,
    temperature: numbers.temperature == null ? "" : String(numbers.temperature),
    maxTokens: numbers.max_tokens == null ? "" : String(numbers.max_tokens),
    thinking: thinkingEnabledToSelection(
      typeof settings.thinking_enabled === "boolean"
        ? settings.thinking_enabled
        : null,
    ),
    effort: text(settings.reasoning_effort) ?? INHERIT_VALUE,
  };
}

function BriefEditor({
  definition,
  disabled,
  onBusy,
  visible,
}: {
  definition: SynthDefinition;
  disabled: boolean;
  onBusy: (busy: boolean) => void;
  visible: boolean;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t, locale } = useI18n();
  const copy = t.agentInstances;
  const settings = t.synths.settings;
  const words = synthSettingsTranslations(locale);
  const { models } = useModels();
  const id = useId();
  const captureSignal = useSpaceActionSignal();
  const [brief, setBrief] = useState(definition.brief);
  const [initial] = useState(() => startingModel(definition.settings));
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const briefField = useRef<HTMLTextAreaElement>(null);
  const temperatureField = useRef<HTMLInputElement>(null);
  const tokensField = useRef<HTMLInputElement>(null);
  const advanced = useRef<HTMLDetailsElement>(null);
  useEffect(() => () => onBusy(false), [onBusy]);
  const [error, setError] = useState<string>();
  const [invalid, setInvalid] = useState<
    "brief" | "temperature" | "max_tokens"
  >();
  const [unchangedSaved, setUnchangedSaved] = useState(false);
  const [refused, setRefused] = useState(false);
  const tooLong = Array.from(brief).length > MAX_BRIEF;
  const modelChanged = JSON.stringify(draft) !== JSON.stringify(initial);
  const changed = brief !== definition.brief || modelChanged;
  const retrying =
    actions.receipt?.purpose === "brief" &&
    actions.receipt.phase === "unconfirmed";
  const namedRefusal =
    refused &&
    actions.failure instanceof InstanceApiError &&
    !!actions.failure.reason;
  const canSave =
    !disabled &&
    !busy &&
    actions.canApply("adopt") &&
    (!actions.pending || retrying);
  const frozen = disabled || busy || actions.pending;
  useLifecycleModal(visible && (retrying || refused));
  const selected = resolveEffectiveModel(models, draft.model);
  const thinks = selected?.supports_thinking ?? false;
  const reasons = selected?.supports_reasoning_effort ?? false;

  async function apply() {
    if (!canSave || busyRef.current) return;
    if (retrying) {
      setRefused((await actions.retry()) === "refused");
      return;
    }
    setRefused(false);
    setError(undefined);
    if (tooLong) {
      setInvalid("brief");
      setError(copy.create.briefTooLong);
      briefField.current?.focus({ preventScroll: true });
      return;
    }
    if (!changed) {
      setUnchangedSaved(true);
      return;
    }
    const numbers = parseAgentModelSettingsDraft({
      temperature: draft.temperature,
      maxTokens: draft.maxTokens,
    });
    if (!numbers.ok) {
      setInvalid(
        numbers.error === "temperature" ? "temperature" : "max_tokens",
      );
      setError(
        numbers.error === "temperature"
          ? t.agents.settingsInvalidTemperature
          : t.agents.settingsInvalidMaxTokens,
      );
      if (advanced.current) advanced.current.open = true;
      const field =
        numbers.error === "temperature" ? temperatureField : tokensField;
      field.current?.focus({ preventScroll: true });
      return;
    }
    const owner = captureSignal();
    busyRef.current = true;
    setBusy(true);
    onBusy(true);
    setError(undefined);
    try {
      // A setting that is not sent keeps its value.
      const outcome = await awaitAbortable(
        actions.change(
          {
            action: "adopt",
            brief,
            settings: modelChanged
              ? {
                  model:
                    draft.model === DEFAULT_MODEL_VALUE ? null : draft.model,
                  model_settings: numbers.modelSettings,
                  thinking_enabled: thinks
                    ? selectionToThinkingEnabled(draft.thinking)
                    : null,
                  reasoning_effort:
                    reasons && draft.effort !== INHERIT_VALUE
                      ? draft.effort
                      : null,
                }
              : {},
            only_if_idle: true,
          },
          "brief",
        ),
        owner,
      );
      setRefused(outcome === "refused");
    } catch {
      if (!owner.aborted) setRefused(true);
    } finally {
      if (!owner.aborted) {
        busyRef.current = false;
        setBusy(false);
        onBusy(false);
      }
    }
  }

  const saved =
    unchangedSaved ||
    (actions.lastApplied?.body.action === "adopt" &&
      actions.lastApplied.purpose === "brief");
  function edit() {
    setError(undefined);
    setInvalid(undefined);
    setRefused(false);
    setUnchangedSaved(false);
  }
  return (
    <section className="space-y-3">
      <label htmlFor={`${id}-brief`} className="sr-only">
        {t.synths.create.brief}
      </label>
      <Textarea
        id={`${id}-brief`}
        ref={briefField}
        className="field-sizing-fixed min-h-[230px] text-base"
        disabled={frozen}
        value={brief}
        aria-invalid={invalid === "brief" || undefined}
        aria-describedby={`${id}-help${invalid === "brief" ? ` ${id}-invalid` : ""}`}
        onChange={(event) => {
          edit();
          setBrief(event.target.value);
        }}
      />
      {invalid === "brief" && (
        <p id={`${id}-invalid`} role="alert">
          {error}
        </p>
      )}
      <div
        id={`${id}-help`}
        className="text-muted-foreground space-y-2 text-sm leading-snug"
      >
        <p>{words.briefMemory(instance.name)}</p>
        {instance.sharing === "shared" && (
          <p>{settings.briefKeepHelp(instance.name)}</p>
        )}
      </div>
      <details ref={advanced} className="group space-y-3">
        <summary className="control-target flex cursor-pointer list-none items-center gap-2 rounded-sm text-sm font-semibold wrap-anywhere [&::-webkit-details-marker]:hidden">
          <ChevronRight aria-hidden className="size-4 group-open:rotate-90" />
          {words.advanced}
        </summary>
        <p className="text-muted-foreground text-sm">{words.advancedHelp}</p>
        <div className="grid grid-cols-1 gap-3">
          <label className="space-y-1 text-sm">
            <span className="block">{words.model}</span>
            <select
              data-theme-part="field"
              className="control-target border-input bg-background w-full rounded-md border p-2"
              value={draft.model}
              disabled={frozen}
              onChange={(event) => {
                edit();
                setDraft({ ...draft, model: event.target.value });
              }}
            >
              <option value={DEFAULT_MODEL_VALUE}>{words.defaultModel}</option>
              {draft.model !== DEFAULT_MODEL_VALUE &&
                !models.some((model) => model.name === draft.model) && (
                  <option value={draft.model}>{draft.model}</option>
                )}
              {models.map((model) => (
                <option key={model.name} value={model.name}>
                  {model.display_name || model.name}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-sm">
            <span className="block">{words.variation}</span>
            <Input
              ref={temperatureField}
              type="number"
              min={0}
              max={2}
              step={0.1}
              disabled={frozen}
              value={draft.temperature}
              placeholder={words.defaultNumber}
              aria-invalid={invalid === "temperature" || undefined}
              aria-describedby={`${id}-variation${invalid === "temperature" ? ` ${id}-invalid` : ""}`}
              onChange={(event) => {
                edit();
                setDraft({ ...draft, temperature: event.target.value });
              }}
            />
          </label>
          <p id={`${id}-variation`} className="text-muted-foreground text-sm">
            {words.variationHelp}
          </p>
          {invalid === "temperature" && (
            <p id={`${id}-invalid`} role="alert">
              {error}
            </p>
          )}
          <label className="space-y-1 text-sm">
            <span className="block">{words.longest}</span>
            <Input
              ref={tokensField}
              type="number"
              min={1}
              max={MAX_AGENT_OUTPUT_TOKENS}
              step={1}
              disabled={frozen}
              value={draft.maxTokens}
              placeholder={words.defaultNumber}
              aria-invalid={invalid === "max_tokens" || undefined}
              aria-describedby={`${id}-tokens${invalid === "max_tokens" ? ` ${id}-invalid` : ""}`}
              onChange={(event) => {
                edit();
                setDraft({ ...draft, maxTokens: event.target.value });
              }}
            />
          </label>
          <p id={`${id}-tokens`} className="text-muted-foreground text-sm">
            {words.longestHelp}
          </p>
          {invalid === "max_tokens" && (
            <p id={`${id}-invalid`} role="alert">
              {error}
            </p>
          )}
          {thinks && (
            <label className="space-y-1 text-sm">
              <span className="block">{t.agents.settingsThinking}</span>
              <select
                data-theme-part="field"
                className="control-target border-input bg-background w-full rounded-md border p-2"
                value={draft.thinking}
                disabled={frozen}
                onChange={(event) =>
                  setDraft({
                    ...draft,
                    thinking: event.target.value as ThinkingSelection,
                  })
                }
              >
                <option value={INHERIT_VALUE}>
                  {t.agents.settingsInherit}
                </option>
                <option value="on">{t.agents.settingsThinkingOn}</option>
                <option value="off">{t.agents.settingsThinkingOff}</option>
              </select>
            </label>
          )}
          {reasons && (
            <label className="space-y-1 text-sm">
              <span className="block">{t.agents.settingsReasoningEffort}</span>
              <select
                data-theme-part="field"
                className="control-target border-input bg-background w-full rounded-md border p-2"
                value={draft.effort}
                disabled={frozen}
                onChange={(event) =>
                  setDraft({ ...draft, effort: event.target.value })
                }
              >
                <option value={INHERIT_VALUE}>
                  {t.agents.settingsInherit}
                </option>
                {EFFORTS.map((effort) => (
                  <option key={effort} value={effort}>
                    {effort}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      </details>
      <p>{copy.settings.briefNote(instance.name)}</p>
      {retrying ? (
        <p role="alert">{copy.unconfirmed}</p>
      ) : namedRefusal ? (
        <LifecycleFailure error={actions.failure} />
      ) : refused ? (
        <p role="alert">{copy.create.briefFailed}</p>
      ) : error && !invalid ? (
        <p role="alert">{error}</p>
      ) : null}
      <div className="@container">
        <Button
          type="button"
          className={NARROW_BUTTON}
          disabled={!canSave}
          onClick={() => void apply()}
        >
          {retrying || (refused && !namedRefusal)
            ? copy.retry
            : settings.saveBrief}
        </Button>
      </div>
      {saved && <p role="status">{copy.settings.briefApplied}</p>}
    </section>
  );
}
