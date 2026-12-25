"use client";

import { Bot } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";

export function FirstSynthOffer({
  start = false,
  create,
  dismiss,
}: {
  /** Creating a synth begins with what it should do. */
  start?: boolean;
  create: () => void;
  dismiss: () => void;
}) {
  const { t } = useI18n();
  const copy = t.synths.firstOffer;
  return (
    <div
      className="bg-accent flex w-full min-w-0 items-start gap-3 rounded-xl p-3 text-[15px] leading-6"
      data-testid="first-synth-offer"
    >
      <Bot className="text-primary mt-0.5 size-[18px] shrink-0" aria-hidden />
      <div className="min-w-0 space-y-2">
        <p>
          <strong className="font-bold">{copy.question}</strong>{" "}
          {start ? t.synths.begin.introduction : copy.description}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="outline"
            className="min-h-11 text-[15px] shadow-none md:min-h-(--control-target-size)"
            onClick={create}
          >
            {copy.create}
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="min-h-11 text-[15px] md:min-h-(--control-target-size)"
            onClick={dismiss}
          >
            {copy.dismiss}
          </Button>
        </div>
      </div>
    </div>
  );
}
