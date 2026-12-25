"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRightIcon, TriangleAlertIcon } from "lucide-react";
import {
  Fragment,
  useEffect,
  useId,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
  type Ref,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import { ProviderSupportLink } from "@/components/workspace/instances/execution-notice";
import {
  backFromChatApp,
  closeSettingsLayers,
  openChatApp,
  useSettingsDialog,
  type ConnectionsPage,
} from "@/components/workspace/settings/settings-dialog-store";
import { ToolSettingsPage } from "@/components/workspace/settings/tool-settings-page";
import { dateText } from "@/core/agent-instances/dates";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  availabilityText,
  useConnectionCopy,
  useConnections,
} from "@/core/connections/hooks";
import {
  entryText,
  needsSetUp,
  serviceGroups,
  signInAgain,
  signInOpen,
  stateText,
  stopsSoon,
} from "@/core/connections/presentation";
import type { Connections, ServiceView } from "@/core/connections/types";
import { selectFirstPage } from "@/core/features/api";
import { useFeatures } from "@/core/features/hooks";
import { usePeople } from "@/core/people/hooks";

import { AccountRow, CompanyRow } from "./account-row";
import { ServiceTile } from "./parts";
import { ServiceAdminRow } from "./service-admin-row";
import { returnNoticeKey, type ConnectionNotice } from "./workspace-return";

function catalogueIssue(data: Connections | undefined) {
  if (data?.catalogue === "unreadable") return "connections-list-unreadable";
  if (data?.catalogue === "none") return "connections-no-list";
  if (
    data?.catalogue === "ready" &&
    data.reason !== "no-database" &&
    !data.services.some((row) => row.status !== "no-longer-offered")
  )
    return "connections-list-empty";
  return null;
}

function CatalogueNotice({
  reference,
  warning = false,
}: {
  reference: NonNullable<ReturnType<typeof catalogueIssue>>;
  warning?: boolean;
}) {
  const { copy, fmt, t, providerName, supportURL } = useConnectionCopy();
  return (
    <aside
      role={warning ? "alert" : undefined}
      className={
        warning
          ? "bg-warn-bg text-warn space-y-1 rounded-lg border p-3"
          : "bg-muted space-y-1 rounded-lg border p-3"
      }
    >
      <p>
        {fmt(
          reference === "connections-list-unreadable"
            ? copy.catalogue.unreadable
            : copy.catalogue.none,
        )}
      </p>
      <ProviderSupportLink
        provider={providerName}
        supportURL={supportURL}
        className="control-target inline-flex items-center"
      />
      <p>{t.agentInstances.unavailable.reference(reference)}</p>
    </aside>
  );
}

/** What Settings draws around this page, for where the focus goes. */
type Focus = {
  title?: RefObject<HTMLHeadingElement | null>;
  /** The list that was left, also from before this page was loaded. */
  leftList?: RefObject<ConnectionsPage | undefined>;
  focusSection?: () => void;
};

export function ConnectionsSettingsPage(focus: Focus) {
  const { user } = useAuth();
  return user ? (
    <Page
      key={JSON.stringify([user.id, user.system_role])}
      id={user.id}
      role={user.system_role}
      {...focus}
    />
  ) : null;
}

