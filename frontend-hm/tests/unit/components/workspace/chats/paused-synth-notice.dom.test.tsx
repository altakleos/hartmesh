import { afterEach, expect, test, rs } from "@rstest/core";
import { screen, within } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "owner", permissions: ["agents:write"] } }),
}));
rs.mock("@/core/features", () => ({
  useAgentInstances: () => ({
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
  }),
}));

import { PausedSynthNotice } from "@/components/workspace/chats/paused-synth-notice";

import { synthDetail } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

afterEach(cleanSynth);

test.each([
  [
    true,
    "You",
    "Stock checker is paused. Nobody can talk to it or start its assignments until you resume it.",
  ],
  [
    false,
    "Casey Ross",
    "Stock checker is paused. You can read your conversations, the library and the assignments, but nobody can send messages until Casey Ross resumes it.",
  ],
  [
    false,
    null,
    "Stock checker is paused and has no owner. It stays paused until an administrator assigns an owner who resumes it.",
  ],
] as const)(
  "the pause explanation for owner=%s and owner name=%s",
  (owner, name, words) => {
    const detail = synthDetail({
      name: "Stock checker",
      status: "suspended",
      access: owner ? "owner" : "shared",
      owner_id: name === null ? null : "owner",
    });
    renderSynth(
      <PausedSynthNotice
        id="pause"
        reader={{ name: detail.name, isOwner: owner, owner: name }}
        instance={detail}
        operations={[]}
        refresh={async () => undefined}
        onResumed={() => undefined}
        visible
        changing={false}
      />,
    );
    const notice = screen.getByRole("status");
    expect(notice.querySelector("p")?.textContent).toBe(words);
    expect(
      within(notice).queryByRole("button", { name: "Resume" }) !== null,
    ).toBe(owner);
  },
);
