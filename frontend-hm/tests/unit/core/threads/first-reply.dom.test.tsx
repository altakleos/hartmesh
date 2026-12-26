import { afterEach, describe, expect, rs, test } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook, waitFor } from "@testing-library/react";

import { useFirstReply } from "@/core/threads/first-reply";

function read(answer: () => Promise<Response>) {
  rs.stubGlobal("fetch", rs.fn(answer));
  const client = new QueryClient();
  return renderHook(() => useFirstReply("sample-account", true), {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

afterEach(() => {
  cleanup();
  rs.unstubAllGlobals();
  localStorage.clear();
});

describe("useFirstReply", () => {
  test("knows a new person from a read that says so", async () => {
    const { result } = read(async () =>
      Response.json({ first_reply_completed: false }),
    );
    await waitFor(() => expect(result.current.isNewPerson).toBe(true));
    expect(result.current.isFirstVisit).toBe(true);
  });

  test("takes nobody for new where the read fails", async () => {
    for (const answer of [
      async () => new Response(null, { status: 503 }),
      async () => {
        throw new TypeError("offline");
      },
    ]) {
      const { result } = read(answer);
      // As released: what a first visit is offered stays.
      await waitFor(() => expect(result.current.isFirstVisit).toBe(true));
      expect(result.current.isNewPerson).toBe(false);
      cleanup();
    }
  });
});
