"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { StatusBlock } from "@/components/ui/status-block";
import { WaitingButton } from "@/components/workspace/connections/parts";
import { ProviderSupportLink } from "@/components/workspace/instances/execution-notice";
import { useAuth } from "@/core/auth/AuthProvider";
import { useSeats } from "@/core/features";
import { useAccounts } from "@/core/people/account-hooks";
import {
  type Account,
  type Accounts,
  firstName,
  fullName,
  inOrder,
} from "@/core/people/accounts";
import type { MadeLink } from "@/core/people/links";

import { AddPersonSection } from "../add-person-section";
import {
  backFromChatApp,
  closeSettingsLayers,
  LINK_PAGE,
  openChatApp,
  openLinkPage,
} from "../settings-dialog-store";

import { AddPage } from "./add-page";
import { TIGHT, usePeopleCopy } from "./copy";
import { DeletedPeople } from "./deleted-people";
import { LinkMessage, MessagePage } from "./message-page";
import { needsNoQuestion, NewLinkQuestion } from "./new-link";
import { PersonDetails } from "./person-details";
import { PersonRow } from "./person-row";

/** Rows from which a search field pays off. */
const MANY = 20;

type PageProps = {
  /** "add", "message" or `LINK_PAGE` while Settings shows that page instead. */
  page?: string;
  title: RefObject<HTMLHeadingElement | null>;
  focusSection: (section: "account") => void;
  /** The title of a page that Settings has none for. */
  onTitle?: (title?: string) => void;
};

/** Whether the message for a new person leads anywhere now. */
const offersMessage = ({ begin, seats }: Accounts) =>
  begin.company !== null && (!seats || seats.state === "free");

/** The People section of Settings, one row for each account. */
export function PeoplePage(props: PageProps) {
  const { user } = useAuth();
  if (user?.system_role !== "admin") return null;
  return <Page key={user.id} {...props} />;
}

/**
 * The link that was just made, only while its page is shown. A new one opens
 * that page once the windows above the list have closed. One of a row can come
 * late: it waits while somebody new is being typed in, and after their link.
 */
function useMadeLink(page: string | undefined, busy: boolean, barred: boolean) {
  const [links, setLinks] = useState<MadeLink[]>([]);
  const [opened, setOpened] = useState(false);
  const link = links[0] ?? null;
  if (link && barred) setLinks([]);
  else if (opened && page !== LINK_PAGE) {
    setLinks(links.slice(1));
    setOpened(false);
  } else if (link && !opened && page === LINK_PAGE) setOpened(true);
  const waits =
    link !== null &&
    !opened &&
    !busy &&
    (page !== "add" || link.kind === "first");
  useEffect(() => {
    if (waits) closeSettingsLayers(openLinkPage);
  }, [waits]);
  useEffect(() => {
    // A browser can keep the page as it is, and show it to somebody later.
    const drop = () => setLinks([]);
    window.addEventListener("pagehide", drop);
    return () => window.removeEventListener("pagehide", drop);
  }, []);
  const add = (made: MadeLink) => setLinks((before) => [made, ...before]);
  return [link, add] as const;
}

function Page({ page, title, focusSection, onTitle }: PageProps) {
  const accounts = useAccounts();
  const { copy } = usePeopleCopy();
  const { data, barred } = accounts;
  const [link, showLink] = useMadeLink(page, accounts.busy, barred);
  /** Whose Details the list opens with, and whose row was used last. */
  const [detailsOf, setDetailsOf] = useState<string | null>(null);
  const lookedAt = useRef("");
  if (page === LINK_PAGE && detailsOf) setDetailsOf(null);
  const linkOf = page === LINK_PAGE && link?.person.id;
  useEffect(() => {
    // Whose row has the focus when the page is left.
    if (linkOf) lookedAt.current = linkOf;
  }, [linkOf]);
  const pageButtons = useRef<Record<string, HTMLButtonElement | null>>({});
  const shown = useRef(page);
  useEffect(() => {
    if (shown.current && !page)
      (pageButtons.current[shown.current] ?? title.current)?.focus({
        preventScroll: true,
      });
    shown.current = page;
  }, [page, title]);
  const adds = page === "add" && data?.links === true;
  const heading =
    page === LINK_PAGE && link
      ? copy.message.titleFor(firstName(link.person))
      : adds
        ? copy.add.title
        : undefined;
  useEffect(() => {
    onTitle?.(heading);
    return () => onTitle?.(undefined);
  }, [heading, onTitle]);
  // Its address can be opened where nobody gets in that way, and the entry of
  // a link stays in the history when the link is gone.
  const astray =
    page === LINK_PAGE
      ? !link
      : !!data &&
        ((page === "message" && !offersMessage(data)) ||
          (adds && !data.begin.password));
  useEffect(() => {
    if (astray) backFromChatApp();
  }, [astray]);
  if (barred || astray) return null;
  if (page === LINK_PAGE && link) return <LinkMessage link={link} />;
  if (page === "add" && data)
    return data.links ? (
      <AddPage
        data={data}
        acts={accounts}
        onMade={showLink}
        onDetails={(id) => {
          setDetailsOf(id);
          backFromChatApp();
        }}
      />
    ) : (
      <div>
        <AddPersonSection titled />
      </div>
    );
  if (page === "message" && data?.begin.company)
    return <MessagePage signIn={data.begin.company.name} />;
  return (
    <div className="space-y-4 text-sm">
      <Reading accounts={accounts} title={title} />
      {data && !page && (
        <List
          data={data}
          acts={accounts}
          title={title}
          pageButtons={pageButtons}
          focusSection={focusSection}
          detailsOf={detailsOf}
          setDetailsOf={setDetailsOf}
          lookedAt={lookedAt}
          onLink={showLink}
        />
      )}
    </div>
  );
}

