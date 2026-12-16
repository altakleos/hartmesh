"use client";

import { type RefObject, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useConfigureChannelProvider,
  useConnectChannelProvider,
} from "@/core/channels/hooks";
import {
  closeConnectWindow,
  openConnectUrl,
  prepareConnectWindow,
} from "@/core/channels/open-connect-url";
import { providerCanConnect } from "@/core/channels/provider-state";
import type {
  ChannelProvider,
  ChannelRuntimeConfigValues,
} from "@/core/channels/types";
import { useI18n } from "@/core/i18n/hooks";

import { ChannelRuntimeConfigDialog } from "./channel-runtime-config-dialog";

type Binding = {
  provider: ChannelProvider;
  instruction: string;
  result?: "connected" | "unconfirmed";
};

function prepare(provider: ChannelProvider) {
  return provider.auth_mode === "deep_link" ? prepareConnectWindow() : null;
}

/** One flow for Settings and the sidebar. Keep one-time codes within this account's dialog. */
export function useChannelConnectFlow(
  fallback?: RefObject<HTMLElement | null>,
) {
  const { t } = useI18n();
  const { user } = useAuth();
  const isAdmin = user?.system_role === "admin";
  const connection = useConnectChannelProvider();
  const configure = useConfigureChannelProvider();
  const [setup, setSetup] = useState<ChannelProvider | null>(null);
  const [binding, setBinding] = useState<Binding | null>(null);
  const setupGeneration = useRef(0);
  const opener = useRef<HTMLButtonElement>(null);
  useLayoutEffect(
    () => () => {
      setupGeneration.current++;
    },
    [],
  );

  function changeSetup(provider: ChannelProvider | null) {
    setupGeneration.current++;
    setSetup(provider);
  }

  async function startConnect(
    provider: ChannelProvider,
    trigger: HTMLButtonElement | null,
    popup = prepare(provider),
  ) {
    const id = provider.provider;
    function finish(result: Binding["result"]) {
      setBinding((current) =>
        current?.provider.provider === id
          ? { ...current, instruction: "", result }
          : current,
      );
    }
    try {
      const response = await connection.connect(
        id,
        () => finish("connected"),
        () => finish("unconfirmed"),
      );
      if (response.url) openConnectUrl(response.url, popup);
      else {
        closeConnectWindow(popup);
        // Posting the challenge disables the button before the dialog opens.
        opener.current = trigger;
        setBinding({ provider, instruction: response.instruction });
      }
    } catch (error) {
      closeConnectWindow(popup);
      if (!(error instanceof DOMException && error.name === "AbortError"))
        toast.error(t.channels.unavailable);
    }
  }

  async function submit(
    provider: ChannelProvider,
    values: ChannelRuntimeConfigValues,
  ) {
    if (!isAdmin || configure.isPending) return;
    const generation = setupGeneration.current;
    const popup = provider.configured ? null : prepare(provider);
    try {
      const updated = await configure.mutateAsync({
        provider: provider.provider,
        values,
      });
      if (
        generation !== setupGeneration.current ||
        updated.provider !== provider.provider
      ) {
        closeConnectWindow(popup);
        return;
      }
      changeSetup(null);
      if (!provider.configured && providerCanConnect(updated)) {
        await startConnect(updated, opener.current, popup);
      } else {
        closeConnectWindow(popup);
        toast.success(t.channels.saved);
      }
    } catch {
      closeConnectWindow(popup);
      if (generation === setupGeneration.current)
        toast.error(t.channels.unavailable);
    }
  }

  return {
    isAdmin,
    openSetup: (provider: ChannelProvider, trigger: HTMLButtonElement) => {
      if (!isAdmin) return;
      opener.current = trigger;
      changeSetup(provider);
    },
    startConnect,
    isPending: (id: string) =>
      connection.isPending(id) ||
      (configure.isPending && configure.variables?.provider === id),
    dialogs: (
      <>
        {isAdmin && (
          <ChannelRuntimeConfigDialog
            provider={setup}
            open={!!setup}
            submitting={configure.isPending}
            onOpenChange={(open) => {
              if (!open) changeSetup(null);
            }}
            onSubmit={submit}
          />
        )}
        <Dialog
          open={!!binding}
          onOpenChange={(open) => {
            if (!open) setBinding(null);
          }}
        >
          {binding && (
            <DialogContent
              returnFocus={opener}
              onCloseAutoFocus={(event) => {
                // A successful notification recovery removes its own trigger.
                if (!opener.current?.isConnected && fallback?.current) {
                  event.preventDefault();
                  fallback.current.focus();
                }
              }}
              showCloseButton={false}
              className="[overflow-wrap:anywhere]"
            >
              <DialogHeader>
                <DialogTitle>
                  {t.channels.bindingTitle(binding.provider.display_name)}
                </DialogTitle>
                <DialogDescription role="status">
                  {binding.result
                    ? t.channels[binding.result]
                    : binding.instruction}
                </DialogDescription>
              </DialogHeader>
              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setBinding(null)}
                >
                  {t.common.close}
                </Button>
              </DialogFooter>
            </DialogContent>
          )}
        </Dialog>
      </>
    ),
  };
}
