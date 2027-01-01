import { afterEach, beforeEach, expect, test, rs } from "@rstest/core";
import {
  act,
  fireEvent,
  screen,
  waitFor,
  within,
} from "@testing-library/react";

const state = rs.hoisted(() => ({
  changed: rs.fn(),
  push: rs.fn(),
  protocol: { data: undefined, isPending: false, isError: false } as {
    data?: Record<string, string[]>;
    isPending: boolean;
    isError: boolean;
  },
  feature: {
    known: true,
    enabled: true,
    execution: "ready",
    reason: null as string | null,
  },
}));
rs.mock("next/navigation", () => ({
  useRouter: () => ({ push: state.push }),
  useSearchParams: () => new URLSearchParams(window.location.search),
  usePathname: () => "/workspace/instances",
}));
rs.mock("@/core/api/fetcher", () => ({ fetch: rs.fn() }));
rs.mock("@/core/auth/AuthProvider", () => ({
  useAuth: () => ({
    user: { id: "owner-1", system_role: "user", permissions: ["*"] },
  }),
}));
rs.mock("@/core/agent-instances/home-transfer-access", () => ({
  checkHomeTransferAccess: rs.fn(async () => true),
}));
rs.mock("@/core/features", () => ({
  useFeatures: () => state.protocol,
  useAgentInstances: () => state.feature,
  useStorage: () => ({ state: "ready", own: "ready", reason: null }),
  useBranding: () => ({ providerName: "Provider", supportURL: null }),
}));
const names = rs.hoisted(
  () =>
    new Map([
      ["owner-1", "You"],
      ["kim", "Kim"],
    ]),
);
rs.mock("@/components/workspace/person-name", () => ({
  usePersonName: (id: string) => names.get(id) ?? null,
  usePersonNames: (ids: string[]) =>
    new Map(ids.map((id) => [id, names.get(id) ?? null])),
}));
rs.mock("@/core/agent-instances/agent-files", () => ({
  putAgentFile: rs.fn(),
  changeAgentFile: rs.fn(),
}));
import { AreaFiles } from "@/components/workspace/instances/area-files";
import { FilesTab } from "@/components/workspace/instances/files-tab";
import { synthURL, type FilePlace } from "@/core/agent-instances/addresses";
import * as transfers from "@/core/agent-instances/agent-files";
import { InstanceApiError } from "@/core/agent-instances/api";
import { HomeFileTransferProvider } from "@/core/agent-instances/home-transfers";
import type {
  LibraryFile,
  PendingFileOperation,
} from "@/core/agent-instances/synth-files";
import type { SynthDetail } from "@/core/agent-instances/synths";
import { fetch as fetcher } from "@/core/api/fetcher";
import { enUS } from "@/core/i18n/locales/en-US";

import { synthDetail, SYNTH_ID as id } from "../../../fixtures/synth";
import { cleanSynth, renderSynth } from "../../helpers/render-synth";

const copy = enUS.synths;
const words = enUS.agentInstances.files;
const shared = { access: "shared", owner_id: "kim" } as const;
const BASE = `/api/agent-instances/${id}`;
const file = (
  path: string,
  change: Partial<LibraryFile> = {},
): LibraryFile => ({
  name: path.split("/").at(-1)!,
  path,
  kind: "file",
  size: 5,
  modified: Date.UTC(2026, 10, 2, 10) / 1000,
  accessible: true,
  ...change,
});
const folder = (path: string) => file(path, { kind: "directory", size: 0 });
const pending = (
  change: Partial<PendingFileOperation> = {},
): PendingFileOperation => ({
  operation_id: "c".repeat(32),
  generation: 4,
  action: "write",
  path: "library/report.md",
  place: "library",
  created_at: "2026-11-02T10:00:00Z",
  ...change,
});
const refused = (status: number, reason: string, extra = {}) =>
  Response.json({ detail: "DIAGNOSTIC", reason, ...extra }, { status });

/** What the service answers, by "METHOD path"; anything else is a failure. */
type Answer = (url: URL, init?: RequestInit) => Response | Promise<Response>;
let routes: Record<string, Answer>;
let sent: { key: string; url: URL; body: unknown }[];
const listing = (...files: LibraryFile[]): Answer => {
  return () => Response.json({ files, truncated: false });
};
const recovery = (...operations: PendingFileOperation[]): Answer => {
  return () => Response.json({ operations });
};
const FOLDER = `GET /api/file-browser/v1/agents/${id}/folder`;
const TEXT = `GET /api/file-browser/v1/agents/${id}/text`;
const RECOVERY = `GET ${BASE}/files/recovery`;
const CONVERSATIONS = `GET ${BASE}/conversations`;
const calls = (key: string) => sent.filter((call) => call.key === key);

function show(
  change: Partial<SynthDetail> = {},
  place: FilePlace = "library",
  path = "",
  locale: "en-US" | "zh-CN" = "en-US",
) {
  const ui = (current: Partial<SynthDetail>) => (
    <HomeFileTransferProvider>
      <FilesTab
        instance={synthDetail({ name: "Nova", ...current })}
        place={place}
        folder={path}
        changed={state.changed}
      />
    </HomeFileTransferProvider>
  );
  const view = renderSynth(ui(change), locale);
  return {
    ...view,
    update: (current: Partial<SynthDetail>) => view.show(ui(current)),
  };
}
const list = async () => screen.findByRole("list", { name: "Library" });
async function more(name: string) {
  fireEvent.click(await screen.findByRole("link", { name }));
  expect(
    (await screen.findByRole<HTMLButtonElement>("button", { name: "Download" }))
      .disabled,
  ).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "More" }));
  return within(screen.getByRole("dialog", { name }));
}
const actionsOf = async (name: string) =>
  (await more(name))
    .getAllByRole("button")
    .map((button) => button.textContent)
    .filter((text) => text !== "Close");
