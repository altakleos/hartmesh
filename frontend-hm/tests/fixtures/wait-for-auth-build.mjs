// Both auth test apps read the same production build. Start the second one
// only when the first has completed its build and can serve requests.
import { setTimeout } from "node:timers/promises";

const url = process.env.E2E_AUTH_BUILD_FRONTEND_URL;
if (!url) throw new Error("E2E_AUTH_BUILD_FRONTEND_URL is required");

for (;;) {
  try {
    const response = await fetch(url, {
      redirect: "manual",
      signal: AbortSignal.timeout(2000),
    });
    await response.body?.cancel();
    break;
  } catch {
    await setTimeout(1000);
  }
}
