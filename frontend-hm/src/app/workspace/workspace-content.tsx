import { cookies } from "next/headers";

import { QueryClientProvider } from "@/components/query-client-provider";
import { WorkspaceDialogHistory } from "@/components/ui/dialog-history";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { Toaster } from "@/components/ui/sonner";
import { AttentionDot } from "@/components/workspace/attention/nav";
import { ChannelPictures } from "@/components/workspace/channels/channel-provider-icon";
import { SlackReturn } from "@/components/workspace/channels/slack-return";
import { CommandPalette } from "@/components/workspace/command-palette";
import { WorkspaceConnectionReturn } from "@/components/workspace/connections/workspace-return";
import { ModelLoadErrorBanner } from "@/components/workspace/model-load-error-banner";
import { ReturnedWork } from "@/components/workspace/returned-work";
import { ScheduledTaskNotices } from "@/components/workspace/scheduled-task-notices";
import { SettingsDialogHost } from "@/components/workspace/settings";
import { TelegramSetupHost } from "@/components/workspace/telegram/setup-host";
import { ThreadDeleteDialogProvider } from "@/components/workspace/thread-delete-dialog";
import { UsedLinkNotice } from "@/components/workspace/used-link-notice";
import { WorkspaceConnectionStatus } from "@/components/workspace/workspace-connection-status";
import { WorkspaceNavigationProvider } from "@/components/workspace/workspace-navigation";
import { WorkspaceSessionGate } from "@/components/workspace/workspace-session-gate";
import { WorkspaceSettingsDeepLink } from "@/components/workspace/workspace-settings-deep-link";
import { WorkspaceSidebar } from "@/components/workspace/workspace-sidebar";
import { WorkspaceSkipLink } from "@/components/workspace/workspace-skip-link";
import { HomeFileTransferProvider } from "@/core/agent-instances/home-transfers";
import { ExtensionPageBootstrap } from "@/core/extensions/hooks";
import { FileActionLifetimeProvider } from "@/core/file-areas/file-action-lifetime";

function parseSidebarOpenCookie(
  value: string | undefined,
): boolean | undefined {
  if (value === "true") return true;
  if (value === "false") return false;
  return undefined;
}

export async function WorkspaceContent({
  children,
  gatewayUnavailable = false,
}: Readonly<{
  children: React.ReactNode;
  gatewayUnavailable?: boolean;
}>) {
  const cookieStore = await cookies();
  const initialSidebarOpen = parseSidebarOpenCookie(
    cookieStore.get("sidebar_state")?.value,
  );

  return (
    <QueryClientProvider>
      <WorkspaceSessionGate
        route={children}
        gatewayUnavailable={gatewayUnavailable}
      >
        <FileActionLifetimeProvider>
          <HomeFileTransferProvider>
            <ChannelPictures>
              <WorkspaceDialogHistory>
                <ExtensionPageBootstrap />
                <ScheduledTaskNotices>
                  <div className="flex h-dvh min-w-0 flex-col">
                    <WorkspaceSkipLink />
                    <WorkspaceConnectionStatus />

                    <SidebarProvider
                      className="relative min-h-0 flex-1"
                      defaultOpen={initialSidebarOpen}
                      mark={<AttentionDot />}
                    >
                      <WorkspaceNavigationProvider>
                        <ThreadDeleteDialogProvider>
                          <WorkspaceSidebar className="absolute h-full" />
                          <SidebarInset
                            id="workspace-content"
                            tabIndex={-1}
                            className="min-w-[min(320px,100vw)]"
                          >
                            <ModelLoadErrorBanner
                              gatewayUnavailable={gatewayUnavailable}
                            />
                            <ReturnedWork>
                              <UsedLinkNotice />
                            </ReturnedWork>
                            {children}
                          </SidebarInset>
                        </ThreadDeleteDialogProvider>
                      </WorkspaceNavigationProvider>
                    </SidebarProvider>
                  </div>
                </ScheduledTaskNotices>
                {/* Before those that can say something as they are mounted:
                    what is said before it listens is never shown. */}
                <Toaster />
                <CommandPalette />
                <SettingsDialogHost />
                <TelegramSetupHost />
                <WorkspaceSettingsDeepLink />
                <WorkspaceConnectionReturn />
                <SlackReturn />
              </WorkspaceDialogHistory>
            </ChannelPictures>
          </HomeFileTransferProvider>
        </FileActionLifetimeProvider>
      </WorkspaceSessionGate>
    </QueryClientProvider>
  );
}
