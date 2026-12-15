"use client";

import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, File, Folder, Plus } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Sheet,
  SheetContent,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
import type { WorkSource } from "@/core/agent-instances/api";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { readAgentFolder } from "@/core/file-areas/browser-protocol";
import { useI18n } from "@/core/i18n/hooks";
import { assignmentPagesTranslations } from "@/core/i18n/locales/assignment-pages";
import { useIsMobile } from "@/hooks/use-mobile";

export function AssignmentFilePicker({
  instance,
  selected,
  add,
}: {
  instance: SynthDetail;
  selected: readonly WorkSource[];
  add: (source: WorkSource) => void;
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const { user } = useAuth();
  const phone = useIsMobile(768);
  const [open, setOpen] = useState(false);
  const [folder, setFolder] = useState("");
  const shouldFocus = useRef(false);
  const content = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const files = useQuery({
    queryKey: [
      "assignment-file-picker",
      user?.id,
      user?.system_role,
      user?.permissions,
      instance.id,
      instance.generation,
      instance.access,
      folder,
    ],
    queryFn: ({ signal }) =>
      readAgentFolder(
        instance.id,
        folder,
        AbortSignal.any([signal, AbortSignal.timeout(20_000)]),
      ),
    enabled: open && !!instance.home_id,
    retry: false,
    gcTime: 0,
  });

  useEffect(() => {
    if (!shouldFocus.current || !files.isSuccess) return;
    shouldFocus.current = false;
    (
      content.current?.querySelector<HTMLElement>("li button:not(:disabled)") ??
      heading.current
    )?.focus({ preventScroll: true });
  }, [files.isSuccess, folder]);

  function changeOpen(value: boolean) {
    setOpen(value);
    if (!value) {
      setFolder("");
      shouldFocus.current = false;
    }
  }

  function changeFolder(path: string) {
    shouldFocus.current = true;
    setFolder(path);
  }

  const entries =
    files.data?.files.filter(
      (file) => file.kind === "directory" || file.kind === "file",
    ) ?? [];
  const trigger = (
    <Button type="button" variant="outline" disabled={!instance.home_id}>
      <Plus aria-hidden />
      {copy.addFile}
    </Button>
  );
  const rows = (
    <div ref={content} className="min-h-0 space-y-2 overflow-y-auto">
      {folder && (
        <Button
          type="button"
          variant="outline"
          onClick={() => changeFolder(folder.split("/").slice(0, -1).join("/"))}
        >
          <ChevronLeft aria-hidden />
          {t.storageSpaces.back}
        </Button>
      )}
      {files.isPending ? (
        <p role="status">{t.common.loading}</p>
      ) : files.isError ? (
        <div className="space-y-2">
          <p role="alert">{copy.filesLoadFailed(instance.name)}</p>
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              shouldFocus.current = true;
              void files.refetch();
            }}
          >
            {copy.retry}
          </Button>
        </div>
      ) : !entries.length ? (
        <p>{copy.emptyFiles(instance.name)}</p>
      ) : (
        <ul className="space-y-2">
          {entries.map((file) => {
            const directory = file.kind === "directory";
            const path = `library/${file.path}`;
            const already = selected.some(
              (source) =>
                source.space_id === instance.home_id && source.path === path,
            );
            return (
              <li key={file.path}>
                <Button
                  type="button"
                  variant="outline"
                  className="h-auto w-full justify-start gap-2 rounded-xl py-2 text-left whitespace-normal"
                  disabled={already || file.accessible === false}
                  onClick={() => {
                    if (directory) {
                      changeFolder(file.path);
                    } else if (instance.home_id) {
                      add({
                        kind: "space_file",
                        space_id: instance.home_id,
                        path,
                      });
                      changeOpen(false);
                    }
                  }}
                >
                  <span className="shrink-0">
                    {directory ? <Folder aria-hidden /> : <File aria-hidden />}
                  </span>
                  <span className="min-w-0 flex-1 wrap-anywhere">
                    {file.name}
                  </span>
                  {directory && (
                    <ChevronRight aria-hidden className="shrink-0" />
                  )}
                  {already && (
                    <span className="text-muted-foreground shrink-0 text-xs">
                      {copy.alreadyAdded}
                    </span>
                  )}
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      {files.data?.truncated && (
        <p className="text-muted-foreground text-sm">
          {t.storageSpaces.truncated}
        </p>
      )}
    </div>
  );
  const title = copy.filesOf(instance.name);
  const focusTitle = (event: Event) => {
    event.preventDefault();
    heading.current?.focus({ preventScroll: true });
  };

  return phone ? (
    <Sheet open={open} onOpenChange={changeOpen}>
      <SheetTrigger asChild>{trigger}</SheetTrigger>
      <SheetContent
        side="bottom"
        className="max-h-[85dvh] overflow-hidden p-4"
        aria-describedby={undefined}
        onOpenAutoFocus={focusTitle}
      >
        <SheetTitle ref={heading} tabIndex={-1} className="pr-12 wrap-anywhere">
          {title}
        </SheetTitle>
        {rows}
      </SheetContent>
    </Sheet>
  ) : (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent
        className="top-1/2 left-1/2 max-h-[80dvh] -translate-x-1/2 -translate-y-1/2 overflow-hidden rounded-2xl"
        aria-describedby={undefined}
        onOpenAutoFocus={focusTitle}
      >
        <DialogTitle
          ref={heading}
          tabIndex={-1}
          className="pr-12 wrap-anywhere"
        >
          {title}
        </DialogTitle>
        {rows}
      </DialogContent>
    </Dialog>
  );
}
