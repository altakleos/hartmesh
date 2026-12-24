import { useQuery } from "@tanstack/react-query";
import { z } from "zod";

import { fetch } from "@/core/api/fetcher";
import { getBackendBaseURL } from "@/core/config";
import { wholeDay } from "@/core/i18n/unbroken";

import { useAuth } from "./AuthProvider";

// A time that cannot be read is left out, not the link.
const time = z
  .string()
  .refine((value) => !Number.isNaN(Date.parse(value)))
  .nullable()
  .catch(null);
const linkSchema = z.object({
  id: z.string(),
  made_by: z.object({ kind: z.string(), name: z.string().nullish() }),
  made_at: time,
  state: z.string(),
  used_at: time,
  notice: z.boolean(),
});
const answerSchema = z.object({ links: z.array(linkSchema) });

/** A link made for the reader's own account, with which a password is chosen. */
export type OwnLink = z.infer<typeof linkSchema>;

/** The server has no such list for this person. */
export class NotOffered extends Error {}

async function call(path: string, init: RequestInit): Promise<OwnLink[]> {
  const response = await fetch(
    `${getBackendBaseURL()}/api/v1/auth/my-links${path}`,
    { cache: "no-store", ...init },
  );
  if (response.status === 403 || response.status === 404)
    throw new NotOffered();
  if (!response.ok) throw new Error(`Own links: ${response.status}`);
  return answerSchema.parse(await response.json()).links;
}

/** The person has read of exactly these. Gives the list as it is afterwards. */
export const confirmOwnLinks = (ids: string[]) =>
  call("/told", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ids }),
  });

export function useOwnLinks(enabled = true) {
  const { user } = useAuth();
  const queryKey = ["own-links", user?.id];
  const { data, isError, error, refetch } = useQuery({
    queryKey,
    queryFn: ({ signal }) => call("", { signal }),
    enabled,
    retry: (failures, reason) =>
      failures < 2 && !(reason instanceof NotOffered),
  });
  const offered = !(error instanceof NotOffered);
  return {
    queryKey,
    links: offered ? data : undefined,
    failed: isError,
    offered,
    refetch,
  };
}

/** The day, with the year only where it could be misread. */
export function linkDay(value: string, locale: string) {
  const day = new Date(value);
  const far = Math.abs(Date.now() - day.getTime()) > 200 * 86_400_000;
  return wholeDay(
    new Intl.DateTimeFormat(locale, {
      month: "long",
      day: "numeric",
      ...(far && { year: "numeric" }),
    }).format(day),
  );
}

export function linkTime(value: string, locale: string) {
  return new Intl.DateTimeFormat(locale, {
    hour: locale === "zh-CN" ? "2-digit" : "numeric",
    minute: "2-digit",
  }).format(new Date(value));
}

/** The day by its name, and then with the time, or else its date. */
export function linkMoment(
  value: string,
  locale: string,
  names: {
    today: (time: string) => string;
    yesterday: (time: string) => string;
  },
) {
  const day = new Date(value).toDateString();
  const today = new Date();
  const yesterday = new Date();
  yesterday.setDate(today.getDate() - 1);
  if (day === today.toDateString()) return names.today(linkTime(value, locale));
  if (day === yesterday.toDateString())
    return names.yesterday(linkTime(value, locale));
  return linkDay(value, locale);
}