function Page({
  id,
  role,
  title,
  leftList,
  focusSection,
}: { id: string; role: string } & Focus) {
  const { app, section } = useSettingsDialog();
  const page =
    section === "connections"
      ? (app as ConnectionsPage | undefined)
      : undefined;
  // The open list, which only an administrator can have. Whoever is none
  // leaves the page that the address names.
  const group = role === "admin" ? page : undefined;
  const barred = !!page && role !== "admin";
  useEffect(() => {
    if (barred) closeSettingsLayers(backFromChatApp);
  }, [barred]);
  const q = useConnections();
  const { copy, fmt, t, provider, providerName, supportURL } =
    useConnectionCopy();
  const client = useQueryClient();
  const [message, setMessage] = useState<ConnectionNotice | null>(null);
  /** A company outcome that could not be told in the company's list. */
  const [onPage, setOnPage] = useState<ConnectionNotice | null>(null);
  const { data: notice } = useQuery<ConnectionNotice | null>({
    queryKey: returnNoticeKey(id, role),
    queryFn: () => null,
    enabled: false,
  });
  useEffect(() => {
    if (!notice) return;
    setMessage(notice);
    client.setQueryData(returnNoticeKey(id, role), null);
  }, [notice, client, id, role]);
  const told = notice ?? message;
  // Back from a list's page, the focus stands on the row that leads to it.
  // While the answer is out there is no row yet: the title holds the focus.
  const pageRows = useRef(new Map<ConnectionsPage, HTMLButtonElement>());
  const left = useRef(group);
  const ownReturnTo = useRef<ConnectionsPage>(undefined);
  const returnTo = leftList ?? ownReturnTo;
  useEffect(() => {
    const from = left.current;
    left.current = group;
    const at = document.activeElement;
    if (group) returnTo.current = undefined;
    // Not where a section was pressed to leave: the focus stays on it.
    else if (from && !at?.closest("nav")) returnTo.current = from;
    // Somebody who has moved on meanwhile is left where they are.
    else if (
      at !== document.body &&
      at !== title?.current &&
      !at?.matches('[role="dialog"]')
    )
      returnTo.current = undefined;
    if (!returnTo.current) return;
    const row = pageRows.current.get(returnTo.current);
    if (!row && q.isPending) {
      title?.current?.focus({ preventScroll: true });
      return;
    }
    returnTo.current = undefined;
    if (row) row.focus();
    else focusSection?.();
  });
  // What was read before stays when it cannot be read again.
  const data = q.data;
  const failed = q.isError && (
    <div role="alert">
      {copy.loadFailed}{" "}
      <Button
        variant="outline"
        onClick={({ currentTarget: button }) => {
          const list = button.closest('[role="dialog"]');
          void q.refetch().then(({ isError }) => {
            // The button goes with the message, and would take the focus along.
            const held = [button, list, document.body];
            if (isError || !held.includes(document.activeElement)) return;
            const heading = group
              ? title?.current
              : list?.querySelector<HTMLElement>('[data-slot="dialog-title"]');
            heading?.focus({ preventScroll: true });
          });
        }}
      >
        {copy.retry}
      </Button>
    </div>
  );
  const admin = role === "admin" && (data?.administrator ?? false);
  const reason = data?.reason ?? null;
  const hasConnection = data?.services.some(
    (row) => (row.personal ?? row.company) !== null,
  );
  const offerToolSettings = admin || (q.isError && role === "admin");
  // On a list's page, only what was to be told on the page and found a list
  // open stays of what the Connections page says.
  const say =
    told &&
    (group ? told === onPage : !(told.company && admin && told !== onPage));
  return (
    <div className="space-y-4">
      {!group && <p>{fmt(copy.page.description)}</p>}
      <div className="space-y-6">
        {say && (
          <p role="status" className="bg-muted rounded-lg border p-3">
            {told.text}
          </p>
        )}
        {q.isPending && <p role="status">{t.common.loading}</p>}
        {!group && failed}
        {!group && reason && (admin || hasConnection) && (
          <aside className="space-y-1 rounded border p-3">
            <p>{availabilityText(copy, reason, admin)}</p>
            {!admin && reason === "no-secret" && <p>{copy.unavailable.kept}</p>}
            {admin && (
              <>
                <p>{t.agentInstances.unavailable.next(provider)}</p>
                <ProviderSupportLink
                  provider={providerName}
                  supportURL={supportURL}
                />
                <p>{t.agentInstances.unavailable.reference(reason)}</p>
              </>
            )}
          </aside>
        )}
        {!group &&
          admin &&
          hasConnection &&
          catalogueIssue(data) === "connections-list-unreadable" && (
            <CatalogueNotice reference="connections-list-unreadable" warning />
          )}
        {data || offerToolSettings ? (
          <Catalogue
            data={data}
            failed={failed}
            pending={q.isPending}
            group={group}
            admin={admin}
            id={id}
            toolSettings={offerToolSettings}
            notify={(text, service) =>
              setMessage({ text, service, connected: false })
            }
            notice={told}
            tellOnPage={setOnPage}
            title={title}
            pageRows={pageRows}
          />
        ) : null}
      </div>
    </div>
  );
}

const NO_SERVICES: ServiceView[] = [];

