"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";

import {
  type Account,
  type Act,
  type AccountRefusal,
  type Accounts,
  AccountRefused,
  type Change,
  type Deleted,
  carryOut,
  readAccounts,
  ROLE_ACTS,
} from "./accounts";
import { addPerson, type LinkOutcome, type MadeLink, makeLink } from "./links";

export type ActProblem = {
  /** Empty of somebody who is not there yet. */
  id: string;
  act: Act | "add" | "link";
  kind: AccountRefusal | "unsaved" | "unread" | "unseen" | "here";
  /** What the account was then. Once it changes, nothing of this holds. */
  state?: Account["state"];
  /** When the link was made that the person had then. */
  linkAt?: string | null;
};

/** What the list says above itself, once its row is gone. */
export type Told = {
  act: "delete" | "let_in";
  person: Pick<Account, "id" | "name" | "email">;
  /** Nobody had ever used the account. */
  unused: boolean;
};

/**
 * Differs once somebody changed what the act is about: the role, or whether the
 * account works, or is there.
 */
const stamp = (act: Act, person?: Account | Deleted) =>
  person && "state" in person
    ? JSON.stringify(
        ROLE_ACTS.some((one) => one === act)
          ? person.administrator
          : [person.state, person.last_change],
      )
    : person?.id;

const toldOf = (act: Act, person: Account | Deleted): Told | null =>
  act === "delete" || act === "let_in"
    ? {
        act,
        person,
        unused: "delete_loses" in person && person.delete_loses === "nothing",
      }
    : null;

/**
 * Whether the list agrees: a row that is still there will go, and somebody let
 * in can have been deleted once more. Several who were deleted can have had one
 * address, but only one account has it.
 */
const holds = ({ act, person }: Told, { people, deleted }: Accounts) =>
  act === "delete"
    ? !people.some(({ id }) => id === person.id)
    : !deleted.some(({ id }) => id === person.id) &&
      people.some(
        ({ email }) => email.toLowerCase() === person.email.toLowerCase(),
      );

