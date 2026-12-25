import { afterEach, expect, rs, test } from "@rstest/core";
import { screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "toni", system_role: "user" } }),
}));
rs.mock("@/core/features/api", () => ({
  ...rs.requireActual<typeof api>("@/core/features/api"),
  fetchFeatures: rs.fn(),
}));

import * as api from "@/core/features/api";
import { useAgentInstances } from "@/core/features/hooks";
import { useSynthStart } from "@/core/features/synth-start";

import { cleanSynth, renderSynth } from "../../helpers/render-synth";

function Page() {
  return <p>{useAgentInstances().known ? "known" : "unknown"}</p>;
}
function Window() {
  return <output>{String(useSynthStart())}</output>;
}
afterEach(cleanSynth);

test.each([
  [undefined, "false"],
  [true, "true"],
])(
  "a window opened later reads what the page has asked for already: %s",
  async (synth_start, said) => {
    rs.mocked(api.fetchFeatures)
      .mockReset()
      .mockResolvedValue({
        agent_instances: { enabled: true, execution: "ready", reason: null },
        synth_start,
      } as api.FeaturesResponse);
    const view = renderSynth(<Page />);
    await screen.findByText("known");
    view.show(
      <>
        <Page />
        <Window />
      </>,
    );
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe(said),
    );
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(api.fetchFeatures).toHaveBeenCalledTimes(1);
  },
);
