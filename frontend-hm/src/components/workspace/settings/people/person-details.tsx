import { LoaderCircleIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef, useState, type RefObject } from "react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { StatusBlock } from "@/components/ui/status-block";
import {
  ActionDialog,
  WaitingButton,
} from "@/components/workspace/connections/parts";
import type { ActProblem, useAccounts } from "@/core/people/account-hooks";
import {
  type Account,
  type Accounts,
  dayText,
  firstName,
  fullName,
  lastDayText,
  momentText,
  ROLE_ACTS,
  type RoleAct,
} from "@/core/people/accounts";
import type { MadeLink } from "@/core/people/links";

import {
  closeSettingsLayers,
  leaveSettingsThen,
  selectSettingsSection,
} from "../settings-dialog-store";
import { WholeName } from "../whole-name";

import { ChangeName } from "./change-name";
import { TIGHT, usePeopleCopy } from "./copy";
import {
  type LinkActs,
  needsNoQuestion,
  NewLinkQuestion,
  useLinkProblem,
} from "./new-link";
import { Refusal } from "./refusal";
import { RoleQuestion, useOnlyOne, useRoleReason, useRoleSource } from "./role";

/** What is known about somebody, one sentence for each fact. */
function useFacts(person: Account, seats: boolean) {
  const { copy, locale, who } = usePeopleCopy();
  const { last_change: change, last_sign_in_at: signIn, came, synths } = person;
  const { facts } = copy;
  const lines: string[] = [];
  const day = (at: string) => dayText(at, locale);
  const link = person.state === "on" ? person.link : null;
  if (person.state === "cannot_sign_in") lines.push(facts.barred(seats));
  if (link?.last_day) {
    const first = link.kind === "first" || person.not_signed_in_yet;
    const until = lastDayText(link.last_day, locale);
    if (link.state === "over")
      lines.push((first ? facts.firstOver : facts.newOver)(until));
    else lines.push((first ? facts.firstOpen : facts.newOpen)(until));
  } else if (person.not_signed_in_yet) lines.push(facts.waiting);
  if (link?.state === "over" && !link.last_day) lines.push(facts.linkOver);
  if (person.state === "off") {
    if (change?.act === "turned_off")
      lines.push(facts.turnedOff(who(change.by), day(change.at)));
    lines.push(facts.kept(seats));
  }
  if (signIn) lines.push(facts.lastSignIn(momentText(signIn, locale)));
  if (synths && (synths.shared || synths.private))
    lines.push(facts.synths(synths.shared, synths.private));
  if (came)
    lines.push(
      came.how === "added"
        ? facts.added(who(came.by), day(came.at))
        : came.how === "let_in"
          ? facts.letIn(who(came.by), day(came.at))
          : came.how === "first_sign_in"
            ? facts.firstSignIn(day(came.at))
            : facts.here(day(came.at)),
    );
  if (person.state === "on" && change?.act === "turned_on")
    lines.push(facts.turnedOn(who(change.by), day(change.at)));
  if (link?.kind === "new" && link.by && link.at)
    lines.push(facts.linkBy(who(link.by), day(link.at)));
  return lines;
}

function Work({
  person,
  error,
  busy,
  retry,
}: {
  person: Account;
  error: string;
  busy: boolean;
  retry: () => void;
}) {
  const { copy } = usePeopleCopy();
  const { work } = person;
  const name = firstName(person);
  if (work?.state === "stopping")
    return (
      <div className="bg-accent flex gap-2 rounded-[var(--card-radius)] p-4">
        <LoaderCircleIcon
          aria-hidden="true"
          className="text-primary mt-0.5 size-5 shrink-0 animate-spin motion-reduce:animate-none"
        />
        <div className="min-w-0">
          <p className="font-semibold">{copy.work.stopping(name)}</p>
          <p>{copy.work.canClose(name)}</p>
        </div>
      </div>
    );
  if (!work) return null;
  const refused = error || (work.can_retry && work.repeated && copy.work.again);
  return (
    <StatusBlock
      kind="incomplete"
      className={TIGHT}
      title={copy.work.unconfirmed}
      action={
        work.can_retry && (
          <WaitingButton variant="outline" busy={busy} onPress={retry}>
            {copy.retry}
          </WaitingButton>
        )
      }
    >
      <p>{copy.work.didNotStop(name)}</p>
      {refused && <p className="mt-2">{refused}</p>}
    </StatusBlock>
  );
}

