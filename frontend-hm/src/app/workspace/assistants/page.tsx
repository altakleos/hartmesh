import { redirect } from "next/navigation";

import { synthsAddress } from "@/core/agent-instances/addresses";

/** Bookmarks and older messages still point here. */
export default async function AssistantsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  redirect(synthsAddress(await searchParams));
}
