"use client";

import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { useAIModels, useSlow } from "@/core/ai-models/hooks";
import { useAuth } from "@/core/auth/AuthProvider";
import { useChannelProviders } from "@/core/channels/hooks";
import { isOn } from "@/core/channels/provider-state";
import { selectAgentInstances } from "@/core/features/api";
import { useBranding, useFeatures } from "@/core/features/hooks";
import { useI18n } from "@/core/i18n/hooks";
import { type WhoBlock, useWhoCanSee } from "@/core/who-can-see/api";

import { useCompanySetupCopy } from "../company-setup/copy";

import { CompanyList } from "./ai-models/company-list";
import { Notice } from "./ai-models/notice";
import { openSectionOver } from "./settings-dialog-store";
import { takeWantedPart } from "./who-can-see";

function Part({
  id,
  title,
  children,
}: {
  id?: string;
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-2">
      <h3 id={id} tabIndex={id ? -1 : undefined} className="font-semibold">
        {title}
      </h3>
      {children}
    </div>
  );
}

function AIModelsPart() {
  const { copy, product } = useCompanySetupCopy();
  const { user } = useAuth();
  const administrator = user?.system_role === "admin";
  const { providerLabel } = useBranding({ enabled: administrator });
  const models = useAIModels();
  // Said only where it is known that no model of the company's own is in use.
  const chosen = models.data?.models.rows.every(
    (row) => !row.on || row.asked[0]?.kind !== "company",
  );
  return (
    <Part id="who-ai-models" title={copy.who.models}>
      <p>
        {administrator && chosen
          ? copy.who.then(
              copy.who.modelsText(product),
              copy.who.chose(providerLabel!),
            )
          : copy.who.modelsText(product)}
      </p>
    </Part>
  );
}

/** What the page says while the server doesn't word it. */
function Released() {
  const { copy } = useCompanySetupCopy();
  const { user } = useAuth();
  const administrator = user?.system_role === "admin";
  const { providerLabel } = useBranding({ enabled: administrator });
  const synths = useFeatures(selectAgentInstances).data?.enabled === true;
  const reader = administrator ? "administrator" : "person";
  // Every chat app of this list can be used in a group. A person's own Telegram
  // bot, which is private, is not in it.
  const inGroups = useChannelProviders().providers.some(isOn);
  return (
    <>
      <Part title={copy.who.chats}>
        <p>
          {inGroups
            ? copy.who.then(copy.who.chatsText[reader], copy.who.inGroups)
            : copy.who.chatsText[reader]}
        </p>
      </Part>
      <Part title={copy.who.kept}>
        <p>
          {administrator
            ? copy.who.keptByProvider(providerLabel!)
            : copy.who.keptText}
        </p>
      </Part>
      {synths && (
        <Part title={copy.who.synths}>
          <p>{copy.who.synthsText[reader]}</p>
        </Part>
      )}
      <AIModelsPart />
    </>
  );
}

function Block({ block, speaking }: { block: WhoBlock; speaking: boolean }) {
  switch (block.kind) {
    case "text":
      return (
        <p>
          {block.pieces.map(({ text, strong }, index) =>
            strong ? (
              <strong key={index}>
                <bdi>{text}</bdi>
              </strong>
            ) : (
              text
            ),
          )}
        </p>
      );
    case "handling":
      return block.state === "countries" ? (
        // Not a sign that all is well: only what the companies say.
        <div className="bg-accent rounded-lg p-3">
          <p className="font-semibold">{block.title}</p>
          <p>{block.text}</p>
        </div>
      ) : (
        <Notice title={block.title}>{block.text && <p>{block.text}</p>}</Notice>
      );
    case "companies":
      return <CompanyList companies={block.companies} />;
    case "note":
      return <p className="text-muted-foreground text-xs">{block.text}</p>;
    case "open_ai_models":
      return (
        <Button
          type="button"
          variant="outline"
          className="h-auto max-w-full whitespace-normal"
          onClick={() => openSectionOver("aiModels")}
        >
          {block.text}
        </Button>
      );
    case "rows":
      return (
        <ul className="border-border divide-border divide-y rounded-lg border">
          {block.rows
            .filter((row) => speaking || !row.speaking)
            .map(({ title, text }) => (
              <li key={title} className="p-3">
                <p className="font-semibold">{title}</p>
                <p className="text-muted-foreground text-xs">{text}</p>
              </li>
            ))}
        </ul>
      );
  }
}

/** Who can see what: promises, so each sentence holds in the product. */
export function WhoCanSeePage() {
  const { copy } = useCompanySetupCopy();
  const { t } = useI18n();
  const page = useWhoCanSee();
  const slow = useSlow(page.isFetching);
  const loaded = !!page.data && !page.isError;
  const [again, setAgain] = useState(false);
  const text = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!loaded) return;
    // The button that was pressed is gone: go on where the text begins.
    if (again) text.current?.focus();
    setAgain(false);
    const part = takeWantedPart();
    const heading = part && document.getElementById(`who-${part}`);
    if (!heading) return;
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: "start" });
  }, [loaded, again]);
  // While it is asked for again the button stays, and the focus with it.
  if (page.isError || (again && !page.data))
    return (
      <div role="alert">
        <Notice title={page.isFetching ? copy.who.loading : copy.who.failed}>
          <Button
            type="button"
            variant="outline"
            // Not disabled: that would take the focus away while it loads.
            aria-disabled={page.isFetching}
            onClick={() => {
              if (page.isFetching) return;
              setAgain(true);
              void page.refetch();
            }}
          >
            {t.aiModels.load.retry}
          </Button>
        </Notice>
      </div>
    );
  if (!page.data)
    return (
      <p role="status" className="text-muted-foreground text-sm">
        {slow ? t.aiModels.load.slow : copy.who.loading}
      </p>
    );
  const { speaking } = page.data;
  // A heading over nothing would leave a question.
  const parts = page.data.parts?.filter(({ blocks }) =>
    blocks.some(
      (block) =>
        block.kind !== "rows" ||
        block.rows.some((row) => speaking || !row.speaking),
    ),
  );
  return (
    // Mostly nothing here is pressed: the text takes the focus itself, so that
    // Tab goes on from the title and the keys scroll it.
    <div
      ref={text}
      tabIndex={0}
      role="region"
      aria-label={copy.whoTitle}
      className="focus-visible:outline-ring space-y-5 rounded-sm text-sm [overflow-wrap:anywhere]"
    >
      {parts ? (
        parts.map(({ id, title, blocks }) => (
          <Part key={id} id={`who-${id}`} title={title}>
            {blocks.map((block, index) => (
              <Block key={index} block={block} speaking={speaking} />
            ))}
          </Part>
        ))
      ) : (
        <Released />
      )}
    </div>
  );
}
