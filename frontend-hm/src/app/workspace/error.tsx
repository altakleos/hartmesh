"use client";

import { PageLoadError } from "@/components/page-load-error";
import { ProviderIdentity } from "@/core/product/provider-presentation";

export default function WorkspaceError({ retry }: { retry: () => void }) {
  return <PageLoadError retry={retry} support={<ProviderIdentity />} />;
}
