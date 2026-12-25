"use client";
import {
  CalendarDays,
  ChartColumn,
  ClipboardCheck,
  Code,
  ContactRound,
  CreditCard,
  FileText,
  Folder,
  Mail,
  Megaphone,
  MessageCircle,
  Palette,
  PanelsTopLeft,
  Phone,
  Plug,
  ShoppingCart,
  Table2,
} from "lucide-react";
import Image from "next/image";
import {
  Fragment,
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
  type RefObject,
} from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { ConfirmButton } from "@/components/workspace/confirm-button";
import { useConnectionCopy } from "@/core/connections/hooks";
import {
  choiceName,
  entryText,
  fillEntry,
  valueIn,
} from "@/core/connections/presentation";
import type {
  Scope,
  ServiceChoice,
  ServiceMark,
  ServiceView,
} from "@/core/connections/types";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

import { ServiceChoiceFields } from "./service-choice";

export const SERVICE_GLYPHS = {
  mail: Mail,
  calendar: CalendarDays,
  contacts: ContactRound,
  document: FileText,
  checklist: ClipboardCheck,
  board: PanelsTopLeft,
  palette: Palette,
  card: CreditCard,
  megaphone: Megaphone,
  chat: MessageCircle,
  folder: Folder,
  table: Table2,
  chart: ChartColumn,
  phone: Phone,
  cart: ShoppingCart,
  code: Code,
};

export function ServiceTile({
  name,
  picture,
  glyph,
  letter,
  large = false,
}: ServiceMark & {
  name: string;
  /** The server's first letter, used in place of one taken from `name`. */
  letter?: string;
  large?: boolean;
}) {
  const { locale } = useI18n();
  const [failed, setFailed] = useState<string | null>(null);
  const hasImage = picture && failed !== picture;
  const Icon = valueIn(SERVICE_GLYPHS, glyph);
  const first =
    letter ??
    new Intl.Segmenter(locale).segment(name.trim())[Symbol.iterator]().next()
      .value?.segment ??
    "";
  const size = large ? 32 : 20;
  return (
    <span
      data-theme-part="tile"
      aria-hidden="true"
      className={cn(
        "outline-border grid shrink-0 place-items-center rounded-lg bg-white font-semibold text-neutral-600 outline",
        large ? "size-12" : "size-9",
      )}
    >
      {hasImage ? (
        <Image
          src={picture}
          width={size}
          height={size}
          alt=""
          unoptimized
          onError={() => setFailed(picture)}
          className="object-contain"
        />
      ) : Icon ? (
        <Icon size={size} />
      ) : /^[\p{L}\p{N}]/u.test(first) ? (
        first.toLocaleUpperCase(locale)
      ) : (
        <Plug size={size} />
      )}
    </span>
  );
}

/**
 * A button that waits without losing the focus, as a disabled one does. The
 * act behind it takes no second press.
 */
export function WaitingButton({
  busy,
  className,
  onPress,
  ...props
}: Omit<ComponentProps<typeof Button>, "onClick"> & {
  busy: boolean;
  onPress: () => void;
}) {
  return (
    <Button
      {...props}
      className={cn(className, busy && "cursor-default opacity-50")}
      aria-disabled={busy || undefined}
      onClick={(event) => {
        // WebKit leaves the focus elsewhere when a button is pressed.
        event.currentTarget.focus({ preventScroll: true });
        if (!busy) onPress();
      }}
    />
  );
}

/**
 * What is said where a card is of no use, after what its button was refused.
 * It takes the focus that button had.
 */
export function InPlaceOfCard({
  pressed,
  error,
  sentence,
}: {
  pressed: RefObject<boolean>;
  error: string;
  sentence?: string;
}) {
  // The card has read this one out already. It only stays to be seen.
  const [told] = useState(error);
  const refused = error !== sentence && error;
  const place = {
    tabIndex: -1,
    ref: (element: HTMLElement | null) => {
      if (!element || !pressed.current) return;
      pressed.current = false;
      if (document.activeElement === document.body) element.focus();
    },
  };
  return (
    <>
      {refused && (
        <p
          role={refused === told ? undefined : "alert"}
          {...(!sentence && place)}
        >
          {refused}
        </p>
      )}
      {sentence && <p {...place}>{sentence}</p>}
    </>
  );
}

