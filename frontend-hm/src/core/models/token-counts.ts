import { useWorkspacePresentation } from "@/core/features/hooks";
import type { TokenUsageInlineMode } from "@/core/messages/usage-model";
import { useLocalSettings } from "@/core/settings";

import { useModels } from "./hooks";

/**
 * Whether the server shows this person token counts. The list of models is
 * read once, and an earlier Gateway counts for everybody in it, so its yes
 * holds only together with the technical screens, which are asked for again.
 */
export function useTokenCountsOffered(): boolean {
  const { tokenUsageEnabled } = useModels();
  const { technicalScreens } = useWorkspacePresentation();
  return tokenUsageEnabled && technicalScreens;
}

/**
 * How the token counts under answers and on subtasks are shown. Where they are
 * offered, a choice kept in this browser can turn them off.
 */
export function useTokenCounts(): TokenUsageInlineMode {
  const offered = useTokenCountsOffered();
  const [{ tokenUsage }] = useLocalSettings();
  return offered ? tokenUsage.inlineMode : "off";
}
