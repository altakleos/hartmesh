import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";

const auth = rs.hoisted(() => ({
  id: "ana",
  email: undefined as string | undefined,
  name: null as string | null,
  permissions: ["threads:read", "threads:write"],
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: auth }),
}));
const directory = rs.hoisted(
  () =>
    new Map<
      string,
      { id: string; email: string; name: string | null; active: boolean }
    >(),
);
rs.mock("@/core/people/hooks", () => ({
  usePeople: (ids: string[]) =>
    new Map(
      ids.map((id) => [
        id,
        { status: "ready", person: directory.get(id) ?? null },
      ]),
    ),
}));
const names = rs.hoisted(
  () =>
    new Map([
      ["ana", "You"],
      ["ben", "Ben"],
      ["kim", "Kim"],
      ["lee", "Lee"],
    ]),
);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => names.get(id) ?? null,
  usePersonNames: (ids: string[], inline = false) =>
    new Map(
      ids.map((id) => [
        id,
        id === auth.id && inline ? "you" : (names.get(id) ?? null),
      ]),
    ),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });

import { ConversationPeople } from "@/components/workspace/chats/conversation-people";
import { InstanceApiError } from "@/core/agent-instances/api";
import * as synths from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths.people;
const removal = enUS.synths.conversation;
const changed = rs.fn();
const removed = rs.fn();
const ana = {
  user_id: "ana",
  added_by: null,
  added_at: "2026-11-01T00:00:00Z",
};
const ben = {
  user_id: "ben",
  added_by: "ana",
  added_at: "2026-11-02T10:00:00Z",
};
function open({
  synth = {},
  kind = "conversation",
  people = [ben, ana],
}: {
  synth?: Partial<synths.SynthDetail>;
  kind?: synths.ConversationKind;
  people?: synths.Participant[];
} = {}) {
  rs.mocked(synths.getParticipants).mockResolvedValue({
    participants: people,
    kind,
    requester_id: "ana",
  });
  const view = renderSynth(
    <ConversationPeople
      synth={synthDetail(synth)}
      threadId="thread"
      kind={kind}
      requesterId="ana"
      people={people}
      changed={changed}
      removed={removed}
      close={() => undefined}
    />,
  );
  return view;
}
const dialog = () => within(screen.getAllByRole("dialog").at(-1)!);
beforeEach(() => {
  auth.id = "ana";
  auth.email = undefined;
  auth.name = null;
  directory.clear();
  auth.permissions = [
    "agents:write",
    "threads:read",
    "threads:write",
    "threads:delete",
  ];
  changed.mockReset();
  removed.mockReset();
  rs.mocked(synths.getSharing)
    .mockReset()
    .mockResolvedValue({
      owner_id: "kim",
      people: [{ user_id: "ana" }, { user_id: "ben" }, { user_id: "lee" }],
    });
  rs.mocked(synths.addParticipant).mockReset().mockResolvedValue(ben);
  rs.mocked(synths.getParticipants).mockReset();
  rs.mocked(synths.leaveConversation).mockReset().mockResolvedValue();
  rs.mocked(synths.deleteConversation).mockReset().mockResolvedValue({});
});
afterEach(cleanSynth);

test("a participant without permission to change a synth can still read its people", () => {
  auth.permissions = ["threads:read", "threads:write"];
  open();
  expect(dialog().getAllByRole("listitem")).toHaveLength(2);
  expect(dialog().queryByRole("button", { name: copy.add })).toBeNull();
  expect(
    dialog().queryByRole("button", { name: removal.removeFromList }),
  ).toBeNull();
});
test("a lone participant can delete with the thread delete permission", () => {
  auth.permissions = ["threads:read", "threads:delete"];
  open({ people: [ana] });
  expect(
    dialog().getByRole("button", { name: removal.removeFromList }),
  ).toBeDefined();
});

