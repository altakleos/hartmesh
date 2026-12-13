"use client";

import { useSearchParams } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import {
  TelegramInstanceConnect,
  TelegramInstanceNote,
  TelegramInstanceState,
  useInstanceTelegram,
} from "@/components/workspace/telegram/instance-controls";
import { TelegramPolicySection } from "@/components/workspace/telegram/policy-section";
import { readSynthAddress } from "@/core/agent-instances/addresses";
import * as api from "@/core/agent-instances/api";
import { agentBlock } from "@/core/agent-instances/presentation";
import { isOwner } from "@/core/agent-instances/synths";
import { awaitAbortable } from "@/core/api/abort";
import { useAgentInstances, useTelegram } from "@/core/features";
import { useI18n } from "@/core/i18n/hooks";
import { useSpaceActionSignal } from "@/core/spaces/lifetime";
import { telegramNeedsCompanySetup } from "@/core/telegram-bots/rows";

import { AgentAvailabilityNotice } from "./agent-header";
import { BriefSettings } from "./brief-settings";
import { DeleteAgentDialog } from "./delete-agent-dialog";
import {
  ConnectionDisclosure,
  ConnectionsReadOnly,
  OwnerConnections,
} from "./instance-connections";
import {
  LifecycleFailure,
  useLifecycleActions,
  useLifecycleModal,
} from "./lifecycle-actions";
import { MemorySection } from "./memory-tab";
import { PeopleSection } from "./people-section";
import { PersonalConnections } from "./personal-connections";

/** An address may name the section to show. */
function Section({
  id,
  heading,
  children,
}: {
  id: "people" | "connections" | "my-connections" | "memory" | "telegram";
  heading?: string;
  children: React.ReactNode;
}) {
  const search = useSearchParams();
  const wanted = readSynthAddress(search).section === id;
  const element = useRef<HTMLElement>(null);
  useEffect(() => {
    if (wanted) element.current?.scrollIntoView?.({ block: "start" });
  }, [wanted]);
  return (
    <section
      ref={element}
      id={`synth-${id}`}
      aria-label={heading}
      className="space-y-3"
    >
      {heading && <h3 className="text-lg font-medium">{heading}</h3>}
      {children}
    </section>
  );
}

export function SettingsTab({ brief }: { brief?: string }) {
  const { instance } = useLifecycleActions();
  return isOwner(instance) ? (
    <OwnerSettings />
  ) : (
    <SharedSettings brief={brief} />
  );
}

/** People with shared access manage their own service grants here. */
function SharedSettings({ brief }: { brief?: string }) {
  const { instance, refresh } = useLifecycleActions();
  const { t } = useI18n();
  const copy = t.agentInstances;
  return (
    <section className="space-y-5">
      <h2 className="text-lg font-medium">{copy.tabs.settings}</h2>
      {brief !== undefined && (
        <section className="space-y-2">
          <h3 className="text-lg font-medium">{t.synths.create.brief}</h3>
          <p className="wrap-anywhere whitespace-pre-wrap">{brief}</p>
        </section>
      )}
      <Section id="people">
        <PeopleSection instance={instance} changed={() => void refresh()} />
      </Section>
      <Section id="connections" heading={copy.connections.heading}>
        <ConnectionsReadOnly instance={instance} />
        <SettingsConnectionDisclosure />
      </Section>
      <Section id="my-connections" heading={t.connections.synth.heading}>
        <PersonalConnections instance={instance} />
      </Section>
      <p>{copy.settings.automatic(instance.name)}</p>
      <SettingsTelegram />
    </section>
  );
}

