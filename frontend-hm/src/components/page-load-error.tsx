"use client";

import { useContext } from "react";

import { BlockingPage } from "@/components/blocking-page";
import { Button } from "@/components/ui/button";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { ProviderIdentity, useProductIdentity } from "@/core/product/context";

export function PageLoadError({
  retry,
  showSupport = true,
}: {
  retry: () => void;
  showSupport?: boolean;
}) {
  const identity = useProductIdentity();
  const copy = (useContext(I18nContext)?.t ?? enUS).blocking;
  return (
    <BlockingPage
      heading={identity?.name ?? copy.errorTitle}
      message={copy.errorMessage}
      support={showSupport && <ProviderIdentity />}
      action={
        <Button className="min-h-11" onClick={retry}>
          {copy.retry}
        </Button>
      }
    />
  );
}
