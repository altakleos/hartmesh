"use client";

import { Button } from "@/components/ui/button";
import {
  leadingSentence,
  withoutSentence,
  withSentence,
} from "@/core/agent-instances/added-sentence";
import { useI18n } from "@/core/i18n/hooks";

import { useSynthStartCopy } from "./use-synth-start-copy";

/** Says that a shared synth's instructions begin with a sentence, and takes it out or puts it back. */
export function AddedSentence({
  value,
  onChange,
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  const { locale } = useI18n();
  const copy = useSynthStartCopy().sentence;
  const sentence = leadingSentence(value);
  return (
    <div className="border-primary space-y-1 border-l-[3px] pl-3 text-[13px] leading-5 wrap-anywhere">
      {sentence ? (
        <>
          <p>{copy.added}</p>
          <p>{copy.quoted(sentence)}</p>
          <p className="text-muted-foreground">{copy.canSlip}</p>
        </>
      ) : (
        <p>{copy.missing}</p>
      )}
      <Button
        type="button"
        variant="link"
        className="h-auto min-h-(--control-target-size) max-w-full justify-start px-0 text-left whitespace-normal underline"
        disabled={disabled}
        onClick={() =>
          onChange(
            sentence ? withoutSentence(value) : withSentence(value, locale),
          )
        }
      >
        {sentence ? copy.takeOut : copy.add}
      </Button>
    </div>
  );
}
