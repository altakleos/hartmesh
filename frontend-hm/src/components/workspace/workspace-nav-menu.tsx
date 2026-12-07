"use client";

import {
  ChevronsUpDown,
  DownloadIcon,
  InfoIcon,
  Settings2Icon,
  SettingsIcon,
} from "lucide-react";
import { useEffect, useState } from "react";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar,
} from "@/components/ui/sidebar";
import { useAuth } from "@/core/auth/AuthProvider";
import type { User } from "@/core/auth/types";
import { useI18n } from "@/core/i18n/hooks";
import { isStaticWebsiteOnly } from "@/core/static-mode";

import { AccountExportDialog } from "./account-export-dialog";
import { ConnectionAttention } from "./connections/attention";
import { PersonIdentity } from "./person-identity";
import { useSettingsDialog } from "./settings";

function NavMenuButtonContent({
  isSidebarOpen,
  user,
  t,
}: {
  isSidebarOpen: boolean;
  user: User | null;
  t: ReturnType<typeof useI18n>["t"];
}) {
  return isSidebarOpen ? (
    <div className="text-muted-foreground flex w-full items-center gap-2 text-left text-sm">
      <SettingsIcon className="size-4 shrink-0" />
      {user ? (
        <PersonIdentity person={user} className="flex-1" />
      ) : (
        <span>{t.workspace.settingsAndMore}</span>
      )}
      <ChevronsUpDown className="text-muted-foreground ml-auto size-4 shrink-0" />
    </div>
  ) : (
    <div className="flex size-full items-center justify-center">
      <SettingsIcon className="text-muted-foreground size-4" />
    </div>
  );
}

export function WorkspaceNavMenu() {
  const { openSettings } = useSettingsDialog();
  const { user } = useAuth();
  const [mounted, setMounted] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const { open, isMobile } = useSidebar();
  const isSidebarOpen = open || isMobile;
  const { t } = useI18n();

  useEffect(() => {
    setMounted(true);
  }, []);

  return (
    <>
      <SidebarMenu className="w-full">
        <SidebarMenuItem>
          {mounted ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <SidebarMenuButton
                  size="lg"
                  aria-label={t.workspace.settingsAndMore}
                  className="data-[state=open]:bg-sidebar-accent data-[state=open]:text-sidebar-accent-foreground h-auto min-h-12 group-data-[collapsible=icon]:min-h-0"
                >
                  <NavMenuButtonContent
                    isSidebarOpen={isSidebarOpen}
                    user={user}
                    t={t}
                  />
                </SidebarMenuButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent
                className="w-(--radix-dropdown-menu-trigger-width) max-w-(--radix-dropdown-menu-content-available-width) min-w-56 rounded-lg"
                align="end"
                sideOffset={4}
              >
                {user && (
                  <>
                    <DropdownMenuLabel>
                      <PersonIdentity person={user} />
                    </DropdownMenuLabel>
                    <DropdownMenuSeparator />
                  </>
                )}
                <DropdownMenuGroup>
                  <DropdownMenuItem
                    onClick={() => {
                      openSettings("appearance");
                    }}
                  >
                    <Settings2Icon />
                    {t.common.settings}
                    <ConnectionAttention />
                  </DropdownMenuItem>
                  {/* A static demo has no Gateway to prepare it. */}
                  {!isStaticWebsiteOnly() && (
                    <DropdownMenuItem onClick={() => setExportOpen(true)}>
                      <DownloadIcon />
                      {t.accountExport.menuItem}
                    </DropdownMenuItem>
                  )}
                </DropdownMenuGroup>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onClick={() => {
                    openSettings("about");
                  }}
                >
                  <InfoIcon />
                  {t.workspace.about}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : (
            <SidebarMenuButton
              size="lg"
              className="pointer-events-none h-auto min-h-12 group-data-[collapsible=icon]:min-h-0"
            >
              <NavMenuButtonContent
                isSidebarOpen={isSidebarOpen}
                user={user}
                t={t}
              />
            </SidebarMenuButton>
          )}
        </SidebarMenuItem>
      </SidebarMenu>
      {/* Mounted only while open, so it never shows what an earlier opening saw. */}
      {exportOpen && <AccountExportDialog open onOpenChange={setExportOpen} />}
    </>
  );
}
