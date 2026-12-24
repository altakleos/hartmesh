"use client";

import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from "react";

import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  leadingSentence,
  withoutSentence,
} from "@/core/agent-instances/added-sentence";
import { useI18n } from "@/core/i18n/hooks";
import { useIsMobile } from "@/hooks/use-mobile";

import { FieldError, MAX_BRIEF } from "./brief-step";
import { useSynthStartCopy } from "./use-synth-start-copy";

/** The instructions of a synth to be made. A phone shows their beginning until they are opened. */
export function SynthInstructions({
  value,
  onChange,
  help,
  field,
  placeholder,
  open = false,
  disabled = false,
}: {
  value: string;
  onChange: (value: string) => void;
  help: string;
  field: RefObject<HTMLTextAreaElement | null>;
  placeholder?: string;
  /** Shows the whole box at once, on a phone too. */
  open?: boolean;
  disabled?: boolean;
}) {
  const { t } = useI18n();
  const copy = useSynthStartCopy();
  const id = useId();
  const phone = useIsMobile();
  const [opened, setOpened] = useState(open);
  const pressed = useRef(false);
  const beginning = useRef<HTMLParagraphElement>(null);
  const tooLong = Array.from(value).length > MAX_BRIEF;
  const folded = phone && !opened && !tooLong;

  useLayoutEffect(() => {
    const shown = beginning.current;
    if (folded && shown && shown.scrollHeight <= shown.clientHeight)
      setOpened(true);
  }, [folded, value]);
  useLayoutEffect(() => {
    if (folded || !pressed.current) return;
    pressed.current = false;
    field.current?.focus({ preventScroll: true });
  }, [field, folded]);

  const helpText = (
    <p
      id={`${id}-help`}
      className="text-muted-foreground text-[13px] leading-5"
    >
      {help}
    </p>
  );
  if (folded)
    return (
      <div
        role="group"
        aria-labelledby={`${id}-label`}
        aria-describedby={`${id}-help`}
        className="space-y-2"
      >
        <p id={`${id}-label`} className="font-semibold">
          {copy.instructions}
        </p>
        {helpText}
        <div className="border-input bg-card space-y-1 rounded-xl border px-3 pt-3">
          <p
            ref={beginning}
            className="line-clamp-4 text-base wrap-anywhere whitespace-pre-line"
          >
            {leadingSentence(value) ? withoutSentence(value) : value}
          </p>
          <Button
            type="button"
            variant="link"
            className="h-auto min-h-(--control-target-size) max-w-full justify-start px-0 text-left whitespace-normal underline"
            disabled={disabled}
            onClick={() => {
              pressed.current = true;
              setOpened(true);
            }}
          >
            {copy.readRest}
          </Button>
        </div>
      </div>
    );
  return (
    <div className="space-y-2">
      <label className="block font-semibold" htmlFor={id}>
        {copy.instructions}
      </label>
      {helpText}
      <Textarea
        ref={field}
        id={id}
        rows={6}
        className="max-h-[60dvh] min-h-40 resize-y disabled:opacity-100"
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        aria-describedby={`${id}-help${tooLong ? ` ${id}-error` : ""}`}
        aria-invalid={tooLong}
        onChange={(event) => {
          setOpened(true);
          onChange(event.target.value);
        }}
      />
      {tooLong && (
        <FieldError id={`${id}-error`}>
          {t.agentInstances.create.briefTooLong}
        </FieldError>
      )}
    </div>
  );
}
