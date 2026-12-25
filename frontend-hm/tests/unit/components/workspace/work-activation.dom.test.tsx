import { afterEach, expect, test, rs } from "@rstest/core";
import { act, fireEvent, screen, waitFor } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { id: "reader", system_role: "user" } }),
}));
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: () => "Jordan",
}));
const gate = rs.hoisted(() => ({ open: false }));
rs.mock("@/core/features/hooks", () => ({ useSynthTasks: () => gate.open }));
rs.mock("@/core/features", () => ({
  useBranding: () => ({}),
  useStorage: () => ({ reason: null }),
}));
import {
  WorkActivation,
  WorkActivationRefusal,
  type WorkActivationProps,
} from "@/components/workspace/instances/work-activation";
import { filesFull, type RefusalReader } from "@/core/agent-instances/refusals";
import { enUS } from "@/core/i18n/locales/en-US";

import { workInstance, workRecord } from "../../../fixtures/agent-work";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.agentWork;
const owner: RefusalReader = {
  name: "Researcher",
  isOwner: true,
  owner: "You",
};
const other: RefusalReader = {
  name: "Researcher",
  isOwner: false,
  owner: "Casey",
};
const ownerless: RefusalReader = { ...other, owner: null };
function options(
  overrides: Partial<WorkActivationProps> = {},
): WorkActivationProps {
  return {
    instance: workInstance(),
    reader: owner,
    record: { ...workRecord(), attempt: null },
    allowed: true,
    pending: false,
    disabled: false,
    activate: rs.fn(),
    ...overrides,
  };
}
const ui = (props: WorkActivationProps) => <WorkActivation {...props} />;
const button = () =>
  screen.getByRole<HTMLButtonElement>("button", { name: "Work on this" });
afterEach(cleanSynth);
test.each([
  ["busy", copy.attempt.busy("Researcher", "Work on this")],
  ["run-limit", copy.attempt.runLimit("Researcher", "Work on this")],
  ["restarting", copy.attempt.restarting("Researcher", "Work on this")],
  ["storage-busy", enUS.agentInstances.filesBusy("Researcher")],
  ["unknown-code", enUS.agentInstances.operationError],
])(
  "a start refused with %s selects fixed copy and no raw diagnostics",
  (reason, sentence) => {
    renderSynth(
      <WorkActivationRefusal
        instance={workInstance()}
        reader={owner}
        refusal={{ reason, detail: "PRIVATE", extra: {} }}
        action="Work on this"
      />,
    );
    expect(screen.getByRole("alert").textContent).toBe(sentence);
    expect(screen.queryByText("PRIVATE")).toBeNull();
  },
);
test("a full-files refusal says what each reader can do", () => {
  const texts = [owner, other, ownerless].map((reader) => {
    const view = renderSynth(
      <WorkActivationRefusal
        instance={workInstance()}
        reader={reader}
        refusal={{ reason: "files-full", extra: {} }}
        action="Resume"
      />,
    );
    const text = screen.getByRole("alert").textContent;
    expect(text).toBe(filesFull(enUS, reader));
    expect(screen.queryByRole("link")).toBeNull();
    view.unmount();
    return text;
  });
  expect(new Set(texts).size).toBe(3);
  expect(texts[1]).toContain("Casey");
});
test("a paused synth explains the pause and has no start button", () => {
  for (const [reader, explanation] of [
    [
      owner,
      "Researcher is paused. Its assignments cannot start or change until you resume it.",
    ],
    [
      other,
      "Researcher is paused, so its assignments cannot start or change until Casey resumes it.",
    ],
    [
      ownerless,
      "Researcher has no owner. Its questions wait for the next owner.",
    ],
  ] as const) {
    const view = renderSynth(
      ui(options({ reader, instance: workInstance({ status: "suspended" }) })),
    );
    expect(screen.queryByRole("button", { name: "Work on this" })).toBeNull();
    expect(screen.getByText(explanation)).toBeTruthy();
    expect(!!screen.queryByRole("link", { name: "Open its page" })).toBe(
      reader.isOwner,
    );
    view.unmount();
  }
});
test("an assignment from before a hand-over names who must confirm it", () => {
  const record = {
    ...workRecord(),
    attempt: null,
    needs_mandate_reconciliation: true,
  };
  const view = renderSynth(ui(options({ record, reader: other })));
  expect(
    screen.getByText(copy.reconcileNeeded("Researcher", "Casey")),
  ).toBeTruthy();
  view.show(ui(options({ record, reader: ownerless })));
  expect(
    screen.getByText(copy.reconcileNeededOwnerless("Researcher")),
  ).toBeTruthy();
});
test("capacity names visible running work and announces a freed slot until the person starts", () => {
  const props = options();
  const capacity = {
    max: 1,
    in_use: 1,
    running: [
      {
        instance_id: "other",
        instance_name: "Reviewer",
        work_id: "work",
        objective: "Check guide",
        started_at: "2026-10-16T07:00:00Z",
        requester_id: "colleague",
      },
    ],
  };
  const view = renderSynth(ui({ ...props, capacity }));
  expect(
    screen.getByText(/Reviewer is working on “Check guide”.*by Jordan/),
  ).toBeTruthy();
  expect(button().disabled).toBe(false);
  expect(button().getAttribute("aria-disabled")).toBe("true");
  expect(
    document.getElementById(button().getAttribute("aria-describedby")!)
      ?.textContent,
  ).toBe(copy.workLimit.one);
  button().focus();
  expect(document.activeElement).toBe(button());
  fireEvent.click(button());
  expect(props.activate).not.toHaveBeenCalled();
  view.show(
    ui({ ...props, capacity: { ...capacity, in_use: 0, running: [] } }),
  );
  expect(screen.getByText(copy.workLimit.free("Researcher"))).toBeTruthy();
  fireEvent.click(button());
  expect(props.activate).toHaveBeenCalledOnce();
  expect(screen.queryByText(copy.workLimit.free("Researcher"))).toBeNull();
});
test("permissions, an unresolved attempt, or a settled assignment remove the start control", () => {
  const props = options();
  const view = renderSynth(ui({ ...props, allowed: false }));
  expect(screen.queryByRole("button")).toBeNull();
  view.show(ui({ ...props, record: workRecord() }));
  expect(screen.queryByRole("button")).toBeNull();
  view.show(ui({ ...props, record: { ...props.record, status: "completed" } }));
  expect(screen.queryByRole("button")).toBeNull();
});

test.each([
  [true, "en-US", "Archivist is working on something else."],
  [true, "zh-CN", "Archivist 正在处理其他工作。"],
  [false, "en-US", copy.workLimit.starting("Archivist")],
] as const)(
  "names no work that the reader cannot open (tasks open: %s, %s)",
  async (open, locale, told) => {
    gate.open = open;
    await act(
      async () =>
        void renderSynth(
          ui(
            options({
              capacity: {
                max: 1,
                in_use: 1,
                running: [
                  {
                    instance_id: "b".repeat(32),
                    instance_name: "Archivist",
                    work_id: null,
                    objective: null,
                    started_at: null,
                    requester_id: null,
                  },
                ],
              },
            }),
          ),
          locale,
        ),
    );
    await waitFor(() => expect(document.body.textContent).toContain(told));
    gate.open = false;
    expect(document.body.textContent).not.toContain("null");
  },
);
