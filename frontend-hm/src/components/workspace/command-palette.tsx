"use client";

import {
  CalendarClockIcon,
  KeyboardIcon,
  MessageSquarePlusIcon,
  SettingsIcon,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandShortcut,
} from "@/components/ui/command";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { closeWorkspaceDialogThen } from "@/components/ui/dialog-history";
import { useI18n } from "@/core/i18n/hooks";
import { useGlobalShortcuts } from "@/hooks/use-global-shortcuts";

import { useSettingsDialog } from "./settings";
import { leaveSettingsThen } from "./settings/settings-dialog-store";

export function CommandPalette() {
  const { t } = useI18n();
  const router = useRouter();
  const { open: settingsOpen, openSettings } = useSettingsDialog();
  const [open, setOpen] = useState(false);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [isMac, setIsMac] = useState(false);
  // Where the focus was before the palette: Settings returns it there.
  const before = useRef<HTMLElement | null>(null);

  const togglePalette = useCallback(() => {
    if (!open) before.current = document.activeElement as HTMLElement | null;
    setOpen(!open);
  }, [open]);

  const goTo = useCallback(
    (address: string) => {
      const go = () => router.push(address);
      const leave = () => (settingsOpen ? leaveSettingsThen(go) : go());
      // The palette's history entry, given back after a move, would undo it.
      // With the palette closed, any other dialog is left as it is.
      if (open) closeWorkspaceDialogThen(() => setOpen(false), leave);
      else leave();
    },
    [open, router, settingsOpen],
  );
  const handleNewChat = useCallback(() => goTo("/workspace/chats/new"), [goTo]);

  const handleOpenSettings = useCallback(() => {
    // Give back the palette's history entry, or it stays as an empty step.
    // Not without the palette: that would close another dialog and its draft.
    if (!open) openSettings("appearance");
    else
      closeWorkspaceDialogThen(
        () => setOpen(false),
        () => openSettings("appearance", before.current),
      );
  }, [open, openSettings]);

  const handleShowShortcuts = useCallback(() => {
    setOpen(false);
    setShortcutsOpen(true);
  }, []);

  const shortcuts = useMemo(
    () => [
      { key: "k", meta: true, action: togglePalette },
      { key: "n", meta: true, shift: true, action: handleNewChat },
      { key: ",", meta: true, action: handleOpenSettings },
      { key: "/", meta: true, action: handleShowShortcuts },
    ],
    [togglePalette, handleNewChat, handleOpenSettings, handleShowShortcuts],
  );

  useGlobalShortcuts(shortcuts);

  useEffect(() => {
    setIsMac(navigator.userAgent.includes("Mac"));
  }, []);
  const metaKey = isMac ? "⌘" : "Ctrl+";
  const shiftKey = isMac ? "⇧" : "Shift+";

  return (
    <>
      <CommandDialog open={open} onOpenChange={setOpen}>
        <CommandInput placeholder={t.shortcuts.searchActions} />
        <CommandList>
          <CommandEmpty>{t.shortcuts.noResults}</CommandEmpty>
          <CommandGroup heading={t.shortcuts.actions}>
            <CommandItem onSelect={handleNewChat}>
              <MessageSquarePlusIcon className="mr-2 h-4 w-4" />
              {t.sidebar.newChat}
              <CommandShortcut>
                {metaKey}
                {shiftKey}N
              </CommandShortcut>
            </CommandItem>
            <CommandItem
              // What tasks were called before; people still type it.
              keywords={["Assignments"]}
              onSelect={() => goTo("/workspace/scheduled-tasks")}
            >
              <CalendarClockIcon className="mr-2 h-4 w-4" />
              {t.sidebar.scheduledTasks}
            </CommandItem>
            <CommandItem onSelect={handleOpenSettings}>
              <SettingsIcon className="mr-2 h-4 w-4" />
              {t.common.settings}
              <CommandShortcut>{metaKey},</CommandShortcut>
            </CommandItem>
            <CommandItem onSelect={handleShowShortcuts}>
              <KeyboardIcon className="mr-2 h-4 w-4" />
              {t.shortcuts.keyboardShortcuts}
              <CommandShortcut>{metaKey}/</CommandShortcut>
            </CommandItem>
          </CommandGroup>
        </CommandList>
      </CommandDialog>

      <Dialog open={shortcutsOpen} onOpenChange={setShortcutsOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>{t.shortcuts.keyboardShortcuts}</DialogTitle>
            <DialogDescription>
              {t.shortcuts.keyboardShortcutsDescription}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3 text-sm">
            {[
              { keys: `${metaKey}K`, label: t.shortcuts.openCommandPalette },
              { keys: `${metaKey}${shiftKey}N`, label: t.sidebar.newChat },
              { keys: `${metaKey}B`, label: t.shortcuts.toggleSidebar },
              { keys: `${metaKey},`, label: t.common.settings },
              {
                keys: `${metaKey}/`,
                label: t.shortcuts.keyboardShortcuts,
              },
            ].map(({ keys, label }) => (
              <div key={keys} className="flex items-center justify-between">
                <span className="text-muted-foreground">{label}</span>
                <kbd className="bg-muted text-muted-foreground rounded px-2 py-0.5 font-mono text-xs">
                  {keys}
                </kbd>
              </div>
            ))}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
