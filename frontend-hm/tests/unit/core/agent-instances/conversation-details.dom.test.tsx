import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  focusManager,
  onlineManager,
  QueryClient,
  QueryClientProvider,
} from "@tanstack/react-query";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";

const state = rs.hoisted(() => ({
  user: "reader",
  permissions: ["agents:read"],
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: state.user,
      system_role: "user",
      permissions: state.permissions,
    },
  }),
}));
rs.mock("@/core/agent-instances/api", () => {
  const actual = rs.requireActual<typeof api>("@/core/agent-instances/api");
  return { ...actual, getInstanceLifecycle: rs.fn() };
});
rs.mock("@/core/agent-instances/synths", () => {
  const actual = rs.requireActual<typeof synths>(
    "@/core/agent-instances/synths",
  );
  return { ...actual, getSynth: rs.fn(), getParticipants: rs.fn() };
});

import * as api from "@/core/agent-instances/api";
import {
  useConversationDetails,
  useConversationPeople,
} from "@/core/agent-instances/conversation-details";
import * as synths from "@/core/agent-instances/synths";
import { UnauthorizedError } from "@/core/api/errors";

import { synthDetail } from "../../../fixtures/synth";

const id = "a".repeat(32);
const detail = synthDetail({ name: "Researcher", generation: 1 });
const clients: QueryClient[] = [];
function show(
  instance: string | null = id,
  enabled = true,
  refreshKey = "idle",
) {
  const client = new QueryClient();
  clients.push(client);
  const initialProps: {
    instance: string | null;
    enabled: boolean;
    refreshKey: string;
    fullRefusal?: number;
  } = { instance, enabled, refreshKey };
  return renderHook(
    ({ instance, enabled, refreshKey, fullRefusal }) =>
      useConversationDetails(instance, { enabled, refreshKey, fullRefusal }),
    {
      initialProps,
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  );
}
beforeEach(() => {
  state.user = "reader";
  state.permissions = ["agents:read"];
  rs.mocked(synths.getParticipants).mockReset();
  rs.mocked(synths.getSynth).mockReset().mockResolvedValue(detail);
  rs.mocked(api.getInstanceLifecycle)
    .mockReset()
    .mockResolvedValue({ operations: [] });
});
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((client) => client.clear());
});
test("opens one current detail read and refreshes on reply transitions without duplicate initial requests", async () => {
  const view = show();
  await waitFor(() =>
    expect(view.result.current.detail?.name).toBe("Researcher"),
  );
  expect(synths.getSynth).toHaveBeenCalledTimes(1);
  view.rerender({ instance: id, enabled: true, refreshKey: "running" });
  await waitFor(() => expect(synths.getSynth).toHaveBeenCalledTimes(2));
  view.rerender({ instance: id, enabled: true, refreshKey: "idle" });
  await waitFor(() => expect(synths.getSynth).toHaveBeenCalledTimes(3));
});
test("a full-storage refusal clears only after a fresh reading confirms room", async () => {
  const room = {
    state: "available",
    workspace: "absent",
    files_full: false,
  } as const;
  rs.mocked(synths.getSynth).mockResolvedValueOnce({ ...detail, home: room });
  const view = show();
  await waitFor(() => expect(view.result.current.detail?.home).toEqual(room));
  view.rerender({
    instance: id,
    enabled: true,
    refreshKey: "idle",
    fullRefusal: 1,
  });
  await waitFor(() => expect(view.result.current.detail).toEqual(detail));
  expect(view.result.current.filesFull).toBe(true);
  rs.mocked(synths.getSynth).mockResolvedValue({
    ...detail,
    home: { ...room, files_full: true },
  });
  await act(async () => {
    await view.result.current.refresh();
  });
  expect(view.result.current.filesFull).toBe(true);
  rs.mocked(synths.getSynth).mockResolvedValue({ ...detail, home: room });
  await act(async () => {
    await view.result.current.refresh();
  });
  await waitFor(() => expect(view.result.current.filesFull).toBe(false));
});
test("an incomplete reading preserves a full Home until capacity is confirmed", async () => {
  rs.mocked(synths.getSynth).mockResolvedValueOnce({
    ...detail,
    home: { state: "available", workspace: "absent", files_full: true },
  });
  const view = show();
  await waitFor(() => expect(view.result.current.filesFull).toBe(true));
  await act(async () => {
    await view.result.current.refresh();
  });
  expect(view.result.current.filesFull).toBe(true);
  view.rerender({
    instance: "b".repeat(32),
    enabled: true,
    refreshKey: "idle",
  });
  await waitFor(() => expect(view.result.current.detail).toEqual(detail));
  expect(view.result.current.filesFull).toBe(false);
});
test.each([null, id])(
  "no agent detail is requested without an enabled current binding: %s",
  (instance) => {
    show(instance, false);
    expect(synths.getSynth).not.toHaveBeenCalled();
  },
);
test.each([
  [403, "forbidden"],
  [404, "not-found"],
  [503, "error"],
] as const)(
  "preserves status %s as %s instead of inventing withdrawal",
  async (status, expected) => {
    rs.mocked(synths.getSynth).mockRejectedValue(
      new api.InstanceApiError(status, "private"),
    );
    const view = show();
    // A 503 is tried again first.
    await waitFor(() => expect(view.result.current.status).toBe(expected), {
      timeout: 6_000,
    });
    expect(view.result.current.detail).toBeNull();
  },
  10_000,
);
test("reads lifecycle only for the owner of a paused synth", async () => {
  rs.mocked(synths.getSynth).mockResolvedValue({
    ...detail,
    status: "suspended",
  });
  const view = show();
  await waitFor(() =>
    expect(api.getInstanceLifecycle).toHaveBeenCalledTimes(1),
  );
  expect(view.result.current.pending).toBe(false);
  rs.mocked(api.getInstanceLifecycle).mockClear();
  rs.mocked(synths.getSynth).mockResolvedValue({
    ...detail,
    status: "suspended",
    access: "shared",
  });
  const other = show();
  await waitFor(() =>
    expect(other.result.current.detail?.access).toBe("shared"),
  );
  expect(api.getInstanceLifecycle).not.toHaveBeenCalled();
});
test("a conversation the person is no longer in answers as left, and any other failure does not", async () => {
  function people() {
    const client = new QueryClient();
    clients.push(client);
    return renderHook(() => useConversationPeople(id, "thread", true), {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    });
  }
  state.permissions = ["agents:read", "threads:read"];
  rs.mocked(synths.getParticipants).mockResolvedValue({
    kind: "conversation",
    requester_id: "reader",
    participants: [],
  } as never);
  const inside = people();
  await waitFor(() => expect(inside.result.current.kind).toBe("conversation"));
  expect(inside.result.current.left).toBe(false);
  rs.mocked(synths.getParticipants).mockRejectedValue(
    new api.InstanceApiError(503, "down"),
  );
  const down = people();
  await waitFor(() => expect(synths.getParticipants).toHaveBeenCalledTimes(2));
  expect(down.result.current.left).toBe(false);
  rs.mocked(synths.getParticipants).mockRejectedValue(
    new api.InstanceApiError(404, "gone", "unavailable"),
  );
  const left = people();
  await waitFor(() => expect(left.result.current.left).toBe(true));
  expect(left.result.current.people).toBeUndefined();
});
test.each(["active", "suspended"] as const)(
  "observed lifecycle completion refreshes authoritative status, including %s",
  async (status) => {
    const operation: api.LifecycleOperation = {
      operation_id: "observed-operation",
      generation: 1,
      action: "adopt",
      complete: false,
    };
    rs.mocked(synths.getSynth)
      .mockResolvedValueOnce({ ...detail, status: "suspended" })
      .mockResolvedValue({ ...detail, generation: 2, status });
    rs.mocked(api.getInstanceLifecycle)
      .mockResolvedValueOnce({ operations: [operation] })
      .mockResolvedValue({ operations: [{ ...operation, complete: true }] });
    const view = show();
    await waitFor(() => expect(view.result.current.pending).toBe(true));
    expect(synths.getSynth).toHaveBeenCalledTimes(1);
    await act(async () => {
      await clients.at(-1)!.invalidateQueries({
        predicate: (query) => query.queryKey.includes("lifecycle"),
      });
    });
    await waitFor(() => expect(synths.getSynth).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(view.result.current.detail?.generation).toBe(2));
    expect(view.result.current.detail?.status).toBe(status);
    expect(view.result.current.pending).toBe(false);
  },
);
test("a late prior binding cannot supply current details", async () => {
  let finish!: (value: synths.SynthDetail) => void;
  rs.mocked(synths.getSynth).mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const view = show();
  await waitFor(() => expect(synths.getSynth).toHaveBeenCalled());
  view.rerender({
    instance: "c".repeat(32),
    enabled: true,
    refreshKey: "idle",
  });
  await waitFor(() => expect(synths.getSynth).toHaveBeenCalledTimes(2));
  finish({ ...detail, name: "Old identity" });
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(view.result.current.detail?.name).toBe("Researcher");
});
const lost = () => new TypeError("Failed to fetch");
const slowly = { timeout: 6_000 };

