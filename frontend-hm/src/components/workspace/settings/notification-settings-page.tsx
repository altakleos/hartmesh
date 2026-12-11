"use client";

import { InfoIcon } from "lucide-react";
import { useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { useI18n } from "@/core/i18n/hooks";
import { type useNotification } from "@/core/notification/hooks";
import {
  sendTestNotification,
  useTestNotificationFailure,
} from "@/core/notification/test-notification";
import { useLocalSettings } from "@/core/settings";
import { cn } from "@/lib/utils";

export function NotificationSettingsPage({
  notification,
}: {
  notification: ReturnType<typeof useNotification>;
}) {
  const { t } = useI18n();
  const copy = t.settings.notification;
  const { permission, isSupported, requestPermission } = notification;
  const failed = useTestNotificationFailure();
  const [settings, setSettings] = useLocalSettings();
  const [sent, setSent] = useState(false);
  const asking = useRef(false);
  const label = useId();
  const description = useId();
  const checked = permission === "granted" && settings.notification.enabled;

  function setEnabled(enabled: boolean) {
    setSettings("notification", { enabled });
  }

  function sendTest() {
    return sendTestNotification(copy.testTitle, copy.testBody, () => {
      setEnabled(false);
      setSent(false);
    });
  }

  async function toggle() {
    if (asking.current) return;
    setSent(false);
    if (checked) {
      setEnabled(false);
      return;
    }
    asking.current = true;
    try {
      if (
        permission === "granted" ||
        (await requestPermission()) === "granted"
      ) {
        setEnabled(sendTest());
      }
    } finally {
      asking.current = false;
    }
  }

  return (
    <section className="space-y-4">
      {!isSupported || failed ? (
        <div className="bg-accent flex items-start gap-2 rounded-lg p-3 text-sm">
          <InfoIcon
            aria-hidden
            className="text-primary mt-0.5 size-4 shrink-0"
          />
          <p>
            <strong>{copy.notSupported}</strong> {copy.notSupportedHint}
          </p>
        </div>
      ) : permission === "denied" ? (
        <StatusBlock
          kind="incomplete"
          title={copy.denied}
          inlineTitle
          className="p-3"
        >
          {copy.deniedHint}
        </StatusBlock>
      ) : (
        <>
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0 space-y-1 pt-1">
              <p id={label} className="text-sm font-semibold">
                {copy.title}
              </p>
              <p id={description} className="text-muted-foreground text-sm">
                {copy.description}
              </p>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={checked}
              aria-labelledby={label}
              aria-describedby={description}
              onClick={() => void toggle()}
              className="control-target grid shrink-0 place-items-center rounded-lg"
            >
              <span
                aria-hidden
                className={cn(
                  "flex h-6 w-11 items-center rounded-full border p-0.5",
                  checked
                    ? "bg-primary border-primary justify-end"
                    : "border-control justify-start bg-[var(--control)]",
                )}
              >
                <span
                  className={cn(
                    "size-4 rounded-full",
                    checked ? "bg-primary-foreground" : "bg-surface",
                  )}
                />
              </span>
            </button>
          </div>
          {permission === "default" && (
            <p className="text-muted-foreground text-sm">
              {copy.requestPermission}
            </p>
          )}
          {checked && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <Button
                variant="outline"
                type="button"
                onClick={() => setSent(sendTest())}
              >
                {copy.testButton}
              </Button>
              <span role="status" className="text-muted-foreground text-sm">
                {sent && copy.sent}
              </span>
            </div>
          )}
        </>
      )}
      <p className="text-muted-foreground text-sm">{copy.browserHint}</p>
    </section>
  );
}
