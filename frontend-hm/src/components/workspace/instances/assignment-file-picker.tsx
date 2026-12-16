"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ChevronLeft,
  ChevronRight,
  File,
  Folder,
  Paperclip,
  Plus,
} from "lucide-react";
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
import { assignmentResponses } from "@/core/i18n/locales/assignment-responses";
import { useIsMobile } from "@/hooks/use-mobile";

export function AssignmentFilePicker({
  instance,
  selected,
  add,
  device,
}: {
  instance: SynthDetail;
  selected: readonly WorkSource[];
  add: (source: WorkSource) => void;
  device?: {
    reason: React.ReactNode;
    choose: (file: File) => void;
    trigger: React.RefObject<HTMLButtonElement | null>;
  };
}) {
  const { t, locale } = useI18n();
  const copy = assignmentPagesTranslations(locale);
  const { user } = useAuth();
  const phone = useIsMobile(768);
  const [open, setOpen] = useState(false);
  const answer = assignmentResponses(locale);
  const [library, setLibrary] = useState(false);
  const options = !!device && !library;
  const libraryButton = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const returning = useRef(false);
  useEffect(() => {
    if (options && returning.current) {
      returning.current = false;
      libraryButton.current?.focus();
    }
  }, [options]);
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
    enabled: open && !options && !!instance.home_id,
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
      setLibrary(false);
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
    <Button
      ref={device?.trigger}
      type="button"
      variant="outline"
      disabled={!instance.home_id}
    >
      {device ? <Paperclip aria-hidden /> : <Plus aria-hidden />}
      {copy.addFile}
    </Button>
  );
  const rows =
    options && device ? (
      <div className="min-h-0 overflow-y-auto border-t text-sm">
        <button
          type="button"
          className="control-target hover:bg-muted aria-disabled:text-muted-foreground flex w-full items-center gap-3 rounded-lg px-2 py-3 text-left wrap-anywhere"
          aria-disabled={!!device.reason}
          onClick={() => {
            if (!device.reason && input.current) {
              input.current.oncancel = () => changeOpen(false);
              input.current.click();
            }
          }}
        >
          <Paperclip className="size-5 shrink-0" aria-hidden />
          <span className="min-w-0">
            <span className="block font-medium">
              {phone ? answer.phone : answer.computer}
            </span>
            <span className="text-muted-foreground block text-xs leading-5">
              {device.reason ??
                (instance.sharing === "shared"
                  ? answer.saveShared
                  : answer.saveHere)}
            </span>
          </span>
        </button>
        <input
          type="file"
          hidden
          ref={input}
          onChange={(event) => {
            const file = event.currentTarget.files?.[0];
            event.currentTarget.value = "";
            changeOpen(false);
            if (file) device.choose(file);
          }}
        />
        <button
          type="button"
          className="control-target hover:bg-muted flex w-full items-center gap-3 rounded-lg px-2 py-3 text-left font-medium wrap-anywhere"
          ref={libraryButton}
          onClick={() => {
            setLibrary(true);
            heading.current?.focus();
          }}
        >
          <Folder className="size-5 shrink-0" aria-hidden />
          {answer.library(instance.name)}
        </button>
      </div>
    ) : (
      <div ref={content} className="min-h-0 space-y-2 overflow-y-auto">
        {folder && (
          <Button
            type="button"
            variant="outline"
            onClick={() =>
              changeFolder(folder.split("/").slice(0, -1).join("/"))
            }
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
                    data-theme-part="card"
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
                      {directory ? (
                        <Folder aria-hidden />
                      ) : (
                        <File aria-hidden />
                      )}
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
  const title = options ? copy.addFile : copy.filesOf(instance.name);
  const Heading = phone ? SheetTitle : DialogTitle;
  const header = (
    <div className="col-start-1 row-start-1 flex min-w-0 items-center gap-2 pr-12">
      {device && library && (
        <Button
          type="button"
          variant="ghost"
          aria-label={answer.back}
          onClick={() => {
            returning.current = true;
            setLibrary(false);
            setFolder("");
            shouldFocus.current = false;
          }}
        >
          <ChevronLeft aria-hidden />
        </Button>
      )}
      <Heading ref={heading} tabIndex={-1} className="min-w-0 wrap-anywhere">
        {title}
      </Heading>
    </div>
  );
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
        {header}
        {rows}
      </SheetContent>
    </Sheet>
  ) : (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent
        className="max-h-[80dvh] overflow-hidden md:p-4"
        aria-describedby={undefined}
        onOpenAutoFocus={focusTitle}
      >
        {header}
        {rows}
      </DialogContent>
    </Dialog>
  );
}