/** What deleting costs. Whatever the server does not call empty counts as used. */
const losesNothing = (person: Account) => person.delete_loses === "nothing";

/** The window of one person, and the questions it asks. */
export function PersonDetails({
  person,
  accounts,
  acts,
  opener,
  close,
  focusSection,
  onLink,
}: {
  person: Account;
  accounts: Accounts;
  acts: Pick<
    ReturnType<typeof useAccounts>,
    "carry" | "isError" | "isFetching"
  > &
    LinkActs;
  opener: RefObject<HTMLElement | null>;
  close: () => void;
  focusSection: (section: "account") => void;
  /** A link was made, and is seen on a page of its own. */
  onLink: (link: MadeLink) => void;
}) {
  const { copy, t } = usePeopleCopy();
  const router = useRouter();
  const facts = useFacts(person, !!accounts.seats);
  const title = useRef<HTMLHeadingElement>(null);
  const asker = useRef<HTMLButtonElement>(null);
  // Once the act is done, the button that asked is gone.
  const [askedFrom] = useState(() => ({
    get current(): HTMLElement | null {
      return asker.current?.isConnected ? asker.current : title.current;
    },
  }));
  const [asking, setAsking] = useState<{
    act: "turn_off" | "delete";
    /** What the question says is lost. */
    nothing: boolean;
  } | null>(null);
  const [changing, setChanging] = useState<
    "new_link" | "change_name" | RoleAct
  >();
  const [pressed, setPressed] = useState<ActProblem["act"] | null>(null);
  const { busy, problem } = acts;
  const name = firstName(person);
  const full = fullName(person);
  const { seats, begin } = accounts;
  // Whoever never came is deleted at once: turned off, they would keep the seat.
  const mayTurnOff =
    person.may.includes("turn_off") &&
    !(person.not_signed_in_yet && person.may.includes("delete"));
  const nothing = losesNothing(person);
  // Answered by somebody else, or about to delete more than it says. It is not
  // asked again by itself.
  if (
    asking &&
    (!(asking.act === "delete" ? person.may.includes("delete") : mayTurnOff) ||
      asking.nothing !== nothing)
  )
    setAsking(null);
  if (changing && !person.may.includes(changing)) setChanging(undefined);
  const reason = {
    self: copy.self.others,
    self_only_administrator: copy.self.only,
    last_administrator: copy.refused.lastAdministrator(full),
  }[person.why_not.turn_off ?? ""];
  const roleSource = useRoleSource(person);
  const roleReason = useRoleReason(person);
  const onlyOne = useOnlyOne(person);
  const roleAct = ROLE_ACTS.find((act) => person.may.includes(act));
  const shared = person.synths?.shared ?? 0;
  const ownerless = person.synths?.need_owner ?? 0;

  function problemWith(act: ActProblem["act"], refused: string) {
    if (
      problem?.id !== person.id ||
      problem.act !== act ||
      problem.state !== person.state
    )
      return "";
    if (problem.kind === "unsaved") return copy.refused.unsaved;
    if (problem.kind === "unread") return copy.failed;
    // An account that is gone: only the list can say what became of it.
    if (problem.kind === "not_found" && act === "delete") {
      if (acts.isError) return copy.failed;
      if (acts.isFetching) return "";
    }
    return problem.kind === "last_administrator" && act !== "delete"
      ? copy.refused.lastAdministrator(full)
      : refused;
  }
  async function carry(act: "turn_off" | "turn_on" | "delete") {
    setPressed(act);
    const done = await acts.carry(person, act);
    if (!done) return;
    setAsking(null);
    // The button that was pressed has gone with what it did.
    title.current?.focus({ preventScroll: true });
  }
  async function changeRole(act: RoleAct, ownPassword?: string) {
    const done = await acts.carry(
      person,
      act,
      ownPassword ? { own_password: ownPassword } : undefined,
    );
    if (!done) return;
    setChanging(undefined);
    title.current?.focus({ preventScroll: true });
  }
  const linkProblem = useLinkProblem(person, acts);
  const linkButton = useRef<HTMLButtonElement>(null);
  async function newLink() {
    asker.current = linkButton.current;
    acts.forget();
    if (!needsNoQuestion(person)) {
      setChanging("new_link");
      return;
    }
    setPressed("link");
    const link = await acts.newLink(person);
    if (link) onLink(link);
  }
  // Asked for only now, by the Gateway.
  if (
    !changing &&
    person.may.includes("new_link") &&
    problem?.act === "link" &&
    problem.id === person.id &&
    problem.kind === "own_password_required"
  )
    setChanging("new_link");
  const deleteProblem = problemWith("delete", copy.refused.delete);
  // A deletion is refused in its question, unless that had to close.
  const problemHere =
    problemWith("turn_on", copy.refused.on) ||
    (!asking && deleteProblem) ||
    (!changing && linkProblem);
  const mayRename = person.may.includes("change_name");
  const ask = (act: "turn_off" | "delete", button: HTMLButtonElement) => {
    asker.current = button;
    acts.forget();
    setAsking({ act, nothing });
  };
  const question = {
    busy,
    destructive: true,
    cancelBelow: true,
    narrow: true,
    returnFocus: askedFrom,
    onClose: () => {
      setAsking(null);
      acts.forget();
    },
  };

  return (
    <Dialog
      open
      lockBack={busy}
      onOpenChange={(open) => {
        if (!open && !busy) close();
      }}
    >
      <DialogContent
        className="[overflow-wrap:anywhere] md:max-w-[440px]"
        aria-describedby={undefined}
        returnFocus={opener}
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          title.current?.focus({ preventScroll: true });
        }}
      >
        {/* A long name in large text is taller than the window: it scrolls. */}
        <DialogHeader className="static!">
          <DialogTitle ref={title} tabIndex={-1} className="focus:outline-none">
            {full}
          </DialogTitle>
          {(person.name ?? person.administrator ?? (mayRename || null)) && (
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              {person.name && (
                <p className="text-muted-foreground min-w-0 text-sm">
                  {person.email}
                </p>
              )}
              {mayRename && (
                <button
                  type="button"
                  disabled={busy}
                  className="control-target text-primary text-left text-sm font-medium underline underline-offset-2"
                  onClick={(event) => {
                    asker.current = event.currentTarget;
                    acts.forget();
                    setChanging("change_name");
                  }}
                >
                  {person.name ? copy.name.change : copy.name.add}
                </button>
              )}
              {person.administrator && !roleSource && (
                <Badge variant="outline" className="bg-accent text-primary">
                  {copy.administrator}
                </Badge>
              )}
            </div>
          )}
        </DialogHeader>
        <div aria-live="polite" className="min-w-0 space-y-4 text-sm">
          <Work
            person={person}
            error={problemWith("turn_off", copy.work.again)}
            busy={busy && pressed === "turn_off"}
            retry={() => void carry("turn_off")}
          />
          {facts.length > 0 && (
            <div className="space-y-1">
              {facts.map((line) => (
                <p key={line}>{line}</p>
              ))}
            </div>
          )}
          {ownerless > 0 && (
            <StatusBlock
              kind="incomplete"
              className={TIGHT}
              title={copy.owners.needed(ownerless)}
              action={
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    leaveSettingsThen(() =>
                      router.push("/workspace/synths/company"),
                    )
                  }
                >
                  {copy.owners.choose}
                </Button>
              }
            >
              <p>{copy.owners.keepWorking(ownerless)}</p>
            </StatusBlock>
          )}
          {person.state === "off" && seats && seats.state !== "free" && (
            <p>{copy.facts.stillFull(seats.allowed)}</p>
          )}
          {roleSource && <p>{roleSource}</p>}
          {roleReason && <p>{roleReason}</p>}
          {onlyOne && <p>{onlyOne}</p>}
          {!mayTurnOff &&
            reason &&
            // The line about the role has said it by now.
            person.why_not.no_longer_administrator !== "last_administrator" && (
              <p>{reason}</p>
            )}
          {person.you && (
            <Button
              variant="outline"
              onClick={() =>
                closeSettingsLayers(() => {
                  selectSettingsSection("account");
                  // After this window has given its focus back.
                  setTimeout(() => focusSection("account"));
                })
              }
            >
              {copy.self.account}
            </Button>
          )}
        </div>
        <div className="grid gap-3">
          {(person.may.includes("new_link") || roleAct) && (
            <div className="flex flex-wrap gap-3">
              {person.may.includes("new_link") && (
                <WaitingButton
                  ref={linkButton}
                  variant="outline"
                  busy={busy}
                  onPress={() => void newLink()}
                >
                  {busy && pressed === "link"
                    ? t.common.loading
                    : copy.link.button}
                </WaitingButton>
              )}
              {roleAct && (
                // Done, it is another button, which nobody has pressed yet.
                <Button
                  key={roleAct}
                  variant="outline"
                  className="h-auto max-w-full px-[16px] py-1.5 whitespace-normal"
                  disabled={busy}
                  onClick={(event) => {
                    asker.current = event.currentTarget;
                    acts.forget();
                    setChanging(roleAct);
                  }}
                >
                  {roleAct === "make_administrator"
                    ? copy.role.make
                    : copy.role.back}
                </Button>
              )}
            </div>
          )}
          {problemHere && <Refusal className="text-sm">{problemHere}</Refusal>}
          {person.may.includes("turn_on") && (
            <WaitingButton
              variant="outline"
              busy={busy && pressed === "turn_on"}
              onPress={() => void carry("turn_on")}
            >
              {busy && pressed === "turn_on" ? t.common.loading : copy.on}
            </WaitingButton>
          )}
          <Button disabled={busy} onClick={close}>
            {copy.done}
          </Button>
          {mayTurnOff && (
            <Button
              variant="destructive"
              disabled={busy}
              onClick={(event) => ask("turn_off", event.currentTarget)}
            >
              {copy.off.button}
            </Button>
          )}
          {person.may.includes("delete") && (
            <Button
              variant="destructive"
              disabled={busy}
              onClick={(event) => ask("delete", event.currentTarget)}
            >
              {copy.delete.button}
            </Button>
          )}
        </div>
        {changing === "new_link" && (
          <NewLinkQuestion
            person={person}
            acts={acts}
            returnFocus={askedFrom}
            onClose={() => setChanging(undefined)}
            onMade={onLink}
          />
        )}
        {changing === "change_name" && (
          <ChangeName
            person={person}
            busy={busy}
            error={problemWith(
              "rename",
              problem?.kind === "not_understood"
                ? copy.refused.nameIsAddress
                : copy.refused.name,
            )}
            refused={problem?.kind === "not_understood"}
            returnFocus={askedFrom}
            onTyped={acts.forget}
            onClose={() => {
              setChanging(undefined);
              acts.forget();
            }}
            onSave={(name) =>
              void acts
                .carry(person, "rename", { name })
                .then((done) => done && setChanging(undefined))
            }
          />
        )}
        {roleAct && changing === roleAct && (
          <RoleQuestion
            person={person}
            act={roleAct}
            passwords={begin.password}
            busy={busy}
            problem={problem}
            returnFocus={askedFrom}
            onTyped={acts.forget}
            onClose={() => {
              setChanging(undefined);
              acts.forget();
            }}
            onConfirm={(ownPassword) => void changeRole(roleAct, ownPassword)}
          />
        )}
        {asking?.act === "turn_off" && mayTurnOff && (
          <ActionDialog
            {...question}
            title={copy.off.title(full)}
            confirm={copy.off.confirm}
            onConfirm={() => void carry("turn_off")}
          >
            <p>{copy.off.signedOut(name)}</p>
            <p>{copy.off.kept(!!seats)}</p>
            {shared > 0 && <p>{copy.off.synths(name, shared)}</p>}
            {person.sign_in === "company" && (
              <p>
                {begin.company?.name ? (
                  <WholeName
                    name={begin.company.name}
                    text={(signIn) => copy.off.closeAt(name, signIn)}
                  />
                ) : (
                  copy.off.closeCompany(name)
                )}
              </p>
            )}
            {problem && (
              <Refusal>{problemWith("turn_off", copy.refused.off)}</Refusal>
            )}
          </ActionDialog>
        )}
        {asking?.act === "delete" && asking.nothing === nothing && (
          <ActionDialog
            {...question}
            title={copy.delete.title(full)}
            confirm={nothing ? copy.delete.button : copy.delete.confirm}
            onConfirm={() => void carry("delete")}
          >
            {nothing ? (
              <p>
                {person.sign_in === "company"
                  ? copy.delete.unusedCompany(name)
                  : copy.delete.unused(name)}
                {person.link && copy.delete.linkStops(name)}
              </p>
            ) : (
              <>
                <p>
                  {copy.delete.goes(name, !!seats)}
                  <strong>{copy.delete.forGood}</strong>
                </p>
                <p>{copy.delete.stays(name)}</p>
              </>
            )}
            {deleteProblem && <Refusal>{deleteProblem}</Refusal>}
          </ActionDialog>
        )}
      </DialogContent>
    </Dialog>
  );
}
