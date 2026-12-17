import { InstanceApiError } from "@/core/agent-instances/api";

// A denied read must replace any cached value. Otherwise a later network
// failure can expose it again by changing only the query's most recent error.
export async function readAccessible<T>(read: Promise<T>): Promise<T | null> {
  try {
    return await read;
  } catch (error) {
    if (error instanceof InstanceApiError && [403, 404].includes(error.status))
      return null;
    throw error;
  }
}