async function choose(fileToSend = new File(["hello"], "note.txt")) {
  const input = await screen.findByLabelText("Choose files");
  fireEvent.change(input, { target: { files: [fileToSend] } });
}
beforeEach(() => {
  state.changed.mockReset();
  state.push.mockReset();
  state.protocol = {
    data: { agent: ["folder", "content", "text"] },
    isPending: false,
    isError: false,
  };
  state.feature = {
    known: true,
    enabled: true,
    execution: "ready",
    reason: null,
  };
  window.history.replaceState(null, "", "/workspace/instances");
  sent = [];
  routes = {
    [FOLDER]: listing(file("note.txt")),
    [RECOVERY]: recovery(),
    [TEXT]: () =>
      Response.json({
        text: "hello",
        sha256: "old-revision",
        concurrency: "sha256",
      }),
    [CONVERSATIONS]: () => Response.json({ conversations: [] }),
  };
  rs.mocked(fetcher)
    .mockReset()
    .mockImplementation(async (input, init) => {
      const url = new URL(
        input instanceof Request ? input.url : input,
        "http://localhost",
      );
      const key = `${init?.method ?? "GET"} ${url.pathname}`;
      sent.push({
        key,
        url,
        body: typeof init?.body === "string" ? JSON.parse(init.body) : null,
      });
      const answer = routes[key];
      if (!answer) throw new Error(`No answer for ${key}`);
      return answer(url, init);
    });
  rs.mocked(transfers.putAgentFile).mockReset().mockResolvedValue({
    path: "note.txt",
    size: 5,
    sha256: "hash",
    deduplicated: false,
  });
  rs.mocked(transfers.changeAgentFile)
    .mockReset()
    .mockResolvedValue({ complete: true, path: "new" });
});
afterEach(() => {
  cleanSynth();
  rs.useRealTimers();
});

// The library ---------------------------------------------------------------

