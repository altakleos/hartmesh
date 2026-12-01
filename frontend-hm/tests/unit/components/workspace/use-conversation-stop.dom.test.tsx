import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";

const auth = rs.hoisted(() => ({ id: "reader", permissions: ["runs:cancel"] }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { ...auth, system_role: "user" } }),
}));

import {
  useConversationStop,
  type ConversationStopOptions,
} from "@/components/workspace/chats/use-conversation-stop";
import { I18nProvider } from "@/core/i18n/context";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID } from "../../../fixtures/synth";

const stopStream = rs.fn<() => Promise<void>>();
function options(
  overrides: Partial<ConversationStopOptions> = {},
): ConversationStopOptions {
  return {
    threadId: "thread",
    binding: {
      id: SYNTH_ID,
      name: "Nova",
      status: "active",
      requester_id: "kim",
    },
    detail: synthDetail({ access: "shared", owner_id: "kim" }),
    kind: "conversation",
    legacy: false,
    streaming: true,
    stopStream,
    ...overrides,
  };
}
function show(initialProps = options()) {
  return renderHook(useConversationStop, {
    initialProps,
    wrapper: ({ children }) => (
      <I18nProvider initialLocale="en-US">{children}</I18nProvider>
    ),
  });
}
beforeEach(() => {
  auth.id = "reader";
  auth.permissions = ["runs:cancel"];
  stopStream.mockReset().mockResolvedValue();
});
afterEach(cleanup);

test("a person in the conversation stops a reply another person asked for", async () => {
  const view = show();
  expect(view.result.current.allowed).toBe(true);
  await act(() => view.result.current.stop());
  expect(stopStream).toHaveBeenCalledTimes(1);
  expect(view.result.current.message).toBeNull();
});
test("an assignment is stopped by who started it and by the owner, and by nobody else", () => {
  const activity = {
    assignments: [
      {
        work_id: "work",
        objective: "Review the guide",
        requester_id: "starter",
        started_at: "2026-11-01T00:00:00Z",
      },
    ],
    last_active_at: null,
    open_conversations: 0,
  };
  const shared = options({
    kind: "assignment",
    detail: synthDetail({ access: "shared", owner_id: "kim", activity }),
  });
  const view = show(shared);
  expect(view.result.current.allowed).toBe(false);
  auth.id = "starter";
  view.rerender({ ...shared });
  expect(view.result.current.allowed).toBe(true);
  auth.id = "owner-1";
  view.rerender({ ...shared, detail: synthDetail({ activity }) });
  expect(view.result.current.allowed).toBe(true);
});
test("a person without the permission to cancel, or whose synth is not known, stops nothing", async () => {
  auth.permissions = ["runs:read"];
  const view = show();
  expect(view.result.current.allowed).toBe(false);
  await act(() => view.result.current.stop());
  auth.permissions = ["runs:cancel"];
  view.rerender(options({ detail: null }));
  expect(view.result.current.allowed).toBe(false);
  await act(() => view.result.current.stop());
  expect(stopStream).not.toHaveBeenCalled();
});
test("a failed stop says so and can be tried again", async () => {
  stopStream.mockRejectedValueOnce(new TypeError("private transport"));
  const view = show();
  await act(() => view.result.current.stop());
  expect(view.result.current.message).toBe(enUS.agentInstances.operationError);
  await act(() => view.result.current.stop());
  expect(stopStream).toHaveBeenCalledTimes(2);
  await waitFor(() => expect(view.result.current.message).toBeNull());
});
test("repeated clicks send one stop, and a late answer stays out of the next conversation", async () => {
  let reject!: (error: Error) => void;
  stopStream.mockImplementation(
    () =>
      new Promise((_resolve, fail) => {
        reject = fail;
      }),
  );
  const view = show();
  let pending!: Promise<void>;
  act(() => {
    pending = view.result.current.stop();
    void view.result.current.stop();
  });
  expect(stopStream).toHaveBeenCalledTimes(1);
  expect(view.result.current.busy).toBe(true);
  view.rerender(options({ threadId: "other" }));
  await act(async () => {
    reject(new Error("late"));
    await pending;
  });
  expect(view.result.current.busy).toBe(false);
  expect(view.result.current.message).toBeNull();
});
test("ordinary chats retain their Stop while an unresolved binding never gains it", async () => {
  const props = options({ binding: null, detail: null, kind: null });
  const view = show({ ...props, legacy: true });
  expect(view.result.current.allowed).toBe(true);
  await act(() => view.result.current.stop());
  expect(stopStream).toHaveBeenCalledTimes(1);
  view.rerender(props);
  expect(view.result.current.allowed).toBe(false);
});
