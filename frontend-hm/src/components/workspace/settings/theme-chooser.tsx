"use client";

import { CheckIcon, XIcon } from "lucide-react";
import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import type {
  NamedTheme,
  ThemeCatalogue,
  ThemeGround,
} from "@/core/appearance/themes";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function ThemePreview({
  theme,
  version,
  large = false,
}: {
  theme: NamedTheme;
  version: ThemeGround;
  large?: boolean;
}) {
  const colour = theme.versions[version].colours;
  return (
    <div
      aria-hidden="true"
      className={cn(
        "flex flex-col overflow-hidden rounded-lg border",
        large ? "h-32" : "h-[84px] [@media(max-height:440px)]:h-16",
      )}
      style={{ backgroundColor: colour.page, borderColor: colour.line }}
    >
      <div
        className={cn(
          "flex shrink-0 items-center border-b px-2",
          large ? "h-7" : "h-[18px]",
        )}
        style={{ backgroundColor: colour.surface, borderColor: colour.line }}
      >
        <span
          className={cn("w-[30%] rounded-full", large ? "h-2" : "h-1.5")}
          style={{ backgroundColor: colour.text }}
        />
      </div>
      <div className="flex flex-1 flex-col justify-between px-2 py-2">
        <span
          className={cn("ml-auto w-[46%] rounded-full", large ? "h-6" : "h-4")}
          style={{ backgroundColor: colour.bubble }}
        />
        <div className="flex items-end justify-between gap-2">
          <div className="grid w-[56%] gap-1 pb-1">
            <span
              className={cn("w-full rounded-full", large ? "h-2" : "h-1.5")}
              style={{ backgroundColor: colour.text }}
            />
            <span
              className={cn("w-[70%] rounded-full", large ? "h-2" : "h-1.5")}
              style={{ backgroundColor: colour["quiet-text"] }}
            />
          </div>
          <span
            className={cn("rounded-full", large ? "h-6 w-[23%]" : "h-3.5 w-9")}
            style={{ backgroundColor: colour.action }}
          />
        </div>
      </div>
    </div>
  );
}

export function ThemeChooser({
  catalogue,
  current,
  version,
  choose,
  onClose,
  opener,
}: {
  catalogue: ThemeCatalogue;
  current: NamedTheme;
  version: ThemeGround;
  choose: (id: string) => void;
  onClose: () => void;
  opener: RefObject<HTMLButtonElement | null>;
}) {
  const { t, locale } = useI18n();
  const copy = t.settings.appearance;
  const [original] = useState(current);
  const [categoryId, setCategoryId] = useState(current.category);
  const [hasChanged, setHasChanged] = useState(false);
  const [focusCard, setFocusCard] = useState<string | null>(null);
  const categoryControl = useId();
  const category = catalogue.categories.find(({ id }) => id === categoryId)!;
  const selected = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  function focusSelected() {
    selected.current?.focus({ preventScroll: true });
    selected.current?.scrollIntoView({ block: "nearest" });
  }

  useLayoutEffect(() => {
    if (
      !focusCard ||
      focusCard !== current.id ||
      categoryId !== current.category
    )
      return;
    selected.current?.focus({ preventScroll: true });
    selected.current?.scrollIntoView({ block: "nearest" });
  }, [focusCard, categoryId, current.id, current.category]);

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        data-theme-settings=""
        returnFocus={opener}
        showCloseButton={false}
        aria-describedby={undefined}
        className="!flex h-[min(640px,calc(100dvh-24px-var(--notice-space,0px)))] flex-col !gap-0 !overflow-hidden !p-0 ![scrollbar-gutter:auto] md:max-w-[640px]"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          focusSelected();
        }}
      >
        <DialogHeader className="!static !m-0 flex-row items-center justify-between gap-3 border-b px-4 !py-2.5 md:!py-2">
          <DialogTitle>{copy.chooseTheme}</DialogTitle>
          <DialogClose asChild>
            <Button aria-label={t.common.close} variant="ghost" size="icon">
              <XIcon aria-hidden="true" />
            </Button>
          </DialogClose>
        </DialogHeader>
        <div className="flex items-center gap-3 border-b px-4 py-2.5">
          <label
            htmlFor={categoryControl}
            className="shrink-0 text-sm font-semibold"
          >
            {copy.category}
          </label>
          <select
            data-theme-part="field"
            id={categoryControl}
            className="control-target border-control bg-surface min-w-0 flex-1 rounded-lg border px-2 text-sm"
            value={categoryId}
            onChange={(event) => {
              setFocusCard(null);
              setCategoryId(event.target.value);
              if (listRef.current) listRef.current.scrollTop = 0;
            }}
          >
            {catalogue.categories.map(({ id, name }) => {
              const count = catalogue.themes.filter(
                ({ category }) => category === id,
              ).length;
              return count ? (
                <option key={id} value={id}>
                  {copy.categoryCount(name[locale], count)}
                </option>
              ) : null;
            })}
          </select>
        </div>
        <ul
          ref={listRef}
          aria-label={copy.themesIn(category.name[locale])}
          className="grid min-h-0 flex-1 auto-rows-max grid-cols-2 content-start gap-2.5 overflow-y-auto overscroll-contain px-4 py-3 md:grid-cols-3"
        >
          {catalogue.themes
            .filter((theme) => theme.category === categoryId)
            .map((theme) => {
              const active = theme.id === current.id;
              return (
                <li key={theme.id} className="min-w-0">
                  <button
                    data-theme-part="card"
                    ref={active ? selected : undefined}
                    type="button"
                    aria-pressed={active}
                    className={cn(
                      "control-target grid h-full w-full min-w-0 content-start gap-1.5 rounded-xl border p-1.5 pb-2.5 text-left",
                      "hover:border-primary focus-visible:outline-primary",
                      active && "border-primary ring-primary ring-2",
                    )}
                    onClick={(event) => {
                      event.currentTarget.focus({ preventScroll: true });
                      if (active) return;
                      setFocusCard(null);
                      setHasChanged(true);
                      choose(theme.id);
                    }}
                  >
                    <ThemePreview theme={theme} version={version} />
                    <span className="flex items-center justify-between gap-1 px-1">
                      <bdi className="min-w-0 text-sm font-semibold [overflow-wrap:anywhere]">
                        {theme.name[locale]}
                      </bdi>
                      {active && (
                        <CheckIcon
                          aria-hidden="true"
                          className="text-primary size-4 shrink-0"
                        />
                      )}
                    </span>
                    {theme.default && (
                      <span className="text-muted-foreground px-1 text-xs">
                        {copy.theDefault}
                      </span>
                    )}
                  </button>
                </li>
              );
            })}
        </ul>
        <DialogFooter className="!static !m-0 shrink-0 items-center border-t px-4 !py-3">
          <p
            role="status"
            className="text-muted-foreground mr-auto text-sm [overflow-wrap:anywhere] max-md:w-full"
          >
            {hasChanged
              ? copy.usingChanged(current.name[locale], original.name[locale])
              : copy.using(current.name[locale])}
          </p>
          {hasChanged && (
            <Button
              variant="outline"
              className="max-md:flex-1"
              onClick={() => {
                choose(original.id);
                setCategoryId(original.category);
                setHasChanged(false);
                setFocusCard(original.id);
              }}
            >
              {copy.undo}
            </Button>
          )}
          <Button
            onClick={onClose}
            className={hasChanged ? "max-md:flex-1" : "max-md:w-full"}
          >
            {copy.done}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
