"use client";

import { useContext, type ReactNode } from "react";

import { BlockingPage } from "@/components/blocking-page";
import { Button } from "@/components/ui/button";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US-base";
import { useProductIdentity } from "@/core/product/snapshot";

export function PageLoadError({
  retry,
  support,
}: {
  retry: () => void;
  support?: ReactNode;
}) {
  const identity = useProductIdentity();
  const copy = (useContext(I18nContext)?.t ?? enUS).blocking;
  return (
    <BlockingPage
      heading={identity?.name ?? copy.errorTitle}
      message={copy.errorMessage}
      support={support}
      action={
        <Button className="min-h-11" onClick={retry}>
          {copy.retry}
        </Button>
      }
    />
  );
}
