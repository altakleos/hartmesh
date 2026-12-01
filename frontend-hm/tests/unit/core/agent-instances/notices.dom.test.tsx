import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { screen } from "@testing-library/react";

const state = rs.hoisted(() => ({ enabled: true }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "owner-1", permissions: ["agents:read"] } }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => ({ known: true, enabled: state.enabled }),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { useSynthNotices } from "@/core/agent-instances/notices";
import * as synths from "@/core/agent-instances/synths";

import { cleanSynth, renderSynth } from "../../helpers/render-synth";

function Counts() {
  const { newForMe, ownerless } = useSynthNotices();
  return <output>{`${newForMe} and ${ownerless}`}</output>;
}
beforeEach(() => {
  state.enabled = true;
  rs.mocked(synths.getNotices).mockReset();
});
afterEach(cleanSynth);

test("what is new counts for everyone, and synths without an owner only for who is told of them", async () => {
  rs.mocked(synths.getNotices).mockResolvedValue({
    new_for_me: 2,
    ownerless: null,
  });
  const view = renderSynth(<Counts />);
  await screen.findByText("2 and 0");
  view.unmount();
  rs.mocked(synths.getNotices).mockResolvedValue({
    new_for_me: 0,
    ownerless: 3,
  });
  renderSynth(<Counts />);
  await screen.findByText("0 and 3");
});
test("nothing is counted when the notices cannot be read or synths are off", async () => {
  rs.mocked(synths.getNotices).mockRejectedValue(new Error("private"));
  const view = renderSynth(<Counts />);
  await screen.findByText("0 and 0");
  view.unmount();
  rs.mocked(synths.getNotices).mockClear();
  state.enabled = false;
  renderSynth(<Counts />);
  await screen.findByText("0 and 0");
  expect(synths.getNotices).not.toHaveBeenCalled();
});
