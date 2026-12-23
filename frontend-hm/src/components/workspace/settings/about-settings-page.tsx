"use client";

import { ChevronRightIcon, CopyIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useAuth } from "@/core/auth/AuthProvider";
import { writeTextToClipboard } from "@/core/clipboard";
import {
  selectAboutMarkdown,
  useBranding,
  useFeatures,
  useWorkspacePresentation,
} from "@/core/features";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";
import { SafeStreamdown } from "@/core/streamdown/components";
import { streamdownPluginsWithoutRawHtml } from "@/core/streamdown/plugins";
import { APP_VERSION } from "@/version";

import { SettingsPageLoading, SettingsPageUnread } from "./settings-page-state";

export function AboutSettingsPage({ focusTitle }: { focusTitle?: () => void }) {
  const { user } = useAuth();
  const { isLoading, providerName, supportURL } = useBranding();
  const { data: about, isError } = useFeatures(selectAboutMarkdown);
  const { technicalScreens } = useWorkspacePresentation();
  const { t } = useI18n();
  const copy = t.settings.about;
  const productName = useProductName();
  const administrator = user?.system_role === "admin";
  const [copyStatus, setCopyStatus] = useState<"copied" | "failed" | null>(
    null,
  );
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  async function copyVersion() {
    const copied = await writeTextToClipboard(APP_VERSION);
    if (timer.current) clearTimeout(timer.current);
    setCopyStatus(copied ? "copied" : "failed");
    timer.current = setTimeout(() => setCopyStatus(null), 2200);
  }

  if (!user || about === undefined || isLoading)
    return isError ? (
      <SettingsPageUnread focusTitle={focusTitle} />
    ) : (
      <SettingsPageLoading />
    );

  const provider = administrator ? providerName : null;
  return (
    <section className="space-y-4 [overflow-wrap:anywhere]">
      <h3 className="font-serif text-2xl font-semibold">{productName}</h3>
      {provider && <p className="text-sm">{copy.providedBy(provider)}</p>}
      {!administrator && <p className="text-sm">{copy.askAdministrator}</p>}
      {technicalScreens && <p className="text-sm">{copy.technicalScreens}</p>}
      {provider && supportURL && (
        <a
          href={supportURL}
          target="_blank"
          rel="noopener noreferrer"
          referrerPolicy="no-referrer"
          aria-label={copy.opensSupport(provider)}
          className="control-target hover:bg-muted flex min-w-0 items-center justify-between gap-2 border-b py-2 text-sm font-semibold"
        >
          {copy.support}
          <ChevronRightIcon className="size-4 shrink-0" aria-hidden />
        </a>
      )}
      {administrator && about?.trim() && (
        <SafeStreamdown
          {...streamdownPluginsWithoutRawHtml}
          mode="static"
          controls={false}
          linkSafety={{ enabled: false }}
        >
          {about}
        </SafeStreamdown>
      )}
      <div className="space-y-1.5">
        <h4 className="text-sm font-semibold">{copy.version}</h4>
        <div className="flex flex-wrap items-center gap-2">
          <code className="bg-muted min-w-0 rounded-md px-2 py-1 text-sm">
            {APP_VERSION}
          </code>
          <Button
            type="button"
            variant="outline"
            onClick={() => void copyVersion()}
          >
            <CopyIcon aria-hidden />
            {copyStatus === "copied" ? copy.copied : copy.copy}
          </Button>
        </div>
        <p className="text-muted-foreground text-sm">
          {provider
            ? copy.providerVersionHint(provider)
            : administrator
              ? copy.unnamedProviderVersionHint
              : copy.versionHint}
        </p>
        <span
          role="status"
          className={copyStatus === "failed" ? "text-bad text-sm" : "sr-only"}
        >
          {copyStatus === "copied"
            ? copy.copied
            : copyStatus === "failed"
              ? copy.copyFailed
              : ""}
        </span>
      </div>
    </section>
  );
}
