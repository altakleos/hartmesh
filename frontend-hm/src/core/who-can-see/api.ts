"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";

import { call } from "@/core/ai-models/api";
import { isAbsent } from "@/core/ai-models/where";
import { useAuth } from "@/core/auth/AuthProvider";
import { type FeaturesResponse, selectVoiceInput } from "@/core/features/api";
import {
  featuresKey,
  offersWhereTextGoes,
} from "@/core/features/where-text-goes";
import { useI18n } from "@/core/i18n/hooks";
import { getSpeechRecognitionConstructor } from "@/core/voice-input/speech-recognition";

/**
 * "Who can see what", in the server's words, for whoever reads it. The AI
 * answers from the same parts, so nothing is worded here.
 * Fields: `backend/docs/WHERE_TEXT_GOES.md`.
 */
const blockSchema = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("text"),
    pieces: z.array(z.object({ text: z.string(), strong: z.boolean() })),
  }),
  z.object({
    kind: z.literal("handling"),
    state: z.string(),
    title: z.string(),
    text: z.string(),
  }),
  z.object({
    kind: z.literal("companies"),
    companies: z.array(
      z.object({
        name: z.string(),
        from: z.string().nullable(),
        facts: z.array(z.tuple([z.string(), z.string()])),
      }),
    ),
  }),
  z.object({ kind: z.literal("note"), text: z.string() }),
  z.object({ kind: z.literal("open_ai_models"), text: z.string() }),
  z.object({
    kind: z.literal("rows"),
    rows: z.array(
      z.object({ title: z.string(), text: z.string(), speaking: z.boolean() }),
    ),
  }),
]);
const pageSchema = z.object({
  parts: z.array(
    z.object({
      id: z.string(),
      title: z.string(),
      blocks: z.array(blockSchema),
    }),
  ),
});

export type WhoBlock = z.infer<typeof blockSchema>;
export type WhoPart = z.infer<typeof pageSchema>["parts"][number];

export async function loadWhoCanSee(locale: string, signal?: AbortSignal) {
  const { parts } = await call(
    `/api/who-can-see?language=${encodeURIComponent(locale)}`,
    pageSchema,
    { signal },
  );
  return parts;
}

/**
 * Read anew each time the page opens and kept for no other: a switch changes
 * it at once. `parts` null: the server doesn't tell it.
 */
export function useWhoCanSee() {
  const { user } = useAuth();
  const { locale } = useI18n();
  const client = useQueryClient();
  const id = user?.id ?? null;
  const role = user?.system_role ?? null;
  return useQuery({
    queryKey: ["who-can-see", id, role, locale],
    queryFn: async ({ signal }) => {
      const offered = await offersWhereTextGoes(client, id, role);
      const parts =
        offered === false
          ? null
          : await loadWhoCanSee(locale, signal).catch((reason: unknown) => {
              if (offered === null && isAbsent(reason)) return null;
              throw reason;
            });
      // The browser's own dictation goes to whoever made the browser. Where the
      // server listens instead, that isn't so. The message box decides the same way.
      const features = client.getQueryData<FeaturesResponse>(
        featuresKey(id, role),
      );
      const speaking =
        !(features && selectVoiceInput(features)) &&
        getSpeechRecognitionConstructor(window) !== null;
      return { parts, speaking };
    },
    gcTime: 0,
    retry: 1,
  });
}