function Catalogue({
  data,
  failed,
  pending,
  group,
  admin,
  id,
  toolSettings,
  notify,
  notice,
  tellOnPage,
  title,
  pageRows,
}: {
  pageRows: RefObject<Map<ConnectionsPage, HTMLButtonElement>>;
  data: Connections | undefined;
  failed: ReactNode;
  pending: boolean;
  group: ConnectionsPage | undefined;
  admin: boolean;
  id: string;
  toolSettings: boolean;
  notify: (text: string, focusService?: string) => void;
  notice: ConnectionNotice | null;
  tellOnPage: (notice: ConnectionNotice) => void;
} & Pick<Focus, "title">) {
  const { copy, t, fmt, locale, language } = useConnectionCopy();
  // What came of an act stands in the open list, until the next act in it.
  const [listNotice, setListNotice] = useState("");
  const dropListNotice = (event: MouseEvent) => {
    if ((event.target as Element).closest("button")) setListNotice("");
  };
  // The window of a company connection, over the list of them.
  const [account, setAccount] = useState<{
    row: ServiceView;
    connecting: boolean;
  } | null>(null);
  const listPage = useRef<HTMLDivElement>(null);
  /** The service whose set-up steps somebody was led to. */
  const [stepsOf, setStepsOf] = useState<string | null>(null);
  const accountOpener = useRef<HTMLButtonElement>(null);
  /** The first link of a service's row, or the title of the page without one. */
  const rowLink = (id: string | undefined) =>
    [
      ...(listPage.current?.querySelectorAll<HTMLElement>("[data-service]") ??
        []),
    ]
      .find((item) => item.dataset.service === id)
      ?.querySelector("button") ??
    title?.current ??
    null;
  // Leaving a list's page ends what was told and asked on it.
  const [toldOn, setToldOn] = useState(group);
  if (toldOn !== group) {
    setToldOn(group);
    if (toldOn) {
      setListNotice("");
      setAccount(null);
    }
  }
  const [service, setService] = useState<ServiceView | null>(null);
  const rows = useRef(new Map<string, HTMLButtonElement>());
  const openedBy = useRef<HTMLElement | null>(null);
  const focusedNotice = useRef<ConnectionNotice | null>(null);
  const visible =
    data?.reason === "no-database"
      ? NO_SERVICES
      : (data?.services ?? NO_SERVICES);
  const actorIDs = admin
    ? visible.flatMap((row) =>
        [
          row.enabled_by,
          row.setup?.set_by,
          row.company && "connected_by" in row.company
            ? row.company.connected_by
            : null,
        ].filter((p): p is string => !!p && p !== "host:operator" && p !== id),
      )
    : [];
  const people = usePeople(actorIDs);
  const person = (actor: string | null) => {
    if (actor === id) return t.people.youInline;
    const p = actor && people.get(actor)?.person;
    return p
      ? p.active
        ? p.name?.trim()
          ? p.name
          : p.email
        : t.people.former
      : t.people.unknown;
  };
  const sort = (a: ServiceView, b: ServiceView) =>
    a.name.localeCompare(b.name, locale);
  const ordered = [...visible].sort(sort);
  const own = ordered.filter((row) => row.personal);
  const available = ordered.filter(
    (row) =>
      !row.personal &&
      row.status === "on" &&
      row.offered.personal &&
      data?.reason !== "no-secret",
  );
  const readonlyCompany = ordered.filter(
    (s) =>
      data?.reason !== "no-secret" &&
      (s.status === "on" || s.status === "being-set-up") &&
      !!s.company &&
      s.company.state !== "switched-off" &&
      s.company.state !== "no-longer-offered",
  );
  // What the dot at the account name counts for a set-up: a refused one, or
  // that the provider's app has ended.
  const toRepair = ordered
    .filter(
      (row) =>
        (row.status === "being-set-up" && row.setup?.state === "refused") ||
        (row.status === "on" && row.sign_in_state === "ended"),
    )
    .map((row) => row.name)
    .sort();
  // Where the first page is offered, one press connects and switches on.
  const oneAct = useFeatures(selectFirstPage).data === true;
  const company = serviceGroups(
    ordered,
    "company",
    data?.reason ?? null,
    [],
    // As released where it isn't offered.
    oneAct ? locale : undefined,
    oneAct,
  ).flatMap(([, groupRows]) => groupRows);
  const switchedOn = ordered.filter(
    (row) => row.status === "on" || row.status === "being-set-up",
  ).length;
  const held = company.flatMap((row) => row.company?.state ?? []);
  const connected = held.filter((state) => state === "connected").length;
  const broken = held.filter((state) => state === "needs-reconnect").length;
  const stopping = company.some((row) => row.company && stopsSoon(row.company));
  const shown = new Set(
    [...own, ...available, ...readonlyCompany].map((item) => item.service_id),
  );
  const categories = data?.categories ?? [];
  const issue = admin ? catalogueIssue(data) : null;
  const availableGroups: [string, ServiceView[]][] =
    shown.size > 12 && categories.length > 0
      ? serviceGroups(
          available,
          "personal",
          data?.reason ?? null,
          categories,
          locale,
        )
      : [["", available]];
  const categoryNames = new Map(
    categories.map(({ id, name }) => [id, entryText(name, language)]),
  );
  const selected =
    service &&
    (ordered.find((row) => row.service_id === service.service_id) ?? service);
  const openAccount =
    account &&
    (ordered.find((row) => row.service_id === account.row.service_id) ?? {
      // A withdrawn service leaves the list with its last connection.
      ...account.row,
      company: null,
    });
  useEffect(() => {
    if (!stepsOf || group !== "services") return;
    const frame = requestAnimationFrame(() => {
      rowLink(stepsOf)?.focus();
      setStepsOf(null);
    });
    return () => cancelAnimationFrame(frame);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- rowLink reads refs
  }, [stepsOf, group]);
  // Somebody came back from signing in for the company.
  useEffect(() => {
    if (!notice?.company || !admin || focusedNotice.current === notice) return;
    focusedNotice.current = notice;
    if (service || (group && group !== "company")) {
      // Something else was opened meanwhile, perhaps with a text typed in it.
      tellOnPage(notice);
      return;
    }
    setListNotice(notice.text);
    if (!group) openChatApp("company", "connections");
    // The notice stays in view, also where the row is far down.
    if (!account)
      requestAnimationFrame(() =>
        rowLink(notice.service)?.focus({ preventScroll: true }),
      );
    // eslint-disable-next-line react-hooks/exhaustive-deps -- rowLink reads refs
  }, [notice, admin, group, service, account, tellOnPage]);
  useEffect(() => {
    if (
      !notice?.service ||
      notice.company ||
      group ||
      service ||
      focusedNotice.current === notice
    )
      return;
    const entry = visible.find((row) => row.service_id === notice.service);
    const target = rows.current.get(notice.service);
    if (!entry || !target) return;
    const isConnected = entry.personal?.state === "connected";
    // A sign-in that changed nothing leaves nothing to wait for.
    if (notice.connected !== undefined && isConnected !== notice.connected)
      return;
    focusedNotice.current = notice;
    requestAnimationFrame(() => {
      if (target.isConnected) target.focus();
    });
  }, [notice, group, service, visible]);

  function rowButton(
    row: ServiceView,
    detail: string | undefined,
    warning = false,
    lineOnly = false,
  ) {
    return (
      <li key={row.service_id}>
        <NavigationRow
          label={row.name}
          detail={detail}
          leading={
            <ServiceTile
              name={row.name}
              picture={row.picture}
              glyph={row.glyph}
            />
          }
          warning={warning}
          lineOnly={lineOnly}
          buttonRef={(element) => {
            if (element) rows.current.set(row.service_id, element);
            else rows.current.delete(row.service_id);
          }}
          onClick={(element) => {
            openedBy.current = element;
            setService(row);
          }}
        />
      </li>
    );
  }

  function groupButton(
    key: ConnectionsPage,
    label: string,
    detail?: string,
    warning = false,
  ) {
    return (
      <li>
        <NavigationRow
          label={label}
          detail={detail}
          warning={warning}
          buttonRef={(element) => {
            if (element) pageRows.current.set(key, element);
            else pageRows.current.delete(key);
          }}
          onClick={() => openChatApp(key, "connections")}
        />
      </li>
    );
  }

  // Which of the three rows is there, and so whose page can be shown.
  const offered = {
    company: !!(admin && data && (!!issue || data.reason !== "no-database")),
    services: !!(
      admin &&
      data &&
      (!!issue ||
        (data.reason !== "no-database" && data.reason !== "no-secret"))
    ),
    address: toolSettings,
  };
  // An address can name a list that is not there, and an answer can say that
  // the reader is no longer an administrator.
  const withheld = !!group && !pending && !offered[group];
  const leaving = useRef(false);
  useEffect(() => {
    if (!group) leaving.current = false;
    if (!withheld || leaving.current) return;
    leaving.current = true;
    closeSettingsLayers(backFromChatApp);
  }, [group, withheld]);
  const adminSections = [
    offered.company
      ? groupButton(
          "company",
          copy.company.heading,
          broken
            ? t.settings.navigation.reconnect(broken)
            : stopping
              ? copy.signIn.stops
              : held.length
                ? fmt(copy.sheets.connected, { n: connected })
                : copy.sheets.none,
          broken > 0 || stopping,
        )
      : null,
    offered.services
      ? groupButton(
          "services",
          copy.services.heading,
          issue
            ? copy.services.noneAvailable
            : toRepair.length
              ? t.workspace.toCheck(
                  new Intl.ListFormat(locale).format(toRepair),
                )
              : switchedOn
                ? fmt(copy.sheets.switchedOn, {
                    n: switchedOn,
                    m: ordered.length,
                  })
                : copy.sheets.noneSwitchedOn,
          !issue && toRepair.length > 0,
        )
      : null,
    offered.address ? groupButton("address", copy.byAddress.heading) : null,
  ];

  return (
    <>
      {!group && (
        <>
          {own.length > 0 && (
            <section
              className="space-y-2"
              aria-labelledby="connections-personal"
            >
              <h3 id="connections-personal" className="font-semibold">
                {copy.admin.yourHeading}
              </h3>
              {admin && <p>{copy.admin.yourHelp}</p>}
              <ul className="divide-y">
                {own.map((row) => {
                  const connection = row.personal;
                  if (!connection) return null;
                  const state = connection.state;
                  const stops = stopsSoon(connection);
                  const detail =
                    state !== "connected"
                      ? stateText(copy, state)
                      : stops
                        ? copy.signIn.stops
                        : signInAgain(row, connection, data?.reason ?? null)
                          ? copy.signIn.works
                          : (connection.account_label ??
                            fmt(copy.row.connectedOn, {
                              date: dateText(connection.connected_at, locale),
                            }));
                  return rowButton(
                    row,
                    detail,
                    stops || state === "needs-reconnect",
                  );
                })}
              </ul>
            </section>
          )}
          {available.length > 0 && (
            <section
              className="space-y-2"
              aria-labelledby="connections-available"
            >
              <h3 id="connections-available" className="font-semibold">
                {copy.sheets.add}
              </h3>
              {availableGroups.map(([category, entries]) => (
                <Fragment key={category}>
                  {category && (
                    <h4 className="text-muted-foreground text-sm font-medium">
                      {categoryNames.get(category)}
                    </h4>
                  )}
                  <ul className="divide-y">
                    {entries.map((row) =>
                      rowButton(
                        row,
                        signInOpen(row)
                          ? entryText(row.description, language)
                          : stateText(copy, "app-unavailable"),
                        false,
                        true,
                      ),
                    )}
                  </ul>
                </Fragment>
              ))}
            </section>
          )}
          {!admin && readonlyCompany.length > 0 && (
            <section
              className="space-y-2"
              aria-labelledby="connections-read-only-company"
            >
              <h3 id="connections-read-only-company" className="font-semibold">
                {copy.companyView.heading}
              </h3>
              <p className="text-muted-foreground text-sm">
                {copy.companyView.help}
              </p>
              <ul className="divide-y">
                {readonlyCompany.map((row) => (
                  <li
                    key={row.service_id}
                    className="flex min-h-12 items-center gap-3 py-2"
                  >
                    <ServiceTile
                      name={row.name}
                      picture={row.picture}
                      glyph={row.glyph}
                    />
                    <span className="min-w-0">
                      <bdi className="block font-medium">{row.name}</bdi>
                      <span className="text-muted-foreground text-sm">
                        {row.company?.state === "connected"
                          ? copy.companyView.working
                          : row.company?.state === "needs-reconnect"
                            ? copy.companyView.needsReconnect
                            : row.company && stateText(copy, row.company.state)}
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          )}
          {data && !admin && !shown.size && (
            <p className="text-muted-foreground bg-muted rounded-lg p-4">
              {copy.empty}
            </p>
          )}
          {adminSections.some(Boolean) && (
            <section
              className="space-y-2"
              aria-labelledby="connections-company-administration"
            >
              <h3
                id="connections-company-administration"
                className="font-semibold"
              >
                {copy.sheets.forCompany}
              </h3>
              <ul className="divide-y">
                {adminSections[1]}
                {adminSections[0]}
                {adminSections[2]}
              </ul>
            </section>
          )}
        </>
      )}
      {selected && (
        <AccountRow
          key={selected.service_id}
          row={selected}
          scope="personal"
          reason={data?.reason ?? null}
          admin={admin}
          person={person}
          notify={notify}
          sheet={{ close: () => setService(null), opener: openedBy }}
        />
      )}
      {group && (
        <div ref={listPage} data-connections-page={group} className="space-y-3">
          {group !== "address" && failed}
          {group === "company" && (
            <section className="space-y-3">
              <ListNotice text={listNotice} />
              <p>{issue ? copy.catalogue.noneToConnect : copy.company.help}</p>
              {company.length > 0 ? (
                <ul onClickCapture={dropListNotice}>
                  {company.map((row) => (
                    <CompanyRow
                      key={row.service_id}
                      row={row}
                      reason={data?.reason ?? null}
                      oneAct={oneAct}
                      open={(button, connecting) => {
                        if (
                          oneAct &&
                          connecting &&
                          !row.company &&
                          needsSetUp(row)
                        ) {
                          // Its set-up steps are with the services.
                          setStepsOf(row.service_id);
                          openChatApp("services", "connections");
                          return;
                        }
                        accountOpener.current = button;
                        setAccount({ row, connecting });
                      }}
                    />
                  ))}
                </ul>
              ) : issue ? null : (
                <p>
                  {!oneAct
                    ? copy.company.empty
                    : data?.reason
                      ? // Services may exist; what is missing is said instead.
                        availabilityText(copy, data.reason, true)
                      : copy.company.noneOffered}
                </p>
              )}
              {openAccount && (
                <AccountRow
                  key={openAccount.service_id}
                  row={openAccount}
                  scope="company"
                  connecting={account?.connecting}
                  oneAct={oneAct}
                  reason={data?.reason ?? null}
                  admin={admin}
                  person={person}
                  notify={setListNotice}
                  sheet={{
                    close: () => setAccount(null),
                    opener: {
                      // The act can have taken the pressed link away.
                      get current() {
                        return accountOpener.current?.isConnected
                          ? accountOpener.current
                          : rowLink(openAccount.service_id);
                      },
                    },
                  }}
                />
              )}
            </section>
          )}
          {group === "services" && (
            <section className="space-y-3">
              <ListNotice text={listNotice} />
              {issue ? (
                <CatalogueNotice reference={issue} />
              ) : (
                <p>{copy.services.help}</p>
              )}
              <ul onClickCapture={dropListNotice}>
                {ordered.map((row) => (
                  <ServiceAdminRow
                    key={row.service_id}
                    row={row}
                    others={ordered}
                    address={data?.return_address ?? null}
                    person={person}
                    notify={setListNotice}
                  />
                ))}
              </ul>
            </section>
          )}
          {group === "address" && (
            <ToolSettingsPage
              serviceIds={data?.services.map((entry) => entry.service_id)}
              noCatalogue={!!issue}
            />
          )}
        </div>
      )}
    </>
  );
}

/** Always there, so that a screen reader hears a text that comes later. */
function ListNotice({ text }: { text: string }) {
  const place = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (text) place.current?.scrollIntoView({ block: "center" });
  }, [text]);
  return (
    <p
      ref={place}
      role="status"
      className={text ? "bg-muted rounded-lg border p-3" : "sr-only"}
    >
      {text}
    </p>
  );
}

function NavigationRow({
  label,
  detail,
  leading,
  warning,
  lineOnly,
  onClick,
  buttonRef,
}: {
  label: string;
  detail?: string;
  leading?: ReactNode;
  warning?: boolean;
  lineOnly?: boolean;
  onClick: (button: HTMLButtonElement) => void;
  buttonRef?: Ref<HTMLButtonElement>;
}) {
  const summary = useId();
  return (
    <button
      type="button"
      ref={buttonRef}
      aria-label={label}
      aria-describedby={detail ? summary : undefined}
      className="control-target hover:bg-muted flex w-full items-center gap-3 rounded-lg px-2 py-2 text-left"
      onClick={(event) => onClick(event.currentTarget)}
    >
      {leading}
      <span className="min-w-0 flex-1">
        <bdi className="block text-sm font-semibold">{label}</bdi>
        {detail && (
          <span
            id={summary}
            title={lineOnly ? detail : undefined}
            className={
              lineOnly
                ? "text-muted-foreground block truncate text-xs"
                : warning
                  ? "text-warn flex items-start gap-1 text-sm"
                  : "text-muted-foreground block text-sm"
            }
          >
            {warning && (
              <TriangleAlertIcon
                className="mt-0.5 size-4 shrink-0"
                aria-hidden="true"
              />
            )}
            {detail}
          </span>
        )}
      </span>
      <ChevronRightIcon
        className="text-muted-foreground size-4 shrink-0"
        aria-hidden="true"
      />
    </button>
  );
}