test("everyone with access reads the library, and only its owner changes it", async () => {
  const view = show(shared);
  await list();
  expect(
    screen.getByText(copy.library.readerNote("Nova", "Kim")),
  ).toBeDefined();
  expect(screen.queryByText(copy.library.note("Nova"))).toBeNull();
  for (const name of ["Add", "Upload files", "New folder"])
    expect(screen.queryByRole("button", { name })).toBeNull();
  expect(await actionsOf("note.txt")).toEqual([
    "Copy the text",
    copy.library.copyToConversation,
    copy.files.copyToMyFiles,
  ]);
  view.unmount();
  show();
  await list();
  expect(screen.getByText(copy.library.note("Nova"))).toBeDefined();
  fireEvent.click(screen.getByRole("button", { name: "Add" }));
  for (const name of [/Upload files/, "New folder"])
    expect(screen.getByRole("button", { name })).toBeDefined();
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(await actionsOf("note.txt")).toEqual([
    "Copy the text",
    copy.library.copyToConversation,
    copy.files.copyToMyFiles,
    "Edit",
    "Rename…",
    "Move…",
    "Delete…",
  ]);
});
test("the library of a private synth says nothing about other people", async () => {
  show({ sharing: "private", shared_count: 0 });
  await list();
  expect(screen.queryByText(copy.library.note("Nova"))).toBeNull();
  expect(screen.queryByText(copy.library.note("Nova"))).toBeNull();
});
test("each source shows the kind, saver or synth and one day", async () => {
  const saved = (source_kind: string | null) => ({
    saved_by: "kim",
    saved_at: "2026-11-01T10:00:00Z",
    source_kind,
  });
  routes[FOLDER] = listing(
    file("a.txt", saved("conversation")),
    file("b.txt", saved("assignment")),
    file("c.txt", saved("before-upgrade")),
    file("d.txt", saved(null)),
    file("e.txt"),
    file(".hidden"),
  );
  show(shared);
  await list();
  for (const n of ["a.txt", "b.txt", "c.txt", "d.txt"]) {
    expect(screen.getByRole("link", { name: n }).textContent).toMatch(
      /Text document · Saved by Kim · Nov 2/,
    );
  }
  expect(screen.getByRole("link", { name: "e.txt" }).textContent).toMatch(
    /Text document · Made by Nova · Nov 2/,
  );
  expect(screen.queryByText(".hidden")).toBeNull();
});
test("an empty library says what will appear there", async () => {
  routes[FOLDER] = listing();
  show(shared);
  await screen.findByText(copy.library.empty);
});
for (const [locale, hint, reader] of [
  [
    "en-US",
    "Add files for Nova & <Co> to use, such as instructions or examples.",
    "Kim has not added a file yet.",
  ],
  [
    "zh-CN",
    "添加供 Nova & <Co> 使用的文件，例如说明或示例。",
    "Kim 还没有添加文件。",
  ],
] as const) {
  test(`${locale} empty library shows the synth name as text only in the owner's hint`, async () => {
    routes[FOLDER] = listing();
    const name = "Nova & <Co>";
    await act(async () => {
      show({ name }, "library", "", locale);
    });
    await screen.findByText(hint);
    cleanSynth();
    show({ name, ...shared }, "library", "", locale);
    await screen.findByText(reader);
    expect(screen.queryByText(hint)).toBeNull();
  });
}
test("a person deletes a file they saved themselves and no other", async () => {
  routes[FOLDER] = listing(
    file("mine.txt", { saved_by: "owner-1", saved_at: "2026-11-01T10:00:00Z" }),
    file("theirs.txt", { saved_by: "kim", saved_at: "2026-11-01T10:00:00Z" }),
  );
  routes[`POST ${BASE}/library/remove-mine`] = () =>
    Response.json({ complete: true, path: "library/mine.txt" });
  show(shared);
  expect(await actionsOf("theirs.txt")).not.toContain("Delete…");
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  const menu = await more("mine.txt");
  fireEvent.click(menu.getByRole("button", { name: "Delete…" }));
  fireEvent.click(
    within(
      await screen.findByRole("dialog", { name: "Delete this file?" }),
    ).getByRole("button", { name: "Delete" }),
  );
  await waitFor(() =>
    expect(calls(`POST ${BASE}/library/remove-mine`)).toHaveLength(1),
  );
  expect(calls(`POST ${BASE}/library/remove-mine`)[0]!.body).toEqual({
    operation_id: expect.stringMatching(/^[0-9a-f]{32}$/),
    path: "mine.txt",
  });
  expect(transfers.changeAgentFile).not.toHaveBeenCalled();
});
test("the owner's delete uses the owner's own route", async () => {
  show();
  const menu = await more("note.txt");
  fireEvent.click(menu.getByRole("button", { name: "Delete…" }));
  fireEvent.click(
    within(
      await screen.findByRole("dialog", { name: "Delete this file?" }),
    ).getByRole("button", { name: "Delete" }),
  );
  await waitFor(() =>
    expect(transfers.changeAgentFile).toHaveBeenCalledTimes(1),
  );
  expect(rs.mocked(transfers.changeAgentFile).mock.calls[0]![1]).toMatchObject({
    action: "remove",
    path: "note.txt",
  });
});
test("a file of the library is copied to one of the person's conversations", async () => {
  routes[CONVERSATIONS] = () =>
    Response.json({
      conversations: [
        {
          thread_id: "thread",
          title: "Planning",
          participant_count: 1,
          participant_ids: ["owner-1"],
          updated_at: "2026-11-01T10:00:00Z",
        },
      ],
    });
  const route = `POST ${BASE}/conversations/thread/files/from-library`;
  routes[route] = () => refused(409, "files-full");
  show(shared);
  const menu = await more("note.txt");
  fireEvent.click(
    menu.getByRole("button", { name: copy.library.copyToConversation }),
  );
  const planning = await screen.findByRole("button", { name: "Planning" });
  fireEvent.click(planning);
  await screen.findByText(
    copy.refusals["files-full"].participant("Nova", "Kim"),
  );
  routes[route] = () =>
    Response.json({
      filename: "note.txt",
      size: 5,
      sha256: "hash",
      virtual_path: "/mnt/spaces/home/conversations/thread/uploads/note.txt",
    });
  fireEvent.click(planning);
  await waitFor(() =>
    expect(screen.queryByRole("button", { name: "Planning" })).toBeNull(),
  );
  expect(calls(route)[1]!.body).toEqual({
    operation_id: expect.any(String),
    path: "note.txt",
  });
});
test("while paused nobody changes the library, and reading goes on", async () => {
  routes[FOLDER] = listing(
    file("mine.txt", { saved_by: "owner-1", saved_at: "2026-11-01T10:00:00Z" }),
  );
  show({ ...shared, status: "suspended" });
  await list();
  expect(
    screen.getByText(copy.refusals["synth-paused"]("Nova", "Kim")),
  ).toBeDefined();
  const menu = await more("mine.txt");
  for (const name of [copy.library.copyToConversation, "Delete…"])
    expect(menu.getByRole<HTMLButtonElement>("button", { name }).disabled).toBe(
      true,
    );
  expect(
    screen.getByRole<HTMLButtonElement>("button", {
      name: "Download",
      hidden: true,
    }).disabled,
  ).toBe(false);
});

// Before the upgrade --------------------------------------------------------

