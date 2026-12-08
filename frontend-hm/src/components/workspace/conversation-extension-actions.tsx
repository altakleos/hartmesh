"use client";

import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import {
  DropdownMenuItem,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
} from "@/components/ui/dropdown-menu";
import { resolveConversationActions } from "@/core/extensions/actions";
import type {
  ConversationAction,
  ConversationActionContext,
  FrontendContribution,
} from "@/core/extensions/contracts";
import {
  useFrontendExtensions,
  useFrontendServices,
} from "@/core/extensions/hooks";
import { awaitPluginOperation } from "@/core/extensions/operations";
import {
  activeFrontendExtensions,
  extensionIcon,
} from "@/core/extensions/registry";
import { bindFrontendServices } from "@/core/extensions/services";
import { useFileActionLifetime } from "@/core/file-areas/file-action-lifetime";
import { useI18n } from "@/core/i18n/hooks";

export function useConversationExtensionActions(
  context?: ConversationActionContext,
) {
  const { t, locale } = useI18n();
  const query = useFrontendExtensions();
  const services = useFrontendServices();
  const lifetime = useFileActionLifetime();
  const controller = useRef(new AbortController());
  const active = useRef<string>(null);
  const [running, setRunning] = useState<string | null>(null);
  const threadId = context?.thread.thread_id;

  useEffect(() => {
    if (controller.current.signal.aborted)
      controller.current = new AbortController();
    const current = controller.current;
    const parentSignal = lifetime.signal;
    const abort = () => current.abort();
    parentSignal.addEventListener("abort", abort, { once: true });
    active.current = null;
    setRunning(null);
    return () => {
      current.abort();
      parentSignal.removeEventListener("abort", abort);
    };
  }, [threadId, query.data, lifetime]);

  async function execute(
    id: string,
    action: ConversationAction,
    contribution: FrontendContribution,
  ) {
    const signal = controller.current.signal;
    if (!context || !lifetime.active || signal.aborted || active.current)
      return;
    active.current = id;
    setRunning(id);
    try {
      await awaitPluginOperation(
        action.execute(
          { ...context, signal },
          bindFrontendServices(services, contribution, signal),
        ),
        signal,
      );
    } catch {
      if (lifetime.active && !signal.aborted) {
        lifetime.toasts.add(toast.error(t.extensions.actionFailed));
      }
    } finally {
      if (lifetime.active && !signal.aborted) {
        active.current = null;
        setRunning(null);
      }
    }
  }

  const entries =
    context && context.messages?.length !== 0 && !query.isError
      ? (query.data ?? [])
      : [];
  const groups = activeFrontendExtensions(entries).flatMap(
    ({ contribution, extension }) => {
      const group = resolveConversationActions(
        extension,
        contribution,
        t,
        locale,
      );
      if (!group) return [];
      return [
        {
          id: contribution.namespace,
          icon: extensionIcon(group.icon),
          label: group.label,
          actions: group.actions.map((action) => {
            const id = `${contribution.namespace}:${action.id}`;
            return {
              id,
              icon: extensionIcon(action.icon),
              label: action.label,
              execute: () => void execute(id, action, contribution),
            };
          }),
        },
      ];
    },
  );
  return { groups, running };
}

export function ConversationExtensionActions({
  context,
}: {
  context: ConversationActionContext;
}) {
  const { groups, running } = useConversationExtensionActions(context);
  return groups.map((group) => (
    <DropdownMenuSub key={group.id}>
      <DropdownMenuSubTrigger>
        <group.icon className="text-muted-foreground" />
        <span>{group.label}</span>
      </DropdownMenuSubTrigger>
      <DropdownMenuSubContent>
        {group.actions.map((action) => (
          <DropdownMenuItem
            key={action.id}
            disabled={running !== null}
            onSelect={action.execute}
          >
            <action.icon className="text-muted-foreground" />
            <span>{action.label}</span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuSubContent>
    </DropdownMenuSub>
  ));
}
