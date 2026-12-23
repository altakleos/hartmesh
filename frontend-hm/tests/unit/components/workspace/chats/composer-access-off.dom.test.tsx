import { Client } from "@langchain/langgraph-sdk/client";
import { afterEach, describe, expect, it, rs } from "@rstest/core";
import { cleanup, render, screen } from "@testing-library/react";

import { ComposerStatus } from "@/components/workspace/chats/composer-status";
import { I18nContext } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";
import { classifyComposerSendFailure } from "@/core/threads/hooks";

afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
  window.history.replaceState({}, "", "/");
});

/** What the chat client throws when the gateway refuses a message. */
async function refusedSend(code: string): Promise<unknown> {
  const client = new Client({
    apiUrl: "http://localhost/api/langgraph",
    callerOptions: {
      maxRetries: 0,
      fetch: async () =>
        new Response(
          JSON.stringify({ detail: { code, message: "INTERNAL" } }),
          { status: 401 },
        ),
    },
  });
  try {
    // Asking for the first part of the answer is what sends the message.
    await client.runs.stream("thread-1", "lead_agent", {}).next();
  } catch (error) {
    return error;
  }
  throw new Error("the send was not refused");
}

async function signInLink(code: string) {
  window.history.replaceState({}, "", "/workspace/chats/thread-1");
  render(
    <I18nContext.Provider
      value={{ locale: "en-US", setLocale: () => undefined, t: enUS }}
    >
      <ComposerStatus
        failure={classifyComposerSendFailure(await refusedSend(code))}
        violations={[]}
        dismissFiles={() => undefined}
        newChatHref="/workspace/chats/new"
        retry={() => undefined}
      />
    </I18nContext.Provider>,
  );
  expect(screen.getByRole("alert").textContent).toContain(
    enUS.composer.signedOut,
  );
  return screen
    .getByRole("link", { name: enUS.composer.signIn })
    .getAttribute("href");
}

const signIn = `/login?next=${encodeURIComponent("/workspace/chats/thread-1")}`;

describe("a message refused at the composer", () => {
  it.each(["account_disabled", "new_link"])(
    "leads to the sign-in page with the reason the server gave (%s)",
    async (code) => {
      expect(await signInLink(code)).toBe(`${signIn}&error=${code}`);
    },
  );

  it("leads to the plain sign-in page for any other refusal", async () => {
    expect(await signInLink("token_invalid")).toBe(signIn);
  });
});
