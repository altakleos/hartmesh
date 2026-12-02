import { beforeEach, expect, it, rs } from "@rstest/core";

rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/config", () => ({ getBackendBaseURL: () => "/backend" }));
import * as synths from "@/core/agent-instances/synths";
import { fetch } from "@/core/api/fetcher";

const mocked = rs.mocked(fetch);
const ID = "a".repeat(32);
const ROOT = "/backend/api/agent-instances";

function answer(body: unknown = {}, status = 200) {
  mocked.mockResolvedValueOnce(
    new Response(status === 204 ? null : JSON.stringify(body), { status }),
  );
}
function sent() {
  const [url, init] = mocked.mock.calls.at(-1)!;
  return {
    url: typeof url === "string" ? url : "",
    method: init?.method ?? "GET",
    body:
      typeof init?.body === "string"
        ? (JSON.parse(init.body) as unknown)
        : undefined,
  };
}
beforeEach(() => {
  mocked.mockReset();
});

it("asks for the synths a person owns and for those shared with them separately", async () => {
  answer({ instances: [] });
  await synths.listSynths("mine");
  expect(sent().url).toBe(`${ROOT}?limit=100&offset=0&filter=mine`);
  answer({ instances: [] });
  await synths.listSynths("shared", 100);
  expect(sent().url).toBe(`${ROOT}?limit=100&offset=100&filter=shared`);
});

it("creates a synth from a name, one choice and a brief", async () => {
  answer({}, 201);
  await synths.createSynth({
    creation_id: "b".repeat(32),
    name: "Nova",
    sharing: "private",
    brief: "",
  });
  expect(sent()).toEqual({
    url: ROOT,
    method: "POST",
    body: {
      creation_id: "b".repeat(32),
      name: "Nova",
      sharing: "private",
      brief: "",
    },
  });
});

it("reads one synth without asking for deleted ones", async () => {
  answer();
  await synths.getSynth(ID);
  expect(sent().url).toBe(`${ROOT}/${ID}`);
});

it("marks as seen only what was recorded by the time the list was read", async () => {
  answer(undefined, 204);
  await synths.markNoticesSeen("2026-11-01T09:00:00Z");
  expect(sent()).toEqual({
    url: `${ROOT}/notices/seen`,
    method: "POST",
    body: { loaded_at: "2026-11-01T09:00:00Z" },
  });
});

it("hands over, shares and assigns owners through their own routes", async () => {
  answer();
  await synths.handOver(ID, { operation_id: "c".repeat(32), owner_id: "ana" });
  expect(sent()).toMatchObject({ url: `${ROOT}/${ID}/owner`, method: "POST" });
  answer({ results: [] });
  await synths.changeSharing({ instance_ids: [ID], add: ["ana"], remove: [] });
  expect(sent()).toEqual({
    url: `${ROOT}/sharing`,
    method: "POST",
    body: { instance_ids: [ID], add: ["ana"], remove: [] },
  });
  answer({ outcome: "done" });
  await synths.removeFromSharing(ID, "ana@x");
  expect(sent()).toMatchObject({
    url: `${ROOT}/${ID}/sharing/ana%40x`,
    method: "DELETE",
  });
  answer({ results: [] });
  await synths.assignOwners({
    operation_id: "c".repeat(32),
    instance_ids: [ID],
    owner_id: "ana",
  });
  expect(sent().url).toBe(`${ROOT}/company/owner`);
});

it("adds a person to a conversation, leaves it and deletes it", async () => {
  answer({}, 201);
  await synths.addParticipant(ID, "thread 1", "ben");
  expect(sent()).toEqual({
    url: `${ROOT}/${ID}/conversations/thread%201/participants`,
    method: "POST",
    body: { user_id: "ben" },
  });
  answer(undefined, 204);
  await synths.leaveConversation(ID, "thread 1");
  expect(sent()).toMatchObject({
    url: `${ROOT}/${ID}/conversations/thread%201/participants/leave`,
    body: {},
  });
  answer({});
  await synths.deleteConversation("thread 1");
  expect(sent()).toMatchObject({
    url: "/backend/api/threads/thread%201",
    method: "DELETE",
  });
});
