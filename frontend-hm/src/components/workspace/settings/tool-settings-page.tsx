"use client";

import { useLayoutEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  useAgentInstances,
  useBranding,
  useCustomerAdministration,
} from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import {
  checkMCPConnection,
  MCPConfigRequestError,
  type ConnectionCheck,
} from "@/core/mcp/api";
import { formCanEdit } from "@/core/mcp/connection-form";
import {
  useEnableMCPServer,
  useMCPConfig,
  useMCPServerMutation,
} from "@/core/mcp/hooks";
import {
  formatMCPServerDefinition,
  MCPServerDefinitionError,
  parseMCPServerDefinition,
} from "@/core/mcp/parse";
import type { MCPServerConfig } from "@/core/mcp/types";
import { usePublicProvider } from "@/core/product/provider-presentation";
import { env } from "@/env";

import { ServiceTile } from "../connections/parts";

import { ConnectionForm } from "./connection-form";
import { LowRow } from "./low-row";
import { ProviderEnablementNotice } from "./provider-enablement-notice";

function isLocalDefinition(server: MCPServerConfig) {
  const transport = server.type ?? server.transport;
  return !transport || transport === "stdio";
}

/** The host of an entry's address, or the name of the program that it starts. */
function whereItLeads(server: MCPServerConfig) {
  const { command, url } = server;
  if (isLocalDefinition(server))
    return typeof command === "string" ? command.split(/[\\/]/).at(-1) : "";
  if (typeof url !== "string") return "";
  const host = URL.canParse(url) ? new URL(url).hostname : "";
  // An address the browser cannot read, such as the name of a variable, is
  // shown as written, without a sign-in, a path or a key that stands in it.
  return (
    host ||
    url
      .replace(/^[a-z][a-z\d+.-]*:\/\//i, "")
      .split(/[/?#]/)[0]!
      .split("@")
      .at(-1)
  );
}

export function ToolSettingsPage({
  serviceIds,
  noCatalogue = false,
}: {
  serviceIds?: readonly string[];
  noCatalogue?: boolean;
}) {
  const { t } = useI18n();
  const { user } = useAuth();
  const { config, isLoading, error } = useMCPConfig();
  const feature = useAgentInstances();
  const adminRequired =
    error instanceof MCPConfigRequestError && error.isAdminRequired;
  return (
    <section>
      {/* The window that holds this has the heading. */}
      <div className="text-muted-foreground space-y-2 text-sm">
        <p>
          {noCatalogue
            ? t.connections.byAddress.helpNoList
            : t.connections.byAddress.help}
        </p>
        {feature.connections && <p>{t.settings.tools.agentGrantScope}</p>}
      </div>
      <div className="mt-4 flex w-full flex-col gap-4">
        {isLoading ? (
          <div className="text-muted-foreground text-sm">
            {t.common.loading}
          </div>
        ) : adminRequired ? (
          <div className="text-muted-foreground text-sm">
            {t.settings.tools.adminRequired}
          </div>
        ) : config ? (
          <MCPServerList
            key={JSON.stringify([user?.id, user?.system_role])}
            servers={config.mcp_servers}
            serviceIds={serviceIds}
            noCatalogue={noCatalogue}
            counts={
              feature.connections === true
                ? config.given_agent_counts
                : undefined
            }
          />
        ) : (
          error && <div>Error: {error.message}</div>
        )}
      </div>
    </section>
  );
}

interface RowCheck {
  saved: boolean;
  definition: string;
  /** Null where nothing was checked, because the entry is switched off. */
  result: ConnectionCheck | "pending" | "unavailable" | null;
}

function MCPServerList({
  servers,
  serviceIds,
  counts,
  noCatalogue,
}: {
  servers?: Record<string, MCPServerConfig>;
  serviceIds?: readonly string[];
  counts?: Record<string, number>;
  noCatalogue: boolean;
}) {
  const { t, locale } = useI18n();
  const copy = t.settings.tools.connection;
  const { administrator: providerDetailsVisible } = usePublicProvider();
  const { providerLabel } = useBranding();
  // Only an administrator gets here, and one always has a label.
  const savedText = copy.savedNotApplied(
    providerLabel ?? t.agentInstances.providerFallback,
  );
  const { isPending, mutate: enableMCPServer } = useEnableMCPServer();
  const { isPending: isWriting, mutate: mutateServer } = useMCPServerMutation();
  const [editor, setEditor] = useState<
    | { mode: "add" }
    | { mode: "edit"; name: string; original: MCPServerConfig }
    | null
  >(null);
  const [editorKind, setEditorKind] = useState<"form" | "json">("form");
  // Each entry has a check of its own.
  const [checks, setChecks] = useState<Record<string, RowCheck | undefined>>(
    {},
  );
  const checkers = useRef(
    new Map<
      string,
      {
        controller: AbortController;
        definition: string;
        prior?: string;
        observed: boolean;
      }
    >(),
  );
  function clearCheck(name: string) {
    checkers.current.get(name)?.controller.abort();
    checkers.current.delete(name);
    setChecks((all) => ({ ...all, [name]: undefined }));
  }
  const listed = useRef(servers);
  useLayoutEffect(() => {
    listed.current = servers;
    for (const [name, owner] of [...checkers.current]) {
      const current = JSON.stringify(servers?.[name]);
      if (current === owner.definition) owner.observed = true;
      // A just-saved list may still show the prior row until its refetch completes.
      else if (owner.observed || owner.prior !== current) clearCheck(name);
    }
  }, [servers]);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    const running = checkers.current;
    mounted.current = true;
    return () => {
      mounted.current = false;
      for (const { controller } of running.values()) controller.abort();
    };
  }, []);
  async function runCheck(
    name: string,
    saved: boolean,
    server: MCPServerConfig,
  ) {
    if (!mounted.current) return;
    checkers.current.get(name)?.controller.abort();
    const controller = new AbortController();
    const definition = JSON.stringify(server);
    const prior = JSON.stringify(listed.current?.[name]);
    checkers.current.set(name, {
      controller,
      definition,
      prior,
      observed: prior === definition,
    });
    const show = (result: RowCheck["result"]) => {
      if (!controller.signal.aborted)
        setChecks((all) => ({ ...all, [name]: { saved, definition, result } }));
    };
    // The server refuses an entry that is switched off without trying it.
    if (!server.enabled) return show(null);
    show("pending");
    try {
      show(await checkMCPConnection(name, controller.signal));
    } catch {
      show("unavailable");
    }
  }
  const [changedName, setChangedName] = useState<string | null>(null);
  const [asking, setAsking] = useState<string | null>(null);
  const [refused, setRefused] = useState<{
    name: string;
    /** What was asked for; null where it was saved and more is to be done. */
    enabled: boolean | null;
    text: string;
  } | null>(null);
  const opener = useRef<HTMLElement>(null);
  const cancel = useRef<HTMLButtonElement>(null);
  const remove = useRef<HTMLButtonElement>(null);
  const add = useRef<HTMLButtonElement>(null);
  /** Where a window closes whose row has gone meanwhile. */
  function returnToList(event: Event) {
    if (opener.current?.isConnected) return;
    event.preventDefault();
    add.current?.focus();
  }
  useLayoutEffect(() => {
    if (!refused) return;
    if (!Object.hasOwn(servers ?? {}, refused.name)) {
      // The row took its switch with it, and the focus fell to what is around it.
      if (document.activeElement?.contains(add.current)) add.current?.focus();
    }
    // The list read again shows that the change was made after all.
    else if (servers?.[refused.name]?.enabled === refused.enabled)
      setRefused(null);
  }, [refused, servers]);
  function affected(name: string | null) {
    const value =
      name !== null && counts && Object.hasOwn(counts, name) ? counts[name] : 0;
    return typeof value === "number" && Number.isSafeInteger(value) && value > 0
      ? value
      : 0;
  }
  const [definition, setDefinition] = useState("");
  const [definitionError, setDefinitionError] = useState<string | null>(null);
  const [pendingRemoval, setPendingRemoval] = useState<string | null>(null);

  const readOnly = env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true";
  const { localMcpManagement } = useCustomerAdministration();
  const current = servers ?? {};
  // A write shows in the list just before it closes its own window.
  const editorStale =
    !isWriting &&
    editor?.mode === "edit" &&
    JSON.stringify(editor.original) !== JSON.stringify(current[editor.name]);
  const entries = Object.entries(current);
  const isMutating = isPending || isWriting;

  function displayServerName(name: string | null) {
    return name === null || name.length === 0
      ? t.settings.tools.unnamedServer
      : name;
  }

  function closeEditor() {
    setPendingRemoval(null);
    setEditor(null);
    setDefinition("");
    setDefinitionError(null);
  }

  /**
   * A write that failed after it was stored leaves nothing to send again. What
   * is left to do stays in the row, or under the list where there is none.
   */
  const keepIfStored = (name: string) => (error: Error) => {
    if (!(error instanceof MCPConfigRequestError && error.saved)) return;
    closeEditor();
    setRefused({ name, enabled: null, text: savedText });
  };

  function openAddEditor() {
    opener.current = add.current;
    setChangedName(null);
    setRefused(null);
    setEditorKind("form");
    setDefinition("");
    setDefinitionError(null);
    setEditor({ mode: "add" });
  }

  function openEditEditor(
    name: string,
    config: MCPServerConfig,
    button: HTMLButtonElement,
  ) {
    opener.current = button;
    setChangedName(null);
    setRefused(null);
    setEditorKind(formCanEdit(config) ? "form" : "json");
    setDefinition(formatMCPServerDefinition(name, config));
    setDefinitionError(null);
    setEditor({ mode: "edit", name, original: config });
  }

  function handleSaveDefinition() {
    if (editor === null) {
      return;
    }

    let parsed: Record<string, MCPServerConfig>;
    try {
      parsed = parseMCPServerDefinition(definition);
    } catch (parseError) {
      if (parseError instanceof MCPServerDefinitionError) {
        const messages = {
          emptyDefinition: t.settings.tools.definitionEmpty,
          invalidJson: t.settings.tools.definitionInvalidJson,
          rootNotObject: t.settings.tools.definitionRootNotObject,
          emptyServerMap: t.settings.tools.definitionNoServers,
          serverConfigNotObject:
            t.settings.tools.definitionServerNotObject.replace(
              "{name}",
              parseError.serverName ?? "",
            ),
        };
        setDefinitionError(messages[parseError.code]);
      } else {
        setDefinitionError(t.settings.tools.definitionInvalidJson);
      }
      return;
    }

    if (!localMcpManagement && Object.values(parsed).some(isLocalDefinition)) {
      setDefinitionError(
        providerDetailsVisible
          ? t.settings.providerEnablement
          : t.settings.customizationUnavailable,
      );
      return;
    }

    if (editor.mode === "add") {
      const duplicate = Object.keys(parsed).find((name) =>
        Object.hasOwn(current, name),
      );
      if (duplicate !== undefined) {
        setDefinitionError(
          t.settings.tools.serverAlreadyExists.replace("{name}", duplicate),
        );
        return;
      }
      setDefinitionError(null);
      mutateServer(
        { operation: "create", servers: parsed },
        {
          onSuccess: closeEditor,
          onError: keepIfStored(Object.keys(parsed)[0]!),
        },
      );
    } else {
      const editedEntries = Object.entries(parsed);
      if (editedEntries.length !== 1) {
        setDefinitionError(t.settings.tools.editSingleServer);
        return;
      }
      const [editedName, editedConfig] = editedEntries[0]!;
      if (editedName !== editor.name) {
        setDefinitionError(
          t.settings.tools.editServerNameMismatch.replace(
            "{name}",
            editor.name,
          ),
        );
        return;
      }
      setDefinitionError(null);
      mutateServer(
        {
          operation: "update",
          serverName: editor.name,
          server: editedConfig,
        },
        {
          onSuccess: () => {
            setChangedName(editor.name);
            closeEditor();
          },
          onError: keepIfStored(editor.name),
        },
      );
    }
  }

  function handleRemove(name: string) {
    mutateServer(
      { operation: "delete", serverName: name },
      {
        onSuccess: closeEditor,
        onError: keepIfStored(name),
      },
    );
  }

  function flip(name: string, enabled: boolean) {
    if (isMutating) return;
    clearCheck(name);
    setChangedName(null);
    setRefused(null);
    enableMCPServer(
      { serverName: name, enabled },
      {
        onSuccess: () => setChangedName(name),
        onError: (error) => {
          const { status, message, saved } =
            error instanceof MCPConfigRequestError
              ? error
              : { status: 0, message: "", saved: false };
          const why = status >= 400 && status < 500 && message;
          setRefused(
            saved
              ? { name, enabled: null, text: savedText }
              : {
                  name,
                  enabled,
                  text: copy.notSwitched(
                    displayServerName(name),
                    enabled,
                    why || undefined,
                  ),
                },
          );
        },
        onSettled: () => setAsking(null),
      },
    );
  }
  function checkText({ saved, result }: RowCheck) {
    const said =
      result === null
        ? ""
        : result === "pending"
          ? copy.checking
          : result === "unavailable"
            ? copy.unavailable
            : result.status === "connected"
              ? copy.connected(result.tool_count)
              : copy.reasons[result.reason];
    return [saved ? copy.saved : "", said].filter(Boolean).join(" ");
  }
  const given = editor?.mode === "edit" ? affected(editor.name) : 0;
  const removal = editor?.mode === "edit" && (
    <div>
      <Button
        ref={remove}
        type="button"
        variant="destructive"
        className="h-auto max-w-full whitespace-normal"
        disabled={isWriting}
        onClick={() => setPendingRemoval(editor.name)}
      >
        {copy.remove}
      </Button>
    </div>
  );

  return (
    <div className="flex w-full flex-col gap-4">
      {/* The notice concerns local definitions alone. */}
      {!localMcpManagement &&
        entries.some(([, config]) => isLocalDefinition(config)) && (
          <ProviderEnablementNotice
            supportLinkClassName={
              noCatalogue
                ? "control-target inline-flex items-center"
                : undefined
            }
          />
        )}
      {entries.length === 0 && (
        <div className="text-muted-foreground text-sm">
          {t.settings.tools.empty}
        </div>
      )}
      <ul className="empty:hidden">
        {entries.map(([name, config]) => {
          const displayName = displayServerName(name);
          const local = isLocalDefinition(config);
          const localReadOnly = local && !localMcpManagement;
          const place = whereItLeads(config);
          // What else its setup says, where that does not open here.
          const more = localReadOnly
            ? [
                config.description,
                affected(name) ? copy.givenInLine(affected(name)) : "",
              ]
            : [];
          const line = [place, ...more].filter(Boolean).join(" · ");
          const check = checks[name];
          const checked = check?.definition === JSON.stringify(config);
          const result = checked ? check.result : null;
          const said = checked ? checkText(check) : "";
          const fault =
            result === "unavailable" ||
            (result !== null &&
              typeof result === "object" &&
              result.status === "failed");
          const notes = [
            result === null ? said : "",
            changedName === name && affected(name)
              ? copy.changedFor(affected(name))
              : "",
          ].filter(Boolean);
          return (
            <LowRow
              key={name}
              name={displayName}
              picture={<ServiceTile name={displayName} />}
              linkSubject={displayName}
              separator={locale === "zh-CN" ? "：" : ": "}
              state={
                said && result !== null && !fault ? (
                  <span role="status">{said}</span>
                ) : (
                  line
                )
              }
              links={[
                ...(!local && config.enabled
                  ? [
                      {
                        id: "check",
                        label: copy.check,
                        held: readOnly || isMutating || result === "pending",
                        onClick: () => {
                          if (refused?.name === name) setRefused(null);
                          void runCheck(name, false, config);
                        },
                      },
                    ]
                  : []),
                {
                  id: "setup",
                  label: copy.changeSetup,
                  held: readOnly || localReadOnly || isMutating,
                  onClick: (button) => openEditEditor(name, config, button),
                },
              ]}
              control={
                <Switch
                  aria-label={copy.switchOn(displayName)}
                  checked={config.enabled}
                  disabled={readOnly || localReadOnly}
                  aria-disabled={isMutating}
                  onClick={(event) => {
                    opener.current = event.currentTarget;
                    // WebKit leaves the focus elsewhere when a button is pressed.
                    event.currentTarget.focus({ preventScroll: true });
                  }}
                  onCheckedChange={(enabled) => {
                    if (enabled) flip(name, true);
                    else if (!isMutating) setAsking(name);
                  }}
                />
              }
              warning={fault && <span role="status">{said}</span>}
              refusal={refused?.name === name && refused.text}
            >
              {notes.length > 0 && <p role="status">{notes.join(" ")}</p>}
            </LowRow>
          );
        })}
      </ul>
      {refused && !Object.hasOwn(current, refused.name) && (
        <p role="alert" className="text-bad text-sm [overflow-wrap:anywhere]">
          {refused.text}
        </p>
      )}
      <Button
        ref={add}
        className="h-auto max-w-full self-start whitespace-normal"
        variant="outline"
        disabled={readOnly || isMutating}
        onClick={openAddEditor}
      >
        {copy.add}
      </Button>

      <Dialog
        open={asking !== null}
        lockBack={isPending}
        onOpenChange={(open) => !open && !isPending && setAsking(null)}
      >
        <DialogContent
          showCloseButton={false}
          className="[overflow-wrap:anywhere]"
          returnFocus={opener}
          onCloseAutoFocus={returnToList}
          onOpenAutoFocus={(event) => {
            event.preventDefault();
            cancel.current?.focus();
          }}
        >
          {/* A long name in large text is taller than the window: it scrolls. */}
          <DialogTitle className="static!">
            {copy.switchOffTitle(displayServerName(asking))}
          </DialogTitle>
          <DialogDescription>
            {copy.switchOffBody(displayServerName(asking), affected(asking))}
          </DialogDescription>
          <div className="flex flex-col gap-2">
            <Button
              variant="destructive"
              className="h-auto whitespace-normal"
              aria-disabled={isPending}
              onClick={() => asking !== null && flip(asking, false)}
            >
              {isPending ? copy.switchingOff : copy.switchOff}
            </Button>
            <Button
              ref={cancel}
              variant="outline"
              disabled={isPending}
              onClick={() => setAsking(null)}
            >
              {t.common.cancel}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog
        open={editor !== null}
        onOpenChange={(open) => !open && !isWriting && closeEditor()}
      >
        <DialogContent
          className="max-h-[85dvh] overflow-y-auto [overflow-wrap:anywhere]"
          returnFocus={opener}
          onCloseAutoFocus={returnToList}
        >
          <DialogTitle className="static!">
            {editorKind === "form"
              ? editor?.mode === "edit"
                ? copy.setUp(displayServerName(editor.name))
                : copy.add
              : editor?.mode === "edit"
                ? t.settings.tools.editServer
                : t.settings.tools.addServer}
          </DialogTitle>
          <DialogDescription>
            {editorKind === "form"
              ? copy.formDescription
              : editor?.mode === "edit"
                ? t.settings.tools.editServerDescription.replace(
                    "{name}",
                    editor.name,
                  )
                : t.settings.tools.addServerDescription}
          </DialogDescription>
          {given > 0 && (
            <p className="text-muted-foreground text-sm">
              {copy.givenCount(given)}
            </p>
          )}
          {editorStale ? (
            <>
              <p role="alert">{copy.changed}</p>
              <DialogFooter>
                <Button variant="outline" onClick={closeEditor}>
                  {t.common.cancel}
                </Button>
              </DialogFooter>
            </>
          ) : editorKind === "form" && editor ? (
            <ConnectionForm
              name={editor.mode === "edit" ? editor.name : undefined}
              original={editor.mode === "edit" ? editor.original : undefined}
              servers={current}
              serviceIds={serviceIds}
              pending={isWriting}
              onCancel={closeEditor}
              onJson={() => setEditorKind("json")}
              onSave={(name, server) => {
                mutateServer(
                  editor.mode === "edit"
                    ? { operation: "update", serverName: name, server }
                    : { operation: "create", servers: { [name]: server } },
                  {
                    onSuccess: (saved) => {
                      if (editor.mode === "edit") setChangedName(name);
                      closeEditor();
                      const server = saved.mcp_servers[name];
                      if (server) void runCheck(name, true, server);
                    },
                    onError: keepIfStored(name),
                  },
                );
              }}
            >
              {removal}
            </ConnectionForm>
          ) : (
            <>
              <Textarea
                className="min-h-52 font-mono text-xs"
                aria-label={t.settings.tools.serverDefinitionLabel}
                spellCheck={false}
                value={definition}
                placeholder={
                  localMcpManagement
                    ? t.settings.tools.addServerPlaceholder
                    : JSON.stringify(
                        {
                          mcpServers: {
                            "my-service": {
                              type: "http",
                              url: "https://mcp.example.com/mcp",
                              headers: { Authorization: "Bearer <token>" },
                            },
                          },
                        },
                        null,
                        2,
                      )
                }
                onChange={(event) => setDefinition(event.target.value)}
              />
              {definitionError && (
                <div className="text-destructive text-sm" role="alert">
                  {definitionError}
                </div>
              )}
              {removal}
              <DialogFooter>
                <Button
                  variant="outline"
                  disabled={isWriting}
                  onClick={closeEditor}
                >
                  {t.common.cancel}
                </Button>
                <Button disabled={isWriting} onClick={handleSaveDefinition}>
                  {isWriting ? t.common.loading : t.common.save}
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      <Dialog
        open={pendingRemoval !== null && !editorStale}
        onOpenChange={(open) => !open && !isWriting && setPendingRemoval(null)}
      >
        <DialogContent
          className="[overflow-wrap:anywhere]"
          returnFocus={remove}
        >
          <DialogHeader>
            <DialogTitle>{t.settings.tools.removeServer}</DialogTitle>
            <DialogDescription>
              {affected(pendingRemoval)
                ? copy.removeGiven(
                    displayServerName(pendingRemoval),
                    affected(pendingRemoval),
                  )
                : t.settings.tools.removeServerDescription.replace(
                    "{name}",
                    displayServerName(pendingRemoval),
                  )}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              disabled={isWriting}
              onClick={() => setPendingRemoval(null)}
            >
              {t.common.cancel}
            </Button>
            <Button
              variant="destructive"
              disabled={isWriting}
              onClick={() =>
                pendingRemoval !== null && handleRemove(pendingRemoval)
              }
            >
              {isWriting ? t.common.loading : t.common.delete}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
