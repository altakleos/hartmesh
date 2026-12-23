import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "" }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", system_role: "admin" } }),
}));

import { fetch } from "@/core/api/fetcher";
import {
  useSpacesPageVisible,
  useWorkspacePresentation,
} from "@/core/features/hooks";

const answer = (ui?: object) =>
  Response.json({
    agents_api: { enabled: true },
    storage_spaces: { enabled: true },
    ui,
  });

function start() {
  const client = new QueryClient({
    defaultOptions: { queries: { retryDelay: 0 } },
  });
  const { result } = renderHook(
    () => ({ ...useWorkspacePresentation(), spaces: useSpacesPageVisible() }),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
  return { client, result };
}

beforeEach(() => void rs.mocked(fetch).mockReset());
afterEach(cleanup);

it("hides the technical screens until the server has said they are shown", async () => {
  let finish!: (response: Response) => void;
  rs.mocked(fetch).mockReturnValue(
    new Promise<Response>((resolve) => (finish = resolve)),
  );
  const { result } = start();
  expect(result.current).toMatchObject({
    technicalScreens: false,
    spaces: false,
    isLoading: true,
    unread: true,
  });
  await act(async () => finish(answer({ technical_screens: true })));
  await waitFor(() => expect(result.current.isLoading).toBe(false));
  expect(result.current).toMatchObject({
    technicalScreens: true,
    spaces: true,
    unread: false,
  });
});

it.each([
  ["off", { technical_screens: false }],
  // A Gateway from before the answer existed.
  ["the earlier profile alone", { profile: "developer" }],
  ["no presentation at all", undefined],
  ["something else", { technical_screens: "on" }],
])("hides them for an answer of %s", async (_name, ui) => {
  rs.mocked(fetch).mockResolvedValue(answer(ui));
  const { result } = start();
  await waitFor(() => expect(result.current.unread).toBe(false));
  expect(result.current).toMatchObject({
    technicalScreens: false,
    spaces: false,
  });
});

it("hides them when there is no answer, and says that there is none", async () => {
  rs.mocked(fetch).mockRejectedValue(new Error("Offline"));
  const { result } = start();
  await waitFor(() => expect(result.current.isLoading).toBe(false));
  expect(result.current).toMatchObject({
    technicalScreens: false,
    unread: true,
  });
});

it("keeps an answer through a later failure, which makes nothing else certain", async () => {
  rs.mocked(fetch).mockResolvedValue(answer({ technical_screens: true }));
  const { client, result } = start();
  await waitFor(() => expect(result.current.technicalScreens).toBe(true));
  rs.mocked(fetch).mockRejectedValue(new Error("Offline"));
  await act(() => client.invalidateQueries({ queryKey: ["features"] }));
  await waitFor(() => expect(result.current.unread).toBe(true));
  expect(result.current.technicalScreens).toBe(true);
});
