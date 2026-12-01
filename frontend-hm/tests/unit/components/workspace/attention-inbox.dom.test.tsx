import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", system_role: "user", permissions: ["agents:read"] },
  }),
}));
rs.mock("@/core/attention/api", () => ({
  ...rs.requireActual<typeof api>("@/core/attention/api"),
  listInput: rs.fn(),
}));
import { AttentionInbox } from "@/components/workspace/attention/inbox";
import * as api from "@/core/attention/api";
import { enUS } from "@/core/i18n/locales/en-US";

import { inputRequest } from "../../../fixtures/attention";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.attention;
const show = (executionUnavailable = false) =>
  renderSynth(<AttentionInbox executionUnavailable={executionUnavailable} />);
beforeEach(() => {
  rs.mocked(api.listInput)
    .mockReset()
    .mockResolvedValue({
      requests: [],
      counts: { pending: 0, answered: 0 },
      has_more: false,
    });
});
afterEach(cleanSynth);
test("the views are the questions waiting, the ones answered and all of them", async () => {
  show();
  await screen.findByText(copy.emptyPending);
  expect(screen.getByRole("navigation", { name: copy.title }).textContent).toBe(
    `${copy.pending} (0)${copy.answered} (0)${copy.all}`,
  );
  expect(screen.getByText(copy.notice())).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: copy.all }));
  await screen.findByText(copy.empty);
});
test("the list identifies both synths with AI badges without fetching their private details", async () => {
  rs.mocked(api.listInput).mockResolvedValue({
    requests: [
      inputRequest(),
      inputRequest({ id: "e".repeat(32), instance_name: "Helper" }),
    ],
    counts: { pending: 2, answered: 0 },
    has_more: false,
  });
  show();
  await screen.findByRole("button", { name: /Researcher · Review the guide/ });
  expect(screen.getAllByRole("img", { name: "AI" })).toHaveLength(2);
  expect(
    screen.getByRole("button", { name: /Helper · Review the guide/ }),
  ).toBeTruthy();
});
test("list errors use fixed load copy without raw diagnostics", async () => {
  rs.mocked(api.listInput).mockRejectedValue(new Error("PRIVATE DIAGNOSTIC"));
  show();
  await screen.findByText(copy.loadError);
  expect(screen.queryByText(/PRIVATE/)).toBeNull();
});
test("execution holds keep the list readable and explain that replies wait", async () => {
  show(true);
  await screen.findByText(copy.unavailableStill());
});
