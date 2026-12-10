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
  useContext,
  useRef,
  useState,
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
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";
import { useAuth } from "@/core/auth/AuthProvider";
import { useI18n } from "@/core/i18n/hooks";
import { isStaticWebsiteOnly } from "@/core/static-mode";

import { AccountExportDialog } from "./account-export-dialog";
import { ConnectionAttention } from "./connections/attention";
import { useSettingsDialog } from "./settings";

const AccountMenuContext = createContext<
  ((trigger: HTMLButtonElement) => void) | null
>(null);

function initials(value: string): string {
  return value
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => Array.from(word)[0]?.toUpperCase() ?? "")
    .join("");
}

export function WorkspaceAccountMenu({ children }: { children: ReactNode }) {
  const { openSettings } = useSettingsDialog();
  const { opener, isMobile, setOpenMobile } = useSidebar();
  const { user, logout } = useAuth();
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const triggerRef = useRef<HTMLElement | null>(null);
  const exportTrigger = useRef<HTMLButtonElement>(null);
  const row = "min-h-12 w-full justify-start px-3";

  return (
    <AccountMenuContext.Provider
      value={(trigger) => {
        triggerRef.current = isMobile ? opener.current : trigger;
        if (isMobile) setOpenMobile(false);
        setOpen(true);
      }}
    >
      {children}
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent returnFocus={triggerRef} className="md:max-w-[520px]">
          <DialogHeader className="border-b pb-3">
            <DialogTitle>
              {user?.name ?? user?.email ?? t.workspace.settingsAndMore}
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-1">
            <DialogDescription className="mb-2 text-sm [overflow-wrap:anywhere]">
              {user
                ? t.workspace.signedInAs(user.email)
                : t.workspace.settingsAndMore}
            </DialogDescription>
            <Button
              type="button"
              variant="ghost"
              className={row}
              onClick={() => {
                setOpen(false);
                openSettings(undefined, triggerRef.current);
              }}
            >
              <Settings2Icon />
              {t.common.settings}
              <ConnectionAttention />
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
                {t.accountExport.menuItem}
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              className={row}
              onClick={() => {
                setOpen(false);
                openSettings("about", triggerRef.current);
              }}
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
                  onClick={() => void logout()}
                >
                  <LogOutIcon />
                  {t.workspace.logout}
                </Button>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>
      {exportOpen && (
        <AccountExportDialog
          open
          onOpenChange={setExportOpen}
          returnFocus={exportTrigger}
          standaloneHistory
        />
      )}
    </AccountMenuContext.Provider>
  );
}

export function WorkspaceNavMenu() {
  const open = useContext(AccountMenuContext);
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
            name
              ? t.workspace.settingsSignedIn(name)
              : t.workspace.settingsAndMore
          }
          className="h-auto min-h-14"
          onClick={(event) => open?.(event.currentTarget)}
        >
          {name && (
            <span
              aria-hidden="true"
              className="bg-primary text-primary-foreground grid size-8 shrink-0 place-items-center rounded-full text-xs font-semibold"
            >
              {initials(name)}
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
          <ChevronRightIcon />
        </SidebarMenuButton>
      </SidebarMenuItem>
    </SidebarMenu>
  );
}
