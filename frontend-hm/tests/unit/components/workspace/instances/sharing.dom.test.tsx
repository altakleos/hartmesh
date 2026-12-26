import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: {
      id: "owner-1",
      name: "Morgan",
      email: "morgan@example.test",
      permissions: ["agents:read", "agents:write"],
    },
  }),
}));
const names = rs.hoisted(
  () =>
    new Map([
      ["owner-1", "You"],
      ["kim", "Kim"],
      ["lee", "Lee"],
    ]),
);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => names.get(id) ?? null,
  usePersonNames: (ids: string[]) =>
    new Map(ids.map((id) => [id, names.get(id) ?? null])),
}));
const gate = rs.hoisted(() => ({ open: false, start: true }));
rs.mock("@/core/features/hooks", () => ({
  useSynthTasks: () => gate.open,
  useFeatures: () => ({ data: undefined }),
}));
rs.mock("@/core/features/synth-start", () => ({
  useSynthStart: () => gate.start,
}));
const directory = rs.hoisted(() => ({ asked: rs.fn() }));
rs.mock("@/core/people/hooks", () => ({
  usePeople: (ids: string[], options?: unknown) => {
    directory.asked(ids, options);
    return new Map(
      ids.map((id) => [
        id,
        {
          status: "ready",
          person: {
            id,
            name: names.get(id) ?? null,
            email: `${id}@example.test`,
            active: true,
          },
        },
      ]),
    );
  },
}));
const picker = rs.hoisted(() => ({ choices: ["kim", "lee"] }));
rs.mock("@/components/workspace/people-picker", () => ({
  PeoplePicker: ({
    onChange,
    includeSelf,
    existingIds = [],
    inputRef,
    invalidMessage,
  }: {
    onChange: (person: unknown) => void;
    includeSelf?: boolean;
    existingIds?: string[];
    inputRef?: React.RefObject<HTMLInputElement | null>;
    invalidMessage?: string;
  }) => (
    <>
      <input ref={inputRef} aria-label="Add people" />
      {invalidMessage && <p role="alert">{invalidMessage}</p>}
      <output data-testid="picker">{`${includeSelf}:${existingIds.join()}`}</output>
      {picker.choices.map((id) => (
        <button
          key={id}
          onClick={() =>
            onChange({ id, name: names.get(id), email: id, active: true })
          }
        >
          {`Pick ${id}`}
        </button>
      ))}
    </>
  ),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { HandOverDialog } from "@/components/workspace/instances/hand-over-dialog";
import { PeopleSection } from "@/components/workspace/instances/people-section";
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import { InstanceApiError } from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import { enUS, synthSettingsEnUS as words } from "@/core/i18n/locales/en-US";

import { synthView, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths;
const OTHER = "b".repeat(32);
const changed = rs.fn();
const onClose = rs.fn();
beforeEach(() => {
  picker.choices = ["kim", "lee"];
  gate.start = true;
  directory.asked.mockReset();
  changed.mockReset();
  onClose.mockReset();
  rs.mocked(synths.getSharing)
    .mockReset()
    .mockResolvedValue({ owner_id: "owner-1", people: [{ user_id: "kim" }] });
  rs.mocked(synths.changeSharing).mockReset();
  rs.mocked(synths.removeFromSharing)
    .mockReset()
    .mockResolvedValue({ outcome: "done" });
  rs.mocked(synths.handOver).mockReset().mockResolvedValue(synthView());
});
afterEach(cleanSynth);

function openShare(
  list = [{ id: SYNTH_ID, name: "Nova", memory_enabled: true }],
) {
  return renderSynth(
    <ShareDialog synths={list} onClose={onClose} changed={changed} />,
  );
}
const apply = () =>
  fireEvent.click(screen.getByRole("button", { name: copy.share.apply }));

test("the share dialog promises only the tasks that are open to everyone", async () => {
  gate.open = true;
  gate.start = false;
  for (const count of [1, 2]) {
    const view = openShare(
      [
        { id: SYNTH_ID, name: "Nova", memory_enabled: true },
        { id: "b".repeat(32), name: "Vega", memory_enabled: true },
      ].slice(0, count),
    );
    expect(
      await screen.findByText(
        /open (its|their) library and see the tasks that are open to everyone\. They cannot read your conversations/,
      ),
    ).toBeDefined();
    expect(document.body.textContent).not.toMatch(
      /see (its|their) assignments/,
    );
    view.unmount();
  }
  gate.open = false;
});
test("with the new beginning, too, it promises only the tasks that are open to everyone", () => {
  gate.open = true;
  const nova = { id: SYNTH_ID, name: "Nova", memory_enabled: false };
  const view = openShare([nova]);
  expect(
    screen.getByText(
      "The people you add can use it, open its library, see the tasks that are open to everyone and read its instructions. They can't open your conversations.",
    ),
  ).toBeDefined();
  view.unmount();
  // For several nothing is said of tasks.
  openShare([nova, { ...nova, id: OTHER, name: "Orion" }]);
  expect(
    screen.getByText(
      "The people you add can use them, open their libraries and read their instructions. They can't open your conversations.",
    ),
  ).toBeDefined();
  gate.open = false;
});
test("the share dialog says what people get, and leaves out what a synth without memory cannot tell", () => {
  const list = (...memory: boolean[]) =>
    memory.map((memory_enabled, index) => ({
      id: index ? OTHER : SYNTH_ID,
      name: index ? "Orion" : "Nova",
      memory_enabled,
    }));
  const one =
    "The people you add can use it, open its library, see its assignments and read its instructions. They can't open your conversations";
  const several =
    "The people you add can use them, open their libraries and read their instructions. They can't open your conversations";
  for (const [synthsShared, sentence] of [
    [list(true), `${one}, but it may tell them things you told it.`],
    [list(false), `${one}.`],
    [
      list(true, false),
      `${several}, but the synths may tell them things you told them.`,
    ],
    [list(false, false), `${several}.`],
  ] as const) {
    const view = openShare(synthsShared);
    expect(screen.getByText(sentence)).toBeDefined();
    expect(document.body.textContent).not.toMatch(/memory/i);
    view.unmount();
  }
});
test("until the new beginning is open the share dialog says what it said, and reads no account anew", async () => {
  gate.start = false;
  const nova = { id: SYNTH_ID, name: "Nova", memory_enabled: true };
  const orion = { id: OTHER, name: "Orion", memory_enabled: false };
  const one = openShare([nova]);
  expect(
    screen.getByText(
      "The people you add can talk to Nova, open its library and see its assignments. They cannot read your conversations, and you cannot read theirs. Sharing gives Nova none of their files.",
    ),
  ).toBeDefined();
  expect(screen.getByText(copy.memoryNoticeForOwner("Nova"))).toBeDefined();
  one.unmount();
  openShare([nova, orion]);
  expect(
    screen.getByText(
      "The people you add can talk to these synths, open their library and see their assignments. They cannot read your conversations, and you cannot read theirs. Sharing gives the synths none of their files.",
    ),
  ).toBeDefined();
  expect(screen.getByText(copy.memoryNoticeForOwner("Nova"))).toBeDefined();
  expect(screen.getByText(copy.memoryOffForOwner("Orion"))).toBeDefined();
  await screen.findByRole("checkbox", { name: "Kim" });
  expect(directory.asked).not.toHaveBeenCalledWith(["kim"], {
    anew: "opened",
  });
});
test("until the new beginning is open removing a person says nothing of what it keeps", async () => {
  gate.start = false;
  renderSynth(<PeopleSection instance={synthView()} changed={changed} />);
  fireEvent.click(await screen.findByRole("button", { name: "Remove Kim" }));
  expect(screen.getByRole("dialog").textContent).not.toContain("It keeps");
});
test("the share dialog of several synths reads anew whose accounts are on", async () => {
  openShare([
    { id: SYNTH_ID, name: "Nova", memory_enabled: true },
    { id: OTHER, name: "Orion", memory_enabled: true },
  ]);
  await screen.findByRole("checkbox", { name: "Kim" });
  expect(directory.asked).toHaveBeenCalledWith(["kim"], { anew: "opened" });
});
test("the share dialog says it every time it opens", async () => {
  for (const people of [[], [{ user_id: "kim" }]]) {
    rs.mocked(synths.getSharing).mockResolvedValue({
      owner_id: "owner-1",
      people,
    });
    const view = openShare();
    expect(screen.getByText(copy.share.titleOne("Nova"))).toBeDefined();
    expect(screen.getByText(copy.share.peopleGetOne(true))).toBeDefined();
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.queryByRole("button", { name: copy.share.apply })).toBeNull();
    expect(document.body.textContent).not.toMatch(/connection/i);
    view.unmount();
  }
});
test("adds and removes people and reports each of them by name", async () => {
  rs.mocked(synths.changeSharing).mockResolvedValue({
    results: [
      {
        instance_id: SYNTH_ID,
        outcome: "done",
        people: [
          { user_id: "lee", change: "add", outcome: "done" },
          { user_id: "kim", change: "remove", outcome: "done" },
        ],
      },
    ],
  });
  openShare([
    { id: SYNTH_ID, name: "Nova", memory_enabled: true },
    { id: OTHER, name: "Orion", memory_enabled: true },
  ]);
  fireEvent.click(await screen.findByRole("checkbox", { name: "Kim" }));
  expect(screen.getByText(copy.share.removes)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  apply();
  await screen.findByRole("heading", { name: copy.share.changedTitle });
  const nova = within(screen.getByRole("region", { name: "Nova" }));
  expect(nova.getByText("Lee")).toBeDefined();
  expect(nova.getByText(copy.share.result.added)).toBeDefined();
  expect(nova.getByText("Kim")).toBeDefined();
  expect(nova.getByText(copy.share.result.removed)).toBeDefined();
  expect(rs.mocked(synths.changeSharing).mock.calls[0]![0]).toEqual({
    instance_ids: [SYNTH_ID, OTHER],
    add: ["lee"],
    remove: ["kim"],
  });
  expect(changed).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: copy.share.done }));
  expect(onClose).toHaveBeenCalledOnce();
});
test("several synths are reported one by one, with a refusal for each that has one", async () => {
  rs.mocked(synths.changeSharing).mockResolvedValue({
    results: [
      {
        instance_id: SYNTH_ID,
        outcome: "done",
        people: [
          {
            user_id: "lee",
            change: "add",
            outcome: "refused",
            reason: "person-unavailable",
          },
        ],
      },
      { instance_id: OTHER, outcome: "refused", reason: "synth-private" },
    ],
  });
  openShare([
    { id: SYNTH_ID, name: "Nova", memory_enabled: true },
    { id: OTHER, name: "Orion", memory_enabled: true },
  ]);
  expect(screen.getByText(copy.share.titleMany(2))).toBeDefined();
  await screen.findByText(copy.share.onSome(2, 2));
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  apply();
  const nova = within(await screen.findByRole("region", { name: "Nova" }));
  expect(
    nova.getByText(copy.refusals["person-unavailable"]("Lee")),
  ).toBeDefined();
  const orion = within(screen.getByRole("region", { name: "Orion" }));
  expect(orion.getByText(copy.refusals["synth-private"])).toBeDefined();
});
test("an unanswered change is repeated as it was and never shows transport prose", async () => {
  rs.mocked(synths.changeSharing).mockRejectedValueOnce(
    new TypeError("private transport"),
  );
  rs.mocked(synths.changeSharing).mockResolvedValue({ results: [] });
  openShare();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  fireEvent.click(
    screen.getByRole("button", { name: copy.share.shareOnePerson }),
  );
  await screen.findByText(copy.share.failedOne("Nova"));
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  await waitFor(() => expect(synths.changeSharing).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(synths.changeSharing).mock.calls;
  expect(calls[1]![0]).toEqual(calls[0]![0]);
  expect(document.body.textContent).not.toContain("private transport");
});

test("a one-synth share reports exactly who gained access and names the completed action", async () => {
  rs.mocked(synths.changeSharing).mockResolvedValue({
    results: [
      {
        instance_id: SYNTH_ID,
        outcome: "done",
        people: [
          { user_id: "lee", change: "add", outcome: "done" },
          { user_id: "kim", change: "add", outcome: "unchanged" },
        ],
      },
    ],
  });
  openShare();
  const share = screen.getByRole("button", { name: copy.select.share });
  fireEvent.click(share);
  expect(screen.getByRole("alert").textContent).toBe(copy.share.chooseOne);
  expect(document.activeElement).toBe(
    screen.getByRole("textbox", { name: "Add people" }),
  );
  expect(synths.changeSharing).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  expect(screen.queryByText(copy.share.chooseOne)).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: copy.share.shareOnePerson }),
  );
  await screen.findByRole("heading", { name: "Shared" });
  expect(screen.getByRole("status").textContent).toBe(
    copy.share.sharedCount("Nova", 1),
  );
  expect(screen.getByText(copy.share.result.alreadyShared)).toBeDefined();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: copy.share.done }),
  );
  expect(rs.mocked(synths.changeSharing).mock.calls[0]![0]).toEqual({
    instance_ids: [SYNTH_ID],
    add: ["lee"],
    remove: [],
  });
});
test("a whole-synth refusal says why and offers Done in place of retry", async () => {
  rs.mocked(synths.changeSharing).mockResolvedValue({
    results: [
      { instance_id: SYNTH_ID, outcome: "refused", reason: "synth-private" },
    ],
  });
  openShare();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  fireEvent.click(
    screen.getByRole("button", { name: copy.share.shareOnePerson }),
  );
  await screen.findByText(copy.refusals["synth-private"]);
  expect(
    screen.getByRole("heading", { name: copy.share.titleOne("Nova") }),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: copy.share.done }),
  );
});
test.each(["unchanged", "refused"] as const)(
  "a single %s addition has its own result line without a success count",
  async (outcome) => {
    rs.mocked(synths.changeSharing).mockResolvedValue({
      results: [
        {
          instance_id: SYNTH_ID,
          outcome: "done",
          people: [
            {
              user_id: "lee",
              change: "add",
              outcome,
              reason: "person-unavailable",
            },
          ],
        },
      ],
    });
    openShare();
    fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
    fireEvent.click(
      screen.getByRole("button", { name: copy.share.shareOnePerson }),
    );
    await screen.findByRole("button", { name: copy.share.done });
    const row = screen.getByRole("listitem");
    expect(within(row).getByText("Lee")).toBeDefined();
    expect(
      within(row).getByText(
        outcome === "unchanged"
          ? copy.share.result.alreadyShared
          : copy.refusals["person-unavailable"]("Lee"),
      ),
    ).toBeDefined();
    expect(row.querySelector("svg") !== null).toBe(outcome === "unchanged");
    expect(screen.queryByRole("status")).toBeNull();
    expect(
      screen.getByRole("heading", { name: copy.share.titleOne("Nova") }),
    ).toBeDefined();
  },
);

