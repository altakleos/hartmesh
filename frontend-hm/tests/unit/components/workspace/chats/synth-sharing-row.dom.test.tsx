import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen } from "@testing-library/react";

const state = rs.hoisted(() => ({
  permissions: ["agents:write"],
  feature: {} as Record<string, unknown>,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", permissions: state.permissions },
  }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => state.feature,
  useBranding: () => ({ administrator: true, providerLabel: "Acme" }),
}));

rs.mock("@/core/features/synth-start", () => ({
  useSynthStart: () => state.feature.start === true,
}));

import { SynthSharingRow } from "@/components/workspace/chats/synth-sharing-row";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const share = rs.fn();
const go = rs.fn();
const show = (overrides: Partial<SynthDetail>) =>
  renderSynth(
    <SynthSharingRow synth={synthDetail(overrides)} share={share} go={go} />,
  );
beforeEach(() => {
  share.mockReset();
  go.mockReset();
  state.permissions = ["agents:write"];
  state.feature = {
    start: true,
    execution: "ready",
    synths: { allowed: 9, inUse: 2, perUser: 5, mine: 1 },
  };
});
afterEach(cleanSynth);

test("a private synth's owner goes to the page for a shared copy", () => {
  show({ sharing: "private" });
  fireEvent.click(screen.getByRole("button", { name: "Make a shared copy" }));
  expect(go).toHaveBeenCalledWith(
    `/workspace/synths/copy?instance=${SYNTH_ID}`,
  );
  expect(share).not.toHaveBeenCalled();
});
test("a shared synth's owner shares it by name", () => {
  show({ sharing: "shared", status: "suspended" });
  fireEvent.click(screen.getByRole("button", { name: "Share Nova" }));
  expect(share).toHaveBeenCalledOnce();
  expect(screen.getAllByRole("button")).toHaveLength(1);
});
test("without a free place the reason stands under the row", () => {
  state.feature.synths = { allowed: 9, inUse: 9, perUser: 5, mine: 1 };
  show({ sharing: "private" });
  fireEvent.click(screen.getByRole("button"));
  const refusal = enUS.synths.refusals["synth-limit"];
  expect(screen.getByRole("alert").textContent).toBe(
    refusal.owner(9) + refusal.administrator("Acme"),
  );
  expect(go).not.toHaveBeenCalled();
});
test.each([
  ["this release has no copies", {}, () => delete state.feature.start],
  ["the synth is somebody else's", { access: "shared" }, () => undefined],
  ["the synth is deleted", { status: "deleted" }, () => undefined],
  ["the person may create nothing", {}, () => (state.permissions = [])],
] as const)("nothing is offered when %s", (_case, synth, arrange) => {
  arrange();
  for (const sharing of ["private", "shared"] as const) {
    const view = show({ ...synth, sharing });
    expect(view.container.textContent).toBe("");
    view.unmount();
  }
});
