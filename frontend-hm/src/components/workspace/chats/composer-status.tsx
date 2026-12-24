import Link from "next/link";
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { buildLoginUrl } from "@/core/auth/types";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";
import type { ComposerSendFailure } from "@/core/threads/hooks";
import { forgetKeptDrafts } from "@/core/threads/kept-draft";
import type { UploadLimitViolation } from "@/core/uploads";

export function composerUploadSize(bytes: number, locale: string) {
  const unit =
    bytes >= 1024 * 1024 ? "megabyte" : bytes >= 1024 ? "kilobyte" : "byte";
  const divisor =
    unit === "megabyte" ? 1024 * 1024 : unit === "kilobyte" ? 1024 : 1;
  return new Intl.NumberFormat(locale, {
    maximumFractionDigits: 1,
    style: "unit",
    unit,
  }).format(bytes / divisor);
}

export function ComposerStatus({
  failure,
  violations,
  dismissFiles,
  nearlyFull,
  newChatHref,
  retry,
}: {
  failure?: ComposerSendFailure | null;
  violations: UploadLimitViolation[];
  dismissFiles: (code: UploadLimitViolation["code"]) => void;
  nearlyFull?: boolean;
  newChatHref: string;
  retry: () => void;
}) {
  const { t, locale } = useI18n();
  const product = useProductName();
  const copy = t.composer;
  const signedOut = failure === "signed-out" || failure === "access-off";
  useEffect(() => {
    // A way out of the account that no redirect passes.
    if (signedOut) void forgetKeptDrafts();
  }, [signedOut]);
  // The composer's own place says why nothing can be sent with no model.
  if (failure === "no-model") failure = null;
  const signedOut =
    failure === "signed-out" ||
    failure === "access-off" ||
    failure === "new-link";
  if (!failure && !violations.length && !nearlyFull) return null;

  const failureDetails =
    failure === "busy"
      ? copy.stillWriting(product)
      : signedOut
        ? copy.signedOut
        : failure === "offline"
          ? copy.offline(product)
          : copy.failed;
  const returnTo =
    typeof window === "undefined"
      ? newChatHref
      : window.location.pathname + window.location.search;

  return (
    <div className="mb-2 grid gap-2" data-testid="composer-status">
      {failure && (
        <StatusBlock
          kind="failed"
          className="p-3"
          inlineTitle
          title={copy.notSent}
          role="alert"
          action={
            failure !== "busy" && (
              <div className="flex flex-wrap gap-2">
                {signedOut && (
                  <Button variant="outline" asChild>
                    <a
                      href={buildLoginUrl(
                        returnTo,
                        failure !== "signed-out" && {
                          code:
                            failure === "new-link"
                              ? "new_link"
                              : "account_disabled",
                          message: "",
                        },
                      )}
                    >
                      {copy.signIn}
                    </a>
                  </Button>
                )}
                {(failure === "offline" || failure === "other") && (
                  <Button type="button" variant="outline" onClick={retry}>
                    {copy.retry}
                  </Button>
                )}
              </div>
            )
          }
        >
          {failureDetails}
        </StatusBlock>
      )}
      {violations.map(({ code, files, limit }) => {
        const names = files.map((file) => file.name).join(", ");
        const title =
          code === "max_files"
            ? copy.notAddedCount(files.length)
            : copy.notAdded(names);
        const detail =
          code === "max_files"
            ? copy.countLimit(limit)
            : code === "max_file_size"
              ? copy.oneLimit(composerUploadSize(limit, locale))
              : copy.totalLimit(composerUploadSize(limit, locale));
        return (
          <StatusBlock
            key={code}
            kind="incomplete"
            className="p-3"
            inlineTitle
            title={title}
            role="alert"
            action={
              <Button
                type="button"
                variant="outline"
                onClick={() => dismissFiles(code)}
              >
                {t.common.dismiss}
              </Button>
            }
          >
            {detail}
          </StatusBlock>
        );
      })}
      {nearlyFull && !failure && !violations.length && (
        <StatusBlock
          kind="incomplete"
          className="p-3"
          inlineTitle
          title={copy.longTitle}
          role="status"
          action={
            <Button variant="outline" asChild>
              <Link href={newChatHref}>{t.sidebar.newChat}</Link>
            </Button>
          }
        >
          {copy.longDetail}
        </StatusBlock>
      )}
    </div>
  );
}
