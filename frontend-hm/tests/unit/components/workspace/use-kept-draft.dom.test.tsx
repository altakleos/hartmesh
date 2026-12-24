import { afterEach, beforeEach, expect, rs, test } from "@rstest/core";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";

rs.mock("@/core/features/hooks", () => ({
  useAgentInstances: () => ({ start: true }),
}));
rs.mock("@/core/threads/kept-draft", { spy: true });

import { useKeptDraft } from "@/components/workspace/use-kept-draft";
import * as store from "@/core/threads/kept-draft";

const nothing: store.Draft = {
  text: "Chase the invoices",
  skillName: null,
  files: [],
  chips: [],
  agent: null,
  saved: [],
};
const picked = {
  path: "uploads/Estimate.pdf",
  filename: "Estimate.pdf",
  size: 5,
  status: "uploaded" as const,
};
let keeper: (() => Promise<boolean>) | undefined;

beforeEach(() => {
  rs.mocked(store.beforeLeaving).mockImplementation((keep) => {
    keeper = keep;
    return () => undefined;
  });
  rs.mocked(store.takeKeptDraft).mockResolvedValue(null);
  rs.mocked(store.keepDraft).mockResolvedValue(false);
  rs.mocked(store.forgetKeptDraft).mockResolvedValue(undefined);
});
afterEach(() => {
  cleanup();
  rs.resetAllMocks();
});

const show = (draft: store.Draft) =>
  renderHook(() =>
    useKeptDraft({
      owner: "owner",
      draftKey: "box",
      agent: null,
      ready: true,
      current: () => draft,
      restore: () => undefined,
    }),
  );

const alone: [string, Partial<store.Draft>][] = [
  ["a file from the computer", { files: [new File(["x"], "a.txt")] }],
  [
    'a file picked from "Files"',
    { chips: [{ file: picked, sourceTitle: "My files" }] },
  ],
  ["a file the conversation holds", { saved: [picked] }],
];
for (const [kind, part] of alone) {
  test(`${kind} alone is asked about where it can't be kept`, async () => {
    const view = show({ ...nothing, ...part });
    let left: Promise<boolean> | undefined;
    act(() => {
      left = keeper!();
    });
    await waitFor(() => expect(view.result.current.ask).toBe(true));
    act(() => view.result.current.answer(true));
    expect(await left).toBe(true);
    expect(store.forgetKeptDraft).not.toHaveBeenCalled();
  });
}

test("text alone leaves without a question, for it stays with the tab", async () => {
  show(nothing);
  expect(await keeper!()).toBe(true);
});

test("staying drops what was kept in part", async () => {
  const view = show({ ...nothing, files: [new File(["x"], "a.txt")] });
  let left: Promise<boolean> | undefined;
  act(() => {
    left = keeper!();
  });
  await waitFor(() => expect(view.result.current.ask).toBe(true));
  act(() => view.result.current.answer(false));
  expect(await left).toBe(false);
  expect(store.forgetKeptDraft).toHaveBeenCalledWith("box");
});
