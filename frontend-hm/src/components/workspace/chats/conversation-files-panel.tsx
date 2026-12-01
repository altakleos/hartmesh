"use client";

import { FolderOpenIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { AreaFiles } from "@/components/workspace/instances/area-files";
import type { RefusalReader } from "@/core/agent-instances/refusals";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { useI18n } from "@/core/i18n/hooks";

/** What people attached to a conversation and what the synth made in it. */
export function ConversationFilesPanel({
  synth,
  threadId,
  reader,
  changed,
}: {
  synth: SynthDetail;
  threadId: string;
  reader: RefusalReader;
  changed?: () => void;
}) {
  const { t } = useI18n();
  const copy = t.synths.files;
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button
        type="button"
        variant="ghost"
        size="sm"
        onClick={() => setOpen(true)}
      >
        <FolderOpenIcon aria-hidden />
        {t.agentInstances.tabs.files}
      </Button>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
          <SheetHeader>
            <SheetTitle>{copy.conversationTitle}</SheetTitle>
            <SheetDescription>
              {synth.sharing === "shared"
                ? copy.conversationNote(synth.name)
                : ""}
            </SheetDescription>
          </SheetHeader>
          <div className="px-4 pb-6">
            {open && (
              <AreaFiles
                key={threadId}
                synth={synth}
                area={{
                  kind: "conversation",
                  instance: synth.id,
                  thread: threadId,
                }}
                reader={reader}
                empty={copy.conversationEmpty(synth.name)}
                changed={changed}
              />
            )}
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
