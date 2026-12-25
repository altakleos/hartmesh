import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", permissions: ["agents:read"] } }),
}));
rs.mock("@/core/attention/api", () => ({
  ...rs.requireActual<typeof api>("@/core/attention/api"),
  listInput: rs.fn(),
}));
rs.mock("@/core/agent-instances/synths", () => ({
  ...rs.requireActual<typeof synths>("@/core/agent-instances/synths"),
  getSynth: rs.fn(),
}));
rs.mock("@/core/agent-instances/api", () => ({
  ...rs.requireActual<typeof work>("@/core/agent-instances/api"),
  getWork: rs.fn(),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Isa",
}));
import { AttentionList } from "@/components/workspace/attention/inbox";
import * as work from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import * as api from "@/core/attention/api";

import { workRecord } from "../../../fixtures/agent-work";
import { inputRequest } from "../../../fixtures/attention";
import { synthDetail } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const show = () =>
  renderSynth(<AttentionList selected={null} open={rs.fn()} />);
function answer(...requests: api.InputRequest[]) {
  rs.mocked(api.listInput).mockResolvedValue({
    requests,
    counts: {
      pending: requests.filter((r) => r.state === "pending").length,
      answered: 0,
    },
    has_more: false,
  });
}
beforeEach(() => {
  rs.clearAllMocks();
  answer();
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ owner_id: "reader", access: "owner" }),
  );
  rs.mocked(work.getWork).mockResolvedValue({ ...workRecord(), attempt: null });
});
afterEach(cleanSynth);
test("empty views have one tab stop and no counts or obsolete controls", async () => {
  show();
  await screen.findByText("Nothing needs your input.");
  expect(screen.getByRole("tablist", { name: "Attention" })).toBeTruthy();
  expect(
    screen.getByRole("tab", { name: "Waiting for you", selected: true })
      .tabIndex,
  ).toBe(0);
  fireEvent.click(screen.getByRole("tab", { name: "Answered" }));
  await screen.findByText("None of your answers is waiting to be read.");
  fireEvent.click(screen.getByRole("tab", { name: "All" }));
  await screen.findByText("No questions yet.");
  expect(
    screen.queryByText(
      /Refresh|Previous|Next|Mark read|Withdraw request|Every question, decision/,
    ),
  ).toBeNull();
  expect(work.getWork).not.toHaveBeenCalled();
});
test("one target per row uses the question or the report objective without badges", async () => {
  answer(
    inputRequest(),
    inputRequest({
      id: "2",
      instance_name: "Helper",
      purpose: "review",
      question: "Automatic prompt",
      work_objective: "Count the labels\nPrivate detail",
    }),
  );
  show();
  await screen.findByRole("tab", { name: "Waiting for you 2" });
  const row = screen.getByRole("button", {
    name: /Question Which guide.*Researcher · Oct 16/,
  });
  expect(row.querySelector("button,a,img")).toBeNull();
  expect(
    screen.getByRole("button", {
      name: /Result to review Count the labels Helper/,
    }),
  ).toBeTruthy();
  expect(screen.queryByText(/Automatic prompt|Private detail/)).toBeNull();
  expect(synths.getSynth).not.toHaveBeenCalled();
});
test("list errors use fixed load copy without raw diagnostics", async () => {
  rs.mocked(api.listInput).mockRejectedValue(new Error("PRIVATE"));
  show();
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Attention could not be loaded.",
  );
  expect(screen.queryByText(/PRIVATE/)).toBeNull();
  expect(screen.queryByRole("tab")).toBeNull();
  answer();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() =>
    expect(document.activeElement).toBe(
      screen.getByRole("tab", { selected: true }),
    ),
  );
});
test("closed rows use only their own kind and reason", async () => {
  const labels = [
    "answered and checked",
    "decided",
    "accepted",
    "replaced or no longer needed",
    "replaced or no longer needed",
    "not accepted",
    "withdrawn",
  ];
  answer(
    ...labels.map((_, i) =>
      inputRequest({
        id: String(i),
        purpose:
          i % 3 === 2 ? "review" : i % 3 === 1 ? "decision" : "information",
        state: "closed",
        closed_reason: i < 3 ? "resolved" : i < 6 ? "superseded" : "withdrawn",
      }),
    ),
  );
  show();
  fireEvent.click(await screen.findByRole("tab", { name: "All" }));
  await screen.findByText("Closed: withdrawn");
  expect(screen.getAllByText(/^Closed:/).map((el) => el.textContent)).toEqual(
    labels.map((l) => "Closed: " + l),
  );
  expect(work.getWork).not.toHaveBeenCalled();
  expect(synths.getSynth).not.toHaveBeenCalled();
});
test("an owner who may not answer still reads that the question waits for them", async () => {
  rs.mocked(synths.getSynth).mockResolvedValue(
    synthDetail({ owner_id: "reader", access: "owner" }),
  );
  answer(inputRequest({ can_answer: false }));
  show();
  fireEvent.click(await screen.findByRole("tab", { name: "All" }));
  await screen.findByText("Waiting for you", { selector: "strong" });
});
test.each([
  [null, "pending", false, "Waits for the next owner"],
  ["reader", "pending", false, "Waiting for you"],
  ["another", "pending", false, "Waiting for Isa"],
  ["another", "answered", false, "Answered · not resumed"],
  ["reader", "answered", true, "Answered · Researcher is working"],
] as const)(
  "open rows reflect owner %s, state %s and running %s",
  async (owner, state, running, label) => {
    rs.mocked(synths.getSynth).mockResolvedValue(
      synthDetail({
        owner_id: owner,
        access: owner === "reader" ? "owner" : "shared",
      }),
    );
    if (running) rs.mocked(work.getWork).mockResolvedValue(workRecord());
    answer(inputRequest({ state }));
    show();
    fireEvent.click(await screen.findByRole("tab", { name: "All" }));
    await screen.findByText(label, { selector: "strong" });
  },
);
