"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "@/core/auth/AuthProvider";

import {
  type Account,
  type AccountRefusal,
  type Accounts,
  AccountRefused,
  carryOut,
  readAccounts,
} from "./accounts";

export type ActProblem = {
  id: string;
  act: "turn_off" | "turn_on";
  kind: AccountRefusal | "unsaved" | "unread";
  /** What the account was then. Once it changes, nothing of this holds. */
  state: Account["state"];
};

/** Differs once somebody changed whether the account works. */
const stamp = (person?: Account) =>
  JSON.stringify([person?.state, person?.last_change]);

/** The accounts of this installation, and the acts on them. */
export function useAccounts() {
  const { user, refreshUser } = useAuth();
  const client = useQueryClient();
  const queryKey = ["accounts", user?.id, user?.system_role];
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<ActProblem | null>(null);
  // An act nobody knows the end of keeps its id for the next press, so that it
  // is done once: until the list shows it done, or the account changed since.
  const open = useRef<{
    id: string;
    act: ActProblem["act"];
    actId: string;
    before: string;
    lost?: boolean;
  }>(null);
  const uncertain = problem?.kind === "unsaved" || problem?.kind === "unread";
  const query = useQuery({
    queryKey,
    // Null stands for a lost administrator role. A failed read keeps it, so
    // the old rows cannot come back that way.
    queryFn: async ({ signal }): Promise<Accounts | null> => {
      const sent = open.current;
      try {
        const accounts = await readAccounts(sent?.actId, signal);
        const now = accounts.people.find(({ id }) => id === sent?.id);
        if (
          sent?.lost &&
          sent === open.current &&
          (accounts.act?.done || stamp(now) !== sent.before)
        ) {
          open.current = null;
          setProblem(null);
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
  async function carry(person: Account, act: ActProblem["act"]) {
    if (busy) return false;
    const { id } = person;
    const last = open.current;
    const actId =
      last?.id === id && last.act === act ? last.actId : crypto.randomUUID();
    const sent = { id, act, actId, before: stamp(person) };
    open.current = sent;
    setBusy(true);
    setProblem(null);
    const outcome = await carryOut(id, act, actId);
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
            people: now.people.map((row) =>
              row.id === id ? (outcome.person ?? row) : row,
            ),
          }),
      );
    } else {
      if (outcome.kind === "refused" && outcome.code === "not_allowed")
        client.setQueryData(queryKey, null);
      setProblem({
        id,
        act,
        kind: outcome.kind === "refused" ? outcome.code : outcome.kind,
        state: person.state,
      });
    }
    setBusy(false);
    void client.invalidateQueries({ queryKey });
    void client.invalidateQueries({ queryKey: ["features"] });
    return outcome.kind === "done";
  }

  return {
    ...query,
    barred,
    busy,
    problem,
    forget: () => setProblem(null),
    carry,
  };
}
