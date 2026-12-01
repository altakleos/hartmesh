import type { StorageSpace } from "@/core/spaces/api";

/**
 * The Space that holds Shared. The list names no Space as that one, so it is
 * known only where a person sees a single company Space.
 */
export function sharedSpaceOf(
  spaces: readonly Pick<StorageSpace, "id" | "custody" | "status">[],
  homeId: string | null,
): string | null {
  const company = spaces.filter(
    (space) =>
      space.custody.kind === "company" &&
      space.status === "active" &&
      space.id !== homeId,
  );
  return company.length === 1 ? company[0]!.id : null;
}
