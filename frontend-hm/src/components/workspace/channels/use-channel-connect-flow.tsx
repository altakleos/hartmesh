"use client";

import { useLayoutEffect, useRef, useState } from "react";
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
import { GatewayApiError } from "@/core/api/errors";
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
import { useChannelsCopy } from "@/core/i18n/locales/channels";

import { ChannelRuntimeConfigDialog } from "./channel-runtime-config-dialog";

type Binding = {
  provider: ChannelProvider;
  instruction: string;
  result?: "connected" | "unconfirmed" | "codeLimit" | "settingsChanged";
};

function prepare(provider: ChannelProvider) {
  return provider.auth_mode === "deep_link" ? prepareConnectWindow() : null;
}

/** Connects one app in Settings. Keep one-time codes within this account's dialog. */
export function useChannelConnectFlow(fallback?: () => void) {
  const { t } = useI18n();
  const channelCopy = useChannelsCopy();
  const { user } = useAuth();
  const isAdmin = user?.system_role === "admin";
  const connection = useConnectChannelProvider();
  const configure = useConfigureChannelProvider();
  const [setup, setSetup] = useState<ChannelProvider | null>(null);
  const [binding, setBinding] = useState<Binding | null>(null);
  const [setupError, setSetupError] = useState<
    "credentialStorage" | "checkValues" | "unavailable" | null
  >(null);
  const setupGeneration = useRef(0);
  // One code at a time, for one dialog and one place that gets the focus back.
  const issuing = useRef(false);
  const opener = useRef<HTMLButtonElement>(null);
  function restoreFocus(event: Event) {
    // A refresh can remove the trigger or hide the whole channel.
    if (fallback && !opener.current?.getClientRects().length) {
      event.preventDefault();
      fallback();
    }
  }
  useLayoutEffect(
    () => () => {
      setupGeneration.current++;
    },
    [],
  );

  function changeSetup(provider: ChannelProvider | null) {
    setupGeneration.current++;
    setSetupError(null);
    setSetup(provider);
  }

  async function startConnect(
    provider: ChannelProvider,
    trigger: HTMLButtonElement | null,
    popup = prepare(provider),
  ) {
    if (issuing.current) {
      closeConnectWindow(popup);
      return;
    }
    issuing.current = true;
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
      if (
        error instanceof GatewayApiError &&
        (error.status === 409 || error.status === 429)
      ) {
        opener.current = trigger;
        setBinding({
          provider,
          instruction: "",
          result: error.status === 409 ? "settingsChanged" : "codeLimit",
        });
      } else if (
        !(error instanceof DOMException && error.name === "AbortError")
      )
        toast.error(channelCopy.unavailable);
    } finally {
      issuing.current = false;
    }
  }

  async function submit(
    provider: ChannelProvider,
    values: ChannelRuntimeConfigValues,
  ) {
    if (!isAdmin || configure.isPending) return;
    setSetupError(null);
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
        toast.success(channelCopy.saved);
      }
    } catch (error) {
      closeConnectWindow(popup);
      if (generation !== setupGeneration.current) return;
      const status =
        error instanceof GatewayApiError ? error.status : undefined;
      if (status === 400) setSetupError("checkValues");
      else if (status === 503) setSetupError("credentialStorage");
      else setSetupError("unavailable");
    }
  }

  return {
    isAdmin,
    busy: connection.issuing || configure.isPending,
    openSetup: (provider: ChannelProvider, trigger: HTMLButtonElement) => {
      if (!isAdmin || issuing.current || configure.isPending) return;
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
            onCloseAutoFocus={restoreFocus}
            open={!!setup}
            submitting={configure.isPending}
            error={setupError ? channelCopy[setupError] : undefined}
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
              onCloseAutoFocus={restoreFocus}
              showCloseButton={false}
              className="[overflow-wrap:anywhere]"
            >
              <DialogHeader>
                <DialogTitle>
                  {channelCopy.bindingTitle(binding.provider.display_name)}
                </DialogTitle>
                <DialogDescription role="status">
                  {binding.result
                    ? channelCopy[binding.result]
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
