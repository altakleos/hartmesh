"use client";

import { useQuery } from "@tanstack/react-query";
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
import {
  getSynthDefinition,
  type SynthDefinition,
} from "@/core/agent-instances/synths";
import type { AgentModelSettings } from "@/core/agents/types";
import { awaitAbortable } from "@/core/api/abort";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useModels } from "@/core/models/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";

import { MAX_BRIEF } from "./brief-step";
import { useLifecycleActions } from "./lifecycle-actions";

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
}: {
  disabled: boolean;
  onBusy: (busy: boolean) => void;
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
}: {
  definition: SynthDefinition;
  disabled: boolean;
  onBusy: (busy: boolean) => void;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t } = useI18n();
  const copy = t.agentInstances;
  const settings = t.synths.settings;
  const { models } = useModels();
  const id = useId();
  const captureSignal = useSpaceActionSignal();
  const [brief, setBrief] = useState(definition.brief);
  const [initial] = useState(() => startingModel(definition.settings));
  const [draft, setDraft] = useState(initial);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  useEffect(() => () => onBusy(false), [onBusy]);
  const [error, setError] = useState<string>();
  const tooLong = Array.from(brief).length > MAX_BRIEF;
  const modelChanged = JSON.stringify(draft) !== JSON.stringify(initial);
  const changed = brief !== definition.brief || modelChanged;
  const frozen = disabled || busy;
  const selected = resolveEffectiveModel(models, draft.model);
  const thinks = selected?.supports_thinking ?? false;
  const reasons = selected?.supports_reasoning_effort ?? false;

  async function apply() {
    if (
      frozen ||
      busyRef.current ||
      !changed ||
      tooLong ||
      !actions.canApply("adopt")
    )
      return;
    const numbers = parseAgentModelSettingsDraft({
      temperature: draft.temperature,
      maxTokens: draft.maxTokens,
    });
    if (!numbers.ok) {
      setError(
        numbers.error === "temperature"
          ? t.agents.settingsInvalidTemperature
          : t.agents.settingsInvalidMaxTokens,
      );
      return;
    }
    const owner = captureSignal();
    busyRef.current = true;
    setBusy(true);
    onBusy(true);
    setError(undefined);
    try {
      // A setting that is not sent keeps its value.
      await awaitAbortable(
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
    } catch {
      if (!owner.aborted) setError(copy.create.briefFailed);
    } finally {
      if (!owner.aborted) {
        busyRef.current = false;
        setBusy(false);
        onBusy(false);
      }
    }
  }

  return (
    <section className="space-y-3">
      <label htmlFor={`${id}-brief`} className="font-medium">
        {t.synths.create.brief}
      </label>
      {error && <p role="alert">{error}</p>}
      <Textarea
        id={`${id}-brief`}
        className="min-h-36"
        disabled={frozen}
        value={brief}
        aria-describedby={`${id}-help`}
        onChange={(event) => setBrief(event.target.value)}
      />
      <div
        id={`${id}-help`}
        className="text-muted-foreground space-y-2 text-sm"
      >
        <p>{settings.briefMemoryHelp(instance.name)}</p>
        {instance.sharing === "shared" && (
          <p>{settings.briefKeepHelp(instance.name)}</p>
        )}
      </div>
      {tooLong && <p role="alert">{copy.create.briefTooLong}</p>}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm">
          <span className="block">{t.agents.settingsModel}</span>
          <select
            className="border-input bg-background w-full rounded-md border p-2"
            value={draft.model}
            disabled={frozen}
            onChange={(event) =>
              setDraft({ ...draft, model: event.target.value })
            }
          >
            <option value={DEFAULT_MODEL_VALUE}>
              {t.agents.settingsModelDefault}
            </option>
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
          <span className="block">{t.agents.settingsTemperature}</span>
          <Input
            type="number"
            min={0}
            max={2}
            step={0.1}
            disabled={frozen}
            value={draft.temperature}
            placeholder={t.agents.settingsInherit}
            onChange={(event) =>
              setDraft({ ...draft, temperature: event.target.value })
            }
          />
        </label>
        <label className="space-y-1 text-sm">
          <span className="block">{t.agents.settingsMaxTokens}</span>
          <Input
            type="number"
            min={1}
            max={MAX_AGENT_OUTPUT_TOKENS}
            step={1}
            disabled={frozen}
            value={draft.maxTokens}
            placeholder={t.agents.settingsMaxTokensPlaceholder}
            onChange={(event) =>
              setDraft({ ...draft, maxTokens: event.target.value })
            }
          />
        </label>
        {thinks && (
          <label className="space-y-1 text-sm">
            <span className="block">{t.agents.settingsThinking}</span>
            <select
              className="border-input bg-background w-full rounded-md border p-2"
              value={draft.thinking}
              disabled={frozen}
              onChange={(event) =>
                setDraft({
                  ...draft,
                  thinking: event.target.value as ThinkingSelection,
                })
              }
            >
              <option value={INHERIT_VALUE}>{t.agents.settingsInherit}</option>
              <option value="on">{t.agents.settingsThinkingOn}</option>
              <option value="off">{t.agents.settingsThinkingOff}</option>
            </select>
          </label>
        )}
        {reasons && (
          <label className="space-y-1 text-sm">
            <span className="block">{t.agents.settingsReasoningEffort}</span>
            <select
              className="border-input bg-background w-full rounded-md border p-2"
              value={draft.effort}
              disabled={frozen}
              onChange={(event) =>
                setDraft({ ...draft, effort: event.target.value })
              }
            >
              <option value={INHERIT_VALUE}>{t.agents.settingsInherit}</option>
              {EFFORTS.map((effort) => (
                <option key={effort} value={effort}>
                  {effort}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <p>{copy.settings.briefNote(instance.name)}</p>
      <Button
        type="button"
        disabled={frozen || !changed || tooLong}
        onClick={() => void apply()}
      >
        {settings.saveBrief}
      </Button>
      {actions.lastApplied?.body.action === "adopt" &&
        actions.lastApplied.purpose !== "memory" && (
          <p role="status">{copy.settings.briefApplied}</p>
        )}
    </section>
  );
}
