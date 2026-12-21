import { readRefusalEnvelope } from "@/core/file-areas/storage-state";

/** A run refused because no model can be offered, read by its code only. */
export function isNoModelRefusal(error: unknown): boolean {
  const envelope = readRefusalEnvelope(error);
  return envelope?.status === 409 && envelope.data.code === "no_model";
}