test("lists who is in the conversation, the reader first, with who added them and when", () => {
  open();
  expect(
    dialog()
      .getAllByRole("listitem")
      .map((row) => row.lastElementChild?.textContent),
  ).toEqual([
    `You (you)${copy.started}`,
    `Ben${copy.addedBy("you", "Nov 2, 2026")}`,
  ]);
});
test("names the reader and distinguishes people with the same name by address", () => {
  auth.name = "Ana Reed";
  auth.email = "ana@example.test";
  directory.set("ben", {
    id: "ben",
    email: "ben@example.test",
    name: "Sam Reed",
    active: true,
  });
  directory.set("kim", {
    id: "kim",
    email: "kim@example.test",
    name: "Sam Reed",
    active: true,
  });
  directory.set("lee", {
    id: "lee",
    email: "lee-with-a-long-local-part@example.test",
    name: null,
    active: true,
  });
  open({
    people: [ana, ben, { ...ben, user_id: "kim" }, { ...ben, user_id: "lee" }],
  });
  expect(dialog().getByText("Ana Reed (you)", { exact: true })).toBeTruthy();
  expect(dialog().getByText(auth.email, { exact: true })).toBeTruthy();
  for (const email of ["ben@example.test", "kim@example.test"]) {
    const row = dialog().getByText(email, { exact: true }).closest("li")!;
    expect(within(row).getByText("Sam Reed", { exact: true })).toBeTruthy();
  }
  expect(
    dialog().getAllByText("lee-with-a-long-local-part@example.test", {
      exact: true,
    }),
  ).toHaveLength(1);
});

