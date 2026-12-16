"use client";

import { CheckIcon, XIcon } from "lucide-react";
import {
  useId,
  useEffect,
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
import {
  loadRecord,
  type Catalogue,
  type Option,
} from "@/core/appearance/installed";
import type { AppearanceRecord } from "@/core/appearance/paint";
import type { ThemeGround } from "@/core/appearance/themes";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function ThemePreview({
  theme,
  version,
  large = false,
}: {
  theme?: AppearanceRecord;
  version: ThemeGround;
  large?: boolean;
}) {
  const surface = theme?.versions[version] ?? theme?.versions.dark;
  const colour = surface?.colours;
  const bar = surface?.bar;
  const pattern = surface?.pattern;
  const shape = theme?.layers.shape;
  const radius = shape === "crisp" ? 2 : shape === "round" ? 14 : 7;
  const kind = theme?.layers.message ?? "";
  const outline = "outline prompt stamp neon double ticket caption"
    .split(" ")
    .includes(kind);
  const bubble = outline
    ? colour?.surface
    : kind === "solid" || kind === "gloss"
      ? colour?.action
      : kind === "note"
        ? colour?.["action-soft"]
        : colour?.bubble;
  return (
    <div
      aria-hidden="true"
      className={cn(
        "flex flex-col overflow-hidden rounded-lg border",
        large ? "h-32" : "h-[84px] [@media(max-height:440px)]:h-16",
      )}
      style={{
        backgroundColor: colour?.page,
        borderColor: colour?.line,
        backgroundImage: pattern
          ? 'url("data:image/svg+xml,' + encodeURIComponent(pattern.svg) + '")'
          : undefined,
        backgroundSize: pattern
          ? pattern.width + "px " + pattern.height + "px"
          : undefined,
        borderRadius: shape === "crisp" ? 2 : 8,
      }}
    >
      <div
        className={cn(
          "flex shrink-0 items-center border-b px-2",
          large ? "h-7" : "h-[18px]",
        )}
        style={{
          backgroundColor: bar?.ground ?? colour?.surface,
          borderColor: colour?.line,
          visibility: theme ? "visible" : "hidden",
        }}
      >
        <span
          className={cn("w-[30%] rounded-full", large ? "h-2" : "h-1.5")}
          style={{ backgroundColor: bar?.text ?? colour?.text }}
        />
      </div>
      <div className="flex flex-1 flex-col justify-between px-2 py-2">
        <span
          className={cn("ml-auto w-[46%] rounded-full", large ? "h-6" : "h-4")}
          style={{
            backgroundColor: bubble,
            borderRadius: radius,
            border: outline ? "1.5px solid " + colour?.action : undefined,
          }}
        />
        <div className="flex items-end justify-between gap-2">
          <div className="grid w-[56%] gap-1 pb-1">
            <span
              className={cn("w-full rounded-full", large ? "h-2" : "h-1.5")}
              style={{ backgroundColor: colour?.text }}
            />
            <span
              className={cn("w-[70%] rounded-full", large ? "h-2" : "h-1.5")}
              style={{ backgroundColor: colour?.["quiet-text"] }}
            />
          </div>
          <span
            className={cn("rounded-full", large ? "h-6 w-[23%]" : "h-3.5 w-9")}
            style={{ borderRadius: radius, backgroundColor: colour?.action }}
          />
        </div>
      </div>
    </div>
  );
}

export function ThemeChooser({
  catalogue,
  missing,
  desired,
  current,
  version,
  choose,
  onClose,
  opener,
}: {
  catalogue: Catalogue;
  missing?: boolean;
  desired?: string | null;
  current: AppearanceRecord | null;
  version: ThemeGround;
  choose: (
    record: AppearanceRecord | null,
    id?: string | null,
    wasMissing?: boolean,
  ) => void;
  onClose: () => void;
  opener: RefObject<HTMLButtonElement | null>;
}) {
  const { t, locale } = useI18n();
  const copy = t.settings.appearance;
  const lang = locale === "zh-CN" ? "zh" : "en";
  const [original] = useState(current);
  const [originalId] = useState(desired);
  const [wasMissing] = useState(missing);
  const [categoryId, setCategoryId] = useState(
    current?.category ?? catalogue.categories[0]!.id,
  );
  const [hasChanged, setHasChanged] = useState(false);
  const [focusCard, setFocusCard] = useState<string | null>(null);
  const categoryControl = useId();
  const category =
    catalogue.categories.find(({ id }) => id === categoryId) ??
    catalogue.categories[0]!;
  const [failure, fail] = useState("");
  const [records, store] = useState(
    () => new Map(current ? [[current.id, current]] : []),
  );
  const cached = useRef(records);
  const pending = useRef(new Map<string, Promise<AppearanceRecord | null>>());
  const turn = useRef(0);
  function obtain(id: string) {
    const loaded = cached.current.get(id);
    if (loaded) return Promise.resolve(loaded);
    const queue = pending.current;
    const existing = queue.get(id);
    if (existing) return existing;
    const request = loadRecord(id)
      .catch(() => null)
      .then((record) => {
        queue.delete(id);
        if (record) {
          cached.current = new Map(cached.current).set(id, record);
          store(cached.current);
        }
        return record;
      });
    queue.set(id, request);
    return request;
  }
  useEffect(() => {
    for (const option of category.themes) void obtain(option.id);
  }, [category]);
  useLayoutEffect(
    () => () => {
      turn.current++;
    },
    [category],
  );
  async function apply(option: Option) {
    const attempt = ++turn.current;
    fail("");
    if (option.id === current?.id) {
      if (missing) choose(current);
      return;
    }
    const record = records.get(option.id) ?? (await obtain(option.id));
    if (attempt !== turn.current) return;
    if (!record) {
      fail(copy.loadFailed(option.name[lang]));
      return;
    }
    setFocusCard(null);
    setHasChanged(originalId !== undefined);
    choose(record);
  }
  const selected = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  function focusSelected() {
    (selected.current ?? listRef.current?.querySelector("button"))?.focus({
      preventScroll: true,
    });
    selected.current?.scrollIntoView({ block: "nearest" });
  }

  useLayoutEffect(() => {
    if (
      !focusCard ||
      focusCard !== current?.id ||
      categoryId !== current?.category
    )
      return;
    (selected.current ?? listRef.current?.querySelector("button"))?.focus({
      preventScroll: true,
    });
    selected.current?.scrollIntoView({ block: "nearest" });
  }, [focusCard, categoryId, current?.id, current?.category]);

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
            value={category.id}
            onChange={(event) => {
              setFocusCard(null);
              fail("");
              setCategoryId(event.target.value);
              if (listRef.current) listRef.current.scrollTop = 0;
            }}
          >
            {catalogue.categories.map(({ id, name, themes }) => {
              const count = themes.length;
              return count ? (
                <option key={id} value={id}>
                  {copy.categoryCount(name[lang], count)}
                </option>
              ) : null;
            })}
          </select>
        </div>
        <ul
          ref={listRef}
          aria-label={copy.themesIn(category.name[lang])}
          className="grid min-h-0 flex-1 auto-rows-max grid-cols-2 content-start gap-2.5 overflow-y-auto overscroll-contain px-4 py-3 md:grid-cols-3"
        >
          {category.themes.map((theme) => {
            const active = theme.id === current?.id;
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
                    active && "border-primary",
                  )}
                  onClick={(event) => {
                    event.currentTarget.focus({ preventScroll: true });
                    void apply(theme);
                  }}
                >
                  <ThemePreview
                    theme={active && current ? current : records.get(theme.id)}
                    version={version}
                  />
                  <span className="flex items-center justify-between gap-1 px-1">
                    <bdi className="min-w-0 text-sm font-semibold [overflow-wrap:anywhere]">
                      {theme.name[lang]}
                    </bdi>
                    {active && (
                      <CheckIcon
                        aria-hidden="true"
                        className="text-primary size-4 shrink-0"
                      />
                    )}
                  </span>
                  {!theme.versions.includes("light") && (
                    <span className="text-muted-foreground px-1 text-xs">
                      {copy.darkOnly}
                    </span>
                  )}
                  {theme.id === catalogue.default && (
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
            {failure ||
              (hasChanged
                ? copy.usingChanged(
                    current?.name[lang] ?? copy.standard,
                    original?.name[lang] ?? copy.standard,
                  )
                : copy.using(current?.name[lang] ?? copy.standard))}
          </p>
          {hasChanged && (
            <Button
              variant="outline"
              className="max-md:flex-1"
              onClick={() => {
                turn.current++;
                fail("");
                choose(original, originalId, wasMissing);
                setCategoryId(
                  original?.category ?? catalogue.categories[0]!.id,
                );
                setHasChanged(false);
                setFocusCard(original?.id ?? null);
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
