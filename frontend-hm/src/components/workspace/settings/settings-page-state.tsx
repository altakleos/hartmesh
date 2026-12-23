"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useRefreshFeatures } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";

export function SettingsPageLoading() {
  const { t } = useI18n();
  return (
    <p role="status" className="text-muted-foreground py-8 text-center text-sm">
      {t.common.loading}
    </p>
  );
}

/** A page that depends on the server's answer, which could not be read. */
export function SettingsPageUnread({
  focusTitle,
}: {
  focusTitle?: () => void;
}) {
  const { t } = useI18n();
  const refresh = useRefreshFeatures();
  const [asking, setAsking] = useState(false);
  if (asking) return <SettingsPageLoading />;
  return (
    <div role="alert">
      {t.workspace.gatewayUnavailable}{" "}
      <Button
        variant="outline"
        onClick={() => {
          // The button goes while the server is asked, so the title holds the
          // focus whatever the answer is.
          focusTitle?.();
          setAsking(true);
          void refresh().finally(() => setAsking(false));
        }}
      >
        {t.connections.retry}
      </Button>
    </div>
  );
}
