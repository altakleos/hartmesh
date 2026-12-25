import type { QueryClient } from "@tanstack/react-query";

import { fetchFeatures, selectWhereTextGoes } from "./api";

/** The key all observers of the features share. */
export const featuresKey = (id: string | null, role: string | null) => [
  "features",
  id,
  role,
];

const AT_MOST_MS = 8_000;

/**
 * Availability of the routes about recipients. Null if the feature flags failed
 * to load; callers then try the route and take a 404 as unavailable.
 */
export async function offersWhereTextGoes(
  client: QueryClient,
  id: string | null,
  role: string | null,
): Promise<boolean | null> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      client
        .ensureQueryData({
          queryKey: featuresKey(id, role),
          queryFn: fetchFeatures,
        })
        .then(selectWhereTextGoes),
      new Promise<null>((resolve) => {
        timer = setTimeout(() => resolve(null), AT_MOST_MS);
      }),
    ]);
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}
