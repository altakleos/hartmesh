"use client";

import { useLayoutEffect, useRef, useState, type RefObject } from "react";

import { ActionDialog } from "@/components/workspace/connections/parts";
import { ServiceChoiceFields } from "@/components/workspace/connections/service-choice";
import type { NeededService } from "@/core/agent-instances/needed-services";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type { SynthView } from "@/core/agent-instances/synths";
import { useAuth } from "@/core/auth/AuthProvider";
import { signIn } from "@/core/connections/api";
import {
  useConnectionAction,
  useConnectionCopy,
} from "@/core/connections/hooks";
import {
  choiceName,
  entryText,
  fillEntry,
} from "@/core/connections/presentation";
import type { ServiceChoice } from "@/core/connections/types";

import { AgentTransferRow } from "./agent-file-transfer";
import type { CardUploads } from "./job-files";
import { ServiceLimitNote } from "./service-limit-note";
import { useJobServicesCopy } from "./use-job-services-copy";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** What a person agrees to before leaving to sign in for one synth. */
export function ConnectForSynth({
  synth,
  row,
  uploads,
  reader,
  returnFocus,
  onTried,
  onClose,
}: {
  synth: Pick<SynthView, "id" | "name" | "sharing">;
  row: NeededService;
  /** Files that leaving now would lose: it waits for them. */
  uploads: CardUploads;
  reader: RefusalReader;
  returnFocus: RefObject<HTMLElement | null>;
  /** The sign-in was refused, or the page is about to be left for it. */
  onTried: () => void;
  onClose: () => void;
}) {
  const words = useJobServicesCopy();
  const copy = words.question;
  const { t, fmt, language, providerName } = useConnectionCopy(
    row.name,
    row.vendor,
  );
  const { user } = useAuth();
  const admin = user?.system_role === "admin";
  const { run, busy, error } = useConnectionAction(row.name, admin, row.vendor);
  const [choice, setChoice] = useState<ServiceChoice>("without");
  const outcome = useRef<HTMLParagraphElement>(null);
  useLayoutEffect(() => {
    // A small screen shows the end of the window only when it is scrolled.
    if (error) outcome.current?.scrollIntoView?.({ block: "nearest" });
  }, [error]);
  const card = useSynthStartCopy().card;
  // Those that came while this is open, once all of them are through.
  const [before] = useState(uploads.arrived.length);
  const given = uploads.underWay.length ? [] : uploads.arrived.slice(before);
  const refusal = useRef<HTMLDivElement>(null);
  const refusals = uploads.refused.length + Number(uploads.failed);
  useLayoutEffect(() => {
    // It stands above the choice, which the person may have scrolled to.
    if (refusals) refusal.current?.scrollIntoView?.({ block: "nearest" });
  }, [refusals]);
  const values = { service: row.name, product: t.pages.appName };
  const named = { name: synth.name };
  const less = choiceName(row.choices, "without", language, values);
  return (
    <ActionDialog
      title={fmt(copy.title)}
      confirm={fmt(copy.next)}
      busy={busy}
      disabled={uploads.underWay.length > 0}
      // There is something to read before the choice.
      atTitle
      returnFocus={returnFocus}
      onClose={onClose}
      onConfirm={() =>
        void run((signal) =>
          signIn(
            row.service_id,
            "personal",
            false,
            signal,
            undefined,
            row.choices ? choice : undefined,
            // Only where the question said that the service gets switched on.
            admin && row.state === "switched-off",
            synth.id,
          ),
        ).then(onTried)
      }
    >
      {/* First, since it says why the button below can't be pressed yet. */}
      {uploads.underWay.map(({ name, percentage }, index) => (
        <p key={index} className="[overflow-wrap:anywhere]">
          {name}
          {language === "zh" ? "：" : ": "}
          {t.agentInstances.files.uploading(Math.round(percentage))}
        </p>
      ))}
      {/* Not each percent: only that it is there, and what can be done now. */}
      <p role="status" className="sr-only">
        {given.length > 0 &&
          [...given.map(card.kept), card.goOn].join(
            language === "zh" ? "" : " ",
          )}
      </p>
      {(uploads.refused.length > 0 || uploads.failed) && (
        <div ref={refusal} className="scroll-m-1 space-y-2">
          {uploads.refused.map((file) => (
            <AgentTransferRow
              key={file.id}
              reader={reader}
              row={file}
              conversation
              // On its way out, a new upload would hold the window shut.
              disabled={busy}
              retry={() => uploads.retry(file.id)}
              remove={() => uploads.remove(file.id)}
            />
          ))}
          {uploads.failed && <p role="alert">{card.failed}</p>}
        </div>
      )}
      <p>
        {[
          fmt(copy.go),
          admin &&
            row.provider_app &&
            providerName &&
            fmt(copy.provider, { provider: providerName }),
        ]
          .filter(Boolean)
          .join(language === "zh" ? "" : " ")}
      </p>
      {/* It is for the whole company, so nobody gets to press without seeing it:
          the button stands below a text that scrolls on a small screen. */}
      {row.state === "switched-off" && <p>{fmt(copy.switchesOn)}</p>}
      <p>{fmt(copy.then, named)}</p>
      {synth.sharing === "shared" && <p>{fmt(words.colleagues, named)}</p>}
      <ServiceLimitNote synth={synth} row={row} />
      {row.choices && (
        <div className="space-y-2">
          <ServiceChoiceFields
            service={row.name}
            question={fmt(t.connections.synth.choice.question)}
            words={row.choices}
            value={choice}
            onChange={setChoice}
          />
          <p>
            {[
              fillEntry(entryText(row.choices.note, language) ?? "", values),
              fmt(copy.limit, { ...named, choice: less ?? "" }),
            ]
              .filter(Boolean)
              .join(language === "zh" ? "" : " ")}
          </p>
        </div>
      )}
      {error && (
        <p ref={outcome} role="alert">
          {error}
        </p>
      )}
    </ActionDialog>
  );
}