test("the fifty-first chosen person is refused without dropping the first fifty", () => {
  picker.choices = Array.from({ length: 51 }, (_, index) => `person-${index}`);
  openShare();
  for (const id of picker.choices)
    fireEvent.click(screen.getByRole("button", { name: `Pick ${id}` }));
  expect(screen.getByRole("alert").textContent).toBe(copy.share.tooManyPeople);
  expect(screen.getAllByRole("listitem")).toHaveLength(50);
  expect(
    screen.getByRole("button", { name: copy.share.sharePeople(50) }),
  ).toBeDefined();
  expect(synths.changeSharing).not.toHaveBeenCalled();
});

test("an unreadable sharing list does not stop adding", async () => {
  rs.mocked(synths.getSharing).mockRejectedValue(
    new Error("private diagnostic"),
  );
  rs.mocked(synths.changeSharing).mockResolvedValue({ results: [] });
  openShare();
  await screen.findByRole("alert");
  expect(screen.queryByText("private diagnostic")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  fireEvent.click(
    screen.getByRole("button", { name: copy.share.shareOnePerson }),
  );
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
});
test("a sharing dialog opened with a way back has separate cancel, done and return actions", async () => {
  const back = rs.fn();
  const cancel = rs.fn();
  rs.mocked(synths.changeSharing).mockResolvedValue({
    results: [
      {
        instance_id: SYNTH_ID,
        outcome: "done",
        people: [{ user_id: "lee", change: "add", outcome: "done" }],
      },
    ],
  });
  renderSynth(
    <ShareDialog
      synths={[{ id: SYNTH_ID, name: "Nova", memory_enabled: true }]}
      onClose={onClose}
      changed={changed}
      onCancel={cancel}
      onAddToConversation={back}
    />,
  );
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(cancel).toHaveBeenCalledOnce();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  fireEvent.click(
    screen.getByRole("button", { name: copy.share.shareOnePerson }),
  );
  const addHere = await screen.findByRole("button", {
    name: copy.people.addOneHere,
  });
  expect(document.activeElement).toBe(addHere);
  fireEvent.click(addHere);
  expect(back).toHaveBeenCalledOnce();
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: copy.share.done }));
  expect(onClose).toHaveBeenCalledOnce();
});
test("removing a person from the page asks first and says what they lose", async () => {
  renderSynth(<PeopleSection instance={synthView()} changed={changed} />);
  fireEvent.click(await screen.findByRole("button", { name: "Remove Kim" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(
    dialog.getByText(copy.people.removeTitle("Kim", "Nova")),
  ).toBeDefined();
  expect(dialog.getByText(words.removeImpact("Nova"))).toBeDefined();
  expect(dialog.getByText(words.removeCanShareAgain("Nova"))).toBeDefined();
  expect(dialog.getByText("It keeps what Kim told it.")).toBeDefined();
  expect(synths.removeFromSharing).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: copy.people.remove }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(
    rs.mocked(synths.removeFromSharing).mock.calls[0]!.slice(0, 2),
  ).toEqual([SYNTH_ID, "kim"]);
});
test("removing a person says nothing of what it keeps with memory switched off", async () => {
  renderSynth(
    <PeopleSection
      instance={synthView({ memory_enabled: false })}
      changed={changed}
    />,
  );
  fireEvent.click(await screen.findByRole("button", { name: "Remove Kim" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(words.removeImpact("Nova"))).toBeDefined();
  expect(dialog.queryByText(/It keeps what/)).toBeNull();
});
test("a person it is shared with is offered no way to remove anyone's access, their own included", async () => {
  rs.mocked(synths.getSharing).mockResolvedValue({
    owner_id: "kim",
    people: [{ user_id: "owner-1" }, { user_id: "lee" }],
  });
  renderSynth(
    <PeopleSection
      instance={synthView({ access: "shared", owner_id: "kim" })}
      changed={changed}
    />,
  );
  expect(screen.getByText(copy.people.readOnly("Kim", "Nova"))).toBeDefined();
  await screen.findByText("Lee");
  expect(screen.queryAllByRole("button")).toHaveLength(0);
  expect(screen.getByText("Morgan (you)")).toBeDefined();
  expect(screen.getByText(copy.people.ownerTag)).toBeDefined();
  expect(screen.queryByText("morgan@example.test")).toBeNull();
  expect(screen.queryByText("kim@example.test")).toBeNull();
  expect(screen.queryByText("lee@example.test")).toBeNull();
});

test("the owner's people list reveals addresses and returns focus after adding", async () => {
  renderSynth(<PeopleSection instance={synthView()} changed={changed} />);
  const rows = await screen.findAllByRole("listitem");
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining("Morgan (you)morgan@example.testOwner"),
    expect.stringContaining("Kimkim@example.testRemove"),
  ]);
  expect(
    within(rows[1]!).getByRole("button", { name: "Remove Kim" }),
  ).toBeDefined();
  const add = screen.getByRole("button", { name: words.addPeople });
  fireEvent.click(add);
  const dialog = await screen.findByRole("dialog", {
    name: copy.share.titleOne("Nova"),
  });
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(document.activeElement).toBe(add));
});

async function openHandOver(overrides: Partial<synths.SynthView> = {}) {
  function Fixture() {
    const [open, setOpen] = useState(true);
    return open ? (
      <HandOverDialog
        synth={synthView(overrides)}
        onClose={() => setOpen(false)}
        changed={changed}
      />
    ) : null;
  }
  const view = renderSynth(<Fixture />);
  fireEvent.click(await screen.findByRole("button", { name: "Pick lee" }));
  return view;
}
const confirmHandOver = () =>
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", {
      name: copy.handOver.button,
    }),
  );
