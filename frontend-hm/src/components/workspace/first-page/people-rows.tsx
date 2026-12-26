import { Building2Icon, ChevronRightIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useRef } from "react";
import { toast } from "sonner";

import * as api from "@/core/agent-instances/api";
import type { CompanyRow, SynthRow } from "@/core/first-page/rows";
import { nameList } from "@/core/i18n/name-list";
import { pictureOf } from "@/core/telegram-bots/picture";
import { cn } from "@/lib/utils";

import { ConversationActionRow } from "../chats/conversation-action-row";
import { useCompanySetupCopy } from "../company-setup/copy";

import { NARROW_ROW, ROW_CLASS } from "./released-rows";

const TILE =
  "bg-primary/10 text-primary grid size-9 shrink-0 place-items-center rounded-lg text-sm";
const MORE = <ChevronRightIcon className="text-muted-foreground size-4" />;

/** The synths somebody shares with this person, above the other rows. */
export function SynthRows({
  synths,
  disabled,
}: {
  synths: readonly SynthRow[];
  disabled: boolean;
}) {
  const { copy } = useCompanySetupCopy();
  const router = useRouter();
  // One conversation for each synth, however often the row is pressed.
  const creations = useRef(new Map<string, string>());
  async function open(id: string) {
    const operation = creations.current.get(id) ?? api.operationID();
    creations.current.set(id, operation);
    try {
      const chat = await api.createInstanceConversation(id, operation);
      router.push(`/workspace/chats/${encodeURIComponent(chat.thread_id)}`);
    } catch (error) {
      if (error instanceof api.InstanceApiError) creations.current.delete(id);
      toast.error(copy.notOpened);
    }
  }
  return synths.map((synth) => (
    <ConversationActionRow
      key={synth.key}
      data-theme-part="card"
      className={cn(ROW_CLASS, NARROW_ROW)}
      icon={
        <span aria-hidden data-theme-part="tile" className={TILE}>
          {pictureOf(synth.name, synth.id).initials}
        </span>
      }
      trailing={MORE}
      detail={copy.shares(synth.owner)}
      disabled={disabled}
      onClick={() => void open(synth.id)}
    >
      {synth.name}
    </ConversationActionRow>
  ));
}

/** The administrators' way to the page for setting the company up. */
export function CompanyRowLink({ company }: { company: CompanyRow }) {
  const { copy, product, locale } = useCompanySetupCopy();
  const router = useRouter();
  const list = (names: string[]) => nameList(names, locale);
  const done = [
    ...(company.services?.length
      ? [copy.rowConnected(list(company.services))]
      : []),
    ...((company.people ?? 0) > 1 ? [copy.rowPeople(company.people!)] : []),
  ];
  const second = done.length
    ? done.join(" · ")
    : company.apps?.length
      ? copy.on(list(company.apps), company.apps.length)
      : // Where nothing could be read, nothing is claimed.
        company.services && company.apps && company.people !== null
        ? copy.rowNothing
        : undefined;
  return (
    <ConversationActionRow
      icon={
        <span
          aria-hidden
          className={cn(TILE, "bg-muted text-muted-foreground")}
        >
          <Building2Icon className="size-4" />
        </span>
      }
      trailing={MORE}
      detail={second}
      onClick={() => router.push("/workspace/setup")}
      // Not one of the list's rows: a line sets it apart.
      className={cn(
        "border-border rounded-none border-t px-3 py-3 font-semibold [&_span>span]:font-normal",
        NARROW_ROW,
      )}
    >
      {copy.title(product)}
    </ConversationActionRow>
  );
}
