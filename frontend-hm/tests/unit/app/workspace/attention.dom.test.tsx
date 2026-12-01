import { afterEach, beforeEach, expect, it, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "alice",
      system_role: "user",
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
rs.mock("@/core/attention/api", () => ({
  ...rs.requireActual<typeof api>("@/core/attention/api"),
  getInput: rs.fn(),
  getResponses: rs.fn(),
  respond: rs.fn(),
  command: rs.fn(),
  markRead: rs.fn(),
  getHistory: rs.fn(),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof workAPI>("@/core/agent-instances/api"),
  getWork: rs.fn(),
  commandWork: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", () => ({
  ...rs.requireActual<typeof synths>("@/core/agent-instances/synths"),
  getSynth: rs.fn(),
}));
rs.mock("@/core/people/api", { spy: true });
rs.mock("@/core/spaces/api", { spy: true });
import { RequestDetail } from "@/components/workspace/attention/inbox";
import * as workAPI from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import * as api from "@/core/attention/api";
import { enUS } from "@/core/i18n/locales/en-US";
import { getPeople } from "@/core/people/api";
import { listSpaces } from "@/core/spaces/api";

import { inputRequest } from "../../../fixtures/attention";
import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.attention;
const id = "a".repeat(32);
const HOME = "9".repeat(32);
let current: api.InputRequest;
let responses: api.InputResponse[];
const show = (executionUnavailable = false) =>
  renderSynth(
    <RequestDetail id={id} executionUnavailable={executionUnavailable} />,
  );
type View = ReturnType<typeof show>;
const refresh = (view: View) =>
  act(() => view.client.invalidateQueries({ queryKey: ["attention-detail"] }));
const response = (
  overrides: Partial<api.InputResponse> = {},
): api.InputResponse => ({
  id: "e".repeat(32),
  actor_id: "bob",
  request_revision: 1,
  disposition: "supplied",
  text: "A fact",
  sources: [],
  created_at: "2026-10-16T07:00:00Z",
  ...overrides,
});
const answer = async (text: string) =>
  fireEvent.change(await screen.findByLabelText("Response", { exact: true }), {
    target: { value: text },
  });
const press = async (name: string) =>
  fireEvent.click(await screen.findByRole("button", { name }));
const disabled = (name: string) =>
  screen.getByRole<HTMLButtonElement>("button", { name }).disabled;
beforeEach(() => {
  rs.mocked(listSpaces).mockResolvedValue({ spaces: [] });
  rs.mocked(synths.getSynth)
    .mockReset()
    .mockResolvedValue(synthDetail({ name: "Nova", home_id: HOME }));
  rs.mocked(getPeople)
    .mockReset()
    .mockImplementation(async (ids) => ({
      users: ids.map((id) => ({
        id,
        name: id === "bob" ? "Jordan" : "Casey",
        email: `${id}@example.test`,
        active: true,
      })),
    }));
  current = inputRequest({ instance_name: "Nova", creator_id: "bob" });
  responses = [];
  rs.mocked(api.getInput)
    .mockReset()
    .mockImplementation(async () => ({ ...current }));
  rs.mocked(api.getResponses)
    .mockReset()
    .mockImplementation(async (_id, offset) => ({
      responses: offset === 0 ? [...responses] : [],
      has_more: false,
    }));
  rs.mocked(api.respond)
    .mockReset()
    .mockImplementation(async () => ({ ...current, state: "answered" }));
  rs.mocked(api.command).mockReset().mockResolvedValue(current);
  rs.mocked(api.markRead).mockReset().mockResolvedValue({});
  rs.mocked(api.getHistory)
    .mockReset()
    .mockResolvedValue({ events: [], has_more: false });
  rs.mocked(workAPI.getWork)
    .mockReset()
    .mockImplementation(
      async () =>
        ({
          id: current.work_id,
          instance_id: current.instance_id,
          revision: current.revision,
          assignment_revision: 1,
          outcome:
            current.purpose === "review"
              ? { statement: "Checked the guide", sources: [] }
              : null,
        }) as unknown as workAPI.WorkRecord,
    );
  rs.mocked(workAPI.commandWork)
    .mockReset()
    .mockResolvedValue({} as workAPI.WorkRecord);
});
afterEach(cleanSynth);
it("persists information without creating a Work command and retries exactly after uncertain acknowledgement", async () => {
  rs.mocked(api.respond).mockRejectedValueOnce(
    new Error("lost acknowledgement"),
  );
  show();
  await answer("Use the current guide");
  await press("Supply response");
  await press("Retry exact submission");
  await waitFor(() => expect(api.respond).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(api.respond).mock.calls;
  expect(calls[0]![1]).toEqual(calls[1]![1]);
  expect(workAPI.commandWork).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: /^(Run|Resume)$/ })).toBeNull();
});
it("everyone else reads the question and its replies without a form, and decides nothing", async () => {
  current = {
    ...current,
    purpose: "review",
    can_answer: false,
    can_decide: false,
  };
  responses = [response()];
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ name: "Nova", access: "shared", owner_id: "bob" }),
  );
  show();
  await screen.findByText("A fact");
  for (const name of [copy.send, copy.accept, copy.decide, copy.withdraw])
    expect(screen.queryByRole("button", { name })).toBeNull();
  expect(screen.queryByLabelText("Who should answer")).toBeNull();
});
it("a question of a synth without an owner waits for the next one", async () => {
  current = { ...current, can_answer: false, can_decide: false };
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ name: "Nova", access: "shared", owner_id: null }),
  );
  show();
  await screen.findByText(copy.waitingOwner("Nova"));
});
it("says who can read a reply only when the synth is shared", async () => {
  const view = show();
  await screen.findByText(copy.shared("Nova"));
  view.unmount();
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ name: "Nova", sharing: "private", shared_count: 0 }),
  );
  show();
  await screen.findByLabelText("Response", { exact: true });
  await waitFor(() =>
    expect(screen.queryByText(copy.shared("Nova"))).toBeNull(),
  );
});
it("a reply refers to files in the library, the assignments or Shared, never to a person's own", async () => {
  rs.mocked(listSpaces).mockResolvedValue({
    spaces: (
      [
        ["shared", "Company", "company"],
        ["mine", "My files", "personal"],
      ] as const
    ).map(([space, name, kind]) => ({
      id: space,
      backing_handle: "test",
      name,
      custody: { kind, principal: null },
      mode: "native" as const,
      generation: 1,
      status: "active" as const,
      permissions: 15,
    })),
  });
  show();
  await screen.findByRole("option", { name: "Company" });
  const place = screen.getByLabelText(copy.space);
  await waitFor(() =>
    expect(
      within(place)
        .getAllByRole("option")
        .map((option) => option.textContent),
    ).toEqual([
      "—",
      enUS.synths.library.switch,
      enUS.agentWork.title,
      "Company",
    ]),
  );
  fireEvent.change(place, { target: { value: `${HOME}:library` } });
  fireEvent.change(screen.getByLabelText(copy.path), {
    target: { value: "guide.md" },
  });
  rs.mocked(api.respond).mockRejectedValue(
    new workAPI.InstanceApiError(409, "PRIVATE", "source-not-shared"),
  );
  await press("Supply response");
  await screen.findByText(
    enUS.synths.refusals["source-not-shared"]("Nova", "guide.md"),
  );
  expect(rs.mocked(api.respond).mock.calls[0]![1].sources).toEqual([
    { kind: "space_file", space_id: HOME, path: "library/guide.md" },
  ]);
});
it("keeps same-question concurrent replies eligible but retires a draft for an older question", async () => {
  const view = show();
  await answer("A fact");
  current = { ...current, revision: 2, state: "answered" };
  await refresh(view);
  expect(disabled("Supply response")).toBe(false);
  current = { ...current, revision: 3, request_revision: 2 };
  await refresh(view);
  await screen.findByText(/The request changed/);
  expect(
    screen
      .getByLabelText("Response", { exact: true })
      .closest("fieldset")
      ?.hasAttribute("disabled"),
  ).toBe(true);
  expect(api.respond).not.toHaveBeenCalled();
});
it("new responses invalidate review acknowledgement and exact response IDs bind acceptance", async () => {
  current = { ...current, purpose: "review" };
  const view = show();
  fireEvent.click(await screen.findByRole("checkbox"));
  current = { ...current, revision: 2 };
  responses = [response()];
  await refresh(view);
  expect(disabled("Accept outcome statement")).toBe(true);
  fireEvent.click(screen.getByRole("checkbox"));
  await press("Accept outcome statement");
  await waitFor(() => expect(workAPI.commandWork).toHaveBeenCalledTimes(1));
  const command = rs.mocked(workAPI.commandWork).mock.calls[0]![2];
  expect(Reflect.get(command, "request_basis")).toEqual({
    id,
    revision: 2,
    request_revision: 1,
    response_ids: ["e".repeat(32)],
  });
});
it("hides revoked title and response controls after revalidation fails", async () => {
  const view = show();
  await screen.findByRole("heading", { name: "Which guide?" });
  rs.mocked(api.getInput).mockRejectedValue(
    new workAPI.InstanceApiError(404, "Unavailable"),
  );
  await refresh(view);
  expect(screen.queryByRole("heading", { name: "Which guide?" })).toBeNull();
  expect(screen.queryByLabelText("Response", { exact: true })).toBeNull();
});
it("read state is a separate mutation and cannot approve or respond", async () => {
  show();
  await press("Mark read");
  await waitFor(() => expect(api.markRead).toHaveBeenCalledTimes(1));
  expect(api.respond).not.toHaveBeenCalled();
  expect(workAPI.commandWork).not.toHaveBeenCalled();
});
it("continues saving replies during an execution hold and shows a saved time without operation IDs", async () => {
  show(true);
  await screen.findByText(copy.unavailableStill("Nova"));
  await answer("Use this guide");
  await press("Supply response");
  await screen.findByText(/^Saved at .+\.$/);
  expect(api.respond).toHaveBeenCalledTimes(1);
  expect(workAPI.commandWork).not.toHaveBeenCalled();
});
it("read status appears only after reading and distinguishes a newer request revision", async () => {
  const view = show();
  await screen.findByRole("heading", { name: "Which guide?" });
  expect(screen.queryByText(copy.readCurrent)).toBeNull();
  current = { ...current, read_revision: current.revision };
  await refresh(view);
  await screen.findByText(copy.readCurrent);
  current = { ...current, revision: current.revision + 1 };
  await refresh(view);
  await screen.findByText(copy.readStale);
});
it("history uses the service name and event labels, while unavailable sources use their own sentence", async () => {
  current = { ...current, sources: [{ kind: "unavailable" }] };
  rs.mocked(api.getHistory).mockResolvedValue({
    events: [
      {
        id: "event",
        actor_id: "PRIVATE-HOST-ID",
        actor_kind: "host",
        action: "respond",
        revision: 4,
        created_at: "2026-10-16T07:00:00Z",
      },
    ],
    has_more: false,
  });
  show();
  await screen.findByText(copy.sourceUnavailable);
  await press("Request history");
  await screen.findByText(/The service · Reply given/);
  expect(screen.queryByText(/PRIVATE-HOST-ID/)).toBeNull();
});
it("a deactivated response author is named without exposing the stored account ID, and an answer no longer offered is left unnamed", async () => {
  responses = [response({ actor_id: "former", disposition: "reassign" })];
  rs.mocked(getPeople).mockResolvedValue({
    users: [
      {
        id: "former",
        name: "Jordan",
        email: "jordan@example.test",
        active: false,
      },
    ],
  });
  show();
  await screen.findByText("Jordan (no longer active)");
  expect(screen.queryByText("former")).toBeNull();
  expect(document.body.textContent).not.toContain("reassign");
});
it("unmount aborts a pending response and ignores its late receipt", async () => {
  let resolve!: (value: api.InputRequest) => void;
  rs.mocked(api.respond).mockImplementation(
    () =>
      new Promise((done) => {
        resolve = done;
      }),
  );
  const { unmount } = show();
  await answer("A fact");
  await press("Supply response");
  await waitFor(() => expect(api.respond).toHaveBeenCalledTimes(1));
  const signal = rs.mocked(api.respond).mock.calls[0]?.[2];
  unmount();
  expect(signal?.aborted).toBe(true);
  await act(async () => resolve(current));
});
it("recovers the exact acceptance receipt after a lost acknowledgement and closed-state poll", async () => {
  current = { ...current, purpose: "review" };
  rs.mocked(workAPI.commandWork).mockRejectedValueOnce(new Error("ack lost"));
  const view = show();
  fireEvent.click(await screen.findByRole("checkbox"));
  await press("Accept outcome statement");
  await screen.findByRole("button", { name: "Retry exact submission" });
  current = {
    ...current,
    revision: 2,
    state: "closed",
    closed_reason: "resolved",
    can_answer: false,
    can_decide: false,
  };
  await refresh(view);
  await screen.findByText("Request state: Closed (answered and checked)");
  expect(
    screen.queryByRole("button", { name: "Accept outcome statement" }),
  ).toBeNull();
  await press("Retry exact submission");
  await waitFor(() => expect(workAPI.commandWork).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(workAPI.commandWork).mock.calls;
  expect(calls[0]![2]).toEqual(calls[1]![2]);
});
it("links only sources the reader may open and keeps the unchecked label", async () => {
  current.sources = [
    {
      kind: "space_file",
      space_id: "d".repeat(32),
      path: "reports/first #1.txt",
    },
    {
      kind: "space_file",
      space_id: HOME,
      path: "before-upgrade/old.txt",
      before_upgrade: true,
    },
    { kind: "unavailable" },
  ];
  const view = show();
  const link = await screen.findByRole("link", {
    name: "reports/first #1.txt · Current file contents are unchecked.",
  });
  expect(link.getAttribute("href")).toBe(
    `/api/spaces/${"d".repeat(32)}/content?path=reports%2Ffirst+%231.txt`,
  );
  expect(
    screen.getByRole("link", { name: /before-upgrade\/old\.txt/ }),
  ).toBeTruthy();
  expect(screen.getByText(copy.sourceUnavailable).closest("a")).toBeNull();
  view.unmount();
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({
      name: "Nova",
      home_id: HOME,
      access: "shared",
      owner_id: "bob",
    }),
  );
  show();
  await screen.findByText(enUS.synths.work.sourceBeforeUpgrade("Jordan"));
  expect(
    screen.queryByRole("link", { name: /before-upgrade\/old\.txt/ }),
  ).toBeNull();
});