export function ActionDialog({
  title,
  confirm,
  onConfirm,
  onClose,
  busy,
  children,
  disabled = false,
  destructive = false,
  pending,
  returnFocus,
  topOnPhone = false,
  atTitle = false,
  cancelBelow = false,
  narrow = false,
  view,
}: {
  title: string;
  confirm: string;
  /** A long form: a phone opens it at the top, the focus on the title. */
  topOnPhone?: boolean;
  /** The same on every screen. */
  atTitle?: boolean;
  /**
   * "Cancel" at the bottom of the window, where a phone has the button that
   * opened it, and a `ConfirmButton`: a double press confirms nothing.
   */
  cancelBelow?: boolean;
  /**
   * The width and the gaps of Details of a person, over which it opens. A
   * button that only closes is as wide as the others there.
   */
  narrow?: boolean;
  /** What the window holds. With other contents it starts at the title again. */
  view?: string;
  /** What the button says while it works, where that is not "Loading…". */
  pending?: string;
  /** Without it there is nothing to confirm: the one button closes the window. */
  onConfirm?: () => void;
  onClose: () => void;
  busy: boolean;
  children: ReactNode;
  disabled?: boolean;
  destructive?: boolean;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const { t } = useI18n();
  const formId = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const [textNeedsTabStop, setTextNeedsTabStop] = useState(false);
  // A title that takes much of the screen leaves the form no room of its own.
  // The whole window then scrolls, and nothing stays on top of the fields.
  // Decided as the window opens: a change under somebody who types moves the
  // field out of sight.
  const [longTitle, setLongTitle] = useState(false);
  const formRef = useCallback((form: HTMLFormElement | null) => {
    const contents = form?.firstElementChild;
    if (!form || !contents) return;
    const header = form.previousElementSibling as HTMLElement | null;
    setLongTitle((header?.offsetHeight ?? 0) > window.innerHeight / 3);

    const measure = () => {
      setTextNeedsTabStop(
        form.scrollHeight > form.clientHeight &&
          !form.querySelector(":any-link, :enabled, [tabindex='0']"),
      );
    };
    const observer = new ResizeObserver(measure);
    observer.observe(form);
    observer.observe(contents);
    return () => observer.disconnect();
  }, []);
  const seen = useRef(view);
  useEffect(() => {
    if (seen.current !== view) titleRef.current?.focus();
    seen.current = view;
  }, [view]);
  // A button that works cannot hold the focus. A refusal gives it back.
  const confirmRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!busy) return;
    return () => {
      if (document.activeElement === document.body)
        // eslint-disable-next-line react-hooks/exhaustive-deps -- the button as it is by then
        confirmRef.current?.focus({ preventScroll: true });
    };
  }, [busy]);

  const Confirm = cancelBelow ? ConfirmButton : Button;
  const cancelRef = useRef<HTMLButtonElement>(null);
  const cancel = (
    <Button
      key="cancel"
      ref={cancelRef}
      type="button"
      variant="outline"
      disabled={busy}
      onClick={onClose}
    >
      {t.common.cancel}
    </Button>
  );
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !busy) onClose();
      }}
    >
      <DialogContent
        className={cn(
          !longTitle &&
            "connection-action-dialog grid-rows-[auto_minmax(0,1fr)_auto]",
          narrow && "md:max-w-[440px]",
        )}
        aria-describedby={undefined}
        returnFocus={returnFocus}
        onOpenAutoFocus={(event) => {
          if (cancelBelow) {
            event.preventDefault();
            // A window that is there to be typed in begins in its field.
            (
              document
                .getElementById(formId)
                ?.querySelector<HTMLElement>("[data-first]") ??
              cancelRef.current
            )?.focus({ preventScroll: true });
            return;
          }
          if (
            !atTitle &&
            !(topOnPhone && window.matchMedia("(width < 768px)").matches)
          )
            return;
          event.preventDefault();
          titleRef.current?.focus({ preventScroll: true });
        }}
      >
        <DialogHeader className={longTitle ? "static!" : undefined}>
          <DialogTitle
            ref={titleRef}
            tabIndex={-1}
            className="[overflow-wrap:anywhere] focus:outline-none"
          >
            {title}
          </DialogTitle>
        </DialogHeader>
        <form
          key={view}
          id={formId}
          ref={formRef}
          aria-label={title}
          tabIndex={textNeedsTabStop ? 0 : undefined}
          className="-m-1 min-w-0 scroll-py-1 overflow-y-auto overscroll-contain p-1"
          onFocus={({ currentTarget, target }) => {
            if (target === currentTarget) return;
            // Scroll past the edge so a tabbed-to field and its outline fit.
            requestAnimationFrame(() => {
              if (target.ownerDocument.activeElement === target) {
                target.scrollIntoView({ block: "nearest", inline: "nearest" });
              }
            });
          }}
          onSubmit={(e) => {
            e.preventDefault();
            if (!busy && !disabled) onConfirm?.();
          }}
        >
          <div className="space-y-4">{children}</div>
        </form>
        <DialogFooter
          className={cn(
            narrow && "gap-3",
            "[&>button]:h-auto [&>button]:max-w-full [&>button]:whitespace-normal",
            longTitle && "static!",
            // The sides do not grow with large text, or a long word sticks out.
            cancelBelow && "flex-col flex-nowrap [&>button]:px-[16px]",
          )}
        >
          {onConfirm ? (
            <>
              {!cancelBelow && cancel}
              <Confirm
                ref={confirmRef}
                type="submit"
                form={formId}
                disabled={busy || disabled}
                variant={destructive ? "destructive" : "default"}
              >
                {busy ? (pending ?? t.common.loading) : confirm}
              </Confirm>
              {cancelBelow && cancel}
            </>
          ) : (
            <Button
              type="button"
              variant={narrow ? "outline" : "default"}
              className={cn("w-full", !narrow && "md:w-auto")}
              disabled={busy}
              onClick={onClose}
            >
              {confirm}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
export function ServiceLimit({
  row,
  scope,
}: {
  row: ServiceView;
  scope: Scope;
}) {
  const { copy, t, language } = useConnectionCopy(row.name);
  if (!row.limited[scope]) return null;
  const text =
    entryText(row.limit_notes?.[scope], language) ?? copy.limit[scope];
  return (
    <p className="[overflow-wrap:anywhere]">
      {fillEntry(text, { service: row.name, product: t.pages.appName })}
    </p>
  );
}

/** Takes the focus as it appears, so that it has been in view. */
export function ChangedMeanwhile({ text }: { text: string }) {
  const said = useRef<HTMLParagraphElement>(null);
  useEffect(() => said.current?.focus(), []);
  return (
    <p ref={said} role="alert" tabIndex={-1} className="font-medium">
      {text}
    </p>
  );
}

export function NotTested() {
  const { copy } = useConnectionCopy();
  return (
    <Badge variant="outline" className="w-fit max-w-full whitespace-normal">
      {copy.services.unverified}
    </Badge>
  );
}

/** What is asked with a first connection of the company's. */
export interface FirstChoice {
  value: ServiceChoice;
  onChange: (value: ServiceChoice) => void;
}

/**
 * Who can use the company's account, and for what. Without `first` nothing is
 * asked: a connection that is there keeps its choice, and it says which.
 */
export function CompanyTerms({
  row,
  approvals,
  first,
  also,
}: {
  row: ServiceView;
  approvals: boolean;
  first?: FirstChoice;
  /** What else confirming does. */
  also?: string;
}) {
  const { copy, fmt, language, t } = useConnectionCopy(row.name);
  const words = row.choices;
  const values = { service: row.name, product: t.pages.appName };
  const named = (choice: ServiceChoice | null | undefined) =>
    choiceName(words, choice, language, values);
  const stays = named(row.company?.choice);
  const vendor = row.shared?.vendor ?? row.name;
  const asked = approvals && !!row.approvals_address;
  return (
    <>
      <p>{fmt(copy.company.warnEveryone)}</p>
      {/* Second, so that it is read before the button is in reach. */}
      {also && <p>{also}</p>}
      <p>{asked ? copy.answers.companyActs : copy.company.warnAgents}</p>
      {first && words ? (
        <div className="space-y-2">
          <ServiceChoiceFields
            service={row.name}
            question={copy.company.choice.connecting}
            words={words}
            {...first}
          />
          <p className="text-muted-foreground text-[0.8125rem] leading-5 [overflow-wrap:anywhere]">
            {[
              fillEntry(entryText(words.note, language) ?? "", values),
              fmt(copy.company.choice.later, {
                choice: named("without") ?? "",
              }),
            ]
              .filter(Boolean)
              .join(language === "zh" ? "" : " ")}
          </p>
        </div>
      ) : (
        stays && <p>{fmt(copy.company.choice.stays, { choice: stays })}</p>
      )}
      {asked && <p>{fmt(copy.answers.approvalsCompany, { vendor })}</p>}
    </>
  );
}

export function CompanyWarning({
  row,
  first,
  busy,
  error,
  onConfirm,
  onClose,
  approvals = false,
  introduces = false,
  returnFocus,
  notice,
  also,
  untested = false,
}: {
  row: ServiceView;
  first?: FirstChoice;
  /** Said before everything else. */
  notice?: ReactNode;
  /** What else confirming does. */
  also?: string;
  /** Say that nobody has tried this service. */
  untested?: boolean;
  /** Say first what the service does. */
  introduces?: boolean;
  returnFocus?: RefObject<HTMLElement | null>;
  busy: boolean;
  error: string;
  onConfirm: () => void;
  onClose: () => void;
  /** Say that the vendor may ask for approval, where the pack says it keeps approvals. */
  approvals?: boolean;
}) {
  const { copy, fmt, language } = useConnectionCopy(row.name);
  return (
    <ActionDialog
      title={fmt(copy.company.warnTitle)}
      confirm={fmt(copy.company.continue)}
      onConfirm={onConfirm}
      onClose={onClose}
      busy={busy}
      returnFocus={returnFocus}
      // There is something to read before the choice.
      atTitle={!!first}
    >
      {notice}
      {introduces && <p>{entryText(row.description, language)}</p>}
      {untested && <NotTested />}
      <CompanyTerms row={row} approvals={approvals} first={first} also={also} />
      <p>{copy.company.warnAccount}</p>
      <ServiceLimit row={row} scope="company" />
      {error && <p role="alert">{error}</p>}
    </ActionDialog>
  );
}
