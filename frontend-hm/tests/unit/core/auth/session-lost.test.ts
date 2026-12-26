import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

import { expect, test } from "@rstest/core";

const source = path.resolve(__dirname, "../../../../src");

/** Who may name the sign-in page without ``sessionLost``, and why. */
const OTHERWISE: Record<string, string> = {
  "core/auth/types.ts": "makes the address",
  "core/auth/session-lost.ts": "is the way",
  "core/auth/AuthProvider.tsx": "drops what was kept in applyUser(null)",
  "components/workspace/chats/composer-status.tsx":
    "drops what was kept when it says that the session is gone",
  "components/workspace/redirect-to-login.tsx": "a page that loads without one",
  "app/artifacts/view/page.tsx": "the server, as the page loads",
};

test("no open page finds its session gone by a second way", () => {
  const found = readdirSync(source, { recursive: true, encoding: "utf8" })
    .filter((file) => /\.tsx?$/.test(file))
    .map((file) => file.split(path.sep).join("/"))
    .filter((file) =>
      /\bbuildLoginUrl\b/.test(readFileSync(path.join(source, file), "utf8")),
    );
  expect(found.sort()).toEqual(Object.keys(OTHERWISE).sort());
});