test("adds a person with access who is not in it yet, after saying what they will read", async () => {
  open();
  fireEvent.click(dialog().getByRole("button", { name: copy.add }));
  await screen.findByText(copy.addHint("Nova"));
  const choices = within(screen.getByRole("dialog", { name: copy.add }));
  const choicesByOrder = choices.getAllByRole("listitem");
  expect(choicesByOrder).toHaveLength(2);
  expect(
    within(choicesByOrder[0]!).getByRole("button", { name: "Kim" }),
  ).toBeDefined();
  expect(
    within(choicesByOrder[1]!).getByRole("button", { name: "Lee" }),
  ).toBeDefined();
  fireEvent.click(choices.getByRole("button", { name: "Lee" }));
  expect(dialog().getByText(copy.addTitle)).toBeDefined();
  expect(dialog().getByText(copy.addWarning("Lee"))).toBeDefined();
  expect(synths.addParticipant).not.toHaveBeenCalled();
  fireEvent.click(dialog().getByRole("button", { name: copy.addSubmit }));
  await waitFor(() => expect(changed).toHaveBeenCalledOnce());
  expect(rs.mocked(synths.addParticipant).mock.calls[0]!.slice(0, 3)).toEqual([
    SYNTH_ID,
    "thread",
    "lee",
  ]);
});
test("says when everyone with access is in it already", async () => {
  rs.mocked(synths.getSharing).mockResolvedValue({
    owner_id: "ana",
    people: [{ user_id: "ben" }],
  });
  open();
  fireEvent.click(dialog().getByRole("button", { name: copy.add }));
  await screen.findByText(
    "Everyone Nova is shared with is already in this conversation.",
  );
});
test.each([
  [
    "its owner",
    {},
    () => enUS.synths.refusals["no-access"].owner("Lee", "Nova"),
  ],
  [
    "anyone else",
    { access: "shared", owner_id: "kim" },
    () => enUS.synths.refusals["no-access"].participant("Lee", "Nova", "Kim"),
  ],
] as const)(
  "a person without access is refused with what %s can do",
  async (_, synth, sentence) => {
    rs.mocked(synths.addParticipant).mockRejectedValue(
      new InstanceApiError(409, "DIAGNOSTIC", "no-access"),
    );
    open({ synth });
    fireEvent.click(dialog().getByRole("button", { name: copy.add }));
    fireEvent.click(await screen.findByRole("button", { name: "Lee" }));
    fireEvent.click(dialog().getByRole("button", { name: copy.addSubmit }));
    const failure = await screen.findByRole("alert");
    expect(failure.textContent).toBe(sentence());
    expect(dialog().queryByText(copy.addWarning("Lee"))).toBeNull();
    expect(document.activeElement).toBe(
      dialog().getByRole("button", { name: copy.backToList }),
    );
    expect(document.body.textContent).not.toContain("DIAGNOSTIC");
    expect(changed).not.toHaveBeenCalled();
  },
);
test("an unanswered add stays in the question and retries the same person", async () => {
  const joined = { ...ben, user_id: "lee" };
  rs.mocked(synths.addParticipant)
    .mockRejectedValueOnce(new Error("interrupted"))
    .mockResolvedValueOnce(joined);
  open();
  fireEvent.click(dialog().getByRole("button", { name: copy.add }));
  fireEvent.click(await screen.findByRole("button", { name: "Lee" }));
  expect(document.activeElement).toBe(
    dialog().getByRole("button", { name: "Cancel" }),
  );
  fireEvent.click(
    dialog().getByRole("button", { name: "Add to this conversation" }),
  );
  const warning = await screen.findByRole("alert");
  expect(warning.textContent).toBe("Lee could not be added. Try again.");
  expect(dialog().getByText(copy.addWarning("Lee"))).toBeDefined();
  fireEvent.click(dialog().getByRole("button", { name: "Try again" }));
  const status = await screen.findByRole("status");
  expect(status.textContent).toBe(
    "Lee was added. They can read this whole conversation and write in it.",
  );
  expect(dialog().getByText("Lee", { exact: true })).toBeDefined();
  expect(document.activeElement).toBe(
    dialog().getByRole("button", { name: copy.add }),
  );
  expect(synths.addParticipant).toHaveBeenCalledTimes(2);
  expect(changed).toHaveBeenCalledOnce();
});
test.each([
  [
    "the owner without colleagues",
    {},
    [],
    "Nobody else can use Nova yet.",
    "Share this synth",
  ],
  [
    "the owner with no one left to add",
    {},
    [{ user_id: "ben" }],
    "Everyone Nova is shared with is already in this conversation.",
    "Share it with someone else",
  ],
  [
    "a colleague",
    { access: "shared", owner_id: "ben" },
    [{ user_id: "ana" }],
    "Only Ben can share Nova with more people.",
    null,
  ],
  [
    "a colleague without an owner",
    { access: "shared", owner_id: null },
    [{ user_id: "ana" }],
    "Nobody can share Nova with more people until an administrator assigns an owner.",
    null,
  ],
] as const)(
  "%s reads why nobody can be added",
  async (_, synth, shared, words, action) => {
    rs.mocked(synths.getSharing).mockResolvedValue({
      owner_id: "owner_id" in synth ? synth.owner_id : "ana",
      people: [...shared],
    });
    open({ synth });
    fireEvent.click(dialog().getByRole("button", { name: copy.add }));
    await screen.findByText(words);
    expect(dialog().queryByRole("listitem")).toBeNull();
    for (const name of [copy.shareThis, copy.shareSomeoneElse]) {
      expect(dialog().queryByRole("button", { name }) !== null).toBe(
        action === name,
      );
    }
  },
);
test.each(["already-participant", "person-unavailable", "unknown"] as const)(
  "%s uses an alert and only known refusals replace the warning",
  async (reason) => {
    rs.mocked(synths.addParticipant).mockRejectedValue(
      new InstanceApiError(409, "DIAGNOSTIC", reason),
    );
    open();
    fireEvent.click(dialog().getByRole("button", { name: copy.add }));
    fireEvent.click(await screen.findByRole("button", { name: "Lee" }));
    fireEvent.click(dialog().getByRole("button", { name: copy.addSubmit }));
    const failure = await screen.findByRole("alert");
    expect(failure.textContent).toBe(
      reason === "unknown"
        ? "Lee could not be added. Try again."
        : enUS.synths.refusals[reason]("Lee"),
    );
    expect(dialog().queryByText(copy.addWarning("Lee")) !== null).toBe(
      reason === "unknown",
    );
    expect(document.body.textContent).not.toContain("DIAGNOSTIC");
  },
);
test("offers no way to add a person to a private synth's conversation", () => {
  open({ synth: { sharing: "private", shared_count: 0 }, people: [ana] });
  expect(dialog().queryByRole("button", { name: copy.add })).toBeNull();
  expect(
    dialog().getByRole("button", { name: removal.removeFromList }),
  ).toBeDefined();
});
test("a Telegram conversation belongs to one person and takes nobody else", () => {
  open({ kind: "telegram", people: [ana] });
  expect(dialog().getByText(copy.telegramOnly("Nova"))).toBeDefined();
  expect(dialog().queryByRole("button", { name: copy.add })).toBeNull();
});
test("the conversation of an assignment has no people panel and is not removed from a list", () => {
  open({ kind: "assignment" });
  expect(screen.queryByRole("button")).toBeNull();
});