test("a lost first read is repeated by itself and shows only loading meanwhile", async () => {
  rs.mocked(synths.getSynth).mockRejectedValueOnce(lost());
  const view = show();
  const seen = new Set<string>();
  await waitFor(() => {
    seen.add(view.result.current.status);
    expect(view.result.current.status).toBe("ready");
  }, slowly);
  expect([...seen]).toEqual(["loading", "ready"]);
  expect(synths.getSynth).toHaveBeenCalledTimes(2);
});

test.each([401, 403, 404, 409, 500])(
  "an answer of %s is shown at once and not repeated",
  async (status) => {
    rs.mocked(synths.getSynth).mockRejectedValue(
      new api.InstanceApiError(status, "private"),
    );
    const view = show();
    await waitFor(
      () => expect(view.result.current.status).not.toBe("loading"),
      {
        timeout: 400,
      },
    );
    expect(synths.getSynth).toHaveBeenCalledTimes(1);
  },
);

test("after the last try it says so, and returning to the page or the network reads again", async () => {
  rs.mocked(synths.getSynth).mockRejectedValue(lost());
  const view = show();
  await waitFor(() => expect(view.result.current.status).toBe("error"), slowly);
  expect(synths.getSynth).toHaveBeenCalledTimes(4);
  rs.mocked(synths.getSynth).mockResolvedValue(detail);
  act(() => {
    focusManager.setFocused(false);
    focusManager.setFocused(true);
  });
  await waitFor(() => expect(view.result.current.status).toBe("ready"));
  focusManager.setFocused(undefined);

  rs.mocked(synths.getSynth).mockRejectedValue(
    new api.InstanceApiError(500, "broken"),
  );
  await act(async () => {
    await view.result.current.refresh();
  });
  await waitFor(() => expect(view.result.current.status).toBe("error"));
  rs.mocked(synths.getSynth).mockResolvedValue(detail);
  act(() => {
    onlineManager.setOnline(false);
    onlineManager.setOnline(true);
  });
  await waitFor(() => expect(view.result.current.status).toBe("ready"));
});

