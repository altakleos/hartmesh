"use client";

import {
  ChevronRightIcon,
  DownloadIcon,
  InfoIcon,
  LogOutIcon,
  Settings2Icon,
} from "lucide-react";
import {
  createContext,
  lazy,
  Suspense,
  useContext,
  useRef,
  useState,
  type FocusEvent,
  type ReactNode,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { takeWorkspaceDialogDepth } from "@/components/ui/dialog-history";
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { useAccountExportCopy } from "@/core/i18n/locales/account-export";
import { isStaticWebsiteOnly } from "@/core/static-mode";
import { cn } from "@/lib/utils";

import { personInitials } from "./person-identity";
import { useSettingsDialog } from "./settings";
import { useAttention } from "./use-attention";

const AccountExportDialog = lazy(() =>
  import("./account-export-dialog").then(({ AccountExportDialog }) => ({
    default: AccountExportDialog,
  })),
);

const AccountMenuContext = createContext<{
  open?: (trigger: HTMLButtonElement) => void;
  toCheck: number;
}>({ toCheck: 0 });

/** Keeps its place without a fault, so nothing moves. The words beside it speak. */
function AttentionMark({ on }: { on: boolean }) {
  return (
    <span
      aria-hidden="true"
      data-mark={on ? "attention" : undefined}
      className={cn("size-2 shrink-0 rounded-full", on && "bg-bad")}
    />
  );
}

export function WorkspaceAccountMenu({ children }: { children: ReactNode }) {
  const { openSettings } = useSettingsDialog();
  const sidebar = useSidebar();
  const { opener, isMobile, openMobile, setOpenMobile } = sidebar;
  const { user, logout } = useAuth();
  const { t } = useI18n();
  const exportCopy = useAccountExportCopy();
  const [open, setOpen] = useState(false);
  // On a phone the window closes the menu it was opened from.
  const attention = useAttention({
    enabled: !isMobile || openMobile || open,
    shown: open || (isMobile ? openMobile : sidebar.open),
  });
  const [exportOpen, setExportOpen] = useState(false);
  const triggerRef = useRef<HTMLElement | null>(null);
  const exportTrigger = useRef<HTMLButtonElement>(null);
  // With large text a row wraps, and its gaps leave the room to the words.
  const row =
    "h-auto min-h-12 w-full justify-start gap-[8px] px-[12px]! py-1 text-left whitespace-normal";
  // A browser can leave a tall row that gets the focus partly behind the title.
  // Not for a browser window that returns: nothing in the page had the focus.
  const clearOfTitle = (event: FocusEvent<HTMLElement>) => {
    const { currentTarget, relatedTarget } = event;
    if (relatedTarget && currentTarget.matches(":focus-visible"))
      currentTarget.scrollIntoView({ block: "nearest" });
  };
  const showSettings = (section?: "about") => {
    const replaceHistoryEntry = takeWorkspaceDialogDepth() > 0;
    setExportOpen(false);
    setOpen(false);
    openSettings(section, triggerRef.current, { replaceHistoryEntry });
  };

  return (
    <AccountMenuContext.Provider
      value={{
        toCheck: attention.count,
        open: (trigger) => {
          triggerRef.current = isMobile ? opener.current : trigger;
          if (isMobile) setOpenMobile(false);
          setOpen(true);
        },
      }}
    >
      {children}
      <Dialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next);
          if (!next) setExportOpen(false);
        }}
      >
        <DialogContent
          returnFocus={triggerRef}
          // The title stays on top: rows that get the focus stop below it. More
          // room than this and the tallest row no longer fits a small phone.
          className="scroll-pt-24! scroll-pb-1! [overflow-wrap:anywhere] md:max-w-[520px]"
        >
          <DialogHeader className="border-b pb-3">
            <DialogTitle className="line-clamp-2">
              {user?.name ?? user?.email ?? t.workspace.settingsAndMore}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-1">
            <DialogDescription className="mb-2 text-sm">
              {user
                ? t.workspace.signedInAs(user.email)
                : t.workspace.settingsAndMore}
            </DialogDescription>
            <Button
              type="button"
              variant="ghost"
              className={row}
              onFocus={clearOfTitle}
              onClick={() => showSettings()}
            >
              <Settings2Icon />
              <span className="min-w-0 flex-1">
                <span className="block">{t.common.settings}</span>
                {attention.names && (
                  <>
                    {" "}
                    <span className="text-warn block text-xs font-normal">
                      {attention.names}
                    </span>
                  </>
                )}
              </span>
              <AttentionMark on={attention.count > 0} />
              <ChevronRightIcon />
            </Button>
            {!isStaticWebsiteOnly() && (
              <Button
                ref={exportTrigger}
                type="button"
                variant="ghost"
                className={row}
                onClick={() => setExportOpen(true)}
              >
                <DownloadIcon />
                {exportCopy.menuItem}
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              className={row}
              onClick={() => showSettings("about")}
            >
              <InfoIcon />
              {t.workspace.about}
            </Button>
            {!isStaticWebsiteOnly() && user && (
              <div className="mt-2 border-t pt-2">
                <Button
                  type="button"
                  variant="ghost"
                  className={row}
                  onClick={() => {
                    // Claim this entry before logout unmounts the menu. Its
                    // cleanup would otherwise race sign-in with history.back().
                    const replace = takeWorkspaceDialogDepth() > 0;
                    void logout(replace ? "replace" : "push");
                  }}
                >
                  <LogOutIcon />
                  {t.workspace.logout}
                </Button>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>
      {open && exportOpen && (
        <Suspense
          fallback={
            <p role="status" className="sr-only">
              {t.common.loading}
            </p>
          }
        >
          <AccountExportDialog
            open
            onOpenChange={setExportOpen}
            returnFocus={exportTrigger}
            standaloneHistory
          />
        </Suspense>
      )}
    </AccountMenuContext.Provider>
  );
}

export function WorkspaceNavMenu() {
  const { open, toCheck } = useContext(AccountMenuContext);
  const { user } = useAuth();
  const { t } = useI18n();
  const name = user?.name ?? user?.email;

  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <SidebarMenuButton
          size="lg"
          aria-haspopup="dialog"
          aria-label={
            (name
              ? t.workspace.settingsSignedIn(name)
              : t.workspace.settingsAndMore) +
            (toCheck ? t.workspace.countToCheck(toCheck) : "")
          }
          className="h-auto min-h-14 gap-[8px] p-[8px]"
          onClick={(event) => open?.(event.currentTarget)}
        >
          {name && (
            <span
              aria-hidden="true"
              className="bg-primary text-primary-foreground grid size-8 shrink-0 place-items-center rounded-full text-xs font-semibold"
            >
              {personInitials(name)}
            </span>
          )}
          <span className="flex min-w-0 flex-1 flex-col">
            {name && (
              <span className="line-clamp-2 font-semibold [overflow-wrap:anywhere] whitespace-normal">
                {name}
              </span>
            )}
            <span className="text-muted-foreground text-xs">
              {t.workspace.settingsAndMore}
            </span>
          </span>
          <AttentionMark on={toCheck > 0} />
          <ChevronRightIcon />
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