/** The accounts of this installation, and the acts on them. */
export function useAccounts() {
  const { user, refreshUser } = useAuth();
  const client = useQueryClient();
  const queryKey = ["accounts", user?.id, user?.system_role];
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<ActProblem | null>(null);
  const [told, setTold] = useState<Told | null>(null);
  // An act nobody knows the end of keeps its id for the next press, so that it
  // is done once: until the list shows it done, or the account changed since.
  const open = useRef<{
    id: string;
    act: Act;
    actId: string;
    name?: string | null;
    before?: string;
    tells: Told | null;
    lost?: boolean;
  }>(null);
  // The addresses whose only link so far was lost with its answer, so nobody
  // sent it.
  const neverSeen = useRef(new Set<string>());
  const uncertain = problem?.kind === "unsaved" || problem?.kind === "unread";
  const query = useQuery({
    queryKey,
    // Null stands for a lost administrator role. A failed read keeps it, so
    // the old rows cannot come back that way.
    queryFn: async ({ signal }): Promise<Accounts | null> => {
      const sent = open.current;
      try {
        const accounts = await readAccounts(sent?.actId, signal);
        // An id can go from one list to the other.
        const rows: (Account | Deleted)[] =
          sent?.act === "let_in" ? accounts.deleted : accounts.people;
        const now = rows.find(({ id }) => id === sent?.id);
        if (
          sent?.lost &&
          sent === open.current &&
          (accounts.act?.done || stamp(sent.act, now) !== sent.before)
        ) {
          open.current = null;
          setProblem(null);
          // Late, and done all the same.
          if (accounts.act?.done && sent.tells && holds(sent.tells, accounts))
            setTold(sent.tells);
        }
        return accounts;
      } catch (error) {
        if (error instanceof AccountRefused && error.code === "not_allowed")
          return null;
        throw error;
      }
    },
    staleTime: 0,
    refetchOnMount: "always",
    refetchOnWindowFocus: "always",
    retry: (count, error) => count < 1 && !(error instanceof AccountRefused),
    refetchInterval: ({ state: { data } }) => {
      if (data === null) return false;
      const works = data?.people.map(({ work }) => work?.state);
      if (works?.includes("stopping")) return 3_000;
      return uncertain ? 5_000 : works?.includes("unconfirmed") && 15_000;
    },
  });
  const { refetch } = query;
  const barred = query.data === null;

  useEffect(() => {
    // A window can lose the front without being hidden, which nothing else sees.
    const read = () => void refetch({ cancelRefetch: false });
    window.addEventListener("focus", read);
    return () => window.removeEventListener("focus", read);
  }, [refetch]);
  useEffect(() => {
    if (barred) void refreshUser();
  }, [barred, refreshUser]);

  /** Whether it is done. What stands against it is in `problem`. */
  async function carry(person: Account | Deleted, act: Act, change?: Change) {
    if (busy) return false;
    const { id } = person;
    const name = change && "name" in change ? change.name : undefined;
    const last = open.current;
    const actId =
      last?.id === id && last.act === act && last.name === name
        ? last.actId
        : crypto.randomUUID();
    const tells = toldOf(act, person);
    const sent = { id, act, actId, name, before: stamp(act, person), tells };
    open.current = sent;
    setBusy(true);
    setProblem(null);
    setTold(null);
    const outcome = await carryOut(person, act, actId, change);
    open.current =
      outcome.kind === "done" || outcome.kind === "refused"
        ? null
        : { ...sent, lost: true };
    if (outcome.kind === "done") {
      // A read from before the act would bring the old state back.
      await client.cancelQueries({ queryKey });
      client.setQueryData<Accounts | null>(
        queryKey,
        (now) =>
          outcome.accounts ??
          (now && {
            ...now,
            // The seats are counted anew by the read that follows.
            people: [
              ...now.people.filter((row) => row.id !== id),
              ...(outcome.person ? [outcome.person] : []),
            ],
            deleted: now.deleted.filter((row) => row.id !== id),
          }),
      );
      setTold(tells);
    } else {
      if (outcome.kind === "refused" && outcome.code === "not_allowed")
        client.setQueryData(queryKey, null);
      setProblem({
        id,
        act,
        kind: outcome.kind === "refused" ? outcome.code : outcome.kind,
        ...("state" in person && { state: person.state }),
      });
    }
    setBusy(false);
    void client.invalidateQueries({ queryKey });
    void client.invalidateQueries({ queryKey: ["features"] });
    return outcome.kind === "done";
  }

  /** Its answer is given to who asked, and kept nowhere here. */
  async function forLink(
    start: () => Promise<LinkOutcome>,
    about: Omit<ActProblem, "kind">,
  ): Promise<MadeLink | null> {
    if (busy) return null;
    setBusy(true);
    setProblem(null);
    setTold(null);
    const outcome = await start();
    const made = outcome.kind === "made" ? outcome.link : null;
    if (outcome.kind !== "made") {
      if (outcome.kind === "refused" && outcome.code === "not_allowed")
        client.setQueryData(queryKey, null);
      setProblem({
        ...about,
        kind: outcome.kind === "refused" ? outcome.code : outcome.kind,
      });
    }
    setBusy(false);
    void client.invalidateQueries({ queryKey });
    void client.invalidateQueries({ queryKey: ["features"] });
    return made;
  }
  const add = (email: string, name: string) =>
    forLink(
      async () => {
        const address = email.trim().toLowerCase();
        const known = query.data?.people.some(
          (row) => row.email.toLowerCase() === address,
        );
        const sent = await addPerson(email, name);
        // It can still arrive when nobody could say what became of it.
        if (sent.kind === "made") neverSeen.current.delete(address);
        else if (sent.kind !== "refused" && !known)
          neverSeen.current.add(address);
        return sent;
      },
      { id: "", act: "add" },
    );
  async function newLink(person: Account, ownPassword?: string) {
    const { id, state } = person;
    const address = person.email.toLowerCase();
    const made = await forLink(
      async () => {
        const sent = await makeLink(person, crypto.randomUUID(), ownPassword);
        if (sent.kind === "unseen" && !person.link)
          neverSeen.current.add(address);
        return sent;
      },
      { id, act: "link", state, linkAt: person.link?.at ?? null },
    );
    if (!made) return null;
    const unsent = neverSeen.current.delete(address);
    return { ...made, another: made.another && !unsent };
  }

  return {
    ...query,
    barred,
    busy,
    problem,
    told: told && query.data && holds(told, query.data) ? told : null,
    /** Before something else is looked at. */
    forget: () => {
      setProblem(null);
      setTold(null);
    },
    carry,
    add,
    newLink,
  };
}