const confirmation = () => within(screen.getByRole("alertdialog"));

async function askRemoval(options: Parameters<typeof open>[0] = {}) {
  open(options);
  fireEvent.click(
    dialog().getByRole("button", { name: removal.removeFromList }),
  );
  await waitFor(() =>
    expect(
      confirmation().getByRole<HTMLButtonElement>("button", {
        name: removal.removeFromList,
      }).disabled,
    ).toBe(false),
  );
}
const confirm = () =>
  fireEvent.click(
    confirmation().getByRole("button", { name: removal.removeFromList }),
  );
test("while others remain the conversation only leaves the person's lists", async () => {
  await askRemoval();
  expect(confirmation().getByText(removal.removeTitle)).toBeDefined();
  expect(confirmation().getByText(removal.removeBody)).toBeDefined();
  confirm();
  await waitFor(() => expect(removed).toHaveBeenCalledOnce());
  expect(synths.leaveConversation).toHaveBeenCalledOnce();
  expect(synths.deleteConversation).not.toHaveBeenCalled();
});
test.each([
  ["the last person", { people: [ana] }],
  ["a Telegram conversation", { kind: "telegram", people: [ana] }],
] as const)(
  "%s is told that it is deleted with its files",
  async (_, options) => {
    await askRemoval({ ...options, people: [...options.people] });
    expect(confirmation().getByText(removal.removeBodyLast)).toBeDefined();
    confirm();
    await waitFor(() => expect(removed).toHaveBeenCalledOnce());
    expect(synths.deleteConversation).toHaveBeenCalledOnce();
    expect(synths.leaveConversation).not.toHaveBeenCalled();
  },
);
test("when somebody was added meanwhile the question takes the other form", async () => {
  await askRemoval({ people: [ana] });
  rs.mocked(synths.deleteConversation).mockRejectedValue(
    new InstanceApiError(409, "DIAGNOSTIC", "not-alone"),
  );
  rs.mocked(synths.getParticipants).mockResolvedValue({
    participants: [ana, ben],
    kind: "conversation",
    requester_id: "ana",
  });
  confirm();
  await confirmation().findByText(removal.removeBody);
  expect(
    confirmation().getByText(enUS.synths.refusals["not-alone"]),
  ).toBeDefined();
  confirm();
  await waitFor(() => expect(removed).toHaveBeenCalledOnce());
  expect(synths.leaveConversation).toHaveBeenCalledOnce();
});
test.each([
  [409, undefined, removal.removeBusy],
  [404, "unavailable", removal.unavailable],
] as const)(
  "a removal answered %s says what it means",
  async (status, reason, text) => {
    rs.mocked(synths.leaveConversation).mockRejectedValue(
      new InstanceApiError(status, "DIAGNOSTIC", reason),
    );
    await askRemoval();
    confirm();
    await confirmation().findByText(text);
    expect(document.body.textContent).not.toContain("DIAGNOSTIC");
    expect(removed).not.toHaveBeenCalled();
  },
);
