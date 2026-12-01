import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", permissions: ["agents:read", "agents:write"] },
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
rs.mock("@/core/people/hooks", () => ({ usePeople: () => new Map() }));
rs.mock("@/components/workspace/people-picker", () => ({
  PeoplePicker: ({
    onChange,
    includeSelf,
    existingIds = [],
  }: {
    onChange: (person: unknown) => void;
    includeSelf?: boolean;
    existingIds?: string[];
  }) => (
    <>
      <output data-testid="picker">{`${includeSelf}:${existingIds.join()}`}</output>
      {["kim", "lee"].map((id) => (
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

import { PeopleSection } from "@/components/workspace/instances/people-section";
import { ShareDialog } from "@/components/workspace/instances/share-dialog";
import { InstanceApiError } from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthView, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths;
const OTHER = "b".repeat(32);
const changed = rs.fn();
const onClose = rs.fn();
beforeEach(() => {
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

function openShare(list = [{ id: SYNTH_ID, name: "Nova" }]) {
  return renderSynth(
    <ShareDialog synths={list} onClose={onClose} changed={changed} />,
  );
}
const apply = () =>
  fireEvent.click(screen.getByRole("button", { name: copy.share.apply }));

test("the share dialog says what people get and what the synth remembers, every time it opens", async () => {
  for (const people of [[], [{ user_id: "kim" }]]) {
    rs.mocked(synths.getSharing).mockResolvedValue({
      owner_id: "owner-1",
      people,
    });
    const view = openShare();
    expect(screen.getByText(copy.share.titleOne("Nova"))).toBeDefined();
    expect(screen.getByText(copy.share.gives)).toBeDefined();
    expect(screen.getByText(copy.memoryNoticeForOwner("Nova"))).toBeDefined();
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
  openShare();
  fireEvent.click(await screen.findByLabelText("Kim"));
  expect(screen.getByText(copy.share.removes)).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
  apply();
  await screen.findByText(copy.share.result.added("Lee"));
  expect(screen.getByText(copy.share.result.removed("Kim"))).toBeDefined();
  expect(rs.mocked(synths.changeSharing).mock.calls[0]![0]).toEqual({
    instance_ids: [SYNTH_ID],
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
    { id: SYNTH_ID, name: "Nova" },
    { id: OTHER, name: "Orion" },
  ]);
  expect(screen.getByText(copy.share.titleMany(2))).toBeDefined();
  await screen.findByText(copy.share.onSome(2));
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
  apply();
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  await waitFor(() => expect(synths.changeSharing).toHaveBeenCalledTimes(2));
  const calls = rs.mocked(synths.changeSharing).mock.calls;
  expect(calls[1]![0]).toEqual(calls[0]![0]);
  expect(document.body.textContent).not.toContain("private transport");
});

test("removing a person from the page asks first and says what they lose", async () => {
  renderSynth(<PeopleSection instance={synthView()} changed={changed} />);
  fireEvent.click(await screen.findByRole("button", { name: "Remove Kim" }));
  const dialog = within(screen.getByRole("dialog"));
  expect(
    dialog.getByText(copy.people.removeTitle("Kim", "Nova")),
  ).toBeDefined();
  expect(dialog.getByText(copy.share.removes)).toBeDefined();
  expect(synths.removeFromSharing).not.toHaveBeenCalled();
  fireEvent.click(dialog.getByRole("button", { name: copy.people.remove }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(
    rs.mocked(synths.removeFromSharing).mock.calls[0]!.slice(0, 2),
  ).toEqual([SYNTH_ID, "kim"]);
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
});

async function openHandOver(overrides: Partial<synths.SynthView> = {}) {
  const view = renderSynth(
    <PeopleSection instance={synthView(overrides)} changed={changed} />,
  );
  fireEvent.click(
    await screen.findByRole("button", { name: copy.handOver.button }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Pick lee" }));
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
  expect(screen.getByText(copy.handOver.gets("Lee", "Nova"))).toBeDefined();
  expect(screen.getByText(copy.handOver.youStay("Nova", "Lee"))).toBeDefined();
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
