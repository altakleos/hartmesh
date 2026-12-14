import { useFeatures, type FeaturesResponse } from "@/core/features";

import type { BrowserArea } from "./browser";

export {
  agentBrowserURL,
  readAgentFolder,
  readBrowserText,
} from "./browser-reads";

export function browserOperations(features: FeaturesResponse) {
  const protocol = features.file_browser;
  if (
    !protocol ||
    !Array.isArray(protocol.versions) ||
    !protocol.versions.includes(1) ||
    !["ordinary", "spaces"].includes(String(protocol.storage_mode))
  )
    return undefined;
  if (protocol.storage_mode === "ordinary") {
    return {
      personal: protocol.operations?.personal,
      shared: Array.isArray(protocol.operations?.shared)
        ? protocol.operations.shared.filter(
            (operation) =>
              operation === "select" ||
              operation === "folder" ||
              operation === "remove",
          )
        : [],
      agent: [],
    };
  }
  return protocol.operations;
}
export function useBrowserProtocol() {
  const result = useFeatures((features) => ({
    operations: browserOperations(features),
    ordinary: features.file_browser?.storage_mode === "ordinary",
  }));
  return {
    settled: !result.isPending,
    failed: result.isError,
    ordinary: result.data?.ordinary === true,
    supports: (source: BrowserArea, operation: string) =>
      !result.isError &&
      Array.isArray(result.data?.operations?.[source]) &&
      result.data.operations[source].includes(operation),
    refresh: result.refetch,
  };
}