/** A shown conversation, and a refresh that waits for the page to follow it. */
async function refreshable() {
  const view = show();
  await waitFor(() => expect(view.result.current.status).toBe("ready"));
  return { view, refresh: () => readAgain(view) };
}
const readAgain = (view: ReturnType<typeof show>) =>
  act(async () => {
    await view.result.current.refresh();
    // The query client hands its result to React a moment later.
    await new Promise((resolve) => setTimeout(resolve, 20));
  });

test.each([
  ["without an answer", lost()],
  ["answered 503", new api.InstanceApiError(503, "down")],
])(
  "a refresh %s is tried again and then keeps the details",
  async (_, error) => {
    const { view, refresh } = await refreshable();
    rs.mocked(synths.getSynth).mockRejectedValue(error);
    await refresh();
    expect(synths.getSynth).toHaveBeenCalledTimes(5);
    expect(view.result.current.status).toBe("ready");
    expect(view.result.current.detail).toEqual(detail);
  },
  10_000,
);

test("a refresh that ran out of its own time locks the box as before", async () => {
  const { view, refresh } = await refreshable();
  rs.mocked(synths.getSynth).mockRejectedValue(
    new DOMException("slow", "TimeoutError"),
  );
  await refresh();
  expect(view.result.current.status).toBe("error");
  expect(view.result.current.detail).toBeNull();
});

const refusals = [
  [new UnauthorizedError(), "error"],
  [new api.InstanceApiError(403, "private"), "forbidden"],
  [new api.InstanceApiError(404, "gone"), "not-found"],
  [new api.InstanceApiError(409, "conflict"), "error"],
  [new api.InstanceApiError(500, "broken"), "error"],
] as const;

test.each(refusals)(
  "%s after known details stays when the next read is lost",
  async (error, status) => {
    const { view, refresh } = await refreshable();
    rs.mocked(synths.getSynth).mockRejectedValue(error);
    await refresh();
    expect(view.result.current.status).toBe(status);
    expect(view.result.current.detail).toBeNull();
    rs.mocked(synths.getSynth).mockRejectedValue(lost());
    await refresh();
    expect(view.result.current.status).toBe(status);
    expect(view.result.current.detail).toBeNull();
  },
  10_000,
);

test.each(refusals)(
  "%s on the first read stays when the next read is lost",
  async (error, status) => {
    rs.mocked(synths.getSynth).mockRejectedValue(error);
    const view = show();
    await waitFor(() => expect(view.result.current.status).toBe(status));
    rs.mocked(synths.getSynth).mockRejectedValue(lost());
    await readAgain(view);
    expect(view.result.current.status).toBe(status);
  },
  10_000,
);

test("known details are hidden once they may not be read", async () => {
  const view = show();
  await waitFor(() => expect(view.result.current.detail).toEqual(detail));
  view.rerender({ instance: id, enabled: false, refreshKey: "idle" });
  expect(view.result.current.detail).toBeNull();
  expect(view.result.current.status).toBe("forbidden");
});

test("a lost lifecycle read is tried again", async () => {
  rs.mocked(synths.getSynth).mockResolvedValue({
    ...detail,
    status: "suspended",
  });
  rs.mocked(api.getInstanceLifecycle)
    .mockRejectedValueOnce(lost())
    .mockResolvedValue({
      operations: [
        {
          operation_id: "resuming",
          generation: 1,
          action: "adopt",
          complete: false,
        },
      ],
    });
  const view = show();
  await waitFor(() => expect(view.result.current.pending).toBe(true), slowly);
  expect(api.getInstanceLifecycle).toHaveBeenCalledTimes(2);
});