const EARLIER = `${BASE}/before-upgrade/files`;
test("only the owner of a synth from before the upgrade sees that folder", async () => {
  const link = () =>
    screen.queryByRole("link", { name: copy.files.beforeUpgrade });
  for (const [change, visible] of [
    [{ before_upgrade: true }, true],
    [{ before_upgrade: false }, false],
    [{ ...shared, before_upgrade: true }, false],
  ] as const) {
    const view = show(change);
    await list();
    expect(link() !== null).toBe(visible);
    view.unmount();
  }
  show({ ...shared, before_upgrade: true }, "before-upgrade");
  await list();
  expect(calls(`GET ${EARLIER}`)).toHaveLength(0);
});
test("earlier files and whole folders are saved to the library or deleted", async () => {
  routes[`GET ${EARLIER}`] = listing(
    folder("reports"),
    file("old.txt"),
    folder(".settings"),
  );
  routes[`POST ${EARLIER}/save-to-library`] = () =>
    Response.json({
      library_path: "reports",
      saved_by: "owner-1",
      saved_at: "2026-11-02T10:00:00Z",
    });
  routes[`POST ${EARLIER}/remove`] = () =>
    Response.json({ complete: true, path: "reports" });
  show({ before_upgrade: true }, "before-upgrade");
  await screen.findByRole("button", { name: "reports/" });
  expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
  expect(screen.getByRole("button", { name: ".settings/" })).toBeDefined();
  expect(screen.getByText(copy.files.beforeUpgradeNote("Nova"))).toBeDefined();
  const row = within(
    screen.getByRole("button", { name: "reports/" }).closest("li")!,
  );
  fireEvent.click(row.getByRole("button", { name: copy.files.saveToLibrary }));
  const ask = within(screen.getByRole("dialog"));
  expect(ask.getByText(copy.files.saveTitle("reports", "Nova"))).toBeDefined();
  fireEvent.click(ask.getByRole("button", { name: copy.files.saveToLibrary }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(row.getByRole("button", { name: "Delete" }));
  expect(screen.getByText(copy.files.beforeUpgradeDeleteBody)).toBeDefined();
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  for (const call of [
    calls(`POST ${EARLIER}/save-to-library`),
    calls(`POST ${EARLIER}/remove`),
  ])
    expect(call.map(({ body }) => body)).toEqual([
      { operation_id: expect.any(String), path: "reports" },
    ]);
});
test("earlier files of a private synth name nobody else", async () => {
  routes[`GET ${EARLIER}`] = listing(file("old.txt"));
  show(
    { before_upgrade: true, sharing: "private", shared_count: 0 },
    "before-upgrade",
  );
  await screen.findByRole("link", { name: "old.txt" });
  expect(
    screen.getByText(copy.files.beforeUpgradeNotePrivate("Nova")),
  ).toBeDefined();
});

// Conversations and assignments ---------------------------------------------

const CONVERSATION = `${BASE}/conversations/thread/files`;
const row = {
  thread_id: "thread",
  title: "Planning",
  participant_count: 2,
  participant_ids: ["owner-1", "kim"],
  updated_at: "2026-11-01T10:00:00Z",
};
async function openPlanning(change: Partial<SynthDetail> = {}) {
  history.replaceState(
    null,
    "",
    "/workspace/instances?tab=files&place=conversations",
  );
  const before = calls("GET " + CONVERSATION).length;
  routes[CONVERSATIONS] = () => Response.json({ conversations: [row] });
  const view = show(change, "conversations");
  const planning = await screen.findByRole("button", { name: "Planning" });
  expect(planning.textContent).toMatch(/PlanningNov 1/);
  expect(calls("GET " + CONVERSATION)).toHaveLength(before);
  fireEvent.click(planning);
  return view;
}
async function draftMenu() {
  fireEvent.click(await screen.findByRole("button", { name: "draft.md" }));
  fireEvent.click(await screen.findByRole("button", { name: "More" }));
}
test("a person sees the files of the conversations they are in, and who else does", async () => {
  routes[`GET ${CONVERSATION}`] = listing(
    folder("outputs"),
    file("draft.md"),
    file(".cache"),
  );
  await openPlanning(shared);
  expect(screen.getByText(copy.library.conversationNote)).toBeDefined();
  expect(await screen.findByRole("button", { name: "draft.md" })).toBeDefined();
  expect(screen.queryByRole("link", { name: "draft.md" })).toBeNull();
  await draftMenu();
  await waitFor(() =>
    expect(
      calls("GET " + CONVERSATION + "/content")[0]?.url.searchParams.get(
        "path",
      ),
    ).toBe("draft.md"),
  );
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "Close this file" }));
  expect(screen.queryByText(/\.cache/)).toBeNull();
  const outputs = within(
    screen.getByRole("button", { name: "Made by Nova" }).closest("li")!,
  );
  expect(outputs.queryByRole("button", { name: "Delete" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Made by Nova" }));
  await waitFor(() =>
    expect(
      calls(`GET ${CONVERSATION}`).at(-1)!.url.searchParams.get("path"),
    ).toBe("outputs"),
  );
});
test("saving to the library asks first on a shared synth and not on a private one", async () => {
  routes[`GET ${CONVERSATION}`] = listing(file("draft.md"));
  const route = `POST ${CONVERSATION}/save-to-library`;
  routes[route] = () =>
    Response.json({
      library_path: "draft_1.md",
      saved_by: "owner-1",
      saved_at: "2026-11-02T10:00:00Z",
    });
  const view = await openPlanning(shared);
  await draftMenu();
  const save = { name: copy.library.saveLibrary };
  fireEvent.click(await screen.findByRole("button", save));
  const ask = within(screen.getByRole("dialog"));
  expect(ask.getByText(copy.files.saveTitle("draft.md", "Nova"))).toBeDefined();
  expect(ask.getByText(copy.files.saveBody("Nova"))).toBeDefined();
  expect(calls(route)).toHaveLength(0);
  fireEvent.click(ask.getByRole("button", { name: copy.files.saveToLibrary }));
  await waitFor(() => expect(calls(route)).toHaveLength(1));
  view.unmount();
  await openPlanning({ sharing: "private", shared_count: 0 });
  await draftMenu();
  expect(screen.queryByText(copy.library.conversationsNote("Nova"))).toBeNull();
  fireEvent.click(await screen.findByRole("button", save));
  expect(
    screen.queryByText(copy.files.saveTitle("draft.md", "Nova")),
  ).toBeNull();
  await waitFor(() => expect(calls(route)).toHaveLength(2));
});
test.each(["storage-unavailable", "space-not-assigned"])(
  "a private library save refused with %s names the file",
  async (reason) => {
    routes[`GET ${CONVERSATION}`] = listing(file("draft.md"));
    routes[`POST ${CONVERSATION}/save-to-library`] = () =>
      refused(409, "execution-unavailable", { execution_reason: reason });
    await openPlanning({ sharing: "private", shared_count: 0 });
    await draftMenu();
    fireEvent.click(
      await screen.findByRole("button", { name: copy.library.saveLibrary }),
    );
    await screen.findByText("Couldn't save draft.md to the library right now.");
    expect(screen.queryByText(enUS.sidebar.synthsUnavailable)).toBeNull();
  },
);
test("a save whose answer was lost is sent again as the same request", async () => {
  routes[`GET ${CONVERSATION}`] = listing(file("draft.md"));
  const route = `POST ${CONVERSATION}/save-to-library`;
  routes[route] = () => {
    throw new TypeError("lost");
  };
  await openPlanning({ sharing: "private", shared_count: 0 });
  await draftMenu();
  const save = await screen.findByRole("button", {
    name: copy.library.saveLibrary,
  });
  fireEvent.click(save);
  await screen.findByText(words.actionFailed);
  fireEvent.click(save);
  await waitFor(() => expect(calls(route)).toHaveLength(2));
  expect(calls(route)[0]!.body).toEqual(calls(route)[1]!.body);
});
const MINE = `POST ${BASE}/files/copy-to-my-files`;
test("a library file and an assignment's file are copied to My files, also while paused", async () => {
  routes[MINE] = () => Response.json({ name: "note.txt" });
  const view = show({ ...shared, status: "suspended" });
  const menu = await more("note.txt");
  fireEvent.click(menu.getByRole("button", { name: copy.files.copyToMyFiles }));
  await waitFor(() => expect(calls(MINE)).toHaveLength(1));
  view.unmount();
  routes[`GET ${BASE}/work/work/files`] = listing(file("result.md"));
  renderSynth(
    <AreaFiles
      synth={synthDetail({ name: "Nova", status: "suspended" })}
      area={{ kind: "assignment", instance: id, work: "work" }}
      reader={{ name: "Nova", isOwner: true, owner: "You" }}
      empty="Nothing"
    />,
  );
  fireEvent.click(
    await screen.findByRole("button", { name: copy.files.copyToMyFiles }),
  );
  await waitFor(() => expect(calls(MINE)).toHaveLength(2));
  expect(calls(MINE).map(({ body }) => body)).toEqual([
    {
      source: { kind: "synth_library", instance_id: id, path: "note.txt" },
    },
    {
      source: {
        kind: "synth_assignment",
        instance_id: id,
        work_id: "work",
        path: "result.md",
      },
    },
  ]);
});
test("files from before the upgrade are not copied to My files", async () => {
  routes[`GET ${EARLIER}`] = listing(file("old.txt"));
  show({ before_upgrade: true }, "before-upgrade");
  await screen.findByRole("link", { name: "old.txt" });
  expect(
    screen.queryByRole("button", { name: copy.files.copyToMyFiles }),
  ).toBeNull();
});
test("a conversation's file is deleted or copied to My files", async () => {
  routes[`GET ${CONVERSATION}`] = listing(file("draft.md"));
  routes[`POST ${CONVERSATION}/remove`] = () =>
    Response.json({ complete: true, path: "draft.md" });
  routes[MINE] = () => Response.json({ name: "draft.md" });
  await openPlanning();
  await draftMenu();
  fireEvent.click(
    await screen.findByRole("button", { name: copy.files.copyToMyFiles }),
  );
  await waitFor(() =>
    expect(calls(MINE)[0]?.body).toEqual({
      source: {
        kind: "synth_working_file",
        instance_id: id,
        thread_id: "thread",
        path: "draft.md",
      },
    }),
  );
  fireEvent.click(await screen.findByRole("button", { name: "More" }));
  fireEvent.click(screen.getByRole("button", { name: copy.library.remove }));
  expect(screen.getByText(copy.library.deleteTitle)).toBeDefined();
  expect(
    screen.getByText("draft.md · " + copy.library.deleteConversation),
  ).toBeDefined();
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "Delete" }),
  );
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(calls(`POST ${CONVERSATION}/remove`)).toHaveLength(1);
});
test("files of an assignment are saved to the library by everyone with access and deleted by nobody", async () => {
  const area = `${BASE}/work/work/files`;
  routes[`GET ${area}`] = listing(file("result.md"));
  renderSynth(
    <AreaFiles
      synth={synthDetail({ name: "Nova", ...shared })}
      area={{ kind: "assignment", instance: id, work: "work" }}
      reader={{ name: "Nova", isOwner: false, owner: "Kim" }}
      empty="Nothing"
    />,
  );
  const link = await screen.findByRole("link", { name: "result.md" });
  expect(link.getAttribute("href")).toBe(`${area}/content?path=result.md`);
  expect(
    screen.getByRole("button", { name: copy.files.saveToLibrary }),
  ).toBeDefined();
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
});
test.each([
  ["storage-busy", enUS.agentInstances.filesBusy("Nova")],
  ["not-available", copy.refusals["not-available"]],
  ["not-yours", copy.refusals["not-yours"]],
])("a save refused with %s says so", async (reason, text) => {
  routes[`GET ${CONVERSATION}`] = listing(file("draft.md"));
  routes[`POST ${CONVERSATION}/save-to-library`] = () => refused(409, reason);
  await openPlanning({ sharing: "private", shared_count: 0 });
  await draftMenu();
  fireEvent.click(
    await screen.findByRole("button", { name: copy.library.saveLibrary }),
  );
  await screen.findByText(text);
  expect(document.body.textContent).not.toContain("DIAGNOSTIC");
});

