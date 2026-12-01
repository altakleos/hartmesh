import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "reader", system_role: "user", permissions: ["*"] },
  }),
}));
rs.mock("@/core/attention/api", () => ({
  ...rs.requireActual<typeof attention>("@/core/attention/api"),
  createInput: rs.fn(),
}));

import { RequestInput } from "@/components/workspace/attention/create";
import * as attention from "@/core/attention/api";

import { workInstance, workRecord } from "../../../fixtures/agent-work";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const show = () =>
  renderSynth(
    <RequestInput
      instance={workInstance()}
      record={{ ...workRecord(), attempt: null }}
      manager
      disabled={false}
    />,
  );
beforeEach(() => {
  rs.mocked(attention.createInput)
    .mockReset()
    .mockResolvedValue({} as attention.InputRequest);
});
afterEach(cleanSynth);

test("a question is created without choosing who answers it", async () => {
  show();
  fireEvent.click(
    screen.getByText("Request human input", { selector: "summary" }),
  );
  fireEvent.change(screen.getByLabelText("Question"), {
    target: { value: "Which guide?" },
  });
  fireEvent.change(screen.getByLabelText("Why it is needed"), {
    target: { value: "To check the source" },
  });
  fireEvent.change(screen.getByLabelText("Expected response"), {
    target: { value: "A filename" },
  });
  expect(screen.queryByLabelText("Who should answer")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Request human input" }));
  await waitFor(() => expect(attention.createInput).toHaveBeenCalledTimes(1));
  const body = rs.mocked(attention.createInput).mock.calls[0]![2];
  expect(body).not.toHaveProperty("recipient_id");
  expect(body).toMatchObject({
    purpose: "information",
    expected_work_revision: 5,
    expected_assignment_revision: 2,
  });
});
