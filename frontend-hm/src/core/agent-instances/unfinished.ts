import { z } from "zod";

import { safeLocalStorage } from "@/core/settings/local";

import type { CreateSynth } from "./synths";

const creation = z
  .object({
    creation_id: z.string().regex(/^[0-9a-f]{32}$/),
    name: z.string().min(1).max(128),
    sharing: z.enum(["private", "shared"]),
    brief: z.string().max(65_536),
    settings: z.record(z.string(), z.unknown()).optional(),
    job: z
      .object({
        id: z.string().regex(/^[a-z0-9-]{1,40}$/),
        digest: z.string().regex(/^[0-9a-f]{64}$/),
      })
      .strict()
      .optional(),
    needs: z
      .array(
        z.union([
          z
            .object({
              file: z.string().min(1).max(240),
              for: z.enum(["message", "library"]),
            })
            .strict(),
          z.object({ service: z.string().regex(/^[a-z0-9-]{1,40}$/) }).strict(),
          z.object({ time: z.string().min(1).max(240) }).strict(),
        ]),
      )
      .optional(),
    copy_of: z
      .string()
      .regex(/^[0-9a-f]{32}$/)
      .optional(),
  })
  .strict();

function key(userId: string) {
  return `deerflow.agent-instances.unfinished.${userId}`;
}

/** Kept so that an unfinished creation can be finished with the same request. */
export function rememberCreation(userId: string, request: CreateSynth) {
  return safeLocalStorage.setItem(key(userId), JSON.stringify(request));
}

export function readCreation(userId: string): CreateSynth | null {
  const raw = safeLocalStorage.getItem(key(userId));
  if (!raw) return null;
  try {
    const parsed = creation.safeParse(JSON.parse(raw));
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}

/** The id of a press whose outcome is not known, where this is the same request. */
export function earlierCreationID(
  userId: string,
  body: Omit<CreateSynth, "creation_id">,
): string | undefined {
  const earlier = readCreation(userId);
  if (!earlier) return;
  // Through the same schema, so that both name their fields in one order.
  const now = creation.safeParse({
    ...body,
    creation_id: earlier.creation_id,
  });
  return now.success && JSON.stringify(now.data) === JSON.stringify(earlier)
    ? earlier.creation_id
    : undefined;
}

export function matchesCreation(
  request: CreateSynth,
  entry: { name: string },
): boolean {
  return request.name === entry.name;
}

export function clearCreation(userId: string): boolean {
  return safeLocalStorage.removeItem(key(userId));
}
