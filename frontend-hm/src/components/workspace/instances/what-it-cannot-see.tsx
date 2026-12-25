"use client";

import type { SynthNeed } from "@/core/agent-instances/synths";
import { useConnections } from "@/core/connections/hooks";
import { useI18n } from "@/core/i18n/hooks";

import { useSynthStartCopy } from "./use-synth-start-copy";

/** An English name that stands alone elsewhere, and here in the middle of a sentence. */
const insideSentence = (name: string) =>
  name.replace(/^(?:An?|The|Your)\b/, (word) => word.toLowerCase());

/** One line on what a new synth has no way to see, with the files and services its work is best done with. */
export function WhatItCannotSee({ needs }: { needs: SynthNeed[] }) {
  const { locale } = useI18n();
  const copy = useSynthStartCopy();
  const connections = useConnections(needs.some((need) => "service" in need));
  const services = connections.isError ? [] : connections.data?.services;
  const names = needs.flatMap((need) => {
    if ("file" in need)
      return locale === "zh-CN" ? need.file.zh : insideSentence(need.file.en);
    if (!("service" in need)) return [];
    // A service this company cannot use has no name here, and would only raise a question.
    return (
      services?.find((entry) => entry.service_id === need.service)?.name ?? []
    );
  });
  return (
    <p className="text-muted-foreground text-[13px] leading-5 wrap-anywhere">
      {copy.cannotSee}
      {names.length > 0 &&
        `${locale === "zh-CN" ? "" : " "}${copy.worksBest(new Intl.ListFormat(locale).format(names))}`}
    </p>
  );
}
