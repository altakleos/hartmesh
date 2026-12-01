import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", system_role: "user", permissions: ["agents:write"] },
  }),
}));
rs.mock("@/core/features", () => ({
  useBranding: () => ({}),
  useStorage: () => null,
}));
rs.mock("@/core/features/hooks", () => ({
  useCustomerAdministration: () => ({ localSkillManagement: false }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Kim",
}));
rs.mock("@/components/workspace/artifacts/context", () => ({
  useArtifacts: () => ({ select: rs.fn(), setOpen: rs.fn() }),
}));
rs.mock("@/core/agent-instances/synth-files", { spy: true });

import { ArtifactFileList } from "@/components/workspace/artifacts/artifact-file-list";
import { ConversationFilesContext } from "@/components/workspace/chats/conversation-files";
import * as files from "@/core/agent-instances/synth-files";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths.files;
const save = { name: copy.saveToLibrary };
function show(
  overrides: Partial<SynthDetail> = {},
  file = "outputs/report.md",
) {
  const detail = synthDetail(overrides);
  return renderSynth(
    <ConversationFilesContext.Provider
      value={{
        locked: false,
        sentence: null,
        agent: {
          id: detail.id,
          name: detail.name,
          status: detail.status,
          requester_id: "kim",
        },
        detail,
      }}
    >
      <ArtifactFileList
        files={[`/mnt/spaces/home/conversations/thread/${file}`]}
        threadId="thread"
      />
    </ConversationFilesContext.Provider>,
  );
}
beforeEach(() => {
  rs.mocked(files.saveToLibrary).mockReset().mockResolvedValue({
    library_path: "report.md",
    saved_by: "owner-1",
    saved_at: "2026-11-02T10:00:00Z",
  });
});
afterEach(cleanSynth);

test("a presented file of a shared synth is saved to the library after asking, by its path in the conversation", async () => {
  show({ access: "shared", owner_id: "kim" });
  fireEvent.click(screen.getByRole("button", save));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(copy.saveTitle("report.md", "Nova"))).toBeDefined();
  expect(files.saveToLibrary).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", save));
  await waitFor(() => expect(files.saveToLibrary).toHaveBeenCalledOnce());
  expect(rs.mocked(files.saveToLibrary).mock.calls[0]!.slice(0, 2)).toEqual([
    { kind: "conversation", instance: SYNTH_ID, thread: "thread" },
    "outputs/report.md",
  ]);
});
test("on a private synth it is saved at once", async () => {
  show({ sharing: "private", shared_count: 0 });
  fireEvent.click(screen.getByRole("button", save));
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(files.saveToLibrary).toHaveBeenCalledOnce());
});
test.each(["busy", "moving"] as const)(
  "while the files are %s a presented file says so and cannot be opened, saved or downloaded",
  (state) => {
    show({ home: { state, workspace: "absent" } });
    expect(
      screen.getByText(enUS.agentInstances.filesBusy("Nova")),
    ).toBeDefined();
    expect(screen.queryByRole("button", save)).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
  },
);
test("while paused nothing is saved", () => {
  show({ status: "suspended" });
  expect(screen.getByRole<HTMLButtonElement>("button", save).disabled).toBe(
    true,
  );
});
