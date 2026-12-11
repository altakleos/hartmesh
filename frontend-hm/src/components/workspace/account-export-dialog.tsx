"use client";

import {
  CheckIcon,
  DownloadIcon,
  Loader2Icon,
  TriangleAlertIcon,
} from "lucide-react";
import {
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import { ProviderSupportLink } from "@/components/workspace/instances/execution-notice";
import {
  AccountExportBusyError,
  AccountExportUnavailableError,
  accountExportPercent,
  urlOfAccountExportPart,
  useAccountExport,
  useDiscardAccountExport,
  useStartAccountExport,
  type AccountExportStatus,
} from "@/core/account-export";
import { useAuth } from "@/core/auth/AuthProvider";
import { useBranding } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

type Translations = ReturnType<typeof useI18n>["t"]["accountExport"];

function whenLabel(value: string, locale: string) {
  const when = new Date(value);
  return when.toDateString() === new Date().toDateString()
    ? when.toLocaleTimeString(locale, { timeStyle: "short" })
    : when.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
}

function partSize(bytes: number, locale: string, t: Translations) {
  if (bytes < 1_000_000) return t.lessThanMB;
  const gigabytes = bytes >= 1_000_000_000;
  const amount = new Intl.NumberFormat(locale, {
    maximumFractionDigits: gigabytes ? 1 : 0,
  }).format(bytes / (gigabytes ? 1_000_000_000 : 1_000_000));
  return gigabytes ? t.gigabytes(amount) : t.megabytes(amount);
}

function Contents({ t }: { t: Translations }) {
  return (
    <div className="space-y-2 text-sm">
      <p>{t.description}</p>
      <p>{t.onlyYours}</p>
    </div>
  );
}

function Building({
  status,
  t,
}: {
  status: AccountExportStatus;
  t: Translations;
}) {
  const { progress } = status;
  const percent = accountExportPercent(progress);
  return (
    <div className="space-y-3">
      <p className="text-sm font-semibold">{t.preparing}</p>
      <Progress
        value={percent}
        aria-label={t.preparing}
        aria-valuetext={`${percent}%`}
        aria-valuenow={percent}
      />
      <p className="text-muted-foreground text-sm tabular-nums">
        {t.conversationsProgress(
          progress.conversations_done,
          progress.conversations_total,
        )}
        {" · "}
        {t.filesProgress(progress.files_done, progress.files_total)}
      </p>
      <p className="text-sm">{t.keepsGoing}</p>
    </div>
  );
}

function Ready({
  status,
  t,
  locale,
}: {
  status: AccountExportStatus;
  t: Translations;
  locale: string;
}) {
  const count = status.parts.length;
  return (
    <div className="space-y-3">
      <div className="bg-ok-bg flex gap-2 rounded-lg p-3 text-sm">
        <CheckIcon className="text-ok mt-0.5 size-4 shrink-0" aria-hidden />
        <p>{t.ready(whenLabel(status.started_at, locale))}</p>
      </div>
      <ul className="divide-y border-y">
        {status.parts.map((part) => (
          <li
            key={part.number}
            className="flex min-w-0 items-center justify-between gap-2 py-2"
          >
            <div className="min-w-0 text-sm">
              <p className="font-medium">
                {count === 1 ? t.singleFile : t.part(part.number, count)}
              </p>
              <p className="text-muted-foreground text-xs tabular-nums">
                {partSize(part.size, locale, t)}
              </p>
            </div>
            <Button
              asChild
              variant={part.downloaded ? "outline" : "default"}
              className="min-w-0 whitespace-normal"
            >
              <a
                href={urlOfAccountExportPart(part.number)}
                download
                aria-label={
                  count === 1 ? t.download : t.downloadPart(part.number, count)
                }
              >
                <DownloadIcon aria-hidden />
                {part.downloaded ? t.downloaded : t.download}
              </a>
            </Button>
          </li>
        ))}
      </ul>
      {count > 1 && <p className="text-sm">{t.multiPart(count)}</p>}
      <p className="text-muted-foreground text-sm">
        {status.state === "downloaded"
          ? t.allDownloaded
          : status.expires_at === null
            ? t.keptWhileDownloading
            : t.availableUntil(
                new Date(status.expires_at).toDateString() ===
                  new Date().toDateString()
                  ? t.todayAt(whenLabel(status.expires_at, locale))
                  : whenLabel(status.expires_at, locale),
              )}
      </p>
      {status.skipped > 0 && (
        <p className="text-muted-foreground text-sm">
          {t.skipped(status.skipped)}
        </p>
      )}
      <details className="border-t">
        <summary className="control-target cursor-pointer content-center text-sm font-medium">
          {t.whatIsInside}
        </summary>
        <Contents t={t} />
      </details>
    </div>
  );
}

function Alert({
  children,
  warning = false,
}: {
  children: ReactNode;
  warning?: boolean;
}) {
  return (
    <div
      role="alert"
      className={cn(
        "flex gap-2 rounded-lg p-3 text-sm",
        warning ? "bg-warn-bg text-warn" : "bg-bad-bg text-bad",
      )}
    >
      <TriangleAlertIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
      <div className="min-w-0 space-y-1">{children}</div>
    </div>
  );
}

function AdministratorSpaceNotice() {
  const { t } = useI18n();
  const { providerName, supportURL } = useBranding({ enabled: false });
  return (
    <>
      <p>
        {t.accountExport.noSpaceAdmin(
          providerName ?? t.agentInstances.providerFallback,
        )}
      </p>
      <ProviderSupportLink
        provider={providerName}
        supportURL={supportURL}
        className="control-target inline-flex items-center"
      />
    </>
  );
}

function NoSpace() {
  const { t } = useI18n();
  const { user } = useAuth();
  return user?.system_role === "admin" ? (
    <AdministratorSpaceNotice />
  ) : (
    <p>{t.accountExport.noSpace}</p>
  );
}

/** Follow the Gateway-owned export while the sheet is open. */
export function AccountExportDialog({
  open,
  onOpenChange,
  returnFocus,
  standaloneHistory = false,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  returnFocus?: RefObject<HTMLElement | null>;
  standaloneHistory?: boolean;
}) {
  const { t: all, locale } = useI18n();
  const t = all.accountExport;
  const query = useAccountExport(open);
  const start = useStartAccountExport();
  const discard = useDiscardAccountExport();
  const [startError, setStartError] = useState<unknown>(null);
  const [deleteFailed, setDeleteFailed] = useState(false);
  const [outcome, setOutcome] = useState<"stopped" | "deleted" | null>(null);
  const [seen, setSeen] = useState(false);
  const prepareButton = useRef<HTMLButtonElement>(null);
  const status = query.data;
  if (status && !seen) setSeen(true);

  useLayoutEffect(() => {
    if (outcome && !status) prepareButton.current?.focus();
  }, [outcome, status]);

  function prepare() {
    setStartError(null);
    setSeen(false);
    setOutcome(null);
    start.mutate(undefined, { onError: setStartError });
  }

  function remove() {
    setDeleteFailed(false);
    const result = status?.state === "building" ? "stopped" : "deleted";
    discard.mutate(undefined, {
      onSuccess: () => {
        setSeen(false);
        setOutcome(result);
      },
      onError: () => setDeleteFailed(true),
    });
  }

  const retryStart = (
    <Button type="button" onClick={prepare} disabled={start.isPending}>
      {t.tryAgain}
    </Button>
  );
  let body: ReactNode;
  let footer: ReactNode = null;
  if (query.isError && !status) {
    const unavailable = query.error instanceof AccountExportUnavailableError;
    body = (
      <Alert>
        <p>{unavailable ? t.unavailable : t.loadFailed}</p>
      </Alert>
    );
    if (!unavailable) {
      footer = (
        <Button
          type="button"
          variant="outline"
          onClick={() => void query.refetch()}
        >
          {t.tryAgain}
        </Button>
      );
    }
  } else if (query.isPending) {
    body = (
      <Loader2Icon
        className="size-4 animate-spin"
        role="status"
        aria-label={all.common.loading}
      />
    );
  } else if (startError instanceof AccountExportUnavailableError) {
    body = (
      <Alert>
        <p>{t.unavailable}</p>
      </Alert>
    );
  } else if (startError instanceof AccountExportBusyError) {
    body = (
      <Alert warning>
        <p>{t.busy}</p>
      </Alert>
    );
    footer = retryStart;
  } else if (startError || status?.state === "failed") {
    body = (
      <Alert>
        {!startError && status?.error?.code === "no_space" ? (
          <NoSpace />
        ) : (
          <p>{t.failed}</p>
        )}
      </Alert>
    );
    footer = retryStart;
  } else if (!status) {
    body = (
      <div className="space-y-3">
        <p
          role="status"
          className={outcome ? "text-ok flex gap-2 text-sm" : "sr-only"}
        >
          {outcome && (
            <>
              <CheckIcon className="mt-0.5 size-4 shrink-0" aria-hidden />
              {t[outcome]}
            </>
          )}
        </p>
        {seen && !outcome && <p className="text-sm">{t.gone}</p>}
        <Contents t={t} />
        <p className="text-muted-foreground text-sm">{t.closeAnytime}</p>
      </div>
    );
    footer = (
      <Button
        ref={prepareButton}
        type="button"
        onClick={prepare}
        disabled={start.isPending}
      >
        {t.start}
      </Button>
    );
  } else if (status.state === "building") {
    body = <Building status={status} t={t} />;
    footer = (
      <Button
        type="button"
        variant="outline"
        onClick={remove}
        disabled={discard.isPending}
      >
        {t.stop}
      </Button>
    );
  } else {
    body = <Ready status={status} t={t} locale={locale} />;
    footer = (
      <Button
        type="button"
        variant="destructive"
        onClick={remove}
        disabled={discard.isPending}
      >
        {t.deleteNow}
      </Button>
    );
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      standaloneHistory={standaloneHistory}
    >
      <DialogContent
        returnFocus={returnFocus}
        aria-describedby={undefined}
        className="account-export-sheet flex min-w-0 flex-col gap-0 [overflow-wrap:anywhere] md:max-w-[520px]"
      >
        <DialogHeader className="shrink-0 border-b">
          <DialogTitle>{t.title}</DialogTitle>
        </DialogHeader>
        <div
          aria-live="polite"
          className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto overscroll-contain pt-3 pb-4"
        >
          {body}
          {deleteFailed && (
            <Alert>
              <p>{t.deleteFailed}</p>
            </Alert>
          )}
        </div>
        {footer && (
          <DialogFooter className="shrink-0 border-t [&>*]:w-full md:[&>*]:w-auto">
            {footer}
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}
