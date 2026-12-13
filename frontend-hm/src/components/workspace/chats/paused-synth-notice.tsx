"use client";

import { useEffect, useRef } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import {
  LifecycleActionsProvider,
  LifecycleFailure,
  useLifecycleActions,
} from "@/components/workspace/instances/lifecycle-actions";
import type { LifecycleOperation } from "@/core/agent-instances/api";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";

interface NoticeProps {
  id: string;
  reader: RefusalReader;
  visible: boolean;
  changing: boolean;
}

export function PausedSynthNotice({
  instance,
  operations,
  refresh,
  onResumed,
  ...props
}: NoticeProps & {
  instance: SynthDetail | null;
  operations: LifecycleOperation[];
  refresh: () => Promise<void>;
  onResumed: () => void;
}) {
  if (!instance || !props.reader.isOwner)
    return props.visible && <PauseExplanation {...props} />;

  return (
    <LifecycleActionsProvider
      instance={instance}
      operations={operations}
      refresh={refresh}
    >
      <OwnerPauseNotice {...props} onResumed={onResumed} />
    </LifecycleActionsProvider>
  );
}

function OwnerPauseNotice({
  onResumed,
  ...props
}: NoticeProps & { onResumed: () => void }) {
  const actions = useLifecycleActions();
  const { t } = useI18n();
  const handled = useRef<string>(null);
  const operation = actions.lastApplied?.body;
  useEffect(() => {
    if (
      actions.instance.status === "active" &&
      operation?.action === "restore" &&
      operation.operation_id !== handled.current
    ) {
      handled.current = operation.operation_id;
      onResumed();
    }
  }, [actions.instance.status, operation, onResumed]);

  if (!props.visible) return null;
  const unconfirmed = actions.receipt?.phase === "unconfirmed";
  const mayResume = actions.canApply("restore");
  const changing = props.changing || actions.pending;
  if (actions.failure)
    return (
      <div id={props.id} className="mb-3">
        <LifecycleFailure error={actions.failure} />
      </div>
    );
  if (unconfirmed)
    return (
      <StatusBlock
        id={props.id}
        kind="failed"
        className="mb-3"
        role="alert"
        title={t.agentInstances.unconfirmed}
        action={
          mayResume && (
            <Button
              type="button"
              disabled={actions.busy}
              onClick={() => void actions.retry()}
            >
              {t.agentInstances.retry}
            </Button>
          )
        }
      />
    );
  return (
    <PauseExplanation
      {...props}
      changing={changing}
      action={
        mayResume &&
        !changing && (
          <Button
            type="button"
            variant="outline"
            aria-disabled={actions.busy}
            onClick={() => {
              if (!actions.busy) void actions.change({ action: "restore" });
            }}
          >
            {t.synths.pause.resume}
          </Button>
        )
      }
    />
  );
}

function PauseExplanation({
  id,
  reader,
  changing,
  action,
}: NoticeProps & { action?: React.ReactNode }) {
  const { t } = useI18n();
  const copy = t.synths.conversation;
  const ownerless = reader.owner === null;
  return (
    <StatusBlock
      id={id}
      kind="incomplete"
      className="mb-3 [&_strong]:font-bold"
      role="status"
      inlineTitle
      title={
        changing
          ? t.agentInstances.pending(reader.name)
          : ownerless
            ? copy.pausedWithoutOwner(reader.name)
            : copy.paused(reader.name)
      }
      action={action}
    >
      {!changing &&
        (ownerless
          ? copy.pausedWithoutOwnerHelp
          : reader.isOwner
            ? copy.pausedOwnerHelp
            : copy.pausedReaderHelp(reader.owner!))}
    </StatusBlock>
  );
}
