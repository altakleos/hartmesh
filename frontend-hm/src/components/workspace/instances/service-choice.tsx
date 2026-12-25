"use client";

import { useQueryClient } from "@tanstack/react-query";
import type { RefObject } from "react";

import { ChangeServiceChoice } from "@/components/workspace/connections/service-choice";
import type { InstanceApiError } from "@/core/agent-instances/api";
import {
  chooseConnection,
  choosePersonalGrant,
  isManaged,
  type ConnectionList,
  type ManagedConnection,
  type PersonalGrant,
  type PersonalGrantList,
} from "@/core/agent-instances/connections";
import { readOnOtherList } from "@/core/agent-instances/needed-services";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  readAgain,
  refusal,
  useConnectionCopy,
} from "@/core/connections/hooks";
import type { ServiceChoices } from "@/core/connections/types";

interface Place {
  instance: { id: string; name: string };
  words: ServiceChoices;
  listKey: readonly unknown[];
  returnFocus: RefObject<HTMLElement | null>;
  onClose: () => void;
}

/** What is said where a synth's owner cannot have "with" for the company's account. */
export function useCompanyLimit() {
  const { copy } = useConnectionCopy();
  const { user } = useAuth();
  return user?.system_role === "admin"
    ? copy.company.choice.synth.limitForAdmin
    : copy.company.choice.synth.limit;
}

/** What a refused choice says, or a refused switch that came with one. */
export function useChoiceRefusal(name: string) {
  const { t, copy, fmt } = useConnectionCopy();
  const { user } = useAuth();
  const limit = useCompanyLimit();
  return (service: string, failure: InstanceApiError | undefined) => {
    const reason = failure?.reason;
    switch (reason) {
      case "not-available":
      case "unavailable":
        return t.synths.refusals[reason];
      case "not-switched-on":
      case "no-choice":
        return fmt(copy.synth.choice.refused[reason], { service, name });
      case "company-choice":
        return limit;
      case "removed":
        return fmt(copy.refusals["not-connected"]!, { service });
      default:
        return fmt(
          refusal(copy, reason, user?.system_role === "admin", failure?.extra),
          { service, name: service, vendor: service },
        );
    }
  };
}

/** For a person's own account that is switched on for a synth. */
export function ChangePersonalChoice({
  instance,
  row,
  listKey,
  ...place
}: Place & { row: PersonalGrant }) {
  const { copy, fmt } = useConnectionCopy(row.name);
  const client = useQueryClient();
  const refused = useChoiceRefusal(instance.name);
  return (
    <ChangeServiceChoice
      {...place}
      title={fmt(copy.synth.choice.title, { name: instance.name })}
      question={fmt(copy.synth.choice.question)}
      service={row.name}
      holds={row.choice ?? null}
      counts={() => copy.synth.choice.counts}
      read={() => {
        readOnOtherList(client, instance.id, "needed-services");
        return readAgain(client, listKey, (list: PersonalGrantList) => {
          const now = list.connections.find(
            ({ service_id }) => service_id === row.service_id,
          );
          return now?.granted ? now.choice : null;
        });
      }}
      save={(choice, signal) =>
        choosePersonalGrant(instance.id, row.service_id, choice, signal)
      }
      refused={(failure) => refused(row.name, failure)}
    />
  );
}

/** For a company connection that its owner switched on for a synth. */
export function ChangeSynthChoice({
  instance,
  row,
  listKey,
  ...place
}: Place & { row: ManagedConnection }) {
  const service = row.service_name ?? row.name;
  const { copy, fmt } = useConnectionCopy(service);
  const words = copy.company.choice.synth;
  const client = useQueryClient();
  const limit = useCompanyLimit();
  const refused = useChoiceRefusal(instance.name);
  return (
    <ChangeServiceChoice
      {...place}
      title={fmt(copy.synth.choice.title, { name: instance.name })}
      question={fmt(words.question, { name: instance.name })}
      service={service}
      holds={row.choice ?? null}
      limit={row.company_choice === "with" ? undefined : limit}
      counts={(value) => words[value]}
      read={() =>
        readAgain(client, listKey, (list: ConnectionList) => {
          const now = list.connections.find(
            (item) => isManaged(item) && item.id === row.id,
          );
          return now?.choice;
        })
      }
      save={(choice, signal) =>
        chooseConnection(instance.id, row.id, choice, signal)
      }
      refused={(failure) => refused(service, failure)}
    />
  );
}