/** That the list is being read, or could not be. */
function Reading({
  accounts: { data, isError, isPending, refetch },
  title,
}: {
  accounts: ReturnType<typeof useAccounts>;
} & Pick<PageProps, "title">) {
  const { copy, t } = usePeopleCopy();
  const [trying, setTrying] = useState(false);
  const [again, setAgain] = useState(false);
  const retry = useRef<HTMLButtonElement>(null);
  // The error can be told a moment after the promise of it.
  const failed = isError || trying || (again && isPending);
  if (again && !failed) setAgain(false);
  if (!failed)
    return isPending && !data ? <p role="status">{t.common.loading}</p> : null;
  return (
    <StatusBlock
      kind="incomplete"
      className={TIGHT}
      role="alert"
      title={again ? copy.stillFailed : copy.failed}
      action={
        <WaitingButton
          ref={retry}
          variant="outline"
          busy={trying}
          onPress={() => {
            setTrying(true);
            void refetch().then(({ isError: once }) => {
              // The button goes with the sentence, and would take the focus along.
              if (!once && document.activeElement === retry.current)
                title.current?.focus({ preventScroll: true });
              setAgain(once);
              setTrying(false);
            });
          }}
        >
          {copy.retry}
        </WaitingButton>
      }
    />
  );
}

type PageButtons = RefObject<Record<string, HTMLButtonElement | null>>;

/** How many there are, and how somebody new gets an account. */
function Top({
  data,
  pageButtons,
}: {
  data: Accounts;
  pageButtons: PageButtons;
}) {
  const { seats, begin, people } = data;
  const { copy, t, provider, providerName, supportURL } = usePeopleCopy();
  if (seats && seats.state !== "free")
    return (
      <div className="space-y-2">
        {seats.state === "over" && (
          <p>
            {seats.allowed === 1
              ? copy.overOne(seats.in_use)
              : t.settings.account.seats(seats.in_use, seats.allowed)}
          </p>
        )}
        <p>
          {begin.password
            ? copy.full(seats.allowed, provider)
            : copy.fullCompany(seats.allowed, provider)}
        </p>
        <ProviderSupportLink provider={providerName} supportURL={supportURL} />
      </div>
    );
  return (
    <div className="space-y-3">
      <div className="flex min-h-9 flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <p className="text-muted-foreground">
          {seats
            ? copy.seats(seats.in_use, seats.allowed)
            : copy.people(people.length)}
        </p>
        {begin.password && (
          <Button
            ref={(element) => {
              pageButtons.current.add = element;
            }}
            className="h-auto max-w-full whitespace-normal"
            onClick={() => openChatApp("add", "people")}
          >
            {data.links ? copy.add.title : t.settings.account.addPersonTitle}
          </Button>
        )}
      </div>
      {begin.company && <p>{copy.company}</p>}
      {offersMessage(data) && (
        <Button
          ref={(element) => {
            pageButtons.current.message = element;
          }}
          variant="outline"
          className="h-auto max-w-full whitespace-normal"
          onClick={() => openChatApp("message", "people")}
        >
          {t.settings.sections.peopleMessage}
        </Button>
      )}
    </div>
  );
}

