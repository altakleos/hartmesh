import {
  afterEach,
  beforeAll,
  beforeEach,
  expect,
  rs,
  test,
} from "@rstest/core";
import { act, waitFor } from "@testing-library/react";

const reader = rs.hoisted(() => ({ id: "owner-1" }));
const gate = rs.hoisted(() => ({ start: true }));
rs.mock("@/core/features/synth-start", () => ({
  useSynthStart: () => gate.start,
}));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({ user: { ...reader, permissions: ["*"] } }),
}));
rs.mock("@/core/agent-instances/synths", { spy: true });
rs.mock("@/core/people/api", () => ({ getPeople: rs.fn() }));

import { ConversationPrivacy } from "@/components/workspace/chats/conversation-privacy";
import * as synths from "@/core/agent-instances/synths";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { enUS } from "@/core/i18n/locales/en-US";
import * as directory from "@/core/people/api";

import { synthDetail } from "../../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../../helpers/render-synth";

const copy = enUS.synths.conversation;
const accounts: Record<string, { name: string; active?: boolean }> = {
  "owner-1": { name: "Toni Falk" },
  casey: { name: "Casey Moss" },
  ana: { name: "Ana" },
  bo: { name: "Bo Lind" },
  mei: { name: "小明" },
  away: { name: "Kai Holt", active: false },
};
const sharedWith = (...people: string[]) => ({
  owner_id: "owner-1",
  people: people.map((user_id) => ({ user_id })),
});
const inIt = (...ids: string[]) =>
  ids.map((user_id) => ({
    user_id,
    added_by: null,
    added_at: "2026-11-01T09:00:00Z",
  }));

beforeAll(async () => {
  await act(async () => {
    renderSynth(<p />, "zh-CN");
  });
  cleanSynth();
});
beforeEach(() => {
  reader.id = "owner-1";
  gate.start = true;
  rs.mocked(directory.getPeople)
    .mockReset()
    .mockImplementation(async (ids) => ({
      users: ids.map((id) => ({
        id,
        email: `${id}@example.com`,
        active: true,
        ...accounts[id]!,
      })),
    }));
  rs.mocked(synths.getSharing)
    .mockReset()
    .mockResolvedValue(sharedWith("casey"));
});
afterEach(cleanSynth);

function line(
  {
    here = ["owner-1"],
    ...synth
  }: Partial<SynthDetail> & { here?: string[] } = {},
  readAgain = "0",
) {
  return (
    <ConversationPrivacy
      synth={synthDetail(synth)}
      kind="conversation"
      here={inIt(...here)}
      readAgain={readAgain}
    />
  );
}
const says = (sentence: string) =>
  waitFor(() => expect(document.body.textContent).toBe(sentence));

test("until the new beginning is open it says what it said, and asks nobody", async () => {
  gate.start = false;
  for (const [locale, sentence] of [
    [
      "en-US",
      "Only the people in this conversation can read it. Nova remembers what it learns here and may use it with anyone it is shared with, now or later.",
    ],
    [
      "zh-CN",
      "只有本对话中的人可以阅读此对话。Nova 会记住在这里了解到的内容，并可能在与任何共享对象（无论现在还是以后）交谈时用到。",
    ],
  ] as const) {
    const view = renderSynth(line(), locale);
    await says(sentence);
    view.unmount();
  }
  expect(synths.getSharing).not.toHaveBeenCalled();
  expect(directory.getPeople).not.toHaveBeenCalled();
});

test("the owner reads who else may hear it", async () => {
  for (const [people, sentence] of [
    [
      [],
      "Once you share Nova, it may tell your colleagues things you say here.",
    ],
    [
      ["casey"],
      "Casey Moss can't open this conversation, but Nova may tell Casey things you say here.",
    ],
    [
      ["mei"],
      "小明 can't open this conversation, but Nova may tell 小明 things you say here.",
    ],
    [
      ["casey", "ana"],
      "Casey Moss and Ana can't open this conversation, but Nova may tell them things you say here.",
    ],
    [
      ["casey", "ana", "bo", "mei"],
      "4 colleagues can't open this conversation, but Nova may tell them things you say here.",
    ],
    [
      ["away", "ana"],
      "Ana can't open this conversation, but Nova may tell Ana things you say here.",
    ],
  ] as const) {
    rs.mocked(synths.getSharing).mockResolvedValue(sharedWith(...people));
    const view = renderSynth(line());
    await says(sentence);
    view.unmount();
  }
});

test("a colleague is told about the owner, and not about whoever is in the conversation", async () => {
  reader.id = "casey";
  rs.mocked(synths.getSharing).mockResolvedValue(sharedWith("casey", "ana"));
  const colleague = { access: "shared" as const };
  const view = renderSynth(line({ ...colleague, here: ["casey", "ana"] }));
  await says(copy.hearOne("Toni Falk", "Nova", "Toni"));
  view.show(line({ ...colleague, here: ["casey", "ana", "owner-1"] }));
  await says(copy.hearAll("Nova"));
});

