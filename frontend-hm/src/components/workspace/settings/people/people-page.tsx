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
import { type Accounts, inOrder } from "@/core/people/accounts";

import { AddPersonSection } from "../add-person-section";
import { openChatApp } from "../settings-dialog-store";

import { TIGHT, usePeopleCopy } from "./copy";
import { PersonDetails } from "./person-details";
import { PersonRow } from "./person-row";

/** Rows from which a search field pays off. */
const MANY = 20;

type PageProps = {
  /** "add" while Settings shows the form for a new person instead. */
  page?: string;
  title: RefObject<HTMLHeadingElement | null>;
  focusSection: (section: "account") => void;
};

/** The People section of Settings, one row for each account. */
export function PeoplePage(props: PageProps) {
  const { user } = useAuth();
  if (user?.system_role !== "admin") return null;
  return <Page key={user.id} {...props} />;
}

function Page({ page, title, focusSection }: PageProps) {
  const accounts = useAccounts();
  const { data, barred } = accounts;
  const addButton = useRef<HTMLButtonElement>(null);
  const shown = useRef(page);
  useEffect(() => {
    if (shown.current && !page)
      (addButton.current ?? title.current)?.focus({ preventScroll: true });
    shown.current = page;
  }, [page, title]);
  if (page) return <AddPersonSection titled />;
  if (barred) return null;
  return (
    <div className="space-y-4 text-sm">
      <Reading accounts={accounts} title={title} />
      {data && (
        <List
          data={data}
          acts={accounts}
          title={title}
          addButton={addButton}
          focusSection={focusSection}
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

/** How many there are, and how somebody new gets an account. */
function Top({
  data: { seats, begin, people },
  addButton,
}: {
  data: Accounts;
  addButton: RefObject<HTMLButtonElement | null>;
}) {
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
            ref={addButton}
            className="h-auto max-w-full whitespace-normal"
            onClick={() => openChatApp("add", "people")}
          >
            {t.settings.account.addPersonTitle}
          </Button>
        )}
      </div>
      {begin.company && <p>{copy.company}</p>}
    </div>
  );
}

function List({
  data,
  acts,
  title,
  addButton,
  focusSection,
}: {
  data: Accounts;
  acts: ReturnType<typeof useAccounts>;
  addButton: RefObject<HTMLButtonElement | null>;
} & Omit<PageProps, "page">) {
  const { copy, locale } = usePeopleCopy();
  const fieldId = useId();
  const [sought, setSought] = useState("");
  const [openId, setOpenId] = useState<string | null>(null);
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  // The row of whoever was looked at can be gone when the window closes.
  const lookedAt = useRef<string>("");
  const [opener] = useState(() => ({
    get current(): HTMLElement | null {
      return buttons.current.get(lookedAt.current) ?? title.current;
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
  if (openId && !person) setOpenId(null);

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
      <Top data={data} addButton={addButton} />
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
            open={() => {
              lookedAt.current = row.id;
              acts.forget();
              setOpenId(row.id);
            }}
            buttonRef={(element) => {
              if (element) buttons.current.set(row.id, element);
              else buttons.current.delete(row.id);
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
        />
      )}
    </>
  );
}