function List({
  data,
  acts,
  title,
  pageButtons,
  focusSection,
  detailsOf: openId,
  setDetailsOf: setOpenId,
  lookedAt,
  onLink,
}: {
  data: Accounts;
  acts: ReturnType<typeof useAccounts>;
  pageButtons: PageButtons;
  detailsOf: string | null;
  setDetailsOf: (id: string | null) => void;
  /** The row of whoever was looked at can be gone when the window closes. */
  lookedAt: RefObject<string>;
  onLink: (link: MadeLink) => void;
} & Omit<PageProps, "page" | "onTitle">) {
  const { copy, locale } = usePeopleCopy();
  const fieldId = useId();
  const [sought, setSought] = useState("");
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  const said = useRef<HTMLParagraphElement>(null);
  const [opener] = useState(() => ({
    get current(): HTMLElement | null {
      return (
        said.current ?? buttons.current.get(lookedAt.current) ?? title.current
      );
    },
  }));
  const { people } = data;
  const ordered = useMemo(() => inOrder(people, locale), [people, locale]);
  const many = people.length >= MANY;
  const words = many ? sought.trim().toLocaleLowerCase(locale) : "";
  const found = ordered.filter((person) =>
    `${person.name ?? ""}\n${person.email}`
      .toLocaleLowerCase(locale)
      .includes(words),
  );
  const person = people.find(({ id }) => id === openId);
  const isGone = openId !== null && !person;
  useEffect(() => {
    if (isGone) setOpenId(null);
  }, [isGone, setOpenId]);

  const [asked, setAsked] = useState<string | null>(null);
  const [making, setMaking] = useState<string | null>(null);
  const { problem } = acts;
  // Pressed in a row, and the Gateway wants one's own password all the same.
  const wants =
    problem?.act === "link" && problem.kind === "own_password_required"
      ? problem.id
      : null;
  if (wants && !openId && asked !== wants) setAsked(wants);
  const askedOf = people.find(
    ({ id, may }) => id === asked && may.includes("new_link"),
  );
  if (asked && !askedOf) setAsked(null);
  async function newLink(row: Account) {
    lookedAt.current = row.id;
    acts.forget();
    if (!needsNoQuestion(row)) return setAsked(row.id);
    setMaking(row.id);
    const link = await acts.newLink(row);
    if (link) onLink(link);
  }
  const linkButtons = useRef(new Map<string, HTMLButtonElement>());
  const [askedFrom] = useState(() => ({
    get current(): HTMLElement | null {
      return linkButtons.current.get(lookedAt.current) ?? opener.current;
    },
  }));

  const { told } = acts;
  useEffect(() => {
    const at = document.activeElement;
    // It can come late. Whoever is at another place by then stays there; a row
    // that went has left the focus to something around the whole list.
    if (!told || (at && !at.contains(said.current))) return;
    said.current?.scrollIntoView?.({ block: "nearest" });
    said.current?.focus({ preventScroll: true });
  }, [told]);

  // The row in Settings counts by another answer, which can be older.
  const counted = useSeats()?.inUse;
  const client = useQueryClient();
  const inUse = data.seats?.in_use;
  const outdated =
    counted !== undefined && inUse !== undefined && counted !== inUse;
  useEffect(() => {
    if (outdated) void client.invalidateQueries({ queryKey: ["features"] });
  }, [outdated, inUse, client]);

  return (
    <>
      {told && (
        <p
          ref={said}
          role="status"
          tabIndex={-1}
          // With the title of the page, which stands above it.
          className="scroll-mt-16 font-medium focus:outline-none"
        >
          {told.act === "let_in"
            ? copy.letIn.done(fullName(told.person))
            : told.unused
              ? copy.delete.doneUnused(fullName(told.person))
              : copy.delete.done(
                  fullName(told.person),
                  // Where there were too many accounts, none is free yet.
                  data.seats?.state === "free",
                )}
        </p>
      )}
      <Top data={data} pageButtons={pageButtons} />
      {many && (
        <div className="grid gap-2">
          <label htmlFor={fieldId} className="font-medium">
            {copy.find}
          </label>
          <Input
            id={fieldId}
            type="search"
            autoComplete="off"
            value={sought}
            onChange={(event) => setSought(event.target.value)}
          />
        </div>
      )}
      <ul>
        {found.map((row) => (
          <PersonRow
            key={row.id}
            person={row}
            acts={acts}
            inFront={row === (askedOf ?? person)}
            making={acts.busy && making === row.id}
            newLink={() => void newLink(row)}
            linkRef={(element) => {
              if (element) linkButtons.current.set(row.id, element);
              else linkButtons.current.delete(row.id);
              if (row.id === lookedAt.current)
                pageButtons.current[LINK_PAGE] = element;
            }}
            open={() => {
              lookedAt.current = row.id;
              acts.forget();
              setOpenId(row.id);
            }}
            buttonRef={(element) => {
              if (element) buttons.current.set(row.id, element);
              else buttons.current.delete(row.id);
              // Its row offers no link while the list is older than that.
              if (
                row.id === lookedAt.current &&
                !linkButtons.current.has(row.id)
              )
                pageButtons.current[LINK_PAGE] = element;
            }}
          />
        ))}
      </ul>
      {many && (
        <p role="status" className="text-muted-foreground empty:hidden">
          {found.length === 0 && copy.nobody}
        </p>
      )}
      {people.length === 1 && people[0]!.you && (
        <p className="text-muted-foreground">{copy.alone}</p>
      )}
      {data.deleted.length > 0 && (
        <DeletedPeople
          accounts={data}
          acts={acts}
          unfold={told?.act === "delete" ? told : null}
          fallback={opener}
        />
      )}
      {askedOf && (
        <NewLinkQuestion
          key={askedOf.id}
          person={askedOf}
          acts={acts}
          returnFocus={askedFrom}
          onClose={() => setAsked(null)}
          onMade={onLink}
        />
      )}
      {person && (
        <PersonDetails
          key={person.id}
          person={person}
          accounts={data}
          acts={acts}
          opener={opener}
          close={() => {
            acts.forget();
            setOpenId(null);
          }}
          focusSection={focusSection}
          onLink={onLink}
        />
      )}
    </>
  );
}