function OwnerSettings() {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const feature = useAgentInstances();
  const { t } = useI18n();
  const copy = t.agentInstances;
  const id = useId();
  const captureSignal = useSpaceActionSignal();
  const [name, setName] = useState(instance.name);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);
  const [error, setError] = useState<string>();
  const [renamed, setRenamed] = useState(false);
  const capturedRename = useRef<{ generation: number; name: string } | null>(
    null,
  );
  const [unconfirmed, setUnconfirmed] = useState(false);
  const [pausing, setPausing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const block = agentBlock(instance, feature);
  const [briefBusy, setBriefBusy] = useState(false);
  const disabled =
    !actions.canManage || actions.pending || actions.busy || busy || briefBusy;
  const unavailable = disabled || !!block;
  useEffect(() => {
    if (!busyRef.current && !capturedRename.current) setName(instance.name);
  }, [instance.name]);
  async function rename() {
    if (disabled || busyRef.current) return;
    const value = name.trim();
    if (!capturedRename.current && (!value || Array.from(value).length > 128)) {
      setError(copy.create.nameInvalid);
      return;
    }
    capturedRename.current ??= { generation: instance.generation, name: value };
    const body = capturedRename.current;
    const owner = captureSignal();
    busyRef.current = true;
    setBusy(true);
    setError(undefined);
    setRenamed(false);
    try {
      await awaitAbortable(
        api.renameInstance(instance.id, body.generation, body.name, owner),
        owner,
      );
      owner.throwIfAborted();
      capturedRename.current = null;
      setUnconfirmed(false);
      setRenamed(true);
      void actions.refresh();
    } catch (failure) {
      if (owner.aborted) return;
      if (failure instanceof api.InstanceApiError) {
        capturedRename.current = null;
        setUnconfirmed(false);
        setError(copy.operationError);
      } else setUnconfirmed(true);
    } finally {
      if (!owner.aborted) {
        busyRef.current = false;
        setBusy(false);
      }
    }
  }
  return (
    <section className="space-y-8">
      <h2 className="text-lg font-medium">{copy.tabs.settings}</h2>
      {block && <AgentAvailabilityNotice instance={instance} block={block} />}
      <div className="space-y-2">
        <label htmlFor={`${id}-name`}>{copy.name}</label>
        <Input
          id={`${id}-name`}
          value={name}
          disabled={disabled || unconfirmed}
          onChange={(event) => {
            setName(event.target.value);
            setError(undefined);
            setRenamed(false);
          }}
        />
        {error && <p role="alert">{error}</p>}
        {unconfirmed && <p role="status">{copy.unconfirmed}</p>}
        <TelegramInstanceNote instance={instance} kind="rename" />
        <Button type="button" disabled={disabled} onClick={() => void rename()}>
          {unconfirmed ? copy.retry : copy.rename}
        </Button>
        {renamed && <p role="status">{copy.settings.renamed}</p>}
      </div>
      {instance.status === "active" && (
        <BriefSettings
          disabled={unavailable || unconfirmed}
          onBusy={setBriefBusy}
        />
      )}
      <Section id="people">
        <PeopleSection
          instance={instance}
          changed={() => void actions.refresh()}
        />
      </Section>
      {feature.connections && (
        <Section id="connections" heading={copy.connections.heading}>
          <SettingsConnectionDisclosure />
          <OwnerConnections instance={instance} disabled={actions.busy} />
        </Section>
      )}
      <Section id="my-connections" heading={t.connections.synth.heading}>
        <PersonalConnections instance={instance} />
      </Section>
      <Section id="memory" heading={copy.memory(instance.name)}>
        <MemorySection
          instance={instance}
          lifecyclePending={actions.pending}
          switchDisabled={unavailable || unconfirmed}
        />
      </Section>
      <SettingsTelegram owner />
      <div className="flex flex-wrap gap-2">
        {instance.status === "active" && (
          <Button
            type="button"
            variant="outline"
            disabled={disabled || unconfirmed || !actions.canApply("suspend")}
            onClick={() => setPausing(true)}
          >
            {t.synths.pause.button}
          </Button>
        )}
        {instance.status === "suspended" && (
          <Button
            type="button"
            disabled={disabled || unconfirmed || !actions.canApply("restore")}
            onClick={() => void actions.change({ action: "restore" })}
          >
            {t.synths.pause.resume}
          </Button>
        )}
        <Button
          type="button"
          variant="destructive"
          disabled={disabled || unconfirmed || !actions.canApply("delete")}
          onClick={() => setDeleting(true)}
        >
          {copy.delete}
        </Button>
      </div>
      <p>{copy.settings.automatic(instance.name)}</p>
      <PauseConfirmation open={pausing} close={() => setPausing(false)} />
      <DeleteAgentDialog open={deleting} onOpenChange={setDeleting} />
    </section>
  );
}
function SettingsConnectionDisclosure() {
  const { instance } = useLifecycleActions();
  const feature = useAgentInstances();
  return feature.connections && instance.status === "active" ? (
    <ConnectionDisclosure instance={instance} />
  ) : null;
}

function SettingsTelegram({ owner = false }: { owner?: boolean }) {
  const feature = useTelegram();
  return feature.known ? <KnownSettingsTelegram owner={owner} /> : null;
}

function KnownSettingsTelegram({ owner }: { owner: boolean }) {
  const { instance } = useLifecycleActions();
  const { t } = useI18n();
  const { telegram, bot } = useInstanceTelegram(instance);
  if (!bot && telegramNeedsCompanySetup(telegram)) {
    return owner ? <TelegramPolicySection instance={instance} /> : null;
  }
  return (
    <Section id="telegram" heading={t.telegramBots.page.label}>
      <TelegramInstanceState instance={instance} />
      <TelegramInstanceConnect instance={instance} />
      {owner && <TelegramPolicySection instance={instance} />}
    </Section>
  );
}

function PauseConfirmation({
  open,
  close,
}: {
  open: boolean;
  close: () => void;
}) {
  const actions = useLifecycleActions();
  const { instance } = actions;
  const { t } = useI18n();
  const copy = t.agentInstances;
  useLifecycleModal(open);
  const unknown =
    actions.receipt?.phase === "unconfirmed" &&
    actions.receipt.body.action === "suspend";
  return (
    <Dialog
      open={open}
      onOpenChange={(value) => {
        if (!value && !actions.busy) close();
      }}
    >
      <DialogContent showCloseButton={!actions.busy}>
        <DialogTitle>{t.synths.pause.title(instance.name)}</DialogTitle>
        <DialogDescription>
          {t.synths.pause.body(instance.name)}
        </DialogDescription>
        {instance.working && <p>{copy.settings.runningNow(instance.name)}</p>}
        {unknown && <p role="status">{copy.unconfirmed}</p>}
        {!!actions.failure && <LifecycleFailure error={actions.failure} />}
        <DialogFooter>
          <Button
            type="button"
            variant="outline"
            disabled={actions.busy}
            onClick={close}
          >
            {t.common.cancel}
          </Button>
          <Button
            type="button"
            disabled={
              actions.busy ||
              !actions.canApply("suspend") ||
              (actions.pending && !unknown)
            }
            onClick={() => {
              void (
                unknown
                  ? actions.retry()
                  : actions.change({ action: "suspend" })
              ).then((outcome) => {
                if (outcome === "complete" || outcome === "pending") close();
              });
            }}
          >
            {unknown ? copy.retry : t.synths.pause.button}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
