import { cookies } from "next/headers";
import { Toaster } from "sonner";

import { QueryClientProvider } from "@/components/query-client-provider";
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar";
import { CommandPalette } from "@/components/workspace/command-palette";
import { WorkspaceConnectionReturn } from "@/components/workspace/connections/workspace-return";
import { GatewayOfflineBanner } from "@/components/workspace/gateway-offline-banner";
import { ModelLoadErrorBanner } from "@/components/workspace/model-load-error-banner";
import { SettingsDialogHost } from "@/components/workspace/settings";
import { TelegramSetupHost } from "@/components/workspace/telegram/setup-host";
import { WorkspaceConnectionStatus } from "@/components/workspace/workspace-connection-status";
import { WorkspaceSessionGate } from "@/components/workspace/workspace-session-gate";
import { WorkspaceSettingsDeepLink } from "@/components/workspace/workspace-settings-deep-link";
import { WorkspaceSidebar } from "@/components/workspace/workspace-sidebar";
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
      <GatewayOfflineBanner
        gatewayUnavailable={gatewayUnavailable}
        showSupport
      />
      <WorkspaceSessionGate
        route={children}
        gatewayUnavailable={gatewayUnavailable}
      >
        <FileActionLifetimeProvider>
          <HomeFileTransferProvider>
            <ExtensionPageBootstrap />
            <div className="flex h-dvh min-w-0 flex-col">
              <WorkspaceConnectionStatus />
              <SidebarProvider
                className="relative min-h-0 flex-1"
                defaultOpen={initialSidebarOpen}
              >
                <WorkspaceSidebar className="absolute h-full" />
                <SidebarInset className="min-w-0">
                  <ModelLoadErrorBanner
                    gatewayUnavailable={gatewayUnavailable}
                  />
                  {children}
                </SidebarInset>
              </SidebarProvider>
            </div>
            <CommandPalette />
            <SettingsDialogHost />
            <TelegramSetupHost />
            <WorkspaceSettingsDeepLink />
            <WorkspaceConnectionReturn />
            <Toaster position="top-center" />
          </HomeFileTransferProvider>
        </FileActionLifetimeProvider>
      </WorkspaceSessionGate>
    </QueryClientProvider>
  );
}