test("handing over says what the person gets and that the owner stays on the list", async () => {
  const view = await openHandOver();
  expect(screen.getByText(copy.handOver.title("Nova"))).toBeDefined();
  expect(screen.getByText(words.handOverGets("Lee", "Nova"))).toBeDefined();
  expect(screen.getByText(words.handOverStays)).toBeDefined();
  expect(screen.queryByText(copy.handOver.getsBeforeUpgrade("Lee"))).toBeNull();
  view.unmount();
  await openHandOver({ before_upgrade: true });
  expect(
    screen.getByText(copy.handOver.getsBeforeUpgrade("Lee")),
  ).toBeDefined();
  confirmHandOver();
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(rs.mocked(synths.handOver).mock.calls[0]![1]).toEqual({
    operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
    owner_id: "lee",
  });
  expect(screen.queryByRole("dialog")).toBeNull();
});
test.each([
  ["synth-owner-limit", { per_user: 5 }],
  ["lifecycle-pending", {}],
  ["person-unavailable", {}],
  ["same-owner", {}],
] as const)("a hand-over refused with %s says why", async (reason, extra) => {
  rs.mocked(synths.handOver).mockRejectedValue(
    new InstanceApiError(409, "private", reason, undefined, extra),
  );
  await openHandOver();
  confirmHandOver();
  const sentences = {
    "synth-owner-limit": copy.refusals["synth-owner-limit"].person("Lee", 5),
    "lifecycle-pending": copy.refusals["lifecycle-pending"].owner("Nova"),
    "person-unavailable": copy.refusals["person-unavailable"]("Lee"),
    "same-owner": copy.refusals["same-owner"]("Lee", "Nova"),
  };
  await screen.findByText(sentences[reason]);
  expect(document.body.textContent).not.toContain("private");
  expect(changed).not.toHaveBeenCalled();
});
test("an unanswered hand-over is repeated with its own operation", async () => {
  rs.mocked(synths.handOver).mockRejectedValueOnce(new TypeError("lost"));
  await openHandOver();
  confirmHandOver();
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  const calls = rs.mocked(synths.handOver).mock.calls;
  expect(calls[1]![1]).toEqual(calls[0]![1]);
});