// While the files are being moved -------------------------------------------

const BUSY = enUS.agentInstances.filesBusy("Nova");
test.each([
  ["library", {}, () => (routes[FOLDER] = () => refused(409, "storage-busy"))],
  [
    "before-upgrade",
    { before_upgrade: true },
    () => (routes[`GET ${EARLIER}`] = () => refused(409, "storage-busy")),
  ],
] as const)(
  "the %s screen says its files cannot be used, to the owner too",
  async (place, change, refuse) => {
    refuse();
    show(change, place);
    await screen.findByText(BUSY);
    expect(screen.queryByRole("button", { name: "Upload" })).toBeNull();
    expect(screen.queryByRole("list", { name: "nested" })).toBeNull();
  },
);
test("a conversation's and an assignment's files say so too", async () => {
  routes[`GET ${CONVERSATION}`] = () => refused(409, "storage-busy");
  const view = await openPlanning(shared);
  await screen.findByText(BUSY);
  view.unmount();
  routes[`GET ${BASE}/work/work/files`] = () => refused(409, "storage-busy");
  renderSynth(
    <AreaFiles
      synth={synthDetail({ name: "Nova" })}
      area={{ kind: "assignment", instance: id, work: "work" }}
      reader={{ name: "Nova", isOwner: true, owner: "You" }}
      empty="Nothing"
    />,
  );
  await screen.findByText(BUSY);
});
test("a change left pending before the upgrade is accepted by the owner above that sentence", async () => {
  routes[FOLDER] = () => refused(409, "storage-busy");
  routes[RECOVERY] = recovery(
    pending({ place: "before-upgrade", path: "outputs/report.md" }),
  );
  routes[`POST ${BASE}/files/recovery`] = () => {
    routes[FOLDER] = listing(file("note.txt"));
    routes[RECOVERY] = recovery();
    return Response.json({ complete: true, resolution: "accepted" });
  };
  show({ before_upgrade: true });
  const line = await screen.findByText(
    words.recovery.save("outputs/report.md"),
  );
  expect(
    line.compareDocumentPosition(await screen.findByText(BUSY)) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: words.recovery.accept }));
  const dialog = within(screen.getByRole("dialog"));
  const accept = dialog.getByRole<HTMLButtonElement>("button", {
    name: words.recovery.accept,
  });
  expect(accept.disabled).toBe(true);
  expect(dialog.getByText(words.recovery.confirm("Nova"))).toBeDefined();
  fireEvent.click(dialog.getByRole("checkbox"));
  fireEvent.click(accept);
  await list();
  expect(calls(`POST ${BASE}/files/recovery`).map(({ body }) => body)).toEqual([
    {
      operation_id: "c".repeat(32),
      generation: 4,
      acknowledge_uncertain_outcome: true,
    },
  ]);
  expect(screen.getByText(words.recovery.settled)).toBeDefined();
});
test("an acceptance without an answer stays unconfirmed", async () => {
  routes[RECOVERY] = recovery(pending());
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: words.recovery.accept }),
  );
  const dialog = within(screen.getByRole("dialog"));
  fireEvent.click(dialog.getByRole("checkbox"));
  fireEvent.click(dialog.getByRole("button", { name: words.recovery.accept }));
  await screen.findByText(words.recovery.unknown);
});
test("nobody is sent to look at a task they cannot open", async () => {
  routes[RECOVERY] = recovery(pending({ place: "other-task", path: null }));
  show();
  fireEvent.click(
    await screen.findByRole("button", { name: words.recovery.accept }),
  );
  const dialog = within(screen.getByRole("dialog"));
  expect(dialog.getByText(/^HartMesh cannot confirm/).textContent).toMatch(
    /A reply already in progress may still arrive\.$/,
  );
});
test("each screen shows the changes of its own place", async () => {
  routes[RECOVERY] = recovery(
    pending({ operation_id: "1", path: "library/a.md" }),
    pending({
      operation_id: "2",
      place: "conversation",
      path: "conversations/thread/b.md",
      action: "mkdir",
    }),
    pending({ operation_id: "3", place: "other-conversation", path: null }),
    pending({
      operation_id: "4",
      place: "before-upgrade",
      path: "before-upgrade/d.md",
      action: "remove",
    }),
    pending({ operation_id: "5", place: "other-task", path: null }),
  );
  routes[`GET ${CONVERSATION}`] = listing();
  routes[`GET ${EARLIER}`] = listing();
  const lines = {
    library: words.recovery.save("library/a.md"),
    conversation: words.recovery.folder("conversations/thread/b.md"),
    other: words.recovery.otherConversation,
    task: words.recovery.otherTask,
    earlier: words.recovery.remove("before-upgrade/d.md"),
  };
  const expectLines = async (...shown: (keyof typeof lines)[]) => {
    for (const name of shown) await screen.findByText(lines[name]);
    for (const [name, text] of Object.entries(lines))
      if (!shown.includes(name as keyof typeof lines))
        expect(screen.queryByText(text)).toBeNull();
  };
  let view = show({ before_upgrade: true });
  await expectLines("library", "other", "task");
  view.unmount();
  view = await openPlanning();
  await expectLines("conversation");
  view.unmount();
  view = show({ before_upgrade: true }, "before-upgrade");
  await expectLines("earlier");
  view.unmount();
  show(shared);
  await expectLines("library");
});
test("a person who is shown no change learns after a minute whom to ask", async () => {
  rs.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
  routes[FOLDER] = () => refused(409, "storage-busy");
  show(shared);
  await act(() => rs.advanceTimersByTimeAsync(1000));
  expect(screen.getByText(BUSY)).toBeDefined();
  const ask = words.recovery.reader("Nova", "Kim");
  expect(screen.queryByText(ask)).toBeNull();
  await act(() => rs.advanceTimersByTimeAsync(61_000));
  expect(screen.getByText(ask)).toBeDefined();
});
test("the list comes back by itself when the files can be used again", async () => {
  routes[FOLDER] = () => {
    routes[FOLDER] = listing(file("note.txt"));
    return refused(409, "storage-busy");
  };
  show();
  await screen.findByText(BUSY);
  await screen.findByRole("link", { name: "note.txt" }, { timeout: 4500 });
  expect(document.body.textContent).not.toContain("DIAGNOSTIC");
});

