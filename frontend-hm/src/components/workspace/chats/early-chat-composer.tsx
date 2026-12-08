import { ArrowUpIcon } from "lucide-react";
import type { RefObject } from "react";

import { Button } from "@/components/ui/button";
import { useProductName } from "@/core/i18n/context";
import { useI18n } from "@/core/i18n/hooks";

export type EarlyDraft = {
  text: string;
  start: number;
  end: number;
  direction: "forward" | "backward" | "none";
  focused: boolean;
};

export function EarlyChatComposer({
  input,
}: {
  input: RefObject<HTMLTextAreaElement | null>;
}) {
  const { t } = useI18n();
  const product = useProductName();
  return (
    <>
      <div className="bg-surface border-control rounded-[var(--composer-radius)] border px-3 py-2">
        <textarea
          ref={input}
          data-message-box
          aria-label={t.composer.message}
          placeholder={t.composer.placeholder}
          rows={2}
          className="block w-full resize-none bg-transparent px-1 py-1"
        />
        <div className="mt-1 flex items-center justify-end">
          <Button
            className="size-11 rounded-full"
            size="icon"
            disabled
            aria-label={t.inputBox.send}
            aria-describedby="early-composer-explanation"
          >
            <ArrowUpIcon />
          </Button>
        </div>
      </div>
      <p
        id="early-composer-explanation"
        className="text-muted-foreground mt-2 text-center text-sm"
      >
        {t.newChat.waitingToSend(product)}
      </p>
    </>
  );
}