test("says it in Chinese", async () => {
  await act(async () => {
    renderSynth(line(), "zh-CN");
  });
  await says(
    "Casey Moss 无法打开此对话，但 Nova 可能会把你在这里说的内容告诉对方。",
  );
});

test("reads again when it is told to, although as many people have it as before", async () => {
  const view = renderSynth(line());
  await says(copy.hearOne("Casey Moss", "Nova", "Casey"));
  rs.mocked(synths.getSharing).mockResolvedValue(sharedWith("ana"));
  view.show(line({}, "1"));
  await says(copy.hearOne("Ana", "Nova", "Ana"));
});

test("asks anew whose accounts are on, with each message and each time the chat is opened", async () => {
  const everyone = copy.hearAll("Nova");
  const named = copy.hearOne("Casey Moss", "Nova", "Casey");
  const answer = (active: boolean) => async (ids: string[]) => ({
    users: ids.map((id) => ({
      id,
      email: `${id}@example.com`,
      name: accounts[id]!.name,
      active,
    })),
  });
  rs.mocked(directory.getPeople).mockImplementation(answer(false));
  const view = renderSynth(line());
  await says(everyone);

  let finish: () => void = () => undefined;
  rs.mocked(directory.getPeople).mockImplementationOnce(async (ids) => {
    await new Promise<void>((resolve) => (finish = resolve));
    return answer(true)(ids);
  });
  view.show(line({}, "1"));
  await waitFor(() => expect(directory.getPeople).toHaveBeenCalledTimes(2));
  await act(async () => new Promise((resolve) => setTimeout(resolve, 20)));
  expect(document.body.textContent).toBe(everyone);
  await act(async () => finish());
  await says(named);

  rs.mocked(directory.getPeople).mockImplementationOnce(async (ids) => {
    await new Promise<void>((resolve) => (finish = resolve));
    return answer(false)(ids);
  });
  view.show(<p />);
  view.show(line({}, "1"));
  expect(document.body.textContent).toBe(copy.privacy("Nova"));
  await waitFor(() => expect(directory.getPeople).toHaveBeenCalledTimes(3));
  await act(async () => finish());
  await says(everyone);
});

test("keeps its sentence until somebody added meanwhile has a name", async () => {
  const both = { here: ["owner-1", "casey"] };
  const view = renderSynth(line(both));
  await says(copy.hearAll("Nova"));
  let finish: () => void = () => undefined;
  rs.mocked(synths.getSharing).mockResolvedValue(sharedWith("casey", "ana"));
  rs.mocked(directory.getPeople).mockImplementationOnce(async () => {
    await new Promise<void>((resolve) => (finish = resolve));
    return {
      users: [
        { id: "ana", email: "ana@example.com", name: "Ana", active: true },
      ],
    };
  });
  view.show(line(both, "1"));
  await waitFor(() => expect(directory.getPeople).toHaveBeenCalled());
  expect(document.body.textContent).toBe(copy.hearAll("Nova"));
  await act(async () => finish());
  await says(copy.hearOne("Ana", "Nova", "Ana"));
});

test("names nobody any more once the accounts could not be read again", async () => {
  const view = renderSynth(line());
  await says(copy.hearOne("Casey Moss", "Nova", "Casey"));
  rs.mocked(directory.getPeople).mockRejectedValueOnce(new Error("offline"));
  view.show(line({}, "1"));
  await says(copy.privacy("Nova"));
  view.show(line({}, "2"));
  await says(copy.hearOne("Casey Moss", "Nova", "Casey"));
});

test("names nobody while the people are unknown or could not be read", async () => {
  rs.mocked(synths.getSharing).mockRejectedValue(new Error("offline"));
  const first = renderSynth(line());
  await waitFor(() => expect(synths.getSharing).toHaveBeenCalled());
  await says(copy.privacy("Nova"));
  first.unmount();

  rs.mocked(synths.getSharing).mockResolvedValue(sharedWith("casey", "ana"));
  rs.mocked(directory.getPeople).mockRejectedValue(new Error("offline"));
  renderSynth(line());
  await waitFor(() => expect(directory.getPeople).toHaveBeenCalled());
  await says(copy.privacy("Nova"));
});

test("asks nobody with memory switched off, for a private synth, or in the record of a task", async () => {
  const off = renderSynth(line({ memory_enabled: false }));
  await says(copy.privacyMemoryOff("Nova"));
  off.unmount();
  const own = renderSynth(line({ sharing: "private" }));
  await says("Only you can use Nova. It can never be shared.");
  own.unmount();
  renderSynth(
    <ConversationPrivacy
      synth={synthDetail()}
      kind="assignment"
      here={inIt("owner-1")}
    />,
  );
  await says("");
  expect(synths.getSharing).not.toHaveBeenCalled();
});