// Uploads and editing -------------------------------------------------------

test("an interrupted upload is checked without publishing the bytes again", async () => {
  rs.mocked(transfers.putAgentFile).mockRejectedValueOnce(
    new TypeError("offline"),
  );
  const answers = [
    { status: "unknown" },
    {
      status: "complete",
      file: { path: "note.txt", size: 5, sha256: "hash", deduplicated: false },
    },
  ];
  const original = rs.mocked(fetcher).getMockImplementation()!;
  rs.mocked(fetcher).mockImplementation(async (input, init) => {
    const url = input instanceof Request ? input.url : String(input);
    if (url.includes("/home/operations/")) {
      expect(init?.method ?? "GET").toBe("GET");
      return Response.json(answers.shift());
    }
    return original(input, init);
  });
  routes[FOLDER] = listing();
  show({ home: { state: "available", workspace: "starting" } });
  await choose();
  await screen.findByText("No result is recorded yet.");
  routes[FOLDER] = listing(file("note.txt"));
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  await screen.findByText(words.saved("Nova"));
  const puts = rs.mocked(transfers.putAgentFile).mock.calls;
  expect(puts).toHaveLength(1);
  expect(puts[0]!.slice(0, 2)).toEqual([id, "note.txt"]);
  expect(puts[0]![3]).toMatch(/^[0-9a-f]{32}$/);
});
test("shows progress and cancel retires an individual transfer", async () => {
  let options: transfers.TransferOptions | undefined;
  rs.mocked(transfers.putAgentFile).mockImplementation(
    (_id, _path, _bytes, _operation, captured) => {
      options = captured;
      return new Promise(() => undefined);
    },
  );
  show();
  await choose();
  act(() => options?.onProgress?.(25));
  await screen.findByText(words.uploading(25));
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(options?.signal?.aborted).toBe(true);
  expect(screen.queryByText(words.uploading(25))).toBeNull();
});
test("refuses a file over sixty-four MiB before any write", async () => {
  const oversized = new File(["x"], "large.dat");
  Object.defineProperty(oversized, "size", { value: 64 * 1024 * 1024 + 1 });
  show();
  await choose(oversized);
  await screen.findByText(
    /large.dat is larger than .*the most one file can be/,
  );
  expect(transfers.putAgentFile).not.toHaveBeenCalled();
});
test("shows the returned collision-safe name", async () => {
  rs.mocked(transfers.putAgentFile).mockResolvedValue({
    path: "note (2).txt",
    size: 5,
    sha256: "hash",
    deduplicated: false,
  });
  show();
  await choose();
  await screen.findByText(words.savedAs("note (2).txt"));
});
test.each([
  {
    reason: "files-full",
    status: 507,
    text: copy.refusals["files-full"].owner("Nova"),
  },
  { reason: "invalid-name", status: 400, text: words.invalidName },
  { reason: "reserved-path", status: 409, text: words.reserved("Nova") },
  { reason: "name-collision", status: 409, text: words.nameTaken },
  { reason: "not-found", status: 404, text: words.notFound },
  {
    reason: "agent-not-active",
    status: 409,
    text: copy.page.pausedNotice("Nova"),
  },
  {
    reason: "file-write-failed",
    status: 503,
    text: words.refused("note.txt"),
  },
  {
    reason: "unknown-reason",
    status: 409,
    text: enUS.agentInstances.operationError,
  },
  {
    reason: "execution-unavailable",
    status: 409,
    text: "Synths are paused.",
  },
])(
  "an upload refusal $reason uses localized copy without diagnostics",
  async (refusal) => {
    rs.mocked(transfers.putAgentFile).mockRejectedValue(
      new InstanceApiError(
        refusal.status,
        "private diagnostic",
        refusal.reason,
        "operator-hold",
      ),
    );
    show();
    await choose();
    await screen.findByText(refusal.text);
    expect(screen.queryByText("private diagnostic")).toBeNull();
    expect(screen.queryByRole("button", { name: "Try again" }) !== null).toBe(
      refusal.reason === "file-write-failed",
    );
    expect(screen.getByRole("button", { name: "Remove" })).toBeDefined();
  },
);
test("a busy new folder keeps its original ID across manual checks and never resends the change", async () => {
  rs.mocked(transfers.changeAgentFile).mockRejectedValue(
    new InstanceApiError(409, "busy", "storage-busy"),
  );
  const answers = [{ status: "pending" }, { status: "unknown" }];
  const checks: string[] = [];
  const original = rs.mocked(fetcher).getMockImplementation()!;
  rs.mocked(fetcher).mockImplementation(async (input, init) => {
    const url = input instanceof Request ? input.url : String(input);
    if (!url.includes("/home/operations/")) return original(input, init);
    checks.push(url);
    return Response.json(answers.shift());
  });
  show();
  fireEvent.click(await screen.findByRole("button", { name: "Add" }));
  fireEvent.click(await screen.findByRole("button", { name: "New folder" }));
  fireEvent.change(screen.getByLabelText("Folder name"), {
    target: { value: "renamed.txt" },
  });
  fireEvent.click(
    within(screen.getByRole("dialog")).getByRole("button", { name: "Create" }),
  );
  await screen.findByText(words.pendingChange);
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  await screen.findByText(words.missingChange);
  const actions = rs.mocked(transfers.changeAgentFile).mock.calls;
  expect(actions).toHaveLength(1);
  expect(checks).toHaveLength(2);
  for (const url of checks)
    expect(url).toContain(`/home/operations/${actions[0]![1].operation_id}`);
});
async function edit(text: string) {
  const menu = await more("note.txt");
  fireEvent.click(menu.getByRole("button", { name: "Edit" }));
  fireEvent.change(await screen.findByLabelText("Text of note.txt"), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save" }));
}
const draft = () =>
  screen.getByLabelText<HTMLTextAreaElement>("Text of note.txt").value;
test("a changed-file refusal keeps the draft, and a copy never overwrites the changed file", async () => {
  rs.mocked(transfers.putAgentFile).mockRejectedValueOnce(
    new InstanceApiError(409, "private", "file-changed"),
  );
  show();
  await edit("my draft");
  await screen.findByText(copy.library.conflict);
  expect(draft()).toBe("my draft");
  expect(
    rs.mocked(transfers.putAgentFile).mock.calls[0]![4]?.expectedSha256,
  ).toBe("old-revision");
  rs.mocked(transfers.putAgentFile).mockResolvedValueOnce({
    path: "note (Copy).txt",
    size: 8,
    sha256: "new-revision",
    deduplicated: false,
  });
  fireEvent.click(screen.getByRole("button", { name: copy.library.saveCopy }));
  await waitFor(() => expect(transfers.putAgentFile).toHaveBeenCalledTimes(2));
  const second = rs.mocked(transfers.putAgentFile).mock.calls[1]!;
  expect(second[1]).toBe("note (Copy).txt");
  expect(second[4]?.expectedSha256).toBeUndefined();
  expect(second[2].size).toBe(8);
});
test("a person it is shared with reads a text file and cannot change it", async () => {
  routes[TEXT.replace("/text", "/content")] = () => new Response("hello");
  show(shared);
  fireEvent.click(await screen.findByRole("link", { name: "note.txt" }));
  await screen.findByText("hello");
  fireEvent.click(screen.getByRole("button", { name: "More" }));
  expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
});
test("a file that is no text gives fixed download guidance", async () => {
  routes[FOLDER] = listing(file("note.bin"));
  show();
  fireEvent.click(await screen.findByRole("link", { name: "note.bin" }));
  await screen.findByText("This file cannot be shown here.");
  await screen.findByText("Download it to open it on this device.");
  expect(screen.queryByText("private decoder traceback")).toBeNull();
  expect(screen.queryByLabelText("Text of note.bin")).toBeNull();
});
// Addresses -----------------------------------------------------------------

test("an address of a folder opens it, and a refused one says it is not there", async () => {
  routes[FOLDER] = listing(file("reports/nested/note.txt"));
  const view = show({}, "library", "reports/nested");
  await screen.findByRole("list", { name: "nested" });
  expect(calls(FOLDER)[0]!.url.searchParams.get("path")).toBe("reports/nested");
  view.unmount();
  routes[FOLDER] = () => refused(404, "not-found");
  show({}, "library", "reports/nested");
  await screen.findByRole("alert");
  expect(screen.queryByRole("list", { name: "nested" })).toBeNull();
  expect(transfers.putAgentFile).not.toHaveBeenCalled();
});
test.each([
  ["busy", BUSY],
  ["failed listing", copy.library.failed("Nova")],
  ["failed discovery", copy.library.failed("Nova")],
  ["pending discovery", enUS.common.loading],
] as const)("Locations stays usable during %s", async (condition, text) => {
  if (condition === "failed discovery") state.protocol.isError = true;
  if (condition === "pending discovery") state.protocol.isPending = true;
  if (condition === "busy") routes[FOLDER] = () => refused(409, "storage-busy");
  if (condition === "failed listing") delete routes[FOLDER];
  const other = synthDetail({ id: "c".repeat(32), name: "Analyst" });
  routes["GET /api/agent-instances"] = () =>
    Response.json({ instances: [other] });
  routes["GET /api/agent-instances/"] = routes["GET /api/agent-instances"];
  show();
  await screen.findByText(text);
  fireEvent.click(screen.getByRole("button", { name: "Locations" }));
  const dialog = within(screen.getByRole("dialog", { name: "Locations" }));
  const group = within(await dialog.findByRole("region", { name: "Synths" }));
  const entry = (await group.findByText("Analyst")).closest("details")!;
  expect(
    within(entry)
      .getAllByRole("link", { hidden: true })
      .map((link) => [link.textContent, link.getAttribute("href")]),
  ).toEqual(
    (
      [
        ["library", copy.library.switch],
        ["conversations", copy.library.myConversations],
      ] as const
    ).map(([place, label]) => [
      label,
      synthURL(other.id, { tab: "files", place }),
    ]),
  );
  expect(screen.queryByRole("button", { name: "Upload" })).toBeNull();
});

test("the library uses a current link, a single Add action and a read-first file page", async () => {
  show();
  const row = await screen.findByRole("link", { name: "note.txt" });
  expect(
    screen.getByRole("link", { name: "Library" }).getAttribute("aria-current"),
  ).toBe("page");
  expect(screen.queryByRole("tab")).toBeNull();
  expect(screen.queryByRole("button", { name: "Refresh" })).toBeNull();
  expect(screen.getByRole("button", { name: "Add" })).toBeDefined();
  fireEvent.click(row);
  await screen.findByRole("heading", { name: "note.txt" });
  expect(
    screen.queryByRole("textbox", { name: "Text of note.txt" }),
  ).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "More" }));
  expect(await screen.findByRole("button", { name: "Edit" })).toBeDefined();
});
