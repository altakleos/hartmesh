import { forgetKeptDrafts } from "@/core/threads/kept-draft";

import { buildLoginUrl } from "./types";

/**
 * Every open page that finds its session gone leaves through here: what was
 * kept in the browser goes before the sign-in page is opened. A page that
 * loads without a session does not, see ``core/threads/kept-draft.ts``.
 */
export async function sessionLost(returnPath: string, refused?: unknown) {
  await forgetKeptDrafts();
  return buildLoginUrl(returnPath, refused);
}
