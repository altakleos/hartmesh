"use client";

import { ChevronRightIcon, CircleXIcon, TriangleAlertIcon } from "lucide-react";
import type { MouseEventHandler, ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";

type EarlierCopy = {
  title: string;
  detail: string;
  open: string;
  intro: string;
  bannerDetail: string;
  sheet: string;
  newest: string;
};

export function EarlierDraftRow({
  filepath,
  copy,
  disabled,
  onOpen,
}: {
  filepath: string;
  copy: EarlierCopy;
  disabled: boolean;
  onOpen: MouseEventHandler<HTMLButtonElement>;
}) {
  return (
    <li className="min-w-0">
      <Button
        type="button"
        variant="ghost"
        data-theme-part="card"
        className="border-border text-muted-foreground h-auto min-h-11 w-full min-w-0 justify-start gap-2 rounded-lg border border-dashed px-3 py-2 text-left whitespace-normal"
        aria-label={copy.open}
        data-slot="artifact-preview-trigger"
        data-artifact-path={filepath}
        disabled={disabled}
        onClick={onOpen}
      >
        <span className="min-w-0 flex-1 wrap-anywhere">
          <span className="text-foreground block font-semibold">
            {copy.title}
          </span>
          <span className="block text-xs font-normal">{copy.detail}</span>
        </span>
        <ChevronRightIcon aria-hidden="true" className="size-4" />
      </Button>
    </li>
  );
}

export function WithheldReport({
  filepath,
  reason,
  disabled,
  onOpen,
}: {
  filepath: string;
  reason?: string;
  disabled: boolean;
  onOpen: MouseEventHandler<HTMLButtonElement>;
}) {
  const { t } = useI18n();
  return (
    <li className="bg-bad-bg flex min-w-0 items-start gap-2 rounded-lg p-3">
      <CircleXIcon
        aria-hidden="true"
        className="text-bad mt-0.5 size-4 shrink-0"
      />
      <div className="min-w-0 space-y-1 wrap-anywhere">
        <p className="text-sm">
          <strong>{t.report.withheld}</strong>
          {reason && (
            <>
              {" "}
              <span>{reason}</span>
            </>
          )}
        </p>
        <Button
          variant="outline"
          className="mt-1"
          data-slot="artifact-preview-trigger"
          data-artifact-path={filepath}
          disabled={disabled}
          onClick={onOpen}
        >
          {t.report.checkWithheld}
        </Button>
      </div>
    </li>
  );
}

export function ReportDraftWarning({
  intro,
  detail,
  children,
}: {
  intro: string;
  detail: string;
  children: ReactNode;
}) {
  return (
    <aside
      role="note"
      className="bg-warn-bg mb-4 flex min-w-0 items-start gap-3 rounded-lg p-3 text-sm"
    >
      <TriangleAlertIcon
        aria-hidden="true"
        className="text-warn mt-0.5 size-4 shrink-0"
      />
      <div className="min-w-0 space-y-2 wrap-anywhere">
        <p>
          <strong>{intro}</strong> {detail}
        </p>
        <div className="flex flex-wrap gap-2">{children}</div>
      </div>
    </aside>
  );
}

export function EarlierDraftBanner({
  copy,
  onOpen,
}: {
  copy: EarlierCopy;
  onOpen: () => void;
}) {
  return (
    <ReportDraftWarning intro={copy.intro} detail={copy.bannerDetail}>
      <Button variant="outline" onClick={onOpen}>
        {copy.newest}
      </Button>
    </ReportDraftWarning>
  );
}
