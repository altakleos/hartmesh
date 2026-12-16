"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

import {
  Sidebar,
  SidebarHeader,
  SidebarContent,
  SidebarFooter,
  useSidebar,
} from "@/components/ui/sidebar";

import { WorkspaceChannelsList } from "./channels/workspace-channels-list";
import { PluginNavigation } from "./plugin-navigation";
import { RecentChatList } from "./recent-chat-list";
import { WorkspaceHeader } from "./workspace-header";
import { WorkspaceNavChatList } from "./workspace-nav-chat-list";
import { WorkspaceAccountMenu, WorkspaceNavMenu } from "./workspace-nav-menu";
import { useWorkspaceNavigationGuard } from "./workspace-navigation";

export function WorkspaceSidebar({
  ...props
}: React.ComponentProps<typeof Sidebar>) {
  const pathname = usePathname();
  const router = useRouter();
  const { isMobile, setOpenMobile } = useSidebar();
  const guard = useWorkspaceNavigationGuard();
  useEffect(() => {
    setOpenMobile(false);
  }, [pathname, setOpenMobile]);
  return (
    <WorkspaceAccountMenu>
      <Sidebar variant="sidebar" collapsible="offcanvas" {...props}>
        <nav
          aria-label="Workspace"
          className="flex min-h-0 flex-1 flex-col p-2"
          onClickCapture={(event) => {
            if (
              (!isMobile && !guard?.current) ||
              event.button !== 0 ||
              event.metaKey ||
              event.ctrlKey ||
              event.shiftKey ||
              event.altKey
            ) {
              return;
            }
            const link =
              event.target instanceof Element
                ? event.target.closest("a[href]")
                : null;
            if (
              !(link instanceof HTMLAnchorElement) ||
              link.origin !== location.origin ||
              link.target ||
              link.hasAttribute("download")
            ) {
              return;
            }
            const destination = link.pathname + link.search + link.hash;
            if (guard?.current?.(destination, link)) {
              event.preventDefault();
              return;
            }
            if (!isMobile) return;
            // Finish navigation before dismissing the sheet that owns the link.
            event.preventDefault();
            if (link.pathname === pathname) setOpenMobile(false);
            router.push(destination);
          }}
        >
          <SidebarHeader className="px-1 py-0">
            <WorkspaceHeader />
          </SidebarHeader>
          <div>
            <WorkspaceNavChatList />
            <WorkspaceChannelsList />
            <PluginNavigation />
          </div>
          <SidebarContent className="-mx-2 border-t">
            <RecentChatList />
            <div className="hidden" data-sidebar="art" aria-hidden="true" />
          </SidebarContent>
          <SidebarFooter className="-mx-2 border-t p-1">
            <WorkspaceNavMenu />
          </SidebarFooter>
        </nav>
      </Sidebar>
    </WorkspaceAccountMenu>
  );
}
